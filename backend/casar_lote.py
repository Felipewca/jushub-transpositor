# -*- coding: utf-8 -*-
"""backend/casar_lote.py - casa um LOTE de registros contra o acervo do outro lado.

ENTRADA : ids de um lado (o lote recem-chegado) + a ponta do outro lado
PROCESSO: varre o outro acervo, estreita os candidatos, MEDE o discriminador, casa
SAIDA   : pares em backend/pares.py + relatorio do que ficou de fora e por que
TELEMETRIA: candidatos por etapa de estreitamento, perfil de cada discriminador
FALLBACK (P3): sem discriminador que sirva, NAO casa nada e diz por que
IDEMPOTENTE: par ja existente nao e' regravado (a tabela recusa o repetido)

POR QUE ESTREITAR ANTES DE MEDIR

O acervo do outro lado tem 10.580 processos; o lote tem 37. Medir o discriminador
contra os 10.580 responde a pergunta errada: "este campo identifica no acervo
inteiro?" quando a util e' "identifica ENTRE OS CANDIDATOS?".

Observacoes de processo, por exemplo, sao unicas dentro de um lote de 37 e podem
repetir no acervo todo (peticoes padronizadas). Estreitar primeiro pelo que e' barato
e seguro - o cliente - e so entao medir da' o numero que decide.

O estreitamento e' por CLIENTE porque essa e' a unica ancora forte que existe antes
de haver pares: CPF/CNPJ tem 98-100% de digito valido nos dois acervos (medido
2026-08-26).
"""
from __future__ import annotations

import time

import discriminador
import nextt_api
import pares
import vinculo


def _proc_completo(cli, pid: int) -> dict:
    """Processo com os campos que a listagem nao traz.

    Processo/Item aninha o registro em object.processo. NAO usar
    InformacoesProcessoAtividade: ele devolve 5 campos e nao inclui observacoes -
    ler por ele fez um lote inteiro parecer 'sem observacao' em 2026-08-31, e a
    conclusao ia ser que a importacao tinha perdido o campo.
    """
    r = cli._req("GET", "/api/Processo/Item/%s/%d" % (cli.slug, pid))
    o = (r.get("object") if isinstance(r, dict) else r) or {}
    p = o.get("processo") or {}
    cli_nome = ""
    for c in (o.get("clientes") or []):
        cli_nome = c.get("razaoSocial") or c.get("nome") or ""
        break
    return {"_chave": str(pid), "id": pid,
            "numero": p.get("numero"), "aberto": str(p.get("aberto") or "")[:10],
            "observacoesProcesso": p.get("observacoesProcesso"),
            "tipoAcao": p.get("descricaoTipoAcao") or p.get("tipoAcao"),
            "situacao": p.get("descricaoSituacao") or p.get("situacao"),
            "cliente": cli_nome,
            "_id_cliente": (o.get("clientes") or [{}])[0].get("id"),
            "_pessoas": [c.get("razaoSocial") or c.get("nome")
                         for c in (o.get("clientes") or [])]}


def casar_lote(vinculo_id: str, ponta_lote: str, ids_lote: list[int],
               ponta_acervo: str, lado_lote: str = "a",
               cliente_acervo: int | None = None) -> dict:
    """Casa os `ids_lote` de `ponta_lote` contra o acervo de `ponta_acervo`."""
    t0 = time.monotonic()
    rel = {"lote": ponta_lote, "acervo": ponta_acervo, "n_lote": len(ids_lote),
           "quando": time.strftime("%Y-%m-%d %H:%M:%S"), "etapas": {}}

    lo = nextt_api.NexttClient(ponta_lote.split(":", 1)[1], timeout=180)
    lo.ensure_auth()
    ac = nextt_api.NexttClient(ponta_acervo.split(":", 1)[1], timeout=180)
    ac.ensure_auth()

    # ------------------------------------------------------------- 1. o lote
    lote = {}
    for pid in ids_lote:
        try:
            r = _proc_completo(lo, pid)
            lote[r["_chave"]] = r
        except Exception:
            pass
    rel["etapas"]["lote_lido"] = len(lote)
    if not lote:
        rel["erro"] = "nao consegui ler o lote"
        return rel

    # ------------------------------- 2. estreitar o acervo: pelos MESMOS clientes
    nomes = set()
    for r in lote.values():
        for n in (r.get("_pessoas") or []):
            if n:
                nomes.add(vinculo.norm(n))
    ids_cli = set()
    if cliente_acervo:
        ids_cli.add(int(cliente_acervo))
    else:
        for n in list(nomes)[:6]:
            try:
                d = ac._req("GET", "/api/Pessoa/ClienteSelect2Detail/%s?term=%s"
                            % (ac.slug, n[:60]))
                for x in (d.get("results") or []):
                    if vinculo.norm(x.get("text")) .startswith(n[:40]) or n[:40] in vinculo.norm(x.get("text")):
                        ids_cli.add(int(x["id"]))
            except Exception:
                pass
    rel["etapas"]["clientes_no_acervo"] = sorted(ids_cli)
    if not ids_cli:
        rel["erro"] = ("nenhum dos clientes do lote foi encontrado no acervo - sem "
                       "ancora, casar seria comparar o lote com 10 mil processos")
        return rel

    cand_ids = []
    for idc in ids_cli:
        for fin in (False, True):
            start = 0
            while True:
                d = ac.listar_processos(start, 200, finalizados=fin,
                                        extra_filtros={"idCliente": [idc]})
                data = d.get("data") or []
                if not data:
                    break
                cand_ids.extend(int(x["id"]) for x in data if x.get("id"))
                start += len(data)
                tot = d.get("recordsFiltered") or 0
                if tot and start >= tot:
                    break
    cand_ids = sorted(set(cand_ids))
    rel["etapas"]["candidatos_por_cliente"] = len(cand_ids)

    # estreita mais: mesma data de abertura do lote (barato, e corta muito)
    aberturas = {r.get("aberto") for r in lote.values() if r.get("aberto")}
    acervo = {}
    lidos = 0
    for pid in cand_ids:
        try:
            r = _proc_completo(ac, pid)
        except Exception:
            continue
        lidos += 1
        if aberturas and r.get("aberto") not in aberturas:
            continue
        acervo[r["_chave"]] = r
    rel["etapas"]["candidatos_lidos"] = lidos
    rel["etapas"]["candidatos_mesma_abertura"] = len(acervo)

    # ---------------------------------------------- 3. MEDIR o discriminador
    esc = discriminador.escolher(lote, acervo,
                                 campos=["observacoesProcesso", "numero", "tipoAcao",
                                         "situacao", "cliente", "aberto"])
    rel["discriminador"] = {k: v for k, v in esc.items()
                            if k not in ("indice_a", "indice_b")}
    if not esc.get("campo"):
        rel["erro"] = ("nenhum campo identifica os dois lados - casar aqui juntaria "
                       "registros diferentes")
        rel["segundos"] = round(time.monotonic() - t0, 1)
        return rel

    # ------------------------------------------------------------- 4. casar
    tab = pares.Tabela(vinculo_id)
    ia, ib = esc["indice_a"], esc["indice_b"]
    perfil = next(p for p in esc["perfis"] if p["campo"] == esc["campo"])
    novos = ja = pend = 0
    sem_par = []
    for valor, id_lote in ia.items():
        id_ac = ib.get(valor)
        if not id_ac:
            sem_par.append(id_lote)
            continue
        a, b = (id_lote, id_ac) if lado_lote == "a" else (id_ac, id_lote)
        # 'discriminador_medido' e nao 'assinatura': o campo nao foi escolhido no
        # desenho, foi MEDIDO contra estes registros - cobertura e unicidade dos dois
        # lados estao na evidencia. Confianca 0.92, acima do corte automatico, entao
        # nao precisa de forcar: e a medicao que autoriza, nao um override.
        r = tab.parear("processos", a, b, "discriminador_medido",
                       evidencia=("campo '%s': cobertura %.2f/%.2f, %d/%d unicos, "
                                  "%d casam" % (esc["campo"], perfil["cobertura_a"],
                                  perfil["cobertura_b"], perfil["unicos_a"],
                                  perfil["unicos_b"], esc["casam"])))
        if r["acao"] == "pareado":
            novos += 1
        elif r["acao"] == "ja_existia":
            ja += 1
        else:
            pend += 1
    rel["resultado"] = {"pareados_agora": novos, "ja_pareados": ja,
                        "pendencias": pend, "sem_par_no_acervo": len(sem_par),
                        "campo_usado": esc["campo"]}
    rel["tabela"] = tab.resumo()
    rel["segundos"] = round(time.monotonic() - t0, 1)
    return rel

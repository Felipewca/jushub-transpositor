# -*- coding: utf-8 -*-
"""backend/casamento.py - descobre quais registros das duas pontas sao o mesmo.

ENTRADA : duas pontas NEXTT (ou qualquer par que entregue 'clientes' e 'processos')
PROCESSO: casa cliente por documento, depois processo por CNJ, na ordem de dependencia
SAIDA   : pares gravados em backend/pares.py + relatorio do que ficou sem par
TELEMETRIA: pareados por metodo, ambiguos, so-de-um-lado, e o motivo de cada recusa
FALLBACK (P3): leitura incompleta de uma ponta aborta - casar contra acervo pela
               metade produziria "so existe la'" para tudo que faltou ler
IDEMPOTENTE: rodar de novo nao repareia nem duplica (a tabela recusa o repetido)

NAO CRIA NADA. So descobre e registra quem e' quem.

A ORDEM DE DEPENDENCIA NAO E' OPCIONAL

    clientes    -> documento (CPF/CNPJ)         ancora: 100% e 98% de digito valido
       |
    processos   -> CNJ quando existe            so 73% e 18% dos lados tem CNJ
       |           senao: assinatura composta   (cliente pareado + tipo + abertura)
       |
    atividades  -> (processo pareado, tipo, data)
    etapas      -> (processo pareado, data, etapa, motivo)

Processo sem cliente pareado nao tem assinatura composta - a assinatura DEPENDE do
par do cliente. Atividade sem processo pareado nao tem onde se ancorar. Inverter a
ordem nao da' erro: da' pareamento ruim, que e' pior porque nao aparece.

O QUE O ACERVO REAL DIZ (medido 2026-08-26)

    clientes    SEEACONCE 2.613 docs distintos | R.RODRIGUES 7.707
                sobreposicao 188  (7% / 2%)
                documento REPETIDO: 1 la', 36 aqui  -> esses sao ambiguos, nao pareiam
    processos   SEEACONCE 706 (458 com CNJ) | R.RODRIGUES 10.580 (~18% com CNJ)
                sobreposicao por CNJ: 69

Ou seja: os dois acervos sao quase disjuntos. O casamento acha o pouco que coincide;
o resto so ganha par quando um lado criar o registro no outro - e ai o par nasce
junto com a criacao, que e' o par mais forte que existe.
"""
from __future__ import annotations

import time

import pares
import pontas
import vinculo


def _ler(pid: str, entidade: str) -> dict:
    """{id_proprio: registro} da ponta. Levanta se a leitura falhar.

    Sempre pelo ID PROPRIO da ponta, nunca pela chave do vinculo. A primeira versao
    lia com a chave default e a ponta NEXTT, num vinculo por CNJ, DESCARTA a linha
    sem CNJ - entao os processos administrativos nem chegavam ao casamento. A guarda
    de cobertura pegou: 458 de 706 no SEEACONCE, 7.195 de 10.580 aqui.

    E o casamento e' justamente quem precisa ver TUDO: e' ele que decide, por CNJ ou
    por assinatura, quem e' par de quem. Filtrar antes de casar e' pedir para o
    resultado sair pela metade parecendo inteiro.
    """
    p = pontas.obter(pid)
    regs: dict[str, dict] = {}
    dup = 0
    chave = "nextt_id" if entidade == "processos" else "padrao"
    for r in p.ler(entidade, chave):
        k = r.get("_chave")
        if not k:
            continue
        if k in regs:
            dup += 1
            continue
        regs[k] = r
    return {"registros": regs, "linhas": len(regs), "duplicadas": dup,
            "total_declarado": getattr(p, "ultimo_total", 0) or 0}


def _indice(regs: dict, campo: str) -> tuple[dict, dict]:
    """valor -> [ids]. Devolve (unicos, ambiguos).

    Valor que aponta para MAIS DE UM registro nao serve para casar: escolher um dos
    dois seria decidir no escuro qual cadastro recebe o dado do cliente. Sai da
    peneira e vira pendencia com os ids, para alguem olhar.
    """
    por_valor: dict[str, list] = {}
    for k, r in regs.items():
        v = vinculo.norm(r.get(campo))
        if not v:
            continue
        por_valor.setdefault(v, []).append(k)
    unicos = {v: ks[0] for v, ks in por_valor.items() if len(ks) == 1}
    ambiguos = {v: ks for v, ks in por_valor.items() if len(ks) > 1}
    return unicos, ambiguos


def casar(vinculo_id: str, ponta_a: str, ponta_b: str,
          cobertura_minima: float = 0.98) -> dict:
    """Casa clientes e processos entre as duas pontas. Nao cria nada."""
    t0 = time.monotonic()
    tab = pares.Tabela(vinculo_id)
    rel = {"a": ponta_a, "b": ponta_b, "parcial": False, "erros": [],
           "quando": time.strftime("%Y-%m-%d %H:%M:%S"), "etapas": {}}

    # ---------------------------------------------------------------- leitura
    dados: dict[str, dict] = {}
    for entidade in ("clientes", "processos"):
        for lado, pid in (("a", ponta_a), ("b", ponta_b)):
            try:
                d = _ler(pid, entidade)
            except Exception as e:
                rel["parcial"] = True
                rel["erros"].append("%s/%s: %s" % (pid, entidade, str(e)[:160]))
                continue
            decl = d["total_declarado"]
            if decl and d["linhas"] < decl * cobertura_minima:
                rel["parcial"] = True
                rel["erros"].append(
                    "%s/%s leu %d de %d declarados (%.0f%%) - casar contra acervo "
                    "pela metade inventaria 'so existe do outro lado'."
                    % (pid, entidade, d["linhas"], decl, 100 * d["linhas"] / max(decl, 1)))
            dados[(lado, entidade)] = d

    if rel["parcial"]:
        rel["segundos"] = round(time.monotonic() - t0, 1)
        return rel

    # ------------------------------------------------- 1) CLIENTES por documento
    ca, cb = dados[("a", "clientes")], dados[("b", "clientes")]
    ua, amb_a = _indice(ca["registros"], "documento")
    ub, amb_b = _indice(cb["registros"], "documento")
    novos = ja = pend = 0
    for doc, ida in ua.items():
        idb = ub.get(doc)
        if not idb:
            continue
        r = tab.parear("clientes", ida, idb, "documento",
                       evidencia="documento %s" % (doc[:3] + "*" * max(0, len(doc) - 3)))
        if r["acao"] == "pareado":
            novos += 1
        elif r["acao"] == "ja_existia":
            ja += 1
        else:
            pend += 1
    # documento repetido de um lado so ja e' motivo para nao casar
    for doc in set(amb_a) | set(amb_b):
        if doc in ua or doc in ub or doc in amb_a or doc in amb_b:
            lados = []
            if doc in amb_a:
                lados.append("%s tem %d cadastros" % (ponta_a, len(amb_a[doc])))
            if doc in amb_b:
                lados.append("%s tem %d cadastros" % (ponta_b, len(amb_b[doc])))
            if (doc in amb_a and doc in ub) or (doc in amb_b and doc in ua) \
                    or (doc in amb_a and doc in amb_b):
                tab._pendencia("clientes", ",".join(amb_a.get(doc, [])),
                               ",".join(amb_b.get(doc, [])), "documento",
                               "documento repetido: " + "; ".join(lados),
                               "documento %s" % (doc[:3] + "*" * max(0, len(doc) - 3)))
                pend += 1
    rel["etapas"]["clientes"] = {
        "a": ca["linhas"], "b": cb["linhas"],
        "docs_unicos_a": len(ua), "docs_unicos_b": len(ub),
        "docs_repetidos_a": len(amb_a), "docs_repetidos_b": len(amb_b),
        "pareados_agora": novos, "ja_pareados": ja, "pendencias": pend,
        "sem_par_a": len(ua) - novos - ja, "sem_par_b": len(ub) - novos - ja}

    # ------------------------------------------------------ 2) PROCESSOS por CNJ
    pa, pb = dados[("a", "processos")], dados[("b", "processos")]

    def _cnj_idx(regs):
        por: dict[str, list] = {}
        for k, r in regs.items():
            c = vinculo.so_digitos(r.get("_cnj"))
            if len(c) == 20:
                por.setdefault(c, []).append(k)
        return ({c: ks[0] for c, ks in por.items() if len(ks) == 1},
                {c: ks for c, ks in por.items() if len(ks) > 1})

    ia, amb_pa = _cnj_idx(pa["registros"])
    ib, amb_pb = _cnj_idx(pb["registros"])
    novos = ja = pend = 0
    for cnj, ida in ia.items():
        idb = ib.get(cnj)
        if not idb:
            continue
        r = tab.parear("processos", ida, idb, "cnj", evidencia="CNJ %s" % cnj)
        if r["acao"] == "pareado":
            novos += 1
        elif r["acao"] == "ja_existia":
            ja += 1
        else:
            pend += 1
    for cnj in set(amb_pa) | set(amb_pb):
        tab._pendencia("processos", ",".join(amb_pa.get(cnj, [])),
                       ",".join(amb_pb.get(cnj, [])), "cnj",
                       "CNJ repetido no mesmo acervo", "CNJ %s" % cnj)
        pend += 1

    sem_cnj_a = pa["linhas"] - sum(len(v) for v in amb_pa.values()) - len(ia)
    sem_cnj_b = pb["linhas"] - sum(len(v) for v in amb_pb.values()) - len(ib)
    rel["etapas"]["processos"] = {
        "a": pa["linhas"], "b": pb["linhas"],
        "com_cnj_a": len(ia), "com_cnj_b": len(ib),
        "sem_cnj_a": sem_cnj_a, "sem_cnj_b": sem_cnj_b,
        "cnj_repetido_a": len(amb_pa), "cnj_repetido_b": len(amb_pb),
        "pareados_agora": novos, "ja_pareados": ja, "pendencias": pend,
        "so_em_a": len(ia) - novos - ja, "so_em_b": len(ib) - novos - ja}

    rel["tabela"] = tab.resumo()
    rel["segundos"] = round(time.monotonic() - t0, 1)
    return rel

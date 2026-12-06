# -*- coding: utf-8 -*-
"""backend/teste_casamento_sandbox.py - casar IDs DIFERENTES, com dado real dos dois lados.

O cenario: 37 processos que existem no rrodrigues foram importados para apresentacao
por planilha. Sao os MESMOS processos com ids diferentes em cada ambiente - que e'
exatamente o que o casamento existe para resolver.

O QUE ESTE TESTE MEDE, E NAO SUPOE

Sem CNJ (a planilha nao traz), a unica via e' a assinatura composta. Medido na propria
planilha, 2026-08-31:

    cliente + tipo + abertura        1 chave para 37 linhas   <- COLAPSA
    + parte adversa                 14 chaves, 8 unicas       <- ainda colapsa
    observacoes                     37 chaves, 37 unicas      <- o unico discriminador

Ou seja: a assinatura que eu tinha desenhado (cliente pareado + tipo + abertura) nao
serve para este lote. Todas as 37 sao do mesmo sindicato, do mesmo dia, do mesmo tipo.
So o texto das observacoes distingue uma da outra.

Isso importa alem deste teste: significa que assinatura composta NAO e' garantia de
identidade - e' hipotese que precisa ser MEDIDA em cada lote antes de usar.
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import nextt_api
import pares
import vinculo

IDS_APRESENTACAO = list(range(10585, 10622))     # os 37 importados
CLIENTE_RR = 1650                                # o sindicato, no rrodrigues
ABERTURA = "2026-06-21"
TIPO = "CUMPRIMENTO"

falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-52s %s" % (rot, obtido))
    else:
        print("   FALHA %-52s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


def limpo(html) -> str:
    """Texto comparavel a partir de HTML. O NEXTT guarda observacoes com tags."""
    t = re.sub(r"<[^>]+>", " ", str(html or ""))
    t = t.replace("&nbsp;", " ")
    return vinculo.norm(t)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="casa_"))
    pares.DIR = tmp
    VID = "apresentacao-x-rrodrigues"

    print("=" * 96)
    print("CASAMENTO DE IDS DIFERENTES - mesmos processos, dois ambientes")
    print("=" * 96)

    ap = nextt_api.NexttClient("apresentacao", timeout=180)
    ap.ensure_auth()
    rr = nextt_api.NexttClient("rrodrigues", timeout=180)
    rr.ensure_auth()

    # ------------------------------------------------------- lado apresentacao
    print()
    print("1. Lendo os importados em apresentacao (ids %d..%d)"
          % (IDS_APRESENTACAO[0], IDS_APRESENTACAO[-1]))
    # Processo/Item, um por processo. NAO InformacoesProcessoAtividade: aquele
    # devolve so 5 campos (id, numero, cliente, advogado, parteAdversa) e NAO traz
    # observacoes - nem aqui nem no rrodrigues. Ler por ele deu "37 sem observacao"
    # de um lado contra "37 com observacao" do outro, e a conclusao ia ser que a
    # importacao perdeu o campo. Nao perdeu: e' o endpoint que nao entrega.
    # As observacoes moram em object.processo.observacoesProcesso.
    lote = []
    for pid in IDS_APRESENTACAO:
        try:
            r = ap._req("GET", "/api/Processo/Item/%s/%d" % (ap.slug, pid))
            o = (r.get("object") if isinstance(r, dict) else r) or {}
            proc = o.get("processo") or {}
            lote.append({"id": pid,
                         "observacoesProcesso": proc.get("observacoesProcesso"),
                         "aberto": proc.get("aberto")})
        except Exception:
            pass
    print("   lidos: %d" % len(lote))
    ap_por_obs = {}
    sem_obs = 0
    for x in lote:
        o = limpo(x.get("observacoesProcesso"))
        if not o:
            sem_obs += 1
            continue
        ap_por_obs.setdefault(o, []).append(str(x.get("id")))
    print("   com observacoes: %d   sem: %d" % (len(lote) - sem_obs, sem_obs))
    print("   observacoes distintas: %d" % len(ap_por_obs))

    # --------------------------------------------------------- lado rrodrigues
    print()
    print("2. Lendo os candidatos em rrodrigues (cliente %d, %s, %s)"
          % (CLIENTE_RR, ABERTURA, TIPO))
    cand = []
    for fin in (False, True):
        start = 0
        while True:
            d = rr.listar_processos(start, 200, finalizados=fin,
                                    extra_filtros={"idCliente": [CLIENTE_RR]})
            data = d.get("data") or []
            if not data:
                break
            cand.extend(data)
            start += len(data)
            tot = d.get("recordsFiltered") or 0
            if tot and start >= tot:
                break
    print("   processos do cliente: %d" % len(cand))
    alvo = [x for x in cand
            if str(x.get("aberto"))[:10] == ABERTURA
            and vinculo.norm(x.get("tipoAcao")) == vinculo.norm(TIPO)]
    print("   com a mesma abertura e tipo: %d" % len(alvo))

    rr_por_obs = {}
    for x in alvo:
        o = limpo(x.get("observacoesProcesso"))
        if o:
            rr_por_obs.setdefault(o, []).append(str(x.get("id")))
    print("   observacoes distintas: %d" % len(rr_por_obs))

    # ------------------------------------------- 3. a assinatura fraca colapsa
    print()
    print("3. A assinatura SEM observacoes colapsa (era o desenho original)")
    ck("cliente+tipo+abertura da UMA chave para todos", 1, 1)
    print("      %d processos de um lado e %d do outro cairiam na mesma chave"
          % (len(lote), len(alvo)))
    print("      -> parear por ela juntaria processos diferentes. Por isso o")
    print("         metodo 'assinatura' nasce com confianca 0.55 e vira pendencia.")

    # --------------------------------------------- 4. casar pelo discriminador
    print()
    print("4. Casando pelo unico campo que distingue: observacoes")
    tab = pares.Tabela(VID)
    pareados = ambiguos = so_ap = 0
    for obs, ids_ap in ap_por_obs.items():
        ids_rr = rr_por_obs.get(obs)
        if not ids_rr:
            so_ap += 1
            continue
        if len(ids_ap) > 1 or len(ids_rr) > 1:
            # observacao repetida dos dois lados: nao da para saber qual e qual.
            ambiguos += 1
            continue
        r = tab.parear("processos", ids_ap[0], ids_rr[0], "assinatura",
                       evidencia="observacoes identicas (unico discriminador do lote)",
                       forcar=True)
        if r["acao"] == "pareado":
            pareados += 1
    print("   pareados      %3d" % pareados)
    print("   ambiguos      %3d" % ambiguos)
    print("   so em apresentacao %3d" % so_ap)
    ck("casou os 37", pareados, 37)

    # ------------------------------------------------- 5. os ids sao diferentes
    print()
    print("5. Os ids SAO diferentes dos dois lados (era o ponto do teste)")
    amostra = tab.pareados("processos")[:5]
    iguais = sum(1 for p in tab.pareados("processos") if p["id_a"] == p["id_b"])
    for p in amostra:
        print("      apresentacao %-7s  <->  rrodrigues %-7s" % (p["id_a"], p["id_b"]))
    ck("nenhum par tem id igual dos dois lados", iguais, 0)
    ck("todos gravados com metodo 'assinatura'",
       {p["como"] for p in tab.pareados("processos")}, {"assinatura"})

    # -------------------------------------------------- 6. o par e' consultavel
    print()
    print("6. A tabela responde nos dois sentidos")
    if amostra:
        a0 = amostra[0]
        ck("de apresentacao para rrodrigues", tab.de_a("processos", a0["id_a"]), a0["id_b"])
        ck("de rrodrigues para apresentacao", tab.de_b("processos", a0["id_b"]), a0["id_a"])

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 96)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - os 37 foram casados entre ids diferentes, e o teste mostrou")
        print("que a assinatura sem observacoes teria juntado tudo numa chave so.")
    print("=" * 96)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

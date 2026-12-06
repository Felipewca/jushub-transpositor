# -*- coding: utf-8 -*-
"""backend/casar_atividades.py - casa atividades DENTRO de cada processo ja pareado.

ENTRADA : um vinculo com processos ja pareados
PROCESSO: para cada par de processo, le as atividades dos dois lados e casa por
          assinatura de conteudo; empates sao casados em ordem
SAIDA   : pares de atividades em backend/pares.py
TELEMETRIA: casadas, empatadas, so de um lado, e por processo
FALLBACK (P3): processo sem par nao entra - atividade so existe dentro de um processo
IDEMPOTENTE: par ja existente nao e' regravado

POR QUE ATIVIDADE NAO SE CASA COMO PROCESSO

Processo tinha um discriminador: as observacoes eram unicas nas 37 linhas. Atividade
nao tem, e nao e' defeito do dado - e' a natureza dela. Medido em 2026-08-31, no
processo 10585 do espelho: DUAS atividades identicas em tipo, descricao, prazo,
inicio, responsavel e etapa. Nao ha' campo que as separe, e nao deveria haver: sao
duas ocorrencias da mesma tarefa.

A saida e' aceitar isso em vez de inventar identidade. Duas atividades identicas sao
INTERCAMBIAVEIS: casar a primeira com a primeira e a segunda com a segunda nao erra,
porque nao ha' o que errar - qualquer atribuicao produz o mesmo resultado.

O que NAO se pode e' casar por posicao quando elas NAO sao identicas. Por isso o
casamento e' por assinatura primeiro, e a ordem so desempata dentro de um mesmo
grupo de assinatura.

A ANCORA E' O PROCESSO

Atividade nao existe solta. Casar 46 mil atividades de um lado contra 46 mil do outro
seria caro e errado; casar as N de um processo contra as N do processo PAREADO e'
barato e certo. Por isso o processo tem que estar pareado antes - e o que nao estiver
simplesmente nao entra.
"""
from __future__ import annotations

import time
from collections import defaultdict

import pares
import pontas
import vinculo

# Campos que formam a assinatura. Nao entram: id (local de cada instalacao),
# dataCadastro (momento em que foi digitada, diferente por ambiente) e status
# (derivado da data corrente - 'HOJE' vira 'ATRASADA' amanha sozinho).
CAMPOS_ASSINATURA = ("tipo", "descricao", "prazo", "inicio", "etapa")


def _assinatura(a: dict) -> str:
    return "|".join(vinculo.norm(a.get(c)) for c in CAMPOS_ASSINATURA)


def casar(vinculo_id: str, ponta_a: str, ponta_b: str,
          limite_processos: int | None = None) -> dict:
    t0 = time.monotonic()
    tab = pares.Tabela(vinculo_id)
    pa, pb = pontas.obter(ponta_a), pontas.obter(ponta_b)

    procs = sorted(tab.pareados("processos"), key=lambda x: int(x["id_a"]))
    if limite_processos:
        procs = procs[:limite_processos]

    rel = {"vinculo": vinculo_id, "processos_pareados": len(procs),
           "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
           "casadas": 0, "por_assinatura_unica": 0, "por_ordem_no_empate": 0,
           "so_em_a": 0, "so_em_b": 0, "ja_pareadas": 0, "pendencias": 0,
           "processos_com_atividade": 0, "atividades_a": 0, "atividades_b": 0}

    for p in procs:
        ats_a = list(pa.ler_atividades_de([p["id_a"]]))
        ats_b = list(pb.ler_atividades_de([p["id_b"]]))
        if not ats_a and not ats_b:
            continue
        rel["processos_com_atividade"] += 1
        rel["atividades_a"] += len(ats_a)
        rel["atividades_b"] += len(ats_b)

        ga, gb = defaultdict(list), defaultdict(list)
        for a in ats_a:
            ga[_assinatura(a)].append(a)
        for b in ats_b:
            gb[_assinatura(b)].append(b)

        for assin, lista_a in ga.items():
            lista_b = gb.get(assin) or []
            if not lista_b:
                rel["so_em_a"] += len(lista_a)
                continue
            # empate: identicas sao intercambiaveis, entao a ordem serve
            empate = len(lista_a) > 1 or len(lista_b) > 1
            for a, b in zip(lista_a, lista_b):
                r = tab.parear("atividades", a["_chave"], b["_chave"],
                               "discriminador_medido",
                               evidencia=("dentro do processo %s/%s; assinatura de %d "
                                          "campos%s" % (p["id_a"], p["id_b"],
                                                        len(CAMPOS_ASSINATURA),
                                                        "; empate resolvido por ordem"
                                                        if empate else "")))
                if r["acao"] == "pareado":
                    rel["casadas"] += 1
                    rel["por_ordem_no_empate" if empate else "por_assinatura_unica"] += 1
                elif r["acao"] == "ja_existia":
                    rel["ja_pareadas"] += 1
                else:
                    rel["pendencias"] += 1
            sobra_a, sobra_b = len(lista_a) - len(lista_b), len(lista_b) - len(lista_a)
            if sobra_a > 0:
                rel["so_em_a"] += sobra_a
            if sobra_b > 0:
                rel["so_em_b"] += sobra_b
        for assin, lista_b in gb.items():
            if assin not in ga:
                rel["so_em_b"] += len(lista_b)

    rel["segundos"] = round(time.monotonic() - t0, 1)
    rel["tabela"] = tab.resumo()
    return rel

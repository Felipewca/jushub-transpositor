# -*- coding: utf-8 -*-
"""backend/discriminador.py - qual campo distingue estes registros? Medir, nao supor.

ENTRADA : dois conjuntos de registros (os candidatos a par)
PROCESSO: mede, campo a campo, quantos valores distintos e quantos UNICOS existem
SAIDA   : o campo (ou combinacao) que identifica, com o numero que sustenta a escolha
TELEMETRIA: cobertura, distintos e unicos de cada candidato, dos DOIS lados
FALLBACK (P3): nenhum candidato identifica -> devolve None e diz por que. Nao escolhe
               o "menos pior": parear por campo que nao identifica junta registro errado
IDEMPOTENTE: e' medicao pura, nao grava nada

POR QUE ISTO EXISTE

O desenho original do casamento tinha uma assinatura fixa - cliente + tipo de acao +
data de abertura - com confianca 0.55. Parecia razoavel. O primeiro lote real
desmontou (2026-08-31, 37 processos de um sindicato importados para apresentacao):

    cliente + tipo + abertura        1 chave para 37 registros
    + parte adversa                 14 chaves, 8 unicas
    observacoes                     37 chaves, 37 unicas

Todos do mesmo sindicato, do mesmo dia, do mesmo tipo. A assinatura "razoavel"
colapsava 37 processos diferentes numa chave so - e parear por ela teria juntado
processo de um trabalhador com o de outro.

A licao nao e' "usar observacoes". E' que **assinatura composta e' hipotese, nao
identidade** - e qual campo discrimina muda a cada lote. Entao mede-se antes, com o
proprio lote na mao, em vez de escolher no desenho.

O QUE E' UM DISCRIMINADOR BOM

  cobertura   preenchido em ~todos os registros dos dois lados
  unicidade   cada valor aparece UMA vez de cada lado
  cruzamento  os valores dos dois lados se encontram (senao identifica mas nao casa)

Os tres juntos. Cobertura alta com unicidade baixa nao serve (a data de abertura tem
100% de cobertura e 1 valor distinto). Unicidade alta sem cruzamento tambem nao (um id
interno e' unico dos dois lados e nunca coincide).
"""
from __future__ import annotations

import re

import vinculo

# Campos que NUNCA servem de discriminador, por mais unicos que sejam: sao o id
# local de cada instalacao, e o problema todo e' que eles nao coincidem.
NUNCA = {"id", "_chave", "_nextt_id", "idCliente", "idProcesso"}


def texto(v) -> str:
    """Normaliza para comparar, tirando marcacao. O NEXTT guarda HTML em campo livre."""
    t = re.sub(r"<[^>]+>", " ", str(v if v is not None else ""))
    t = t.replace("&nbsp;", " ")
    return vinculo.norm(t)


def _perfil(regs: dict, campo: str) -> dict:
    """Cobertura, distintos e unicos de um campo num conjunto."""
    por_valor: dict[str, list] = {}
    vazios = 0
    for k, r in regs.items():
        v = texto(r.get(campo))
        if not v:
            vazios += 1
            continue
        por_valor.setdefault(v, []).append(k)
    n = len(regs)
    unicos = {v: ks[0] for v, ks in por_valor.items() if len(ks) == 1}
    return {"total": n, "preenchidos": n - vazios,
            "cobertura": (n - vazios) / n if n else 0.0,
            "distintos": len(por_valor), "unicos": len(unicos),
            "indice": unicos, "repetidos": {v: ks for v, ks in por_valor.items()
                                            if len(ks) > 1}}


def avaliar(a: dict, b: dict, campos: list[str] | None = None,
            cobertura_minima: float = 0.95) -> list[dict]:
    """Perfil de cada campo candidato, nos dois lados, ordenado pelo que mais casa."""
    if campos is None:
        campos = sorted((set().union(*(set(r) for r in a.values())) if a else set())
                        & (set().union(*(set(r) for r in b.values())) if b else set()))
    saida = []
    for c in campos:
        if c in NUNCA or c.startswith("_"):
            continue
        pa, pb = _perfil(a, c), _perfil(b, c)
        comuns = set(pa["indice"]) & set(pb["indice"])
        saida.append({
            "campo": c,
            "cobertura_a": round(pa["cobertura"], 3), "cobertura_b": round(pb["cobertura"], 3),
            "distintos_a": pa["distintos"], "distintos_b": pb["distintos"],
            "unicos_a": pa["unicos"], "unicos_b": pb["unicos"],
            "repetidos_a": len(pa["repetidos"]), "repetidos_b": len(pb["repetidos"]),
            "casam": len(comuns),
            "serve": bool(comuns) and pa["cobertura"] >= cobertura_minima
                     and pb["cobertura"] >= cobertura_minima,
            "_indice_a": pa["indice"], "_indice_b": pb["indice"],
        })
    saida.sort(key=lambda x: (-x["casam"], -x["unicos_a"]))
    return saida


def escolher(a: dict, b: dict, campos: list[str] | None = None,
             cobertura_minima: float = 0.95) -> dict:
    """O melhor discriminador, ou a recusa explicita.

    Recusa em vez de escolher o menos pior: um campo que casa 8 de 37 nao e' um
    discriminador fraco, e' um gerador de par errado para os outros 29.
    """
    perfis = avaliar(a, b, campos, cobertura_minima)
    bons = [p for p in perfis if p["serve"]]
    if not bons:
        return {"campo": None, "motivo": "nenhum campo identifica dos dois lados",
                "perfis": [{k: v for k, v in p.items() if not k.startswith("_")}
                           for p in perfis[:8]]}
    melhor = bons[0]
    return {"campo": melhor["campo"], "casam": melhor["casam"],
            "indice_a": melhor["_indice_a"], "indice_b": melhor["_indice_b"],
            "perfis": [{k: v for k, v in p.items() if not k.startswith("_")}
                       for p in perfis[:8]]}

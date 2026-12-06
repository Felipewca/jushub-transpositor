"""backend/benchmark.py - casos de ERRO REAL viram teste permanente.

ENTRADA : data/corpus/casos/casos.json + os documentos que os casos apontam
PROCESSO: roda o pipeline de leitura/classificacao/extracao em cada caso
SAIDA   : PASSOU / FALHOU por caso, com o que era esperado e o que veio
TELEMETRIA: quantos casos, quantos passam, quais regrediram
FALLBACK (P3): documento ausente vira PULADO, nao derruba a suite
IDEMPOTENTE: so le - nunca escreve no corpus nem nas autuacoes

POR QUE ESTE ARQUIVO EXISTE

Cada caso aqui e' um defeito que CHEGOU NO USUARIO. Nao sao exemplos inventados para
ilustrar o codigo: sao as respostas erradas que o bot mandou, e a asserção e' o que ele
deveria ter mandado.

O placar que interessa nao e' 'quantos campos extraiu' - essa medida ja se mostrou
invertida (a versao do extrator de RG que achava 7 campos punha lixo no nome do cliente,
e a que achava 4 estava certa). O placar e': 'os erros conhecidos voltaram?'.

COMO ESCREVER UM CASO

Afirme o que tem que ser VERDADE, nunca o valor exato de um campo de cliente - o arquivo
de casos e' versionavel e nao pode carregar PII. Formas disponiveis:

    tipo_esperado        : classificacao que o documento tem que receber
    tipo_proibido        : classificacao que ele NAO pode receber
    campo_presente       : o campo tem que sair com algum valor
    campo_ausente        : o campo NAO pode sair (era lixo que vazava)
    campo_nao_contem     : o valor do campo nao pode conter este trecho
    min_achados          : piso de campos extraidos
    nome_arquivo         : com que nome classificar (vazio = testa o caminho de TEXTO)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import config
import docs_texto
import extracao

CASOS = config.ROOT / "data" / "corpus" / "casos" / "casos.json"


def _valor(achados, campo):
    v = [a["valor"] for a in achados if a["campo"] == campo and a.get("valor")]
    return v[0] if v else ""


def rodar_caso(c: dict) -> dict:
    doc = config.ROOT / c["documento"]
    if not doc.exists():
        return {"id": c["id"], "estado": "PULADO", "motivo": "documento ausente"}

    texto = docs_texto.extrair(str(doc))["texto"]
    nome = c.get("nome_arquivo", "")           # vazio = so o texto decide
    cls = extracao.classificar(nome, texto)
    out = extracao.extrair_achados(nome, texto)
    ach = out["achados"]

    falhas = []
    if "tipo_esperado" in c and cls["tipo"] != c["tipo_esperado"]:
        falhas.append("tipo={} (esperado {})".format(cls["tipo"], c["tipo_esperado"]))
    if "tipo_proibido" in c and cls["tipo"] == c["tipo_proibido"]:
        falhas.append("tipo={} e' PROIBIDO".format(cls["tipo"]))
    for campo in c.get("campo_presente", []):
        if not _valor(ach, campo):
            falhas.append("{} ausente".format(campo))
    for campo in c.get("campo_ausente", []):
        if _valor(ach, campo):
            falhas.append("{} presente e nao devia".format(campo))
    for campo, trecho in (c.get("campo_nao_contem") or {}).items():
        v = extracao._up(_valor(ach, campo))
        if trecho and extracao._up(trecho) in v:
            falhas.append("{} contem {!r}".format(campo, trecho))
    # CAMPO distinto, nao achado: dois extratores produzindo o mesmo campo nao sao
    # dois campos, e o piso passaria por inflacao (medido em 2026-08-25).
    n_campos = len({a["campo"] for a in ach})
    if "min_achados" in c and n_campos < c["min_achados"]:
        falhas.append("{} campos (minimo {})".format(n_campos, c["min_achados"]))

    return {"id": c["id"], "estado": "FALHOU" if falhas else "PASSOU",
            "motivo": "; ".join(falhas), "tipo": cls["tipo"], "n_achados": len(ach)}


def rodar() -> dict:
    if not CASOS.exists():
        return {"erro": "sem casos em {}".format(CASOS)}
    casos = json.loads(CASOS.read_text(encoding="utf-8"))
    res = [rodar_caso(c) for c in casos]
    return {
        "total": len(res),
        "passou": sum(1 for r in res if r["estado"] == "PASSOU"),
        "falhou": sum(1 for r in res if r["estado"] == "FALHOU"),
        "pulado": sum(1 for r in res if r["estado"] == "PULADO"),
        "casos": res,
    }


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    r = rodar()
    if "erro" in r:
        print(r["erro"])
        return 1
    casos = {c["id"]: c for c in json.loads(CASOS.read_text(encoding="utf-8"))}
    print("=" * 78)
    print("BENCHMARK DE ERRO - cada caso e' um defeito que chegou no usuario")
    print("=" * 78)
    for x in r["casos"]:
        marca = {"PASSOU": "  ok  ", "FALHOU": " FALHA", "PULADO": " pulado"}[x["estado"]]
        print("%s  %-34s %s" % (marca, x["id"], casos[x["id"]].get("porque", "")[:34]))
        if x["motivo"]:
            print("          -> %s" % x["motivo"])
    print("-" * 78)
    print("%d casos: %d passou, %d falhou, %d pulado"
          % (r["total"], r["passou"], r["falhou"], r["pulado"]))
    return 1 if r["falhou"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

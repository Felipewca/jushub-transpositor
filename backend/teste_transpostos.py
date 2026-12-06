# -*- coding: utf-8 -*-
"""teste_transpostos.py - registro de processos ja gravados (cobre processo SEM CNJ). OFFLINE.

Rodar:  python teste_transpostos.py   (de dentro de backend/)

Caso real (2026-11-16): simulacao rrodrigues -> apresentacao com 15 processos recem-autuados, todos
SEM CNJ. A conferencia por CNJ nao consegue dizer "ja existe": rodar de novo duplicaria tudo.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import previa  # noqa: E402
import transpostos  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


transpostos.ARQ = Path(tempfile.mkdtemp()) / "transpostos_teste.json"     # o real nao e' tocado


def sessao():
    linhas = [{"Id": i, "Numero_Processo_CNJ": ""} for i in (1, 2, 3)]
    return {"origem": "rrodrigues", "destino": "apresentacao", "processos": linhas,
            "consolidado": [{"proc_id": 11000 + i, "processo": {"Id": i}} for i in (1, 2, 3)]}


print("registrar()")
confere("registra 2 ids novos", transpostos.registrar("rrodrigues", "apresentacao", [11001, 11002], "s1") == 2)
confere("idempotente: de novo nao muda", transpostos.registrar("rrodrigues", "apresentacao", [11001, 11002], "s2") == 0)
confere("outro destino nao se mistura", transpostos.ja_gravados("rrodrigues", "seeaconce") == {})

print("completar_conferencia() + marcar_existentes()")
s = sessao()
cnjs = {str(i): {"existe": None, "sem_cnj": True} for i in (1, 2, 3)}
confere("marca 2 de 3 pelo registro", transpostos.completar_conferencia(s, cnjs) == 2)
confere("o 3o (nunca gravado) continua sem resposta", cnjs["3"].get("sem_cnj") is True)
confere("nao conta como 'sem CNJ' alem de 'existe'", "sem_cnj" not in cnjs["1"] and cnjs["1"]["existe"] is True)
previa.marcar_existentes(s, cnjs)
marc = [bool(r.get("_ja_existe")) for r in s["processos"]]
confere("o import vai PULAR os 2 ja gravados", marc == [True, True, False], marc)
confere("a marca diz que veio do registro", s["processos"][0].get("_match_por") == "registro")
confere("outra origem nao e' afetada", transpostos.completar_conferencia(dict(sessao(), origem="seeaconce"),
        {"1": {"existe": None, "sem_cnj": True}}) == 0)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

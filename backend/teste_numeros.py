# -*- coding: utf-8 -*-
"""teste_numeros.py - numeros da planilha no formato que o NEXTT le. OFFLINE.

Rodar:  python teste_numeros.py   (de dentro de backend/)

Caso real (2026-11-16): honorarios gravados x10 em apresentacao - "9000.0" virou 90000 e "30.0" virou 300,
porque o destino trata o ponto como separador de milhar.
"""
from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

import mapper  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


n = mapper._num
confere("9000.0 vai como 9000 (nao 90000)", n(9000.0) == "9000", n(9000.0))
confere("30.0 vai como 30", n(30.0) == "30")
confere("zero vai como 0", n(0.0) == "0")
confere("vazio fica vazio", n(None) == "" and n("") == "")
confere("fracionario com virgula e 2 casas", n(1234.5) == "1234,50", n(1234.5))
confere("nunca sai ponto decimal", all("." not in n(x) for x in (0.2, 20.0, 5000.0, 1234.567, 99.99)))
confere("texto que nao e' numero passa intacto", n("abc") == "abc")
confere("numero como texto tambem", n("9000.0") == "9000")

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

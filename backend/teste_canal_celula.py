# -*- coding: utf-8 -*-
"""Canal do Telegram na célula do hub (05/12/2026, D-T4) — offline, não grava nada.

    python teste_canal_celula.py

Confere só o que a célula muda no canal: o endereço da API (TRANSP_TELEGRAM_API, para o ensaio com Telegram falso),
o link devolvido ao remetente (TRANSP_URL_PUBLICA) e que, sem as variáveis, tudo fica como na 8770.
O caminho inteiro (bot → autuação → OCR → resposta) é provado no ensaio da célula simulada
(deploy/transpositor/ensaio_t4_canal.sh no NEURAL LEGIS).
"""
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
for v in ("TRANSP_TELEGRAM_API", "TRANSP_URL_PUBLICA"):
    os.environ.pop(v, None)
os.environ["TELEGRAM_BOT_TOKEN"] = "123:ficticio"

import canal_mensageria as cm  # noqa: E402

FALHAS = []


def ck(nome, obtido, esperado):
    ok = obtido == esperado
    print(("  ok    " if ok else "  FALHA ") + nome + ("" if ok else f": {obtido!r} != {esperado!r}"))
    if not ok:
        FALHAS.append(nome)


print("sem as variáveis da célula (como na 8770)")
d = cm.DriverTelegram({})
ck("API de verdade", d.API, "https://api.telegram.org")
ck("base com o token", d.base, "https://api.telegram.org/bot123:ficticio")
cfg_orig = cm.cfg
cm.cfg = lambda: {"url_publica": "http://127.0.0.1:8770/"}
ck("link vem do mensageria.json", cm._link_da_tela("abc"), "http://127.0.0.1:8770/?autuacao=abc")

print("com as variáveis da célula")
os.environ["TRANSP_TELEGRAM_API"] = "http://telegram-falso:8081/"
os.environ["TRANSP_URL_PUBLICA"] = "https://transpositor.rrhub.cloud"
d = cm.DriverTelegram({})
ck("API do ensaio", d.API, "http://telegram-falso:8081")
ck("base do ensaio", d.base, "http://telegram-falso:8081/bot123:ficticio")
ck("a classe continua apontando para o de verdade", cm.DriverTelegram.API, "https://api.telegram.org")
ck("link vem do hub, não do mensageria.json", cm._link_da_tela("abc"),
   "https://transpositor.rrhub.cloud/?autuacao=abc")
cm.cfg = lambda: {}
ck("sem url no mensageria.json também", cm._link_da_tela("x"), "https://transpositor.rrhub.cloud/?autuacao=x")
cm.cfg = cfg_orig

print()
print("tudo ok" if not FALHAS else f"{len(FALHAS)} falha(s): {FALHAS}")
sys.exit(1 if FALHAS else 0)

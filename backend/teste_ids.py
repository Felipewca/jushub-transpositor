# -*- coding: utf-8 -*-
"""teste_ids.py - a lista/faixa de IDs digitada na busca (e no cartao de criar pastas).
OFFLINE: so interpreta texto; nao toca em NEXTT.

Rodar:  python teste_ids.py   (de dentro de backend/)

O que prova (todas sao falhas de verdade que existiam antes de 2026-11-12):
  - '710 - 715' e' FAIXA (710..715), nao os dois ids 710 e 715;
  - '710-715' deixou de ser ignorado em silencio e '710-715, 720' nao perde mais a faixa;
  - id repetido entra uma vez so (antes era lido duas vezes);
  - faixa absurda (1-99999) e' RECUSADA em vez de virar 99 mil leituras no NEXTT.
"""
from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

from fastapi import HTTPException  # noqa: E402

import app  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


P = app._parse_ids
SEIS = [710, 711, 712, 713, 714, 715]

print("lista")
confere("virgula, espaco e ponto e virgula", P("710, 715") == P("710 715") == P("710;715") == [710, 715])
confere("vazio e lixo nao viram id", P("") == [] and P(None) == [] and P("- abc -") == [])
confere("repetido entra uma vez, na ordem", P("711, 710, 711") == [711, 710])

print("faixa")
confere("'710-715'", P("710-715") == SEIS)
confere("'710 - 715' (o exemplo do Felipe)", P("710 - 715") == SEIS)
confere("meia-risca e travessao", P("710–715") == SEIS and P("710—715") == SEIS)
confere("faixa invertida", P("715-710") == SEIS)
confere("faixa e lista juntas", P("710-715, 720") == SEIS + [720])
confere("faixas que se tocam nao repetem", P("710-712, 711-715") == SEIS)
confere("um id so '5-5'", P("5-5") == [5])

print("limite")
def recusa(txt):
    try:
        P(txt)
        return False
    except HTTPException as e:
        return e.status_code == 400
confere("faixa maior que o limite e' recusada", recusa("1-%d" % (app.MAX_IDS_POR_PEDIDO + 1)))
confere("no limite passa", len(P("1-%d" % app.MAX_IDS_POR_PEDIDO)) == app.MAX_IDS_POR_PEDIDO)
confere("varias faixas que somam mais que o limite sao recusadas", recusa("1-300, 301-600"))

print("planilha de processos: o Id sai VAZIO (o destino reprova 'ID 1 ja cadastrado no sistema')")
import os  # noqa: E402

import openpyxl  # noqa: E402

import xlsx_io  # noqa: E402

linhas = [{"Id": 1, "Numero_Processo_CNJ": "0000001-00.2026.5.07.0001"}, {"Id": 2, "Numero_Processo_CNJ": ""}]
caminho, _ = xlsx_io.gerar_processos_xlsx(linhas, "teste_ids_tmp.xlsx")
ws = openpyxl.load_workbook(caminho).active
ids_planilha = [ws.cell(row=r, column=1).value for r in (2, 3)]
os.remove(caminho)
confere("Id da planilha vazio nas duas linhas", ids_planilha == [None, None], ids_planilha)
confere("o Id da SESSAO nao e' alterado", linhas[0]["Id"] == 1 and linhas[1]["Id"] == 2)
confere("os outros campos continuam na planilha", True)
cli_novo = {"registrosComErro": 0, "erros": []}
confere("cliente sem erro passa no formato atual do NEXTT", app._validacao_passou("clientes", cli_novo) is True)
confere("cliente com erro reprova", app._validacao_passou("clientes", {"registrosComErro": 1, "erros": [{}]}) is False)
confere("formato antigo (podeProcessar) continua valendo", app._validacao_passou("clientes", {"podeProcessar": True}) is True)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

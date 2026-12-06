# -*- coding: utf-8 -*-
"""teste_exigencias.py - campos obrigatorios checados ANTES de gravar. OFFLINE.

Rodar:  python teste_exigencias.py   (de dentro de backend/)

Caso real (2026-11-12): o processo 11000 passou na VALIDACAO do NEXTT sem Etapa e foi recusado so na
GRAVACAO ("Preencha corretamente o campo 'Etapa processual'"). O destino revela uma exigencia por vez.
Prova que a checagem local lista TUDO de uma vez, preenche no plano e no consolidado, explica a recusa em
portugues e APRENDE a exigencia nova - sem nunca escrever no arquivo de aprendizado real.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import exigencias  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


# o arquivo de aprendizado do teste e' temporario: o real (config/) nao e' tocado
exigencias.ARQ = Path(tempfile.mkdtemp()) / "exigencias_teste.json"


def sessao():
    pr = {"Id": "1", "Numero_Processo_CNJ": "", "Cliente_01": "SINDICATO X", "Qualificacao_do_Cliente_01": "RECLAMANTE",
          "Advogados": "FULANO", "Unidade": "MATRIZ", "Situacao": "EM MESA", "Tipo_Acao": "CUMPRIMENTO",
          "Etapa": "", "Motivo_Etapa": ""}
    ja = dict(pr, Id="2", Etapa="", _ja_existe=True)
    return {"processos": [pr, ja], "consolidado": [{"proc_id": 11000, "processo": copy.deepcopy(pr)}]}


print("verificar()")
s = sessao()
r = exigencias.verificar(s)
cols = {g["coluna"]: g for g in r["por_campo"]}
confere("acusa a Etapa como obrigatoria CONFIRMADA", cols["Etapa"]["certeza"] == "confirmado", cols.get("Etapa"))
confere("acusa o Motivo como provavel (avisa, nao bloqueia sozinho)", cols["Motivo_Etapa"]["certeza"] == "provavel")
confere("lista TUDO de uma vez (nao so o primeiro)", set(cols) == {"Etapa", "Motivo_Etapa"}, set(cols))
confere("o que o destino ja tem fica de fora (_ja_existe)", cols["Etapa"]["n"] == 1 and cols["Etapa"]["ids"] == ["1"])
confere("com Etapa faltando, bloqueia", r["bloqueia"] is True)
confere("traz o processo de origem (11000) para a tela", r["problemas"][0]["proc_origem"] == 11000, r["problemas"][0])

print("preencher()")
out = exigencias.preencher(s, "Etapa", "ACORDO EXTRAJUDICIAL HOMOLOGADO")
confere("preenche o processo a gravar e nao o ja existente", out["n_linhas"] == 1 and s["processos"][1]["Etapa"] == "")
confere("preenche o consolidado tambem", s["consolidado"][0]["processo"]["Etapa"] == "ACORDO EXTRAJUDICIAL HOMOLOGADO")
r2 = exigencias.verificar(s)
confere("depois de preencher a Etapa, deixa de bloquear", r2["bloqueia"] is False and [g["coluna"] for g in r2["por_campo"]] == ["Motivo_Etapa"])
confere("so_vazios: nao sobrescreve o que ja tem", exigencias.preencher(s, "Etapa", "OUTRA")["n_linhas"] == 0
        and s["processos"][0]["Etapa"] == "ACORDO EXTRAJUDICIAL HOMOLOGADO")
for ruim in ("Id", "Coluna_Que_Nao_Existe"):
    try:
        exigencias.preencher(s, ruim, "x")
        confere("recusa coluna " + ruim, False)
    except ValueError:
        confere("recusa coluna " + ruim, True)
try:
    exigencias.preencher(s, "Motivo_Etapa", "  ")
    confere("recusa valor em branco", False)
except ValueError:
    confere("recusa valor em branco", True)

print("explicar() / aprender()")
msg = "POST /api/ImportacaoDados/DadosProcessoExcel/apresentacao -> 400: Erro na importação: Preencha corretamente o campo 'Etapa processual'"
ex = exigencias.explicar(msg)
confere("traduz a recusa e aponta a coluna", ex["coluna"] == "Etapa" and "Etapa processual" in ex["explicacao"], ex)
confere("'ID 1 ja cadastrado' aponta a coluna Id", exigencias.explicar("400: ID 1 já cadastrado no sistema")["coluna"] == "Id")
confere("erro desconhecido nao some: e' dito como desconhecido", "ainda não conhece" in exigencias.explicar("erro novo qualquer")["explicacao"])
confere("aprende a coluna conhecida", exigencias.aprender(msg) == "Etapa")
novo = "Erro na importação: Preencha corretamente o campo 'Natureza do bicho'"
confere("exigencia NOVA entra no catalogo (coluna provisoria)", exigencias.aprender(novo) == "?Natureza do bicho")
exigencias.aprender(novo)
dados = json.loads(exigencias.ARQ.read_text(encoding="utf-8"))
confere("grava cada exigencia uma vez so (idempotente)", list(dados["processos"]).count("?Natureza do bicho") == 1)
confere("exigencia aprendida vira regra CONFIRMADA", any(g["coluna"] == "?Natureza do bicho" and g["certeza"] == "confirmado"
                                                       for g in exigencias.regras("processos")))
confere("sem nenhuma mensagem de campo, nao aprende nada", exigencias.aprender("falha de rede") is None)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

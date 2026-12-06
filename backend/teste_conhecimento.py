# -*- coding: utf-8 -*-
"""teste_conhecimento.py - a base de conhecimento esta integra, nao vaza dado de cliente e responde. OFFLINE.

Rodar:  python teste_conhecimento.py   (de dentro de backend/)
"""
from __future__ import annotations

import json
import sys

sys.stdout.reconfigure(encoding="utf-8")

import conhecimento as kb  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


m = kb.manifesto()
docs = m.get("documentos") or []
print("manifesto")
confere("o manifesto existe e tem documentos", len(docs) >= 8, len(docs))
faltam = [d["caminho"] for d in docs if not kb.ler(d["caminho"])["ok"]]
confere("todo documento do manifesto existe", not faltam, faltam)
sem_campo = [d.get("caminho") for d in docs if not (d.get("titulo") and d.get("ambientes") and d.get("tarefas") and d.get("responde"))]
confere("todo documento diz titulo, ambientes, tarefas e o que responde", not sem_campo, sem_campo)
fora_do_manifesto = sorted(str(p.relative_to(kb.RAIZ)).replace("\\", "/") for p in kb.RAIZ.rglob("*.md")
                           if not str(p.relative_to(kb.RAIZ)).replace("\\", "/").startswith(("_scripts/", "_dados/"))
                           and str(p.relative_to(kb.RAIZ)).replace("\\", "/") not in {d["caminho"] for d in docs})
confere("nenhum .md fora do manifesto (a IA nao acharia)", not fora_do_manifesto, fora_do_manifesto)
confere("as tarefas do manifesto sao conhecidas", all(set(d["tarefas"]) <= set(kb.TAREFAS) for d in docs))

print("privacidade")
vazou = kb.auditar_privacidade()
confere("nenhum CPF, CNPJ, CNJ, e-mail ou telefone na base", not vazou, vazou[:5])

print("seguranca de caminho")
confere("recusa '..'", not kb.ler("../config/tenants.json")["ok"])
confere("recusa caminho absoluto", not kb.ler("C:/Windows/win.ini")["ok"])
confere("recusa extensao que nao e md/json", not kb.ler("manifesto.txt")["ok"])

print("consulta")
ctx = kb.contexto("seeaconce", "rrodrigues", "edicao_texto", 30000)
confere("contexto de edicao de texto traz documentos", len(ctx["documentos"]) >= 2 and ctx["caracteres"] > 1000, ctx["documentos"])
confere("respeita o orcamento", ctx["caracteres"] <= 30000)
ctx2 = kb.contexto("seeaconce", "rrodrigues", "transposicao", 3000)
confere("orcamento curto deixa de fora e diz o que ficou", ctx2["caracteres"] <= 3000 and ctx2["fora"], ctx2["fora"][:2])
confere("o ambiente certo entra no contexto", any("seeaconce" in d["caminho"] for d in kb.contexto("seeaconce", "rrodrigues", "geral", 80000)["documentos"]))
confere("o ambiente de fora nao entra", not any("sintracondce/" in d["caminho"] for d in kb.contexto("seeaconce", "rrodrigues", "geral", 80000)["documentos"]))
confere("busca acha por palavra sem acento", len(kb.buscar("observacao maiuscula")) >= 1)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

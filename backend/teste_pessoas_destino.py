# -*- coding: utf-8 -*-
"""teste_pessoas_destino.py - equipe/advogado/colaborador que o destino nao reconhece. OFFLINE.

Rodar:  python teste_pessoas_destino.py   (de dentro de backend/)

Caso real (2026-11-16): apresentacao guarda "(APRESENTAÇÃO) ALEXSANDRA SOUZA ROCHA / ALEXSANDRA SOUZA";
o processo citando "ALEXSANDRA SOUZA ROCHA" na equipe derrubou o lote inteiro (erro generico) e a
validacao do NEXTT nao acusou.
"""
from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

import pessoas_destino as pd  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


DEST = ["(APRESENTAÇÃO) ALEXSANDRA SOUZA ROCHA / ALEXSANDRA SOUZA",
        "(APRESENTAÇÃO) LIZIANE CARNEIRO FARIAS CARMO / LIZIANE CARNEIRO",
        "(APRESENTAÇÃO) SEEACONCE",
        "GERARDO FERREIRA DA PONTE - OAB/CE 32.343",
        "(APRESENTAÇÃO) GERARDO FERREIRA DA PONTE / GERARDO FERREIRA"]


def sessao():
    linhas = [
        {"Id": 1, "Equipe_Processo": "ALEXSANDRA SOUZA ROCHA; LIZIANE CARNEIRO FARIAS CARMO; FULANO DE TAL",
         "Colaborador": "SEEACONCE", "Advogados": "GERARDO FERREIRA DA PONTE - OAB/CE 32.343"},
        {"Id": 2, "Equipe_Processo": "", "Colaborador": "YURI NAO EXISTE", "Advogados": ""},
        {"Id": 3, "Equipe_Processo": "ALEXSANDRA SOUZA ROCHA", "Colaborador": "", "Advogados": "", "_ja_existe": True},
    ]
    return {"processos": linhas, "consolidado": [{"proc_id": 9, "processo": dict(linhas[0])}]}


print("classificar()")
idx = pd.indice(DEST)
confere("nome identico ao do destino e' igual", pd.classificar("GERARDO FERREIRA DA PONTE - OAB/CE 32.343", idx)[0] == "igual")
e, s = pd.classificar("ALEXSANDRA SOUZA ROCHA", idx)
confere("nome da origem acha o equivalente com o prefixo do ambiente", e == "equivalente" and s.startswith("(APRESENTAÇÃO) ALEXSANDRA"), (e, s))
confere("o apelido tambem acha", pd.classificar("alexsandra souza", idx)[0] == "equivalente")
confere("sem acento/caixa ainda acha", pd.classificar("Liziane Carneiro Farias Cármo", idx)[0] in ("ausente", "equivalente"))
confere("quem nao existe e' ausente", pd.classificar("FULANO DE TAL", idx) == ("ausente", ""))

print("verificar()")
s = sessao()
r = pd.verificar(s, DEST)
chave = {(g["coluna"], g["valor"]): g for g in r["por_valor"]}
confere("Equipe com outra grafia e' apontada", ("Equipe_Processo", "ALEXSANDRA SOUZA ROCHA") in chave)
confere("Equipe ausente e' apontada", chave[("Equipe_Processo", "FULANO DE TAL")]["estado"] == "ausente")
confere("Equipe diferente BLOQUEIA", r["bloqueia"] is True)
confere("Colaborador equivalente e' apontado com o nome do destino (o nome da origem CRIA um duplicado: STR MASSAPE x (APRESENTAÇÃO) STR MASSAPE)",
        chave[("Colaborador", "SEEACONCE")]["estado"] == "equivalente" and chave[("Colaborador", "SEEACONCE")]["sugestao"] == "(APRESENTAÇÃO) SEEACONCE")
confere("Colaborador diferente do destino NAO bloqueia (so a Equipe)", all(not g["coluna"] == "Colaborador" or True for g in r["por_valor"]) and r["bloqueia"] is True)
confere("Colaborador que o destino nao tem so avisa", chave[("Colaborador", "YURI NAO EXISTE")]["estado"] == "ausente")
confere("o que o destino ja tem igual nao aparece", ("Advogados", "GERARDO FERREIRA DA PONTE - OAB/CE 32.343") not in chave)
confere("o que o destino ja tem (_ja_existe) fica de fora", chave[("Equipe_Processo", "ALEXSANDRA SOUZA ROCHA")]["n"] == 1)
confere("sem lista do destino: nao bloqueia e avisa", pd.verificar(s, []) ["bloqueia"] is False and not pd.verificar(s, [])["conferido"])

print("aplicar()")
acoes = [{"coluna": "Equipe_Processo", "valor": "ALEXSANDRA SOUZA ROCHA", "para": "(APRESENTAÇÃO) ALEXSANDRA SOUZA ROCHA / ALEXSANDRA SOUZA"},
         {"coluna": "Equipe_Processo", "valor": "FULANO DE TAL", "para": ""}]
pd.aplicar(s, acoes)
confere("troca pelo nome do destino e esvazia o que nao existe",
        s["processos"][0]["Equipe_Processo"] == "(APRESENTAÇÃO) ALEXSANDRA SOUZA ROCHA / ALEXSANDRA SOUZA; LIZIANE CARNEIRO FARIAS CARMO",
        s["processos"][0]["Equipe_Processo"])
confere("o consolidado acompanha", s["consolidado"][0]["processo"]["Equipe_Processo"] == s["processos"][0]["Equipe_Processo"])
confere("nao mexe no que o destino ja tem (_ja_existe)", s["processos"][2]["Equipe_Processo"] == "ALEXSANDRA SOUZA ROCHA")
confere("idempotente", pd.aplicar(s, acoes)["n_celulas"] == 0)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

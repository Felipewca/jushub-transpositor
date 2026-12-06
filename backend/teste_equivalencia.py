# -*- coding: utf-8 -*-
"""teste_equivalencia.py - candidatos de equivalencia entre a sessao e o destino. OFFLINE.

Rodar:  python teste_equivalencia.py   (de dentro de backend/)

Casos REAIS de 2026-11-17 (sessao do CNPJ do SEEACONCE contra o destino rrodrigues): 4 partes que a checagem por nome
deixou "novas" ja existiam com outra grafia.
"""
from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

import equivalencia as eq  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


DESTINO = [
    {"id": 4358, "razaoSocial": "COMPANHIA DE ÁGUA E ESGOTO DO CEARÁ", "documento": "07040108000157"},
    {"id": 6951, "razaoSocial": "EMPRESA BRASILEIRA DE CORREIOS E TELEGRÁFOS ", "documento": "34028316001002"},
    {"id": 3191, "razaoSocial": "CORREIOS", "documento": ""},
    {"id": 7067, "razaoSocial": "APTA SERVIÇOS DE TERCEIRIZAÇÃO LTDA", "documento": "15827180000157"},
    {"id": 4321, "razaoSocial": "BANCO DO BRASIL (AGÊNCIA MASSAPÊ)", "documento": "00000000173886"},
    {"id": 3854, "razaoSocial": "BANCO DO BRASIL (AGÊNCIA 0085-X - SOBRAL)", "documento": "00000000008508"},
    {"id": 4294, "razaoSocial": "BANCO MERCANTIL DO BRASIL SA", "documento": "17184037000110"},
    {"id": 7935, "razaoSocial": "SINDICATO DOS TRABALHADORES EM ÁGUA ESGOTO E MEIO AMBIENTE DO ESTADO DO CEARÁ", "documento": ""},
    {"id": 9001, "razaoSocial": "SINDICATO DOS TRABALHADORES EM PROCESSAMENTO DE DADOS, SERVIÇOS DE INFORMÁTICA", "documento": ""},
]
ids = lambda r: [c["id"] for c in r["lista"]]  # noqa: E731

print("candidatos")
r = eq.candidatos("COMPANHIA DE ÁGUA E ESGOTO DO CEARÁ - CAGECE", DESTINO)
confere("CAGECE: acha o cadastro (sufixo '- CAGECE' nao atrapalha)", ids(r)[:1] == [4358], r)
confere("CAGECE: o sindicato de agua/esgoto NAO entra (palavras de fora nos dois sentidos)", 7935 not in ids(r), r)
r = eq.candidatos("EMPRESA BRASILEIRA DE CORREIOS E TELÉGRAFOS - ECT", DESTINO)
confere("Correios: acha o cadastro com erro de digitacao no destino?", ids(r) == [6951] or ids(r)[:1] == [6951], r)
r = eq.candidatos("APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME", DESTINO)
confere("APTA: forma juridica (EIRELI x LTDA) nao impede o candidato", ids(r) == [7067], r)
confere("APTA: score 1,0 (mesmas palavras uteis)", r["lista"][0]["score"] == 1.0, r["lista"][0]["score"])
r = eq.candidatos("BANCO DO BRASIL S.A.", DESTINO)
confere("Banco do Brasil: devolve as agencias, ambiguo (varios candidatos)", set(ids(r)) >= {4321, 3854} and r["total"] >= 2, r)
# LIMITE CONHECIDO: "BANCO MERCANTIL DO BRASIL" tem todas as palavras de "BANCO DO BRASIL", entao entra como candidato (e
# ate fica na frente, por ter menos palavras extras). Nome nao distingue as duas; o sistema so lista e o humano escolhe.
confere("Banco do Brasil: lista tudo que tem as mesmas palavras (inclusive o Mercantil) e o total diz quantos sao",
        4294 in ids(r) and r["total"] == 3, r["total"])
r = eq.candidatos("SERVIÇO FEDERAL DE PROCESSAMENTO DE DADOS - SERPRO", DESTINO)
confere("SERPRO: sem candidato (nao inventa)", r == {"lista": [], "total": 0}, r)
r = eq.candidatos("CORREIOS", DESTINO)
confere("nome de 1 palavra util nao gera candidato (casaria com meio cadastro)", r["total"] == 0, r)
r = eq.candidatos("BANCO DO BRASIL S.A.", DESTINO, maximo=1)
confere("teto de candidatos mostrados, total real preservado", len(r["lista"]) == 1 and r["total"] >= 2, r)

print("aplicar")
sess = {
    "processos": [{"Id": 1, "Parte_Adversa_01": "APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME", "Parte_Adversa_02": "OUTRA"},
                  {"Id": 2, "Parte_Adversa_01": "X", "Parte_Adversa_02": " APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME "}],
    "consolidado": [{"proc_id": 1, "processo": {"Id": 1, "Parte_Adversa_01": "APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME"}}],
    "partes_adversas": [{"nome_completo_razao_social": "APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME"},
                        {"nome_completo_razao_social": "OUTRA"}],
    "validacao": {"processos": {"x": 1}, "clientes": {"y": 2}}, "xlsx": {"processos": "a.xlsx", "clientes": "b.xlsx"},
}
dest = {"id": 7067, "nome": "APTA SERVIÇOS DE TERCEIRIZAÇÃO LTDA"}
r = eq.aplicar(sess, "partes_adversas", "APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME", dest)
confere("aplicar: troca no plano (2 celulas, inclusive com espacos) e no consolidado (1)", r["celulas"] == 3, r)
confere("aplicar: texto exato do destino", sess["processos"][0]["Parte_Adversa_01"] == dest["nome"]
        and sess["processos"][1]["Parte_Adversa_02"] == dest["nome"] and sess["consolidado"][0]["processo"]["Parte_Adversa_01"] == dest["nome"])
confere("aplicar: marca so a linha certa da lista, com o id", sess["partes_adversas"][0].get("_destino_id") == 7067
        and sess["partes_adversas"][0].get("_match_por") == "manual" and "_ja_existe" not in sess["partes_adversas"][1])
confere("aplicar: nao mexe em outras celulas", sess["processos"][0]["Parte_Adversa_02"] == "OUTRA" and sess["processos"][1]["Parte_Adversa_01"] == "X")
confere("aplicar: invalida so validacao/xlsx de PROCESSOS", "processos" not in sess["validacao"] and "clientes" in sess["validacao"]
        and "processos" not in sess["xlsx"] and "clientes" in sess["xlsx"])
r2 = eq.aplicar(sess, "partes_adversas", "APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME", dest)
confere("aplicar: idempotente (2a vez nao troca nada)", r2["celulas"] == 0, r2)
try:
    eq.aplicar(sess, "outros", "x", dest)
    confere("aplicar: tipo invalido recusado", False)
except ValueError:
    confere("aplicar: tipo invalido recusado", True)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

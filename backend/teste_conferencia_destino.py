# -*- coding: utf-8 -*-
"""teste_conferencia_destino.py - as duas correspondencias com o destino ao criar a sessao da descoberta. OFFLINE.

Rodar:  python teste_conferencia_destino.py   (de dentro de backend/)

Destino e Previa por CNJ simulados (nenhuma rede). Os nomes sao os do caso real de 2026-11-17 (SEEACONCE x rrodrigues).
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

from fastapi.testclient import TestClient  # noqa: E402

import app as A  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


PESSOAS = {
    1: [{"id": 1650, "razaoSocial": "SINDICATO DOS TRABALHADORES EM EMPRESAS DE ASSEIO E CONSERVAÇÃO DO ESTADO CEARÁ",
         "documento": "23.443.849/0001-35"}],
    2: [{"id": 3213, "razaoSocial": "ESTADO DO CEARA", "documento": ""},
        {"id": 4358, "razaoSocial": "COMPANHIA DE ÁGUA E ESGOTO DO CEARÁ", "documento": "07040108000157"},
        {"id": 7067, "razaoSocial": "APTA SERVIÇOS DE TERCEIRIZAÇÃO LTDA", "documento": "15827180000157"},
        {"id": 4321, "razaoSocial": "BANCO DO BRASIL (AGÊNCIA MASSAPÊ)", "documento": ""},
        {"id": 3854, "razaoSocial": "BANCO DO BRASIL (AGÊNCIA 0085-X - SOBRAL)", "documento": ""}],
}
LOGIN_OK = [True]
LISTAGENS = []


class DestinoFalso:
    def __init__(self, chave, timeout=60, **kw):
        pass

    def valida_login(self):
        return LOGIN_OK[0]

    def iter_pessoas(self, tipo, *a, **k):
        LISTAGENS.append(tipo)
        return iter(PESSOAS[tipo])


A.NexttClient = DestinoFalso
A.config.tenant_ok = lambda k: (True, "")
A._cliente_destino_logado = lambda d: object()
A.transpostos.completar_conferencia = lambda data, cnjs: 0
PREVIA = {"total": 3, "conferidos": 3, "segundos": 0.1, "cnjs": {
    "1": {"existe": False, "id_destino": None, "n": 0}, "2": {"existe": True, "id_destino": "5568", "n": 1},
    "3": {"existe": False, "id_destino": None, "n": 0}}}
A.previa.conferir_cnjs = lambda data, dest, **k: dict(PREVIA)

NOVA = {"APTA": "APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME", "CAGECE": "COMPANHIA DE ÁGUA E ESGOTO DO CEARÁ - CAGECE",
        "BB": "BANCO DO BRASIL S.A.", "SERPRO": "SERVIÇO FEDERAL DE PROCESSAMENTO DE DADOS - SERPRO",
        "ESTADO": "ESTADO DO CEARÁ"}
CLI = "SIND DOS TRAB PRESTAD DE SERV TERCEIRIZAD EM ASSEIO, CONSERV, SERV ADMINIS - SEEACONCE"


def sessao():
    def linha(i, adv):
        return {"Id": i, "Numero_Processo_CNJ": "000000%d-00.2025.5.07.0001" % i, "Cliente_01": CLI,
                "Parte_Adversa_01": adv, "Parte_Adversa_02": ""}
    procs = [linha(1, NOVA["APTA"]), linha(2, NOVA["CAGECE"]), linha(3, NOVA["BB"])]
    procs[2]["Parte_Adversa_02"] = NOVA["SERPRO"]
    procs[0]["Parte_Adversa_02"] = NOVA["ESTADO"]
    cli = {"nome_completo_razao_social": CLI, "cpf_cnpj": "23443849000135"}
    return {"origem": "djen", "destino": "rrodrigues", "tipo": "processos", "processos": procs, "clientes": [cli],
            "partes_adversas": [{"nome_completo_razao_social": n, "cpf_cnpj": ""} for n in NOVA.values()],
            "consolidado": [{"proc_id": p["Id"], "processo": dict(p), "clientes": [cli]} for p in procs],
            "anexos": {}, "fichas": {}, "erros": [], "xlsx": {"processos": "x.xlsx"}, "validacao": {"processos": {"a": 1}}}


tmp = Path(tempfile.mkdtemp())
A.SESS_DIR = tmp
A._save("aaaaaaaaaaaa", sessao())
c = TestClient(A.app)

print("conferir (pessoas + processos)")
r = c.post("/api/descoberta/conferir/aaaaaaaaaaaa")
confere("200 e relatorio com as duas etapas", r.status_code == 200 and r.json()["pessoas"] and r.json()["processos"], r.text[:200])
rel = r.json()
confere("sem erros quando tudo responde", rel["erros"] == [], rel["erros"])
cl = rel["pessoas"]["clientes"]
confere("cliente casa pelo DOCUMENTO (nome da Receita difere do destino)", cl["ja_existem"] == 1 and cl["novas"] == 0
        and cl["matches"][0]["por"] == "documento" and cl["matches"][0]["destino_id"] == 1650, cl)
d = A._load("aaaaaaaaaaaa")
confere("cliente canonizado nos processos para o texto do destino",
        {p["Cliente_01"] for p in d["processos"]} == {PESSOAS[1][0]["razaoSocial"]})
pa = rel["pessoas"]["partes_adversas"]
confere("parte que casa por nome e' ligada (ESTADO DO CEARA)", any(m["destino_id"] == 3213 for m in pa["matches"]), pa["matches"])
confere("as outras 4 ficam como novas", pa["novas"] == 4, pa["novas_lista"])
cand = rel["candidatos"]["partes_adversas"]
confere("candidato para APTA (cadastro 7067)", [x["id"] for x in cand[NOVA["APTA"]]["lista"]] == [7067], cand.get(NOVA["APTA"]))
confere("candidato para CAGECE (cadastro 4358)", [x["id"] for x in cand[NOVA["CAGECE"]]["lista"]] == [4358])
confere("Banco do Brasil: ambiguo, 2 agencias", sorted(x["id"] for x in cand[NOVA["BB"]]["lista"]) == [3854, 4321])
confere("SERPRO: sem candidato (continua nova)", NOVA["SERPRO"] not in cand)
confere("a conferencia NAO troca sozinha o que e' so parecido (APTA segue com o nome original)",
        d["processos"][0]["Parte_Adversa_01"] == NOVA["APTA"])
pr = rel["processos"]
confere("processos: 1 ja existe no destino e foi marcado", pr["marcados"] == 1 and pr["conferidos"] == 3, pr)
confere("processos: linha marcada na sessao com o id do destino", d["processos"][1]["_ja_existe"] is True
        and d["processos"][1]["_destino_id"] == "5568", d["processos"][1])
confere("relatorio guardado na sessao", d.get("conferencia_destino", {}).get("pessoas") is not None)
confere("validacao/planilha de processos invalidadas (as linhas mudaram)", "processos" not in d["validacao"] and "processos" not in d["xlsx"])
n_antes = len(LISTAGENS)
r2 = c.post("/api/descoberta/conferir/aaaaaaaaaaaa")
confere("idempotente: rodar de novo da o mesmo resultado", r2.json()["pessoas"]["partes_adversas"]["novas"] == 4
        and r2.json()["processos"]["marcados"] == 1)

print("equivalente (escolha humana)")
corpo = {"tipo": "partes_adversas", "origem": NOVA["APTA"], "destino_id": 7067}
r = c.post("/api/sessao/aaaaaaaaaaaa/equivalente", json={**corpo, "destino_id": 4358})
confere("id que NAO esta entre os candidatos e' recusado (nao aceita arbitrario)", r.status_code == 400, r.text[:150])
r = c.post("/api/sessao/aaaaaaaaaaaa/equivalente", json={**corpo, "origem": "QUALQUER NOME"})
confere("origem que nao tem candidato e' recusada", r.status_code == 400)
r = c.post("/api/sessao/aaaaaaaaaaaa/equivalente", json={**corpo, "tipo": "outros"})
confere("tipo invalido recusado", r.status_code == 400)
r = c.post("/api/sessao/aaaaaaaaaaaa/equivalente", json=corpo)
confere("escolha valida: troca e devolve o nome do destino", r.status_code == 200 and r.json()["destino"] == "APTA SERVIÇOS DE TERCEIRIZAÇÃO LTDA"
        and r.json()["celulas"] == 2, r.text[:200])
d = A._load("aaaaaaaaaaaa")
confere("sessao com o nome do destino (plano)", d["processos"][0]["Parte_Adversa_01"] == "APTA SERVIÇOS DE TERCEIRIZAÇÃO LTDA")
confere("lista marcada com o id e match manual", any(x.get("_destino_id") == 7067 and x.get("_match_por") == "manual" for x in d["partes_adversas"]))
confere("candidato some do relatorio e a troca fica registrada",
        NOVA["APTA"] not in d["conferencia_destino"]["candidatos"]["partes_adversas"]
        and d["conferencia_destino"]["trocadas_manual"][0]["destino_id"] == 7067)
r = c.post("/api/sessao/aaaaaaaaaaaa/equivalente", json=corpo)
confere("repetir a mesma escolha e' recusado (ja foi aplicada)", r.status_code == 400)
r = c.post("/api/sessao/aaaaaaaaaaaa/equivalente", json={"tipo": "partes_adversas", "origem": NOVA["BB"], "destino_id": 4321})
confere("ambiguo (BB): escolher a agencia vale", r.status_code == 200 and A._load("aaaaaaaaaaaa")["processos"][2]["Parte_Adversa_01"] == "BANCO DO BRASIL (AGÊNCIA MASSAPÊ)")

print("degradacao (P3)")
A._save("bbbbbbbbbbbb", sessao())
LOGIN_OK[0] = False
r = c.post("/api/descoberta/conferir/bbbbbbbbbbbb")
rel = r.json()
confere("destino sem login: pessoas falha e e' DECLARADA, nao derruba", r.status_code == 200 and rel["pessoas"] is None
        and any(e.startswith("pessoas:") for e in rel["erros"]), rel["erros"])
confere("... e a etapa de processos roda mesmo assim", rel["processos"] and rel["processos"]["marcados"] == 1)
LOGIN_OK[0] = True
A.previa.conferir_cnjs = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("previa fora do ar"))
A._save("cccccccccccc", sessao())
rel = c.post("/api/descoberta/conferir/cccccccccccc").json()
confere("Previa fora do ar: processos falha declarada e as pessoas seguem", rel["pessoas"] and rel["processos"] is None
        and any(e.startswith("processos:") for e in rel["erros"]), rel["erros"])
A.previa.conferir_cnjs = lambda data, dest, **k: {**PREVIA, "conferidos": 1}
A._save("dddddddddddd", sessao())
rel = c.post("/api/descoberta/conferir/dddddddddddd").json()
confere("tempo esgotado (1 de 3 conferidos) e' declarado", any("so 1 de 3" in e for e in rel["erros"]), rel["erros"])
r = c.post("/api/descoberta/conferir/eeeeeeeeeeee")
confere("sessao inexistente = 404", r.status_code == 404)
A._save("ffffffffffff", {**sessao(), "processos": [], "consolidado": []})
confere("sessao sem processos = 400", c.post("/api/descoberta/conferir/ffffffffffff").status_code == 400)

shutil.rmtree(tmp, ignore_errors=True)
print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

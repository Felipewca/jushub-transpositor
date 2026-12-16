# -*- coding: utf-8 -*-
"""A planilha do import leva so' as linhas pendentes. NEXTT falso, sem rede.  python backend/teste_xlsx_pendentes.py"""
import sys, tempfile
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import openpyxl
from fastapi import HTTPException
import app, transpostos, xlsx_io

TMP = Path(tempfile.mkdtemp(prefix="teste_xlsx_"))
app.SESS_DIR = xlsx_io.OUT_DIR = TMP
transpostos.ARQ = TMP / "transpostos.json"
app._checar_destino = lambda destino=None, escrita=True: "apresentacao"
anexos, gravado, falhas = {}, [], []


def nomes_de(caminho):
    ws = openpyxl.load_workbook(caminho).active
    cab = [c.value for c in ws[1]]
    i = cab.index("nome_completo_razao_social")
    return [r[i] for r in ws.iter_rows(min_row=2, values_only=True) if r[i]]


class Falso:
    def __init__(self, *a, **k): pass
    def valida_login(self): return True
    def upload_anexo(self, p):
        anexos[len(anexos) + 1] = nomes_de(p)
        return len(anexos)
    def validar_cliente_excel(self, ida): return {"registrosComErro": 0, "erros": []}
    def commit_cliente_excel(self, ida, tipo="clientes"):
        gravado.extend(anexos[ida])
        return {"success": True}


app.NexttClient = Falso


def ck(rotulo, obtido, esperado):
    print("  ", "ok   " if obtido == esperado else "FALHA", rotulo, repr(obtido))
    if obtido != esperado:
        falhas.append(rotulo)


def nova(*marcas):
    anexos.clear(); gravado.clear()
    linhas = [{"nome_completo_razao_social": "P%d" % i, "cpf_cnpj": "", **m} for i, m in enumerate(marcas)]
    app._save("t", {"origem": "x", "destino": "apresentacao", "processos": [], "clientes": linhas, "partes_adversas": [],
                    "consolidado": [], "xlsx": {}, "validacao": {}, "import": {}})


def chamar(f, *a):
    try:
        f(*a); return 200
    except HTTPException as e:
        return e.status_code


def marcar(i, m):
    d = app._load("t"); d["clientes"][i].update(m); app._save("t", d)


validar = lambda: chamar(app.validar, "t", app.ValidarReq(tipo="clientes"))
importar = lambda: chamar(app.importar, "t", app.ImportarReq(tipo="clientes", confirmar=True))
baixar = lambda: chamar(app.download, "t", "clientes")
EXISTE = {"_ja_existe": True}
GRAVADO = {"_gravado": {"lote": 0}}
ENVIO = {"_envio": {"lote": 1, "estado": "incerto", "quando": 1, "id": "e"}}

for nome, m in (("_ja_existe", EXISTE), ("_gravado", GRAVADO), ("_envio", ENVIO)):
    print("linha", nome, "fica fora da planilha")
    nova(m, {}, {})
    r = app.gerar_xlsx("t")
    ck("so' as pendentes", nomes_de(r["xlsx"]["clientes"]) if "clientes" in r["xlsx"] else None, ["P1", "P2"])

print("nao sobra nenhuma linha")
nova(EXISTE, GRAVADO, ENVIO)
ck("sem planilha", app.gerar_xlsx("t")["xlsx"], {})
ck("validar recusa", validar(), 400)
ck("download recusa", baixar(), 404)
ck("nada subiu", anexos, {})

for nome, m in (("_ja_existe", EXISTE), ("_gravado", GRAVADO), ("_envio", ENVIO)):
    print("marca", nome, "posta depois de gerar")
    nova({}, {}, {}); app.gerar_xlsx("t"); marcar(0, m)
    ck("download recusa a planilha velha", baixar(), 409)
    ck("validar recusa a planilha velha", validar(), 409)
    ck("nada subiu", anexos, {})
    print("marca", nome, "posta depois de validar")
    nova({}, {}, {}); app.gerar_xlsx("t"); ck("valida", validar(), 200); marcar(0, m)
    ck("importar recusa", importar() in (400, 409), True)
    ck("nada gravado", gravado, [])

print("envio resolvido como 'nao entrou' depois de validar: o anexo nao tem essa linha")
nova(ENVIO, {}, {}); app.gerar_xlsx("t"); validar()
d = app._load("t"); d["clientes"][0].pop("_envio"); app._save("t", d)
ck("importar recusa", importar(), 409)
ck("nada gravado", gravado, [])

print("caminho bom")
nova(EXISTE, {}, {}); app.gerar_xlsx("t"); ck("valida", validar(), 200)
ck("importa", importar(), 200)
ck("foram so' as duas", gravado, ["P1", "P2"])

print("APROVADO" if not falhas else "REPROVADO - %d falha(s)" % len(falhas))
raise SystemExit(1 if falhas else 0)

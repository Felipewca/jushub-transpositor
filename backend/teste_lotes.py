# -*- coding: utf-8 -*-
"""backend/teste_lotes.py - a gravacao em lotes nao pula nem duplica linha. NEXTT falso, sem rede.

Os dois defeitos que este teste guarda (achados em 2026-12-16):
  1. os lotes gravados eram lembrados por POSICAO entre as linhas sem `_ja_existe`. Refazer a analise de
     duplicidades depois de gravar uma parte encurtava a lista e o "lote 0 ja feito" passava a ser OUTRAS
     linhas: cadastros que nunca foram enviados eram pulados.
  2. se o NEXTT gravava o lote e a resposta se perdia (504, conexao cortada), o lote ficava como nao feito
     e a rodada seguinte o enviava de novo: cadastro em duplicidade.

  python backend/teste_lotes.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import openpyxl
import requests
from fastapi import HTTPException

import app
import lotes
import nextt_api
import tela
import transpostos
import xlsx_io

TMP = Path(tempfile.mkdtemp(prefix="teste_lotes_"))
app.SESS_DIR = TMP
xlsx_io.OUT_DIR = TMP
transpostos.ARQ = TMP / "transpostos.json"
app.time.sleep = lambda *_: None
app._checar_destino = lambda destino=None, escrita=True: "apresentacao"

falhas: list[str] = []


def ck(rotulo, obtido, esperado):
    bom = obtido == esperado
    print("   %-5s %-74s %s" % ("ok" if bom else "FALHA", rotulo, obtido if bom else "obtido=%r esperado=%r" % (obtido, esperado)))
    if not bom:
        falhas.append(rotulo)


class Falso:
    """NEXTT de mentira. `no_destino` e' o que ele guardou, na ordem; `ao_gravar` decide o que cada commit faz."""
    no_destino: list[str] = []
    anexos: dict = {}
    ao_gravar: list = []          # fila: "ok" | "grava_e_504" | "grava_e_cai" | "recusa" | "nao_chega"
    coluna = "nome_completo_razao_social"

    def __init__(self, *a, **k):
        self.tenant_key = "apresentacao"

    def valida_login(self):
        return True

    def upload_anexo(self, caminho):
        ws = openpyxl.load_workbook(caminho).active
        cab = [c.value for c in ws[1]]
        i = cab.index(Falso.coluna)
        nomes = [r[i] for r in ws.iter_rows(min_row=2, values_only=True) if r[i]]
        n = len(Falso.anexos) + 1
        Falso.anexos[n] = nomes
        return n

    def validar_cliente_excel(self, ida):
        return {"registrosComErro": 0, "erros": []}

    validar_processo_excel = validar_cliente_excel

    def _commit(self, ida):
        modo = Falso.ao_gravar.pop(0) if Falso.ao_gravar else "ok"
        if modo == "recusa":
            raise _erro(400, "Ocorreu um erro")
        if modo == "nao_chega":
            raise requests.exceptions.ConnectTimeout("nao conectou")
        Falso.no_destino += Falso.anexos[ida]
        if modo == "grava_e_504":
            raise _erro(504, None)
        if modo == "grava_e_cai":
            raise requests.exceptions.ReadTimeout("read timed out")
        return {"success": True}

    def commit_cliente_excel(self, ida, tipo="clientes"):
        return self._commit(ida)

    def commit_processo_excel(self, ida):
        return self._commit(ida)

    def iter_pessoas(self, tipo, page=2000):
        for k, nome in enumerate(Falso.no_destino):
            yield {"id": k + 1, "razaoSocial": nome}


def _erro(status, msg):
    """O erro como o nextt_api._req o levanta."""
    class R:
        status_code = status
        def json(self):
            if msg is None:
                raise ValueError
            return {"message": msg}
    c = nextt_api.NexttClient.__new__(nextt_api.NexttClient)
    c.timeout, c.base, c.tenant_key = 1, "", "apresentacao"
    c.s = type("S", (), {"request": lambda *a, **k: R()})()
    try:
        c._req("POST", "/x")
    except nextt_api.NexttError as e:
        return e
    raise AssertionError


app.NexttClient = Falso


def nova(n=25, tipo="clientes"):
    Falso.no_destino, Falso.anexos, Falso.ao_gravar = [], {}, []
    transpostos.ARQ.unlink(missing_ok=True)
    transpostos._arq_envios().unlink(missing_ok=True)
    Falso.coluna = "nome_completo_razao_social" if tipo != "processos" else "Cliente_01"
    if tipo == "processos":
        linhas = [{"Id": i + 1, "Cliente_01": "PESSOA %02d" % i} for i in range(n)]
    else:
        linhas = [{"nome_completo_razao_social": "PESSOA %02d" % i, "cpf_cnpj": ""} for i in range(n)]
    d = {"sid": "t", "origem": "sintracondce", "destino": "apresentacao", "processos": [], "clientes": [],
         "partes_adversas": [], "consolidado": [], "xlsx": {}, "validacao": {}, "import": {}}
    d[tipo] = linhas
    app._save("t", d)
    return ["PESSOA %02d" % i for i in range(n)]


def gravar(tipo="clientes", max_lotes=None):
    try:
        return app.importar_lotes("t", app.LotesReq(tipo=tipo, confirmar=True, tamanho_lote=10, max_lotes=max_lotes))
    except HTTPException as e:
        return {"http": e.status_code, "detail": e.detail}
    except Exception as e:  # noqa: BLE001 - no codigo antigo o timeout estourava a rota
        return {"estourou": type(e).__name__}


def dedup():
    app.dedup_pessoas("t", app.DedupReq(tipos=["clientes"]))


print("1. gravou um lote de teste, refez a analise de duplicidades e mandou gravar o resto")
todos = nova()
gravar(max_lotes=1)
ck("o lote de teste levou os 10 primeiros", Falso.no_destino, todos[:10])
dedup()
gravar()
ck("os 25 chegaram ao destino", sorted(Falso.no_destino), todos)
ck("nenhum chegou duas vezes", len(Falso.no_destino), len(set(Falso.no_destino)))

print("2. o mesmo, com o NEXTT recusando o segundo lote no meio")
todos = nova()
Falso.ao_gravar = ["ok", "recusa", "ok"]
gravar()
dedup()
gravar()
ck("os 25 chegaram ao destino", sorted(Falso.no_destino), todos)
ck("nenhum chegou duas vezes", len(Falso.no_destino), len(set(Falso.no_destino)))

print("3. o NEXTT gravou o lote e respondeu 504")
todos = nova()
Falso.ao_gravar = ["grava_e_504"]
r = gravar()
gravar()
gravar()
ck("rodar de novo nao envia o lote outra vez", len(Falso.no_destino), len(set(Falso.no_destino)))

print("4. o NEXTT gravou o lote e a conexao caiu antes da resposta")
todos = nova()
Falso.ao_gravar = ["grava_e_cai"]
r = gravar()
ck("a rota nao estoura", "estourou" in r, False)
gravar()
ck("rodar de novo nao envia o lote outra vez", len(Falso.no_destino), len(set(Falso.no_destino)))

print("5. processos: o mesmo 504")
todos = nova(tipo="processos")
Falso.ao_gravar = ["grava_e_504"]
gravar("processos")
gravar("processos")
ck("rodar de novo nao envia o lote outra vez", len(Falso.no_destino), len(set(Falso.no_destino)))

def envelhecer(tipo="clientes"):
    d = app._load("t")
    for r_ in d[tipo]:
        if r_.get("_envio"):
            r_["_envio"]["quando"] = 1
    app._save("t", d)


def resolver(entrou, lote=0, tipo="clientes", envio=None):
    if envio is None:
        envio = next(((r_["_envio"].get("id") or "") for r_ in app._load("t")[tipo]
                      if (r_.get("_envio") or {}).get("lote") == lote), "")
    try:
        return app.resolver_lote("t", app.ResolverLoteReq(tipo=tipo, lote=lote, envio=envio, entrou=entrou, confirmar=True))
    except HTTPException as e:
        return {"http": e.status_code, "detail": e.detail}


print("6. lote incerto: a pessoa conferiu e ESTAO la'")
todos = nova()
Falso.ao_gravar = ["grava_e_504"]
r = gravar()
ck("a resposta diz qual lote ficou sem resposta", [(g["lote"], g["n"]) for g in r.get("incertos", [])], [(0, 10)])
ck("e traz os nomes para conferir", r["incertos"][0]["nomes"][:2], todos[:2])
ck("nada depois dele foi enviado", Falso.no_destino, todos[:10])
ck("resolver 'estao la'' fecha o lote", resolver(True).get("incertos"), [])
gravar()
ck("o resto foi, uma vez so'", sorted(Falso.no_destino), todos)
ck("sem duplicata", len(Falso.no_destino), 25)

print("7. lote incerto: a pessoa conferiu e NAO estao la'")
todos = nova()
Falso.ao_gravar = ["grava_e_cai"]
gravar()
Falso.no_destino = []
ck("'nao estao' logo depois do erro e' recusado (o NEXTT pode estar gravando)", resolver(False).get("http"), 409)
envelhecer()
ck("resposta sobre OUTRO envio e' recusada", resolver(False, envio="de-uma-tela-velha").get("http"), 409)
ck("passados 10 min, resolver 'nao estao' libera", resolver(False).get("incertos"), [])
gravar()
ck("os 25 vao, inclusive os liberados", sorted(Falso.no_destino), todos)

print("8. nem conectou: nao e' incerto, a proxima rodada envia")
todos = nova()
Falso.ao_gravar = ["nao_chega"]
r = gravar(max_lotes=1)
ck("nenhum incerto", r.get("incertos"), [])
gravar()
ck("os 25 chegaram", sorted(Falso.no_destino), todos)

print("9. sessao gravada pela versao antiga (lote 0 lembrado por posicao)")
todos = nova()
d = json.loads((TMP / "t.json").read_text(encoding="utf-8"))
d["import_lotes"] = {"clientes": {"tamanho_lote": 10, "total_lotes": 3, "committed": [0],
                                  "resultados": [{"lote": 0, "commitou": True, "n": 10}]}}
app._save("t", d)
Falso.no_destino = todos[:10]
ck("ao abrir, os 10 primeiros aparecem como gravados",
   [r_["nome_completo_razao_social"] for r_ in app._load("t")["clientes"] if r_.get("_gravado")], todos[:10])
ck("abrir duas vezes da' o mesmo", app._load("t"), app._load("t"))
dedup()
gravar()
ck("so' os 15 que faltavam foram", sorted(Falso.no_destino), todos)
ck("sem duplicata", len(Falso.no_destino), 25)

print("10. o servidor caiu no meio de um envio")
todos = nova()
d = app._load("t")
for r_ in d["clientes"][:10]:
    r_["_envio"] = {"lote": 0, "estado": "enviando", "quando": 0}
app._save("t", d)
r = gravar()
ck("envio antigo sem desfecho conta como incerto e trava", [(g["lote"], g["n"]) for g in r.get("incertos", [])], [(0, 10)])
ck("nada foi enviado", Falso.no_destino, [])

print("11. outra janela esta gravando agora")
todos = nova()
d = app._load("t")
for r_ in d["clientes"][:10]:
    r_["_envio"] = {"lote": 0, "estado": "enviando", "quando": int(__import__("time").time())}
app._save("t", d)
ck("segunda gravacao e' recusada", gravar().get("http"), 409)
ck("e resolver tambem, enquanto pode estar em andamento", resolver(False).get("http"), 409)

print("12. o import inteiro (/importar) tambem nao repete apos 504")
todos = nova()
d = app._load("t")
caminho, _ = app._gerar_xlsx_lote("clientes", d["clientes"], "inteiro.xlsx")
ida = Falso().upload_anexo(str(caminho))
d["validacao"] = {"clientes": {"id_anexo": ida, "resultado": {"registrosComErro": 0, "erros": []}}}
app._save("t", d)
Falso.ao_gravar = ["grava_e_504"]
def inteiro():
    try:
        return app.importar("t", app.ImportarReq(tipo="clientes", confirmar=True))
    except HTTPException as e:
        return {"http": e.status_code, "detail": e.detail}
r = inteiro()
ck("avisa que pode ter gravado", "podem ter sido" in str(r.get("detail")), True)
ck("a segunda tentativa e' recusada", inteiro().get("http"), 409)
ck("25 no destino, uma vez", len(Falso.no_destino), 25)

print("13. a Tela a tela nao deixa editar processo de lote sem resposta")
d = {"processos": [{"Id": 1, "_envio": {"lote": 0, "estado": "incerto"}}, {"Id": 2}], "import_lotes": {"processos": {"por_linha": True, "committed": []}}}
ck("linha do lote incerto travada", "resposta não chegou" in (tela.trava_linha(d, 0) or ""), True)
ck("linha fora do lote livre", tela.trava_linha(d, 1) in (None, ""), True)

print("14. a validacao em lotes funciona (a lista local tinha o nome do modulo)")
todos = nova()
r = app.validar_lotes("t", app.LotesReq(tipo="clientes", tamanho_lote=10))
ck("3 lotes validados, 25 registros", (r["n_lotes"], r["total_registros"], r["total_erros"]), (3, 25, 0))

print("15. trocar no cartao o nome de um cliente JA gravado: recusa, nem duplica nem some")
todos = nova()
cartao = lambda nomes: [{"nome_completo_razao_social": x, "cpf_cnpj": ""} for x in nomes]
def editar(card, nomes):
    try:
        return app.editar_consolidado("t", app.EditarConsReq(proc_id=card, clientes=cartao(nomes)))
    except HTTPException as e:
        return {"http": e.status_code, "detail": e.detail}
d = app._load("t")
d["consolidado"] = [{"proc_id": 1, "clientes": cartao(todos[3:5])}, {"proc_id": 2, "clientes": cartao(todos[3:4])}]
app._save("t", d)
gravar()
r = editar(1, ["PESSOA 03 DA SILVA", todos[4]])
ck("recusado, dizendo onde corrigir", (r.get("http"), "tela do NEXTT" in str(r.get("detail"))), (409, True))
ck("nada mudou na sessao", [x["nome_completo_razao_social"] for x in app._load("t")["clientes"]], todos)
gravar()
ck("nada foi enviado de novo", len(Falso.no_destino), 25)
editar(1, [todos[3], todos[4], "GENTE NOVA"])
ck("cliente realmente novo no cartao entra", [x["nome_completo_razao_social"] for x in lotes.pendentes(app._load("t")["clientes"])], ["GENTE NOVA"])

print("15b. trocar um cliente AINDA pendente por outra pessoa: os dois continuam na fila")
todos = nova(3)
d = app._load("t")
d["consolidado"] = [{"proc_id": 1, "clientes": cartao(todos[:1])}, {"proc_id": 2, "clientes": cartao(todos[:1])}]
app._save("t", d)
editar(1, ["MARIA OUTRA PESSOA"])
editar(2, todos[:1])
gravar()
ck("foram os tres e a nova", sorted(Falso.no_destino), sorted(todos + ["MARIA OUTRA PESSOA"]))

print("16. sessao antiga em que o lote 0 deu 504 antes da atualizacao")
todos = nova()
d = json.loads((TMP / "t.json").read_text(encoding="utf-8"))
d["import_lotes"] = {"clientes": {"tamanho_lote": 10, "total_lotes": 3, "committed": [1, 2], "resultados": [
    {"lote": 0, "commitou": False, "erro_http": "POST /api/ImportacaoDados/DadosClienteExcel/x -> 504, resposta nao-JSON"},
    {"lote": 1, "commitou": True, "n": 10, "de": 10, "ate": 20}, {"lote": 2, "commitou": True, "n": 5, "de": 20, "ate": 25}]}}
app._save("t", d)
Falso.no_destino = todos[:]
r = gravar()
ck("o lote do 504 vira envio sem resposta, nao pendente", [(g["lote"], g["n"]) for g in r.get("incertos", [])], [(0, 10)])
ck("nada foi reenviado", len(Falso.no_destino), 25)

print("17. sessao antiga pela metade, com linhas tiradas depois pela conferencia")
todos = nova()
d = json.loads((TMP / "t.json").read_text(encoding="utf-8"))
for x in d["clientes"][:10]:
    x["_ja_existe"] = True
d["import_lotes"] = {"clientes": {"tamanho_lote": 10, "total_lotes": 3, "committed": [0],
                                  "resultados": [{"lote": 0, "commitou": True, "n": 10, "de": 0, "ate": 10}]}}
app._save("t", d)
d = app._load("t")
ck("ninguem e' dado por gravado pela posicao", [x for x in d["clientes"] if x.get("_gravado")], [])
ck("os 15 ficam esperando uma pessoa decidir", [(g["lote"], g["n"]) for g in lotes.incertos("clientes", d["clientes"])], [(-1, 15)])

print("17b. sessao antiga pela metade: poucas linhas tiradas (o total de lotes nao muda) tambem nao se adivinha")
todos = nova()
d = json.loads((TMP / "t.json").read_text(encoding="utf-8"))
for x in d["clientes"][:4]:
    x["_ja_existe"] = True
d["import_lotes"] = {"clientes": {"tamanho_lote": 10, "total_lotes": 3, "committed": [0],
                                  "resultados": [{"lote": 0, "commitou": True, "n": 10, "de": 0, "ate": 10}]}}
app._save("t", d)
ck("os 21 esperam decisao", [(g["lote"], g["n"]) for g in lotes.incertos("clientes", app._load("t")["clientes"])], [(-1, 21)])
ck("e nao se liberam num clique", resolver(False, lote=-1).get("http"), 409)

print("17c. sessao antiga pela metade, so' com linhas acrescentadas depois: a posicao continua valendo")
todos = nova(31)
d = json.loads((TMP / "t.json").read_text(encoding="utf-8"))
d["import_lotes"] = {"clientes": {"tamanho_lote": 10, "total_lotes": 3, "committed": [0],
                                  "resultados": [{"lote": 0, "commitou": True, "n": 10, "de": 0, "ate": 10}]}}
app._save("t", d)
Falso.no_destino = todos[:10]
gravar()
ck("foram os 21 que faltavam, sem repetir os 10", sorted(Falso.no_destino), todos)

print("17d. sessao antiga pela metade, com a conferencia feita ANTES do primeiro lote (o caminho normal)")
todos = nova(30)
d = json.loads((TMP / "t.json").read_text(encoding="utf-8"))
for x in d["clientes"][:5]:
    x["_ja_existe"] = True
d["validacao_lotes"] = {"clientes": {"lotes": [{"lote": 0, "n": 10}, {"lote": 1, "n": 10}, {"lote": 2, "n": 5}]}}
d["import_lotes"] = {"clientes": {"tamanho_lote": 10, "total_lotes": 3, "committed": [0],
                                  "resultados": [{"lote": 0, "commitou": True, "n": 10, "de": 0, "ate": 10}]}}
app._save("t", d)
Falso.no_destino = todos[5:15]
r = gravar()
ck("nao pergunta nada e manda os 15 que faltam", (r.get("incertos"), sorted(Falso.no_destino)), ([], todos[5:]))

print("18. processos: depois de um lote gravado, a conferencia e as regras seguem para o que falta")
todos = nova(tipo="processos")
gravar("processos", max_lotes=1)
app._cliente_destino_logado = lambda *_: Falso()
app.previa.conferir_cnjs = lambda data, cli, **k: {"cnjs": {str(x["Id"]): {"existe": True, "id_destino": "5"} for x in data["processos"][:12]}}
r = app.previa_cnj("t", app.PreviaReq(marcar=True))
d = app._load("t")
ck("marcou so' as 2 pendentes que o destino ja tem", (r["marcados"], [x["Id"] for x in d["processos"] if x.get("_ja_existe")]), (2, [11, 12]))
def regra_falsa(data, desativar, aceitar):
    for x in data["processos"]:
        x["Observacoes_Processo"] = "COM REGRA"
    return {"par": "x", "aplicadas": {}, "perguntas": {}, "n_alteracoes": len(data["processos"])}
app.sugestoes.aplicar = regra_falsa
app.sessao_regras_aplicar("t", app.RegrasReq())
d = app._load("t")
ck("as regras valem para as 15 que faltam", sum(1 for x in d["processos"] if not x.get("_gravado") and x.get("Observacoes_Processo") == "COM REGRA"), 15)
ck("e nao tocam nas 10 ja gravadas", [x.get("Observacoes_Processo") for x in d["processos"] if x.get("_gravado")], [None] * 10)

print("19. processo num envio sem resposta nao sai por OUTRA sessao")
todos = nova(tipo="processos")
d = app._load("t")
d["consolidado"] = [{"proc_id": 7000 + i, "processo": dict(x)} for i, x in enumerate(d["processos"])]
app._save("t", d)
outra = json.loads(json.dumps(d))
outra["sid"] = "t2"
app._save("t2", outra)
Falso.ao_gravar = ["grava_e_504"]
gravar("processos")
r = app.importar_lotes("t2", app.LotesReq(tipo="processos", confirmar=True, tamanho_lote=10, max_lotes=1))
ck("a outra sessao nao envia os mesmos processos", len(Falso.no_destino), 10)
ck("e diz por que", "outra sessão (t," in str((r["resultados"] or [{}])[0].get("motivo")), True)
envelhecer("processos")
resolver(False, tipo="processos")
r = app.importar_lotes("t2", app.LotesReq(tipo="processos", confirmar=True, tamanho_lote=10, max_lotes=1))
ck("resolvido 'nao estao' na primeira, a outra grava", (r["lotes_committados"], len(Falso.no_destino)), (1, 20))

print("20. o mesmo, com a primeira resolvida como 'estao la''")
todos = nova(10, tipo="processos")
d = app._load("t")
d["consolidado"] = [{"proc_id": 7000 + i, "processo": dict(x)} for i, x in enumerate(d["processos"])]
app._save("t", d)
outra = json.loads(json.dumps(d))
outra["sid"] = "t2"
app._save("t2", outra)
Falso.ao_gravar = ["grava_e_504"]
gravar("processos")
resolver(True, tipo="processos")
r = app.importar_lotes("t2", app.LotesReq(tipo="processos", confirmar=True, tamanho_lote=10))
ck("a outra sessao nao reenvia o que a primeira disse que entrou", len(Falso.no_destino), 10)
ck("e manda refazer a conferencia", "refaça a conferência" in str((r["resultados"] or [{}])[-1].get("motivo")), True)

print("21. regra que renomeia cliente nao mexe no que ja foi gravado nem em quem o cita")
todos = nova(3)
d = app._load("t")
d["clientes"][0]["_gravado"] = {"lote": 0}
d["processos"] = [{"Id": 1, "Cliente_01": "PESSOA 00"}, {"Id": 2, "Cliente_01": "PESSOA 01"}]
app._save("t", d)
def regra_de_nome(data, desativar, aceitar):
    for x in data["clientes"]:
        x["nome_completo_razao_social"] += " POR EXTENSO"
    for x in data["processos"]:
        x["Cliente_01"] += " POR EXTENSO"
    return {"par": "x", "aplicadas": {}, "perguntas": {}, "n_alteracoes": 5}
app.sugestoes.aplicar = regra_de_nome
app.sessao_regras_aplicar("t", app.RegrasReq())
d = app._load("t")
ck("o cliente gravado mantem o nome; os pendentes mudam", [x["nome_completo_razao_social"] for x in d["clientes"]], ["PESSOA 00", "PESSOA 01 POR EXTENSO", "PESSOA 02 POR EXTENSO"])
ck("o processo dele continua citando o nome com que ele saiu", [x["Cliente_01"] for x in d["processos"]], ["PESSOA 00", "PESSOA 01 POR EXTENSO"])

print("22. salvar um cartao que ainda mostra o nome de antes da regra nao recria o cliente")
todos = nova(2)
d = app._load("t")
d["consolidado"] = [{"proc_id": 1, "clientes": [{"nome_completo_razao_social": "SIGLA", "cpf_cnpj": ""}]}]
app._save("t", d)
app.editar_consolidado("t", app.EditarConsReq(proc_id=1, clientes=[{"nome_completo_razao_social": "SIGLA", "cpf_cnpj": ""}]))
ck("continuam so' as 2 linhas", [x["nome_completo_razao_social"] for x in app._load("t")["clientes"]], todos)

print()
print("APROVADO" if not falhas else "REPROVADO - %d falha(s)" % len(falhas))
raise SystemExit(1 if falhas else 0)

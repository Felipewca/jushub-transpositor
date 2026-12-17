# -*- coding: utf-8 -*-
"""Etapa 4 (pasta dos processos criados pela transposicao), pelas rotas do app.py, contra um NEXTT e um Arquivo Virtual
de mentira. Sem rede e sem tocar no arquivo do escritorio."""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.pop("TRANSPOSITOR_ARQUIVO_DE", None)

from fastapi import HTTPException

import app
import criacao_pasta
import lotes
import pastas_sessao as ps
import transpostos

criar_pastas_de_verdade = criacao_pasta.criar_pastas

TMP = Path(tempfile.mkdtemp(prefix="teste_pastas_"))
app.SESS_DIR = TMP
transpostos.ARQ = TMP / "transpostos.json"
app._checar_destino = lambda destino=None, escrita=True: destino or "rrodrigues"

falhas: list[str] = []


def ck(rotulo, obtido, esperado):
    bom = obtido == esperado
    print("   %-5s %-78s %s" % ("ok" if bom else "FALHA", rotulo, "" if bom else "obtido=%r esperado=%r" % (obtido, esperado)))
    if not bom:
        falhas.append(rotulo)


CNJ_A, CNJ_B, CNJ_C = "0000001-11.2099.8.06.0001", "0000002-22.2099.8.06.0001", "0000003-33.2099.8.06.0001"


def proc(pid, cliente, numero="", fin=False, tipo="TIPO X"):
    return {"id": pid, "numero": numero, "numeroAdministrativo": None, "numeroTribunalEspecial": None, "cliente": cliente,
            "parteAdversa": "PARTE Z", "tipoAcao": tipo, "dataCadastro": "2026-12-16T10:00:00", "_fin": fin}


BANCO: list[dict] = []
CAIU = {"listagem": False}


class Falso:
    slug = "mentira"

    def __init__(self, tenant_key, timeout=60, **k):
        self.tenant_key = tenant_key

    def valida_login(self):
        return True

    def listar_processos(self, start=0, length=100, order_desc=True, finalizados=False, extra_filtros=None):
        if CAIU["listagem"]:
            raise RuntimeError("504")
        xs = [p for p in BANCO if p["_fin"] == finalizados]
        ids = (extra_filtros or {}).get("id")
        if ids:
            xs = [p for p in xs if p["id"] in ids]
        xs.sort(key=lambda p: -p["id"])
        return {"data": [dict(p) for p in xs[start:start + min(length, 3)]], "recordsFiltered": len(xs)}

    def _req(self, metodo, caminho, params=None, **k):
        assert metodo == "GET" and "Select2Detail" in caminho, (metodo, caminho)
        d = "".join(c for c in params["term"] if c.isdigit())
        return {"results": [dict(p) for p in BANCO if "".join(c for c in (p["numero"] or "") if c.isdigit()) == d]}


app.NexttClient = Falso

CHAMADAS: list[dict] = []
EXISTEM: set[int] = set()


PECA = {"falha": False}


def criar_de_mentira(ids, criar_peca=False, fazer_pdf=False, dry_run=True, conta_id=None, completar=False):
    CHAMADAS.append({"ids": list(ids), "dry_run": dry_run, "peca": criar_peca, "completar": completar})
    res = []
    for x in ids:
        falhou = criar_peca and PECA["falha"]
        if completar:
            if dry_run:
                res.append({"id_pasta": x, "status": "preview"})
            else:
                res.append({"id_pasta": x, "status": "completada_peca_pendente" if falhou else "completada",
                            "peca": {"ok": False, "erro": "o NEXTT nao gerou"} if falhou else {"ok": True}})
        elif falhou and not dry_run and x not in EXISTEM:
            EXISTEM.add(x)
            res.append({"id_pasta": x, "status": "criada_peca_pendente", "peca": {"ok": False, "erro": "o NEXTT nao gerou"}})
        elif x in EXISTEM:
            res.append({"id_pasta": x, "status": "pulada", "motivo": "pasta já existe", "destino": "/av/%d" % x})
        elif dry_run:
            res.append({"id_pasta": x, "status": "preview", "destino": "/av/%d" % x})
        else:
            EXISTEM.add(x)
            res.append({"id_pasta": x, "status": "criada", "destino": "/av/%d" % x})
    return {"ok": True, "raiz": "/av", "resultados": res}


criacao_pasta.criar_pastas = criar_de_mentira
CONTAS = {"0": "mentira", "1": "outroescritorio"}
criacao_pasta.escritorio_da_conta = lambda cid: CONTAS.get(str(cid))
criacao_pasta.INTEGRACAO_OK = True


def linha(n, cliente, cnj="", **marcas):
    return {"Id": str(n), "Numero_Processo_CNJ": cnj, "Cliente_01": cliente, "Cliente_02": "", "Parte_Adversa_01": "PARTE Z",
            "Tipo_Acao": "TIPO X", **marcas}


def sessao(linhas, destino="rrodrigues"):
    sid = "aaaaaaaaaaaa"
    app._save(sid, {"sid": sid, "origem": "seeaconce", "destino": destino, "processos": linhas, "clientes": [],
                    "partes_adversas": [], "consolidado": []})
    return sid


def criar(sid, itens, real=True, **k):
    req = app.PastasSessaoReq(itens=[app.PastaItem(i=i, id_linha=str(l), id=p) for i, l, p in itens], executar_real=real, **k)
    try:
        return app.pastas_criar(sid, req)
    except HTTPException as e:
        return (e.status_code, e.detail)


print("1. lista: so' o que esta sessao gravou")
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 10000, "id": 500}), linha(2, "BIA", CNJ_B),
              linha(3, "CAIO", CNJ_C, _ja_existe=True, _destino_id="40"), linha(4, "DAVI", _envio={"lote": 0, "estado": "incerto"}),
              linha(5, "EVA", _gravado={"lote": 0})])
r = app.pastas_lista(sid)
ck("so' as linhas 0 e 4 entram (nem a pendente, nem a que ja existia, nem a sem resposta)", [p["i"] for p in r["processos"]], [0, 4])
ck("o numero do Gravar direto vem pronto", r["processos"][0]["id"], 500)
ck("o da planilha vem sem numero", r["processos"][1]["id"], None)
ck("destino do escritorio pode criar", r["pode"], True)

print("2. o envio guarda o maior numero do destino, e a linha gravada o herda")
BANCO[:] = [proc(400, "VELHO"), proc(450, "ENCERRADO", fin=True), proc(420, "VELHO2")]
ck("maior_id olha em andamento e encerrados", ps.maior_id(Falso("x")), 450)
CAIU["listagem"] = True
ck("listagem fora: None, e o envio segue", ps.maior_id(Falso("x")), None)
CAIU["listagem"] = False
ls = [{"_lid": "a"}, {"_lid": "b"}]
lotes.marcar_envio(ls, ["a", "b"], 3, apos=450)
lotes.fechar_envio(ls, 3, "incerto")
lotes.fechar_envio(ls, 3, "gravado")
ck("sobrevive a incerto -> gravado", [x["_gravado"] for x in ls], [{"lote": 3, "apos": 450}] * 2)
ls = [{"_lid": "a"}]
lotes.marcar_envio(ls, ["a"], 4)
lotes.fechar_envio(ls, 4, "gravado")
ck("sem leitura, a marca fica como sempre foi", ls[0]["_gravado"], {"lote": 4})

print("3. achar pelo CNJ")
BANCO[:] = [proc(601, "ANA", CNJ_A), proc(602, "BIA", CNJ_B), proc(603, "BIA", CNJ_B), proc(604, "OUTRA", "999")]
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0, "apos": 600}), linha(2, "BIA", CNJ_B, _gravado={"lote": 0, "apos": 600}),
              linha(3, "CAIO", CNJ_C, _gravado={"lote": 0, "apos": 600})])
a = app.pastas_achar(sid)["achados"]
ck("um so' processo com o CNJ: numero certo", (a["0"]["id"], a["0"]["certo"]), (601, True))
ck("dois com o mesmo CNJ: nao escolhe", (a["1"]["id"], a["1"]["certo"]), (None, False))
ck("... e mostra os dois", [c["id"] for c in a["1"]["candidatos"]], [602, 603])
ck("nenhum com o CNJ: diz que nao achou", (a["2"]["id"], "não achei" in a["2"]["motivo"]), (None, True))

print("4. o mesmo CNJ ja' estava la' antes do envio")
BANCO[:] = [proc(300, "ANA", CNJ_A), proc(601, "ANA", CNJ_A)]
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0, "apos": 450})])
a = app.pastas_achar(sid)["achados"]
ck("com o marco, so' conta o criado depois", (a["0"]["id"], a["0"]["certo"]), (601, True))
BANCO[:] = [proc(300, "ANA", CNJ_A)]
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0})])
a = app.pastas_achar(sid)["achados"]
ck("sem o marco, o unico com o CNJ e' so' sugestao", (a["0"]["id"], a["0"]["certo"], "confira" in a["0"]["motivo"]), (300, False, True))
BANCO[:] = [proc(601, "OUTRA PESSOA", CNJ_A), proc(602, "ANA", CNJ_A)]
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0, "apos": 450})])
a = app.pastas_achar(sid)["achados"]
ck("desdobramento de outro cliente com o mesmo CNJ nao entra", [c["id"] for c in a["0"]["candidatos"]], [602])

print("5. duas linhas da sessao com o mesmo CNJ e um processo so'")
BANCO[:] = [proc(601, "ANA", CNJ_A)]
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0}), linha(2, "ANA", CNJ_A, _gravado={"lote": 0})])
a = app.pastas_achar(sid)["achados"]
ck("nenhuma das duas fica com o numero sozinha", [(a[k]["id"], a[k]["certo"]) for k in "01"], [(None, False)] * 2)

print("6. sem CNJ")
BANCO[:] = [proc(400, "DAVI"), proc(451, "DAVI"), proc(452, "EVA"), proc(453, "EVA"), proc(454, "FABIO", fin=True),
            proc(455, "GIL", CNJ_C), proc(456, "OUTRO"), proc(457, "OUTRO2"), proc(458, "OUTRO3")]
g = {"lote": 0, "apos": 450}
sid = sessao([linha(1, "Daví", _gravado=dict(g)), linha(2, "EVA", _gravado=dict(g)), linha(3, "FABIO", _gravado=dict(g)),
              linha(4, "GIL", _gravado=dict(g)), linha(5, "HUGO", _gravado={"lote": 0})])
a = app.pastas_achar(sid)["achados"]
ck("um novo do cliente: sugere, mas nao e' certo", (a["0"]["id"], a["0"]["certo"]), (451, False))
ck("o processo antigo do mesmo cliente nao entra", [c["id"] for c in a["0"]["candidatos"]], [451])
ck("dois novos do cliente: nao escolhe", (a["1"]["id"], [c["id"] for c in a["1"]["candidatos"]]), (None, [452, 453]))
ck("acha tambem entre os encerrados", a["2"]["id"], 454)
ck("processo novo COM CNJ nao serve para linha sem CNJ", (a["3"]["id"], a["3"]["candidatos"]), (None, []))
ck("sem marco: pede o numero", "digite o número" in a["4"]["motivo"], True)
sid = sessao([linha(1, "DAVI", _gravado=dict(g)), linha(2, "DAVI", _gravado=dict(g))])
a = app.pastas_achar(sid)["achados"]
ck("duas linhas do mesmo cliente e um processo: nenhuma recebe sugestao", [a[k]["id"] for k in "01"], [None, None])
CAIU["listagem"] = True
a = app.pastas_achar(sid)["achados"]
ck("listagem fora: motivo, sem numero", "não consegui" in a["0"]["motivo"], True)
CAIU["listagem"] = False

print("6b. sem CNJ: o numero e a parte adversa tambem contam")
def so(row, p):
    return ps.nao_bate(row, p)
l = linha(1, "DAVI", _gravado=dict(g))
ck("mesmo cliente, outro numero administrativo", "tem o número INSS 222" in so({**l, "Numero_Administrativo": "INSS 111"}, proc(451, "DAVI", "INSS 222")), True)
ck("mesmo cliente, mesmo numero com outra pontuacao", so({**l, "Numero_Administrativo": "INSS-111"}, proc(451, "DAVI", "inss 111")), "")
ck("numero do tribunal conta", "tem o número" in so({**l, "Numero_Tribunal": "77"}, {**proc(451, "DAVI"), "numeroTribunalEspecial": "78"}), True)
ck("mesmo cliente, outra parte adversa", "é contra OUTRA PARTE" in so(l, {**proc(451, "DAVI"), "parteAdversa": "OUTRA PARTE"}), True)
ck("parte em branco la' nao reprova", so(l, {**proc(451, "DAVI"), "parteAdversa": None}), "")

print("7. criar: numero conferido")
BANCO[:] = [proc(601, "ANA", CNJ_A), proc(602, "BIA", CNJ_B), proc(451, "DAVI"), proc(700, "ZECA"), proc(400, "DAVI"),
            proc(454, "FABIO", fin=True)]
def base():
    EXISTEM.clear(); CHAMADAS.clear()
    return sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0}), linha(2, "DAVI", _gravado=dict(g)),
                   linha(3, "BIA", CNJ_B), linha(4, "FABIO", _gravado=dict(g))])
sid = base()
r = criar(sid, [(0, 1, 601), (1, 2, 451)], real=False)
ck("simulacao responde com o processo de cada numero", [(x["id"], x["processo"]["cliente"], x["status"]) for x in r["itens"]],
   [(601, "ANA", "preview"), (451, "DAVI", "preview")])
ck("simulacao nao marca nada na sessao", any("_pasta_av" in x for x in app._load(sid)["processos"]), False)
r = criar(sid, [(0, 1, 601), (1, 2, 451)])
ck("cria as duas", [(x["id"], x["status"]) for x in r["itens"]], [(601, "criada"), (451, "criada")])
ck("e a sessao guarda numero e resultado", [(x.get("_pasta_av") or {}).get("id") for x in app._load(sid)["processos"]], [601, 451, None, None])
ck("a lista passa a mostrar", app.pastas_lista(sid)["processos"][0]["pasta"]["status"], "criada")
r = criar(sid, [(0, 1, 601)])
ck("de novo: pulada", r["itens"][0]["status"], "pulada")
sid = base()
r = criar(sid, [(3, 4, 454)])
ck("processo encerrado tambem ganha pasta", r["itens"][0]["status"], "criada")

print("8. criar: numero errado nao cria nada")
def recusa(rotulo, itens, trecho, codigo=409):
    sid = base()
    r = criar(sid, itens)
    ck(rotulo, (r[0] if isinstance(r, tuple) else r, trecho in str(r), CHAMADAS), (codigo, True, []))
recusa("CNJ diferente", [(0, 1, 602)], "esta linha é o")
recusa("cliente diferente, linha sem CNJ", [(1, 2, 700)], "é de ZECA")
recusa("mesmo cliente, mas anterior ao envio", [(1, 2, 400)], "já existia no NEXTT antes")
recusa("numero que nao existe", [(0, 1, 99999)], "não existe processo nº 99999")
recusa("linha que nao foi gravada", [(2, 3, 602)], "não foi gravado por esta transposição")
recusa("o mesmo numero em duas linhas", [(0, 1, 601), (1, 2, 601)], "já está em outra linha")
recusa("numero zero", [(0, 1, 0)], "falta o número")
recusa("id de linha que mudou", [(0, 9, 601)], "recarregue a página")
recusa("um certo e um errado: nenhuma pasta", [(0, 1, 601), (1, 2, 700)], "Nenhuma pasta foi criada")

print("9. numero devolvido pelo NEXTT ao criar")
sid = sessao([linha(1, "NOME QUE O NEXTT TROCOU", _gravado={"lote": 10000, "id": "700"}), linha(2, "DAVI", _gravado=dict(g))])
EXISTEM.clear(); CHAMADAS.clear()
r = criar(sid, [(0, 1, 451)])
ck("nao se troca por outro numero", (r[0], "é 700, e não 451" in r[1], CHAMADAS), (409, True, []))
r = criar(sid, [(1, 2, 700)])
ck("nem se da' a outra linha", (r[0], "já está em outra linha" in r[1], CHAMADAS), (409, True, []))
r = criar(sid, [(0, 1, 700)])
ck("vale mesmo com o nome diferente la'", r["itens"][0]["status"], "criada")

print("9b. numero digitado errado cuja pasta ja' existe nao prende a linha")
BANCO.append(proc(900, "DAVI"))
BANCO.append(proc(460, "DAVI"))
sid = base()
EXISTEM.add(900)
r = criar(sid, [(1, 2, 900)])
ck("a pasta ja' existia: pulada", r["itens"][0]["status"], "pulada")
p = app.pastas_lista(sid)["processos"][1]
ck("a linha continua sem numero fixo", (p["id"], p["pasta"]["status"], p["pasta"]["id"]), (None, "pulada", 900))
r = criar(sid, [(1, 2, 451)])
ck("e aceita o numero certo depois", r["itens"][0]["status"], "criada")
ck("que ai' fica fixo", app.pastas_lista(sid)["processos"][1]["id"], 451)

print("9c. peca que falhou se tenta de novo")
sid = base()
PECA["falha"] = True
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="0")
ck("pasta criada, peca pendente", r["itens"][0]["status"], "criada_peca_pendente")
r = criar(sid, [(0, 1, 601)])
ck("pedir de novo sem peca nao apaga o 'pendente'", app.pastas_lista(sid)["processos"][0]["pasta"]["status"], "criada_peca_pendente")
CHAMADAS.clear()
r = criar(sid, [(0, 1, 601)], real=False, criar_peca=True, conta_id="0")
ck("simulacao avisa que e' so' a peca, e nao loga para gerar", (r["itens"][0]["status"], r["itens"][0]["completar"], CHAMADAS[0]["peca"]), ("preview", True, False))
PECA["falha"] = False
CHAMADAS.clear()
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="0")
ck("com peca: vai em modo completar", [(c["ids"], c["completar"], c["peca"]) for c in CHAMADAS], [([601], True, True)])
ck("e a linha fica criada", app.pastas_lista(sid)["processos"][0]["pasta"]["status"], "criada")

print("9d. conta que assina de outro escritorio")
sid = base()
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="1")
ck("recusa sem criar pasta", (r[0], "OUTROESCRITORIO" in r[1], CHAMADAS), (403, True, []))
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="7")
ck("conta que nao existe tambem", (r[0], "quem assina" in r[1], CHAMADAS), (400, True, []))

print("9e. pasta criada sem peca ganha a peca depois")
sid = base()
r = criar(sid, [(0, 1, 601)])
ck("criada sem peca", r["itens"][0]["status"], "criada")
CHAMADAS.clear()
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="0")
ck("pedir com peca vai em modo completar", [(c["ids"], c["completar"]) for c in CHAMADAS], [([601], True)])
CHAMADAS.clear()
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="0")
ck("com a peca feita, nao se gera outra", [(c["ids"], c["completar"]) for c in CHAMADAS], [([601], False)])
ck("... a resposta e' 'ja existe'", r["itens"][0]["status"], "pulada")

sid = base()
PECA["falha"] = True
criar(sid, [(0, 1, 601)], criar_peca=True, fazer_pdf=True, conta_id="0")
PECA["falha"] = False
r = criar(sid, [(0, 1, 601)], criar_peca=True, conta_id="0")
ck("pdf falhou, nova tentativa sem pdf: criada", r["itens"][0]["status"], "criada")
CHAMADAS.clear()
r = criar(sid, [(0, 1, 601)], criar_peca=True, fazer_pdf=True, conta_id="0")
ck("o pdf ainda pode ser pedido depois", [(c["ids"], c["completar"]) for c in CHAMADAS], [([601], True)])
CHAMADAS.clear()
r = criar(sid, [(0, 1, 601)], criar_peca=True, fazer_pdf=True, conta_id="0")
ck("feito o pdf, nada a completar", [(c["ids"], c["completar"]) for c in CHAMADAS], [([601], False)])

print("9f. linha do lote HTE, que ja' traz `_pasta` com o nome da pasta do trabalhador")
BANCO.append(proc(461, "HUGO"))
sid = sessao([linha(1, "HUGO", _pasta="HUGO - SERVENTE", _gravado=dict(g))])
EXISTEM.clear(); CHAMADAS.clear()
ck("lista abre", [(p["id"], p["pasta"]) for p in app.pastas_lista(sid)["processos"]], [(None, None)])
ck("procura o numero", app.pastas_achar(sid)["achados"]["0"]["id"], 461)
r = criar(sid, [(0, 1, 461)])
ck("cria", r["itens"][0]["status"], "criada")
ck("e a marca do HTE fica como estava", app._load(sid)["processos"][0]["_pasta"], "HUGO - SERVENTE")

print("9g. completar nunca grava por cima do .docx que ja' esta na pasta")


class Biblioteca:
    NOME_DOCX, NOME_PDF = "peca.docx", "peca.pdf"

    def __init__(self, raiz):
        self.raiz, self.geradas, self.pdf_ok = raiz, [], False

    def resolver_av(self):
        return self.raiz

    def _parece_av(self, p):
        return True

    def listar_contas(self):
        return []

    class Nextt:
        def __init__(self, dados):
            pass

        def autenticar(self):
            return True

    _CONTAS_FULL = {"0": {"de": "mentira"}}

    def resolver_destino(self, idi, area, raiz):
        return Path(raiz) / str(idi)

    def docx_para_pdf(self, docx, pdf):
        if not self.pdf_ok:
            return {"ok": False, "erro": "sem conversor"}
        pdf.write_text("pdf de: " + docx.read_text(encoding="utf-8"), encoding="utf-8")
        return {"ok": True}

    def criar_pasta_id(self, idp, area, nx, id_peca, criar_peca, fazer_pdf, dry_run, raiz, completar):
        self.geradas.append(int(idp))
        p = self.resolver_destino(int(idp), "", raiz)
        (p / self.NOME_DOCX).write_text("modelo bruto", encoding="utf-8")
        return {"id_pasta": int(idp), "status": "completada"}


av = TMP / "av"
(av / "601").mkdir(parents=True)
(av / "602").mkdir()
(av / "601" / "peca.docx").write_text("preenchido pela advogada", encoding="utf-8")
bib = Biblioteca(av)
criacao_pasta._cid = bib
criacao_pasta.celula.exigir_gravacao = lambda *a, **k: None
kw = {"criar_peca": True, "dry_run": False, "conta_id": "0", "completar": True}
r = criar_pastas_de_verdade([601], fazer_pdf=True, **kw)
ck("pdf falha: pendente", r["resultados"][0]["status"], "completada_peca_pendente")
ck("... e o documento editado esta intacto", (av / "601" / "peca.docx").read_text(encoding="utf-8"), "preenchido pela advogada")
bib.pdf_ok = True
r = criar_pastas_de_verdade([601], fazer_pdf=True, **kw)
ck("pdf funciona: completa", r["resultados"][0]["status"], "completada")
ck("... o pdf e' do documento editado", (av / "601" / "peca.pdf").read_text(encoding="utf-8"), "pdf de: preenchido pela advogada")
r = criar_pastas_de_verdade([601], fazer_pdf=False, **kw)
ck("sem pdf pedido: nada e' gerado", bib.geradas, [])
r = criar_pastas_de_verdade([602], fazer_pdf=False, **kw)
ck("pasta sem .docx: ai' sim gera", bib.geradas, [602])

print("10. destino que nao e' o dono do Arquivo Virtual")
sid = sessao([linha(1, "ANA", CNJ_A, _gravado={"lote": 0, "id": 601})], destino="apresentacao")
EXISTEM.clear(); CHAMADAS.clear()
ck("a lista diz que nao pode", app.pastas_lista(sid)["pode"], False)
for real in (True, False):
    r = criar(sid, [(0, 1, 601)], real=real)
    ck("recusa (%s) sem chamar a criacao" % ("real" if real else "simulacao"), (r[0], "é do RRODRIGUES" in r[1], CHAMADAS), (403, True, []))

print("11. o NEXTT nao responde na conferencia")
sid = base()
CAIU["listagem"] = True
r = criar(sid, [(0, 1, 601)])
ck("nada e' criado", (r[0], "nada foi criado" in r[1], CHAMADAS), (502, True, []))
CAIU["listagem"] = False

print("\n%d falha(s)" % len(falhas))
sys.exit(1 if falhas else 0)

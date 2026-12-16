# -*- coding: utf-8 -*-
"""backend/teste_direto.py - o Gravar direto contra um NEXTT falso, sem rede.

  python backend/teste_direto.py
"""
from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi import HTTPException

import app
import direto
import lotes
import pontas
import transpostos
import xlsx_io

TMP = Path(tempfile.mkdtemp(prefix="teste_direto_"))
app.SESS_DIR = TMP
xlsx_io.OUT_DIR = TMP
transpostos.ARQ = TMP / "transpostos.json"
app.time.sleep = lambda *_: None
app._checar_destino = lambda destino=None, escrita=True: destino or "apresentacao"
app._direto_fichas = lambda data, row, dest, pid: {"estado": "ok", "gravadas": 0, "avisos": [], "chamado_com": str(pid)}

falhas: list[str] = []


def ck(rotulo, obtido, esperado):
    bom = obtido == esperado
    print("   %-5s %-78s %s" % ("ok" if bom else "FALHA", rotulo, "" if bom else "obtido=%r esperado=%r" % (obtido, esperado)))
    if not bom:
        falhas.append(rotulo)


TERMOS = {
    "tipo_acao": [(11, "RECLAMAÇÃO TRABALHISTA / D. DO TRABALHO"), (12, "COBRANÇA / D. CIVIL"), (13, "COBRANÇA / D. DO TRABALHO")],
    "situacao": [(21, "EM ANDAMENTO"), (22, "ARQUIVADO")],
    "unidade": [(31, "MATRIZ")],
    "etapa": [(41, "INICIAL"), (42, "RECURSO")],
    "qualificacao": [(51, "RECLAMANTE"), (52, "RECLAMADO(A)")],
    "comarca": [(61, "FORTALEZA")], "vara": [(71, "1ª VARA")], "tribunal": [(81, "TRT7")], "local_fisico": [(91, "ARMÁRIO 1")],
}
LISTAGENS = {"/api/Etiqueta/{s}/Datatable": [(101, "URGENTE")], "/api/ProcessoStatusJulgamento/{s}/Datatable": [(111, "PENDENTE")]}


class Banco:
    """O NEXTT de mentira: processos guardados no formato do PUT."""
    def __init__(self):
        self.processos: dict = {}
        self.posts: list = []
        self.puts: list = []
        self.modo = "ok"
        self.engole: set = set()      # campos que o NEXTT aceita e nao guarda
        self.oculta: set = set()      # campos que o NEXTT nem devolve na leitura
        self.cnjs: dict = {}
        self.movs: dict = {}          # etapa e prazo, como o NEXTT guarda: na movimentacao do processo
        self.pessoas = {
            "clientes": [{"id": 201, "nome": "JOSE DA SILVA", "documento": "11111111111"},
                         {"id": 202, "nome": "MARIA SOUZA", "documento": "22222222222"},
                         {"id": 203, "nome": "MARIA SOUZA", "documento": "33333333333"},
                         {"id": 204, "nome": "(APRESENTAÇÃO) ANA LIMA / ANINHA", "documento": ""}],
            "partes_adversas": [{"id": 301, "nome": "EMPRESA X LTDA", "documento": "44444444000144"}],
        }

    def _guardar(self, pid, corpo):
        c = copy.deepcopy(corpo)
        for k in self.engole:
            c[k] = None
        c["id"] = pid
        self.processos[pid] = c

    def criar_processo(self, dados, dry_run=True, idempotency_key=None):
        self.posts.append(copy.deepcopy(dados))
        if self.modo == "400":
            return {"ok": False, "status_http": 400, "erro": "HTTP 400", "mensagem_nextt": "Preencha o campo Foo"}
        if self.modo == "504_sem_gravar":
            return {"ok": False, "status_http": 504, "erro": "HTTP 504", "mensagem_nextt": ""}
        if self.modo == "excecao":
            raise ConnectionResetError("conexao cortada")
        pid = 9000 + len(self.posts)
        self._guardar(pid, dados)
        c = self.processos[pid]
        self.movs[pid] = [{"id": 1, "processoFaseProcessual": c.get("processoFaseProcessual"), "dataPrazoEtapa": c.pop("dataPrazoEtapa", None)}]
        c["processoFaseProcessual"] = None
        if self.modo == "504":
            return {"ok": False, "status_http": 504, "erro": "HTTP 504", "mensagem_nextt": ""}
        return {"ok": True, "status_http": 200, "response": {"object": {"id": pid}, "message": "ok"}}

    def atualizar_processo(self, pid, dados, dry_run=True, payload_completo=False, idempotency_key=None):
        self.puts.append(copy.deepcopy(dados))
        assert payload_completo
        if self.modo == "400":
            return {"ok": False, "status_http": 400, "erro": "HTTP 400", "mensagem_nextt": "nao"}
        self._guardar(pid, dados)
        if pid in self.movs:
            self.processos[pid]["processoFaseProcessual"] = None
        if self.modo == "timeout":
            return {"ok": False, "verificacao_necessaria": True, "aviso": "Timeout"}
        return {"ok": True, "status_http": 200, "response": {"message": "ok"}}


B = Banco()


class Falso(direto.Destino):
    def __init__(self, tenant):
        self.tenant = tenant
        self.ponta = type("P", (), {"id": "nextt:" + tenant})()

    def termos(self, dim, texto):
        return [{"id": str(i), "text": t} for i, t in TERMOS[dim]]

    def equipe_juridica(self, tipo):
        if tipo == "advogado":
            return [{"id": "401", "text": "(APRESENTAÇÃO) FULANO DE TAL / FULANO"}, {"id": "402", "text": "BELTRANO"}]
        return [{"id": "501", "text": "COLAB UM"}, {"id": "502", "text": "COLAB DOIS"}]

    def listagem(self, caminho, texto, extra):
        return [{"id": i, "text": t} for i, t in LISTAGENS[caminho]]

    def pessoas(self, tipo):
        return copy.deepcopy(B.pessoas[tipo])

    def processos_com_cnj(self, cnj):
        return B.cnjs.get(cnj, [])

    def ler_item(self, pid):
        movs = copy.deepcopy(B.movs.get(int(pid), []))
        for m in movs:
            for k in B.oculta:
                m.pop(k, None)
        return {"processo": {"descricaoSituacao": "ARQUIVADO"}, "movimentacao": movs}

    def ler_corpo(self, pid):
        return copy.deepcopy(B.processos[int(pid)])

    def escritor(self):
        return B


Real = direto.Destino
direto.Destino = Falso


def linha(**k):
    base = {"Id": 1, "Data_Abertura": "15/03/2024", "Valor_Causa": "1.234,50", "Honorario_Percentual": "30",
            "Cliente_01": "JOSE DA SILVA", "Qualificacao_do_Cliente_01": "RECLAMANTE",
            "Parte_Adversa_01": "EMPRESA X LTDA", "Qualificacao_Parte_Adversa_01": "RECLAMADO(A)",
            "Advogados": "FULANO DE TAL - OAB/CE 123", "Unidade": "MATRIZ", "Situacao": "EM ANDAMENTO",
            "Tipo_Acao": "RECLAMAÇÃO TRABALHISTA", "Categoria_Tipo_Acao": "D. DO TRABALHO", "Etapa": "INICIAL",
            "Tribunal": "TRT7", "Observacoes_Processo": "uma observação"}
    base.update(k)
    return base


def nova(*linhas, destino="apresentacao", clientes=None):
    global B
    B = Banco()
    transpostos.ARQ.unlink(missing_ok=True)
    transpostos._arq_envios().unlink(missing_ok=True)
    d = {"sid": "t", "origem": "sintracondce", "destino": destino, "processos": [dict(x) for x in linhas],
         "clientes": clientes or [], "partes_adversas": [], "xlsx": {}, "validacao": {}, "import": {},
         "consolidado": [{"proc_id": 7000 + i, "processo": dict(x)} for i, x in enumerate(linhas)]}
    app._save("t", d)


def plano(i=0, prazo="20/01/2027", id_linha=None):
    idl = id_linha or str(app._load("t")["processos"][i]["Id"])
    return app.direto_plano("t", app.DiretoReq(i=i, id_linha=idl, prazo=prazo))


def gravar(p, i=0, prazo="20/01/2027", campos=(), assinatura=None):
    idl = str(app._load("t")["processos"][i]["Id"])
    try:
        return app.direto_gravar("t", app.DiretoReq(i=i, id_linha=idl, prazo=prazo, confirmar=True, campos=list(campos),
                                                    assinatura=p["assinatura"] if assinatura is None else assinatura))
    except HTTPException as e:
        return {"http": e.status_code, "detail": e.detail}


def tem(p, trecho):
    return any(trecho in b for b in p["bloqueios"])


print("1. ler numero e data")
ck("1.234,50", direto.numero_br("1.234,50"), 1234.5)
ck("9000", direto.numero_br("9000"), 9000.0)
ck("12.5 e' ambiguo (o NEXTT leria 125)", direto.numero_br("12.5"), None)
ck("abc nao e' numero", direto.numero_br("abc"), None)
ck("15/03/2024", direto.data_iso("15/03/2024"), "2024-03-15")
ck("31/02/2024 nao existe", direto.data_iso("31/02/2024"), None)

print("2. linha completa: o plano resolve tudo e nao escreve nada")
nova(linha())
p = plano()
ck("sem bloqueios", p["bloqueios"], [])
ck("acao", p["acao"], "criar")
ck("o corpo interno nao vai para a tela", any(k.startswith("_") for k in p), False)
ck("nada foi enviado", B.posts, [])
ck("a sessao nao mudou", "_envio" in app._load("t")["processos"][0], False)

print("3. gravar: um POST com os ids do destino, leitura de volta, linha marcada")
r = gravar(p)
ck("desfecho", r.get("desfecho"), "gravado")
c = B.posts[0]
ck("tipoAcao", c.get("tipoAcao"), 11)
ck("situacao", c.get("situacao"), 21)
ck("unidade (as duas formas)", (c.get("unidade"), c.get("idUnidade")), (31, [31]))
ck("etapa", c.get("processoFaseProcessual"), 41)
ck("prazo que a pessoa informou", c.get("dataPrazoEtapa"), "2027-01-20")
ck("advogado achado pelo nome sem OAB e sem prefixo", c.get("advogados"), [401])
ck("cliente", c.get("listaClienteQualificacao"), [{"idPessoa": 201, "idProcessoQualificacaoPartes": 51}])
ck("parte adversa", c.get("listaParteAdversaQualificacao"), [{"idPessoa": 301, "idProcessoQualificacaoPartes": 52}])
ck("valor da causa", c.get("valorCausa"), 1234.5)
ck("abertura", c.get("aberto"), "2024-03-15")
ck("sem CNJ", (c.get("cnj"), c.get("numero")), (False, ""))
ck("um POST so'", len(B.posts), 1)
ck("conferencia toda ok", [x["campo"] for x in (r.get("conferencia") or []) if not x["ok"]], [])
ck("fichas foram chamadas com o id novo", (r.get("fichas") or {}).get("chamado_com"), "9001")
row = app._load("t")["processos"][0]
ck("linha gravada com o id", (row.get("_gravado") or {}).get("id"), "9001")
ck("registro de transpostos", list(transpostos.ja_gravados("sintracondce", "apresentacao")), ["7000"])
ck("gravar de novo e' recusado", gravar(p).get("http"), 409)
ck("continua um POST so'", len(B.posts), 1)
ck("o Transpor em lotes nao leva essa linha", lotes.pendentes(app._load("t")["processos"]), [])

print("4. o NEXTT aceita e nao guarda o tribunal")
nova(linha())
B.engole = {"processoTribunal"}
r = gravar(plano())
ck("a conferencia aponta o campo", [x["campo"] for x in r["conferencia"] if not x["ok"]], ["Tribunal"])

print("5. falta advogado, etapa, qualificacao: pendencia, nunca o primeiro da lista")
nova(linha(Advogados="", Etapa="", Qualificacao_do_Cliente_01=""))
p = plano()
ck("advogado", tem(p, "Advogados: está em branco"), True)
ck("etapa", tem(p, "Etapa processual: está em branco"), True)
ck("qualificacao", tem(p, "falta a qualificação de “JOSE DA SILVA”"), True)
ck("gravar e' recusado", gravar(p).get("http"), 409)
ck("nada enviado", B.posts, [])
try:
    pontas.PontaNextt.__new__(pontas.PontaNextt)._completar_processo({"tipoAcao": 1, "situacao": 1, "unidade": 1})
    ck("pontas nao inventa advogado nem etapa", "completou", "recusou")
except ValueError as e:
    ck("pontas nao inventa advogado nem etapa", ("advogado" in str(e), "etapa" in str(e)), (True, True))

print("6. termo que o destino nao tem, e tipo de acao em duas categorias")
nova(linha(Situacao="SOBRESTADO LUNAR"))
ck("situacao inexistente", tem(plano(), "“SOBRESTADO LUNAR” não existe no destino"), True)
nova(linha(Tipo_Acao="COBRANÇA", Categoria_Tipo_Acao=""))
ck("sem categoria e' ambiguo", tem(plano(), "preencha a categoria"), True)
nova(linha(Tipo_Acao="COBRANÇA", Categoria_Tipo_Acao="D. CIVIL"))
p = plano()
ck("com categoria resolve", (p["bloqueios"], gravar(p)["desfecho"], B.posts[0]["tipoAcao"]), ([], "gravado", 12))

print("7. pessoas: homonimo barra, CPF desempata, CPF diferente barra")
nova(linha(Cliente_01="MARIA SOUZA"))
ck("duas MARIA SOUZA", tem(plano(), "tem 2 pessoas chamadas “MARIA SOUZA”"), True)
nova(linha(Cliente_01="MARIA SOUZA"), clientes=[{"nome_completo_razao_social": "MARIA SOUZA", "cpf_cnpj": "333.333.333-33"}])
p = plano()
ck("com o CPF da sessao vai a certa", (p["bloqueios"], gravar(p)["desfecho"], B.posts[0]["listaClienteQualificacao"][0]["idPessoa"]), ([], "gravado", 203))
nova(linha(), clientes=[{"nome_completo_razao_social": "JOSE DA SILVA", "cpf_cnpj": "999.999.999-99"}])
ck("mesmo nome com outro CPF", tem(plano(), "pode ser um homônimo"), True)
nova(linha(Cliente_01="ANA LIMA"))
p = plano()
ck("nome com o prefixo do ambiente", (p["bloqueios"], gravar(p)["desfecho"], B.posts[0]["listaClienteQualificacao"][0]["idPessoa"]), ([], "gravado", 204))
nova(linha(Cliente_01="NINGUEM"))
ck("cliente que nao existe la'", tem(plano(), "ainda não está cadastrado no destino"), True)
nova(linha(Cliente_02="JOSE DA SILVA", Qualificacao_do_Cliente_02="RECLAMANTE"))
ck("o mesmo cliente duas vezes", tem(plano(), "aparece duas vezes"), True)

print("8. prazo, numero ilegivel, data invalida, CNJ que ja existe")
nova(linha())
ck("sem prazo", tem(plano(prazo=""), "Prazo da etapa: informe a data"), True)
nova(linha(Valor_Causa="12.5"))
ck("valor ambiguo", tem(plano(), "Valor da causa"), True)
nova(linha(Data_Abertura="31/02/2024"))
ck("abertura invalida", tem(plano(), "não é uma data válida"), True)
nova(linha(Numero_Processo_CNJ="0000001-23.2024.5.07.0001"))
B.cnjs["0000001-23.2024.5.07.0001"] = [{"id": "555", "numero": "0000001-23.2024.5.07.0001"}]
ck("CNJ ja existe", tem(plano(), "já tem um processo com este número (555)"), True)

print("9. o plano que a pessoa viu mudou")
nova(linha())
p = plano()
d = app._load("t"); d["processos"][0]["Etapa"] = "RECURSO"; app._save("t", d)
ck("assinatura velha e' recusada", "mudou desde que você viu" in str(gravar(p).get("detail")), True)
ck("nada enviado", B.posts, [])

print("10. o NEXTT recusa (400): a linha volta limpa e da' para tentar de novo")
nova(linha())
B.modo = "400"
r = gravar(plano())
ck("nao gravado, com a mensagem dele", (r["desfecho"], r["mensagem"]), ("nao_gravado", "Preencha o campo Foo"))
ck("linha pendente", lotes.pendente(app._load("t")["processos"][0]), True)
B.modo = "ok"
ck("segunda tentativa grava", gravar(plano())["desfecho"], "gravado")

print("11. 504 ou conexao cortada: incerto, e nao se envia de novo")
for modo in ("504", "504_sem_gravar", "excecao"):
    nova(linha())
    p = plano()
    B.modo = modo
    r = gravar(p)
    ck("%s -> incerto" % modo, r["desfecho"], "incerto")
    B.modo = "ok"
    ck("%s -> segunda tentativa recusada" % modo, gravar(p).get("http"), 409)
    ck("%s -> um POST so'" % modo, len(B.posts), 1)
def resolver(entrou, envio=None):
    e = app._load("t")["processos"][0]["_envio"]
    try:
        return app.resolver_lote("t", app.ResolverLoteReq(tipo="processos", lote=e["lote"], entrou=entrou, confirmar=True,
                                                          envio=e["id"] if envio is None else envio))
    except HTTPException as x:
        return {"http": x.status_code, "detail": x.detail}


def envelhecer():
    d = app._load("t"); d["processos"][0]["_envio"]["quando"] = 1; app._save("t", d)


ck("numero de lote proprio do direto", app._load("t")["processos"][0]["_envio"]["lote"] >= app.LOTE_DIRETO, True)
ck("'nao entrou' logo depois do erro e' recusado", resolver(False).get("http"), 409)
envelhecer()
ck("resposta de uma tela velha, sobre outro envio, e' recusada", resolver(False, envio="outro").get("http"), 409)
resolver(False)
ck("a pessoa diz que nao entrou -> pode gravar", gravar(plano())["desfecho"], "gravado")
nova(linha())
B.modo = "504"
gravar(plano())
resolver(True)
d = app._load("t")
ck("a pessoa diz que entrou -> gravado", bool(d["processos"][0].get("_gravado")), True)
ck("e o lote direto nao entra nos lotes da planilha", d["import_lotes"]["processos"]["committed"], [])

print("12. processo que ja existe: so' os campos marcados mudam")
CNJ = "0000009-99.2024.5.07.0001"


def existente():
    nova(linha(_ja_existe=True, _destino_id="8357", _match_por="cnj", Numero_Processo_CNJ=CNJ))
    B.cnjs[CNJ] = [{"id": "8357", "numero": CNJ}]
    B.processos[8357] = {"id": 8357, "numero": CNJ, "aberto": "2024-03-15", "valorCausa": 0, "situacao": 22, "tipoAcao": 11,
                         "idUnidade": [31], "processoFaseProcessual": 41, "processoTribunal": 81, "honorarioPercentual": 30,
                         "observacoesProcesso": "<p>anotação do escritório</p>", "advogados": [999], "idsFichasPersonalizadas": [7436],
                         "listaProcessosApensos": [{"id": 1, "tipo": "x"}],
                         "listaClienteQualificacao": [{"idPessoa": 777, "idProcessoQualificacaoPartes": 51}]}
existente()
p = plano(prazo="")
ck("acao", (p["acao"], p["id_destino"], p["bloqueios"]), ("completar", "8357", []))
por = {x["chave"]: (x["modo"], x["marcado"]) for x in p["campos"]}
ck("valor vazio la' -> preencher, ja marcado", por.get("valorCausa"), ("preencher", True))
ck("situacao diferente -> substituir, desmarcado", por.get("situacao"), ("substituir", False))
ck("observacoes diferentes -> substituir, desmarcado", por.get("observacoesProcesso"), ("substituir", False))
ck("o que ja esta igual nao aparece", "tipoAcao" in por or "aberto" in por, False)
ck("partes e advogados nao sao oferecidos", "advogados" in por or "listaClienteQualificacao" in por, False)
antes = copy.deepcopy(B.processos[8357])
r = gravar(p, prazo="", campos=["valorCausa"])
ck("desfecho", r["desfecho"], "gravado")
ck("so' o valor da causa mudou", B.puts[0], {**antes, "valorCausa": 1234.5})
ck("conferido", [(x["campo"], x["ok"]) for x in r["conferencia"]], [("Valor da causa", True)])
ck("nenhum POST", B.posts, [])

existente()
p = plano(prazo="")
ck("sem campo marcado e' recusado", gravar(p, prazo="", campos=[]).get("http"), 400)
ck("campo nao oferecido e' recusado", gravar(p, prazo="", campos=["advogados"]).get("http"), 400)
ck("nenhum PUT", B.puts, [])
B.processos[8357]["situacao"] = 23
ck("campo que mudou no NEXTT depois do plano", gravar(p, prazo="", campos=["situacao"]).get("http"), 409)
ck("nenhum PUT ainda", B.puts, [])

existente()
p = plano(prazo="")
B.modo = "timeout"
r = gravar(p, prazo="", campos=["situacao"])
ck("PUT sem resposta: incerto, mas a leitura de volta mostra que ficou", (r["desfecho"], [x["ok"] for x in r["conferencia"]]), ("incerto", [True]))

print("12b. a etapa vive na movimentacao: nao se oferece trocar, e o PUT leva a que esta em vigor")
existente()
B.processos[8357]["processoFaseProcessual"] = None
B.movs[8357] = [{"id": 5, "processoFaseProcessual": 999, "dataPrazoEtapa": "2025-01-01T00:00:00", "dataConclusaoEtapa": "2025-02-01T00:00:00"},
                {"id": 9, "processoFaseProcessual": 77, "dataPrazoEtapa": "2027-01-01T00:00:00", "dataConclusaoEtapa": None}]
p = plano(prazo="")
ck("etapa nao entra nos campos", "processoFaseProcessual" in [x["chave"] for x in p["campos"]], False)
ck("e a diferenca vira aviso", any("não troca etapa" in x for x in p["avisos"]), True)
ck("pedir a etapa e' recusado", gravar(p, prazo="", campos=["processoFaseProcessual"]).get("http"), 400)
r = gravar(p, prazo="", campos=["valorCausa"])
ck("o PUT leva a etapa em vigor", (r["desfecho"], B.puts[-1]["processoFaseProcessual"]), ("gravado", 77))
ck("e a conferencia nao acusa nada", [(x["campo"], x["ok"]) for x in r["conferencia"]], [("Valor da causa", True)])
nova(linha())
r = gravar(plano())
ck("na criacao, etapa e prazo sao conferidos na movimentacao", [x["ok"] for x in r["conferencia"] if x["chave"] in direto.DA_MOVIMENTACAO], [True, True])

print("13. destino sem liberacao")
nova(linha(), destino="rrodrigues")
p = plano()
ck("o plano diz que nao esta liberado", (p["liberado"], tem(p, "liberado só no ambiente de apresentação")), (False, True))
ck("gravar e' 403", gravar(p).get("http"), 403)
ck("nada enviado", (B.posts, B.puts), ([], []))
ck("a lista diz o mesmo", app.direto_lista("t")["liberado"], False)

print("14. ja gravado por uma transposicao anterior")
nova(linha())
transpostos.registrar("sintracondce", "apresentacao", [7000], "outra")
ck("barra", tem(plano(), "já foi gravado neste destino por uma transposição anterior"), True)

print("15. completar so' quando ha' certeza de qual e' o processo")
existente()
B.cnjs[CNJ] = [{"id": "8357", "numero": CNJ}, {"id": "8358", "numero": CNJ}]
ck("dois processos com o mesmo CNJ", tem(plano(prazo=""), "tem 2 processos com o número"), True)
existente()
B.cnjs[CNJ] = [{"id": "8357", "numero": ""}]
B.processos[8357]["numero"] = ""
ck("o processo so' CITA o CNJ em outro campo", tem(plano(prazo=""), "o número dele não é"), True)
existente()
B.cnjs[CNJ] = [{"id": "8357", "numero": ""}, {"id": "8400", "numero": CNJ}]
ck("o dono do numero e' outro", tem(plano(prazo=""), "o número dele não é"), True)
nova(linha(_ja_existe=True, _destino_id="8357", _match_por="nome"))
B.processos[8357] = {"id": 8357}
ck("sem CNJ e sem registro do proprio Gravar direto", tem(plano(prazo=""), "não tem CNJ"), True)
ck("nenhum PUT em nenhum dos casos", B.puts, [])

print("16. o que o proprio Gravar direto criou sem CNJ pode ser completado depois")
nova(linha(Valor_Causa=""))
ck("criou", gravar(plano())["desfecho"], "gravado")
ck("o registro guardou o numero no destino", transpostos.ja_gravados("sintracondce", "apresentacao")["7000"].get("id_destino"), "9001")
d = app._load("t"); d["processos"] = [linha(Valor_Causa="500,00")]; app._save("t", d)   # outra busca do mesmo processo
p = plano(prazo="")
ck("o plano vira completar o 9001", (p["acao"], p["id_destino"], p["bloqueios"]), ("completar", "9001", []))
r = gravar(p, prazo="", campos=["valorCausa"])
ck("PUT com o valor, e nenhum POST novo", (r["desfecho"], len(B.posts), B.puts[0]["valorCausa"]), ("gravado", 1, 500.0))

print("16b. criado sem CNJ, e o CNJ chegou depois: da' para preencher o numero")
nova(linha(Valor_Causa=""))
gravar(plano())
B.processos[9001]["numero"] = ""
d = app._load("t"); d["processos"] = [linha(Valor_Causa="", Numero_Processo_CNJ=CNJ)]; app._save("t", d)
p = plano(prazo="")
ck("completar o 9001, com o numero entre os campos", (p["bloqueios"], p["id_destino"], "numero" in [x["chave"] for x in p["campos"]]), ([], "9001", True))
B.cnjs[CNJ] = [{"id": "8400", "numero": CNJ}]
ck("mas nao se outro processo ja tem esse numero", tem(plano(prazo=""), "o número dele não é"), True)

print("16c. autuacao por documento: o proc_id e' sempre o mesmo e nao liga uma pessoa a outra")
def autuacao(cliente):
    d = app._load("t"); d["origem"] = "documentos"; d["processos"] = [linha(Cliente_01=cliente)]
    d["consolidado"] = [{"proc_id": 1, "processo": dict(d["processos"][0])}]; app._save("t", d)
nova(linha())
autuacao("JOSE DA SILVA")
ck("autuacao do JOSE criada", gravar(plano())["desfecho"], "gravado")
autuacao("ANA LIMA")
p = plano()
ck("a da ANA e' criar, nunca completar o processo do JOSE", (p["acao"], p["id_destino"], p["bloqueios"]), ("criar", None, []))
B.modo = "504"
gravar(p)
B.modo = "ok"
d3 = app._load("t"); d3["sid"] = "t2"; d3["processos"] = [linha()]; d3["consolidado"] = [{"proc_id": 1, "processo": linha()}]; app._save("t2", d3)
p3 = app.direto_plano("t2", app.DiretoReq(i=0, id_linha="1", prazo="20/01/2027"))
ck("e o envio sem resposta dela nao trava a autuacao de outra pessoa", p3["bloqueios"], [])

print("17. envio sem resposta trava o mesmo processo da origem em OUTRA sessao")
nova(linha())
B.modo = "504"
d0 = app._load("t")
gravar(plano())
B.modo = "ok"
d2 = copy.deepcopy(d0); d2["sid"] = "t2"; app._save("t2", d2)
p2 = app.direto_plano("t2", app.DiretoReq(i=0, id_linha="1", prazo="20/01/2027"))
ck("a outra sessao ve o envio em aberto", tem(p2, "por outra sessão (t,"), True)
ck("um POST so'", len(B.posts), 1)
envelhecer(); resolver(False)
p2 = app.direto_plano("t2", app.DiretoReq(i=0, id_linha="1", prazo="20/01/2027"))
ck("resolvido na primeira, destrava", p2["bloqueios"], [])

print("18. prazo: ano digitado pela metade nao passa; prazo vencido pede atencao")
nova(linha())
ck("0002-01-20", tem(plano(prazo="0002-01-20"), "Prazo da etapa"), True)
ck("1999-01-20", tem(plano(prazo="1999-01-20"), "o ano 1999 não parece certo"), True)
p = plano(prazo="10/01/2024")
ck("vencido: grava, mas vai para a janela de confirmacao", (p["bloqueios"], p["confirmar"]), ([], ["O prazo da etapa (10/01/2024) já passou."]))
ck("abertura com ano 0024", direto.data_iso("15/03/0024"), None)

print("19. CPF repetido no destino nao deixa o vinculo por documento escolher sozinho")
cad = {"nome_completo_razao_social": "JOSE DA SILVA", "cpf_cnpj": "111.111.111-11", "_ja_existe": True, "_match_por": "documento", "_destino_id": 999}
nova(linha(), clientes=[cad])
B.pessoas["clientes"].insert(0, {"id": 999, "nome": "FRANCISCO OUTRA PESSOA", "documento": "11111111111"})
ck("barra", tem(plano(), "tem 2 cadastros com o CPF/CNPJ"), True)
nova(linha(), clientes=[{**cad, "_match_por": "manual", "_destino_id": 201}])
B.pessoas["clientes"].insert(0, {"id": 999, "nome": "FRANCISCO OUTRA PESSOA", "documento": "11111111111"})
p = plano()
ck("escolha feita pela pessoa continua valendo", (p["bloqueios"], gravar(p)["desfecho"], B.posts[0]["listaClienteQualificacao"][0]["idPessoa"]), ([], "gravado", 201))

print("20. terceiro cliente do processo de origem e' dito antes de gravar")
nova(linha(Cliente_02="ANA LIMA", Qualificacao_do_Cliente_02="RECLAMANTE"))
d = app._load("t")
d["consolidado"][0]["clientes"] = [{"nome_completo_razao_social": x} for x in ("JOSE DA SILVA", "ANA LIMA", "PEDRO TERCEIRO")]
app._save("t", d)
p = plano()
ck("nomeia quem fica de fora", [("NÃO vão: PEDRO TERCEIRO" in x) for x in p["confirmar"]], [True])
ck("e aparece nos avisos", any("PEDRO TERCEIRO" in x for x in p["avisos"]), True)

print("21. a conferencia olha o prazo; o que o NEXTT nao devolve fica 'nao conferido'")
nova(linha())
B.engole = {"dataPrazoEtapa"}
r = gravar(plano())
ck("prazo engolido e' acusado", [x["campo"] for x in r["conferencia"] if x["ok"] is False], ["Prazo da etapa"])
nova(linha())
B.engole = {"dataPrazoEtapa"}; B.oculta = {"dataPrazoEtapa"}
r = gravar(plano())
ck("campo que nem vem na leitura fica sem veredito", [x["campo"] for x in r["conferencia"] if x["ok"] is None], ["Prazo da etapa"])

print("22. completar acusa o que mudou sem ter sido pedido")
existente()
p = plano(prazo="")
B.engole = {"idsFichasPersonalizadas"}
r = gravar(p, prazo="", campos=["valorCausa"])
ck("a ficha que sumiu aparece", [(x["chave"], x["ok"]) for x in r["conferencia"] if x.get("extra")], [("idsFichasPersonalizadas", False)])

print("23. advogado cadastrado duas vezes, com e sem OAB")
def duas(self, tipo):
    return [{"id": "601", "text": "BELTRANA TESTE - OAB/ 00.123"}, {"id": "602", "text": "BELTRANA TESTE"}]
orig = Falso.equipe_juridica
Falso.equipe_juridica = duas
nova(linha(Advogados="BELTRANA TESTE"))
ck("sem OAB na linha: pergunta", tem(plano(), "tem 2 cadastros com o nome “BELTRANA TESTE”"), True)
nova(linha(Advogados="BELTRANA TESTE - OAB/ 00.123"))
p = plano()
ck("com a OAB escrita igual: resolve", (p["bloqueios"], gravar(p)["desfecho"], B.posts[0]["advogados"]), ([], "gravado", [601]))
Falso.equipe_juridica = orig

print("24. etiqueta: so' as de processo, e so' as ativas")
class Cli:
    slug = "x"
    def _req(self, *a, **k):
        return {"data": [{"id": 1, "descricao": "URGENTE", "ativo": True, "etiquetaProcesso": False},
                         {"id": 2, "descricao": "URGENTE", "ativo": False, "etiquetaProcesso": True},
                         {"id": 3, "descricao": "URGENTE", "ativo": True, "etiquetaProcesso": True},
                         {"id": 4, "descricao": "STATUS SEM O CAMPO", "ativo": True}]}
rd = Real.__new__(Real); rd._cli = Cli()
ck("de atividade e inativa ficam de fora", [x["id"] for x in rd.listagem("/e/{s}", "", {})], [3, 4])

print("25. o PUT reenvia a equipe e recusa processo com usuarios liberados no sigilo")
class CliPut:
    slug = "x"
    def __init__(self, obj):
        self.obj = obj
    def _req(self, m, path, **k):
        if "/Processo/Item/" in path:
            return {"object": self.obj}
        if "ProcessosApensos" in path:
            return {"listaApensosSecundarios": []}
        return []
pn = pontas.PontaNextt.__new__(pontas.PontaNextt)
pn._cliente = lambda: CliPut({"processo": {"sigiloso": True}, "equipe": [{"id": 8356}, {"id": 10003}]})
ck("equipe vai com os ids", pn._payload_update(5, {}).get("equipe"), ["8356", "10003"])
pn._cliente = lambda: CliPut({"processo": {}, "usuariosProcessoSigiloso": [{"id": 77}]})
try:
    pn._payload_update(5, {}); ck("usuarios do sigilo", "enviou", "recusou")
except RuntimeError as e:
    ck("usuarios do sigilo", "sigilo" in str(e), True)

print()
print("APROVADO" if not falhas else "REPROVADO - %d falha(s)" % len(falhas))
raise SystemExit(1 if falhas else 0)

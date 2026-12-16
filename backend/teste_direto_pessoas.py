# -*- coding: utf-8 -*-
"""Gravar direto de clientes e partes adversas, pelas rotas do app.py, contra um NEXTT de mentira. Sem rede.

O NEXTT de mentira copia o que foi medido no apresentacao em 16/12/2026: o PUT de pessoa e' de substituicao (sem
`senhaGov` apaga a senha, sem `anexos` desliga os anexos) e o POST recusa CPF/CNPJ repetido com 400.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi import HTTPException

import app
import direto_pessoas as dp
import lotes
import pontas
import transpostos
import xlsx_io

TMP = Path(tempfile.mkdtemp(prefix="teste_direto_pessoas_"))
app.SESS_DIR = TMP
xlsx_io.OUT_DIR = TMP
transpostos.ARQ = TMP / "transpostos.json"
app._checar_destino = lambda destino=None, escrita=True: destino or "apresentacao"

falhas: list[str] = []


def ck(rotulo, obtido, esperado):
    bom = obtido == esperado
    print("   %-5s %-78s %s" % ("ok" if bom else "FALHA", rotulo, "" if bom else "obtido=%r esperado=%r" % (obtido, esperado)))
    if not bom:
        falhas.append(rotulo)


SENHA = "senha-secreta-do-gov"
CPF, CPF2, CPF3 = "86288366757", "11144477735", "39053344705"
CNPJ = "11222333000181"


def item(pid, nome, doc="", tipos=(1,), **k):
    it = {c: None for c in dp.CAMPOS_DO_PUT}
    it.update(id=pid, razaoSocial=nome, tipoPessoa="FISICA" if len(doc) != 14 else "JURIDICA_DIREITO_PRIVADO",
              cpf=doc if len(doc) == 11 else None, cnpj=doc if len(doc) == 14 else None, documento=doc or None,
              idsTipoPessoa=list(tipos), idsGruposPessoas=[], foto=None, cidade=None, acessoSistema=None,
              cliente=1 in tipos, parteAdversa=2 in tipos, colaborador=3 in tipos, advogado=4 in tipos, advogadoParteAdversa=5 in tipos,
              dataEdicao=None, usuarioEdicao=None, descricaoTipoPessoa="", participacaoProcesso=0.0)
    it.update(k)
    return it


class Banco:
    def __init__(self):
        self.pessoas = {
            100: {"item": item(100, "ANA ANTIGA", CPF, telefone1="88999990000", senhaGov=SENHA, profissao="COSTUREIRA"),
                  "anexos": [{"id": 71}, {"id": 72}], "vinculadas": [{"id": 101, "idTipoVinculo": 2}]},
            101: {"item": item(101, "BENTO SEM DOC"), "anexos": [], "vinculadas": []},
            102: {"item": item(102, "CARLA ADVOGADA", CPF3, tipos=(1, 4)), "anexos": [], "vinculadas": []},
            103: {"item": item(103, "EMPRESA ADVERSA LTDA", CNPJ, tipos=(2,)), "anexos": [], "vinculadas": []},
        }
        self.posts, self.puts, self.modo, self.prox = [], [], "ok", 9001


B = Banco()


class Falso(dp.Destino):
    def __init__(self, tenant):
        self.tenant = tenant
        self.ponta = pontas.PontaNextt(tenant)

    def escritor(self):
        if B.modo == "sem_login":
            raise RuntimeError("login recusado")
        return object()

    def documento(self, doc):
        if B.modo == "validar_caiu":
            raise RuntimeError("timeout")
        for pid, p in B.pessoas.items():
            if p["item"]["documento"] == doc:
                return {"valido": True, "existe": True, "id": pid, "nome": p["item"]["razaoSocial"]}
        return {"valido": doc != "12345678900", "existe": False, "id": None, "nome": ""}

    def ufs(self):
        if B.modo == "cidade_caiu":
            raise RuntimeError("timeout")
        return [{"codEstados": 23, "sigla": "CE"}, {"codEstados": 22, "sigla": "PI"}]

    def cidades(self, cod):
        return {23: [{"codCidades": 2312908, "nome": "Sobral"}, {"codCidades": 2304400, "nome": "Fortaleza"}]}.get(int(cod), [])

    def pessoas(self, tipo):
        if B.modo == "varredura_caiu":
            raise RuntimeError("timeout")
        t = dp.TIPOS[tipo]["id"]
        return [{"id": pid, "nome": p["item"]["razaoSocial"], "documento": p["item"]["documento"] or ""}
                for pid, p in B.pessoas.items() if t in p["item"]["idsTipoPessoa"]]

    def ler(self, pid):
        if B.modo == "leitura_caiu":
            raise RuntimeError("timeout")
        return copy.deepcopy(B.pessoas[int(pid)])

    def enviar(self, esc, metodo, pid, corpo, chave):
        corpo = copy.deepcopy(corpo)
        (B.posts if metodo == "POST" else B.puts).append(corpo)
        if B.modo == "excecao":
            raise ConnectionError("conexao cortada")
        if B.modo == "400":
            return {"ok": False, "status_http": 400, "mensagem_nextt": "Preencha o campo Foo"}
        if B.modo == "504_sem_gravar":
            return {"ok": False, "status_http": 504, "aviso": "Timeout 504"}
        if metodo == "POST":
            doc = corpo.get("cpf") or corpo.get("cnpj") or ""
            if doc and any(p["item"]["documento"] == doc for p in B.pessoas.values()):
                return {"ok": False, "status_http": 400, "mensagem_nextt": "Já existe uma pessoa cadastrada com este CPF"}
            pid, B.prox = B.prox, B.prox + 1
            it = item(pid, corpo["razaoSocial"], doc, tipos=corpo["idsTipoPessoa"])
            it.update({k: v for k, v in corpo.items() if k in it})
            B.pessoas[pid] = {"item": it, "anexos": [], "vinculadas": []}
        else:
            p = B.pessoas[int(pid)]
            for k in dp.CAMPOS_DO_PUT:                     # substituicao: o que nao veio fica vazio
                p["item"][k] = corpo.get(k)
            p["item"]["documento"] = corpo.get("cpf") or corpo.get("cnpj")
            p["anexos"] = [{"id": x} for x in corpo.get("anexos") or []]
            if "pessoasVinculadas" in corpo:
                p["vinculadas"] = [{"id": x["idPessoaVinculada"], "idTipoVinculo": x["idPessoaVinculadaTipo"]} for x in corpo["pessoasVinculadas"]]
            p["item"]["dataEdicao"] = "2026-12-16T10:00:00"
            if B.modo == "mexe_sozinho":
                p["item"]["nacionalidade"] = "MARCIANA"
                p["item"]["senhaGov"] = "outra-coisa"
                p["anexos"].pop()
        if B.modo == "504":
            return {"ok": False, "status_http": 504, "aviso": "Timeout 504"}
        return {"ok": True, "status_http": 200, "response": {"success": True, "object": {"id": int(pid)}}}


dp.Destino = Falso


def linha(nome="DORA NOVA", doc=CPF2, **k):
    r = {"tipo_de_pessoa": "FISICA", "nome_completo_razao_social": nome, "cpf_cnpj": doc}
    r.update(k)
    return r


def nova(*linhas, tipo="clientes", destino="apresentacao"):
    global B
    B = Banco()
    app._save("t", {"origem": "sintracondce", "destino": destino, "processos": [], "clientes": [], "partes_adversas": [], tipo: list(linhas)})


def req(tipo="clientes", i=0, **k):
    return app.DiretoPessoaReq(tipo=tipo, i=i, chave=dp.chave_da_linha(app._load("t")[tipo][i]), **k)


def plano(tipo="clientes", i=0):
    return app.direto_pessoas_plano("t", req(tipo, i))


def gravar(p, tipo="clientes", i=0, campos=(), assinatura=None):
    try:
        return app.direto_pessoas_gravar("t", req(tipo, i, confirmar=True, campos=list(campos),
                                                  assinatura=p["assinatura"] if assinatura is None else assinatura))
    except HTTPException as e:
        return {"http": e.status_code, "detail": e.detail}


def tem(p, trecho, onde="bloqueios"):
    return any(trecho in x for x in p[onde])


print("1. o PUT leva o cadastro inteiro: senha do gov.br, anexos e vinculos continuam la")
nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
p = plano()
ck("achou pelo CPF", (p["acao"], p["id_destino"]), ("completar", "100"))
ck("so' oferece o telefone 2, que esta vazio", [(c["chave"], c["modo"], c["marcado"]) for c in p["campos"]], [("telefone2", "preencher", True)])
ck("a senha nao sai no plano", SENHA in json.dumps(p, ensure_ascii=False), False)
r = gravar(p, campos=["telefone2"])
ck("desfecho", r.get("desfecho"), "gravado")
ck("um PUT e nenhum POST", (len(B.puts), len(B.posts)), (1, 0))
c = B.puts[0]
ck("o PUT leva a senha que estava", c.get("senhaGov"), SENHA)
ck("o PUT leva os dois anexos", c.get("anexos"), [71, 72])
ck("o PUT leva a pessoa vinculada", c.get("pessoasVinculadas"), [{"idPessoaVinculada": 101, "idPessoaVinculadaTipo": 2}])
ck("o PUT leva o que nao foi tocado", (c["telefone1"], c["profissao"], c["cpf"], c["idsTipoPessoa"]), ("88999990000", "COSTUREIRA", CPF, [1]))
ck("o telefone novo entrou", B.pessoas[100]["item"]["telefone2"], "88988881111")
ck("conferencia: so' o campo pedido, e ficou", [(x["campo"], x["ok"]) for x in r["conferencia"]], [("Telefone 2", True)])
ck("a senha nao sai na resposta", SENHA in json.dumps(r, ensure_ascii=False, default=str), False)

print("2. se o NEXTT nao devolver uma peca, nao se envia")
for peca in ("senhaGov", "login", "idsTipoPessoa"):
    nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
    p = plano()
    del B.pessoas[100]["item"][peca]
    if peca == "idsTipoPessoa":
        B.pessoas[100]["item"][peca] = []
    r = gravar(p, campos=["telefone2"])
    ck("sem %s: nenhum PUT" % peca, B.puts, [])
for peca, valor in (("anexos", [{"anexo": {"id": 71}}]), ("vinculadas", [{"id": 101}])):
    nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
    p = plano()
    B.pessoas[100][peca] = valor
    r = gravar(p, campos=["telefone2"])
    ck("%s num formato inesperado: nao gravado" % peca, (r.get("desfecho"), B.puts), ("nao_gravado", []))

print("3. a conferencia acusa o que mudou sem pedir, sem mostrar a senha")
nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
p = plano()
B.modo = "mexe_sozinho"
r = gravar(p, campos=["telefone2"])
extras = {x["campo"]: x["ficou"] for x in r["conferencia"] if x.get("extra")}
ck("acusou nacionalidade, senha e anexos", sorted(extras), ["Anexos", "Nacionalidade", "Senha do gov.br"])
ck("sem o valor da senha, nem o velho nem o novo", [s for s in (SENHA, "outra-coisa") if s in json.dumps(r, ensure_ascii=False, default=str)], [])

print("4. substituir o que esta preenchido vem desmarcado")
nova(linha("ANA ANTIGA", CPF, profissao="BORDADEIRA", email="ana@exemplo.com"))
p = plano()
ck("profissao troca (desmarcada), e-mail preenche (marcado)", sorted((c["chave"], c["modo"], c["marcado"]) for c in p["campos"]),
   [("email", "preencher", True), ("profissao", "substituir", False)])
r = gravar(p, campos=["email"])
ck("so' o marcado mudou", (B.pessoas[100]["item"]["email"], B.pessoas[100]["item"]["profissao"]), ("ana@exemplo.com", "COSTUREIRA"))
ck("campo que o plano nao ofereceu e' recusado", gravar(plano(), campos=["senhaGov"]).get("http"), 400)
ck("nenhum campo marcado e' recusado", gravar(plano(), campos=[]).get("http"), 400)

print("5. o campo mudou no NEXTT depois do plano")
nova(linha("ANA ANTIGA", CPF, profissao="BORDADEIRA"))
p = plano()
orig = app._direto_pessoa_plano
app._direto_pessoa_plano = lambda data, rq, dest, _p=dp.planejar(app._load("t")["clientes"][0], "clientes", Falso("apresentacao")): copy.deepcopy(_p)
B.pessoas[100]["item"]["profissao"] = "RENDEIRA"
r = gravar(p, campos=["profissao"])
app._direto_pessoa_plano = orig
ck("nao envia por cima", (r.get("desfecho"), B.puts), ("nao_gravado", []))

print("6. pessoa nova: um POST com os campos traduzidos, leitura de volta, linha marcada")
nova(linha(rg_inscricao_estadual="2001", orgao_emissor="SSP/CE", data_de_nascimento="10/05/1980", estado_civil="Casada", sexo="F",
           telefone_1="+55 (88) 99999-1234", telefone_tipo_1="WhatsApp", cep="62.010-000", cidade="SOBRAL", uf="ce", logradouro="RUA A",
           numero="10", observacoes="atende <de tarde> & sabado"))
p = plano()
ck("sem bloqueios", p["bloqueios"], [])
ck("acao", p["acao"], "criar")
ck("planejar nao escreve", (B.posts, B.puts, "_envio" in app._load("t")["clientes"][0]), ([], [], False))
r = gravar(p)
c = B.posts[0]
ck("desfecho e numero", (r.get("desfecho"), r.get("id")), ("gravado", 9001))
ck("cpf em digitos", c.get("cpf"), CPF2)
ck("nascimento em ISO", c.get("dataNascimento"), "1980-05-10")
ck("Casada -> CASADO(A)", c.get("estadoCivil"), "CASADO(A)")
ck("F -> FEMININO", c.get("sexo"), "FEMININO")
ck("telefone sem +55, marcado WhatsApp", (c.get("telefone1"), c.get("isWhatsapp1")), ("88999991234", True))
ck("cidade vira o id do NEXTT", c.get("idCidade"), 2312908)
ck("observacao escapada", c.get("observacoes"), "<p>atende &lt;de tarde&gt; &amp; sabado</p>")
ck("tipo cliente, sem acesso ao sistema", (c.get("idsTipoPessoa"), c.get("acessoSistema")), ([1], None))
ck("tudo ficou como enviado", [x for x in r["conferencia"] if not x["ok"]], [])
row = app._load("t")["clientes"][0]
ck("linha gravada com o numero", (row.get("_gravado") or {}).get("id"), 9001)
ck("o Transpor em lotes nao leva essa linha", lotes.pendentes(app._load("t")["clientes"]), [])
ck("gravar de novo e' recusado", gravar(p).get("http"), 409)
ck("continua um POST so'", len(B.posts), 1)

print("7. o que nao da para traduzir aparece antes de confirmar, nao some calado")
nova(linha(estado_civil="enrolada", sexo="?", telefone_1="9999-1234 / 8888-1234", email="a@b.com; c@d.com", cep="123",
           cidade="Atlântida", uf="CE", data_de_nascimento="31/02/1980", responsavel_cliente="FULANA"))
p = plano()
for trecho in ("Estado civil não vai", "Sexo não vai", "Telefone 1 não vai", "E-mail não vai", "CEP não vai", "Cidade não vai",
               "Data de nascimento não vai", "Responsável pelo cliente (FULANA) não vai"):
    ck(trecho + " (e esta na confirmacao)", tem(p, trecho, "confirmar"), True)
ck("mas nada disso impede", p["bloqueios"], [])
nova(linha(cidade="Sobral"))
ck("cidade sem UF", tem(plano(), "está sem UF", "confirmar"), True)
nova(linha(cidade="Sobral", uf="CE"))
B.modo = "cidade_caiu"
ck("consulta de cidade caiu: bloqueia", tem(plano(), "Cidade: não consegui consultar o destino"), True)

print("8. nome, tipo e documento ruins barram o cadastro")
nova(linha(nome=""))
ck("sem nome", tem(plano(), "Nome / razão social: está em branco"), True)
nova(linha(doc="1234"))
ck("documento curto", tem(plano(), "não tem 11 nem 14 dígitos"), True)
nova(linha(doc="12345678900"))
ck("o NEXTT diz que e' invalido", tem(plano(), "é inválido"), True)
nova(linha(doc="44555666000177"))
ck("CNPJ numa pessoa fisica", tem(plano(), "o documento é um CNPJ e o tipo de pessoa é física"), True)
nova(linha(doc="", tipo_de_pessoa=""))
ck("sem tipo e sem CPF", tem(plano(), "Tipo de pessoa: está em branco"), True)
nova(linha(tipo_de_pessoa=""))
ck("sem tipo mas com CPF: fisica", plano()["bloqueios"], [])

print("9. pessoa juridica nao leva campo de pessoa fisica")
nova(linha("NOVA LTDA", "44555666000177", tipo_de_pessoa="JURIDICA", rg_inscricao_estadual="0600", profissao="x", nome_mae="y"))
p = plano()
r = gravar(p)
c = B.posts[0]
ck("cnpj e inscricao estadual", (c.get("cnpj"), c.get("inscricaoEstadual"), c.get("rg"), c.get("cpf")), ("44555666000177", "0600", None, None))
ck("profissao e mae ficam de fora", (c.get("profissao"), c.get("nomeMae")), (None, None))
ck("e a pessoa foi avisada", tem(p, "Nome da mãe não vai: é campo de pessoa física", "confirmar"), True)

print("10. sem CPF/CNPJ, o nome decide se pode cadastrar")
nova(linha("Bento  Sem Doc", ""))
ck("ja ha um xara: bloqueia e diz o numero", tem(plano(), "já tem um cadastro com este nome (nº 101)"), True)
nova(linha("NINGUEM IGUAL", ""))
p = plano()
ck("sem xara: passa, com aviso na confirmacao", (p["bloqueios"], tem(p, "vai sem CPF/CNPJ", "confirmar")), ([], True))
nova(linha("EMPRESA ADVERSA LTDA", "", tipo_de_pessoa="JURIDICA"))
ck("xara so' como parte adversa: avisa", tem(plano(), "no destino como parte adversa (nº 103)", "confirmar"), True)
nova(linha("NINGUEM IGUAL", ""))
B.modo = "varredura_caiu"
ck("nao consegui olhar: bloqueia", tem(plano(), "Sem essa conferência eu não cadastro"), True)
nova(linha())
B.modo = "validar_caiu"
ck("ValidarDocumento caiu: bloqueia", tem(plano(), "Sem essa conferência eu não gravo"), True)

print("11. quem se pode editar")
nova(linha("BENTO SEM DOC", "", _ja_existe=True, _destino_id=101, _match_por="nome", profissao="PEDREIRO"))
ck("ligado so' pelo nome: nao edita", tem(plano(), "só pelo nome"), True)
nova(linha("BENTO SEM DOC", "", _ja_existe=True, _destino_id=101, _match_por="manual", profissao="PEDREIRO"))
ck("ligado a mao pela pessoa: edita", [c["chave"] for c in plano()["campos"]], ["profissao"])
nova(linha("ANA ANTIGA", CPF2, _ja_existe=True, _destino_id=100, _match_por="manual", profissao="X"))
ck("ligado a um cadastro com outro CPF: homonimo", tem(plano(), "tem outro CPF/CNPJ"), True)
nova(linha("BENTO SEM DOC", CPF, _ja_existe=True, _destino_id=101, _match_por="manual"))
ck("ligado a um e o CPF esta em outro", tem(plano(), "mas o CPF dela está no cadastro nº 100"), True)
nova(linha("CARLA ADVOGADA", CPF3, profissao="X"))
ck("tambem e' advogada: nao edita", tem(plano(), "também é de colaborador, advogado ou usuário"), True)
nova(linha("ANA ANTIGA", CPF, profissao="X"))
B.pessoas[100]["item"]["login"] = "ana"
ck("tem login externo: nao edita", tem(plano(), "tem acesso externo"), True)
nova(linha("EMPRESA ADVERSA LTDA", CNPJ, tipo_de_pessoa="JURIDICA"))
ck("existe como parte adversa e a linha e' de cliente", tem(plano(), "como parte adversa, e não como cliente"), True)
nova(linha(_ja_existe=True))
ck("marcada como existente sem numero", tem(plano(), "não guardou qual é o cadastro"), True)
nova(linha("ANA ANTIGA", CPF, telefone_1="(88) 99999-0000"))
ck("tudo igual: nada a completar", tem(plano(), "Não há nada para completar"), True)
nova(linha("ANA ANTIGA", CPF))
B.modo = "leitura_caiu"
ck("nao consegui ler: bloqueia", tem(plano(), "Não consegui ler o cadastro nº 100"), True)

print("12. parte adversa vai com o tipo 2")
nova(linha("FIRMA DO OUTRO LADO SA", "44555666000177", tipo_de_pessoa="JURIDICA"), tipo="partes_adversas")
r = gravar(plano("partes_adversas"), "partes_adversas")
ck("idsTipoPessoa", B.posts[0]["idsTipoPessoa"], [2])
ck("linha da lista certa marcada", (app._load("t")["partes_adversas"][0].get("_gravado") or {}).get("id"), 9001)

print("13. o NEXTT recusa (400): a linha volta limpa")
nova(linha())
B.modo = "400"
r = gravar(plano())
ck("nao gravado, com a mensagem dele", (r["desfecho"], r["mensagem"]), ("nao_gravado", "Preencha o campo Foo"))
ck("linha pendente", lotes.pendente(app._load("t")["clientes"][0]), True)
B.modo = "ok"
ck("segunda tentativa grava", gravar(plano())["desfecho"], "gravado")

print("14. 504 ou conexao cortada ao cadastrar: incerto, e nao se envia de novo")
for modo in ("504", "504_sem_gravar", "excecao"):
    nova(linha())
    p = plano()
    B.modo = modo
    r = gravar(p)
    ck("%s: incerto" % modo, r.get("desfecho"), "incerto")
    ck("%s: a linha fica presa" % modo, (app._load("t")["clientes"][0].get("_envio") or {}).get("estado"), "incerto")
    B.modo = "ok"
    ck("%s: o plano barra" % modo, tem(plano(), "a resposta não chegou"), True)
    n = len(B.posts)
    gravar(p)
    ck("%s: nenhum POST a mais" % modo, len(B.posts), n)
e = app._load("t")["clientes"][0]["_envio"]
d = app._load("t"); d["clientes"][0]["_envio"]["quando"] = 1; app._save("t", d)
app.resolver_lote("t", app.ResolverLoteReq(tipo="clientes", lote=e["lote"], entrou=False, confirmar=True, envio=e["id"]))
ck("depois de a pessoa dizer que nao entrou, da' para tentar", gravar(plano())["desfecho"], "gravado")

print("15. 504 ao completar: relê e diz o que ficou")
nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
p = plano()
B.modo = "504"
r = gravar(p, campos=["telefone2"])
ck("incerto, mas conferido", (r["desfecho"], [(x["campo"], x["ok"]) for x in r["conferencia"]]), ("incerto", [("Telefone 2", True)]))

print("16. travas da rota")
nova(linha())
p = plano()
ck("assinatura errada", gravar(p, assinatura="outra").get("http"), 409)
try:
    app.direto_pessoas_gravar("t", req(assinatura=p["assinatura"]))
    ck("sem confirmar", "passou", 400)
except HTTPException as x:
    ck("sem confirmar", x.status_code, 400)
rq = req(confirmar=True, assinatura=p["assinatura"])
d = app._load("t"); d["clientes"].insert(0, linha("OUTRA", CPF3)); app._save("t", d)
try:
    app.direto_pessoas_gravar("t", rq)
    ck("a lista mudou debaixo da tela", "passou", 409)
except HTTPException as x:
    ck("a lista mudou debaixo da tela", x.status_code, 409)
ck("nada foi enviado", (B.posts, B.puts), ([], []))
nova(linha(), destino="rrodrigues")
p = plano()
ck("producao: o plano diz que nao esta liberado", (p["liberado"], tem(p, "liberado só no ambiente de apresentação")), (False, True))
ck("producao: gravar e' 403", gravar(p).get("http"), 403)
nova(linha())
p = plano()
B.modo = "sem_login"
ck("sem login: 502 e a linha nao foi marcada", (gravar(p).get("http"), lotes.pendente(app._load("t")["clientes"][0])), (502, True))

print("18. CPF que nao se le nao desliga a trava de homonimo")
for doc, tp in (("1114447773", "FISICA"), (CPF2, "JURIDICA"), ("nao informado", "FISICA")):
    nova(linha("ANA ANTIGA", doc, tipo_de_pessoa=tp, _ja_existe=True, _destino_id=100, _match_por="manual", email="outra@exemplo.com"))
    p = plano()
    ck("%s / %s: bloqueia" % (doc, tp), (tem(p, "CPF/CNPJ"), p["campos"]), (True, []))
    gravar(p, campos=["email"])
    ck("%s / %s: nenhum PUT" % (doc, tp), B.puts, [])

print("19. dois homonimos sem CPF ligados a mao ao mesmo cadastro")
nova(linha("BENTO SEM DOC", "", _ja_existe=True, _destino_id=101, _match_por="manual", nome_mae="MAE DO PRIMEIRO"),
     linha("BENTO SEM DOC", "", _ja_existe=True, _destino_id=101, _match_por="manual", profissao="PINTOR"))
ck("a primeira nao edita", tem(plano(i=0), "mais de uma linha"), True)
ck("a segunda tambem nao", tem(plano(i=1), "mais de uma linha"), True)

print("20. linha com CPF procura xara no destino")
nova(linha("BENTO SEM DOC", CPF2))
p = plano()
ck("xara sem CPF vai para a confirmacao, com o numero", tem(p, "sem CPF/CNPJ (nº 101)", "confirmar"), True)
nova(linha("ANA ANTIGA", CPF2))
p = plano()
ck("xara com outro CPF e' so' aviso de homonimo", (tem(p, "com CPF/CNPJ diferente", "avisos"), p["confirmar"]), (True, []))
nova(linha("EMPRESA ADVERSA LTDA", "44555666000177", tipo_de_pessoa="JURIDICA"))
ck("xara no outro tipo vai para a confirmacao", tem(plano(), "como parte adversa (nº 103)", "confirmar"), True)
nova(linha())
B.modo = "varredura_caiu"
ck("varredura caiu: bloqueia mesmo com CPF", tem(plano(), "Sem essa conferência eu não cadastro"), True)

print("21. envio em aberto da mesma pessoa segura as outras linhas dela")
for campo_igual in (linha("MARIA DUPLA", ""), linha("OUTRA GRAFIA", CPF2), linha("maria  dupla", "15350946056")):
    primeira = linha("MARIA DUPLA", CPF2 if campo_igual["nome_completo_razao_social"] == "OUTRA GRAFIA" else "", _envio={"lote": 0, "estado": "incerto", "id": "x", "quando": 1})
    nova(campo_igual)
    d = app._load("t"); d["partes_adversas"] = [primeira]; app._save("t", d)
    p = plano()
    ck("%s: bloqueia" % campo_igual["nome_completo_razao_social"], tem(p, "sem resposta do NEXTT nesta sessão"), True)
    gravar(p)
    ck("%s: nenhum POST" % campo_igual["nome_completo_razao_social"], B.posts, [])
nova(linha("MARIA DUPLA", ""), linha("MARIA DUPLA", ""))
velho = plano(i=1)
ck("antes do envio em aberto passava", velho["bloqueios"], [])
B.modo = "504_sem_gravar"
gravar(plano(i=0))
B.modo = "ok"
gravar(velho, i=1)
ck("depois do 504 da primeira, a segunda nao sai", len(B.posts), 1)

print("22. uma gravacao de pessoa por vez no destino")
nova(linha())
p = plano()
trava = app._DIRETO_PESSOA_LOCKS.setdefault("apresentacao", __import__("threading").Lock())
trava.acquire()
ck("com outra em andamento: 409", gravar(p).get("http"), 409)
ck("e nada saiu", (B.posts, lotes.pendente(app._load("t")["clientes"][0])), ([], True))
trava.release()
ck("depois que ela termina, grava", gravar(p).get("desfecho"), "gravado")
nova(linha())
p = plano()
B.modo = "excecao"
gravar(p)
ck("a trava e' solta mesmo com excecao no envio", trava.locked(), False)

print("23. observacao que e' so' um print nao conta como em branco")
nova(linha("ANA ANTIGA", CPF, observacoes="ligar depois"))
B.pessoas[100]["item"]["observacoes"] = '<p><img src="data:image/png;base64,AAAA"></p>'
p = plano()
ck("oferecida como substituir, desmarcada", [(c["chave"], c["modo"], c["marcado"], c["esta"]) for c in p["campos"]], [("observacoes", "substituir", False, "(imagem ou tabela, sem texto)")])
nova(linha("ANA ANTIGA", CPF, observacoes="ligar depois"))
p = plano()
B.pessoas[100]["item"]["observacoes"] = '<p><img src="data:image/png;base64,BBBB"></p>'
orig = app._direto_pessoa_plano
app._direto_pessoa_plano = lambda data, rq, dest, _p=p: copy.deepcopy({**_p, "bloqueios": []})
r = gravar(p, campos=["observacoes"])
app._direto_pessoa_plano = orig
ck("print colado depois do plano barra o PUT", (r.get("desfecho"), B.puts), ("nao_gravado", []))

print("24. a conferencia nao mostra valor de campo que ela nao conhece")
nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
B.pessoas[100]["item"]["senha"] = "SENHA-EXTERNA-DA-ANA"
p = plano()
_enviar = Falso.enviar
def _apaga_senha(self, esc, metodo, pid, corpo, chave):
    r = _enviar(self, esc, metodo, pid, corpo, chave)
    B.pessoas[100]["item"]["senha"] = "HASH-NOVO"
    B.pessoas[100]["item"]["campoDesconhecido"] = "token-123"
    return r
Falso.enviar = _apaga_senha
r = gravar(p, campos=["telefone2"])
Falso.enviar = _enviar
extras = {x["campo"]: x["ficou"] for x in r["conferencia"] if x.get("extra")}
ck("acusa senha de acesso e o campo desconhecido", sorted(extras), ["Senha de acesso", "campoDesconhecido"])
ck("sem nenhum dos valores", [s for s in ("SENHA-EXTERNA-DA-ANA", "HASH-NOVO", "token-123") if s in json.dumps(r, ensure_ascii=False, default=str)], [])

print("25. telefone: so' vai o que e' um telefone inteiro")
def tel(v):
    c, m, imp, fora = dp._montar(linha(telefone_1=v), Falso("apresentacao"))
    return c.get("telefone1")
for v, esperado in (("(88) 99999-1234", "88999991234"), ("88999991234", "88999991234"), ("+55 88 99999-1234", "88999991234"), ("(88) 9 9999-1234", "88999991234"),
                    ("88 3611-1234", "8836111234"), ("(088) 3611-1234", "8836111234"), ("3611-1234", "36111234"), ("55 3611-1234", "5536111234"),
                    ("3611-1234 r 22", None), ("3611-1234 ramal 2", None), ("99999-1234 (2)", None), ("3611-1234, 35", None), ("3611-1234 e 35", None), ("+1 415 555 1234", None)):
    ck(v, tel(v), esperado)

print("26. o numero do chatbot guardado volta no PUT")
nova(linha("ANA ANTIGA", CPF, telefone_2="88 98888-1111"))
B.pessoas[100]["item"]["chatbotWhatsappTelefone"] = "88977776666"
p = plano()
gravar(p, campos=["telefone2"])
ck("chatbotWhatsappTelefone", B.puts[0].get("chatbotWhatsappTelefone"), "88977776666")

print("27. o que depende de um dado que seria trocado nao vem marcado")
nova(linha("ANA ANTIGA", CPF, telefone_1="85 3333-4444", telefone_tipo_1="WhatsApp", nome_telefone_1="VIZINHA MARIA", logradouro="RUA DAS FLORES", numero="100", complemento="apto 302"))
B.pessoas[100]["item"]["rua"] = "AV. JOHN SANFORD"
p = plano()
ck("nada vem marcado", sorted(c["chave"] for c in p["campos"] if c["marcado"]), [])
ck("contato e whatsapp exigem o telefone", sorted((c["chave"], c.get("exige")) for c in p["campos"] if c.get("exige")), [("isWhatsapp1", "telefone1"), ("nomeContato1", "telefone1")])
r = gravar(p, campos=["nomeContato1"])
ck("contato sem o telefone: nao envia", (r.get("desfecho"), B.puts), ("nao_gravado", []))
r = gravar(p, campos=["nomeContato1", "telefone1"])
ck("com o telefone: envia", (r.get("desfecho"), B.pessoas[100]["item"]["telefone1"], B.pessoas[100]["item"]["nomeContato1"]), ("gravado", "8533334444", "VIZINHA MARIA"))
nova(linha("ANA ANTIGA", CPF, telefone_1="3611-1234 ramal 2", nome_telefone_1="RECEPCAO", profissao="BORDADEIRA"))
ck("telefone que nao vai: o contato dele nem e' oferecido", [c["chave"] for c in plano()["campos"]], ["profissao"])

print("28. nome corrigido na lista + CPF digitado no cartao nao recria quem ja foi gravado")
nova(linha("MARIA DA SILVA", "", _gravado={"lote": 10000, "id": 9001}))
d = app._load("t"); d["consolidado"] = [{"proc_id": "1", "clientes": [linha("MARIA SILVA", "")]}]; app._save("t", d)
try:
    app.editar_consolidado("t", app.EditarConsReq(proc_id="1", clientes=[linha("MARIA SILVA", CPF2)]))
    ck("recusa", "passou", 409)
except HTTPException as x:
    ck("recusa", x.status_code, 409)
ck("a lista continua com uma linha so'", len(app._load("t")["clientes"]), 1)

print("29. ajustes da segunda revisao")
for v, esperado in (("08007260101", "08007260101"), ("0800 726 0101", "08007260101"), ("0800-726-0101", "08007260101"), ("03001234567", "03001234567")):
    ck(v, tel(v), esperado)
aberto = {"partes_adversas": [linha("JOSE DA SILVA", CPF2, _envio={"lote": 0, "estado": "incerto"})]}
ck("homonimo com outro CPF nao fica preso pelo envio do primeiro", dp.envio_parecido(linha("JOSE DA SILVA", "15350946056"), aberto), "")
ck("sem CPF de um lado, continua preso", bool(dp.envio_parecido(linha("JOSE DA SILVA", ""), aberto)), True)
nova(linha("BENTO SEM DOC", CPF2, _ja_existe=True, _destino_id=101, _match_por="manual"), linha("BENTO SEM DOC", "15350946056"))
ck("xara com outro CPF na sessao nao barra completar o ligado a mao", [c["chave"] for c in plano()["campos"]], ["cpf"])
nova(linha("ANA ANTIGA", CPF, numero="100", complemento="apto 302"))
B.pessoas[100]["item"]["rua"] = "AV. JOHN SANFORD"
ck("numero e complemento sem rua na linha vem desmarcados", sorted((c["chave"], c["marcado"]) for c in plano()["campos"]), [("complemento", False), ("numero", False)])
nova(linha("ANA PEREIRA", CPF, _gravado={"lote": 10000, "id": 100}), linha("BRUNO LIMA", CPF2))
d = app._load("t"); d["consolidado"] = [{"proc_id": "1", "clientes": [linha("ANA PEREIRA", "")]}, {"proc_id": "2", "clientes": [linha("BRUNO LIMA", "")]}]; app._save("t", d)
r = app.editar_consolidado("t", app.EditarConsReq(proc_id="2", clientes=[linha("BRUNO LIMA JUNIOR", "")]))
ck("editar o cartao de outra pessoa continua permitido", r["ok"], True)

print("17. a lista da tela")
nova(linha("UMA", CPF2), linha("DUAS", "", _ja_existe=True, _destino_id=101), linha("TRES", "", _gravado={"lote": 10000, "id": 55}))
lst = app.direto_pessoas_lista("t", "clientes")
ck("estados", [(x["nome"], x["estado"], x["id_destino"]) for x in lst["pessoas"]], [("UMA", "criar", None), ("DUAS", "existe", 101), ("TRES", "gravado", 55)])
ck("sem envio em aberto", lst["incertos"], [])
nova(linha("UMA", CPF2, _envio={"lote": 10000, "estado": "incerto", "id": "abc", "quando": 1}))
ck("o envio em aberto vem do servidor, com o que o botao precisa", [(g["lote"], g["envio"], g["n"]) for g in app.direto_pessoas_lista("t", "clientes")["incertos"]], [(10000, "abc", 1)])

print()
if falhas:
    print("%d FALHA(S):" % len(falhas))
    for f in falhas:
        print("  -", f)
    sys.exit(1)
print("tudo ok")

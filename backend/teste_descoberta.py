# -*- coding: utf-8 -*-
"""teste_descoberta.py - descoberta de processos por OAB / CNPJ / CPF. OFFLINE (fontes simuladas).

Rodar:  python teste_descoberta.py   (de dentro de backend/)

O que fica provado aqui (a rede e' trocada por respostas prontas, no formato real do Comunica):
  - OAB: processos consolidados por CNJ; sem lado conhecido a planilha sai SEM cliente/adversa (nao chuta)
  - CNPJ: Receita devolve o nome; razao social que volta ZERO no diario nao derruba a busca (acha outra grafia);
          homonimo e' cortado pelo escore; cliente = entidade; polo da entidade define as qualificacoes
  - CPF: exige o nome; digito invalido recusado; cliente vai com o CPF
  - sessao: mesmo formato do minerar (processos/clientes/partes_adversas/consolidado), CNJ repetido entra 1x
  - cnpj_publico: cascata (429 -> proxima base), 404 = nao existe, cache evita 2a chamada, DV invalido sem rede
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import cnpj_publico  # noqa: E402
import descoberta  # noqa: E402
import mapper  # noqa: E402
from vocabulario import Vocabulario  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


def com(cnj, trib, orgao, classe, data, partes, advs=()):
    """Uma comunicacao no formato do Comunica."""
    return {
        "numero_processo": cnj, "numeroprocessocommascara": descoberta._mascara(cnj),
        "siglaTribunal": trib, "nomeOrgao": orgao, "nomeClasse": classe,
        "data_disponibilizacao": data, "tipoComunicacao": "Intimacao", "texto": "texto " * 5,
        "link": "http://x", "destinatarios": [{"nome": n, "polo": p} for n, p in partes],
        "destinatarioadvogados": [{"advogado": {"id": 1, "nome": n, "numero_oab": o, "uf_oab": u}}
                                  for n, o, u in advs],
    }


CNJ_A = "00001112220255070001"
CNJ_B = "00003334420255070002"
CNJ_C = "00005556620254050001"
CNJ_D = "00007778820258060001"

ENTIDADE_DIARIO = "SIND DAS EMPR DE ASSEIO E CONSERV NO ESTADO DO CEARA"
ENTIDADE_RAZAO = "SINDICATO DAS EMPRESAS DE ASSEIO E CONSERVACAO DO ESTADO DO CEARA"
COMUNICACOES = [
    com(CNJ_A, "TRT7", "1a Vara do Trabalho de Fortaleza", "ATOrd", "2026-10-01",
        [(ENTIDADE_DIARIO, "A"), ("EMPRESA DE LIMPEZA ALFA LTDA", "P")], [("ADV UM", "21594", "CE")]),
    com(CNJ_A, "TRT7", "1a Vara do Trabalho de Fortaleza", "ATOrd", "2026-10-09",
        [(ENTIDADE_DIARIO, "A"), ("EMPRESA DE LIMPEZA ALFA LTDA", "P")], [("ADV UM", "21594", "CE")]),
    com(CNJ_B, "TRT7", "2a Vara do Trabalho de Fortaleza", "ATSum", "2026-09-20",
        [("CONDOMINIO BETA", "A"), (ENTIDADE_DIARIO, "P")], [("ADV DOIS", "999", "CE")]),
    com(CNJ_C, "TRF5", "5a Vara Federal", "Procedimento Comum", "2026-08-02",
        [("JOSE DA SILVA LTDA", "A"), ("UNIAO", "P")]),                       # carona: nao e' da entidade
]


class FakeDJEN:
    """Troca as chamadas de rede do core/descoberta_djen do Lexis por respostas prontas."""
    def __init__(self, dj, comunicacoes, razao_zero=None):
        self.dj, self.com, self.razao_zero, self.chamadas = dj, comunicacoes, razao_zero, []
        self._o = (dj.buscar_comunicacoes_oab, dj.buscar_comunicacoes_por_nome)

    def __enter__(self):
        def oab(numero, uf, **kw):
            self.chamadas.append(("oab", numero, uf))
            return self._resp(self.com, f"{numero}/{uf}")

        def nome(termo, **kw):
            self.chamadas.append(("nome", termo, kw.get("max_paginas")))
            if kw.get("max_paginas") == 1:               # probe de grafia
                n = 0 if (self.razao_zero and termo.upper() == self.razao_zero.upper()) else 7
                return {"total_count": n, "comunicacoes": []}
            return self._resp(self.com, termo)

        self.dj.buscar_comunicacoes_oab, self.dj.buscar_comunicacoes_por_nome = oab, nome
        return self

    def __exit__(self, *a):
        self.dj.buscar_comunicacoes_oab, self.dj.buscar_comunicacoes_por_nome = self._o

    @staticmethod
    def _resp(coms, termo):
        return {"ok": True, "parcial": False, "aviso_parcial": None, "total_count": len(coms),
                "paginas_lidas": 1, "comunicacoes": coms, "janela": ["2026-08-01", "2026-11-01"],
                "oab": termo, "termo": termo}


def sem_capa(*a, **k):
    return {}, {}


BUSCAR_CAPAS_REAL = descoberta.buscar_capas
descoberta.buscar_capas = sem_capa
dj = descoberta._djen()
vocab = Vocabulario()

# ---------------------------------------------------------------- OAB
print("OAB")
with FakeDJEN(dj, COMUNICACOES):
    lev = descoberta.buscar("oab", "21.594", uf="ce")
confere("OAB: 3 processos distintos (CNJ repetido consolidado)", lev["processos_distintos"] == 3, lev["processos_distintos"])
confere("OAB: nao filtra por identidade (nao ha nome)", lev["filtro_identidade"] is None)
pa = next(p for p in lev["processos"] if p["cnj"] == CNJ_A)
confere("OAB: duas comunicacoes do mesmo CNJ = 1 processo com n=2", pa["n_comunicacoes"] == 2, pa["n_comunicacoes"])
confere("OAB: advogados por processo", pa["advogados"] and pa["advogados"][0]["oab"] == "21594", pa["advogados"])

sess = descoberta.montar_sessao(lev, [CNJ_A, CNJ_A, CNJ_B], vocab, destino="rrodrigues")
confere("sessao OAB: CNJ repetido entra 1 vez", len(sess["processos"]) == 2, len(sess["processos"]))
confere("sessao OAB: formato do minerar", all(k in sess for k in
        ("processos", "clientes", "partes_adversas", "consolidado", "anexos", "fichas", "erros")))
r0 = sess["processos"][0]
confere("sessao OAB: CNJ com mascara", r0["Numero_Processo_CNJ"] == "0000111-22.2025.5.07.0001", r0["Numero_Processo_CNJ"])
confere("sessao OAB: SEM cliente (lado desconhecido, nao chuta)", r0["Cliente_01"] == "" and r0["Parte_Adversa_01"] == "")
confere("sessao OAB: qualificacao fica em branco", r0["Qualificacao_do_Cliente_01"] == "")
confere("sessao OAB: partes vao como informacao na observacao", "Partes:" in r0["Observacoes_Processo"]
        and "ativo" in r0["Observacoes_Processo"], r0["Observacoes_Processo"])
confere("sessao OAB: avisa que falta cliente", len(sess["erros"]) == 2)
confere("sessao OAB: todas as colunas do template", set(r0) == set(mapper.COLS_PROCESSOS))

sess2 = descoberta.montar_sessao(lev, [CNJ_A], vocab, destino="rrodrigues", cliente_manual="CLIENTE MANUAL")
confere("sessao OAB com cliente informado: Cliente_01 preenchido", sess2["processos"][0]["Cliente_01"] == "CLIENTE MANUAL")
confere("sessao OAB com cliente informado: cadastro do cliente criado", len(sess2["clientes"]) == 1)

# ---------------------------------------------------------------- CNPJ
print("CNPJ")
RECEITA = {"cnpj": "23.443.849/0001-35", "cnpj_limpo": "23443849000135", "razao_social": ENTIDADE_RAZAO,
           "nome_fantasia": "SEEACONCE", "situacao": "ATIVA", "fonte": "brasilapi",
           "endereco": {"logradouro": "RUA X", "numero": "10", "bairro": "CENTRO", "municipio": "FORTALEZA",
                        "uf": "CE", "cep": "60000000"}, "telefones": ["85999990000"], "emails": ["a@b.c"]}
chamou = []
cnpj_publico.consultar = lambda c, **k: (chamou.append(c), RECEITA)[1]
with FakeDJEN(dj, COMUNICACOES, razao_zero=descoberta._ident().normalizar(ENTIDADE_RAZAO)) as fk:
    lev = descoberta.buscar("cnpj", "23.443.849/0001-35")
confere("CNPJ: consultou a Receita com os digitos", chamou == ["23443849000135"], chamou)
confere("CNPJ: Receita devolvida na resposta", lev["receita"]["razao_social"] == ENTIDADE_RAZAO)
confere("CNPJ: grafia que da zero nao foi a escolhida", lev["termo"].upper() != descoberta._ident().normalizar(ENTIDADE_RAZAO), lev["termo"])
confere("CNPJ: probou variantes (teto)", 0 < len(lev["variantes_probadas"]) <= descoberta.MAX_VARIANTES)
cnjs = {p["cnj"] for p in lev["processos"]}
confere("CNPJ: processos da entidade mantidos", {CNJ_A, CNJ_B} <= cnjs, cnjs)
confere("CNPJ: carona (outra parte) cortado pelo escore", CNJ_C not in cnjs, lev["filtro_identidade"])
confere("CNPJ: filtro informa o que cortou", lev["filtro_identidade"]["n_cortados"] == 1)
pa = next(p for p in lev["processos"] if p["cnj"] == CNJ_A)
pb = next(p for p in lev["processos"] if p["cnj"] == CNJ_B)
confere("CNPJ: polo da entidade identificado (A / P)", (pa["polo_casado"], pb["polo_casado"]) == ("A", "P"),
        (pa["polo_casado"], pb["polo_casado"]))
print("       escore da grafia abreviada:", pa["escore_identidade"])

sess = descoberta.montar_sessao(lev, [CNJ_A, CNJ_B], vocab, destino="rrodrigues")
ra, rb = sess["processos"]
confere("sessao CNPJ: cliente = razao social da Receita", ra["Cliente_01"] == ENTIDADE_RAZAO, ra["Cliente_01"])
confere("sessao CNPJ: TRT + polo ativo = RECLAMANTE", ra["Qualificacao_do_Cliente_01"] == "RECLAMANTE", ra["Qualificacao_do_Cliente_01"])
confere("sessao CNPJ: adversa = polo oposto", ra["Parte_Adversa_01"] == "EMPRESA DE LIMPEZA ALFA LTDA", ra["Parte_Adversa_01"])
confere("sessao CNPJ: adversa e' RECLAMADO(A)", ra["Qualificacao_Parte_Adversa_01"] == "RECLAMADO(A)")
confere("sessao CNPJ: entidade RE -> qualificacoes invertidas", rb["Qualificacao_do_Cliente_01"] == "RECLAMADO(A)"
        and rb["Parte_Adversa_01"] == "CONDOMINIO BETA" and rb["Qualificacao_Parte_Adversa_01"] == "RECLAMANTE",
        (rb["Qualificacao_do_Cliente_01"], rb["Parte_Adversa_01"]))
confere("sessao CNPJ: cadastro do cliente com CNPJ e endereco", sess["clientes"][0]["cpf_cnpj"] == "23443849000135"
        and sess["clientes"][0]["cidade"] == "FORTALEZA" and sess["clientes"][0]["tipo_de_pessoa"] == "JURIDICA_DIREITO_PRIVADO")
confere("sessao CNPJ: partes adversas viram cadastro proprio", {x["nome_completo_razao_social"] for x in sess["partes_adversas"]}
        == {"EMPRESA DE LIMPEZA ALFA LTDA", "CONDOMINIO BETA"})
confere("sessao CNPJ: sem aviso de cliente", sess["erros"] == [])

# Receita fora do ar mas nome digitado: segue pelo nome
cnpj_publico.consultar = lambda c, **k: {"erro": "Nenhuma base de CNPJ respondeu", "cnpj": "x", "bases_em_espera": ["brasilapi"]}
with FakeDJEN(dj, COMUNICACOES):
    lev_n = descoberta.buscar("cnpj", "23.443.849/0001-35", nome=ENTIDADE_DIARIO)
confere("CNPJ: Receita fora do ar + nome digitado = busca segue", lev_n["processos_distintos"] >= 2 and lev_n["receita"]["erro"])
try:
    with FakeDJEN(dj, COMUNICACOES):
        descoberta.buscar("cnpj", "23.443.849/0001-35")
    confere("CNPJ: Receita fora do ar sem nome = erro claro", False)
except descoberta.DescobertaErro as e:
    confere("CNPJ: Receita fora do ar sem nome = erro claro", "nome" in str(e).lower(), e)

# Caso REAL (SEEACONCE, 17/11/2026): "ESTADO DO CEARA" e "SINDIMISSAO" pontuam 1,00 contra o nome da Receita e o
# desempate por ordem trocava o lado. Vale a parte com token especifico identico (SEEACONCE).
RF_REAL = dict(RECEITA, razao_social="SIND DOS TRAB PRESTAD DE SERV TERCEIRIZAD EM ASSEIO, CONSERV, SERV ADMINIS, "
                                       "ADM DE MAO-DE-OBRA E DE LIMP PUB E PRIV NO EST DO CEARA - SEEACONCE")
CNJ_E = "97748148320025070004"
CNJ_F = "96769661820245070007"
REAIS = [
    com(CNJ_E, "TST", "Turma", "RR", "2026-11-05", [
        ("COMSERVI COMERCIAL DE SERVICOS IMOBILIARIOS LTDA", "P"), ("ESTADO DO CEARA", "A"),
        ("SEEACONCE-SIND EMP EM EMP.DE ASSEIO CONS. LOC E ADM DE I. C.", "P")]),
    com(CNJ_F, "TRT7", "7a Vara", "ATSum", "2026-11-06", [
        ("SEEACONCE", "A"), ("SINDIMISSAO", "A"), ("CICERA COSTA", "P")]),
    com(CNJ_B, "TST", "Turma", "RR", "2026-11-07", [("ESTADO DO CEARA", "A"), ("OUTRA EMPRESA LTDA", "P")]),
]
cnpj_publico.consultar = lambda c, **k: RF_REAL
with FakeDJEN(dj, REAIS, razao_zero="x"):
    lev = descoberta.buscar("cnpj", "23.443.849/0001-35")
pe = next(p for p in lev["processos"] if p["cnj"] == CNJ_E)
pf = next(p for p in lev["processos"] if p["cnj"] == CNJ_F)
pg = next((p for p in lev["processos"] if p["cnj"] == CNJ_B), None)
confere("real: entre ESTADO DO CEARA e SEEACONCE-SIND vale o especifico (lado P, nao A)",
        pe["parte_casada"].startswith("SEEACONCE") and pe["polo_casado"] == "P" and not pe["identidade_fraca"],
        (pe["parte_casada"], pe["polo_casado"]))
confere("real: SINDIMISSAO (so prefixo SIND) nao vence SEEACONCE", pf["parte_casada"] == "SEEACONCE" and pf["polo_casado"] == "A",
        (pf["parte_casada"], pf["polo_casado"]))
confere("real: so casou por palavra generica = processo fica, lado NAO e afirmado",
        pg is not None and pg["identidade_fraca"] and pg["polo_casado"] == "", pg and (pg["parte_casada"], pg["polo_casado"]))
sess = descoberta.montar_sessao(lev, [CNJ_E, CNJ_B], vocab, destino="rrodrigues")
re_, rg = sess["processos"]
confere("real: sessao com lado afirmado so onde ha token especifico",
        re_["Qualificacao_do_Cliente_01"] == "RECLAMADO(A)" and re_["Parte_Adversa_01"] == "ESTADO DO CEARA"
        and re_["Qualificacao_Parte_Adversa_01"] == "RECLAMANTE",
        (re_["Qualificacao_do_Cliente_01"], re_["Parte_Adversa_01"]))
confere("real: lado incerto = qualificacao e adversa em branco (humano completa)",
        rg["Qualificacao_do_Cliente_01"] == "" and rg["Parte_Adversa_01"] == "", (rg["Qualificacao_do_Cliente_01"], rg["Parte_Adversa_01"]))
cnpj_publico.consultar = lambda c, **k: RECEITA

# ---------------------------------------------------------------- CPF
print("CPF")
for args, quero in [(("cpf", "529.982.247-26"), "invalido"), (("cpf", "529.982.247-25"), "NOME")]:
    try:
        descoberta.buscar(*args)
        confere("CPF %s recusado" % args[1], False)
    except descoberta.DescobertaErro as e:
        confere("CPF %s recusado (%s)" % (args[1], quero), quero.lower() in str(e).lower(), e)
try:
    descoberta.buscar("cnpj", "11.111.111/1111-11")
    confere("CNPJ invalido recusado", False)
except descoberta.DescobertaErro:
    confere("CNPJ invalido recusado (sem rede)", True)
with FakeDJEN(dj, COMUNICACOES):
    lev = descoberta.buscar("cpf", "529.982.247-25", nome="CONDOMINIO BETA")
confere("CPF: busca por nome da parte", lev["processos_distintos"] == 1 and lev["processos"][0]["cnj"] == CNJ_B,
        [p["cnj"] for p in lev["processos"]])
sess = descoberta.montar_sessao(lev, [CNJ_B], vocab, destino="rrodrigues")
confere("sessao CPF: cliente com o CPF, tipo FISICA", sess["clientes"][0]["cpf_cnpj"] == "52998224725"
        and sess["clientes"][0]["tipo_de_pessoa"] == "FISICA", sess["clientes"])
confere("sessao CPF: sem Receita no resultado", lev["receita"] is None)

# Caso REAL (17/11/2026): CPF + nome de pessoa. A variante mais solta achou 1.086 publicacoes e o corte de entidade
# (0,70) deixou 15 homonimos (escore 0,75) entrarem. Pessoa: so o nome completo e corte 0,95.
NOME_PF = "FRANCISCO CARLOS BATISTA JUNIOR"
PF = [
    com(CNJ_A, "TRT7", "1a VT", "ATOrd", "2026-10-01", [(NOME_PF, "A"), ("EMPRESA X LTDA", "P")]),
    com(CNJ_B, "TJMG", "Vara", "Procedimento", "2026-10-02", [("FRANCISCO CARLOS BATISTA NETO", "A"), ("BANCO Y SA", "P")]),
    com(CNJ_C, "TJMG", "Vara", "Procedimento", "2026-10-03", [("FRANCISCO CARLOS DE SOUZA", "A"), ("BANCO Z SA", "P")]),
]
with FakeDJEN(dj, PF) as fk:
    lev = descoberta.buscar("cpf", "529.982.247-25", nome=NOME_PF)
confere("CPF pessoa: so o nome digitado e' provado (sem janelas que alargam a rede)",
        [v["origem"] for v in lev["variantes_probadas"]] == ["nome digitado"], lev["variantes_probadas"])
confere("CPF pessoa: corte 0,95 (nao o 0,70 de entidade)", lev["filtro_identidade"]["corte"] == descoberta.CORTE_PESSOA)
confere("CPF pessoa: homonimo parcial (3 de 4 nomes) cortado, so a pessoa fica",
        [p["cnj"] for p in lev["processos"]] == [CNJ_A] and lev["filtro_identidade"]["n_cortados"] == 2,
        ([p["cnj"] for p in lev["processos"]], lev["filtro_identidade"]["n_cortados"]))
with FakeDJEN(dj, PF):
    lev_e = descoberta.buscar("cpf", "529.982.247-25", nome=NOME_PF, corte=0.70)
confere("corte explicito continua valendo (0,70 deixa o homonimo passar)", len(lev_e["processos"]) >= 2, len(lev_e["processos"]))

# ---------------------------------------------------------------- erros de entrada
print("Entradas")
for args, trecho in [(("oab", "", "CE"), "OAB"), (("oab", "123", ""), "UF"), (("xx", "1"), "tipo")]:
    try:
        descoberta.buscar(args[0], args[1], uf=args[2] if len(args) > 2 else "CE")
        confere("entrada ruim %s recusada" % (args,), False)
    except descoberta.DescobertaErro as e:
        confere("entrada ruim %s recusada" % (args,), trecho.lower() in str(e).lower(), e)
for cnjs_, trecho in [([], "Nenhum"), (["99999999999999999999"], "fora do levantamento")]:
    try:
        descoberta.montar_sessao(lev, cnjs_, vocab, destino="rrodrigues")
        confere("selecao %s recusada" % cnjs_, False)
    except descoberta.DescobertaErro as e:
        confere("selecao %s recusada" % cnjs_, trecho in str(e), e)

# destino ja tem
with FakeDJEN(dj, COMUNICACOES):
    lev = descoberta.buscar("oab", "21594", uf="CE", destino_cnjs={CNJ_A})
confere("marca o que o destino ja tem", [p["no_destino"] for p in lev["processos"] if p["cnj"] == CNJ_A] == [True]
        and lev["no_destino_count"] == 1)

# ---------------------------------------------------------------- cnpj_publico
print("cnpj_publico")
import importlib  # noqa: E402
importlib.reload(cnpj_publico)
cnpj_publico.CACHE_ARQ = Path(tempfile.mkdtemp()) / "cnpj.json"


class R:
    def __init__(self, code, body=None):
        self.status_code, self._b, self.headers = code, body or {}, {}

    def json(self):
        return self._b


chamadas = []
cnpj_publico.requests.get = lambda url, **k: (chamadas.append(url), R(429) if "brasilapi" in url else R(
    200, {"razao_social": "EMPRESA X", "estabelecimento": {"nome_fantasia": "X", "situacao_cadastral": "Ativa",
                                                          "cidade": {"nome": "FORTALEZA"}, "estado": {"sigla": "CE"}}}))[1]
d = cnpj_publico.consultar("23.443.849/0001-35")
confere("cascata: BrasilAPI 429 -> publica.cnpj.ws responde", d.get("fonte") == "publica_cnpj" and d["razao_social"] == "EMPRESA X", d)
confere("cascata: base com 429 entra em espera", cnpj_publico._em_espera("brasilapi"))
n = len(chamadas)
d2 = cnpj_publico.consultar("23443849000135")
confere("cache: 2a consulta nao vai a rede", len(chamadas) == n and d2["fonte"] == "cache", (len(chamadas), n))
cnpj_publico.resetar_esperas()
chamadas.clear()
cnpj_publico.requests.get = lambda url, **k: (chamadas.append(url), R(404))[1]
cnpj_publico.CACHE_ARQ = Path(tempfile.mkdtemp()) / "cnpj.json"
d3 = cnpj_publico.consultar("23443849000135")
confere("404 = CNPJ nao existe (sem tentar as outras)", "nao encontrado" in d3["erro"] and len(chamadas) == 1, (d3, len(chamadas)))
cnpj_publico.requests.get = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sem rede"))
d4 = cnpj_publico.consultar("23443849000135", ignorar_cache=True)
confere("rede fora: devolve erro, nunca excecao (P3)", "erro" in d4 and d4.get("tentativas"), d4)
chamadas.clear()
d5 = cnpj_publico.consultar("23443849000136")
confere("DV errado: recusa sem consultar", "invalido" in d5["erro"] and not chamadas)

# ---------------------------------------------------------------- capa (DataJud) so nos escolhidos
print("Capa")
descoberta.buscar_capas = BUSCAR_CAPAS_REAL
pedidos_dj = []


def dj_falso(alias, corpo, limite=None):
    pedidos_dj.append((alias, corpo["query"]["terms"]["numeroProcesso"]))
    if alias == "trt7":
        return {"hits": {"hits": [{"_source": {
            "numeroProcesso": CNJ_A, "dataAjuizamento": "20250310101500", "grau": "G1",
            "classe": {"nome": "Reclamacao Trabalhista"}, "orgaoJulgador": {"nome": "1a VT"},
            "assuntos": [{"nome": "Horas extras"}], "sistema": {"nome": "PJe"}}}]}}, None
    return None, "HTTP 429"


descoberta._datajud_post = dj_falso
with FakeDJEN(dj, COMUNICACOES):
    lev = descoberta.buscar("oab", "21594", uf="CE")
confere("buscar nao consulta o DataJud (so os escolhidos)", pedidos_dj == [], pedidos_dj)
tele = descoberta.completar_capa(lev, [CNJ_A, CNJ_C])
consultados = sorted(c for _, l in pedidos_dj for c in l)
confere("completar_capa consulta so os escolhidos", consultados == sorted([CNJ_A, CNJ_C]), consultados)
confere("capa preenchida no escolhido", next(p for p in lev["processos"] if p["cnj"] == CNJ_A)["capa"]["dt_ajuizamento"] == "2025-03-10")
confere("nao escolhido fica sem capa", "capa" not in next(p for p in lev["processos"] if p["cnj"] == CNJ_B))
confere("falha do DataJud vira telemetria, nao excecao (P3)", tele["TRF5"]["erros"] == ["HTTP 429"] and tele["TRF5"]["achados"] == 0, tele)
sess = descoberta.montar_sessao(lev, [CNJ_A], vocab, destino="rrodrigues", cliente_manual="CLI")
ra = sess["processos"][0]
confere("sessao usa a capa: Data_Abertura = ajuizamento", ra["Data_Abertura"] == "10/03/2025", ra["Data_Abertura"])
confere("sessao usa a capa: Tipo_Acao = classe", ra["Tipo_Acao"] == "Reclamacao Trabalhista", ra["Tipo_Acao"])
confere("sessao usa a capa: assunto na observacao", "Horas extras" in ra["Observacoes_Processo"])
pedidos_dj.clear()
tele0 = descoberta.completar_capa(lev, [CNJ_A], orcamento_s=-1)
confere("orcamento de tempo esgotado: para e declara", pedidos_dj == [] and "orcamento" in str(tele0), tele0)
descoberta.buscar_capas = sem_capa

# ---------------------------------------------------------------- rotas + sessao no cano existente
print("Rotas")
import json  # noqa: E402
import shutil  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import app as app_mod  # noqa: E402

tmp = Path(tempfile.mkdtemp())
(tmp / "d").mkdir()
(tmp / "s").mkdir()
app_mod.DESC_DIR, app_mod.SESS_DIR = tmp / "d", tmp / "s"
app_mod.config.tenant_ok = lambda k: (True, "")
cnpj_publico.consultar = lambda c, **k: RECEITA
cli = TestClient(app_mod.app)

with FakeDJEN(dj, COMUNICACOES, razao_zero=descoberta._ident().normalizar(ENTIDADE_RAZAO)):
    r = cli.post("/api/descoberta/buscar", json={"tipo": "cnpj", "valor": "23.443.849/0001-35", "x": 0})
confere("rota buscar: 200 e busca_id", r.status_code == 200 and len(r.json().get("busca_id", "")) == 12, r.text[:200])
busca = r.json()
confere("rota buscar: busca guardada no servidor", (tmp / "d" / (busca["busca_id"] + ".json")).exists())

r = cli.get("/api/descoberta/busca/" + busca["busca_id"])
confere("rota busca (GET): devolve a mesma busca guardada, para a tela reabrir ao voltar do PJe",
        r.status_code == 200 and r.json()["busca_id"] == busca["busca_id"]
        and [p["cnj"] for p in r.json()["processos"]] == [p["cnj"] for p in busca["processos"]], r.text[:200])
confere("resposta da busca NAO leva o texto das publicacoes (ficam no servidor)",
        "publicacoes_por_cnj" not in busca and "publicacoes_por_cnj" not in r.json())
guardado = json.loads((tmp / "d" / (busca["busca_id"] + ".json")).read_text(encoding="utf-8"))
confere("arquivo da busca guarda as publicacoes de cada processo",
        set(guardado["publicacoes_por_cnj"]) == {p["cnj"] for p in busca["processos"]}, list(guardado["publicacoes_por_cnj"]))
pa = next(p for p in busca["processos"] if p["cnj"] == CNJ_A)
r = cli.get("/api/descoberta/busca/%s/publicacoes/%s" % (busca["busca_id"], CNJ_A))
confere("'2 publ.' => o ver lista as DUAS (era so a mais recente), mais recente primeiro",
        r.status_code == 200 and pa["n_comunicacoes"] == 2 and r.json()["total"] == 2 and len(r.json()["itens"]) == 2
        and [i["data"] for i in r.json()["itens"]] == ["2026-10-09", "2026-10-01"] and r.json()["completo"] is True, r.text[:300])
confere("o total de cada processo bate com a coluna n_comunicacoes",
        all(cli.get("/api/descoberta/busca/%s/publicacoes/%s" % (busca["busca_id"], p["cnj"])).json()["total"] == p["n_comunicacoes"]
            for p in busca["processos"]))
confere("publicacoes: cnj fora da busca = 404, cnj mal formado = 400",
        cli.get("/api/descoberta/busca/%s/publicacoes/%s" % (busca["busca_id"], CNJ_D)).status_code == 404
        and cli.get("/api/descoberta/busca/%s/publicacoes/123" % busca["busca_id"]).status_code == 400)
antiga = {k: v for k, v in guardado.items() if k != "publicacoes_por_cnj"}            # busca feita antes desta guarda
antiga["busca_id"] = "a" * 12
(tmp / "d" / ("a" * 12 + ".json")).write_text(json.dumps(antiga), encoding="utf-8")
r = cli.get("/api/descoberta/busca/%s/publicacoes/%s" % ("a" * 12, CNJ_A))
confere("busca antiga: devolve so a mais recente e diz que NAO e' completa (total real preservado)",
        r.status_code == 200 and r.json()["completo"] is False and len(r.json()["itens"]) == 1 and r.json()["total"] == 2, r.text[:300])
longas = descoberta._pubs_por_cnj([{"numero_processo": CNJ_A, "data_disponibilizacao": "2026-01-%02d" % (i % 28 + 1),
                                    "texto": "x" * 5000} for i in range(40)])
confere("P6: no maximo %d publicacoes por processo, total real preservado, texto cortado e marcado" % descoberta.MAX_PUBS_POR_PROCESSO,
        len(longas[CNJ_A]["itens"]) == descoberta.MAX_PUBS_POR_PROCESSO and longas[CNJ_A]["total"] == 40
        and len(longas[CNJ_A]["itens"][0]["texto"]) == descoberta.TEXTO_PUB_MAX and longas[CNJ_A]["itens"][0]["texto_truncado"] is True)
confere("comunicacao sem numero de processo e' ignorada (como no consolidar)", descoberta._pubs_por_cnj([{"texto": "x"}]) == {})
confere("rota busca (GET): id invalido = 400, inexistente = 404",
        cli.get("/api/descoberta/busca/zz").status_code == 400 and cli.get("/api/descoberta/busca/" + "0" * 12).status_code == 404)

r = cli.post("/api/descoberta/buscar", json={"tipo": "cpf", "valor": "529.982.247-25"})
confere("rota buscar: CPF sem nome = 400 com texto claro", r.status_code == 400 and "NOME" in r.json()["detail"], r.text[:200])
r = cli.post("/api/descoberta/sessao", json={"busca_id": "zz", "cnjs": [CNJ_A]})
confere("rota sessao: busca_id invalido = 400", r.status_code == 400)
r = cli.post("/api/descoberta/sessao", json={"busca_id": "0" * 12, "cnjs": [CNJ_A]})
confere("rota sessao: busca inexistente = 404", r.status_code == 404)
r = cli.post("/api/descoberta/sessao", json={"busca_id": busca["busca_id"], "cnjs": [CNJ_C], "destino": "rrodrigues"})
confere("rota sessao: CNJ cortado pelo filtro nao entra (fora do levantamento)", r.status_code == 400, r.text[:200])
r = cli.post("/api/descoberta/sessao", json={"busca_id": busca["busca_id"], "cnjs": [CNJ_A, CNJ_B], "destino": "rrodrigues"})
confere("rota sessao: cria a sessao", r.status_code == 200 and r.json()["n_processos"] == 2, r.text[:200])
sid = r.json()["session_id"]

r = cli.get("/api/sessao/" + sid)
confere("sessao criada abre na tela de revisao existente", r.status_code == 200, r.text[:200])
if r.status_code == 200:
    s = r.json()
    confere("sessao: destino e origem 'djen'", s.get("destino") == "rrodrigues" and s.get("origem") == "djen", (s.get("origem"), s.get("destino")))

r = cli.post("/api/sessao/%s/gerar-xlsx" % sid)
confere("gerar-xlsx funciona na sessao da descoberta (cano existente)", r.status_code == 200, r.text[:300])
shutil.rmtree(tmp, ignore_errors=True)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

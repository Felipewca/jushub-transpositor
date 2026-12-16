# -*- coding: utf-8 -*-
"""teste_tela_origem.py - o lado "Origem" da aba "Tela a tela". OFFLINE, dados inventados, nenhum NEXTT.

Rodar:  python teste_tela_origem.py   (de dentro de backend/)
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import config  # noqa: E402
import mapper  # noqa: E402
import sugestoes  # noqa: E402
import tela_origem as T  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


class Vocab:
    MAPA = {("comarca", "FORTAL"): "FORTALEZA"}

    def reconciliar(self, dim, termo):
        from vocabulario import _coerce
        termo = _coerce(termo)
        return self.MAPA.get((dim, termo), termo)


config.TENANTS.setdefault("origem_teste", {"papel": "origem"})
config.TENANTS.setdefault("destino_teste", {"papel": "destino"})
config.overrides_para = lambda o, d: {"Unidade": "MATRIZ FICTICIA", "Equipe_Processo": ""}
REGRAS = {"par": "teste", "regras": {"mapa_situacao": {"mapa": {"EM MESA JUDICIAL": "SITUACAO DA REGRA"}}}}
sugestoes.regras_do_par = lambda o, d: copy.deepcopy(REGRAS)
V = Vocab()

SEGREDO = "senha-que-nao-pode-vazar"
ADV = {"razaoSocial": "DRA EXEMPLO", "oab": "12345", "cidade": {"codIbge": "2304400", "nome": "Fortaleza"}, "senhaGov": SEGREDO,
       "senha": SEGREDO, "login": SEGREDO, "acessoSistema": {"x": SEGREDO}, "cpf": SEGREDO, "email": SEGREDO}


def parte(nome, qual):
    return {"descricaoPessoa": nome, "descricaoProcessoQualificacaoPartes": qual, "idPessoa": 7, "foto": SEGREDO}


DET = {
    "processo": {"id": 56, "numero": "0008888-06.2026.5.07.0008", "cnj": True, "aberto": "2026-03-10T00:00:00",
                 "descricaoSituacao": "EM MESA", "descricaoUnidade": "SEDE DA ORIGEM", "descricaoTipoAcao": "RECLAMACAO TRABALHISTA",
                 "descricaoProcessoComarca": "FORTAL", "descricaoProcessoVara": {"id": 2, "descricao": "2a VARA"},
                 "valorCausa": 4123.45, "honorarioPercentual": 20.0, "observacoesProcesso": "<p>pediu   rescis&atilde;o</p>",
                 "descricaoRitoProcessual": "SUMARISSIMO", "dataDistribuicao": "2026-02-01T00:00:00", "valorProvisionado": 1500.5,
                 "valorLiquidacao": 0.0, "usuarioCadastro": SEGREDO, "campoNovoDoNextt": SEGREDO},
    "clientes": [parte("JOANA EXEMPLO", "ATIVO"), parte("SEGUNDA PESSOA", "ATIVO"), parte("TERCEIRA PESSOA", "ATIVO")],
    "partesContrarias": [parte("EMPRESA FICTICIA LTDA", "PASSIVO")],
    "advogados": [ADV], "colaborador": [dict(ADV, razaoSocial="COLABORADOR EXEMPLO")], "equipe": [{"razaoSocial": "EQUIPE A", "senhaGov": SEGREDO}],
    "etiqueta": [{"descricao": "URGENTE", "usuarioCadastro": SEGREDO}], "areasDireito": [{"id": 1, "text": "TRABALHISTA"}],
    "unidades": [{"text": "SEDE DA ORIGEM"}, {"text": "SUBSEDE"}], "movimentacao": [{"descricao": SEGREDO}, {"descricao": SEGREDO}],
    "apenasParticipantes": True, "usuariosProcessoSigiloso": [SEGREDO], "chaveDesconhecida": SEGREDO,
}
FIXOS = config.overrides_para("", "")
MINERADA = mapper.map_processo(DET, V, id_linha=1, overrides=FIXOS)


def sessao(**mudar):
    row = dict(MINERADA)
    row.update(mudar)
    return {"sid": "t", "origem": "origem_teste", "destino": "destino_teste", "processos": [row],
            "clientes": [], "partes_adversas": [], "consolidado": [{"proc_id": 56, "processo": {"Id": 1}}]}


def campo(t, col):
    return next(c for g in t["grupos"] for c in g["campos"] if c["col"] == col)


def pessoa(t, papel):
    return next(p for p in t["pessoas"] if p["papel"] == papel)


print("o retrato")
r = T.retrato(DET)
txt = json.dumps(r, ensure_ascii=False)
confere("nenhuma senha, login, e-mail, CPF ou campo fora da lista entra", SEGREDO not in txt, txt)
confere("nem os NOMES dos campos de senha", "senha" not in txt.lower() and "acessoSistema" not in txt, txt)
confere("o de-para em cima do retrato da' a mesma linha que em cima da resposta inteira", mapper.map_processo(r, V, id_linha=1, overrides=FIXOS) == MINERADA)
confere("campo que veio como {id, descricao} fica so o texto", r["processo"]["descricaoProcessoVara"] == "2a VARA")
confere("movimentacoes viram contagem", r["_n_movimentacao"] == 2 and "movimentacao" not in r)
confere("resposta vazia nao quebra", T.retrato({}) == {"processo": {}})

RET = {"56": T.entrada(DET, MINERADA)}

print("campos: a cadeia origem -> destino")
s = sessao()
antes = copy.deepcopy(s)
t = T.montar(s, 0, RET, V)
confere("so le: a sessao sai igual", s == antes)
confere("estado ok", t["estado"] == "ok", t)
c = campo(t, "Comarca")
confere("de-para: mostra o termo da origem", c["valor"] == "FORTAL", c)
confere("de-para: diz para o que vai e por que", c["estado"] == "alterado" and c["passos"] == [{"para": "FORTALEZA", "porque": "De-para do vocabulário"}], c)
c = campo(t, "Unidade")
confere("valor fixo do destino", c["passos"] == [{"para": "MATRIZ FICTICIA", "porque": "Valor fixo para este destino"}], c)
c = campo(t, "Situacao")
confere("dois passos: divisao judicial e depois a regra do escritorio", [x["para"] for x in c["passos"]] == ["EM MESA JUDICIAL", "SITUACAO DA REGRA"], c)
confere("o passo do de-para explica o judicial", "judicial" in c["passos"][0]["porque"], c)
confere("o passo da regra diz que e' regra", c["passos"][1]["porque"].startswith("Regra do escritório"), c)
c = campo(t, "Numero_Processo_CNJ")
confere("campo igual nos dois lados nao tem passo", c["estado"] == "igual" and c["passos"] == [], c)
confere("campo vazio nos dois lados", campo(t, "Tribunal")["estado"] == "vazio")
c = campo(t, "Equipe_Processo")
confere("preenchido na origem e vazio no destino: sai", c["valor"] == "EQUIPE A" and c["estado"] == "sai", c)
c = campo(t, "Valor_Causa")
confere("dinheiro formatado", c["exibir"] == "R$ 4.123,45" and c["estado"] == "igual", c)
confere("observacao sem HTML", campo(t, "Observacoes_Processo")["valor"] == "pediu rescisão")
confere("advogado com OAB e UF", campo(t, "Advogados")["valor"] == "DRA EXEMPLO - OAB/CE 12345", campo(t, "Advogados"))

c = campo(T.montar(sessao(Vara="3a VARA"), 0, RET, V), "Vara")
confere("editado na revisao", c["passos"] == [{"para": "3a VARA", "porque": "Mudado na revisão"}], c)
c = campo(T.montar(sessao(Tribunal="TRT 7"), 0, RET, V), "Tribunal")
confere("vazio na origem e preenchido no lote: entra", c["estado"] == "entra", c)
c = campo(T.montar(sessao(Valor_Causa="4123.45"), 0, RET, V), "Valor_Causa")
confere("valor com ponto no lote alerta tambem deste lado", "com ponto" in c["alerta"], c)
sr = sessao(Vara="3a VARA")
sr["regras_aplicadas"] = [{"quando": "x"}]
confere("com regras ja aplicadas, nao atribui a mudanca so a revisao", "regra do escritório já aplicada" in campo(T.montar(sr, 0, RET, V), "Vara")["passos"][0]["porque"])

print("retrato tirado depois")
depois = {"56": T.entrada(DET, None)}
confere("nao guarda linha", "linha" not in depois["56"] and depois["56"]["modo"] == "depois")
td = T.montar(sessao(), 0, depois, V)
confere("refaz o de-para com o vocabulario de hoje", campo(td, "Comarca")["passos"] == [{"para": "FORTALEZA", "porque": "De-para do vocabulário"}], campo(td, "Comarca"))
c = campo(T.montar(sessao(Comarca="CAUCAIA"), 0, depois, V), "Comarca")
confere("diferenca do de-para de hoje nao e' atribuida so a revisao", "mudança no de-para" in c["passos"][-1]["porque"], c)
c = campo(T.montar(sessao(Valor_Causa="1000"), 0, depois, V), "Valor_Causa")
confere("lido depois: cita a mudanca na propria origem, e nao o de-para num valor", "mudança na origem" in c["passos"][-1]["porque"] and "de-para" not in c["passos"][-1]["porque"], c)
sd = sessao(Vara="3a VARA")
sd["regras_aplicadas"] = [{"quando": "x"}]
confere("lido depois, com regras ja aplicadas: a regra e' uma das causas", "regra do escritório já aplicada" in campo(T.montar(sd, 0, depois, V), "Vara")["passos"][-1]["porque"])
confere("diz que foi lido depois e pode reler", "depois de o lote ter sido trazido" in td["lido"] and td["pode_reler"] is True)
confere("o da mineracao nao pode ser relido", t["pode_reler"] is False)


class Quebrado:
    def reconciliar(self, *a):
        raise RuntimeError("vocabulario quebrado")


tq = T.montar(sessao(), 0, depois, Quebrado())
confere("de-para que quebra vira aviso e a tela sai", tq["estado"] == "ok" and any("refazer o de-para" in a["texto"] for a in tq["avisos"]))
confere("sem o passo do meio, a mudanca ainda aparece", campo(tq, "Comarca")["estado"] == "alterado" and campo(tq, "Comarca")["passos"][0]["porque"] == "Mudado pelo Transpositor ou na revisão")

print("pessoas")
s2 = sessao(Cliente_02="SEGUNDA PESSOA")
tp = T.montar(s2, 0, RET, V)
p1 = pessoa(tp, "Cliente 1")
confere("polo vira qualificacao, com o motivo", p1["qualificacao"] == "ATIVO" and p1["passos_qualificacao"][0]["para"] == "RECLAMANTE" and "polo" in p1["passos_qualificacao"][0]["porque"], p1)
p3 = pessoa(tp, "Cliente 3")
confere("terceiro cliente: nao vai no processo", p3["estado"] == "sai" and "ligue à mão" in p3["nota"], p3)
s3 = sessao(Cliente_02="TERCEIRA PESSOA")
confere("terceiro posto na vaga 2 na revisao: diz como vai", pessoa(T.montar(s3, 0, RET, V), "Cliente 3")["nota"] == "Vai no processo como Cliente 2.")
s4 = sessao(Parte_Adversa_01="FICTICIA COMERCIO LTDA")
s4["partes_adversas"] = [{"nome_completo_razao_social": "EMPRESA FICTICIA LTDA", "_destino_nome": "FICTICIA COMERCIO LTDA"}]
pp = pessoa(T.montar(s4, 0, RET, V), "Parte adversa 1")
confere("nome trocado pela analise de duplicidades", pp["passos_nome"] == [{"para": "FICTICIA COMERCIO LTDA", "porque": "Nome como está cadastrado no destino"}], pp)
pv = pessoa(T.montar(sessao(Parte_Adversa_01=""), 0, RET, V), "Parte adversa 1")
confere("vaga esvaziada na revisao: sai", pv["estado"] == "sai" and "vazia no lote" in pv["nota"], pv)
pe = pessoa(T.montar(sessao(Parte_Adversa_02="POSTA NA REVISAO"), 0, RET, V), "Parte adversa 2")
confere("pessoa posta na revisao, que a origem nao tinha: entra", pe["estado"] == "entra" and pe["passos_nome"][-1]["para"] == "POSTA NA REVISAO", pe)



def cad_de(nome, destino=None):
    return {"nome_completo_razao_social": nome, "_ja_existe": True, "_destino_nome": destino or nome}


x = sessao(Cliente_01="SEGUNDA PESSOA", Cliente_02="")
tx = T.montar(x, 0, RET, V)
confere("subiu de vaga: diz como vai", pessoa(tx, "Cliente 2")["estado"] == "alterado" and pessoa(tx, "Cliente 2")["nota"] == "Vai no processo como Cliente 1.", pessoa(tx, "Cliente 2"))
confere("quem saiu: nao vai, sem seta para o nome do outro", pessoa(tx, "Cliente 1")["estado"] == "sai" and pessoa(tx, "Cliente 1")["passos_nome"] == [], pessoa(tx, "Cliente 1"))
x = sessao(Cliente_02="TERCEIRA PESSOA")
tx = T.montar(x, 0, RET, V)
confere("terceiro no lugar do segundo: o segundo nao vai", pessoa(tx, "Cliente 2")["estado"] == "sai" and "TERCEIRA PESSOA" in pessoa(tx, "Cliente 2")["nota"] and pessoa(tx, "Cliente 2")["passos_nome"] == [], pessoa(tx, "Cliente 2"))
x = sessao(Cliente_01="SEGUNDA PESSOA", Cliente_02="JOANA EXEMPLO")
x["clientes"] = [cad_de("JOANA EXEMPLO"), cad_de("SEGUNDA PESSOA")]
tx = T.montar(x, 0, RET, V)
confere("invertidos: cada um vai na vaga do outro", pessoa(tx, "Cliente 1")["nota"] == "Vai no processo como Cliente 2." and pessoa(tx, "Cliente 2")["nota"] == "Vai no processo como Cliente 1.", tx["pessoas"])
confere("invertidos: ninguem 'esta cadastrado no destino' com o nome do outro", "cadastrado no destino" not in json.dumps(tx["pessoas"], ensure_ascii=False), tx["pessoas"])
x = sessao(Cliente_01="DANIEL OUTRO", Cliente_02="")
x["clientes"] = [cad_de("JOANA EXEMPLO"), cad_de("DANIEL OUTRO")]
pd_ = pessoa(T.montar(x, 0, RET, V), "Cliente 1")
confere("trocada por pessoa que o destino tem: o motivo e' a revisao", pd_["passos_nome"] == [{"para": "DANIEL OUTRO", "porque": "Mudado na revisão"}], pd_)

REGRAS["regras"]["cliente_por_extenso"] = {"mapa": {"SINDFIC": "SINDICATO FICTICIO DOS TRABALHADORES"}}
EXT = "SINDICATO FICTICIO DOS TRABALHADORES"
det_s = copy.deepcopy(DET)
det_s["clientes"] = [parte("JOANA EXEMPLO", "ATIVO"), parte("SINDFIC", "ATIVO")]
min_s = mapper.map_processo(det_s, V, id_linha=1, overrides=FIXOS)
ret_s = {"56": T.entrada(det_s, min_s)}


def com_sindicato(c1, c2):
    x = sessao()
    x["processos"][0] = dict(min_s, Cliente_01=c1, Cliente_02=c2)
    return T.montar(x, 0, ret_s, V)


for rotulo, sindicato in (("ao transpor", "SINDFIC"), ("regra ja aplicada", EXT)):
    ts = com_sindicato(sindicato, "JOANA EXEMPLO")
    confere("sindicato por extenso, invertido (%s): vai como Cliente 1" % rotulo, pessoa(ts, "Cliente 2")["nota"] == "Vai no processo como Cliente 1.", ts["pessoas"])
    confere("sindicato por extenso, invertido (%s): ninguem aparece como posto na revisao" % rotulo, not [p for p in ts["pessoas"] if p["estado"] == "entra"], ts["pessoas"])
    confere("sindicato por extenso, invertido (%s): o motivo e' a regra" % rotulo, "Regra do escritório" in pessoa(ts, "Cliente 2")["passos_nome"][0]["porque"], ts["pessoas"])
ts = com_sindicato("SINDFIC", "")
confere("joana tirada: ela nao vira o sindicato", pessoa(ts, "Cliente 1")["estado"] == "sai" and pessoa(ts, "Cliente 1")["passos_nome"] == [], ts["pessoas"])
confere("joana tirada: o sindicato vai", pessoa(ts, "Cliente 2")["nota"] == "Vai no processo como Cliente 1.", ts["pessoas"])
del REGRAS["regras"]["cliente_por_extenso"]

print("o que fica na origem")
f = {x["rotulo"]: x["valor"] for x in t["fica"]}
confere("rito", f.get("Rito processual") == "SUMARISSIMO", f)
confere("area do direito", f.get("Área do direito") == "TRABALHISTA")
confere("data de distribuicao", f.get("Data de distribuição") == "01/02/2026")
confere("valor provisionado em reais", f.get("Valor provisionado") == "R$ 1.500,50")
confere("valor zero nao aparece", "Valor de liquidação" not in f)
confere("unidade extra, sem repetir a principal", f.get("Outras unidades") == "SUBSEDE")
confere("historico de etapas contado", f.get("Histórico de etapas") == "2 movimentações")
confere("acesso restrito vira aviso", any("participantes" in a["texto"] for a in t["avisos"]), t["avisos"])

print("situacoes")
te = T.montar(sessao(_ja_existe=True, _destino_id=10892, _match_por="cnj"), 0, RET, V)
confere("ja existe no destino: sem comparacao", te["situacao"]["chave"] == "existe" and all(c["estado"] == "" and c["passos"] == [] for g in te["grupos"] for c in g["campos"]))
confere("ja existe: a origem continua visivel", campo(te, "Comarca")["valor"] == "FORTAL")
sg = sessao()
sg["import"] = {"processos": {"_committed": True}}
tg = T.montar(sg, 0, RET, V)
confere("ja gravado: regra nao e' simulada em cima", [x["para"] for x in campo(tg, "Situacao")["passos"]] == ["EM MESA JUDICIAL"], campo(tg, "Situacao"))
sg2 = sessao(Tribunal="TRT 7", Equipe_Processo="")
sg2["import"] = {"processos": {"_committed": True}}
tg2 = T.montar(sg2, 0, RET, V)
confere("ja gravado: campo editado depois nao 'entra no destino'", campo(tg2, "Tribunal")["estado"] == "no_lote", campo(tg2, "Tribunal"))
confere("ja gravado: nenhum campo nem pessoa diz entra/sai", not [e for e in [c["estado"] for g in tg2["grupos"] for c in g["campos"]] + [p["estado"] for p in tg2["pessoas"]] if e in ("entra", "sai", "alterado")])
confere("ja gravado: o cabecalho diz com o que compara", "lote como está hoje" in tg2["situacao"]["detalhe"], tg2["situacao"])
to = T.montar(sessao(Numero_Processo_CNJ="0009999-99.2026.5.07.0009"), 0, RET, V)
confere("CNJ diferente do da origem avisa em vermelho", any(a["gravidade"] == "erro" and "mesmo processo" in a["texto"] for a in to["avisos"]))

print("sem origem, sem retrato")
confere("sem retrato", T.montar(sessao(), 0, {}, V)["estado"] == "sem_retrato")
h = sessao()
h.update(origem="pasta_servidor", fonte="hte_lote")
confere("lote HTE: sem NEXTT de origem", "pasta do servidor" in T.montar(h, 0, {}, V)["motivo"])
d = sessao()
d.update(origem="djen", fonte="descoberta")
confere("DJEN: sem NEXTT de origem", "DJEN" in T.montar(d, 0, {}, V)["motivo"])
n = sessao()
n["consolidado"] = []
confere("linha sem processo de origem", "não está ligada" in T.montar(n, 0, RET, V)["motivo"])
confere("sessao sem processos", T.montar({"processos": []}, 3, {}, V)["estado"] == "sem_origem")

print("guardar e ler")
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    confere("arquivo que nao existe: vazio", T.carregar(base, "abc") == {})
    chamadas = []

    def buscar(origem, pid):
        chamadas.append((origem, pid))
        return copy.deepcopy(DET)

    a = T.ler(sessao(), 0, base, "abc", buscar, V)
    confere("primeira vez: le da origem", a["estado"] == "ok" and chamadas == [("origem_teste", "56")], a)
    T.ler(sessao(), 0, base, "abc", buscar, V)
    confere("segunda vez: usa o que guardou", len(chamadas) == 1)
    T.ler(sessao(), 0, base, "abc", buscar, V, de_novo=True)
    confere("pedir de novo: le outra vez", len(chamadas) == 2)
    gravado = (base / "_origem" / "abc.json").read_text(encoding="utf-8")
    confere("o arquivo em disco nao tem senha", SEGREDO not in gravado)
    T.guardar(base, "min", {"56": T.entrada(DET, MINERADA)})
    T.guardar(base, "min", {"56": T.entrada(DET, None)})
    confere("o retrato da mineracao nao e' substituido", T.carregar(base, "min")["56"]["modo"] == "mineracao")
    T.ler(sessao(), 0, base, "min", buscar, V, de_novo=True)
    confere("nem com 'ler de novo'", len(chamadas) == 2)
    T.ler(h, 0, base, "hte", buscar, V)
    confere("sessao sem NEXTT de origem nao chama o NEXTT", len(chamadas) == 2)

    antes_txt = (base / "_origem" / "min.json").read_text(encoding="utf-8")
    original = Path.read_text

    def preso(self, *a, **k):
        if self.name == "min.json":
            raise PermissionError("arquivo em uso por outro processo")
        return original(self, *a, **k)

    Path.read_text = preso
    try:
        subiu = False
        try:
            T.guardar(base, "min", {"999": T.entrada(DET, None)})
        except PermissionError:
            subiu = True
        e = T.ler(sessao(), 0, base, "min", buscar, V)
        g = T.abrir_tela(sessao(), 0, base, "min", V)
    finally:
        Path.read_text = original
    confere("arquivo preso: guardar desiste em vez de gravar por cima", subiu and (base / "_origem" / "min.json").read_text(encoding="utf-8") == antes_txt)
    confere("arquivo preso: a tela diz que nao abriu, e nao vai ao NEXTT", e["estado"] == "erro" and "não abriu" in e["motivo"] and len(chamadas) == 2, e)
    confere("arquivo preso: o GET tambem", g["estado"] == "erro" and "não abriu" in g["motivo"], g)
    (base / "_origem" / "ruim.json").write_text("{ cortado", encoding="utf-8")
    try:
        T.guardar(base, "ruim", {"1": T.entrada(DET, None)})
        subiu = False
    except ValueError:
        subiu = True
    confere("arquivo corrompido nao e' sobrescrito", subiu and (base / "_origem" / "ruim.json").read_text(encoding="utf-8") == "{ cortado")

    def fora(origem, pid):
        raise TimeoutError("tempo esgotado")

    e = T.ler(sessao(), 0, base, "f1", fora, V)
    confere("origem fora do ar: erro legivel", e["estado"] == "erro" and "tempo esgotado" in e["motivo"], e)
    confere("e nao guarda nada", T.carregar(base, "f1") == {})
    e = T.ler(sessao(), 0, base, "f2", lambda o, p: {"processo": None}, V)
    confere("processo apagado na origem", e["estado"] == "erro" and "não está mais" in e["motivo"], e)
    outro = copy.deepcopy(DET)
    outro["processo"]["id"] = 999
    e = T.ler(sessao(), 0, base, "f3", lambda o, p: outro, V)
    confere("origem respondeu outro processo: nao mostra", e["estado"] == "erro" and "999" in e["motivo"] and T.carregar(base, "f3") == {}, e)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

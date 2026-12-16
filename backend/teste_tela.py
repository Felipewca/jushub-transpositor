# -*- coding: utf-8 -*-
"""teste_tela.py - a aba "Tela a tela": como cada processo vai ficar no destino. OFFLINE, dados inventados.

Rodar:  python teste_tela.py   (de dentro de backend/)
"""
from __future__ import annotations

import copy
import sys

sys.stdout.reconfigure(encoding="utf-8")

import mapper  # noqa: E402
import sugestoes  # noqa: E402
import tela  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


def linha(i, **kw):
    r = {k: "" for k in mapper.COLS_PROCESSOS}
    r.update(Id=i, Numero_Processo_CNJ="0008888-06.2026.5.07.0008", Cliente_01="MARIA EXEMPLO", Parte_Adversa_01="EMPRESA FICTICIA LTDA",
             Situacao="SITUACAO VELHA", Observacoes_Processo="pediu rescisao", Valor_Causa="4123,45", Honorario_Percentual="20")
    r.update(kw)
    return r


def pessoa(nome, **kw):
    return dict({"nome_completo_razao_social": nome, "cpf_cnpj": "", "cidade": "Fortaleza"}, **kw)


REGRAS = {"par": "teste", "regras": {
    "mapa_situacao": {"mapa": {"SITUACAO VELHA": "SITUACAO NOVA"}},
    "referencia_origem": {},
    "observacao_maiuscula": {},
    "sugerir_etapa": {"padrao": "AG. DESPACHO INICIAL"},
    "perguntar_honorario_percentual_vazio": {},
}}
sugestoes.regras_do_par = lambda o, d: copy.deepcopy(REGRAS)


def sessao():
    l0 = linha(1)
    l1 = linha(2, _ja_existe=True, _destino_id=10892, _match_por="cnj")
    l2 = linha(3, Valor_Causa="4123.45", Honorario_Percentual="", Numero_Processo_CNJ="")
    return {"sid": "t", "origem": "seeaconce", "destino": "rrodrigues", "processos": [l0, l1, l2],
            "clientes": [pessoa("MARIA EXEMPLO")], "partes_adversas": [pessoa("EMPRESA FICTICIA LTDA", _ja_existe=True, _destino_id=77, _match_por="nome")],
            "consolidado": [{"proc_id": 56, "processo": {"Id": 1}, "clientes": [pessoa("MARIA EXEMPLO"), pessoa("SEGUNDO"), pessoa("TERCEIRA PESSOA")],
                             "anexos": [{"nomeArquivo": "trct.pdf", "tamanhoArquivo": 1200}],
                             "fichas": [{"grupo": "Contrato", "rotulo": "Função", "valor": "Zelador"}]}],
            "anexos": {}, "fichas": {}}


def campo(p, col):
    return next(c for g in p["grupos"] for c in g["campos"] if c["col"] == col)


print("lista e navegacao")
s = sessao()
antes = copy.deepcopy(s)
d = tela.montar(s, 0)
confere("so le: a sessao sai igual", s == antes)
confere("lista traz a situacao de cada processo", [x["chave"] for x in d["lista"]] == ["criar", "existe", "criar"], d["lista"])
confere("indice acima do fim cai no ultimo", tela.montar(s, 99)["i"] == 2)
confere("indice negativo cai no primeiro", tela.montar(s, -5)["i"] == 0)
confere("sessao sem processos nao quebra", tela.montar({"processos": []}, 3)["processo"] is None)

print("regras do escritorio, simuladas")
p = d["processo"]
c = campo(p, "Situacao")
confere("mostra o valor depois da regra", c["valor"] == "SITUACAO NOVA", c)
confere("guarda o valor de antes e o nome da regra", c.get("antes") == "SITUACAO VELHA" and c.get("regras"), c)
c = campo(p, "Observacoes_Processo")
confere("duas regras no mesmo campo: valor final", c["valor"] == "REF AO ID 56 DO SEEACONCE. PEDIU RESCISAO", c)
confere("duas regras no mesmo campo: antes e' o original", c.get("antes") == "pediu rescisao" and len(c.get("regras") or []) == 2, c)
confere("campo que nenhuma regra toca nao tem 'antes'", "antes" not in campo(p, "Valor_Causa"))
c = campo(p, "Etapa")
confere("sugestao NAO entra no valor", c["valor"] == "", c)
confere("sugestao aparece a parte", (c.get("sugestao") or {}).get("valor") == "AG. DESPACHO INICIAL", c)
confere("pergunta vira aviso", any(a["gravidade"] == "pergunta" for a in tela.montar(s, 2)["processo"]["avisos"]))

print("situacao do processo")
e = tela.montar(s, 1)["processo"]
confere("ja existe: diz o id do destino", e["situacao"]["chave"] == "existe" and "10892" in e["situacao"]["detalhe"], e["situacao"])
confere("ja existe: regras nao rodam nele", campo(e, "Situacao")["valor"] == "SITUACAO VELHA" and "antes" not in campo(e, "Situacao"))
confere("sem CNJ: avisa que nao da para conferir", "Sem CNJ" in tela.montar(s, 2)["processo"]["situacao"]["detalhe"])
g = sessao()
g["import_lotes"] = {"processos": {"tamanho_lote": 1, "committed": [1]}}
confere("lote gravado conta so as linhas sem _ja_existe", [x["chave"] for x in tela.montar(g, 0)["lista"]] == ["criar", "existe", "gravado"])
confere("com lote gravado, a linha que ainda vai mostra a regra (o Transpor a aplica nela)", campo(tela.montar(g, 0)["processo"], "Situacao")["valor"] == "SITUACAO NOVA")
confere("e a linha ja gravada nao", "antes" not in campo(tela.montar(g, 2)["processo"], "Situacao"))
g2 = sessao()
g2["import"] = {"processos": {"_committed": True}}
confere("import inteiro gravado", [x["chave"] for x in tela.montar(g2, 0)["lista"]] == ["gravado", "existe", "gravado"])

print("numeros como o NEXTT le")
c = campo(p, "Valor_Causa")
confere("virgula: R$ 4.123,45 sem alerta", c["exibir"] == "R$ 4.123,45" and not c["alerta"], c)
c = campo(tela.montar(s, 2)["processo"], "Valor_Causa")
confere("ponto: mostra x100 e alerta", c["exibir"] == "R$ 412.345,00" and "com ponto" in c["alerta"], c)
confere("percentual", campo(p, "Honorario_Percentual")["exibir"] == "20%")
confere("9000.0 -> 90.000", tela._numero("Honorario_Fixo", "9000.0")[0] == "R$ 90.000,00")
confere("milhar com virgula e' lido certo", tela._numero("Valor_Causa", "4.123,45") == ("R$ 4.123,45", ""))
confere("texto que nao e' numero alerta", "não é um número" in tela._numero("Valor_Causa", "abc")[1])

print("pessoas")
ps = {x["papel"]: x for x in p["pessoas"]}
confere("so as vagas preenchidas", sorted(ps) == ["Cliente 1", "Parte adversa 1"], list(ps))
confere("cliente sem conferencia: ainda nao conferida", ps["Cliente 1"]["chave"] == "nao_conferido", ps["Cliente 1"])
confere("cliente a criar traz o cadastro", {"rotulo": "cidade", "valor": "Fortaleza"} in ps["Cliente 1"]["cadastro"])
confere("parte marcada: ja existe com o id", ps["Parte adversa 1"]["chave"] == "existe" and "77" in ps["Parte adversa 1"]["detalhe"])
confere("pessoa que ja existe nao mostra cadastro a criar", ps["Parte adversa 1"]["cadastro"] == [])
k = sessao()
k["dedup"] = {"resumo": {"clientes": {}}}
confere("depois da analise de duplicidades: sera criada", tela.montar(k, 0)["processo"]["pessoas"][0]["chave"] == "criar")
k["processos"][0]["Cliente_01"] = "MARIA EXEMPLO DA SILVA"
k["clientes"][0].update(_ja_existe=True, _destino_id=4321, _match_por="documento", _destino_nome="MARIA EXEMPLO DA SILVA")
confere("nome trocado pelo do destino: acha o cadastro pelo nome do destino", tela.montar(k, 0)["processo"]["pessoas"][0]["chave"] == "existe")
k["processos"][0]["Cliente_01"] = "JOSE OUTRA PESSOA"
outra = tela.montar(k, 0)["processo"]["pessoas"][0]
confere("outro nome na vaga NAO herda o cadastro de quem estava la", outra["chave"] == "sem_cadastro" and outra["cadastro"] == [] and "4321" not in outra["detalhe"], outra)
h = sessao()
h["processos"][0].update(Cliente_01="SINDICATO FICTICIO", Cliente_02="MARIA EXEMPLO")
h["consolidado"][0]["clientes"] = [pessoa("MARIA EXEMPLO")]
hp = tela.montar(h, 0)["processo"]["pessoas"]
confere("lote HTE: o sindicato na vaga 1 nao ganha o cadastro do trabalhador", hp[0]["chave"] == "sem_cadastro" and hp[0]["cadastro"] == [], hp[0])
q = sessao()
q["processos"][0]["Parte_Adversa_01"] = "FICTICIA COMERCIO E SERVICOS LTDA"
q["partes_adversas"][0].update(_match_por="documento", _destino_id=900, _destino_nome="FICTICIA COMERCIO E SERVICOS LTDA")
qp = tela.montar(q, 0)["processo"]["pessoas"][-1]
confere("parte achada pelo CNPJ com outra grafia: ja existe", qp["chave"] == "existe" and "900" in qp["detalhe"], qp)
k["processos"][0]["Parte_Adversa_02"] = "NINGUEM NA LISTA"
confere("nome sem cadastro no lote", tela.montar(k, 0)["processo"]["pessoas"][-1]["chave"] == "sem_cadastro")
v = sessao()
v["processos"][0]["Cliente_02"] = "SEGUNDO"
vp = tela.montar(v, 0)["processo"]
confere("terceiro cliente: criado sem vinculo", vp["sem_vinculo"] == ["TERCEIRA PESSOA"] and vp["conferir_vinculo"] == [], vp)
v["processos"][0]["Cliente_02"] = "TERCEIRA PESSOA"
vp = tela.montar(v, 0)["processo"]
confere("vagas editadas: aponta quem ficou de fora de verdade", vp["sem_vinculo"] == ["SEGUNDO"], vp)
v["processos"][0]["Cliente_02"] = "NOME QUE NINGUEM TEM"
vp = tela.montar(v, 0)["processo"]
confere("nomes que nao fecham: nao aponta ninguem, manda conferir", vp["sem_vinculo"] == [] and len(vp["conferir_vinculo"]) == 3, vp)

print("anexos, fichas e o que nao vai")
confere("anexos do processo", p["anexos"] == [{"nome": "trct.pdf", "tamanho": 1200}], p["anexos"])
confere("fichas do processo", p["fichas"][0]["rotulo"] == "Função")
confere("processo sem cartao: listas vazias", tela.montar(s, 2)["processo"]["anexos"] == [])
x = sessao()
x["processos"][0]["Coluna_Inventada"] = "abc"
fora = [c for gr in tela.montar(x, 0)["processo"]["grupos"] for c in gr["campos"] if c.get("nao_vai")]
confere("coluna fora da planilha e' marcada como nao vai", [c["col"] for c in fora] == ["Coluna_Inventada"], fora)
confere("marcas internas nao aparecem como campo", not any(c["col"].startswith("_") for gr in e["grupos"] for c in gr["campos"]))

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

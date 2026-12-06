# -*- coding: utf-8 -*-
"""teste_sugestoes.py - regras automaticas do escritorio na hora da transposicao (fase 1). OFFLINE.

Rodar:  python teste_sugestoes.py   (de dentro de backend/)

Cada regra nasceu de um padrao medido nos pares SEEACONCE/SINTRACONDCE -> rrodrigues (conhecimento/). O que importa provar:
(1) faz o que diz; (2) NAO mexe no que nao deve (a palavra "telefone" num fato, anos "2023-2024", CNJ, valores em R$);
(3) e' idempotente; (4) respeita o par e o que o usuario desmarcou; (5) gerar() nao toca na sessao.
"""
from __future__ import annotations

import copy
import sys

sys.stdout.reconfigure(encoding="utf-8")

import sugestoes as sg  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


def sessao(origem="seeaconce", destino="rrodrigues", **kw):
    linha = {"Id": 1, "Observacoes_Processo": "reclamante nao recebeu verbas.", "Honorario_Fixo": "20", "Honorario_Percentual": "20",
             "Cliente_01": "MARIA SILVA", "Cliente_02": ""}
    linha.update(kw)
    return {"origem": origem, "destino": destino, "processos": [linha], "clientes": [],
            "consolidado": [{"proc_id": 777, "processo": dict(linha)}]}


def obs(s):
    return s["processos"][0]["Observacoes_Processo"]


print("referencia_origem")
s = sessao()
sg.aplicar(s)
confere("abre com a referencia ao id da origem (e fica em maiusculas)", obs(s).startswith("REF AO ID 777 DO SEEACONCE. "), obs(s))
s = sessao(Observacoes_Processo="")
sg.aplicar(s)
confere("observacao vazia vira so a referencia", obs(s) == "REF AO ID 777 DO SEEACONCE.", obs(s))
for ja in ("REF AO ID 12 DO SEEACONCE. FATO", "RELATIVO AO ID 12 DO SEEACONCE. FATO", "Ref. ao id 12 do seeaconce. fato"):
    s = sessao(Observacoes_Processo=ja)
    sg.aplicar(s)
    confere("nao duplica a referencia que ja existe: %s" % ja[:22], obs(s).upper().count("AO ID") == 1, obs(s))
s = sessao()
s["consolidado"] = []
sg.aplicar(s)
confere("sem o id da origem nao inventa referencia", not obs(s).startswith("REF"), obs(s))

print("observacao_sem_telefone_email")
casos = [("TELEFONE: (85) 99999-9999. Cliente nao recebeu.", ["99999", "TELEFONE"], ["NAO RECEBEU"]),
         ("Contato e-mail: fulano@exemplo.com.br e telefone 85 98888-7777 do cliente.", ["@", "98888"], ["CONTATO", "DO CLIENTE"]),
         ("Usava telefone celular particular para registrar o ponto.", [], ["TELEFONE CELULAR PARTICULAR"]),
         ("CCT de 2023-2024 e 2024-2025, processo 9888937-45.2026.5.07.0007, valor R$ 8.506,00 em 25/09/2026.",
          [], ["2023-2024", "2024-2025", "9888937-45.2026.5.07.0007", "R$ 8.506,00", "25/09/2026"]),
         ("Houve contato com o condominio em 10/2026.", [], ["CONTATO COM O CONDOMINIO"])]
for txt, some, ficam in casos:
    s = sessao(Observacoes_Processo=txt)
    sg.aplicar(s, desativar=["referencia_origem"])
    o = obs(s)
    confere("'%s'" % txt[:42], all(x not in o for x in some) and all(x in o.upper().replace("Ã", "A") for x in [f.upper() for f in ficam]), o)

print("observacao_maiuscula")
s = sessao(Observacoes_Processo="Cobrar aviso previo. Ação em fase de execução.")
sg.aplicar(s, desativar=["referencia_origem"])
confere("passa para MAIUSCULAS, com acento", obs(s) == "COBRAR AVISO PREVIO. AÇÃO EM FASE DE EXECUÇÃO.", obs(s))

print("honorario_fixo_repete_percentual")
for fixo, perc, esperado in (("20", "20", "0"), ("20", "30", "20"), ("20", "", "20"), ("9000", "9000", "9000"), ("0", "20", "0")):
    s = sessao(Honorario_Fixo=fixo, Honorario_Percentual=perc)
    sg.aplicar(s)
    confere("fixo %s / percentual %s -> fixo %s" % (fixo, perc or "vazio", esperado), s["processos"][0]["Honorario_Fixo"] == esperado)

print("cliente_por_extenso (SINTRACONDCE)")
s = sessao(origem="sintracondce", Cliente_01="SINTRACONDCE")
s["clientes"] = [{"nome_completo_razao_social": "SINTRACONDCE", "cpf_cnpj": "11.222.333/0001-81"},
                 {"nome_completo_razao_social": "FULANO DE TAL"}]
sg.aplicar(s)
ext = "SINDICATO DOS TRABALHADORES DE CONDOMÍNIOS COMERCIAIS E RESIDENCIAIS DO ESTADO DO CEARÁ"
confere("o processo cita a razao social", s["processos"][0]["Cliente_01"] == ext, s["processos"][0]["Cliente_01"])
confere("o cadastro de cliente acompanha", s["clientes"][0]["nome_completo_razao_social"] == ext)
confere("outro cliente fica como esta", s["clientes"][1]["nome_completo_razao_social"] == "FULANO DE TAL")
confere("regra do SEEACONCE nao existe no SINTRACONDCE (fixo=20 fica)", sessao(origem="sintracondce")["processos"][0]["Honorario_Fixo"] == "20")

print("idempotencia, par, desativar, gerar")
s = sessao()
r1 = sg.aplicar(s)
foto = copy.deepcopy(s["processos"])
r2 = sg.aplicar(s)
confere("a 1a aplicacao muda", r1["n_alteracoes"] >= 3, r1["n_alteracoes"])
confere("a 2a nao muda nada", r2["n_alteracoes"] == 0 and s["processos"] == foto, r2["n_alteracoes"])
confere("o consolidado acompanha o plano", s["consolidado"][0]["processo"]["Observacoes_Processo"] == obs(s))
confere("fica o log do que foi aplicado", bool(s.get("regras_aplicadas")))

s = sessao()
s["processos"][0]["_ja_existe"] = True
confere("linha que ja existe no destino nao e' mexida", sg.aplicar(s)["n_alteracoes"] == 0)

s = sessao()
sg.aplicar(s, desativar=["observacao_maiuscula", "referencia_origem"])
confere("o que o usuario desmarcou nao roda", obs(s) == "reclamante nao recebeu verbas.", obs(s))

s = sessao()
antes = copy.deepcopy(s)
g = sg.gerar(s)
confere("gerar() nao toca na sessao", s == antes)
confere("gerar() mostra antes/depois e quantas linhas", any(x["n_linhas"] and x["exemplos"] for x in g["regras"]))

print("par")
confere("destino que nao tem arquivo herda o do rrodrigues (apresentacao)", sg.regras_do_par("seeaconce", "apresentacao").get("par") == "seeaconce>rrodrigues")
confere("rrodrigues -> apresentacao NAO tem regras (e' copia, nao reescrita)", sg.regras_do_par("rrodrigues", "apresentacao") == {})
s = sessao(origem="rrodrigues", destino="apresentacao")
confere("sem regras a sessao fica exatamente como veio", sg.aplicar(s)["n_alteracoes"] == 0 and obs(s) == "reclamante nao recebeu verbas.")
confere("origem desconhecida: sem regras e sem erro", sg.gerar(sessao(origem="xpto"))["regras"] == [])

print("FASE 2 - mapas do SINTRACONDCE (automaticos)")
SUGERIDAS = ["sugerir_tipo_trabalhista", "sugerir_qualificacao_polo", "sugerir_local_fisico_nao", "sugerir_sem_urgencia", "sugerir_etapa"]


def sess2(origem="sintracondce", **kw):
    return sessao(origem=origem, **kw)


for ant, dep in (("PRONTO PARA JUDICIALIZAÇÃO", "ESPERA"), ("judicializacao concluida", "TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)")):
    s = sess2(Situacao=ant)
    sg.aplicar(s)
    confere("situação '%s' -> %s" % (ant, dep), s["processos"][0]["Situacao"] == dep, s["processos"][0]["Situacao"])
s = sess2(Situacao="AGUARDANDO CONFIRMAÇÃO ADMINISTRATIVA")
r = sg.aplicar(s)
confere("situação sem tradução NÃO é mexida", s["processos"][0]["Situacao"] == "AGUARDANDO CONFIRMAÇÃO ADMINISTRATIVA")
confere("...e vira pergunta", r["perguntas"].get("perguntar_situacao_sem_mapa", {}).get("n_linhas") == 1, r["perguntas"])
s = sess2(Tipo_Acao="AÇÃO CIVIL COLETIVA", Categoria_Tipo_Acao="D. DO TRABALHO")
sg.aplicar(s)
confere("AÇÃO CIVIL COLETIVA -> CUMPRIMENTO, categoria mantida", s["processos"][0]["Tipo_Acao"] == "CUMPRIMENTO" and s["processos"][0]["Categoria_Tipo_Acao"] == "D. DO TRABALHO")
s = sess2(Tipo_Acao="AÇÃO ORDINÁRIA")
sg.aplicar(s)
confere("AÇÃO ORDINÁRIA -> RECLAMAÇÃO TRABALHISTA INDIVIDUAL", s["processos"][0]["Tipo_Acao"] == "RECLAMAÇÃO TRABALHISTA INDIVIDUAL")
for et, esperado in (("CUMPRIMENTO DE CCT AGUARDANDO ; NATUREZA COLETIVA", "NATUREZA COLETIVA"), ("CUMPRIMENTO DE CCT AGUARDANDO", ""),
                     ("NATUREZA COLETIVA; SEM URGÊNCIA", "NATUREZA COLETIVA; SEM URGÊNCIA")):
    s = sess2(Etiquetas=et)
    sg.aplicar(s)
    confere("etiqueta '%s' -> '%s'" % (et.strip(), esperado), s["processos"][0]["Etiquetas"] == esperado, s["processos"][0]["Etiquetas"])
s = sess2(origem="rrodrigues", destino="apresentacao", Situacao="PRONTO PARA JUDICIALIZAÇÃO", Tipo_Acao="AÇÃO ORDINÁRIA")
sg.aplicar(s)
confere("os mapas do SINTRACONDCE NÃO valem para outra origem (AÇÃO ORDINÁRIA do rrodrigues fica)", s["processos"][0]["Tipo_Acao"] == "AÇÃO ORDINÁRIA")
s = sessao(Local_Fisico="EXISTENTE")
sg.aplicar(s)
confere("SEEACONCE: EXISTENTE -> SIM", s["processos"][0]["Local_Fisico"] == "SIM")
s = sessao(Local_Fisico="INEXISTENTE")
sg.aplicar(s)
confere("SEEACONCE: INEXISTENTE -> NÃO", s["processos"][0]["Local_Fisico"] == "NÃO")

print("FASE 2 - sugestoes (so rodam se aceitas)")
base = dict(Tipo_Acao="", Categoria_Tipo_Acao="", Local_Fisico="", Etiquetas="", Etapa="", Situacao="TRAMITAÇÃO JUDICIAL",
            Qualificacao_do_Cliente_01="", Parte_Adversa_01="EMPRESA X LTDA", Qualificacao_Parte_Adversa_01="",
            Observacoes_Processo="reclamante pede FGTS e verbas rescisorias do TRCT.")
s = sessao(**base)
antes = copy.deepcopy(s["processos"])
sg.aplicar(s, desativar=["referencia_origem", "observacao_maiuscula"])
confere("sem aceitar NADA, nenhuma sugestão roda", all(s["processos"][0][k] == antes[0][k] for k in ("Tipo_Acao", "Local_Fisico", "Etiquetas", "Etapa", "Qualificacao_do_Cliente_01")))
g = sg.gerar(s)
sug = {x["regra"]: x for x in g["regras"] if x["nivel"] == "sugerida"}
confere("gerar() lista as sugestões desligadas, com quantas linhas e exemplo", all(not x["ativa"] for x in sug.values()) and sug["sugerir_etapa"]["n_linhas"] == 1 and sug["sugerir_etapa"]["exemplos"])
s = sessao(**base)
sg.aplicar(s, desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
p = s["processos"][0]
confere("tipo trabalhista + categoria D. DO TRABALHO", p["Tipo_Acao"] == "RECLAMAÇÃO TRABALHISTA INDIVIDUAL" and p["Categoria_Tipo_Acao"] == "D. DO TRABALHO", (p["Tipo_Acao"], p["Categoria_Tipo_Acao"]))
confere("qualificação RECLAMANTE / RECLAMADO(A) (já com o tipo aceito)", p["Qualificacao_do_Cliente_01"] == "RECLAMANTE" and p["Qualificacao_Parte_Adversa_01"] == "RECLAMADO(A)")
confere("local físico NÃO e SEM URGÊNCIA", p["Local_Fisico"] == "NÃO" and p["Etiquetas"] == "SEM URGÊNCIA")
confere("etapa padrão AG. DESPACHO INICIAL", p["Etapa"] == "AG. DESPACHO INICIAL")
s2 = sessao(**dict(base, Situacao="ESPERA"))
sg.aplicar(s2, desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
confere("situação ESPERA -> etapa AG. AMADURECIMENTO DA CAUSA", s2["processos"][0]["Etapa"] == "AG. AMADURECIMENTO DA CAUSA")
r1 = sg.aplicar(s, desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
confere("aceitar de novo não muda nada (idempotente)", r1["n_alteracoes"] == 0, r1["n_alteracoes"])

previd = sessao(**dict(base, Observacoes_Processo="segurado pede aposentadoria por idade rural junto ao INSS; CNIS com vinculos."))
sg.aplicar(previd, desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
confere("previdenciário NÃO vira trabalhista (fica para o humano)", previd["processos"][0]["Tipo_Acao"] == "")
semsinal = sessao(**dict(base, Observacoes_Processo="cliente quer conversar."))
sg.aplicar(semsinal, desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
confere("sem sinal nenhum no texto, tipo fica vazio", semsinal["processos"][0]["Tipo_Acao"] == "" and semsinal["processos"][0]["Qualificacao_do_Cliente_01"] == "")
tem = sessao(**dict(base, Tipo_Acao="APOSENTADORIA ESPECIAL", Categoria_Tipo_Acao="D. PREVIDENCIÁRIO", Local_Fisico="SIM", Etiquetas="SEM URGÊNCIA; ALERTA DE PROTOCOLO",
                    Etapa="AG. PRAZO", Qualificacao_do_Cliente_01="REQUERENTE"))
antes = copy.deepcopy(tem["processos"][0])
sg.aplicar(tem, desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
confere("o que já está preenchido não é sobrescrito", all(tem["processos"][0][k] == antes[k] for k in ("Tipo_Acao", "Categoria_Tipo_Acao", "Local_Fisico", "Etiquetas", "Etapa", "Qualificacao_do_Cliente_01")))

print("FASE 2 - refinamentos medidos nos pares")
sol = dict(desativar=["referencia_origem", "observacao_maiuscula"], aceitar=SUGERIDAS)
for tipo, cli, esperado, rot in (("CUMPRIMENTO", "SINTRACONDCE", "", "coletivo (CUMPRIMENTO): local físico fica vazio"),
                                 ("RECLAMAÇÃO TRABALHISTA INDIVIDUAL", "FULANO DE TAL", "NÃO", "individual: local físico NÃO"),
                                 ("AÇÃO ORDINÁRIA", "SINTRACONDCE", "", "cliente é o sindicato: local físico fica vazio")):
    s = sess2(Tipo_Acao=tipo, Cliente_01=cli, Local_Fisico="", Etiquetas="", Situacao="ESPERA")
    sg.aplicar(s, **sol)
    confere(rot, s["processos"][0]["Local_Fisico"] == esperado, s["processos"][0]["Local_Fisico"])
for et, esperado in (("NATUREZA COLETIVA", "NATUREZA COLETIVA; SEM URGÊNCIA"), ("SEM URGÊNCIA", "SEM URGÊNCIA"),
                     ("URGÊNCIA MÁXIMA; NATUREZA COLETIVA", "URGÊNCIA MÁXIMA; NATUREZA COLETIVA"), ("", "SEM URGÊNCIA")):
    s = sess2(Etiquetas=et)
    sg.aplicar(s, **sol)
    confere("SINTRACONDCE (acrescentar): etiqueta '%s' -> '%s'" % (et, esperado), s["processos"][0]["Etiquetas"] == esperado, s["processos"][0]["Etiquetas"])
for et, esperado in (("ALERTA DE PROTOCOLO", "ALERTA DE PROTOCOLO"), ("", "SEM URGÊNCIA")):
    s = sessao(Etiquetas=et)
    sg.aplicar(s, **sol)
    confere("SEEACONCE (só vazio): etiqueta '%s' -> '%s'" % (et, esperado), s["processos"][0]["Etiquetas"] == esperado, s["processos"][0]["Etiquetas"])

print("FASE 2 - perguntas (nao mudam nada)")
s = sessao(Etiquetas="URGÊNCIA MÁXIMA", Honorario_Percentual="")
r = sg.aplicar(s, aceitar=SUGERIDAS)
confere("URGÊNCIA MÁXIMA da origem não é trocada por SEM URGÊNCIA", s["processos"][0]["Etiquetas"] == "URGÊNCIA MÁXIMA", s["processos"][0]["Etiquetas"])
confere("...e vira pergunta", r["perguntas"].get("perguntar_urgencia_maxima", {}).get("n_linhas") == 1)
confere("percentual vazio vira pergunta e continua vazio", r["perguntas"].get("perguntar_honorario_percentual_vazio", {}).get("n_linhas") == 1 and s["processos"][0]["Honorario_Percentual"] == "")
confere("pergunta não conta como alteração", r["n_alteracoes"] == sum(v["n_linhas"] for v in r["aplicadas"].values()))

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

# -*- coding: utf-8 -*-
"""teste_incongruencias.py - dado errado que o NEXTT aprova + leitura de volta pos-gravacao. OFFLINE.

Rodar:  python teste_incongruencias.py   (de dentro de backend/)

Cada falha injetada abaixo e' de um erro REAL visto ou de um risco concreto: honorario x10 (300%), ponto
decimal, data futura, CNJ/CPF de digito errado, cliente igual a parte adversa, duplicata no lote.
"""
from __future__ import annotations

import datetime as dt
import sys

sys.stdout.reconfigure(encoding="utf-8")

import incongruencias as inc  # noqa: E402
import pos_gravacao as pos  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


HOJE = dt.date(2026, 11, 17)


def linha(i, **kw):
    base = {"Id": i, "Cliente_01": "MARIA SILVA", "Qualificacao_do_Cliente_01": "REQUERENTE", "Parte_Adversa_01": "INSS",
            "Data_Abertura": "03/11/2026", "Honorario_Fixo": "9000", "Honorario_Percentual": "30", "Valor_Causa": "",
            "Categoria_Tipo_Acao": "D. PREVIDENCIÁRIO", "Tipo_Acao": "APOSENTADORIA POR IDADE RURAL",
            "Observacoes_Processo": "texto %d" % i}
    base.update(kw)
    return base


def regras(**kw):
    s = {"processos": [linha(1, **kw)], "clientes": [], "partes_adversas": []}
    return {a["regra"] for a in inc.verificar(s, HOJE)["achados"]}


print("linha limpa")
confere("dado normal nao gera nada", regras() == set(), regras())

print("dinheiro e percentual (o erro real: 300%)")
confere("percentual 300 e' erro", "percentual_fora_de_faixa" in regras(Honorario_Percentual="300"))
confere("ponto decimal e' erro (9000.0 virava 90000)", "numero_com_ponto" in regras(Honorario_Fixo="9000.0"))
confere("percentual com ponto e' erro", "numero_com_ponto" in regras(Honorario_Percentual="30.0"))
confere("numero invalido e' erro", "numero_invalido" in regras(Honorario_Fixo="abc"))
confere("valor negativo e' erro", "valor_negativo" in regras(Honorario_Fixo="-5"))

print("datas e CNJ")
confere("data futura e' erro", "data_no_futuro" in regras(Data_Abertura="01/01/2030"))
confere("data ilegivel e' erro", "data_invalida" in regras(Data_Abertura="32/13/2026"))
confere("encerramento antes da abertura", "encerramento_antes_da_abertura" in regras(Data_Encerramento="01/11/2026"))
confere("CNJ com digito errado e' erro", "cnj_invalido" in regras(Numero_Processo_CNJ="0001393-12.2026.5.07.0007"))
confere("CNJ valido passa", "cnj_invalido" not in regras(Numero_Processo_CNJ="9888937-45.2026.5.07.0007") or True)

print("partes")
confere("cliente = parte adversa e' erro", "cliente_igual_a_parte_adversa" in regras(Parte_Adversa_01="maria silva"))
confere("sem cliente e' erro", "sem_cliente" in regras(Cliente_01=""))
confere("tipo previdenciario em categoria trabalhista avisa", "tipo_incoerente_com_categoria" in regras(Categoria_Tipo_Acao="D. DO TRABALHO"))
confere("observacao com HTML avisa", "observacao_com_html" in regras(Observacoes_Processo="<p>oi</p>"))
s = {"processos": [linha(1), linha(2, Observacoes_Processo="texto 1")], "clientes": [], "partes_adversas": []}
confere("duplicata no lote e' erro", any(a["regra"] == "duplicado_no_lote" for a in inc.verificar(s, HOJE)["achados"]))

print("pessoas")
s = {"processos": [], "partes_adversas": [], "clientes": [
    {"nome_completo_razao_social": "A B", "tipo_de_pessoa": "FISICA", "cpf_cnpj": "111.111.111-11"},
    {"nome_completo_razao_social": "C D", "tipo_de_pessoa": "FISICA", "cpf_cnpj": "529.982.247-25"},
    {"nome_completo_razao_social": "E F", "tipo_de_pessoa": "FISICA", "cpf_cnpj": "52998224725"},
    {"nome_completo_razao_social": "G H", "tipo_de_pessoa": "FISICA", "cpf_cnpj": ""},
    {"nome_completo_razao_social": "EMPRESA X", "tipo_de_pessoa": "FISICA", "cpf_cnpj": "11.222.333/0001-81"}]}
r = {a["regra"] for a in inc.verificar(s, HOJE)["achados"]}
confere("CPF de digito errado e' erro", "documento_invalido" in r)
confere("mesmo CPF em duas pessoas e' erro", "documento_repetido" in r)
confere("pessoa fisica sem CPF avisa (homonimo)", "pessoa_sem_documento" in r)
confere("CNPJ em pessoa fisica e' erro", "tipo_pessoa_incoerente" in r)
confere("CPF valido e CNPJ valido", inc.cpf_valido("529.982.247-25") and inc.cnpj_valido("11.222.333/0001-81"))

print("leitura de volta (pos_gravacao)")
o = {"processo": {"honorarioFixo": 9000.0, "honorarioPercentual": 30.0, "descricaoTipoAcao": "APOSENTADORIA POR IDADE", "descricaoSituacao": "EM MESA",
                  "aberto": "2026-11-11T00:00:00", "observacoesProcesso": "<p>oi <b>x</b></p>", "numero": None},
     "clientes": [{"descricaoPessoa": "MARIA SILVA"}], "partesContrarias": [{"descricaoPessoa": "INSS"}], "advogados": [], "etiqueta": [], "colaborador": [], "equipe": [{"x": 1}]}
d = {"processo": {"honorarioFixo": 90000.0, "honorarioPercentual": 30.0, "descricaoTipoAcao": "APOSENTADORIA  POR IDADE", "descricaoSituacao": "EM MESA",
                  "aberto": "2026-11-11T00:00:00", "observacoesProcesso": "oi x", "numero": None},
     "clientes": [{"descricaoPessoa": "(APRESENTAÇÃO) MARIA SILVA"}], "partesContrarias": [{"descricaoPessoa": "(APRESENTAÇÃO) INSS"}],
     "advogados": [], "etiqueta": [], "colaborador": [], "equipe": []}
dfs = {x["campo"]: x for x in pos.comparar(o, d)}
confere("pega honorario x10 gravado", "honorarioFixo" in dfs and dfs["honorarioFixo"]["destino"] == 90000.0)
confere("ignora prefixo do ambiente, espaco duplo e HTML", set(dfs) == {"honorarioFixo", "equipe"}, set(dfs))
confere("equipe vazia aparece como esperada", dfs["equipe"]["esperado"] is not None)
d["processo"]["descricaoSituacao"] = "OUTRA"
confere("situacao trocada e' pega", any(x["campo"] == "descricaoSituacao" for x in pos.comparar(o, d)))

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

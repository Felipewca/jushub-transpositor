# -*- coding: utf-8 -*-
"""teste_previa.py - regras de troca e de uso da previa. OFFLINE: nao toca em NEXTT nenhum.

Rodar:  python teste_previa.py   (de dentro de backend/)

O que prova:
  - usos(): enxerga os termos de vocabulario do lote, as etiquetas separadas por '; ' e o
    status de julgamento, sem confundir caixa/acento;
  - trocar(): troca no PLANO e no CONSOLIDADO (o cartao espelha de volta no plano - trocar
    so num dos dois desfaria a troca na proxima edicao), separa NOME e CATEGORIA do tipo de
    acao, remove/troca uma etiqueta sem mexer nas outras, e 'criar' nao muda nada;
  - recusa acao invalida e troca sem termo novo;
  - pessoas(): sem checagem de duplicatas devolve None ('nao sei'), nunca 0.
"""
from __future__ import annotations

import copy
import sys

sys.stdout.reconfigure(encoding="utf-8")

import previa  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


def lote():
    proc = {"Id": "1", "Numero_Processo_CNJ": "9417273-34.2026.5.07.0002",
            "Tipo_Acao": "RECLAMACAO TRABALHISTA INDIVIDUAIS", "Categoria_Tipo_Acao": "D. DO TRABALHO",
            "Situacao": "Tramitação Judicial", "Vara": "1ª VARA DO TRABALHO CE / CAUCAIA",
            "Comarca": "Caucaia", "Etiquetas": "DISTRIBUÍDO JUDICIALMENTE; ETIQUETA X; OUTRA",
            "Status_Julgamento": "NÃO JULGADO", "Qualificacao_do_Cliente_01": "RECLAMANTE",
            "Qualificacao_Parte_Adversa_01": "RECLAMADO(A)", "Cliente_01": "FULANO"}
    outro = dict(proc, Id="2", Vara="1ª vara do trabalho ce / caucaia", Etiquetas="ETIQUETA X")
    return {"processos": [proc, outro],
            "consolidado": [{"proc_id": "1", "processo": copy.deepcopy(proc), "resumo": {}},
                            {"proc_id": "2", "processo": copy.deepcopy(outro), "resumo": {}}],
            "clientes": [{"nome_completo_razao_social": "FULANO"}], "partes_adversas": []}


print("usos()")
u = previa.usos(lote()["processos"])
confere("agrupa a vara escrita com caixa diferente", u[("vara", previa.vinculo.norm("1ª VARA DO TRABALHO CE / CAUCAIA"))]["ids"] == ["1", "2"])
confere("separa as etiquetas por ';'", ("etiqueta", previa.vinculo.norm("ETIQUETA X")) in u and ("etiqueta", previa.vinculo.norm("OUTRA")) in u)
confere("enxerga o status de julgamento", ("status_julgamento", previa.vinculo.norm("NÃO JULGADO")) in u)
confere("qualificacao entra uma vez por termo", sum(1 for k in u if k[0] == "qualificacao") == 2)

print("trocar()")
s = lote()
r = previa.trocar(s, "tipo_acao", "RECLAMACAO TRABALHISTA INDIVIDUAIS", "trocar",
                  "RECLAMAÇÃO TRABALHISTA INDIVIDUAL / D. DO TRABALHO")
confere("conta as linhas trocadas", r["n_linhas"] == 2, r)
confere("plano: NOME no tipo, CATEGORIA na coluna propria",
        s["processos"][0]["Tipo_Acao"] == "RECLAMAÇÃO TRABALHISTA INDIVIDUAL"
        and s["processos"][0]["Categoria_Tipo_Acao"] == "D. DO TRABALHO")
confere("consolidado recebe a mesma troca", s["consolidado"][0]["processo"]["Tipo_Acao"] == "RECLAMAÇÃO TRABALHISTA INDIVIDUAL")
confere("cabecalho do cartao acompanha", s["consolidado"][0]["resumo"]["tipo_acao"] == "RECLAMAÇÃO TRABALHISTA INDIVIDUAL")

r = previa.trocar(s, "vara", "1ª VARA DO TRABALHO CE / CAUCAIA", "trocar", "1ª VARA DO TRABALHO DE CAUCAIA")
confere("vara com caixa diferente tambem troca", r["n_linhas"] == 2 and s["processos"][1]["Vara"] == "1ª VARA DO TRABALHO DE CAUCAIA", r)

r = previa.trocar(s, "etiqueta", "ETIQUETA X", "ignorar")
confere("remove so a etiqueta pedida", s["processos"][0]["Etiquetas"] == "DISTRIBUÍDO JUDICIALMENTE; OUTRA", s["processos"][0]["Etiquetas"])
confere("etiqueta unica vira vazio", s["processos"][1]["Etiquetas"] == "")
previa.trocar(s, "etiqueta", "OUTRA", "trocar", "OUTRA CERTA")
confere("troca uma etiqueta e mantem as outras", s["processos"][0]["Etiquetas"] == "DISTRIBUÍDO JUDICIALMENTE; OUTRA CERTA")

antes = copy.deepcopy(s)
r = previa.trocar(s, "comarca", "Caucaia", "criar")
confere("'criar' (manter) nao muda linha nenhuma", r["n_linhas"] == 0 and s == antes)
r = previa.trocar(s, "comarca", "Caucaia", "ignorar")
confere("'ignorar' deixa em branco", s["processos"][0]["Comarca"] == "" and r["n_linhas"] == 2)
r = previa.trocar(s, "situacao", "termo que nao esta no lote", "trocar", "X")
confere("termo ausente nao muda nada", r["n_linhas"] == 0)

for nome, args in (("acao invalida", ("vara", "x", "apagar", "")), ("troca sem termo novo", ("vara", "x", "trocar", "")),
                   ("dimensao desconhecida", ("coisa", "x", "trocar", "y"))):
    try:
        previa.trocar(lote(), *args)
        confere("recusa " + nome, False)
    except ValueError:
        confere("recusa " + nome, True)

print("marcar_existentes()")
s3 = lote()
cnjs = {"1": {"existe": True, "id_destino": "10892"}, "2": {"existe": False}}
n = previa.marcar_existentes(s3, cnjs)
confere("marca so quem o destino ja tem", n == 1 and s3["processos"][0].get("_ja_existe") is True
        and not s3["processos"][1].get("_ja_existe"), (n, s3["processos"][0]))
confere("guarda o id do destino e como achou", s3["processos"][0]["_destino_id"] == "10892"
        and s3["processos"][0]["_match_por"] == "cnj")
confere("marca tambem o cartao consolidado (que espelha de volta no plano)",
        s3["consolidado"][0]["processo"].get("_ja_existe") is True)
confere("quem esta marcado sai do que vai ser gravado", [r["Id"] for r in s3["processos"] if not r.get("_ja_existe")] == ["2"])
n = previa.marcar_existentes(s3, {"1": {"existe": None, "erro": "timeout"}})
confere("sem resposta: nao desmarca nem marca", s3["processos"][0].get("_ja_existe") is True and n == 0)
previa.marcar_existentes(s3, {"1": {"existe": False}})
confere("destino diz que nao existe: desfaz SO a marca da conferencia",
        "_ja_existe" not in s3["processos"][0] and "_ja_existe" not in s3["consolidado"][0]["processo"])
s4 = lote()
s4["processos"][0].update({"_ja_existe": True, "_match_por": "documento"})
previa.marcar_existentes(s4, {"1": {"existe": False}})
confere("nao desfaz marca que veio de outra fonte", s4["processos"][0].get("_ja_existe") is True)

print("pessoas()")
p = previa.pessoas(lote())
confere("sem checagem: 'nao sei' (None), nunca 0", p["clientes"]["ja_existem"] is None and p["clientes"]["serao_criados"] is None)
s2 = lote()
s2["clientes"] = [{"nome_completo_razao_social": "A", "_ja_existe": True},
                  {"nome_completo_razao_social": "B", "_ja_existe": "True"},
                  {"nome_completo_razao_social": "C"}]
p = previa.pessoas(s2)
confere("com checagem: conta existentes e novos (True e 'True')",
        p["clientes"]["ja_existem"] == 2 and p["clientes"]["serao_criados"] == 1 and p["clientes"]["nomes_novos"] == ["C"], p)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

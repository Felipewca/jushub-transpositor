# -*- coding: utf-8 -*-
"""teste_fichas_destino.py - gravacao das fichas personalizadas no destino. OFFLINE (nada de rede).

Rodar:  python teste_fichas_destino.py   (de dentro de backend/)

Cobre o que da pra provar sem escrever: o par origem->destino de processo SEM CNJ (so casa quando e' unico),
o corpo do POST como a tela do NEXTT monta, e os campos que o destino nao tem.
"""
from __future__ import annotations

import json
import sys

sys.stdout.reconfigure(encoding="utf-8")

import fichas_destino as fd  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


def det(aberto, obs, tipo, sit, cli):
    return {"processo": {"aberto": aberto, "observacoesProcesso": obs, "descricaoTipoAcao": tipo, "descricaoSituacao": sit},
            "clientes": [{"descricaoPessoa": cli}]}


print("correlacionar()")
origens = {1: det("2026-11-11T00:00:00", "<p><strong>REQ</strong></p><p>&nbsp;</p><p>EM 11/11 COMPARECEU</p>", "APOSENTADORIA POR IDADE", "SOBRESTADO", "MARIA COSTA"),
           2: det("2026-11-12T00:00:00", "OUTRO", "INTERDICAO", "EM MESA", "JOSE LIMA"),
           3: det("2026-11-12T00:00:00", "IGUAL", "X", "Y", "ANA"), 4: det("2026-11-12T00:00:00", "IGUAL", "X", "Y", "ANA")}
cands = {100: det("2026-11-11T00:00:00", "REQ EM 11/11 COMPARECEU", "APOSENTADORIA  POR IDADE", "SOBRESTADO", "(APRESENTAÇÃO) MARIA COSTA"),
         101: det("2026-11-12T00:00:00", "OUTRO", "INTERDICAO", "EM MESA", "JOSE LIMA"),
         102: det("2026-11-12T00:00:00", "IGUAL", "X", "Y", "ANA"), 103: det("2026-11-12T00:00:00", "IGUAL", "X", "Y", "ANA")}
r = fd.correlacionar(origens, cands)
confere("casa com HTML tirado, espaco duplo e prefixo do ambiente", r["par"][1] == 100, r["par"])
confere("casa o que e' unico dos dois lados", r["par"][2] == 101)
confere("NAO casa quando ha dois iguais (ambiguo)", r["par"][3] is None and r["par"][4] is None)
confere("diz o motivo de nao ter casado", "mais de um" in r["motivos"][3])

print("montar_corpo()")
raw = {"idFormularioPersonalizado": 2, "valores": json.dumps([
    {"ordem": 0, "nomeCampo": "Admissão formal", "nomeTag": "t1", "valor": "01/01/2020", "tipoCampo": "DATA"},
    {"ordem": 1, "nomeCampo": "Posto de Serviço onde trabalhou", "nomeTag": "t9", "valor": "HOSPITAL X", "tipoCampo": "RESPOSTA_CURTA"},
    {"ordem": 2, "nomeCampo": "Ministério/Secretaria", "nomeTag": "t7", "valor": "SECRETARIA Y", "tipoCampo": "RESPOSTA_CURTA"},
    {"ordem": 3, "nomeCampo": "Demissão", "nomeTag": "t2", "valor": "", "tipoCampo": "DATA"}])}
cat = [{"ordem": 0, "nomeCampo": "Admissão formal", "nomeTag": "t1", "tipoCampo": "DATA", "obrigatorio": False, "valores": ""},
       {"ordem": 1, "nomeCampo": "Posto de Serviço", "nomeTag": "novo9", "tipoCampo": "RESPOSTA_CURTA", "obrigatorio": False, "valores": ""},
       {"ordem": 2, "nomeCampo": "Demissão", "nomeTag": "t2", "tipoCampo": "DATA", "obrigatorio": False, "valores": ""}]
corpo, perdidos = fd.montar_corpo(raw, {"id": 1}, cat, 10662)
campos = json.loads(corpo["valores"])
confere("corpo no formato da tela", set(corpo) == {"idProcesso", "idFormularioPersonalizado", "valores"} and corpo["idProcesso"] == 10662)
confere("valor vem por tag", campos[0]["valor"] == "01/01/2020")
confere("campo renomeado no destino vem pelo apelido", campos[1]["valor"] == "HOSPITAL X", campos[1])
confere("campo que o destino nao tem e' declarado perdido", perdidos == ["Ministério/Secretaria"], perdidos)
confere("campo vazio na origem nao conta como perdido", "Demissão" not in perdidos)
confere("segue o catalogo do DESTINO (3 campos)", len(campos) == 3)

print("ficha TRABALHISTA (SEEACONCE) = D. TRABALHO (rrodrigues)")


class Falso:
    def __init__(self, forms, campos):
        self._f, self._c = forms, campos

    def formularios_catalogo(self):
        return self._f

    def campos_cached(self, i):
        return self._c.get(i, [])


org = Falso([{"id": 3, "text": "TRABALHISTA"}, {"id": 4, "text": "ANÁLISE GERAL"}], {})
dst = Falso([{"id": 1, "text": "D. TRABALHO"}, {"id": 10, "text": "ANÁLISE GERAL"}],
            {1: [{"ordem": 0, "nomeCampo": "Cidade/Uf onde trabalhou", "nomeTag": "x", "tipoCampo": "RESPOSTA_CURTA", "valores": ""}]})
mp = fd._id_forms_destino(org, dst)
confere("TRABALHISTA casa com D. TRABALHO pelo apelido", mp.get(3, {}).get("id") == 1, mp)
confere("ANÁLISE GERAL continua casando pelo nome", mp.get(4, {}).get("id") == 10)
raw2 = {"idFormularioPersonalizado": 3, "valores": json.dumps([{"ordem": 0, "nomeCampo": "Cidade onde trabalhou", "nomeTag": "y", "valor": "FORTALEZA/CE"}])}
corpo2, perd2 = fd.montar_corpo(raw2, {"id": 1}, dst._c[1], 99)
confere("'Cidade onde trabalhou' vira 'Cidade/Uf onde trabalhou'", json.loads(corpo2["valores"])[0]["valor"] == "FORTALEZA/CE" and not perd2, perd2)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

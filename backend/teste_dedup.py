# -*- coding: utf-8 -*-
"""teste_dedup.py - pessoa achada pelo DOCUMENTO com outra grafia no destino. OFFLINE.

Rodar (venv, precisa do fastapi):  python teste_dedup.py   (de dentro de backend/)

Caso real (2026-11-16, rrodrigues -> apresentacao): o cliente "MARIA FICTICIA DE OLIVERA DOS SANTOS"
existe no destino como "(APRESENTAÇÃO) MARIA FICTICIA DE OLIVERA DOS SANTOS" (mesmo CPF). A lista de
clientes casava por CPF, mas o processo continuava citando o nome da origem; o NEXTT nao achava a
pessoa e recusava o lote inteiro com "Ocorreu um erro. Tente novamente mais tarde!".
"""
from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

import app  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


linha_dest = {"id": 5487, "razaoSocial": "(APRESENTAÇÃO) MARIA FICTICIA DE OLIVERA DOS SANTOS"}
idx_doc = {"52998224725": linha_dest}
idx_nome = {app._norm_nome(linha_dest["razaoSocial"]): linha_dest}
cfg = app._DEDUP_ALVOS["clientes"]


def sessao():
    return {"processos": [{"Cliente_01": "MARIA FICTICIA DE OLIVERA DOS SANTOS"}, {"Cliente_01": "FULANO NOVO"}],
            "clientes": [{"nome_completo_razao_social": "MARIA FICTICIA DE OLIVERA DOS SANTOS", "cpf_cnpj": "529.982.247-25"},
                         {"nome_completo_razao_social": "FULANO NOVO", "cpf_cnpj": "111.111.111-11"}]}


s = sessao()
r = app._dedup_um(s, idx_doc, idx_nome, 1, cfg)
confere("a lista marca como ja existente (pelo documento)", s["clientes"][0].get("_ja_existe") is True)
confere("o processo passa a citar a grafia do DESTINO",
        s["processos"][0]["Cliente_01"] == "(APRESENTAÇÃO) MARIA FICTICIA DE OLIVERA DOS SANTOS", s["processos"][0])
confere("quem nao existe fica como esta", s["processos"][1]["Cliente_01"] == "FULANO NOVO")
confere("conta como ja existe e nao como nova", r["ja_existem"] == 1 and r["novas"] == 1, (r["ja_existem"], r["novas"]))
confere("registra a canonizacao", r["canonizadas_nos_processos"] == 1, r["canonizadas_nos_processos"])
r2 = app._dedup_um(s, idx_doc, idx_nome, 1, cfg)
confere("idempotente: rodar de novo nao muda nada", r2["canonizadas_nos_processos"] == 0
        and s["processos"][0]["Cliente_01"] == "(APRESENTAÇÃO) MARIA FICTICIA DE OLIVERA DOS SANTOS")

# a leitura do destino vai em paginas grandes: com as de 200 ela passava dos 100 s do Cloudflare
pedidos = []


class _Destino:
    def iter_pessoas(self, tipo, **kw):
        pedidos.append(kw)
        yield {"id": 5487, "razaoSocial": "FULANO", "documento": "529.982.247-25"}


di, ni, n = app._indice_pessoas(_Destino(), 1)
confere("varre o destino em paginas de 2000 ou mais", pedidos and (pedidos[0].get("page") or 0) >= 2000, pedidos)
confere("sem limite de linhas: o indice e' do destino inteiro", not pedidos[0].get("limite") and n == 1)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

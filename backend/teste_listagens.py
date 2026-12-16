# -*- coding: utf-8 -*-
"""Testes offline de listagens.py: nao fala com o NEXTT."""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8")

import config
import listagens as L

falhas = []


def confere(nome, cond, extra=""):
    print("  %s %s" % ("ok  " if cond else "FALHA", nome))
    if not cond:
        falhas.append(nome)
        if extra != "":
            print("       ", repr(extra)[:600])


class Cli:
    def __init__(self, tenant, resposta=None, erro=None):
        self.slug, self.tenant, self.resposta, self.erro, self.pedidos = "slug-" + tenant, tenant, resposta, erro, []

    def _req(self, metodo, caminho, json=None):
        self.pedidos.append((metodo, caminho, json))
        if self.erro:
            raise self.erro
        return self.resposta


config.TENANTS["ori"] = {}
config.TENANTS["dst"] = {}
S = {"origem": "ori", "destino": "dst"}
RESP = {"recordsTotal": 48, "recordsFiltered": 3, "data": [
    {"id": 7, "descricao": "  URGENTE ", "cor": "#ff0000", "etiquetaProcesso": True, "etiquetaAtividade": False, "etiquetaPessoa": False,
     "ativo": True, "usuarioCadastro": "FULANO DE TAL", "dataCadastro": "2020-01-01"},
    {"id": 8, "descricao": "<b>x</b>", "cor": "red;background:url(//x)", "etiquetaProcesso": "sim", "ativo": False},
    "lixo",
]}
usados = []


def fabrica(resposta=RESP, erro=None):
    def f(tenant):
        c = Cli(tenant, resposta, erro)
        usados.append(c)
        return c
    return f


print("listagens")
o = L.ler(S, "origem", "etiquetas", "urg", 25, fabrica())
m, caminho, body = usados[-1].pedidos[0]
confere("o ambiente vem da sessao: origem", usados[-1].tenant == "ori" and o["ambiente"] == "ori")
confere("chama o Datatable da listagem", m == "POST" and caminho == "/api/Etiqueta/slug-ori/Datatable", caminho)
confere("leva a busca e a pagina", body["search"]["value"] == "urg" and body["start"] == 25 and body["length"] == L.POR_PAGINA, body)
confere("leva o parametro proprio da listagem", body["tipo"] == "")
confere("so as colunas declaradas saem", o["linhas"][0] == ["7", "URGENTE", True, False, False, "#ff0000", True], o["linhas"])
confere("usuario de cadastro nao sai", "FULANO" not in json.dumps(o))
confere("cor que nao e' cor nao sai", o["linhas"][1][5] == "", o["linhas"][1])
confere("booleano que nao e' booleano vira desconhecido", o["linhas"][1][2] is None)
confere("linha que nao e' objeto e' ignorada", len(o["linhas"]) == 2)
confere("total e' o filtrado", o["total"] == 3)
d = L.ler(S, "destino", "qualificacoes", "", 0, fabrica())
m, caminho, body = usados[-1].pedidos[0]
confere("o ambiente vem da sessao: destino", usados[-1].tenant == "dst")
confere("caminho com o slug no fim", caminho == "/api/ProcessoQualificacaoPartes/Datatable/slug-dst", caminho)
confere("escritorio no corpo vira o slug", body["escritorio"] == "slug-dst", body)
L.ler(S, "destino", "areas", "", -50, fabrica())
confere("pagina negativa vira 0", usados[-1].pedidos[0][2]["start"] == 0)
L.ler(S, "destino", "areas", "a" * 999, 0, fabrica())
confere("busca longa e' cortada", len(usados[-1].pedidos[0][2]["search"]["value"]) == 200)
for args in (("origem", "../Processo"), ("outro", "areas"), ("origem", "")):
    n = len(usados)
    try:
        L.ler(S, args[0], args[1], "", 0, fabrica())
        ok = False
    except ValueError:
        ok = True
    confere("recusa lado/listagem %s sem chamar o NEXTT" % (args,), ok and len(usados) == n)
n = len(usados)
s = L.ler({"origem": "pasta_servidor", "destino": "dst"}, "origem", "areas", "", 0, fabrica())
confere("origem sem NEXTT: diz isso e nao chama ninguem", s["estado"] == "sem_nextt" and "não é um ambiente NEXTT" in s["motivo"] and len(usados) == n)
config.TENANTS.setdefault(config.DESTINO, {})
L.ler({"origem": "ori"}, "destino", "areas", "", 0, fabrica())
confere("sessao antiga sem destino: o destino nativo", usados[-1].tenant == config.DESTINO)
e = L.ler(S, "origem", "areas", "", 0, fabrica(erro=TimeoutError("tempo esgotado")))
confere("NEXTT fora do ar: erro legivel", e["estado"] == "erro" and "tempo esgotado" in e["motivo"] and "ORI" in e["motivo"], e)
e = L.ler(S, "origem", "areas", "", 0, fabrica(resposta=[1, 2]))
confere("resposta em formato estranho: erro legivel", e["estado"] == "erro" and "formato" in e["motivo"], e)
chaves = [x["chave"] for x in L.CATALOGO]
confere("chaves unicas", len(chaves) == len(set(chaves)))
confere("todo caminho e' de consulta (Datatable)", all("Datatable" in x["caminho"] for x in L.CATALOGO))
confere("o menu nao expoe caminho", all(set(x) == {"grupo", "chave", "titulo"} for x in L.menu()))

print()
if falhas:
    print("FALHOU: %d -> %s" % (len(falhas), "; ".join(falhas)))
    sys.exit(1)
print("tudo certo")

# -*- coding: utf-8 -*-
"""teste_marcas.py - salvar edicoes nao pode apagar as marcas "ja existe no destino". OFFLINE.

Rodar:  python teste_marcas.py   (de dentro de backend/)

Caso real (2026-12-15): a grade da tela monta as colunas pela PRIMEIRA linha e devolve so elas. Como o /editar
trocava o array inteiro, clicar em Salvar (ou em Transpor, que salva antes) apagava _ja_existe / _destino_id /
_match_por das outras linhas - e quem perde o _ja_existe volta para a fila de criacao no destino.
"""
from __future__ import annotations

import copy
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import app  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


app.SESS_DIR = Path(tempfile.mkdtemp(prefix="teste_marcas_"))
SID = "teste"


def sessao():
    p = [{"Id": 1, "Numero_Processo_CNJ": "0008888-06.2026.5.07.0008", "Cliente_01": "A"},
         {"Id": 2, "Numero_Processo_CNJ": "0000001-11.2026.5.07.0001", "Cliente_01": "B",
          "_ja_existe": True, "_destino_id": 555, "_match_por": "cnj"},
         {"Id": 3, "Numero_Processo_CNJ": "", "Cliente_01": "C", "_ja_existe": True, "_match_por": "registro",
          "_destino_id": None, "_pasta": "pasta 3"}]
    c = [{"nome_completo_razao_social": "ANA UM", "cpf_cnpj": "111.111.111-11", "cidade": "X"},
         {"nome_completo_razao_social": "BIA DOIS", "cpf_cnpj": "222.222.222-22", "cidade": "X",
          "_ja_existe": True, "_destino_id": 70, "_match_por": "documento"},
         {"nome_completo_razao_social": "CAIO TRES", "cpf_cnpj": "", "cidade": "X",
          "_ja_existe": True, "_destino_id": 71, "_match_por": "nome"}]
    a = [{"nome_completo_razao_social": "EMPRESA LTDA", "cpf_cnpj": "", "_ja_existe": True, "_pasta": "p"}]
    return {"sid": SID, "tipo": "processos", "processos": p, "clientes": c, "partes_adversas": a,
            "consolidado": [], "xlsx": {}, "validacao": {}}


def da_grade(linhas):
    """O que a tela manda: so as colunas visiveis, tudo como texto."""
    return [{k: ("" if v is None else str(v)) for k, v in r.items() if not k.startswith("_")} for r in linhas]


def salvar(mudar=None):
    app._save(SID, sessao())
    s = sessao()
    env = {k: da_grade(s[k]) for k in ("processos", "clientes", "partes_adversas")}
    if mudar:
        mudar(env)
    app.editar(SID, app.EditarReq(**env))
    return app._load(SID)


print("salvar a grade sem mudar nada")
d = salvar()
p, c, a = d["processos"], d["clientes"], d["partes_adversas"]
confere("processo marcado continua marcado", p[1].get("_ja_existe") is True and p[1].get("_destino_id") == 555
        and p[1].get("_match_por") == "cnj", p[1])
confere("processo achado pelo registro continua marcado", p[2].get("_ja_existe") is True
        and p[2].get("_match_por") == "registro" and p[2].get("_pasta") == "pasta 3", p[2])
confere("quem nao tinha marca nao ganha marca", not any(k.startswith("_") for k in p[0]), p[0])
confere("clientes marcados continuam marcados", [bool(x.get("_ja_existe")) for x in c] == [False, True, True], c)
confere("parte adversa marcada sem _match_por (lote HTE) continua", a[0].get("_ja_existe") is True and a[0].get("_pasta") == "p", a)
confere("o que vai ser gravado nao inclui os marcados",
        [r["Cliente_01"] for r in p if not r.get("_ja_existe")] == ["A"])

print("a edicao em si vale")
d = salvar(lambda e: e["processos"][1].update(Cliente_01="B CORRIGIDO"))
confere("campo comum editado e' salvo e a marca fica", d["processos"][1]["Cliente_01"] == "B CORRIGIDO"
        and d["processos"][1].get("_ja_existe") is True)
d = salvar(lambda e: e["clientes"][1].update(cidade="FORTALEZA"))
confere("cliente: campo que nao identifica nao desfaz a marca", d["clientes"][1]["cidade"] == "FORTALEZA"
        and d["clientes"][1].get("_destino_id") == 70)

print("mudou o que identifica: a conferencia antiga nao vale mais")
d = salvar(lambda e: e["processos"][1].update(Numero_Processo_CNJ="0009999-99.2026.5.07.0009"))
confere("processo com outro CNJ perde a marca", "_ja_existe" not in d["processos"][1] and "_destino_id" not in d["processos"][1])
d = salvar(lambda e: e["processos"][1].update(Numero_Processo_CNJ="00000011120265070001"))
confere("mesmo CNJ so sem pontuacao mantem a marca", d["processos"][1].get("_ja_existe") is True)
d = salvar(lambda e: e["clientes"][1].update(cpf_cnpj="333.333.333-33"))
confere("cliente achado pelo documento perde a marca se o documento muda", "_ja_existe" not in d["clientes"][1])
d = salvar(lambda e: e["clientes"][1].update(nome_completo_razao_social="BIA DOIS DA SILVA"))
confere("cliente achado pelo documento mantem a marca se so o nome muda", d["clientes"][1].get("_ja_existe") is True)
d = salvar(lambda e: e["clientes"][2].update(nome_completo_razao_social="CAIO OUTRO"))
confere("cliente achado pelo nome perde a marca se o nome muda", "_ja_existe" not in d["clientes"][2])
d = salvar(lambda e: e["clientes"][2].update(nome_completo_razao_social="Caio  Três"))
confere("so caixa/acento/espaco no nome mantem a marca", d["clientes"][2].get("_ja_existe") is True)
d = salvar(lambda e: e["partes_adversas"][0].update(nome_completo_razao_social="OUTRA LTDA"))
confere("sem _match_por: outro nome desfaz a marca mas guarda as demais chaves", "_ja_existe" not in d["partes_adversas"][0]
        and d["partes_adversas"][0].get("_pasta") == "p")

print("tela antiga (mandava as marcas como texto)")


def velha(e):
    for i, r in enumerate(e["processos"]):
        r.update(_ja_existe="", _destino_id="", _match_por="")


d = salvar(velha)
confere("marca vinda da tela e' ignorada: vale a do servidor", d["processos"][1].get("_ja_existe") is True
        and d["processos"][1].get("_destino_id") == 555 and "_ja_existe" not in d["processos"][0], d["processos"])

print("listas de tamanhos diferentes")
app._save(SID, sessao())
menos = da_grade(sessao()["processos"])[1:]
app.editar(SID, app.EditarReq(processos=menos))
d = app._load(SID)
confere("casa pelo Id quando falta uma linha", [r.get("_destino_id") for r in d["processos"]] == [555, None]
        and d["processos"][0].get("_match_por") == "cnj", d["processos"])
app._save(SID, sessao())
menos = da_grade(sessao()["clientes"])[1:]
app.editar(SID, app.EditarReq(clientes=menos))
d = app._load(SID)
confere("clientes: casa por documento/nome quando falta uma linha", [r.get("_destino_id") for r in d["clientes"]] == [70, 71], d["clientes"])

print("cartao consolidado")
s = sessao()
s["consolidado"] = [{"proc_id": 9001, "resumo": {}, "processo": {k: v for k, v in s["processos"][1].items() if not k.startswith("_")},
                     "clientes": [{k: v for k, v in s["clientes"][1].items() if not k.startswith("_")}]}]
app._save(SID, copy.deepcopy(s))
novo_proc = dict(s["consolidado"][0]["processo"], Cliente_01="B PELO CARTAO")
novo_cli = [dict(s["consolidado"][0]["clientes"][0], cidade="CAUCAIA")]
app.editar_consolidado(SID, app.EditarConsReq(proc_id=9001, processo=novo_proc, clientes=novo_cli))
d = app._load(SID)
confere("salvar o cartao mantem a marca do processo", d["processos"][1]["Cliente_01"] == "B PELO CARTAO"
        and d["processos"][1].get("_ja_existe") is True and len(d["processos"]) == 3, d["processos"])
confere("salvar o cartao mantem a marca do cliente", d["clientes"][1]["cidade"] == "CAUCAIA"
        and d["clientes"][1].get("_destino_id") == 70 and len(d["clientes"]) == 3, d["clientes"])

print("achados da revisao")


def com_cartao(mudar_plano=None, processo=None, cliente=None):
    s = sessao()
    limpa = lambda r: {k: v for k, v in r.items() if not k.startswith("_")}
    s["consolidado"] = [{"proc_id": 9001, "resumo": {}, "processo": limpa(s["processos"][1]), "clientes": [limpa(s["clientes"][1])]}]
    if mudar_plano:
        mudar_plano(s)
    app._save(SID, copy.deepcopy(s))
    req = {"proc_id": 9001}
    if processo:
        req["processo"] = dict(s["consolidado"][0]["processo"], **processo)
    if cliente:
        req["clientes"] = [dict(s["consolidado"][0]["clientes"][0], **cliente)]
    app.editar_consolidado(SID, app.EditarConsReq(**req))
    return app._load(SID)


def cnj_corrigido_na_grade(s):
    s["processos"][1]["Numero_Processo_CNJ"] = "0007777-77.2026.5.07.0007"


d = com_cartao(cnj_corrigido_na_grade, processo={"Cliente_01": "B OBS"})
confere("cartao velho nao devolve o CNJ antigo por cima do corrigido", d["processos"][1]["Numero_Processo_CNJ"] == "0007777-77.2026.5.07.0007", d["processos"][1])
confere("cartao velho nao desfaz a marca do processo", d["processos"][1].get("_ja_existe") is True and d["processos"][1].get("_destino_id") == 555)
confere("e a edicao feita no cartao vale", d["processos"][1]["Cliente_01"] == "B OBS")
confere("o cartao passa a mostrar a linha como ficou", d["consolidado"][0]["processo"]["Numero_Processo_CNJ"] == "0007777-77.2026.5.07.0007")
d = com_cartao(processo={"Numero_Processo_CNJ": "0009999-99.2026.5.07.0009"})
confere("CNJ trocado de proposito no cartao desfaz a marca", "_ja_existe" not in d["processos"][1])


def nome_corrigido_na_grade(s):
    s["clientes"][1]["nome_completo_razao_social"] = "BIA DOIS DA SILVA"


d = com_cartao(nome_corrigido_na_grade, cliente={"cidade": "SOBRAL"})
confere("cartao velho nao devolve o nome antigo do cliente", d["clientes"][1]["nome_completo_razao_social"] == "BIA DOIS DA SILVA"
        and d["clientes"][1]["cidade"] == "SOBRAL" and d["clientes"][1].get("_ja_existe") is True, d["clientes"][1])

s = sessao()
app._save(SID, s)
env = da_grade(s["processos"])
env[2]["Numero_Processo_CNJ"] = "0000002-22.2026.5.07.0001"
app.editar(SID, app.EditarReq(processos=env))
d = app._load(SID)
confere("achado pelo registro: preencher o CNJ nao desfaz a marca", d["processos"][2].get("_ja_existe") is True, d["processos"][2])

import previa  # noqa: E402

previa.marcar_existentes(d, {"3": {"existe": False}})
confere("conferencia por CNJ que nao acha NAO desmarca o que esta ferramenta ja gravou", d["processos"][2].get("_ja_existe") is True, d["processos"][2])
previa.marcar_existentes(d, {"2": {"existe": False}})
confere("e continua desfazendo a marca que foi posta pelo proprio CNJ", "_ja_existe" not in d["processos"][1], d["processos"][1])

hte = {"nome_completo_razao_social": "JOSE DE SOUZA", "cpf_cnpj": "529.982.247-25", "_ja_existe": True}
r = app._manter_marcas("clientes", hte, {"nome_completo_razao_social": "JOSE DE SOUSA", "cpf_cnpj": "529.982.247-25"})
confere("marca antiga do HTE: corrigir a grafia com o mesmo CPF mantem", r.get("_ja_existe") is True, r)
r = app._manter_marcas("clientes", hte, {"nome_completo_razao_social": "JOSE DE SOUZA", "cpf_cnpj": "111.444.777-35"})
confere("marca antiga do HTE: outro CPF desfaz", "_ja_existe" not in r)

dd = {"processos": [{"Parte_Adversa_01": "PADARIA SAO JOSE"}],
      "partes_adversas": [{"nome_completo_razao_social": "PADARIA SAO JOSE", "cpf_cnpj": "11.222.333/0001-81"}]}
alvo = {"id": 99, "razaoSocial": "PANIFICADORA SAO JOSE LTDA"}
app._dedup_um(dd, {"11222333000181": alvo}, {}, 1, app._DEDUP_ALVOS["partes_adversas"])
confere("dedup guarda o nome com que o destino conhece a pessoa", dd["partes_adversas"][0].get("_destino_nome") == "PANIFICADORA SAO JOSE LTDA", dd)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

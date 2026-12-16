# -*- coding: utf-8 -*-
"""Edicao pela aba "Tela a tela": o que grava na sessao, o que recusa e o que nao pode mudar. So dados inventados."""
import copy
import sys

import tela
import tela_editar as E

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

FALHAS = []


def confere(nome, ok, extra=""):
    print(("  ok    " if ok else "  FALHA ") + nome + (("  -> " + str(extra)) if extra and not ok else ""))
    if not ok:
        FALHAS.append(nome)


def sessao():
    p = lambda i, cli, **k: {"Id": i, "Cliente_01": cli, "Parte_Adversa_01": "EMPRESA X", "Numero_Processo_CNJ": "", "Vara": "1a", **k}
    return {
        "origem": "o", "destino": "d",
        "processos": [p(1, "ANA TESTE"), p(2, "ANA TESTE"), p(3, "BIA TESTE", _ja_existe=True, _destino_id=9)],
        "clientes": [{"nome_completo_razao_social": "ANA TESTE", "cpf_cnpj": "111", "email": ""},
                     {"nome_completo_razao_social": "BIA TESTE", "cpf_cnpj": "222", "email": "", "_ja_existe": True}],
        "partes_adversas": [{"nome_completo_razao_social": "EMPRESA X", "cpf_cnpj": "333"}],
        "consolidado": [{"proc_id": 10, "processo": {"Id": 1, "Cliente_01": "ANA TESTE", "Vara": "1a"}, "resumo": {},
                         "clientes": [{"nome_completo_razao_social": "ANA TESTE", "cpf_cnpj": "111"}]}],
        "validacao": {"processos": {}, "clientes": {}, "partes_adversas": {}},
        "xlsx": {"processos": "a", "clientes": "b", "partes_adversas": "c"},
    }


def v(de, para):
    return {"de": de, "para": para}


def ficha(nome, campos, pos=0, lista="clientes"):
    return [{"lista": lista, "pos": pos, "nome": nome, "campos": campos}]


def espera(exc, d, *a):
    antes = copy.deepcopy(d)
    try:
        E.aplicar(d, *a)
    except exc:
        return d == antes
    except Exception as e:  # noqa: BLE001
        print("     veio", type(e).__name__, e)
    return False


print("campos do processo")
d = sessao()
r = E.aplicar(d, 0, "1", {"Vara": v("1a", "2a"), "Comarca": v("", " Fortaleza ")}, [])
confere("grava na linha plana", d["processos"][0]["Vara"] == "2a")
confere("coluna que a linha nao tinha entra, sem espacos nas pontas", d["processos"][0]["Comarca"] == "Fortaleza")
confere("conta o que mudou", r["mudou"] == 2)
confere("nao mexe na outra linha", d["processos"][1]["Vara"] == "1a")
confere("espelha no cartao", d["consolidado"][0]["processo"]["Vara"] == "2a")
confere("derruba validacao e planilha de processos", "processos" not in d["validacao"] and "processos" not in d["xlsx"])
confere("e so de processos", "clientes" in d["validacao"] and "clientes" in d["xlsx"])
d2 = copy.deepcopy(d)
r = E.aplicar(d2, 0, "1", {"Vara": v("1a", "2a")}, [])
confere("repetir o mesmo pedido nao muda nada", r["mudou"] == 0 and d2 == d)
d = sessao()
E.aplicar(d, 0, "1", {"Cliente_01": v("ANA TESTE", "CAIO TESTE")}, [])
confere("trocar quem o processo cita nao renomeia o cadastro", d["clientes"][0]["nome_completo_razao_social"] == "ANA TESTE")
confere("nem o outro processo", d["processos"][1]["Cliente_01"] == "ANA TESTE")
confere("o resumo do cartao acompanha", d["consolidado"][0]["resumo"]["cliente"] == "CAIO TESTE")

print("o que recusa, sem gravar nada")
confere("processo que ja existe no destino", espera(E.Recusa, sessao(), 2, "3", {"Vara": v("1a", "2a")}, []))
d = sessao(); d["import"] = {"processos": {"_committed": True}}
confere("processo ja gravado", espera(E.Recusa, d, 0, "1", {"Vara": v("1a", "2a")}, []))
d = sessao(); d["import_lotes"] = {"processos": {"committed": [0], "tamanho_lote": 100}}
confere("processo de um lote ja gravado", espera(E.Recusa, d, 1, "2", {"Vara": v("1a", "2a")}, []))
confere("coluna Id", espera(E.Recusa, sessao(), 0, "1", {"Id": v("1", "99")}, []))
confere("marca do servidor", espera(E.Recusa, sessao(), 0, "1", {"_ja_existe": v("", "1")}, []))
confere("coluna inventada", espera(E.Recusa, sessao(), 0, "1", {"qualquer": v("", "1")}, []))
confere("valor que nao e' texto", espera(E.Recusa, sessao(), 0, "1", {"Vara": {"de": "1a", "para": {"x": 1}}}, []))
confere("valor mudou por baixo", espera(E.Conflito, sessao(), 0, "1", {"Vara": v("9a", "2a")}, []))
confere("Id nao bate com a posicao", espera(E.Conflito, sessao(), 0, "2", {"Vara": v("1a", "2a")}, []))
confere("posicao fora da lista", espera(E.Conflito, sessao(), 7, "1", {"Vara": v("1a", "2a")}, []))
confere("tudo ou nada: um campo bom e um em conflito", espera(E.Conflito, sessao(), 0, "1", {"Vara": v("1a", "2a"), "Cliente_01": v("OUTRO", "Z")}, []))
confere("tudo ou nada: processo bom e cadastro travado", espera(E.Recusa, sessao(), 0, "1", {"Vara": v("1a", "2a")}, ficha("BIA TESTE", {"email": v("", "b@x")}, pos=1)))

print("cadastro da pessoa")
d = sessao()
r = E.aplicar(d, 0, "1", {}, ficha("ANA TESTE", {"email": v("", "ana@exemplo.test")}))
confere("grava o campo", d["clientes"][0]["email"] == "ana@exemplo.test")
confere("derruba so o que e' de clientes", "clientes" not in d["xlsx"] and "processos" in d["xlsx"])
d = sessao()
r = E.aplicar(d, 0, "1", {}, ficha("ANA TESTE", {"nome_completo_razao_social": v("ANA TESTE", "ANA DE TESTE")}))
confere("renomeia o cadastro", d["clientes"][0]["nome_completo_razao_social"] == "ANA DE TESTE")
confere("e os processos do lote que o citam", [x["Cliente_01"] for x in d["processos"][:2]] == ["ANA DE TESTE"] * 2)
confere("espelha nos cartoes", d["consolidado"][0]["clientes"][0]["nome_completo_razao_social"] == "ANA DE TESTE" and d["consolidado"][0]["processo"]["Cliente_01"] == "ANA DE TESTE")
confere("derruba processos tambem", "processos" not in d["xlsx"] and "clientes" not in d["xlsx"])
d2 = copy.deepcopy(d)
r = E.aplicar(d2, 0, "1", {}, ficha("ANA TESTE", {"nome_completo_razao_social": v("ANA TESTE", "ANA DE TESTE")}))
confere("repetir a renomeacao nao muda nada", r["mudou"] == 0 and d2 == d)
d = sessao(); d["processos"][2]["Cliente_01"] = "ANA TESTE"
r = E.aplicar(d, 0, "1", {}, ficha("ANA TESTE", {"nome_completo_razao_social": v("ANA TESTE", "ANA DE TESTE")}))
confere("processo que ja existe no destino nao e' renomeado", d["processos"][2]["Cliente_01"] == "ANA TESTE")
confere("e a tela e' avisada", any("nome antigo" in a for a in r["avisos"]), r["avisos"])
d = sessao(); d["clientes"].append({"nome_completo_razao_social": "Ana Teste", "cpf_cnpj": "444", "email": ""})
confere("duas pessoas com o mesmo nome: nao edita a primeira", espera(E.Recusa, d, 0, "1", {}, ficha("ANA TESTE", {"cpf_cnpj": v("111", "444")})))
confere("nem a segunda", espera(E.Recusa, d, 0, "1", {}, ficha("Ana Teste", {"email": v("", "a@x")}, pos=2)))
p = tela.montar(d, 0)["processo"]["pessoas"][0]
confere("e a tela ja mostra o cadastro travado, sem campos", "mais de uma pessoa" in p["ficha"]["motivo"] and p["ficha"]["campos"] == [])
d = sessao(); d["clientes"].append({"nome_completo_razao_social": "ANA T.", "_destino_nome": "ANA TESTE", "_ja_existe": True})
confere("homonimo so pela grafia do destino tambem trava", espera(E.Recusa, d, 0, "1", {}, ficha("ANA TESTE", {"email": v("", "a@x")})))
R = "nome_completo_razao_social"
confere("renomear para o nome de outro cliente do lote", espera(E.Recusa, sessao(), 0, "1", {}, ficha("ANA TESTE", {R: v("ANA TESTE", "BIA TESTE")})))
confere("para o nome de uma parte adversa do lote", espera(E.Recusa, sessao(), 0, "1", {}, ficha("ANA TESTE", {R: v("ANA TESTE", "empresa  x")})))
d = sessao(); d["clientes"][1]["_destino_nome"] = "BIA DO DESTINO"
confere("para a grafia que o destino usa para outra pessoa", espera(E.Recusa, d, 0, "1", {}, ficha("ANA TESTE", {R: v("ANA TESTE", "BIA DO DESTINO")})))
d = sessao()
E.aplicar(d, 0, "1", {}, ficha("ANA TESTE", {R: v("ANA TESTE", "Ana Teste")}))
confere("corrigir so a caixa do proprio nome pode", d["clientes"][0][R] == "Ana Teste" and d["processos"][1]["Cliente_01"] == "Ana Teste")
confere("pessoa que ja existe no destino", espera(E.Recusa, sessao(), 0, "1", {}, ficha("BIA TESTE", {"email": v("", "b@x")}, pos=1)))
d = sessao(); d["import"] = {"clientes": {"_committed": True}}
confere("cadastro ja gravado", espera(E.Recusa, d, 0, "1", {}, ficha("ANA TESTE", {"email": v("", "a@x")})))
confere("nome vazio", espera(E.Recusa, sessao(), 0, "1", {}, ficha("ANA TESTE", {"nome_completo_razao_social": v("ANA TESTE", "  ")})))
confere("posicao que hoje e' de outra pessoa", espera(E.Conflito, sessao(), 0, "1", {}, ficha("OUTRA PESSOA", {"email": v("", "a@x")})))
confere("lista inventada", espera(E.Conflito, sessao(), 0, "1", {}, ficha("ANA TESTE", {"email": v("", "a@x")}, lista="processos")))
confere("campo que o cadastro nao tem", espera(E.Recusa, sessao(), 0, "1", {}, ficha("ANA TESTE", {"senha": v("", "x")})))

print("campo que a pessoa nao editou passa a ir diferente")


def _regra_de_mentira(data, row, proc_origem, rodam):
    linha = {k: x for k, x in row.items() if not str(k).startswith("_")}
    if rodam and linha.get("Honorario_Fixo") and linha.get("Honorario_Fixo") == linha.get("Honorario_Percentual"):
        linha["Honorario_Fixo"] = "0"
    return {"linha": linha, "mudou": {}, "sugestoes": {}, "perguntas": [], "falhas": []}


real, tela._simular = tela._simular, _regra_de_mentira
d = sessao(); d["processos"][0].update(Honorario_Fixo="20", Honorario_Percentual="20")
antes = copy.deepcopy(d)
r = E.aplicar(d, 0, "1", {"Honorario_Percentual": v("20", "30")}, [])
confere("pergunta antes", r.get("efeitos") == [{"processo": 1, "campo": "Honorário fixo", "antes": "0", "depois": "20"}], r)
confere("e nao salva nada", r["mudou"] == 0 and d == antes)
r = E.aplicar(d, 0, "1", {"Honorario_Percentual": v("20", "30")}, [], True)
confere("confirmado, salva", r["mudou"] == 1 and d["processos"][0]["Honorario_Percentual"] == "30")
d = copy.deepcopy(antes)
r = E.aplicar(d, 0, "1", {"Honorario_Percentual": v("20", "30"), "Honorario_Fixo": v("20", "0")}, [])
confere("se a pessoa escreveu os dois, nao pergunta", r["mudou"] == 2 and "efeitos" not in r, r)
d = copy.deepcopy(antes)
r = E.aplicar(d, 0, "1", {"Vara": v("1a", "2a")}, [])
confere("edicao que nao mexe em regra nenhuma nao pergunta", r["mudou"] == 1 and "efeitos" not in r)
tela._simular = real

print("o que a tela recebe")
d = sessao()
p = tela.montar(d, 0)["processo"]
confere("linha editavel vem sem motivo", p["edicao"]["motivo"] == "")
confere("com o valor cru de cada coluna", p["edicao"]["cru"]["Vara"] == "1a" and p["edicao"]["cru"]["Comarca"] == "")
confere("sem o Id", "Id" not in p["edicao"]["cru"])
cli = p["pessoas"][0]
confere("o cadastro vem com lista e posicao", cli["ficha"]["lista"] == "clientes" and cli["ficha"]["pos"] == 0)
confere("com os campos vazios tambem", any(c["k"] == "email" and c["valor"] == "" for c in cli["ficha"]["campos"]))
p = tela.montar(d, 2)["processo"]
confere("processo que ja existe vem travado", "já existe" in p["edicao"]["motivo"])
bia = [x for x in p["pessoas"] if x["papel"] == "Cliente 1"][0]
confere("pessoa que ja existe vem travada", "já existe" in bia["ficha"]["motivo"])

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo ok")

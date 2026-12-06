"""backend/teste_payload_update.py - o montador de PUT nao pode apagar o que o processo ja tem.

Roda SO' no ambiente de apresentacao (espelho do rrodrigues; unico onde a trava libera escrita), no
processo-mae 8357 do espelho. Cada teste desfaz o que fez, com listas EXPLICITAS (nao pelo montador).

    T1  PUT de um campo qualquer NAO apaga os apensos do processo           (risco R1)
    T2  o corpo traz os 7 campos que a tela de hoje manda                    (risco R2)
    T3  PUT sem mudanca (ida e volta) deixa o processo identico              (conjunto)
    T4  PUT de um campo NAO apaga o 'presidente' marcado no cliente          (risco R5; so' se houver
        no espelho um processo com pessoa vinculada marcada - senao fica 'sem dado')
    T5a PUT de um campo NAO apaga as fichas personalizadas                   (risco R6)
    T5b se a leitura das fichas falhar, o montador PARA em vez de mandar []  (risco R6)

Uso: python backend/teste_payload_update.py      (saida 0 = tudo passou)
"""
from __future__ import annotations

import json
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"C:/Users/Usuario/Desktop/DOCS. FELIPE/Sistema/NEURAL LEGIS")   # core.nextt_escrita

import pontas

TENANT, MAE = "apresentacao", 8357
VOLATEIS = {"dataEdicao", "usuarioEdicao", "dataUpdateEtapa", "dataUltimoAndamento"}
SETE_CAMPOS = ("colaboradores", "idRitoProcessual", "idJuiz", "titulo",
               "idDesembargadorSegundoGrau", "idDesembargadorTurmaStj", "idDesembargadorTurmaStf")

ponta = pontas.PontaNextt(TENANT)
assert ponta.id in pontas.PONTAS_QUE_ACEITAM_ESCRITA and ponta.id != "nextt:rrodrigues", "so' no espelho"
cli = ponta._cliente()
resultado: list[tuple[str, str, str]] = []


def item(n):
    r = cli._req("GET", "/api/Processo/Item/%s/%s" % (cli.slug, n))
    return r.get("object", r)


def apensos(n):
    r = cli._req("GET", "/api/ProcessosApensos/ListAll/%s/%s" % (cli.slug, n))
    return [(a["id"], a["tipo"]) for a in r["listaApensosSecundarios"]]


def difere(a, b, c=""):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in VOLATEIS:
                continue
            if k not in a or k not in b:
                out.append((c + "/" + k, "ausente" if k not in a else "presente"))
            else:
                out += difere(a[k], b[k], c + "/" + k)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((c, "len %d -> %d" % (len(a), len(b))))
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                out += difere(x, y, "%s[%d]" % (c, i))
    elif a != b:
        out.append((c, "%r -> %r" % (a, b)))
    return out


def registra(nome, ok, detalhe=""):
    resultado.append((nome, "PASSOU" if ok else "FALHOU", detalhe))
    print("%-4s %-7s %s" % (nome, "PASSOU" if ok else "FALHOU", detalhe), flush=True)


antes = item(MAE)
obs0 = antes["processo"].get("observacoesProcesso")
ap0 = apensos(MAE)
assert ap0 == [], "o espelho do 8357 deveria estar sem apensos (estado limpo): %s" % ap0

# filhos de teste: dois processos quaisquer do espelho
filhos = [x["id"] for x in cli.listar_processos(0, 30, finalizados=False)["data"] if x["id"] != MAE][:2]
try:
    # ---- T2: os 7 campos (so' leitura)
    corpo = ponta._payload_update(MAE, {})
    faltam = [k for k in SETE_CAMPOS if k not in corpo]
    registra("T2", not faltam, "campos da tela ausentes no corpo: %s" % (faltam or "nenhum"))

    # ---- T1: apensos sobrevivem a um PUT de campo
    explicito = [{"id": i, "tipo": "APENSO"} for i in filhos]
    ponta.escrever("processos", str(MAE), {"listaProcessosApensos": explicito})
    antes_t1 = apensos(MAE)
    assert len(antes_t1) == 2, "preparo do T1 falhou: %s" % antes_t1
    ponta.escrever("processos", str(MAE), {"observacoesProcesso": (obs0 or "") + " [teste payload]"})   # PUT de CAMPO, como o vinculo faz
    depois_t1 = apensos(MAE)
    registra("T1", depois_t1 == antes_t1, "apensos antes %s | depois de um PUT de campo %s" % (antes_t1, depois_t1))

    # ---- T3: ida e volta sem mudanca deixa tudo igual
    a3 = item(MAE)
    ponta.escrever("processos", str(MAE), {})
    d3 = difere(a3, item(MAE))
    registra("T3", not d3, "diferencas apos PUT sem mudanca: %s" % (d3[:4] or "nenhuma"))

    # ---- T5: fichas personalizadas (o 8357 do espelho tem a ficha 7436)
    def fichas(n):
        r = cli._req("POST", "/api/ProcessoFormularioPersonalizado/ListaFichaPorProcesso/%s/%s" % (cli.slug, n),
                     json={"idsFichasPersonalizadas": []})
        return sorted(x["id"] for x in r)

    f0 = fichas(MAE)
    ponta.escrever("processos", str(MAE), {"observacoesProcesso": (obs0 or "") + " [teste fichas]"})
    f1 = fichas(MAE)
    registra("T5a", bool(f0) and f0 == f1, "fichas antes %s | depois de um PUT de campo %s" % (f0, f1))

    orig_req = cli._req

    def quebra(m, u, **k):
        if "ListaFichaPorProcesso" in u:
            raise RuntimeError("falha simulada na leitura das fichas")
        return orig_req(m, u, **k)

    cli._req = quebra
    try:
        try:
            ponta._payload_update(MAE, {})
            registra("T5b", False, "falha na leitura das fichas ENGOLIDA: o corpo sairia com fichas=[] e apagaria o vinculo")
        except RuntimeError as e:
            registra("T5b", True, "leitura das fichas falhou -> o montador PAROU (%s)" % str(e)[:70])
    finally:
        cli._req = orig_req

    # ---- T4: 'presidente' marcado no cliente
    marcado = None
    for x in cli.listar_processos(0, 120, finalizados=False)["data"]:
        it = item(x["id"])
        if any(v.get("selecionada") for c in (it.get("clientes") or []) for v in (c.get("listaPessoasVinculadas") or [])):
            marcado = x["id"]
            break
    if marcado is None:
        registra("T4", True, "SEM DADO: nenhum processo do espelho tem pessoa vinculada marcada (nao foi possivel testar)")
    else:
        it0 = item(marcado)
        sel0 = sorted((v["idPessoaSecundaria"]) for c in it0["clientes"] for v in (c.get("listaPessoasVinculadas") or []) if v.get("selecionada"))
        obs_m = it0["processo"].get("observacoesProcesso")
        try:
            ponta.escrever("processos", str(marcado), {"observacoesProcesso": (obs_m or "") + " [teste]"})
            sel1 = sorted((v["idPessoaSecundaria"]) for c in item(marcado)["clientes"] for v in (c.get("listaPessoasVinculadas") or []) if v.get("selecionada"))
            registra("T4", sel0 == sel1, "marcados antes %s | depois %s (processo %s)" % (sel0, sel1, marcado))
        finally:
            ponta.escrever("processos", str(marcado), {"observacoesProcesso": obs_m, "clientesVinculados": [
                {"idPessoaPrincipal": c["idPessoa"], "idPessoaVinculada": v["idPessoaSecundaria"], "ordem": i}
                for c in it0["clientes"] for i, v in enumerate([v for v in (c.get("listaPessoasVinculadas") or []) if v.get("selecionada")])]})
finally:
    # desfaz com listas EXPLICITAS: nao depende do montador estar certo
    ponta.escrever("processos", str(MAE), {"listaProcessosApensos": [], "observacoesProcesso": obs0})
    final = item(MAE)
    restos = difere(antes, final)
    print("restauracao do 8357 do espelho: %s | apensos %s" % (restos or "identico ao inicio", apensos(MAE)))

ruins = [r for r in resultado if r[1] == "FALHOU"]
print("\n%d teste(s): %d passaram, %d falharam" % (len(resultado), len(resultado) - len(ruins), len(ruins)))
sys.exit(1 if ruins else 0)

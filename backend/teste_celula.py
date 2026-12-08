# -*- coding: utf-8 -*-
"""teste_celula.py - o Transpositor na celula do servidor (TRANSP_CELULA=1), atras do porteiro. T2, 2026-12-04.
OFFLINE: nao toca no NEXTT (a trava dispara ANTES de qualquer pedido de rede) e nao grava em data/ (o registro vai
para uma pasta temporaria).

Rodar:  python teste_celula.py   (de dentro de backend/)

O que prova:
  - saude livre; qualquer outra rota sem a pessoa do porteiro = 401 (pagina, API, POST);
  - login malformado no cabecalho = 401;
  - operador NAO grava no NEXTT: as 4 funcoes do cliente, o escritor do LEXIS e a criacao de pasta recusam, e a rota
    devolve 403 com o motivo; gestor passa pela trava;
  - TRANSP_GRAVAR_LOGINS libera um login sem ser gestor;
  - todo POST vira uma linha de registro (login, perfil, metodo, caminho, status), sem corpo;
  - sem TRANSP_CELULA nada disso existe: /api/celula/eu = 404, pagina abre sem cabecalho, trava nao dispara.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
os.environ["TRANSP_CELULA"] = "1"
os.environ["TRANSP_GRAVAR_LOGINS"] = "yuri.liberado"
os.environ.pop("TRANSP_CANAL", None)

from fastapi.testclient import TestClient  # noqa: E402

import app  # noqa: E402
import celula  # noqa: E402
import criacao_pasta  # noqa: E402
import nextt_api  # noqa: E402
import pontas  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


tmp = Path(tempfile.mkdtemp(prefix="transp_celula_"))
app._REGISTRO_CELULA = tmp / "registro.jsonl"
c = TestClient(app.app)
OPER = {"X-Hub-Login": "ana.operadora", "X-Hub-Perfil": "operador"}
GEST = {"X-Hub-Login": "felipe.gestor", "X-Hub-Perfil": "gestor"}

print("porteiro:")
confere("saude livre", c.get("/api/saude").status_code == 200)
confere("pagina sem pessoa = 401", c.get("/").status_code == 401)
confere("API sem pessoa = 401", c.get("/api/status").status_code == 401)
confere("POST sem pessoa = 401", c.post("/api/criar-pastas", json={"ids": "1"}).status_code == 401)
confere("login malformado = 401", c.get("/", headers={"X-Hub-Login": "../x", "X-Hub-Perfil": "gestor"}).status_code == 401)
confere("pagina com pessoa abre", c.get("/", headers=OPER).status_code == 200)
eu = c.get("/api/celula/eu", headers=OPER).json()
confere("operador: grava=False", eu.get("grava") is False and eu.get("login") == "ana.operadora", eu)
confere("gestor: grava=True", c.get("/api/celula/eu", headers=GEST).json().get("grava") is True)
confere("login liberado sem ser gestor grava",
        c.get("/api/celula/eu", headers={"X-Hub-Login": "yuri.liberado", "X-Hub-Perfil": "operador"}).json()
        .get("grava") is True)

print("trava de gravacao (funcoes):")
cli = nextt_api.NexttClient.__new__(nextt_api.NexttClient)       # sem __init__: nenhuma credencial, nenhuma rede
cli.slug = "teste"


def recusa(nome, fn):
    ficha = celula.entrar(celula.pessoa_dos_cabecalhos({"x-hub-login": "ana.operadora", "x-hub-perfil": "operador"}))
    try:
        fn()
        confere(nome, False, "nao recusou")
    except celula.SemPermissao:
        confere(nome, True)
    except Exception as e:                                         # chegou na rede = a trava nao estava antes
        confere(nome, False, "passou da trava: %s" % type(e).__name__)
    finally:
        celula.sair(ficha)


recusa("ficha personalizada", lambda: cli.criar_ficha_processo({}))
recusa("envio da planilha", lambda: cli.upload_anexo(str(tmp / "nao_existe.xlsx")))
recusa("importar pessoas", lambda: cli.commit_cliente_excel(1))
recusa("importar processos", lambda: cli.commit_processo_excel(1))
recusa("escritor do LEXIS (criar/alterar processo)", lambda: pontas.PontaNextt.__new__(pontas.PontaNextt)._escritor())
recusa("criar pasta de verdade", lambda: criacao_pasta.criar_pastas([1], dry_run=False)
       if criacao_pasta.INTEGRACAO_OK else celula.exigir_gravacao("criar pasta no ARQUIVO VIRTUAL"))

ficha = celula.entrar(celula.pessoa_dos_cabecalhos({"x-hub-login": "felipe.gestor", "x-hub-perfil": "gestor"}))
try:
    celula.exigir_gravacao("teste")
    confere("gestor passa pela trava", True)
except celula.SemPermissao:
    confere("gestor passa pela trava", False)
finally:
    celula.sair(ficha)
try:
    celula.exigir_gravacao("teste")                                  # sem pessoa: thread de fundo / script
    confere("sem pessoa no contexto (thread de fundo) passa", True)
except celula.SemPermissao:
    confere("sem pessoa no contexto (thread de fundo) passa", False)

print("arquivo virtual (so cria se a raiz parecer o arquivo):")
if not criacao_pasta.INTEGRACAO_OK:                                    # clone sozinho: nao e falha desta trava
    print("  pulado: a Criacao de ID nao esta na pasta vizinha")
else:
    _cid_real, _criadas = criacao_pasta._cid, []
    raiz_vazia, raiz_av = tmp / "montagem_caida", tmp / "arquivo"
    raiz_vazia.mkdir()
    (raiz_av / "1000-1999").mkdir(parents=True)

    class _Falso:                                                    # a conferencia e a real; a criacao so anota
        _parece_av = staticmethod(_cid_real._parece_av)
        raiz = raiz_vazia

        def resolver_av(self):
            return self.raiz

        def criar_pasta_id(self, idp, *resto):
            _criadas.append(idp)
            return {"id": idp, "status": "criada"}

    criacao_pasta._cid = falso = _Falso()
    try:
        r = criacao_pasta.criar_pastas([1], dry_run=False)
        confere("raiz vazia: erro e nada criado", r["ok"] is False and "Nenhuma pasta" in r["erro"] and not _criadas, r)
        confere("raiz vazia: a simulacao continua", criacao_pasta.criar_pastas([2], dry_run=True)["ok"] is True)
        falso.raiz = tmp / "nao_ligada" / "ARQUIVO VIRTUAL"
        r = criacao_pasta.criar_pastas([5], dry_run=False)
        confere("raiz que nao existe: mesmo aviso, sem mandar configurar arquivo",
                r["ok"] is False and "Nenhuma pasta" in r["erro"] and "config.json" not in r["erro"], r)

        class _Fora:                                                 # a ligacao caida: o is_dir estoura
            def __init__(self, erro):
                self.erro = erro

            def is_dir(self):
                raise self.erro

        for nome, erro in (("pasta fechada", PermissionError(13, "Permission denied")),
                           ("montagem morta", OSError(107, "Transport endpoint is not connected"))):
            for simular in (False, True):
                _criadas.clear()
                falso.raiz = _Fora(erro)
                r = criacao_pasta.criar_pastas([6], dry_run=simular)
                confere(f"{nome}{' (simulacao)' if simular else ''}: aviso em vez de erro interno",
                        r["ok"] is False and "Nenhuma pasta" in r["erro"] and not _criadas, r)
        falso.raiz = raiz_vazia
        _criadas.clear()
        falso.raiz = raiz_av
        r = criacao_pasta.criar_pastas([3], dry_run=False)
        confere("raiz com cara de arquivo: cria", r["ok"] is True and _criadas == [3], r)
        falso.raiz, celula.ATIVA = raiz_vazia, False
        _criadas.clear()
        r = criacao_pasta.criar_pastas([4], dry_run=False)
        confere("fora da celula nada muda", r["ok"] is True and _criadas == [4], r)
    finally:
        celula.ATIVA, criacao_pasta._cid = True, _cid_real

print("rota que grava:")
criacao_pasta.INTEGRACAO_OK, _antes = True, criacao_pasta.INTEGRACAO_OK
r = c.post("/api/criar-pastas", headers=OPER, json={"ids": "123", "executar_real": True})
criacao_pasta.INTEGRACAO_OK = _antes
confere("operador em criar-pastas real = 403 com motivo", r.status_code == 403 and "permiss" in r.text, r.text[:160])

print("registro:")
linhas = [json.loads(l) for l in app._REGISTRO_CELULA.read_text(encoding="utf-8").splitlines()]
ult = linhas[-1] if linhas else {}
confere("POST registrado com login, perfil e status",
        ult.get("login") == "ana.operadora" and ult.get("perfil") == "operador" and ult.get("status") == 403
        and ult.get("caminho") == "/api/criar-pastas", ult)
confere("registro sem corpo do pedido", all(set(l) == {"quando", "login", "perfil", "metodo", "caminho", "status"}
                                            for l in linhas))
confere("POST sem pessoa (401) tambem nao registra corpo", all("ids" not in json.dumps(l) for l in linhas))

print("fora da celula (a 8770 do escritorio):")
codigo = r"""
import os, sys
os.environ.pop("TRANSP_CELULA", None)
from fastapi.testclient import TestClient
import app, celula
c = TestClient(app.app)
celula.exigir_gravacao("x")
print(c.get("/api/celula/eu").status_code, c.get("/").status_code, c.get("/api/saude").status_code, celula.ATIVA)
"""
env = {k: v for k, v in os.environ.items() if k != "TRANSP_CELULA"}
out = subprocess.run([sys.executable, "-X", "utf8", "-c", codigo], cwd=Path(__file__).parent, env=env,
                     capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
ult_linha = (out.stdout.strip().splitlines() or [""])[-1]
confere("sem a variavel: /api/celula/eu 404, pagina 200 sem cabecalho, trava calada",
        ult_linha == "404 200 200 False", (ult_linha, out.stderr[-300:]))

print()
print("FALHAS: %d" % len(FALHAS) if FALHAS else "tudo ok")
sys.exit(1 if FALHAS else 0)

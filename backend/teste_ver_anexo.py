# -*- coding: utf-8 -*-
"""teste_ver_anexo.py - a rota que entrega um anexo em PDF para o painel de visualizacao. 2026-12-08.
OFFLINE: o pedido ao Dropbox e' imitado e a sessao fica numa pasta temporaria.

Rodar:  python teste_ver_anexo.py   (de dentro de backend/)
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import config

config.DATA_DIR = Path(tempfile.mkdtemp(prefix="transp_ver_"))   # antes de importar o app: nada vai para data/

import anexos  # noqa: E402
import app as servidor  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

PEDIDOS = []
FALHAS = []


class Resposta:
    def __init__(self, url, corpo):
        self.url, self.corpo = url, corpo

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def raise_for_status(self):
        pass

    def iter_content(self, n):
        for i in range(0, len(self.corpo), n):
            yield self.corpo[i:i + n]


def imitar(corpo=b"%PDF-1.4 ficticio", url_final="https://uc1.dl.dropboxusercontent.com/cd/x"):
    def get(url, **kw):
        PEDIDOS.append(url)
        return Resposta(url_final, corpo)
    anexos.requests.get = get


def confere(nome, ok):
    print(("  ok    " if ok else "  FALHA ") + nome)
    if not ok:
        FALHAS.append(nome)


def recusa(anexo):
    try:
        anexos.pdf_do_anexo(anexo)
    except anexos.AnexoNaoMostravel:
        return True
    return False


imitar()
for link in ("http://www.dropbox.com/s/a/x.pdf", "https://127.0.0.1:8770/api/status",
             "https://porteiro/x", "https://dropbox.com.exemplo.test/x", "https://naodropbox.com/x",
             "file:///etc/passwd", ""):
    confere(f"recusa o link {link!r} sem pedir nada", recusa({"linkDownload": link}) and not PEDIDOS)

bom = {"linkDownload": "https://www.dropbox.com/scl/fi/abc/doc.pdf?rlkey=k&dl=0", "nomeArquivo": "doc.pdf"}
confere("aceita o link do Dropbox", anexos.pdf_do_anexo(bom).startswith(b"%PDF"))
confere("pede o arquivo, nao a pagina (dl=1)", PEDIDOS[-1].endswith("dl=1") and "dl=0" not in PEDIDOS[-1])
imitar(url_final="https://exemplo.test/x")
confere("recusa quando o redirecionamento sai do Dropbox", recusa(bom))
imitar(corpo=b"<html>previa</html>")
confere("recusa o que nao e' PDF", recusa(bom))
imitar(corpo=b"%PDF" + b"0" * 200)
limite, anexos.VER_MAX_BYTES = anexos.VER_MAX_BYTES, 100
confere("recusa anexo grande demais", recusa(bom))
anexos.VER_MAX_BYTES = limite

sid = "abc123abc123"
servidor._sess_path(sid).write_text(json.dumps({"sid": sid, "anexos": {"100": [bom, {"linkDownload": "https://x.test/a"}]}}),
                                    encoding="utf-8")
cli = TestClient(servidor.app)
imitar()
r = cli.get(f"/api/sessao/{sid}/anexos/100/ver/0")
confere("rota devolve o PDF, sem cache", r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        and r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store")
confere("indice fora da lista = 404", cli.get(f"/api/sessao/{sid}/anexos/100/ver/2").status_code == 404)
confere("indice negativo = 404", cli.get(f"/api/sessao/{sid}/anexos/100/ver/-1").status_code == 404)
confere("processo sem anexo = 404", cli.get(f"/api/sessao/{sid}/anexos/999/ver/0").status_code == 404)
confere("link de fora = 415", cli.get(f"/api/sessao/{sid}/anexos/100/ver/1").status_code == 415)
confere("nada foi gravado em disco", not anexos.ANEXOS_DIR.exists())

print("\nTUDO OK" if not FALHAS else f"\n{len(FALHAS)} FALHA(S)")
sys.exit(1 if FALHAS else 0)

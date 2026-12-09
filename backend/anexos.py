"""Pipeline de anexos: baixa do Dropbox e consolida via Nucleo de divisao de PDF.

Os anexos do NEXTT nao trafegam pela API - sao links compartilhados do Dropbox
(linkDownload com rlkey). Baixamos direto (sem o Bearer NEXTT) e, opcionalmente,
consolidamos reusando capas.py do Nucleo (importado como biblioteca, sem subir o
Flask - integracao mais limpa segundo o spec).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

import requests

import config

# capas.py vive no Nucleo de divisao de PDF (reuso stateless, opera sobre bytes)
_NUCLEO_BACKEND = config.ROOT.parent / "Nucleo de divisão de PDF" / "backend"
if _NUCLEO_BACKEND.exists():
    sys.path.insert(0, str(_NUCLEO_BACKEND))

try:
    import capas  # type: ignore
    CAPAS_OK = True
except Exception:  # degraded mode: download funciona, consolidacao indisponivel
    capas = None  # type: ignore
    CAPAS_OK = False

ANEXOS_DIR = config.DATA_DIR / "sessions" / "anexos"


def normalizar_link(link: str) -> str:
    """linkDownload do Dropbox vem com sufixo duplicado '...&dl=0?dl=1'. Remove
    qualquer dl=0/dl=1 e garante um unico dl=1 (forca download, nao preview).
    Sem isso, um 'dl=0' residual faz o Dropbox devolver HTML em vez do binario."""
    if not link:
        return link
    link = re.sub(r"[?&]dl=\d", "", link)
    sep = "&" if "?" in link else "?"
    return f"{link}{sep}dl=1"


VER_MAX_BYTES = 60 * 1024 * 1024  # acima disso a tela nao mostra (o conteiner tem pouca memoria)
_DOMINIOS_VER = ("dropbox.com", "dropboxusercontent.com")


class AnexoNaoMostravel(Exception):
    pass


def _link_do_dropbox(url: str) -> bool:
    u = urlsplit(url or "")
    h = (u.hostname or "").lower()
    return u.scheme == "https" and any(h == d or h.endswith("." + d) for d in _DOMINIOS_VER)


def pdf_do_anexo(anexo: dict, timeout: int = 60) -> bytes:
    """Bytes de UM anexo, para a visualizacao na tela. Nao grava em disco.

    Como o conteudo volta para o navegador, so aceita link https do Dropbox (o que o
    NEXTT entrega) e so devolve se for PDF: a sessao e' um arquivo editavel e um link
    trocado nao pode virar leitura de um endereco interno.
    """
    url = normalizar_link(anexo.get("linkDownload") or anexo.get("linkView") or "")
    if not _link_do_dropbox(url):
        raise AnexoNaoMostravel("este anexo não tem um link do Dropbox")
    partes, total = [], 0
    with requests.get(url, timeout=timeout, stream=True) as r:
        if not _link_do_dropbox(r.url):
            raise AnexoNaoMostravel("o link do anexo saiu do Dropbox")
        r.raise_for_status()
        for pedaco in r.iter_content(64 * 1024):
            total += len(pedaco)
            if total > VER_MAX_BYTES:
                raise AnexoNaoMostravel("anexo grande demais para mostrar aqui")
            partes.append(pedaco)
    conteudo = b"".join(partes)
    if not conteudo.startswith(b"%PDF"):
        raise AnexoNaoMostravel("este anexo não é um PDF")
    return conteudo


def baixar_anexos(anexos: list[dict], proc_id: int, timeout: int = 120) -> list[dict]:
    """Baixa os anexos de um processo. Retorna [{nomeArquivo, path, ext, ok, erro}]."""
    dest = ANEXOS_DIR / str(proc_id)
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for a in anexos:
        nome = a.get("nomeArquivo") or a.get("nomeAleatorio") or f"anexo_{a.get('id')}"
        ext = (a.get("extensaoArquivo") or Path(nome).suffix.lstrip(".")).upper()
        rec = {"nomeArquivo": nome, "ext": ext, "path": None, "ok": False, "erro": None}
        try:
            url = normalizar_link(a.get("linkDownload") or a.get("linkView") or "")
            r = requests.get(url, timeout=timeout)
            r.raise_for_status()
            conteudo = r.content
            # se for PDF mas vier HTML (link dl=0 residual), nao marca ok
            if ext == "PDF" and not conteudo.startswith(b"%PDF"):
                rec["erro"] = "conteudo nao e PDF (provavel preview HTML do Dropbox)"
            else:
                p = dest / nome
                p.write_bytes(conteudo)
                rec["path"] = str(p)
                rec["ok"] = True
        except Exception as e:  # nao derruba o lote por 1 anexo (P3 degraded)
            rec["erro"] = str(e)
        out.append(rec)
    return out


def consolidar_pdfs(arquivos: list[dict], proc_id: int,
                   com_capa: bool = True, indice: bool = True) -> dict:
    """Consolida os PDFs baixados num unico PDF com capas DOC. XX + marcadores.

    Usa capas.py do Nucleo. DOCX/imagens sao ignorados aqui (o web app do Nucleo
    nao converte; conversao DOCX->PDF e lacuna conhecida - ver README). Retorna
    {ok, path, ignorados, erro}.
    """
    if not CAPAS_OK:
        return {"ok": False, "erro": "capas.py indisponivel (Nucleo de PDF nao encontrado/deps faltando)",
                "path": None, "ignorados": [a["nomeArquivo"] for a in arquivos]}

    pdfs = [a for a in arquivos if a.get("ok") and (a.get("ext") == "PDF")]
    ignorados = [a["nomeArquivo"] for a in arquivos if a not in pdfs]
    if not pdfs:
        return {"ok": False, "erro": "nenhum PDF para consolidar", "path": None, "ignorados": ignorados}

    try:
        partes_bytes: list[bytes] = []
        docs_relacao = []
        marca_idx = []  # (titulo, indice_da_parte_onde_o_marcador_aponta)
        for ordem, a in enumerate(pdfs, start=1):
            conteudo = Path(a["path"]).read_bytes()
            nome = a["nomeArquivo"]
            idx = len(partes_bytes)  # capa (ou conteudo, se sem capa)
            if com_capa:
                partes_bytes.append(capas.criar_capa_bytes(nome, ordem))
            partes_bytes.append(conteudo)
            marca_idx.append((f"DOC. {ordem:02d} - {nome}", idx))
            docs_relacao.append({"name": nome})  # capas.gerar_relacao_txt le doc['name']

        # uma unica mesclagem; contagens[i] = n_paginas da parte i
        merged, contagens = capas.merge_pdfs(partes_bytes)
        # pagina inicial de cada parte = soma das contagens anteriores
        offsets, acc = [], 0
        for c in contagens:
            offsets.append(acc)
            acc += c
        # add_bookmarks espera dicts {titulo, pagina} (nao tuplas)
        marcadores = [{"titulo": tit, "pagina": offsets[i]} for tit, i in marca_idx]
        merged = capas.add_bookmarks(merged, marcadores)

        out_dir = ANEXOS_DIR / str(proc_id)
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{proc_id}_anexos_consolidado.pdf"
        out.write_bytes(merged)

        # relacao de documentos (.txt para colar na peticao)
        try:
            rel = capas.gerar_relacao_txt(docs_relacao)
            (out_dir / f"{proc_id}_relacao_documentos.txt").write_text(rel, encoding="utf-8")
        except Exception:
            pass

        return {"ok": True, "path": str(out), "ignorados": ignorados, "erro": None}
    except Exception as e:
        return {"ok": False, "erro": str(e), "path": None, "ignorados": ignorados}

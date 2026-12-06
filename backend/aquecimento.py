"""backend/aquecimento.py - paga o custo de primeira chamada no ARRANQUE, nao no
primeiro documento do usuario.

ENTRADA : nada (roda no startup do servidor)
PROCESSO: importa e EXERCITA cada peca cara uma vez, numa imagem sintetica minima
SAIDA   : nada visivel - o efeito e' o proximo documento nao pagar a inicializacao
TELEMETRIA: estado() devolve o que aqueceu, quanto custou e o que falhou
FALLBACK (P3): peca que nao aquece nao derruba nada - ela so volta a ser cara na
               primeira vez que for usada de verdade, que e' o comportamento de hoje
IDEMPOTENTE: rodar de novo nao repete o trabalho (_ESTADO["feito"])

POR QUE ISTO EXISTE (medido em 2026-08-19, nesta maquina)

    CNH (foto)          texto 268.6s   IA 284.4s   TOTAL 553.1s   <- primeiro documento
    identidade (foto)   texto   9.2s   IA   9.3s   TOTAL  18.5s   <- segundo

Mesmo tipo de documento, mesmo processo, 29x de diferenca. Nao e' o documento: e' o
import de pdfplumber/pypdfium2/PIL, a inicializacao do Tesseract e o handshake TLS da
API. Tudo isso e' pago UMA VEZ por processo - e hoje quem paga e' o primeiro cliente
que manda um documento pelo chat.

NAO e' pre-processamento de documento, nem cache de resultado: e' so tirar da frente do
usuario um custo que o processo ia pagar de qualquer jeito.
"""
from __future__ import annotations

import io
import threading
import time

_ESTADO: dict = {"feito": False, "rodando": False, "etapas": [], "segundos": 0.0}
_TRAVA = threading.Lock()


def _imagem_minima() -> bytes:
    """PNG 8x8 branco, montado em memoria. Serve para EXERCITAR o caminho, nao para ler.

    Aquecer so importando o modulo nao basta: a primeira chamada real do Tesseract carrega
    o tessdata do idioma, que e' o pedaco caro. Precisa de uma imagem - e a menor possivel.
    """
    from PIL import Image
    buf = io.BytesIO()
    Image.new("L", (8, 8), 255).save(buf, format="PNG")
    return buf.getvalue()


def _etapa(nome: str, fn) -> None:
    t0 = time.monotonic()
    try:
        fn()
        _ESTADO["etapas"].append({"etapa": nome, "s": round(time.monotonic() - t0, 1),
                                  "ok": True})
    except Exception as e:
        # P3: peca que nao aquece nao para o servidor. Ela so volta a ser cara na
        # primeira leitura real - exatamente o que acontecia antes deste modulo.
        _ESTADO["etapas"].append({"etapa": nome, "s": round(time.monotonic() - t0, 1),
                                  "ok": False, "erro": str(e)[:120]})


def _aquecer_pillow() -> None:
    from PIL import Image, ImageOps  # noqa: F401
    _imagem_minima()


def _aquecer_pdf() -> None:
    """pdfplumber e pypdfium2 sao os dois caminhos de PDF; os dois importam pesado."""
    import pdfplumber  # noqa: F401
    import pypdfium2  # noqa: F401


def _aquecer_tesseract() -> None:
    """Roda um OCR de VERDADE na imagem minima.

    E' aqui que mora a maior parte do custo: o Tesseract carrega o por.traineddata na
    primeira chamada. Importar pytesseract nao dispara isso - so a chamada dispara.

    O ambiente e' montado igual ao de docs_texto._ocr_paginas, e nao "parecido": PATH com
    as DLLs e TESSDATA_PREFIX (nunca --tessdata-dir; ver o comentario la sobre caminho com
    espaco). Aquecer com ambiente diferente do de producao aquece o caminho errado - e
    pior, esconderia aqui um erro que so apareceria no documento do cliente.
    """
    import os
    import docs_texto
    from PIL import Image
    cmd = docs_texto._tesseract_cmd()
    if not cmd:
        raise RuntimeError("tesseract nao encontrado")
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd = cmd
    os.environ["PATH"] = docs_texto._path_com_dlls()
    td = docs_texto._tessdata_dir()
    if td:
        os.environ["TESSDATA_PREFIX"] = td
    img = Image.open(io.BytesIO(_imagem_minima()))
    pytesseract.image_to_string(img, lang="por")


def _aquecer_docx() -> None:
    import docx  # noqa: F401


def _aquecer_ia() -> None:
    """Importa o SDK e ABRE a conexao - sem gastar token.

    O `models.list()` e' uma chamada barata que nao consome token de geracao e paga o
    DNS + TLS + import do SDK, que e' o que custa. Se a chave nao estiver configurada,
    a etapa falha e o P3 cuida.
    """
    import extracao_ia
    if not extracao_ia._api_key():
        raise RuntimeError("sem chave de IA configurada")
    import anthropic
    cli = anthropic.Anthropic(api_key=extracao_ia._api_key())
    cli.models.list(limit=1)


ETAPAS = (("pillow", _aquecer_pillow), ("pdf", _aquecer_pdf),
          ("tesseract", _aquecer_tesseract), ("docx", _aquecer_docx),
          ("ia", _aquecer_ia))


def aquecer() -> dict:
    """Sincrono. Use iniciar_em_segundo_plano() no startup do servidor."""
    with _TRAVA:
        if _ESTADO["feito"] or _ESTADO["rodando"]:
            return dict(_ESTADO)
        _ESTADO["rodando"] = True
    t0 = time.monotonic()
    for nome, fn in ETAPAS:
        _etapa(nome, fn)
    _ESTADO["segundos"] = round(time.monotonic() - t0, 1)
    _ESTADO["rodando"] = False
    _ESTADO["feito"] = True
    print("[aquecimento] {}s - {}".format(
        _ESTADO["segundos"],
        ", ".join("{}={}s{}".format(e["etapa"], e["s"], "" if e["ok"] else " FALHOU")
                  for e in _ESTADO["etapas"])), flush=True)
    return dict(_ESTADO)


def iniciar_em_segundo_plano() -> None:
    """Thread daemon: o servidor comeca a atender enquanto isto roda.

    UMA thread, sequencial. Paralelizar as etapas nao ajudaria - o gargalo e' disco, e o
    LEXIS ja tem ERR-018 registrando que 4 threads de cache derrubaram o servidor por OOM.
    """
    if _ESTADO["feito"] or _ESTADO["rodando"]:
        return
    threading.Thread(target=aquecer, daemon=True, name="aquecimento").start()


def estado() -> dict:
    return dict(_ESTADO)

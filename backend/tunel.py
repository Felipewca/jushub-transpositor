"""backend/tunel.py - sobe o tunel e mantem a url_publica sempre certa.

ENTRADA : nada (le o binario do cloudflared em storage/cache)
PROCESSO: sobe o tunel rapido, espera a URL aparecer no log, grava em mensageria.json
SAIDA   : config/mensageria.json com url_publica atualizada
TELEMETRIA: estado() diz se ha' tunel, qual a URL e ha' quanto tempo
FALLBACK (P3): sem cloudflared, ou tunel que nao sobe -> mantem a url_publica que ja
               estava la'. O canal continua funcionando; so o link fica limitado a' rede.
IDEMPOTENTE: tunel ja de pe -> nao sobe outro, so confere a URL

O PROBLEMA QUE ELE RESOLVE

O link que o bot manda no chat precisa abrir no computador de quem recebeu. Ja falhou de
duas formas em 2026-08-19/20:

  127.0.0.1        so abre nesta maquina - o colega clica e nao acontece nada
  192.168.18.108   abre na rede do escritorio, e some quando o DHCP troca o IP

O tunel resolve as duas: URL publica, funciona de fora, e nao depende de IP nenhum.

O PRECO DO TUNEL RAPIDO

Ele troca de URL a cada reinicio do cloudflared. Sem automacao, isso vira uma tarefa
manual que ninguem lembra de fazer - e o sintoma e' o link quebrado no chat do cliente,
descoberto tarde. Por isso este modulo grava a URL nova na config sozinho.

URL FIXA de verdade exige dominio na conta Cloudflare (tunel nomeado, ver TUNEL.ps1).
Enquanto nao houver, o automatico e' o mais proximo disso.
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path

import config

CLOUDFLARED = (config.ROOT.parent.parent.parent / "storage" / "cache" /
               "cloudflared" / "cloudflared.exe")
LOG_ERR = config.DATA_DIR / "tunel.err"
LOG_OUT = config.DATA_DIR / "tunel.out"
CFG = config.ROOT / "config" / "mensageria.json"

_RX_URL = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
SEGUNDOS_PARA_URL = 40

_ESTADO: dict = {"url": "", "desde": 0.0, "erro": ""}


def url_do_log() -> str:
    """A URL que o cloudflared imprimiu. Ele escreve em stderr, nao em stdout."""
    for arq in (LOG_ERR, LOG_OUT):
        try:
            txt = arq.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        achados = _RX_URL.findall(txt)
        if achados:
            return achados[-1]        # a ultima: se subiu de novo, e' a atual
    return ""


def _rodando() -> bool:
    try:
        r = subprocess.run(["tasklist", "/FI", "IMAGENAME eq cloudflared.exe"],
                           capture_output=True, text=True, timeout=20)
        return "cloudflared.exe" in (r.stdout or "")
    except Exception:
        return False


def gravar_url(url: str) -> bool:
    """Grava a URL na config. So mexe se mudou - reescrever igual so suja o arquivo."""
    if not url:
        return False
    try:
        c = json.loads(CFG.read_text(encoding="utf-8"))
    except Exception as e:
        _ESTADO["erro"] = "nao li mensageria.json: {}".format(e)
        return False
    if c.get("url_publica") == url:
        return False
    c["url_publica"] = url
    CFG.write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
    print("[tunel] url_publica atualizada: {}".format(url), flush=True)
    return True


def subir(esperar: int = SEGUNDOS_PARA_URL) -> dict:
    """Sobe o tunel se nao houver um, e sincroniza a url_publica."""
    if not CLOUDFLARED.exists():
        _ESTADO["erro"] = "cloudflared nao encontrado em {}".format(CLOUDFLARED)
        print("[tunel] {} - o link no chat vai continuar apontando para a rede local"
              .format(_ESTADO["erro"]), flush=True)
        return dict(_ESTADO)

    if _rodando():
        # Ja de pe: so conferir se a config aponta para a URL que ele esta' servindo.
        url = url_do_log()
        if url:
            gravar_url(url)
            _ESTADO.update(url=url, erro="")
        return dict(_ESTADO)

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    # A saida VAI PARA ARQUIVO: e' de la' que a URL e' lida. O cloudflared escreve o
    # banner do tunel em stderr, e o --logfile so funciona ANTES do subcomando (medido
    # em 2026-08-20: com a flag depois, o arquivo nem e' criado).
    with open(LOG_OUT, "wb") as so, open(LOG_ERR, "wb") as se:
        subprocess.Popen([str(CLOUDFLARED), "tunnel", "--url",
                          "http://127.0.0.1:8770"],
                         stdout=so, stderr=se,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    limite = time.monotonic() + esperar
    while time.monotonic() < limite:
        url = url_do_log()
        if url:
            gravar_url(url)
            _ESTADO.update(url=url, desde=time.time(), erro="")
            return dict(_ESTADO)
        time.sleep(2)

    _ESTADO["erro"] = "tunel nao publicou URL em {}s".format(esperar)
    print("[tunel] {}".format(_ESTADO["erro"]), flush=True)
    return dict(_ESTADO)


def estado() -> dict:
    return dict(_ESTADO)


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    e = subir()
    print(json.dumps(e, ensure_ascii=False, indent=1))
    raise SystemExit(0 if e.get("url") else 1)

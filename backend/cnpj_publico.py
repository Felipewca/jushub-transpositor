# -*- coding: utf-8 -*-
"""backend/cnpj_publico.py - CNPJ -> nome (e endereco) numa base publica da Receita.

ENTRADA : CNPJ (com ou sem mascara)
PROCESSO: cache local -> BrasilAPI -> publica.cnpj.ws -> CNPJa -> ReceitaWS (cascata); base que
          devolve 429 entra em espera e a proxima e tentada
SAIDA   : {razao_social, nome_fantasia, situacao, endereco{...}, telefones, emails, fonte} ou
          {erro, ...}. Nunca levanta excecao de rede (P3).
TELEMETRIA: `fonte` (qual base respondeu, ou 'cache'), `bases_em_espera`, `tentativas`
IDEMPOTENTE: consulta so le; o cache grava a mesma chave por cima

POR QUE EXISTE
  Nenhuma fonte de processos filtra por CNPJ (nem o DJEN nem o DataJud). O CNPJ so serve pra
  descobrir DE QUEM e - e quem diz isso e a Receita. Este modulo faz a ponte CNPJ -> nome; a busca
  de processos continua sendo por nome da parte.

ORIGEM: porte enxuto de ACOMPANHAMENTO DE CONTRATOS/cnpj_api.py (mesmas 4 bases, mesma cascata,
  mesmos tempos de espera). NAO foi importado de la: aquele modulo depende do `config` e do cache
  SQLite do projeto de contratos, e `config` tem o MESMO NOME do config deste projeto - um
  importaria o outro. Aqui sai so o que a descoberta de processos usa (sem socios, CNAE, simples).

Capacidade (P6): BrasilAPI sem limite declarado; publica.cnpj.ws e ReceitaWS 3/min; CNPJa 5/min.
Cache de 30 dias: o mesmo CNPJ consultado 50 vezes no dia vira 1 chamada real.
Variaveis de ambiente opcionais: CNPJA_TOKEN, RECEITAWS_TOKEN, CNPJ_PROVIDERS (ordem em CSV).
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import requests

import config

log = logging.getLogger(__name__)

TIMEOUT_S = 15
CACHE_TTL_DIAS = 30
CACHE_ARQ = config.DATA_DIR / "cache" / "cnpj_publico.json"
_UA = {"User-Agent": "Transpositor NEXTT / consulta-cnpj"}

# Espera por base apos 429, calibrada pelo limite declarado de cada uma (igual ao projeto de contratos).
_ESPERA_S = {
    "brasilapi": int(os.getenv("BRASILAPI_COOLDOWN_S", "5")),
    "publica_cnpj": int(os.getenv("PUBLICACNPJ_COOLDOWN_S", "25")),
    "cnpja": int(os.getenv("CNPJA_COOLDOWN_S", "15")),
    "receitaws": int(os.getenv("RECEITAWS_COOLDOWN_S", "25")),
}
_EM_ESPERA: dict[str, float] = {}      # base -> instante em que volta a valer
_LOCK = threading.Lock()


def so_digitos(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def formatar(c14: str) -> str:
    c = so_digitos(c14)
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if len(c) == 14 else c


def cnpj_valido(v) -> bool:
    """Digitos verificadores do CNPJ. CNPJ com DV errado nao existe: nao vale gastar consulta."""
    c = so_digitos(v)
    if len(c) != 14 or len(set(c)) == 1:
        return False

    def dv(base: str) -> int:
        # pesos 5..2,9..2 para 12 digitos; 6..2,9..2 para 13
        seq = list(range(len(base) - 7, 1, -1)) + list(range(9, 1, -1))
        soma = sum(int(d) * p for d, p in zip(base, seq))
        r = soma % 11
        return 0 if r < 2 else 11 - r

    d1 = dv(c[:12])
    d2 = dv(c[:12] + str(d1))
    return c[12:] == f"{d1}{d2}"


def cpf_valido(v) -> bool:
    c = so_digitos(v)
    if len(c) != 11 or len(set(c)) == 1:
        return False
    for n in (9, 10):
        soma = sum(int(c[i]) * (n + 1 - i) for i in range(n))
        d = (soma * 10) % 11
        d = 0 if d == 10 else d
        if d != int(c[n]):
            return False
    return True


# ---- espera por base ------------------------------------------------------
def _em_espera(base: str) -> bool:
    return time.time() < _EM_ESPERA.get(base, 0)


def _por_em_espera(base: str, motivo: str, segundos: int | None = None) -> None:
    s = _ESPERA_S.get(base, 20) if segundos is None else segundos
    _EM_ESPERA[base] = time.time() + s
    log.warning("base de CNPJ %r em espera por %ds (%s)", base, s, motivo)


def resetar_esperas() -> None:
    _EM_ESPERA.clear()


# ---- cache ----------------------------------------------------------------
def _cache_ler() -> dict:
    try:
        return json.loads(CACHE_ARQ.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _cache_get(c14: str) -> dict | None:
    reg = _cache_ler().get(c14)
    if not reg:
        return None
    try:
        if datetime.utcnow() - datetime.fromisoformat(reg["consultado_em"]) > timedelta(days=CACHE_TTL_DIAS):
            return None
        d = dict(reg["dados"])
    except Exception:
        return None
    d["fonte_original"] = d.get("fonte")
    d["fonte"] = "cache"
    return d


def _cache_put(c14: str, dados: dict) -> None:
    """Escrita atomica sob trava. Falha de disco nao derruba a consulta (P3)."""
    try:
        with _LOCK:
            todo = _cache_ler()
            todo[c14] = {"consultado_em": datetime.utcnow().isoformat(timespec="seconds"), "dados": dados}
            CACHE_ARQ.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_ARQ.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(todo, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, CACHE_ARQ)
    except Exception as e:  # noqa: BLE001
        log.warning("cache de CNPJ nao gravado: %s", e)


# ---- as quatro bases ------------------------------------------------------
def _base(c14: str, fonte: str, razao: str, fantasia: str, situacao: str, end: dict,
          tels: list, emails: list) -> dict:
    return {
        "cnpj": formatar(c14), "cnpj_limpo": c14,
        "razao_social": (razao or "").strip(), "nome_fantasia": (fantasia or "").strip(),
        "situacao": (situacao or "").upper(),
        "endereco": {k: (end.get(k) or "") for k in
                     ("logradouro", "numero", "bairro", "municipio", "uf", "cep")},
        "telefones": [t for t in tels if t], "emails": [e for e in emails if e],
        "fonte": fonte, "consultado_em": datetime.utcnow().isoformat(timespec="seconds"),
    }


def _get(base: str, url: str, headers: dict | None = None):
    """GET com o tratamento comum: 429 poe a base em espera, 404 e 'nao existe', outro erro e transitorio.
    Devolve (resposta|None, estado) com estado 'ok' | 'nao_encontrado' | 'falhou'."""
    try:
        r = requests.get(url, timeout=TIMEOUT_S, headers={**_UA, **(headers or {})})
    except Exception as e:  # noqa: BLE001
        log.warning("%s: %s", base, e)
        return None, "falhou"
    if r.status_code == 429:
        _por_em_espera(base, "429")
        return r, "falhou"
    if r.status_code == 404:
        return r, "nao_encontrado"
    return (r, "ok") if r.status_code == 200 else (r, "falhou")


def _brasilapi(c14: str):
    r, est = _get("brasilapi", f"https://brasilapi.com.br/api/cnpj/v1/{c14}")
    if est != "ok":
        return {"_nao_encontrado": True} if est == "nao_encontrado" else None
    d = r.json()
    return _base(c14, "brasilapi", d.get("razao_social"), d.get("nome_fantasia"),
                 d.get("descricao_situacao_cadastral"),
                 {"logradouro": d.get("logradouro"), "numero": d.get("numero"), "bairro": d.get("bairro"),
                  "municipio": d.get("municipio"), "uf": d.get("uf"), "cep": d.get("cep")},
                 [d.get("ddd_telefone_1"), d.get("ddd_telefone_2")], [d.get("email")])


def _publica_cnpj(c14: str):
    r, est = _get("publica_cnpj", f"https://publica.cnpj.ws/cnpj/{c14}")
    if est != "ok":
        if r is not None and r.status_code == 429:
            # o corpo diz quando libera (GMT-3); usa isso em vez do tempo fixo
            try:
                txt = str(r.json().get("detahes") or r.json().get("detalhes") or "")
                m = re.search(r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})", txt)
                if m:
                    libera = datetime.fromisoformat(m.group(1).replace(" ", "T"))
                    delta = (libera - datetime.utcnow().replace(microsecond=0)).total_seconds() + 3 * 3600
                    if 0 < delta < 600:
                        _por_em_espera("publica_cnpj", "429 com hora de liberacao", int(delta) + 2)
            except Exception:
                pass
        return {"_nao_encontrado": True} if est == "nao_encontrado" else None
    d = r.json()
    e = d.get("estabelecimento") or {}
    return _base(c14, "publica_cnpj", d.get("razao_social"), e.get("nome_fantasia"),
                 e.get("situacao_cadastral"),
                 {"logradouro": f"{e.get('tipo_logradouro') or ''} {e.get('logradouro') or ''}".strip(),
                  "numero": e.get("numero"), "bairro": e.get("bairro"),
                  "municipio": (e.get("cidade") or {}).get("nome"),
                  "uf": (e.get("estado") or {}).get("sigla"), "cep": e.get("cep")},
                 [f"({e.get('ddd1')}) {e.get('telefone1')}" if e.get("telefone1") else None],
                 [e.get("email")])


def _cnpja(c14: str):
    tok = os.getenv("CNPJA_TOKEN", "").strip()
    r, est = _get("cnpja", f"https://open.cnpja.com/office/{c14}", {"Authorization": tok} if tok else None)
    if est != "ok":
        return {"_nao_encontrado": True} if est == "nao_encontrado" else None
    d = r.json()
    emp, ad = d.get("company") or {}, d.get("address") or {}
    cid, uf = ad.get("city"), ad.get("state")
    return _base(c14, "cnpja", emp.get("name"), d.get("alias"), (d.get("status") or {}).get("text"),
                 {"logradouro": ad.get("street"), "numero": ad.get("number"), "bairro": ad.get("district"),
                  "municipio": cid.get("name") if isinstance(cid, dict) else cid,
                  "uf": uf.get("name") if isinstance(uf, dict) else uf, "cep": ad.get("zip")},
                 [p.get("number") for p in (d.get("phones") or [])],
                 [x.get("address") for x in (d.get("emails") or [])])


def _receitaws(c14: str):
    tok = os.getenv("RECEITAWS_TOKEN", "").strip()
    r, est = _get("receitaws", f"https://www.receitaws.com.br/v1/cnpj/{c14}",
                  {"Authorization": f"Bearer {tok}"} if tok else None)
    if est != "ok":
        return None
    d = r.json()
    if d.get("status") == "ERROR":
        if "muitas" in (d.get("message") or "").lower():
            _por_em_espera("receitaws", "muitas requisicoes")
        return None
    return _base(c14, "receitaws", d.get("nome"), d.get("fantasia"), d.get("situacao"),
                 {k: d.get(k) for k in ("logradouro", "numero", "bairro", "municipio", "uf", "cep")},
                 [d.get("telefone")], [d.get("email")])


_BASES = {"brasilapi": _brasilapi, "publica_cnpj": _publica_cnpj, "cnpja": _cnpja, "receitaws": _receitaws}
_ORDEM_PADRAO = "brasilapi,publica_cnpj,cnpja,receitaws"


def _ordem() -> list[str]:
    nomes = [n.strip().lower() for n in os.getenv("CNPJ_PROVIDERS", _ORDEM_PADRAO).split(",")]
    return [n for n in nomes if n in _BASES]


def consultar(cnpj, ignorar_cache: bool = False) -> dict:
    """CNPJ -> dados da Receita. Sempre devolve dict; falha vem em 'erro' (nunca excecao de rede)."""
    c14 = so_digitos(cnpj)
    if len(c14) != 14:
        return {"erro": "CNPJ deve ter 14 digitos", "cnpj_recebido": str(cnpj)}
    if not cnpj_valido(c14):
        return {"erro": "CNPJ invalido (digito verificador nao confere)", "cnpj": formatar(c14),
                "cnpj_limpo": c14}
    if not ignorar_cache:
        c = _cache_get(c14)
        if c:
            return c
    em_espera, tentativas = [], []
    for nome in _ordem():
        if _em_espera(nome):
            em_espera.append(nome)
            continue
        tentativas.append(nome)
        d = _BASES[nome](c14)
        if d is None:
            continue                      # erro transitorio: tenta a proxima
        if d.get("_nao_encontrado"):
            return {"erro": "CNPJ nao encontrado na Receita Federal", "cnpj": formatar(c14),
                    "cnpj_limpo": c14, "tentativas": tentativas}
        _cache_put(c14, d)
        return d
    return {"erro": "Nenhuma base de CNPJ respondeu agora (indisponiveis ou em espera por limite de consultas). "
                    "Tente de novo em instantes ou busque pelo nome.",
            "cnpj": formatar(c14), "cnpj_limpo": c14,
            "bases_em_espera": em_espera, "tentativas": tentativas}

# -*- coding: utf-8 -*-
"""backend/transpostos.py - registro de quais processos da ORIGEM ja foram gravados em qual DESTINO.

ENTRADA : (origem, destino, ids de processo da origem) a cada lote de processos gravado
PROCESSO: guarda em data/transpostos.json; na conferencia, marca como "ja existe" quem esta no registro
SAIDA   : o import PULA esses processos (mesmo filtro `_ja_existe` dos clientes/partes)
TELEMETRIA: quantos foram marcados por este registro (campo 'por': 'registro')
FALLBACK (P3): arquivo ausente/invalido -> registro vazio; nunca impede a transposicao
IDEMPOTENTE: registrar() de novo o mesmo id nao muda nada

POR QUE EXISTE (2026-11-16)
  A conferencia de duplicata usa o CNJ. Processo recem-autuado ainda NAO tem CNJ (os 15 da simulacao
  rrodrigues -> apresentacao: todos sem CNJ), entao nao ha por onde o destino dizer "ja tenho".
  Rodar a mesma transposicao duas vezes criaria tudo em dobro. O registro cobre esse buraco para o
  que ESTA ferramenta gravou. Nao cobre o que alguem criou a mao no destino: la so o CNJ resolve.
"""
from __future__ import annotations

import json
import time

import config

ARQ = config.DATA_DIR / "transpostos.json"


def _ler() -> dict:
    try:
        d = json.loads(ARQ.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _chave(origem: str, destino: str) -> str:
    return "%s>%s" % (origem, destino)


def registrar(origem: str, destino: str, proc_ids, sid: str = "") -> int:
    """Anota os ids de processo da origem recem-gravados no destino. Devolve quantos eram novos."""
    d = _ler()
    sec = d.setdefault(_chave(origem, destino), {})
    quando = time.strftime("%Y-%m-%d %H:%M")
    novos = 0
    for pid in proc_ids:
        k = str(pid)
        if k and k not in sec:
            sec[k] = {"sid": sid, "quando": quando}
            novos += 1
    if novos:
        tmp = ARQ.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(ARQ)
    return novos


def ja_gravados(origem: str, destino: str) -> dict:
    return _ler().get(_chave(origem, destino)) or {}


def proc_origem_por_linha(sessao: dict) -> dict:
    """{Id da linha do plano -> id do processo na origem}, pelo consolidado."""
    return {str((c.get("processo") or {}).get("Id")): c.get("proc_id") for c in (sessao.get("consolidado") or [])}


def completar_conferencia(sessao: dict, cnjs: dict) -> int:
    """Nas linhas SEM CNJ (nao da para perguntar ao destino), usa o registro. Muda `cnjs` no lugar."""
    reg = ja_gravados(sessao.get("origem") or "", sessao.get("destino") or "")
    if not reg:
        return 0
    por_linha = proc_origem_por_linha(sessao)
    n = 0
    for rid, v in list(cnjs.items()):
        if not v.get("sem_cnj"):
            continue
        pid = por_linha.get(rid)
        if pid is not None and str(pid) in reg:
            cnjs[rid] = {"existe": True, "id_destino": None, "por": "registro",
                         "quando": reg[str(pid)].get("quando")}
            n += 1
    return n

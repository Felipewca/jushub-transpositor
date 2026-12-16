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


def registrar(origem: str, destino: str, proc_ids, sid: str = "", id_destino=None) -> int:
    """Anota os ids de processo da origem recem-gravados no destino. Devolve quantos eram novos. `id_destino` so' vem
    quando se grava UM processo e o NEXTT disse o numero dele (Gravar direto): e' o que permite completa-lo depois."""
    d = _ler()
    sec = d.setdefault(_chave(origem, destino), {})
    quando = time.strftime("%Y-%m-%d %H:%M")
    novos = 0
    for pid in proc_ids:
        k = str(pid)
        if k and k not in sec:
            sec[k] = {"sid": sid, "quando": quando, "t": time.time()}
            if id_destino is not None:
                sec[k]["id_destino"] = str(id_destino)
            novos += 1
    if novos:
        tmp = ARQ.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        tmp.replace(ARQ)
    return novos


def estavel(origem: str) -> bool:
    """O id de processo desta origem identifica o processo? So' nas contas do NEXTT. Na autuacao por documento o
    proc_id e' sempre 1 e no Diario e' a posicao na busca: usar esses ids entre sessoes juntaria processos de pessoas
    diferentes."""
    return origem in config.TENANTS


def gravado_por_outra(origem: str, destino: str, proc_ids, sid: str, depois_de: float) -> dict | None:
    """{sid, quando} se OUTRA sessao gravou algum destes processos depois de `depois_de` (a ultima conferencia desta):
    o que esta sessao sabe do destino ficou velho."""
    if not estavel(origem):
        return None
    sec = ja_gravados(origem, destino)
    for pid in proc_ids:
        e = sec.get(str(pid))
        if e and e.get("sid") != sid and (e.get("t") or 0) > depois_de:
            return e
    return None


# ---- envios em aberto: o pedido saiu e ainda nao se sabe se gravou. Vale para TODAS as sessoes, porque a marca da
# linha so' trava a sessao em que o envio aconteceu, e buscar o mesmo processo de novo abre outra.
def _arq_envios():
    return ARQ.with_name(ARQ.stem + "_envios.json")


def _ler_envios() -> dict:
    try:
        d = json.loads(_arq_envios().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _salvar_envios(d: dict) -> None:
    alvo = _arq_envios()
    tmp = alvo.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(alvo)


def envio_de_outra(origem: str, destino: str, proc_ids, sid: str) -> dict | None:
    """{sid, quando} do primeiro envio em aberto de outra sessao para algum destes processos; None se nao ha'."""
    if not estavel(origem):
        return None
    sec = _ler_envios().get(_chave(origem, destino)) or {}
    for pid in proc_ids:
        e = sec.get(str(pid))
        if e and e.get("sid") != sid:
            return e
    return None


def abrir_envio(origem: str, destino: str, proc_ids, sid: str) -> None:
    ks = [str(p) for p in proc_ids if p is not None]
    if not ks or not estavel(origem):
        return
    d = _ler_envios()
    sec = d.setdefault(_chave(origem, destino), {})
    for k in ks:
        sec[k] = {"sid": sid, "quando": time.strftime("%d/%m %H:%M")}
    _salvar_envios(d)


def fechar_envio(origem: str, destino: str, proc_ids, sid: str) -> None:
    """O envio desta sessao teve desfecho (gravou, nao gravou, ou uma pessoa decidiu)."""
    d = _ler_envios()
    sec = d.get(_chave(origem, destino)) or {}
    ks = [str(p) for p in proc_ids if p is not None and (sec.get(str(p)) or {}).get("sid") == sid]
    for k in ks:
        sec.pop(k)
    if ks:
        _salvar_envios(d)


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
            cnjs[rid] = {"existe": True, "id_destino": reg[str(pid)].get("id_destino") if estavel(sessao.get("origem") or "") else None, "por": "registro",
                         "quando": reg[str(pid)].get("quando")}
            n += 1
    return n

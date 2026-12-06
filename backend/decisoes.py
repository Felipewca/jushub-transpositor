"""Ledger de DECISOES humanas de vocabulario (origem -> destino).

Separado do vocabulario_map.json (base curada pelo dev). O reconciliar consulta
as DECISOES PRIMEIRO (decisao humana vence). Cada decisao guarda metadados
(quando/nota) para auditoria e para a aba "Decisoes" gerir (manter/alterar/remover).

Acoes:
  - 'mapear'     -> usa 'destino' (casa com um termo existente no destino; evita duplicata)
  - 'criar_novo' -> aceita criar o termo no destino e PARA de avisar (decisao registrada)
  - 'ignorar'    -> grava o campo em branco no destino

Escrita atomica (tmp + replace). Degraded: arquivo ausente/corrompido -> {} (P3).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import config

_DIR = Path(__file__).resolve().parent.parent / "config"
_PATH = _DIR / "decisoes_vocabulario.json"        # destino nativo (rrodrigues)


def _path(destino: str | None = None) -> Path:
    """Uma regra "este termo da origem = aquele termo do destino" so vale para UM destino:
    a vara que existe no rrodrigues pode nao existir no seeaconce. Por isso cada destino
    tem o proprio arquivo; o nativo continua sendo o de sempre."""
    if config.destino_nativo(destino):
        return _PATH
    seguro = "".join(c for c in str(destino) if c.isalnum() or c in "_-")
    return _DIR / ("decisoes_vocabulario__%s.json" % seguro)

ACOES = ("mapear", "criar_novo", "ignorar")


def _chave(dimensao: str, termo: str) -> str:
    return f"{(dimensao or '').strip()}::{(termo or '').strip()}"


def _load(destino: str | None = None) -> dict:
    p = _path(destino)
    if not p.exists():
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (ValueError, OSError):
        return {}


def _save(data: dict, destino: str | None = None) -> None:
    p = _path(destino)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def listar(ambiente: str | None = None) -> list[dict]:
    """Todas as decisoes DO DESTINO, ordenadas por dimensao+termo."""
    return sorted(_load(ambiente).values(), key=lambda d: (d.get("dimensao", ""), d.get("termo", "")))


def salvar(dimensao: str, termo: str, acao: str, destino: str | None = None,
           nota: str | None = None, ambiente: str | None = None) -> dict:
    # `destino` e' o TERMO do destino (nome historico do campo); `ambiente` e' QUAL destino.
    dimensao = (dimensao or "").strip()
    termo = (termo or "").strip()
    if not dimensao or not termo:
        raise ValueError("dimensao e termo sao obrigatorios")
    if acao not in ACOES:
        raise ValueError(f"acao invalida (use {ACOES})")
    if acao == "mapear" and not (destino or "").strip():
        raise ValueError("acao 'mapear' exige 'destino'")
    data = _load(ambiente)
    reg = {
        "dimensao": dimensao,
        "termo": termo,
        "acao": acao,
        "destino": (destino or "").strip() if acao == "mapear" else "",
        "nota": (nota or "").strip(),
        "quando": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    data[_chave(dimensao, termo)] = reg
    _save(data, ambiente)
    return reg


def remover(dimensao: str, termo: str, ambiente: str | None = None) -> bool:
    data = _load(ambiente)
    k = _chave(dimensao, termo)
    if k in data:
        del data[k]
        _save(data, ambiente)
        return True
    return False


def como_mapa(ambiente: str | None = None) -> dict:
    """{dimensao: {termo: destino|''}} para o reconciliar.

    Inclui 'mapear' (-> destino) e 'ignorar' (-> ''). 'criar_novo' fica de fora
    (passa o termo adiante = sera criado no destino), mas continua 'decidido'.
    """
    out: dict = {}
    for d in _load(ambiente).values():
        if d.get("acao") == "mapear":
            out.setdefault(d["dimensao"], {})[d["termo"]] = d.get("destino", "")
        elif d.get("acao") == "ignorar":
            out.setdefault(d["dimensao"], {})[d["termo"]] = ""
    return out

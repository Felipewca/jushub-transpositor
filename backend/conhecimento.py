# -*- coding: utf-8 -*-
"""backend/conhecimento.py - a base de conhecimento por ambiente (tenant), para uma IA consultar.

ENTRADA : a pasta conhecimento/ (markdown + json) e um pedido (busca, documento, contexto para uma tarefa)
PROCESSO: acha, le e monta o texto que a IA precisa - sem rede, sem dado de cliente
SAIDA   : indice | documento | trechos achados | contexto montado (texto unico, com orcamento de caracteres)
TELEMETRIA: quais documentos entraram no contexto e quantos caracteres cada um deu
FALLBACK (P3): documento ou manifesto ausente/invalido nao derruba a consulta: volta o que houver e diz o que faltou
IDEMPOTENTE: so le

ORGANIZACAO (conhecimento/)
  manifesto.json            indice: cada documento diz de que ambiente e', para que serve e em que tarefas entra
  <ambiente>/               um compartimento por ambiente (tenant): seeaconce, sintracondce, rrodrigues
  transposicao/             as regras do caminho origem -> destino
  edicao_texto/             como o texto deve ser escrito no destino
  _dados/                   numeros agregados (json) - nunca nomes, documentos ou textos de cliente

REGRA DE PRIVACIDADE: nada aqui pode conter dado de cliente. `auditar_privacidade()` varre a pasta (CPF, CNPJ, CNJ,
e-mail, telefone) e o teste falha se achar. Quem alimenta a base escreve PADROES, nao casos.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import config

RAIZ = config.ROOT / "conhecimento"
TAREFAS = ("transposicao", "edicao_texto", "revisao_dados", "documentos", "geral")

_PADROES_PRIVADOS = {
    "CPF": re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b"),
    "CNPJ": re.compile(r"\b\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}\b"),
    "CNJ": re.compile(r"\b\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}\b"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "telefone": re.compile(r"\(?\b\d{2}\)?\s?9?\d{4}-?\d{4}\b"),
}


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", s).strip()


def _caminho_seguro(rel: str) -> Path | None:
    """So devolve caminho DENTRO de conhecimento/ (nada de '..' nem absoluto)."""
    p = (RAIZ / str(rel or "").replace("\\", "/").lstrip("/")).resolve()
    try:
        p.relative_to(RAIZ.resolve())
    except ValueError:
        return None
    return p if p.suffix.lower() in (".md", ".json") else None


def manifesto() -> dict:
    try:
        d = json.loads((RAIZ / "manifesto.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {"documentos": []}
    except (OSError, ValueError):
        return {"documentos": [], "aviso": "manifesto.json ausente ou invalido"}


def indice(ambiente: str | None = None, tarefa: str | None = None) -> list[dict]:
    docs = manifesto().get("documentos") or []
    out = []
    for d in docs:
        amb = d.get("ambientes") or []
        # um documento do par "origem>destino" vale para quem pergunta pela origem OU pelo destino
        if ambiente and ambiente not in amb and "todos" not in amb and not any(ambiente in a.split(">") for a in amb):
            continue
        if tarefa and tarefa not in (d.get("tarefas") or []):
            continue
        out.append(d)
    return out


def ler(caminho: str) -> dict:
    p = _caminho_seguro(caminho)
    if not p or not p.is_file():
        return {"ok": False, "erro": "documento nao encontrado: %s" % caminho}
    return {"ok": True, "caminho": caminho, "texto": p.read_text(encoding="utf-8")}


def buscar(q: str, ambiente: str | None = None, limite: int = 8) -> list[dict]:
    """Busca por palavras (sem acento/caixa) nos documentos do indice. Devolve trechos curtos."""
    termos = [t for t in re.findall(r"[a-z0-9]{3,}", _n(q))]
    if not termos:
        return []
    achados = []
    for d in indice(ambiente):
        r = ler(d["caminho"])
        if not r["ok"]:
            continue
        linhas = r["texto"].splitlines()
        pontos, trechos = 0, []
        for i, ln in enumerate(linhas):
            nl = _n(ln)
            hit = sum(1 for t in termos if t in nl)
            if hit:
                pontos += hit * (3 if ln.lstrip().startswith("#") else 1)
                if len(trechos) < 3:
                    trechos.append(ln.strip()[:240])
        if pontos:
            achados.append({"caminho": d["caminho"], "titulo": d.get("titulo"), "pontos": pontos, "trechos": trechos})
    achados.sort(key=lambda x: -x["pontos"])
    return achados[:limite]


def contexto(origem: str | None, destino: str | None, tarefa: str = "geral", orcamento: int = 24000) -> dict:
    """Monta UM texto para a IA: documentos de 'todos', da origem, do destino e do par, na ordem do manifesto,
    ate o orcamento de caracteres. O que nao coube vem listado em `fora`."""
    tarefa = tarefa if tarefa in TAREFAS else "geral"
    quer = {a for a in (origem, destino) if a} | {"todos"}
    par = "%s>%s" % (origem, destino) if origem and destino else None
    if par:
        quer.add(par)
    docs = [d for d in (manifesto().get("documentos") or [])
            if (set(d.get("ambientes") or []) & quer) and (tarefa == "geral" or tarefa in (d.get("tarefas") or []))]
    docs.sort(key=lambda d: (d.get("prioridade", 5), d.get("caminho", "")))
    partes, usados, fora, total = [], [], [], 0
    for d in docs:
        r = ler(d["caminho"])
        if not r["ok"]:
            fora.append({"caminho": d["caminho"], "motivo": r["erro"]})
            continue
        bloco = "\n\n=== %s (%s) ===\n%s" % (d.get("titulo") or d["caminho"], d["caminho"], r["texto"].strip())
        if total + len(bloco) > orcamento:
            fora.append({"caminho": d["caminho"], "motivo": "nao coube no orcamento (%d caracteres)" % len(bloco)})
            continue
        partes.append(bloco)
        usados.append({"caminho": d["caminho"], "caracteres": len(bloco)})
        total += len(bloco)
    return {"origem": origem, "destino": destino, "tarefa": tarefa, "caracteres": total, "documentos": usados, "fora": fora,
            "texto": "".join(partes).strip()}


def auditar_privacidade() -> list[dict]:
    """Varre conhecimento/ atras de dado de cliente. Lista vazia = limpo."""
    achados = []
    for p in sorted(RAIZ.rglob("*")):
        if p.suffix.lower() not in (".md", ".json") or not p.is_file():
            continue
        t = p.read_text(encoding="utf-8")
        for nome, rx in _PADROES_PRIVADOS.items():
            for m in rx.finditer(t):
                achados.append({"arquivo": str(p.relative_to(RAIZ)).replace("\\", "/"), "tipo": nome, "trecho": m.group(0)[:20]})
    return achados

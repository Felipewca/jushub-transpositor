# -*- coding: utf-8 -*-
"""backend/pessoas_destino.py - equipe, advogados e colaboradores citados que o DESTINO nao reconhece.

ENTRADA : processos a gravar (Equipe_Processo, Advogados, Colaborador) + a lista de pessoas do destino
PROCESSO: para cada nome citado diz se o destino tem IGUAL, tem EQUIVALENTE (outra grafia) ou NAO tem
SAIDA   : {por_valor:[{coluna, valor, estado, sugestao, n, ids}], bloqueia}; aplicar() troca/esvazia
TELEMETRIA: quantos nomes e processos em cada estado
FALLBACK (P3): sem a lista do destino -> nao bloqueia nada (so avisa que nao conferiu)
IDEMPOTENTE: aplicar() de novo nao muda o que ja foi trocado

POR QUE EXISTE (2026-11-16)
  O destino (apresentacao) guarda a gente como "(APRESENTAÇÃO) NOME COMPLETO / APELIDO". A equipe do
  processo citando o nome da origem ("ALEXSANDRA SOUZA ROCHA") fez o lote INTEIRO ser recusado com
  "Ocorreu um erro. Tente novamente mais tarde!" - e a validacao do NEXTT nao acusa. 9 processos so
  gravaram depois de esvaziar a equipe. Aqui o problema aparece ANTES, com a sugestao do nome do
  destino. So a Equipe BLOQUEIA (e' o que se viu recusar). Colaborador: o nome da origem NAO e'
  recusado, mas o NEXTT CRIA um colaborador novo ("STR MASSAPE" ao lado de "(APRESENTAÇÃO) STR MASSAPE" -
  duplicado no catalogo). Com o nome do destino ele LIGA ao existente (conferido em 2026-11-17, lote
  11050-11058, lendo de volta). Por isso o Colaborador e' apontado com a sugestao; Advogado com o nome da
  origem liga ao existente e nao e' apontado.
"""
from __future__ import annotations

import re
import unicodedata

COLUNAS = {  # coluna -> (rotulo, bloqueia se nao for igual)
    "Equipe_Processo": ("Equipe do processo", True),
    "Colaborador": ("Colaborador", False),
    "Advogados": ("Advogado", False),
}


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def _partes_do_destino(texto: str) -> list[str]:
    """'(APRESENTAÇÃO) NOME COMPLETO / APELIDO' -> ['NOME COMPLETO', 'APELIDO']; tira ' - OAB/..'."""
    t = re.sub(r"^\s*\([^)]*\)\s*", "", texto or "")
    t = re.sub(r"\s*-\s*OAB.*$", "", t, flags=re.I)
    return [p for p in (_n(x) for x in re.split(r"\s+/\s+", t)) if p]


def indice(textos) -> tuple[set, dict]:
    exatos, parte = set(), {}
    for t in textos:
        t = (t or "").strip()
        if not t:
            continue
        exatos.add(t)
        for p in _partes_do_destino(t):
            parte.setdefault(p, []).append(t)
    return exatos, parte


def classificar(valor: str, idx: tuple) -> tuple[str, str]:
    """(estado, sugestao): igual | equivalente | ausente."""
    exatos, parte = idx
    v = (valor or "").strip()
    if v in exatos:
        return "igual", v
    cand = parte.get(_n(re.sub(r"\s*-\s*OAB.*$", "", v, flags=re.I)))
    if cand:
        # prefere a forma com o prefixo do ambiente "(...) NOME / APELIDO" (e' o que o destino cadastra)
        return "equivalente", sorted(set(cand), key=lambda x: (not x.startswith("("), x))[0]
    return "ausente", ""


def _nomes(celula) -> list[str]:
    return [x.strip() for x in re.split(r"\s*;\s*", str(celula or "")) if x.strip()]


def verificar(sessao: dict, textos) -> dict:
    textos = list(textos or [])
    if not textos:
        return {"conferido": False, "por_valor": [], "bloqueia": False,
                "aviso": "a lista de pessoas do destino não veio: equipe e colaboradores não foram conferidos"}
    idx = indice(textos)
    grupos: dict = {}
    for row in sessao.get("processos") or []:
        if row.get("_ja_existe"):
            continue
        for col in COLUNAS:
            for nome in _nomes(row.get(col)):
                estado, sug = classificar(nome, idx)
                if estado == "igual":
                    continue
                if estado == "equivalente" and col == "Advogados":
                    continue   # Advogado com o nome da origem liga ao existente (conferido em 2026-11-16)
                g = grupos.setdefault((col, nome), {"coluna": col, "rotulo": COLUNAS[col][0], "valor": nome,
                                                    "estado": estado, "sugestao": sug, "n": 0, "ids": []})
                g["n"] += 1
                g["ids"].append(str(row.get("Id") or ""))
    por_valor = sorted(grupos.values(), key=lambda g: (not COLUNAS[g["coluna"]][1], g["coluna"], g["valor"]))
    return {"conferido": True, "por_valor": por_valor, "total_destino": len(textos),
            "bloqueia": any(COLUNAS[g["coluna"]][1] for g in por_valor)}


def aplicar(sessao: dict, acoes: list[dict]) -> dict:
    """acoes: [{coluna, valor, para}] - 'para' vazio esvazia o nome. Plano E consolidado (que guarda copia)."""
    mapa = {}
    for a in acoes or []:
        if a.get("coluna") in COLUNAS and (a.get("valor") or "").strip():
            mapa[(a["coluna"], a["valor"].strip())] = (a.get("para") or "").strip()
    n = 0

    def uma(row: dict) -> int:
        k = 0
        for col in COLUNAS:
            if col not in row or not row.get(col):
                continue
            novos, mudou = [], False
            for nome in _nomes(row[col]):
                if (col, nome) in mapa:
                    mudou = True
                    if mapa[(col, nome)]:
                        novos.append(mapa[(col, nome)])
                else:
                    novos.append(nome)
            if mudou:
                row[col] = "; ".join(novos)
                k += 1
        return k

    for row in sessao.get("processos") or []:
        if not row.get("_ja_existe"):
            n += uma(row)
    for c in sessao.get("consolidado") or []:
        if isinstance(c.get("processo"), dict) and not c["processo"].get("_ja_existe"):
            uma(c["processo"])
    return {"n_celulas": n}

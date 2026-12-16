# -*- coding: utf-8 -*-
"""backend/equivalencia.py - pessoa da sessao que o destino NAO achou por nome, mas pode ter com outra grafia.

ENTRADA : nomes que a checagem de pessoas deixou como "novos" + o indice de nomes do destino
PROCESSO: candidatos = nomes do destino cujas palavras contem as do nome da sessao (ou o contrario)
SAIDA   : por nome, ate 5 candidatos {id, nome, documento, score} + o total; o HUMANO escolhe
TELEMETRIA: `total` por nome (quantos candidatos existiam alem dos mostrados)
FALLBACK (P3): sem candidato, o nome continua "novo" (e sera criado no import)
IDEMPOTENTE: aplicar() de novo nao muda o que ja foi trocado

POR QUE EXISTE (2026-11-17, sessao do CNPJ do SEEACONCE)
  A checagem de pessoas casa por DOCUMENTO e, sem ele, por nome normalizado. O Diario nao traz CPF/CNPJ das partes,
  entao qualquer diferenca de grafia faz a pessoa parecer nova e o import CRIA UM DUPLICADO no destino:
      COMPANHIA DE AGUA E ESGOTO DO CEARA - CAGECE   ~  COMPANHIA DE AGUA E ESGOTO DO CEARA   (mesmo CNPJ)
      EMPRESA BRASILEIRA DE CORREIOS E TELEGRAFOS - ECT  ~  EMPRESA BRASILEIRA DE CORREIOS E TELEGRAFOS (com erro)
      APTA SERVICOS DE TERCEIRIZACAO EIRELI - ME  ~  APTA SERVICOS DE TERCEIRIZACAO LTDA   (forma juridica difere)
      BANCO DO BRASIL S.A.  ~  BANCO DO BRASIL (AGENCIA MASSAPE) e outras 7 agencias   (ambiguo)
  Em 3 dessas 4 a decisao NAO e' do sistema: igualdade de nome nao prova identidade (§0.1) - por isso aqui so SUGERE
  e a troca (aplicar) acontece por escolha explicita. Nome sem 2 palavras uteis nao gera candidato: "CORREIOS" sozinho
  casaria com meio cadastro.
"""
from __future__ import annotations

import re
import unicodedata

_PARTICULAS = {"DE", "DA", "DO", "DAS", "DOS", "E", "EM", "NO", "NA", "A", "O"}
_FORMA = {"LTDA", "ME", "EPP", "EIRELI", "SA", "CIA", "MEI", "FILIAL"}

COLS_POR_TIPO = {"clientes": ("Cliente_01", "Cliente_02"), "partes_adversas": ("Parte_Adversa_01", "Parte_Adversa_02")}
MAX_CANDIDATOS = 5


def normalizar(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9 ]", " ", s)).strip()


def tokens(s) -> frozenset:
    """Palavras que identificam: sem particula, sem forma societaria, >= 3 letras."""
    return frozenset(t for t in normalizar(s).split() if t not in _PARTICULAS and t not in _FORMA and len(t) >= 3)


def candidatos(nome: str, linhas_destino, maximo: int = MAX_CANDIDATOS) -> dict:
    """Nomes do destino que podem ser a mesma pessoa. `linhas_destino`: iteravel de dicts com id/razaoSocial/documento.

    Regra: as palavras de um nome estao todas no outro (qualquer sentido) e o menor tem >= 2 palavras. Devolve
    {"lista": [...ate `maximo`, melhor primeiro], "total": n}. O score (Jaccard) so ordena; nao decide."""
    a = tokens(nome)
    if len(a) < 2:
        return {"lista": [], "total": 0}
    achados = []
    for row in linhas_destino:
        b = tokens(row.get("razaoSocial"))
        if len(b) < 2 or not (a <= b or b <= a):
            continue
        achados.append({"id": row.get("id"), "nome": row.get("razaoSocial") or "",
                        "documento": row.get("documento") or row.get("cpf") or row.get("cnpj") or "",
                        "score": round(len(a & b) / len(a | b), 3)})
    achados.sort(key=lambda c: (-c["score"], c["nome"]))
    return {"lista": achados[:maximo], "total": len(achados)}


def aplicar(data: dict, tipo: str, origem: str, destino: dict) -> dict:
    """Troca, na SESSAO, `origem` pelo texto do cadastro escolhido do destino. Idempotente.

    Mexe so em: celulas do plano, celulas do consolidado e a marca na lista de pessoas. Nao toca o destino."""
    if tipo not in COLS_POR_TIPO:
        raise ValueError("tipo deve ser clientes ou partes_adversas")
    cols, alvo, texto = COLS_POR_TIPO[tipo], (origem or "").strip(), destino["nome"]
    n = [0]

    def linha(r):
        for col in cols:
            if (r.get(col) or "").strip() == alvo and r.get(col) != texto:
                r[col] = texto
                n[0] += 1

    for r in data.get("processos") or []:
        linha(r)
    for c in data.get("consolidado") or []:
        if isinstance(c.get("processo"), dict):
            linha(c["processo"])
    marcadas = 0
    for r in data.get(tipo) or []:
        if (r.get("nome_completo_razao_social") or "").strip() == alvo:
            r["_ja_existe"], r["_destino_id"], r["_match_por"] = True, destino["id"], "manual"
            r["_destino_nome"] = texto
            marcadas += 1
    for k in ("validacao", "xlsx", "validacao_lotes"):
        (data.get(k) or {}).pop("processos", None)       # as linhas mudaram: valida e gera de novo
    return {"celulas": n[0], "lista_marcadas": marcadas}

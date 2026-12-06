# -*- coding: utf-8 -*-
"""backend/pos_gravacao.py - confere, LENDO DE VOLTA o destino, se o que foi gravado e' o que saiu da origem.

ENTRADA : detalhe do processo na origem e o do processo correspondente no destino (Processo/Item)
PROCESSO: compara campo a campo, normalizando o que o destino muda de proposito (prefixo do ambiente,
          espaco duplo, HTML das observacoes)
SAIDA   : [{campo, origem, destino, esperado}] - 'esperado' = diferenca que a ferramenta ja causa por regra
TELEMETRIA: n de campos comparados e n de divergencias por campo
FALLBACK (P3): campo ausente nos dois lados nao conta
IDEMPOTENTE: so le

POR QUE EXISTE (2026-11-17)
  O 'sucesso' da gravacao do NEXTT nao diz se o dado chegou certo: 57 processos foram gravados com
  honorarios x10 e ninguem viu. A leitura de volta e' a unica prova.
"""
from __future__ import annotations

import html
import re
import unicodedata

# diferencas que a ferramenta causa de proposito (regra, nao defeito)
ESPERADO = {
    "processoFaseProcessual": "Etapa e' preenchida na transposicao (a origem nao tem)",
    "descricaoFaseProcessual": "Etapa e' preenchida na transposicao (a origem nao tem)",
    "equipe": "Equipe vai vazia em destino nao nativo",
    "dataCadastro": "data de criacao no destino",
    "usuarioCadastro": "quem criou no destino",
    "id": "id do destino",
    "descricaoRitoProcessual": "a planilha de importacao nao tem coluna de rito processual",
    "descricaoSistemaJudicialEletronico": "a planilha de importacao nao tem coluna de sistema judicial (PJe etc.)",
}
CAMPOS_NUM = ("honorarioFixo", "honorarioPercentual", "valorCausa", "valorCondenacaoConciliacao",
              "valorContingencial", "valorLiquidacao", "valorProvisionado")
CAMPOS_DATA = ("aberto", "dataPrescricao", "dataEncerramento", "dataAutuacao", "dataDistribuicao")


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def _sem_prefixo(s) -> str:
    return _n(re.sub(r"^\s*\([^)]*\)\s*", "", str(s or "")))


def _texto(s) -> str:
    return _n(html.unescape(re.sub(r"<[^>]+>", " ", str(s or ""))))


def _f(v):
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return v


def _dia(v) -> str:
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(v or ""))
    return m.group(1) if m else ""


def comparar(origem: dict, destino: dict) -> list[dict]:
    po, pd_ = origem.get("processo") or {}, destino.get("processo") or {}
    out = []

    def dif(campo, a, b):
        out.append({"campo": campo, "origem": a, "destino": b, "esperado": ESPERADO.get(campo)})

    for c in CAMPOS_NUM:
        a, b = _f(po.get(c)), _f(pd_.get(c))
        if a != b:
            dif(c, po.get(c), pd_.get(c))
    for c in CAMPOS_DATA:
        a, b = _dia(po.get(c)), _dia(pd_.get(c))
        if a != b:
            dif(c, po.get(c), pd_.get(c))
    for c in sorted(k for k in po if k.startswith("descricao") and not k.startswith("descricaoFase")):
        if _sem_prefixo(po.get(c)) != _sem_prefixo(pd_.get(c)):
            dif(c, po.get(c), pd_.get(c))
    if _texto(po.get("observacoesProcesso")) != _texto(pd_.get("observacoesProcesso")):
        dif("observacoesProcesso", _texto(po.get("observacoesProcesso"))[:80], _texto(pd_.get("observacoesProcesso"))[:80])
    if _n(po.get("numero")) != _n(pd_.get("numero")):
        dif("numero(CNJ)", po.get("numero"), pd_.get("numero"))
    for chave, rot in (("clientes", "clientes"), ("partesContrarias", "partes adversas")):
        a = sorted(_sem_prefixo(x.get("descricaoPessoa")) for x in origem.get(chave) or [])
        b = sorted(_sem_prefixo(x.get("descricaoPessoa")) for x in destino.get(chave) or [])
        if a != b:
            dif(rot, a, b)
    a = sorted(_sem_prefixo(re.sub(r"\s*-\s*OAB.*$", "", str(x.get("razaoSocial") or x.get("descricao") or x.get("descricaoPessoa") or ""))) for x in origem.get("advogados") or [])
    b = sorted(_sem_prefixo(re.sub(r"\s*-\s*OAB.*$", "", str(x.get("razaoSocial") or x.get("descricao") or x.get("descricaoPessoa") or ""))) for x in destino.get("advogados") or [])
    if a != b:
        dif("advogados", a, b)
    ea = sorted(_n(x.get("text") or x.get("nome") or x.get("descricao")) for x in origem.get("etiqueta") or [])
    eb = sorted(_n(x.get("text") or x.get("nome") or x.get("descricao")) for x in destino.get("etiqueta") or [])
    if ea != eb:
        dif("etiquetas", ea, eb)
    def _col(x):  # o destino guarda 'NOME / APELIDO' e prefixa o ambiente: compara so o nome
        return _sem_prefixo(re.split(r"\s+/\s+", str(x.get("razaoSocial") or x.get("descricao") or x.get("nome") or ""))[0])
    ca = sorted(_col(x) for x in origem.get("colaborador") or [] if isinstance(x, dict))
    cb = sorted(_col(x) for x in destino.get("colaborador") or [] if isinstance(x, dict))
    if ca != cb:
        dif("colaborador", ca, cb)
    if (origem.get("equipe") or []) and not (destino.get("equipe") or []):
        dif("equipe", len(origem["equipe"]), 0)
    return out

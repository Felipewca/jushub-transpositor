# -*- coding: utf-8 -*-
"""backend/exigencias.py - o que o NEXTT EXIGE para gravar, checado ANTES de gravar.

ENTRADA : a sessao (processos) + o catalogo de exigencias (abaixo + config/exigencias_nextt.json)
PROCESSO: lista, de uma vez, TODO campo obrigatorio vazio, por processo e por campo
SAIDA   : {por_campo:[{coluna, rotulo, certeza, n, motivo, ids}], problemas:[...], bloqueia}
TELEMETRIA: quantos processos tem cada falta; de onde vem cada regra (confirmada em erro real
          ou provavel)
FALLBACK (P3): arquivo de aprendizado ausente/invalido -> usa so as regras embutidas
IDEMPOTENTE: verificar() so le; aprender() grava a mesma regra uma vez so

POR QUE EXISTE (2026-11-12)
  O ValidarProcessoExcel do NEXTT NAO checa tudo: o processo 11000 passou na validacao sem Etapa e
  foi recusado so na GRAVACAO ("Preencha corretamente o campo 'Etapa processual'"). E o destino
  revela UMA exigencia por vez (pontas.py: Advogado -> Etapa -> Prazo -> sucesso), entao descobrir
  tentando = uma gravacao falha por campo. Aqui as exigencias ja conhecidas viram checagem local,
  com a lista completa de uma vez, e cada recusa NOVA do destino e' registrada (aprender) para
  nunca mais pegar o usuario de surpresa.

CERTEZA
  confirmado : o destino recusou a gravacao por causa dele (erro real, com data). BLOQUEIA gravar.
  provavel   : exigido na criacao por API / pelo catalogo / pedido pelo Felipe, mas ainda nao visto
               num erro da planilha. AVISA e deixa preencher, nao bloqueia (bloquear por palpite
               impediria gravar o que o destino aceitaria).
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import config

ARQ = config.CONFIG_DIR / "exigencias_nextt.json"

# coluna da planilha de processos, rotulo que o NEXTT usa na mensagem, certeza, por que
REGRAS_PROCESSO = [
    ("Etapa", "Etapa processual", "confirmado",
     "O destino recusa a gravação: \"Preencha corretamente o campo 'Etapa processual'\" "
     "(2026-11-12, apresentacao). A validação NÃO acusa; só a gravação."),
    ("Motivo_Etapa", "Motivo da etapa", "provavel",
     "O NEXTT pede o motivo ao registrar uma etapa. Ainda não visto num erro de planilha."),
    ("Advogados", "Advogado", "provavel",
     "Na criação por API o destino recusou sem advogado (\"Preencha corretamente o campo Advogado\")."),
    ("Situacao", "Situação", "provavel", "Obrigatório na criação do processo (catálogo do destino)."),
    ("Tipo_Acao", "Tipo de ação", "provavel", "Obrigatório na criação do processo (catálogo do destino)."),
    ("Unidade", "Unidade", "provavel", "Obrigatório na criação do processo (catálogo do destino)."),
    ("Cliente_01", "Cliente", "provavel", "Todo processo precisa de ao menos um cliente."),
    ("Qualificacao_do_Cliente_01", "Qualificação do cliente", "provavel", "Obrigatória junto do cliente."),
]
# o que o NEXTT escreve na mensagem -> coluna da planilha
ROTULO_PARA_COLUNA = {
    "etapa processual": "Etapa", "etapa": "Etapa", "advogado": "Advogados", "advogados": "Advogados",
    "unidade": "Unidade", "situação": "Situacao", "situacao": "Situacao", "tipo de ação": "Tipo_Acao",
    "tipo de acao": "Tipo_Acao", "cliente": "Cliente_01", "motivo da etapa": "Motivo_Etapa",
    "motivo": "Motivo_Etapa",
}
# erros ja vistos no destino -> o que significam e o que fazer (para a tela falar em portugues claro)
ERROS_CONHECIDOS = [
    (r"ID\s+\d+\s+j[aá] cadastrado", "Id",
     "A coluna Id da planilha trazia um número que já existe no destino. A ferramenta já manda essa coluna "
     "vazia (o destino numera sozinho); se aparecer de novo, a planilha foi gerada por uma versão antiga: gere de novo."),
    (r"Tipo de pessoa [eé] obrigat", None,
     "Ao gravar clientes o NEXTT exige dizer se é cliente ou parte adversa (idTipoPessoa). A ferramenta já envia; "
     "se aparecer de novo, reinicie o servidor (código antigo em execução)."),
    (r"Preencha corretamente o campo\s+'?([^'.]+)'?", "*", "Campo obrigatório vazio. Preencha antes de gravar."),
    (r"Prazo inv[aá]lido|Prazo n[aã]o informado", None,
     "O NEXTT exige um prazo para a etapa. A planilha de importação não tem coluna de prazo: se esta recusa "
     "aparecer, o prazo precisa ser definido no próprio NEXTT depois ou a etapa informada deve ser outra."),
    (r"No database selected", None, "Falha de infraestrutura do destino (sem banco selecionado). Tente de novo."),
]


def _vazio(v) -> bool:
    return v is None or str(v).strip() == ""


def _aprendidas() -> dict:
    try:
        d = json.loads(ARQ.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def regras(tipo: str = "processos") -> list[dict]:
    """Regras embutidas + as aprendidas (uma aprendida PROMOVE a regra a 'confirmado')."""
    if tipo != "processos":
        return []
    out = {c: {"coluna": c, "rotulo": r, "certeza": cert, "motivo": porque} for c, r, cert, porque in REGRAS_PROCESSO}
    for coluna, info in (_aprendidas().get("processos") or {}).items():
        base = out.setdefault(coluna, {"coluna": coluna, "rotulo": info.get("rotulo") or coluna,
                                       "certeza": "confirmado", "motivo": ""})
        if base["certeza"] != "confirmado" or not base["motivo"]:
            base["motivo"] = "Recusado pelo destino em %s: %s" % (info.get("quando", "?"), info.get("mensagem", ""))
        base["certeza"] = "confirmado"
    return list(out.values())


def verificar(sessao: dict) -> dict:
    """Todos os campos obrigatorios vazios dos processos A GRAVAR (os que o destino ja tem ficam fora)."""
    rgs = regras("processos")
    origem = {str(c.get("proc_id")): c for c in (sessao.get("consolidado") or [])}
    por_linha = {}
    for i, c in enumerate(sessao.get("consolidado") or []):
        pr = c.get("processo") or {}
        por_linha[str(pr.get("Id"))] = c.get("proc_id")
    problemas, grupos = [], {}
    for row in sessao.get("processos") or []:
        if row.get("_ja_existe"):
            continue
        rid = str(row.get("Id") or "")
        for r in rgs:
            if _vazio(row.get(r["coluna"])):
                problemas.append({"id": rid, "proc_origem": por_linha.get(rid), "cnj": row.get("Numero_Processo_CNJ") or "",
                                  "cliente": row.get("Cliente_01") or "", "coluna": r["coluna"],
                                  "rotulo": r["rotulo"], "certeza": r["certeza"]})
                g = grupos.setdefault(r["coluna"], {**r, "n": 0, "ids": []})
                g["n"] += 1
                g["ids"].append(rid)
    por_campo = sorted(grupos.values(), key=lambda g: (g["certeza"] != "confirmado", g["rotulo"]))
    return {"por_campo": por_campo, "problemas": problemas,
            "bloqueia": any(g["certeza"] == "confirmado" for g in por_campo),
            "regras": len(rgs)}


def explicar(mensagem: str) -> dict:
    """{explicacao, coluna|None} para uma recusa do destino."""
    for padrao, coluna, texto in ERROS_CONHECIDOS:
        m = re.search(padrao, mensagem or "", re.I)
        if m:
            if coluna == "*":
                rot = (m.group(1) or "").strip().lower()
                coluna = ROTULO_PARA_COLUNA.get(rot)
                texto = "Falta preencher o campo \"%s\"%s. Preencha antes de gravar." % (
                    (m.group(1) or "").strip(), (" (coluna %s da planilha)" % coluna) if coluna else "")
            return {"explicacao": texto, "coluna": coluna}
    return {"explicacao": "Erro que o sistema ainda não conhece: %s" % (mensagem or "")[:200], "coluna": None}


def aprender(mensagem: str, tipo: str = "processos") -> str | None:
    """Registra no catalogo a exigencia nova que o destino acabou de recusar. Devolve a coluna."""
    m = re.search(r"Preencha (?:corretamente )?o campo\s+'?([^'.]+)'?", mensagem or "", re.I)
    if not m or tipo != "processos":
        return None
    rotulo = m.group(1).strip()
    coluna = ROTULO_PARA_COLUNA.get(rotulo.lower())
    if not coluna:
        coluna = "?" + rotulo                      # exigencia nova, sem coluna conhecida: fica para revisao
    dados = _aprendidas()
    proc = dados.setdefault("processos", {})
    if coluna not in proc:
        proc[coluna] = {"rotulo": rotulo, "mensagem": (mensagem or "")[:300], "quando": time.strftime("%Y-%m-%d")}
        tmp = ARQ.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp.replace(ARQ)
    return coluna


def preencher(sessao: dict, coluna: str, valor: str, somente_vazios: bool = True) -> dict:
    """Preenche uma coluna nos processos A GRAVAR, no plano E no consolidado (que guarda copia)."""
    import mapper
    if coluna not in mapper.COLS_PROCESSOS or coluna == "Id":
        raise ValueError("coluna invalida: %s" % coluna)
    valor = (valor or "").strip()
    if not valor:
        raise ValueError("informe o valor")
    ids = []
    for row in sessao.get("processos") or []:
        if row.get("_ja_existe"):
            continue
        if somente_vazios and not _vazio(row.get(coluna)):
            continue
        row[coluna] = valor
        ids.append(str(row.get("Id") or ""))
    alvo = set(ids)
    for c in sessao.get("consolidado") or []:
        pr = c.get("processo")
        if isinstance(pr, dict) and str(pr.get("Id")) in alvo:
            pr[coluna] = valor
    return {"n_linhas": len(ids), "ids": ids[:50]}

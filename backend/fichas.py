"""Fichas personalizadas = "Formulario Personalizado" do NEXTT (modelo de 2 camadas).

Plugado a partir do HAR (2026-06-28). Endpoints REAIS (ver nextt_api.py):
  - CATALOGO (definicoes, compartilhado entre tenants - rrodrigues foi o espelho):
      FormularioPersonalizado/{t}/select2                      -> formularios {id,text}
      FormularioPersonalizadoCampos/PorFormularioPersonalizado/{t}/{idForm}
                                                               -> campos {id,nomeCampo,tipoCampo,nomeTag,ordem}
  - POR PROCESSO:
      FormularioPersonalizado/ItensObrigatorioProcesso/{t}/{proc}/0  -> formularios aplicaveis
      ProcessoFormularioPersonalizado/ListaFichaPorProcesso/{t}/{proc} {idsFichasPersonalizadas:[...]}
                                                               -> VALORES preenchidos

NOTA: no HAR o processo nao tinha valores (ListaFichaPorProcesso -> []). O shape
exato dos VALORES sera confirmado no 1o processo com fichas preenchidas; por isso
'montar' e tolerante (tenta varias chaves) e guarda '_raw' em cada campo.

Fichas vao para INSERCAO MANUAL no destino (nao entram no .xlsx).
"""
from __future__ import annotations

import html
import json
import re

import config

_TAG_RE = re.compile(r"<[^>]+>")
_ENT_RE = re.compile(r"&[#\w]+;")


def _limpar_valor(v):
    """Valores de ficha do NEXTT chegam com HTML (ex.: campo textarea rico):
    '<p>TRABALHADOR ... DEMISS&Atilde;O</p>'. So limpa quando ha tag/entidade
    (texto puro passa intacto, sem colapsar espacos a toa)."""
    if v is None:
        return ""
    s = str(v)
    if _TAG_RE.search(s) or _ENT_RE.search(s):
        s = _TAG_RE.sub(" ", s)              # <p>, </p>, <br> ... -> espaco
        s = html.unescape(s)                 # &Atilde; &Oacute; &Ccedil; &nbsp; -> caractere real
        s = re.sub(r"\s+", " ", s).strip()   # colapsa o espaco introduzido pelas tags
    return s

_VALOR_KEYS = ["resposta", "respostaFormatada", "valor", "conteudo", "value", "texto", "descricaoResposta"]
_ID_CAMPO_KEYS = ["idFormularioPersonalizadoCampos", "idCampo", "idCampoFormulario",
                  "idFormularioPersonalizadoCampo", "idCampoPersonalizado"]
_NESTED_KEYS = ["campos", "respostas", "itens", "valores", "camposPersonalizados"]


def habilitado() -> bool:
    # endpoints sao conhecidos/reais -> default ligado (pode desligar via tenants.json)
    return bool(config.FICHAS.get("habilitado", True))


def _primeiro(d: dict, chaves: list[str]):
    for k in chaves:
        v = d.get(k)
        if v not in (None, ""):
            return v
    return None


def _iter_valores(raw):
    """Achata a resposta de valores. Suporta 3 shapes:
      (1) CONFIRMADO no proc 658: lista de fichas, cada uma com 'valores' = STRING JSON
          de uma lista de campos [{ordem,nomeCampo,valor,nomeTag,tipoCampo}].
      (2) lista de formularios com campos aninhados (lista nativa em _NESTED_KEYS).
      (3) lista plana de campos.
    Em (1)/(2) o pai (a ficha) e devolvido junto p/ herdar grupo (nomeFormulario)."""
    if isinstance(raw, dict):
        raw = _primeiro(raw, ["object", "data", "results"]) or [raw]
    if not isinstance(raw, list):
        return
    for item in raw:
        if not isinstance(item, dict):
            continue
        aninhado = None
        # (1) 'valores' como STRING JSON (shape real do ListaFichaPorProcesso)
        v = item.get("valores")
        if isinstance(v, str) and v.strip().startswith("["):
            try:
                parsed = json.loads(v)
                if isinstance(parsed, list):
                    aninhado = parsed
            except (ValueError, TypeError):
                aninhado = None
        # (2) campos aninhados como lista nativa
        if aninhado is None:
            for k in _NESTED_KEYS:
                if isinstance(item.get(k), list):
                    aninhado = item[k]
                    break
        if aninhado:
            for sub in aninhado:
                if isinstance(sub, dict):
                    yield sub, item  # (campo, formulario-pai)
        else:
            yield item, None


def montar(raw, forms: list[dict], client, proc_id) -> list[dict]:
    """Junta valores (raw) com as definicoes do catalogo -> [{grupo,rotulo,valor,tipoCampo,ordem}]."""
    by_id, by_tag = {}, {}
    grupo_por_form = {}
    for f in forms:
        fid = f.get("id")
        grupo_por_form[fid] = f.get("descricao") or f.get("text") or ""
        for c in client.campos_cached(fid):
            meta = {"rotulo": c.get("nomeCampo"), "ordem": c.get("ordem", 0),
                    "tipoCampo": c.get("tipoCampo"), "idForm": fid}
            if c.get("id") is not None:
                by_id[c["id"]] = meta
            if c.get("nomeTag"):
                by_tag[c["nomeTag"]] = meta

    out = []
    for item, pai in _iter_valores(raw):
        valor = _primeiro(item, _VALOR_KEYS)
        # resolve a definicao do campo (rotulo/grupo) por id, tag, ou nome direto
        meta = None
        idc = _primeiro(item, _ID_CAMPO_KEYS)
        if idc is not None:
            meta = by_id.get(idc)
        if meta is None:
            tag = _primeiro(item, ["nomeTag", "tag"])
            if tag:
                meta = by_tag.get(tag)
        rotulo_direto = _primeiro(item, ["nomeCampo", "rotulo", "label", "campo", "descricao"])
        if meta is None and rotulo_direto is None and valor in (None, ""):
            continue
        fid = (meta or {}).get("idForm") or (pai or {}).get("idFormularioPersonalizado") or (pai or {}).get("id")
        # ordem/tipoCampo vem do catalogo (meta) ou, na falta, do proprio campo inline
        ordem = (meta or {}).get("ordem")
        if ordem is None:
            ordem = item.get("ordem", 9999)
        out.append({
            # grupo = formulario: catalogo, ou 'nomeFormulario'/'descricao' da ficha-pai
            "grupo": grupo_por_form.get(fid) or (pai or {}).get("nomeFormulario")
                     or (pai or {}).get("descricao") or "",
            "rotulo": (meta or {}).get("rotulo") or rotulo_direto or "(campo)",
            "valor": _limpar_valor(valor),
            "tipoCampo": (meta or {}).get("tipoCampo") or item.get("tipoCampo"),
            "ordem": ordem,
            "_raw": item,
        })
    out.sort(key=lambda x: ((x.get("grupo") or ""), (x.get("ordem") or 0)))
    return out


def formatar_texto(proc_id, campos: list[dict]) -> str:
    """Bloco 'rotulo: valor' agrupado por formulario, para colar no destino."""
    linhas = [f"FICHA PERSONALIZADA - processo {proc_id}", ""]
    grupo_atual = None
    for c in campos:
        g = c.get("grupo")
        if g and g != grupo_atual:
            grupo_atual = g
            linhas.append(f"[{g}]")
        linhas.append(f"  {c.get('rotulo') or '(campo)'}: {c.get('valor', '')}")
    return "\n".join(linhas) + "\n"

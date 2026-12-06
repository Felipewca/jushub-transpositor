# -*- coding: utf-8 -*-
"""backend/fichas_destino.py - grava no DESTINO as fichas personalizadas dos processos ja transpostos.

ENTRADA : sessao (processos gravados + id do processo na origem) + origem e destino do NEXTT
PROCESSO: (1) acha qual processo do destino e' cada um da sessao; (2) le as fichas na origem; (3) monta o corpo
          como a tela do NEXTT monta (POST /api/ProcessoFormularioPersonalizado/{tenant}); (4) grava
SAIDA   : plano (dry-run) ou relatorio: gravadas, ja existiam, sem correspondencia, campos que o destino nao tem
TELEMETRIA: contagens por situacao; campos perdidos por formulario
FALLBACK (P3): processo sem correspondencia unica ou falha numa ficha NAO para as demais
IDEMPOTENTE: ficha so e' gravada se o processo do destino ainda nao tem ficha desse formulario

ENDPOINT (lido do codigo publico da tela do NEXTT, 2026-11-16 - nao ha HAR de gravacao):
  POST https://<api>/api/ProcessoFormularioPersonalizado/{tenant}
  corpo: {idProcesso, idFormularioPersonalizado, valores: JSON.stringify([campo...])}
  campo: {ordem, nomeCampo, nomeTag, obrigatorio, tipoCampo, valor, valores:[opcoes]}
  resposta: {object:{id}, message}
"""
from __future__ import annotations

import html
import json
import re
import unicodedata


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def _sem_prefixo(nome) -> str:
    """'(APRESENTAÇÃO) NOME' -> 'NOME' (o destino prefixa as pessoas com o nome do ambiente)."""
    return _n(re.sub(r"^\s*\([^)]*\)\s*", "", str(nome or "")))


def _sem_html(v) -> str:
    """A planilha de importacao leva so o TEXTO das observacoes: o destino as guarda sem as tags da origem."""
    s = html.unescape(re.sub(r"<[^>]+>", " ", str(v or "")))
    return re.sub(r"\s+", " ", s).strip()


def _dia(v) -> str:
    """'2026-11-03T00:00:00' | '03/11/2026' -> '2026-11-03'."""
    s = str(v or "").strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return "-".join(m.groups())
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", s)
    return "%s-%s-%s" % (m.group(3), m.group(2), m.group(1)) if m else ""


def assinatura(detalhe: dict) -> tuple:
    """O que identifica um processo SEM CNJ: abertura, observacoes, tipo de acao, situacao e cliente."""
    p = detalhe.get("processo") or {}
    cli = ((detalhe.get("clientes") or [{}])[0] or {}).get("descricaoPessoa")
    return (_dia(p.get("aberto") or p.get("dataCadastro")), _n(_sem_html(p.get("observacoesProcesso"))),
            _n(p.get("descricaoTipoAcao")), _n(p.get("descricaoSituacao")), _sem_prefixo(cli))


def correlacionar(origens: dict, candidatos: dict) -> dict:
    """origens {proc_origem: detalhe}, candidatos {proc_destino: detalhe} -> {proc_origem: proc_destino|None, ...}
    + 'motivos' para quem nao casou (ambiguo / nenhum). So casa quando a assinatura e' UNICA dos dois lados."""
    por_assin: dict = {}
    for pid, det in candidatos.items():
        por_assin.setdefault(assinatura(det), []).append(pid)
    contagem_origem: dict = {}
    for det in origens.values():
        a = assinatura(det)
        contagem_origem[a] = contagem_origem.get(a, 0) + 1
    out, motivos = {}, {}
    for po, det in origens.items():
        a = assinatura(det)
        achados = por_assin.get(a, [])
        if len(achados) == 1 and contagem_origem[a] == 1:
            out[po] = achados[0]
        else:
            out[po] = None
            motivos[po] = ("nenhum processo igual no destino" if not achados
                           else "mais de um processo com a mesma assinatura (origem %d, destino %d)" % (contagem_origem[a], len(achados)))
    return {"par": out, "motivos": motivos}


# campo que o destino renomeou (mesmo campo, outro rotulo e outra tag)
ALIAS_CAMPO = {"POSTO DE SERVICO ONDE TRABALHOU": "POSTO DE SERVICO",
               "CIDADE ONDE TRABALHOU": "CIDADE/UF ONDE TRABALHOU"}      # ficha TRABALHISTA (SEEACONCE) -> D. TRABALHO

# formulario que tem OUTRO NOME no destino (conferido em 2026-11-18: 41 de 45 processos do SEEACONCE tem a ficha
# TRABALHISTA e o rrodrigues a guarda como D. TRABALHO, com os mesmos campos). Sem isto o plano diria
# "sem_formulario_no_destino" para todas.
ALIAS_FORMULARIO = {"TRABALHISTA": "D. TRABALHO"}


def _campos_da_ficha(raw: dict) -> list[dict]:
    v = raw.get("valores")
    if isinstance(v, str) and v.strip().startswith("["):
        try:
            return [c for c in json.loads(v) if isinstance(c, dict)]
        except ValueError:
            return []
    return [c for c in (v or []) if isinstance(c, dict)] if isinstance(v, list) else []


def montar_corpo(raw_origem: dict, form_destino: dict, campos_cat: list[dict], id_processo: int) -> tuple[dict, list]:
    """Corpo do POST como a tela monta + a lista de campos da ORIGEM que o destino nao tem."""
    valores_origem = _campos_da_ficha(raw_origem)
    por_tag = {c.get("nomeTag"): c for c in valores_origem if c.get("nomeTag")}
    por_nome = {ALIAS_CAMPO.get(_n(c.get("nomeCampo")), _n(c.get("nomeCampo"))): c for c in valores_origem}
    usados, campos = set(), []
    for cd in sorted(campos_cat, key=lambda c: c.get("ordem") or 0):
        orig = por_tag.get(cd.get("nomeTag")) or por_nome.get(_n(cd.get("nomeCampo")))
        if orig is not None:
            usados.add(id(orig))
        try:
            opcoes = json.loads(cd["valores"]) if isinstance(cd.get("valores"), str) and cd["valores"] else []
        except ValueError:
            opcoes = []
        campos.append({"ordem": cd.get("ordem"), "nomeCampo": cd.get("nomeCampo"), "nomeTag": cd.get("nomeTag"),
                       "obrigatorio": cd.get("obrigatorio"), "tipoCampo": cd.get("tipoCampo"),
                       "valor": (orig or {}).get("valor", ""), "valores": opcoes})
    perdidos = [c.get("nomeCampo") for c in valores_origem if id(c) not in usados and str(c.get("valor") or "").strip()]
    corpo = {"idProcesso": id_processo, "idFormularioPersonalizado": form_destino["id"],
             "valores": json.dumps(campos, ensure_ascii=False)}
    return corpo, perdidos


def _id_forms_destino(origem, destino) -> dict:
    """{id do formulario na origem -> {id, text, campos}} casando pelo NOME no destino."""
    no_dest = {_n(f.get("text")): f for f in destino.formularios_catalogo()}
    out = {}
    for f in origem.formularios_catalogo():
        d = no_dest.get(_n(f.get("text"))) or no_dest.get(_n(ALIAS_FORMULARIO.get(_n(f.get("text")).upper(), "")))
        if d:
            out[f["id"]] = {"id": d["id"], "text": d.get("text"), "campos": destino.campos_cached(d["id"])}
    return out


def planejar(origem, destino, pares: dict) -> dict:
    """Dry-run: o que seria gravado. pares {proc_origem: proc_destino}. Nao escreve nada."""
    formularios = _id_forms_destino(origem, destino)
    nomes_origem = {f["id"]: f.get("text") for f in origem.formularios_catalogo()}
    itens, resumo = [], {"processos": 0, "fichas": 0, "ja_existem": 0, "sem_formulario_no_destino": 0, "campos_perdidos": 0}
    for po, pd_ in sorted(pares.items()):
        if not pd_:
            continue
        resumo["processos"] += 1
        ja = {f.get("idFormularioPersonalizado") for f in destino.fichas_cruas(pd_)}
        for raw in origem.fichas_cruas(po):
            fo = raw.get("idFormularioPersonalizado")
            fd_ = formularios.get(fo)
            if not fd_:
                resumo["sem_formulario_no_destino"] += 1
                itens.append({"proc_origem": po, "proc_destino": pd_, "formulario": nomes_origem.get(fo) or fo,
                              "acao": "sem_formulario_no_destino"})
                continue
            if fd_["id"] in ja:
                resumo["ja_existem"] += 1
                itens.append({"proc_origem": po, "proc_destino": pd_, "formulario": fd_["text"], "acao": "ja_existe"})
                continue
            corpo, perdidos = montar_corpo(raw, fd_, fd_["campos"], pd_)
            resumo["fichas"] += 1
            resumo["campos_perdidos"] += len(perdidos)
            itens.append({"proc_origem": po, "proc_destino": pd_, "formulario": fd_["text"], "acao": "gravar",
                          "perdidos": perdidos, "corpo": corpo,
                          "preenchidos": sum(1 for c in json.loads(corpo["valores"]) if str(c.get("valor") or "").strip())})
    return {"resumo": resumo, "itens": itens}


def gravar(destino, plano: dict, max_fichas: int | None = None) -> dict:
    """Executa o plano (so os itens 'gravar'). Falha numa ficha nao para as outras (P3)."""
    feitas, falhas = [], []
    for it in plano["itens"]:
        if it["acao"] != "gravar":
            continue
        if max_fichas is not None and len(feitas) >= max_fichas:
            break
        try:
            r = destino.criar_ficha_processo(it["corpo"])
            feitas.append({"proc_destino": it["proc_destino"], "formulario": it["formulario"],
                           "id": ((r or {}).get("object") or {}).get("id")})
        except Exception as e:  # noqa: BLE001
            falhas.append({"proc_destino": it["proc_destino"], "formulario": it["formulario"], "erro": str(e)[:300]})
    return {"gravadas": feitas, "falhas": falhas}

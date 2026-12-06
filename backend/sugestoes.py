# -*- coding: utf-8 -*-
"""backend/sugestoes.py - as regras do escritorio aplicadas na hora da transposicao.

TRES NIVEIS (decisao do Felipe, 2026-11-18):
  automatica : deterministica, nao inventa dado; roda sozinha (o usuario pode desmarcar)
  sugerida   : preenche o que a origem deixou vazio com o que o escritorio costuma por; so roda se o usuario ACEITAR
  pergunta   : nao muda nada; avisa que ha caso para o humano decidir (urgencia maxima, percentual vazio...)

ENTRADA : a sessao (processos/clientes a gravar) e o arquivo de regras do par origem -> destino
          (config/regras/<origem>__<destino>.json; sem ele, o do destino padrao rrodrigues)
PROCESSO: cada regra olha UMA coisa e devolve as colunas que mudam
SAIDA   : gerar() = o que mudaria (antes/depois, sem tocar na sessao); aplicar() = muda a sessao local
TELEMETRIA: por regra, quantas linhas mudaram e ate 3 exemplos; log em sessao["regras_aplicadas"]
FALLBACK (P3): arquivo de regras ausente/invalido -> nenhuma regra (a transposicao segue como antes);
               uma regra que quebra e' pulada e relatada, as outras seguem
IDEMPOTENTE: aplicar() duas vezes nao muda nada na segunda

POR QUE EXISTE (2026-11-18)
  A comparacao SEEACONCE/SINTRACONDCE -> rrodrigues (base conhecimento/) mostrou o que o escritorio faz sempre igual ao
  assumir um caso. As evidencias de cada regra estao no arquivo do par e em conhecimento/transposicao/.
"""
from __future__ import annotations

import copy
import json
import re
import time
import unicodedata

import config

DIR_REGRAS = config.CONFIG_DIR / "regras"

# "REF AO ID 66 DO SINTRACONDCE." e variantes que o escritorio ja escreve
_RE_REF = re.compile(r"^\s*(?:REAUTUA[CÇ][AÃ]O\s+DO\s+ID\s+\d+\.\s*)?(?:RELATIVO|REFERENTE|REF\.?)\s+AO\s+ID\s+\d+", re.I)
# e-mail e telefone (so o VALOR; a palavra "telefone" sozinha e' fato do caso e fica)
_RE_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_RE_FONE = re.compile(
    r"(?<!\d)(?<!\d\.)(?:"
    r"(?:\+?55\s?)?\(\d{2}\)\s?9?\s?\d{4}[-\s]?\d{4}"               # (85) 99999-9999 | (85) 3333-4444
    r"|(?:\+?55\s?)?\d{2}\s?9\s?\d{4}[-\s]?\d{4}"                      # 85 99999-9999 | 85 9 9999-9999 | 85988887777
    r"|(?!(?:19|20)\d{2}-(?:19|20)\d{2})9?\d{4}-\d{4}"                      # 99999-9999 (nao confundir com 2023-2024)
    r"|[1-9]{2}9\d{8})(?!\d|\.\d)")                                        # 85999999999
_RE_ROTULO = re.compile(r"(?:TELEFONE|TEL\.?|CELULAR|WHATSAPP|WHATS|E-?MAIL)\s*(?:D[EOA]S?\s+[A-ZÀ-Ú ]{2,30}?)?\s*[:\-–]?\s*$", re.I)
# sinais no TEXTO do caso (sem acento, maiusculo)
_RE_TRAB = re.compile(r"\b(FGTS|CLT|RESCIS\w*|TRCT|CTPS|HORAS? EXTRAS?|AVISO PREVIO|CCT|RECLAMANTE|RECLAMADA?|JUSTA CAUSA|VERBAS|TRABALHISTA)\b")
_RE_PREV = re.compile(r"\b(INSS|APOSENTADORIA|BENEFICIO|CNIS|PENSAO POR MORTE|AUXILIO|LOAS|BPC|SEGURADO|INCAPACIDADE)\b")

NIVEL = {
    "mapa_situacao": "automatica", "mapa_tipo_acao": "automatica", "mapa_local_fisico": "automatica", "descartar_etiqueta": "automatica",
    "referencia_origem": "automatica", "observacao_sem_telefone_email": "automatica", "observacao_maiuscula": "automatica",
    "honorario_fixo_repete_percentual": "automatica", "cliente_por_extenso": "automatica",
    "sugerir_tipo_trabalhista": "sugerida", "sugerir_qualificacao_polo": "sugerida", "sugerir_local_fisico_nao": "sugerida",
    "sugerir_sem_urgencia": "sugerida", "sugerir_etapa": "sugerida",
    "perguntar_situacao_sem_mapa": "pergunta", "perguntar_urgencia_maxima": "pergunta", "perguntar_honorario_percentual_vazio": "pergunta",
}
# ordem importa: os mapas antes das sugestoes (que leem situacao/tipo), o tipo antes da qualificacao, a observacao por ultimo
ORDEM = ["mapa_situacao", "mapa_tipo_acao", "mapa_local_fisico", "descartar_etiqueta",
         "sugerir_tipo_trabalhista", "sugerir_qualificacao_polo", "sugerir_local_fisico_nao", "sugerir_sem_urgencia", "sugerir_etapa",
         "honorario_fixo_repete_percentual", "cliente_por_extenso",
         "referencia_origem", "observacao_sem_telefone_email", "observacao_maiuscula",
         "perguntar_situacao_sem_mapa", "perguntar_urgencia_maxima", "perguntar_honorario_percentual_vazio"]
TITULOS = {
    "mapa_situacao": ("Situação da origem → situação do escritório", "Termos de situação que o rrodrigues não tem viram o termo que o escritório usa."),
    "mapa_tipo_acao": ("Tipo de ação da origem → tipo do escritório", "A categoria da origem é mantida."),
    "mapa_local_fisico": ("Local físico: EXISTENTE/INEXISTENTE → SIM/NÃO", "O destino usa SIM, NÃO e AVALIAR."),
    "descartar_etiqueta": ("Descartar etiqueta de status da origem", "Etiqueta que só existe para o fluxo do sindicato; o escritório não a leva."),
    "referencia_origem": ("Abrir a observação com a referência ao id da origem",
                          "O escritório escreve REF AO ID <n> DO <ORIGEM>. no início: é a chave que liga o caso ao do sindicato."),
    "observacao_sem_telefone_email": ("Tirar telefone e e-mail da observação",
                                      "Dado de atendimento do sindicato; o escritório não o repete. Só o número/endereço sai: a palavra "
                                      "\"telefone\" dentro de um fato do caso fica."),
    "observacao_maiuscula": ("Observação em MAIÚSCULAS", "O escritório escreve em caixa alta (97–100% dos casos medidos)."),
    "honorario_fixo_repete_percentual": ("Zerar o honorário fixo que repete o percentual",
                                         "O sindicato lança 20 também no campo fixo (cópia do percentual); no escritório o fixo é 0."),
    "cliente_por_extenso": ("Cliente coletivo pela razão social por extenso", "A origem usa a sigla; o escritório usa a razão social cadastrada."),
    "sugerir_tipo_trabalhista": ("Tipo de ação vazio → RECLAMAÇÃO TRABALHISTA INDIVIDUAL",
                                 "Só quando a categoria ou o texto é trabalhista (e não previdenciário). Preenche também a categoria D. DO TRABALHO se estiver vazia."),
    "sugerir_qualificacao_polo": ("Qualificação vazia → RECLAMANTE / RECLAMADO(A)", "Só em caso trabalhista; bloqueia a gravação quando falta."),
    "sugerir_local_fisico_nao": ("Local físico vazio → NÃO", "Casos individuais: NÃO em 89%. Nos casos coletivos do sindicato o escritório deixa vazio, então não sugere."),
    "sugerir_sem_urgencia": ("Sem etiqueta de urgência → acrescentar SEM URGÊNCIA", "Padrão do escritório (62% dos casos), ao lado das outras etiquetas; a urgência da origem NÃO é mexida."),
    "sugerir_etapa": ("Etapa vazia → etapa padrão pela situação", "A gravação exige Etapa e a origem quase nunca a tem."),
    "perguntar_situacao_sem_mapa": ("Situação sem tradução definida", "Decidir caso a caso na aba Processos."),
    "perguntar_urgencia_maxima": ("URGÊNCIA MÁXIMA da origem", "O escritório costuma reavaliar (20 dos 26 casos medidos viraram SEM URGÊNCIA)."),
    "perguntar_honorario_percentual_vazio": ("Honorário percentual vazio", "20 nos casos trabalhistas, 30 no previdenciário: não dá para decidir sozinho."),
}


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


# ------------------------------------------------------------------ arquivo de regras
def regras_do_par(origem: str | None, destino: str | None) -> dict:
    """Regras do par; sem arquivo para o destino, vale o do destino padrao (todos os destinos seguem o padrao do rrodrigues)."""
    candidatos = []
    if origem and destino:
        candidatos.append(DIR_REGRAS / ("%s__%s.json" % (origem, destino)))
    if origem:
        candidatos.append(DIR_REGRAS / ("%s__%s.json" % (origem, config.DESTINO)))
    for p in candidatos:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict) and isinstance(d.get("regras"), dict):
                return d
        except (OSError, ValueError):
            continue
    return {}


# ------------------------------------------------------------------ as regras (cada uma devolve {coluna: novo valor})
def _referencia(row, ctx, cfg):
    pid = ctx.get("proc_id")
    obs = str(row.get("Observacoes_Processo") or "")
    if pid is None or _RE_REF.match(obs):
        return {}
    prefixo = str(cfg.get("formato") or "REF AO ID {id} DO {ORIGEM}.").format(id=pid, ORIGEM=ctx["ORIGEM"])
    return {"Observacoes_Processo": (prefixo + " " + obs.strip()).strip()}


def _tirar_contato(texto: str) -> str:
    def corta(rx, t):
        out, pos = [], 0
        for m in rx.finditer(t):
            antes = t[pos:m.start()]
            r = _RE_ROTULO.search(antes)
            if r:
                antes = antes[:r.start()]           # leva junto o rotulo ("TELEFONE:") que so existia para o valor
            out.append(antes)
            pos = m.end()
        out.append(t[pos:])
        return "".join(out)
    t = corta(_RE_EMAIL, texto)
    t = corta(_RE_FONE, t)
    t = re.sub(r"\(\s*\)", "", t)                                      # parenteses que ficaram vazios
    t = re.sub(r"\s{2,}", " ", re.sub(r"\s+([.,;:])", r"\1", t)).strip(" -–,;:")
    return t.strip()


def _sem_contato(row, ctx, cfg):
    obs = str(row.get("Observacoes_Processo") or "")
    if not obs or not (_RE_EMAIL.search(obs) or _RE_FONE.search(obs)):
        return {}
    novo = _tirar_contato(obs)
    return {"Observacoes_Processo": novo} if novo != obs else {}


def _maiuscula(row, ctx, cfg):
    obs = str(row.get("Observacoes_Processo") or "")
    novo = obs.upper()
    return {"Observacoes_Processo": novo} if novo != obs else {}


def _fixo_repete(row, ctx, cfg):
    fixo, perc = str(row.get("Honorario_Fixo") or "").strip(), str(row.get("Honorario_Percentual") or "").strip()
    valores = {str(v) for v in (cfg.get("valores") or ["20"])}
    if fixo and fixo == perc and fixo in valores:
        return {"Honorario_Fixo": "0"}
    return {}


def _cliente_extenso(row, ctx, cfg):
    mapa = {str(k).strip().upper(): v for k, v in (cfg.get("mapa") or {}).items()}
    out = {}
    for col in ("Cliente_01", "Cliente_02"):
        v = str(row.get(col) or "").strip()
        if v.upper() in mapa and mapa[v.upper()] != v:
            out[col] = mapa[v.upper()]
    return out


def _mapa_coluna(coluna):
    """Troca o valor de UMA coluna por um mapa {termo da origem: termo do escritorio} (sem acento/caixa)."""
    def f(row, ctx, cfg):
        mapa = {_n(k): v for k, v in (cfg.get("mapa") or {}).items()}
        atual = str(row.get(coluna) or "")
        novo = mapa.get(_n(atual)) if atual.strip() else None
        return {coluna: novo} if novo is not None and novo != atual else {}
    return f


def _descartar_etiqueta(row, ctx, cfg):
    alvo = {_n(t) for t in (cfg.get("termos") or [])}
    atual = str(row.get("Etiquetas") or "")
    if not atual or not alvo:
        return {}
    partes = [p.strip() for p in atual.split(";") if p.strip()]
    ficam = [p for p in partes if _n(p) not in alvo]
    return {"Etiquetas": "; ".join(ficam)} if len(ficam) != len(partes) else {}


def _trabalhista_por_cadastro(row) -> bool:
    return "TRABALH" in _n(row.get("Tipo_Acao")) or "TRABALHO" in _n(row.get("Categoria_Tipo_Acao"))


def _sug_tipo(row, ctx, cfg):
    if str(row.get("Tipo_Acao") or "").strip():
        return {}
    texto = _n(row.get("Observacoes_Processo"))
    cat = _n(row.get("Categoria_Tipo_Acao"))
    trab = "TRABALHO" in cat or bool(_RE_TRAB.search(texto))
    prev = "PREVIDENCI" in cat or bool(_RE_PREV.search(texto))
    if not trab or (prev and "TRABALHO" not in cat):
        return {}                                    # previdenciario ou sem sinal: fica para o humano
    out = {"Tipo_Acao": str(cfg.get("tipo") or "RECLAMAÇÃO TRABALHISTA INDIVIDUAL")}
    if not str(row.get("Categoria_Tipo_Acao") or "").strip():
        out["Categoria_Tipo_Acao"] = str(cfg.get("categoria") or "D. DO TRABALHO")
    return out


def _sug_qualificacao(row, ctx, cfg):
    if not _trabalhista_por_cadastro(row):
        return {}
    out = {}
    for nome, qual in (("Cliente_01", "Qualificacao_do_Cliente_01"), ("Cliente_02", "Qualificacao_do_Cliente_02")):
        if str(row.get(nome) or "").strip() and not str(row.get(qual) or "").strip():
            out[qual] = "RECLAMANTE"
    for nome, qual in (("Parte_Adversa_01", "Qualificacao_Parte_Adversa_01"), ("Parte_Adversa_02", "Qualificacao_Parte_Adversa_02")):
        if str(row.get(nome) or "").strip() and not str(row.get(qual) or "").strip():
            out[qual] = "RECLAMADO(A)"
    return out


def _sug_local(row, ctx, cfg):
    if str(row.get("Local_Fisico") or "").strip():
        return {}
    # caso COLETIVO do sindicato: o escritorio deixa o local fisico vazio (25 de 35 pares); so o individual tem NAO (17 de 19)
    if _n(row.get("Tipo_Acao")) in {_n(x) for x in (cfg.get("exceto_tipos") or [])} or             any(_n(x) in _n(row.get("Cliente_01")) for x in (cfg.get("exceto_clientes") or []) if str(x).strip()):
        return {}
    return {"Local_Fisico": str(cfg.get("valor") or "NÃO")}


def _sug_urgencia(row, ctx, cfg):
    """SEM URGENCIA. Dois modos medidos (config 'modo'):
      so_vazio   : so quando o caso nao tem etiqueta nenhuma (SEEACONCE: o escritorio nao leva as etiquetas de status da origem e
                   acrescentar errou 55 de 63; so_vazio acertou 8 de 13)
      acrescentar: ao lado das outras etiquetas quando nao ha etiqueta de urgencia (SINTRACONDCE: NATUREZA COLETIVA + SEM URGENCIA
                   em 25 de 25 pares; acerto 76% contra 17% do so_vazio)
    URGENCIA MAXIMA da origem nunca e' mexida (vira pergunta)."""
    atual = str(row.get("Etiquetas") or "")
    partes = [x.strip() for x in atual.split(";") if x.strip()]
    valor = str(cfg.get("valor") or "SEM URGÊNCIA")
    if any("URGENCIA" in _n(x) for x in partes):
        return {}
    if partes and cfg.get("modo", "so_vazio") != "acrescentar":
        return {}
    return {"Etiquetas": "; ".join(partes + [valor])}


def _sug_etapa(row, ctx, cfg):
    if str(row.get("Etapa") or "").strip():
        return {}
    por = {_n(k): v for k, v in (cfg.get("por_situacao") or {}).items()}
    return {"Etapa": por.get(_n(row.get("Situacao")), str(cfg.get("padrao") or "AG. DESPACHO INICIAL"))}


# perguntas: devolvem {"?": ...} so para CONTAR e dar exemplo; nunca mudam a linha
def _perg_situacao(row, ctx, cfg):
    termos = {_n(t) for t in (cfg.get("termos") or [])}
    return {"Situacao": row.get("Situacao")} if _n(row.get("Situacao")) in termos else {}


def _perg_urgencia(row, ctx, cfg):
    return {"Etiquetas": row.get("Etiquetas")} if "URGENCIA MAXIMA" in _n(row.get("Etiquetas")) else {}


def _perg_percentual(row, ctx, cfg):
    return {"Honorario_Percentual": row.get("Honorario_Percentual")} if not str(row.get("Honorario_Percentual") or "").strip() else {}


FUNCOES = {"mapa_situacao": _mapa_coluna("Situacao"), "mapa_tipo_acao": _mapa_coluna("Tipo_Acao"), "mapa_local_fisico": _mapa_coluna("Local_Fisico"),
           "descartar_etiqueta": _descartar_etiqueta, "referencia_origem": _referencia, "observacao_sem_telefone_email": _sem_contato,
           "observacao_maiuscula": _maiuscula, "honorario_fixo_repete_percentual": _fixo_repete, "cliente_por_extenso": _cliente_extenso,
           "sugerir_tipo_trabalhista": _sug_tipo, "sugerir_qualificacao_polo": _sug_qualificacao, "sugerir_local_fisico_nao": _sug_local,
           "sugerir_sem_urgencia": _sug_urgencia, "sugerir_etapa": _sug_etapa,
           "perguntar_situacao_sem_mapa": _perg_situacao, "perguntar_urgencia_maxima": _perg_urgencia,
           "perguntar_honorario_percentual_vazio": _perg_percentual}


# ------------------------------------------------------------------ nucleo
def _contexto(sessao: dict) -> dict:
    org = str(sessao.get("origem") or "")
    por_linha = {}
    for c in sessao.get("consolidado") or []:
        pr = c.get("processo") or {}
        por_linha[str(pr.get("Id"))] = c.get("proc_id")
    return {"origem": org, "ORIGEM": org.upper(), "proc_por_linha": por_linha}


def _quais(cfg: dict, desativar, aceitar) -> tuple[list, set]:
    """(regras do arquivo na ordem, as que MUDAM a sessao): automaticas nao desmarcadas + sugeridas aceitas."""
    regs = cfg.get("regras") or {}
    todas = [n for n in ORDEM if isinstance(regs.get(n), dict)]
    des, ace = set(desativar or []), set(aceitar or [])
    ligadas = {n for n in todas if (NIVEL[n] == "automatica" and regs[n].get("ativa", True) and n not in des)
               or (NIVEL[n] == "sugerida" and regs[n].get("ativa", True) and n in ace)}
    return todas, ligadas


def _passar(sessao: dict, cfg: dict, todas: list, ligadas: set, aplicar: bool) -> dict:
    """Roda as regras. aplicar=False trabalha numa copia. Regra desligada so e' PREVISTA (conta e exemplifica, sem mudar a linha)."""
    alvo = sessao if aplicar else copy.deepcopy(sessao)
    ctx0 = _contexto(alvo)
    res = {n: {"n_linhas": 0, "exemplos": [], "erros": []} for n in todas}
    linhas = [r for r in (alvo.get("processos") or []) if not r.get("_ja_existe")]
    for row in linhas:
        ctx = dict(ctx0, proc_id=ctx0["proc_por_linha"].get(str(row.get("Id"))))
        for n in todas:
            if aplicar and n not in ligadas and NIVEL[n] != "pergunta":
                continue                      # ao aplicar, so o que esta ligado (e as perguntas, que so contam)
            try:
                mud = FUNCOES[n](row, ctx, cfg["regras"][n])
            except Exception as e:  # noqa: BLE001 - uma regra quebrada nao derruba as outras
                res[n]["erros"].append(str(e)[:80])
                continue
            if mud:
                res[n]["n_linhas"] += 1
                if len(res[n]["exemplos"]) < 3:
                    res[n]["exemplos"].append({"id": row.get("Id"), "antes": {k: row.get(k) for k in mud}, "depois": dict(mud)})
                if n in ligadas and NIVEL[n] != "pergunta":
                    row.update(mud)
    # clientes: so a regra do nome por extenso
    if "cliente_por_extenso" in ligadas:
        mapa = {str(k).strip().upper(): v for k, v in (cfg["regras"]["cliente_por_extenso"].get("mapa") or {}).items()}
        for c in alvo.get("clientes") or []:
            v = str(c.get("nome_completo_razao_social") or "").strip()
            if not c.get("_ja_existe") and v.upper() in mapa and mapa[v.upper()] != v:
                c["nome_completo_razao_social"] = mapa[v.upper()]
                res["cliente_por_extenso"]["n_linhas"] += 1
    if aplicar:   # o consolidado guarda copia do processo: acompanha (por Id)
        por_id = {str(r.get("Id")): r for r in linhas}
        for c in alvo.get("consolidado") or []:
            pr = c.get("processo")
            if isinstance(pr, dict) and str(pr.get("Id")) in por_id:
                pr.update({k: v for k, v in por_id[str(pr.get("Id"))].items() if not k.startswith("_")})
    return res


def gerar(sessao: dict, desativar=(), aceitar=()) -> dict:
    """O que as regras fariam (sem tocar na sessao) - para a tela mostrar antes de aplicar."""
    cfg = regras_do_par(sessao.get("origem"), sessao.get("destino"))
    if not cfg:
        return {"par": None, "regras": [], "aviso": "sem regras para este par (a transposicao segue como antes)"}
    todas, ligadas = _quais(cfg, desativar, aceitar)
    rel = _passar(sessao, cfg, todas, ligadas, aplicar=False) if todas else {}
    itens = []
    for n in todas:
        titulo, desc = TITULOS.get(n, (n, ""))
        r = rel.get(n) or {}
        itens.append({"regra": n, "nivel": NIVEL[n], "titulo": titulo, "descricao": desc, "evidencia": cfg["regras"][n].get("evidencia", ""),
                      "ativa": n in ligadas, "n_linhas": r.get("n_linhas", 0), "exemplos": r.get("exemplos", []), "erros": r.get("erros", [])})
    return {"par": cfg.get("par"), "regras": itens}


def aplicar(sessao: dict, desativar=(), aceitar=()) -> dict:
    """Aplica na sessao local: automaticas (menos as desmarcadas) + sugestoes aceitas. Idempotente. Perguntas so sao contadas."""
    cfg = regras_do_par(sessao.get("origem"), sessao.get("destino"))
    if not cfg:
        return {"par": None, "aplicadas": {}, "perguntas": {}, "n_alteracoes": 0}
    todas, ligadas = _quais(cfg, desativar, aceitar)
    rel = _passar(sessao, cfg, todas, ligadas, aplicar=True)
    quando = time.strftime("%Y-%m-%d %H:%M:%S")
    log = sessao.setdefault("regras_aplicadas", [])
    aplicadas = {n: r for n, r in rel.items() if n in ligadas}
    perguntas = {n: r for n, r in rel.items() if NIVEL[n] == "pergunta" and r["n_linhas"]}
    for n, r in aplicadas.items():
        if r["n_linhas"]:
            log.append({"regra": n, "nivel": NIVEL[n], "n_linhas": r["n_linhas"], "quando": quando})
    return {"par": cfg.get("par"), "aplicadas": aplicadas, "perguntas": perguntas,
            "n_alteracoes": sum(r["n_linhas"] for r in aplicadas.values())}

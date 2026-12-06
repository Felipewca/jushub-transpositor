"""Mapeamento NEXTT (origem) -> colunas dos templates de import (destino).

Dois mapeamentos:
  - map_processo(detalhe, vocab)  -> dict com as 35 colunas de template_processos.xlsx
  - map_cliente(pessoa, vocab)    -> dict com as 42 colunas de template_clientes.xlsx

Os cabecalhos abaixo sao copiados LITERALMENTE dos templates (inclui o typo
"Data_Pescricao" presente no template original de processos). xlsx_io valida em
runtime se ainda batem com o arquivo .xlsx (avisa se houver drift).

Campos de vocabulario (por nome) passam por Vocabulario.reconciliar antes de sair.
"""
from __future__ import annotations

import html
import re
from typing import Any

from vocabulario import Vocabulario, _coerce

# Cabecalhos EXATOS dos templates (ordem das colunas) ----------------------
COLS_CLIENTES = [
    "tipo_de_pessoa", "nome_completo_razao_social", "apelido_nome_fantasia",
    "cpf_cnpj", "rg_inscricao_estadual", "orgao_emissor", "data_de_nascimento",
    "data_de_obito", "estado_civil", "nacionalidade", "profissao", "sexo", "ctps",
    "ctps_serie", "nit_pis_pasep", "titulo_numero", "titulo_zona", "titulo_sessao",
    "cnh", "passaporte", "reservista", "nome_pai", "nome_mae", "observacoes",
    "telefone_1", "telefone_tipo_1", "nome_telefone_1", "telefone_2",
    "telefone_tipo_2", "nome_telefone_2", "telefone_3", "telefone_tipo_3",
    "nome_telefone_3", "email", "responsavel_cliente", "cep", "uf", "cidade",
    "bairro", "logradouro", "numero", "complemento",
]
COLS_PROCESSOS = [
    "Id", "Data_Abertura", "Data_Pescrição", "Valor_Causa", "Honorario_Fixo",
    "Honorario_Percentual", "Status_Julgamento", "Etiquetas", "Numero_Processo_CNJ",
    "Numero_Administrativo", "Numero_Tribunal", "Cliente_01",
    "Qualificacao_do_Cliente_01", "Cliente_02", "Qualificacao_do_Cliente_02",
    "Parte_Adversa_01", "Qualificacao_Parte_Adversa_01", "Parte_Adversa_02",
    "Qualificacao_Parte_Adversa_02", "Advogados", "Equipe_Processo",
    "Advogado_Parte_Adversa", "Colaborador", "Unidade", "Situacao",
    "Categoria_Tipo_Acao", "Tipo_Acao", "Comarca", "Vara", "Tribunal",
    "Local_Fisico", "Observacoes_Processo", "Motivo_Etapa", "Etapa",
    "Data_Encerramento",
]

# IBGE codigo de estado -> UF (para derivar uf a partir de cidade.codIbge)
_UF_POR_COD = {
    "11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP",
    "17": "TO", "21": "MA", "22": "PI", "23": "CE", "24": "RN", "25": "PB",
    "26": "PE", "27": "AL", "28": "SE", "29": "BA", "31": "MG", "32": "ES",
    "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
    "51": "MT", "52": "GO", "53": "DF",
}


# ---- helpers --------------------------------------------------------------
def _data(v: Any) -> str:
    """ISO '2026-06-26T00:00:00' -> '26/06/2026'. None/'' -> ''."""
    if not v:
        return ""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(v))
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else str(v)


def _num(v: Any) -> str:
    """Numero para a planilha de importacao, no formato que o NEXTT LE (pt-BR).

    O destino interpreta o PONTO como separador de milhar: "9000.0" virava 90000 e "30.0" virava 300
    (conferido nos 57 processos gravados em apresentacao em 2026-11-16: honorarios x10). Inteiro vai sem
    casa decimal ("9000"); fracionario com virgula e 2 casas ("1234,50")."""
    if v is None or v == "":
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f):
        return str(int(f))
    return ("%.2f" % f).replace(".", ",")


def _strip_html(v: Any) -> str:
    if not v:
        return ""
    txt = re.sub(r"<[^>]+>", " ", str(v))
    txt = html.unescape(txt)  # &Ccedil; &Atilde; &quot; &nbsp; etc. -> caracteres reais
    return re.sub(r"\s+", " ", txt).strip()


def _uf(cidade: dict | None) -> str:
    if not isinstance(cidade, dict):  # NEXTT as vezes manda cidade como string
        return ""
    cod = str(cidade.get("codIbge") or "")[:2]
    if cod in _UF_POR_COD:
        return _UF_POR_COD[cod]
    est = str(cidade.get("estadosCodEstados") or "")
    return _UF_POR_COD.get(est, "")


def _adv_fmt(adv: dict) -> str:
    """Advogado -> 'NOME - OAB/UF numero'."""
    nome = adv.get("razaoSocial") or adv.get("nomeFantasia") or ""
    oab = adv.get("oab")
    uf = _uf(adv.get("cidade"))
    if oab:
        return f"{nome} - OAB/{uf} {oab}".strip()
    return nome


def _join(itens: list[str], sep: str = "; ") -> str:
    return sep.join([i for i in itens if i])


# Situacao: o destino separa ADMINISTRATIVO vs JUDICIAL, a origem nao. O sinal
# (validado no acervo SEEACONCE 2026-06-30): COM numero CNJ -> judicial; SEM -> administrativo.
#   SOBRESTADO 12/12 sem CNJ (admin) · EXEC. SENTENCA 27/27 com CNJ (judicial) ·
#   EM MESA 110 sem / 82 com -> split por processo. Por isso e regra no mapper (nao
#   da p/ ser term->term no vocabulario). As demais (EXEC.SENTENCA, TRAMITACAO*) sao
#   map estatico no vocabulario_map.json.
_CNJ_RE = re.compile(r"\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}")
_SITUACAO_CNJ_SPLIT = {
    "EM MESA": ("EM MESA ADMINISTRATIVO", "EM MESA JUDICIAL"),
    "SOBRESTADO": ("SOBRESTADO ADMINISTRATIVO", "SOBRESTADO JUDICIAL"),
}


def _tem_cnj(p: dict) -> bool:
    return bool(_CNJ_RE.search(str(p.get("numero") or ""))) or bool(p.get("cnj"))


def _resolver_situacao(sit, tem_cnj: bool):
    """Aplica o split ADMINISTRATIVO/JUDICIAL para as situacoes que o destino divide.
    Demais situacoes passam inalteradas (resolvidas depois pelo vocabulario)."""
    par = _SITUACAO_CNJ_SPLIT.get((_coerce(sit) or "").strip().upper())
    if par:
        return par[1] if tem_cnj else par[0]
    return sit


# Qualificacao POLO: a origem usa ATIVO/PASSIVO (polo), o destino usa termos por AREA.
# Trabalhista -> RECLAMANTE/RECLAMADO(A); civel/geral -> AUTOR(A)/RÉU (todos confirmados
# no destino). A AREA vem do tipo_acao (mapeado/origem). ~85% do acervo SEEACONCE e
# trabalhista. 'Autor'/'Réu' explicitos nao sao polo -> passam e o vocabulario casa.
_POLO = {
    "ATIVO":   ("RECLAMANTE", "AUTOR(A)"),     # (trabalhista, civel)
    "ATIVIO":  ("RECLAMANTE", "AUTOR(A)"),     # typo de ATIVO
    "PASSIVO": ("RECLAMADO(A)", "RÉU"),
}


# Marcadores de area NAO-trabalhista no tipo_acao (mapeado tem '/ D. <CATEGORIA>')
_NAO_TRAB = ("D. CIVIL", "D. DE FAMÍLIA", "D. PENAL", "D. PREVIDENCIÁRIO", "D. DO CONSUMIDOR",
             "D. ADMINISTRATIVO", "D. CONSTITUCIONAL", "D. SINDICAL", "D. TRIBUTÁRIO",
             "D. EMPRESARIAL", "D. FALIMENTAR", "CÍVEL", "PENAL", "FAMÍLIA", "PREVIDENC",
             "CONSUMIDOR", "ADMINISTRATIV", "CONSTITUCIONAL", "BANCÁRIO", "DIVORCIO", "INTERDI")


def _area_trabalhista(tipo_mapeado, tipo_orig, categoria) -> bool:
    """Trabalhista? Default p/ os tenants-sindicato (SEEACONCE/SINTRACONDCE): tipo
    INDETERMINADO -> trabalhista. So vira civel/geral se o tipo for EXPLICITAMENTE
    nao-trabalhista. (Se um dia entrar um tenant nao-sindicato, tornar isto config.)"""
    blob = " ".join(str(x or "") for x in (tipo_mapeado, tipo_orig, categoria)).upper().strip()
    if ("D. DO TRABALHO" in blob) or ("TRABALH" in blob) or ("RECLAMA" in blob):
        return True
    if any(m in blob for m in _NAO_TRAB):
        return False
    return True  # indeterminado (ex.: tipo vazio) -> trabalhista (acervo de sindicato)


def _resolver_qualificacao(qual, trabalhista: bool):
    """ATIVO/PASSIVO -> RECLAMANTE/RECLAMADO(A) (trabalhista) ou AUTOR(A)/RÉU (civel).
    Demais qualificacoes passam inalteradas (resolvidas depois pelo vocabulario)."""
    par = _POLO.get((_coerce(qual) or "").strip().upper())
    if par:
        return par[0] if trabalhista else par[1]
    return qual


# ---- PROCESSO -------------------------------------------------------------
def map_processo(detalhe: dict, vocab: Vocabulario, id_linha: int = 1,
                 overrides: dict | None = None) -> dict:
    """object do Processo/Item -> linha de template_processos.

    overrides: valores FIXOS do destino que sobrepoem o mapeado (ex.:
    {'Unidade': 'MATRIZ SOBRAL', 'Advogados': 'Ranulfo Rodrigues', 'Colaborador': '...'}).
    """
    p = detalhe.get("processo", detalhe)
    clientes = detalhe.get("clientes", []) or []
    adversas = detalhe.get("partesContrarias", []) or []
    advogados = detalhe.get("advogados", []) or []
    adv_adversa = detalhe.get("advogadosPartesAdversas", []) or []
    colaboradores = detalhe.get("colaborador", []) or []
    equipe = detalhe.get("equipe", []) or []
    etiquetas = detalhe.get("etiqueta", []) or []

    # tipo_acao: o de-para usa a string LEGIVEL "NOME / D. CATEGORIA" (igual ao Select2),
    # mas o IMPORT casa o tipo SO pelo NOME (a categoria vai na coluna propria). Por isso
    # split: NOME -> Tipo_Acao; CATEGORIA -> Categoria_Tipo_Acao (sobrepoe o map de categoria).
    _tipo_full = vocab.reconciliar("tipo_acao", p.get("descricaoTipoAcao"))
    _tipo_nome, _sep, _tipo_cat = (_tipo_full or "").rpartition(" / ")
    if not _sep:  # sem ' / ' -> nao tem categoria embutida
        _tipo_nome, _tipo_cat = (_tipo_full or ""), ""
    _categoria = _tipo_cat.strip() or vocab.reconciliar(
        "categoria_tipo_acao", p.get("descricaoProcessoTipoAcaoCategoria"))
    # AREA do processo (p/ resolver o polo ativo/passivo da qualificacao)
    _trab = _area_trabalhista(_tipo_full, p.get("descricaoTipoAcao"),
                              p.get("descricaoProcessoTipoAcaoCategoria"))

    def cli_nome(i):
        return clientes[i].get("descricaoPessoa", "") if len(clientes) > i else ""

    # ATIVO/PASSIVO -> RECLAMANTE/..., EM MESA -> ADMIN/JUDICIAL: levam a ORIGEM ao vocabulario
    # PADRAO (o do rrodrigues), e o padrao vale para todo destino. Por isso valem sempre.
    # (Origem rrodrigues: os termos ja sao os padrao e estes atalhos nao encontram o que trocar.)
    _nativo = True

    def _qual(q):
        return _resolver_qualificacao(q, _trab) if _nativo else q

    def cli_qual(i):
        if len(clientes) <= i:
            return ""
        q = _qual(clientes[i].get("descricaoProcessoQualificacaoPartes"))
        return vocab.reconciliar("qualificacao", q)

    def adv_nome(i):
        return adversas[i].get("descricaoPessoa", "") if len(adversas) > i else ""

    def adv_qual(i):
        if len(adversas) <= i:
            return ""
        q = _qual(adversas[i].get("descricaoProcessoQualificacaoPartes"))
        return vocab.reconciliar("qualificacao", q)

    row = {
        "Id": id_linha,
        "Data_Abertura": _data(p.get("aberto") or p.get("dataCadastro")),
        "Data_Pescrição": _data(p.get("dataPrescricao")),
        "Valor_Causa": _num(p.get("valorCausa")),
        "Honorario_Fixo": _num(p.get("honorarioFixo")),
        "Honorario_Percentual": _num(p.get("honorarioPercentual")),
        "Status_Julgamento": p.get("descricaoProcessoStatusJulgamento") or "",
        "Etiquetas": _join([(e.get("text") or e.get("nome") or e.get("descricao")
                             or e.get("descricaoEtiqueta") or "") for e in etiquetas], "; "),
        "Numero_Processo_CNJ": p.get("numero") or "",
        "Numero_Administrativo": p.get("numeroAdministrativo") or "",
        "Numero_Tribunal": p.get("numeroTribunalEspecial") or "",
        "Cliente_01": cli_nome(0),
        "Qualificacao_do_Cliente_01": cli_qual(0),
        "Cliente_02": cli_nome(1),
        "Qualificacao_do_Cliente_02": cli_qual(1),
        "Parte_Adversa_01": adv_nome(0),
        "Qualificacao_Parte_Adversa_01": adv_qual(0),
        "Parte_Adversa_02": adv_nome(1),
        "Qualificacao_Parte_Adversa_02": adv_qual(1),
        "Advogados": _join([_adv_fmt(a) for a in advogados]),
        "Equipe_Processo": _join([e.get("razaoSocial") or e.get("nomeFantasia") or "" for e in equipe]),
        "Advogado_Parte_Adversa": _join([_adv_fmt(a) for a in adv_adversa]),
        "Colaborador": vocab.reconciliar(
            "colaborador",
            _join([c.get("razaoSocial") or c.get("nomeFantasia") or c.get("descricaoPessoa") or "" for c in colaboradores]),
        ),
        "Unidade": vocab.reconciliar("unidade", p.get("descricaoUnidade")),
        "Situacao": vocab.reconciliar("situacao", _resolver_situacao(p.get("descricaoSituacao"), _tem_cnj(p))
                                      if _nativo else p.get("descricaoSituacao")),
        "Categoria_Tipo_Acao": _categoria,
        "Tipo_Acao": _tipo_nome.strip(),
        "Comarca": vocab.reconciliar("comarca", p.get("descricaoProcessoComarca")),
        "Vara": vocab.reconciliar("vara", p.get("descricaoProcessoVara")),
        "Tribunal": vocab.reconciliar("tribunal", p.get("descricaoProcessoTribunal")),
        "Local_Fisico": vocab.reconciliar("local_fisico", p.get("descricaoProcessoLocal")),
        "Observacoes_Processo": _strip_html(p.get("observacoesProcesso")),
        "Motivo_Etapa": _strip_html(p.get("motivoEtapa")),
        "Etapa": vocab.reconciliar("etapa", p.get("etapaAtual") or detalhe.get("etapaAtual")),
        "Data_Encerramento": _data(p.get("dataEncerramento")),
    }
    # valores fixos do destino sobrepoem o mapeado (inclui blank explicito, ex.: Equipe="")
    for k, v in (overrides or {}).items():
        row[k] = v if v is not None else ""
    return row


# ---- CLIENTE / PESSOA -----------------------------------------------------
def map_cliente(pessoa: dict, vocab: Vocabulario | None = None) -> dict:
    """Modelo Pessoa completo (Pessoa/Item) -> linha de template_clientes."""
    cidade = pessoa.get("cidade") or {}
    doc = pessoa.get("documento") or pessoa.get("cpf") or pessoa.get("cnpj") or ""
    rg_ie = pessoa.get("rg") or pessoa.get("inscricaoEstadual") or ""
    return {
        "tipo_de_pessoa": pessoa.get("tipoPessoa") or "",
        "nome_completo_razao_social": pessoa.get("razaoSocial") or "",
        "apelido_nome_fantasia": pessoa.get("nomeFantasia") or "",
        "cpf_cnpj": doc,
        "rg_inscricao_estadual": rg_ie,
        "orgao_emissor": pessoa.get("orgaoEmissor") or "",
        "data_de_nascimento": _data(pessoa.get("dataNascimento")),
        "data_de_obito": _data(pessoa.get("dataObito")),
        "estado_civil": pessoa.get("estadoCivil") or "",
        "nacionalidade": pessoa.get("nacionalidade") or "",
        "profissao": pessoa.get("profissao") or "",
        "sexo": pessoa.get("sexo") or "",
        "ctps": pessoa.get("ctps") or "",
        "ctps_serie": pessoa.get("ctpsSerie") or "",
        "nit_pis_pasep": pessoa.get("nitPisPasep") or "",
        "titulo_numero": pessoa.get("tituloNumero") or "",
        "titulo_zona": pessoa.get("tituloZona") or "",
        "titulo_sessao": pessoa.get("tituloSessao") or "",
        "cnh": pessoa.get("cnh") or "",
        "passaporte": pessoa.get("passaporte") or "",
        "reservista": pessoa.get("certidaoReservista") or "",
        "nome_pai": pessoa.get("nomePai") or "",
        "nome_mae": pessoa.get("nomeMae") or "",
        "observacoes": _strip_html(pessoa.get("observacoes")),
        "telefone_1": pessoa.get("telefone1") or "",
        "telefone_tipo_1": "",
        "nome_telefone_1": pessoa.get("nomeContato1") or "",
        "telefone_2": pessoa.get("telefone2") or "",
        "telefone_tipo_2": "",
        "nome_telefone_2": pessoa.get("nomeContato2") or "",
        "telefone_3": pessoa.get("telefone3") or "",
        "telefone_tipo_3": "",
        "nome_telefone_3": pessoa.get("nomeContato3") or "",
        "email": pessoa.get("email") or "",
        "responsavel_cliente": "",
        "cep": pessoa.get("cep") or "",
        "uf": _uf(cidade),
        "cidade": cidade.get("nome") or "",
        "bairro": pessoa.get("bairro") or "",
        "logradouro": pessoa.get("rua") or "",
        "numero": pessoa.get("numero") or "",
        "complemento": pessoa.get("complemento") or "",
    }

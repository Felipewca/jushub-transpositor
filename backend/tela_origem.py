# -*- coding: utf-8 -*-
"""backend/tela_origem.py - o lado "Origem" da aba "Tela a tela": o processo como esta no NEXTT de origem e o que muda ate o destino.

ENTRADA : a sessao, o numero da linha e o RETRATO do processo na origem (guardado na mineracao, ou lido depois sob demanda)
PROCESSO: por campo, encadeia origem -> de-para (mapper + vocabulario + valores fixos do destino) -> linha como esta na
          revisao -> regras do escritorio simuladas (as mesmas do lado Destino, via tela._simular)
SAIDA   : um dict pronto para a tela desenhar (estagio 5, desinfeccao: e' material de revisao humana)
TELEMETRIA: cada retrato diz quando foi lido e de que jeito (na mineracao ou depois)
FALLBACK (P3): sem retrato -> estado 'sem_retrato'; origem que nao e' NEXTT -> 'sem_origem'; origem fora do ar -> 'erro'
IDEMPOTENTE: ler de novo substitui o retrato lido depois; o retrato da mineracao nunca e' substituido. Nunca grava no NEXTT.

O RETRATO E' UMA LISTA DO QUE PODE ENTRAR, nunca uma copia da resposta: o Processo/Item traz o cadastro inteiro de cada
advogado e colaborador, inclusive os campos de senha (senha, senhaGov) e documentos. Campo novo so entra se for posto aqui.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path

import config
import mapper
import sugestoes
import tela
from tela import _n, _txt
from vocabulario import _coerce

# ---- o retrato ------------------------------------------------------------
TEXTOS = (
    "numero", "numeroAdministrativo", "numeroTribunalEspecial", "aberto", "dataCadastro", "dataPrescricao", "dataEncerramento",
    "descricaoProcessoStatusJulgamento", "descricaoUnidade", "descricaoSituacao", "descricaoProcessoTipoAcaoCategoria",
    "descricaoTipoAcao", "descricaoProcessoComarca", "descricaoProcessoVara", "descricaoProcessoTribunal",
    "descricaoProcessoLocal", "observacoesProcesso", "motivoEtapa", "etapaAtual",
    "descricaoSistemaJudicialEletronico", "descricaoRitoProcessual", "dataAutuacao", "dataDistribuicao", "dataCitacaoInicial",
    "dataTransitoJulgado", "dataLiquidacao", "audienciaData", "audienciaHora", "periciaData", "periciaHora", "nomeJuiz",
    "probabilidadeExito",
)
NUMEROS = ("valorCausa", "honorarioFixo", "honorarioPercentual", "valorCondenacaoConciliacao", "valorContingencial",
           "valorLiquidacao", "valorProvisionado")
BOOLEANOS = ("cnj", "sigiloso")
LISTAS = {   # chave da lista no Processo/Item -> o que se guarda de cada item
    "clientes": ("descricaoPessoa", "descricaoProcessoQualificacaoPartes"),
    "partesContrarias": ("descricaoPessoa", "descricaoProcessoQualificacaoPartes"),
    "advogados": ("razaoSocial", "nomeFantasia", "oab"),
    "advogadosPartesAdversas": ("razaoSocial", "nomeFantasia", "oab"),
    "colaborador": ("razaoSocial", "nomeFantasia", "descricaoPessoa"),
    "equipe": ("razaoSocial", "nomeFantasia"),
    "etiqueta": ("text", "nome", "descricao", "descricaoEtiqueta"),
    "areasDireito": ("text",),
    "unidades": ("text",),
    "setores": ("text",),
    "equipes": ("text",),
}
CONTAGENS = ("movimentacao", "membrosExternos")


def _escalar(v):
    """So texto, numero ou booleano. O NEXTT as vezes manda {id, descricao} no lugar do texto: fica a descricao."""
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, dict):
        t = _coerce(v)
        return t if isinstance(t, str) else ""
    return ""


def retrato(detalhe: dict) -> dict:
    """Processo/Item -> so os campos da tela, no MESMO formato (o mapper roda em cima do retrato)."""
    p = detalhe.get("processo") or {}
    proc = {}
    for k in TEXTOS:
        v = _escalar(p.get(k))
        if v not in (None, ""):
            proc[k] = v
    for k in NUMEROS:
        v = p.get(k)
        if isinstance(v, (int, float, str)) and not isinstance(v, bool) and v != "":
            proc[k] = v
    for k in BOOLEANOS:
        if p.get(k):
            proc[k] = True
    out = {"processo": proc}
    etapa = _escalar(detalhe.get("etapaAtual"))
    if etapa:
        out["etapaAtual"] = etapa
    for lista, chaves in LISTAS.items():
        itens = []
        for x in detalhe.get(lista) or []:
            if not isinstance(x, dict):
                continue
            it = {}
            for k in chaves:
                v = _escalar(x.get(k))
                if v not in (None, ""):
                    it[k] = v
            c = x.get("cidade")                       # so para a UF da OAB
            if lista in ("advogados", "advogadosPartesAdversas") and isinstance(c, dict):
                it["cidade"] = {k: _escalar(c.get(k)) for k in ("codIbge", "estadosCodEstados") if c.get(k)}
            itens.append(it)
        if itens:
            out[lista] = itens
    for k in CONTAGENS:
        v = detalhe.get(k)
        if isinstance(v, list) and v:
            out["_n_" + k] = len(v)
    for k in ("apenasParticipantes", "apenasGestores"):
        if detalhe.get(k) is True:
            out[k] = True
    return out


def entrada(detalhe: dict, linha: dict | None) -> dict:
    """Um processo no arquivo de retratos. Com `linha` = tirado na mineracao, junto com a linha que o de-para produziu."""
    e = {"quando": datetime.now().isoformat(timespec="seconds"), "modo": "mineracao" if linha is not None else "depois",
         "detalhe": retrato(detalhe)}
    if linha is not None:
        e["linha"] = dict(linha)
    return e


# ---- o arquivo: data/sessions/_origem/<sid>.json, {proc_id: entrada} ------
_LOCK = threading.Lock()


def _caminho(sess_dir: Path, sid: str) -> Path:
    return Path(sess_dir) / "_origem" / (sid + ".json")


def _abrir(sess_dir: Path, sid: str) -> dict:
    """So 'nao existe' vale como vazio. Arquivo preso por antivirus ou corrompido SOBE o erro: quem grava em cima de um
    {} apagaria os retratos da mineracao, que nao voltam."""
    try:
        d = json.loads(_caminho(sess_dir, sid).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(d, dict):
        raise ValueError("arquivo de retratos fora do formato")
    return d


def carregar(sess_dir: Path, sid: str) -> dict:
    """Os retratos da sessao. Levanta OSError/ValueError se o arquivo existe e nao abre."""
    with _LOCK:            # no Windows, ler durante o os.replace falha
        return _abrir(sess_dir, sid)


def guardar(sess_dir: Path, sid: str, novos: dict) -> None:
    if not novos:
        return
    with _LOCK:
        tudo = _abrir(sess_dir, sid)
        p = _caminho(sess_dir, sid)
        p.parent.mkdir(parents=True, exist_ok=True)
        for pid, e in novos.items():
            if (tudo.get(str(pid)) or {}).get("modo") == "mineracao":
                continue
            tudo[str(pid)] = e
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(tudo, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)


# ---- a tela ---------------------------------------------------------------
def _cru(det: dict) -> dict:
    """O valor de cada coluna COMO ESTA NA ORIGEM: mesmo formato do mapper, sem de-para, sem polo, sem valor fixo."""
    p = det.get("processo") or {}
    cl, ad = det.get("clientes") or [], det.get("partesContrarias") or []

    def de(lista, k, chave):
        return _txt(lista[k].get(chave)) if len(lista) > k else ""

    def t(k):
        return _txt(p.get(k))

    def nomes(lista, *chaves):
        return mapper._join([next((_txt(x.get(c)) for c in chaves if _txt(x.get(c))), "") for x in det.get(lista) or []])

    return {
        "Numero_Processo_CNJ": t("numero"), "Numero_Administrativo": t("numeroAdministrativo"), "Numero_Tribunal": t("numeroTribunalEspecial"),
        "Data_Abertura": mapper._data(p.get("aberto") or p.get("dataCadastro")), "Data_Pescrição": mapper._data(p.get("dataPrescricao")),
        "Data_Encerramento": mapper._data(p.get("dataEncerramento")),
        "Categoria_Tipo_Acao": t("descricaoProcessoTipoAcaoCategoria"), "Tipo_Acao": t("descricaoTipoAcao"), "Situacao": t("descricaoSituacao"),
        "Etapa": _txt(p.get("etapaAtual") or det.get("etapaAtual")), "Motivo_Etapa": mapper._strip_html(p.get("motivoEtapa")),
        "Status_Julgamento": t("descricaoProcessoStatusJulgamento"),
        "Etiquetas": nomes("etiqueta", "text", "nome", "descricao", "descricaoEtiqueta"),
        "Tribunal": t("descricaoProcessoTribunal"), "Comarca": t("descricaoProcessoComarca"), "Vara": t("descricaoProcessoVara"),
        "Unidade": t("descricaoUnidade"),
        "Advogados": mapper._join([mapper._adv_fmt(a) for a in det.get("advogados") or []]),
        "Equipe_Processo": nomes("equipe", "razaoSocial", "nomeFantasia"),
        "Colaborador": nomes("colaborador", "razaoSocial", "nomeFantasia", "descricaoPessoa"),
        "Advogado_Parte_Adversa": mapper._join([mapper._adv_fmt(a) for a in det.get("advogadosPartesAdversas") or []]),
        "Local_Fisico": t("descricaoProcessoLocal"),
        "Valor_Causa": mapper._num(p.get("valorCausa")), "Honorario_Fixo": mapper._num(p.get("honorarioFixo")),
        "Honorario_Percentual": mapper._num(p.get("honorarioPercentual")),
        "Observacoes_Processo": mapper._strip_html(p.get("observacoesProcesso")),
        "Cliente_01": de(cl, 0, "descricaoPessoa"), "Cliente_02": de(cl, 1, "descricaoPessoa"),
        "Qualificacao_do_Cliente_01": de(cl, 0, "descricaoProcessoQualificacaoPartes"),
        "Qualificacao_do_Cliente_02": de(cl, 1, "descricaoProcessoQualificacaoPartes"),
        "Parte_Adversa_01": de(ad, 0, "descricaoPessoa"), "Parte_Adversa_02": de(ad, 1, "descricaoPessoa"),
        "Qualificacao_Parte_Adversa_01": de(ad, 0, "descricaoProcessoQualificacaoPartes"),
        "Qualificacao_Parte_Adversa_02": de(ad, 1, "descricaoProcessoQualificacaoPartes"),
    }


def _igual(a, b) -> bool:
    return re.sub(r"\s+", " ", _txt(a)) == re.sub(r"\s+", " ", _txt(b))


def _motivo_de_para(col: str, cru: str, fixos: dict) -> str:
    if col in fixos:
        return "Valor fixo para este destino"
    if col == "Situacao" and cru.strip().upper() in mapper._SITUACAO_CNJ_SPLIT:
        return "O destino separa esta situação em judicial (com CNJ) e administrativa (sem CNJ)"
    if col.startswith("Qualificacao") and cru.strip().upper() in mapper._POLO:
        return "A origem diz o polo (ativo ou passivo); o destino usa a qualificação da área"
    if col in ("Tipo_Acao", "Categoria_Tipo_Acao"):
        return "De-para do tipo de ação"
    if col in tela.DIMENSAO:
        return "De-para do vocabulário"
    return "Ajuste do Transpositor"


class _Cadeia:
    """O caminho de uma coluna: origem -> de-para -> revisao -> regras. Cada passo que muda o valor vira uma linha na tela."""

    def __init__(self, data, row, sim, mapeada, fixos, na_mineracao):
        self.data, self.row, self.sim, self.mapeada, self.fixos, self.na_mineracao = data, row, sim, mapeada, fixos, na_mineracao

    def final(self, col: str) -> str:
        return _txt(self.sim["linha"].get(col))

    def passos(self, col: str, cru: str) -> list:
        out = []
        atual = _txt(self.row.get(col))
        antes = cru
        if self.mapeada is not None:
            m = _txt(self.mapeada.get(col))
            if not _igual(cru, m):
                out.append({"para": m, "porque": _motivo_de_para(col, cru, self.fixos)})
            antes = m
        if not _igual(antes, atual):
            out.append({"para": atual, "porque": self._porque_revisao(col, antes, atual)})
        if col in self.sim["mudou"]:
            out.append({"para": self.final(col), "porque": "Regra do escritório, ao transpor: " + " · ".join(self.sim["mudou"][col]["regras"])})
        return out

    def _porque_revisao(self, col: str, antes: str, atual: str) -> str:
        if col.startswith(("Cliente_", "Parte_Adversa_")) and antes:
            lista = "clientes" if col.startswith("Cliente_") else "partes_adversas"
            # so se e' o MESMO cadastro dos dois lados: o _destino_nome de outra pessoa nao explica a troca
            if any(_n(c.get("nome_completo_razao_social")) == _n(antes) and c.get("_destino_nome") and _n(c["_destino_nome"]) == _n(atual)
                   for c in self.data.get(lista) or []):
                return "Nome como está cadastrado no destino"
        if self.mapeada is None:
            return "Mudado pelo Transpositor ou na revisão"
        regras = bool(self.data.get("regras_aplicadas"))
        if self.na_mineracao:
            return "Mudado na revisão, ou por uma regra do escritório já aplicada" if regras else "Mudado na revisão"
        causas = ["edição na revisão"] + (["regra do escritório já aplicada"] if regras else []) + ["mudança na origem depois que o lote foi trazido"]
        if col in tela.DIMENSAO:
            causas.append("mudança no de-para")
        return "Diferente da origem de hoje. Pode ser: " + "; ".join(causas)


def _estado(cru: str, final: str) -> str:
    if _igual(cru, final):
        return "igual" if cru else "vazio"
    if not cru:
        return "entra"
    if not final:
        return "sai"
    return "alterado"


def _ja_gravado(grupos: list, pessoas: list) -> None:
    """Linha que ja foi gravada: o que difere e' o lote de hoje, e editar o lote nao muda o destino."""
    mudam = ("alterado", "entra", "sai")
    for c in [c for g in grupos for c in g["campos"]] + pessoas:
        if c["estado"] in mudam:
            c["estado"] = "no_lote"
    for p in pessoas:
        p["nota"] = ""


def _exibir(col: str, valor: str) -> str:
    if valor and (col in tela.DINHEIRO or col == "Honorario_Percentual"):
        return tela._numero(col, valor)[0]
    return valor


def _grupos(cru: dict, cad: _Cadeia, compara: bool) -> list:
    out = []
    for titulo, cols in tela.GRUPOS:
        campos = []
        for col, rotulo in cols:
            o = cru.get(col, "")
            c = {"col": col, "rotulo": rotulo, "valor": o, "exibir": _exibir(col, o), "estado": "", "passos": [], "alerta": ""}
            if compara:
                f = cad.final(col)
                c["estado"] = _estado(o, f)
                c["passos"] = [{"para": _exibir(col, s["para"]), "porque": s["porque"]} for s in cad.passos(col, o)]
                if col in tela.DINHEIRO or col == "Honorario_Percentual":
                    c["alerta"] = tela._numero(col, f)[1]
            campos.append(c)
        out.append({"titulo": titulo, "campos": campos})
    return out


LADOS = (
    ("clientes", "Cliente", "clientes", (("Cliente_01", "Qualificacao_do_Cliente_01"), ("Cliente_02", "Qualificacao_do_Cliente_02"))),
    ("partesContrarias", "Parte adversa", "partes_adversas", (("Parte_Adversa_01", "Qualificacao_Parte_Adversa_01"), ("Parte_Adversa_02", "Qualificacao_Parte_Adversa_02"))),
)


def _pessoas(det: dict, cad: _Cadeia, compara: bool) -> list:
    """Quem a origem tem, e em que vaga do lote cada um foi parar. O casamento e' pelo NOME (ou pelo nome com que o
    destino o conhece): na revisao as pessoas trocam de vaga, e comparar por posicao diria "nao vai" de quem vai."""
    out = []
    for chave, papel, lista, vagas in LADOS:
        na_origem = det.get(chave) or []
        cadastros = cad.data.get(lista) or []
        nomes = [_txt(x.get("descricaoPessoa")) for x in na_origem]
        finais = [cad.final(col) for col, _ in vagas]
        na_linha = [_txt(cad.row.get(col)) for col, _ in vagas]      # antes das regras simuladas
        extenso = {}                                                 # a regra que escreve o cliente por extenso (sindicato)
        if chave == "clientes":
            cfg = sugestoes.regras_do_par(cad.data.get("origem"), cad.data.get("destino")) or {}
            extenso = ((cfg.get("regras") or {}).get("cliente_por_extenso") or {}).get("mapa") or {}

        def por_extenso(nome):
            return {_n(v) for s, v in extenso.items() if _n(s) == _n(nome)}

        vaga_de, donos = {}, {}
        if compara:
            def grafias(nome):
                return ({_n(nome)} | por_extenso(nome) | {_n(c.get("_destino_nome")) for c in cadastros
                        if c.get("_destino_nome") and _n(c.get("nome_completo_razao_social")) == _n(nome)}) - {""}
            for k in sorted(range(len(nomes)), key=lambda k: k >= len(vagas)):
                livres = [j for j, f in enumerate(finais) if j not in donos and _n(f) and {_n(f), _n(na_linha[j])} & grafias(nomes[k])]
                if livres:
                    j = k if k in livres else livres[0]
                    vaga_de[k], donos[j] = j, k
            # nome corrigido a mao: a vaga da pessoa tem um nome que ninguem da origem reclamou
            for k in range(min(len(nomes), len(vagas))):
                if k not in vaga_de and k not in donos and finais[k]:
                    vaga_de[k], donos[k] = k, k
        for k, x in enumerate(na_origem):
            nome, qual = nomes[k], _txt(x.get("descricaoProcessoQualificacaoPartes"))
            p = {"papel": "%s %d" % (papel, k + 1), "nome": nome, "qualificacao": qual, "estado": "",
                 "passos_nome": [], "passos_qualificacao": [], "nota": ""}
            if compara:
                j = vaga_de.get(k)
                if j is None:
                    p["estado"] = "sai"
                    if k >= len(vagas):
                        p["nota"] = "A planilha do NEXTT leva dois nomes de cada lado. Esta pessoa não fica ligada ao processo no destino: ligue à mão."
                    elif finais[k]:
                        p["nota"] = "No lote, esta vaga está com %s. Esta pessoa não vai no processo." % finais[k]
                    else:
                        p["nota"] = "A vaga está vazia no lote: esta pessoa não vai no processo."
                elif j == k:
                    col, colq = vagas[k]
                    p["passos_nome"] = cad.passos(col, nome)
                    p["passos_qualificacao"] = cad.passos(colq, qual)
                    p["estado"] = "alterado" if p["passos_nome"] or p["passos_qualificacao"] else "igual"
                else:
                    col, colq = vagas[j]
                    p["estado"], p["nota"] = "alterado", "Vai no processo como %s %d." % (papel, j + 1)
                    if _n(finais[j]) != _n(nome):
                        if col in cad.sim["mudou"]:
                            porque = "Regra do escritório, ao transpor: " + " · ".join(cad.sim["mudou"][col]["regras"])
                        elif _n(finais[j]) in por_extenso(nome):
                            porque = "Regra do escritório já aplicada"
                        else:
                            porque = "Nome como está cadastrado no destino"
                        p["passos_nome"] = [{"para": finais[j], "porque": porque}]
                    q = cad.final(colq)
                    meio = _txt((cad.mapeada or {}).get(vagas[k][1])) if k < len(vagas) else qual
                    if cad.mapeada is not None and not _igual(qual, meio):
                        p["passos_qualificacao"].append({"para": meio, "porque": _motivo_de_para(colq, qual, cad.fixos)})
                    else:
                        meio = qual
                    if not _igual(meio, q):
                        p["passos_qualificacao"].append({"para": q, "porque": "Qualificação desta vaga no lote"})
            out.append(p)
        if compara:
            for j, (col, colq) in enumerate(vagas):
                if j not in donos and finais[j]:
                    q = cad.final(colq)
                    out.append({"papel": "%s %d" % (papel, j + 1), "nome": "", "qualificacao": "", "estado": "entra",
                                "passos_nome": [{"para": finais[j], "porque": "Posta no lote, na revisão"}],
                                "passos_qualificacao": [{"para": q, "porque": "Qualificação desta vaga no lote"}] if q else [], "nota": ""})
    return out


def _reais(v) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return _txt(v)
    if not f:
        return ""
    return "R$ " + "{:,.2f}".format(f).replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _fica(det: dict) -> list:
    """O que o processo tem na origem e a planilha de importacao nao tem onde levar. So o que esta preenchido."""
    p = det.get("processo") or {}

    def textos(lista):
        return ", ".join(_txt(x.get("text")) for x in det.get(lista) or [] if _txt(x.get("text")))

    def quando(d, h):
        return " ".join(x for x in (mapper._data(p.get(d)), _txt(p.get(h))) if x)

    unidades = [_txt(x.get("text")) for x in det.get("unidades") or [] if _txt(x.get("text"))]
    outras = [u for u in unidades if _n(u) != _n(p.get("descricaoUnidade"))]
    n_mov, n_ext = det.get("_n_movimentacao") or 0, det.get("_n_membrosExternos") or 0
    itens = [
        ("Acesso ao processo", "Só os participantes" if det.get("apenasParticipantes") else ""),
        ("Acesso ao processo", "Só os gestores" if det.get("apenasGestores") else ""),
        ("Processo sigiloso", "Sim" if p.get("sigiloso") else ""),
        ("Área do direito", textos("areasDireito")),
        ("Rito processual", _txt(p.get("descricaoRitoProcessual"))),
        ("Sistema judicial eletrônico", _txt(p.get("descricaoSistemaJudicialEletronico"))),
        ("Data de autuação", mapper._data(p.get("dataAutuacao"))),
        ("Data de distribuição", mapper._data(p.get("dataDistribuicao"))),
        ("Data da citação inicial", mapper._data(p.get("dataCitacaoInicial"))),
        ("Trânsito em julgado", mapper._data(p.get("dataTransitoJulgado"))),
        ("Data de liquidação", mapper._data(p.get("dataLiquidacao"))),
        ("Audiência", quando("audienciaData", "audienciaHora")),
        ("Perícia", quando("periciaData", "periciaHora")),
        ("Juiz", _txt(p.get("nomeJuiz"))),
        ("Probabilidade de êxito", _txt(p.get("probabilidadeExito"))),
        ("Valor de condenação ou conciliação", _reais(p.get("valorCondenacaoConciliacao"))),
        ("Valor contingencial", _reais(p.get("valorContingencial"))),
        ("Valor de liquidação", _reais(p.get("valorLiquidacao"))),
        ("Valor provisionado", _reais(p.get("valorProvisionado"))),
        ("Outras unidades", ", ".join(outras)),
        ("Setores", textos("setores")),
        ("Equipes", textos("equipes")),
        ("Membros externos", str(n_ext) if n_ext else ""),
        ("Histórico de etapas", ("%d movimentação" if n_mov == 1 else "%d movimentações") % n_mov if n_mov else ""),
    ]
    return [{"rotulo": r, "valor": v} for r, v in itens if v]


def _sem_origem(data: dict) -> str:
    fonte, origem = _txt(data.get("fonte")), _txt(data.get("origem"))
    if fonte == "hte_lote" or origem == "pasta_servidor":
        return "Este lote foi montado a partir dos documentos da pasta do servidor. Não há um NEXTT de origem para mostrar."
    if fonte == "descoberta" or origem == "djen":
        return "Este lote veio da busca de publicações (DJEN). Não há um NEXTT de origem para mostrar."
    if origem not in config.TENANTS:
        return "A origem desta sessão (%s) não é um ambiente NEXTT cadastrado no Transpositor." % (origem or "sem nome")
    return ""


def _linha(data: dict, i: int):
    linhas = data.get("processos") or []
    if not linhas:
        return 0, None, None
    i = max(0, min(int(i), len(linhas) - 1))
    row = linhas[i]
    pid = tela._do_processo(data, row).get("proc_id")
    return i, row, (str(pid) if pid not in (None, "") else None)


def montar(data: dict, i: int, retratos: dict, vocab) -> dict:
    """So le. `vocab` = o vocabulario do destino da sessao (para refazer o de-para quando o retrato foi tirado depois)."""
    i, row, pid = _linha(data, i)
    out = {"i": i, "origem": _txt(data.get("origem")), "id_origem": pid or "", "estado": "ok", "motivo": ""}
    motivo = _sem_origem(data) if row is not None else "Esta sessão não tem processos."
    if not motivo and not pid:
        motivo = "Esta linha não está ligada a um processo da origem."
    if motivo:
        out.update(estado="sem_origem", motivo=motivo)
        return out
    e = retratos.get(pid)
    if not isinstance(e, dict) or not (e.get("detalhe") or {}):
        out.update(estado="sem_retrato")
        return out

    det = e["detalhe"]
    na_mineracao = e.get("modo") == "mineracao" and isinstance(e.get("linha"), dict)
    fixos, avisos = {}, []
    try:
        fixos = config.overrides_para(data.get("origem"), data.get("destino"))
    except Exception:  # noqa: BLE001 - sem os valores fixos o motivo fica generico, a tela segue
        pass
    mapeada = e.get("linha") if na_mineracao else None
    if mapeada is None:
        try:
            mapeada = mapper.map_processo(det, vocab, overrides=fixos)
        except Exception as ex:  # noqa: BLE001
            avisos.append({"gravidade": "aviso", "texto": "Não consegui refazer o de-para deste processo (%s): as mudanças aparecem sem o passo do meio." % str(ex)[:120]})

    linhas = data.get("processos") or []
    sit = tela._situacao(row, tela._gravadas(data).get(i))
    travado = bool(((data.get("import_lotes") or {}).get("processos") or {}).get("committed"))
    sim = tela._simular(data, linhas[i], tela._do_processo(data, row).get("proc_id"), rodam=sit["chave"] == "criar" and not travado)
    compara = sit["chave"] != "existe"            # o que ja existe no destino e' pulado: nada a comparar
    cru = _cru(det)
    cad = _Cadeia(data, row, sim, mapeada, fixos, na_mineracao)

    p = det.get("processo") or {}
    dig = lambda s: re.sub(r"\D", "", _txt(s))  # noqa: E731
    cnj_o, cnj_l = dig(p.get("numero")), dig(row.get("Numero_Processo_CNJ"))
    if len(cnj_o) == 20 and len(cnj_l) == 20 and cnj_o != cnj_l:
        avisos.append({"gravidade": "erro", "texto": "O número deste processo na origem é %s e no lote está %s. Confira se é o mesmo processo." % (_txt(p.get("numero")), _txt(row.get("Numero_Processo_CNJ")))})
    if p.get("sigiloso") or det.get("apenasParticipantes") or det.get("apenasGestores"):
        como = "é sigiloso" if p.get("sigiloso") else ("só aparece para os participantes" if det.get("apenasParticipantes") else "só aparece para os gestores")
        avisos.append({"gravidade": "aviso", "texto": "Na origem este processo %s. A planilha não leva essa restrição: confira o acesso no destino." % como})

    grupos, pessoas = _grupos(cru, cad, compara), _pessoas(det, cad, compara)
    if sit["chave"] == "gravado":
        _ja_gravado(grupos, pessoas)
        sit = dict(sit, detalhe=sit["detalhe"] + " As diferenças abaixo são entre a origem e o lote como está hoje.")

    quando = _txt(e.get("quando"))
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})", quando)
    quando = "%s/%s/%s às %s" % (m.group(3), m.group(2), m.group(1), m.group(4)) if m else quando
    out.update(
        lido=("Como estava na origem quando o lote foi trazido, em %s." if na_mineracao else "Lido da origem em %s, depois de o lote ter sido trazido.") % quando,
        pode_reler=not na_mineracao,
        cnj=_txt(p.get("numero")),
        situacao=sit if sit["chave"] != "existe" else dict(sit, detalhe=sit["detalhe"] + " Por isso não há comparação campo a campo."),
        grupos=grupos,
        pessoas=pessoas,
        fica=_fica(det),
        avisos=avisos,
    )
    return out


ILEGIVEL = "O que está guardado da origem deste lote existe e não abriu agora (%s). Tente de novo em alguns segundos."


def abrir_tela(data: dict, i: int, sess_dir: Path, sid: str, vocab) -> dict:
    """A tela com o que ja esta guardado. Nao fala com o NEXTT."""
    try:
        retratos = carregar(sess_dir, sid)
    except (OSError, ValueError) as ex:
        return {"i": i, "origem": _txt(data.get("origem")), "id_origem": "", "estado": "erro", "motivo": ILEGIVEL % str(ex)[:200]}
    return montar(data, i, retratos, vocab)


def ler(data: dict, i: int, sess_dir: Path, sid: str, buscar, vocab, de_novo: bool = False) -> dict:
    """Garante o retrato da linha i e devolve a tela. `buscar(origem, proc_id)` faz o GET no NEXTT e devolve o Processo/Item."""
    try:
        retratos = carregar(sess_dir, sid)
    except (OSError, ValueError) as ex:
        return {"i": i, "origem": _txt(data.get("origem")), "id_origem": "", "estado": "erro", "motivo": ILEGIVEL % str(ex)[:200]}
    atual = montar(data, i, retratos, vocab)
    if atual["estado"] == "sem_origem" or (atual["estado"] == "ok" and not (de_novo and atual.get("pode_reler"))):
        return atual
    pid = atual["id_origem"]
    try:
        detalhe = buscar(atual["origem"], pid)
    except Exception as ex:  # noqa: BLE001 - origem fora do ar vira aviso na tela, nao erro interno (P3)
        return {"i": atual["i"], "origem": atual["origem"], "id_origem": pid, "estado": "erro",
                "motivo": "Não consegui ler o processo %s na origem: %s" % (pid, str(ex)[:240])}
    p = (detalhe or {}).get("processo") or {}
    if not p:
        return {"i": atual["i"], "origem": atual["origem"], "id_origem": pid, "estado": "erro",
                "motivo": "O processo %s não está mais na origem (o NEXTT devolveu vazio)." % pid}
    if p.get("id") is not None and str(p["id"]) != str(pid):
        return {"i": atual["i"], "origem": atual["origem"], "id_origem": pid, "estado": "erro",
                "motivo": "Pedi o processo %s e a origem respondeu o %s. Não vou mostrar um pelo outro." % (pid, p["id"])}
    novo = {pid: entrada(detalhe, None)}
    try:
        guardar(sess_dir, sid, novo)
    except (OSError, ValueError) as ex:
        print("[tela] nao guardei o retrato da origem: {}".format(str(ex)[:160]), flush=True)
    return montar(data, i, {**retratos, **novo}, vocab)

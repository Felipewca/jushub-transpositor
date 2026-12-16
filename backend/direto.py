# -*- coding: utf-8 -*-
"""backend/direto.py - "Gravar direto": cria ou completa UM processo no NEXTT de destino, sem planilha.

ENTRADA : uma linha de processo da sessao (como o Transpor a levaria) + o destino
PROCESSO: (1) planejar: cada texto da linha vira o id dele no destino, ao vivo; o que nao se resolve com certeza vira
          pendencia - nada e' escolhido no lugar da pessoa. (2) a pessoa ve o plano e confirma. (3) enviar o POST (criar)
          ou o PUT com o registro inteiro (processo que ja existe). (4) reler o processo no destino e comparar campo a campo
SAIDA   : plano {acao, campos, bloqueios, avisos, assinatura} e resultado {desfecho, id, conferencia}
TELEMETRIA: a conferencia diz, por campo, o que foi enviado e o que ficou
FALLBACK (P3): busca que falha vira pendencia "nao consegui olhar", nunca "nao existe"; envio sem resposta vira 'incerto'
IDEMPOTENTE: planejar so le. Gravar de novo a mesma linha e' barrado pela marca da linha (lotes.py) e pelo registro
          de transpostos; o PUT repetido leva o mesmo valor.

Fala com o NEXTT so atraves de `Destino` (os testes trocam por um falso). A escrita passa pelo mesmo caminho de sempre:
pontas.PontaNextt -> core/nextt_escrita.py, com a trava PONTAS_QUE_ACEITAM_ESCRITA e a permissao da celula.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import re

import catalogo
import pessoas_destino
import pontas
import vinculo
from pessoas_destino import _n, _partes_do_destino

ROTULOS = {
    "numero": "Número do processo (CNJ)", "numeroAdministrativo": "Número administrativo",
    "numeroTribunalEspecial": "Número no tribunal", "aberto": "Data de abertura", "dataPrescricao": "Data de prescrição",
    "dataEncerramento": "Data de encerramento", "dataPrazoEtapa": "Prazo da etapa", "valorCausa": "Valor da causa",
    "honorarioFixo": "Honorário fixo", "honorarioPercentual": "Honorário percentual",
    "observacoesProcesso": "Observações", "motivoEtapa": "Motivo da etapa", "tipoAcao": "Tipo de ação",
    "situacao": "Situação", "idUnidade": "Unidade", "processoFaseProcessual": "Etapa processual",
    "processoComarca": "Comarca", "processoVara": "Vara", "processoTribunal": "Tribunal", "processoLocal": "Local físico",
    "colaborador": "Colaborador", "advogados": "Advogados", "advogadosPartesAdversas": "Advogado da parte adversa",
    "idsEtiquetas": "Etiquetas", "idProcessoStatusJulgamento": "Status de julgamento",
    "listaClienteQualificacao": "Clientes", "listaParteAdversaQualificacao": "Partes adversas",
}
# chave do corpo -> (coluna da linha, dimensao do catalogo)
VOCAB = (
    ("situacao", "Situacao", "situacao"), ("processoFaseProcessual", "Etapa", "etapa"),
    ("processoComarca", "Comarca", "comarca"), ("processoVara", "Vara", "vara"),
    ("processoTribunal", "Tribunal", "tribunal"), ("processoLocal", "Local_Fisico", "local_fisico"),
)
OBRIGATORIAS = {"situacao", "processoFaseProcessual"}
TEXTOS = (("numero", "Numero_Processo_CNJ"), ("numeroAdministrativo", "Numero_Administrativo"),
          ("numeroTribunalEspecial", "Numero_Tribunal"), ("observacoesProcesso", "Observacoes_Processo"),
          ("motivoEtapa", "Motivo_Etapa"))
DATAS = (("aberto", "Data_Abertura"), ("dataPrescricao", "Data_Pescrição"), ("dataEncerramento", "Data_Encerramento"))
NUMEROS = (("valorCausa", "Valor_Causa"), ("honorarioFixo", "Honorario_Fixo"), ("honorarioPercentual", "Honorario_Percentual"))
PESSOAS = (
    ("listaClienteQualificacao", "clientes",
     (("Cliente_01", "Qualificacao_do_Cliente_01"), ("Cliente_02", "Qualificacao_do_Cliente_02"))),
    ("listaParteAdversaQualificacao", "partes_adversas",
     (("Parte_Adversa_01", "Qualificacao_Parte_Adversa_01"), ("Parte_Adversa_02", "Qualificacao_Parte_Adversa_02"))),
)
# o que se oferece para completar ou trocar num processo que JA existe no destino. Partes ficam de fora de proposito:
# mexer em quem e' parte de um processo existente e' decisao para a tela do NEXTT.
EDITAVEIS_NO_EXISTENTE = (
    "numero", "numeroAdministrativo", "numeroTribunalEspecial", "aberto", "dataPrescricao", "dataEncerramento",
    "valorCausa", "honorarioFixo", "honorarioPercentual", "observacoesProcesso", "motivoEtapa", "tipoAcao", "situacao",
    "idUnidade", "processoComarca", "processoVara", "processoTribunal", "processoLocal",
    "idProcessoStatusJulgamento",
)
# o NEXTT guarda estes dois na movimentacao do processo (object.movimentacao); em object.processo eles voltam nulos.
# Por isso a etapa nao esta nos editaveis: troca-la e' criar outra movimentacao, e o PUT do processo nao faz isso.
DA_MOVIMENTACAO = ("processoFaseProcessual", "dataPrazoEtapa")


def etapa_atual(item: dict) -> dict:
    """Etapa e prazo em vigor no processo lido. So' traz as chaves que a leitura trouxe."""
    movs = [m for m in (item.get("movimentacao") or []) if isinstance(m, dict) and m.get("processoFaseProcessual")]
    if movs:
        abertas = [m for m in movs if not m.get("dataConclusaoEtapa")] or movs
        fonte = max(abertas, key=lambda m: m.get("id") or 0)
    else:
        fonte = item.get("processo") or {}
    return {k: fonte[k] for k in DA_MOVIMENTACAO if k in fonte}


def _txt(v) -> str:
    return "" if v is None else str(v).strip()


def data_iso(v) -> str | None:
    """'26/06/2026' ou '2026-06-26...' -> '2026-06-26'. None se nao for uma data que existe."""
    s = _txt(v)
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        a, b, c = int(m.group(3)), int(m.group(2)), int(m.group(1))
    else:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:$|[T ])", s)
        if not m:
            return None
        a, b, c = (int(x) for x in m.groups())
    if not 1900 <= a <= 2100:
        return None
    try:
        return datetime.date(a, b, c).isoformat()
    except ValueError:
        return None


def numero_br(v) -> float | None:
    """'1.234,50' ou '9000' -> float, lendo como o NEXTT le (ponto = milhar). None se for ambiguo ou nao for numero."""
    s = _txt(v).replace("R$", "").replace("%", "").strip()
    if re.fullmatch(r"-?\d+(,\d+)?", s) or re.fullmatch(r"-?\d{1,3}(\.\d{3})+(,\d+)?", s):
        return float(s.replace(".", "").replace(",", "."))
    return None


class Destino:
    """As leituras e escritas no NEXTT de destino de que o Gravar direto precisa."""

    def __init__(self, tenant: str):
        self.tenant = tenant
        self.ponta = pontas.PontaNextt(tenant)
        self._cli = None

    @property
    def cli(self):
        if self._cli is None:
            from nextt_api import NexttClient
            cli = NexttClient(self.tenant, timeout=60)
            if not cli.valida_login():
                cli.login(force=True)
                if not cli.valida_login():
                    raise RuntimeError("o login em '%s' foi recusado%s" % (self.tenant, (" (%s)" % cli.motivo_login) if getattr(cli, "motivo_login", None) else ""))
            self._cli = cli
        return self._cli

    def liberado(self) -> bool:
        return self.ponta.id in pontas.PONTAS_QUE_ACEITAM_ESCRITA

    # ---- leitura
    def termos(self, dim: str, texto: str) -> list[dict]:
        """[{id, text}] do destino que o Select2 devolve para este texto."""
        ep = catalogo.DIMENSOES[dim]["ep"]
        vistos = {}
        for t in dict.fromkeys([texto, _sem_acento(texto)]):
            for x in catalogo._select2(self.cli, ep, t):
                vistos[x["id"]] = x
        return list(vistos.values())

    def equipe_juridica(self, tipo: str) -> list[dict]:
        """[{id, text}] de todos os advogados (tipo='advogado') ou colaboradores (tipo='colaborador') do destino."""
        if tipo == "advogado":
            return catalogo._advogados(self.cli)
        return catalogo._select2(self.cli, catalogo.DIMENSOES["colaborador"]["ep"], "")

    def listagem(self, caminho: str, texto: str, extra: dict) -> list[dict]:
        s = self.cli.slug
        corpo = {"order": [{"column": 0, "dir": "desc"}], "search": {"value": texto, "regex": False},
                 "length": 100, "start": 0, "draw": 1,
                 "columns": [{"data": k, "name": "", "orderable": True, "searchable": True,
                              "search": {"value": "", "regex": False}} for k in ("id", "descricao")], **extra}
        r = self.cli._req("POST", caminho.format(s=s), json=corpo)
        linhas = r.get("data") if isinstance(r, dict) else None
        if not isinstance(linhas, list):
            raise RuntimeError("resposta inesperada de %s" % caminho)
        # a listagem de etiquetas mistura as de processo, de atividade e de pessoa; as duas trazem 'ativo'
        return [{"id": x.get("id"), "text": _txt(x.get("descricao"))} for x in linhas
                if isinstance(x, dict) and x.get("ativo") is not False and x.get("etiquetaProcesso") is not False]

    def pessoas(self, tipo: str) -> list[dict]:
        """[{id, nome, documento}] de todos os clientes ou partes adversas do destino. Varredura inteira de proposito:
        so ela mostra que um nome e' de UMA pessoa so'."""
        return [{"id": r.get("id"), "nome": _txt(r.get("razaoSocial") or r.get("nome")),
                 "documento": vinculo.so_digitos(r.get("documento"))}
                for r in self.cli.iter_pessoas(self.cli.TIPO_PESSOA[tipo], page=2000)]

    def processos_com_cnj(self, cnj: str) -> list[dict]:
        """[{id, numero}] dos processos do destino que citam este CNJ (no numero, no administrativo ou no do tribunal)."""
        r = self.ponta.candidatos("processos", {"cnj": cnj})
        return [{"id": str(c["id"]), "numero": _txt(c.get("cnj"))} for c in r["candidatos"]]

    def ler_item(self, pid) -> dict:
        return self.cli.processo_item(pid)

    def ler_corpo(self, pid) -> dict:
        """O processo como o PUT o descreve (ids), com apensos e fichas."""
        return self.ponta._payload_update(pid, {})

    # ---- escrita
    def escritor(self):
        pontas._permitir_escrita(self.ponta.id, "GRAVAR DIRETO")
        esc = self.ponta._escritor()
        esc.autenticar()
        return esc


def _sem_acento(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", _txt(s)) if not unicodedata.combining(c))


# ---------------------------------------------------------------- resolver textos em ids
class _Resolve:
    def __init__(self, dest):
        self.d = dest
        self._pessoas: dict = {}
        self._equipe: dict = {}

    def termo(self, dim: str, texto: str):
        """(id, texto no destino) ou (None, motivo)."""
        try:
            itens = self.d.termos(dim, texto)
        except Exception as e:  # noqa: BLE001
            return None, "não consegui consultar o destino (%s)" % str(e)[:120]
        iguais = [x for x in itens if vinculo.norm(x["text"]) == vinculo.norm(texto)]
        if len(iguais) == 1:
            return int(iguais[0]["id"]), iguais[0]["text"]
        if len(iguais) > 1:
            return None, "o destino tem %d cadastros chamados “%s”: não dá para saber qual" % (len(iguais), texto)
        return None, "“%s” não existe no destino" % texto

    def tipo_acao(self, nome: str, categoria: str):
        try:
            itens = self.d.termos("tipo_acao", nome)
        except Exception as e:  # noqa: BLE001
            return None, "não consegui consultar o destino (%s)" % str(e)[:120]
        achados = []
        for x in itens:
            n_, sep, c_ = x["text"].rpartition(" / ")
            if not sep:
                n_, c_ = x["text"], ""
            if vinculo.norm(x["text"]) == vinculo.norm(nome):
                achados.append(x)
            elif vinculo.norm(n_) == vinculo.norm(nome) and (not categoria or vinculo.norm(c_) == vinculo.norm(categoria)):
                achados.append(x)
        cheio = nome + (" / " + categoria if categoria else "")
        if len(achados) == 1:
            return int(achados[0]["id"]), achados[0]["text"]
        if len(achados) > 1:
            return None, "o destino tem %d tipos de ação chamados “%s”: preencha a categoria" % (len(achados), nome)
        return None, "“%s” não existe no destino" % cheio

    def equipe(self, tipo: str, nome: str):
        if tipo not in self._equipe:
            try:
                self._equipe[tipo] = self.d.equipe_juridica(tipo)
            except Exception as e:  # noqa: BLE001
                return None, "não consegui ler a lista do destino (%s)" % str(e)[:120]
        sem_oab = lambda s: re.sub(r"\s*-\s*OAB.*$", "", _txt(s), flags=re.I).strip()  # noqa: E731
        limpo = sem_oab(nome)
        todos = self._equipe[tipo]
        iguais = {}
        if limpo != _txt(nome):                # a linha diz a OAB: o cadastro escrito igualzinho decide
            iguais = {str(x["id"]): x for x in todos if _n(x["text"]) == _n(nome)}
        if not iguais:                         # senao, TODOS os cadastros com esse nome, com ou sem OAB
            iguais = {str(x["id"]): x for x in todos
                      if _n(limpo) == _n(sem_oab(x["text"])) or _n(limpo) in _partes_do_destino(sem_oab(x["text"]))}
        if len(iguais) == 1:
            x = next(iter(iguais.values()))
            return int(x["id"]), x["text"]
        if len(iguais) > 1:
            return None, ("o destino tem %d cadastros com o nome “%s” (%s): escreva com a OAB o que você quer, ou "
                          "resolva a duplicidade no NEXTT" % (len(iguais), limpo, "; ".join(x["text"] for x in iguais.values())))
        return None, "“%s” não está cadastrado no destino" % limpo

    def da_listagem(self, caminho: str, texto: str, extra: dict):
        try:
            itens = self.d.listagem(caminho, texto, extra)
        except Exception as e:  # noqa: BLE001
            return None, "não consegui consultar o destino (%s)" % str(e)[:120]
        iguais = [x for x in itens if vinculo.norm(x["text"]) == vinculo.norm(texto) and x.get("id")]
        if len(iguais) == 1:
            return int(iguais[0]["id"]), iguais[0]["text"]
        if len(iguais) > 1:
            return None, "o destino tem %d itens chamados “%s”: não dá para saber qual" % (len(iguais), texto)
        return None, "“%s” não existe no destino" % texto

    def pessoa(self, tipo: str, nome: str, cadastros: list):
        """A pessoa do destino citada por `nome`. Ordem: o vinculo que a conferencia de duplicidades fez por documento ou
        que a pessoa escolheu; o CPF/CNPJ do cadastro da sessao; o nome, so' se for de uma pessoa so'."""
        if tipo not in self._pessoas:
            try:
                self._pessoas[tipo] = self.d.pessoas(tipo)
            except Exception as e:  # noqa: BLE001
                return None, "não consegui ler as pessoas do destino (%s)" % str(e)[:120]
        todas = self._pessoas[tipo]
        meus = [c for c in cadastros if _n(nome) in {_n(c.get("nome_completo_razao_social")), _n(c.get("_destino_nome"))}]
        if len(meus) > 1:
            return None, "há mais de uma pessoa chamada “%s” nesta sessão: não dá para saber qual é a deste processo" % nome
        cad = meus[0] if meus else {}
        doc = vinculo.so_digitos(cad.get("cpf_cnpj"))
        por = cad.get("_match_por") if cad.get("_ja_existe") and cad.get("_destino_id") else None
        if por in ("documento", "manual"):
            achou = [p for p in todas if str(p["id"]) == str(cad["_destino_id"])]
            # o vinculo por documento ficou com o PRIMEIRO cadastro que tinha o CPF: so' vale se ele for o unico
            unico = por == "manual" or len(doc) not in (11, 14) or len([p for p in todas if p["documento"] == doc]) <= 1
            if len(achou) == 1 and unico:
                return int(achou[0]["id"]), achou[0]["nome"]
        if len(doc) in (11, 14):
            por_doc = [p for p in todas if p["documento"] == doc]
            if len(por_doc) == 1:
                return int(por_doc[0]["id"]), por_doc[0]["nome"]
            if len(por_doc) > 1:
                return None, "o destino tem %d cadastros com o CPF/CNPJ de “%s”: resolva a duplicidade no NEXTT" % (len(por_doc), nome)
        por_nome = [p for p in todas if _n(p["nome"]) == _n(nome)]
        if not por_nome:
            por_nome = [p for p in todas if _n(nome) in _partes_do_destino(p["nome"])]
        if len(por_nome) > 1:
            return None, "o destino tem %d pessoas chamadas “%s”: não dá para saber qual" % (len(por_nome), nome)
        if not por_nome:
            return None, "“%s” ainda não está cadastrado no destino: cadastre a pessoa antes" % nome
        p = por_nome[0]
        if len(doc) in (11, 14) and len(p["documento"]) in (11, 14) and p["documento"] != doc:
            return None, "o destino tem “%s”, mas com outro CPF/CNPJ: pode ser um homônimo" % nome
        return int(p["id"]), p["nome"]


def _montar(data: dict, linha: dict, dest) -> tuple[dict, dict, list]:
    """(corpo com o que se resolveu, {chave: texto para mostrar}, [problemas {chave, coluna, motivo}])."""
    res = _Resolve(dest)
    corpo: dict = {}
    mostra: dict = {}
    problemas: list = []

    def problema(chave, motivo):
        problemas.append({"chave": chave, "campo": ROTULOS.get(chave, chave), "motivo": motivo})

    for chave, col in TEXTOS:
        v = _txt(linha.get(col))
        if v:
            corpo[chave] = mostra[chave] = v
    for chave, col in DATAS:
        v = _txt(linha.get(col))
        if v:
            iso = data_iso(v)
            if iso:
                corpo[chave] = iso
                mostra[chave] = "%s/%s/%s" % (iso[8:], iso[5:7], iso[:4])
            else:
                problema(chave, "“%s” não é uma data válida" % v)
    for chave, col in NUMEROS:
        v = _txt(linha.get(col))
        if v:
            f = numero_br(v)
            if f is None:
                problema(chave, "“%s” não está num formato de número que dê para ler com certeza (use 1234,50)" % v)
            else:
                corpo[chave] = f
                mostra[chave] = v

    nome = _txt(linha.get("Tipo_Acao"))
    if nome:
        i, t = res.tipo_acao(nome, _txt(linha.get("Categoria_Tipo_Acao")))
        if i is None:
            problema("tipoAcao", t)
        else:
            corpo["tipoAcao"], mostra["tipoAcao"] = i, t
    else:
        problema("tipoAcao", "está em branco")
    nome = _txt(linha.get("Unidade"))
    if nome:
        i, t = res.termo("unidade", nome)
        if i is None:
            problema("idUnidade", t)
        else:
            corpo["idUnidade"], mostra["idUnidade"] = [i], t
    else:
        problema("idUnidade", "está em branco")
    for chave, col, dim in VOCAB:
        nome = _txt(linha.get(col))
        if nome:
            i, t = res.termo(dim, nome)
            if i is None:
                problema(chave, t)
            else:
                corpo[chave], mostra[chave] = i, t
        elif chave in OBRIGATORIAS:
            problema(chave, "está em branco")

    for chave, col, tipo in (("advogados", "Advogados", "advogado"),
                             ("advogadosPartesAdversas", "Advogado_Parte_Adversa", "advogado"),
                             ("colaborador", "Colaborador", "colaborador")):
        nomes = pessoas_destino._nomes(linha.get(col))
        ids, textos = [], []
        for nome in nomes:
            i, t = res.equipe(tipo, nome)
            if i is None:
                problema(chave, t)
            elif i not in ids:
                ids.append(i)
                textos.append(t)
        if chave == "colaborador":
            if len(ids) > 1:
                problema(chave, "o processo cita %d colaboradores e o Gravar direto leva um só: deixe um e inclua os outros no NEXTT" % len(ids))
            elif ids:
                corpo["colaborador"], corpo["colaboradores"], mostra[chave] = ids[0], ids, textos[0]
        elif ids:
            corpo[chave], mostra[chave] = ids, "; ".join(textos)
        elif chave == "advogados" and not nomes:
            problema(chave, "está em branco, e o NEXTT exige um advogado")

    nomes = [x.strip() for x in _txt(linha.get("Etiquetas")).split(";") if x.strip()]
    ids, textos = [], []
    for nome in nomes:
        i, t = res.da_listagem("/api/Etiqueta/{s}/Datatable", nome, {"tipo": ""})
        if i is None:
            problema("idsEtiquetas", t)
        elif i not in ids:
            ids.append(i)
            textos.append(t)
    if ids:
        corpo["idsEtiquetas"], mostra["idsEtiquetas"] = ids, "; ".join(textos)
    nome = _txt(linha.get("Status_Julgamento"))
    if nome:
        i, t = res.da_listagem("/api/ProcessoStatusJulgamento/{s}/Datatable", nome, {})
        if i is None:
            problema("idProcessoStatusJulgamento", t)
        else:
            corpo["idProcessoStatusJulgamento"], mostra["idProcessoStatusJulgamento"] = i, t

    for chave, lista, vagas in PESSOAS:
        itens, textos = [], []
        for col, col_q in vagas:
            nome = _txt(linha.get(col))
            if not nome:
                continue
            pid, t = res.pessoa(lista, nome, data.get(lista) or [])
            if pid is None:
                problema(chave, t)
                continue
            q = _txt(linha.get(col_q))
            if not q:
                problema(chave, "falta a qualificação de “%s”" % nome)
                continue
            qid, qt = res.termo("qualificacao", q)
            if qid is None:
                problema(chave, "qualificação de “%s”: %s" % (nome, qt))
            elif any(x["idPessoa"] == pid for x in itens):
                problema(chave, "“%s” aparece duas vezes no processo" % t)
            else:
                itens.append({"idPessoa": pid, "idProcessoQualificacaoPartes": qid})
                textos.append("%s (%s)" % (t, qt))
        if itens:
            corpo[chave], mostra[chave] = itens, "; ".join(textos)
        if lista == "clientes" and not _txt(linha.get("Cliente_01")) and not _txt(linha.get("Cliente_02")):
            problema(chave, "o processo não tem cliente")
    return corpo, mostra, problemas


# ---------------------------------------------------------------- comparar
def _igual(chave: str, a, b) -> bool:
    if chave in ("listaClienteQualificacao", "listaParteAdversaQualificacao"):
        f = lambda v: sorted((str(x.get("idPessoa")), str(x.get("idProcessoQualificacaoPartes"))) for x in (v or []))
        return f(a) == f(b)
    if chave in ("advogados", "advogadosPartesAdversas", "idUnidade", "idsEtiquetas", "colaboradores"):
        return sorted(str(x) for x in (a or [])) == sorted(str(x) for x in (b or []))
    if chave in ("aberto", "dataPrescricao", "dataEncerramento", "dataPrazoEtapa"):
        return _txt(a)[:10] == _txt(b)[:10]
    if chave in ("valorCausa", "honorarioFixo", "honorarioPercentual"):
        try:
            return abs(float(a or 0) - float(b or 0)) < 0.005
        except (TypeError, ValueError):
            return _txt(a) == _txt(b)
    if chave in ("observacoesProcesso", "motivoEtapa"):
        limpa = lambda v: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _txt(v))).strip()
        return limpa(a) == limpa(b)
    return _txt(a) == _txt(b)


def _vazio(chave: str, v) -> bool:
    if v in (None, "", [], 0, 0.0, "0"):
        return True
    if chave in ("valorCausa", "honorarioFixo", "honorarioPercentual"):
        try:
            return float(v) == 0
        except (TypeError, ValueError):
            return False
    return chave in ("aberto", "dataPrescricao", "dataEncerramento") and _txt(v).startswith("0001-")


_DESCRICOES = {"tipoAcao": "descricaoTipoAcao", "situacao": "descricaoSituacao", "idUnidade": "descricaoUnidade",
               "processoComarca": "descricaoProcessoComarca", "processoVara": "descricaoProcessoVara",
               "processoTribunal": "descricaoProcessoTribunal", "processoLocal": "descricaoProcessoLocal",
               "idProcessoStatusJulgamento": "descricaoProcessoStatusJulgamento"}


def _como_esta(chave: str, corpo: dict, item: dict) -> str:
    """O valor atual do campo no destino, em palavras."""
    v = corpo.get(chave)
    if _vazio(chave, v):
        return ""
    d = _DESCRICOES.get(chave)
    if d and _txt((item.get("processo") or {}).get(d)):
        return _txt(item["processo"][d])
    if chave in ("aberto", "dataPrescricao", "dataEncerramento"):
        iso = data_iso(v)
        return "%s/%s/%s" % (iso[8:], iso[5:7], iso[:4]) if iso else _txt(v)
    if chave in ("valorCausa", "honorarioFixo", "honorarioPercentual"):
        try:
            return "{:,.2f}".format(float(v)).replace(",", "\x00").replace(".", ",").replace("\x00", ".")
        except (TypeError, ValueError):
            return _txt(v)
    if chave in ("observacoesProcesso", "motivoEtapa"):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _txt(v))).strip()
    if isinstance(v, (int, list)):
        return "cadastro nº %s" % (", ".join(str(x) for x in v) if isinstance(v, list) else v)
    return _txt(v)


def _assinar(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------- planejar
def _sem_lugar(data: dict, row: dict, linha: dict) -> list[str]:
    """Avisos sobre quem o cartao da origem cita como cliente e nao cabe nas duas vagas da linha."""
    import tela
    item = next((c for c in (data.get("consolidado") or []) if str((c.get("processo") or {}).get("Id")) == str(row.get("Id"))), {})
    fora, conferir_ = tela._sem_vinculo(data, row, linha, item)
    if fora:
        return ["Na origem este processo tem mais clientes do que os dois que vão por aqui. NÃO vão: %s. Inclua no NEXTT depois." % "; ".join(fora)]
    if conferir_:
        return ["Na origem este processo tem %d clientes (%s) e por aqui vão no máximo dois. Confira quem fica de fora e inclua no NEXTT depois." % (len(conferir_), "; ".join(conferir_))]
    return []


def _alvo_errado(dest, pid: str, linha: dict, atual: dict, registro) -> str:
    """'' se ha' certeza de que o processo `pid` do destino e' o desta linha; senao, por que nao."""
    cnj = _txt(linha.get("Numero_Processo_CNJ"))
    alvo = vinculo.so_digitos(cnj)
    if len(alvo) == 20:
        try:
            achados = dest.processos_com_cnj(cnj)
        except Exception as e:  # noqa: BLE001
            return "Não consegui conferir no destino qual é o processo %s (%s). Sem essa conferência eu não altero nada." % (cnj, str(e)[:200])
        donos = [c["id"] for c in achados if vinculo.so_digitos(c.get("numero")) == alvo]
        criado_aqui = registro and str(registro.get("id_destino") or "") == pid
        if criado_aqui and not _txt(atual.get("numero")) and donos in ([], [pid]):
            return ""                          # o Gravar direto o criou antes de haver CNJ, e o numero e' o que falta
        if len(donos) > 1:
            return "O destino tem %d processos com o número %s (nº %s): não dá para saber qual completar. Faça na tela do NEXTT." % (len(donos), cnj, ", ".join(donos))
        if donos != [pid] or vinculo.so_digitos(atual.get("numero")) != alvo:
            return "A conferência ligou esta linha ao processo %s do destino, mas o número dele não é %s (ele pode só citar esse número). Não altero: confira na tela do NEXTT." % (pid, cnj)
        return ""
    if registro and str(registro.get("id_destino") or "") == pid:
        return ""                              # sem CNJ, mas foi o proprio Gravar direto que criou este processo
    return "Esta linha não tem CNJ, então não tenho como ter certeza de que o processo %s do destino é o dela. Complete na tela do NEXTT." % pid


def planejar(data: dict, linha: dict, row: dict, dest, prazo: str = "", registro=None, envio_aberto=None) -> dict:
    """O que o Gravar direto faria com esta linha. So le.

    `row` e' a linha da sessao (com as marcas _*); `linha` e' ela como o Transpor a levaria (tela.vai). `registro` e' o
    que transpostos sabe deste processo da origem neste destino; `envio_aberto`, um envio dele sem resposta feito por
    outra sessao. `confirmar` sao frases que a tela repete na janela de confirmacao."""
    out = {"destino": dest.tenant, "acao": "criar", "id_destino": None, "campos": [], "bloqueios": [], "avisos": [],
           "confirmar": [], "assinatura": "", "liberado": dest.liberado(), "prazo": ""}
    if not out["liberado"]:
        out["bloqueios"].append("O Gravar direto está liberado só no ambiente de apresentação por enquanto; o destino desta sessão é %s." % dest.tenant.upper())
        return out
    if row.get("_envio"):
        out["bloqueios"].append("Este processo foi enviado ao NEXTT e a resposta não chegou. Confira lá e resolva esse envio antes.")
        return out
    if row.get("_gravado"):
        did = row["_gravado"].get("id")
        out["acao"], out["id_destino"] = "feito", did
        out["bloqueios"].append("Esta sessão já gravou este processo no destino%s." % ((" (processo %s)" % did) if did else ""))
        return out
    if envio_aberto:
        out["bloqueios"].append("Este processo da origem foi enviado ao NEXTT por outra sessão (%s, em %s) e a resposta não chegou. Confira lá e resolva o envio naquela sessão antes." % (envio_aberto.get("sid"), envio_aberto.get("quando")))
        return out
    existente = row.get("_ja_existe")
    alvo_id = _txt(row.get("_destino_id")) if existente else ""
    if not alvo_id and registro and registro.get("id_destino"):
        existente, alvo_id = True, _txt(registro["id_destino"])
    if existente and not alvo_id:
        out["bloqueios"].append("O destino já tem este processo, mas a conferência não guardou qual é. Refaça a conferência no Transpor.")
        return out
    if not existente and registro:
        out["bloqueios"].append("Este processo da origem já foi gravado neste destino por uma transposição anterior.")
        return out

    corpo, mostra, problemas = _montar(data, linha, dest)
    if _txt(linha.get("Equipe_Processo")):
        out["avisos"].append("A equipe do processo (%s) não vai pelo Gravar direto: inclua no NEXTT depois." % _txt(linha["Equipe_Processo"]))

    if existente:
        pid = alvo_id
        out["acao"], out["id_destino"] = "completar", pid
        try:
            atual, item = dest.ler_corpo(pid), dest.ler_item(pid)
        except Exception as e:  # noqa: BLE001
            out["bloqueios"].append("Não consegui ler o processo %s no destino: %s" % (pid, str(e)[:200]))
            return out
        errado = _alvo_errado(dest, pid, linha, atual, registro)
        if errado:
            out["bloqueios"].append(errado)
            return out
        for chave in EDITAVEIS_NO_EXISTENTE:
            if chave not in corpo or _igual(chave, corpo[chave], atual.get(chave)):
                continue
            vazio = _vazio(chave, atual.get(chave))
            out["campos"].append({"chave": chave, "campo": ROTULOS[chave], "vai": mostra[chave], "valor": corpo[chave],
                                  "esta": _como_esta(chave, atual, item), "antes": atual.get(chave),
                                  "modo": "preencher" if vazio else "substituir", "marcado": vazio})
        etapa = etapa_atual(item).get("processoFaseProcessual") or atual.get("processoFaseProcessual")
        if corpo.get("processoFaseProcessual") and _txt(etapa) != _txt(corpo["processoFaseProcessual"]):
            out["avisos"].append("Etapa processual: esta sessão traz “%s”, que não é a etapa em que o processo %s está. O Gravar direto não troca etapa de processo que já existe: se for o caso, troque na tela do NEXTT." % (mostra["processoFaseProcessual"], pid))
        for p in problemas:
            if p["chave"] in EDITAVEIS_NO_EXISTENTE and p["motivo"] != "está em branco":
                out["avisos"].append("%s: %s. Esse campo fica como está." % (p["campo"], p["motivo"]))
        if not out["campos"]:
            out["bloqueios"].append("Não há nada para completar: o que esta sessão traz já está igual no processo %s." % pid)
        out["assinatura"] = _assinar(["completar", dest.tenant, pid, out["campos"]])
        return out

    iso = data_iso(prazo)
    hoje = datetime.date.today()
    if iso and not 2000 <= int(iso[:4]) <= hoje.year + 20:
        problemas.append({"chave": "dataPrazoEtapa", "campo": ROTULOS["dataPrazoEtapa"],
                          "motivo": "o ano %s não parece certo: confira a data" % iso[:4]})
    elif iso:
        corpo["dataPrazoEtapa"] = iso
        mostra["dataPrazoEtapa"] = "%s/%s/%s" % (iso[8:], iso[5:7], iso[:4])
        out["prazo"] = iso
        if iso < hoje.isoformat():
            out["confirmar"].append("O prazo da etapa (%s) já passou." % mostra["dataPrazoEtapa"])
    else:
        problemas.append({"chave": "dataPrazoEtapa", "campo": ROTULOS["dataPrazoEtapa"],
                          "motivo": "informe a data: o NEXTT exige um prazo para a etapa"})
    if "aberto" not in corpo and not any(p["chave"] == "aberto" for p in problemas):
        problemas.append({"chave": "aberto", "campo": ROTULOS["aberto"], "motivo": "está em branco"})
    cnj = corpo.get("numero")
    if cnj and len(vinculo.so_digitos(cnj)) == 20:
        try:
            ja = [c["id"] for c in dest.processos_com_cnj(cnj)]
        except Exception as e:  # noqa: BLE001
            out["bloqueios"].append("Não consegui conferir se o destino já tem o processo %s (%s). Sem essa conferência eu não crio." % (cnj, str(e)[:200]))
            ja = []
        if ja:
            out["bloqueios"].append("O destino já tem um processo com este número (%s). Rode a conferência no Transpor para ligá-lo a esta linha." % ", ".join(ja))
    out["bloqueios"] += ["%s: %s" % (p["campo"], p["motivo"]) for p in problemas]
    out["confirmar"] += _sem_lugar(data, row, linha)
    out["avisos"] += out["confirmar"]
    for chave, rotulo in ROTULOS.items():
        if chave in mostra:
            out["campos"].append({"chave": chave, "campo": rotulo, "vai": mostra[chave]})
    out["_corpo"] = corpo
    out["assinatura"] = _assinar(["criar", dest.tenant, corpo, out["confirmar"]])
    return out


# ---------------------------------------------------------------- enviar
def corpo_de_criacao(corpo: dict) -> dict:
    c = dict(corpo)
    c["cnj"] = bool(c.get("numero"))
    c.setdefault("numero", "")
    if c.get("idUnidade"):
        c["unidade"] = c["idUnidade"][0]
    return c


def desfecho(r: dict) -> tuple[str, str]:
    """(gravado | nao_gravado | incerto, mensagem) a partir do que o core/nextt_escrita.py devolveu."""
    resp = r.get("response")
    if r.get("ok"):
        if isinstance(resp, dict) and resp.get("success") is False:
            return "nao_gravado", _txt(resp.get("message")) or "o NEXTT recusou"
        return "gravado", ""
    if r.get("erros_validacao"):
        return "nao_gravado", "; ".join(r["erros_validacao"])
    st = r.get("status_http")
    msg = _txt(r.get("mensagem_nextt") or r.get("aviso") or r.get("erro"))
    if isinstance(st, int) and 400 <= st < 500 and st != 408:
        return "nao_gravado", msg or "HTTP %s" % st
    if r.get("erro_classe") == "payload":
        return "nao_gravado", msg
    return "incerto", msg or "sem resposta"


def conferir(dest, pid, enviado: dict, mostra: dict, antes: dict | None = None) -> list[dict]:
    """Rele o processo no destino e diz, por campo enviado, se ficou (`ok` True/False; None = o NEXTT nao devolve o
    campo, nao deu para conferir). Com `antes` (o processo como estava antes do PUT), acusa tambem o que mudou sem ter
    sido pedido. Levanta se nao der para ler."""
    ficou = dest.ler_corpo(pid)
    mov = etapa_atual(dest.ler_item(pid)) if any(k in enviado for k in DA_MOVIMENTACAO) else {}
    out = []
    for chave, valor in enviado.items():
        if chave not in ROTULOS or _vazio(chave, valor):
            continue
        lido = ficou.get(chave)
        if chave in DA_MOVIMENTACAO:
            if chave not in mov and not lido:
                out.append({"chave": chave, "campo": ROTULOS[chave], "vai": mostra.get(chave, _txt(valor)), "ok": None})
                continue
            lido = mov.get(chave) or lido
        ok = _igual(chave, valor, lido)
        item = {"chave": chave, "campo": ROTULOS[chave], "vai": mostra.get(chave, _txt(valor)), "ok": ok}
        if not ok:
            item["ficou"] = "em branco" if _vazio(chave, lido) else _txt(lido)
        out.append(item)
    for chave, era in (antes or {}).items():
        if chave in enviado or chave in ("cnj", "id") or era == ficou.get(chave):
            continue
        if _vazio(chave, era) and _vazio(chave, ficou.get(chave)):
            continue
        out.append({"chave": chave, "campo": ROTULOS.get(chave, chave), "vai": "(não era para mudar)", "ok": False,
                    "ficou": "antes: %s · agora: %s" % (_txt(era) or "em branco", _txt(ficou.get(chave)) or "em branco"), "extra": True})
    return out


def criar(dest, esc, plano: dict, id_linha) -> dict:
    """Manda o POST. Devolve {desfecho, mensagem, id}. Nao confere (isso e' depois de anotar o desfecho)."""
    try:
        r = esc.criar_processo(corpo_de_criacao(plano["_corpo"]), dry_run=False, idempotency_key="direto-%s" % id_linha)
    except Exception as e:  # noqa: BLE001 - o pedido pode ter saido: nao sei se gravou
        return {"desfecho": "incerto", "mensagem": str(e)[:300], "id": None}
    d, msg = desfecho(r)
    return {"desfecho": d, "mensagem": msg, "id": pontas._id_da_resposta(r.get("response")) if d == "gravado" else None}


def completar(dest, esc, plano: dict, chaves: list) -> dict:
    """PUT com o processo inteiro e so os campos escolhidos trocados. Relê antes: se algum deles mudou no destino desde
    o plano, nao envia."""
    pid = plano["id_destino"]
    escolhidos = [c for c in plano["campos"] if c["chave"] in set(chaves)]
    if not escolhidos:
        return {"desfecho": "nao_gravado", "mensagem": "nenhum campo escolhido", "id": pid}
    mud = {c["chave"]: c["valor"] for c in escolhidos}
    try:
        corpo = dest.ler_corpo(pid)
    except Exception as e:  # noqa: BLE001 - so leitura ate aqui
        return {"desfecho": "nao_gravado", "mensagem": "não consegui reler o processo antes de enviar: %s" % str(e)[:250], "id": pid}
    for c in escolhidos:
        if not _igual(c["chave"], c["antes"], corpo.get(c["chave"])):
            return {"desfecho": "nao_gravado", "mensagem": "o campo %s mudou no NEXTT depois que você viu o plano. Confira de novo." % c["campo"], "id": pid}
    antes = dict(corpo)
    if not corpo.get("processoFaseProcessual"):
        # o PUT exige a etapa e o processo a devolve nula: vai a que esta em vigor, que o NEXTT reconhece e nao duplica
        try:
            etapa = etapa_atual(dest.ler_item(pid)).get("processoFaseProcessual")
        except Exception as e:  # noqa: BLE001 - so leitura ate aqui
            return {"desfecho": "nao_gravado", "mensagem": "não consegui ler a etapa do processo antes de enviar: %s" % str(e)[:250], "id": pid}
        if etapa:
            corpo["processoFaseProcessual"] = etapa
    corpo.update(mud)
    if "numero" in mud:
        corpo["cnj"] = True
    try:
        r = esc.atualizar_processo(int(pid), corpo, dry_run=False, payload_completo=True, idempotency_key="direto-upd-%s" % pid)
    except Exception as e:  # noqa: BLE001
        return {"desfecho": "incerto", "mensagem": str(e)[:300], "id": pid, "antes": antes}
    d, msg = desfecho(r)
    return {"desfecho": d, "mensagem": msg, "id": pid, "antes": antes}

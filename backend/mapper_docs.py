"""backend/mapper_docs.py - dossie (documentos) -> linhas dos templates de import.

Irmao do mapper.py: aquele traduz NEXTT->NEXTT, este traduz DOCUMENTO->NEXTT. Os dois
desembocam nas MESMAS colunas (mapper.COLS_CLIENTES / COLS_PROCESSOS), de proposito: a
partir daqui o caminho ja existe (gerar-xlsx -> validar -> importar em lotes -> criar
pasta) e nao precisou ser duplicado.

O QUE ELE NAO PREENCHE, e por que: Situacao, Tipo_Acao, Comarca, Vara, Tribunal, Etapa.
Esses entram no NEXTT POR NOME e, se a grafia nao casar com o cadastro, o import CRIA
um termo novo (README, secao Vocabulario). Documento de cliente nao diz nenhum deles com
seguranca - quem diz e' o advogado ao autuar. Entao ficam VAZIOS e a tela oferece o
buscador do destino (/api/vocabulario/sugestoes/{dimensao}), que ja existia. Preencher
por chute aqui seria poluir o cadastro de producao com termo inventado.
"""
from __future__ import annotations

from datetime import date

import config
import mapper

# Qualificacao das partes na autuacao trabalhista (o padrao dos tenants-sindicato -
# mesma premissa de mapper._area_trabalhista).
QUALIF_CLIENTE_TRAB = "RECLAMANTE"
QUALIF_ADVERSA_TRAB = "RECLAMADO(A)"
QUALIF_CLIENTE_CIVEL = "AUTOR(A)"
QUALIF_ADVERSA_CIVEL = "RÉU"


def _v(campos: dict, nome: str) -> str:
    return str((campos.get(nome) or {}).get("valor") or "").strip()


def _overrides_destino() -> dict:
    """Valores fixos do destino (Unidade, Advogados). Ignora placeholders REPLACE."""
    out = {}
    for k, val in (config.OVERRIDES_PROCESSO or {}).items():
        if k.startswith("_") or "REPLACE" in str(val):
            continue
        out[k] = val
    return out


def map_cliente(campos: dict) -> dict:
    """Dossie -> 1 linha de template_clientes (42 colunas), sem sobra nem falta."""
    doc = _v(campos, "cpf_cnpj")
    tipo_pessoa = "JURIDICA_DIREITO_PRIVADO" if len(
        [c for c in doc if c.isdigit()]) == 14 else "FISICA"
    row = {c: "" for c in mapper.COLS_CLIENTES}
    row.update({
        "tipo_de_pessoa": tipo_pessoa,
        "nome_completo_razao_social": _v(campos, "nome_completo_razao_social"),
        "apelido_nome_fantasia": _v(campos, "apelido_nome_fantasia"),
        "cpf_cnpj": doc,
        "rg_inscricao_estadual": _v(campos, "rg_inscricao_estadual"),
        "orgao_emissor": _v(campos, "orgao_emissor"),
        "data_de_nascimento": _v(campos, "data_de_nascimento"),
        "estado_civil": _v(campos, "estado_civil"),
        "nacionalidade": _v(campos, "nacionalidade"),
        "profissao": _v(campos, "profissao"),
        "sexo": _v(campos, "sexo"),
        "ctps": _v(campos, "ctps"),
        "ctps_serie": _v(campos, "ctps_serie"),
        "nit_pis_pasep": _v(campos, "nit_pis_pasep"),
        "cnh": _v(campos, "cnh"),
        "nome_pai": _v(campos, "nome_pai"),
        "nome_mae": _v(campos, "nome_mae"),
        "telefone_1": _v(campos, "telefone_1"),
        "email": _v(campos, "email"),
        "cep": _v(campos, "cep"),
        "uf": _v(campos, "uf"),
        "cidade": _v(campos, "cidade"),
        "bairro": _v(campos, "bairro"),
        "logradouro": _v(campos, "logradouro"),
        "numero": _v(campos, "numero"),
        "complemento": _v(campos, "complemento"),
    })
    return row


def map_parte_adversa(campos: dict) -> dict | None:
    """O empregador lido na CTPS/TRCT vira a PARTE ADVERSA (pessoa juridica).

    None quando nenhum documento nomeou empregador - autuacao civel/previdenciaria,
    por exemplo, nao tem. Nao inventa parte adversa.
    """
    nome = _v(campos, "_empregador")
    if not nome:
        return None
    cnpj = _v(campos, "_cnpj_empregador")
    row = {c: "" for c in mapper.COLS_CLIENTES}
    row.update({
        "tipo_de_pessoa": "JURIDICA_DIREITO_PRIVADO",
        "nome_completo_razao_social": nome,
        "cpf_cnpj": cnpj,
    })
    return row


def _observacoes_vinculo(campos: dict) -> str:
    """Resumo do vinculo empregaticio em texto - o que a planilha de processo nao tem
    coluna para guardar, mas o advogado precisa ler ao autuar."""
    partes = []
    for rotulo, campo in (("Admissao", "_data_admissao"), ("Demissao", "_data_demissao"),
                          ("Funcao", "profissao"), ("Salario", "_salario"),
                          ("Motivo da rescisao", "_motivo_rescisao"),
                          ("CNPJ do empregador", "_cnpj_empregador")):
        val = _v(campos, campo)
        if val:
            partes.append("{}: {}".format(rotulo, val))
    return " | ".join(partes)


def map_processo(campos: dict, trabalhista: bool = True, id_linha: int = 1) -> dict:
    """Dossie -> 1 linha de template_processos, com os campos de vocabulario VAZIOS."""
    row = {c: "" for c in mapper.COLS_PROCESSOS}
    row.update({
        "Id": id_linha,
        "Data_Abertura": date.today().strftime("%d/%m/%Y"),
        "Cliente_01": _v(campos, "nome_completo_razao_social"),
        "Qualificacao_do_Cliente_01": (QUALIF_CLIENTE_TRAB if trabalhista
                                       else QUALIF_CLIENTE_CIVEL),
        "Parte_Adversa_01": _v(campos, "_empregador"),
        "Qualificacao_Parte_Adversa_01": ((QUALIF_ADVERSA_TRAB if trabalhista
                                           else QUALIF_ADVERSA_CIVEL)
                                          if _v(campos, "_empregador") else ""),
        "Observacoes_Processo": _observacoes_vinculo(campos),
    })
    row.update(_overrides_destino())     # Unidade / Advogados fixos do destino
    return row


# Campos que a tela cobra do humano antes de liberar a geracao das planilhas.
# CPF e nome sem os quais o ValidarClienteExcel do destino reprova a linha.
# Ordem de leitura e rotulos legiveis dos campos do dossie.
#
# A ordem NAO e' a das colunas do template: e' a ordem em que um advogado le uma
# qualificacao (quem e' a pessoa -> documentos -> filiacao -> contato -> endereco ->
# vinculo). Quem confere le de cima para baixo e para no primeiro campo errado.
#
# ATENCAO: o frontend tem uma copia disto (CAMPOS_ORDEM / CAMPO_LABEL em
# frontend/index.html). Mexeu aqui, mexa la - ou o chat e a tela passam a chamar o
# mesmo campo por nomes diferentes.
CAMPOS_ORDEM = [
    "nome_completo_razao_social", "cpf_cnpj", "rg_inscricao_estadual", "orgao_emissor",
    "data_de_nascimento", "sexo", "estado_civil", "nacionalidade", "profissao",
    "nome_mae", "nome_pai", "nit_pis_pasep", "ctps", "ctps_serie", "cnh",
    "telefone_1", "email",
    "cep", "logradouro", "numero", "complemento", "bairro", "cidade", "uf",
    "_empregador", "_cnpj_empregador", "_data_admissao", "_data_demissao",
    "_salario", "_motivo_rescisao",
    # Requerimento do INSS e comprovante da Receita. Sem estas duas linhas o campo
    # aparecia na tela como 'Der' e 'Cid' - o fallback de rotulo (troca '_' por espaco
    # e capitaliza) so serve para nome composto, nao para sigla.
    "_protocolo_inss", "_der", "_nb", "_especie_beneficio", "_cid",
    "_tipo_incapacidade", "_categoria_segurado", "_data_inicio_sintomas",
    "_resultado_administrativo", "_agencia_inss",
    "_situacao_cpf", "_data_inscricao_cpf",
]

CAMPO_LABEL = {
    "nome_completo_razao_social": "Nome", "cpf_cnpj": "CPF/CNPJ",
    "rg_inscricao_estadual": "RG", "orgao_emissor": "Orgao emissor",
    "data_de_nascimento": "Nascimento", "sexo": "Sexo", "estado_civil": "Estado civil",
    "nacionalidade": "Nacionalidade", "profissao": "Profissao",
    "nome_mae": "Nome da mae", "nome_pai": "Nome do pai", "nit_pis_pasep": "PIS/NIT",
    "ctps": "CTPS", "ctps_serie": "Serie", "cnh": "CNH", "telefone_1": "Telefone",
    "email": "E-mail", "cep": "CEP", "logradouro": "Logradouro", "numero": "Numero",
    "complemento": "Complemento", "bairro": "Bairro", "cidade": "Cidade", "uf": "UF",
    "_empregador": "Empregador (parte adversa)", "_cnpj_empregador": "CNPJ do empregador",
    "_data_admissao": "Admissao", "_data_demissao": "Demissao", "_salario": "Salario",
    "_motivo_rescisao": "Motivo da rescisao",
    # Requerimento do INSS - sao os campos que definem a TESE, nao a qualificacao.
    "_protocolo_inss": "Protocolo do requerimento", "_der": "DER (entrada do pedido)",
    "_nb": "NB (numero do beneficio)", "_especie_beneficio": "Especie do beneficio",
    "_cid": "CID", "_tipo_incapacidade": "Tipo de incapacidade",
    "_categoria_segurado": "Categoria do segurado",
    "_data_inicio_sintomas": "Inicio dos sintomas (DID)",
    "_resultado_administrativo": "Resultado administrativo",
    "_agencia_inss": "Agencia do INSS",
    # Comprovante da Receita. A situacao importa por um motivo pratico: CPF fora de
    # REGULAR trava beneficio, e isso costuma aparecer depois do protocolo.
    "_situacao_cpf": "Situacao do CPF", "_data_inscricao_cpf": "Inscricao no CPF",
}


# Nome curto de cada tipo de documento, para caber numa linha de tabela.
# extracao.TIPOS traz a descricao longa ("Documento de identidade (RG)"); aqui e' a
# versao que a tela e o chat mostram.
TIPO_DOC_LABEL = {
    "rg": "RG", "cnh": "CNH", "cpf": "CPF",
    "comprovante_residencia": "Comprovante de residencia", "ctps": "CTPS",
    "trct": "TRCT", "contracheque": "Contracheque", "fgts": "FGTS",
    "procuracao": "Procuracao", "contrato_honorarios": "Contrato",
    "declaracao": "Declaracao", "certidao": "Certidao",
    "ficha_atendimento": "Ficha de atendimento", "outro": "Nao classificado",
}


def vocabulario() -> dict:
    """Vocabulario de exibicao servido a' tela - fonte UNICA, sem copia no frontend."""
    return {"ordem": CAMPOS_ORDEM, "labels": CAMPO_LABEL, "tipos": TIPO_DOC_LABEL}


def rotulo(campo: str) -> str:
    return CAMPO_LABEL.get(campo) or campo.replace("_", " ").strip().capitalize()


def em_ordem(campos: dict) -> list[str]:
    """Campos presentes, na ordem de leitura. O que nao estiver na lista vai no fim."""
    conhecidos = [c for c in CAMPOS_ORDEM if (campos.get(c) or {}).get("valor")]
    resto = sorted(c for c in campos
                   if c not in CAMPOS_ORDEM and (campos.get(c) or {}).get("valor"))
    return conhecidos + resto


OBRIGATORIOS_CLIENTE = ["nome_completo_razao_social", "cpf_cnpj"]

# Campos que dizem QUEM E' a pessoa. Divergencia aqui nao e' 'dado a conferir' - e'
# sinal de que os documentos falam de PESSOAS DIFERENTES.
#
# Descoberto em 2026-08-19 com um caso real: uma CNH e uma identidade de duas pessoas
# distintas cairam na mesma autuacao. O sistema marcou 5 conflitos... e liberou a
# geracao da peca assim mesmo, porque 'pode_gerar' olhava so os obrigatorios VAZIOS.
# Nome preenchido com o nome errado nao e' campo vazio - e' pior que campo vazio.
CAMPOS_IDENTIDADE = ("nome_completo_razao_social", "cpf_cnpj", "data_de_nascimento",
                     "nome_mae", "nome_pai", "rg_inscricao_estadual")

# Campos que valem a pena pedir pra IA quando a regra nao achou (ordem = utilidade).
DESEJADOS_IA = [
    "nome_completo_razao_social", "cpf_cnpj", "rg_inscricao_estadual", "orgao_emissor",
    "data_de_nascimento", "estado_civil", "nacionalidade", "profissao", "sexo",
    "nome_mae", "nome_pai", "nit_pis_pasep", "ctps", "telefone_1", "email",
    "cep", "uf", "cidade", "bairro", "logradouro", "numero",
    "_empregador", "_cnpj_empregador", "_data_admissao", "_data_demissao", "_salario",
]


def pendencias(campos: dict) -> dict:
    """O que impede de seguir. A tela usa isso para habilitar/desabilitar o proximo passo."""
    faltam = [c for c in OBRIGATORIOS_CLIENTE if not _v(campos, c)]
    conflitos = sorted(k for k, v in campos.items() if v.get("conflito"))
    revisar = sorted(k for k, v in campos.items()
                     if not k.startswith("_") and (v.get("confianca") or 0) < 0.60)

    # Divergencia em campo de IDENTIDADE = documentos de pessoas diferentes. Junta o
    # que cada documento afirmou, para o humano ver a contradicao em vez de so um
    # aviso generico: "a CNH diz X, a identidade diz Y".
    divergencia = []
    for campo in CAMPOS_IDENTIDADE:
        v = campos.get(campo) or {}
        if not v.get("conflito"):
            continue
        versoes = [{"valor": v.get("valor"), "doc": v.get("doc", "")}]
        versoes += [{"valor": a.get("valor"), "doc": a.get("doc", "")}
                    for a in (v.get("alternativas") or []) if a.get("relevante")]
        divergencia.append({"campo": campo, "versoes": versoes})

    return {"obrigatorios_faltando": faltam, "conflitos": conflitos,
            "confianca_baixa": revisar,
            "identidades_divergentes": divergencia,
            # BLOQUEIA: peca com o nome da pessoa errada e' pior que peca nao gerada.
            "pode_gerar": not faltam and not divergencia}

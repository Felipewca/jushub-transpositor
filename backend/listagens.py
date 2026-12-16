# -*- coding: utf-8 -*-
"""backend/listagens.py - as listagens do NEXTT (Configuracoes) dentro da aba "Tela a tela", dos dois lados da sessao.

ENTRADA : a sessao (diz quem e' a origem e quem e' o destino), o lado, a listagem, o texto da busca e a pagina
PROCESSO: o mesmo POST .../Datatable que a tela de Configuracoes do NEXTT faz (e' consulta paginada)
SAIDA   : colunas e linhas prontas para a tela, SO com os campos declarados aqui (a resposta traz usuarios, enderecos etc.)
FALLBACK (P3): lado sem NEXTT -> 'sem_nextt'; ambiente fora do ar ou login recusado -> 'erro' com o motivo
IDEMPOTENTE: so le. Nao cria, nao edita e nao apaga nada no NEXTT.
CAPACIDADE (P6): uma pagina de POR_PAGINA itens por pedido (comarcas tem ~5.570).
"""
from __future__ import annotations

import re

import config

POR_PAGINA = 25


def _L(grupo, chave, titulo, caminho, colunas, extra=None, pede=None):
    return {"grupo": grupo, "chave": chave, "titulo": titulo, "caminho": caminho, "colunas": colunas,
            "extra": extra or {}, "pede": pede or [c[0] for c in colunas]}


ID, DESC, ATIVO = ("id", "ID", "id"), ("descricao", "Descrição", "texto"), ("ativo", "Situação", "ativo")
SIMPLES = (ID, DESC, ATIVO)

# na ordem do menu de Configuracoes do NEXTT
CATALOGO = (
    _L("Pessoas", "cliente_qualificacoes", "Cliente qualificação", "/api/ClienteQualificacao/{s}/Datatable",
       (ID, DESC, ("tag", "Tag", "texto"), ("tagParteAdversa", "Tag parte adversa", "texto")), {"escritorio": "{s}"}),
    _L("Pessoas", "cargos", "Cargo", "/api/ColaboradorCargo/{s}/Datatable", SIMPLES),
    _L("Pessoas", "unidades", "Unidades", "/api/Unidade/{s}/Datatable", SIMPLES),
    _L("Pessoas", "setores", "Setor", "/api/Setor/{s}/Datatable", (ID, DESC, ("descricaoUnidade", "Unidade", "texto"), ATIVO)),
    _L("Pessoas", "equipes", "Equipe", "/api/Equipe/{s}/Datatable", (ID, DESC, ("descricaoSetor", "Setor", "texto"), ATIVO)),
    _L("Pessoas", "vinculados", "Tipo de pessoa vinculada", "/api/PessoaVinculadaTipo/{s}/Datatable", (ID, DESC)),
    _L("Processos", "situacoes", "Situações", "/api/ProcessoSituacao/{s}/Datatable",
       (ID, ("situacao", "Situação", "texto"), ("processoFinalizado", "Processo finalizado", "simnao"), ("ativo", "Ativo", "ativo"))),
    _L("Processos", "tipos_acao", "Tipo de ações", "/api/ProcessoTipoAcao/{s}/Datatable",
       (ID, DESC, ("categoria", "Área do direito", "texto"), ATIVO), {"idProcessoTipoAcaoCategoria": 0, "status": "TODOS"}),
    _L("Processos", "ritos", "Rito Processual", "/api/RitoProcessual/{s}/Datatable", SIMPLES),
    _L("Processos", "areas", "Áreas do direito", "/api/ProcessoTipoAcaoCategoria/{s}/Datatable", SIMPLES),
    _L("Processos", "comarcas", "Comarcas", "/api/ProcessoComarca/{s}/Datatable", (ID, DESC)),
    _L("Processos", "etapas", "Tipo etapas processuais", "/api/ProcessoFaseProcessual/{s}/Datatable",
       (ID, DESC, ("tipoEtapa", "Tipo", "texto"), ("qtdDiasConcluirFase", "Dias para concluir", "texto"), ("etapaFinal", "Etapa final", "simnao"), ATIVO)),
    _L("Processos", "locais", "Locais físicos", "/api/ProcessoLocalFisico/{s}/Datatable", (ID, DESC)),
    _L("Processos", "tribunais", "Tribunais", "/api/ProcessoTribunal/{s}/Datatable",
       (ID, DESC, ("descricaoUf", "UF", "texto"), ("sigla", "Sigla", "texto"))),
    _L("Processos", "varas", "Varas", "/api/ProcessoVara/{s}/Datatable",
       (ID, DESC, ("nomeJuiz", "Magistrado", "texto"), ("descricaoProcessoComarca", "Comarca", "texto"), ATIVO)),
    _L("Processos", "magistrados", "Magistrado", "/api/Juiz/{s}/Datatable", (ID, ("nome", "Nome", "texto"), ATIVO)),
    _L("Processos", "etiquetas", "Etiqueta", "/api/Etiqueta/{s}/Datatable",
       (ID, DESC, ("etiquetaProcesso", "Etiqueta processo", "simnao"), ("etiquetaAtividade", "Etiqueta atividade", "simnao"),
        ("etiquetaPessoa", "Etiqueta pessoa", "simnao"), ("cor", "Cor", "cor"), ATIVO), {"tipo": ""}),
    _L("Processos", "qualificacoes", "Qualificação processual das partes", "/api/ProcessoQualificacaoPartes/Datatable/{s}",
       (ID, DESC, ("tipo", "Tipo", "texto"), ATIVO), {"escritorio": "{s}"}),
    _L("Processos", "julgamento", "Status de julgamento", "/api/ProcessoStatusJulgamento/{s}/Datatable", SIMPLES),
    _L("Processos", "sistemas", "Sistema judicial eletrônico", "/api/SistemaJudicialEletronico/{s}/Datatable", SIMPLES),
    _L("Documentos", "fichas", "Fichas personalizadas", "/api/FormularioPersonalizado/{s}/Datatable",
       (ID, DESC, ("obrigatorioProcesso", "Obrigatória no processo", "simnao"))),
    _L("Documentos", "doc_externo", "Documento externo tipo", "/api/DocumentoExternoTipo/{s}/Datatable", SIMPLES),
)
_POR_CHAVE = {x["chave"]: x for x in CATALOGO}
_COR = re.compile(r"^(#[0-9a-fA-F]{3,8}|rgba?\([0-9.,%\s]+\))$")


def menu() -> list:
    return [{"grupo": x["grupo"], "chave": x["chave"], "titulo": x["titulo"]} for x in CATALOGO]


def _celula(v, tipo: str):
    if tipo in ("ativo", "simnao"):
        return v if isinstance(v, bool) else None
    if v is None or isinstance(v, (dict, list, bool)):
        return ""
    t = str(v).strip()[:400]
    if tipo == "cor":
        return t if _COR.match(t) else ""
    return t


def corpo(item: dict, slug: str, q: str, inicio: int) -> dict:
    c = {"order": [{"column": 0, "dir": "desc"}], "search": {"value": q, "regex": False},
         "length": POR_PAGINA, "start": inicio, "draw": 1,
         "columns": [{"data": k, "name": "", "orderable": True, "searchable": True, "search": {"value": "", "regex": False}}
                     for k in item["pede"]]}
    for k, v in item["extra"].items():
        c[k] = v.format(s=slug) if isinstance(v, str) else v
    return c


def ler(data: dict, lado: str, chave: str, q: str, inicio: int, cliente) -> dict:
    """`cliente(tenant)` devolve um NexttClient ja logado. O ambiente vem SEMPRE da sessao, nunca de quem pede."""
    item = _POR_CHAVE.get(chave)
    if item is None or lado not in ("origem", "destino"):
        raise ValueError("listagem ou lado desconhecido")
    tenant = str(data.get(lado) or "").strip()
    out = {"estado": "ok", "motivo": "", "lado": lado, "ambiente": tenant, "chave": chave, "titulo": item["titulo"],
           "colunas": [{"rotulo": r, "tipo": t} for _, r, t in item["colunas"]], "linhas": [], "total": 0,
           "inicio": 0, "por_pagina": POR_PAGINA}
    if not tenant and lado == "destino":
        tenant = out["ambiente"] = config.DESTINO
    if tenant not in config.TENANTS:
        out.update(estado="sem_nextt", motivo="%s desta sessão não é um ambiente NEXTT cadastrado no Transpositor." % ("A origem" if lado == "origem" else "O destino"))
        return out
    q = str(q or "").strip()[:200]
    inicio = max(0, int(inicio or 0))
    try:
        cli = cliente(tenant)
        r = cli._req("POST", item["caminho"].format(s=cli.slug), json=corpo(item, cli.slug, q, inicio))
    except Exception as ex:  # noqa: BLE001 - ambiente fora do ar vira aviso na tela (P3)
        out.update(estado="erro", motivo="Não consegui ler %s no NEXTT de %s: %s" % (item["titulo"], tenant.upper(), str(ex)[:240]))
        return out
    linhas = r.get("data") if isinstance(r, dict) else None
    if not isinstance(linhas, list):
        out.update(estado="erro", motivo="O NEXTT de %s respondeu %s em um formato que eu não conheço." % (tenant.upper(), item["titulo"]))
        return out
    out["linhas"] = [[_celula(x.get(k), t) for k, _, t in item["colunas"]] for x in linhas if isinstance(x, dict)]
    total = r.get("recordsFiltered")
    out["total"] = total if isinstance(total, int) else len(out["linhas"])
    out["inicio"] = inicio
    return out

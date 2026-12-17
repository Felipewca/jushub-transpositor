"""Criacao da pasta do processo no servidor (Arquivo Virtual), reusando o projeto
"Criacao de ID" (app_standalone) como biblioteca - sem subir o Flask dele.

Apos importar um processo no NEXTT (que gera um novo ID), esta camada cria a pasta
NNNN == nextt_id no Arquivo Virtual + subpastas (DOCS NAO UTILIZADOS / INTERNO /
PROCESSO) e, opcionalmente, a peca "Atendimento Processual" (.docx/.pdf).

Ponto de entrada: app_standalone.criar_pasta_id(idp, area, nx, id_peca, criar_peca,
fazer_pdf, dry_run, raiz, completar). dry_run=True apenas simula (nao escreve).
"""
from __future__ import annotations

import sys

import celula
import config

# 2026-08-18: o caminho apontava para docs/"Criação de ID" (ROOT.parent.parent), pasta
# que nao existe - a real e' docs/referencias/"CRIAÇÃO DE ID" (ROOT.parent). Resquicio do
# achatamento da arvore (mesma familia de ERR-041/043, que ja tinha quebrado o caminho
# dos templates). Efeito: INTEGRACAO_OK vinha False em silencio e o passo "criar pasta no
# servidor" aparecia como indisponivel no ambiente onde ele FUNCIONA. A lista mantem o
# caminho antigo para quem ainda tiver a arvore pre-achatamento.
_CANDIDATOS_CID = (
    config.ROOT.parent / "CRIAÇÃO DE ID",         # oficial (docs/referencias/)
    config.ROOT.parent / "Criação de ID",         # mesma pasta, grafia antiga
    config.ROOT.parent.parent / "Criação de ID",  # arvore pre-achatamento
)
_CID_DIR = next((p for p in _CANDIDATOS_CID if p.exists()), _CANDIDATOS_CID[0])
if _CID_DIR.exists() and str(_CID_DIR) not in sys.path:
    sys.path.insert(0, str(_CID_DIR))

try:
    import app_standalone as _cid  # type: ignore
    INTEGRACAO_OK = True
except Exception:  # degraded: projeto nao encontrado ou deps faltando
    _cid = None  # type: ignore
    INTEGRACAO_OK = False

ID_PECA_ATENDIMENTO = 46


def _raiz():
    if not INTEGRACAO_OK:
        return None
    try:
        return _cid.resolver_av()
    except Exception:
        return None


def raiz_av() -> str | None:
    r = _raiz()
    return str(r) if r else None


def contas_disponiveis() -> list[dict]:
    """Contas NEXTT que podem ASSINAR a peca ('quem criou'). [{id,label}]."""
    if not INTEGRACAO_OK:
        return []
    try:
        contas = _cid.listar_contas() or []
        return [{"id": str(c.get("id")),
                 "label": c.get("label") or c.get("email") or str(c.get("id"))}
                for c in contas]
    except Exception:
        return []


def _conta(conta_id):
    """Instancia + autentica um Nextt para gerar a peca. None se indisponivel."""
    if not conta_id:
        return None
    try:
        _cid.listar_contas()
        dados = getattr(_cid, "_CONTAS_FULL", {}).get(str(conta_id))
        if not dados:
            return None
        nx = _cid.Nextt(dados)
        nx.autenticar()
        return nx
    except Exception:
        return None


def escritorio_da_conta(conta_id) -> str | None:
    """O escritorio do NEXTT em que esta conta gera a peca. None se a conta nao existe."""
    if not INTEGRACAO_OK or conta_id in (None, ""):
        return None
    try:
        _cid.listar_contas()
        dados = getattr(_cid, "_CONTAS_FULL", {}).get(str(conta_id))
        return str(dados.get("escritorio") or _cid.CFG["escritorio"]) if dados else None
    except Exception:
        return None


def _com_peca_na_pasta(idp, raiz, fazer_pdf: bool) -> dict | None:
    """Ao completar uma pasta: se o .docx da peca ja' esta la', ele nao e' gerado de novo (alguem pode ter preenchido o
    documento); no maximo se faz o PDF dele. None = nao ha' .docx, segue o caminho normal."""
    pasta = _cid.resolver_destino(int(idp), "", raiz)
    docx, pdf = pasta / _cid.NOME_DOCX, pasta / _cid.NOME_PDF
    if not docx.exists():
        return None
    reg = {"id_pasta": int(idp), "destino": str(pasta), "completar": True, "status": "completada",
           "peca": {"ok": True, "ja_existia": True}}
    if fazer_pdf and not pdf.exists():
        conv = _cid.docx_para_pdf(docx, pdf)
        if not conv.get("ok"):
            reg["status"] = "completada_peca_pendente"
            reg["peca"] = {"ok": False, "etapa": "pdf", "erro": conv.get("erro"), "pdf_pendente": True}
    return reg


def criar_pastas(ids, criar_peca: bool = False, fazer_pdf: bool = False,
                 dry_run: bool = True, conta_id=None, completar: bool = False) -> dict:
    """Cria a pasta no servidor para cada ID. dry_run=True so simula (preview).

    Retorna {ok, disponivel, raiz, dry_run, resultados:[reg], erro}. Cada reg traz
    reg['status'] em {criada, criada_peca_pendente, pulada, erro, preview, ...}.
    """
    if not INTEGRACAO_OK:
        return {"ok": False, "disponivel": False, "raiz": None, "dry_run": dry_run,
                "resultados": [],
                "erro": "integracao 'Criacao de ID' indisponivel (projeto nao encontrado/importavel)"}

    if not dry_run:
        celula.exigir_gravacao("criar pasta no ARQUIVO VIRTUAL")
    raiz = _raiz()
    try:
        raiz_ok, fora_do_ar = bool(raiz) and getattr(raiz, "is_dir", lambda: False)(), False
    except OSError:
        # 2026-12-08: ligação caída = pasta fechada (PermissionError) ou montagem morta (erro 107). O `is_dir` estoura
        # em vez de dizer "não", e a tela recebia "Internal Server Error". Vale também para a simulação: sem enxergar o
        # arquivo, ela diria "vai criar" para pasta que já existe.
        raiz_ok, fora_do_ar = False, True
    # 2026-12-08: na célula, "a pasta existe?" não basta. Com a ligação ao Nextcloud caída pode sobrar uma pasta vazia
    # com o mesmo nome, e a criação responderia "criada" sem nada chegar ao escritório.
    if fora_do_ar or (celula.ATIVA and not dry_run and not (raiz_ok and _cid._parece_av(raiz))):
        return {"ok": False, "disponivel": True, "raiz": str(raiz), "dry_run": dry_run, "resultados": [],
                "erro": "O Arquivo Virtual não está disponível agora (a ligação com o Nextcloud pode ter caído). "
                        "Nenhuma pasta foi criada."}
    if not raiz_ok and not dry_run:
        return {"ok": False, "disponivel": True, "raiz": str(raiz) if raiz else None,
                "dry_run": dry_run, "resultados": [],
                "erro": "Arquivo Virtual (raiz) nao encontrado - configure em 'Criacao de ID/config.json'"}

    nx = _conta(conta_id) if criar_peca else None
    if criar_peca and nx is None:
        return {"ok": False, "disponivel": True, "raiz": str(raiz) if raiz else None,
                "dry_run": dry_run, "resultados": [],
                "erro": "peca pedida mas nenhuma conta NEXTT valida (conta_id) - ver contas_disponiveis()"}

    resultados = []
    for idp in ids:
        try:
            reg = _com_peca_na_pasta(idp, raiz, bool(fazer_pdf)) if completar and criar_peca and not dry_run else None
            if reg is not None:
                resultados.append(reg)
                continue
            reg = _cid.criar_pasta_id(idp, "", nx, ID_PECA_ATENDIMENTO,
                                      bool(criar_peca), bool(fazer_pdf), bool(dry_run), raiz, bool(completar))
        except Exception as e:
            reg = {"id": idp, "status": "erro", "erro": str(e)}
        resultados.append(reg)
    return {"ok": True, "disponivel": True, "raiz": str(raiz) if raiz else None,
            "dry_run": bool(dry_run), "resultados": resultados, "erro": None}

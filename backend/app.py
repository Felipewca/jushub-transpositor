"""Transpositor NEXTT - hub de orquestracao (FastAPI).

Fluxo (ETD):
  1. /api/minerar      -> le o tenant-origem (Datatable+Item+Pessoa+Anexos), mapeia
  2. /api/sessao/{id}  -> tela humana revisa/completa (Desinfeccao)
  3. /api/gerar-xlsx   -> preenche os templates oficiais
  4. /api/validar      -> sobe Anexo + Validar*Excel no destino (preview + erros + novos termos)
  5a. /api/importar    -> commit (Dados*Excel) - GATE HUMANO (confirmar=true)
  5b. /api/download    -> baixa o xlsx para import manual pela tela do NEXTT

Nada grava em producao sem confirmacao explicita (CLAUDE.md 0.1/0.6).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import uuid
from pathlib import Path

import requests
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

import ambientes
import aquecimento
import autuacao
import canal_mensageria
import celula
import config
import criacao_pasta
import decisoes
import descoberta
import direto
import direto_pessoas
import equivalencia
import exigencias
import transpostos
import pastas_sessao
import pessoas_destino
import fichas_destino
import incongruencias
import lotes
import conhecimento
import sugestoes
import tela
import tela_origem
import tela_editar
import listagens
import fichas
import mapper
import mapper_docs
import previa
import tunel
import vinculo
import pecas
import xlsx_io
from anexos import AnexoNaoMostravel, CAPAS_OK, baixar_anexos, consolidar_pdfs, pdf_do_anexo
from nextt_api import NexttClient, NexttError
from vocabulario import Vocabulario, avisos_para_novos_termos

# Coluna do relatorio de validacao -> dimensao do vocabulario (reconciliavel).
# Colunas ausentes = entidade (Cliente/Parte) ou nao-reconciliavel (Status/Etiquetas):
# sao criadas normalmente, nao recebem flag de decisao.
COLUNA_DIMENSAO = {
    "Situacao": "situacao", "Tipo_Acao": "tipo_acao",
    "Categoria_Tipo_Acao": "categoria_tipo_acao", "Categoria_tipo_acao": "categoria_tipo_acao",
    "Unidade": "unidade", "Comarca": "comarca", "Vara": "vara", "Tribunal": "tribunal",
    "Local_Fisico": "local_fisico", "Etapa": "etapa", "Colaborador": "colaborador",
    "Qualificacao_do_Cliente_01": "qualificacao", "Qualificacao_do_Cliente_02": "qualificacao",
    "Qualificacao_Parte_Adversa_01": "qualificacao", "Qualificacao_Parte_Adversa_02": "qualificacao",
}

# dimensao -> path do Select2 do DESTINO (para o buscador de alvo do mapeamento)
_SELECT2_DIM = {
    "qualificacao": "/api/ProcessoQualificacaoPartes/Select2/{s}/Selecione",
    "situacao": "/api/ProcessoSituacao/Select2/{s}",
    "tipo_acao": "/api/ProcessoTipoAcao/Select2/{s}",
    "categoria_tipo_acao": "/api/ProcessoTipoAcaoCategoria/Select2/{s}",
    "comarca": "/api/ProcessoComarca/Select2/{s}",
    "vara": "/api/ProcessoVara/Select2/{s}",
    "tribunal": "/api/ProcessoTribunal/Select2/{s}",
    "local_fisico": "/api/ProcessoLocalFisico/Select2/{s}",
    "unidade": "/api/Unidade/Select2/{s}",
    "etapa": "/api/ProcessoFaseProcessual/Select2/{s}",
    "colaborador": "/api/Pessoa/ColaboradorAdvogadoSelect2NotServeside/{s}",
}

app = FastAPI(title="Transpositor NEXTT")


# ---- celula do escritorio no servidor (T2, 2026-12-04) ---------------------------------------------------------------
# So com TRANSP_CELULA=1 (ver celula.py). Sem a variavel, nada disto e' registrado e a 8770 do escritorio fica igual.
@app.get("/api/saude")
def saude():
    return {"ok": True}


if celula.ATIVA:
    _REGISTRO_CELULA = config.DATA_DIR / "celula_registro.jsonl"

    @app.middleware("http")
    async def _porteiro_da_celula(request: Request, call_next):
        if request.url.path in celula.LIVRES:
            return await call_next(request)
        pessoa = celula.pessoa_dos_cabecalhos(request.headers)
        if pessoa is None:
            return JSONResponse({"detail": "entre pelo endereco do escritorio (login do hub)"}, status_code=401)
        ficha = celula.entrar(pessoa)
        try:
            resposta = await call_next(request)
        finally:
            celula.sair(ficha)
        if request.method != "GET":
            celula.registrar(_REGISTRO_CELULA, pessoa, request.method, request.url.path, resposta.status_code)
        return resposta

    @app.exception_handler(celula.SemPermissao)
    async def _sem_permissao(request: Request, exc: celula.SemPermissao):
        return JSONResponse({"detail": str(exc)}, status_code=403)

    @app.get("/api/celula/eu")
    def celula_eu():
        p = celula.pessoa_atual() or {}
        return {"celula": True, "login": p.get("login"), "perfil": p.get("perfil"), "grava": bool(p.get("grava"))}

FRONTEND = config.ROOT / "frontend" / "index.html"
SESS_DIR = config.DATA_DIR / "sessions"
SESS_DIR.mkdir(parents=True, exist_ok=True)
VOCAB = Vocabulario()            # destino NATIVO (config.DESTINO): mapa curado + atalhos
_VOCABS: dict = {}               # outros destinos: so a decisao humana de cada um


def _vocab(destino: str | None = None) -> Vocabulario:
    """O vocabulario do destino da sessao. Nunca misture: o mapa do rrodrigues em outro
    destino traduziria para termos que ele nao tem."""
    if config.destino_nativo(destino):
        return VOCAB
    v = _VOCABS.get(destino)
    if v is None:
        v = _VOCABS[destino] = Vocabulario(destino=destino)
    return v


def _ambiente_regras(destino: str | None) -> str | None:
    """Valida o destino pedido numa rota de regras. None = o nativo."""
    if config.destino_nativo(destino):
        return None
    if destino not in config.TENANTS:
        raise HTTPException(400, f"ambiente '{destino}' nao existe")
    return destino
_LOCK = threading.Lock()  # serializa o read-modify-write de sessao (uvicorn 1 worker)


# ---- persistencia de sessao (JSON em disco) ------------------------------
def _sess_path(sid: str) -> Path:
    return SESS_DIR / f"{sid}.json"


def _load(sid: str) -> dict:
    p = _sess_path(sid)
    if not p.exists():
        raise HTTPException(404, f"sessao {sid} nao encontrada")
    # sessao gravada por versao antiga: os lotes por posicao viram marca na linha antes de qualquer uso
    return lotes.migrar(json.loads(p.read_text(encoding="utf-8")))


def _save(sid: str, data: dict) -> None:
    # escrita atomica: tmp + replace (crash no meio nao corrompe a sessao)
    p = _sess_path(sid)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def _pid(proc_id: str) -> int:
    if not str(proc_id).isdigit():
        raise HTTPException(400, "proc_id deve ser numerico")
    return int(proc_id)


def _checar_destino(destino: str | None = None, escrita: bool = True) -> str:
    """Garante que o destino existe, esta plugavel e - quando a operacao ESCREVE - foi LIBERADO.

    O destino e' da SESSAO (escolhido ao buscar), nao mais fixo em config.DESTINO. Qualquer
    ambiente plugavel pode ser escolhido como destino (para buscar, conferir na Previa e gerar a
    planilha basta LER). A trava de escrita ('aceita_destino', ligada de proposito em
    Configuracoes) so e' exigida onde algo e' gravado ou enviado: validar (envia a planilha ao
    destino como anexo), importar e os lotes. `escrita=False` = so leitura. Devolve a chave."""
    destino = destino or config.DESTINO
    if destino not in config.TENANTS:
        raise HTTPException(400, f"destino '{destino}' nao existe")
    ok, msg = config.tenant_ok(destino)
    if not ok:
        raise HTTPException(400, f"destino '{destino}' nao plugavel: {msg}")
    if escrita and not config.aceita_destino(destino):
        raise HTTPException(400, f"ambiente '{destino}' nao esta liberado para receber import - "
                                 f"bloqueio de escrita. Libere em Configuracoes (Pode ser destino do import).")
    return destino


def _destino_da_sessao(data: dict) -> str:
    """Sessao antiga (sem o campo) foi minerada para o destino de sempre."""
    return data.get("destino") or config.DESTINO


def _validacao_passou(tipo: str, resultado: dict) -> bool:
    """A validacao do NEXTT aprovou o lote? (gate antes do commit em producao)."""
    if tipo in ("clientes", "partes_adversas"):  # ambos validam pelo schema de cliente
        if "registrosComErro" in resultado:
            # formato atual do NEXTT v2 (igual ao de processos). O antigo (podeProcessar) nao vem mais:
            # exigi-lo reprovava cliente SEM erro nenhum (medido 2026-11-12, apresentacao).
            return (resultado.get("registrosComErro") or 0) == 0 and not resultado.get("erros")
        return bool(resultado.get("podeProcessar")) and not resultado.get("temErros")
    return (resultado.get("registrosComErro") or 0) == 0 and not resultado.get("erros")


# ---- import em LOTES (o destino estoura o Cloudflare com o acervo inteiro) ----
def _rows_do_tipo(data: dict, tipo: str) -> list:
    return {"processos": data.get("processos", []),
            "clientes": data.get("clientes", []),
            "partes_adversas": data.get("partes_adversas", [])}.get(tipo, [])


def _gerar_xlsx_lote(tipo: str, rows: list, nome: str):
    """Gera o xlsx de UM lote. clientes/partes usam o template de clientes. (O Id do processo
    sai vazio na planilha: ver xlsx_io.gerar_processos_xlsx.)"""
    rows = [dict(r) for r in rows]
    if tipo == "processos":
        return xlsx_io.gerar_processos_xlsx(rows, nome)
    return xlsx_io.gerar_clientes_xlsx(rows, nome)


def _erros_de(tipo: str, res: dict):
    """Numero de erros + detalhe, conforme o schema (cliente vs processo)."""
    if tipo in ("clientes", "partes_adversas") and "registrosComErro" not in res:
        det = res.get("detalhesErros") or []
        return (res.get("erros") if isinstance(res.get("erros"), int) else len(det)), det
    return (res.get("registrosComErro") or 0), (res.get("erros") or [])


# ---- dedup de partes adversas contra o destino -------------------------------
def _norm_doc(s) -> str:
    d = re.sub(r"\D", "", str(s or ""))
    return d if len(d) >= 11 else ""   # CPF(11)/CNPJ(14); ignora lixo curto


def _norm_nome(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def _indice_pessoas(dest, id_tipo_pessoa: int):
    """Indice {doc: row} + {nome_norm: row} das pessoas de um tipo no DESTINO."""
    idx_doc, idx_nome, n = {}, {}, 0
    # paginas de 2000: com as de 200 a varredura do rrodrigues (11 mil pessoas) levava 102 s e o
    # Cloudflare da celula corta a resposta em 100 s. Medido em 15/12/2026: 44 s, os mesmos ids.
    for row in dest.iter_pessoas(id_tipo_pessoa, page=2000):
        n += 1
        d = _norm_doc(row.get("documento") or row.get("cpf") or row.get("cnpj"))
        nm = _norm_nome(row.get("razaoSocial"))
        if d:
            idx_doc.setdefault(d, row)
        if nm:
            idx_nome.setdefault(nm, row)
    return idx_doc, idx_nome, n


# quais tipos a dedup atende: qual idTipoPessoa no destino, quais colunas dos processos
# canonizar, e qual lista da sessao marcar (import separado).
_DEDUP_ALVOS = {
    "clientes": {"id_tipo": 1, "cols": ("Cliente_01", "Cliente_02"),
                 "lista": "clientes", "label": "clientes"},
    "partes_adversas": {"id_tipo": 2, "cols": ("Parte_Adversa_01", "Parte_Adversa_02"),
                        "lista": "partes_adversas", "label": "partes adversas"},
}


def _dedup_um(data: dict, idx_doc: dict, idx_nome: dict, n_dest: int, cfg: dict) -> dict:
    """Para UM alvo (clientes|partes): canoniza os nomes nos processos p/ o texto EXATO
    do destino (linka no import) e marca '_ja_existe' na lista. Match: doc, senao nome."""
    def achar(nome, doc=""):
        d = _norm_doc(doc)
        if d and d in idx_doc:
            return idx_doc[d], "documento"
        nm = _norm_nome(nome)
        if nm and nm in idx_nome:
            return idx_nome[nm], "nome"
        return None, None

    matches, novas, n_canon = {}, {}, 0
    for r in data.get("processos", []):
        for col in cfg["cols"]:
            nome = (r.get(col) or "").strip()
            if not nome:
                continue
            m, por = achar(nome)
            if m:
                destino_nome = m.get("razaoSocial") or nome
                if destino_nome != nome:
                    r[col] = destino_nome
                    n_canon += 1
                matches[_norm_nome(nome)] = {"origem": nome, "destino": destino_nome,
                                             "destino_id": m.get("id"), "por": por}
            else:
                novas[_norm_nome(nome)] = nome
    n_tag = 0
    por_doc: dict = {}
    for r in data.get(cfg["lista"], []):
        nome_l = r.get("nome_completo_razao_social") or ""
        m, por = achar(nome_l, r.get("cpf_cnpj") or "")
        if m:
            r["_ja_existe"] = True
            r["_destino_id"] = m.get("id")
            r["_match_por"] = por
            r["_destino_nome"] = m.get("razaoSocial") or nome_l     # como o processo vai citar esta pessoa
            n_tag += 1
            matches.setdefault(_norm_nome(nome_l), {"origem": nome_l, "destino": m.get("razaoSocial") or nome_l,
                                                    "destino_id": m.get("id"), "por": por})
            # achou pelo DOCUMENTO mas o destino guarda outra grafia: o processo precisa citar a grafia do
            # destino, senao o import nao acha a pessoa e recusa o lote inteiro ("Ocorreu um erro").
            dn = m.get("razaoSocial") or ""
            if dn and dn != nome_l.strip():
                por_doc[_norm_nome(nome_l)] = dn
        else:
            r.pop("_ja_existe", None)
            r.pop("_destino_id", None)
            r.pop("_destino_nome", None)
            if nome_l.strip() and _norm_nome(nome_l) not in matches:
                novas.setdefault(_norm_nome(nome_l), nome_l)       # sessao so de clientes: conta a propria lista
    if por_doc:
        for r in data.get("processos", []):
            for col in cfg["cols"]:
                nome = (r.get(col) or "").strip()
                novo = por_doc.get(_norm_nome(nome)) if nome else None
                if novo:
                    r[col] = novo
                    n_canon += 1
                    novas.pop(_norm_nome(nome), None)
    return {"destino_total": n_dest, "ja_existem": len(matches), "novas": len(novas),
            "canonizadas_nos_processos": n_canon, "lista_marcadas": n_tag,
            "matches": sorted(matches.values(), key=lambda x: x["origem"]),
            "novas_lista": sorted(novas.values())}


# ---- modelos de request --------------------------------------------------
class MinerarReq(BaseModel):
    origem: str                       # chave do tenant (ex.: 'sintracondce')
    destino: str | None = None        # chave do tenant que vai RECEBER (None = config.DESTINO)
    tipo: str = "processos"           # processos | clientes | partes_adversas
    ids: str | None = None            # "56, 55, 54" (ignorado se tudo=True)
    tudo: bool = False                # trazer TODO o acervo do tipo
    com_anexos: bool = True
    incluir_finalizados: bool = True  # so p/ processos: inclui finalizados (2 passadas)


class EditarReq(BaseModel):
    processos: list[dict] | None = None
    clientes: list[dict] | None = None
    partes_adversas: list[dict] | None = None


class EditarConsReq(BaseModel):
    """Edicao a partir do cartao consolidado: propaga p/ o(s) array(s) planos
    que alimentam o xlsx de import (processos por 'Id'; clientes por cpf_cnpj)."""
    proc_id: int | str
    processo: dict | None = None
    clientes: list[dict] | None = None


class ValidarReq(BaseModel):
    tipo: str                   # 'clientes' | 'partes_adversas' | 'processos'


class ImportarReq(BaseModel):
    tipo: str                   # 'clientes' | 'partes_adversas' | 'processos'
    confirmar: bool = False     # GATE: precisa ser True para commitar


class DecisaoReq(BaseModel):
    ambiente: str | None = None  # a QUAL destino a regra pertence (None = config.DESTINO)
    dimensao: str               # ex.: 'tipo_acao', 'comarca', 'qualificacao'
    termo: str                  # termo da ORIGEM que cairia como novo
    acao: str = "mapear"        # 'mapear' | 'criar_novo' | 'ignorar'
    destino: str | None = None  # alvo no destino (obrigatorio se acao='mapear')
    nota: str | None = None


class ResolverLoteReq(BaseModel):
    tipo: str                   # 'clientes' | 'partes_adversas' | 'processos'
    lote: int
    envio: str = ""             # id do envio que a pessoa estava vendo: numero de lote se repete, o id nao
    entrou: bool                # o que a pessoa viu no NEXTT
    confirmar: bool = False


class LotesReq(BaseModel):
    tipo: str                   # 'clientes' | 'partes_adversas' | 'processos'
    confirmar: bool = False     # GATE (so p/ importar-lotes): precisa True p/ commitar
    tamanho_lote: int = 100     # o destino estoura o Cloudflare acima de ~150
    max_lotes: int | None = None  # commitar so os N primeiros lotes pendentes (None = todos)


class DedupReq(BaseModel):
    tipos: list[str] | None = None  # subset de ['clientes','partes_adversas'] (None = ambos)


MAX_IDS_POR_PEDIDO = 500   # trava contra o erro de digitar '1-99999': cada ID e' uma leitura no NEXTT


def _parse_ids(s: str | None) -> list[int]:
    """Lista e FAIXAS de IDs: '56, 55; 54  53' -> [56,55,54,53]; '710-715' ou '710 - 715' ->
    710..715; '710-715, 720' -> 710..715 e 720. Sem repetidos, na ordem em que aparecem.

    Antes, '710 - 715' virava SO os dois ids (710 e 715), '710-715' era ignorado sem aviso e um
    ID repetido era lido duas vezes. Passa de MAX_IDS_POR_PEDIDO: recusa (400), nao corta.
    """
    if not s:
        return []
    txt = re.sub(r"\s*[-\u2013\u2014]\s*", "-", str(s).strip())     # hifen, meia-risca e travessao
    out, vistos = [], set()
    for tok in re.split(r"[\s,;]+", txt):
        m = re.fullmatch(r"(\d+)-(\d+)", tok)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a:
                a, b = b, a                                   # '715-710' tambem vale
            if b - a + 1 > MAX_IDS_POR_PEDIDO:
                raise HTTPException(400, f"a faixa {a}-{b} tem {b - a + 1} IDs (maximo {MAX_IDS_POR_PEDIDO} "
                                         f"por pedido): divida em partes menores")
            nums = range(a, b + 1)
        elif tok.isdigit():
            nums = (int(tok),)
        else:
            continue                                          # lixo solto ('-' sozinho, letras)
        for n in nums:
            if n not in vistos:
                vistos.add(n)
                out.append(n)
    if len(out) > MAX_IDS_POR_PEDIDO:
        raise HTTPException(400, f"{len(out)} IDs pedidos (maximo {MAX_IDS_POR_PEDIDO} por pedido): "
                                 f"divida em partes menores")
    return out


# ---- rotas ---------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def index():
    if FRONTEND.exists():
        return FRONTEND.read_text(encoding="utf-8")
    return "<h1>Transpositor NEXTT</h1><p>frontend/index.html ausente.</p>"


@app.get("/api/status")
def status():
    tenants = {}
    for k, t in config.TENANTS.items():
        ok, msg = config.tenant_ok(k)
        tenants[k] = {"papel": t["papel"], "descricao": t["descricao"], "plugavel": ok,
                      "motivo": msg, "api_base": config.api_base(k),
                      "aceita_destino": config.aceita_destino(k)}
    return {
        "api_base": config.API_BASE,
        "destino": config.DESTINO,
        "tenants": tenants,
        "capas_pdf_ok": CAPAS_OK,
        "fichas_habilitado": fichas.habilitado(),
        "criacao_pasta": {
            "disponivel": criacao_pasta.INTEGRACAO_OK,
            "raiz": criacao_pasta.raiz_av(),
            "contas": criacao_pasta.contas_disponiveis(),
        },
        "autuacao": autuacao.capacidades(),
        "whatsapp": canal_mensageria.status(),
    }


# ---- configuracao dos ambientes (tela Configuracoes) ----------------------
# Estes endpoints gravam SENHA. Hoje o servidor so escuta em 127.0.0.1 e o tunel esta
# desligado, mas isso e' uma configuracao, nao uma garantia: se alguem religar o tunel
# (tunel_automatico) a tela inteira vira publica. O tunel chega aqui vindo de 127.0.0.1
# COM cabecalhos de encaminhamento - por isso so o endereco do cliente nao basta.
_CABECALHOS_DE_TUNEL = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip")


def _so_local(request: Request) -> None:
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost") or \
            any(h in request.headers for h in _CABECALHOS_DE_TUNEL):
        raise HTTPException(403, "a configuracao de ambientes so abre direto neste computador "
                                 "(nao pelo tunel/link publico)")


class AmbienteReq(BaseModel):
    chave: str | None = None          # so na criacao
    slug: str | None = None
    papel: str | None = None
    descricao: str | None = None
    api_base: str | None = None
    spa_origin: str | None = None
    usuario: str | None = None
    senha: str | None = None          # None/'' = manter a atual
    token: str | None = None
    limpar_token: bool = False
    aceita_destino: bool | None = None  # liberar o ambiente para RECEBER import


def _dados_ambiente(req: AmbienteReq) -> dict:
    return {k: v for k, v in req.model_dump().items() if v is not None}


@app.get("/api/config/ambientes")
def config_listar(request: Request):
    _so_local(request)
    return {"destino": config.DESTINO, "ambientes": ambientes.listar()}


@app.put("/api/config/ambientes/{chave}")
def config_salvar(chave: str, req: AmbienteReq, request: Request):
    _so_local(request)
    try:
        return ambientes.salvar(chave, _dados_ambiente(req))
    except ambientes.ErroConfig as e:
        raise HTTPException(400, str(e))


@app.post("/api/config/ambientes")
def config_criar(req: AmbienteReq, request: Request):
    _so_local(request)
    try:
        return ambientes.criar(req.chave or "", _dados_ambiente(req))
    except ambientes.ErroConfig as e:
        raise HTTPException(400, str(e))


@app.post("/api/config/ambientes/{chave}/testar")
def config_testar(chave: str, req: AmbienteReq, request: Request):
    """Testa o formulario como esta (gravado ou nao). Nao grava nada."""
    _so_local(request)
    if chave != "_novo" and chave not in config.TENANTS:
        raise HTTPException(404, f"ambiente '{chave}' nao existe")
    return ambientes.testar(chave if chave != "_novo" else "_teste", _dados_ambiente(req))


@app.post("/api/minerar")
def minerar(req: MinerarReq):
    """Minera da origem por TIPO (processos|clientes|partes_adversas), por ID(s) ou tudo."""
    ok, msg = config.tenant_ok(req.origem)
    if not ok:
        raise HTTPException(400, f"origem nao plugavel: {msg}")
    dest_key = req.destino or config.DESTINO
    if dest_key == req.origem:
        raise HTTPException(400, "origem e destino sao o mesmo ambiente")
    _checar_destino(dest_key, escrita=False)   # buscar so LE: a liberacao para gravar vale na hora de validar/importar
    vocab = _vocab(dest_key)
    if req.tipo not in ("processos", "clientes", "partes_adversas"):
        raise HTTPException(400, "tipo deve ser processos | clientes | partes_adversas")
    ids = _parse_ids(req.ids)
    if not req.tudo and not ids:
        raise HTTPException(400, "informe um ou mais IDs, ou marque 'trazer tudo'")
    cli = NexttClient(req.origem)
    if not cli.valida_login():
        if cli.motivo_login:  # o servidor recusou o login e disse por que
            raise HTTPException(401, f"login no ambiente '{req.origem}' recusado pelo servidor "
                                     f"({cli.motivo_login})")
        raise HTTPException(401, f"credencial do ambiente '{req.origem}' invalida/expirada")

    processos_rows, clientes_rows, partes_rows = [], [], []
    anexos_idx, fichas_idx = {}, {}
    consolidado = []  # 1 entrada por processo: processo + clientes + anexos + fichas juntos
    retratos = {}     # proc_id -> o processo como esta na origem (so os campos da aba "Tela a tela")
    erros, pessoas_sem_detalhe = [], 0

    try:
        if req.tipo == "processos":
            pessoas_map: dict = {}  # idPessoa -> linha de cliente mapeada (dedup global)
            partes_map: dict = {}   # idPessoa -> linha de parte adversa mapeada
            ov_proc = config.overrides_para(req.origem, dest_key)  # valores fixos DESTE destino
            if req.tudo:  # alvos = todo o acervo (2 passadas, dedup por id)
                vistos, alvos = set(), []
                for fin in ([False, True] if req.incluir_finalizados else [False]):
                    for row in cli.iter_processos(finalizados=fin):
                        pid = row.get("id")
                        if pid and pid not in vistos:
                            vistos.add(pid)
                            alvos.append(pid)
            else:
                alvos = ids
            for i, pid in enumerate(alvos, 1):
                try:
                    detalhe = cli.processo_item(pid)
                except NexttError as e:
                    erros.append({"proc": pid, "erro": str(e)})
                    continue
                if not detalhe or not detalhe.get("processo"):
                    # id que nao existe na origem: o NEXTT devolve item vazio. Antes caia no mapeador com um
                    # "'NoneType' object has no attribute 'get'" que nao diz nada ao usuario.
                    erros.append({"proc": pid, "erro": "processo não existe na origem (o NEXTT devolveu item vazio)"})
                    continue
                try:
                    prow = mapper.map_processo(detalhe, vocab, id_linha=i, overrides=ov_proc)
                except Exception as e:  # 1 processo malformado nao derruba o lote (P3)
                    erros.append({"proc": pid, "erro": f"map_processo: {e}"})
                    continue
                processos_rows.append(prow)
                try:
                    retratos[str(pid)] = tela_origem.entrada(detalhe, prow)
                except Exception as e:  # noqa: BLE001 - o retrato e' so para a tela: sem ele a mineracao segue (P3)
                    print(f"[tela] sem retrato do processo {pid}: {str(e)[:160]}", flush=True)
                p = detalhe.get("processo", {})
                # clientes DESTE processo (referenciando o mapa global p/ dedup)
                cli_deste = []
                for c in detalhe.get("clientes", []) or []:
                    idp = c.get("idPessoa") or c.get("id")
                    if not idp:
                        continue
                    if idp not in pessoas_map:
                        pe = cli.pessoa_item(idp)
                        if pe is None:
                            pessoas_sem_detalhe += 1
                            pe = {"tipoPessoa": "", "razaoSocial": c.get("descricaoPessoa", "")}
                        try:
                            pessoas_map[idp] = mapper.map_cliente(pe, vocab)
                            clientes_rows.append(pessoas_map[idp])
                        except Exception as e:
                            erros.append({"pessoa": idp, "erro": f"map_cliente: {e}"})
                            continue
                    cli_deste.append(pessoas_map[idp])
                # partes adversas DESTE processo: viram cadastro proprio, criado ANTES dos processos. Deixar o
                # import de processos criar a parte sozinho falhou no destino ("Ocorreu um erro") sempre que a
                # parte era nova (2026-11-16, apresentacao): o lote inteiro era recusado.
                for c in detalhe.get("partesContrarias", []) or []:
                    idp = c.get("idPessoa") or c.get("id")
                    if not idp or idp in partes_map:
                        continue
                    try:
                        pe = cli.pessoa_item(idp)
                        if pe is None:
                            pessoas_sem_detalhe += 1
                            continue
                        partes_map[idp] = mapper.map_cliente(pe, vocab)
                        partes_rows.append(partes_map[idp])
                    except Exception as e:
                        erros.append({"pessoa": idp, "erro": f"map_parte: {e}"})
                ax = []
                if req.com_anexos:
                    try:
                        ax = cli.processo_anexos(pid)
                        if ax:
                            anexos_idx[str(pid)] = ax
                    except NexttError:
                        ax = []
                fp = []
                if fichas.habilitado():
                    try:
                        fp = cli.fichas_personalizadas(pid)
                        if fp:
                            fichas_idx[str(pid)] = fp
                    except NexttError:
                        fp = []
                consolidado.append({
                    "proc_id": pid,
                    "resumo": {
                        "numero": p.get("numero") or "",
                        "cliente": (detalhe.get("clientes") or [{}])[0].get("descricaoPessoa", ""),
                        "parte_adversa": (detalhe.get("partesContrarias") or [{}])[0].get("descricaoPessoa", ""),
                        "situacao": p.get("descricaoSituacao"),
                        "tipo_acao": p.get("descricaoTipoAcao"),
                        "unidade": p.get("descricaoUnidade"),
                    },
                    "processo": prow, "clientes": cli_deste, "anexos": ax, "fichas": fp,
                })
        else:  # clientes | partes_adversas -> Pessoa/Datatable + Pessoa/Item
            id_tp = NexttClient.TIPO_PESSOA[req.tipo]
            alvos = [r.get("id") for r in cli.iter_pessoas(id_tp)] if req.tudo else ids
            destino = clientes_rows if req.tipo == "clientes" else partes_rows
            for pid in alvos:
                if not pid:
                    continue
                pe = cli.pessoa_item(pid)
                if pe is None:
                    pessoas_sem_detalhe += 1
                    erros.append({"pessoa": pid, "erro": "Pessoa/Item retornou vazio"})
                    continue
                try:
                    destino.append(mapper.map_cliente(pe, vocab))
                except Exception as e:
                    erros.append({"pessoa": pid, "erro": f"map_cliente: {e}"})
    except NexttError as e:
        raise HTTPException(502, f"falha lendo origem: {e}")

    sid = uuid.uuid4().hex[:12]
    data = {
        "sid": sid, "origem": req.origem, "destino": dest_key, "tipo": req.tipo,
        "processos": processos_rows, "clientes": clientes_rows,
        "partes_adversas": partes_rows, "anexos": anexos_idx, "fichas": fichas_idx,
        "consolidado": consolidado,
        "erros": erros, "xlsx": {}, "validacao": {}, "import": {},
    }
    _save(sid, data)
    try:
        tela_origem.guardar(SESS_DIR, sid, retratos)
    except Exception as e:  # noqa: BLE001
        print(f"[tela] nao guardei o retrato da origem: {str(e)[:160]}", flush=True)
    return {"session_id": sid, "tipo": req.tipo, "origem": req.origem, "destino": dest_key,
            "n_ids_pedidos": 0 if req.tudo else len(ids),
            "n_processos": len(processos_rows), "n_clientes": len(clientes_rows),
            "n_partes_adversas": len(partes_rows), "n_consolidado": len(consolidado),
            "n_anexos": sum(len(v) for v in anexos_idx.values()),
            "n_fichas": sum(len(v) for v in fichas_idx.values()),
            "pessoas_sem_detalhe": pessoas_sem_detalhe, "erros": erros}


@app.get("/api/sessao/{sid}")
def get_sessao(sid: str):
    return _load(sid)


# ---- marcas da conferencia nas linhas ("_ja_existe" e afins) -------------------
# As chaves '_*' de uma linha sao do SERVIDOR (dedup, conferencia de CNJ, lote HTE): a tela edita colunas e nao as
# devolve. Salvar nao pode apaga-las - linha que perde o _ja_existe volta para a fila de criacao no destino.
_MARCAS_DESTINO = ("_ja_existe", "_destino_id", "_match_por", "_destino_nome")


def _marca_ainda_vale(campo: str, antiga: dict, nova: dict) -> bool:
    """A marca foi posta achando a linha por CNJ, documento ou nome. Se a edicao mudou isso, ela nao vale mais."""
    if campo == "processos":
        if antiga.get("_match_por") == "registro":      # achado pelo id na origem: preencher o CNJ nao muda quem ele e'
            return True
        cnj = lambda r: re.sub(r"\D", "", str(r.get("Numero_Processo_CNJ") or ""))
        return cnj(antiga) == cnj(nova)
    doc_antes, doc_agora = _norm_doc(antiga.get("cpf_cnpj")), _norm_doc(nova.get("cpf_cnpj"))
    nome_igual = _norm_nome(antiga.get("nome_completo_razao_social")) == _norm_nome(nova.get("nome_completo_razao_social"))
    por = antiga.get("_match_por")
    if por == "documento":
        return doc_antes == doc_agora
    if por:
        return nome_igual
    if doc_antes and doc_agora:                         # marca antiga, sem o "como achou" (lote HTE): o documento manda
        return doc_antes == doc_agora
    return nome_igual


def _manter_marcas(campo: str, antiga: dict | None, nova: dict) -> dict:
    out = {k: v for k, v in nova.items() if not str(k).startswith("_")}
    if antiga:
        marcas = {k: v for k, v in antiga.items() if str(k).startswith("_")}
        if not _marca_ainda_vale(campo, antiga, nova):
            for k in _MARCAS_DESTINO:
                marcas.pop(k, None)
        out.update(marcas)
    return out


def _so_o_que_mudou(antes: dict | None, depois: dict) -> dict:
    """Os campos que a pessoa de fato editou no cartao. O cartao guarda uma copia que pode estar velha (a grade e a
    conferencia mudam a linha plana, nao ele): devolver a copia inteira desfaria o que veio depois."""
    if antes is None:
        return dict(depois)
    txt = lambda v: "" if v is None else str(v)
    return {k: v for k, v in depois.items() if not str(k).startswith("_") and txt(v) != txt(antes.get(k))}


def _com_marcas(campo: str, antigas: list, novas: list) -> list:
    """As linhas vindas da tela, cada uma com as marcas da linha correspondente que esta no servidor."""
    if len(antigas) == len(novas):          # o caso normal: a grade nao cria nem remove linha
        return [_manter_marcas(campo, a, n) for a, n in zip(antigas, novas)]
    chave = (lambda r: str(r.get("Id"))) if campo == "processos" else _chave_cliente
    livres: dict = {}
    for a in antigas:
        livres.setdefault(chave(a), []).append(a)
    return [_manter_marcas(campo, (livres.get(chave(n)) or [None]).pop(0), n) for n in novas]


@app.post("/api/sessao/{sid}/editar")
def editar(sid: str, req: EditarReq):
    with _LOCK:
        data = _load(sid)
        for campo, novo in (("processos", req.processos), ("clientes", req.clientes),
                            ("partes_adversas", req.partes_adversas)):
            if novo is not None:
                data[campo] = _com_marcas(campo, data.get(campo) or [], novo)
                data.get("validacao", {}).pop(campo, None)  # dados mudaram -> revalidar
                data.get("xlsx", {}).pop(campo, None)
        _save(sid, data)
    return {"ok": True, "n_processos": len(data.get("processos", [])),
            "n_clientes": len(data.get("clientes", [])),
            "n_partes_adversas": len(data.get("partes_adversas", []))}


@app.get("/api/sessao/{sid}/tela")
def sessao_tela(sid: str, i: int = 0):
    """Aba "Tela a tela": o processo i da sessao como vai ficar no destino. So le a sessao local (ver tela.py)."""
    return tela.montar(_load(sid), i)


class TelaEditarReq(BaseModel):
    i: int
    id_linha: str
    campos: dict[str, dict] = {}
    fichas: list[dict] = []
    confirmado: bool = False          # a pessoa ja viu o que a edicao muda em campos que ela nao editou


@app.post("/api/sessao/{sid}/tela/editar")
def sessao_tela_editar(sid: str, req: TelaEditarReq):
    """Salva na sessao o que foi editado na "Tela a tela" (so os campos mudados). Nao fala com o NEXTT."""
    with _LOCK:
        data = _load(sid)
        try:
            r = tela_editar.aplicar(data, req.i, req.id_linha, req.campos, req.fichas, req.confirmado)
        except tela_editar.Conflito as ex:
            raise HTTPException(409, str(ex))
        except tela_editar.Recusa as ex:
            raise HTTPException(400, str(ex))
        if r["mudou"]:
            _save(sid, data)
    return {"ok": True, **r}


def _nextt_para_leitura(ambiente: str) -> NexttClient:
    """Cliente logado, para as leituras da "Tela a tela"."""
    ok, msg = config.tenant_ok(ambiente)
    if not ok:
        raise NexttError(msg)
    cli = NexttClient(ambiente, timeout=30)
    if not cli.valida_login():
        cli.login(force=True)                 # o token guardado pode ter vencido
        if not cli.valida_login():
            raise NexttError(f"o login em '{ambiente}' foi recusado" + (f" ({cli.motivo_login})" if cli.motivo_login else ""))
    return cli


def _ler_processo_na_origem(origem: str, proc_id: str) -> dict:
    """GET do Processo/Item na origem, para o lado Origem da "Tela a tela". So leitura."""
    return _nextt_para_leitura(origem).processo_item(_pid(proc_id))


@app.get("/api/sessao/{sid}/tela/listagens")
def sessao_tela_listagens(sid: str):
    """O menu de Configuracoes da "Tela a tela"."""
    _load(sid)
    return {"menu": listagens.menu()}


@app.get("/api/sessao/{sid}/tela/listagem")
def sessao_tela_listagem(sid: str, lado: str, chave: str, q: str = "", inicio: int = 0):
    """Uma pagina de uma listagem do NEXTT (etiquetas, tipos de acao...), da origem ou do destino desta sessao. So leitura."""
    data = _load(sid)
    try:
        return listagens.ler(data, lado, chave, q, inicio, _nextt_para_leitura)
    except ValueError as ex:
        raise HTTPException(400, str(ex))


@app.get("/api/sessao/{sid}/tela/origem")
def sessao_tela_origem(sid: str, i: int = 0):
    """O processo i como esta na origem e o que muda ate o destino. So le o que ja esta guardado aqui."""
    data = _load(sid)
    return tela_origem.abrir_tela(data, i, SESS_DIR, sid, _vocab(data.get("destino")))


@app.post("/api/sessao/{sid}/tela/origem")
def sessao_tela_origem_ler(sid: str, i: int = 0, de_novo: bool = False):
    """O mesmo, lendo o processo no NEXTT de origem se ainda nao ha retrato dele (sessoes trazidas antes desta aba)."""
    data = _load(sid)
    return tela_origem.ler(data, i, SESS_DIR, sid, _ler_processo_na_origem, _vocab(data.get("destino")), de_novo)


def _pode_ser_a_mesma_pessoa(linha: dict, *clientes: dict) -> bool:
    """A linha pode ser uma destas pessoas? Mesmo CPF/CNPJ, ou um nome contido no outro ("MARIA SILVA" e "MARIA DA SILVA")."""
    def palavras(c):
        s = unicodedata.normalize("NFKD", str(c.get("nome_completo_razao_social") or "")).encode("ascii", "ignore").decode()
        return set(re.findall(r"\w+", s.upper())) - {"DA", "DE", "DO", "DAS", "DOS", "E"}
    doc, nome = re.sub(r"\D", "", str(linha.get("cpf_cnpj") or "")), palavras(linha)
    for c in clientes:
        outro = re.sub(r"\D", "", str(c.get("cpf_cnpj") or ""))
        if doc and outro == doc:
            return True
        p = palavras(c)
        if nome and p and (nome <= p or p <= nome):
            return True
    return False


def _chave_cliente(c: dict) -> str:
    """Chave de casamento p/ dedup do array plano de clientes: cpf_cnpj (so digitos)
    se houver; senao o nome/razao normalizado."""
    doc = re.sub(r"\D", "", str(c.get("cpf_cnpj") or ""))
    if doc:
        return "doc:" + doc
    nome = str(c.get("nome_completo_razao_social") or "").strip().upper()
    return "nome:" + nome


@app.post("/api/sessao/{sid}/editar-consolidado")
def editar_consolidado(sid: str, req: EditarConsReq):
    """Salva a edicao feita no cartao consolidado e ESPELHA nos arrays planos
    (a fonte do xlsx de import): processo por 'Id', clientes por cpf_cnpj/nome.
    Invalida validacao+xlsx dos tipos tocados (P2: idempotente)."""
    with _LOCK:
        data = _load(sid)
        cons = data.get("consolidado", []) or []
        alvo = next((c for c in cons if str(c.get("proc_id")) == str(req.proc_id)), None)
        if alvo is None:
            raise HTTPException(404, f"proc_id {req.proc_id} nao esta no consolidado desta sessao")
        tocados = set()

        if req.processo is not None:
            mudou = _so_o_que_mudou(alvo.get("processo"), req.processo)
            pid_id = req.processo.get("Id")
            plano = data.setdefault("processos", [])
            for i, row in enumerate(plano):
                if str(row.get("Id")) == str(pid_id):
                    plano[i] = _manter_marcas("processos", row, {**row, **mudou})
                    req.processo = dict(plano[i])
                    break
            else:
                plano.append(req.processo)
            alvo["processo"] = req.processo
            # espelha o resumo (cabecalho do cartao) a partir do processo editado
            resumo = alvo.setdefault("resumo", {})
            resumo["numero"] = req.processo.get("Numero_Processo_CNJ") or ""
            resumo["cliente"] = req.processo.get("Cliente_01") or resumo.get("cliente", "")
            resumo["parte_adversa"] = req.processo.get("Parte_Adversa_01") or resumo.get("parte_adversa", "")
            resumo["situacao"] = req.processo.get("Situacao") or ""
            resumo["tipo_acao"] = req.processo.get("Tipo_Acao") or ""
            resumo["unidade"] = req.processo.get("Unidade") or ""
            tocados.add("processos")

        if req.clientes is not None:
            antes = alvo.get("clientes") or []
            alvo["clientes"] = req.clientes
            plano = data.setdefault("clientes", [])
            idx = {_chave_cliente(c): i for i, c in enumerate(plano)}
            chaves_novas = {_chave_cliente(c) for c in req.clientes}
            for j, c in enumerate(req.clientes):
                k = _chave_cliente(c)
                era = antes[j] if j < len(antes) else None
                k_era = _chave_cliente(era) if era is not None else None
                if k not in idx and len(req.clientes) == len(antes) and k_era in idx and k_era not in chaves_novas:
                    velha = plano[idx[k_era]]
                    if velha.get("_gravado") or velha.get("_envio"):
                        # daqui nao da' para saber se e' o nome corrigido ou outra pessoa, e errar duplica ou some com alguem
                        raise HTTPException(409, "“%s” já foi enviado ao NEXTT por esta sessão, então o nome e o CPF/CNPJ dele não se "
                                                 "trocam aqui. Se é uma correção, faça na tela do NEXTT. Se é outra pessoa, adicione-a."
                                                 % (velha.get("nome_completo_razao_social") or ""))
                if k in idx:
                    atual = plano[idx[k]]
                    mudou = _so_o_que_mudou(era, c)
                    plano[idx[k]] = _manter_marcas("clientes", atual, {**atual, **mudou})
                elif k in {_chave_cliente(x) for x in antes}:
                    continue    # ja estava no cartao, sem mudanca: se a linha dele tem outro nome hoje (regra), nao recria
                else:
                    if era is not None and len(req.clientes) == len(antes) and k_era not in idx and k_era not in chaves_novas:
                        # o cartao ainda mostra o nome velho de alguem ja enviado e renomeado na lista: acrescentar recriaria a pessoa
                        nos_cartoes = chaves_novas | {_chave_cliente(x) for cc in cons if cc is not alvo for x in (cc.get("clientes") or [])}
                        solta = next((r for r in plano if (r.get("_gravado") or r.get("_envio")) and _chave_cliente(r) not in nos_cartoes
                                      and _pode_ser_a_mesma_pessoa(r, era, c)), None)
                        if solta is not None:
                            raise HTTPException(409, "“%s” já foi enviado ao NEXTT por esta sessão e não bate mais com o nome deste cartão. Para não cadastrar a mesma "
                                                     "pessoa duas vezes, faça a correção na tela do NEXTT. Se é outra pessoa, adicione-a."
                                                     % (solta.get("nome_completo_razao_social") or ""))
                    idx[k] = len(plano)
                    plano.append(c)
            tocados.add("clientes")

        for t in tocados:
            data.get("validacao", {}).pop(t, None)   # dados mudaram -> revalidar
            data.get("xlsx", {}).pop(t, None)         # xlsx stale -> regerar
        _save(sid, data)
    return {"ok": True, "tocados": sorted(tocados),
            "n_processos": len(data.get("processos", [])),
            "n_clientes": len(data.get("clientes", []))}


def _digital_pendentes(linhas: list) -> str:
    """Impressao das linhas que a planilha leva: muda se uma marca ou uma celula delas mudar."""
    vao = [{k: v for k, v in r.items() if not str(k).startswith("_")} for r in lotes.pendentes(linhas)]
    return hashlib.sha256(json.dumps(vao, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _planilha_vale(data: dict, tipo: str, digital: str | None) -> bool:
    """A planilha (ou o anexo validado) com esta impressao ainda e' o que falta gravar? Sem impressao = gerada pela
    versao antiga, que levava todas as linhas: so' vale se todas continuam pendentes."""
    linhas = _rows_do_tipo(data, tipo)
    if not lotes.pendentes(linhas):
        return False
    if digital is None:
        return all(lotes.pendente(r) for r in linhas)
    return digital == _digital_pendentes(linhas)


_PLANILHA_VELHA = ("os registros a gravar mudaram desde que esta planilha foi gerada (ja existe no destino, ja gravado ou "
                   "envio sem resposta): gere as planilhas de novo e valide antes de continuar")


@app.post("/api/sessao/{sid}/gerar-xlsx")
def gerar_xlsx(sid: str):
    """So' as linhas pendentes (lotes.pendentes): o /importar grava o anexo desta planilha inteiro."""
    with _LOCK:
        data = _load(sid)
        xlsx, avisos, digitais = {}, {}, {}
        # clientes e partes adversas sao pessoas -> ambos usam template_clientes
        for tipo, sufixo in (("clientes", "clientes"), ("partes_adversas", "partes"), ("processos", "processos")):
            linhas = _rows_do_tipo(data, tipo)
            vao = lotes.pendentes(linhas)
            if not vao:
                if linhas:
                    avisos[tipo] = [f"nenhuma planilha: os {len(linhas)} registro(s) ja existem no destino, ja foram "
                                    "gravados ou estao num envio sem resposta"]
                continue
            p, av = _gerar_xlsx_lote(tipo, vao, f"{sid}_{sufixo}.xlsx")
            xlsx[tipo] = str(p); avisos[tipo] = av
            digitais[tipo] = _digital_pendentes(linhas)
        data["xlsx"], data["xlsx_linhas"] = xlsx, digitais
        data["validacao"] = {}  # xlsx regenerado -> validacao anterior fica stale
        _save(sid, data)
    return {"ok": True, "xlsx": xlsx, "avisos_template": avisos}


@app.get("/api/download/{sid}/{tipo}")
def download(sid: str, tipo: str):
    data = _load(sid)
    path = data.get("xlsx", {}).get(tipo)
    if not path or not Path(path).exists():
        raise HTTPException(404, f"xlsx '{tipo}' nao gerado - chame /gerar-xlsx antes")
    if not _planilha_vale(data, tipo, (data.get("xlsx_linhas") or {}).get(tipo)):
        raise HTTPException(409, _PLANILHA_VELHA)
    return FileResponse(path, filename=f"import_{tipo}.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.post("/api/sessao/{sid}/validar")
def validar(sid: str, req: ValidarReq):
    """Sobe o xlsx no DESTINO e roda Validar*Excel. Nao commita."""
    data = _load(sid)
    path = data.get("xlsx", {}).get(req.tipo)
    if not path or not Path(path).exists():
        raise HTTPException(400, "gere o xlsx antes (/gerar-xlsx)")
    digital = (data.get("xlsx_linhas") or {}).get(req.tipo)
    if not _planilha_vale(data, req.tipo, digital):
        raise HTTPException(409, _PLANILHA_VELHA)
    dest_key = _checar_destino(_destino_da_sessao(data))
    dest = NexttClient(dest_key)
    if not dest.valida_login():
        raise HTTPException(401, f"login no destino '{dest_key}' recusado/expirado")
    try:
        id_anexo = dest.upload_anexo(path)
        if req.tipo in ("clientes", "partes_adversas"):  # ambos sao pessoas
            res = dest.validar_cliente_excel(id_anexo)
            novos = []  # schema cliente usa detalhesErros, nao avisos de vocabulario
        else:
            res = dest.validar_processo_excel(id_anexo)
            novos = avisos_para_novos_termos(res.get("avisos", []))
    except NexttError as e:
        raise HTTPException(502, f"validacao falhou: {e}")

    passou = _validacao_passou(req.tipo, res)
    with _LOCK:
        data = _load(sid)
        if (data.get("xlsx_linhas") or {}).get(req.tipo) != digital or not _planilha_vale(data, req.tipo, digital):
            raise HTTPException(409, _PLANILHA_VELHA)      # mudou enquanto a planilha subia
        data.setdefault("validacao", {})[req.tipo] = {
            "linhas": digital, "id_anexo": id_anexo, "resultado": res, "novos_termos": novos, "passou": passou}
        _save(sid, data)
    return {"ok": True, "tipo": req.tipo, "id_anexo": id_anexo,
            "resultado": res, "novos_termos": novos, "passou": passou}


@app.post("/api/sessao/{sid}/importar")
def importar(sid: str, req: ImportarReq):
    """COMMIT no destino (Dados*Excel). GATE: confirmar=true. ESCRITA EM PRODUCAO."""
    if not req.confirmar:
        raise HTTPException(400, "a gravação precisa de confirmação")
    dest_key = _checar_destino(_destino_da_sessao(_load(sid)))
    with _LOCK:
        data = _load(sid)
        if data.get("import", {}).get(req.tipo, {}).get("_committed"):
            raise HTTPException(409, f"'{req.tipo}' ja foi importado nesta sessao (idempotencia)")
        linhas = _rows_do_tipo(data, req.tipo)
        if any(r.get("_envio") for r in linhas):
            raise HTTPException(409, "ha um envio de " + req.tipo + " sem resposta do NEXTT: confira no destino e "
                                     "resolva antes de gravar de novo (Gravar em lotes mostra quais)")
        if any(r.get("_gravado") for r in linhas):
            raise HTTPException(409, "parte de " + req.tipo + " ja foi gravada nesta sessao: use Gravar em lotes, "
                                     "que leva so o que falta")
        val = data.get("validacao", {}).get(req.tipo)
        if not val:
            raise HTTPException(400, "valide antes de importar (/validar)")
        if not _validacao_passou(req.tipo, val.get("resultado", {})):
            raise HTTPException(400, "a validacao do NEXTT reprovou este lote - corrija e revalide antes de gravar")
        if not _planilha_vale(data, req.tipo, val.get("linhas")):
            raise HTTPException(409, _PLANILHA_VELHA)
        id_anexo = val["id_anexo"]
        dest = NexttClient(dest_key)
        alvo = lotes.pendentes(linhas)
        origem, pids = data.get("origem") or "", _origens_das_linhas(data, req.tipo, alvo)
        outra = _trava_de_outra(data, dest_key, pids, sid)
        if outra:
            raise HTTPException(409, outra)
        lotes.numerar(alvo)
        lotes.marcar_envio(linhas, [r["_lid"] for r in alvo], 0,
                           apos=pastas_sessao.maior_id(dest) if req.tipo == "processos" else None)
        _save(sid, data)                  # antes de enviar: se o servidor cair agora, o envio fica como incerto
        transpostos.abrir_envio(origem, dest_key, pids, sid)
        try:
            res = (dest.commit_cliente_excel(id_anexo, req.tipo) if req.tipo in ("clientes", "partes_adversas")
                   else dest.commit_processo_excel(id_anexo))
        except Exception as e:  # noqa: BLE001
            nao = lotes.certamente_nao_gravou(e)
            lotes.fechar_envio(linhas, 0, "nao_gravado" if nao else "incerto")
            _save(sid, data)
            if nao:
                transpostos.fechar_envio(origem, dest_key, pids, sid)
            if isinstance(e, celula.SemPermissao):
                raise
            if nao:
                raise HTTPException(502, f"gravacao falhou: {e}")
            raise HTTPException(502, "o NEXTT nao respondeu depois de receber o pedido: os registros podem ter sido "
                                     f"gravados. Confira no destino antes de tentar de novo. ({e})")
        ok = res.get("success") is True   # default conservador: ausencia != sucesso
        res["_committed"] = ok
        res["por_linha"] = True
        lotes.fechar_envio(linhas, 0, "gravado" if ok else "nao_gravado")
        data.setdefault("import", {})[req.tipo] = res
        _save(sid, data)
        if ok and pids:
            transpostos.registrar(origem, dest_key, pids, sid)
        transpostos.fechar_envio(origem, dest_key, pids, sid)
    return {"ok": ok, "tipo": req.tipo, "resultado": res}


@app.post("/api/sessao/{sid}/validar-lotes")
def validar_lotes(sid: str, req: LotesReq):
    """PREVIEW em lotes (sem commit): valida o tipo inteiro em fatias de tamanho_lote
    e agrega os novos termos + erros. Resolve o 504 do Cloudflare no acervo grande."""
    data = _load(sid)
    rows = lotes.pendentes(_rows_do_tipo(data, req.tipo))  # exclui dedup, o ja gravado e o envio sem resposta
    if not rows:
        presos = lotes.incertos(req.tipo, _rows_do_tipo(data, req.tipo))
        if presos:
            raise HTTPException(409, f"ha {sum(g['n'] for g in presos)} registro(s) de '{req.tipo}' num envio sem "
                                     "resposta do NEXTT: confira no destino e resolva antes de validar")
        raise HTTPException(400, f"sem linhas de '{req.tipo}' a gravar nesta sessao (gere o xlsx antes)")
    dest_key = _checar_destino(_destino_da_sessao(data))
    dest = NexttClient(dest_key, timeout=240)
    if not dest.valida_login():
        raise HTTPException(401, "token do destino invalido/expirado")
    n = max(10, min(req.tamanho_lote or 100, 200))
    feitas, porcol, total_erros = [], {}, 0
    for i in range(0, len(rows), n):
        lote = rows[i:i + n]
        path, _ = _gerar_xlsx_lote(req.tipo, lote, f"{sid}_vl_{req.tipo}_{i // n}.xlsx")
        rec = {"lote": i // n, "de": i, "ate": i + len(lote), "n": len(lote)}
        try:
            id_anexo = dest.upload_anexo(str(path))
            if req.tipo in ("clientes", "partes_adversas"):
                res = dest.validar_cliente_excel(id_anexo)
                novos = []
            else:
                res = dest.validar_processo_excel(id_anexo)
                novos = avisos_para_novos_termos(res.get("avisos", []))
        except NexttError as e:
            rec["erro_http"] = str(e)
            feitas.append(rec)
            continue
        nerr, det = _erros_de(req.tipo, res)
        total_erros += nerr if isinstance(nerr, int) else 0
        for a in novos:
            porcol.setdefault(a["coluna"], set()).update(a["termos"])
        rec.update({"passou": _validacao_passou(req.tipo, res), "erros": nerr,
                    "detalhesErros": (det or [])[:30]})
        feitas.append(rec)
    novos_por_coluna = {k: sorted(v) for k, v in porcol.items()}
    with _LOCK:
        data = _load(sid)
        data.setdefault("validacao_lotes", {})[req.tipo] = {
            "tamanho_lote": n, "lotes": feitas, "novos_por_coluna": novos_por_coluna,
            "total_erros": total_erros}
        _save(sid, data)
    return {"ok": True, "tipo": req.tipo, "n_lotes": len(feitas), "tamanho_lote": n,
            "total_registros": len(rows), "total_erros": total_erros,
            "novos_por_coluna": novos_por_coluna, "lotes": feitas}


def _origens_das_linhas(data: dict, tipo: str, linhas: list) -> list:
    """Os ids, na origem, dos processos destas linhas ([] para clientes e partes)."""
    if tipo != "processos":
        return []
    pl = transpostos.proc_origem_por_linha(data)
    return [pl[str(r.get("Id"))] for r in linhas if pl.get(str(r.get("Id"))) is not None]


def _trava_de_outra(data: dict, dest_key: str, pids: list, sid: str) -> str:
    """'' se estes processos da origem podem sair por esta sessao; senao, o motivo. Chamar com o _LOCK."""
    origem = data.get("origem") or ""
    e = transpostos.envio_de_outra(origem, dest_key, pids, sid)
    if e:
        return _msg_outra_sessao(e)
    e = transpostos.gravado_por_outra(origem, dest_key, pids, sid, data.get("conferido_cnj_em") or 0)
    if e:
        return ("um destes processos foi gravado neste destino por outra sessão (%s, em %s) depois da última conferência "
                "desta: refaça a conferência no Transpor para ele ser pulado" % (e.get("sid"), e.get("quando")))
    return ""


def _msg_outra_sessao(e: dict) -> str:
    return ("um destes processos foi enviado ao NEXTT por outra sessão (%s, em %s) e a resposta não chegou: "
            "confira lá e resolva o envio naquela sessão antes de gravar" % (e.get("sid"), e.get("quando")))


def _resumo_lotes(data: dict, tipo: str, novos_pendentes: int) -> dict:
    estado = (data.get("import_lotes", {}).get(tipo) or {})
    feitos = estado.get("committed", [])
    presos = lotes.incertos(tipo, _rows_do_tipo(data, tipo))
    return {"ok": True, "tipo": tipo, "total_lotes": len(feitos) + novos_pendentes + len(presos),
            "lotes_committados": len(feitos), "pendentes": novos_pendentes + len(presos),
            "resultados": estado.get("resultados", []), "incertos": presos}


@app.post("/api/sessao/{sid}/importar-lotes")
def importar_lotes(sid: str, req: LotesReq):
    """COMMIT em LOTES no destino (Dados*Excel). GATE: confirmar=true. ESCRITA EM PRODUCAO.

    Cada lote: valida -> marca as linhas como 'enviando' -> commita -> marca como gravadas. IDEMPOTENTE: linha
    gravada nao volta (a marca e' da linha, ver lotes.py) e, se a resposta se perde, o lote fica INCERTO e nada
    deste tipo e' enviado ate' a pessoa conferir no NEXTT e resolver (/importar-lotes/resolver). max_lotes limita
    quantos lotes enviar nesta chamada (ex.: 1 p/ testar antes de soltar o resto)."""
    if not req.confirmar:
        raise HTTPException(400, "a gravação em lotes precisa de confirmação")
    data = _load(sid)
    dest_key = _checar_destino(_destino_da_sessao(data))
    n = max(10, min(req.tamanho_lote or 100, 200))
    with _LOCK:
        data = _load(sid)
        todas = _rows_do_tipo(data, req.tipo)
        if not [r for r in todas if not r.get("_ja_existe")]:
            raise HTTPException(400, f"sem linhas de '{req.tipo}' nesta sessao")
        if lotes.em_andamento(todas):
            raise HTTPException(409, "ja ha uma gravacao de " + req.tipo + " em andamento nesta sessao: espere ela terminar")
        fila = lotes.pendentes(todas)
        if lotes.incertos(req.tipo, todas):
            return _resumo_lotes(data, req.tipo, (len(fila) + n - 1) // n)
        lotes.numerar(fila)
        fatias = [[dict(r) for r in fila[i:i + n]] for i in range(0, len(fila), n)]
        estado = data.setdefault("import_lotes", {}).setdefault(req.tipo, {})
        feitos = sorted(estado.get("committed", []))
        estado.update(tamanho_lote=n, por_linha=True, committed=feitos,
                      resultados=[r for r in estado.get("resultados", []) if r.get("lote") in feitos])
        _save(sid, data)
    if not fatias:
        return _resumo_lotes(data, req.tipo, 0)
    dest = NexttClient(dest_key, timeout=240)
    if not dest.valida_login():
        raise HTTPException(401, f"login no destino '{dest_key}' recusado/expirado")
    base = (max(feitos) + 1) if feitos else 0
    ja = sum(1 for r in todas if r.get("_gravado"))
    restam = len(fatias)
    for k, lote in enumerate(fatias):
        if req.max_lotes is not None and k >= req.max_lotes:
            break
        li = base + k
        path, _ = _gerar_xlsx_lote(req.tipo, lote, f"{sid}_il_{req.tipo}_{li}.xlsx")
        rec = {"lote": li, "de": ja + k * n, "ate": ja + k * n + len(lote), "n": len(lote)}
        desfecho, erro_de_permissao = "nao_gravado", None
        marcou, outra, pids = False, None, []
        try:
            id_anexo = dest.upload_anexo(str(path))
            val = (dest.validar_cliente_excel(id_anexo) if req.tipo in ("clientes", "partes_adversas")
                   else dest.validar_processo_excel(id_anexo))
            if not _validacao_passou(req.tipo, val):
                nerr, det = _erros_de(req.tipo, val)
                rec.update({"commitou": False, "motivo": "validacao reprovou (corrija e re-rode)",
                            "erros": nerr, "detalhesErros": (det or [])[:30]})
            else:
                apos = pastas_sessao.maior_id(dest) if req.tipo == "processos" else None
                with _LOCK:                       # antes de enviar: se o servidor cair agora, o lote fica incerto
                    d = _load(sid)
                    pids = _origens_das_linhas(d, req.tipo, lote)
                    outra = _trava_de_outra(d, dest_key, pids, sid)
                    marcou = not outra and lotes.marcar_envio(_rows_do_tipo(d, req.tipo), [r["_lid"] for r in lote], li, apos=apos)
                    if marcou:
                        _save(sid, d)
                        transpostos.abrir_envio(d.get("origem") or "", dest_key, pids, sid)
                if outra:
                    rec.update({"commitou": False, "motivo": outra})
                elif not marcou:
                    rec.update({"commitou": False, "motivo": "as linhas deste lote mudaram durante a gravacao (nada foi enviado): re-rode"})
                else:
                    try:
                        commit = (dest.commit_cliente_excel(id_anexo, req.tipo) if req.tipo in ("clientes", "partes_adversas")
                                  else dest.commit_processo_excel(id_anexo))
                    except Exception as e:  # noqa: BLE001 - qualquer saida daqui precisa de um desfecho gravado
                        desfecho = "nao_gravado" if lotes.certamente_nao_gravou(e) else "incerto"
                        if isinstance(e, celula.SemPermissao):
                            erro_de_permissao = e
                        rec.update({"commitou": False, "erro_http": str(e)})
                        if desfecho == "incerto":
                            rec.update({"incerto": True, "motivo": "o NEXTT recebeu o lote e nao respondeu: pode ter gravado. "
                                                                  "Confira no destino antes de continuar"})
                        else:
                            ex = exigencias.explicar(str(e))              # portugues claro + qual coluna
                            rec["explicacao"], rec["coluna"] = ex["explicacao"], ex["coluna"]
                            if req.tipo == "processos":
                                exigencias.aprender(str(e))               # exigencia nova entra no catalogo
                    else:
                        ok = commit.get("success") is True
                        desfecho = "gravado" if ok else "nao_gravado"
                        rec.update({"commitou": ok, "id_anexo": id_anexo, "resultado": commit})
        except (NexttError, requests.exceptions.RequestException) as e:   # upload ou validacao: nada foi enviado para gravar
            rec.update({"commitou": False, "erro_http": str(e)})
            ex = exigencias.explicar(str(e))
            rec["explicacao"], rec["coluna"] = ex["explicacao"], ex["coluna"]
            if req.tipo == "processos":
                exigencias.aprender(str(e))
        with _LOCK:  # salva incremental (resiliencia)
            d = _load(sid)
            if marcou:
                lotes.fechar_envio(_rows_do_tipo(d, req.tipo), li, desfecho)
            estado = d.setdefault("import_lotes", {}).setdefault(req.tipo, {})
            comm = set(estado.get("committed", []))
            if desfecho == "gravado":
                comm.add(li)
            estado.update(tamanho_lote=n, por_linha=True, committed=sorted(comm),
                          resultados=[r for r in estado.get("resultados", []) if r.get("lote") != li] + [rec])
            _save(sid, d)
            data = d
        if desfecho == "gravado":
            restam -= 1
            if req.tipo == "processos":
                pl = transpostos.proc_origem_por_linha(data)
                transpostos.registrar(data.get("origem") or "", dest_key,
                                      [pl.get(str(r.get("Id"))) for r in lote if pl.get(str(r.get("Id"))) is not None], sid)
        if marcou and desfecho != "incerto":
            with _LOCK:
                transpostos.fechar_envio(data.get("origem") or "", dest_key, pids, sid)
        if erro_de_permissao is not None:
            raise erro_de_permissao
        if desfecho == "incerto":
            restam -= 1                  # este lote conta em `incertos`, nao em pendentes novos
            break                        # nada mais sai enquanto nao se souber o que houve com este
        time.sleep(0.4)  # cortesia (rate-limit/Cloudflare)
    return _resumo_lotes(data, req.tipo, restam)


@app.post("/api/sessao/{sid}/importar-lotes/resolver")
def resolver_lote(sid: str, req: ResolverLoteReq):
    """A pessoa conferiu no NEXTT um lote que ficou sem resposta e diz o que viu. Nao fala com o NEXTT."""
    if not req.confirmar:
        raise HTTPException(400, "resolver um lote precisa de confirmação")
    celula.exigir_gravacao("decidir o destino de um lote sem resposta")
    with _LOCK:
        data = _load(sid)
        linhas = _rows_do_tipo(data, req.tipo)
        do_lote = [r for r in linhas if (r.get("_envio") or {}).get("lote") == req.lote]
        if not do_lote:
            raise HTTPException(404, "esse lote nao esta esperando decisao")
        if {str(r["_envio"].get("id") or "") for r in do_lote} != {req.envio or ""}:
            raise HTTPException(409, "o envio que você estava vendo já foi resolvido, e o que está esperando agora é outro: "
                                     "recarregue a página antes de decidir")
        if lotes.em_andamento(do_lote):
            raise HTTPException(409, "esse lote ainda pode estar em andamento no NEXTT: espere 10 minutos e confira la antes de decidir")
        if not req.entrou and req.lote == -1:
            raise HTTPException(409, "estes registros vêm de uma gravação pela metade feita numa versão antiga: parte pode estar no NEXTT "
                                     "e parte não, e liberar todos duplicaria os que estão. Faça uma busca nova: a conferência "
                                     "de duplicidades separa os que faltam.")
        falta = lotes.espera(do_lote)
        if not req.entrou and falta:
            raise HTTPException(409, "o NEXTT pode ainda estar gravando esse envio, mesmo sem ter respondido. Espere %d min, "
                                     "procure de novo lá e só então diga que não está." % (falta // 60 + 1))
        afetadas = lotes.fechar_envio(linhas, req.lote, "gravado" if req.entrou else "nao_gravado")
        estado = data.setdefault("import_lotes", {}).setdefault(req.tipo, {})
        estado["por_linha"] = True
        comm = set(estado.get("committed", []))
        if req.entrou and req.lote < LOTE_DIRETO:
            comm.add(req.lote)
        estado["committed"] = sorted(comm)
        res = [r for r in estado.get("resultados", []) if r.get("lote") != req.lote]
        if req.entrou:
            res.append({"lote": req.lote, "n": len(afetadas), "commitou": True, "conferido_por_pessoa": True})
        estado["resultados"] = res
        _save(sid, data)
        pids = _origens_das_linhas(data, req.tipo, afetadas)
        if pids:
            origem, dk = data.get("origem") or "", _destino_da_sessao(data)
            if req.entrou:
                transpostos.registrar(origem, dk, pids, sid)
            transpostos.fechar_envio(origem, dk, pids, sid)
    return _resumo_lotes(data, req.tipo, (len(lotes.pendentes(linhas)) + 99) // 100)


# ---- Gravar direto: um processo por vez, sem planilha (ver direto.py) ---------
LOTE_DIRETO = 10000        # envios diretos usam numero de lote daqui para cima: nao se confundem com os da planilha


class DiretoReq(BaseModel):
    i: int
    id_linha: str
    prazo: str = ""              # prazo da etapa, dd/mm/aaaa ou aaaa-mm-dd (so' para criar)
    assinatura: str = ""         # do plano que a pessoa viu
    campos: list[str] = []       # ao completar um processo que ja existe: os campos que ela marcou
    confirmar: bool = False


def _direto_linha(data: dict, req: DiretoReq) -> dict:
    linhas = data.get("processos") or []
    if not 0 <= req.i < len(linhas) or str(linhas[req.i].get("Id")) != str(req.id_linha):
        raise HTTPException(409, "a lista de processos desta sessão mudou desde que você abriu a tela: recarregue a página")
    return linhas[req.i]


def _direto_plano(sid: str, data: dict, req: DiretoReq, dest) -> dict:
    row = _direto_linha(data, req)
    if row.get("_ja_existe") or row.get("_gravado") or row.get("_envio"):
        linha = {k: v for k, v in row.items() if not str(k).startswith("_")}
    else:
        linha = tela.vai(data, req.i)          # com as regras automaticas, igual ao que o Transpor levaria
    po = transpostos.proc_origem_por_linha(data).get(str(row.get("Id")))
    origem, registro, outra = data.get("origem") or "", None, None
    if po is not None and transpostos.estavel(origem):
        registro = transpostos.ja_gravados(origem, dest.tenant).get(str(po))
        outra = transpostos.envio_de_outra(origem, dest.tenant, [po], sid)
    try:
        return direto.planejar(data, linha, row, dest, prazo=req.prazo, registro=registro, envio_aberto=outra)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"não consegui montar o plano: {str(e)[:300]}")


def _direto_fichas(data: dict, row: dict, dest_key: str, id_destino) -> dict:
    """As fichas personalizadas do processo, da origem para o processo recem-gravado. Idempotente (ver fichas_destino)."""
    origem = data.get("origem") or ""
    po = transpostos.proc_origem_por_linha(data).get(str(row.get("Id")))
    if po is None or origem not in config.TENANTS or origem == dest_key:
        return {"estado": "sem_origem", "gravadas": 0, "avisos": []}
    try:
        org, dst = NexttClient(origem), NexttClient(dest_key, timeout=120)
        if not org.valida_login() or not dst.valida_login():
            return {"estado": "erro", "gravadas": 0, "avisos": ["o login na origem ou no destino foi recusado"]}
        plano = fichas_destino.planejar(org, dst, {int(po): int(id_destino)})
        g = fichas_destino.gravar(dst, plano)
    except Exception as e:  # noqa: BLE001 - o processo ja foi gravado: ficha que falha vira aviso (P3)
        return {"estado": "erro", "gravadas": 0, "avisos": [str(e)[:300]]}
    avisos = [f"{x['formulario']}: {x['erro']}" for x in g["falhas"]]
    for it in plano["itens"]:
        if it["acao"] == "sem_formulario_no_destino":
            avisos.append(f"{it['formulario']}: o destino não tem essa ficha")
        elif it["acao"] == "gravar" and it.get("perdidos"):
            avisos.append(f"{it['formulario']}: o destino não tem os campos " + ", ".join(str(x) for x in it["perdidos"]))
    ja = sum(1 for it in plano["itens"] if it["acao"] == "ja_existe")
    return {"estado": "erro" if g["falhas"] else "ok", "gravadas": len(g["gravadas"]), "ja_existiam": ja, "avisos": avisos}


@app.get("/api/sessao/{sid}/direto")
def direto_lista(sid: str):
    """Os processos da sessao e em que pe' esta cada um, para a tela do Gravar direto. So le a sessao local."""
    data = _load(sid)
    dest_key = _destino_da_sessao(data)
    out = []
    for i, r in enumerate(data.get("processos") or []):
        if r.get("_envio"):
            estado, did = "incerto", None
        elif r.get("_gravado"):
            estado, did = "gravado", r["_gravado"].get("id")
        elif r.get("_ja_existe"):
            estado, did = "existe", r.get("_destino_id")
        else:
            estado, did = "criar", None
        out.append({"i": i, "id_linha": str(r.get("Id")), "cnj": r.get("Numero_Processo_CNJ") or "",
                    "cliente": r.get("Cliente_01") or "", "parte": r.get("Parte_Adversa_01") or "",
                    "estado": estado, "id_destino": did})
    return {"destino": dest_key, "liberado": f"nextt:{dest_key}" in direto.pontas.PONTAS_QUE_ACEITAM_ESCRITA,
            "processos": out, "incertos": lotes.incertos("processos", data.get("processos") or [])}


@app.post("/api/sessao/{sid}/direto/plano")
def direto_plano(sid: str, req: DiretoReq):
    """O que o Gravar direto faria com um processo. So le (sessao e destino)."""
    data = _load(sid)
    dest = direto.Destino(_checar_destino(_destino_da_sessao(data), escrita=False))
    plano = _direto_plano(sid, data, req, dest)
    return {k: v for k, v in plano.items() if not k.startswith("_")}


@app.post("/api/sessao/{sid}/direto/gravar")
def direto_gravar(sid: str, req: DiretoReq):
    """Cria ou completa UM processo no destino. GATE: confirmar=true + a assinatura do plano que a pessoa viu. ESCRITA."""
    if not req.confirmar:
        raise HTTPException(400, "gravar precisa de confirmação")
    celula.exigir_gravacao("gravar processo no NEXTT")
    data = _load(sid)
    dest_key = _checar_destino(_destino_da_sessao(data))
    dest = direto.Destino(dest_key)
    if not dest.liberado():
        raise HTTPException(403, "o Gravar direto está liberado só no ambiente de apresentação por enquanto")
    plano = _direto_plano(sid, data, req, dest)
    if plano["bloqueios"]:
        raise HTTPException(409, plano["bloqueios"][0])
    if plano["assinatura"] != req.assinatura:
        raise HTTPException(409, "o que seria gravado mudou desde que você viu o plano: confira de novo")
    if plano["acao"] == "completar":
        oferecidos = {c["chave"] for c in plano["campos"]}
        if not req.campos or not set(req.campos) <= oferecidos:
            raise HTTPException(400, "marque ao menos um dos campos oferecidos")
    try:
        esc = dest.escritor()                  # login antes de marcar qualquer coisa como enviada
    except celula.SemPermissao:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"não consegui entrar no NEXTT de destino para gravar: {str(e)[:300]}")

    if plano["acao"] == "completar":
        r = direto.completar(dest, esc, plano, req.campos)
        enviado = {c["chave"]: c["valor"] for c in plano["campos"] if c["chave"] in set(req.campos)}
        mostra = {c["chave"]: c["vai"] for c in plano["campos"]}
    else:
        with _LOCK:
            d = _load(sid)
            row = _direto_linha(d, req)
            linhas = d["processos"]
            if lotes.em_andamento(linhas):
                raise HTTPException(409, "já há uma gravação de processos em andamento nesta sessão: espere ela terminar")
            origem, pids = d.get("origem") or "", _origens_das_linhas(d, "processos", [row])
            outra = transpostos.envio_de_outra(origem, dest_key, pids, sid)
            if outra:
                raise HTTPException(409, _msg_outra_sessao(outra))
            usados = [(x.get("_gravado") or x.get("_envio") or {}).get("lote") or 0 for x in linhas]
            lote = max([LOTE_DIRETO - 1] + usados) + 1
            lotes.numerar([row])
            if not lotes.marcar_envio(linhas, [row["_lid"]], lote):
                raise HTTPException(409, "este processo já foi enviado ou gravado: recarregue a página")
            _save(sid, d)                      # antes de enviar: se o servidor cair agora, o envio fica incerto
            transpostos.abrir_envio(origem, dest_key, pids, sid)
        r = direto.criar(dest, esc, plano, req.id_linha)
        with _LOCK:
            d = _load(sid)
            for x in lotes.fechar_envio(d["processos"], lote, r["desfecho"]):
                if r["desfecho"] == "gravado":
                    x["_gravado"]["id"] = r["id"]
            _save(sid, d)
            if r["desfecho"] == "gravado" and pids and transpostos.estavel(origem):
                transpostos.registrar(origem, dest_key, pids, sid, id_destino=r["id"])
            if r["desfecho"] != "incerto":
                transpostos.fechar_envio(origem, dest_key, pids, sid)
        enviado = plano["_corpo"]
        mostra = {c["chave"]: c["vai"] for c in plano["campos"]}

    out = {"acao": plano["acao"], "destino": dest_key, "desfecho": r["desfecho"], "mensagem": r["mensagem"], "id": r["id"],
           "conferencia": None, "erro_conferencia": "", "fichas": None}
    # o PUT pode ser conferido mesmo sem resposta: o processo tem id conhecido
    if r["id"] and (r["desfecho"] == "gravado" or (plano["acao"] == "completar" and r["desfecho"] == "incerto")):
        try:
            out["conferencia"] = direto.conferir(dest, r["id"], enviado, mostra, antes=r.get("antes"))
        except Exception as e:  # noqa: BLE001
            out["erro_conferencia"] = str(e)[:300]
    if plano["acao"] == "criar" and r["desfecho"] == "gravado":
        if r["id"]:
            out["fichas"] = _direto_fichas(data, _direto_linha(data, req), dest_key, r["id"])
        else:
            out["erro_conferencia"] = "o NEXTT confirmou a criação mas não devolveu o número do processo: confira na tela dele"
    return out


@app.post("/api/sessao/{sid}/direto/fichas")
def direto_fichas(sid: str, req: DiretoReq):
    """Tenta de novo as fichas personalizadas de um processo que o Gravar direto criou. ESCRITA; idempotente."""
    if not req.confirmar:
        raise HTTPException(400, "gravar precisa de confirmação")
    celula.exigir_gravacao("gravar ficha no NEXTT")
    data = _load(sid)
    row = _direto_linha(data, req)
    did = (row.get("_gravado") or {}).get("id")
    if not did:
        raise HTTPException(409, "esta sessão não tem o número deste processo no destino")
    dest_key = _checar_destino(_destino_da_sessao(data))
    if f"nextt:{dest_key}" not in direto.pontas.PONTAS_QUE_ACEITAM_ESCRITA:
        raise HTTPException(403, "o Gravar direto está liberado só no ambiente de apresentação por enquanto")
    return _direto_fichas(data, row, dest_key, did)


# ---- Gravar direto: um cliente ou parte adversa por vez (ver direto_pessoas.py) ----
class DiretoPessoaReq(BaseModel):
    tipo: str                    # clientes | partes_adversas
    i: int
    chave: str                   # direto_pessoas.chave_da_linha: a linha i ainda e' a mesma pessoa
    assinatura: str = ""         # do plano que a pessoa viu
    campos: list[str] = []       # ao completar um cadastro que ja existe: os campos que ela marcou
    confirmar: bool = False


def _direto_pessoa_linha(data: dict, req: DiretoPessoaReq) -> dict:
    if req.tipo not in direto_pessoas.TIPOS:
        raise HTTPException(400, "tipo tem de ser clientes ou partes_adversas")
    linhas = data.get(req.tipo) or []
    if not 0 <= req.i < len(linhas) or direto_pessoas.chave_da_linha(linhas[req.i]) != req.chave:
        raise HTTPException(409, "a lista desta sessão mudou desde que você abriu a tela: recarregue a página")
    return linhas[req.i]


def _direto_pessoa_plano(data: dict, req: DiretoPessoaReq, dest) -> dict:
    row = _direto_pessoa_linha(data, req)
    try:
        return direto_pessoas.planejar(row, req.tipo, dest, data)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"não consegui montar o plano: {str(e)[:300]}")


@app.get("/api/sessao/{sid}/direto-pessoas")
def direto_pessoas_lista(sid: str, tipo: str = "clientes"):
    """As pessoas da sessao e em que pe' esta cada uma, para a tela do Gravar direto. So le a sessao local."""
    if tipo not in direto_pessoas.TIPOS:
        raise HTTPException(400, "tipo tem de ser clientes ou partes_adversas")
    data = _load(sid)
    dest_key = _destino_da_sessao(data)
    out = []
    for i, r in enumerate(data.get(tipo) or []):
        if r.get("_envio"):
            estado, did = "incerto", None
        elif r.get("_gravado"):
            estado, did = "gravado", r["_gravado"].get("id")
        elif r.get("_ja_existe"):
            estado, did = "existe", r.get("_destino_id")
        else:
            estado, did = "criar", None
        out.append({"i": i, "chave": direto_pessoas.chave_da_linha(r), "nome": r.get("nome_completo_razao_social") or "",
                    "documento": r.get("cpf_cnpj") or "", "estado": estado, "id_destino": did})
    return {"destino": dest_key, "liberado": f"nextt:{dest_key}" in direto.pontas.PONTAS_QUE_ACEITAM_ESCRITA,
            "tipo": tipo, "pessoas": out, "incertos": lotes.incertos(tipo, data.get(tipo) or [])}


@app.post("/api/sessao/{sid}/direto-pessoas/plano")
def direto_pessoas_plano(sid: str, req: DiretoPessoaReq):
    """O que o Gravar direto faria com uma pessoa. So le (sessao e destino)."""
    data = _load(sid)
    dest = direto_pessoas.Destino(_checar_destino(_destino_da_sessao(data), escrita=False))
    plano = _direto_pessoa_plano(data, req, dest)
    return {k: v for k, v in plano.items() if not k.startswith("_")}


@app.post("/api/sessao/{sid}/direto-pessoas/gravar")
def direto_pessoas_gravar(sid: str, req: DiretoPessoaReq):
    """Cadastra ou completa UMA pessoa no destino. GATE: confirmar=true + a assinatura do plano que a pessoa viu. ESCRITA."""
    if not req.confirmar:
        raise HTTPException(400, "gravar precisa de confirmação")
    celula.exigir_gravacao("gravar cadastro de pessoa no NEXTT")
    data = _load(sid)
    dest_key = _checar_destino(_destino_da_sessao(data))
    dest = direto_pessoas.Destino(dest_key)
    if not dest.liberado():
        raise HTTPException(403, "o Gravar direto está liberado só no ambiente de apresentação por enquanto")
    # uma gravacao de pessoa por vez no destino, do plano ate' o desfecho: o plano procura a pessoa la', e duas
    # gravacoes em paralelo nao enxergariam uma a outra
    trava = _DIRETO_PESSOA_LOCKS.setdefault(dest_key, threading.Lock())
    if not trava.acquire(blocking=False):
        raise HTTPException(409, "há outra gravação de pessoa em andamento neste NEXTT: espere ela terminar")
    try:
        return _direto_pessoa_gravar(sid, req, dest_key, dest)
    finally:
        trava.release()


_DIRETO_PESSOA_LOCKS: dict = {}


def _direto_pessoa_gravar(sid: str, req: DiretoPessoaReq, dest_key: str, dest) -> dict:
    data = _load(sid)
    plano = _direto_pessoa_plano(data, req, dest)
    if plano["bloqueios"]:
        raise HTTPException(409, plano["bloqueios"][0])
    if plano["assinatura"] != req.assinatura:
        raise HTTPException(409, "o que seria gravado mudou desde que você viu o plano: confira de novo")
    if plano["acao"] == "completar":
        oferecidos = {c["chave"] for c in plano["campos"]}
        if not req.campos or not set(req.campos) <= oferecidos:
            raise HTTPException(400, "marque ao menos um dos campos oferecidos")
    try:
        esc = dest.escritor()                  # login antes de marcar qualquer coisa como enviada
    except celula.SemPermissao:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"não consegui entrar no NEXTT de destino para gravar: {str(e)[:300]}")

    mostra = {c["chave"]: c["vai"] for c in plano["campos"]}
    if plano["acao"] == "completar":
        r = direto_pessoas.completar(dest, esc, plano, req.campos)
        enviado = {c["chave"]: c["valor"] for c in plano["campos"] if c["chave"] in set(req.campos)}
    else:
        with _LOCK:
            d = _load(sid)
            row = _direto_pessoa_linha(d, req)
            linhas = d[req.tipo]
            if lotes.em_andamento(linhas):
                raise HTTPException(409, "já há uma gravação em andamento nesta sessão: espere ela terminar")
            preso = direto_pessoas.envio_parecido(row, d)
            if preso:
                raise HTTPException(409, preso)
            usados = [(x.get("_gravado") or x.get("_envio") or {}).get("lote") or 0 for x in linhas]
            lote = max([LOTE_DIRETO - 1] + usados) + 1
            lotes.numerar([row])
            if not lotes.marcar_envio(linhas, [row["_lid"]], lote):
                raise HTTPException(409, "esta pessoa já foi enviada ou gravada: recarregue a página")
            _save(sid, d)                      # antes de enviar: se o servidor cair agora, o envio fica incerto
        r = direto_pessoas.criar(dest, esc, plano, req.chave)
        with _LOCK:
            d = _load(sid)
            for x in lotes.fechar_envio(d[req.tipo], lote, r["desfecho"]):
                if r["desfecho"] == "gravado":
                    x["_gravado"]["id"] = r["id"]
            _save(sid, d)
        enviado = {k: v for k, v in plano["_corpo"].items()}

    # so' o que esta' aqui sai para a tela: r["antes"] tem o cadastro inteiro, com a senha do gov.br
    out = {"acao": plano["acao"], "tipo": req.tipo, "destino": dest_key, "desfecho": r["desfecho"], "mensagem": r["mensagem"],
           "id": r["id"], "conferencia": None, "erro_conferencia": "", "fichas": None}
    if r["id"] and (r["desfecho"] == "gravado" or (plano["acao"] == "completar" and r["desfecho"] == "incerto")):
        try:
            out["conferencia"] = direto_pessoas.conferir(dest, r["id"], enviado, mostra, antes=r.get("antes"))
        except Exception as e:  # noqa: BLE001
            out["erro_conferencia"] = str(e)[:300]
    elif plano["acao"] == "criar" and r["desfecho"] == "gravado":
        out["erro_conferencia"] = "o NEXTT confirmou o cadastro mas não devolveu o número dele: confira na tela dele"
    return out


def _dedup_core(sid: str, alvos: list[str], com_candidatos: bool = False):
    """Checa clientes e/ou partes adversas da sessao contra o destino (le o destino; so a SESSAO muda).

    `com_candidatos`: para cada nome que ficou "novo" devolve ate 5 cadastros do destino com as mesmas palavras
    (equivalencia.candidatos) - o Diario nao traz CPF/CNPJ das partes, entao diferenca de grafia faz a pessoa parecer
    nova e o import criaria duplicado. So SUGERE; a troca e' escolha humana (/api/sessao/{sid}/equivalente).
    Devolve (resultados por tipo, candidatos por tipo, chave do destino)."""
    data0 = _load(sid)  # 404 se nao existe
    dest_key = _checar_destino(_destino_da_sessao(data0), escrita=False)   # so le o destino; marca a SESSAO
    dest = NexttClient(dest_key, timeout=180)
    if not dest.valida_login():
        raise HTTPException(401, "token do destino invalido/expirado")
    indices = {}
    for t in alvos:  # fetch dos indices fora do lock (lento)
        try:
            indices[t] = _indice_pessoas(dest, _DEDUP_ALVOS[t]["id_tipo"])
        except NexttError as e:
            raise HTTPException(502, f"falha lendo {_DEDUP_ALVOS[t]['label']} do destino: {e}")
    cands: dict = {}
    with _LOCK:
        data = _load(sid)
        resultados = {}
        for t in alvos:
            idx_doc, idx_nome, n_dest = indices[t]
            resultados[t] = _dedup_um(data, idx_doc, idx_nome, n_dest, _DEDUP_ALVOS[t])
            if com_candidatos:
                achados = {nome: equivalencia.candidatos(nome, idx_nome.values())
                           for nome in resultados[t]["novas_lista"]}
                cands[t] = {n: c for n, c in achados.items() if c["lista"]}
        data["xlsx"] = {}  # rows mudaram -> xlsx e validacao ficam stale
        data.setdefault("dedup", {})["resumo"] = {
            t: {k: resultados[t][k] for k in
                ("destino_total", "ja_existem", "novas", "canonizadas_nos_processos", "lista_marcadas")}
            for t in alvos}
        _save(sid, data)
    return resultados, cands, dest_key


@app.post("/api/sessao/{sid}/dedup-pessoas")
def dedup_pessoas(sid: str, req: DedupReq):
    """Checa CLIENTES e/ou PARTES ADVERSAS da sessao contra a base do DESTINO (geral).

    Onde JA EXISTE (match por documento, senao por nome sem acento/caixa): canoniza o
    nome nos processos (colunas Parte_Adversa_01/02) para o texto EXATO do destino -> no
    import o processo LINKA na parte existente em vez de criar uma variante duplicada.
    Tambem marca '_ja_existe' na lista partes_adversas (se houver import separado).
    Nada commita. Reporta ja-existem vs novas para revisao humana."""
    alvos = [t for t in (req.tipos or ["clientes", "partes_adversas"]) if t in _DEDUP_ALVOS]
    if not alvos:
        raise HTTPException(400, "tipos deve ser subset de ['clientes','partes_adversas']")
    resultados, _, _ = _dedup_core(sid, alvos)
    return {"ok": True, "resultados": resultados}


# ---- anexos --------------------------------------------------------------
@app.post("/api/sessao/{sid}/anexos/{proc_id}/baixar")
def anexos_baixar(sid: str, proc_id: str):
    pid = _pid(proc_id)
    data = _load(sid)
    ax = data.get("anexos", {}).get(proc_id, [])
    if not ax:
        raise HTTPException(404, f"sem anexos para o processo {proc_id} nesta sessao")
    return {"ok": True, "arquivos": baixar_anexos(ax, pid)}


@app.post("/api/sessao/{sid}/anexos/{proc_id}/consolidar")
def anexos_consolidar(sid: str, proc_id: str):
    pid = _pid(proc_id)
    data = _load(sid)
    ax = data.get("anexos", {}).get(proc_id, [])
    if not ax:
        raise HTTPException(404, f"sem anexos para o processo {proc_id} nesta sessao")
    baixados = baixar_anexos(ax, pid)
    return consolidar_pdfs(baixados, pid)


@app.get("/api/sessao/{sid}/anexos/{proc_id}/ver/{indice}")
def anexos_ver(sid: str, proc_id: str, indice: int):
    """Um anexo em PDF, para o painel de visualizacao. So leitura."""
    _pid(proc_id)
    ax = _load(sid).get("anexos", {}).get(proc_id, [])
    if not 0 <= indice < len(ax):
        raise HTTPException(404, "anexo não encontrado nesta sessão")
    try:
        conteudo = pdf_do_anexo(ax[indice])
    except AnexoNaoMostravel as e:
        raise HTTPException(415, str(e))
    except requests.RequestException:
        raise HTTPException(502, "não consegui buscar o anexo no Dropbox")
    return Response(conteudo, media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


# ---- fichas personalizadas (insercao MANUAL no destino) ------------------
@app.get("/api/sessao/{sid}/fichas/{proc_id}/export", response_class=PlainTextResponse)
def fichas_export(sid: str, proc_id: str):
    """Bloco 'rotulo: valor' para o humano copiar e inserir no destino.
    Fichas nao entram pelo import .xlsx - sao manuais (ver fichas.py)."""
    pid = _pid(proc_id)
    data = _load(sid)
    campos = data.get("fichas", {}).get(proc_id, [])
    return fichas.formatar_texto(pid, campos)


# ---- criar pasta no servidor (Arquivo Virtual) para o ID recem-criado ----
class CriarPastasReq(BaseModel):
    ids: str | None = None       # "10345, 10346" - os NOVOS IDs criados no NEXTT
    criar_peca: bool = False     # gera a peca "Atendimento Processual" (precisa conta + Word/LO)
    fazer_pdf: bool = False      # converte a peca p/ PDF (precisa Word COM ou LibreOffice)
    conta_id: str | None = None  # qual conta NEXTT assina a peca ('quem criou')
    executar_real: bool = False  # GATE: False = dry-run (so simula); True = cria de verdade


@app.post("/api/criar-pastas")
def criar_pastas(req: CriarPastasReq):
    """Cria a pasta NNNN==nextt_id no servidor (Arquivo Virtual) para os IDs informados,
    reusando o projeto 'Criacao de ID'. GATE: executar_real=true para escrever de fato."""
    if not criacao_pasta.INTEGRACAO_OK:
        raise HTTPException(400, "integracao 'Criacao de ID' indisponivel neste ambiente")
    ids = _parse_ids(req.ids)
    if not ids:
        raise HTTPException(400, "informe um ou mais IDs (numericos)")
    res = criacao_pasta.criar_pastas(
        ids, criar_peca=req.criar_peca, fazer_pdf=req.fazer_pdf,
        dry_run=not req.executar_real, conta_id=req.conta_id)
    if not res.get("ok"):
        raise HTTPException(400, res.get("erro") or "falha ao criar pastas")
    return res


# ---- etapa 4: a pasta dos processos que esta transposicao criou (ver pastas_sessao.py) ----
class PastaItem(BaseModel):
    i: int
    id_linha: str
    id: int                      # o numero do processo no NEXTT de destino


class PastasSessaoReq(BaseModel):
    itens: list[PastaItem]
    criar_peca: bool = False
    fazer_pdf: bool = False
    conta_id: str | None = None
    executar_real: bool = False  # False = so simula


@app.get("/api/sessao/{sid}/pastas")
def pastas_lista(sid: str):
    """Os processos que esta sessao gravou e o que se sabe da pasta de cada um. So le a sessao local."""
    data = _load(sid)
    dest_key = _destino_da_sessao(data)
    dono = pastas_sessao.dono_do_arquivo()
    return {"destino": dest_key, "dono": dono, "pode": dest_key == dono,
            "processos": [pastas_sessao.resumo_linha(i, r) for i, r in pastas_sessao.criados(data)]}


@app.post("/api/sessao/{sid}/pastas/achar")
def pastas_achar(sid: str):
    """Procura no destino o numero dos processos gravados por planilha. So le."""
    data = _load(sid)
    cli = NexttClient(_checar_destino(_destino_da_sessao(data), escrita=False), timeout=45)
    if not cli.valida_login():
        raise HTTPException(401, "o login no NEXTT de destino foi recusado")
    return {"achados": {str(i): v for i, v in pastas_sessao.achar(cli, data).items()}}


@app.post("/api/sessao/{sid}/pastas")
def pastas_criar(sid: str, req: PastasSessaoReq):
    """Cria (ou simula) a pasta dos processos escolhidos. Cada numero e' relido no destino antes: se algum nao for o
    processo daquela linha, nenhuma pasta e' criada. GATE: executar_real=true para escrever."""
    if not req.itens:
        raise HTTPException(400, "marque ao menos um processo")
    if not criacao_pasta.INTEGRACAO_OK:
        raise HTTPException(400, "integracao 'Criacao de ID' indisponivel neste ambiente")
    data = _load(sid)
    dest_key = _checar_destino(_destino_da_sessao(data), escrita=False)
    dono = pastas_sessao.dono_do_arquivo()
    if dest_key != dono:
        raise HTTPException(403, f"o Arquivo Virtual é do {dono.upper()}, e esta transposição foi para {dest_key.upper()}: "
                                 "o mesmo número, lá, é de outro processo. Nenhuma pasta foi criada.")
    if req.executar_real:
        celula.exigir_gravacao("criar pasta no ARQUIVO VIRTUAL")
    cli = NexttClient(dest_key, timeout=45)
    if not cli.valida_login():
        raise HTTPException(401, "o login no NEXTT de destino foi recusado")
    try:
        conferidos, problemas = pastas_sessao.conferir(cli, data, [(x.i, x.id_linha, x.id) for x in req.itens])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"não consegui conferir os números no NEXTT, então nada foi criado: {str(e)[:300]}")
    if problemas:
        raise HTTPException(409, " · ".join(dict.fromkeys(problemas)) + ". Nenhuma pasta foi criada.")
    if req.criar_peca:
        # a peca sai do NEXTT da conta que assina: conta de outro escritorio traria o documento de outro processo
        esc_conta = criacao_pasta.escritorio_da_conta(req.conta_id)
        if not esc_conta:
            raise HTTPException(400, "escolha quem assina a peça, ou desmarque “Gerar peça”. Nenhuma pasta foi criada.")
        if esc_conta.casefold() != str(cli.slug).casefold():
            raise HTTPException(403, f"a conta escolhida para assinar a peça é do NEXTT de {esc_conta.upper()}, e o processo é do "
                                     f"{dest_key.upper()}: escolha uma conta do {dest_key.upper()}. Nenhuma pasta foi criada.")
    linhas = data.get("processos") or []

    def pendente(c):
        p = linhas[c["i"]].get("_pasta_av") or {}
        falta = p.get("status") == "criada_peca_pendente" or (
            p.get("status") == "criada" and (not p.get("peca") or (req.fazer_pdf and not p.get("pdf"))))
        return req.criar_peca and falta and str(p.get("id")) == str(c["id"])

    # pasta criada aqui e ainda sem peca (nao pedida, ou pedida e falhou): o pedido com peca COMPLETA a pasta
    # (no modo criar ela seria so' pulada)
    grupos = [(False, [c for c in conferidos if not pendente(c)]), (True, [c for c in conferidos if pendente(c)])]
    por_id, raiz_av, erros = {}, None, []
    for completar, grupo in grupos:
        if not grupo:
            continue
        res = criacao_pasta.criar_pastas([c["id"] for c in grupo], criar_peca=req.criar_peca and req.executar_real,
                                         fazer_pdf=req.fazer_pdf, dry_run=not req.executar_real, conta_id=req.conta_id,
                                         completar=completar)
        if not res.get("ok"):
            erros.append(res.get("erro") or "falha ao criar pastas")
            for c in grupo:
                por_id[c["id"]] = {"status": "erro", "erro": erros[-1]}
            continue
        raiz_av = res.get("raiz")
        for x in res.get("resultados") or []:
            por_id[int(x.get("id_pasta") or x.get("id") or 0)] = x
    if erros and all(x.get("status") == "erro" for x in por_id.values()):
        raise HTTPException(400, erros[0])
    como = {"completada": "criada", "ja_completa": "criada", "completada_peca_pendente": "criada_peca_pendente"}
    itens = []
    for c in conferidos:
        x = por_id.get(c["id"]) or {"status": "erro", "erro": "sem resposta da criação"}
        peca = x.get("peca") or {}
        itens.append({**c, "status": como.get(x.get("status"), x.get("status")), "completar": pendente(c),
                      "caminho": x.get("destino") or "",
                      "motivo": x.get("erro") or x.get("motivo") or "",
                      "peca_erro": "" if peca.get("ok", True) else str(peca.get("erro") or "a peça não foi gerada")})
    if req.executar_real:
        feitos = [x for x in itens if x["status"] in ("criada", "criada_peca_pendente", "pulada")]
        with _LOCK:
            d = _load(sid)
            linhas = d.get("processos") or []
            ids_linha = {x.i: x.id_linha for x in req.itens}
            for x in feitos:
                i = x["i"]
                if i < len(linhas) and str(linhas[i].get("Id")) == ids_linha[i] and linhas[i].get("_gravado"):
                    antes = linhas[i].get("_pasta_av") or {}
                    if x["status"] == "pulada" and antes.get("id") == x["id"] and antes.get("status") in pastas_sessao.FEITA_AQUI:
                        continue          # continua valendo o que esta sessao fez (inclusive "peca pendente")
                    linhas[i]["_pasta_av"] = {"id": x["id"], "status": x["status"], "quando": time.strftime("%d/%m %H:%M")}
                    if req.criar_peca and x["status"] == "criada":
                        linhas[i]["_pasta_av"]["peca"] = True
                        if req.fazer_pdf or antes.get("pdf"):
                            linhas[i]["_pasta_av"]["pdf"] = True
            if feitos:
                _save(sid, d)
    return {"dry_run": not req.executar_real, "raiz": raiz_av, "itens": itens}


# ---- previa do que o import criaria (SO LEITURA no destino) ---------------
# Ver backend/previa.py. Nada aqui grava no destino: confere termos e CNJs por GET e, na
# troca, corrige so as linhas da SESSAO (arquivo local) - o que vai ao NEXTT continua
# sendo decisao do /importar, com a confirmacao de sempre.
class PreviaReq(BaseModel):
    orcamento_s: int = 150
    limite: int = 300            # so /previa/cnj: quantos processos conferir
    marcar: bool = False         # so /previa/cnj: marca os que ja existem para o import PULAR


class PreviaTrocaReq(BaseModel):
    dimensao: str
    termo: str
    acao: str                    # 'trocar' | 'ignorar' | 'criar' (manter e deixar o NEXTT criar)
    novo: str = ""
    salvar_regra: bool = False   # tambem vira regra para as proximas buscas


def _cliente_destino_logado(destino: str | None = None, timeout: int = 60) -> NexttClient:
    dest_key = _checar_destino(destino, escrita=False)      # a previa so le o destino
    dest = NexttClient(dest_key, timeout=timeout)
    if not dest.valida_login():
        motivo = f" ({dest.motivo_login})" if dest.motivo_login else ""
        raise HTTPException(401, f"login no destino '{dest_key}' recusado{motivo}")
    return dest


@app.post("/api/sessao/{sid}/previa")
def previa_conferir(sid: str, req: PreviaReq):
    """Confere no destino, ao vivo, cada termo de vocabulario do lote. Nao grava nada."""
    data = _load(sid)
    if not data.get("processos"):
        raise HTTPException(400, "esta sessao nao tem processos para conferir")
    dest = _cliente_destino_logado(_destino_da_sessao(data))
    try:
        return previa.conferir(data, dest, orcamento_s=max(10, min(req.orcamento_s, 600)))
    except NexttError as e:
        raise HTTPException(502, f"previa falhou: {e}")


@app.post("/api/sessao/{sid}/previa/cnj")
def previa_cnj(sid: str, req: PreviaReq):
    """Cada processo do lote ja existe no destino (pelo CNJ)? Protege contra duplicar."""
    data = _load(sid)
    if not data.get("processos"):
        raise HTTPException(400, "esta sessao nao tem processos para conferir")
    dest = _cliente_destino_logado(_destino_da_sessao(data))
    res = previa.conferir_cnjs(data, dest, limite=max(1, min(req.limite, 1000)),
                               orcamento_s=max(10, min(req.orcamento_s, 900)))
    res["pelo_registro"] = transpostos.completar_conferencia(data, res["cnjs"])   # sem CNJ: o que ja gravamos
    if req.marcar:
        with _LOCK:
            d = _load(sid)
            # o que ja saiu (gravado ou sem resposta) nao se remarca: o destino o acharia e a linha viraria "ja existia"
            saiu = {str(r.get("Id")) for r in d.get("processos") or [] if r.get("_gravado") or r.get("_envio")}
            res["marcados"] = previa.marcar_existentes(d, {k: v for k, v in res["cnjs"].items() if k not in saiu})
            d["conferido_cnj_em"] = time.time()
            for k in ("validacao", "xlsx", "validacao_lotes"):
                d.get(k, {}).pop("processos", None)   # o conjunto de linhas mudou
            _save(sid, d)
    return res


class FichasTranspor(BaseModel):
    origem: str
    destino: str
    ids: str                        # ids dos processos NA ORIGEM ("11011-11049")
    confirmar: bool = False         # GATE: False = so o plano (nao escreve nada)
    max_fichas: int | None = None   # limita quantas fichas gravar nesta chamada (teste com 1)
    candidatos: int = 200           # quantos processos mais novos do destino olhar para achar o par


@app.post("/api/fichas/transpor")
def fichas_transpor(req: FichasTranspor):
    """Grava no DESTINO as fichas personalizadas de processos ja transpostos (sem CNJ: o par origem->destino
    e' achado pelo conteudo e so quando e' unico). Sem confirmar = plano; com confirmar = ESCRITA."""
    ok, msg = config.tenant_ok(req.origem)
    if not ok:
        raise HTTPException(400, f"origem nao plugavel: {msg}")
    dest_key = _checar_destino(req.destino, escrita=req.confirmar)
    if dest_key == req.origem:
        raise HTTPException(400, "origem e destino sao o mesmo ambiente")
    ids = _parse_ids(req.ids)
    if not ids:
        raise HTTPException(400, "informe os ids dos processos na origem")
    org, dst = NexttClient(req.origem), NexttClient(dest_key, timeout=120)
    if not org.valida_login() or not dst.valida_login():
        raise HTTPException(401, "login recusado na origem ou no destino")
    try:
        origens = {pid: org.processo_item(pid) for pid in ids}
        cand = {r["id"]: dst.processo_item(r["id"])
                for r in dst.iter_processos(limite=max(20, min(req.candidatos, 600)))}
        corr = fichas_destino.correlacionar(origens, cand)
        plano = fichas_destino.planejar(org, dst, corr["par"])
    except NexttError as e:
        raise HTTPException(502, f"falha lendo origem/destino: {e}")
    out = {"resumo": plano["resumo"], "sem_par": corr["motivos"],
           "itens": [{k: v for k, v in i.items() if k != "corpo"} for i in plano["itens"]], "gravou": None}
    if req.confirmar:
        out["gravou"] = fichas_destino.gravar(dst, plano, req.max_fichas)
    return out


@app.post("/api/sessao/{sid}/incongruencias")
def sessao_incongruencias(sid: str):
    """Dados que passam na validacao do NEXTT mas chegam errados/estranhos (so le a sessao local)."""
    return incongruencias.verificar(_load(sid))


# ---- base de conhecimento por ambiente (para uma IA consultar) -----------------------------
@app.get("/api/conhecimento")
def conhecimento_indice(ambiente: str | None = None, tarefa: str | None = None):
    """Indice da base: o que existe, de que ambiente e para que tarefa. Sem dado de cliente."""
    return {"documentos": conhecimento.indice(ambiente, tarefa), "tarefas": list(conhecimento.TAREFAS),
            "aviso": conhecimento.manifesto().get("aviso")}


@app.get("/api/conhecimento/doc")
def conhecimento_doc(caminho: str):
    r = conhecimento.ler(caminho)
    if not r["ok"]:
        raise HTTPException(404, r["erro"])
    return r


@app.get("/api/conhecimento/busca")
def conhecimento_busca(q: str, ambiente: str | None = None, limite: int = 8):
    return {"q": q, "achados": conhecimento.buscar(q, ambiente, max(1, min(limite, 30)))}


@app.get("/api/conhecimento/contexto")
def conhecimento_contexto(origem: str | None = None, destino: str | None = None, tarefa: str = "geral", orcamento: int = 24000):
    """O texto pronto para a IA: tudo que vale para a origem, o destino e o par, para a tarefa pedida."""
    return conhecimento.contexto(origem, destino, tarefa, max(2000, min(orcamento, 120000)))


class RegrasReq(BaseModel):
    desativar: list[str] = []        # automaticas que o usuario desmarcou nesta transposicao
    aceitar: list[str] = []          # sugestoes que o usuario aceitou (so rodam as aceitas)


@app.get("/api/sessao/{sid}/regras")
def sessao_regras(sid: str, desativar: str = "", aceitar: str = ""):
    """As regras do escritorio para o par da sessao (automaticas, sugeridas, perguntas) e o que fariam (antes/depois).
    Nao toca na sessao."""
    return sugestoes.gerar(_load(sid), [x for x in desativar.split(",") if x], [x for x in aceitar.split(",") if x])


@app.post("/api/sessao/{sid}/regras/aplicar")
def sessao_regras_aplicar(sid: str, req: RegrasReq):
    """Aplica as regras ligadas na sessao LOCAL (nada vai ao destino). Idempotente."""
    with _LOCK:
        data = _load(sid)
        # o que ja saiu (gravado ou sem resposta) fica exatamente como foi; as regras valem para o que ainda vai
        saiu = {i: dict(x) for i, x in enumerate(data.get("processos") or []) if x.get("_gravado") or x.get("_envio")}
        ids_saiu = {str(x.get("Id")) for x in saiu.values()}
        cartoes = {j: dict(c["processo"]) for j, c in enumerate(data.get("consolidado") or [])
                   if isinstance(c.get("processo"), dict) and str(c["processo"].get("Id")) in ids_saiu}
        pessoas_que_sairam = {t_: {i: dict(x) for i, x in enumerate(data.get(t_) or []) if x.get("_gravado") or x.get("_envio")}
                              for t_ in ("clientes", "partes_adversas")}
        # o processo tem de citar o cliente e a parte com o nome com que eles sairam para o NEXTT
        nomes_fixos = {str(x.get("nome_completo_razao_social") or "").strip().upper()
                       for g in pessoas_que_sairam.values() for x in g.values()} - {""}
        cols = ("Cliente_01", "Cliente_02", "Parte_Adversa_01", "Parte_Adversa_02")
        linhas_fixas = [(x, {c_: x[c_] for c_ in cols if str(x.get(c_) or "").strip().upper() in nomes_fixos})
                        for x in (data.get("processos") or []) + [c_["processo"] for c_ in (data.get("consolidado") or []) if isinstance(c_.get("processo"), dict)]]
        r = sugestoes.aplicar(data, req.desativar, req.aceitar)
        for x, nomes in linhas_fixas:
            x.update(nomes)
        for t_, g in pessoas_que_sairam.items():
            for i, x in g.items():
                data[t_][i] = x
        for i, x in saiu.items():
            data["processos"][i] = x
        for j, x in cartoes.items():
            data["consolidado"][j]["processo"] = x
        if r["n_alteracoes"]:
            data["xlsx"] = {}                      # as linhas mudaram: planilhas e validacao ficam velhas
            data["validacao"], data["validacao_lotes"] = {}, {}
            _save(sid, data)
    return {"ok": True, **r}


class PessoasAcaoReq(BaseModel):
    acoes: list[dict]            # [{coluna, valor, para}]  ('para' vazio = deixar em branco)


@app.post("/api/sessao/{sid}/pessoas-destino")
def sessao_pessoas_destino(sid: str):
    """Equipe/advogado/colaborador citados que o destino nao reconhece (le o destino; nao grava)."""
    data = _load(sid)
    if not data.get("processos"):
        return {"conferido": False, "por_valor": [], "bloqueia": False, "aviso": "sem processos nesta sessao"}
    try:
        r = vocab_sugestoes("colaborador", "", _destino_da_sessao(data), True)
    except HTTPException:
        raise
    out = pessoas_destino.verificar(data, [x.get("text") for x in (r.get("results") or [])])
    if not out.get("conferido") and r.get("erro"):
        out["aviso"] = "não deu para listar as pessoas do destino: %s" % r["erro"]
    return out


@app.post("/api/sessao/{sid}/pessoas-destino/aplicar")
def sessao_pessoas_aplicar(sid: str, req: PessoasAcaoReq):
    """Troca pelo nome do destino ou esvazia o nome citado. So a SESSAO local."""
    with _LOCK:
        data = _load(sid)
        if (data.get("import_lotes", {}).get("processos") or {}).get("committed"):
            raise HTTPException(409, "ja ha lotes de processos gravados nesta sessao")
        r = pessoas_destino.aplicar(data, req.acoes)
        if r["n_celulas"]:
            for k in ("validacao", "xlsx", "validacao_lotes"):
                data.get(k, {}).pop("processos", None)
            _save(sid, data)
    return {"ok": True, **r}


class PreencherReq(BaseModel):
    coluna: str
    valor: str
    somente_vazios: bool = True


@app.post("/api/sessao/{sid}/exigencias")
def sessao_exigencias(sid: str):
    """Todo campo obrigatorio vazio dos processos a gravar, de UMA vez (nao toca no destino)."""
    data = _load(sid)
    return exigencias.verificar(data)


@app.post("/api/sessao/{sid}/preencher")
def sessao_preencher(sid: str, req: PreencherReq):
    """Preenche uma coluna dos processos a gravar (plano + consolidado). So a SESSAO local."""
    with _LOCK:
        data = _load(sid)
        if (data.get("import_lotes", {}).get("processos") or {}).get("committed"):
            raise HTTPException(409, "ja ha lotes de processos gravados nesta sessao: "
                                     "preencher agora nao muda o que foi gravado")
        try:
            r = exigencias.preencher(data, req.coluna, req.valor, req.somente_vazios)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if r["n_linhas"]:
            for k in ("validacao", "xlsx", "validacao_lotes"):
                data.get(k, {}).pop("processos", None)
            _save(sid, data)
    return {"ok": True, **r}


@app.post("/api/sessao/{sid}/previa/trocar")
def previa_trocar(sid: str, req: PreviaTrocaReq):
    """Troca (ou zera) um termo em todas as linhas do lote. Grava so a sessao local."""
    with _LOCK:
        data = _load(sid)
        if data.get("import", {}).get("processos", {}).get("_committed"):
            raise HTTPException(409, "os processos desta sessao ja foram importados: "
                                     "trocar agora nao muda nada no destino")
        try:
            r = previa.trocar(data, req.dimensao, req.termo, req.acao, req.novo)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if r["n_linhas"]:
            # dados mudaram -> a validacao e a planilha antigas ficam velhas (mesmo
            # tratamento do /editar): regerar e revalidar antes de importar
            for k in ("validacao", "xlsx", "validacao_lotes"):
                data.get(k, {}).pop("processos", None)
            _save(sid, data)
    regra = None
    if req.salvar_regra and req.dimensao in set(COLUNA_DIMENSAO.values()):
        acao_regra = {"trocar": "mapear", "ignorar": "ignorar", "criar": "criar_novo"}[req.acao]
        try:
            amb = _destino_da_sessao(data)
            regra = decisoes.salvar(req.dimensao, req.termo, acao_regra,
                                    req.novo if acao_regra == "mapear" else None,
                                    "previa do lote %s" % sid,
                                    ambiente=None if config.destino_nativo(amb) else amb)
            _vocab(amb).reload()
        except ValueError as e:
            raise HTTPException(400, str(e))
    return {"ok": True, **r, "regra_salva": bool(regra), "precisa_regerar": bool(r["n_linhas"])}


# ---- decisoes de vocabulario (gate humano persistente) -------------------
@app.get("/api/vocabulario/decisoes")
def vocab_decisoes(destino: str | None = None):
    """Lista as decisoes salvas DE UM DESTINO (para a aba 'Decisoes' gerir)."""
    amb = _ambiente_regras(destino)
    return {"destino": amb or config.DESTINO, "decisoes": decisoes.listar(amb),
            "dimensoes": sorted(set(COLUNA_DIMENSAO.values()))}


@app.post("/api/vocabulario/decisao")
def vocab_salvar(req: DecisaoReq):
    """Salva/atualiza uma decisao e a poe em vigor para as proximas minerações."""
    amb = _ambiente_regras(req.ambiente)
    try:
        reg = decisoes.salvar(req.dimensao, req.termo, req.acao, req.destino, req.nota, ambiente=amb)
    except ValueError as e:
        raise HTTPException(400, str(e))
    _vocab(amb).reload()  # decisao entra em vigor no reconciliar (proxima mineracao)
    return {"ok": True, "decisao": reg}


@app.delete("/api/vocabulario/decisao")
def vocab_remover(dimensao: str, termo: str, ambiente: str | None = None):
    """Remove uma decisao (volta a ser pendência/auto-cadastro)."""
    amb = _ambiente_regras(ambiente)
    ok = decisoes.remover(dimensao, termo, ambiente=amb)
    _vocab(amb).reload()
    return {"ok": ok}


@app.get("/api/vocabulario/sugestoes/{dimensao}")
def vocab_sugestoes(dimensao: str, q: str = "", destino: str | None = None, todas: bool = False):
    """Busca termos do DESTINO p/ o seletor de alvo (proxy do Select2 do destino)."""
    tmpl = _SELECT2_DIM.get(dimensao)
    if not tmpl:
        return {"results": [], "erro": f"dimensao '{dimensao}' sem buscador"}
    try:
        if destino and destino not in config.TENANTS:
            return {"results": [], "erro": f"ambiente '{destino}' nao existe"}
        dest = NexttClient(destino or config.DESTINO)
        if not dest.ensure_auth():
            return {"results": [], "erro": "destino sem credencial"}
        out, vistos = [], set()
        for pagina in range(1, 11 if todas else 2):          # todas=1: varre as paginas (ate 10)
            r = dest.s.get(dest.base + tmpl.format(s=dest.slug),
                           params={"term": q, "page": pagina}, timeout=20)
            data = r.json()
            arr = data.get("results") if isinstance(data, dict) else data
            novos = 0
            for x in (arr or []):
                if not isinstance(x, dict) or str(x.get("id")) in ("0", "-1"):
                    continue
                txt = x.get("text") or x.get("nome")
                if txt and txt not in vistos:
                    vistos.add(txt); out.append({"text": txt}); novos += 1
            mais = isinstance(data, dict) and (data.get("pagination") or {}).get("more")
            if not (todas and mais and novos):
                break
        return {"results": out}
    except Exception as e:  # degraded: sem sugestao, mas o campo livre ainda funciona
        return {"results": [], "erro": str(e)}


# ==========================================================================
#  AUTUACAO POR DOCUMENTOS (tela nova) - documento do cliente -> planilha + pecas
#  A saida do estagio 6 e' uma sessao NORMAL (montar_sessao_import): dali pra frente
#  vale o fluxo que ja existia (gerar-xlsx, dedup, validar/importar em lotes, pasta).
# ==========================================================================
class ProcessarReq(BaseModel):
    usar_ia: bool = False        # GATE de CUSTO: leitura por IA so por clique explicito
    reprocessar: bool = False    # refaz os ja lidos (ex.: depois de autorizar a IA)


class CampoReq(BaseModel):
    campo: str
    valor: str = ""              # vazio = destrava (volta a valer o que os documentos dizem)


class PromoverReq(BaseModel):
    trabalhista: bool = True     # define a qualificacao das partes (RECLAMANTE vs AUTOR)


class PecasReq(BaseModel):
    modelos: list[str]
    fazer_pdf: bool = False
    honorarios_percentual: str = ""


def _autuacao_ok(fn, *a, **k):
    """Erro de uso da autuacao vira 400 legivel, nao 500 com traceback."""
    try:
        return fn(*a, **k)
    except autuacao.AutuacaoErro as e:
        raise HTTPException(400, str(e))


def _json(dados):
    """JSON cru, SEM passar pelo jsonable_encoder do FastAPI.

    O encoder descarta toda chave que comeca com '_sa' - protecao contra vazar o
    '_sa_instance_state' de objetos SQLAlchemy. O dossie tem '_salario', e ele sumia
    em SILENCIO de toda resposta da autuacao: a tela nunca mostrou o salario extraido
    do TRCT e do contracheque, e nada no log acusava (ERR-055, 2026-08-19).

    Devolver um Response pronto faz o FastAPI entregar como esta', sem reencodar.
    """
    return JSONResponse(content=dados)


# ---------------------------------------------------------------- VINCULOS
# "Apontar os sistemas que quero vinculados e monitorados, saber o que mudou em
# cada ponta e deixar ambas atualizadas" (Felipe, 2026-08-26).
#
# Nenhuma destas rotas escreve em ponta nenhuma sozinha. /rodar compara e enfileira;
# /decidir e' o portao humano; /aplicar so mexe no que ja foi aprovado e ainda assim
# nasce em dry_run (CLAUDE.md 0.1, mesmo nivel do core/nextt_escrita.py do Lexis).
class VinculoDecisaoReq(BaseModel):
    ids: list[str]
    aprovar: bool = True
    quem: str = "humano"
    nota: str = ""


class VinculoDeclararReq(BaseModel):
    nome: str
    a: str
    b: str
    entidade: str = "processos"
    chave: str = "padrao"
    campos: list[str] = []
    autoridade: dict = {}


class VinculoAplicarReq(BaseModel):
    ids: list[str] | None = None
    dry_run: bool = True


@app.get("/api/vinculos")
def vinculos_listar():
    """Os vinculos declarados e o estado da fila de cada um."""
    import monitor, vinculo_fila
    out = []
    for v in monitor.declarados():
        out.append({**v.para_json(), "fila": vinculo_fila.contagem(v),
                    "memoria": vinculo.contar_visto(v)})
    return _json({"vinculos": out})


@app.get("/api/vinculos/pontas")
def vinculos_pontas():
    """O que da' para apontar hoje, e o que cada ponta entrega."""
    import pontas
    return _json({"pontas": pontas.disponiveis()})


@app.post("/api/vinculos/{nome}/rodar")
def vinculos_rodar(nome: str, enfileirar: bool = True):
    """Uma passada: le as duas pontas, compara tres vias, enfileira as ordens."""
    import monitor
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado em config/vinculos.json" % nome)
    return _json(monitor.rodar(v, enfileirar=enfileirar))


@app.get("/api/vinculos/{nome}/diferencas")
def vinculos_diferencas(nome: str, categoria: str = "", limite: int = 200):
    """O que mudou em cada ponta, linha a linha. So o que NAO esta igual."""
    import monitor
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado" % nome)
    dif = monitor.carregar_dif(v)
    if categoria:
        dif = {k: d for k, d in dif.items() if d["categoria"] == categoria}
    chaves = sorted(dif)[:limite]
    return _json({"total": len(dif), "mostrando": len(chaves),
                  "diferencas": {k: dif[k] for k in chaves}})


@app.get("/api/vinculos/{nome}/ordens")
def vinculos_ordens(nome: str, estado: str = "aguardando_aprovacao"):
    import monitor, vinculo_fila
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado" % nome)
    return _json({"ordens": vinculo_fila.listar(v, estado or None),
                  "contagem": vinculo_fila.contagem(v)})


@app.post("/api/vinculos/{nome}/decidir")
def vinculos_decidir(nome: str, req: VinculoDecisaoReq):
    """O portao. Aprovar aqui NAO executa - so libera para o /aplicar."""
    import monitor, vinculo_fila
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado" % nome)
    return _json(vinculo_fila.decidir(v, req.ids, req.aprovar, req.quem, req.nota))


@app.post("/api/vinculos/{nome}/aplicar")
def vinculos_aplicar(nome: str, req: VinculoAplicarReq):
    """Executa ordens APROVADAS. dry_run=True por default, sempre."""
    import monitor, pontas, vinculo_fila
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado" % nome)
    mapa = {}
    for pid in (v.a, v.b):
        try:
            mapa[pid] = pontas.obter(pid)
        except Exception as e:
            raise HTTPException(400, "ponta '%s': %s" % (pid, str(e)[:120]))
    return _json(vinculo_fila.aplicar(v, mapa, req.ids, req.dry_run))


@app.post("/api/vinculos")
def vinculos_declarar(req: VinculoDeclararReq):
    """Aponta dois sistemas um para o outro. E' o 'definir ponte' da tela.

    Valida ANTES de gravar, porque vinculo mal declarado nao falha na hora - falha
    na primeira rodada, depois de ler dois acervos inteiros, e o erro chega como
    'nenhuma linha bateu' em vez de 'esta ponta nao existe'.
    """
    import monitor, pontas
    nome = (req.nome or "").strip()
    if not nome:
        raise HTTPException(400, "o vinculo precisa de nome - e' por ele que a tela chama")
    disponiveis = {p["id"]: p for p in pontas.disponiveis()}
    for lado, pid in (("A", req.a), ("B", req.b)):
        if pid not in disponiveis:
            raise HTTPException(400, "ponta %s ('%s') nao existe. Disponiveis: %s"
                                % (lado, pid, ", ".join(sorted(disponiveis))))
    if req.a == req.b:
        raise HTTPException(400, "as duas pontas sao a mesma - nao ha' o que comparar")
    for lado, pid in (("A", req.a), ("B", req.b)):
        ents = disponiveis[pid].get("entidades") or []
        if req.entidade not in ents:
            raise HTTPException(400, "a ponta %s ('%s') nao entrega '%s'; ela entrega: %s"
                                % (lado, pid, req.entidade, ", ".join(ents) or "(nada)"))
    for campo, dono in (req.autoridade or {}).items():
        if dono not in ("a", "b"):
            raise HTTPException(400, "autoridade de '%s' tem que ser 'a' ou 'b', veio '%s'"
                                % (campo, dono))
        if req.campos and campo not in req.campos:
            raise HTTPException(400, "autoridade declarada para '%s', que nao esta' na "
                                     "lista de campos comparados" % campo)
    novo = vinculo.Vinculo(nome=nome, a=req.a, b=req.b, entidade=req.entidade,
                           chave=(req.chave or "padrao"),
                           campos=tuple(req.campos or ()),
                           autoridade=dict(req.autoridade or {}))
    atuais = [v for v in monitor.declarados() if v.nome != nome]
    substituiu = len(atuais) != len(monitor.declarados())
    monitor.salvar_declarados(atuais + [novo])
    return _json({"vinculo": novo.para_json(),
                  "acao": "substituido" if substituiu else "criado",
                  # a memoria e' por id (a+b+entidade+chave). Mudar a chave de um
                  # vinculo existente CRIA outro id, e a memoria antiga fica para
                  # tras - a proxima rodada compara contra o vazio e acusa tudo
                  # como primeira vez. Melhor dizer isso do que a pessoa descobrir
                  # com 10 mil divergencias na tela.
                  "memoria": len(vinculo.carregar_visto(novo)),
                  "aviso": ("a memoria deste vinculo esta' vazia: a primeira rodada "
                            "vai registrar o estado atual, nao acusar mudanca")
                           if not len(vinculo.carregar_visto(novo)) else ""})


@app.delete("/api/vinculos/{nome}")
def vinculos_remover(nome: str):
    """Tira a ponte da lista. NAO apaga memoria nem fila - elas ficam no disco."""
    import monitor
    atuais = monitor.declarados()
    restantes = [v for v in atuais if v.nome != nome]
    if len(restantes) == len(atuais):
        raise HTTPException(404, "vinculo '%s' nao declarado" % nome)
    monitor.salvar_declarados(restantes)
    return _json({"removido": nome, "restantes": len(restantes),
                  "nota": "a memoria e a fila deste vinculo continuam em data/vinculos/; "
                          "redeclarar com os mesmos lados e chave recupera as duas"})


@app.get("/api/vinculos/{nome}/pares")
def vinculos_pares(nome: str):
    """A tabela de pares - quem casou com quem, por qual metodo e com que evidencia.

    So faz sentido para vinculo com chave='pares': e' o caso em que os ids NAO
    coincidem e o join depende de um casamento feito antes.
    """
    import monitor, pares
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado" % nome)
    try:
        tab = pares.Tabela(nome)
    except Exception as e:
        raise HTTPException(400, "tabela de pares indisponivel: %s" % str(e)[:120])
    resumo = tab.resumo()
    amostra = []
    for p in (tab.pareados(v.entidade) or [])[:40]:
        amostra.append({k: p.get(k) for k in
                        ("id_a", "id_b", "como", "confianca", "evidencia", "quando")})
    return _json({"vinculo": nome, "entidade": v.entidade,
                  "usa_pares": v.chave == "pares", "resumo": resumo,
                  "amostra": amostra})


# ------------------------------------------------------------ CORRELACAO
# "que o sistema entenda a correlacao entre IDs diferentes e, caso nao encontre,
# peca ao usuario o ID correlato" (Felipe, 2026-09-21). Fase 1 (2026-09-22): tudo
# aqui grava SO em data/pares/ - nenhuma rota escreve em NEXTT nenhum.
class CorrelacaoResolverReq(BaseModel):
    lado_origem: str = "a"          # de qual ponta do vinculo vem o id ('a' | 'b')
    entidade: str = "processos"     # processos | clientes
    ids: str | list = ""            # "56, 55" ou [56, 55]


class CorrelacaoConferirReq(BaseModel):
    lado_origem: str = "a"
    entidade: str = "processos"
    id_origem: str
    id_destino: str


class CorrelacaoParearReq(CorrelacaoConferirReq):
    quem: str = "tela"
    nota: str = ""
    confirmar_divergencia: bool = False   # so grava com identificador forte divergente se True


class CorrelacaoAusenteReq(BaseModel):
    lado_origem: str = "a"
    entidade: str = "processos"
    id_origem: str
    quem: str = "tela"
    nota: str = ""


class CorrelacaoDesparearReq(BaseModel):
    entidade: str = "processos"
    id_a: str
    id_b: str
    quem: str = "tela"
    nota: str = ""


class PendenciaResolverReq(BaseModel):
    id: str
    quem: str = "tela"
    nota: str = ""


def _vinculo_ou_404(nome: str):
    import monitor
    v = monitor.por_nome(nome)
    if not v:
        raise HTTPException(404, "vinculo '%s' nao declarado em config/vinculos.json" % nome)
    return v


def _correlacao_ok(fn, *a, **k):
    """Erro de uso (lado, entidade) vira 400 legivel, nao 500 com traceback."""
    try:
        return fn(*a, **k)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/vinculos/{nome}/correlacao/resolver")
def correlacao_resolver(nome: str, req: CorrelacaoResolverReq):
    """Para cada id: ja tem par? gente disse que nao existe? o destino tem UM que
    bate? Senao, pergunta. Grava so o par automatico de evidencia forte e unica."""
    import correlacao
    v = _vinculo_ou_404(nome)
    ids = req.ids if isinstance(req.ids, list) else re.split(r"[\s,;]+", str(req.ids or ""))
    ids = [str(x).strip() for x in ids if str(x).strip()]
    if not ids:
        raise HTTPException(400, "informe um ou mais ids")
    if len(ids) > 200:
        raise HTTPException(400, "no maximo 200 ids por vez - cada um custa leituras nas duas pontas")
    return _json(_correlacao_ok(correlacao.resolver, v, req.lado_origem, req.entidade, ids))


@app.post("/api/vinculos/{nome}/correlacao/conferir")
def correlacao_conferir(nome: str, req: CorrelacaoConferirReq):
    """Os dois registros lado a lado. Nao grava nada."""
    import correlacao
    v = _vinculo_ou_404(nome)
    return _json(_correlacao_ok(correlacao.conferir, v, req.lado_origem, req.entidade,
                                req.id_origem, req.id_destino))


@app.post("/api/vinculos/{nome}/correlacao/parear")
def correlacao_parear(nome: str, req: CorrelacaoParearReq):
    """Grava o par apontado pela pessoa (metodo 'humano', 1.00) - depois de conferir.
    409 quando recusado: a resposta traz a conferencia com o motivo."""
    import correlacao
    v = _vinculo_ou_404(nome)
    r = _correlacao_ok(correlacao.parear_humano, v, req.lado_origem, req.entidade,
                       req.id_origem, req.id_destino, req.quem, req.nota,
                       req.confirmar_divergencia)
    if r["acao"] == "recusado":
        # 'detail' e' o que a tela mostra no toast; 'conferencia' e' o que ela
        # redesenha - o motivo da recusa esta' nos sinais e impedimentos dela.
        return JSONResponse(content={**r, "detail": r["motivo"]}, status_code=409)
    return _json(r)


@app.post("/api/vinculos/{nome}/correlacao/ausente")
def correlacao_ausente(nome: str, req: CorrelacaoAusenteReq):
    """A pessoa olhou e disse: nao existe do outro lado. Decisao datada, com nome."""
    import correlacao
    v = _vinculo_ou_404(nome)
    r = _correlacao_ok(correlacao.marcar_ausente, v, req.lado_origem, req.entidade,
                       req.id_origem, req.quem, req.nota)
    if r["acao"] == "recusado":
        return JSONResponse(content={**r, "detail": r["motivo"]}, status_code=409)
    return _json(r)


@app.delete("/api/vinculos/{nome}/correlacao/ausente")
def correlacao_desmarcar_ausente(nome: str, lado_origem: str, entidade: str, id_origem: str,
                                 quem: str = "tela", nota: str = ""):
    import correlacao
    v = _vinculo_ou_404(nome)
    return _json(_correlacao_ok(correlacao.desmarcar_ausente, v, lado_origem, entidade,
                                id_origem, quem, nota))


@app.post("/api/vinculos/{nome}/correlacao/desparear")
def correlacao_desparear(nome: str, req: CorrelacaoDesparearReq):
    """Desfaz um par EXATO (os dois ids). E' como se corrige um par errado."""
    import correlacao
    v = _vinculo_ou_404(nome)
    return _json(correlacao.desparear(v, req.entidade, req.id_a, req.id_b, req.quem, req.nota))


# ---------------------------------------------------------------- PLANO (fase 2)
# "poder sinalizar o que quero levar do ambiente r.rodrigues para o ambiente do
# seeaconce" (Felipe, 2026-09-21). Tudo aqui grava so em data/ e config/ (fila de
# intencoes, catalogo em cache, de-para de vocabulario). Nenhuma rota cria nada
# em NEXTT nenhum - isso e' a fase 3.
class PlanoReq(BaseModel):
    lado_origem: str = "a"
    ids: str | list = ""
    quem: str = "tela"


class ReplanejarReq(BaseModel):
    lado_origem: str = "a"
    ids: list | None = None
    quem: str = "tela"


class DeparaReq(BaseModel):
    lado_origem: str = "a"
    dimensao: str
    termo: str
    acao: str = "mapear"            # mapear | em_branco
    id_destino: str | None = None
    texto_destino: str = ""
    quem: str = "tela"
    nota: str = ""


class CatalogoReq(BaseModel):
    lado: str = "a"                 # qual ponta do vinculo
    forcar: bool = True


def _tenant_do_lado(v, lado: str) -> str:
    pid = v.a if lado == "a" else v.b if lado == "b" else None
    if not pid:
        raise HTTPException(400, "lado tem que ser 'a' ou 'b'")
    if not pid.startswith("nextt:"):
        raise HTTPException(400, "a ponta '%s' nao e' NEXTT - nao tem catalogo por id" % pid)
    return pid.split(":", 1)[1]


def _rota_de(v, lado_origem: str) -> tuple[str, str, str]:
    import correlacao, depara_ids
    origem, destino, _ = _correlacao_ok(correlacao.lados, v, lado_origem)
    t_o, t_d = _tenant_do_lado(v, lado_origem), _tenant_do_lado(v, "b" if lado_origem == "a" else "a")
    return t_o, t_d, depara_ids.rota(t_o, t_d)


@app.post("/api/vinculos/{nome}/plano")
def plano_planejar(nome: str, req: PlanoReq):
    """Uma intencao de criacao por id apontado, com o vocabulario traduzido para os
    ids do destino e os bloqueios por extenso. Nao cria nada."""
    import transposicao
    v = _vinculo_ou_404(nome)
    ids = req.ids if isinstance(req.ids, list) else re.split(r"[\s,;]+", str(req.ids or ""))
    ids = [str(x).strip() for x in ids if str(x).strip()]
    if not ids:
        raise HTTPException(400, "informe um ou mais ids")
    if len(ids) > 100:
        raise HTTPException(400, "no maximo 100 ids por plano - cada um le o detalhe na origem")
    return _json(_correlacao_ok(transposicao.planejar_ids, v, req.lado_origem, ids, req.quem))


@app.get("/api/vinculos/{nome}/plano")
def plano_listar(nome: str, lado_origem: str = "a", estado: str = ""):
    import transposicao
    v = _vinculo_ou_404(nome)
    return _json(_correlacao_ok(transposicao.listar_plano, v, lado_origem, estado or None))


@app.post("/api/vinculos/{nome}/plano/replanejar")
def plano_replanejar(nome: str, req: ReplanejarReq):
    """Refaz o plano das intencoes ainda 'planejada' - e' como o bloqueio sai depois
    de parear o cliente ou decidir o vocabulario."""
    import transposicao
    v = _vinculo_ou_404(nome)
    return _json(_correlacao_ok(transposicao.replanejar, v, req.lado_origem, req.ids, req.quem))


@app.get("/api/vinculos/{nome}/catalogo")
def catalogo_buscar(nome: str, lado: str = "b", dimensao: str = "", q: str = "", limite: int = 30):
    """Itens do catalogo de uma dimensao da ponta (do cache); sem dimensao, o estado
    de todas (sem ler o NEXTT)."""
    import catalogo
    v = _vinculo_ou_404(nome)
    tenant = _tenant_do_lado(v, lado)
    if not dimensao:
        return _json({"tenant": tenant, "dimensoes": catalogo.estado(tenant)})
    if dimensao not in catalogo.DIMENSOES:
        raise HTTPException(400, "dimensao desconhecida: %s" % dimensao)
    cat = catalogo.carregar(tenant, dimensao)
    return _json({"tenant": tenant, "dimensao": dimensao,
                  "itens": catalogo.buscar(tenant, dimensao, q, limite=max(1, min(limite, 200))),
                  "n": len(cat.get("itens") or []), "quando": cat.get("quando"),
                  "completo": cat.get("completo", True), "erro": cat.get("erro", ""),
                  "aviso": cat.get("aviso", "")})


@app.post("/api/vinculos/{nome}/catalogo/carregar")
def catalogo_carregar(nome: str, req: CatalogoReq):
    """Le (ou rele) todas as dimensoes da ponta. Lento nas grandes: varredura por
    letra quando o Select2 corta em 100 (~12 s cada)."""
    import catalogo
    v = _vinculo_ou_404(nome)
    tenant = _tenant_do_lado(v, req.lado)
    return _json({"tenant": tenant, "dimensoes": catalogo.todos(tenant, forcar=req.forcar)})


@app.get("/api/vinculos/{nome}/depara")
def depara_listar(nome: str, lado_origem: str = "a"):
    import depara_ids
    v = _vinculo_ou_404(nome)
    t_o, t_d, rota = _rota_de(v, lado_origem)
    return _json({"rota": rota, "origem": t_o, "destino": t_d,
                  "decisoes": depara_ids.listar(rota), "pendentes": depara_ids.pendentes(rota),
                  "resumo": depara_ids.resumo(rota)})


@app.post("/api/vinculos/{nome}/depara")
def depara_decidir(nome: str, req: DeparaReq):
    """Decide um termo: mapear para um id do destino, ou deixar em branco (so as
    dimensoes que a criacao nao exige)."""
    import depara_ids
    v = _vinculo_ou_404(nome)
    _, _, rota = _rota_de(v, req.lado_origem)
    try:
        reg = depara_ids.decidir(rota, req.dimensao, req.termo, req.acao, req.id_destino,
                                 req.texto_destino, quem=req.quem, nota=req.nota, como="humano")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _json({"ok": True, "decisao": reg, "resumo": depara_ids.resumo(rota)})


@app.delete("/api/vinculos/{nome}/depara")
def depara_remover(nome: str, lado_origem: str, dimensao: str, termo: str):
    import depara_ids
    v = _vinculo_ou_404(nome)
    _, _, rota = _rota_de(v, lado_origem)
    return _json({"removido": depara_ids.remover(rota, dimensao, termo)})


@app.get("/api/vinculos/{nome}/pendencias")
def vinculos_pendencias(nome: str):
    """O que a maquina nao soube decidir (abertas), as ausencias confirmadas e o resumo."""
    import correlacao
    v = _vinculo_ou_404(nome)
    return _json(correlacao.pendencias(v))


@app.post("/api/vinculos/{nome}/pendencias/resolver")
def vinculos_pendencia_resolver(nome: str, req: PendenciaResolverReq):
    """Descarta uma pendencia (fica no arquivo como historico, com quem e quando).
    Pendencia que vira par e' fechada sozinha pelo /correlacao/parear."""
    import correlacao
    v = _vinculo_ou_404(nome)
    return _json(correlacao.resolver_pendencia(v, req.id, req.quem, req.nota))


@app.get("/api/tunel")
def tunel_estado():
    """URL publica em vigor e de onde ela veio (P4)."""
    return _json({**tunel.estado(), "url_no_config": canal_mensageria.cfg().get("url_publica", "")})


@app.get("/api/aquecimento")
def aquecimento_estado():
    """Telemetria do aquecimento (P4): o que aqueceu, quanto custou, o que falhou."""
    return _json(aquecimento.estado())


@app.get("/api/autuacao/vocabulario")
def autuacao_vocabulario():
    """Rotulos e ordem de leitura dos campos. A tela BUSCA daqui em vez de ter copia:

    duas listas com os mesmos campos divergem no primeiro rename que alguem faz so de
    um lado, e ai o chat e a tela passam a chamar o mesmo campo por nomes diferentes.
    """
    return _json(mapper_docs.vocabulario())


@app.get("/api/autuacao")
def autuacao_listar():
    return {"autuacoes": autuacao.listar(), "capacidades": autuacao.capacidades(),
            "modelos": pecas.listar_modelos()}


@app.post("/api/autuacao/nova")
def autuacao_nova():
    return _json(_autuacao_ok(autuacao.nova))


@app.get("/api/autuacao/{sid}")
def autuacao_get(sid: str):
    return _json(_autuacao_ok(autuacao.carregar, sid))


@app.post("/api/autuacao/{sid}/upload")
async def autuacao_upload(sid: str, arquivos: list[UploadFile] = File(...)):
    """Sobe 1..N documentos. Idempotente por SHA256: subir o mesmo arquivo 2x nao duplica."""
    _autuacao_ok(autuacao.carregar, sid)          # 400 se a autuacao nao existe
    aceitos, duplicados, recusados = [], [], []
    for up in arquivos:
        try:
            conteudo = await up.read()
            r = _autuacao_ok(autuacao.adicionar_documento, sid, up.filename, conteudo)
            (duplicados if r["duplicado"] else aceitos).append(r["documento"]["arquivo"])
        except HTTPException as e:
            recusados.append({"arquivo": up.filename, "motivo": e.detail})
        finally:
            await up.close()
    data = _autuacao_ok(autuacao.carregar, sid)
    return {"ok": True, "aceitos": aceitos, "duplicados": duplicados,
            "recusados": recusados, "autuacao": data}


@app.delete("/api/autuacao/{sid}/documento/{sha}")
def autuacao_remover_doc(sid: str, sha: str):
    return _json(_autuacao_ok(autuacao.remover_documento, sid, sha))


@app.post("/api/autuacao/{sid}/processar")
def autuacao_processar(sid: str, req: ProcessarReq):
    """Le os documentos. usar_ia=true GASTA TOKEN - a tela pergunta antes."""
    return _json(_autuacao_ok(autuacao.processar, sid, req.usar_ia, req.reprocessar))


@app.post("/api/autuacao/{sid}/campo")
def autuacao_campo(sid: str, req: CampoReq):
    return _json(_autuacao_ok(autuacao.definir_campo, sid, req.campo, req.valor))


@app.post("/api/autuacao/{sid}/promover")
def autuacao_promover(sid: str, req: PromoverReq):
    """Vira uma sessao de import normal - a partir daqui a tela 3/4/5 assume."""
    data = _autuacao_ok(autuacao.montar_sessao_import, sid, req.trabalhista)
    novo_sid = uuid.uuid4().hex[:12]
    data["sid"] = novo_sid
    with _LOCK:
        _save(novo_sid, data)
    _autuacao_ok(autuacao.registrar_sessao_import, sid, novo_sid)
    return {"ok": True, "session_id": novo_sid,
            "n_clientes": len(data["clientes"]), "n_processos": len(data["processos"]),
            "n_partes_adversas": len(data["partes_adversas"])}


@app.post("/api/autuacao/{sid}/pecas")
def autuacao_pecas(sid: str, req: PecasReq):
    extra = ({"honorarios_percentual": req.honorarios_percentual}
             if req.honorarios_percentual else None)
    return _json(_autuacao_ok(autuacao.gerar_pecas, sid, req.modelos, req.fazer_pdf, extra))


@app.get("/api/autuacao/{sid}/peca")
def autuacao_baixar_peca(sid: str, arquivo: str):
    """Baixa uma peca gerada. So serve arquivo DENTRO da pasta da autuacao."""
    data = _autuacao_ok(autuacao.carregar, sid)
    permitidos = set()
    for p in data.get("pecas", []):
        permitidos.update(x for x in (p.get("docx"), p.get("pdf")) if x)
    alvo = str(Path(arquivo))
    if alvo not in permitidos or not Path(alvo).exists():
        raise HTTPException(404, "peca nao encontrada nesta autuacao")
    return FileResponse(alvo, filename=Path(alvo).name)


# ==========================================================================
#  DESCOBERTA - terceira ENTRADA: achar processos por OAB / CNPJ / CPF no Diario (DJEN)
#  e levar para a MESMA sessao de import do /api/minerar. Ver backend/descoberta.py.
#  A busca fica guardada no servidor (data/descoberta/<id>.json): a criacao da sessao
#  le DE LA, e nao do que o navegador devolve - parte/polo de processo nao pode ser
#  alterado no caminho.
# ==========================================================================
DESC_DIR = config.DATA_DIR / "descoberta"
DESC_DIR.mkdir(exist_ok=True)


class DescobertaBuscaReq(BaseModel):
    tipo: str                       # oab | cnpj | cpf
    valor: str = ""                 # numero da OAB, CNPJ ou CPF
    uf: str = "CE"                  # so OAB
    nome: str = ""                  # CPF: obrigatorio (nome da parte); CNPJ: opcional (se a Receita falhar)
    dias: int = 90
    tribunal: str = ""
    corte: float | None = None      # vazio = o padrao do tipo (entidade 0,70; pessoa fisica 0,95)


class DescobertaSessaoReq(BaseModel):
    busca_id: str
    cnjs: list[str]
    destino: str = ""
    cliente: str = ""               # so OAB: o diario nao diz quem e' o cliente
    com_capa: bool = True           # completa os ESCOLHIDOS com o DataJud (ajuizamento, classe, assuntos)


def _desc_path(busca_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", busca_id or ""):
        raise HTTPException(400, "busca_id invalido")
    return DESC_DIR / f"{busca_id}.json"


@app.post("/api/descoberta/buscar")
def descoberta_buscar(req: DescobertaBuscaReq):
    """Levantamento de processos. So LE fontes publicas (DJEN, DataJud, Receita); nao grava nada no NEXTT.
    Demora: a busca pagina o Diario (limite de 20 requisicoes/min) e prova ate 5 grafias do nome."""
    try:
        lev = descoberta.buscar(req.tipo, req.valor, uf=req.uf, nome=req.nome, dias=req.dias,
                                tribunal=req.tribunal, corte=None if req.corte is None else max(0.0, min(req.corte, 1.0)))
    except descoberta.DescobertaErro as e:
        raise HTTPException(400, str(e))
    busca_id = uuid.uuid4().hex[:12]
    lev["busca_id"] = busca_id
    p = _desc_path(busca_id)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(lev, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return _json(_resposta_busca(lev))


def _resposta_busca(lev: dict) -> dict:
    """A busca como a tela recebe: sem o texto das publicacoes (ficam no arquivo; a tela pede as de UM processo)."""
    return {k: v for k, v in lev.items() if k != "publicacoes_por_cnj"}


@app.get("/api/descoberta/busca/{busca_id}")
def descoberta_busca(busca_id: str):
    """Devolve uma busca ja feita (a mesma resposta do /buscar). So le o arquivo local: serve para a tela
    reabrir o resultado depois de o navegador sair da pagina (ex.: abrir a publicacao do PJe e voltar)."""
    p = _desc_path(busca_id)
    if not p.exists():
        raise HTTPException(404, "busca nao encontrada (refaca a busca)")
    return _json(_resposta_busca(json.loads(p.read_text(encoding="utf-8"))))


@app.get("/api/descoberta/busca/{busca_id}/publicacoes/{cnj}")
def descoberta_publicacoes(busca_id: str, cnj: str):
    """Todas as publicacoes do Diario que a busca leu sobre UM processo (a tela abre isto no "ver").
    So le o arquivo da busca. Busca antiga (sem as publicacoes guardadas) devolve so a mais recente e diz que e' parcial."""
    p = _desc_path(busca_id)
    if not p.exists():
        raise HTTPException(404, "busca nao encontrada (refaca a busca)")
    if not re.fullmatch(r"\d{20}", cnj or ""):
        raise HTTPException(400, "cnj invalido (20 digitos)")
    lev = json.loads(p.read_text(encoding="utf-8"))
    proc = next((x for x in lev.get("processos") or [] if x.get("cnj") == cnj), None)
    if proc is None:
        raise HTTPException(404, "processo nao esta nesta busca")
    guardadas = (lev.get("publicacoes_por_cnj") or {}).get(cnj)
    if guardadas:
        return _json({"cnj": cnj, "total": guardadas["total"], "itens": guardadas["itens"],
                      "cortadas": max(0, guardadas["total"] - len(guardadas["itens"])), "completo": True})
    ultima = proc.get("publicacao") or {}
    return _json({"cnj": cnj, "total": proc.get("n_comunicacoes") or (1 if ultima else 0),
                  "itens": [ultima] if ultima else [], "cortadas": 0, "completo": False})


@app.post("/api/descoberta/sessao")
def descoberta_sessao(req: DescobertaSessaoReq):
    """Escolheu os processos na tela -> sessao de import (mesmo formato do /api/minerar).
    Nada e gravado no destino aqui; quem grava e o Importar, com a confirmacao de sempre."""
    p = _desc_path(req.busca_id)
    if not p.exists():
        raise HTTPException(404, "busca nao encontrada (refaca a busca)")
    lev = json.loads(p.read_text(encoding="utf-8"))
    dest_key = req.destino or config.DESTINO
    if dest_key not in config.TENANTS:
        raise HTTPException(400, f"ambiente '{dest_key}' nao existe")
    _checar_destino(dest_key, escrita=False)       # montar a sessao so LE; liberar para gravar vale no Importar
    capa_tele = None
    try:
        if req.com_capa and req.cnjs:
            capa_tele = descoberta.completar_capa(lev, req.cnjs[:descoberta.TETO_SELECAO])
        data = descoberta.montar_sessao(lev, req.cnjs, _vocab(dest_key), destino=dest_key,
                                        overrides=config.overrides_para("djen", dest_key),
                                        cliente_manual=req.cliente)
    except descoberta.DescobertaErro as e:
        raise HTTPException(400, str(e))
    sid = uuid.uuid4().hex[:12]
    data["sid"] = sid
    data["descoberta"]["busca_id"] = req.busca_id
    with _LOCK:
        _save(sid, data)
    return {"ok": True, "session_id": sid, "destino": dest_key,
            "n_processos": len(data["processos"]), "n_clientes": len(data["clientes"]),
            "n_partes_adversas": len(data["partes_adversas"]), "avisos": data["erros"],
            "capa": capa_tele}


class EquivalenteReq(BaseModel):
    tipo: str                       # clientes | partes_adversas
    origem: str                     # o nome como esta na sessao (igual ao de `candidatos`)
    destino_id: int                 # o cadastro do destino escolhido, dentre os candidatos


CONFERENCIA_ORCAMENTO_S = 120       # P6: tempo da Previa por CNJ nesta conferencia automatica


@app.post("/api/descoberta/conferir/{sid}")
def descoberta_conferir(sid: str):
    """As DUAS correspondencias com o destino, em sequencia, numa sessao da descoberta (so LE o destino):

      1. PESSOAS  - cliente e partes adversas: o que o destino ja tem vira o nome do destino na sessao; o que nao casa
                    por nome mas tem cadastro PARECIDO volta como candidato para o humano escolher.
      2. PROCESSOS - Previa por CNJ: os que o destino ja tem ficam marcados e o import pula.

    Cada etapa degrada sozinha (P3): se uma falhar a outra roda e o erro vai no relatorio. O relatorio fica na sessao
    (`conferencia_destino`) e pode ser refeito: as duas etapas sao idempotentes. Demora (o destino tem milhares de
    pessoas para ler): na casa de 1 a 3 minutos."""
    data = _load(sid)
    if not data.get("processos"):
        raise HTTPException(400, "sessao sem processos")
    rel = {"feito_em": time.strftime("%Y-%m-%dT%H:%M:%S"), "destino": _destino_da_sessao(data),
           "pessoas": None, "candidatos": {}, "processos": None, "erros": []}
    t0 = time.time()
    try:
        rel["pessoas"], rel["candidatos"], _ = _dedup_core(sid, list(_DEDUP_ALVOS), com_candidatos=True)
    except HTTPException as e:
        rel["erros"].append(f"pessoas: {e.detail}")
    except Exception as e:  # noqa: BLE001 - uma etapa que cai nao derruba a outra
        rel["erros"].append(f"pessoas: {type(e).__name__}: {str(e)[:150]}")
    try:
        r = previa_cnj(sid, PreviaReq(limite=TETO_CONFERENCIA, orcamento_s=CONFERENCIA_ORCAMENTO_S, marcar=True))
        cn = r.get("cnjs") or {}
        rel["processos"] = {"total": r.get("total"), "conferidos": r.get("conferidos"), "marcados": r.get("marcados"),
                            "existentes": [{"id": k, "id_destino": v.get("id_destino")} for k, v in cn.items()
                                           if v.get("existe") is True]}
        if (r.get("conferidos") or 0) < (r.get("total") or 0):
            rel["erros"].append("processos: so %s de %s foram conferidos no tempo; rode de novo para o resto"
                                % (r.get("conferidos"), r.get("total")))
    except HTTPException as e:
        rel["erros"].append(f"processos: {e.detail}")
    except Exception as e:  # noqa: BLE001
        rel["erros"].append(f"processos: {type(e).__name__}: {str(e)[:150]}")
    rel["segundos"] = round(time.time() - t0, 1)
    with _LOCK:
        d = _load(sid)
        d["conferencia_destino"] = rel
        _save(sid, d)
    # com a sessao ja marcada, devolve os numeros e os nomes dos processos que ja existem
    d = _load(sid)
    rel["processos_existentes"] = [{"id": r.get("Id"), "cnj": r.get("Numero_Processo_CNJ"),
                                    "id_destino": r.get("_destino_id")} for r in d.get("processos", [])
                                   if r.get("_ja_existe")]
    return _json(rel)


TETO_CONFERENCIA = 500              # P6: igual ao teto de processos por sessao da descoberta


@app.post("/api/sessao/{sid}/equivalente")
def sessao_equivalente(sid: str, req: EquivalenteReq):
    """O humano escolheu, dentre os CANDIDATOS da conferencia, o cadastro do destino que e' a mesma pessoa.
    So vale candidato que o servidor ja listou (nao aceita id/nome arbitrario do navegador). So a SESSAO muda."""
    if req.tipo not in equivalencia.COLS_POR_TIPO:
        raise HTTPException(400, "tipo deve ser clientes ou partes_adversas")
    with _LOCK:
        data = _load(sid)
        if (data.get("import_lotes", {}).get("processos") or {}).get("committed"):
            raise HTTPException(409, "ja ha lotes de processos gravados nesta sessao")
        rel = data.get("conferencia_destino") or {}
        lista = (rel.get("candidatos") or {}).get(req.tipo, {}).get(req.origem, {}).get("lista") or []
        esc = next((c for c in lista if c.get("id") == req.destino_id), None)
        if not esc:
            raise HTTPException(400, "esse cadastro nao esta entre os candidatos da conferencia (refaca a conferencia)")
        r = equivalencia.aplicar(data, req.tipo, req.origem, {"id": esc["id"], "nome": esc["nome"]})
        rel["candidatos"][req.tipo].pop(req.origem, None)
        rel.setdefault("trocadas_manual", []).append({"tipo": req.tipo, "origem": req.origem,
                                                      "destino_id": esc["id"], "destino": esc["nome"]})
        _save(sid, data)
    return {"ok": True, "destino": esc["nome"], **r}


# ==========================================================================
#  CANAL WHATSAPP - segundo bico de ENTRADA da mesma autuacao
#  Endpoint PUBLICO (fica atras de um tunel). Toda a validacao esta em
#  canal_whatsapp: assinatura do provedor -> allowlist -> tetos.
#  Responde rapido SEMPRE: o OCR roda em segundo plano (a Meta reenvia o
#  evento se o webhook demorar, e isso duplicaria a autuacao).
# ==========================================================================
@app.get("/api/whatsapp/webhook")
def whatsapp_verificar(request: Request):
    """Handshake da Meta (GET com hub.challenge). O Evolution nao usa."""
    codigo, corpo = canal_mensageria.desafio_verificacao(dict(request.query_params))
    return PlainTextResponse(corpo, status_code=codigo)


@app.post("/api/whatsapp/webhook")
async def whatsapp_receber(request: Request):
    """Recebe o lote de mensagens. O corpo CRU e' necessario para conferir o HMAC -
    reserializar o JSON muda os bytes e a assinatura nunca fecharia."""
    corpo = await request.body()
    res = canal_mensageria.tratar_evento(corpo, dict(request.headers))
    # 200 mesmo quando ignoramos: erro devolvido a' Meta vira retentativa em loop.
    return JSONResponse({"ok": res.get("ok"), "mensagens": res.get("mensagens", 0)},
                        status_code=res.get("http", 200))


@app.get("/api/whatsapp/status")
def whatsapp_status():
    """Diagnostico: diz o que FALTA configurar, nao so 'desligado'."""
    return {**canal_mensageria.status(), "poller": canal_mensageria.status_poller()}


def _subir_tunel_e_canal():
    """Tunel e depois canal. Roda em thread propria - ver ligar_canal_chat."""
    # O tunel vem ANTES do canal, de proposito: e' ele que define a url_publica, e a
    # primeira resposta do bot ja tem que sair com o link certo. Se o tunel falhar, o
    # canal sobe do mesmo jeito - o link fica limitado a' rede local (P3).
    #
    # TUNEL DESLIGADO POR PADRAO (2026-09-30, decisao do Felipe). A tela nao tem login e
    # guarda dados pessoais de clientes; o tunel rapido a publicava na internet para
    # qualquer um que tivesse a URL. So sobe com "tunel_automatico": true em
    # config/mensageria.json - e isso so deve ser ligado depois de a tela ter login.
    # Na celula do servidor (TRANSP_CELULA=1) o tunel rapido NUNCA sobe, seja qual for o config: quem publica e' o
    # proxy do hub, atras do porteiro. E o canal so le o bot com TRANSP_CANAL=1 (um leitor por bot: o do escritorio
    # tem de estar desligado antes).
    if celula.ATIVA:
        print("[tunel] celula: tunel rapido desligado (o hub publica pelo proxy)", flush=True)
        if not celula.CANAL_LIGADO:
            print("[canal] celula: canal desligado (TRANSP_CANAL != 1)", flush=True)
            return
    elif canal_mensageria.cfg().get("tunel_automatico") is True:
        try:
            tunel.subir()
        except Exception as e:
            print("[tunel] falhou no arranque: {}".format(str(e)[:120]), flush=True)
    else:
        print("[tunel] desligado (tunel_automatico ausente ou falso em mensageria.json)"
              " - o link do chat so abre nesta maquina", flush=True)

    try:
        r = canal_mensageria.iniciar_polling_se_configurado()
        if r.get("iniciado"):
            print("[canal] long polling do Telegram iniciado", flush=True)
    except Exception as e:
        print("[canal] falhou no arranque: {}".format(str(e)[:120]), flush=True)


@app.on_event("startup")
def ligar_canal_chat():
    """Sobe tunel e canal SEM segurar o servidor.

    O Telegram nao precisa de webhook: o bot PERGUNTA se chegou mensagem. Por isso ele
    valida o fluxo inteiro sem tunel, sem dominio e sem aprovacao de plataforma - e por
    isso a thread nasce aqui, junto com o servidor, em vez de exigir um processo a mais.

    POR QUE EM THREAD, E NAO AQUI DENTRO (medido em 2026-09-03)

    tunel.subir() espera ate 40s pelo cloudflared publicar a URL, num laco com
    sleep. O Starlette nao atende requisicao NENHUMA enquanto um handler de startup
    nao retorna, entao esses 40s eram de tela morta - em todas as telas. Medido:
    GET /api/status estourou 120s e GET /api/tunel levou 90s, enquanto as partes do
    /api/status somavam 0,12s quando chamadas direto. O endpoint nunca foi lento; o
    servidor e' que ainda nao existia.

    A ordem tunel -> canal continua garantida porque os dois rodam na mesma thread,
    em sequencia. O que se abre mao e' de a URL ja estar pronta quando o servidor
    comeca a atender; mas o tunel ja trata falha caindo para a rede local, entao o
    pior caso do atraso e' o mesmo pior caso da falha, que ja era suportado.
    """
    threading.Thread(target=_subir_tunel_e_canal, daemon=True).start()

    # Paga a inicializacao de OCR/PDF/IA AGORA, em thread propria, para o primeiro
    # documento do usuario nao pagar. Medido nesta maquina em 2026-08-19: primeiro
    # documento 553s, segundo 18,5s - mesma foto, mesmo processo. O servidor ja
    # atende enquanto isto roda; se falhar, a peca volta a ser cara so na primeira
    # leitura de verdade, que e' o comportamento anterior (P3).
    aquecimento.iniciar_em_segundo_plano()


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8770)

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
import equivalencia
import exigencias
import transpostos
import pessoas_destino
import fichas_destino
import incongruencias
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
    return json.loads(p.read_text(encoding="utf-8"))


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
            for j, c in enumerate(req.clientes):
                k = _chave_cliente(c)
                if k in idx:
                    atual = plano[idx[k]]
                    mudou = _so_o_que_mudou(antes[j] if j < len(antes) else None, c)
                    plano[idx[k]] = _manter_marcas("clientes", atual, {**atual, **mudou})
                else:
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


@app.post("/api/sessao/{sid}/gerar-xlsx")
def gerar_xlsx(sid: str):
    with _LOCK:
        data = _load(sid)
        xlsx, avisos = {}, {}
        # clientes e partes adversas sao pessoas -> ambos usam template_clientes
        if data.get("clientes"):
            p, av = xlsx_io.gerar_clientes_xlsx(data["clientes"], f"{sid}_clientes.xlsx")
            xlsx["clientes"] = str(p); avisos["clientes"] = av
        if data.get("partes_adversas"):
            p, av = xlsx_io.gerar_clientes_xlsx(data["partes_adversas"], f"{sid}_partes.xlsx")
            xlsx["partes_adversas"] = str(p); avisos["partes_adversas"] = av
        if data.get("processos"):
            p, av = xlsx_io.gerar_processos_xlsx(data["processos"], f"{sid}_processos.xlsx")
            xlsx["processos"] = str(p); avisos["processos"] = av
        data["xlsx"] = xlsx
        data["validacao"] = {}  # xlsx regenerado -> validacao anterior fica stale
        _save(sid, data)
    return {"ok": True, "xlsx": xlsx, "avisos_template": avisos}


@app.get("/api/download/{sid}/{tipo}")
def download(sid: str, tipo: str):
    data = _load(sid)
    path = data.get("xlsx", {}).get(tipo)
    if not path or not Path(path).exists():
        raise HTTPException(404, f"xlsx '{tipo}' nao gerado - chame /gerar-xlsx antes")
    return FileResponse(path, filename=f"import_{tipo}.xlsx",
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.post("/api/sessao/{sid}/validar")
def validar(sid: str, req: ValidarReq):
    """Sobe o xlsx no DESTINO e roda Validar*Excel. Nao commita."""
    data = _load(sid)
    path = data.get("xlsx", {}).get(req.tipo)
    if not path or not Path(path).exists():
        raise HTTPException(400, "gere o xlsx antes (/gerar-xlsx)")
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
        data.setdefault("validacao", {})[req.tipo] = {
            "id_anexo": id_anexo, "resultado": res, "novos_termos": novos, "passou": passou}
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
        val = data.get("validacao", {}).get(req.tipo)
        if not val:
            raise HTTPException(400, "valide antes de importar (/validar)")
        if not _validacao_passou(req.tipo, val.get("resultado", {})):
            raise HTTPException(400, "a validacao do NEXTT reprovou este lote - corrija e revalide antes de gravar")
        id_anexo = val["id_anexo"]
        dest = NexttClient(dest_key)
        try:
            res = (dest.commit_cliente_excel(id_anexo, req.tipo) if req.tipo in ("clientes", "partes_adversas")
                   else dest.commit_processo_excel(id_anexo))
        except NexttError as e:
            raise HTTPException(502, f"gravacao falhou: {e}")
        ok = res.get("success") is True   # default conservador: ausencia != sucesso
        res["_committed"] = ok
        data.setdefault("import", {})[req.tipo] = res
        _save(sid, data)
    return {"ok": ok, "tipo": req.tipo, "resultado": res}


@app.post("/api/sessao/{sid}/validar-lotes")
def validar_lotes(sid: str, req: LotesReq):
    """PREVIEW em lotes (sem commit): valida o tipo inteiro em fatias de tamanho_lote
    e agrega os novos termos + erros. Resolve o 504 do Cloudflare no acervo grande."""
    data = _load(sid)
    rows = [r for r in _rows_do_tipo(data, req.tipo) if not r.get("_ja_existe")]  # exclui dedup
    if not rows:
        raise HTTPException(400, f"sem linhas de '{req.tipo}' nesta sessao (gere o xlsx antes)")
    dest_key = _checar_destino(_destino_da_sessao(data))
    dest = NexttClient(dest_key, timeout=240)
    if not dest.valida_login():
        raise HTTPException(401, "token do destino invalido/expirado")
    n = max(10, min(req.tamanho_lote or 100, 200))
    lotes, porcol, total_erros = [], {}, 0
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
            lotes.append(rec)
            continue
        nerr, det = _erros_de(req.tipo, res)
        total_erros += nerr if isinstance(nerr, int) else 0
        for a in novos:
            porcol.setdefault(a["coluna"], set()).update(a["termos"])
        rec.update({"passou": _validacao_passou(req.tipo, res), "erros": nerr,
                    "detalhesErros": (det or [])[:30]})
        lotes.append(rec)
    novos_por_coluna = {k: sorted(v) for k, v in porcol.items()}
    with _LOCK:
        data = _load(sid)
        data.setdefault("validacao_lotes", {})[req.tipo] = {
            "tamanho_lote": n, "lotes": lotes, "novos_por_coluna": novos_por_coluna,
            "total_erros": total_erros}
        _save(sid, data)
    return {"ok": True, "tipo": req.tipo, "n_lotes": len(lotes), "tamanho_lote": n,
            "total_registros": len(rows), "total_erros": total_erros,
            "novos_por_coluna": novos_por_coluna, "lotes": lotes}


@app.post("/api/sessao/{sid}/importar-lotes")
def importar_lotes(sid: str, req: LotesReq):
    """COMMIT em LOTES no destino (Dados*Excel). GATE: confirmar=true. ESCRITA EM PRODUCAO.

    Cada lote: valida -> (se passou) commita. IDEMPOTENTE: lotes ja committados sao
    pulados (estado em session['import_lotes']). INCREMENTAL: salva apos cada lote
    (se cair no meio, re-rodar retoma). max_lotes limita quantos lotes pendentes
    commitar nesta chamada (ex.: 1 p/ testar antes de soltar o resto)."""
    if not req.confirmar:
        raise HTTPException(400, "a gravação em lotes precisa de confirmação")
    data = _load(sid)
    dest_key = _checar_destino(_destino_da_sessao(data))
    rows = [r for r in _rows_do_tipo(data, req.tipo) if not r.get("_ja_existe")]  # exclui dedup
    if not rows:
        raise HTTPException(400, f"sem linhas de '{req.tipo}' nesta sessao")
    dest = NexttClient(dest_key, timeout=240)
    if not dest.valida_login():
        raise HTTPException(401, f"login no destino '{dest_key}' recusado/expirado")
    n = max(10, min(req.tamanho_lote or 100, 200))
    total_lotes = (len(rows) + n - 1) // n
    estado = (data.get("import_lotes", {}).get(req.tipo) or {})
    feitos = set(estado.get("committed", []))
    por_lote = {r["lote"]: r for r in estado.get("resultados", [])}
    processados = 0
    for li in range(total_lotes):
        if li in feitos:
            continue  # idempotente
        if req.max_lotes is not None and processados >= req.max_lotes:
            break
        processados += 1
        lote = rows[li * n:(li + 1) * n]
        path, _ = _gerar_xlsx_lote(req.tipo, lote, f"{sid}_il_{req.tipo}_{li}.xlsx")
        rec = {"lote": li, "de": li * n, "ate": li * n + len(lote), "n": len(lote)}
        try:
            id_anexo = dest.upload_anexo(str(path))
            val = (dest.validar_cliente_excel(id_anexo) if req.tipo in ("clientes", "partes_adversas")
                   else dest.validar_processo_excel(id_anexo))
            if not _validacao_passou(req.tipo, val):
                nerr, det = _erros_de(req.tipo, val)
                rec.update({"commitou": False, "motivo": "validacao reprovou (corrija e re-rode)",
                            "erros": nerr, "detalhesErros": (det or [])[:30]})
            else:
                commit = (dest.commit_cliente_excel(id_anexo, req.tipo) if req.tipo in ("clientes", "partes_adversas")
                          else dest.commit_processo_excel(id_anexo))
                ok = commit.get("success") is True
                rec.update({"commitou": ok, "id_anexo": id_anexo, "resultado": commit})
                if ok:
                    feitos.add(li)
                    if req.tipo == "processos":
                        pl = transpostos.proc_origem_por_linha(data)
                        transpostos.registrar(data.get("origem") or "", dest_key,
                                              [pl.get(str(r.get("Id"))) for r in lote if pl.get(str(r.get("Id"))) is not None], sid)
        except NexttError as e:
            rec.update({"commitou": False, "erro_http": str(e)})
            ex = exigencias.explicar(str(e))              # portugues claro + qual coluna
            rec["explicacao"], rec["coluna"] = ex["explicacao"], ex["coluna"]
            if req.tipo == "processos":
                exigencias.aprender(str(e))               # exigencia nova entra no catalogo
        por_lote[li] = rec
        with _LOCK:  # salva incremental (resiliencia)
            d = _load(sid)
            d.setdefault("import_lotes", {})[req.tipo] = {
                "tamanho_lote": n, "total_lotes": total_lotes,
                "committed": sorted(feitos),
                "resultados": [por_lote[k] for k in sorted(por_lote)]}
            _save(sid, d)
        time.sleep(0.4)  # cortesia (rate-limit/Cloudflare)
    return {"ok": True, "tipo": req.tipo, "total_lotes": total_lotes,
            "lotes_committados": len(feitos), "pendentes": total_lotes - len(feitos),
            "resultados": [por_lote[k] for k in sorted(por_lote)]}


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
            if (d.get("import_lotes", {}).get("processos") or {}).get("committed"):
                # os lotes sao fatias por POSICAO: tirar linhas agora deslocaria os que ja foram gravados
                raise HTTPException(409, "ja ha lotes de processos gravados nesta sessao: "
                                         "marcar duplicados agora deslocaria os lotes")
            res["marcados"] = previa.marcar_existentes(d, res["cnjs"])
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
        if (data.get("import_lotes", {}).get("processos") or {}).get("committed"):
            raise HTTPException(409, "ja ha lotes de processos gravados nesta sessao: mudar as linhas agora nao muda o que foi gravado")
        r = sugestoes.aplicar(data, req.desativar, req.aceitar)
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

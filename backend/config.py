"""Configuracao central do Transpositor NEXTT.

Carrega config/tenants.json (hosts + slugs) e os tokens Bearer do .env.
Ponto unico de verdade para hosts, slug de tenant e credencial.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # degraded mode: roda sem dotenv, le do ambiente
    def load_dotenv(*a, **k):  # type: ignore
        return False

ROOT = Path(__file__).resolve().parent.parent          # .../transpositor
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
(DATA_DIR / "sessions").mkdir(exist_ok=True)

# .env fica em config/.env (copiar de config/.env.example)
load_dotenv(CONFIG_DIR / ".env")
# Na célula do hub (05/12/2026, D-T4) o .env acima é a credencial do NEXTT da Mesa Trabalhista, montada só para
# leitura; o token do bot do canal vem num arquivo próprio do Transpositor. Ausente = nada muda (é o caso da 8770).
load_dotenv(CONFIG_DIR / "telegram.env")

with open(CONFIG_DIR / "tenants.json", encoding="utf-8") as f:
    _CFG = json.load(f)

API_BASE: str = _CFG["api_base"].rstrip("/")
SPA_ORIGIN: str = _CFG["spa_origin"].rstrip("/")
DESTINO: str = _CFG["destino"]
TENANTS: dict = _CFG["tenants"]
FICHAS: dict = _CFG.get("fichas_personalizadas", {})  # PENDENTE de HAR (ver tenants.json)
LOGIN: dict = _CFG.get("login", {})                   # PENDENTE de HAR da tela de login
OVERRIDES_PROCESSO: dict = _CFG.get("overrides_processo", {})  # valores fixos do destino


def aceita_destino(key: str) -> bool:
    """O ambiente pode RECEBER import (ser destino)?

    Escrever num escritorio nao se desfaz, entao isto e' uma LIBERACAO explicita, nao um
    papel que vale para todo mundo. Sem o campo 'aceita_destino' no tenants.json, vale o
    papel antigo: so quem tem papel='destino' (o rrodrigues) recebe. Para liberar outro
    (ex.: levar do rrodrigues para o seeaconce) liga-se na tela Configuracoes.
    """
    t = TENANTS.get(key) or {}
    if "aceita_destino" in t:
        return bool(t["aceita_destino"])
    return t.get("papel") == "destino"


def destino_nativo(destino_key: str | None) -> bool:
    """O destino E' o do vocabulario padrao (config.DESTINO, o rrodrigues)?

    O vocabulario padrao e' o do rrodrigues para todos os ambientes: o mapa, os atalhos do
    mapper e o ledger padrao levam qualquer ORIGEM a ele, seja qual for o destino. O que o
    destino 'nativo' diferencia: so ele dispensa a camada 2 (regras proprias do destino) e
    e' o unico que herda os overrides globais (Unidade/Advogados do escritorio)."""
    return not destino_key or destino_key == DESTINO


def overrides_para(origem_key: str, destino_key: str | None = None) -> dict:
    """Valores FIXOS para sobrepor no mapeamento do processo ao importar no destino.

    Destino nativo (rrodrigues): globais do destino (Unidade, Advogados) + Colaborador por
    origem (colaborador_destino do tenant de origem). Outro destino: so o que o PROPRIO
    destino declara em 'overrides_destino' no tenants.json - os globais sao do rrodrigues e
    gravariam "MATRIZ SOBRAL" em quem nao tem essa unidade. Ignora chaves '_*' e REPLACE.
    """
    ov = {}
    if destino_nativo(destino_key):
        fonte = OVERRIDES_PROCESSO
    else:
        fonte = (TENANTS.get(destino_key) or {}).get("overrides_destino") or {}
    if not destino_nativo(destino_key) and "Equipe_Processo" not in fonte:
        # Equipe do processo e' de USUARIOS de cada instalacao: o nome da origem nao serve no destino e o lote
        # inteiro e' recusado ("Ocorreu um erro", 2026-11-16, apresentacao). Como no destino nativo: vai vazia,
        # a menos que o proprio destino declare outra coisa em overrides_destino.
        ov["Equipe_Processo"] = ""
    for k, v in fonte.items():
        if k.startswith("_") or "REPLACE" in str(v):
            continue
        ov[k] = v  # mantem "" (blank explicito, ex.: Equipe_Processo)
    if destino_nativo(destino_key):
        col = TENANTS.get(origem_key, {}).get("colaborador_destino")
        if col and "REPLACE" not in str(col):
            ov["Colaborador"] = col
    return ov


def api_base(tenant_key: str) -> str:
    """Host da API REST do tenant (override por tenant; default global).

    SINTRACONDCE roda em api.nexttjuridico.com.br; rrodrigues em v2-api. -> por tenant.
    """
    t = TENANTS.get(tenant_key, {})
    return (t.get("api_base") or API_BASE).rstrip("/")


def spa_origin(tenant_key: str) -> str:
    """Origin/Referer do SPA do tenant (app.* vs v2.*)."""
    t = TENANTS.get(tenant_key, {})
    return (t.get("spa_origin") or SPA_ORIGIN).rstrip("/")


def slug(tenant_key: str) -> str:
    """Slug real usado na URL para o tenant logico (ex.: 'seeaconce' -> '<slug real>')."""
    t = TENANTS.get(tenant_key)
    if not t:
        raise KeyError(f"Tenant '{tenant_key}' nao existe em tenants.json")
    return t["slug"]


def token(tenant_key: str) -> str | None:
    """Token Bearer do tenant, lido de NEXTT_TOKEN_<KEY> no ambiente/.env."""
    raw = os.environ.get(f"NEXTT_TOKEN_{tenant_key.upper()}", "").strip()
    if not raw:
        return None
    # aceita com ou sem o prefixo "Bearer "
    return raw[7:].strip() if raw.lower().startswith("bearer ") else raw


def user(tenant_key: str) -> str | None:
    """Usuario de login do tenant (NEXTT_USER_<KEY>). So usado se login.habilitado."""
    return os.environ.get(f"NEXTT_USER_{tenant_key.upper()}", "").strip() or None


def password(tenant_key: str) -> str | None:
    """Senha de login do tenant (NEXTT_PASS_<KEY>). So usado se login.habilitado."""
    return os.environ.get(f"NEXTT_PASS_{tenant_key.upper()}", "").strip() or None


def tenant_ok(tenant_key: str) -> tuple[bool, str]:
    """Valida se o tenant esta plugavel (slug real + token presentes)."""
    t = TENANTS.get(tenant_key)
    if not t:
        return False, f"tenant '{tenant_key}' inexistente"
    sl = t.get("slug")
    if not sl:
        return False, f"tenant '{tenant_key}' sem 'slug' em tenants.json"
    if str(sl).startswith("REPLACE_SLUG"):
        return False, f"slug do tenant '{tenant_key}' ainda nao configurado em tenants.json"
    tem_token = bool(token(tenant_key))
    login_on = bool(LOGIN.get("habilitado")) and "REPLACE" not in str(LOGIN.get("endpoint", "REPLACE"))
    tem_credencial = bool(login_on and user(tenant_key) and password(tenant_key))
    if not (tem_token or tem_credencial):
        return False, (f"sem credencial: defina NEXTT_TOKEN_{tenant_key.upper()} "
                       f"(ou usuario+senha com 'login' habilitado) no .env")
    return True, "ok"

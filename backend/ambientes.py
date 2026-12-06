"""backend/ambientes.py - configuracao dos ambientes (tenants) pela tela.

ENTRADA : campos do formulario de Configuracoes (endereco, slug, usuario, senha, token)
PROCESSO: valida, grava config/tenants.json (endereco/slug/papel) e config/.env (segredos),
          recarrega em memoria - sem reiniciar o servidor
SAIDA   : estado de cada ambiente SEM segredos (so "tem senha: sim/nao")
TELEMETRIA: testar() diz em QUAL etapa falhou (rede, login, sessao, leitura) e repete a
          resposta literal do servidor - foi o que faltou em 2026-11-12, quando
          "Ambiente inativo!" apareceu para o usuario como "credencial invalida"
FALLBACK (P3): arquivo invalido nao derruba o servidor; a escrita e' atomica e a validacao
          roda ANTES de gravar
IDEMPOTENTE: salvar duas vezes o mesmo formulario deixa os mesmos arquivos

O QUE ESTA TELA NAO FAZ (de proposito)
  - nao muda o DESTINO PADRAO (config.DESTINO) nem o papel dele. O destino de cada sessao
    e' escolhido ao buscar, mas so entre ambientes LIBERADOS para receber import
    ('aceita_destino', ligado aqui de proposito): escrever num escritorio nao se desfaz;
  - nao apaga ambiente: pontes e decisoes guardadas apontam para a chave;
  - nunca devolve senha ou token. Quem precisa ver o segredo abre config/.env.
"""
from __future__ import annotations

import json
import os
import re
import threading
from urllib.parse import urlparse

import config
import nextt_api
from nextt_api import NexttClient

_LOCK = threading.Lock()
ARQ_ENV = config.CONFIG_DIR / ".env"
ARQ_TENANTS = config.CONFIG_DIR / "tenants.json"

PAPEIS_EDITAVEIS = ("origem", "teste")
_RE_CHAVE = re.compile(r"^[a-z0-9_]{2,32}$")
_RE_SLUG = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
_SEGURO_NO_ENV = re.compile(r"^[A-Za-z0-9_.@+\-/:=!%^*~,]*$")


class ErroConfig(ValueError):
    """Dado do formulario invalido - a mensagem e' para o usuario."""


# ---------------------------------------------------------------- validacao
def _url(v: str, campo: str) -> str:
    v = (v or "").strip().rstrip("/")
    p = urlparse(v)
    local = (p.hostname or "") in ("localhost", "127.0.0.1", "::1")
    if p.scheme not in ("https", "http") or not p.netloc:
        raise ErroConfig(f"{campo}: informe o endereco completo, ex.: https://v2.nexttjuridico.com.br")
    if p.scheme == "http" and not local:
        raise ErroConfig(f"{campo}: use https:// (http so e' aceito em localhost)")
    if p.path not in ("", "/") or p.query or p.fragment:
        raise ErroConfig(f"{campo}: so o endereco do servidor, sem caminho. "
                         f"Use {p.scheme}://{p.netloc}")
    return f"{p.scheme}://{p.netloc}"


def _validar(d: dict, *, parcial: bool = False) -> dict:
    """Normaliza e valida. parcial=True so valida o que veio (edicao de 1 campo)."""
    out: dict = {}
    if "slug" in d or not parcial:
        s = (d.get("slug") or "").strip()
        if not _RE_SLUG.match(s):
            raise ErroConfig("slug: use letras, numeros, ponto, hifen ou sublinhado "
                             "(e' o trecho depois de /login/ no endereco do escritorio)")
        out["slug"] = s
    for campo, rotulo in (("api_base", "endereco da API"), ("spa_origin", "endereco do site")):
        if campo in d or not parcial:
            out[campo] = _url(d.get(campo), rotulo)
    if "descricao" in d:
        out["descricao"] = " ".join(str(d.get("descricao") or "").split())[:300]
    if "papel" in d and d["papel"] is not None:
        if d["papel"] not in PAPEIS_EDITAVEIS:
            raise ErroConfig("papel: so 'origem' ou 'teste' podem ser definidos aqui")
        out["papel"] = d["papel"]
    return out


def _segredo(v, campo: str) -> str | None:
    """None = nao mexer; '' = limpar; texto = gravar."""
    if v is None:
        return None
    v = str(v)
    if "\n" in v or "\r" in v:
        raise ErroConfig(f"{campo}: nao pode ter quebra de linha")
    return v.strip() if campo != "senha" else v


# ---------------------------------------------------------------- .env
def _env_valor(v: str) -> str:
    if _SEGURO_NO_ENV.match(v):
        return v
    return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"


def _env_gravar(pares: dict[str, str]) -> None:
    """Atualiza/insere NOME=valor preservando comentarios e a ordem. Escrita atomica.

    Sem arquivo .bak ao lado: o .env tem segredos e so ele esta no .gitignore - uma copia
    com outro nome iria parar no repositorio.
    """
    linhas = ARQ_ENV.read_text(encoding="utf-8").splitlines() if ARQ_ENV.exists() else []
    pendentes = dict(pares)
    for i, ln in enumerate(linhas):
        m = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=", ln)
        if m and m.group(1) in pendentes:
            linhas[i] = f"{m.group(1)}={_env_valor(pendentes.pop(m.group(1)))}"
    for nome, val in pendentes.items():
        linhas.append(f"{nome}={_env_valor(val)}")
    tmp = ARQ_ENV.with_suffix(".tmp")
    tmp.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    os.replace(tmp, ARQ_ENV)
    for nome, val in pares.items():  # vale ja' neste processo
        os.environ[nome] = val


def _tenants_gravar(novo_tenants: dict) -> None:
    cfg = json.loads(ARQ_TENANTS.read_text(encoding="utf-8"))
    cfg["tenants"] = novo_tenants
    tmp = ARQ_TENANTS.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, ARQ_TENANTS)


# ---------------------------------------------------------------- leitura
def _visao(key: str) -> dict:
    t = config.TENANTS[key]
    ok, motivo = config.tenant_ok(key)
    return {
        "chave": key,
        "papel": t.get("papel"),
        "descricao": t.get("descricao", ""),
        "slug": t.get("slug", ""),
        "api_base": config.api_base(key),
        "spa_origin": config.spa_origin(key),
        "link_login": f"{config.spa_origin(key)}/login/{t.get('slug', '')}",
        "usuario": config.user(key) or "",
        "tem_senha": bool(config.password(key)),
        "tem_token": bool(config.token(key)),
        "plugavel": ok,
        "motivo": None if ok else motivo,
        "e_destino": key == config.DESTINO,
        "editavel_papel": key != config.DESTINO,
        # LIBERADO para receber import? E' a trava de escrita por ambiente (config.aceita_destino)
        "aceita_destino": config.aceita_destino(key),
    }


def listar() -> list[dict]:
    return [_visao(k) for k in config.TENANTS]


# ---------------------------------------------------------------- escrita
def _aplicar_em_memoria(key: str, entrada: dict) -> None:
    config.TENANTS[key] = entrada
    nextt_api._TOKEN_CACHE.pop(key, None)  # token antigo era de outro endereco/usuario


def salvar(key: str, dados: dict) -> dict:
    """Edita um ambiente existente. Campos ausentes ficam como estao."""
    with _LOCK:
        if key not in config.TENANTS:
            raise ErroConfig(f"ambiente '{key}' nao existe")
        v = _validar(dados, parcial=True)
        if "papel" in v and key == config.DESTINO:
            raise ErroConfig("o papel do ambiente de destino nao se troca por aqui")
        usuario = _segredo(dados.get("usuario"), "usuario")
        senha = _segredo(dados.get("senha"), "senha")
        token = _segredo(dados.get("token"), "token")
        if dados.get("limpar_token"):
            token = ""
        if token and token.lower().startswith("bearer "):
            token = token[7:].strip()
        if senha == "":
            senha = None  # campo de senha em branco = "manter a atual", nunca "apagar"

        entrada = {**config.TENANTS[key], **v}
        if dados.get("aceita_destino") is not None:
            liberar = bool(dados["aceita_destino"])
            if key == config.DESTINO and not liberar:
                raise ErroConfig("o destino padrao nao pode deixar de receber import por aqui")
            entrada["aceita_destino"] = liberar
        sufixo = key.upper()
        env = {}
        if usuario is not None:
            env[f"NEXTT_USER_{sufixo}"] = usuario
        if senha is not None:
            env[f"NEXTT_PASS_{sufixo}"] = senha
        if token is not None:
            env[f"NEXTT_TOKEN_{sufixo}"] = token

        novo_tenants = {**config.TENANTS, key: entrada}
        _tenants_gravar(novo_tenants)      # grava ANTES de mexer na memoria:
        if env:                            # falha de disco nao deixa meio-estado
            _env_gravar(env)
        _aplicar_em_memoria(key, entrada)
        return _visao(key)


def criar(chave: str, dados: dict) -> dict:
    """Cadastra um ambiente novo (origem ou teste)."""
    with _LOCK:
        chave = (chave or "").strip().lower()
        if not _RE_CHAVE.match(chave):
            raise ErroConfig("nome interno: 2 a 32 caracteres, so letras minusculas, "
                             "numeros e sublinhado (ex.: sindicato_x)")
        if chave in config.TENANTS:
            raise ErroConfig(f"ja existe um ambiente '{chave}'")
        v = _validar({**dados, "papel": dados.get("papel") or "origem"})
        usuario = _segredo(dados.get("usuario"), "usuario") or ""
        senha = _segredo(dados.get("senha"), "senha") or ""
        entrada = {"slug": v["slug"], "papel": v["papel"],
                   "descricao": v.get("descricao") or chave,
                   "api_base": v["api_base"], "spa_origin": v["spa_origin"],
                   "aceita_destino": bool(dados.get("aceita_destino"))}
        novo_tenants = {**config.TENANTS, chave: entrada}
        _tenants_gravar(novo_tenants)
        sufixo = chave.upper()
        _env_gravar({f"NEXTT_USER_{sufixo}": usuario, f"NEXTT_PASS_{sufixo}": senha,
                     f"NEXTT_TOKEN_{sufixo}": ""})
        _aplicar_em_memoria(chave, entrada)
        return _visao(chave)


# ---------------------------------------------------------------- teste
_DICAS = (
    ("inativo", "O servidor respondeu que esse ambiente esta INATIVO. Nao e' senha errada: "
                "a conta/assinatura desse endereco esta desativada ou o endereco mudou. "
                "Confira o endereco do escritorio (campos acima) ou fale com o suporte."),
    ("senha", "Usuario ou senha nao conferem para esse escritorio."),
    ("invalid", "Usuario ou senha nao conferem para esse escritorio."),
    ("incorret", "Usuario ou senha nao conferem para esse escritorio."),
)


def _dica(msg: str) -> str | None:
    m = (msg or "").lower()
    for chave, texto in _DICAS:
        if chave in m:
            return texto
    return None


def testar(key: str, rascunho: dict | None = None) -> dict:
    """Tenta entrar com o que esta no formulario (gravado ou nao) e le o acervo.

    Nao grava nada e nao usa o cache de token: o resultado reflete SO o que foi digitado.
    Campo em branco no rascunho cai para o valor gravado (senha em branco = a atual).
    """
    r = dict(rascunho or {})
    atual = config.TENANTS.get(key, {})
    try:
        v = _validar({
            "slug": r.get("slug") or atual.get("slug"),
            "api_base": r.get("api_base") or (config.api_base(key) if atual else ""),
            "spa_origin": r.get("spa_origin") or (config.spa_origin(key) if atual else ""),
        })
    except ErroConfig as e:
        return {"ok": False, "etapa": "formulario", "mensagem": str(e), "dica": None}

    usuario = (r.get("usuario") or "").strip() or (config.user(key) or "")
    senha = r.get("senha") or (config.password(key) or "")
    token = (r.get("token") or "").strip() or (config.token(key) or "")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()

    cli = NexttClient(key if atual else "_teste", token=token or None, timeout=25,
                      ajustes={**v, "usuario": usuario, "senha": senha})
    saida = {"ok": False, "etapa": None, "mensagem": "", "dica": None,
             "slug": v["slug"], "api_base": v["api_base"]}

    if usuario and senha:
        cli.token = None
        cli.s.headers.pop("Authorization", None)
        tok = cli.login(force=True)
        if not tok:
            saida.update(etapa="login", mensagem=cli.motivo_login or
                         "login nao retornou token (o endpoint de login pode ter mudado)")
            saida["dica"] = _dica(saida["mensagem"])
            return saida
    elif not token:
        saida.update(etapa="formulario",
                     mensagem="informe usuario e senha (ou um token) para testar")
        return saida

    try:
        sessao = cli._req("GET", f"/api/Auth/ValidaLogin/{v['slug']}")
    except Exception as e:  # NexttError, rede, JSON invalido
        saida.update(etapa="sessao", mensagem=str(e)[:300])
        saida["dica"] = _dica(saida["mensagem"])
        return saida
    if sessao is not True:
        saida.update(etapa="sessao", mensagem="o servidor aceitou o login mas nao validou a sessao "
                                              "para este escritorio (slug errado?)")
        return saida

    try:
        total = cli.listar_processos(start=0, length=1).get("recordsTotal")
    except Exception as e:
        saida.update(etapa="leitura", mensagem=str(e)[:300])
        return saida
    saida.update(ok=True, etapa="leitura", total_processos=total,
                 mensagem=f"Entrou e leu o acervo: {total} processos.")
    return saida

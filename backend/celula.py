# -*- coding: utf-8 -*-
"""T2 (04/12/2026): o Transpositor dentro da célula do escritório no servidor (rrhub), atrás do porteiro.

Na célula (TRANSP_CELULA=1) ninguém chega aqui sem passar pelo porteiro: o proxy apaga os cabeçalhos X-Hub-* que
vierem de fora, pergunta ao porteiro e só então encaminha, com o login e o perfil da pessoa NESTE sistema. O contêiner
não publica porta (provas de isolamento da F2). Mesmo desenho da Mesa Trabalhista (mesa/celula.py) e do Viagens.

Gravar no NEXTT não se desfaz. Por isso a trava fica nas FUNÇÕES que gravam (nextt_api: ficha, anexo, importação;
pontas._escritor: criar/atualizar processo e atividade; criacao_pasta: pasta no ARQUIVO VIRTUAL), e não numa lista de
rotas: um caminho novo que chegue a elas também passa pela trava. Quem grava: os perfis de TRANSP_GRAVAR_PERFIS
(padrão "gestor,admin") e os logins de TRANSP_GRAVAR_LOGINS (vazio por padrão) — decisão D-T2 do plano.

Fora de pedido (thread de fundo, script) não há pessoa no contexto e a trava deixa passar: as threads do servidor
nascem de rotas, que já passaram por aqui. Fora da célula (a 8770 do escritório) nada aqui vale: tudo como antes.
"""
from __future__ import annotations

import json
import os
import re
import threading
from contextvars import ContextVar
from datetime import datetime

ATIVA = os.environ.get("TRANSP_CELULA", "").strip() == "1"
LIVRES = ("/api/saude",)                                  # só a saúde do contêiner passa sem pessoa
_RE_LOGIN = re.compile(r"^[a-z0-9][a-z0-9._@-]{2,79}$")


def _lista(nome: str, padrao: str = "") -> set[str]:
    return {x.strip().lower() for x in (os.environ.get(nome, padrao) or "").split(",") if x.strip()}


PERFIS_GRAVAM = _lista("TRANSP_GRAVAR_PERFIS", "gestor,admin")
LOGINS_GRAVAM = _lista("TRANSP_GRAVAR_LOGINS")
# D-T4: o canal (Telegram/WhatsApp) só lê mensagens na célula com TRANSP_CANAL=1 (um leitor por bot)
CANAL_LIGADO = os.environ.get("TRANSP_CANAL", "").strip() == "1"

_pessoa: ContextVar[dict | None] = ContextVar("transp_pessoa", default=None)
_trava_registro = threading.Lock()


class SemPermissao(Exception):
    """Pessoa da célula sem permissão de gravar no NEXTT (vira 403)."""


def pessoa_dos_cabecalhos(cab) -> dict | None:
    """{login, perfil, grava} a partir do que o porteiro mandou; None sem porteiro ou com login malformado."""
    login = (cab.get("x-hub-login") or "").strip().lower()
    if not _RE_LOGIN.match(login):
        return None
    perfil = (cab.get("x-hub-perfil") or "").strip().lower()
    return {"login": login, "perfil": perfil or "operador",
            "grava": perfil in PERFIS_GRAVAM or login in LOGINS_GRAVAM}


def entrar(pessoa: dict | None):
    return _pessoa.set(pessoa)


def sair(ficha) -> None:
    _pessoa.reset(ficha)


def pessoa_atual() -> dict | None:
    return _pessoa.get()


def exigir_gravacao(o_que: str) -> None:
    """Chamada no começo de toda função que grava no NEXTT ou no ARQUIVO VIRTUAL."""
    if not ATIVA:
        return
    p = _pessoa.get()
    if p is not None and not p.get("grava"):
        raise SemPermissao(f"Sem permissão para {o_que}: nesta célula só grava no NEXTT quem é "
                           f"{' ou '.join(sorted(PERFIS_GRAVAM)) or 'autorizado'} (você entrou como {p['perfil']}).")


def registrar(caminho_arquivo, pessoa: dict | None, metodo: str, caminho: str, status: int) -> None:
    """Quem fez o quê (P4): um registro por pedido que muda algo (POST/PUT/DELETE), sem corpo nem dado de cliente."""
    linha = {"quando": datetime.now().isoformat(timespec="seconds"), "login": (pessoa or {}).get("login"),
             "perfil": (pessoa or {}).get("perfil"), "metodo": metodo, "caminho": caminho[:200], "status": status}
    try:
        with _trava_registro, open(caminho_arquivo, "a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")
    except OSError:
        pass                                                # P3: registro quebrado não derruba o pedido

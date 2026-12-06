# -*- coding: utf-8 -*-
"""backend/depara_ids.py - termo de uma instalacao -> ID da outra, por rota.

ENTRADA : rota (origem__destino), dimensao, termo como a ORIGEM o escreve
PROCESSO: decisao humana -> casamento exato no catalogo do destino -> pendencia
          com sugestoes (parecido + o mapa textual que ja existe, invertido)
SAIDA   : {id, texto, como, pendente, sugestoes} e, quando pendente, a pendencia
          registrada para a tela listar sem replanejar
TELEMETRIA: decisoes por metodo, pendencias por dimensao
FALLBACK (P3): catalogo do destino indisponivel -> pendente com o aviso; nunca chuta
IDEMPOTENTE: decidir o mesmo termo duas vezes sobrescreve a mesma chave; o casamento
             exato e' gravado uma vez e depois lido do arquivo

POR QUE ID, E NAO TEXTO

O import por planilha (vocabulario.py / decisoes.py) fala em TEXTO: o NEXTT casa o
nome e cria o que nao casa. A criacao pela API fala em ID: 'situacao' e' um inteiro,
e o inteiro 7 e' 'EM MESA' numa instalacao e 'ARQUIVO' na outra. Mandar texto da'
400 sem explicacao; mandar o id da instalacao errada da' 200 com o dado errado - e
o segundo e' pior. Por isso o de-para daqui guarda o ID do destino, e o texto so
para a pessoa ler.

POR QUE 'EXATO' TAMBEM E' GRAVADO

Casar por texto e' probabilistico; o par gravado e' deterministico (a mesma licao
de pares.py). Se alguem renomear 'RECLAMACAO TRABALHISTA' no destino amanha, o id
continua o mesmo e o de-para continua certo - enquanto um casamento refeito a cada
plano passaria a falhar em silencio.
"""
from __future__ import annotations

import difflib
import json
import os
import time
from pathlib import Path

import catalogo
import config
import vinculo

ACOES = ("mapear", "em_branco")
COMOS = ("humano", "exato", "curado")
_PENDENTES_DIR = config.DATA_DIR / "vocabulario"


def rota(origem_tenant: str, destino_tenant: str) -> str:
    return "%s__%s" % (origem_tenant, destino_tenant)


def _arq(rota_: str) -> Path:
    return config.CONFIG_DIR / ("depara_ids_%s.json" % rota_)


def _arq_pend(rota_: str) -> Path:
    return _PENDENTES_DIR / ("pendentes_%s.json" % rota_)


def _chave(dim: str, termo) -> str:
    return "%s::%s" % (dim, vinculo.norm(termo))


def _load(p: Path) -> dict:
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(p: Path, data: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


# ------------------------------------------------------------------ decisoes
def listar(rota_: str) -> list[dict]:
    return sorted(_load(_arq(rota_)).values(),
                  key=lambda d: (d.get("dimensao", ""), vinculo.norm(d.get("termo"))))


def decidir(rota_: str, dim: str, termo: str, acao: str = "mapear",
            id_destino=None, texto_destino: str = "", quem: str = "humano",
            nota: str = "", como: str = "humano") -> dict:
    if dim not in catalogo.DIMENSOES:
        raise ValueError("dimensao desconhecida: %s" % dim)
    if not (termo or "").strip():
        raise ValueError("termo vazio")
    if acao not in ACOES:
        raise ValueError("acao tem que ser uma de: %s" % ", ".join(ACOES))
    if como not in COMOS:
        raise ValueError("como tem que ser um de: %s" % ", ".join(COMOS))
    if acao == "mapear" and (id_destino is None or str(id_destino).strip() == ""):
        raise ValueError("acao 'mapear' exige id_destino")
    if acao == "em_branco" and catalogo.DIMENSOES[dim]["obrigatoria"]:
        raise ValueError("'%s' e' obrigatoria na criacao - nao pode ficar em branco" % dim)
    data = _load(_arq(rota_))
    reg = {"dimensao": dim, "termo": (termo or "").strip(), "acao": acao,
           "id_destino": str(id_destino).strip() if acao == "mapear" else None,
           "texto_destino": (texto_destino or "").strip() if acao == "mapear" else "",
           "como": como, "quem": quem, "nota": (nota or "")[:200],
           "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
    data[_chave(dim, termo)] = reg
    _save(_arq(rota_), data)
    _fechar_pendente(rota_, dim, termo)
    return reg


def remover(rota_: str, dim: str, termo: str) -> bool:
    data = _load(_arq(rota_))
    k = _chave(dim, termo)
    if k in data:
        del data[k]
        _save(_arq(rota_), data)
        return True
    return False


# ----------------------------------------------------------------- pendentes
def pendentes(rota_: str) -> list[dict]:
    return sorted(_load(_arq_pend(rota_)).values(),
                  key=lambda d: (d.get("dimensao", ""), vinculo.norm(d.get("termo"))))


def _abrir_pendente(rota_: str, dim: str, termo: str, id_origem, sugestoes: list,
                    aviso: str = "") -> None:
    data = _load(_arq_pend(rota_))
    k = _chave(dim, termo)
    reg = data.get(k) or {"dimensao": dim, "termo": termo, "n": 0, "ids_origem": []}
    reg["n"] = int(reg.get("n", 0)) + 1
    ids = list(reg.get("ids_origem") or [])
    if id_origem is not None and str(id_origem) not in ids:
        ids.append(str(id_origem))
    reg["ids_origem"] = ids[-30:]
    reg["sugestoes"] = sugestoes
    reg["aviso"] = aviso
    reg["visto_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
    data[k] = reg
    _save(_arq_pend(rota_), data)


def _fechar_pendente(rota_: str, dim: str, termo: str) -> None:
    data = _load(_arq_pend(rota_))
    if _chave(dim, termo) in data:
        del data[_chave(dim, termo)]
        _save(_arq_pend(rota_), data)


# ----------------------------------------------------------------- sugestoes
def _mapas_textuais() -> list[tuple[str, str, str]]:
    """(dimensao, termo_sindicato, texto_rrodrigues) do vocabulario_map.json e do
    ledger de decisoes - o conhecimento que ja existe sobre este vocabulario, na
    direcao sindicato -> rrodrigues. Aqui ele e' usado nas DUAS direcoes."""
    out = []
    try:
        m = json.loads((config.CONFIG_DIR / "vocabulario_map.json").read_text(encoding="utf-8"))
        for dim, mapa in m.items():
            if dim.startswith("_") or not isinstance(mapa, dict):
                continue
            for k, v in mapa.items():
                if not k.startswith("_") and isinstance(v, str) and v:
                    out.append((dim, k, v))
    except Exception:
        pass
    try:
        import decisoes
        for d in decisoes.listar():
            if d.get("acao") == "mapear" and d.get("destino"):
                out.append((d["dimensao"], d["termo"], d["destino"]))
    except Exception:
        pass
    return out


def _sugerir(origem_tenant: str, destino_tenant: str, dim: str, termo: str,
             itens: list[dict], maximo: int = 6) -> list[dict]:
    """Parecidos no catalogo do destino, com a origem de cada palpite.

    fonte 'mapa': o mapa textual que o import por planilha ja usa, aplicado na
    direcao certa (direto quando o destino e' o rrodrigues; invertido quando a
    origem e'). Vem primeiro porque foi conferido por gente.
    fonte 'parecido': difflib sobre o texto normalizado. Vem depois, e nunca
    decide sozinho.
    """
    alvo = vinculo.norm(termo)
    por_norm: dict[str, dict] = {}
    for x in itens:
        por_norm.setdefault(vinculo.norm(x["text"]), x)
    sug: list[dict] = []
    vistos: set[str] = set()

    for mdim, t_sind, t_rr in _mapas_textuais():
        if mdim != dim:
            continue
        cand = None
        if destino_tenant == config.DESTINO and vinculo.norm(t_sind) == alvo:
            cand = por_norm.get(vinculo.norm(t_rr))
        elif origem_tenant == config.DESTINO and vinculo.norm(t_rr) == alvo:
            cand = por_norm.get(vinculo.norm(t_sind))
        if cand and cand["id"] not in vistos:
            vistos.add(cand["id"])
            sug.append({"id": cand["id"], "text": cand["text"], "fonte": "mapa", "ratio": 1.0})

    pontuados = []
    for n, x in por_norm.items():
        if x["id"] in vistos:
            continue
        r = difflib.SequenceMatcher(None, alvo, n).ratio()
        if alvo and (alvo in n or n in alvo):
            r = max(r, 0.8)
        # 0.55 e nao 0.5: com 0.5 'JAGUARUANA/CE' sugeria 'CAUCAIA - CE' so pelo
        # sufixo '/CE' comum a toda comarca do estado (medido 2026-09-22)
        if r >= 0.55:
            pontuados.append((r, x))
    pontuados.sort(key=lambda p: -p[0])
    for r, x in pontuados[: max(0, maximo - len(sug))]:
        sug.append({"id": x["id"], "text": x["text"], "fonte": "parecido", "ratio": round(r, 2)})
    return sug


# ------------------------------------------------------------------ traduzir
def traduzir(origem_tenant: str, destino_tenant: str, dim: str, termo,
             id_origem=None, registrar_pendencia: bool = True) -> dict:
    """termo da origem -> id do destino, ou pendencia com sugestoes."""
    rota_ = rota(origem_tenant, destino_tenant)
    # o NEXTT as vezes manda {id, descricao} em vez de texto (vocabulario._coerce)
    if isinstance(termo, dict):
        termo = termo.get("descricao") or termo.get("text") or termo.get("nome") or ""
    termo_s = (str(termo) if termo is not None else "").strip()
    base = {"dimensao": dim, "termo": termo_s, "rota": rota_}
    if not termo_s:
        return {**base, "pendente": False, "acao": "vazio", "id": None, "texto": "", "como": ""}

    # 1) decisao (humana, curada, ou o exato ja gravado)
    reg = _load(_arq(rota_)).get(_chave(dim, termo_s))
    if reg:
        return {**base, "pendente": False, "acao": reg["acao"], "id": reg.get("id_destino"),
                "texto": reg.get("texto_destino", ""), "como": reg.get("como"),
                "quem": reg.get("quem"), "quando": reg.get("quando")}

    # 2) exato no destino, AO VIVO (1 requisicao; depois fica gravado e nao volta aqui)
    try:
        exato = catalogo.por_texto(destino_tenant, dim, termo_s)
    except Exception as e:
        # P3: nao consegui olhar != nao ha'. Pendencia com o aviso, nada gravado.
        aviso = "catalogo de '%s' em %s indisponivel: %s" % (dim, destino_tenant, str(e)[:100])
        if registrar_pendencia:
            _abrir_pendente(rota_, dim, termo_s, id_origem, [], aviso)
        return {**base, "pendente": True, "acao": None, "id": None, "texto": "", "como": "",
                "aviso": aviso, "sugestoes": []}
    if exato:
        decidir(rota_, dim, termo_s, "mapear", exato["id"], exato["text"],
                quem="catalogo", nota="texto identico no destino", como="exato")
        return {**base, "pendente": False, "acao": "mapear", "id": exato["id"],
                "texto": exato["text"], "como": "exato"}

    # 3) pendencia com sugestoes (da lista em cache - palpite, nunca decisao)
    cat = catalogo.carregar(destino_tenant, dim)
    sug = _sugerir(origem_tenant, destino_tenant, dim, termo_s, cat.get("itens") or [])
    aviso = cat.get("aviso") or ""
    if cat.get("erro") and not cat.get("itens"):
        aviso = "sem lista para sugerir (%s) - busque pelo seletor" % cat["erro"][:80]
    if registrar_pendencia:
        _abrir_pendente(rota_, dim, termo_s, id_origem, sug, aviso)
    return {**base, "pendente": True, "acao": None, "id": None, "texto": "", "como": "",
            "sugestoes": sug, "aviso": aviso}


def resumo(rota_: str) -> dict:
    por_como: dict[str, int] = {}
    por_dim: dict[str, int] = {}
    for d in _load(_arq(rota_)).values():
        por_como[d.get("como", "?")] = por_como.get(d.get("como", "?"), 0) + 1
        por_dim[d.get("dimensao", "?")] = por_dim.get(d.get("dimensao", "?"), 0) + 1
    pend: dict[str, int] = {}
    for d in _load(_arq_pend(rota_)).values():
        pend[d.get("dimensao", "?")] = pend.get(d.get("dimensao", "?"), 0) + 1
    return {"rota": rota_, "decisoes": sum(por_como.values()), "por_como": por_como,
            "por_dimensao": por_dim, "pendentes": sum(pend.values()),
            "pendentes_por_dimensao": pend}

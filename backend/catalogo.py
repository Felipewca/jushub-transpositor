# -*- coding: utf-8 -*-
"""backend/catalogo.py - o vocabulario de uma instalacao NEXTT, por id.

ENTRADA : tenant + dimensao (situacao, tipo_acao, unidade, etapa, comarca, vara,
          tribunal, local_fisico, qualificacao, colaborador, advogado)
PROCESSO: le o Select2 da dimensao; se o NEXTT cortou em 100, varre por letra
          (e por par de letras onde uma letra tambem corta)
SAIDA   : [{id, text}] em cache no disco (data/vocabulario/), por 24 h
TELEMETRIA: n itens, varrido?, completo?, quando, segundos, erro
FALLBACK (P3): dimensao que falha devolve o cache antigo (avisando) ou itens=[]
               com o erro - a traducao vira pendencia, nunca adivinha
IDEMPOTENTE: recarregar sobrescreve o cache; nada alem do cache e' escrito

O CORTE EM 100 (medido 2026-09-22, rrodrigues)

    term=''   tipo_acao  101 itens   varrendo por letra: 251
              etapa     102          171
              tribunal  101          135

O Select2 com termo vazio devolve os 100 primeiros e nao avisa. Um catalogo lido
assim casaria 'exato' com o que coube na primeira pagina e mandaria o resto para a
pendencia como se nao existisse la' - metade do vocabulario invisivel, sem sintoma.

DUAS PERGUNTAS, DOIS CAMINHOS (medido 2026-09-22)

  "este termo existe la'?"     -> CONSULTA AO VIVO pelo proprio termo (1 requisicao).
                                  Completa por construcao: a busca e' por trecho, e
                                  nenhum termo real tem 100 vizinhos que o contenham.
  "o que ha' parecido la'?"    -> a LISTA varrida por letra (36 requisicoes, ~12 s por
                                  dimensao grande, uma vez por dia). Pode faltar item
                                  (uma letra que corta em 100 esconde o que so ela
                                  acharia) - e nao importa: sugestao e' palpite, e o
                                  exato nunca depende dela.

A primeira versao varria tambem por PAR de letras quando uma letra cortava: 140 s por
dimensao no rrodrigues e 'incompleto' em tres delas - porque 'de' e 'do' aparecem em
quase todo termo, e cortar em 100 num par assim nao diz nada sobre item faltando.
"""
from __future__ import annotations

import json
import string
import time
from pathlib import Path

import config
import vinculo

DIR = config.DATA_DIR / "vocabulario"
TTL = 24 * 3600
CORTE = 100                 # a partir daqui o Select2 esta' truncando

# dimensao -> como ler, onde vai no PUT do processo, se e' lista, se a criacao exige
DIMENSOES = {
    "tipo_acao":    {"ep": "/api/ProcessoTipoAcao/Select2/{s}", "put": "tipoAcao",
                     "lista": False, "obrigatoria": True, "rotulo": "tipo de acao"},
    "situacao":     {"ep": "/api/ProcessoSituacao/Select2/{s}", "put": "situacao",
                     "lista": False, "obrigatoria": True, "rotulo": "situacao"},
    "unidade":      {"ep": "/api/Unidade/Select2/{s}", "put": "idUnidade",
                     "lista": True, "obrigatoria": True, "rotulo": "unidade"},
    "etapa":        {"ep": "/api/ProcessoFaseProcessual/Select2/{s}", "put": "processoFaseProcessual",
                     "lista": False, "obrigatoria": True, "rotulo": "etapa"},
    "qualificacao": {"ep": "/api/ProcessoQualificacaoPartes/Select2/{s}/Selecione",
                     "put": "idProcessoQualificacaoPartes",
                     "lista": False, "obrigatoria": True, "rotulo": "qualificacao"},
    "comarca":      {"ep": "/api/ProcessoComarca/Select2/{s}", "put": "processoComarca",
                     "lista": False, "obrigatoria": False, "rotulo": "comarca"},
    "vara":         {"ep": "/api/ProcessoVara/Select2/{s}", "put": "processoVara",
                     "lista": False, "obrigatoria": False, "rotulo": "vara"},
    "tribunal":     {"ep": "/api/ProcessoTribunal/Select2/{s}", "put": "processoTribunal",
                     "lista": False, "obrigatoria": False, "rotulo": "tribunal"},
    "local_fisico": {"ep": "/api/ProcessoLocalFisico/Select2/{s}", "put": "processoLocal",
                     "lista": False, "obrigatoria": False, "rotulo": "local fisico"},
    "colaborador":  {"ep": "/api/Pessoa/ColaboradorAdvogadoSelect2NotServeside/{s}",
                     "put": "colaborador",
                     "lista": False, "obrigatoria": False, "rotulo": "colaborador"},
    # advogado NAO vem de Select2: o AdvogadoSelect2Detail responde 400 no SEEACONCE
    # (exige um 'id'). O Datatable de pessoas com idTipoPessoa=4 funciona nos dois.
    "advogado":     {"ep": None, "put": "advogados",
                     "lista": True, "obrigatoria": False, "rotulo": "advogado"},
}

_PLACEHOLDER_IDS = ("0", "-1", "", "None")


def _arq(tenant: str, dim: str) -> Path:
    return DIR / ("catalogo_%s_%s.json" % (tenant, dim))


def _ler_cache(tenant: str, dim: str) -> dict | None:
    p = _arq(tenant, dim)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _select2(cli, ep: str, term: str = "") -> list[dict]:
    d = cli._req("GET", ep.format(s=cli.slug), params={"term": term, "page": 1})
    res = d.get("results") if isinstance(d, dict) else d
    out = []
    for r in (res or []):
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") if r.get("id") is not None else "")
        txt = (r.get("text") or r.get("nome") or r.get("razaoSocial") or "").strip()
        if rid in _PLACEHOLDER_IDS or not txt:
            continue
        out.append({"id": rid, "text": txt})
    return out


def _varrer(cli, ep: str) -> tuple[dict[str, str], bool]:
    """{id: text} varrendo por letra e digito. Devolve (itens, completo) - completo
    e' False quando alguma letra cortou em 100: pode haver item que so ela acharia."""
    uniao: dict[str, str] = {}
    completo = True
    for a in string.ascii_lowercase + string.digits:
        r = _select2(cli, ep, a)
        for x in r:
            uniao[x["id"]] = x["text"]
        if len(r) >= CORTE:
            completo = False
        time.sleep(0.03)
    return uniao, completo


def _cli(tenant: str):
    from nextt_api import NexttClient
    cli = NexttClient(tenant, timeout=60)
    cli.ensure_auth()
    return cli


def consultar(tenant: str, dim: str, termo: str) -> list[dict]:
    """Busca AO VIVO pelo termo - e' o que a tela do NEXTT faz. Cai para a lista em
    cache se a ponta nao responder (avisando por excecao so quando nem cache ha')."""
    if dim not in DIMENSOES:
        raise ValueError("dimensao desconhecida: %s" % dim)
    ep = DIMENSOES[dim]["ep"]
    if ep is None:
        # advogados nao tem Select2 confiavel: filtra a lista (completa, vem do Datatable)
        qn = vinculo.norm(termo)
        return [x for x in carregar(tenant, dim).get("itens") or [] if qn in vinculo.norm(x["text"])]
    try:
        return _select2(_cli(tenant), ep, termo)
    except Exception as e:
        cache = _ler_cache(tenant, dim)
        if cache and cache.get("itens"):
            qn = vinculo.norm(termo)
            return [x for x in cache["itens"] if qn in vinculo.norm(x["text"])]
        raise RuntimeError("catalogo de '%s' em %s indisponivel: %s" % (dim, tenant, str(e)[:120]))


def _advogados(cli) -> list[dict]:
    out = []
    for r in cli.iter_pessoas(4):
        rid = str(r.get("id") or "")
        txt = (r.get("razaoSocial") or r.get("nome") or "").strip()
        if rid and txt:
            out.append({"id": rid, "text": txt})
    return out


def carregar(tenant: str, dim: str, forcar: bool = False) -> dict:
    """Catalogo de uma dimensao: {itens, n, varrido, completo, quando, segundos, erro, aviso}."""
    if dim not in DIMENSOES:
        raise ValueError("dimensao desconhecida: %s (validas: %s)" % (dim, ", ".join(DIMENSOES)))
    cache = _ler_cache(tenant, dim)
    if cache and not forcar and (time.time() - float(cache.get("epoch") or 0)) < TTL \
            and not cache.get("erro"):
        return cache
    t0 = time.monotonic()
    rec = {"tenant": tenant, "dimensao": dim, "itens": [], "varrido": False,
           "completo": True, "quando": time.strftime("%Y-%m-%d %H:%M:%S"),
           "epoch": time.time(), "erro": "", "aviso": ""}
    try:
        cli = _cli(tenant)
        ep = DIMENSOES[dim]["ep"]
        if ep is None:
            rec["itens"] = _advogados(cli)
        else:
            base = _select2(cli, ep, "")
            if len(base) >= CORTE:
                uniao, completo = _varrer(cli, ep)
                for x in base:
                    uniao.setdefault(x["id"], x["text"])
                rec["itens"] = [{"id": k, "text": v} for k, v in uniao.items()]
                rec["varrido"] = True
                rec["completo"] = completo
                if not completo:
                    rec["aviso"] = ("alguma letra cortou em %d: a lista serve para sugestao; "
                                    "o casamento exato consulta ao vivo" % CORTE)
            else:
                rec["itens"] = base
        rec["itens"].sort(key=lambda x: vinculo.norm(x["text"]))
    except Exception as e:
        rec["erro"] = str(e)[:200]
        if cache and cache.get("itens"):
            # P3: cache antigo com aviso vale mais que lista vazia sem aviso
            cache = dict(cache)
            cache["aviso"] = "nao consegui atualizar (%s); usando cache de %s" % (
                rec["erro"][:80], cache.get("quando"))
            return cache
    rec["n"] = len(rec["itens"])
    rec["segundos"] = round(time.monotonic() - t0, 1)
    if not rec["erro"]:
        DIR.mkdir(parents=True, exist_ok=True)
        _arq(tenant, dim).write_text(json.dumps(rec, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    return rec


def todos(tenant: str, forcar: bool = False) -> dict:
    """Todas as dimensoes; devolve so a telemetria de cada uma (sem os itens)."""
    out = {}
    for dim in DIMENSOES:
        r = carregar(tenant, dim, forcar=forcar)
        out[dim] = {k: r.get(k) for k in ("n", "varrido", "completo", "quando",
                                         "segundos", "erro", "aviso")}
        out[dim]["n"] = len(r.get("itens") or [])
    return out


def estado(tenant: str) -> dict:
    """So o que esta' em cache, sem ler o NEXTT (para a tela abrir rapido)."""
    out = {}
    for dim in DIMENSOES:
        c = _ler_cache(tenant, dim)
        if c:
            out[dim] = {"n": len(c.get("itens") or []), "quando": c.get("quando"),
                        "completo": c.get("completo", True), "varrido": c.get("varrido"),
                        "idade_h": round((time.time() - float(c.get("epoch") or 0)) / 3600, 1),
                        "erro": c.get("erro", "")}
        else:
            out[dim] = {"n": 0, "quando": None, "completo": None, "idade_h": None,
                        "erro": "sem cache - carregue o catalogo"}
    return out


def por_texto(tenant: str, dim: str, texto) -> dict | None:
    """Item cujo texto normalizado e' IGUAL ao texto dado, consultando AO VIVO.
    None se nao ha' - e None tambem quando ha' MAIS de um (dois itens com o mesmo
    nome normalizado nao sao 'exato', sao ambiguidade para a pessoa). Levanta se a
    ponta nao responde e nao ha' cache: 'nao consegui olhar' nao pode virar 'nao ha''."""
    alvo = vinculo.norm(texto)
    if not alvo:
        return None
    # o Select2 casa por trecho: mandar o termo inteiro devolve ele e os vizinhos
    # que o contem; sem acento, porque a busca do NEXTT e' por texto cru e o termo
    # da origem pode vir acentuado diferente do destino
    termo_busca = str(texto).strip()
    import unicodedata
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", termo_busca)
                         if not unicodedata.combining(c))
    # tipo de acao: o texto do Select2 e' 'NOME / CATEGORIA', mas a busca do NEXTT
    # e' pelo NOME - mandar o texto composto pode nao achar. Tenta o nome sozinho.
    nome, sep, _ = termo_busca.rpartition(" / ")
    tentativas = [termo_busca]
    if sem_acento != termo_busca:
        tentativas.append(sem_acento)
    if sep and nome.strip():
        tentativas.append(nome.strip())
    iguais: list[dict] = []
    for t in tentativas:
        iguais = [x for x in consultar(tenant, dim, t) if vinculo.norm(x["text"]) == alvo]
        if iguais:
            break
    return iguais[0] if len(iguais) == 1 else None


def buscar(tenant: str, dim: str, q: str, limite: int = 30) -> list[dict]:
    """Itens cujo texto contem q. Com q: ao vivo (o que a tela do NEXTT faz); sem q:
    o comeco da lista em cache. Para o seletor da tela."""
    qn = vinculo.norm(q)
    if not qn:
        return (carregar(tenant, dim).get("itens") or [])[:limite]
    try:
        vivos = consultar(tenant, dim, str(q).strip())
    except RuntimeError:
        vivos = []
    return [x for x in vivos if qn in vinculo.norm(x["text"])][:limite] or \
        [x for x in carregar(tenant, dim).get("itens") or [] if qn in vinculo.norm(x["text"])][:limite]


def por_id(tenant: str, dim: str, id_) -> dict | None:
    sid = str(id_)
    for x in carregar(tenant, dim).get("itens") or []:
        if x["id"] == sid:
            return x
    return None

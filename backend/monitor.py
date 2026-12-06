# -*- coding: utf-8 -*-
"""backend/monitor.py - roda um vinculo: le as duas pontas, compara, enfileira.

ENTRADA : nome de um vinculo declarado em config/vinculos.json
PROCESSO: le A, le B, compara tres vias contra a base, enfileira as ordens
SAIDA   : relatorio por categoria + ordens aguardando aprovacao
TELEMETRIA: linhas lidas e tempo de CADA ponta, contagem por categoria
FALLBACK (P3): ponta que falha nao derruba a rodada - o relatorio sai marcado como
               PARCIAL e nada e' enfileirado, porque diff contra leitura incompleta
               diria "so existe em A" para tudo que a ponta B nao conseguiu entregar
IDEMPOTENTE: nao grava base, nao repete ordem (PK de conteudo)

A REGRA QUE GOVERNA O FALLBACK

Uma ponta que devolve MENOS do que deveria e' pior que uma ponta que nao devolve
nada. Se o NEXTT responde 200 com 40 dos 10.000 processos, o diff conclui que 9.960
"so existem no cerebro" e ofereceria criar 9.960 registros. Por isso: leitura que
falha no meio invalida a rodada inteira, e leitura que devolve menos que o piso
declarado tambem.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import config
import pontas
import vinculo
import vinculo_fila

ARQ_VINCULOS = config.ROOT / "config" / "vinculos.json"

# Piso de sanidade por ponta: se ela ja entregou N linhas antes e agora entrega
# muito menos, e' quebra de leitura, nao acervo que sumiu.
QUEDA_SUSPEITA = 0.5        # entregou menos de 50% da ultima vez -> suspeita

# Cobertura minima quando a fonte DECLARA seu total. 0.98 e nao 1.0 porque o acervo
# pode ganhar ou perder uma linha entre a contagem e a varredura; menos que isso e
# leitura incompleta, nao movimento normal.
COBERTURA_MINIMA = 0.98


def declarados() -> list[vinculo.Vinculo]:
    """Os vinculos que o humano apontou. Arquivo, nao codigo - e' para ser editado."""
    if not ARQ_VINCULOS.exists():
        return []
    try:
        dados = json.loads(ARQ_VINCULOS.read_text(encoding="utf-8"))
    except Exception:
        return []
    out = []
    for d in dados.get("vinculos", []):
        out.append(vinculo.Vinculo(
            nome=d["nome"], a=d["a"], b=d["b"], entidade=d["entidade"],
            chave=d.get("chave") or "padrao",
            campos=tuple(d.get("campos") or ()),
            autoridade=d.get("autoridade") or {}))
    return out


def salvar_declarados(vs: list[vinculo.Vinculo]) -> None:
    """Grava as declaracoes PRESERVANDO a prosa que o arquivo carrega.

    A versao anterior escrevia so o para_json() de cada vinculo, e com isso apagava
    duas coisas que nao estao em campo nenhum do dataclass:

        _leia   o cabecalho que explica o que 'campos' e 'autoridade' significam
        _nota   por vinculo, a EVIDENCIA de por que a chave e' aquela - 'so 18% da
                listagem traz CNJ, medido em 2026-08-26', e assim por diante

    Enquanto o arquivo so era editado a mao isso nunca acontecia. Passou a importar
    quando a tela ganhou botao de declarar ponte (2026-09-02): salvar pela interface
    apagaria a razao de cada escolha, e o proximo a olhar veria 'chave: nextt_id' sem
    saber que aquilo foi medido e nao chutado.

    Nota de vinculo que sumiu do disco fica orfã e nao volta - por isso o merge e'
    por NOME, e nota de vinculo removido se vai junto com ele, de proposito.
    """
    ARQ_VINCULOS.parent.mkdir(parents=True, exist_ok=True)
    antigo = {}
    cabecalho = None
    if ARQ_VINCULOS.exists():
        try:
            d = json.loads(ARQ_VINCULOS.read_text(encoding="utf-8"))
            cabecalho = d.get("_leia")
            for x in d.get("vinculos", []):
                if x.get("nome"):
                    antigo[x["nome"]] = x
        except Exception:
            pass
    linhas = []
    for v in vs:
        d = v.para_json()
        nota = (antigo.get(v.nome) or {}).get("_nota")
        if nota:
            d["_nota"] = nota
        linhas.append(d)
    saida = {}
    if cabecalho:
        saida["_leia"] = cabecalho
    saida["vinculos"] = linhas
    ARQ_VINCULOS.write_text(json.dumps(saida, ensure_ascii=False, indent=2),
                            encoding="utf-8")


def por_nome(nome: str) -> vinculo.Vinculo | None:
    for v in declarados():
        if v.nome == nome:
            return v
    return None


def _ler_ponta(pid: str, entidade: str, chave: str = "padrao",
               ids: list | None = None) -> dict:
    """{chave: registro}. Levanta se a leitura falhar - quem decide o que fazer
    com leitura parcial e' quem chamou, com a rodada inteira na mao."""
    p = pontas.obter(pid)
    t0 = time.monotonic()
    regs: dict[str, dict] = {}
    duplicadas = 0
    fonte = (p.ler_ids(entidade, ids) if ids is not None and hasattr(p, 'ler_ids')
             else p.ler(entidade, chave))
    for r in fonte:
        k = r.get("_chave")
        if not k:
            continue
        if k in regs:
            # duas linhas com a MESMA chave: a segunda nao sobrescreve em silencio.
            # Chave ambigua e' defeito do mapeamento, e some se a gente deixar.
            duplicadas += 1
            continue
        regs[k] = {c: v for c, v in r.items() if not c.startswith("_")}
        regs[k]["_chave"] = k
    # Quando a ponta sabe quantos registros ela TEM, guardamos para conferir a
    # cobertura. E' a unica guarda de leitura parcial que funciona na PRIMEIRA
    # rodada - a de "caiu em relacao a ultima vez" precisa de uma ultima vez, e foi
    # justamente na primeira que a leitura do NEXTT saiu pela metade (2026-08-26).
    return {"registros": regs, "linhas": len(regs), "duplicadas": duplicadas,
            "total_declarado": getattr(p, "ultimo_total", 0) or 0,
            "segundos": round(time.monotonic() - t0, 1)}


def _reindexar_por_pares(v: vinculo.Vinculo, a: dict, b: dict) -> dict:
    """Reindexa o lado B pelas chaves de A, seguindo a tabela de pares.

    Depois disto o motor compara 'mesma chave = mesmo registro' como sempre fez - a
    diferenca e' que a chave passou a vir de um par estabelecido, nao de um valor que
    os dois lados calculam igual.

    O que NAO tem par sai dos dois lados. E' deliberado: registro sem par nao e'
    divergencia, e' registro nao casado - e misturar as duas coisas faria o relatorio
    dizer 'so existe em A' para 10 mil processos que so nao foram pareados ainda.
    Quem cuida do nao-casado e' o casamento, nao o comparador.
    """
    import pares
    tab = pares.Tabela(v.nome)
    saida = {}
    for chave_a in list(a):
        chave_b = tab.de_a(v.entidade, chave_a)
        if not chave_b or chave_b not in b:
            a.pop(chave_a, None)
            continue
        reg = dict(b[chave_b])
        reg["_chave"] = chave_a          # passa a responder pela chave de A
        saida[chave_a] = reg
    return saida


def _arq_ultima(v: vinculo.Vinculo) -> Path:
    return vinculo.DIR / ("ultima_%s.json" % v.id)


def rodar(v: vinculo.Vinculo, enfileirar: bool = True,
          limite_ordens: int = 5000) -> dict:
    """Uma passada do vinculo. Nao escreve em ponta nenhuma."""
    t0 = time.monotonic()
    rel = {"vinculo": v.nome, "a": v.a, "b": v.b, "entidade": v.entidade,
           "quando": time.strftime("%Y-%m-%d %H:%M:%S"), "parcial": False,
           "erros": [], "pontas": {}}

    # chave='pares': le SO os pareados, cada lado pelo seu proprio id. Poupa a
    # varredura inteira (37 em vez de 10.580) e contorna o Datatable quebrado do
    # ambiente de apresentacao.
    ids_por_lado = {"a": None, "b": None}
    if v.chave == "pares":
        import pares as _pares
        _tab = _pares.Tabela(v.nome)
        ps = _tab.pareados(v.entidade)
        ids_por_lado = {"a": [p["id_a"] for p in ps], "b": [p["id_b"] for p in ps]}

    leituras = {}
    for lado, pid in (("a", v.a), ("b", v.b)):
        try:
            leituras[lado] = _ler_ponta(pid, v.entidade, v.chave, ids_por_lado[lado])
            rel["pontas"][pid] = {k: x for k, x in leituras[lado].items()
                                  if k != "registros"}
        except Exception as e:
            rel["parcial"] = True
            rel["erros"].append("%s: %s" % (pid, str(e)[:200]))
            rel["pontas"][pid] = {"linhas": 0, "erro": str(e)[:200]}

    if rel["parcial"]:
        # P3: o relatorio sai, dizendo o que faltou. Mas NADA e' comparado nem
        # enfileirado - diff contra leitura que faltou inventa divergencia.
        rel["mensagem"] = ("leitura incompleta - nada foi comparado. Diff contra "
                           "ponta que falhou marcaria como 'so existe do outro lado' "
                           "tudo que ela nao entregou.")
        rel["segundos"] = round(time.monotonic() - t0, 1)
        return rel

    # COBERTURA: a ponta declarou um total? Entao leu tudo?
    for lado, pid in (("a", v.a), ("b", v.b)):
        decl = leituras[lado].get("total_declarado") or 0
        lidas = leituras[lado]["linhas"]
        if decl and lidas < decl * COBERTURA_MINIMA:
            rel["parcial"] = True
            rel["erros"].append(
                "%s leu %d de %d que a propria fonte declara (%.0f%%). Rodada "
                "abortada: o que faltou apareceria como 'so existe do outro lado'."
                % (pid, lidas, decl, 100 * lidas / max(decl, 1)))

    # queda suspeita: compara com a ultima rodada boa
    ant = {}
    if _arq_ultima(v).exists():
        try:
            ant = json.loads(_arq_ultima(v).read_text(encoding="utf-8"))
        except Exception:
            ant = {}
    for lado, pid in (("a", v.a), ("b", v.b)):
        antes = ((ant.get("pontas") or {}).get(pid) or {}).get("linhas") or 0
        agora = leituras[lado]["linhas"]
        if antes and agora < antes * QUEDA_SUSPEITA:
            rel["parcial"] = True
            rel["erros"].append(
                "%s entregou %d linhas contra %d da ultima vez - queda de %.0f%%. "
                "Rodada abortada: acervo nao encolhe pela metade, leitura sim."
                % (pid, agora, antes, 100 * (1 - agora / max(antes, 1))))
    if rel["parcial"]:
        rel["segundos"] = round(time.monotonic() - t0, 1)
        return rel

    # chave='pares': o join NAO e' por valor calculado, e' pela tabela de pares.
    #
    # E' o unico jeito de comparar dois acervos cujos ids nao coincidem e que nao
    # tem identificador comum - o caso dos 37 processos importados para apresentacao
    # (2026-08-31): ids diferentes, sem CNJ, e nenhum campo unico exceto o que o
    # casamento ja mediu e gravou. Sem isto o motor compararia 10585 com 10585, que
    # sao processos de clientes diferentes.
    if v.chave == "pares":
        leituras["b"]["registros"] = _reindexar_por_pares(
            v, leituras["a"]["registros"], leituras["b"]["registros"])
        rel["pares_usados"] = len(leituras["b"]["registros"])

    visto = vinculo.carregar_visto(v)
    dif = vinculo.comparar(v, leituras["a"]["registros"],
                           leituras["b"]["registros"], visto)
    rel["memoria_tinha"] = len(visto)
    rel["resumo"] = vinculo.resumo(dif)
    rel["amostra"] = _amostra(dif)

    if enfileirar:
        rel["fila"] = vinculo_fila.enfileirar(v, dif, limite=limite_ordens)

    # A observacao so avanca APOS rodada completa, e avanca SEMPRE - ela registra
    # o que foi visto, nao o que foi resolvido. Divergencia nao resolvida continua
    # no relatorio da proxima vez, como "divergente_parado".
    vinculo.gravar_visto(v, leituras["a"]["registros"],
                         leituras["b"]["registros"], nota="rodada completa")
    rel["segundos"] = round(time.monotonic() - t0, 1)

    vinculo.DIR.mkdir(parents=True, exist_ok=True)
    _arq_ultima(v).write_text(json.dumps(rel, ensure_ascii=False, indent=1),
                              encoding="utf-8")
    _arq_dif(v).write_text(json.dumps(
        {k: d for k, d in dif.items() if d["categoria"] != "igual"},
        ensure_ascii=False, indent=1), encoding="utf-8")
    return rel


def _arq_dif(v: vinculo.Vinculo) -> Path:
    return vinculo.DIR / ("dif_%s.json" % v.id)


def _amostra(dif: dict, por_categoria: int = 3) -> dict:
    """Poucos exemplos de cada categoria. Relatorio com 9.000 linhas nao e' lido;
    tres exemplos de cada tipo mostram o PADRAO, que e' o que decide a acao."""
    out: dict[str, list] = {}
    for chave, d in dif.items():
        c = d["categoria"]
        if c == "igual":
            continue
        out.setdefault(c, [])
        if len(out[c]) < por_categoria:
            # visto_a/visto_b, nao 'base': a memoria virou observacao POR LADO e esta
            # chave ficou para tras. O relatorio mostrava visto=None em toda linha, o
            # que fazia parecer que a memoria nao tinha sido gravada - e ela tinha.
            out[c].append({"chave": chave,
                           "campos": {k: {"a": x["a"], "b": x["b"],
                                          "visto_a": x.get("visto_a"),
                                          "visto_b": x.get("visto_b"),
                                          "quem": x["quem"]}
                                      for k, x in list(d["campos"].items())[:5]}})
    return out


def carregar_dif(v: vinculo.Vinculo) -> dict:
    p = _arq_dif(v)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}

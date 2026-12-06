# -*- coding: utf-8 -*-
"""backend/vinculo_fila.py - as ordens de acerto, e o portao humano na frente delas.

ENTRADA : o diff de um vinculo (backend/vinculo.comparar)
PROCESSO: transforma diferenca em ORDEM de escrita, com origem e destino explicitos
SAIDA   : fila em disco; nada e' executado sem aprovacao
TELEMETRIA: contagem por estado e por motivo de recusa
FALLBACK (P3): ponta que falha marca a ordem como 'falhou' com a classe do erro,
               e as outras ordens seguem
IDEMPOTENTE: PK = sha1(vinculo|entidade|chave|campo|valor_novo). Rodar o diff dez
             vezes nao cria dez ordens - cria uma, e as outras nove sao a mesma.

MOLDE

core/nextt_fila.py, do Lexis Web, que ja resolveu isto para a escrita no NEXTT:
dedup estrutural por chave de conteudo, estados explicitos, e - a parte que custou
caro la' - NUNCA repetir cegamente depois de timeout. O 504 do NEXTT chega DEPOIS de
o registro ter sido salvo; quem repete cria duplicata.

O QUE ELE NAO FAZ

Nao aprova. Nao executa por conta propria. `aplicar` so mexe em ordem que ja esta
'aprovada', e quem aprova e' pessoa (CLAUDE.md 0.1). Sem isto, um diff com 800 linhas
divergentes viraria 800 escritas automaticas em cima do acervo do escritorio.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import config
import vinculo

DIR = config.DATA_DIR / "vinculos"

# A categoria do REGISTRO. Serve para relatorio e para a tela; NAO decide mais a
# direcao da ordem - isso passou a ser por campo em enfileirar(), porque um mesmo
# registro pode ter um campo movido e outro apenas divergente, e a categoria unica
# arrastava os dois para o mesmo destino.
DESTINO_POR_CATEGORIA = {
    "mudou_em_a": "b",
    "mudou_em_b": "a",
    "mudou_em_ambos_sem_colisao": "ambos",
}


def _arq(v: vinculo.Vinculo) -> Path:
    return DIR / ("fila_%s.jsonl" % v.id)


def _carregar(v: vinculo.Vinculo) -> dict:
    """{id_ordem: ordem}. JSONL para o arquivo ser aditivo e legivel a olho nu."""
    p = _arq(v)
    if not p.exists():
        return {}
    ordens: dict[str, dict] = {}
    for linha in p.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha:
            continue
        try:
            o = json.loads(linha)
        except Exception:
            continue
        # linha posterior vence: e' assim que o estado avanca sem reescrever o
        # arquivo, e o historico de cada ordem fica visivel no proprio arquivo.
        ordens[o["id"]] = o
    return ordens


def _anexar(v: vinculo.Vinculo, ordem: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with open(_arq(v), "a", encoding="utf-8") as f:
        f.write(json.dumps(ordem, ensure_ascii=False) + "\n")


def listar(v: vinculo.Vinculo, estado: str | None = None) -> list[dict]:
    ordens = list(_carregar(v).values())
    if estado:
        ordens = [o for o in ordens if o.get("estado") == estado]
    return sorted(ordens, key=lambda o: (o.get("criada_em") or "", o["id"]))


# Estados em que a ordem ainda E' uma reivindicacao viva. Fora deles ela e'
# historico: ja foi resolvida, ou o humano ja disse nao.
ESTADOS_VIVOS = ("aguardando_aprovacao", "aprovada", "executando")
# 'rejeitada' entra aqui e nao nos vivos de proposito: o humano decidiu nao fazer,
# e recriar a ordem a cada rodada seria insistir com quem ja respondeu.
ESTADOS_QUE_BLOQUEIAM = ESTADOS_VIVOS + ("rejeitada",)


def _id_vivo(ja: dict, base: str) -> str | None:
    """O id a usar para uma nova ordem com este conteudo, ou None se nao cabe uma.

    O hash de conteudo identifica a REIVINDICACAO, nao o evento. Isso esta certo
    dentro de um ciclo - rodar o diff dez vezes tem que gerar uma ordem, nao dez.
    Estava errado ENTRE ciclos, e so um teste de lote sobre duas rodadas mostrou
    (2026-08-31):

        um processo foi acertado, derivou de novo para o MESMO valor, e a ordem
        nao foi recriada - o hash batia com a que ja estava 'concluida'. O
        relatorio seguiu acusando 'mudou_em_a' e nunca havia ordem. Divergencia
        real, sem correcao e sem aviso.

    Agora: enquanto houver ordem VIVA (ou rejeitada) com este conteudo, nao cabe
    outra. Quando a anterior fechou, a necessidade nova ganha ordem propria, com
    sufixo - o historico da anterior fica intacto no arquivo.
    """
    anterior = ja.get(base)
    if anterior is None:
        return base
    if anterior.get("estado") in ESTADOS_QUE_BLOQUEIAM:
        return None
    n = 2
    while "%s#%d" % (base, n) in ja:
        if ja["%s#%d" % (base, n)].get("estado") in ESTADOS_QUE_BLOQUEIAM:
            return None
        n += 1
    return "%s#%d" % (base, n)


def enfileirar(v: vinculo.Vinculo, dif: dict, limite: int = 5000) -> dict:
    """Diff -> ordens. Conflito NAO vira ordem: vira pendencia para decidir.

    O limite existe por P6 (capacidade declarada): um vinculo recem-criado contra um
    acervo de 10 mil processos produz diff gigante, e despejar tudo na fila de uma vez
    torna a revisao humana impossivel - que e' o mesmo que nao ter portao.
    """
    ja = _carregar(v)
    novas = repetidas = conflitos = 0
    cortadas = sem_direcao = 0
    for chave, d in dif.items():
        cat = d["categoria"]          # do REGISTRO: vira o 'motivo' da ordem
        for campo, det in d["campos"].items():
            # A DIRECAO E' DECIDIDA POR CAMPO, e nao pela categoria do registro.
            #
            # A categoria descreve o REGISTRO inteiro, mas um registro pode ter
            # campos em situacoes diferentes: um movido, outro parado. Usar a
            # categoria para todos fazia o campo parado pegar carona no movido e
            # receber uma ordem que ninguem justificou (medido 2026-09-03: dois
            # campos, duas ordens, sendo que so um tinha se mexido).
            dono = (v.autoridade or {}).get(campo)
            quem = det.get("quem")
            if dono in ("a", "b"):
                # AUTORIDADE decide sozinha, em QUALQUER categoria.
                #
                # Sem ela a regra e' "quem se mexeu tem razao", que serve para
                # deriva acidental mas nao para o caso em que um lado e' fonte da
                # verdade e o outro e' copia: mexer na copia nao e' novidade, e'
                # erro, e a ordem tem que corrigir a copia em vez de propagar.
                #
                # Passa a valer tambem em 'conflito' e em 'divergente_parado'.
                # Em conflito era o unico caso em que a autoridade nunca era lida,
                # justamente aquele que o config/vinculos.json diz ser o motivo
                # dela existir. Em parado, o sistema sabia qual lado manda e ficava
                # olhando a divergencia sem nada a propor.
                lado = "b" if dono == "a" else "a"
            elif quem == "a":
                lado = "b"
            elif quem == "b":
                lado = "a"
            else:
                # 'parado' ou 'primeira_vez' SEM autoridade: os dois lados diferem
                # e nada no dado diz qual vale. Inventar direcao aqui seria
                # escolher por conta propria - fica para a pessoa (CLAUDE.md 0.1).
                if quem == "ambos":
                    conflitos += 1
                else:
                    sem_direcao += 1
                continue
            fonte = "a" if lado == "b" else "b"
            valor = det[fonte]
            base = vinculo._sha(v.id, v.entidade, chave, campo, vinculo.norm(valor))
            oid = _id_vivo(ja, base)
            if oid is None:
                repetidas += 1
                continue
            if novas >= limite:
                cortadas += 1
                continue
            ordem = {
                "id": oid, "vinculo": v.nome, "vinculo_id": v.id,
                "entidade": v.entidade, "chave": chave, "campo": campo,
                "de": v.a if fonte == "a" else v.b,
                "para": v.a if lado == "a" else v.b,
                "lado_destino": lado,
                "valor_novo": valor, "valor_atual": det[lado],
                "visto_antes": det.get("visto_%s" % lado),
                "motivo": cat,
                # O QUE decidiu a direcao deste campo. Sem isto, duas ordens do
                # mesmo registro parecem ter a mesma justificativa quando uma veio
                # de autoridade declarada e a outra de movimento observado - e sao
                # coisas diferentes na hora de aprovar.
                "decidido_por": ("autoridade (%s manda)" % dono) if dono in ("a","b")
                                 else "quem se mexeu (%s)" % quem,
                "estado": "aguardando_aprovacao",
                "criada_em": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
            _anexar(v, ordem)
            ja[oid] = ordem
            novas += 1
    return {"novas": novas, "ja_existiam": repetidas, "conflitos_sem_ordem": conflitos,
            # campos que divergem e nao tem como decidir sozinhos: sem movimento e
            # sem autoridade. Declarar autoridade no campo resolve; por isso o
            # numero e' reportado em vez de ficar invisivel.
            "sem_direcao": sem_direcao,
            "cortadas_pelo_limite": cortadas, "na_fila": len(ja)}


def decidir(v: vinculo.Vinculo, ids: list[str], aprovar: bool,
            quem: str = "humano", nota: str = "") -> dict:
    """Aprova ou rejeita ordens. E' o portao - so pessoa chega aqui."""
    ja = _carregar(v)
    mexidas = 0
    for oid in ids:
        o = ja.get(oid)
        if not o or o.get("estado") != "aguardando_aprovacao":
            continue
        o = dict(o)
        o["estado"] = "aprovada" if aprovar else "rejeitada"
        o["decidida_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
        o["decidida_por"] = quem
        if nota:
            o["nota"] = nota
        _anexar(v, o)
        mexidas += 1
    return {"mexidas": mexidas, "estado": "aprovada" if aprovar else "rejeitada"}


def aplicar(v: vinculo.Vinculo, pontas: dict, ids: list[str] | None = None,
            dry_run: bool = True) -> dict:
    """Executa ordens APROVADAS. dry_run=True por default, como o nextt_escrita.py.

    A memoria de observacao avanca por ordem CONCLUIDA, uma a uma - nunca em bloco
    no fim. Se a quinta de dez ordens falhar, as quatro primeiras ja estao
    refletidas e a proxima passada nao as propoe de novo; sem isso, uma falha no
    meio faria o sistema reoferecer acerto ja aplicado, e e' a segunda aplicacao
    que estraga.
    """
    ja = _carregar(v)
    alvo = [o for o in ja.values() if o.get("estado") == "aprovada"
            and (ids is None or o["id"] in ids)]
    feitas = falhas = 0
    detalhes = []
    for o in sorted(alvo, key=lambda x: (x["chave"], x["campo"])):
        ponta = pontas.get(o["para"])
        if ponta is None:
            detalhes.append({"id": o["id"], "erro": "ponta '%s' nao registrada" % o["para"]})
            falhas += 1
            continue
        if dry_run:
            detalhes.append({"id": o["id"], "dry_run": True, "chave": o["chave"],
                             "campo": o["campo"], "para": o["para"]})
            continue
        novo = dict(o)
        novo["estado"] = "executando"
        novo["executada_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _anexar(v, novo)
        try:
            r = ponta.escrever(o["entidade"], o["chave"], {o["campo"]: o["valor_novo"]})
            novo = dict(novo)
            novo["estado"] = "concluida"
            novo["resultado"] = r
            _anexar(v, novo)
            # o lado que recebeu passa a ter sido VISTO com o valor novo. Sem
            # isto a proxima passada acharia que aquele lado "se mexeu" e
            # proporia desfazer o que a ordem acabou de fazer.
            vinculo.atualizar_visto_campo(v, o["chave"], o["lado_destino"],
                                          o["campo"], o["valor_novo"])
            feitas += 1
        except Exception as e:
            novo = dict(novo)
            novo["estado"] = "falhou"
            # a classe importa: payload errado nao se repete, transiente sim - e
            # timeout NUNCA se repete cego (o NEXTT salva e corta, ERR do nextt_fila)
            novo["erro"] = str(e)[:300]
            novo["erro_classe"] = ("transiente" if "timeout" in str(e).lower()
                                   or "504" in str(e) else "payload_ou_externa")
            _anexar(v, novo)
            falhas += 1
            detalhes.append({"id": o["id"], "erro": str(e)[:160]})
    return {"aprovadas": len(alvo), "aplicadas": feitas, "falhas": falhas,
            "dry_run": dry_run, "detalhes": detalhes[:40]}


def contagem(v: vinculo.Vinculo) -> dict:
    r = {e: 0 for e in vinculo.ESTADOS_ORDEM}
    for o in _carregar(v).values():
        r[o.get("estado", "?")] = r.get(o.get("estado", "?"), 0) + 1
    return r

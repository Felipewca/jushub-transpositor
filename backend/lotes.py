# -*- coding: utf-8 -*-
"""backend/lotes.py - o que ja foi ao destino, o que falta e o que ficou sem resposta.

ENTRADA : as linhas de um tipo da sessao (clientes, partes adversas ou processos)
PROCESSO: a situacao do envio mora NA LINHA, nunca na posicao dela:
            _gravado = {"lote": n}                        o NEXTT confirmou
            _envio   = {"lote": n, "estado": ..., "quando": epoch, "id": deste envio, nunca repetido}
                       "enviando" = o pedido de gravacao saiu e ainda nao voltou
                       "incerto"  = saiu e a resposta nao chegou: pode ter gravado ou nao
SAIDA   : pendentes() e' o que o import pode enviar; incertos() e' o que espera decisao humana
TELEMETRIA: incertos() diz lote, quantidade, quando e os nomes, para a pessoa conferir no NEXTT
FALLBACK (P3): sessao gravada pela versao antiga (lotes por posicao) e' convertida ao ser lida
IDEMPOTENTE: migrar() de novo nao muda nada; linha com _gravado ou _envio nunca volta a ser pendente sozinha

POR QUE EXISTE (2026-12-16)
  Os lotes eram fatias por POSICAO das linhas sem `_ja_existe`. Refazer a analise de duplicidades depois de
  gravar uma parte tirava linhas da frente, e o "lote 0 ja feito" passava a ser outras 10 pessoas, que nunca
  eram enviadas. E um 504 depois de o NEXTT gravar deixava o lote como nao feito: a rodada seguinte duplicava.
"""
from __future__ import annotations

import math
import re
import time
import uuid

import requests

TIPOS = ("clientes", "partes_adversas", "processos")
# "enviando" mais velho que isto e' um envio que morreu no meio (servidor reiniciado): vira incerto
ENVIO_MORTO_S = 600


def migrar(data: dict) -> dict:
    """Sessao antiga -> marcas por linha, usando a conta por posicao UMA vez, antes de qualquer coisa
    remarcar `_ja_existe`. Muda `data` no lugar e o devolve."""
    for tipo in TIPOS:
        linhas = data.get(tipo) or []
        il = (data.get("import_lotes") or {}).get(tipo)
        if isinstance(il, dict) and not il.get("por_linha"):
            _migrar_lotes(linhas, il, ((data.get("validacao_lotes") or {}).get(tipo) or {}).get("lotes") or [])
            il["por_linha"] = True
        imp = (data.get("import") or {}).get(tipo)
        if isinstance(imp, dict) and imp.get("_committed") and not imp.get("por_linha"):
            for r in linhas:
                if not r.get("_ja_existe"):
                    r.setdefault("_gravado", {"lote": 0})
            imp["por_linha"] = True
    return data


def _migrar_lotes(linhas: list, il: dict, validados: list) -> None:
    feitos, n = set(il.get("committed") or []), il.get("tamanho_lote") or 100
    vivas = [r for r in linhas if not r.get("_ja_existe")]
    total = math.ceil(len(vivas) / n)
    res = [x for x in (il.get("resultados") or []) if isinstance(x, dict)]
    if feitos and set(range(total)) - feitos:
        # lote pela metade: a conta por posicao so' vale se o conjunto de linhas ainda e' o do envio. Se uma
        # conferencia de duplicidades tirou linhas depois, ninguem sabe quais sairam: decide a pessoa.
        antes = il.get("total_lotes")
        ate = max([x.get("ate") or 0 for x in res if isinstance(x.get("ate"), int)] or [0])
        # linha acrescentada no fim nao desloca ninguem; o que desloca e' linha tirada antes do fim do ultimo lote gravado
        if validados:
            # a validacao que precedeu o envio contou as linhas daquela hora: se hoje ha' menos, tiraram alguma depois
            tirada = len(vivas) < sum(x.get("n") or 0 for x in validados if isinstance(x, dict))
        else:
            tirada = any(r.get("_ja_existe") for r in linhas[:(max(feitos) + 1) * n])
        if tirada or (isinstance(antes, int) and total < antes) or ate > len(vivas):
            for r in vivas:
                r["_envio"] = {"lote": -1, "estado": "incerto", "quando": 0, "id": "antiga"}
            return
    duvidosos = {x.get("lote") for x in res if x.get("lote") not in feitos and _erro_antigo_incerto(x.get("erro_http"))}
    for p, r in enumerate(vivas):
        li = p // n
        if li in feitos:
            r["_gravado"] = {"lote": li}
        elif li in duvidosos:
            r["_envio"] = {"lote": li, "estado": "incerto", "quando": 0, "id": "antigo-%s" % li}


def _erro_antigo_incerto(erro) -> bool:
    """O erro que a versao antiga guardou veio do endpoint que GRAVA, sem o NEXTT ter recusado?"""
    s = str(erro or "")
    return bool(re.search(r"/Dados(Cliente|Processo)Excel/", s)) and not re.search(r"-> 4(?!08)\d\d", s)


def pendente(r: dict) -> bool:
    return not (r.get("_ja_existe") or r.get("_gravado") or r.get("_envio"))


def pendentes(linhas: list) -> list:
    return [r for r in linhas if pendente(r)]


def numerar(linhas: list) -> None:
    """Da' a cada linha um id proprio (`_lid`), para achar a mesma linha depois de reler a sessao."""
    for r in linhas:
        if not r.get("_lid"):
            r["_lid"] = uuid.uuid4().hex[:12]


def marcar_envio(linhas: list, lids: list, lote: int, apos=None) -> bool:
    """Poe 'enviando' nas linhas do lote. False se alguma delas sumiu ou deixou de ser pendente
    (outra janela gravou, ou a conferencia a marcou): ai nao se envia."""
    por_lid = {r.get("_lid"): r for r in linhas}
    alvo = [por_lid.get(x) for x in lids]
    if any(r is None or not pendente(r) for r in alvo):
        return False
    agora, envio = int(time.time()), uuid.uuid4().hex[:12]
    for r in alvo:
        r["_envio"] = {"lote": lote, "estado": "enviando", "quando": agora, "id": envio}
        if apos is not None:                  # maior numero de processo no destino antes deste envio (etapa 4)
            r["_envio"]["apos"] = apos
    return True


def fechar_envio(linhas: list, lote: int, desfecho: str) -> list:
    """desfecho: 'gravado' | 'nao_gravado' | 'incerto'. Devolve as linhas afetadas."""
    afetadas = []
    for r in linhas:
        e = r.get("_envio")
        if not e or e.get("lote") != lote:
            continue
        afetadas.append(r)
        if desfecho == "incerto":
            e["estado"] = "incerto"
        else:
            r.pop("_envio")
            if desfecho == "gravado":
                r["_gravado"] = {"lote": lote}
                if e.get("apos") is not None:
                    r["_gravado"]["apos"] = e["apos"]
    return afetadas


def certamente_nao_gravou(e: Exception) -> bool:
    """O erro garante que o NEXTT NAO gravou? So' dizemos sim quando ele respondeu recusando (4xx) ou
    quando o pedido nem chegou a sair. 5xx, resposta cortada e timeout de leitura sao 'nao sei'."""
    import celula
    if isinstance(e, (celula.SemPermissao, requests.exceptions.ConnectTimeout)):
        return True
    status = getattr(e, "status", None)
    return isinstance(status, int) and 400 <= status < 500 and status != 408


def rotulo(tipo: str, r: dict) -> str:
    if tipo == "processos":
        partes = [str(r.get("Numero_Processo_CNJ") or "").strip(), str(r.get("Cliente_01") or "").strip()]
        return " · ".join(p for p in partes if p) or ("linha %s" % r.get("Id"))
    return str(r.get("nome_completo_razao_social") or "").strip() or "(sem nome)"


def em_andamento(linhas: list) -> bool:
    agora = time.time()
    return any((r.get("_envio") or {}).get("estado") == "enviando"
               and agora - (r["_envio"].get("quando") or 0) < ENVIO_MORTO_S for r in linhas)


def espera(linhas: list) -> int:
    """Segundos ate' se poder dizer que um envio NAO entrou. O NEXTT segue gravando depois de o proxy devolver 504:
    logo apos o erro, "procurei e nao esta la'" nao quer dizer nada."""
    agora = time.time()
    return max([int(ENVIO_MORTO_S - (agora - (r["_envio"].get("quando") or 0)))
                for r in linhas if r.get("_envio")] + [0])


def incertos(tipo: str, linhas: list) -> list:
    """[{lote, envio, n, quando, nomes}] dos envios que sairam e nao voltaram."""
    por: dict = {}
    for r in linhas:
        e = r.get("_envio")
        if not e:
            continue
        g = por.setdefault(e.get("lote"), {"lote": e.get("lote"), "envio": e.get("id") or "", "n": 0, "nomes": [],
                                           "quando": time.strftime("%d/%m %H:%M", time.localtime(e["quando"])) if e.get("quando") else "antes da atualização"})
        g["n"] += 1
        if len(g["nomes"]) < 30:
            g["nomes"].append(rotulo(tipo, r))
    return [por[k] for k in sorted(por, key=lambda x: (x is None, x))]

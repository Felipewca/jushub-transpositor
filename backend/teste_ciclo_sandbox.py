# -*- coding: utf-8 -*-
"""backend/teste_ciclo_sandbox.py - o ciclo inteiro, com escrita, so em apresentacao.

O que faltava provar: APLICAR uma ordem. Detectar e enfileirar ja estavam provados
sobre dado real; aplicar nunca tinha sido exercitado de ponta a ponta, porque toda
ordem apontava para producao e producao esta' travada (backend/pontas.py).

O TRUQUE QUE TORNA ISSO SEGURO

'apresentacao' e' espelho do rrodrigues. Entao da' para simular a deriva SEM tocar
em producao: muda-se um campo no espelho, o sincronizador acusa, e a ordem de acerto
aponta de volta para o espelho - que e' o unico lugar onde a escrita e' permitida.

Para a ordem apontar para o espelho e nao para producao, o vinculo declara
AUTORIDADE: 'situacao' pertence ao rrodrigues. Quem tem autoridade num campo NAO
recebe ordem daquele campo, mesmo tendo sido o outro lado a se mexer. E' o que
transforma 'apresentacao mudou' em 'apresentacao esta errada, corrija-a'.

O QUE ELE VERIFICA, EM ORDEM

    1. a trava recusa producao e aceita o espelho
    2. baseline: o vinculo registra o estado atual
    3. deriva: muda o espelho (escrita permitida)
    4. deteccao: o sincronizador ve mudou_em_a e diz o valor de antes
    5. direcao: a ordem aponta para o ESPELHO, por causa da autoridade
    6. portao: aplicar sem aprovar nao faz nada
    7. aplicacao: aprovada, a ordem escreve e o espelho volta a bater
    8. sem eco: a rodada seguinte nao propoe desfazer o que acabou de ser feito
    9. nada mais mudou no registro escrito
"""
from __future__ import annotations

import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

import monitor
import nextt_api
import pontas
import vinculo
import vinculo_fila

VINC = "apresentacao-x-rrodrigues"
PID = "10587"          # um dos 37 pareados, ainda nao mexido
falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-52s %s" % (rot, obtido))
    else:
        print("   FALHA %-52s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


def estado(cli, pid):
    """Fotografia do registro, para conferir que a escrita nao mexeu no resto."""
    r = cli._req("GET", "/api/Processo/Item/%s/%s" % (cli.slug, pid))
    o = (r.get("object") if isinstance(r, dict) else r) or {}
    p = o.get("processo") or {}
    return {"situacao": p.get("descricaoSituacao"),
            "colaborador": [c.get("id") for c in (o.get("colaborador") or [])],
            "etiquetas": sorted(e.get("id") for e in (o.get("etiqueta") or [])),
            "clientes": sorted(c.get("id") for c in (o.get("clientes") or [])),
            "adversas": sorted(c.get("id") for c in (o.get("partesContrarias") or [])),
            "advogados": sorted(a.get("id") for a in (o.get("advogados") or [])),
            "observacoes": (p.get("observacoesProcesso") or "")[:60],
            "fichas": None}


def main() -> int:
    ap = nextt_api.NexttClient("apresentacao", timeout=180)
    ap.ensure_auth()
    p_ap = pontas.PontaNextt("apresentacao")
    pontas.registrar(p_ap)
    pontas.registrar(pontas.PontaNextt("rrodrigues"))

    print("=" * 96)
    print("CICLO COMPLETO COM ESCRITA - so no espelho (apresentacao)")
    print("=" * 96)

    # ------------------------------------------------------------------ 1
    print()
    print("1. A trava")
    ck("producao recusa escrita", _bloqueado(pontas.PontaNextt("rrodrigues")), True)
    ck("espelho aceita", _bloqueado(p_ap), False)

    v = monitor.por_nome(VINC)
    if not v:
        print("   vinculo '%s' nao declarado" % VINC)
        return 1
    print("   autoridade declarada: %s" % (v.autoridade or "(nenhuma)"))

    # ------------------------------------------------------------------ 2
    print()
    print("2. Baseline")
    antes_reg = estado(ap, PID)
    # O gabarito e o valor do RRODRIGUES, nao o do espelho antes da deriva. A v1
    # deste teste confundiu os dois e acusou a ordem de estar errada quando ela
    # estava certa - o espelho ja divergia de producao antes de eu mexer nele.
    par_rr = __import__("pares").Tabela(VINC).de_a("processos", PID)
    rr = nextt_api.NexttClient("rrodrigues", timeout=180)
    rr.ensure_auth()
    verdade = estado(rr, par_rr)["situacao"]
    print("   %s no espelho: %s" % (PID, antes_reg["situacao"]))
    print("   %s no rrodrigues (par %s): %s" % (PID, par_rr, verdade))
    rel = monitor.rodar(v, enfileirar=True)
    if rel.get("parcial"):
        print("   rodada parcial: %s" % rel["erros"][:1])
        return 1
    print("   resumo: %s" % {k: x for k, x in rel["resumo"].items() if x})

    # ------------------------------------------------------------------ 3
    print()
    print("3. Deriva: muda o espelho")
    s = ap._req("GET", "/api/ProcessoSituacao/Select2/%s" % ap.slug)
    atual = vinculo.norm(antes_reg["situacao"])
    nova = next(x for x in (s.get("results") or [])
                if str(x.get("id")) not in ("0", "-1")
                and vinculo.norm(x["text"]) != atual)
    p_ap.escrever("processos", PID, {"situacao": nova["id"]})
    agora = estado(ap, PID)
    ck("o espelho mudou", agora["situacao"] != antes_reg["situacao"], True)
    print("      %s  ->  %s" % (antes_reg["situacao"], agora["situacao"]))

    # ------------------------------------------------------------------ 4
    print()
    print("4. Deteccao")
    rel = monitor.rodar(v, enfileirar=True)
    r = rel["resumo"]
    print("   resumo: %s" % {k: x for k, x in r.items() if x})
    ck("acusou UMA mudanca no lado A", r.get("mudou_em_a"), 1)
    am = (rel.get("amostra") or {}).get("mudou_em_a") or []
    if am:
        d = list(am[0]["campos"].values())[0]
        ck("lembra o valor de antes", vinculo.norm(d.get("visto_a")),
           vinculo.norm(antes_reg["situacao"]))

    # ------------------------------------------------------------------ 5
    print()
    print("5. Direcao da ordem (a autoridade manda)")
    pend = [o for o in vinculo_fila.listar(v, "aguardando_aprovacao")
            if o["chave"] == PID]
    ck("gerou ordem para este processo", len(pend), 1)
    if not pend:
        return 1
    o = pend[0]
    print("      de=%s  para=%s  campo=%s" % (o["de"], o["para"], o["campo"]))
    ck("aponta para o ESPELHO", o["para"], "nextt:apresentacao")
    ck("o valor a gravar e' o do rrodrigues", vinculo.norm(o["valor_novo"]),
       vinculo.norm(verdade))

    # ------------------------------------------------------------------ 6
    print()
    print("6. Portao")
    mapa = {v.a: pontas.obter(v.a), v.b: pontas.obter(v.b)}
    ck("sem aprovar nao aplica",
       vinculo_fila.aplicar(v, mapa, [o["id"]], dry_run=False)["aplicadas"], 0)
    vinculo_fila.decidir(v, [o["id"]], aprovar=True, quem="teste-ciclo")
    ck("dry_run nao escreve",
       vinculo_fila.aplicar(v, mapa, [o["id"]], dry_run=True)["aplicadas"], 0)
    ck("   e o espelho continua derivado",
       estado(ap, PID)["situacao"], agora["situacao"])

    # ------------------------------------------------------------------ 7
    print()
    print("7. Aplicacao")
    res = vinculo_fila.aplicar(v, mapa, [o["id"]], dry_run=False)
    print("   %s" % {k: x for k, x in res.items() if k != "detalhes"})
    ck("aplicou", res["aplicadas"], 1)
    depois = estado(ap, PID)
    ck("o espelho passou a bater com o rrodrigues",
       vinculo.norm(depois["situacao"]), vinculo.norm(verdade))

    # ------------------------------------------------------------------ 8
    print()
    print("8. Sem eco")
    rel = monitor.rodar(v, enfileirar=True)
    r = rel["resumo"]
    print("   resumo: %s" % {k: x for k, x in r.items() if x})
    ainda = [x for x in vinculo_fila.listar(v, "aguardando_aprovacao")
             if x["chave"] == PID]
    ck("nao propos desfazer", len(ainda), 0)
    ck("o processo saiu dos divergentes",
       PID not in (monitor.carregar_dif(v) or {}), True)

    # ------------------------------------------------------------------ 9
    print()
    print("9. A escrita nao mexeu no resto")
    mexeu = [k for k in antes_reg
             if k not in ("situacao", "fichas") and antes_reg[k] != depois[k]]
    ck("campos alterados sem querer", mexeu, [])

    print()
    print("=" * 96)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - o ciclo fecha: deriva, deteccao, ordem na direcao certa,")
        print("portao, escrita, e nenhum eco. Producao nao foi tocada em nenhum passo.")
    print("=" * 96)
    return 1 if falhas else 0


def _bloqueado(ponta) -> bool:
    try:
        ponta.escrever("processos", "1", {"situacao": 1})
        return False
    except pontas.EscritaBloqueada:
        return True
    except Exception:
        return False


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""backend/teste_lote_sandbox.py - o ciclo sobre os 37, nao sobre um.

Um caso prova que o mecanismo funciona. O LOTE prova outras coisas, que um caso
nao alcanca:

    volume        37 leituras + 37 escritas numa passada - tempo e falha por HTTP
    parcialidade  aplicar SO ALGUMAS ordens deixa o resto pendente, sem confundir
    seletividade  quem nao derivou nao pode virar ordem
    convergencia  depois de aplicar tudo, a rodada seguinte fica limpa
    idempotencia  reaplicar o mesmo lote nao faz nada

DERIVA CONTROLADA

Muda 12 dos 37 no espelho, e deixa 25 intactos. O sincronizador tem que achar
exatamente 12 - nem 11 nem 13. Depois aplica so 5 das 12, confere que 7 continuam
pendentes, e so entao aplica o resto.

SO NO ESPELHO. A trava de backend/pontas.py recusa qualquer outra ponta, e o passo 1
confere isso antes de qualquer escrita.
"""
from __future__ import annotations

import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

import monitor
import nextt_api
import pares
import pontas
import vinculo
import vinculo_fila

VINC = "apresentacao-x-rrodrigues"
QUANTOS_DERIVAR = 12
QUANTOS_APLICAR_NA_1A_LEVA = 5
falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-54s %s" % (rot, obtido))
    else:
        print("   FALHA %-54s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


def situacoes(cli, ids):
    """{id: descricaoSituacao} - a fotografia do campo em teste."""
    out = {}
    for pid in ids:
        try:
            r = cli._req("GET", "/api/Processo/Item/%s/%s" % (cli.slug, pid))
            o = (r.get("object") if isinstance(r, dict) else r) or {}
            out[str(pid)] = (o.get("processo") or {}).get("descricaoSituacao")
        except Exception:
            out[str(pid)] = None
    return out


def main() -> int:
    t_ini = time.monotonic()
    ap = nextt_api.NexttClient("apresentacao", timeout=180)
    ap.ensure_auth()
    rr = nextt_api.NexttClient("rrodrigues", timeout=180)
    rr.ensure_auth()
    p_ap = pontas.PontaNextt("apresentacao")
    pontas.registrar(p_ap)
    pontas.registrar(pontas.PontaNextt("rrodrigues"))

    v = monitor.por_nome(VINC)
    tab = pares.Tabela(VINC)
    ps = sorted(tab.pareados("processos"), key=lambda x: int(x["id_a"]))
    ids_ap = [p["id_a"] for p in ps]
    par = {p["id_a"]: p["id_b"] for p in ps}

    print("=" * 98)
    print("CICLO EM LOTE - %d processos pareados, so no espelho" % len(ps))
    print("=" * 98)

    # ------------------------------------------------------------------ 1
    print()
    print("1. A trava, antes de qualquer escrita")
    ck("producao bloqueada", _bloqueado(pontas.PontaNextt("rrodrigues")), True)
    ck("espelho liberado", _bloqueado(p_ap), False)

    # ------------------------------------------------------------------ 2
    print()
    print("2. Baseline: alinha a memoria e mede o ponto de partida")
    rel = monitor.rodar(v, enfileirar=True)
    if rel.get("parcial"):
        print("   PARCIAL: %s" % rel["erros"][:1])
        return 1
    print("   %s" % {k: x for k, x in rel["resumo"].items() if x})
    pend0 = len(vinculo_fila.listar(v, "aguardando_aprovacao"))
    print("   ordens pendentes antes de comecar: %d" % pend0)
    antes = situacoes(ap, ids_ap)

    # ------------------------------------------------------------------ 3
    print()
    print("3. Deriva controlada: muda %d, deixa %d intactos"
          % (QUANTOS_DERIVAR, len(ids_ap) - QUANTOS_DERIVAR))
    cat = [x for x in (ap._req("GET", "/api/ProcessoSituacao/Select2/%s" % ap.slug)
                       .get("results") or []) if str(x.get("id")) not in ("0", "-1")]
    alvos = ids_ap[:QUANTOS_DERIVAR]
    intactos = ids_ap[QUANTOS_DERIVAR:]
    t0 = time.monotonic()
    mexidos = 0
    for i, pid in enumerate(alvos):
        nova = next(c for c in cat
                    if vinculo.norm(c["text"]) != vinculo.norm(antes[pid]))
        try:
            p_ap.escrever("processos", pid, {"situacao": nova["id"]})
            mexidos += 1
        except Exception as e:
            print("      %s falhou: %s" % (pid, str(e)[:70]))
    print("   %d escritas em %.0fs (%.1fs cada)"
          % (mexidos, time.monotonic() - t0, (time.monotonic() - t0) / max(mexidos, 1)))
    ck("derivou os %d" % QUANTOS_DERIVAR, mexidos, QUANTOS_DERIVAR)

    # ------------------------------------------------------------------ 4
    print()
    print("4. Deteccao: tem que achar exatamente %d" % QUANTOS_DERIVAR)
    t0 = time.monotonic()
    rel = monitor.rodar(v, enfileirar=True)
    r = rel["resumo"]
    print("   %.0fs   %s" % (time.monotonic() - t0, {k: x for k, x in r.items() if x}))
    ck("mudou_em_a", r.get("mudou_em_a"), QUANTOS_DERIVAR)
    ck("nenhum conflito", r.get("conflito", 0), 0)
    ords = vinculo_fila.listar(v, "aguardando_aprovacao")
    # conta as ordens DOS ALVOS, nao a diferenca contra o total: ordem de outro
    # processo (ou de outra rodada) entrava na conta e o numero enganava.
    ck("ordens novas para os alvos",
       len([o for o in ords if o["chave"] in alvos]), QUANTOS_DERIVAR)
    chaves_ord = {o["chave"] for o in ords}
    ck("nenhuma ordem para processo intacto",
       sorted(chaves_ord & set(intactos)), [])
    ck("todas apontam para o espelho",
       {o["para"] for o in ords}, {"nextt:apresentacao"})

    # ------------------------------------------------------------------ 5
    print()
    print("5. Aplicacao PARCIAL: aprova e aplica %d das %d"
          % (QUANTOS_APLICAR_NA_1A_LEVA, QUANTOS_DERIVAR))
    mapa = {v.a: pontas.obter(v.a), v.b: pontas.obter(v.b)}
    leva1 = [o for o in ords if o["chave"] in alvos][:QUANTOS_APLICAR_NA_1A_LEVA]
    vinculo_fila.decidir(v, [o["id"] for o in leva1], aprovar=True, quem="teste-lote")
    t0 = time.monotonic()
    res = vinculo_fila.aplicar(v, mapa, [o["id"] for o in leva1], dry_run=False)
    print("   %.0fs   %s" % (time.monotonic() - t0,
                             {k: x for k, x in res.items() if k != "detalhes"}))
    ck("aplicou a leva", res["aplicadas"], QUANTOS_APLICAR_NA_1A_LEVA)
    ck("sem falha", res["falhas"], 0)
    restantes = [o for o in vinculo_fila.listar(v, "aguardando_aprovacao")
                 if o["chave"] in alvos]
    ck("as outras continuam pendentes", len(restantes),
       QUANTOS_DERIVAR - QUANTOS_APLICAR_NA_1A_LEVA)

    # ------------------------------------------------------------------ 6
    print()
    print("6. Estado intermediario: 5 acertados, 7 ainda divergentes")
    rel = monitor.rodar(v, enfileirar=True)
    r = rel["resumo"]
    print("   %s" % {k: x for k, x in r.items() if x})
    ck("os 5 aplicados sairam da divergencia",
       r.get("igual", 0) >= QUANTOS_APLICAR_NA_1A_LEVA, True)
    ck("nao reabriu ordem para os 5",
       len([o for o in vinculo_fila.listar(v, "aguardando_aprovacao")
            if o["chave"] in alvos]),
       QUANTOS_DERIVAR - QUANTOS_APLICAR_NA_1A_LEVA)

    # ------------------------------------------------------------------ 7
    print()
    print("7. Aplica o resto")
    resto = [o for o in vinculo_fila.listar(v, "aguardando_aprovacao")
             if o["chave"] in alvos]
    vinculo_fila.decidir(v, [o["id"] for o in resto], aprovar=True, quem="teste-lote")
    t0 = time.monotonic()
    res = vinculo_fila.aplicar(v, mapa, [o["id"] for o in resto], dry_run=False)
    print("   %.0fs   %s" % (time.monotonic() - t0,
                             {k: x for k, x in res.items() if k != "detalhes"}))
    ck("aplicou o resto", res["aplicadas"], len(resto))

    # ------------------------------------------------------------------ 8
    print()
    print("8. Convergencia: o espelho bate com producao nos 12")
    depois = situacoes(ap, alvos)
    verdade = situacoes(rr, [par[a] for a in alvos])
    batem = sum(1 for a in alvos
                if vinculo.norm(depois[a]) == vinculo.norm(verdade[str(par[a])]))
    ck("os %d convergiram" % QUANTOS_DERIVAR, batem, QUANTOS_DERIVAR)

    # ------------------------------------------------------------------ 9
    print()
    print("9. Sem eco e idempotente")
    rel = monitor.rodar(v, enfileirar=True)
    r = rel["resumo"]
    print("   %s" % {k: x for k, x in r.items() if x})
    ck("nenhuma ordem nova", rel["fila"]["novas"], 0)
    ck("nada pendente dos alvos",
       [o["chave"] for o in vinculo_fila.listar(v, "aguardando_aprovacao")
        if o["chave"] in alvos], [])
    ck("reaplicar nao faz nada",
       vinculo_fila.aplicar(v, mapa, dry_run=False)["aplicadas"], 0)

    print()
    print("=" * 98)
    print("tempo total: %.0fs" % (time.monotonic() - t_ini))
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - o lote fecha: deteccao exata dos %d, aplicacao parcial sem"
              % QUANTOS_DERIVAR)
        print("confusao, convergencia e nenhum eco. Producao nao foi tocada.")
    print("=" * 98)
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

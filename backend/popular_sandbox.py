# -*- coding: utf-8 -*-
"""backend/popular_sandbox.py - cria atividade e etapa nos processos do sandbox.

Serve para o teste do sincronizador: precisa haver MUDANCA de um lado para o outro
lado poder acusa-la. Criar uma etapa muda a fase corrente do processo, que e' campo
comparavel; criar atividade nao muda o processo em si, mas povoa a entidade
'atividades' para o vinculo dela.

SO NO AMBIENTE DE APRESENTACAO. Rodar isto contra rrodrigues ou seeaconce encheria o
acervo de um escritorio com atividade de mentira - e atividade gera prazo, que gera
alerta para gente de verdade.

Tudo que sai daqui vai marcado com [TESTE TRANSPOSITOR] na descricao.
"""
from __future__ import annotations

import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

import nextt_api
import pontas

TENANT = "apresentacao"
IDS = list(range(10585, 10622))          # os 37 importados


def ingredientes(cli) -> dict:
    """Valores REAIS do ambiente, lidos de um registro que ja existe.

    Adivinhar nome de endpoint para tipo de atividade nao deu em nada (8 candidatos,
    8 erros). Ler de uma atividade existente deu na primeira: idTipoEvento=51,
    user=7, idUnidade=1. Quando a API nao publica o catalogo, o dado publica.
    """
    d = cli._req("POST", "/api/ProcessoEvento/DatatableDashboard", json={
        "escritorio": cli.slug, "draw": 1, "start": 0, "length": 5,
        "order": [{"column": 0, "dir": "desc"}],
        "search": {"value": "", "regex": False},
        "columns": [{"data": "id", "name": "", "orderable": True,
                     "searchable": True, "search": {"value": "", "regex": False}}]})
    a = (d.get("data") or [{}])[0]
    fase = None
    f = cli._req("GET", "/api/ProcessoFaseProcessual/Select2/%s" % cli.slug)
    for r in (f.get("results") or []):
        if str(r.get("id")) not in ("0", "-1"):
            fase = r
            break
    return {"tipo_evento": a.get("idTipoEvento"), "user": a.get("idUsuario") or a.get("user"),
            "unidade": a.get("idUnidade"), "fase": fase}


def main() -> int:
    if TENANT != "apresentacao":
        print("este script so roda em apresentacao")
        return 1
    cli = nextt_api.NexttClient(TENANT, timeout=180)
    cli.ensure_auth()
    p = pontas.PontaNextt(TENANT)
    esc = p._escritor()
    esc.autenticar()

    ing = ingredientes(cli)
    print("ingredientes do ambiente: %s" % {k: (v if not isinstance(v, dict) else v.get("id"))
                                            for k, v in ing.items()})
    if not all((ing["tipo_evento"], ing["user"], ing["fase"])):
        print("faltou ingrediente")
        return 1

    marca = time.strftime("%Y-%m-%d %H:%M")
    hoje = time.strftime("%Y-%m-%d")
    prazo = time.strftime("%Y-%m-%d", time.localtime(time.time() + 15 * 86400))

    print()
    print("=" * 90)
    print("CRIANDO 1 ATIVIDADE + 1 ETAPA em cada um dos %d processos" % len(IDS))
    print("=" * 90)
    at_ok = at_erro = et_ok = et_erro = 0
    primeiros_erros = []

    for i, pid in enumerate(IDS, 1):
        # ---- atividade
        try:
            r = esc.criar_atividade({
                "processosVinculo": [pid],
                "processoEventoTipo": ing["tipo_evento"],
                "data": hoje + " 09:00",
                "equipeAtividade": [ing["user"]],
                "unidade": ing["unidade"],
                "descricao": "[TESTE TRANSPOSITOR] atividade criada em %s" % marca,
            }, dry_run=False, idempotency_key="ativ-%s-%s" % (pid, hoje))
            if r.get("ok"):
                at_ok += 1
            else:
                at_erro += 1
                if len(primeiros_erros) < 3:
                    primeiros_erros.append(("atividade", pid,
                                            str(r.get("mensagem") or r.get("erros_validacao")
                                                or r.get("erro"))[:110]))
        except Exception as e:
            at_erro += 1
            if len(primeiros_erros) < 3:
                primeiros_erros.append(("atividade", pid, str(e)[:110]))

        # ---- etapa (muda a FASE do processo: e' o que o sincronizador vai ver)
        try:
            r = esc.criar_etapa({
                "processo": pid,
                "processoFaseProcessual": ing["fase"]["id"],
                "user": ing["user"],
                "dataPrazoEtapa": prazo,
                "descricao": "[TESTE TRANSPOSITOR] etapa criada em %s" % marca,
                "tipoOperacao": "inserir",
            }, dry_run=False, idempotency_key="etapa-%s-%s" % (pid, hoje))
            if r.get("ok"):
                et_ok += 1
            else:
                et_erro += 1
                if len(primeiros_erros) < 6:
                    primeiros_erros.append(("etapa", pid,
                                            str(r.get("mensagem") or r.get("erros_validacao")
                                                or r.get("erro"))[:110]))
        except Exception as e:
            et_erro += 1
            if len(primeiros_erros) < 6:
                primeiros_erros.append(("etapa", pid, str(e)[:110]))

        if i % 10 == 0:
            print("   %d/%d  atividades ok=%d erro=%d | etapas ok=%d erro=%d"
                  % (i, len(IDS), at_ok, at_erro, et_ok, et_erro))

    print()
    print("atividades: %d criadas, %d falharam" % (at_ok, at_erro))
    print("etapas    : %d criadas, %d falharam" % (et_ok, et_erro))
    if primeiros_erros:
        print()
        print("primeiros erros:")
        for tipo, pid, msg in primeiros_erros:
            print("   %-10s proc %-7s %s" % (tipo, pid, msg))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

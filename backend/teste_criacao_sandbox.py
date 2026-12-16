# -*- coding: utf-8 -*-
"""backend/teste_criacao_sandbox.py - criacao de VERDADE, no ambiente de apresentacao.

O teste_criacao.py prova a maquina de estados com ponta falsa. Este prova o resto:
que o payload e' aceito pelo NEXTT real, que o id volta, que o par nasce, e que a
busca por evidencia encontra o que acabou de ser criado.

POR QUE SO' AQUI

'apresentacao' e' sandbox (Felipe, 2026-08-31: "nele podemos fazer o que quisermos").
Rodar isto contra rrodrigues ou seeaconce criaria processo de mentira no acervo de
um escritorio - e apagar depois nao desfaz o id consumido nem o log.

O QUE ELE CRIA

Um processo por execucao, com CNJ sintetico marcado (prefixo 9999) e cliente
existente do proprio ambiente. Fica no acervo de apresentacao; se incomodar, da'
para excluir pela tela.

DIFERENCA MEDIDA DO AMBIENTE (2026-08-31)

O Datatable de processo responde 400 em apresentacao - 'Unknown column
processo.numero_busca'. Schema diferente do de producao. Por isso a busca por
evidencia usa Select2Detail, que funciona nos dois.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import criacao
import nextt_api
import pares
import pontas
import vinculo

TENANT = "apresentacao"
falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-50s %s" % (rot, obtido))
    else:
        print("   FALHA %-50s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


def _primeiro_real(cli, endpoint):
    """Primeiro item de um Select2 que nao seja o placeholder 'Todos'/'Sem ...'."""
    d = cli._req("GET", endpoint % cli.slug)
    for r in (d.get("results") or []):
        if str(r.get("id")) not in ("0", "-1"):
            return r
    return None


def main() -> int:
    if TENANT not in __import__("config").TENANTS:
        print("tenant '%s' nao configurado" % TENANT)
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="sandbox_"))
    criacao.DIR = tmp
    pares.DIR = tmp
    VID = "sandbox"

    print("=" * 96)
    print("CRIACAO REAL NO AMBIENTE DE APRESENTACAO")
    print("=" * 96)

    cli = nextt_api.NexttClient(TENANT, timeout=120)
    cli.ensure_auth()
    p = pontas.PontaNextt(TENANT)
    pontas.registrar(p)

    # ---------------------------------------------------- ingredientes do payload
    print()
    print("1. IDs reais do ambiente")
    tipo = _primeiro_real(cli, "/api/ProcessoTipoAcao/Select2/%s")
    sit = _primeiro_real(cli, "/api/ProcessoSituacao/Select2/%s")
    uni = _primeiro_real(cli, "/api/Unidade/Select2/%s")
    etapa = _primeiro_real(cli, "/api/ProcessoFaseProcessual/Select2/%s")
    advogado = next(iter(cli.iter_pessoas(4)), None)
    cliente = None
    d = cli._req("GET", "/api/Pessoa/ClienteSelect2Detail/%s?term=" % cli.slug)
    for r in (d.get("results") or []):
        if str(r.get("id")) not in ("0", "-1"):
            cliente = r
            break
    for rot, v in (("tipoAcao", tipo), ("situacao", sit), ("unidade", uni),
                   ("etapa", etapa), ("advogado", advogado), ("cliente", cliente)):
        print("   %-10s id=%-6s %s" % (rot, (v or {}).get("id"),
                                       str((v or {}).get("text"))[:44]))
    if not all((tipo, sit, uni, etapa, advogado, cliente)):
        print("   faltou ingrediente - nao da' para montar o payload")
        return 1

    # CNJ sintetico e reconhecivel. O ano/serial variam para nao colidir entre rodadas.
    marca = time.strftime("%H%M%S")
    # SEM CNJ de proposito: em apresentacao o campo 'numero' faz o backend consultar
    # processo.numero_busca, coluna que nao existe naquele banco (HTTP 400). Medido
    # em 2026-08-31. Sem numero, a criacao passa - e e' o caso real de 35% do acervo
    # do SEEACONCE, que sao procedimentos sem numero judicial.
    cnj = ""
    print()
    print("2. Processo de teste SEM CNJ (o ambiente rejeita 'numero': schema)")

    payload = {
        "numero": cnj,
        "aberto": time.strftime("%Y-%m-%d"),
        "tipoAcao": tipo["id"],
        "situacao": sit["id"],
        "unidade": uni["id"],
        "processoFaseProcessual": etapa["id"],
        "advogados": [advogado["id"]],
        "listaClienteQualificacao": [{"idPessoa": cliente["id"],
                                      "idProcessoQualificacaoPartes": 1}],
        "observacoesProcesso": ("<p>TESTE AUTOMATICO do Transpositor - vinculo/criacao. "
                                "Criado em %s. Pode apagar.</p>"
                                % time.strftime("%Y-%m-%d %H:%M")),
    }
    assinatura = {"cnj": None, "id_cliente_destino": str(cliente["id"]),
                  "tipo_acao": tipo["text"], "aberto": payload["aberto"]}

    # --------------------------------------------------------------- 3. o portao
    print()
    print("3. Portao: planejar -> aprovar -> executar")
    f = criacao.Fila(VID)
    r = f.planejar("processos", "ORIGEM-%s" % marca, "origem_falsa", p.id,
                   {"cliente": cliente["text"]}, assinatura, payload,
                   lado_origem="a")
    ck("intencao planejada", r["acao"], "planejada")
    iid = r["intencao"]["id"]
    ck("dry_run nao cria", f.executar([iid], dry_run=False)["criadas"], 0)
    f.decidir([iid], aprovar=True)
    res = f.executar([iid], dry_run=True)
    ck("dry_run apos aprovar tambem nao cria", res["criadas"], 0)

    # ------------------------------------------------------------- 4. criar de fato
    print()
    print("4. Criando no NEXTT (apresentacao)")
    t0 = time.monotonic()
    res = f.executar([iid], dry_run=False)
    print("   %.1fs  ->  %s" % (time.monotonic() - t0,
                                {k: v for k, v in res.items() if k != "detalhes"}))
    if res.get("detalhes"):
        for d_ in res["detalhes"][:3]:
            print("   detalhe: %s" % str(d_)[:150])

    fila2 = criacao.Fila(VID)
    it = fila2.itens[iid]
    print("   estado da intencao: %s" % it["estado"])

    # ------------------------------------------- 5. confirmar, por qualquer caminho
    print()
    print("5. O registro existe la', e o par foi gravado?")
    if it["estado"] == "verificar":
        print("   veio 504/timeout - e' o caso que o desenho existe para tratar")
        rec = fila2.reconciliar([iid])
        print("   reconciliacao: %s" % {k: v for k, v in rec.items() if k != "detalhes"})
        it = criacao.Fila(VID).itens[iid]
        print("   estado apos reconciliar: %s" % it["estado"])

    achado = it.get("id_destino")
    ck("a criacao devolveu um id", bool(achado), True)
    # confirma pelo Select2Detail, que e' a via de evidencia que funciona neste ambiente
    if achado:
        res = (cli._req("GET", "/api/Processo/Select2Detail/%s/Todos?term=%s"
                        % (cli.slug, achado)).get("results") or [])
        ck("o processo EXISTE no ambiente agora",
           any(str(x.get("id")) == str(achado) for x in res), True)
    tab = pares.Tabela(VID)
    par = tab.de_a("processos", "ORIGEM-%s" % marca)
    ck("par gravado", bool(par), True)
    if par:
        ck("par aponta para o id que existe la'", str(par), str(achado))
        ck("metodo do par", tab.por_a[("processos", "ORIGEM-%s" % marca)]["como"],
           "criacao")

    # -------------------------------------------------- 6. nao cria de novo
    print()
    print("6. Reexecutar nao cria duplicata")
    res2 = criacao.Fila(VID).executar([iid], dry_run=False)
    ck("nao havia mais nada aprovado", res2["criadas"], 0)

    print()
    print("   processo de teste criado no ambiente: id %s" % achado)
    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 96)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - o caminho inteiro funciona contra o NEXTT de verdade:")
        print("portao, criacao, id de volta, par gravado e busca por evidencia.")
    print("=" * 96)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

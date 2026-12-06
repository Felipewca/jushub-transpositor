# -*- coding: utf-8 -*-
"""O orquestrador inteiro sobre PROCESSOS REAIS do cerebro.

O teste unitario prova o motor com pontas falsas. Falta o monitor.rodar: leitura,
guarda de queda suspeita, comparacao, enfileiramento, gravacao da memoria.

Montagem: as duas pontas sao o MESMO cerebro, limitado as N primeiras linhas, e a
ponta B recebe perturbacoes CONHECIDAS. E' o unico jeito de ter gabarito com dado
real - sem ele so daria para perguntar ao motor se ele acha que acertou, que e' a
heuristica circular do CLAUDE.md 0.3.

Foi este teste que derrubou a primeira versao do modulo: com 'base acordada' as 5
divergencias plantadas ficavam para sempre sem atribuicao, porque a base so guardava
linha que ja concordava.
"""
from __future__ import annotations

import itertools
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, r"D:\ACOMPANHAMENTO DE PROCESSOS\docs\referencias\TRANSPOSITOR DE DADOS\backend")
sys.stdout.reconfigure(encoding="utf-8")

import monitor
import pontas
import vinculo
import vinculo_fila

N = 250
falhas = []


def checar(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-46s %s" % (rot, obtido))
    else:
        print("   FALHA %-46s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


class Fatia:
    """Uma fatia do cerebro real, perturbada de forma conhecida."""

    def __init__(self, pid, regs):
        self.id = pid
        self._regs = regs

    def entidades(self):
        return ("processos",)

    def ler(self, entidade):
        for r in self._regs:
            yield dict(r)

    def escrever(self, entidade, chave, campos):
        for r in self._regs:
            if r["_chave"] == chave:
                r.update(campos)
                return {"ok": True}
        raise KeyError(chave)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="vreal_"))
    vinculo.DIR = tmp
    vinculo_fila.DIR = tmp

    print("=" * 92)
    print("ORQUESTRADOR SOBRE DADOS REAIS (%d processos do cerebro)" % N)
    print("=" * 92)

    cer = pontas.PontaCerebro("R.RODRIGUES")
    a_regs = [dict(r) for r in itertools.islice(cer.ler("processos"), N)]
    print("lidos do cerebro: %d processos" % len(a_regs))

    b_regs = [dict(r) for r in a_regs]
    for r in b_regs[:5]:                       # 5 divergentes
        r["fase"] = "FASE_TROCADA_DE_PROPOSITO"
    removidos = {r["_chave"] for r in b_regs[5:8]}
    b_regs = [r for r in b_regs if r["_chave"] not in removidos]      # 3 so em A
    for i in range(2):                                                # 2 so em B
        b_regs.append({"_chave": "99999999999999999%02d" % i, "fase": "X",
                       "situacao": "Y", "encerramento": None})

    pontas.registrar(Fatia("A", a_regs))
    pontas.registrar(Fatia("B", b_regs))
    v = vinculo.Vinculo(nome="real", a="A", b="B", entidade="processos",
                        campos=("fase", "situacao", "encerramento"))

    print()
    print("1. Primeira passada - nao ha' memoria de nenhum lado")
    rel = monitor.rodar(v, enfileirar=True)
    res = rel["resumo"]
    print("   %s" % {k: x for k, x in res.items() if x})
    checar("so_em_a (3 tirados de B)", res["so_em_a"], 3)
    checar("so_em_b (2 inventados)", res["so_em_b"], 2)
    checar("5 divergentes, sem atribuicao", res["divergente_primeira_vez"], 5)
    checar("primeira vez nao gera ordem", rel["fila"]["novas"], 0)
    checar("leu as duas pontas", len(rel["pontas"]), 2)

    print()
    print("2. Segunda passada - agora ha' memoria, e ninguem mexeu")
    rel = monitor.rodar(v, enfileirar=True)
    res = rel["resumo"]
    print("   %s" % {k: x for k, x in res.items() if x})
    checar("as 5 continuam visiveis, agora como paradas",
           res["divergente_parado"], 5)
    checar("nenhuma virou 'primeira vez' de novo",
           res.get("divergente_primeira_vez", 0), 0)
    checar("parado nao gera ordem", rel["fila"]["novas"], 0)

    print()
    print("3. A ponta A se mexe: agora da' para atribuir e propor")
    for r in a_regs[:5]:
        r["fase"] = "FASE_NOVA_DE_A"
    rel = monitor.rodar(v, enfileirar=True)
    res = rel["resumo"]
    print("   %s" % {k: x for k, x in res.items() if x})
    checar("5 atribuidos a A", res["mudou_em_a"], 5)
    checar("nao sobrou parado", res.get("divergente_parado", 0), 0)
    checar("5 ordens", rel["fila"]["novas"], 5)

    print()
    print("4. Rodar de novo: nada novo, e as 5 ordens seguem esperando")
    rel2 = monitor.rodar(v, enfileirar=True)
    res2 = rel2["resumo"]
    print("   %s" % {k: x for k, x in res2.items() if x})
    checar("nenhuma ordem nova", rel2["fila"]["novas"], 0)
    # A rodada 3 gravou a observacao, entao agora ninguem se mexeu e a linha volta a
    # 'parado' - correto, e por isso nenhuma ordem chega a ser TENTADA (ja_existiam=0).
    # O que precisa continuar verdade e' a fila: as 5 seguem la', esperando decisao.
    checar("volta a parado (ninguem mexeu desde a ultima)", res2["divergente_parado"], 5)
    checar("as 5 ordens continuam na fila",
           len(vinculo_fila.listar(v, "aguardando_aprovacao")), 5)

    print()
    print("5. Direcao da ordem")
    o = vinculo_fila.listar(v, "aguardando_aprovacao")[0]
    checar("destino e' a ponta que NAO se mexeu", o["para"], "B")
    checar("valor proposto e' o novo de A", o["valor_novo"], "FASE_NOVA_DE_A")
    checar("valor atual do destino", o["valor_atual"], "FASE_TROCADA_DE_PROPOSITO")

    print()
    print("6. Guarda: ponta que entrega bem menos aborta a rodada")
    pontas.registrar(Fatia("B", b_regs[:20]))
    rel3 = monitor.rodar(v, enfileirar=True)
    checar("marcou como parcial", rel3["parcial"], True)
    checar("nao comparou nada", "resumo" not in rel3, True)
    print("   motivo: %s" % (rel3["erros"][0][:92] if rel3["erros"] else "-"))

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 92)
    if falhas:
        print("REPROVADO - %d falha(s): %s" % (len(falhas), "; ".join(falhas)))
    else:
        print("APROVADO - o orquestrador acerta sobre dado real: divergencia sem")
        print("atribuicao nao vira ordem, divergencia parada continua visivel, e a")
        print("guarda de leitura parcial abortou em vez de inventar divergencia.")
    print("=" * 92)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

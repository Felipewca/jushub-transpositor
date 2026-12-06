# -*- coding: utf-8 -*-
"""O que acontece quando o MESMO registro tem mais de um campo diferente?

Tres cenarios, todos sobre o mesmo id, para responder com evidencia em vez de
leitura de codigo:

  1. dois campos movidos no MESMO lado
  2. um campo movido em A, outro movido em B (campos diferentes)
  3. um campo movido em A, outro apenas DIVERGENTE E PARADO
  4. o mesmo campo movido nos dois lados (conflito)
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, "backend")

import vinculo
import vinculo_fila

tmp = Path(tempfile.mkdtemp())
vinculo.DIR = tmp
vinculo_fila.DIR = tmp

V = vinculo.Vinculo(nome="teste-multi", a="pa", b="pb", entidade="processos",
                    chave="padrao", campos=("situacao", "fase", "cliente"))


def mapa(regs):
    return {r["_chave"]: r for r in regs}


def rodar(titulo, a, b, memoria, autoridade=None):
    v = V
    if autoridade is not None:
        v = vinculo.Vinculo(nome=V.nome, a=V.a, b=V.b, entidade=V.entidade,
                            chave=V.chave, campos=V.campos, autoridade=autoridade)
    # limpa a fila entre cenarios
    for f in tmp.glob("fila_*.jsonl"):
        f.unlink()
    dif = vinculo.comparar(v, mapa(a), mapa(b), memoria)
    r = vinculo_fila.enfileirar(v, dif)
    ordens = vinculo_fila.listar(v, "aguardando_aprovacao")
    print()
    print("=" * 78)
    print(titulo)
    print("=" * 78)
    for chave, d in dif.items():
        print("  registro %s  ->  categoria do REGISTRO: %s" % (chave, d["categoria"]))
        for campo, det in d["campos"].items():
            print("     campo %-10s A=%-12s B=%-12s quem se mexeu: %s"
                  % (campo, det["a"], det["b"], det["quem"]))
    print("  ordens geradas: %d" % len(ordens))
    for o in ordens:
        print("     campo %-10s grava %-12s em %s   (motivo: %s)"
              % (o["campo"], o["valor_novo"], o["para"], o["motivo"]))
    return dif, ordens


# ------------------------------------------------------------------ cenario 1
a = [{"_chave": "1", "situacao": "NOVA", "fase": "NOVA_FASE", "cliente": "X"}]
b = [{"_chave": "1", "situacao": "VELHA", "fase": "VELHA_FASE", "cliente": "X"}]
mem = {"1": {"a": {"situacao": "VELHA", "fase": "VELHA_FASE", "cliente": "X"},
             "b": {"situacao": "VELHA", "fase": "VELHA_FASE", "cliente": "X"}}}
rodar("1. DOIS campos movidos no MESMO lado (A)", a, b, mem)

# ------------------------------------------------------------------ cenario 2
a2 = [{"_chave": "1", "situacao": "NOVA", "fase": "IGUAL", "cliente": "X"}]
b2 = [{"_chave": "1", "situacao": "VELHA", "fase": "IGUAL", "cliente": "Y"}]
mem2 = {"1": {"a": {"situacao": "VELHA", "fase": "IGUAL", "cliente": "X"},
              "b": {"situacao": "VELHA", "fase": "IGUAL", "cliente": "X"}}}
rodar("2. campo 'situacao' movido em A, campo 'cliente' movido em B", a2, b2, mem2)

# ------------------------------------------------------------------ cenario 3
a3 = [{"_chave": "1", "situacao": "NOVA", "fase": "F_A", "cliente": "X"}]
b3 = [{"_chave": "1", "situacao": "VELHA", "fase": "F_B", "cliente": "X"}]
# 'fase' ja divergia antes e NINGUEM mexeu nela; so 'situacao' se moveu em A
mem3 = {"1": {"a": {"situacao": "VELHA", "fase": "F_A", "cliente": "X"},
              "b": {"situacao": "VELHA", "fase": "F_B", "cliente": "X"}}}
rodar("3. 'situacao' movida em A + 'fase' divergente e PARADA", a3, b3, mem3)

# ------------------------------------------------------------------ cenario 4
a4 = [{"_chave": "1", "situacao": "DE_A", "fase": "F", "cliente": "X"}]
b4 = [{"_chave": "1", "situacao": "DE_B", "fase": "F", "cliente": "X"}]
mem4 = {"1": {"a": {"situacao": "ORIG", "fase": "F", "cliente": "X"},
              "b": {"situacao": "ORIG", "fase": "F", "cliente": "X"}}}
rodar("4. o MESMO campo movido nos DOIS lados (conflito)", a4, b4, mem4)

# ------------------------------------------------------------------ cenario 5
a5 = [{"_chave": "1", "situacao": "ESPELHO", "fase": "F", "cliente": "X"}]
b5 = [{"_chave": "1", "situacao": "PRODUCAO", "fase": "F", "cliente": "X"}]
mem5 = {"1": {"a": {"situacao": "ESPELHO", "fase": "F", "cliente": "X"},
              "b": {"situacao": "PRODUCAO", "fase": "F", "cliente": "X"}}}
rodar("5. divergente e PARADO, COM autoridade declarada (situacao -> b)",
      a5, b5, mem5, autoridade={"situacao": "b"})

shutil.rmtree(tmp, ignore_errors=True)

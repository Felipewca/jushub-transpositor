# -*- coding: utf-8 -*-
"""Coleta (SO LEITURA) as listas completas de processos e pessoas dos 3 ambientes para analise. Guarda em data/kb_cache/ (git ignora data/)."""
import json
import sys
import time
from pathlib import Path

R = Path(__file__).resolve().parents[2]   # raiz do Transpositor
sys.path.insert(0, str(R / "backend"))
sys.stdout.reconfigure(encoding="utf-8")
from nextt_api import NexttClient

OUT = R / "data" / "kb_cache"
OUT.mkdir(parents=True, exist_ok=True)
for amb in ("sintracondce", "seeaconce", "rrodrigues"):
    c = NexttClient(amb, timeout=120)
    assert c.valida_login(), amb
    t0 = time.time()
    procs, vistos = [], set()
    for fin in (False, True):
        for r in c.iter_processos(finalizados=fin):
            if r["id"] not in vistos:
                vistos.add(r["id"])
                r["_finalizado"] = fin
                procs.append(r)
    (OUT / ("%s_processos.json" % amb)).write_text(json.dumps(procs, ensure_ascii=False), encoding="utf-8")
    print("%s: %d processos em %.0fs" % (amb, len(procs), time.time() - t0)); sys.stdout.flush()
    if amb == "rrodrigues":
        continue          # do destino so interessam os processos com par; nao se le a base de pessoas
    for tp, nome in ((1, "clientes"), (2, "partes")):
        t0 = time.time()
        rows = list(c.iter_pessoas(tp))
        (OUT / ("%s_%s.json" % (amb, nome))).write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        print("%s: %d %s em %.0fs | chaves: %s" % (amb, len(rows), nome, time.time() - t0, sorted(rows[0].keys())[:40] if rows else "-")); sys.stdout.flush()
print("FIM")

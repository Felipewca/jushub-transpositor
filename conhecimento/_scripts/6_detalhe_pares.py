# -*- coding: utf-8 -*-
"""Detalhe dos PARES correlacionados (so leitura): item, anexos, fichas e pessoas nos dois lados."""
import json
import sys
import time
from pathlib import Path

R = Path(__file__).resolve().parents[2]   # raiz do Transpositor
sys.path.insert(0, str(R / "backend"))
sys.stdout.reconfigure(encoding="utf-8")
from nextt_api import NexttClient

C = R / "data" / "kb_cache"
cf = json.loads((C / "corr_final.json").read_text(encoding="utf-8"))
dest_cli = NexttClient("rrodrigues", timeout=90)
assert dest_cli.valida_login()
LIM = {"seeaconce": 45, "sintracondce": 45}


def ler(c, pid):
    reg = {}
    for nome, fn in (("item", c.processo_item), ("anexos", c.processo_anexos), ("fichas", c.fichas_cruas)):
        try:
            reg[nome] = fn(pid)
        except Exception as e:
            reg["erro_" + nome] = str(e)[:100]
    return reg


def pessoa(c, it, chave):
    out = []
    for x in (it.get(chave) or [])[:2]:
        pid = x.get("idPessoa") or x.get("id")
        if pid:
            try:
                out.append(c.pessoa_item(pid))
            except Exception:
                pass
    return out


for amb in ("sintracondce", "seeaconce"):
    oc = NexttClient(amb, timeout=90)
    assert oc.valida_login(), amb
    pares = [(int(k), v) for k, v in cf[amb]["pares"].items() if isinstance(v["destino"], int) and v["confianca"] in ("certa", "alta")]
    pares.sort(key=lambda p: (p[1]["confianca"] != "certa", -p[0]))      # certas primeiro, mais novas primeiro
    pares = pares[:LIM[amb]]
    saida, t0 = [], time.time()
    for oid, v in pares:
        reg = {"origem_id": oid, "destino_id": v["destino"], "confianca": v["confianca"], "metodos": v["metodos"]}
        reg["origem"] = ler(oc, oid)
        reg["destino"] = ler(dest_cli, v["destino"])
        io, idn = reg["origem"].get("item") or {}, reg["destino"].get("item") or {}
        reg["pessoas_origem"] = {"clientes": pessoa(oc, io, "clientes"), "partes": pessoa(oc, io, "partesContrarias")}
        reg["pessoas_destino"] = {"clientes": pessoa(dest_cli, idn, "clientes"), "partes": pessoa(dest_cli, idn, "partesContrarias")}
        saida.append(reg)
    (C / ("detalhe_pares_%s.json" % amb)).write_text(json.dumps(saida, ensure_ascii=False), encoding="utf-8")
    print("%s: %d pares detalhados em %.0fs" % (amb, len(saida), time.time() - t0)); sys.stdout.flush()
print("FIM")

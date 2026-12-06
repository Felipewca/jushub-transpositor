# -*- coding: utf-8 -*-
"""Correlacao FINAL origem -> rrodrigues: referencia explicita nas observacoes + CNJ + conteudo. Offline (cache)."""
import collections
import html
import json
import re
import sys
import unicodedata
from pathlib import Path

R = Path(__file__).resolve().parents[2]   # raiz do Transpositor
sys.stdout.reconfigure(encoding="utf-8")
C = R / "data" / "kb_cache"


def n_(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def sem_pref(s):
    return n_(re.sub(r"^\s*\([^)]*\)\s*", "", str(s or "")))


def plain(v):
    return n_(html.unescape(re.sub(r"<[^>]+>", " ", str(v or ""))))


def digs(v):
    return re.sub(r"\D", "", str(v or ""))


STOP = set("DE DA DO DAS DOS E A O EM NO NA NOS NAS COM POR PARA QUE UM UMA AO AOS SE OU AS OS".split())


def toks(s):
    return {t for t in re.findall(r"[A-Z0-9]{3,}", s) if t not in STOP}


def jacc(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


# referencia explicita: "REF AO ID 66 DO SINTRACONDCE", "RELATIVO AO ID 12 DO SEEACONCE", "REAUTUACAO DO ID 5. RELATIVO AO ID 12 DO SEEACONCE"
RE_REF = re.compile(r"\bID\s*(?:N[ºO°]?\s*)?(\d{1,6})\s*(?:D[OAE]S?\s+)?(?:SISTEMA\s+)?(SEEACONCE|SINTRACONDCE)", re.I)
RE_REF2 = re.compile(r"\b(SEEACONCE|SINTRACONDCE)\b[^.]{0,25}?\bID\s*(?:N[ºO°]?\s*)?(\d{1,6})", re.I)
ALIAS_CLI = {"SINTRACONDCE": "SINDICATO DOS TRABALHADORES DE CONDOMÍNIOS COMERCIAIS E RESIDENCIAIS DO ESTADO DO CEARÁ"}


def refs_de(d):
    t = plain(d.get("observacoesProcesso"))
    out = []
    for m in RE_REF.finditer(t):
        out.append((m.group(2).upper(), int(m.group(1))))
    if not out:
        for m in RE_REF2.finditer(t):
            out.append((m.group(1).upper(), int(m.group(2))))
    return out


def main():
    dest = json.loads((C / "rrodrigues_processos.json").read_text(encoding="utf-8"))
    D = {d["id"]: d for d in dest}
    por_ref = collections.defaultdict(list)
    for d in dest:
        for amb, oid in refs_de(d):
            por_ref[(amb.lower(), oid)].append(d["id"])
    por_cnj = collections.defaultdict(list)
    for d in dest:
        if len(digs(d.get("numero"))) == 20:
            por_cnj[digs(d.get("numero"))].append(d["id"])
    resultado = {}
    for amb in ("seeaconce", "sintracondce"):
        orig = json.loads((C / ("%s_processos.json" % amb)).read_text(encoding="utf-8"))
        O = {o["id"]: o for o in orig}
        cand_col = [d for d in dest if (("SEEACONCE" in str(d.get("colaborador") or "").upper()) if amb == "seeaconce" else
                                        ("SINDICATO DOS TRABALHADORES DE CONDOMINIO" in str(d.get("colaborador") or "").upper()))]
        cand_tok = {d["id"]: toks(plain(d.get("observacoesProcesso"))) for d in cand_col}
        linhas = {}
        for oid, o in O.items():
            metodos = collections.defaultdict(set)
            for did in por_ref.get((amb, oid), []):
                metodos["referencia"].add(did)
            c = digs(o.get("numero"))
            if len(c) == 20:
                for did in por_cnj.get(c, []):
                    metodos["cnj"].add(did)
            ot = toks(plain(o.get("observacoesProcesso")))
            if len(plain(o.get("observacoesProcesso"))) >= 40:
                cli = ALIAS_CLI.get(sem_pref(o.get("cliente")), sem_pref(o.get("cliente")))
                for d in cand_col:
                    j = jacc(ot, cand_tok[d["id"]])
                    if j >= 0.85 and (sem_pref(d.get("cliente")) == cli or sem_pref(d.get("parteAdversa")) == sem_pref(o.get("parteAdversa"))):
                        metodos["conteudo"].add(d["id"])
            if metodos:
                linhas[oid] = {k: sorted(v) for k, v in metodos.items()}
        # consolida
        final, conflitos = {}, []
        for oid, m in linhas.items():
            todos = collections.Counter(did for v in m.values() for did in v)
            melhor, votos = todos.most_common(1)[0]
            ids_dist = set(todos)
            if len(m) >= 2 and len(ids_dist) == 1:
                conf = "certa"                       # dois metodos independentes apontam o mesmo processo
            elif len(m) >= 2 and votos >= 2:
                conf = "alta"
            elif "referencia" in m and len(m["referencia"]) == 1:
                conf = "alta"
            elif "cnj" in m and len(m["cnj"]) == 1:
                conf = "alta"
            else:
                conf = "media"
            if len(ids_dist) > 1 and not (len(m) >= 2 and votos >= 2 and len(m.get("referencia", [])) > 1):
                conflitos.append((oid, m))
            final[oid] = {"destino": sorted(ids_dist) if len(ids_dist) > 1 else melhor, "metodos": sorted(m), "confianca": conf}
        cont = collections.Counter(v["confianca"] for v in final.values())
        met = collections.Counter(tuple(v["metodos"]) for v in final.values())
        multi = sum(1 for v in final.values() if isinstance(v["destino"], list))
        print("\n==", amb, "| origem", len(O), "| correlacionados", len(final), dict(cont), "| por metodo:", {"+".join(k): c for k, c in met.items()}, "| 1 origem -> varios destinos:", multi, "| conflitos:", len(conflitos))
        sem = [oid for oid in O if oid not in final]
        print("   sem correspondente no rrodrigues:", len(sem), "| deles com CNJ:", sum(1 for x in sem if len(digs(O[x].get("numero"))) == 20))
        # refs que apontam para id inexistente / cliente nao confere
        for amb2, oid in [k for k in por_ref if k[0] == amb and k[1] not in O]:
            print("   referencia a id que nao existe na origem:", oid, "->", por_ref[(amb2, oid)])
        resultado[amb] = {"origem_total": len(O), "correlacionados": len(final), "confianca": dict(cont), "metodos": {"+".join(k): c for k, c in met.items()},
                          "sem_par": len(sem), "pares": {str(k): v for k, v in final.items()}, "conflitos": [[o, m] for o, m in conflitos]}
        for oid, m in conflitos[:5]:
            print("   CONFLITO", oid, m)
    (C / "corr_final.json").write_text(json.dumps(resultado, ensure_ascii=False), encoding="utf-8")


main()

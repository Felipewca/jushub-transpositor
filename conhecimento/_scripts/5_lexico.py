# -*- coding: utf-8 -*-
"""Lexico e padroes de redacao das observacoes (origem x destino) nos pares correlacionados. So agregados."""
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


def txt(v):
    s = html.unescape(re.sub(r"</p>|<br\s*/?>|</li>", "\n", str(v or ""), flags=re.I))
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"<[^>]+>", " ", s)).strip()


def sem_pref(t):
    return re.sub(r"^\s*(?:REAUTUA[CÇ][AÃ]O DO ID \d+\.\s*)?(?:RELATIVO|REFERENTE|REF\.?)\s+AO\s+ID\s+\d+\s+D[OA]\s+\w+\.?\s*", "", t, flags=re.I)


dest = {d["id"]: d for d in json.loads((C / "rrodrigues_processos.json").read_text(encoding="utf-8"))}
cf = json.loads((C / "corr_final.json").read_text(encoding="utf-8"))
res = {}
for amb in ("seeaconce", "sintracondce"):
    orig = {o["id"]: o for o in json.loads((C / ("%s_processos.json" % amb)).read_text(encoding="utf-8"))}
    O, D = [], []
    for k, v in cf[amb]["pares"].items():
        if isinstance(v["destino"], int) and v["confianca"] in ("certa", "alta"):
            to, td = txt(orig[int(k)].get("observacoesProcesso")), sem_pref(txt(dest[v["destino"]].get("observacoesProcesso")))
            if to:
                O.append(to)
            if td:
                D.append(td)
    # todas as observacoes da origem (acervo inteiro) tambem
    todas_o = [txt(r.get("observacoesProcesso")) for r in orig.values() if txt(r.get("observacoesProcesso"))]
    res[amb] = {}
    for nome, corpus in (("origem_acervo", todas_o), ("origem_pares", O), ("destino_pares", D)):
        toks = collections.Counter()
        curtos = collections.Counter()
        verbos = collections.Counter()
        frases = 0
        pontos = collections.Counter()
        for t in corpus:
            for s in re.split(r"(?<=[.;!?])\s+|\n", t):
                s = s.strip()
                if len(s) < 3:
                    continue
                frases += 1
                w = re.findall(r"[A-Za-zÀ-ú]+", s)
                if w:
                    verbos[w[0].upper()] += 1
            for w in re.findall(r"\b[A-ZÀ-Ú][A-ZÀ-Ú0-9]{1,5}\b", t):
                curtos[w] += 1
            for w in re.findall(r"\b[A-ZÀ-Ú]{2,}\b", t):
                toks[w] += 1
            if re.search(r"\b(COBRAR|PEDIR|REQUERER|AGUARDAR|ANALISAR|VERIFICAR|SOLICITAR|PROTOCOLAR|ENVIAR|INGRESSAR)\b", t.upper()):
                pontos["tem_verbo_de_providencia"] += 1
            if re.search(r"\d{2}/\d{2}/\d{2,4}", t):
                pontos["tem_data_dd/mm/aa"] += 1
            if re.search(r"R\$\s?[\d.,]+", t):
                pontos["tem_valor_R$"] += 1
            if re.search(r"\bID\s*\d+", t, re.I):
                pontos["cita_ID"] += 1
            if re.search(r"\d{7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}", t):
                pontos["cita_CNJ"] += 1
            if t == t.upper():
                pontos["tudo_maiusculo"] += 1
            if re.search(r"[ÀÁÂÃÇÉÊÍÓÔÕÚ]", t.upper()) and re.search(r"[àáâãçéêíóôõú]", t):
                pontos["usa_acento_minusculo"] += 1
        n = len(corpus)
        res[amb][nome] = {"n_textos": n, "frases": frases, "frases_por_texto": round(frases / max(1, n), 1),
                          "caracteres_mediana": sorted(len(t) for t in corpus)[n // 2] if n else 0,
                          "pct": {k: round(100 * v / max(1, n)) for k, v in pontos.items()},
                          "siglas_top": [[w, c] for w, c in curtos.most_common(45) if len(w) <= 6][:40],
                          "palavra_inicial_de_frase_top": [[w, c] for w, c in verbos.most_common(25)]}
        print("\n", amb, nome, json.dumps(res[amb][nome], ensure_ascii=False)[:1400])
(C / "analise_lexico.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

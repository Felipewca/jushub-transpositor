# -*- coding: utf-8 -*-
"""Transformacoes observadas nos pares CORRELACIONADOS (certa/alta, 1:1). Offline."""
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


def txt(v):
    s = html.unescape(re.sub(r"</p>|<br\s*/?>", "\n", str(v or ""), flags=re.I))
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"[ \t\xa0]+", " ", s).strip()


def dia(v):
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(v or ""))
    return m.group(1) if m else ""


CAMPOS = [("situacao", "situacao"), ("tipoAcao", "tipoAcao"), ("descricaoProcessoTipoAcaoCategoria", "categoria"), ("unidade", "unidade"),
          ("comarca", "comarca"), ("vara", "vara"), ("tribunal", "tribunal"), ("localFisico", "localFisico"), ("etapaAtual", "etapa"),
          ("colaborador", "colaborador"), ("advogado", "advogado"), ("descricaoSistemaJudicialEletronico", "sistemaJudicial"),
          ("descricaoProcessoStatusJulgamento", "statusJulgamento")]
RE_PREF = re.compile(r"^\s*(?:REAUTUA[CÇ][AÃ]O DO ID \d+\.\s*)?(?:RELATIVO|REFERENTE|REF\.?)\s+AO\s+ID\s+\d+\s+D[OA]\s+\w+\.?\s*", re.I)


def main():
    dest = {d["id"]: d for d in json.loads((C / "rrodrigues_processos.json").read_text(encoding="utf-8"))}
    cf = json.loads((C / "corr_final.json").read_text(encoding="utf-8"))
    out = {}
    for amb in ("seeaconce", "sintracondce"):
        orig = {o["id"]: o for o in json.loads((C / ("%s_processos.json" % amb)).read_text(encoding="utf-8"))}
        pr = [(orig[int(k)], dest[v["destino"]], v) for k, v in cf[amb]["pares"].items()
              if isinstance(v["destino"], int) and v["confianca"] in ("certa", "alta") and int(k) in orig]
        res = {"n_pares": len(pr), "campos": {}}
        for ch, nome in CAMPOS:
            mud = collections.Counter(); ig = 0
            for o, d, _ in pr:
                a, b = str(o.get(ch) or "").strip(), str(d.get(ch) or "").strip()
                if a == b:
                    ig += 1
                else:
                    mud[(a, b)] += 1
            res["campos"][nome] = {"iguais": ig, "diferentes": sum(mud.values()), "top": [[a, b, c] for (a, b), c in mud.most_common(15)]}
        for ch in ("honorarioFixo", "honorarioPercentual", "valorCausa"):
            mud = collections.Counter((str(o.get(ch)), str(d.get(ch))) for o, d, _ in pr if float(o.get(ch) or 0) != float(d.get(ch) or 0))
            res["campos"][ch] = {"iguais": len(pr) - sum(mud.values()), "diferentes": sum(mud.values()), "top": [[a, b, c] for (a, b), c in mud.most_common(8)]}

        def et(r):
            return tuple(sorted(e.get("descricao") if isinstance(e, dict) else str(e) for e in (r.get("etiquetas") or [])))
        mud = collections.Counter((et(o), et(d)) for o, d, _ in pr if et(o) != et(d))
        res["campos"]["etiquetas"] = {"iguais": len(pr) - sum(mud.values()), "diferentes": sum(mud.values()), "top": [[list(a), list(b), c] for (a, b), c in mud.most_common(10)]}
        for ch in ("aberto", "dataEncerramento", "dataPrescricao"):
            res["campos"][ch] = {"iguais": sum(1 for o, d, _ in pr if dia(o.get(ch)) == dia(d.get(ch))), "diferentes": sum(1 for o, d, _ in pr if dia(o.get(ch)) != dia(d.get(ch)))}
        # observacoes
        com_pref = sem_html_o = 0; iguais_sem_pref = 0; rel = collections.Counter(); caso = collections.Counter(); tam = []
        for o, d, _ in pr:
            to, td = txt(o.get("observacoesProcesso")), txt(d.get("observacoesProcesso"))
            if RE_PREF.match(td):
                com_pref += 1
            td2 = RE_PREF.sub("", td)
            if n_(to) == n_(td2):
                iguais_sem_pref += 1
            elif not to and td2:
                rel["origem vazia, destino preenchido"] += 1
            elif to and not td2:
                rel["origem preenchida, destino vazio"] += 1
            elif n_(to) in n_(td2):
                rel["destino = origem + texto acrescentado"] += 1
            elif n_(td2) in n_(to):
                rel["destino resume a origem"] += 1
            else:
                rel["textos diferentes"] += 1
            caso[("origem_MAIUSC" if to and to == to.upper() else "origem_misto" if to else "origem_vazio",
                  "destino_MAIUSC" if td2 and td2 == td2.upper() else "destino_misto" if td2 else "destino_vazio")] += 1
            if to and td2:
                tam.append(len(td2) / max(1, len(to)))
        res["observacoes"] = {"destino_com_prefixo_REF_ao_ID": com_pref, "iguais_apos_tirar_prefixo": iguais_sem_pref, "relacao": dict(rel),
                              "caixa": {"%s->%s" % k: v for k, v in caso.items()},
                              "razao_tamanho_mediana": round(sorted(tam)[len(tam) // 2], 2) if tam else None,
                              "origem_com_html": sum(1 for o, _, _ in pr if re.search(r"<[a-z]", str(o.get("observacoesProcesso") or ""), re.I)),
                              "destino_com_html": sum(1 for _, d, _ in pr if re.search(r"<[a-z]", str(d.get("observacoesProcesso") or ""), re.I))}
        # quem e quando
        res["destino_cadastrado_por"] = [[k, c] for k, c in collections.Counter(d.get("usuarioCadastro") for _, d, _ in pr).most_common(6)]
        res["defasagem_dias_cadastro_mediana"] = None
        dif = []
        from datetime import date
        for o, d, _ in pr:
            a, b = dia(o.get("dataCadastro")), dia(d.get("dataCadastro"))
            if a and b:
                dif.append((date.fromisoformat(b) - date.fromisoformat(a)).days)
        res["defasagem_dias_cadastro_mediana"] = sorted(dif)[len(dif) // 2] if dif else None
        out[amb] = res
        print("\n==", amb, "pares usados:", len(pr))
        for nome, c in res["campos"].items():
            print("  %-16s iguais=%-3d dif=%-3d %s" % (nome, c["iguais"], c["diferentes"], c.get("top", [])[:3]))
        print("  OBS:", json.dumps(res["observacoes"], ensure_ascii=False))
        print("  cadastrado por:", res["destino_cadastrado_por"], "| defasagem mediana (dias):", res["defasagem_dias_cadastro_mediana"])
    (C / "analise_transformacoes.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")


main()

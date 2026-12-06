# -*- coding: utf-8 -*-
"""Perfil quantitativo (so agregados) de cada ambiente a partir das listas em data/kb_cache. Nao chama a rede."""
import collections
import html
import json
import re
import statistics
import sys
import unicodedata
from pathlib import Path

R = Path(__file__).resolve().parents[2]   # raiz do Transpositor
sys.path.insert(0, str(R / "backend"))
sys.stdout.reconfigure(encoding="utf-8")
import incongruencias as inc

C = R / "data" / "kb_cache"
AMBS = ["seeaconce", "sintracondce", "rrodrigues"]


def n_(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def txt(v):
    s = html.unescape(re.sub(r"<[^>]+>", "\n", re.sub(r"</p>|<br\s*/?>", "\n", str(v or ""), flags=re.I)))
    return re.sub(r"[ \t\xa0]+", " ", s).strip()


def mascara(s):
    return re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "#", str(s or "")))


def top(counter, k=30):
    return [[t, c] for t, c in counter.most_common(k)]


def estilo(valores):
    v = [x for x in valores if x]
    if not v:
        return {}
    up = sum(1 for x in v if x == x.upper()) / len(v)
    acento = sum(1 for x in v if re.search(r"[À-ÿ]", x)) / len(v)
    return {"n": len(v), "pct_maiuscula": round(up * 100), "pct_com_acento": round(acento * 100),
            "tamanho_medio": round(sum(len(x) for x in v) / len(v), 1)}


def vocab(rows, chave):
    c = collections.Counter(str(r.get(chave)).strip() for r in rows if r.get(chave) not in (None, "", []))
    return {"distintos": len(c), "total_preenchido": sum(c.values()), "estilo": estilo(list(c.elements())),
            "top": top(c, 40)}


def perfil_processos(rows):
    n = len(rows)
    out = {"n": n, "ativos": sum(1 for r in rows if not r.get("_finalizado")), "finalizados": sum(1 for r in rows if r.get("_finalizado"))}
    out["abertura_por_ano"] = dict(sorted(collections.Counter(str(r.get("aberto") or r.get("dataCadastro") or "")[:4] for r in rows).items()))
    campos = ["numero", "numeroAdministrativo", "numeroTribunalEspecial", "valorCausa", "honorarioFixo", "honorarioPercentual",
              "etiquetas", "colaborador", "advogado", "tipoAcao", "situacao", "unidade", "vara", "comarca", "tribunal", "localFisico",
              "etapaAtual", "motivoEtapa", "observacoesProcesso", "titulo", "descricaoSistemaJudicialEletronico", "dataPrescricao",
              "dataEncerramento", "descricaoProcessoTipoAcaoCategoria", "parteAdversa", "cliente"]

    def cheio(v):
        return v not in (None, "", [], 0, 0.0, "0", "0.0")
    out["preenchimento_pct"] = {c: round(100 * sum(1 for r in rows if cheio(r.get(c))) / n, 1) for c in campos}
    # numeros
    cat = collections.Counter(); masks = collections.Counter()
    for r in rows:
        v = str(r.get("numero") or "").strip()
        if not v:
            cat["vazio"] += 1
        elif inc.cnj_valido(v):
            cat["cnj_valido"] += 1
        elif len(re.sub(r"\D", "", v)) == 20:
            cat["cnj_digito_errado"] += 1
        else:
            cat["outro_formato"] += 1
        if v:
            masks[mascara(v)] += 1
    out["numero_categorias"] = dict(cat)
    out["numero_mascaras_top"] = top(masks, 8)
    for ch in ("situacao", "tipoAcao", "descricaoProcessoTipoAcaoCategoria", "unidade", "comarca", "vara", "tribunal", "localFisico",
               "etapaAtual", "descricaoSistemaJudicialEletronico", "colaborador"):
        out["vocab_" + ch] = vocab(rows, ch)
    et = collections.Counter()
    for r in rows:
        for e in (r.get("etiquetas") or []):
            et[e.get("descricao") if isinstance(e, dict) else str(e)] += 1
    out["vocab_etiquetas"] = {"distintos": len(et), "top": top(et, 30), "processos_com_etiqueta_pct": out["preenchimento_pct"]["etiquetas"]}
    # advogados e usuarios (so contagem)
    out["advogado_formatos_top"] = top(collections.Counter(mascara(r.get("advogado"))[:6] + ("..." if r.get("advogado") else "") for r in rows if r.get("advogado")), 5)
    uc = collections.Counter(r.get("usuarioCadastro") for r in rows if r.get("usuarioCadastro"))
    tot = sum(uc.values()) or 1
    out["usuarios_que_cadastram"] = {"distintos": len(uc), "pct_do_maior": round(100 * (uc.most_common(1)[0][1] if uc else 0) / tot)}
    # honorarios
    out["honorario_percentual_top"] = top(collections.Counter(str(r.get("honorarioPercentual")) for r in rows if r.get("honorarioPercentual")), 8)
    out["honorario_fixo_top"] = top(collections.Counter(str(r.get("honorarioFixo")) for r in rows if r.get("honorarioFixo")), 8)
    # observacoes
    obs = [str(r.get("observacoesProcesso") or "") for r in rows if str(r.get("observacoesProcesso") or "").strip()]
    plain = [txt(o) for o in obs]
    lens = [len(p) for p in plain]
    inicios = collections.Counter(" ".join(n_(p).split()[:4]) for p in plain if p)
    linhas = collections.Counter()
    for p in plain:
        for ln in set(l.strip() for l in p.split("\n") if 8 <= len(l.strip()) <= 140):
            linhas[re.sub(r"\d{4,}", "####", n_(ln))] += 1
    out["observacoes"] = {
        "n": len(obs), "pct_com_html": round(100 * sum(1 for o in obs if re.search(r"<[a-z/][^>]*>", o, re.I)) / max(1, len(obs))),
        "pct_com_entidades_html": round(100 * sum(1 for o in obs if re.search(r"&[a-z#0-9]+;", o, re.I)) / max(1, len(obs))),
        "tamanho_mediana": statistics.median(lens) if lens else 0, "tamanho_p90": sorted(lens)[int(len(lens) * .9)] if lens else 0,
        "pct_maiuscula": round(100 * sum(1 for p in plain if p == p.upper()) / max(1, len(plain))),
        "pct_com_data": round(100 * sum(1 for p in plain if re.search(r"\d{2}/\d{2}/\d{4}", p)) / max(1, len(plain))),
        "pct_com_negrito": round(100 * sum(1 for o in obs if re.search(r"<strong|<b>", o, re.I)) / max(1, len(obs))),
        "pct_com_lista": round(100 * sum(1 for o in obs if re.search(r"<li", o, re.I)) / max(1, len(obs))),
        "inicios_top": top(inicios, 12),
        "linhas_recorrentes": [[t, c] for t, c in linhas.most_common(25) if c >= 3],
    }
    # partes
    for ch in ("cliente", "parteAdversa"):
        vs = [str(r.get(ch) or "") for r in rows if r.get(ch)]
        pri = collections.Counter(n_(v).split()[0] for v in vs if n_(v))
        out["partes_" + ch] = {"estilo": estilo(vs), "pct_multiplos": round(100 * sum(1 for v in vs if ";" in v or " / " in v) / max(1, len(vs))),
                               "pct_pessoa_juridica": round(100 * sum(1 for v in vs if re.search(r"\b(LTDA|S/?A|EIRELI|ME|EPP|CONDOMINIO|SINDICATO|ASSOCIACAO|MUNICIPIO|INSTITUTO|ESTADO)\b", n_(v))) / max(1, len(vs))),
                               "primeira_palavra_top": top(pri, 12)}
    out["qtd_etapas_mediana"] = statistics.median([r.get("qtdEtapas") or 0 for r in rows])
    out["qtd_situacoes_mediana"] = statistics.median([r.get("qtdSituacoes") or 0 for r in rows])
    return out


def perfil_pessoas(rows):
    n = len(rows)
    if not n:
        return {"n": 0}
    docs = [str(r.get("documento") or "") for r in rows]
    com = [d for d in docs if d.strip()]
    dig = [re.sub(r"\D", "", d) for d in com]
    out = {"n": n, "tipoPessoa": dict(collections.Counter(r.get("tipoPessoa") for r in rows)),
           "documento_pct": round(100 * len(com) / n, 1),
           "documento_mascarado_pct": round(100 * sum(1 for d in com if re.search(r"\D", d)) / max(1, len(com))),
           "cpf_valido_pct": round(100 * sum(1 for d in dig if len(d) == 11 and inc.cpf_valido(d)) / max(1, sum(1 for d in dig if len(d) == 11))) if any(len(d) == 11 for d in dig) else None,
           "cnpj_valido_pct": round(100 * sum(1 for d in dig if len(d) == 14 and inc.cnpj_valido(d)) / max(1, sum(1 for d in dig if len(d) == 14))) if any(len(d) == 14 for d in dig) else None,
           "estilo_nome": estilo([str(r.get("razaoSocial") or "") for r in rows]),
           "nascimento_pct": round(100 * sum(1 for r in rows if r.get("dataNascimento")) / n, 1),
           "cidade_top": top(collections.Counter(r.get("nomeCidade") for r in rows if r.get("nomeCidade")), 8),
           "etiquetas_top": top(collections.Counter(e.get("descricao") for r in rows for e in (r.get("etiquetas") or []) if isinstance(e, dict)), 8),
           "unidade_top": top(collections.Counter(r.get("descricaoUnidade") for r in rows if r.get("descricaoUnidade")), 5),
           "cadastro_por_ano": dict(sorted(collections.Counter(str(r.get("dataCadastro") or "")[:4] for r in rows).items()))}
    return out


def main():
    res = {}
    cf = json.loads((C / "corr_final.json").read_text(encoding="utf-8"))
    dest = {d["id"]: d for d in json.loads((C / "rrodrigues_processos.json").read_text(encoding="utf-8"))}
    for a in ("seeaconce", "sintracondce"):
        procs = json.loads((C / ("%s_processos.json" % a)).read_text(encoding="utf-8"))
        res[a] = {"processos": perfil_processos(procs),
                  "clientes": perfil_pessoas(json.loads((C / ("%s_clientes.json" % a)).read_text(encoding="utf-8"))),
                  "partes": perfil_pessoas(json.loads((C / ("%s_partes.json" % a)).read_text(encoding="utf-8")))}
        ids = set()
        for v in cf[a]["pares"].values():
            for x in (v["destino"] if isinstance(v["destino"], list) else [v["destino"]]):
                ids.add(x)
        res["rrodrigues_contraparte_de_" + a] = {"processos": perfil_processos([dest[i] for i in sorted(ids) if i in dest])}
        print("perfil", a, "ok", len(ids), "contrapartes")
    (C / "analise_perfis.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()

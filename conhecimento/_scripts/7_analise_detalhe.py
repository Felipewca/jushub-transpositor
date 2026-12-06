# -*- coding: utf-8 -*-
"""Analise do DETALHE dos pares: partes/qualificacoes, advogados, equipe, anexos, fichas, pessoas. So agregados."""
import collections
import json
import re
import sys
import unicodedata
from pathlib import Path

R = Path(__file__).resolve().parents[2]   # raiz do Transpositor
sys.stdout.reconfigure(encoding="utf-8")
C = R / "data" / "kb_cache"
AMB = sys.argv[1]


def n_(s):
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def mascara(s):
    return re.sub(r"[a-z]", "a", re.sub(r"[A-Z]", "A", re.sub(r"\d", "#", str(s or ""))))


TIPOS_DOC = [("PROCURACAO", r"PROCURA"), ("CONTRATO HONORARIOS", r"CONTRATO|HONOR"), ("DECLARACAO", r"DECLARA"), ("RG/CNH/IDENTIDADE", r"\bRG\b|IDENTIDADE|\bCNH\b|HABILITA"),
             ("CPF", r"\bCPF\b"), ("CTPS", r"CTPS|CARTEIRA DE TRAB"), ("TRCT/RESCISAO", r"TRCT|RESCIS"), ("COMPROVANTE RESIDENCIA", r"COMPROVANTE|RESID|ENDERECO"),
             ("FGTS/EXTRATO", r"FGTS|EXTRATO"), ("HOLERITE/CONTRACHEQUE", r"HOLERITE|CONTRACHEQUE|CCHEQUE"), ("PETICAO INICIAL", r"INICIAL|PETICAO|PETI"),
             ("SENTENCA/ACORDAO", r"SENTEN|ACORDAO|DECISAO"), ("ACORDO/ATA/AUDIENCIA", r"ACORDO|ATA DE|AUDIEN"), ("CCT/CONVENCAO", r"\bCCT\b|CONVEN"),
             ("NOTIFICACAO/OFICIO", r"NOTIFIC|OFICIO"), ("BO/OCORRENCIA", r"\bBO\b|BOLETIM"), ("PRINT/WHATSAPP/FOTO", r"PRINT|WHATS|FOTO|IMG|IMAGEM"),
             ("ALVARA/RPV/PAGAMENTO", r"ALVAR|RPV|COMPROVANTE DE PAGAM|DEPOSITO"), ("CNIS/INSS/PREVIDENCIARIO", r"CNIS|INSS|PPP|LAUDO|CADUNICO|CAD UNICO|BENEFIC")]


def classe(nome):
    t = n_(nome)
    for k, rx in TIPOS_DOC:
        if re.search(rx, t):
            return k
    return "OUTROS"


def lado(regs, chave):
    out = {"n": 0}
    qual_c, qual_p, ncli, npar, adv_fmt, equipe_n, colab_n, et_n = (collections.Counter(), collections.Counter(), [], [], collections.Counter(), [], [], [])
    anx_n, anx_classe, anx_ext, anx_mask, anx_campos = [], collections.Counter(), collections.Counter(), collections.Counter(), collections.Counter()
    fich_n, fich_forms, fich_campos = [], collections.Counter(), collections.Counter()
    preenchidos = collections.Counter(); total_pes = 0
    for r in regs:
        l = r.get(chave) or {}
        it = l.get("item") or {}
        if not it:
            continue
        out["n"] += 1
        cl, pa = it.get("clientes") or [], it.get("partesContrarias") or []
        ncli.append(len(cl)); npar.append(len(pa))
        for c in cl:
            qual_c[str(c.get("descricaoProcessoQualificacaoPartes") or "")] += 1
        for c in pa:
            qual_p[str(c.get("descricaoProcessoQualificacaoPartes") or "")] += 1
        for a in it.get("advogados") or []:
            nome = str(a.get("razaoSocial") or a.get("descricaoPessoa") or "")
            adv_fmt[("com OAB" if a.get("oab") else "sem OAB")] += 1
        equipe_n.append(len(it.get("equipe") or [])); colab_n.append(len(it.get("colaborador") or [])); et_n.append(len(it.get("etiqueta") or []))
        ax = l.get("anexos") or []
        anx_n.append(len(ax))
        for a in ax:
            anx_campos.update(a.keys())
            nm = a.get("nome") or a.get("nomeArquivo") or a.get("descricao") or a.get("arquivo") or ""
            anx_classe[classe(nm)] += 1
            m = re.search(r"\.(\w{2,5})$", str(nm))
            anx_ext[(m.group(1).lower() if m else "?")] += 1
            anx_mask[re.sub(r"[#]+", "#", mascara(nm))[:40]] += 1
        fc = l.get("fichas") or []
        fich_n.append(len(fc))
        for f in fc:
            fich_forms[str(f.get("nomeFormulario") or f.get("idFormularioPersonalizado"))] += 1
            try:
                vs = json.loads(f.get("valores") or "[]")
            except ValueError:
                vs = []
            for v in vs:
                if str(v.get("valor") or "").strip():
                    fich_campos[str(v.get("nomeCampo"))] += 1
    def med(x):
        return sorted(x)[len(x) // 2] if x else 0
    out.update({"clientes_por_processo_mediana": med(ncli), "partes_por_processo_mediana": med(npar), "qualificacao_cliente": dict(qual_c.most_common(8)),
                "qualificacao_parte": dict(qual_p.most_common(8)), "advogado": dict(adv_fmt), "equipe_mediana": med(equipe_n), "colaboradores_mediana": med(colab_n),
                "etiquetas_mediana": med(et_n), "anexos_mediana": med(anx_n), "anexos_total": sum(anx_n), "processos_sem_anexo": sum(1 for x in anx_n if x == 0),
                "anexos_classes": dict(anx_classe.most_common(20)), "anexos_extensoes": dict(anx_ext.most_common(8)), "anexos_campos": dict(anx_campos),
                "fichas_por_processo_mediana": med(fich_n), "processos_com_ficha": sum(1 for x in fich_n if x), "fichas_formularios": dict(fich_forms.most_common(8)),
                "fichas_campos_preenchidos_top": dict(fich_campos.most_common(14))})
    return out


def pessoas(regs, chave, tipo):
    campos = ["tipoPessoa", "razaoSocial", "nomeFantasia", "documento", "rg", "orgaoEmissor", "dataNascimento", "estadoCivil", "nacionalidade", "profissao", "sexo", "ctps",
              "nitPisPasep", "nomeMae", "nomePai", "telefone1", "telefone2", "email", "cep", "rua", "numero", "bairro", "complemento", "cidade", "observacoes"]
    itens = [p for r in regs for p in ((r.get(chave) or {}).get(tipo) or []) if p]
    out = {"n": len(itens), "preenchido_pct": {}, "formatos": {}}
    for c in campos:
        v = [p.get(c) for p in itens if p.get(c) not in (None, "", {}, [])]
        out["preenchido_pct"][c] = round(100 * len(v) / max(1, len(itens)))
    for c in ("telefone1", "cep", "documento", "dataNascimento", "rg"):
        out["formatos"][c] = dict(collections.Counter(mascara(p.get(c)) for p in itens if p.get(c)).most_common(4))
    out["nome_maiusculo_pct"] = round(100 * sum(1 for p in itens if str(p.get("razaoSocial") or "") == str(p.get("razaoSocial") or "").upper()) / max(1, len(itens)))
    out["cidade_como"] = dict(collections.Counter(type(p.get("cidade")).__name__ for p in itens))
    return out


regs = json.loads((C / ("detalhe_pares_%s.json" % AMB)).read_text(encoding="utf-8"))
print(AMB, "pares detalhados:", len(regs), "| erros:", sum(1 for r in regs for l in ("origem", "destino") for k in r[l] if k.startswith("erro_")))
res = {"origem": lado(regs, "origem"), "destino": lado(regs, "destino"),
       "pessoas": {"clientes_origem": pessoas(regs, "pessoas_origem", "clientes"), "clientes_destino": pessoas(regs, "pessoas_destino", "clientes"),
                   "partes_origem": pessoas(regs, "pessoas_origem", "partes"), "partes_destino": pessoas(regs, "pessoas_destino", "partes")}}
# anexo: amostra de chaves
for r in regs:
    ax = (r["origem"].get("anexos") or [])
    if ax:
        print("chaves de um anexo (origem):", sorted(ax[0].keys()))
        break
print(json.dumps(res, ensure_ascii=False, indent=1)[:9000])
(C / ("analise_detalhe_%s.json" % AMB)).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")

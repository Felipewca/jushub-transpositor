"""backend/dossie.py - N documentos -> 1 dossie do cliente (ETD estagio 4: filtracao).

O problema que este modulo resolve: o mesmo campo aparece em varios documentos, com
valores diferentes e qualidades diferentes. A CTPS diz uma profissao, a procuracao diz
outra; o comprovante traz o endereco atual, o RG traz o de 2009. Alguem tem que decidir
QUAL vale - e mostrar por que.

COMO DECIDE (nesta ordem, tudo explicito no retorno):
  1. AUTORIDADE do documento sobre o campo (extracao.AUTORIDADE): comprovante manda em
     endereco, RG manda em filiacao, CTPS manda em vinculo. Documento sem autoridade
     sobre aquele campo entra com peso 0.55 - ele opina, nao decide.
  2. CONFIANCA do achado (digito verificador > rotulo explicito > posicao).
  3. FONTE: regra (deterministica) na frente de IA (probabilistica).
  O humano vence tudo: campo com fonte='humano' e' imexivel (CLAUDE.md 0.1).

CONFLITO: quando dois documentos afirmam valores diferentes com peso comparavel, o
dossie NAO escolhe em silencio - marca conflito=True e leva as duas versoes pra tela.

NORMALIZACAO: o destino tem vocabulario proprio, e ele foi MEDIDO (nao suposto) nos
1.846 clientes ja importados por este mesmo transpositor (data/sessions/*_clientes.xlsx,
leitura de 2026-08-18):
    tipo_de_pessoa  FISICA (1838) | JURIDICA_DIREITO_PRIVADO (7)
    estado_civil    SOLTEIRO(A) | CASADO(A) | DIVORCIADO(A) | UNIÃO ESTÁVEL |
                    VIUVO(A) (sem acento no cadastro!) | SEPARADO(A)
    sexo            MASCULINO | FEMININO   (NAO e' M/F)
    nacionalidade   BRASILEIRO | BRASILEIRA (caixa alta, com genero)
    profissao       caixa alta (PORTEIRO, ZELADORA, ...)
Sem esta camada, cada documento entraria com a grafia dele e o NEXTT criaria um termo
novo por variacao - o mesmo estrago que o vocabulario_map.json evita do lado do processo.

SAIDA: {campos:{campo:{valor,confianca,fonte,doc,evidencia,conflito,alternativas}},
        telemetria:{...}}. Nada aqui grava nada.
"""
from __future__ import annotations

import re
import unicodedata

import extracao

# Fonte -> peso. Humano em outro patamar: decisao humana nao e' voto, e' fato.
PESO_FONTE = {"humano": 100.0, "regra": 1.0, "nome_arquivo": 1.0, "ia": 0.85}
PESO_SEM_AUTORIDADE = 0.55      # o documento fala de um campo que nao e' dominio dele
PESO_TIPO_DESCONHECIDO = 0.80   # tipo sem mapa de autoridade: nem premia nem pune

# Campos internos (prefixo '_') nao vao pro template de clientes: alimentam o
# esboco do PROCESSO (parte adversa, vinculo) e as pecas.
PREFIXO_INTERNO = "_"


def _norm_cmp(campo: str, valor: str) -> str:
    """Chave de comparacao (para detectar conflito real vs diferenca de grafia)."""
    v = unicodedata.normalize("NFKD", str(valor or "")).encode("ascii", "ignore").decode()
    v = re.sub(r"\s+", " ", v).strip().upper()
    if campo in ("cpf_cnpj", "cep", "rg_inscricao_estadual", "nit_pis_pasep",
                 "telefone_1", "_cnpj_empregador", "_cnpj_no_documento"):
        return re.sub(r"\D", "", v)
    return v


# ---- normalizacao para o vocabulario REAL do destino ----------------------
_ESTADO_CIVIL = {
    "SOLTEIRO": "SOLTEIRO(A)", "SOLTEIRA": "SOLTEIRO(A)",
    "CASADO": "CASADO(A)", "CASADA": "CASADO(A)",
    "DIVORCIADO": "DIVORCIADO(A)", "DIVORCIADA": "DIVORCIADO(A)",
    "VIUVO": "VIUVO(A)", "VIUVA": "VIUVO(A)",
    "SEPARADO": "SEPARADO(A)", "SEPARADA": "SEPARADO(A)",
    "UNIAO ESTAVEL": "UNIÃO ESTÁVEL", "AMASIADO": "UNIÃO ESTÁVEL",
    "AMASIADA": "UNIÃO ESTÁVEL", "CONVIVENTE": "UNIÃO ESTÁVEL",
}
_SEXO = {"M": "MASCULINO", "MASCULINO": "MASCULINO", "MASC": "MASCULINO",
         "F": "FEMININO", "FEMININO": "FEMININO", "FEM": "FEMININO"}


def _sem_acento_upper(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^\w\s()/-]", "", s).upper().strip()


def normalizar(campo: str, valor: str) -> str:
    """Valor extraido -> grafia que o destino ja usa. Nao inventa termo novo."""
    v = re.sub(r"\s+", " ", str(valor or "")).strip(" .:;-|")
    if not v:
        return ""
    if campo == "estado_civil":
        return _ESTADO_CIVIL.get(_sem_acento_upper(v).replace("(A)", "").strip(), v.upper())
    if campo == "sexo":
        return _SEXO.get(_sem_acento_upper(v), v.upper())
    if campo == "nacionalidade":
        base = _sem_acento_upper(v)
        if base.startswith("BRASILEIR"):
            return "BRASILEIRA" if base.endswith("A") else "BRASILEIRO"
        return v.upper()
    if campo in ("profissao", "cidade", "bairro", "logradouro", "complemento",
                 "nome_completo_razao_social", "nome_mae", "nome_pai", "orgao_emissor",
                 "_empregador"):
        return v.upper()
    if campo == "uf":
        return v.upper()[:2]
    if campo == "cep":
        d = re.sub(r"\D", "", v)
        return "{}-{}".format(d[:5], d[5:]) if len(d) == 8 else v
    if campo == "cpf_cnpj":
        d = re.sub(r"\D", "", v)
        if len(d) == 11:
            return "{}.{}.{}-{}".format(d[:3], d[3:6], d[6:9], d[9:])
        if len(d) == 14:
            return "{}.{}.{}/{}-{}".format(d[:2], d[2:5], d[5:8], d[8:12], d[12:])
        return v
    if campo == "email":
        return v.lower()
    if campo.startswith("data") or campo in ("_data_admissao", "_data_demissao"):
        m = re.search(r"(\d{2})[/\-\.](\d{2})[/\-\.](\d{4})", v)
        if m:
            return "{}/{}/{}".format(m.group(1), m.group(2), m.group(3))
        m = re.search(r"(\d{4})-(\d{2})-(\d{2})", v)          # ISO -> BR
        if m:
            return "{}/{}/{}".format(m.group(3), m.group(2), m.group(1))
        return v
    return v


def _peso_autoridade(tipo_doc: str, campo: str) -> float:
    aut = extracao.AUTORIDADE.get(tipo_doc)
    if aut is None:
        return PESO_TIPO_DESCONHECIDO
    return 1.0 if campo in aut else PESO_SEM_AUTORIDADE


def _score(a: dict) -> float:
    return (float(a.get("confianca") or 0)
            * _peso_autoridade(a.get("tipo_doc") or "", a.get("campo") or "")
            * PESO_FONTE.get(a.get("fonte") or "regra", 1.0))


def consolidar(documentos: list[dict], travados: dict | None = None) -> dict:
    """documentos: [{arquivo, classificacao:{tipo,...}, achados:[...]}].

    travados: {campo: valor} que o HUMANO ja fixou na tela - entram como fonte='humano'
    e ganham de qualquer documento (e permanecem entre reprocessamentos: P2).
    """
    por_campo: dict[str, list[dict]] = {}
    for doc in documentos or []:
        for a in doc.get("achados", []) or []:
            campo = a.get("campo")
            valor = normalizar(campo, a.get("valor"))
            if not campo or not valor:
                continue
            item = dict(a)
            item["valor"] = valor
            item["_score"] = _score(a)
            por_campo.setdefault(campo, []).append(item)

    for campo, valor in (travados or {}).items():
        v = normalizar(campo, valor)
        if not v:
            continue
        por_campo.setdefault(campo, []).insert(0, {
            "campo": campo, "valor": v, "confianca": 1.0, "fonte": "humano",
            "doc": "(digitado na tela)", "evidencia": "preenchido pelo humano",
            "tipo_doc": "", "_score": 100.0})

    campos, conflitos = {}, 0
    for campo, itens in por_campo.items():
        itens.sort(key=lambda x: x["_score"], reverse=True)
        melhor = itens[0]
        chave_melhor = _norm_cmp(campo, melhor["valor"])
        # alternativa = valor DIFERENTE com peso relevante (>= 60% do vencedor)
        alternativas, vistos = [], {chave_melhor}
        for it in itens[1:]:
            k = _norm_cmp(campo, it["valor"])
            if k in vistos:
                continue
            vistos.add(k)
            alternativas.append({"valor": it["valor"], "doc": it.get("doc", ""),
                                 "confianca": it.get("confianca"),
                                 "fonte": it.get("fonte", ""),
                                 "evidencia": it.get("evidencia", ""),
                                 "relevante": it["_score"] >= melhor["_score"] * 0.6})
        conflito = any(alt["relevante"] for alt in alternativas) and melhor["fonte"] != "humano"
        if conflito:
            conflitos += 1
        campos[campo] = {
            "valor": melhor["valor"],
            "confianca": melhor.get("confianca"),
            "fonte": melhor.get("fonte", ""),
            "doc": melhor.get("doc", ""),
            "tipo_doc": melhor.get("tipo_doc", ""),
            "evidencia": melhor.get("evidencia", ""),
            "conflito": conflito,
            "alternativas": alternativas[:4],
        }

    do_cliente = {k: v for k, v in campos.items() if not k.startswith(PREFIXO_INTERNO)}
    baixa = [k for k, v in do_cliente.items() if (v["confianca"] or 0) < 0.60]
    return {
        "campos": campos,
        "telemetria": {
            "documentos": len(documentos or []),
            "campos_preenchidos": len(do_cliente),
            "campos_internos": len(campos) - len(do_cliente),
            "conflitos": conflitos,
            "confianca_baixa": sorted(baixa),
        },
    }


def campos_faltantes(campos: dict, desejados: list[str]) -> list[str]:
    """Quais dos campos desejados continuam vazios - e' ISTO que autoriza gastar IA."""
    return [c for c in desejados
            if not (campos.get(c) or {}).get("valor")]

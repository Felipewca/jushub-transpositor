# -*- coding: utf-8 -*-
"""backend/incongruencias.py - dados que PASSAM na validacao do NEXTT mas chegam errados ou estranhos.

ENTRADA : a sessao (processos, clientes, partes_adversas a gravar)
PROCESSO: regras locais, sem rede, sobre o que ja' esta no plano
SAIDA   : [{gravidade, regra, onde, detalhe}] - 'erro' (nao gravar assim) | 'aviso' (conferir)
TELEMETRIA: contagem por regra e por gravidade
FALLBACK (P3): regra que quebra vira aviso da propria regra; as outras seguem
IDEMPOTENTE: so le

POR QUE EXISTE (2026-11-17)
  A validacao do NEXTT aprovou 57 processos cujos honorarios chegaram x10 no destino (300% de honorario
  percentual passou). Aqui o que e' IMPOSSIVEL ou ESTRANHO e' acusado antes de gravar. Cada regra nasceu de
  um erro visto ou de um risco concreto do dado - nao de checklist generico.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def _digitos(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def _data(s):
    s = str(s or "").strip()
    for f in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s[:10], f).date()
        except ValueError:
            continue
    return None


def cpf_valido(s) -> bool:
    d = _digitos(s)
    if len(d) != 11 or len(set(d)) == 1:
        return False
    for i in (9, 10):
        soma = sum(int(d[k]) * (i + 1 - k) for k in range(i))
        if int(d[i]) != (soma * 10 % 11) % 10:
            return False
    return True


def cnpj_valido(s) -> bool:
    d = _digitos(s)
    if len(d) != 14 or len(set(d)) == 1:
        return False
    for i, pesos in ((12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]), (13, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])):
        soma = sum(int(d[k]) * pesos[k] for k in range(i))
        r = soma % 11
        if int(d[i]) != (0 if r < 2 else 11 - r):
            return False
    return True


def cnj_valido(s) -> bool:
    """NNNNNNN-DD.AAAA.J.TR.OOOO: digito verificador = 98 - (NNNNNNNAAAAJTROOOO00 mod 97)."""
    d = _digitos(s)
    if len(d) != 20:
        return False
    dv, resto = int(d[7:9]), d[:7] + d[9:] + "00"
    return 98 - (int(resto) % 97) == dv


def _num(v):
    t = str(v or "").strip()
    if t == "":
        return None
    try:
        return float(t.replace(",", "."))
    except ValueError:
        return "invalido"


def verificar(sessao: dict, hoje: dt.date | None = None) -> dict:
    hoje = hoje or dt.date.today()
    achados: list[dict] = []

    def add(g, regra, onde, detalhe):
        achados.append({"gravidade": g, "regra": regra, "onde": onde, "detalhe": detalhe})

    procs = [r for r in (sessao.get("processos") or []) if not r.get("_ja_existe")]
    vistos: dict = {}
    for r in procs:
        rid = "processo %s" % (r.get("Id") or "?")
        try:
            # --- dinheiro e percentual: a validacao do NEXTT aceita qualquer numero
            for col, rot in (("Honorario_Fixo", "honorário fixo"), ("Valor_Causa", "valor da causa")):
                raw = r.get(col)
                if raw not in (None, "") and "." in str(raw):
                    add("erro", "numero_com_ponto", rid,
                        "%s '%s' tem ponto decimal: o destino lê o ponto como milhar (9000.0 virou 90000)" % (rot, raw))
                v = _num(raw)
                if v == "invalido":
                    add("erro", "numero_invalido", rid, "%s '%s' não é número" % (rot, raw))
                elif v is not None and v < 0:
                    add("erro", "valor_negativo", rid, "%s negativo: %s" % (rot, raw))
            raw = r.get("Honorario_Percentual")
            if raw not in (None, "") and "." in str(raw):
                add("erro", "numero_com_ponto", rid, "honorário percentual '%s' tem ponto decimal (destino lê como milhar)" % raw)
            p = _num(raw)
            if p == "invalido":
                add("erro", "numero_invalido", rid, "honorário percentual '%s' não é número" % raw)
            elif p is not None and not (0 <= p <= 100):
                add("erro", "percentual_fora_de_faixa", rid, "honorário percentual %s%% fora de 0–100" % raw)
            fixo, causa = _num(r.get("Honorario_Fixo")), _num(r.get("Valor_Causa"))
            if isinstance(fixo, float) and isinstance(causa, float) and causa > 0 and fixo > causa * 10:
                add("aviso", "honorario_maior_que_causa", rid, "honorário fixo (%s) muito maior que o valor da causa (%s)" % (r.get("Honorario_Fixo"), r.get("Valor_Causa")))
            # --- datas
            ab, enc = _data(r.get("Data_Abertura")), _data(r.get("Data_Encerramento"))
            if r.get("Data_Abertura") and ab is None:
                add("erro", "data_invalida", rid, "Data de abertura ilegível: %r" % r.get("Data_Abertura"))
            elif ab and ab > hoje:
                add("erro", "data_no_futuro", rid, "Data de abertura %s é futura" % r.get("Data_Abertura"))
            elif ab and ab < dt.date(1990, 1, 1):
                add("aviso", "data_muito_antiga", rid, "Data de abertura %s anterior a 1990" % r.get("Data_Abertura"))
            if ab and enc and enc < ab:
                add("erro", "encerramento_antes_da_abertura", rid, "encerramento %s antes da abertura %s" % (r.get("Data_Encerramento"), r.get("Data_Abertura")))
            # --- CNJ
            cnj = r.get("Numero_Processo_CNJ")
            if cnj and not cnj_valido(cnj):
                add("erro", "cnj_invalido", rid, "CNJ %r não fecha o dígito verificador (ou não tem 20 dígitos)" % cnj)
            # --- partes
            if not (r.get("Cliente_01") or "").strip():
                add("erro", "sem_cliente", rid, "processo sem cliente")
            if not (r.get("Parte_Adversa_01") or "").strip():
                add("aviso", "sem_parte_adversa", rid, "processo sem parte adversa")
            cl = {_n(r.get(c)) for c in ("Cliente_01", "Cliente_02") if r.get(c)}
            pa = {_n(r.get(c)) for c in ("Parte_Adversa_01", "Parte_Adversa_02") if r.get(c)}
            if cl & pa:
                add("erro", "cliente_igual_a_parte_adversa", rid, "a mesma pessoa é cliente e parte adversa: %s" % sorted(cl & pa)[0])
            for i in ("01", "02"):
                if r.get("Cliente_" + i) and not r.get("Qualificacao_do_Cliente_" + i):
                    add("aviso", "cliente_sem_qualificacao", rid, "Cliente_%s sem qualificação" % i)
            # --- coerencia categoria x tipo da acao (so o que a propria linha entrega)
            cat, tipo = _n(r.get("Categoria_Tipo_Acao")), _n(r.get("Tipo_Acao"))
            if tipo and not cat:
                add("aviso", "tipo_sem_categoria", rid, "Tipo de ação '%s' sem categoria" % r.get("Tipo_Acao"))
            if "TRABALH" in cat and re.search(r"PREVIDENCI|APOSENTAD|BENEFICIO|INTERDI", tipo):
                add("aviso", "tipo_incoerente_com_categoria", rid, "categoria '%s' com tipo '%s'" % (r.get("Categoria_Tipo_Acao"), r.get("Tipo_Acao")))
            if "PREVIDENCI" in cat and re.search(r"RECLAMA[CÇ]AO TRABALHISTA|CUMPRIMENTO INDIVIDUAL DE SENTEN[CÇ]A COLETIVA", tipo):
                add("aviso", "tipo_incoerente_com_categoria", rid, "categoria '%s' com tipo '%s'" % (r.get("Categoria_Tipo_Acao"), r.get("Tipo_Acao")))
            # --- texto
            obs = str(r.get("Observacoes_Processo") or "")
            if re.search(r"<[a-z/][^>]*>", obs, re.I):
                add("aviso", "observacao_com_html", rid, "observações trazem HTML; a planilha leva só o texto (negrito/parágrafos se perdem)")
            if len(obs) > 4000:
                add("aviso", "observacao_longa", rid, "observações com %d caracteres" % len(obs))
            # --- duplicata dentro do proprio lote
            chave = (_n(r.get("Cliente_01")), _n(r.get("Parte_Adversa_01")), _n(r.get("Tipo_Acao")), str(r.get("Data_Abertura")), _n(obs)[:200])
            if chave in vistos and chave[0]:
                add("erro", "duplicado_no_lote", rid, "igual ao processo %s do mesmo lote (cliente, parte, tipo, data e observações)" % vistos[chave])
            vistos.setdefault(chave, r.get("Id"))
        except Exception as e:  # noqa: BLE001 - uma regra quebrada nao derruba as outras
            add("aviso", "regra_falhou", rid, "falha ao checar: %s" % str(e)[:100])

    # --- pessoas
    docs: dict = {}
    for tipo in ("clientes", "partes_adversas"):
        for c in (sessao.get(tipo) or []):
            if c.get("_ja_existe"):
                continue
            nome = c.get("nome_completo_razao_social") or "?"
            onde = "%s '%s'" % (tipo[:-1].replace("_", " "), nome)
            doc = c.get("cpf_cnpj")
            d = _digitos(doc)
            fisica = str(c.get("tipo_de_pessoa") or "").upper().startswith("F")
            if d:
                ok = cpf_valido(d) if len(d) == 11 else cnpj_valido(d) if len(d) == 14 else False
                if not ok:
                    add("erro", "documento_invalido", onde, "CPF/CNPJ %r inválido" % doc)
                if len(d) == 14 and fisica:
                    add("erro", "tipo_pessoa_incoerente", onde, "CNPJ em pessoa física")
                if len(d) == 11 and c.get("tipo_de_pessoa") and not fisica:
                    add("erro", "tipo_pessoa_incoerente", onde, "CPF em pessoa jurídica")
                if d in docs and _n(docs[d]) != _n(nome):
                    add("erro", "documento_repetido", onde, "mesmo documento de '%s'" % docs[d])
                docs.setdefault(d, nome)
            elif fisica:
                add("aviso", "pessoa_sem_documento", onde, "pessoa física sem CPF: o casamento com o destino é só pelo nome (homônimos)")
            if not re.search(r"\w+\s+\w+", str(nome)) and fisica:
                add("aviso", "nome_curto", onde, "nome de pessoa física com uma palavra só")
            email = c.get("email_1") or c.get("email")
            if email and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", str(email)):
                add("aviso", "email_invalido", onde, "e-mail %r inválido" % email)

    por_regra: dict = {}
    for a in achados:
        por_regra[a["regra"]] = por_regra.get(a["regra"], 0) + 1
    return {"achados": achados, "por_regra": por_regra,
            "n_erros": sum(1 for a in achados if a["gravidade"] == "erro"),
            "n_avisos": sum(1 for a in achados if a["gravidade"] == "aviso"),
            "bloqueia": any(a["gravidade"] == "erro" for a in achados)}

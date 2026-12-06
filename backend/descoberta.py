# -*- coding: utf-8 -*-
"""backend/descoberta.py - achar processos por OAB, CNPJ ou CPF e transformar em sessao de import.

Terceira entrada do Transpositor (ao lado de "Transpor do NEXTT" e "Autuar por documentos"): a
origem aqui e' o DIARIO DA JUSTICA (DJEN/Comunica) + a capa do DataJud, nao um tenant do NEXTT.

ESTAGIOS (ETD)
  1 Gradeamento   : consolidar_por_processo dedup as comunicacoes por CNJ
  2 Decantacao    : separa por tribunal/orgao/classe e lado (polo) de cada parte
  3 Tratamento    : CNPJ -> nome (Receita) -> grafias que o diario reconhece -> escore de identidade
  4 Filtracao     : corta homonimo (escore < corte) e marca o que o destino ja tem
  5 Desinfeccao   : o humano escolhe na tela quais CNJs entram; revisa na sessao normal
  6 Distribuicao  : sessao no MESMO formato do /api/minerar -> validar/importar em lotes

COMO CADA ENTRADA VIRA BUSCA
  OAB   : direto no DJEN (numeroOab + ufOab).
  CNPJ  : nenhuma fonte filtra por documento. O CNPJ vai a uma base publica da Receita
          (cnpj_publico), volta o nome, e a busca e por NOME DA PARTE com a grafia que o diario
          reconhece (probe de variantes) + filtro de identidade.
  CPF   : nao existe base publica de CPF (LGPD). Busca por NOME DA PARTE, digitado; o CPF so valida o
          digito e vai para o cadastro do cliente na planilha. Nao confirma que o nome e' do CPF.

REUSO: core/descoberta_djen.py e core/identidade_parte.py do Lexis Web sao carregados POR ARQUIVO (importlib),
  nao por `import core...`: o Transpositor tem modulos de mesmo nome (config) e nao deve mexer no
  sys.path de quem importa. Sem copia: corrigir la corrige aqui.

LIMITES DA FONTE (medidos pelo Lexis em 2026-09/10, nao reconfirmados aqui)
  - DJEN so traz o que foi PUBLICADO: processo sem publicacao na janela nao aparece; antes de 2024 e' quase vazio.
  - Corte de 10.000 resultados por consulta; 20 requisicoes/min no Comunica.
  - Na busca por OAB o diario nao liga advogado a polo: o lado do cliente e' DESCONHECIDO e a planilha sai sem
    cliente/adversa (o humano completa). Na busca por CNPJ/CPF sabemos quem e' a parte, entao o lado e' conhecido.
  - O DJEN nao traz valor da causa nem data de ajuizamento; a data vem do DataJud (opcional).

Nada aqui grava em producao (CLAUDE.md 0.1/0.6): so le fontes publicas e monta sessao local.
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import cnpj_publico
import mapper

_PASTA_PROJETO = Path(__file__).resolve()

# Chave PUBLICA do DataJud, documentada na wiki do CNJ (a mesma que o Lexis usa). Cota compartilhada.
_DATAJUD_APIKEY = "cDZHYzlZa0JadVREZDJCendQbXY6SkJlTzNjLV9TRENyQk1RdnFKZGRQdw=="
_DATAJUD_URL = "https://api-publica.datajud.cnj.jus.br/api_publica_{alias}/_search"
_DATAJUD_LOTE = 100
_DATAJUD_ALIAS = {"JFCE": "trf5", "JFRN": "trf5", "JFPE": "trf5", "JFAL": "trf5", "JFPB": "trf5", "JFSE": "trf5"}

CORTE_PADRAO = 0.70          # escore minimo de identidade para ENTIDADE (o mesmo do Lexis): o Diario abrevia razao social
CORTE_PESSOA = 0.95          # PESSOA FISICA: nome nao e' abreviado, e nome parcial nao e' identidade (ver buscar)
MAX_VARIANTES = 5            # P6: cada variante e' 1 requisicao ao Comunica
MAX_PAGINAS = 20             # P6: 2.000 comunicacoes por busca; acima disso volta `parcial`
TETO_SELECAO = 500           # P6: mesmo teto de lote do Lexis (/cadastrar-descoberto)
MAX_PUBS_POR_PROCESSO = 30   # P6: quantas publicacoes de cada processo ficam guardadas para a tela mostrar
TEXTO_PUB_MAX = 3000         # P6: o que passa disso fica so no link


class DescobertaErro(ValueError):
    """Erro de entrada ou de fonte, com texto que a tela mostra como esta."""


# ---------------------------------------------------------------------------
# Carga dos modulos do Lexis
# ---------------------------------------------------------------------------
_MODS: dict = {}


def _raiz_lexis() -> Path:
    """Onde mora o Lexis Web: D:\\ACOMPANHAMENTO DE PROCESSOS no servidor, ou o repositorio NEURAL LEGIS
    acima desta pasta (outros computadores). Mesma regra de pontas._escritor."""
    candidatos = [Path(r"D:\ACOMPANHAMENTO DE PROCESSOS")] + list(_PASTA_PROJETO.parents)
    for c in candidatos:
        if (c / "core" / "descoberta_djen.py").exists():
            return c
    raise DescobertaErro("Nao achei o Lexis Web (core/descoberta_djen.py) neste computador. "
                         "A descoberta de processos usa o modulo de DJEN dele.")


def _carregar(nome: str):
    if nome in _MODS:
        return _MODS[nome]
    arq = _raiz_lexis() / "core" / f"{nome}.py"
    spec = importlib.util.spec_from_file_location(f"_lexis_core_{nome}", arq)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod              # dataclasses/typing exigem o modulo registrado
    spec.loader.exec_module(mod)
    _MODS[nome] = mod
    return mod


def _djen():
    return _carregar("descoberta_djen")


def _ident():
    return _carregar("identidade_parte")


# ---------------------------------------------------------------------------
# Entradas
# ---------------------------------------------------------------------------
def so_digitos(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _normalizar_pedido(tipo: str, valor: str, uf: str, nome: str) -> dict:
    tipo = (tipo or "").strip().lower()
    valor = (valor or "").strip()
    nome = (nome or "").strip()
    if tipo == "oab":
        n = so_digitos(valor)
        u = (uf or "").strip().upper()[:2]
        if not n:
            raise DescobertaErro("Informe o numero da OAB.")
        if len(u) != 2:
            raise DescobertaErro("Informe a UF da OAB (ex.: CE).")
        return {"tipo": "oab", "oab": n, "uf": u}
    if tipo == "cnpj":
        if not cnpj_publico.cnpj_valido(valor):
            raise DescobertaErro("CNPJ invalido: confira os digitos (14 numeros, com digito verificador correto).")
        return {"tipo": "cnpj", "documento": so_digitos(valor), "nome": nome}
    if tipo == "cpf":
        if not cnpj_publico.cpf_valido(valor):
            raise DescobertaErro("CPF invalido: confira os digitos (11 numeros, com digito verificador correto).")
        if not nome:
            raise DescobertaErro("Para CPF informe tambem o NOME da parte: nenhuma base publica devolve nome "
                                 "a partir de CPF, e o diario so permite buscar por nome.")
        return {"tipo": "cpf", "documento": so_digitos(valor), "nome": nome}
    raise DescobertaErro("Tipo de busca deve ser oab, cnpj ou cpf.")


# ---------------------------------------------------------------------------
# Busca
# ---------------------------------------------------------------------------
def _adv_por_cnj(comunicacoes: list) -> dict[str, list[dict]]:
    """CNJ -> advogados vistos nas publicacoes dele (nome + OAB/UF). Serve pra tela mostrar de quem e' o
    patrocinio: processo do cliente pode estar com outro escritorio e ai nao e' nosso pra capturar."""
    out: dict[str, dict] = {}
    for a in _djen().extrair_advogados(comunicacoes):
        for cnj in a["processos"]:
            out.setdefault(cnj, {})[(a["uf"], a["oab"])] = {"nome": a["nome"], "oab": a["oab"], "uf": a["uf"]}
    return {k: sorted(v.values(), key=lambda x: x["nome"]) for k, v in out.items()}


def _pubs_por_cnj(comunicacoes: list) -> dict[str, dict]:
    """CNJ -> {"total": n, "itens": [publicacoes, mais recente primeiro]}.

    POR QUE: o Lexis (`consolidar_por_processo`) guarda so a publicacao MAIS RECENTE de cada processo e conta as
    outras em `n_comunicacoes`. A tela mostrava "2 publ." e o "ver" abria uma so. Aqui ficam todas (ate
    MAX_PUBS_POR_PROCESSO), para a tela listar tantas quantas o numero diz. `total` e' o numero real, mesmo se `itens`
    foi cortado."""
    out: dict[str, dict] = {}
    for c in comunicacoes or []:
        cnj = "".join(ch for ch in str(c.get("numero_processo") or "") if ch.isdigit())
        if not cnj:
            continue                                   # o mesmo criterio do consolidar_por_processo: o total bate com n_comunicacoes
        texto = c.get("texto") or ""
        item = {"tipo": c.get("tipoComunicacao") or "", "data": c.get("data_disponibilizacao") or "",
                "orgao": c.get("nomeOrgao") or "", "link": c.get("link") or "",
                "texto": texto[:TEXTO_PUB_MAX], "texto_truncado": len(texto) > TEXTO_PUB_MAX}
        reg = out.setdefault(cnj, {"total": 0, "itens": []})
        reg["total"] += 1
        reg["itens"].append(item)
    for reg in out.values():
        reg["itens"].sort(key=lambda i: i["data"], reverse=True)
        del reg["itens"][MAX_PUBS_POR_PROCESSO:]
    return out


def _especificidade(ident, nome_fonte: str, nomes_cadastro: list[str]) -> int:
    """Quantos tokens NAO genericos do nome da fonte aparecem IGUAIS (nao so por prefixo) num dos nomes do cadastro.
    "SEEACONCE" -> 1; "ESTADO DO CEARA" -> 0 (so palavras genericas); "SINDIMISSAO" -> 0 (so casa por prefixo SIND)."""
    tf = {t for t in ident.tokens(nome_fonte) if not ident._eh_generico(t)}
    tc = {t for n in nomes_cadastro for t in ident.tokens(n)}
    return len(tf & tc)


def _nomes_busca(pedido: dict) -> tuple[list[str], dict]:
    """Quem a pessoa e': a lista de nomes (grafias oficiais) e, se for CNPJ, o dossie da Receita."""
    if pedido["tipo"] == "cpf":
        return [pedido["nome"]], {}
    rf = cnpj_publico.consultar(pedido["documento"])
    if rf.get("erro"):
        if pedido.get("nome"):               # Receita fora do ar mas o usuario digitou o nome: segue por ele
            return [pedido["nome"]], {"erro": rf["erro"], "cnpj": rf.get("cnpj")}
        raise DescobertaErro(rf["erro"] + (" Se souber o nome, digite-o no campo Nome e busque de novo."
                                           if "bases_em_espera" in rf else ""))
    nomes = [n for n in (rf.get("razao_social"), rf.get("nome_fantasia"), pedido.get("nome")) if n]
    return nomes, rf


def buscar(tipo: str, valor: str = "", *, uf: str = "CE", nome: str = "", dias: int = 90,
           tribunal: str = "", corte: float | None = None,
           destino_cnjs: set | None = None) -> dict:
    """Levantamento de processos no Diario. So le. Devolve envelope unico (a tela nunca recebe excecao de rede).

    A capa do DataJud NAO e' buscada aqui: uma OAB grande traz ~1.000 processos em 30 dias (medido: 244 em 7 dias
    na OAB 21594/CE) e a cota publica do DataJud devolve 429 sob essa carga. Ela completa so os ESCOLHIDOS, ao
    montar a sessao (`completar_capa`).

    destino_cnjs: CNJs (so digitos) que o destino JA TEM - vira `no_destino` em cada processo.
    """
    t0 = time.monotonic()
    pedido = _normalizar_pedido(tipo, valor, uf, nome)
    if corte is None:
        corte = CORTE_PESSOA if pedido["tipo"] == "cpf" else CORTE_PADRAO
    dj = _djen()
    tribunal = (tribunal or "").strip().upper()
    dias = max(1, min(int(dias or 90), 365))
    nomes_identidade: list[str] = []
    receita: dict = {}
    variantes: list[dict] = []
    termo = ""

    if pedido["tipo"] == "oab":
        r = dj.buscar_comunicacoes_oab(pedido["oab"], pedido["uf"], tribunal=tribunal,
                                       dias=dias, max_paginas=MAX_PAGINAS)
        termo = r["oab"]
    else:
        nomes, receita = _nomes_busca(pedido)
        nomes_identidade = list(nomes)
        ident = _ident()
        # Grafia: a razao social do cadastro pode devolver ZERO no diario (que abrevia). Prova ate
        # MAX_VARIANTES grafias com 1 pagina cada e fica com a que mais responde.
        # PESSOA FISICA (CPF): so o nome completo digitado. As variantes (janelas e abreviacoes) existem porque o Diario
        # abrevia RAZAO SOCIAL; com nome de pessoa elas so alargam a rede. Medido em 17/11 com uma parte real: a janela
        # de 3 palavras do nome achou 1.086 publicacoes (contra 3 do nome completo) e, com corte 0,70, 15 homonimos
        # (escore 0,75) entraram junto com a unica pessoa certa.
        if pedido["tipo"] == "cpf":
            cand = [{"termo": ident.normalizar(pedido["nome"]), "origem": "nome digitado",
                     "n_tokens": len(ident.tokens(pedido["nome"]))}]
        else:
            cand = ident.variantes_busca(nomes, max_variantes=MAX_VARIANTES)
        for v in cand:
            try:
                p = dj.buscar_comunicacoes_por_nome(v["termo"], tipo="parte", tribunal=tribunal, dias=dias,
                                                    max_paginas=1, itens_por_pagina=5, sleep_s=0.0)
                v["count"] = p.get("total_count")
            except Exception:
                v["count"] = None
            variantes.append(v)
        uteis = [v for v in variantes if (v.get("count") or 0) > 0]
        if not uteis:
            raise DescobertaErro(
                "Nenhuma grafia de %s aparece no diario na janela de %d dias. Aumente a janela, tire o filtro de "
                "tribunal ou digite o nome como o tribunal o escreve (o diario abrevia)." % (
                    " / ".join(nomes), dias))
        termo = max(uteis, key=lambda v: v["count"])["termo"]
        r = dj.buscar_comunicacoes_por_nome(termo, tipo="parte", tribunal=tribunal, dias=dias,
                                            max_paginas=MAX_PAGINAS)

    processos = dj.consolidar_por_processo(r["comunicacoes"])
    advs = _adv_por_cnj(r["comunicacoes"])
    pubs = _pubs_por_cnj(r["comunicacoes"])

    filtro = None
    if nomes_identidade:
        # A busca por nome no diario e' substring (solta de proposito). Com a identidade conhecida, confere cada
        # processo contra os nomes dela e corta o que entrou de carona.
        ident = _ident()
        manter, cortados = [], []
        for p in processos:
            cands = []                       # (parte, escore, especificidade)
            melhor = 0.0
            for parte in p.get("partes") or []:
                s = ident.melhor_escore(parte.get("nome"), nomes_identidade)
                melhor = max(melhor, s)
                cands.append((parte, s, _especificidade(ident, parte.get("nome"), nomes_identidade)))
            # Qual das partes E' a entidade? O escore sozinho nao decide: medido com o SEEACONCE real (17/11), "ESTADO
            # DO CEARA" e "SINDIMISSAO" tambem davam 1,00 (token generico coberto pela razao social / prefixo SIND) e o
            # desempate por ordem trocou o lado do cliente. Entre as que passam o corte vale a que tem token
            # ESPECIFICO identico ao do cadastro; sem nenhuma, o lado nao e afirmado.
            validas = [c for c in cands if c[1] >= corte]
            escolhida = max(validas, key=lambda c: (c[2] > 0, c[1], c[2]), default=None)
            casada, polo, fraca = "", "", False
            if escolhida:
                casada = escolhida[0].get("nome") or ""
                if escolhida[2] > 0:
                    polo = escolhida[0].get("polo") or ""
                else:
                    fraca = True             # so casou por palavra generica: mantem o processo, nao afirma o lado
            p["escore_identidade"], p["parte_casada"], p["polo_casado"] = round(melhor, 3), casada, polo
            p["identidade_fraca"] = fraca
            (manter if melhor >= corte else cortados).append(p)
        cortados.sort(key=lambda x: -x["escore_identidade"])
        filtro = {"corte": corte, "n_mantidos": len(manter), "n_cortados": len(cortados),
                  "exemplos_cortados": [{"cnj": c["cnj"], "escore": c["escore_identidade"],
                                         "parte": (c["parte_casada"] or "")[:70]} for c in cortados[:5]]}
        processos = manter

    for p in processos:
        p["advogados"] = advs.get(p["cnj"], [])
        p["no_destino"] = bool(destino_cnjs and p["cnj"] in destino_cnjs)
        pub = dict(p.get("publicacao") or {})
        if len(pub.get("texto") or "") > 1500:          # P6: o texto integral fica no link
            pub["texto"] = pub["texto"][:1500]
            pub["texto_truncado"] = True
        p["publicacao"] = pub

    return {
        "ok": True, "tipo": pedido["tipo"], "termo": termo, "janela": r["janela"],
        "parcial": r["parcial"], "aviso_parcial": r["aviso_parcial"],
        "total_comunicacoes": r["total_count"],
        "documento": pedido.get("documento"), "nome_digitado": pedido.get("nome"),
        "receita": ({k: receita.get(k) for k in ("cnpj", "razao_social", "nome_fantasia", "situacao",
                                                 "endereco", "telefones", "emails", "fonte", "erro")}
                    if receita else None),
        "variantes_probadas": variantes or None, "filtro_identidade": filtro,
        "processos_distintos": len(processos),
        "no_destino_count": sum(1 for p in processos if p["no_destino"]),
        "por_tribunal": dj._contar(processos, "tribunal"),
        "processos": processos,
        # Fica guardado no servidor e NAO vai para a tela junto com a lista (cada texto tem ate 3.000 caracteres):
        # a tela busca as de UM processo quando o usuario clica em "ver" (app.py: _resposta_busca).
        "publicacoes_por_cnj": {p["cnj"]: pubs[p["cnj"]] for p in processos if p["cnj"] in pubs},
        "segundos": round(time.monotonic() - t0, 1),
    }


# ---------------------------------------------------------------------------
# Capa (DataJud)
# ---------------------------------------------------------------------------
def _datajud_post(alias: str, corpo: dict, limite: float | None = None):
    """POST no DataJud. `limite` (instante monotonic) faz o orcamento valer DE VERDADE: sem ele uma unica chamada
    segura ate 60s de timeout (+ espera do 429 + 60s da nova tentativa) e o orcamento so era olhado entre lotes
    (medido: 5 processos levaram 127s com orcamento de 120s)."""
    req = urllib.request.Request(
        _DATAJUD_URL.format(alias=alias), data=json.dumps(corpo).encode("utf-8"),
        headers={"Authorization": f"APIKey {_DATAJUD_APIKEY}", "Content-Type": "application/json"},
        method="POST")
    for tentativa in (1, 2):
        restante = (limite - time.monotonic()) if limite is not None else 60.0
        if restante < 3:
            return None, "orcamento de tempo esgotado"
        try:
            with urllib.request.urlopen(req, timeout=min(60.0, restante)) as resp:
                return json.loads(resp.read().decode("utf-8")), None
        except urllib.error.HTTPError as e:
            if e.code == 429 and tentativa == 1 and (limite is None or limite - time.monotonic() > 11):
                time.sleep(8)                        # cota publica compartilhada: uma espera curta e pronto
                continue
            return None, f"HTTP {e.code}"
        except Exception as e:  # noqa: BLE001
            return None, f"{type(e).__name__}: {str(e)[:80]}"
    return None, "429 apos nova tentativa"


def _data_iso(v) -> str:
    s = str(v or "")
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}" if len(s) >= 8 and s[:8].isdigit() else s[:10]


def buscar_capas(processos: list[dict], orcamento_s: float = 120.0) -> tuple[dict, dict]:
    """Capa de cada CNJ no DataJud, em lote por tribunal. Falha vira telemetria, nunca excecao (P3).
    Um CNJ pode ter varios documentos (graus): ajuizamento = o mais antigo; classe/orgao/assunto = do primeiro.

    `orcamento_s` (P6): a cota publica compartilhada do CNJ devolve 429 e cada espera custa 8s; passado o orcamento
    para de consultar e o resto sai SEM capa (declarado na telemetria), em vez de segurar a tela por minutos."""
    limite = time.monotonic() + orcamento_s
    por_trib: dict[str, list[str]] = {}
    for p in processos:
        if p.get("tribunal"):
            por_trib.setdefault(p["tribunal"].upper(), []).append(p["cnj"])
    capas: dict[str, dict] = {}
    tele: dict[str, dict] = {}
    for trib, cnjs in por_trib.items():
        alias = _DATAJUD_ALIAS.get(trib, trib.lower())
        erros = []
        for i in range(0, len(cnjs), _DATAJUD_LOTE):
            if time.monotonic() > limite:
                erros.append("orcamento de tempo esgotado: o restante ficou sem capa")
                break
            lote = cnjs[i:i + _DATAJUD_LOTE]
            r, err = _datajud_post(alias, {"size": len(lote) * 3, "query": {"terms": {"numeroProcesso": lote}}}, limite)
            if err:
                erros.append(err)
                continue
            for h in (r.get("hits", {}).get("hits") or []):
                src = h.get("_source") or {}
                cnj = so_digitos(src.get("numeroProcesso"))
                if not cnj:
                    continue
                c = capas.setdefault(cnj, {"dt_ajuizamento": "", "classe": "", "orgao_julgador": "",
                                           "assuntos": "", "sistema": "", "grau": ""})
                aju = _data_iso(src.get("dataAjuizamento"))
                if aju and (not c["dt_ajuizamento"] or aju < c["dt_ajuizamento"]):
                    c["dt_ajuizamento"] = aju
                if not c["classe"]:
                    c["classe"] = (src.get("classe") or {}).get("nome") or ""
                    c["orgao_julgador"] = (src.get("orgaoJulgador") or {}).get("nome") or ""
                    c["assuntos"] = " | ".join(a.get("nome") for a in (src.get("assuntos") or []) if a.get("nome"))
                    c["sistema"] = (src.get("sistema") or {}).get("nome") or ""
                    c["grau"] = src.get("grau") or ""
            time.sleep(0.3)
        achados = sum(1 for c in cnjs if c in capas)
        tele[trib] = {"pedidos": len(cnjs), "achados": achados, "erros": erros[:2]}
    return capas, tele


def completar_capa(levantamento: dict, cnjs: list[str], orcamento_s: float = 120.0) -> dict:
    """Completa `capa` nos processos ESCOLHIDOS do levantamento (muta `levantamento`). Devolve a telemetria."""
    quer = {so_digitos(c) for c in cnjs}
    alvo = [p for p in levantamento.get("processos") or [] if p["cnj"] in quer]
    capas, tele = buscar_capas(alvo, orcamento_s)
    for p in alvo:
        p["capa"] = capas.get(p["cnj"])
    levantamento["capa"] = tele
    return tele


# ---------------------------------------------------------------------------
# Sessao de import
# ---------------------------------------------------------------------------
_TRABALHISTA = re.compile(r"^(TRT\d*|TST)$")


def _mascara(cnj: str) -> str:
    c = so_digitos(cnj)
    return f"{c[:7]}-{c[7:9]}.{c[9:13]}.{c[13]}.{c[14:16]}.{c[16:]}" if len(c) == 20 else c


def _br(iso: str) -> str:
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m.group(3)}/{m.group(2)}/{m.group(1)}" if m else ""


def _rec(vocab, dimensao: str, termo) -> str:
    """Vocabulario sempre devolve texto: o reconciliar pode dar None, e None na planilha vira 'None'."""
    return vocab.reconciliar(dimensao, termo) or ""


def _pessoa(nome: str, doc: str = "", tipo: str = "", extra: dict | None = None) -> dict:
    row = {c: "" for c in mapper.COLS_CLIENTES}
    d = so_digitos(doc)
    row.update({
        "tipo_de_pessoa": tipo or ("JURIDICA_DIREITO_PRIVADO" if len(d) == 14 else "FISICA"),
        "nome_completo_razao_social": nome, "cpf_cnpj": doc if d else "",
    })
    row.update(extra or {})
    return row


def _cliente_da_busca(levantamento: dict) -> dict | None:
    """O CLIENTE conhecido da busca: a entidade da Receita (CNPJ) ou a pessoa digitada (CPF). OAB: None."""
    tipo = levantamento.get("tipo")
    if tipo == "cnpj":
        rf = levantamento.get("receita") or {}
        nome = rf.get("razao_social") or levantamento.get("nome_digitado") or ""
        if not nome:
            return None
        end = rf.get("endereco") or {}
        return _pessoa(nome, levantamento.get("documento") or "", "JURIDICA_DIREITO_PRIVADO", {
            "apelido_nome_fantasia": rf.get("nome_fantasia") or "",
            "email": (rf.get("emails") or [""])[0], "telefone_1": (rf.get("telefones") or [""])[0],
            "cep": end.get("cep", ""), "uf": end.get("uf", ""), "cidade": end.get("municipio", ""),
            "bairro": end.get("bairro", ""), "logradouro": end.get("logradouro", ""),
            "numero": end.get("numero", "")})
    if tipo == "cpf":
        return _pessoa(levantamento.get("nome_digitado") or "", levantamento.get("documento") or "", "FISICA")
    return None


def montar_sessao(levantamento: dict, cnjs: list[str], vocab, *, destino: str, overrides: dict | None = None,
                  cliente_manual: str = "") -> dict:
    """Levantamento + CNJs escolhidos -> sessao no MESMO formato do minerar (processos/clientes/
    partes_adversas/consolidado). A partir dai valem, sem codigo novo, validar/importar em lotes, previa,
    pessoas-destino e criar-pastas.

    Lado das partes: so e' afirmado quando se SABE (CNPJ/CPF: `polo_casado` diz o lado da entidade).
    Sem isso (OAB) cliente e adversa ficam VAZIOS e as partes vao como informacao em Observacoes - o humano
    completa na revisao. Nao se chuta lado (CLAUDE.md §6).
    """
    escolhidos = []
    pedidos = [so_digitos(c) for c in cnjs]
    if not pedidos:
        raise DescobertaErro("Nenhum processo escolhido.")
    if len(pedidos) > TETO_SELECAO:
        raise DescobertaErro(f"Maximo de {TETO_SELECAO} processos por sessao; divida em partes.")
    por_cnj = {p["cnj"]: p for p in levantamento.get("processos") or []}
    ausentes = [c for c in pedidos if c not in por_cnj]
    if ausentes:
        raise DescobertaErro("CNJ fora do levantamento: " + ", ".join(ausentes[:3]))
    vistos = set()
    for c in pedidos:                       # idempotente: CNJ repetido entra uma vez so
        if c not in vistos:
            vistos.add(c)
            escolhidos.append(por_cnj[c])

    cliente_row = _cliente_da_busca(levantamento)
    if cliente_row is None and cliente_manual.strip():
        cliente_row = _pessoa(cliente_manual.strip())
    nome_cliente = cliente_row["nome_completo_razao_social"] if cliente_row else ""
    lado_conhecido = levantamento.get("tipo") in ("cnpj", "cpf")

    processos, adversas_map, consolidado, avisos = [], {}, [], []
    for i, p in enumerate(escolhidos, 1):
        capa = p.get("capa") or {}
        trab = bool(_TRABALHISTA.match((p.get("tribunal") or "").upper()))
        qual_cli = mapper._resolver_qualificacao("ATIVO", trab)
        qual_adv = mapper._resolver_qualificacao("PASSIVO", trab)
        partes = [x for x in (p.get("partes") or []) if (x.get("nome") or "").strip()]

        # Cliente: quem a busca ja sabe que e' (entidade da Receita / pessoa digitada / nome informado).
        # Qualificacao e adversa so quando o LADO e' sabido (polo da parte que casou); senao ficam pra revisao.
        cli_nome = nome_cliente
        obs_partes = ""
        adv_lista: list[str] = []
        polo = p.get("polo_casado") or ""
        if lado_conhecido and polo in ("A", "P"):
            if polo == "P":                 # a entidade e' RE: inverte as qualificacoes
                qual_cli, qual_adv = qual_adv, qual_cli
            oposto = "P" if polo == "A" else "A"
            adv_lista = sorted({x["nome"].strip() for x in partes if x.get("polo") == oposto})
        else:
            qual_cli = qual_adv = ""
            if partes:
                rot = {"A": "ativo", "P": "passivo", "T": "terceiro"}
                obs_partes = "Partes: " + "; ".join(f"{x['nome'].strip()} ({rot.get(x.get('polo'), 'outro')})"
                                                    for x in partes[:8])
        if not cli_nome:
            avisos.append({"cnj": p["cnj"], "aviso": "sem cliente: informe na revisao"})

        adv_adv = [a for a in adv_lista if a][:2]
        for n in adv_adv:
            adversas_map.setdefault(n.upper(), _pessoa(n))

        obs = " | ".join(x for x in [
            "Descoberto via DJEN (%s)" % levantamento.get("termo", ""),
            ("Classe: " + (capa.get("classe") or p.get("classe") or "")) if (capa.get("classe") or p.get("classe")) else "",
            ("Orgao: " + (p.get("orgao") or "")) if p.get("orgao") else "",
            ("Assuntos: " + capa["assuntos"]) if capa.get("assuntos") else "",
            ("Sistema: " + capa["sistema"]) if capa.get("sistema") else "",
            ("Ultima publicacao: " + _br(p.get("ultima_disponibilizacao") or "")) if p.get("ultima_disponibilizacao") else "",
            obs_partes,
            ("Advogados: " + "; ".join("%s (%s/%s)" % (a["nome"], a["oab"], a["uf"]) for a in p.get("advogados") or [])[:300])
            if p.get("advogados") else "",
        ] if x)

        row = {c: "" for c in mapper.COLS_PROCESSOS}
        row.update({
            "Id": i,
            "Data_Abertura": _br(capa.get("dt_ajuizamento")) or date.today().strftime("%d/%m/%Y"),
            "Numero_Processo_CNJ": _mascara(p["cnj"]),
            "Cliente_01": cli_nome,
            "Qualificacao_do_Cliente_01": _rec(vocab, "qualificacao", qual_cli) if qual_cli else "",
            "Parte_Adversa_01": adv_adv[0] if adv_adv else "",
            "Qualificacao_Parte_Adversa_01": _rec(vocab, "qualificacao", qual_adv) if adv_adv else "",
            "Parte_Adversa_02": adv_adv[1] if len(adv_adv) > 1 else "",
            "Qualificacao_Parte_Adversa_02": _rec(vocab, "qualificacao", qual_adv) if len(adv_adv) > 1 else "",
            "Tribunal": _rec(vocab, "tribunal", p.get("tribunal") or ""),
            "Vara": _rec(vocab, "vara", p.get("orgao") or capa.get("orgao_julgador") or ""),
            "Tipo_Acao": _rec(vocab, "tipo_acao", capa.get("classe") or p.get("classe") or ""),
            "Observacoes_Processo": obs,
        })
        for k, v in (overrides or {}).items():
            row[k] = v if v is not None else ""
        processos.append(row)
        consolidado.append({
            "proc_id": i,
            "resumo": {"numero": row["Numero_Processo_CNJ"], "cliente": cli_nome,
                       "parte_adversa": row["Parte_Adversa_01"], "situacao": "",
                       "tipo_acao": row["Tipo_Acao"], "unidade": row.get("Unidade", "")},
            "processo": row, "clientes": [cliente_row] if cliente_row and cli_nome else [],
            "anexos": [], "fichas": [],
        })

    return {
        "origem": "djen", "tipo": "processos", "fonte": "descoberta", "destino": destino,
        "descoberta": {"tipo": levantamento.get("tipo"), "termo": levantamento.get("termo"),
                       "janela": levantamento.get("janela"), "parcial": levantamento.get("parcial"),
                       "documento": levantamento.get("documento"), "n_escolhidos": len(escolhidos)},
        "processos": processos,
        "clientes": [cliente_row] if cliente_row and any(r["Cliente_01"] for r in processos) else [],
        "partes_adversas": list(adversas_map.values()),
        "anexos": {}, "fichas": {}, "consolidado": consolidado,
        "erros": avisos, "xlsx": {}, "validacao": {}, "import": {},
    }

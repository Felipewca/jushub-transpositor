# -*- coding: utf-8 -*-
"""backend/previa.py - previa do que o import CRIARIA no destino. SO LEITURA.

ENTRADA : a sessao (processos/clientes/partes ja mineradas) + o destino (config.DESTINO)
PROCESSO: para cada termo de vocabulario do lote (situacao, tipo de acao, vara, ...),
          pergunta ao destino, AO VIVO, se ele ja existe (Select2, o mesmo que a tela do
          NEXTT usa). Quem nao existe e' o que o import criaria. Para esses, sugere os
          mais parecidos que JA existem, para a pessoa trocar em vez de criar duplicata.
SAIDA   : {vocabulario:[...], pessoas:{...}, processos:[...], resumo:{...}}
TELEMETRIA: segundos, n de consultas, termos nao verificados por tempo ou por erro
FALLBACK (P3): termo cuja consulta falha vira status 'erro' (nunca 'nao existe'): "nao
          consegui olhar" nao pode virar "sera criado". Estouro de tempo vira
          'nao_verificado'. Um termo ruim nao derruba a previa inteira.
IDEMPOTENTE: conferir() so le. trocar() reescreve o mesmo valor se rodar de novo.

POR QUE EXISTE (2026-11-12)
  Antes, o unico jeito de saber o que o import criaria era o ValidarProcessoExcel, que
  (a) so roda DEPOIS de gerar a planilha e subi-la ao destino como Anexo, e (b) devolve o
  aviso em texto ("serao adicionados: X, Y") sem dizer se existe algo parecido. E a regra
  salva na tela so valia na proxima busca - o lote aberto continuava com o termo antigo.

O QUE ESTE MODULO NAO FAZ
  - nao escreve no destino. Nenhuma chamada daqui e' POST/PUT/DELETE no NEXTT.
  - nao grava regra: isso e' do app.py (decisoes.salvar), depois de a pessoa escolher.
  - Etiquetas e Status_Julgamento nao tem Select2 catalogado: aparecem como
    'nao_verificado' (o README ja registra que elas nao passam pela reconciliacao).
"""
from __future__ import annotations

import difflib
import re
import time
import unicodedata

import catalogo
import config
import decisoes
import vinculo

# coluna da planilha de processos -> dimensao do catalogo do destino.
# Categoria_Tipo_Acao nao entra: ela viaja junto com Tipo_Acao (o NEXTT casa o tipo so pelo
# NOME e a categoria e' coluna separada - README, "Tipo_Acao: split NOME / CATEGORIA").
COLUNAS_VOCAB = (
    ("Situacao", "situacao"), ("Tipo_Acao", "tipo_acao"), ("Unidade", "unidade"),
    ("Comarca", "comarca"), ("Vara", "vara"), ("Tribunal", "tribunal"),
    ("Local_Fisico", "local_fisico"), ("Etapa", "etapa"), ("Colaborador", "colaborador"),
    ("Qualificacao_do_Cliente_01", "qualificacao"), ("Qualificacao_do_Cliente_02", "qualificacao"),
    ("Qualificacao_Parte_Adversa_01", "qualificacao"), ("Qualificacao_Parte_Adversa_02", "qualificacao"),
)
# sem Select2 catalogado: so listamos. (coluna, separador de varios valores | None)
SEM_CATALOGO = {"etiqueta": ("Etiquetas", "; "), "status_julgamento": ("Status_Julgamento", None)}
ROTULOS = {
    "situacao": "Situação", "tipo_acao": "Tipo de ação", "unidade": "Unidade",
    "comarca": "Comarca", "vara": "Vara", "tribunal": "Tribunal", "local_fisico": "Local físico",
    "etapa": "Etapa", "colaborador": "Colaborador", "qualificacao": "Qualificação das partes",
    "etiqueta": "Etiquetas", "status_julgamento": "Status de julgamento",
}
ORDEM = ["tipo_acao", "situacao", "unidade", "etapa", "qualificacao", "colaborador", "tribunal",
         "comarca", "vara", "local_fisico", "etiqueta", "status_julgamento"]
ACOES_TROCA = ("trocar", "ignorar", "criar")

_CACHE: dict = {}          # (destino, dim, termo normalizado) -> (epoch, resultado)
_CACHE_TTL = 300


def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(s or "")) if not unicodedata.combining(c))


def _nome_tipo(texto: str) -> str:
    """'NOME / D. CATEGORIA' -> 'NOME' (o Select2 de tipo de acao devolve o composto)."""
    nome, sep, _ = str(texto or "").rpartition(" / ")
    return nome.strip() if sep and nome.strip() else str(texto or "").strip()


def _chave_texto(dim: str, texto: str) -> str:
    return vinculo.norm(_nome_tipo(texto) if dim == "tipo_acao" else texto)


# ---------------------------------------------------------------- uso no lote
def usos(processos: list[dict]) -> dict:
    """{(dim, termo normalizado): {termo, dim, colunas, ids}} - o que o lote usa de verdade."""
    out: dict = {}

    def anota(dim, termo, coluna, rid):
        termo = str(termo or "").strip()
        if not termo:
            return
        k = (dim, vinculo.norm(termo))
        u = out.setdefault(k, {"dim": dim, "termo": termo, "colunas": set(), "ids": []})
        u["colunas"].add(coluna)
        if rid not in u["ids"]:
            u["ids"].append(rid)

    for r in processos or []:
        rid = str(r.get("Id") or "")
        for coluna, dim in COLUNAS_VOCAB:
            anota(dim, r.get(coluna), coluna, rid)
        col, sep = SEM_CATALOGO["etiqueta"]
        for parte in str(r.get(col) or "").split(";"):
            anota("etiqueta", parte, col, rid)
        anota("status_julgamento", r.get("Status_Julgamento"), "Status_Julgamento", rid)
    return out


# ---------------------------------------------------------------- consulta ao destino
def _tentativas(dim: str, termo: str) -> list[str]:
    """Textos a buscar. O Select2 casa por trecho e e' sensivel a acento do jeito que o
    NEXTT guarda: tenta o termo, depois sem acento (mesma ordem do catalogo.por_texto)."""
    t = termo.strip()
    out = [t]
    sa = _sem_acento(t)
    if sa != t:
        out.append(sa)
    return out


def _consultar(cli, dim: str, termo: str) -> dict:
    """{id: item} dos candidatos do destino para este termo (ao vivo)."""
    ep = catalogo.DIMENSOES[dim]["ep"]
    vistos: dict = {}
    for t in _tentativas(dim, termo):
        for x in catalogo._select2(cli, ep, t):
            vistos[x["id"]] = x
        alvo = _chave_texto(dim, termo)
        if any(_chave_texto(dim, x["text"]) == alvo for x in vistos.values()):
            break
    return vistos


def _parecidos(cli, dim: str, termo: str, vistos: dict, limite: int = 6) -> list[dict]:
    """Os que JA existem no destino e mais se parecem. Palpite: nunca vira o 'existe'."""
    alvo = _chave_texto(dim, termo)
    pool = dict(vistos)
    palavras = sorted(set(re.findall(r"[a-z0-9]{4,}", _sem_acento(termo).lower())),
                      key=len, reverse=True)[:2]
    ep = catalogo.DIMENSOES[dim]["ep"]
    for w in palavras:
        try:
            for x in catalogo._select2(cli, ep, w):
                pool[x["id"]] = x
        except Exception:
            pass
    cache = catalogo._ler_cache(cli.tenant_key, dim)       # so cache em disco: sem varredura
    for x in (cache or {}).get("itens") or []:
        pool.setdefault(x["id"], x)
    pont = []
    for x in pool.values():
        b = _chave_texto(dim, x["text"])
        r = difflib.SequenceMatcher(None, alvo, b).ratio()
        if alvo and (alvo in b or b in alvo):
            r = max(r, 0.6)
        pont.append((r, x))
    pont.sort(key=lambda p: -p[0])
    return [{"id": x["id"], "text": x["text"], "afinidade": round(r, 2)}
            for r, x in pont[:limite] if r >= 0.4]


def _checar(cli, dim: str, termo: str) -> dict:
    """{status: existe|criar, id, texto, ambiguo, parecidos}. Levanta se a consulta falha."""
    k = (cli.tenant_key, dim, vinculo.norm(termo))
    hit = _CACHE.get(k)
    if hit and time.time() - hit[0] < _CACHE_TTL:
        return hit[1]
    vistos = _consultar(cli, dim, termo)
    alvo = _chave_texto(dim, termo)
    iguais = [x for x in vistos.values() if _chave_texto(dim, x["text"]) == alvo]
    if not iguais:
        # o Select2 as vezes responde vazio sob carga: "nao achei" nao pode virar "nao existe" (e "criar") por
        # um unico palpite (2026-11-17: tipo de acao que EXISTE saiu como "criar" numa rodada e "existe" na seguinte)
        time.sleep(0.8)
        vistos = _consultar(cli, dim, termo)
        iguais = [x for x in vistos.values() if _chave_texto(dim, x["text"]) == alvo]
    if iguais:
        res = {"status": "existe", "id": iguais[0]["id"], "texto": iguais[0]["text"],
               "ambiguo": len(iguais) > 1, "parecidos": []}
    else:
        res = {"status": "criar", "id": None, "texto": "", "ambiguo": False,
               "parecidos": _parecidos(cli, dim, termo, vistos)}
    _CACHE[k] = (time.time(), res)
    return res


# ---------------------------------------------------------------- previa
def conferir(sessao: dict, cli, orcamento_s: int = 150) -> dict:
    """Confere o lote no destino. `cli` e' um NexttClient JA autenticado no destino."""
    t0 = time.monotonic()
    amb = None if config.destino_nativo(cli.tenant_key) else cli.tenant_key
    regras = {(d["dimensao"], vinculo.norm(d["termo"])): d for d in decisoes.listar(amb)}
    # Fora do destino padrao: o que o destino nao tem e' ESPERADO se o termo e' do vocabulario
    # padrao (rrodrigues) - sera criado com o nome padrao. O que tambem nao e' do padrao e'
    # o que pede atencao. Precisa de um cliente no padrao; sem ele, 'padrao' fica None.
    cli_padrao = None
    if not config.destino_nativo(cli.tenant_key):
        try:
            cli_padrao = type(cli)(config.DESTINO, timeout=60)
            if not cli_padrao.valida_login():
                cli_padrao = None
        except Exception:
            cli_padrao = None
    itens, erros, nao_verificados = [], 0, 0
    todos = usos(sessao.get("processos") or [])

    def ordem(item):
        d = item[1]["dim"]
        return (ORDEM.index(d) if d in ORDEM else 99, item[1]["termo"].lower())

    for _, u in sorted(todos.items(), key=ordem):
        dim = u["dim"]
        item = {"dimensao": dim, "rotulo": ROTULOS.get(dim, dim), "termo": u["termo"],
                "colunas": sorted(u["colunas"]), "n_linhas": len(u["ids"]), "ids": u["ids"][:30],
                "obrigatoria": bool(catalogo.DIMENSOES.get(dim, {}).get("obrigatoria")),
                "regra": None, "id_destino": None, "texto_destino": "", "ambiguo": False,
                "parecidos": [], "erro": "", "padrao": None}
        rg = regras.get((dim, vinculo.norm(u["termo"])))
        if rg:
            item["regra"] = {"acao": rg["acao"], "destino": rg.get("destino", "")}
        if dim in SEM_CATALOGO:
            item["status"] = "nao_verificado"
            item["erro"] = "sem consulta ao catálogo do destino: será criado se ainda não existir"
            nao_verificados += 1
        elif time.monotonic() - t0 > orcamento_s:
            item["status"] = "nao_verificado"
            item["erro"] = "não deu tempo de consultar; rode a conferência de novo"
            nao_verificados += 1
        else:
            try:
                r = _checar(cli, dim, u["termo"])
                item.update(status=r["status"], id_destino=r["id"], texto_destino=r["texto"],
                            ambiguo=r["ambiguo"], parecidos=r["parecidos"])
                if r["status"] == "criar" and cli_padrao is not None:
                    try:
                        item["padrao"] = _checar(cli_padrao, dim, u["termo"])["status"] == "existe"
                    except Exception:
                        item["padrao"] = None          # nao deu para olhar: nao afirma nada
            except Exception as e:
                item["status"] = "erro"
                item["erro"] = str(e)[:160]
                erros += 1
        itens.append(item)

    cont = {s: sum(1 for i in itens if i["status"] == s)
            for s in ("existe", "criar", "nao_verificado", "erro")}
    cont["criar_padrao"] = sum(1 for i in itens if i["status"] == "criar" and i["padrao"] is True)
    cont["criar_fora_padrao"] = sum(1 for i in itens if i["status"] == "criar" and i["padrao"] is False)
    return {
        "destino": cli.tenant_key,
        "vocabulario": itens,
        "pessoas": pessoas(sessao),
        "processos": resumo_processos(sessao),
        "resumo": {**cont, "termos": len(itens), "segundos": round(time.monotonic() - t0, 1)},
    }


def _bool(v) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "sim")


def pessoas(sessao: dict) -> dict:
    """Clientes e partes adversas: quantos o lote traz e quantos o destino ja tem.

    'ja_existem' vem da checagem de duplicatas (botao da revisao); sem ela fica None -
    'nao sei' - e nunca 0, que diria que todos sao novos."""
    out = {}
    for chave in ("clientes", "partes_adversas"):
        rows = sessao.get(chave) or []
        checado = any("_ja_existe" in r for r in rows)
        novos = [r.get("nome_completo_razao_social") or "(sem nome)"
                 for r in rows if not _bool(r.get("_ja_existe"))]
        out[chave] = {"total": len(rows), "checado": checado,
                      "ja_existem": (len(rows) - len(novos)) if checado else None,
                      "serao_criados": len(novos) if checado else None,
                      "nomes_novos": novos[:200] if checado else []}
    return out


def resumo_processos(sessao: dict, limite: int = 500) -> list[dict]:
    return [{"id": str(r.get("Id") or ""), "cnj": r.get("Numero_Processo_CNJ") or "",
             "cliente": r.get("Cliente_01") or "", "tipo_acao": r.get("Tipo_Acao") or "",
             "situacao": r.get("Situacao") or ""}
            for r in (sessao.get("processos") or [])[:limite]]


# ---------------------------------------------------------------- CNJ ja existe no destino?
def conferir_cnjs(sessao: dict, cli, limite: int = 300, orcamento_s: int = 150,
                  paralelo: int = 5) -> dict:
    """{Id: {existe, id_destino, erro}} - o processo do lote ja esta no destino?

    E' a protecao contra o erro caro do 'cadastrar automaticamente': criar de novo o que
    ja existe. Usa o Select2Detail por CNJ (funciona no v2); linha sem CNJ de 20 digitos
    fica 'sem_cnj' - nao ha por onde procurar sozinho. Falha de rede vira 'erro', nunca
    'nao existe'.

    EM PARALELO (medido 2026-11-12, rrodrigues): cada consulta leva ~1,4 s, entao 88 CNJs
    em fila estouravam 120 s. Ler o acervo inteiro para montar um indice local e' pior
    (mais de 400 s: sao ~11 mil processos). 5 conexoes, cada uma com seu cliente - a
    Session do requests nao e' para dividir entre threads."""
    from concurrent.futures import ThreadPoolExecutor

    t0 = time.monotonic()
    out: dict = {}
    pend = []
    for r in (sessao.get("processos") or [])[:limite]:
        rid = str(r.get("Id") or "")
        cnj = r.get("Numero_Processo_CNJ") or ""
        if len(vinculo.so_digitos(cnj)) != 20:
            out[rid] = {"existe": None, "sem_cnj": True}
        else:
            pend.append((rid, cnj))

    def uma(item):
        rid, cnj = item
        if time.monotonic() - t0 > orcamento_s:
            return rid, {"existe": None, "erro": "tempo esgotado: confira de novo"}
        alvo = vinculo.so_digitos(cnj)
        try:
            c = type(cli)(cli.tenant_key, timeout=60)      # cliente proprio da thread
            d = c._req("GET", "/api/Processo/Select2Detail/%s/Todos" % c.slug, params={"term": cnj})
            ach = [str(x.get("id")) for x in (d.get("results") or [])
                   if any(vinculo.so_digitos(x.get(k)) == alvo
                          for k in ("numero", "numeroAdministrativo", "numeroTribunalEspecial"))]
            return rid, {"existe": bool(ach), "id_destino": ach[0] if ach else None, "n": len(ach)}
        except Exception as e:
            return rid, {"existe": None, "erro": str(e)[:120]}

    with ThreadPoolExecutor(max_workers=max(1, paralelo)) as ex:
        for rid, res in ex.map(uma, pend):
            out[rid] = res
    return {"cnjs": out, "segundos": round(time.monotonic() - t0, 1),
            "total": len(sessao.get("processos") or []), "conferidos": len(out)}


def marcar_existentes(sessao: dict, cnjs: dict) -> int:
    """Marca no plano E no consolidado os processos que o destino JA tem (`_ja_existe`).

    Quem esta marcado sai da validacao e do import em lotes (o filtro e' o mesmo que ja
    protege clientes e partes: `not r.get("_ja_existe")`), entao o import nao duplica.
    Desfaz so a marca que foi posta PELO CNJ (`_match_por == 'cnj'`) - e so quando o destino
    respondeu que nao existe; sem resposta, deixa como esta. A marca 'registro' (processo que
    esta ferramenta ja gravou) nao cai: la ele esta sem CNJ, entao perguntar pelo numero nao o
    acha, e desmarcar criaria o processo de novo. Os dois lugares porque
    o cartao consolidado espelha de volta no plano (editar_consolidado): marcar so o plano
    perderia a marca na proxima edicao do cartao."""
    marcados = 0

    def uma(row: dict) -> bool:
        v = cnjs.get(str(row.get("Id") or ""))
        if not v:
            return False
        if v.get("existe") is True:
            row["_ja_existe"] = True
            row["_destino_id"] = v.get("id_destino")
            row["_match_por"] = v.get("por") or "cnj"
            return True
        if v.get("existe") is False and row.get("_match_por") == "cnj":
            for k in ("_ja_existe", "_destino_id", "_match_por"):
                row.pop(k, None)
        return False

    for row in sessao.get("processos") or []:
        marcados += 1 if uma(row) else 0
    for c in sessao.get("consolidado") or []:
        if isinstance(c.get("processo"), dict):
            uma(c["processo"])
    return marcados


# ---------------------------------------------------------------- troca no lote
def _colunas_da_dimensao(dim: str):
    if dim in SEM_CATALOGO:
        return [SEM_CATALOGO[dim]]
    return [(c, None) for c, d in COLUNAS_VOCAB if d == dim]


def _aplicar_linha(row: dict, dim: str, termo_norm: str, acao: str, novo: str) -> bool:
    mudou = False
    for col, sep in _colunas_da_dimensao(dim):
        v = row.get(col)
        if v in (None, ""):
            continue
        if sep:                                       # varios valores numa celula (Etiquetas)
            partes = [p.strip() for p in str(v).split(sep.strip()) if p.strip()]
            novas, achou = [], False
            for p in partes:
                if vinculo.norm(p) == termo_norm:
                    achou = True
                    if acao == "trocar":
                        novas.append(novo)
                else:
                    novas.append(p)
            if achou:
                row[col] = sep.join(novas)
                mudou = True
        elif vinculo.norm(v) == termo_norm:
            if acao == "ignorar":
                row[col] = ""
            elif dim == "tipo_acao":
                # o destino devolve 'NOME / D. CATEGORIA'; a planilha leva as duas colunas
                nome, s, cat = novo.rpartition(" / ")
                if s and nome.strip():
                    row["Tipo_Acao"], row["Categoria_Tipo_Acao"] = nome.strip(), cat.strip()
                else:
                    row["Tipo_Acao"] = novo
            else:
                row[col] = novo
            mudou = True
    return mudou


def trocar(sessao: dict, dimensao: str, termo: str, acao: str, novo: str = "") -> dict:
    """Troca/zera o termo em TODAS as linhas do lote, no plano E no consolidado.

    Os dois guardam copia do processo: so o plano deixaria o cartao consolidado mostrando
    o valor antigo, e a proxima edicao do cartao desfaria a troca (editar_consolidado
    espelha o cartao DE VOLTA no plano). Muta `sessao` em memoria; quem chama salva.
    """
    if acao not in ACOES_TROCA:
        raise ValueError("acao invalida (use %s)" % ", ".join(ACOES_TROCA))
    if dimensao not in ROTULOS:
        raise ValueError("dimensao desconhecida: %s" % dimensao)
    novo = (novo or "").strip()
    if acao == "trocar" and not novo:
        raise ValueError("informe por qual termo trocar")
    alvo = vinculo.norm(termo)
    ids = []
    if acao == "criar":                                # manter: nada muda nas linhas
        return {"n_linhas": 0, "ids": []}
    for row in sessao.get("processos") or []:
        if _aplicar_linha(row, dimensao, alvo, acao, novo):
            ids.append(str(row.get("Id") or ""))
    for c in sessao.get("consolidado") or []:
        proc = c.get("processo")
        if isinstance(proc, dict) and _aplicar_linha(proc, dimensao, alvo, acao, novo):
            res = c.setdefault("resumo", {})           # espelha o cabecalho do cartao
            res["situacao"] = proc.get("Situacao") or ""
            res["tipo_acao"] = proc.get("Tipo_Acao") or ""
            res["unidade"] = proc.get("Unidade") or ""
    return {"n_linhas": len(set(ids)), "ids": sorted(set(ids))[:50]}

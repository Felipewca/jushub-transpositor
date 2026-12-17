# -*- coding: utf-8 -*-
"""backend/pastas_sessao.py - etapa 4: a pasta no Arquivo Virtual dos processos que ESTA transposicao criou.

ENTRADA : os processos gravados de uma sessao (linhas com `_gravado`) + o NEXTT de destino (so' leitura)
PROCESSO: (1) achar o numero de cada um no destino: o Gravar direto ja' o traz; na importacao por planilha o NEXTT
          responde so' com a contagem, entao se procura pelo CNJ ou, sem CNJ, entre os processos criados depois do
          envio. (2) antes de criar qualquer pasta, reler o processo daquele numero e conferir que e' o desta linha
SAIDA   : achar() sugere numeros; conferir() diz o que cada numero e' no destino e o que impede. Quem cria a pasta
          continua sendo criacao_pasta.py
TELEMETRIA: cada linha sai com o numero e de onde ele veio, ou com o motivo de nao haver numero
FALLBACK (P3): leitura que falha vira motivo na linha, nunca "nao existe"; a pessoa pode digitar o numero
IDEMPOTENTE: aqui nada escreve. A criacao pula pasta que ja' existe
"""
from __future__ import annotations

import os
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor

import vinculo

NUMEROS_DO_PROCESSO = ("numero", "numeroAdministrativo", "numeroTribunalEspecial")
TETO_NOVOS = 3000
FEITA_AQUI = ("criada", "criada_peca_pendente")


def dono_do_arquivo() -> str:
    """O ambiente a que o Arquivo Virtual pertence. O nome da pasta e' o numero do processo, e o mesmo numero em outro
    ambiente e' outro processo: so' se cria pasta de processo gravado neste."""
    return os.environ.get("TRANSPOSITOR_ARQUIVO_DE", "rrodrigues")


def _n(s) -> str:
    t = unicodedata.normalize("NFKD", "" if s is None else str(s))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.upper().split())


def cnj_de(row: dict) -> str:
    d = vinculo.so_digitos(row.get("Numero_Processo_CNJ"))
    return d if len(d) == 20 else ""


def id_conhecido(row: dict) -> int | None:
    """O numero do processo no destino que a sessao ja' sabe: o que o NEXTT devolveu ao criar, ou o que ja' foi
    conferido ao criar a pasta. Pasta que "ja existia" nao fixa o numero: pode ter sido um numero digitado errado."""
    p = row.get("_pasta_av") or {}
    da_pasta = p.get("id") if p.get("status") in FEITA_AQUI else None
    for v in ((row.get("_gravado") or {}).get("id"), da_pasta):
        s = str(v or "").strip()
        if s.isdigit() and int(s) > 0:
            return int(s)
    return None


def criados(data: dict) -> list[tuple[int, dict]]:
    return [(i, r) for i, r in enumerate(data.get("processos") or []) if r.get("_gravado")]


def resumo_linha(i: int, row: dict) -> dict:
    p = row.get("_pasta_av") or {}
    return {"i": i, "id_linha": str(row.get("Id")), "cnj": row.get("Numero_Processo_CNJ") or "",
            "cliente": row.get("Cliente_01") or "", "parte": row.get("Parte_Adversa_01") or "",
            "tipo_acao": row.get("Tipo_Acao") or "", "id": id_conhecido(row),
            "pasta": {"status": p.get("status"), "quando": p.get("quando"), "id": p.get("id")} if p.get("status") else None}


# ---------------------------------------------------------------- leituras no destino
def maior_id(cli) -> int | None:
    """O maior numero de processo do destino agora. Tirado logo antes de um envio, separa o que o envio criou do que
    ja' estava la'. None se nao deu para olhar (o envio segue sem isso)."""
    try:
        ids = []
        for fin in (False, True):
            d = cli.listar_processos(length=1, finalizados=fin)["data"]
            if d:
                ids.append(int(d[0]["id"]))
        return max(ids) if ids else 0
    except Exception:  # noqa: BLE001
        return None


def ler(cli, ids) -> dict[int, dict]:
    """{numero: linha da listagem do NEXTT} dos numeros que existem no destino (em andamento ou encerrados)."""
    out: dict[int, dict] = {}
    pedidos = list(dict.fromkeys(int(x) for x in ids))
    for fin in (False, True):
        falta = [x for x in pedidos if x not in out]
        for k in range(0, len(falta), 100):
            fatia = falta[k:k + 100]
            r = cli.listar_processos(length=len(fatia) + 5, finalizados=fin, extra_filtros={"id": fatia})
            data = r.get("data") if isinstance(r, dict) else None
            if not isinstance(data, list):
                raise RuntimeError("o NEXTT respondeu à listagem de processos num formato inesperado")
            for x in data:
                if x.get("id") in fatia:
                    out[int(x["id"])] = x
    return out


def novos_desde(cli, apos: int) -> list[dict]:
    """Os processos do destino com numero maior que `apos`."""
    out: dict[int, dict] = {}
    for fin in (False, True):
        start = 0
        while True:
            r = cli.listar_processos(start=start, length=200, finalizados=fin)
            data = r.get("data") if isinstance(r, dict) else None
            if not isinstance(data, list):
                raise RuntimeError("o NEXTT respondeu à listagem de processos num formato inesperado")
            for x in data:
                if int(x["id"]) > apos:
                    out[int(x["id"])] = x
            if not data or min(int(x["id"]) for x in data) <= apos:
                break
            start += len(data)
            if start >= TETO_NOVOS:
                raise RuntimeError("há processos demais criados depois deste envio para procurar sozinho")
    return list(out.values())


def ids_com_cnj(cli, cnj: str) -> list[int]:
    d = cli._req("GET", "/api/Processo/Select2Detail/%s/Todos" % cli.slug, params={"term": cnj})
    res = d.get("results") if isinstance(d, dict) else None
    if not isinstance(res, list):
        raise RuntimeError("o NEXTT respondeu à busca por número num formato inesperado")
    alvo = vinculo.so_digitos(cnj)
    return list(dict.fromkeys(int(x["id"]) for x in res
                              if any(vinculo.so_digitos(x.get(k)) == alvo for k in NUMEROS_DO_PROCESSO)))


def descricao(proc: dict) -> dict:
    d = str(proc.get("dataCadastro") or "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", d)
    return {"id": int(proc["id"]), "numero": proc.get("numero") or "", "cliente": proc.get("cliente") or "",
            "parte": proc.get("parteAdversa") or "", "tipo_acao": proc.get("tipoAcao") or "",
            "cadastrado": "%s/%s/%s" % (m.group(3), m.group(2), m.group(1)) if m else d}


# ---------------------------------------------------------------- e' o processo desta linha?
def _alfa(v) -> str:
    return re.sub(r"[^0-9A-Z]", "", _n(v))


def _nomes_batem(da_linha: set, la: str) -> bool:
    return la in da_linha or any(p.strip() in da_linha for p in re.split(r"[;,/]", la) if p.strip())


def nao_bate(row: dict, proc: dict) -> str:
    """'' se o processo lido no destino pode ser o desta linha; senao, o motivo em portugues."""
    pid = int(proc["id"])
    apos = (row.get("_gravado") or {}).get("apos")
    if isinstance(apos, int) and pid <= apos:
        return "o processo nº %d já existia no NEXTT antes desta gravação" % pid
    clientes = {_n(row.get("Cliente_01")), _n(row.get("Cliente_02"))} - {""}
    la = _n(proc.get("cliente"))
    de_quem = "o processo nº %d no NEXTT é de %s, e esta linha é de %s" % (
        pid, proc.get("cliente") or "(sem cliente)", row.get("Cliente_01") or row.get("Cliente_02"))
    cnj = cnj_de(row)
    if cnj:
        if not any(vinculo.so_digitos(proc.get(k)) == cnj for k in NUMEROS_DO_PROCESSO):
            outro = proc.get("numero") or "sem número"
            return "o processo nº %d no NEXTT é %s, e esta linha é o %s" % (pid, outro, row.get("Numero_Processo_CNJ"))
        # desdobramentos dividem o CNJ: o numero igual nao basta se o cliente e' outro
        return de_quem if clientes and la and not _nomes_batem(clientes, la) else ""
    if not clientes:
        return "esta linha não tem CNJ nem cliente: não tenho como conferir que o nº %d é dela" % pid
    if not _nomes_batem(clientes, la):
        return de_quem
    meus = [str(row.get(k)).strip() for k in ("Numero_Processo_CNJ", "Numero_Administrativo", "Numero_Tribunal") if _alfa(row.get(k))]
    deles = [str(proc.get(k)).strip() for k in NUMEROS_DO_PROCESSO if _alfa(proc.get(k))]
    if meus and deles and not {_alfa(x) for x in meus} & {_alfa(x) for x in deles}:
        return "o processo nº %d no NEXTT tem o número %s, e esta linha é o %s" % (pid, deles[0], meus[0])
    partes = {_n(row.get("Parte_Adversa_01")), _n(row.get("Parte_Adversa_02"))} - {""}
    pl = _n(proc.get("parteAdversa"))
    if partes and pl and not _nomes_batem(partes, pl):
        return "o processo nº %d no NEXTT é contra %s, e esta linha é contra %s" % (
            pid, proc.get("parteAdversa"), row.get("Parte_Adversa_01") or row.get("Parte_Adversa_02"))
    return ""


# ---------------------------------------------------------------- achar os numeros
def achar(cli, data: dict, orcamento_s: int = 60, paralelo: int = 5) -> dict:
    """{i: {id, certo, candidatos, motivo}} para os processos gravados cujo numero a sessao nao sabe.
    `certo` so' com CNJ, um unico processo com ele E o marco de antes do envio (sem o marco, o unico pode ser um
    processo antigo); o resto e' no maximo uma sugestao, que a pessoa confirma."""
    linhas = criados(data)
    ocupados = {id_conhecido(r) for _, r in linhas} - {None}
    falta = [(i, r) for i, r in linhas if id_conhecido(r) is None]
    out: dict = {i: {"id": None, "certo": False, "candidatos": [], "motivo": ""} for i, _ in falta}
    t0 = time.monotonic()

    com = [(i, r) for i, r in falta if cnj_de(r)]

    def uma(item):
        i, r = item
        if time.monotonic() - t0 > orcamento_s:
            return i, None, "não deu tempo de procurar: tente de novo"
        try:
            c = type(cli)(cli.tenant_key, timeout=30)          # cliente proprio da thread
            return i, ids_com_cnj(c, r.get("Numero_Processo_CNJ")), ""
        except Exception as e:  # noqa: BLE001
            return i, None, "não consegui procurar no NEXTT: %s" % str(e)[:160]

    por_i: dict[int, list[int]] = {}
    if com:
        with ThreadPoolExecutor(max_workers=max(1, paralelo)) as ex:
            for i, ids, erro in ex.map(uma, com):
                if ids is None:
                    out[i]["motivo"] = erro
                else:
                    por_i[i] = [x for x in ids if x not in ocupados]
    if por_i:
        try:
            lidos = ler(cli, [x for ids in por_i.values() for x in ids])
        except Exception as e:  # noqa: BLE001
            lidos = None
            for i in por_i:
                out[i]["motivo"] = "não consegui ler os processos no NEXTT: %s" % str(e)[:160]
        if lidos is not None:
            rows = dict(com)
            for i, ids in por_i.items():
                cands = [lidos[x] for x in ids if x in lidos and not nao_bate(rows[i], lidos[x])]
                out[i]["candidatos"] = [descricao(p) for p in cands]
                if len(cands) == 1:
                    out[i]["id"] = int(cands[0]["id"])
                    if isinstance((rows[i].get("_gravado") or {}).get("apos"), int):
                        out[i]["certo"] = True
                    else:
                        out[i]["motivo"] = "achei pelo CNJ, mas não sei se foi criado agora ou se já estava lá: confira antes de marcar"
                elif cands:
                    out[i]["motivo"] = "há %d processos com este número no NEXTT: escolha qual é" % len(cands)
                else:
                    out[i]["motivo"] = "não achei no NEXTT um processo novo com este número"
        # o mesmo CNJ em duas linhas da sessao: nenhuma delas fica com o numero sozinha
        vezes: dict[int, int] = {}
        for v in out.values():
            if v["id"]:
                vezes[v["id"]] = vezes.get(v["id"], 0) + 1
        for v in out.values():
            if v["id"] and vezes[v["id"]] > 1:
                v["id"], v["certo"], v["motivo"] = None, False, "mais de uma linha desta sessão tem este número: confira qual é qual"

    sem = [(i, r) for i, r in falta if not cnj_de(r)]
    marcos = [(r.get("_gravado") or {}).get("apos") for _, r in sem]
    marcos = [m for m in marcos if isinstance(m, int)]
    novos, erro = [], ""
    if marcos:
        try:
            novos = novos_desde(cli, min(marcos))
        except Exception as e:  # noqa: BLE001
            erro = "não consegui listar os processos novos no NEXTT: %s" % str(e)[:160]
    tomados = ocupados | {v["id"] for v in out.values() if v["certo"]}
    iguais: dict[str, int] = {}
    for _, r in sem:
        iguais[_n(r.get("Cliente_01"))] = iguais.get(_n(r.get("Cliente_01")), 0) + 1
    for i, r in sem:
        if not isinstance((r.get("_gravado") or {}).get("apos"), int):
            out[i]["motivo"] = "sem CNJ para procurar: digite o número que o NEXTT deu a este processo"
            continue
        if erro:
            out[i]["motivo"] = erro
            continue
        cands = sorted((p for p in novos if int(p["id"]) not in tomados and not cnj_digitos(p) and not nao_bate(r, p)),
                       key=lambda p: int(p["id"]))
        out[i]["candidatos"] = [descricao(p) for p in cands[:12]]
        if len(cands) == 1 and iguais[_n(r.get("Cliente_01"))] == 1:
            out[i]["id"], out[i]["motivo"] = int(cands[0]["id"]), "sem CNJ: achei pelo cliente, confira antes de marcar"
        elif cands:
            out[i]["motivo"] = "sem CNJ, e há mais de uma possibilidade para este cliente: escolha qual é"
        else:
            out[i]["motivo"] = "não achei um processo novo deste cliente no NEXTT: digite o número"
    return out


def cnj_digitos(proc: dict) -> bool:
    return len(vinculo.so_digitos(proc.get("numero"))) == 20


def conferir(cli, data: dict, itens: list[tuple[int, str, int]]) -> tuple[list[dict], list[str]]:
    """itens: (i, id_linha, numero). Devolve (o que cada numero e' no destino, problemas). Com problema, nao se cria nada."""
    linhas = data.get("processos") or []
    problemas: list[str] = []
    validos = []
    de_outra = {id_conhecido(r): i for i, r in criados(data) if id_conhecido(r) is not None}
    vistos: dict[int, int] = {}
    for i, id_linha, pid in itens:
        if not 0 <= i < len(linhas) or str(linhas[i].get("Id")) != str(id_linha):
            problemas.append("a lista de processos desta sessão mudou desde que você abriu a tela: recarregue a página")
            continue
        row = linhas[i]
        nome = row.get("Numero_Processo_CNJ") or row.get("Cliente_01") or ("linha %s" % id_linha)
        if not row.get("_gravado"):
            problemas.append("%s: este processo não foi gravado por esta transposição" % nome)
        elif pid <= 0:
            problemas.append("%s: falta o número do processo no NEXTT" % nome)
        elif id_conhecido(row) not in (None, pid):
            problemas.append("%s: o número deste processo no NEXTT é %d, e não %d" % (nome, id_conhecido(row), pid))
        elif pid in vistos or de_outra.get(pid, i) != i:
            problemas.append("%s: o nº %d já está em outra linha desta sessão" % (nome, pid))
        else:
            vistos[pid] = i
            validos.append((i, row, nome, pid))
    out = []
    if validos:
        lidos = ler(cli, [pid for *_, pid in validos])
        for i, row, nome, pid in validos:
            p = lidos.get(pid)
            if p is None:
                problemas.append("%s: não existe processo nº %d no NEXTT de destino" % (nome, pid))
                continue
            motivo = nao_bate(row, p)
            # o numero que o proprio NEXTT devolveu ao criar nao depende de o nome ou o CNJ terem ficado iguais
            if motivo and str((row.get("_gravado") or {}).get("id") or "") != str(pid):
                problemas.append(motivo)
                continue
            out.append({"i": i, "id": pid, "processo": descricao(p)})
    return out, problemas

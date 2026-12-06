# -*- coding: utf-8 -*-
"""backend/ajuste_area_ficha.py - copia a Area do Direito e a ficha personalizada de um processo MODELO
para outros processos do mesmo ambiente (caso real: modelo 10987 -> 10988..11010 no rrodrigues).

ENTRADA : tenant, id do modelo, ids alvo
PROCESSO: (1) le o modelo AO VIVO (area + ficha); (2) para cada alvo le o estado atual; (3) monta o que
          falta: POST da ficha (como a tela: ProcessoFormularioPersonalizado/{t}) e depois o PUT do processo
          com a area (corpo inteiro, montado por pontas._payload_update - o que ja' protege apensos,
          fichas e vinculos); (4) so' com --executar grava; (5) le de volta e confere
SAIDA   : plano (default = DRY-RUN, nao escreve) ou relatorio com antes/depois por id
TELEMETRIA: contagens por acao; id que falha fica no relatorio com o motivo
FALLBACK (P3): falha num id nao para os outros
IDEMPOTENTE: area ja' igual -> nao faz PUT; ficha do mesmo formulario ja' existe -> nao cria

ORDEM: ficha ANTES do PUT. A tela faz assim (modelo 10987: ficha criada 09:42:54, processo editado 09:42:56)
e o PUT relê as fichas do processo e reenvia os ids - se o PUT fosse primeiro, a ficha nasceria sem o PUT
que a "prende" ao processo.

ESCRITA: passa por pontas._permitir_escrita. Em rrodrigues a trava so' abre com autorizacao explicita do
Felipe, em commit isolado (ver memoria hte-8357-lote-derivados). Backup antes: data/ajuste_area_ficha/.

Uso:
    python backend/ajuste_area_ficha.py --tenant rrodrigues --modelo 10987 --de 10988 --ate 11010
    python backend/ajuste_area_ficha.py ... --executar        (so' com a trava aberta)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[3]))     # raiz do Lexis: core.nextt_escrita

import config                     # noqa: E402
import fichas_destino             # noqa: E402
import pontas                     # noqa: E402

DIR = config.DATA_DIR / "ajuste_area_ficha"
VOLATEIS = {"dataEdicao", "usuarioEdicao", "dataUpdateEtapa", "dataUltimoAndamento"}


def _item(cli, pid) -> dict:
    r = cli._req("GET", "/api/Processo/Item/%s/%s" % (cli.slug, pid))
    return (r.get("object") if isinstance(r, dict) else r) or {}


def _ids_areas(o: dict) -> list:
    return sorted(a.get("id") for a in (o.get("areasDireito") or []) if a.get("id"))


def _difere(a, b, c="") -> list:
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in VOLATEIS:
                continue
            out += _difere(a.get(k), b.get(k), c + "/" + k)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((c, "len %d -> %d" % (len(a), len(b))))
        else:
            for i, (x, y) in enumerate(zip(a, b)):
                out += _difere(x, y, "%s[%d]" % (c, i))
    elif a != b:
        out.append((c, "%r -> %r" % (a, b)))
    return out


def ler_modelo(cli, modelo: int, backup: str | None = None) -> dict:
    """Modelo AO VIVO, ou do backup (JSON do 'antes') quando o ambiente-alvo nao tem o modelo - caso do
    ensaio em 'apresentacao', que e' espelho mas nao tem o 10987 preenchido."""
    if backup:
        b = json.loads(Path(backup).read_text(encoding="utf-8"))[str(modelo)]
        areas = [{"id": x["id"], "text": x.get("text")} for x in (b["item"].get("areasDireito") or []) if x.get("id")]
        if not areas or not b.get("fichas"):
            raise SystemExit("o backup nao traz area/ficha do modelo %s" % modelo)
        return {"areas": areas, "fichas": b["fichas"]}
    o = _item(cli, modelo)
    areas = [{"id": a["id"], "text": a.get("text")} for a in (o.get("areasDireito") or []) if a.get("id")]
    fichas = cli.fichas_cruas(modelo)
    if not areas:
        raise SystemExit("o modelo %s nao tem Area do Direito - nada a copiar" % modelo)
    if not fichas:
        raise SystemExit("o modelo %s nao tem ficha - nada a copiar" % modelo)
    return {"areas": areas, "fichas": fichas}


def planejar(cli, modelo_dados: dict, alvos: list[int]) -> list[dict]:
    ids_area = sorted(a["id"] for a in modelo_dados["areas"])
    itens = []
    for pid in alvos:
        it = {"id": pid, "acoes": []}
        try:
            o = _item(cli, pid)
            if not o.get("processo"):
                it["erro"] = "processo nao existe"
                itens.append(it)
                continue
            it["antes"] = o
            ja_forms = {f.get("idFormularioPersonalizado") for f in cli.fichas_cruas(pid)}
            for raw in modelo_dados["fichas"]:
                fid = raw.get("idFormularioPersonalizado")
                if fid in ja_forms:
                    continue
                corpo, perdidos = fichas_destino.montar_corpo(raw, {"id": fid}, cli.campos_cached(fid), pid)
                it["acoes"].append({"tipo": "ficha", "formulario": raw.get("nomeFormulario"), "corpo": corpo,
                                    "perdidos": perdidos})
            if _ids_areas(o) != ids_area:
                it["acoes"].append({"tipo": "area", "de": _ids_areas(o), "para": ids_area})
        except Exception as e:  # noqa: BLE001
            it["erro"] = str(e)[:300]
        itens.append(it)
    return itens


def conferir_put(ponta, it: dict, ids_area: list) -> dict:
    """Monta o corpo do PUT (so' leitura) e prova que a unica diferenca para o estado atual e' a area
    (e, se a ficha for criada antes, o id dela em idsFichasPersonalizadas)."""
    base = ponta._payload_update(it["id"], {})
    novo = ponta._payload_update(it["id"], {"idAreaDireito": ids_area})
    dif = [d for d in _difere(base, novo)]
    return {"campos_do_corpo": len(novo), "diferencas": dif,
            "ok": [d[0] for d in dif] == ["/idAreaDireito"] or not dif}


def executar(ponta, cli, it: dict, ids_area: list) -> dict:
    """ESCRITA. Ficha primeiro, depois o PUT (a tela faz nessa ordem)."""
    pontas._permitir_escrita(ponta.id, "AJUSTE de area/ficha")
    res = {"id": it["id"], "feito": []}
    for a in it["acoes"]:
        if a["tipo"] == "ficha":
            r = cli.criar_ficha_processo(a["corpo"])
            res["feito"].append({"ficha": a["formulario"], "id_ficha": ((r or {}).get("object") or {}).get("id")})
    if any(a["tipo"] == "area" for a in it["acoes"]) or any(a["tipo"] == "ficha" for a in it["acoes"]):
        # PUT mesmo sem mudar area quando criou ficha: e' ele que a "prende" ao processo (como na tela)
        r = ponta.escrever("processos", str(it["id"]), {"idAreaDireito": ids_area})
        res["feito"].append({"put": r})
    return res


def verificar(cli, it: dict, modelo_dados: dict, ids_area: list) -> dict:
    o = _item(cli, it["id"])
    forms = {f.get("idFormularioPersonalizado") for f in cli.fichas_cruas(it["id"])}
    esperados = {f.get("idFormularioPersonalizado") for f in modelo_dados["fichas"]}
    dif = [d for d in _difere(it["antes"], o) if d[0] not in ("/areasDireito", "/processo/dataEdicao")
           and not d[0].startswith("/areasDireito")]
    return {"area_ok": _ids_areas(o) == ids_area, "ficha_ok": esperados <= forms,
            "outras_diferencas": dif}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tenant", default="rrodrigues")
    ap.add_argument("--modelo", type=int, required=True)
    ap.add_argument("--de", type=int, required=True)
    ap.add_argument("--ate", type=int, required=True)
    ap.add_argument("--modelo-backup", default=None, help="le o modelo deste JSON em vez do ambiente")
    ap.add_argument("--executar", action="store_true", help="grava (default = dry-run)")
    ap.add_argument("--max", type=int, default=None, help="no maximo N ids com acao")
    a = ap.parse_args(argv)

    ponta = pontas.PontaNextt(a.tenant)
    cli = ponta._cliente()
    alvos = [i for i in range(a.de, a.ate + 1) if i != a.modelo]
    t0 = time.time()
    modelo = ler_modelo(cli, a.modelo, a.modelo_backup)
    ids_area = sorted(x["id"] for x in modelo["areas"])
    print("modelo %s: area %s | fichas %s" % (
        a.modelo, [x["text"] for x in modelo["areas"]], [f.get("nomeFormulario") for f in modelo["fichas"]]))
    itens = planejar(cli, modelo, alvos)
    resumo = {"ids": len(itens), "com_acao": 0, "sem_acao": 0, "erro": 0, "ficha": 0, "area": 0}
    for it in itens:
        if it.get("erro"):
            resumo["erro"] += 1
            continue
        if not it["acoes"]:
            resumo["sem_acao"] += 1
            continue
        resumo["com_acao"] += 1
        for x in it["acoes"]:
            resumo[x["tipo"]] += 1
        if not a.executar:
            it["put"] = conferir_put(ponta, it, ids_area)
    print(json.dumps(resumo, ensure_ascii=False))

    DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    rel = {"quando": stamp, "tenant": a.tenant, "modelo": a.modelo, "executou": a.executar,
           "resumo": resumo, "itens": []}
    feitos = 0
    for it in itens:
        linha = {"id": it["id"], "acoes": [{k: v for k, v in x.items() if k != "corpo"} for x in it["acoes"]],
                 "erro": it.get("erro"), "put": it.get("put")}
        if a.executar and it["acoes"] and not it.get("erro") and (a.max is None or feitos < a.max):
            try:
                linha["resultado"] = executar(ponta, cli, it, ids_area)
                linha["verificacao"] = verificar(cli, it, modelo, ids_area)
                feitos += 1
            except Exception as e:  # noqa: BLE001
                linha["falha"] = str(e)[:300]
        rel["itens"].append(linha)
        marca = ("ERRO " + it["erro"]) if it.get("erro") else (
            "ok" if not it["acoes"] else ", ".join(x["tipo"] for x in it["acoes"]))
        print("  %s: %s%s" % (it["id"], marca, "" if not it.get("put") else
                              "  [PUT so difere em %s]" % [d[0] for d in it["put"]["diferencas"]]))
    caminho = DIR / ("%s_%s.json" % ("execucao" if a.executar else "dryrun", stamp))
    caminho.write_text(json.dumps(rel, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print("relatorio:", caminho, "| %.1fs" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# -*- coding: utf-8 -*-
"""backend/tela_editar.py - edicao feita na aba "Tela a tela", no lado Destino.

ENTRADA : a sessao, a linha aberta (posicao + Id) e so os campos mudados, cada um com o valor que a tela tinha (de) e o
          novo (para): colunas do processo e/ou campos do cadastro de uma pessoa do lote
PROCESSO: confere tudo antes de mexer em qualquer coisa (tudo ou nada); escreve nas linhas PLANAS (a fonte da planilha) e
          espelha no cartao consolidado; renomear um cadastro leva o nome novo aos processos deste lote que o citam
SAIDA   : {"mudou": n, "avisos": [...]}; validacao e planilha dos tipos tocados ficam invalidas (revalidar antes de gravar).
          Se a edicao muda o que o Transpor automatico levaria num campo que a pessoa NAO editou (uma regra deixa de valer),
          nada e' salvo sem confirmado=True: volta {"mudou": 0, "efeitos": [...]} para a tela perguntar
TELEMETRIA: "mudou" e os avisos voltam para a tela
FALLBACK (P3): valor que mudou por baixo -> Conflito (409); linha ou pessoa que nao se edita -> Recusa (400); nada e' salvo
IDEMPOTENTE: repetir o mesmo pedido acha o valor ja no lugar e nao muda nada. Nao fala com o NEXTT.
"""
from __future__ import annotations

import copy

import tela
from tela import _n, _txt

LISTAS = ("clientes", "partes_adversas")
NOME = "nome_completo_razao_social"


class Recusa(Exception):
    """Este campo, linha ou pessoa nao se edita."""


class Conflito(Exception):
    """A sessao mudou desde que a tela leu."""


def _par(c, onde: str) -> tuple[str, str]:
    if not isinstance(c, dict) or not isinstance(c.get("para"), str) or not isinstance(c.get("de", ""), str):
        raise Recusa("Edição mal formada em %s." % onde)
    return _txt(c.get("de", "")), _txt(c["para"])


def _conferir(atual, de: str, para: str, onde: str) -> bool:
    """True se ha o que escrever. Valor que nao e' nem o que a tela leu nem o que ela quer por = mudou por baixo."""
    a = _txt(atual)
    if a == para:
        return False
    if a != de:
        raise Conflito("O campo %s mudou desde que você abriu a tela. Descarte, confira o valor de agora e edite de novo." % onde)
    return True


def _espelhar_processo(data: dict, row: dict, cols: dict) -> None:
    rid = str(row.get("Id"))
    for c in data.get("consolidado") or []:
        p = c.get("processo")
        if not isinstance(p, dict) or str(p.get("Id")) != rid:
            continue
        p.update(cols)
        resumo = c.setdefault("resumo", {})
        for col, chave in (("Numero_Processo_CNJ", "numero"), ("Cliente_01", "cliente"), ("Parte_Adversa_01", "parte_adversa"),
                           ("Situacao", "situacao"), ("Tipo_Acao", "tipo_acao"), ("Unidade", "unidade")):
            if col in cols:
                resumo[chave] = cols[col]


def _efeitos(antes: dict, depois: dict, editadas: dict) -> list:
    """O que passa a ir diferente no Transpor automatico em colunas que a pessoa nao escreveu. editadas: {linha: {colunas}}."""
    out = []
    for k, (a, b) in enumerate(zip(antes.get("processos") or [], depois.get("processos") or [])):
        if a == b:
            continue
        va, vb = tela.vai(antes, k), tela.vai(depois, k)
        for col in tela.EDITAVEIS:
            if col in editadas.get(k, ()) or _txt(a.get(col)) != _txt(b.get(col)):
                continue
            if _txt(va.get(col)) != _txt(vb.get(col)):
                out.append({"processo": k + 1, "campo": tela.rotulo_de(col), "antes": _txt(va.get(col)), "depois": _txt(vb.get(col))})
    return out


def aplicar(data: dict, i: int, id_linha: str, campos: dict, fichas: list, confirmado: bool = False) -> dict:
    novo = copy.deepcopy(data)           # trabalha numa copia: recusa, conflito ou pergunta nao deixam nada pela metade
    r = _escrever(novo, i, id_linha, campos, fichas)
    if not r["mudou"]:
        return r
    if not confirmado:
        efeitos = _efeitos(data, novo, {i: set(campos or {})})
        if efeitos:
            return {"mudou": 0, "avisos": [], "efeitos": efeitos}
    data.clear()
    data.update(novo)
    return r


def _escrever(data: dict, i: int, id_linha: str, campos: dict, fichas: list) -> dict:
    linhas = data.get("processos") or []
    if not 0 <= i < len(linhas) or _txt(linhas[i].get("Id")) != _txt(id_linha):
        raise Conflito("A lista de processos desta sessão mudou desde que você abriu a tela. Recarregue a página.")
    row = linhas[i]

    avisos: list = []
    tocados = set()
    n = 0

    if campos:
        motivo = tela.trava_linha(data, i)
        if motivo:
            raise Recusa(motivo)
    no_processo: dict = {}
    for col, c in (campos or {}).items():
        if col not in tela.EDITAVEIS:
            raise Recusa("O campo %s não se edita por esta tela." % col)
        de, para = _par(c, col)
        if _conferir(row.get(col), de, para, tela.rotulo_de(col)):
            no_processo[col] = para
    if no_processo:
        row.update(no_processo)
        _espelhar_processo(data, row, no_processo)
        tocados.add("processos")
        n += len(no_processo)

    for f in fichas or []:
        lista, pos = f.get("lista"), f.get("pos")
        cadastros = data.get(lista) or [] if lista in LISTAS else []
        if type(pos) is not int or not 0 <= pos < len(cadastros):
            raise Conflito("Os cadastros desta sessão mudaram desde que você abriu a tela. Recarregue a página.")
        cad = cadastros[pos]
        novos = f.get("campos") or {}
        nome_antes = _txt(f.get("nome"))
        nome_novo = _par(novos[NOME], NOME)[1] if NOME in novos else nome_antes
        if _txt(cad.get(NOME)) not in (nome_antes, nome_novo):
            raise Conflito("Os cadastros desta sessão mudaram desde que você abriu a tela. Recarregue a página.")
        motivo = tela.trava_cadastro(data, lista, pos)
        if motivo:
            raise Recusa(motivo)
        muda = {}
        for k, c in novos.items():
            if str(k).startswith("_") or k not in cad:
                raise Recusa("O campo %s não se edita por esta tela." % k)
            de, para = _par(c, k)
            if k == NOME and not para:
                raise Recusa("O nome da pessoa não pode ficar vazio.")
            if _conferir(cad.get(k), de, para, k.replace("_", " ")):
                muda[k] = para
        if not muda:
            continue
        antes = _txt(cad.get(NOME))
        novo = muda.get(NOME)
        if novo is not None and _n(novo) != _n(antes):
            # o processo liga a pessoa pelo nome: dar a ela o nome de outra ligaria o processo a pessoa errada
            for outra in LISTAS:
                if any(x is not cad and _n(novo) in tela.nomes_de(x) for x in data.get(outra) or []):
                    raise Recusa("Já há outra pessoa chamada %s neste lote. Como o processo liga a pessoa pelo nome, renomear juntaria as duas. "
                                 "Se este processo é dessa outra pessoa, troque o nome no campo do processo." % novo)
        for card in data.get("consolidado") or []:
            for x in card.get(lista) or []:
                if isinstance(x, dict) and _n(x.get(NOME)) == _n(antes):
                    x.update(muda)
        cad.update(muda)
        n += len(muda)
        tocados.add(lista)
        if novo is None or not antes:
            continue
        vagas = [col for _, col, _, l in tela.VAGAS if l == lista]
        presos = []
        for k, r in enumerate(linhas):
            citam = {col: novo for col in vagas if _txt(r.get(col)) and _n(r.get(col)) == _n(antes)}
            if not citam:
                continue
            if tela.trava_linha(data, k):
                presos.append(str(k + 1))
                continue
            r.update(citam)
            _espelhar_processo(data, r, citam)
            tocados.add("processos")
        if presos:
            avisos.append("%s continua com o nome antigo no%s processo%s %s, que já existe%s ou já foi gravado%s no destino."
                          % (antes, "s" if len(presos) > 1 else "", "s" if len(presos) > 1 else "", ", ".join(presos),
                             "m" if len(presos) > 1 else "", "s" if len(presos) > 1 else ""))

    for t in tocados:
        for k in ("validacao", "xlsx", "validacao_lotes"):
            (data.get(k) or {}).pop(t, None)
    return {"mudou": n, "avisos": avisos}

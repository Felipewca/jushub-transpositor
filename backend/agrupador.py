"""backend/agrupador.py - separa os documentos de uma autuacao POR PESSOA.

ENTRADA : documentos ja lidos (cada um com 'tipo' e 'achados')
PROCESSO: impressao digital -> comparacao par a par -> grupos -> anexa acessorios
SAIDA   : grupos PROPOSTOS, cada um com o MOTIVO da juncao e da separacao
TELEMETRIA: n_grupos, docs por grupo, nao atribuidos, regra que decidiu cada par
FALLBACK (P3): sem evidencia de identidade em documento nenhum -> 1 grupo so, marcado
               'indeterminado'. Nunca inventa divisao.

Nasceu de um caso real (2026-08-19): a CNH da GERMANA e a identidade do RONIVON cairam
na mesma autuacao e viraram UM cliente. Desenho completo em DESENHO_AGRUPAMENTO.md.

A REGRA QUE MANDA NO MODULO INTEIRO
-----------------------------------
Separar errado custa um clique. Juntar errado custa uma procuracao com o nome da pessoa
errada. Os dois erros nao sao comparaveis, entao todo limiar aqui erra do lado de
SEPARAR DEMAIS - e, na duvida, nao decide: devolve ao humano (CLAUDE.md 0.1).
"""
from __future__ import annotations

import re
import unicodedata

import extracao

# ---- papeis: quem PODE fundar um grupo -----------------------------------
# Tirado da autoridade que a extracao ja declara. A distincao nao e' cosmetica: o
# comprovante de residencia vem no nome do conjuge, do pai ou do locador o tempo todo,
# e continua sendo comprovante DO CLIENTE. Se ele pudesse fundar grupo, todo lote com
# conta de luz no nome do marido viraria "dois clientes".
IDENTIFICADORES = {"rg", "cnh", "cpf", "ctps", "procuracao", "contrato_honorarios",
                   "declaracao", "certidao", "ficha_atendimento"}

# Trazem nome (TRCT e contracheque trazem o do trabalhador), mas nao fundam grupo: o nome
# ali divide a linha com o do empregador e o OCR de formulario mistura os dois.
ACESSORIOS = {"comprovante_residencia", "trct", "fgts", "contracheque", "outro", ""}

MESMA, DIFERENTE, INDEFINIDO = "mesma", "diferente", "indefinido"

# Preposicoes de nome brasileiro: nao sao sobrenome, sao cola entre sobrenomes.
_LIGACOES = {"DE", "DA", "DO", "DAS", "DOS", "E"}


def _sem_acento(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()


def _tokens_nome(nome: str) -> list[str]:
    t = [p for p in re.split(r"[^A-Za-z]+", _sem_acento(nome).upper()) if len(p) > 1]
    return [p for p in t if p not in _LIGACOES]


def _edicoes(a: str, b: str, teto: int = 1) -> int:
    """Distancia de Levenshtein com desistencia cedo - so preciso saber se passa do teto."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > teto:
        return teto + 1
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        atual = [i]
        for j, cb in enumerate(b, 1):
            atual.append(min(anterior[j] + 1, atual[j - 1] + 1,
                             anterior[j - 1] + (ca != cb)))
        if min(atual) > teto:
            return teto + 1
        anterior = atual
    return anterior[-1]


def _parecidos(a: str, b: str) -> bool:
    """Uma letra de diferenca e' OCR; duas ja e' outro nome.

    Medido neste acervo: ALDENEIRA/ALDENIRA e FRANCIELDO/FRANCIELDO (acento) sairam do
    OCR da mesma pessoa. Palavra curta nao ganha tolerancia - em nome de 4 letras, uma
    letra trocada muda a pessoa.
    """
    if not a or not b:
        return False
    teto = 1 if min(len(a), len(b)) >= 5 else 0
    return _edicoes(a, b, teto) <= teto


def _so_digitos(s: str) -> str:
    return re.sub(r"\D", "", str(s or ""))


def _valor(doc: dict, campo: str) -> str:
    """Melhor valor que ESTE documento afirma para o campo (maior confianca)."""
    cands = [a for a in (doc.get("achados") or []) if a.get("campo") == campo and a.get("valor")]
    if not cands:
        return ""
    return max(cands, key=lambda a: a.get("confianca") or 0)["valor"]


# digital -> campo real do dossie
_CAMPO_DE = {"cpf": "cpf_cnpj", "nome": "nome_completo_razao_social",
             "nascimento": "data_de_nascimento", "mae": "nome_mae",
             "rg": "rg_inscricao_estadual"}


def digital(doc: dict) -> dict:
    """O que o documento afirma SOBRE O PROPRIO PORTADOR, filtrado pela AUTORIDADE.

    Dois cuidados que valem o modulo inteiro:

    1) 'mae' e 'pai' entram como CORROBORACAO, nunca como identidade: o nome da mae numa
       CNH e' o nome de OUTRA PESSOA, e usa-lo como identidade do portador funde mae e
       filha no mesmo grupo.

    2) O tipo do documento decide sobre QUE campos ele tem palavra. O comprovante de
       residencia nao tem autoridade sobre 'nome_completo_razao_social' - ele vem no
       nome do conjuge, do pai ou do locador o tempo todo. Sem este filtro, toda conta
       de luz no nome do marido acusaria "duas pessoas" e mandaria o documento para a
       fila do humano sem motivo.

       Tipo SEM entrada na AUTORIDADE (inclusive 'outro') nao sofre filtro: e' o caso da
       identidade que o classificador nao reconheceu, e ela precisa poder falar.
    """
    aut = extracao.AUTORIDADE.get(doc.get("tipo") or "")
    def pega(chave):
        campo = _CAMPO_DE[chave]
        if aut is not None and campo not in aut:
            return ""
        return _valor(doc, campo)

    cpf = _so_digitos(pega("cpf"))
    return {
        "cpf": cpf if len(cpf) == 11 and extracao.cpf_valido(cpf) else "",
        "nome": pega("nome"),
        "nascimento": _so_digitos(pega("nascimento")),
        "mae": pega("mae"),
        "rg": _so_digitos(pega("rg")),
    }


def _nomes_compativeis(na: str, nb: str) -> tuple[str, str]:
    """Compara PRIMEIRO e ULTIMO nome, nao a string inteira.

    Similaridade generica de string falha nos dois sentidos aqui: conta 'DE'/'DA'/'DOS'
    como conteudo (inflando a semelhanca entre nomes diferentes) e penaliza o nome do
    meio que o OCR come (deflando a semelhanca entre nomes iguais).
    """
    ta, tb = _tokens_nome(na), _tokens_nome(nb)
    if not ta or not tb:
        return INDEFINIDO, "nome ausente ou ilegivel"
    if not _parecidos(ta[0], tb[0]):
        return DIFERENTE, "primeiro nome incompativel ({} / {})".format(ta[0], tb[0])
    if len(ta) == 1 or len(tb) == 1:
        return INDEFINIDO, "so o primeiro nome disponivel em um dos documentos"
    if _parecidos(ta[-1], tb[-1]):
        return MESMA, "primeiro e ultimo nome batem ({} ... {})".format(ta[0], ta[-1])
    # Nome de casada muda o ultimo. NAO e' evidencia de pessoa diferente - e' falta de
    # evidencia. Quem resolve e' o CPF, ou o humano.
    return INDEFINIDO, "ultimo nome diverge ({} / {}) - pode ser nome de casada".format(
        ta[-1], tb[-1])


def comparar(da: dict, db: dict) -> tuple[str, str, str]:
    """(veredito, motivo, regra_que_decidiu). Cascata: a primeira que decide, decide."""
    if da["cpf"] and db["cpf"]:
        if da["cpf"] == db["cpf"]:
            return MESMA, "mesmo CPF", "cpf"
        return DIFERENTE, "CPF diferente", "cpf"

    if da["nome"] and db["nome"]:
        v, motivo = _nomes_compativeis(da["nome"], db["nome"])
        if v == MESMA:
            # Nascimento so DERRUBA; ele nunca promove sozinho, porque data errada de
            # OCR e' comum e nao pode fundir duas pessoas.
            if da["nascimento"] and db["nascimento"] and da["nascimento"] != db["nascimento"]:
                return DIFERENTE, "nome bate mas data de nascimento diverge", "nome"
            return MESMA, motivo, "nome"
        return v, motivo, "nome"

    return INDEFINIDO, "sem CPF e sem nome legivel", "indefinido"


class _Uniao:
    """Union-find com uniao pelo MENOR id - assim o resultado nao depende da ordem."""

    def __init__(self, ids):
        self.pai = {i: i for i in ids}

    def raiz(self, i):
        while self.pai[i] != i:
            self.pai[i] = self.pai[self.pai[i]]
            i = self.pai[i]
        return i

    def unir(self, a, b):
        ra, rb = self.raiz(a), self.raiz(b)
        if ra == rb:
            return
        menor, maior = (ra, rb) if ra < rb else (rb, ra)
        self.pai[maior] = menor


def _combina_acessorio(dig_acc: dict, membros: list[dict]) -> tuple[bool, str]:
    """Acessorio entra no grupo se BATE com alguem dele e nao contradiz ninguem."""
    bateu = ""
    for m in membros:
        v, motivo, _ = comparar(dig_acc, m["digital"])
        if v == DIFERENTE:
            return False, "contradiz {}: {}".format(m["arquivo"], motivo)
        if v == MESMA and not bateu:
            bateu = "bate com {}: {}".format(m["arquivo"], motivo)
    return bool(bateu), bateu


CAMPOS_ID = ("cpf", "nome", "nascimento", "mae")


def _identifica(reg: dict) -> bool:
    """Quem funda grupo: o TIPO diz, e a EVIDENCIA tem direito de contradizer o tipo.

    So o rotulo nao basta nos dois sentidos:
      - o comprovante de residencia traz o nome do conjuge e NAO pode fundar grupo;
      - uma identidade que o classificador nao reconheceu vira 'outro' e, so pelo
        rotulo, tambem nao fundaria - foi assim que a identidade do RONIVON entrou
        calada no grupo da GERMANA (2026-08-19).

    O criterio que separa os dois casos e' quantos campos de IDENTIDADE o documento
    afirma. Comprovante afirma um nome e mais nada. Documento de identidade afirma nome
    E nascimento E mae E CPF - ele se comporta como identificador, tenha o rotulo que
    tiver.
    """
    if reg["tipo"] in IDENTIFICADORES:
        return True
    return sum(1 for c in CAMPOS_ID if reg["digital"].get(c)) >= 2


def agrupar(documentos: list[dict]) -> dict:
    """Proposta de agrupamento. NAO altera nada - quem separa e' o humano na tela."""
    docs = sorted([d for d in documentos if d.get("sha")], key=lambda d: d["sha"])
    if not docs:
        return _resultado([], [], [], "sem documentos")

    ident, acess = [], []
    for d in docs:
        reg = {"sha": d["sha"], "arquivo": d.get("arquivo", ""), "tipo": d.get("tipo", ""),
               "digital": digital(d)}
        alvo = ident if _identifica(reg) else acess
        alvo.append(reg)

    # Identificador sem NENHUMA identidade legivel nao funda grupo - vira acessorio.
    sem_dado = [r for r in ident if not (r["digital"]["cpf"] or r["digital"]["nome"])]
    ident = [r for r in ident if r not in sem_dado]
    acess += sem_dado

    if not ident:
        # P3: sem base para dividir, mantem o comportamento de hoje - um grupo so -
        # mas DIZ que foi por falta de evidencia, nao por certeza.
        todos = acess
        return _resultado(
            [{"id": todos[0]["sha"][:8] if todos else "", "membros": todos,
              "motivos": ["nenhum documento identifica o portador"]}],
            [], [], "indeterminado")

    # --- pares ---
    decisoes, restricoes = [], set()
    u = _Uniao([r["sha"] for r in ident])
    for i, a in enumerate(ident):
        for b in ident[i + 1:]:
            v, motivo, regra = comparar(a["digital"], b["digital"])
            decisoes.append({"a": a["arquivo"], "b": b["arquivo"], "veredito": v,
                             "motivo": motivo, "regra": regra})
            if v == MESMA:
                u.unir(a["sha"], b["sha"])
            elif v == DIFERENTE:
                restricoes.add(frozenset((a["sha"], b["sha"])))

    # --- contradicao transitiva: A=B, B=C, mas A!=C ---
    for par in restricoes:
        x, y = tuple(par)
        if u.raiz(x) == u.raiz(y):
            return _resultado([{"id": "", "membros": ident + acess,
                                "motivos": ["evidencia contraditoria - nao agrupei"]}],
                              [], decisoes, "contraditorio")

    grupos = {}
    for r in ident:
        grupos.setdefault(u.raiz(r["sha"]), []).append(r)

    saida = []
    for raiz in sorted(grupos):
        membros = grupos[raiz]
        motivos = [d["motivo"] for d in decisoes
                   if d["veredito"] == MESMA
                   and d["a"] in [m["arquivo"] for m in membros]
                   and d["b"] in [m["arquivo"] for m in membros]]
        saida.append({"id": raiz[:8], "membros": membros,
                      "motivos": motivos or ["unico documento identificador do grupo"]})

    # --- acessorios ---
    nao_atribuidos = []
    for r in acess:
        if len(saida) == 1:
            # Um grupo so dispensa escolher ENTRE grupos - nao dispensa conferir se o
            # documento CONTRADIZ o unico grupo. Era o furo da primeira versao: o lote
            # GERMANA+RONIVON tinha a identidade classificada como 'outro', virou
            # acessorio, e foi anexada em silencio a' pessoa errada.
            ok, motivo = _combina_acessorio(r["digital"], saida[0]["membros"])
            if ok or not motivo:
                saida[0]["membros"].append(r)
            else:
                nao_atribuidos.append({"sha": r["sha"], "arquivo": r["arquivo"],
                                       "tipo": r["tipo"], "motivo": motivo})
            continue
        candidatos = []
        for g in saida:
            ok, motivo = _combina_acessorio(r["digital"], g["membros"])
            if ok:
                candidatos.append((g, motivo))
        if len(candidatos) == 1:
            g, motivo = candidatos[0]
            g["membros"].append(r)
            g["motivos"].append("{}: {}".format(r["arquivo"], motivo))
        else:
            nao_atribuidos.append({
                "sha": r["sha"], "arquivo": r["arquivo"], "tipo": r["tipo"],
                "motivo": ("bate com mais de um grupo" if candidatos
                           else "nao bate com nenhum grupo")})

    return _resultado(saida, nao_atribuidos, decisoes,
                      "ok" if len(saida) > 1 else "grupo_unico")


def _resultado(grupos, nao_atribuidos, decisoes, estado) -> dict:
    regras = [d["regra"] for d in decisoes if d["veredito"] != INDEFINIDO]
    return {
        "estado": estado,
        "varias_pessoas": len(grupos) > 1,
        "grupos": [{
            "id": g["id"],
            "rotulo": _rotulo(g["membros"]),
            "documentos": [{"sha": m["sha"], "arquivo": m["arquivo"], "tipo": m["tipo"]}
                           for m in g["membros"]],
            "motivos": g["motivos"][:6],
        } for g in grupos],
        "nao_atribuidos": nao_atribuidos,
        "telemetria": {
            "n_grupos": len(grupos),
            "docs_por_grupo": [len(g["membros"]) for g in grupos],
            "n_nao_atribuidos": len(nao_atribuidos),
            "regra_vencedora": max(set(regras), key=regras.count) if regras else "indefinido",
            "decisoes": decisoes[:40],
        },
    }


def _rotulo(membros: list[dict]) -> str:
    """Nome que identifica o grupo na tela - o mais completo que algum membro afirma."""
    nomes = [m["digital"]["nome"] for m in membros if m["digital"].get("nome")]
    return max(nomes, key=lambda n: len(_tokens_nome(n))) if nomes else "(sem nome legivel)"

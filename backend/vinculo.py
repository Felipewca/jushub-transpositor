# -*- coding: utf-8 -*-
"""backend/vinculo.py - vinculo entre duas pontas, e o que mudou em cada uma.

ENTRADA : um vinculo declarado (ponta A, ponta B, entidade)
PROCESSO: le as duas pontas, normaliza os campos, compara TRES VIAS contra a base
SAIDA   : relatorio do que mudou de cada lado + ordens de acerto na fila
TELEMETRIA: contagem por categoria, cobertura e tempo de cada ponta
FALLBACK (P3): ponta indisponivel -> relatorio PARCIAL e a base NAO avanca
IDEMPOTENTE: rodar 2x nao gera ordem repetida (PK = sha1 do conteudo) nem mexe na base

POR QUE NAO BASTA COMPARAR TIMESTAMP

O sincronizador do Lexis Web (core/sync_incremental.py) compara
`nextt_atualizado_em` local contra o remoto e conclui "mudou la'". Isso resolve o
problema DELE, que e' de mao unica: NEXTT manda, o cerebro obedece.

Para manter DUAS pontas em dia a pergunta e' outra - "qual das duas mudou?" - e
timestamp nao responde. Se os dois lados divergem, o lado com data mais nova tanto
pode ser o que recebeu a correcao quanto o que recebeu o erro. Sem memoria do estado
acordado, os dois casos sao identicos.

Por isso aqui se guarda a ULTIMA OBSERVACAO DE CADA LADO, e as perguntas ficam
separadas:

    divergem?   ->  A_agora  x  B_agora        (enquanto for verdade, e' relatado)
    quem mexeu? ->  A_agora  x  visto_em_A     e     B_agora  x  visto_em_B

Separar as duas resolve os dois erros classicos de uma vez. Se a memoria fosse "o
estado acordado", linha que NUNCA concordou jamais ganharia registro e ficaria sem
atribuicao para sempre - foi exatamente o que o teste sobre 250 processos reais
mostrou na primeira versao deste modulo, e por isso ele mudou. E se a divergencia
sumisse do relatorio quando a memoria avanca, divergencia nao resolvida
desapareceria sem ninguem resolver nada.

Assim, divergencia que ninguem mexeu continua aparecendo - com nome proprio,
`divergente_parado`, que e' a divergencia velha do acervo: a que ninguem nota
justamente porque nao muda.

O QUE ELE NAO FAZ

Nao escreve em ponta nenhuma. Gera ORDEM, e ordem espera aprovacao humana
(CLAUDE.md 0.1). O molde e' o do core/nextt_fila.py: dedup por hash do conteudo,
estados explicitos, nada sai da fila sozinho.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Protocol

import config

DIR = config.DATA_DIR / "vinculos"

# Categorias do diff, em ordem de gravidade para quem vai ler.
#
#   conflito                    os dois se mexeram no MESMO campo, para valores
#                               diferentes. Ninguem decide sozinho.
#   mudou_em_a / mudou_em_b     so um lado se mexeu -> da' para propagar
#   mudou_em_ambos_sem_colisao  os dois se mexeram, em campos diferentes
#   divergente_parado           divergem e NINGUEM se mexeu desde a ultima passada.
#                               E' a divergencia velha do acervo - a que ninguem
#                               nota porque nao muda. Categoria propria de proposito:
#                               ela nao pede propagacao, pede decisao de qual valor
#                               esta' certo.
#   divergente_primeira_vez     primeira vez que se olha esta linha; divergem e nao
#                               ha' observacao anterior de nenhum lado, entao nao da'
#                               para dizer quem mudou. Dizer "mudou em A" aqui seria
#                               inventar.
CATEGORIAS = ("conflito", "mudou_em_ambos_sem_colisao", "mudou_em_a", "mudou_em_b",
              "divergente_parado", "divergente_primeira_vez",
              "so_em_a", "so_em_b", "igual")

ESTADOS_ORDEM = ("aguardando_aprovacao", "aprovada", "executando",
                 "concluida", "rejeitada", "falhou")


# --------------------------------------------------------------- normalizacao
def norm(v) -> str:
    """Texto comparavel entre pontas diferentes.

    Duas pontas quase nunca escrevem igual: uma manda 'Fortaleza/CE', a outra
    'FORTALEZA - CE'; uma manda 1500.0, a outra '1.500,00'. Comparar cru acusaria
    diferenca em quase toda linha - e relatorio que acusa tudo ninguem le.

    Normaliza o que e' RUIDO DE FORMATO e nada alem disso: caixa, acento, espaco
    repetido, pontuacao de borda, forma de numero e de data. NAO tenta adivinhar
    sinonimo: 'arquivado' e 'baixado' seguem diferentes, e quem decide se sao a
    mesma coisa e' o humano.
    """
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return ("%.4f" % float(v)).rstrip("0").rstrip(".")
    s = str(v).strip()
    if not s:
        return ""
    # numero em formato brasileiro -> mesma forma canonica dos numericos
    if re.fullmatch(r"-?[\d.]{1,20},\d{1,4}", s):
        try:
            return norm(float(s.replace(".", "").replace(",", ".")))
        except ValueError:
            pass
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        try:
            return norm(float(s))
        except ValueError:
            pass
    # ISO com hora -> so a data. Hora de sincronizacao nao e' mudanca de dado, e
    # deixar passar encheria o relatorio de linha que "mudou" toda madrugada.
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?Z?", s)
    if m:
        s = m.group(1)
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m:
        s = "%s-%s-%s" % (m.group(3), m.group(2), m.group(1))
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\s+", " ", s).strip(" .,;:-/").upper()
    # Separador: 'Fortaleza/CE', 'FORTALEZA - CE' e 'Fortaleza / ce' sao o mesmo
    # lugar escrito de tres jeitos, e as duas pontas usam jeitos diferentes. Sem
    # isto o relatorio acusaria divergencia em quase toda comarca e toda vara -
    # e um relatorio que acusa tudo esconde a divergencia de verdade.
    #
    # O preco: '/' e '-' passam a ser o MESMO separador. Aceito porque neste
    # dominio nao ha' par de valores que se distinga so por isso; se algum dia
    # houver, aparece como 'igual' quando nao era, e o caso entra aqui.
    s = re.sub(r"\s*[/\-]\s*", "/", s)
    return s.strip("/")


def so_digitos(v) -> str:
    return re.sub(r"\D", "", str(v or ""))


def _sha(*partes) -> str:
    return hashlib.sha1("|".join(str(p) for p in partes).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ adaptador
class Ponta(Protocol):
    """O que uma ponta precisa saber responder para entrar num vinculo.

    Deliberadamente pequeno: quanto menor este contrato, mais barato e' plugar a
    proxima ponta - e ja sao tres (NEXTT, cerebro do Lexis, autuacoes do
    Transpositor), com o GERID esperando acesso.
    """

    id: str

    def entidades(self) -> tuple[str, ...]:
        """Que entidades esta ponta entrega ('processos', 'atividades', ...)."""

    def ler(self, entidade: str) -> Iterator[dict]:
        """Registros ja no vocabulario canonico: {'_chave': ..., campo: valor, ...}.

        A traducao de nome de campo mora NA PONTA, nunca no motor: o NEXTT chama
        'numeroProcesso' e o cerebro chama 'cnj'. Quem sabe disso e' o adaptador.
        """

    def escrever(self, entidade: str, chave: str, campos: dict) -> dict:
        """Aplica um acerto. So chamado por ordem APROVADA (CLAUDE.md 0.1)."""


@dataclass
class Vinculo:
    """Duas pontas e uma entidade. E' isto que se 'aponta'."""
    nome: str
    a: str                            # id da ponta A
    b: str                            # id da ponta B
    entidade: str
    # Por que a chave e' do VINCULO e nao da entidade: medido em 2026-08-26. A
    # primeira versao fixou CNJ para 'processos', com o argumento de que era o unico
    # identificador comum as tres pontas. A listagem do NEXTT desmentiu: so 18% das
    # linhas trazem CNJ (53 de 300 numa amostra; 10.580 processos no total) - o resto
    # e' procedimento sem numero judicial ainda, o que num escritorio previdenciario
    # e' a maioria. Chavear por CNJ marcaria 82% do acervo como 'so existe no
    # cerebro', que e' falso.
    #
    # A chave certa depende do PAR:
    #   cerebro x NEXTT   -> nextt_id  (o cerebro guarda o id do NEXTT em 98% das
    #                        linhas; o CNJ nao existe do lado do NEXTT)
    #   NEXTT x NEXTT     -> cnj       (o mesmo processo tem id DIFERENTE em cada
    #                        instalacao; casar por id juntaria processos alheios)
    chave: str = "padrao"
    campos: tuple[str, ...] = ()      # vazio = todos os campos em comum
    # De quem e' a palavra final quando os DOIS mudaram o MESMO campo. Vazio = de
    # ninguem, e todo conflito vai para decisao humana. Esse e' o default de
    # proposito: autoridade automatica em conflito e' como se perde dado sem ver.
    autoridade: dict = field(default_factory=dict)   # campo -> "a" | "b"

    @property
    def id(self) -> str:
        return _sha(self.a, self.b, self.entidade, self.chave)[:12]

    def para_json(self) -> dict:
        return {"nome": self.nome, "a": self.a, "b": self.b,
                "entidade": self.entidade, "chave": self.chave,
                "campos": list(self.campos),
                "autoridade": dict(self.autoridade), "id": self.id}


# ------------------------------------------------------------------- memoria
def _arq_visto(v: Vinculo) -> Path:
    return DIR / ("visto_%s.json" % v.id)


def carregar_visto(v: Vinculo) -> dict:
    """{chave: {"a": {campo: valor}, "b": {...}}} - a ULTIMA OBSERVACAO de cada lado.

    Nao e' "o estado acordado". A primeira versao disto guardava so o acordado, e o
    teste sobre dado real derrubou a ideia em uma passada: linha que NUNCA concordou
    nunca ganhava registro, entao ficava 'divergente sem base' para sempre e o motor
    jamais conseguia dizer quem tinha mexido. Guardar o acordado responde "qual valor
    vale"; guardar o OBSERVADO responde "quem se mexeu" - e a pergunta do Felipe e'
    a segunda.

    As duas perguntas ficaram separadas de proposito:
      divergencia = as pontas diferem AGORA          (enquanto for verdade, e' relatada)
      atribuicao  = quem saiu do que foi visto antes (so isso usa esta memoria)

    Por isso uma divergencia que ninguem resolve NAO some do relatorio: ela continua
    aparecendo, so que como 'divergente_parado' em vez de 'mudou_em_X'.
    """
    p = _arq_visto(v)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("registros") or {}
    except Exception:
        return {}


def contar_visto(v: Vinculo) -> int:
    """Quantas linhas a memoria guarda, sem carregar a memoria.

    Le so o inicio do arquivo atras de "n_registros", que gravar_visto() coloca no
    cabecalho. Arquivo antigo nao tem o campo - nesse caso cai no parse inteiro, que
    e' o comportamento de antes, e a proxima gravacao ja deixa o atalho pronto.

    Vale a pena porque a pergunta da TELA ("quantas linhas?") e' muito mais barata
    que a pergunta do MOTOR ("quais linhas?"), e ate' 2026-09-03 as duas custavam o
    mesmo: 13 MB de JSON por vinculo, a cada abertura da lista.
    """
    p = _arq_visto(v)
    if not p.exists():
        return 0
    try:
        with open(p, "r", encoding="utf-8") as f:
            comeco = f.read(400)
        m = re.search(r'"n_registros"\s*:\s*(\d+)', comeco)
        if m:
            return int(m.group(1))
    except Exception:
        pass
    return len(carregar_visto(v))


def gravar_visto(v: Vinculo, a: dict, b: dict, nota: str = "") -> None:
    """Guarda o que cada ponta mostrou nesta passada.

    So deve ser chamado apos rodada COMPLETA. Gravar depois de leitura parcial
    faria o sistema 'lembrar' de um acervo que nao foi lido inteiro, e na proxima
    passada tudo que voltasse pareceria novidade.
    """
    DIR.mkdir(parents=True, exist_ok=True)
    regs: dict[str, dict] = {}
    for chave in set(a) | set(b):
        e = {}
        if chave in a:
            e["a"] = {c: x for c, x in a[chave].items() if c != "_chave"}
        if chave in b:
            e["b"] = {c: x for c, x in b[chave].items() if c != "_chave"}
        regs[chave] = e
    # n_registros vai ANTES de "registros" de proposito: com indent=1 e ordem de
    # insercao preservada, ele cai nas primeiras linhas do arquivo, e contar_visto()
    # consegue le-lo sem parsear os 13 MB que vem depois.
    _arq_visto(v).write_text(json.dumps(
        {"vinculo": v.nome, "gravada_em": time.strftime("%Y-%m-%d %H:%M:%S"),
         "nota": nota, "n_registros": len(regs), "registros": regs},
        ensure_ascii=False, indent=1), encoding="utf-8")


def atualizar_visto_campo(v: Vinculo, chave: str, lado: str, campo: str, valor) -> None:
    """Depois de uma ordem aplicada: aquele campo daquele lado passou a ser este.

    Sem isto a proxima passada veria o valor novo, nao o reconheceria como observado,
    e proporia a mesma propagacao de novo - agora na direcao contraria.
    """
    visto = carregar_visto(v)
    visto.setdefault(chave, {}).setdefault(lado, {})[campo] = valor
    DIR.mkdir(parents=True, exist_ok=True)
    _arq_visto(v).write_text(json.dumps(
        {"vinculo": v.nome, "gravada_em": time.strftime("%Y-%m-%d %H:%M:%S"),
         "nota": "ordem aplicada", "registros": visto},
        ensure_ascii=False, indent=1), encoding="utf-8")


# --------------------------------------------------------------------- diff
def _campos_comparaveis(v: Vinculo, ra: dict, rb: dict) -> list[str]:
    if v.campos:
        return [c for c in v.campos if c in ra or c in rb]
    # So o que as DUAS pontas entregam. Campo que existe de um lado so nao e'
    # divergencia, e' ausencia de dado - acusar isso encheria o relatorio de ruido
    # e afogaria a divergencia de verdade.
    return sorted((set(ra) & set(rb)) - {"_chave"})


def comparar(v: Vinculo, a: dict, b: dict, visto: dict) -> dict:
    """Duas perguntas separadas, na ordem certa.

    1) DIVERGEM agora?  ->  compara A com B. Enquanto for verdade, e' relatado.
    2) QUEM se mexeu?   ->  compara cada lado com o que foi VISTO nele antes.

    Separar as duas e' o que impede os dois erros classicos: divergencia que some do
    relatorio porque a memoria foi atualizada, e atribuicao inventada em linha que
    nunca foi observada.

    a/b = {chave: {campo: valor}}; visto = {chave: {"a": {...}, "b": {...}}}.
    Devolve {chave: {"categoria": ..., "campos": {campo: {a, b, visto_a, visto_b, quem}}}}.
    """
    saida: dict[str, dict] = {}
    for chave in sorted(set(a) | set(b)):
        ra, rb = a.get(chave), b.get(chave)
        mem = visto.get(chave) or {}
        ma, mb = mem.get("a"), mem.get("b")

        if ra is None:
            saida[chave] = {"categoria": "so_em_b", "campos": {}}
            continue
        if rb is None:
            saida[chave] = {"categoria": "so_em_a", "campos": {}}
            continue

        difs: dict[str, dict] = {}
        for c in _campos_comparaveis(v, ra, rb):
            va, vb = norm(ra.get(c)), norm(rb.get(c))
            if va == vb:
                continue                      # nao divergem: nada a dizer
            # divergem. Agora, quem se mexeu desde a ultima observacao?
            sabia_a = ma is not None and c in ma
            sabia_b = mb is not None and c in mb
            mexeu_a = sabia_a and va != norm(ma.get(c))
            mexeu_b = sabia_b and vb != norm(mb.get(c))
            if not sabia_a and not sabia_b:
                quem = "primeira_vez"
            elif mexeu_a and mexeu_b:
                quem = "ambos"
            elif mexeu_a:
                quem = "a"
            elif mexeu_b:
                quem = "b"
            else:
                # divergem e nenhum dos dois se mexeu: divergencia velha, parada.
                # Nao pede propagacao (nao ha' lado 'novo'), pede decisao.
                quem = "parado"
            difs[c] = {"a": ra.get(c), "b": rb.get(c),
                       "visto_a": (ma or {}).get(c) if sabia_a else None,
                       "visto_b": (mb or {}).get(c) if sabia_b else None,
                       "quem": quem}

        quens = {d["quem"] for d in difs.values()}
        if not difs:
            cat = "igual"
        elif "ambos" in quens:
            cat = "conflito"
        elif quens == {"a"}:
            cat = "mudou_em_a"
        elif quens == {"b"}:
            cat = "mudou_em_b"
        elif quens <= {"a", "b"}:
            # campos diferentes mexidos em lados diferentes, sem colisao no MESMO
            # campo. Nao e' conflito: da' para acertar as duas pontas.
            cat = "mudou_em_ambos_sem_colisao"
        elif quens == {"parado"}:
            cat = "divergente_parado"
        elif quens == {"primeira_vez"}:
            cat = "divergente_primeira_vez"
        else:
            # mistura (um campo alguem mexeu, outro esta' parado): a parte que se
            # mexeu manda a categoria, porque e' a parte acionavel.
            cat = ("mudou_em_a" if quens & {"a"} == quens - {"parado", "primeira_vez"}
                   else "mudou_em_ambos_sem_colisao" if quens & {"a", "b"}
                   else "divergente_parado")
        saida[chave] = {"categoria": cat, "campos": difs}
    return saida


def resumo(dif: dict) -> dict:
    """Contagem por categoria (P4: telemetria visivel em cada ponto)."""
    r = {c: 0 for c in CATEGORIAS}
    for d in dif.values():
        r[d["categoria"]] = r.get(d["categoria"], 0) + 1
    r["total"] = len(dif)
    r["divergentes"] = r["total"] - r.get("igual", 0)
    return r

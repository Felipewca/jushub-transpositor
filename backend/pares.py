# -*- coding: utf-8 -*-
"""backend/pares.py - a tabela de pares: qual registro daqui e' qual registro de la'.

ENTRADA : dois ids, a entidade, e COMO se chegou a essa conclusao
PROCESSO: grava o par, recusando o que criaria ambiguidade
SAIDA   : consulta nos dois sentidos, e a lista do que nao esta' pareado
TELEMETRIA: quantos pares por entidade e por metodo, quantos recusados e por que
FALLBACK (P3): par que nao da' para afirmar NAO e' gravado como palpite - vira
               pendencia com o motivo, e alguem decide
IDEMPOTENTE: parear o mesmo par duas vezes nao duplica; parear DIFERENTE levanta

CASAR E' DIFERENTE DE ESTAR CASADO

Sao duas coisas que parecem uma so, e confundi-las e' o que corrompe dado numa
sincronizacao de duas maos:

    CASAR          probabilistico, acontece UMA vez.  "estes dois parecem o mesmo"
    ESTAR CASADO   deterministico, vale para sempre.  "estes dois SAO o mesmo"

Depois de pareado, nunca mais se compara conteudo para decidir identidade. Se alguem
corrigir o nome de um cliente, o casamento por conteudo quebraria o par e o sistema
criaria um duplicado do outro lado - justamente no caso em que ele deveria dizer
"mudou o nome aqui". O par tem que sobreviver a' mudanca do conteudo: e' ele que
permite falar em mudanca.

POR QUE O 'COMO' E' GRAVADO

Par feito por CPF valido nao vale o mesmo que par feito por assinatura composta
(cliente + tipo de acao + data). Guardar o metodo permite, depois, revisar so os
fracos - e permite nao repetir a conversa sobre um par que ja foi conferido por
gente. Sem isso, todo par vira igualmente confiavel, que e' o mesmo que nenhum ser.

TRES LIVROS, NAO UM (2026-09-22)

    pares_<v>.jsonl        quem E' quem                 (este registro = aquele)
    ausencias_<v>.jsonl    quem NAO esta' do outro lado (gente olhou e nao achou)
    pendencias_<v>.jsonl   o que a maquina nao soube decidir, e o desfecho

A ausencia existe porque a pergunta "qual e' o id de la'?" tem tres respostas, nao
duas: "e' este", "nao sei" e "NAO EXISTE la'". Sem gravar a terceira, o sistema
faria a mesma pergunta toda vez que o registro aparecesse - e quem responde para
de responder. Ausencia e' decisao humana datada, nunca inferida: destino fora do
ar nao vira "nao existe". E ela se desfaz sozinha no momento em que um par
aparece para aquele id (criacao, ou alguem achou depois).

A pendencia ganhou desfecho porque o arquivo so crescia: 5 linhas na primeira
rodada, 10 na segunda, as mesmas 5 repetidas. Pendencia resolvida por gente sai
da lista aberta e fica no arquivo como historico, com quem e quando.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import config

DIR = config.DATA_DIR / "pares"

# Metodo -> confianca. Numeros nao sao opiniao: saem do que foi medido no acervo.
METODOS = {
    # 100% dos documentos do SEEACONCE e 98% dos nossos tem digito valido (medido
    # 2026-08-26 sobre 2.613 e 7.707 documentos distintos).
    "documento": 0.98,
    # CNJ e' identificador publico; quando os dois lados tem, e' o mesmo processo.
    "cnj": 0.99,
    # Nasceu pareado: criamos o registro do outro lado e guardamos o id devolvido.
    # E' o par mais forte que existe - nao ha' inferencia nenhuma nele.
    "criacao": 1.00,
    # Assinatura composta ESCOLHIDA NO DESENHO (cliente + tipo + data). Nao
    # identifica: SUGERE. Entra como pendencia, nunca como par automatico.
    #
    # O numero baixo foi confirmado por dado real em 2026-08-31: num lote de 37
    # processos de um sindicato, cliente+tipo+abertura deu UMA chave para os 37.
    # Parear por ela teria juntado o processo de um trabalhador com o de outro.
    "assinatura": 0.55,
    # Assinatura MEDIDA no proprio lote (backend/discriminador.py): o campo foi
    # escolhido porque, naqueles registros, tem cobertura ~total e valor unico dos
    # DOIS lados. E' diferente do de cima: la' a assinatura foi escolhida no
    # desenho e vale para lote nenhum em particular; aqui ela foi medida contra os
    # registros que serao pareados, e a medida esta gravada na evidencia.
    #
    # Nao chega a 1.00 porque o discriminador costuma ser texto livre: identico
    # hoje, pode divergir amanha se alguem editar. Um par por criacao ou por CPF
    # nao tem esse risco.
    "discriminador_medido": 0.92,
    # Pessoa olhou e disse que sao o mesmo.
    "humano": 1.00,
}

# Abaixo disto nao vira par sozinho - vira pendencia para alguem decidir.
CONFIANCA_MINIMA_AUTOMATICA = 0.90


def _arq(vinculo_id: str) -> Path:
    return DIR / ("pares_%s.jsonl" % vinculo_id)


def _arq_pend(vinculo_id: str) -> Path:
    return DIR / ("pendencias_%s.jsonl" % vinculo_id)


def _arq_aus(vinculo_id: str) -> Path:
    return DIR / ("ausencias_%s.jsonl" % vinculo_id)


def _id_pendencia(entidade, id_a, id_b, como, motivo) -> str:
    """Deterministico: a mesma pendencia, achada de novo, tem o mesmo id.

    E' o que torna `_pendencia` idempotente e permite que uma resolucao gravada
    hoje continue valendo quando o casamento rodar de novo amanha e tropecar no
    mesmo CNJ repetido. Linhas antigas (sem id) ganham o mesmo id na carga.
    """
    return hashlib.sha1("|".join(str(x) for x in (entidade, id_a, id_b, como, motivo))
                        .encode("utf-8")).hexdigest()[:12]


def _lista_ids(v) -> list[str]:
    """'836,835,834' -> ['836','835','834']. Pendencia de ambiguidade guarda varios."""
    return [x.strip() for x in str(v or "").split(",") if x.strip()]


class Tabela:
    """Os pares de um vinculo, nos dois sentidos.

    Vive em JSONL por dois motivos: e' aditivo (nao reescreve o que ja estava, entao
    uma queda no meio nao perde o resto) e da' para ler a olho nu, que importa quando
    alguem for auditar por que dois registros foram considerados a mesma pessoa.
    """

    def __init__(self, vinculo_id: str):
        self.vid = vinculo_id
        self.por_a: dict[tuple[str, str], dict] = {}   # (entidade, id_a) -> par
        self.por_b: dict[tuple[str, str], dict] = {}
        self.pendencias: list[dict] = []                 # so as ABERTAS
        self.pendencias_resolvidas: dict[str, dict] = {}  # id -> resolucao
        self.ausencias: dict[tuple[str, str, str], dict] = {}  # (entidade, lado, id)
        self._carregar()

    # ------------------------------------------------------------ persistencia
    def _carregar(self) -> None:
        p = _arq(self.vid)
        if p.exists():
            for linha in p.read_text(encoding="utf-8").splitlines():
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    par = json.loads(linha)
                except Exception:
                    continue
                if par.get("removido"):
                    self.por_a.pop((par["entidade"], par["id_a"]), None)
                    self.por_b.pop((par["entidade"], par["id_b"]), None)
                    continue
                self.por_a[(par["entidade"], par["id_a"])] = par
                self.por_b[(par["entidade"], par["id_b"])] = par
        q = _arq_pend(self.vid)
        if q.exists():
            abertas: dict[str, dict] = {}
            for linha in q.read_text(encoding="utf-8").splitlines():
                if not linha.strip():
                    continue
                try:
                    reg = json.loads(linha)
                except Exception:
                    continue
                if reg.get("resolve"):
                    self.pendencias_resolvidas[reg["resolve"]] = reg
                    abertas.pop(reg["resolve"], None)
                    continue
                if not reg.get("id"):
                    reg["id"] = _id_pendencia(reg.get("entidade"), reg.get("id_a"),
                                              reg.get("id_b"), reg.get("como"),
                                              reg.get("motivo"))
                if reg["id"] in self.pendencias_resolvidas:
                    continue
                # a mesma pendencia gravada duas vezes (rodadas antigas, antes do
                # id) aparece UMA vez na lista aberta
                abertas.setdefault(reg["id"], reg)
            self.pendencias = list(abertas.values())
        r = _arq_aus(self.vid)
        if r.exists():
            for linha in r.read_text(encoding="utf-8").splitlines():
                if not linha.strip():
                    continue
                try:
                    reg = json.loads(linha)
                except Exception:
                    continue
                k = (reg.get("entidade"), reg.get("lado"), str(reg.get("id")))
                if reg.get("removido"):
                    self.ausencias.pop(k, None)
                else:
                    self.ausencias[k] = reg

    def _anexar(self, arq: Path, reg: dict) -> None:
        DIR.mkdir(parents=True, exist_ok=True)
        with open(arq, "a", encoding="utf-8") as f:
            f.write(json.dumps(reg, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------ consulta
    def de_a(self, entidade: str, id_a: str) -> str | None:
        p = self.por_a.get((entidade, str(id_a)))
        return p["id_b"] if p else None

    def de_b(self, entidade: str, id_b: str) -> str | None:
        p = self.por_b.get((entidade, str(id_b)))
        return p["id_a"] if p else None

    def par_de(self, entidade: str, lado: str, id_: str) -> dict | None:
        """O par inteiro (metodo, confianca, evidencia) de um id de um lado."""
        tabela = self.por_a if lado == "a" else self.por_b
        return tabela.get((entidade, str(id_)))

    def pareados(self, entidade: str) -> list[dict]:
        return [p for (e, _), p in self.por_a.items() if e == entidade]

    def ausencia(self, entidade: str, lado: str, id_: str) -> dict | None:
        """Alguem ja disse que este id NAO existe do outro lado?"""
        return self.ausencias.get((entidade, lado, str(id_)))

    def pendencias_com(self, entidade: str, lado: str, id_: str) -> list[dict]:
        """Pendencias ABERTAS que mencionam este id deste lado."""
        campo = "id_a" if lado == "a" else "id_b"
        return [q for q in self.pendencias
                if q.get("entidade") == entidade and str(id_) in _lista_ids(q.get(campo))]

    # --------------------------------------------------------------------- escrita
    def parear(self, entidade: str, id_a: str, id_b: str, como: str,
               evidencia: str = "", forcar: bool = False) -> dict:
        """Grava um par. Recusa o que criaria ambiguidade, em vez de escolher.

        Tres recusas, e cada uma existe por um estrago concreto:

        JA PAREADO COM OUTRO  - se A ja aponta para B1 e agora querem B2, alguem esta'
                                errado. Sobrescrever em silencio faria o dado de um
                                cliente comecar a fluir para o cadastro de outro.
        METODO FRACO          - assinatura composta SUGERE, nao identifica. Vira
                                pendencia com a evidencia, para alguem olhar.
        METODO DESCONHECIDO   - metodo tem que estar na tabela; senao a confianca
                                seria um numero inventado.
        """
        id_a, id_b = str(id_a), str(id_b)
        conf = METODOS.get(como)
        if conf is None:
            raise ValueError("metodo de pareamento desconhecido: %r" % como)

        ja_a = self.por_a.get((entidade, id_a))
        ja_b = self.por_b.get((entidade, id_b))
        if ja_a and ja_a["id_b"] == id_b:
            return {"acao": "ja_existia", "par": ja_a}
        if (ja_a or ja_b) and not forcar:
            outro = ja_a or ja_b
            return self._pendencia(entidade, id_a, id_b, como,
                                   "conflito: %s ja esta pareado com %s (por %s)" % (
                                       id_a if ja_a else id_b,
                                       outro["id_b"] if ja_a else outro["id_a"],
                                       outro["como"]), evidencia)
        if conf < CONFIANCA_MINIMA_AUTOMATICA and not forcar:
            return self._pendencia(entidade, id_a, id_b, como,
                                   "metodo '%s' tem confianca %.2f - sugere, nao "
                                   "identifica" % (como, conf), evidencia)

        par = {"entidade": entidade, "id_a": id_a, "id_b": id_b, "como": como,
               "confianca": conf, "evidencia": evidencia[:200],
               "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._anexar(_arq(self.vid), par)
        self.por_a[(entidade, id_a)] = par
        self.por_b[(entidade, id_b)] = par
        # Par novo desmente a ausencia: se alguem tinha dito que este id nao existia
        # do outro lado, agora existe (foi criado, ou foi achado). A marca sai com o
        # motivo, para o historico dizer por que a resposta mudou.
        for lado, id_ in (("a", id_a), ("b", id_b)):
            if (entidade, lado, id_) in self.ausencias:
                self.desmarcar_ausente(entidade, lado, id_, "pares",
                                       "par gravado por '%s'" % como)
        return {"acao": "pareado", "par": par}

    def desparear(self, entidade: str, id_a: str, id_b: str, quem: str = "humano",
                  nota: str = "") -> dict:
        """Desfaz um par. So o par EXATO (id_a com id_b) - desfazer 'o par de A'
        sem dizer qual apagaria em silencio um par que talvez ninguem quisesse."""
        id_a, id_b = str(id_a), str(id_b)
        atual = self.por_a.get((entidade, id_a))
        if not atual or atual["id_b"] != id_b:
            return {"acao": "nao_existia"}
        reg = {"entidade": entidade, "id_a": id_a, "id_b": id_b, "removido": True,
               "quem": quem, "nota": nota[:200], "era": atual.get("como"),
               "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._anexar(_arq(self.vid), reg)
        self.por_a.pop((entidade, id_a), None)
        self.por_b.pop((entidade, id_b), None)
        return {"acao": "desfeito", "par": atual}

    # ----------------------------------------------------------------- ausencia
    def marcar_ausente(self, entidade: str, lado: str, id_: str, quem: str,
                       nota: str = "") -> dict:
        """Gente olhou e disse: este id NAO existe do outro lado.

        Recusa se o id ja tem par - as duas afirmacoes nao cabem juntas, e quem
        quiser trocar de ideia desfaz o par primeiro, com nome e motivo.
        """
        id_ = str(id_)
        if lado not in ("a", "b"):
            raise ValueError("lado tem que ser 'a' ou 'b'")
        if self.par_de(entidade, lado, id_):
            return {"acao": "recusado",
                    "motivo": "este id ja tem par - desfaca o par antes de marcar ausencia",
                    "par": self.par_de(entidade, lado, id_)}
        reg = {"entidade": entidade, "lado": lado, "id": id_, "quem": quem,
               "nota": nota[:200], "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._anexar(_arq_aus(self.vid), reg)
        self.ausencias[(entidade, lado, id_)] = reg
        return {"acao": "marcado", "ausencia": reg}

    def desmarcar_ausente(self, entidade: str, lado: str, id_: str, quem: str,
                          nota: str = "") -> dict:
        id_ = str(id_)
        if (entidade, lado, id_) not in self.ausencias:
            return {"acao": "nao_existia"}
        reg = {"entidade": entidade, "lado": lado, "id": id_, "removido": True,
               "quem": quem, "nota": nota[:200], "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._anexar(_arq_aus(self.vid), reg)
        self.ausencias.pop((entidade, lado, id_), None)
        return {"acao": "desmarcado"}

    # ---------------------------------------------------------------- pendencia
    def _pendencia(self, entidade, id_a, id_b, como, motivo, evidencia) -> dict:
        pid = _id_pendencia(entidade, id_a, id_b, como, motivo)
        for q in self.pendencias:
            if q.get("id") == pid:
                # ja esta' aberta: nao grava de novo (o arquivo crescia a cada
                # rodada do casamento com as mesmas 5 linhas)
                return {"acao": "pendencia", "pendencia": q, "repetida": True}
        if pid in self.pendencias_resolvidas:
            # alguem ja decidiu sobre isto: nao reabre sozinho
            return {"acao": "pendencia_resolvida",
                    "resolucao": self.pendencias_resolvidas[pid]}
        pend = {"id": pid, "entidade": entidade, "id_a": id_a, "id_b": id_b,
                "como": como, "motivo": motivo, "evidencia": evidencia[:200],
                "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._anexar(_arq_pend(self.vid), pend)
        self.pendencias.append(pend)
        return {"acao": "pendencia", "pendencia": pend}

    def resolver_pendencia(self, pid: str, desfecho: str, quem: str,
                           nota: str = "") -> dict:
        """Fecha uma pendencia. desfecho: 'pareada' (virou par) | 'descartada'."""
        alvo = next((q for q in self.pendencias if q.get("id") == pid), None)
        if not alvo:
            return {"acao": "nao_aberta"}
        reg = {"resolve": pid, "desfecho": desfecho, "quem": quem, "nota": nota[:200],
               "quando": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._anexar(_arq_pend(self.vid), reg)
        self.pendencias = [q for q in self.pendencias if q.get("id") != pid]
        self.pendencias_resolvidas[pid] = reg
        return {"acao": "resolvida", "pendencia": alvo, "resolucao": reg}

    # ------------------------------------------------------------------ telemetria
    def resumo(self) -> dict:
        por_ent: dict[str, dict] = {}
        for p in self.por_a.values():
            e = por_ent.setdefault(p["entidade"], {"total": 0, "por_metodo": {}})
            e["total"] += 1
            e["por_metodo"][p["como"]] = e["por_metodo"].get(p["como"], 0) + 1
        pend: dict[str, int] = {}
        for q in self.pendencias:
            pend[q["entidade"]] = pend.get(q["entidade"], 0) + 1
        aus: dict[str, int] = {}
        for (e, lado, _), _r in self.ausencias.items():
            k = "%s/%s" % (e, lado)
            aus[k] = aus.get(k, 0) + 1
        return {"pares": por_ent, "pendencias": pend,
                "total_pares": len(self.por_a), "total_pendencias": len(self.pendencias),
                "pendencias_resolvidas": len(self.pendencias_resolvidas),
                "ausencias": aus, "total_ausencias": len(self.ausencias)}

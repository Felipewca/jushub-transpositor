# -*- coding: utf-8 -*-
"""backend/criacao.py - criar o registro do outro lado, e nascer pareado.

ENTRADA : ids de origem que nao tem par no destino
PROCESSO: grava a INTENCAO, envia, e confirma o id devolvido - ou o descobre
SAIDA   : registro criado no destino + par gravado com metodo 'criacao'
TELEMETRIA: contagem por estado, e quantas precisaram de reconciliacao
FALLBACK (P3): 504/timeout NAO e' erro nem sucesso - e' 'verificar', e a
               reconciliacao por evidencia resolve depois
IDEMPOTENTE: a intencao tem PK = sha1(vinculo|entidade|id_origem). Planejar dez
             vezes o mesmo registro cria UMA intencao.

O PROBLEMA QUE ESTE MODULO EXISTE PARA RESOLVER

Criar e' a operacao mais perigosa de uma sincronizacao, por um motivo especifico do
NEXTT que o Lexis ja pagou para descobrir (core/nextt_fila.py, core/nextt_escrita.py):

    o proxy devolve 504 DEPOIS de o backend ter salvo

Ou seja, a criacao deu certo, voce nao recebeu o id, e:

    repetir  -> cria duplicata
    desistir -> registro orfao no destino, sem par, que ninguem sabe que existe
                e que a proxima rodada vai tentar criar de novo

Nenhuma das duas serve. A saida e' a terceira: PROCURAR. Por isso a intencao e'
gravada ANTES do envio, com uma assinatura que permita reconhecer o registro depois.
Se o processo morrer no meio do POST, a proxima passada encontra a intencao em
'tentando' e sabe que tem que reconciliar - nunca reenviar.

ORDEM DE DEPENDENCIA

Processo referencia cliente. Criar processo cujo cliente ainda nao existe no destino
produz processo sem dono, ou - pior - pendurado no cliente errado. Por isso
`planejar` RECUSA processo cujo cliente nao esteja pareado, dizendo qual cliente
falta. Nao e' limitacao: e' a ordem correta, e ignora-la nao da' erro, da' dado
errado que ninguem ve.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import config
import pares
import pontas
import vinculo

DIR = config.DATA_DIR / "criacao"

ESTADOS = ("planejada", "aprovada", "tentando", "verificar",
           "criada", "falhou", "rejeitada")


def _arq(vid: str) -> Path:
    return DIR / ("intencoes_%s.jsonl" % vid)


def _pk(vid: str, entidade: str, ponta_origem: str, id_origem) -> str:
    """PK da intencao = (vinculo, entidade, PONTA de origem, id de origem).

    A ponta entrou na chave em 2026-09-22, quando a transposicao ganhou o sentido
    inverso. Sem ela, o processo 103 do SEEACONCE e o processo 103 do R.RODRIGUES
    davam a MESMA intencao - e planejar de B para A responderia 'ja existia' com o
    plano de A para B. Os ids das duas instalacoes sao numeracoes independentes;
    so a ponta distingue.
    """
    return vinculo._sha(vid, entidade, ponta_origem, str(id_origem))


class Fila:
    """As intencoes de criacao de um vinculo. JSONL aditivo, como a fila de acerto."""

    def __init__(self, vinculo_id: str):
        self.vid = vinculo_id
        self.itens: dict[str, dict] = {}
        p = _arq(vinculo_id)
        if p.exists():
            for linha in p.read_text(encoding="utf-8").splitlines():
                if not linha.strip():
                    continue
                try:
                    o = json.loads(linha)
                except Exception:
                    continue
                # O id gravado NAO e' confiavel: as 634 intencoes de 2026-08-31 nasceram
                # com a chave sem ponta. Recalcular sempre a partir do conteudo re-chaveia
                # as antigas sem migracao e mantem 'linha posterior vence'.
                if o.get("entidade") and o.get("de") and o.get("id_origem") is not None:
                    o["id"] = _pk(vinculo_id, o["entidade"], o["de"], o["id_origem"])
                self.itens[o["id"]] = o      # linha posterior vence

    def _grava(self, item: dict) -> None:
        DIR.mkdir(parents=True, exist_ok=True)
        with open(_arq(self.vid), "a", encoding="utf-8") as f:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
        self.itens[item["id"]] = item

    def listar(self, estado: str | None = None) -> list[dict]:
        it = list(self.itens.values())
        if estado:
            it = [i for i in it if i.get("estado") == estado]
        return sorted(it, key=lambda i: (i.get("criada_em") or "", i["id"]))

    def contagem(self) -> dict:
        r = {e: 0 for e in ESTADOS}
        for i in self.itens.values():
            r[i.get("estado", "?")] = r.get(i.get("estado", "?"), 0) + 1
        return r

    # ------------------------------------------------------------------ planejar
    def planejar(self, entidade: str, id_origem: str, ponta_origem: str,
                 ponta_destino: str, registro: dict, assinatura: dict,
                 payload: dict, lado_origem: str, bloqueio: str = "",
                 extra: dict | None = None) -> dict:
        """Registra a intencao. NAO envia nada.

        `bloqueio` preenchido = a intencao nasce impedida, com o motivo. E' o caso
        do processo cujo cliente ainda nao tem par: a intencao existe (para aparecer
        no relatorio) mas nao pode ser aprovada enquanto o bloqueio nao sair.

        Replanejar uma intencao ainda 'planejada' ATUALIZA payload, assinatura,
        bloqueio e extras (acao 'atualizada'): e' assim que o bloqueio sai depois
        que a pessoa pareou o cliente ou decidiu o vocabulario. Intencao que ja
        passou do planejamento (aprovada, criada...) nao e' tocada - o que foi
        aprovado e' o que foi aprovado.
        """
        iid = _pk(self.vid, entidade, ponta_origem, id_origem)
        ja = self.itens.get(iid)
        if ja and ja.get("estado") != "planejada":
            return {"acao": "ja_existia", "intencao": ja}
        if ja:
            novo = dict(ja)
            novo.update({"assinatura": assinatura, "payload": payload,
                         "bloqueio": bloqueio,
                         "rotulo": registro.get("nome") or registro.get("cliente") or ja.get("rotulo", ""),
                         "replanejada_em": time.strftime("%Y-%m-%d %H:%M:%S")})
            novo.update(extra or {})
            mudou = any(novo.get(k) != ja.get(k) for k in
                        ("assinatura", "payload", "bloqueio", *(extra or {}).keys()))
            if not mudou:
                return {"acao": "ja_existia", "intencao": ja}
            self._grava(novo)
            return {"acao": "atualizada", "intencao": novo}
        item = {
            "id": iid, "vinculo_id": self.vid, "entidade": entidade,
            "id_origem": str(id_origem), "de": ponta_origem, "para": ponta_destino,
            "assinatura": assinatura, "payload": payload,
            # De que LADO do vinculo veio a origem. A tabela de pares e' orientada
            # (id_a e' sempre da ponta A do vinculo), e sem isto o par entraria
            # trocado - erro que nao da' sintoma na hora e envenena tudo depois.
            "lado_origem": lado_origem,
            "rotulo": registro.get("nome") or registro.get("cliente") or "",
            "estado": "planejada", "bloqueio": bloqueio,
            "id_destino": None, "tentativas": 0,
            "criada_em": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        item.update(extra or {})
        self._grava(item)
        return {"acao": "planejada", "intencao": item}

    def decidir(self, ids: list[str], aprovar: bool, quem: str = "humano") -> dict:
        mexidas = bloqueadas = 0
        for iid in ids:
            it = self.itens.get(iid)
            if not it or it.get("estado") != "planejada":
                continue
            if aprovar and it.get("bloqueio"):
                bloqueadas += 1
                continue
            novo = dict(it)
            novo["estado"] = "aprovada" if aprovar else "rejeitada"
            novo["decidida_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
            novo["decidida_por"] = quem
            self._grava(novo)
            mexidas += 1
        return {"mexidas": mexidas, "bloqueadas": bloqueadas}

    # ------------------------------------------------------------------ executar
    def executar(self, ids: list[str] | None = None, dry_run: bool = True,
                 limite: int = 50) -> dict:
        """Cria no destino o que ja foi APROVADO. dry_run=True por default.

        A sequencia importa mais que o codigo:

            1. grava 'tentando' EM DISCO          <- antes do POST, sempre
            2. envia
            3. ok      -> 'criada' + par
               504     -> 'verificar'  (NUNCA reenvia)
               erro    -> 'falhou'

        O passo 1 e' o que salva do pior caso: processo morto entre o envio e a
        resposta. Na proxima passada a intencao esta' em 'tentando' e o sistema sabe
        que existe um registro possivelmente criado la' - vai PROCURAR, nao reenviar.
        """
        tab = pares.Tabela(self.vid)
        alvo = [i for i in self.itens.values()
                if i.get("estado") == "aprovada" and (ids is None or i["id"] in ids)]
        alvo = alvo[:limite]
        feitas = verificar = falhas = 0
        detalhes = []

        for it in alvo:
            if dry_run:
                detalhes.append({"id": it["id"], "dry_run": True,
                                 "entidade": it["entidade"],
                                 "id_origem": it["id_origem"], "para": it["para"]})
                continue

            tent = dict(it)
            tent["estado"] = "tentando"
            tent["tentativas"] = it.get("tentativas", 0) + 1
            tent["tentada_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
            self._grava(tent)                       # <-- passo 1, em disco

            try:
                r = pontas.obter(it["para"]).criar(it["entidade"], it["payload"],
                                                  it["assinatura"])
            except Exception as e:
                novo = dict(tent)
                novo["estado"] = "falhou"
                novo["erro"] = str(e)[:300]
                self._grava(novo)
                falhas += 1
                detalhes.append({"id": it["id"], "erro": str(e)[:140]})
                continue

            if r.get("verificacao_necessaria"):
                novo = dict(tent)
                novo["estado"] = "verificar"
                novo["aviso"] = r.get("aviso", "")[:200]
                self._grava(novo)
                verificar += 1
                continue

            if r.get("ok") and r.get("id_destino"):
                self._concluir(tab, tent, r["id_destino"], "envio")
                feitas += 1
            else:
                novo = dict(tent)
                novo["estado"] = "falhou"
                novo["erro"] = str(r.get("erro") or r.get("mensagem") or r)[:300]
                self._grava(novo)
                falhas += 1

        return {"aprovadas": len(alvo), "criadas": feitas,
                "a_verificar": verificar, "falhas": falhas,
                "dry_run": dry_run, "detalhes": detalhes[:40]}

    def _concluir(self, tab, item: dict, id_destino: str, como: str) -> None:
        """Grava o par e fecha a intencao. O par nasce com confianca 1.00.

        Par de criacao nao tem inferencia nenhuma: nos criamos aquele registro a
        partir daquele. E' o mais forte que existe, e por isso e' o unico que sobra
        para os ~2.400 clientes e ~380 processos que nao coincidem por documento
        nem por CNJ.
        """
        if item.get("lado_origem") == "a":
            a, b = item["id_origem"], str(id_destino)
        else:
            a, b = str(id_destino), item["id_origem"]
        tab.parear(item["entidade"], a, b, "criacao",
                   evidencia="criado por intencao %s (%s)" % (item["id"][:8], como))
        novo = dict(item)
        novo["estado"] = "criada"
        novo["id_destino"] = str(id_destino)
        novo["confirmada_por"] = como
        novo["concluida_em"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self._grava(novo)

    # ------------------------------------------------------------- reconciliar
    def reconciliar(self, ids: list[str] | None = None) -> dict:
        """Resolve as intencoes em 'verificar' e 'tentando' PROCURANDO no destino.

        Esta e' a unica resposta correta ao 504 do NEXTT. Reenviar cria duplicata;
        desistir deixa orfao. Procurar responde a pergunta que importa: o registro
        existe la' ou nao?

        'tentando' entra junto de proposito - e' o estado de quem morreu no meio do
        envio, e o risco dele e' identico ao do 504.
        """
        tab = pares.Tabela(self.vid)
        alvo = [i for i in self.itens.values()
                if i.get("estado") in ("verificar", "tentando")
                and (ids is None or i["id"] in ids)]
        achadas = nao_achadas = erros = 0
        detalhes = []
        for it in alvo:
            try:
                achado = pontas.obter(it["para"]).procurar(it["entidade"],
                                                           it["assinatura"])
            except Exception as e:
                erros += 1
                detalhes.append({"id": it["id"], "erro": str(e)[:140]})
                continue
            if achado:
                self._concluir(tab, it, achado, "evidencia")
                achadas += 1
                detalhes.append({"id": it["id"], "id_destino": str(achado),
                                 "veredito": "existe no destino - par gravado"})
            else:
                # nao existe: a criacao NAO aconteceu. Volta para aprovada, e ai sim
                # pode ser reenviada - agora com evidencia de que nao ha' duplicata.
                novo = dict(it)
                novo["estado"] = "aprovada"
                novo["nota_reconciliacao"] = (
                    "procurado no destino e nao encontrado em %s - o envio nao "
                    "chegou a criar. Liberado para reenvio."
                    % time.strftime("%Y-%m-%d %H:%M"))
                self._grava(novo)
                nao_achadas += 1
                detalhes.append({"id": it["id"], "veredito": "nao existe - reenviavel"})
        return {"verificadas": len(alvo), "confirmadas": achadas,
                "liberadas_para_reenvio": nao_achadas, "erros": erros,
                "detalhes": detalhes[:40]}

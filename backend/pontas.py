# -*- coding: utf-8 -*-
"""backend/pontas.py - os sistemas que se pode apontar num vinculo.

Cada ponta traduz o SEU vocabulario para o canonico. O motor (backend/vinculo.py)
nunca sabe que o NEXTT chama 'numeroProcesso' e o cerebro chama 'cnj' - se soubesse,
plugar a quarta ponta exigiria mexer no motor.

PONTAS DE HOJE

  nextt:<tenant>      API do NEXTT (leitura + escrita gated). Um por tenant, entao
                      dois tenants sao duas pontas e dao um vinculo NEXTT x NEXTT.
  cerebro:<tenant>    lexis_brain.db do Lexis Web. SOMENTE LEITURA aqui - quem
                      escreve no cerebro sao os scripts de producao dele
                      (CLAUDE.md 4: nao modificar o DB direto).
  autuacoes           o que o Transpositor extraiu dos documentos. Leitura; a
                      escrita e' a importacao que ja existe, com gate proprio.

CHAVE: DEPENDE DO PAR, NAO DA ENTIDADE

Esta secao dizia que o CNJ era a chave de 'processos' por ser o unico identificador
comum as tres pontas. A listagem real do NEXTT desmentiu em 2026-08-26: so 18% das
linhas trazem CNJ (53 de 300 numa amostra de 10.580 processos) - o resto e'
procedimento sem numero judicial, que num escritorio previdenciario e' a maioria.

  cerebro x NEXTT   chave='nextt_id'  o cerebro guarda o id do NEXTT em 98% das
                    linhas (10.635 de 10.887). ATENCAO: ha' 75 ids repetidos la',
                    e a leitura conta e descarta o repetido em vez de sobrescrever.
  NEXTT x NEXTT     chave='cnj'       o mesmo processo tem id DIFERENTE em cada
                    instalacao; casar por id juntaria processos alheios.
  atividades/etapas nextt_id (so vale entre pontas do mesmo NEXTT)
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator

import celula
import config
import vinculo

# ---------------------------------------------------------------- trava de escrita
#
# Quais pontas podem RECEBER escrita. Tudo que nao esta aqui e' recusado nas duas
# portas de escrita que existem (PontaNextt.criar e PontaNextt.escrever).
#
# Isto e' restricao em CODIGO, nao lembrete. Enquanto o sistema esta' sendo
# validado, escrever no acervo de um escritorio e' irreversivel de um jeito que
# nenhum teste compensa: id consumido, log de auditoria com o nome de quem fez, e
# um registro que alguem pode ler como verdade antes de qualquer um perceber.
#
# 'apresentacao' e' espelho do rrodrigues (Felipe, 2026-08-31), entao da' para
# validar tudo la' com dado realista e sem consequencia.
#
# Para liberar producao um dia: acrescentar o tenant aqui, num commit que so faca
# isso - assim a liberacao aparece no diff em vez de acontecer de lado.
PONTAS_QUE_ACEITAM_ESCRITA = {"nextt:apresentacao"}


class EscritaBloqueada(PermissionError):
    """Tentativa de escrever numa ponta fora da lista permitida."""


def _permitir_escrita(ponta_id: str, operacao: str) -> None:
    if ponta_id in PONTAS_QUE_ACEITAM_ESCRITA:
        return
    raise EscritaBloqueada(
        "%s BLOQUEADA em '%s'. Escrita liberada apenas para: %s. "
        "A trava esta em backend/pontas.py:PONTAS_QUE_ACEITAM_ESCRITA e existe "
        "porque o sistema ainda esta em validacao - escrita em acervo de "
        "escritorio nao se desfaz." % (operacao, ponta_id,
                                       ", ".join(sorted(PONTAS_QUE_ACEITAM_ESCRITA))))


def _id_da_resposta(resp) -> str | None:
    """O id do registro criado, nas varias formas que o NEXTT devolve.

    Visto na pratica: {'id': N}, {'object': {'id': N}} e {'object': [{'id': N}, ...]}
    - a ultima quando a operacao cria em varios processos de uma vez, porque
    'processosVinculo' e' lista. Assumir dict quebrou com AttributeError na primeira
    criacao de atividade de verdade (2026-08-31).
    """
    if isinstance(resp, dict):
        if resp.get("id"):
            return str(resp["id"])
        obj = resp.get("object")
    else:
        obj = resp
    if isinstance(obj, dict) and obj.get("id"):
        return str(obj["id"])
    if isinstance(obj, list):
        for x in obj:
            if isinstance(x, dict) and x.get("id"):
                return str(x["id"])
    return None


# ------------------------------------------------------------------- cerebro
class PontaCerebro:
    """lexis_brain.db do Lexis Web. Leitura apenas.

    Nao ha' `escrever` de proposito. O CLAUDE.md 4 e' explicito: nao modificar o DB
    direto - quem escreve no cerebro sao os scripts de producao dele. Uma ordem que
    aponte para ca' vai falhar com mensagem clara, que e' melhor que uma escrita
    lateral num banco de 10.887 processos que outro sistema considera seu.
    """

    def __init__(self, tenant: str = "R.RODRIGUES", raiz: Path | None = None):
        self.tenant = tenant
        self.id = "cerebro:%s" % tenant
        base = raiz or Path(r"D:\ACOMPANHAMENTO DE PROCESSOS")
        self.db = base / "storage" / "tenants" / tenant / "cerebro" / "lexis_brain.db"

    def entidades(self) -> tuple[str, ...]:
        return ("processos", "atividades", "etapas")

    def _con(self):
        if not self.db.exists():
            raise FileNotFoundError("cerebro nao encontrado: %s" % self.db)
        # somente leitura no proprio caminho: mode=ro impede escrita por acidente,
        # inclusive a que o sqlite faria sozinho ao criar -wal
        return sqlite3.connect("file:%s?mode=ro" % self.db.as_posix(), uri=True,
                               timeout=30)

    def ler(self, entidade: str, chave: str = "padrao") -> Iterator[dict]:
        con = self._con()
        try:
            if entidade == "processos":
                # Os campos sao os que a LISTAGEM do NEXTT tambem entrega. Medido em
                # 2026-08-26 sobre 300 linhas reais: vara, comarca, tribunal,
                # valorCausa e dataUltimoAndamento vem 0% preenchidos na listagem -
                # moram no endpoint de detalhe (Processo/Item), um HTTP por processo.
                # Comparar contra eles seria comparar contra nulo, e o cerebro
                # pareceria ter dado que o NEXTT "perdeu".
                sql = ("SELECT cnj, situacao_nextt, cliente, adversa, "
                       "dt_encerramento_nextt, etiquetas_nextt, nextt_id "
                       "FROM processos")
                for r in con.execute(sql):
                    k = str(r[6]) if chave == "nextt_id" else vinculo.so_digitos(r[0])
                    if not k or k == "None":
                        continue
                    yield {"_chave": k, "situacao": r[1], "cliente": r[2],
                           "adversa": r[3], "encerramento": r[4], "etiquetas": r[5],
                           "_cnj": r[0], "_nextt_id": r[6]}
            elif entidade == "atividades":
                sql = ("SELECT nextt_id, cnj, tipo_evento, descricao, status, "
                       "data_limite, prazo_fatal, concluida, nome_usuario "
                       "FROM atividades WHERE nextt_id IS NOT NULL")
                for r in con.execute(sql):
                    yield {"_chave": str(r[0]), "cnj": vinculo.so_digitos(r[1]),
                           "tipo": r[2], "descricao": r[3], "status": r[4],
                           "prazo": r[5], "prazo_fatal": r[6], "concluida": r[7],
                           "responsavel": r[8]}
            elif entidade == "etapas":
                sql = ("SELECT nextt_id, cnj, data_evento, motivo, usuario, etapa "
                       "FROM etapas_internas WHERE nextt_id IS NOT NULL")
                for r in con.execute(sql):
                    yield {"_chave": str(r[0]), "cnj": vinculo.so_digitos(r[1]),
                           "data": r[2], "motivo": r[3], "responsavel": r[4],
                           "etapa": r[5]}
            else:
                raise ValueError("cerebro nao entrega '%s'" % entidade)
        finally:
            con.close()

    def escrever(self, entidade: str, chave: str, campos: dict) -> dict:
        raise PermissionError(
            "o cerebro do Lexis Web nao aceita escrita por aqui (CLAUDE.md 4). "
            "Quem escreve nele sao os scripts de producao do proprio Lexis - "
            "scripts/sincronizar_cerebro.py e os importadores.")


# --------------------------------------------------------------------- NEXTT
class PontaNextt:
    """API do NEXTT, um por tenant. Le pela listagem; escreve pela fila do Lexis.

    A escrita NAO e' implementada aqui de proposito. O Lexis Web ja tem
    core/nextt_escrita.py (dry_run default, endpoints catalogados por HAR, retry
    zerado por causa do 504 que salva-e-corta) e core/nextt_fila.py na frente dele.
    Escrever um segundo caminho de escrita seria duplicar exatamente o tipo de coisa
    que o INVENTARIO manda nao duplicar - e o caminho novo nao teria as cicatrizes
    do antigo.
    """

    def __init__(self, tenant_key: str):
        self.tenant = tenant_key
        self.id = "nextt:%s" % tenant_key
        self._cli = None

    # Uma varredura do acervo sao ~53 requisicoes e leva 6 minutos. Com o timeout
    # padrao de 60s, UMA pagina lenta derrubava a rodada inteira e os 6 minutos iam
    # embora - aconteceu na segunda passada de 2026-08-26, com 'Read timed out'.
    TIMEOUT = 120
    TENTATIVAS_POR_PAGINA = 3
    PAGINA = 200

    def _cliente(self):
        if self._cli is None:
            import nextt_api
            self._cli = nextt_api.NexttClient(self.tenant, timeout=self.TIMEOUT)
            self._cli.ensure_auth()
        return self._cli

    def entidades(self) -> tuple[str, ...]:
        return ("processos", "clientes")

    def _pagina_pessoas(self, cli, start: int, tipo: int = 1) -> dict:
        import time as _t
        ultimo = None
        for tentativa in range(self.TENTATIVAS_POR_PAGINA):
            try:
                return cli.listar_pessoas(tipo, start, self.PAGINA)
            except Exception as e:
                ultimo = e
                if tentativa < self.TENTATIVAS_POR_PAGINA - 1:
                    _t.sleep(2 * (tentativa + 1))
        raise RuntimeError("pagina de pessoas start=%d falhou em %d tentativas: %s"
                           % (start, self.TENTATIVAS_POR_PAGINA, str(ultimo)[:120]))

    def _iter_clientes(self, cli) -> Iterator[dict]:
        start = 0
        while True:
            resp = self._pagina_pessoas(cli, start)
            data = resp.get("data") or []
            if not data:
                break
            for r in data:
                yield r
            start += len(data)
            total = resp.get("recordsFiltered") or resp.get("recordsTotal") or 0
            if total and start >= total:
                break

    def _pagina(self, cli, start: int, finalizados: bool) -> dict:
        """Uma pagina, com repeticao. LEITURA repete a vontade - ela e' idempotente.

        Nao confundir com a regra do nextt_fila: la' o que nao se repete e' ESCRITA
        apos 504, porque o NEXTT salva e corta e a repeticao cria duplicata. Reler
        uma pagina nao cria nada.
        """
        import time as _t
        ultimo = None
        for tentativa in range(self.TENTATIVAS_POR_PAGINA):
            try:
                return cli.listar_processos(start=start, length=self.PAGINA,
                                            finalizados=finalizados)
            except Exception as e:
                ultimo = e
                if tentativa < self.TENTATIVAS_POR_PAGINA - 1:
                    _t.sleep(2 * (tentativa + 1))
        raise RuntimeError("pagina start=%d falhou em %d tentativas: %s"
                           % (start, self.TENTATIVAS_POR_PAGINA, str(ultimo)[:120]))

    def _iter_duas_faces(self, cli) -> Iterator[dict]:
        """Em andamento + finalizados, sem repetir id entre as duas."""
        import time as _t
        vistos = set()
        for fin in (False, True):
            start = 0
            while True:
                resp = self._pagina(cli, start, fin)
                data = resp.get("data") or []
                if not data:
                    break
                for p in data:
                    pid = p.get("id")
                    if pid in vistos:
                        continue
                    vistos.add(pid)
                    yield p
                start += len(data)
                total = resp.get("recordsFiltered") or resp.get("recordsTotal") or 0
                if total and start >= total:
                    break
                _t.sleep(0.15)      # cortesia com o rate-limit do tribunal/SAAS

    def ler_atividades_de(self, ids_processos: list) -> Iterator[dict]:
        """Atividades dos processos pedidos, uma chamada por processo.

        POST /api/ProcessoEvento/Processo/{esc} com {idProcesso, status:'TODAS'}.
        Descoberto no HAR da tela (2026-08-31) depois que o DatatableDashboard se
        mostrou INFILTRAVEL: testei quatro nomes de filtro por processo e os quatro
        devolveram os 46.124 do escritorio inteiro. Ler tudo para usar as de 37
        processos seria absurdo - e pior, mascararia a diferenca entre 'a atividade
        nao existe' e 'ela existe noutro processo'.

        A resposta e' [{data, listaAtividades}] - as atividades agrupadas por dia.
        """
        cli = self._cliente()
        self.atividades_erros = []
        for pid in ids_processos:
            try:
                r = cli._req("POST", "/api/ProcessoEvento/Processo/%s" % cli.slug,
                             json={"idPessoa": None, "idProcesso": int(pid),
                                   "exibirAtividadesProcessosApensos": False,
                                   "status": "TODAS"})
            except Exception as e:
                # 204 = processo SEM atividade. O cliente levanta porque nao ha' JSON
                # para decodificar, e um 'except: continue' generico tratava isso
                # igual a uma falha de rede - as duas viravam "0 atividades", que e'
                # a ambiguidade que este projeto ja pagou caro varias vezes.
                if "204" in str(e):
                    continue
                self.atividades_erros.append((str(pid), str(e)[:120]))
                continue
            for grupo in (r if isinstance(r, list) else []):
                for a in (grupo.get("listaAtividades") or []):
                    aid = a.get("id")
                    if not aid:
                        continue
                    # Nomes CONFERIDOS na resposta deste endpoint, nao herdados do
                    # DatatableDashboard: os dois entregam atividade e usam nomes
                    # diferentes para os mesmos campos. Mapear pelo outro deixou
                    # cinco campos em None (2026-08-31).
                    #
                    #   Datatable            este endpoint
                    #   tipoEvento           descricaoTipoAtividade
                    #   dataInicial          dataInicio
                    #   nomeUsuario          equipe / usuarioCriador
                    #   concluida (0/1)      dataConcluiu (data ou None)
                    yield {"_chave": str(aid),
                           "tipo": a.get("descricaoTipoAtividade"),
                           "descricao": a.get("descricao"),
                           "status": a.get("status"),
                           "prazo": a.get("dataLimite"),
                           "prazo_fatal": a.get("prazoFatal"),
                           # concluida vira booleano derivado: o campo cru aqui e' a
                           # DATA da conclusao, e comparar data de conclusao entre
                           # dois ambientes acusaria divergencia toda vez que alguem
                           # concluisse a mesma atividade em minuto diferente.
                           "concluida": bool(a.get("dataConcluiu")),
                           "responsavel": a.get("equipe"),
                           "inicio": a.get("dataInicio"),
                           "etapa": (a.get("descricaoEtapaProcessual") or "").strip(),
                           "observacoes": a.get("observacoes"),
                           "_id_processo": str(pid),
                           "_id": aid,
                           "_cancelada": bool(a.get("dataCancelamento"))}

    @staticmethod
    def _processo_do_item(pid, o: dict) -> dict:
        """object do /api/Processo/Item -> registro canonico (mesmo shape de ler())."""
        p = o.get("processo") or {}
        clientes = o.get("clientes") or []
        adversas = o.get("partesContrarias") or []
        return {"_chave": str(pid),
                "situacao": p.get("descricaoSituacao"),
                "cliente": (clientes[0].get("razaoSocial") or clientes[0].get("nome")
                            or clientes[0].get("descricaoPessoa") if clientes else None),
                "adversa": (adversas[0].get("razaoSocial") or adversas[0].get("nome")
                            or adversas[0].get("descricaoPessoa") if adversas else None),
                "encerramento": p.get("dataEncerramento"),
                "tipo_acao": p.get("descricaoTipoAcao"),
                "observacoes": p.get("observacoesProcesso"),
                "n_etapas": len(o.get("movimentacao") or []),
                "_cnj": p.get("numero"), "_nextt_id": pid,
                "_id_cliente": (clientes[0].get("id") or clientes[0].get("idPessoa")
                                if clientes else None),
                "_aberto": str(p.get("aberto") or "")[:10],
                "_unidade": p.get("descricaoUnidade")}

    @staticmethod
    def _cliente_do_item(pid, o: dict) -> dict:
        """object do /api/Pessoa/Item -> registro canonico (mesmo shape de ler('clientes'))."""
        cidade = o.get("cidade") if isinstance(o.get("cidade"), dict) else {}
        return {"_chave": str(pid),
                "documento": vinculo.so_digitos(o.get("documento") or o.get("cpf")
                                                or o.get("cnpj")),
                "nome": o.get("razaoSocial") or o.get("nome"),
                "nascimento": str(o.get("dataNascimento") or "")[:10],
                "cep": o.get("cep"), "bairro": o.get("bairro"),
                "cidade": cidade.get("nome"),
                "email": o.get("email"),
                "_id": pid, "_mae": o.get("nomeMae")}

    @staticmethod
    def _e_nao_encontrado(e: Exception) -> bool:
        """O id nao existe nesta instalacao - medido em 2026-09-22 nos dois tenants:

            Processo/Item  id inexistente ->  404
            Pessoa/Item    id inexistente ->  400 "Object reference not set to an
                                              instance of an object"  (o backend
                                              derreferencia o nulo e devolve o erro
                                              do .NET, nao um 404)

        Tudo o mais (401, 5xx, timeout, outro 400) e' FALHA de leitura e sobe como
        excecao: confundir os dois faria 'o destino esta fora do ar' virar 'nao
        existe la'' - e ausencia e' decisao que nao pode nascer de erro de rede.
        """
        msg = str(e)
        return ("-> 404" in msg) or ("-> 400" in msg and "Object reference not set" in msg)

    # Pessoa/Item serve clientes E partes adversas: sao a mesma tabela de pessoas,
    # com idTipoPessoa diferente (1 e 2, descoberto nos HARs). O que muda entre as
    # duas entidades e' o INDICE usado para procurar por documento.
    _TIPO_PESSOA = {"clientes": 1, "partes_adversas": 2}

    def ler_completo(self, entidade: str, id_) -> dict | None:
        """O 'object' cru do endpoint de detalhe. None = nao existe. Excecao = falhou.

        E' o que o planejamento da transposicao precisa: o registro canonico de
        ler_um serve para comparar e conferir, mas a criacao do outro lado quer o
        tipo de acao, a etapa, a comarca, a qualificacao de cada parte - tudo que
        so o detalhe traz.
        """
        cli = self._cliente()
        if entidade == "processos":
            ep = "/api/Processo/Item/%s/%s" % (cli.slug, id_)
        elif entidade in self._TIPO_PESSOA:
            ep = "/api/Pessoa/Item/%s/%s" % (cli.slug, id_)
        else:
            raise ValueError("ler_completo so sabe 'processos', 'clientes' e 'partes_adversas'")
        try:
            r = cli._req("GET", ep)
        except Exception as e:
            if self._e_nao_encontrado(e):
                return None
            raise
        o = (r.get("object") if isinstance(r, dict) else r) or {}
        if not isinstance(o, dict) or not o:
            return None
        if entidade == "processos" and not o.get("processo"):
            return None
        if entidade != "processos" and not (o.get("id") or o.get("razaoSocial")):
            return None
        return o

    def ler_um(self, entidade: str, id_) -> dict | None:
        """UM registro pelo id, no vocabulario canonico. None = nao existe aqui.
        Excecao = nao consegui ler."""
        o = self.ler_completo(entidade, id_)
        if o is None:
            return None
        if entidade == "processos":
            return self._processo_do_item(id_, o)
        return self._cliente_do_item(id_, o)

    def ler_ids(self, entidade: str, ids: list) -> Iterator[dict]:
        """Le SO os ids pedidos, pelo endpoint de detalhe.

        Duas razoes, e as duas apareceram no mesmo dia (2026-08-31):

        1. Num vinculo com chave='pares' so os pareados serao comparados. Varrer
           10.580 processos para usar 37 e' desperdicio de 6 minutos por rodada.
        2. O Datatable de processo NAO funciona no ambiente de apresentacao
           ('Unknown column processo.numero_busca'). O detalhe funciona, e traz MAIS
           campo que a listagem - inclusive observacoes, que a listagem la' nem tem.

        Id que falha e' pulado (o monitor confere a cobertura contra ultimo_total).
        Quem precisa distinguir 'nao existe' de 'falhou' usa ler_um.
        """
        if entidade not in ("processos", "clientes", "partes_adversas"):
            raise ValueError("ler_ids so implementado para processos, clientes e partes_adversas")
        self.ultimo_total = len(ids)
        for pid in ids:
            try:
                r = self.ler_um(entidade, pid)
            except Exception:
                continue
            if r is not None:
                yield r

    def ler(self, entidade: str, chave: str = "padrao") -> Iterator[dict]:
        """Campos conferidos contra a listagem REAL (2026-08-26, 300 linhas).

        NEM TODA INSTALACAO ACEITA ESTA VARREDURA. O tenant 'apresentacao' recusa
        /api/Processo/{slug}/Datatable com 400 "Unknown column
        'processo.numero_busca'" - inclusive uma pagina simples, sem filtro nenhum.
        E' o banco daquela instalacao que nao tem a coluna, nao o pedido que esta'
        errado, e nao ha' o que corrigir do lado do cliente (2026-08-31).

        Consequencia pratica: naquele ambiente so se le POR ID (`ler_ids`, que usa
        /api/Processo/Item). Quem depender de varredura completa - descobrir o que
        existe do outro lado - nao funciona la'; quem parte de uma lista de ids
        funciona. O casamento por CNJ dos 45 processos com atividade foi feito
        assim: ids vieram do dashboard de atividades, e o CNJ de cada um veio do
        endpoint de item.

        A primeira versao deste metodo adivinhou os nomes ('numeroProcesso',
        'orgaoJulgador', 'descricaoEtapa') porque nao havia token para conferir.
        Quando o login passou a funcionar, quase tudo voltou nulo. Os nomes abaixo
        sao os que a API devolve mesmo, e a taxa de preenchimento medida esta' ao
        lado - o que vem 0% ficou de fora em vez de virar comparacao contra nulo:

            situacao       99%      vara          0%   (so no detalhe)
            cliente       100%      comarca       0%
            parteAdversa   98%      tribunal      0%
            tipoAcao       99%      valorCausa    0%
            unidade       100%      instancia     0%
            etiquetas      84%      dataUltimoAndamento 0%
            numero (CNJ)   18%  <-- por isso a chave default deste par e' o id
        """
        cli = self._cliente()

        if entidade == "clientes":
            # 'documento' e' o campo consolidado de CPF/CNPJ. Os campos 'cpf' e 'cnpj'
            # EXISTEM no retorno e vem 0% preenchidos - medido nos dois tenants,
            # 2026-08-26, 200 linhas cada. Ler deles daria zero identificacao e o
            # casamento inteiro cairia por falta de ancora.
            d = self._pagina_pessoas(cli, 0)
            self.ultimo_total = d.get("recordsFiltered") or d.get("recordsTotal") or 0
            for r in self._iter_clientes(cli):
                yield {"_chave": str(r.get("id")),
                       "documento": vinculo.so_digitos(r.get("documento")),
                       "nome": r.get("nome") or r.get("razaoSocial"),
                       "nascimento": r.get("dataNascimento"),
                       "cep": r.get("cep"), "bairro": r.get("bairro"),
                       "_id": r.get("id")}
            return

        if entidade != "processos":
            raise ValueError("a ponta NEXTT entrega 'processos' e 'clientes'")

        # AS DUAS FACES. A listagem e' filtrada por 'finalizados', e a paginacao para
        # em recordsFiltered - entao ler so o default entrega o acervo pela metade.
        # Medido em 2026-08-26 na primeira rodada de verdade:
        #     finalizados=False   3.383      em andamento
        #     finalizados=True    7.197      finalizados
        #     recordsTotal       10.580  =  3.383 + 7.197
        # Lendo so a primeira face, os 7.197 finalizados apareceram como "so existe
        # no cerebro" - 7.178 linhas de divergencia inventada, num relatorio que
        # parecia perfeitamente plausivel.
        self.ultimo_total = self._pagina(cli, 0, False).get("recordsTotal") or 0
        for p in self._iter_duas_faces(cli):
            if chave == "nextt_id":
                k = str(p.get("id") or "")
            else:
                k = vinculo.so_digitos(p.get("numero") or "")
                if len(k) != 20:
                    continue          # sem CNJ valido nao entra num vinculo por CNJ
            if not k or k == "None":
                continue
            yield {"_chave": k,
                   "situacao": p.get("situacao"),
                   "cliente": p.get("cliente"),
                   "adversa": p.get("parteAdversa"),
                   "encerramento": p.get("dataEncerramento"),
                   "etiquetas": p.get("etiquetas"),
                   "tipo_acao": p.get("tipoAcao"),
                   "unidade": p.get("unidade"),
                   # campos com '_' nao entram na comparacao (o motor os descarta),
                   # mas o casamento e a transposicao precisam deles: o id do cliente
                   # e' a dependencia, e (cliente + tipo + abertura) e' a assinatura
                   # de quem nao tem CNJ.
                   "_cnj": p.get("numero"), "_nextt_id": p.get("id"),
                   "_id_cliente": p.get("idCliente"), "_aberto": p.get("aberto")}

    # Campos do PUT /api/Processo/{esc}/{id} que sao LISTA mesmo quando tem um item
    # so. Conferido no HAR da tela (2026-08-31): mandar escalar em qualquer um deles
    # devolve 400 sem dizer qual - foi assim que 'idUnidade: 1' virou
    # "Object reference not set to an instance of an object".
    _LISTAS_PUT = ("advogados", "advogadosPartesAdversas", "anexos",
                   "clientesVinculados", "equipe", "idAreaDireito", "idEquipe",
                   "idSetor", "idUnidade", "idsEtiquetas", "idsFichasPersonalizadas",
                   "listaClienteQualificacao", "listaParteAdversaQualificacao",
                   "listaProcessosApensos", "membrosExternos", "pastas",
                   "usuariosProcessoSigiloso")

    def _payload_update(self, pid, mudancas: dict) -> dict:
        """Le o processo e devolve o corpo do PUT com a mudanca aplicada.

        O NEXTT nao aceita PATCH: o PUT quer os 56 campos. Entao le-se o estado
        atual, aplica-se a mudanca e devolve-se tudo - que e' o que a tela faz.

        O risco disso e' real e vale dizer: qualquer campo que a leitura NAO traga
        volta vazio no PUT e apaga o que estava la'. Por isso o que nao foi lido nao
        e' enviado como null - so entra no corpo o que veio do proprio registro.
        """
        cli = self._cliente()
        r = cli._req("GET", "/api/Processo/Item/%s/%s" % (cli.slug, pid))
        o = (r.get("object") if isinstance(r, dict) else r) or {}
        p = dict(o.get("processo") or {})

        corpo = {"id": int(pid)}
        # escalares que o PUT espera, copiados do proprio registro
        for c in ("aberto", "cnj", "dataAutuacao", "dataCitacaoInicial",
                  "dataDistribuicao", "dataEncerramento", "dataLiquidacao",
                  "dataPrazoEtapa", "dataPrescricao", "dataTransitoJulgado",
                  "honorarioFixo", "honorarioPercentual", "idProcessoStatusJulgamento",
                  "idProcessoVaraSegundoGrau", "idProcessoVaraTurmaStf",
                  "idProcessoVaraTurmaStj", "idSistemaJudicialEletronico",
                  "motivoEtapa", "numero", "numeroAdministrativo",
                  "numeroTribunalEspecial", "observacoesProcesso",
                  "probabilidadeExito", "processoComarca", "processoFaseProcessual",
                  "processoLocal", "processoTribunal", "processoVara", "sigiloso",
                  "situacao", "tipoAcao", "valorCausa", "valorCondenacaoConciliacao",
                  "valorContingencial", "valorLiquidacao", "valorProvisionado"):
            corpo[c] = p.get(c)
        corpo.setdefault("idAreasDireito", None)

        # colaborador NAO esta no bloco 'processo' - vem da colecao irma, e a tela
        # manda o ID escalar do primeiro. Omitir apagava o colaborador do processo.
        cols = o.get("colaborador") or []
        corpo["colaborador"] = (cols[0].get("id") if isinstance(cols, list) and cols
                                and isinstance(cols[0], dict) else cols or None)

        # A tela de hoje manda 7 campos que este montador nao mandava (conferido no JS do
        # formulario, HAR de 2026-10-31): 'colaboradores' (lista; o escalar acima segue indo
        # porque ja' foi provado em producao) e 6 escalares. Omitidos, o PUT os apagaria em
        # qualquer processo que os tenha preenchidos; no 8357 estao todos vazios.
        corpo["colaboradores"] = ([c.get("id") for c in cols if isinstance(c, dict) and c.get("id")]
                                  if isinstance(cols, list) else [])
        for c in ("idRitoProcessual", "idJuiz", "titulo", "idDesembargadorSegundoGrau",
                  "idDesembargadorTurmaStj", "idDesembargadorTurmaStf"):
            corpo[c] = p.get(c)

        corpo["advogados"] = [a.get("id") for a in (o.get("advogados") or []) if a.get("id")]
        corpo["advogadosPartesAdversas"] = [
            a.get("id") for a in (o.get("advogadosPartesAdversas") or []) if a.get("id")]
        corpo["idUnidade"] = [u.get("id") for u in (o.get("unidades") or []) if u.get("id")]
        corpo["idsEtiquetas"] = [e.get("id") for e in (o.get("etiqueta") or []) if e.get("id")]
        corpo["idAreaDireito"] = [a.get("id") for a in (o.get("areasDireito") or []) if a.get("id")]
        corpo["listaClienteQualificacao"] = [
            {"idPessoa": c.get("id"),
             "idProcessoQualificacaoPartes": c.get("idProcessoQualificacaoPartes") or 1}
            for c in (o.get("clientes") or []) if c.get("id")]
        corpo["listaParteAdversaQualificacao"] = [
            {"idPessoa": c.get("id"),
             "idProcessoQualificacaoPartes": c.get("idProcessoQualificacaoPartes") or 1}
            for c in (o.get("partesContrarias") or []) if c.get("id")]

        # Pessoas vinculadas MARCADAS no cliente (ex.: o 'presidente' do sindicato). A tela
        # manda so' as marcadas, com a ordem; antes isto ia [] e DESMARCAVA em silencio -
        # reproduzido no espelho: [12036] -> [] depois de um PUT de um campo qualquer.
        marcadas = [v for c in (o.get("clientes") or [])
                    for v in (c.get("listaPessoasVinculadas") or []) if v.get("selecionada")]
        corpo["clientesVinculados"] = [
            {"idPessoaPrincipal": v.get("idPessoaPrincipal"),
             "idPessoaVinculada": v.get("idPessoaSecundaria"), "ordem": i}
            for i, v in enumerate(marcadas)]

        # Apensos: moram numa colecao propria (o item nao os traz). O 'setdefault([])' abaixo
        # os zerava - um PUT de CAMPO (ex.: situacao, pela fila de vinculos) apagaria todos os
        # apensos do processo (no 8357, 88). Reproduzido no espelho: 2 apensos -> 0. A tela
        # reenvia os 'secundarios' como estao ({id, tipo}); fazemos igual. Se nao for possivel
        # ler, NAO enviamos: um PUT sem essa leitura apagaria o vinculo.
        try:
            ap = cli._req("GET", "/api/ProcessosApensos/ListAll/%s/%s" % (cli.slug, pid))
        except Exception as e:
            raise RuntimeError("nao consegui ler os apensos de %s (%s); nao envio o PUT porque "
                               "ele apagaria o vinculo" % (pid, e))
        corpo["listaProcessosApensos"] = [
            {"id": a.get("id"), "tipo": a.get("tipo")}
            for a in ((ap or {}).get("listaApensosSecundarios") or []) if a.get("id")]

        # As fichas personalizadas vem de endpoint proprio. A tela mandou
        # idsFichasPersonalizadas=[10843]; copiar [] daqui APAGARIA o vinculo da ficha.
        # O id do processo vai no CAMINHO, nao no corpo. Com o caminho so' do slug a
        # chamada respondia vazio e o PUT sairia com [] - desvinculando a ficha em
        # silencio. Cada item da resposta traz o 'id' da ficha preenchida.
        #
        # A leitura NAO pode falhar em silencio: um 'except: []' aqui mandava o PUT sem a
        # ficha e a apagava (mesma familia dos apensos). Resposta valida = LISTA (vazia quando
        # nao ha ficha - conferido em producao e no espelho: 8357 devolve [7436], 10892 devolve
        # []). Qualquer outra coisa - erro de rede, HTTP, corpo vazio ou de outra forma - para
        # o montador: sem esta leitura nao se sabe o que o PUT apagaria.
        try:
            fx = cli._req("POST",
                          "/api/ProcessoFormularioPersonalizado/ListaFichaPorProcesso/%s/%s"
                          % (cli.slug, pid),
                          json={"idsFichasPersonalizadas": []})
        except Exception as e:
            raise RuntimeError("nao consegui ler as fichas personalizadas de %s (%s); nao envio o "
                               "PUT porque ele apagaria o vinculo da ficha" % (pid, e))
        if isinstance(fx, dict):
            fx = fx.get("data") if isinstance(fx.get("data"), list) else fx.get("object")
        if not isinstance(fx, list):
            raise RuntimeError("resposta inesperada das fichas personalizadas de %s (%s); nao envio "
                               "o PUT porque ele apagaria o vinculo da ficha" % (pid, type(fx).__name__))
        corpo["idsFichasPersonalizadas"] = [
            x["id"] for x in fx if isinstance(x, dict) and x.get("id")]

        # A equipe do processo: a tela reenvia os ids (HAR: "equipe": ["10003"]). Ir [] apagava a equipe num PUT
        # de um campo qualquer. Ja' os usuarios liberados num processo sigiloso nunca foram capturados preenchidos:
        # sem saber o formato, nao se envia.
        eq = o.get("equipe") or []
        if not isinstance(eq, list) or any(not (isinstance(x, dict) and x.get("id")) for x in eq):
            raise RuntimeError("a equipe do processo %s veio num formato que nao conheco; nao envio o PUT "
                               "porque ele a apagaria" % pid)
        corpo["equipe"] = [str(x["id"]) for x in eq]
        if o.get("usuariosProcessoSigiloso"):
            raise RuntimeError("o processo %s tem usuarios liberados no sigilo e nao sei reenvia-los no PUT; "
                               "altere este processo na tela do NEXTT" % pid)

        # idEquipe, idSetor e membrosExternos vao VAZIOS, como a tela manda - mesmo
        # que o item mostre valores. Conferido com prova: depois do PUT da tela (que
        # mandou [] nos tres), o item de 10621 CONTINUA com equipes=[6] e setores=[3].
        # Esses vinculos nao sao governados por este PUT; copia-los do item seria
        # reenviar dado que o endpoint nao possui.
        for c in ("idEquipe", "idSetor", "membrosExternos"):
            corpo[c] = []
        for c in self._LISTAS_PUT:
            corpo.setdefault(c, [])
        corpo.update(mudancas)
        return corpo

    # Campo canonico -> (nome no PUT, catalogo Select2 que resolve o texto).
    # A LEITURA traduz id -> texto ('descricaoSituacao'), porque texto e' o que faz
    # a divergencia ser legivel. A ESCRITA precisa do caminho inverso, e ele nao
    # existia: a ordem chegava com "EM MESA JUDICIAL" e o PUT respondia HTTP 400,
    # porque 'situacao' e' id. Comparar e escrever falam linguas diferentes do
    # mesmo campo - e quem traduz e' a ponta, que e' quem conhece o vocabulario.
    _CATALOGO_ESCRITA = {
        "situacao": ("situacao", "/api/ProcessoSituacao/Select2/%s"),
        "tipo_acao": ("tipoAcao", "/api/ProcessoTipoAcao/Select2/%s"),
    }

    def _para_id(self, campo: str, valor):
        """Texto -> id, pelo catalogo do proprio ambiente.

        Levanta quando nao encontra, em vez de mandar o texto e deixar o NEXTT
        recusar com 400 sem dizer o motivo. Termo que nao existe no destino e'
        informacao util: significa que os dois ambientes tem catalogos diferentes,
        e isso e' decisao humana, nao coisa para o sincronizador resolver.
        """
        alvo, ep = self._CATALOGO_ESCRITA[campo]
        if isinstance(valor, int) or (isinstance(valor, str) and str(valor).isdigit()):
            return alvo, int(valor)
        cli = self._cliente()
        d = cli._req("GET", ep % cli.slug)
        alvo_norm = vinculo.norm(valor)
        for r in (d.get("results") or []):
            if vinculo.norm(r.get("text")) == alvo_norm:
                return alvo, r["id"]
        raise ValueError(
            "o termo %r nao existe no catalogo de '%s' desta ponta (%s). Os dois "
            "ambientes tem vocabularios diferentes neste campo - criar o termo e' "
            "decisao humana." % (valor, campo, self.id))

    def escrever(self, entidade: str, chave: str, campos: dict) -> dict:
        """Atualiza campos de um registro. PUT com o corpo inteiro (o NEXTT nao
        aceita PATCH), montado a partir da leitura do proprio registro."""
        _permitir_escrita(self.id, "ATUALIZACAO de %s" % entidade)
        if entidade != "processos":
            raise NotImplementedError("escrita so implementada para 'processos'")
        # traduz cada campo canonico para o par (nome do PUT, id) antes de montar
        mudancas = {}
        for c, v in campos.items():
            if c in self._CATALOGO_ESCRITA:
                nome, idv = self._para_id(c, v)
                mudancas[nome] = idv
            else:
                mudancas[c] = v
        esc = self._escritor()
        corpo = self._payload_update(chave, mudancas)
        # payload_completo=True e' declaracao, nao formalidade: o nextt_escrita.py
        # recusa PUT parcial porque ele APAGA campo omitido. A declaracao so pode ser
        # feita porque o corpo foi CONFERIDO contra o HAR da tela (2026-08-31, proc
        # 10621): 56 campos de um lado, 56 do outro, zero divergencia de valor.
        #
        # A conferencia pegou tres coisas que teriam apagado dado em silencio:
        #   colaborador               ausente do bloco 'processo', vem da colecao irma
        #   idsFichasPersonalizadas   vem de endpoint proprio, com o id NO CAMINHO
        #   idEquipe/idSetor/membros  vao VAZIOS, como a tela - copiar do item seria
        #                             reenviar dado que este PUT nao governa
        r = esc.atualizar_processo(int(chave), corpo, dry_run=False,
                                   payload_completo=True,
                                   idempotency_key="upd-%s" % chave)
        if not r.get("ok") and not r.get("verificacao_necessaria"):
            raise RuntimeError(str(r.get("mensagem") or r.get("erro")
                                   or r.get("erros_validacao") or r)[:220])
        return {"ok": bool(r.get("ok")),
                "verificacao_necessaria": bool(r.get("verificacao_necessaria")),
                "status_http": r.get("status_http")}

    # ------------------------------------------------------ criacao + evidencia
    def _escritor(self):
        """core/nextt_escrita.py do Lexis Web. Nao ha' segundo caminho de escrita.

        Decidido em 2026-08-31: aquele modulo ja tem os endpoints catalogados por
        HAR, o dry_run por default, o max_retries=0 (anti-duplicacao) e o tratamento
        de 504 como 'verificacao_necessaria'. Reescrever isso aqui produziria um
        caminho novo SEM as cicatrizes do antigo - que e' exatamente como se repete
        um erro ja pago.
        """
        # na celula do servidor so quem tem permissao grava (celula.py); fora dela, nada muda
        celula.exigir_gravacao("criar ou alterar processo/atividade no NEXTT")
        import sys
        # onde mora o Lexis Web: D:\ACOMPANHAMENTO DE PROCESSOS no servidor, ou o repositorio NEURAL LEGIS
        # acima desta pasta (outros computadores, como o de desenvolvimento).
        candidatos = [Path(r"D:\ACOMPANHAMENTO DE PROCESSOS")] + list(Path(__file__).resolve().parents)
        raiz = next((str(c) for c in candidatos if (c / "core" / "nextt_escrita.py").exists()), candidatos[0].as_posix())
        if raiz not in sys.path:
            sys.path.insert(0, raiz)
        from core.nextt_escrita import NexttEscrita
        # Credencial e host vem do config DESTE projeto, nao do secrets do Lexis:
        # e' o Transpositor que sabe em qual tenant esta' operando, e sao varios.
        #
        # usar_cache_token=False de proposito: o cache em disco do Lexis e' UNICO e
        # nao distingue usuario nem escritorio (documentado no proprio FonteAPI).
        # Reusar token de outro tenant faria a escrita cair no acervo errado - e o
        # unico sintoma seria um registro aparecendo onde ninguem pediu.
        return NexttEscrita(
            credenciais={"email": config.user(self.tenant),
                         "password": config.password(self.tenant),
                         "escritorio": config.slug(self.tenant)},
            escritorio=config.slug(self.tenant),
            api_base=config.api_base(self.tenant),
            frontend_base=config.spa_origin(self.tenant),
            usar_cache_token=False)

    def _completar_processo(self, payload: dict) -> dict:
        """Preenche o que o NEXTT exige e o vinculo nao carrega.

        Descoberto campo a campo no ambiente de apresentacao (2026-08-31), porque a
        mensagem de erro so revela UMA exigencia por vez. A ordem em que apareceram:

            'Preencha corretamente o campo Advogado'          -> advogados: [id]
            'Preencha corretamente o campo Etapa processual'  -> processoFaseProcessual: id
            'Prazo invalido - Prazo nao informado'            -> dataPrazoEtapa: data
            HTTP 200 'Processo cadastrado com sucesso'

        Advogado, etapa, tipo de acao, situacao e unidade NAO sao preenchidos aqui quando faltam. Ate' 2026-12-16
        este metodo punha o primeiro item do Select2 do destino, e o processo nascia com o advogado, a etapa ou a
        unidade de outro caso, sem nada na tela dizendo isso. Faltou: recusa, e quem chama mostra o que falta.
        """
        import datetime
        p = dict(payload)
        p.pop("_origem", None)
        origem = payload.get("_origem", "")

        if not isinstance(p.get("unidade"), int) and p.get("idUnidade"):
            p["unidade"] = p["idUnidade"][0]
        faltam = [rotulo for campo, rotulo in (("tipoAcao", "tipo de acao"), ("situacao", "situacao"),
                                               ("unidade", "unidade"), ("advogados", "advogado"),
                                               ("processoFaseProcessual", "etapa processual"))
                  if not p.get(campo)]
        if faltam:
            raise ValueError("nao crio o processo sem " + ", ".join(faltam))
        if not p.get("dataPrazoEtapa"):
            p["dataPrazoEtapa"] = (datetime.date.today()
                                   + datetime.timedelta(days=30)).isoformat()
        if not p.get("aberto"):
            p["aberto"] = datetime.date.today().isoformat()
        # A ORIGEM fica escrita no proprio registro. E' o rastro que permite a
        # alguem, olhando a tela do NEXTT, saber de onde aquilo veio - e o que
        # sobra se a tabela de pares se perder.
        obs = p.get("observacoesProcesso") or ""
        if origem and origem not in obs:
            p["observacoesProcesso"] = (
                obs + "<p>[transposicao] origem: %s</p>" % origem)
        return p

    def criar(self, entidade: str, payload: dict, assinatura: dict) -> dict:
        """Cria no NEXTT. Devolve {ok, id_destino} ou {verificacao_necessaria}.

        NAO repete depois de 504: quem repete cria duplicata. Quem chama trata o
        'verificacao_necessaria' com `procurar` (ver backend/criacao.py).
        """
        # PRIMEIRA linha do metodo, antes de qualquer ramo. Na primeira versao a
        # trava ficou depois do ramo de 'processos' e a criacao de PROCESSO passava
        # direto - o furo estava exatamente na operacao mais perigosa. So apareceu
        # porque a trava foi testada contra os tres tenants, um por um.
        _permitir_escrita(self.id, "CRIACAO de %s" % entidade)

        if entidade == "processos":
            esc = self._escritor()
            r = esc.criar_processo(self._completar_processo(payload), dry_run=False,
                                   idempotency_key=assinatura.get("cnj") or None)
            # o core so' marca verificacao no timeout de socket; um 5xx (o 504 do proxy) tambem pode ter gravado
            st = r.get("status_http")
            incerto = bool(r.get("verificacao_necessaria")) or (not r.get("ok") and isinstance(st, int) and (st >= 500 or st == 408))
            return {"ok": bool(r.get("ok")),
                    "id_destino": r.get("nextt_id"),
                    "verificacao_necessaria": incerto,
                    "aviso": r.get("aviso", ""),
                    "erro": r.get("mensagem") or r.get("erro")}
        if entidade == "atividades":
            # Payload conferido contra o HAR da TELA (2026-08-31). Sete rodadas de
            # adivinhacao antes disso pararam em 'Quantidade de repeticoes' - e o
            # motivo era outro: dois campos com forma diferente da que eu supunha.
            #
            #   idUnidadeLista: [1]   e' LISTA, nao 'idUnidade' escalar
            #                         (o escalar dava "Preencha o campo 'Unidade'")
            #   seRepete: 0           sem ele o backend cobra a quantidade de
            #                         repeticoes, mesmo com idPeriodo preenchido
            #
            # Bonus do HAR: ele traz um 400 e um 200 seguidos, do proprio usuario. A
            # unica diferenca era dataLimiteRetroativa false->true, porque a data
            # limite escolhida estava no passado. Data retroativa exige a flag.
            import datetime
            esc = self._escritor()
            p = dict(payload)
            hoje = datetime.date.today().isoformat()
            p.setdefault("tipoVinculo", "processo")
            p.setdefault("seRepete", 0)
            p.setdefault("quantidadeRepeticoesAtividade", 1)
            p.setdefault("bloquearMovimentacao", 0)
            p.setdefault("concluida", 0)
            p.setdefault("idsEtiquetas", [])
            p.setdefault("idPessoa", None)
            for campo, flag in (("data", "dataInicialRetroativa"),
                                ("dataLimite", "dataLimiteRetroativa")):
                v = str(p.get(campo) or "")[:10]
                p.setdefault(flag, bool(v and v < hoje))
            r = esc.criar_atividade(p, dry_run=False,
                                    idempotency_key=assinatura.get("idem"))
            # O 'object' da resposta vem ora dict, ora LISTA (uma atividade pode
            # nascer em varios processos de uma vez - 'processosVinculo' e' lista).
            # Assumir dict quebrou com AttributeError na primeira chamada real.
            nid = _id_da_resposta(r.get("response"))
            return {"ok": bool(r.get("ok")), "id_destino": nid,
                    "verificacao_necessaria": bool(r.get("verificacao_necessaria")),
                    "aviso": r.get("aviso", ""),
                    "erro": r.get("mensagem") or r.get("erros_validacao") or r.get("erro")}

        if entidade == "clientes":
            # O core/nextt_escrita.py NAO tem criar_cliente - so processo, atividade
            # e etapa. O caminho de cliente que o escritorio ja usa e' a importacao
            # por planilha (Anexo -> ValidarClienteExcel -> DadosClienteExcel), que
            # o proprio Transpositor implementa em nextt_api.py.
            raise NotImplementedError(
                "criar cliente por API nao existe no NEXTT catalogado. O caminho e' "
                "a importacao por planilha do proprio Transpositor "
                "(upload_anexo -> validar_cliente_excel -> commit_cliente_excel), "
                "que tem gate humano proprio.")
        raise ValueError("nao sei criar '%s'" % entidade)

    def procurar(self, entidade: str, assinatura: dict) -> str | None:
        """O registro da assinatura existe aqui? Devolve o id, ou None.

        E' a resposta ao 504: em vez de reenviar (duplica) ou desistir (deixa orfao),
        pergunta-se ao destino se ele ja tem. Por isso a assinatura e' gravada ANTES
        do envio - depois nao haveria como reconhecer o que foi criado.
        """
        if entidade != "processos":
            raise ValueError("procura so implementada para 'processos'")
        cli = self._cliente()
        cnj = assinatura.get("cnj")
        if cnj:
            alvo = vinculo.so_digitos(cnj)
            # 1) Select2Detail: e' endpoint de BUSCA POR TERMO, feito para isto.
            #    Vale como primeiro caminho tambem porque funciona onde o Datatable
            #    nao funciona - no ambiente de apresentacao o Datatable de processo
            #    responde 400 ("Unknown column 'processo.numero_busca'"), schema
            #    diferente do de producao. Descoberto em 2026-08-31.
            try:
                d = cli._req("GET", "/api/Processo/Select2Detail/%s/Todos?term=%s"
                             % (cli.slug, cnj))
                for r in (d.get("results") or []):
                    for campo in ("numero", "numeroAdministrativo",
                                  "numeroTribunalEspecial"):
                        if vinculo.so_digitos(r.get(campo)) == alvo:
                            return str(r.get("id"))
            except Exception:
                pass
            # 2) Datatable com busca livre, onde ele existir. Confere o numero do
            #    retorno: busca livre casa por trecho e pode trazer vizinho.
            try:
                for fin in (False, True):
                    d = cli.listar_processos(0, 50, finalizados=fin,
                                             extra_filtros={"search": {"value": cnj,
                                                                       "regex": False}})
                    for r in (d.get("data") or []):
                        if vinculo.so_digitos(r.get("numero")) == alvo:
                            return str(r.get("id"))
            except Exception:
                pass
            return None
        # sem CNJ: filtra pelos processos DAQUELE cliente e confere tipo + abertura
        idc = assinatura.get("id_cliente_destino")
        if not idc:
            return None
        for fin in (False, True):
            d = cli.listar_processos(0, 200, finalizados=fin,
                                     extra_filtros={"idCliente": [int(idc)]})
            for r in (d.get("data") or []):
                if (vinculo.norm(r.get("tipoAcao")) == vinculo.norm(assinatura.get("tipo_acao"))
                        and vinculo.norm(r.get("aberto")) == vinculo.norm(assinatura.get("aberto"))):
                    return str(r.get("id"))
        return None

    # ---------------------------------------------------------- candidatos
    #
    # `procurar` devolve UM id: e' a resposta ao 504, onde a pergunta e' "o que eu
    # mandei criar existe?". `candidatos` devolve TODOS os que batem e nao escolhe:
    # e' a resposta a "qual e' o correlato de la'?", onde dois resultados nao sao
    # um a mais - sao a prova de que a maquina nao pode decidir. O R.RODRIGUES tem
    # 4 CNJs e 36 documentos repetidos (medido 2026-08-31); escolher o primeiro
    # mandaria o dado de um cliente para o cadastro do outro.
    INDICE_CLIENTES_TTL = 1800     # segundos; o acervo de clientes muda pouco por hora

    def candidatos(self, entidade: str, assinatura: dict) -> dict:
        """{candidatos: [{id, rotulo, ...}], como, busca, aviso}. Levanta se a leitura falhar."""
        if entidade == "processos":
            return self._candidatos_processo(assinatura)
        if entidade in self._TIPO_PESSOA:
            return self._candidatos_cliente(assinatura, tipo=self._TIPO_PESSOA[entidade])
        raise ValueError("candidatos so sabe 'processos', 'clientes' e 'partes_adversas'")

    def _candidatos_processo(self, assinatura: dict) -> dict:
        cnj = assinatura.get("cnj")
        alvo = vinculo.so_digitos(cnj)
        if len(alvo) != 20:
            return {"candidatos": [], "como": "cnj", "busca": "",
                    "aviso": "a origem nao tem CNJ: nao ha' por onde procurar sozinho"}
        cli = self._cliente()
        achados: dict[str, dict] = {}
        buscas, falhas = [], []
        # Dois caminhos, porque NENHUM deles existe em toda instalacao (medido):
        #   Select2Detail  funciona no v2 (rrodrigues, apresentacao); no advojuridico
        #                  (SEEACONCE) responde 404 sem JSON  (2026-09-22)
        #   Datatable      funciona no rrodrigues e no SEEACONCE; na apresentacao
        #                  responde 400 'Unknown column processo.numero_busca' (2026-08-31)
        # Um caminho que falha e' cobertura a menos; os DOIS falhando e' 'nao consegui
        # procurar', e isso sobe como excecao - nunca como lista vazia, que viraria
        # 'nao existe la''.
        # 1) Select2Detail: busca por termo
        try:
            d = cli._req("GET", "/api/Processo/Select2Detail/%s/Todos?term=%s" % (cli.slug, cnj))
            for r in (d.get("results") or []):
                for campo in ("numero", "numeroAdministrativo", "numeroTribunalEspecial"):
                    if vinculo.so_digitos(r.get(campo)) == alvo and r.get("id"):
                        achados.setdefault(str(r["id"]), {"id": str(r["id"]),
                                                          "rotulo": r.get("text") or "",
                                                          "cnj": r.get("numero")})
            buscas.append("select2")
        except Exception as e:
            falhas.append("select2: %s" % str(e)[:90])
        # 2) Datatable com busca livre, nas duas faces. Casa por trecho e pode trazer
        #    vizinho, por isso o numero devolvido e' conferido.
        try:
            for fin in (False, True):
                d = cli.listar_processos(0, 50, finalizados=fin,
                                         extra_filtros={"search": {"value": cnj, "regex": False}})
                for r in (d.get("data") or []):
                    if vinculo.so_digitos(r.get("numero")) == alvo and r.get("id"):
                        achados.setdefault(str(r["id"]), {
                            "id": str(r["id"]), "cnj": r.get("numero"),
                            "rotulo": " / ".join(x for x in (r.get("cliente"),
                                                              r.get("tipoAcao")) if x)})
            buscas.append("datatable")
        except Exception as e:
            falhas.append("datatable: %s" % str(e)[:90])
        if not buscas:
            raise RuntimeError("nenhum caminho de busca por CNJ respondeu em %s (%s)"
                               % (self.id, "; ".join(falhas)))
        return {"candidatos": list(achados.values()), "como": "cnj",
                "busca": "+".join(buscas), "aviso": ""}

    @staticmethod
    def _formatar_doc(d: str) -> str:
        if len(d) == 11:
            return "%s.%s.%s-%s" % (d[:3], d[3:6], d[6:9], d[9:])
        if len(d) == 14:
            return "%s.%s.%s/%s-%s" % (d[:2], d[2:5], d[5:8], d[8:12], d[12:])
        return d

    def _candidatos_cliente(self, assinatura: dict, tipo: int = 1) -> dict:
        """Candidato = mesmo documento, achado no INDICE do acervo. Sugestao = nome
        parecido no Select2, NAO conferido - so para a pessoa clicar e conferir.
        tipo=2 (partes adversas) usa o mesmo caminho, com o indice proprio e sem
        Select2 (o ClienteSelect2Detail so lista clientes).

        Por que o indice, e nao o Select2, decide (medido 2026-09-22):
          - o Select2 do NEXTT nao acha por documento, so por nome;
          - o rrodrigues tem 36 documentos REPETIDOS (2026-08-31). Pelo nome o
            Select2 devolve um deles e esconde o outro - e par automatico com
            duplicata invisivel e' exatamente o erro que este modulo existe para
            nao cometer. So a varredura enxerga os dois.
        Custo: 70 s na primeira consulta (8.230 clientes), depois cache por
        INDICE_CLIENTES_TTL. E' o preco de 'nao achei' significar 'nao ha''.
        """
        doc = vinculo.so_digitos(assinatura.get("documento"))
        nome = str(assinatura.get("nome") or "").strip()
        sugerir = (lambda: self._sugestoes_cliente_por_nome(nome)) if tipo == 1 else (lambda: [])
        if len(doc) not in (11, 14):
            return {"candidatos": [], "como": "documento", "busca": "",
                    "sugestoes": sugerir(),
                    "aviso": "a origem nao tem CPF/CNPJ valido: nao ha' por onde procurar sozinho"}
        idx, idade = self._indice_pessoas(tipo)
        achados = [{"id": it["id"], "rotulo": it.get("nome") or "", "documento": doc}
                   for it in idx.get(doc, [])]
        if achados:
            return {"candidatos": achados, "como": "documento", "busca": "indice",
                    "indice_idade_s": idade, "aviso": ""}
        return {"candidatos": [], "como": "documento",
                "busca": "indice+select2" if tipo == 1 else "indice",
                "indice_idade_s": idade, "sugestoes": sugerir(), "aviso": ""}

    def _sugestoes_cliente_por_nome(self, nome: str, maximo: int = 5) -> list[dict]:
        """Nomes parecidos pelo Select2, com o documento de cada um para a pessoa
        comparar. Nunca vira par sozinho: nome igual nao e' pessoa igual."""
        if not nome:
            return []
        cli = self._cliente()
        try:
            d = cli._req("GET", "/api/Pessoa/ClienteSelect2Detail/%s?term=%s"
                         % (cli.slug, nome[:60]))
        except Exception:
            return []
        out = []
        for r in (d.get("results") or []):
            rid = str(r.get("id") or "")
            if not rid or rid in ("0", "-1"):
                continue
            try:
                reg = self.ler_um("clientes", rid)
            except Exception:
                reg = None
            out.append({"id": rid, "rotulo": (reg or {}).get("nome") or r.get("text") or "",
                        "documento": (reg or {}).get("documento") or "",
                        "nascimento": (reg or {}).get("nascimento") or ""})
            if len(out) >= maximo:
                break
        return out

    def sugestoes_processos_do_cliente(self, id_cliente: str, maximo: int = 20) -> list[dict]:
        """Os processos DAQUELE cliente nesta instalacao, nas duas faces.

        E' a ordem de dependencia (clientes -> processos) posta em uso: processo
        sem CNJ nao tem por onde ser achado sozinho, mas se o cliente ja esta'
        pareado, a lista dos processos dele aqui e' curta e a pessoa reconhece o
        certo pelo tipo, situacao e abertura. Sugestao, nunca par automatico.
        """
        cli = self._cliente()
        out, vistos = [], set()
        for fin in (False, True):
            try:
                d = cli.listar_processos(0, 200, finalizados=fin,
                                         extra_filtros={"idCliente": [int(id_cliente)]})
            except Exception:
                continue
            for r in (d.get("data") or []):
                rid = str(r.get("id") or "")
                if not rid or rid in vistos:
                    continue
                vistos.add(rid)
                out.append({"id": rid, "cnj": r.get("numero") or "",
                            "rotulo": " / ".join(str(x) for x in (
                                r.get("tipoAcao"), r.get("situacao"),
                                str(r.get("aberto") or "")[:10]) if x)})
                if len(out) >= maximo:
                    return out
        return out

    def _indice_pessoas(self, tipo: int = 1) -> tuple[dict, int]:
        """{documento: [{id, nome}]} do acervo de pessoas de um tipo (1=clientes,
        2=partes adversas), com cache por TTL. Uma varredura por tipo."""
        import time as _t
        caches = getattr(self, "_idx_pessoas", None)
        if caches is None:
            caches = self._idx_pessoas = {}
        cache = caches.get(tipo)
        if cache and (_t.monotonic() - cache[0]) < self.INDICE_CLIENTES_TTL:
            return cache[1], int(_t.monotonic() - cache[0])
        cli = self._cliente()
        idx: dict[str, list] = {}
        start = 0
        while True:
            resp = self._pagina_pessoas(cli, start, tipo)
            data = resp.get("data") or []
            if not data:
                break
            for r in data:
                d = vinculo.so_digitos(r.get("documento"))
                if len(d) in (11, 14) and r.get("id"):
                    idx.setdefault(d, []).append({"id": str(r["id"]),
                                                  "nome": r.get("razaoSocial") or r.get("nome")})
            start += len(data)
            total = resp.get("recordsFiltered") or resp.get("recordsTotal") or 0
            if total and start >= total:
                break
        caches[tipo] = (_t.monotonic(), idx)
        return idx, 0

    def _indice_clientes(self) -> tuple[dict, int]:
        return self._indice_pessoas(1)


# ---------------------------------------------------------------- autuacoes
class PontaAutuacoes:
    """O que o Transpositor extraiu dos documentos, por CNJ.

    So entra no vinculo a autuacao que TEM processo identificado e UMA pessoa so -
    autuacao com varias pessoas nao tem dossie de um cliente, tem tres misturados
    (a mesma razao do _exige_uma_pessoa em autuacao.py).
    """

    id = "autuacoes"

    def entidades(self) -> tuple[str, ...]:
        return ("processos",)

    def ler(self, entidade: str, chave: str = "padrao") -> Iterator[dict]:
        if entidade != "processos":
            raise ValueError("autuacoes so entrega 'processos'")
        import autuacao
        for s in autuacao.listar():
            try:
                d = autuacao.carregar(s["sid"])
            except Exception:
                continue
            ag = d.get("agrupamento") or {}
            if ag.get("varias_pessoas"):
                continue
            campos = d.get("dossie") or {}
            cnj = vinculo.so_digitos(
                (campos.get("_cnj") or campos.get("cnj") or {}).get("valor", ""))
            if not cnj:
                continue
            def _v(c):
                return (campos.get(c) or {}).get("valor")
            yield {"_chave": cnj,
                   "cliente": _v("nome_completo_razao_social"),
                   "cpf_cliente": _v("cpf_cnpj"),
                   "_sid": s["sid"]}

    def escrever(self, entidade: str, chave: str, campos: dict) -> dict:
        raise PermissionError(
            "a autuacao e' o que o documento disse - ela nao recebe correcao de "
            "outra ponta. Se o dado do NEXTT estiver certo e o extraido errado, o "
            "conserto e' no extrator ou na conferencia da tela, nao aqui.")


# -------------------------------------------------------------- registro
_REGISTRO: dict = {}


def registrar(ponta) -> None:
    _REGISTRO[ponta.id] = ponta


def obter(pid: str):
    if pid in _REGISTRO:
        return _REGISTRO[pid]
    # cria sob demanda a partir do proprio id - e' o que permite "apontar" uma
    # ponta nova so escrevendo o nome dela no vinculo
    if pid.startswith("cerebro:"):
        p = PontaCerebro(pid.split(":", 1)[1])
    elif pid.startswith("nextt:"):
        p = PontaNextt(pid.split(":", 1)[1])
    elif pid == "autuacoes":
        p = PontaAutuacoes()
    else:
        raise KeyError("ponta desconhecida: %s" % pid)
    _REGISTRO[pid] = p
    return p


def disponiveis() -> list[dict]:
    """O que da' para apontar hoje, e o que cada uma entrega."""
    out = [{"id": "autuacoes", "tipo": "transpositor", "escreve": False,
            "entidades": ["processos"]},
           {"id": "cerebro:R.RODRIGUES", "tipo": "cerebro", "escreve": False,
            "entidades": ["processos", "atividades", "etapas"]}]
    for k in config.TENANTS:
        # Sem credencial a ponta existe mas nao le - dizer isso aqui evita o vinculo
        # que roda, devolve zero linha e parece "nada divergiu".
        #
        # 'pronta' checava SO o token pre-definido, e por isso respondia "sem token"
        # para toda ponta deste projeto: nenhuma usa token fixo, todas entram por
        # usuario e senha (NexttClient.ensure_auth). A tela de pontes, ao nascer em
        # 2026-09-02, passou a exibir esse engano como "sem credencial - a rodada
        # voltaria parcial" nas quatro pontes, o que mandaria configurar o que ja
        # estava configurado.
        pid = "nextt:%s" % k
        tem_token = bool(config.token(k))
        tem_login = bool(config.user(k) and config.password(k))
        if tem_token:
            nota = "token fixo no config/.env"
        elif tem_login:
            nota = "entra por usuario e senha (login a cada sessao)"
        else:
            nota = ("sem credencial: defina NEXTT_TOKEN_%s, ou NEXTT_USER_%s e "
                    "NEXTT_PASS_%s, no config/.env" % (k.upper(), k.upper(), k.upper()))
        # 'escreve' era False fixo, mesmo para a unica ponta que aceita escrita.
        # Quem le a tela precisa ver ONDE a ordem pode ser gravada - e' a guarda
        # que sustenta todo o resto (PONTAS_QUE_ACEITAM_ESCRITA).
        escreve = pid in PONTAS_QUE_ACEITAM_ESCRITA
        if escreve:
            nota += " - ESCRITA LIBERADA nesta ponta"
        out.append({"id": pid, "tipo": "nextt", "escreve": escreve,
                    "entidades": ["processos", "clientes"],
                    "pronta": tem_token or tem_login,
                    "nota": nota})
    return out

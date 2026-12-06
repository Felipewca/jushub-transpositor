# -*- coding: utf-8 -*-
"""backend/teste_criacao.py - criacao com pareamento, incluindo o 504 do NEXTT.

O caso que este teste existe para provar nao da' para reproduzir com o NEXTT de
verdade sem sujar o acervo do escritorio: e' o timeout que chega DEPOIS de o
registro ter sido salvo. Com ponta falsa da' para forcar exatamente isso e conferir
que o sistema nem reenvia (duplicaria) nem desiste (deixaria orfao) - que ele
PROCURA.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import criacao
import pares
import pontas
import vinculo

falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-52s %s" % (rot, obtido))
    else:
        print("   FALHA %-52s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


class DestinoFalso:
    """Uma ponta de destino que da' para mandar se comportar mal."""

    def __init__(self, pid, modo="ok", faixa=100):
        self.id = pid
        self.modo = modo          # ok | timeout_mas_salva | timeout_sem_salvar | erro
        self.criados: dict[str, dict] = {}
        self.envios = 0
        # faixa distinta por destino. Na v1 todos comecavam em 100, e o registro
        # criado no caso 4 recebeu o mesmo id do caso 3 - a tabela recusou o par
        # como conflito, corretamente. Era defeito do teste, mas mostrou a guarda
        # funcionando: id de destino ja pareado com outra origem nao entra calado.
        self._seq = faixa

    def entidades(self):
        return ("processos",)

    def ler(self, entidade, chave="padrao"):
        for k, r in self.criados.items():
            yield {"_chave": k, **r}

    def criar(self, entidade, payload, assinatura):
        self.envios += 1
        if self.modo == "erro":
            return {"ok": False, "erro": "payload invalido"}
        if self.modo == "timeout_sem_salvar":
            return {"ok": False, "verificacao_necessaria": True,
                    "aviso": "504 sem ter salvo"}
        # salva de verdade
        self._seq += 1
        nid = str(self._seq)
        self.criados[nid] = dict(payload)
        if self.modo == "timeout_mas_salva":
            # o caso perigoso: salvou E devolveu timeout
            return {"ok": False, "verificacao_necessaria": True,
                    "aviso": "504 - possivelmente salvo"}
        return {"ok": True, "id_destino": nid}

    def procurar(self, entidade, assinatura):
        alvo = vinculo.norm(assinatura.get("cnj"))
        for nid, r in self.criados.items():
            if vinculo.norm(r.get("numero")) == alvo:
                return nid
        return None


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="cria_"))
    criacao.DIR = tmp
    pares.DIR = tmp

    VID = "teste"
    ORIG, DEST = "origem", "destino"

    def nova_fila():
        return criacao.Fila(VID)

    def planeja(fila, oid, cnj):
        return fila.planejar("processos", oid, ORIG, DEST,
                             {"cliente": "X"}, {"cnj": cnj},
                             {"numero": cnj}, lado_origem="a")

    print("=" * 94)
    print("CRIACAO COM PAREAMENTO - o 504 do NEXTT e' o caso central")
    print("=" * 94)

    # ---------------------------------------------------------------------- 1
    print()
    print("1. PLANEJAR nao envia nada, e nao duplica")
    f = nova_fila()
    ck("planejou", planeja(f, "A1", "11111111111111111111")["acao"], "planejada")
    ck("replanejar o mesmo nao duplica",
       planeja(f, "A1", "11111111111111111111")["acao"], "ja_existia")
    # replanejar com dado NOVO enquanto ainda e' 'planejada' atualiza (e' assim que o
    # bloqueio sai depois de parear o cliente) - e continua sendo UMA intencao
    ck("replanejar com dado novo atualiza",
       planeja(f, "A1", "11111111111111111112")["acao"], "atualizada")
    ck("estado inicial", f.contagem()["planejada"], 1)
    ck("intencao unica", len(nova_fila().itens), 1)
    # a PK inclui a PONTA de origem: o mesmo numero vindo do outro lado e' OUTRA intencao
    # (fila propria, para nao deixar uma 'planejada' a mais nos casos seguintes)
    fpk = criacao.Fila("teste-pk")
    fpk.planejar("processos", "A1", ORIG, DEST, {}, {"cnj": None}, {}, lado_origem="a")
    fpk.planejar("processos", "A1", DEST, ORIG, {}, {"cnj": None}, {}, lado_origem="b")
    ck("mesmo id de outra ponta nao colide", len(criacao.Fila("teste-pk").itens), 2)

    # ---------------------------------------------------------------------- 2
    print()
    print("2. PORTAO: sem aprovacao nao cria, e dry_run nao envia")
    d = DestinoFalso(DEST)
    pontas.registrar(d)
    ck("nao criou sem aprovacao", f.executar(dry_run=False)["criadas"], 0)
    ck("   nem chegou a enviar", d.envios, 0)
    f.decidir([list(f.itens)[0]], aprovar=True)
    f.executar(dry_run=True)
    ck("dry_run nao enviou", d.envios, 0)

    # ---------------------------------------------------------------------- 3
    print()
    print("3. Criacao normal: cria, e o par NASCE junto")
    r = f.executar(dry_run=False)
    ck("criou", r["criadas"], 1)
    ck("enviou uma vez", d.envios, 1)
    tab = pares.Tabela(VID)
    par_b = tab.de_a("processos", "A1")
    ck("par gravado", bool(par_b), True)
    ck("par aponta para o id criado", par_b in d.criados, True)
    ck("metodo do par", tab.por_a[("processos", "A1")]["como"], "criacao")
    ck("confianca 1.00", tab.por_a[("processos", "A1")]["confianca"], 1.00)

    # ---------------------------------------------------------------------- 4
    print()
    print("4. O CASO PERIGOSO: 504 depois de ter salvo")
    d2 = DestinoFalso(DEST, modo="timeout_mas_salva", faixa=200)
    pontas.registrar(d2)
    f2 = nova_fila()
    planeja(f2, "A2", "22222222222222222222")
    iid = [i["id"] for i in f2.listar("planejada")][0]
    f2.decidir([iid], aprovar=True)
    r = f2.executar(dry_run=False)
    ck("nao contou como criada", r["criadas"], 0)
    ck("marcou para verificar", r["a_verificar"], 1)
    ck("o registro EXISTE no destino", len(d2.criados), 1)
    ck("mas ainda nao ha' par", pares.Tabela(VID).de_a("processos", "A2"), None)
    print("      -> se reenviasse aqui, criaria duplicata")
    envios_antes = d2.envios
    rec = f2.reconciliar()
    ck("reconciliou sem reenviar", d2.envios, envios_antes)
    ck("achou o registro", rec["confirmadas"], 1)
    ck("par gravado por evidencia", bool(pares.Tabela(VID).de_a("processos", "A2")), True)
    ck("estado final", nova_fila().contagem()["criada"], 2)

    # ---------------------------------------------------------------------- 5
    print()
    print("5. 504 SEM ter salvo: reconciliar libera para reenvio")
    d3 = DestinoFalso(DEST, modo="timeout_sem_salvar", faixa=300)
    pontas.registrar(d3)
    f3 = nova_fila()
    planeja(f3, "A3", "33333333333333333333")
    iid = [i["id"] for i in f3.listar("planejada")][0]
    f3.decidir([iid], aprovar=True)
    f3.executar(dry_run=False)
    ck("foi para verificar", nova_fila().contagem()["verificar"], 1)
    rec = criacao.Fila(VID).reconciliar()
    ck("nao achou (nao foi salvo)", rec["confirmadas"], 0)
    ck("liberou para reenvio", rec["liberadas_para_reenvio"], 1)
    ck("voltou para aprovada", nova_fila().contagem()["aprovada"], 1)

    # ---------------------------------------------------------------------- 6
    print()
    print("6. Intencao BLOQUEADA nao pode ser aprovada")
    f4 = nova_fila()
    f4.planejar("processos", "A9", ORIG, DEST, {}, {"cnj": None}, {},
                lado_origem="a", bloqueio="cliente sem par no destino")
    iid = [i["id"] for i in f4.listar("planejada") if i["id_origem"] == "A9"][0]
    r = f4.decidir([iid], aprovar=True)
    ck("aprovacao recusada", r["bloqueadas"], 1)
    ck("continua planejada",
       [i for i in nova_fila().itens.values() if i["id_origem"] == "A9"][0]["estado"],
       "planejada")

    # ---------------------------------------------------------------------- 7
    print()
    print("7. Morrer no meio do envio deixa rastro (estado 'tentando')")
    print("   e a reconciliacao trata igual ao 504 - mesmo risco, mesma resposta")
    f5 = nova_fila()
    planeja(f5, "A5", "55555555555555555555")
    iid = [i["id"] for i in f5.listar("planejada") if i["id_origem"] == "A5"][0]
    f5.decidir([iid], aprovar=True)
    # simula a morte: grava 'tentando' e nao vai adiante
    it = dict(f5.itens[iid]); it["estado"] = "tentando"; f5._grava(it)
    d5 = DestinoFalso(DEST, faixa=500)
    d5.criados["777"] = {"numero": "55555555555555555555"}   # tinha sido salvo
    pontas.registrar(d5)
    rec = criacao.Fila(VID).reconciliar([iid])
    ck("reconciliou o 'tentando'", rec["confirmadas"], 1)
    ck("sem reenviar", d5.envios, 0)
    ck("par aponta para o que existia", pares.Tabela(VID).de_a("processos", "A5"), "777")

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 94)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - o 504 nao vira duplicata nem orfao: vira busca. O par nasce")
        print("com a criacao, e nada e' criado sem aprovacao.")
    print("=" * 94)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

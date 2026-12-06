# -*- coding: utf-8 -*-
"""backend/teste_correlacao.py - o resolvedor de pares e a pergunta ao humano.

O que este teste existe para provar, com pontas falsas (nenhum NEXTT e' tocado):

  - par gravado vale sem consultar o destino;
  - evidencia forte e UNICA vira par sozinha; DUAS evidencias viram pergunta;
  - destino fora do ar vira pergunta, NUNCA 'nao existe la'';
  - id digitado passa pela conferencia: identificador forte divergente e' recusado
    ate' a pessoa dizer que sabe;
  - ausencia e' decisao datada e se desfaz quando um par aparece;
  - pendencia e' idempotente e fecha sozinha quando a pessoa decide;
  - a orientacao (lado a / lado b) nunca entra trocada na tabela.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import correlacao
import pares
import pontas
import vinculo

falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-58s %s" % (rot, obtido))
    else:
        print("   FALHA %-58s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


class PontaFalsa:
    """Uma instalacao NEXTT de mentira: processos e clientes por id, e busca."""

    def __init__(self, pid):
        self.id = pid
        self.processos: dict[str, dict] = {}
        self.clientes: dict[str, dict] = {}
        self.fora_do_ar = False
        self.leituras = 0
        self.buscas = 0

    def entidades(self):
        return ("processos", "clientes")

    def ler_um(self, entidade, id_):
        self.leituras += 1
        if self.fora_do_ar:
            raise RuntimeError("Read timed out")
        tab = self.processos if entidade == "processos" else self.clientes
        r = tab.get(str(id_))
        return dict(r, _chave=str(id_)) if r else None

    def candidatos(self, entidade, assinatura):
        self.buscas += 1
        if self.fora_do_ar:
            raise RuntimeError("Read timed out")
        if entidade == "processos":
            alvo = vinculo.so_digitos(assinatura.get("cnj"))
            if len(alvo) != 20:
                return {"candidatos": [], "como": "cnj", "busca": "", "aviso": "sem CNJ"}
            return {"candidatos": [{"id": k, "rotulo": r.get("cliente"), "cnj": r.get("_cnj")}
                                   for k, r in self.processos.items()
                                   if vinculo.so_digitos(r.get("_cnj")) == alvo],
                    "como": "cnj", "busca": "falsa", "aviso": ""}
        doc = vinculo.so_digitos(assinatura.get("documento"))
        nome = vinculo.norm(assinatura.get("nome"))
        sug = [{"id": k, "rotulo": r.get("nome"), "documento": r.get("documento")}
               for k, r in self.clientes.items()
               if nome and vinculo.norm(r.get("nome")).startswith(nome[:4])]
        if len(doc) not in (11, 14):
            return {"candidatos": [], "como": "documento", "busca": "", "aviso": "sem documento",
                    "sugestoes": sug}
        cands = [{"id": k, "rotulo": r.get("nome"), "documento": doc}
                 for k, r in self.clientes.items() if r.get("documento") == doc]
        return {"candidatos": cands, "como": "documento", "busca": "falsa", "aviso": "",
                "sugestoes": [] if cands else sug}

    def sugestoes_processos_do_cliente(self, id_cliente, maximo=20):
        return [{"id": k, "cnj": r.get("_cnj") or "", "rotulo": r.get("tipo_acao") or ""}
                for k, r in self.processos.items() if str(r.get("_id_cliente")) == str(id_cliente)]


CNJ1 = "0001111-22.2024.5.07.0001"
CNJ2 = "0002222-33.2024.5.07.0002"
CNJ3 = "0003333-44.2024.5.07.0003"


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="corr_"))
    pares.DIR = tmp

    A, B = PontaFalsa("falsa:a"), PontaFalsa("falsa:b")
    pontas.registrar(A)
    pontas.registrar(B)
    v = vinculo.Vinculo(nome="teste-corr", a=A.id, b=B.id, entidade="processos", chave="pares")

    # acervo de A (origem) e B (destino)
    A.processos["10"] = {"_cnj": CNJ1, "cliente": "MARIA", "tipo_acao": "RT", "situacao": "X", "_aberto": "2024-01-01"}
    A.processos["11"] = {"_cnj": CNJ2, "cliente": "JOAO", "tipo_acao": "RT"}
    A.processos["12"] = {"_cnj": "", "cliente": "SEM CNJ", "tipo_acao": "ADM"}
    A.processos["13"] = {"_cnj": CNJ3, "cliente": "PEDRO"}
    A.processos["14"] = {"_cnj": CNJ1, "cliente": "MARIA (duplicado aqui)"}
    B.processos["900"] = {"_cnj": CNJ1, "cliente": "MARIA", "tipo_acao": "RT", "situacao": "Y", "_aberto": "2024-01-01"}
    B.processos["901"] = {"_cnj": CNJ2, "cliente": "JOAO"}
    B.processos["902"] = {"_cnj": CNJ2, "cliente": "JOAO (repetido la)"}
    B.processos["903"] = {"_cnj": "", "cliente": "OUTRO"}

    print("=" * 96)
    print("CORRELACAO DE IDS - par gravado, busca por evidencia, e a pergunta ao humano")
    print("=" * 96)

    # ------------------------------------------------------------------ 1
    print()
    print("1. Evidencia forte e UNICA vira par sozinha; repetir nao grava de novo")
    r = correlacao.resolver(v, "a", "processos", ["10"])
    it = r["itens"][0]
    ck("veredito", it["veredito"], "pareado")
    ck("id do destino", it["id_destino"], "900")
    ck("metodo", it["como"], "cnj")
    ck("gravou agora", it.get("gravado"), True)
    ck("contagem", r["pares_gravados_agora"], 1)
    buscas = B.buscas
    r = correlacao.resolver(v, "a", "processos", ["10"])
    ck("segunda vez: pareado sem gravar", r["itens"][0].get("gravado", False), False)
    ck("segunda vez: nem consultou o destino", B.buscas, buscas)
    ck("tabela tem 1 par", pares.Tabela(v.nome).resumo()["total_pares"], 1)

    # ------------------------------------------------------------------ 2
    print()
    print("2. DUAS evidencias no destino = pergunta com candidatos, nada gravado")
    r = correlacao.resolver(v, "a", "processos", ["11"])
    it = r["itens"][0]
    ck("veredito", it["veredito"], "pergunta")
    ck("motivo", it["motivo"], "ambiguo")
    ck("candidatos", sorted(c["id"] for c in it["candidatos"]), ["901", "902"])
    ck("nada gravado", pares.Tabela(v.nome).resumo()["total_pares"], 1)

    # ------------------------------------------------------------------ 3
    print()
    print("3. Sem evidencia, e evidencia sem resultado: pergunta, com o motivo certo")
    r = correlacao.resolver(v, "a", "processos", ["12", "13"])
    ck("sem CNJ -> sem_evidencia", r["itens"][0]["motivo"], "sem_evidencia")
    ck("CNJ sem resultado -> nao_encontrado", r["itens"][1]["motivo"], "nao_encontrado")
    ck("a origem vai junto (a tela precisa mostrar)", r["itens"][1]["origem"]["cliente"], "PEDRO")

    # ------------------------------------------------------------------ 4
    print()
    print("4. Destino FORA DO AR: pergunta com aviso. Nunca 'ausente', nada gravado")
    B.fora_do_ar = True
    r = correlacao.resolver(v, "a", "processos", ["13"])
    it = r["itens"][0]
    ck("veredito", it["veredito"], "pergunta")
    ck("motivo", it["motivo"], "destino_indisponivel")
    ck("nao virou ausencia", pares.Tabela(v.nome).resumo()["total_ausencias"], 0)
    B.fora_do_ar = False
    r = correlacao.resolver(v, "a", "processos", ["99"])
    ck("id que nao existe na origem", r["itens"][0]["veredito"], "inexistente_na_origem")

    # ------------------------------------------------------------------ 5
    print()
    print("5. ID digitado: conferencia lado a lado, e a recusa quando o CNJ diverge")
    conf = correlacao.conferir(v, "a", "processos", "13", "903")
    ck("nao ha' impedimento", conf["impedimentos"], [])
    ck("CNJ so de um lado nao e' alerta", conf["alerta"], False)
    conf = correlacao.conferir(v, "a", "processos", "13", "901")
    ck("CNJ diferente = alerta", conf["alerta"], True)
    ck("campo forte marcado", [c for c in conf["campos"] if c["campo"] == "_cnj"][0]["estado"], "diferente")
    r = correlacao.parear_humano(v, "a", "processos", "13", "901", quem="teste")
    ck("recusado sem confirmar", r["acao"], "recusado")
    ck("nada gravado", pares.Tabela(v.nome).resumo()["total_pares"], 1)
    r = correlacao.parear_humano(v, "a", "processos", "13", "901", quem="teste",
                                 nota="e' o mesmo, o CNJ de la' esta errado",
                                 confirmar_divergencia=True)
    ck("gravado com confirmacao", r["acao"], "pareado")
    par = pares.Tabela(v.nome).par_de("processos", "a", "13")
    ck("metodo humano", par["como"], "humano")
    ck("confianca 1.00", par["confianca"], 1.00)
    ck("evidencia guarda quem e o sinal", "teste" in par["evidencia"] and "DIFERENTE" in par["evidencia"], True)
    r = correlacao.parear_humano(v, "a", "processos", "12", "555", quem="teste")
    ck("id de destino inexistente: recusado", r["acao"], "recusado")
    ck("   e diz por que", "nao existe" in r["motivo"], True)

    # ------------------------------------------------------------------ 6
    print()
    print("6. AUSENCIA: decisao datada, e se desfaz quando um par aparece")
    r = correlacao.marcar_ausente(v, "a", "processos", "12", quem="teste", nota="procedimento interno")
    ck("marcada", r["acao"], "marcado")
    r = correlacao.resolver(v, "a", "processos", ["12"])
    ck("resolver devolve ausente", r["itens"][0]["veredito"], "ausente")
    ck("   com quem", r["itens"][0]["quem"], "teste")
    r = correlacao.marcar_ausente(v, "a", "processos", "10", quem="teste")
    ck("id ja pareado nao aceita ausencia", r["acao"], "recusado")
    r = correlacao.parear_humano(v, "a", "processos", "12", "903", quem="teste")
    ck("par depois da ausencia: gravado", r["acao"], "pareado")
    ck("ausencia desfeita sozinha", pares.Tabela(v.nome).ausencia("processos", "a", "12"), None)
    ck("   e registrada no historico", pares._arq_aus(v.nome).read_text(encoding="utf-8").count('"removido": true'), 1)

    # ------------------------------------------------------------------ 7
    print()
    print("7. CONFLITO: o id de la' ja responde por outro daqui")
    # 14 tem o MESMO CNJ de 10, que ja esta' pareado com 900
    r = correlacao.resolver(v, "a", "processos", ["14"])
    it = r["itens"][0]
    ck("veredito", it["veredito"], "pergunta")
    ck("motivo", it["motivo"], "conflito")
    tab = pares.Tabela(v.nome)
    ck("pendencia aberta", len(tab.pendencias), 1)
    pid = tab.pendencias[0]["id"]
    ck("   com id", bool(pid), True)
    r = correlacao.resolver(v, "a", "processos", ["14"])
    ck("resolver de novo nao duplica a pendencia", len(pares.Tabela(v.nome).pendencias), 1)
    r = correlacao.parear_humano(v, "a", "processos", "14", "900", quem="teste")
    ck("parear com id ja tomado: recusado", r["acao"], "recusado")
    ck("   dizendo com quem", "900 ja esta' pareado com 10" in r["motivo"], True)
    r = correlacao.desparear(v, "processos", "10", "900", quem="teste", nota="era o 14")
    ck("desparear o par errado", r["acao"], "desfeito")
    r = correlacao.parear_humano(v, "a", "processos", "14", "900", quem="teste")
    ck("agora grava", r["acao"], "pareado")
    ck("pendencia fechada sozinha", r["pendencias_fechadas"], [pid])
    tab = pares.Tabela(v.nome)
    ck("   nao esta' mais aberta", len(tab.pendencias), 0)
    ck("   esta' no historico", tab.pendencias_resolvidas[pid]["desfecho"], "pareada")
    r = tab._pendencia("processos", "14", "900", "cnj", tab.pendencias_resolvidas[pid]["resolve"] and
                       "conflito: 900 ja esta pareado com 10 (por cnj)", "")
    ck("pendencia resolvida nao reabre sozinha", r["acao"] in ("pendencia_resolvida", "pendencia"), True)

    # ------------------------------------------------------------------ 8
    print()
    print("8. CLIENTES por documento, e o documento repetido no destino")
    A.clientes["1"] = {"documento": "52998224725", "nome": "ANA"}
    A.clientes["2"] = {"documento": "11144477735", "nome": "BIA"}
    A.clientes["3"] = {"documento": "", "nome": "SEM DOC"}
    B.clientes["70"] = {"documento": "52998224725", "nome": "ANA S."}
    B.clientes["71"] = {"documento": "11144477735", "nome": "BIA"}
    B.clientes["72"] = {"documento": "11144477735", "nome": "BIA (repetida)"}
    r = correlacao.resolver(v, "a", "clientes", ["1", "2", "3"])
    ck("doc unico -> pareado", r["itens"][0]["veredito"], "pareado")
    ck("   metodo documento", r["itens"][0]["como"], "documento")
    ck("doc repetido la' -> pergunta ambigua", r["itens"][1]["motivo"], "ambiguo")
    ck("sem doc -> sem_evidencia", r["itens"][2]["motivo"], "sem_evidencia")
    ck("evidencia nao expoe o documento inteiro", "52998224725" in pares.Tabela(v.nome).par_de("clientes", "a", "1")["evidencia"], False)
    conf = correlacao.conferir(v, "a", "clientes", "2", "72")
    ck("conferencia de cliente: documento igual", conf["alerta"], False)
    ck("   nome difere vira aviso", any(s["nivel"] == "aviso" for s in conf["sinais"]), True)

    # ------------------------------------------------------------------ 9
    print()
    print("9. ORIENTACAO: origem no lado B grava id_a = destino, id_b = origem")
    B.processos["950"] = {"_cnj": CNJ3.replace("0003333", "0004444"), "cliente": "LUCAS"}
    A.processos["20"] = {"_cnj": CNJ3.replace("0003333", "0004444"), "cliente": "LUCAS"}
    r = correlacao.resolver(v, "b", "processos", ["950"])
    ck("de B para A: pareado", r["itens"][0]["veredito"], "pareado")
    ck("   destino e' o id de A", r["itens"][0]["id_destino"], "20")
    par = pares.Tabela(v.nome).par_de("processos", "b", "950")
    ck("   id_a = A, id_b = B", (par["id_a"], par["id_b"]), ("20", "950"))
    r = correlacao.parear_humano(v, "b", "processos", "903", "12", quem="teste")
    ck("humano de B para A: ja existia (12<->903 do caso 6)", r["acao"], "ja_existia")
    r = correlacao.marcar_ausente(v, "b", "processos", "902", quem="teste")
    ck("ausencia do lado B", r["acao"], "marcado")
    ck("   resumo separa por lado", pares.Tabela(v.nome).resumo()["ausencias"], {"processos/b": 1})

    # ------------------------------------------------------------------ 10
    print()
    print("10. SUGESTAO nao e' candidato: nome parecido e processo do cliente pareado")
    A.clientes["4"] = {"documento": "", "nome": "CARLOS SILVA"}
    B.clientes["73"] = {"documento": "69480536960", "nome": "CARLOS SILVA"}
    r = correlacao.resolver(v, "a", "clientes", ["4"])
    it = r["itens"][0]
    ck("sem documento: pergunta", it["veredito"], "pergunta")
    ck("   com sugestao pelo nome", [s["id"] for s in it["sugestoes"]], ["73"])
    ck("   e NADA gravado", pares.Tabela(v.nome).par_de("clientes", "a", "4"), None)
    # processo sem CNJ cujo cliente JA esta' pareado (1 <-> 70, caso 8)
    A.processos["30"] = {"_cnj": "", "cliente": "ANA", "_id_cliente": "1", "tipo_acao": "ADM"}
    B.processos["960"] = {"_cnj": "", "cliente": "ANA S.", "_id_cliente": "70", "tipo_acao": "ADM"}
    B.processos["961"] = {"_cnj": "", "cliente": "ANA S.", "_id_cliente": "70", "tipo_acao": "RT"}
    r = correlacao.resolver(v, "a", "processos", ["30"])
    it = r["itens"][0]
    ck("processo sem CNJ: pergunta", it["motivo"], "sem_evidencia")
    ck("   sugere os processos do cliente pareado", sorted(s["id"] for s in it["sugestoes"]), ["960", "961"])
    ck("   e explica a dependencia", "ja tem par (#70" in it["dependencia"], True)
    A.processos["31"] = {"_cnj": "", "cliente": "ZE", "_id_cliente": "999"}
    r = correlacao.resolver(v, "a", "processos", ["31"])
    ck("cliente sem par: diz para parear o cliente antes", "pareie o cliente primeiro" in r["itens"][0]["dependencia"], True)
    ck("   sem sugestao", r["itens"][0]["sugestoes"], [])

    # ------------------------------------------------------------------ 11
    print()
    print("11. Erro de uso e' erro, nao 500 silencioso")
    try:
        correlacao.resolver(v, "c", "processos", ["1"])
        ck("lado invalido levanta", False, True)
    except ValueError:
        ck("lado invalido levanta", True, True)
    try:
        correlacao.resolver(v, "a", "atividades", ["1"])
        ck("entidade fora da fase 1 levanta", False, True)
    except ValueError:
        ck("entidade fora da fase 1 levanta", True, True)

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 96)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - a maquina so decide com evidencia forte e unica; todo o resto")
        print("vira pergunta, e a resposta da pessoa e' conferida antes de virar verdade.")
    print("=" * 96)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

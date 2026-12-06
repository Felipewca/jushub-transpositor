# -*- coding: utf-8 -*-
"""backend/teste_transposicao_ids.py - o plano por ids apontados, com vocabulario por id.

O que este teste prova, com pontas e catalogos FALSOS (nenhum NEXTT e' tocado):

  - id ja pareado nao vira intencao ('ja existe la'');
  - vocabulario: exato casa sozinho e fica GRAVADO; sem correspondencia vira
    pendencia com sugestoes (mapa textual invertido primeiro); decidir + replanejar
    tira o bloqueio; obrigatoria nao aceita 'em branco';
  - cliente sem par bloqueia; parear + replanejar libera; adversa sem par so avisa;
  - o payload sai no formato do PUT com os ids do DESTINO;
  - replanejar atualiza a mesma intencao (nao duplica) e nao toca a aprovada;
  - catalogo indisponivel vira pendencia, nunca chute.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import catalogo
import config
import correlacao
import criacao
import depara_ids
import pares
import pontas
import transposicao
import vinculo

falhas = []


def ck(rot, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-60s %s" % (rot, str(obtido)[:60]))
    else:
        print("   FALHA %-60s obtido=%s esperado=%s" % (rot, obtido, esperado))
        falhas.append(rot)


class PontaFalsa:
    def __init__(self, pid):
        self.id = pid
        self.detalhes: dict[str, dict] = {}

    def entidades(self):
        return ("processos", "clientes", "partes_adversas")

    def ler_completo(self, entidade, id_):
        if entidade != "processos":
            raise ValueError("so processos no teste")
        return self.detalhes.get(str(id_))

    # o plano passa pelo resolvedor da fase 1 antes de planejar: precisa de ler_um
    # e candidatos (por CNJ), como a ponta NEXTT de verdade
    def ler_um(self, entidade, id_):
        o = self.ler_completo(entidade, id_)
        if o is None:
            return None
        p = o["processo"]
        return {"_chave": str(id_), "_cnj": p.get("numero"), "cliente": (o["clientes"] or [{}])[0].get("descricaoPessoa"),
                "_id_cliente": (o["clientes"] or [{}])[0].get("id")}

    def candidatos(self, entidade, assinatura):
        alvo = vinculo.so_digitos(assinatura.get("cnj"))
        if len(alvo) != 20:
            return {"candidatos": [], "como": "cnj", "busca": "", "aviso": "sem CNJ"}
        return {"candidatos": [{"id": k, "rotulo": "", "cnj": o["processo"].get("numero")}
                               for k, o in self.detalhes.items()
                               if vinculo.so_digitos(o["processo"].get("numero")) == alvo],
                "como": "cnj", "busca": "falsa", "aviso": ""}


# catalogos falsos por (tenant, dimensao). O 'carregar' de verdade le o NEXTT.
CATALOGOS: dict = {}
_carregar_real = catalogo.carregar


def _carregar_falso(tenant, dim, forcar=False):
    key = (tenant, dim)
    if key in CATALOGOS and CATALOGOS[key] == "ERRO":
        return {"itens": [], "erro": "Read timed out", "aviso": "", "n": 0}
    return {"itens": [{"id": str(i), "text": t} for i, t in CATALOGOS.get(key, [])],
            "erro": "", "aviso": "", "n": len(CATALOGOS.get(key, []))}


def _consultar_falso(tenant, dim, termo):
    """A busca ao vivo, falsa: por trecho, como o Select2 do NEXTT."""
    if CATALOGOS.get((tenant, dim)) == "ERRO":
        raise RuntimeError("catalogo de '%s' em %s indisponivel: Read timed out" % (dim, tenant))
    qn = vinculo.norm(termo)
    return [x for x in _carregar_falso(tenant, dim)["itens"] if qn in vinculo.norm(x["text"])]


def detalhe(cnj, cliente_id, cliente_nome, adversa_id=None, adversa_nome=None, **kw):
    p = {"id": 1, "numero": cnj, "aberto": "2024-03-01T00:00:00", "valorCausa": 1500,
         "descricaoTipoAcao": kw.get("tipo", "RECLAMAÇÃO TRABALHISTA INDIVIDUAL / D. DO TRABALHO"),
         "descricaoSituacao": kw.get("sit", "EM MESA JUDICIAL"),
         "descricaoUnidade": "MATRIZ SOBRAL",
         # como no NEXTT real: a etapa e' o ID da fase, sem descricao no detalhe
         "processoFaseProcessual": kw.get("fase_id", 7),
         "descricaoProcessoComarca": kw.get("comarca", "FORTALEZA/CE"),
         "descricaoProcessoVara": "", "descricaoProcessoTribunal": "", "descricaoProcessoLocal": "",
         "observacoesProcesso": "<p>obs</p>"}
    o = {"processo": p,
         "clientes": [{"id": cliente_id, "descricaoPessoa": cliente_nome,
                       "descricaoProcessoQualificacaoPartes": kw.get("qual", "RECLAMANTE")}],
         "partesContrarias": ([{"id": adversa_id, "descricaoPessoa": adversa_nome,
                                "descricaoProcessoQualificacaoPartes": "RECLAMADO(A)"}]
                              if adversa_id else []),
         "advogados": [{"razaoSocial": "FRANCISCO RANULFO MAGALHÃES RODRIGUES JUNIOR"}],
         "colaborador": [{"razaoSocial": "SEEACONCE"}], "unidades": []}
    return o


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="plano_"))
    pares.DIR = tmp
    criacao.DIR = tmp
    catalogo.DIR = tmp
    catalogo.carregar = _carregar_falso
    catalogo.consultar = _consultar_falso
    depara_ids.catalogo = catalogo
    real_cfg = config.CONFIG_DIR
    config.CONFIG_DIR = tmp           # depara_ids grava as decisoes em config/
    depara_ids._PENDENTES_DIR = tmp
    # o mapa textual REAL (sindicato -> rrodrigues) e' a fonte das sugestoes 'mapa'
    shutil.copy(real_cfg / "vocabulario_map.json", tmp / "vocabulario_map.json")

    # A = rrodrigues (origem), B = seeaconce (destino) - como a rota real
    A, B = PontaFalsa("nextt:rrodrigues"), PontaFalsa("nextt:seeaconce")
    pontas.registrar(A)
    pontas.registrar(B)
    v = vinculo.Vinculo(nome="teste-plano", a=B.id, b=A.id, entidade="processos", chave="pares")
    LADO = "b"   # origem = A (rrodrigues), como na ponte real seeaconce-x-rrodrigues

    # catalogo do destino (seeaconce)
    CATALOGOS[("seeaconce", "tipo_acao")] = [(11, "TRABALHISTA RECLAMANTE"), (12, "CÍVEL")]
    CATALOGOS[("seeaconce", "situacao")] = [(21, "EM MESA"), (22, "ARQUIVO DEFINITIVO")]
    CATALOGOS[("seeaconce", "unidade")] = [(31, "SEDE FORTALEZA"), (32, "SUBSEDE SOBRAL")]
    CATALOGOS[("seeaconce", "etapa")] = [(41, "INICIAL"), (42, "SENTENÇA")]
    CATALOGOS[("seeaconce", "qualificacao")] = [(51, "ATIVO"), (52, "PASSIVO"), (53, "RECLAMANTE")]
    CATALOGOS[("seeaconce", "comarca")] = [(61, "CE - FORTALEZA")]
    for d in ("vara", "tribunal", "local_fisico", "colaborador", "advogado"):
        CATALOGOS[("seeaconce", d)] = []
    # catalogo da ORIGEM: e' por ele que o id da etapa vira texto
    CATALOGOS[("rrodrigues", "etapa")] = [(7, "Inicial"), (8, "SENTENÇA")]

    print("=" * 100)
    print("PLANO POR IDS - vocabulario por id, bloqueios por extenso, nada criado")
    print("=" * 100)

    # ---------------------------------------------------------------- 1
    print()
    print("1. Vocabulario: exato casa sozinho e fica gravado; o resto vira pendencia com sugestao")
    t = depara_ids.traduzir("rrodrigues", "seeaconce", "etapa", "Inicial", id_origem="x")
    ck("exato (caixa diferente) casa", (t["id"], t["como"], t["pendente"]), ("41", "exato", False))
    t2 = depara_ids.traduzir("rrodrigues", "seeaconce", "etapa", "INICIAL")
    ck("segunda vez vem da decisao gravada", (t2["id"], t2["como"]), ("41", "exato"))
    t = depara_ids.traduzir("rrodrigues", "seeaconce", "situacao", "EM MESA JUDICIAL", id_origem="x")
    ck("sem exato: pendente", t["pendente"], True)
    ck("   sugestao 'EM MESA' parecida vem", any(s["text"] == "EM MESA" for s in t["sugestoes"]), True)
    t = depara_ids.traduzir("rrodrigues", "seeaconce", "tipo_acao",
                            "RECLAMAÇÃO TRABALHISTA INDIVIDUAL / D. DO TRABALHO", id_origem="x")
    ck("mapa textual INVERTIDO sugere 'TRABALHISTA RECLAMANTE' primeiro",
       (t["sugestoes"][0]["text"], t["sugestoes"][0]["fonte"]) if t["sugestoes"] else None,
       ("TRABALHISTA RECLAMANTE", "mapa"))
    ck("pendencias registradas", depara_ids.resumo(depara_ids.rota("rrodrigues", "seeaconce"))["pendentes"], 2)
    try:
        depara_ids.decidir(depara_ids.rota("rrodrigues", "seeaconce"), "situacao", "EM MESA JUDICIAL", "em_branco")
        ck("obrigatoria nao aceita em branco", False, True)
    except ValueError:
        ck("obrigatoria nao aceita em branco", True, True)

    # ---------------------------------------------------------------- 2
    print()
    print("2. Plano: cliente sem par e vocabulario pendente BLOQUEIAM; adversa sem par so avisa")
    A.detalhes["100"] = detalhe("0001111-22.2024.5.07.0001", 900, "MARIA", 800, "EMPRESA X")
    r = transposicao.planejar_ids(v, LADO, ["100"])
    it = r["itens"][0]
    ck("acao", it["acao"], "bloqueada")
    ck("bloqueio: cliente sem par", any("cliente #900" in b for b in it["bloqueios"]), True)
    ck("bloqueio: tipo de acao pendente", any("tipo de acao" in b for b in it["bloqueios"]), True)
    ck("bloqueio: situacao pendente", any("situacao" in b for b in it["bloqueios"]), True)
    ck("bloqueio: unidade pendente", any("unidade" in b for b in it["bloqueios"]), True)
    ck("etapa NAO bloqueia (id 7 -> 'Inicial' na origem -> exato 'INICIAL' la)", any("etapa" in b for b in it["bloqueios"]), False)
    ck("aviso: adversa sem par", any("parte adversa #800" in a for a in it["avisos"]), True)
    ck("aviso: comarca (opcional) pendente", any("comarca" in a for a in it["avisos"]), True)
    obrig = [e["dimensao"] for e in r["vocabulario_pendente"] if e["obrigatoria"]]
    opc = [e["dimensao"] for e in r["vocabulario_pendente"] if not e["obrigatoria"]]
    ck("agregado: obrigatorias pendentes (inclui a qualificacao da adversa)",
       sorted(obrig), ["qualificacao", "situacao", "tipo_acao", "unidade"])
    ck("agregado: obrigatorias vem antes das opcionais",
       [e["obrigatoria"] for e in r["vocabulario_pendente"]], [True] * len(obrig) + [False] * len(opc))
    ck("agregado: opcionais pendentes", sorted(opc), ["advogado", "colaborador", "comarca"])
    ck("agregado: clientes sem par", [c["id"] for c in r["clientes_sem_par"]], ["900"])
    ck("agregado: adversas sem par", [c["id"] for c in r["adversas_sem_par"]], ["800"])
    ck("fila: 1 planejada", r["fila"]["planejada"], 1)
    pay = criacao.Fila(v.nome).listar()[0]["payload"]
    ck("payload: etapa ja com id do destino", pay["processoFaseProcessual"], "41")
    ck("payload: tipoAcao pendente = None", pay["tipoAcao"], None)
    ck("payload: cliente sem par nao entra na lista", pay["listaClienteQualificacao"], [])
    ck("payload: marca de origem", "[transposicao] origem: nextt:rrodrigues#100" in pay["observacoesProcesso"], True)

    # ---------------------------------------------------------------- 3
    print()
    print("3. Decidir o vocabulario + parear o cliente + REPLANEJAR = livre (mesma intencao)")
    rota = depara_ids.rota("rrodrigues", "seeaconce")
    depara_ids.decidir(rota, "tipo_acao", "RECLAMAÇÃO TRABALHISTA INDIVIDUAL / D. DO TRABALHO", "mapear", 11, "TRABALHISTA RECLAMANTE", quem="teste")
    depara_ids.decidir(rota, "situacao", "EM MESA JUDICIAL", "mapear", 21, "EM MESA", quem="teste")
    depara_ids.decidir(rota, "unidade", "MATRIZ SOBRAL", "mapear", 31, "SEDE FORTALEZA", quem="teste")
    depara_ids.decidir(rota, "comarca", "FORTALEZA/CE", "em_branco", quem="teste", nota="nao tem la")
    ck("pendencias decididas fecharam; ficam a qualificacao da adversa, colaborador e advogado",
       sorted(p["dimensao"] for p in depara_ids.pendentes(rota)), ["advogado", "colaborador", "qualificacao"])
    tab = pares.Tabela(v.nome)
    tab.parear("clientes", "70", "900", "humano", evidencia="teste")      # id_a = seeaconce, id_b = rrodrigues
    r = transposicao.replanejar(v, LADO)
    it = r["itens"][0]
    ck("replanejar: livre", it["acao"], "livre")
    ck("   mudou (atualizou a intencao)", it["mudou"], True)
    ck("   uma intencao so", len(criacao.Fila(v.nome).itens), 1)
    pay = criacao.Fila(v.nome).listar()[0]["payload"]
    ck("payload: tipoAcao/situacao/unidade com ids do destino",
       (pay["tipoAcao"], pay["situacao"], pay["idUnidade"]), ("11", "21", ["31"]))
    ck("payload: cliente pareado com qualificacao traduzida",
       pay["listaClienteQualificacao"], [{"idPessoa": "70", "idProcessoQualificacaoPartes": "53"}])
    ck("payload: comarca em branco por decisao", pay["processoComarca"], None)
    ck("payload: adversa sem par fica fora", pay["listaParteAdversaQualificacao"], [])
    ck("aviso da adversa continua", any("parte adversa" in a for a in it["avisos"]), True)
    asg = criacao.Fila(v.nome).listar()[0]["assinatura"]
    ck("assinatura: cnj + cliente do destino", (asg["cnj"], asg["id_cliente_destino"]), ("0001111-22.2024.5.07.0001", "70"))

    # ---------------------------------------------------------------- 4
    print()
    print("4. Ja pareado nao vira intencao; sem CNJ e sem cliente pareado bloqueia pela assinatura")
    tab.parear("processos", "5", "101", "cnj", evidencia="teste")
    A.detalhes["101"] = detalhe("0009999-22.2024.5.07.0001", 901, "JOAO")
    A.detalhes["102"] = detalhe("", 902, "SEM NADA")
    r = transposicao.planejar_ids(v, LADO, ["101", "102", "404"])
    ck("101 ja existe la", (r["itens"][0]["acao"], r["itens"][0]["id_destino"]), ("ja_existe", "5"))
    ck("102 bloqueada pela assinatura", any("sem CNJ e sem cliente pareado" in b for b in r["itens"][1]["bloqueios"]), True)
    ck("404 inexistente = erro dito", r["itens"][2]["acao"], "erro")
    ck("contagem", (r["contagem"]["ja_existe"], r["contagem"]["bloqueada"], r["contagem"]["erro"]), (1, 1, 1))

    # ---------------------------------------------------------------- 4b
    print()
    print("4b. Existe la' SEM par (mesmo CNJ): o plano NAO planeja duplicata - pareia e diz 'ja existe'")
    A.detalhes["103"] = detalhe("0007777-22.2024.5.07.0001", 903, "ANA")
    B.detalhes["77"] = detalhe("0007777-22.2024.5.07.0001", 9903, "ANA")
    r = transposicao.planejar_ids(v, LADO, ["103"])
    ck("103 -> ja existe la, par gravado agora", (r["itens"][0]["acao"], r["itens"][0]["id_destino"], r["itens"][0]["novo_par"]), ("ja_existe", "77", True))
    ck("   nenhuma intencao criada para 103", any(i["id_origem"] == "103" for i in criacao.Fila(v.nome).listar()), False)
    B.detalhes["78"] = detalhe("0006666-22.2024.5.07.0001", 9904, "BIA")
    B.detalhes["79"] = detalhe("0006666-22.2024.5.07.0001", 9905, "BIA (repetida)")
    A.detalhes["104"] = detalhe("0006666-22.2024.5.07.0001", 904, "BIA")
    r = transposicao.planejar_ids(v, LADO, ["104"])
    ck("CNJ repetido la' -> bloqueada mandando ao cartao 4", any("cartao 4" in b for b in r["itens"][0]["bloqueios"]), True)

    # ---------------------------------------------------------------- 5
    print()
    print("5. Intencao aprovada nao e' tocada pelo replanejar; catalogo indisponivel vira pendencia")
    f = criacao.Fila(v.nome)
    iid = [i["id"] for i in f.listar("planejada") if i["id_origem"] == "100"][0]
    ck("aprovar a livre", f.decidir([iid], aprovar=True)["mexidas"], 1)
    r = transposicao.planejar_ids(v, LADO, ["100"])
    ck("replanejar a aprovada: nao mexe", r["itens"][0]["acao"], "aprovada")
    CATALOGOS[("seeaconce", "vara")] = "ERRO"
    t = depara_ids.traduzir("rrodrigues", "seeaconce", "vara", "10ª VARA DO TRABALHO", id_origem="y")
    ck("catalogo fora do ar: pendente com aviso", (t["pendente"], "indisponivel" in t.get("aviso", "")), (True, True))
    ck("   e nao chutou", t["id"], None)
    lp = transposicao.listar_plano(v, LADO)
    ck("listar_plano: contagem por estado", lp["contagem"], {"aprovada": 1, "planejada": 2})
    ck("listar_plano: so as deste sentido", sorted(i["id_origem"] for i in lp["itens"]), ["100", "102", "104"])

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 100)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for x in falhas:
            print("   - %s" % x)
    else:
        print("APROVADO - o plano nasce com os ids do destino onde ha' correspondencia, diz por")
        print("extenso o que falta, e nao cria nada.")
    print("=" * 100)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

# -*- coding: utf-8 -*-
"""backend/teste_vinculo.py - o motor de comparacao contra casos construidos.

Por que ponta FALSA e nao as pontas reais: para provar que o motor sabe distinguir
"mexeu aqui" de "mexeu la'" e' preciso CONTROLAR o que mudou de cada lado. Com dados
reais nao se sabe o gabarito - e perguntar ao motor se ele acha que acertou e' a
heuristica circular do CLAUDE.md 0.3 com outro nome.

Cada caso e' uma situacao que vai acontecer no acervo do escritorio.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

import vinculo
import vinculo_fila


class PontaFalsa:
    def __init__(self, pid, registros):
        self.id = pid
        self._regs = registros
        self.escritas = []

    def entidades(self):
        return ("processos",)

    def ler(self, entidade):
        for r in self._regs:
            yield dict(r)

    def escrever(self, entidade, chave, campos):
        self.escritas.append((chave, dict(campos)))
        for r in self._regs:
            if r["_chave"] == chave:
                r.update(campos)
        return {"ok": True}


class PontaQuebrada(PontaFalsa):
    def escrever(self, entidade, chave, campos):
        raise RuntimeError("504 gateway timeout")


def _mapa(regs):
    return {r["_chave"]: dict(r) for r in regs}


falhas = []


def checar(rotulo, obtido, esperado):
    if obtido == esperado:
        print("   ok    %-48s %s" % (rotulo, obtido))
    else:
        print("   FALHA %-48s obtido=%s esperado=%s" % (rotulo, obtido, esperado))
        falhas.append("%s: %s != %s" % (rotulo, obtido, esperado))


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="vinc_"))
    vinculo.DIR = tmp
    vinculo_fila.DIR = tmp

    v = vinculo.Vinculo(nome="teste", a="A", b="B", entidade="processos")

    print("=" * 92)
    print("MOTOR DE COMPARACAO - cada caso e' uma situacao que vai acontecer no acervo")
    print("=" * 92)

    a = [{"_chave": "1", "fase": "execucao", "cliente": "MARIA"}]
    b = [{"_chave": "1", "fase": "conhecimento", "cliente": "MARIA"}]

    # ------------------------------------------------------------------- 1
    print()
    print("1. PRIMEIRA VEZ: divergem, e nao ha' como saber quem mexeu")
    d = vinculo.comparar(v, _mapa(a), _mapa(b), {})
    checar("categoria", d["1"]["categoria"], "divergente_primeira_vez")
    checar("quem", d["1"]["campos"]["fase"]["quem"], "primeira_vez")

    # ------------------------------------------------------------------- 2
    print()
    print("2. COM MEMORIA: os dois estavam iguais, e A saiu")
    mem = {"1": {"a": {"fase": "conhecimento", "cliente": "MARIA"},
                 "b": {"fase": "conhecimento", "cliente": "MARIA"}}}
    d = vinculo.comparar(v, _mapa(a), _mapa(b), mem)
    checar("A se mexeu -> mudou_em_a", d["1"]["categoria"], "mudou_em_a")
    invertida = {"1": {"a": mem["1"]["b"], "b": mem["1"]["a"]}}
    d2 = vinculo.comparar(v, _mapa(b), _mapa(a), invertida)
    checar("invertendo as pontas -> mudou_em_b", d2["1"]["categoria"], "mudou_em_b")

    # ------------------------------------------------------------------- 3
    print()
    print("3. OS DOIS se mexeram no MESMO campo: conflito")
    a3 = [{"_chave": "1", "fase": "execucao", "cliente": "MARIA"}]
    b3 = [{"_chave": "1", "fase": "arquivado", "cliente": "MARIA"}]
    d = vinculo.comparar(v, _mapa(a3), _mapa(b3), mem)
    checar("categoria", d["1"]["categoria"], "conflito")
    checar("quem", d["1"]["campos"]["fase"]["quem"], "ambos")

    # ------------------------------------------------------------------- 4
    print()
    print("4. Cada lado mexeu num campo DIFERENTE: nao e' conflito")
    a4 = [{"_chave": "1", "fase": "execucao", "cliente": "MARIA"}]
    b4 = [{"_chave": "1", "fase": "conhecimento", "cliente": "MARIA SILVA"}]
    d = vinculo.comparar(v, _mapa(a4), _mapa(b4), mem)
    checar("categoria", d["1"]["categoria"], "mudou_em_ambos_sem_colisao")

    # ------------------------------------------------------------------- 5
    print()
    print("5. DIVERGENTE PARADO: divergem ha' tempo e ninguem mexeu")
    parada = {"1": {"a": {"fase": "execucao", "cliente": "MARIA"},
                    "b": {"fase": "conhecimento", "cliente": "MARIA"}}}
    d = vinculo.comparar(v, _mapa(a), _mapa(b), parada)
    checar("categoria", d["1"]["categoria"], "divergente_parado")
    checar("quem", d["1"]["campos"]["fase"]["quem"], "parado")
    checar("continua sendo relatado (nao sumiu com a memoria)",
           d["1"]["campos"]["fase"]["a"], "execucao")

    # ------------------------------------------------------------------- 6
    print()
    print("6. RUIDO DE FORMATO nao e' mudanca")
    pares = [("Fortaleza/CE", "FORTALEZA / ce"), ("Fortaleza/CE", "FORTALEZA - CE"),
             (1500, "1.500,00"), ("2026-03-15T10:22:31Z", "15/03/2026"),
             (" ARQUIVADO ", "arquivado"), (None, ""), (True, "1")]
    for x, y in pares:
        ok = vinculo.norm(x) == vinculo.norm(y)
        print("   %-5s %-24r == %r" % ("ok" if ok else "FALHA", x, y))
        if not ok:
            falhas.append("norm: %r != %r" % (x, y))
    checar("sinonimo NAO e' normalizado (humano decide)",
           vinculo.norm("arquivado") == vinculo.norm("baixado"), False)

    # ------------------------------------------------------------------- 7
    print()
    print("7. So existe de um lado")
    d = vinculo.comparar(v, _mapa([{"_chave": "9", "fase": "x"}]), {}, {})
    checar("so_em_a", d["9"]["categoria"], "so_em_a")

    # ------------------------------------------------------------------- 8
    print()
    print("8. FILA: parado e conflito NAO viram ordem; o resto vira, sem repetir")
    d_parado = vinculo.comparar(v, _mapa(a), _mapa(b), parada)
    checar("parado nao gera ordem", vinculo_fila.enfileirar(v, d_parado)["novas"], 0)
    d_conf = vinculo.comparar(v, _mapa(a3), _mapa(b3), mem)
    rc = vinculo_fila.enfileirar(v, d_conf)
    checar("conflito nao gera ordem", rc["novas"], 0)
    checar("mas e' contado", rc["conflitos_sem_ordem"], 1)

    d_a = vinculo.comparar(v, _mapa(a), _mapa(b), mem)          # mudou_em_a
    r1 = vinculo_fila.enfileirar(v, d_a)
    checar("mudou_em_a gera 1 ordem", r1["novas"], 1)
    r2 = vinculo_fila.enfileirar(v, d_a)
    checar("rodar de novo nao duplica", r2["novas"], 0)
    checar("reconheceu a existente", r2["ja_existiam"], 1)

    ordens = vinculo_fila.listar(v, estado="aguardando_aprovacao")
    checar("aguardando aprovacao", len(ordens), 1)
    o = ordens[0]
    checar("direcao (de A para B)", (o["de"], o["para"]), ("A", "B"))
    checar("valor a gravar", o["valor_novo"], "execucao")
    checar("valor atual do destino", o["valor_atual"], "conhecimento")

    # ------------------------------------------------------------------- 9
    print()
    print("9. PORTAO: sem aprovacao nao aplica; dry_run nao escreve")
    pa = PontaFalsa("A", [dict(x) for x in a])
    pb = PontaFalsa("B", [dict(x) for x in b])
    mapa = {"A": pa, "B": pb}
    vinculo.gravar_visto(v, _mapa(a), _mapa(b), nota="antes de aplicar")
    checar("nao aplicou sem aprovacao",
           vinculo_fila.aplicar(v, mapa, dry_run=False)["aplicadas"], 0)
    vinculo_fila.decidir(v, [o["id"]], aprovar=True, quem="teste")
    vinculo_fila.aplicar(v, mapa, dry_run=True)
    checar("dry_run nao escreveu", len(pb.escritas), 0)
    r = vinculo_fila.aplicar(v, mapa, dry_run=False)
    checar("aprovada + dry_run=False aplicou", r["aplicadas"], 1)
    checar("escreveu na ponta certa", pb.escritas[0][0], "1")
    checar("com o valor certo", pb.escritas[0][1], {"fase": "execucao"})

    # ------------------------------------------------------------------ 10
    print()
    print("10. Depois de aplicar, a memoria do destino avancou")
    m = vinculo.carregar_visto(v)
    checar("destino registrado com o valor novo",
           m.get("1", {}).get("b", {}).get("fase"), "execucao")
    d = vinculo.comparar(v, _mapa(pa._regs), _mapa(pb._regs), m)
    checar("as pontas agora batem", d["1"]["categoria"], "igual")

    # ------------------------------------------------------------------ 11
    print()
    print("11. Ordem que FALHA nao avanca a memoria")
    v2 = vinculo.Vinculo(nome="teste2", a="A", b="B", entidade="processos")
    a10 = [{"_chave": "7", "fase": "nova"}]
    b10 = [{"_chave": "7", "fase": "velha"}]
    vinculo.gravar_visto(v2, {"7": {"_chave": "7", "fase": "antiga"}},
                             {"7": {"_chave": "7", "fase": "velha"}}, nota="teste")
    d10 = vinculo.comparar(v2, _mapa(a10), _mapa(b10), vinculo.carregar_visto(v2))
    checar("A se mexeu", d10["7"]["categoria"], "mudou_em_a")
    vinculo_fila.enfileirar(v2, d10)
    oid = vinculo_fila.listar(v2, "aguardando_aprovacao")[0]["id"]
    vinculo_fila.decidir(v2, [oid], aprovar=True)
    r = vinculo_fila.aplicar(v2, {"A": PontaFalsa("A", a10),
                                  "B": PontaQuebrada("B", b10)}, dry_run=False)
    checar("contou a falha", r["falhas"], 1)
    checar("memoria do destino intacta",
           vinculo.carregar_visto(v2)["7"]["b"]["fase"], "velha")
    checar("ordem marcada como falhou", vinculo_fila.contagem(v2).get("falhou"), 1)
    ultima = [x for x in vinculo_fila.listar(v2) if x["id"] == oid][-1]
    checar("504 classificado como transiente", ultima.get("erro_classe"), "transiente")

    # ------------------------------------------------------------------ 12
    print()
    print("12. Divergir DE NOVO, depois de resolvido, gera ordem NOVA")
    print("    (o hash de conteudo identifica a reivindicacao, nao o evento)")
    # pontas PROPRIAS: Vinculo.id nao inclui o nome, entao vinculos com as mesmas
    # (a, b, entidade, chave) compartilham o arquivo de fila. Reusar A/B aqui fazia
    # este caso herdar as ordens dos casos 8 e 9. Vale como achado: o id e o nome
    # identificam a mesma coisa por caminhos diferentes - a fila usa o id, a tabela
    # de pares usa o nome. Resolver antes de producao (ver README).
    v4 = vinculo.Vinculo(nome="t4", a="A4", b="B4", entidade="processos")
    mem4 = {"1": {"a": {"fase": "x"}, "b": {"fase": "y"}}}
    d4 = vinculo.comparar(v4, _mapa([{"_chave": "1", "fase": "NOVA"}]),
                          _mapa([{"_chave": "1", "fase": "y"}]), mem4)
    checar("primeira divergencia gera ordem", vinculo_fila.enfileirar(v4, d4)["novas"], 1)
    o4 = vinculo_fila.listar(v4, "aguardando_aprovacao")[0]
    checar("enquanto viva, nao duplica", vinculo_fila.enfileirar(v4, d4)["novas"], 0)
    vinculo_fila.decidir(v4, [o4["id"]], aprovar=True)
    checar("aprovada tambem nao duplica", vinculo_fila.enfileirar(v4, d4)["novas"], 0)
    p4a, p4b = PontaFalsa("A4", [{"_chave": "1", "fase": "NOVA"}]), \
        PontaFalsa("B4", [{"_chave": "1", "fase": "y"}])
    vinculo_fila.aplicar(v4, {"A4": p4a, "B4": p4b}, dry_run=False)
    checar("concluida", vinculo_fila.contagem(v4).get("concluida"), 1)
    checar("MESMA divergencia depois de concluida gera ordem nova",
       vinculo_fila.enfileirar(v4, d4)["novas"], 1)
    checar("e a antiga continua no historico",
       len([x for x in vinculo_fila.listar(v4) if x["estado"] == "concluida"]), 1)

    # rejeitada NAO recria: o humano ja disse nao
    v5 = vinculo.Vinculo(nome="t5", a="A5", b="B5", entidade="processos")
    vinculo_fila.enfileirar(v5, d4)
    o5 = vinculo_fila.listar(v5, "aguardando_aprovacao")[0]
    vinculo_fila.decidir(v5, [o5["id"]], aprovar=False)
    checar("rejeitada nao volta a insistir", vinculo_fila.enfileirar(v5, d4)["novas"], 0)

    shutil.rmtree(tmp, ignore_errors=True)
    print()
    print("=" * 92)
    if falhas:
        print("REPROVADO - %d falha(s):" % len(falhas))
        for f in falhas:
            print("   - %s" % f)
    else:
        print("APROVADO - o motor separa 'divergem' de 'quem mexeu', o portao segura,")
        print("e a memoria so avanca quando a ordem conclui de verdade.")
    print("=" * 92)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

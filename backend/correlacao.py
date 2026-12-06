# -*- coding: utf-8 -*-
"""backend/correlacao.py - qual e' o registro correlato do outro lado; se nao houver, pergunta.

ENTRADA : um vinculo declarado, o lado de origem, a entidade e os ids que a pessoa apontou
PROCESSO: tabela de pares -> ausencia confirmada -> busca por evidencia no destino -> PERGUNTA
SAIDA   : por id, um veredito: pareado | ausente | pergunta (com o que a tela precisa
          para perguntar: o registro de origem, os candidatos, o motivo)
TELEMETRIA: contagem por veredito e por metodo, o que foi gravado, tempo por id
FALLBACK (P3): destino fora do ar -> 'pergunta' com o aviso. NUNCA 'ausente' -
               ausencia e' decisao de gente, nao efeito de erro de rede
IDEMPOTENTE: resolver os mesmos ids duas vezes grava o mesmo par uma vez (a tabela
             recusa o repetido) e nao reabre pendencia resolvida

"que o sistema entenda a correlacao entre IDs diferentes e, caso nao encontre,
peca ao usuario o ID correlato" (Felipe, 2026-09-21)

O DESENHO EM UMA LINHA

    ja tem par?  ->  gente ja disse que nao existe?  ->  o destino tem UM que bate?  ->  pergunta

Cada seta e' uma fonte mais fraca que a anterior. O par gravado vale para sempre
(pares.py: casar e' diferente de estar casado). A ausencia vale ate' um par
aparecer. A busca por evidencia so vira par sozinha quando o resultado e' UM e a
evidencia e' forte (CNJ 0.99, documento 0.98) - dois resultados nao sao "um a
mais", sao a prova de que a maquina nao pode escolher. E a pergunta e' o fim da
linha: nada aqui inventa resposta.

O ID DIGITADO E' O PAR MAIS FORTE E O MAIS FACIL DE ERRAR

Par por 'humano' nasce com confianca 1.00 e nunca mais e' questionado. Um digito
trocado no id de la' faz o dado de um cliente fluir para o cadastro de outro, e o
sistema vai defender esse erro como verdade. Por isso `parear_humano` NAO grava
direto: le os dois registros, poe lado a lado, e se um identificador forte (CNJ,
documento) existe nos dois e DIFERE, recusa - a nao ser que a pessoa diga, de
forma explicita e separada, que sabe disso. A decisao continua sendo dela; o que
o sistema garante e' que ela viu.
"""
from __future__ import annotations

import threading
import time

import pares
import pontas
import vinculo

# Uma escrita por vez na tabela de pares: o JSONL e' aditivo e o Tabela e' carregado
# por chamada, entao duas requisicoes simultaneas gravando o mesmo par gerariam
# duas linhas iguais (inofensivo) ou pares em conflito sem a recusa (nao inofensivo).
_LOCK = threading.Lock()

# partes_adversas entrou em 2026-09-22 (fase 2): a criacao de um processo no outro
# lado precisa do id da parte adversa LA', e ela e' pessoa como o cliente - mesmo
# endpoint de detalhe, indice proprio (idTipoPessoa=2).
ENTIDADES = ("processos", "clientes", "partes_adversas")

# Campos mostrados na conferencia lado a lado, por entidade, na ordem de leitura.
# Os fortes vem primeiro: sao eles que decidem se ha' alerta.
_CAMPOS_PESSOA = (("documento", "CPF/CNPJ", True), ("nome", "nome", False),
                  ("nascimento", "nascimento", False), ("_mae", "mae", False),
                  ("cidade", "cidade", False), ("bairro", "bairro", False),
                  ("cep", "CEP", False), ("email", "e-mail", False))
CAMPOS_CONFERENCIA = {
    "processos": (("_cnj", "CNJ", True), ("cliente", "cliente", False),
                  ("adversa", "parte adversa", False), ("tipo_acao", "tipo de acao", False),
                  ("situacao", "situacao", False), ("_aberto", "abertura", False),
                  ("encerramento", "encerramento", False), ("_unidade", "unidade", False)),
    "clientes": _CAMPOS_PESSOA,
    "partes_adversas": _CAMPOS_PESSOA,
}


# ------------------------------------------------------------------ orientacao
def lados(v: vinculo.Vinculo, lado_origem: str) -> tuple[str, str, str]:
    """(ponta de origem, ponta de destino, lado do destino) para um lado de origem.

    A tabela de pares e' orientada: id_a e' SEMPRE da ponta A do vinculo. Toda
    gravacao daqui passa por esta funcao, para o par nunca entrar trocado - erro
    que nao da' sintoma na hora e envenena tudo depois (criacao.py aprendeu isso).
    """
    if lado_origem == "a":
        return v.a, v.b, "b"
    if lado_origem == "b":
        return v.b, v.a, "a"
    raise ValueError("lado_origem tem que ser 'a' ou 'b'")


def _orientar(entidade_lado_origem: str, id_origem: str, id_destino: str) -> tuple[str, str]:
    """(id_a, id_b) a partir de (lado de origem, id de origem, id de destino)."""
    if entidade_lado_origem == "a":
        return str(id_origem), str(id_destino)
    return str(id_destino), str(id_origem)


def _resumo_registro(entidade: str, reg: dict | None) -> dict:
    """O pouco que a tela mostra ao lado do id: o suficiente para reconhecer."""
    if not reg:
        return {}
    if entidade == "processos":
        return {"cnj": reg.get("_cnj"), "cliente": reg.get("cliente"),
                "adversa": reg.get("adversa"), "tipo_acao": reg.get("tipo_acao"),
                "situacao": reg.get("situacao"), "abertura": reg.get("_aberto")}
    return {"documento": reg.get("documento"), "nome": reg.get("nome"),
            "nascimento": reg.get("nascimento"), "cidade": reg.get("cidade")}


def _assinatura(entidade: str, reg: dict) -> dict:
    if entidade == "processos":
        return {"cnj": reg.get("_cnj")}
    # o nome vai junto porque e' por ele que o Select2 do NEXTT acha; a identidade
    # continua sendo o documento (a ponta confere antes de devolver candidato)
    return {"documento": reg.get("documento"), "nome": reg.get("nome")}


def _ler(ponta_id: str, entidade: str, id_):
    p = pontas.obter(ponta_id)
    if not hasattr(p, "ler_um"):
        raise ValueError("a ponta '%s' nao le registro por id" % ponta_id)
    return p.ler_um(entidade, id_)


# -------------------------------------------------------------------- resolver
def resolver(v: vinculo.Vinculo, lado_origem: str, entidade: str, ids: list) -> dict:
    """Para cada id de origem: pareado | ausente | pergunta. Grava so o par automatico
    de evidencia forte e unica; tudo o mais fica para a pessoa."""
    if entidade not in ENTIDADES:
        raise ValueError("entidade tem que ser uma de: %s" % ", ".join(ENTIDADES))
    origem, destino, lado_destino = lados(v, lado_origem)
    t0 = time.monotonic()
    itens = []
    contagem = {"pareado": 0, "ausente": 0, "pergunta": 0, "inexistente_na_origem": 0}
    gravados = 0
    for id_ in ids:
        id_ = str(id_).strip()
        if not id_:
            continue
        t1 = time.monotonic()
        with _LOCK:
            tab = pares.Tabela(v.nome)
            item = _resolver_um(tab, v, origem, destino, lado_origem, lado_destino,
                                entidade, id_)
        if item.get("gravado"):
            gravados += 1
        item["segundos"] = round(time.monotonic() - t1, 2)
        contagem[item["veredito"]] = contagem.get(item["veredito"], 0) + 1
        itens.append(item)
    return {"vinculo": v.nome, "entidade": entidade, "de": origem, "para": destino,
            "lado_origem": lado_origem, "itens": itens, "contagem": contagem,
            "pares_gravados_agora": gravados,
            "segundos": round(time.monotonic() - t0, 1)}


def _resolver_um(tab, v, origem, destino, lado_origem, lado_destino, entidade, id_) -> dict:
    base = {"id_origem": id_, "entidade": entidade, "de": origem, "para": destino}

    # 1) ja esta' casado: nada mais a perguntar
    par = tab.par_de(entidade, lado_origem, id_)
    if par:
        return {**base, "veredito": "pareado", "novo": False,
                "id_destino": par["id_b"] if lado_origem == "a" else par["id_a"],
                "como": par["como"], "confianca": par["confianca"],
                "evidencia": par.get("evidencia"), "quando": par.get("quando")}

    # 2) gente ja olhou e disse que nao existe la'
    aus = tab.ausencia(entidade, lado_origem, id_)
    if aus:
        return {**base, "veredito": "ausente", "quem": aus.get("quem"),
                "quando": aus.get("quando"), "nota": aus.get("nota")}

    # 3) le a origem: sem ela nao ha' evidencia para procurar nem o que mostrar
    try:
        reg = _ler(origem, entidade, id_)
    except Exception as e:
        return {**base, "veredito": "pergunta", "motivo": "origem_indisponivel",
                "aviso": "nao consegui ler %s em %s: %s" % (id_, origem, str(e)[:160]),
                "origem": {}, "candidatos": [],
                "pendencias": [p["id"] for p in tab.pendencias_com(entidade, lado_origem, id_)]}
    if reg is None:
        return {**base, "veredito": "inexistente_na_origem",
                "aviso": "o id %s nao existe em %s" % (id_, origem)}
    resumo = _resumo_registro(entidade, reg)
    pend = [p["id"] for p in tab.pendencias_com(entidade, lado_origem, id_)]

    # 4) procura no destino pela evidencia forte. Um so' e forte -> par automatico.
    try:
        busca = pontas.obter(destino).candidatos(entidade, _assinatura(entidade, reg))
    except Exception as e:
        # P3: destino fora do ar nao vira 'nao existe'. Vira pergunta com o aviso -
        # e a pessoa pode digitar o id se souber, ou tentar de novo depois.
        return {**base, "veredito": "pergunta", "motivo": "destino_indisponivel",
                "aviso": "nao consegui procurar em %s: %s" % (destino, str(e)[:160]),
                "origem": resumo, "candidatos": [], "pendencias": pend}
    cands = busca.get("candidatos") or []
    como = busca.get("como") or ""
    if len(cands) == 1 and como in pares.METODOS:
        c = cands[0]
        id_a, id_b = _orientar(lado_origem, id_, c["id"])
        r = tab.parear(entidade, id_a, id_b, como,
                       evidencia="%s %s (busca %s)" % (como, _mascarar(reg, entidade),
                                                        busca.get("busca") or ""))
        if r["acao"] in ("pareado", "ja_existia"):
            return {**base, "veredito": "pareado", "novo": r["acao"] == "pareado",
                    "gravado": r["acao"] == "pareado",
                    "id_destino": c["id"], "como": como,
                    "confianca": r["par"]["confianca"], "evidencia": r["par"].get("evidencia"),
                    "origem": resumo, "candidato": c}
        # a tabela recusou (o id de la' ja esta' pareado com outro daqui): pergunta,
        # e a pendencia que a tabela abriu vai junto para a tela mostrar
        nova = (r.get("pendencia") or {}).get("id")
        return {**base, "veredito": "pergunta", "motivo": "conflito",
                "aviso": (r.get("pendencia") or {}).get("motivo", "par recusado pela tabela"),
                "origem": resumo, "candidatos": cands, "como": como,
                "pendencias": pend + ([nova] if nova and nova not in pend else [])}
    if len(cands) > 1:
        motivo, aviso = "ambiguo", ("%d registros em %s tem o mesmo %s - escolha qual e'"
                                    % (len(cands), destino, como))
    elif busca.get("aviso"):
        motivo, aviso = "sem_evidencia", busca["aviso"]
    else:
        motivo, aviso = "nao_encontrado", ("nenhum registro em %s com este %s (busca: %s)"
                                           % (destino, como, busca.get("busca") or "-"))
    sugestoes = list(busca.get("sugestoes") or [])
    dependencia = ""
    if entidade == "processos" and not cands:
        # A ORDEM DE DEPENDENCIA posta em uso: sem CNJ nao ha' por onde achar o
        # processo, mas o cliente dele - se ja pareado - tem uma lista curta de
        # processos do outro lado, e a pessoa reconhece o certo. Se o cliente nao
        # tem par, dizer isso e' a resposta mais util: e' por ele que se chega la'.
        id_cli = str(reg.get("_id_cliente") or "")
        par_cli = tab.par_de("clientes", lado_origem, id_cli) if id_cli else None
        if par_cli:
            id_cli_dest = par_cli["id_b"] if lado_origem == "a" else par_cli["id_a"]
            try:
                p = pontas.obter(destino)
                if hasattr(p, "sugestoes_processos_do_cliente"):
                    sugestoes = p.sugestoes_processos_do_cliente(id_cli_dest)
                    dependencia = ("cliente #%s ja tem par (#%s em %s): %d processo(s) dele la'"
                                   % (id_cli, id_cli_dest, destino, len(sugestoes)))
            except Exception as e:
                dependencia = "cliente pareado (#%s), mas nao consegui listar os processos dele: %s" % (
                    id_cli_dest, str(e)[:100])
        elif id_cli:
            dependencia = ("o cliente #%s deste processo ainda nao tem par em %s - pareie o "
                           "cliente primeiro (aba 'clientes'); e' por ele que se acha "
                           "processo sem CNJ" % (id_cli, destino))
    return {**base, "veredito": "pergunta", "motivo": motivo, "aviso": aviso,
            "origem": resumo, "candidatos": cands, "como": como,
            "sugestoes": sugestoes, "dependencia": dependencia,
            "busca": busca.get("busca"), "pendencias": pend}


def _mascarar(reg: dict, entidade: str) -> str:
    """Evidencia legivel sem espalhar documento inteiro pelo arquivo de pares."""
    if entidade == "processos":
        return str(reg.get("_cnj") or "")
    d = str(reg.get("documento") or "")
    return d[:3] + "*" * max(0, len(d) - 3)


# -------------------------------------------------------------------- conferir
def conferir(v: vinculo.Vinculo, lado_origem: str, entidade: str,
             id_origem: str, id_destino: str) -> dict:
    """Os dois registros lado a lado, com os sinais que decidem se ha' alerta.

    Nao grava nada. E' o que a pessoa ve antes de confirmar um id digitado.
    """
    if entidade not in ENTIDADES:
        raise ValueError("entidade tem que ser uma de: %s" % ", ".join(ENTIDADES))
    origem, destino, lado_destino = lados(v, lado_origem)
    id_origem, id_destino = str(id_origem).strip(), str(id_destino).strip()
    out = {"vinculo": v.nome, "entidade": entidade, "de": origem, "para": destino,
           "id_origem": id_origem, "id_destino": id_destino,
           "campos": [], "sinais": [], "alerta": False, "impedimentos": []}
    tab = pares.Tabela(v.nome)

    # o id de la' ja responde por outro daqui? Isso nao e' alerta, e' impedimento:
    # a tabela vai recusar, e melhor dizer antes do que depois de ler dois registros.
    par_dest = tab.par_de(entidade, lado_destino, id_destino)
    if par_dest:
        outro = par_dest["id_a"] if lado_destino == "b" else par_dest["id_b"]
        if outro != id_origem:
            out["impedimentos"].append(
                "%s ja esta' pareado com %s de %s (por %s) - desfaca aquele par antes"
                % (id_destino, outro, origem, par_dest["como"]))
    par_orig = tab.par_de(entidade, lado_origem, id_origem)
    if par_orig:
        outro = par_orig["id_b"] if lado_origem == "a" else par_orig["id_a"]
        if outro == id_destino:
            out["ja_pareados"] = True
        else:
            out["impedimentos"].append(
                "%s ja esta' pareado com %s de %s (por %s) - desfaca aquele par antes"
                % (id_origem, outro, destino, par_orig["como"]))

    try:
        ra = _ler(origem, entidade, id_origem)
    except Exception as e:
        out["impedimentos"].append("nao consegui ler %s em %s: %s" % (id_origem, origem, str(e)[:160]))
        ra = None
    try:
        rb = _ler(destino, entidade, id_destino)
    except Exception as e:
        out["impedimentos"].append("nao consegui ler %s em %s: %s" % (id_destino, destino, str(e)[:160]))
        rb = None
    if ra is None and not any("nao consegui ler %s" % id_origem in x for x in out["impedimentos"]):
        out["impedimentos"].append("o id %s nao existe em %s" % (id_origem, origem))
    if rb is None and not any("nao consegui ler %s" % id_destino in x for x in out["impedimentos"]):
        out["impedimentos"].append("o id %s nao existe em %s" % (id_destino, destino))
    out["origem"] = _resumo_registro(entidade, ra)
    out["destino"] = _resumo_registro(entidade, rb)
    if ra is None or rb is None:
        return out

    for campo, rotulo, forte in CAMPOS_CONFERENCIA[entidade]:
        va, vb = ra.get(campo), rb.get(campo)
        na, nb = vinculo.norm(va), vinculo.norm(vb)
        if campo in ("_cnj", "documento"):
            na, nb = vinculo.so_digitos(va), vinculo.so_digitos(vb)
        estado = ("igual" if na and na == nb else
                  "diferente" if na and nb else
                  "so_origem" if na else "so_destino" if nb else "vazio")
        out["campos"].append({"campo": campo, "rotulo": rotulo, "forte": forte,
                              "origem": va, "destino": vb, "estado": estado})
        if forte:
            if estado == "igual":
                out["sinais"].append({"nivel": "ok", "texto": "%s igual nos dois" % rotulo})
            elif estado == "diferente":
                out["sinais"].append({"nivel": "alerta",
                                      "texto": "%s DIFERENTE: %s aqui, %s la'" % (rotulo, va, vb)})
                out["alerta"] = True
            else:
                out["sinais"].append({"nivel": "aviso",
                                      "texto": "%s so existe de um lado - nao da' para conferir por ele" % rotulo})
        elif campo in ("cliente", "nome"):
            if estado == "igual":
                out["sinais"].append({"nivel": "ok", "texto": "%s igual" % rotulo})
            elif estado == "diferente":
                out["sinais"].append({"nivel": "aviso", "texto": "%s difere" % rotulo})
    return out


# ------------------------------------------------------------- decisoes humanas
def parear_humano(v: vinculo.Vinculo, lado_origem: str, entidade: str, id_origem: str,
                  id_destino: str, quem: str = "humano", nota: str = "",
                  confirmar_divergencia: bool = False) -> dict:
    """Grava o par que a pessoa apontou - depois de mostrar o que ela esta' afirmando.

    Recusa quando: um dos ids nao existe; o id de la' ja responde por outro; ou os
    identificadores fortes divergem e a pessoa nao confirmou que sabe. Em todos os
    casos devolve a conferencia, para a tela mostrar o porque.
    """
    conf = conferir(v, lado_origem, entidade, id_origem, id_destino)
    if conf.get("ja_pareados"):
        return {"acao": "ja_existia", "conferencia": conf}
    if conf["impedimentos"]:
        return {"acao": "recusado", "motivo": "; ".join(conf["impedimentos"]),
                "conferencia": conf}
    if conf["alerta"] and not confirmar_divergencia:
        return {"acao": "recusado",
                "motivo": ("os identificadores fortes divergem - confirme que sabe disso "
                           "para gravar mesmo assim"),
                "conferencia": conf}
    id_a, id_b = _orientar(lado_origem, id_origem, id_destino)
    sinais = "; ".join(s["texto"] for s in conf["sinais"] if s["nivel"] != "ok")
    evid = "por %s%s%s" % (quem, (": " + nota) if nota else "",
                           (" [" + sinais + "]") if sinais else "")
    with _LOCK:
        tab = pares.Tabela(v.nome)
        r = tab.parear(entidade, id_a, id_b, "humano", evidencia=evid)
        if r["acao"] != "pareado":
            return {"acao": "recusado",
                    "motivo": (r.get("pendencia") or {}).get("motivo", r["acao"]),
                    "conferencia": conf}
        # pendencias que mencionavam qualquer um dos dois ids ficam resolvidas: a
        # pessoa acabou de decidir exatamente o que elas perguntavam
        fechadas = []
        for lado, id_ in (("a", id_a), ("b", id_b)):
            for p in list(tab.pendencias_com(entidade, lado, id_)):
                tab.resolver_pendencia(p["id"], "pareada", quem,
                                       "par %s<->%s gravado por %s" % (id_a, id_b, quem))
                fechadas.append(p["id"])
    return {"acao": "pareado", "par": r["par"], "pendencias_fechadas": fechadas,
            "conferencia": conf}


def marcar_ausente(v: vinculo.Vinculo, lado_origem: str, entidade: str, id_origem: str,
                   quem: str = "humano", nota: str = "") -> dict:
    """A pessoa olhou e disse: isto nao existe do outro lado."""
    if entidade not in ENTIDADES:
        raise ValueError("entidade tem que ser uma de: %s" % ", ".join(ENTIDADES))
    lados(v, lado_origem)      # valida o lado
    with _LOCK:
        tab = pares.Tabela(v.nome)
        return tab.marcar_ausente(entidade, lado_origem, str(id_origem).strip(), quem, nota)


def desmarcar_ausente(v: vinculo.Vinculo, lado_origem: str, entidade: str, id_origem: str,
                      quem: str = "humano", nota: str = "") -> dict:
    lados(v, lado_origem)
    with _LOCK:
        tab = pares.Tabela(v.nome)
        return tab.desmarcar_ausente(entidade, lado_origem, str(id_origem).strip(), quem, nota)


def desparear(v: vinculo.Vinculo, entidade: str, id_a: str, id_b: str,
              quem: str = "humano", nota: str = "") -> dict:
    """Desfaz um par exato. E' o unico caminho para corrigir um par errado - e por
    isso pede os DOIS ids: 'o par de A' sem dizer qual apagaria sem ninguem ver."""
    with _LOCK:
        tab = pares.Tabela(v.nome)
        return tab.desparear(entidade, str(id_a).strip(), str(id_b).strip(), quem, nota)


def pendencias(v: vinculo.Vinculo) -> dict:
    tab = pares.Tabela(v.nome)
    return {"vinculo": v.nome, "abertas": tab.pendencias,
            "resolvidas": len(tab.pendencias_resolvidas),
            "ausencias": sorted(tab.ausencias.values(),
                                key=lambda r: r.get("quando") or "", reverse=True),
            "resumo": tab.resumo()}


def resolver_pendencia(v: vinculo.Vinculo, pid: str, quem: str = "humano",
                       nota: str = "") -> dict:
    with _LOCK:
        tab = pares.Tabela(v.nome)
        return tab.resolver_pendencia(pid, "descartada", quem, nota)

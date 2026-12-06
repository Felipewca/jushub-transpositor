# -*- coding: utf-8 -*-
"""backend/transposicao.py - o que existe la' e nao aqui, e o plano para trazer.

ENTRADA : um par de pontas ja casado (backend/casamento.py rodado)
PROCESSO: lista o que nao tem par, monta a intencao de criacao de cada um
SAIDA   : intencoes em backend/criacao.py, esperando aprovacao humana
TELEMETRIA: quantos planejados, quantos bloqueados e por qual dependencia
FALLBACK (P3): leitura incompleta aborta - planejar contra acervo pela metade
               mandaria criar registro que ja existe do outro lado
IDEMPOTENTE: intencao tem PK do id de origem; replanejar nao duplica

NAO CRIA NADA. Monta o plano; criar e' `criacao.Fila.executar`, que so mexe no
que ja foi aprovado por gente.

A DEPENDENCIA E' APLICADA AQUI

Processo referencia cliente. Se o cliente ainda nao existe no destino, a intencao do
processo nasce BLOQUEADA, dizendo qual cliente falta - e nao pode ser aprovada
enquanto o bloqueio nao sair. Sem isso, o processo seria criado sem dono ou, pior,
pendurado no cliente errado: erro que nao da' sintoma na hora.

Hoje isso bloqueia quase tudo, e e' honesto que bloqueie: dos 706 processos do
SEEACONCE, so 187 clientes tem par aqui. Criar cliente por API nao existe no NEXTT
catalogado - o caminho e' a importacao por planilha, que o Transpositor ja faz e que
tem gate proprio. Ou seja: a transposicao de processo em massa passa, primeiro, pela
importacao dos clientes.
"""
from __future__ import annotations

import time

import casamento
import catalogo
import correlacao
import criacao
import depara_ids
import pares
import pontas
import vinculo


def planejar(vinculo_id: str, ponta_origem: str, ponta_destino: str,
             lado_origem: str = "a", entidade: str = "processos",
             limite: int = 500, cobertura_minima: float = 0.98) -> dict:
    """Monta as intencoes de criacao do que existe so na origem."""
    t0 = time.monotonic()
    tab = pares.Tabela(vinculo_id)
    fila = criacao.Fila(vinculo_id)
    rel = {"de": ponta_origem, "para": ponta_destino, "entidade": entidade,
           "parcial": False, "erros": [],
           "quando": time.strftime("%Y-%m-%d %H:%M:%S")}

    try:
        org = casamento._ler(ponta_origem, entidade)
    except Exception as e:
        rel["parcial"] = True
        rel["erros"].append("%s: %s" % (ponta_origem, str(e)[:160]))
        return rel
    decl = org["total_declarado"]
    if decl and org["linhas"] < decl * cobertura_minima:
        rel["parcial"] = True
        rel["erros"].append(
            "%s leu %d de %d declarados (%.0f%%) - planejar contra acervo pela "
            "metade mandaria criar o que ja existe." %
            (ponta_origem, org["linhas"], decl, 100 * org["linhas"] / max(decl, 1)))
        return rel

    lado_par = "a" if lado_origem == "a" else "b"
    consulta = tab.de_a if lado_par == "a" else tab.de_b

    planejadas = ja = bloqueadas = com_par = 0
    motivos: dict[str, int] = {}
    for oid, reg in org["registros"].items():
        if consulta(entidade, oid):
            com_par += 1
            continue
        if planejadas + bloqueadas >= limite:
            break

        bloqueio = ""
        assinatura: dict = {}
        payload: dict = {}

        if entidade == "processos":
            # o cliente do processo tem par no destino?
            id_cli_origem = str(reg.get("_id_cliente") or "")
            id_cli_destino = consulta("clientes", id_cli_origem) if id_cli_origem else None
            if not id_cli_destino:
                bloqueio = ("cliente %s ainda nao tem par no destino - crie/importe o "
                            "cliente antes" % (id_cli_origem or "(desconhecido)"))
                motivos["cliente sem par"] = motivos.get("cliente sem par", 0) + 1
            cnj = vinculo.so_digitos(reg.get("_cnj"))
            assinatura = {"cnj": reg.get("_cnj") if len(cnj) == 20 else None,
                          "id_cliente_destino": id_cli_destino,
                          "tipo_acao": reg.get("tipo_acao"),
                          "aberto": reg.get("_aberto")}
            if not assinatura["cnj"] and not id_cli_destino:
                # sem CNJ e sem cliente pareado nao ha' como reconhecer o registro
                # depois de um 504 - e criar sem poder reconhecer e' o cenario que
                # produz duplicata invisivel. Melhor nem planejar.
                bloqueio = (bloqueio + "; " if bloqueio else "") + \
                    "sem CNJ e sem cliente pareado: nao haveria como reconhecer o " \
                    "registro criado se o NEXTT devolver 504"
                motivos["sem assinatura reconhecivel"] = \
                    motivos.get("sem assinatura reconhecivel", 0) + 1
            payload = {"numero": reg.get("_cnj") or "",
                       "idCliente": id_cli_destino,
                       "tipoAcao": reg.get("tipo_acao"),
                       "situacao": reg.get("situacao"),
                       "parteAdversa": reg.get("adversa"),
                       "_origem": "%s#%s" % (ponta_origem, oid)}
        else:
            assinatura = {"documento": reg.get("documento")}
            payload = {"nome": reg.get("nome"), "documento": reg.get("documento"),
                       "_origem": "%s#%s" % (ponta_origem, oid)}

        r = fila.planejar(entidade, oid, ponta_origem, ponta_destino, reg,
                          assinatura, payload, lado_origem=lado_origem,
                          bloqueio=bloqueio)
        if r["acao"] == "ja_existia":
            ja += 1
        elif bloqueio:
            bloqueadas += 1
        else:
            planejadas += 1

    rel["origem"] = {"linhas": org["linhas"], "com_par": com_par}
    rel["plano"] = {"planejadas_livres": planejadas, "bloqueadas": bloqueadas,
                    "ja_existiam": ja, "limite": limite}
    rel["bloqueios"] = motivos
    rel["fila"] = fila.contagem()
    rel["segundos"] = round(time.monotonic() - t0, 1)
    return rel


# ======================================================================
#  PLANO POR IDS ESCOLHIDOS (fase 2, 2026-09-22)
#
#  "poder sinalizar o que quero levar do ambiente r.rodrigues para o ambiente do
#  seeaconce" (Felipe, 2026-09-21). `planejar` acima varre o acervo inteiro e
#  planeja tudo que nao tem par; aqui a pessoa APONTA os ids, e cada um vira uma
#  intencao com o vocabulario ja traduzido para os ids do destino e os bloqueios
#  ditos por extenso. Nada e' criado: e' a fila de criacao, esperando aprovacao
#  (e a fase 3, que e' quem escreve).
# ======================================================================

# o que a criacao EXIGE traduzido; o resto vira aviso e fica em branco
_DIMS_OBRIGATORIAS = tuple(d for d, c in catalogo.DIMENSOES.items() if c["obrigatoria"])


def _tenant(ponta_id: str) -> str:
    if not ponta_id.startswith("nextt:"):
        raise ValueError("o plano por ids so funciona entre pontas NEXTT (veio '%s')" % ponta_id)
    return ponta_id.split(":", 1)[1]


def _texto(v) -> str:
    if isinstance(v, dict):
        v = v.get("descricao") or v.get("text") or v.get("nome") or v.get("razaoSocial") or ""
    return (str(v) if v is not None else "").strip()


def _traduzir_tudo(o: dict, t_origem: str, t_destino: str, id_origem) -> dict:
    """Cada termo de vocabulario do processo -> id do destino (ou pendencia)."""
    p = o.get("processo") or {}
    # A etapa vem como ID em processo.processoFaseProcessual, sem descricao no detalhe
    # (medido 2026-09-22 no rrodrigues; 'etapaAtual' so existe na listagem). O texto
    # sai do catalogo da ORIGEM - e' ele que se traduz para o destino.
    etapa = _texto(p.get("etapaAtual") or o.get("etapaAtual"))
    if not etapa and p.get("processoFaseProcessual"):
        item = catalogo.por_id(t_origem, "etapa", p["processoFaseProcessual"])
        etapa = item["text"] if item else "id %s (fora do catalogo da origem)" % p["processoFaseProcessual"]
    termos = {
        "tipo_acao": _texto(p.get("descricaoTipoAcao")),
        "situacao": _texto(p.get("descricaoSituacao")),
        "unidade": _texto(p.get("descricaoUnidade")) or _texto((o.get("unidades") or [{}])[0]),
        "etapa": etapa,
        "comarca": _texto(p.get("descricaoProcessoComarca")),
        "vara": _texto(p.get("descricaoProcessoVara")),
        "tribunal": _texto(p.get("descricaoProcessoTribunal")),
        "local_fisico": _texto(p.get("descricaoProcessoLocal")),
        "colaborador": _texto((o.get("colaborador") or [{}])[0]),
    }
    out = {}
    for dim, termo in termos.items():
        out[dim] = depara_ids.traduzir(t_origem, t_destino, dim, termo, id_origem=id_origem)
    out["advogado"] = [depara_ids.traduzir(t_origem, t_destino, "advogado", _texto(a),
                                           id_origem=id_origem)
                       for a in (o.get("advogados") or []) if _texto(a)]
    return out


def _partes(o: dict, chave: str, entidade: str, tab, lado_origem: str,
            t_origem: str, t_destino: str, id_origem) -> list[dict]:
    """clientes / partesContrarias do detalhe -> [{id_origem, nome, id_destino, qualificacao}]."""
    out = []
    for c in (o.get(chave) or []):
        cid = c.get("id") or c.get("idPessoa")
        if not cid:
            continue
        par = tab.par_de(entidade, lado_origem, str(cid))
        id_dest = (par["id_b"] if lado_origem == "a" else par["id_a"]) if par else None
        qual = depara_ids.traduzir(t_origem, t_destino, "qualificacao",
                                   _texto(c.get("descricaoProcessoQualificacaoPartes")),
                                   id_origem=id_origem)
        out.append({"id_origem": str(cid), "nome": _texto(c.get("descricaoPessoa") or c.get("razaoSocial")),
                    "id_destino": id_dest, "como": par["como"] if par else None,
                    "qualificacao": qual})
    return out


def _payload(o: dict, voc: dict, clientes: list, adversas: list, origem_id: str,
             id_origem) -> dict:
    """O corpo do POST /api/Processo no formato do PUT (ver pontas._payload_update),
    com os ids do DESTINO onde a traducao existe e None onde esta' pendente."""
    p = o.get("processo") or {}

    def vid(dim):
        t = voc.get(dim) or {}
        return t.get("id") if not t.get("pendente") and t.get("acao") == "mapear" else None

    obs = _texto(p.get("observacoesProcesso"))
    marca = "[transposicao] origem: %s#%s" % (origem_id, id_origem)
    if marca not in obs:
        obs = (obs + " " if obs else "") + "<p>%s</p>" % marca
    corpo = {
        "numero": p.get("numero") or "",
        "numeroAdministrativo": p.get("numeroAdministrativo") or "",
        "numeroTribunalEspecial": p.get("numeroTribunalEspecial") or "",
        "aberto": str(p.get("aberto") or "")[:10],
        "dataEncerramento": p.get("dataEncerramento"),
        "dataPrescricao": p.get("dataPrescricao"),
        "valorCausa": p.get("valorCausa") or 0,
        "honorarioFixo": p.get("honorarioFixo") or 0,
        "honorarioPercentual": p.get("honorarioPercentual") or "",
        "observacoesProcesso": obs,
        "motivoEtapa": p.get("motivoEtapa") or "",
        "sigiloso": bool(p.get("sigiloso")),
        "tipoAcao": vid("tipo_acao"),
        "situacao": vid("situacao"),
        "idUnidade": [vid("unidade")] if vid("unidade") else [],
        "processoFaseProcessual": vid("etapa"),
        "processoComarca": vid("comarca"),
        "processoVara": vid("vara"),
        "processoTribunal": vid("tribunal"),
        "processoLocal": vid("local_fisico"),
        "colaborador": vid("colaborador"),
        "advogados": [t["id"] for t in (voc.get("advogado") or [])
                      if not t.get("pendente") and t.get("id")],
        "listaClienteQualificacao": [
            {"idPessoa": c["id_destino"],
             "idProcessoQualificacaoPartes": (c["qualificacao"].get("id")
                                              if not c["qualificacao"].get("pendente") else None)}
            for c in clientes if c.get("id_destino")],
        "listaParteAdversaQualificacao": [
            {"idPessoa": a["id_destino"],
             "idProcessoQualificacaoPartes": (a["qualificacao"].get("id")
                                              if not a["qualificacao"].get("pendente") else None)}
            for a in adversas if a.get("id_destino")],
        "_origem": "%s#%s" % (origem_id, id_origem),
    }
    return corpo


def _bloqueios_e_avisos(voc: dict, clientes: list, adversas: list, assinatura: dict,
                        destino_id: str) -> tuple[list[str], list[str]]:
    bloq, avisos = [], []
    if not clientes:
        bloq.append("o processo nao tem cliente na origem - nao ha' o que criar sem parte")
    for c in clientes:
        if not c.get("id_destino"):
            bloq.append("cliente #%s (%s) sem par em %s - pareie no cartao 4"
                        % (c["id_origem"], c.get("nome") or "?", destino_id))
        elif c["qualificacao"].get("pendente"):
            bloq.append("qualificacao '%s' do cliente #%s sem correspondencia"
                        % (c["qualificacao"].get("termo"), c["id_origem"]))
        elif c["qualificacao"].get("acao") == "vazio":
            avisos.append("cliente #%s sem qualificacao na origem: ira' com a padrao (1)" % c["id_origem"])
    for dim in _DIMS_OBRIGATORIAS:
        if dim == "qualificacao":
            continue
        t = voc.get(dim) or {}
        if t.get("pendente"):
            bloq.append("%s '%s' sem correspondencia em %s - decida no vocabulario"
                        % (catalogo.DIMENSOES[dim]["rotulo"], t.get("termo"), destino_id))
        elif t.get("acao") == "vazio":
            bloq.append("%s vazio na origem - a criacao exige" % catalogo.DIMENSOES[dim]["rotulo"])
    if not assinatura.get("cnj") and not assinatura.get("id_cliente_destino"):
        bloq.append("sem CNJ e sem cliente pareado: nao haveria como reconhecer o registro "
                    "criado se o NEXTT devolver 504")
    for a in adversas:
        if not a.get("id_destino"):
            avisos.append("parte adversa #%s (%s) sem par em %s: o processo seria criado sem ela"
                          % (a["id_origem"], a.get("nome") or "?", destino_id))
        elif a["qualificacao"].get("pendente"):
            avisos.append("qualificacao '%s' da parte adversa #%s sem correspondencia: iria em branco"
                          % (a["qualificacao"].get("termo"), a["id_origem"]))
    for dim, cfg in catalogo.DIMENSOES.items():
        if cfg["obrigatoria"] or dim == "advogado":
            continue
        t = voc.get(dim) or {}
        if t.get("pendente"):
            avisos.append("%s '%s' sem correspondencia: ficaria em branco ate' a decisao"
                          % (cfg["rotulo"], t.get("termo")))
    advs = voc.get("advogado") or []
    if advs and all(t.get("pendente") for t in advs):
        avisos.append("nenhum advogado da origem tem correspondencia: a fase 3 usara' o padrao do destino")
    return bloq, avisos


def planejar_ids(v: vinculo.Vinculo, lado_origem: str, ids: list, quem: str = "tela") -> dict:
    """Uma intencao de criacao por id apontado. Nao cria nada."""
    origem, destino, lado_destino = correlacao.lados(v, lado_origem)
    t_origem, t_destino = _tenant(origem), _tenant(destino)
    t0 = time.monotonic()
    tab = pares.Tabela(v.nome)
    fila = criacao.Fila(v.nome)
    itens = []
    cont = {"ja_existe": 0, "livre": 0, "bloqueada": 0, "erro": 0}
    voc_pend: dict[str, dict] = {}
    cli_sem_par: dict[str, dict] = {}
    adv_sem_par: dict[str, dict] = {}

    for id_ in ids:
        id_ = str(id_).strip()
        if not id_:
            continue
        t1 = time.monotonic()
        base = {"id_origem": id_, "de": origem, "para": destino}
        # PRIMEIRO o resolvedor da fase 1, nao so a tabela: o processo pode existir
        # la' sem par ainda (o 10586 do rrodrigues VEIO do SEEACONCE em 2026-08-31 e
        # nao tinha par). Planejar a criacao dele seria planejar uma duplicata - e a
        # busca por CNJ no destino e' exatamente o que evita isso. Par unico e forte
        # e' gravado aqui mesmo; ambiguo, conflito ou destino mudo BLOQUEIAM.
        cor = correlacao.resolver(v, lado_origem, "processos", [id_])["itens"][0]
        if cor["veredito"] == "pareado":
            cont["ja_existe"] += 1
            itens.append({**base, "acao": "ja_existe", "id_destino": cor["id_destino"],
                          "como": cor["como"], "novo_par": bool(cor.get("gravado")),
                          "segundos": round(time.monotonic() - t1, 2)})
            continue
        if cor["veredito"] == "inexistente_na_origem":
            cont["erro"] += 1
            itens.append({**base, "acao": "erro", "erro": cor.get("aviso", "nao existe na origem")})
            continue
        pre_bloqueio = []
        if cor["veredito"] == "pergunta" and cor.get("motivo") in ("ambiguo", "conflito"):
            pre_bloqueio.append("%s - correlacione no cartao 4 antes de criar" % cor.get("aviso", cor["motivo"]))
        elif cor["veredito"] == "pergunta" and cor.get("motivo") in ("destino_indisponivel", "origem_indisponivel"):
            pre_bloqueio.append("%s - sem isso nao da' para garantir que nao existe la'" % cor.get("aviso", cor["motivo"]))
        # 'ausente' (gente disse que nao existe la') e 'nao_encontrado'/'sem_evidencia'
        # seguem para o plano: e' exatamente o caso de criar.
        try:
            o = pontas.obter(origem).ler_completo("processos", id_)
        except Exception as e:
            cont["erro"] += 1
            itens.append({**base, "acao": "erro", "erro": "nao consegui ler: %s" % str(e)[:160]})
            continue
        if o is None:
            cont["erro"] += 1
            itens.append({**base, "acao": "erro", "erro": "o id %s nao existe em %s" % (id_, origem)})
            continue
        p = o.get("processo") or {}
        voc = _traduzir_tudo(o, t_origem, t_destino, id_)
        clientes = _partes(o, "clientes", "clientes", tab, lado_origem, t_origem, t_destino, id_)
        adversas = _partes(o, "partesContrarias", "partes_adversas", tab, lado_origem,
                           t_origem, t_destino, id_)
        cnj = vinculo.so_digitos(p.get("numero"))
        assinatura = {"cnj": p.get("numero") if len(cnj) == 20 else None,
                      "id_cliente_destino": next((c["id_destino"] for c in clientes
                                                  if c.get("id_destino")), None),
                      "tipo_acao": _texto(p.get("descricaoTipoAcao")),
                      "aberto": str(p.get("aberto") or "")[:10]}
        payload = _payload(o, voc, clientes, adversas, origem, id_)
        bloq, avisos = _bloqueios_e_avisos(voc, clientes, adversas, assinatura, destino)
        bloq = pre_bloqueio + bloq
        plano = {"vocabulario": {d: ({k: t.get(k) for k in ("termo", "id", "texto", "como", "pendente", "acao")}
                                     if isinstance(t, dict) else
                                     [{k: x.get(k) for k in ("termo", "id", "texto", "como", "pendente", "acao")} for x in t])
                                 for d, t in voc.items()},
                 "clientes": [{k: c.get(k) for k in ("id_origem", "nome", "id_destino", "como")}
                              | {"qualificacao": {k: c["qualificacao"].get(k) for k in ("termo", "id", "texto", "pendente")}}
                              for c in clientes],
                 "adversas": [{k: a.get(k) for k in ("id_origem", "nome", "id_destino", "como")}
                              | {"qualificacao": {k: a["qualificacao"].get(k) for k in ("termo", "id", "texto", "pendente")}}
                              for a in adversas],
                 "resumo": {"cnj": p.get("numero") or "", "cliente": (clientes or [{}])[0].get("nome", ""),
                            "adversa": (adversas or [{}])[0].get("nome", ""),
                            "tipo_acao": _texto(p.get("descricaoTipoAcao")),
                            "situacao": _texto(p.get("descricaoSituacao")),
                            "aberto": str(p.get("aberto") or "")[:10]}}
        registro = {"cliente": plano["resumo"]["cliente"]}
        r = fila.planejar("processos", id_, origem, destino, registro, assinatura, payload,
                          lado_origem=lado_origem, bloqueio="; ".join(bloq),
                          extra={"plano": plano, "avisos": avisos, "planejada_por": quem})
        estado = r["intencao"].get("estado")
        if estado == "planejada":
            acao = "bloqueada" if bloq else "livre"
            cont[acao] += 1
        else:
            # ja passou do planejamento (aprovada, criada...): o plano nao e' tocado
            acao = estado
            cont[estado] = cont.get(estado, 0) + 1
        itens.append({**base, "acao": acao, "mudou": r["acao"] in ("planejada", "atualizada"),
                      "intencao_id": r["intencao"]["id"], "estado": estado,
                      "bloqueios": bloq, "avisos": avisos, "plano": plano,
                      "assinatura": assinatura, "segundos": round(time.monotonic() - t1, 2)})
        # agregados para a tela decidir em lote
        for d, t in voc.items():
            ts = t if isinstance(t, list) else [t]
            for x in ts:
                if x.get("pendente"):
                    k = "%s::%s" % (d, x.get("termo"))
                    e = voc_pend.setdefault(k, {"dimensao": d, "termo": x.get("termo"),
                                                "obrigatoria": catalogo.DIMENSOES[d]["obrigatoria"],
                                                "sugestoes": x.get("sugestoes") or [],
                                                "aviso": x.get("aviso") or "", "ids_origem": []})
                    e["ids_origem"].append(id_)
        for c in clientes + adversas:
            q = c["qualificacao"]
            if q.get("pendente"):
                k = "qualificacao::%s" % q.get("termo")
                e = voc_pend.setdefault(k, {"dimensao": "qualificacao", "termo": q.get("termo"),
                                            "obrigatoria": True, "sugestoes": q.get("sugestoes") or [],
                                            "aviso": q.get("aviso") or "", "ids_origem": []})
                if id_ not in e["ids_origem"]:
                    e["ids_origem"].append(id_)
        for c in clientes:
            if not c.get("id_destino"):
                cli_sem_par.setdefault(c["id_origem"], {"id": c["id_origem"], "nome": c.get("nome"),
                                                        "processos": []})["processos"].append(id_)
        for a in adversas:
            if not a.get("id_destino"):
                adv_sem_par.setdefault(a["id_origem"], {"id": a["id_origem"], "nome": a.get("nome"),
                                                        "processos": []})["processos"].append(id_)

    return {"vinculo": v.nome, "de": origem, "para": destino, "lado_origem": lado_origem,
            "rota": depara_ids.rota(t_origem, t_destino),
            "itens": itens, "contagem": cont,
            "vocabulario_pendente": sorted(voc_pend.values(),
                                           key=lambda e: (not e["obrigatoria"], e["dimensao"], e["termo"])),
            "clientes_sem_par": sorted(cli_sem_par.values(), key=lambda c: c["id"]),
            "adversas_sem_par": sorted(adv_sem_par.values(), key=lambda c: c["id"]),
            "fila": fila.contagem(), "segundos": round(time.monotonic() - t0, 1)}


def listar_plano(v: vinculo.Vinculo, lado_origem: str, estado: str | None = None) -> dict:
    """As intencoes deste sentido, com o que a tela precisa (sem o payload inteiro)."""
    origem, destino, _ = correlacao.lados(v, lado_origem)
    fila = criacao.Fila(v.nome)
    out = []
    cont: dict[str, int] = {}
    for it in fila.listar():
        if it.get("de") != origem:
            continue
        cont[it.get("estado", "?")] = cont.get(it.get("estado", "?"), 0) + 1
        if estado and it.get("estado") != estado:
            continue
        out.append({"intencao_id": it["id"], "id_origem": it["id_origem"], "estado": it.get("estado"),
                    "bloqueio": it.get("bloqueio") or "", "avisos": it.get("avisos") or [],
                    "rotulo": it.get("rotulo"), "id_destino": it.get("id_destino"),
                    "resumo": (it.get("plano") or {}).get("resumo") or {},
                    "criada_em": it.get("criada_em"), "replanejada_em": it.get("replanejada_em"),
                    "planejada_por": it.get("planejada_por")})
    return {"vinculo": v.nome, "de": origem, "para": destino, "itens": out, "contagem": cont}


def replanejar(v: vinculo.Vinculo, lado_origem: str, ids: list | None = None,
               quem: str = "tela") -> dict:
    """Refaz o plano das intencoes ainda 'planejada' deste sentido - e' como o
    bloqueio sai depois de parear o cliente ou decidir o vocabulario."""
    origem, _, _ = correlacao.lados(v, lado_origem)
    fila = criacao.Fila(v.nome)
    alvo = [it["id_origem"] for it in fila.listar("planejada")
            if it.get("de") == origem and (ids is None or it["id_origem"] in [str(x) for x in ids])]
    return planejar_ids(v, lado_origem, alvo, quem=quem)

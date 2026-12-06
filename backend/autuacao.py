"""backend/autuacao.py - o pipeline da tela "Autuacao por documentos" (ETD ponta a ponta).

    ENTRADA   : documentos do cliente (upload)
    ESTAGIO 1 : gradeamento  - dedup por SHA256, extensao suportada, teto de tamanho
    ESTAGIO 2 : decantacao   - camada de texto (docs_texto) + classificacao (extracao)
    ESTAGIO 3 : tratamento   - achados por regra; IA so no que sobrou e so se autorizado
    ESTAGIO 4 : filtracao    - dossie unico com autoridade, conflito e confianca
    ESTAGIO 5 : desinfeccao  - a TELA: humano confere campo a campo com a evidencia
    ESTAGIO 6 : distribuicao - vira sessao de import (planilhas) + pecas assinaveis
    TELEMETRIA: por documento (modo, engine, achados, tokens) e por sessao (agregado)
    FALLBACK  : documento ilegivel nao para o lote; ele fica marcado 'precisa_ia'/'sem dado'
    IDEMPOTENTE: reprocessar a mesma sessao nao duplica documento (SHA256) nem perde o
                que o humano ja digitou (campos travados sobrevivem ao reprocessamento)

O QUE ELE NAO FAZ: nao grava no NEXTT (quem grava e' o fluxo que ja existia, sob
confirmacao) e nao decide campo nenhum - so propoe com evidencia (CLAUDE.md 0.1).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

import config
import docs_texto
import agrupador
import dossie
import extracao
import extracao_ia
import mapper_docs
import pecas

DIR_AUTUACOES = config.DATA_DIR / "autuacoes"

# Capacidade declarada (ETD P6). Nao ha 'ilimitado': ha limite conhecido ou surpresa.
MAX_DOCS = 40
MAX_BYTES_DOC = 40 * 1024 * 1024        # 40 MB por arquivo
MAX_BYTES_SESSAO = 300 * 1024 * 1024    # 300 MB por autuacao

# Abaixo disso (caracteres por pagina), o texto do OCR e' ruido e nao vale mandar pra
# IA como texto - vai a imagem. Calibrado: o RG deu ~170 chars de lixo; o TRCT, 2.100.
MIN_CHARS_TEXTO_UTIL = 400

# Documentos que sao um CARTAO PEQUENO fotografado. Para eles o volume de OCR NAO diz
# nada sobre a qualidade do OCR - e' o proxy que o limiar acima usa, e nesta classe ele
# mente. Medido na CNH real (2026-08-19): 580 caracteres (portanto "texto suficiente"),
# mas o CPF saiu como '9703108234'. Mandando o TEXTO, a IA devolveu um CPF com forma
# valida e DIGITO VERIFICADOR ERRADO - o pior desfecho possivel, porque passa no filtro
# de forma e entra na planilha com cara de dado bom. Mandando a IMAGEM, digito valido.
# Diferenca de custo: R$ 0,007 -> R$ 0,011. Meio centavo para nao gravar CPF errado.
TIPOS_CARTAO = {"rg", "cnh", "cpf", "titulo_eleitor"}


class AutuacaoErro(Exception):
    """Erro de uso (vira HTTP 400 na camada de rota)."""


def _dir(sid: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{12}", sid or ""):
        raise AutuacaoErro("id de autuacao invalido")
    return DIR_AUTUACOES / sid


def _arquivo_sessao(sid: str) -> Path:
    return _dir(sid) / "sessao.json"


def carregar(sid: str) -> dict:
    p = _arquivo_sessao(sid)
    if not p.exists():
        raise AutuacaoErro("autuacao {} nao encontrada".format(sid))
    return json.loads(p.read_text(encoding="utf-8"))


def salvar(sid: str, data: dict) -> None:
    p = _arquivo_sessao(sid)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")        # escrita atomica (igual as sessoes do app)
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


def nova() -> dict:
    sid = uuid.uuid4().hex[:12]
    data = {
        "sid": sid,
        "criada_em": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "documentos": [],          # [{sha, arquivo, tipo, texto_modo, achados, ...}]
        "travados": {},            # campo -> valor digitado pelo humano (vence tudo)
        "dossie": {},              # consolidado
        "telemetria": {},
        "pecas": [],
        "sessao_import": "",       # sid da sessao de import gerada em promover()
    }
    (_dir(sid) / "docs").mkdir(parents=True, exist_ok=True)
    salvar(sid, data)
    return data


_CAP_CACHE: dict = {}


def capacidades(recalcular: bool = False) -> dict:
    """O que a maquina consegue fazer hoje - a tela mostra ANTES do upload.

    CACHEADO por processo: isto entra no /api/status, que roda a cada carregamento de
    tela, e a resposta so muda se alguem instalar/desinstalar algo ou mexer na chave de
    IA - casos que pedem reiniciar o servidor de qualquer forma. Sem o cache, cada
    carregamento pagava sondagem de biblioteca, leitura de credencial e varredura da
    pasta de modelos.
    """
    if _CAP_CACHE and not recalcular:
        return _CAP_CACHE
    cap = docs_texto.capacidades()
    ia = extracao_ia.disponivel()
    _CAP_CACHE.clear()
    _CAP_CACHE.update({
        "texto_digital": cap["texto_digital"],
        "ocr_local": cap["ocr_local"],
        "rasterizador": cap["rasterizador"],
        "ia": ia,
        "modelos_peca": pecas.contar_modelos(),
        "limites": {"max_documentos": MAX_DOCS,
                    "max_mb_documento": MAX_BYTES_DOC // (1024 * 1024),
                    "max_mb_sessao": MAX_BYTES_SESSAO // (1024 * 1024)},
        # Sem OCR local, documento escaneado (RG, comprovante) so e' lido pela IA.
        "aviso_scan": ("" if cap["ocr_local"] else
                       "Sem OCR local nesta maquina: documento escaneado (RG, "
                       "comprovante, procuracao assinada) so sera lido se voce "
                       "autorizar a leitura por IA - ou digitado a mao."),
    })
    return _CAP_CACHE


def adicionar_documento(sid: str, nome: str, conteudo: bytes) -> dict:
    """Grava 1 documento na autuacao. Dedup por SHA256 (P2: subir 2x nao duplica)."""
    data = carregar(sid)
    if len(data["documentos"]) >= MAX_DOCS:
        raise AutuacaoErro("limite de {} documentos por autuacao".format(MAX_DOCS))
    if len(conteudo) > MAX_BYTES_DOC:
        raise AutuacaoErro("'{}' tem {:.1f} MB - o teto por arquivo e' {} MB".format(
            nome, len(conteudo) / 1048576, MAX_BYTES_DOC // 1048576))
    total = sum(d.get("bytes", 0) for d in data["documentos"]) + len(conteudo)
    if total > MAX_BYTES_SESSAO:
        raise AutuacaoErro("a autuacao passaria de {} MB no total".format(
            MAX_BYTES_SESSAO // 1048576))
    ext = Path(nome).suffix.lower()
    if ext not in docs_texto.EXT_SUPORTADAS:
        raise AutuacaoErro("'{}': extensao {} nao suportada (aceito: {})".format(
            nome, ext or "(sem)", ", ".join(sorted(docs_texto.EXT_SUPORTADAS))))

    sha = hashlib.sha256(conteudo).hexdigest()
    for d in data["documentos"]:
        if d["sha"] == sha:
            return {"duplicado": True, "documento": d}

    seguro = re.sub(r"[^\w\.\- ]", "_", Path(nome).name)[:120]
    destino = _dir(sid) / "docs" / "{}_{}".format(sha[:8], seguro)
    destino.write_bytes(conteudo)
    reg = {"sha": sha, "arquivo": Path(nome).name, "caminho": str(destino),
           "bytes": len(conteudo), "tipo": "", "tipo_confianca": 0.0,
           "texto_modo": "", "engine": "", "paginas": 0, "precisa_ia": None,
           "achados": [], "n_achados": 0, "n_campos": 0, "erro": "", "processado": False,
           "ia": {"chamou_ia": False, "tokens_in": 0, "tokens_out": 0, "erro": ""}}
    data["documentos"].append(reg)
    salvar(sid, data)
    return {"duplicado": False, "documento": reg}


def remover_documento(sid: str, sha: str) -> dict:
    data = carregar(sid)
    antes = len(data["documentos"])
    for d in list(data["documentos"]):
        if d["sha"] == sha:
            try:
                Path(d["caminho"]).unlink(missing_ok=True)
            except Exception:
                pass
            data["documentos"].remove(d)
    if len(data["documentos"]) == antes:
        raise AutuacaoErro("documento nao encontrado nesta autuacao")
    data = _reconsolidar(data)
    salvar(sid, data)
    return data


def _vale_perguntar_ia(reg: dict, txt: dict, achados: list) -> bool:
    """Vale gastar token neste documento?

    Medido em 2026-08-19: uma pagina da resolucao da ANEEL custou R$ 0,0077 para devolver
    ZERO campos, e uma do estatuto de sindicato R$ 0,0120 para devolver um. Num maco de
    89 paginas isso vira dinheiro de verdade.

    A regra ingenua seria "'outro' sem achado nenhum nao vai para a IA". Ela esta ERRADA:
    a identidade do RONIVON tambem caiu em 'outro' com zero achados, e a visao entregou 7
    campos. Bloquear ali seria perder exatamente o caso que a IA existe para resolver.

    O que separa os dois nao e' o tipo nem a contagem - e' o VOLUME DE TEXTO:

        norma ANEEL       1.915 chars, 0 achados  -> foi lido, nao e' documento de cliente
        estatuto          3.222 chars, 1 achado   -> idem
        identidade (foto)   255 chars, 0 achados  -> o OCR e' que falhou; a visao resolve

    Texto FARTO e nada extraido = documento que o pipeline leu bem e que nao tem os dados;
    a IA nao vai inventar o que nao esta la'. Texto ESCASSO = leitura falhou, e a imagem
    ainda nao foi vista por ninguem.

    So vale para 'outro'. Tipo reconhecido sempre pergunta - se o classificador sabe o que
    e', o documento tem os campos daquele tipo em algum lugar.
    """
    if reg.get("tipo") and reg["tipo"] != "outro":
        return True
    texto = txt.get("texto") or ""
    por_pagina = len(texto) / max(txt.get("paginas") or 1, 1)
    if por_pagina < MIN_CHARS_TEXTO_UTIL:
        return True                       # pouco texto: a imagem ainda pode falar

    # Texto ARTICULADO (Art., incisos, paragrafos, 'redacao dada por') e' norma ou
    # estatuto. Nunca e' documento de cliente, por mais que cite CPF ou endereco no meio -
    # e o estatuto do sindicato citava. Por isso 'articulado' vence a contagem de achados:
    # um ou dois campos soltos numa norma sao colisao, nao dado do cliente.
    articulado = len(extracao._RX_ARTICULADO.findall(extracao._up(texto))) >= 3
    if articulado and len(achados) <= 2:
        return False
    return True


def _processar_documento(reg: dict, usar_ia: bool) -> dict:
    """Um documento: texto -> tipo -> achados por regra -> (opcional) IA no que faltou."""
    txt = docs_texto.extrair(reg["caminho"])
    reg.update(texto_modo=txt["modo"], engine=txt["engine"], paginas=txt["paginas"],
               precisa_ia=txt["precisa_ia"], erro=txt["erro"])
    out = extracao.extrair_achados(reg["arquivo"], txt["texto"])
    reg["tipo"] = out["classificacao"]["tipo"]
    reg["tipo_confianca"] = out["classificacao"]["confianca"]
    reg["tipo_por"] = out["classificacao"]["por"]
    reg["achados"] = out["achados"]

    if usar_ia:
        # So pergunta o que a REGRA nao resolveu NESTE documento, e so o que o tipo
        # dele tem autoridade para responder - perguntar endereco a uma CTPS e' pagar
        # token por ruido.
        achou = {a["campo"] for a in out["achados"] if a.get("valor")}
        aut = extracao.AUTORIDADE.get(reg["tipo"])
        alvo = [c for c in mapper_docs.DESEJADOS_IA
                if c not in achou and (aut is None or c in aut)]
        if alvo and _vale_perguntar_ia(reg, txt, out["achados"]):
            # Texto de OCR CURTO nao e' texto: e' ruido. Mandar isso pra IA como
            # 'texto do documento' e' pagar token para ela ler 'CARTEIRA DEDE NTIDADE'
            # (foi o que o RG real produziu). Nesses casos vai a IMAGEM. Documento com
            # OCR farto (o TRCT deu 4.270 caracteres) continua indo como texto, que e'
            # muito mais barato que imagem.
            texto = txt["texto"] or ""
            por_paginas = len(texto) / max(txt.get("paginas") or 1, 1)
            usar_visao = (txt["modo"] in ("sem_texto", "erro")
                          or (txt["modo"] == "ocr" and por_paginas < MIN_CHARS_TEXTO_UTIL)
                          # cartao pequeno vai SEMPRE de imagem, tenha o OCR rendido
                          # quanto for - ver TIPOS_CARTAO
                          or (txt["modo"] == "ocr" and reg["tipo"] in TIPOS_CARTAO))
            res = extracao_ia.ler(reg["caminho"], reg["tipo"], alvo, texto=texto,
                                  usar_visao=usar_visao)
            # MESMO portao de forma que os achados por regra. A IA responde em prosa
            # quando nao acha o campo ('Nao consta no documento') e, sem este filtro,
            # a frase entrava no dossie e ia parar na planilha - foi o que aconteceu
            # com o campo 'ctps' na medicao de 2026-08-18. O prompt ja pede omissao;
            # isto e' a rede embaixo.
            reg["achados"] += [a for a in res["achados"]
                               if extracao._plausivel(a["campo"],
                                                      extracao._limpar(a["campo"], a["valor"]))]
            reg["ia"] = dict(res["telemetria"])
            reg["ia"]["erro"] = res["erro"]
    reg["n_achados"] = len(reg["achados"])
    # ACHADO nao e' CAMPO. O extrator especifico e o generico costumam produzir o mesmo
    # campo, e ai a contagem infla: o comprovante marcava 16 achados para 8 campos, e o
    # comprovante da Receita marcava 8 para 5. O dossie sempre consolidou certo - o
    # numero e' que mentia, inclusive na tela ("16 campo(s)") e nas medicoes que eu
    # mesmo relatei durante o desenvolvimento (2026-08-25).
    #
    # Os dois ficam: achado repetido nao e' lixo, e' o segundo extrator concordando -
    # informacao que o dossie usa para desempatar. O que muda e' QUAL numero se mostra.
    reg["n_campos"] = len({a["campo"] for a in reg["achados"]})
    reg["processado"] = True
    return reg


def _reconsolidar(data: dict) -> dict:
    docs = [{"arquivo": d["arquivo"],
             "classificacao": {"tipo": d.get("tipo", "")},
             "achados": d.get("achados", [])} for d in data["documentos"]]
    cons = dossie.consolidar(docs, travados=data.get("travados") or {})
    data["dossie"] = cons["campos"]
    tel = dict(cons["telemetria"])
    tel["documentos_processados"] = sum(1 for d in data["documentos"] if d.get("processado"))
    tel["documentos_sem_texto"] = sum(1 for d in data["documentos"]
                                      if d.get("texto_modo") == "sem_texto")
    tel["tokens_in"] = sum((d.get("ia") or {}).get("tokens_in", 0) for d in data["documentos"])
    tel["tokens_out"] = sum((d.get("ia") or {}).get("tokens_out", 0) for d in data["documentos"])
    tel["documentos_com_ia"] = sum(1 for d in data["documentos"]
                                   if (d.get("ia") or {}).get("chamou_ia"))
    data["telemetria"] = tel
    # Agrupamento por pessoa: roda DEPOIS da extracao e ANTES de qualquer decisao
    # sobre o dossie. Ele nao altera nada - so diz se o lote tem mais de um cliente.
    data["agrupamento"] = agrupador.agrupar(data["documentos"])
    data["pendencias"] = mapper_docs.pendencias(data["dossie"])
    if data["agrupamento"].get("varias_pessoas"):
        # Sinal mais forte que a divergencia campo a campo: aqui sabemos QUANTAS
        # pessoas e QUAIS documentos sao de cada uma. Peca com o nome errado e' pior
        # que peca nao gerada (CLAUDE.md 0.1 - quem separa e' o humano).
        data["pendencias"]["pode_gerar"] = False
        data["pendencias"]["varias_pessoas"] = [
            g["rotulo"] for g in data["agrupamento"]["grupos"]]
    return data


def processar(sid: str, usar_ia: bool = False, reprocessar: bool = False) -> dict:
    """Le os documentos pendentes e reconsolida o dossie.

    usar_ia=True e' decisao HUMANA e custa dinheiro: so entra por clique explicito.
    reprocessar=True refaz tambem os ja lidos (util depois de autorizar a IA).
    """
    data = carregar(sid)
    if not data["documentos"]:
        raise AutuacaoErro("nenhum documento nesta autuacao")
    for reg in data["documentos"]:
        if reg.get("processado") and not reprocessar:
            continue
        try:
            _processar_documento(reg, usar_ia)
        except Exception as e:                # P3: 1 documento ruim nao para o lote
            reg["erro"] = "falha ao processar: {}".format(e)
            reg["processado"] = True
    data = _reconsolidar(data)
    salvar(sid, data)
    return data


def definir_campo(sid: str, campo: str, valor: str) -> dict:
    """Humano fixa (ou limpa) um campo. Vence qualquer documento e sobrevive ao
    reprocessamento - e' a 'desinfeccao' do ETD virando estado."""
    data = carregar(sid)
    travados = data.setdefault("travados", {})
    if str(valor or "").strip():
        travados[campo] = valor
    else:
        travados.pop(campo, None)
    data = _reconsolidar(data)
    salvar(sid, data)
    return data


def _exige_uma_pessoa(data: dict, acao: str) -> None:
    """Recusa qualquer SAIDA quando a sessao tem mais de um cliente.

    O agrupador ja sabia disso e o _reconsolidar ja marcava pendencias.pode_gerar=False.
    A marca nao servia para nada: quem gera a peca nunca a consultava, e o
    montar_sessao_import recalculava as pendencias do zero - e o calculo do
    mapper_docs olha campo faltando e campo divergente, nao QUANTAS pessoas ha'.

    Medido em 2026-08-26, pelo endpoint publico: sessao com 3 pessoas (agrupamento
    correto, varias_pessoas=True) gerou a peca assim mesmo, com o nome de uma so. A
    tela estava protegida porque le a marca; a API nao - e e' com a API que o bot fala.

    Nao ha' bypass de proposito. Peca com o nome errado sai assinavel e com cara de
    certa: o erro so aparece quando alguem confere, ou quando ninguem confere. Quem
    separa e' o humano (CLAUDE.md 0.1) - e separar e' barato: sao duas sessoes.
    """
    ag = data.get("agrupamento") or {}
    if not ag.get("varias_pessoas"):
        return
    rotulos = [(g.get("rotulo") or "(sem nome)") for g in (ag.get("grupos") or [])]
    raise AutuacaoErro(
        "esta autuacao tem {} pessoas ({}). {} sairia com o nome de uma so delas. "
        "Envie os documentos de cada pessoa em uma autuacao separada, ou remova os "
        "das outras nesta.".format(
            len(rotulos), "; ".join(rotulos[:4]) + ("; ..." if len(rotulos) > 4 else ""),
            acao))


# ---- estagio 6: vira sessao de import (o caminho que ja existia) ----------
def montar_sessao_import(sid: str, trabalhista: bool = True) -> dict:
    """Dossie -> sessao no MESMO formato do minerar.

    Este e' o ponto da economia: a partir daqui valem, sem uma linha nova, o
    gerar-xlsx, o dedup contra o destino, o validar/importar em lotes e o criar-pasta.
    """
    data = carregar(sid)
    _exige_uma_pessoa(data, "a importacao")
    campos = data.get("dossie") or {}
    pend = mapper_docs.pendencias(campos)
    if not pend["pode_gerar"]:
        raise AutuacaoErro("faltam campos obrigatorios: {}".format(
            ", ".join(pend["obrigatorios_faltando"])))

    cliente = mapper_docs.map_cliente(campos)
    processo = mapper_docs.map_processo(campos, trabalhista=trabalhista, id_linha=1)
    adversa = mapper_docs.map_parte_adversa(campos)

    return {
        "origem": "documentos",
        "tipo": "processos",
        "fonte": "autuacao",
        "autuacao_sid": sid,
        "processos": [processo],
        "clientes": [cliente],
        "partes_adversas": [adversa] if adversa else [],
        "anexos": {}, "fichas": {},
        "consolidado": [{
            "proc_id": 1,
            "resumo": {"numero": "", "cliente": cliente["nome_completo_razao_social"],
                       "parte_adversa": processo.get("Parte_Adversa_01", ""),
                       "situacao": "", "tipo_acao": "", "unidade": processo.get("Unidade", "")},
            "processo": processo, "clientes": [cliente], "anexos": [], "fichas": [],
        }],
        "erros": [], "xlsx": {}, "validacao": {}, "import": {},
    }


def registrar_sessao_import(sid: str, sessao_sid: str) -> None:
    data = carregar(sid)
    data["sessao_import"] = sessao_sid
    salvar(sid, data)


# ---- estagio 6b: pecas ----------------------------------------------------
def gerar_pecas(sid: str, modelos: list[str], fazer_pdf: bool = False,
                extra: dict | None = None) -> dict:
    """Gera as pecas locais (assinaveis na hora) a partir dos modelos escolhidos."""
    data = carregar(sid)
    _exige_uma_pessoa(data, "a peca")
    campos = data.get("dossie") or {}
    if not (campos.get("nome_completo_razao_social") or {}).get("valor"):
        raise AutuacaoErro("sem nome do cliente no dossie - a peca sairia em branco")
    disponiveis = {m["arquivo"]: m["caminho"] for m in pecas.listar_modelos()}
    alvos = [m for m in (modelos or []) if m in disponiveis]
    if not alvos:
        raise AutuacaoErro("nenhum modelo valido escolhido (disponiveis: {})".format(
            ", ".join(disponiveis) or "nenhum em modelos/"))

    destino = _dir(sid) / "pecas"
    destino.mkdir(parents=True, exist_ok=True)
    nome_cli = re.sub(r"[^\w ]", "", (campos["nome_completo_razao_social"]["valor"]))[:40]
    saidas = []
    for m in alvos:
        saida = destino / "{} - {}".format(Path(m).stem.upper(), nome_cli or "CLIENTE")
        r = pecas.gerar(disponiveis[m], campos, str(saida.with_suffix(".docx")), extra)
        reg = {"modelo": m, "docx": r["saida"], "substituicoes": r["substituicoes"],
               "nao_resolvidos": r["nao_resolvidos"], "pdf": "", "pdf_erro": ""}
        if fazer_pdf:
            conv = pecas.converter_pdf(r["saida"])
            reg["pdf"] = conv.get("pdf", "")
            reg["pdf_erro"] = "" if conv.get("ok") else conv.get("erro", "")
        saidas.append(reg)
    data["pecas"] = saidas
    salvar(sid, data)
    return {"ok": True, "pecas": saidas}


def listar() -> list[dict]:
    """Autuacoes existentes (mais recentes primeiro) - para a tela retomar o trabalho."""
    DIR_AUTUACOES.mkdir(parents=True, exist_ok=True)
    out = []
    for p in DIR_AUTUACOES.glob("*/sessao.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        nome = ((d.get("dossie") or {}).get("nome_completo_razao_social") or {}).get("valor", "")
        out.append({"sid": d.get("sid"), "criada_em": d.get("criada_em", ""),
                    "cliente": nome, "documentos": len(d.get("documentos", [])),
                    "sessao_import": d.get("sessao_import", "")})
    return sorted(out, key=lambda x: x["criada_em"], reverse=True)

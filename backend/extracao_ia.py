"""backend/extracao_ia.py - leitura por IA do que a REGRA nao conseguiu (ETD estagio 3).

Este modulo e' o CARO. Ele so entra depois que extracao.py ja rodou e so para os campos
que continuaram vazios - e a lista de campos vai no prompt, entao o custo e' proporcional
ao buraco, nao ao acervo.

DUAS PORTAS:
  texto : documento com camada de texto que o regex nao decifrou (layout exotico).
  visao : documento SEM texto (scan). Hoje, nesta maquina, e' a UNICA porta que le
          RG / comprovante / procuracao, porque nao ha Tesseract (ver docs_texto).

CHAVE (CLAUDE.md 0.8): sai de core/uriel_credenciais.py - cada tenant paga a PROPRIA
conta. Nao ha chave embutida aqui. Sem chave -> disponivel()=False e o pipeline segue
sem IA (a tela pede digitacao). Degradar e' o comportamento correto, nao a excecao.

TETO (ETD P6): MAX_PAGINAS_VISAO paginas por documento e MAX_CHARS_TEXTO caracteres por
chamada. Documento gigante nao vira conta gigante silenciosa - ele e' cortado e o corte
aparece no retorno ('paginas_enviadas').

CONFIANCA: o que vem da IA entra com teto de 0.80. Ela nao ganha o 0.95 do digito
verificador nem do rotulo explicito - e' hipotese qualificada, e a tela marca assim
(CLAUDE.md 0.2: a IA opina; quem decide e' o humano).
"""
from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import re
import sys
from pathlib import Path

import config
import docs_texto

MAX_PAGINAS_VISAO = 3
MAX_CHARS_TEXTO = 12000
TETO_CONFIANCA_IA = 0.80
# Teto do lado maior da imagem enviada. 1600 e' generoso DEPOIS do recorte no bloco de
# conteudo; antes do recorte, era o que reduzia a letra do RG a ~8 px (ver _img_b64).
MAX_LADO_IMAGEM = 1600
MODELO_PADRAO = "claude-haiku-4-5-20251001"   # leitura de formulario nao pede modelo grande

LEXIS_ROOT = config.ROOT.parent.parent.parent
TENANT = os.environ.get("LEXIS_TENANT", "R.RODRIGUES")

# Campos que a IA pode preencher. Lista fechada: sem isso o modelo inventa chave nova
# e o mapeamento pro template quebra em silencio.
CAMPOS_PEDIVEIS = [
    "nome_completo_razao_social", "cpf_cnpj", "rg_inscricao_estadual", "orgao_emissor",
    "data_de_nascimento", "estado_civil", "nacionalidade", "profissao", "sexo",
    "nome_pai", "nome_mae", "ctps", "ctps_serie", "nit_pis_pasep", "cnh",
    "telefone_1", "email", "cep", "uf", "cidade", "bairro", "logradouro", "numero",
    "complemento", "_empregador", "_cnpj_empregador", "_data_admissao",
    "_data_demissao", "_motivo_rescisao", "_funcao", "_salario",
]


def _cred() -> dict:
    """Credencial de IA do tenant. Reusa a camada oficial; nao inventa caminho de chave."""
    try:
        # APPEND, nunca insert(0): a raiz do LEXIS tem um pacote 'app/' com __init__.py,
        # e este servidor tambem se chama 'app'. Na frente do path, a raiz do LEXIS
        # sequestraria um 'import app' posterior (o reload do uvicorn, por exemplo).
        if str(LEXIS_ROOT) not in sys.path:
            sys.path.append(str(LEXIS_ROOT))
        from core import uriel_credenciais
        return uriel_credenciais.derivar_flat(TENANT) or {}
    except Exception:
        # LEXIS nao importavel (transpositor rodando isolado): aceita a env var padrao
        k = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        return {"anthropic_api_key": k} if k else {}


def _api_key() -> str | None:
    c = _cred()
    k = (c.get("anthropic_api_key") or "").strip()
    return k or None


def _modelo() -> str:
    c = _cred()
    return (c.get("modelo_claude_lite") or "").strip() or MODELO_PADRAO


def disponivel() -> dict:
    """{ok, motivo, modelo} - a tela mostra isto ANTES de o humano subir documento.

    LOCALIZA o pacote sem importar (find_spec): esta funcao entra no /api/status, que roda
    a cada carregamento de tela - importar o anthropic (httpx+pydantic) ali era custo puro.
    """
    if importlib.util.find_spec("anthropic") is None:
        return {"ok": False, "motivo": "pacote 'anthropic' nao instalado", "modelo": ""}
    if not _api_key():
        return {"ok": False, "modelo": "",
                "motivo": "sem chave de IA para o tenant {} "
                          "(storage/tenants/<T>/cowork/uriel_credenciais.json)".format(TENANT)}
    return {"ok": True, "motivo": "", "modelo": _modelo()}


_INSTRUCAO = (
    "Voce le documentos juridicos brasileiros e devolve APENAS os dados que ESTAO no "
    "documento. Regras invioláveis:\n"
    "1. Nao invente. Campo que nao aparece no documento: omita do JSON.\n"
    "2. Nao deduza a partir de conhecimento geral - so o que esta escrito/visivel.\n"
    "3. Datas em DD/MM/AAAA. CPF em 000.000.000-00. UF com 2 letras.\n"
    "4. Para cada campo devolva o trecho onde o leu, em 'evidencia'.\n"
    "5. 'confianca' 0..1 = o quanto o documento e' legivel NAQUELE ponto.\n"
    'Formato: {"campos":[{"campo":"...","valor":"...","confianca":0.0,"evidencia":"..."}]}'
)


def _prompt(tipo_doc: str, faltantes: list[str]) -> str:
    """Pede os campos. O FORMATO da resposta vai no system prompt (_INSTRUCAO).

    Nao repetir o formato aqui de proposito: instrucao duplicada em dois lugares
    diverge no primeiro ajuste que alguem faz so num deles.
    """
    return ("Documento: {}\n"
            "Extraia SOMENTE estes campos (os demais ja foram lidos por outro meio):\n"
            "{}\n"
            "Se um campo nao estiver no documento, simplesmente nao inclua."
            ).format(tipo_doc, ", ".join(faltantes))



def _parse(resposta: str) -> list[dict]:
    """Aceita JSON cercado de texto/markdown, nos DOIS formatos que o modelo usa.

    A versao anterior so aceitava o envelope {'campos':[{'campo':..,'valor':..}]}. O
    prompt, porem, NUNCA pediu esse formato - ele so lista os campos. Entao o modelo
    respondia as vezes achatado, {'cpf_cnpj': '000...'}, e o parser jogava a resposta
    inteira fora EM SILENCIO: 'chamou_ia: true', token gasto, zero achados, nenhum erro.

    Medido em 2026-08-19 num Comprovante de Situacao Cadastral no CPF: o modelo leu os
    tres campos corretamente e o sistema registrou que nao achou nada.
    """
    txt = (resposta or "").strip()
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return []

    itens = obj.get("campos")
    if not isinstance(itens, list):
        # forma ACHATADA: {campo: valor} ou {campo: {valor:.., confianca:..}}
        itens = []
        for chave, val in obj.items():
            if isinstance(val, dict):
                itens.append({"campo": chave, "valor": val.get("valor"),
                              "confianca": val.get("confianca", 0.6),
                              "evidencia": val.get("evidencia", "")})
            elif val is not None and not isinstance(val, (list, dict)):
                itens.append({"campo": chave, "valor": val})

    out = []
    for c in itens:
        if not isinstance(c, dict):
            continue
        campo = str(c.get("campo") or "").strip()
        valor = str(c.get("valor") or "").strip()
        if campo not in CAMPOS_PEDIVEIS or not valor:
            continue
        try:
            conf = float(c.get("confianca", 0.6))
        except Exception:
            conf = 0.6
        out.append({"campo": campo, "valor": valor,
                    "confianca": round(min(max(conf, 0.1), TETO_CONFIANCA_IA), 2),
                    "evidencia": str(c.get("evidencia") or "")[:180], "fonte": "ia"})
    return out


def _img_b64(img, max_lado: int = MAX_LADO_IMAGEM) -> tuple[str, str]:
    """PIL -> (base64 PNG, media_type).

    RECORTA no bloco de conteudo antes de reduzir. Sem isso, um documento pequeno
    digitalizado em folha A4 (RG, CPF, CNH) chega com a letra em ~8 px e a IA erra a
    transcricao de forma PLAUSIVEL - medido no RG real: 4 dos 6 campos vieram errados
    ('SSPO-CE' por 'SSPDS-CE', 'ALDENEIRA' por 'ALDENIRA'), justamente o tipo de erro
    que passa numa conferencia rapida. Recortando, o mesmo cartao ocupa a imagem toda.
    """
    from PIL import Image
    im = docs_texto.preparar_para_ocr(img, cinza=False)   # recorta + amplia, mantem cor
    if max(im.size) > max_lado:
        r = max_lado / float(max(im.size))
        im = im.resize((int(im.size[0] * r), int(im.size[1] * r)), Image.LANCZOS)
    buf = io.BytesIO()
    im.convert("RGB").save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode(), "image/png"


def ler(caminho: str, tipo_doc: str, faltantes: list[str], texto: str = "",
        usar_visao: bool | None = None) -> dict:
    """Le o documento pela IA e devolve {achados, telemetria, erro}.

    faltantes = campos que a regra NAO resolveu. Lista vazia -> nao chama nada
    (o caso mais barato de todos e o mais comum quando o documento e' digital).
    """
    base = {"achados": [], "erro": "", "telemetria": {
        "chamou_ia": False, "modo": "", "tokens_in": 0, "tokens_out": 0,
        "paginas_enviadas": 0, "modelo": ""}}
    faltantes = [c for c in (faltantes or []) if c in CAMPOS_PEDIVEIS]
    if not faltantes:
        return base
    dsp = disponivel()
    if not dsp["ok"]:
        base["erro"] = dsp["motivo"]
        return base

    import anthropic
    cli = anthropic.Anthropic(api_key=_api_key())
    modelo = _modelo()
    tem_texto = bool((texto or "").strip())
    visao = (not tem_texto) if usar_visao is None else usar_visao

    conteudo: list = []
    if visao:
        imgs = docs_texto.rasterizar(caminho, max_paginas=MAX_PAGINAS_VISAO, escala=2.0)
        if not imgs:
            base["erro"] = "nao foi possivel rasterizar o documento para leitura por imagem"
            return base
        for im in imgs:
            b64, mt = _img_b64(im)
            conteudo.append({"type": "image", "source": {
                "type": "base64", "media_type": mt, "data": b64}})
        base["telemetria"]["paginas_enviadas"] = len(imgs)
        base["telemetria"]["modo"] = "visao"
    else:
        conteudo.append({"type": "text",
                         "text": "TEXTO DO DOCUMENTO:\n" + texto[:MAX_CHARS_TEXTO]})
        base["telemetria"]["modo"] = "texto"
    conteudo.append({"type": "text", "text": _prompt(tipo_doc, faltantes)})

    try:
        r = cli.messages.create(model=modelo, max_tokens=1500, system=_INSTRUCAO,
                                messages=[{"role": "user", "content": conteudo}])
    except Exception as e:                      # P3: falha de IA nao derruba a autuacao
        base["erro"] = "falha na chamada de IA: {}".format(e)
        return base

    txt = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
    achados = _parse(txt)
    for a in achados:
        a["doc"] = Path(caminho).name
        a["tipo_doc"] = tipo_doc
    base["achados"] = achados
    base["telemetria"].update(
        chamou_ia=True, modelo=modelo,
        tokens_in=getattr(r.usage, "input_tokens", 0),
        tokens_out=getattr(r.usage, "output_tokens", 0))
    return base

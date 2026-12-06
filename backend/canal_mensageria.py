"""backend/canal_mensageria.py - porta de entrada por CHAT para a autuacao.

O QUE FAZ: recebe documentos por chat (Telegram ou WhatsApp), joga na MESMA autuacao que
a tela usa, processa e responde com o resumo + o link para conferencia humana.

NOME DO MODULO: nasceu como canal_whatsapp.py e foi renomeado quando o Telegram entrou.
A camada de negocio nunca soube qual transporte estava embaixo - o nome antigo e' que
mentia sobre isso. Trocar de canal e' uma linha em config/mensageria.json.

TELEGRAM PRIMEIRO, DE PROPOSITO (2026-08-18): valida o fluxo inteiro sem webhook, sem
tunel, sem dominio e sem aprovacao da Meta - o bot busca as mensagens por long polling.
O que se aprende ali vale igual para o WhatsApp, que so acrescenta a burocracia.

O QUE NAO FAZ, DE PROPOSITO: nao devolve a peca pronta pelo chat. A procuracao so sai
depois que alguem confere o dossie na tela (CLAUDE.md 0.1). O campo que so a IA le e'
justamente o mais sujeito a erro - medido: o orgao emissor saiu errado no RG real. Peca
juridica com dado nao conferido circulando por WhatsApp e' risco que a economia de dois
cliques nao paga.

TRANSPORTE AGNOSTICO (decisao do Felipe, 2026-08-18): dois drivers, mesma interface.
  meta_cloud - WhatsApp Business Platform oficial. Numero verificado + webhook HTTPS
               publico + assinatura HMAC. Dentro da janela de 24h (o cliente escreveu
               primeiro, que e' sempre o caso aqui) nao ha template nem custo por
               mensagem. E' o caminho sem risco de banimento.
  evolution  - Evolution API / Baileys, conectado por QR num WhatsApp comum. Sobe em
               minutos e nao custa nada. AVISO REGISTRADO: viola os Termos do WhatsApp
               e o numero pode ser banido sem aviso. Escolhido conscientemente para a
               fase 1; a troca para o oficial e' 1 linha no config, sem tocar em codigo.

FLUXO (ETD - este modulo e' um segundo bico de ENTRADA do mesmo cano):
  webhook -> autoriza remetente -> baixa a midia -> anexa a uma autuacao aberta daquele
  telefone (janela de sessao) -> responde "recebi" NA HORA -> processa em 2o plano ->
  responde resumo + link.

POR QUE 2o PLANO: a Meta espera 200 em poucos segundos e reenvia o evento se demorar;
o OCR leva 20-30s por documento. Processar dentro do webhook geraria timeout e
duplicidade. O webhook so enfileira.

SEGURANCA: webhook e' endpoint PUBLICO. Tres travas, todas obrigatorias:
  1. assinatura do provedor (HMAC do app secret na Meta; token compartilhado no Evolution)
  2. allowlist de remetentes (fase 1: so a equipe interna)
  3. teto de documentos e de tamanho por remetente (o de autuacao ja existe)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import autuacao
import mapper_docs
import config

ARQ_CONFIG = config.CONFIG_DIR / "mensageria.json"
ARQ_CONFIG_LEGADO = config.CONFIG_DIR / "whatsapp.json"
ARQ_SESSOES = config.DATA_DIR / "mensageria_sessoes.json"

# Quanto tempo os documentos de um mesmo telefone caem na MESMA autuacao. Cliente manda
# RG, depois comprovante, depois CTPS em mensagens separadas - e' um atendimento so.
JANELA_SESSAO_S = 6 * 3600
# Teto de mensagens por remetente por hora (anti-abuso; o teto de documentos e' do autuacao)
MAX_MSGS_HORA = 60

_LOCK = threading.Lock()


# ---- configuracao ---------------------------------------------------------
def cfg() -> dict:
    """Config do canal. Ausente = canal DESLIGADO (nao e' erro: e' o estado padrao).

    Aceita o nome antigo (whatsapp.json) para nao quebrar quem ja configurou antes da
    renomeacao - mensageria.json tem precedencia.
    """
    arq = ARQ_CONFIG if ARQ_CONFIG.exists() else ARQ_CONFIG_LEGADO
    if not arq.exists():
        return {"habilitado": False, "driver": "",
                "_motivo": "config/mensageria.json ausente (copie de mensageria.example.json)"}
    try:
        return json.loads(arq.read_text(encoding="utf-8"))
    except Exception as e:
        return {"habilitado": False, "driver": "",
                "_motivo": "{} invalido: {}".format(arq.name, e)}


def _env(nome: str) -> str:
    return os.environ.get(nome, "").strip()


def so_digitos(numero: str) -> str:
    return re.sub(r"\D", "", str(numero or ""))


def remetente_autorizado(numero: str) -> tuple[bool, str]:
    """Allowlist. Fase 1 = so a equipe interna; fase 2 abre para cliente final.

    Sem allowlist configurada o canal RECUSA tudo - falha fechada. Um webhook publico
    que aceita qualquer numero e' um canal aberto para o mundo mandar PDF no seu disco.
    """
    c = cfg()
    permitidos = {so_digitos(n) for n in (c.get("remetentes_autorizados") or [])}
    if not permitidos:
        return False, "nenhum remetente autorizado configurado (allowlist vazia)"
    d = so_digitos(numero)
    if d in permitidos:
        return True, ""
    # tolera o 9o digito e o DDI 55 ausentes/presentes
    for p in permitidos:
        if d.endswith(p[-8:]) and len(p) >= 8:
            return True, ""
    return False, "remetente {} fora da allowlist".format(d[-4:].rjust(len(d), "*"))


# ---- estado: telefone -> autuacao aberta ----------------------------------
def _sessoes() -> dict:
    if not ARQ_SESSOES.exists():
        return {}
    try:
        return json.loads(ARQ_SESSOES.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _salvar_sessoes(d: dict) -> None:
    tmp = ARQ_SESSOES.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, ARQ_SESSOES)


def autuacao_do_telefone(numero: str, criar: bool = True) -> str | None:
    """Autuacao aberta daquele telefone dentro da janela; cria se preciso."""
    d = so_digitos(numero)
    with _LOCK:
        ses = _sessoes()
        reg = ses.get(d)
        if reg and (time.time() - reg.get("visto_em", 0)) < JANELA_SESSAO_S:
            try:
                autuacao.carregar(reg["sid"])          # confirma que ainda existe
                reg["visto_em"] = time.time()
                _salvar_sessoes(ses)
                return reg["sid"]
            except autuacao.AutuacaoErro:
                pass                                    # apagada: abre outra
        if not criar:
            return None
        nova = autuacao.nova()
        ses[d] = {"sid": nova["sid"], "visto_em": time.time(),
                  "aberta_em": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        _salvar_sessoes(ses)
        return nova["sid"]


def encerrar_sessao(numero: str) -> None:
    with _LOCK:
        ses = _sessoes()
        ses.pop(so_digitos(numero), None)
        _salvar_sessoes(ses)


# ---- drivers de transporte ------------------------------------------------
class DriverBase:
    """Interface que o resto do modulo enxerga. Trocar de driver nao muda nada acima."""

    nome = "base"

    def verificar_assinatura(self, corpo: bytes, cabecalhos: dict) -> tuple[bool, str]:
        raise NotImplementedError

    def normalizar(self, payload: dict) -> list[dict]:
        """payload cru -> [{de, nome, tipo, texto, midia_id, arquivo, mime, msg_id}]"""
        raise NotImplementedError

    def baixar_midia(self, msg: dict) -> bytes:
        raise NotImplementedError

    def enviar_texto(self, para: str, texto: str) -> dict:
        raise NotImplementedError


class DriverMetaCloud(DriverBase):
    """WhatsApp Business Platform (Graph API). Oficial, sem risco de banimento."""

    nome = "meta_cloud"

    def __init__(self, c: dict):
        self.versao = c.get("versao_api") or "v21.0"
        self.phone_id = c.get("phone_number_id") or ""
        self.token = _env("WHATSAPP_TOKEN")
        self.app_secret = _env("WHATSAPP_APP_SECRET")
        self.verify_token = _env("WHATSAPP_VERIFY_TOKEN")
        self.base = "https://graph.facebook.com/{}".format(self.versao)

    def verificar_assinatura(self, corpo: bytes, cabecalhos: dict) -> tuple[bool, str]:
        # HMAC-SHA256 do corpo CRU com o app secret (X-Hub-Signature-256: sha256=...)
        if not self.app_secret:
            return False, "WHATSAPP_APP_SECRET nao configurado"
        env = (cabecalhos.get("x-hub-signature-256")
               or cabecalhos.get("X-Hub-Signature-256") or "")
        if not env.startswith("sha256="):
            return False, "assinatura ausente"
        esperado = hmac.new(self.app_secret.encode(), corpo, hashlib.sha256).hexdigest()
        return (hmac.compare_digest(esperado, env[7:]), "assinatura nao confere")

    def normalizar(self, payload: dict) -> list[dict]:
        out = []
        for entrada in payload.get("entry", []) or []:
            for mudanca in entrada.get("changes", []) or []:
                valor = mudanca.get("value", {}) or {}
                perfis = {p.get("wa_id"): (p.get("profile", {}) or {}).get("name", "")
                          for p in (valor.get("contacts") or [])}
                for msg in valor.get("messages", []) or []:
                    tipo = msg.get("type")
                    reg = {"de": msg.get("from", ""), "nome": perfis.get(msg.get("from"), ""),
                           "msg_id": msg.get("id", ""), "tipo": tipo, "texto": "",
                           "midia_id": "", "arquivo": "", "mime": ""}
                    if tipo == "text":
                        reg["texto"] = (msg.get("text") or {}).get("body", "")
                    elif tipo in ("document", "image"):
                        m = msg.get(tipo) or {}
                        reg["midia_id"] = m.get("id", "")
                        reg["mime"] = m.get("mime_type", "")
                        reg["arquivo"] = m.get("filename") or ""
                        reg["texto"] = m.get("caption", "") or ""
                    out.append(reg)
        return out

    def baixar_midia(self, msg: dict) -> bytes:
        import requests
        h = {"Authorization": "Bearer {}".format(self.token)}
        meta = requests.get("{}/{}".format(self.base, msg["midia_id"]), headers=h, timeout=30)
        meta.raise_for_status()
        url = meta.json().get("url")
        if not url:
            raise RuntimeError("Graph API nao devolveu url da midia")
        r = requests.get(url, headers=h, timeout=120)     # a url tambem exige o Bearer
        r.raise_for_status()
        return r.content

    def enviar_texto(self, para: str, texto: str) -> dict:
        import requests
        r = requests.post(
            "{}/{}/messages".format(self.base, self.phone_id),
            headers={"Authorization": "Bearer {}".format(self.token),
                     "Content-Type": "application/json"},
            json={"messaging_product": "whatsapp", "to": so_digitos(para),
                  "type": "text", "text": {"preview_url": True, "body": texto}},
            timeout=30)
        return {"status": r.status_code, "resposta": r.text[:300]}


class DriverEvolution(DriverBase):
    """Evolution API (Baileys). Nao-oficial: numero pode ser banido - risco aceito."""

    nome = "evolution"

    def __init__(self, c: dict):
        self.base = (c.get("evolution_base_url") or "").rstrip("/")
        self.instancia = c.get("evolution_instancia") or ""
        self.apikey = _env("EVOLUTION_APIKEY")
        self.segredo = _env("EVOLUTION_WEBHOOK_SECRET")

    def verificar_assinatura(self, corpo: bytes, cabecalhos: dict) -> tuple[bool, str]:
        # O Evolution nao assina o corpo: usamos um segredo compartilhado em header.
        if not self.segredo:
            return False, "EVOLUTION_WEBHOOK_SECRET nao configurado"
        env = (cabecalhos.get("x-webhook-secret") or cabecalhos.get("X-Webhook-Secret") or "")
        return (hmac.compare_digest(self.segredo, env), "segredo do webhook nao confere")

    def normalizar(self, payload: dict) -> list[dict]:
        dados = payload.get("data") or {}
        if isinstance(dados, list):
            dados = dados[0] if dados else {}
        chave = dados.get("key") or {}
        if chave.get("fromMe"):
            return []                                   # eco da propria resposta
        remetente = so_digitos((chave.get("remoteJid") or "").split("@")[0])
        msg = dados.get("message") or {}
        reg = {"de": remetente, "nome": dados.get("pushName", ""),
               "msg_id": chave.get("id", ""), "tipo": "text", "texto": "",
               "midia_id": chave.get("id", ""), "arquivo": "", "mime": "",
               "_bruto": dados}
        if "conversation" in msg:
            reg["texto"] = msg["conversation"]
        elif "extendedTextMessage" in msg:
            reg["texto"] = (msg["extendedTextMessage"] or {}).get("text", "")
        elif "documentMessage" in msg:
            d = msg["documentMessage"] or {}
            reg.update(tipo="document", arquivo=d.get("fileName", ""),
                       mime=d.get("mimetype", ""), texto=d.get("caption", "") or "")
        elif "imageMessage" in msg:
            d = msg["imageMessage"] or {}
            reg.update(tipo="image", mime=d.get("mimetype", ""),
                       texto=d.get("caption", "") or "")
        return [reg]

    def baixar_midia(self, msg: dict) -> bytes:
        import base64

        import requests
        # O Evolution pode ja mandar o base64 no proprio evento (webhook_base64=true).
        bruto = msg.get("_bruto") or {}
        b64 = bruto.get("message", {}).get("base64") or bruto.get("base64")
        if b64:
            return base64.b64decode(b64)
        r = requests.post(
            "{}/chat/getBase64FromMediaMessage/{}".format(self.base, self.instancia),
            headers={"apikey": self.apikey, "Content-Type": "application/json"},
            json={"message": {"key": {"id": msg["midia_id"]}}, "convertToMp4": False},
            timeout=120)
        r.raise_for_status()
        dados = r.json()
        b64 = dados.get("base64") or (dados.get("data") or {}).get("base64")
        if not b64:
            raise RuntimeError("Evolution nao devolveu base64 da midia")
        return base64.b64decode(b64)

    def enviar_texto(self, para: str, texto: str) -> dict:
        import requests
        r = requests.post(
            "{}/message/sendText/{}".format(self.base, self.instancia),
            headers={"apikey": self.apikey, "Content-Type": "application/json"},
            json={"number": so_digitos(para), "text": texto},
            timeout=30)
        return {"status": r.status_code, "resposta": r.text[:300]}


class DriverTelegram(DriverBase):
    """Telegram Bot API por LONG POLLING.

    Sem webhook, sem tunel, sem dominio, sem aprovacao de plataforma: o bot pergunta ao
    Telegram se chegou algo (getUpdates). E' por isso que ele valida o fluxo hoje, e o
    WhatsApp so acrescenta burocracia por cima do mesmo caminho.

    'Assinatura' aqui e' o proprio token: as mensagens vem da conexao autenticada que NOS
    abrimos com a API, nao de um endpoint publico que qualquer um pode chamar. A trava que
    continua valendo integralmente e' a allowlist de chat_id.
    """

    nome = "telegram"
    API = "https://api.telegram.org"

    def __init__(self, c: dict):
        self.token = _env("TELEGRAM_BOT_TOKEN")
        # TRANSP_TELEGRAM_API (05/12/2026): só para ensaio, aponta para um Telegram falso; vazio = o de verdade
        self.API = _env("TRANSP_TELEGRAM_API").rstrip("/") or DriverTelegram.API
        self.base = "{}/bot{}".format(self.API, self.token)

    def verificar_assinatura(self, corpo: bytes, cabecalhos: dict) -> tuple[bool, str]:
        # Polling nao passa por webhook. Se um dia usarmos webhook do Telegram, a trava
        # e' o secret_token do setWebhook - nao existe HMAC do corpo como na Meta.
        return True, ""

    def normalizar(self, payload: dict) -> list[dict]:
        msg = payload.get("message") or payload.get("channel_post") or {}
        if not msg:
            return []
        chat = msg.get("chat") or {}
        de = msg.get("from") or {}
        reg = {"de": str(chat.get("id", "")), "nome": de.get("first_name", "") or chat.get("title", ""),
               "msg_id": str(msg.get("message_id", "")), "tipo": "text", "texto": "",
               "midia_id": "", "arquivo": "", "mime": ""}
        # 'chaves' vai para o log: quando uma foto some, o que responde POR QUE e' a
        # forma do update, nao o codigo. Sem isso o diagnostico e' adivinhacao - foi o
        # que aconteceu em 2026-08-19 com duas imagens que cairam no ramo de ajuda.
        reg["chaves"] = sorted(k for k in msg if k not in ("chat", "from", "date",
                                                           "message_id"))
        if msg.get("document"):
            d = msg["document"]
            reg.update(tipo="document", midia_id=d.get("file_id", ""),
                       arquivo=d.get("file_name", ""), mime=d.get("mime_type", ""),
                       bytes=d.get("file_size") or 0,
                       texto=msg.get("caption", "") or "")
        elif msg.get("photo"):
            maior = sorted(msg["photo"], key=lambda p: p.get("file_size", 0))[-1]
            reg.update(tipo="image", midia_id=maior.get("file_id", ""),
                       mime="image/jpeg", texto=msg.get("caption", "") or "")
        else:
            # Midia que o pipeline nao le (video, audio, figurinha, contato...). Antes
            # caia no texto vazio e o bot respondia a ajuda generica, como se o usuario
            # tivesse escrito algo - resposta que nao ajuda quem acabou de mandar um
            # arquivo. Agora e' um tipo proprio, com resposta propria.
            for chave, rotulo in (("video", "video"), ("animation", "GIF"),
                                  ("audio", "audio"), ("voice", "audio"),
                                  ("video_note", "video"), ("sticker", "figurinha"),
                                  ("contact", "contato"), ("location", "localizacao")):
                if msg.get(chave):
                    reg.update(tipo="midia_nao_lida", arquivo=rotulo,
                               texto=msg.get("caption", "") or "")
                    return [reg]
            reg["texto"] = msg.get("text", "") or ""
        return [reg]

    def baixar_midia(self, msg: dict) -> bytes:
        import requests
        r = requests.get("{}/getFile".format(self.base),
                         params={"file_id": msg["midia_id"]}, timeout=30)
        r.raise_for_status()
        caminho = ((r.json().get("result") or {}).get("file_path") or "")
        if not caminho:
            raise RuntimeError("Telegram nao devolveu file_path")
        b = requests.get("{}/file/bot{}/{}".format(self.API, self.token, caminho), timeout=120)
        b.raise_for_status()
        return b.content

    def enviar_texto(self, para: str, texto: str) -> dict:
        import requests
        r = requests.post("{}/sendMessage".format(self.base),
                          json={"chat_id": para, "text": texto,
                                "parse_mode": "Markdown",
                                "disable_web_page_preview": False},
                          timeout=30)
        return {"status": r.status_code, "resposta": r.text[:300]}

    # ---- long polling ----
    def buscar_atualizacoes(self, offset: int, espera: int = 25) -> list[dict]:
        import requests
        r = requests.get("{}/getUpdates".format(self.base),
                         params={"offset": offset, "timeout": espera,
                                 "allowed_updates": json.dumps(["message"])},
                         timeout=espera + 15)
        r.raise_for_status()
        return r.json().get("result") or []

    def eu(self) -> dict:
        import requests
        r = requests.get("{}/getMe".format(self.base), timeout=20)
        return r.json()


def driver() -> DriverBase | None:
    c = cfg()
    if not c.get("habilitado"):
        return None
    return {"meta_cloud": DriverMetaCloud, "evolution": DriverEvolution,
            "telegram": DriverTelegram}.get(
        c.get("driver", ""), lambda _c: None)(c)


def status() -> dict:
    """Diagnostico para o /api/status e para a tela - diz o que falta, nao so 'off'."""
    c = cfg()
    d = driver()
    faltando = []
    if c.get("habilitado"):
        if c.get("driver") == "telegram":
            if not _env("TELEGRAM_BOT_TOKEN"):
                faltando.append("TELEGRAM_BOT_TOKEN (config/.env) - peça ao @BotFather")
        elif c.get("driver") == "meta_cloud":
            faltando = [v for v in ("WHATSAPP_TOKEN", "WHATSAPP_APP_SECRET",
                                    "WHATSAPP_VERIFY_TOKEN") if not _env(v)]
            if not c.get("phone_number_id"):
                faltando.append("phone_number_id (whatsapp.json)")
        elif c.get("driver") == "evolution":
            faltando = [v for v in ("EVOLUTION_APIKEY", "EVOLUTION_WEBHOOK_SECRET")
                        if not _env(v)]
            if not c.get("evolution_base_url"):
                faltando.append("evolution_base_url (whatsapp.json)")
        else:
            faltando.append("driver deve ser 'telegram', 'meta_cloud' ou 'evolution'")
        if not (c.get("remetentes_autorizados") or []):
            faltando.append("remetentes_autorizados (allowlist vazia = recusa tudo)")
    return {
        "habilitado": bool(c.get("habilitado")),
        "driver": c.get("driver", ""),
        "pronto": bool(c.get("habilitado")) and not faltando and d is not None,
        "faltando": faltando,
        "motivo": c.get("_motivo", ""),
        "url_publica": c.get("url_publica", ""),
        "usar_ia": bool(c.get("usar_ia")),
        "remetentes": len(c.get("remetentes_autorizados") or []),
        "sessoes_abertas": len(_sessoes()),
        # sem isto a tela nao distingue "canal ligado" de "bot realmente ouvindo"
        "poller": dict(_POLLER) if c.get("driver") == "telegram" else None,
    }


# ---- orquestracao: o que fazer com cada mensagem --------------------------
GATILHOS_PROCESSAR = ("pronto", "processar", "acabou", "so isso", "ok", "fim", "terminei")
GATILHOS_ENCERRAR = ("cancelar", "novo cliente", "nova autuacao", "recomecar")
# Reenviar o mesmo arquivo NAO reprocessa: a deduplicacao por SHA impede, e ela e'
# necessaria (sem ela o mesmo documento entra duas vezes e duplica achado no dossie).
# Entao a releitura precisa de um pedido EXPLICITO - e de uma forma de pedir.
# Teto de DOWNLOAD do Bot API do Telegram. Nao e' escolha nossa: o getFile recusa acima
# disto, e a mensagem de erro que ele devolve nao explica nada.
#
# Importa muito aqui: o procedimento administrativo, que e' a fonte mais rica do acervo
# (14 a 26 campos por arquivo, de graca), tem tipicamente 2 a 32 MB - boa parte passa do
# teto. Sem esta checagem o usuario recebe 'nao consegui baixar' sem saber que o problema
# e' tamanho, e sem saber que existe outro caminho.
MAX_BYTES_TELEGRAM = 20 * 1024 * 1024


GATILHOS_REPROCESSAR = ("reprocessar", "ler de novo", "refazer", "de novo", "reler")

_HORA = {}   # telefone -> [timestamps] (limite simples de vazao em memoria)


def _dentro_do_limite(numero: str) -> bool:
    agora = time.time()
    d = so_digitos(numero)
    janela = [t for t in _HORA.get(d, []) if agora - t < 3600]
    janela.append(agora)
    _HORA[d] = janela
    return len(janela) <= MAX_MSGS_HORA


def _nome_arquivo(msg: dict, indice: int) -> str:
    """Nome util para o classificador: e' por ele que 'RG.pdf' vira tipo=rg."""
    nome = (msg.get("arquivo") or "").strip()
    if nome:
        return nome
    ext = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png",
           "image/webp": ".webp"}.get((msg.get("mime") or "").split(";")[0], ".pdf")
    legenda = re.sub(r"[^\w \-]", "", (msg.get("texto") or "").strip())[:40]
    return "{}{}".format(legenda or "documento_{}".format(indice), ext)


def _link_da_tela(sid: str) -> str:
    # na célula do hub o endereço vem do hubctl (https://transpositor.<domínio>), não do mensageria.json
    base = (_env("TRANSP_URL_PUBLICA") or cfg().get("url_publica") or "").rstrip("/")
    return "{}/?autuacao={}".format(base, sid) if base else "(configure url_publica)"


MAX_CAMPOS_NO_CHAT = 22        # o Telegram corta em 4096 chars; 22 campos cabem folgado


def _campos_para_conferir(campos: dict) -> list[str]:
    """Os dados extraidos, em texto, para o usuario CONFERIR sem abrir a tela.

    "9 campos extraidos" nao deixa ninguem conferir nada - so avisa que algo aconteceu.
    Quem recebe precisa ver o VALOR para bater com o documento que tem na mao, e precisa
    saber em quais valores nao confiar.

    Duas marcas, e so duas, porque marca demais vira ruido:
      (?)  confianca abaixo de 0.60 - hipotese, o humano decide (CLAUDE.md 6)
      (!)  documentos divergindo neste campo
    """
    linhas = []
    for campo in mapper_docs.em_ordem(campos):
        v = campos.get(campo) or {}
        marca = ""
        if v.get("conflito"):
            marca = "  (!)"
        elif (v.get("confianca") or 0) < 0.60:
            marca = "  (?)"
        linhas.append("{}: {}{}".format(mapper_docs.rotulo(campo), v.get("valor", ""), marca))
    return linhas


def _resumo(sid: str) -> str:
    d = autuacao.carregar(sid)
    t = d.get("telemetria") or {}
    p = d.get("pendencias") or {}
    campos = (d.get("dossie") or {})
    nome = (campos.get("nome_completo_razao_social") or {}).get("valor", "")
    linhas = ["*Documentos processados*"]
    if nome and not (p.get("identidades_divergentes") or []) and not (d.get("agrupamento") or {}).get("varias_pessoas"):
        linhas.append("Cliente: {}".format(nome))
    linhas.append("{} documentos - {} campos extraidos".format(
        t.get("documentos_processados", 0), t.get("campos_preenchidos", 0)))
    if t.get("tokens_in"):
        linhas.append("IA usada em {} documento(s)".format(t.get("documentos_com_ia", 0)))
    if p.get("obrigatorios_faltando"):
        linhas.append("FALTA preencher: {}".format(", ".join(p["obrigatorios_faltando"])))
    # Pessoas diferentes vem ANTES de qualquer outro aviso, e com os valores lado a
    # lado: "5 campos divergindo" nao diz que sao DUAS PESSOAS.
    # O agrupamento sabe QUANTAS pessoas e QUAIS documentos sao de cada uma; a
    # divergencia campo a campo so sabe que algo bateu diferente. Prefere o primeiro
    # e cai no segundo se o agrupamento nao teve base para decidir.
    grup = d.get("agrupamento") or {}
    div = p.get("identidades_divergentes") or []
    if grup.get("varias_pessoas"):
        linhas.append("")
        linhas.append("*ATENCAO: isto parece ser {} clientes, nao um.*".format(
            len(grup["grupos"])))
        for g in grup["grupos"]:
            linhas.append("  {} - {}".format(
                g["rotulo"], ", ".join(x["arquivo"] for x in g["documentos"])))
        if grup.get("nao_atribuidos"):
            linhas.append("  sem dono definido: {}".format(
                ", ".join(x["arquivo"] for x in grup["nao_atribuidos"])))
        linhas.append("")
        linhas.append("Nao vou gerar peca assim. Escreva *cancelar* e mande um")
        linhas.append("cliente de cada vez.")
    elif div:
        linhas.append("")
        linhas.append("*ATENCAO: documentos divergindo sobre QUEM e' o cliente.*")
        for it in div[:3]:
            for v in (it.get("versoes") or [])[:2]:
                linhas.append("  {}: {}  ({})".format(
                    it["campo"].replace("_", " "), v.get("valor", ""), v.get("doc", "")))
        linhas.append("Confira na tela antes de gerar qualquer peca.")
    elif p.get("conflitos"):
        linhas.append("{} campo(s) com documentos divergindo - confira".format(
            len(p["conflitos"])))
    # Os campos so entram quando o lote e' de UMA pessoa. Com dois clientes o dossie
    # e' uma mistura dos dois, e lista-lo como se fosse um cadastro convida a conferir
    # dado que nao corresponde a pessoa nenhuma.
    if not grup.get("varias_pessoas"):
        conf = _campos_para_conferir(campos)
        if conf:
            linhas.append("")
            linhas.append("*Confira os dados:*")
            linhas += conf[:MAX_CAMPOS_NO_CHAT]
            if len(conf) > MAX_CAMPOS_NO_CHAT:
                linhas.append("... e mais {} campo(s) na tela".format(
                    len(conf) - MAX_CAMPOS_NO_CHAT))
            if any("(?)" in x for x in conf):
                linhas.append("(?) confianca baixa - confira no documento")
            if any("(!)" in x for x in conf):
                linhas.append("(!) documentos divergindo neste campo")
    linhas.append("")
    bloqueado = bool((p.get("identidades_divergentes") or []) or (d.get("agrupamento") or {}).get("varias_pessoas"))
    linhas.append("Confira na tela:" if bloqueado else "Confira e gere a procuracao aqui:")
    linhas.append(_link_da_tela(sid))
    return "\n".join(linhas)


def _processar_em_segundo_plano(sid: str, para: str, reprocessar: bool = False) -> None:
    """Roda o pipeline e responde. Fora do webhook: leva dezenas de segundos."""
    drv = driver()
    try:
        autuacao.processar(sid, usar_ia=bool(cfg().get("usar_ia")),
                           reprocessar=reprocessar)
        texto = _resumo(sid)
    except Exception as e:                                # P3: erro vira aviso, nao silencio
        texto = ("Nao consegui processar os documentos: {}\n\n"
                 "Eles estao salvos - abra a tela para conferir:\n{}"
                 ).format(str(e)[:150], _link_da_tela(sid))
    if drv:
        try:
            drv.enviar_texto(para, texto)
        except Exception:
            pass                                          # sem canal de volta: nada a fazer


def _resposta_duplicado(sid: str, doc: dict, n: int) -> str:
    """Reenvio do mesmo arquivo: mostra o que JA foi lido dele e oferece as saidas."""
    linhas = ["Esse arquivo eu ja tenho (*{}*) - nao vou duplicar.".format(
        doc.get("arquivo", "documento"))]
    if not doc.get("processado"):
        linhas.append("Ele ainda nao foi lido. Escreva *pronto* para eu ler.")
    else:
        achados = [a for a in (doc.get("achados") or []) if a.get("valor")]
        tipo = mapper_docs.TIPO_DOC_LABEL.get(doc.get("tipo") or "",
                                              doc.get("tipo") or "?")
        linhas.append("")
        linhas.append("*Isto foi o que li dele* ({}):".format(tipo))
        vistos = set()
        for a in achados[:MAX_CAMPOS_NO_CHAT]:
            if a["campo"] in vistos:
                continue
            vistos.add(a["campo"])
            linhas.append("{}: {}{}".format(
                mapper_docs.rotulo(a["campo"]), a["valor"],
                "  (?)" if (a.get("confianca") or 0) < 0.60 else ""))
        if not vistos:
            linhas.append("nenhum campo - ilegivel ou fora dos tipos que eu leio")
    linhas.append("")
    # So oferece releitura se ja houve leitura - senao a resposta manda fazer duas
    # coisas contraditorias ao mesmo tempo.
    if doc.get("processado"):
        linhas.append("Quer que eu leia de novo? Escreva *reprocessar*.")
    linhas.append("Para ver tudo junto: {}".format(_link_da_tela(sid)))
    return "\n".join(linhas)


def tratar_mensagem(msg: dict) -> dict:
    """Uma mensagem normalizada -> acao + resposta imediata. NAO faz OCR aqui."""
    drv = driver()
    if drv is None:
        return {"acao": "ignorado", "motivo": "canal desligado"}
    de = msg.get("de", "")
    ok, motivo = remetente_autorizado(de)
    if not ok:
        return {"acao": "recusado", "motivo": motivo}     # silencio: nao confirma o numero
    if not _dentro_do_limite(de):
        return {"acao": "recusado", "motivo": "limite de mensagens por hora"}

    texto = (msg.get("texto") or "").strip().lower()

    if msg.get("tipo") in ("document", "image"):
        sid = autuacao_do_telefone(de)
        tam = msg.get("bytes") or 0
        if tam > MAX_BYTES_TELEGRAM:
            # Dizer o TAMANHO e o CAMINHO ALTERNATIVO. 'Nao consegui baixar' sozinho faz
            # o usuario reenviar o mesmo arquivo e falhar de novo.
            drv.enviar_texto(de, (
                "Esse arquivo tem *{:.0f} MB* e o Telegram so me deixa baixar ate {} MB."
                "{}Mande por aqui, que nao tem esse limite:{}{}").format(
                    tam / 1048576, MAX_BYTES_TELEGRAM // 1048576,
                    chr(10), chr(10), _link_da_tela(sid)))
            print("[canal] RECUSADO POR TAMANHO {:.1f} MB > {} MB  {}".format(
                tam / 1048576, MAX_BYTES_TELEGRAM // 1048576,
                msg.get("arquivo", "")), flush=True)
            return {"acao": "grande_demais", "sid": sid, "bytes": tam}
        try:
            conteudo = drv.baixar_midia(msg)
        except Exception as e:
            # O motivo tem que ir para o LOG tambem, nao so para o usuario: sem isso
            # 'erro_midia' e' indistinguivel de qualquer outra falha de rede.
            print("[canal] ERRO AO BAIXAR {!r}: {}".format(
                msg.get("arquivo", ""), str(e)[:160]), flush=True)
            drv.enviar_texto(de, "Nao consegui baixar esse arquivo ({}).{}Se for grande, "
                                 "mande pela tela: {}".format(
                                     str(e)[:80], chr(10), _link_da_tela(sid)))
            return {"acao": "erro_midia", "sid": sid, "motivo": str(e)[:160]}
        nome = _nome_arquivo(msg, len(autuacao.carregar(sid).get("documentos", [])) + 1)
        try:
            r = autuacao.adicionar_documento(sid, nome, conteudo)
        except autuacao.AutuacaoErro as e:
            drv.enviar_texto(de, "Nao deu para aceitar '{}': {}".format(nome, e))
            return {"acao": "recusado_documento", "sid": sid}
        n = len(autuacao.carregar(sid).get("documentos", []))
        if r["duplicado"]:
            # Reenviar o mesmo arquivo quase sempre quer dizer 'nao vi o resultado' ou
            # 'acho que leu errado'. Responder so 'ja tenho' e' beco sem saida: nao
            # mostra o que foi lido nem oferece caminho. A resposta traz o que aquele
            # documento rendeu e as duas saidas (reprocessar, ou abrir a tela).
            drv.enviar_texto(de, _resposta_duplicado(sid, r.get("documento") or {}, n))
            return {"acao": "documento", "sid": sid, "arquivo": nome, "duplicado": True}
        aviso = "Recebi *{}* ({} no total).".format(nome, n)
        drv.enviar_texto(de, aviso + "\nMande os proximos ou escreva *pronto* quando terminar.")
        return {"acao": "documento", "sid": sid, "arquivo": nome, "duplicado": r["duplicado"]}

    if msg.get("tipo") == "midia_nao_lida":
        drv.enviar_texto(de, "Recebi um {}, mas eu so leio documento: *PDF, JPG, PNG* "
                             "ou foto.\nSe mandou do celular, use o clipe e escolha a "
                             "imagem - ou tire a foto pela camera.".format(
                                 msg.get("arquivo") or "arquivo"))
        return {"acao": "midia_nao_lida", "tipo_midia": msg.get("arquivo", "")}

    if any(g in texto for g in GATILHOS_ENCERRAR):
        encerrar_sessao(de)
        drv.enviar_texto(de, "Certo, comecei do zero. Pode mandar os documentos do proximo cliente.")
        return {"acao": "encerrou_sessao"}

    if any(texto == g or texto.startswith(g) for g in GATILHOS_REPROCESSAR):
        sid = autuacao_do_telefone(de, criar=False)
        if not sid or not autuacao.carregar(sid).get("documentos"):
            drv.enviar_texto(de, "Nao tenho documento nenhum para reler.")
            return {"acao": "sem_documentos"}
        drv.enviar_texto(de, "Relendo TODOS os documentos do zero. Ja te aviso.")
        threading.Thread(target=_processar_em_segundo_plano, args=(sid, de, True),
                         daemon=True).start()
        return {"acao": "reprocessando", "sid": sid}

    if any(texto == g or texto.startswith(g) for g in GATILHOS_PROCESSAR):
        sid = autuacao_do_telefone(de, criar=False)
        if not sid or not autuacao.carregar(sid).get("documentos"):
            drv.enviar_texto(de, "Ainda nao recebi nenhum documento. Mande RG, comprovante de "
                                 "residencia, CTPS, TRCT - o que tiver.")
            return {"acao": "sem_documentos"}
        drv.enviar_texto(de, "Processando... isso leva um minuto. Ja te aviso.")
        threading.Thread(target=_processar_em_segundo_plano, args=(sid, de),
                         daemon=True).start()
        return {"acao": "processando", "sid": sid}

    drv.enviar_texto(de, "Me mande os documentos do cliente (RG, comprovante, CTPS, TRCT) "
                         "e escreva *pronto* quando terminar.")
    return {"acao": "ajuda"}


def tratar_evento(corpo: bytes, cabecalhos: dict) -> dict:
    """Porta do webhook: valida a assinatura e trata cada mensagem do lote."""
    drv = driver()
    if drv is None:
        return {"ok": False, "motivo": "canal desligado", "http": 200}
    valida, motivo = drv.verificar_assinatura(corpo, cabecalhos)
    if not valida:
        return {"ok": False, "motivo": motivo, "http": 403}
    try:
        payload = json.loads(corpo.decode("utf-8"))
    except Exception as e:
        return {"ok": False, "motivo": "payload invalido: {}".format(e), "http": 400}
    resultados = []
    for msg in drv.normalizar(payload):
        try:
            resultados.append(tratar_mensagem(msg))
        except Exception as e:                            # nunca derruba o webhook
            resultados.append({"acao": "erro", "erro": str(e)[:200]})
    return {"ok": True, "mensagens": len(resultados), "resultados": resultados, "http": 200}


def desafio_verificacao(params: dict) -> tuple[int, str]:
    """Handshake do webhook da Meta (GET com hub.challenge). So no driver oficial."""
    c = cfg()
    if c.get("driver") != "meta_cloud":
        return 404, "verificacao so se aplica ao driver meta_cloud"
    esperado = _env("WHATSAPP_VERIFY_TOKEN")
    if not esperado:
        return 500, "WHATSAPP_VERIFY_TOKEN nao configurado"
    if params.get("hub.mode") == "subscribe" and params.get("hub.verify_token") == esperado:
        return 200, str(params.get("hub.challenge", ""))
    return 403, "token de verificacao nao confere"


# ---- long polling do Telegram (dispensa webhook/tunel) --------------------
ARQ_OFFSET = config.DATA_DIR / "telegram_offset.json"
_POLLER = {"rodando": False, "erro": "", "ultima": 0.0, "tratadas": 0,
           "ultima_recusa": None, "ultima_msg": None}


def _offset() -> int:
    try:
        return int(json.loads(ARQ_OFFSET.read_text(encoding="utf-8")).get("offset", 0))
    except Exception:
        return 0


def _salvar_offset(v: int) -> None:
    ARQ_OFFSET.write_text(json.dumps({"offset": v}), encoding="utf-8")


def polling_telegram(parar: threading.Event | None = None) -> None:
    """Busca mensagens no Telegram para sempre. Roda em thread daemon.

    O offset e' PERSISTIDO: se o servidor reiniciar, o bot nao reprocessa o que ja
    tratou (o Telegram guarda as atualizacoes ate serem confirmadas, e sem isso um
    restart reprocessaria documentos e responderia duas vezes).
    """
    _POLLER["rodando"] = True
    espera_erro = 5
    while not (parar and parar.is_set()):
        drv = driver()
        if not isinstance(drv, DriverTelegram):
            _POLLER["erro"] = "driver ativo nao e' telegram"
            _POLLER["rodando"] = False
            return
        try:
            atualizacoes = drv.buscar_atualizacoes(_offset())
            _POLLER["erro"] = ""
            espera_erro = 5
            for upd in atualizacoes:
                _salvar_offset(int(upd.get("update_id", 0)) + 1)
                for msg in drv.normalizar(upd):
                    try:
                        r = tratar_mensagem(msg)
                        _POLLER["tratadas"] += 1
                        _POLLER["ultima_msg"] = {
                            "tipo": msg.get("tipo", ""), "acao": r.get("acao", ""),
                            "arquivo": msg.get("arquivo", ""),
                            "mime": msg.get("mime", ""),
                            "chaves": msg.get("chaves", []),
                        }
                        print("[canal] tipo={} acao={} arquivo={!r} mime={!r} chaves={}"
                              .format(msg.get("tipo", ""), r.get("acao", ""),
                                      msg.get("arquivo", ""), msg.get("mime", ""),
                                      msg.get("chaves", [])), flush=True)
                        # Recusar em silencio e' a trava certa para o REMETENTE (nao
                        # confirma que o chat existe). No nosso log tem que aparecer:
                        # senao um chat_id errado na allowlist fica identico a "nao
                        # chegou nada", e o diagnostico vira adivinhacao.
                        if r.get("acao") == "recusado":
                            _POLLER["ultima_recusa"] = {
                                "chat_id": msg.get("de", ""),
                                "nome": msg.get("nome", ""),
                                "motivo": r.get("motivo", ""),
                            }
                            print("[canal] RECUSADO chat_id={} ({}) - {}".format(
                                msg.get("de", ""), msg.get("nome", ""),
                                r.get("motivo", "")), flush=True)
                    except Exception as e:
                        _POLLER["erro"] = "ao tratar: {}".format(str(e)[:150])
            _POLLER["ultima"] = time.time()
        except Exception as e:
            # Rede caiu, token errado, outro poller no mesmo bot (409): espera e tenta
            # de novo com recuo. Derrubar a thread deixaria o canal mudo sem aviso.
            _POLLER["erro"] = str(e)[:200]
            time.sleep(espera_erro)
            espera_erro = min(espera_erro * 2, 120)
    _POLLER["rodando"] = False


def iniciar_polling_se_configurado() -> dict:
    """Chamado no startup do servidor. So sobe a thread se o canal for telegram."""
    c = cfg()
    if not (c.get("habilitado") and c.get("driver") == "telegram"):
        return {"iniciado": False, "motivo": "canal telegram nao habilitado"}
    if _POLLER["rodando"]:
        return {"iniciado": False, "motivo": "ja rodando"}
    if not _env("TELEGRAM_BOT_TOKEN"):
        return {"iniciado": False, "motivo": "TELEGRAM_BOT_TOKEN ausente"}
    threading.Thread(target=polling_telegram, daemon=True, name="telegram-poller").start()
    return {"iniciado": True}


def status_poller() -> dict:
    return dict(_POLLER)

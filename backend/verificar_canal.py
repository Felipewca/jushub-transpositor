"""backend/verificar_canal.py - confere a configuracao do canal de chat (Telegram/WhatsApp).

Rode DEPOIS de preencher config/mensageria.json e config/.env:

    python verificar_canal.py                 # so confere
    python verificar_canal.py 6013511966      # confere e MANDA uma mensagem de teste

Cada item diz o que esta errado e onde arrumar - "nao funcionou" sem diagnostico e' o
que faz perder uma tarde nesse tipo de integracao.

O envio de teste so acontece se voce passar o numero na linha de comando: mandar
mensagem e' acao para fora, nao roda por acidente.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sys

import canal_mensageria
import config

sys.stdout.reconfigure(encoding="utf-8")

OK, ERRO, AVISO = "  [ok]   ", "  [ERRO] ", "  [aviso]"


def _linha(estado, texto, detalhe=""):
    print("{} {}".format(estado, texto))
    if detalhe:
        print("           {}".format(detalhe))


def _verificar_telegram(c, st) -> int:
    """Checagem do canal Telegram. Menos pecas que o WhatsApp: token, allowlist, link."""
    problemas = 0

    if canal_mensageria._env("TELEGRAM_BOT_TOKEN"):
        _linha(OK, "TELEGRAM_BOT_TOKEN preenchido")
    else:
        _linha(ERRO, "TELEGRAM_BOT_TOKEN vazio",
               "config/.env - fale com o @BotFather no Telegram: /newbot")
        problemas += 1

    n = len(c.get("remetentes_autorizados") or [])
    if n:
        _linha(OK, "allowlist com {} chat_id(s)".format(n))
        print("           no Telegram sao CHAT IDs, nao telefones")
    else:
        _linha(ERRO, "allowlist VAZIA - o canal recusa tudo",
               "coloque os chat_id da equipe em remetentes_autorizados")
        problemas += 1

    url = (c.get("url_publica") or "").rstrip("/")
    if url:
        _linha(OK, "url_publica = {}".format(url))
        print("           link que volta no chat: {}/?autuacao=<id>".format(url))
        if "127.0.0.1" in url or "localhost" in url:
            _linha(AVISO, "localhost so abre na propria maquina",
                   "para abrir no celular use o IP da rede (http://192.168.x.x:8770) ou o tunel")
    else:
        _linha(ERRO, "url_publica vazia", "sem ela o chat responde sem link para conferir")
        problemas += 1

    _linha(OK if c.get("habilitado") else AVISO,
           "habilitado = {}".format(bool(c.get("habilitado"))),
           "" if c.get("habilitado") else "mude para true e REINICIE o servidor para o bot comecar a ouvir")

    print("-" * 72)
    if canal_mensageria._env("TELEGRAM_BOT_TOKEN"):
        try:
            d = canal_mensageria.DriverTelegram(c)
            r = d.eu()
            if r.get("ok"):
                b = r.get("result", {})
                _linha(OK, "token valido - bot @{}".format(b.get("username", "?")),
                       "id {} | {}".format(b.get("id"), b.get("first_name", "")))
            else:
                _linha(ERRO, "Telegram recusou o token", str(r)[:200])
                problemas += 1
        except Exception as e:
            _linha(ERRO, "nao consegui falar com a API do Telegram", str(e)[:200])
            problemas += 1

    print("-" * 72)
    if len(sys.argv) > 1 and sys.argv[1] == "--quem":
        # Descobre o chat_id de quem ja falou com o bot. So funciona com o poller do
        # servidor PARADO: dois getUpdates competem pelo mesmo offset.
        try:
            d = canal_mensageria.DriverTelegram(c)
            vistos = {}
            for u in d.buscar_atualizacoes(0, espera=1):
                for m in d.normalizar(u):
                    if m["de"]:
                        vistos[m["de"]] = m["nome"]
            if vistos:
                print("  Quem ja falou com o bot (use em remetentes_autorizados):")
                for cid, nome in vistos.items():
                    print("      {}  -  {}".format(cid, nome or "?"))
            else:
                _linha(AVISO, "ninguem falou com o bot ainda",
                       "abra o chat do bot, mande /start e rode isto de novo")
        except Exception as e:
            _linha(ERRO, "falha ao consultar getUpdates", str(e)[:200])
            problemas += 1
    elif len(sys.argv) > 1:
        destino = sys.argv[1]
        try:
            d = canal_mensageria.DriverTelegram(c)
            res = d.enviar_texto(destino, "*Canal de autuacao ligado.*\n"
                                          "Me mande os documentos do cliente e escreva *pronto*.")
            if res["status"] == 200:
                _linha(OK, "mensagem enviada para o chat {}".format(destino))
            else:
                _linha(ERRO, "envio recusado (HTTP {})".format(res["status"]), res["resposta"])
                problemas += 1
        except Exception as e:
            _linha(ERRO, "falha no envio", str(e)[:200])
            problemas += 1
    else:
        print("  (para testar o envio: python verificar_canal.py <chat_id>)")
        print("  (nao sabe seu chat_id? mande /start ao bot e rode: python verificar_canal.py --quem)")

    print("=" * 72)
    print("{} item(ns) para resolver.".format(problemas) if problemas
          else "Canal Telegram pronto.")
    print("Estado que a tela ve:", json.dumps(st, ensure_ascii=False))
    return 1 if problemas else 0


def main() -> int:
    c = canal_mensageria.cfg()
    st = canal_mensageria.status()
    problemas = 0

    print("=" * 72)
    print("CONFIGURACAO DO CANAL DE CHAT  (driver: {})".format(c.get("driver") or "-"))
    print("=" * 72)

    # 1. arquivo de config
    if c.get("_motivo"):
        _linha(ERRO, "config/mensageria.json", c["_motivo"])
        return 1
    _linha(OK, "config/mensageria.json encontrado")

    # 2. driver
    if c.get("driver") == "telegram":
        _linha(OK, "driver = telegram (long polling - nao precisa de tunel nem webhook)")
        return _verificar_telegram(c, st)
    if c.get("driver") != "meta_cloud":
        _linha(AVISO, "driver = {!r}".format(c.get("driver")),
               "este verificador cobre o driver oficial (meta_cloud)")
    else:
        _linha(OK, "driver = meta_cloud (oficial)")

    # 3. segredos do .env
    for var, onde in (("WHATSAPP_TOKEN", "Meta > App > WhatsApp > API Setup (token)"),
                      ("WHATSAPP_APP_SECRET", "Meta > App > Configuracoes > Basico > Chave secreta"),
                      ("WHATSAPP_VERIFY_TOKEN", "voce inventa; o MESMO valor vai no campo 'Verify token' da Meta")):
        if canal_mensageria._env(var):
            _linha(OK, "{} preenchido".format(var))
        else:
            _linha(ERRO, "{} vazio".format(var), "config/.env - {}".format(onde))
            problemas += 1

    # 4. phone_number_id
    if c.get("phone_number_id"):
        _linha(OK, "phone_number_id = {}".format(c["phone_number_id"]))
    else:
        _linha(ERRO, "phone_number_id vazio",
               "Meta > WhatsApp > API Setup > 'Phone number ID' (numero longo, nao e' o telefone)")
        problemas += 1

    # 5. url publica
    url = (c.get("url_publica") or "").rstrip("/")
    if url.startswith("https://"):
        _linha(OK, "url_publica = {}".format(url))
        print("           webhook a cadastrar: {}/api/whatsapp/webhook".format(url))
        if "trycloudflare.com" in url:
            _linha(AVISO, "tunel rapido: a URL MUDA a cada reinicio do cloudflared",
                   "quando mudar, atualize aqui E no painel da Meta")
    else:
        _linha(ERRO, "url_publica invalida", "precisa ser HTTPS publico")
        problemas += 1

    # 6. allowlist
    n = len(c.get("remetentes_autorizados") or [])
    if n:
        _linha(OK, "allowlist com {} numero(s)".format(n))
    else:
        _linha(ERRO, "allowlist VAZIA - o canal recusa tudo",
               "coloque os numeros da equipe em remetentes_autorizados (com DDI, ex 5585...)")
        problemas += 1

    # 7. habilitado
    _linha(OK if c.get("habilitado") else AVISO,
           "habilitado = {}".format(bool(c.get("habilitado"))),
           "" if c.get("habilitado") else "deixe false ate cadastrar o webhook; depois mude para true e REINICIE o servidor")

    # 8. o token funciona? (pergunta ao Graph API)
    print("-" * 72)
    if canal_mensageria._env("WHATSAPP_TOKEN") and c.get("phone_number_id"):
        try:
            import requests
            d = canal_mensageria.DriverMetaCloud(c)
            r = requests.get("{}/{}".format(d.base, d.phone_id),
                             headers={"Authorization": "Bearer {}".format(d.token)},
                             timeout=30)
            if r.status_code == 200:
                info = r.json()
                _linha(OK, "token valido - a Meta reconheceu o numero",
                       "{} ({})".format(info.get("display_phone_number", "?"),
                                        info.get("verified_name", "sem nome verificado")))
            else:
                _linha(ERRO, "Graph API recusou (HTTP {})".format(r.status_code),
                       r.text[:200])
                problemas += 1
        except Exception as e:
            _linha(ERRO, "nao consegui falar com a Graph API", str(e)[:200])
            problemas += 1
    else:
        _linha(AVISO, "pulei o teste do token (falta token ou phone_number_id)")

    # 9. o HMAC fecha? (mesma conta que a Meta faz)
    seg = canal_mensageria._env("WHATSAPP_APP_SECRET")
    if seg:
        corpo = b'{"teste":1}'
        assinatura = "sha256=" + hmac.new(seg.encode(), corpo, hashlib.sha256).hexdigest()
        d = canal_mensageria.DriverMetaCloud(c)
        valida, motivo = d.verificar_assinatura(corpo, {"x-hub-signature-256": assinatura})
        _linha(OK if valida else ERRO,
               "verificacao de assinatura {}".format("funcionando" if valida else "quebrada"),
               "" if valida else motivo)
        problemas += 0 if valida else 1

    # 10. envio de teste (so sob pedido explicito)
    print("-" * 72)
    if len(sys.argv) > 1:
        destino = sys.argv[1]
        ok, motivo = canal_mensageria.remetente_autorizado(destino)
        if not ok:
            _linha(AVISO, "{} nao esta na allowlist".format(destino),
                   "ele pode receber, mas mensagens DELE serao recusadas: {}".format(motivo))
        try:
            d = canal_mensageria.DriverMetaCloud(c)
            res = d.enviar_texto(destino, "Teste do canal de autuacao do escritorio. "
                                          "Se voce recebeu isto, o WhatsApp esta ligado.")
            if res["status"] in (200, 201):
                _linha(OK, "mensagem enviada para {}".format(destino))
            else:
                _linha(ERRO, "envio recusado (HTTP {})".format(res["status"]), res["resposta"])
                problemas += 1
        except Exception as e:
            _linha(ERRO, "falha no envio", str(e)[:200])
            problemas += 1
    else:
        print("  (para testar o envio: python verificar_canal.py <chat_id ou telefone>)")

    print("=" * 72)
    if problemas:
        print("{} item(ns) para resolver antes de ligar o canal.".format(problemas))
    else:
        print("Tudo pronto. Falta so: habilitado=true no mensageria.json + reiniciar o servidor.")
    print("Estado que a tela ve:", json.dumps(st, ensure_ascii=False))
    return 1 if problemas else 0


if __name__ == "__main__":
    raise SystemExit(main())

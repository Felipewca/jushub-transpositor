# -*- coding: utf-8 -*-
"""Ponta a ponta: do arquivo que chega ate' a peca que sai.

O que este teste cobre, na ordem em que o sistema faz:

  1. saude       servidor de pe, aquecimento concluido, tunel publicando
  2. entrada     upload pelo MESMO endpoint que o canal do Telegram usa
  3. leitura     texto (digital / OCR / visao) -> tipo -> achados por regra -> IA
  4. dossie      consolidacao com desempate por autoridade e marca de conflito
  5. agrupamento separacao por PESSOA (o defeito que juntou GERMANA com RONIVON)
  6. resposta    exatamente o texto que o usuario recebe no chat
  7. peca        a saida final (ETD P5: termina em delegacao, nao em tela)
  8. externo     o tunel responde de fora

Nada aqui e' simulado: e' o servidor, pelos endpoints publicos, com IA ligada.
"""
import json, sys, time, urllib.error, urllib.request, uuid
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, r"D:\ACOMPANHAMENTO DE PROCESSOS\docs\referencias\TRANSPOSITOR DE DADOS\backend")

API = "http://127.0.0.1:8770"
BASE = Path(r"D:\ACOMPANHAMENTO DE PROCESSOS\docs\referencias\TRANSPOSITOR DE DADOS")
DOCS = BASE / "data" / "corpus" / "casos" / "docs"
USD_IN, USD_OUT, BRL = 1.00 / 1e6, 5.00 / 1e6, 5.40

falhas: list[str] = []
avisos: list[str] = []


def erro(msg):
    falhas.append(msg)
    print("   FALHA: %s" % msg)


def get(caminho, base=API, tempo=60):
    with urllib.request.urlopen(base + caminho, timeout=tempo) as r:
        return json.loads(r.read().decode())


def post(caminho, dados=None, arquivo=None, tempo=300):
    url = API + caminho
    if arquivo:
        b = arquivo.read_bytes()
        lim = "----" + uuid.uuid4().hex
        corpo = (("--%s\r\nContent-Disposition: form-data; name=\"arquivos\"; "
                  "filename=\"%s\"\r\nContent-Type: application/octet-stream\r\n\r\n"
                  % (lim, arquivo.name)).encode() + b + ("\r\n--%s--\r\n" % lim).encode())
        req = urllib.request.Request(url, data=corpo, method="POST")
        req.add_header("Content-Type", "multipart/form-data; boundary=%s" % lim)
    else:
        req = urllib.request.Request(url, data=json.dumps(dados or {}).encode(),
                                     method="POST")
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=tempo) as r:
        return json.loads(r.read().decode())


def esconder(campo, valor):
    """Dado de cliente real. Mostra a FORMA, nao o valor."""
    v = str(valor)
    if campo.startswith("_") or campo in ("data_de_nascimento", "uf", "nacionalidade",
                                          "estado_civil", "orgao_emissor", "sexo"):
        return v
    import re
    if re.fullmatch(r"[\d.\-/ ]+", v):
        return re.sub(r"\d", "#", v)
    return " ".join(w[:2] + "." * max(0, len(w) - 2) for w in v.split())[:30]


print("=" * 94)
print("PONTA A PONTA - do arquivo ate' a peca, pelo servidor, com IA ligada")
print("=" * 94)

# ---------------------------------------------------------------- 1. SAUDE
print()
print("1. SAUDE")
try:
    aq = get("/api/aquecimento")
    etapas = {e["etapa"]: e for e in aq.get("etapas", [])}
    print("   aquecimento: feito=%s  etapas=%s" % (
        aq.get("feito"), ", ".join("%s %.1fs%s" % (k, v["s"], "" if v["ok"] else " FALHOU")
                                   for k, v in etapas.items())))
    for k, v in etapas.items():
        if not v["ok"]:
            avisos.append("etapa de aquecimento '%s' falhou" % k)
except Exception as e:
    erro("servidor nao respondeu /api/aquecimento: %s" % str(e)[:70])
    raise SystemExit(1)

try:
    tun = get("/api/tunel")
    print("   tunel: %s" % (tun.get("url") or "(sem tunel)"))
    if tun.get("url") and tun["url"] != tun.get("url_no_config"):
        erro("config aponta para outra URL: %s" % tun.get("url_no_config"))
except Exception as e:
    avisos.append("/api/tunel indisponivel: %s" % str(e)[:60])

# ------------------------------------------------- 2-4. LEITURA, POR DOCUMENTO
# (rotulo, arquivo, tipo esperado, piso de campos)  None = nao pode ser tipo de cliente
ALVOS = [
    ("CNH (foto de celular)", "cnh_foto_germana.jpg", "cnh", 7),
    ("RG (scan A4)", "rg_scan_51.pdf", "rg", 6),
    ("CPF (Receita)", "cpf_receita.pdf", "cpf", 5),
    ("comprovante de residencia", "comprovante_51.pdf", "comprovante_residencia", 7),
    ("fotocopia RG+CPF", "fotocopia_rg_e_cpf.pdf", None, 3),
    ("norma da ANEEL", "norma_aneel.pdf", "NAO_CLIENTE", 0),
    ("estatuto de sindicato", "estatuto_sindicato.pdf", "NAO_CLIENTE", 0),
    ("declaracao rural (cita CPF)", "declaracao_rural_com_cpf.pdf", "NAO_CLIENTE", 0),
    ("contrato (cita CPF)", "contrato_financiamento_com_cpf.pdf", "NAO_CLIENTE", 0),
]
TIPOS_CLIENTE = {"rg", "cnh", "cpf", "comprovante_residencia"}

print()
print("2-4. LEITURA E DOSSIE (um documento por sessao, para medir isolado)")
print()
print("   %-28s %6s %7s %8s %-22s %s" % ("documento", "s", "campos", "R$", "tipo", "obs"))
print("   " + "-" * 88)
tot_s = tot_in = tot_out = 0
for rotulo, nome, esperado, piso in ALVOS:
    arq = DOCS / nome
    if not arq.exists():
        avisos.append("corpus sem %s" % nome)
        print("   %-28s (ausente)" % rotulo)
        continue
    sid = post("/api/autuacao/nova")["sid"]
    t0 = time.monotonic()
    post("/api/autuacao/%s/upload" % sid, arquivo=arq)
    r = post("/api/autuacao/%s/processar" % sid, {"usar_ia": True})
    seg = time.monotonic() - t0
    tot_s += seg
    d = r["documentos"][0]
    ia = d.get("ia") or {}
    ti, to = ia.get("tokens_in", 0) or 0, ia.get("tokens_out", 0) or 0
    tot_in += ti
    tot_out += to
    n = d.get("n_campos", d.get("n_achados", 0))
    tipo = d.get("tipo") or "-"

    obs = []
    if esperado == "NAO_CLIENTE":
        if tipo in TIPOS_CLIENTE:
            obs.append("FALSO POSITIVO")
            erro("%s classificado como %s" % (rotulo, tipo))
    elif esperado and tipo != esperado:
        obs.append("tipo errado (esperado %s)" % esperado)
        erro("%s veio como %s" % (rotulo, tipo))
    if n < piso:
        obs.append("abaixo do piso %d" % piso)
        erro("%s: %d campos (piso %d)" % (rotulo, n, piso))
    if seg > 45:
        obs.append("ESTOUROU 45s")
        erro("%s levou %.0fs" % (rotulo, seg))
    print("   %-28s %6.1f %7d %8.4f %-22s %s"
          % (rotulo, seg, n, (ti * USD_IN + to * USD_OUT) * BRL, tipo,
             "; ".join(obs) or "ok"))

print("   " + "-" * 88)
print("   %d documentos em %.0fs  |  media %.1fs  |  R$ %.3f no total"
      % (len(ALVOS), tot_s, tot_s / len(ALVOS),
         (tot_in * USD_IN + tot_out * USD_OUT) * BRL))

# ------------------------------------------------- 5. AGRUPAMENTO POR PESSOA
# O defeito de origem: CNH da GERMANA + identidade do RONIVON entraram como UMA
# pessoa so. A regra que governa: separar errado custa um clique; juntar errado custa
# uma procuracao com o nome da pessoa errada.
print()
print("5. AGRUPAMENTO POR PESSOA (varios documentos na MESMA sessao)")
JUNTOS = ["cnh_foto_germana.jpg",      # pessoa A
          "cnh_foto_yuri.jpg",         # MESMA pessoa A (foto diferente do mesmo CNH)
          "rg_scan_51.pdf",            # pessoa B
          "cpf_receita.pdf"]           # pessoa C
sid = post("/api/autuacao/nova")["sid"]
t0 = time.monotonic()
enviados = 0
for nome in JUNTOS:
    arq = DOCS / nome
    if arq.exists():
        post("/api/autuacao/%s/upload" % sid, arquivo=arq)
        enviados += 1
r = post("/api/autuacao/%s/processar" % sid, {"usar_ia": True}, tempo=900)
seg_grupo = time.monotonic() - t0
print("   %d documentos, %.0fs no total (%.1fs por documento)"
      % (enviados, seg_grupo, seg_grupo / max(enviados, 1)))

# O servidor devolve o bloco em 'agrupamento', nao em 'grupos'. A v1 deste teste
# procurou a chave errada, nao achou nada, e PULOU a assercao - imprimindo APROVADO
# com o estagio nao verificado. Teste que nao falha quando a etapa nao roda nao testa.
ag = r.get("agrupamento") or {}
grupos = ag.get("grupos") or []
print("   varias_pessoas=%s  grupos=%d" % (ag.get("varias_pessoas"), len(grupos)))
for i, g in enumerate(grupos, 1):
    docs = g.get("documentos") or g.get("docs") or []
    print("      grupo %d: %d doc(s)  %s"
          % (i, len(docs), esconder("nome_completo_razao_social", g.get("rotulo"))))

# GERMANA (2 fotos do MESMO CNH), o titular do RG 51 e o do CPF = 3 pessoas.
if not grupos:
    erro("o agrupador nao devolveu grupo nenhum")
elif len(grupos) < 3:
    erro("JUNTOU pessoas: %d grupos para 3 pessoas - custa procuracao com nome errado"
         % len(grupos))
elif len(grupos) > 4:
    avisos.append("estilhacou em %d grupos - custa um clique" % len(grupos))
if grupos and ag.get("varias_pessoas") is not True:
    erro("varias_pessoas=%s - a trava da saida depende deste sinal" % ag.get("varias_pessoas"))

# ---------------------------------------------------------- 6. RESPOSTA DO CHAT
print()
print("6. RESPOSTA DO CHAT (o texto que o usuario recebe, palavra por palavra)")
try:
    import canal_mensageria, mapper_docs
    dossie_um = None
    sid1 = post("/api/autuacao/nova")["sid"]
    post("/api/autuacao/%s/upload" % sid1, arquivo=DOCS / "cpf_receita.pdf")
    r1 = post("/api/autuacao/%s/processar" % sid1, {"usar_ia": True})
    dossie_um = r1.get("dossie") or {}
    linhas = canal_mensageria._campos_para_conferir(dossie_um)
    print("   %d linha(s), limite antes de cortar: %d"
          % (len(linhas), canal_mensageria.MAX_CAMPOS_NO_CHAT))
    for ln in linhas:
        campo, _, valor = ln.partition(": ")
        print("      %s" % ln if campo in ("Situacao do CPF", "Inscricao no CPF")
              else "      %s: %s" % (campo, esconder("x", valor)))
    if not linhas:
        erro("o chat nao teria NADA para mostrar deste documento")
    dup = len(linhas) != len({l.split(":")[0] for l in linhas})
    if dup:
        erro("o chat repetiria campo")
except Exception as e:
    erro("nao consegui montar a resposta do chat: %s" % str(e)[:80])

# ------------------------------------------------------------------ 7. PECA
print()
print("7. PECA / IMPORTACAO (ETD P5: termina em delegacao - e com a pessoa certa)")
try:
    import pecas
    modelos = [m["arquivo"] for m in pecas.listar_modelos()]
except Exception as e:
    modelos = []
    avisos.append("nao li os modelos: %s" % str(e)[:60])
print("   modelos instalados: %s" % (", ".join(modelos) or "(nenhum)"))

if modelos:
    # (a) sessao com VARIAS pessoas tem que RECUSAR - a v1 engoliu o 422 como se
    #     fosse resposta e nao assertou nada. O 422 era o meu payload sem 'modelos'.
    print("   (a) peca na sessao de %d pessoas:" % len(grupos))
    try:
        pv = post("/api/autuacao/%s/pecas" % sid,
                  {"modelos": modelos[:1], "fazer_pdf": False})
        if pv.get("pecas"):
            erro("GEROU peca com %d pessoas na sessao" % len(grupos))
        else:
            print("       nao gerou (ok=%s)" % pv.get("ok"))
    except urllib.error.HTTPError as e:
        corpo = e.read().decode(errors="ignore")
        print("       recusou com HTTP %s: %s" % (e.code, corpo[:96]))
        if e.code >= 500:
            erro("/pecas quebrou com %s em vez de recusar com motivo" % e.code)

    # (b) sessao de UMA pessoa tem que GERAR - o outro lado da trava
    print("   (b) peca na sessao de uma pessoa so:")
    sid_um = post("/api/autuacao/nova")["sid"]
    post("/api/autuacao/%s/upload" % sid_um, arquivo=DOCS / "cpf_receita.pdf")
    post("/api/autuacao/%s/processar" % sid_um, {"usar_ia": True})
    try:
        pv1 = post("/api/autuacao/%s/pecas" % sid_um,
                   {"modelos": modelos[:1], "fazer_pdf": False})
        saidas = pv1.get("pecas") or []
        for s in saidas:
            d = s.get("docx") or ""
            existe = Path(d).exists() if d else False
            print("       %-52s existe=%s" % (Path(d).name[:52], existe))
            if not existe:
                erro("peca anunciada e o arquivo nao existe")
        if not saidas:
            erro("sessao de UMA pessoa com nome no dossie nao gerou peca")
    except urllib.error.HTTPError as e:
        erro("/pecas recusou sessao de uma pessoa: %s"
             % e.read().decode(errors="ignore")[:80])

# ------------------------------------------------------------ 8. PELO TUNEL
print()
print("8. ACESSO EXTERNO (o link que o bot manda tem que abrir fora da rede)")
try:
    u = (tun or {}).get("url") or ""
    if not u:
        avisos.append("sem tunel para testar acesso externo")
    else:
        t0 = time.monotonic()
        fora = get("/api/aquecimento", base=u, tempo=60)
        print("   %s respondeu em %.1fs (aquecimento feito=%s)"
              % (u, time.monotonic() - t0, fora.get("feito")))
except Exception as e:
    erro("o tunel NAO respondeu de fora: %s" % str(e)[:80])

# ------------------------------------------------------------------ VEREDITO
print()
print("=" * 94)
if falhas:
    print("REPROVADO - %d falha(s):" % len(falhas))
    for f in falhas:
        print("   - %s" % f)
else:
    print("APROVADO - nenhuma falha nos 8 estagios")
if avisos:
    print()
    print("avisos (%d, nao reprovam):" % len(avisos))
    for a in avisos:
        print("   - %s" % a)
print("=" * 94)
raise SystemExit(1 if falhas else 0)

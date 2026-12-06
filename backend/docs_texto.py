"""backend/docs_texto.py - camada de TEXTO dos documentos do cliente (ETD estagios 1-2).

ENTRADA : caminho de um arquivo enviado pelo humano (PDF, DOCX, JPG/PNG, TXT).
PROCESSO: PDF com camada de texto -> pdfplumber (0 tokens, ~1s/pagina).
          PDF sem camada (scan)    -> rasteriza e roda Tesseract SE o binario existir.
          DOCX                     -> python-docx. Imagem -> so rasteriza.
SAIDA   : dict {texto, modo, paginas, paginas_com_texto, precisa_ia, engine, erro}
TELEMETRIA: 'modo' e 'engine' dizem por onde o documento passou; 'precisa_ia' e' o
          unico sinal que autoriza gasto de token la na frente.
FALLBACK (P3): sem Tesseract E sem texto digital -> modo='sem_texto', precisa_ia=True.
          Nunca levanta excecao pro pipeline: erro vira o campo 'erro' do dict.
IDEMPOTENTE: puro (arquivo -> texto). Nao persiste nada - PII fica com quem chama.

NOTA DE AMBIENTE (2026-08-18, maquina DESKTOP-1HLT8BD):
  Tesseract 5.5.3 instalado como PORTATIL em storage/cache/tesseract (extracao
  conda-forge, sem admin), ao lado do poppler que ja estava la. Idioma 'por' em
  storage/cache/tessdata. Resultado medido nos anexos reais do processo 51: TRCT,
  comprovante, contrato, declaracao e procuracao passaram de 0 para 14-20 achados
  cada, com 0 token.
  A excecao continua sendo o RG: ele e' um cartao pequeno no meio de uma folha A4
  em branco, girado e dentro de plastico - o OCR devolve ruido. Para esse caso
  especifico resta a IA de visao ou a digitacao.
  Continua GATED: em maquina sem o binario, tudo isto degrada para 'sem_texto' e a
  tela diz qual dos dois caminhos esta valendo.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path

import config

# Menos que isso numa pagina => provavelmente escaneada. Mesmo limiar de
# core/calculos/docs/ocr.py (nao reinventar criterio ja calibrado).
MIN_CHARS_POR_PAGINA = 80

# Corte antecipado: se as N primeiras paginas de um documento LONGO nao tem uma linha
# de texto, ele e' um scan - varrer as outras 25 paginas so confirma o obvio, devagar.
# (Nos anexos reais ha scans de 31 paginas; o custo aparecia no upload.) Documento curto
# e' lido inteiro: o barato ali e' nao arriscar.
AMOSTRA_SCAN = 5
PAGINAS_PARA_AMOSTRAR = 8

ESCALA_OCR = 2.5            # rasterizacao base (72dpi * 2.5 = ~180dpi de pagina)
ALTURA_ALVO_OCR = 1800      # altura minima da AREA COM TINTA depois do recorte
MIN_CHARS_TENTATIVA = 40    # menos que isso na 1a passada -> tenta com outro PSM
# Quando recortar: o bloco tem que ser PEQUENO na folha e ter FORMA DE DOCUMENTO.
# A area sozinha nao discrimina - a declaracao real tem banda de 20% da pagina, mas a
# banda e' uma FAIXA ACHATADA (1438x439, razao 3.3) porque o perfil pegou um bloco de
# texto no meio da folha e descartou o resto; recortar ali derrubou o OCR de 15 achados
# para zero. Um documento-cartao e' compacto: o RG da' 744x594, razao 1.25.
MAX_AREA_PARA_RECORTAR = 0.55
RAZAO_MIN_RECORTE = 0.40
RAZAO_MAX_RECORTE = 2.50

EXT_PDF = {".pdf"}
EXT_DOCX = {".docx"}
EXT_IMG = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
EXT_TXT = {".txt"}
EXT_SUPORTADAS = EXT_PDF | EXT_DOCX | EXT_IMG | EXT_TXT

# Raiz do LEXIS (para achar tessdata/poppler que o sistema principal ja baixou).
# config.ROOT = .../docs/referencias/TRANSPOSITOR DE DADOS -> 3 niveis acima = raiz.
LEXIS_ROOT = config.ROOT.parent.parent.parent


CACHE_LEXIS = LEXIS_ROOT / "storage" / "cache"


def _tesseract_portatil() -> Path | None:
    """Tesseract PORTATIL em storage/cache/tesseract (extracao conda-forge).

    Mesmo padrao que o projeto ja adotou para o poppler (storage/cache/poppler/
    <versao>/Library/bin): binario dentro do projeto, sem instalador e sem admin, e
    viaja junto quando a pasta e' copiada para a outra maquina. Aceita tanto a raiz
    <cache>/tesseract/Library/bin quanto um nivel de versao no meio.
    """
    base = CACHE_LEXIS / "tesseract"
    for padrao in ("Library/bin/tesseract.exe", "*/Library/bin/tesseract.exe",
                   "bin/tesseract.exe", "tesseract.exe"):
        achados = sorted(base.glob(padrao))
        if achados:
            return achados[0]
    return None


def _tesseract_cmd() -> str | None:
    """Binario do Tesseract, se existir.

    Ordem: env explicito -> portatil no projeto -> PATH -> instalacao de sistema.
    O portatil vem antes do PATH de proposito: se as duas coisas existirem, a que
    acompanha o projeto e' a que foi testada com ele.
    """
    env = os.environ.get("LEXIS_TESSERACT_CMD", "").strip()
    if env and Path(env).exists():
        return env
    port = _tesseract_portatil()
    if port:
        return str(port)
    achado = shutil.which("tesseract")
    if achado:
        return achado
    for cand in (r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                 r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
        if Path(cand).exists():
            return cand
    return None


def _tessdata_dir() -> str | None:
    """Pasta de idiomas que TENHA o portugues.

    Prefere storage/cache/tessdata (mantida pelo projeto, tem por.traineddata) e cai
    para a tessdata que vem dentro do pacote extraido. Devolve None se nenhuma tem
    'por' - melhor rodar sem --tessdata-dir do que apontar para uma pasta sem o idioma.
    """
    candidatos = [CACHE_LEXIS / "tessdata"]
    port = _tesseract_portatil()
    if port:
        # <...>/Library/bin/tesseract.exe -> <...>/Library/share/tessdata
        candidatos.append(port.parent.parent / "share" / "tessdata")
        candidatos.append(port.parent.parent.parent / "share" / "tessdata")
    for p in candidatos:
        if (p / "por.traineddata").exists():
            return str(p)
    return None


def _path_com_dlls() -> str:
    """PATH acrescido das pastas de DLL dos binarios portateis.

    O tesseract do conda-forge nao empacota as dependencias dele (libtiff, libpng,
    jpeg, zlib...) - elas vem em pacotes separados. O poppler que o projeto ja tem
    trouxe justamente essas, entao apontar as duas pastas resolve o carregamento sem
    duplicar DLL. Sem isto, o tesseract.exe morre no boot com 0xc0000135.
    """
    partes = []
    port = _tesseract_portatil()
    if port:
        partes.append(str(port.parent))
    for pop in sorted((CACHE_LEXIS / "poppler").glob("*/Library/bin")):
        partes.append(str(pop))
    return os.pathsep.join(partes + [os.environ.get("PATH", "")])


def _tem(mod: str) -> bool:
    """O modulo esta instalado? LOCALIZA sem EXECUTAR.

    Usava __import__, e isso tornou a sondagem de capacidade caríssima: o /api/status
    (chamado a cada carregamento da tela) acabava importando pdfplumber -> pdfminer.six
    inteiro so para responder 'sim, da' para ler PDF'. find_spec responde a mesma
    pergunta sem executar o pacote; o import de verdade acontece na hora de usar.
    """
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


def capacidades() -> dict:
    """O que ESTA maquina consegue fazer (vai pro /api/status e aparece na tela).

    A tela precisa dizer ao humano, ANTES do upload, se documento escaneado vai
    custar token ou nao. Prometer OCR que nao existe e' o pior dos mundos.
    """
    tess = _tesseract_cmd()
    return {
        "texto_digital": _tem("pdfplumber"),
        "rasterizador": _tem("pypdfium2"),
        "ocr_local": bool(tess),
        "ocr_cmd": tess,
        "tessdata": _tessdata_dir(),
        "docx": _tem("docx"),
    }


# ---- extratores por formato ----------------------------------------------
def _texto_pdf_digital(caminho: str) -> tuple[str, int, int]:
    """(texto, paginas, paginas_com_texto) pela camada digital."""
    import pdfplumber
    partes, com_texto = [], 0
    with pdfplumber.open(caminho) as pdf:
        n_pag = len(pdf.pages)
        for i, pg in enumerate(pdf.pages):
            try:
                t = pg.extract_text() or ""
            except Exception:
                t = ""
            if len(t.strip()) >= MIN_CHARS_POR_PAGINA:
                com_texto += 1
            partes.append(t)
            if (i + 1 >= AMOSTRA_SCAN and com_texto == 0
                    and n_pag > PAGINAS_PARA_AMOSTRAR):
                break                        # scan longo: nao varre o resto
    return "\n".join(partes), n_pag, com_texto


def _texto_pdf_pdfium(caminho: str) -> tuple[str, int, int]:
    """Segunda opiniao de texto digital.

    Motivo de existir: nos anexos reais (data/sessions/anexos/51) o pdfplumber abriu
    PDFs de scanner reportando 0 paginas - o pdfium abre os mesmos arquivos e conta 2.
    Sem esta segunda opiniao, 'PDF de scanner' e 'PDF corrompido' ficam indistinguiveis.
    """
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(caminho)
    partes, com_texto = [], 0
    n_pag = len(doc)
    for i in range(n_pag):
        try:
            t = doc[i].get_textpage().get_text_bounded() or ""
        except Exception:
            t = ""
        if len(t.strip()) >= MIN_CHARS_POR_PAGINA:
            com_texto += 1
        partes.append(t)
        if i + 1 >= AMOSTRA_SCAN and com_texto == 0 and n_pag > PAGINAS_PARA_AMOSTRAR:
            break                            # mesmo corte do caminho pdfplumber
    return "\n".join(partes), n_pag, com_texto


def _texto_docx(caminho: str) -> str:
    import docx
    d = docx.Document(caminho)
    linhas = [p.text for p in d.paragraphs]
    for tb in d.tables:                      # ficha de atendimento costuma ser tabela
        for row in tb.rows:
            linhas.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(linhas)


def rasterizar(caminho: str, max_paginas: int = 4, escala: float = 2.0) -> list:
    """PDF/imagem -> lista de PIL.Image (para OCR ou para a IA de visao).

    Usa pypdfium2 (roda sem binario externo). Lista vazia = nao deu para rasterizar.
    """
    ext = Path(caminho).suffix.lower()
    if ext in EXT_IMG:
        try:
            from PIL import Image
            return [Image.open(caminho).convert("RGB")]
        except Exception:
            return []
    if ext not in EXT_PDF or not _tem("pypdfium2"):
        return []
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(caminho)
        return [doc[i].render(scale=escala).to_pil()
                for i in range(min(max_paginas, len(doc)))]
    except Exception:
        return []


def _maior_faixa(perfil, limiar, vao_max):
    """Maior trecho contiguo do perfil acima do limiar, tolerando pequenos vaos."""
    import numpy as np
    idx = np.where(perfil >= limiar)[0]
    if idx.size == 0:
        return None
    grupos, ini, ant = [], idx[0], idx[0]
    for i in idx[1:]:
        if i - ant > vao_max:       # vao grande = outro bloco (nao e' entrelinha)
            grupos.append((ini, ant))
            ini = i
        ant = i
    grupos.append((ini, ant))
    return max(grupos, key=lambda g: g[1] - g[0])


def caixa_conteudo(img, frac_limiar: float = 0.01, frac_vao: float = 0.04):
    """Caixa do BLOCO DE CONTEUDO, ignorando poeira de scanner.

    A caixa de tinta ingenua (Image.getbbox) nao serve aqui: numa folha A4 com um
    cartao no meio, qualquer sujeira nos cantos estica a caixa para a pagina inteira -
    foi exatamente o que aconteceu com o RG real (recorte de 83% da pagina, inutil).
    Aqui olhamos os PERFIS de tinta por linha e por coluna e ficamos com a maior faixa
    contigua acima do limiar, tolerando vaos pequenos (entrelinhas). No mesmo RG isso
    isola o cartao em 14% da pagina.

    None se numpy nao estiver disponivel ou nao houver bloco identificavel.
    """
    try:
        import numpy as np
    except Exception:
        return None
    from PIL import ImageOps
    g = ImageOps.autocontrast(img.convert("L"))
    tinta = np.asarray(g) < 200
    fy = _maior_faixa(tinta.sum(axis=1), max(2, int(g.width * frac_limiar)),
                      int(g.height * frac_vao))
    fx = _maior_faixa(tinta.sum(axis=0), max(2, int(g.height * frac_limiar)),
                      int(g.width * frac_vao))
    if fy is None or fx is None:
        return None
    m = 10
    return (max(0, int(fx[0]) - m), max(0, int(fy[0]) - m),
            min(g.width, int(fx[1]) + m), min(g.height, int(fy[1]) + m))


# Quanto da tinta da pagina o recorte precisa CONTER para ser considerado seguro.
# Abaixo disso ele nao esta' isolando um cartao: esta' jogando conteudo fora.
MIN_TINTA_DENTRO = 0.85


def _fracao_tinta_dentro(img, caixa) -> float:
    """Que fracao da tinta da pagina esta' DENTRO da caixa proposta.

    A guarda de AREA e a de RAZAO nao bastam. No 'Comprovante de Situacao Cadastral no
    CPF' (2026-08-19) a caixa saiu com 27% da pagina e razao 1.31 - dentro dos dois
    limites - mas isolou o QR CODE e a assinatura, cortando fora justamente o bloco de
    'CPF:', 'Nome:' e 'Data de Nascimento:'.

    O motivo: caixa_conteudo escolhe a maior faixa CONTIGUA de tinta. Linha de
    'rotulo: valor' e' esparsa, com muito branco entre linhas; QR code e' um bloco
    denso. O denso vence o esparso, mesmo sendo o pedaco inutil da pagina.

    Esta medida pega isso: se o recorte deixa mais de 15% da tinta de fora, ele nao esta'
    isolando um cartao no meio do branco - esta' descartando conteudo.
    """
    try:
        import numpy as np
    except Exception:
        return 1.0
    from PIL import ImageOps
    g = ImageOps.autocontrast(img.convert("L"))
    tinta = np.asarray(g) < 200
    total = int(tinta.sum())
    if not total:
        return 1.0
    x0, y0, x1, y1 = caixa
    dentro = int(tinta[max(0, y0):y1, max(0, x0):x1].sum())
    return dentro / float(total)


def preparar_para_ocr(img, cinza: bool = True):
    """Prepara a pagina para o OCR: recorta o que tem tinta, amplia e realca.

    POR QUE ISTO EXISTE (medido em 2026-08-18 no RG real do processo 51): o documento
    e' um cartao pequeno no meio de uma folha A4 em branco, levemente girado, dentro de
    plastico. O texto do cartao tem ~10 px de altura na pagina rasterizada. Tesseract
    instalado e configurado devolveu 1 CARACTERE. Nao era o motor: era a escala.
    Recortando a area com tinta e ampliando para ~1800 px de altura, o mesmo motor
    passa a ler. Vale para qualquer documento pequeno digitalizado em folha grande
    (RG, CPF, CNH, titulo) - que e' justamente o grupo que interessa aqui.

    Passos: caixa do bloco de conteudo (caixa_conteudo) -> recorte -> ampliacao ate
    ALTURA_ALVO_OCR -> (opcional) cinza + autocontraste.

    cinza=False preserva a cor: serve para a IA de VISAO, que aproveita o contraste
    de cor do documento; o OCR trabalha melhor em cinza com autocontraste.
    """
    from PIL import Image, ImageOps
    base = img
    caixa = caixa_conteudo(img)
    if caixa and (caixa[2] - caixa[0]) > 80 and (caixa[3] - caixa[1]) > 80:
        larg, alt = caixa[2] - caixa[0], caixa[3] - caixa[1]
        area = (larg * alt) / float(img.width * img.height)
        razao = larg / float(alt)
        # SO recorta documento PEQUENO e COMPACTO numa folha grande (RG, CPF, CNH).
        # Pagina de texto: ou a tinta ocupa a folha (area alta), ou o perfil devolve
        # SO recorta documento PEQUENO e COMPACTO numa folha grande (RG, CPF, CNH).
        # Pagina de texto: ou a tinta ocupa a folha (area alta), ou o perfil devolve
        # uma faixa achatada do meio dela (razao extrema) - nos dois casos o recorte
        # piora, e no segundo piora MUITO (declaracao real: 15 achados -> 0).
        #
        # A terceira guarda e a que faltava: o recorte tem que CONTER a tinta da
        # pagina. Sem ela, o Comprovante de CPF perdeu os campos para o QR code
        # (2026-08-19) - area e razao dentro dos limites, conteudo fora do recorte.
        dentro = _fracao_tinta_dentro(img, caixa)
        if (area <= MAX_AREA_PARA_RECORTAR
                and RAZAO_MIN_RECORTE <= razao <= RAZAO_MAX_RECORTE
                and dentro >= MIN_TINTA_DENTRO):
            base = base.crop(caixa)
            if base.height < ALTURA_ALVO_OCR:
                fator = min(4.0, ALTURA_ALVO_OCR / max(base.height, 1))
                base = base.resize((int(base.width * fator), int(base.height * fator)),
                                   Image.LANCZOS)
    return ImageOps.autocontrast(base.convert("L")) if cinza else base


def _ocr_paginas(caminho: str, max_paginas: int = 6) -> tuple[str, int, str]:
    """OCR das primeiras paginas. Devolve (texto, paginas_ocr, erro).

    O 'erro' existe por causa da licao do ERR-052: a primeira versao engolia a excecao
    do motor num 'except: break', e OCR QUEBRADO ficava indistinguivel de PAGINA SEM
    TEXTO - os dois viravam string vazia. Agora o motivo sobe junto.
    """
    cmd = _tesseract_cmd()
    if not cmd:
        return "", 0, "Tesseract nao encontrado"
    if not _tem("pypdfium2") or not _tem("pytesseract"):
        return "", 0, "pypdfium2/pytesseract ausentes"
    import pytesseract
    pytesseract.pytesseract.tesseract_cmd = cmd
    # o pytesseract chama o exe por subprocess e herda este PATH (ver _path_com_dlls)
    os.environ["PATH"] = _path_com_dlls()
    # A pasta de idiomas vai por VARIAVEL DE AMBIENTE, nao por '--tessdata-dir "..."'.
    # Motivo (medido 2026-08-18): o pytesseract faz config.split() e passa os tokens
    # crus pro subprocesso - as aspas viram parte do caminho e qualquer caminho com
    # espaco (este tem tres) quebra. O erro era 'Error opening data file
    # "D:\...\tessdata"/por.traineddata ... couldn't load any languages', e como a
    # excecao era engolida, isso parecia 'scan ilegivel' em TODOS os documentos.
    td = _tessdata_dir()
    if td:
        os.environ["TESSDATA_PREFIX"] = td
    cfg = ""
    imgs = rasterizar(caminho, max_paginas=max_paginas, escala=ESCALA_OCR)
    if not imgs:
        return "", 0, "nao foi possivel rasterizar o documento"
    partes, n = [], 0
    for img in imgs:
        try:
            pronta = preparar_para_ocr(img)
            txt = pytesseract.image_to_string(pronta, lang="por", config=cfg)
            # 2a tentativa com segmentacao de BLOCO UNICO: o padrao (psm 3) se perde em
            # documento pequeno recortado, onde nao ha layout de pagina para analisar.
            if len(txt.strip()) < MIN_CHARS_TENTATIVA:
                txt2 = pytesseract.image_to_string(pronta, lang="por",
                                                   config=(cfg + " --psm 6").strip())
                if len(txt2.strip()) > len(txt.strip()):
                    txt = txt2
            partes.append(txt)
            n += 1
        except Exception as e:               # P3: devolve o que deu, dizendo o que quebrou
            return "\n".join(partes), n, "motor de OCR falhou: {}".format(e)
    return "\n".join(partes), n, ""


# ---- porta unica ---------------------------------------------------------
def extrair(caminho: str, tentar_ocr: bool = True) -> dict:
    """Texto do documento + diagnostico honesto de por onde ele passou.

    modo: 'digital' | 'ocr' | 'docx' | 'texto' | 'sem_texto' | 'erro'
    precisa_ia=True significa: nao ha texto utilizavel - so IA de visao ou digitacao.
    """
    p = Path(caminho)
    base = {"arquivo": p.name, "texto": "", "modo": "erro", "engine": "",
            "paginas": 0, "paginas_com_texto": 0, "precisa_ia": True, "erro": ""}
    if not p.exists():
        base["erro"] = "arquivo nao encontrado"
        return base
    ext = p.suffix.lower()

    if ext in EXT_TXT:
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            base.update(texto=txt, modo="texto", engine="read_text", paginas=1,
                        paginas_com_texto=1 if txt.strip() else 0,
                        precisa_ia=not bool(txt.strip()))
        except Exception as e:
            base["erro"] = str(e)
        return base

    if ext in EXT_DOCX:
        if not _tem("docx"):
            base["erro"] = "python-docx ausente"
            return base
        try:
            txt = _texto_docx(caminho)
            base.update(texto=txt, modo="docx", engine="python-docx", paginas=1,
                        paginas_com_texto=1 if txt.strip() else 0,
                        precisa_ia=not bool(txt.strip()))
        except Exception as e:
            base["erro"] = str(e)
        return base

    if ext in EXT_IMG:
        txt, _, erro_ocr = (_ocr_paginas(caminho, 1) if tentar_ocr else ("", 0, "OCR nao tentado"))
        tem = bool(txt.strip())
        base.update(paginas=1, texto=txt, paginas_com_texto=1 if tem else 0,
                    modo="ocr" if tem else "sem_texto",
                    engine="tesseract" if tem else "", precisa_ia=not tem)
        if not tem:
            base["erro"] = (erro_ocr or "OCR rodou e nao achou texto legivel nesta imagem"
                            ) + " - resta a IA de visao ou digitar"
        return base

    if ext not in EXT_PDF:
        base["erro"] = "extensao '{}' nao suportada".format(ext)
        return base

    # PDF: digital primeiro (barato), OCR depois (caro), IA por ultimo (quem chama).
    texto, n_pag, com_texto, engine = "", 0, 0, ""
    if _tem("pdfplumber"):
        try:
            texto, n_pag, com_texto = _texto_pdf_digital(caminho)
            engine = "pdfplumber"
        except Exception as e:
            base["erro"] = "pdfplumber: {}".format(e)
    if n_pag == 0 and _tem("pypdfium2"):    # pdfplumber deu 0 paginas: 2a opiniao
        try:
            texto, n_pag, com_texto = _texto_pdf_pdfium(caminho)
            engine = "pdfium"
            base["erro"] = ""
        except Exception as e:
            base["erro"] = (base["erro"] + " | pdfium: {}".format(e)).strip(" |")

    base.update(paginas=n_pag, paginas_com_texto=com_texto)
    if com_texto:
        base.update(texto=texto, modo="digital", engine=engine, precisa_ia=False)
        return base

    erro_ocr = "OCR nao tentado"
    if tentar_ocr:
        txt, n_ocr, erro_ocr = _ocr_paginas(caminho)
        if txt.strip():
            base.update(texto=txt, modo="ocr", engine="tesseract",
                        paginas_com_texto=n_ocr, precisa_ia=False)
            return base

    base.update(texto=texto, modo="sem_texto", engine=engine, precisa_ia=True)
    if not base["erro"]:
        # Distingue os tres casos que antes viravam a mesma mensagem: OCR ausente,
        # OCR quebrado, e OCR que rodou mas nao achou letra legivel (scan ruim,
        # documento girado, fundo de seguranca do RG).
        base["erro"] = (
            "{} - resta a IA de visao ou digitar".format(erro_ocr) if erro_ocr else
            "o OCR rodou e nao achou texto legivel (scan de baixa qualidade, girado "
            "ou com fundo de seguranca) - resta a IA de visao ou digitar")
    return base

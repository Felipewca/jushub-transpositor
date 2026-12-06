"""backend/extracao.py - classificacao do documento + extracao por REGRA (0 tokens).

ETD estagio 2 (decantacao: que documento e' este?) + 3 (tratamento: que dado ele carrega?).

ENTRADA : texto ja extraido (docs_texto.extrair) + nome do arquivo.
PROCESSO: 1) classifica o tipo (nome do arquivo pesa mais que o texto - o escritorio
             nomeia arquivo de forma consistente: 'RG.pdf', 'TRCT.pdf', 'PROCURACAO X.pdf');
          2) roda os extratores daquele tipo + os universais (CPF/CNPJ/CEP/datas).
SAIDA   : lista de ACHADOS: {campo, valor, confianca, evidencia, tipo_doc, doc, fonte}.
          Nunca um valor solto: todo achado carrega DE ONDE saiu (CLAUDE.md 6).
FALLBACK: campo que a regra nao acha simplesmente nao vira achado - quem chama decide
          se paga IA (extracao_ia) ou se pede digitacao. Nao inventa valor.

CONFIANCA (escala do CLAUDE.md 6):
  0.95  documento estruturado + rotulo explicito + digito verificador confere
  0.85  rotulo explicito, sem verificador possivel
  0.70  padrao reconhecido sem rotulo (ex.: CEP solto no comprovante)
  0.45  heuristica de posicao/proximidade - o humano TEM que olhar
Achado com confianca < 0.60 entra na tela marcado como hipotese, nunca como fato.

NAO faz de proposito: nao chama IA, nao grava nada, nao decide - so propoe.
"""
from __future__ import annotations

import re
import unicodedata

# --- tipos de documento reconhecidos --------------------------------------
TIPOS = {
    "rg": "Documento de identidade (RG)",
    "cnh": "CNH",
    "cpf": "Cartao CPF",
    "comprovante_residencia": "Comprovante de residencia",
    "ctps": "CTPS / Contratos digitais",
    "trct": "TRCT / Termo de rescisao",
    "contracheque": "Contracheque / holerite",
    "fgts": "Extrato FGTS",
    "procuracao": "Procuracao",
    "contrato_honorarios": "Contrato de honorarios",
    "declaracao": "Declaracao (hipossuficiencia etc.)",
    "certidao": "Certidao (casamento/nascimento)",
    "ficha_atendimento": "Ficha de atendimento",
    "requerimento_inss": "Requerimento / protocolo do INSS",
    "outro": "Outro / nao classificado",
}

# Palavras no NOME DO ARQUIVO -> tipo. Sinal forte: o escritorio nomeia de forma
# consistente (visto nos anexos reais 51/62).
_NOME_PISTAS = [
    (r"CTPS|CONTRATOS?\s*DIGITA", "ctps"),
    (r"\bTRCT\b|RESCIS", "trct"),
    (r"CONTRACHEQUE|HOLERITE|CONTRA\s*CHEQUE", "contracheque"),
    (r"\bFGTS\b", "fgts"),
    (r"PROCURA", "procuracao"),
    (r"COMPROVANTE.*RESID|RESID.*COMPROV|CONTA\s*DE\s*(LUZ|AGUA|ENERGIA)", "comprovante_residencia"),
    (r"DECLARA", "declaracao"),
    (r"CERTIDAO|CASAMENTO|NASCIMENTO", "certidao"),
    (r"\bCONTRATO\b", "contrato_honorarios"),
    (r"\bCNH\b|HABILITA", "cnh"),
    (r"\bRG\b|IDENTIDADE", "rg"),
    (r"\bCPF\b", "cpf"),
    (r"\bPCP\b|FICHA|ATENDIMENTO", "ficha_atendimento"),
]

# Palavras no TEXTO -> tipo (peso menor que o nome do arquivo).
_TEXTO_PISTAS = [
    (r"TERMO DE RESCIS|C[OÓ]DIGO DA RUBRICA|VERBAS RESCIS", "trct", 3),
    # 'CARTEIRA DE TRABALHO' sozinho NAO serve: o extrato do FGTS tambem tem essa
    # coluna, e o extrato real dos anexos caiu como CTPS por causa dela (2026-08-18).
    (r"CARTEIRA DE TRABALHO DIGITAL|CONTRATOS DE TRABALHO|CTPS DIGITAL", "ctps", 3),
    (r"DEMONSTRATIVO DE PAGAMENTO|RECIBO DE PAGAMENTO DE SAL|HOLERITE", "contracheque", 3),
    (r"FUNDO DE GARANTIA|EXTRATO ANAL[IÍ]TICO|VALOR PARA FINS RECIS|"
     r"HIST[OÓ]RICO DE MOVIMENTA[ÇC]|C[OÓ]DIGO DE AFASTAMENTO", "fgts", 4),
    (r"OUTORGA|PROCURA[ÇC][ÃA]O|PODERES DA CL[ÁA]USULA", "procuracao", 3),
    (r"CONTRATO DE (PRESTA[ÇC][ÃA]O DE SERVI[ÇC]OS|HONOR[ÁA]RIOS)|HONOR[ÁA]RIOS ADVOCAT", "contrato_honorarios", 3),
    (r"HIPOSSUFICI|DECLARO,? (PARA|SOB)", "declaracao", 2),
    # Fragmentos que SOBREVIVEM ao OCR de fotocopia. 'REGISTRO GERAL' sai como
    # 'nroisTRO GERA' e nunca casou - por isso todo RG que chegava sem 'RG' no nome
    # do arquivo virava 'outro' (medido em 2026-08-19 nos tres RG reais). Alargar so
    # e' seguro porque _corrobora exige estrutura depois; sem ela este marcador
    # pegaria todo estatuto que cita documento de identidade.
    (r"GISTRO GERAL|CRETARIA DA SEGURAN|RTEIRA DE IDENTIDADE|"
     r"POLEGAR DIREITO|POLE\w* DIRE|DOC\W{0,3}ORIGEM", "rg", 3),
    # 'CARTEIRA NACIONAL DE HABILITACAO' sozinho NAO serve: na foto de CNH real
    # (2026-08-19) o OCR quebrou a frase em 'CARTEIRA NA' / '(CIONAL DE HABILITACAO' e
    # a classificacao caiu para 'outro'. Por isso os alternativos: 'CIONAL DE HABILITA'
    # casa a forma inteira E a mutilada, e o cabecalho trilingue do documento sai
    # intacto porque esta impresso em corpo maior.
    (r"PERMISS[ÃA]O PARA DIRIGIR|CIONAL DE HABILITA|DRIVER\s*LICEN[SC]E|"
     r"PERMISO DE CONDUC", "cnh", 3),
    (r"FATURA|CONTA DE ENERGIA|CONSUMO KWH|ENEL|CAGECE|UNIDADE CONSUMIDORA", "comprovante_residencia", 3),
    (r"CERTID[ÃA]O DE (CASAMENTO|NASCIMENTO)", "certidao", 3),
    # Tela do Portal de Atendimento do INSS. E' TEXTO DIGITAL gerado por sistema -
    # nao passa por OCR, entao os rotulos vem exatos. Peso alto porque a combinacao
    # 'PROTOCOLO DE REQUERIMENTO' + 'Portal de Atendimento' nao aparece em mais nada.
    (r"PORTAL DE ATENDIMENTO INSS|PROTOCOLO DE REQUERIMENTO|"
     r"INFORMAÇÕES DA TAREFA|DADOS INFORMADOS PELO SOLICITANTE",
     "requerimento_inss", 4),
    # O documento da Receita se apresenta pelo proprio titulo, e titulo nao e' termo
    # comum da lingua juridica - por isso ele pode ser marcador. 'CPF' sozinho JAMAIS:
    # ele existe hoje so como pista de NOME DE ARQUIVO, e a medida de 2026-08-20 mostrou
    # o preco disso - em 1.637 paginas digitais o tipo 'cpf' nunca foi alcancado por
    # texto, e o comprovante real da Receita caia em 'outro' com confianca 0.0.
    (r"SITUA\w*\s+CADASTRAL\s+NO\s+CPF|COMPROVANTE\s+DE\s+INSCRI\w*\s+NO\s+CPF|"
     r"CADASTRO\s+DE\s+PESSOAS\s+F[IÍ]SICAS", "cpf", 3),
]


def _sem_acento(s: str) -> str:
    return unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()


def _up(s: str) -> str:
    return _sem_acento(s).upper()


def _up_pos(s: str) -> str:
    """MAIUSCULA e sem acento, com o MESMO COMPRIMENTO do original.

    Necessario porque varios extratores procuram o rotulo no texto normalizado e depois
    recortam o VALOR do texto ORIGINAL pelos indices do match. Com _up() isso e' uma
    bomba-relogio: NFKD+ascii mantem o tamanho para acento comum ('ç'->'c'), mas nao
    para ligaduras que o extrator de PDF produz o tempo todo ('ﬁ' -> 'fi', 2 chars) -
    um unico desses desloca todos os indices seguintes e o recorte sai torto.
    Aqui cada caractere vira exatamente um caractere.
    """
    out = []
    for ch in s:
        d = unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode()
        out.append((d[0] if d else ch).upper())
    return "".join(out)


# Marcas de NORMA sobre o setor, nao de documento do setor. A resolucao da ANEEL fala de
# fatura, unidade consumidora e cobranca em cada paragrafo - e nao e' conta de luz nenhuma.
_RX_NORMA = re.compile(
    r"RESOLU[CÇ][AÃ]O NORMATIVA|REN ANEEL|\bANEEL\b.{0,40}\bN[ºO°]|"
    r"REDA[CÇ][AÃ]O DADA PELA|REVOGAD[OA] PELA|\bINCISO\b|\bPAR[AÁ]GRAFO [UÚ]NICO\b")

# Marcas de que o documento E' uma cobranca, nao fala sobre cobranca.
_ESTRUTURA_CONTA = (
    r"\b\d{5}-?\d{3}\b",                          # CEP
    r"VENCIMENTO",
    r"\bR\$\s*\d",                                # valor
    r"(UNIDADE CONSUMIDORA|MATR[IÍ]CULA|INSTALA[CÇ][AÃ]O)\D{0,12}\d{4,}",
    r"TOTAL A PAGAR|VALOR A PAGAR",
)


# Marcas de que o documento E' uma carteira de identidade, nao um texto que CITA uma.
# 'CARTEIRA DE IDENTIDADE' aparece em estatuto de sindicato, edital e contrato toda vez
# que se lista documento aceito - foi assim que 20 paginas de estatuto e de norma da
# ANEEL entraram no corpus como RG (2026-08-19).
# (padrao, peso). Peso 2 = termo que so existe em documento de identidade; peso 1 =
# termo comum, que sozinho nao sustenta. Exige soma >= 2.
_ESTRUTURA_RG = (
    (r"\bSSP\w{0,4}\b|SECRETARIA DA SEGURAN|CRETARIA DA SEGURAN", 2),
    (r"POLEGAR DIREITO|POLE\w* DIRE", 2),   # so RG imprime a digital
    (r"GISTRO GERAL\D{0,24}\d{4,}", 2),
    (r"FILIA[CÇ][AÃ]O", 1),
    (r"NATURALIDADE", 1),
    (r"DATA DE EXPEDI|EXPEDI[CÇ][AÃ]O", 1),
    (r"DOC\W{0,3}ORIGEM|OUTR\w*\s+RG", 1),
)

# Texto de NORMA ou ESTATUTO. Casa sobre texto ja normalizado por _up(), entao nao
# pode depender de '§' - o simbolo nao tem equivalente ASCII e some na normalizacao.
#
# A primeira versao exigia espaco depois do numero do artigo ('ART. 5 ') e nao casava
# o texto real, que vem 'Art. 5o A distribuidora' - o 'o' do ordinal cola no numero.
# Passou nos casos sinteticos que eu mesmo escrevi e falhou nos documentos reais.
# Marcas de que o documento E' o comprovante da Receita, nao um texto que cita CPF.
# Toda qualificacao juridica repete "CPF: 000.000.000-00" - declaracao rural, contrato
# de financiamento, peticao. Foram exatamente esses dois que o batedor de visao apontou
# como 'cpf' no acervo (2026-08-20) e nenhum era. Conter nao e' ser: e' o mesmo erro da
# norma da ANEEL (ERR-056) e do estatuto do sindicato, agora pela terceira vez.
_ESTRUTURA_CPF = (
    r"RECEITA FEDERAL|MINIST[EÉ]RIO DA FAZENDA",
    r"DATA DA INSCRI",                              # so este documento tem
    r"SITUA\w*\s+CADASTRAL",
    r"D[IÍ]GITO VERIFICADOR",
    r"C[OÓ]DIGO DE CONTROLE",
    r"COMPROVANTE EMITIDO",
)

# Clausula denuncia contrato. Nao entrou no _RX_ARTICULADO porque aquele limiar (>=3)
# esta' calibrado para o RG e mexer nele mexeria numa medida ja fechada.
_RX_CLAUSULA = re.compile(r"CL[AÁ]USULA|MUTU[AÁ]RIO|AGENTE FINANCEIRO|"
                          r"OUTORGANTE|CONTRATANTE")

_RX_ARTICULADO = re.compile(
    r"(^|\n)\s*ART\.?\s*\d|"
    r"PARAGRAFO ÚNICO|PARAGRAFO UNICO|\bINCISO\b|"
    r"REDACAO DADA|REDAÇÃO DADA|"
    r"(^|\n)\s*[IVX]{1,5}\s*[-.]",
    re.M)


def _corrobora(tipo: str, txt_u: str) -> bool:
    """O vocabulario bateu - mas o documento TEM a forma do tipo?

    Nasceu de um defeito real medido no acervo (2026-08-19): 219 paginas foram
    classificadas como comprovante de residencia, e 150 delas nao tinham NENHUM campo.
    Eram paginas da resolucao da ANEEL anexada a um processo consumerista - o texto que
    REGULAMENTA conta de luz, cheio de 'fatura' e 'unidade consumidora'.

    Palavra-chave sozinha responde "o texto fala disso?". A pergunta util e' "o texto E'
    isso?" - e documento de cobranca tem estrutura: CEP, vencimento, valor, numero de
    instalacao. A norma tem o vocabulario e nao tem a estrutura.

    Escrevi aqui, na primeira versao, que 'so o comprovante precisa disto porque os
    outros marcadores sao especificos o bastante'. O corpus derrubou isso em meia hora:
    'CARTEIRA DE IDENTIDADE' aparece em estatuto de sindicato listando documento aceito
    para votar, e 20 paginas de estatuto entraram como RG. Marcador que e' TERMO COMUM da
    lingua juridica precisa de corroboracao - e a lista de quais sao esses so o acervo
    responde.
    """
    if tipo == "comprovante_residencia":
        if _RX_NORMA.search(txt_u):
            return False
        return sum(1 for rx in _ESTRUTURA_CONTA if re.search(rx, txt_u)) >= 2

    if tipo == "rg":
        # Estatuto de sindicato e edital citam 'Carteira de Identidade' na lista de
        # documentos aceitos. Texto articulado (Art., incisos, paragrafos) nunca e' uma
        # carteira - carteira nao tem artigo.
        if _RX_NORMA.search(txt_u) or len(_RX_ARTICULADO.findall(txt_u)) >= 3:
            return False
        return sum(peso for rx, peso in _ESTRUTURA_RG if re.search(rx, txt_u)) >= 2

    if tipo == "cpf":
        # Contrato e declaracao repetem CPF e continuam sendo contrato e declaracao.
        if _RX_NORMA.search(txt_u) or _RX_CLAUSULA.search(txt_u):
            return False
        # O comprovante da Receita e' SOBRE um CPF - tem que trazer um valido. A
        # declaracao rural tambem traz, por isso isto sozinho nao basta: e' filtro
        # barato antes do teste de estrutura, nao o teste.
        if not any(cpf_valido(c) for c in _RX_CPF.findall(txt_u)):
            return False
        return sum(1 for rx in _ESTRUTURA_CPF if re.search(rx, txt_u)) >= 2

    return True


def classificar(nome_arquivo: str, texto: str) -> dict:
    """{tipo, confianca, por} - nome do arquivo manda; texto confirma ou decide o empate."""
    nome_u = _up(nome_arquivo)
    txt_u = _up(texto)[:6000]                      # inicio do doc basta p/ classificar
    por_nome = None
    for rx, tipo in _NOME_PISTAS:
        if re.search(rx, nome_u):
            por_nome = tipo
            break
    placar: dict[str, int] = {}
    for rx, tipo, peso in _TEXTO_PISTAS:
        if re.search(rx, txt_u) and _corrobora(tipo, txt_u):
            placar[tipo] = placar.get(tipo, 0) + peso
    por_texto = max(placar, key=placar.get) if placar else None

    if por_nome and por_texto == por_nome:
        return {"tipo": por_nome, "confianca": 0.95, "por": "nome+texto"}
    # 'PCP'/'FICHA' no nome do arquivo e' rotulo INTERNO do escritorio: o arquivo real
    # e' o pacote de pecas (procuracao + contrato + declaracao). Quando o texto diz o
    # que o documento e', ele vence esse apelido (visto no 'PCP TRAB-CIVEL.docx').
    if por_nome == "ficha_atendimento" and por_texto in (
            "procuracao", "contrato_honorarios", "declaracao"):
        return {"tipo": por_texto, "confianca": 0.80, "por": "texto (nome era apelido interno)"}
    if por_nome:
        # Sem texto (scan) o nome e' tudo que ha - mas nao vira 0.95 por isso.
        return {"tipo": por_nome, "confianca": 0.75 if not txt_u.strip() else 0.70,
                "por": "nome do arquivo"}
    if por_texto:
        return {"tipo": por_texto, "confianca": 0.70, "por": "texto"}
    return {"tipo": "outro", "confianca": 0.0, "por": "nao reconhecido"}


# --- validadores (digito verificador = evidencia objetiva, nao heuristica) --
def cpf_valido(cpf: str) -> bool:
    d = re.sub(r"\D", "", cpf or "")
    if len(d) != 11 or d == d[0] * 11:
        return False
    for pos in (9, 10):
        s = sum(int(d[i]) * ((pos + 1) - i) for i in range(pos))
        dv = (s * 10) % 11
        if dv == 10:
            dv = 0
        if dv != int(d[pos]):
            return False
    return True


def cnpj_valido(cnpj: str) -> bool:
    d = re.sub(r"\D", "", cnpj or "")
    if len(d) != 14 or d == d[0] * 14:
        return False
    for pos, pesos in ((12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]),
                       (13, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])):
        s = sum(int(d[i]) * pesos[i] for i in range(pos))
        dv = s % 11
        dv = 0 if dv < 2 else 11 - dv
        if dv != int(d[pos]):
            return False
    return True


# --- helpers de achado -----------------------------------------------------
def _achado(campo, valor, confianca, evidencia, fonte="regra"):
    return {"campo": campo, "valor": str(valor).strip(), "confianca": round(confianca, 2),
            "evidencia": re.sub(r"\s+", " ", str(evidencia))[:180], "fonte": fonte}


def _janela(texto: str, m: re.Match, raio: int = 60) -> str:
    ini = max(0, m.start() - raio)
    return texto[ini:m.end() + raio]


_RX_CPF = re.compile(r"\b(\d{3}\.?\d{3}\.?\d{3}-?\d{2})\b")
_RX_CNPJ = re.compile(r"\b(\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2})\b")
_RX_CEP = re.compile(r"\b(\d{5}-?\d{3})\b")
_RX_DATA = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")
_RX_PIS = re.compile(r"\b(\d{3}\.?\d{5}\.?\d{2}-?\d)\b")
_RX_EMAIL = re.compile(r"\b([\w\.\-]+@[\w\-]+\.[\w\.\-]{2,})\b")
_RX_FONE = re.compile(r"\(?(\d{2})\)?\s?9?\d{4}[-\s]?\d{4}")

# Rotulo -> campo do template de clientes. O valor e' o que vem DEPOIS do rotulo,
# na mesma linha (formulario brasileiro padrao).
_ROTULOS = [
    (r"NOME\s*(?:COMPLETO|DO\s*TRABALHADOR|DO\s*EMPREGADO|CIVIL)?\s*[:\-]", "nome_completo_razao_social", 0.85),
    (r"NOME\s*DA?\s*M[AÃ]E\s*[:\-]", "nome_mae", 0.85),
    (r"NOME\s*DO?\s*PAI\s*[:\-]", "nome_pai", 0.85),
    # 'NASCIMENTO' SOZINHO nao serve de rotulo: e' um dos sobrenomes mais comuns do
    # Brasil. No comprovante real do processo 51 ('...Braga Do Nascimento'), a regra
    # antiga capturou o CPF como se fosse data de nascimento. Exige a palavra DATA.
    (r"DATA\s*(?:DE\s*)?NASC(?:IMENTO)?\s*[:\-]", "data_de_nascimento", 0.85),
    (r"ESTADO\s*CIVIL\s*[:\-]", "estado_civil", 0.85),
    (r"NACIONALIDADE\s*[:\-]", "nacionalidade", 0.85),
    (r"(?:PROFISS[AÃ]O|FUN[CÇ][AÃ]O|CARGO|OCUPA[CÇ][AÃ]O)\s*[:\-]", "profissao", 0.80),
    (r"(?:RG|REGISTRO\s*GERAL|IDENTIDADE|C[EÉ]D\.?\s*IDENT)\s*(?:N[ºO°]?)?\s*[:\-]", "rg_inscricao_estadual", 0.85),
    (r"(?:[OÓ]RG[AÃ]O\s*(?:EMISSOR|EXPEDIDOR)|EXPEDIDOR)\s*[:\-]", "orgao_emissor", 0.80),
    (r"(?:CEP)\s*[:\-]", "cep", 0.85),
    (r"(?:BAIRRO)\s*[:\-]", "bairro", 0.85),
    (r"(?:CIDADE|MUNIC[IÍ]PIO)\s*[:\-]", "cidade", 0.85),
    (r"(?:ENDERE[CÇ]O|LOGRADOURO|RUA|AVENIDA)\s*[:\-]", "logradouro", 0.75),
    (r"(?:COMPLEMENTO)\s*[:\-]", "complemento", 0.80),
    (r"(?:E-?MAIL)\s*[:\-]", "email", 0.85),
    (r"(?:PIS|PASEP|NIT)\s*[:\-]", "nit_pis_pasep", 0.85),
    (r"(?:CTPS|CARTEIRA\s*DE\s*TRABALHO)\s*(?:N[ºO°]?)?\s*[:\-]", "ctps", 0.80),
    (r"(?:S[EÉ]RIE)\s*[:\-]", "ctps_serie", 0.75),
]

# Valor plausivel numa linha de formulario: para no proximo rotulo/quebra.
_RX_VALOR = r"\s*([^\n\r|]{2,80}?)(?=\s{2,}[A-Z]{3,}\s*:|\s*[\n\r|]|$)"

_UFS = ("AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO").split()


# Rotulos que o OCR costuma colar no fim do valor do campo anterior. Cortar aqui e' o
# que separa '000000000 SSP, CPF' (que ia inteiro pra planilha) de '000000000'.
_RX_ROTULO_VIZINHO = re.compile(
    r"\s*(?:,|;|\||\bCPF\b|\bCNPJ\b|\bRG\b|\b[OÓ]RG[AÃ]O\b|\bEXPED|\bEMISSOR|\bSERIE\b|"
    r"\bS[EÉ]RIE\b|\bDATA\b|\bNASC|\bFILIA|\bRESIDENTE\b|\bENDERE[CÇ]O\b|\bFORMA\s+DE\b)",
    re.I)


def _limpar(campo: str, valor: str) -> str:
    """Tira do valor o rotulo do campo VIZINHO, que o OCR gruda no fim da linha."""
    if campo in ("rg_inscricao_estadual", "cpf_cnpj", "nit_pis_pasep", "ctps",
                 "ctps_serie", "cnh", "orgao_emissor", "cep"):
        v = _RX_ROTULO_VIZINHO.split(valor, maxsplit=1)[0].strip(" .:-|")
        return v or valor
    return valor


# Frases com que a IA diz "nao achei". Nenhuma delas e' valor de campo nenhum.
# A IA responde EM PROSA quando nao acha o campo. Duas formas, e elas precisam de
# regras diferentes:
#   FRASE  - 'Nao localizado no documento', 'Sem registro'. Casa do inicio; NAO pode
#            terminar em \b, porque 'localizad' seria seguido de 'o' e a fronteira
#            de palavra falharia (foi assim que 'Nao localizado' passou e 'Nao
#            localizado' com til nao passou - dois caminhos diferentes no mesmo regex).
#   TOKEN  - '-', 'N/A', 'null'. So vale se for o VALOR INTEIRO: um '-' no meio de um
#            nome de rua e' legitimo.
_RX_NEGATIVA_FRASE = re.compile(
    r"^\s*(n[aã]o\s+(consta|localizad|informad|identificad|encontrad|"
    r"hav|apar|vis[ií]vel|leg[ií]vel|dispon[ií]vel|preenchid|"
    r"aplic|se aplica)|"
    r"sem (informa|registro|dado|preenchimento)|"
    r"indispon[ií]vel|ileg[ií]vel|ilegivel|campo vazio)",
    re.I)

_RX_NEGATIVA_TOKEN = re.compile(
    r"^\s*(n[/.]?a|n[aã]o|none|null|nulo|nenhum[ao]?|nada|"
    r"[-.,;:_\s]+)\s*$",
    re.I)


# Documento-cartao nao imprime endereco. Nao e' regra de negocio - e' o documento fisico.
TIPOS_SEM_ENDERECO = {"rg", "cnh", "cpf"}
CAMPOS_ENDERECO = {"cep", "logradouro", "numero", "complemento", "bairro", "cidade", "uf"}


# Quem de fato EMITE documento de identidade no Brasil. Fragmento, nunca palavra
# inteira: o OCR come letra ('SSPO-CE' por 'SSPDS-CE') e o valor vem colado a' UF
# ('SSPCE', 'SSPDSCE' - os dois estao no acervo).
_RX_ORGAO = re.compile(
    r"\bSSP|\bSESP|\bSDS\b|\bSEDS\b|\bSEJUSP|\bSEJUC|\bSESEG|\bSSPDS|"
    r"SECRETARIA D[AE] SEGURAN|SEGURAN[CÇ]A P[UÚ]BLICA|"
    r"POL[IÍ]CIA CIVIL|\bPC[-/ ]?[A-Z]{2}\b|"
    r"\bIFP\b|\bIIRGD\b|\bITEP\b|\bIGP\b|\bIML\b|INSTITUTO DE IDENTIFICA|"
    r"INSTITUTO DE CRIMINAL|"
    r"\bDETRAN|\bDPF\b|POL[IÍ]CIA FEDERAL|"
    r"\bMTE\b|\bMTPS\b|\bMTB\b|MINIST[EÉ]RIO DO TRABALHO|\bCTPS\b|"
    r"\bOAB\b|\bCREA\b|\bCRM\b|\bCRO\b|\bCRC\b|\bCRP\b|\bCOREN\b|\bCRF\b|\bCRA\b|"
    r"\bMB\b|\bEB\b|\bFAB\b|\bMAER\b|MARINHA|EX[EÉ]RCITO|AERON[AÁ]UTICA")


def _plausivel(campo: str, valor: str) -> bool:
    """O valor tem a CARA do campo? Filtro barato contra rotulo que casou por acaso.

    Nasceu do OCR do comprovante real: sem isto, um 'CPF: 000...' entrou como data de
    nascimento. Texto de OCR e' cheio dessas colisoes - vale conferir a forma antes
    de propor o valor ao humano.
    """
    v = valor.strip()
    # 1) A IA responde EM PROSA quando nao acha o campo ("Nao localizado no
    #    documento", "Nao consta", "N/A"). O prompt pede omissao, mas ela obedece
    #    so na maioria das vezes. Antes isso era barrado campo a campo - e' um jogo
    #    que nunca acaba: em 2026-08-18 vazou por "ctps", em 2026-08-19 por
    #    "estado_civil". A negativa e' a MESMA frase em qualquer campo, entao o
    #    filtro passa a ser um so, aqui, para todos.
    if _RX_NEGATIVA_FRASE.search(v) or _RX_NEGATIVA_TOKEN.search(v):
        return False
    # 2) Nacionalidade tem vocabulario fechado. Sem isto a IA devolveu a NATURALIDADE
    #    ("ALTAMIRA - PA") no campo de nacionalidade, e ela ia para a planilha e para
    #    a peca como se fosse nacionalidade.
    if campo == "nacionalidade":
        return bool(_RX_NACIONALIDADE.search(v))
    # 3) Orgao emissor tambem tem vocabulario fechado, e cai no mesmo erro da
    #    nacionalidade - com um agravante. Numa fotocopia de RG + cartao CPF na MESMA
    #    folha (acervo, 2026-08-20) a IA devolveu 'MINISTERIO DA FAZENDA' como orgao
    #    emissor: o emissor do OUTRO documento da folha. Quando ha' dois documentos
    #    numa imagem so, campo de um vaza para o slot do outro, e o resultado e'
    #    plausivel e errado - o tipo que passa numa conferencia rapida.
    #
    #    Medido antes de fechar: nas 1.637 paginas digitais do acervo este campo tem 6
    #    valores distintos. O portao mantem 25 das 28 ocorrencias e derruba 3, todas
    #    lixo de rotulo colado ('Genero: Masculino Estado Civil' entrava como orgao).
    if campo == "orgao_emissor":
        return bool(_RX_ORGAO.search(_up(v)))
    if campo.startswith("data") or campo in ("_data_admissao", "_data_demissao"):
        return bool(_RX_DATA.search(v) or re.search(r"\d{4}-\d{2}-\d{2}", v))
    if campo in ("nome_completo_razao_social", "nome_mae", "nome_pai"):
        # Portao UNICO para nome de pessoa. A regra antiga era so 'tem letras o
        # bastante' - e deixou passar 'E) (1 HABILITACAO 7' como nome do cliente numa
        # foto de CNH (2026-08-19). Consertar extrator por extrator nao adianta: o
        # valor tambem sai dos extratores genericos. Aqui vale para todos de uma vez.
        #
        # Razao social escapa do teste de forma: empresa tem sigla curta legitima
        # ('J R COMERCIO LTDA') e o teste de nome de pessoa a rejeitaria.
        if campo == "nome_completo_razao_social" and _RX_EMPRESA.search(_up(v)):
            letras = sum(c.isalpha() for c in v)
            return letras >= 5
        return bool(_parece_nome(v))
    if campo in ("cep",):
        return len(re.sub(r"\D", "", v)) == 8
    if campo in ("uf",):
        return v.strip().upper()[:2] in _UFS
    if campo in ("cpf_cnpj", "rg_inscricao_estadual", "nit_pis_pasep", "ctps"):
        return bool(re.search(r"\d{3,}", v))
    return True


def _extrair_rotulados(texto: str) -> list[dict]:
    """Campos por rotulo explicito. E' daqui que sai a maior parte do que presta."""
    achados = []
    txt = texto.replace("\t", "  ")
    txt_u = _up_pos(txt)
    for rx, campo, conf in _ROTULOS:
        for m in re.finditer(rx + _RX_VALOR, txt_u):
            bruto = txt[m.start(1):m.end(1)]      # recorta do texto ORIGINAL (com acento)
            valor = bruto.strip(" .:-|")
            if not valor or len(valor) < 2:
                continue
            if re.fullmatch(r"[\W_]+", valor):
                continue
            if not _plausivel(campo, valor):
                continue
            achados.append(_achado(campo, valor, conf, _janela(txt, m)))
            break                                  # 1o rotulo de cada tipo basta
    return achados


def _extrair_universais(texto: str) -> list[dict]:
    """Padroes que valem em qualquer documento (com verificador quando existe)."""
    achados = []
    txt_u = _up_pos(texto)

    for m in _RX_CPF.finditer(texto):
        bruto = m.group(1)
        # janela larga (60): na CTPS digital o rotulo 'CPF' fica na LINHA DE CIMA,
        # nao ao lado do numero - com 30 caracteres o rotulo nao entrava.
        jan = _up(_janela(texto, m, 60))
        rotulado = "CPF" in jan
        if cpf_valido(bruto):
            conf = 0.95 if rotulado else 0.80
        else:
            conf = 0.30                            # digito nao fecha: quase sempre e' outro numero
        achados.append(_achado("cpf_cnpj", _fmt_cpf(bruto), conf, _janela(texto, m)))

    for m in _RX_CNPJ.finditer(texto):
        bruto = m.group(1)
        conf = 0.90 if cnpj_valido(bruto) else 0.30
        achados.append(_achado("_cnpj_no_documento", bruto, conf, _janela(texto, m)))

    for m in _RX_CEP.finditer(texto):
        jan = _up(_janela(texto, m, 40))
        if "CEP" in jan:
            achados.append(_achado("cep", m.group(1), 0.90, _janela(texto, m)))
        else:
            achados.append(_achado("cep", m.group(1), 0.55, _janela(texto, m)))

    for m in _RX_PIS.finditer(texto):
        jan = _up(_janela(texto, m, 40))
        if re.search(r"PIS|PASEP|NIT", jan):
            achados.append(_achado("nit_pis_pasep", m.group(1), 0.90, _janela(texto, m)))

    for m in _RX_EMAIL.finditer(texto):
        achados.append(_achado("email", m.group(1).lower(), 0.85, _janela(texto, m)))

    for m in _RX_FONE.finditer(texto):
        jan = _up(_janela(texto, m, 40))
        if re.search(r"FONE|TELEFONE|CELULAR|WHATSAPP|CONTATO", jan):
            achados.append(_achado("telefone_1", m.group(0).strip(), 0.80, _janela(texto, m)))

    # UF: so quando colada num CEP/cidade (senao qualquer sigla vira UF)
    for m in re.finditer(r"\b([A-Z]{2})\b(?=\s*[-,/]?\s*\d{5}-?\d{3}|\s*$)", txt_u, re.M):
        if m.group(1) in _UFS:
            achados.append(_achado("uf", m.group(1), 0.65, _janela(txt_u, m)))
            break
    return achados


def _fmt_cpf(cpf: str) -> str:
    d = re.sub(r"\D", "", cpf)
    return "{}.{}.{}-{}".format(d[:3], d[3:6], d[6:9], d[9:]) if len(d) == 11 else cpf


def cpf_do_nome_arquivo(nome: str) -> dict | None:
    """A CTPS digital do gov.br ja traz o CPF NO NOME DO ARQUIVO
    ('CTPSContratosDigitais_529.982.247-25_08-06-2026.pdf'). Extracao de graca,
    e a unica que funciona mesmo quando o PDF e' um scan sem texto."""
    m = _RX_CPF.search(nome or "")
    if not m or not cpf_valido(m.group(1)):
        return None
    return _achado("cpf_cnpj", _fmt_cpf(m.group(1)), 0.90,
                   "nome do arquivo: {}".format(nome), fonte="nome_arquivo")


# --- bloco de QUALIFICACAO em prosa (o extrator de maior rendimento) -------
# Calibrado 2026-08-18 contra 'PCP TRAB-CIVEL.docx' dos anexos reais 51 e 62. A frase
# de qualificacao do escritorio e' sempre esta, e aparece 3x no mesmo arquivo
# (procuracao, contrato e declaracao):
#   NOME, brasileiro, solteiro(a), porteiro, RG: 000000000 SSP, CPF: 000.000.000-00,
#   residente e domiciliado(a) no(a) Rua X, 123, Bairro, Fortaleza/CE, CEP: 60.000-000.
# Ela sozinha entrega 11 das 42 colunas do template de clientes, com 0 token.
_RX_QUALIF = re.compile(
    r"(?:OUTORGANTE|CONTRATANTE|DECLARANTE|Eu)\s*[:,]\s*(.{20,400}?CEP\s*[:\-]?\s*[\d\.\-]{8,10})",
    re.I | re.S)
_ESTADOS_CIVIS = (r"solteir[oa]|casad[oa]|divorciad[oa]|vi[úu]v[oa]|separad[oa]|"
                  r"uni[ãa]o est[áa]vel|amasiad[oa]|convivente")
_RX_NACIONALIDADE = re.compile(r"\b(brasileir[oa]|estrangeir[oa]|portugu[êe]s[a]?)\b", re.I)


def _extrair_qualificacao_prosa(texto: str) -> list[dict]:
    """Le a frase de qualificacao inteira. Vale para procuracao, contrato, declaracao
    e peticao inicial - todas repetem o mesmo padrao."""
    m = _RX_QUALIF.search(texto or "")
    if not m:
        return []
    bloco = re.sub(r"\s+", " ", m.group(1)).strip()
    ev = bloco[:180]
    ach = []

    # nome: do inicio ate a primeira virgula (a nacionalidade encerra a qualificacao)
    mn = re.match(r"([^,]{5,120}?),", bloco)
    if mn:
        nome = mn.group(1).strip(" .:-")
        if len(nome.split()) >= 2:
            ach.append(_achado("nome_completo_razao_social", nome, 0.85, ev))

    mnac = _RX_NACIONALIDADE.search(bloco)
    if mnac:
        ach.append(_achado("nacionalidade", mnac.group(1).capitalize(), 0.85, ev))
        # sexo sai da FLEXAO da nacionalidade/estado civil (brasileiro vs brasileira)
        sexo = "F" if mnac.group(1).lower().endswith("a") else "M"
        ach.append(_achado("sexo", sexo, 0.60, "flexao de '{}'".format(mnac.group(1))))

    mec = re.search(r"\b(" + _ESTADOS_CIVIS + r")\b(?:\(a\))?", bloco, re.I)
    if mec:
        ach.append(_achado("estado_civil", mec.group(1).capitalize(), 0.85, ev))
        # profissao: o item ENTRE o estado civil e o RG (posicao fixa da frase)
        resto = bloco[mec.end():]
        mp = re.match(r"\s*\(a\)\s*,\s*([^,]{3,60}?)\s*,\s*(?:RG|CPF|C[ÉE]D)", resto, re.I) or \
            re.match(r"\s*,\s*([^,]{3,60}?)\s*,\s*(?:RG|CPF|C[ÉE]D)", resto, re.I)
        if mp:
            ach.append(_achado("profissao", mp.group(1).strip(" .:-"), 0.80, ev))

    mrg = re.search(r"\bRG\s*[:\-]?\s*([\dA-Z\.\-/]{4,20})\s*([A-Z]{2,10}(?:/[A-Z]{2})?)?", bloco, re.I)
    if mrg:
        ach.append(_achado("rg_inscricao_estadual", mrg.group(1).strip(" .-"), 0.85, ev))
        if mrg.group(2) and mrg.group(2).upper() not in ("CPF",):
            ach.append(_achado("orgao_emissor", mrg.group(2).upper(), 0.80, ev))

    mend = re.search(r"domiciliad[oa](?:\(a\))?\s*(?:no|na|em)(?:\(a\))?\s*(.+?)(?:,\s*CEP)",
                     bloco, re.I)
    if mend:
        partes = [p.strip(" .") for p in mend.group(1).split(",") if p.strip(" .")]
        # padrao do escritorio: Logradouro, Numero, Bairro, Cidade/UF
        if partes:
            ach.append(_achado("logradouro", partes[0], 0.80, ev))
        if len(partes) >= 2 and re.fullmatch(r"\d{1,6}[A-Za-z]?", partes[1]):
            ach.append(_achado("numero", partes[1], 0.80, ev))
        if len(partes) >= 3:
            ach.append(_achado("bairro", partes[2], 0.75, ev))
        mcid = re.search(r"([^,/]{3,40})\s*/\s*([A-Z]{2})\b", mend.group(1))
        if mcid:
            ach.append(_achado("cidade", mcid.group(1).strip(" ."), 0.80, ev))
            if mcid.group(2) in _UFS:
                ach.append(_achado("uf", mcid.group(2), 0.85, ev))
    return ach


def _linha_apos(texto: str, rotulo: str) -> tuple[str, str] | None:
    """Valor de um rotulo que fica SOZINHO numa linha, com o valor na linha seguinte.

    E' o layout da CTPS digital do gov.br e do extrato do FGTS (calibrado nos anexos
    reais): 'Nome civil\\nFRANCIELDO ...'. O regex de 'ROTULO: valor' nao pega nada disso.
    """
    m = re.search(r"^[ \t]*" + rotulo + r"[ \t]*$\s*\n[ \t]*([^\n\r]{2,120})",
                  texto, re.I | re.M)
    if not m:
        return None
    return m.group(1).strip(" .:-|"), _janela(texto, m, 20)


# --- extratores especificos por tipo --------------------------------------
def _extrair_trct(texto: str) -> list[dict]:
    """TRCT: empregador (= parte adversa) e as datas do contrato.

    O formulario oficial e' COLUNAR e numerado: uma linha com os rotulos
    ('01 CNPJ/CEI 02 Razao Social/Nome') e a linha seguinte com os valores
    ('00.000.000/0001-00 CONDOMINIO EDIFICIO STAR CITY'). Calibrado no TRCT real do
    processo 51 lido por OCR - a versao anterior devolvia a LINHA DE ROTULOS como se
    fosse o nome do empregador.
    """
    achados = []
    txt_u = _up_pos(texto)

    # linha de valores logo apos o cabecalho numerado do empregador
    m = re.search(r"CNPJ/CEI[^\n]*RAZ[AÃ]O SOCIAL[^\n]*\n([^\n\r]+)", txt_u)
    if m:
        linha = texto[m.start(1):m.end(1)]
        ev = "linha de valores do TRCT: " + linha[:120]
        mcnpj = _RX_CNPJ.search(linha)
        if mcnpj:
            achados.append(_achado("_cnpj_empregador", mcnpj.group(1),
                                   0.90 if cnpj_valido(mcnpj.group(1)) else 0.40, ev))
            nome = linha[mcnpj.end():].strip(" .:-|")
            if len(nome) >= 4:
                achados.append(_achado("_empregador", nome, 0.85, ev))
    if not any(a["campo"] == "_empregador" for a in achados):
        m = re.search(r"(?:EMPREGADOR|RAZAO SOCIAL)\s*[:\-]\s*([^\n\r|]{4,90})", txt_u)
        if m:
            achados.append(_achado("_empregador", texto[m.start(1):m.end(1)].strip(" .:-"),
                                   0.70, _janela(texto, m)))
    # nome do trabalhador: linha de valores do bloco PIS/PASEP + Nome
    m = re.search(r"PIS/PASEP[^\n]*NOME[^\n]*\n([^\n\r]+)", txt_u)
    if m:
        linha = texto[m.start(1):m.end(1)]
        mpis = _RX_PIS.search(linha)
        if mpis:
            achados.append(_achado("nit_pis_pasep", mpis.group(1), 0.85, linha[:120]))
        # O nome NAO pode depender do PIS ter casado: o OCR agrupa os digitos do
        # PIS de outro jeito ('000.000.000.00' em vez de '000.00000.00-0') e, na
        # versao anterior, o nome do trabalhador ia junto com o PIS pro ralo.
        # Aqui basta descartar o bloco numerico do inicio da linha.
        nome = re.sub(r"^[\s\d\.\-/]{6,}", "", linha).strip(" .:-|")
        if len(nome) >= 5 and sum(c.isalpha() for c in nome) >= 5:
            achados.append(_achado("nome_completo_razao_social", nome, 0.85, linha[:120]))
    for rx, campo in ((r"(?:DATA\s*DE\s*)?ADMISS[AÃ]O\s*[:\-]?\s*", "_data_admissao"),
                      (r"(?:DATA\s*DO?\s*)?(?:AFASTAMENTO|DEMISS[AÃ]O|RESCIS[AÃ]O)\s*[:\-]?\s*",
                       "_data_demissao"),
                      (r"(?:MOTIVO\s*(?:DA\s*RESCIS[AÃ]O|DO\s*AFASTAMENTO))\s*[:\-]?\s*",
                       "_motivo_rescisao")):
        m = re.search(rx + r"([^\n\r|]{2,60})", txt_u)
        if m:
            valor = texto[m.start(1):m.end(1)].strip(" .:-")
            if valor:
                achados.append(_achado(campo, valor, 0.80, _janela(texto, m)))
    return achados


def _extrair_comprovante(texto: str) -> list[dict]:
    """Comprovante de residencia: o endereco e' o produto principal.

    A linha de endereco da fatura costuma ser 'RUA X, 123 APT 2 - BAIRRO - CIDADE/UF CEP'.
    Confianca 0.6: e' posicional. O humano confere na tela - por isso ela existe.
    """
    achados = []
    m = re.search(r"(?:^|\n)\s*((?:RUA|AV|AVENIDA|TRAVESSA|ALAMEDA|ROD|RODOVIA|PRA[CÇ]A|"
                  r"ESTRADA)[^\n\r]{6,90})", texto, re.I)
    if m:
        linha = m.group(1).strip()
        # A fatura escreve 'Rua X, 123 - Bairro' e o OCR ainda cola o rotulo seguinte
        # ('... Vicente Pinzon CPF'). Corta no ' - ' e joga o resto em bairro; sem isso
        # o logradouro entrava com bairro e lixo colados (visto no comprovante real).
        partes = re.split(r"\s+-\s+", linha, maxsplit=1)
        via = partes[0].strip(" .,-")
        achados.append(_achado("logradouro", via, 0.60, linha))
        mnum = re.search(r",\s*(\d{1,6})\b", via)
        if mnum:
            achados.append(_achado("numero", mnum.group(1), 0.55, linha))
            achados.append(_achado("logradouro", via[:mnum.start()].strip(" .,-"), 0.65, linha))
        if len(partes) > 1:
            # O OCR cola a COLUNA DA DIREITA da fatura no fim da linha do endereco
            # ('Vicente Pinzon CPF Forma de Pagamento'). Corta no PRIMEIRO rotulo
            # conhecido, nao so num sufixo de uma palavra.
            bairro = re.split(
                r"\s+(?:CPF|CNPJ|CEP|C[OÓ]DIGO|VENCIMENTO|VALOR|FORMA\s+DE|"
                r"FONE|TELEFONE|N[UÚ]MERO|CLIENTE|CONTRATO)\b",
                partes[1].strip(" .,-"), maxsplit=1, flags=re.I)[0].strip(" .,-")
            if 2 < len(bairro) <= 40:
                achados.append(_achado("bairro", bairro, 0.60, linha))
    return achados


def _extrair_ctps(texto: str) -> list[dict]:
    """CTPS Digital (gov.br) - o documento mais rico do pacote, e ele vem DIGITAL.

    Calibrado contra 'CTPSContratosDigitais_*.pdf' dos anexos reais 51/62. Entrega, de
    graca: nome civil, sexo, nascimento, nacionalidade, nome da mae, empregador + CNPJ
    (= parte adversa do processo), cargo, salario e o periodo do contrato.
    """
    achados = []
    for rot, campo, conf in ((r"Nome civil", "nome_completo_razao_social", 0.90),
                             (r"Nome social", "apelido_nome_fantasia", 0.80),
                             (r"Nome da m[ãa]e", "nome_mae", 0.90),
                             (r"Nome do pai", "nome_pai", 0.90),
                             (r"Empregador", "_empregador", 0.85),
                             (r"Sal[áa]rio contratual", "_salario", 0.80)):
        r = _linha_apos(texto, rot)
        if r:
            achados.append(_achado(campo, r[0], conf, r[1]))

    # linha de valores do cabecalho 'CPF Sexo Data de nascimento Nacionalidade'
    m = re.search(r"CPF\s+Sexo\s+Data de nascimento\s+Nacionalidade\s*\n([^\n\r]+)", texto, re.I)
    if m:
        linha = m.group(1)
        ev = "linha de dados pessoais da CTPS: " + linha
        msex = re.search(r"\b(Masculino|Feminino)\b", linha, re.I)
        if msex:
            achados.append(_achado("sexo", "M" if msex.group(1)[0].upper() == "M" else "F",
                                   0.90, ev))
        mdt = _RX_DATA.search(linha)
        if mdt:
            achados.append(_achado("data_de_nascimento", mdt.group(1), 0.90, ev))
        mnac = _RX_NACIONALIDADE.search(linha)
        if mnac:
            achados.append(_achado("nacionalidade", mnac.group(1).capitalize(), 0.90, ev))

    # cargo: cabecalho 'Cargo CBO Cargo' e' seguido de 'PORTEIRO 5174-10'
    m = re.search(r"Cargo\s+CBO[^\n]*\n\s*([A-Za-zÀ-ÿ ]{3,40}?)\s+\d{4}-\d{2}", texto, re.I)
    if m:
        achados.append(_achado("profissao", m.group(1).strip().title(), 0.85,
                               _janela(texto, m)))

    # periodo do contrato: 'dd/mm/aaaa - dd/mm/aaaa' logo apos 'Contratos de trabalho'
    m = re.search(r"Contratos de trabalho\s*\n\s*(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}/\d{2}/\d{4})?",
                  texto, re.I)
    if m:
        achados.append(_achado("_data_admissao", m.group(1), 0.85, _janela(texto, m)))
        if m.group(2):
            achados.append(_achado("_data_demissao", m.group(2), 0.85, _janela(texto, m)))

    # CNPJ do estabelecimento = o CNPJ da parte adversa (o 'CNPJ RAIZ' tem 8 digitos e nao serve)
    m = re.search(r"CNPJ\s*:\s*(\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2})", texto)
    if m:
        conf = 0.90 if cnpj_valido(m.group(1)) else 0.40
        achados.append(_achado("_cnpj_empregador", m.group(1), conf, _janela(texto, m)))
    return achados


def _extrair_fgts(texto: str) -> list[dict]:
    """Extrato analitico do FGTS: mesmo layout colunar (cabecalho / linha de valores).

    Serve de CONFIRMACAO cruzada da CTPS (admissao, PIS, empregador) - quando os dois
    batem, o dossie sobe a confianca; quando divergem, a tela mostra a divergencia.
    """
    achados = []
    m = re.search(r"EMPREGADOR\s+DATA DE ADMISS[ÃA]O\s+PIS/PASEP\s*\n([^\n\r]+)", texto, re.I)
    if not m:
        return achados
    linha = m.group(1)
    ev = "linha de cabecalho do extrato FGTS: " + linha
    mdt = _RX_DATA.search(linha)
    if mdt:
        achados.append(_achado("_data_admissao", mdt.group(1), 0.85, ev))
        emp = linha[:mdt.start()].strip(" .:-")
        if len(emp) >= 4:
            achados.append(_achado("_empregador", emp, 0.80, ev))
    mpis = _RX_PIS.search(linha)
    if mpis:
        achados.append(_achado("nit_pis_pasep", mpis.group(1), 0.85, ev))
    return achados


def _linha_apos_frouxo(texto: str, rx: str) -> tuple[str, str] | None:
    """Rotulo em uma linha, valor na seguinte - mas SEM exigir que o rotulo esteja
    sozinho e limpo.

    _linha_apos() ancora com ^rotulo$ e serve para PDF digital (CTPS, FGTS). Numa foto
    o OCR entulha a linha do rotulo com moldura e ruido - '[= 5e DOG] IDENTIDADE |
    ORG, ENISSOR/ UF:' foi o que a CNH real produziu. Aqui basta o rotulo APARECER na
    linha; o valor e' a proxima linha nao vazia.
    """
    linhas = texto.splitlines()
    for i, l in enumerate(linhas):
        if re.search(rx, l, re.I):
            for prox in linhas[i + 1:i + 3]:
                if prox.strip():
                    return prox.strip(), " | ".join(linhas[i:i + 2])[:180]
            return None
    return None


def _nome_da_moldura(linha: str) -> str:
    """Tira o nome de dentro do lixo de moldura do OCR.

    '[ GERMANA RIPARDO DE SOUSA ) [san5a3ra)' -> 'GERMANA RIPARDO DE SOUSA'. Pega a
    primeira sequencia longa de letras: o que vem depois do fecha-parenteses e' campo
    vizinho, nao continuacao do nome.
    """
    m = re.search(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ' ]{4,59}", linha or "")
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


def _extrair_cnh(texto: str) -> list[dict]:
    """CNH fotografada. Layout COLUNAR e fixo - rotulo em cima, valor embaixo.

    Calibrado contra a foto de CNH real recebida pelo bot em 2026-08-19. Os extratores
    genericos deram ZERO nela: '_rotulados' quer 'ROTULO: valor' na mesma linha, e a
    CNH nunca escreve assim.

    O que este extrator NAO tenta: o CPF e o numero de registro. Nessa foto o OCR
    devolveu 's3908311:04' para o CPF - digito de documento lido errado e' pior que
    digito ausente, porque atravessa a planilha com cara de dado bom. Numero fica para
    a IA de visao (usar_ia=true) ou para o humano.
    """
    achados = []

    r = _linha_apos_frouxo(texto, r"NOME\s*E\s*SOBRENOME|N[O0]ME E S[O0]BRE")
    if r:
        # _nome_da_moldura tira o nome do lixo de moldura; _parece_nome confere se o que
        # sobrou E' nome de pessoa. So a primeira nao basta: na foto de CNH do YURI ela
        # devolveu 'E) (1 HABILITACAO 7' - texto da moldura - e isso foi para o dossie
        # como nome do cliente, com 0.80 de confianca (2026-08-19).
        nome = _parece_nome(_nome_da_moldura(r[0]))
        if nome:
            achados.append(_achado("nome_completo_razao_social", nome, 0.80, r[1]))

    r = _linha_apos_frouxo(texto, r"DATA,?\s*LOCAL E UF DE NASC|LOCAL E UF DE NASC")
    if r:
        m = _RX_DATA.search(r[0])
        if m:
            achados.append(_achado("data_de_nascimento", m.group(1), 0.80, r[1]))

    # 'DOC. IDENTIDADE / ORG. EMISSOR / UF' -> '1234567890 sspDs CE'
    r = _linha_apos_frouxo(texto, r"IDENTIDADE.*(EMISSOR|ENISSOR|EMISS)|ORG\W*\s*EMISSOR")
    if r:
        m = re.search(r"(\d{5,12})\s+([A-Za-z]{2,10})[\s/\-]+([A-Za-z]{2})\b", r[0])
        if m:
            achados.append(_achado("rg_inscricao_estadual", m.group(1), 0.70, r[1]))
            achados.append(_achado("orgao_emissor",
                                   "{}-{}".format(m.group(2).upper(), m.group(3).upper()),
                                   0.70, r[1]))

    r = _linha_apos_frouxo(texto, r"^\W*NACIONALIDADE")
    if r:
        m = _RX_NACIONALIDADE.search(r[0])
        if m:
            # A CNH imprime a forma MASCULINA para os dois sexos - a foto de 2026-08-19
            # trazia 'BRASILEIRO' para uma mulher. Vale como nacionalidade; a flexao
            # nas pecas vem de 'sexo', nao daqui.
            achados.append(_achado("nacionalidade", m.group(1).upper(), 0.75, r[1]))

    # FILIACAO traz pai e mae em duas linhas. A ordem e' CONVENCAO, nao garantia - por
    # isso confianca abaixo de 0.60: entra como hipotese a conferir, nunca como certeza.
    # Trocar pai e mae numa peca juridica e' erro que ninguem percebe ate doer.
    linhas = [l.strip() for l in texto.splitlines()]
    for i, l in enumerate(linhas):
        if re.search(r"FILIA[CÇ][AÃ]O", l, re.I):
            nomes = [_nome_da_moldura(x) for x in linhas[i + 1:i + 4] if x.strip()]
            nomes = [n for n in nomes if len(n) >= 8][:2]
            ev = "bloco FILIACAO da CNH (ordem pai/mae presumida - conferir)"
            for campo, valor in zip(("nome_pai", "nome_mae"), nomes):
                achados.append(_achado(campo, valor, 0.55, ev))
            break
    return achados


# Palavras que aparecem no RG e NAO sao nome de pessoa. Sem esta lista o extrator pega
# "REPUBLICA FEDERATIVA DO BRASIL" como nome do titular - e' a linha mais destacada do
# documento e passa em qualquer teste de "parece nome".
# Nome de EMPRESA nao passa no teste de nome de pessoa (sigla curta, '&', numero) e nao
# deve passar: 'nome_completo_razao_social' aceita os dois. Estas marcas dizem qual e' qual.
_RX_EMPRESA = re.compile(
    r"\bLTDA\b|\bME\b|\bEPP\b|\bEIRELI\b|\bS[./ ]?A\b|SOCIEDADE|"
    r"COMERCIO|INDUSTRIA|SERVICOS|CONDOMINIO|ASSOCIACAO|SINDICATO|"
    r"COOPERATIVA|EMPRESA|COMPANHIA|\bCIA\b|EDIF[IÍ]CIO")


# Vocabulario IMPRESSO nos documentos de identidade - nada disso e' nome de pessoa.
# Vale para RG e CNH: o texto da moldura e' o mesmo tipo de armadilha nos dois.
_LIXO_DOC = ("REPUBLICA", "FEDERATIVA", "BRASIL", "SECRETARIA", "SEGURANCA",
             "PUBLICA", "CARTEIRA", "IDENTIDADE", "ESTADO", "INSTITUTO", "GERAL",
             "VALIDA", "TERRITORIO", "NACIONAL", "REGISTRO", "FILIACAO",
             "NATURALIDADE", "EXPEDIDOR", "ASSINATURA", "TITULAR", "POLEGAR",
             "DIREITO", "OBSERVACAO", "DATA", "LOCAL", "ORGAO", "DOC", "LEI",
             "DECRETO", "SSP", "DETRAN",
             # CNH: 'E) (1 HABILITACAO 7' entrou como nome do cliente na foto que o
             # YURI mandou (2026-08-19) - era o texto da moldura do cartao.
             "HABILITA", "MINISTERIO", "INFRAESTRUTURA", "TRANSITO", "DRIVER",
             "LICENSE", "PERMISO", "CONDUCCION", "CATEGORIA", "VALIDADE",
             "EMISSAO", "SOBRENOME", "NACIONALIDADE", "PORTADOR")


# Ligacoes de nome brasileiro: legitimamente curtas, nao contam como ruido.
_LIGACOES_NOME = {"DE", "DA", "DO", "DAS", "DOS", "E"}


def _parece_nome(linha: str) -> str:
    """A linha e' um nome de pessoa? Devolve o nome limpo, ou string vazia.

    A primeira versao aceitou 'EB EO AEE STA TUA OO BRASIL FA' como nome do titular no
    RG real do processo 62 (2026-08-19) - era o OCR de 'REPUBLICA FEDERATIVA DO BRASIL'.
    Ela ia para o dossie com 0.65 de confianca, ganhava de todo mundo e entrava na
    procuracao. Nome errado no lugar do titular e' pior que titular ausente.

    O que denuncia o ruido nao e' o vocabulario - o OCR corrompe as palavras e a lista de
    proibidas erra por pouco ('BRASL' passa por 'BRASIL'). O que denuncia e' a FORMA:
    lixo de OCR vem cheio de tocos de duas letras ('EB', 'EO', 'OO', 'FA'). Nome de
    pessoa so tem palavra curta quando ela e' ligacao (DE, DA, DOS).
    """
    s = re.sub(r"[^A-Za-zÀ-ÿ ]", " ", linha or "")
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) < 7:        # "ANA LUZ" e um nome legitimo e tem 7 caracteres
        return ""
    palavras = s.split()
    if len(palavras) < 2:
        return ""
    up = _up(s)
    # vocabulario impresso, por PREFIXO - aguenta o OCR comendo o fim da palavra
    if any(re.search(r"\b" + x[:5], up) for x in _LIXO_DOC):
        return ""
    # forma: toco de 1-2 letras que nao seja ligacao e' ruido de OCR
    for w in palavras:
        if len(w) <= 2 and _up(w) not in _LIGACOES_NOME:
            return ""
    # e pelo menos duas palavras "de verdade"
    if sum(1 for w in palavras if len(w) >= 3 and _up(w) not in _LIGACOES_NOME) < 2:
        return ""
    return s.upper()


def _extrair_rg(texto: str) -> list[dict]:
    """RG (carteira de identidade). Calibrado nos scans reais 51 e 62 (2026-08-19).

    O RG e' ESTADUAL - o modelo do Ceara nao e' o de Sao Paulo - entao o extrator ancora
    em ROTULO, nunca em posicao. E os rotulos chegam sujos do OCR de fotocopia
    ('nroisTRO GERA..' por 'REGISTRO GERAL'), por isso cada um casa por PEDACO estavel da
    palavra, nao pela palavra inteira.

    O QUE ESTE EXTRATOR NAO TENTA, de proposito:

    - Numero do RG e CPF quando NAO passam no digito verificador. O scan 51 devolveu o
      CPF como '###.####.###-##' (quatro digitos no grupo do meio): forma quase certa,
      valor errado. Documento com numero errado atravessa a planilha com cara de dado bom.
    - RG FOTOGRAFADO. A foto real rendeu 255 caracteres de ruido e nem classificou. Ali
      quem le e' a visao de IA (TIPOS_CARTAO ja forca isso) - regra nao tem o que fazer,
      e fingir que tem seria pior.
    """
    achados = []

    # --- blocos colunares: rotulo numa linha, valor na seguinte ---
    r = _linha_apos_frouxo(texto, r"REGIS?T?RO\s*GERA|RG\s*[:\-]")
    if r:
        m = re.search(r"(\d[\d.\-]{5,14}\d)", r[0])
        if m:
            achados.append(_achado("rg_inscricao_estadual", m.group(1), 0.70, r[1]))

    r = _linha_apos_frouxo(texto, r"DATA\s*(DE\s*)?NASC|NASCIMENTO")
    if r:
        m = _RX_DATA.search(r[0])
        if m:
            achados.append(_achado("data_de_nascimento", m.group(1), 0.75, r[1]))

    r = _linha_apos_frouxo(texto, r"[OQ]RG[AÃ]?[OQ]?\s*EXPED|EXPEDIDOR")
    if r:
        m = re.search(r"([A-Za-z]{2,10})\s*[/\-]\s*([A-Za-z]{2})\b", r[0])
        if m:
            achados.append(_achado("orgao_emissor",
                                   "{}-{}".format(m.group(1).upper(), m.group(2).upper()),
                                   0.70, r[1]))

    # --- CPF: so entra com digito verificador valido ---
    for m in _RX_CPF.finditer(texto):
        if cpf_valido(m.group(1)):
            achados.append(_achado("cpf_cnpj", m.group(1), 0.90, _janela(texto, m)))
            break

    # --- PIS: o RG cearense imprime na tarja ---
    m = re.search(r"PIS\s*[:\-]?\s*(\d[\d.\-]{9,16}\d)", texto, re.I)
    if m:
        achados.append(_achado("nit_pis_pasep", m.group(1), 0.70, _janela(texto, m)))

    # --- bloco de nomes: titular e filiacao ---
    # No RG o titular vem primeiro e a filiacao logo abaixo, SEM rotulo legivel na
    # fotocopia. A ordem e' a unica pista - por isso a filiacao sai com confianca baixa,
    # igual a' da CNH: trocar pai e mae numa peca e' erro que ninguem percebe ate doer.
    nomes = []
    for l in texto.splitlines():
        n = _parece_nome(l)
        if n and n not in nomes:
            nomes.append(n)
        if len(nomes) >= 3:
            break
    if nomes:
        achados.append(_achado("nome_completo_razao_social", nomes[0], 0.65,
                               "primeiro nome legivel do RG (ordem do documento)"))

    # FILIACAO SO COM ROTULO EXPLICITO - nunca por ordem.
    #
    # Duas tentativas por ordem, dois modos de falha diferentes nas duas amostras reais
    # (2026-08-19): no RG 51 funcionou; no RG 62 o pai nao saiu do OCR e a mae foi parar
    # no campo do pai; depois de apertar o filtro de nome, sobrou 'TITA CAIO SORA' - ruido
    # - no campo da mae. Duas amostras, duas falhas: a ordem nao e' pista confiavel aqui.
    #
    # Na CNH a ordem vale porque o bloco FILIACAO sai legivel e delimita os dois nomes.
    # No RG fotocopiado o rotulo nao sobrevive - e sem ele nao ha bloco, so linhas soltas.
    # Filiacao do RG fica com a visao de IA e com o humano.
    r = _linha_apos_frouxo(texto, r"FILIA[CÇ][AÃ]O")
    if r:
        n1 = _parece_nome(r[0])
        if n1:
            ev = "bloco FILIACAO do RG (ordem pai/mae presumida - conferir)"
            achados.append(_achado("nome_pai", n1, 0.50, ev))
    return achados



# Acento nao e' garantido no texto que chega ate' aqui. O portal do INSS emite
# 'AGENCIA' com E circunflexo, mas a extracao de texto do PDF as vezes entrega a
# letra sem acento - e ai o rotulo deixa de casar e o campo emudece. Emudecer em
# silencio e' o pior modo de falha deste extrator: nao gera lixo, nao levanta erro,
# so nao acha, e ninguem percebe ate' alguem procurar (foi o que aconteceu com o CID
# em 2026-08-19). Aceitar as duas formas custa nada.
_ACENTOS = {"a": "aAáÁàÀâÂãÃ", "e": "eEéÉêÊ", "i": "iIíÍ",
            "o": "oOóÓôÔõÕ", "u": "uUúÚ", "c": "cCçÇ"}


def _ac(letra: str) -> str:
    """Classe de caracteres que casa a letra com ou sem acento."""
    return "[" + _ACENTOS[letra.lower()] + "]"


def _extrair_requerimento_inss(texto: str) -> list[dict]:
    """Tela do Portal de Atendimento do INSS - o documento mais RICO e mais BARATO.

    Calibrado nos procedimentos administrativos reais do acervo (2026-08-19). Duas
    diferencas que mudam tudo em relacao aos documentos-cartao:

    1) E' TEXTO DIGITAL gerado por sistema. Nao passa por OCR, entao nao ha' ruido: o
       rotulo vem exato e o valor tambem. Confianca alta e' legitima aqui, ao contrario
       da fotocopia.
    2) Traz o que o RG e a CNH NAO tem - especie de beneficio, DER, CID, tipo de
       incapacidade, categoria de segurado. Sao os campos que definem a tese, nao so a
       qualificacao.

    A linha 'Interessados' e' colunar, no mesmo padrao da CTPS e do TRCT:

        CPF Nome Completo Data Nascimento Nome Completo da Mae
        000.000.000-00 FULANO DE TAL 01/01/1970 MARIA DE TAL

    Quatro campos do cliente numa linha so, e sem custo nenhum.

    Campos de PROCESSO saem com prefixo '_' (interno), como ja fazem '_empregador' e
    '_salario': aparecem na tela e nas pecas, e NAO criam termo novo no vocabulario de
    cliente do NEXTT - decisao de vocabulario e' humana (CLAUDE.md 7).
    """
    achados = []

    # --- linha colunar de Interessados: 4 campos de uma vez ---
    m = re.search(
        r"CPF\s+Nome Completo.{0,60}?\n\s*"
        r"(\d{3}\.?\d{3}\.?\d{3}-?\d{2})\s+"
        r"([A-Za-z" + chr(192) + "-" + chr(255) + " ]{6,80}?)\s+"
        r"(\d{2}/\d{2}/\d{4})\s*"
        r"([A-Za-z" + chr(192) + "-" + chr(255) + " ]{6,80})?",
        texto, re.I)
    if m:
        ev = "linha 'Interessados' do requerimento (tabela do sistema do INSS)"
        conf = 0.95 if cpf_valido(m.group(1)) else 0.60
        achados.append(_achado("cpf_cnpj", m.group(1), conf, ev))
        achados.append(_achado("nome_completo_razao_social", m.group(2).strip(), 0.92, ev))
        achados.append(_achado("data_de_nascimento", m.group(3), 0.92, ev))
        if m.group(4) and m.group(4).strip():
            achados.append(_achado("nome_mae", m.group(4).strip(), 0.90, ev))

    # --- dados do requerimento (campos internos: descrevem o PROCESSO) ---
    for rx, campo, conf in (
            (r"PROTOCOLO DE REQUERIMENTO\s*\n\s*(\d{6,})",
             "_protocolo_inss", 0.90),
            (r"Data de entrada:?\s*(\d{2}/\d{2}/\d{4})",
             "_der", 0.90),
            (r"(Benef" + _ac("i") + "cio [A-Za-z" + chr(192) + "-" + chr(255) + " ]{3,40})",
             "_especie_beneficio", 0.80),
            (r"Tipo de Incapacidade\s*\n\s*([^\n]{3,70})",
             "_tipo_incapacidade", 0.85),
            (r"(AG" + _ac("E") + "NCIA DA PREVID" + _ac("E") + "NCIA SOCIAL[^\n]{0,40})",
             "_agencia_inss", 0.85),
            # CID vem DENTRO da descricao do laudo, no formato '(CID-10;M54.5)' - e
            # nao como 'CID: M54.5'. O regex antigo procurava a segunda forma e nao
            # casava nada (medido no acervo em 2026-08-19). Nao gerava lixo; so nao
            # achava - falha silenciosa, que e' pior de notar.
            (r"CID[\s\-]*10?\s*[;:]\s*([A-Z]\d{2}(?:\.\d)?)",
             "_cid", 0.85),
            # Colunar: ancorado nas continuacoes de rotulo que o acervo usa. Sem isso o
            # padrao casava 'Categoria do Trabalhador Segurado especial' e capturava a
            # LINHA SEGUINTE ('NB 1234567890') como se fosse a categoria.
            (r"Categoria do [Tt]rabalhador\s+(?:na data do afastamento|calculada|informada)\s*\n\s*([^\n]{4,40})",
             "_categoria_segurado", 0.85),
            # A forma inline NAO pode casar a continuacao do proprio rotulo:
            # 'Categoria do trabalhador na data do afastamento' devolvia 'na data do
            # afastamento' como se fosse a categoria, e o dossie via dois valores
            # divergentes para o mesmo campo - conflito inventado por regex guloso.
            (r"Categoria do [Tt]rabalhador\s+(?!na |no |calculad|informad)([A-Za-zÀ-ÿ ]{4,40})",
             "_categoria_segurado", 0.85),
            # NB identifica o processo administrativo e e' o numero que a peticao cita.
            (r"\bNB[\s:]*(\d{9,12})", "_nb", 0.90),
            # O RESULTADO administrativo e' o fato que autoriza a acao judicial.
            (r"Assunto:\s*(Indeferimento|Deferimento|Exig" + _ac("e") + "ncia)",
             "_resultado_administrativo", 0.90),
            (r"Data de In" + _ac("i") + "cio dos Sintomas\s*(\d{2}/\d{2}/\d{4})",
             "_data_inicio_sintomas", 0.85)):
        mm = re.search(rx, texto, re.I)
        if mm:
            achados.append(_achado(campo, mm.group(1).strip(), conf, _janela(texto, mm)))

    # --- NIT/PIS: o requerimento imprime, e ele vale para a planilha de cliente ---
    mm = re.search(r"NIT\s*[:\-]?\s*(\d[\d.\-]{9,16}\d)",
                   texto, re.I)
    if mm:
        achados.append(_achado("nit_pis_pasep", mm.group(1), 0.85, _janela(texto, mm)))
    return achados



def _extrair_cpf(texto: str) -> list[dict]:
    """Comprovante de Situacao Cadastral no CPF - Receita Federal.

    Calibrado no acervo (2026-08-20). Ele e' primo do requerimento do INSS: rotulo
    exato, valor na mesma linha, sem prosa. A diferenca e' que este chega ESCANEADO -
    todas as quatro candidatas do acervo eram scan, nenhuma digital - entao o texto vem
    do OCR e a confianca nao pode ser a mesma do documento gerado por sistema.

    O generico ja tirava nome, nascimento e CPF deste documento antes deste extrator
    existir. O que ele acrescenta e' o que so este documento diz:

      _situacao_cpf        REGULAR / SUSPENSA / PENDENTE DE REGULARIZACAO / CANCELADA
      _data_inscricao_cpf  data da inscricao no cadastro

    A situacao importa por um motivo pratico: CPF que nao esta REGULAR trava beneficio
    no INSS, e isso costuma aparecer tarde - depois do requerimento protocolado. Ler
    aqui e' de graca; descobrir depois custa o prazo.

    Campos de documento saem com prefixo '_' (interno), como '_der' e '_cid': aparecem
    na tela e nas pecas e NAO criam termo novo no vocabulario de cliente do NEXTT -
    decisao de vocabulario e' humana (CLAUDE.md 7).
    """
    achados = []
    ev = "Comprovante de Situacao Cadastral no CPF (Receita Federal)"

    # 'No do CPF:' e' o rotulo proprio do documento - mais forte que um CPF solto no
    # meio do texto, que pode ser o do procurador ou o da testemunha.
    m = re.search(r"N[" + chr(186) + chr(176) + "O]?\s*DO\s*CPF\s*[:.\-]?\s*"
                  r"(\d{3}\.?\s?\d{3}\.?\s?\d{3}\s?-?\s?\d{2})", texto, re.I)
    if m:
        bruto = re.sub(r"\s", "", m.group(1))
        achados.append(_achado("cpf_cnpj", _fmt_cpf(bruto),
                               0.95 if cpf_valido(bruto) else 0.55, ev))

    for rx, campo, conf in (
            (r"\nNome\s*[:.\-]\s*([^\n]{6,80})", "nome_completo_razao_social", 0.90),
            (r"Data\s+de\s+Nascimento\s*[:.\-]\s*(\d{2}/\d{2}/\d{4})",
             "data_de_nascimento", 0.90),
            (r"Situa\w*\s+Cadastral\s*[:.\-]\s*([A-Za-z" + chr(192) + "-" + chr(255) +
             r" ]{5,40})", "_situacao_cpf", 0.90),
            (r"Data\s+da\s+Inscri\w*\s*[:.\-]\s*(\d{2}/\d{2}/\d{4})",
             "_data_inscricao_cpf", 0.85),
    ):
        m = re.search(rx, texto, re.I)
        if m:
            achados.append(_achado(campo, m.group(1).strip(), conf, ev))
    return achados


_ESPECIFICOS = {
    "requerimento_inss": _extrair_requerimento_inss,
    "cpf": _extrair_cpf,
    "rg": _extrair_rg,
    "cnh": _extrair_cnh,
    "trct": _extrair_trct,
    "comprovante_residencia": _extrair_comprovante,
    "ctps": _extrair_ctps,
    "fgts": _extrair_fgts,
}

# Que campos cada tipo de documento tem AUTORIDADE para afirmar. Usado pelo dossie
# para desempatar conflito (RG manda em nome/filiacao; comprovante manda em endereco).
AUTORIDADE = {
    "rg": ("nome_completo_razao_social", "rg_inscricao_estadual", "orgao_emissor",
           "data_de_nascimento", "nome_mae", "nome_pai", "cpf_cnpj"),
    "cnh": ("nome_completo_razao_social", "cpf_cnpj", "data_de_nascimento", "cnh",
            "nome_mae", "nome_pai",
            # a CNH tambem imprime o RG, o orgao emissor e a nacionalidade -
            # o _extrair_cnh ja os le e eles tem que ter permissao de sair
            "rg_inscricao_estadual", "orgao_emissor", "nacionalidade"),
    "cpf": ("cpf_cnpj", "nome_completo_razao_social", "data_de_nascimento",
            "_situacao_cpf", "_data_inscricao_cpf"),
    "comprovante_residencia": ("cep", "uf", "cidade", "bairro", "logradouro", "numero",
                               "complemento"),
    "ctps": ("ctps", "ctps_serie", "nit_pis_pasep", "cpf_cnpj", "_empregador",
             "_cnpj_empregador", "_data_admissao", "_data_demissao", "_salario",
             "profissao", "sexo", "data_de_nascimento", "nacionalidade", "nome_mae",
             "nome_completo_razao_social"),
    "trct": ("_empregador", "_data_admissao", "_data_demissao", "_motivo_rescisao",
             "nit_pis_pasep", "ctps"),
    "fgts": ("_data_admissao", "nit_pis_pasep", "_empregador"),
    "contracheque": ("_empregador", "profissao"),
    "certidao": ("estado_civil", "nome_completo_razao_social"),
    # A procuracao/contrato/declaracao do escritorio carregam a QUALIFICACAO inteira -
    # e' o unico documento que afirma estado civil, profissao e endereco de uma vez.
    "procuracao": ("nome_completo_razao_social", "nacionalidade", "estado_civil",
                   "profissao", "rg_inscricao_estadual", "orgao_emissor", "cpf_cnpj",
                   "logradouro", "numero", "bairro", "cidade", "uf", "cep"),
    "contrato_honorarios": ("nome_completo_razao_social", "nacionalidade", "estado_civil",
                            "profissao", "rg_inscricao_estadual", "orgao_emissor",
                            "cpf_cnpj", "logradouro", "numero", "bairro", "cidade",
                            "uf", "cep"),
    "declaracao": ("nome_completo_razao_social", "estado_civil", "profissao",
                   "rg_inscricao_estadual", "cpf_cnpj"),
    # O requerimento e' texto de sistema, sem OCR: tem palavra sobre a
    # qualificacao inteira do cliente, e e' a UNICA fonte dos campos de processo.
    "requerimento_inss": ("nome_completo_razao_social", "cpf_cnpj",
                          "data_de_nascimento", "nome_mae", "nit_pis_pasep",
                          "profissao"),
    "ficha_atendimento": ("telefone_1", "email", "profissao", "estado_civil",
                          "nome_completo_razao_social", "rg_inscricao_estadual",
                          "logradouro", "numero", "bairro", "cidade", "uf", "cep"),
}


def extrair_achados(nome_arquivo: str, texto: str, tipo: str | None = None) -> dict:
    """Porta unica: classifica (se preciso) e devolve os achados daquele documento."""
    cls = {"tipo": tipo, "confianca": 1.0, "por": "informado"} if tipo else \
        classificar(nome_arquivo, texto)
    achados: list[dict] = []
    a_nome = cpf_do_nome_arquivo(nome_arquivo)
    if a_nome:
        achados.append(a_nome)
    if texto and texto.strip():
        achados += _extrair_rotulados(texto)
        achados += _extrair_universais(texto)
        # A qualificacao em prosa roda em QUALQUER documento: ela se ancora no proprio
        # padrao da frase, nao no tipo. Peticao, contrato e declaracao trazem a mesma -
        # e as vezes o arquivo esta classificado como 'outro'.
        achados += _extrair_qualificacao_prosa(texto)
        fn = _ESPECIFICOS.get(cls["tipo"])
        if fn:
            achados += fn(texto)
    # PORTAO UNICO de plausibilidade: vale para TODOS os extratores, nao so para os
    # rotulados. Foi o OCR do TRCT real que mostrou a necessidade - os extratores
    # especificos devolviam '_data_admissao = "Data do Aviso Previo"', ou seja, o
    # proprio rotulo no lugar do valor. Forma errada nao chega na tela.
    for a in achados:
        a["valor"] = _limpar(a["campo"], a["valor"])
    achados = [a for a in achados if a["valor"] and _plausivel(a["campo"], a["valor"])]

    # Campo que o documento FISICAMENTE nao tem.
    #
    # Numa CNH real (2026-08-19) o '_extrair_universais' viu 8 digitos seguidos e chamou
    # de CEP, e viu duas maiusculas e chamou de UF='ES' - numa carteira do Ceara, que nao
    # imprime endereco nenhum. Os dois entraram no dossie e um foi para a resposta do chat.
    #
    # A primeira tentativa foi filtrar por AUTORIDADE, e foi ERRADA: aquela tabela diz
    # sobre que campos o tipo tem a PALAVRA FINAL num conflito, nao que campos ele pode
    # produzir. Usada como filtro, derrubou 8 campos legitimos do TRCT e o PIS do RG
    # cearense (medido na mesma hora). Aqui a proibicao e' especifica e verificavel:
    # documento-cartao nao tem endereco. Ponto.
    if cls["tipo"] in TIPOS_SEM_ENDERECO:
        achados = [a for a in achados if a["campo"] not in CAMPOS_ENDERECO]
    # carimba a origem em cada achado (evidencia de CLAUDE.md 6 = arquivo + trecho)
    for a in achados:
        a["doc"] = nome_arquivo
        a["tipo_doc"] = cls["tipo"]
    return {"classificacao": cls, "achados": achados}

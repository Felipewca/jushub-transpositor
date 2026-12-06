"""backend/pecas.py - pecas de autuacao (.docx/.pdf) a partir do dossie (ETD estagio 6).

DOIS CAMINHOS, porque a autuacao tem dois momentos:
  ANTES do NEXTT (aqui): procuracao, contrato de honorarios e declaracao de
      hipossuficiencia. O cliente esta na frente do advogado e precisa ASSINAR - nao da'
      para esperar o import. Modelo .docx local + merge de placeholders.
  DEPOIS do NEXTT (criacao_pasta.py -> core/nextt_peca.py): a peca de Atendimento
      Processual, que exige idProcesso e carimba autoria pelo usuario autenticado.

MODELO: qualquer .docx com placeholders {{campo}}. O escritorio ja tem o dele - o
'PCP TRAB-CIVEL.docx' que acompanha os processos (procuracao + contrato + declaracao no
mesmo arquivo). criar_modelo() converte um PCP ja preenchido em modelo em branco,
trocando os dados do cliente por placeholders e REPORTANDO o que sobrou - assim ninguem
publica um modelo com PII de cliente antigo dentro por engano.

MERGE E FORMATACAO: o Word quebra um texto em varios 'runs' (um {{nome}} pode estar
partido em 3 pedacos). Por isso a substituicao e' feita no paragrafo inteiro, e nao run
a run - senao o placeholder simplesmente nao e' encontrado.

PDF: reusa core/doc_to_pdf.py do LEXIS (Word COM -> LibreOffice, com timeout). Se nenhum
motor existir, entrega o .docx e diz que o PDF ficou pendente (P3) - nunca falha a peca
por causa da conversao.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

import config

MODELOS_DIR = config.ROOT / "modelos"
LEXIS_ROOT = config.ROOT.parent.parent.parent

_MESES = ("janeiro fevereiro marco abril maio junho julho agosto setembro outubro "
          "novembro dezembro").split()
_MESES_ACENTO = {"marco": "março"}

# Placeholder -> como o valor e' montado. Documentado aqui porque e' o contrato com
# quem edita o modelo no Word.
PLACEHOLDERS = {
    "qualificacao": "bloco completo: NOME, nacionalidade, estado civil, profissao, RG, CPF, endereco",
    "nome": "nome completo do cliente",
    "cpf": "CPF formatado",
    "rg": "numero do RG",
    "orgao_emissor": "orgao emissor do RG",
    "nacionalidade": "nacionalidade",
    "estado_civil": "estado civil",
    "profissao": "profissao",
    "endereco": "logradouro, numero, bairro, cidade/UF",
    "logradouro": "logradouro",
    "numero": "numero",
    "bairro": "bairro",
    "cidade": "cidade",
    "uf": "UF",
    "cep": "CEP",
    "data_extenso": "CIDADE/UF, DD de mes de AAAA.",
    "empregador": "razao social da parte adversa",
    "cnpj_empregador": "CNPJ da parte adversa",
    "admissao": "data de admissao",
    "demissao": "data de demissao",
    "salario": "ultimo salario",
    "honorarios_percentual": "percentual de honorarios contratuais",
}


def _v(campos: dict, nome: str) -> str:
    return str((campos.get(nome) or {}).get("valor") or "").strip()


def data_extenso(cidade: str = "", uf: str = "", quando: date | None = None) -> str:
    d = quando or date.today()
    mes = _MESES[d.month - 1]
    mes = _MESES_ACENTO.get(mes, mes)
    local = "{}/{}".format((cidade or "FORTALEZA").upper(), (uf or "CE").upper())
    return "{}, {} de {} de {}.".format(local, d.day, mes, d.year)


def _prosa(campo: str, valor: str, sexo: str) -> str:
    """Grafia de CADASTRO -> grafia de PECA.

    O cadastro do NEXTT guarda 'CASADO(A)' / 'SOLTEIRO(A)' (medido nos 1.846 clientes
    ja importados) - correto para a planilha, ruim para o texto: 'brasileira, casado(a),
    zeladora'. Na peca o genero e' resolvido pelo campo sexo, que o dossie ja tem.
    """
    v = (valor or "").strip()
    if not v:
        return ""
    if campo in ("estado_civil", "nacionalidade"):
        s = (sexo or "").upper()
        if not s.startswith(("M", "F")):
            # Sexo desconhecido: NAO inventar genero. Mantem o que o valor ja diz -
            # inclusive o 'casado(a)', que e' exatamente como o escritorio escreve
            # quando nao sabe. (Sem esta guarda, 'BRASILEIRA' virava 'brasileiro'.)
            return v.lower()
        fem = s.startswith("F")
        base = re.sub(r"\(A\)$", "", v.upper()).strip()
        if base.endswith("A") and not fem:
            base = base[:-1] + "O"
        elif base.endswith("O") and fem:
            base = base[:-1] + "A"
        return base.lower()
    return v.lower()


def qualificacao(campos: dict) -> str:
    """Monta a frase de qualificacao no MESMO formato que o escritorio ja usa
    (o mesmo que extracao._extrair_qualificacao_prosa sabe ler de volta)."""
    sexo = _v(campos, "sexo")
    partes = [_v(campos, "nome_completo_razao_social")]
    for c in ("nacionalidade", "estado_civil", "profissao"):
        v = _prosa(c, _v(campos, c), sexo)
        if v:
            partes.append(v)
    doc = []
    rg = _v(campos, "rg_inscricao_estadual")
    if rg:
        doc.append("RG: {} {}".format(rg, _v(campos, "orgao_emissor")).strip())
    cpf = _v(campos, "cpf_cnpj")
    if cpf:
        doc.append("CPF: {}".format(cpf))
    frase = ", ".join([p for p in partes if p] + doc)
    end = endereco(campos)
    if end:
        frase += ", residente e domiciliado(a) no(a) {}".format(end)
    cep = _v(campos, "cep")
    if cep:
        frase += ", CEP: {}".format(cep)
    return frase + "."


def endereco(campos: dict) -> str:
    partes = [_v(campos, "logradouro"), _v(campos, "numero"), _v(campos, "bairro")]
    cid, uf = _v(campos, "cidade"), _v(campos, "uf")
    if cid:
        partes.append("{}/{}".format(cid, uf) if uf else cid)
    return ", ".join([p for p in partes if p])


def valores_dos_placeholders(campos: dict, extra: dict | None = None) -> dict:
    v = {
        "qualificacao": qualificacao(campos),
        "nome": _v(campos, "nome_completo_razao_social"),
        "cpf": _v(campos, "cpf_cnpj"),
        "rg": _v(campos, "rg_inscricao_estadual"),
        "orgao_emissor": _v(campos, "orgao_emissor"),
        # grafia de PECA (minuscula, genero resolvido) - a de CADASTRO vai no xlsx
        "nacionalidade": _prosa("nacionalidade", _v(campos, "nacionalidade"),
                                _v(campos, "sexo")),
        "estado_civil": _prosa("estado_civil", _v(campos, "estado_civil"),
                               _v(campos, "sexo")),
        "profissao": _prosa("profissao", _v(campos, "profissao"), _v(campos, "sexo")),
        "endereco": endereco(campos),
        "logradouro": _v(campos, "logradouro"),
        "numero": _v(campos, "numero"),
        "bairro": _v(campos, "bairro"),
        "cidade": _v(campos, "cidade"),
        "uf": _v(campos, "uf"),
        "cep": _v(campos, "cep"),
        "data_extenso": data_extenso(_v(campos, "cidade"), _v(campos, "uf")),
        "empregador": _v(campos, "_empregador"),
        "cnpj_empregador": _v(campos, "_cnpj_empregador"),
        "admissao": _v(campos, "_data_admissao"),
        "demissao": _v(campos, "_data_demissao"),
        "salario": _v(campos, "_salario"),
        "honorarios_percentual": "",
    }
    v.update(extra or {})
    return v


# ---- merge ---------------------------------------------------------------
_RX_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_]+)\s*\}\}")


def _subst_paragrafo(par, valores: dict) -> int:
    """Substitui placeholders no paragrafo INTEIRO (o Word parte o texto em runs).

    Escreve tudo no primeiro run e esvazia os demais: preserva o estilo do paragrafo e
    a formatacao do primeiro trecho. Formatacao mista dentro do paragrafo (uma palavra
    em negrito no meio) e' perdida - por isso o modelo deve manter cada placeholder
    dentro de um paragrafo de formatacao homogenea.
    """
    texto = "".join(r.text for r in par.runs)
    if not texto or "{{" not in texto:
        return 0
    novo, n = _RX_PLACEHOLDER.subn(
        lambda m: str(valores.get(m.group(1), m.group(0))), texto)
    if n and par.runs:
        par.runs[0].text = novo
        for r in par.runs[1:]:
            r.text = ""
    return n


def gerar(modelo: str, campos: dict, saida: str, extra: dict | None = None) -> dict:
    """Preenche o modelo com o dossie. Devolve {ok, saida, substituicoes, nao_resolvidos}."""
    import docx
    d = docx.Document(modelo)
    valores = valores_dos_placeholders(campos, extra)
    n = 0
    for par in d.paragraphs:
        n += _subst_paragrafo(par, valores)
    for tb in d.tables:
        for row in tb.rows:
            for cel in row.cells:
                for par in cel.paragraphs:
                    n += _subst_paragrafo(par, valores)
    for sec in d.sections:                       # cabecalho/rodape tambem
        for cont in (sec.header, sec.footer):
            for par in cont.paragraphs:
                n += _subst_paragrafo(par, valores)

    # placeholder que sobrou = campo que o dossie nao tinha. Reportar, nao esconder.
    restantes = sorted(set(_RX_PLACEHOLDER.findall(
        "\n".join(p.text for p in d.paragraphs))))
    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    d.save(saida)
    return {"ok": True, "saida": saida, "substituicoes": n,
            "nao_resolvidos": restantes,
            "vazios": sorted(k for k, val in valores.items() if not val)}


def converter_pdf(caminho_docx: str) -> dict:
    """Reusa core/doc_to_pdf.py do LEXIS. Sem motor -> {ok:False} e o .docx continua valendo."""
    try:
        # APPEND (ver nota em extracao_ia._cred): a raiz do LEXIS tem 'app/' como pacote
        # regular e colidiria com o modulo 'app' deste servidor.
        if str(LEXIS_ROOT) not in sys.path:
            sys.path.append(str(LEXIS_ROOT))
        from core import doc_to_pdf
    except Exception as e:
        return {"ok": False, "pdf": "", "erro": "core/doc_to_pdf indisponivel: {}".format(e)}
    try:
        destino = str(Path(caminho_docx).with_suffix(".pdf"))
        res = doc_to_pdf.converter(caminho_docx, destino)
        if isinstance(res, dict):
            ok = bool(res.get("ok"))
            return {"ok": ok, "pdf": res.get("pdf") or (destino if ok else ""),
                    "erro": res.get("erro", "")}
        return {"ok": bool(res), "pdf": destino if res else "", "erro": ""}
    except Exception as e:
        return {"ok": False, "pdf": "", "erro": str(e)}


def contar_modelos() -> int:
    """Contagem BARATA (so lista arquivo). listar_modelos() abre cada .docx para
    descobrir os placeholders - caro demais para o /api/status, que roda a cada
    carregamento de tela."""
    MODELOS_DIR.mkdir(parents=True, exist_ok=True)
    return sum(1 for p in MODELOS_DIR.glob("*.docx") if not p.name.startswith("~$"))


def listar_modelos() -> list[dict]:
    """Modelos disponiveis em modelos/ + quais placeholders cada um usa."""
    MODELOS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(MODELOS_DIR.glob("*.docx")):
        if p.name.startswith("~$"):
            continue
        usados = []
        try:
            import docx
            d = docx.Document(str(p))
            texto = "\n".join(x.text for x in d.paragraphs)
            usados = sorted(set(_RX_PLACEHOLDER.findall(texto)))
        except Exception:
            pass
        out.append({"arquivo": p.name, "caminho": str(p),
                    "placeholders": usados,
                    "desconhecidos": [u for u in usados if u not in PLACEHOLDERS]})
    return out


# ---- transformar um documento REAL em modelo -----------------------------
# Valores que so podem ser do cliente (trocaveis em qualquer lugar do documento) vs
# valores que OUTRAS pessoas do mesmo documento tambem tem (advogado, sindicato) e que
# so podem ser trocados dentro do bloco do cliente.
IDENTIFICADORES = {"qualificacao", "nome", "cpf", "rg", "cep", "endereco",
                   "logradouro", "numero", "bairro", "empregador", "cnpj_empregador",
                   "admissao", "demissao", "salario"}
GENERICOS = {"nacionalidade", "estado_civil", "profissao", "cidade", "uf",
             "orgao_emissor", "data_extenso", "honorarios_percentual"}
_RX_ANCORA_CLIENTE = re.compile(
    r"\b(OUTORGANTE|CONTRATANTE|DECLARANTE|RECLAMANTE|Eu,)\b", re.I)
_RX_LINHA_DATA = re.compile(
    r"[A-Za-zÀ-ÿ\s]{3,40}/[A-Z]{2},\s*\d{1,2}\s+de\s+[A-Za-zç]+\s+de\s+\d{4}\.?")


def _chave(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip().upper()


def criar_modelo(origem_docx: str, campos: dict, saida: str) -> dict:
    """Pega um .docx JA PREENCHIDO e devolve o modelo em branco correspondente.

    Troca cada valor do dossie pelo seu placeholder e depois VARRE o resultado atras de
    residuo (CPF, RG, e-mail, telefone, ou o proprio nome do cliente). O residuo vai no
    retorno: sem isso, um modelo com PII de cliente antigo circularia como se fosse
    limpo. Quem confere e' o humano - a funcao so entrega a evidencia.
    """
    import docx
    d = docx.Document(origem_docx)
    valores = valores_dos_placeholders(campos)
    # do mais longo pro mais curto: 'Rua X, 123, Bairro' antes de 'Rua X'.
    # Minimo 3 caracteres para alcancar 'SSP' (orgao emissor) - seguro porque valor
    # curto e' sempre generico, e generico so e' trocado dentro do bloco do cliente.
    pares = sorted(((v, k) for k, v in valores.items() if v and len(str(v)) >= 3),
                   key=lambda x: len(x[0]), reverse=True)

    # A comparacao NAO pode ser literal: o dossie normaliza para caixa alta
    # ('RUA DOUGLAS MARSHALL') e o documento tem 'Rua Douglas Marshall'. Na primeira
    # versao isso deixou endereco, CEP, profissao e estado civil INTACTOS no modelo -
    # e a varredura ainda assim disse 'limpo'. Case-insensitive + espaco flexivel.
    def _rx_valor(valor: str) -> re.Pattern:
        v = str(valor)
        digitos = re.sub(r"\D", "", v)
        # Valor NUMERICO (CEP, CPF, RG): o dossie normaliza a pontuacao e o documento
        # usa a dele - '60181-360' no dossie vs '60.181-360' no arquivo. Comparar por
        # DIGITO, com separador opcional entre eles, e' o unico jeito de casar os dois.
        if len(digitos) >= 5 and len(digitos) >= len(re.sub(r"[\s\W_]", "", v)) * 0.8:
            corpo = r"[\.\-/\s]*".join(digitos)
            return re.compile(r"(?<!\d)" + corpo + r"(?!\d)")
        return re.compile(r"\s+".join(re.escape(p) for p in v.split()), re.IGNORECASE)

    pares_rx = [(_rx_valor(v), v, k) for v, k in pares]
    trocas = {}

    def _troca(txt: str, chaves: set) -> str:
        for rx, _valor, chave in pares_rx:
            if chave not in chaves:
                continue
            txt, n = rx.subn("{{" + chave + "}}", txt)
            if n:
                trocas[chave] = trocas.get(chave, 0) + n
        return txt

    for par in list(d.paragraphs) + [p for tb in d.tables for row in tb.rows
                                     for cel in row.cells for p in cel.paragraphs]:
        texto = "".join(r.text for r in par.runs)
        if not texto.strip():
            continue
        # 1a passada: so o que IDENTIFICA o cliente. Pode trocar no documento inteiro.
        novo = _troca(texto, IDENTIFICADORES)
        # 2a passada: valores GENERICOS ('brasileiro', 'casado', 'porteiro', 'Fortaleza')
        # so dentro do bloco do cliente. Sem esta trava, a qualificacao do ADVOGADO no
        # paragrafo OUTORGADOS virava '{{nacionalidade}}' e todo cliente novo passaria a
        # ditar a nacionalidade do advogado na peca (visto no PCP real, 2026-08-18).
        if "{{nome}}" in novo or "{{cpf}}" in novo or _RX_ANCORA_CLIENTE.search(novo):
            novo = _troca(novo, GENERICOS)
        # A linha de data e' trocada por PADRAO, nao por valor: a data do documento
        # original ('FORTALEZA/CE, 08 de junho de 2026.') nunca vai bater com a de hoje.
        if _RX_LINHA_DATA.fullmatch(novo.strip()):
            novo = "{{data_extenso}}"
            trocas["data_extenso"] = trocas.get("data_extenso", 0) + 1
        if novo != texto and par.runs:
            par.runs[0].text = novo
            for r in par.runs[1:]:
                r.text = ""

    Path(saida).parent.mkdir(parents=True, exist_ok=True)
    d.save(saida)

    # Varredura de residuo no arquivo JA salvo - o que sobrou DE VERDADE.
    # Duas passadas, porque uma so ja falhou: (1) padroes de PII, com o CEP aceitando
    # o ponto ('60.181-360' passou batido pela primeira versao do regex); (2) todo
    # valor do proprio dossie, comparado sem acento e sem caixa - se o modelo ainda
    # contem qualquer dado do cliente de origem, ele nao pode ser publicado.
    d2 = docx.Document(saida)
    corpo = "\n".join(p.text for p in d2.paragraphs)
    corpo += "\n" + "\n".join(p.text for tb in d2.tables for row in tb.rows
                              for cel in row.cells for p in cel.paragraphs)
    corpo_cmp = _chave(corpo)
    residuos, vistos = [], set()

    def _add(tipo, trecho):
        k = (tipo, str(trecho)[:60])
        if k not in vistos:
            vistos.add(k)
            residuos.append({"tipo": tipo, "trecho": str(trecho)[:60]})

    # (?<!\d)/(?!\d): sem as ancoras, o codigo do sindicato ('000.000.000.00000-0')
    # casava como se fosse um CPF residual e poluia o relatorio com alarme falso.
    for rx, rotulo in ((r"(?<![\d.])\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?![\d.])", "CPF"),
                       (r"(?<![\d.])\d{2}\.?\d{3}-?\d{3}(?!\d)", "CEP"),
                       (r"[\w\.\-]+@[\w\-]+\.\w{2,}", "e-mail"),
                       (r"(?<!\d)\(?\d{2}\)?\s?9?\d{4}[-\s]?\d{4}(?!\d)", "telefone")):
        for m in re.finditer(rx, corpo):
            _add(rotulo, m.group(0))
    for chave_val, valor in valores.items():
        # 'uf', 'cidade' e afins sao curtos/genericos demais para servir de sonda
        if not valor or len(str(valor)) < 6 or chave_val in ("data_extenso",):
            continue
        if _chave(valor) in corpo_cmp:
            _add("valor do dossie ({})".format(chave_val), valor)
    return {"ok": True, "saida": saida, "trocas": trocas,
            "residuos": residuos, "limpo": not residuos}

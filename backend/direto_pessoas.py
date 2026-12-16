# -*- coding: utf-8 -*-
"""backend/direto_pessoas.py - "Gravar direto" de UM cliente ou parte adversa no NEXTT de destino, sem planilha.

ENTRADA : uma linha de `clientes` ou `partes_adversas` da sessao (colunas do mapper.COLS_CLIENTES) + o destino
PROCESSO: (1) planejar: descobre ao vivo se a pessoa ja esta no destino (CPF/CNPJ, ou o nome quando nao ha documento) e
          traduz cada coluna para o campo do NEXTT. (2) a pessoa ve o plano e confirma. (3) POST (cadastrar) ou PUT com o
          cadastro INTEIRO (completar). (4) reler no destino e comparar campo a campo, e o resto com o que estava antes
SAIDA   : plano {acao, campos, bloqueios, avisos, confirmar, assinatura} e resultado {desfecho, id, conferencia}
TELEMETRIA: a conferencia diz, por campo, o que foi enviado e o que ficou, e acusa o que mudou sem ter sido pedido
FALLBACK (P3): busca que falha bloqueia com "nao consegui olhar", nunca vira "nao existe"; envio sem resposta = 'incerto'
IDEMPOTENTE: planejar so le. A linha gravada ou em envio nao sai de novo (lotes.py); o NEXTT recusa CPF/CNPJ repetido;
          o PUT repetido leva o mesmo valor.

Medido no apresentacao em 16/12/2026: o PUT /api/Pessoa e' de substituicao. Sem `senhaGov` ele APAGA a senha do gov.br
e sem `anexos` ele DESLIGA os anexos, respondendo "Pessoa atualizada com sucesso". Por isso `corpo_de_edicao` parte do
cadastro lido agora, com anexos e pessoas vinculadas, e recusa se qualquer peca nao vier. A senha so' passa por dentro:
nao entra em plano, conferencia, mensagem nem log.
"""
from __future__ import annotations

import hashlib
import html
import json
import re

import direto
import vinculo
from direto import _sem_acento, _txt, data_iso
from pessoas_destino import _n, _partes_do_destino

TIPOS = {
    "clientes": {"id": 1, "flag": "cliente", "um": "cliente", "outro": "partes_adversas"},
    "partes_adversas": {"id": 2, "flag": "parteAdversa", "um": "parte adversa", "outro": "clientes"},
}
NOMES_DE_TIPO = {1: "cliente", 2: "parte adversa", 3: "colaborador", 4: "advogado", 5: "advogado de parte adversa"}

ROTULOS = {
    "razaoSocial": "Nome / razão social", "tipoPessoa": "Tipo de pessoa", "cpf": "CPF", "cnpj": "CNPJ",
    "nomeFantasia": "Apelido / nome fantasia", "rg": "RG", "inscricaoEstadual": "Inscrição estadual",
    "orgaoEmissor": "Órgão emissor", "dataNascimento": "Data de nascimento", "dataObito": "Data de óbito",
    "estadoCivil": "Estado civil", "nacionalidade": "Nacionalidade", "profissao": "Profissão", "sexo": "Sexo",
    "ctps": "CTPS", "ctpsSerie": "Série da CTPS", "nitPisPasep": "NIT/PIS/PASEP", "tituloNumero": "Título de eleitor",
    "tituloZona": "Zona eleitoral", "tituloSessao": "Seção eleitoral", "cnh": "CNH", "passaporte": "Passaporte",
    "certidaoReservista": "Reservista", "nomePai": "Nome do pai", "nomeMae": "Nome da mãe", "observacoes": "Observações",
    "telefone1": "Telefone 1", "nomeContato1": "Contato do telefone 1", "isWhatsapp1": "Telefone 1 é WhatsApp",
    "telefone2": "Telefone 2", "nomeContato2": "Contato do telefone 2", "isWhatsapp2": "Telefone 2 é WhatsApp",
    "telefone3": "Telefone 3", "nomeContato3": "Contato do telefone 3", "isWhatsapp3": "Telefone 3 é WhatsApp",
    "email": "E-mail", "cep": "CEP", "idCidade": "Cidade", "bairro": "Bairro", "rua": "Logradouro", "numero": "Número",
    "complemento": "Complemento",
}
# coluna da linha -> campo do NEXTT, para o que vai como texto
TEXTOS = (
    ("apelido_nome_fantasia", "nomeFantasia"), ("orgao_emissor", "orgaoEmissor"), ("nacionalidade", "nacionalidade"),
    ("profissao", "profissao"), ("ctps", "ctps"), ("ctps_serie", "ctpsSerie"), ("nit_pis_pasep", "nitPisPasep"),
    ("titulo_numero", "tituloNumero"), ("titulo_zona", "tituloZona"), ("titulo_sessao", "tituloSessao"), ("cnh", "cnh"),
    ("passaporte", "passaporte"), ("reservista", "certidaoReservista"), ("nome_pai", "nomePai"), ("nome_mae", "nomeMae"),
    ("nome_telefone_1", "nomeContato1"), ("nome_telefone_2", "nomeContato2"), ("nome_telefone_3", "nomeContato3"),
    ("bairro", "bairro"), ("logradouro", "rua"), ("numero", "numero"), ("complemento", "complemento"),
)
SO_DE_PESSOA_FISICA = {"orgaoEmissor", "dataNascimento", "dataObito", "estadoCivil", "profissao", "sexo", "ctps",
                       "ctpsSerie", "nitPisPasep", "tituloNumero", "tituloZona", "tituloSessao", "cnh", "passaporte",
                       "certidaoReservista", "nomePai", "nomeMae"}
DATAS = (("data_de_nascimento", "dataNascimento"), ("data_de_obito", "dataObito"))
ESTADO_CIVIL = {"SOLTEIRO": "SOLTEIRO(A)", "CASADO": "CASADO(A)", "DIVORCIADO": "DIVORCIADO(A)", "SEPARADO": "SEPARADO(A)",
                "VIUVO": "VIUVO(A)", "UNIAO ESTAVEL": "UNIÃO ESTÁVEL"}
TIPOS_DE_PESSOA = {"FISICA": "FISICA", "PESSOA FISICA": "FISICA",
                   "JURIDICA": "JURIDICA_DIREITO_PRIVADO", "PESSOA JURIDICA": "JURIDICA_DIREITO_PRIVADO",
                   "JURIDICA_DIREITO_PRIVADO": "JURIDICA_DIREITO_PRIVADO", "JURIDICA DE DIREITO PRIVADO": "JURIDICA_DIREITO_PRIVADO",
                   "JURIDICA_DIREITO_PUBLICO": "JURIDICA_DIREITO_PUBLICO", "JURIDICA DE DIREITO PUBLICO": "JURIDICA_DIREITO_PUBLICO",
                   "ENTE_DESPERSONIFICADO": "ENTE_DESPERSONIFICADO", "ENTE DESPERSONIFICADO": "ENTE_DESPERSONIFICADO"}
NOME_DO_TIPO_DE_PESSOA = {"FISICA": "Física", "JURIDICA_DIREITO_PRIVADO": "Jurídica de direito privado",
                          "JURIDICA_DIREITO_PUBLICO": "Jurídica de direito público", "ENTE_DESPERSONIFICADO": "Ente despersonificado"}

# os campos que o formulario de Pessoa do NEXTT manda de volta num PUT (lidos do proprio formulario dele)
CAMPOS_DO_PUT = (
    "bairro", "cei", "cep", "certidaoReservista", "cnh", "cnpj", "complemento", "cpf", "ctps", "ctpsSerie", "dataNascimento",
    "dataObito", "email", "emancipado", "estrangeiro", "estadoCivil", "estadoCivilDesconhecido", "facebook", "idAdvogado",
    "idCidade", "idClienteQualificacao", "idColaborador", "idColaboradorCargo", "idPerfilAcessoPessoa", "idSetor", "idUnidade",
    "idsEtiquetas", "idsGruposPessoas", "inscricaoEstadual", "inscricaoMunicipal", "instagram", "linkedin", "tiktok", "login",
    "maiorIncapaz", "matriculaFuncional", "nacionalidade", "nitPisPasep", "nomeContato1", "nomeContato2", "nomeContato3",
    "nomeFantasia", "nomeMae", "nomePai", "numero", "oab", "observacoes", "orgaoEmissor", "participacaoProcesso", "passaporte",
    "permitirAcessarProcessosGrupoPessoa", "profissao", "razaoSocial", "rg", "rua", "senhaGov", "sexo", "telefone1", "telefone2",
    "telefone3", "tipoParticipacaoProcesso", "tipoPessoa", "tipoEndereco", "tituloNumero", "tituloSessao", "tituloZona",
    "isWhatsapp1", "isWhatsapp2", "isWhatsapp3",
)
# o que se oferece para completar ou trocar num cadastro que JA existe. Tipo de pessoa fica de fora.
EDITAVEIS_NO_EXISTENTE = tuple(k for k in ROTULOS if k != "tipoPessoa")
# campo -> o campo que da sentido a ele. Se o principal ia SUBSTITUIR o de la, o dependente nao vem marcado: senao o numero
# de uma rua grudaria noutra, e o contato de um telefone noutro.
ANCORA = {"numero": "rua", "complemento": "rua", "bairro": "rua", "cep": "rua", "idCidade": "rua",
          **{p + n: "telefone" + n for n in "123" for p in ("nomeContato", "isWhatsapp")}}
TELEFONE_GRATIS = re.compile(r"\s*0[3589]00[\s.-]*\d{2,4}[\s.-]*\d{3,4}\s*")     # 0800, 0300: o zero faz parte do numero
TELEFONE = re.compile(r"\s*(?:\+?55[\s.-]*)?(?:\(?0?\d{2}\)?[\s.-]*)?(?:9[\s.-]?)?\d{4}[\s.-]*\d{4}\s*")


# ---------------------------------------------------------------- o NEXTT de destino
class Destino(direto.Destino):
    """As leituras e escritas de pessoa. Os testes trocam por um falso."""

    def _objeto(self, metodo: str, caminho: str, **kw):
        r = self.cli._req(metodo, caminho.format(s=self.cli.slug), **kw)
        if not isinstance(r, dict) or r.get("success") is False or "object" not in r:
            raise RuntimeError("resposta inesperada de %s" % caminho.split("/{s}")[0])
        return r["object"]

    def documento(self, doc: str) -> dict:
        """{valido, existe, id, nome} do CPF/CNPJ no destino."""
        o = self._objeto("POST", "/api/Pessoa/ValidarDocumento/{s}", json={"documentoPessoa": doc, "idPessoa": 0})
        if not isinstance(o, dict) or "valido" not in o or "existe" not in o:
            raise RuntimeError("resposta inesperada de ValidarDocumento")
        return {"valido": bool(o["valido"]), "existe": bool(o["existe"]), "id": o.get("idPessoaExistente"),
                "nome": _txt(o.get("nomePessoaExistente"))}

    def ufs(self) -> list[dict]:
        return self._objeto("GET", "/api/Estados/Select2/{s}") or []

    def cidades(self, cod_uf) -> list[dict]:
        return self._objeto("GET", "/api/Cidade/Select/{s}/%d" % int(cod_uf)) or []

    def ler(self, pid) -> dict:
        """O cadastro inteiro: {item, anexos, vinculadas}. Levanta se qualquer das tres leituras nao vier."""
        item = self._objeto("GET", "/api/Pessoa/Item/{s}/%d" % int(pid))
        anexos = self._objeto("GET", "/api/PessoaAnexo/{s}/%d" % int(pid))
        vinc = self._objeto("GET", "/api/PessoaVinculada/List/{s}/%d" % int(pid))
        if not isinstance(item, dict) or str(item.get("id")) != str(pid):
            raise RuntimeError("o NEXTT não devolveu o cadastro %s" % pid)
        if not isinstance(anexos, list) or not isinstance(vinc, list):
            raise RuntimeError("o NEXTT não devolveu os anexos ou as pessoas vinculadas do cadastro %s" % pid)
        return {"item": item, "anexos": anexos, "vinculadas": vinc}

    def enviar(self, esc, metodo: str, pid, corpo: dict, chave: str) -> dict:
        caminho = "/api/Pessoa/%s" % self.cli.slug + ("" if pid is None else "/%d" % int(pid))
        return esc._executar_escrita("criar_pessoa" if pid is None else "atualizar_pessoa", metodo,
                                     esc.BASE + caminho, corpo, chave)


# ---------------------------------------------------------------- a linha em campos do NEXTT
def chave_da_linha(row: dict) -> str:
    """Muda se a linha deixar de ser a mesma pessoa: a tela manda junto com o indice."""
    s = "%s\x00%s" % (_txt(row.get("nome_completo_razao_social")), vinculo.so_digitos(row.get("cpf_cnpj")))
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:12]


def _norma(v) -> str:
    return re.sub(r"\s+", " ", _sem_acento(_txt(v))).upper()


def _sem_html(v) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", _txt(v)))).strip()


def _midia(v) -> list:
    """O que numa observacao nao e' texto: print colado, tabela."""
    return re.findall(r"<(?:img|iframe|table|video|audio|embed|object|svg)\b[^>]*>", _txt(v), flags=re.I)


def _br(iso: str) -> str:
    return "%s/%s/%s" % (iso[8:10], iso[5:7], iso[:4])


def _montar(linha: dict, dest) -> tuple[dict, dict, list, list]:
    """(campos resolvidos, {campo: texto para mostrar}, [o que impede], [o que nao vai])."""
    c: dict = {}
    mostra: dict = {}
    impede: list = []
    fora: list = []

    def nao_vai(campo, motivo):
        fora.append("%s não vai: %s." % (ROTULOS.get(campo, campo), motivo))

    nome = re.sub(r"\s+", " ", _txt(linha.get("nome_completo_razao_social")))
    if nome:
        c["razaoSocial"] = mostra["razaoSocial"] = nome
    else:
        impede.append("Nome / razão social: está em branco.")

    bruto = _txt(linha.get("cpf_cnpj"))
    doc = vinculo.so_digitos(bruto)
    escrito = _norma(linha.get("tipo_de_pessoa"))
    tipo = TIPOS_DE_PESSOA.get(escrito)
    if not escrito and len(doc) == 11:
        tipo = "FISICA"
    if tipo is None:
        impede.append("Tipo de pessoa: %s. Preencha FISICA ou JURIDICA." % ("“%s” não é um tipo que o NEXTT conheça" % _txt(linha.get("tipo_de_pessoa")) if escrito else "está em branco"))
    else:
        c["tipoPessoa"], mostra["tipoPessoa"] = tipo, NOME_DO_TIPO_DE_PESSOA[tipo]
    fisica = tipo == "FISICA"
    if bruto:
        if len(doc) not in (11, 14):
            impede.append("CPF/CNPJ: “%s” não tem 11 nem 14 dígitos. Corrija ou apague antes de gravar." % bruto)
        elif tipo and (len(doc) == 11) != fisica:
            impede.append("CPF/CNPJ: o documento é um %s e o tipo de pessoa é %s. Corrija um dos dois." % ("CPF" if len(doc) == 11 else "CNPJ", NOME_DO_TIPO_DE_PESSOA[tipo].lower()))
        else:
            k = "cpf" if len(doc) == 11 else "cnpj"
            c[k], mostra[k] = doc, bruto

    for col, campo in TEXTOS:
        v = _txt(linha.get(col))
        if v:
            c[campo] = mostra[campo] = v
    v = _txt(linha.get("rg_inscricao_estadual"))
    if v:
        k = "rg" if fisica or tipo is None else "inscricaoEstadual"
        c[k] = mostra[k] = v
    for col, campo in DATAS:
        v = _txt(linha.get(col))
        if v:
            iso = data_iso(v)
            if iso:
                c[campo], mostra[campo] = iso, _br(iso)
            else:
                nao_vai(campo, "“%s” não é uma data válida" % v)
    v = _txt(linha.get("estado_civil"))
    if v:
        base = re.sub(r"\s*\((?:A|O)\)$", "", _norma(v))
        achado = ESTADO_CIVIL.get(base) or ESTADO_CIVIL.get(re.sub(r"A$", "O", base))
        if achado:
            c["estadoCivil"] = mostra["estadoCivil"] = achado
        else:
            nao_vai("estadoCivil", "“%s” não é uma das opções do NEXTT" % v)
    v = _txt(linha.get("sexo"))
    if v:
        achado = {"M": "MASCULINO", "MASCULINO": "MASCULINO", "F": "FEMININO", "FEMININO": "FEMININO"}.get(_norma(v))
        if achado:
            c["sexo"] = mostra["sexo"] = achado
        else:
            nao_vai("sexo", "“%s” não é uma das opções do NEXTT" % v)
    for n in "123":
        v = _txt(linha.get("telefone_" + n))
        if not v:
            continue
        d = vinculo.so_digitos(v)
        gratis = TELEFONE_GRATIS.fullmatch(v) and len(d) in (10, 11)
        if not gratis:
            if len(d) in (12, 13) and d.startswith("55"):
                d = d[2:]
            if len(d) in (11, 12) and d.startswith("0"):
                d = d[1:]
        # o texto INTEIRO tem de ser um telefone: juntar os digitos de "3611-1234 ramal 22" daria o numero de outra pessoa
        if gratis or (TELEFONE.fullmatch(v) and 8 <= len(d) <= 11):
            c["telefone" + n], mostra["telefone" + n] = d, v
            if "WHATS" in _norma(linha.get("telefone_tipo_" + n)):
                c["isWhatsapp" + n], mostra["isWhatsapp" + n] = True, "sim"
        else:
            nao_vai("telefone" + n, "“%s” não parece ser um número de telefone só" % v)
    v = _txt(linha.get("email"))
    if v:
        if re.fullmatch(r"[^@\s;,]+@[^@\s;,]+\.[^@\s;,]+", v):
            c["email"] = mostra["email"] = v
        else:
            nao_vai("email", "“%s” não parece ser um e-mail só" % v)
    v = _txt(linha.get("cep"))
    if v:
        d = vinculo.so_digitos(v)
        if len(d) == 8:
            c["cep"], mostra["cep"] = d, v
        else:
            nao_vai("cep", "“%s” não tem 8 dígitos" % v)
    v = _txt(linha.get("observacoes"))
    if v:
        c["observacoes"], mostra["observacoes"] = "<p>%s</p>" % html.escape(v, quote=False), v
    if _txt(linha.get("responsavel_cliente")):
        fora.append("Responsável pelo cliente (%s) não vai por aqui: defina na tela do NEXTT." % _txt(linha["responsavel_cliente"]))

    cidade, uf = _txt(linha.get("cidade")), _norma(linha.get("uf"))
    if cidade:
        if not uf:
            nao_vai("idCidade", "“%s” está sem UF, e há cidades com o mesmo nome em estados diferentes" % cidade)
        else:
            try:
                est = [e for e in dest.ufs() if _norma(e.get("sigla")) == uf]
                achadas = [x for x in (dest.cidades(est[0]["codEstados"]) if len(est) == 1 else []) if _n(x.get("nome")) == _n(cidade)]
            except Exception as e:  # noqa: BLE001
                impede.append("Cidade: não consegui consultar o destino (%s). Tente de novo." % str(e)[:120])
            else:
                if len(achadas) == 1:
                    c["idCidade"] = int(achadas[0]["codCidades"])
                    mostra["idCidade"] = "%s/%s" % (_txt(achadas[0].get("nome")), uf)
                else:
                    nao_vai("idCidade", "não achei “%s” em %s na lista do NEXTT" % (cidade, uf))

    if tipo is not None and not fisica:
        for campo in sorted(SO_DE_PESSOA_FISICA & set(c)):
            nao_vai(campo, "é campo de pessoa física")
            c.pop(campo)
            mostra.pop(campo, None)
    return c, mostra, impede, fora


# ---------------------------------------------------------------- comparar
def _igual(campo: str, a, b) -> bool:
    if campo in ("dataNascimento", "dataObito"):
        return _txt(a)[:10] == _txt(b)[:10]
    if campo in ("cpf", "cnpj", "cep", "telefone1", "telefone2", "telefone3"):
        return vinculo.so_digitos(a) == vinculo.so_digitos(b)
    if campo == "observacoes":
        return _sem_html(a) == _sem_html(b) and _midia(a) == _midia(b)
    if campo.startswith("isWhatsapp"):
        return bool(a) == bool(b)
    if campo == "idCidade":
        return _txt(a) == _txt(b)
    return _norma(a) == _norma(b)


def _vazio(campo: str, v) -> bool:
    if campo == "observacoes":
        return not _sem_html(v) and not _midia(v)
    if campo in ("dataNascimento", "dataObito") and _txt(v).startswith("0001-"):
        return True
    return v in (None, "", 0, "0", False, [])


def _como_esta(campo: str, item: dict) -> str:
    v = item.get(campo)
    if _vazio(campo, v):
        return ""
    if campo == "idCidade":
        cid = item.get("cidade")
        return _txt(cid.get("nome")) if isinstance(cid, dict) else "cidade nº %s" % v
    if campo in ("dataNascimento", "dataObito"):
        iso = data_iso(v)
        return _br(iso) if iso else _txt(v)
    if campo == "observacoes":
        if not _midia(v):
            return _sem_html(v)
        return (_sem_html(v) + " (+ imagem ou tabela)") if _sem_html(v) else "(imagem ou tabela, sem texto)"
    if campo.startswith("isWhatsapp"):
        return "sim"
    return _txt(v)


def _assinar(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------- planejar
def _de_quem_nao_se_mexe(item: dict) -> str:
    """'' se o cadastro pode ser editado por aqui; senao, por que nao."""
    if item.get("acessoSistema") or item.get("colaborador") or item.get("advogado") or item.get("advogadoParteAdversa"):
        return "Este cadastro também é de colaborador, advogado ou usuário do NEXTT. Edite na tela dele."
    if _txt(item.get("login")) or item.get("idPerfilAcessoPessoa") or item.get("chatbotWhatsappAtivo"):
        return "Esta pessoa tem acesso externo ao NEXTT (login ou perfil de acesso). Edite na tela dele, para não mexer no acesso."
    return ""


def _xaras(dest, tipo: str, nome: str) -> list[dict]:
    alvo = _n(nome)
    return [p for p in dest.pessoas(tipo) if _n(p["nome"]) == alvo or alvo in _partes_do_destino(p["nome"])]


def envio_parecido(row: dict, data: dict | None) -> str:
    """'' se nenhuma OUTRA linha desta mesma pessoa esta' com envio em aberto; senao, por que nao cadastrar agora.
    Depois de um 504 o NEXTT costuma terminar de gravar sozinho: a busca ainda nao acha e o segundo POST duplicaria."""
    nome = _n(row.get("nome_completo_razao_social"))
    doc = vinculo.so_digitos(row.get("cpf_cnpj"))
    for tipo, t in TIPOS.items():
        for r in (data or {}).get(tipo) or []:
            if r is row or not r.get("_envio"):
                continue
            outro = vinculo.so_digitos(r.get("cpf_cnpj"))
            if (doc and outro == doc) or (nome and _n(r.get("nome_completo_razao_social")) == nome and not (doc and outro)):
                return "Há um envio de “%s” (%s) sem resposta do NEXTT nesta sessão, e pode ser esta mesma pessoa. Confira lá e resolva esse envio antes de cadastrar." % (
                    _txt(r.get("nome_completo_razao_social")), t["um"])
    return ""


def planejar(row: dict, tipo: str, dest, data: dict | None = None) -> dict:
    """O que o Gravar direto faria com esta linha. So le. `data` e' a sessao, para olhar as outras linhas."""
    t = TIPOS[tipo]
    out = {"destino": dest.tenant, "tipo": tipo, "acao": "criar", "id_destino": None, "campos": [], "bloqueios": [],
           "avisos": [], "confirmar": [], "assinatura": "", "liberado": dest.liberado()}
    if not out["liberado"]:
        out["bloqueios"].append("O Gravar direto está liberado só no ambiente de apresentação por enquanto; o destino desta sessão é %s." % dest.tenant.upper())
        return out
    if row.get("_envio"):
        out["bloqueios"].append("Este cadastro foi enviado ao NEXTT e a resposta não chegou. Confira lá e resolva esse envio antes.")
        return out
    if row.get("_gravado"):
        did = row["_gravado"].get("id")
        out["acao"], out["id_destino"] = "feito", did
        out["bloqueios"].append("Esta sessão já gravou esta pessoa no destino%s." % ((" (cadastro nº %s)" % did) if did else ""))
        return out

    campos, mostra, impede, fora = _montar(row, dest)
    doc = campos.get("cpf") or campos.get("cnpj") or ""
    nome_doc = "CPF" if len(doc) == 11 else "CNPJ"
    ligado = _txt(row.get("_destino_id")) if row.get("_ja_existe") else ""
    if row.get("_ja_existe") and not ligado:
        out["bloqueios"].append("O destino já tem esta pessoa, mas a conferência não guardou qual é o cadastro. Refaça a conferência no Transpor.")
        return out
    achado = None
    if doc:
        try:
            achado = dest.documento(doc)
        except Exception as e:  # noqa: BLE001
            out["bloqueios"].append("Não consegui conferir se o destino já tem este %s (%s). Sem essa conferência eu não gravo." % (nome_doc, str(e)[:200]))
            return out
        if not achado["valido"]:
            out["bloqueios"].append("O NEXTT diz que o %s “%s” é inválido. Corrija ou apague antes de gravar." % (nome_doc, _txt(row.get("cpf_cnpj"))))
            return out
        if achado["existe"] and not achado["id"]:
            out["bloqueios"].append("O NEXTT diz que já tem uma pessoa com este %s, mas não disse qual. Procure por ela na tela dele." % nome_doc)
            return out
        if achado["existe"] and ligado and str(achado["id"]) != ligado:
            out["bloqueios"].append("A conferência ligou esta linha ao cadastro nº %s, mas o %s dela está no cadastro nº %s (%s). Resolva no NEXTT antes." % (ligado, nome_doc, achado["id"], achado["nome"]))
            return out
    pid = ligado or (str(achado["id"]) if achado and achado["existe"] else "")

    if pid:
        out["acao"], out["id_destino"] = "completar", pid
        if _txt(row.get("cpf_cnpj")) and not doc:
            # sem um documento que se leia, a comparacao com o cadastro nao acontece: nao se edita ninguem assim
            out["bloqueios"] += [x for x in impede if x.startswith(("CPF/CNPJ", "Tipo de pessoa"))] or ["O CPF/CNPJ desta linha não pôde ser conferido. Corrija ou apague antes de gravar."]
            return out
        try:
            item = dest.ler(pid)["item"]
        except Exception as e:  # noqa: BLE001
            out["bloqueios"].append("Não consegui ler o cadastro nº %s no destino: %s" % (pid, str(e)[:200]))
            return out
        la = vinculo.so_digitos(item.get("cpf") or item.get("cnpj") or item.get("documento"))
        if doc and la and la != doc:
            out["bloqueios"].append("O cadastro nº %s do destino (%s) tem outro CPF/CNPJ: pode ser um homônimo. Não altero." % (pid, _txt(item.get("razaoSocial"))))
            return out
        certo = (doc and la == doc) or row.get("_match_por") == "manual"
        if not certo:
            out["bloqueios"].append("Esta linha foi ligada ao cadastro nº %s (%s) só pelo nome, sem CPF/CNPJ que confirme. Não altero um cadastro pelo nome: complete na tela do NEXTT." % (pid, _txt(item.get("razaoSocial"))))
            return out
        if not (doc and la == doc):
            def _irma(r):
                if r.get("_ja_existe") and _txt(r.get("_destino_id")) == pid:
                    return True
                outro = vinculo.so_digitos(r.get("cpf_cnpj"))
                return _n(r.get("nome_completo_razao_social")) == _n(row.get("nome_completo_razao_social")) and not (doc and outro and outro != doc)

            irmas = [r for r in ((data or {}).get(tipo) or []) if r is not row and _irma(r)]
            if irmas:
                out["bloqueios"].append("Esta sessão tem mais de uma linha com o nome “%s” ou ligada ao cadastro nº %s, e sem CPF/CNPJ não dá para saber qual delas é a pessoa de lá. Preencha o CPF/CNPJ, ou complete na tela do NEXTT." % (_txt(row.get("nome_completo_razao_social")), pid))
                return out
        tipos = [int(x) for x in (item.get("idsTipoPessoa") or []) if _txt(x).isdigit()]
        if t["id"] not in tipos:
            como = ", ".join(NOMES_DE_TIPO.get(x, "tipo %s" % x) for x in tipos) or "outro tipo"
            out["bloqueios"].append("Esta pessoa está no NEXTT (nº %s, %s) como %s, e não como %s. Acrescente o tipo na tela do NEXTT." % (pid, _txt(item.get("razaoSocial")), como, t["um"]))
            return out
        motivo = _de_quem_nao_se_mexe(item)
        if motivo:
            out["bloqueios"].append(motivo)
            return out
        fisica = _txt(item.get("tipoPessoa")) == "FISICA"
        for campo in EDITAVEIS_NO_EXISTENTE:
            if campo not in campos or _igual(campo, campos[campo], item.get(campo)):
                continue
            if not fisica and campo in SO_DE_PESSOA_FISICA | {"cpf", "rg"}:
                continue
            if fisica and campo in ("cnpj", "inscricaoEstadual"):
                continue
            tel = ANCORA.get(campo, "")
            if tel.startswith("telefone") and tel not in campos and not _vazio(tel, item.get(tel)):
                continue      # contato ou WhatsApp de um numero que esta linha nao trouxe: iria para o numero de la
            vazio = _vazio(campo, item.get(campo))
            out["campos"].append({"chave": campo, "campo": ROTULOS[campo], "vai": mostra[campo], "valor": campos[campo],
                                  "esta": _como_esta(campo, item), "antes": item.get(campo),
                                  "modo": "preencher" if vazio else "substituir", "marcado": vazio})
        trocam = {c["chave"] for c in out["campos"] if c["modo"] == "substituir"}
        for c in out["campos"]:
            a = ANCORA.get(c["chave"])
            if a in trocam:
                c["marcado"] = False
                if a.startswith("telefone"):
                    c["exige"] = a
            elif a == "rua" and "rua" not in campos and not _vazio("rua", item.get("rua")):
                c["marcado"] = False      # a linha nao diz a rua: o numero dela cairia na rua que esta la
        out["avisos"] += fora
        if not out["campos"]:
            out["bloqueios"].append("Não há nada para completar: o que esta sessão traz já está igual no cadastro nº %s." % pid)
        out["assinatura"] = _assinar(["completar", dest.tenant, tipo, pid, out["campos"]])
        return out

    out["bloqueios"] += impede
    preso = envio_parecido(row, data)
    if preso:
        out["bloqueios"].append(preso)
    nome = campos.get("razaoSocial")
    iguais = do_outro = []
    if nome and (doc or not _txt(row.get("cpf_cnpj"))):
        try:
            iguais = _xaras(dest, tipo, nome)
            do_outro = _xaras(dest, t["outro"], nome)
        except Exception as e:  # noqa: BLE001
            out["bloqueios"].append("Não consegui conferir se o destino já tem “%s” (%s). Sem essa conferência eu não cadastro." % (nome, str(e)[:200]))
            iguais = do_outro = []
    if nome and doc:
        sem = [p for p in iguais if not vinculo.so_digitos(p.get("documento"))]
        outros = [p for p in iguais if vinculo.so_digitos(p.get("documento"))]
        if sem:
            out["confirmar"].append("O destino já tem “%s” sem CPF/CNPJ (nº %s). Se for esta pessoa, não cadastre de novo: preencha o CPF/CNPJ nesse cadastro, na tela do NEXTT, e volte aqui." % (nome, ", ".join(str(p["id"]) for p in sem[:6])))
        if outros:
            out["avisos"].append("Há no destino outra pessoa chamada “%s” (nº %s), com CPF/CNPJ diferente." % (nome, ", ".join(str(p["id"]) for p in outros[:6])))
        if do_outro:
            out["confirmar"].append("Existe “%s” no destino como %s (nº %s). Se for a mesma pessoa, não cadastre de novo: acrescente o tipo na tela do NEXTT." % (nome, TIPOS[t["outro"]]["um"], ", ".join(str(p["id"]) for p in do_outro[:6])))
    elif nome and not _txt(row.get("cpf_cnpj")):
        if iguais:
            out["bloqueios"].append("O destino já tem %s com este nome (nº %s) e esta linha não tem CPF/CNPJ para saber se é a mesma pessoa. Preencha o CPF/CNPJ, ou ligue a linha ao cadastro na conferência de duplicidades." % (
                ("%d cadastros" % len(iguais)) if len(iguais) > 1 else "um cadastro", ", ".join(str(p["id"]) for p in iguais[:6])))
        if do_outro:
            out["confirmar"].append("Existe “%s” no destino como %s (nº %s). Se for a mesma pessoa, não cadastre de novo: acrescente o tipo na tela do NEXTT." % (nome, TIPOS[t["outro"]]["um"], ", ".join(str(p["id"]) for p in do_outro[:6])))
        if not iguais:
            out["confirmar"].append("Esta pessoa vai sem CPF/CNPJ: se ela já estiver no NEXTT com o nome escrito de outro jeito, o NEXTT não vai barrar o cadastro repetido.")
    out["confirmar"] += fora
    out["avisos"] += out["confirmar"]
    for campo, rotulo in ROTULOS.items():
        if campo in mostra:
            out["campos"].append({"chave": campo, "campo": rotulo, "vai": mostra[campo]})
    out["_corpo"] = campos
    out["assinatura"] = _assinar(["criar", dest.tenant, tipo, campos, out["confirmar"]])
    return out


# ---------------------------------------------------------------- enviar
def corpo_de_criacao(campos: dict, tipo: str) -> dict:
    return {**campos, "idsTipoPessoa": [TIPOS[tipo]["id"]], "idsEtiquetas": [], "idsGruposPessoas": [], "anexos": [],
            "pessoasVinculadas": [], "foto": "", "participacaoProcesso": 0, "tipoParticipacaoProcesso": "PERCENTUAL",
            "acessoSistema": None}


def corpo_de_edicao(lido: dict) -> dict:
    """O cadastro como esta agora, no formato do PUT. Levanta ValueError se faltar qualquer peca que o PUT apagaria."""
    item = lido["item"]
    faltam = [k for k in CAMPOS_DO_PUT + ("idsTipoPessoa", "foto") if k not in item]
    if faltam:
        raise ValueError("o NEXTT não devolveu %s deste cadastro, e editar sem isso apagaria o que está lá" % ", ".join(faltam))
    if not item.get("idsTipoPessoa"):
        raise ValueError("o NEXTT não devolveu o tipo deste cadastro")
    anexos, vinc = [], []
    for a in lido["anexos"]:
        if not isinstance(a, dict) or not a.get("id"):
            raise ValueError("o NEXTT devolveu um anexo deste cadastro sem número, e editar assim o desligaria")
        anexos.append(a["id"])
    for v in lido["vinculadas"]:
        if not isinstance(v, dict) or not v.get("id") or not v.get("idTipoVinculo"):
            raise ValueError("o NEXTT devolveu uma pessoa vinculada incompleta, e editar assim mexeria no vínculo")
        vinc.append({"idPessoaVinculada": v["id"], "idPessoaVinculadaTipo": v["idTipoVinculo"]})
    cidade = item.get("cidade")
    corpo = {k: item[k] for k in CAMPOS_DO_PUT}
    corpo.update(id=int(item["id"]), idUf=cidade.get("estadosCodEstados") if isinstance(cidade, dict) else None,
                 senha=None, repitaSenha=None, acessoSistema=None, chatbotWhatsappAtivo=False, chatbotWhatsappTelefone=item.get("chatbotWhatsappTelefone"),
                 foto=item.get("foto") or "", idsTipoPessoa=item["idsTipoPessoa"], idsEtiquetas=item.get("idsEtiquetas") or [],
                 idsGruposPessoas=item.get("idsGruposPessoas") or [], anexos=anexos, pessoasVinculadas=vinc)
    return corpo


def criar(dest, esc, plano: dict, chave: str) -> dict:
    """Manda o POST. Devolve {desfecho, mensagem, id}. Nao confere (isso e' depois de anotar o desfecho)."""
    try:
        r = dest.enviar(esc, "POST", None, corpo_de_criacao(plano["_corpo"], plano["tipo"]), "direto-pessoa-%s" % chave)
    except Exception as e:  # noqa: BLE001 - o pedido pode ter saido: nao sei se gravou
        return {"desfecho": "incerto", "mensagem": str(e)[:300], "id": None}
    d, msg = direto.desfecho(r)
    pid = None
    resp = r.get("response")
    if d == "gravado" and isinstance(resp, dict) and isinstance(resp.get("object"), dict):
        pid = resp["object"].get("id")
    return {"desfecho": d, "mensagem": msg, "id": pid}


def completar(dest, esc, plano: dict, chaves: list) -> dict:
    """PUT com o cadastro inteiro e so os campos escolhidos trocados. Relê antes: se algum deles mudou no destino desde
    o plano, ou se o cadastro nao vier completo, nao envia. `antes` e' para a conferencia e nao sai do servidor."""
    pid = plano["id_destino"]
    escolhidos = [c for c in plano["campos"] if c["chave"] in set(chaves)]
    if not escolhidos:
        return {"desfecho": "nao_gravado", "mensagem": "nenhum campo escolhido", "id": pid}
    for c in escolhidos:
        if c.get("exige") and c["exige"] not in set(chaves):
            return {"desfecho": "nao_gravado", "mensagem": "%s só vai junto com %s: marque os dois, ou nenhum." % (c["campo"], ROTULOS[c["exige"]]), "id": pid}
    try:
        lido = dest.ler(pid)
    except Exception as e:  # noqa: BLE001 - so leitura ate aqui
        return {"desfecho": "nao_gravado", "mensagem": "não consegui reler o cadastro antes de enviar: %s" % str(e)[:250], "id": pid}
    for c in escolhidos:
        if not _igual(c["chave"], c["antes"], lido["item"].get(c["chave"])):
            return {"desfecho": "nao_gravado", "mensagem": "o campo %s mudou no NEXTT depois que você viu o plano. Confira de novo." % c["campo"], "id": pid}
    motivo = _de_quem_nao_se_mexe(lido["item"])
    if motivo:
        return {"desfecho": "nao_gravado", "mensagem": motivo, "id": pid}
    try:
        corpo = corpo_de_edicao(lido)
    except ValueError as e:
        return {"desfecho": "nao_gravado", "mensagem": str(e), "id": pid}
    for c in escolhidos:
        corpo[c["chave"]] = c["valor"]
        if c["chave"] == "idCidade":
            corpo["idUf"] = int(str(int(c["valor"]))[:2])      # os dois primeiros digitos do codigo IBGE sao o estado
    try:
        r = dest.enviar(esc, "PUT", pid, corpo, "direto-pessoa-upd-%s" % pid)
    except Exception as e:  # noqa: BLE001
        return {"desfecho": "incerto", "mensagem": str(e)[:300], "id": pid, "antes": lido}
    d, msg = direto.desfecho(r)
    return {"desfecho": d, "mensagem": msg, "id": pid, "antes": lido}


SEGREDOS = {"senhaGov": "Senha do gov.br", "senha": "Senha de acesso", "repitaSenha": "Senha de acesso", "login": "Login"}

# campos que mudam junto com outro, ou sozinhos: nao sao "mudou sem pedir"
_DERIVADOS = {"cpf": {"documento"}, "cnpj": {"documento"}, "idCidade": {"cidade"},
              "razaoSocial": set(), "tipoPessoa": {"descricaoTipoPessoa"}}


def conferir(dest, pid, enviado: dict, mostra: dict, antes: dict | None = None) -> list[dict]:
    """Rele o cadastro no destino e diz, por campo enviado, se ficou. Com `antes` (o cadastro como estava antes do PUT),
    acusa tambem o que mudou sem ter sido pedido - inclusive anexo, vinculo e senha, sem mostrar a senha. Levanta se nao
    der para ler."""
    ficou = dest.ler(pid)
    item = ficou["item"]
    out = []
    for campo, valor in enviado.items():
        if campo not in ROTULOS:
            continue
        ok = _igual(campo, valor, item.get(campo))
        linha = {"chave": campo, "campo": ROTULOS[campo], "vai": mostra.get(campo, _txt(valor)), "ok": ok}
        if not ok:
            linha["ficou"] = _como_esta(campo, item) or "em branco"
        out.append(linha)
    if not antes:
        return out

    def extra(chave, campo, texto):
        out.append({"chave": chave, "campo": campo, "vai": "(não era para mudar)", "ok": False, "ficou": texto, "extra": True})

    pode = set(enviado) | {"dataEdicao", "usuarioEdicao"}
    for campo in enviado:
        pode |= _DERIVADOS.get(campo, set())
    era = antes["item"]
    for campo in sorted(set(era) | set(item)):
        a, b = era.get(campo), item.get(campo)
        if campo in pode or a == b or (_vazio(campo, a) and _vazio(campo, b)):
            continue
        if campo in ROTULOS:
            extra(campo, ROTULOS[campo], "antes: %s · agora: %s" % (_como_esta(campo, era) or "em branco", _como_esta(campo, item) or "em branco"))
        else:      # campo que a tela nao conhece pode ser segredo: diz que mudou, sem mostrar valor
            extra(campo, SEGREDOS.get(campo, campo), "mudou no NEXTT: confira na tela dele")
    ids = lambda xs: sorted(str(x.get("id")) for x in xs if isinstance(x, dict))  # noqa: E731
    if ids(antes["anexos"]) != ids(ficou["anexos"]):
        extra("anexos", "Anexos", "eram %d, agora são %d" % (len(antes["anexos"]), len(ficou["anexos"])))
    if ids(antes["vinculadas"]) != ids(ficou["vinculadas"]):
        extra("vinculadas", "Pessoas vinculadas", "eram %d, agora são %d" % (len(antes["vinculadas"]), len(ficou["vinculadas"])))
    return out

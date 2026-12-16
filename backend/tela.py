# -*- coding: utf-8 -*-
"""backend/tela.py - aba "Tela a tela" da revisao: cada processo da sessao como vai ficar no NEXTT do destino.

ENTRADA : a sessao (processos a gravar, clientes, partes, anexos, fichas) e o numero da linha
PROCESSO: le a linha PLANA (a fonte da planilha; o consolidado pode divergir), simula numa copia as regras do escritorio
          que o Transpor liga sozinho, e junta a situacao do processo e de cada pessoa no destino
SAIDA   : um dict pronto para a tela desenhar (estagio 5, desinfeccao: e' material de revisao humana)
TELEMETRIA: a lista traz a situacao de cada processo (sera criado / ja existe / ja gravado)
FALLBACK (P3): sem regras para o par, mostra a linha como esta; regra que quebra vira aviso e as outras seguem
IDEMPOTENTE: so le. Nao grava na sessao e nao fala com o NEXTT. A edicao feita na tela e' do tela_editar.py.
"""
from __future__ import annotations

import re
import unicodedata

import incongruencias
import mapper
import previa
import sugestoes

GRUPOS = (
    ("Identificação", (("Numero_Processo_CNJ", "Número (CNJ)"), ("Numero_Administrativo", "Número administrativo"),
                       ("Numero_Tribunal", "Número no tribunal"), ("Data_Abertura", "Data de abertura"),
                       ("Data_Pescrição", "Data de prescrição"), ("Data_Encerramento", "Data de encerramento"))),
    ("Classificação", (("Categoria_Tipo_Acao", "Categoria"), ("Tipo_Acao", "Tipo de ação"), ("Situacao", "Situação"),
                       ("Etapa", "Etapa"), ("Motivo_Etapa", "Motivo da etapa"), ("Status_Julgamento", "Status de julgamento"),
                       ("Etiquetas", "Etiquetas"))),
    ("Juízo", (("Tribunal", "Tribunal"), ("Comarca", "Comarca"), ("Vara", "Vara"))),
    ("Escritório", (("Unidade", "Unidade"), ("Advogados", "Advogados"), ("Equipe_Processo", "Equipe do processo"),
                    ("Colaborador", "Colaborador"), ("Advogado_Parte_Adversa", "Advogado da parte adversa"),
                    ("Local_Fisico", "Local físico"))),
    ("Valores", (("Valor_Causa", "Valor da causa"), ("Honorario_Fixo", "Honorário fixo"),
                 ("Honorario_Percentual", "Honorário percentual"))),
    ("Observações", (("Observacoes_Processo", "Observações"),)),
)
DIMENSAO = {c: d for c, d in previa.COLUNAS_VOCAB}
DIMENSAO.update({"Etiquetas": "etiqueta", "Status_Julgamento": "status_julgamento"})
DINHEIRO = ("Valor_Causa", "Honorario_Fixo")

# as vagas de pessoa que a planilha de processos tem
VAGAS = (
    ("Cliente 1", "Cliente_01", "Qualificacao_do_Cliente_01", "clientes"),
    ("Cliente 2", "Cliente_02", "Qualificacao_do_Cliente_02", "clientes"),
    ("Parte adversa 1", "Parte_Adversa_01", "Qualificacao_Parte_Adversa_01", "partes_adversas"),
    ("Parte adversa 2", "Parte_Adversa_02", "Qualificacao_Parte_Adversa_02", "partes_adversas"),
)
POR = {"cnj": "achado pelo CNJ", "registro": "já gravado por uma transposição anterior", "documento": "achado pelo CPF/CNPJ",
       "nome": "achado pelo nome", "manual": "escolhido por você"}


def _n(s) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", s).strip()


def _txt(v) -> str:
    return "" if v is None else str(v).strip()


def _gravadas(data: dict, tipo: str = "processos") -> dict:
    """{posicao da linha em data[tipo] -> numero do lote (1..)} das linhas que esta sessao ja gravou no destino, ou
    que sairam para o NEXTT e ficaram sem resposta. A marca e' da linha (lotes.py); a conta por posicao so' vale para
    sessao antiga que ainda nao passou por lotes.migrar."""
    linhas = data.get(tipo) or []
    tudo = bool(((data.get("import") or {}).get(tipo) or {}).get("_committed"))
    il = (data.get("import_lotes") or {}).get(tipo) or {}
    if il.get("por_linha") or any(r.get("_gravado") or r.get("_envio") for r in linhas):
        marcas = ((i, r.get("_gravado") or r.get("_envio")) for i, r in enumerate(linhas))
        return {i: (m.get("lote") or 0) + 1 for i, m in marcas if m}
    feitos = set(il.get("committed") or [])
    n = il.get("tamanho_lote") or 100
    out, p = {}, 0
    for i, row in enumerate(data.get(tipo) or []):
        if row.get("_ja_existe"):
            continue
        if tudo or (p // n) in feitos:
            out[i] = p // n + 1
        p += 1
    return out


# o que a tela deixa editar na linha do processo: as colunas da planilha, menos o Id
EDITAVEIS = tuple(c for c in mapper.COLS_PROCESSOS if c != "Id")


def trava_linha(data: dict, i: int) -> str:
    """Por que a linha i nao se edita ('' = edita)."""
    if (data.get("processos") or [])[i].get("_ja_existe"):
        return "Este processo já existe no destino e é pulado na transposição: editar aqui não mudaria nada lá."
    if (data["processos"][i].get("_envio")):
        return "Este processo foi enviado ao NEXTT e a resposta não chegou. Confira lá e resolva o lote no Transpor antes de editar."
    if i in _gravadas(data):
        return "Esta sessão já gravou este processo no destino: editar aqui não muda o que está lá."
    return ""


def nomes_de(cad: dict) -> set:
    """As grafias por que um processo pode citar este cadastro: a dele e a que o destino usa."""
    return {_n(cad.get("nome_completo_razao_social")), _n(cad.get("_destino_nome"))} - {""}


def trava_cadastro(data: dict, lista: str, pos: int) -> str:
    """Por que o cadastro pos de data[lista] nao se edita ('' = edita)."""
    cadastros = data.get(lista) or []
    cad = cadastros[pos]
    if cad.get("_ja_existe"):
        return "Esta pessoa já existe no destino: os dados de lá não mudam."
    if pos in _gravadas(data, lista):
        return "Esta sessão já gravou este cadastro no destino: editar aqui não muda o que está lá."
    # o processo cita a pessoa so pelo nome: com dois cadastros de mesmo nome nao da para saber qual e' o dele
    if any(x is not cad and nomes_de(x) & nomes_de(cad) for x in cadastros):
        return "Há mais de uma pessoa com este nome neste lote e não dá para saber qual é a deste processo. Edite o cadastro na tabela da revisão, conferindo o CPF."
    return ""


def rotulo_de(col: str) -> str:
    for _, cols in GRUPOS:
        for c, rotulo in cols:
            if c == col:
                return rotulo
    for papel, c, q, _ in VAGAS:
        if col == c:
            return papel
        if col == q:
            return "Qualificação de " + papel
    return col


def vai(data: dict, i: int) -> dict:
    """A linha i como o Transpor automatico a levaria, com as regras que ja vem marcadas."""
    row = data["processos"][i]
    criar = _situacao(row, _gravadas(data).get(i))["chave"] == "criar"
    return _simular(data, row, _do_processo(data, row).get("proc_id"), rodam=criar)["linha"]


def _situacao(row: dict, lote) -> dict:
    if row.get("_ja_existe"):
        como = POR.get(row.get("_match_por") or "")
        did = row.get("_destino_id")
        onde = ("É o processo %s do destino" % did) if did else "O destino já tem este processo"
        return {"chave": "existe", "rotulo": "Já existe no destino",
                "detalhe": onde + ((" (%s)" % como) if como else "") + ". Ele é pulado: nada é criado nem alterado lá."}
    if lote:
        return {"chave": "gravado", "rotulo": "Já gravado",
                "detalhe": "Esta sessão já o gravou no destino (lote %d). Mudar aqui não muda o que está lá." % lote}
    if not _txt(row.get("Numero_Processo_CNJ")):
        return {"chave": "criar", "rotulo": "Será criado", "detalhe": "Sem CNJ: não dá para conferir pelo número se o destino já o tem."}
    return {"chave": "criar", "rotulo": "Será criado", "detalhe": "Se a conferência pelo CNJ, no Transpor, não o achar no destino."}


def _simular(data: dict, row: dict, proc_origem, rodam: bool) -> dict:
    """Roda numa copia da linha o que o Transpor faz por padrao (regras automaticas) e, a parte, o que as sugestoes fariam."""
    base = {k: v for k, v in row.items() if not str(k).startswith("_")}
    out = {"linha": dict(base), "mudou": {}, "sugestoes": {}, "perguntas": [], "falhas": []}
    if not rodam:
        return out
    cfg = sugestoes.regras_do_par(data.get("origem"), data.get("destino"))
    if not cfg:
        return out
    todas, ligadas = sugestoes._quais(cfg, (), ())
    ctx = {"origem": _txt(data.get("origem")), "ORIGEM": _txt(data.get("origem")).upper(), "proc_id": proc_origem}

    def passar(valem: set):
        linha, quem = dict(base), {}
        for nome in todas:
            pergunta = sugestoes.NIVEL[nome] == "pergunta"
            if not pergunta and nome not in valem:
                continue
            titulo = sugestoes.TITULOS.get(nome, (nome, ""))[0]
            try:
                mud = sugestoes.FUNCOES[nome](linha, ctx, cfg["regras"][nome])
            except Exception as e:  # noqa: BLE001 - uma regra quebrada nao derruba a tela
                if valem == ligadas:
                    out["falhas"].append("%s: %s" % (titulo, str(e)[:100]))
                continue
            if not mud:
                continue
            if pergunta:
                if valem == ligadas:
                    out["perguntas"].append("%s. %s" % (titulo, sugestoes.TITULOS.get(nome, ("", ""))[1]))
                continue
            for col in mud:
                quem.setdefault(col, []).append(titulo)
            linha.update(mud)
        return linha, quem

    linha, quem = passar(ligadas)
    out["linha"] = linha
    for col, titulos in quem.items():
        if _txt(linha.get(col)) != _txt(base.get(col)):
            out["mudou"][col] = {"antes": _txt(base.get(col)), "regras": titulos}
    opcionais = {n for n in todas if sugestoes.NIVEL[n] == "sugerida" and cfg["regras"][n].get("ativa", True)}
    if opcionais:
        com, quem2 = passar(ligadas | opcionais)
        for col, titulos in quem2.items():
            if _txt(com.get(col)) != _txt(linha.get(col)):
                sug = [t for t in titulos if t not in (quem.get(col) or [])]
                out["sugestoes"][col] = {"valor": _txt(com.get(col)), "regras": sug or titulos}
    return out


def _numero(col: str, valor: str) -> tuple[str, str]:
    """(como o NEXTT vai ler, alerta). O NEXTT le o PONTO como milhar e a virgula como decimal."""
    if not valor:
        return "", ""
    try:
        f = float(valor.replace(".", "").replace(",", "."))
    except ValueError:
        return valor, "“%s” não é um número: confira antes de transpor." % valor
    casas = "{:,.2f}".format(f).replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    lido = "R$ " + casas if col in DINHEIRO else (casas[:-3] if casas.endswith(",00") else casas) + "%"
    if "." in valor and "," not in valor:
        return lido, "Está escrito “%s”, com ponto. O NEXTT lê o ponto como milhar e vai gravar %s." % (valor, lido)
    return lido, ""


def _campos(sim: dict) -> list:
    linha, grupos, conhecidas = sim["linha"], [], {"Id"}
    nas_partes = {c for _, c, q, _ in VAGAS} | {q for _, c, q, _ in VAGAS}
    for titulo, cols in GRUPOS:
        campos = []
        for col, rotulo in cols:
            conhecidas.add(col)
            valor = _txt(linha.get(col))
            exibir, alerta = valor, ""
            if col in DINHEIRO or col == "Honorario_Percentual":
                exibir, alerta = _numero(col, valor)
            c = {"col": col, "rotulo": rotulo, "valor": valor, "exibir": exibir, "alerta": alerta, "dim": DIMENSAO.get(col)}
            if col in sim["mudou"]:
                c.update(antes=sim["mudou"][col]["antes"], regras=sim["mudou"][col]["regras"])
            if col in sim["sugestoes"]:
                c["sugestao"] = sim["sugestoes"][col]
            campos.append(c)
        grupos.append({"titulo": titulo, "campos": campos})
    fora = [{"col": k, "rotulo": k, "valor": _txt(v), "exibir": _txt(v), "alerta": "", "nao_vai": True}
            for k, v in linha.items()
            if k not in conhecidas and k not in nas_partes and k not in mapper.COLS_PROCESSOS and _txt(v)]
    if fora:
        grupos.append({"titulo": "Fora da planilha do NEXTT", "campos": fora})
    return grupos


def _pessoas(data: dict, row: dict, sim: dict, item: dict) -> list:
    out = []
    for papel, col, qual, lista in VAGAS:
        nome = _txt(sim["linha"].get(col))
        if not nome:
            continue
        cadastros = data.get(lista) or []
        # so por nome: o do cadastro, ou o que a analise de duplicidades achou no destino (_destino_nome). Nada de
        # adivinhar pela posicao - mostraria o CPF de outra pessoa debaixo deste nome.
        nomes = [_n(nome), _n(row.get(col))]
        cad = None
        for campo in ("nome_completo_razao_social", "_destino_nome"):
            for alvo in nomes:
                cad = next((c for c in cadastros if alvo and _n(c.get(campo)) == alvo), None)
                if cad is not None:
                    break
            if cad is not None:
                break
        conferido = lista in ((data.get("dedup") or {}).get("resumo") or {}) or any("_ja_existe" in c for c in cadastros)
        p = {"papel": papel, "nome": nome, "qualificacao": _txt(sim["linha"].get(qual)), "cadastro": [],
             "col": col, "col_qualificacao": qual}
        for chave in (col, qual):
            d = "nome" if chave == col else "qualificacao"
            if chave in sim["mudou"]:
                p["mudou_" + d] = sim["mudou"][chave]
            if chave in sim["sugestoes"]:
                p["sugestao_" + d] = sim["sugestoes"][chave]
        if cad is None:
            p.update(chave="sem_cadastro", rotulo="Só o nome",
                     detalhe="Não achei neste lote um cadastro com este nome. O processo cita o nome: confira se o destino tem alguém chamado exatamente assim.")
        elif cad.get("_ja_existe"):
            como = POR.get(cad.get("_match_por") or "")
            did = cad.get("_destino_id")
            onde = ("Cadastro %s do destino" % did) if did else "O destino já tem esta pessoa"
            p.update(chave="existe", rotulo="Já existe no destino",
                     detalhe=onde + ((" (%s)" % como) if como else "") + ". O processo é ligado a ele; os dados de lá não mudam.")
        elif conferido:
            p.update(chave="criar", rotulo="Será criada", detalhe="O cadastro abaixo é criado no destino.")
        else:
            p.update(chave="nao_conferido", rotulo="Ainda não conferida",
                     detalhe="Falta ver se o destino já tem esta pessoa (Análise de duplicidades). Se não tiver, é criada com os dados abaixo.")
        if cad is not None:
            pos = next(k for k, c in enumerate(cadastros) if c is cad)
            motivo = trava_cadastro(data, lista, pos)
            p["ficha"] = {"lista": lista, "pos": pos, "motivo": motivo, "nome": _txt(cad.get("nome_completo_razao_social")),
                          "campos": [] if motivo else [{"k": k, "rotulo": k.replace("_", " "), "valor": _txt(v)}
                                                       for k, v in cad.items() if not str(k).startswith("_")]}
        if cad is not None and not cad.get("_ja_existe"):
            p["cadastro"] = [{"rotulo": k.replace("_", " "), "valor": _txt(v)} for k, v in cad.items()
                             if not str(k).startswith("_") and k != "nome_completo_razao_social" and _txt(v)]
        out.append(p)
    return out


def _sem_vinculo(data: dict, row: dict, linha: dict, item: dict) -> tuple[list, list]:
    """(quem fica sem vinculo, quem conferir). A planilha tem duas vagas de cliente. Quem ficou de fora e' quem o cartao
    da origem tem e a linha nao cita; se os nomes nao fecham a conta (foram editados), nao aponta ninguem: lista todos."""
    nomes = [_txt(c.get("nome_completo_razao_social")) for c in (item.get("clientes") or [])]
    nomes = [x for x in nomes if x]
    if len(nomes) <= 2:
        return [], []
    vagas = {_n(f.get(c)) for f in (row, linha) for c in ("Cliente_01", "Cliente_02")} - {""}

    def citado(nome: str) -> bool:
        grafias = {_n(nome)} | {_n(c.get("_destino_nome")) for c in (data.get("clientes") or [])
                                if _n(c.get("nome_completo_razao_social")) == _n(nome) and c.get("_destino_nome")}
        return bool(grafias & vagas)

    fora = [x for x in nomes if not citado(x)]
    preenchidas = len([c for c in ("Cliente_01", "Cliente_02") if _txt(linha.get(c))])
    return (fora, []) if len(fora) == len(nomes) - preenchidas else ([], nomes)


def _do_processo(data: dict, row: dict) -> dict:
    rid = str(row.get("Id"))
    for c in data.get("consolidado") or []:
        if str((c.get("processo") or {}).get("Id")) == rid:
            return c
    return {}


def montar(data: dict, i: int = 0) -> dict:
    linhas = data.get("processos") or []
    gravadas = _gravadas(data)
    lista = [{"i": k, "id": _txt(r.get("Id")), "cnj": _txt(r.get("Numero_Processo_CNJ")), "cliente": _txt(r.get("Cliente_01")),
              "parte": _txt(r.get("Parte_Adversa_01")), "chave": _situacao(r, gravadas.get(k))["chave"]}
             for k, r in enumerate(linhas)]
    out = {"total": len(linhas), "i": 0, "lista": lista, "origem": _txt(data.get("origem")),
           "destino": _txt(data.get("destino")), "processo": None}
    if not linhas:
        return out
    i = max(0, min(int(i), len(linhas) - 1))
    row = linhas[i]
    item = _do_processo(data, row)
    sit = _situacao(row, gravadas.get(i))
    # as regras so' valem para o que ainda vai: linha gravada ou em envio sem resposta nao muda (/regras/aplicar)
    sim = _simular(data, row, item.get("proc_id"), rodam=sit["chave"] == "criar")

    avisos = [{"gravidade": "pergunta", "texto": t} for t in sim["perguntas"]]
    avisos += [{"gravidade": "aviso", "texto": "Uma regra do escritório falhou nesta linha: " + t} for t in sim["falhas"]]
    if sit["chave"] == "criar":
        r = incongruencias.verificar({"processos": [sim["linha"]]})
        avisos += [{"gravidade": a["gravidade"], "texto": a["detalhe"]} for a in r["achados"]
                   if a["regra"] != "numero_com_ponto"]          # esse aparece no proprio campo

    pid = item.get("proc_id")
    anexos = item.get("anexos") or (data.get("anexos") or {}).get(str(pid)) or []
    fichas = item.get("fichas") or (data.get("fichas") or {}).get(str(pid)) or []
    pessoas = _pessoas(data, row, sim, item)
    sem_vinculo, conferir_vinculo = _sem_vinculo(data, row, sim["linha"], item)
    aplicadas = data.get("regras_aplicadas") or []
    out["i"] = i
    out["processo"] = {
        "id_linha": _txt(row.get("Id")), "id_origem": _txt(pid), "cnj": _txt(sim["linha"].get("Numero_Processo_CNJ")),
        "situacao": sit, "grupos": _campos(sim), "pessoas": pessoas, "sem_vinculo": sem_vinculo, "conferir_vinculo": conferir_vinculo,
        "anexos": [{"nome": _txt(a.get("nomeArquivo")) or "(sem nome)", "tamanho": a.get("tamanhoArquivo")} for a in anexos],
        "fichas": [{"grupo": _txt(f.get("grupo")), "rotulo": _txt(f.get("rotulo")), "valor": _txt(f.get("valor"))} for f in fichas],
        "avisos": avisos,
        "edicao": {"motivo": trava_linha(data, i), "cru": {c: _txt(row.get(c)) for c in EDITAVEIS}},
        "regras_aplicadas_em": _txt(aplicadas[-1].get("quando")) if aplicadas else "",
    }
    return out

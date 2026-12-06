# -*- coding: utf-8 -*-
"""backend/teste_inss.py - cada campo do requerimento casa o formato que ele declara?

O QUE ESTE TESTE PROVA, E O QUE NAO PROVA

NAO prova que o extrator funciona em documento real. Nao ha' requerimento do INSS no
acervo deste projeto - 319 PDFs, todos RG, CPF, CNH e comprovante (conferido
2026-09-01). O extrator foi calibrado em 2026-08-19 contra documentos que nao estao
mais aqui.

PROVA uma coisa mais estreita e ainda assim util: que cada regex casa o formato que o
proprio codigo documenta ter visto no acervo. Isso pega a falha que ja aconteceu de
verdade e passou despercebida:

    o regex do CID procurava 'CID: M54.5'; o acervo escreve '(CID-10;M54.5)'.
    Nao casava nada. Nao gerava lixo, nao dava erro - so nao achava. Falha
    silenciosa, que so aparece quando alguem procura.

Um campo que nao casa nem o formato documentado esta' quebrado com certeza. Um que
casa pode ainda falhar no documento real - por isso o placar aqui e' um piso, nao um
atestado.

SEM PII. Os valores sao sinteticos. O CPF 111.444.777-35 tem digito verificador valido
de proposito: e' o unico jeito de exercitar o ramo de confianca 0.95 do extrator.
"""
from __future__ import annotations

import sys

sys.stdout.reconfigure(encoding="utf-8")

import extracao

# Montado a partir dos formatos que os comentarios de extracao.py registram ter visto
# no acervo - inclusive as armadilhas que eles descrevem: a continuacao de rotulo
# ('na data do afastamento') e o CID entre parenteses.
DOC = """PORTAL DE ATENDIMENTO INSS

PROTOCOLO DE REQUERIMENTO
1234567890123

Assunto: Indeferimento
Data de entrada: 15/03/2026

Interessados
CPF Nome Completo Data Nascimento Nome Completo da Mae
111.444.777-35 FULANO DE TAL SILVA 01/01/1970 MARIA DE TAL SILVA

Serviço: Benefício por Incapacidade Temporária
NB 1234567890
NIT: 123.45678.90-1

AGÊNCIA DA PREVIDÊNCIA SOCIAL DE FORTALEZA

Categoria do Trabalhador na data do afastamento
Empregado

Tipo de Incapacidade
Incapacidade temporária para o trabalho

Data de Início dos Sintomas 10/01/2026

Laudo medico apresentado (CID-10;M54.5) com atestado de 30 dias.
"""

# campo -> por que ele importa (o que quebra na peca se ele nao sair)
ESPERADOS = {
    "cpf_cnpj": "identifica o cliente e cruza com a planilha",
    "nome_completo_razao_social": "qualificacao na peticao",
    "data_de_nascimento": "qualificacao e idade minima de beneficio",
    "nome_mae": "desambigua homonimo",
    "_protocolo_inss": "numero que a peticao cita",
    "_der": "data de entrada do requerimento - marco da tese",
    "_nb": "numero do beneficio, identifica o processo administrativo",
    "_resultado_administrativo": "o indeferimento e' o fato que autoriza a acao",
    "_especie_beneficio": "define a especie pedida na peticao",
    "_agencia_inss": "competencia",
    "_categoria_segurado": "define o regime aplicavel",
    "_tipo_incapacidade": "define a especie pedida",
    "_cid": "fundamenta o laudo",
    "_data_inicio_sintomas": "marca a DII",
    "nit_pis_pasep": "vai para a ficha do cliente",
}

# O que NAO pode sair, porque ja saiu errado antes.
PROIBIDOS = {
    "_categoria_segurado": ["na data do afastamento", "calculada", "informada"],
}


def _sem_acento(t: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t)
                   if unicodedata.category(c) != "Mn")


def rodar(doc: str, rotulo: str) -> list:
    """Devolve a lista de falhas deste documento."""
    achados = extracao._extrair_requerimento_inss(doc)
    por_campo = {}
    for a in achados:
        por_campo.setdefault(a["campo"], []).append(a)
    print()
    print("--- %s: %d achados, %d campos ---" % (rotulo, len(achados), len(por_campo)))
    falhas = []
    for campo, porque in ESPERADOS.items():
        hits = por_campo.get(campo) or []
        if not hits:
            print("   MUDO  %-28s  %s" % (campo, porque))
            falhas.append("%s: campo mudo %s" % (rotulo, campo))
        else:
            print("   ok    %-28s  conf %.2f" % (campo,
                                                 max(h["confianca"] for h in hits)))
    for campo, proibidos in PROIBIDOS.items():
        for h in (por_campo.get(campo) or []):
            for pr in proibidos:
                if pr in str(h["valor"]).lower():
                    print("   LIXO  %s capturou %r" % (campo, pr))
                    falhas.append("%s: lixo em %s" % (rotulo, campo))
    cpf = (por_campo.get("cpf_cnpj") or [{}])[0]
    if cpf and cpf.get("confianca", 0) < 0.90:
        print("   FRACO CPF valido saiu com conf %.2f" % cpf["confianca"])
        falhas.append("%s: confianca do CPF" % rotulo)
    for campo, hits in por_campo.items():
        if len({str(h["valor"]).strip().lower() for h in hits}) > 1:
            print("   BRIGA %s saiu com valores diferentes no mesmo documento" % campo)
            falhas.append("%s: valores divergentes em %s" % (rotulo, campo))
    return falhas


def main() -> int:
    print("=" * 88)
    print("REQUERIMENTO INSS - cada campo casa o formato que declara?")
    print("=" * 88)
    falhas = rodar(DOC, "como o portal emite (com acento)")
    # A MESMA aferição sobre o texto sem acento. Nao e' capricho: a extracao de
    # texto do PDF as vezes entrega a letra pelada, e um rotulo com acento no regex
    # deixa de casar - o campo some sem avisar. Se esta rodada acusar campo mudo, o
    # extrator depende de acento para achar aquele campo.
    falhas += rodar(_sem_acento(DOC), "como o PDF as vezes entrega (sem acento)")
    print()
    print("=" * 88)
    if falhas:
        print("REPROVADO - %d problema(s):" % len(falhas))
        for f in falhas:
            print("   - %s" % f)
    else:
        print("APROVADO - os %d campos casam nas DUAS formas." % len(ESPERADOS))
        print("Isso e' um PISO: nao substitui aferir contra requerimento real, que")
        print("este projeto nao tem em disco.")
    print("=" * 88)
    return 1 if falhas else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Geracao dos .xlsx de import a partir dos templates oficiais do NEXTT.

Estrategia: carregar o template (template_clientes.xlsx / template_processos.xlsx),
usar a LINHA 1 do template como fonte-de-verdade dos cabecalhos (preserva nomes
exatos, inclusive o typo 'Data_Pescricao'), limpar as linhas de exemplo e escrever
as linhas mapeadas casando por nome de cabecalho.
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

import config
import mapper

# --- Onde ficam os templates (corrigido 2026-08-07, ERR-043) ----------------
#  ANTES:  TEMPLATES_DIR = config.ROOT.parent
#  com o comentario "um nivel acima de transpositor/ (pasta Transposicao de
#  dados)". Essa arvore deixou de existir: em 2026-08-05 a pasta foi renomeada
#  e ACHATADA de "Transposição de dados/transpositor/" para "TRANSPOSITOR DE
#  DADOS/" (ERR-041). Com um nivel a menos, ROOT.parent passou a apontar pra
#  docs/referencias/ - e o gerar-xlsx morria em FileNotFoundError.
#
#  Agora os templates moram DENTRO do sistema (templates/), que e' o unico
#  lugar que sobrevive a mover, renomear e copiar a pasta pra outra maquina.
#  A lista existe pra achar tambem quem tenha o arquivo no formato antigo.
_CANDIDATOS = (
    config.ROOT / "templates",   # oficial a partir de 2026-08-07
    config.ROOT,                 # solto na raiz do sistema
    config.ROOT.parent,          # arvore antiga (pre-achatamento)
)


def _achar_template(nome: str) -> Path:
    for pasta in _CANDIDATOS:
        p = pasta / nome
        if p.exists():
            return p
    # Nao existe em lugar nenhum: devolve o caminho OFICIAL pra mensagem de erro
    # apontar onde o arquivo deveria estar, em vez de um caminho herdado.
    return _CANDIDATOS[0] / nome


TEMPLATES_DIR = _CANDIDATOS[0]
TEMPLATE_CLIENTES = _achar_template("template_clientes.xlsx")
TEMPLATE_PROCESSOS = _achar_template("template_processos.xlsx")
OUT_DIR = config.DATA_DIR / "sessions"


def _headers(ws) -> list[str]:
    return [(c.value if c.value is not None else "") for c in ws[1]]


def _preencher(template_path: Path, rows: list[dict], cols_esperadas: list[str],
              out_name: str) -> tuple[Path, list[str]]:
    # Erro legivel em vez do FileNotFoundError cru do openpyxl. O sintoma que
    # chegou ao Felipe foi "erro ao solicitar a transposicao", sem dizer o que
    # faltava - e a pista (um caminho errado, herdado da arvore antiga) so
    # aparecia no traceback do servidor, que ninguem le.
    if not template_path.exists():
        raise FileNotFoundError(
            f"template '{template_path.name}' nao encontrado. Procurei em: "
            + " | ".join(str(p) for p in _CANDIDATOS)
            + ". Coloque o template oficial do NEXTT em "
            + str(_CANDIDATOS[0])
        )
    wb = load_workbook(template_path)
    ws = wb.active
    headers = _headers(ws)

    # drift de cabecalho (template mudou em relacao ao mapper) -> avisa, nao quebra
    avisos = []
    set_tpl, set_map = set(h for h in headers if h), set(cols_esperadas)
    if set_tpl != set_map:
        faltam = set_map - set_tpl
        sobram = set_tpl - set_map
        if faltam:
            avisos.append(f"cabecalhos no mapper ausentes no template: {sorted(faltam)}")
        if sobram:
            avisos.append(f"cabecalhos no template nao mapeados: {sorted(sobram)}")

    # limpa linhas de exemplo (tudo abaixo do cabecalho)
    if ws.max_row > 1:
        ws.delete_rows(2, ws.max_row - 1)

    # escreve casando por nome de cabecalho do TEMPLATE
    for i, row in enumerate(rows, start=2):
        for col_idx, h in enumerate(headers, start=1):
            if not h:
                continue
            ws.cell(row=i, column=col_idx, value=row.get(h, ""))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / out_name
    wb.save(out)
    return out, avisos


def gerar_clientes_xlsx(rows: list[dict], nome: str = "import_clientes.xlsx"):
    return _preencher(TEMPLATE_CLIENTES, rows, mapper.COLS_CLIENTES, nome)


def gerar_processos_xlsx(rows: list[dict], nome: str = "import_processos.xlsx"):
    """A coluna `Id` da planilha vai VAZIA. Nela o NEXTT espera o id do processo no SISTEMA
    (vazio = cria um novo com o proximo id): mandar 1..N faz o destino responder "ID 1 ja
    cadastrado no sistema" e reprovar a linha (medido 2026-11-12 no apresentacao, processo
    11000: Id=1 reprovou; Id vazio e Id alto passaram). O `Id` da SESSAO (1..N) continua servindo
    para ligar linha, cartao consolidado e previa - so nao viaja na planilha."""
    rows = [{**r, "Id": None} for r in rows]
    return _preencher(TEMPLATE_PROCESSOS, rows, mapper.COLS_PROCESSOS, nome)

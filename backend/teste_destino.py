# -*- coding: utf-8 -*-
"""teste_destino.py - o DESTINO deixou de ser fixo (rrodrigues) e passou a ser da sessao.
OFFLINE: nao toca em NEXTT nenhum nem grava arquivo de regra.

Rodar:  python teste_destino.py   (de dentro de backend/)

O que prova:
  - 'aceita_destino' e' a trava de escrita por ambiente: so o rrodrigues vem liberado, e o campo
    explicito no tenants.json manda sobre o papel antigo;
  - os overrides globais (Unidade 'MATRIZ SOBRAL', Advogados...) sao do ESCRITORIO rrodrigues e so
    valem nele - em outro destino gravariam o cadastro de um escritorio no outro;
  - o VOCABULARIO PADRAO e' o do rrodrigues para todos os ambientes: o mapa curado e os atalhos do
    mapper (EM MESA -> ADMIN/JUDICIAL, ATIVO -> RECLAMANTE) levam qualquer origem a ele, seja qual
    for o destino;
  - cada destino tem o proprio arquivo de regras, aplicado POR CIMA do padrao (camada 2): o padrao
    -> termo que aquele destino ja usa.
"""
from __future__ import annotations

import copy
import sys

sys.stdout.reconfigure(encoding="utf-8")

import config  # noqa: E402
import decisoes  # noqa: E402
import mapper  # noqa: E402
from vocabulario import Vocabulario  # noqa: E402

FALHAS = []


def confere(nome, cond, detalhe=""):
    print(("  ok   " if cond else "  FALHA ") + nome + ((" - " + str(detalhe)) if detalhe and not cond else ""))
    if not cond:
        FALHAS.append(nome)


print("trava de escrita por ambiente")
salvo = copy.deepcopy(config.TENANTS)
try:
    config.TENANTS["x_origem"] = {"papel": "origem", "slug": "x"}
    config.TENANTS["x_destino"] = {"papel": "destino", "slug": "y"}
    config.TENANTS["x_liberado"] = {"papel": "origem", "slug": "z", "aceita_destino": True}
    config.TENANTS["x_bloqueado"] = {"papel": "destino", "slug": "w", "aceita_destino": False}
    confere("origem sem o campo: nao recebe", config.aceita_destino("x_origem") is False)
    confere("papel 'destino' sem o campo: recebe (comportamento de sempre)", config.aceita_destino("x_destino") is True)
    confere("campo explicito liga um 'origem'", config.aceita_destino("x_liberado") is True)
    confere("campo explicito desliga ate um 'destino'", config.aceita_destino("x_bloqueado") is False)
    confere("o destino padrao vem liberado", config.aceita_destino(config.DESTINO) is True)
    confere("ambiente inexistente nao recebe", config.aceita_destino("nao_existe") is False)

    print("overrides")
    nativo = config.overrides_para("seeaconce")
    confere("destino nativo: tem os globais (Unidade/Advogados)", "Unidade" in nativo and "Advogados" in nativo, nativo)
    confere("destino nativo explicito == implicito", config.overrides_para("seeaconce", config.DESTINO) == nativo)
    confere("OUTRO destino: nao herda os globais do rrodrigues (so a Equipe vazia)", config.overrides_para("rrodrigues", "x_liberado") == {"Equipe_Processo": ""})
    config.TENANTS["x_liberado"]["overrides_destino"] = {"Unidade": "SEDE FORTALEZA", "_nota": "x"}
    confere("outro destino: so o que ele declara (ignora '_*')",
            config.overrides_para("rrodrigues", "x_liberado") == {"Equipe_Processo": "", "Unidade": "SEDE FORTALEZA"})
finally:
    config.TENANTS.clear()
    config.TENANTS.update(salvo)

print("regras por destino")
confere("destino nativo -> arquivo de sempre", decisoes._path(None).name == "decisoes_vocabulario.json"
        and decisoes._path(config.DESTINO).name == "decisoes_vocabulario.json")
confere("outro destino -> arquivo proprio", decisoes._path("seeaconce").name == "decisoes_vocabulario__seeaconce.json")
confere("nome de ambiente nao escapa da pasta config", decisoes._path("../../x").parent == decisoes._DIR)
confere("destino sem arquivo: sem regras (nao herda as do rrodrigues)", decisoes.como_mapa("ambiente_sem_regras") == {}
        and decisoes.listar("ambiente_sem_regras") == [])

print("vocabulario (padrao rrodrigues + camada do destino)")
nat = Vocabulario()
outro = Vocabulario(destino="seeaconce")
confere("nativo carrega o mapa curado", nat.nativo is True and bool(nat._map))
confere("outro destino TAMBEM usa o mapa curado (e' o padrao)", outro.nativo is False and outro._map == nat._map)
dim, termo, alvo = next((d, k, v) for d, m in nat._map.items() if isinstance(m, dict)
                        for k, v in m.items() if not k.startswith("_") and v)
confere("o mesmo termo de origem vai ao mesmo termo padrao em qualquer destino",
        nat.reconciliar(dim, termo) == outro.reconciliar(dim, termo) == alvo, (dim, termo, alvo))
confere("termo desconhecido passa como veio", outro.reconciliar("tipo_acao", "QUALQUER COISA") == "QUALQUER COISA")
outro._decisoes_destino = {"unidade": {"MATRIZ SOBRAL": "SUBSEDE SOBRAL"}, "vara": {"VARA X": ""}}
confere("camada 2: o padrao vira o termo que o destino usa", outro.reconciliar("unidade", "matriz sobral") == "SUBSEDE SOBRAL")
confere("camada 2: 'ignorar' deixa em branco so naquele destino", outro.reconciliar("vara", "VARA X") == "")
confere("a camada do destino NAO vaza para o destino padrao", nat.reconciliar("unidade", "MATRIZ SOBRAL") == "MATRIZ SOBRAL")

print("mapper: os atalhos levam a ORIGEM ao padrao, em qualquer destino")
detalhe = {
    "processo": {"numero": "9417273-34.2026.5.07.0002", "descricaoSituacao": "EM MESA",
                 "descricaoTipoAcao": "RECLAMACAO TRABALHISTA"},
    "clientes": [{"descricaoPessoa": "FULANO", "descricaoProcessoQualificacaoPartes": "ATIVO"}],
    "partesContrarias": [{"descricaoPessoa": "EMPRESA", "descricaoProcessoQualificacaoPartes": "PASSIVO"}],
}
outro._decisoes_destino = {}
rn = mapper.map_processo(detalhe, nat)
ro = mapper.map_processo(detalhe, outro)
confere("EM MESA com CNJ vira EM MESA JUDICIAL", rn["Situacao"] == "EM MESA JUDICIAL", rn["Situacao"])
confere("ATIVO vira RECLAMANTE (trabalhista)", rn["Qualificacao_do_Cliente_01"] == "RECLAMANTE", rn["Qualificacao_do_Cliente_01"])
confere("outro destino recebe o MESMO padrao", all(rn[k] == ro[k] for k in ("Situacao", "Qualificacao_do_Cliente_01",
        "Qualificacao_Parte_Adversa_01", "Tipo_Acao")), {k: (rn[k], ro[k]) for k in ("Situacao", "Qualificacao_do_Cliente_01")})
outro._decisoes_destino = {"situacao": {"EM MESA JUDICIAL": "EM MESA"}}
confere("regra do destino vem POR CIMA do padrao", mapper.map_processo(detalhe, outro)["Situacao"] == "EM MESA")

print("liberacao so onde grava (buscar/previa/dedup so LEEM o destino)")
import os  # noqa: E402

from fastapi import HTTPException  # noqa: E402

import app  # noqa: E402

os.environ["NEXTT_TOKEN_X_SOLEITURA"] = "token-de-teste"
config.TENANTS["x_soleitura"] = {"papel": "origem", "slug": "x", "descricao": "teste", "aceita_destino": False}
try:
    confere("destino nao liberado: LER passa", app._checar_destino("x_soleitura", escrita=False) == "x_soleitura")

    def barra(**kw):
        try:
            app._checar_destino("x_soleitura", **kw)
            return False
        except HTTPException as e:
            return e.status_code == 400 and "liberado" in str(e.detail)
    confere("destino nao liberado: GRAVAR/ENVIAR e' barrado (validar, importar, lotes)", barra() and barra(escrita=True))
    config.TENANTS["x_soleitura"]["aceita_destino"] = True
    confere("liberado: grava", app._checar_destino("x_soleitura") == "x_soleitura")
finally:
    config.TENANTS.pop("x_soleitura", None)
    os.environ.pop("NEXTT_TOKEN_X_SOLEITURA", None)
try:
    app._checar_destino("nao_existe", escrita=False)
    confere("destino inexistente e' recusado ate para ler", False)
except HTTPException:
    confere("destino inexistente e' recusado ate para ler", True)

print("gravar clientes: o corpo leva idTipoPessoa (sem ele o NEXTT responde 'Tipo de pessoa e obrigatorio')")
from nextt_api import NexttClient, NexttError  # noqa: E402


class _Captura(NexttClient):
    def __init__(self):
        self.enviado = None
        self.slug = "x"

    def _req(self, metodo, caminho, **kw):
        self.enviado = (metodo, caminho, kw.get("json"))
        return {"success": True}


c = _Captura()
c.commit_cliente_excel(10)
confere("cliente -> idTipoPessoa 1", c.enviado[2] == {"idAnexo": 10, "idTipoPessoa": 1}, c.enviado)
c.commit_cliente_excel(10, "partes_adversas")
confere("parte adversa -> idTipoPessoa 2", c.enviado[2] == {"idAnexo": 10, "idTipoPessoa": 2}, c.enviado)
try:
    c.commit_cliente_excel(10, "advogados")
    confere("tipo desconhecido e' recusado", False)
except NexttError:
    confere("tipo desconhecido e' recusado", True)

print()
if FALHAS:
    print("FALHOU: %d -> %s" % (len(FALHAS), "; ".join(FALHAS)))
    sys.exit(1)
print("tudo certo")

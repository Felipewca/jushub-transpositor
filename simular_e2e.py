"""Simulacao E2E do Transpositor NEXTT.

Migra um processo REAL do rrodrigues para o proprio rrodrigues, so para validar a
cadeia ponta-a-ponta. Fonte = dados REAIS capturados nos HARs (replay offline,
sem token). Roda os modulos de PRODUCAO (mapper, vocabulario, xlsx_io, fichas).

Token-aware: se NEXTT_TOKEN_RRODRIGUES estiver no .env, faz tambem o
upload + Validar AO VIVO (PARA ANTES DO COMMIT - nao escreve nada em producao).

Uso:  python simular_e2e.py
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

import config          # noqa: E402
import mapper          # noqa: E402
import xlsx_io         # noqa: E402
import fichas          # noqa: E402
from vocabulario import Vocabulario  # noqa: E402

PASTA = ROOT.parent  # "Transposicao de dados"
HAR_PROC = PASTA / "v2.nexttjuridico.com.br (processo).har"
HAR_FICHAS = Path("C:/Users/felip/OneDrive/Desktop/v2.nexttjuridico.com.br (fichas personalizadas).har")
PROC_ID = 10216


def br(t=""):
    print(t)


def titulo(t):
    br("\n" + "=" * 68)
    br("  " + t)
    br("=" * 68)


def carregar_har(path):
    return json.load(open(path, encoding="utf-8"))["log"]["entries"]


def achar(entries, method, contains):
    for e in entries:
        r = e["request"]
        if r["method"] == method and contains in r["url"]:
            txt = e["response"].get("content", {}).get("text")
            if txt:
                try:
                    return json.loads(txt)
                except ValueError:
                    return txt
    return None


# === ETAPA 1 — READ (replay do HAR, dados reais do rrodrigues) ===============
titulo("ETAPA 1/5 - LEITURA (replay do HAR real, processo %d)" % PROC_ID)
if not HAR_PROC.exists():
    br("ERRO: HAR de processo nao encontrado em %s" % HAR_PROC)
    sys.exit(1)
entries = carregar_har(HAR_PROC)
item = achar(entries, "GET", "/Processo/Item/rrodrigues/%d" % PROC_ID)
if not item:
    br("ERRO: Processo/Item/%d nao achado no HAR" % PROC_ID)
    sys.exit(1)
detalhe = item["object"]
proc = detalhe["processo"]
anexos = achar(entries, "GET", "/ProcessoAnexoNew/rrodrigues/%d" % PROC_ID) or []

cli0 = (detalhe.get("clientes") or [{}])[0]
adv0 = (detalhe.get("advogados") or [{}])[0]
br("Processo ........: id=%s  CNJ=%r  situacao=%s  unidade=%s" % (
    proc.get("id"), proc.get("numero"), proc.get("descricaoSituacao"), proc.get("descricaoUnidade")))
br("Cliente .........: %s (%s)" % (cli0.get("descricaoPessoa"), cli0.get("descricaoProcessoQualificacaoPartes")))
br("Parte adversa ...: %s" % ((detalhe.get("partesContrarias") or [{}])[0].get("descricaoPessoa")))
br("Advogado ........: %s (OAB %s)" % (adv0.get("razaoSocial"), adv0.get("oab")))
br("Anexos ..........: %d (%s)" % (len(anexos), ", ".join(a["anexo"]["nomeArquivo"] for a in anexos) or "-"))


# === ETAPA 2 — MAP (modulos de producao) =====================================
titulo("ETAPA 2/5 - MAPEAMENTO (mapper de producao)")
vocab = Vocabulario()
prow = mapper.map_processo(detalhe, vocab, id_linha=1)
# cliente do processo: so a projecao (cpf/endereco viriam de Pessoa/Item ao vivo)
crow_proc = mapper.map_cliente({"tipoPessoa": "", "razaoSocial": cli0.get("descricaoPessoa", "")}, vocab)
# validacao do mapeamento COMPLETO de cliente usando um Pessoa real e cheio (o advogado)
crow_full = mapper.map_cliente(adv0, vocab)

br("-- Linha de PROCESSO (35 colunas) - nao-vazias --")
for k, v in prow.items():
    if v not in ("", None):
        br("   %-28s = %s" % (k, v))

br("\n-- Linha de CLIENTE (validacao do mapeador completo, usando Pessoa real do advogado) --")
for k in ("tipo_de_pessoa", "nome_completo_razao_social", "cpf_cnpj", "rg_inscricao_estadual",
          "data_de_nascimento", "uf", "cidade", "logradouro", "email", "telefone_1"):
    br("   %-28s = %s" % (k, crow_full.get(k)))


# === ETAPA 3 — VOCABULARIO / ROUND-TRIP ======================================
titulo("ETAPA 3/5 - ROUND-TRIP DE VOCABULARIO (rrodrigues -> rrodrigues)")
vocab_fields = {
    "Situacao": prow["Situacao"], "Tipo_Acao": prow["Tipo_Acao"], "Unidade": prow["Unidade"],
    "Comarca": prow["Comarca"], "Vara": prow["Vara"], "Tribunal": prow["Tribunal"],
    "Etapa": prow["Etapa"], "Qualificacao_do_Cliente_01": prow["Qualificacao_do_Cliente_01"],
}
br("Como origem == destino, estes termos JA EXISTEM no cadastro do destino;")
br("o Validar do NEXTT deve reportar ZERO 'novos termos' (fidelidade do mapeamento):")
for k, v in vocab_fields.items():
    if v:
        br("   %-28s = %s" % (k, v))


# === ETAPA 4 — FICHAS (modelo de 2 camadas) ==================================
titulo("ETAPA 4/5 - FICHAS PERSONALIZADAS")
if HAR_FICHAS.exists():
    fe = carregar_har(HAR_FICHAS)
    forms_obrig = achar(fe, "GET", "/ItensObrigatorioProcesso/rrodrigues/%d/0" % PROC_ID)
    forms = (forms_obrig or {}).get("object", [])
    valores = achar(fe, "POST", "/ListaFichaPorProcesso/rrodrigues/%d" % PROC_ID)

    # client de replay: serve campos do catalogo a partir do HAR
    class ReplayClient:
        def campos_cached(self, fid):
            r = achar(fe, "GET", "/PorFormularioPersonalizado/rrodrigues/%d" % fid)
            return (r or {}).get("object", []) or []

    br("Formularios aplicaveis ao processo: %s" % ([f.get("descricao") for f in forms] or "-"))
    campos_cat = ReplayClient().campos_cached(forms[0]["id"]) if forms else []
    br("Catalogo do formulario '%s': %d campos definidos. Ex.:" % (
        (forms[0].get("descricao") if forms else "-"), len(campos_cat)))
    for c in sorted(campos_cat, key=lambda x: x.get("ordem", 0))[:5]:
        br("   - %-32s [%s]" % (c.get("nomeCampo"), c.get("tipoCampo")))
    montado = fichas.montar(valores, forms, ReplayClient(), PROC_ID)
    br("Valores PREENCHIDOS no processo %d: %d  (%s)" % (
        PROC_ID, len(montado), "vazio neste processo - normal" if not montado else "ok"))
else:
    br("(HAR de fichas nao encontrado no Desktop - pulando a parte do catalogo)")


# === ETAPA 5 — GERAR XLSX + (opcional) VALIDAR AO VIVO =======================
titulo("ETAPA 5/5 - GERACAO DOS XLSX + DISTRIBUICAO")
pp, av_p = xlsx_io.gerar_processos_xlsx([prow], "SIM_%d_processos.xlsx" % PROC_ID)
pc, av_c = xlsx_io.gerar_clientes_xlsx([crow_proc], "SIM_%d_clientes.xlsx" % PROC_ID)
br("xlsx de PROCESSO gerado: %s  (drift de template: %s)" % (pp, av_p or "nenhum"))
br("xlsx de CLIENTE  gerado: %s  (drift de template: %s)" % (pc, av_c or "nenhum"))

# reabre e confirma a linha
from openpyxl import load_workbook  # noqa: E402
wb = load_workbook(pp); ws = wb.active
hdr = [c.value for c in ws[1]]
i_sit = hdr.index("Situacao")
br("Confirmacao: xlsx[linha2][Situacao] = %r  (esperado %r)" % (ws.cell(2, i_sit + 1).value, prow["Situacao"]))

tok = config.token("rrodrigues")
if tok:
    titulo("ETAPA 5b - VALIDACAO AO VIVO (token presente; PARA antes do commit)")
    from nextt_api import NexttClient, NexttError
    try:
        dest = NexttClient("rrodrigues")
        if not dest.valida_login():
            br("Token invalido/expirado - pulando live.")
        else:
            idA = dest.upload_anexo(str(pp))
            res = dest.validar_processo_excel(idA)
            from vocabulario import avisos_para_novos_termos
            novos = avisos_para_novos_termos(res.get("avisos", []))
            br("Validar (processo): registrosValidos=%s registrosComErro=%s" % (
                res.get("registrosValidos"), res.get("registrosComErro")))
            br("Novos termos que o NEXTT criaria: %d (esperado 0 num round-trip rrodrigues->rrodrigues)" % len(novos))
            for n in novos:
                br("   - %s: %s" % (n.get("coluna"), n.get("termos")))
            br(">>> PAROU AQUI (nao foi chamado o commit DadosProcessoExcel). Nada escrito.")
    except NexttError as e:
        br("Falha no live: %s" % e)
else:
    titulo("ETAPA 5b - VALIDACAO AO VIVO (PULADA)")
    br("Sem NEXTT_TOKEN_RRODRIGUES no .env. Para fechar o ponta-a-ponta REAL:")
    br("  1. cole o token em config/.env  (NEXTT_TOKEN_RRODRIGUES=...)")
    br("  2. rode de novo: python simular_e2e.py")
    br("  -> ele fara upload + Validar de verdade e PARA antes do commit (nao escreve).")

titulo("RESUMO")
br("Cadeia validada offline com dados REAIS: LER(HAR) -> MAPEAR -> VOCABULARIO -> FICHAS -> XLSX.")
br("Falta so o trecho de rede (upload+Validar+commit), que roda com 1 token (Etapa 5b).")
br("Artefatos: %s" % (config.DATA_DIR / "sessions"))

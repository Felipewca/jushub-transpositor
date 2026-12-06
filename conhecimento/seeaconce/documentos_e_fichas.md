# SEEACONCE — documentos anexados e fichas (origem)

Medido em 45 processos que têm correspondente comprovado no rrodrigues (2026-11-18).

## 1. Anexos do processo (o que o sindicato junta)

- **Mediana de 10 anexos por processo** (447 no total; só 1 processo sem anexo). Extensões: **pdf 73%**, docx 16%, jpeg/jpg/png 11%.
  Tamanho mediano **182 KB**; muitos PDFs são **consolidações** ("DOCS PROCESSO", "KIT PROCURAÇÃO").
- **O que há (por classe de nome):**

| Documento | Presença (ocorrências em 45 processos) |
|---|---|
| Prints/imagens de WhatsApp, fotos | 44 |
| Extrato do FGTS | 39 |
| Procuração (isolada ou "KIT PROCURAÇÃO") | 32 |
| Contrato de honorários | 26 |
| RG / CNH / "RG E CPF" | 21 |
| Holerite / folha de pagamento | 17 |
| Comprovante de residência | 15 |
| CTPS (digital) | 13 |
| TRCT / rescisão | 10 |
| CNIS / PPP / benefício (previdenciário) | 2 |
| outros (inclui `DOCS PROCESSO` consolidado) | 222 |

- **Padrões de nome:** `DOCS PROCESSO` (consolidado), `KIT PROCURAÇÃO`, `COMPROVANTE DE RESIDÊNCIA`, `CTPS DIGITAL`, `RG E CPF`,
  `EXTRATO DE FGTS`, `FOLHA DE PAGAMENTO`, `WHATSAPP IMAGE <data>`, `DOC<n>`. Muitos nomes trazem **nome de pessoa** — nunca copiar
  nome de arquivo para texto livre.
- Para o escritório o conjunto mínimo que importa (a **autuação**): **RG/CPF/CNH, comprovante de residência, CTPS, TRCT, holerites,
  extrato do FGTS** + as três peças assinadas (procuração, contrato, declaração de hipossuficiência). Ver `rrodrigues/documentos.md`.

## 2. Fichas personalizadas

- Formulários na origem: **`ANÁLISE GERAL`** e **`TRABALHISTA`**.
- **41 dos 45 processos** têm a ficha `TRABALHISTA` preenchida, com 14 campos: `Função`, `Motivo da dispensa`, `Salário`, `CCT/ACT`,
  `Admissão formal`, `Horário de trabalho`, `Demissão`, `Aviso prévio`, `Intervalo intrajornada`, `Dados complementares` (rich text),
  `Cidade onde trabalhou`, `Jornada`, `Posto de Serviço`, `Admissão informal`.
- No rrodrigues essa ficha se chama **`D. TRABALHO`** e tem os **mesmos campos** (com pequenas mudanças de rótulo:
  `Cidade onde trabalhou` → `Cidade/Uf onde trabalhou`; caixa de `Horário de Trabalho`, `Aviso Prévio`). **Não é a mesma coisa que a
  ANÁLISE GERAL**, que o escritório cria em **todo** processo (`CIDADE/UF DO ATENDIMENTO`, `HÁ NECESSIDADE DE TESTEMUNHA? QUANTAS?`).
- Regra para transposição de ficha: **`TRABALHISTA` (origem) → `D. TRABALHO` (destino)**; casar campo por rótulo normalizado, com
  os apelidos acima; `ANÁLISE GERAL` o escritório preenche.

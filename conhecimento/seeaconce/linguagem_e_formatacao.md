# SEEACONCE — linguagem e formatação dos dados (origem)

## 1. Observações do processo

- **483 processos (62%)** têm observação; **100% em rich text (HTML)** e 79% com entidades (`&ccedil;`, `&atilde;`, `&nbsp;`).
  Mediana de **291 caracteres**, p90 de **1.593** — há textos longos que são **petição colada** no campo.
- **Caixa:** 45% do acervo em MAIÚSCULAS (74% nos casos que o escritório assumiu); o resto é caixa mista.
- **Estrutura típica (atendimento → pedido):** narrativa do fato em 1ª/3ª pessoa ("ALEGA O AUTOR QUE…", "RELATA…", "INFORMA…"),
  depois **lista de pedidos numerada**:
  `FACE AO EXPOSTO REQUER:` (44 textos) → `1- VERBAS RESCISÓRIAS.` → `2- MULTA DOS 40 % DE FGTS.` → `3- MULTA DO 477 CLT E 467 CLT.`
- **Frases-padrão recorrentes** (boilerplate do atendimento): `EM FASE DE EXECUÇÃO` (13), `NÃO RECEBEU NENHUM VALOR.` (10),
  `COM A REDUÇÃO DE AVISO PRÉVIO DE 7 DIAS CORRIDOS.` (11), `CANCELAR ATENDIMENTO POIS ESSE …` (7), `PROCESSO EM FASE DE …`.
- **Dado de contato dentro do texto:** frases que **começam** com `TELEFONE` (39) e `EMAIL`; também `OBS` (29) com recado interno
  do atendente. Dado de atendimento: não deve ser levado para o destino.
- **Frequência de elementos:** 31% citam data `dd/mm/aa`; 11% citam valor `R$`; 5% citam CNJ; 31% têm verbo de providência (`COBRAR`, `REQUER`).
- Vocabulário mais frequente: `FGTS`, `MULTA`, `CLT`, `CCT`, `COBRAR`, `AVISO`, `CARTA`, `VERBAS`, `TRCT`, `CTPS`, `SALDO`, `FUNÇÃO`, `INSS`, `LTDA`.

## 2. Nomes e cadastros

| Item | Formato na origem |
|---|---|
| Nome de pessoa / razão social | **MAIÚSCULAS**, 100%; acento em 15% dos clientes, 42% das partes |
| CPF / CNPJ | **só dígitos** (`11 dígitos` / `14`), 0% com máscara; **100% dos documentos preenchidos são válidos** |
| Telefone | só dígitos, 10–11 posições |
| CEP | misto: `##.###-###` (~87%) e `########` (~13%) |
| Data de nascimento | ISO `AAAA-MM-DDT00:00:00` (a planilha pede `dd/mm/aaaa`) |
| RG | só dígitos na maioria; alguns com máscara (`###.###.###-##`, `##########-#`) |
| Cidade | objeto com `nome` e `codIbge` (UF sai do código IBGE) |
| Advogado | `NOME - OAB/UF número` |
| Número do processo | CNJ `#######-##.####.#.##.####` (493), 4 em outro formato (administrativo/legado) |

Cliente: documento 95% · nascimento 54% (85% nos que viraram caso) · RG 74% · estado civil 96% · nacionalidade 96% · profissão 89% ·
sexo 72% · telefone 100% · e-mail 54% · nome da mãe 33% · nome do pai 26% · NIT/PIS 2%.
Parte adversa (PJ): documento 86–100% · CEP/endereço ~94% · telefone ~48% · nome fantasia 68%.

Nomes de partes adversas: PJ em 73% dos casos; padrões de grafia **sem padronização** (`CRIART …`, `SERVNAC …`, `MM …`, `ATD …`,
`FAZ …`, `INSS` e `INSTITUTO NACIONAL DO SEGURO SOCIAL` coexistem) — risco de **duplicidade** no destino se não casar por CNPJ.

## 3. O que esta origem NÃO escreve

Rito processual, sistema judicial (PJe etc.), valor da causa, número administrativo (0,8%), prescrição (0,3%) e etapa (1,4%) —
campos que o escritório preenche ou precisa preencher.

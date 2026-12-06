# SINTRACONDCE — perfil e organização do acervo (origem)

Sindicato dos trabalhadores em condomínios (porteiros, zeladores etc.) de Fortaleza/CE. É **origem**, mas de natureza diferente do
SEEACONCE: **a maior parte do acervo é ação coletiva do próprio sindicato contra condomínios** (descumprimento de CCT), e só uma
parte são casos individuais de trabalhador. Medido em 2026-11-18 (acervo inteiro: 66 processos; 45 pares com o rrodrigues).

## 1. Tamanho e idade

- **66 processos**, todos ativos, abertos em **2025 (9) e 2026 (57)**; **27 clientes** e **9.402 partes adversas**.
- As 9.402 partes adversas são **condomínios cadastrados em carga única** (9.396 em 2026; 100% pessoa jurídica com CNPJ válido, sem
  telefone) — é um **catálogo de condomínios**, não de partes de processo. Só ~66 estão em uso.
- Cadastro por **3 usuários** (o maior, 58%). Equipe de 2 atendentes + o escritório.
- **85% do acervo (56 de 66) já tem caso correspondente no rrodrigues** (47 achados pela referência escrita no texto, 15 por CNJ,
  alguns pelos dois). No destino 60% desses estão em `ESPERA` ou `AGUARDANDO AMADURECIMENTO DO PROCESSO`: o escritório abriu o caso,
  mas a ação ainda não foi proposta.

## 2. Dois tipos de caso (a distinção que organiza tudo)

| Valores **típicos** (não exatos) | **Coletivo** (~60%) | **Individual** (~40%) |
|---|---|---|
| Cliente | `SINTRACONDCE` (o próprio sindicato, 40 de 66) | o trabalhador (nome completo) |
| Tipo de ação | `AÇÃO CIVIL COLETIVA` (35) | `AÇÃO ORDINÁRIA` (14) / `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` (2) |
| Situação | `PRONTO PARA JUDICIALIZAÇÃO` (47) | `JUDICIALIZAÇÃO CONCLUÍDA` (16) |
| Etiqueta | `NATUREZA COLETIVA`, `CUMPRIMENTO DE CCT AGUARDANDO …` | `SEM URGÊNCIA` / `URGÊNCIA MÁXIMA` |
| Texto | `CONDOMÍNIO FOI NOTIFICADO … INGRESSAR COM A AÇÃO POR DESCUMPRIMENTO DE CCT.` (30) | narrativa do trabalhador |

No rrodrigues o cliente do caso coletivo passa a ser a **razão social por extenso**, com acento
(`SINDICATO DOS TRABALHADORES DE CONDOMÍNIOS COMERCIAIS E RESIDENCIAIS DO ESTADO DO CEARÁ`, 34 dos 35 pares coletivos), não a sigla.
Atenção: o nome do **colaborador** é outro (`...DE CONDOMINIO ... DO MUNICIPIO DE FORTALEZA/CE`) — não confundir os dois.

## 3. Taxa de preenchimento

| Campo | % | Leitura |
|---|---|---|
| cliente / parte adversa / colaborador | 100 | |
| situação | 98,5 | |
| etiquetas | 88 | |
| unidade | 88 (`SEDE FORTALEZA` sempre) | |
| observações | 85 | |
| tipo de ação e categoria | 77 | categoria sempre `D. DO TRABALHO` |
| número (CNJ) | 23 (15 de 66) | quase todo caso está **antes** da ação |
| honorário percentual | 12 | `20` (7) e `30` (1) |
| local físico, etapa, motivo, encerramento, prescrição | 0 | o escritório preenche |

## 4. Vocabulário

- **Situação (3):** `PRONTO PARA JUDICIALIZAÇÃO` · `JUDICIALIZAÇÃO CONCLUÍDA` · `AGUARDANDO CONFIRMAÇÃO ADMINISTRATIVA` — vocabulário
  **próprio**, que o rrodrigues não tem (a tradução é decisão: ver `transposicao/sintracondce_para_rrodrigues.md`).
- **Tipo de ação (3):** `AÇÃO CIVIL COLETIVA` · `AÇÃO ORDINÁRIA` · `RECLAMAÇÃO TRABALHISTA INDIVIDUAL`.
- **Etiquetas (4):** `NATUREZA COLETIVA` 38 · `CUMPRIMENTO DE CCT AGUARDANDO ` (com **espaço no fim**, 31) · `SEM URGÊNCIA` 17 · `URGÊNCIA MÁXIMA` 5.
- **Colaborador (3):** duas atendentes e `R. RODRIGUES ADVOGADOS ASSOCIADOS`; no rrodrigues vira o **nome do sindicato por extenso**.
- Qualificação: `RECLAMANTE` (cliente) e `RECLAMADO(A)` (condomínio) — **já no termo do destino** (a origem não usa ATIVO/PASSIVO).

## 5. Armadilhas

1. **Condomínio com grafia variável:** `CONDOMINIO …`, `COND. …`, `ED. …`, `SUBCONDOMINIO …`, `CONOMINIO` (erro de digitação) — casar por **CNPJ**.
2. Parte adversa **cadastrada sem bairro** em 78% dos casos e com **CEP em dois formatos** (`#####-###` e `##.###-###`).
3. Etiqueta com **espaço sobrando** (`CUMPRIMENTO DE CCT AGUARDANDO `): termo "diferente" só pelo espaço.
4. Tipo de ação em branco em 23% dos processos (o escritório classifica: `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` ou `CUMPRIMENTO`).
5. Cliente coletivo = sindicato: **não** gerar cadastro de pessoa física para ele; o cadastro já existe.

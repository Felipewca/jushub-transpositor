# SEEACONCE — perfil e organização do acervo (origem)

Sindicato de trabalhadores (asseio, conservação e serviços). É **origem**: faz o atendimento e a triagem do associado e abre o
caso no seu NEXTT; o R. Rodrigues assume e conduz. Medido em 2026-11-18 sobre o acervo inteiro (lista completa) e sobre 45 pares
com o rrodrigues (correlação comprovada). Ambiente NEXTT v2 (`seeaconce`), migrado do advojuridico.com em 2026-11-12.

## 1. Tamanho e idade

- **777 processos** (658 ativos, 119 finalizados); **2.826 clientes** (99,9% pessoa física) e **258 partes adversas** (184 PJ privada,
  48 pessoa física, 26 PJ pública).
- Abertos quase todos em **2024 (198), 2025 (341) e 2026 (236)** — é um acervo novo, nascido no sistema, não uma carga histórica.
- Cadastro feito por **17 usuários** (o maior concentra 22%): vários atendentes, sem padrão único — daí a variação de grafia.
- Dos 777, só **~167 (21%) têm correspondente no rrodrigues**; 155 de forma comprovada por referência no texto, CNJ ou conteúdo.
  Os outros ainda **não foram assumidos** pelo escritório (412 deles têm CNJ e simplesmente não estão no rrodrigues).

## 2. Como o processo é preenchido (taxa de preenchimento)

| Campo | % preenchido | Leitura |
|---|---|---|
| cliente / parte adversa | 100 / 98 | sempre |
| etiquetas | 89 | o sindicato usa etiqueta como **status** (ver §3) |
| situação | 88 | |
| unidade | 79 | |
| colaborador | 76 | |
| tipo de ação | 70 | 30% em branco |
| número (CNJ) | 64 | 493 com CNJ válido; 280 sem (atendimento ainda sem ação) |
| observações | 62 | texto livre, rico (HTML) |
| honorário percentual | 43 | sempre `20` |
| honorário fixo | 15 | **`20` repetido do percentual** — artefato, não valor |
| categoria do tipo de ação | 15 | quase não preenchida |
| local físico | 9,5 | |
| etapa / motivo da etapa | 1,4 | quase nunca |
| data de encerramento | 12,5 | só nos finalizados |

## 3. Vocabulário da origem (e por que precisa de tradução)

- **Situação (10):** `TRAMITAÇÃO JUDICIAL` 271 · `EM MESA` 243 · `ARQUIVO DEFINITIVO` 105 · `EXECUÇÃO DE SENTENÇA` 28 · `SOBRESTADO` 12 ·
  `ARQUIVO PROVISORIO` 11 · `ESPERA`. Não separa administrativo de judicial (o destino separa).
- **Tipo de ação (29):** `TRABALHISTA RECLAMANTE` 323 · `RECLAMAÇÃO TRABALHISTA` 86 · `TRABALHISTA` 45 · `PREVIDENCIÁRIO INSS` 23 ·
  `CÍVEL/FAMÍLIA` 9 · `CÍVEL` 7 — termos **grossos**, que misturam área e polo; o destino é fino (278 tipos).
- **Categoria (6):** `D. DO TRABALHO` 102 · `D. FAMILIA` 7 · `D. CIVIL` 3 · composta `D. ADMINISTRATIVO, D. DE TRÂNSITO, D. DO TRABALHO` (inválida
  como categoria única).
- **Unidade (3):** `SEDE FORTALEZA` 550 · `SUBSEDE JUAZEIRO` 54 · `SUBSEDE SOBRAL` 11.
- **Local físico (2):** `EXISTENTE` / `INEXISTENTE` (o destino usa `SIM` / `NÃO` / `AVALIAR`).
- **Qualificação:** polo — `ATIVO` / `PASSIVO`, com o typo `ATIVIO` em ~40% dos clientes; `AUTOR`, `RÉU`.
- **Etiquetas** (usadas como status): `DISTRIBUÍDO JUDICIALMENTE` 365 · `URGÊNCIA MÁXIMA` 68 · `ARQUIVADO` 66 · `SEM URGÊNCIA` 47 ·
  `DISTRIBUIDO ADMINISTRATIVAMENTE` 35 · `ALERTA DE PROTOCOLO` 23 · `RECEBIDO PELO ESCRITÓRIO` 22 · `NATUREZA COLETIVA` 16 ·
  `ASSOCIADO(A)` / `NÃO ASSOCIADO(A)` (define a cláusula do contrato).
- **Colaborador (12):** nomes de **pessoas do sindicato** (atendentes) e o rótulo `DANTAS & RODRIGUES ADVOGADOS ASSOCIADOS` (265).
  Não são o colaborador do destino — no rrodrigues todos viram `SEEACONCE`.
- **Etapa:** 3 valores (`EM ANÁLISE INICIAL`, `PENDÊNCIA SOB RESPONSABILIDADE DO(A) CLIENTE`, `AG. AMADURECIMENTO DA CAUSA`).

## 4. Equipe e papéis

- 1 colaborador e 1 membro de equipe por processo (mediana); 1 cliente e 1 parte adversa por processo.
- Advogado sempre com OAB (`NOME - OAB/UF número`).

## 5. Armadilhas desta origem (dado ruim recorrente)

1. `ATIVIO` (typo de ATIVO) em ~40% das qualificações de cliente — o mapper já trata.
2. Honorário **fixo = 20** copiado do percentual.
3. Tipo de ação vazio em 30% e categoria vazia em 85%: o escritório **preenche** (`RECLAMAÇÃO TRABALHISTA INDIVIDUAL` em 83% dos casos correlacionados).
4. `13ª VARA DO TRABALHO DE FORTALEZA` cadastrada como **situação** e `MUNICIPIO DE FORTALEZA` como **qualificação** (entidade mal cadastrada).
5. Observação com e-mail inválido / telefone em linha própria (`TELEFONE: …`) — dado de atendimento que **não** deve ir adiante.
6. Cliente sem qualificação em ~20% dos processos.

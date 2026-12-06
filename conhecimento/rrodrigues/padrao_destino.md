# rrodrigues — o padrão do destino (como o escritório escreve e organiza)

O R. Rodrigues é o **destino**: o escritório que assume e conduz o caso. Tudo que vem do SEEACONCE e do SINTRACONDCE
(sindicatos, que fazem o **atendimento e a triagem**) é reescrito aqui no padrão abaixo. Este documento descreve o padrão
**medido** (2026-11-18) nos processos do rrodrigues que têm correspondente comprovado nas duas origens
(167 do SEEACONCE e 58 do SINTRACONDCE) — não é o que alguém acha que é.

## 1. Cadastro do processo (as 35 colunas do template)

| Campo | Padrão no rrodrigues | Observação |
|---|---|---|
| **Unidade** | `MATRIZ SOBRAL` — **sempre** (é a única) | as unidades da origem (SEDE FORTALEZA, SUBSEDE …) não existem aqui |
| **Colaborador** | **um por origem**: `SEEACONCE`; para o SINTRACONDCE, o nome por extenso do sindicato | a equipe do sindicato (atendentes) **não** vira colaborador aqui |
| **Advogados** | `FRANCISCO RANULFO MAGALHÃES RODRIGUES JUNIOR - OAB/CE …` (padrão fixo) | override no destino nativo |
| **Equipe do processo** | **vazia** | é de usuários de cada instalação |
| **Tipo de ação** | trabalhista → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` (83% dos casos do SEEACONCE); ação coletiva do sindicato → `CUMPRIMENTO` (descumprimento de CCT) | o polo (reclamante/reclamada) vai na **qualificação**, não no tipo |
| **Categoria** | `D. DO TRABALHO` (90%); também `D. PREVIDENCIÁRIO`, `D. DE FAMÍLIA`, `D. SINDICAL`, `D. CIVIL` | a origem quase nunca preenche; o escritório **sempre** |
| **Situação** | 20 valores. Trabalhista em andamento: `TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)`; encerrado: `ARQUIVO DEFINITIVO`; espera do sindicato: `ESPERA`, `AGUARDANDO AMADURECIMENTO DO PROCESSO` | separa **ADMINISTRATIVO × JUDICIAL**, a origem não |
| **Local físico** | `NÃO` (70%), `SIM`, `AVALIAR` — **sempre preenchido** | a origem usa `EXISTENTE`/`INEXISTENTE` e quase nunca preenche |
| **Etapa** | preenchida em poucos (3–12%); catálogo com 170 etapas (`AG. …`) | **obrigatória na gravação** |
| **Etiquetas** | `SEM URGÊNCIA` (padrão, ~60%), `AÇÃO PRO BONO`, `ALERTA DE PROTOCOLO`, `PROCESSO ESTRATÉGICO`, `NATUREZA COLETIVA`, `URGÊNCIA MÁXIMA` | a urgência é **reavaliada** pelo escritório (ver §3) |
| **Honorário percentual** | 20% (padrão nos casos do sindicato); 30% aparece em previdenciário | número no formato pt-BR (`20`, nunca `20.0`) |
| **Honorário fixo** | **0** nos pares medidos | o SEEACONCE traz `20` no campo *fixo* em ~15% dos processos, **repetindo** o percentual (nos 23 pares com isso, o destino tem fixo 0 e percentual 20): tratar `fixo = 20` da origem como artefato, não como R$ 20 |
| **Status de julgamento** | `SEM JULGAMENTO` | |
| **Vara / Comarca / Tribunal** | preservados da origem quando existem | os catálogos do destino omitem "DE FORTALEZA" |
| **Data de abertura** | **não é a da origem** em ~85% dos casos | o escritório abre quando assume (defasagem mediana de 7–9 dias após o cadastro do sindicato) |
| **Número** | CNJ quando existe (75% no SEEACONCE; 36% no SINTRACONDCE) | caso novo ainda **não tem CNJ** |

## 2. Quem cadastra e quando

O processo é cadastrado no rrodrigues **depois** do sindicato, por advogados e estagiários do escritório (cerca de 20 usuários
distintos no SEEACONCE; poucos no SINTRACONDCE), não por rotina automática. É **reescrita humana**, não cópia: a maior parte do
texto muda (§4).

## 3. A chave de ligação com a origem: `REF AO ID <n> DO <ORIGEM>`

O escritório **abre as observações** do processo com a referência ao id do sindicato. É o padrão mais confiável de correlação:

- Formas vistas: `REF AO ID 66 DO SINTRACONDCE.` · `REF. AO ID 59 DO …` · `RELATIVO AO ID 12 DO SEEACONCE.` ·
  `REFERENTE AO ID …` · `REAUTUAÇÃO DO ID 5. RELATIVO AO ID 12 DO SEEACONCE.` · `FEITA AUTUAÇÃO DO ID COM BASE NO PERFIL DO … (ID n).`
- 114 referências do SEEACONCE e 47 do SINTRACONDCE foram achadas assim; 105 e 15 bateram com o cliente (nome do cliente do
  sindicato difere nos casos coletivos). Um id de origem pode ter **mais de um** processo no destino (reautuação, derivados).
- Pareamento seguro = `referência` + `CNJ` + `conteúdo` (observação ≥ 85% igual + cliente ou parte adversa). Dois métodos
  concordando = certeza; um método isolado = alta; conflito = perguntar ao humano.

## 4. Linguagem das observações (o que mais muda)

Veja `edicao_texto/guia_estilo_rrodrigues.md`. Em resumo: **TUDO EM MAIÚSCULAS** (97–100%), abre com a referência ao id da origem,
telegráfico, orientado à **providência** ("COBRAR …", "ANALISAR …", "PEDIR …"), com siglas jurídico-trabalhistas e sempre em
HTML (rich text) no destino.

## 5. Pessoas

- Clientes e partes em **MAIÚSCULAS**; documento (CPF/CNPJ) **só dígitos**; CEP com ou sem máscara (ambos ocorrem); telefone só dígitos.
- O escritório **completa** o cadastro do cliente: nacionalidade vai de ~29% (origem) para ~98% (destino). Dados que o sindicato
  tinha e **não** chegam: nome da mãe/pai, NIT/PIS, CTPS.
- **Partes adversas** do sindicato de condomínios são condomínios (`CONDOMINIO …`, `COND.`, `ED.`): o destino as mantém com o nome
  quase igual (há erros de grafia na origem: `CONOMINIO`).
- Qualificações: `RECLAMANTE` / `RECLAMADO(A)` (trabalhista), `REQUERENTE` / `REQUERIDO(A)` (previdenciário/administrativo),
  `AUTOR(A)` / `RÉU` (cível), `CONSIGNADO(A)`, `SUBSTITUÍDO(A)` (sindicato como substituto processual).

## 6. Fichas personalizadas

- **ANÁLISE GERAL** em praticamente todo processo do escritório: `CIDADE/UF DO ATENDIMENTO` e `HÁ NECESSIDADE DE TESTEMUNHA? QUANTAS?`.
- **D. TRABALHO** (admissão, demissão, aviso prévio, jornada, horário, intervalo, motivo da dispensa, função, salário, CCT/ACT,
  posto de serviço), **D. PREVIDENCIÁRIO RURAL/GERAL/ASSISTENCIAL**, **ALVARÁ/RPV** etc., conforme o caso.
- A origem raramente usa ficha (SEEACONCE: formulários `ANÁLISE GERAL` e `TRABALHISTA`; SINTRACONDCE: `D. TRABALHO` em poucos).
  As fichas do destino **não** vêm da origem — o escritório as preenche.

## 7. Documentos

Os anexos da origem (procuração, contrato, declaração, RG/CNH, comprovante de residência, holerites, extrato do FGTS, TRCT,
prints/áudios) **não** são copiados para o processo no rrodrigues. No destino ficam as **peças do escritório** (`.docx`, em
especial a petição inicial) e o Arquivo Virtual por pasta numerada. Ver `documentos.md` de cada ambiente.

## 8. Vocabulário do destino (catálogos medidos)

Situação 20 · Local físico 3 · Unidade 1 · Qualificação 60 · Etapa 170 · Tipo de ação 278 · Comarca 86 · Tribunal 133 · Vara 50 ·
Colaborador ~290 · Advogado 25. O vocabulário do rrodrigues é o **padrão** de todos os ambientes: a origem é levada a ele.

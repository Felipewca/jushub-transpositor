# SEEACONCE → rrodrigues: como o dado passa de um para o outro

Medido em **126 pares** correlacionados com certeza/alta confiança (2026-11-18) e nas regras do `mapper.py`. Distinção essencial:
**(M)** = o mapper faz mecanicamente; **(H)** = o escritório faz à mão; **(E)** = o estado do caso **evoluiu** no escritório depois
(não é regra de tradução).

## 1. Como se acha o par (correlação)

1. **Referência escrita** no texto do destino: `REF AO ID <n> DO SEEACONCE.` (114 ids) — a chave mais forte.
2. **CNJ** igual (81 pares; 493 processos do SEEACONCE têm CNJ, mas só ~16% estão no rrodrigues).
3. **Conteúdo**: observação ≥ 85% igual **e** (cliente igual **ou** parte adversa igual).
Dois métodos concordando = **certa** (60); um método forte = **alta** (77); só conteúdo = **média** (18) → confirmar. Ids duplos
(um id de origem em vários processos de destino — reautuação/derivados) e conflitos ficam para o humano.

## 2. Campo a campo

| Campo | Origem → destino | Quem | Notas |
|---|---|---|---|
| Unidade | `SEDE FORTALEZA`/`SUBSEDE …` → `MATRIZ SOBRAL` (101 de 126) | M (override) | o destino só tem 1 unidade |
| Colaborador | qualquer atendente/rótulo → `SEEACONCE` (nenhum igual; 2 com a variante `SEEACONCE - <NOME>`) | M (override) | **com o nome do destino** liga ao existente |
| Advogado | igual (`NOME - OAB/UF n`) | M (override fixo) | |
| Equipe | 1 membro → **~6 membros** no destino (mediana) | H | a ferramenta manda **vazia**: o escritório aplica a equipe-padrão |
| Tipo de ação | `TRABALHISTA RECLAMANTE` (47) / `RECLAMAÇÃO TRABALHISTA` (20) / `TRABALHISTA` (12) / vazio (21) → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` | M (mapa) + H (vazio) | o polo vai para a qualificação; previdenciário vira o tipo fino (`APOSENTADORIA …`) à mão |
| Categoria | vazia → `D. DO TRABALHO` (87), `D. PREVIDENCIÁRIO` (7), `D. DE FAMÍLIA`, `D. DO CONSUMIDOR` | M (deriva do tipo) | a origem quase não preenche |
| Situação | `TRAMITAÇÃO JUDICIAL` → `TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)` (46) · `EM MESA` → `EM MESA JUDICIAL`/`ADMINISTRATIVO` por CNJ | M | **(E)** `TRAMITAÇÃO JUDICIAL` → `ARQUIVO DEFINITIVO` (15), `EM MESA` → `SOBRESTADO JUDICIAL` (7)/`TRAMITAÇÃO JUDICIAL` (8): o caso andou |
| Local físico | vazio → `NÃO` (80) · `EXISTENTE` → `SIM` (18) · `INEXISTENTE` → `NÃO` (10) · `AVALIAR` (7) | H (+ mapa) | |
| Etiquetas | `URGÊNCIA MÁXIMA` → `SEM URGÊNCIA` (20) · `DISTRIBUIDO ADMINISTRATIVAMENTE` → `SEM URGÊNCIA` (9) · vazio → `SEM URGÊNCIA` (8) | H | **a urgência é reavaliada**; etiqueta de status da origem (`DISTRIBUÍDO JUDICIALMENTE`, `ARQUIVADO`) **não** é levada. Acrescenta `AÇÃO PRO BONO`, `ALERTA DE PROTOCOLO`, `PROCESSO ESTRATÉGICO` |
| Qualificação | `ATIVO`/`ATIVIO` → `RECLAMANTE`; `PASSIVO` → `RECLAMADO(A)`; `AUTOR` → `AUTOR(A)`; `RÉU` → `RÉU` (cível) | M (regra de polo) | tipo indeterminado → trabalhista |
| Honorário percentual | `20` → `20` (120 iguais) | M | formato pt-BR |
| Honorário fixo | `20` (artefato) → `0` (23 casos) | H | tratar `fixo=20` como duplicata do percentual |
| Vara / Comarca / Tribunal | iguais (126) | M | |
| Status de julgamento | `SEM JULGAMENTO` igual (126) | M | |
| Data de abertura | **muda em 109 de 126** | H | o escritório abre quando assume (defasagem mediana de 7 dias do cadastro) |
| Data de encerramento | muda em 52 | E | |
| Etapa | vazia → preenchida em poucos (`AG. PAGAMENTO DE ALVARÁ/RPV/PRECATÓRIO AO CLIENTE`, `AG. AMADURECIMENTO DA CAUSA`) | H | a origem tem `EM ANÁLISE INICIAL`/`PENDÊNCIA …`, que **não** existem no destino → ficam vazias |
| Observações | ver `edicao_texto/guia_estilo_rrodrigues.md` | H | 57 de 126 nascem do zero no destino |
| Rito / sistema judicial | não levados | — | sem coluna na planilha |

## 3. Pessoas

- **Cliente:** cadastro **completado** pelo escritório (sexo 72% → 96%, data de nascimento 85% → 96%); **perde** nome da mãe/pai (33%/26% → 0%)
  e parte dos e-mails (54% → 36%). Nome, CPF, RG, telefone e endereço **idênticos**.
- **Parte adversa:** o destino acrescenta o **prefixo do ambiente** quando é espelho e mantém o nome; telefone 48% → 16% (a ferramenta não leva).
- CEP: continua nos dois formatos.

## 4. Fichas e documentos

- Ficha `TRABALHISTA` (41 de 45) → ficha **`D. TRABALHO`** no destino, mesmos campos; o escritório adiciona **`ANÁLISE GERAL`** em todos.
- Documentos da origem **não** vão como anexo; no destino ficam as peças do escritório (`.docx`). Ver `rrodrigues/documentos.md`.

## 5. Riscos específicos desta origem

1. Atendente cadastrada como **colaborador** (12 pessoas) — mapear para `SEEACONCE`, nunca criar colaborador novo.
2. `ATIVIO` e `fixo=20` (ver `seeaconce/perfil.md`).
3. Tipo de ação vazio (30%): **não inventar**; apontar para o humano ou classificar pelo texto.
4. Nome de parte adversa com grafia variável: casar por CNPJ.
5. Etapa e Qualificação do cliente são frequentemente vazias e **bloqueiam/atrasam** a gravação.

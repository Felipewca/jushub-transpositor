# SINTRACONDCE → rrodrigues: como o dado passa de um para o outro

Medido em **54 pares** correlacionados com certeza/alta confiança (2026-11-18). **(M)** mapper/regra · **(H)** escritório à mão ·
**(E)** o caso evoluiu · **(D)** **decisão em aberto** (o vocabulário da origem não existe no destino).

## 1. Como se acha o par

1. **Referência escrita** no texto do destino: `REF AO ID <n> DO SINTRACONDCE.` (47 ids; formas `REF.`, `RELATIVO AO ID`).
2. **CNJ** (15 pares) · 3. **conteúdo** (observação ≥ 85% + cliente ou parte). Resultado: 56 de 66 correlacionados
   (9 certos, 45 altos, 2 médios); 10 sem correspondente (nenhum tem CNJ).
3. Atenção: no caso **coletivo** o cliente da origem é a **sigla** `SINTRACONDCE`; no destino é a razão social por extenso — a
   comparação por cliente exige o apelido (`SINTRACONDCE` → `SINDICATO DOS TRABALHADORES DE CONDOMÍNIOS COMERCIAIS E RESIDENCIAIS DO ESTADO DO CEARÁ`). Dois casos têm **dois** processos no destino para o mesmo id.

## 2. Campo a campo

| Campo | Origem → destino | Quem | Notas |
|---|---|---|---|
| Unidade | `SEDE FORTALEZA` → `MATRIZ SOBRAL` (54 de 54) | M | |
| Colaborador | atendente → **o nome do sindicato por extenso** (54 de 54) | M (override do tenant) | `colaborador_destino` em `config/tenants.json` |
| Cliente (coletivo) | `SINTRACONDCE` → `SINDICATO DOS TRABALHADORES DE CONDOMÍNIOS COMERCIAIS E RESIDENCIAIS DO ESTADO DO CEARÁ` (34 de 35 pares) | M (regra `cliente_por_extenso`) | cadastro do sindicato já existe no destino; **não** é o nome do colaborador |
| Situação | `PRONTO PARA JUDICIALIZAÇÃO` → **`ESPERA`** (25) · `AGUARDANDO AMADURECIMENTO DO PROCESSO` (6) · `TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)` (4) | **D** | vocabulário próprio da origem; hoje **não há mapa** → cai como "novo" |
| | `JUDICIALIZAÇÃO CONCLUÍDA` → `TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)` (10) · `ARQUIVO DEFINITIVO` (4) | **D** + E | |
| Tipo de ação | `AÇÃO CIVIL COLETIVA` → **`CUMPRIMENTO`** (27) · `AÇÃO ORDINÁRIA` → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` (6) · vazio → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` (9) | **D** | o coletivo vira **cumprimento de CCT**, não "ação civil coletiva" |
| Categoria | vazia → `D. DO TRABALHO` (12); coletiva → `D. SINDICAL` (3) | M/H | |
| Local físico | vazio → `NÃO` (26) | H | |
| Etiquetas | [`CUMPRIMENTO DE CCT AGUARDANDO `, `NATUREZA COLETIVA`] → [`NATUREZA COLETIVA`, `SEM URGÊNCIA`] (25) | **D** | `NATUREZA COLETIVA` **existe** nos dois; a etiqueta de espera não; `PROCESSO ESTRATÉGICO` e `AÇÃO PRO BONO` são do escritório |
| Etapa | vazia → `AG. AMADURECIMENTO DA CAUSA` (6) / `AG. CUMPRIMENTO DE ACORDO` (1) | H | |
| Qualificação | `RECLAMANTE` / `RECLAMADO(A)` iguais; acrescenta `SUBSTITUÍDO(A)` ao trabalhador quando o sindicato é autor | M/H | |
| Honorários | iguais; percentual 20/30 acrescentado em 6 | H | |
| Data de abertura | muda em 50 de 54 | H | |
| Observações | reescritas (45 de 54); texto do destino ≈ **59%** do tamanho; 36 passam de caixa mista para MAIÚSCULAS | H | ver o guia de estilo |

## 3. Pessoas

- Trabalhador: o escritório **completa** (nacionalidade 29% → 98%); **perde** nome da mãe/pai (24% → 0%), NIT/PIS e CTPS.
- Condomínio: nome preservado; **bairro** 22% → 100% e CEP normalizado em parte (`#####-###` → `##.###-###`).
- O sindicato como cliente (coletivo) **não** é cadastrado como pessoa física.

## 4. Fichas e documentos

- `D. TRABALHO` (4 na origem) → 15 no destino; `ANÁLISE GERAL` em todos os 45 (criada pelo escritório).
- Documentos de cliente (contracheques, RG/CPF, comprovante, TRCT, vídeos) **não** vão; o destino guarda as peças do escritório
  (`ATENDIMENTO PROCESSUAL` 63, `TEXTO PARA AGENDAMENTO` 23, `CAPA PROCESSO` 20, `PETIÇÃO DE JUNTADA` 12). Ver `rrodrigues/documentos.md`.

## 5. Decisões tomadas (Felipe, 2026-11-18) e o que segue em aberto

Viraram **regras automáticas** no arquivo `config/regras/sintracondce__rrodrigues.json` (ver `README.md`, seção "Regras do escritório"):

| Decisão | Regra |
|---|---|
| `PRONTO PARA JUDICIALIZAÇÃO` → `ESPERA` | `mapa_situacao` |
| `JUDICIALIZAÇÃO CONCLUÍDA` → `TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)` | `mapa_situacao` |
| `AGUARDANDO CONFIRMAÇÃO ADMINISTRATIVA` | **pergunta** (decidir caso a caso; 2 processos) |
| `AÇÃO CIVIL COLETIVA` → `CUMPRIMENTO` (categoria da origem mantida); `AÇÃO ORDINÁRIA` → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` | `mapa_tipo_acao` |
| etiqueta `CUMPRIMENTO DE CCT AGUARDANDO ` descartada; `NATUREZA COLETIVA` fica | `descartar_etiqueta` |

Acerto medido contra o que o escritório de fato tem (54 pares): tipo de ação **84%**; situação **66%** — os erros são sobretudo
**evolução do caso** (o escritório já moveu o processo para `AGUARDANDO AMADURECIMENTO`, `ARQUIVO DEFINITIVO`…), não tradução errada.

**Sugestões** (só rodam se aceitas) e **perguntas** (só avisam): ver o mesmo README.

**Ainda em aberto:** quantos dos 10 processos sem correspondente devem ser autuados; equipe-padrão, ficha `ANÁLISE GERAL` e peças
(dependem de captura de rede e de valores definidos pelo Felipe).

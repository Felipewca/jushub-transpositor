# Ala "Lotes derivados" — da pasta do servidor ao NEXTT, em lote — desenho

**Status:** desenho, não implementado · **Data:** 2026-10-31

**Origem:** a transposição real das **88 HTE** (homologação de acordo extrajudicial, uma por
trabalhador) derivadas da ação coletiva **8357**. O protótipo está em `backend/hte_lote.py` e
`data/hte_lote/*.py` — foi escrito *durante* o caso, com o caso na mão. Este documento extrai
o que o caso ensinou para virar uma ala do sistema, e não um conjunto de scripts de uma vez só.

**O padrão do problema:** existe um **processo-mãe**; ele gerou **N processos individuais**; cada
um tem sua **pasta no servidor** (peças, recibos do PJe, documentos); nada disso está no NEXTT.
É preciso: cadastrar as pessoas, cadastrar os processos, montar a pasta padrão, e **ligar tudo à
mãe** (clientes e apensos) — sem duplicar, sem ligar à pessoa errada, e sem apagar o que a mãe já tem.

---

## 1. O caso em números

| | |
|---|---|
| Trabalhadores / HTE | **88** (87 novos + o 10873, feito à mão e usado como **modelo**) |
| PDFs lidos | 703 (recibos, petições, declarações com RG/CNH anexo, acordos, alvarás) |
| Pastas criadas no servidor | **87** — 695 arquivos, 914 MB, todos conferidos por **SHA-256** |
| Processos criados no NEXTT | **87** (ids 10892–10978) — CNJ = recibo do PJe em 87/87 |
| Clientes: já existiam / novos / pendente | 73 / 14 / 1 (o pendente é um homônimo de outro cadastro) |
| Gravações em produção | **4 `PUT`**: 8357 ×3 (78 clientes, 9 clientes, 88 apensos) e 10949 ×1 |
| Liberações da trava de escrita | 3 (6 commits, cada par liberar/travar isolado) |
| Anexos de validação deixados no NEXTT | 6 (ids 31897–31902), 2 deles só para diagnóstico |
| Versões de planilha geradas | v1 → v4 (+ conferência, enriquecimento, correções de CPF, auditoria) |

---

## 2. As cinco etapas, como foram — e onde quebraram

| # | Etapa | Entrou → saiu | Funcionou | Quebrou / surpreendeu |
|---|---|---|---|---|
| 1 | **Planilhas** (clientes + processos) e import | pasta do servidor → xlsx no modelo oficial → import pela tela | recibo do PJe dá CNJ/valor/data com 100% de acerto; dedup contra o destino ao vivo; validação sem commit | a premissa sobre **onde estavam os dados pessoais** estava errada; CPF errado em 3 petições; nome ≠ cadastro em 14; a coluna `Id` colidiu; o humano **editou** a planilha antes de importar |
| 2 | **Pastas** no Arquivo Virtual | pareamento CNJ→id → `NNNN/` + peça `00` + cópia dos documentos | modelo = a pasta do 10873; cópia (nunca move) com conferência por hash; refazer só completa | login do NEXTT caiu no meio (7 peças); sobraram `.part` do Nextcloud; o humano **moveu a pasta de origem** durante a execução |
| 3 | **Clientes → mãe** (8357) | plano (idPessoa por CPF) → 1 `PUT` | `PUT` completo conferido contra a tela; antes/depois campo a campo | a trava de escrita (certa) exigiu autorização explícita a cada liberação; 9 pessoas só casam por nome |
| 4 | **Processos → mãe** (apensos) | CNJs pareados → `listaProcessosApensos` | o **HAR trouxe o contrato** (o JS do formulário mostrou `[{id,tipo}]`); ensaio no espelho; vínculo visível dos dois lados | o HAR não tinha o `PUT` (só a abertura); foi o JavaScript dentro dele que respondeu |
| 5 | **Auditoria** | NEXTT + servidor + planilhas → relatório | cruzar as fontes achou 2 clientes errados que nenhuma validação acusou | a **minha** primeira auditoria comparou com a *minha* planilha, não com o *modelo* — gerou centenas de "erros" falsos |

---

## 3. O que aprendemos

**L1. Inventariar antes de prometer.** A primeira premissa ("04. DOCS = documentos pessoais")
estava errada: eram do sindicato e da empresa. Os dados do trabalhador estavam na **petição**
(nome + CPF, com camada de texto) e **dentro** da declaração (foto de RG/CNH). Só um teste por
página mostrou. → A ala começa por um **inventário de fontes por papel e por página**, com
cobertura por campo, *antes* de gerar qualquer planilha.

**L2. A fonte também erra — e CPF válido não basta.** Três petições traziam o CPF **válido de
outra pessoa**. O dígito verificador passou nos três. O que pegou foi cruzar **três fontes**: a
petição, o documento de identidade, o cadastro. → Todo dado de identidade exige **concordância
entre duas fontes independentes**; divergência vira pergunta ao humano, nunca correção silenciosa.

**L3. O NEXTT casa pessoa pelo TEXTO do nome.** Acento e caixa ele ignora; palavra a mais ou a
menos, não. Dois efeitos medidos: (a) 6 nomes viraram "cliente novo" no import por causa de
`DE`/`OLIVERA`/`HELOISON`; (b) **homônimo liga ao cadastro errado sem aviso** (10931 e 10949).
→ Canonizar o nome para o texto **exato do cadastro**, casar sempre por CPF, e tratar homônimo
como categoria própria de conflito.

**L4. A coluna `Id` do template não é o id do processo.** É um código de importação e colide
com migrações antigas (`ID 1 já cadastrado`). Em branco também colide. → Base própria rastreável
(`8357001…`) — e a validação precisa ser rodada com ela.

**L5. O humano edita a planilha depois de nós.** O que entrou no NEXTT **não era** o que geramos
(observações padrão, colaborador, situação, sem vara/valor/data). Então: **a verdade é o destino**,
e a auditoria compara com um **processo-modelo** (o 10873), não com o que enviamos.
→ A ala tem o conceito de **modelo** (um processo que o escritório já fez certo) e de
**manifesto de importação** (qual arquivo, com qual hash, virou qual lote).

**L6. O import perde ou duplica em silêncio.** Medido depois: a etiqueta ` SEM URGÊNCIA` (com
espaço) foi **criada de novo** (id 28) em 65 processos; os 14 clientes entraram **só com nome e
CPF** (a versão enriquecida da planilha não foi a importada). A validação do NEXTT não acusou
nenhum dos dois. → Toda importação é seguida de **reconciliação pós-import** (diff do que entrou
contra o que se pretendia).

**L7. Escrever em processo é perigoso por construção.** O `PUT` exige o objeto inteiro (56 campos,
depois 63) e **apaga o que faltar**. O formulário do NEXTT mudou entre o levantamento antigo e hoje
(7 campos novos). → Protocolo obrigatório (seção 6): backup → corpo em simulação → **ensaio no
espelho** → trava → `PUT` único, sem repetição → antes/depois → desfazer disponível.

**L8. O contrato se descobre no que o NEXTT já entrega.** O HAR não tinha o salvamento, mas o
JavaScript do formulário (que vem no HAR) trazia o corpo exato. → Para qualquer ação nova:
capturar o HAR **e ler o JS embutido**.

**L9. Pasta de servidor: copiar, conferir, completar.** Falha parcial é normal (login caiu, sync
do Nextcloud, humano mexendo). O desenho que sobreviveu: **idempotente**, copia (nunca move),
confere tamanho **e hash**, e "refazer" só preenche o que falta. O que **não** dá para fazer
sozinho: o PDF integral do processo (`PROCESSO/`) — hoje 0 de 87.

**L10. Pareamento por CNJ funciona; a busca do NEXTT por CNJ, não.** O parâmetro de busca da
listagem é ignorado. O que funciona: listar pela **parte adversa** e casar pelos dígitos do CNJ.
Reprotocolo (CNJ novo) exige guardar o CNJ **anterior**.

**L11. A trava de escrita e o gate humano funcionaram — e protegeram de verdade.** A liberação em
commit isolado deixou rastro; o classificador de permissões **barrou** uma liberação que não tinha
autorização explícita. Isso é a ala funcionando como deveria.

**L12. Eu errei de três jeitos e a ala precisa impedir os três:** (1) afirmei uma fonte sem medir
(L1); (2) auditei contra a expectativa errada (L5); (3) disse "a vara não existe" sem deixar claro
que era no cadastro do NEXTT, não no documento. → Expectativa **declarada e versionada**; mensagens
com a fonte de cada afirmação.

---

## 4. Riscos latentes achados no sistema atual (corrigir antes da ala)

| # | Risco | Evidência | Gravidade |
|---|---|---|---|
| R1 | `pontas._payload_update` preenche **todas** as listas ausentes com `[]` (`_LISTAS_PUT`), inclusive `listaProcessosApensos`. Um `PUT` de campo (ex.: `situacao` pela fila de vínculos) **apagaria os 88 apensos do 8357**. | `pontas.py` linhas 551 e 634–635; no ensaio, o `PUT` com a lista original (`[]`) desfez os apensos | **alta** |
| R2 | O montador manda `colaborador` (escalar) e **não manda** 7 campos que a tela agora manda (`colaboradores`, `idJuiz`, `idRitoProcessual`, `titulo`, 3 de desembargador). Vazios no 8357, mas **apagariam** num processo que os tenha preenchidos. | comparação do corpo da tela (JS do HAR) × montador | média |
| R3 | O vínculo (`aplicar`) casa cliente por texto; homônimo liga ao errado. | 10931 e 10949 | média |
| R4 | Anexos de validação ficam no escritório (`upload_anexo`) sem limpeza. | 6 anexos | baixa |
| R5 | `_payload_update` também **desmarcava** a pessoa vinculada marcada no cliente (o "presidente") — `clientesVinculados` ia `[]`. Achado só ao escrever o teste. | espelho: `[12036]` → `[]` depois de um `PUT` de campo | média |
| R6 | A leitura das fichas personalizadas, no mesmo montador, caía **silenciosamente** para `[]` quando falhava — apagaria o vínculo da ficha. **Corrigido** no commit `243761b` (para com erro). | `pontas.py`, bloco "fichas"; teste T5b | média |

**Atualização 2026-10-31:** R1, R2 e R5 foram **corrigidos** no commit `094cc99`, com
`backend/teste_payload_update.py` (rodado no espelho; 3 de 4 falhavam antes, 4 de 4 passam). R3, R4 e
R6 seguem abertos. O backlog 1 abaixo está, portanto, feito (falta só R6).

---

## 5. O desenho da ala

### O teste ETD (CLAUDE.md §P1–P6), por estação

| estação | entra | processo | sai | telemetria | fallback (P3) | idempotente |
|---|---|---|---|---|---|---|
| **0 Inventário** (gradeamento) | pasta-raiz do lote | papel de cada arquivo; páginas com texto × imagem; anomalias | manifesto + **cobertura por campo** | nº de pastas, atípicas, % com cada fonte | pasta ilegível vira linha com alerta, o lote segue | sim (hash do manifesto) |
| **1 Extração** (decantação) | manifesto | recibo (CNJ/valor/data), petição (nome/CPF), identidade por página (regra → visão **só com clique**) | dossiê por pessoa, com **fonte e confiança** por campo | campos por fonte, custo de IA | campo sem 2ª fonte fica "não confirmado" | sim (por SHA) |
| **2 Reconciliação** (tratamento) | dossiês + destino lido ao vivo | casa por CPF; canoniza nome; acha homônimo; cruza 3 fontes de CPF; compara com o **modelo** | plano por pessoa/processo + fila de **conflitos** | por categoria: ok / nome / homônimo / CPF divergente | destino fora do ar → aborta sem plano parcial | sim |
| **3 Planilhas** (filtração) | plano aprovado | gera xlsx no modelo oficial; base de `Id`; **valida sem commit** | arquivos versionados + validação | erros/avisos do NEXTT, termos novos | falha de upload não perde o plano | sim (mesma entrada → mesmo arquivo) |
| **4 Importação** (humana — desinfecção) | xlsx | o humano importa pela tela | **manifesto de importação** (arquivo, hash, idAnexo, data) | quem importou o quê | — | registro, não ação |
| **5 Pós-import** | destino | pareia CNJ→id; diff contra o **modelo** e contra a intenção | **ordens de correção** (etiqueta duplicada, cliente sem campos, cliente errado) | divergências por tipo | — | sim |
| **6 Pastas** (distribuição) | pareamento | pasta padrão + peça `00`; copia; confere hash | pastas + manifesto de cópia | arquivos, MB, pendências | peça pendente é completada depois | sim |
| **7 Vínculos na mãe** (distribuição) | ids pareados | clientes e apensos, **preservando o que a mãe já tem** | mãe atualizada + prova antes/depois | clientes/apensos esperados × reais | `PUT` cortado (504) → confere, **nunca repete** | sim (só acrescenta o que falta) |
| **8 Auditoria** | tudo | cruza fontes continuamente | relatório + pendências com **quem age** | verde/vermelho por etapa e por pessoa | — | sim (somente leitura) |

Passa em 6 de 6 em todas as estações. **P5**: a ala termina em *delegação* — cada pendência sai com
dono e ação, não como painel passivo.

### Modelo de dados

- **`lote.json`** (declarativo, versionado): mãe (id/CNJ), **modelo** (id), classe, vocabulário
  fixo (tipo de ação, comarca, unidade, colaborador, advogado, qualificações), layout da pasta,
  base de `Id`, regras de nome. Tudo que hoje está em `config/hte_8357.json` + constantes do script.
- **Matriz pessoa × estação** (o que a tela mostra): cada célula = `ok / pendente / conflito / n.a.`.
- **Fila de conflitos** (reusa `vinculo_fila`): homônimo, CPF divergente, nome ≠ cadastro,
  cadastro sem CPF. Cada item tem as evidências lado a lado e uma decisão humana registrada.
- **Manifestos**: de importação (L5), de cópia de pastas, de gravações em produção (processo, antes
  em JSON, depois, diff).

### Telas (esboço)

1. **Lote**: cabeçalho (mãe, modelo, contadores) + matriz pessoa × estação, filtrável por conflito.
2. **Conflitos**: um por vez, com a evidência (trecho da petição, imagem do documento, registro do
   cadastro) e botões que **são** a decisão.
3. **Planilhas**: versões, o que foi importado, validação do NEXTT.
4. **Gravações**: simulação → ensaio → liberar → gravar, com o diff ao lado e o desfazer.
5. **Auditoria**: o relatório de hoje, mas navegável.

### Reaproveita × é novo

- **Reaproveita:** `autuacao`/`dossie`/`mapper_docs`/`extracao*`/`docs_texto` (leitura de documentos),
  `agrupador` (uma pessoa por vez), `catalogo` (vocabulário ao vivo), `xlsx_io`, `casamento`/`pares`
  (pareamento), `vinculo`/`vinculo_fila` (ordens com aprovação), `pontas` (a trava), `criacao_pasta`
  (+ Criação de ID).
- **Novo:** o conceito de lote com matriz; o **modelo** como referência de auditoria; o manifesto de
  importação; a reconciliação pós-import; o protocolo de escrita como componente (hoje são scripts
  soltos); leitura de **identidade por página** com a regra "visão só com clique".

---

## 6. Protocolo de escrita em produção (checklist da ala)

1. **Backup** do processo (GET completo em JSON).
2. **Corpo em simulação**: montar o `PUT`, listar campos, conferir obrigatórios e que as listas
   que o processo já tem (clientes, **apensos**) estão no corpo.
3. **Ensaio no espelho** (`apresentacao`) com o mesmo tipo de operação: antes/depois, **desfazer**.
4. **Autorização explícita** do humano para aquela operação; a trava abre num commit isolado.
5. **`PUT` único**, `max_retries=0`; se cortar (504/timeout), **conferir por `GET`, nunca repetir**.
6. **Antes/depois campo a campo**; qualquer diferença fora do esperado **para** a ala.
7. **Travar de novo** (revert isolado) e registrar no manifesto de gravações.

---

## 7. Backlog, em ordem

| # | Item | Por quê |
|---|---|---|
| 1 | **Corrigir R1 e R2** em `pontas._payload_update` (preservar apensos; mandar os campos novos da tela) e cobrir com o ensaio no espelho | risco real hoje, independe da ala |
| 2 | Generalizar `hte_lote.py` em `lote_derivados.py` + `lote.json` | tirar o caso do código |
| 3 | Estação 0–2 (inventário, extração por página, reconciliação) com a **fila de conflitos** | é onde o caso gastou mais tempo e onde estavam os erros |
| 4 | Reconciliação pós-import (estação 5) | pega o que o NEXTT deixa passar |
| 5 | Atualização de cadastro de pessoa (enriquecer os 14) — **ensaiar no espelho primeiro** | hoje só tela |
| 6 | Captura do PDF integral do processo (`PROCESSO/`) | 0 de 87 |
| 7 | Tela de lote | depois que os dados estiverem confiáveis |

## 8. Decisões em aberto (suas)

- O **modelo** de um lote é sempre um processo já pronto (como o 10873)? Ou a ala também deve
  aceitar "definir o padrão" a partir de zero?
- Valor da causa, data de abertura, vara e tribunal: vazios nos 87 (como o modelo, que tem valor 0 e
  data). O padrão do escritório é esse, ou deve vir do recibo?
- `APENSO` ou `ASSOCIADO` para derivados de coletiva — foi `APENSO` por padrão.
- A ala escreve em produção **sozinha** depois do ensaio, ou cada gravação continua pedindo a
  liberação da trava (como hoje)?

## 9. Como saber que a ala está pronta

Rodar um **lote sintético no espelho** (`apresentacao`) de ponta a ponta — 10 pessoas, com um
homônimo, um CPF trocado, um nome com erro e uma pasta atípica — e a auditoria sair **verde**, com
as 3 armadilhas pegas **antes** da gravação e não depois.

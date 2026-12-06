# Erros conhecidos da transposição para o NEXTT (e como evitar)

> Regra de ouro: **a validação do NEXTT (`ValidarProcessoExcel` / `ValidarClienteExcel`) aprova muita coisa que a gravação recusa
> ou que chega errada.** Quase tudo abaixo passou na validação. Por isso a ferramenta confere **antes** (incongruências,
> campos obrigatórios, pessoas do destino) e **depois** (leitura de volta). Cada item foi visto de verdade; a data é a do achado.

## 1. O que o destino RECUSA (e a mensagem não ajuda)

| Sintoma | Causa real | O que fazer |
|---|---|---|
| `ID 1 já cadastrado no sistema` | a coluna `Id` da planilha de processos é o id do processo **no NEXTT**; mandar 1..N colide | mandar a coluna `Id` **vazia** (2026-11-12) |
| `Tipo de pessoa é obrigatório` ao gravar cliente | o corpo do commit precisa de `idTipoPessoa`: **1 = cliente, 2 = parte adversa** (não é Física/Jurídica) | enviar o `idTipoPessoa` junto do `idAnexo` (2026-11-12) |
| `Preencha corretamente o campo 'Etapa processual'` | processo sem **Etapa** passa na validação e cai na gravação. O destino revela **uma exigência por vez** | preencher a Etapa antes; "Motivo da etapa" é só provável (2026-11-12) |
| `Erro na importação: Ocorreu um erro. Tente novamente mais tarde!` (400) | mensagem **genérica** para o lote inteiro. Três causas já vistas: **(a)** Equipe do processo preenchida; **(b)** cliente citado com a grafia da origem quando o destino o guarda com outra (ver §3); **(c)** parte adversa **nova** criada de carona pelo import de processos | tratar as três antes de gravar (2026-11-16) |
| `Número CNJ … já cadastrado no sistema` | processo já existe no destino (único caso em que a validação protege de duplicata) | pular o processo |
| HTTP 504 / Cloudflare | lote grande demais (centenas de linhas) | lotes de **100**; gravar 1 lote de teste primeiro |

## 2. O que o destino ACEITA e grava ERRADO (o pior caso)

| O que acontece | Como se vê | Regra |
|---|---|---|
| **Ponto decimal vira separador de milhar:** `"9000.0"` → 90000 e `"30.0"` → 300 | honorário fixo e percentual ×10 em 57 processos | enviar número no formato pt-BR: inteiro **sem casa** (`9000`, `30`) e fracionário com **vírgula** e 2 casas (`1234,50`). Nunca ponto (2026-11-16) |
| **Colaborador com o nome da origem cria um colaborador novo** ("STR MASSAPE" ao lado de "(APRESENTAÇÃO) STR MASSAPE") | duplicado no catálogo de pessoas | usar o **nome do destino** (`(AMBIENTE) NOME / APELIDO`): aí **liga** ao existente (2026-11-17) |
| **Observações perdem a formatação** (negrito, parágrafos, listas) | a planilha leva só o texto | aceitar a perda ou reaplicar a formatação depois no NEXTT |
| **Rito processual e sistema judicial (PJe etc.) não chegam** | a planilha não tem essas colunas | preencher à mão no destino |
| **Equipe do processo não chega** | é de usuários de cada instalação; nenhum formato de nome serviu | ir **vazia**; completar no NEXTT |
| **Fichas personalizadas não chegam** | não existem na planilha | gravação própria (`POST ProcessoFormularioPersonalizado/{tenant}`), depois de achar o processo no destino |
| **Pessoa achada por CPF com outra grafia** | o destino guarda `(AMBIENTE) NOME`; o processo continua citando o nome da origem | citar no processo o nome que o **destino** guarda (2026-11-16) |

## 3. Pessoas: o NEXTT casa pelo TEXTO do nome

- Acento e caixa ele ignora; palavra a mais ou a menos, **não**. Um nome com `DE` a mais vira "cliente novo".
- **Homônimo liga ao cadastro errado, sem aviso.** Casar por **CPF/CNPJ** e só então citar o nome do cadastro.
- Pessoa física **sem CPF** só casa por nome: apontar como risco (homônimos).
- Em ambiente espelho (apresentação) as pessoas vêm com prefixo: `(APRESENTAÇÃO) NOME`. Colaboradores: `(APRESENTAÇÃO) NOME COMPLETO / APELIDO`.

## 4. Duplicatas

- Processo recém-autuado **não tem CNJ**: a conferência por CNJ não diz "já existe". Rodar duas vezes duplica.
  Solução: registro dos processos já gravados (`data/transpostos.json`), além do CNJ.
- Pareamento origem→destino **sem CNJ** só é seguro por **conteúdo único** dos dois lados; nas observações do escritório há a
  referência `REF AO ID <n> DO <ORIGEM>` (ver `rrodrigues/padrao_destino.md`), que é a chave mais confiável.

## 5. Catálogos (vocabulário)

- O Select2 do destino **às vezes responde vazio sob carga**. "Não achei" não é "não existe": repetir antes de concluir "criar".
- **Tipo de ação**: o Select2 devolve `NOME / D. CATEGORIA`; o import casa só pelo **NOME** e a categoria vai em coluna própria.
  Há nomes com **espaço duplo** (`APOSENTADORIA  POR IDADE RURAL`): comparar normalizando espaços.
- **Situação**: `EM MESA` e `SOBRESTADO` do sindicato viram `… ADMINISTRATIVO` ou `… JUDICIAL` conforme haja CNJ.
- **Qualificação** é por polo/área: ATIVO/PASSIVO → RECLAMANTE/RECLAMADO(A) (trabalhista) ou AUTOR(A)/RÉU (cível).
- Termo que não existe no destino é **criado** pelo import. Termo fora do vocabulário padrão deve ser decisão humana.

## 5b. Edição de processo já gravado

- O NEXTT **não aceita PATCH**: o `PUT` quer o objeto inteiro e **apaga o que faltar** (apensos, "presidente" marcado, ficha,
  7 campos da tela). Só editar pelo montador (`pontas._payload_update`), com antes/depois campo a campo e ensaio em apresentação.

## 6. Dado ruim na ORIGEM que a ferramenta já acusa

Campos que o destino costuma exigir e vêm vazios: **Etapa** (sempre), **Qualificação do cliente**, **Tipo de ação** (alguns).
Dado impossível: percentual de honorário > 100, data futura, CNJ com dígito errado, CPF inválido ou repetido, cliente igual à
parte adversa, processo duplicado no lote. Nenhum deles é acusado pela validação do NEXTT.

## 7. O que a leitura de volta confere

Depois de gravar, ler o processo do destino e comparar com a origem: honorários, tipo de ação, situação, unidade, comarca,
vara, tribunal, datas, observações (só texto), clientes, partes, advogados, etiquetas, colaborador. Diferenças **esperadas**:
etapa (preenchida pela ferramenta), equipe (vazia), rito e sistema judicial (sem coluna).

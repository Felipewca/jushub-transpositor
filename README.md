# Transpositor NEXTT

> **Duas entradas, um destino.** A tela tem dois modos:
> **Transpor do NEXTT** (original: tenant de origem → tenant de destino) e
> **Autuar por documentos** (novo: documentos do cliente → planilhas + peças).
> Os dois desembocam na MESMA sessão de revisão/validação/import — ver
> [§ Autuação por documentos](#autuação-por-documentos-tela-nova).

Ferramenta de **transposição de dados entre tenants do NEXTT**: minera os processos
do ambiente de um cliente (SEEACONCE / SINTRACONDCE), mapeia para os templates de
importação oficiais, deixa o humano revisar/completar numa tela, valida no destino
e — sob confirmação — importa no NEXTT do escritório (`rrodrigues`). Anexos são
baixados do Dropbox e consolidados reusando o **Núcleo de divisão de PDF**.

> **Origem e destino são o mesmo sistema** (`nexttjuridico.com.br`), tenants distintos.
> Por isso o modelo de dados casa quase 1:1 — a fricção real é **vocabulário** (ver §Vocabulário).

---

## Como está montado (ETD)

| Estágio | Onde |
|---|---|
| 1. Gradeamento (dedup) | `app.minerar` dedup de pessoas por `idPessoa` |
| 2. Decantação | separa processos / clientes / anexos por sessão |
| 3. Tratamento (mapeamento + vocabulário) | `mapper.py` + `vocabulario.py` |
| 4. Filtração | `nextt_api.iter_processos` (id desc = últimos cadastrados) |
| 5. **Desinfecção** (revisão humana) | `frontend/index.html` + `Validar*Excel` do NEXTT |
| 6. Distribuição | `Anexo`→`Validar`→`Dados` (commit) **ou** baixar xlsx p/ import manual |

### Arquivos
```
transpositor/
├─ backend/
│  ├─ app.py          FastAPI: orquestra o pipeline + serve a tela
│  ├─ nextt_api.py    cliente NEXTT (leitura origem + import destino)
│  ├─ mapper.py       NEXTT -> colunas dos templates (35 proc / 42 cli)
│  ├─ vocabulario.py  reconciliação de termos origem->destino
│  ├─ xlsx_io.py      preenche template_clientes/processos.xlsx
│  ├─ anexos.py       baixa do Dropbox + consolida via capas.py do Núcleo
│  ├─ fichas.py       FormularioPersonalizado (2 camadas; p/ inserção MANUAL)
│  ├─ config.py       hosts, slugs e tokens (de config/.env)
│  └─ requirements.txt
├─ frontend/index.html   tela única (status, minerar, revisar, validar, importar/baixar)
├─ config/
│  ├─ tenants.json       hosts + slugs (slugs de origem = PLACEHOLDER)
│  ├─ vocabulario_map.json
│  └─ .env.example       tokens Bearer por tenant
├─ data/sessions/        sessões mineradas + xlsx gerados (gitignored)
└─ Inicializador.bat
```

---

## Autuação por documentos (tela nova)

**Problema:** para autuar um caso novo, alguém digitava a qualificação do cliente lendo
RG, comprovante, CTPS e TRCT — e depois redigitava tudo de novo na procuração, no
contrato e na declaração. Mesmo dado, quatro vezes.

**Fluxo:** sobe os documentos → o sistema lê → você confere campo a campo (com a
evidência do lado) → saem as **planilhas de import** e as **peças para assinatura**.

### Os 6 estágios (ETD)

| Estágio | Onde | O que faz |
|---|---|---|
| 1. Gradeamento | `autuacao.adicionar_documento` | dedup por SHA256, extensão e teto de tamanho |
| 2. Decantação | `docs_texto.extrair` + `extracao.classificar` | camada de texto e "que documento é este" |
| 3. Tratamento | `extracao.extrair_achados` → `extracao_ia.ler` | regra primeiro (0 token); IA só no que sobrou |
| 4. Filtração | `dossie.consolidar` | um valor por campo, por autoridade + confiança; conflito fica visível |
| 5. **Desinfecção** | tela `3 · Dossiê do cliente` | humano confirma/edita; campo editado trava e vence |
| 6. Distribuição | `autuacao.montar_sessao_import` + `pecas.gerar` | vira sessão de import normal + .docx/.pdf |

### Por que quase não há código novo no fim da linha

O estágio 6 devolve uma sessão no **mesmo formato do `minerar`**. A partir dali valem,
sem uma linha nova: `gerar-xlsx`, dedup contra o destino, `validar/importar em lotes`,
`criar-pastas`. A tela nova alimenta o cano que já existia.

### O que a regra lê hoje (medido, não estimado)

Calibrado em 2026-08-18 contra os anexos reais dos processos 51 e 62:

- **CTPS Digital (gov.br)** — é digital e é o documento mais rico: nome civil, CPF,
  sexo, nascimento, nacionalidade, nome da mãe, empregador + CNPJ (= parte adversa),
  cargo, salário e período do contrato. O layout é *rótulo numa linha, valor na
  linha seguinte* — regex de `RÓTULO: valor` não pega nada disso.
- **Procuração / contrato / declaração do escritório (`PCP TRAB-CIVEL.docx`)** — a
  frase de qualificação entrega 11 colunas de uma vez (nome, nacionalidade, estado
  civil, profissão, RG + órgão, CPF, logradouro, número, bairro, cidade/UF, CEP).
- **Extrato do FGTS** — admissão, PIS e empregador; serve de conferência cruzada da CTPS.
- **CTPS pelo nome do arquivo** — `CTPSContratosDigitais_000.000.000-00_...pdf` traz o
  CPF no próprio nome: extração de graça que funciona até quando o PDF é imagem.

### OCR local: instalado e medido (2026-08-18)

**Tesseract 5.5.3 portátil** em `storage/cache/tesseract` — extração conda-forge, sem
instalador e sem admin, exatamente como o poppler que já morava ali. Vai junto quando a
pasta é copiada para outra máquina. O binário é achado por `docs_texto._tesseract_cmd()`
na ordem: `LEXIS_TESSERACT_CMD` → portátil do projeto → PATH → Program Files.

Ganho medido nos anexos reais do processo 51 (documentos que antes davam **0** achado):

| documento | antes | depois |
|---|---|---|
| TRCT | 0 | **14** |
| Comprovante de residência | 0 | **15** |
| Contrato | 0 | **20** |
| Declaração | 0 | **17** |
| Procuração | 0 | **15** |
| **RG** | 0 | **0** |

Do TRCT saem, sozinhos, nome, CPF, PIS, empregador e CNPJ da parte adversa; do
comprovante, o endereço. Custo: **0 token**.

**A exceção é o RG** — e vale entender por quê, porque a mesma coisa vale para CPF, CNH
e título: é um **cartão pequeno no meio de uma folha A4 em branco**, girado, dentro de
plástico com reflexo e com fundo de segurança colorido. O texto tem ~10 px de altura na
página. O OCR devolve ruído (`CARTEIRA DEDE NTIDADE`). Há um pré-processamento
(`preparar_para_ocr`: recorte da área com tinta, realce e ampliação) que ajuda em
documento pequeno, mas não salva este caso — as sujeiras de scanner espalhadas pela
folha esticam a caixa de recorte para a página inteira. Para RG, hoje: **IA de visão ou
digitar**.

### CNH fotografada: 0 → 7 campos (2026-08-19)

Primeira CNH real chegou pelo bot do Telegram e voltou com **zero**. Três causas, não uma
— e nenhuma delas era o OCR, que leu 580 caracteres e acertou o nome:

1. **A classificação caiu para `outro`.** O marcador era
   `CARTEIRA NACIONAL DE HABILITA`; na foto o OCR quebrou a frase em `CARTEIRA NA` /
   `(CIONAL DE HABILITAÇÃO`, em linhas diferentes. Agora o marcador é
   `CIONAL DE HABILITA` — casa a forma inteira **e** a mutilada — mais o cabeçalho
   trilíngue (`DRIVER LICENSE`, `PERMISO DE CONDUCCIÓN`), que sai intacto por estar
   impresso em corpo maior.
2. **Não existia extrator de CNH.** Os genéricos deram zero porque a CNH é **colunar**:
   rótulo em cima, valor embaixo. `_extrair_rotulados` procura `RÓTULO: valor` na mesma
   linha, que a CNH nunca escreve. `_extrair_cnh` segue o mesmo desenho do CTPS e do
   TRCT, mas com um `_linha_apos_frouxo` que aceita rótulo sujo — numa foto o OCR entulha
   a linha com a moldura (`[= 5e DOG] IDENTIDADE | ÓRG, ENISSOR/ UF:`), e o
   `_linha_apos` original exige o rótulo sozinho e limpo.
3. **Um byte 0x08 invisível** no regex do RG (ver ERR-054).

| campo | confiança | de onde |
|---|---|---|
| nome | 0,80 | bloco `NOME E SOBRENOME` |
| data de nascimento | 0,80 | bloco `DATA, LOCAL E UF DE NASCIMENTO` |
| RG + órgão emissor | 0,70 | linha `DOC. IDENTIDADE / ÓRG. EMISSOR / UF` |
| nacionalidade | 0,75 | bloco `NACIONALIDADE` |
| nome do pai / da mãe | **0,55** | bloco `FILIAÇÃO` |

**Filiação sai abaixo de 0,60 de propósito.** A CNH lista os dois nomes sem dizer qual é
qual; a ordem pai→mãe é convenção, não garantia. Trocar pai e mãe numa peça é erro que
ninguém percebe até doer, então entra como hipótese a conferir (CLAUDE.md §6).

**O que o extrator NÃO tenta: CPF e número de registro.** Nessa foto o OCR devolveu
`s3908311:04` para o CPF. Dígito de documento lido errado é pior que dígito ausente —
atravessa a planilha com cara de dado bom. Número fica para a IA de visão ou para o
humano.

Duas coisas que a CNH ensina e valem para o RG: `nacionalidade` vem sempre na forma
masculina (a foto trazia `BRASILEIRO` para uma mulher — a flexão nas peças vem de `sexo`,
não daqui), e o CPF só sai com a IA.

### Marcador largo + corroboração estrutural (2026-08-19)

O primeiro corpus de calibração — 4.328 páginas de 38 processos reais — derrubou duas
suposições do classificador de uma vez.

**Vocabulário não classifica documento jurídico.** O acervo é cheio de norma *sobre* o
assunto do documento:

| tipo | marcador que traiu | o que ele pegava |
|---|---|---|
| comprovante | `FATURA`, `UNIDADE CONSUMIDORA` | a resolução da ANEEL — 219 páginas, 150 sem campo nenhum |
| RG | `CARTEIRA DE IDENTIDADE` | estatuto de sindicato listando documento aceito para votar |

A correção é `_corrobora`: o marcador continua largo, mas o tipo só é atribuído se o
documento tiver a **estrutura** dele. Comprovante exige 2 de {CEP, vencimento, R$, nº de
instalação, total a pagar} e veta texto normativo. RG usa sinais com **peso** — `SSPDS` e
`POLEGAR DIREITO` valem 2 (só existem em documento de identidade), `FILIAÇÃO` e
`NATURALIDADE` valem 1 (aparecem em ficha e certidão também) — e veta texto articulado,
porque carteira não tem artigo.

**Frase inteira não sobrevive ao OCR.** `REGISTRO GERAL` sai como `nroisTRO GERA`, e por
isso todo RG que chegava sem "RG" no nome do arquivo virava `outro` — inclusive toda foto
mandada pelo Telegram, que chega como `documento_2.jpg`. O marcador passou a usar
fragmentos (`GISTRO GERAL`, `CRETARIA DA SEGURAN`, `RTEIRA DE IDENTIDADE`), mais
`POLEGAR DIREITO`, que só a carteira de identidade imprime.

**A ordem importou:** alargar o marcador só ficou seguro *depois* da corroboração. Sem
ela, `RTEIRA DE IDENTIDADE` pegaria todo estatuto — pior que o problema original.

| | antes | depois |
|---|---|---|
| comprovante no corpus | 219 (27% com endereço) | 16 (100%) |
| RG: falsos positivos | 20 | 0 |
| RG real, só por texto | 0 de 3 | 2 de 3 |
| regressão nos outros 6 tipos | — | nenhuma |

O terceiro RG é uma foto cujo OCR são 255 caracteres de ruído: nenhum fragmento
sobrevive. Ele segue como `outro` — e cai na visão de IA pela regra de texto curto, que
foi o que lhe rendeu 7 campos.

### CPF: o tipo existia e ninguém chegava nele (2026-08-25)

O `cpf` estava no vocabulário desde o início, com rótulo e lista de campos. Nunca
recebeu um documento. Medido em **1.637 páginas digitais** do acervo: o tipo foi
alcançado por texto **zero vezes**.

A causa: `\bCPF\b` existia só como pista de **nome de arquivo**. Não havia marcador
de **texto** — e não podia haver um cru, porque toda qualificação jurídica repete
`CPF: 000.000.000-00`. O Comprovante de Situação Cadastral da Receita, que se
identifica no próprio título, caía em `outro` com confiança **0.0**.

Consertado pelo mesmo padrão do comprovante e do RG — **marcador pelo título +
corroboração estrutural**:

| página | o que é | antes | agora |
|---|---|---|---|
| Comprovante da Receita | CPF | `outro` 0.0, 3 campos | **`cpf`, 5 campos** |
| Declaração de proprietário rural | prova rural | — | recusado |
| Contrato de financiamento | contrato | — | recusado |

As duas últimas o batedor de visão tinha apontado como `cpf`: são densas em
`RG: ... e CPF: ...` porque **qualificam pessoas**. Conter não é ser — terceira vez
do mesmo erro (norma da ANEEL, estatuto de sindicato, agora estes).

O `_extrair_cpf` acrescenta o que só este documento diz: **`_situacao_cpf`**
(REGULAR / SUSPENSA / PENDENTE) e `_data_inscricao_cpf`. A situação importa por um
motivo prático: CPF fora de REGULAR **trava benefício no INSS**, e isso costuma
aparecer depois do protocolo. Custo de ler aqui: **zero** — o documento é texto.

### Campo de um documento vazando para o slot do outro

Numa fotocópia de **RG + cartão CPF na mesma folha** — o formato que o cliente mais
manda — a IA devolveu `orgao_emissor = "MINISTÉRIO DA FAZENDA"`. É o emissor do
**outro** documento da folha. Valor plausível, errado, do tipo que passa numa
conferência rápida.

`orgao_emissor` aceitava qualquer string. Fechado com vocabulário, igual à
`nacionalidade` (que já tinha caído no mesmo erro, recebendo a naturalidade).
Medido **antes** de fechar: nas 1.637 páginas o campo tem 6 valores distintos; o
portão mantém **25 das 28 ocorrências** e derruba 3, todas lixo de rótulo colado —
`Gênero: Masculino Estado Civil` entrava como órgão emissor.

Aceita `SSPO-CE` (OCR comendo letra de `SSPDS-CE`), `SSPCE`, `SSPDSCE`,
`MINISTÉRIO DO TRABALHO`, `OAB/CE`. Recusa `MINISTÉRIO DA FAZENDA`,
`Secretaria da Receita Federal`, `REPÚBLICA FEDERATIVA DO BRASIL`.

### `n_achados` contava achado, não campo (2026-08-25)

O extrator específico e o genérico produzem o mesmo campo, e a contagem inflava:

| documento | `n_achados` | campos reais |
|---|---|---|
| comprovante | 16 | **8** |
| CPF da Receita | 8 | **5** |
| CNH, RG | 8 | 8 |

O dossiê **sempre** consolidou certo, e o chat lista o dossiê — quem recebe mensagem
nunca viu duplicata. Mentiam a tela (`16 campo(s)`) e as medições relatadas durante o
desenvolvimento.

Os dois achados ficam: achado repetido não é lixo, é **o segundo extrator concordando**.
O que mudou é qual número se mostra (`n_campos`) e o que o benchmark conta. Trocada a
contagem, o benchmark **derrubou sozinho** um piso que eu tinha fixado contra o número
inflado (`min_achados: 10` num documento de 7 campos) — era exatamente para isso que
ele existia.

### Os quatro essenciais, pelo servidor quente (2026-08-25)

Medição em processo separado não vale: paga import frio e não usa o aquecimento. Esta
é pelo servidor, que é com quem o usuário fala.

| documento | tempo | custo | campos | tipo |
|---|---|---|---|---|
| CNH (foto) | 6,9 s | R$ 0,0106 | 8 | `cnh` |
| RG (scan) | 14,0 s | R$ 0,0319 | 8 | `rg` |
| **CPF (Receita)** | **1,6 s** | **R$ 0,0000** | 5 | `cpf` |
| comprovante | 4,9 s | R$ 0,0108 | 8 | `comprovante_residencia` |
| fotocópia RG+CPF | 5,0 s | R$ 0,0204 | 3 | `outro` |

Média **6,5 s**. Três documentos seguidos: ~19 s — contra o orçamento de 45 s **por
documento**. O mesmo CPF em processo frio deu 73 s; é a medida do que o aquecimento faz.

### A peça saía com o nome errado — e a tela escondia isso (2026-08-26)

Achado por um teste de ponta a ponta pelos **endpoints públicos**, com 3 pessoas na
mesma autuação:

```
varias_pessoas = True   grupos = 3      <- o agrupador acertou
POST /api/autuacao/{sid}/pecas          -> GEROU a peça assim mesmo
```

O agrupador funcionava. O `_reconsolidar` marcava `pendencias.pode_gerar = False`.
A marca **não servia para nada**:

- `gerar_pecas` nunca a consultava — só checava se havia nome no dossiê;
- `montar_sessao_import` **recalculava** as pendências do zero, e o cálculo do
  `mapper_docs` olha campo faltando e campo divergente, não *quantas pessoas há*.

A tela estava protegida porque lê a marca. A **API não** — e é com a API que o bot
fala. Uma procuração sairia assinável, com cara de correta, com o nome de uma das
três pessoas e os documentos das outras junto.

Fechado com `_exige_uma_pessoa(data, acao)` nas **duas** saídas — peça e importação
para o NEXTT. Sem bypass, de propósito: separar é barato (duas autuações), e peça
com nome errado só aparece quando alguém confere — ou quando ninguém confere.

| sessão | peça | importação |
|---|---|---|
| 3 pessoas | HTTP 400 nomeando as 3 | recusa nomeando as 2 |
| 1 pessoa | gera, arquivo no disco | monta a sessão (14 chaves) |

**O teste também reprovou a si mesmo antes disso.** A primeira versão imprimiu
`APROVADO` com dois dos oito estágios sem verificar nada: procurou a chave `grupos`
quando o servidor devolve `agrupamento`, e engoliu um HTTP 422 (payload meu, sem
`modelos`) como se fosse resposta. Teste que não falha quando a etapa não roda não
está testando — mesma família dos casos sintéticos que concordavam com o regex errado.

### A janela de aquecimento é perigosa (medido 2026-08-26)

O aquecimento leva **~200 s** para concluir as 5 etapas, e a mais lenta varia muito
entre execuções (Tesseract 8 s numa, 70 s noutra). Documento que chega **dentro** dessa
janela paga o preço:

| momento | 4 documentos | por documento |
|---|---|---|
| durante o aquecimento | 183 s | **46 s** — estoura o orçamento |
| com o servidor quente | 27 s | 6,8 s |

Ou seja: logo após um reinício, o orçamento de 45 s **não é cumprido**. O aquecimento
resolve o caso do primeiro documento (era 553 s), não o da janela inteira. Falta o
canal segurar a resposta ou avisar enquanto `GET /api/aquecimento` responder
`feito=false`.

### Ponta a ponta, servidor quente (2026-08-26)

9 documentos, um por sessão, IA ligada, pelos endpoints públicos:

| documento | s | campos | R$ | tipo |
|---|---|---|---|---|
| CNH (foto de celular) | 7,1 | 8 | 0,0105 | `cnh` |
| RG (scan A4) | 12,8 | 8 | 0,0305 | `rg` |
| CPF (Receita) | 3,3 | 5 | **0,0000** | `cpf` |
| comprovante de residência | 5,5 | 8 | 0,0109 | `comprovante_residencia` |
| fotocópia RG+CPF | 5,4 | 3 | 0,0179 | `outro` |
| norma da ANEEL | 0,3 | 0 | 0,0000 | `outro` |
| estatuto de sindicato | 1,2 | 1 | 0,0000 | `outro` |
| declaração rural (cita CPF) | 4,4 | 5 | 0,0113 | `declaracao` |
| contrato (cita CPF) | 10,0 | 9 | 0,0259 | `outro` |

Média **5,6 s**, R$ 0,107 no total. Nenhum dos quatro impostores foi classificado como
documento de cliente. O túnel respondeu de fora em 1,6 s.

### Arranque no logon — Agendador de Tarefas (2026-08-26)

O supervisor cuida de *processo que morre*. Ele próprio é um processo, e morre com a
janela ou com o reboot — foi como o sistema ficou 5 dias fora do ar sem ninguém notar.
Tarefa criada:

```
nome    : Transpositor - supervisor
gatilho : logon de DESKTOP-1HLT8BD\Usuario, atraso de 40 s
acao    : powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden
                     -File "...\supervisor.ps1"
```

Os 40 s de atraso existem porque no logon a rede ainda não está pronta e o túnel
precisa dela.

**Quatro padrões do Agendador precisaram ser sobrescritos** — cada um quebraria a
tarefa de um jeito diferente, e nenhum avisa:

| ajuste | padrão | efeito do padrão | valor usado |
|---|---|---|---|
| `ExecutionTimeLimit` | 3 dias | matava o supervisor no 4º dia | `PT0S` (sem limite) |
| `DisallowStartIfOnBatteries` | `True` | não subia fora da tomada | `False` |
| `StopIfGoingOnBatteries` | `True` | parava ao tirar da tomada | `False` |
| `MultipleInstances` | `Parallel` | 2 logons = 2 supervisores na mesma porta | `IgnoreNew` |

Roda como usuário comum (`RunLevel Limited`) — o supervisor não precisa de admin.

**Verificado:** disparada à mão, sobe exatamente **um** supervisor. O `IgnoreNew` foi
exercitado — antes de acertar a limpeza havia dois supervisores disputando a 8770 e
nenhum ficava de pé.

Para desligar: `Disable-ScheduledTask -TaskName "Transpositor - supervisor"`.

### A máquina está sem memória, e isso derruba tudo (2026-08-26)

O servidor não subiu no teste final. A causa não é código nem a tarefa — é a máquina:

```
import fastapi     83,3 s      (o normal e' ~1 s)
```

`faulthandler` mostrou a trava dentro do `pydantic`, varrendo os *entry points* dos
pacotes instalados, preso num `open()` de arquivo de metadados. Estado da máquina no
momento: **7.817 MB de RAM, 457 MB livres (94% em uso)**, arquivo de paginação em
5.175 MB.

Isso explica variações que pareciam aleatórias durante todo o desenvolvimento:
Tesseract aquecendo em 8 s numa medição e 70 s em outra; o servidor voltando em 9 s,
20 s, 51 s ou nunca; 4 documentos levando 27 s ou 183 s. **Toda medição de tempo
deste sistema é refém da memória livre no momento** — o que também significa que o
orçamento de 45 s só vale com a máquina folgada.

Já era conhecido em outra forma: `LOG_ERROS ERR-018` (worker de cache com 4 threads
derrubava o servidor por OOM). A conclusão de lá vale aqui — esta máquina não tem
folga de RAM.

Não é problema que se resolva no código do Transpositor. Ou libera-se memória (o
Nextcloud sozinho acumulou 6,5 h de CPU), ou a máquina precisa de mais RAM.

### Cartão pequeno vai SEMPRE de imagem para a IA (2026-08-19)

A escolha entre mandar **texto de OCR** ou **imagem** para a IA usava só o volume:
abaixo de `MIN_CHARS_TEXTO_UTIL` (400 caracteres/página) ia imagem. A CNH rendeu 580 —
"texto suficiente" — mas o CPF tinha saído do OCR como `9703108234`. Medido nos dois
caminhos, no mesmo documento, pedindo o mesmo campo:

| caminho | tokens | custo | CPF devolvido |
|---|---|---|---|
| texto de OCR | 560 in / 158 out | R$ 0,007 | forma válida, **dígito verificador ERRADO** |
| imagem (visão) | 1.464 in / 100 out | R$ 0,011 | **dígito verificador válido** |

O caminho de texto não falha ruidosamente — ele devolve um CPF **plausível e errado**,
que passa no filtro de forma e entra na planilha com cara de dado bom. Meio centavo é
barato demais para se pagar esse risco.

**Volume de OCR não é proxy da qualidade do OCR** — não nesta classe de documento. Por
isso `TIPOS_CARTAO = {rg, cnh, cpf, titulo_eleitor}` força visão independente do volume.

CNH completa com IA ligada: **8 campos, 1.464 in / 97 out, R$ 0,011**, e `pode_gerar`
passa a `true` (o CPF era o único obrigatório que faltava).

Duas armadilhas que custaram caro aqui e estão travadas no código:

1. **`--tessdata-dir` não funciona com caminho que tem espaço.** O `pytesseract` faz
   `config.split()` e passa os tokens crus ao subprocesso; as aspas viram parte do
   caminho. A pasta de idiomas vai por `TESSDATA_PREFIX`.
2. **Erro de OCR não pode virar "sem texto".** A primeira versão engolia a exceção num
   `except: break`, e o motor falhando em *todas* as chamadas ficou idêntico a "scan
   ilegível" — foi o que escondeu a armadilha 1 por horas. Hoje o motivo sobe no campo
   `erro` (mesma lição do ERR-052).

Continua *gated*: em máquina sem o binário, tudo degrada para `sem_texto` e a tela
informa, antes do upload, qual caminho está valendo.

### Custo real da IA (medido em 2026-08-18)

Autuação completa do processo 51 — 9 documentos, `claude-haiku-4-5`
(US$ 1,00/1M tokens de entrada · US$ 5,00/1M de saída; imagem conta como entrada):

| documento | modo | chamou IA | tok. entrada | tok. saída | US$ |
|---|---|---|---:|---:|---:|
| RG | scan | **visão** | 3.416 | 561 | 0,00622 |
| TRCT | scan/OCR | texto | 2.049 | 309 | 0,00359 |
| CTPS Digital | digital | texto | 1.740 | 115 | 0,00232 |
| Comprovante | scan/OCR | texto | 959 | 91 | 0,00141 |
| Contrato, Declaração, Procuração, FGTS, PCP | — | **não chamou** | 0 | 0 | 0 |
| **total** | | 4 de 9 | **8.164** | **1.076** | **0,01354** |

**≈ R$ 0,073 por autuação** (dólar a 5,40). O gate funcionou: 5 dos 9 documentos não
gastaram nada, porque a regra já havia resolvido tudo que aquele tipo de documento tem
autoridade para responder. Tempo: ~36 s a passada da regra + ~75 s a da IA (máquina
sem outras cargas; sob contenção pesada isso chegou a 8 minutos nas medições).

**Ganho medido: 23 → 25 campos.** Só `nome_pai` e `ctps` vieram exclusivamente da IA —
pouco, porque neste caso o `PCP TRAB-CIVEL.docx` (peça que o próprio escritório gera)
já entregava a qualificação inteira. Num atendimento real de cliente novo, que chega só
com RG, comprovante e TRCT, o ganho é maior. Rode com e sem IA antes de decidir: a tela
mostra os dois números.

### Recorte no bloco de conteúdo — o que faz a visão acertar

Documento pequeno digitalizado em folha A4 (RG, CPF, CNH, título) chega com a letra em
~8 px se a página for enviada inteira. Medido no RG real, **sem recorte**: 4 dos 6
campos vieram errados — `SSPO-CE` por `SSPDS-CE`, `ALDENEIRA` por `ALDENIRA`,
`FRANCIÉLDO` por `FRANCIELDO` — erros *plausíveis*, os que passam numa conferência
rápida. **Com recorte** (`docs_texto.caixa_conteudo` isola o cartão em 14% da página e
amplia): 6 de 7 campos corretos, incluindo o número do RG e um CPF que confere com o do
nome do arquivo da CTPS. Consumo praticamente igual (3.416 vs 3.440 tokens de entrada).

O recorte usa os **perfis de tinta** por linha/coluna, não a caixa de tinta ingênua: numa
folha com sujeira de scanner, `Image.getbbox` devolve a página quase inteira.

**E só recorta quando o bloco tem cara de documento-cartão** — área ≤ 55% da folha *e*
razão largura/altura entre 0,40 e 2,50. A guarda não é decoração: recortar sem ela
derrubou a declaração real de **15 achados para zero**, porque o perfil ali devolve uma
faixa achatada (1438×439, razão 3,3) do meio da folha, não o documento. Medido:

| documento | banda | razão | decisão | achados |
|---|---:|---:|---|---:|
| RG (cartão em folha A4) | 14% | 1,25 | **recorta** | 8 |
| Declaração (folha de texto) | 20% | 3,28 | página inteira | 15 |
| TRCT (formulário cheio) | 72% | 0,65 | página inteira | 17 |

**Achado de brinde da mesma medição:** os campos vindos da IA não passavam pelo portão
de plausibilidade (só os da regra passavam), e a frase *"Não consta no documento"* entrou
no dossiê como se fosse o número da CTPS. Hoje os dois caminhos passam pelo mesmo filtro.

### Gate humano e custo

- A IA **não roda sozinha**: `usar_ia` só vem de clique explícito, e o prompt pede
  apenas os campos que a regra não resolveu **e** que aquele tipo de documento tem
  autoridade para responder. Tokens de entrada/saída aparecem por documento na tela.
- Chave de IA sai de `core/uriel_credenciais.py` (por tenant — CLAUDE.md §0.8). Sem
  chave, o botão degrada e diz o motivo.
- Achado de IA entra com teto de confiança **0,80**: nunca alcança o 0,95 do dígito
  verificador. É hipótese qualificada, não fato.
- Nada é gravado no NEXTT por esta tela. Ela para na planilha; a gravação continua
  sendo o fluxo confirmado do passo 4.

### Peças

Modelos `.docx` com placeholders em `modelos/` (ver `modelos/README.md`).
`modelos/pcp_trab_civel.docx` foi gerado a partir do PCP real do escritório e traz as
três peças (procuração, contrato, declaração). O gerador também sabe o caminho inverso
(`pecas.criar_modelo`): pega um PCP preenchido, troca os dados do cliente por
placeholders e **audita o resíduo** — sem essa auditoria, um modelo com PII de cliente
antigo circularia como se fosse limpo.

A peça de **Atendimento Processual** continua saindo do NEXTT, depois do import
(passo 5, `criacao_pasta.py`) — ela exige `idProcesso` e carimba autoria pelo usuário
autenticado.

---

## Canal de chat (entrada por Telegram / WhatsApp)

Segundo bico de **entrada** da mesma autuação: o atendimento manda os documentos pelo
chat, o sistema processa e responde com o resumo + o link da tela.

O transporte é trocável — Telegram hoje (para validar o fluxo), WhatsApp depois.
A camada de negócio (`canal_mensageria.py`) não sabe qual está embaixo.

```
cliente/equipe --(documentos)--> chat --> driver --> autuação (a mesma da tela)
                                                  |
                                    "recebi" na hora + processa em 2º plano
                                                  |
                       <--(resumo + link p/ conferir e gerar a procuração)--
```

**A peça NÃO volta pelo chat, de propósito.** A procuração só sai depois que alguém
confere o dossiê na tela (CLAUDE.md §0.1). O campo que só a IA lê é justamente o mais
sujeito a erro — medido: o órgão emissor saiu errado no RG real. Peça jurídica com dado
não conferido circulando por WhatsApp é risco que a economia de dois cliques não paga.

### Dois drivers, mesma interface

### Três drivers, mesma interface

| driver | o que é | infra necessária | custo | risco |
|---|---|---|---|---|
| `telegram` | Bot API por **long polling** (`getUpdates`) | **nenhuma** — sem webhook, sem túnel, sem domínio, sem aprovação | zero | nenhum |
| `meta_cloud` | WhatsApp Business Platform oficial. Número verificado, webhook HTTPS, HMAC | túnel/HTTPS público + app aprovado na Meta | sem custo na janela de 24 h (o cliente escreve primeiro — sempre o caso aqui) | nenhum |
| `evolution` | Evolution API / Baileys, QR num WhatsApp comum | servidor Evolution | zero | **viola os Termos do WhatsApp; o número pode ser banido sem aviso** |

Trocar de um para o outro é **uma linha** (`driver`) em `config/mensageria.json`.

**Por que Telegram primeiro:** o caminho difícil da integração não é o transporte — é a
sessão por remetente, a allowlist, a deduplicação, o processamento assíncrono e a
resposta. Tudo isso é comum aos três. O Telegram deixa validar esse miolo **hoje**, sem
domínio, sem túnel e sem esperar aprovação da Meta. Quando o WhatsApp sair, o que muda é
uma linha de config — não o fluxo.

### Por que o processamento é assíncrono

A Meta espera `200` em poucos segundos e **reenvia o evento** se o webhook demorar; no
Telegram, um `getUpdates` travado no OCR para de receber mensagens. O OCR
leva 20-30 s por documento. Processar dentro do webhook geraria timeout e autuação
duplicada. Então o webhook só confirma; o pipeline roda em thread e a resposta chega
depois.

### Três travas no endpoint público

1. **Assinatura do provedor** — HMAC-SHA256 do corpo cru com o app secret (Meta) ou
   segredo compartilhado em header (Evolution). Corpo reserializado quebra o HMAC, por
   isso a rota lê os bytes crus. **No Telegram não existe endpoint público**: quem abre a
   conexão somos nós, autenticados pelo token — não há superfície para assinar.
2. **Allowlist de remetentes** — lista vazia **recusa tudo** (falha fechada). Um webhook
   público que aceita qualquer número é um canal aberto para o mundo gravar PDF no disco.
3. **Tetos** — 60 mensagens/hora por remetente, mais os limites de documento e tamanho
   que a autuação já impunha.

### Sessão por telefone

Documentos do mesmo número dentro de **6 h** caem na mesma autuação — o atendimento manda
RG, depois comprovante, depois CTPS em mensagens separadas, e é um atendimento só.
`pronto` processa; `cancelar` começa do zero. Reenvio do mesmo arquivo é detectado por
SHA256 e não duplica.

### Configurar — Telegram (validação, 5 min)

1. No Telegram, fale com **@BotFather** → `/newbot` → escolha nome e username. Ele devolve
   o token.
2. `TELEGRAM_BOT_TOKEN=<token>` em `config/.env`. **Nunca no chat, nunca no git.**
3. Abra o chat do bot e mande `/start`. Para descobrir seu `chat_id`:
   `python backend/verificar_canal.py --quem` (com o servidor parado — dois `getUpdates`
   competem pelo mesmo offset).
4. Ponha o `chat_id` em `remetentes_autorizados` e `habilitado: true` em
   `config/mensageria.json`.
5. Reinicie o servidor. O poller sobe sozinho no startup (`iniciar_polling_se_configurado`).
6. `python backend/verificar_canal.py` confere tudo e diz **onde arrumar** cada pendência.

Nada disso precisa de túnel. `url_publica` só monta o link da resposta — se for abrir no
celular, use o IP da rede (`http://192.168.x.x:8770`) ou o túnel.

### Configurar — WhatsApp oficial (depois)

1. `driver: "meta_cloud"` + `phone_number_id` em `config/mensageria.json`.
2. `WHATSAPP_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` em `config/.env`.
3. Túnel HTTPS público (abaixo) → webhook a cadastrar: `<url>/api/whatsapp/webhook`.
4. `python backend/verificar_canal.py` — ele pergunta ao Graph API se o token vale e
   confere o HMAC com a mesma conta que a Meta faz.

### Túnel (`TUNEL.ps1`)

| comando | resultado |
|---|---|
| `.\TUNEL.ps1` | túnel **rápido**: URL aleatória `*.trycloudflare.com`, **muda a cada reinício** |
| `.\TUNEL.ps1 -Login` | login no Cloudflare pelo navegador (uma vez por máquina) |
| `.\TUNEL.ps1 -Nomeado -Dominio autuacao.seudominio.com.br` | túnel **nomeado**: URL fixa, cria o DNS e o config |

O túnel nomeado exige **um domínio dentro da conta Cloudflare** (nameservers apontando
para lá) e o login pelo navegador — nenhum dos dois dá para automatizar daqui. Enquanto
não existir, o rápido funciona; o preço é reeditar o webhook na Meta a cada reinício.

`GET /api/whatsapp/status` diz **o que falta**, não só "desligado" — e, no Telegram,
mostra o estado do poller (canal ligado ≠ bot ouvindo).

`usar_ia` começa em `false` (leitura por regra, 0 token). Ligue quando o volume
justificar os ~R$ 0,08 por autuação.

### Testado (2026-08-18, sem depender do WhatsApp)

Driver com a rede simulada, assinatura HMAC e parse do formato da Meta reais, documentos
reais: assinatura inválida → 403; remetente fora da allowlist → recusado; dois documentos
seguidos → mesma autuação; reenvio → duplicata detectada; `pronto` → processa e responde
com resumo + link. No teste (RG + comprovante, sem IA) a resposta avisou
`FALTA preencher: nome_completo_razao_social` — correto: sem CTPS e sem IA, o RG sozinho
não entrega o nome, e o canal diz isso em vez de fingir que deu certo.

---

## Vínculos — apontar sistemas e saber o que mudou em cada ponta

> "verificar como lexis web sincroniza processos, atividades, etapas, movimentações,
> e implementar também nesse sistema para poder apontar os sistemas que quero que
> sejam vinculados e monitorados para saber o que mudou em cada ponta para deixar
> ambas atualizadas" — Felipe, 2026-08-26

### O que o Lexis Web já fazia, e por que não bastava

`core/sync_incremental.py` (1.200+ linhas) roda 4 fases — publicações DJE, processos,
atividades, movimentações — comparando `nextt_atualizado_em` local contra o remoto,
com job tracking, cancelamento por item e checkpoint para retomar. Do lado da escrita
existem `core/nextt_escrita.py` (dry_run por padrão) e `core/nextt_fila.py` (outbox com
dedup por `sha1(operação | alvo | campos materiais)`).

Resolve o problema **dele**, que é de mão única: NEXTT manda, o cérebro obedece.

Para manter **duas** pontas em dia a pergunta é outra — *qual das duas mudou?* — e
timestamp não responde. Se os dois lados divergem, o de data mais nova tanto pode ser
o que recebeu a correção quanto o que recebeu o erro.

### O modelo: separar "divergem" de "quem se mexeu"

```
divergem?    ->  A_agora  x  B_agora        enquanto for verdade, é relatado
quem mexeu?  ->  A_agora  x  visto_em_A   e   B_agora  x  visto_em_B
```

Guardar as **duas últimas observações**, uma por lado. As categorias:

| categoria | o que significa | vira ordem? |
|---|---|---|
| `conflito` | os dois mexeram no MESMO campo | **não** — decisão humana |
| `mudou_em_a` / `mudou_em_b` | só um lado se mexeu | sim, na direção certa |
| `mudou_em_ambos_sem_colisao` | mexeram em campos diferentes | sim, dos dois lados |
| `divergente_parado` | divergem e **ninguém** mexeu | não — não há lado "novo" |
| `divergente_primeira_vez` | primeira observação da linha | não — não dá para atribuir |
| `so_em_a` / `so_em_b` | existe de um lado só | não |

**`divergente_parado` é a categoria que mais importa no acervo**: é a divergência
velha, a que ninguém nota justamente porque não muda.

A primeira versão guardava "o estado acordado" em vez da observação por lado. O teste
sobre **250 processos reais** derrubou a ideia numa passada: linha que nunca concordou
jamais ganhava registro, então ficava sem atribuição para sempre. Está registrado no
`backend/teste_vinculo_real.py` para não voltar.

### Apontar os sistemas

`config/vinculos.json` — arquivo, não código:

```json
{ "nome": "nextt-x-cerebro", "a": "nextt:rrodrigues", "b": "cerebro:R.RODRIGUES",
  "entidade": "processos", "campos": ["fase", "situacao", "encerramento"] }
```

Pontas de hoje (`GET /api/vinculos/pontas`):

| ponta | entrega | escreve |
|---|---|---|
| `cerebro:<tenant>` | processos, atividades, etapas | **não** (CLAUDE.md §4) |
| `nextt:<tenant>` | processos | pelo `core/nextt_escrita.py` do Lexis |
| `autuacoes` | processos | não — documento não recebe correção |

A chave canônica de `processos` é o **CNJ**, nunca o `nextt_id`: num vínculo
NEXTT ↔ NEXTT o mesmo processo tem id diferente em cada instalação.

### O portão

Nada escreve sozinho. `rodar` compara e enfileira; `decidir` é humano; `aplicar` só
mexe em ordem aprovada **e ainda assim nasce em `dry_run`**.

```
POST /api/vinculos/{nome}/rodar          compara e enfileira
GET  /api/vinculos/{nome}/diferencas     o que mudou, linha a linha
GET  /api/vinculos/{nome}/ordens         a fila
POST /api/vinculos/{nome}/decidir        aprovar / rejeitar
POST /api/vinculos/{nome}/aplicar        executa aprovadas (dry_run default)
```

### As guardas que existem por medida, não por hipótese

**Leitura parcial aborta a rodada.** Se o NEXTT responde 200 com 40 dos 10.000
processos, o diff conclui que 9.960 "só existem no cérebro". Medido no teste: uma
ponta entregando 20 de 249 linhas abortou com *"acervo não encolhe pela metade,
leitura sim"*.

**Ruído de formato não é mudança.** `Fortaleza/CE` = `FORTALEZA - CE` = `Fortaleza / ce`;
`1500` = `1.500,00`; `2026-03-15T10:22:31Z` = `15/03/2026`. Sem isso o relatório acusaria
divergência em quase toda comarca. Sinônimo **não** é normalizado — `arquivado` e
`baixado` seguem diferentes, e quem decide se são a mesma coisa é o humano.

**Ordem que falha não avança a memória**, e 504 é classificado como transiente sem
nunca ser repetido cego — é a cicatriz do `nextt_fila.py`: o NEXTT salva e corta, e
quem repete cria duplicata.

### Primeira rodada real: NEXTT × cérebro (2026-08-26)

Não foi preciso colar token nenhum. O login automático (`POST /api/Auth/entrar`) já
estava habilitado e usuário/senha dos três tenants já estavam no `config/.env` — só
as chaves `NEXTT_TOKEN_*` estavam vazias, e elas não são necessárias.

```
nextt:rrodrigues       10.580 de 10.580 linhas    376 s
cerebro:R.RODRIGUES    10.560 linhas               63 s   (75 duplicadas descartadas)

igual         10.482   99,1%
DIVERGENTES       98
```

Divergências por campo:

| campo | quantas |
|---|---|
| `situacao` | **77** |
| `adversa` | 4 |
| `cliente` | 2 |
| `encerramento` | 1 |
| só no NEXTT | 20 |

O padrão em `situacao` é o cérebro **atrasado** em relação ao NEXTT:

```
40x  NEXTT=TRAMITAÇÃO JUDICIAL (CONHE...   cérebro=EM MESA JUDICIAL
 8x  NEXTT=TRAMITAÇÃO JUDICIAL (CONHE...   cérebro=SOBRESTADO JUDICIAL
 4x  NEXTT=TRAMITAÇÃO JUDICIAL (CONHE...   cérebro=TRAMITAÇÃO ADMINISTRATIVA
 3x  NEXTT=EM MESA JUDICIAL                cérebro=SOBRESTADO JUDICIAL
```

E um processo **encerrado no NEXTT em 29/07/2026 que o cérebro ainda considera aberto**.

`situacao_nextt` no cérebro é, por definição, cópia da situação do NEXTT — então aqui
não há ambiguidade sobre quem está certo. **O remédio não é escrever por este sistema**:
é rodar o `scripts/sincronizar_cerebro.py` do Lexis Web. O vínculo faz o que foi pedido —
diz o que mudou em cada ponta — e aponta para o caminho que já existe.

### Dois defeitos que só a rodada real revelou

**1. A leitura vinha pela metade, e parecia certa.**

Primeira rodada: 3.383 linhas do NEXTT, e o relatório acusou **7.178 processos "só
existem no cérebro"**. Número plausível, relatório inteiro, tudo errado. A causa:

```
finalizados=False    3.383    em andamento
finalizados=True     7.197    finalizados
recordsTotal        10.580  =  3.383 + 7.197
```

A paginação para em `recordsFiltered`, e o adaptador lia só a primeira face. Os 7.197
finalizados viraram divergência inventada.

A guarda que eu tinha (`QUEDA_SUSPEITA`, "caiu em relação à última vez") **não pegou** —
ela precisa de uma última vez, e o erro estava justamente na primeira. Guarda nova
(`COBERTURA_MINIMA = 0.98`): quando a fonte **declara** seu total, confere-se contra ele.
Funciona na primeira rodada, que é quando importa.

**2. Os nomes dos campos do NEXTT estavam adivinhados.**

Sem token, mapeei `numeroProcesso`, `orgaoJulgador`, `descricaoEtapa`. Quando o login
passou a funcionar, quase tudo voltou nulo. Os nomes reais, com preenchimento medido
sobre 300 linhas:

```
situacao       99%       vara                 0%   \
cliente       100%       comarca              0%    |  moram no endpoint de
parteAdversa   98%       tribunal             0%    |  detalhe (Processo/Item),
tipoAcao       99%       valorCausa           0%    |  um HTTP por processo
unidade       100%       dataUltimoAndamento  0%   /
numero (CNJ)   18%   <-- ver abaixo
```

Os de 0% saíram do vínculo: comparar contra nulo faria o cérebro parecer ter dado que
o NEXTT "perdeu".

### Segunda passada: o ciclo completo, com uma mudança de verdade no meio

```
nextt:rrodrigues     10.580 de 10.580    408 s   (com repetição por página)
cerebro:R.RODRIGUES  10.560                123 s

memória da rodada anterior: 10.580 chaves

igual              10.482
DIVERGENTES            98
   divergente_parado      77
   so_em_a                20
   mudou_em_a              1   <-- alguém mexeu entre as duas passadas
```

As 77 divergências de `situacao` viraram **`divergente_parado`**: continuam visíveis,
sem virar ordem, porque ninguém se mexeu — é a divergência velha do acervo, e ela
pede decisão de qual valor está certo, não propagação.

E uma mudou **entre as duas rodadas**, num intervalo de ~20 minutos. O sistema
atribuiu à ponta certa e gerou **uma** ordem:

```
motivo            mudou_em_a
chave             10657                  (nextt_id)
campo             situacao
de                nextt:rrodrigues
para              cerebro:R.RODRIGUES

visto antes       EM MESA JUDICIAL
valor no destino  EM MESA JUDICIAL
valor proposto    AGUARDANDO AMADURECIMENTO DO PROCESSO

estado            aguardando_aprovacao
```

Isso é o ciclo inteiro funcionando sobre o acervo real: leu as duas pontas por
completo, distinguiu a divergência parada da mudança nova, atribuiu ao lado certo,
propôs o acerto — e **não escreveu nada**.

A ordem aponta para o cérebro, que não aceita escrita por aqui (CLAUDE.md §4). Ao ser
aplicada, ela falha com a mensagem dizendo que o caminho é o
`scripts/sincronizar_cerebro.py` do Lexis. É o comportamento correto: o vínculo
**detecta e aponta**; quem escreve no cérebro é o dono dele.

### A guarda P3 se provou numa falha real (2026-08-26)

A segunda passada abortou sozinha:

```
segunda passada: 262s
PARCIAL: nextt:rrodrigues: HTTPSConnectionPool(host='v2-api.nexttjuridico.com.br',
         port=443): Read timed out. (read timeout=60)
```

Não foi simulação. O NEXTT parou de responder no meio da paginação, e o comportamento
foi o desenhado:

- rodada marcada como **parcial**;
- **nada** comparado — sem isso, os processos ainda não lidos apareceriam como "só
  existem no cérebro", exatamente o falso relatório de 7.178 linhas de antes;
- **nada** enfileirado;
- a memória **não avançou** — conferido no disco: `visto_*.json` seguia com as 10.580
  chaves da rodada completa, `dif_*.json` com as 98 divergências, e `ultima_*.json`
  ainda marcando `parcial=false`.

Uma rodada que falha não custa nada além do tempo. Era esse o objetivo.

### Mas o tempo importa: repetição por página

Uma varredura do acervo são ~53 requisições e leva 6 minutos. Com timeout de 60 s,
**uma** página lenta jogava fora as outras 52.

Consertado no adaptador: cada página repete até 3 vezes com recuo (2 s, 4 s), e o
timeout do cliente subiu para 120 s.

Vale marcar a diferença, porque é fácil confundir com a regra oposta que existe no
`nextt_fila.py`:

| | repete? | por quê |
|---|---|---|
| **leitura** de página | sim, à vontade | reler não cria nada |
| **escrita** após 504 | **nunca** | o NEXTT salva e corta — repetir cria duplicata |

### A chave depende do par, não da entidade

O desenho original fixou o CNJ como chave de `processos`, "o único identificador comum
às três pontas". A listagem real desmentiu: **só 18% das linhas do NEXTT trazem CNJ** —
o resto é procedimento sem número judicial, que num escritório previdenciário é a
maioria. Chavear por CNJ marcaria 82% do acervo como "só existe no cérebro".

| par | chave | por quê |
|---|---|---|
| cérebro × NEXTT | `nextt_id` | o cérebro guarda o id do NEXTT em 98% das linhas |
| NEXTT × NEXTT | `cnj` | o mesmo processo tem id **diferente** em cada instalação |

**Achado de dado, de brinde:** o cérebro tem **75 `nextt_id` repetidos** (10.635 linhas,
10.560 ids distintos). A leitura conta e descarta o repetido em vez de sobrescrever em
silêncio — mas é defeito que vale corrigir na origem.

### Estado

| verificado | como |
|---|---|
| motor de comparação | `backend/teste_vinculo.py` — **11/11** |
| orquestrador sobre dado real | `backend/teste_vinculo_real.py` — 250 processos, **6/6** |
| SQL dos adaptadores | 3 entidades do cérebro, campos certos, zero colisão de chave |

| vínculo `nextt-x-cerebro` sobre o acervo real | 2 rodadas completas, 10.580 x 10.560 |

**Não verificado:** `nextt-x-nextt` e `nextt-x-autuacoes` nunca rodaram. O primeiro precisa que o login do tenant `seeaconce` seja exercitado; o segundo depende de haver autuação com CNJ identificado. E a aplicação de ordem (`aplicar` com `dry_run=False`) nunca escreveu numa ponta real — só nas pontas falsas do teste.

## Casamento de IDs entre dois NEXTT (2026-08-31)

> "os IDs de processos, clientes, atividades e etapas são diferentes... quando o
> SEEACONCE cadastrar um novo processo devemos transpor para o nosso e casar os IDs"

### Casar é diferente de estar casado

São duas coisas que parecem uma só, e confundi-las é o que corrompe dado numa
sincronização de duas mãos:

```
CASAR          probabilístico, acontece UMA vez.  "estes dois parecem o mesmo"
ESTAR CASADO   determinístico, vale para sempre.  "estes dois SÃO o mesmo"
```

Depois de pareado, **nunca mais se compara conteúdo para decidir identidade**. Se
alguém corrigir o nome de um cliente, o casamento por conteúdo quebraria o par e o
sistema criaria um duplicado do outro lado — justamente no caso em que ele deveria
dizer "mudou o nome aqui". O par tem que sobreviver à mudança do conteúdo: é ele que
permite falar em mudança.

`backend/pares.py` guarda `(entidade, id_a, id_b, como, confiança, evidência)` em
JSONL — aditivo e legível a olho nu, que importa quando alguém for auditar por que
dois registros foram considerados a mesma pessoa.

O **método** é gravado porque par por CPF válido não vale o mesmo que par por
assinatura composta. Sem isso, todo par vira igualmente confiável — que é o mesmo que
nenhum ser.

| método | confiança | vira par sozinho? |
|---|---|---|
| `criacao` — nasceu pareado | 1,00 | sim |
| `humano` | 1,00 | sim |
| `cnj` | 0,99 | sim |
| `documento` (CPF/CNPJ) | 0,98 | sim |
| `assinatura` (cliente + tipo + abertura) | 0,55 | **não** — vira pendência |

### A ordem de dependência não é opcional

```
clientes    documento (CPF/CNPJ)
   ↓
processos   CNJ quando existe;  senão assinatura composta (precisa do cliente pareado)
   ↓
atividades  (processo pareado, tipo, data)
etapas      (processo pareado, data, etapa, motivo)
```

Inverter não dá erro — dá pareamento ruim, que é pior porque não aparece.

### Resultado da primeira rodada real

```
CLIENTES                          PROCESSOS
  SEEACONCE      2.748              SEEACONCE        706
  R.RODRIGUES    8.230              R.RODRIGUES   10.580
  docs únicos    2.612 / 7.671      com CNJ        458 / 7.191
  PAREADOS         187              sem CNJ        248 / 3.365
  pendências         1              PAREADOS          72
  sem par     2.425 / 7.484         pendências         4
                                    só num lado  386 / 7.119
```

**259 pares** estabelecidos, **5 pendências**. Nada foi criado.

### Dois defeitos de dado que o casamento expôs

**36 documentos repetidos no R.RODRIGUES** (mesmo CPF, cadastros diferentes) e 1 no
SEEACONCE. Para esses o pareamento é **ambíguo** — escolher um dos cadastros seria
decidir no escuro qual recebe o dado do cliente. Ficam de fora do automático, como
pendência com os ids.

**4 CNJs repetidos no R.RODRIGUES** — o mesmo processo judicial cadastrado mais de
uma vez no nosso próprio acervo.

### Uma medição minha que estava errada

Eu havia dito que o R.RODRIGUES tinha "~18% com CNJ". A leitura completa mostra
**7.191 de 10.580 = 68%**. Os 18% vieram de amostrar só a listagem de processos **em
andamento** — os finalizados são majoritariamente judiciais e têm CNJ. A conclusão de
desenho não muda (a chave do par cérebro×NEXTT continua sendo o `nextt_id`), mas o
número estava errado e informou a conversa.

### A guarda de cobertura pegou o terceiro defeito de leitura

A primeira tentativa abortou:

```
nextt:seeaconce/processos  leu   458 de    706 (65%)
nextt:rrodrigues/processos leu 7.195 de 10.580 (68%)
```

Causa: `casamento._ler` pedia a leitura com a chave default, e a ponta NEXTT
**descarta linha sem CNJ** num vínculo por CNJ — então os processos administrativos
nem chegavam ao casamento. Justamente quem precisa ver tudo é o casamento: é ele que
decide quem é par de quem. Corrigido para ler sempre pelo id próprio da ponta e
indexar por CNJ depois.

### O que falta para a sincronização de duas mãos

Medir está feito; escrever não. Falta:

- **criação com reconciliação por evidência** — o NEXTT devolve 504 *depois* de
  salvar (cicatriz registrada no `core/nextt_fila.py` do Lexis). Numa criação isso
  significa: o registro existe, você não recebeu o id, e repetir cria duplicata. A
  ordem tem que registrar a **intenção** (id de origem + assinatura) *antes* do POST,
  e depois de um 504 **procurar** o registro no destino em vez de repetir.
- **rota de escrita** — decidido: passa pelo `core/nextt_escrita.py` do Lexis, que já
  tem os endpoints catalogados por HAR, o `dry_run` por padrão e a regra do 504.
- **autoridade por campo** — com dois escritórios editando os mesmos 72 processos,
  conflito vai acontecer. Hoje todo conflito espera decisão humana, que é o default
  certo até alguém dizer o contrário.


## Criação com pareamento (2026-08-31)

Criar é a operação mais perigosa de uma sincronização, por um motivo específico do
NEXTT que o Lexis já pagou para descobrir: **o proxy devolve 504 depois de o backend
ter salvo**. A criação deu certo, você não recebeu o ID, e as duas saídas óbvias são
ruins:

```
repetir   ->  cria duplicata
desistir  ->  registro órfão no destino, sem par, que a próxima rodada tenta criar de novo
```

A resposta é a terceira: **procurar**. Por isso a intenção é gravada *antes* do envio,
com uma assinatura que permita reconhecer o registro depois.

### A sequência é o desenho

```
1. grava 'tentando' EM DISCO        <- antes do POST, sempre
2. envia
3. ok    -> 'criada' + par gravado (método `criacao`, confiança 1.00)
   504   -> 'verificar'   NUNCA reenvia
   erro  -> 'falhou'
```

O passo 1 é o que salva do pior caso: processo morto entre o envio e a resposta. Na
passada seguinte a intenção está em `tentando`, e o sistema sabe que existe um
registro possivelmente criado lá — vai procurar, não reenviar.

`reconciliar` trata `verificar` e `tentando` juntos, de propósito: o risco é idêntico.

| resultado da busca | o que acontece |
|---|---|
| achou | par gravado por evidência, intenção fechada |
| não achou | volta para `aprovada` — agora **com evidência** de que não há duplicata |

### A dependência é aplicada no planejamento

Processo referencia cliente. Se o cliente ainda não tem par no destino, a intenção
nasce **bloqueada** e não pode ser aprovada. Sem isso, o processo seria criado sem
dono ou pendurado no cliente errado — erro que não dá sintoma na hora.

Há um segundo bloqueio, menos óbvio: **processo sem CNJ e sem cliente pareado não tem
assinatura reconhecível**. Criar um registro que não se saberia reconhecer depois de
um 504 é exatamente o cenário que produz duplicata invisível. Melhor nem planejar.

### O plano real, SEEACONCE → R.RODRIGUES

```
origem              706 processos,  72 já com par
planejadas          634
   livres           110
   bloqueadas       524

bloqueios
   cliente sem par              524
   sem assinatura reconhecível  162
```

**Só 110 dos 634 podem ser criados hoje.** Os 524 restantes esperam o cliente existir
aqui — e isso quantifica a dependência real: a transposição de processos em massa
passa, primeiro, pela importação de ~2.400 clientes.

E aí aparece uma lacuna do NEXTT catalogado: **não existe `criar_cliente` por API**.
O `core/nextt_escrita.py` do Lexis tem processo, atividade e etapa. O caminho de
cliente é a importação por planilha (`upload_anexo → validar_cliente_excel →
commit_cliente_excel`), que o próprio Transpositor já implementa e que tem gate
humano próprio.

### Rota de escrita

Decidido: passa pelo `core/nextt_escrita.py` do Lexis. Ele já tem os endpoints
catalogados por HAR, o `dry_run` por padrão, `max_retries=0` (anti-duplicação) e o
tratamento de 504 como `verificacao_necessaria`. Um segundo caminho de escrita
nasceria **sem as cicatrizes do primeiro** — que é como se repete um erro já pago.

### Verificado

`backend/teste_criacao.py`, 7 casos, **todos passando**. O caso central não dá para
reproduzir contra o NEXTT real sem sujar o acervo: com ponta falsa dá para forçar o
504-depois-de-salvar e conferir que o sistema nem reenvia nem desiste.

| caso | prova |
|---|---|
| planejar | não envia nada, e replanejar não duplica |
| portão | sem aprovação não cria; `dry_run` não envia |
| criação normal | par nasce junto, método `criacao`, confiança 1.00 |
| **504 tendo salvo** | não reenvia, procura, acha, grava o par |
| 504 sem ter salvo | não acha, libera para reenvio com evidência |
| intenção bloqueada | aprovação recusada |
| morte no meio do envio | `tentando` reconcilia igual ao 504 |

Um oitavo caso apareceu por acidente: dois destinos de teste geraram o mesmo id, e a
tabela **recusou o par como conflito** em vez de sobrescrever calada. Era defeito do
teste, mas mostrou a guarda funcionando.


## Correlação de ids com pergunta ao humano (2026-09-22)

> "poder sinalizar o que quero levar do ambiente r.rodrigues para o ambiente do
> seeaconce e, o mais importante, que o sistema entenda a correlação entre IDs
> diferentes e, caso não encontre, peça ao usuário o ID correlato" — Felipe, 2026-09-21

O pedido nasceu de uma ausência na tela: a aba **Transpor do NEXTT** não oferece o
R.Rodrigues como origem. Não é filtro a menos — o destino é um valor global
(`config.DESTINO`), a sessão não guarda destino, e mapper, vocabulário, overrides e
dedup são todos de mão única (sindicato → R.Rodrigues). Liberar o R.Rodrigues no
seletor faria o passo 4 gravar o acervo do R.Rodrigues **nele mesmo**.

O centro do pedido, porém, não é o seletor: é a **identidade entre os dois NEXTT**.
E isso já tinha metade pronta (`pares.py`, `casamento.py`, 259 pares gravados) e
metade faltando: nada perguntava ao humano.

### Fase 1 — o que existe agora (nada escreve em NEXTT nenhum)

Cartão **4 · Correlacionar registros** na aba Pontes, sobre a ponte
`seeaconce-x-rrodrigues` (declarada agora em `config/vinculos.json`; a tabela de
pares já vivia sob esse nome desde o casamento de 2026-08-31, mas a tela não a
alcançava). O desenho, em uma linha:

```
já tem par?  ->  gente já disse que não existe?  ->  o destino tem UM que bate?  ->  PERGUNTA
```

Cada seta é uma fonte mais fraca que a anterior. Par gravado vale para sempre.
Ausência vale até um par aparecer. A busca por evidência só vira par sozinha quando
o resultado é **um** e a evidência é forte (CNJ 0,99 · documento 0,98) — dois
resultados não são "um a mais", são a prova de que a máquina não pode escolher. E
a pergunta é o fim da linha do sistema: quem responde é a pessoa.

| veredito | o que a tela mostra | o que a pessoa pode fazer |
|---|---|---|
| `pareado` | `#id de lá`, método, confiança, quando | desfazer o par (pede motivo) |
| `pergunta` | motivo, candidatos (se ambíguo), sugestões **não conferidas**, dependência | digitar o id de lá → **Conferir** → Confirmar par; ou **Não existe lá** |
| `ausente` | quem disse, quando, nota | desfazer |

**O id digitado é o par mais forte e o mais fácil de errar.** Par por `humano` nasce
com 1,00 e nunca mais é questionado; um dígito trocado faz o dado de um cliente fluir
para o cadastro de outro, e o sistema defende esse erro como verdade. Por isso
`parear_humano` não grava direto: lê os dois registros, põe lado a lado, e se um
identificador forte (CNJ, documento) existe nos dois e **difere**, recusa — a não ser
que a pessoa marque, em caixa separada, que sabe disso. A decisão continua sendo
dela; o que o sistema garante é que ela viu.

**Sugestão não é candidato.** Quando o documento não é encontrado, o Select2 do NEXTT
traz nomes parecidos; quando o processo não tem CNJ mas o **cliente já está pareado**,
a lista dos processos daquele cliente do outro lado é curta e a pessoa reconhece o
certo pelo tipo, situação e abertura (é a ordem de dependência clientes → processos
posta em uso). Nada disso identifica: aparece rotulado *não conferido*, o clique só
preenche o campo, e a conferência lado a lado continua a seguir.

### Três livros, não um (`data/pares/`)

```
pares_<v>.jsonl        quem É quem                  (este registro = aquele)
ausencias_<v>.jsonl    quem NÃO está do outro lado  (gente olhou e não achou)
pendencias_<v>.jsonl   o que a máquina não soube decidir, e o desfecho
```

A ausência existe porque "qual é o id de lá?" tem três respostas, não duas: "é
este", "não sei" e "**não existe lá**". Sem gravar a terceira, o sistema faria a mesma
pergunta toda vez — e quem responde para de responder. É decisão humana datada,
**nunca inferida**: destino fora do ar vira `pergunta` com aviso, jamais `ausente`.

A pendência ganhou id determinístico e desfecho porque o arquivo só crescia: o
casamento gravava as mesmas 5 linhas a cada rodada. Agora `_pendencia` é idempotente,
pendência resolvida por gente sai da lista aberta (fica no arquivo como histórico), e
a que menciona um id recém-pareado fecha sozinha.

### Medido contra os dois NEXTT (somente leitura, 2026-09-22)

| o que | resultado |
|---|---|
| `Processo/Item` id inexistente | **404** nos dois tenants → `None` |
| `Pessoa/Item` id inexistente | **400 "Object reference not set…"** — não 404. A primeira versão classificava como falha de leitura (seguro, mas a mensagem enganava); corrigido e documentado em `_e_nao_encontrado` |
| candidatos por CNJ | exatamente o id do par, 3 s (Select2Detail + Datatable nas duas faces) |
| Select2 de cliente por **documento** | **não acha** — cru nem formatado |
| Select2 de cliente por **nome** | acha em 0,5 s → virou *sugestão* |
| índice de clientes (varredura) | **64–71 s** na primeira consulta (8.230 clientes), 0,0 s depois (cache 30 min) |

**Por que o índice decide, e não o Select2:** o R.Rodrigues tem 36 documentos
repetidos. Pelo nome, o Select2 devolve um deles e esconde o outro — e par automático
com duplicata invisível é exatamente o erro que este módulo existe para não cometer.
Um minuto por meia hora é o preço de "não achei" significar "não há".

### Verificado

- `backend/teste_correlacao.py` — 11 blocos, **74 pontos**, com pontas falsas: par
  único, ambíguo, sem evidência, destino fora do ar, conferência e recusa, ausência,
  conflito com desparear, clientes por documento, sugestões, orientação A/B, erro de uso.
- Rotas pelo `TestClient` (sem subir servidor): 23 pontos, inclusive 409 com
  `detail` + conferência, `DELETE` de ausência, 400/404.
- Leitura real dos dois NEXTT com pares existentes como gabarito (tabela acima).
- `teste_criacao.py` e `teste_vinculo.py` continuam passando; a tabela real (259
  pares, 5 pendências) carrega no loader novo com ids atribuídos às pendências antigas.

### O que a fase 1 **não** faz — e as fases seguintes

- Não escreve em NEXTT. `PONTAS_QUE_ACEITAM_ESCRITA` continua `{nextt:apresentacao}`.
- Só processos e clientes (decisão de 2026-09-22). Atividades e etapas dependem do
  par do processo e entram depois.
- **Fase 2:** marcar o que levar e montar o plano (`transposicao.planejar` com
  `lado_origem="b"` já existe; falta o vocabulário por id — situação, tipo de ação,
  unidade têm ids diferentes em cada instalação, e hoje `_completar_processo` usa o
  primeiro item do Select2 como marcador provisório, que serve à apresentação e não ao
  SEEACONCE real).
- **Fase 3:** escrita no SEEACONCE pela API (decidido: o par nasce junto com a
  criação). Exige acrescentar `nextt:seeaconce` a `PONTAS_QUE_ACEITAM_ESCRITA` **num
  commit que só faça isso**, e criar cliente por API não existe no NEXTT catalogado —
  cliente continua entrando por planilha, que não devolve o id.

## Fase 2 — apontar o que levar, e o vocabulário por id (2026-09-22)

> "poder sinalizar o que quero levar do ambiente r.rodrigues para o ambiente do
> seeaconce" — a primeira metade do pedido de 2026-09-21.

Cartão **5 · Levar para o outro lado** na aba Pontes. A pessoa aponta ids de processo
na origem; cada um vira uma **intenção de criação** na fila que já existia
(`criacao.Fila`), com o payload no formato do `POST /api/Processo` (o mesmo shape do
PUT decifrado em `pontas._payload_update`), os ids **do destino** onde a tradução
existe, e os bloqueios ditos por extenso. **Nada é criado** — a escrita é a fase 3.

| resultado | o que significa |
|---|---|
| `ja existe la` | o processo tem par na tabela — não há o que criar |
| `pronta para criar` | cliente pareado, vocabulário obrigatório traduzido, assinatura reconhecível |
| `bloqueada` | falta algo, dito por extenso: `cliente #x sem par`, `situacao 'EM MESA JUDICIAL' sem correspondencia`, `sem CNJ e sem cliente pareado` |

Bloqueia o que a criação **exige**: cliente com par, tipo de ação, situação, unidade,
etapa, qualificação do cliente. Só avisa o que ela **aceita em branco**: parte adversa
sem par (seria criado sem ela), comarca/vara/tribunal/local/colaborador sem
correspondência, advogado sem correspondência (a fase 3 usa o padrão do destino).
Replanejar refaz o plano das intenções ainda `planejada` — é como o bloqueio sai
depois de parear o cliente (cartão 4) ou decidir o vocabulário — e **atualiza a mesma
intenção** em vez de duplicar. Intenção já aprovada não é tocada.

### O vocabulário fala em id, não em texto

O import por planilha (`vocabulario.py`) fala em texto: o NEXTT casa o nome e cria o
que não casa. A criação pela API fala em **id**: `situacao` é um inteiro, e o inteiro 7
é "EM MESA" numa instalação e "ARQUIVO" na outra. Mandar texto dá 400 sem explicação;
mandar o id da instalação errada dá **200 com o dado errado** — e o segundo é pior.

`depara_ids.py` guarda, por rota (`config/depara_ids_rrodrigues__seeaconce.json`),
`termo da origem → id do destino`:

```
decisão humana  ->  texto idêntico no destino (gravado como 'exato')  ->  PENDÊNCIA com sugestões
```

O exato também fica gravado pelo mesmo motivo de `pares.py`: casar por texto é
probabilístico, o par gravado é determinístico. Se alguém renomear o termo no destino,
o id continua certo. As sugestões vêm de duas fontes, nesta ordem: o **mapa textual
que o import por planilha já usa** (`vocabulario_map.json` + `decisoes_vocabulario.json`),
aplicado na direção certa — invertido quando a origem é o R.Rodrigues; e parecença de
texto (`difflib`). Sugestão nunca decide: `★` marca a que veio do mapa. Termo
obrigatório não aceita "deixar em branco".

Medido: para `RECLAMAÇÃO TRABALHISTA INDIVIDUAL / D. DO TRABALHO` do R.Rodrigues, o
mapa invertido sugere `TRABALHISTA RECLAMANTE /`, `TRABALHISTA RECLAMADA /` e
`TRABALHISTA /` do SEEACONCE — a inversa de um muitos-para-um não é única, e é
exatamente por isso que a escolha é humana.

### O Select2 corta em 100, e o que se faz com isso

| dimensão (R.Rodrigues) | `term=''` | varrendo por letra |
|---|---|---|
| tipo de ação | 101 | **278** |
| etapa | 102 | 170 |
| tribunal | 101 | 134 |
| colaborador | 290 (`NotServeside`) | 290 |

O Select2 com termo vazio devolve os 100 primeiros e não avisa. Um catálogo lido
assim casaria "exato" com o que coube na primeira página e mandaria o resto para a
pendência como se não existisse lá. Por isso `catalogo.py` responde a duas perguntas
por dois caminhos:

- **"este termo existe lá?"** — consulta **ao vivo** pelo próprio termo (1 requisição,
  ~0,5–1 s). Completa por construção: a busca é por trecho, e nenhum termo real tem
  100 vizinhos que o contenham. Para tipo de ação, tenta também só o nome antes do
  ` / ` (o texto do Select2 é `NOME / CATEGORIA`, a busca é pelo nome).
- **"o que há parecido lá?"** — a lista varrida por letra e dígito (36 requisições,
  ~12 s por dimensão grande, cache 24 h em `data/vocabulario/`). Pode faltar item; não
  importa, porque sugestão é palpite e o exato nunca depende dela.

A primeira versão varria também por **par** de letras quando uma letra cortava: 140 s
por dimensão e "incompleto" em três delas — porque `de` e `do` aparecem em quase todo
termo, e cortar em 100 num par assim não diz nada sobre item faltando.

Advogado não vem de Select2 (`AdvogadoSelect2Detail` responde 400 no SEEACONCE): vem
do Datatable de pessoas com `idTipoPessoa=4`, que funciona nos dois.

### O plano passa pelo resolvedor antes de planejar

O primeiro plano real mostrou o furo: `10586` do R.Rodrigues não tinha par e o plano
olhou **só a tabela de pares** — um processo que existisse lá sem par teria sua
duplicata planejada. Agora cada id passa primeiro pela correlação da fase 1 (busca por
CNJ no destino): par único e forte é gravado ali mesmo e o item sai como `ja existe
la`; ambíguo, conflito ou destino mudo **bloqueiam** ("sem isso não dá para garantir
que não existe lá") — nunca "não achei, então crio". Conferido com gabarito: o `#674`
do SEEACONCE é achado pelo CNJ em 0,5 s; o CNJ do `10586` não está lá, e por isso ele
segue para o plano.

E a segunda medição desse mesmo plano: o `Processo/Select2Detail` **não existe no
advojuridico** (SEEACONCE responde 404 sem JSON). A busca por CNJ tem dois caminhos
porque nenhum deles existe em toda instalação — Select2Detail falta no SEEACONCE, o
Datatable falta na apresentação. Um caminho que falha é cobertura a menos; os dois
falhando sobem como exceção, nunca como lista vazia.

### A chave da intenção ganhou a ponta

`criacao.Fila` chaveava por `(vínculo, entidade, id de origem)`. Com dois sentidos, o
processo 103 do SEEACONCE e o 103 do R.Rodrigues davam a **mesma** intenção — planejar
de B para A responderia "já existia" com o plano de A para B. A chave passou a incluir
a ponta de origem; as 634 intenções de 2026-08-31 são re-chaveadas na carga, sem
migração (o id gravado é recalculado do conteúdo).

### Partes adversas entram na correlação

O cartão 4 passou a aceitar `partes adversas`: mesma tabela de pessoas do NEXTT, índice
próprio (`idTipoPessoa=2`), sem sugestão por nome (o Select2 de cliente só lista
clientes). O plano precisa do id da adversa **lá** para `listaParteAdversaQualificacao`.

### Verificado

- `backend/teste_transposicao_ids.py` — 5 blocos, **38 pontos**: exato grava, pendência
  com sugestão do mapa invertido, obrigatória não aceita em branco, bloqueios e avisos,
  decidir + parear + replanejar libera a mesma intenção, payload com ids do destino,
  já pareado não vira intenção, aprovada não é tocada, catálogo fora do ar vira
  pendência.
- `teste_criacao.py` ganhou dois pontos: replanejar com dado novo atualiza; mesmo id
  de outra ponta não colide.
- Rotas pelo `TestClient`: 20 pontos (`/plano`, `/plano/replanejar`, `/depara`,
  `/catalogo`, 400 para em-branco em obrigatória, ponta não-NEXTT, lado inválido).
- Catálogo real: SEEACONCE inteiro em 9 s (11 dimensões, todas < 100); R.Rodrigues com
  varredura nas 4 grandes. Consulta ao vivo: `EM MESA` → id 5 no SEEACONCE em 1,0 s;
  `MATRIZ SOBRAL` → não existe lá (0,5 s); `RECLAMAÇÃO TRABALHISTA INDIVIDUAL / D. DO
  TRABALHO` → id 33 no R.Rodrigues pelo nome antes do ` / `.

### O que a fase 2 **não** faz — e o que falta para a 3

- Não cria nada em NEXTT nenhum. `PONTAS_QUE_ACEITAM_ESCRITA` continua
  `{nextt:apresentacao}`; liberar o SEEACONCE é um commit próprio.
- Não aprova. Aprovar só faz sentido quando criar é possível — entra com a fase 3.
- Cliente sem par continua o bloqueio mais comum, e **criar cliente por API não existe**
  no NEXTT catalogado. O caminho é a planilha, que não devolve o id: depois do import o
  par tem que ser redescoberto (cartão 4, por documento). A fase 3 precisa decidir se o
  Transpositor aprende a importar planilha **no SEEACONCE** (hoje o destino do import
  é um valor global) ou se a pessoa importa pela tela do NEXTT e volta ao cartão 4.
- `_completar_processo` (fase 3) ainda usa o primeiro item do Select2 como marcador
  para advogado/etapa quando faltam — com o de-para, o marcador só deve valer para o
  que a pessoa deixou em branco de propósito.

## Contrato NEXTT (reverse-engineered dos HARs)

- **API:** `https://v2-api.nexttjuridico.com.br` (SPA em `v2.nexttjuridico.com.br`).
- **Auth:** Bearer JWT no header `Authorization`. Tenant = segmento de path.
- **Leitura:** `POST /api/Processo/{t}/Datatable` (lista) · `GET /api/Processo/Item/{t}/{id}` (detalhe) · `GET /api/ProcessoAnexoNew/{t}/{id}` (anexos→Dropbox) · `GET /api/Pessoa/Item/{t}/{idPessoa}` (pessoa completa, *inferido*).
- **Import:** `POST /api/Anexo/{t}/` (multipart `File` → idAnexo) → `POST /api/ImportacaoDados/Validar{Cliente|Processo}Excel/{t}` `{idAnexo}` → `POST /api/ImportacaoDados/Dados{Cliente|Processo}Excel/{t}` `{idAnexo}` (commit).

---

## Para PLUGAR (3 passos)

1. **Slugs de origem** — em `config/tenants.json`, troque `REPLACE_SLUG_SEEACONCE` /
   `REPLACE_SLUG_SINTRACONDCE` pelo slug real (o segmento que aparece em
   `/api/.../<slug>/...` quando você está logado no ambiente deles).
2. **Tokens** — copie `config/.env.example` para `config/.env` e cole o token Bearer de
   cada tenant (F12 → Network → header `Authorization`, ou `localStorage.getItem('token')`
   no console do NEXTT logado).
3. **Rodar** — `Inicializador.bat` (cria venv, instala deps, sobe em
   `http://127.0.0.1:8770`). Mineração → revisão → validação → importar/baixar.

---

## Vocabulário (o ponto sensível)

Campos por NOME (`Situacao`, `Tipo_Acao`, `Unidade`, `Comarca`, `Vara`, `Tribunal`,
`Local_Fisico`, `Etapa`, `Qualificacao_*`, `Colaborador`) entram no import por texto.
Se o nome **não casar** com o cadastro do destino, o NEXTT **cria um termo novo**
(os `avisos` do `ValidarProcessoExcel` listam exatamente isso: *"Os seguintes dados
serão adicionados: ..."*). A tela mostra esses termos em alerta antes do commit.
Para evitar duplicatas, preencha `config/vocabulario_map.json` com
`termo_origem -> termo_canônico_destino` conforme os avisos aparecerem.

---

## Destino escolhido na busca (2026-11-12)

O destino **deixou de ser fixo** no rrodrigues: cada sessão guarda o seu (`sessao.destino`), escolhido na
busca ao lado da origem (botão ⇄ inverte). `config.DESTINO` continua sendo o destino **padrão**.

- **Trava de escrita por ambiente:** só recebe import quem tem `aceita_destino` (campo do `tenants.json`, ligado
  na tela **Configurações → Pode ser destino do import**). Sem o campo vale o papel antigo: só o `rrodrigues`.
  Validar, Importar, lotes, dedup, prévia e sugestões usam o destino **da sessão** e recusam (400) um que não
  esteja liberado — inclusive sessão antiga cujo ambiente foi desligado depois.
- **Qualquer ambiente plugável pode ser origem** (ler é seguro). Origem e destino nunca são o mesmo.
- **Vocabulário padrão = o do rrodrigues, para todos os ambientes** (decisão do Felipe, 2026-11-12). Duas camadas:
  1. **origem → padrão:** `vocabulario_map.json`, o ledger `decisoes_vocabulario.json` e os atalhos do mapper
     (`EM MESA`/`SOBRESTADO` → ADMIN/JUDICIAL, `ATIVO/PASSIVO` → `RECLAMANTE/...`) valem para **qualquer destino**:
     levam a origem ao vocabulário padrão. Origem rrodrigues: já são termos padrão, nada a traduzir.
  2. **padrão → termo próprio do destino:** `decisoes_vocabulario__<destino>.json`, aplicado **por cima**, só
     se a pessoa decidiu usar naquele destino um termo que ele já tem. Sem regra, o termo padrão passa como está.
  O que um destino não tiver e for **padrão** é criado com o nome padrão (esperado, sem alarme); o que não for
  padrão nem existir no destino aparece como "fora do padrão" e pede atenção (Prévia e assistente).
- **Os `overrides_processo` globais** (Unidade `MATRIZ SOBRAL`, Advogados) são do **escritório** rrodrigues, não do
  vocabulário: só valem lá. Outro destino declara os seus em `overrides_destino` no `tenants.json`.
- **Na prática** (medido): o seeaconce tem termos próprios (qualificações `ATIVO/AUTOR/NEUTRO`, unidades
  `SEDE FORTALEZA`/`SUBSEDE SOBRAL`, sem `RECLAMANTE`). Levar um processo do rrodrigues para lá: 8 de 11 termos
  não existem lá, **todos os 8 são do padrão** (esperados); Etiquetas e Status_Julgamento não têm catálogo e ficam
  "não verificados".
- Testes offline: `python backend/teste_destino.py` (21 verificações) e `python backend/teste_previa.py`.

---

## Prévia no destino (antes de gerar a planilha)

Aba **"Prévia no destino"** da revisão da sessão (`backend/previa.py`, rotas `/api/sessao/{sid}/previa*`).
**Só leitura no destino**: nenhuma chamada é POST/PUT/DELETE no NEXTT.

- **Vocabulário:** cada termo do lote (situação, tipo de ação, unidade, etapa, qualificação, colaborador,
  tribunal, comarca, vara, local físico) é perguntado ao Select2 do destino, **ao vivo**: ✓ já existe ou
  ⚠ será criado. Para os que seriam criados, a tela sugere os parecidos que já existem (semelhança por texto)
  e permite **trocar por um existente**, **deixar em branco** ou **manter** (o NEXTT cria ao importar).
  A troca corrige as linhas da **sessão** — no plano **e** no consolidado, que guardam cópia do processo — e
  invalida a validação/planilha antigas (é preciso gerar de novo). "Salvar como regra" grava também em
  `decisoes_vocabulario.json` para as próximas buscas. Sessão já importada (`_committed`) recusa a troca (409).
- **Etiquetas e Status_Julgamento** não têm Select2 catalogado: aparecem como "não verificado" (e dá para
  trocar/remover). Reconciliá-las de verdade no mapper continua sendo a lacuna de antes.
- **Duplicidade:** "Conferir se já existem (CNJ)" procura cada CNJ no destino (Select2Detail, 5 conexões em
  paralelo, ~0,5 s por processo; 88 CNJs em ~44 s). Ler o acervo inteiro para montar índice local foi medido e
  é pior (>400 s). Clientes e partes usam a checagem de duplicatas que já existia.
- **Honestidade da consulta:** falha de rede ou estouro de tempo vira "erro"/"não verificado", nunca "será
  criado". Termo ambíguo no destino é sinalizado.
- **Achado (2026-11-12):** a regra salva `1ª VARA DO TRABALHO CE / CAUCAIA → 1ª VARA DO TRABALHO DE CAUCAIA`
  aponta para uma vara que **não existe** no destino (0 resultados no Select2). A prévia mostra isso; antes só
  se descobria no `ValidarProcessoExcel`.

Teste offline das regras de troca: `python backend/teste_previa.py`.

---

## Recusas do destino já vistas e a checagem de obrigatórios (2026-11-12)

O `ValidarProcessoExcel` do NEXTT **não checa tudo**: erros que só a **gravação** (`DadosProcessoExcel` /
`DadosClienteExcel`) acusa, e **uma exigência por vez**. A primeira gravação real (apresentacao) revelou três:

| Recusa do destino | Causa | Correção |
|---|---|---|
| `ID 1 já cadastrado no sistema` (na validação) | a coluna `Id` da planilha é o id do processo **no NEXTT**; mandávamos 1..N | a coluna `Id` sai **vazia** (`xlsx_io.gerar_processos_xlsx`) |
| `Tipo de pessoa é obrigatório` (ao gravar cliente) | o corpo precisa de `idTipoPessoa` (1 = cliente, 2 = parte adversa); **não** é Física/Jurídica | `commit_cliente_excel(id, tipo)` envia o `idTipoPessoa` |
| `Preencha corretamente o campo 'Etapa processual'` (ao gravar processo) | processo vindo **sem Etapa** passa na validação e cai na gravação | `exigencias.py` confere antes e deixa preencher em lote |

Além disso, a validação de **clientes** devolve o mesmo formato da de processos (`registrosComErro`); o app esperava o
antigo (`podeProcessar`) e reprovava cliente sem erro.

**`backend/exigencias.py`** (teste: `python backend/teste_exigencias.py`):
- lista, de uma vez, todo campo obrigatório vazio dos processos a gravar (Etapa, Motivo da etapa, Advogados, Situação,
  Tipo de ação, Unidade, Cliente e sua qualificação), em `POST /api/sessao/{sid}/exigencias`;
- **certeza:** `confirmado` (o destino já recusou por causa dele: **bloqueia** gravar) × `provável` (só avisa, para não
  barrar o que o destino aceitaria). Hoje só a Etapa é confirmada; o Motivo é provável (pedido pelo Felipe, ainda não
  visto num erro de planilha);
- **preenche em lote** (`POST /api/sessao/{sid}/preencher`, plano + consolidado), com sugestões do catálogo do destino;
- **aprende:** toda recusa nova do destino ao gravar é explicada em português (`explicar`) e registrada em
  `config/exigencias_nextt.json` (`aprender`), promovendo o campo a `confirmado`. Campo desconhecido vira `?Rótulo`
  para revisão. O prazo da etapa (`Prazo não informado`) **não tem coluna** na planilha: se o destino o exigir, o
  assistente mostra a recusa explicada e o ajuste é no NEXTT.

---

## Primeira transposição real: 30 processos rrodrigues → apresentação (2026-11-16)

Três recusas novas do destino, todas com a mesma mensagem genérica (`Ocorreu um erro. Tente novamente mais tarde!`),
**que a validação do NEXTT não acusa** — só a gravação, e do lote inteiro:

| Causa | Como se via | Correção |
|---|---|---|
| Cliente achado pelo **CPF** mas guardado com outra grafia (`(APRESENTAÇÃO) NOME`) | o processo citava o nome da origem | `_dedup_um` passa a citar o nome do destino |
| **Parte adversa nova** criada de carona pelo import de processos | lote recusado quando a parte era nova | a parte vira cadastro próprio, gravado **antes** (`minerar` lê `partesContrarias`) |
| **Equipe do processo** (usuários de cada instalação; nem o nome da origem nem `(APRESENTAÇÃO) NOME / APELIDO` serviram) | lote recusado | a Equipe vai **vazia** em todo destino que não a declare em `overrides_destino` (`config.overrides_para`), como já era no destino nativo |

- `backend/pessoas_destino.py` (teste: `teste_pessoas_destino.py`): confere Equipe, Colaborador e Advogados contra as pessoas do
  destino. Só a **Equipe** com nome diferente **bloqueia** (hoje some pela regra acima). Colaborador/Advogado com o nome da
  origem **gravam** (`SEEACONCE`, `STR …` existem lá como `(APRESENTAÇÃO) …`), então só avisam quando o destino **não tem**.
  Erro meu, corrigido: a 1ª versão sugeria trocar pelo nome `(APRESENTAÇÃO) …`; na gravação real isso foi recusado.
- `backend/transpostos.py` (teste: `teste_transpostos.py`): registro `data/transpostos.json` dos processos já gravados,
  porque processo recém-autuado **não tem CNJ** e a conferência por CNJ não consegue dizer "já existe".
- Os 9 processos 11011–11019 gravaram com Equipe vazia (8) e 1 Colaborador vazio (`YURI MENDES DE MATOS`, que existia lá):
  completar no NEXTT. Dois processos do 3º lote ficaram de fora por falta de dado na origem (11027 sem qualificação do
  cliente, 11030 sem tipo de ação).

---

## Base de conhecimento por ambiente (2026-11-18)

`conhecimento/` guarda o que a comparação **SEEACONCE / SINTRACONDCE → rrodrigues** ensinou — linguagem, formatação, documentos,
organização — em compartimentos por ambiente (tenant), para uma **IA** consultar e ajudar a transpor e a editar texto. **Sem dado
de cliente**: só padrões e agregados (o teste varre CPF, CNPJ, CNJ, e-mail e telefone). Comece por `conhecimento/LEIA-ME.md` e
`conhecimento/transposicao/roteiro_ia.md`.

- **Como se mediu:** só o acervo das duas origens e os **pares comprovados** no rrodrigues (155 do SEEACONCE e 56 do SINTRACONDCE),
  nunca os ~11 mil processos do rrodrigues. Pareamento por **referência escrita nas observações** (`REF AO ID <n> DO <ORIGEM>`), CNJ
  e conteúdo; dois métodos concordando = certeza.
- **API (somente leitura):** `GET /api/conhecimento` (índice), `/doc`, `/busca`, `/contexto?origem=&destino=&tarefa=&orcamento=`
  (texto único para o prompt, com o que não coube em `fora`). Código em `backend/conhecimento.py`; teste `backend/teste_conhecimento.py`.
- **Achados que viraram código:** a ficha `TRABALHISTA` do SEEACONCE é a `D. TRABALHO` do rrodrigues (apelido em `fichas_destino.py`);
  o `fixo = 20` da origem é cópia do percentual; o escritório reescreve as observações em MAIÚSCULAS com o prefixo da referência.
- **Em aberto:** o SINTRACONDCE não tem mapa de situação nem de tipo de ação (ver `transposicao/sintracondce_para_rrodrigues.md`).

---

## Regras do escritório na transposição — fase 1 (2026-11-18)

O que a comparação SEEACONCE/SINTRACONDCE → rrodrigues mostrou que o escritório faz **sempre igual** entra como regra **automática**,
no primeiro passo do assistente (antes de conferir o destino), com antes/depois e caixa para desmarcar. Só o que é **mecânico e não
inventa dado**; o que depende de julgamento fica para as fases seguintes como *sugestão* (tipo de ação vazio, urgência, situação do SINTRACONDCE).

- **Arquivo por par**, editável: `config/regras/<origem>__<destino>.json` (`"ativa": false` desliga). Destino sem arquivo herda o do
  `rrodrigues` (o padrão de todos); `rrodrigues → apresentacao` **não** tem regras (é cópia, não reescrita).
- **Código:** `backend/sugestoes.py` (`gerar` = o que faria, sem tocar na sessão; `aplicar` = muda a sessão local, **idempotente**);
  `GET /api/sessao/{sid}/regras` e `POST /api/sessao/{sid}/regras/aplicar` (`desativar: [...]`). Teste: `backend/teste_sugestoes.py`.
- **As regras:**

| Regra | Par | Faz |
|---|---|---|
| `referencia_origem` | ambos | abre a observação com `REF AO ID <n> DO <ORIGEM>.` (não duplica variantes já escritas) |
| `observacao_sem_telefone_email` | ambos | tira o **valor** de telefone e e-mail (e o rótulo colado nele); a palavra "telefone" num fato fica; anos `2023-2024`, CNJ, datas e `R$` ficam |
| `observacao_maiuscula` | ambos | observação em MAIÚSCULAS |
| `honorario_fixo_repete_percentual` | SEEACONCE | `fixo = 20` repetindo `percentual = 20` → fixo `0` |
| `cliente_por_extenso` | SINTRACONDCE | `SINTRACONDCE` → razão social por extenso, no processo e no cadastro |

- **Verificado com dado real** (somente leitura das origens): 24 processos do SEEACONCE e 15 do SINTRACONDCE — só as colunas
  `Observacoes_Processo`, `Honorario_Fixo` e `Cliente_01` mudaram; nenhum CNJ, data ou valor `R$` se perdeu; a 2ª aplicação muda 0.
  No acervo inteiro (843 observações) 54 trazem contato e nenhum resto de telefone sobra.
- **Não faz:** não grava em ambiente nenhum; não mexe em linha que já existe no destino; não roda depois que há lote de processos gravado.

---

## Regras do escritório — fase 2: mapas, sugestões e perguntas (2026-11-18)

Decididas pelo Felipe ("ok recomendados") e acrescentadas ao mesmo passo do assistente. **Três níveis** por regra:
**automática** (roda; dá para desmarcar) · **sugerida** (só roda se você **marcar**) · **pergunta** (não muda nada; avisa).
`gerar()` mostra o efeito de cada uma com antes/depois mesmo desligada; `aplicar(desativar=…, aceitar=…)` roda o que estiver ligado.

| Nível | Regra | Par | Faz |
|---|---|---|---|
| automática | `mapa_situacao` | SINTRACONDCE | `PRONTO PARA JUDICIALIZAÇÃO` → `ESPERA`; `JUDICIALIZAÇÃO CONCLUÍDA` → `TRAMITAÇÃO JUDICIAL (CONHECIMENTO 1º GRAU)` |
| automática | `mapa_tipo_acao` | SINTRACONDCE | `AÇÃO CIVIL COLETIVA` → `CUMPRIMENTO`; `AÇÃO ORDINÁRIA` → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` (categoria mantida) |
| automática | `descartar_etiqueta` | SINTRACONDCE | tira `CUMPRIMENTO DE CCT AGUARDANDO ` |
| automática | `mapa_local_fisico` | SEEACONCE | `EXISTENTE` → `SIM`; `INEXISTENTE` → `NÃO` |
| sugerida | `sugerir_tipo_trabalhista` | ambos | tipo vazio → `RECLAMAÇÃO TRABALHISTA INDIVIDUAL` (+ categoria `D. DO TRABALHO`), **só** se o texto/categoria é trabalhista e não previdenciário |
| sugerida | `sugerir_qualificacao_polo` | ambos | qualificação vazia → `RECLAMANTE` / `RECLAMADO(A)` em caso trabalhista |
| sugerida | `sugerir_local_fisico_nao` | ambos | local físico vazio → `NÃO` — **menos** nos casos coletivos do sindicato (o escritório os deixa vazios) |
| sugerida | `sugerir_sem_urgencia` | ambos | `SEM URGÊNCIA`: SEEACONCE só se não há etiqueta; SINTRACONDCE **ao lado** de `NATUREZA COLETIVA` (modo no arquivo) |
| sugerida | `sugerir_etapa` | ambos | etapa vazia → `AG. AMADURECIMENTO DA CAUSA` se a situação é `ESPERA`/`AGUARDANDO AMADURECIMENTO`; senão `AG. DESPACHO INICIAL` |
| pergunta | `perguntar_situacao_sem_mapa` | SINTRACONDCE | `AGUARDANDO CONFIRMAÇÃO ADMINISTRATIVA` |
| pergunta | `perguntar_urgencia_maxima` | ambos | `URGÊNCIA MÁXIMA` da origem (o escritório reavalia; 20 de 26 viraram `SEM URGÊNCIA`) |
| pergunta | `perguntar_honorario_percentual_vazio` | ambos | 20 no trabalhista, 30 no previdenciário: não dá para decidir sozinho |

**Acerto medido contra o que o escritório realmente tem** (aplicando as regras aos ids dos pares e comparando com o rrodrigues; só leitura):

| Regra | Pares | Acerto |
|---|---|---|
| tipo de ação (mapa e sugestão), SINTRACONDCE | 45 | **84%** |
| categoria sugerida, SINTRACONDCE | 6 | 100% |
| local físico (só individuais), SINTRACONDCE | 18 | **88%** (era 48% sugerindo também nos coletivos) |
| etiquetas (acrescentar), SINTRACONDCE | 39 | **76%** (era 17% só preenchendo vazio) |
| situação (mapa), SINTRACONDCE | 53 | 66% — os erros são **evolução do caso** (já `AGUARDANDO AMADURECIMENTO`, `ARQUIVO DEFINITIVO`), não tradução errada |
| local físico, SEEACONCE | 126 | **85%** (erros: `AVALIAR` 7, `SIM` 4) |
| etiquetas (só vazio), SEEACONCE | 13 | 61% (acrescentar teria acertado só 8 de 63: o escritório não leva as etiquetas de status da origem) |
| tipo sugerido / categoria sugerida, SEEACONCE | 6 / 6 | 66% / 83% (amostra pequena) |

- **Etapa não se mede:** o escritório a deixa vazia em ~90% dos casos, mas a gravação a exige — o padrão é decisão, não retrato.
- **Candidato ainda não decidido:** descartar as etiquetas de status do SEEACONCE (`DISTRIBUÍDO ADMINISTRATIVAMENTE` nunca foi levada: 15 de 15).
- **Fora desta fase** (dependem de você ou de captura de rede): equipe-padrão, ficha `ANÁLISE GERAL`, peças `.docx`, reescrita por IA.
- Teste: `backend/teste_sugestoes.py` (autos, sugestões, perguntas e os refinamentos acima).

---

## Gate humano (CLAUDE.md §0.1 / §0.6)

- **Nada commita sozinho.** `/importar` exige `confirmar=true`; a tela abre modal explícito.
- O commit **muta o cadastro de produção** do `rrodrigues` (cria vocabulário novo) —
  é decisão humana. A alternativa sempre disponível: **baixar o .xlsx** e importar
  manualmente pela tela do NEXTT, ajustando antes.

---

## Pendências conhecidas (lacunas honestas)

1. ~~**Endpoint de login** não capturado~~ — **RESOLVIDO (2026-06-30):** login
   programático validado ao vivo nos 3 ambientes (`POST /api/Auth/entrar` → JWT em
   text/plain). SEEACONCE roda no **advojuridico.com**, que é a MESMA plataforma do
   NEXTT (API idêntica) — pluga por config (host+slug+credencial), sem código novo.
2. ~~**`Pessoa/Item`** inferido~~ — **RESOLVIDO (2026-06-30):** piloto de 20 processos
   (10 SEEACONCE + 10 SINTRACONDCE) com `pessoas_sem_detalhe=0` → `Pessoa/Item` funciona
   nos dois hosts; clientes saem completos (CPF, nascimento, endereço, UF via IBGE).
3. ~~**Fichas** — shape dos valores a confirmar~~ — **RESOLVIDO + corrigido (2026-06-30):**
   o 1º processo com ficha preenchida (SEEACONCE #658) revelou 2 bugs, ambos corrigidos:
   (a) `ItensObrigatorioProcesso` lista só PENDÊNCIAS obrigatórias (vem `[]`) — não servia
   de porta; agora `fichas_personalizadas` chama direto `ListaFichaPorProcesso` com
   `idsFichasPersonalizadas:[]` (= todas as preenchidas, igual ao SPA); (b) o campo
   `valores` vem como **string JSON** de `[{ordem,nomeCampo,valor,nomeTag,tipoCampo}]` —
   `fichas._iter_valores` agora faz `json.loads` e herda o grupo de `nomeFormulario`.
   Confirmado: 3/10 processos do piloto SEEACONCE trazem a ficha TRABALHISTA (14 campos).
   Continuam de **inserção MANUAL** (não entram no .xlsx). *Menor:* valores rich-text
   (ex.: "Dados complementares") vêm com HTML cru — `formatar_texto` não faz strip.
4. **Commit (`DadosProcessoExcel`)** no HAR retornou 400 `"No database selected"` (infra
   do teste). Schema de sucesso ainda não observado — confirmar em rodada limpa.
5. **DOCX/imagens** nos anexos: a consolidação só junta PDFs; conversão DOCX→PDF é
   lacuna (existe no CLI do Núcleo, falta portar).
6. ~~**Lote de validação/commit (capacidade do destino, ETD P6)**~~ — **IMPLEMENTADO (2026-06-30):**
   `ValidarProcessoExcel` com 650 linhas de uma vez estoura o **Cloudflare (504)** do destino.
   Solução: **fluxo em lotes** — `POST /api/sessao/{sid}/validar-lotes` (preview, agrega novos
   termos + erros) e `POST /api/sessao/{sid}/importar-lotes` (commit gated `confirmar=true`,
   **idempotente** — pula lotes já feitos, salva incremental p/ retomar, `max_lotes` p/ commitar
   1 lote de teste antes do resto). `tamanho_lote=100`, `NexttClient(timeout=240)`. Na tela:
   botões "Validar em lotes" / "Commitar em lotes" (modal com "1 lote de teste" + "Commitar TODOS").
   **Cada lote valida e só commita se passar.** ⚠️ Ver #4: o schema de SUCESSO do `Dados*Excel`
   ainda não foi observado (no HAR deu 400) — o 1º lote de teste real vai revelar.
7. **Qualidade de dado na ORIGEM (SEEACONCE)** detectada na validação do acervo: 1 cliente
   com e-mail inválido (corrigir/zerar antes do commit); `13ª VARA DO TRABALHO DE FORTALEZA`
   cadastrado como *situação*; `MUNICIPIO DE FORTALEZA` como *qualificação*. Reportar à
   controladoria do SEEACONCE ou tratar no mapeamento.

8. ~~**O supervisor não sobrevive a reinício da máquina.**~~ — **RESOLVIDO (2026-08-26):** tarefa "Transpositor - supervisor" no Agendador, gatilho de logon com 40 s de atraso. Ver a seção sobre o arranque no logon.
9. **Token do Telegram exposto** — foi impresso no terminal durante o desenvolvimento.
   Precisa ser rotacionado no @BotFather (`/revoke`). Pendência aberta desde 2026-08-19.
10. **Limiar de confiança é global (0.60) e não por campo.** A prática do setor é
   0,90 para campo crítico e 0,95 para campo financeiro, **por campo**. Um CPF com
   dígito válido e um estado civil chutado hoje passam pelo mesmo corte.

## Reconciliação de vocabulário — regras no mapper (não-óbvias)

Além do `vocabulario_map.json` (term→term) e do ledger `decisoes_vocabulario.json`,
o `mapper.py` tem 3 regras que NÃO dá p/ expressar como map estático:

- **Situação ADMIN/JUDICIAL por CNJ** (`_resolver_situacao`): o destino divide `EM MESA` /
  `SOBRESTADO` em ADMINISTRATIVO|JUDICIAL; a origem não. Sinal: tem nº CNJ → judicial; senão
  → administrativo (validado: SOBRESTADO 12/12 admin, EXEC.SENTENÇA 27/27 judicial).
- **Qualificação POLO por ÁREA** (`_resolver_qualificacao`): `ATIVO`/`PASSIVO` → RECLAMANTE/
  RECLAMADO(A) (trabalhista) ou AUTOR(A)/RÉU (cível), pela área do tipo_acao. Tipo
  indeterminado → trabalhista (tenants são sindicatos; tornar config se entrar não-sindicato).
- **Tipo_Acao: split NOME / CATEGORIA** — ⚠️ **GOTCHA do import NEXTT**: o `ValidarProcessoExcel`
  casa o tipo **só pelo NOME** (`RECLAMAÇÃO TRABALHISTA INDIVIDUAL`); a categoria vai na coluna
  `Categoria_Tipo_Acao` separada. O de-para guarda a string LEGÍVEL `NOME / D. CATEGORIA` (= Select2)
  e o mapper faz `rpartition(" / ")` → NOME em Tipo_Acao, CATEGORIA em Categoria_Tipo_Acao.

**Validação E2E (2026-06-30, acervo 650, sem commit):** 0 erros de processo; sobram como
"novos" só: nomes de pessoas (entidades), os ~10 decididos-criar (PREVIDENCIÁRIO INSS + 6 varas
+ ITAQUERA/SP), e **Etiquetas (18) + Status_Julgamento (1)** — estas duas **não passam por
reconciliar** (mapper as junta cru). Reconciliá-las exige mudar o mapper (lacuna conhecida, menor).

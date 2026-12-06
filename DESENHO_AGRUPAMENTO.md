# Agrupamento automático por pessoa — desenho

**Status:** desenho, não implementado · **Data:** 2026-08-19

**Origem:** um lote real de teste trouxe a CNH da GERMANA e a identidade do RONIVON na
mesma autuação. O sistema marcou 5 conflitos e **liberou a geração da peça assim mesmo**.
O bloqueio já foi corrigido (`CAMPOS_IDENTIDADE` em `mapper_docs.pendencias`). Isto aqui
é o passo seguinte: em vez de só barrar, **separar**.

---

## O teste ETD (CLAUDE.md §P1–P6)

| pergunta | resposta |
|---|---|
| **entra o quê?** | a lista de documentos já lidos da autuação, cada um com seus `achados` e `tipo` |
| **qual estágio?** | novo, entre a **extração por documento** e a **consolidação do dossiê** (hoje o `_reconsolidar` funde tudo num dossiê só) |
| **sai onde?** | K grupos propostos → tela → humano confirma → K autuações |
| **telemetria** | nº de grupos, documentos por grupo, não-atribuídos, e **o motivo de cada junção e de cada separação** |
| **fallback** | sem evidência de identidade em documento nenhum → 1 grupo só (o comportamento de hoje), marcado `agrupamento: "indeterminado"` |
| **idempotente** | sim, por construção — ver *Ordem não pode importar* |

Seis de seis. O desenho passa.

---

## O erro que este desenho existe para evitar

**Separar errado custa um clique. Juntar errado custa uma procuração com o nome da pessoa
errada.**

Todo limiar aqui é escolhido para errar do lado de separar demais. Isso inverte a
intuição normal de clusterização, onde se busca maximizar acerto médio. Aqui as duas
falhas têm custos assimétricos por ordens de grandeza, e o desenho tem que refletir isso
de saída — não como "ajuste fino de threshold" depois.

---

## O ponto que quase todo desenho ingênuo erra

**Nem todo nome diferente é cliente diferente.**

O comprovante de residência costuma vir no nome do cônjuge, do pai, do locador. A conta
de energia da casa da GERMANA pode estar no nome do marido — e continua sendo comprovante
de residência **dela**, no processo **dela**. Um agrupador que aplique "nomes diferentes →
pessoas diferentes" quebra esse caso todo dia.

A saída é usar a **autoridade que o código já declara** (`extracao.AUTORIDADE`), que
separa os tipos em dois papéis:

| papel | tipos | no agrupamento |
|---|---|---|
| **identificador** — o documento *é* de alguém | `rg`, `cnh`, `cpf`, `ctps`, `procuracao`, `contrato_honorarios`, `declaracao`, `certidao`, `ficha_atendimento` | **definem** os grupos |
| **acessório** — o documento *menciona* alguém, ou ninguém | `comprovante_residencia`, `trct`, `fgts`, `contracheque`, `outro` | **nunca** criam nem dividem grupo; são anexados |

`trct`, `fgts` e `contracheque` já constam com "identifica: (nada)" na `AUTORIDADE` de
hoje. Eles trazem nome de trabalhador, mas o desenho não os deixa *fundar* grupo: o nome
ali sofre com OCR de formulário e com o nome do empregador na mesma linha. Eles entram na
fase de anexação, onde nome compatível **soma** evidência e nome incompatível não separa
nada sozinho.

---

## Algoritmo

### Fase 1 — impressão digital (só dos identificadores)

De cada documento identificador, o que ele afirma **sobre o próprio portador**:

```
{cpf, nome, nascimento, mae, rg}
```

**`nome_mae` e `nome_pai` entram como corroboração, nunca como identidade.** O nome da mãe
numa CNH é o nome de *outra pessoa*; usá-lo como identidade do portador funde mãe e filha
no mesmo grupo. Ele serve para confirmar que dois documentos são da mesma pessoa (mesma
mãe), não para dizer quem a pessoa é.

### Fase 2 — comparação par a par, em cascata decisiva

```
compara(A, B):

    # 1. CPF é âncora - com dígito verificador válido nos dois lados
    se A.cpf e B.cpf válidos:
        iguais      -> MESMA PESSOA        (decisivo, para aqui)
        diferentes  -> PESSOAS DIFERENTES  (decisivo, para aqui)

    # 2. Sem CPF, o nome decide - com regra de nome brasileiro,
    #    não com similaridade genérica de string
    se A.nome e B.nome:
        primeiro nome incompatível                     -> PESSOAS DIFERENTES
        primeiro e último compatíveis
            e nascimento não contradiz                 -> MESMA PESSOA
        resto                                          -> INDEFINIDO

    # 3. Sem nome e sem CPF
    -> INDEFINIDO
```

**Por que primeiro-e-último em vez de similaridade da string inteira:** o OCR erra letras
no meio — medido neste acervo: `ALDENEIRA`/`ALDENIRA`, `FRANCIÉLDO`/`FRANCIELDO` — e nome
brasileiro carrega preposições que a similaridade genérica conta como conteúdo (`DE`,
`DA`, `DOS`). Comparar primeiro e último nome, com tolerância de 1 edição em cada, absorve
o ruído de OCR sem tolerar `GERMANA` vs `RONIVON`.

**Nome de casada** (`MARIA SILVA` → `MARIA SILVA SOUSA`): o último nome muda, então cai em
INDEFINIDO — não em "pessoas diferentes". Correto: quem resolve é o CPF quando existir, e
o humano quando não existir.

### Fase 3 — grupos

Union-find sobre os pares MESMA PESSOA. Os pares PESSOAS DIFERENTES viram **restrições**:
se dois documentos caírem no mesmo grupo por transitividade **e** houver restrição entre
eles, o grupo está inconsistente → **não agrupa nada** e devolve ao humano com o motivo.

Contradição transitiva significa que a evidência está ruim. Adivinhar ali é exatamente o
que não se deve fazer.

### Fase 4 — anexar os acessórios

Cada acessório vai para o grupo com que combina **sem contradizer**: CPF que bate, nome
que bate, ou empregador/endereço já presente no grupo. Sobrando ambiguidade — inclusive o
comprovante em nome do cônjuge — fica em **não-atribuídos** e a tela pede a escolha.

Com **um único grupo**, todo acessório cai nele. O caso comum (um cliente por vez) não
ganha fricção nenhuma.

---

## Ordem não pode importar (P2)

Union-find ingênuo produz resultado dependente da ordem de chegada — e no chat os
documentos chegam em ordem arbitrária. Duas travas:

1. os documentos são ordenados por **SHA256** antes de comparar, não por hora de chegada;
2. o id do grupo é o **menor SHA do grupo**, não um contador.

Reprocessar o mesmo lote devolve os mesmos grupos com os mesmos nomes, e a tela não
embaralha na cara do usuário a cada `reprocessar`.

---

## O que o humano vê

A tela **propõe**, nunca executa (§0.1):

```
GRUPO 1 — GERMANA RIPARDO DE SOUSA              [ virar autuação ]
  CNH ................. define o grupo
  comprovante ......... anexado: mesmo CEP do grupo

GRUPO 2 — RONIVON DE SOUSA DA SILVA             [ virar autuação ]
  identidade .......... define o grupo
  separado do grupo 1: primeiro nome incompatível (GERMANA / RONIVON)

NÃO ATRIBUÍDOS
  contracheque ........ nome não bate com nenhum grupo   [ grupo 1 ] [ grupo 2 ]
```

O motivo escrito ao lado de cada decisão é o que permite discordar dela. Agrupamento sem
justificativa é palpite que o humano não tem como auditar.

---

## Telemetria (P4)

Em `sessao.json`, por autuação: `n_grupos`, `docs_por_grupo`, `n_nao_atribuidos`,
`decisoes` (par → veredito → motivo), `regra_vencedora` (`cpf` | `nome` | `indefinido`).

Serve para calibrar depois com dados reais: se `regra_vencedora=nome` dominar, o acervo
tem pouco CPF legível e vale investir em visão de IA; se `n_nao_atribuidos` for alto, os
limiares estão conservadores demais.

---

## O que este desenho NÃO resolve

- **Homônimo sem CPF.** Dois `JOSÉ DA SILVA` sem CPF legível entram no mesmo grupo. Não há
  como distinguir com o que está no documento — o humano tem que ver.
- **Documento de terceiro que identifica.** Procuração em que o outorgante é o cliente e o
  outorgado é o advogado. Hoje `_extrair_qualificacao_prosa` já ancora no bloco do
  cliente, mas se errar, funda um grupo errado.
- **Um documento com duas pessoas** (certidão de casamento). Funda o grupo do primeiro
  nome que aparecer. Merece tratamento próprio depois.

---

## Custo e esforço

**Zero token.** É comparação de campos que a extração já produziu; o gasto de IA não muda.

**Núcleo** (`agrupador.py` + testes contra os documentos reais do 51/62 e o par
GERMANA/RONIVON): meio dia. **Tela** (cards, arrastar entre grupos, "virar autuação"):
mais meio dia.

O corte natural é entregar o núcleo primeiro — ele já melhora a resposta do chat, que
passa a dizer *"isto parece ser 2 clientes: GERMANA e RONIVON"* em vez de *"5 campos
divergindo"*.

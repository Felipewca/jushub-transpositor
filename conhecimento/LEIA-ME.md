# Base de conhecimento do Transpositor

O que o Transpositor aprendeu — comparando como o **SEEACONCE** e o **SINTRACONDCE** (origens) registram um caso e como o
**R. Rodrigues** (destino) o reescreve — organizado em **compartimentos por ambiente (tenant)** para uma IA consultar e ajudar a
**transpor** e a **editar texto**. Medido em 2026-11-18 sobre o acervo inteiro das duas origens e sobre **pares comprovados**
(155 processos do SEEACONCE e 56 do SINTRACONDCE com caso correspondente no rrodrigues). **Não analisa os ~11 mil processos do
rrodrigues**: só o que tem par.

> **Esta pasta não tem dado de cliente.** Só padrões e números agregados. O teste `teste_conhecimento.py` varre tudo atrás de
> CPF, CNPJ, CNJ, e-mail e telefone e **falha** se achar. Quem alimenta a base escreve padrões, não casos.

## Organização

```
conhecimento/
  LEIA-ME.md                 este arquivo
  manifesto.json             índice: cada documento diz o ambiente, as tarefas e o que responde
  seeaconce/                 compartimento da origem 1
    perfil.md                  tamanho, preenchimento, vocabulário, armadilhas
    linguagem_e_formatacao.md  como escreve: observações, nomes, documentos, números
    documentos_e_fichas.md     anexos e fichas
  sintracondce/              compartimento da origem 2 (mesma estrutura; acervo coletivo)
  rrodrigues/                compartimento do destino
    padrao_destino.md          o padrão do escritório (campos, etiquetas, referência ao id, linguagem)
    documentos.md              peças do escritório e checklist de documentos
  transposicao/              o caminho origem → destino
    seeaconce_para_rrodrigues.md   campo a campo, o que é mecânico × humano × evolução do caso
    sintracondce_para_rrodrigues.md  idem, com as DECISÕES EM ABERTO
    erros_conhecidos.md        o que o destino recusa e o que aceita errado
    roteiro_ia.md              passo a passo e limites para a IA   <-- comece por aqui
  edicao_texto/
    guia_estilo_rrodrigues.md  como reescrever a observação (regras, moldes, roteiro)
    glossario.md               siglas do escritório (com o que está por confirmar)
  _scripts/                  como a base foi medida e como atualizá-la (precisam de acesso de leitura aos 3 ambientes)
```

## Como uma IA usa a base

Pela API do Transpositor (somente leitura, sem dado de cliente):

| Pedido | Resposta |
|---|---|
| `GET /api/conhecimento?ambiente=seeaconce&tarefa=transposicao` | índice filtrado |
| `GET /api/conhecimento/doc?caminho=transposicao/roteiro_ia.md` | um documento |
| `GET /api/conhecimento/busca?q=etapa obrigatoria&ambiente=rrodrigues` | trechos achados |
| `GET /api/conhecimento/contexto?origem=seeaconce&destino=rrodrigues&tarefa=edicao_texto&orcamento=24000` | **um texto só**, pronto para colar no prompt de sistema, com o que não coube listado em `fora` |

Tarefas: `transposicao`, `edicao_texto`, `revisao_dados`, `documentos`, `geral`.

**Bloco sugerido para o prompt de sistema** (cole o texto devolvido por `/contexto` depois dele):

```
Você auxilia a transposição de processos dos sindicatos SEEACONCE e SINTRACONDCE para o escritório R. Rodrigues no NEXTT e a
edição das observações. Use APENAS a base abaixo e os dados que a ferramenta lhe devolver. Você opina e prepara; o humano decide e
grava. Não invente dado, cite a evidência e declare a confiança. Pare e pergunte nos casos listados em "Pare e pergunte".
```

## Como atualizar

1. Com o servidor do Transpositor no ar e as credenciais dos três ambientes em `config/.env`, rodar os scripts de `_scripts/` na ordem
   do cabeçalho de cada um (coleta → correlação → transformações → perfis → léxico → detalhe dos pares). Eles só **leem** os ambientes e
   guardam o bruto em `data/kb_cache/` (ignorado pelo git).
2. Reescrever os números dos documentos (os textos citam a data da medição). **Nunca** colar nome, documento ou trecho de caso.
3. Rodar `python backend/teste_conhecimento.py` (integridade + privacidade).

## Limites honestos

- Medido em **pares com correspondência comprovada** (referência escrita, CNJ, conteúdo). Quem o escritório ainda não assumiu não
  está no retrato do destino; **622 dos 777** processos do SEEACONCE ainda não têm par.
- Parte do que o rrodrigues mostra é a **vida do caso** depois da transposição (situação, datas), não regra de tradução — os
  documentos marcam isso com **(E)**.
- O significado de siglas e a finalidade das peças do escritório foram **inferidos** do uso e do nome; estão marcados para confirmação.
- O SINTRACONDCE tem acervo pequeno (66); as taxas dele valem como tendência.

# Guia de estilo — como reescrever a observação do sindicato no padrão do rrodrigues

Para quem for **editar texto** (uma IA ou uma pessoa): a observação que vem do SEEACONCE/SINTRACONDCE é nota de **atendimento**;
a que o escritório mantém é nota de **trabalho** — o que já aconteceu, o que falta e o que fazer. Este guia foi medido em
126 pares SEEACONCE→rrodrigues e 54 pares SINTRACONDCE→rrodrigues (correlação comprovada), 2026-11-18.

## 1. As regras (em ordem de importância)

1. **MAIÚSCULAS.** 97% (SEEACONCE) e 100% (SINTRACONDCE) das observações do escritório estão em caixa alta. A origem mistura:
   SEEACONCE 74% maiúscula, SINTRACONDCE só 23% (escreve em caixa mista e com pontuação de redação).
2. **Abra com a referência à origem:** `REF AO ID <n> DO <SEEACONCE|SINTRACONDCE>.` — depois um espaço e o texto. É a chave de
   correlação; sem ela o processo vira órfão. Variantes aceitas: `REF.`, `RELATIVO AO ID`, `REFERENTE AO ID`. Em reautuação:
   `REAUTUAÇÃO DO ID <m>. RELATIVO AO ID <n> DO <ORIGEM>.` — e para caso aberto a partir do perfil de um advogado:
   `FEITA AUTUAÇÃO DO ID COM BASE NO PERFIL DO <ADVOGADO> DO <ORIGEM> (ID <n>).`
3. **Fatos curtos, depois providência.** A origem narra ("O TRABALHADOR LABOROU DE … NA FUNÇÃO DE …, O MESMO INGRESSA COM AÇÃO …");
   o escritório resume o que importa e **manda fazer**: 88% das observações do escritório contêm verbo de providência
   (`COBRAR`, `ANALISAR`, `VERIFICAR`, `CONSIDERAR`, `AVALIAR`, `PEDIR`, `CONFIRMAR`, `AGUARDAR`), contra 31–54% na origem.
   `COBRAR` é a palavra que mais abre frase (113 frases em 126 textos).
4. **Telegráfico.** ~7 frases (SEEACONCE) ou ~4 (SINTRACONDCE); no SINTRACONDCE o texto do escritório tem **~60% do tamanho**
   do original. Sem "alega", "relata", "informa" repetidos; sem cortesia; sem "face ao exposto".
5. **Siglas do escritório** (ver `glossario.md`): `HE`, `ADN`, `RSR`, `AP. IND.`, `SJC`, `DIF SAL`, `M 467/477`, `71`, `CCT`, `TRCT`.
6. **Valores e datas no formato brasileiro:** `R$ 8.506,00`; `25/09/26` ou `25/09/2026`; mês/ano como `OUT/2026` ou `03/2026`.
7. **Cite outros processos pelo id e/ou CNJ completo:** `(ID 6005)`; `<CNJ no formato NNNNNNN-DD.AAAA.J.TR.OOOO>`. 16% dos textos citam ids.
8. **Não carregue dado pessoal de atendimento.** Telefone, e-mail e nome do atendente (linhas `TELEFONE: …`, `EMAIL: …`, "A PEDIDO DA
   DRA …") **ficam na origem**; o escritório não os repete na observação.
9. **Não invente.** Dúvida vira `VERIFICAR …` / `CONFIRMAR …`, nunca um número.

## 2. Moldes (sem dado de caso)

**Caso trabalhista individual (SEEACONCE)** — origem: texto corrido com "ALEGA O AUTOR QUE…", lista "FACE AO EXPOSTO REQUER: 1- VERBAS
RESCISÓRIAS. 2- MULTA DOS 40 % DE FGTS. 3- MULTA DO 477 CLT E 467 CLT.", telefone e e-mail.

```
REF AO ID <n> DO SEEACONCE. <RECLAMANTE|TRABALHADOR(A)> <FATO PRINCIPAL EM 1–2 FRASES, COM DATAS>. <RECEBEU / NÃO RECEBEU> <O QUÊ>.
COBRAR <RUBRICAS SEPARADAS POR VÍRGULA, COM "+" PARA REFLEXOS>. ANALISAR <PONTO DE DÚVIDA>. PEDIR <MEDIDA>.
```

**Caso coletivo / descumprimento de CCT (SINTRACONDCE)** — origem: "CONDOMÍNIO FOI NOTIFICADO … INGRESSAR COM A AÇÃO POR
DESCUMPRIMENTO DE CCT." (frase-padrão em ~45% dos casos).

```
REF AO ID <n> DO SINTRACONDCE. DESCUMPRIMENTO DA CLÁUSULA <N> DA CCT <ANO>. <ESTADO DA NOTIFICAÇÃO/PROPOSTA>. AGUARDAR <EVENTO>.
```

**Contracheque analisado (SINTRACONDCE)** — o escritório registra o resultado da análise:

```
REF AO ID <n> DO SINTRACONDCE. RECEBEU SUAS VERBAS <PARCIALMENTE|INTEGRALMENTE>. <ITEM> ANALISADO(S) E <COM PGTO SUPERIOR AO DEVIDO|COM DIFERENÇA>.
COBRAR RSR SOBRE ADN, HE E 71. MULTA CCT (<MOTIVO>). TRCT COM BASE <NO SALÁRIO MÍNIMO|…>. COBRAR DIF TRCT E DIF SAL DO PERÍODO DA DATA-BASE.
```

**Previdenciário (SEEACONCE)** — mais analítico: período, regra viável, requisito e data (`REQUISITOS CUMPRIDOS EM <DATA>`), regras
descartadas e por quê; termina com a providência (`REQUERER …`, `AGUARDAR …`).

## 3. O que muda de verdade entre origem e destino (medido)

| | SEEACONCE | SINTRACONDCE |
|---|---|---|
| observação vazia na origem e preenchida no destino | 57 de 126 | 7 de 54 |
| destino com prefixo `REF AO ID …` | 87 de 126 | 19 de 54 (o resto abre direto no assunto) |
| texto igual depois de tirar o prefixo | 15 | 2 |
| destino **reescreve** (textos diferentes) | 42 | 45 |
| origem em caixa mista → destino em caixa alta | 16 | 36 |
| HTML | origem 55% com HTML; destino 100% | destino 100% |

Leitura: quando a origem **já está** em caixa alta e curta, o escritório só põe o prefixo; quando é narrativa em caixa mista (SINTRACONDCE),
**reescreve**. Quando a origem está vazia, o escritório escreve a nota do zero (57 casos).

## 4. Roteiro para a IA ao editar uma observação

1. Ler a observação da origem e o contexto do processo (tipo de ação, situação, partes). Não inventar fato.
2. Aplicar as regras 1–9. Manter **todo** número, data e id citados.
3. Separar **fato** de **providência**; transformar pedidos em `COBRAR …`; marcar dúvida com `VERIFICAR`.
4. Devolver o texto em maiúsculas, uma frase por linha lógica, sem HTML (o destino guarda como rich text; a planilha leva só texto).
5. Mostrar **o que foi removido** (telefone, e-mail, nome de atendente) para o humano conferir. A decisão final é humana.

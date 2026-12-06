# Modelos de peça (autuação)

Arquivos `.docx` que a tela **Autuação por documentos** preenche com o dossiê do
cliente. Qualquer `.docx` colocado aqui vira um modelo disponível — não há cadastro,
é só soltar o arquivo na pasta.

## Como escrever um modelo

Use `{{campo}}` onde o dado do cliente deve entrar. Placeholders reconhecidos:

| Placeholder | Vira |
|---|---|
| `{{qualificacao}}` | bloco inteiro: NOME, nacionalidade, estado civil, profissão, RG, CPF, endereço, CEP |
| `{{nome}}` | nome completo |
| `{{cpf}}` · `{{rg}}` · `{{orgao_emissor}}` | documentos |
| `{{nacionalidade}}` · `{{estado_civil}}` · `{{profissao}}` | qualificação (em minúscula, com o gênero resolvido pelo sexo) |
| `{{endereco}}` | logradouro, número, bairro, cidade/UF |
| `{{logradouro}}` · `{{numero}}` · `{{bairro}}` · `{{cidade}}` · `{{uf}}` · `{{cep}}` | endereço em partes |
| `{{data_extenso}}` | `CIDADE/UF, 18 de agosto de 2026.` |
| `{{empregador}}` · `{{cnpj_empregador}}` · `{{admissao}}` · `{{demissao}}` · `{{salario}}` | vínculo (parte adversa) |
| `{{honorarios_percentual}}` | percentual contratual |

**Regra de formatação:** mantenha cada placeholder dentro de um parágrafo de formatação
homogênea. O Word quebra texto em *runs*; a substituição é feita no parágrafo inteiro e
reescreve tudo com o formato do primeiro trecho. Um `{{nome}}` sozinho num parágrafo em
negrito funciona; metade do parágrafo em itálico com o placeholder no meio, não.

Placeholder sem dado no dossiê fica registrado em `nao_resolvidos` e aparece na tela —
não some em silêncio.

## `pcp_trab_civel.docx`

Gerado em 2026-08-18 a partir do PCP real do escritório (`PCP TRAB-CIVEL.docx`, anexo do
processo 51), com os dados daquele cliente trocados por placeholders. Contém as **três
peças de autuação** no mesmo arquivo:

1. Procuração *ad judicia et extra*
2. Contrato de prestação de serviços advocatícios (cláusulas ASSOCIADO / NÃO ASSOCIADO)
3. Declaração de hipossuficiência

**Confira antes de usar em produção.** A varredura automática de resíduo acusa o que
sobrou do documento de origem. Neste arquivo ela acusou **dois** itens, ambos do
**escritório/sindicato** e não do cliente — corretos de ficar:

- o CEP do endereço do SINTRACONDCE, no parágrafo OUTORGADOS;
- `BRASILEIRO`, dentro da qualificação do próprio advogado, no mesmo parágrafo.

(A varredura é conservadora de propósito: ela aponta *todo* CPF/CEP/telefone/e-mail e
todo valor do dossiê que ainda apareça no arquivo, sem julgar de quem é. Quem julga é
você.)

Ou seja: nenhum dado do cliente de origem permaneceu, mas **o modelo está amarrado ao
SINTRACONDCE**. Para autuar por outro sindicato (ou direto pelo escritório), duplique o
arquivo e ajuste o parágrafo dos outorgados — ou transforme-o em `{{outorgados}}` e
peça a inclusão desse placeholder.

Pendências conhecidas deste modelo:

- O percentual de honorários continua **literal** no texto (`{{honorarios_percentual}}`
  existe, mas o modelo não o usa) — a cláusula veio com o número escrito.
- As duas variantes de honorários (ASSOCIADO / NÃO ASSOCIADO) ficam **ambas** no
  documento gerado; hoje ninguém remove a que não se aplica. Se quiser esse corte
  automático, dá para reusar a lógica de blocos por título de `core/calculos/peca_word.py`
  (ela já remove seções de um .docx por Heading) — não foi feito porque não foi pedido.

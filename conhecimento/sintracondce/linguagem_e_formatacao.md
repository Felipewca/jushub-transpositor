# SINTRACONDCE — linguagem e formatação dos dados (origem)

## 1. Observações do processo

- **56 processos (85%)** têm observação; 100% em rich text, 96% com entidades HTML. Mediana de **177 caracteres**, p90 de **828**.
- **Caixa:** só **27% em maiúsculas** (23% nos casos assumidos pelo escritório). **73% usam acento e minúscula** — é o oposto do padrão
  do rrodrigues (100% maiúsculas). Escreve em **prosa**, com pontuação, em 3ª pessoa.
- **Dois tipos de texto:**
  1. **Coletivo (frase-padrão):** `CONDOMÍNIO FOI NOTIFICADO EM RELAÇÃO AO OFÍCIO Nº <n>/<ano> …` seguido de
     `INGRESSAR COM A AÇÃO POR DESCUMPRIMENTO DE CCT.` (30 ocorrências cada) — texto de **modelo**, repetido caso a caso.
  2. **Individual (narrativa):** `O TRABALHADOR LABOROU DE <data> A <data>, NA FUNÇÃO DE PORTEIRO <DIURNO|NOTURNO> DA ESCALA "12X36", O
     MESMO INGRESSA COM AÇÃO JUDICIAL REQUERENDO O PAGAMENTO DO DESCANSO SEMANAL REMUNERADO SOB AS HORAS EXTRAS (INTRAJORNADA E
     FERIADOS), REFERENTE AOS ÚLTIMOS 5 ANOS.` — também modelo, com lacunas de data e função.
- Cerca de **3,6 frases por texto** (bem menos que o SEEACONCE, 7). 36% citam data; 66% têm verbo de providência (`INGRESSAR`, `PEDIR`).
- Termos próprios do setor: `CCT`, `ESCALA 12X36`, `PORTEIRO`, `HORAS EXTRAS`, `INTRAJORNADA`, `FERIADOS`, `DSR`, `JUSTA CAUSA`, `ANEXO`.
- Frases iniciais mais comuns: `CONDOMÍNIO …` (31), `O TRABALHADOR …` (11), `INGRESSAR …` (30), `OCORRE …`.

## 2. Nomes e cadastros

| Item | Formato |
|---|---|
| Nome | MAIÚSCULAS, 100% (clientes e condomínios); **sem acento nos condomínios** (0%) |
| Documento | só dígitos; **CPF 100% válido**, CNPJ 100% válido |
| Telefone | só dígitos (11); cliente com 2 telefones em 78% |
| CEP | clientes `##.###-###`; condomínios `#####-###` (84%) ou `##.###-###` (13%) |
| Nascimento | ISO `AAAA-MM-DDT00:00:00` |
| Cidade | objeto com código IBGE |

Cliente (trabalhador) no SINTRACONDCE: documento 100% · CEP/endereço 100% · telefone 98% · **RG 29%** · **nascimento 33%** ·
**estado civil 33%** · **nacionalidade 29%** · profissão 31% · sexo 27% · nome da mãe/pai 24% · e-mail 2%. O cadastro é **enxuto**
(o essencial para localizar a pessoa); o escritório **completa** (nacionalidade 29% → 98%).

Parte adversa (condomínio): documento 100% · endereço 100% · **bairro 22%** · complemento 36% · nome fantasia 31%.

## 3. Nomenclatura de partes

`CONDOMINIO <NOME>` (49 de 66), `COND. <NOME>`, `ED. <NOME>`, `RESIDENCIAL …`, `SUBCONDOMINIO …`, e empresas administradoras
(`… IMOVEIS LTDA`). Há erro de digitação (`CONOMINIO`) e `COND.` abreviado: normalizar antes de comparar.

## 4. Datas e números

- `Data de abertura` = data em que o sindicato registrou; o escritório **reabre** com a data em que assume (50 de 54 pares diferem).
- Só 15 de 66 têm CNJ; o resto é pré-ação — **a chave de ligação é a referência `REF AO ID <n> DO SINTRACONDCE`** escrita pelo escritório.

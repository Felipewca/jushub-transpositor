# rrodrigues — documentos: o que o escritório exige e o que ele mantém no processo

## 1. O que fica ANEXADO ao processo no rrodrigues (medido)

Em 90 processos correlacionados (45 do SEEACONCE e 45 do SINTRACONDCE), **todos os anexos do rrodrigues são `.docx` do próprio
escritório** (277 + 122); **nenhum PDF de cliente** foi copiado da origem. Os nomes seguem um conjunto fixo de peças. **A coluna "Para quê" é inferida do nome do arquivo** (não li o conteúdo das peças):
confirmar com a controladoria antes de tratar como regra.

| Peça (nome padrão) | Para quê | Frequência (SEEACONCE / SINTRACONDCE) |
|---|---|---|
| `CAPA PROCESSO` | capa da pasta/processo | 98 / 20 |
| `ATENDIMENTO PROCESSUAL` | ficha de atendimento com o resumo e a estratégia | 60 / 63 |
| `TEXTO PARA AGENDAMENTO` | texto-modelo para marcar contato/atendimento | 63 / 23 |
| `PETIÇÃO DE JUNTADA` | petição que **junta os documentos** do cliente ao processo | 40 / 12 |
| `PCP …` (`PCP CIVEL-TRAB (RISCO)`, `PCP CIVEL-TRAB (FIXO)`, `PCP PREV (RISCO)`) | **procuração + contrato + declaração de hipossuficiência** num arquivo; **RISCO** = honorário de êxito (percentual), **FIXO** = honorário fixo | poucos |
| `TIMBRADO` | papel timbrado para peças | 10 / 0 |
| `PETIÇÃO DE HABILITAÇÃO`, `SUBSTABELECIMENTO SEM RESERVA` | casos específicos | raros |

Os documentos do **cliente** (RG, comprovante, CTPS, contracheques…) ficam no **Arquivo Virtual** por pasta numerada (faixa do id
do processo), e não como anexo do processo. Ver `DESENHO_ALA_LOTES_DERIVADOS.md` (pasta-modelo, cópia com conferência por hash).

## 2. O que o escritório precisa receber do sindicato para autuar (checklist)

**Identificação:** RG (ou CNH) e CPF · comprovante de residência atualizado.
**Vínculo (trabalhista):** CTPS (digital serve) · TRCT/termo de rescisão · últimos contracheques · extrato do FGTS.
**Previdenciário:** CNIS, PPP/laudo, comprovante de CadÚnico, documentos rurais conforme o caso.
**Do caso coletivo (SINTRACONDCE):** notificação extrajudicial ao condomínio, ofício de cumprimento, convenção coletiva (CCT) vigente.
**Do atendimento:** procuração, contrato de honorários (cláusula **ASSOCIADO** ou **NÃO ASSOCIADO**) e declaração de hipossuficiência
assinados — são as **três peças do PCP**.

## 3. Regras que a ferramenta de autuação já aplica

- O CPF vem do **nome do arquivo** da CTPS digital (`CTPSContratosDigitais_<cpf>_…pdf`) mesmo quando o PDF é imagem.
- A CTPS digital é o documento mais rico (nome civil, CPF, nascimento, mãe, empregador+CNPJ, cargo, salário, período).
- RG fotografado pequeno em folha A4 **não sai por OCR**: IA de visão ou digitação.
- Sem peça gerada com **dado faltando**: o campo fica registrado em "não resolvidos" na tela.

## 4. Pastas (organização)

Pasta numerada `NNNN/` por processo, com a peça `00` (capa) e a cópia dos documentos; modelo = a pasta de um processo feito à mão
(o escritório usa um processo-modelo por tipo). Cópia, nunca mover; conferência por SHA-256; refazer só completa o que faltou.

# Descoberta · modo "Avançado" — autos completos do tribunal até o NEXTT — desenho

**Status:** desenho, não implementado · **Data:** 2026-11-19 · **Revisão 2:** 2026-11-19 (depois de ler o cofre da Mesa)

**Origem:** pedido do Felipe, depois de a "Descobrir processos" (DJEN + DataJud, commit `5e2e74f`) estar de
pé: *"acessar os processos no sistema do tribunal, baixar o processo completo com os anexos e migrar,
inspirado no que a Mesa Previdenciária e o Lexis Web já fazem"*. Na revisão, o Felipe avisou que a Mesa **já tem a
configuração do token e do duplo fator**, e pediu para analisar como ela faz.

**Escopo:** só desenho. Nenhum código foi escrito. Cada afirmação diz se foi **lida no código** ou **não verificada**.

> **Correção da versão 1.** O primeiro desenho dizia que o login no tribunal "exige uma pessoa autenticada
> (certificado + código)". Isso estava **errado/desatualizado**: li o docstring antigo de `captura_lexisweb.py` e de
> `scripts/capturar_por_lista_cnjs.py`. O plano do cofre (`PLANO_COFRE_POR_ADVOGADO_2026-10-29.md`, §6C–6D) registra
> **logins reais sem mão** em JFCE, TJCE e TRT7 (29/10, com o Felipe olhando). Seções 2, 3, 5 e 7 foram refeitas.

---

## 1. O problema que o modo comum não resolve

A descoberta traz só **capa**: o Diário (DJEN) dá partes e CNJ; o DataJud dá classe, assuntos, órgão e data
de ajuizamento. A sessão sai com **0 anexos e 0 fichas** (visto na sessão `ff2e288ba67e`). Para o processo
chegar ao NEXTT **com os autos** — petições, decisões, recibos — alguém precisa entrar no tribunal.

## 2. Como a Mesa e o Lexis Web fazem hoje (lido)

São **três camadas**; o Transpositor só encosta na terceira.

| Camada | Onde | O que faz |
|---|---|---|
| **A. Cofre** (segredos) | Mesa: `cofre_certificados.py`, `cofre_acessos.py`, `cofre_credenciais.py`; arquivos cifrados (Fernet) em `%LOCALAPPDATA%/LEXIS/cofre/<TENANT>/` | guarda o certificado A1 (+ senha), o **segredo do autenticador (QR)** e a **credencial por advogado × sistema** (JFCE, TJCE, TRT7). O código de 6 dígitos (TOTP, RFC 6238) é **gerado na hora** pelo sistema |
| **B. Login do PJe** (robô) | Lexis Web: `core/cofre_credenciais_ponte.py` + `core/cliente_pje.py:227` | pega a credencial do cofre, gera o TOTP, e entra **sem ação manual**. Janela do navegador fora da tela (`PJE_JANELA_OCULTA`); o diálogo "Seleção de certificado" do PJeOffice é lido por OCR e confirmado por nome único + validade (`core/pjeoffice_ocr.py`) |
| **C. Pedido de captura** | Mesa: `captura_lexisweb.py` → rotas `backend/app.py:476-514`; Lexis Web: `backend/main.py:6228` `/api/capturas-diarias/atualizar-processos` | o Mesa **pede** a captura ao Lexis Web em 2 passos (planejar → confirmar) e acompanha |

**Regras de segurança do cofre (lidas):**
- Quem **cadastra/troca/apaga** é só o **gestor**, com a senha dele, **só a partir da máquina do cofre**
  (`trava_portal.motivo_origem`: sem túnel, proxy ou outro site). Nenhuma rota devolve senha, login em claro,
  segredo ou código.
- Cada saída de segredo para um robô entra num **registro de uso**: quem, quando, para quê — sem o valor.
- O cofre é **por máquina** (a chave fica no `%LOCALAPPDATA%` de cada uma).

**Escolha do advogado — "perguntar antes de logar"** (decisão do Felipe, 29/10, substituiu o "padrão silencioso"):
com **mais de uma** credencial no sistema e nenhum advogado escolhido, o login **não acontece**. O planejamento
devolve `escolher_advogado {tribunal: [{advogado_id, nome}]}` e a execução só segue com
`advogados {tribunal: advogado_id}` (vira `LEXIS_ADVOGADO` no .bat do robô) — `backend/main.py:6262-6277`.

**O pedido de captura (camada C), em detalhe:**
1. `entrar(usuario, senha)` → **token do Lexis Web** (8 h). O módulo **não guarda** senha nem token: o navegador
   guarda (sessionStorage) e reenvia a cada chamada. Papéis aceitos: `operador`, `controladoria`, `admin`.
2. `planejar(cnj, token)` → **nada é disparado**; devolve o plano e uma **confirmação de uso único** (presa ao CNJ e à
   sessão, 10 min) e `escolher_advogado`.
3. `confirmar(cnj, token, confirmacao, advogados)` → só dispara com essa confirmação.
4. `situacao(cnj, token, job_id)` → `na_fila / executando / concluida / falhou`, com a fase (captura → sincronizar →
   baseline → contraste) e, ao concluir, `autos {disponivel, paginas}` lidos de `acervo_autos.localizar(cnj)`.

Tribunais com captura: **TRT7, TJCE, JFCE** (`captura_lexisweb.TRIBUNAIS`). Outros → "o Lexis Web não captura este
tribunal automaticamente".

**Outro padrão útil — leitura do PJe** (`mesa_prev/pje_leitura.py`): o robô roda **em outro processo**, só com o
recurso **ligado por variável de ambiente** (`LEXIS_PJE_LEITURA=acompanhado`, desligado por padrão), **uma leitura por
vez**, só do advogado, só da própria máquina. É o modelo para o Avançado nascer **desligado**.

**Alinhamento a considerar:** a OAB da Mesa (`mesa_prev/descoberta_oab.py`) **não duplica** o Lexis Web — importa
`core/descoberta_djen.py` e `scripts/backfill_portfolio_djen.py`. O `descoberta.py` do Transpositor tem busca própria
no Diário. Não comparei as duas; vale decidir se convergem.

## 3. Princípio: o Transpositor PEDE a captura e nunca toca o cofre

Repete a decisão do escritório para a Mesa (docstring de `captura_lexisweb.py`):

1. **Cofre/segredos:** o Transpositor **não lê** certificado, senha, QR nem código. Isso é das camadas A e B. Nem
   `cofre_credenciais_ponte.opcoes()` precisa ser chamado por aqui: o plano do Lexis Web já devolve
   `escolher_advogado` sem segredo.
2. **Autoridade:** a do **Lexis Web** (token + papel). A tela do Transpositor **não tem login** e só escuta em
   `127.0.0.1`; por isso ela **não pode** ser a trava — a trava é o token do Lexis Web.
3. **Confirmação humana a cada captura** (uso único) e **escolha do advogado** quando houver mais de um (CLAUDE.md §0.1/§0.6).

## 4. Fluxo proposto

```
Descobrir (DJEN)  ──►  lista  ──►  [Avançado] só nos marcados (tribunal suportado)
                                          │
   0. Entrar no Lexis Web (token, 8 h)  ◄─┘   (login do usuário; o Transpositor não guarda senha)
   1. Planejar   → plano + código de uso único + `escolher_advogado` (se >1 credencial)
   2. Escolher   → o humano escolhe o advogado (por tribunal) e confirma
   3. Capturar   → Lexis Web: login silencioso (cofre) → baixa os autos
   4. Acompanhar → situacao(job) até concluir; telemetria por CNJ
   5. Ler        → localizar os autos por CNJ (acervo_autos / pasta do tenant) → lista de arquivos
   6. Preencher  → sessão: `anexos[proc_id]` + `origem_autos` (caminho, nº de arquivos, hash)
   7. Conferir   → igual ao modo comum (pessoas + processo já no destino)
   8. Importar   → processo no NEXTT (fluxo existente)
   9. Pasta      → `/api/criar-pastas` cria `NNNN` e COPIA os autos (nunca move; confere SHA-256)
```

O passo 9 reaproveita o que o caso das 88 HTE ensinou (`DESENHO_ALA_LOTES_DERIVADOS.md`).

## 5. Teste ETD (CLAUDE.md) — as 6 perguntas

| Pergunta | Resposta |
|---|---|
| Entra o quê? | CNJs marcados na descoberta, de TRT7/TJCE/JFCE |
| Estágio? | Tratamento (enriquece a sessão com os autos) → Distribuição (NEXTT + Arquivo Virtual) |
| Sai onde? | processo no NEXTT + pasta `NNNN` com os autos |
| Telemetria? | por CNJ: planejado / advogado / capturado / páginas / arquivos / bytes / copiado / hash conferido; tempo |
| Fallback (P3)? | Lexis Web fora do ar, sem token, tribunal não suportado ou captura falha → o processo segue **só com a capa** (modo comum), com aviso |
| Idempotente (P2)? | CNJ já capturado ("capturado há menos de 2 h" → `ja_fresca`) e já copiado (hash) não repete |

**P6 — capacidade declarada** (o que muda com a versão 1): o login **não** depende mais de uma pessoa digitando.
Depende de: **(a)** o cofre cadastrado pelo gestor na máquina do Lexis Web; **(b)** uma **sessão de Windows logada e
desbloqueada** nessa máquina (o robô usa a janela do PJeOffice, mouse e foto da janela — não roda como serviço em
segundo plano nem com a sessão remota desconectada; plano §6D.2); **(c)** **uma captura por vez** (a fila do Lexis
Web); **(d)** máx. **100 CNJs por chamada** (`main.py:6255`). O tempo estimado diverge no código: 0,5 min/processo
(`main.py:6293`) × "3 a 5 min por processo" (texto de `captura_lexisweb.py:254`) — **medir antes de prometer**.

## 6. Interface

- "Descobrir processos" ganha **Avançado**, **desligado por padrão e ligado por variável de ambiente** (modelo do
  `LEXIS_PJE_LEITURA`).
- **Entrar no Lexis Web** (uma vez por sessão, 8 h). O token da Mesa mora no `sessionStorage` do navegador **da origem
  da Mesa**; o Transpositor é **outra origem** (`127.0.0.1:8770`) e **não enxerga** esse token → precisa do próprio
  "Entrar", igual ao da Mesa, ou outra decisão (ver D1).
- **Planejar**: mostra tribunais, quantos processos, e — se `escolher_advogado` vier preenchido — a escolha do advogado
  por tribunal. **Confirmar** só habilita depois da escolha.
- Cartão "3 · Conferência com o destino": linha por processo — *autos: N arquivos / só capa / tribunal não suportado /
  falhou*.
- A tela **nunca** pede senha de tribunal, certificado nem código de autenticador.

## 7. Não verificado / a decidir ANTES de construir

| # | Ponto | Por que importa |
|---|---|---|
| V1 | **Mapeamento autos → campos da planilha** | não li o que a captura devolve; só que são PDFs indexados. Pode não preencher mais campos que o Diário — o ganho certo é **os anexos** |
| V2 | **Anexos "dentro" do NEXTT** | o Transpositor hoje só **baixa** anexos de um NEXTT de origem (`app.py:1021`); `upload_anexo` (`nextt_api.py:373`) sobe **planilhas**. Não verifiquei se o NEXTT aceita anexar documento a processo novo por API. Caminho **certo hoje**: Arquivo Virtual (passo 9) |
| V3 | **Efeito colateral da captura** | o Lexis Web, depois de baixar, faz `sincronizar → baseline → contraste` (`main.py:6287`): **escreve no acervo/Cérebro do escritório**. Para processo que o escritório não acompanha isso pode ser indesejado — **confirmar com o Felipe** |
| V4 | **Onde ficam os autos e como o Transpositor lê** | a Mesa lê o índice `indice_pdfs.db` via `acervo_autos`; o Transpositor teria de ler o mesmo índice ou a pasta `processos/<CNJ>/` do tenant |
| V5 | **Tribunais fora de TRT7/TJCE/JFCE** | ex.: o processo 9 da sessão SEEACONCE é do **TRT8** → só capa |
| V6 | **Documentos sigilosos / negados** | o script do TRT7 cita 403/404 como "a descobrir" |
| V7 | **Cofre e Lexis Web numa máquina só** | o cofre é por máquina; se o Transpositor roda em outra, a captura tem de ocorrer na máquina do Lexis Web |
| V8 | **Janela visível × silenciosa** | a Mesa dispara `abrir_terminal` (janela visível); o Lexis Web tem `silencioso` (modo Despacho) — qual o Avançado usa? |
| V9 | **Texto desatualizado na Mesa** | `captura_lexisweb.planejar` ainda diz "o PJe pede o seu certificado/PIN nessa janela" (de 09/10, antes da C.3). Não é problema do Transpositor, mas **não copiar esse texto** |
| V10 | **Estado real do cofre** | li o **plano** e o código; **não abri o cofre real** nem testei um login. O estado atual (credenciais cadastradas, TRT7/TJCE pendentes?) só o Felipe confirma — o plano marca "pendente" para TJCE/TRT7 num trecho (§6C) e "OK" no seguinte (§6D) |

**Decisões do Felipe — 2026-11-19 ("Seguir recomendadas"):**
- **D1 — Token: DECIDIDO.** O Transpositor tem o **próprio "Entrar no Lexis Web"** (mesmo padrão da Mesa, sem guardar
  nada) — e não compartilha a sessão com a Mesa (exigiria o mesmo domínio/origem).
- **D2 — Janela: DECIDIDO, valendo para os testes.** Captura **visível** (`abrir_terminal`, como a Mesa faz hoje): a
  primeira captura real é feita com o Felipe olhando. O modo silencioso (`silencioso`, Despacho) fica para depois que
  o visível estiver provado.
- **D3 — Efeito no acervo (V3): DECIDIDO só para o teste.** O Lexis Web sincroniza o acervo depois de baixar; **não
  verifiquei se dá para pedir só o download**. O teste da etapa 2 usa **um processo que o escritório já acompanha**
  (a sincronização não muda nada), e a escolha para processos de fora do acervo fica **aberta** até esse teste.

## 8. Ordem sugerida de construção (cada passo isolado e reversível)

1. **Ponte só-leitura** `captura_ponte.py`: `entrar / planejar / confirmar / situacao` (os 5 caminhos fixos do Lexis
   Web), copiando o padrão e as travas de `captura_lexisweb.py` (loopback/HTTPS para senha; 5 falhas/60 s). Teste
   offline com o Lexis Web falso que a Mesa já tem (`testes/lexisweb_falso.py`).
2. **Um CNJ de teste** (TRT7, TJCE ou JFCE) **que o escritório já acompanha**, até a lista de arquivos, **com o Felipe
   olhando e janela visível** (D2/D3) — resolve V1, V3, V4, V6, V8, V10.
3. **Preencher `anexos` na sessão** e mostrar na tela (sem gravar no destino).
4. **Pasta no Arquivo Virtual** via `/api/criar-pastas` (cópia + hash) — resolve V2 pelo caminho conhecido.
5. Só depois: avaliar anexar direto no NEXTT por API.

## 9. O que este modo NÃO é

- Não captura sozinho, **não guarda nem lê credencial, certificado ou código** (é do cofre e do Lexis Web).
- Não substitui a descoberta: é um **enriquecimento opcional** dos processos já escolhidos.
- Não decide: o humano entra no Lexis Web, escolhe o advogado, confirma cada captura e cada importação.

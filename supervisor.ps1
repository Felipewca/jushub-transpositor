# supervisor.ps1 - mantem o Transpositor de pe. ASCII puro (CLAUDE.md 5 / ERR-024).
#
# POR QUE ISTO EXISTE
#   Em 2026-08-19 o servidor caiu e ninguem percebeu por horas. O canal do Telegram
#   ficou mudo, e o sintoma para quem manda documento e' identico ao de "ninguem
#   respondeu ainda": sem alerta, sem retomada, sem forma de saber sem ir olhar.
#
#   O Inicializador rodava o uvicorn em primeiro plano. Processo morto = janela fechada.
#
# O QUE ELE FAZ
#   Sobe o servidor, espera ele terminar, e sobe de novo. Registra cada queda com
#   horario e codigo de saida em data/servidor.log.
#
# O QUE ELE NAO FAZ
#   Nao reinicia em laco cego. Queda RAPIDA e' erro de arranque - codigo quebrado,
#   porta ocupada, dependencia faltando - e reiniciar 500 vezes por minuto so enche o
#   log e esconde a causa. Ai o recuo cresce, e depois de MAX_FALHAS seguidas ele PARA
#   e mostra o erro, em vez de fingir que esta' trabalhando.

param(
    [int]$Porta = 8770,
    [string]$Endereco = "127.0.0.1",  # so esta maquina; ver o comentario antes do laco
    [int]$MaxFalhas = 5,          # quedas rapidas seguidas antes de desistir
    [int]$SegundosParaContarComoVivo = 60
)

$ErrorActionPreference = "Stop"
$raiz = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $raiz "backend"
$logDir = Join-Path $raiz "data"
$log = Join-Path $logDir "servidor.log"
$parar = Join-Path $raiz "PARAR-SERVIDOR"

if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir | Out-Null
}

$python = $env:LEXIS_PYTHON
if (-not $python -or -not (Test-Path -LiteralPath $python)) {
    # Deriva a venv da PROPRIA posicao do script, em vez de um caminho absoluto.
    # O caminho fixo era "D:\ACOMPANHAMENTO DE PROCESSOS\.venvs\..." e deixou de
    # valer quando o sistema mudou de pasta (2026-09-02). O supervisor entao nao
    # achava o python, e a mensagem de erro citava um disco que ja nao era o do
    # projeto - o que manda a pessoa procurar no lugar errado.
    # Tres niveis acima de docs/referencias/<projeto> fica a raiz, onde .venvs mora.
    $raizLexis = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $raiz))
    $python = Join-Path $raizLexis ".venvs\$env:USERNAME-$env:COMPUTERNAME\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "[ERRO] python da venv nao encontrado: $python" -ForegroundColor Red
    Write-Host "       rode o Inicializador.bat, que prepara o ambiente."
    exit 1
}

function Registrar([string]$texto) {
    $linha = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $texto
    Add-Content -LiteralPath $log -Value $linha -Encoding utf8
    Write-Host $linha
}

# ENDERECO 127.0.0.1 POR PADRAO (2026-09-30, decisao do Felipe).
#   Antes era 0.0.0.0, para o link que o bot manda no chat abrir no computador do
#   colega. O preco disso: a tela nao tem login e guarda dados pessoais de clientes,
#   entao qualquer maquina da rede (e, pelo tunel, qualquer um na internet) abria.
#   Agora so esta maquina abre. Para voltar a servir a rede, rode com
#   -Endereco 0.0.0.0 - mas so depois de a tela ter login.
Registrar "supervisor iniciado (porta $Porta, endereco $Endereco, python $python)"
Write-Host ""
Write-Host "Para PARAR: feche esta janela, ou crie o arquivo PARAR-SERVIDOR nesta pasta."
Write-Host "Log das quedas: $log"
Write-Host ""

$falhasSeguidas = 0
$reinicios = 0

while ($true) {
    if (Test-Path -LiteralPath $parar) {
        Registrar "arquivo PARAR-SERVIDOR encontrado - encerrando o supervisor"
        Remove-Item -LiteralPath $parar -Force -ErrorAction SilentlyContinue
        break
    }

    # A saida do servidor VAI PARA ARQUIVO. Sem isto, as linhas [canal] - quem mandou o
    # que, quem foi recusado e por que - existem so na janela do supervisor e somem
    # quando ela fecha. Foi o que aconteceu na primeira versao: a checagem de tamanho
    # registrou a recusa e nao havia onde ler.
    $saida = Join-Path $logDir "canal.log"
    $erros = Join-Path $logDir "canal.err.log"
    $relogio = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = Start-Process -FilePath $python `
        -ArgumentList "-u", "-m", "uvicorn", "app:app", "--host", "$Endereco", "--port", "$Porta" `
        -WorkingDirectory $backend -NoNewWindow -PassThru `
        -RedirectStandardOutput $saida -RedirectStandardError $erros
    $proc.WaitForExit()
    $relogio.Stop()

    $viveu = [int]$relogio.Elapsed.TotalSeconds
    $codigo = $proc.ExitCode
    $reinicios++

    if (Test-Path -LiteralPath $parar) {
        Registrar "encerrado a pedido (PARAR-SERVIDOR)"
        Remove-Item -LiteralPath $parar -Force -ErrorAction SilentlyContinue
        break
    }

    # Sobreviveu tempo suficiente: a queda foi um acidente, nao um defeito de arranque.
    # Zera o contador para que uma queda amanha nao herde o recuo de hoje.
    if ($viveu -ge $SegundosParaContarComoVivo) {
        $falhasSeguidas = 0
        Registrar "servidor caiu apos ${viveu}s (codigo $codigo) - reiniciando"
        $espera = 3
    } else {
        $falhasSeguidas++
        Registrar "queda RAPIDA em ${viveu}s (codigo $codigo) - falha $falhasSeguidas de $MaxFalhas"
        # recuo: 5, 10, 20, 40, 80 - da tempo de a porta liberar e nao esconde o erro
        $espera = [Math]::Min(5 * [Math]::Pow(2, $falhasSeguidas - 1), 80)
    }

    if ($falhasSeguidas -ge $MaxFalhas) {
        Registrar "PAROU: $MaxFalhas quedas rapidas seguidas - o servidor nao sobe"
        Write-Host ""
        Write-Host "O servidor nao consegue subir. Causas mais comuns, nesta ordem:" -ForegroundColor Yellow
        Write-Host "  1. erro de codigo - rode isto para ver a mensagem de verdade:"
        Write-Host "       cd `"$backend`""
        Write-Host "       `"$python`" -c `"import app`""
        Write-Host "  2. porta $Porta ocupada por outro processo:"
        Write-Host "       netstat -ano | findstr $Porta"
        Write-Host "  3. dependencia faltando - rode o Inicializador.bat"
        Write-Host ""
        Write-Host "Reiniciar em laco aqui so encheria o log e esconderia a causa." -ForegroundColor Yellow
        exit 1
    }

    Write-Host "aguardando ${espera}s antes de subir de novo..." -ForegroundColor DarkGray
    Start-Sleep -Seconds $espera
}

Registrar "supervisor encerrado apos $reinicios execucao(oes)"

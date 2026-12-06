# TUNEL.ps1 - sobe o tunel publico que da HTTPS para o webhook do WhatsApp.
#
# Dois modos:
#   .\TUNEL.ps1              -> tunel RAPIDO (URL aleatoria, morre no reinicio)
#   .\TUNEL.ps1 -Nomeado     -> tunel NOMEADO (URL fixa no seu dominio)
#
# O tunel nomeado exige DUAS coisas que so voce pode fazer, uma unica vez:
#   1) ter um dominio dentro da sua conta Cloudflare (nameservers apontando pra la)
#   2) rodar   .\TUNEL.ps1 -Login   e autorizar no navegador
# Depois disso este script cria o tunel, o DNS e o servico - a URL nunca mais muda.
#
# Por que isso importa: no tunel rapido a URL muda a cada reinicio, e cada mudanca
# obriga a reeditar o webhook no painel da Meta. Com dominio proprio, cadastra uma vez.

param(
  [switch]$Login,
  [switch]$Nomeado,
  [string]$Dominio = "",
  [string]$Nome = "lexis-autuacao",
  [int]$Porta = 8770
)

$ErrorActionPreference = "Stop"
$exe = "D:\ACOMPANHAMENTO DE PROCESSOS\storage\cache\cloudflared\cloudflared.exe"
$cfgDir = Join-Path $env:USERPROFILE ".cloudflared"
$cert = Join-Path $cfgDir "cert.pem"

if (-not (Test-Path -LiteralPath $exe)) {
  Write-Host "[ERRO] cloudflared nao encontrado em: $exe" -ForegroundColor Red
  exit 1
}

# ---- passo 1: login (uma vez na vida da maquina) ----
if ($Login) {
  Write-Host "Vai abrir o navegador. Escolha o dominio que ficara com o tunel." -ForegroundColor Cyan
  & $exe tunnel login
  if (Test-Path -LiteralPath $cert) {
    Write-Host "[ok] certificado gravado em $cert" -ForegroundColor Green
    Write-Host "Agora rode:  .\TUNEL.ps1 -Nomeado -Host autuacao.SEUDOMINIO.com.br"
  } else {
    Write-Host "[ERRO] login nao gerou cert.pem" -ForegroundColor Red
    exit 1
  }
  exit 0
}

# ---- passo 2: tunel nomeado ----
if ($Nomeado) {
  if (-not (Test-Path -LiteralPath $cert)) {
    Write-Host "[ERRO] falta o login do Cloudflare (nao existe $cert)" -ForegroundColor Red
    Write-Host "       rode primeiro:  .\TUNEL.ps1 -Login"
    exit 1
  }
  if (-not $Dominio) {
    Write-Host "[ERRO] informe o subdominio, ex:" -ForegroundColor Red
    Write-Host "       .\TUNEL.ps1 -Nomeado -Host autuacao.rrodrigues.adv.br"
    exit 1
  }

  # idempotente: se o tunel ja existe, reaproveita (P2 do manifesto ETD)
  $existe = (& $exe tunnel list --output json | ConvertFrom-Json) |
            Where-Object { $_.name -eq $Nome }
  if ($existe) {
    Write-Host "[ok] tunel '$Nome' ja existe (id $($existe.id))" -ForegroundColor Green
  } else {
    & $exe tunnel create $Nome
    Write-Host "[ok] tunel '$Nome' criado" -ForegroundColor Green
  }

  # DNS: aponta o subdominio para o tunel. Roda de novo sem estragar nada.
  & $exe tunnel route dns --overwrite-dns $Nome $Dominio
  Write-Host "[ok] DNS $Dominio -> $Nome" -ForegroundColor Green

  $yml = Join-Path $cfgDir "config.yml"
  $id = (& $exe tunnel list --output json | ConvertFrom-Json |
         Where-Object { $_.name -eq $Nome }).id
  $conteudo = @"
tunnel: $id
credentials-file: $cfgDir\$id.json

ingress:
  - hostname: $Dominio
    service: http://127.0.0.1:$Porta
  - service: http_status:404
"@
  Set-Content -LiteralPath $yml -Value $conteudo -Encoding utf8
  Write-Host "[ok] config em $yml" -ForegroundColor Green
  Write-Host ""
  Write-Host "URL FIXA: https://$Dominio" -ForegroundColor Yellow
  Write-Host "  webhook a cadastrar na Meta: https://$Dominio/api/whatsapp/webhook"
  Write-Host "  coloque url_publica = https://$Dominio em config\mensageria.json"
  Write-Host ""
  Write-Host "Subindo o tunel (Ctrl+C para parar)..." -ForegroundColor Cyan
  & $exe tunnel run $Nome
  exit 0
}

# ---- modo padrao: tunel rapido ----
Write-Host "Tunel RAPIDO - a URL muda a cada reinicio." -ForegroundColor Yellow
Write-Host "Para URL fixa:  .\TUNEL.ps1 -Login   e depois  .\TUNEL.ps1 -Nomeado -Host ..." -ForegroundColor DarkGray
Write-Host ""
$log = Join-Path $PSScriptRoot "data\cloudflared.log"
# --logfile porque o stdout do cloudflared fica em buffer e o log sai vazio (ERR-054)
& $exe tunnel --url "http://127.0.0.1:$Porta" --logfile $log

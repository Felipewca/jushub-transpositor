@echo off
:: ============================================================================
::  Transpositor NEXTT - inicializador (ASCII puro - ver CLAUDE.md 5 / ERR-024)
::  2026-08-07 (ERR-042): a criacao de venv passou a ser do _LEXIS_BOOTSTRAP.bat.
::  O `python -m venv` que estava aqui pegava o stub da Microsoft Store em
::  maquina limpa: o comando "sucedia", nao criava nada, e o erro so aparecia
::  depois, como falha de pip.
:: ============================================================================
setlocal
chcp 65001 >nul
cd /d "%~dp0"

:: multipart = python-multipart. Sem ele o app NAO importa (as rotas de upload falham ao
:: nascer), e antes o .bat dava a instalacao por boa mesmo com esse pacote faltando.
call "%~dp0_LEXIS_BOOTSTRAP.bat" transpositor "%~dp0backend\requirements.txt" "fastapi uvicorn requests openpyxl dotenv multipart pydantic"
if errorlevel 1 goto :erro

:: Maquina nova: o .env nao viaja no git (tem senha). Cria um vazio a partir do exemplo,
:: para a tela Configuracoes ter onde gravar. Nunca sobrescreve um .env que ja exista.
if not exist "%~dp0config\.env" (
  if exist "%~dp0config\.env.example" (
    copy /Y "%~dp0config\.env.example" "%~dp0config\.env" >nul
    echo [config] config\.env nao existia: criei a partir do .env.example, com os campos vazios.
    echo          Preencha usuario e senha de cada ambiente na tela Configuracoes do sistema.
    echo.
  ) else (
    echo [aviso] config\.env nao existe e nao ha .env.example para copiar.
    echo         Cadastre os acessos na tela Configuracoes do sistema.
    echo.
  )
)

echo [run] subindo o Transpositor em http://127.0.0.1:8770 ...
echo       o navegador abre sozinho quando o servidor responder.
:: 2026-11-12: o navegador abria AQUI, antes de o servidor existir - na primeira vez a pagina
:: vinha como "conexao recusada" e era preciso atualizar. Agora um vigia em segundo plano
:: espera o servidor responder e so entao abre. Se nunca responder, fecha sozinho depois de
:: uns 2 minutos; o motivo aparece na janela do supervisor, logo abaixo.
start "" /min powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -Command "for($i=0;$i -lt 120;$i++){try{Invoke-WebRequest -Uri 'http://127.0.0.1:8770/' -UseBasicParsing -TimeoutSec 3 | Out-Null; Start-Process 'http://127.0.0.1:8770'; exit 0}catch{Start-Sleep -Seconds 1}}; exit 1"

:: 2026-08-19: o uvicorn rodava direto aqui, em primeiro plano. Quando o processo
:: morria, a janela fechava e ninguem subia de volta - o canal do Telegram ficava mudo
:: e o sintoma, para quem manda documento, era igual ao de "ainda nao responderam".
:: O supervisor sobe, vigia, reinicia, e registra cada queda em data\servidor.log.
:: Ele NAO reinicia em laco cego: queda rapida seguida e' erro de arranque, e ai ele
:: para e mostra a causa (ver supervisor.ps1).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0supervisor.ps1"
endlocal
exit /b 0

:erro
echo.
echo [ERRO] Nao foi possivel preparar o ambiente. Veja as mensagens acima.
pause
endlocal
exit /b 1

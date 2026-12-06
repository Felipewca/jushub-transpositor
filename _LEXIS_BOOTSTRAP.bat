@echo off
:: ============================================================================
::  _LEXIS_BOOTSTRAP.bat - bootstrap universal de ambiente (Python + venv + deps)
::  Canonico: ferramentas\bats\_LEXIS_BOOTSTRAP.bat
::  Copias identicas vivem na pasta de cada sistema standalone de
::  docs\referencias\ (ver SINCRONIZAR_BOOTSTRAP.bat). Nao edite a copia: edite
::  este arquivo e rode o sincronizador.
:: ============================================================================
::
::  USO (dentro do .bat de um sistema):
::      call "%~dp0_LEXIS_BOOTSTRAP.bat" <SLUG> ["<req>"] ["<modulos>"] ["<pacotes>"]
::      if errorlevel 1 goto erro
::      "%LEXIS_PYTHON%" app.py
::
::      SLUG          nome curto do sistema (vira o nome da venv). Obrigatorio.
::      requirements  caminho do requirements.txt. Opcional.
::      modulos       nomes de IMPORT que precisam funcionar pro sistema subir,
::                    separados por espaco. Opcional, mas e' o que detecta o
::                    caso "instalou e ainda faltou coisa".
::      pacotes       nomes de PACOTE pip a instalar ALEM do requirements.
::                    Opcional. Usado por quem precisa de um extra que nao esta
::                    no requirements do sistema (ex.: o INICIAR_HUB precisa de
::                    pystray/Pillow/psutil).
::
::  ATENCAO aos dois ultimos: sao namespaces DIFERENTES e nao da pra derivar um
::  do outro. Pillow importa como PIL, python-docx como docx, PyMuPDF como fitz,
::  beautifulsoup4 como bs4, python-dotenv como dotenv, faster-whisper como
::  faster_whisper. Passar nome de import pro pip (ou o contrario) da erro
::  obscuro - por isso sao dois parametros, e nao um.
::
::  EXPORTA pro chamador:
::      LEXIS_PYTHON    python.exe da venv (com console)
::      LEXIS_PYTHONW   pythonw.exe da venv (sem console)
::      LEXIS_VENV_DIR  pasta da venv
::
::  Sai com errorlevel 1 se nao conseguiu preparar o ambiente.
::
::  Variaveis de controle (opcionais, setar ANTES do call):
::      LEXIS_PY_MINOR      versao minor preferida    (default 3.11)
::      LEXIS_PY_FULL       versao completa a baixar  (default 3.11.9)
::      LEXIS_SEM_INSTALAR  =1 proibe instalar Python (falha em vez de instalar)
::
:: ----------------------------------------------------------------------------
::  POR QUE ISTO EXISTE (2026-08-07, ERR-042)
::
::  Sintoma do Felipe: "em computador novo, mesmo instalando todas as
::  dependencias, o sistema nao inicializa". Tres causas somadas:
::
::  1. VENV VIAJANDO JUNTO COM A PASTA. Os sistemas guardavam a venv em
::     <pasta>\.venv. Quando a pasta e' copiada pra outra maquina, a .venv vem
::     junto - e o pyvenv.cfg dela aponta pro Python da maquina ANTIGA
::     (C:\Users\Usuario\...). O launcher fazia so `if exist .venv\Scripts\
::     python.exe goto :run`: o arquivo EXISTE, entao ele pulava a criacao e
::     rodava um python que morre em "did not find executable at ...".
::     Instalar dependencias no Python global nao adiantava nada, porque o
::     launcher nunca chegava a usar o Python global.
::     -> AQUI: a venv mora em %USERPROFILE%\.lexis\, fora da pasta que e'
::        copiada, e a checagem e' "o python da venv EXECUTA?", nunca
::        "o arquivo existe?".
::
::  2. STUB DA MICROSOFT STORE. Em Windows limpo existe um python.exe de 0 byte
::     em %LOCALAPPDATA%\Microsoft\WindowsApps. Ele faz `where python` dar
::     sucesso mas nao executa nada (abre a loja). Os launchers usavam
::     `where python && set BASE_PY=python` e caiam exatamente nessa armadilha.
::     -> AQUI: so aceita interpretador que consiga IMPRIMIR o proprio caminho.
::        Mesmo criterio de scripts\_venv_doctor.py (ERR-040).
::
::  3. NINGUEM INSTALAVA O PYTHON. Todos os launchers (menos o Divisor de PDF)
::     apenas imprimiam "instale o Python e tente de novo".
::     -> AQUI: instala sozinho, por usuario, sem admin - winget primeiro,
::        instalador oficial do python.org como reserva.
::
::  Python 3.11 de proposito: e' a versao homologada do projeto (CLAUDE.md 9),
::  tem wheel pronta pra tudo que o LEXIS usa, e permite que
::  scripts\_venv_doctor.py REPARE as venvs 3.11 ja existentes em .venvs\ sem
::  baixar nada. O 3.14 foi justamente o que quebrou (wheels cp314 faltando).
:: ============================================================================

setlocal EnableExtensions EnableDelayedExpansion

set "SLUG=%~1"
set "REQ=%~2"
set "MODULOS=%~3"
set "PACOTES=%~4"

if "%SLUG%"=="" (
    echo   [ERRO interno] _LEXIS_BOOTSTRAP.bat chamado sem SLUG.
    set "STATUS=1"
    goto :fim
)

if not defined LEXIS_PY_MINOR set "LEXIS_PY_MINOR=3.11"
if not defined LEXIS_PY_FULL  set "LEXIS_PY_FULL=3.11.9"

:: --- Bytecode FORA da pasta do sistema (2026-08-07) -------------------------
::  Por padrao o Python grava __pycache__\*.pyc AO LADO de cada .py. Servindo o
::  sistema de um share de rede, isso e' escrita no SERVIDOR no primeiro import
::  de cada modulo - medido: 9 pastas __pycache__ nasceram dentro do bundle so
::  de rodar os sistemas uma vez.
::  Tres problemas: grava onde deveria ser so leitura; falha calado se o share
::  for somente-leitura; e usuarios simultaneos disputam o mesmo arquivo.
::  PYTHONPYCACHEPREFIX manda TODO o bytecode pra uma arvore espelhada local.
::  LOCALAPPDATA de proposito, e nao USERPROFILE: LOCALAPPDATA nunca e' roaming
::  nem sincronizado por OneDrive - bytecode nao pode viajar entre maquinas.
if not defined PYTHONPYCACHEPREFIX set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\RR\pycache"

set "VENV_DIR=%USERPROFILE%\.lexis\%SLUG%-venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "VENV_PYW=%VENV_DIR%\Scripts\pythonw.exe"
set "STAMP=%VENV_DIR%\.requirements.sha256"
set "STATUS=0"
set "BASE_PY="
set "REQ_HASH="

echo   [ambiente] sistema : %SLUG%
echo   [ambiente] venv    : %VENV_DIR%

:: ===========================================================================
::  1) A venv desta maquina existe E EXECUTA?
::     "existe" nao basta - e' exatamente isso que deixava o sistema morto.
:: ===========================================================================
if not exist "%VENV_PY%" goto :precisa_venv
"%VENV_PY%" -c "import sys" >nul 2>&1
if not errorlevel 1 (
    echo   [ambiente] venv OK.
    goto :deps
)
echo   [ambiente] a venv existe mas NAO executa - o Python base dela sumiu.
echo   [ambiente] vou reparar ou refazer.

:: ===========================================================================
::  2) Achar um Python REAL nesta maquina; se nao houver, instalar.
:: ===========================================================================
:precisa_venv
call :achar_python
if defined BASE_PY goto :tem_python

if /I "%LEXIS_SEM_INSTALAR%"=="1" (
    echo   [ERRO] Python nao encontrado e a instalacao automatica esta desligada.
    set "STATUS=1"
    goto :fim
)

echo.
echo   ============================================================
echo     Python nao encontrado nesta maquina.
echo     Instalando Python %LEXIS_PY_FULL% automaticamente.
echo     (instalacao POR USUARIO - nao pede senha de administrador)
echo   ============================================================
echo.

where winget >nul 2>&1
if errorlevel 1 goto :baixar_python

echo   [python] tentando via winget...
winget install -e --id Python.Python.%LEXIS_PY_MINOR% --scope user --silent --accept-package-agreements --accept-source-agreements
call :achar_python
if defined BASE_PY goto :tem_python
echo   [python] winget nao resolveu. Indo pro instalador oficial.

:baixar_python
set "PY_ARCH=amd64"
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set "PY_ARCH=arm64"
echo   [python] baixando o instalador oficial do python.org (%PY_ARCH%)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $u='https://www.python.org/ftp/python/%LEXIS_PY_FULL%/python-%LEXIS_PY_FULL%-%PY_ARCH%.exe'; $o=$env:TEMP + '\python-%LEXIS_PY_FULL%-%PY_ARCH%.exe'; Write-Host ('  baixando ' + $u); Invoke-WebRequest -Uri $u -OutFile $o -UseBasicParsing; Write-Host '  instalando em modo silencioso...'; $p = Start-Process -FilePath $o -ArgumentList '/quiet','InstallAllUsers=0','PrependPath=1','Include_launcher=1','Include_pip=1','Include_test=0' -Wait -PassThru; exit $p.ExitCode"
if errorlevel 1 echo   [python] o instalador retornou codigo de erro.
call :achar_python
if defined BASE_PY goto :tem_python

echo.
echo   [ERRO] Nao foi possivel instalar o Python automaticamente.
echo          Baixe manualmente em:
echo            https://www.python.org/downloads/release/python-3119/
echo          e marque "Add python.exe to PATH" durante a instalacao.
echo          OBS: o "python" que abre a Microsoft Store NAO serve.
echo.
set "STATUS=1"
goto :fim

:tem_python
echo   [python] usando: %BASE_PY%

:: ===========================================================================
::  3) Reparar a venv quebrada (barato) ou refazer do zero.
:: ===========================================================================
if not exist "%USERPROFILE%\.lexis" mkdir "%USERPROFILE%\.lexis" >nul 2>&1
if not exist "%VENV_DIR%\pyvenv.cfg" goto :criar_venv

echo   [ambiente] tentando reparar a venv (preserva os pacotes ja baixados)...
"%BASE_PY%" -m venv --upgrade "%VENV_DIR%" >nul 2>&1
call :venv_roda
if not errorlevel 1 (
    echo   [ambiente] reparo OK - nenhum download necessario.
    del /F /Q "%STAMP%" >nul 2>&1
    goto :deps
)
echo   [ambiente] reparo nao resolveu (a versao do Python mudou). Refazendo.
rmdir /S /Q "%VENV_DIR%" >nul 2>&1

:criar_venv
echo   [ambiente] criando a venv...
"%BASE_PY%" -m venv "%VENV_DIR%"
call :venv_roda
if errorlevel 1 (
    echo.
    echo   [ERRO] Falha ao criar o ambiente virtual em:
    echo          %VENV_DIR%
    echo          Verifique espaco em disco e permissao de escrita no seu perfil.
    set "STATUS=1"
    goto :fim
)
echo   [ambiente] venv criada.

:: ===========================================================================
::  4) Dependencias - idempotente (ETD P2).
::     Reinstala so quando o requirements.txt mudou OU quando algum modulo
::     essencial nao importa. Rodar 2x seguidas nao baixa nada de novo.
:: ===========================================================================
:deps
set "PRECISA=0"

if "%REQ%"=="" goto :checar_modulos
if not exist "%REQ%" (
    echo   [deps] AVISO: requirements nao encontrado em "%REQ%" - seguindo sem ele.
    set "REQ="
    goto :checar_modulos
)

call :hash_req
set "HASH_ANTIGO="
if exist "%STAMP%" set /p HASH_ANTIGO=<"%STAMP%"
if not "!REQ_HASH!"=="!HASH_ANTIGO!" (
    echo   [deps] o requirements.txt mudou desde a ultima instalacao.
    set "PRECISA=1"
)

:checar_modulos
call :faltam_modulos
if errorlevel 1 set "PRECISA=1"

if "%PRECISA%"=="0" (
    echo   [deps] tudo ja instalado.
    goto :pronto
)

echo.
echo   [deps] instalando dependencias. Na primeira vez pode levar varios
echo          minutos e baixar centenas de MB. NAO feche esta janela.
echo.
"%VENV_PY%" -m pip install --upgrade pip --disable-pip-version-check

set "REQ_FALHOU=0"
if "%REQ%"=="" goto :deps_extra
"%VENV_PY%" -m pip install -r "%REQ%" --disable-pip-version-check
if errorlevel 1 (
    set "REQ_FALHOU=1"
    echo   [deps] AVISO: algum pacote do requirements.txt falhou.
    echo          Vou verificar se o essencial subiu mesmo assim.
)

:: Pacotes extras pedidos pelo chamador (nomes de PACOTE, nao de import).
:deps_extra
if "%PACOTES%"=="" goto :deps_conferir
echo   [deps] instalando os pacotes extras: %PACOTES%
"%VENV_PY%" -m pip install %PACOTES% --disable-pip-version-check
if errorlevel 1 set "REQ_FALHOU=1"

:: So carimba o hash se TUDO passou. Carimbar depois de uma instalacao parcial
:: faria a proxima execucao pular a reinstalacao e o sistema seguiria quebrado
:: em silencio - o oposto do que este arquivo existe pra resolver.
:deps_conferir
if "%REQ_FALHOU%"=="0" if defined REQ_HASH >"%STAMP%" echo !REQ_HASH!

call :faltam_modulos
if errorlevel 1 (
    echo.
    echo   [ERRO] Mesmo depois da instalacao, estes modulos nao importam:
    echo         !MODULOS_FALTANDO!
    echo.
    echo          Rode o comando abaixo para ver o erro completo do pip:
    echo            "%VENV_PY%" -m pip install -r "%REQ%"
    echo.
    echo          Lembre que o nome acima e' de IMPORT, nao de pacote:
    echo          PIL vem de Pillow, docx de python-docx, fitz de PyMuPDF,
    echo          bs4 de beautifulsoup4, dotenv de python-dotenv.
    set "STATUS=1"
    goto :fim
)

:pronto
if not exist "%VENV_PYW%" set "VENV_PYW=%VENV_PY%"
echo   [ambiente] pronto.
goto :fim


:: ===========================================================================
::  Sub-rotinas
:: ===========================================================================

:venv_roda
::  errorlevel 0 se o python da venv executa; 1 caso contrario.
if not exist "%VENV_PY%" exit /b 1
"%VENV_PY%" -c "import sys" >nul 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:hash_req
::  SHA256 do requirements em REQ_HASH. certutil existe em todo Windows.
set "REQ_HASH="
for /f "skip=1 delims=" %%h in ('certutil -hashfile "%REQ%" SHA256 2^>nul') do (
    if not defined REQ_HASH set "REQ_HASH=%%h"
)
if defined REQ_HASH set "REQ_HASH=!REQ_HASH: =!"
exit /b 0

:faltam_modulos
::  errorlevel 1 se algum modulo de %MODULOS% nao importa na venv.
::  Deixa a lista do que faltou em MODULOS_FALTANDO.
set "MODULOS_FALTANDO="
if "%MODULOS%"=="" exit /b 0
if not exist "%VENV_PY%" exit /b 1
for %%m in (%MODULOS%) do (
    "%VENV_PY%" -c "import %%m" >nul 2>&1
    if errorlevel 1 set "MODULOS_FALTANDO=!MODULOS_FALTANDO! %%m"
)
if defined MODULOS_FALTANDO exit /b 1
exit /b 0

:achar_python
::  Preenche BASE_PY com um Python que EXECUTA DE VERDADE.
::  Exigir que ele IMPRIMA o proprio caminho e' o que descarta o stub de 0 byte
::  da Microsoft Store, que passa no `where python` e nao roda nada (ERR-040).
set "BASE_PY="
call :try_py %LEXIS_PY_MINOR%
call :try_py 3.11
call :try_py 3.12
call :try_py 3.13
call :try_py 3.10
call :try_py 3.14
call :try_path
:: Pastas classicas de instalacao. Cobre a maquina RECEM-instalada, onde o PATH
:: desta janela do cmd ainda e' o de ANTES do instalador rodar.
call :try_dir "%LOCALAPPDATA%\Programs\Python\Python311"
call :try_dir "%LOCALAPPDATA%\Programs\Python\Python312"
call :try_dir "%LOCALAPPDATA%\Programs\Python\Python313"
call :try_dir "%LOCALAPPDATA%\Programs\Python\Python310"
call :try_dir "%ProgramFiles%\Python311"
call :try_dir "%ProgramFiles%\Python312"
call :try_dir "%ProgramFiles%\Python313"
exit /b 0

:try_py
if defined BASE_PY exit /b 0
for /f "delims=" %%p in ('py -%1 -c "import sys;print(sys.executable)" 2^>nul') do (
    if not defined BASE_PY set "BASE_PY=%%p"
)
exit /b 0

:try_path
if defined BASE_PY exit /b 0
for /f "delims=" %%p in ('python -c "import sys;print(sys.executable)" 2^>nul') do (
    if not defined BASE_PY set "BASE_PY=%%p"
)
exit /b 0

:try_dir
::  %1 = pasta de instalacao (pode ter espaco). O par de aspas extra em torno do
::  comando e' o idioma que INICIAR_LEXIS.bat:189 ja usa pra caminho com espaco.
if defined BASE_PY exit /b 0
if not exist "%~1\python.exe" exit /b 0
for /f "delims=" %%p in ('""%~1\python.exe" -c "import sys;print(sys.executable)"" 2^>nul') do (
    if not defined BASE_PY set "BASE_PY=%%p"
)
exit /b 0


:fim
:: PYTHONPYCACHEPREFIX sai junto: sem exportar, o endlocal o descartaria e o
:: python lancado pelo chamador voltaria a gravar .pyc dentro da pasta do share.
endlocal & set "LEXIS_PYTHON=%VENV_PY%" & set "LEXIS_PYTHONW=%VENV_PYW%" & set "LEXIS_VENV_DIR=%VENV_DIR%" & set "PYTHONPYCACHEPREFIX=%PYTHONPYCACHEPREFIX%" & exit /b %STATUS%

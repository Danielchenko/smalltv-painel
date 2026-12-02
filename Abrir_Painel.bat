@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Painel SmallTV

set "PY="
set "PYW="
py -3 --version >nul 2>nul && (set "PY=py -3" & set "PYW=pyw -3")
if not defined PY (
  python --version >nul 2>nul && (set "PY=python" & set "PYW=pythonw")
)

if not defined PY (
  echo Python nao esta instalado. Tentando instalar com o winget...
  winget install -e --id Python.Python.3.12 --accept-source-agreements --accept-package-agreements
  echo.
  echo Se a instalacao terminou sem erros, FECHE esta janela e abra o Abrir_Painel.bat de novo.
  echo Se deu erro, instale manualmente em https://www.python.org/downloads/
  echo ^(marque "Add python.exe to PATH" no instalador^) e abra este arquivo de novo.
  pause
  exit /b 1
)

if not exist ".instalado2" (
  echo Primeira vez: instalando o que o painel precisa ^(pode demorar um pouco^)...
  %PY% -m pip install --quiet psutil pillow requests
  if errorlevel 1 (
    echo Falha ao instalar as dependencias.
    pause
    exit /b 1
  )
  %PY% -m pip install --quiet winrt-runtime winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams
  if errorlevel 1 echo Nao foi possivel instalar o suporte a "tocando agora"; essa tela sera ignorada.
  %PY% -m pip install --quiet pystray
  if errorlevel 1 echo Nao foi possivel instalar o icone da bandeja; o painel vai minimizar na barra de tarefas.
  echo ok> ".instalado2"
)

start "" %PYW% SmallTV_Painel.pyw
exit /b 0

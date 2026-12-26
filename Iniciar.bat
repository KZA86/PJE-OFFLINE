@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=py -3"
%PYTHON% -c "import sys" >nul 2>&1
if errorlevel 1 (
  if exist "%LOCALAPPDATA%\Python\bin\python.exe" (
    set PYTHON="%LOCALAPPDATA%\Python\bin\python.exe"
  ) else (
    set "PYTHON=python"
  )
)

%PYTHON% -c "import tkinter" >nul 2>&1
if errorlevel 1 (
  echo Instale o Python 3 com suporte a Tkinter para abrir o PJe Offline.
  pause
  exit /b 1
)

%PYTHON% -c "import pymupdf" >nul 2>&1
if errorlevel 1 (
  %PYTHON% -m pip install PyMuPDF
  if errorlevel 1 (
    pause
    exit /b 1
  )
)

%PYTHON% app.py
if errorlevel 1 pause

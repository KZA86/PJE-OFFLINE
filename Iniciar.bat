@echo off
cd /d "%~dp0"
py -3 -c "import fitz" 2>nul
if errorlevel 1 (
  py -3 -m pip install PyMuPDF
  if errorlevel 1 (pause & exit /b 1)
)
py -3 app.py
pause

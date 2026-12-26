# Gera dist\PJe-Offline-Setup-<versão>.exe. Requer Python 3 e Inno Setup 6:
#   winget install JRSoftware.InnoSetup
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot

function Assert-Success($step) {
    if ($LASTEXITCODE -ne 0) { throw "Falha em: $step" }
}

$iscc = @(
    (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $iscc) { throw 'Instale o Inno Setup 6: winget install JRSoftware.InnoSetup' }

$python = 'build\venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    py -3 -m venv build\venv
    Assert-Success 'criar o ambiente Python'
}
& $python -m pip install --quiet --disable-pip-version-check PyMuPDF==1.28.2 pyinstaller==6.22.3
Assert-Success 'instalar as dependências'

& $python -m PyInstaller --noconfirm --clean --windowed --name 'PJe Offline' `
    --icon "$PSScriptRoot\icone.ico" --add-data "$PSScriptRoot\icone.ico;." `
    --add-data "$PSScriptRoot\ocr_windows.ps1;." --specpath build app.py
Assert-Success 'empacotar o aplicativo'

& $iscc /Qp instalador.iss
Assert-Success 'gerar o instalador'
Get-ChildItem dist\PJe-Offline-Setup-*.exe

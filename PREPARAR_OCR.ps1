param([switch]$DescargarModelos)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$app = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path $app)) { throw 'Primero ejecuta INSTALAR.bat para crear el entorno de SIGER.' }

# Reutiliza el entorno de Estado de Cuenta Engine si ya está disponible.
& $app ocr_runtime.py --runtime-check
if ($LASTEXITCODE -ne 0) {
    $ocr = Join-Path $PSScriptRoot '.venv-ocr\Scripts\python.exe'
    if (!(Test-Path $ocr)) {
        $launcher = Get-Command py -ErrorAction SilentlyContinue
        if (!$launcher) { throw 'Se necesita Python 3.12 x64 o 3.13 x64, o un entorno de Estado de Cuenta Engine con PaddleOCR.' }
        & py -3.12 -c "import struct; assert struct.calcsize('P') == 8"
        if ($LASTEXITCODE -eq 0) { & py -3.12 -m venv .venv-ocr }
        else {
            & py -3.13 -c "import struct; assert struct.calcsize('P') == 8"
            if ($LASTEXITCODE -ne 0) { throw 'Instala Python 3.12 x64 o usa el Python de Estado de Cuenta Engine.' }
            & py -3.13 -m venv .venv-ocr
        }
        if (!(Test-Path $ocr)) { throw 'No se pudo crear el entorno separado de OCR.' }
    }
    & $ocr -m pip install -r requirements-ocr.txt
    if ($LASTEXITCODE -ne 0) { throw 'No se instaló PaddleOCR. Revisa que el entorno separado sea Python 3.12/3.13 x64.' }
}
if ($DescargarModelos) {
    & $app ocr_runtime.py --prepare-models
    if ($LASTEXITCODE -ne 0) { exit 1 }
}
& $app ocr_runtime.py --check
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Reutiliza los modelos de Estado de Cuenta Engine o ejecuta PREPARAR_OCR.bat -DescargarModelos.'
    exit 1
}
exit 0

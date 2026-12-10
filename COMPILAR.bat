@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Falta el entorno virtual. Ejecuta INSTALAR.bat.
  exit /b 1
)
set "PYTHONUTF8=1"
set "PLAYWRIGHT_BROWSERS_PATH=0"
echo === Preparando compilacion local; puede descargar dependencias de PyPI y Chromium ===
".venv\Scripts\python.exe" -m pip install -r requirements.txt "pyinstaller>=6.19,<7"
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 exit /b 1
call VALIDAR.bat --browser
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --windowed --name SIGER-Consultas --collect-all playwright --collect-all openpyxl --collect-all flet --collect-all flet_desktop app.py
if errorlevel 1 exit /b 1
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $exe=Join-Path (Get-Location) 'dist\SIGER-Consultas\SIGER-Consultas.exe'; $p=Start-Process -FilePath $exe -ArgumentList '--self-test' -Wait -PassThru; if ($p.ExitCode -ne 0) { throw ('Autoprueba fallida: '+$p.ExitCode) }; Copy-Item GUIA_PORTABLE.md dist\SIGER-Consultas\LEER_PRIMERO.md -Force; Compress-Archive -Path dist\SIGER-Consultas -DestinationPath dist\SIGER-Consultas-Windows-x64.zip -Force"
if errorlevel 1 exit /b 1
echo ZIP local: dist\SIGER-Consultas-Windows-x64.zip
echo No se publica ni se sube a GitHub.
exit /b 0

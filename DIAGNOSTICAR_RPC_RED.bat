@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Falta el entorno virtual. Ejecuta INSTALAR.bat.
  exit /b 1
)
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" diagnosticar_rpc_red.py %*
exit /b %errorlevel%

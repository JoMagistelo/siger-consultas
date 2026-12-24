@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Falta el entorno virtual. Ejecuta INSTALAR.bat.
  exit /b 1
)
set "PYTHONUTF8=1"
set "NOMINA_BROWSER_TEST=0"
set "RPC_BROWSER_TEST=0"
echo === Validacion local: sintaxis y pruebas unitarias ===
".venv\Scripts\python.exe" -m compileall -q app.py app_flet.py dgec_ui.py core.py nomina.py nomina_ui.py diagnosticar_nomina.py diagnosticar_rpc.py diagnosticar_rpc_red.py rpc_transporte.py rpc_ajax.py rpc_detalles.py rpc_view.py cedula.py cedula_pdf.py cedula_ui.py expediente.py ocr_runtime.py windows_expediente_drop.py tests
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m unittest discover -s tests -v
if errorlevel 1 exit /b 1
if /i "%~1"=="--browser" (
  echo === Integracion de Chromium con datos sinteticos, sin portal real ===
  set "NOMINA_BROWSER_TEST=1"
  set "RPC_BROWSER_TEST=1"
  ".venv\Scripts\python.exe" -m unittest discover -s tests -p test_nomina_browser.py -v
  if errorlevel 1 exit /b 1
  ".venv\Scripts\python.exe" -m unittest discover -s tests -p test_rpc_diagnostic.py -v
  if errorlevel 1 exit /b 1
  ".venv\Scripts\python.exe" -m unittest discover -s tests -p test_rpc_detalles.py -v
  if errorlevel 1 exit /b 1
)
echo Validacion local correcta.
exit /b 0



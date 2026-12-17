@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0PREPARAR_OCR.ps1" %*
exit /b %ERRORLEVEL%

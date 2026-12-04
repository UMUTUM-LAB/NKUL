@echo off
rem ======================================================================
rem  NKUL — lancement direct depuis le code source (17.14.1)
rem  Pour un poste qui a Python 3.10+ mais pas l'exécutable. Si un
rem  environnement fait deja tourner NKUL, il est utilise ; sinon le premier
rem  lancement installe les bibliotheques (dossier .venv).
rem ======================================================================
setlocal
cd /d "%~dp0\.."
chcp 65001 >nul
rem 17.14.1 : un environnement qui fait deja tourner NKUL est utilise tel
rem quel (environnement active, .venv/venv/env du dossier, Python du
rem systeme) ; .venv n'est cree que si aucun ne convient.
set "PY="
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\pythonw.exe" set "PY=%VIRTUAL_ENV%\Scripts\pythonw.exe"
if not defined PY if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\pythonw.exe" set "PY=%CONDA_PREFIX%\pythonw.exe"
for %%D in (.venv venv env) do if not defined PY if exist "%%D\Scripts\pythonw.exe" set "PY=%CD%\%%D\Scripts\pythonw.exe"
if defined PY goto :verifier
for /f "delims=" %%P in ('py -3 -c "import sys,os; print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do set "PY=%%P"
if not defined PY for /f "delims=" %%P in ('python -c "import sys,os; print(os.path.join(os.path.dirname(sys.executable),'pythonw.exe'))" 2^>nul') do set "PY=%%P"
if not defined PY goto :installer

:verifier
"%PY%" -c "import nacl, cbor2, aiohttp, cryptography, PyQt5, qasync" 2>nul
if not errorlevel 1 goto :lancer
if exist ".venv\Scripts\pythonw.exe" goto :erreur

:installer
echo Aucun Python ne fait tourner NKUL : installation dans .venv (premier lancement)...
py -3 -m venv .venv || python -m venv .venv || goto :erreur
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt || goto :erreur
set "PY=%CD%\.venv\Scripts\pythonw.exe"

:lancer
start "" "%PY%" gui.py %*
exit /b 0

:erreur
echo.
echo Installation impossible : Python 3.10 ou plus recent est-il installe ?
echo https://www.python.org/downloads/ (cocher "Add python.exe to PATH")
pause
exit /b 1

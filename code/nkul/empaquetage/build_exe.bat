@echo off
rem ======================================================================
rem  NKUL - fabrication de l'executable Windows (17.14.1)
rem
rem  Utilise l'environnement Python qui fait DEJA tourner NKUL : rien n'est
rem  telecharge, sauf PyInstaller s'il manque a cet environnement.
rem
rem  Environnement retenu, dans cet ordre :
rem    1. celui donne en argument :
rem         build_exe.bat C:\chemin\vers\python.exe
rem         build_exe.bat C:\chemin\vers\mon_env        (dossier d'un venv)
rem    2. l'environnement ACTIVE dans cette fenetre (venv ou conda)
rem    3. un dossier .venv, venv ou env dans le dossier de NKUL
rem    4. le Python du systeme (py -3, puis python)
rem  Il doit savoir importer les bibliotheques de NKUL ; sinon, le script
rem  s'arrete et dit lesquelles manquent (il ne les installe pas de lui-meme).
rem
rem  Resultat : dist\NKUL\NKUL.exe - copier TOUT le dossier dist\NKUL.
rem ======================================================================
setlocal
cd /d "%~dp0\.."
chcp 65001 >nul
set "PY="

echo.
echo [1/4] Recherche de l'environnement Python de NKUL...

rem --- 1. argument -------------------------------------------------------
if "%~1"=="" goto :actif
if exist "%~1\Scripts\python.exe" set "PY=%~1\Scripts\python.exe"
if exist "%~1\python.exe" if not defined PY set "PY=%~1\python.exe"
if /i "%~x1"==".exe" if exist "%~1" set "PY=%~1"
if defined PY goto :trouve
echo   Introuvable : %~1
goto :erreur

rem --- 2. environnement active ------------------------------------------
:actif
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "PY=%VIRTUAL_ENV%\Scripts\python.exe"
if defined PY goto :trouve
if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\python.exe" set "PY=%CONDA_PREFIX%\python.exe"
if defined PY goto :trouve

rem --- 3. environnement dans le dossier de NKUL --------------------------
:local
for %%D in (.venv venv env) do if not defined PY if exist "%%D\Scripts\python.exe" set "PY=%CD%\%%D\Scripts\python.exe"
if defined PY goto :trouve

rem --- 4. Python du systeme ----------------------------------------------
for /f "delims=" %%P in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do set "PY=%%P"
if defined PY goto :trouve
for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)" 2^>nul') do set "PY=%%P"
if defined PY goto :trouve
echo   Aucun Python trouve. Indiquez-le : build_exe.bat C:\chemin\vers\python.exe
goto :erreur

:trouve
echo   Environnement : %PY%

echo.
echo [2/4] Cet environnement fait-il tourner NKUL ?
"%PY%" -c "import nacl, cbor2, aiohttp, cryptography, PyQt5, qasync" 2>nul
if errorlevel 1 goto :incomplet
"%PY%" gui.py --verifier-composants
echo   (Une fonction ABSENTE ici le sera aussi dans l'executable.)

echo.
echo [3/4] PyInstaller...
"%PY%" -m PyInstaller --version >nul 2>&1
if not errorlevel 1 goto :construire
echo   PyInstaller manque a cet environnement : installation (seul telechargement).
"%PY%" -m pip install pyinstaller || goto :sanspyinstaller

:construire
echo   Construction de l'executable...
"%PY%" -m PyInstaller --noconfirm --clean --distpath dist --workpath build empaquetage\nkul.spec || goto :erreur

echo.
echo [4/4] Verification des composants embarques...
"dist\NKUL\NKUL.exe" --verifier-composants
type dist\NKUL\composants.txt

echo.
echo Termine : dist\NKUL\NKUL.exe
echo Copiez le dossier dist\NKUL entier sur l'autre ordinateur.
echo (Les donnees de chaque poste - identite, messages - restent dans
echo  %%LOCALAPPDATA%%\NKUL : elles ne voyagent PAS avec le programme.)
pause
exit /b 0

:incomplet
echo.
echo   Cet environnement ne sait pas importer les bibliotheques de NKUL :
"%PY%" -c "import importlib.util; [print('    manque :', m) for m in ('nacl','cbor2','aiohttp','cryptography','PyQt5','qasync') if importlib.util.find_spec(m) is None]"
echo.
echo   Si NKUL tourne avec un autre Python, indiquez-le :
echo     empaquetage\build_exe.bat C:\chemin\vers\python.exe
echo   ou activez son environnement avant de lancer ce script.
goto :erreur

:sanspyinstaller
echo.
echo   Installation de PyInstaller impossible (pas d'Internet ?).
echo   Sur un poste connecte : "%PY%" -m pip install pyinstaller
goto :erreur

:erreur
echo.
echo ECHEC de la construction : lisez le message ci-dessus.
pause
exit /b 1

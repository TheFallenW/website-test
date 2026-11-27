@echo off
chcp 65001 >nul
title Messplatz
cd /d "%~dp0"

rem Python suchen: zuerst den Python-Launcher "py", dann "python"
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY python --version >nul 2>nul && set "PY=python"
if not defined PY goto nopython

%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"
if errorlevel 1 goto oldpython

echo Starte Messplatz ... (dieses Fenster offen lassen, schliessen beendet den Messplatz)
%PY% -m messplatz %*
echo.
echo Der Messplatz wurde beendet.
pause
exit /b 0

:nopython
echo.
echo Python 3 wurde nicht gefunden.
echo Bitte von https://www.python.org/downloads/ installieren und dabei
echo den Haken bei "Add python.exe to PATH" setzen. Danach diese Datei erneut starten.
pause
exit /b 1

:oldpython
echo.
echo Diese Python-Version ist zu alt. Bitte Python 3.9 oder neuer installieren.
pause
exit /b 1

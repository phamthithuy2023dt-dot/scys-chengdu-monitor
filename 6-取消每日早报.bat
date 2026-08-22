@echo off
chcp 65001 >nul
cd /d "%~dp0"
title SCYS Chengdu Meeting Monitor - Cancel Daily 9am Summary

set "PY="
where py >nul 2>&1
if %errorlevel%==0 set "PY=py -3"
if defined PY goto :found
where python >nul 2>&1
if %errorlevel%==0 set "PY=python"
if defined PY goto :found
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined PY goto :found

echo.
echo [ERROR] Python 3 not found. Install it from https://www.python.org/downloads/
echo.
pause
exit /b 1

:found
%PY% "%~dp0monitor.py" --task daily-uninstall
echo.
pause

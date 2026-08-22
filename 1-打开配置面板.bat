@echo off
chcp 65001 >nul
cd /d "%~dp0"
title SCYS Chengdu Meeting Monitor - Control Panel

set "PYW="
where pyw >nul 2>&1
if %errorlevel%==0 set "PYW=pyw"
if defined PYW goto :found
where pythonw >nul 2>&1
if %errorlevel%==0 set "PYW=pythonw"
if defined PYW goto :found
if exist "%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe" set "PYW=%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"
if defined PYW goto :found

echo.
echo [ERROR] Python 3 not found.
echo Please install Python 3 from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" during setup.
echo.
pause
exit /b 1

:found
start "" %PYW% "%~dp0gui.py"
exit /b 0

@echo off
title Swampnet
cd /d "%~dp0"
set "PY="
for %%P in ("%USERPROFILE%\miniconda3\python.exe" "%USERPROFILE%\anaconda3\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do if not defined PY if exist %%P set "PY=%%~P"
if not defined PY for /f "delims=" %%P in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
if not defined PY for /f "delims=" %%P in ('python -c "import sys;print(sys.executable)" 2^>nul') do set "PY=%%P"
if not defined PY (
  echo Swampnet needs Python 3.9 or newer. Install it from https://www.python.org/downloads/ and run this again.
  pause
  exit /b 1
)
"%PY%" -m app.server %*
if errorlevel 1 pause

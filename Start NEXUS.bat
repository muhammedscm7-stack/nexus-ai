@echo off
setlocal EnableExtensions
title NEXUS AI
cd /d "%~dp0"

set "NEXUS_PYTHON="
if exist ".env" (
  for /f "usebackq tokens=1,* delims==" %%A in (".env") do (
    if /I "%%A"=="NEXUS_PYTHON" set "NEXUS_PYTHON=%%B"
  )
)
if defined NEXUS_PYTHON set "NEXUS_PYTHON=%NEXUS_PYTHON:"=%"

set "BASE_PY="
set "BASE_MODE="
if defined NEXUS_PYTHON if exist "%NEXUS_PYTHON%" (
  set "BASE_PY=%NEXUS_PYTHON%"
  set "BASE_MODE=path"
)
if not defined BASE_MODE (
  where python >nul 2>&1
  if not errorlevel 1 (
    set "BASE_PY=python"
    set "BASE_MODE=cmd"
  )
)
if not defined BASE_MODE (
  where py >nul 2>&1
  if not errorlevel 1 (
    set "BASE_PY=py -3"
    set "BASE_MODE=cmd"
  )
)
if not defined BASE_MODE (
  echo NEXUS AI could not find Python.
  echo Install Python 3.10 or newer, or set NEXUS_PYTHON in the .env file
  echo to the full path of python.exe on this computer.
  pause
  exit /b 1
)

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
call :venv_ok
if errorlevel 1 (
  echo Setting up NEXUS AI for this computer...
  call :create_venv
  if errorlevel 1 (
    echo.
    echo NEXUS AI could not set up Python on this computer.
    echo Check NEXUS_PYTHON in the .env file, then try again.
    pause
    exit /b 1
  )
)

"%VENV_PY%" "%~dp0main.py" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
  echo.
  echo NEXUS AI stopped because of an error.
  pause
)
exit /b %CODE%

:run_base
if "%BASE_MODE%"=="path" (
  "%BASE_PY%" %*
) else (
  %BASE_PY% %*
)
exit /b %ERRORLEVEL%

:venv_ok
if not exist "%VENV_PY%" exit /b 1
"%VENV_PY%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
exit /b %ERRORLEVEL%

:create_venv
call :run_base -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
  echo That Python is older than 3.10.
  exit /b 1
)
if exist "%~dp0.venv" rmdir /s /q "%~dp0.venv"
call :run_base -m venv "%~dp0.venv"
if errorlevel 1 exit /b 1
"%VENV_PY%" -m pip install -r "%~dp0requirements.txt"
exit /b %ERRORLEVEL%

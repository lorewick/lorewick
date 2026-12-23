@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY_EXE="
set "PY_ARGS="
set "EXITCODE=0"

rem Any Python 3.12 or newer is supported (3.13, 3.14, 3.15, ...).
if defined LOREWICK_PYTHON (
  "%LOREWICK_PYTHON%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
  if !ERRORLEVEL! EQU 0 (
    set "PY_EXE=%LOREWICK_PYTHON%"
    goto :run
  )
)
if exist "%~dp0python\python.exe" (
  "%~dp0python\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
  if !ERRORLEVEL! EQU 0 (
    set "PY_EXE=%~dp0python\python.exe"
    goto :run
  )
)
rem Use the py launcher: -3 selects the newest installed Python 3.x.
rem Do not pin an older runtime first: Python 3.15's install manager returns a
rem negative exit code for a missing runtime, which legacy errorlevel checks
rem misread as success. Exact !ERRORLEVEL! EQU 0 below avoids that.
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if !ERRORLEVEL! EQU 0 (
  set "PY_EXE=py"
  set "PY_ARGS=-3"
  goto :run
)
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if !ERRORLEVEL! EQU 0 (
  set "PY_EXE=python"
  goto :run
)
python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if !ERRORLEVEL! EQU 0 (
  set "PY_EXE=python3"
  goto :run
)
python3.15 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if !ERRORLEVEL! EQU 0 (
  set "PY_EXE=python3.15"
  goto :run
)
python3.14 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if !ERRORLEVEL! EQU 0 (
  set "PY_EXE=python3.14"
  goto :run
)
python3.13 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
if !ERRORLEVEL! EQU 0 (
  set "PY_EXE=python3.13"
  goto :run
)
rem Standard python.org install folders when Python is not on PATH.
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
  if exist "%%~D\python.exe" (
    "%%~D\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
    if !ERRORLEVEL! EQU 0 (
      set "PY_EXE=%%~D\python.exe"
      goto :run
    )
  )
)
for /d %%D in ("%ProgramFiles%\Python3*") do (
  if exist "%%~D\python.exe" (
    "%%~D\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
    if !ERRORLEVEL! EQU 0 (
      set "PY_EXE=%%~D\python.exe"
      goto :run
    )
  )
)
for /d %%D in ("C:\Python3*") do (
  if exist "%%~D\python.exe" (
    "%%~D\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >nul 2>nul
    if !ERRORLEVEL! EQU 0 (
      set "PY_EXE=%%~D\python.exe"
      goto :run
    )
  )
)

echo Lorewick needs Python 3.12 or newer. 1>&2
echo Version 3.12 is the minimum: 3.13, 3.14, 3.15 and newer are all supported. 1>&2
echo Python was not found in PATH, via the "py" launcher, or in the usual install folders. 1>&2
echo Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), 1>&2
echo then run run.cmd again. 1>&2
echo If Python is installed elsewhere, set LOREWICK_PYTHON to its python.exe path, for example: 1>&2
echo   set LOREWICK_PYTHON=C:\Users\you\AppData\Local\Programs\Python\Python315\python.exe 1>&2
set "EXITCODE=1"
goto :maybe_pause

:run
"%PY_EXE%" %PY_ARGS% "%~dp0run.py" %*
set "EXITCODE=%ERRORLEVEL%"
if "%EXITCODE%"=="0" exit /b 0
echo.
echo Lorewick exited with code %EXITCODE%. 1>&2
goto :maybe_pause

:maybe_pause
if defined LOREWICK_NO_PAUSE exit /b %EXITCODE%
echo %CMDCMDLINE% | find /i "/c" >nul
if not errorlevel 1 pause
exit /b %EXITCODE%

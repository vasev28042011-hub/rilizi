@echo off
setlocal EnableExtensions

set "PYINSTALLER_CMD="

where pyinstaller >nul 2>&1
if not errorlevel 1 (
    set "PYINSTALLER_CMD=pyinstaller"
)

if not defined PYINSTALLER_CMD (
    py -m PyInstaller --version >nul 2>&1
    if not errorlevel 1 (
        set "PYINSTALLER_CMD=py -m PyInstaller"
    )
)

if not defined PYINSTALLER_CMD (
    python -m PyInstaller --version >nul 2>&1
    if not errorlevel 1 (
        set "PYINSTALLER_CMD=python -m PyInstaller"
    )
)

if not defined PYINSTALLER_CMD (
    echo PyInstaller is not installed.
    echo Install it with one of these commands:
    echo   pip install pyinstaller
    echo   py -m pip install pyinstaller
    goto :fail
)

echo Using PyInstaller: %PYINSTALLER_CMD%

call %PYINSTALLER_CMD% ^
  --noconfirm ^
  --clean ^
  --onefile ^
  --windowed ^
  --name OwnageLoader ^
  --icon=system_exe_icon.ico ^
  --optimize 2 ^
  --exclude-module matplotlib ^
  --exclude-module numpy ^
  --exclude-module pandas ^
  --exclude-module scipy ^
  --exclude-module IPython ^
  --exclude-module jupyter ^
  --exclude-module notebook ^
  --exclude-module pytest ^
  --exclude-module unittest ^
  --exclude-module test ^
  --exclude-module tkinter.test ^
  app.py

if errorlevel 1 (
    echo Build failed.
    goto :fail
)

echo.
echo Done. EXE file:
echo %cd%\dist\OwnageLoader.exe
for %%I in ("%cd%\dist\OwnageLoader.exe") do echo Size: %%~zI bytes
goto :success

:fail
echo.
pause
exit /b 1

:success
echo.
pause
exit /b 0

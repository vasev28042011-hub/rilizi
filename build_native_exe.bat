@echo off
setlocal EnableExtensions

set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" (
    echo vswhere not found.
    goto :fail
)

for /f "usebackq delims=" %%I in (`"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VS_PATH=%%I"
if not defined VS_PATH (
    echo Visual Studio Build Tools not found.
    goto :fail
)

set "VCVARS=%VS_PATH%\VC\Auxiliary\Build\vcvars64.bat"
if not exist "%VCVARS%" (
    echo vcvars64.bat not found.
    goto :fail
)

if not exist dist mkdir dist

call "%VCVARS%" >nul
if errorlevel 1 (
    echo Failed to initialize MSVC environment.
    goto :fail
)

if not exist "BootstrapMod\build\libs\OwnageBootstrap-1.0.0.jar" (
    echo Bootstrap jar not found. Build BootstrapMod first.
    goto :fail
)

rc /nologo /fo app_native.res app_native.rc
if errorlevel 1 (
    echo Failed to compile native resources.
    goto :fail
)

cl /nologo /std:c++17 /utf-8 /EHsc /DUNICODE /D_UNICODE /O1 /Ob2 /GL /GF /Gy /Gw /MT ^
  /Fe:dist\OwnageLoaderNative.exe ^
  app_native.cpp app_native.res ^
  user32.lib gdi32.lib comctl32.lib winhttp.lib bcrypt.lib crypt32.lib ^
  /link /OPT:REF /OPT:ICF /LTCG

if errorlevel 1 (
    echo Native build failed.
    goto :fail
)

echo.
echo Done. Native EXE file:
echo %cd%\dist\OwnageLoaderNative.exe
for %%I in ("%cd%\dist\OwnageLoaderNative.exe") do echo Size: %%~zI bytes
goto :success

:fail
echo.
pause
exit /b 1

:success
echo.
pause
exit /b 0

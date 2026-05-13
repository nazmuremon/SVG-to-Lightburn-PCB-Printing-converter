@echo off
cd /d "%~dp0"

echo Building standalone app exe...
python -m PyInstaller --noconfirm --clean UniversalPCBToLightBurn.spec
if errorlevel 1 goto failed

echo Building installer exe...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0build_installer.ps1"
if errorlevel 1 goto failed

echo.
echo Done.
echo Portable app: dist\UniversalPCBToLightBurn.exe
echo Installer:    dist\UniversalPCBToLightBurn_Setup.exe
pause
exit /b 0

:failed
echo.
echo Build failed.
pause
exit /b 1

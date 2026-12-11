@echo off
REM ---------------------------------------------------------------------------
REM  deploy-sepolia.bat
REM
REM  Convenience launcher for deploy-sepolia.ps1. Use this if PowerShell refuses
REM  to run the .ps1 file directly because of the execution policy: this wrapper
REM  bypasses the policy for one process only and changes nothing permanently.
REM
REM  Double-click it, or run from a Command Prompt in the project folder:
REM      deploy-sepolia.bat
REM      deploy-sepolia.bat -CheckOnly
REM      deploy-sepolia.bat -SkipTests
REM      deploy-sepolia.bat -Reset
REM
REM  No private key is ever printed by this script or the one it calls.
REM ---------------------------------------------------------------------------
setlocal
set "SCRIPT=%~dp0deploy-sepolia.ps1"

if not exist "%SCRIPT%" (
    echo [FAIL] deploy-sepolia.ps1 was not found next to this file.
    echo        Run this from the project root folder.
    exit /b 1
)

where powershell >nul 2>nul
if errorlevel 1 (
    echo [FAIL] powershell.exe was not found on your PATH.
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %*
set "CODE=%ERRORLEVEL%"

echo.
if "%CODE%"=="0" (
    echo Finished successfully.
) else (
    echo Finished with errors ^(exit code %CODE%^). Read the messages above.
)
echo.
pause
exit /b %CODE%

@echo off
REM Builds dist\MailMindAI.exe. Run from the project root:  packaging\build_exe.bat
setlocal
cd /d "%~dp0\.."
if not exist .buildvenv (
    py -3 -m venv .buildvenv || python -m venv .buildvenv || goto :error
)
call .buildvenv\Scripts\activate.bat || goto :error
python -m pip install --upgrade pip || goto :error
python -m pip install -r packaging\requirements-exe.txt || goto :error
python -m PyInstaller --noconfirm --clean packaging\mailmind.spec || goto :error
echo.
echo Built: %CD%\dist\MailMindAI.exe
exit /b 0
:error
echo Build failed.
exit /b 1

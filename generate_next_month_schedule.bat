@echo off
cd /d "%~dp0"

set PYTHON_EXE=

if exist ".venv312\Scripts\python.exe" (
    set PYTHON_EXE=%~dp0.venv312\Scripts\python.exe
) else if exist ".venv\Scripts\python.exe" (
    set PYTHON_EXE=%~dp0.venv\Scripts\python.exe
) else if exist "venv\Scripts\python.exe" (
    set PYTHON_EXE=%~dp0venv\Scripts\python.exe
) else (
    set PYTHON_EXE=python
)

echo =============================== >> auto_generate_next_month_schedule.log
echo Lancement automatique %date% %time% >> auto_generate_next_month_schedule.log

"%PYTHON_EXE%" manage.py auto_generate_next_month_schedule --no-ai >> auto_generate_next_month_schedule.log 2>&1

echo Fin %date% %time% >> auto_generate_next_month_schedule.log
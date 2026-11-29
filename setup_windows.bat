@echo off
setlocal
cd /d "%~dp0"
if not exist "manage.py" (echo Run this from the StudLeave folder that contains manage.py & pause & exit /b 1)
if not exist "venv\Scripts\activate.bat" python -m venv venv
call venv\Scripts\activate.bat
python -m pip install --upgrade pip >nul
python -m pip install -r requirements.txt || goto failed
python manage.py migrate || goto failed
python manage.py seed_demo || goto failed
python manage.py check || goto failed
echo.
echo Setup complete. Starting the portal at http://127.0.0.1:8000/
echo Admin: T031 / StudLeaveAdmin@2026    Everyone else: StudLeave@2026
python manage.py runserver
exit /b 0
:failed
echo Setup failed - read the error above.
pause
exit /b 1

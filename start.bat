@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Создаю виртуальное окружение...
  python -m venv .venv
  if errorlevel 1 goto :fail
)

".venv\Scripts\python.exe" -c "import flask, pytest" >nul 2>&1
if errorlevel 1 (
  echo Устанавливаю зависимости...
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :fail
)

".venv\Scripts\python.exe" -m flask --app wsgi init-db
if errorlevel 1 goto :fail
".venv\Scripts\python.exe" -m flask --app wsgi validate
if errorlevel 1 goto :fail

powershell -NoProfile -Command "try { if ((Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:5050/health' -TimeoutSec 2).StatusCode -eq 200) { exit 0 } } catch {}; exit 1"
if not errorlevel 1 (
  echo Сервер уже запущен: http://127.0.0.1:5050
  start "" "http://127.0.0.1:5050"
  exit /b 0
)

echo Запускаю сервер: http://127.0.0.1:5050
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 2; Start-Process 'http://127.0.0.1:5050'"
".venv\Scripts\python.exe" -m flask --app wsgi run --host 127.0.0.1 --port 5050
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
echo Не удалось запустить проект. Смотрите ошибки выше.
pause
exit /b 1

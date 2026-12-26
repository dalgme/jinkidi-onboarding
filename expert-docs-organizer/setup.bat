@echo off
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
if not exist .venv\Scripts\python.exe (
  echo Python 3.11 이상을 먼저 설치하세요: https://www.python.org/downloads/
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo 설치 중 오류가 났습니다. 위 메시지를 확인하세요.
  pause
  exit /b 1
)
if not exist config.toml copy config.example.toml config.toml >nul
echo.
echo 설치가 끝났습니다. config.toml 에 폴더 경로를 적은 뒤 run.bat 을 실행하세요.
pause

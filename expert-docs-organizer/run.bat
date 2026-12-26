@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo 먼저 setup.bat 을 실행하세요.
  pause
  exit /b 1
)
:menu
echo.
echo ===== 전문가 서류 정리 =====
echo  1. 환경 점검
echo  2. 계획 만들기   (계획서.xlsx 생성 - 파일은 건드리지 않음)
echo  3. 계획대로 실행 (결과 폴더에 저장)
echo  4. 이력 정보 추출 (이력취합.xlsx 생성)
echo  0. 끝내기
set choice=
set /p choice=번호를 입력하세요: 
if "%choice%"=="1" .venv\Scripts\python.exe -m organizer doctor
if "%choice%"=="2" .venv\Scripts\python.exe -m organizer plan
if "%choice%"=="3" .venv\Scripts\python.exe -m organizer apply
if "%choice%"=="4" .venv\Scripts\python.exe -m organizer extract
if "%choice%"=="0" exit /b 0
goto menu

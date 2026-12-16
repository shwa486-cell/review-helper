@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo 처음 실행: 설치를 진행합니다. 몇 분 걸립니다.
  python -m venv .venv || (echo 파이썬이 없습니다. python.org 에서 설치하세요 - Add to PATH 체크 & pause & exit /b)
  .venv\Scripts\python -m pip install -q -r requirements.txt
  .venv\Scripts\python -m playwright install chromium
)
.venv\Scripts\python updater.py
.venv\Scripts\python -m pip install -q -r requirements.txt
.venv\Scripts\python ntmall_review.py auto
echo.
echo 끝났습니다. 사진필요목록에 있는 상품 폴더에 사진을 넣고 다시 실행.bat 을 누르세요.
pause

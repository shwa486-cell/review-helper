@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m venv .venv || (echo 파이썬이 없습니다. https://www.python.org 에서 설치하세요 ^(Add to PATH 체크^) & pause & exit /b)
call .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
echo 설치 완료
pause

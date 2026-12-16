@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 쇼핑엔티 리뷰 - 계정 3
if not exist .venv\Scripts\python.exe (
  echo 먼저 실행.bat 을 한 번 실행해서 설치를 끝내 주세요.
  pause & exit /b
)
.venv\Scripts\python updater.py
echo 계정 3 으로 진행합니다. 처음이면 로그인 화면에서 계정 3 아이디로 로그인하세요.
.venv\Scripts\python ntmall_review.py --account 3 auto
echo.
echo 끝났습니다. 사진필요목록_계정3 에 있는 폴더에 사진을 넣고 다시 실행_계정3.bat 을 누르세요.
pause

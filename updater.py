# -*- coding: utf-8 -*-
"""GitHub 에서 최신 프로그램 파일을 받아 덮어쓴다. (config.json 과 reviews 폴더는 건드리지 않음)
저장소가 비공개이거나 인터넷이 안 되면 아무것도 바꾸지 않고 넘어간다."""
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "shwa486-cell/review-helper"
BRANCH = "main"
FILES = ["updater.py", "ntmall_review.py", "requirements.txt",
         "실행_계정2.bat", "실행_계정3.bat", "실행_계정4.bat"]
BASE = Path(__file__).resolve().parent


def main():
    changed = []
    for name in FILES:
        url = f"https://raw.githubusercontent.com/{REPO}/{BRANCH}/{urllib.parse.quote(name)}"
        try:
            with urllib.request.urlopen(url, timeout=15) as r:
                data = r.read()
        except Exception:
            print("[업데이트] 최신 파일을 받지 못해 지금 버전으로 진행합니다. (저장소가 비공개면 자동 업데이트가 안 됩니다)")
            return
        if name.endswith(".bat"):
            data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")  # 윈도우 줄바꿈
        p = BASE / name
        if not p.exists() or p.read_bytes() != data:
            p.write_bytes(data)
            changed.append(name)
            if name == "updater.py" and "--again" not in sys.argv:
                # 업데이트 프로그램 자체가 바뀌었으면 새 버전으로 다시 실행
                subprocess.call([sys.executable, str(p), "--again"])
                return
    print("[업데이트] " + (f"새 버전으로 바꿨습니다: {', '.join(changed)}" if changed else "이미 최신 버전입니다."))


if __name__ == "__main__":
    try:
        if sys.platform == "win32":
            sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    main()

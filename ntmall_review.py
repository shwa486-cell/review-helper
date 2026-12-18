# -*- coding: utf-8 -*-
"""
쇼핑엔티몰 포토상품평 자동 등록 도구

사용법:
  python ntmall_review.py login     # 브라우저를 열어 직접 로그인 (최초 1회)
  python ntmall_review.py list      # 작성 가능한 상품 목록 → reviews/ 폴더 생성
  python ntmall_review.py post      # 준비된 폴더의 사진/글로 상품평 자동 등록
  python ntmall_review.py post --dry-run   # 등록 버튼은 누르지 않고 입력까지만
  python ntmall_review.py inspect   # 화면 구조(HTML) 저장 - 문제 생길 때 사용
"""
import argparse
import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
IMG_EXT = {".jpg", ".jpeg", ".png"}

DEFAULT_CONFIG = {
    "list_url": "https://www.shoppingntmall.com/mypage/goodsgdas/list",
    "reviews_dir": "reviews",
    "done_dir": "reviews_done",
    "profile_dir": "browser_profile",
    "browser_channel": "chrome",
    "default_rating": 5,
    "min_text_length": 50,
    "max_text_length": 300,
    "max_photos": 3,
    "max_photo_mb": 10,
    "delay_seconds": [8, 15],
    "max_posts_per_run": 30,
    "write_button_text": "상품평작성",
    "modal_title_text": "상품평 작성하기",
    "submit_button_texts": ["등록하기", "등록", "작성완료", "작성하기", "저장", "확인"],
    "selectors": {
        "modal": "#goodsDetailGdasPop",
        "star": ".ipt-star .star label",
        "file_input": ".file-list input[type=file]",
        "textarea": "#goodsReview",
        "submit": "#saveReview",
        "confirm": "#commentConfirmPop .btn-area button:not(.outline-black)",
        "score": "#evalScr",
    },
    "max_pages": 30,
    "auto_text": True,
    "auto_texts": [],
}


# ----------------------------------------------------------------- 설정 / 유틸
def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update({kk: vv for kk, vv in v.items() if vv not in ("", None)})
            else:
                cfg[k] = v
    for k in ("reviews_dir", "done_dir", "profile_dir"):
        p = Path(cfg[k])
        cfg[k] = p if p.is_absolute() else BASE / p
    return cfg


def apply_account(cfg, account):
    """계정마다 로그인 정보 / 상품 폴더 / 기록 파일을 따로 쓴다. 1번 계정은 기존 이름 그대로."""
    global LOG_FILE
    account = str(account or "1")
    sfx = "" if account == "1" else f"_계정{account}"
    cfg["account"] = account
    for k in ("reviews_dir", "done_dir", "profile_dir"):
        cfg[k] = cfg[k].with_name(cfg[k].name + sfx)
    cfg["todo_path"] = BASE / f"사진필요목록{sfx}.txt"
    LOG_FILE = BASE / f"실행기록{sfx}.txt"
    return cfg


LOG_FILE = BASE / "실행기록.txt"


def log(msg):
    line = time.strftime("[%H:%M:%S] ") + msg
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def safe_name(s, n=40):
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", s).strip()
    s = re.sub(r"\s+", " ", s)
    return s[:n].strip() or "상품"


def open_browser(p, cfg, headless=False):
    kwargs = dict(
        user_data_dir=str(cfg["profile_dir"]),
        headless=headless,
        viewport={"width": 1280, "height": 900},
        locale="ko-KR",
    )
    exe = os.environ.get("NTMALL_BROWSER_PATH")
    if exe:
        kwargs["executable_path"] = exe
    elif cfg.get("browser_channel"):
        kwargs["channel"] = cfg["browser_channel"]
    try:
        ctx = p.chromium.launch_persistent_context(**kwargs)
    except Exception as e:
        if "channel" in kwargs:
            log(f"크롬 실행 실패({e.__class__.__name__}), 기본 Chromium으로 재시도합니다.")
            kwargs.pop("channel")
            ctx = p.chromium.launch_persistent_context(**kwargs)
        else:
            raise
    cookie_file = cfg["profile_dir"] / "saved_cookies.json"
    if cookie_file.exists():
        try:
            ctx.add_cookies(json.loads(cookie_file.read_text(encoding="utf-8")))
        except Exception as e:
            log(f"저장된 로그인 정보를 불러오지 못했습니다: {e.__class__.__name__}")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(15000)
    return ctx, page


def save_cookies(ctx, cfg):
    """브라우저를 닫으면 지워지는 세션 쿠키까지 파일로 저장."""
    try:
        cookies = ctx.cookies()
        (cfg["profile_dir"] / "saved_cookies.json").write_text(
            json.dumps(cookies, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def is_login_page(page):
    url = page.url.lower()
    return "login" in url or page.locator("input[type=password]:visible").count() > 0


def wait_for_login(page, cfg, minutes=5):
    log("로그인이 필요합니다. 열린 브라우저 창에서 로그인해 주세요.")
    log(f"(로그인하면 자동으로 이어서 진행합니다. 최대 {minutes}분 기다립니다)")
    end = time.time() + minutes * 60
    while time.time() < end:
        page.wait_for_timeout(2000)
        try:
            if not is_login_page(page):
                break
        except Exception:
            continue
    else:
        log("로그인을 기다리다 시간이 지났습니다. 다시 실행해 주세요.")
        sys.exit(1)
    page.wait_for_timeout(2000)
    save_cookies(page.context, cfg)
    log("로그인 확인. 상품평 목록으로 이동합니다.")
    page.goto(cfg["list_url"], wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except PWTimeout:
        pass
    if is_login_page(page):
        log("로그인 후에도 다시 로그인 화면으로 돌아왔습니다.")
        sys.exit(1)


def goto_list(page, cfg):
    page.goto(cfg["list_url"], wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except PWTimeout:
        pass
    if is_login_page(page):
        wait_for_login(page, cfg)
    # 목록이 늦게 그려지는 경우를 대비해 버튼이 보일 때까지 기다림
    try:
        page.get_by_text(re.compile(r"상품평\s*작성")).first.wait_for(state="visible", timeout=15000)
    except PWTimeout:
        log("15초 동안 '상품평작성' 버튼이 보이지 않았습니다.")


# ----------------------------------------------------------------- 목록 수집
# '상품평작성' 버튼마다, 버튼이 하나만 들어있는 가장 큰 부모 요소를 상품 카드로 본다.
COLLECT_JS = r"""
(btnText) => {
  const norm = s => (s || '').replace(/\s+/g, '');
  const want = norm(btnText);
  const ok = t => norm(t) === want;
  const isBtn = el => ok(el.innerText);
  const all = Array.from(document.querySelectorAll('a,button,span,div,input'))
    .filter(el => el.offsetParent !== null)
    .filter(el => el.tagName === 'INPUT' ? ok(el.value) : isBtn(el))
    .filter(el => !el.closest('[data-ntm-modal], .pop-wrap, [role=dialog]'));
  // 중첩된 요소 중 가장 안쪽만 사용
  const btns = all.filter(el => !all.some(o => o !== el && el.contains(o)));
  const countBtns = node => btns.filter(b => node.contains(b)).length;
  return btns.map((b, i) => {
    let card = b;
    while (card.parentElement && card.parentElement !== document.body
           && countBtns(card.parentElement) === 1) {
      card = card.parentElement;
    }
    b.setAttribute('data-ntm-idx', String(i));
    const text = card.innerText || '';
    const links = Array.from(card.querySelectorAll('a'))
      .map(a => (a.innerText || '').trim()).filter(t => t.length > 4 && norm(t) !== norm(btnText));
    const imgs = Array.from(card.querySelectorAll('img')).map(im => im.alt || '').filter(Boolean);
    const onclick = b.getAttribute('onclick') || '';
    return {idx: i, text, links, imgs, onclick};
  });
}
"""


def parse_item(raw):
    text = raw["text"]
    order = re.search(r"주문\s*번호\s*[:：]?\s*([0-9A-Za-z\-]+)", text)
    dday = re.search(r"D\s*-\s*(\d+)", text)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    skip = re.compile(r"(주문\s*번호|배송|작성기한|상품평작성|최대|적립|D-\d|^\d[\d,]*원?$)")
    name = ""
    cands = raw["links"] + raw["imgs"] + [l for l in lines if not skip.search(l)]
    if cands:
        name = max(cands, key=len)
    it = {
        "order_no": order.group(1) if order else "",
        "product": name,
        "d_day": int(dday.group(1)) if dday else None,
        "ord_seq": "",
        "photo_ok": True,
        "open_js": "",
    }
    oc = raw.get("onclick") or ""
    m = re.search(r"openCommentPop\((.*)\)", oc, re.S)
    if m:
        it["open_js"] = "openCommentPop(" + m.group(1) + ")"
        args = re.findall(r"'((?:[^'\\]|\\.)*)'", m.group(1))
        # openCommentPop(goodsCode, goodsName, photoCommentYn, imageUrl, imageT, tvYn,
        #                goodsdtinfo, ordNo, ordSeq, ...)
        if len(args) >= 9:
            it["product"] = args[1] or it["product"]
            it["photo_ok"] = args[2] != "N"
            it["order_no"] = args[7] or it["order_no"]
            it["ord_seq"] = args[8]
            if args[6]:
                it["option"] = args[6]
    return it


def scroll_all(page, cfg):
    """무한 스크롤 / '더보기' 버튼으로 전체 목록 로드."""
    last = -1
    for _ in range(60):
        n = page.get_by_text(re.compile(r"상품평\s*작성")).count()
        if n == last:
            more = page.get_by_text(re.compile(r"^\s*더\s*보기")).first
            if more.count() and more.is_visible():
                more.click()
                page.wait_for_timeout(1200)
                continue
            break
        last = n
        page.mouse.wheel(0, 20000)
        page.wait_for_timeout(1200)


def collect_page(page, cfg):
    raws = page.evaluate(COLLECT_JS, cfg["write_button_text"])
    items = []
    for r in raws:
        it = parse_item(r)
        it["idx"] = r["idx"]
        items.append(it)
    return items


FIND_BTN_JS = r"""
(key) => {
  const btns = Array.from(document.querySelectorAll('[onclick*="openCommentPop"]'));
  const b = btns.find(x => (x.getAttribute('onclick') || '').replace(/\s+/g, '').includes(key));
  if (!b) return false;
  document.querySelectorAll('[data-ntm-target]').forEach(x => x.removeAttribute('data-ntm-target'));
  b.setAttribute('data-ntm-target', '1');
  return true;
}
"""


def click_order_button(page, cfg, info):
    """저장해 둔 페이지 근처부터 찾아가며, 주문번호+주문순번이 같은 버튼을 누른다."""
    key = f"'{info['order_no']}','{info['ord_seq']}'"
    start = int(info.get("page") or 1)
    order = list(range(start, 0, -1)) + list(range(start + 1, cfg["max_pages"] + 1))
    first = True
    for n in order:
        if not first or n != 1:
            go_page(page, n)
        first = False
        if page.evaluate(FIND_BTN_JS, key):
            btn = page.locator("[data-ntm-target='1']")
            btn.scroll_into_view_if_needed()
            btn.click()
            return True
        if n > start and not page.evaluate("document.querySelectorAll('[onclick*=\"openCommentPop\"]').length"):
            break
    return False


def has_paging(page):
    return page.evaluate("typeof selectOrderList === 'function'")


def go_page(page, n):
    page.evaluate("n => selectOrderList('0', String(n))", n)
    page.wait_for_timeout(1500)


def collect_items(page, cfg, all_pages=True):
    if not all_pages or not has_paging(page):
        scroll_all(page, cfg)
        return collect_page(page, cfg)
    items, seen = [], set()
    for n in range(1, cfg["max_pages"] + 1):
        if n > 1:
            go_page(page, n)
        cur = collect_page(page, cfg)
        keys = {(i["order_no"], i["ord_seq"], i["product"]) for i in cur}
        if not cur or keys <= seen:
            break
        for it in cur:
            it["page"] = n
        seen |= keys
        items += cur
        log(f"  {n}페이지: {len(cur)}개")
    if has_paging(page):
        go_page(page, 1)
    return items


def item_key(it):
    seq = it.get("ord_seq") or ""
    head = it["order_no"] + (f"-{seq}" if seq and seq != "001" else "")
    return f"{head}_{safe_name(it['product'])}" if head else safe_name(it["product"])


# ----------------------------------------------------------------- 폴더
README_TXT = """이 폴더에 아래 파일을 넣으면 'post' 실행 시 자동 등록됩니다.

  - 사진: jpg / jpeg / png, 1~{max_photos}장, 장당 {max_mb}MB 이하 (파일 이름 순서대로 첨부)
  - review.txt: 상품평 내용 ({min_len}자 이상 {max_len}자 이하)
      첫 줄에 '별점: 4' 처럼 쓰면 별점 지정 (없으면 {rating}점)

예시 review.txt
--------------------
별점: 5
배송도 빠르고 사이즈도 딱 맞아요. 원단이 생각보다 도톰해서 겨울에 입기 좋습니다. 세탁 후에도 줄어들지 않았어요.
--------------------
"""


def write_folder(cfg, it):
    d = cfg["reviews_dir"] / item_key(it)
    d.mkdir(parents=True, exist_ok=True)
    (d / "_상품정보.json").write_text(json.dumps(it, ensure_ascii=False, indent=2), encoding="utf-8")
    guide = d / "_작성방법.txt"
    if not guide.exists():
        guide.write_text(README_TXT.format(
            max_photos=cfg["max_photos"], max_mb=cfg["max_photo_mb"],
            min_len=cfg["min_text_length"], max_len=cfg["max_text_length"],
            rating=cfg["default_rating"]), encoding="utf-8")
    return d


def read_folder(cfg, d):
    """준비 완료된 폴더면 (info, rating, text, photos) 반환, 아니면 (None, 이유)."""
    info_p = d / "_상품정보.json"
    if not info_p.exists():
        return None, "_상품정보.json 없음 (list 를 다시 실행하세요)"
    info = json.loads(info_p.read_text(encoding="utf-8"))
    photos = sorted([p for p in d.iterdir() if p.suffix.lower() in IMG_EXT])
    rv = d / "review.txt"
    if not photos and not rv.exists():
        return None, "비어 있음"
    if not photos:
        return None, "사진 없음"
    if not rv.exists():
        return None, "review.txt 없음"
    big = [p.name for p in photos if p.stat().st_size > cfg["max_photo_mb"] * 1024 * 1024]
    if big:
        return None, f"{cfg['max_photo_mb']}MB 초과 사진: {', '.join(big)}"
    raw = rv.read_text(encoding="utf-8-sig").strip()
    rating = cfg["default_rating"]
    m = re.match(r"^\s*별점\s*[:=：]?\s*([1-5])\s*\n", raw + "\n")
    if m:
        rating = int(m.group(1))
        raw = raw[m.end():].strip() if m.end() <= len(raw) else ""
    text = raw
    if len(text) < cfg["min_text_length"]:
        return None, f"글자수 부족 ({len(text)}/{cfg['min_text_length']}자)"
    if len(text) > cfg["max_text_length"]:
        return None, f"글자수 초과 ({len(text)}/{cfg['max_text_length']}자)"
    return (info, rating, text, photos[: cfg["max_photos"]]), None


# ----------------------------------------------------------------- 작성 모달
def find_modal(page, cfg):
    sel = cfg["selectors"].get("modal")
    if sel:
        m = page.locator(sel).filter(visible=True).last
        m.wait_for(state="visible")
        return m
    title = page.get_by_text(cfg["modal_title_text"], exact=False).filter(visible=True).last
    title.wait_for(state="visible")
    # 제목에서 위로 올라가며 textarea 와 file input 이 모두 들어있는 요소 = 모달
    handle = title.evaluate_handle(
        """el => { let n = el;
             while (n && !(n.querySelector('textarea') && n.querySelector('input[type=file]')))
               n = n.parentElement;
             if (n) n.setAttribute('data-ntm-modal', '1');
             return n; }""")
    if not handle or handle.json_value() is None:
        raise RuntimeError("작성 창에서 사진 첨부칸/글 입력칸을 찾지 못했습니다. inspect 결과를 확인하세요.")
    return page.locator("[data-ntm-modal='1']").last


def set_rating(page, modal, cfg, rating):
    sel = cfg["selectors"].get("star")
    if sel:
        stars = modal.locator(sel)
    else:
        stars = None
        for cand in ["[class*=star] input[type=radio]", "input[type=radio][name*=star]",
                     "input[type=radio][name*=score]", "[class*=star] button", "[class*=star] a",
                     "[class*=star] label", "[class*=star] span", "[class*=star] i",
                     "[class*=star] img", "[class*=Star]"]:
            loc = modal.locator(cand)
            if loc.count() == 5:
                stars = loc
                break
    if stars is None or stars.count() < rating:
        # 대체: '0 / 5' 위쪽 별 줄을 좌표로 클릭
        score = modal.get_by_text(re.compile(r"^\s*\d\s*/\s*5\s*$")).first
        box = score.bounding_box() if score.count() else None
        if not box:
            raise RuntimeError("별점 영역을 찾지 못했습니다. config.json 의 selectors.star 를 지정하세요.")
        # 화면상 별 5개는 점수 텍스트 바로 위, 가운데 정렬 / 대략 별 간격 20px
        y = box["y"] - 18
        cx = box["x"] + box["width"] / 2
        x = cx + (rating - 3) * 20
        page.mouse.click(x, y)
    else:
        target = stars.nth(rating - 1)
        try:
            target.click()
        except Exception:
            target.click(force=True)
    page.wait_for_timeout(300)
    ssel = cfg["selectors"].get("score")
    score = page.locator(ssel).first if ssel else modal.get_by_text(re.compile(r"^\s*\d\s*/\s*5\s*$")).first
    if score.count():
        m = re.search(r"\d", score.inner_text())
        got = int(m.group(0)) if m else 0
        if got != rating:
            raise RuntimeError(f"별점이 {rating}점이 아니라 {got}점으로 선택됨.")


def upload_photos(page, modal, cfg, photos):
    sel = cfg["selectors"].get("file_input") or "input[type=file]"
    inputs = modal.locator(sel)
    if inputs.count() == 0:
        raise RuntimeError("사진 첨부칸(input[type=file])을 찾지 못했습니다.")
    multiple = inputs.first.get_attribute("multiple") is not None
    if multiple:
        inputs.first.set_input_files([str(p) for p in photos])
    else:
        for ph in photos:
            # 사진을 넣을 때마다 새 첨부칸이 뒤에 생기는 구조 → 항상 마지막 칸 사용
            modal.locator(sel).last.set_input_files(str(ph))
            page.wait_for_timeout(1500)
    page.wait_for_timeout(1000)


def fill_text(modal, cfg, text):
    sel = cfg["selectors"].get("textarea") or "textarea"
    ta = modal.locator(sel).first
    ta.click()
    ta.fill("")
    ta.type(text, delay=5)  # keyup 이벤트로 글자수 카운터가 갱신되도록 실제 타이핑


def click_submit(page, modal, cfg):
    sel = cfg["selectors"].get("submit")
    if sel:
        modal.locator(sel).first.scroll_into_view_if_needed()
        modal.locator(sel).first.click()
        csel = cfg["selectors"].get("confirm")
        if csel:
            ok = page.locator(csel).filter(visible=True).first
            try:
                ok.wait_for(state="visible", timeout=5000)
            except PWTimeout:
                raise RuntimeError("'등록하시겠습니까?' 확인창이 뜨지 않았습니다.")
            ok.click()
        return
    btns = modal.locator("button, a, input[type=button], input[type=submit]").filter(visible=True)
    for want in cfg["submit_button_texts"]:
        for i in range(btns.count()):
            b = btns.nth(i)
            t = (b.inner_text() or b.get_attribute("value") or "").strip().replace(" ", "")
            if t == want.replace(" ", ""):
                b.scroll_into_view_if_needed()
                b.click()
                return
    raise RuntimeError("등록 버튼을 찾지 못했습니다. config.json 의 selectors.submit 을 지정하세요.")


# ----------------------------------------------------------------- 명령
def cmd_login(cfg, args):
    with sync_playwright() as p:
        ctx, page = open_browser(p, cfg)
        goto_list(page, cfg)
        save_cookies(ctx, cfg)
        n = page.get_by_text(re.compile(r"상품평\s*작성")).count()
        log(f"로그인 확인 완료. (지금 화면의 작성 가능 버튼 {n}개)")
        save_cookies(ctx, cfg)
        ctx.close()


def member_name(page):
    try:
        m = re.search(r"(\S+)님\s*,\s*맞춤", page.inner_text("body"))
        return m.group(1) if m else ""
    except Exception:
        return ""


def check_account(page, ctx, cfg, tries=0):
    """계정 번호마다 처음 로그인한 이름을 기억해 두고, 다른 아이디로 로그인돼 있으면 로그아웃시킨 뒤 다시 로그인 받는다."""
    me = member_name(page)
    if not me:
        return
    acc = cfg["account"]
    names = {}
    for f in BASE.glob("browser_profile*/로그인계정.txt"):
        a = "1" if f.parent.name == "browser_profile" else f.parent.name.split("_계정")[-1]
        names[a] = f.read_text(encoding="utf-8").strip()
    mine = names.get(acc)
    other = next((a for a, n in names.items() if a != acc and n == me), None)
    if (mine and mine != me) or (not mine and other):
        if mine:
            log(f"지금 '{me}' 님으로 로그인돼 있습니다. 계정 {acc} 은(는) '{mine}' 님 아이디입니다.")
        else:
            log(f"지금 '{me}' 님으로 로그인돼 있는데, '{me}' 님은 이미 계정 {other} 입니다.")
        if tries >= 2:
            log("계속 다른 아이디로 로그인되어 멈춥니다. 맞는 아이디로 다시 실행해 주세요.")
            sys.exit(1)
        log("로그아웃합니다. 뜨는 로그인 화면에서 계정에 맞는 아이디로 로그인하세요.")
        ctx.clear_cookies()
        f = cfg["profile_dir"] / "saved_cookies.json"
        if f.exists():
            f.unlink()
        goto_list(page, cfg)
        return check_account(page, ctx, cfg, tries + 1)
    if not mine:
        (cfg["profile_dir"] / "로그인계정.txt").write_text(me, encoding="utf-8")
        log(f"계정 {acc} = '{me}' 님으로 기억합니다.")
    else:
        log(f"계정 {acc}: '{me}' 님 로그인 확인")


def cmd_list(cfg, args):
    cfg["reviews_dir"].mkdir(exist_ok=True)
    with sync_playwright() as p:
        ctx, page = open_browser(p, cfg, headless=args.headless)
        goto_list(page, cfg)
        check_account(page, ctx, cfg)
        items = collect_items(page, cfg)
        if not items:
            out = BASE / "inspect"
            out.mkdir(exist_ok=True)
            (out / "list.html").write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(out / "list.png"), full_page=True)
            for i, fr in enumerate(page.frames[1:], 1):
                try:
                    (out / f"frame{i}.html").write_text(fr.content(), encoding="utf-8")
                except Exception:
                    pass
            log(f"현재 주소: {page.url}")
        save_cookies(ctx, cfg)
        ctx.close()
    if not items:
        log("상품을 하나도 찾지 못했습니다.")
        log("'inspect' 폴더의 list.png, list.html 을 보내 주세요.")
        return
    seen = set()
    lines = ["순번\t남은기한\t주문번호\t상품명\t폴더"]
    for i, it in enumerate(sorted(items, key=lambda x: (x["d_day"] is None, x["d_day"] or 0)), 1):
        try:
            d = write_folder(cfg, it)
        except Exception as e:
            log(f"  폴더 만들기 실패: {item_key(it)} ({e})")
            continue
        key = d.name
        dup = " (중복 이름!)" if key in seen else ""
        seen.add(key)
        dd = f"D-{it['d_day']}" if it["d_day"] is not None else "-"
        lines.append(f"{i}\t{dd}\t{it['order_no']}\t{it['product']}\t{key}{dup}")
    removed = 0
    for d in cfg["reviews_dir"].iterdir():
        if d.is_dir() and d.name not in seen:
            has = any(f.suffix.lower() in IMG_EXT or f.name == "review.txt" for f in d.iterdir())
            if not has:
                shutil.rmtree(d, ignore_errors=True)
                removed += 1
    if removed:
        log(f"지금 목록에 없는 빈 폴더 {removed}개를 정리했습니다.")
    out = BASE / "작성가능목록.tsv"
    out.write_text("\n".join(lines), encoding="utf-8-sig")
    log(f"{len(items)}개 상품 폴더를 만들었습니다: {cfg['reviews_dir']}")
    log("각 폴더에 사진과 review.txt 를 넣은 뒤 'post' 를 실행하세요.")
    write_todo(cfg)


def match_index(items, info):
    def norm(s):
        return re.sub(r"\s+", "", s or "")
    for it in items:
        if info.get("order_no") and it["order_no"] != info["order_no"]:
            continue
        if norm(it["product"]) == norm(info["product"]):
            return it["idx"]
    for it in items:  # 주문번호만 맞고 상품명이 약간 다를 때
        if info.get("order_no") and it["order_no"] == info["order_no"] \
           and norm(info["product"])[:10] in norm(it["product"]):
            return it["idx"]
    return None


# 사용자가 준 키워드(좋음, 편안함, 가성비 좋음, 배송 빠름)로 쓴 후기. 폴더마다 돌아가며 사용.
# 바꾸고 싶으면 config.json 의 "auto_texts" 에 직접 적으면 그 문장을 씁니다.
DEFAULT_AUTO_TEXTS = [
    "받아보니 전체적으로 좋아요. 사용감이 편안하고 이 가격에 이 정도면 가성비 좋은 상품이라고 생각합니다. 배송도 빨라서 만족스러웠어요.",
    "배송이 빨라서 생각보다 일찍 받았어요. 직접 써 보니 편안하고 품질도 좋습니다. 가격 대비 만족도가 높아서 가성비 좋은 상품이에요.",
    "가성비 좋은 상품 찾다가 구매했는데 만족합니다. 편안하게 잘 사용하고 있고 전반적으로 좋아요. 주문하고 배송도 빠르게 왔습니다.",
]


def fill_missing_texts(cfg):
    """사진은 넣었는데 review.txt 가 없는 폴더에 후기(별점 기본값)를 넣는다.
    이미 review.txt 가 있으면 건드리지 않는다."""
    texts = cfg.get("auto_texts") or DEFAULT_AUTO_TEXTS
    rdir = cfg["reviews_dir"]
    n = 0
    for i, d in enumerate(sorted(x for x in rdir.iterdir() if x.is_dir())):
        has_photo = any(f.suffix.lower() in IMG_EXT for f in d.iterdir())
        if has_photo and not (d / "review.txt").exists():
            text = texts[i % len(texts)]
            (d / "review.txt").write_text(f"별점: {cfg['default_rating']}\n{text}", encoding="utf-8")
            n += 1
    log(f"후기 자동 작성: 사진만 있던 폴더 {n}개에 review.txt 를 넣었습니다.")
    return n


def product_keys(info):
    """같은 상품인지 비교할 열쇠: 상품코드, 그리고 'TV쇼핑'·띄어쓰기·기호를 뺀 상품명."""
    keys = []
    m = re.search(r"openCommentPop\(\s*'([^']+)'", info.get("open_js") or "")
    if m:
        keys.append("code:" + m.group(1))
    name = re.sub(r"^\s*TV\s*쇼핑", "", info.get("product", ""))
    name = re.sub(r"[\s,./()\[\]_\-·]+", "", name).lower()
    if name:
        keys.append("name:" + name)
    return keys


def has_photo(d):
    return any(f.suffix.lower() in IMG_EXT for f in d.iterdir())


def copy_same_products(cfg):
    """같은 상품의 다른 주문 폴더 중 사진이 없는 폴더에 사진(+후기가 없으면 후기)을 복사한다.
    원본은 이 계정의 준비된 폴더, 이미 등록 끝난 폴더(reviews_done*), 다른 계정 폴더에서 찾는다.
    이미 사진이 들어 있는 폴더는 건드리지 않는다."""
    rdir = cfg["reviews_dir"]
    sources = {}

    def add_source(d):
        info_p = d / "_상품정보.json"
        if not info_p.exists() or not has_photo(d):
            return
        if (d / "review.txt").exists() and not read_folder(cfg, d)[0]:
            return  # 후기가 있는데 글자수 등이 맞지 않는 폴더는 원본으로 쓰지 않음
        for k in product_keys(json.loads(info_p.read_text(encoding="utf-8"))):
            sources.setdefault(k, d)

    for d in sorted(x for x in rdir.iterdir() if x.is_dir()):   # 이 계정 폴더가 먼저
        add_source(d)
    for top in sorted(BASE.glob("reviews*")):
        if top.is_dir() and top != rdir:
            for d in sorted(x for x in top.iterdir() if x.is_dir()):
                add_source(d)

    copied = 0
    per_src = {}
    for d in sorted(x for x in rdir.iterdir() if x.is_dir()):
        info_p = d / "_상품정보.json"
        if not info_p.exists() or has_photo(d):
            continue
        info = json.loads(info_p.read_text(encoding="utf-8"))
        src = next((sources[k] for k in product_keys(info) if k in sources), None)
        if not src or src == d:
            continue
        for f in src.iterdir():
            if f.suffix.lower() in IMG_EXT:
                shutil.copy2(f, d / f.name)
            elif f.name == "review.txt" and not (d / "review.txt").exists():
                shutil.copy2(f, d / f.name)
        copied += 1
        per_src[src] = per_src.get(src, 0) + 1
    for src, n in per_src.items():
        where = "" if src.parent == rdir else f" ({src.parent.name} 에서)"
        log(f"  {src.name}{where} → 같은 상품 {n}개 주문에 복사")
    log(f"같은 상품 복사 완료: 사진이 없던 폴더 {copied}개를 채웠습니다.")
    return copied


def write_todo(cfg):
    """사진이 아직 없는 상품을 상품별로 묶어 '사진필요목록.txt' 로 저장."""
    rdir = cfg["reviews_dir"]
    groups = {}
    for d in sorted(x for x in rdir.iterdir() if x.is_dir()):
        if any(f.suffix.lower() in IMG_EXT for f in d.iterdir()):
            continue
        info_p = d / "_상품정보.json"
        name = d.name
        if info_p.exists():
            name = json.loads(info_p.read_text(encoding="utf-8")).get("product") or name
        groups.setdefault(name, []).append(d.name)
    lines = [f"사진이 필요한 상품 {len(groups)}종 / 주문 {sum(len(v) for v in groups.values())}건",
             "각 상품의 폴더 하나에만 사진을 넣으면 같은 상품의 다른 주문에 자동 복사됩니다.", ""]
    for name, dirs in sorted(groups.items(), key=lambda x: -len(x[1])):
        lines.append(f"[{len(dirs)}건] {name}")
        lines.append(f"      사진 넣을 폴더: {dirs[0]}")
    out = cfg.get("todo_path") or BASE / "사진필요목록.txt"
    out.write_text("\n".join(lines), encoding="utf-8-sig")
    log(f"사진이 필요한 상품 {len(groups)}종을 '{out.name}' 에 정리했습니다.")


def cmd_copy(cfg, args):
    if not cfg["reviews_dir"].exists():
        log("reviews 폴더가 없습니다. 먼저 목록 만들기를 실행하세요.")
        return
    if cfg.get("auto_text", True):
        fill_missing_texts(cfg)
    copy_same_products(cfg)
    if cfg.get("auto_text", True):
        fill_missing_texts(cfg)   # 사진만 복사돼 온 폴더에 후기 넣기
    write_todo(cfg)


def cmd_post(cfg, args):
    rdir = cfg["reviews_dir"]
    if not rdir.exists():
        log("reviews 폴더가 없습니다. 먼저 'list' 를 실행하세요.")
        return
    if cfg.get("auto_text", True):
        fill_missing_texts(cfg)
    copy_same_products(cfg)
    if cfg.get("auto_text", True):
        fill_missing_texts(cfg)   # 사진만 복사돼 온 폴더에 후기 넣기
    ready, skipped = [], []
    for d in sorted(x for x in rdir.iterdir() if x.is_dir()):
        data, why = read_folder(cfg, d)
        if data:
            ready.append((d, data))
        elif why != "비어 있음":
            skipped.append((d.name, why))
    for name, why in skipped:
        log(f"건너뜀: {name} - {why}")
    limit = args.limit or cfg["max_posts_per_run"]
    ready = ready[:limit]
    log(f"등록 대상 {len(ready)}건" + (" (dry-run: 등록 버튼은 누르지 않음)" if args.dry_run else ""))
    if not ready:
        return

    cfg["done_dir"].mkdir(exist_ok=True)
    ok = fail = 0
    with sync_playwright() as p:
        ctx, page = open_browser(p, cfg, headless=args.headless)
        dialogs = []

        def on_dialog(dlg):
            dialogs.append(dlg.message)
            log(f"  알림창: {dlg.message}")
            dlg.accept()
        page.on("dialog", on_dialog)

        for n, (d, (info, rating, text, photos)) in enumerate(ready, 1):
            log(f"({n}/{len(ready)}) {info['product']} [주문 {info['order_no']}] 별점 {rating}, 사진 {len(photos)}장, {len(text)}자")
            try:
                goto_list(page, cfg)
                if info.get("order_no") and info.get("ord_seq") and has_paging(page):
                    # 실제 목록에서 그 주문의 '상품평작성' 버튼을 찾아서 직접 누름
                    if not click_order_button(page, cfg, info):
                        log("  목록에서 찾을 수 없음 (이미 작성했거나 기한 만료) → 건너뜀")
                        fail += 1
                        continue
                else:
                    items = collect_items(page, cfg)
                    idx = match_index(items, info)
                    if idx is None:
                        log("  목록에서 찾을 수 없음 (이미 작성했거나 기한 만료) → 건너뜀")
                        fail += 1
                        continue
                    btn = page.locator(f"[data-ntm-idx='{idx}']")
                    btn.scroll_into_view_if_needed()
                    btn.click()
                modal = find_modal(page, cfg)
                set_rating(page, modal, cfg, rating)
                if info.get("photo_ok", True):
                    upload_photos(page, modal, cfg, photos)
                else:
                    log("  이 상품은 사진 첨부가 안 되는 상품입니다 (일반상품평 200원). 글만 등록합니다.")
                fill_text(modal, cfg, text)
                if args.dry_run:
                    shot = BASE / f"dryrun_{n}.png"
                    page.screenshot(path=str(shot))
                    log(f"  입력 완료 (dry-run). 화면 저장: {shot.name}")
                    ok += 1
                    continue
                dialogs.clear()
                click_submit(page, modal, cfg)
                page.wait_for_timeout(3000)
                bad = [m for m in dialogs if re.search(r"(실패|오류|입력|선택|첨부해|이상)", m)
                       and not re.search(r"(완료|등록되었|적립)", m)]
                if bad:
                    raise RuntimeError("사이트 오류 메시지: " + " / ".join(bad))
                if modal.is_visible():
                    raise RuntimeError("등록 후에도 작성 창이 닫히지 않았습니다.")
                shutil.move(str(d), str(cfg["done_dir"] / d.name))
                log("  등록 완료 → reviews_done 으로 이동")
                ok += 1
            except Exception as e:
                fail += 1
                shot = BASE / f"error_{n}.png"
                try:
                    page.screenshot(path=str(shot))
                except Exception:
                    pass
                log(f"  실패: {e}  (화면: {shot.name})")
                if args.stop_on_error:
                    break
            if n < len(ready):
                wait = random.uniform(*cfg["delay_seconds"])
                log(f"  {wait:.0f}초 대기")
                time.sleep(wait)
        save_cookies(ctx, cfg)
        ctx.close()
    log(f"끝. 성공 {ok}건 / 실패·건너뜀 {fail}건")
    write_todo(cfg)


def cmd_inspect(cfg, args):
    out = BASE / "inspect"
    out.mkdir(exist_ok=True)
    with sync_playwright() as p:
        ctx, page = open_browser(p, cfg)
        goto_list(page, cfg)
        scroll_all(page, cfg)
        (out / "list.html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(out / "list.png"), full_page=True)
        items = collect_items(page, cfg)
        (out / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"목록 저장 ({len(items)}개 인식)")
        if items:
            page.locator("[data-ntm-idx='0']").click()
            page.wait_for_timeout(2500)
            (out / "modal.html").write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(out / "modal.png"))
            log("작성 창 저장")
        save_cookies(ctx, cfg)
        ctx.close()
    log(f"'{out.name}' 폴더의 파일(list.html, modal.html, png)을 개발자에게 보내 주세요.")


def make_account_bats():
    """실행_계정2~4.bat 이 없으면 만들어 둔다."""
    for n in (2, 3, 4):
        p = BASE / f"실행_계정{n}.bat"
        if p.exists():
            continue
        lines = ["@echo off", "chcp 65001 >nul", 'cd /d "%~dp0"', f"title 쇼핑엔티 리뷰 - 계정 {n}",
                 "if not exist .venv\\Scripts\\python.exe (",
                 "  echo 먼저 실행.bat 을 한 번 실행해서 설치를 끝내 주세요.", "  pause & exit /b", ")",
                 ".venv\\Scripts\\python updater.py",
                 f"echo 계정 {n} 으로 진행합니다. 처음이면 로그인 화면에서 계정 {n} 아이디로 로그인하세요.",
                 f".venv\\Scripts\\python ntmall_review.py --account {n} auto", "echo.",
                 f"echo 끝났습니다. 사진필요목록_계정{n} 에 있는 폴더에 사진을 넣고 다시 실행_계정{n}.bat 을 누르세요.",
                 "pause"]
        p.write_bytes(("\r\n".join(lines) + "\r\n").encode("utf-8"))


def cmd_auto(cfg, args):
    """실행.bat: 목록 갱신 → 후기 작성 → 같은 상품 복사 → 준비된 것 전부 등록 → 사진필요목록 열기"""
    make_account_bats()
    log("1/3 작성 가능한 상품 목록 갱신")
    cmd_list(cfg, argparse.Namespace(headless=False))
    log("2/3 후기 작성 · 같은 상품 복사 · 등록")
    post_args = argparse.Namespace(dry_run=False, limit=100000, headless=False, stop_on_error=False)

    def photo_folders():
        return {d.name for d in cfg["reviews_dir"].iterdir() if d.is_dir() and has_photo(d)}

    for rnd in range(1, 6):
        before = photo_folders()
        cmd_post(cfg, post_args)
        # 등록하는 동안 사용자가 새로 사진을 넣은 폴더가 있으면 한 번 더
        new = photo_folders() - before
        if not new:
            break
        log(f"등록하는 동안 사진이 새로 들어온 폴더 {len(new)}개가 있어 이어서 등록합니다.")
    log("3/3 사진이 필요한 상품 목록 열기")
    todo = cfg.get("todo_path") or BASE / "사진필요목록.txt"
    if todo.exists() and sys.platform == "win32":
        os.startfile(str(todo))
        os.startfile(str(cfg["reviews_dir"]))


def main():
    ap = argparse.ArgumentParser(description="쇼핑엔티몰 포토상품평 자동 등록")
    ap.add_argument("--account", default="1", help="계정 번호 (1~4)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="브라우저 열어서 로그인 (최초 1회)")
    s = sub.add_parser("list", help="작성 가능한 상품 폴더 만들기")
    s.add_argument("--headless", action="store_true")
    s = sub.add_parser("post", help="준비된 상품평 자동 등록")
    s.add_argument("--dry-run", action="store_true", help="등록 버튼은 누르지 않음")
    s.add_argument("--limit", type=int, default=0, help="이번에 등록할 최대 건수")
    s.add_argument("--headless", action="store_true")
    s.add_argument("--stop-on-error", action="store_true")
    sub.add_parser("inspect", help="화면 구조 저장 (문제 해결용)")
    sub.add_parser("copy", help="같은 상품의 다른 주문 폴더로 사진/후기 복사")
    sub.add_parser("auto", help="전부 자동 (실행.bat)")
    args = ap.parse_args()
    cfg = apply_account(load_config(), args.account)
    LOG_FILE.write_text("", encoding="utf-8")
    log(f"실행: {args.cmd} / 계정 {cfg['account']} / 프로그램 위치: {BASE}")
    log(f"상품 폴더 위치: {cfg['reviews_dir']}")
    try:
        {"login": cmd_login, "list": cmd_list, "post": cmd_post, "inspect": cmd_inspect, "copy": cmd_copy, "auto": cmd_auto}[args.cmd](cfg, args)
    except SystemExit:
        raise
    except BaseException:
        import traceback
        log("오류로 멈췄습니다:\n" + traceback.format_exc())
        log("'실행기록.txt' 파일을 보내 주세요.")
        sys.exit(1)


if __name__ == "__main__":
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    main()

"""줍쥐 스레드 자동 게시 (2026-12-15 대표 지시: 하루 4~8개, 매일 다른 시각)

  s1~s8   site/data/threads/<날짜>-s<N>.json 을 파일 안 "time"(한국시간 HH:MM)에 게시 (파일 없으면 건너뜀)
          {"time": "HH:MM", "text": "본문", "productId": "선택", "linkDelay": 30~60 (선택, 분)}
          time 이 없으면 예전 고정 시각(SLOTS)을 쓴다. 번호가 클수록 늦은 시각이어야 한다.
  due     안전장치: 시각이 DUE_GRACE 분 넘게 지났는데 아직 안 올라간 오늘 글을 올린다.
          productId 가 있으면 본문을 먼저 올리고 linkDelay 분 뒤에(기본 30~60분 무작위)
          셀프 댓글로 대가성 문구 + 쿠팡파트너스 링크를 단다.
          문구 파일이 없으면 아무것도 올리지 않는다 (자동으로 상품을 고르지 않음).
  custom  직접 쓴 글 1개 (TEXT, 선택: REPLY)

환경변수: THREADS_TOKEN, THREADS_USER_ID, MODE(s1~s7|custom), DRY_RUN=1, TEXT, REPLY
"""
import json
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "site" / "data"
OUT = DATA / "threads"
API = "https://graph.threads.net"
# 한국시간 게시 시각 (주제 성격: s1 출근길 / s2 오전 / s3 점심 / s4 오후 / s5 퇴근길 / s6 저녁 / s7 밤)
SLOTS = {"s1": "08:37", "s2": "10:53", "s3": "12:41", "s4": "15:17", "s5": "18:23", "s6": "20:47", "s7": "22:39", "s8": "23:31"}
FILE_WAIT_UNTIL = "09:30"  # day 작업이 문구 파일을 기다리는 한계 (한국시간)
DUE_GRACE = 20  # due 모드는 예정 시각보다 이만큼 지난 글만 (정시 게시는 day 작업 몫)
LATE_MIN = 150  # 예약 실행이 이만큼 늦으면 몰아서 올리지 않고 건너뜀
DISCLOSURE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."



def call(method, path, params):
    data = urllib.parse.urlencode(params).encode()
    url = f"{API}{path}"
    if method == "GET":
        req = urllib.request.Request(f"{url}?{data.decode()}")
    else:
        req = urllib.request.Request(url, data=data, method="POST")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"Threads API 오류 {e.code} {path}: {e.read().decode('utf-8', 'replace')}")


def won(n):
    return f"{n:,}원"


def save_log(log, msg):
    """게시 기록을 바로 저장·push (링크 댓글을 기다리는 동안 due 가 같은 글을 또 올리지 않게)."""
    log_path = OUT / "posted.json"
    OUT.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    for cmd in (["git", "config", "user.name", "joopjwi-bot"],
                ["git", "config", "user.email", "actions@users.noreply.github.com"],
                ["git", "add", str(log_path)], ["git", "commit", "-q", "-m", msg]):
        subprocess.run(cmd, cwd=ROOT)
    for _ in range(3):
        if subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=ROOT).returncode == 0 and \
                subprocess.run(["git", "push", "-q"], cwd=ROOT).returncode == 0:
            return
        time.sleep(5)


def recent_texts(token, hours=20):
    """최근에 올린 내 글 본문 (같은 글 두 번 올리기 방지)."""
    r = call("GET", "/v1.0/me/threads", {"fields": "id,text,timestamp", "limit": 25, "access_token": token})
    cut = datetime.now(timezone.utc) - timedelta(hours=hours)
    out = {}
    for x in r.get("data", []):
        ts = datetime.strptime(x["timestamp"], "%Y-%m-%dT%H:%M:%S%z")
        if ts >= cut and x.get("text"):
            out.setdefault(x["text"].strip(), []).append((ts, x["id"]))
    return out


def dedupe(token, dry):
    """오늘 같은 본문이 2개 이상이면 먼저 올린 것만 남기고 나머지를 지운다."""
    for text, items in recent_texts(token).items():
        items.sort()
        for ts, pid in items[1:]:
            print(f"중복 글 삭제: {pid} ({ts:%H:%M}) {text[:20]}...")
            if not dry:
                req = urllib.request.Request(f"{API}/v1.0/{pid}?access_token={urllib.parse.quote(token)}",
                                             method="DELETE")
                try:
                    print(json.loads(urllib.request.urlopen(req, timeout=30).read()))
                except urllib.error.HTTPError as e:
                    print("삭제 실패:", e.code, e.read().decode("utf-8", "replace"))


def publish(uid, token, params):
    c = call("POST", f"/v1.0/{uid}/threads", {**params, "access_token": token})
    cid = c["id"]
    for _ in range(10):  # 컨테이너 준비 대기
        time.sleep(3)
        st = call("GET", f"/v1.0/{cid}", {"fields": "status,error_message", "access_token": token})
        if st.get("status") in ("FINISHED", None):
            break
        if st.get("status") == "ERROR":
            raise SystemExit(f"컨테이너 오류: {st}")
    return call("POST", f"/v1.0/{uid}/threads_publish", {"creation_id": cid, "access_token": token})["id"]


def main():
    token = os.environ["THREADS_TOKEN"].strip()
    uid = os.environ["THREADS_USER_ID"].strip()
    dry = os.environ.get("DRY_RUN") == "1"
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    mode = os.environ["MODE"]
    if mode == "due":
        return run_due(token, uid, dry, now, today)
    if mode == "dedupe":
        return dedupe(token, dry)
    target = plan_time(today, mode, pull=not dry)  # 이 시각(한국시간)까지 기다렸다가 게시
    if target and not dry:
        h, m = map(int, target.split(":"))
        wait = (now.replace(hour=h, minute=m, second=0) - now).total_seconds()
        if wait < -LATE_MIN * 60:
            print(f"{target}보다 {int(-wait // 60)}분 늦어서 건너뜀")
            return
        if wait > 0:
            print(f"{target}까지 {int(wait // 60)}분 대기")
            time.sleep(wait)
            now = datetime.now(KST)
    post_one(token, uid, dry, today, mode)


def plan_time(today, mode, pull=False):
    """문구 파일의 time, 없으면 예전 고정 시각. 아직 파일이 없으면 한 번 pull 해본다."""
    if mode not in SLOTS:
        return None
    f = OUT / f"{today}-{mode}.json"
    # 문구는 07시대 예약 작업이 올리므로, 파일이 없으면 FILE_WAIT_UNTIL 까지 5분마다 pull 하며 기다린다
    while pull and not f.exists():
        subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=ROOT)
        if f.exists() or datetime.now(KST).strftime("%H:%M") >= FILE_WAIT_UNTIL:
            break
        print(f"{f.name} 아직 없음 - 5분 뒤 다시 확인")
        time.sleep(300)
    if f.exists():
        try:
            t = str(json.loads(f.read_text(encoding="utf-8")).get("time") or "").strip()
            datetime.strptime(t, "%H:%M")
            return t
        except (ValueError, json.JSONDecodeError):
            pass
    return SLOTS[mode]


def run_due(token, uid, dry, now, today):
    subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=ROOT)
    log_path = OUT / "posted.json"
    for mode in SLOTS:
        if not (OUT / f"{today}-{mode}.json").exists():
            continue
        log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
        if f"{today}-{mode}" in log:
            continue
        h, m = map(int, plan_time(today, mode).split(":"))
        late = (datetime.now(KST) - now.replace(hour=h, minute=m, second=0)).total_seconds() / 60
        if DUE_GRACE <= late <= LATE_MIN:
            print(f"{mode} 예정보다 {int(late)}분 늦음 → 지금 게시")
            post_one(token, uid, dry, today, mode)


def post_one(token, uid, dry, today, mode):
    now = datetime.now(KST)
    if not dry:  # 그사이 올라온 AI 문구·게시 기록 반영 (중복 게시 방지)
        subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=ROOT)

    me = call("GET", "/v1.0/me", {"fields": "id,username", "access_token": token})
    print(f"토큰 정상: @{me.get('username')}  모드: {mode}")

    log_path = OUT / "posted.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    key = f"{today}-{mode}" if mode != "custom" else f"{today}-custom-{now:%H%M}"
    if key in log and not dry:
        print(f"{key} 이미 게시함: {log[key]}")
        return

    product, delay = None, 0
    if mode == "custom":
        text = os.environ["TEXT"].strip()
        reply = os.environ.get("REPLY", "").strip()
    else:
        plan_path = OUT / f"{today}-{mode}.json"
        if not plan_path.exists():
            print(f"{plan_path.name} 없음 - 건너뜀")
            return
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        text, reply = plan["text"].strip(), ""
        pid = str(plan.get("productId") or "").strip()
        if pid:
            deals = json.loads((DATA / "deals" / "latest.json").read_text(encoding="utf-8"))
            pool = {p["id"]: p for k in ("drops", "lows", "allDrops", "allLows")
                    if isinstance(deals.get(k), list) for p in deals[k] if isinstance(p, dict)}
            product = pool.get(pid) if deals.get("date") == today else None
            if not product:
                print(f"상품 {pid} 을 오늘 데이터에서 못 찾아서 링크 없이 본문만 올림")
            else:
                reply = (f"{DISCLOSURE}\n\n👉 {product['name']}\n{won(product['price'])} "
                         f"({deals['checkedAt'][11:]} 기준, 가격은 바뀔 수 있어요)\n{product['url']}")
                delay = int(plan.get("linkDelay") or random.randint(30, 60))
                delay = max(30, min(60, delay))

    print("── 본문 ──\n" + text)
    if reply:
        print("── 셀프 댓글 ──\n" + reply)
    if len(text) > 500 or len(reply) > 500:
        raise SystemExit("500자 초과")
    if dry:
        print("DRY RUN: 게시하지 않음")
        return

    if text.strip() in recent_texts(token):
        print("같은 본문이 이미 올라가 있어 건너뜀 (중복 방지)")
        return
    post_id = publish(uid, token, {"media_type": "TEXT", "text": text})
    print("본문 게시:", post_id)
    log[key] = {"post": post_id, "reply": None, "permalink": None,
                "productId": product["id"] if product else None, "name": product["name"] if product else None,
                "replyPending": bool(reply)}
    save_log(log, f"줍쥐 스레드 게시 {today} {mode} (본문)")
    reply_id = None
    if reply:
        wait = delay * 60 if product else 5
        if product:
            print(f"링크 댓글은 {delay}분 뒤에")
        time.sleep(wait)
        reply_id = publish(uid, token, {"media_type": "TEXT", "text": reply, "reply_to_id": post_id})
        print("댓글 게시:", reply_id)
    link = call("GET", f"/v1.0/{post_id}", {"fields": "permalink", "access_token": token}).get("permalink")
    subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], cwd=ROOT)
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    log[key] = {"post": post_id, "reply": reply_id, "permalink": link,
                "productId": product["id"] if product else None, "name": product["name"] if product else None}
    OUT.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print("완료:", link)


if __name__ == "__main__":
    sys.exit(main())

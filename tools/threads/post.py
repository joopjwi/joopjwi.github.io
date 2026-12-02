"""줍쥐 스레드 자동 게시 (하루 2개)

  am  오전: 어제보다 가격이 확 떨어진 템 1개
  pm  오후: 최근 5일 중 최저가 템 1개
  talk1/talk2  링크 없는 일상 글 (site/data/threads/<날짜>-talk1.txt, 없으면 건너뜀)
  custom  직접 쓴 글 1개 (TEXT, 선택: REPLY)

상품은 특가 단톡용 데이터(site/data/deals/latest.json, deals.py가 매일 아침 생성)에서
식품·생활용품·겨울템·주방·전자기기 위주로 고르고, 유아·반려동물 같은 좁은 타깃 템과
최근 5일 안에 올린 상품은 뺀다.

글 문구: site/data/threads/<날짜>-<am|pm>.json ({"productId", "text"}, 매일 아침 AI가 작성)이
있으면 그 상품·글로, 없으면 규칙으로 고른 상품 + 기본 스레드 말투 문구.
본문에 글, 셀프 댓글에 대가성 문구 + 쿠팡파트너스 링크.

환경변수: THREADS_TOKEN, THREADS_USER_ID, MODE(am|pm|custom), DRY_RUN=1, TEXT, REPLY
"""
import json
import os
import re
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
DISCLOSURE = "이 포스팅은 쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다."

GROUP_BONUS = {"겨울템": 10, "전자기기": 10, "생활용품": 8, "주방·살림": 8, "식품": 5}
NICHE_RE = re.compile(r"턱받이|유아|아기|베이비|어린이|키즈|신생아|기저귀|젖병|반려|강아지|고양이|펫|애견|애묘|미용가위")
REPEAT_DAYS = 5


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


def recent_ids(log, today):
    cut = (datetime.fromisoformat(today) - timedelta(days=REPEAT_DAYS)).strftime("%Y-%m-%d")
    return {v.get("productId") for k, v in log.items() if k[:10] >= cut and v.get("productId")}


def ok(p, used):
    return p["group"] in GROUP_BONUS and not NICHE_RE.search(p["name"]) and p["id"] not in used


def pick_drop(deals, used):
    c = [p for p in deals.get("drops", []) if ok(p, used)]
    return max(c, key=lambda p: p["dropPct"] + GROUP_BONUS[p["group"]], default=None)


def pick_low(deals, used):
    c = [p for p in deals.get("lows", []) if ok(p, used)]

    def score(p):
        top = max(p["days"].values())
        gap = (top - p["price"]) / top * 100 if top else 0
        return (len(p["days"]) >= 5, gap + GROUP_BONUS[p["group"]])
    return max(c, key=score, default=None)


def text_drop(p, seed):
    n, a, b, pct = p["name"], won(p["prev"]), won(p["price"]), p["dropPct"]
    v = [
        f"{n} 어제 {a}이었는데 오늘 {b} 됨..\n하루 만에 {pct}% 떨어짐\n필요한 사람 빨리 줍줍해 (링크 댓글)",
        f"아니 {n} 어제보다 {pct}% 내려감ㅋㅋ\n{a} → {b}\n이런 건 오래 안 가니까 필요하면 지금 담아둬 (링크 댓글)",
        f"오늘 쿠팡 가격 체크하다가 발견\n{n}\n어제 {a} → 오늘 {b} ({pct}%↓)\n쟁여둘 사람 ㄱㄱ (링크 댓글)",
    ]
    return v[seed % len(v)]


def text_low(p, seed):
    n, b, days = p["name"], won(p["price"]), len(p["days"])
    top = max(p["days"].values())
    before = f"며칠 전엔 {won(top)}이었음\n" if top > p["price"] else ""
    v = [
        f"{n} 지금 최근 {days}일 중에 제일 쌈\n오늘 {b}\n{before}살 거면 오늘이 타이밍임 (링크 댓글)",
        f"매일 가격 기록해보니까 {n} 오늘이 {days}일 중 최저가더라\n{b}\n{before}필요했던 사람 지금 사 (링크 댓글)",
        f"가격 {days}일째 지켜보는 중인데 {n} 오늘 최저 찍음\n{b}\n{before}떨어졌을 때 줍줍해 (링크 댓글)",
    ]
    return v[seed % len(v)]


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
    mode = os.environ.get("MODE") or ("am" if now.hour < 14 else "pm")
    target = os.environ.get("TARGET")  # "HH:MM" 한국시간까지 기다렸다가 게시
    if target and not dry:
        h, m = map(int, target.split(":"))
        wait = (now.replace(hour=h, minute=m, second=0) - now).total_seconds()
        if wait > 0:
            print(f"{target}까지 {int(wait // 60)}분 대기")
            time.sleep(wait)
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

    product = None
    if mode == "custom":
        text = os.environ["TEXT"].strip()
        reply = os.environ.get("REPLY", "").strip()
    elif mode.startswith("talk"):
        f = OUT / f"{today}-{mode}.txt"
        if not f.exists():
            print(f"{f.name} 없음 - 건너뜀")
            return
        text, reply = f.read_text(encoding="utf-8").strip(), ""
    else:
        deals = json.loads((DATA / "deals" / "latest.json").read_text(encoding="utf-8"))
        if deals.get("date") != today:
            raise SystemExit(f"오늘 특가 데이터가 아직 없음 (latest = {deals.get('date')})")
        used = recent_ids(log, today)
        plan_path = OUT / f"{today}-{mode}.json"
        plan = json.loads(plan_path.read_text(encoding="utf-8")) if plan_path.exists() else None
        pool = {p["id"]: p for p in deals.get("drops", []) + deals.get("lows", [])}
        if plan and str(plan.get("productId")) in pool and str(plan["productId"]) not in used:
            product, text = pool[str(plan["productId"])], plan["text"].strip()
            print("AI 문구 사용")
        else:
            if plan:
                print("AI 계획의 상품을 못 찾거나 최근에 올린 상품이라 기본 규칙 사용")
            product = (pick_drop if mode == "am" else pick_low)(deals, used)
            if not product:
                print("조건에 맞는 상품이 없어 오늘은 건너뜀")
                return
            seed = int(today.replace("-", ""))
            text = text_drop(product, seed) if mode == "am" else text_low(product, seed)
        reply = (f"{DISCLOSURE}\n\n👉 {product['name']}\n{won(product['price'])} "
                 f"({deals['checkedAt'][11:]} 기준, 가격은 바뀔 수 있어요)\n{product['url']}")

    print("── 본문 ──\n" + text)
    if reply:
        print("── 셀프 댓글 ──\n" + reply)
    if len(text) > 500 or len(reply) > 500:
        raise SystemExit("500자 초과")
    if dry:
        print("DRY RUN: 게시하지 않음")
        return

    post_id = publish(uid, token, {"media_type": "TEXT", "text": text})
    print("본문 게시:", post_id)
    reply_id = None
    if reply:
        time.sleep(5)
        reply_id = publish(uid, token, {"media_type": "TEXT", "text": reply, "reply_to_id": post_id})
        print("댓글 게시:", reply_id)
    link = call("GET", f"/v1.0/{post_id}", {"fields": "permalink", "access_token": token}).get("permalink")
    log[key] = {"post": post_id, "reply": reply_id, "permalink": link,
                "productId": product["id"] if product else None, "name": product["name"] if product else None}
    OUT.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print("완료:", link)


if __name__ == "__main__":
    sys.exit(main())

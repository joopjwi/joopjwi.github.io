"""줍쥐 스레드 자동 게시: 오늘의 1번 셀렉(데일리 픽)을 스레드 말투로 올리고,
내 글에 쿠팡파트너스 링크 + 대가성 문구를 셀프 댓글로 단다.

글 문구 우선순위
  1) site/data/threads/<날짜>.txt  (AI/사람이 쓴 스레드 말투 글, 있으면 그대로 사용)
  2) 없으면 픽 데이터로 만든 기본 스레드 말투 글

환경변수: THREADS_TOKEN, THREADS_USER_ID, (선택) THREADS_APP_SECRET, DRY_RUN=1
"""
import json
import os
import sys
import time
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
        body = e.read().decode("utf-8", "replace")
        raise SystemExit(f"Threads API 오류 {e.code} {path}: {body}")


def won(n):
    return f"{n:,}원"


def default_text(pk, live):
    """픽 데이터로 만드는 기본 스레드 말투 글 (확인된 사실만)."""
    name = pk["name"]
    price = live.get("price", pk["price"])
    drop = live.get("dropPct")
    prev = live.get("prevPrice")
    lines = []
    if drop and prev:
        lines.append(f"{name} 원래 {won(prev)}이었는데 오늘 {won(price)} 뜸..")
        lines.append(f"{drop}% 내린 가격임")
    else:
        lines.append(f"{name} 오늘 {won(price)}임..")
    if live.get("catRank") or pk.get("sub"):
        rank = live.get("catRank")
        if rank:
            lines.append(f"쿠팡 {pk['sub']} 베스트 {rank}위짜리")
    lines.append("필요한 사람 빨리 줍줍해 (링크 댓글)")
    return "\n".join(lines)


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
    r = call("POST", f"/v1.0/{uid}/threads_publish", {"creation_id": cid, "access_token": token})
    return r["id"]


def main():
    token = os.environ["THREADS_TOKEN"].strip()
    uid = os.environ["THREADS_USER_ID"].strip()
    dry = os.environ.get("DRY_RUN") == "1"
    today = os.environ.get("PICK_DATE") or datetime.now(KST).strftime("%Y-%m-%d")

    me = call("GET", "/v1.0/me", {"fields": "id,username", "access_token": token})
    print(f"토큰 정상: @{me.get('username')} (id {me['id']})")

    pk_path = DATA / "picks" / f"{today}.json"
    if not pk_path.exists():
        raise SystemExit(f"오늘 픽이 없음: {pk_path}")
    pk = json.loads(pk_path.read_text(encoding="utf-8"))
    products = json.loads((DATA / "products.json").read_text(encoding="utf-8"))["products"]
    live = next((p for p in products if p["id"] == pk["id"]), {})

    log_path = OUT / "posted.json"
    log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
    if today in log and not dry:
        print(f"{today}는 이미 게시함: {log[today]}")
        return

    custom = OUT / f"{today}.txt"
    text = custom.read_text(encoding="utf-8").strip() if custom.exists() else default_text(pk, live)
    url = live.get("url") or pk["url"]
    reply = f"{DISCLOSURE}\n\n👉 {pk['name']} {won(live.get('price', pk['price']))}\n{url}"

    print("── 본문 ──\n" + text + f"\n({len(text)}자, 출처: {'직접 작성' if custom.exists() else '기본 문구'})")
    print("── 셀프 댓글 ──\n" + reply)
    if len(text) > 500 or len(reply) > 500:
        raise SystemExit("500자 초과")
    if dry:
        print("DRY RUN: 게시하지 않음")
        return

    post_id = publish(uid, token, {"media_type": "TEXT", "text": text})
    print("본문 게시:", post_id)
    time.sleep(5)
    reply_id = publish(uid, token, {"media_type": "TEXT", "text": reply, "reply_to_id": post_id})
    print("댓글 게시:", reply_id)

    link = call("GET", f"/v1.0/{post_id}", {"fields": "permalink", "access_token": token}).get("permalink")
    log[today] = {"post": post_id, "reply": reply_id, "permalink": link, "productId": pk["id"]}
    OUT.mkdir(parents=True, exist_ok=True)
    log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    print("완료:", link)


if __name__ == "__main__":
    sys.exit(main())

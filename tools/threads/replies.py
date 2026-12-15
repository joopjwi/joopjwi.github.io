"""줍쥐 스레드 댓글 답글

  fetch  최근 3일 내 내 글에 달린 새 댓글을 site/data/threads/inbox.json 으로 저장
         (공개 저장소라 작성자 아이디는 저장하지 않음)
  send   site/data/threads/answers.json [{"id": 댓글id, "text": 답글}] 을 게시하고 replied.json 에 기록

환경변수: THREADS_TOKEN, THREADS_USER_ID, ACTION(fetch|send)
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(__file__))
import post as P  # noqa: E402

OUT = P.OUT
DAYS = 3


def load(name, default):
    f = OUT / name
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else default


def save(name, obj):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def conversations(token, me):
    """최근 글마다 (글 id, 댓글 전체, 내가 이미 답글을 단 댓글 id) — 대표가 앱에서 직접 단 답글도 포함"""
    cut = (datetime.now(P.KST) - timedelta(days=DAYS)).strftime("%Y-%m-%d")
    for key, v in load("posted.json", {}).items():
        if key[:10] < cut or not v.get("post") or v.get("deleted"):
            continue
        items, params = [], {"fields": "id,text,username,timestamp,replied_to", "reverse": "false",
                             "limit": "100", "access_token": token}
        while True:  # 댓글이 많으면 다음 페이지까지 모두 읽기
            r = P.call("GET", f"/v1.0/{v['post']}/conversation", params)
            items += r.get("data", [])
            after = r.get("paging", {}).get("cursors", {}).get("after")
            if not r.get("data") or not after or after == params.get("after"):
                break
            params = {**params, "after": after}
        mine = {(x.get("replied_to") or {}).get("id") for x in items if x.get("username") == me}
        yield v["post"], items, mine


def fetch(token, me):
    replied = load("replied.json", {})
    inbox, skipped = [], 0
    for post_id, items, mine in conversations(token, me):
        post = P.call("GET", f"/v1.0/{post_id}", {"fields": "text", "access_token": token})
        for x in items:
            if x.get("username") == me or not x.get("text"):
                continue
            if x["id"] in replied or x["id"] in mine:
                skipped += 1
                continue
            inbox.append({"id": x["id"], "text": x["text"], "post": post.get("text", ""),
                          "isOurLinkReply": False, "timestamp": x.get("timestamp")})
    save("inbox.json", inbox)
    print(f"새 댓글 {len(inbox)}개, 이미 답한 댓글 {skipped}개 제외")


def send(token, uid, me):
    answers = load("answers.json", [])
    replied = load("replied.json", {})
    # 답글을 쓰는 사이 대표가 직접 답했을 수 있어 게시 직전에 다시 확인
    mine = set().union(*(m for _, _, m in conversations(token, me))) if answers else set()
    for a in answers:
        if a["id"] in replied or not a.get("text", "").strip():
            continue
        if a["id"] in mine:
            print("이미 직접 답한 댓글이라 건너뜀:", a["id"])
            continue
        rid = P.publish(uid, token, {"media_type": "TEXT", "text": a["text"].strip(), "reply_to_id": a["id"]})
        replied[a["id"]] = {"reply": rid, "at": datetime.now(P.KST).strftime("%Y-%m-%d %H:%M")}
        print("답글:", a["id"], "->", rid)
        time.sleep(8)
    save("replied.json", replied)
    save("answers.json", [])
    inbox = [x for x in load("inbox.json", []) if x["id"] not in replied and x["id"] not in mine]
    save("inbox.json", inbox)


def main():
    token = os.environ["THREADS_TOKEN"].strip()
    uid = os.environ["THREADS_USER_ID"].strip()
    me = P.call("GET", "/v1.0/me", {"fields": "username", "access_token": token})["username"]
    (fetch(token, me) if os.environ.get("ACTION") == "fetch" else send(token, uid, me))


if __name__ == "__main__":
    main()

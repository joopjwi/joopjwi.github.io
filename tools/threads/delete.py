"""줍쥐 스레드 글 전체 삭제 (대표 지시 2026-12-12)

내 계정의 글(me/threads)과 내가 단 답글(me/replies)을 모두 지운다.
스레드 API 삭제 한도(24시간)에 걸리면 멈추고, 남은 개수를 알려 준다 → 다음 날 다시 실행.
지운 글은 posted.json 에 "deleted": true 로 표시해서 댓글 답글 작업이 건드리지 않게 한다.

환경변수: THREADS_TOKEN, THREADS_USER_ID, DRY_RUN=1 이면 개수만 센다
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
import post as P  # noqa: E402


def list_all(path, token):
    out, url = [], f"{P.API}/v1.0/{path}?" + urllib.parse.urlencode(
        {"fields": "id,timestamp,text", "limit": 100, "access_token": token})
    while url:
        r = json.loads(urllib.request.urlopen(url, timeout=30).read())
        out += r.get("data", [])
        url = r.get("paging", {}).get("next")
    return out


def delete(mid, token):
    req = urllib.request.Request(f"{P.API}/v1.0/{mid}?access_token={urllib.parse.quote(token)}", method="DELETE")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read()), None
    except urllib.error.HTTPError as e:
        return None, f"{e.code} {e.read().decode('utf-8', 'replace')[:300]}"


def main():
    token = os.environ["THREADS_TOKEN"].strip()
    dry = os.environ.get("DRY_RUN") == "1"
    posts = list_all("me/threads", token)
    replies = list_all("me/replies", token)
    print(f"글 {len(posts)}개, 내 답글 {len(replies)}개")
    for x in posts[:5]:
        print(" -", x.get("timestamp"), (x.get("text") or "")[:30].replace("\n", " "))
    if dry:
        print("DRY RUN: 삭제하지 않음")
        return

    done, streak = set(), 0
    for x in posts + replies:  # 본문 먼저, 그다음 답글
        if x["id"] in done:
            continue
        ok, err = delete(x["id"], token)
        if ok is not None or "exist" in err.lower():  # 본문과 함께 이미 사라진 답글 포함
            done.add(x["id"])
            streak = 0
        else:
            streak += 1
            print("실패:", x["id"], err)
            if streak >= 3:  # 권한·삭제 한도 문제면 연속으로 실패하므로 멈춤
                print("연속 3번 실패해서 멈춤")
                break
        time.sleep(1.5)

    log_path = P.OUT / "posted.json"
    if log_path.exists():
        log = json.loads(log_path.read_text(encoding="utf-8"))
        for v in log.values():
            if v.get("post") in done or v.get("reply") in done:
                v["deleted"] = True
        log_path.write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    left = len({x["id"] for x in posts + replies} - done)
    print(f"삭제 {len(done)}개 / 남음 {left}개")
    if left:
        sys.exit(1)


if __name__ == "__main__":
    main()

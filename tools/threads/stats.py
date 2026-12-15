"""줍쥐 스레드 성과 기록 (2026-12-12 대표 요청)

매일 아침 실행해서
  site/data/threads/stats/<어제>.json  어제 하루 리포트 (어제 올린 글별 조회수·좋아요·댓글, 합계, 팔로워 수와 증감)
  site/data/threads/stats/posts.json   최근 14일 글 전체 성과 (매일 최신 숫자로 갱신, 조회수 순)
를 저장한다. 김신혜(문구 예약 작업)가 이걸 읽고 잘 나온 주제·형식을 더 쓴다.

필요 권한: 토큰에 threads_manage_insights
환경변수: THREADS_TOKEN, THREADS_USER_ID, DATE(선택, 기본 어제 한국시간)
"""
import json
import os
import sys
import urllib.error
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(__file__))
import post as P  # noqa: E402

OUT = P.OUT
STATS = OUT / "stats"
KEEP_DAYS = 14
METRICS = ["views", "likes", "replies", "reposts", "quotes", "shares"]


def load(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def media_insights(mid, token):
    r = P.call("GET", f"/v1.0/{mid}/insights", {"metric": ",".join(METRICS), "access_token": token})
    out = {}
    for m in r.get("data", []):
        vals = m.get("values") or []
        out[m["name"]] = (m.get("total_value") or {}).get("value", vals[0]["value"] if vals else 0)
    return out


def user_insights(uid, token, day):
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=P.KST)
    since, until = int(start.timestamp()), int((start + timedelta(days=1)).timestamp())
    res = {}
    r = P.call("GET", f"/v1.0/{uid}/threads_insights", {"metric": "followers_count", "access_token": token})
    for m in r.get("data", []):
        res["followers"] = (m.get("total_value") or {}).get("value")
    # 프로필 조회수(계정 단위 views)는 하루 범위로
    r = P.call("GET", f"/v1.0/{uid}/threads_insights",
               {"metric": "views", "since": since, "until": until, "access_token": token})
    for m in r.get("data", []):
        vals = m.get("values") or []
        res["profileViews"] = sum(v.get("value", 0) for v in vals) if vals else (m.get("total_value") or {}).get("value")
    return res


def main():
    token = os.environ["THREADS_TOKEN"].strip()
    uid = os.environ["THREADS_USER_ID"].strip()
    now = datetime.now(P.KST)
    day = os.environ.get("DATE", "").strip() or (now - timedelta(days=1)).strftime("%Y-%m-%d")
    cut = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    posted = load(OUT / "posted.json", {})
    STATS.mkdir(parents=True, exist_ok=True)

    rows = []
    for key, v in posted.items():
        if key[:10] < cut or not v.get("post") or v.get("deleted"):
            continue
        try:
            ins = media_insights(v["post"], token)
        except SystemExit as e:
            print(f"{key} 인사이트 실패: {e}")
            continue
        src = load(OUT / f"{key}.json", {})
        slot = key[11:]
        rows.append({"key": key, "date": key[:10], "slot": slot, "time": src.get("time") or P.SLOTS.get(slot),
                     "topic": src.get("topic"), "format": src.get("format"), "test": bool(src.get("test")), "product": bool(v.get("productId")),
                     "text": src.get("text", ""), "permalink": v.get("permalink"), **ins})
    rows.sort(key=lambda x: x.get("views", 0), reverse=True)
    (STATS / "posts.json").write_text(json.dumps({"updated": now.strftime("%Y-%m-%d %H:%M"), "posts": rows},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")

    user = user_insights(uid, token, day)
    prev = load(STATS / f"{(datetime.strptime(day, '%Y-%m-%d') - timedelta(days=1)).strftime('%Y-%m-%d')}.json", {})
    mine = sorted([r for r in rows if r["date"] == day], key=lambda x: x["slot"])
    tot = {m: sum(r.get(m, 0) or 0 for r in mine) for m in METRICS}
    rep = {"date": day, "measuredAt": now.strftime("%Y-%m-%d %H:%M"), "postCount": len(mine), "total": tot,
           "followers": user.get("followers"), "profileViews": user.get("profileViews"),
           "followersChange": (user["followers"] - prev["followers"])
           if user.get("followers") is not None and prev.get("followers") is not None else None,
           "posts": [{k: r.get(k) for k in ["slot", "time", "topic", "format", "test", "product", "views", "likes", "replies",
                                            "reposts", "quotes", "shares", "text"]} for r in mine]}
    (STATS / f"{day}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ["date", "postCount", "total", "followers", "followersChange", "profileViews"]},
                     ensure_ascii=False))
    for r in rep["posts"]:
        print(r["slot"], r["topic"], "조회", r["views"], "좋아요", r["likes"], "댓글", r["replies"])


if __name__ == "__main__":
    main()

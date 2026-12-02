"""줍쥐네 곳간(JOOPJWI) - 쿠팡파트너스 먹거리·살림 특가 TOP 100 자동 갱신.
만원 이하 득템 + 1~5만원 쟁여템. 릴스 TOP 5는 계속 1만원 이하에서만 고른다.

GitHub Actions에서 매일 실행된다. 필요한 환경변수(Secrets):
  COUPANG_ACCESS_KEY, COUPANG_SECRET_KEY
선택:
  COUPANG_SUB_ID (채널 구분용 subId, 기본값 joopjwi)
  MAX_PRICE (기본 50000), CHEAP_PRICE (기본 10000, '만원 이하' 기준)

만드는 파일 (site/data/):
  products.json  - 오늘의 TOP 100 (사이트가 읽음)
  top5.json      - 오늘의 TOP 5 (홈페이지와 릴스가 같이 쓰는 단일 데이터)
  history.json   - 상품별 일자별 가격 기록 (최대 180일)
  catalog.json   - 한 번이라도 TOP 100에 올랐던 상품 정보 (개별 페이지용)
  ranks.json     - 일자별 TOP 100 순위 기록
  picks/         - 오늘 이건 줍쥐! (데일리 픽) 데이터

순위 기준(사이트에도 안내):
  쿠팡 카테고리 베스트 순위(쿠팡 API 제공)를 점수로 바꾸고,
  어제보다 가격이 내린 상품에 하락률만큼 가산점(최대 0.3),
  곳간 먹거리에 소폭 가산점(0.08)을 더한 '줍쥐 인기순'.
  TOP 100 중 최소 MIN_CHEAP개는 1만원 이하로 채운다.
  판매량·리뷰 수는 API가 주지 않으므로 쓰지 않는다.
"""
import concurrent.futures as cf
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DOMAIN = "https://api-gateway.coupang.com"
BEST_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/bestcategories/{cid}"

# 쿠팡파트너스 카테고리 ID -> (줍쥐 탭, 세부 분류)  [베스트 API 1회씩]
# 테마 '줍쥐네 곳간': 먹거리 + 살림 + 계절템 + 신기한템. 디지털·뷰티·패션·도서·문구·반려동물은 뺐다.
FOOD, HOME, SEASON, CURIOUS = "곳간 먹거리", "곳간 살림", "계절템", "신기한템"
CATEGORIES = {
    1012: (FOOD, "식품"),
    1024: (FOOD, "건강식품"),
    1014: (HOME, "생활용품"),
    1011: (HOME, "출산·유아"),
    1013: (HOME, "주방용품"),
    1015: (HOME, "홈인테리어"),
}

# 키워드 검색 API (1회 최대 10개, 시간당 호출 제한이 있어 하루 9회).
# 매일 쓰는 템: 고정 2 + 순환 2 / 궁금한 템: 순환 3 / 계절템: 그달 키워드 순환 2
EVERYDAY_FIXED = [("생수", FOOD), ("물티슈", HOME)]
EVERYDAY_POOL = [
    ("라면", FOOD), ("화장지", HOME), ("즉석밥", FOOD), ("세탁세제", HOME),
    ("커피믹스", FOOD), ("키친타월", HOME), ("참치캔", FOOD), ("주방세제", HOME),
    ("계란", FOOD), ("쓰레기봉투", HOME), ("견과류", FOOD), ("치약", HOME),
    ("쌀", FOOD), ("섬유유연제", HOME), ("닭가슴살", FOOD), ("칫솔", HOME),
]
CURIOUS_POOL = [
    "아이디어 상품", "자취 꿀템", "신기한 생활용품", "정리 꿀템", "주방 꿀템", "욕실 꿀템",
    "다용도 정리함", "틈새 수납", "살림 꿀템", "청소 꿀템",
]
SEASON_POOL = {  # 월 -> 계절 키워드
    12: ["핫팩", "수면양말", "문풍지", "귤", "전기요", "방한 장갑"],
    1: ["핫팩", "수면양말", "문풍지", "가습기", "떡국떡", "전기요"],
    2: ["핫팩", "가습기", "수면양말", "정월대보름 견과", "새학기 준비물"],
    3: ["새학기 준비물", "황사 마스크", "봄나물", "공기청정기 필터", "딸기"],
    4: ["캠핑 꿀템", "황사 마스크", "피크닉", "제습제", "딸기"],
    5: ["캠핑 꿀템", "피크닉", "어버이날 선물", "제습제", "모기"],
    6: ["제습제", "모기", "선풍기", "장마 꿀템", "아이스팩"],
    7: ["제습제", "모기", "휴대용 선풍기", "냉감", "수박"],
    8: ["모기", "휴대용 선풍기", "냉감", "여름 간식", "아이스팩"],
    9: ["추석 선물", "햇사과", "가을 캠핑", "환절기 담요", "제습제"],
    10: ["환절기 담요", "가습기", "핼러윈", "고구마", "햅쌀"],
    11: ["김장", "핫팩", "문풍지", "수면양말", "가습기", "귤"],
}
EVERYDAY_PER_DAY, CURIOUS_PER_DAY, SEASON_PER_DAY = 2, 3, 2
SEARCH_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/search"

# 탭 순서 + 그룹별 기본 자리 수 (합계 100). '만원 이하'·'할인율 TOP'·'쟁여템'은 사이트에서 조건으로 묶는 탭.
GROUP_QUOTA = {
    FOOD: 40,
    HOME: 33,
    SEASON: 14,
    CURIOUS: 13,
}
GROUP_ORDER = list(GROUP_QUOTA)
GROUP_BONUS = {FOOD: 0.08}
EVERYDAY_BONUS, CURIOUS_BONUS, SEASON_BONUS = 0.12, 0.10, 0.10
API_COOLDOWN_MIN = 65   # 직전 API 실행 후 이 시간 안에는 다시 호출하지 않음 (시간당 호출 제한 보호)
MIN_PRODUCTS = 60       # 검증 통과 상품이 이보다 적으면 실패로 처리
PICK_GROUPS = {FOOD, HOME, SEASON, CURIOUS}

MAX_PRICE = int(os.environ.get("MAX_PRICE", "50000"))
CHEAP_PRICE = int(os.environ.get("CHEAP_PRICE", "10000"))
MIN_CHEAP = 50          # TOP 100 중 최소 이만큼은 1만원 이하 (만원 이하 탭 + 릴스 후보)
OFF_WINDOW_DAYS = 30    # 할인율 = 최근 30일 줍쥐 기록 최고가 대비
SUB_ID = os.environ.get("COUPANG_SUB_ID", "joopjwi")
TOP_N = 100
HISTORY_DAYS = 180
PICK_COOLDOWN_DAYS = 7

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "site" / "data"
KST = timezone(timedelta(hours=9))

RANKING_RULE = (
    "줍쥐 인기순은 쿠팡이 제공하는 카테고리별 베스트 순위와 키워드 검색 순위를 기본으로, "
    "매일 쓰는 템(생수·물티슈 등)과 계절템, 궁금한 꿀템, 가격이 내린 상품, 먹거리에 가산점을 더해 "
    "매일 아침 자동으로 정해요. 할인율은 최근 30일 줍쥐 기록 중 최고가 대비 오늘 가격이에요. "
    "판매량이나 리뷰 수는 반영하지 않아요."
)


# ---------- 쿠팡 API ----------
def auth_header(method, path, query, access, secret):
    signed_date = time.strftime("%y%m%dT%H%M%SZ", time.gmtime())
    message = signed_date + method + path + query
    signature = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return (f"CEA algorithm=HmacSHA256, access-key={access}, "
            f"signed-date={signed_date}, signature={signature}")


def call_api(path, query, access, secret):
    req = urllib.request.Request(
        f"{DOMAIN}{path}?{query}",
        headers={"Authorization": auth_header("GET", path, query, access, secret),
                 "Content-Type": "application/json;charset=UTF-8"},
    )
    with urllib.request.urlopen(req, timeout=30) as res:
        body = json.loads(res.read().decode("utf-8"))
    if str(body.get("rCode")) != "0":
        raise RuntimeError(f"{path}: {body.get('rMessage')}")
    return body.get("data")


def fetch_best(cid, access, secret):
    return call_api(BEST_PATH.format(cid=cid), f"limit=100&subId={SUB_ID}", access, secret) or []


def fetch_search(keyword, access, secret):
    q = "keyword=" + urllib.parse.quote(keyword) + f"&limit=10&subId={SUB_ID}"
    data = call_api(SEARCH_PATH, q, access, secret) or {}
    items = data.get("productData") if isinstance(data, dict) else data
    return items or []


def todays_keywords(day_index, month):
    """날짜에 따라 순환. 매일 쓰는 템 고정 2 + 순환 2, 궁금한 템 3, 계절템 2."""
    ev = [EVERYDAY_POOL[(day_index * EVERYDAY_PER_DAY + i) % len(EVERYDAY_POOL)] for i in range(EVERYDAY_PER_DAY)]
    cu = [CURIOUS_POOL[(day_index * CURIOUS_PER_DAY + i) % len(CURIOUS_POOL)] for i in range(CURIOUS_PER_DAY)]
    pool = SEASON_POOL[month]
    se = [pool[(day_index * SEASON_PER_DAY + i) % len(pool)] for i in range(SEASON_PER_DAY)]
    return EVERYDAY_FIXED + ev, cu, se


# ---------- 검증 ----------
def image_ok(url):
    if not url or not url.startswith("http"):
        return False
    try:
        req = urllib.request.Request(url, headers={"Range": "bytes=0-0", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as res:
            return res.status in (200, 206) and res.headers.get("Content-Type", "").startswith("image")
    except Exception:
        return False


def valid_item(it):
    try:
        price = int(it.get("productPrice") or 0)
    except (TypeError, ValueError):
        return False
    url = it.get("productUrl") or ""
    return (0 < price <= MAX_PRICE and (it.get("productName") or "").strip()
            and url.startswith("https://link.coupang.com/"))


# ---------- 유틸 ----------
def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, obj, indent=1):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")


def score(p):
    s = 1 - (p["catRank"] - 1) / 100
    s += min(max(p.get("dropPct", 0), p.get("offPct", 0)), 30) / 100
    s += GROUP_BONUS.get(p["group"], 0)
    if p.get("everyday"):
        s += EVERYDAY_BONUS
    if p.get("curious"):
        s += CURIOUS_BONUS
    if p.get("seasonal"):
        s += SEASON_BONUS
    return round(s, 4)


def template_pick(p, today):
    """AI 카피가 아직 없을 때 쓰는 사실 기반 기본 문구. 확인된 정보만 사용."""
    points = [f"쿠팡 {p['sub']} 베스트 {p['catRank']}위"]
    if p.get("dropPct"):
        points.append(f"어제보다 {p['dropPct']}% 내린 가격")
    if p.get("rocket"):
        points.append("로켓배송 상품")
    return {
        "date": today, "id": p["id"], "copySource": "template",
        "title": "이게 만원도 안 한다고?" if p["price"] <= CHEAP_PRICE else "곳간에 쟁여둘 만하쥐?",
        "story": f"오늘 줍쥐 TOP 100에서 고른 {p['group']} 상품이에요. "
                 f"쿠팡 {p['sub']} 카테고리 베스트 {p['catRank']}위에 올라 있어요.",
        "points": points[:3],
        "name": p["name"], "price": p["price"], "image": p["image"], "url": p["url"],
        "group": p["group"], "sub": p["sub"], "rocket": p["rocket"], "freeShip": p["freeShip"],
        "checkedAt": p["checkedAt"],
    }


def main():
    access = os.environ["COUPANG_ACCESS_KEY"]
    secret = os.environ["COUPANG_SECRET_KEY"]
    now = datetime.now(KST)
    today = now.strftime("%Y-%m-%d")
    checked_at = now.strftime("%Y-%m-%d %H:%M")

    history = load_json(DATA / "history.json", {})
    catalog = load_json(DATA / "catalog.json", {})
    ranks = load_json(DATA / "ranks.json", {})
    # 순위 변동·신규 진입은 '오늘 이전 가장 최근 날짜'의 순위 기록과 비교 (같은 날 재실행해도 안전)
    prev_days = sorted(d for d in ranks if d < today)
    prev_rank = ranks[prev_days[-1]] if prev_days else {}

    # 0) 호출 제한 보호: 직전 API 실행 후 65분 안이면 이번엔 건너뜀
    state = load_json(DATA / "api_state.json", {})
    last = state.get("lastApiRun")
    if last:
        last_dt = datetime.fromisoformat(last)
        if (now - last_dt).total_seconds() < API_COOLDOWN_MIN * 60:
            print(f"직전 API 실행({last}) 후 {API_COOLDOWN_MIN}분이 안 지나서 이번엔 갱신을 건너뜀")
            return "skipped"
    calls = 0

    # 1) 수집 + 기본 검증 + 중복 제거
    seen = {}

    def add(it, group, sub, extra=None):
        if not valid_item(it):
            return
        pid = str(it["productId"])
        name = it["productName"].strip()
        if pid in seen:
            if extra:  # 같은 상품이 검색에도 나오면 표시만 추가
                seen[pid].update(extra)
            return
        g = group
        seen[pid] = {
            "id": pid, "name": name, "price": int(it["productPrice"]),
            "image": it.get("productImage", ""), "url": it["productUrl"],
            "rocket": bool(it.get("isRocket")), "freeShip": bool(it.get("isFreeShipping")),
            "group": g, "sub": sub, "catRank": int(it.get("rank") or 100),
            "checkedAt": checked_at, **(extra or {}),
        }

    day_index = (now.date() - datetime(2026, 1, 1).date()).days
    everyday_kw, curious_kw, season_kw = todays_keywords(day_index, now.month)
    for kw, group in everyday_kw:
        try:
            calls += 1
            for i, it in enumerate(fetch_search(kw, access, secret), 1):
                it.setdefault("rank", i)
                add(it, group, kw, {"everyday": True, "kw": kw})
        except Exception as e:
            print("검색 실패:", kw, e)
        time.sleep(1.5)
    for kw in curious_kw:
        try:
            calls += 1
            for i, it in enumerate(fetch_search(kw, access, secret), 1):
                it.setdefault("rank", i)
                add(it, CURIOUS, kw, {"curious": True, "kw": kw})
        except Exception as e:
            print("검색 실패:", kw, e)
        time.sleep(1.5)
    for kw in season_kw:
        try:
            calls += 1
            for i, it in enumerate(fetch_search(kw, access, secret), 1):
                it.setdefault("rank", i)
                add(it, SEASON, kw, {"seasonal": True, "kw": kw})
        except Exception as e:
            print("검색 실패:", kw, e)
        time.sleep(1.5)

    for cid, (group, sub) in CATEGORIES.items():
        try:
            calls += 1
            items = fetch_best(cid, access, secret)
        except Exception as e:
            print("카테고리 실패:", e)
            continue
        for it in items:
            add(it, group, sub)
        time.sleep(1)
    save_json(DATA / "api_state.json", {"lastApiRun": now.isoformat(), "calls": calls,
                                         "keywords": [k for k, _ in everyday_kw] + curious_kw + season_kw})
    print(f"API 호출 {calls}회 / 수집: {len(seen)}개 (가격 {MAX_PRICE}원 이하)")

    # 2) 이미지 유효성 확인 (확인 자체가 대부분 실패하면 네트워크 문제로 보고 거르지 않음)
    with cf.ThreadPoolExecutor(16) as ex:
        results = dict(zip(seen, ex.map(lambda p: image_ok(p["image"]), seen.values())))
    ok_ratio = sum(results.values()) / max(len(results), 1)
    if ok_ratio >= 0.5:
        bad = [pid for pid, ok in results.items() if not ok]
        for pid in bad:
            del seen[pid]
        for p in seen.values():
            p["imageCheck"] = "ok"
        print(f"이미지 확인 실패로 제외: {len(bad)}개")
    else:
        for p in seen.values():
            p["imageCheck"] = "unchecked"
        print(f"이미지 확인 성공률 {ok_ratio:.0%} - 확인 단계 건너뜀")
    if len(seen) < MIN_PRODUCTS:
        raise RuntimeError(f"검증을 통과한 상품이 {len(seen)}개뿐이라 갱신을 중단함 (최소 {MIN_PRODUCTS}개)")

    # 3) 가격 기록 + 하락률 (실제 이전 기록이 있을 때만)
    for pid, p in seen.items():
        h = history.setdefault(pid, {})
        past = {d: v for d, v in h.items() if d < today}
        h[today] = p["price"]
        p["firstSeen"] = min(h)
        if past:
            last_day = max(past)
            prev_price = past[last_day]
            p["prevPrice"], p["prevPriceDate"] = prev_price, last_day
            p["dropPct"] = round((prev_price - p["price"]) / prev_price * 100) if prev_price > p["price"] else 0
            # 기록이 7일 이상 쌓였을 때만 '기록상 최저가' 표시
            p["allTimeLow"] = len(past) >= 6 and p["price"] < min(past.values())
            # 할인율: 최근 30일 기록 최고가 대비 (기록이 있을 때만, 70% 초과는 옵션 변경 등 오류 가능성으로 제외)
            win_from = (now - timedelta(days=OFF_WINDOW_DAYS)).strftime("%Y-%m-%d")
            recent = [v for d, v in past.items() if d >= win_from]
            high = max(recent) if recent else 0
            off = round((high - p["price"]) / high * 100) if high > p["price"] else 0
            if 0 < off <= 70:
                p["highPrice"], p["offPct"] = high, off
            else:
                p["offPct"] = 0
        else:
            p["dropPct"], p["allTimeLow"], p["offPct"] = 0, False, 0
        p["days"] = len(h)
        p["score"] = score(p)

    # 4) 그룹별 자리 배분 후 전체 순위
    by_group = {g: sorted([p for p in seen.values() if p["group"] == g], key=lambda x: -x["score"])
                for g in GROUP_ORDER}
    picked = [p for g in GROUP_ORDER for p in by_group[g][:GROUP_QUOTA[g]]]
    if len(picked) < TOP_N:
        ids = {p["id"] for p in picked}
        rest = sorted([p for p in seen.values() if p["id"] not in ids], key=lambda x: -x["score"])
        picked += rest[:TOP_N - len(picked)]
    # 만원 이하 최소 자리 보장: 부족하면 점수 낮은 1만원 초과 상품을 같은 탭 1만원 이하 상품으로 교체
    ids = {p["id"] for p in picked}
    spare = {g: [p for p in by_group[g] if p["price"] <= CHEAP_PRICE and p["id"] not in ids] for g in GROUP_ORDER}
    spare_any = sorted([p for p in seen.values() if p["price"] <= CHEAP_PRICE and p["id"] not in ids],
                       key=lambda x: -x["score"])
    for out_p in sorted([p for p in picked if p["price"] > CHEAP_PRICE], key=lambda x: x["score"]):
        if sum(p["price"] <= CHEAP_PRICE for p in picked) >= MIN_CHEAP:
            break
        pool = spare.get(out_p["group"]) or spare_any
        cand = next((c for c in pool if c["id"] not in ids), None)
        if not cand:
            cand = next((c for c in spare_any if c["id"] not in ids), None)
        if not cand:
            break
        picked[picked.index(out_p)] = cand
        ids.discard(out_p["id"]); ids.add(cand["id"])
    ranked = sorted(picked, key=lambda x: -x["score"])
    has_prev = bool(prev_rank)
    for i, p in enumerate(ranked, 1):
        p["rank"] = i
        p["prevRank"] = prev_rank.get(p["id"]) if has_prev else None
        p["isNew"] = has_prev and p["id"] not in prev_rank

    # 5) TOP 5: 그날 릴스용으로 직접 고른 목록(site/data/reels/<오늘>.json)이 있으면 그 순서,
    #    없으면 상위 순서대로 같은 탭 최대 2개. 홈페이지·릴스·공개 JSON이 모두 이 목록을 씀.
    top5, per_group = [], {}
    reel = load_json(DATA / "reels" / f"{today}.json", None)
    if reel:
        top5 = [seen[x["id"]] for x in reel.get("items", []) if x.get("id") in seen][:5]
        if len(top5) < 5:
            print("릴스 지정 상품 중 오늘 검증을 통과하지 못한 것이 있어 자동 선정으로 대체")
            top5 = []
    top5_source = "curated" if top5 else "auto"
    if not top5:
        # 자동 선정: 1만원 이하만(릴스 '만원도 안 하는' 컨셉), 같은 탭 최대 2개, 매일 쓰는 템 최대 2개, 궁금한 템 1개 이상
        ev = 0
        for p in [x for x in ranked if x["price"] <= CHEAP_PRICE]:
            if per_group.get(p["group"], 0) >= 2 or (p.get("everyday") and ev >= 2):
                continue
            top5.append(p)
            per_group[p["group"]] = per_group.get(p["group"], 0) + 1
            ev += 1 if p.get("everyday") else 0
            if len(top5) == 5:
                break
        if not any(p.get("curious") for p in top5):
            cur = next((p for p in ranked if p.get("curious") and p["price"] <= CHEAP_PRICE and p not in top5), None)
            if cur:
                top5[-1] = cur
    top5_ids = [p["id"] for p in top5]

    # 6) 데일리 픽: 오늘 파일이 없을 때만 후보를 정해 기본 문구로 생성 (AI 카피가 나중에 덮어씀)
    picks_dir = DATA / "picks"
    pick_index = load_json(picks_dir / "index.json", [])
    if not (picks_dir / f"{today}.json").exists():
        cutoff = (now - timedelta(days=PICK_COOLDOWN_DAYS)).strftime("%Y-%m-%d")
        recent = {x["id"] for x in pick_index if x["date"] >= cutoff}
        cands = [p for p in ranked if p["group"] in PICK_GROUPS and p["id"] not in recent] or ranked
        pick = template_pick(cands[0], today)
        save_json(picks_dir / f"{today}.json", pick)
        pick_index = [x for x in pick_index if x["date"] != today]
        pick_index.insert(0, {"date": today, "id": pick["id"], "title": pick["title"]})
        save_json(picks_dir / "index.json", pick_index)

    # 7) 기록 정리 + 저장
    cutoff_hist = (now - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    for pid in list(history):
        history[pid] = {d: v for d, v in history[pid].items() if d >= cutoff_hist}
        if not history[pid]:
            del history[pid]
    for p in ranked:
        catalog[p["id"]] = {k: p[k] for k in ("name", "image", "url", "group", "sub", "rocket", "freeShip")}
        catalog[p["id"]]["lastSeen"] = today
    pick_ids = {x["id"] for x in pick_index}
    for pid in list(catalog):
        if pid not in history and pid not in pick_ids:
            del catalog[pid]
    ranks[today] = {p["id"]: p["rank"] for p in ranked}
    ranks = {d: v for d, v in ranks.items() if d >= cutoff_hist}

    out = {
        "brand": "줍쥐", "theme": "줍쥐네 곳간", "checkedAt": checked_at, "date": today,
        "maxPrice": MAX_PRICE, "cheapPrice": CHEAP_PRICE,
        "groups": GROUP_ORDER, "rankingRule": RANKING_RULE,
        "top5": top5_ids, "top5Selection": top5_source, "products": ranked,
    }
    save_json(DATA / "products.json", out)
    save_json(DATA / "top5.json", {
        "date": today, "checkedAt": checked_at,
        "note": "홈페이지 TOP 5와 릴스가 함께 쓰는 데이터. 품절 여부는 API로 확인할 수 없어 게시 전 쿠팡 페이지 확인이 필요함.",
        "items": [{
            "rank": i, "id": p["id"], "name": p["name"], "price": p["price"], "image": p["image"],
            "url": p["url"], "group": p["group"], "sub": p["sub"], "rocket": p["rocket"],
            "freeShip": p["freeShip"], "selectedDate": today,
            "hold": False, "holdReasons": [], "stockChecked": False,
        } for i, p in enumerate(top5, 1)],
    })
    save_json(DATA / "history.json", history, indent=None)
    save_json(DATA / "catalog.json", catalog, indent=None)
    save_json(DATA / "ranks.json", ranks, indent=None)
    write_api(ranked, top5, top5_source, now, checked_at, calls)
    print(f"완료: TOP {len(ranked)} / TOP5 {len(top5)} ({checked_at})")
    return "ok"


# ---------- 공개 JSON (site/api/) ----------
API = ROOT / "site" / "api"
API_VERSION = 1
POLICY_NOTE = ("쿠팡 파트너스 활동의 일환으로, 이에 따른 일정액의 수수료를 제공받습니다. "
               "가격·재고는 updatedAt 기준이며 쿠팡에서 바뀔 수 있음. 이미지 저작권은 판매자에게 있음.")


def api_item(p, rank, updated_iso):
    return {
        "rank": rank,
        "productId": p["id"],
        "productName": p["name"],
        "price": p["price"],
        "imageUrl": p["image"],
        "affiliateUrl": p["url"],
        "category": p["group"],
        "updatedAt": updated_iso,
        # 아래는 선택 필드
        "overallRank": p.get("rank"),
        "subCategory": p.get("sub"),
        "shipping": {
            "isRocket": p.get("rocket", False),
            "isFreeShipping": p.get("freeShip", False),
            "shippingFee": None,  # 쿠팡 API가 배송비 금액을 주지 않음
        },
        "popularity": {
            "source": "coupang_keyword_search" if p.get("kw") else "coupang_best_category",
            "coupangRank": p.get("catRank"),  # 쿠팡이 준 카테고리/검색 내 순위 (판매량 아님)
            "keyword": p.get("kw"),
            "joopjwiScore": p.get("score"),
        },
        "price_history": {
            "previousPrice": p.get("prevPrice"),
            "previousPriceDate": p.get("prevPriceDate"),
            "dropPercent": p.get("dropPct", 0),
            "recentHighPrice": p.get("highPrice"),
            "offPercent": p.get("offPct", 0),
        },
        "tags": [t for t, on in (("매일 쓰는 템", p.get("everyday")), ("궁금한 템", p.get("curious")),
                                 ("계절템", p.get("seasonal")), ("만원 이하", p["price"] <= CHEAP_PRICE)) if on],
        "validation": {
            "price": "ok",                      # 1~MAX_PRICE원 정수 확인
            "affiliateUrl": "ok",               # link.coupang.com 제휴 링크 확인
            "image": p.get("imageCheck", "unchecked"),
            "imageReuseRights": "unverified",   # 판매자 이미지 재사용 권한은 API로 확인 불가
            "stock": "unverified",              # 품절 여부는 API로 확인 불가
        },
    }


def write_api(ranked, top5, top5_source, now, checked_at, calls):
    API.mkdir(parents=True, exist_ok=True)
    updated_iso = now.replace(microsecond=0).isoformat()
    date = now.strftime("%Y-%m-%d")
    expires = (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0).isoformat()
    meta = {"apiVersion": API_VERSION, "status": "ok", "dataDate": date, "updatedAt": updated_iso,
            "expiresAt": expires, "maxPrice": MAX_PRICE, "currency": "KRW", "disclosure": POLICY_NOTE}
    save_json(API / "top100.json", {**meta, "count": len(ranked),
              "items": [api_item(p, p["rank"], updated_iso) for p in ranked]})
    save_json(API / "top5.json", {**meta, "selection": top5_source, "count": len(top5),
              "items": [api_item(p, i, updated_iso) for i, p in enumerate(top5, 1)]})
    save_json(API / "status.json", {"apiVersion": API_VERSION, "status": "ok", "dataDate": date,
              "lastSuccessAt": updated_iso, "lastAttemptAt": updated_iso, "apiCalls": calls, "error": None})


def mark_failure(err, now):
    """실패 시: 기존 데이터는 그대로 두되 '오래된 데이터'로 표시하고 오류를 기록."""
    when = now.replace(microsecond=0).isoformat()
    status = load_json(API / "status.json", {})
    status.update({"apiVersion": API_VERSION, "status": "error", "lastAttemptAt": when, "error": str(err)[:300]})
    save_json(API / "status.json", status)
    for name in ("top100.json", "top5.json"):
        d = load_json(API / name, None)
        if d:
            d["status"] = "stale"
            d["staleSince"] = when
            d["error"] = "오늘 갱신에 실패했어요. dataDate 날짜의 데이터예요."
            save_json(API / name, d)
    prod = load_json(DATA / "products.json", None)
    if prod:
        prod["status"] = "stale"
        prod["staleSince"] = when
        save_json(DATA / "products.json", prod)


def note_skip(now):
    when = now.replace(microsecond=0).isoformat()
    status = load_json(API / "status.json", {})
    status.update({"lastAttemptAt": when, "lastAttemptResult": "skipped_cooldown"})
    save_json(API / "status.json", status)


if __name__ == "__main__":
    import traceback
    start = datetime.now(KST)
    try:
        result = main()
        if result == "skipped":
            note_skip(start)
    except Exception as exc:
        traceback.print_exc()
        mark_failure(exc, start)
        sys.exit(1)

"""나이스(NEIS) 교육정보 개방 포털 → 학교 급식·학사일정 (crema 앱이 쓴다).

- 로그인 없는 공개 API다(https://open.neis.go.kr). 인증키(neis_key)가 없으면 한 번에 5줄까지만 준다.
  - 급식: 점심만, 오늘부터 열흘. 학교 가는 날 5일치라 키가 없어도 충분하다.
  - 학사일정: 토요일마다 '토요휴업일' 줄이 있어서, 키가 없으면 평일(월~금)만 한 주씩 나눠 받는다.
    한 주에 5줄이 넘으면(매일 적힌 '상담주간'에 다른 행사가 겹칠 때) 뒤가 빠진다. 키를 넣으면 한 번에 다 받는다.
- 다른 공개 코드(neispy, 학사일정 웹앱 등)도 같은 필드를 쓴다: SBTR_DD_SC_NM(수업공제일명: 휴업일·공휴일·해당없음),
  ONE_GRADE_EVENT_YN~SIX_GRADE_EVENT_YN(학년별 행사 여부).
- 학교 코드와 학년은 비밀 설정(crema_school)에만 둔다. 저장소에는 넣지 않는다.
"""
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta

API = "https://open.neis.go.kr/hub/"
UA = "crema-dashboard/1.0"
GRADES = ("ONE", "TW", "THREE", "FR", "FIV", "SIX")  # ONE_GRADE_EVENT_YN … SIX_GRADE_EVENT_YN
SATURDAY_OFF = re.compile(r"토요\s*휴업")
NO_CLASS = ("휴업일", "공휴일")  # SBTR_DD_SC_NM 가운데 수업이 없는 날


def ymd(d):
    return f"{d:%Y%m%d}"


def iso(s):
    """'20261203' → '2026-12-03' (아니면 None)."""
    s = str(s or "")
    return f"{s[:4]}-{s[4:6]}-{s[6:8]}" if re.fullmatch(r"\d{8}", s) else None


def rows(path, params, key=None, timeout=20):
    """나이스 API 한 번 → (줄 목록, 전체 줄 수). 해당 데이터가 없으면 ([], 0).
    오류 문구에 주소를 넣지 않는다(인증키가 들어 있다)."""
    q = {"Type": "json", "pIndex": 1, "pSize": 1000 if key else 5}
    if key:
        q["KEY"] = key
    q.update(params)
    req = urllib.request.Request(API + path + "?" + urllib.parse.urlencode(q), headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    node = data.get(path)
    if isinstance(node, list) and node:
        head = (node[0].get("head") or []) if isinstance(node[0], dict) else []
        result = next((h["RESULT"] for h in head if isinstance(h, dict) and "RESULT" in h), {})
        if result.get("CODE") not in (None, "INFO-000"):
            raise RuntimeError(f"나이스 {path}: {result.get('CODE')}")
        got = next((n["row"] for n in node[1:] if isinstance(n, dict) and "row" in n), [])
        total = next((h["list_total_count"] for h in head if isinstance(h, dict) and "list_total_count" in h), len(got))
        return got, int(total)
    code = (data.get("RESULT") or {}).get("CODE")
    if code == "INFO-200":  # 해당하는 데이터가 없음
        return [], 0
    raise RuntimeError(f"나이스 {path}: {code or '알 수 없는 답'}")


def dishes(text):
    """'녹두찹쌀밥<br/>닭곰탕 (5.6.13)<br/>돈가스*양송이소스<br/>우유(흰)' → ['녹두찹쌀밥', '닭곰탕', '돈가스+양송이소스', '우유'].
    괄호 속 알레르기 번호와 안내((자율), (담기))는 뺀다."""
    out = []
    for part in re.split(r"<br\s*/?>|\n", str(text or "")):
        s = re.sub(r"\([^)]*\)", "", part)
        s = re.sub(r"(?:\s*\d{1,2}\.)+\s*$", "", s)  # 괄호 없이 붙은 알레르기 번호 '5.6.13.'
        s = s.strip(" *@#.·")
        s = re.sub(r"\s*\*\s*", "+", s)  # '돈가스*양송이소스'
        s = re.sub(r"\s{2,}", " ", s)
        if s and s not in out:
            out.append(s)
    return out


def kcal(text):
    """'649.1 Kcal' → '649kcal' (못 읽으면 '')."""
    m = re.search(r"\d+(?:\.\d+)?", str(text or ""))
    return f"{round(float(m.group()))}kcal" if m else ""


def meals(cfg, start, key=None, days=10):
    """{'YYYY-MM-DD': {'dishes': [...], 'kcal': '649kcal'}}: start부터 days일, 점심만."""
    got, _ = rows("mealServiceDietInfo", {
        "ATPT_OFCDC_SC_CODE": cfg["office"], "SD_SCHUL_CODE": cfg["code"], "MMEAL_SC_CODE": 2,
        "MLSV_FROM_YMD": ymd(start), "MLSV_TO_YMD": ymd(start + timedelta(days=days))}, key)
    out = {}
    for r in got:
        day = iso(r.get("MLSV_YMD"))
        if day:
            out[day] = {"dishes": dishes(r.get("DDISH_NM")), "kcal": kcal(r.get("CAL_INFO"))}
    return out


def schedule(cfg, start, weeks, key=None, pause=1.0):
    """학사일정 [{'date', 'name', 'off', 'grades'}]: start가 든 주 월요일부터 weeks주.
    두 번째 값은 한 번에 5줄까지라 못 받은 줄 수(키가 있으면 보통 0)."""
    monday = start - timedelta(days=start.weekday())
    if key:
        spans = [(monday, monday + timedelta(days=7 * weeks - 1))]
    else:  # 토요휴업일이 5줄을 차지하지 않게 월~금씩
        spans = [(monday + timedelta(days=7 * w), monday + timedelta(days=7 * w + 4)) for w in range(weeks)]
    out, missing = [], 0
    for n, (a, b) in enumerate(spans):
        if n:
            time.sleep(pause)
        got, total = rows("SchoolSchedule", {"ATPT_OFCDC_SC_CODE": cfg["office"], "SD_SCHUL_CODE": cfg["code"],
                                             "AA_FROM_YMD": ymd(a), "AA_TO_YMD": ymd(b)}, key)
        missing += max(0, total - len(got))
        for r in got:
            day = iso(r.get("AA_YMD"))
            name = re.sub(r"\s+", " ", str(r.get("EVENT_NM") or "")).strip()
            if day and name:
                out.append({"date": day, "name": name, "off": str(r.get("SBTR_DD_SC_NM") or "").strip(),
                            "grades": "".join(str(k + 1) for k, g in enumerate(GRADES)
                                              if r.get(f"{g}_GRADE_EVENT_YN") == "Y")})
    return out, missing


def fetch(cfg, today, key=None, weeks=6):
    """급식(오늘부터 열흘)과 학사일정(이번 주부터 weeks주: 화면의 35일을 덮는다)을 한 덩어리로.
    키가 없으면 요청 1 + weeks번, 있으면 2번."""
    if not (cfg.get("office") and cfg.get("code")):
        raise ValueError("crema_school에 office·code가 없음")
    m = meals(cfg, today, key)
    time.sleep(1)
    ev, missing = schedule(cfg, today, weeks, key)
    until = today - timedelta(days=today.weekday()) + timedelta(days=7 * weeks - 3)  # 받은 마지막 주 금요일
    return {"date": today.isoformat(), "fetched": time.time(), "keyed": bool(key), "until": until.isoformat(),
            "meals": m, "events": ev, "missing": missing}


def school_year(day):
    """학년도: 3월에 바뀐다."""
    return day.year if day.month >= 3 else day.year - 1


def grade_on(cfg, day):
    """설정의 학년(grade)과 그 학년도(school_year)로 day의 학년. 3월마다 하나 오른다. 모르면 None."""
    try:
        g = int(cfg.get("grade")) + school_year(day) - int(cfg.get("school_year"))
    except (TypeError, ValueError):
        return None
    return g if 1 <= g <= 6 else None


def upcoming(events, today, grade=None, days=35, until=None):
    """화면에 쓸 일정 [{'day', 'end', 'text', 'off', 'holiday', 'open'}] 날짜순.
    토요휴업일·주말·다른 학년 행사·지난 일정은 빼고, 같은 이름이 며칠 이어지면(방학, 상담주간) 한 줄로 묶는다.
    off: 수업이 없는 날(휴업일·공휴일), holiday: 공휴일,
    open: 받은 범위의 끝(until)까지 이어져서 끝나는 날을 모르는 기간(방학 등)."""
    items = []
    for e in sorted(events, key=lambda e: e["date"]):
        d = date.fromisoformat(e["date"])
        if d.weekday() > 4 or SATURDAY_OFF.search(e["name"]):
            continue
        if grade and e.get("grades") and str(grade) not in e["grades"]:
            continue
        last = next((i for i in reversed(items) if i["text"] == e["name"]), None)
        if last:
            gap = (d - (last["end"] or last["day"])).days
            if gap <= 0:  # 같은 날 같은 줄
                continue
            if gap <= 4:  # 주말·공휴일을 건너 이어지는 날
                last["end"] = d
                continue
        items.append({"day": d, "end": None, "text": e["name"], "off": e.get("off") in NO_CLASS,
                      "holiday": e.get("off") == "공휴일"})
    horizon = today + timedelta(days=days)
    out = [i for i in items if (i["end"] or i["day"]) >= today and i["day"] <= horizon]
    for i in out:
        i["open"] = bool(until) and (i["end"] or i["day"]) >= until and (i["end"] is not None or "방학" in i["text"])
    return out

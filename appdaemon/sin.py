"""언제쉬어(hee6635/sin) 가족방 데이터를 Firestore에서 읽어 달력·포스트잇 페이지용으로 정리한다.

읽기만 한다. Firebase 서비스 계정 키(JSON, HA /config 안)로 접속하므로 보안 규칙을 거치지 않는다:
키 파일은 저장소·채팅·외부로 내보내지 않는다.
- 근무: households/{hid}/schedules/{내 uid} 의 pattern·anchor·overrides·holRest (앱 schShift와 같은 계산)
- 일정: households/{hid}/memos (가족에게 공유된 메모만 서버에 있다)
- 포스트잇: households/{hid}/board (mk = 'YYYY-MM' 달별, torn = 뗀 것)
- 가족 이름: households/{hid}/members (name, 문서 id = uid)
"""
import json
import os
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

HOL_URL = "https://raw.githubusercontent.com/hee6635/sin/HEAD/data/holidays.json"  # 출처: 한국천문연구원 특일 정보
# 특일 정보의 공식 이름 → 달력에 보일 이름 (2026-12-05 사용자 요청). '대체공휴일(기독탄신일)'처럼 안에 든 것도 바꾼다.
HOL_ALIAS = {"기독탄신일": "성탄절"}
NONE_K = "_"  # 언제쉬어의 "근무 없음" 저장 글자 (달력엔 안 보이고 쉬는 날로 센다)
FS = "https://firestore.googleapis.com/v1/projects/{p}/databases/(default)/documents/"


# ---------- Firestore REST ----------
def unwrap(v):
    """Firestore REST 값({'stringValue': ..} 등)을 파이썬 값으로."""
    if "mapValue" in v:
        return {k: unwrap(x) for k, x in v["mapValue"].get("fields", {}).items()}
    if "arrayValue" in v:
        return [unwrap(x) for x in v["arrayValue"].get("values", [])]
    if "integerValue" in v:
        return int(v["integerValue"])
    if "nullValue" in v:
        return None
    return next(iter(v.values()), None)  # string/boolean/double/timestamp


class Firestore:
    def __init__(self, key_path):
        from google.oauth2 import service_account  # 애드온 python_packages: google-auth
        self.creds = service_account.Credentials.from_service_account_file(
            key_path, scopes=["https://www.googleapis.com/auth/datastore"])
        with open(key_path, encoding="utf-8") as f:
            self.base = FS.format(p=json.load(f)["project_id"])

    def _get(self, url):
        if not self.creds.valid:
            from google.auth.transport.requests import Request
            self.creds.refresh(Request())
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.creds.token})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    def doc(self, path):
        try:
            return unwrap({"mapValue": self._get(self.base + path)})
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def docs(self, path):
        """컬렉션의 모든 문서 (id를 '_id'로 붙여서)."""
        out, token = [], ""
        while True:
            r = self._get(self.base + path + "?pageSize=300" + (f"&pageToken={token}" if token else ""))
            for d in r.get("documents", []):
                x = unwrap({"mapValue": d})
                x["_id"] = d["name"].rsplit("/", 1)[-1]
                out.append(x)
            token = r.get("nextPageToken")
            if not token:
                return out


# ---------- 공휴일 ----------
def holidays(cache_path, max_age=24 * 3600):
    """{'YYYY-MM-DD': 이름}. 하루 한 번 받아 두고, 못 받으면 받아 둔 것을 쓴다."""
    try:
        fresh = time.time() - os.path.getmtime(cache_path) < max_age
    except OSError:  # 받아 둔 파일이 없다 → 받는다
        fresh = False  # (2026-12-05 고침: 예전엔 없는 것을 '새것'으로 여겨 한 번도 받지 않았다)
    if not fresh:
        try:
            with urllib.request.urlopen(HOL_URL, timeout=20) as r:
                data = r.read()
            json.loads(data)
            with open(cache_path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(cache_path + ".tmp", cache_path)
        except Exception:
            pass  # 못 받으면 받아 둔 것을 쓴다
    try:
        with open(cache_path, encoding="utf-8") as f:
            years = json.load(f).get("years", {})
    except Exception:
        return {}
    return {k: hol_name(v) for y in years.values() for k, v in y.items()}


def hol_name(name):
    for a, b in HOL_ALIAS.items():
        name = name.replace(a, b)
    return name


# ---------- 근무 계산 (언제쉬어 app.js schShift와 같다) ----------
def rest_key(sch):
    return next((t["k"] for t in sch.get("types") or [] if t.get("rest")), "휴")


def is_rest(sch, k):
    return k == NONE_K or any(t.get("k") == k and t.get("rest") for t in sch.get("types") or [])


def shift(sch, d, hol):
    """그 날 근무 글자. '' 는 패턴 빈칸, NONE_K 는 근무 없음."""
    k = d.isoformat()
    o = (sch.get("overrides") or {}).get(k)
    if o:
        return o
    pat = sch.get("pattern") or [""]
    b = pat[(d - date.fromisoformat(sch["anchor"])).days % len(pat)]
    if sch.get("holRest") and not is_rest(sch, b) and k in hol:
        return rest_key(sch)
    return b


# ---------- 달 단위 정리 ----------
def month_add(y, m, n):
    i = y * 12 + m - 1 + n
    return i // 12, i % 12 + 1


def month_data(y, m, sch, memos, board, hol):
    """달력 한 장에 필요한 것. days: {date: {'shift', 'rest', 'hol', 'events': [글]}}"""
    first = date(y, m, 1)
    last = date(*month_add(y, m, 1), 1) - timedelta(days=1)
    days = {}
    for i in range(last.day):
        d = first + timedelta(days=i)
        k = shift(sch, d, hol) if sch else ""
        days[d] = {"shift": "" if k == NONE_K else k, "rest": bool(sch) and is_rest(sch, k),
                   "hol": hol.get(d.isoformat(), ""), "events": []}
    for mo in sorted(memos, key=lambda x: (x.get("date", ""), x.get("time") or "")):
        try:
            d = date.fromisoformat(mo.get("date", ""))
        except ValueError:
            continue
        if d in days and not (mo.get("todo") and mo.get("done")) and (mo.get("text") or "").strip():
            t = mo["text"].strip().splitlines()[0]
            days[d]["events"].append(f"{mo['time']} {t}" if mo.get("time") else t)
    for n in board:  # 날짜를 단 포스트잇은 달력에도 (앱의 boardOnDate)
        try:
            d = date.fromisoformat(n.get("date") or "")
        except ValueError:
            continue
        if d in days and not n.get("torn") and n.get("dateAuto", True):
            days[d]["events"].append(note_title(n))
    return {"year": y, "month": m, "days": days, "types": {t["k"]: t for t in (sch or {}).get("types") or []}}


def note_title(n):
    if n.get("type") == "list":
        return n.get("title") or "할 일"
    return (n.get("title") or (n.get("text") or "").strip().split("\n")[0] or "포스트잇")


def note_lines(n):
    """포스트잇 내용: [(글, 끝냄)]. 할 일 목록은 줄 순서(o)대로."""
    if n.get("type") == "list":
        ls = sorted((n.get("lines") or {}).values(), key=lambda l: l.get("o", 0))
        return [(l.get("x", ""), bool(l.get("d"))) for l in ls]
    return [(t, False) for t in (n.get("text") or "").split("\n")]


def ts_ms(v):
    """Firestore 시각 글('2026-12-04T02:25:15.270Z', UTC) → epoch ms. 모르면 0."""
    try:
        return int(datetime.strptime(str(v)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError:
        return 0


def memo_feed(memos, names=None):
    """달력 아래 메모 칸용: 가족 메모를 쓴 때(createdAt) 최근 것 먼저 [{'date', 'time', 'text'(첫 줄), 'who', 't'(ms)}].
    끝낸 할 일·빈 글은 뺀다(달력 칸과 같다). who는 지금 가족 이름(members), 없으면 쓸 때 이름(byName)."""
    out = []
    for mo in memos:
        text = (mo.get("text") or "").strip()
        if not text or (mo.get("todo") and mo.get("done")):
            continue
        try:
            d = date.fromisoformat(mo.get("date") or "")
        except ValueError:
            continue
        out.append({"date": d, "time": mo.get("time") or "", "text": text.splitlines()[0],
                    "who": (names or {}).get(mo.get("by")) or mo.get("byName") or "",
                    "t": ts_ms(mo.get("createdAt") or mo.get("updatedAt"))})
    return sorted(out, key=lambda x: (x["t"], x["date"]), reverse=True)


def board_month(board, y, m):
    """그 달 포스트잇(뗀 것 빼고), 최근 것 먼저."""
    mk = f"{y:04d}-{m:02d}"
    return sorted((n for n in board if n.get("mk") == mk and not n.get("torn")),
                  key=lambda n: -(n.get("t") or 0))


def load(fs, hid, uid):
    """Firestore에서 한 번에 읽기: (내 근무표 또는 None, 메모들, 포스트잇들, 가족 이름 {uid: 이름}).
    이름은 앱처럼 지금 이름을 쓴다(메모의 byName은 쓸 때 이름이라 예전 이름이 남아 있다)."""
    base = f"households/{hid}/"
    names = {m["_id"]: m.get("name") or "" for m in fs.docs(base + "members")}
    return fs.doc(base + "schedules/" + uid), fs.docs(base + "memos"), fs.docs(base + "board"), names


if __name__ == "__main__":  # 시험: python3 sin.py
    sch = {"pattern": ["주", "주", "야", "야", "휴", "휴"], "anchor": "2026-12-01", "holRest": True,
           "types": [{"k": "주", "rest": False}, {"k": "야", "rest": False}, {"k": "휴", "rest": True}],
           "overrides": {"2026-12-10": "당"}}
    hol = {"2026-12-25": "기독탄신일"}
    assert [shift(sch, date(2026, 12, d), hol) for d in range(1, 8)] == ["주", "주", "야", "야", "휴", "휴", "주"]
    assert shift(sch, date(2026, 11, 30), hol) == "휴"  # 시작일 앞쪽도 반복
    assert shift(sch, date(2026, 12, 10), hol) == "당"  # 바꾼 날
    assert shift(sch, date(2026, 12, 25), hol) == "휴"  # 25일은 '주'인데 공휴일 쉼
    assert shift(dict(sch, holRest=False), date(2026, 12, 25), hol) == "주"
    assert unwrap({"mapValue": {"fields": {"a": {"arrayValue": {"values": [{"stringValue": "x"}, {"integerValue": "3"}]}},
                                           "b": {"booleanValue": True}}}}) == {"a": ["x", 3], "b": True}
    memos = [{"date": "2026-12-04", "text": "치과", "time": "15:00"}, {"date": "2026-12-04", "text": "끝난 일", "todo": True, "done": True}]
    board = [{"mk": "2026-12", "type": "list", "title": "장보기", "date": "2026-12-18", "dateAuto": True,
              "lines": {"b": {"x": "계란", "d": True, "o": 1}, "a": {"x": "우유", "d": False, "o": 0}}, "t": 2},
             {"mk": "2026-12", "type": "note", "text": "뗀 것", "torn": True, "t": 3},
             {"mk": "2027-01", "type": "note", "text": "다음 달", "t": 1}]
    md = month_data(2026, 12, sch, memos, board, hol)
    assert md["days"][date(2026, 12, 4)]["events"] == ["15:00 치과"]
    assert md["days"][date(2026, 12, 18)]["events"] == ["장보기"]
    assert md["days"][date(2026, 12, 5)]["rest"] and md["days"][date(2026, 12, 25)]["hol"] == "기독탄신일"
    assert [note_title(n) for n in board_month(board, 2026, 12)] == ["장보기"]
    assert note_lines(board[0]) == [("우유", False), ("계란", True)]
    assert month_add(2026, 12, 1) == (2027, 1) and month_add(2026, 1, -2) == (2025, 11)
    assert hol_name("기독탄신일") == "성탄절" and hol_name("대체공휴일(기독탄신일)") == "대체공휴일(성탄절)"
    assert hol_name("설날") == "설날"
    assert ts_ms("2026-12-04T02:25:15.270Z") == 1796351115000 and ts_ms(None) == 0
    feed = memo_feed([{"date": "2026-12-11", "text": "김장\n자세히", "by": "u1", "byName": "옛이름", "createdAt": "2026-12-04T01:00:00Z"},
                      {"date": "2026-12-28", "text": "치과", "time": "15:00", "by": "u2", "createdAt": "2026-12-04T02:00:00Z"},
                      {"date": "2026-12-01", "text": "끝낸 일", "todo": True, "done": True, "createdAt": "2026-12-04T03:00:00Z"},
                      {"date": "", "text": "날짜 없음"}], {"u1": "남편"})
    assert [(x["text"], x["who"], x["time"]) for x in feed] == [("치과", "", "15:00"), ("김장", "남편", "")]
    print("ok")

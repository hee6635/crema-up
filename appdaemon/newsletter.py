"""키즈노트 월 소식지(반 공지 사진) → 날짜별 식단·행사 (crema 앱이 쓴다).

새 소식지가 올라오면 한 번만 읽어 data_dir/newsletter-<공지id>.json에 둔다.
- 식단표: 주황색 '일 자' 줄을 찾아 한 주씩 자르고 2배로 키워 무료 비전 모델(OpenRouter)에 보낸다.
  표 위 머리글(시설명·작성자)과 아래 원산지 표는 보내지 않는다.
- 가정통신문: 맨 위 머리글(원 이름·담당자·전화번호)을 잘라내고 보낸다.
- 다른 사진(계획안·부모교육 등)은 보내지 않는다. 계획안에는 반 이름이 있다.
- 읽은 메뉴 이름은 키즈노트 식단 기록에 있는 말로 고친다 (비전 모델이 '우유'를 '무유'로 읽는 일이 있다).
- 연령·반 거르기("7세만", 반마다 다른 날짜)는 결과를 받은 뒤 집에서 한다. 반 이름은 보내지 않는다.
외부 패키지는 Pillow만 쓴다.
"""
import base64
import glob
import io
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

from PIL import Image

KST = timezone(timedelta(hours=9))
VISION_MODELS = ["google/gemma-4-31b-it:free", "google/gemma-4-26b-a4b-it:free"]
FALLBACK_MODELS = ["nvidia/nemotron-3.5-super-vl:free"]
# 동그라미 숫자(식단표의 알레르기 번호)
CIRCLED = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in (
    (0x2460, 0x24FF), (0x2776, 0x2793), (0x3251, 0x325F), (0x32B1, 0x32BF))) + "]")
LETTER_TOP = 0.115  # 가정통신문 머리글(원 이름·담당자·전화번호) 높이 비율

WEEK_PROMPT = """이 사진은 유치원 <YEAR>년 <MONTH>월 식단표에서 한 주(월~금) 부분만 자른 것이다.
맨 왼쪽 칸은 줄 이름이다: '일 자'(날짜와 요일), '오전간식', '점심', '오후간식', 영양 수치.
그 오른쪽에 날짜 칸이 5개 있다.<DAYS> 칸마다 읽어서 JSON으로 출력해라.
{"days": [{"day": 1, "label": "두부데이", "morning": ["영양닭죽"], "lunch": ["흑미밥", "쇠고깃국"], "afternoon": ["찐고구마", "우유"], "note": ""}]}
- day: 날짜 칸 맨 위의 숫자. 날짜가 없는 칸(식단 안내 글)은 빼라.
- label: 날짜 옆에 '_두부데이'처럼 붙은 이름. 없으면 빈 문자열.
- 메뉴 이름 뒤의 동그라미 숫자(①②③… 알레르기 번호)는 빼라. 영양 수치 줄도 빼라.
- '찐고구마/우유'처럼 '/'로 나뉜 것은 따로 나눠라.
- 그림으로 채워진 칸(휴일·방학)은 메뉴를 빈 배열로 두고, note에 그 칸이나 날짜에 적힌 글(예: '성탄절', '겨울방학')을 넣어라.
- 보이는 글자를 한 글자씩 그대로 옮겨라. 모르는 메뉴라도 비슷한 말로 바꾸거나 지어내지 마라.
다른 말 없이 JSON 객체 하나만 출력해라."""

LETTER_PROMPT = """이 사진들은 유치원 가정통신문이다(<YEAR>년 <MONTH>월호). 학부모가 챙겨야 할 일정과 준비물을 날짜별로 뽑아 JSON으로 출력해라.
{"items": [{"date": "12/4", "end": "", "text": "깍두기 담그기 체험", "bring": ["앞치마", "머릿수건"], "wear": "편한 복장", "for": "", "kind": "행사"}]}
- date: 'M/D' 형식. 기간이면 시작일을 쓰고 end에 끝날을 써라. 날짜가 없는 안내는 빼라.
- text: 무엇인지 18자 이내로.
- bring: 아이 편에 보내야 할 물건. 글에 '보내주세요', '챙겨', '지참'으로 적힌 물건을 빠짐없이 넣어라(예: '앞치마와 머릿수건 보내주세요' → ["앞치마", "머릿수건"], '개인간식(과자1, 음료1)' → ["과자 1개", "음료 1개"]). 없으면 빈 배열.
- wear: 복장 안내(예: '편한 복장'). 없으면 빈 문자열.
- for: 특정 연령이나 반만 해당하면 적힌 그대로 써라(예: '7세', '해님·달님·별님'). 모두 해당하면 빈 문자열.
- kind: 행사, 방학, 휴원, 개학, 제출, 납부, 기타 중 하나.
- 같은 날 행사가 여럿이면 따로 써라. 반마다 날짜가 다르면 날짜별로 따로 써라.
- 원아모집 홍보, 안전교육 주제처럼 날짜가 없는 일반 안내는 빼라. 지어내지 마라.
다른 말 없이 JSON 객체 하나만 출력해라."""


# ---------- 보관함 읽기 ----------

def kst_date(value):
    """'2026-11-30T05:51:05Z'(UTC) → 한국 날짜. '2026-11-30'은 그대로."""
    s = str(value or "").strip()
    try:
        if len(s) == 10:
            return date.fromisoformat(s)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (dt.astimezone(KST) if dt.tzinfo else dt).date()
    except ValueError:
        return None


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def newsletters(archive):
    """제목에 '소식지'가 든 공지들: [(meta, 폴더)], 최근 것부터."""
    found = []
    for path in glob.glob(os.path.join(archive, "centers", "*", "notices", "*", "meta.json")):
        meta = load_json(path)
        if isinstance(meta, dict) and "소식지" in str(meta.get("title") or ""):
            found.append((meta, os.path.dirname(path)))
    return sorted(found, key=lambda x: str(x[0].get("created") or ""), reverse=True)


def issue_month(meta):
    """'12월 ○○소식지'(11/30에 올림) → (2026, 12). 모르면 None."""
    m = re.search(r"(\d{1,2})\s*월", str(meta.get("title") or ""))
    posted = kst_date(meta.get("created"))
    if not m or not posted or not 1 <= int(m.group(1)) <= 12:
        return None
    month = int(m.group(1))
    year = posted.year + (1 if month < posted.month - 6 else 0) - (1 if month > posted.month + 6 else 0)
    return year, month


def daily_items(value):
    """키즈노트 식단 칸('수수밥\\n조갯살맑은국', 2025년 중반까지는 '흑미밥.뭇국.깍두기') → 목록. 괄호 속 안내는 뺀다."""
    out = []
    text = re.sub(r"\s*\([^)]*\)\s*", " ", str(value or ""))
    for line in re.split(r"[\r\n]+|\s*\.\s*", text):
        line = line.strip()
        if line:
            out.append(line)
    return out


def daily_menu(archive, day):
    """키즈노트에 그날 올라온 실제 식단 (보통 그날 12~13시). 없으면 None."""
    for path in glob.glob(os.path.join(archive, "centers", "*", "menus", f"{day.isoformat()}_*", "meta.json")):
        m = load_json(path)
        if isinstance(m, dict):
            got = {"morning": daily_items(m.get("morning_snack")), "lunch": daily_items(m.get("lunch")),
                   "afternoon": daily_items(m.get("afternoon_snack"))}
            if any(got.values()):
                return got
    return None


def recent_posts(archive, today, days):
    """최근 days일 안의 공지·알림장 글: [(올린 날, '공지'|'알림장', 본문)]. 소식지 공지는 뺀다."""
    out = []
    for source, parts in (("공지", ("centers", "*", "notices", "*")), ("알림장", ("children", "*", "reports", "*"))):
        for folder in glob.glob(os.path.join(archive, *parts)):
            meta = load_json(os.path.join(folder, "meta.json"))
            if not isinstance(meta, dict) or "소식지" in str(meta.get("title") or ""):
                continue
            posted = kst_date(meta.get("date_written") or meta.get("created"))
            if not posted or not 0 <= (today - posted).days <= days:
                continue
            try:
                with open(os.path.join(folder, "note.txt"), encoding="utf-8") as f:
                    out.append((posted, source, f.read()))
            except OSError:
                continue
    return sorted(out, key=lambda x: x[0])


# ---------- 사진 고르기·자르기 ----------

def is_orange(p):
    r, g, b = p[:3]
    return r > 220 and 150 < g < 215 and b < 190 and r - b > 50


def orange_runs(img):
    """가로로 절반 넘게 주황색인 줄들의 [시작, 끝] (식단표의 '일 자' 줄)."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    need = (w // 4) * 0.5
    runs = []
    for y in range(h):
        if sum(1 for x in range(0, w, 4) if is_orange(px[x, y])) > need:
            if runs and runs[-1][1] == y - 1:
                runs[-1][1] = y
            else:
                runs.append([y, y])
    return runs


def week_strips(img):
    """한 주씩 (위, 아래) 픽셀 범위. 원산지 표처럼 낮은 칸은 뺀다."""
    runs = orange_runs(img)
    h = img.size[1]
    return [(max(0, a[0] - 1), b[0] + 1) for a, b in zip(runs, runs[1:]) if b[0] - a[0] >= h * 0.1]


def pick_images(meta, folder):
    """사진 원래 이름으로 고른다: (식단표 경로 또는 None, [가정통신문 경로...])."""
    menu, letters, others = None, [], []
    for a in meta.get("_local_attachments") or []:
        if a.get("kind") != "image" or not a.get("file"):
            continue
        name, path = str(a.get("original_name") or ""), os.path.join(folder, a["file"])
        if "식단" in name and menu is None:
            menu = path
        elif "통신문" in name:
            letters.append(path)
        else:
            others.append(path)
    if menu is None:  # 이름으로 못 찾으면 주황색 줄 모양으로 찾는다 (집에서 본다, 밖으로 보내지 않음)
        for path in others:
            try:
                with Image.open(path) as im:
                    if len(week_strips(im)) >= 4:
                        menu = path
                        break
            except OSError:
                continue
    return menu, letters


def month_weeks(year, month):
    """그달의 주마다 평일 날짜: [[1, 2, 3, 4], [7, 8, 9, 10, 11], ...]"""
    first = date(year, month, 1)
    monday = first - timedelta(days=first.weekday())
    weeks = []
    while monday <= first or monday.month == month:
        days = [d.day for d in (monday + timedelta(days=i) for i in range(5)) if d.month == month]
        if days:
            weeks.append(days)
        monday += timedelta(days=7)
    return weeks


def image_part(img):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=92)
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}}


# ---------- 모델에 묻기 ----------

def ask(content, api_key, models, timeout=180):
    body = {"models": list(models)[:3], "temperature": 0, "messages": [{"role": "user", "content": content}]}
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}", "X-Title": "crema-up"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.load(r)
    if not out.get("choices"):
        raise RuntimeError(f"응답 없음: {str(out.get('error'))[:200]}")
    return out.get("model") or "", out["choices"][0]["message"]["content"] or ""


def ask_json(content, api_key, models, fallback, tries=4, wait=45):
    """무료 모델이 붐비면(429) 기다렸다 다시 묻는다. 끝내 안 되면 fallback 모델에 한 번 묻는다."""
    last = None
    for i in range(tries + 1):
        use = models if i < tries else fallback
        if not use:
            break
        try:
            model, text = ask(content, api_key, use)
            m = re.search(r"\{.*\}", text, re.S)
            return model, json.loads(m.group(0) if m else text)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
        except Exception as e:  # 시간 초과, JSON이 아닌 답 등
            last = f"{type(e).__name__}: {e}"
        if i < tries:
            time.sleep(wait)
    raise RuntimeError(f"모델 응답 실패 ({last})")


# ---------- 메뉴 이름 고치기 ----------

def jamo(s):
    out = []
    for ch in s:
        c = ord(ch) - 0xAC00
        if 0 <= c < 11172:
            out += [c // 588, 19 + c % 588 // 28, 40 + c % 28]
        else:
            out.append(ch)
    return tuple(out)


def distance(a, b, limit):
    """편집 거리. limit을 넘으면 limit + 1."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def menu_vocab(archive):
    """키즈노트 식단 기록에 나온 메뉴 이름 → 자모."""
    words = set()
    for path in glob.glob(os.path.join(archive, "centers", "*", "menus", "*", "meta.json")):
        m = load_json(path)
        if not isinstance(m, dict):
            continue
        for key in ("morning_snack", "lunch", "afternoon_snack"):
            for w in daily_items(m.get(key)):
                words.add(w)
                words.update(p.strip() for p in re.split(r"[/+&]", w) if len(p.strip()) >= 2)
    return {w: jamo(w) for w in words}


# 끝 글자만 이것끼리 다르면 다른 음식이다 (두부된장죽 ≠ 두부된장국)
DISH_END = set("죽국탕밥떡전찜면빵즙")


def fix_word(w, vocab, cache, loose=True):
    """기록에 없는 이름이면 자모 1~몇 개만 다른 기록 속 이름으로 고친다. 후보가 둘 이상이면 그대로 둔다.
    loose=False(Gemma가 읽은 것)면 자모 1개 차이만 고친다. Gemma는 틀릴 때 글자 하나를 통째로 바꿔 읽어서
    (우엉→우무) 넓게 고치면 엉뚱한 기록 속 이름(어묵볶음)이 된다."""
    if not vocab or w in vocab:
        return w
    if w not in cache:
        jw = jamo(w)
        limit = max(1, len(jw) // 5) if loose else 1
        best, best_d, tie = w, limit + 1, False
        for v, jv in vocab.items():
            d = distance(jw, jv, limit)
            if d < best_d:
                best, best_d, tie = v, d, False
            elif d == best_d and d <= limit:
                tie = True
        if len(best) == len(w) > 1 and best[:-1] == w[:-1] and best[-1] in DISH_END and w[-1] in DISH_END:
            tie = True
        cache[w] = best if best_d <= limit and not tie else w
    return cache[w]


# ---------- 정리 ----------

def clean_item(s):
    return re.sub(r"\s+", " ", CIRCLED.sub("", str(s or ""))).strip(" ,/")


def clean_label(s):
    """'_두부데이' → '두부데이'. 모델이 날짜·요일('(월)', '12/7(월)')을 넣으면 지운다."""
    s = re.sub(r"[(\[]\s*[월화수목금토일]\s*(?:요일)?\s*[)\]]", "", clean_item(s))
    s = re.sub(r"\d{1,2}\s*[/.월]\s*\d{1,2}\s*일?|^\d{1,2}(?=[_\s(]|$)", "", s.strip()).strip(" _-·.,")
    return "" if re.fullmatch(r"[월화수목금토일]?(?:요일)?", s) else s


def split_items(values):
    out = []
    for v in values or []:
        for part in re.split(r"\s*/\s*", str(v)):
            part = clean_item(part)
            if part:
                out.append(part)
    return out


def join_sauce(items):
    """'등심돈까스', '소스' → '등심돈까스+소스' (식단표에 '+소스'로 붙어 있던 것을 모델이 나눴을 때)."""
    out = []
    for x in items:
        if out and x.endswith("소스"):
            out[-1] += "+" + x
        else:
            out.append(x)
    return out


def to_date(md, year, month):
    """'12/4'·'1월 11일' → date. 소식지 달과 6개월 넘게 차이 나면 해를 넘긴 것으로 본다."""
    m = re.match(r"\s*(\d{1,2})\s*(?:/|\.|월)\s*(\d{1,2})", str(md or ""))
    if not m:
        return None
    mo, d = int(m.group(1)), int(m.group(2))
    y = year + (1 if mo < month - 6 else 0) - (1 if mo > month + 6 else 0)
    try:
        return date(y, mo, d)
    except ValueError:
        return None


def assemble_menu(parts, year, month, vocab):
    menu, caches = {}, {True: {}, False: {}}
    nxt = date(year + month // 12, month % 12 + 1, 1)
    weak = weak_parts({"parts": parts})
    for key in sorted(k for k in parts if k.startswith("week")):
        expect, loose = parts[key].get("expect"), key in weak
        for d in parts[key].get("days") or []:
            try:
                day = int(d.get("day"))
                when = date(year, month, day)
            except (TypeError, ValueError):
                continue
            if when >= nxt or when.weekday() > 4 or (expect and day not in expect):
                continue
            fix = lambda xs: join_sauce([fix_word(x, vocab, caches[loose], loose) for x in split_items(xs)])
            menu[str(day)] = {"label": clean_label(d.get("label")), "morning": fix(d.get("morning")),
                              "lunch": fix(d.get("lunch")), "afternoon": fix(d.get("afternoon")),
                              "note": clean_item(d.get("note"))}
    return menu


def assemble_events(items, year, month):
    out = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        start = to_date(it.get("date"), year, month)
        if not start or not clean_item(it.get("text")):
            continue
        end = to_date(it.get("end"), year, month)
        out.append({"date": start.isoformat(), "end": end.isoformat() if end and end > start else "",
                    "text": clean_item(it.get("text")),
                    "bring": [b for b in (clean_item(x) for x in it.get("bring") or []) if b],
                    "wear": clean_item(it.get("wear")), "for": clean_item(it.get("for")),
                    "kind": clean_item(it.get("kind"))})
    return out


def kid_age_on(day, age, age_year):
    """age_year 학년도(3월 시작)에 age세(반 기준)였던 아이가 day에 몇 세반인지. 모르면 None."""
    try:
        school_year = day.year if day.month >= 3 else day.year - 1
        return int(age) + school_year - int(age_year or school_year)
    except (TypeError, ValueError):
        return None


# '7세만', '만3세', '5~7세반'. '물티슈 2세트', '12/24 세족식'은 나이가 아니다.
AGES = re.compile(r"(만\s*)?(?<![\d/.])(\d{1,2}(?:\s*[~∼\-·,、]\s*\d{1,2})*)세"
                  r"(?=반|만|유아|아이|친구|어린이|이상|이하|[\s()\[\],·]|$)")


def ages_in(text):
    """'7세만' → [(False, 7)], '만3세' → [(True, 3)], '5~7세' → [(False, 5), (False, 6), (False, 7)]."""
    out = []
    for man, group in AGES.findall(str(text or "")):
        nums = [int(n) for n in re.findall(r"\d{1,2}", group)]
        if re.search(r"[~∼\-]", group) and len(nums) == 2 and nums[0] < nums[1]:
            nums = list(range(nums[0], nums[1] + 1))
        out += [(bool(man.strip()), n) for n in nums]
    return out


def age_ok(text, age):
    """글에 나이가 적혀 있으면 우리 아이 나이(한국식, 만 나이는 2를 더해 맞춘다)가 그중에 있는지."""
    ages = ages_in(text)
    return not ages or age is None or any(n == (age - 2 if man else age) for man, n in ages)


def for_kid(event, age, class_name):
    """'7세', '만3세', '해님·달님·별님'처럼 대상이 정해진 행사가 우리 아이 것인지."""
    who = event.get("for") or ""
    if not who:
        return True
    if class_name and class_name in who:
        return True
    if ages_in(who):
        return age_ok(who, age)
    return not class_name  # 다른 반들만 적혀 있다


def class_names(archive):
    """키즈노트 반 공지(meta.json의 cls·class_name)에 적힌 반 이름들, 최근 공지 것부터.
    새 학년에 반이 바뀌면 새 반의 공지가 들어오면서 새 이름이 맨 앞에 온다."""
    found = []
    for path in glob.glob(os.path.join(archive, "centers", "*", "notices", "*", "meta.json")):
        m = load_json(path)
        if isinstance(m, dict) and m.get("cls") and str(m.get("class_name") or "").strip():
            found.append((str(m.get("created") or ""), str(m["class_name"]).strip()))
    return list(dict.fromkeys(n for _, n in sorted(found, reverse=True)))


def read_parts(meta, folder, year, month, skip=(), log=print):
    """보낼 부분들을 차례로 만든다: (key, content, expect). 식단표는 주마다 'week0'…, 가정통신문은 'letters' 한 번.
    skip에 든 부분은 사진을 자르지도 않는다."""
    menu_path, letter_paths = pick_images(meta, folder)
    if menu_path:
        with Image.open(menu_path) as img:
            img.load()
            strips = week_strips(img)
            weeks = month_weeks(year, month)
            if not strips:
                log("식단표에서 주 칸(주황색 '일 자' 줄)을 찾지 못함")
            for i, (top, bottom) in enumerate(strips):
                if f"week{i}" in skip:
                    continue
                expect = weeks[i] if len(strips) == len(weeks) else None
                crop = img.crop((0, top, img.size[0], bottom))
                crop = crop.resize((crop.size[0] * 2, crop.size[1] * 2), Image.LANCZOS)
                days = f" 이 주의 날짜는 {', '.join(str(d) for d in expect)}일이다." if expect else ""
                text = WEEK_PROMPT.replace("<YEAR>", str(year)).replace("<MONTH>", str(month)).replace("<DAYS>", days)
                yield f"week{i}", [{"type": "text", "text": text}, image_part(crop)], expect, f"식단 {i + 1}/{len(strips)}주"
    else:
        log("소식지에서 식단표 사진을 찾지 못함")
    if letter_paths and "letters" not in skip:
        content = [{"type": "text", "text": LETTER_PROMPT.replace("<YEAR>", str(year)).replace("<MONTH>", str(month))}]
        for path in letter_paths[:4]:
            with Image.open(path) as im:
                w, h = im.size
                content.append(image_part(im.crop((0, int(h * LETTER_TOP), w, h))))
        yield "letters", content, None, f"가정통신문 {len(letter_paths)}장"


def make_part(key, model, data, expect):
    if key == "letters":
        return {"model": model, "items": data.get("items") or []}
    return {"model": model, "days": data.get("days") or [], "expect": expect}


def read_issue(meta, folder, archive, api_key, models=None, fallback=None, prev=None, save=None, log=print):
    """소식지 하나를 읽는다. prev(읽다 만 결과)가 있으면 끝난 부분은 건너뛴다. 부분마다 save(res)로 저장."""
    ym = issue_month(meta)
    if not ym:
        raise RuntimeError("제목에서 몇 월호인지 알 수 없음")
    year, month = ym
    models = models or VISION_MODELS
    fallback = FALLBACK_MODELS if fallback is None else fallback
    res = dict(prev or {})
    res.update(notice_id=str(meta.get("id")), year=year, month=month, posted=str(kst_date(meta.get("created")) or ""))
    parts = res.setdefault("parts", {})
    for key, content, expect, what in read_parts(meta, folder, year, month, skip=set(parts), log=log):
        model, data = ask_json(content, api_key, models, fallback)
        parts[key] = make_part(key, model, data, expect)
        log(f"소식지 {month}월 {what} 읽음 ({model})")
        if save:
            save(res)
    assemble(res, archive)
    res["done"] = True
    return res


def weak_parts(res, fallback=None):
    """대신 모델(fallback)로 읽은 부분들. 이 모델은 글자를 자주 틀려서 나중에 첫 모델로 다시 읽어 본다."""
    names = {str(m).split(":")[0] for m in (FALLBACK_MODELS if fallback is None else fallback)}
    return {k for k, p in (res.get("parts") or {}).items() if str(p.get("model") or "").split(":")[0] in names}


def upgrade(res, meta, folder, archive, api_key, models=None, fallback=None, log=print):
    """대신 모델로 읽은 부분을 첫 모델들로 한 번씩만 다시 읽어 본다(붐비면 다음 차례에). 고친 게 있으면 True."""
    weak = weak_parts(res, fallback)
    parts = res.get("parts") or {}
    changed = False
    for key, content, expect, what in read_parts(meta, folder, res["year"], res["month"],
                                                 skip=set(parts) - weak, log=lambda *a, **k: None):
        if key not in weak:
            continue
        try:
            model, data = ask_json(content, api_key, models or VISION_MODELS, [], tries=1, wait=0)
        except RuntimeError:
            continue  # 아직 붐빈다
        parts[key] = make_part(key, model, data, expect)
        changed = True
        log(f"소식지 {res['month']}월 {what} 다시 읽음 ({model})")
    if changed:
        assemble(res, archive)
    return changed


# 정리 규칙(이름 고치기·라벨 등)을 바꾸면 올린다. 읽어 둔 소식지는 사진을 다시 보내지 않고 parts로 다시 정리한다.
ASSEMBLE_V = 4


def assemble(res, archive):
    parts = res.get("parts") or {}
    res["menu"] = assemble_menu(parts, res["year"], res["month"], menu_vocab(archive))
    res["events"] = assemble_events((parts.get("letters") or {}).get("items"), res["year"], res["month"])
    res["v"] = ASSEMBLE_V
    return res


def menu_for(issues, day):
    for res in issues:
        if res.get("year") == day.year and res.get("month") == day.month:
            m = (res.get("menu") or {}).get(str(day.day))
            if m:
                return m
    return None

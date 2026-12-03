"""크레마 사운드업 대시보드용 흑백 PNG를 만든다 (AppDaemon 앱).

시계/날짜는 크레마 앱이 직접 그리므로 여기서는 그리지 않는다.
그림 네 장: crema.png(날씨 + 유치원 한 줄), crema_kidsnote.png(유치원 알림), crema_menu.png(오늘·내일 식단),
crema_school.png(학교 급식·학사일정은 나이스, 알림장은 하이클래스. school 설정이 있을 때만).
알림장은 집 PC가 하이클래스에서 읽어 이름을 가린 뒤 data_dir/hiclass.json에 넣어 준다(로그인은 PC 크롬에만 있다).
render*()는 HA와 무관한 순수 함수라 로컬에서 바로 시험할 수 있다 (맨 아래 __main__).
"""
import glob
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

import digest
import neis
import newsletter

try:
    import hassapi as hass
    Base = hass.Hass
except ImportError:  # 로컬 시험용
    Base = object

TZ = ZoneInfo("Asia/Seoul")
W, H = 758, 740  # 메인: 크레마 앱의 시계 아래 남는 영역. 앱이 FIT_CENTER로 맞추므로 대략이면 된다.
HF = 980  # 메인 밖 페이지: 앱이 시계를 숨겨 그림이 화면(758×1024)을 맨 아래 상태줄만 빼고 다 쓴다.
BLACK, DARK, GRAY, WHITE = 0, 80, 150, 255
ARCHIVE = "/homeassistant/.storage/kr_kidsnote_kit/archive"
# 학교 알림장: 최근 며칠 안에 올라온 글을, 상세 페이지에 적어도 몇 줄(유치원 알림이 남긴 자리만큼 더).
NOTE_DAYS, NOTE_LINES = 7, 10
# 메인 '준비물' 줄에서 알림이 아니라 준비물로 볼 말
BRING = re.compile(r"준비물|챙겨|지참|가져오|가지고 오|준비하")

COND = {
    "sunny": "맑음", "clear-night": "맑음", "partlycloudy": "구름많음", "cloudy": "흐림",
    "rainy": "비", "pouring": "강한 비", "snowy": "눈", "snowy-rainy": "비/눈",
    "fog": "안개", "hail": "우박", "lightning": "번개", "lightning-rainy": "뇌우",
    "windy": "바람", "windy-variant": "바람", "exceptional": "특이",
}
AIR = {"good": "좋음", "fair": "보통", "poor": "나쁨", "very_poor": "매우나쁨"}
DAYS = "월화수목금토일"
# 소식지 일정 이름에서 공지 문장과 맞춰 볼 낱말을 뽑을 때 뺄 흔한 말
COMMON = {"체험", "행사", "활동", "교육", "놀이", "수업", "참여", "안내", "진행", "실시", "견학", "발표", "공연",
          "만들기", "어린이", "유치원", "가정", "부모", "학부모", "원아", "모집", "신청", "제출", "납부", "우리"}


def font(path, size, bold=False):
    f = ImageFont.truetype(path, size)
    try:  # 가변 폰트(Noto Sans KR[wght])면 굵기 지정, 일반 폰트면 그대로
        f.set_variation_by_axes([700 if bold else 400])
    except OSError:
        pass
    return f


def num(v, digits=0):
    try:
        return f"{float(v):.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def local(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(TZ)
    except ValueError:
        return None


def wrap(g, text, f, width):
    """글자 단위 줄바꿈 (한글은 띄어쓰기가 적어 단어 단위로는 넘친다)."""
    lines, cur = [], ""
    for ch in text:
        if g.textlength(cur + ch, font=f) > width:
            lines.append(cur)
            cur = ch.lstrip()
        else:
            cur += ch
    return lines + [cur] if cur else lines


def pack(g, items, f, width, sep=" · "):
    """메뉴·준비물 이름이 줄 사이에서 잘리지 않게 이름 단위로 줄을 채운다."""
    lines, cur = [], ""
    for it in items:
        cand = cur + sep + it if cur else it
        if g.textlength(cand, font=f) <= width:
            cur = cand
            continue
        if cur:
            lines.append(cur)
        parts = wrap(g, it, f, width) or [it]
        lines += parts[:-1]
        cur = parts[-1]
    return lines + [cur] if cur else lines


def fit(g, text, f, width):
    """한 줄에 안 들어가면 끝을 …로 줄인다."""
    if g.textlength(text, font=f) <= width:
        return text
    while text and g.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text + "…"


def day_label(d, today):
    if d == today:
        return "오늘"
    if d == today + timedelta(days=1):
        return "내일"
    return f"{d.month}/{d.day} {DAYS[d.weekday()]}"


def span_label(start, end, today):
    """일정 날짜 칸: 하루면 day_label(), 며칠이면 '12/16~17'(달이 바뀌면 '12/28~1/8')."""
    if not end:
        return day_label(start, today)
    return f"{start.month}/{start.day}~" + (f"{end.day}" if end.month == start.month else f"{end.month}/{end.day}")


def next_school_day(today):
    d = today + timedelta(days=1)
    while d.weekday() > 4:
        d += timedelta(days=1)
    return d


def render(d, font_path, now=None, teaser="", chip=None):
    """d: 상태값 dict (collect() 참고). 맨 아래: chip(main_items()의 첫 항목에 'i', 'n'을 붙인 것)이 있으면
    '준비물' 줄과 '1/N 상세 ▶', 없으면 teaser 한 줄(다음 일정). 흑백 Image를 돌려준다."""
    now = now or datetime.now(TZ)
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)

    def line(y):
        g.rectangle([24, y, W - 24, y + 2], fill=BLACK)

    # 1) 현재 날씨
    y = 10
    g.text((24, y), f"{num(d.get('temp'), 1)}°", font=F(110, True), fill=BLACK)
    cond = COND.get(d.get("condition"), d.get("condition") or "-")
    rain = d.get("rain_1h")
    g.text((420, y + 20), cond, font=F(48, True), fill=BLACK)
    g.text((420, y + 85), f"체감 {num(d.get('feels'), 1)}°", font=F(30), fill=DARK)
    sub = f"습도 {num(d.get('humidity'))}%  바람 {num(d.get('wind'))}km/h"
    if rain not in (None, "", "0", "0.0", "unknown", "unavailable"):
        sub += f"  강수 {rain}mm"
    g.text((24, y + 150), sub, font=F(28), fill=DARK)
    y += 200
    line(y)

    # 2) 미세먼지 + 실내
    y += 14
    g.text((24, y), f"미세먼지 {AIR.get(d.get('air'), '-')}", font=F(36, True), fill=BLACK)
    g.text((24, y + 48), f"PM10 {num(d.get('pm10'))} · PM2.5 {num(d.get('pm25'))}", font=F(26), fill=DARK)
    g.text((420, y), "실내", font=F(36, True), fill=BLACK)
    g.text((420, y + 48), f"{num(d.get('in_temp'), 1)}° · {num(d.get('in_hum'))}%", font=F(26), fill=DARK)
    y += 100
    line(y)

    # 3) 시간별 예보: 앞으로 3시간 간격 6칸
    y += 12
    hourly = [h for h in (d.get("hourly") or []) if (local(h.get("datetime")) or now) >= now.replace(minute=0, second=0, microsecond=0)]
    cols = hourly[0:18:3][:6]
    cw = (W - 48) / 6
    for i, h in enumerate(cols):
        x = 24 + i * cw + cw / 2
        t = local(h.get("datetime"))
        for text, size, bold, dy, fill in (
            (f"{t.hour}시" if t else "-", 24, False, 0, DARK),
            (COND.get(h.get("condition"), "-"), 24, True, 34, BLACK),
            (f"{num(h.get('temperature'))}°", 34, True, 68, BLACK),
            (f"{num(h.get('precipitation_probability'))}%", 22, False, 112, GRAY),
        ):
            g.text((x, y + dy), text, font=F(size, bold), fill=fill, anchor="mt")
    y += 150
    line(y)

    # 4) 일별 예보: 오늘 포함 4일 (아래 한 줄이 있으면 줄 간격을 줄이고, 준비물 줄(두 줄)이 있으면 3일)
    y += 12
    row, size = (36, 27) if chip else ((38, 28) if teaser else (48, 30))
    for day in (d.get("daily") or [])[:3 if chip else 4]:
        t = local(day.get("datetime"))
        name = "오늘" if t and t.date() == now.date() else (DAYS[t.weekday()] if t else "-")
        g.text((40, y), name, font=F(size, True), fill=BLACK)
        g.text((150, y), COND.get(day.get("condition"), "-"), font=F(size), fill=BLACK)
        g.text((430, y), f"{num(day.get('templow'))}° / {num(day.get('temperature'))}°", font=F(size, True), fill=BLACK)
        g.text((W - 40, y), f"{num(day.get('precipitation_probability'))}%", font=F(size - 4), fill=GRAY, anchor="ra")
        y += row

    # 5) 준비물 줄 (자세한 건 다음 페이지) 또는 다음 일정 한 줄
    if chip:
        y += 4
        g.rectangle([24, y, W - 24, y + 1], fill=GRAY)
        draw_chip(g, F, chip, y + 10)
    elif teaser:
        y += 4
        g.rectangle([24, y, W - 24, y + 1], fill=GRAY)
        g.text((24, y + 10), fit(g, teaser, F(28, True), W - 48), font=F(28, True), fill=BLACK)

    # 6) 바닥: 해 + 갱신 시각
    rise, sset = local(d.get("sunrise")), local(d.get("sunset"))
    foot = f"일출 {rise:%H:%M}  일몰 {sset:%H:%M}" if rise and sset else ""
    g.text((24, H - 36), foot, font=F(22), fill=GRAY)
    g.text((W - 24, H - 36), f"{now:%H:%M} 갱신", font=F(22), fill=GRAY, anchor="ra")
    return img


def draw_chip(g, F, c, y):
    """메인 화면 '준비물' 줄: 검은 칸 [준비물] + 글 + (출처), 그 아래 '1/3 상세 ▶'(다음 페이지에 전부)."""
    tag_f, f, src_f = F(22, True), F(28, True), F(26)
    tw = g.textlength(c["tag"], font=tag_f)
    g.rounded_rectangle([24, y, 24 + tw + 24, y + 36], radius=6, fill=BLACK)
    g.text((36, y + 18), c["tag"], font=tag_f, fill=WHITE, anchor="lm")
    x = 24 + tw + 24 + 12
    src = f" ({c['src']})"
    text = fit(g, c["text"], f, W - 24 - x - g.textlength(src, font=src_f))
    g.text((x, y + 18), text, font=f, fill=BLACK, anchor="lm")
    g.text((x + g.textlength(text, font=f), y + 18), src, font=src_f, fill=DARK, anchor="lm")
    g.text((24, y + 46), f"{c['i']}/{c['n']} 상세 ▶", font=F(24), fill=DARK)


def section(g, F, title, y, label="", fill=GRAY):
    """메인 밖 페이지의 큰 제목 + 오른쪽 작은 출처 + 굵은 줄. 그 아래 첫 줄의 y를 돌려준다."""
    g.text((24, y), title, font=F(40, True), fill=BLACK)
    if label:
        g.text((W - 24, y + 16), label, font=F(22), fill=fill, anchor="ra")
    g.rectangle([24, y + 60, W - 24, y + 63], fill=BLACK)
    return y + 78


def draw_kids(g, F, items, today, y, bottom):
    """유치원 알림 줄들. items: [{'day': date|None, 'end': date|None, 'text', 'bring': [...], 'note'}] (날짜순).
    날짜 칸 + 일정(괄호 안에 note), 그 아래 '□ 준비물'. 날짜 없는 것은 '요즘 챙길 것'에 모은다."""
    X = 190  # 날짜 칸 너비
    for it in [i for i in items if i.get("day")]:
        if y > bottom - 130:
            break
        label, lf = span_label(it["day"], it.get("end"), today), F(28, True)
        for size in (24, 20):  # 날짜 칸을 넘으면 글씨를 줄여 일정과 겹치지 않게
            if g.textlength(label, font=lf) <= X - 34:
                break
            lf = F(size, True)
        g.text((24, y + 2), label, font=lf, fill=BLACK)
        head = it["text"] + (f" ({it['note']})" if it.get("note") else "")
        for part in wrap(g, head, F(32, True), W - X - 24)[:2]:
            g.text((X, y), part, font=F(32, True), fill=BLACK)
            y += 42
        if it.get("bring"):
            for part in pack(g, it["bring"], F(28), W - X - 60)[:2]:
                g.text((X, y), "□ " + part, font=F(28), fill=DARK)
                y += 38
        y += 12
    undated = [i for i in items if not i.get("day")]
    if undated and y <= bottom - 130:
        g.text((24, y), "요즘 챙길 것", font=F(28, True), fill=DARK)
        y += 42
        for it in undated:
            text = it["text"] + (" · " + " · ".join(it["bring"]) if it.get("bring") else "")
            for k, part in enumerate(wrap(g, text, F(30, True), W - 90)[:2]):
                if y > bottom - 70:
                    break
                g.text((24, y), "□" if k == 0 else " ", font=F(30), fill=BLACK)
                g.text((66, y), part, font=F(30, True), fill=BLACK)
                y += 40
            y += 6
    if not items:
        g.text((24, y), "다가오는 일정·준비물 없음", font=F(32), fill=GRAY)
    return y


def render_detail(notes, items, font_path, now=None, label="하이클래스"):
    """메인 다음 페이지(앱이 시계를 숨긴다, W×HF). 메인 '준비물' 줄의 '상세 ▶'가 가리키는 곳.
    위: 학교 알림장 notes(recent_notes() 결과, 있을 때만), 아래: 유치원 알림 items. label: 알림장 출처·상태."""
    now = now or datetime.now(TZ)
    today = now.date()
    img = Image.new("L", (W, HF), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    y = 12
    if notes:
        y = section(g, F, "학교 알림장", y, label, BLACK if "로그인" in label else GRAY)
        # 유치원 알림 높이를 빈 그림에 그려 재고, 남는 높이를 알림장에 준다(적어도 NOTE_LINES줄, 한 줄 37px).
        kids = max(50, draw_kids(ImageDraw.Draw(Image.new("L", (W, HF))), F, items, today, 0, 10 ** 6))
        room = HF - 50 - 16 - 78 - kids - y
        budget = max(NOTE_LINES, min(3 * NOTE_LINES, (room - 6 * len(notes)) // 37))
        y = draw_notes(g, F, notes, today, y, budget) + 16
    y = section(g, F, "유치원 알림", y, "키즈노트" if notes else "")
    draw_kids(g, F, items, today, y, HF)
    g.text((W - 24, HF - 36), f"{now:%H:%M} 갱신", font=F(22), fill=GRAY, anchor="ra")
    return img


def render_menu(days, font_path, now=None):
    """days: [{'title': '오늘 12/3 (목)', 'label', 'src', 'note', 'morning': [...], 'lunch': [...], 'afternoon': [...]}] 최대 2개.
    메인 밖 페이지라 W×HF."""
    now = now or datetime.now(TZ)
    img = Image.new("L", (W, HF), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    half = (HF - 40) // 2
    for k, d in enumerate(days[:2]):
        top = 6 + k * half
        y = top
        if k:
            g.rectangle([24, y - 10, W - 24, y - 7], fill=BLACK)
        g.text((24, y), d["title"], font=F(40, True), fill=BLACK)
        if d.get("label"):
            x = 24 + g.textlength(d["title"], font=F(40, True)) + 18
            g.text((x, y + 9), fit(g, d["label"], F(30, True), W - x - 130), font=F(30, True), fill=DARK)
        if d.get("src"):
            g.text((W - 24, y + 16), d["src"], font=F(22), fill=GRAY, anchor="ra")
        y += 58
        g.rectangle([24, y, W - 24, y + 1], fill=GRAY)
        y += 12
        rows = [("오전", d.get("morning")), ("점심", d.get("lunch")), ("오후", d.get("afternoon"))]
        if not any(v for _, v in rows):
            g.text((24, y + 24), d.get("note") or "식단 정보 없음", font=F(40, True), fill=BLACK if d.get("note") else GRAY)
            continue
        for name, vals in rows:
            if not vals:
                continue
            g.text((24, y + 6), name, font=F(26, True), fill=DARK)
            for part in pack(g, vals, F(34, True), W - 134)[:3]:
                if y > top + half - 56:
                    break
                g.text((110, y), part, font=F(34, True), fill=BLACK)
                y += 44
            y += 8
    g.text((W - 24, HF - 36), f"{now:%H:%M} 갱신", font=F(22), fill=GRAY, anchor="ra")
    return img


def note_label(d, today):
    if d == today:
        return "오늘"
    if d == today - timedelta(days=1):
        return "어제"
    return f"{d.month}/{d.day} {DAYS[d.weekday()]}"


def note_lines(g, text, f, width):
    """알림장 글을 그릴 줄로 나눈다. '<안내>'처럼 머리말만 있는 줄은 다음 줄 앞에 붙여 한 줄을 아낀다.
    문장이라 띄어쓰기에서 줄을 바꾸고, 한 줄보다 긴 낱말만 글자 단위로 자른다."""
    lines, tag = [], ""
    for raw in (text or "").split("\n"):
        s = raw.strip()
        if not s:
            continue
        if re.fullmatch(r"<[^<>]{1,8}>", s):
            tag = f"{tag} {s}".strip()
            continue
        if tag:
            s, tag = f"{tag} {s}", ""
        lines += pack(g, s.split(), f, width, sep=" ")
    return lines + (pack(g, tag.split(), f, width, sep=" ") if tag else [])


def recent_notes(data, today, days=NOTE_DAYS, limit=5):
    """hiclass.json → 최근 days일 안에 올라온 알림장, 새것부터 [{'day', 'text', 'files'}]."""
    out = []
    for n in (data or {}).get("notes") or []:
        when = local(n.get("posted") or "")
        text = "\n".join(s for s in ((n.get("title") or "").strip(), (n.get("text") or "").strip()) if s)
        if when and text and today - timedelta(days=days) < when.date() <= today:
            out.append({"day": when.date(), "text": text, "files": int(n.get("files") or 0), "at": when})
    out.sort(key=lambda n: n["at"], reverse=True)
    return out[:limit]


def draw_notes(g, F, notes, today, y, budget=NOTE_LINES):
    """알림장 줄들: 날짜 칸(오늘/어제/M/D 요일, 첨부 수) + 글. 가장 새 글은 굵게, 그 전 글은 남는 줄만큼 흐리게.
    모두 합쳐 budget줄까지, 넘치면 끝을 …로. 다 그린 뒤의 y를 돌려준다."""
    X, left = 130, budget  # X: 날짜 칸 너비, left: 남은 줄 수
    width = W - X - 24
    for k, n in enumerate(notes):
        f = F(27, k == 0)
        lines = note_lines(g, n["text"], f, width)
        if not lines or left <= 0:
            break
        if len(lines) > left:  # 다 못 그리면 마지막 줄 끝을 …로
            lines = lines[:left]
            last = lines[-1]
            while last and g.textlength(last + "…", font=f) > width:
                last = last[:-1]
            lines[-1] = last + "…"
        top, color = y, BLACK if k == 0 else DARK
        g.text((24, y + 2), note_label(n["day"], today), font=F(25, True), fill=color)
        if n.get("files"):
            g.text((24, y + 36), f"첨부 {n['files']}", font=F(20), fill=GRAY)
        for part in lines:
            g.text((X, y), part, font=f, fill=color)
            y += 37
        if n.get("files"):
            y = max(y, top + 62)  # '첨부' 글씨가 다음 글 날짜와 겹치지 않게
        left -= len(lines)
        y += 6
    return y


def render_school(meals, items, font_path, now=None, foot=""):
    """학교 페이지(메인 밖이라 W×HF). 위: 급식 두 날 meals [{'title', 'dishes': [...], 'kcal', 'note'}],
    아래: 학사일정 items (neis.upcoming() 결과). foot: 왼쪽 아래 작은 글씨(출처, 받은 날, 빠진 줄).
    학교 알림장은 메인 다음 페이지(render_detail)에 있다."""
    now = now or datetime.now(TZ)
    today = now.date()
    img = Image.new("L", (W, HF), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    y = 6
    for k, m in enumerate(meals[:2]):
        if k:
            g.rectangle([24, y, W - 24, y + 1], fill=GRAY)
            y += 12
        g.text((24, y), m["title"], font=F(36, True), fill=BLACK)
        g.text((W - 24, y + 12), "학교 급식" + (f" · {m['kcal']}" if m.get("kcal") else ""), font=F(22), fill=GRAY, anchor="ra")
        y += 54
        if m.get("dishes"):
            for part in pack(g, m["dishes"], F(30, True), W - 48)[:3]:
                g.text((24, y), part, font=F(30, True), fill=BLACK)
                y += 40
        else:
            g.text((24, y), m.get("note") or "급식 정보 없음", font=F(32, True), fill=BLACK if m.get("note") else GRAY)
            y += 44
        y += 8
    g.rectangle([24, y, W - 24, y + 3], fill=BLACK)
    y += 14
    g.text((24, y), "학사일정", font=F(28, True), fill=DARK)
    y += 44
    row = 46
    X = 190  # 날짜 칸 너비
    for it in items:
        if y > HF - 84:
            break
        start, end = it["day"], it.get("end")
        if it.get("open"):  # 받은 범위 끝까지 이어져 끝나는 날을 모른다
            label = "진행 중" if start < today else f"{md(start)}~"
        elif end:
            label = f"~{md(end)}" if start < today else f"{md(start)}~{md(end)}"
        else:
            label = day_label(start, today)
        text = it["text"]
        if it.get("off") and not it.get("holiday") and not re.search(r"휴업|방학|휴일|휴교", text):
            text += " (휴업)"  # 개교기념일처럼 이름만으로는 쉬는 날인지 모르는 것
        g.text((24, y + 2), label, font=F(28, True), fill=BLACK)
        g.text((X, y), fit(g, text, F(30, True), W - X - 24), font=F(30, True), fill=BLACK)
        y += row
    if not items:
        g.text((24, y), "다가오는 학사일정 없음", font=F(30), fill=GRAY)
    if foot:
        g.text((24, HF - 36), foot, font=F(22), fill=GRAY)
    g.text((W - 24, HF - 36), f"{now:%H:%M} 갱신", font=F(22), fill=GRAY, anchor="ra")
    return img


def day_items(items, now):
    """유치원 일정 중 아침(10시 전)엔 오늘 것, 그 뒤엔 다음 등원일 것: [(한 줄 글, 준비물이 있는지)]. 없으면 []."""
    today = now.date()
    targets = ([today] if now.hour < 10 and today.weekday() < 5 else []) + [next_school_day(today)]
    for t in targets:
        out = []
        for it in items:
            start, end = it.get("day"), it.get("end")
            if start and (start == t or (end and start <= t <= end)):
                head = day_label(t, today) if t in (today, today + timedelta(days=1)) else f"{DAYS[t.weekday()]}요일"
                s = f"{head} {it['text']}" + (f" ({it['note']})" if it.get("note") else "")
                out.append((s + (" · " + "·".join(it["bring"]) if it.get("bring") else ""), bool(it.get("bring"))))
        if out:
            return out
    return []


def note_items(text):
    """알림장 글 → 항목 글 목록. 줄마다 한 항목, 앞의 '1.' 번호와 '<안내>'는 떼고 다른 머리말은 '우체통 · '처럼 남긴다.
    머리말만 있는 줄은 다음 줄 앞에 붙인다."""
    out, head = [], ""
    for raw in (text or "").split("\n"):
        s = raw.strip()
        m = re.match(r"<([^<>]{1,8})>\s*", s)
        if m:
            head = "" if m.group(1).strip() == "안내" else f"{m.group(1).strip()} · "
            s = s[m.end():]
        s = re.sub(r"^\d{1,2}\s*[.)]\s*", "", s).strip()
        if s:
            out.append(head + s)
            head = ""
    return out


def prev_school_day(today):
    d = today - timedelta(days=1)
    while d.weekday() > 4:
        d -= timedelta(days=1)
    return d


def main_items(notes, kid, today):
    """메인 '준비물' 줄에 쓸 항목 [{'tag', 'text', 'src'}]: 학교는 지난 등교일 이후 올라온 가장 새 알림장의 줄들,
    유치원은 day_items() 결과(kid). 준비물(챙길 것)부터, 같은 종류 안에서는 학교 → 유치원."""
    out = []
    if notes and notes[0]["day"] >= prev_school_day(today):
        out += [{"text": t, "src": "하이클래스", "bring": bool(BRING.search(t))} for t in note_items(notes[0]["text"])]
    out += [{"text": t, "src": "키즈노트", "bring": b} for t, b in kid]
    out.sort(key=lambda i: not i["bring"])  # 안정 정렬이라 같은 종류 안의 순서는 그대로
    for i in out:
        i["tag"] = "준비물" if i["bring"] else "알림"
    return out


def notes_label(hc, today):
    """상세 페이지 학교 알림장 오른쪽 위 작은 글씨: 출처, 오늘 못 받았으면 받은 날, 로그인이 풀렸으면 그 말."""
    if hc.get("status") == "needs_login":
        return "하이클래스 로그인 필요"
    got = local(hc.get("fetched") or "")
    return f"하이클래스 · {md(got.date())}에 받음" if got and got.date() != today else "하이클래스"


def teaser_text(items, now):
    """메인 맨 아래 한 줄(준비물 줄이 없을 때): 아침(10시 전)엔 오늘 것, 그 뒤엔 다음 등원일 것. 없으면 가장 가까운 일정."""
    today = now.date()
    got = day_items(items, now)
    if got:
        return got[0][0]
    later = [it for it in items if it.get("day") and it["day"] > today]
    if later:
        d = later[0]["day"]
        return f"다음 일정 {d.month}/{d.day}({DAYS[d.weekday()]}) {later[0]['text']}"
    return ""


def menu_title(d, today):
    head = "오늘 " if d == today else ("내일 " if d == today + timedelta(days=1) else "")
    return f"{head}{d.month}/{d.day} ({DAYS[d.weekday()]})"


def recent(items, today, days):
    """게시일(posted, 'YYYY-MM-DD')이 최근 days일 안인 항목만 남긴다. 날짜를 못 읽으면 남긴다."""
    out = []
    for i in items:
        try:
            if (today - date.fromisoformat(str(i.get("posted"))[:10])).days > days:
                continue
        except ValueError:
            pass
        out.append(i)
    return out


def words(text):
    """일정 이름에서 맞춰 볼 낱말 (두 글자 이상, 흔한 말 빼고)."""
    return {w for w in re.findall(r"[가-힣]{2,}", str(text or "")) if w not in COMMON}


def by_class(e):
    """반 이름으로 대상이 정해진 일정인지 ('7세'처럼 나이로 정해진 것은 아님)."""
    return bool(e.get("for")) and not newsletter.ages_in(e["for"])


def class_tokens(issues):
    """소식지 일정의 대상 반 이름들. '가·나·다', '가반, 나반' → {'가', '나', '다'} ('7세' 같은 나이는 뺀다)."""
    out = set()
    for res in issues:
        for e in res.get("events") or []:
            if by_class(e):
                for w in re.split(r"[·,、/\s]+", str(e["for"])):
                    w = w[:-1] if w.endswith("반") and len(w) > 2 else w
                    if len(w) >= 2:
                        out.add(w)
    return out


def strip_classes(text, who):
    """'가면무도회 (가반·나반)' → '가면무도회'. who: '가·나·다'처럼 적힌 반 이름들."""
    out = text
    for n in sorted((w for w in re.split(r"[·,、/\s]+", str(who or "")) if len(w) >= 2), key=len, reverse=True):
        out = out.replace(n + "반", "").replace(n, "")
    out = re.sub(r"\(\s*[·,、/\s]*\)", "", out)
    return re.sub(r"\s{2,}", " ", out).strip(" ·,、/") or "행사"


def closest(word, names):
    """names(말 → 자모) 가운데 자모 몇 개만 다른 말. 없거나 후보가 둘이면 None."""
    jw = newsletter.jamo(word)
    limit = max(1, len(jw) // 5)
    best, best_d, tie = None, limit + 1, False
    for n, jn in names.items():
        d = newsletter.distance(jw, jn, limit)
        if d < best_d:
            best, best_d, tie = n, d, False
        elif d == best_d and best is not None:
            tie = True
    return None if tie else best


def restore_names(items, plain):
    """LLM이 일정·준비물 이름 글자를 바꿔 쓰면(담그기→담치기) 소식지·공지에 적힌 이름으로 되돌린다."""
    texts = {p["text"]: newsletter.jamo(p["text"]) for p in plain if p.get("text")}
    brings = {b: newsletter.jamo(b) for p in plain for b in p.get("bring") or []}
    for it in items:
        if it.get("text") and it["text"] not in texts:
            it["text"] = closest(it["text"], texts) or it["text"]
        it["bring"] = [b if b in brings else (closest(b, brings) or b) for b in it.get("bring") or []]
    return items


def md(d):
    return f"{d.month}/{d.day}"


def save(img, out):
    tmp = out + ".tmp.png"
    img.save(tmp, optimize=True)
    os.replace(tmp, out)  # 크레마가 반쯤 쓰인 파일을 받지 않도록 한 번에 교체


def write_json(path, data):
    tmp = f"{path}.{threading.get_ident()}.tmp"  # 그리기 스레드와 백그라운드 스레드가 겹쳐 써도 안 섞이게
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Crema(Base):
    def initialize(self):
        self._nl_thread = self._merge_thread = self._school_thread = None
        # 지난번 합친 결과: 앱이 다시 시작돼도 글이 그대로면 LLM을 다시 부르지 않는다
        saved = newsletter.load_json(os.path.join(self.data_dir(), "merged.json")) or {}
        self._raw, self._merge_key = saved.get("items"), saved.get("key")
        self._items = []
        # AppDaemon 4.5: "now"는 첫 실행이 interval 뒤라서, 바로 한 번 그리도록 "immediate"를 쓴다
        self.run_every(self.update, "immediate", int(self.args.get("interval", 1800)))

    # ---------- 설정 ----------
    def archive(self):
        return self.args.get("kidsnote_archive") or ARCHIVE

    def data_dir(self):
        d = self.args.get("data_dir") or "/homeassistant/crema"
        os.makedirs(d, exist_ok=True)
        return d

    def names(self):
        """가릴 이름: 설정(names)의 이름 + 키즈노트 반 공지에 적힌 반 이름.
        반 이름은 키즈노트에서 읽으므로 새 학년에 반이 바뀌어도 설정을 고치지 않아도 가려진다."""
        out = dict(self.args.get("names") or {})
        for n in newsletter.class_names(self.archive()):
            for k in (n, n if n.endswith("반") else n + "반"):
                out.setdefault(k, "[반]")
        return out

    def class_name(self, issues=()):
        """우리 반 이름('반'은 뗀 것). 소식지의 반 목록과 맞춰 보고, '반' 없이 쓴 우리 반 이름을 가릴 때 쓴다.
        키즈노트 반 이름(예: '가나다라')에 들어 있는 소식지 반 이름(예: '나다')을 고른다.
        소식지에 반 목록이 없으면 설정에서 '[반]'으로 가리는 이름을 쓰되, 키즈노트 반 이름과 안 맞으면(새 학년에
        설정이 옛 반으로 남은 경우) None을 돌려준다. 그러면 반별 일정을 거르지 않고 다 보여 준다."""
        secret = next((k[:-1] if k.endswith("반") else k
                       for k, v in (self.args.get("names") or {}).items() if v == "[반]"), None)
        current = (newsletter.class_names(self.archive()) or [None])[0]
        if not current:
            return secret
        hits = [t for t in class_tokens(issues) if t in current]
        if hits:
            return max(hits, key=len)
        return secret if secret and secret in current else None

    def age_on(self, day):
        return newsletter.kid_age_on(day, self.args.get("kid_age"), self.args.get("kid_age_year"))

    def collect(self):
        s = lambda e, a=None: self.get_state(e, attribute=a)
        return {
            "temp": s("sensor.kma_temperature"),
            "feels": s("sensor.kma_apparent_temperature"),
            "humidity": s("sensor.kma_humidity"),
            "wind": s("sensor.kma_wind_speed"),
            "rain_1h": s("sensor.kma_rain_1h"),
            "condition": s("weather.pohang_hyoja"),
            "pm10": s("sensor.airkorea_pm10"),
            "pm25": s("sensor.airkorea_pm2_5"),
            "air": s("sensor.outdoor_weather_air_quality"),
            "in_temp": s("sensor.lcd_th_sensor_ondo"),
            "in_hum": s("sensor.lcd_th_sensor_seubdo"),
            "hourly": s("sensor.kma_forecast", "hourly"),
            "daily": s("sensor.kma_forecast", "daily"),
            "sunrise": s("sensor.sun_next_rising"),
            "sunset": s("sensor.sun_next_setting"),
        }

    def update(self, kwargs):
        out, font_path = self.args["output"], self.args["font"]
        now = datetime.now(TZ)
        today = now.date()
        # 메인 그림 먼저 (일정 합치기는 무료 LLM이라 20~40초 걸릴 수 있다)
        hc = newsletter.load_json(self.notes_path()) or {}
        notes = recent_notes(hc, today)

        def bottom():  # 메인 맨 아래: 준비물 줄(학교 알림장 + 유치원) 또는 다음 일정 한 줄
            chips = main_items(notes, day_items(self._items, now), today)
            return teaser_text(self._items, now), (dict(chips[0], i=1, n=len(chips)) if chips else None)

        first = bottom()
        weather = self.collect()
        save(render(weather, font_path, now, *first), out)
        issues = self.issues(today)  # 정리 규칙이 바뀌었으면 여기서 다시 정리해 저장한다 (아래 스레드보다 먼저)
        self.newsletter_job(today)
        self._items = self.merged_items(today, issues)
        save(render_detail(notes, self._items, font_path, now, notes_label(hc, today)), out.replace(".png", "_kidsnote.png"))
        save(render_menu(self.menus(today, issues), font_path, now), out.replace(".png", "_menu.png"))
        if self.school_cfg():
            try:
                self.school_job(today)
                meals, items, foot = self.school_view(today)
                save(render_school(meals, items, font_path, now, foot), out.replace(".png", "_school.png"))
            except Exception as e:  # 학교 페이지 문제로 다른 페이지가 멈추지 않게
                self.log(f"학교 페이지 그리기 실패: {e}", level="WARNING")
        again = bottom()
        if again != first:
            save(render(weather, font_path, now, *again), out)

    # ---------- 월 소식지 ----------
    def issues(self, today):
        """읽어 둔 소식지(지난달 것부터), 최근 것 먼저."""
        first = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        out = []
        for path in glob.glob(os.path.join(self.data_dir(), "newsletter-*.json")):
            res = newsletter.load_json(path)
            if isinstance(res, dict) and res.get("done") and (res.get("year", 0), res.get("month", 0)) >= first:
                if res.get("v") != newsletter.ASSEMBLE_V:  # 정리 규칙이 바뀌었다
                    write_json(path, newsletter.assemble(res, self.archive()))
                out.append(res)
        return sorted(out, key=lambda r: (r.get("year", 0), r.get("month", 0), r.get("posted", "")), reverse=True)

    def newsletter_job(self, today):
        """새 소식지가 있으면 백그라운드에서 읽는다 (무료 모델이 붐비면 수십 분 걸릴 수 있다).
        대신 모델로 읽은 주가 있으면 30분마다 첫 모델로 한 번씩 다시 읽어 본다 (최대 upgrade_tries번)."""
        key = self.args.get("openrouter_key")
        if not key or (self._nl_thread and self._nl_thread.is_alive()):
            return
        todo, again = [], []
        fallback = self.args.get("vision_fallback")
        for meta, folder in newsletter.newsletters(self.archive()):
            ym = newsletter.issue_month(meta)
            if not ym or ym < (today.year, today.month):  # 지난달 호는 읽지 않는다
                continue
            path = os.path.join(self.data_dir(), f"newsletter-{meta.get('id')}.json")
            prev = newsletter.load_json(path) or {}
            if time.time() - prev.get("busy", 0) < 1200:  # 앱이 다시 불려도 읽던 스레드가 아직 돌고 있다
                continue
            if not prev.get("done"):
                if prev.get("tries", 0) < int(self.args.get("newsletter_tries", 6)):
                    todo.append((meta, folder, path, prev))
            elif newsletter.weak_parts(prev, fallback) and prev.get("upgrades", 0) < int(self.args.get("upgrade_tries", 48)):
                again.append((meta, folder, path, prev))
        if todo or again:
            self._nl_thread = threading.Thread(target=self.read_newsletters, args=(todo, again, key), daemon=True)
            self._nl_thread.start()

    def read_newsletters(self, todo, again, key):
        changed = False
        for meta, folder, path, prev in todo:
            prev["tries"] = prev.get("tries", 0) + 1
            write_json(path, dict(prev, busy=time.time()))
            try:
                res = newsletter.read_issue(
                    meta, folder, self.archive(), key, models=self.args.get("vision_models"),
                    fallback=self.args.get("vision_fallback"), prev=prev,
                    save=lambda r: write_json(path, dict(r, busy=time.time())), log=self.log)
                res.pop("busy", None)
                write_json(path, res)
                changed = True
                self.log(f"소식지 {res['month']}월호 읽기 끝: 식단 {len(res['menu'])}일, 일정 {len(res['events'])}개")
            except Exception as e:
                saved = newsletter.load_json(path) or prev  # 끝난 주는 남기고, 다음 차례에 이어 읽게 표시만 지운다
                saved.pop("busy", None)
                write_json(path, saved)
                self.log(f"소식지 읽기 실패 ({prev['tries']}번째, 30분 뒤 다시): {e}", level="WARNING")
        for meta, folder, path, res in again:
            res["upgrades"] = res.get("upgrades", 0) + 1
            write_json(path, dict(res, busy=time.time()))
            try:
                changed = newsletter.upgrade(res, meta, folder, self.archive(), key, self.args.get("vision_models"),
                                             self.args.get("vision_fallback"), log=self.log) or changed
            except Exception as e:
                self.log(f"소식지 다시 읽기 실패: {e}", level="WARNING")
            write_json(path, res)
        if changed:
            try:
                self.run_in(self.update, 2)  # 새 식단·일정으로 바로 다시 그린다
            except Exception as e:
                self.log(f"다시 그리기 예약 실패 (30분 뒤 갱신됨): {e}", level="WARNING")

    # ---------- 일정 합치기 ----------
    def merge_lines(self, today, issues):
        """소식지 일정 + 키즈노트 준비물 + 최근 공지·알림장 문장. 줄마다 [올린 날 출처].
        공지·알림장에서는 소식지 일정 이름(예: '김장')이 나오거나, '변경·취소' 말이 있거나,
        (공지만) 날짜와 행사 말이 함께 있는 문장을 쓴다. 다른 나이만 적힌 문장은 집에서 뺀다.
        두 번째 값은 LLM이 실패했을 때 그대로 보여 줄 목록(합치지 않은 것)."""
        names = self.names()
        window = int(self.args.get("notice_days", 14))
        lines, plain, topics, cls = [], [], set(), self.class_name(issues)
        kept = []
        for res in issues:
            posted = newsletter.kst_date(res.get("posted")) or today
            for e in res.get("events") or []:
                start = date.fromisoformat(e["date"])
                end = date.fromisoformat(e["end"]) if e.get("end") else start
                if end < today or (start - today).days > window or not newsletter.for_kid(e, self.age_on(start), cls):
                    continue
                kept.append((posted, start, end, e))
        # 반마다 날짜가 다른 행사(예: 가면무도회 16일 몇 반, 17일 몇 반): 우리 반 날짜가 따로 있으면 전체 안내(16~17일)는 뺀다
        mine = [(s, en, words(e["text"])) for _, s, en, e in kept if by_class(e)]
        for posted, start, end, e in kept:
            if not e.get("for") and any(start <= s <= end and (s, en) != (start, end) and w & words(e["text"])
                                        for s, en, w in mine):
                continue
            text = strip_classes(e["text"], e["for"]) if by_class(e) else e["text"]  # 반 이름은 밖으로 보내지 않는다
            when = md(start) + (f"~{md(end)}" if e.get("end") else "")
            extra = (f" · 준비물: {', '.join(e['bring'])}" if e.get("bring") else "") + \
                    (f" · 복장: {e['wear']}" if e.get("wear") else "")
            lines.append(f"[{md(posted)} 소식지] {when} {text}{extra}")
            plain.append({"date": md(start), "end": md(end) if e.get("end") else "", "text": text,
                          "bring": e.get("bring") or [], "note": e.get("wear") or ""})
            topics.update(words(text))
        sensor = self.get_state("sensor.kr_kidsnote_kit_unchecked_supply_requests", attribute="items") or []
        for i in recent(sensor, today, int(self.args.get("kidsnote_days", 7))):
            p = newsletter.kst_date(str(i.get("posted") or "")[:10])
            text = digest.mask(digest.clean(i.get("text") or ""), names)
            lines.append(f"[{md(p) if p else ''} {i.get('source') or '공지'}] {text}")
            plain.append({"date": "", "end": "", "text": text[:40], "bring": [], "note": ""})
        age = self.age_on(today)
        for posted, source, text in newsletter.recent_posts(self.archive(), today, window):
            for s in digest.sentences(digest.clean(text)):
                if not newsletter.age_ok(s, age):
                    continue
                dated, word = digest.DATE.search(s), any(k in s for k in digest.KEYWORDS)
                change = any(k in s for k in digest.CHANGE) and (source == "알림장" or dated or word)
                if change or any(t in s for t in topics) or (source == "공지" and dated and word):
                    s = digest.mask(s, names)
                    if cls:  # '○○반'은 mask가 가리고, '반' 없이 쓴 우리 반 이름도 가린다
                        s = s.replace(cls, "[반]")
                    lines.append(f"[{md(posted)} {source}] {s}")
        return list(dict.fromkeys(l for l in lines if l.strip())), plain

    def merged_items(self, today, issues):
        """겹치지 않는 최신 일정·준비물 (날짜순, 날짜 없는 것은 뒤).
        모은 글이 바뀌면 백그라운드에서 LLM으로 다시 합치고(무료 모델은 2~3분 걸리기도 한다), 끝나면 다시 그린다.
        그동안은 지난번 합친 결과를, 그것도 없으면 합치지 않은 목록을 보여 준다."""
        lines, plain = self.merge_lines(today, issues)
        if not lines:
            return []
        key = today.isoformat() + "\n" + "\n".join(lines)
        if key != self._merge_key and self.args.get("openrouter_key"):
            self.start_merge(key, lines, plain, today)
        raw = self._raw if self._raw is not None else plain
        items = []
        for it in raw:
            start = newsletter.to_date(it.get("date"), today.year, today.month)
            end = newsletter.to_date(it.get("end"), today.year, today.month)
            if (end or start) and (end or start) < today:
                continue
            items.append({"day": start, "end": end if end and start and end > start else None,
                          "text": it["text"], "bring": it.get("bring") or [], "note": it.get("note") or ""})
        items.sort(key=lambda i: (i["day"] is None, i["day"] or today))
        return items

    def start_merge(self, key, lines, plain, today):
        if self._merge_thread and self._merge_thread.is_alive():
            return

        def work():
            try:
                raw = digest.merge(lines, today, self.args["openrouter_key"], self.args.get("openrouter_models"))
            except Exception as e:
                self.log(f"일정 합치기 실패, 지난번 결과를 보여 줌 (30분 뒤 다시): {e}", level="WARNING")
                return
            self._raw, self._merge_key = restore_names(raw, plain), key
            write_json(os.path.join(self.data_dir(), "merged.json"), {"key": key, "items": self._raw})
            self.log(f"일정 합치기: 글 {len(lines)}줄 → {len(raw)}개")
            self.run_in(self.update, 2)

        self._merge_thread = threading.Thread(target=work, daemon=True)
        self._merge_thread.start()

    # ---------- 식단 ----------
    def menus(self, today, issues):
        """오늘(평일이면)과 다음 등원일 식단. 오늘 식단은 키즈노트에 올라오면(보통 12~13시) 그것을 쓴다."""
        days = [today] if today.weekday() < 5 else []
        d = today
        while len(days) < 2:
            d = next_school_day(d)
            days.append(d)
        out = []
        for d in days:
            plan = newsletter.menu_for(issues, d) or {}
            entry = {"title": menu_title(d, today), "label": newsletter.clean_label(plan.get("label")), "note": plan.get("note") or "",
                     "morning": plan.get("morning") or [], "lunch": plan.get("lunch") or [],
                     "afternoon": plan.get("afternoon") or [], "src": "식단표" if plan else ""}
            real = newsletter.daily_menu(self.archive(), d)
            if real:
                entry.update(real, src="키즈노트")
            if not entry["note"]:  # 방학처럼 기간 일정이 걸친 날
                entry["note"] = next((i["text"] for i in self._items if i.get("day") and i.get("end")
                                      and i["day"] <= d <= i["end"]), "")
            out.append(entry)
        return out

    # ---------- 학교 (나이스 급식·학사일정) ----------
    def school_cfg(self):
        """비밀 설정 crema_school: {"office": 시도교육청코드, "code": 학교코드, "grade": 학년, "school_year": 그 학년도}."""
        cfg = self.args.get("school")
        return cfg if isinstance(cfg, dict) and cfg.get("office") and cfg.get("code") else None

    def school_path(self):
        return os.path.join(self.data_dir(), "school.json")

    def school_job(self, today):
        """하루 한 번(실패하면 30분 뒤 다시, 인증키를 넣거나 빼면 바로) 나이스에서 받아 school.json에 둔다.
        받는 동안 그리기를 막지 않도록 백그라운드에서 한다."""
        cfg = self.school_cfg()
        if not cfg or (self._school_thread and self._school_thread.is_alive()):
            return
        key = self.args.get("neis_key") or None
        prev = newsletter.load_json(self.school_path()) or {}
        if prev.get("date") == today.isoformat() and prev.get("keyed") == bool(key):
            return

        def work():
            try:
                data = neis.fetch(cfg, today, key)
            except Exception as e:
                self.log(f"나이스 급식·학사일정 받기 실패 (30분 뒤 다시): {e}", level="WARNING")
                return
            write_json(self.school_path(), data)
            self.log(f"나이스: 급식 {len(data['meals'])}일, 학사일정 {len(data['events'])}줄"
                     + (f", 인증키가 없어 {data['missing']}줄 못 받음" if data["missing"] else ""))
            try:
                self.run_in(self.update, 2)  # 받은 것으로 바로 다시 그린다
            except Exception as e:
                self.log(f"다시 그리기 예약 실패 (30분 뒤 갱신됨): {e}", level="WARNING")

        self._school_thread = threading.Thread(target=work, daemon=True)
        self._school_thread.start()

    def notes_path(self):
        """하이클래스 알림장(메인 '준비물' 줄과 다음 페이지). 집 PC(homelab\\scripts\\hiclass-keepalive.ps1 -Notes)가
        이름을 가려 써 넣는다."""
        return os.path.join(self.data_dir(), "hiclass.json")

    def school_view(self, today):
        """(급식 두 날, 학사일정, 바닥 글씨). 받아 둔 school.json으로 만든다.
        급식은 오늘(평일이면)과 다음 평일. 급식이 없는 날은 그날의 쉬는 일정(방학·휴업일·공휴일)을 쓴다."""
        data = newsletter.load_json(self.school_path()) or {}
        until = date.fromisoformat(data["until"]) if data.get("until") else None
        items = neis.upcoming(data.get("events") or [], today, neis.grade_on(self.school_cfg() or {}, today), until=until)
        days = [today] if today.weekday() < 5 else []
        d = today
        while len(days) < 2:
            d = next_school_day(d)
            days.append(d)
        meals = []
        for d in days:
            m = (data.get("meals") or {}).get(d.isoformat()) or {}
            why = next((i["text"] for i in items if i["off"] and i["day"] <= d <= (i["end"] or i["day"])), "")
            meals.append({"title": menu_title(d, today), "dishes": m.get("dishes") or [], "kcal": m.get("kcal") or "",
                          "note": why})
        foot = "나이스"
        got = data.get("date")
        if not got:
            foot += " · 아직 못 받음"
        elif got != today.isoformat():
            foot += f" · {md(date.fromisoformat(got))}에 받음"
        if data.get("missing"):
            foot += f" · 인증키가 없어 일정 {data['missing']}줄 빠짐"
        return meals, items, foot


if __name__ == "__main__":
    import sys
    now = datetime(2026, 12, 3, 9, 40, tzinfo=TZ)
    fake = {
        "temp": "3.2", "feels": "0.4", "humidity": "55", "wind": "11", "rain_1h": "0",
        "condition": "partlycloudy", "pm10": "38", "pm25": "21", "air": "fair",
        "in_temp": "21.4", "in_hum": "43",
        "hourly": [{"datetime": f"2026-12-03T{h:02d}:00:00+09:00", "condition": "cloudy" if h % 2 else "sunny",
                    "temperature": h % 9, "precipitation_probability": h * 2} for h in range(9, 24)],
        "daily": [{"datetime": f"2026-12-0{d}T00:00:00+09:00", "condition": "rainy", "temperature": 8 + d,
                   "templow": d - 3, "precipitation_probability": 60} for d in range(3, 8)],
        "sunrise": "2026-12-03T22:21:00+00:00", "sunset": "2026-12-03T08:12:00+00:00",
    }
    items = [{"day": date(2026, 12, 4), "end": None, "text": "깍두기 담그기", "bring": ["앞치마", "머릿수건"], "note": "편한 복장"},
             {"day": date(2026, 12, 28), "end": date(2027, 1, 8), "text": "겨울방학", "bring": [], "note": ""},
             {"day": None, "end": None, "text": "겉옷은 날씨에 알맞게", "bring": [], "note": ""}]
    im = render(fake, sys.argv[1], now, teaser_text(items, now))
    assert im.size == (W, H) and im.mode == "L"
    assert render({}, sys.argv[1], now).size == (W, H)  # 센서가 전부 없어도 죽지 않아야 함
    im.save(sys.argv[2])
    assert render_detail([], [], sys.argv[1], now).size == (W, HF)
    assert span_label(date(2026, 12, 16), date(2026, 12, 17), now.date()) == "12/16~17"
    assert span_label(date(2026, 12, 28), date(2027, 1, 8), now.date()) == "12/28~1/8"
    menu = [{"title": "오늘 12/3 (목)", "label": "무데이", "src": "키즈노트", "note": "", "morning": ["달걀죽"],
             "lunch": ["수수밥", "조갯살맑은국", "고등어조림", "브로콜리무침", "배추김치"], "afternoon": ["카스테라", "우유"]},
            {"title": "12/25 (금)", "label": "", "src": "식단표", "note": "성탄절", "morning": [], "lunch": [], "afternoon": []}]
    render_menu(menu, sys.argv[1], now).save(sys.argv[2].replace(".png", "_menu.png"))
    assert neis.dishes("녹두찹쌀밥<br/>닭곰탕 (5.6.13)<br/>돈가스*양송이소스<br/>우유(흰)") == \
        ["녹두찹쌀밥", "닭곰탕", "돈가스+양송이소스", "우유"]
    events = [{"date": "2026-12-05", "name": "토요휴업일", "off": "휴업일", "grades": "123456"},
              {"date": "2026-12-10", "name": "수련활동", "off": "해당없음", "grades": "6"},
              {"date": "2026-12-25", "name": "성탄절", "off": "공휴일", "grades": "123456"},
              {"date": "2026-12-30", "name": "방학식", "off": "해당없음", "grades": "123456"},
              {"date": "2026-12-31", "name": "겨울방학", "off": "휴업일", "grades": "123456"},
              {"date": "2027-01-04", "name": "겨울방학", "off": "휴업일", "grades": "123456"}]
    upcoming = neis.upcoming(events, now.date(), grade=2)
    assert [i["text"] for i in upcoming] == ["성탄절", "방학식", "겨울방학"] and upcoming[2]["end"] == date(2027, 1, 4)
    assert not upcoming[2]["open"] and neis.upcoming(events, now.date(), 2, until=date(2027, 1, 4))[2]["open"]
    school_meals = [{"title": "오늘 12/3 (목)", "kcal": "649kcal", "note": "",
                     "dishes": ["녹두찹쌀밥", "닭곰탕", "연근조림", "숙주나물무침", "간장오리불고기", "가리비치즈구이", "배추김치", "우유"]},
                    {"title": "12/25 (금)", "kcal": "", "note": "성탄절", "dishes": []}]
    render_school(school_meals, upcoming, sys.argv[1], now, "나이스").save(sys.argv[2].replace(".png", "_school.png"))
    hc = {"notes": [{"posted": "2026-12-02T13:02:25+09:00", "title": "", "files": 2,
                     "text": "<안내>\n1. 미술 준비물: 색종이, 풀, 가위\n2. 금요일 받아쓰기 시험"},
                    {"posted": "2026-12-01T13:57:55+09:00", "title": "", "files": 0, "text": "<우체통> 학교 안내문\n<안내> 내일 간식 준비"},
                    {"posted": "2026-11-20T14:11:27+09:00", "title": "", "files": 0, "text": "오래된 글"}]}
    notes = recent_notes(hc, now.date())
    assert [n["day"] for n in notes] == [date(2026, 12, 2), date(2026, 12, 1)] and note_label(notes[0]["day"], now.date()) == "어제"
    assert note_items("<우체통>\n학교 안내문\n<안내> 1. 미술 준비물: 색종이\n2) 받아쓰기") == ["우체통 · 학교 안내문", "미술 준비물: 색종이", "받아쓰기"]
    chips = main_items(notes, day_items(items, now), now.date())
    assert [(c["tag"], c["src"]) for c in chips] == [("준비물", "하이클래스"), ("준비물", "키즈노트"), ("알림", "하이클래스")]
    render(fake, sys.argv[1], now, "", dict(chips[0], i=1, n=len(chips))).save(sys.argv[2].replace(".png", "_chip.png"))
    render_detail(notes, items, sys.argv[1], now).save(sys.argv[2].replace(".png", "_kidsnote.png"))
    print("ok", sys.argv[2])

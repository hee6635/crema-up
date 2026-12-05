"""크레마 사운드업 대시보드용 흑백 PNG를 만든다 (AppDaemon 앱).

그림은 모두 화면 전체(758×1024)다. 앱이 그림을 화면에 꽉 채우고 그 위에 글자를 얹는다:
메인 왼쪽 위의 시계·날짜(x < CLOCK_W, y < 200은 비워 둔다)와, 모든 페이지 맨 아래 FOOT 줄 아래의 페이지 점·배터리·
이전/다음 페이지 이름. 그래서 여기서는 그 자리에 아무것도 그리지 않는다(메인 왼쪽 아래 일출·일몰만 서버가 쓴다).
그림 네 장: crema.png(시계 옆 날씨 + 학교·유치원 한 줄씩), crema_kidsnote.png(알림장), crema_menu.png(오늘·내일 식단),
crema_school.png(학교 급식·학사일정은 나이스, 알림장은 하이클래스. school 설정이 있을 때만),
crema_photo.png(사진 액자: 구글 포토 공유 앨범이나 HA 폴더. photos_album 설정이 있을 때만, 그릴 때마다 다음 사진.
이 페이지만은 앱이 바닥 줄을 숨기고 오른쪽 아래 바랜 구석에 시계를 쓰므로 화면 전체에 그린다).
알림장은 집 PC가 하이클래스에서 읽어 이름을 가린 뒤 data_dir/hiclass.json에 넣어 준다(로그인은 PC 크롬에만 있다).
render*()는 HA와 무관한 순수 함수라 로컬에서 바로 시험할 수 있다 (맨 아래 __main__).
"""
import glob
import hashlib
import json
import math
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
import photos
import sin

try:
    import hassapi as hass
    Base = hass.Hass
except ImportError:  # 로컬 시험용
    Base = object

TZ = ZoneInfo("Asia/Seoul")
W, H = 758, 1024  # 크레마 화면 전체. 모든 페이지가 같은 크기다.
HF = H
FOOT = H - 62  # 바닥 줄. 이 아래는 앱이 페이지 점·배터리·이전/다음 이름을 얹는 자리다.
CLOCK_W = 372  # 메인 왼쪽 위 시계 자리 너비(앱이 그린다). 여기에 세로줄을 긋고 오른쪽에 날씨를 그린다.
PAGE_NAMES = ["홈", "알림장", "유치원 식단", "학교", "달력", "포스트잇", "사진"]  # 앱의 페이지 순서와 같다
PHOTO_LIST_HOURS = 24  # 공유 앨범 사진 목록을 다시 읽는 간격(이어 받기로 수천 장이라 하루 한 번. 사진은 그릴 때마다 한 장)
# 전자잉크에서 연한 회색은 묻힌다. 보조 글씨도 #555(85) 정도로 진하게.
BLACK, DARK, GRAY, WHITE = 0, 60, 85, 255
ARCHIVE = "/homeassistant/.storage/kr_kidsnote_kit/archive"
# 학교 알림장: 최근 며칠 안에 올라온 글을 읽고, 날짜가 지난 줄은 뺀다(school_items).
NOTE_DAYS, NOTE_LINES = 14, 10
# 알림장 줄의 날짜 말: '(다음 주|이번 주) 금요일(까지)', '(금)', '12/4', '12월 4일', '오늘·내일·모레'
WHEN = re.compile(
    r"(?P<next>다음\s*주\s*)?(?P<this>이번\s*주\s*)?(?P<wd>[월화수목금토일])요일(?P<until>\s*까지)?"
    r"|\((?P<pwd>[월화수목금토일])\)"
    r"|(?P<m>\d{1,2})\s*[/월]\s*(?P<d>\d{1,2})\s*일?"
    r"|(?P<rel>오늘|내일|모레)")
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


ICON = {"sunny": "sun", "clear-night": "moon", "partlycloudy": "partly", "cloudy": "cloud",
        "rainy": "rain", "pouring": "rain", "snowy": "snow", "snowy-rainy": "snow", "hail": "snow",
        "fog": "fog", "lightning": "bolt", "lightning-rainy": "bolt", "windy": "wind", "windy-variant": "wind"}


def _cloud(g, cx, cy, s, grow, fill):
    """구름 모양(동그라미 셋 + 둥근 바닥). grow만큼 키워 검게 칠한 뒤 원래 크기로 희게 칠하면 테두리가 된다."""
    for x, y, r in ((cx - 0.20 * s, cy + 0.04 * s, 0.20 * s), (cx + 0.06 * s, cy - 0.08 * s, 0.27 * s),
                    (cx + 0.30 * s, cy + 0.08 * s, 0.16 * s)):
        r += grow
        g.ellipse([round(x - r), round(y - r), round(x + r), round(y + r)], fill=fill)
    g.rounded_rectangle([round(cx - 0.42 * s - grow), round(cy + 0.02 * s - grow),
                         round(cx + 0.46 * s + grow), round(cy + 0.24 * s + grow)],
                        radius=round(0.11 * s + grow), fill=fill)


def is_night(t, rise, sset):
    """t가 밤 시각인지. rise·sset은 해 뜨는·지는 시각(센서는 '다음' 해돋이라 날짜는 버리고 시:분만 쓴다). 없으면 6시·18시."""
    r = (rise.hour, rise.minute) if rise else (6, 0)
    s = (sset.hour, sset.minute) if sset else (18, 0)
    return (t.hour, t.minute) < r or (t.hour, t.minute) >= s


def draw_icon(g, cond, cx, cy, s, bg=WHITE, night=False):
    """날씨 아이콘을 선으로 그린다(Noto Sans KR에 날씨 기호가 없다). (cx, cy) 가운데, s 대략 한 변 크기.
    night면 해 대신 달(맑음 → 달, 구름 조금 → 달 + 구름)."""
    kind = ICON.get(cond, "cloud")
    if night and kind in ("sun", "partly"):
        kind = "moon" if kind == "sun" else "partly-night"
    w = max(2, round(s / 15))

    def moon(x, y, r):
        g.ellipse([round(x - r), round(y - r), round(x + r), round(y + r)], fill=BLACK)
        r2 = r * 0.85
        ox, oy = x + r * 0.45, y - r * 0.30
        g.ellipse([round(ox - r2), round(oy - r2), round(ox + r2), round(oy + r2)], fill=bg)

    def sun(x, y, r, rays=True):
        g.ellipse([round(x - r), round(y - r), round(x + r), round(y + r)], outline=BLACK, width=w)
        if rays:
            for k in range(8):
                a = math.pi * k / 4
                g.line([round(x + math.cos(a) * r * 1.45), round(y + math.sin(a) * r * 1.45),
                        round(x + math.cos(a) * r * 1.95), round(y + math.sin(a) * r * 1.95)], fill=BLACK, width=w)

    def cloud(x, y, sc):
        _cloud(g, x, y + 0.05 * sc, sc, w, BLACK)
        _cloud(g, x, y + 0.05 * sc, sc, 0, bg)

    if kind == "sun":
        sun(cx, cy, s * 0.22)
    elif kind == "moon":
        moon(cx, cy, s * 0.30)
    elif kind == "partly":
        sun(cx - s * 0.20, cy - s * 0.16, s * 0.15)
        cloud(cx + s * 0.06, cy + s * 0.08, s * 0.80)
    elif kind == "partly-night":
        moon(cx - s * 0.18, cy - s * 0.14, s * 0.22)
        cloud(cx + s * 0.06, cy + s * 0.08, s * 0.80)
    elif kind in ("rain", "snow", "bolt"):
        cloud(cx, cy - s * 0.14, s * 0.90)
        top, bot = cy + s * 0.22, cy + s * 0.40
        if kind == "rain":
            for dx in (-0.20, 0.0, 0.20):
                x = cx + dx * s
                g.line([round(x), round(top), round(x - s * 0.06), round(bot)], fill=BLACK, width=w)
        elif kind == "snow":
            r = max(2, w)
            for dx in (-0.20, 0.0, 0.20):
                x, y = cx + dx * s, (top + bot) / 2
                g.ellipse([round(x - r), round(y - r), round(x + r), round(y + r)], fill=BLACK)
        else:
            pts = [(cx + 0.04 * s, top - 0.04 * s), (cx - 0.08 * s, cy + 0.32 * s), (cx + 0.02 * s, cy + 0.32 * s),
                   (cx - 0.06 * s, cy + 0.48 * s), (cx + 0.12 * s, cy + 0.27 * s), (cx + 0.02 * s, cy + 0.27 * s)]
            g.polygon([(round(x), round(y)) for x, y in pts], fill=BLACK)
    elif kind == "fog":
        for k, (a, b) in enumerate(((-0.36, 0.30), (-0.28, 0.38), (-0.36, 0.22))):
            y = cy + (k - 1) * s * 0.22
            g.line([round(cx + a * s), round(y), round(cx + b * s), round(y)], fill=BLACK, width=w)
    elif kind == "wind":
        for k, (a, b) in enumerate(((-0.38, 0.20), (-0.38, 0.34), (-0.38, 0.10))):
            y = cy + (k - 1) * s * 0.22
            g.line([round(cx + a * s), round(y), round(cx + b * s), round(y)], fill=BLACK, width=w)
            g.arc([round(cx + b * s - 0.10 * s), round(y - 0.20 * s), round(cx + b * s + 0.10 * s), round(y)],
                  start=270, end=90, fill=BLACK, width=w)
    else:
        cloud(cx, cy, s)


def pill_w(g, F, text, size=26):
    """pill()이 그릴 꼬리표의 너비."""
    return g.textlength(text, font=F(size, True)) + 32


def pill(g, F, text, x, cy, filled, size=26):
    """둥근 꼬리표. filled면 검은 바탕에 흰 글씨, 아니면 테두리만. 오른쪽 끝 x를 돌려준다."""
    f = F(size, True)
    tw = g.textlength(text, font=f)
    h = size + 16
    box = [x, round(cy - h / 2), round(x + tw + 32), round(cy + h / 2)]
    if filled:
        g.rounded_rectangle(box, radius=h // 2, fill=BLACK)
    else:
        g.rounded_rectangle(box, radius=h // 2, outline=BLACK, width=3)
    g.text((x + 16 + tw / 2, cy), text, font=f, fill=WHITE if filled else BLACK, anchor="mm")
    return box[2]


def footer(g, F, left=""):
    """바닥 줄 + 왼쪽 작은 글씨. 줄 아래 가운데·오른쪽은 앱이 페이지 점과 배터리를 얹는다."""
    g.rectangle([24, FOOT, W - 24, FOOT + 2], fill=BLACK)
    if left:
        g.text((24, FOOT + 31), left, font=F(22), fill=DARK, anchor="lm")


def page_head(g, F, title, page=0, pages=0):
    """메인 밖 페이지 맨 위: 큰 제목 + 오른쪽 'N / M' + 굵은 줄. 그 아래 첫 y를 돌려준다."""
    g.text((24, 68), title, font=F(44, True), fill=BLACK, anchor="ls")
    if page and pages:
        g.text((W - 24, 68), f"{page} / {pages}", font=F(34, True), fill=BLACK, anchor="rs")
    g.rectangle([24, 86, W - 24, 90], fill=BLACK)
    return 108


def render(d, font_path, now=None, rows=(), teaser=""):
    """메인(W×H). d: 상태값 dict (collect() 참고). 왼쪽 위(시계 자리)와 바닥 줄 아래 오른쪽은 비운다(앱이 얹는다).
    rows: 아래 상자에 한 줄씩 쓸 [{'tag', 'title', 'extras', 'day'}] (box_rows() 결과: 학교·유치원). 없으면 teaser 한 줄.
    흑백 Image를 돌려준다."""
    now = now or datetime.now(TZ)
    today = now.date()
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    rise, sset = local(d.get("sunrise")), local(d.get("sunset"))

    # 아래 상자를 먼저 재 둔다: 글이 두 줄로 늘면 일별 예보를 하루 줄인다.
    box, legend = [], None  # box: [(꼬리표, 채움, 글씨 크기, [줄])]
    if rows:
        lday = next((r["day"] for r in rows if r.get("day")), None)
        legend = day_title(lday, today) if lday else None
        for r in rows:
            title = r["title"]
            if r.get("day") and r["day"] != lday:  # 상자 날짜와 다른 날 것만 앞에 날을 붙인다
                title = f"{short_day(r['day'], today)} {title}"
            width = W - 44 - (44 + pill_w(g, F, r["tag"], 24) + 16)
            box.append((r["tag"], r["tag"] == "학교", *row_text(g, F, title, r.get("extras") or [], width)))
    elif teaser:
        box.append(("다음", False, *row_text(g, F, teaser, [], W - 44 - (44 + pill_w(g, F, "다음", 24) + 16))))
    ROW, MORE = 58, 36  # 상자 한 줄 높이, 줄이 늘 때마다 더하는 높이
    pad = 24 if legend else 14
    bh = pad + sum(ROW + MORE * (len(ls) - 1) for *_, ls in box) + 10
    ndays = max(2, min(3, (FOOT - 30 - bh - 556) // 58)) if box else 4

    # 1) 시계 오른쪽: 현재 기온 + 아이콘, 날씨·체감, 습도·바람
    g.rectangle([CLOCK_W, 34, CLOCK_W + 2, 186], fill=BLACK)
    x0, icon = CLOCK_W + 24, 76
    temp = f"{num(d.get('temp'), 1)}°"
    for size in (88, 80, 72, 64):
        if g.textlength(temp, font=F(size, True)) <= W - 24 - icon - 14 - x0:
            break
    g.text((x0, 106), temp, font=F(size, True), fill=BLACK, anchor="ls")
    draw_icon(g, d.get("condition"), W - 24 - icon / 2, 72, icon, night=is_night(now, rise, sset))
    cond = COND.get(d.get("condition"), d.get("condition") or "-")
    g.text((x0, 148), fit(g, f"{cond} · 체감 {num(d.get('feels'), 1)}°", F(22), W - 24 - x0),
           font=F(22), fill=BLACK, anchor="ls")
    sub = f"습도 {num(d.get('humidity'))}% · 바람 {num(d.get('wind'))}km/h"
    rain = d.get("rain_1h")
    if rain not in (None, "", "0", "0.0", "unknown", "unavailable"):
        sub += f" · 강수 {rain}mm"
    g.text((x0, 182), fit(g, sub, F(22), W - 24 - x0), font=F(22), fill=BLACK, anchor="ls")
    g.rectangle([24, 210, W - 24, 214], fill=BLACK)

    # 2) 미세먼지 / 실내
    y = 230
    g.text((24, y), f"미세먼지 {AIR.get(d.get('air'), '-')}", font=F(32, True), fill=BLACK)
    g.text((24, y + 46), f"PM10 {num(d.get('pm10'))} · PM2.5 {num(d.get('pm25'))}", font=F(26), fill=BLACK)
    g.text((x0, y), "실내", font=F(32, True), fill=BLACK)
    g.text((x0, y + 46), f"{num(d.get('in_temp'), 1)}° · {num(d.get('in_hum'))}%", font=F(26), fill=BLACK)
    g.rectangle([24, 322, W - 24, 323], fill=BLACK)

    # 3) 시간별 예보: 앞으로 3시간 간격 6칸
    y = 338
    hourly = [h for h in (d.get("hourly") or []) if (local(h.get("datetime")) or now) >= now.replace(minute=0, second=0, microsecond=0)]
    cw = (W - 48) / 6
    for i, h in enumerate(hourly[0:18:3][:6]):
        x = 24 + i * cw + cw / 2
        t = local(h.get("datetime"))
        g.text((x, y), f"{t.hour:02d}시" if t else "-", font=F(24), fill=BLACK, anchor="mt")
        draw_icon(g, h.get("condition"), x, y + 60, 44, night=bool(t) and is_night(t, rise, sset))
        g.text((x, y + 92), f"{num(h.get('temperature'))}°", font=F(32, True), fill=BLACK, anchor="mt")
        g.text((x, y + 136), f"{num(h.get('precipitation_probability'))}%", font=F(24), fill=BLACK, anchor="mt")
    g.rectangle([24, 518, W - 24, 519], fill=BLACK)

    # 4) 일별 예보: 내일부터 (아래 상자가 없으면 4일, 있으면 3일, 상자 글이 길면 2일)
    y = 534
    days = [x for x in (d.get("daily") or []) if (local(x.get("datetime")) or now).date() > today] or (d.get("daily") or [])
    for day in days[:ndays]:
        t = local(day.get("datetime"))
        cy = y + 26
        g.text((30, cy), DAYS[t.weekday()] if t else "-", font=F(32, True), fill=BLACK, anchor="lm")
        draw_icon(g, day.get("condition"), 120, cy, 36)
        g.text((152, cy), COND.get(day.get("condition"), "-"), font=F(30), fill=BLACK, anchor="lm")
        g.text((x0 + 20, cy), f"{num(day.get('templow'))}° / {num(day.get('temperature'))}°", font=F(32, True),
               fill=BLACK, anchor="lm")
        g.text((W - 30, cy), f"{num(day.get('precipitation_probability'))}%", font=F(28), fill=BLACK, anchor="rm")
        y += 58

    # 5) 학교(검은 꼬리표)·유치원(테두리 꼬리표) 한 줄씩(자세한 건 다음 페이지), 없으면 다음 일정 한 줄.
    #    날짜는 상자 위 테두리에 한 번('오늘 12/4 (금)'). 상자는 바닥 줄 쪽에 붙인다.
    if box:
        top = max(y + 22, FOOT - 30 - bh)
        g.rounded_rectangle([24, top, W - 24, top + bh], radius=20, outline=BLACK, width=3)
        if legend:
            lf = F(24, True)
            g.rectangle([38, top - 16, 38 + g.textlength(legend, font=lf) + 20, top + 16], fill=WHITE)
            g.text((48, top + 1), legend, font=lf, fill=BLACK, anchor="lm")
        ry = top + pad
        for tag, filled, size, ls in box:
            cy = ry + ROW // 2
            x = pill(g, F, tag, 44, cy, filled, size=24) + 16
            for k, line in enumerate(ls):
                g.text((x, cy + k * MORE), line, font=F(size, True), fill=BLACK, anchor="lm")
            ry += ROW + MORE * (len(ls) - 1)

    # 6) 바닥: 일출·일몰 (가운데 페이지 점, 오른쪽 배터리·갱신 시각은 앱이 얹는다)
    footer(g, F, f"일출 {rise:%H:%M} · 일몰 {sset:%H:%M}" if rise and sset else "")
    return img


def clip(g, text, f, width):
    """뒤를 잘라 끝에 …를 붙여 width 안에 넣는다 (뒤에 글이 더 있다는 표시)."""
    while text and g.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def text_lines(g, text, f, width, n=2):
    """글을 n줄까지 나눈다. 띄어쓰기에서 줄을 바꾸고, 넘치면 마지막 줄 끝을 …로."""
    parts = pack(g, text.split(), f, width, sep=" ") or [""]
    if len(parts) > n:
        parts = parts[:n - 1] + [clip(g, parts[n - 1], f, width)]
    return parts


def draw_agenda(g, F, items, today, y, bottom, rest, empty):
    """학교 알림장과 유치원 알림을 같은 꼴로 그린다.
    items: [{'day': date|None, 'end': date|None, 'text', 'note', 'bring'}] (날짜순, bring은 준비물 이름 목록 또는 참/거짓).
    가장 가까운 날의 것(3개까지)은 상자에 '[오늘]' + '• 글'(그 아래 '□ 준비물'), 그 뒤는 날짜 칸 + '• 글'(같은 날은 날짜 한 번),
    날짜 없는 것은 rest 제목 아래 '□'(준비물)·'•'. 항목마다 '•'를 붙여 두 줄로 넘어간 글과 다음 항목이 섞여 보이지 않게 한다.
    글은 두 줄까지, bottom을 넘지 않는다. 다 그린 뒤의 y를 돌려준다."""
    X, LH, B = 176, 40, 26  # 날짜 칸 너비, 줄 높이, '•' 다음 글 들여쓰기
    tf, sf = F(30, True), F(26)

    def head(it):
        return it["text"] + (f" ({it['note']})" if it.get("note") else "")

    def things(it):
        b = it.get("bring")
        return "   ".join("□ " + x for x in b) if isinstance(b, (list, tuple)) else ""

    def label_font(label, room):
        lf = F(28, True)
        for size in (24, 20):
            if g.textlength(label, font=lf) <= room:
                break
            lf = F(size, True)
        return lf

    if not items:
        g.text((24, y), empty, font=F(30), fill=GRAY)
        return y + 44
    dated = [i for i in items if i.get("day")]
    if dated:
        key = (dated[0]["day"], dated[0].get("end"))
        group = [i for i in dated if (i["day"], i.get("end")) == key][:3]
        dated = [i for i in dated if not any(i is j for j in group)]
        blocks = [(text_lines(g, head(it), tf, W - X - B - 42), things(it)) for it in group]
        h = 18 + sum(LH * len(ls) + (36 if b else 0) for ls, b in blocks) + 8 * (len(blocks) - 1) + 12
        g.rounded_rectangle([24, y, W - 24, y + h], radius=14, outline=BLACK, width=3)
        label = f"[{span_label(key[0], key[1], today)}]"
        g.text((42, y + 20), label, font=label_font(label, X - 52), fill=BLACK)
        ty = y + 18
        for ls, b in blocks:
            g.text((X, ty), "•", font=tf, fill=BLACK)
            for line in ls:
                g.text((X + B, ty), line, font=tf, fill=BLACK)
                ty += LH
            if b:
                g.text((X + B, ty + 2), fit(g, b, sf, W - X - B - 42), font=sf, fill=BLACK)
                ty += 36
            ty += 8
        y += h + 16
    last = None
    for it in dated:
        if y + LH > bottom:
            break
        ls, b = text_lines(g, head(it), tf, W - X - B - 24), things(it)
        if y + LH * len(ls) > bottom:
            ls = [clip(g, ls[0], tf, W - X - B - 24)]
        label = span_label(it["day"], it.get("end"), today)
        if label != last:
            g.text((24, y + 2), label, font=label_font(label, X - 30), fill=BLACK)
            last = label
        g.text((X, y), "•", font=tf, fill=BLACK)
        for line in ls:
            g.text((X + B, y), line, font=tf, fill=BLACK)
            y += LH
        if b and y + 36 <= bottom:
            g.text((X + B, y), fit(g, b, sf, W - X - B - 24), font=sf, fill=DARK)
            y += 36
        y += 10
    undated = [i for i in items if not i.get("day")]
    if undated and y + 40 + LH <= bottom:
        g.text((24, y), rest, font=F(26, True), fill=DARK)
        y += 40
        for it in undated:
            if y + LH > bottom:
                break
            b = it.get("bring")
            text = head(it) + (" · " + " · ".join(b) if isinstance(b, (list, tuple)) and b else "")
            ls = text_lines(g, text, tf, W - 84)
            if y + LH * len(ls) > bottom:
                ls = [clip(g, ls[0], tf, W - 84)]
            g.text((24, y), "□" if b else "•", font=tf, fill=BLACK)
            for line in ls:
                g.text((60, y), line, font=tf, fill=BLACK)
                y += LH
            y += 4
    return y


KIDS_REST, KIDS_EMPTY = "요즘 챙길 것", "다가오는 일정·준비물 없음"


def render_detail(school, items, font_path, now=None, label="하이클래스", pages=3):
    """알림장 페이지(메인 다음, W×H). 메인 상자의 학교·유치원 줄을 자세히, 두 칸 모두 같은 꼴(draw_agenda)로 보여 준다.
    위: 학교 알림장 school(school_items() 결과, None이면 칸 없음), 아래: 유치원 알림 items. label: 알림장 출처·상태."""
    now = now or datetime.now(TZ)
    today = now.date()
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    y = page_head(g, F, "알림장", 2, pages)
    if school is not None:
        files = next((i["files"] for i in school if i.get("files")), 0)
        if files and "로그인" not in label:
            label += f" · 첨부 {files}"
        pill(g, F, "학교 알림장", 24, y + 24, True, 28)
        g.text((W - 24, y + 24), label, font=F(22), fill=BLACK if "로그인" in label else GRAY, anchor="rm")
        y += 62
        # 유치원 알림 높이를 빈 그림에 그려 재고, 남는 높이를 학교 알림장에 준다(적어도 200px).
        kids = draw_agenda(ImageDraw.Draw(Image.new("L", (W, H))), F, items, today, 0, 10 ** 6, KIDS_REST, KIDS_EMPTY)
        bottom = max(y + 200, FOOT - 10 - kids - 88)
        y = draw_agenda(g, F, school, today, y, bottom, "요즘 알림", "다가오는 알림장 일정 없음") + 4
        g.rectangle([24, y, W - 24, y + 4], fill=BLACK)
        y += 22
    pill(g, F, "유치원 알림장", 24, y + 24, False, 28)  # 학교는 검게 채운 꼬리표, 유치원은 테두리만 (메인 상자와 같다)
    g.text((W - 24, y + 24), "키즈노트", font=F(22), fill=GRAY, anchor="rm")
    y += 62
    draw_agenda(g, F, items, today, y, FOOT - 10, KIDS_REST, KIDS_EMPTY)
    footer(g, F)
    return img


def render_menu(days, font_path, now=None, pages=3):
    """days: [{'title': '오늘 12/3 (목)', 'label', 'src', 'note', 'morning': [...], 'lunch': [...], 'afternoon': [...]}] 최대 2개.
    메인 밖 페이지(시계 없음)라 W×H. 맨 위 '식단 3 / N', 날짜마다 꼬리표(오늘은 검게)."""
    now = now or datetime.now(TZ)
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    y0 = page_head(g, F, "유치원 식단", 3, pages)
    half = (FOOT - 10 - y0) // 2
    for k, d in enumerate(days[:2]):
        top = y0 + k * half
        y = top
        if k:
            g.rectangle([24, y - 14, W - 24, y - 11], fill=BLACK)
        x = pill(g, F, d["title"], 24, y + 24, k == 0, 28) + 16
        if d.get("label"):
            g.text((x, y + 24), fit(g, d["label"], F(28, True), W - x - 130), font=F(28, True), fill=DARK, anchor="lm")
        y += 66  # 출처(키즈노트/식단표)는 쓰지 않는다: 제목이 이미 '유치원 식단'이고, 특이사항(무데이 등)만 꼬리표 옆에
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
    footer(g, F)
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


def recent_notes(data, today, days=NOTE_DAYS, limit=10):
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


def render_school(meals, items, font_path, now=None, foot="", pages=4):
    """학교 페이지(메인 밖, 시계 없음, W×H. 맨 위 '학교 4 / N'). 위: 급식 두 날 meals [{'title', 'dishes': [...], 'kcal', 'note'}],
    아래: 학사일정 items (neis.upcoming() 결과). foot: 왼쪽 아래 작은 글씨(출처, 받은 날, 빠진 줄).
    학교 알림장은 메인 다음 페이지(render_detail)에 있다."""
    now = now or datetime.now(TZ)
    today = now.date()
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    y = page_head(g, F, "학교 급식·일정", 4, pages)
    for k, m in enumerate(meals[:2]):
        if k:
            g.rectangle([24, y, W - 24, y + 1], fill=GRAY)
            y += 14
        pill(g, F, m["title"], 24, y + 24, k == 0, 28)
        g.text((W - 24, y + 24), "학교 급식" + (f" · {m['kcal']}" if m.get("kcal") else ""), font=F(22), fill=GRAY, anchor="rm")
        y += 62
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
    pill(g, F, "학사일정", 24, y + 24, False, 28)
    y += 62
    row = 46
    X = 190  # 날짜 칸 너비
    for it in items:
        if y > FOOT - 90:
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
        g.text((24, FOOT - 36), foot, font=F(22), fill=GRAY)
    footer(g, F)
    return img


REST_FILL = 225  # 쉬는 날 칸 바탕(평평한 회색)
HOL_SHADE = 75   # 공휴일 칸: 위(바탕색)에서 맨 아래까지 이만큼 어두워진다 (2026-12-05 사용자 요청: 명절이 구분되게)


def hol_fill(w, h, base):
    """공휴일 칸 바탕(w×h): 글자가 있는 위쪽은 base 그대로, 아래로 갈수록 진해지는 그라데이션.
    전자잉크는 16단계 회색이라 그대로 두면 계단이 지므로 사진처럼 오차 확산한다."""
    col = Image.new("L", (1, h))
    col.putdata([round(base - HOL_SHADE * (y / max(1, h - 1)) ** 1.6) for y in range(h)])
    return photos.dither(col.resize((w, h)))


# 달력 아래 가족 메모 칸 (2026-12-05 사용자 요청): 채팅처럼 가장 최근에 쓴 메모가 맨 아래,
# 새 메모가 오면 예전 것이 한 줄씩 위로 밀려 올라간다. 칸 크기는 늘 같다(앱의 날짜 누르기 자리가 흔들리지 않게).
MEMO_ROWS, MEMO_LH, MEMO_HEAD = 4, 44, 30  # 보일 메모 수, 한 줄 높이, '메모' 제목 줄 높이
MEMO_BOTTOM = FOOT - 8
MEMO_TOP = MEMO_BOTTOM - MEMO_ROWS * MEMO_LH - MEMO_HEAD  # 제목 줄 위
CAL_BOTTOM = MEMO_TOP - 14  # 달력 칸 아래 끝


def cal_geom(md_, y0=108):
    """달력 칸 자리: (앞 빈칸 수, 줄 수, 칸 너비, 칸 시작 y, 칸 높이). 앱이 누른 날짜를 찾을 때도 같은 값(cal_json)."""
    lead = (date(md_["year"], md_["month"], 1).weekday() + 1) % 7  # 일요일 시작
    rows = (lead + len(md_["days"]) + 6) // 7
    gy = y0 + 38
    return lead, rows, (W - 48) / 7, gy, (CAL_BOTTOM - gy) / rows


def cal_json(md_):
    """앱의 날짜 누르기용: 칸 자리 + 날마다 근무·공휴일·일정 전부(달력 칸에선 잘린 것까지)."""
    lead, rows, cw, gy, rh = cal_geom(md_)
    days = {}
    for d, i in md_["days"].items():
        t = md_["types"].get(i["shift"]) or {}
        days[str(d.day)] = {"shift": i["shift"], "name": t.get("name") or i["shift"], "rest": i["rest"],
                            "hol": i["hol"], "events": i["events"]}
    return {"year": md_["year"], "month": md_["month"], "x": 24, "lead": lead, "rows": rows,
            "cw": cw, "gy": gy, "rh": rh, "days": days}


def render_calendar(md_, font_path, now=None, feed=()):
    """달력 페이지(W×H): 언제쉬어 내 근무 + 가족 일정, 아래엔 가족 메모 칸. md_: sin.month_data() 결과,
    feed: sin.memo_feed() 결과(쓴 때 최근 것 먼저). 쉬는 날은 칸을 칠하고 근무 글자를 검은 딱지로,
    공휴일은 칸 아래쪽으로 진해지는 그라데이션 + 굵은 이름, 오늘은 굵은 테두리. 칸에 안 들어가는 일정은 '+N'."""
    now = now or datetime.now(TZ)
    today = now.date()
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    y0 = page_head(g, F, f"{md_['year']}년 {md_['month']}월")
    lead, rows, cw, gy, rh = cal_geom(md_, y0)
    for i, wd in enumerate("일월화수목금토"):
        g.text((24 + cw * i + cw / 2, y0), wd, font=F(24, True), fill=BLACK if i in (0, 6) else DARK, anchor="ma")
    ev_f, line = F(19), 23  # 메모 칸만큼 칸이 낮아져서 줄 간격을 좁혔다 (6줄 달도 일정 두 줄)
    for d, info in md_["days"].items():
        n = lead + d.day - 1
        x0, top = 24 + cw * (n % 7), gy + rh * (n // 7)
        x1, bot = x0 + cw, top + rh
        if info["hol"]:  # 쉬는 날이기도 하면 회색에서 시작한다
            img.paste(hol_fill(round(x1) - round(x0) + 1, round(bot) - round(top) + 1, REST_FILL if info["rest"] else WHITE),
                      (round(x0), round(top)))
        elif info["rest"]:
            g.rectangle([x0, top, x1, bot], fill=REST_FILL)
        g.rectangle([x0, top, x1, bot], outline=GRAY, width=1)
        if d == today:
            g.rectangle([x0 + 2, top + 2, x1 - 2, bot - 2], outline=BLACK, width=5)
        red = n % 7 == 0 or info["hol"]  # 흑백이라 빨간 날은 굵게+밑줄
        g.text((x0 + 8, top + 6), str(d.day), font=F(26, True), fill=BLACK if red or d >= today else DARK)
        if red:
            tw = g.textlength(str(d.day), font=F(26, True))
            g.rectangle([x0 + 8, top + 38, x0 + 8 + tw, top + 40], fill=BLACK)
        k = info["shift"]
        if k:
            f = F(26 if len(k) == 1 else 20, True)
            cx, cy = x1 - 26, top + 22
            if info["rest"]:
                tw = max(36, g.textlength(k, font=f) + 12)
                g.rounded_rectangle([cx + 18 - tw, cy - 17, cx + 18, cy + 17], 6, fill=BLACK)
                g.text((cx + 18 - tw / 2, cy), k, font=f, fill=WHITE, anchor="mm")
            else:
                g.text((cx + 18, cy), k, font=f, fill=BLACK, anchor="rm")
        # '대체공휴일(설날)'은 칸에 안 들어가서 '대체휴일'로 (날짜 누르면 뜨는 창엔 전체 이름)
        hol = "대체휴일" if info["hol"].startswith("대체공휴일") else info["hol"]
        texts = ([hol] if hol else []) + info["events"]
        room = max(0, int((bot - top - 46) // line))
        for j, t in enumerate(texts[:room]):
            f = F(19, True) if info["hol"] and j == 0 else ev_f  # 공휴일 이름은 굵게
            if j == room - 1 and len(texts) > room:
                t, f = f"+{len(texts) - j}", ev_f
            g.text((x0 + 6, top + 44 + j * line), fit(g, t, f, cw - 10), font=f, fill=BLACK)
    draw_memo_feed(g, F, feed, now)
    footer(g, F)
    return img


def draw_memo_feed(g, F, feed, now):
    """달력 아래 메모 칸: 맨 아래 줄이 가장 최근에 쓴 메모, 위로 갈수록 예전 것 (MEMO_ROWS개까지).
    한 줄: 메모 날짜 · 첫 줄 글(시간이 있으면 앞에) · 오른쪽 끝에 쓴 사람과 쓴 때."""
    today = now.date()
    hf, df, tf, mf = F(22, True), F(22, True), F(24), F(19)
    mid = MEMO_TOP + MEMO_HEAD / 2
    g.text((24, mid), "메모", font=hf, fill=BLACK, anchor="lm")
    g.rectangle([24 + g.textlength("메모", font=hf) + 12, mid - 1, W - 24, mid], fill=GRAY)
    if not feed:
        g.text((W / 2, MEMO_BOTTOM - MEMO_ROWS * MEMO_LH / 2), "가족 메모가 없어요", font=F(22), fill=GRAY, anchor="mm")
        return
    dw = g.textlength("12/30 수", font=df) + 16  # 날짜 칸 너비
    shown = feed[:MEMO_ROWS]
    for i, m in enumerate(shown):  # i = 0 이 맨 아래(가장 최근)
        bot = MEMO_BOTTOM - i * MEMO_LH
        cy = bot - MEMO_LH / 2
        if i < len(shown) - 1:  # 위 메모와 사이 줄
            g.rectangle([24, bot - MEMO_LH, W - 24, bot - MEMO_LH], fill=REST_FILL)
        g.text((24, cy), day_label(m["date"], today), font=df, fill=BLACK if m["date"] >= today else DARK, anchor="lm")
        meta = " · ".join(x for x in (m["who"], note_when(m, now)) if x)
        mw = g.textlength(meta, font=mf)
        g.text((W - 24, cy), meta, font=mf, fill=DARK, anchor="rm")
        text = f"{m['time']} {m['text']}" if m["time"] else m["text"]
        x = 24 + dw
        g.text((x, cy), fit(g, text, tf, W - 24 - mw - 16 - x), font=tf, fill=BLACK, anchor="lm")


# 포스트잇 페이지는 채팅처럼: 가장 최근 것이 맨 아래, 새 글이 오면 예전 것이 위로 밀려 올라간다 (2026-12-05 사용자 요청).
# 넓은 카드 한 줄에 하나, 글 길이만큼 높이. 위에 안 들어가는 예전 것은 다음 장으로.
NOTE_X0, NOTE_X1 = 24, W - 30   # 카드 좌우 (오른쪽 6은 그림자)
NOTE_GAP, NOTE_MAX_LINES = 18, 6  # 카드 사이, 카드 하나에 보일 본문 줄 수(넘치면 '…')
NOTE_TOP, NOTE_BOTTOM = 118, FOOT - 16  # 카드가 들어가는 높이 (제목 줄 아래 ~ 바닥 줄 위)


def board_layout(g, F, n):
    """포스트잇 한 장 → (제목 줄 [글], 본문 줄 [(글, 끝냄, 할 일 첫 줄인지)], 카드 높이)."""
    hf, bf, lh = F(30, True), F(28), 40
    inner = NOTE_X1 - NOTE_X0 - 36
    is_list = n.get("type") == "list"
    ind = 36 if is_list else 0  # 할 일 칸 자리 (글꼴에 ☐☑가 없어서 직접 그린다)
    heads = wrap(g, sin.note_title(n), hf, inner)[:2] if is_list or n.get("title") else []
    body = []
    for text, done in sin.note_lines(n):
        for j, part in enumerate(wrap(g, text, bf, inner - ind) or [""]):
            body.append((part, done, j == 0))
    while body and not body[-1][0].strip():  # 끝의 빈 줄
        body.pop()
    if len(body) > NOTE_MAX_LINES:
        body = body[:NOTE_MAX_LINES - 1] + [("…", False, False)]
    h = 16 + len(heads) * (lh + 2) + (4 if heads else 0) + len(body) * lh + 40  # 40: 아래 이름·날짜 줄
    return heads, body, max(h, 96)


def board_pages(notes, font_path):
    """그 달 포스트잇(최근 것 먼저)을 장으로 나눈다: 1장은 최근 것부터 아래에서 위로 들어가는 만큼, 2장은 그다음 예전 것들."""
    g = ImageDraw.Draw(Image.new("L", (1, 1)))
    F = lambda s, b=False: font(font_path, s, b)
    room = NOTE_BOTTOM - NOTE_TOP
    pages, cur, used = [], [], 0
    for n in notes:
        h = min(board_layout(g, F, n)[2], room)
        if cur and used + NOTE_GAP + h > room:
            pages.append(cur)
            cur, used = [], 0
        used += (NOTE_GAP if cur else 0) + h
        cur.append(n)
    return pages + [cur] if cur or not pages else pages


def note_when(n, now):
    """포스트잇 붙인 때: '오늘 오후 3:05', '어제', '12월 3일'. 모르면 ''."""
    t = n.get("t")
    if not isinstance(t, (int, float)) or t <= 0:
        return ""
    dt = datetime.fromtimestamp(t / 1000, TZ)
    if dt.date() == now.date():
        return f"오늘 {'오전' if dt.hour < 12 else '오후'} {dt.hour % 12 or 12}:{dt.minute:02d}"
    if dt.date() == now.date() - timedelta(days=1):
        return "어제"
    return f"{dt.month}월 {dt.day}일"


def render_board(notes, title, page, pages, font_path, now=None):
    """포스트잇 페이지(W×H). notes: 이 장 몫, 최근 것 먼저(board_pages). 맨 아래부터 위로 쌓는다."""
    now = now or datetime.now(TZ)
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    page_head(g, F, title, page, pages)
    if not notes:
        g.text((W / 2, (NOTE_TOP + FOOT) / 2), "이 달 포스트잇이 없어요", font=F(32), fill=GRAY, anchor="mm")
    hf, bf, lh = F(30, True), F(28), 40
    x0, x1, bot = NOTE_X0, NOTE_X1, NOTE_BOTTOM
    for n in notes:
        heads, body, h = board_layout(g, F, n)
        top = bot - h
        if top < NOTE_TOP:  # board_pages가 나눈 몫이면 생기지 않는다
            break
        g.rectangle([x0 + 6, top + 6, x1 + 6, bot + 6], fill=GRAY)  # 그림자
        g.rectangle([x0, top, x1, bot], fill=WHITE, outline=BLACK, width=3)
        y = top + 16
        for part in heads:
            g.text((x0 + 18, y), part, font=hf, fill=BLACK)
            y += lh + 2
        y += 4 if heads else 0
        is_list = n.get("type") == "list"
        for part, done, head in body:
            x = x0 + 18 + (36 if is_list else 0)
            if is_list and head and part != "…":
                bx, by = x0 + 18, y + 8
                g.rectangle([bx, by, bx + 24, by + 24], outline=GRAY if done else BLACK, width=3)
                if done:
                    g.line([(bx + 5, by + 12), (bx + 10, by + 19), (bx + 20, by + 5)], fill=BLACK, width=4)
            g.text((x, y), part, font=bf, fill=GRAY if done else BLACK)
            if done and part != "…":
                g.rectangle([x, y + 21, x + g.textlength(part, font=bf), y + 22], fill=GRAY)
            y += lh
        if n.get("byName"):
            g.text((x0 + 18, bot - 14), n["byName"], font=F(20), fill=DARK, anchor="ls")
        g.text((x1 - 18, bot - 14), note_when(n, now), font=F(20), fill=DARK, anchor="rs")
        bot = top - NOTE_GAP
    footer(g, F)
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


def school_when(text, posted):
    """알림장 한 줄의 날짜를 올린 날(posted) 기준으로 읽는다 → (날짜 또는 None, 화면에 쓸 글).
    '(금)', '이번 주 금요일', '다음 주 월요일', '12/4', '12월 4일', '오늘·내일·모레'. 요일만 있으면 올린 날 이후 첫 그 요일.
    줄 맨 앞의 날짜 말과 '(금)'은 글에서 뺀다(날짜는 따로 보여 준다). 가운데의 '내일'·'다음 주 …'처럼 날이 지나면
    틀려지는 말은 '12/2(수)'로 바꾸고, '월요일까지'와 날짜 숫자는 그대로 둔다."""
    m = WHEN.search(text)
    if not m:
        return None, text
    if m.group("wd") or m.group("pwd"):
        monday = posted - timedelta(days=posted.weekday())
        d = monday + timedelta(days=DAYS.index(m.group("wd") or m.group("pwd")) + (7 if m.group("next") else 0))
        if d < posted and not m.group("this"):
            d += timedelta(days=7)
    elif m.group("m"):
        try:
            d = date(posted.year, int(m.group("m")), int(m.group("d")))
        except ValueError:
            return None, text
        if (d - posted).days < -180:  # 12월에 올린 '1/5'
            d = d.replace(year=d.year + 1)
    else:
        d = {"오늘": posted, "내일": next_school_day(posted), "모레": posted + timedelta(days=2)}[m.group("rel")]
    at_head = not text[:m.start()].strip()
    relative = m.group("rel") or m.group("next") or m.group("this")
    if m.group("until") or not (at_head or m.group("pwd") or relative):
        return d, text
    mid = "" if at_head or m.group("pwd") else f"{d.month}/{d.day}({DAYS[d.weekday()]})"
    clean = re.sub(r"\s{2,}", " ", text[:m.start()] + mid + text[m.end():])
    clean = re.sub(r"^[\s,:·\-]+", "", clean).strip()
    return d, clean or text


def school_items(notes, today):
    """학교 알림장 글들(recent_notes() 결과) → 유치원 알림과 같은 꼴의 항목
    [{'day', 'end', 'text', 'bring': 참/거짓, 'files'}]. 날짜를 읽은 줄은 그날이 지났으면 빼고,
    날짜 없는 줄은 지난 등교일 이후에 올라온 글의 것만 남긴다. 날짜 있는 것(날짜순) 다음에 날짜 없는 것."""
    since = prev_school_day(today)
    out = []
    for n in notes or []:
        for t in note_items(n["text"]):
            d, text = school_when(t, n["day"])
            if (d is None and n["day"] < since) or (d is not None and d < today):
                continue
            out.append({"day": d, "end": None, "text": text, "bring": bool(BRING.search(t)), "files": n.get("files", 0)})
    out.sort(key=lambda i: i["day"] or date.max)  # 안정 정렬: 같은 날은 새 글 → 글 안 순서
    return out


def target_days(now):
    """메인 상자가 볼 날: 아침(10시 전, 평일)엔 오늘 먼저, 그 뒤엔 다음 등교·등원일."""
    today = now.date()
    return ([today] if now.hour < 10 and today.weekday() < 5 else []) + [next_school_day(today)]


def on_day(it, t):
    start, end = it.get("day"), it.get("end")
    return bool(start) and (start == t or (end is not None and start <= t <= end))


def school_day(school, now):
    """메인 학교 줄 후보 → (그날, [항목]): 유치원처럼 아침(10시 전)엔 오늘 것, 그 뒤엔 다음 등교일 것.
    그날 것이 없으면 날짜 없는 새 알림 (None, [항목])."""
    for t in target_days(now):
        got = [i for i in school if on_day(i, t)]
        if got:
            return t, got
    return None, [i for i in school if not i.get("day")]


def kid_day(items, now):
    """메인 유치원 줄 후보 → (그날, [일정]) (school_day()와 같은 날 고르기). 없으면 (None, [])."""
    for t in target_days(now):
        got = [i for i in items if on_day(i, t)]
        if got:
            return t, got
    return None, []


# 학교 알림장 줄 끝의 '챙겨오기', '준비해 주세요' 같은 말 (메인 한 줄에서는 뺀다. 꼬리표와 괄호로 충분하다)
FILLER = re.compile(
    r"\s*(?:을|를)?\s*(?:(?:챙겨|가져|가지고|준비해|보내)\s*(?:오기|와\s*주세요|오세요|주세요|보내\s*주세요|주시기\s*바랍니다)"
    r"|준비\s*(?:하기|해\s*주세요|바랍니다)|지참\s*(?:하기|해\s*주세요|바랍니다)?)\s*[.!]?$")


def once(text, word="준비물"):
    """word가 여러 번 나오면 처음 것만 남긴다('준비물 안내 - 준비물 색종이' → '준비물 안내 - 색종이')."""
    i = text.find(word)
    if i < 0:
        return text
    return re.sub(r"\s{2,}", " ", text[:i + len(word)] + text[i + len(word):].replace(word, "")).strip()


def school_brief(text):
    """학교 알림장 한 줄을 메인 상자용으로 줄인다 → (제목, [괄호에 넣을 것]). 알림장 페이지는 원문 그대로 둔다.
    'A : B'는 A가 제목이고, B에서 A에 이미 있는 낱말(앞부분이 같은 것 포함)과 끝의 '챙겨오기' 같은 말을 뺀 나머지가 괄호.
    예: '장난감 만들기 준비물 : 장난감 2개 만들 준비물 챙겨오기' → ('장난감 만들기 준비물', ['2개']).
    ':'가 없으면 끝말만 빼고 겹친 '준비물'은 한 번만: '색종이를 챙겨 오세요' → '색종이'."""
    text = text.strip().rstrip(".")
    m = re.match(r"(.{2,30}?[^\d\s])\s*:\s*(?!\d)(.+)$", text)  # '13:00' 같은 시각은 나누지 않는다
    if not m:
        return once(FILLER.sub("", text).strip()) or text, []
    head, body = m.group(1).strip(), FILLER.sub("", m.group(2)).strip()
    seen = head.split()
    keep = [w for w in body.split() if not any(w == s or (len(w) >= 2 and s.startswith(w)) for s in seen)]
    rest = " ".join(keep).strip(" ,")
    return head, ([rest] if rest else [])


def short_day(t, today):
    return day_label(t, today) if t in (today, today + timedelta(days=1)) else f"{DAYS[t.weekday()]}요일"


def day_title(t, today):
    """메인 상자 위 테두리의 날짜: '오늘 12/4 (금)', '내일 12/5 (토)', '월요일 12/7'."""
    head = short_day(t, today)
    return f"{head} {t.month}/{t.day}" + (f" ({DAYS[t.weekday()]})" if head in ("오늘", "내일") else "")


def row_text(g, F, title, extras, width):
    """메인 상자 한 줄: 제목 + (괄호). 한 줄에 들어가는 가장 큰 글씨(30·27·25)와 꼴(띄어 쓴 괄호, 붙인 괄호)을 고르고,
    그래도 안 들어가면 27로 두 줄(그래도 넘치면 끝을 …). 끝이 잘려 준비물이 안 보이는 일을 막는다. → (글씨 크기, [줄])"""
    variants = [title]
    if extras:
        variants = [f"{title} ({' · '.join(extras)})", f"{title}({'·'.join(e.replace(' ', '') for e in extras)})"]
    for size in (30, 27, 25):
        for v in variants:
            if g.textlength(v, font=F(size, True)) <= width:
                return size, [v]
    return 27, text_lines(g, variants[0], F(27, True), width, 2)


def box_rows(school, kids):
    """메인 아래 상자 줄 [{'tag', 'title', 'extras', 'day'}]: 학교 한 줄, 유치원 한 줄(있는 것만).
    school·kids: school_day()·kid_day() 결과. 여러 개면 준비물인 것을 고른다.
    학교는 school_brief()로 줄이고, 유치원은 일정 이름 + (일정 메모 · 준비물)."""
    rows = []
    sd, sl = school
    if sl:
        it = next((i for i in sl if i.get("bring")), sl[0])
        title, extras = school_brief(it["text"])
        rows.append({"tag": "학교", "title": title, "extras": extras, "day": sd})
    kd, kl = kids
    if kl:
        it = next((i for i in kl if i.get("bring")), kl[0])
        if banner_ok(it):  # LLM이 합칠 때 같이 만든 한 줄 요약
            rows.append({"tag": "유치원", "title": it["banner"].strip(), "extras": [], "day": kd})
        else:
            extras = ([it["note"]] if it.get("note") else []) + list(it.get("bring") or [])
            rows.append({"tag": "유치원", "title": it["text"], "extras": extras, "day": kd})
    return rows


def tidy_note(note):
    """일정 메모의 머리말이 뒤에 또 나오면 머리말을 뗀다: '복장: 편한 복장' → '편한 복장' (모델마다 쓰는 꼴이 다르다)."""
    m = re.match(r"([^:：]{1,6})\s*[:：]\s*(.+)$", note)
    return m.group(2).strip() if m and m.group(1).strip() and m.group(1).strip() in m.group(2) else note


# 문장 끝말 (모델이 '겉옷은 날씨에 알맞게' + note '입혀주세요'처럼 한 문장을 나눠 넣을 때가 있다)
ENDING = re.compile(r"(?:주세요|바랍니다|합니다|입니다|됩니다|하기|세요|해요|니다)[.!]?$")  # '필요' 같은 말은 안 걸리게 '요' 하나로는 안 본다


def tidy_item(text, note):
    """일정 글과 메모를 정리한다 → (글, 메모). 메모가 띄어쓰기 없는 문장 끝말 한 낱말이면('입혀주세요')
    괄호 메모가 아니라 글의 끝이므로 글에 붙인다. '편한 복장', '취소', '날짜 변경' 같은 메모는 그대로."""
    note = tidy_note(note)
    if note and " " not in note and len(note) <= 8 and ENDING.search(note):
        return f"{text} {note}".strip(), ""
    return text, note


def banner_ok(it):
    """LLM이 준 메인 한 줄(banner)을 쓸지. 24자 이내, 괄호·[반] 없이, 낱말마다 그 일정의 text·note·bring에 글자 그대로 있고
    (무료 모델은 글자를 바꿔 쓰기도 한다: 담그기→담치기), 준비물이 있으면 그중 하나는 들어 있어야 한다.
    아니면 box_rows()가 일정 + (메모 · 준비물)로 직접 만든다."""
    b = (it.get("banner") or "").strip()
    if not b or len(b) > 24 or re.search(r"[()\[\]{}<>]", b):
        return False
    src = re.sub(r"\s", "", " ".join([it.get("text") or "", it.get("note") or ""] + list(it.get("bring") or [])))
    tokens = [t for t in re.split(r"[\s·,/+]+", b) if t]
    if not tokens or any(t not in src for t in tokens):
        return False
    flat = re.sub(r"\s", "", b)
    return not it.get("bring") or any(re.sub(r"\s", "", x) in flat for x in it["bring"])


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
        self._nl_thread = self._merge_thread = self._school_thread = self._photo_thread = None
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
        school = school_items(recent_notes(hc, today), today) if hc else None  # 알림장 파일이 없으면 학교 칸 없음

        # 페이지 머리의 'N / M' (앱은 그림이 없는 페이지를 건너뛴다)
        pages = (4 if self.school_cfg() else 3) + (2 if self.args.get("sin_key") else 0) + (1 if self.photo_src() else 0)

        def bottom():  # 메인 아래 상자: 학교·유치원 한 줄씩, 없으면 다음 일정 한 줄
            rows = box_rows(school_day(school or [], now), kid_day(self._items, now))
            return rows, ("" if rows else teaser_text(self._items, now))

        first = bottom()
        weather = self.collect()
        save(render(weather, font_path, now, *first), out)
        issues = self.issues(today)  # 정리 규칙이 바뀌었으면 여기서 다시 정리해 저장한다 (아래 스레드보다 먼저)
        self.newsletter_job(today)
        self._items = self.merged_items(today, issues)
        save(render_detail(school, self._items, font_path, now, notes_label(hc, today), pages),
             out.replace(".png", "_kidsnote.png"))
        save(render_menu(self.menus(today, issues), font_path, now, pages), out.replace(".png", "_menu.png"))
        if self.school_cfg():
            try:
                self.school_job(today)
                meals, items, foot = self.school_view(today)
                save(render_school(meals, items, font_path, now, foot, pages), out.replace(".png", "_school.png"))
            except Exception as e:  # 학교 페이지 문제로 다른 페이지가 멈추지 않게
                self.log(f"학교 페이지 그리기 실패: {e}", level="WARNING")
        if self.args.get("sin_key"):
            try:
                self.calendar_job(out, font_path, now)
            except Exception as e:  # 언제쉬어 문제로 다른 페이지가 멈추지 않게
                self.log(f"달력·포스트잇 그리기 실패: {e}", level="WARNING")
        self.photo_job(out.replace(".png", "_photo.png"))
        again = bottom()
        if again != first:
            save(render(weather, font_path, now, *again), out)

    # ---------- 언제쉬어 달력·포스트잇 ----------
    def calendar_job(self, out, font_path, now):
        """이번 달 ±2개월: 달력 crema_cal{_m2,_m1,,_p1,_p2}.png(아래에 가족 메모 칸), 포스트잇 crema_memo{같은 꼬리}[_2,_3..].png
        (1장은 최근 것부터 아래에서 위로 들어가는 만큼, 2장부터 예전 것).
        앱은 꼬리 없는 이번 달을 먼저 받고, 다른 달·다음 장은 넘길 때 받는다(없으면 1장으로)."""
        if not getattr(self, "_fs", None):
            self._fs = sin.Firestore(self.args["sin_key"])
        sch, memos, board, names = sin.load(self._fs, self.args["sin_household"], self.args["sin_uid"])
        hol = sin.holidays(os.path.join(self.data_dir(), "holidays.json"))
        feed = sin.memo_feed(memos, names)  # 달력 아래 메모 칸은 어느 달이든 같다(쓴 때 순서)
        for n in board:  # 포스트잇에 붙인 사람도 지금 이름으로
            n["byName"] = names.get(n.get("by")) or n.get("byName") or ""
        for off in range(-2, 3):
            y, m = sin.month_add(now.year, now.month, off)
            tag = "" if off == 0 else f"_{'p' if off > 0 else 'm'}{abs(off)}"
            md_ = sin.month_data(y, m, sch, memos, board, hol)
            save(render_calendar(md_, font_path, now, feed), out.replace(".png", f"_cal{tag}.png"))
            write_json(out.replace(".png", f"_cal{tag}.json"), cal_json(md_))
            chunks = board_pages(sin.board_month(board, y, m), font_path)
            pages = len(chunks)
            name = lambda p: out.replace(".png", f"_memo{tag}" + ("" if p == 1 else f"_{p}") + ".png")
            for p, chunk in enumerate(chunks, 1):
                save(render_board(chunk, f"포스트잇 · {m}월", p, pages, font_path, now), name(p))
            p = pages + 1
            while os.path.exists(name(p)):  # 포스트잇이 줄면 남은 옛 장을 지운다
                os.remove(name(p))
                p += 1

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
        key = f"v{digest.MERGE_V}\n{today.isoformat()}\n" + "\n".join(lines)  # 프롬프트가 바뀌어도 다시 합친다
        if key != self._merge_key and self.args.get("openrouter_key"):
            self.start_merge(key, lines, plain, today)
        raw = self._raw if self._raw is not None else plain
        items = []
        for it in raw:
            start = newsletter.to_date(it.get("date"), today.year, today.month)
            end = newsletter.to_date(it.get("end"), today.year, today.month)
            if (end or start) and (end or start) < today:
                continue
            text, note = tidy_item(it["text"], it.get("note") or "")
            items.append({"day": start, "end": end if end and start and end > start else None,
                          "text": text, "bring": it.get("bring") or [], "note": note, "banner": it.get("banner") or ""})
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

    # ---------- 사진 액자 ----------
    def photo_src(self):
        """비밀 설정 crema_photos_album: 구글 포토 공유 앨범 링크나 HA 안 폴더('/…'). 비어 있으면 사진 페이지 없음.
        링크는 아는 사람 누구나 앨범을 볼 수 있으므로 로그에 쓰지 않는다."""
        src = str(self.args.get("photos_album") or "").strip()
        return src or None

    def photo_job(self, out):
        """그릴 때마다(30분) 다음 사진 한 장으로 out을 새로 만든다. 받는 동안 다른 페이지를 막지 않게 백그라운드에서.
        목록은 PHOTO_LIST_HOURS마다 다시 읽는다. 실패하면 지난번 그림이 그대로 남는다."""
        src = self.photo_src()
        if not src:
            if os.path.exists(out):
                os.remove(out)  # 설정을 빼면 페이지도 없앤다
            return
        if self._photo_thread and self._photo_thread.is_alive():
            return
        # 목록(수천 장, 하루 한 번 씀)과 진행 상태(순서는 목록 번호, 30분마다 씀)를 나눠 둔다
        list_path = os.path.join(self.data_dir(), "photos-list.json")
        path = os.path.join(self.data_dir(), "photos.json")
        tag = hashlib.sha256(src.encode()).hexdigest()[:12]  # 출처가 바뀌었는지만 본다(링크는 저장하지 않는다)

        def relist():
            items = photos.list_photos(src, self.log)
            if not items:
                self.log("사진 액자: 앨범(폴더)에서 사진을 못 찾았다", level="WARNING")
                return None
            groups = sorted({it[2] for it in items})
            self.log(f"사진 액자: 사진 {len(items)}장 (" + ", ".join(
                f"{g + 1}번 앨범 {sum(1 for it in items if it[2] == g)}" for g in groups) + ")")
            write_json(list_path, {"src": tag, "listed": time.time(), "items": items})
            return items

        def show(items):
            st = newsletter.load_json(path) or {}
            if st.get("src") != tag:
                st = {}
            urls = [it[0] for it in items]
            order = [urls[k] for k in st.get("order") or [] if isinstance(k, int) and k < len(urls)]
            picks, turn = photos.next_photos({**st, "order": order}, items)
            imgs = [photos.open_photo(p, W * 2, H * 2) for p in picks]
            save(photos.render_photo(imgs, W, H), out)  # 화면 전체(앱이 사진 페이지의 바닥 줄을 숨긴다)
            index = {u: k for k, u in enumerate(urls)}
            write_json(path, {"src": tag, "order": [index[u] for u in turn["order"]],
                              "i": turn["i"], "single": turn.get("single")})

        def work():
            try:
                lst = newsletter.load_json(list_path) or {}
                items = lst.get("items") if lst.get("src") == tag else None
                if items:
                    show(items)  # 있는 목록으로 먼저 그리고, 오래됐으면 그다음에 다시 읽는다(수 분 걸림)
                if not items or time.time() - float(lst.get("listed") or 0) > PHOTO_LIST_HOURS * 3600:
                    fresh = relist()
                    if fresh and not items:
                        show(fresh)
            except Exception as e:  # 주소가 들어 있을 수 있는 원문 대신 종류만 적는다
                self.log(f"사진 액자 실패 (30분 뒤 다시): {type(e).__name__} {str(e)[:60]}", level="WARNING")

        self._photo_thread = threading.Thread(target=work, daemon=True)
        self._photo_thread.start()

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
    im = render(fake, sys.argv[1], now, teaser=teaser_text(items, now))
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
    assert [n["day"] for n in notes] == [date(2026, 12, 2), date(2026, 12, 1), date(2026, 11, 20)]
    assert note_items("<우체통>\n학교 안내문\n<안내> 1. 미술 준비물: 색종이\n2) 받아쓰기") == ["우체통 · 학교 안내문", "미술 준비물: 색종이", "받아쓰기"]
    wed = date(2026, 12, 2)
    assert school_when("장난감 만들기 준비물(금) : 장난감 2개", wed) == (date(2026, 12, 4), "장난감 만들기 준비물 : 장난감 2개")
    assert school_when("이번 주 금요일, 국어 6단원 평가", wed) == (date(2026, 12, 4), "국어 6단원 평가")
    assert school_when("다음 주 월요일, 받아쓰기 6급 시험", wed) == (date(2026, 12, 7), "받아쓰기 6급 시험")
    assert school_when("10~11월 활동지 받아오기(월요일까지)", wed) == (date(2026, 12, 7), "10~11월 활동지 받아오기(월요일까지)")
    assert school_when("우체통 · 내일 간식", date(2026, 12, 1)) == (date(2026, 12, 2), "우체통 · 12/2(수) 간식")
    school = school_items(notes, now.date())
    assert [(i["day"], i["text"]) for i in school] == [(date(2026, 12, 4), "받아쓰기 시험"), (None, "미술 준비물: 색종이, 풀, 가위")]
    rows = box_rows(school_day(school, now), kid_day(items, now))
    assert [(r["tag"], r["title"], r["extras"], r["day"]) for r in rows] == [
        ("학교", "받아쓰기 시험", [], date(2026, 12, 4)),
        ("유치원", "깍두기 담그기", ["편한 복장", "앞치마", "머릿수건"], date(2026, 12, 4))]
    assert school_brief("장난감 만들기 준비물 : 장난감 2개 만들 준비물 챙겨오기") == ("장난감 만들기 준비물", ["2개"])
    assert school_brief("하교 시간 13:00 변경") == ("하교 시간 13:00 변경", [])
    assert school_brief("미술 시간 색종이를 챙겨 오세요") == ("미술 시간 색종이", [])
    assert school_brief("준비물 안내 - 준비물 색종이") == ("준비물 안내 - 색종이", [])
    assert tidy_note("복장: 편한 복장") == "편한 복장" and tidy_note("날짜 변경") == "날짜 변경"
    assert tidy_item("겉옷은 날씨에 알맞게", "입혀주세요") == ("겉옷은 날씨에 알맞게 입혀주세요", "")
    assert tidy_item("깍두기 담그기 체험", "복장: 편한 복장") == ("깍두기 담그기 체험", "편한 복장")
    assert tidy_item("가면무도회", "취소") == ("가면무도회", "취소")
    kim = {"text": "깍두기 담그기 체험", "note": "편한 복장", "bring": ["앞치마", "머릿수건"]}
    assert banner_ok(dict(kim, banner="깍두기 체험 · 앞치마·머릿수건"))
    assert not banner_ok(dict(kim, banner="깍두기 담치기 · 앞치마"))  # 글자를 바꿔 썼다
    assert not banner_ok(dict(kim, banner="깍두기 체험 (앞치마)"))  # 괄호
    assert not banner_ok(dict(kim, banner="깍두기 담그기 체험 편한 복장"))  # 준비물이 없다
    assert box_rows((None, []), (date(2026, 12, 4), [dict(kim, banner="깍두기 체험 · 앞치마·머릿수건")]))[0]["title"] == \
        "깍두기 체험 · 앞치마·머릿수건"
    assert day_title(date(2026, 12, 4), now.date()) == "내일 12/4 (금)" and day_title(date(2026, 12, 7), now.date()) == "월요일 12/7"
    assert is_night(datetime(2026, 12, 3, 0, 0), None, None) and not is_night(datetime(2026, 12, 3, 12, 0), None, None)
    render(fake, sys.argv[1], now, rows).save(sys.argv[2].replace(".png", "_chip.png"))
    render_detail(school, items, sys.argv[1], now).save(sys.argv[2].replace(".png", "_kidsnote.png"))
    jan = sin.month_data(2027, 1, None, [], [], {})  # 1월 1일이 금요일 → 6줄 달
    feed = [{"date": date(2026, 12, 11), "time": "15:00", "text": "김장", "who": "남편", "t": 1796346000000},
            {"date": date(2026, 12, 3), "time": "", "text": "지난 일", "who": "아내", "t": 1796000000000}]
    cal = render_calendar(jan, sys.argv[1], now, feed)
    lead, rows, cw, gy, rh = cal_geom(jan)
    assert cal.size == (W, H) and rows == 6 and gy + rh * rows <= MEMO_TOP and int((rh - 46) // 23) >= 2
    assert render_calendar(jan, sys.argv[1], now).size == (W, H)  # 메모가 없어도
    cal.save(sys.argv[2].replace(".png", "_cal.png"))
    print("ok", sys.argv[2])

"""크레마 사운드업 대시보드용 흑백 PNG를 만든다 (AppDaemon 앱).

시계/날짜는 크레마 앱이 직접 그리므로 여기서는 그리지 않는다.
render()는 HA와 무관한 순수 함수라 로컬에서 바로 시험할 수 있다 (맨 아래 __main__).
"""
import os
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

import digest

try:
    import hassapi as hass
    Base = hass.Hass
except ImportError:  # 로컬 시험용
    Base = object

TZ = ZoneInfo("Asia/Seoul")
W, H = 758, 740  # 크레마 앱의 시계 아래 남는 영역. 앱이 FIT_CENTER로 맞추므로 대략이면 된다.
BLACK, DARK, GRAY, WHITE = 0, 80, 150, 255

COND = {
    "sunny": "맑음", "clear-night": "맑음", "partlycloudy": "구름많음", "cloudy": "흐림",
    "rainy": "비", "pouring": "강한 비", "snowy": "눈", "snowy-rainy": "비/눈",
    "fog": "안개", "hail": "우박", "lightning": "번개", "lightning-rainy": "뇌우",
    "windy": "바람", "windy-variant": "바람", "exceptional": "특이",
}
AIR = {"good": "좋음", "fair": "보통", "poor": "나쁨", "very_poor": "매우나쁨"}
DAYS = "월화수목금토일"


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


def render(d, font_path, now=None):
    """d: 상태값 dict (collect() 참고). 흑백 Image를 돌려준다."""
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

    # 4) 일별 예보: 오늘 포함 4일
    y += 12
    for day in (d.get("daily") or [])[:4]:
        t = local(day.get("datetime"))
        name = "오늘" if t and t.date() == now.date() else (DAYS[t.weekday()] if t else "-")
        g.text((40, y), name, font=F(30, True), fill=BLACK)
        g.text((150, y), COND.get(day.get("condition"), "-"), font=F(30), fill=BLACK)
        g.text((430, y), f"{num(day.get('templow'))}° / {num(day.get('temperature'))}°", font=F(30, True), fill=BLACK)
        g.text((W - 40, y), f"{num(day.get('precipitation_probability'))}%", font=F(26), fill=GRAY, anchor="ra")
        y += 48

    # 5) 바닥: 해 + 갱신 시각
    rise, sset = local(d.get("sunrise")), local(d.get("sunset"))
    foot = f"일출 {rise:%H:%M}  일몰 {sset:%H:%M}" if rise and sset else ""
    g.text((24, H - 36), foot, font=F(22), fill=GRAY)
    g.text((W - 24, H - 36), f"{now:%H:%M} 갱신", font=F(22), fill=GRAY, anchor="ra")
    return img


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


def render_kids(title, d, font_path, now=None):
    """d: digest() 결과 + 'error'(선택). 준비물 목록과 공지 목록을 그린다."""
    now = now or datetime.now(TZ)
    img = Image.new("L", (W, H), WHITE)
    g = ImageDraw.Draw(img)
    F = lambda s, b=False: font(font_path, s, b)
    g.text((24, 12), title, font=F(44, True), fill=BLACK)
    g.rectangle([24, 76, W - 24, 79], fill=BLACK)
    y = 94
    if d.get("error"):
        g.text((24, y), d["error"], font=F(30, True), fill=BLACK)
        y += 50
    sections = (("준비물", [s for s in d.get("supplies") or []]),
                ("알림", [(n.get("text", "") + (f"  ~{n['due']}" if n.get("due") else "")) for n in d.get("notices") or []]))
    for head, rows in sections:
        if not rows:
            continue
        g.text((24, y), head, font=F(30, True), fill=DARK)
        y += 44
        for row in rows:
            for i, part in enumerate(wrap(g, row, F(32, True), W - 90)):
                if y > H - 70:
                    break
                g.text((24, y), "□" if i == 0 else " ", font=F(32), fill=BLACK)
                g.text((66, y), part, font=F(32, True), fill=BLACK)
                y += 44
            y += 6
        y += 14
    if y == 94:
        g.text((24, y), "새 준비물·알림 없음", font=F(32), fill=GRAY)
    g.text((W - 24, H - 36), f"{now:%H:%M} 갱신", font=F(22), fill=GRAY, anchor="ra")
    return img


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


def not_past(notices, today):
    """마감일(due, '12/4')이 오늘보다 앞선 알림은 뺀다. 연도는 오늘과 가까운 쪽으로 맞춘다."""
    out = []
    for n in notices:
        m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})", n.get("due") or "")
        if m:
            try:
                due = date(today.year, int(m.group(1)), int(m.group(2)))
                if (due - today).days > 180:  # 1월에 본 '12/30'은 작년
                    due = due.replace(year=due.year - 1)
                elif (today - due).days > 180:  # 12월에 본 '1/5'는 내년
                    due = due.replace(year=due.year + 1)
                if due < today:
                    continue
            except ValueError:
                pass
        out.append(n)
    return out


def save(img, out):
    tmp = out + ".tmp.png"
    img.save(tmp, optimize=True)
    os.replace(tmp, out)  # 크레마가 반쯤 쓰인 파일을 받지 않도록 한 번에 교체


class Crema(Base):
    def initialize(self):
        # AppDaemon 4.5: "now"는 첫 실행이 interval 뒤라서, 바로 한 번 그리도록 "immediate"를 쓴다
        self.run_every(self.update, "immediate", int(self.args.get("interval", 1800)))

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
        out = self.args["output"]
        save(render(self.collect(), self.args["font"]), out)
        save(render_kids("키즈노트", self.kidsnote(), self.args["font"]), out.replace(".png", "_kidsnote.png"))

    def kidsnote(self):
        # 지난 내용은 보이지 않게: 게시일이 kidsnote_days(기본 7)일 넘은 항목은 빼고, 마감일이 지난 알림도 뺀다
        today = datetime.now(TZ).date()
        items = self.get_state("sensor.kr_kidsnote_kit_unchecked_supply_requests", attribute="items") or []
        items = recent(items, today, int(self.args.get("kidsnote_days", 7)))
        texts = [i.get("text") or "" for i in items[:10]]
        # OpenRouter 키가 있으면 무료 모델, 없으면 Gemini 키를 쓴다
        or_key = self.args.get("openrouter_key")
        provider, api_key = ("openrouter", or_key) if or_key else ("gemini", self.args.get("gemini_key"))
        # 같은 내용이면 LLM을 다시 부르지 않는다 (30분마다 호출 방지). 실패했으면 다음 차례에 다시 시도한다.
        key = "\n".join(texts)
        if key != getattr(self, "_kids_key", None):
            self._kids = digest.digest(texts, self.args.get("names") or {}, api_key, "키즈노트", filter_lines=False,
                                       provider=provider, models=self.args.get("openrouter_models"),
                                       on_error=lambda m: self.log(m, level="WARNING"))
            self.log(f"키즈노트 정리: {self._kids.get('by')} (문장 {len(texts)}개)")
            if self._kids.get("by") != "keyword" or not api_key or not texts:
                self._kids_key = key
        return dict(self._kids, notices=not_past(self._kids.get("notices") or [], today))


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
    im = render(fake, sys.argv[1], now)
    assert im.size == (W, H) and im.mode == "L"
    assert render({}, sys.argv[1], now).size == (W, H)  # 센서가 전부 없어도 죽지 않아야 함
    im.save(sys.argv[2])
    kids = {"supplies": ["여벌옷 1벌", "실내화 (세탁 후)", "양치컵"],
            "notices": [{"text": "현장체험학습 신청서 제출", "due": "12/4"},
                        {"text": "다음 주 월요일 재롱잔치 리허설이 있어 하원 시간이 30분 늦어집니다", "due": ""}]}
    k = render_kids("키즈노트", kids, sys.argv[1], now)
    assert k.size == (W, H)
    assert render_kids("키즈노트", {}, sys.argv[1], now).size == (W, H)
    k.save(sys.argv[2].replace(".png", "_kidsnote.png"))
    print("ok", sys.argv[2])

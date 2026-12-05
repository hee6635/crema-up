"""사진 액자 페이지 (crema 앱이 쓴다): 구글 포토 공유 앨범이나 HA 폴더의 사진을 전자잉크용 흑백으로 바꾼다.

- 사진 출처(photos_album, 비밀 설정 crema_photos_album)는 둘 중 하나다.
  - 구글 포토 공유 앨범 링크(https://photos.app.goo.gl/…): 로그인 없이 열리는 공유 페이지 HTML에서
    lh3.googleusercontent.com/pw/… 사진 주소를 뽑는다. 구글 포토 API는 2025년부터 남의 사진첩을 못 읽게 막혀서
    이렇게 한다. 공식 방법이 아니라 구글이 페이지를 바꾸면 깨질 수 있다(그러면 지난번 그림이 그대로 남는다).
  - '/'로 시작하는 HA 안 폴더(예: /homeassistant/crema/photos): 그 안의 jpg·png를 쓴다.
  - 공백으로 여러 개를 줄 수 있다(예: 첫째 앨범, 둘째 앨범). 그러면 가로 사진 두 장을 되도록 서로 다른 앨범에서
    하나씩 골라 남매가 한 화면에 나오게 한다. 같은 사진이 두 앨범에 있어도 주소가 달라 따로 센다.
- 링크를 아는 사람은 누구나 앨범을 볼 수 있으므로 링크는 비밀 설정에만 둔다. 저장소·로그에 쓰지 않는다.
- 그림: 화면 전체에 사진을 채운다(사진 페이지는 앱이 바닥 줄을 숨긴다). 세로 사진은 잘라서 꽉 채운다. 가로 사진은
  다른 가로 사진과 둘씩 위아래로 놓는다(짝이 없으면 너비에 맞추고 위아래를 비운다). 앨범의 가로·세로는 공유 페이지의
  원본 크기로 안다. 오른쪽 아래 구석은 흰색으로 부드럽게 바래게 한다(앱이 그 위에 시계를 쓴다, fade()).
  흑백 → 자동 대비 → 조금 밝게(전자잉크는 어둡게 보인다) → 살짝 선명하게 → 구석 바래기 → 16단계 회색 오차 확산.
"""
import json
import os
import random
import re
import time
import urllib.parse
import urllib.request

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
PHOTO = re.compile(r"https://lh3\.googleusercontent\.com/pw/[A-Za-z0-9_\-]+")
# 공유 페이지 데이터에는 사진 주소 바로 뒤에 원본 너비·높이가 있다: "주소",4000,3000
SIZED = re.compile(r'"(https://lh3\.googleusercontent\.com/pw/[A-Za-z0-9_\-]+)",(\d+),(\d+)')
GAP = 6  # 가로 사진 두 장 사이 흰 줄(네컷 사진처럼)
EXTS = (".jpg", ".jpeg", ".png", ".webp")
LEVELS = 16  # 크레마 전자잉크 회색 단계
LANCZOS = getattr(Image, "Resampling", Image).LANCZOS
# 오른쪽 아래 구석 바래기: 구석을 가운데로 한 타원(가로·세로 반지름). 가장자리 0 → 구석 1(흰색)로 가는 꺾은선
FADE_RX, FADE_RY = 380, 210
FADE_CURVE = ((0.0, 0.0), (0.35, 0.35), (0.6, 0.85), (1.0, 1.0))  # (가장자리에서 구석 쪽으로 간 비율, 흰색 비율)


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


# 공유 페이지는 처음 300장만 HTML에 넣고, 나머지는 스크롤할 때 웹앱이 batchexecute(snAcKc)로 300장씩 이어 받는다.
# 사용자가 2026-12-04에 이 이어 받기를 쓰기로 했다(예전 사진까지 보려고). 비공식이라 구글이 바꾸면 처음 300장으로 돌아간다.
RPC = "https://photos.google.com/_/PhotosUi/data/batchexecute"
MAX_PAGES = 100   # 앨범 하나에 최대 3만 장
PAGE_PAUSE = 1.0  # 이어 받기 사이 쉬는 초(천천히)


def page_data(html):
    """공유 페이지의 ds:1 데이터(사진 목록·이어 받기 토큰) → 리스트, 없으면 None."""
    i = html.find("AF_initDataCallback({key: 'ds:1'")
    if i < 0:
        return None
    a = html.find("data:", i) + 5
    b = html.find(", sideChannel", a)
    try:
        return json.loads(html[a:b])
    except ValueError:
        return None


VIDEO_KEY = '"76647426"'  # 영상 항목에만 붙는 정보 키(영상 길이·재생 주소). 2026-12-05 두 앨범에서 확인


def entries(rows):
    """사진 항목들 → [[주소, 가로인가], …]. 항목: [미디어ID, [주소, 너비, 높이, …], …]
    영상은 뺀다(첫 장면에 재생 버튼이 그려져 나온다)."""
    out = []
    for it in rows or []:
        try:
            u, w, h = it[1][0], int(it[1][1]), int(it[1][2])
        except (IndexError, TypeError, ValueError):
            continue
        if VIDEO_KEY in json.dumps(it):
            continue
        if isinstance(u, str) and PHOTO.match(u):
            out.append([u, w > h])
    return out


def more_photos(album_id, key, token, sid, bl, log=None):
    """이어 받기 토큰으로 나머지 사진을 300장씩 받는다."""
    out, pages = [], 0
    path = urllib.parse.quote(f"/share/{album_id}", safe="")
    url = f"{RPC}?rpcids=snAcKc&source-path={path}&f.sid={sid}&bl={bl}&hl=ko&rt=c"
    while token and pages < MAX_PAGES:
        inner = json.dumps([album_id, token, None, key])
        body = urllib.parse.urlencode({"f.req": json.dumps([[["snAcKc", inner, None, "generic"]]])}).encode()
        req = urllib.request.Request(url, data=body, headers={
            "User-Agent": UA, "Accept-Language": "ko,en;q=0.8",
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("utf-8", "replace")
        row = next((ln for ln in text.splitlines() if ln.startswith('[["wrb.fr","snAcKc"')), None)
        if not row:
            if log:
                log(f"사진 액자: 이어 받기 응답을 못 읽었다({pages}번째, {len(out)}장까지 씀)")
            break
        payload = json.loads(json.loads(row)[0][2])
        out += entries(payload[1])
        token = payload[2] if len(payload) > 2 else None
        pages += 1
        time.sleep(PAGE_PAUSE)
    return out


def album_all(share_url, log=None):
    """공유 앨범의 사진 전부 [[주소, 가로인가], …]. 이어 받기가 안 되면 처음 300장."""
    req = urllib.request.Request(share_url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=30) as r:
        html, final = r.read().decode("utf-8", "replace"), r.geturl()
    d = page_data(html)
    if not d or not isinstance(d[1], list):
        return album_photos(html)
    first = entries(d[1]) or album_photos(html)
    try:
        u = urllib.parse.urlparse(final)
        album_id = re.search(r"/share/([^/?]+)", u.path).group(1)
        key = urllib.parse.parse_qs(u.query)["key"][0]
        sid = re.search(r'"FdrFJe":"(-?\d+)"', html).group(1)
        bl = re.search(r'"cfb2h":"([^"]+)"', html).group(1)
        rest = more_photos(album_id, key, d[2] if len(d) > 2 else None, sid, bl, log)
    except Exception as e:  # 이어 받기는 덤이다: 실패하면 처음 300장만 쓴다(주소는 로그에 쓰지 않는다)
        if log:
            log(f"사진 액자: 이어 받기 실패, 처음 {len(first)}장만 쓴다 ({type(e).__name__})")
        rest = []
    seen, out = set(), []
    for it in first + rest:
        if it[0] not in seen:
            seen.add(it[0])
            out.append(it)
    return out


def album_photos(html):
    """공유 앨범 페이지 HTML → [[주소, 가로인가], …] (나온 순서, 겹친 것은 한 번).
    크기가 안 붙은 주소는 세로로 본다."""
    wide = {u: int(w) > int(h) for u, w, h in SIZED.findall(html)}
    seen, out = set(), []
    for u in PHOTO.findall(html):
        if u not in seen:
            seen.add(u)
            out.append([u, wide.get(u, False)])
    return out


def is_wide_file(path):
    img = ImageOps.exif_transpose(Image.open(path))
    return img.width > img.height


def list_one(src, log=None):
    """출처 하나의 사진 목록 [[사진, 가로인가], …]. 앨범이면 사진 주소(이어 받기로 전부), 폴더면 파일 경로."""
    if src.startswith("/"):
        files = sorted(os.path.join(src, n) for n in os.listdir(src) if n.lower().endswith(EXTS))
        return [[f, is_wide_file(f)] for f in files]
    return album_all(src, log)


def list_photos(src, log=None):
    """출처 문자열(공백·쉼표로 여럿)의 사진 목록 [[사진, 가로인가, 묶음], …]. 묶음은 출처 순서(0, 1, …)다.
    아이별 앨범을 따로 주면 가로 사진 짝을 다른 묶음끼리 맞춘다(next_photos)."""
    out = []
    for g, one in enumerate(s for s in re.split(r"[\s,]+", src) if s):
        out += [[u, wide, g] for u, wide in list_one(one, log)]
    return out


def open_photo(item, w, h):
    """사진 하나를 연다. 앨범 사진은 구글이 줄여 주는 크기(=w…-h…, 안쪽 맞춤)로 받는다."""
    if item.startswith("/"):
        img = Image.open(item)
    else:
        from io import BytesIO
        img = Image.open(BytesIO(get(f"{item}=w{w}-h{h}")))
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def tone(img):
    """흑백 + 전자잉크용 보정."""
    g = img.convert("L")
    g = ImageOps.autocontrast(g, cutoff=1)
    g = g.point(lambda v: round(255 * (v / 255) ** 0.85))  # 중간 톤을 조금 밝게
    g = ImageEnhance.Contrast(g).enhance(1.1)
    return g.filter(ImageFilter.UnsharpMask(radius=1.5, percent=60, threshold=2))


def dither(g):
    """16단계 회색으로 오차 확산."""
    pal = Image.new("P", (1, 1))
    steps = [round(i * 255 / (LEVELS - 1)) for i in range(LEVELS)]
    pal.putpalette([c for v in steps for c in (v, v, v)] + [0] * 3 * (256 - LEVELS))
    dith = getattr(Image, "Dither", Image).FLOYDSTEINBERG
    return g.convert("RGB").quantize(palette=pal, dither=dith).convert("L")


def place(img, w, h):
    """w×h 칸에 맞춘다: 세로 사진은 잘라서 꽉, 가로 사진은 너비에 맞춰 가운데 → (그림, 붙일 y)."""
    iw, ih = img.size
    if iw <= ih:  # 세로·정사각: 칸을 꽉 채우고 넘치는 쪽을 가운데 기준으로 자른다
        s = max(w / iw, h / ih)
        img = img.resize((max(w, round(iw * s)), max(h, round(ih * s))), LANCZOS)
        x, y = (img.width - w) // 2, (img.height - h) // 3  # 세로는 위쪽을 조금 더 남긴다(얼굴)
        return img.crop((x, y, x + w, y + h)), 0
    s = min(w / iw, h / ih)
    img = img.resize((round(iw * s), round(ih * s)), LANCZOS)
    return img, (h - img.height) // 2


def cover(img, w, h):
    """w×h를 꽉 채우도록 줄이고 가운데를 자른다."""
    s = max(w / img.width, h / img.height)
    img = img.resize((max(w, round(img.width * s)), max(h, round(img.height * s))), LANCZOS)
    x, y = (img.width - w) // 2, (img.height - h) // 2
    return img.crop((x, y, x + w, y + h))


def curve(t):
    for (t0, v0), (t1, v1) in zip(FADE_CURVE, FADE_CURVE[1:]):
        if t <= t1:
            return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return 1.0


def fade(page, rx=FADE_RX, ry=FADE_RY):
    """오른쪽 아래 구석을 흰색으로 부드럽게 바래게 한다(타원 바깥은 그대로)."""
    W, H = page.size
    mask = Image.new("L", (rx, ry), 0)
    px = mask.load()
    for y in range(ry):
        dy = (ry - y) / ry
        for x in range(rx):
            d = ((rx - x) / rx) ** 2 + dy * dy
            if d < 1:
                px[x, y] = round(255 * curve(1 - d ** 0.5))
    corner = page.crop((W - rx, H - ry, W, H))
    page.paste(Image.composite(Image.new("L", (rx, ry), 255), corner, mask), (W - rx, H - ry))
    return page


def render_photo(imgs, W, H, area_h=None, corner=True):
    """W×H 흰 바탕 위쪽 area_h 칸(기본: 전체)에 사진을 놓은 전자잉크용 흑백 그림.
    사진 한 장이면 place(), 가로 사진 두 장이면 위아래 반씩 꽉 채운다. corner면 오른쪽 아래를 바래게 한다."""
    area_h = area_h or H
    page = Image.new("L", (W, H), 255)
    if isinstance(imgs, Image.Image):
        imgs = [imgs]
    boxes = []  # 사진이 놓인 자리 (x0, y0, x1, y1)
    if len(imgs) == 2:
        half = (area_h - GAP) // 2
        for (y0, y1), img in zip(((0, half), (half + GAP, area_h)), imgs):  # 아래 사진이 나머지 한 줄까지
            page.paste(tone(cover(img, W, y1 - y0)), (0, y0))
            boxes.append((0, y0, W, y1))
    else:
        pic, y = place(imgs[0], W, area_h)
        x = (W - pic.width) // 2
        page.paste(tone(pic), (x, y))
        boxes.append((x, y, x + pic.width, y + pic.height))
    if corner:
        fade(page)
    # 오차 확산은 이웃으로 번지므로, 사진 밖(사이 흰 줄·위아래 여백)은 확산 뒤에 다시 흰색으로 둔다
    dith = dither(page)
    out = Image.new("L", (W, H), 255)
    for b in boxes:
        out.paste(dith.crop(b), b[:2])
    return out


def next_photos(state, items):
    """다음에 보여 줄 사진 1~2장을 고른다. 가로 사진이면 순서에서 다음 가로 사진을 하나 더 당겨 와 둘을 함께 쓴다.
    짝은 되도록 다른 묶음(아이별 앨범)에서 고른다: 첫째 한 장 + 둘째 한 장. 없으면 아무 가로 사진.
    items: [[사진, 가로인가(, 묶음)], …]. state: order(사진 순서), i. 한 바퀴 돌 때마다(목록이 바뀌어도) 순서를 섞는다.
    → ([사진, …], 새 상태)."""
    wide = {it[0]: bool(it[1]) for it in items}
    group = {it[0]: (it[2] if len(it) > 2 else 0) for it in items}
    order = [u for u in state.get("order") or [] if u in wide]
    i = int(state.get("i") or 0)
    if set(order) != set(wide) or i >= len(order):
        last = order[i - 1] if 0 < i <= len(order) else None
        order = list(wide)
        random.shuffle(order)
        if len(order) > 1 and order[0] == last:  # 바퀴가 바뀔 때 같은 사진이 연달아 나오지 않게
            order.append(order.pop(0))
        i = 0
    last_single = state.get("single")  # 지난번 세로(한 장) 사진의 묶음
    if not wide[order[i]] and last_single is not None and group[order[i]] == last_single:
        # 세로 사진은 한 아이에게 몰리지 않게 묶음을 번갈아: 다른 묶음의 세로 사진을 앞으로 당긴다
        j = next((j for j in range(i + 1, len(order)) if not wide[order[j]] and group[order[j]] != last_single), None)
        if j is not None:
            order.insert(i, order.pop(j))
    picks = [order[i]]
    single = last_single
    if wide[order[i]]:
        rest = [j for j in range(i + 1, len(order)) if wide[order[j]]]
        j = next((j for j in rest if group[order[j]] != group[order[i]]), rest[0] if rest else None)
        if j is not None:
            order.insert(i + 1, order.pop(j))  # 짝이 될 가로 사진을 바로 뒤로 당긴다
            picks.append(order[i + 1])
    else:
        single = group[order[i]]
    return picks, {"order": order, "i": i + len(picks), "single": single}


if __name__ == "__main__":
    html = ('x "https://lh3.googleusercontent.com/pw/AbC-1_x",1,2 '
            '"https://lh3.googleusercontent.com/pw/AbC-1_x" "https://lh3.googleusercontent.com/a/face" '
            '"https://lh3.googleusercontent.com/pw/Zz9"')
    assert album_photos(html) == [["https://lh3.googleusercontent.com/pw/AbC-1_x", False],
                                  ["https://lh3.googleusercontent.com/pw/Zz9", False]]
    assert album_photos('"https://lh3.googleusercontent.com/pw/Q",4000,3000') == [
        ["https://lh3.googleusercontent.com/pw/Q", True]]
    items = [["a", False], ["b", True], ["c", False], ["d", True], ["e", True]]
    st, shown = {}, []
    for _ in range(4):
        picks, st = next_photos(st, items)
        shown.append(picks)
    flat = [p for ps in shown for p in ps]
    assert all(len(ps) == 1 or all(dict(items)[p] for p in ps) for ps in shown)
    assert sorted(flat[:5]) == ["a", "b", "c", "d", "e"]
    kids = [["a1", True, 0], ["a2", True, 0], ["b1", True, 1], ["b2", True, 1]]
    st = {}
    for _ in range(2):
        picks, st = next_photos(st, kids)
        assert len(picks) == 2 and picks[0][0] != picks[1][0]  # 첫째 하나 + 둘째 하나
    tall = [["a1", False, 0], ["a2", False, 0], ["a3", False, 0], ["b1", False, 1], ["b2", False, 1], ["b3", False, 1]]
    st, gs = {}, []
    for _ in range(6):
        picks, st = next_photos(st, tall)
        gs.append(picks[0][0])
    assert all(x != y for x, y in zip(gs, gs[1:]))  # 세로는 번갈아
    tall = render_photo(Image.new("RGB", (300, 600), (200, 120, 50)), 758, 1024, 962)
    wide = render_photo(Image.new("RGB", (800, 400), (20, 40, 60)), 758, 1024, 962)
    pair = render_photo([Image.new("RGB", (800, 400), (20, 40, 60))] * 2, 758, 1024)
    assert tall.size == wide.size == pair.size == (758, 1024) and wide.getpixel((10, 10)) == 255
    assert pair.getpixel((10, 10)) != 255 and all(pair.getpixel((x, y)) == 255 for x in range(758) for y in (509, 514))
    assert pair.getpixel((757, 1023)) == 255  # 구석은 흰색
    print("ok")

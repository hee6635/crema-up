"""사진 액자 페이지 (crema 앱이 쓴다): 구글 포토 공유 앨범이나 HA 폴더의 사진을 전자잉크용 흑백으로 바꾼다.

- 사진 출처(photos_album, 비밀 설정 crema_photos_album)는 둘 중 하나다.
  - 구글 포토 공유 앨범 링크(https://photos.app.goo.gl/…): 로그인 없이 열리는 공유 페이지 HTML에서
    lh3.googleusercontent.com/pw/… 사진 주소를 뽑는다. 구글 포토 API는 2025년부터 남의 사진첩을 못 읽게 막혀서
    이렇게 한다. 공식 방법이 아니라 구글이 페이지를 바꾸면 깨질 수 있다(그러면 지난번 그림이 그대로 남는다).
  - '/'로 시작하는 HA 안 폴더(예: /homeassistant/crema/photos): 그 안의 jpg·png를 쓴다.
- 링크를 아는 사람은 누구나 앨범을 볼 수 있으므로 링크는 비밀 설정에만 둔다. 저장소·로그에 쓰지 않는다.
- 그림: 화면 위쪽(바닥 줄 위)에 사진을 채운다. 세로 사진은 잘라서 꽉 채운다. 가로 사진은 다른 가로 사진과 둘씩
  위아래로 놓는다(짝이 없으면 너비에 맞추고 위아래를 비운다). 앨범의 가로·세로는 공유 페이지의 원본 크기로 안다.
  흑백 → 자동 대비 → 조금 밝게(전자잉크는 어둡게 보인다) → 살짝 선명하게 → 16단계 회색으로 오차 확산(Floyd-Steinberg).
"""
import os
import random
import re
import urllib.request

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
PHOTO = re.compile(r"https://lh3\.googleusercontent\.com/pw/[A-Za-z0-9_\-]+")
# 공유 페이지 데이터에는 사진 주소 바로 뒤에 원본 너비·높이가 있다: "주소",4000,3000
SIZED = re.compile(r'"(https://lh3\.googleusercontent\.com/pw/[A-Za-z0-9_\-]+)",(\d+),(\d+)')
GAP = 10  # 가로 사진 두 장 사이 흰 줄
EXTS = (".jpg", ".jpeg", ".png", ".webp")
LEVELS = 16  # 크레마 전자잉크 회색 단계
LANCZOS = getattr(Image, "Resampling", Image).LANCZOS


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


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


def list_photos(src):
    """출처의 사진 목록 [[사진, 가로인가], …]. 앨범이면 사진 주소, 폴더면 파일 경로."""
    if src.startswith("/"):
        files = sorted(os.path.join(src, n) for n in os.listdir(src) if n.lower().endswith(EXTS))
        return [[f, is_wide_file(f)] for f in files]
    return album_photos(get(src).decode("utf-8", "replace"))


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


def render_photo(imgs, W, H, area_h):
    """W×H 흰 바탕 위쪽 area_h 칸에 사진을 놓은 전자잉크용 흑백 그림.
    사진 한 장이면 place(), 가로 사진 두 장이면 위아래 반씩 꽉 채운다."""
    page = Image.new("L", (W, H), 255)
    if isinstance(imgs, Image.Image):
        imgs = [imgs]
    if len(imgs) == 2:
        half = (area_h - GAP) // 2
        for k, img in enumerate(imgs):
            page.paste(dither(tone(cover(img, W, half))), (0, k * (half + GAP)))
        return page
    pic, y = place(imgs[0], W, area_h)
    page.paste(dither(tone(pic)), ((W - pic.width) // 2, y))
    return page


def next_photos(state, items):
    """다음에 보여 줄 사진 1~2장을 고른다. 가로 사진이면 순서에서 다음 가로 사진을 하나 더 당겨 와 둘을 함께 쓴다.
    items: [[사진, 가로인가], …]. state: order(사진 순서), i. 한 바퀴 돌 때마다(목록이 바뀌어도) 순서를 섞는다.
    → ([사진, …], 새 상태)."""
    wide = {u: bool(w) for u, w in items}
    order = [u for u in state.get("order") or [] if u in wide]
    i = int(state.get("i") or 0)
    if set(order) != set(wide) or i >= len(order):
        last = order[i - 1] if 0 < i <= len(order) else None
        order = list(wide)
        random.shuffle(order)
        if len(order) > 1 and order[0] == last:  # 바퀴가 바뀔 때 같은 사진이 연달아 나오지 않게
            order.append(order.pop(0))
        i = 0
    picks = [order[i]]
    if wide[order[i]]:
        j = next((j for j in range(i + 1, len(order)) if wide[order[j]]), None)
        if j is not None:
            order.insert(i + 1, order.pop(j))  # 짝이 될 가로 사진을 바로 뒤로 당긴다
            picks.append(order[i + 1])
    return picks, {"order": order, "i": i + len(picks)}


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
    tall = render_photo(Image.new("RGB", (300, 600), (200, 120, 50)), 758, 1024, 962)
    wide = render_photo(Image.new("RGB", (800, 400), (20, 40, 60)), 758, 1024, 962)
    pair = render_photo([Image.new("RGB", (800, 400), (20, 40, 60))] * 2, 758, 1024, 956)
    assert tall.size == wide.size == pair.size == (758, 1024) and wide.getpixel((10, 10)) == 255
    assert pair.getpixel((10, 10)) != 255 and pair.getpixel((10, 474)) == 255
    print("ok")

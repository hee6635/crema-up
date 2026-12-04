"""사진 액자 페이지 (crema 앱이 쓴다): 구글 포토 공유 앨범이나 HA 폴더의 사진을 전자잉크용 흑백으로 바꾼다.

- 사진 출처(photos_album, 비밀 설정 crema_photos_album)는 둘 중 하나다.
  - 구글 포토 공유 앨범 링크(https://photos.app.goo.gl/…): 로그인 없이 열리는 공유 페이지 HTML에서
    lh3.googleusercontent.com/pw/… 사진 주소를 뽑는다. 구글 포토 API는 2025년부터 남의 사진첩을 못 읽게 막혀서
    이렇게 한다. 공식 방법이 아니라 구글이 페이지를 바꾸면 깨질 수 있다(그러면 지난번 그림이 그대로 남는다).
  - '/'로 시작하는 HA 안 폴더(예: /homeassistant/crema/photos): 그 안의 jpg·png를 쓴다.
- 링크를 아는 사람은 누구나 앨범을 볼 수 있으므로 링크는 비밀 설정에만 둔다. 저장소·로그에 쓰지 않는다.
- 그림: 화면 위쪽(바닥 줄 위)에 사진을 채운다. 세로 사진은 잘라서 꽉 채우고, 가로 사진은 너비에 맞추고 위아래를 비운다.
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
EXTS = (".jpg", ".jpeg", ".png", ".webp")
LEVELS = 16  # 크레마 전자잉크 회색 단계
LANCZOS = getattr(Image, "Resampling", Image).LANCZOS


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ko,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def album_photos(html):
    """공유 앨범 페이지 HTML → 사진 주소 목록(나온 순서, 겹친 것은 한 번)."""
    seen, out = set(), []
    for u in PHOTO.findall(html):
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def list_photos(src):
    """출처의 사진 목록. 앨범이면 사진 주소, 폴더면 파일 경로."""
    if src.startswith("/"):
        return sorted(os.path.join(src, n) for n in os.listdir(src) if n.lower().endswith(EXTS))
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


def render_photo(img, W, H, area_h):
    """W×H 흰 바탕 위쪽 area_h 칸에 사진을 놓은 전자잉크용 흑백 그림."""
    pic, y = place(img, W, area_h)
    page = Image.new("L", (W, H), 255)
    page.paste(dither(tone(pic)), ((W - pic.width) // 2, y))
    return page


def next_photo(state, items):
    """상태(state: order, i)를 보고 다음에 보여 줄 사진을 고른다. 한 바퀴 돌 때마다 순서를 섞는다.
    목록이 바뀌면 새로 섞는다. → (사진, 새 상태)."""
    order = [u for u in state.get("order") or [] if u in items]
    i = int(state.get("i") or 0)
    if set(order) != set(items) or i >= len(order):
        last = order[i - 1] if 0 < i <= len(order) else None
        order = list(items)
        random.shuffle(order)
        if len(order) > 1 and order[0] == last:  # 바퀴가 바뀔 때 같은 사진이 연달아 나오지 않게
            order.append(order.pop(0))
        i = 0
    return order[i], {"order": order, "i": i + 1}


if __name__ == "__main__":
    html = ('x "https://lh3.googleusercontent.com/pw/AbC-1_x",1,2 '
            '"https://lh3.googleusercontent.com/pw/AbC-1_x" "https://lh3.googleusercontent.com/a/face" '
            '"https://lh3.googleusercontent.com/pw/Zz9"')
    assert album_photos(html) == ["https://lh3.googleusercontent.com/pw/AbC-1_x",
                                  "https://lh3.googleusercontent.com/pw/Zz9"]
    st, seen = {}, []
    for _ in range(6):
        p, st = next_photo(st, ["a", "b", "c"])
        seen.append(p)
    assert sorted(seen[:3]) == ["a", "b", "c"] and sorted(seen[3:]) == ["a", "b", "c"] and seen[2] != seen[3]
    tall = render_photo(Image.new("RGB", (300, 600), (200, 120, 50)), 758, 1024, 962)
    wide = render_photo(Image.new("RGB", (800, 400), (20, 40, 60)), 758, 1024, 962)
    assert tall.size == wide.size == (758, 1024) and wide.getpixel((10, 10)) == 255
    print("ok")

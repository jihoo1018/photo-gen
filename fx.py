"""AI 호출 없이 이미지 한 장으로 루프 애니메이션 프레임 만들기 (비용 0, 깜빡임 0).
GIF/MP4 인코딩은 video.render가 한다."""
import math

from PIL import Image

EFFECTS = {"zoom": "켄 번스 줌", "sweep": "빛줄기 스윕", "zoom+sweep": "줌 + 빛줄기"}


def _zoom(img, t, amount=0.08):
    # 0→최대→0 으로 돌아오는 코사인 곡선이라 루프 이음새가 없다
    s = 1 + amount * (1 - math.cos(2 * math.pi * t)) / 2
    w, h = img.size
    cw, ch = w / s, h / s
    box = ((w - cw) / 2, (h - ch) / 2, (w + cw) / 2, (h + ch) / 2)
    return img.resize((w, h), Image.LANCZOS, box=box)


def _band_mask(w, h, shear=0.4):
    # 가로 3w 짜리 가우시안 띠를 기울여 둔다. 프레임마다 잘라 쓰기만 한다.
    bw = w * 0.08
    row = bytes(int(255 * math.exp(-(((x - 1.5 * w) / bw) ** 2))) for x in range(3 * w))
    band = Image.frombytes("L", (3 * w, 1), row).resize((3 * w, h))
    return band.transform(band.size, Image.AFFINE, (1, shear, 0, 0, 1, 0)), bw, shear


def _sweep(img, t, mask_info, strength=0.45):
    mask, bw, shear = mask_info
    w, h = img.size
    # 띠가 화면 왼쪽 밖 → 오른쪽 밖으로 이동 (양 끝에서 안 보이니 루프 이음새 없음)
    center = -bw * 2 + t * (w + shear * h + bw * 4)
    x0 = int(1.5 * w - center)
    m = mask.crop((x0, 0, x0 + w, h)).point(lambda v: int(v * strength))
    light = Image.new("RGB", (w, h), (255, 250, 235))
    return Image.composite(light, img, m)


def make_frames(img, effect="zoom+sweep", seconds=4.0, fps=24):
    """PIL 이미지 → 프레임 목록 (fps 그대로 video.render에 넘기면 된다)."""
    img = img.convert("RGB")
    n = max(2, round(seconds * fps))
    mask_info = _band_mask(*img.size) if "sweep" in effect else None
    frames = []
    for i in range(n):
        t = i / n
        f = _zoom(img, t) if "zoom" in effect else img
        frames.append(_sweep(f, t, mask_info) if mask_info else f)
    return frames

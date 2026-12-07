"""PPT에서 '느낌'을 읽는다: 슬라이드 텍스트, 테마 색·폰트, 안에 들어간 그림."""
import io
import re

from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT


def _pictures(shapes):
    for s in shapes:
        if s.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _pictures(s.shapes)
        elif s.shape_type == MSO_SHAPE_TYPE.PICTURE:
            yield s


def read(file, max_pics=4):
    """→ {"slides": [(번호, 텍스트)], "colors": {이름: hex}, "fonts": [..], "pictures": [JPEG bytes]}"""
    prs = Presentation(file)
    slides, pics = [], []
    for i, slide in enumerate(prs.slides, 1):
        texts = [s.text_frame.text.strip().replace("\n", " ") for s in slide.shapes
                 if s.has_text_frame and s.text_frame.text.strip()]
        slides.append((i, " / ".join(texts)[:600]))
        for p in _pictures(slide.shapes):
            try:
                pics.append((p.width * p.height, p.image.blob))
            except Exception:  # 링크된 그림, 깨진 그림
                pass

    theme = prs.slide_master.part.part_related_by(RT.THEME).blob.decode("utf-8", "ignore")
    colors = dict(re.findall(r'<a:(dk2|lt2|accent\d)>.*?(?:srgbClr val|lastClr)="([0-9A-Fa-f]{6})"', theme))
    fonts = sorted(set(re.findall(r'<a:(?:major|minor)Font><a:latin typeface="([^"]+)"', theme)))

    # 슬라이드에서 크게 쓰인 그림 몇 장만 스타일 참고용으로 (작게 줄여 JPEG)
    jpgs = []
    for _, blob in sorted(pics, key=lambda x: -x[0]):
        try:
            im = Image.open(io.BytesIO(blob)).convert("RGB")
        except Exception:  # EMF/WMF 등 PIL이 못 여는 형식
            continue
        im.thumbnail((512, 512))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=80)
        jpgs.append(buf.getvalue())
        if len(jpgs) == max_pics:
            break
    return {"slides": slides, "colors": colors, "fonts": fonts, "pictures": jpgs}

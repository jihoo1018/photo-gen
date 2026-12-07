"""실행: .venv/bin/python tests/test_core.py   (API 호출 없음)"""
import base64
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx2 as httpx
import openai
from PIL import Image, ImageSequence
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import deck, fx, gen, video  # noqa: E401,E402


def sample_png(size=(800, 600)):
    buf = io.BytesIO()
    Image.new("RGB", size, (200, 80, 40)).save(buf, "PNG")
    return buf.getvalue()


def sample_pptx():
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "분기 실적"
    s.placeholders[1].text = "매출 20% 성장"
    pic = io.BytesIO()
    Image.new("RGB", (800, 600), (200, 80, 40)).save(pic, "PNG")
    pic.seek(0)
    s.shapes.add_picture(pic, Inches(1), Inches(1))
    prs.slides.add_slide(prs.slide_layouts[6])  # 빈 슬라이드
    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf


def test_fx_and_video():
    img = Image.linear_gradient("L").resize((320, 180)).convert("RGB")
    for effect in fx.EFFECTS:
        frames = fx.make_frames(img, effect, seconds=1, fps=24)
        assert len(frames) == 24 and frames[0].size == (320, 180), effect

    # 프레임 홀드 복제 수: 250ms@24fps = 6프레임, 마지막 2000ms = 48프레임, 누적 반올림이라 총 길이 정확
    assert video.repeats(3, 250, 2000) == [6, 6, 48]
    assert sum(video.repeats(9, 150, 2000)) == round((8 * 150 + 2000) * 24 / 1000)

    # AI GIF 4프레임 → 프레임 홀드(기본): 키 250ms x3 + 마지막 2000ms = 2750ms, 블렌딩 없음
    src = io.BytesIO()
    fr = [Image.new("RGB", (322, 180), c) for c in ("red", "green", "blue", "white")]
    fr[0].save(src, "GIF", save_all=True, append_images=fr[1:], duration=999, loop=0)
    frames = video.gif_frames(src.getvalue())
    assert len(frames) == 4
    gif, mp4 = video.render(frames)
    g = Image.open(io.BytesIO(gif))
    total = sum(f.info["duration"] for f in ImageSequence.Iterator(g))
    assert g.size == (322, 180) and g.info["loop"] == 0 and abs(total - 2750) <= 60, total
    colors = {f.convert("RGB").getpixel((5, 5)) for f in ImageSequence.Iterator(g)}
    assert len(colors) == 4, colors  # 중간색(블렌딩)이 없다
    assert mp4[4:8] == b"ftyp"
    # MP4도 24fps 복제: 길이 확인 (ffmpeg로 프레임 수 세기)
    import subprocess, tempfile, imageio_ffmpeg
    with tempfile.NamedTemporaryFile(suffix=".mp4") as t:
        t.write(mp4); t.flush()
        err = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-i", t.name, "-f", "null", "-"],
                             capture_output=True, text=True).stderr
    n_mp4 = int(err.rsplit("frame=", 1)[1].split()[0])
    assert n_mp4 == 6 * 3 + 48, n_mp4

    # 보간 옵션 (켜면 프레임이 늘어남), 2프레임이면 보간 건너뜀, 업스케일
    grad = [Image.linear_gradient("L").rotate(i * 20).resize((322, 180)).convert("RGB") for i in range(4)]
    assert Image.open(io.BytesIO(video.render(grad, interpolate=True)[0])).n_frames > 4
    assert video.render(fr[:2], interpolate=True)[1][4:8] == b"ftyp"
    w, h = Image.open(io.BytesIO(video.render(grad, upscale=True, last_ms=0)[0])).size
    assert w == 1920 and h % 2 == 0 and abs(h - 180 * 1920 / 322) <= 2  # 비율 유지, H.264용 짝수 높이


def test_chain_step():
    c = MagicMock()
    c.images.edit.return_value = SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(b"F3"))])
    prev, orig = b"PREV", b"ORIG"
    assert gen.chain_step(c, prev, orig, "turns head", 3, 5, "square") == b"F3"
    kw = c.images.edit.call_args.kwargs
    assert [f[1] for f in kw["image"]] == [prev, orig]  # 직전 프레임 + 원본 2장
    assert "frame 3 of 5" in kw["prompt"] and "turns head" in kw["prompt"] and "face reference" in kw["prompt"]
    assert kw["size"] == "1024x1024" and kw["n"] == 1


def test_deck():
    d = deck.read(sample_pptx())
    assert d["slides"] == [(1, "분기 실적 / 매출 20% 성장"), (2, "")]
    assert d["colors"]["accent1"] == "4F81BD" and d["fonts"] == ["Calibri"]
    assert len(d["pictures"]) == 1 and Image.open(io.BytesIO(d["pictures"][0])).size == (512, 384)


def test_gen_mocked():
    c = MagicMock()
    d = deck.read(sample_pptx())
    c.responses.create.return_value = SimpleNamespace(output_text=json.dumps({"summary": "s", "style": "flat"}))
    assert gen.analyze(c, d) == {"summary": "s", "style": "flat"}
    content = c.responses.create.call_args.kwargs["input"][0]["content"]
    assert content[1]["type"] == "input_image" and "4F81BD" in content[0]["text"]

    out = {"prompt": "team", "kind": "square", "note": "n"}
    c.responses.create.return_value = SimpleNamespace(output_text=json.dumps(out))
    assert gen.design(c, d, "s", "flat", "1번 슬라이드 오른쪽") == out
    assert c.responses.create.call_args.kwargs["input"][0]["content"][0]["text"].endswith("User request: 1번 슬라이드 오른쪽")

    two = SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(b"A")), SimpleNamespace(b64_json=base64.b64encode(b"B"))])
    c.images.generate.return_value = two
    assert gen.make_images(c, "p", "banner", n=2) == [b"A", b"B"]
    kw = c.images.generate.call_args.kwargs
    assert kw["quality"] == "low" and kw["model"] == gen.IMAGE_MODEL and kw["size"] == "1536x512" and kw["n"] == 2
    assert not c.images.edit.called

    # 그림체 기준: design에 기준 이미지가 같이 가고, 생성은 images.edit로
    ref = gen.to_png(sample_png((3000, 1500)))
    assert Image.open(io.BytesIO(ref)).size == (1536, 768)
    c.responses.create.return_value = SimpleNamespace(output_text=json.dumps(out))
    gen.design(c, d, "s", "flat", "팀", ref)
    kw = c.responses.create.call_args.kwargs
    assert "STYLE REFERENCE" in kw["instructions"] and kw["input"][0]["content"][1]["type"] == "input_image"
    c.images.edit.return_value = two
    assert gen.make_images(c, "new scene", "square", n=2, ref=ref) == [b"A", b"B"]
    kw = c.images.edit.call_args.kwargs
    assert [f[1] for f in kw["image"]] == [ref] and kw["prompt"].endswith("new scene")
    assert "Image 1 is a STYLE REFERENCE" in kw["prompt"] and "output_format" not in kw

    # 함께 쓸 사진 + AI GIF: [기준, 사진1, 사진2] 순서, GIF 옵션 전달
    p1, p2 = gen.to_png(sample_png()), gen.to_png(sample_png((400, 400)))
    gen.design(c, d, "s", "flat", "사진 1 제품", ref, [(1, p1), (3, p2)], gif=True)
    kw = c.responses.create.call_args.kwargs
    assert "PHOTOS" in kw["instructions"] and "animated GIF" in kw["instructions"]
    assert [x["type"] for x in kw["input"][0]["content"]].count("input_image") == 3
    assert "Image 2 is photo 1, Image 3 is photo 3" in kw["input"][0]["content"][0]["text"]
    gen.make_images(c, "scene", "square", ref=ref, photos=[(1, p1), (3, p2)], gif_frames=8)
    kw = c.images.edit.call_args.kwargs
    assert [f[1] for f in kw["image"]] == [ref, p1, p2]
    assert "Image 2 is photo 1, Image 3 is photo 3." in kw["prompt"]  # 체크 해제된 사진 2는 건너뛰어도 번호 유지
    assert kw["output_format"] == "gif" and kw["frame_count"] == 8 and kw["size"] == "512x512"

    # GIF 여러 장 → 1장씩 따로 요청, 시트 한도 오류면 절반 크기로 재시도
    resp400 = httpx.Response(400, request=httpx.Request("POST", "https://x"))
    sheet_err = openai.BadRequestError("No supported sheet fits 9 GIF frames", response=resp400, body=None)
    one = SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(b"G"))])
    g = MagicMock(side_effect=[one, sheet_err, one])
    c.images.generate = g
    assert gen.make_images(c, "p", "landscape", n=2, gif_frames=9) == [b"G", b"G"]
    assert [k.kwargs["size"] for k in g.call_args_list] == ["768x432", "768x432", "384x208"]
    assert all(k.kwargs["n"] == 1 for k in g.call_args_list)
    assert "프레임 수" in gen.explain(sheet_err)

    # 사진만 (기준 없음): 사진이 Image 1
    gen.make_images(c, "scene", photos=[(2, p1)])
    kw = c.images.edit.call_args.kwargs
    assert kw["prompt"].startswith("Image 1 is photo 2.") and "STYLE REFERENCE" not in kw["prompt"]


def test_background_and_flatten():
    # 투명 배경 GIF → 흰 배경에 합성 (숨은 팔레트 색이 드러나면 안 됨)
    f = Image.new("P", (40, 40), 1)
    f.putpalette([255, 255, 255, 62, 125, 148] + [0] * 762)
    f.info["transparency"] = 1
    buf = io.BytesIO()
    f.save(buf, "GIF", transparency=1)
    assert video.gif_frames(buf.getvalue())[0].getpixel((5, 5)) == (255, 255, 255)

    # 항상 background=opaque 요청, 모델이 거부하면 그 옵션만 빼고 재시도
    resp400 = httpx.Response(400, request=httpx.Request("POST", "https://x"))
    ok = SimpleNamespace(data=[SimpleNamespace(b64_json=base64.b64encode(b"P"))])
    c = MagicMock()
    c.images.generate.return_value = ok
    gen.make_images(c, "p")
    assert c.images.generate.call_args.kwargs["background"] == "opaque"
    c.images.generate = MagicMock(side_effect=[openai.BadRequestError("Unsupported background", response=resp400, body=None), ok])
    assert gen.make_images(c, "p") == [b"P"]
    assert "background" not in c.images.generate.call_args.kwargs
    c.images.edit.return_value = ok
    gen.chain_step(c, b"a", b"b", "m", 2, 3)
    assert c.images.edit.call_args.kwargs["background"] == "opaque"


def test_explain():
    resp = lambda code: httpx.Response(code, request=httpx.Request("POST", "https://x"))  # noqa: E731
    assert "키" in gen.explain(openai.AuthenticationError("x", response=resp(401), body=None))
    assert "조직 인증" in gen.explain(openai.PermissionDeniedError("x", response=resp(403), body=None))
    assert "모델" in gen.explain(openai.NotFoundError("x", response=resp(404), body=None))
    assert "크레딧" in gen.explain(openai.RateLimitError("insufficient_quota", response=resp(429), body=None))
    assert "레이트리밋" in gen.explain(openai.RateLimitError("slow down", response=resp(429), body=None))


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok", name)

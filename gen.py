"""OpenAI 호출: PPT 분석 → (요청 + PPT 느낌) 프롬프트 → 이미지."""
import base64
import io
import json
import os

import openai
from dotenv import load_dotenv
from PIL import Image

load_dotenv()
IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2")
TEXT_MODEL = os.getenv("OPENAI_TEXT_MODEL", "gpt-5.4-mini")
SIZES = {"landscape": "1536x864", "square": "1024x1024", "portrait": "1024x1536", "banner": "1536x512"}
# AI GIF는 프레임을 한 장의 시트에 이어 그려서 요청당 픽셀 한도에 걸린다 → 프레임을 작게
GIF_SIZES = {"landscape": "768x432", "square": "512x512", "portrait": "512x768", "banner": "768x256"}
KIND_LABEL = {"landscape": "가로 16:9", "square": "정사각", "portrait": "세로", "banner": "가로 띠 3:1"}

ANALYZE_INSTRUCTIONS = """You analyze a presentation so that new images can be made to fit it.
You get the slide texts, the theme colors/fonts, and some pictures already used in the deck.
Return JSON:
- summary: 2-3 Korean sentences on what the deck is about, its audience and tone.
- style: 2-4 English sentences describing the deck's visual identity for an image model:
  medium (photo / flat illustration / 3D / line art...), color palette (use the theme hex colors),
  lighting, mood, level of detail. Base it on the existing pictures if any; otherwise infer from topic and colors."""

DESIGN_INSTRUCTIONS = """You turn a user's image request into a prompt for an image model.
The image will be inserted into the user's presentation, so it must match the deck's style and content.
Return JSON:
- prompt: English, 2-5 sentences. Subject and composition from the request; deck style applied.
  If the request names a slide, use that slide's content. If the image goes beside text or under a title,
  leave clean negative space on that side. Never include text, letters, numbers, logos or watermarks.
- kind: the aspect ratio that fits where it will be placed: landscape (full slide / background / large),
  square (beside text, half slide), portrait (narrow side column), banner (thin strip across the top or bottom).
- note: one short Korean sentence telling the user what you made and why that ratio."""

REF_EXTRA = """
A STYLE REFERENCE image is attached. The new image must look like it was drawn by the same artist:
same medium, line work, shading, texture, color palette and lighting. Do not copy its scene or subjects.
In the prompt, describe the new content/composition and briefly restate the reference's style in concrete terms."""

PHOTOS_EXTRA = """
The user also attached PHOTOS (labelled photo 1, photo 2, ...) of things that must appear in the new image
(e.g. a product, a person, a place, a logo shape). Use them as the request says, redrawn in the deck's style.
Refer to them in the prompt as "photo 1", "photo 2", ... and describe how each is placed."""

GIF_EXTRA = """
The output is a short seamlessly looping animated GIF. Add one sentence describing a simple, gentle motion
(what moves, how) that loops naturally. Keep the camera mostly still."""

MAX_PHOTOS = 10


def photo_labels(has_ref, photos):
    """photos: [(화면 번호, png)] → "Image 2 is photo 1, Image 3 is photo 3" (화면 번호를 그대로 유지)."""
    start = 2 if has_ref else 1
    return ", ".join(f"Image {start + i} is photo {num}" for i, (num, _) in enumerate(photos))


def edit_prefix(has_ref, photos):
    """images.edit에 넣는 이미지 순서 설명: [그림체 기준] + [사진들]."""
    parts = []
    if has_ref:
        parts.append("Image 1 is a STYLE REFERENCE ONLY: do not copy its scene or subjects; create a completely "
                     "new image drawn in exactly the same art style (medium, line work, shading, texture, palette, lighting).")
    if photos:
        parts.append(photo_labels(has_ref, photos) + ". Subjects of these photos must appear in the new image, "
                     "faithfully recognizable but redrawn to match the target style.")
    return " ".join(parts) + "\n\n"


def _schema(props):
    return {"type": "json_schema", "name": "out", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": list(props), "properties": props}}


def client(api_key):
    return openai.OpenAI(api_key=api_key, max_retries=3)  # SDK가 429/5xx 지수 백오프 재시도


def _ask(c, instructions, text, fmt, images=()):
    content = [{"type": "input_text", "text": text}] + [
        {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(b).decode()}
        for b in images]
    r = c.responses.create(model=TEXT_MODEL, instructions=instructions,
                           input=[{"role": "user", "content": content}], text={"format": fmt})
    return json.loads(r.output_text)


def deck_text(d):
    return "\n".join(f"Slide {n}: {t or '(no text)'}" for n, t in d["slides"])


def analyze(c, d):
    """deck.read() 결과 → {"summary", "style"} (텍스트 모델 1회, 덱 그림 함께 전달)."""
    text = (f"Theme colors: {d['colors']}\nFonts: {d['fonts']}\n"
            f"{len(d['pictures'])} pictures from the deck are attached.\n\n{deck_text(d)}")[:12000]
    fmt = _schema({"summary": {"type": "string"}, "style": {"type": "string"}})
    return _ask(c, ANALYZE_INSTRUCTIONS, text, fmt, d["pictures"])


def design(c, d, summary, style, request, ref=None, photos=(), gif=False):
    """사용자 요청 + PPT 느낌 (+ 그림체 기준, 함께 쓸 사진) → {"prompt", "kind", "note"} (텍스트 모델 1회)."""
    text = (f"Deck summary: {summary}\nDeck visual style: {style}\n\n"
            f"Slides:\n{deck_text(d)}"[:10000] + f"\n\nUser request: {request}")
    if photos:
        text += f"\n\nAttached images in order: {'style reference, ' if ref else ''}{photo_labels(bool(ref), photos)}."
    fmt = _schema({"prompt": {"type": "string"}, "kind": {"type": "string", "enum": list(SIZES)},
                   "note": {"type": "string"}})
    instructions = DESIGN_INSTRUCTIONS + (REF_EXTRA if ref else "") + (PHOTOS_EXTRA if photos else "") \
        + (GIF_EXTRA if gif else "")
    images = ([ref] if ref else []) + [b for _, b in photos]
    return _ask(c, instructions, text, fmt, [to_jpeg(b) for b in images])


def _image(fn, **args):
    """배경을 항상 불투명으로 요청한다. 기본값 auto면 '흰 배경' 같은 프롬프트에서 모델이 배경 일부를 투명으로 만들어
    GIF 배경에 얼룩이 생겼다. opaque를 모르는 모델이면 그 옵션만 빼고 한 번 더."""
    try:
        return fn(background="opaque", **args)
    except openai.BadRequestError as e:
        if "background" not in str(e):
            raise
        return fn(**args)


def make_images(c, prompt, kind="landscape", quality="low", n=1, ref=None, photos=(), gif_frames=0):
    """→ [PNG 또는 GIF bytes] n장.
    ref(그림체 기준)·photos([(화면 번호, png)])가 있으면 images.edit에 [ref, *photos] 순서로 넣는다.
    gif_frames>0 이면 모델이 직접 움직이는 GIF를 만든다 (프리뷰 접근 권한 필요)."""
    images = ([ref] if ref else []) + [b for _, b in photos]

    def call(size, n):
        args = dict(model=IMAGE_MODEL, size=size, quality=quality, n=n)
        if gif_frames:
            args |= dict(output_format="gif", frame_count=gif_frames, frame_duration_ms=150)
        if images:
            files = [(f"image_{i}.png", b, "image/png") for i, b in enumerate(images, 1)]
            r = _image(c.images.edit, image=files, prompt=edit_prefix(bool(ref), photos) + prompt, **args)
        else:
            r = _image(c.images.generate, prompt=prompt, **args)
        return [base64.b64decode(x.b64_json) for x in r.data]

    if not gif_frames:
        return call(SIZES[kind], n)
    out = []
    for _ in range(n):  # GIF는 n장을 한 요청에 넣으면 픽셀 한도가 나눠지니 1장씩
        try:
            out += call(GIF_SIZES[kind], 1)
        except openai.BadRequestError as e:
            if "sheet" not in str(e):
                raise
            out += call(half(GIF_SIZES[kind]), 1)  # 한도가 더 빡빡한 모델이면 절반 크기로 한 번 더
    return out


CHAIN_PROMPT = """Image 1 is the PREVIOUS frame of an animation. Image 2 is the ORIGINAL reference frame.
Keep every person's face, identity, hairstyle, proportions and clothing exactly as in image 2 (use image 2 as the face reference,
not image 1, so faces do not drift). Also keep the art style, colors, lighting, background and camera framing of image 2.
Draw frame {k} of {n} of this motion: {motion}
Make only a small, natural step of motion from image 1. Change nothing else. No text, letters or watermarks."""


def chain_step(c, prev, original, motion, k, n, kind="landscape", quality="low"):
    """체인 방식 한 프레임: [직전 프레임, 원본] 2장 입력 → 다음 프레임 PNG (이미지 1회 호출).
    원본을 매번 같이 넣어서 얼굴·그림체가 프레임마다 조금씩 흘러가는 걸 막는다."""
    r = _image(
        c.images.edit,
        image=[("previous.png", prev, "image/png"), ("original.png", original, "image/png")],
        prompt=CHAIN_PROMPT.format(k=k, n=n, motion=motion),
        model=IMAGE_MODEL, size=SIZES[kind], quality=quality, n=1)
    return base64.b64decode(r.data[0].b64_json)


def half(size):
    w, h = (int(v) for v in size.split("x"))
    return f"{w // 32 * 16}x{h // 32 * 16}"


def to_png(data, max_side=1536):
    """업로드한 아무 이미지 → API에 보낼 PNG (너무 크면 줄임)."""
    im = Image.open(io.BytesIO(data))
    im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def to_jpeg(data, max_side=768):
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def image_models(c):
    return sorted(m.id for m in c.models.list() if "image" in m.id)


def explain(e):
    """API 예외 → 한국어 원인 + 해결법."""
    if isinstance(e, openai.AuthenticationError):
        return "API 키가 잘못됐어요. `.env`의 OPENAI_API_KEY를 확인하세요 (sk-로 시작, 앞뒤 공백 없이)."
    if isinstance(e, openai.PermissionDeniedError):
        return ("이 모델(또는 기능)을 쓸 권한이 없어요. 이미지 모델은 조직 인증이 필요할 수 있어요: "
                "platform.openai.com → Settings → Organization → Verify. 인증 후 반영까지 몇 분 걸려요.\n\n"
                "'움직이는 GIF (AI)'에서 이 오류가 났다면 GIF 프리뷰 접근 권한이 없는 거예요. "
                "'이미지(PNG)'로 만든 뒤 결과의 'GIF로 만들기'(효과 GIF)를 쓰세요.")
    if isinstance(e, openai.NotFoundError):
        return (f"모델을 찾을 수 없어요 (이미지: {IMAGE_MODEL}, 텍스트: {TEXT_MODEL}). "
                "사이드바의 '사용 가능한 모델 확인'으로 이름을 보고 `.env`에서 바꾸세요.")
    if isinstance(e, openai.RateLimitError):
        if "insufficient_quota" in str(e):
            return "크레딧이 부족해요. platform.openai.com → Billing에서 충전하세요."
        return "요청이 너무 많아요(레이트리밋). 1분쯤 기다렸다가 다시 시도하세요."
    if isinstance(e, openai.BadRequestError) and "sheet" in str(e):
        return ("AI GIF가 이 모델의 크기 한도를 넘었어요. 'GIF 프레임 수'를 줄이거나 비율을 정사각으로 바꿔 보세요. "
                f"안 되면 PNG로 만든 뒤 '효과 GIF'를 쓰세요.\n\n원문: {e}")
    if isinstance(e, openai.BadRequestError):
        return ("요청이 거부됐어요. 사이즈나 품질이 모델과 안 맞거나(GIF는 크기 제한이 더 작을 수 있어요), "
                f"프롬프트나 사진이 정책에 걸렸을 수 있어요.\n\n원문: {e}")
    if isinstance(e, openai.APIConnectionError):
        return "OpenAI 서버에 연결하지 못했어요. 인터넷 연결을 확인하세요."
    return f"알 수 없는 오류: {e}"

"""실행: streamlit run app.py  (127.0.0.1 전용, .streamlit/config.toml)"""
import io
import json
import os
from datetime import datetime
from pathlib import Path

import streamlit as st
from PIL import Image

import deck
import fx
import gen
import video

st.set_page_config(page_title="PPT 맞춤 이미지 생성기", layout="wide")
ss = st.session_state


@st.cache_data(show_spinner=False)
def to_png(data):
    return gen.to_png(data)


@st.cache_data(show_spinner="GIF/MP4 만드는 중...")
def render_ai(raw_gif, key_ms, last_ms, interp, upscale):
    return video.render(video.gif_frames(raw_gif), key_ms, last_ms, interp, upscale)


@st.cache_data(show_spinner="GIF/MP4 만드는 중...")
def render_chain(pngs, key_ms, last_ms, interp, upscale):
    frames = [Image.open(io.BytesIO(b)) for b in pngs]
    return video.render(frames, key_ms, last_ms, interp, upscale)


@st.cache_data(show_spinner="GIF/MP4 만드는 중...")
def render_fx(png, effect, seconds, last_ms, upscale):
    # fx는 처음부터 24fps 연속 동작이라 프레임 홀드/보간이 필요 없다 (프레임당 1/24초)
    frames = fx.make_frames(Image.open(io.BytesIO(png)), effect, seconds, video.FPS)
    return video.render(frames, 1000 / video.FPS, last_ms, False, upscale)


def show_video(gif, mp4, stem, key):
    """미리보기 + GIF/MP4 다운로드, output 폴더에도 저장 (설정 바꾸면 덮어씀)."""
    (ss.out / f"{stem}.gif").write_bytes(gif)
    (ss.out / f"{stem}.mp4").write_bytes(mp4)
    st.video(mp4, loop=True, autoplay=True, muted=True)
    a, b = st.columns(2)
    a.download_button(f"MP4 다운로드 ({len(mp4) / 1e6:.1f}MB)", mp4, f"{stem}.mp4", "video/mp4",
                      key=f"mp4{key}", type="primary", help="PPT에는 MP4가 화질이 훨씬 좋아요")
    b.download_button(f"GIF 다운로드 ({len(gif) / 1e6:.1f}MB)", gif, f"{stem}.gif", "image/gif", key=f"gif{key}")


def save(item):
    """생성 결과를 output/<덱 세션>/에 저장하고 목록 맨 앞에 넣는다. item: data(bytes), ext(png|gif), ..."""
    ss.out.mkdir(parents=True, exist_ok=True)
    n = len(ss.results) + 1
    name = f"img_{n:02d}_ai_raw.gif" if item["ext"] == "gif" else f"img_{n:02d}.png"
    (ss.out / name).write_bytes(item["data"])
    with open(ss.out / "log.jsonl", "a") as f:
        f.write(json.dumps({k: v for k, v in item.items() if k != "data"} | {"file": name}, ensure_ascii=False) + "\n")
    ss.results.insert(0, item | {"n": n, "file": name})


def run(c, prompt, kind, count, gif_frames, photos):
    data = gen.make_images(c, prompt, kind, quality, count, ss.ref, photos, gif_frames)
    return [{"data": b, "ext": "gif" if gif_frames else "png"} for b in data]


# --- 사이드바 ---
with st.sidebar:
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if api_key:
        st.success("API 키: .env에서 불러옴")
    else:
        st.warning("`.env`에 OPENAI_API_KEY가 없어요. `.env`에 넣고 앱을 다시 실행하세요.")
    st.caption(f"이미지 모델: `{gen.IMAGE_MODEL}` · 텍스트 모델: `{gen.TEXT_MODEL}`")
    quality = st.selectbox("이미지 품질", ["low", "medium", "high"], help="테스트는 low로 하세요.")
    st.caption("💡 최종 출력용은 **high**를 권장해요. 테스트할 때는 low로 비용을 아끼세요.")
    st.divider()
    st.markdown("**GIF / MP4 출력**")
    key_ms = st.number_input("키프레임 유지 (ms)", 40, 2000, 250, 10,
                             help="프레임 홀드: 보간 없이 각 키프레임을 이 시간만큼 보여줘요. 24fps로 복제만 해요(블렌딩 없음).")
    last_ms = st.number_input("마지막 프레임 유지 (ms)", 0, 10000, 2000, 250)
    upscale = st.radio("해상도", ["원본 유지", "1920px 업스케일"], horizontal=True) != "원본 유지"
    interp = st.toggle("프레임 보간 (minterpolate)", False,
                       help="키프레임 사이를 움직임 추정으로 채워요. 동작이 크면 잔상이 생겨서 기본은 꺼져 있어요.")
    st.caption("GIF와 MP4를 항상 같이 저장해요.")
    st.divider()
    if st.button("사용 가능한 모델 확인", disabled=not api_key, help="models.list 호출 (무료)"):
        try:
            st.write(gen.image_models(gen.client(api_key)))
        except Exception as e:
            st.error(gen.explain(e))

st.title("PPT 맞춤 이미지 생성기")

# --- 1. 업로드 + 분석 ---
up = st.file_uploader("PPT 파일 (.pptx)", type="pptx")
if not up:
    st.stop()
if ss.get("deck_name") != up.name:
    ss.deck_name, ss.deck, ss.profile, ss.results, ss.ref = up.name, deck.read(up), None, [], None
    ss.out = Path("output") / f"{datetime.now():%Y%m%d_%H%M%S}_{Path(up.name).stem}"
d = ss.deck
st.caption(f"슬라이드 {len(d['slides'])}장 · 참고 그림 {len(d['pictures'])}장 · 폰트 {', '.join(d['fonts']) or '-'}")
if d["colors"]:
    st.markdown(" ".join(f'<span style="display:inline-block;width:28px;height:28px;border-radius:4px;'
                         f'background:#{h};border:1px solid #ccc" title="{k} #{h}"></span>'
                         for k, h in d["colors"].items()), unsafe_allow_html=True)

if not ss.profile:
    if st.button("① PPT 분위기 분석하기 (텍스트 모델 1회 호출)", type="primary", disabled=not api_key):
        try:
            with st.spinner("PPT 내용과 디자인을 읽는 중..."):
                ss.profile = gen.analyze(gen.client(api_key), d)
            st.rerun()
        except Exception as e:
            st.error(gen.explain(e))
    st.stop()

with st.expander("PPT 분석 결과 (고칠 수 있어요)", expanded=False):
    ss.profile["summary"] = st.text_area("내용 요약", ss.profile["summary"], height=80)
    ss.profile["style"] = st.text_area("비주얼 스타일 (모든 이미지에 적용)", ss.profile["style"], height=100)

# --- 2. 참고 자료: 그림체 기준 + 함께 쓸 사진 ---
style_col, photo_col = st.columns([1, 2], gap="large")
with style_col.container(border=True):
    st.markdown("**그림체 기준** (1장)  \n새 이미지가 이 그림체를 따라가요")
    if ss.ref:
        st.image(ss.ref)
        if st.button("기준 해제"):
            ss.ref = None
            st.rerun()
    ref_up = st.file_uploader("기준 이미지 올리기", type=["png", "jpg", "jpeg", "webp"], key="ref_up",
                              help="또는 아래 결과에서 '이 그림체로 더 만들기'")
    if ref_up and ss.get("ref_id") != ref_up.file_id:
        ss.ref, ss.ref_id = to_png(ref_up.getvalue()), ref_up.file_id
        st.rerun()

with photo_col.container(border=True):
    st.markdown(f"**함께 쓸 사진** (최대 {gen.MAX_PHOTOS}장)  \n제품·인물·장소·로고처럼 이미지 안에 들어가야 할 것")
    files = st.file_uploader("사진 올리기 (여러 장 가능)", type=["png", "jpg", "jpeg", "webp"],
                             accept_multiple_files=True, key="photos_up")
    if len(files) > gen.MAX_PHOTOS:
        st.warning(f"사진은 {gen.MAX_PHOTOS}장까지만 써요. 앞의 {gen.MAX_PHOTOS}장만 사용해요.")
    photos = []
    cols = st.columns(5)
    for i, f in enumerate(files[:gen.MAX_PHOTOS]):
        with cols[i % 5]:
            st.image(f.getvalue())
            if st.checkbox(f"사진 {i + 1}", value=True, key=f"use_{f.file_id}",
                           help=f.name):
                photos.append((i + 1, to_png(f.getvalue())))
    if files:
        st.caption(f"이번 요청에 {len(photos)}장 사용 · 요청에서 '사진 1', '사진 2'처럼 가리킬 수 있어요")

# --- 3. 요청 → 이미지 / GIF ---
with st.form("req"):
    request = st.text_area("어떤 이미지가 필요하세요?", height=90,
                           placeholder="예) 3번 슬라이드 오른쪽 절반에 넣을, 따뜻한 느낌의 팀 협업 이미지\n"
                                       "예) 사진 1의 제품이 책상 위에 놓인 장면, 표지 배경용")
    a, b, c_ = st.columns(3)
    out_type = a.radio("결과물", ["이미지 (PNG)", "움직이는 GIF (AI)"], horizontal=True,
                       help="AI GIF는 모델이 직접 움직임을 그려요. 계정에 GIF 프리뷰 권한이 있어야 해요.")
    count = b.number_input("장수", 1, 4, 1, help="같은 요청으로 여러 장을 한 번에 만들어요.")
    frames = c_.slider("GIF 프레임 수", 2, 16, 9, help="AI GIF일 때만 사용")
    tags = (["기준 그림체"] if ss.ref else []) + ([f"사진 {len(photos)}장"] if photos else [])
    go = st.form_submit_button("② 만들기" + (f" · {' + '.join(tags)} 적용" if tags else ""),
                               type="primary", disabled=not api_key)
    st.caption("호출: 텍스트 1회 + 이미지 1회(요청한 장수만큼 생성)")
if go and request.strip():
    gif_frames = frames if out_type.startswith("움직이는") else 0
    try:
        c = gen.client(api_key)
        with st.spinner("PPT에 맞게 프롬프트 만드는 중..."):
            plan = gen.design(c, d, ss.profile["summary"], ss.profile["style"], request,
                              ss.ref, photos, bool(gif_frames))
        what = f"GIF {count}개" if gif_frames else f"이미지 {count}장"
        with st.spinner(f"{what} 생성 중... ({gen.KIND_LABEL[plan['kind']]}, 수십 초 걸릴 수 있어요)"):
            outs = run(c, plan["prompt"], plan["kind"], count, gif_frames, photos)
        for o in outs:
            save({"request": request, "quality": quality, "styled": bool(ss.ref), "photos": len(photos),
                  "gif_frames": gif_frames, **plan, **o})
    except Exception as e:
        st.error(gen.explain(e))

# --- 4. 결과 (최신순) ---
for r in ss.results:
    st.divider()
    left, right = st.columns([3, 2])
    stem = f"img_{r['n']:02d}"
    with left:
        if r["ext"] == "gif":
            try:
                show_video(*render_ai(r["data"], key_ms, last_ms, interp, upscale), stem, r["n"])
            except Exception as e:
                st.error(str(e))
                st.image(r["data"])
        else:
            st.image(r["data"])
    with right:
        kind = gen.KIND_LABEL[r["kind"]] + (" · AI GIF" if r["ext"] == "gif" else "")
        st.markdown(f"**#{r['n']} · {kind}**  \n{r['request']}")
        extra = (["기준 그림체"] if r.get("styled") else []) + ([f"사진 {r['photos']}장"] if r.get("photos") else [])
        st.caption(r["note"] + (f" · {' + '.join(extra)} 적용" if extra else ""))
        if r["ext"] == "png":
            st.download_button("PNG 다운로드", r["data"], r["file"], "image/png", key=f"dl{r['n']}", type="primary")
        else:
            st.download_button("AI 원본 GIF (보간 전)", r["data"], r["file"], "image/gif", key=f"dl{r['n']}")
        if st.button("이 그림체로 더 만들기", key=f"ref{r['n']}", help="이 결과를 그림체 기준으로 정해요"):
            ss.ref = to_png(r["data"])  # GIF면 첫 프레임
            st.rerun()
        with st.expander("프롬프트 고쳐서 다시 만들기"):
            p = st.text_area("프롬프트", r["prompt"], height=140, key=f"p{r['n']}")
            k = st.selectbox("비율", list(gen.SIZES), list(gen.SIZES).index(r["kind"]),
                             format_func=gen.KIND_LABEL.get, key=f"k{r['n']}")
            st.caption("지금 설정된 그림체 기준과 체크된 사진을 사용해요.")
            if st.button("다시 만들기 (이미지 1회 호출)", key=f"re{r['n']}", disabled=not api_key):
                try:
                    with st.spinner("생성 중..."):
                        o = run(gen.client(api_key), p, k, 1, r.get("gif_frames", 0), photos)[0]
                    save({**r, **o, "prompt": p, "kind": k, "quality": quality, "styled": bool(ss.ref),
                          "photos": len(photos), "note": f"#{r['n']}의 프롬프트를 고쳐서 다시 만든 결과예요."})
                    st.rerun()
                except Exception as e:
                    st.error(gen.explain(e))
        if r["ext"] == "png":
            with st.expander("AI 체인 애니메이션 (프레임마다 이미지 1회 호출)"):
                motion = st.text_input("동작", key=f"mo{r['n']}", placeholder="예) 인물이 천천히 고개를 돌려 웃는다")
                nk = st.slider("키프레임 수 (원본 포함)", 3, 8, 5, key=f"nk{r['n']}")
                st.caption(f"호출: 이미지 {nk - 1}회 · 매 프레임에 직전 프레임 + 이 원본 이미지를 같이 넣어 "
                           "얼굴을 원본 기준으로 유지해요")
                if st.button("체인 생성", key=f"ch{r['n']}", disabled=not (api_key and motion.strip())):
                    c, frames = gen.client(api_key), [r["data"]]
                    bar = st.progress(0.0, "프레임 생성 중...")
                    try:
                        for k in range(2, nk + 1):
                            frames.append(gen.chain_step(c, frames[-1], r["data"], motion, k, nk, r["kind"], quality))
                            bar.progress((k - 1) / (nk - 1), f"{k}/{nk} 프레임")
                    except Exception as e:  # 이미 만든 프레임(비용 낸 것)은 살려 둔다
                        st.error(f"{len(frames)}번째 프레임까지 만들고 멈췄어요. " + gen.explain(e))
                    bar.empty()
                    if len(frames) >= 2:
                        ss[f"chain{r['n']}"] = frames
                        for i, b in enumerate(frames, 1):
                            (ss.out / f"{stem}_chain_{i:02d}.png").write_bytes(b)
                if ss.get(f"chain{r['n']}"):
                    frames = ss[f"chain{r['n']}"]
                    st.image(frames, width=90, caption=[str(i) for i in range(1, len(frames) + 1)])
                    try:
                        show_video(*render_chain(tuple(frames), key_ms, last_ms, interp, upscale),
                                   f"{stem}_chain", f"ch{r['n']}")
                    except Exception as e:
                        st.error(str(e))
            with st.expander("효과 GIF / MP4로 만들기 (API 호출 없음)"):
                eff = st.selectbox("효과", list(fx.EFFECTS), 2, format_func=fx.EFFECTS.get, key=f"e{r['n']}")
                sec = st.slider("길이(초)", 2.0, 8.0, 4.0, 0.5, key=f"s{r['n']}")
                if st.button("만들기", key=f"g{r['n']}"):
                    ss[f"fx{r['n']}"] = True
                if ss.get(f"fx{r['n']}"):
                    try:
                        show_video(*render_fx(r["data"], eff, sec, last_ms, upscale), f"{stem}_fx", f"fx{r['n']}")
                    except Exception as e:
                        st.error(str(e))

"""프레임 → 고화질 GIF + MP4 (ffmpeg 한 번 실행으로 둘 다).

프레임 홀드(복제, 기본) 또는 보간(minterpolate mci) → 해상도 → [GIF: 전용 팔레트 + sierra2_4a] / [MP4: H.264 CRF18 yuv420p]
ffmpeg는 imageio-ffmpeg에 들어 있는 바이너리를 쓴다 (따로 설치 불필요).
"""
import io
import subprocess
import tempfile
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageSequence

FPS = 24


def flatten(img, bg=(255, 255, 255)):
    """투명 영역을 흰 배경 위에 합성. 그냥 convert("RGB")하면 투명 픽셀 아래 숨은 색(팔레트 색)이 드러난다.
    AI GIF는 배경 일부를 투명으로 주고, 그 모양이 프레임마다 바뀌어서 배경에 색이 얹혀 보였다."""
    rgba = img.convert("RGBA")
    out = Image.new("RGB", rgba.size, bg)
    out.paste(rgba, mask=rgba.getchannel("A"))
    return out


def gif_frames(data):
    """GIF bytes → 흰 배경에 합성한 RGB 프레임 목록 (원본 프레임 간격은 무시: 프레임 홀드로 다시 정한다)."""
    return [flatten(f) for f in ImageSequence.Iterator(Image.open(io.BytesIO(data)))]


def repeats(n, key_ms, last_ms, fps=FPS):
    """프레임 홀드: 각 프레임을 24fps에서 몇 번 복제할지. 누적 시간 기준 반올림이라 길이 오차가 쌓이지 않는다."""
    ends, t = [], 0.0
    for i in range(n):
        t += last_ms if i == n - 1 else key_ms
        ends.append(round(t * fps / 1000))
    counts = [e - s for s, e in zip([0] + ends[:-1], ends)]
    return [max(1, c) for c in counts]


def render(frames, key_ms=250, last_ms=2000, interpolate=False, upscale=False):
    """키프레임 → (gif bytes, mp4 bytes).
    기본(프레임 홀드): 각 프레임을 key_ms, 마지막은 last_ms 동안 유지. 24fps로 복제만 하고 블렌딩 없음.
    interpolate=True: minterpolate(mci)로 사이를 채움. 큰 동작에서는 잔상이 생긴다."""
    interpolate = interpolate and len(frames) >= 3  # minterpolate는 2프레임이면 아무것도 안 내보낸다
    if interpolate:
        seq, in_fps = frames, 1000 / key_ms
        chain = [f"minterpolate=fps={FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"]
        if last_ms > key_ms:
            chain.append(f"tpad=stop_mode=clone:stop_duration={(last_ms - key_ms) / 1000}")
    else:
        seq = [f for f, k in zip(frames, repeats(len(frames), key_ms, last_ms)) for _ in range(k)]
        in_fps, chain = FPS, []
    # 업스케일은 보간 뒤에: 작은 해상도에서 보간하는 게 훨씬 빠르다. H.264는 짝수 크기가 필요.
    chain.append("scale=1920:-2:flags=lanczos" if upscale else "scale=trunc(iw/2)*2:trunc(ih/2)*2")
    graph = (f"[0:v]{','.join(chain)},split=3[g1][g2][m];"
             "[g1]palettegen=stats_mode=full[p];[g2][p]paletteuse=dither=sierra2_4a[gif];"
             "[m]format=yuv420p[mp4]")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for i, f in enumerate(seq):
            flatten(f).save(tmp / f"{i:05d}.png", compress_level=1)
        cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
               "-framerate", f"{in_fps:.4f}", "-i", str(tmp / "%05d.png"),
               "-filter_complex", graph,
               "-map", "[gif]", "-loop", "0", str(tmp / "out.gif"),
               "-map", "[mp4]", "-c:v", "libx264", "-crf", "18", "-preset", "slow", "-r", str(FPS),
               "-movflags", "+faststart", str(tmp / "out.mp4")]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"ffmpeg 변환 실패: {r.stderr.strip()[-500:]}")
        return (tmp / "out.gif").read_bytes(), (tmp / "out.mp4").read_bytes()

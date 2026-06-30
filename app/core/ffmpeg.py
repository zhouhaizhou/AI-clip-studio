import hashlib
import json
import os
import shutil
import subprocess
from typing import Optional
from app.core.errors import AcsError
from app.core.schemas import ProbeResult


def ffmpeg_available() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _run(cmd: list, err_code: str):
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise AcsError(err_code, proc.stderr.decode("utf-8", "ignore")[-500:])
    return proc


def make_synth_sample(out_path: str, seconds: int = 30) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    cmd = ["ffmpeg", "-y",
           "-f", "lavfi", "-i", f"testsrc=size=1280x720:rate=30:duration={seconds}",
           "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", out_path]
    _run(cmd, "RENDER_FAILED")
    return out_path


def _hash_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def ffprobe(path: str) -> ProbeResult:
    if not os.path.exists(path):
        raise AcsError("INPUT_NOT_FOUND", path)
    cmd = ["ffprobe", "-v", "quiet", "-print_format", "json",
           "-show_format", "-show_streams", path]
    proc = _run(cmd, "FFPROBE_FAILED")
    info = json.loads(proc.stdout.decode("utf-8", "ignore"))
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise AcsError("INPUT_UNSUPPORTED_FORMAT", "no video stream")
    dur = float(info.get("format", {}).get("duration", 0.0))
    fr = v.get("r_frame_rate", "0/1")
    try:
        num, den = fr.split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except Exception:
        fps = 0.0
    src_hash = _hash_file(path)
    return ProbeResult(duration_ms=int(dur * 1000), width=int(v.get("width", 0)),
                       height=int(v.get("height", 0)), fps=round(fps, 3),
                       codec=v.get("codec_name", "unknown"), has_audio=a is not None,
                       source_hash=src_hash)


def extract_audio(src: str, out_wav: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    cmd = ["ffmpeg", "-y", "-i", src, "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", out_wav]
    _run(cmd, "AUDIO_EXTRACT_FAILED")
    if not os.path.exists(out_wav) or os.path.getsize(out_wav) == 0:
        raise AcsError("AUDIO_EXTRACT_FAILED", "empty wav")
    return out_wav


def cut_clip(src: str, start_ms: int, end_ms: int, out_path: str,
             width: int = 540, height: int = 960, subtitle_path: Optional[str] = None) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    start = max(0, start_ms) / 1000.0
    dur = max(0.1, (end_ms - start_ms) / 1000.0)
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
          f"crop={width}:{height}")
    if subtitle_path:
        sp = subtitle_path.replace(":", "\\:").replace("'", "\\'")
        vf += f",subtitles='{sp}'"
    cmd = ["ffmpeg", "-y", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", src,
           "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-movflags", "+faststart", out_path]
    _run(cmd, "RENDER_FAILED")
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise AcsError("RENDER_FAILED", "empty output")
    return out_path

import os
import pytest
from app.core import ffmpeg

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def test_synth_probe_extract_cut(tmp_path):
    src = ffmpeg.make_synth_sample(str(tmp_path / "in.mp4"), seconds=4)
    probe = ffmpeg.ffprobe(src)
    assert probe.has_audio is True
    assert probe.duration_ms >= 3000
    wav = ffmpeg.extract_audio(src, str(tmp_path / "a.wav"))
    assert os.path.getsize(wav) > 0
    out = ffmpeg.cut_clip(src, 0, 2000, str(tmp_path / "clip.mp4"))
    assert os.path.getsize(out) > 0
    op = ffmpeg.ffprobe(out)
    assert op.width == 540 and op.height == 960

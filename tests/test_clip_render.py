import os
import pytest
from app.core import ffmpeg, clip_render
from app.core.storage import LocalStorage
from app.core.schemas import Transcript

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def test_render_asset_preview_with_subtitle(tmp_path):
    storage = LocalStorage(str(tmp_path / "storage"))
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=10)
    segment = {"id": "seg_x", "start_ms": 0, "end_ms": 8000}
    asset = {"segment_id": "seg_x", "duration": 5}
    t = Transcript(language="zh-CN", provider="mock", segments=[
        {"id": "s0", "text": "第一句", "start_ms": 0, "end_ms": 3000},
        {"id": "s1", "text": "第二句", "start_ms": 3000, "end_ms": 6000}])
    pk, sk = clip_render.render_asset_preview(storage, src, "task_x", segment, asset, transcript=t)
    assert storage.exists(pk) and os.path.getsize(storage.path(pk)) > 0
    assert storage.exists(sk) and storage.read_text(sk).startswith("WEBVTT")
    s, e = clip_render.asset_bounds(segment, asset)
    assert (s, e) == (0, 5000)

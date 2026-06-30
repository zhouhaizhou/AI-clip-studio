# AI Clip Studio · Deliverable 4（审核台编辑闭环：起止点/字幕增量重渲）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans。Steps 用 `- [ ]` 跟踪。

**Goal:** 实现 doc06 §5 的编辑闭环：改起止点只重切当前 clip（增量重渲，不重跑 ASR/高光），改字幕只重建该 clip 字幕 sidecar，改标题/hook 不重渲；编辑动作写 audit/metrics（BoundaryDelta/SubtitleEditRate 输入）。不依赖真实 API/素材。

**Architecture:** 新增 `app/core/clip_render.py` 纯函数 `render_asset_preview`（单条 asset 切片 + 可选重建 VTT），worker 渲染步骤改用它（DRY）。API 增 `POST /assets/:id/rerender`（按当前 segment 边界重切，读 transcript.json 重建字幕）、`PATCH /assets/:id/subtitle`（改 VTT sidecar）；`PATCH /segments/:id` 在起止点变更时把受影响 asset 置 `edited` 并记 boundary 事件。MVP 单条重切同步在 API 进程内执行（一条短 clip ~1s）。

**Tech Stack:** 既有栈（FastAPI + ffmpeg + sqlite）。

## Global Constraints

- 不破坏 D1–D3：默认 mock、`scripts/smoke.sh` 仍 SMOKE PASS、pytest 全绿。
- 增量重渲只动当前 asset 的 `clips/{seg}_{dur}_9x16.mp4` 与 `.vtt`，不触发 pipeline 重跑。
- 预览为 sidecar 字幕（不硬烧），故改字幕只重写 VTT、不重切 mp4。
- 编辑事件：`clip_trimmed`（payload 含 old/new start/end）、`subtitle_edited`（payload 含 changed_chars/total_chars）、`title_edited`/`hook_edited`（已部分有）。
- TDD；提交信息中文 + `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`；pytest 不接 `| tail`。

## 文件结构（D4 增量）

```
app/core/clip_render.py            # render_asset_preview（纯函数）
app/worker/steps/__init__.py       # render_clip_previews 改用 clip_render（DRY）
app/api/review.py                  # PATCH segments 边界事件 + POST assets/:id/rerender + PATCH assets/:id/subtitle
web/app.js                         # 审核台：起止点微调 + 重渲 + 字幕编辑入口
tests/test_clip_render.py          # 新增
tests/test_api_edit.py             # 新增（集成）
README.md
```

---

### Task 1: clip_render 纯函数 + worker 复用

**Files:**
- Create: `app/core/clip_render.py`
- Modify: `app/worker/steps/__init__.py`（`render_clip_previews` 改用 clip_render）
- Test: `tests/test_clip_render.py`

**Interfaces:**
- `clip_render.asset_bounds(segment: dict, asset: dict) -> (start_ms, end_ms)`（end = min(segment.end_ms, start + duration*1000)）。
- `clip_render.render_asset_preview(storage, source_path, task_id, segment: dict, asset: dict, transcript=None, width=540, height=960) -> (preview_key, subtitle_key|None)`（ffmpeg 切片到 9:16；transcript 非空时用 `subtitles.build_clip_vtt` 重写 VTT sidecar）。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_clip_render.py
import os
import pytest
from app.core import db, ffmpeg, clip_render
from app.core.config import load_config
from app.core.repository import Repo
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
    # 5s 时长上限裁剪：end = min(8000, 0+5000) = 5000
    s, e = clip_render.asset_bounds(segment, asset)
    assert (s, e) == (0, 5000)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_clip_render.py -q ; echo "exit=$?"`
Expected: FAIL（ModuleNotFoundError clip_render）

- [ ] **Step 3: 实现**

```python
# app/core/clip_render.py
from app.core import ffmpeg, subtitles


def asset_bounds(segment: dict, asset: dict):
    start = segment["start_ms"]
    end = min(segment["end_ms"], start + asset["duration"] * 1000)
    return start, max(end, start + 1)


def render_asset_preview(storage, source_path, task_id, segment, asset,
                         transcript=None, width=540, height=960):
    start, end = asset_bounds(segment, asset)
    seg_id = asset["segment_id"]
    dur = asset["duration"]
    preview_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}_9x16.mp4")
    ffmpeg.cut_clip(source_path, start, end, storage.path(preview_key),
                    width=width, height=height)
    subtitle_key = None
    if transcript is not None:
        vtt = subtitles.build_clip_vtt(transcript, start, end)
        subtitle_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}.vtt")
        storage.write_text(subtitle_key, vtt)
    return preview_key, subtitle_key
```

```python
# app/worker/steps/__init__.py  —  render_clip_previews 改为复用 clip_render
# 替换函数体内的 cut_clip 调用块：
def render_clip_previews(ctx):
    from app.core import clip_render
    seg_by_id = {s["id"]: s for s in ctx.repo.list_segments(ctx.task_id)}
    for a in ctx.repo.list_assets(ctx.task_id):
        s = seg_by_id[a["segment_id"]]
        ctx.repo.update_asset(a["id"], status="preview_rendering")
        try:
            preview_key, _ = clip_render.render_asset_preview(
                ctx.storage, ctx.task["source_path"], ctx.task_id, s, a, transcript=None)
            ctx.repo.update_asset(a["id"], status="preview_ready", preview_path=preview_key)
        except AcsError as e:
            ctx.repo.update_asset(a["id"], status="render_failed")
            ctx.repo.record_step_run(ctx.task_id, "render_clip_previews", "failed",
                                     time.time(), time.time(), error_type=e.code,
                                     error_message=e.message)
```

> worker 传 `transcript=None`（`build_subtitles` 已先写 VTT），只复用切片逻辑；预览 key 命名不变，下游 quality/assets 不受影响。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `./.venv/bin/python -m pytest tests/test_clip_render.py tests/test_pipeline.py tests/test_worker.py -q ; echo "exit=$?"`
Expected: PASS（pipeline/worker 仍绿，证明重构无回归）

- [ ] **Step 5: 提交**

```bash
git add app/core/clip_render.py app/worker/steps/__init__.py tests/test_clip_render.py
git commit -m "feat: clip_render 单条切片纯函数 + worker 渲染复用

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: API 编辑闭环（边界事件 + rerender + 字幕编辑）

**Files:**
- Modify: `app/api/review.py`
- Test: `tests/test_api_edit.py`

**Interfaces（前缀 `/api/clips`）:**
- `PATCH /segments/{id}`（扩展）：当 `start_ms`/`end_ms` 变更，受影响 asset 置 `edited`，记 `clip_trimmed` 事件（payload old/new）。
- `POST /assets/{id}/rerender`：读 task.source_path + segment 当前边界 + `artifacts/transcript.json` → `clip_render.render_asset_preview` → asset `preview_ready` + preview/subtitle path，记 `preview_rendered` + audit `edit_boundary`。无 ffmpeg/transcript 时返回错误码。
- `PATCH /assets/{id}/subtitle` body `{vtt}`：写该 asset 的 VTT sidecar，记 `subtitle_edited`（payload chars），不重切 mp4。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_api_edit.py
import os
import pytest
from fastapi.testclient import TestClient
from app.core import ffmpeg

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def _bootstrap(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    from app.worker import main as worker_main
    cfg = load_config()
    conn = db.connect(cfg.db_path); db.migrate(conn); repo = Repo(conn)
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=20)
    tid = repo.create_task(source_path=src, clip_count=2, target_durations=(10,))
    worker_main.process_one(conn, cfg, owner="w1")
    seg = repo.list_segments(tid)[0]
    asset = [a for a in repo.list_assets(tid) if a["segment_id"] == seg["id"]][0]
    from app.api.main import create_app
    return TestClient(create_app()), tid, seg["id"], asset["id"]


def test_boundary_edit_marks_asset_and_records_event(tmp_path, monkeypatch):
    c, tid, sid, aid = _bootstrap(tmp_path, monkeypatch)
    r = c.patch(f"/api/clips/segments/{sid}", json={"start_ms": 1000, "end_ms": 9000})
    assert r.status_code == 200
    assets = c.get(f"/api/clips/tasks/{tid}/assets").json()
    assert any(a["status"] == "edited" for a in assets)
    summary = c.get("/api/clips/analytics/summary").json()
    assert summary["events"].get("clip_trimmed", 0) >= 1


def test_rerender_produces_new_preview(tmp_path, monkeypatch):
    c, tid, sid, aid = _bootstrap(tmp_path, monkeypatch)
    c.patch(f"/api/clips/segments/{sid}", json={"start_ms": 2000, "end_ms": 9000})
    r = c.post(f"/api/clips/assets/{aid}/rerender")
    assert r.status_code == 200 and r.json()["status"] == "preview_ready"
    purl = r.json()["previewUrl"]
    got = c.get(purl)
    assert got.status_code == 200 and len(got.content) > 0


def test_subtitle_edit_writes_vtt(tmp_path, monkeypatch):
    c, tid, sid, aid = _bootstrap(tmp_path, monkeypatch)
    new_vtt = "WEBVTT\n\n1\n00:00:00.000 --> 00:00:02.000\n手改字幕\n"
    r = c.patch(f"/api/clips/assets/{aid}/subtitle", json={"vtt": new_vtt})
    assert r.status_code == 200
    summary = c.get("/api/clips/analytics/summary").json()
    assert summary["events"].get("subtitle_edited", 0) >= 1
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_api_edit.py -q ; echo "exit=$?"`
Expected: FAIL（404 rerender/subtitle 未实现）

- [ ] **Step 3: 实现（app/api/review.py）**

在 `patch_segment` 内，处理边界变更后追加（在 `record_audit` 之前/之后）：

```python
    if "start_ms" in fields or "end_ms" in fields:
        old = {"start_ms": seg.get("start_ms") if seg else None,
               "end_ms": seg.get("end_ms") if seg else None}
        for a in repo.list_assets(seg["task_id"]) if seg else []:
            if a["segment_id"] == seg_id:
                repo.update_asset(a["id"], status="edited")
        repo.record_event("clip_trimmed", task_id=seg["task_id"] if seg else None,
                          segment_id=seg_id,
                          payload={"old": old, "new": {k: fields.get(k) for k in ("start_ms", "end_ms")}})
```

> 注意：`update_segment_fields` 已先写入新值，故 `old` 取的是更新后的值——为拿真实旧值，改为在更新前先 `repo.get_segment(seg_id)` 存旧值。最终 `patch_segment` 结构：先取旧 seg → 更新字段 → 记事件用旧/新值。完整替换 `patch_segment`：

```python
@router.patch("/segments/{seg_id}")
def patch_segment(seg_id: str, body: PatchSegment):
    repo, _ = _repo()
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "no fields")
    old = repo.get_segment(seg_id)
    repo.update_segment_fields(seg_id, status="edited", **fields)
    seg = repo.get_segment(seg_id)
    repo.record_audit("edit_segment", task_id=seg["task_id"] if seg else None, payload=fields)
    if "title" in fields and seg:
        repo.record_event("title_edited", task_id=seg["task_id"], segment_id=seg_id)
    if "hook" in fields and seg:
        repo.record_event("hook_edited", task_id=seg["task_id"], segment_id=seg_id)
    if ("start_ms" in fields or "end_ms" in fields) and seg:
        for a in repo.list_assets(seg["task_id"]):
            if a["segment_id"] == seg_id:
                repo.update_asset(a["id"], status="edited")
        repo.record_event("clip_trimmed", task_id=seg["task_id"], segment_id=seg_id,
                          payload={"old": {"start_ms": old["start_ms"], "end_ms": old["end_ms"]} if old else {},
                                   "new": {"start_ms": seg["start_ms"], "end_ms": seg["end_ms"]}})
    return {"ok": True}
```

新增两个路由（文件末尾）：

```python
from app.core import clip_render
from app.core.errors import AcsError
from app.core.schemas import Transcript


@router.post("/assets/{asset_id}/rerender")
def rerender(asset_id: str):
    repo, storage = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    seg = repo.get_segment(asset["segment_id"])
    task = repo.get_task(asset["task_id"])
    if not seg or not task:
        raise HTTPException(404, "segment/task not found")
    transcript = None
    tkey = storage.key("tasks", task["id"], "artifacts", "transcript.json")
    if storage.exists(tkey):
        transcript = Transcript.model_validate(storage.read_json(tkey))
    repo.update_asset(asset_id, status="preview_rendering")
    try:
        preview_key, sub_key = clip_render.render_asset_preview(
            storage, task["source_path"], task["id"], seg, asset, transcript=transcript)
    except AcsError as e:
        repo.update_asset(asset_id, status="render_failed")
        raise HTTPException(400, e.code)
    repo.update_asset(asset_id, status="preview_ready", preview_path=preview_key,
                      **({"subtitle_path": sub_key} if sub_key else {}))
    repo.record_event("preview_rendered", task_id=task["id"], segment_id=seg["id"], asset_id=asset_id)
    repo.record_audit("edit_boundary", task_id=task["id"], payload={"asset_id": asset_id})
    return {"ok": True, "status": "preview_ready",
            "previewUrl": storage.public_url(preview_key)}


class SubtitleEdit(BaseModel):
    vtt: str


@router.patch("/assets/{asset_id}/subtitle")
def edit_subtitle(asset_id: str, body: SubtitleEdit):
    repo, storage = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    key = storage.key("tasks", asset["task_id"], "clips",
                      f'{asset["segment_id"]}_{asset["duration"]}.vtt')
    old = storage.read_text(key) if storage.exists(key) else ""
    storage.write_text(key, body.vtt)
    repo.update_asset(asset_id, status="edited", subtitle_path=key)
    repo.record_event("subtitle_edited", task_id=asset["task_id"], segment_id=asset["segment_id"],
                      asset_id=asset_id,
                      payload={"changed_chars": abs(len(body.vtt) - len(old)), "total_chars": len(body.vtt)})
    return {"ok": True}
```

> `app/api/review.py` 顶部已 `from pydantic import BaseModel`；新增的 `from app.core import clip_render` 等放文件末尾 import 即可（Python 允许函数前模块级 import 出现在文件后部，只要在调用前执行——这些在模块加载时执行，位于路由函数定义前，安全）。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `./.venv/bin/python -m pytest tests/test_api_edit.py tests/test_api_review.py -q ; echo "exit=$?"`
Expected: PASS
Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿

- [ ] **Step 5: 提交**

```bash
git add app/api/review.py tests/test_api_edit.py
git commit -m "feat: 审核台编辑闭环 API（边界事件 + 单条重渲 + 字幕编辑）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: 审核台编辑 UI + README + smoke 回归

**Files:**
- Modify: `web/app.js`, `README.md`

**Interfaces:** 无新接口。审核台每条候选加：起止点输入(秒) + 「保存并重渲」按钮（PATCH segment + POST rerender）；字幕文本框 + 「保存字幕」（PATCH subtitle）。

- [ ] **Step 1: web/app.js 在候选渲染处追加编辑控件**

在 `openTask` 的 `segs.forEach` 内，`div` 追加：

```javascript
    // 起止点微调（秒）+ 重渲
    const edit = document.createElement("div"); edit.className = "edit";
    const ss = document.createElement("input"); ss.type = "number"; ss.value = Math.round((s.start_ms||0)/1000); ss.title = "起(秒)"; ss.style.width = "64px";
    const ee = document.createElement("input"); ee.type = "number"; ee.value = Math.round((s.end_ms||0)/1000); ee.title = "止(秒)"; ee.style.width = "64px";
    const save = document.createElement("button"); save.textContent = "保存并重渲";
    save.onclick = async () => {
      await fetch(`${API}/segments/${s.id}`, {method:"PATCH", headers:{"Content-Type":"application/json"},
        body: JSON.stringify({start_ms: Number(ss.value)*1000, end_ms: Number(ee.value)*1000})});
      if (a) { const rr = await jpost(`${API}/assets/${a.id}/rerender`, {}); if (rr.previewUrl) document.getElementById("preview").src = rr.previewUrl + "?t=" + Date.now(); }
      await emit("clip_trimmed", {taskId:id, segmentId:s.id});
      openTask(id);
    };
    edit.appendChild(ss); edit.appendChild(ee); edit.appendChild(save);
    div.appendChild(edit);
```

- [ ] **Step 2: README 追加编辑闭环说明**

```markdown
## 审核台编辑闭环（增量重渲）

- 改起止点（审核台输入秒 → 保存并重渲）：只重切当前 clip，不重跑 ASR/高光。
- 改字幕：`PATCH /api/clips/assets/{id}/subtitle {vtt}` 只重写该 clip 字幕 sidecar。
- 改标题/Hook：`PATCH /api/clips/segments/{id}` 只改元数据，不重渲。
- 编辑动作写入埋点：`clip_trimmed` / `subtitle_edited` / `title_edited` / `hook_edited`（BoundaryDelta、SubtitleEditRate 的输入）。
```

- [ ] **Step 3: 全量回归 + smoke**

Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿
Run: `bash scripts/smoke.sh >/tmp/acs_smoke.log 2>&1; echo "smoke_exit=$?"; tail -1 /tmp/acs_smoke.log`
Expected: `smoke_exit=0` 且 `SMOKE PASS ✅`

- [ ] **Step 4: 提交**

```bash
git add web/app.js README.md
git commit -m "feat: 审核台编辑 UI（起止点微调+重渲）+ 编辑闭环文档

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

- doc06 §5 / spec §9 编辑闭环 → Task 2（边界/字幕/标题差异化重渲 + 埋点）；增量重渲底座 → Task 1。
- doc02 "不要跳过 P4"：审核台编辑闭环本计划落地。
- 不破坏 D1–D3：worker 渲染重构后用 pipeline/worker 测试回归；默认 mock；smoke 在 Task 3 回归。
- 占位扫描：无 TBD。
- 类型一致：`render_asset_preview(storage, source_path, task_id, segment, asset, transcript)` 在 worker 与 API 两处调用签名一致；asset 字段 `segment_id/duration`、segment 字段 `start_ms/end_ms` 与 schema 一致；事件名与 doc06 §6 对齐。

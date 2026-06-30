# AI Clip Studio · Deliverable 5（preview/final 导出分离 + 成本台账 + Free/Beta 限额）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans。Steps 用 `- [ ]` 跟踪。

**Goal:** 默认渲染低清 preview(540x960)，导出时才生成 final(1080x1920)，避免轻微编辑触发全量重跑；成本台账聚合 LLM 成本 + 渲染耗时 + 源分钟；Free/Beta 限额（建任务数上限 + 已有时长上限）。

**Architecture:** `clip_render` 拆 `render_asset_preview`/`render_asset_final`（共用私有 `_render_clip`，final 走 1080x1920、独立 `_final.mp4` key，不覆盖 preview）。API 增 `POST /assets/:id/export`（生成 final → `exported`）、`POST /tasks/:id/export`（批量 kept）、`GET /tasks/:id/cost`、`GET /analytics/cost`。`config` 加 `beta_max_tasks`，建任务超限返回 429。

**Tech Stack:** 既有栈。

## Global Constraints

- 不破坏 D1–D4：默认 mock、smoke SMOKE PASS、pytest 全绿。
- final 导出独立 key `clips/{seg}_{dur}_final.mp4`，不覆盖 preview；导出同步在 API 进程内执行。
- 成本台账只读现有 `acs_prompt_runs.cost` + `acs_step_runs.duration_ms` + `artifacts/probe.json`，不新增表。
- Beta 限额：`ACS_BETA_MAX_TASKS`（默认 0=不限）超限建任务返回 429 `BETA_LIMIT`；时长上限沿用 prepare_video 的 `INPUT_TOO_LONG`。
- TDD；提交信息中文 + `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`；pytest 不接 `| tail`。

## 文件结构（D5 增量）

```
app/core/clip_render.py     # 拆 _render_clip + render_asset_preview/render_asset_final
app/core/config.py          # 加 beta_max_tasks
app/api/review.py           # POST /assets/:id/export + POST /tasks/:id/export
app/api/metrics.py          # GET /tasks/:id/cost + GET /analytics/cost
app/api/tasks.py            # 建任务 Beta 限额
web/app.js                  # 导出按钮
tests/{test_export,test_cost_limits}.py
README.md
```

---

### Task 1: preview/final 渲染分离 + 导出 API

**Files:**
- Modify: `app/core/clip_render.py`, `app/api/review.py`
- Test: `tests/test_export.py`

**Interfaces:**
- `clip_render.render_asset_final(storage, source_path, task_id, segment, asset, transcript=None) -> (final_key, subtitle_key|None)`（1080x1920，key `clips/{seg}_{dur}_final.mp4`）。
- `render_asset_preview` 行为/签名/返回不变（540x960，`_9x16.mp4`）。
- API `POST /assets/{id}/export` → 生成 final，asset `status=exported`、`final_path`，记 `clip_exported` + audit `export`，返回 `{finalUrl}`。
- API `POST /tasks/{id}/export` → 对所有 `kept` asset 导出，返回 `{exported:[{asset_id, finalUrl}]}`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_export.py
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
    aid = repo.list_assets(tid)[0]["id"]
    from app.api.main import create_app
    return TestClient(create_app()), tid, aid


def test_export_one_produces_final_1080x1920(tmp_path, monkeypatch):
    c, tid, aid = _bootstrap(tmp_path, monkeypatch)
    c.post(f"/api/clips/assets/{aid}/review", json={"action": "approve"})
    r = c.post(f"/api/clips/assets/{aid}/export")
    assert r.status_code == 200
    furl = r.json()["finalUrl"]
    got = c.get(furl)
    assert got.status_code == 200 and len(got.content) > 0
    assets = c.get(f"/api/clips/tasks/{tid}/assets").json()
    a = next(a for a in assets if a["id"] == aid)
    assert a["status"] == "exported" and a["final_path"]


def test_batch_export_only_kept(tmp_path, monkeypatch):
    c, tid, aid = _bootstrap(tmp_path, monkeypatch)
    c.post(f"/api/clips/assets/{aid}/review", json={"action": "approve"})
    r = c.post(f"/api/clips/tasks/{tid}/export")
    assert r.status_code == 200
    exported = r.json()["exported"]
    assert len(exported) == 1 and exported[0]["asset_id"] == aid
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_export.py -q ; echo "exit=$?"`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/clip_render.py 重构为共用私有 + 两个 kind
from app.core import ffmpeg, subtitles


def asset_bounds(segment: dict, asset: dict):
    start = segment["start_ms"]
    end = min(segment["end_ms"], start + asset["duration"] * 1000)
    return start, max(end, start + 1)


def _render_clip(storage, source_path, task_id, segment, asset,
                 suffix, width, height, transcript):
    start, end = asset_bounds(segment, asset)
    seg_id = asset["segment_id"]
    dur = asset["duration"]
    out_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}_{suffix}.mp4")
    ffmpeg.cut_clip(source_path, start, end, storage.path(out_key), width=width, height=height)
    subtitle_key = None
    if transcript is not None:
        vtt = subtitles.build_clip_vtt(transcript, start, end)
        subtitle_key = storage.key("tasks", task_id, "clips", f"{seg_id}_{dur}.vtt")
        storage.write_text(subtitle_key, vtt)
    return out_key, subtitle_key


def render_asset_preview(storage, source_path, task_id, segment, asset,
                         transcript=None, width=540, height=960):
    return _render_clip(storage, source_path, task_id, segment, asset,
                        "9x16", width, height, transcript)


def render_asset_final(storage, source_path, task_id, segment, asset, transcript=None):
    return _render_clip(storage, source_path, task_id, segment, asset,
                        "final", 1080, 1920, transcript)
```

```python
# app/api/review.py 追加（与 rerender 同区域）
def _export_asset(repo, storage, asset):
    seg = repo.get_segment(asset["segment_id"])
    task = repo.get_task(asset["task_id"])
    if not seg or not task:
        return None
    repo.update_asset(asset["id"], status="exporting")
    final_key, _ = clip_render.render_asset_final(storage, task["source_path"], task["id"], seg, asset)
    repo.update_asset(asset["id"], status="exported", final_path=final_key)
    repo.record_event("clip_exported", task_id=task["id"], segment_id=seg["id"], asset_id=asset["id"])
    repo.record_audit("export", task_id=task["id"], payload={"asset_id": asset["id"]})
    return storage.public_url(final_key)


@router.post("/assets/{asset_id}/export")
def export_asset(asset_id: str):
    repo, storage = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    try:
        url = _export_asset(repo, storage, asset)
    except AcsError as e:
        repo.update_asset(asset_id, status="render_failed")
        raise HTTPException(400, e.code)
    if not url:
        raise HTTPException(404, "segment/task not found")
    return {"ok": True, "status": "exported", "finalUrl": url}


@router.post("/tasks/{task_id}/export")
def export_task(task_id: str):
    repo, storage = _repo()
    out = []
    for a in repo.list_assets(task_id):
        if a["status"] in ("kept", "edited", "preview_ready") and a["status"] == "kept":
            url = _export_asset(repo, storage, a)
            if url:
                out.append({"asset_id": a["id"], "finalUrl": url})
    return {"ok": True, "exported": out}
```

> 批量导出只处理 `kept`（doc06 §5）。

- [ ] **Step 4: 跑测试确认通过 + 回归**

Run: `./.venv/bin/python -m pytest tests/test_export.py tests/test_clip_render.py tests/test_pipeline.py -q ; echo "exit=$?"`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/clip_render.py app/api/review.py tests/test_export.py
git commit -m "feat: preview/final 渲染分离 + 单条/批量导出 API（1080x1920）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: 成本台账 + 建任务 Beta 限额

**Files:**
- Modify: `app/core/config.py`, `app/api/metrics.py`, `app/api/tasks.py`
- Test: `tests/test_cost_limits.py`

**Interfaces:**
- `config.Config.beta_max_tasks: int`（env `ACS_BETA_MAX_TASKS`，默认 0=不限）。
- `GET /api/clips/tasks/{id}/cost` → `{sourceMinutes, llmCost, renderSeconds, promptRuns}`（读 probe.json + prompt_runs + step_runs）。
- `GET /api/clips/analytics/cost` → `{totalLlmCost, taskCount, promptRuns}`。
- `POST /tasks`：`beta_max_tasks>0` 且现有任务数 ≥ 上限 → 429 `BETA_LIMIT`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_cost_limits.py
from fastapi.testclient import TestClient


def _client(tmp_path, monkeypatch, **env):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app.api.main import create_app
    return TestClient(create_app())


def test_beta_max_tasks_limit(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch, ACS_BETA_MAX_TASKS="1")
    r1 = c.post("/api/clips/tasks", json={"sourceVideoPath": "x.mp4"})
    assert r1.status_code == 200
    r2 = c.post("/api/clips/tasks", json={"sourceVideoPath": "y.mp4"})
    assert r2.status_code == 429


def test_cost_endpoints(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    tid = c.post("/api/clips/tasks", json={"sourceVideoPath": "x.mp4"}).json()["id"]
    # 直接写一条 prompt_run 模拟成本
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    repo = Repo(db.connect(load_config().db_path))
    repo.record_prompt_run(tid, "analyze_highlights", "claude", "claude-opus-4-8",
                           "v1", None, 1000, 500, 0.0175)
    cost = c.get(f"/api/clips/tasks/{tid}/cost").json()
    assert abs(cost["llmCost"] - 0.0175) < 1e-6
    agg = c.get("/api/clips/analytics/cost").json()
    assert abs(agg["totalLlmCost"] - 0.0175) < 1e-6 and agg["taskCount"] >= 1
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_cost_limits.py -q ; echo "exit=$?"`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/config.py — Config 加字段 + load_config 填充
# @dataclass 增加: beta_max_tasks: int
# load_config 增加: beta_max_tasks=int(os.environ.get("ACS_BETA_MAX_TASKS", "0")),
```

```python
# app/api/tasks.py — create_task 开头加限额
@router.post("/tasks")
def create_task(body: CreateTaskBody):
    repo = _repo()
    cfg = load_config()
    if cfg.beta_max_tasks > 0:
        n = repo.conn.execute("SELECT COUNT(*) c FROM acs_tasks").fetchone()["c"]
        if n >= cfg.beta_max_tasks:
            raise HTTPException(429, "BETA_LIMIT")
    tid = repo.create_task(source_path=body.sourceVideoPath, title=body.title,
                           category=body.category, clip_count=body.clipCount,
                           target_durations=tuple(body.targetDurations or (30,)))
    repo.record_event("project_created", task_id=tid)
    return {"id": tid, "status": "queued"}
```

> `app/api/tasks.py` 顶部已 `from app.core.config import load_config`、`from fastapi import HTTPException`。

```python
# app/api/metrics.py — 追加成本端点
import os
from app.core.storage import LocalStorage


@router.get("/tasks/{task_id}/cost")
def task_cost(task_id: str):
    cfg = load_config()
    repo = Repo(db.connect(cfg.db_path))
    storage = LocalStorage(cfg.storage_dir)
    rows = repo.conn.execute(
        "SELECT COALESCE(SUM(cost),0) cost, COUNT(*) n FROM acs_prompt_runs WHERE task_id=?",
        (task_id,)).fetchone()
    rsec = repo.conn.execute(
        "SELECT COALESCE(SUM(duration_ms),0) d FROM acs_step_runs "
        "WHERE task_id=? AND step LIKE 'render_%'", (task_id,)).fetchone()["d"]
    source_minutes = 0.0
    pkey = storage.key("tasks", task_id, "artifacts", "probe.json")
    if storage.exists(pkey):
        source_minutes = round(storage.read_json(pkey).get("duration_ms", 0) / 60000.0, 3)
    return {"sourceMinutes": source_minutes, "llmCost": rows["cost"],
            "promptRuns": rows["n"], "renderSeconds": round((rsec or 0) / 1000.0, 2)}


@router.get("/analytics/cost")
def analytics_cost():
    cfg = load_config()
    repo = Repo(db.connect(cfg.db_path))
    total = repo.conn.execute("SELECT COALESCE(SUM(cost),0) c, COUNT(*) n FROM acs_prompt_runs").fetchone()
    tasks = repo.conn.execute("SELECT COUNT(*) c FROM acs_tasks").fetchone()["c"]
    return {"totalLlmCost": total["c"], "promptRuns": total["n"], "taskCount": tasks}
```

> `app/api/metrics.py` 顶部已 `from app.core import db`、`from app.core.config import load_config`、`from app.core.repository import Repo`。

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `./.venv/bin/python -m pytest tests/test_cost_limits.py -q ; echo "exit=$?"`
Expected: PASS
Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿

- [ ] **Step 5: 提交**

```bash
git add app/core/config.py app/api/tasks.py app/api/metrics.py tests/test_cost_limits.py
git commit -m "feat: 成本台账（任务/聚合）+ 建任务 Beta 限额（429）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: 导出 UI + README + smoke 回归

**Files:**
- Modify: `web/app.js`, `README.md`

- [ ] **Step 1: web/app.js 在编辑控件后追加导出按钮**

在 `openTask` 的 `edit` 控件 `div.appendChild(edit)` 之后追加：

```javascript
    const exp = document.createElement("button");
    exp.textContent = "导出1080";
    exp.className = "ghost";
    exp.onclick = async () => {
      if (!a) return;
      const r = await jpost(`${API}/assets/${a.id}/export`, {});
      if (r.finalUrl) window.open(r.finalUrl, "_blank");
      await emit("clip_exported", { taskId: id, segmentId: s.id });
      openTask(id);
    };
    div.appendChild(exp);
```

- [ ] **Step 2: README 追加导出/成本/限额说明**

```markdown
## 导出分离 / 成本台账 / Beta 限额

- 预览默认低清 540x960；`POST /api/clips/assets/{id}/export` 才生成 1080x1920 final（`_final.mp4`），轻微编辑不触发全量重跑。
- 批量导出：`POST /api/clips/tasks/{id}/export` 只处理 `kept`。
- 成本台账：`GET /api/clips/tasks/{id}/cost`（源分钟/LLM成本/渲染秒）、`GET /api/clips/analytics/cost`（聚合）。
- Free/Beta 限额：`ACS_BETA_MAX_TASKS`（默认 0=不限）超限建任务返回 429；单视频时长上限沿用 `ACS_MAX_INPUT_SECONDS`（超限 `INPUT_TOO_LONG`）。
```

- [ ] **Step 3: 全量回归 + smoke**

Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿
Run: `bash scripts/smoke.sh >/tmp/acs_smoke.log 2>&1; echo "smoke_exit=$?"; tail -1 /tmp/acs_smoke.log`
Expected: `smoke_exit=0` 且 `SMOKE PASS ✅`

- [ ] **Step 4: 提交**

```bash
git add web/app.js README.md
git commit -m "feat: 导出 UI + 导出/成本/限额文档

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

- spec §6.8 preview/final 分离 → Task 1；§10 成本 → Task 2；§00/§12 Free/Beta 限额 → Task 2。
- 不破坏 D1–D4：render_asset_preview 签名/行为不变（worker 不受影响）；final 独立 key；默认 mock；smoke 在 Task 3 回归。
- 占位扫描：无 TBD。
- 类型一致：`render_asset_final` 与 `render_asset_preview` 同签名族；asset 字段 `final_path` 已在 schema.sql；事件 `clip_exported` 与 doc06 §6 对齐；成本读 `acs_prompt_runs.cost`/`acs_step_runs.duration_ms` 字段名一致。

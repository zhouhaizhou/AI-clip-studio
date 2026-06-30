# AI Clip Studio · Phase 1 子项 1（异步队列硬化 + SSE 实时进度 + 可靠性指标）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans。Steps 用 `- [ ]` 跟踪。

**Goal:** 让长视频异步处理更可靠、可观察：队列加 attempts 上限 + 死信、worker 步骤心跳续租；审核台用 SSE 看实时进度（离开页面稍后回来）；可靠性指标（渲染失败率/死信数）。对应 spec §15.2(队列 lease/attempts/heartbeat)、§8.3(SSE)、§14(渲染失败率≤5% 可重试)。

**Architecture:** 复用现有 SQLite 队列（CAS/lease）。`reclaim_expired` 按 `max_attempts` 把超次数的 running 任务死信为 `failed`(error_type `LEASE_EXPIRED`)；pipeline 每步边界 `heartbeat` 续租。新增 SSE 端点 `GET /tasks/:id/events`，服务端轮询任务行/步骤变化推 `task.progress` 事件（worker 是独立进程，SSE 端轮询 DB），终态即关闭。新增 `GET /analytics/reliability`。

**Tech Stack:** 既有栈（FastAPI StreamingResponse + sqlite）。

## Global Constraints

- 不破坏 D1–D5：默认 mock、smoke SMOKE PASS、pytest 全绿。
- `ACS_MAX_ATTEMPTS`（默认 3）：lease 过期重入队累计 attempts ≥ 上限 → 死信 `failed`/`LEASE_EXPIRED`，不无限重试。
- SSE 进度映射：probing 10 / extracting_audio 20 / transcribing 35 / analyzing 55 / rendering_preview 80 / ready_for_review 100；终态(succeeded/failed/cancelled)或 ready_for_review 后关闭流。
- SSE 端点必须有硬上限（max 轮询次数）防止测试/连接卡死。
- TDD；提交信息中文 + `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`；pytest 不接 `| tail`。

## 文件结构（增量）

```
app/core/config.py        # 加 max_attempts
app/core/queue.py         # reclaim_expired 死信 + 返回计数
app/worker/pipeline.py    # _step 续租 heartbeat
app/worker/main.py        # reclaim 传 max_attempts
app/api/sse.py            # 新增 SSE 路由（GET /tasks/:id/events）+ 进度映射
app/api/main.py           # 挂 sse 路由
app/api/metrics.py        # GET /analytics/reliability
tests/{test_queue_hardening,test_sse,test_reliability}.py
README.md
```

---

### Task 1: 队列硬化（attempts 死信 + 步骤心跳）

**Files:**
- Modify: `app/core/config.py`, `app/core/queue.py`, `app/worker/pipeline.py`, `app/worker/main.py`
- Test: `tests/test_queue_hardening.py`

**Interfaces:**
- `config.Config.max_attempts: int`（env `ACS_MAX_ATTEMPTS`，默认 3）。
- `queue.reclaim_expired(conn, now=None, max_attempts=3) -> dict`（返回 `{"requeued": n, "deadlettered": m}`；running 且 lease 过期：attempts ≥ max_attempts → `failed`/`LEASE_EXPIRED`，否则回 `queued`）。
- `pipeline._step` 在每步开始调用 `queue.heartbeat(ctx.repo.conn, ctx.task_id, ctx.owner)` 续租。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_queue_hardening.py
import time
from app.core import db, queue
from app.core.repository import Repo


def _setup(tmp_path):
    conn = db.connect(str(tmp_path / "t.db")); db.migrate(conn)
    return conn, Repo(conn)


def test_reclaim_requeues_then_deadletters(tmp_path):
    conn, repo = _setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    # 第1次认领+过期 → 重入队（attempts=1 < 3）
    queue.claim_next(conn, "w1", lease_seconds=0); time.sleep(0.01)
    r1 = queue.reclaim_expired(conn, max_attempts=3)
    assert r1 == {"requeued": 1, "deadlettered": 0}
    assert repo.get_task(tid)["status"] == "queued"
    # 累计到上限 → 死信
    queue.claim_next(conn, "w1", lease_seconds=0); time.sleep(0.01)
    queue.reclaim_expired(conn, max_attempts=3)  # attempts=2
    queue.claim_next(conn, "w1", lease_seconds=0); time.sleep(0.01)
    r3 = queue.reclaim_expired(conn, max_attempts=3)  # attempts=3 >= 3 → 死信
    assert r3 == {"requeued": 0, "deadlettered": 1}
    t = repo.get_task(tid)
    assert t["status"] == "failed" and t["error_type"] == "LEASE_EXPIRED"


def test_heartbeat_extends_lease(tmp_path):
    conn, repo = _setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1", lease_seconds=600)
    assert queue.heartbeat(conn, tid, "w1") is True
    # 非持有者心跳无效
    assert queue.heartbeat(conn, tid, "other") is False
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_queue_hardening.py -q ; echo "exit=$?"`
Expected: FAIL（reclaim_expired 返回 int 而非 dict / 无死信）

- [ ] **Step 3: 实现**

```python
# app/core/config.py — Config 加字段 + load_config 填充
# @dataclass 增加: max_attempts: int
# load_config 增加: max_attempts=int(os.environ.get("ACS_MAX_ATTEMPTS", "3")),
```

```python
# app/core/queue.py — 替换 reclaim_expired
def reclaim_expired(conn, now=None, max_attempts: int = 3) -> dict:
    now = now if now is not None else time.time()
    expired = conn.execute(
        "SELECT id, attempts FROM acs_tasks "
        "WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
        (now,)).fetchall()
    requeued = deadlettered = 0
    for row in expired:
        if row["attempts"] >= max_attempts:
            conn.execute(
                "UPDATE acs_tasks SET status='failed', error_type='LEASE_EXPIRED', "
                "error_message='lease expired, max attempts reached', "
                "lease_owner=NULL, lease_expires_at=NULL, updated_at=? "
                "WHERE id=? AND status='running'", (now, row["id"]))
            deadlettered += 1
        else:
            conn.execute(
                "UPDATE acs_tasks SET status='queued', lease_owner=NULL, "
                "lease_expires_at=NULL, updated_at=? WHERE id=? AND status='running'",
                (now, row["id"]))
            requeued += 1
    conn.commit()
    return {"requeued": requeued, "deadlettered": deadlettered}
```

```python
# app/worker/pipeline.py — _step 开头续租（在取消检测之后、set_phase 之前）
def _step(ctx: Ctx, name: str, phase: str, fn):
    if queue.is_cancelled(ctx.repo.conn, ctx.task_id):
        raise AcsError("TASK_CANCELLED")
    queue.heartbeat(ctx.repo.conn, ctx.task_id, ctx.owner)
    ctx.repo.set_phase(ctx.task_id, phase)
    started = time.time()
    ...
```

```python
# app/worker/main.py — run() 里 reclaim 传 max_attempts
# 把  queue.reclaim_expired(conn)
# 改为 queue.reclaim_expired(conn, max_attempts=config.max_attempts)
```

> `queue.is_cancelled` 已用 phase=='cancel_requested'；heartbeat 仅更新 heartbeat_at/lease 续期，不影响取消检测顺序（取消检测在心跳之前）。

- [ ] **Step 4: 跑测试确认通过 + 回归**

Run: `./.venv/bin/python -m pytest tests/test_queue_hardening.py tests/test_queue.py tests/test_worker.py -q ; echo "exit=$?"`
Expected: PASS（注意 `test_queue.py::test_reclaim_expired` 旧断言 `== 1` 需同步改为 `["requeued"] == 1`——见下方修订）

> **修订既有测试**：`tests/test_queue.py::test_reclaim_expired` 把 `assert queue.reclaim_expired(conn) == 1` 改为
> `assert queue.reclaim_expired(conn)["requeued"] == 1`（reclaim 返回值由 int 改 dict，需同步）。

- [ ] **Step 5: 提交**

```bash
git add app/core/config.py app/core/queue.py app/worker/pipeline.py app/worker/main.py \
        tests/test_queue_hardening.py tests/test_queue.py
git commit -m "feat: 队列硬化（attempts 死信 + 步骤心跳续租）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: SSE 实时进度端点

**Files:**
- Create: `app/api/sse.py`
- Modify: `app/api/main.py`
- Test: `tests/test_sse.py`

**Interfaces:**
- `sse.PROGRESS: dict[phase -> int]`；`sse.progress_for(task: dict) -> int`。
- `GET /api/clips/tasks/{id}/events`（`text/event-stream`）：每次循环读任务行，状态/phase 变化时推一条 `data: {json}\n\n`（含 `type,status,phase,progress,message`），终态或 `ready_for_review` 后推最后一条并结束；最多 `max_ticks`（默认 600）次轮询，每次 sleep 0.3s（终态立即结束、不 sleep）。
- `main.create_app` 挂 `sse.router`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_sse.py
import json
import pytest
from fastapi.testclient import TestClient
from app.core import ffmpeg
from app.api import sse

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")


def test_progress_map():
    assert sse.progress_for({"phase": "ready_for_review", "status": "succeeded"}) == 100
    assert sse.progress_for({"phase": "transcribing", "status": "running"}) == 35
    assert sse.progress_for({"phase": None, "status": "queued"}) == 0


def test_sse_emits_for_terminal_task(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    from app.worker import main as worker_main
    cfg = load_config(); conn = db.connect(cfg.db_path); db.migrate(conn); repo = Repo(conn)
    src = ffmpeg.make_synth_sample(str(tmp_path / "storage/in.mp4"), seconds=10)
    tid = repo.create_task(source_path=src, clip_count=1, target_durations=(5,))
    worker_main.process_one(conn, cfg, owner="w1")  # → succeeded/ready_for_review
    from app.api.main import create_app
    c = TestClient(create_app())
    body = c.get(f"/api/clips/tasks/{tid}/events").text
    events = [json.loads(l[5:]) for l in body.splitlines() if l.startswith("data:")]
    assert events and events[-1]["status"] == "succeeded"
    assert events[-1]["progress"] == 100
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_sse.py -q ; echo "exit=$?"`
Expected: FAIL（无 sse 模块/路由）

- [ ] **Step 3: 实现**

```python
# app/api/sse.py
import json
import time
from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from app.core import db
from app.core.config import load_config

router = APIRouter(prefix="/api/clips")

PROGRESS = {
    "queued": 0, "probing": 10, "extracting_audio": 20, "transcribing": 35,
    "analyzing": 55, "rendering_preview": 80, "ready_for_review": 100, "exporting": 90,
}
TERMINAL = ("succeeded", "failed", "cancelled")


def progress_for(task: dict) -> int:
    if task.get("status") in TERMINAL:
        return 100 if task["status"] == "succeeded" else PROGRESS.get(task.get("phase") or "queued", 0)
    return PROGRESS.get(task.get("phase") or "queued", 0)


def _snapshot(conn, task_id):
    r = conn.execute("SELECT status, phase, error_type, error_message FROM acs_tasks WHERE id=?",
                     (task_id,)).fetchone()
    return dict(r) if r else None


@router.get("/tasks/{task_id}/events")
def task_events(task_id: str, max_ticks: int = 600):
    cfg = load_config()

    def gen():
        conn = db.connect(cfg.db_path)
        last = None
        try:
            for _ in range(max_ticks):
                snap = _snapshot(conn, task_id)
                if snap is None:
                    yield "data: " + json.dumps({"type": "task.not_found"}) + "\n\n"
                    return
                key = (snap["status"], snap["phase"])
                if key != last:
                    last = key
                    payload = {"type": "task.progress", "status": snap["status"],
                               "phase": snap["phase"], "progress": progress_for(snap),
                               "message": snap.get("error_message") or snap["phase"] or snap["status"]}
                    yield "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
                if snap["status"] in TERMINAL or snap["phase"] == "ready_for_review":
                    return
                time.sleep(0.3)
        finally:
            conn.close()

    return StreamingResponse(gen(), media_type="text/event-stream")
```

```python
# app/api/main.py — create_app 内挂 sse 路由（与其他 include_router 一起）
# 在 from app.api import tasks, uploads, review, metrics 后追加：
    from app.api import sse
    app.include_router(sse.router)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `./.venv/bin/python -m pytest tests/test_sse.py -q ; echo "exit=$?"`
Expected: PASS（2 passed）

- [ ] **Step 5: 提交**

```bash
git add app/api/sse.py app/api/main.py tests/test_sse.py
git commit -m "feat: SSE 任务实时进度端点（轮询 DB 推进度，终态关闭）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: 可靠性指标 + 审核台进度条 + README + smoke

**Files:**
- Modify: `app/api/metrics.py`, `web/app.js`, `README.md`
- Test: `tests/test_reliability.py`

**Interfaces:**
- `GET /api/clips/analytics/reliability` → `{totalAssets, renderFailedAssets, renderFailureRate, deadLetteredTasks}`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_reliability.py
from fastapi.testclient import TestClient


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path / "acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path / "storage"))
    from app.api.main import create_app
    return TestClient(create_app())


def test_reliability_counts(tmp_path, monkeypatch):
    c = _client(tmp_path, monkeypatch)
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    repo = Repo(db.connect(load_config().db_path))
    tid = repo.create_task(source_path="x.mp4")
    sid = repo.conn.execute("SELECT 1").fetchone() and "seg"
    a1 = repo.create_asset(tid, "seg", 30, "9:16", "zh-CN")
    a2 = repo.create_asset(tid, "seg", 30, "9:16", "zh-CN")
    repo.update_asset(a1, status="preview_ready")
    repo.update_asset(a2, status="render_failed")
    rel = c.get("/api/clips/analytics/reliability").json()
    assert rel["totalAssets"] == 2 and rel["renderFailedAssets"] == 1
    assert abs(rel["renderFailureRate"] - 0.5) < 1e-6
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_reliability.py -q ; echo "exit=$?"`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/api/metrics.py — 追加
@router.get("/analytics/reliability")
def analytics_reliability():
    cfg = load_config()
    repo = Repo(db.connect(cfg.db_path))
    total = repo.conn.execute("SELECT COUNT(*) c FROM acs_assets").fetchone()["c"]
    failed = repo.conn.execute(
        "SELECT COUNT(*) c FROM acs_assets WHERE status='render_failed'").fetchone()["c"]
    dead = repo.conn.execute(
        "SELECT COUNT(*) c FROM acs_tasks WHERE error_type='LEASE_EXPIRED'").fetchone()["c"]
    rate = (failed / total) if total else 0.0
    return {"totalAssets": total, "renderFailedAssets": failed,
            "renderFailureRate": rate, "deadLetteredTasks": dead}
```

```javascript
// web/app.js — openTask 顶部展示进度条（用 SSE）。在 box.innerHTML="<h2>高光候选</h2>" 之后追加：
    try {
      const es = new EventSource(`${API}/tasks/${id}/events`);
      const bar = document.createElement("div"); bar.className = "progress"; bar.textContent = "进度…";
      box.appendChild(bar);
      es.onmessage = (e) => {
        const d = JSON.parse(e.data);
        bar.textContent = `进度 ${d.progress}% · ${d.status}${d.phase ? " / " + d.phase : ""}`;
        if (d.status !== "running" || d.phase === "ready_for_review") es.close();
      };
      es.onerror = () => es.close();
    } catch (e) {}
```

```markdown
<!-- README 追加 -->
## 异步可靠性 / 实时进度

- 队列硬化：lease 过期重入队，累计 `ACS_MAX_ATTEMPTS`(默认3) 次仍失败 → 死信 `failed`/`LEASE_EXPIRED`；worker 每步心跳续租。
- 实时进度（SSE）：`GET /api/clips/tasks/{id}/events`（`text/event-stream`），推 `{status,phase,progress}`，终态关闭；审核台顶部进度条用 `EventSource` 订阅。
- 可靠性指标：`GET /api/clips/analytics/reliability`（渲染失败率、死信任务数）。
```

- [ ] **Step 4: 跑测试通过 + 全量回归 + smoke**

Run: `./.venv/bin/python -m pytest tests/test_reliability.py -q ; echo "exit=$?"`
Expected: PASS
Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿
Run: `bash scripts/smoke.sh >/tmp/acs_smoke.log 2>&1; echo "smoke_exit=$?"; tail -1 /tmp/acs_smoke.log`
Expected: `smoke_exit=0` 且 `SMOKE PASS ✅`

- [ ] **Step 5: 提交**

```bash
git add app/api/metrics.py web/app.js README.md tests/test_reliability.py
git commit -m "feat: 可靠性指标 + 审核台 SSE 进度条 + 文档

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

- spec §15.2 队列 lease/attempts/heartbeat → Task 1；§8.3 SSE → Task 2；§14 渲染失败率可观测 → Task 3。
- 不破坏 D1–D5：reclaim_expired 返回值变 dict → 同步修订 test_queue.py 唯一受影响断言；SSE/可靠性为新增端点；默认 mock；smoke 在 Task 3 回归。
- 占位扫描：无 TBD。
- 类型一致：`reclaim_expired(... max_attempts) -> dict{requeued,deadlettered}` 在 worker 调用处同步；`heartbeat(conn, task_id, owner)` 签名不变；SSE 进度映射 phase 名与 doc06 §2/队列 phase 一致。
- 仍属 Phase 1 子项 1；§15.3+ (storage adapter/对象存储/PG/Redis/账号/团队) 留后续子项，多数 gated on 真实基础设施。

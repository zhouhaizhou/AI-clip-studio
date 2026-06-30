# AI Clip Studio · Deliverable 1（薄垂直切片）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 `ai-clip-studio/` 从零搭起 AI Clip Studio 的 Phase 0 端到端薄垂直切片：建任务 → mock ASR/高光/打包 → 真实 ffmpeg 切片+9:16 低清预览 → 质检 → 审核台保留/删除 → 行为埋点，smoke 全绿。

**Architecture:** 单语言 Python。FastAPI 提供薄 API 并静态托管零依赖审核台；独立 Python worker 进程轮询 SQLite 队列（CAS/lease 认领）执行 pipeline；产物落本地 `storage/`，经 StorageAdapter 生成 key。ASR/高光/打包走 mock provider（统一 adapter 接口，真实实现后续接入），ffmpeg 切片/转 9:16 真实执行。

**Tech Stack:** Python ≥3.9、FastAPI、uvicorn、pydantic v2、stdlib sqlite3、FFmpeg/ffprobe（系统依赖）、pytest、httpx（测试）。

## Global Constraints

- 代码内部前缀 `acs`，产品名 AI Clip Studio。Python 包根目录 `app/`。
- API 路由前缀 `/api/clips`；健康检查 `GET /health`。
- DB 路径默认 `data/acs.db`，storage 默认 `storage/`，均可由环境变量 `ACS_DB_PATH` / `ACS_STORAGE_DIR` 覆盖；API 与 worker 必须指向同一套。
- Task 终态机：`queued → running → succeeded|failed|cancelled`；`phase` 仅驱动展示，取值 `probing|extracting_audio|transcribing|analyzing|rendering_preview|ready_for_review|exporting`。
- Clip/asset 状态：`candidate|kept|rejected|edited|preview_rendering|preview_ready|exporting|exported|render_failed`。
- 所有 artifact 输出强制 pydantic schema 校验；高光 schema 不通过抛 `LLM_SCHEMA_INVALID`。
- 错误码集中在 `app/core/errors.py`：`INPUT_NOT_FOUND, INPUT_UNSUPPORTED_FORMAT, INPUT_TOO_LONG, MEDIA_NO_AUDIO, FFPROBE_FAILED, AUDIO_EXTRACT_FAILED, ASR_FAILED, LLM_SCHEMA_INVALID, HIGHLIGHT_EMPTY, CROP_FAILED, RENDER_FAILED, STORAGE_WRITE_FAILED, TASK_CANCELLED`。
- 预览分辨率 540x960（9:16）；time 单位毫秒（`*_ms`）。
- 业务层禁止拼绝对路径，一律经 `LocalStorage` 取 key/路径。
- 默认 provider 全部为 mock（`ACS_ASR_PROVIDER=mock` 等）。
- TDD：每个任务先写失败测试，再实现，跑绿，提交。提交信息用中文短句，结尾附 `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`。

## 文件结构（Deliverable 1）

```
ai-clip-studio/
  pyproject.toml
  app/__init__.py
  app/core/{__init__,ids,errors,config,db,storage,schemas,repository,queue,ffmpeg,subtitles}.py
  app/worker/{__init__,main,pipeline}.py
  app/worker/steps/__init__.py            # 步骤函数集中此文件（小步骤）
  app/worker/providers/{__init__,base,asr,highlight,packaging,crop}.py
  app/api/{__init__,main,tasks,uploads,review,metrics}.py
  db/schema.sql
  web/{index.html,app.js,styles.css}
  scripts/{check-env.sh,dev.sh,worker-once.sh,smoke.sh}
  tests/{conftest,test_ids,test_errors,test_db,test_storage,test_schemas,test_repository,test_queue,test_ffmpeg,test_providers,test_subtitles,test_pipeline,test_worker,test_api_tasks,test_api_review}.py
```

---

### Task 1: 项目脚手架 + ids + errors

**Files:**
- Create: `pyproject.toml`, `app/__init__.py`, `app/core/__init__.py`, `app/worker/__init__.py`, `app/worker/steps/__init__.py`, `app/worker/providers/__init__.py`, `app/api/__init__.py`
- Create: `app/core/ids.py`, `app/core/errors.py`
- Test: `tests/test_ids.py`, `tests/test_errors.py`, `tests/conftest.py`

**Interfaces:**
- Produces: `app.core.ids.new_id(prefix: str) -> str`、`new_task_id()/new_segment_id()/new_asset_id() -> str`；`app.core.errors.AcsError(code: str, message: str = "")`（属性 `.code`、`.message`、`.user_message`）、`app.core.errors.USER_MESSAGES: dict[str,str]`、`app.core.errors.user_message(code) -> str`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_ids.py
from app.core import ids

def test_new_id_has_prefix_and_is_unique():
    a = ids.new_id("task")
    b = ids.new_id("task")
    assert a.startswith("task_") and len(a) > 5
    assert a != b

def test_typed_id_helpers():
    assert ids.new_task_id().startswith("task_")
    assert ids.new_segment_id().startswith("seg_")
    assert ids.new_asset_id().startswith("asset_")
```

```python
# tests/test_errors.py
import pytest
from app.core.errors import AcsError, user_message, USER_MESSAGES

def test_acserror_carries_user_message():
    err = AcsError("MEDIA_NO_AUDIO")
    assert err.code == "MEDIA_NO_AUDIO"
    assert "音轨" in err.user_message

def test_user_message_known_and_unknown():
    assert user_message("ASR_FAILED")
    assert user_message("NOPE_UNKNOWN") == "处理失败，请重试。"

def test_all_codes_have_messages():
    for code in ["INPUT_NOT_FOUND","INPUT_UNSUPPORTED_FORMAT","INPUT_TOO_LONG",
                 "MEDIA_NO_AUDIO","FFPROBE_FAILED","AUDIO_EXTRACT_FAILED","ASR_FAILED",
                 "LLM_SCHEMA_INVALID","HIGHLIGHT_EMPTY","CROP_FAILED","RENDER_FAILED",
                 "STORAGE_WRITE_FAILED","TASK_CANCELLED"]:
        assert code in USER_MESSAGES
```

```python
# tests/conftest.py
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_ids.py tests/test_errors.py -q`
Expected: FAIL（ModuleNotFoundError: app.core.ids）

- [ ] **Step 3: 写脚手架与实现**

```toml
# pyproject.toml
[project]
name = "ai-clip-studio"
version = "0.0.1"
description = "AI Clip Studio — 中文知识口播/访谈长视频拆条"
requires-python = ">=3.9"
dependencies = [
  "fastapi>=0.110",
  "uvicorn[standard]>=0.29",
  "pydantic>=2.6",
  "python-multipart>=0.0.9",
]

[project.optional-dependencies]
dev = ["pytest>=8.0", "httpx>=0.27"]

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
```

```python
# app/__init__.py, app/core/__init__.py, app/worker/__init__.py,
# app/worker/steps/__init__.py, app/worker/providers/__init__.py, app/api/__init__.py
# 全部为空文件
```

```python
# app/core/ids.py
import secrets

def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"

def new_task_id() -> str:
    return new_id("task")

def new_segment_id() -> str:
    return new_id("seg")

def new_asset_id() -> str:
    return new_id("asset")
```

```python
# app/core/errors.py
USER_MESSAGES = {
    "INPUT_NOT_FOUND": "源视频不存在或无法访问，请重新上传。",
    "INPUT_UNSUPPORTED_FORMAT": "当前视频格式暂不支持，请上传 MP4 或 MOV。",
    "INPUT_TOO_LONG": "当前视频超过本阶段处理时长限制，请裁短后上传。",
    "MEDIA_NO_AUDIO": "没有检测到音轨，无法生成字幕和高光，请换文件。",
    "FFPROBE_FAILED": "视频探测失败，可重试或更换文件。",
    "AUDIO_EXTRACT_FAILED": "音频提取失败，可以重试。",
    "ASR_FAILED": "转写失败，可以重试一次。",
    "LLM_SCHEMA_INVALID": "高光分析结果异常，系统会自动重试。",
    "HIGHLIGHT_EMPTY": "没有找到足够适合短视频的片段，请调整内容类型或换视频。",
    "CROP_FAILED": "裁切分析失败，已回退居中裁切。",
    "RENDER_FAILED": "视频渲染失败，可以重新生成。",
    "STORAGE_WRITE_FAILED": "产物写入失败，可以重试。",
    "TASK_CANCELLED": "任务已取消。",
}

def user_message(code: str) -> str:
    return USER_MESSAGES.get(code, "处理失败，请重试。")

class AcsError(Exception):
    def __init__(self, code: str, message: str = ""):
        self.code = code
        self.message = message or code
        self.user_message = user_message(code)
        super().__init__(f"{code}: {self.message}")
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_ids.py tests/test_errors.py -q`
Expected: PASS（5 passed）

- [ ] **Step 5: 提交**

```bash
git add pyproject.toml app tests/conftest.py tests/test_ids.py tests/test_errors.py
git commit -m "feat: 项目脚手架 + ids + 错误码

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: 配置 + DB schema + 连接迁移

**Files:**
- Create: `app/core/config.py`, `db/schema.sql`, `app/core/db.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: 无。
- Produces: `app.core.config.Config`（dataclass，字段 `db_path,str storage_dir,str asr_provider,str highlight_provider,str packaging_provider,str max_input_seconds:int max_input_bytes:int allowed_exts:tuple`）+ `app.core.config.load_config() -> Config`；`app.core.db.connect(db_path: str) -> sqlite3.Connection`、`app.core.db.migrate(conn) -> None`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_db.py
import os
from app.core import db, config

def test_load_config_defaults(monkeypatch, tmp_path):
    monkeypatch.delenv("ACS_ASR_PROVIDER", raising=False)
    cfg = config.load_config()
    assert cfg.asr_provider == "mock"
    assert cfg.allowed_exts == (".mp4", ".mov")

def test_migrate_creates_tables(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn)
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    names = {r["name"] for r in rows}
    for t in ["acs_tasks","acs_segments","acs_assets","acs_prompt_runs",
              "acs_step_runs","acs_asset_metrics","acs_audit_logs"]:
        assert t in names

def test_migrate_is_idempotent(tmp_path):
    conn = db.connect(str(tmp_path / "t.db"))
    db.migrate(conn); db.migrate(conn)  # 不应报错
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_db.py -q`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

```python
# app/core/config.py
import os
from dataclasses import dataclass

@dataclass
class Config:
    db_path: str
    storage_dir: str
    asr_provider: str
    highlight_provider: str
    packaging_provider: str
    max_input_seconds: int
    max_input_bytes: int
    allowed_exts: tuple

def load_config() -> Config:
    return Config(
        db_path=os.environ.get("ACS_DB_PATH", "data/acs.db"),
        storage_dir=os.environ.get("ACS_STORAGE_DIR", "storage"),
        asr_provider=os.environ.get("ACS_ASR_PROVIDER", "mock"),
        highlight_provider=os.environ.get("ACS_HIGHLIGHT_PROVIDER", "mock"),
        packaging_provider=os.environ.get("ACS_PACKAGING_PROVIDER", "mock"),
        max_input_seconds=int(os.environ.get("ACS_MAX_INPUT_SECONDS", "7200")),
        max_input_bytes=int(os.environ.get("ACS_MAX_INPUT_BYTES", str(2 * 1024**3))),
        allowed_exts=(".mp4", ".mov"),
    )
```

```sql
-- db/schema.sql
CREATE TABLE IF NOT EXISTS acs_tasks (
  id TEXT PRIMARY KEY,
  status TEXT NOT NULL DEFAULT 'queued',
  phase TEXT,
  source_path TEXT,
  title TEXT,
  category TEXT,
  target_durations_json TEXT NOT NULL DEFAULT '[30]',
  target_aspects_json TEXT NOT NULL DEFAULT '["9:16"]',
  target_languages_json TEXT NOT NULL DEFAULT '["zh-CN"]',
  clip_count INTEGER NOT NULL DEFAULT 8,
  growth_template TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  lease_owner TEXT,
  lease_expires_at REAL,
  heartbeat_at REAL,
  error_type TEXT,
  error_message TEXT,
  cost_json TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_segments (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  start_ms INTEGER NOT NULL,
  end_ms INTEGER NOT NULL,
  title TEXT,
  hook TEXT,
  transcript_text TEXT,
  score REAL,
  reason TEXT,
  type TEXT,
  tags_json TEXT,
  risks_json TEXT,
  status TEXT NOT NULL DEFAULT 'candidate',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_assets (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  segment_id TEXT NOT NULL,
  duration INTEGER NOT NULL,
  aspect TEXT NOT NULL,
  language TEXT NOT NULL,
  variant INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'candidate',
  preview_path TEXT,
  final_path TEXT,
  cover_path TEXT,
  subtitle_path TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_prompt_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  step TEXT NOT NULL,
  provider TEXT, model TEXT, prompt_version TEXT,
  input_hash TEXT, input_tokens INTEGER, output_tokens INTEGER, cost REAL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_step_runs (
  id TEXT PRIMARY KEY,
  task_id TEXT NOT NULL,
  step TEXT NOT NULL,
  status TEXT NOT NULL,
  started_at REAL, finished_at REAL, duration_ms INTEGER,
  error_type TEXT, error_message TEXT,
  artifacts_json TEXT, metrics_json TEXT
);
CREATE TABLE IF NOT EXISTS acs_asset_metrics (
  id TEXT PRIMARY KEY,
  task_id TEXT, segment_id TEXT, asset_id TEXT,
  event TEXT NOT NULL, payload_json TEXT,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS acs_audit_logs (
  id TEXT PRIMARY KEY,
  task_id TEXT, action TEXT NOT NULL, payload_json TEXT,
  created_at REAL NOT NULL
);
```

```python
# app/core/db.py
import os
import sqlite3

SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "db", "schema.sql")

def connect(db_path: str) -> sqlite3.Connection:
    parent = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def migrate(conn: sqlite3.Connection) -> None:
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.commit()
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_db.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/config.py app/core/db.py db/schema.sql tests/test_db.py
git commit -m "feat: 配置 + SQLite schema 与迁移

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: StorageAdapter（本地）

**Files:**
- Create: `app/core/storage.py`
- Test: `tests/test_storage.py`

**Interfaces:**
- Consumes: 无。
- Produces: `app.core.storage.LocalStorage(root: str)`，方法：
  - `task_dir(task_id) -> str`
  - `key(task_id, *parts) -> str`（返回相对 key，如 `tasks/<id>/artifacts/transcript.json`）
  - `path(key) -> str`（key → 绝对路径，自动建父目录）
  - `write_text(key, text) -> str` / `read_text(key) -> str`
  - `write_json(key, obj) -> str` / `read_json(key) -> object`
  - `public_url(key) -> str`（返回 `/files/<key>`）
  - `exists(key) -> bool`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_storage.py
from app.core.storage import LocalStorage

def test_key_and_path(tmp_path):
    s = LocalStorage(str(tmp_path))
    k = s.key("task_1", "artifacts", "transcript.json")
    assert k == "tasks/task_1/artifacts/transcript.json"
    p = s.path(k)
    assert p.startswith(str(tmp_path))

def test_write_read_json_roundtrip(tmp_path):
    s = LocalStorage(str(tmp_path))
    k = s.key("task_1", "artifacts", "x.json")
    s.write_json(k, {"a": 1})
    assert s.read_json(k) == {"a": 1}
    assert s.exists(k)

def test_public_url(tmp_path):
    s = LocalStorage(str(tmp_path))
    assert s.public_url("tasks/task_1/proxy/preview.mp4") == "/files/tasks/task_1/proxy/preview.mp4"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_storage.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/storage.py
import json
import os

class LocalStorage:
    def __init__(self, root: str):
        self.root = os.path.abspath(root)

    def task_dir(self, task_id: str) -> str:
        return self.key("tasks", task_id) if False else f"tasks/{task_id}"

    def key(self, *parts: str) -> str:
        return "/".join(p.strip("/") for p in parts)

    def path(self, key: str) -> str:
        p = os.path.join(self.root, key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p

    def write_text(self, key: str, text: str) -> str:
        p = self.path(key)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        return key

    def read_text(self, key: str) -> str:
        with open(self.path(key), "r", encoding="utf-8") as f:
            return f.read()

    def write_json(self, key: str, obj) -> str:
        return self.write_text(key, json.dumps(obj, ensure_ascii=False, indent=2))

    def read_json(self, key: str):
        return json.loads(self.read_text(key))

    def public_url(self, key: str) -> str:
        return "/files/" + key.strip("/")

    def exists(self, key: str) -> bool:
        return os.path.exists(os.path.join(self.root, key))
```

> 注：`task_dir` 直接返回 `tasks/{id}`，便于 `key(task_dir(id), "artifacts", "x.json")` 组合。

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_storage.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/storage.py tests/test_storage.py
git commit -m "feat: 本地 StorageAdapter 与 key 生成

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: Artifact schemas（pydantic）

**Files:**
- Create: `app/core/schemas.py`
- Test: `tests/test_schemas.py`

**Interfaces:**
- Consumes: `app.core.errors.AcsError`。
- Produces: pydantic 模型 `TranscriptWord, TranscriptSegment, Transcript, TopicSegment, HighlightCandidate, ProbeResult, QualityIssue, QualityReport`；函数 `validate_highlights(items: list) -> list[HighlightCandidate]`（失败抛 `AcsError("LLM_SCHEMA_INVALID")`）。
  - `Transcript` 字段：`language:str provider:str model:Optional[str] segments:list[TranscriptSegment] words:Optional[list[TranscriptWord]] confidence:Optional[float]`
  - `TranscriptSegment`：`id:str text:str start_ms:int end_ms:int speaker:Optional[str] words:Optional[list[TranscriptWord]]`
  - `TranscriptWord`：`text:str start_ms:int end_ms:int confidence:Optional[float]`
  - `TopicSegment`：`id:str start_ms:int end_ms:int text:str summary:str keywords:list[str]`
  - `HighlightCandidate`：`start_ms:int end_ms:int title:str hook:str transcript_text:str score:float reason:str type:str tags:list[str] risks:list[str]=[]`
  - `ProbeResult`：`duration_ms:int width:int height:int fps:float codec:str has_audio:bool source_hash:str`
  - `QualityIssue`：`level:str(error|warn) code:str message:str asset_id:Optional[str]`；`QualityReport`：`issues:list[QualityIssue] ok:bool`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_schemas.py
import pytest
from app.core import schemas
from app.core.errors import AcsError

def test_highlight_valid():
    items = [{"start_ms":1000,"end_ms":31000,"title":"标题","hook":"钩子",
              "transcript_text":"...","score":80.0,"reason":"理由","type":"knowledge",
              "tags":["观点"]}]
    out = schemas.validate_highlights(items)
    assert out[0].score == 80.0 and out[0].risks == []

def test_highlight_invalid_raises():
    with pytest.raises(AcsError) as e:
        schemas.validate_highlights([{"start_ms":1,"title":"x"}])  # 缺字段
    assert e.value.code == "LLM_SCHEMA_INVALID"

def test_transcript_model():
    t = schemas.Transcript(language="zh-CN", provider="mock",
        segments=[{"id":"s1","text":"你好","start_ms":0,"end_ms":1000}])
    assert t.segments[0].text == "你好"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_schemas.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/schemas.py
from typing import List, Optional
from pydantic import BaseModel, ValidationError
from app.core.errors import AcsError

class TranscriptWord(BaseModel):
    text: str
    start_ms: int
    end_ms: int
    confidence: Optional[float] = None

class TranscriptSegment(BaseModel):
    id: str
    text: str
    start_ms: int
    end_ms: int
    speaker: Optional[str] = None
    words: Optional[List[TranscriptWord]] = None

class Transcript(BaseModel):
    language: str
    provider: str
    model: Optional[str] = None
    segments: List[TranscriptSegment]
    words: Optional[List[TranscriptWord]] = None
    confidence: Optional[float] = None

class TopicSegment(BaseModel):
    id: str
    start_ms: int
    end_ms: int
    text: str
    summary: str
    keywords: List[str] = []

class HighlightCandidate(BaseModel):
    start_ms: int
    end_ms: int
    title: str
    hook: str
    transcript_text: str
    score: float
    reason: str
    type: str
    tags: List[str] = []
    risks: List[str] = []

class ProbeResult(BaseModel):
    duration_ms: int
    width: int
    height: int
    fps: float
    codec: str
    has_audio: bool
    source_hash: str

class QualityIssue(BaseModel):
    level: str
    code: str
    message: str
    asset_id: Optional[str] = None

class QualityReport(BaseModel):
    issues: List[QualityIssue] = []
    ok: bool = True

def validate_highlights(items: list) -> List[HighlightCandidate]:
    try:
        return [HighlightCandidate.model_validate(it) for it in items]
    except ValidationError as e:
        raise AcsError("LLM_SCHEMA_INVALID", str(e))
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_schemas.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/schemas.py tests/test_schemas.py
git commit -m "feat: artifact pydantic schema 与高光校验

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 5: Repository（数据访问）

**Files:**
- Create: `app/core/repository.py`
- Test: `tests/test_repository.py`

**Interfaces:**
- Consumes: `app.core.ids`、sqlite3 连接。
- Produces: `app.core.repository.Repo(conn)`，方法：
  - `create_task(source_path, title=None, category=None, clip_count=8, target_durations=(30,), target_aspects=("9:16",), target_languages=("zh-CN",), growth_template=None) -> str`（写入 status='queued'，返回 task_id）
  - `get_task(task_id) -> Optional[dict]`、`list_tasks() -> list[dict]`
  - `set_phase(task_id, phase)`、`set_task_status(task_id, status, error_type=None, error_message=None)`、`set_cost(task_id, cost_json)`
  - `create_segment(task_id, hc: HighlightCandidate) -> str`、`list_segments(task_id) -> list[dict]`、`get_segment(seg_id)`、`set_segment_status(seg_id, status)`、`update_segment_fields(seg_id, **fields)`
  - `create_asset(task_id, segment_id, duration, aspect, language, variant=0) -> str`、`list_assets(task_id)`、`get_asset(asset_id)`、`update_asset(asset_id, **fields)`
  - `record_step_run(task_id, step, status, started_at, finished_at, error_type=None, error_message=None, artifacts=None, metrics=None)`
  - `record_prompt_run(task_id, step, provider, model, prompt_version, input_hash, input_tokens, output_tokens, cost)`
  - `record_event(event, task_id=None, segment_id=None, asset_id=None, payload=None)`
  - `record_audit(action, task_id=None, payload=None)`
  - 所有 dict 返回行用 `dict(row)`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_repository.py
import time
from app.core import db
from app.core.repository import Repo
from app.core.schemas import HighlightCandidate

def make_repo(tmp_path):
    conn = db.connect(str(tmp_path / "t.db")); db.migrate(conn)
    return Repo(conn)

def test_create_and_get_task(tmp_path):
    repo = make_repo(tmp_path)
    tid = repo.create_task(source_path="storage/x.mp4", title="演示")
    t = repo.get_task(tid)
    assert t["status"] == "queued" and t["title"] == "演示"
    assert tid in [x["id"] for x in repo.list_tasks()]

def test_segment_and_asset(tmp_path):
    repo = make_repo(tmp_path)
    tid = repo.create_task(source_path="storage/x.mp4")
    hc = HighlightCandidate(start_ms=0,end_ms=30000,title="t",hook="h",
        transcript_text="...",score=70,reason="r",type="knowledge",tags=["a"])
    sid = repo.create_segment(tid, hc)
    assert repo.list_segments(tid)[0]["title"] == "t"
    aid = repo.create_asset(tid, sid, 30, "9:16", "zh-CN")
    repo.update_asset(aid, status="preview_ready", preview_path="tasks/x/clips/a.mp4")
    assert repo.get_asset(aid)["status"] == "preview_ready"

def test_event_and_audit(tmp_path):
    repo = make_repo(tmp_path)
    tid = repo.create_task(source_path="storage/x.mp4")
    repo.record_event("clip_kept", task_id=tid, payload={"k": 1})
    repo.record_audit("approve", task_id=tid, payload={})
    n = repo.conn.execute("SELECT COUNT(*) c FROM acs_asset_metrics").fetchone()["c"]
    assert n == 1
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_repository.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/repository.py
import json
import time
from typing import Optional
from app.core import ids
from app.core.schemas import HighlightCandidate

def _now() -> float:
    return time.time()

class Repo:
    def __init__(self, conn):
        self.conn = conn

    # ---- tasks ----
    def create_task(self, source_path, title=None, category=None, clip_count=8,
                    target_durations=(30,), target_aspects=("9:16",),
                    target_languages=("zh-CN",), growth_template=None) -> str:
        tid = ids.new_task_id(); now = _now()
        self.conn.execute(
            """INSERT INTO acs_tasks
               (id,status,phase,source_path,title,category,target_durations_json,
                target_aspects_json,target_languages_json,clip_count,growth_template,
                created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (tid, "queued", "queued", source_path, title, category,
             json.dumps(list(target_durations)), json.dumps(list(target_aspects)),
             json.dumps(list(target_languages)), clip_count, growth_template, now, now))
        self.conn.commit()
        return tid

    def get_task(self, task_id) -> Optional[dict]:
        r = self.conn.execute("SELECT * FROM acs_tasks WHERE id=?", (task_id,)).fetchone()
        return dict(r) if r else None

    def list_tasks(self):
        rows = self.conn.execute("SELECT * FROM acs_tasks ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def set_phase(self, task_id, phase):
        self.conn.execute("UPDATE acs_tasks SET phase=?, updated_at=? WHERE id=?",
                          (phase, _now(), task_id)); self.conn.commit()

    def set_task_status(self, task_id, status, error_type=None, error_message=None):
        self.conn.execute(
            "UPDATE acs_tasks SET status=?, error_type=?, error_message=?, updated_at=? WHERE id=?",
            (status, error_type, error_message, _now(), task_id)); self.conn.commit()

    def set_cost(self, task_id, cost_json):
        self.conn.execute("UPDATE acs_tasks SET cost_json=?, updated_at=? WHERE id=?",
                          (json.dumps(cost_json), _now(), task_id)); self.conn.commit()

    # ---- segments ----
    def create_segment(self, task_id, hc: HighlightCandidate) -> str:
        sid = ids.new_segment_id(); now = _now()
        self.conn.execute(
            """INSERT INTO acs_segments
               (id,task_id,start_ms,end_ms,title,hook,transcript_text,score,reason,type,
                tags_json,risks_json,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sid, task_id, hc.start_ms, hc.end_ms, hc.title, hc.hook, hc.transcript_text,
             hc.score, hc.reason, hc.type, json.dumps(hc.tags, ensure_ascii=False),
             json.dumps(hc.risks, ensure_ascii=False), "candidate", now, now))
        self.conn.commit()
        return sid

    def list_segments(self, task_id):
        rows = self.conn.execute(
            "SELECT * FROM acs_segments WHERE task_id=? ORDER BY score DESC", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_segment(self, seg_id):
        r = self.conn.execute("SELECT * FROM acs_segments WHERE id=?", (seg_id,)).fetchone()
        return dict(r) if r else None

    def set_segment_status(self, seg_id, status):
        self.conn.execute("UPDATE acs_segments SET status=?, updated_at=? WHERE id=?",
                          (status, _now(), seg_id)); self.conn.commit()

    def update_segment_fields(self, seg_id, **fields):
        if not fields: return
        cols = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE acs_segments SET {cols}, updated_at=? WHERE id=?",
                          (*fields.values(), _now(), seg_id)); self.conn.commit()

    # ---- assets ----
    def create_asset(self, task_id, segment_id, duration, aspect, language, variant=0) -> str:
        aid = ids.new_asset_id(); now = _now()
        self.conn.execute(
            """INSERT INTO acs_assets
               (id,task_id,segment_id,duration,aspect,language,variant,status,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (aid, task_id, segment_id, duration, aspect, language, variant, "candidate", now, now))
        self.conn.commit()
        return aid

    def list_assets(self, task_id):
        rows = self.conn.execute(
            "SELECT * FROM acs_assets WHERE task_id=? ORDER BY created_at", (task_id,)).fetchall()
        return [dict(r) for r in rows]

    def get_asset(self, asset_id):
        r = self.conn.execute("SELECT * FROM acs_assets WHERE id=?", (asset_id,)).fetchone()
        return dict(r) if r else None

    def update_asset(self, asset_id, **fields):
        if not fields: return
        cols = ", ".join(f"{k}=?" for k in fields)
        self.conn.execute(f"UPDATE acs_assets SET {cols}, updated_at=? WHERE id=?",
                          (*fields.values(), _now(), asset_id)); self.conn.commit()

    # ---- step / prompt runs ----
    def record_step_run(self, task_id, step, status, started_at, finished_at,
                        error_type=None, error_message=None, artifacts=None, metrics=None):
        dur = int((finished_at - started_at) * 1000) if (started_at and finished_at) else None
        self.conn.execute(
            """INSERT INTO acs_step_runs
               (id,task_id,step,status,started_at,finished_at,duration_ms,
                error_type,error_message,artifacts_json,metrics_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ids.new_id("step"), task_id, step, status, started_at, finished_at, dur,
             error_type, error_message,
             json.dumps(artifacts, ensure_ascii=False) if artifacts else None,
             json.dumps(metrics, ensure_ascii=False) if metrics else None))
        self.conn.commit()

    def record_prompt_run(self, task_id, step, provider, model, prompt_version,
                          input_hash, input_tokens, output_tokens, cost):
        self.conn.execute(
            """INSERT INTO acs_prompt_runs
               (id,task_id,step,provider,model,prompt_version,input_hash,
                input_tokens,output_tokens,cost,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (ids.new_id("prun"), task_id, step, provider, model, prompt_version,
             input_hash, input_tokens, output_tokens, cost, _now()))
        self.conn.commit()

    # ---- metrics / audit ----
    def record_event(self, event, task_id=None, segment_id=None, asset_id=None, payload=None):
        self.conn.execute(
            """INSERT INTO acs_asset_metrics
               (id,task_id,segment_id,asset_id,event,payload_json,created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (ids.new_id("ev"), task_id, segment_id, asset_id, event,
             json.dumps(payload, ensure_ascii=False) if payload else None, _now()))
        self.conn.commit()

    def record_audit(self, action, task_id=None, payload=None):
        self.conn.execute(
            "INSERT INTO acs_audit_logs (id,task_id,action,payload_json,created_at) VALUES (?,?,?,?,?)",
            (ids.new_id("aud"), task_id, action,
             json.dumps(payload, ensure_ascii=False) if payload else None, _now()))
        self.conn.commit()
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_repository.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/repository.py tests/test_repository.py
git commit -m "feat: repository 数据访问层

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 6: Queue（CAS 认领 / lease / 终态守卫）

**Files:**
- Create: `app/core/queue.py`
- Test: `tests/test_queue.py`

**Interfaces:**
- Consumes: sqlite3 连接。
- Produces: `app.core.queue`：
  - `claim_next(conn, owner: str, lease_seconds: int = 600) -> Optional[dict]`（CAS 把一条 `queued` 置 `running`，写 lease_owner/lease_expires_at/heartbeat_at/attempts+1；无单返回 None）
  - `heartbeat(conn, task_id, owner) -> bool`（仅当 owner 匹配且 status='running'）
  - `finish(conn, task_id, status, error_type=None, error_message=None) -> bool`（status ∈ succeeded/failed/cancelled；仅当当前 status='running' 时生效，终态守卫）
  - `request_cancel(conn, task_id) -> bool`（queued→cancelled 立即；running→标记 cancel_requested：MVP 用 status='cancelled' 仅当 queued，running 由 worker 协作检测——见说明）
  - `is_cancelled(conn, task_id) -> bool`
  - `reclaim_expired(conn, now=None) -> int`（running 且 lease 过期 → 回 queued）

  > MVP 取消语义：`request_cancel` 对 `queued` 直接置 `cancelled`；对 `running` 写入 `phase='cancel_requested'` 不变更终态，worker 在步骤边界用 `is_cancelled`（检测 phase=='cancel_requested'）协作中止并自行 `finish(...,'cancelled')`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_queue.py
import time
from app.core import db, queue
from app.core.repository import Repo

def setup(tmp_path):
    conn = db.connect(str(tmp_path / "t.db")); db.migrate(conn)
    return conn, Repo(conn)

def test_claim_is_exclusive(tmp_path):
    conn, repo = setup(tmp_path)
    repo.create_task(source_path="x.mp4")
    a = queue.claim_next(conn, "w1")
    assert a and a["status"] == "running" and a["attempts"] == 1
    assert queue.claim_next(conn, "w2") is None  # 已无 queued

def test_finish_terminal_guard(tmp_path):
    conn, repo = setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1")
    assert queue.finish(conn, tid, "succeeded") is True
    # 终态后普通进度不能覆盖
    repo.set_phase(tid, "transcribing")
    assert repo.get_task(tid)["status"] == "succeeded"
    assert queue.finish(conn, tid, "failed") is False

def test_cancel_queued(tmp_path):
    conn, repo = setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    assert queue.request_cancel(conn, tid) is True
    assert repo.get_task(tid)["status"] == "cancelled"

def test_reclaim_expired(tmp_path):
    conn, repo = setup(tmp_path)
    tid = repo.create_task(source_path="x.mp4")
    queue.claim_next(conn, "w1", lease_seconds=0)
    time.sleep(0.01)
    assert queue.reclaim_expired(conn) == 1
    assert repo.get_task(tid)["status"] == "queued"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_queue.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/queue.py
import time
from typing import Optional

TERMINAL = ("succeeded", "failed", "cancelled")

def claim_next(conn, owner: str, lease_seconds: int = 600) -> Optional[dict]:
    now = time.time()
    cur = conn.execute(
        """UPDATE acs_tasks
           SET status='running', lease_owner=?, lease_expires_at=?, heartbeat_at=?,
               attempts=attempts+1, phase='probing', updated_at=?
           WHERE id = (SELECT id FROM acs_tasks WHERE status='queued'
                       ORDER BY created_at LIMIT 1)
             AND status='queued'""",
        (owner, now + lease_seconds, now, now))
    conn.commit()
    if cur.rowcount != 1:
        return None
    r = conn.execute("SELECT * FROM acs_tasks WHERE lease_owner=? AND status='running' "
                     "ORDER BY updated_at DESC LIMIT 1", (owner,)).fetchone()
    return dict(r) if r else None

def heartbeat(conn, task_id, owner) -> bool:
    now = time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET heartbeat_at=?, updated_at=? WHERE id=? AND lease_owner=? AND status='running'",
        (now, now, task_id, owner))
    conn.commit()
    return cur.rowcount == 1

def finish(conn, task_id, status, error_type=None, error_message=None) -> bool:
    assert status in TERMINAL
    now = time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET status=?, error_type=?, error_message=?, updated_at=? "
        "WHERE id=? AND status='running'",
        (status, error_type, error_message, now, task_id))
    conn.commit()
    return cur.rowcount == 1

def request_cancel(conn, task_id) -> bool:
    now = time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET status='cancelled', updated_at=? WHERE id=? AND status='queued'",
        (now, task_id))
    if cur.rowcount == 1:
        conn.commit(); return True
    cur = conn.execute(
        "UPDATE acs_tasks SET phase='cancel_requested', updated_at=? WHERE id=? AND status='running'",
        (now, task_id))
    conn.commit()
    return cur.rowcount == 1

def is_cancelled(conn, task_id) -> bool:
    r = conn.execute("SELECT status, phase FROM acs_tasks WHERE id=?", (task_id,)).fetchone()
    if not r:
        return False
    return r["status"] == "cancelled" or r["phase"] == "cancel_requested"

def reclaim_expired(conn, now=None) -> int:
    now = now if now is not None else time.time()
    cur = conn.execute(
        "UPDATE acs_tasks SET status='queued', lease_owner=NULL, lease_expires_at=NULL, updated_at=? "
        "WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
        (now, now))
    conn.commit()
    return cur.rowcount
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_queue.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/queue.py tests/test_queue.py
git commit -m "feat: SQLite 队列 CAS 认领/lease/终态守卫

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 7: ffmpeg 封装（探针/抽音频/切片转 9:16/合成样本）

**Files:**
- Create: `app/core/ffmpeg.py`
- Test: `tests/test_ffmpeg.py`

**Interfaces:**
- Consumes: `app.core.schemas.ProbeResult`、`app.core.errors.AcsError`、系统 ffmpeg/ffprobe。
- Produces: `app.core.ffmpeg`：
  - `ffmpeg_available() -> bool`
  - `make_synth_sample(out_path: str, seconds: int = 30) -> str`（testsrc 画面 + sine 音轨；用于 smoke/测试）
  - `ffprobe(path: str) -> ProbeResult`（失败抛 `FFPROBE_FAILED`）
  - `extract_audio(src: str, out_wav: str) -> str`（16kHz mono；失败抛 `AUDIO_EXTRACT_FAILED`）
  - `cut_clip(src: str, start_ms: int, end_ms: int, out_path: str, width: int = 540, height: int = 960, subtitle_path: Optional[str] = None) -> str`（切片→9:16 scale+居中 crop；失败抛 `RENDER_FAILED`）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_ffmpeg.py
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
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_ffmpeg.py -q`
Expected: FAIL（AttributeError: module 'app.core.ffmpeg'）

- [ ] **Step 3: 实现**

```python
# app/core/ffmpeg.py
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
    cmd = ["ffmpeg","-y",
           "-f","lavfi","-i",f"testsrc=size=1280x720:rate=30:duration={seconds}",
           "-f","lavfi","-i",f"sine=frequency=440:duration={seconds}",
           "-c:v","libx264","-pix_fmt","yuv420p","-c:a","aac","-shortest", out_path]
    _run(cmd, "RENDER_FAILED")
    return out_path

def ffprobe(path: str) -> ProbeResult:
    if not os.path.exists(path):
        raise AcsError("INPUT_NOT_FOUND", path)
    cmd = ["ffprobe","-v","quiet","-print_format","json","-show_format","-show_streams", path]
    proc = _run(cmd, "FFPROBE_FAILED")
    info = json.loads(proc.stdout.decode("utf-8","ignore"))
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise AcsError("INPUT_UNSUPPORTED_FORMAT", "no video stream")
    dur = float(info.get("format", {}).get("duration", 0.0))
    fr = v.get("r_frame_rate", "0/1")
    try:
        num, den = fr.split("/"); fps = float(num) / float(den) if float(den) else 0.0
    except Exception:
        fps = 0.0
    src_hash = _hash_file(path)
    return ProbeResult(duration_ms=int(dur * 1000), width=int(v.get("width", 0)),
                       height=int(v.get("height", 0)), fps=round(fps, 3),
                       codec=v.get("codec_name", "unknown"), has_audio=a is not None,
                       source_hash=src_hash)

def _hash_file(path: str) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]

def extract_audio(src: str, out_wav: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    cmd = ["ffmpeg","-y","-i",src,"-vn","-ac","1","-ar","16000","-f","wav", out_wav]
    _run(cmd, "AUDIO_EXTRACT_FAILED")
    if not os.path.exists(out_wav) or os.path.getsize(out_wav) == 0:
        raise AcsError("AUDIO_EXTRACT_FAILED", "empty wav")
    return out_wav

def cut_clip(src: str, start_ms: int, end_ms: int, out_path: str,
             width: int = 540, height: int = 960, subtitle_path: Optional[str] = None) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    start = max(0, start_ms) / 1000.0
    dur = max(0.1, (end_ms - start_ms) / 1000.0)
    # 9:16 居中裁切：先 scale 覆盖目标，再居中 crop
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
          f"crop={width}:{height}")
    if subtitle_path:
        sp = subtitle_path.replace(":", "\\:").replace("'", "\\'")
        vf += f",subtitles='{sp}'"
    cmd = ["ffmpeg","-y","-ss",f"{start:.3f}","-t",f"{dur:.3f}","-i",src,
           "-vf",vf,"-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p",
           "-c:a","aac","-movflags","+faststart", out_path]
    _run(cmd, "RENDER_FAILED")
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise AcsError("RENDER_FAILED", "empty output")
    return out_path
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_ffmpeg.py -q`
Expected: PASS（若机器无 ffmpeg 则 skip——但 smoke 阶段必须有 ffmpeg）

- [ ] **Step 5: 提交**

```bash
git add app/core/ffmpeg.py tests/test_ffmpeg.py
git commit -m "feat: ffmpeg 封装（探针/抽音频/切片转9:16/合成样本）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 8: 字幕（VTT 切片归零 + 中文断句）

**Files:**
- Create: `app/core/subtitles.py`
- Test: `tests/test_subtitles.py`

**Interfaces:**
- Consumes: `app.core.schemas.Transcript`。
- Produces: `app.core.subtitles`：
  - `chinese_line_break(text: str, max_chars: int = 16) -> list[str]`
  - `build_clip_vtt(transcript: Transcript, start_ms: int, end_ms: int, max_chars: int = 16) -> str`（取与 [start,end] 相交的 segment，时间轴归零到片段起点，越界裁剪，输出 WEBVTT 文本）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_subtitles.py
from app.core import subtitles
from app.core.schemas import Transcript

def test_chinese_line_break():
    lines = subtitles.chinese_line_break("一二三四五六七八九十一二三四五六七八", max_chars=8)
    assert all(len(l) <= 8 for l in lines)
    assert "".join(lines) == "一二三四五六七八九十一二三四五六七八"

def test_build_clip_vtt_zeroes_timeline():
    t = Transcript(language="zh-CN", provider="mock", segments=[
        {"id":"s1","text":"第一句","start_ms":10000,"end_ms":12000},
        {"id":"s2","text":"第二句","start_ms":12000,"end_ms":14000},
        {"id":"s3","text":"片外","start_ms":40000,"end_ms":42000},
    ])
    vtt = subtitles.build_clip_vtt(t, 10000, 14000)
    assert vtt.startswith("WEBVTT")
    assert "00:00:00.000 --> 00:00:02.000" in vtt   # s1 归零
    assert "片外" not in vtt                          # 越界段被排除
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_subtitles.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/core/subtitles.py
from app.core.schemas import Transcript

def chinese_line_break(text: str, max_chars: int = 16):
    text = text.strip()
    return [text[i:i+max_chars] for i in range(0, len(text), max_chars)] or [""]

def _ts(ms: int) -> str:
    ms = max(0, ms)
    h = ms // 3600000; m = (ms % 3600000) // 60000
    s = (ms % 60000) // 1000; msec = ms % 1000
    return f"{h:02d}:{m:02d}:{s:02d}.{msec:03d}"

def build_clip_vtt(transcript: Transcript, start_ms: int, end_ms: int, max_chars: int = 16) -> str:
    cues = []
    idx = 1
    for seg in transcript.segments:
        if seg.end_ms <= start_ms or seg.start_ms >= end_ms:
            continue
        a = max(seg.start_ms, start_ms) - start_ms
        b = min(seg.end_ms, end_ms) - start_ms
        text = "\n".join(chinese_line_break(seg.text, max_chars))
        cues.append(f"{idx}\n{_ts(a)} --> {_ts(b)}\n{text}\n")
        idx += 1
    return "WEBVTT\n\n" + "\n".join(cues)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_subtitles.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/core/subtitles.py tests/test_subtitles.py
git commit -m "feat: 字幕 VTT 切片归零与中文断句

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 9: Providers（base + mock asr/highlight/packaging/crop + 工厂）

**Files:**
- Create: `app/worker/providers/base.py`, `asr.py`, `highlight.py`, `packaging.py`, `crop.py`
- Modify: `app/worker/providers/__init__.py`（导出 `get_providers`）
- Test: `tests/test_providers.py`

**Interfaces:**
- Consumes: `app.core.schemas`（Transcript/TopicSegment/HighlightCandidate）、`app.core.config.Config`。
- Produces:
  - `base.AsrProvider.transcribe(audio_path, duration_ms, language="zh-CN", need_word_timestamps=False) -> Transcript`
  - `base.HighlightProvider.detect(transcript, topic_segments, content_type, clip_count, duration_range) -> list[HighlightCandidate]`
  - `base.PackagingProvider.generate(candidate, transcript_text, platform_style=None, variants=1) -> list[dict]`（dict: title/hook/cover_text/recommendation/tags/risk_level）
  - `base.CropProvider.analyze(video_path, clips, target_aspect="9:16") -> dict`（segId → CropConfig dict）
  - `providers.get_providers(config) -> dict`（keys: asr/highlight/packaging/crop）
  - mock 行为：
    - `MockAsr`：把 `duration_ms` 切成每 5s 一个 segment，文本 `第N句：……`，与音频内容无关，确定性。
    - `MockHighlight`：在 topic_segments 上滑窗，按 duration_range 取 clip_count 个候选（不足则少给，空则返回空），score 递减，type='knowledge'，snap 到 segment 边界。
    - `MockPackaging`：从 candidate.title/hook 派生固定文案。
    - `CenterCrop`：每 clip 返回 `{aspectRatio, mode:'center', keyframes:[]}`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_providers.py
from app.core.config import load_config
from app.core.schemas import Transcript, TopicSegment, validate_highlights
from app.worker import providers

def test_mock_asr_deterministic():
    p = providers.get_providers(load_config())["asr"]
    t1 = p.transcribe("x.wav", duration_ms=12000)
    t2 = p.transcribe("x.wav", duration_ms=12000)
    assert t1.segments == t2.segments and t1.segments[0].start_ms == 0
    assert isinstance(t1, Transcript)

def test_mock_highlight_schema_valid_and_bounded():
    cfg = load_config()
    p = providers.get_providers(cfg)
    t = p["asr"].transcribe("x.wav", duration_ms=120000)
    topics = [TopicSegment(id=f"t{i}", start_ms=i*10000, end_ms=(i+1)*10000,
              text="观点", summary="s", keywords=["k"]) for i in range(12)]
    hs = p["highlight"].detect(t, topics, "knowledge", clip_count=8, duration_range=(20000,90000))
    assert 1 <= len(hs) <= 8
    validate_highlights([h.model_dump() for h in hs])  # 不抛即合法

def test_center_crop():
    p = providers.get_providers(load_config())["crop"]
    cfg = p.analyze("x.mp4", [{"id":"seg1","start_ms":0,"end_ms":30000}])
    assert cfg["seg1"]["mode"] == "center"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_providers.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/worker/providers/base.py
from typing import List, Optional
from app.core.schemas import Transcript, TopicSegment, HighlightCandidate

class AsrProvider:
    name = "base"
    def transcribe(self, audio_path: str, duration_ms: int, language: str = "zh-CN",
                   need_word_timestamps: bool = False) -> Transcript:
        raise NotImplementedError

class HighlightProvider:
    name = "base"; prompt_version = "v0"
    def detect(self, transcript: Transcript, topic_segments: List[TopicSegment],
               content_type: str, clip_count: int, duration_range) -> List[HighlightCandidate]:
        raise NotImplementedError

class PackagingProvider:
    name = "base"; prompt_version = "v0"
    def generate(self, candidate: HighlightCandidate, transcript_text: str,
                 platform_style: Optional[str] = None, variants: int = 1) -> List[dict]:
        raise NotImplementedError

class CropProvider:
    name = "base"
    def analyze(self, video_path: str, clips: list, target_aspect: str = "9:16") -> dict:
        raise NotImplementedError
```

```python
# app/worker/providers/asr.py
from app.core.schemas import Transcript, TranscriptSegment
from app.worker.providers.base import AsrProvider

class MockAsr(AsrProvider):
    name = "mock"
    def transcribe(self, audio_path, duration_ms, language="zh-CN", need_word_timestamps=False):
        seg_len = 5000
        segs = []
        i = 0; start = 0
        while start < max(duration_ms, 1):
            end = min(start + seg_len, duration_ms) if duration_ms else seg_len
            segs.append(TranscriptSegment(id=f"s{i}", text=f"第{i+1}句：这是用于联调的合成转写文本。",
                                          start_ms=start, end_ms=end))
            start = end; i += 1
            if i > 10000: break
        return Transcript(language=language, provider=self.name, model="mock-1", segments=segs,
                          confidence=0.99)
```

```python
# app/worker/providers/highlight.py
from app.core.schemas import HighlightCandidate
from app.worker.providers.base import HighlightProvider

class MockHighlight(HighlightProvider):
    name = "mock"; prompt_version = "mock-hl-v1"
    def detect(self, transcript, topic_segments, content_type, clip_count, duration_range):
        lo, hi = duration_range
        out = []
        n = min(clip_count, max(0, len(topic_segments)))
        for i in range(n):
            seg = topic_segments[i]
            start = seg.start_ms
            end = min(seg.start_ms + hi, transcript.segments[-1].end_ms if transcript.segments else seg.end_ms)
            if end - start < lo:
                end = start + lo
            text = " ".join(s.text for s in transcript.segments
                            if s.start_ms >= start and s.end_ms <= end) or seg.text
            out.append(HighlightCandidate(
                start_ms=start, end_ms=end,
                title=f"高光候选 {i+1}", hook="前 3 秒抛出一个值得停下来的问题。",
                transcript_text=text, score=round(90 - i * 4, 1),
                reason="开头有问题、中段有观点、结尾可复述，适合独立发布。",
                type="knowledge", tags=["观点", "方法论"], risks=[]))
        return out
```

```python
# app/worker/providers/packaging.py
from app.worker.providers.base import PackagingProvider

class MockPackaging(PackagingProvider):
    name = "mock"; prompt_version = "mock-pkg-v1"
    def generate(self, candidate, transcript_text, platform_style=None, variants=1):
        return [{
            "title": candidate.title,
            "hook": candidate.hook,
            "cover_text": candidate.title[:12],
            "recommendation": "适合做成竖屏知识短视频。",
            "tags": candidate.tags,
            "risk_level": "low",
        }]
```

```python
# app/worker/providers/crop.py
from app.worker.providers.base import CropProvider

class CenterCrop(CropProvider):
    name = "center"
    def analyze(self, video_path, clips, target_aspect="9:16"):
        return {c["id"]: {"aspectRatio": target_aspect, "mode": "center", "keyframes": []}
                for c in clips}
```

```python
# app/worker/providers/__init__.py
from app.worker.providers.asr import MockAsr
from app.worker.providers.highlight import MockHighlight
from app.worker.providers.packaging import MockPackaging
from app.worker.providers.crop import CenterCrop

def get_providers(config) -> dict:
    asr = {"mock": MockAsr}.get(config.asr_provider, MockAsr)()
    highlight = {"mock": MockHighlight}.get(config.highlight_provider, MockHighlight)()
    packaging = {"mock": MockPackaging}.get(config.packaging_provider, MockPackaging)()
    return {"asr": asr, "highlight": highlight, "packaging": packaging, "crop": CenterCrop()}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_providers.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/worker/providers tests/test_providers.py
git commit -m "feat: mock providers（asr/highlight/packaging/crop）+ 工厂

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 10: Pipeline 上半段（prepare → highlights）

**Files:**
- Create: `app/worker/steps/__init__.py`（含上半段步骤函数）, `app/worker/pipeline.py`（编排骨架，上半段）
- Test: `tests/test_pipeline.py`（上半段断言）

**Interfaces:**
- Consumes: Repo、LocalStorage、Config、providers、ffmpeg、schemas、queue.is_cancelled。
- Produces:
  - `steps.prepare_video(ctx) -> None`（ffprobe → `artifacts/probe.json`；无音轨抛 MEDIA_NO_AUDIO；超长抛 INPUT_TOO_LONG；建低清 proxy 可跳过，MVP 直接复用源）
  - `steps.extract_audio(ctx)`（→ `audio/source.wav`）
  - `steps.transcribe_audio(ctx)`（→ `artifacts/transcript.json`）
  - `steps.segment_transcript(ctx)`（→ `artifacts/topic_segments.json`，MVP 把 transcript 每 2 段并一个 topic）
  - `steps.analyze_highlights(ctx)`（→ `artifacts/highlights.json`，写 segments 行；空抛 HIGHLIGHT_EMPTY）
  - `pipeline.Ctx`（dataclass：task_id, task, repo, storage, config, providers, probe, transcript, topics, highlights, owner）
  - `pipeline.run_first_half(ctx)`（按序跑上半段，每步 record_step_run + set_phase + 取消检测）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_pipeline.py
import os, pytest
from app.core import db, ffmpeg
from app.core.config import load_config
from app.core.repository import Repo
from app.core.storage import LocalStorage
from app.worker import providers, pipeline

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")

def build_ctx(tmp_path):
    conn = db.connect(str(tmp_path/"t.db")); db.migrate(conn)
    repo = Repo(conn)
    storage = LocalStorage(str(tmp_path/"storage"))
    cfg = load_config()
    src = ffmpeg.make_synth_sample(str(tmp_path/"storage/in.mp4"), seconds=20)
    tid = repo.create_task(source_path=src, title="演示", clip_count=4,
                           target_durations=(15,))
    task = repo.get_task(tid)
    return pipeline.Ctx(task_id=tid, task=task, repo=repo, storage=storage, config=cfg,
                        providers=providers.get_providers(cfg), owner="w1")

def test_first_half_produces_artifacts(tmp_path):
    ctx = build_ctx(tmp_path)
    pipeline.run_first_half(ctx)
    assert ctx.storage.exists(ctx.storage.key("tasks", ctx.task_id, "artifacts", "probe.json"))
    assert ctx.storage.exists(ctx.storage.key("tasks", ctx.task_id, "artifacts", "transcript.json"))
    hi = ctx.storage.read_json(ctx.storage.key("tasks", ctx.task_id, "artifacts", "highlights.json"))
    assert len(hi) >= 1
    assert len(ctx.repo.list_segments(ctx.task_id)) == len(hi)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_pipeline.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/worker/pipeline.py
import time
from dataclasses import dataclass, field
from typing import Optional, List
from app.core import queue
from app.core.errors import AcsError
from app.worker import steps

@dataclass
class Ctx:
    task_id: str
    task: dict
    repo: object
    storage: object
    config: object
    providers: dict
    owner: str
    probe: Optional[object] = None
    transcript: Optional[object] = None
    topics: list = field(default_factory=list)
    highlights: list = field(default_factory=list)

def _step(ctx: Ctx, name: str, phase: str, fn):
    if queue.is_cancelled(ctx.repo.conn, ctx.task_id):
        raise AcsError("TASK_CANCELLED")
    ctx.repo.set_phase(ctx.task_id, phase)
    started = time.time()
    try:
        fn(ctx)
    except AcsError as e:
        ctx.repo.record_step_run(ctx.task_id, name, "failed", started, time.time(),
                                 error_type=e.code, error_message=e.message)
        raise
    ctx.repo.record_step_run(ctx.task_id, name, "succeeded", started, time.time())

def run_first_half(ctx: Ctx):
    _step(ctx, "prepare_video", "probing", steps.prepare_video)
    _step(ctx, "extract_audio", "extracting_audio", steps.extract_audio)
    _step(ctx, "transcribe_audio", "transcribing", steps.transcribe_audio)
    _step(ctx, "segment_transcript", "analyzing", steps.segment_transcript)
    _step(ctx, "analyze_highlights", "analyzing", steps.analyze_highlights)
```

```python
# app/worker/steps/__init__.py
import time
from app.core import ffmpeg
from app.core.errors import AcsError
from app.core.schemas import TopicSegment, validate_highlights

def _k(ctx, *parts):
    return ctx.storage.key("tasks", ctx.task_id, *parts)

def prepare_video(ctx):
    src = ctx.task["source_path"]
    probe = ffmpeg.ffprobe(src)
    if not probe.has_audio:
        raise AcsError("MEDIA_NO_AUDIO")
    if probe.duration_ms > ctx.config.max_input_seconds * 1000:
        raise AcsError("INPUT_TOO_LONG")
    ctx.probe = probe
    ctx.storage.write_json(_k(ctx, "artifacts", "probe.json"), probe.model_dump())

def extract_audio(ctx):
    src = ctx.task["source_path"]
    out = ctx.storage.path(_k(ctx, "audio", "source.wav"))
    ffmpeg.extract_audio(src, out)

def transcribe_audio(ctx):
    asr = ctx.providers["asr"]
    wav = ctx.storage.path(_k(ctx, "audio", "source.wav"))
    t0 = time.time()
    transcript = asr.transcribe(wav, duration_ms=ctx.probe.duration_ms)
    ctx.transcript = transcript
    ctx.storage.write_json(_k(ctx, "artifacts", "transcript.json"), transcript.model_dump())
    ctx.repo.record_prompt_run(ctx.task_id, "transcribe_audio", asr.name, "mock-1",
                               "asr-v0", None, None, None, 0.0)

def segment_transcript(ctx):
    segs = ctx.transcript.segments
    topics = []
    for i in range(0, len(segs), 2):
        chunk = segs[i:i+2]
        topics.append(TopicSegment(
            id=f"t{i//2}", start_ms=chunk[0].start_ms, end_ms=chunk[-1].end_ms,
            text="".join(c.text for c in chunk), summary=chunk[0].text[:20],
            keywords=["观点"]))
    ctx.topics = topics
    ctx.storage.write_json(_k(ctx, "artifacts", "topic_segments.json"),
                           [t.model_dump() for t in topics])

def analyze_highlights(ctx):
    hp = ctx.providers["highlight"]
    durs = ctx.task.get("target_durations_json")
    import json as _json
    target_durs = _json.loads(durs) if durs else [30]
    lo = min(target_durs) * 1000; hi = max(target_durs) * 1000
    hi = max(hi, lo + 5000)
    cands = hp.detect(ctx.transcript, ctx.topics, ctx.task.get("category") or "knowledge",
                      clip_count=ctx.task["clip_count"], duration_range=(lo, hi))
    cands = validate_highlights([c.model_dump() for c in cands])
    if not cands:
        raise AcsError("HIGHLIGHT_EMPTY")
    ctx.highlights = cands
    ctx.storage.write_json(_k(ctx, "artifacts", "highlights.json"),
                           [c.model_dump() for c in cands])
    for c in cands:
        ctx.repo.create_segment(ctx.task_id, c)
    ctx.repo.record_prompt_run(ctx.task_id, "analyze_highlights", hp.name, "mock",
                               hp.prompt_version, None, None, None, 0.0)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_pipeline.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/worker/pipeline.py app/worker/steps/__init__.py tests/test_pipeline.py
git commit -m "feat: pipeline 上半段（探针→转写→分段→高光）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 11: Pipeline 下半段（裁切 → 字幕 → 渲染预览 → 质检 → 落 asset）

**Files:**
- Modify: `app/worker/steps/__init__.py`（追加下半段步骤）, `app/worker/pipeline.py`（追加 `run_pipeline`）
- Test: `tests/test_pipeline.py`（追加端到端断言）

**Interfaces:**
- Consumes: 上半段 ctx（probe/transcript/topics/highlights/segments 行）、ffmpeg.cut_clip、subtitles.build_clip_vtt、CropProvider。
- Produces:
  - `steps.analyze_visual_track(ctx)`（CenterCrop → `artifacts/visual_track.json`）
  - `steps.build_clip_drafts(ctx)`（按 segment×target_duration 建 asset 行，status='candidate'）
  - `steps.build_subtitles(ctx)`（每 asset 写 `clips/{seg}_{dur}.vtt`，更新 asset.subtitle_path）
  - `steps.render_clip_previews(ctx)`（ffmpeg.cut_clip 出 9:16 540x960 预览，更新 asset.preview_path + status='preview_ready'；单条失败 status='render_failed'，不阻断其他）
  - `steps.quality_check(ctx)`（生成 QualityReport → `quality.json`）
  - `steps.persist_assets(ctx)`（task phase='ready_for_review'）
  - `pipeline.run_pipeline(ctx)`（run_first_half + 下半段）

- [ ] **Step 1: 写失败测试（追加到 tests/test_pipeline.py）**

```python
def test_full_pipeline_produces_preview_and_quality(tmp_path):
    ctx = build_ctx(tmp_path)
    pipeline.run_pipeline(ctx)
    assets = ctx.repo.list_assets(ctx.task_id)
    assert len(assets) >= 1
    ready = [a for a in assets if a["status"] == "preview_ready"]
    assert ready, "至少一个预览就绪"
    import os
    pv = ready[0]["preview_path"]
    assert ctx.storage.exists(pv)
    assert os.path.getsize(ctx.storage.path(pv)) > 0
    assert ctx.storage.exists(ctx.storage.key("tasks", ctx.task_id, "quality.json"))
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_pipeline.py::test_full_pipeline_produces_preview_and_quality -q`
Expected: FAIL（AttributeError: run_pipeline）

- [ ] **Step 3: 实现（pipeline.py 追加）**

```python
# app/worker/pipeline.py 追加
def run_pipeline(ctx: Ctx):
    run_first_half(ctx)
    _step(ctx, "analyze_visual_track", "analyzing", steps.analyze_visual_track)
    _step(ctx, "build_clip_drafts", "rendering_preview", steps.build_clip_drafts)
    _step(ctx, "build_subtitles", "rendering_preview", steps.build_subtitles)
    _step(ctx, "render_clip_previews", "rendering_preview", steps.render_clip_previews)
    _step(ctx, "quality_check", "rendering_preview", steps.quality_check)
    _step(ctx, "persist_assets", "ready_for_review", steps.persist_assets)
```

```python
# app/worker/steps/__init__.py 追加
import json as _json
from app.core import subtitles
from app.core.schemas import QualityReport, QualityIssue

def analyze_visual_track(ctx):
    crop = ctx.providers["crop"]
    segs = ctx.repo.list_segments(ctx.task_id)
    clips = [{"id": s["id"], "start_ms": s["start_ms"], "end_ms": s["end_ms"]} for s in segs]
    cfg = crop.analyze(ctx.task["source_path"], clips, "9:16")
    ctx.storage.write_json(_k(ctx, "artifacts", "visual_track.json"), cfg)

def build_clip_drafts(ctx):
    target_durs = _json.loads(ctx.task["target_durations_json"])
    for s in ctx.repo.list_segments(ctx.task_id):
        for d in target_durs:
            ctx.repo.create_asset(ctx.task_id, s["id"], d, "9:16", "zh-CN")

def build_subtitles(ctx):
    seg_by_id = {s["id"]: s for s in ctx.repo.list_segments(ctx.task_id)}
    for a in ctx.repo.list_assets(ctx.task_id):
        s = seg_by_id[a["segment_id"]]
        vtt = subtitles.build_clip_vtt(ctx.transcript, s["start_ms"], s["end_ms"])
        key = _k(ctx, "clips", f'{a["segment_id"]}_{a["duration"]}.vtt')
        ctx.storage.write_text(key, vtt)
        ctx.repo.update_asset(a["id"], subtitle_path=key)

def render_clip_previews(ctx):
    seg_by_id = {s["id"]: s for s in ctx.repo.list_segments(ctx.task_id)}
    for a in ctx.repo.list_assets(ctx.task_id):
        s = seg_by_id[a["segment_id"]]
        end = min(s["end_ms"], s["start_ms"] + a["duration"] * 1000)
        out_key = _k(ctx, "clips", f'{a["segment_id"]}_{a["duration"]}_9x16.mp4')
        out_path = ctx.storage.path(out_key)
        ctx.repo.update_asset(a["id"], status="preview_rendering")
        try:
            ffmpeg.cut_clip(ctx.task["source_path"], s["start_ms"], end, out_path,
                            width=540, height=960)
            ctx.repo.update_asset(a["id"], status="preview_ready", preview_path=out_key)
        except AcsError as e:
            ctx.repo.update_asset(a["id"], status="render_failed")
            ctx.repo.record_step_run(ctx.task_id, "render_clip_previews", "failed",
                                     time.time(), time.time(), error_type=e.code,
                                     error_message=e.message)

def quality_check(ctx):
    issues = []
    for a in ctx.repo.list_assets(ctx.task_id):
        if a["status"] != "preview_ready" or not a.get("preview_path"):
            issues.append(QualityIssue(level="error", code="RENDER_FAILED",
                          message="预览未生成", asset_id=a["id"]))
            continue
        if not ctx.storage.exists(a["preview_path"]):
            issues.append(QualityIssue(level="error", code="RENDER_FAILED",
                          message="预览文件缺失", asset_id=a["id"]))
    report = QualityReport(issues=issues, ok=not any(i.level == "error" for i in issues))
    ctx.storage.write_json(_k(ctx, "quality.json"), report.model_dump())

def persist_assets(ctx):
    ctx.repo.set_phase(ctx.task_id, "ready_for_review")
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_pipeline.py -q`
Expected: PASS（2 passed）

- [ ] **Step 5: 提交**

```bash
git add app/worker/pipeline.py app/worker/steps/__init__.py tests/test_pipeline.py
git commit -m "feat: pipeline 下半段（裁切/字幕/渲染/质检/落 asset）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 12: Worker 主循环（轮询/认领/once）

**Files:**
- Create: `app/worker/main.py`
- Test: `tests/test_worker.py`

**Interfaces:**
- Consumes: db、config、Repo、storage、queue、providers、pipeline。
- Produces:
  - `app.worker.main.process_one(conn, config, owner="worker-1") -> Optional[str]`（claim 一条 → run_pipeline → finish('succeeded')；AcsError → finish('failed', code) 或 'cancelled'；返回 task_id 或 None）
  - `app.worker.main.run(once=False)`（建连/迁移；once 处理一条退出；否则轮询）
  - `python3 -m app.worker.main --once` 入口（`if __name__ == "__main__"`）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_worker.py
import pytest
from app.core import db, ffmpeg
from app.core.config import load_config
from app.core.repository import Repo
from app.worker import main as worker_main

pytestmark = pytest.mark.skipif(not ffmpeg.ffmpeg_available(), reason="需要 ffmpeg")

def test_process_one_succeeds(tmp_path):
    conn = db.connect(str(tmp_path/"t.db")); db.migrate(conn)
    repo = Repo(conn)
    cfg = load_config()
    # storage 根用 cfg.storage_dir 的临时覆盖
    import os; os.environ["ACS_STORAGE_DIR"] = str(tmp_path/"storage")
    cfg = load_config()
    src = ffmpeg.make_synth_sample(str(tmp_path/"storage/in.mp4"), seconds=12)
    tid = repo.create_task(source_path=src, clip_count=3, target_durations=(10,))
    done = worker_main.process_one(conn, cfg, owner="w1")
    assert done == tid
    assert repo.get_task(tid)["status"] == "succeeded"
    assert repo.get_task(tid)["phase"] == "ready_for_review"

def test_process_one_cancelled_not_overwritten(tmp_path):
    conn = db.connect(str(tmp_path/"t.db")); db.migrate(conn)
    repo = Repo(conn); cfg = load_config()
    tid = repo.create_task(source_path="/nonexistent.mp4")
    from app.core import queue
    queue.request_cancel(conn, tid)  # queued → cancelled
    done = worker_main.process_one(conn, cfg, owner="w1")
    assert done is None  # 已取消，无可认领
    assert repo.get_task(tid)["status"] == "cancelled"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_worker.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/worker/main.py
import sys
import time
from typing import Optional
from app.core import db, queue
from app.core.config import load_config
from app.core.errors import AcsError
from app.core.repository import Repo
from app.core.storage import LocalStorage
from app.worker import providers, pipeline

def process_one(conn, config, owner: str = "worker-1") -> Optional[str]:
    task = queue.claim_next(conn, owner)
    if not task:
        return None
    tid = task["id"]
    repo = Repo(conn)
    storage = LocalStorage(config.storage_dir)
    ctx = pipeline.Ctx(task_id=tid, task=task, repo=repo, storage=storage, config=config,
                       providers=providers.get_providers(config), owner=owner)
    try:
        pipeline.run_pipeline(ctx)
        queue.finish(conn, tid, "succeeded")
    except AcsError as e:
        if e.code == "TASK_CANCELLED" or queue.is_cancelled(conn, tid):
            queue.finish(conn, tid, "cancelled", error_type="TASK_CANCELLED")
        else:
            queue.finish(conn, tid, "failed", error_type=e.code, error_message=e.message)
    except Exception as e:  # 兜底，避免 worker 崩
        queue.finish(conn, tid, "failed", error_type="INTERNAL", error_message=str(e)[:500])
    return tid

def run(once: bool = False):
    config = load_config()
    conn = db.connect(config.db_path); db.migrate(conn)
    owner = f"worker-{int(time.time())}"
    while True:
        queue.reclaim_expired(conn)
        done = process_one(conn, config, owner)
        if once:
            return
        if not done:
            time.sleep(1.0)

if __name__ == "__main__":
    run(once="--once" in sys.argv)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_worker.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/worker/main.py tests/test_worker.py
git commit -m "feat: worker 主循环（认领/执行/once）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 13: API — 应用工厂 + 任务/上传 + 健康 + 静态托管

**Files:**
- Create: `app/api/main.py`, `app/api/tasks.py`, `app/api/uploads.py`
- Test: `tests/test_api_tasks.py`

**Interfaces:**
- Consumes: db、config、Repo、queue、storage、ffmpeg（仅 uploads 用 ffprobe 可选）。
- Produces:
  - `app.api.main.create_app()`（FastAPI app；启动时迁移；挂 tasks/uploads/review/metrics 路由；`GET /health`；`GET /files/{key:path}` 静态托管 storage；`GET /` 返回 `web/index.html`）
  - `app.api.main.get_repo()` 依赖（每请求新连接）
  - tasks 路由（前缀 `/api/clips`）：`POST /tasks`、`GET /tasks`、`GET /tasks/{id}`、`POST /tasks/{id}/cancel`、`POST /tasks/{id}/retry`、`DELETE /tasks/{id}`
  - uploads 路由：`POST /uploads`（multipart 文件存 `storage/tasks/_uploads/<id>.<ext>`，返回 `{path}`，校验扩展名/大小）
  - 建任务请求体：`{sourceVideoPath, title?, category?, targetDurations?, clipCount?}`；返回 `{id, status}`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_api_tasks.py
import os
from fastapi.testclient import TestClient

def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path/"acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path/"storage"))
    from app.api.main import create_app
    return TestClient(create_app())

def test_health(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    r = c.get("/health")
    assert r.status_code == 200 and r.json()["ok"] is True

def test_create_and_list_task(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    r = c.post("/api/clips/tasks", json={"sourceVideoPath": "storage/x.mp4", "title": "演示"})
    assert r.status_code == 200
    tid = r.json()["id"]
    assert r.json()["status"] == "queued"
    lst = c.get("/api/clips/tasks").json()
    assert any(t["id"] == tid for t in lst)
    one = c.get(f"/api/clips/tasks/{tid}").json()
    assert one["title"] == "演示"

def test_cancel_queued_task(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    tid = c.post("/api/clips/tasks", json={"sourceVideoPath": "storage/x.mp4"}).json()["id"]
    r = c.post(f"/api/clips/tasks/{tid}/cancel")
    assert r.status_code == 200
    assert c.get(f"/api/clips/tasks/{tid}").json()["status"] == "cancelled"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_api_tasks.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/api/main.py
import os
from fastapi import FastAPI, Depends
from fastapi.responses import FileResponse, JSONResponse
from app.core import db, queue
from app.core.config import load_config
from app.core.repository import Repo
from app.core.storage import LocalStorage

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

def create_app() -> FastAPI:
    config = load_config()
    conn0 = db.connect(config.db_path); db.migrate(conn0); conn0.close()
    app = FastAPI(title="AI Clip Studio")
    app.state.config = config

    def get_repo():
        conn = db.connect(config.db_path)
        try:
            yield Repo(conn)
        finally:
            conn.close()
    app.state.get_repo = get_repo

    @app.get("/health")
    def health():
        try:
            conn = db.connect(config.db_path)
            conn.execute("SELECT 1"); conn.close()
            return {"ok": True, "db": config.db_path, "storage": config.storage_dir, "version": "0.0.1"}
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=503)

    @app.get("/files/{key:path}")
    def files(key: str):
        storage = LocalStorage(config.storage_dir)
        path = os.path.join(storage.root, key)
        if not os.path.exists(path):
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path)

    @app.get("/")
    def index():
        return FileResponse(os.path.join(ROOT, "web", "index.html"))

    from app.api import tasks, uploads, review, metrics
    app.include_router(tasks.router)
    app.include_router(uploads.router)
    app.include_router(review.router)
    app.include_router(metrics.router)
    return app

app = create_app()
```

```python
# app/api/tasks.py
from fastapi import APIRouter, Depends, Request, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from app.core import db, queue
from app.core.config import load_config
from app.core.repository import Repo

router = APIRouter(prefix="/api/clips")

class CreateTaskBody(BaseModel):
    sourceVideoPath: str
    title: Optional[str] = None
    category: Optional[str] = None
    targetDurations: Optional[List[int]] = None
    clipCount: int = 8

def _repo():
    cfg = load_config()
    conn = db.connect(cfg.db_path)
    return Repo(conn)

@router.post("/tasks")
def create_task(body: CreateTaskBody):
    repo = _repo()
    tid = repo.create_task(source_path=body.sourceVideoPath, title=body.title,
                           category=body.category, clip_count=body.clipCount,
                           target_durations=tuple(body.targetDurations or (30,)))
    repo.record_event("project_created", task_id=tid)
    return {"id": tid, "status": "queued"}

@router.get("/tasks")
def list_tasks():
    return _repo().list_tasks()

@router.get("/tasks/{task_id}")
def get_task(task_id: str):
    t = _repo().get_task(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    return t

@router.post("/tasks/{task_id}/cancel")
def cancel_task(task_id: str):
    repo = _repo()
    ok = queue.request_cancel(repo.conn, task_id)
    repo.record_audit("cancel", task_id=task_id, payload={"ok": ok})
    return {"ok": ok}

@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: str):
    repo = _repo()
    t = repo.get_task(task_id)
    if not t:
        raise HTTPException(404, "task not found")
    if t["status"] in ("failed", "cancelled"):
        repo.conn.execute("UPDATE acs_tasks SET status='queued', phase='queued', "
                          "error_type=NULL, error_message=NULL, lease_owner=NULL, "
                          "lease_expires_at=NULL, updated_at=strftime('%s','now') WHERE id=?", (task_id,))
        repo.conn.commit()
    return {"ok": True, "status": repo.get_task(task_id)["status"]}

@router.delete("/tasks/{task_id}")
def delete_task(task_id: str):
    repo = _repo()
    repo.conn.execute("DELETE FROM acs_tasks WHERE id=?", (task_id,))
    repo.conn.execute("DELETE FROM acs_segments WHERE task_id=?", (task_id,))
    repo.conn.execute("DELETE FROM acs_assets WHERE task_id=?", (task_id,))
    repo.conn.commit()
    repo.record_audit("delete", task_id=task_id)
    return {"ok": True}
```

```python
# app/api/uploads.py
import os
from fastapi import APIRouter, UploadFile, File, HTTPException
from app.core import ids
from app.core.config import load_config
from app.core.storage import LocalStorage

router = APIRouter(prefix="/api/clips")

@router.post("/uploads")
async def upload(file: UploadFile = File(...)):
    cfg = load_config()
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in cfg.allowed_exts:
        raise HTTPException(400, "INPUT_UNSUPPORTED_FORMAT")
    storage = LocalStorage(cfg.storage_dir)
    key = storage.key("tasks", "_uploads", f"{ids.new_id('up')}{ext}")
    path = storage.path(key)
    size = 0
    with open(path, "wb") as out:
        while True:
            chunk = await file.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            if size > cfg.max_input_bytes:
                out.close(); os.remove(path)
                raise HTTPException(400, "INPUT_TOO_LONG")
            out.write(chunk)
    return {"path": path, "key": key, "size": size}
```

> 注：`retry_task` 用 `strftime('%s','now')` 写 updated_at（sqlite 内置），与 Repo 的 `time.time()` 量级一致（秒）。

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_api_tasks.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/api/main.py app/api/tasks.py app/api/uploads.py tests/test_api_tasks.py
git commit -m "feat: API 应用工厂 + 任务/上传/健康/静态托管

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 14: API — 片段/资产/审核 + 埋点

**Files:**
- Create: `app/api/review.py`, `app/api/metrics.py`
- Test: `tests/test_api_review.py`

**Interfaces:**
- Consumes: Repo、storage（解析 preview url）。
- Produces（前缀 `/api/clips`）：
  - `GET /tasks/{id}/segments`（返回 segments + 关联 assets 的 previewUrl）
  - `GET /tasks/{id}/assets`
  - `PATCH /segments/{id}`（改 title/hook/start_ms/end_ms → status='edited'，写 audit/event）
  - `POST /segments/{id}/feedback`（payload 写 event）
  - `POST /assets/{id}/review`（body `{action: approve|reject}` → kept/rejected，写 audit + event clip_kept/clip_rejected）
  - `POST /metrics/events`（body `{event, taskId?, segmentId?, assetId?, payload?}` 写 event）
  - `GET /analytics/summary`（返回 keep/reject 计数）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_api_review.py
from fastapi.testclient import TestClient
from app.core.schemas import HighlightCandidate

def make_client(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path/"acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path/"storage"))
    from app.api.main import create_app
    return TestClient(create_app())

def seed(tmp_path, monkeypatch):
    monkeypatch.setenv("ACS_DB_PATH", str(tmp_path/"acs.db"))
    monkeypatch.setenv("ACS_STORAGE_DIR", str(tmp_path/"storage"))
    from app.core import db
    from app.core.config import load_config
    from app.core.repository import Repo
    cfg = load_config(); conn = db.connect(cfg.db_path); db.migrate(conn)
    repo = Repo(conn)
    tid = repo.create_task(source_path="x.mp4")
    hc = HighlightCandidate(start_ms=0,end_ms=30000,title="t",hook="h",
        transcript_text="...",score=70,reason="r",type="knowledge",tags=["a"])
    sid = repo.create_segment(tid, hc)
    aid = repo.create_asset(tid, sid, 30, "9:16", "zh-CN")
    repo.update_asset(aid, status="preview_ready", preview_path=f"tasks/{tid}/clips/a.mp4")
    return tid, sid, aid

def test_segments_and_review(tmp_path, monkeypatch):
    tid, sid, aid = seed(tmp_path, monkeypatch)
    c = make_client(tmp_path, monkeypatch)
    segs = c.get(f"/api/clips/tasks/{tid}/segments").json()
    assert segs[0]["id"] == sid
    r = c.post(f"/api/clips/assets/{aid}/review", json={"action": "approve"})
    assert r.status_code == 200
    assets = c.get(f"/api/clips/tasks/{tid}/assets").json()
    assert assets[0]["status"] == "kept"
    summary = c.get("/api/clips/analytics/summary").json()
    assert summary["kept"] == 1

def test_patch_segment(tmp_path, monkeypatch):
    tid, sid, aid = seed(tmp_path, monkeypatch)
    c = make_client(tmp_path, monkeypatch)
    r = c.patch(f"/api/clips/segments/{sid}", json={"title": "新标题"})
    assert r.status_code == 200
    segs = c.get(f"/api/clips/tasks/{tid}/segments").json()
    assert segs[0]["title"] == "新标题" and segs[0]["status"] == "edited"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_api_review.py -q`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# app/api/review.py
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional
from app.core import db
from app.core.config import load_config
from app.core.repository import Repo
from app.core.storage import LocalStorage

router = APIRouter(prefix="/api/clips")

def _repo():
    cfg = load_config()
    return Repo(db.connect(cfg.db_path)), LocalStorage(cfg.storage_dir)

@router.get("/tasks/{task_id}/segments")
def segments(task_id: str):
    repo, storage = _repo()
    assets = repo.list_assets(task_id)
    by_seg = {}
    for a in assets:
        a = dict(a)
        a["previewUrl"] = storage.public_url(a["preview_path"]) if a.get("preview_path") else None
        by_seg.setdefault(a["segment_id"], []).append(a)
    out = []
    for s in repo.list_segments(task_id):
        s = dict(s); s["assets"] = by_seg.get(s["id"], [])
        out.append(s)
    return out

@router.get("/tasks/{task_id}/assets")
def assets(task_id: str):
    repo, storage = _repo()
    out = []
    for a in repo.list_assets(task_id):
        a = dict(a)
        a["previewUrl"] = storage.public_url(a["preview_path"]) if a.get("preview_path") else None
        out.append(a)
    return out

class PatchSegment(BaseModel):
    title: Optional[str] = None
    hook: Optional[str] = None
    start_ms: Optional[int] = None
    end_ms: Optional[int] = None

@router.patch("/segments/{seg_id}")
def patch_segment(seg_id: str, body: PatchSegment):
    repo, _ = _repo()
    fields = {k: v for k, v in body.model_dump().items() if v is not None}
    if not fields:
        raise HTTPException(400, "no fields")
    repo.update_segment_fields(seg_id, status="edited", **fields)
    seg = repo.get_segment(seg_id)
    repo.record_audit("edit_segment", task_id=seg["task_id"] if seg else None, payload=fields)
    if "title" in fields:
        repo.record_event("title_edited", task_id=seg["task_id"], segment_id=seg_id)
    return {"ok": True}

class Feedback(BaseModel):
    payload: dict = {}

@router.post("/segments/{seg_id}/feedback")
def feedback(seg_id: str, body: Feedback):
    repo, _ = _repo()
    seg = repo.get_segment(seg_id)
    repo.record_event("clip_feedback", task_id=seg["task_id"] if seg else None,
                      segment_id=seg_id, payload=body.payload)
    return {"ok": True}

class Review(BaseModel):
    action: str  # approve | reject

@router.post("/assets/{asset_id}/review")
def review(asset_id: str, body: Review):
    repo, _ = _repo()
    asset = repo.get_asset(asset_id)
    if not asset:
        raise HTTPException(404, "asset not found")
    if body.action == "approve":
        repo.update_asset(asset_id, status="kept")
        repo.set_segment_status(asset["segment_id"], "kept")
        repo.record_event("clip_kept", task_id=asset["task_id"], segment_id=asset["segment_id"], asset_id=asset_id)
    elif body.action == "reject":
        repo.update_asset(asset_id, status="rejected")
        repo.set_segment_status(asset["segment_id"], "rejected")
        repo.record_event("clip_rejected", task_id=asset["task_id"], segment_id=asset["segment_id"], asset_id=asset_id)
    else:
        raise HTTPException(400, "unknown action")
    repo.record_audit(body.action, task_id=asset["task_id"], payload={"asset_id": asset_id})
    return {"ok": True, "status": repo.get_asset(asset_id)["status"]}

@router.get("/analytics/summary")
def summary():
    repo, _ = _repo()
    rows = repo.conn.execute(
        "SELECT event, COUNT(*) c FROM acs_asset_metrics GROUP BY event").fetchall()
    counts = {r["event"]: r["c"] for r in rows}
    return {"kept": counts.get("clip_kept", 0), "rejected": counts.get("clip_rejected", 0),
            "events": counts}
```

```python
# app/api/metrics.py
from fastapi import APIRouter
from pydantic import BaseModel
from typing import Optional
from app.core import db
from app.core.config import load_config
from app.core.repository import Repo

router = APIRouter(prefix="/api/clips")

class Event(BaseModel):
    event: str
    taskId: Optional[str] = None
    segmentId: Optional[str] = None
    assetId: Optional[str] = None
    payload: Optional[dict] = None

@router.post("/metrics/events")
def ingest(body: Event):
    cfg = load_config(); repo = Repo(db.connect(cfg.db_path))
    repo.record_event(body.event, task_id=body.taskId, segment_id=body.segmentId,
                      asset_id=body.assetId, payload=body.payload)
    return {"ok": True}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_api_review.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add app/api/review.py app/api/metrics.py tests/test_api_review.py
git commit -m "feat: API 片段/资产/审核动作 + 埋点

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 15: 审核台（零依赖 web）

**Files:**
- Create: `web/index.html`, `web/app.js`, `web/styles.css`
- Test: `tests/test_api_tasks.py`（追加一条断言 `GET /` 返回 200 且含标题）

**Interfaces:**
- Consumes: API（`/api/clips/*`、`/files/*`）。
- Produces: 单页审核台：顶部建任务（输入 sourceVideoPath / 选已上传）+ 任务列表；选中任务后左列高光候选、中间 9:16 预览、右侧标题/Hook/理由/风险 + 保留/删除按钮；动作调用 API 并 `POST /metrics/events`。

- [ ] **Step 1: 写失败测试（追加到 tests/test_api_tasks.py）**

```python
def test_index_served(tmp_path, monkeypatch):
    c = make_client(tmp_path, monkeypatch)
    r = c.get("/")
    assert r.status_code == 200
    assert "AI Clip Studio" in r.text
```

- [ ] **Step 2: 跑测试确认失败**

Run: `python3 -m pytest tests/test_api_tasks.py::test_index_served -q`
Expected: FAIL（web/index.html 不存在 → 500/404）

- [ ] **Step 3: 实现**

```html
<!-- web/index.html -->
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>AI Clip Studio · 审核台</title>
  <link rel="stylesheet" href="/files/../styles.css" onerror="this.remove()" />
  <style id="inline-css"></style>
</head>
<body>
  <header>
    <h1>AI Clip Studio</h1>
    <form id="create-form">
      <input id="source-path" placeholder="源视频路径，如 storage/tasks/_uploads/xxx.mp4" size="48" />
      <button type="submit">建任务</button>
    </form>
  </header>
  <main>
    <section id="tasks"><h2>任务</h2><ul id="task-list"></ul></section>
    <section id="detail">
      <div id="segments"></div>
      <div id="player"><video id="preview" controls width="270" height="480"></video></div>
      <div id="meta"></div>
    </section>
  </main>
  <script src="/app.js"></script>
</body>
</html>
```

> 由于 `GET /` 直接返回该文件，`/app.js` 与 `/styles.css` 需各自路由。最简做法：在 `app/api/main.py` 追加两个路由直接返回 `web/app.js` 和 `web/styles.css`（见下方补丁）。

```python
# app/api/main.py 在 create_app 内 index() 之后追加：
    @app.get("/app.js")
    def app_js():
        return FileResponse(os.path.join(ROOT, "web", "app.js"), media_type="application/javascript")

    @app.get("/styles.css")
    def styles_css():
        return FileResponse(os.path.join(ROOT, "web", "styles.css"), media_type="text/css")
```

```javascript
// web/app.js
const API = "/api/clips";
async function jget(u){ return (await fetch(u)).json(); }
async function jpost(u, body){ return (await fetch(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body||{})})).json(); }

async function emit(event, extra){ try{ await jpost(API+"/metrics/events", Object.assign({event}, extra||{})); }catch(e){} }

async function loadTasks(){
  const tasks = await jget(API+"/tasks");
  const ul = document.getElementById("task-list"); ul.innerHTML="";
  tasks.forEach(t=>{
    const li=document.createElement("li");
    li.textContent=`${t.title||t.id} · ${t.status}${t.phase?(" / "+t.phase):""}`;
    li.onclick=()=>openTask(t.id); ul.appendChild(li);
  });
}
async function openTask(id){
  const segs = await jget(`${API}/tasks/${id}/segments`);
  const box=document.getElementById("segments"); box.innerHTML="<h2>高光候选</h2>";
  segs.forEach(s=>{
    const a=(s.assets||[])[0];
    const div=document.createElement("div"); div.className="seg";
    div.innerHTML=`<b>${s.title||"(无标题)"}</b> · 分数 ${s.score??"-"} · ${s.status}<br><small>${s.reason||""}</small>`;
    const keep=document.createElement("button"); keep.textContent="保留";
    keep.onclick=async()=>{ if(a){ await jpost(`${API}/assets/${a.id}/review`,{action:"approve"}); } await emit("clip_kept",{taskId:id,segmentId:s.id}); openTask(id); };
    const del=document.createElement("button"); del.textContent="删除";
    del.onclick=async()=>{ if(a){ await jpost(`${API}/assets/${a.id}/review`,{action:"reject"}); } await emit("clip_rejected",{taskId:id,segmentId:s.id}); openTask(id); };
    div.appendChild(keep); div.appendChild(del);
    if(a&&a.previewUrl){ const p=document.createElement("button"); p.textContent="预览";
      p.onclick=()=>{ document.getElementById("preview").src=a.previewUrl; emit("clip_viewed",{taskId:id,segmentId:s.id}); };
      div.appendChild(p); }
    box.appendChild(div);
  });
}
document.getElementById("create-form").addEventListener("submit", async (e)=>{
  e.preventDefault();
  const p=document.getElementById("source-path").value.trim(); if(!p) return;
  await jpost(API+"/tasks",{sourceVideoPath:p,title:p.split("/").pop()});
  loadTasks();
});
loadTasks(); setInterval(loadTasks, 3000);
```

```css
/* web/styles.css */
body{font-family:system-ui,"PingFang SC",sans-serif;margin:0;color:#1c1c1e;background:#f5f5f7}
header{padding:16px 24px;background:#fff;border-bottom:1px solid #e5e5ea}
header h1{margin:0 0 8px;font-size:20px}
main{display:flex;gap:16px;padding:16px 24px}
#tasks{width:280px} #task-list{list-style:none;padding:0}
#task-list li{padding:8px 10px;background:#fff;border:1px solid #e5e5ea;border-radius:8px;margin-bottom:6px;cursor:pointer}
#detail{flex:1;display:flex;gap:16px}
.seg{background:#fff;border:1px solid #e5e5ea;border-radius:8px;padding:10px;margin-bottom:8px}
.seg button{margin-right:8px;margin-top:6px}
button{cursor:pointer;border:1px solid #0a84ff;background:#0a84ff;color:#fff;border-radius:6px;padding:4px 10px}
button:hover{opacity:.9}
```

> 把 index.html 里 `<link rel="stylesheet" href="/files/../styles.css">` 一行替换为 `<link rel="stylesheet" href="/styles.css" />`（移除占位 onerror 写法），保证样式经 `/styles.css` 路由加载。

- [ ] **Step 4: 跑测试确认通过**

Run: `python3 -m pytest tests/test_api_tasks.py -q`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add web app/api/main.py tests/test_api_tasks.py
git commit -m "feat: 零依赖审核台（建任务/高光列表/预览/保留删除）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 16: 脚本 + 端到端 smoke（Deliverable 1 验收）

**Files:**
- Create: `scripts/check-env.sh`, `scripts/dev.sh`, `scripts/worker-once.sh`, `scripts/smoke.sh`
- Modify: `README.md`（新建，快速开始）

**Interfaces:**
- Consumes: 全部前序模块。
- Produces: 可一键执行的 `scripts/smoke.sh`，完成 §12 全部 7 项验收。

- [ ] **Step 1: 写脚本**

```bash
# scripts/check-env.sh
#!/usr/bin/env bash
set -euo pipefail
echo "== AI Clip Studio 环境检查 =="
command -v python3 >/dev/null && echo "python3: $(python3 --version)" || { echo "缺 python3"; exit 1; }
command -v ffmpeg  >/dev/null && echo "ffmpeg: ok"  || { echo "缺 ffmpeg"; exit 1; }
command -v ffprobe >/dev/null && echo "ffprobe: ok" || { echo "缺 ffprobe"; exit 1; }
python3 -c "import fastapi, uvicorn, pydantic" 2>/dev/null && echo "py 依赖: ok" || echo "py 依赖缺失，请: pip install -e '.[dev]'"
echo "ASR=${ACS_ASR_PROVIDER:-mock} HIGHLIGHT=${ACS_HIGHLIGHT_PROVIDER:-mock}"
```

```bash
# scripts/dev.sh
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export ACS_DB_PATH="${ACS_DB_PATH:-data/acs.db}"
export ACS_STORAGE_DIR="${ACS_STORAGE_DIR:-storage}"
PORT="${ACS_PORT:-8788}"
echo "审核台: http://localhost:${PORT}/  (worker: python3 -m app.worker.main)"
exec python3 -m uvicorn app.api.main:app --host 0.0.0.0 --port "${PORT}"
```

```bash
# scripts/worker-once.sh
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export ACS_DB_PATH="${ACS_DB_PATH:-data/acs.db}"
export ACS_STORAGE_DIR="${ACS_STORAGE_DIR:-storage}"
exec python3 -m app.worker.main --once
```

```bash
# scripts/smoke.sh
#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export ACS_DB_PATH="$(pwd)/data/acs.db"
export ACS_STORAGE_DIR="$(pwd)/storage"
PORT="${ACS_PORT:-8799}"
rm -f "$ACS_DB_PATH"* || true

echo "[1/7] 合成样本"
python3 -c "from app.core import ffmpeg; ffmpeg.make_synth_sample('storage/sample.mp4', 30)"

echo "[2/7] 起 API"
python3 -m uvicorn app.api.main:app --host 127.0.0.1 --port "$PORT" >/tmp/acs_api.log 2>&1 &
API_PID=$!; trap 'kill $API_PID 2>/dev/null || true' EXIT
for i in $(seq 1 30); do curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && break || sleep 0.3; done
curl -sf "http://127.0.0.1:$PORT/health" >/dev/null && echo "  health ok"

echo "[3/7] 建任务"
TID=$(curl -sf -X POST "http://127.0.0.1:$PORT/api/clips/tasks" \
  -H 'Content-Type: application/json' \
  -d "{\"sourceVideoPath\":\"$(pwd)/storage/sample.mp4\",\"title\":\"smoke\",\"clipCount\":4,\"targetDurations\":[10]}" \
  | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
echo "  task=$TID"

echo "[4/7] worker 跑一条"
python3 -m app.worker.main --once

echo "[5/7] 断言 succeeded + 产物"
STATUS=$(curl -sf "http://127.0.0.1:$PORT/api/clips/tasks/$TID" | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
[ "$STATUS" = "succeeded" ] || { echo "  期望 succeeded，实际 $STATUS"; exit 1; }
for f in artifacts/transcript.json artifacts/highlights.json quality.json; do
  test -s "storage/tasks/$TID/$f" || { echo "  缺产物 $f"; exit 1; }; done
echo "  artifacts ok"

echo "[6/7] 预览可访问 + 审核动作"
AID=$(curl -sf "http://127.0.0.1:$PORT/api/clips/tasks/$TID/assets" | python3 -c "import sys,json;d=json.load(sys.stdin);print(next(a['id'] for a in d if a['status']=='preview_ready'))")
PURL=$(curl -sf "http://127.0.0.1:$PORT/api/clips/tasks/$TID/assets" | python3 -c "import sys,json;d=json.load(sys.stdin);print(next(a['previewUrl'] for a in d if a['status']=='preview_ready'))")
curl -sf "http://127.0.0.1:$PORT$PURL" -o /tmp/acs_preview.mp4 && test -s /tmp/acs_preview.mp4 && echo "  预览可下载"
curl -sf -X POST "http://127.0.0.1:$PORT/api/clips/assets/$AID/review" -H 'Content-Type: application/json' -d '{"action":"approve"}' >/dev/null
KEPT=$(curl -sf "http://127.0.0.1:$PORT/api/clips/analytics/summary" | python3 -c "import sys,json;print(json.load(sys.stdin)['kept'])")
[ "$KEPT" -ge 1 ] || { echo "  保留埋点未写入"; exit 1; }
echo "  审核动作 + 埋点 ok"

echo "[7/7] pytest"
python3 -m pytest -q

echo "SMOKE PASS ✅"
```

- [ ] **Step 2: 赋权并跑 smoke 确认失败/通过路径**

Run:
```bash
chmod +x scripts/*.sh
pip install -e '.[dev]'
bash scripts/smoke.sh
```
Expected: 首次若有缺漏会在对应步骤报错；修正后输出 `SMOKE PASS ✅`，且 `pytest` 全绿。

- [ ] **Step 3: 写 README 快速开始**

```markdown
# AI Clip Studio

中文知识口播/访谈长视频 → AI 高光短视频草稿 → 审核保留/导出。设计见 docs/。

## 快速开始
```bash
pip install -e '.[dev]'
bash scripts/check-env.sh
bash scripts/smoke.sh           # 端到端冒烟（mock 驱动 + 真实 ffmpeg）
```
分开运行：`bash scripts/dev.sh`（API，默认 :8788）；另开终端 `bash scripts/worker-once.sh`。
审核台：http://localhost:8788/
```

- [ ] **Step 4: 全量回归**

Run: `python3 -m pytest -q && bash scripts/smoke.sh`
Expected: 全绿 + `SMOKE PASS ✅`

- [ ] **Step 5: 提交**

```bash
git add scripts README.md
git commit -m "feat: 开发/冒烟脚本 + README（Deliverable 1 端到端绿）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review（计划对照 spec）

**Spec 覆盖：**
- §2 技术栈 → Task 1/2/13（FastAPI+uvicorn+pydantic+sqlite）。
- §4 数据模型/状态机 → Task 2(schema)/5(repo)/6(queue 终态守卫)。
- §5 pipeline 11 步 → Task 10/11（visual_track 仅居中；persist_assets 置 ready_for_review）。
- §6 providers mock + 强 schema → Task 4/9。
- §7 artifact 路径 → Task 3/10/11（storage key）。
- §8 API → Task 13/14（前缀 /api/clips；错误码 400 文案用 errors）。
- §9 审核台 → Task 15。
- §10 评测 → 不在 Deliverable 1（spec §12 明确评测属后续 2–3，已在「后续步骤」标注）。
- §11 错误码 → Task 1（集中 errors.py）+ 各 step 抛出。
- §12 Deliverable 1 验收 7 项 → Task 16 smoke 全覆盖。
- §13 测试 → 各任务 TDD + Task 11/12 集成 + Task 16 回归。

**占位扫描：** 无 TBD/TODO；每个代码步骤含完整代码。

**类型一致性：** `Ctx` 字段、`Repo` 方法名、`get_providers` 返回 key（asr/highlight/packaging/crop）、`LocalStorage.key/path/public_url`、错误码字符串在各任务间一致；`build_clip_vtt(transcript,start_ms,end_ms)` 签名一致；asset 状态 `preview_ready` 一致。

> 评测（eval gate / 10 条样本）按既定节奏在 Deliverable 2–3 落地，不在本计划范围；本计划交付物严格等于 spec §12 的薄垂直切片。

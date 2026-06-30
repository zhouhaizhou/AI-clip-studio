# AI Clip Studio · Deliverable 3（可交付部分：Claude 高光/打包 adapter + 离线评测框架）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans。Steps 用 `- [ ]` 跟踪。

**Goal:** 接入真实 Claude 高光/打包 provider（官方 anthropic SDK，behind 既有接口，默认仍 mock，单测用 fake client 零 key），并建立离线评测框架（scoring/run_eval/gate + 合成样本）。真实 `Acceptance@10` 数字留待有真实素材 + key 时一键跑。

**Architecture:** `ClaudeHighlight`/`ClaudePackaging` 实现既有 `HighlightProvider`/`PackagingProvider`，懒加载 `anthropic.Anthropic()`，用 `output_config.format`(json_schema) 约束输出 + `thinking:{type:"adaptive"}`，复用 `validate_highlights` 做 schema 校验（不过抛 `LLM_SCHEMA_INVALID`，自动重试一次），暴露 `last_usage` 供 step 记真实 token/成本。评测框架读各样本预存的 `human_highlights.json`/`ai_highlights.json`，按 IoU 匹配算 Acceptance@10/Recall@10/UsefulClipsPerHour/BoundaryDelta，`gate.py` 低于门槛退出码非 0。

**Tech Stack:** 既有栈 + 可选 `anthropic`(官方 SDK) + stdlib 评测。

## Global Constraints

- 默认 `ACS_HIGHLIGHT_PROVIDER=mock` / `ACS_PACKAGING_PROVIDER=mock`，smoke 仍离线全绿。
- Claude 调用：model `claude-opus-4-8`（默认，可 env 覆盖）；`anthropic` 懒加载（mock 路径零新依赖）；单测用 fake client，禁止真实联网/下载。
- 高光输出经既有 `app.core.schemas.validate_highlights`（不过抛 `LLM_SCHEMA_INVALID`）；adapter 内自动重试一次。
- 评测门槛（文档07 §4）：`Acceptance@10 ≥ 0.30`、`UsefulClipsPerHour ≥ 3`、`Recall@10 ≥ 0.40`、`BoundaryDelta ≤ 8s`。
- TDD：先失败测试→实现→通过→提交；提交信息中文 + `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`。pytest 一律不接 `| tail`（避免掩盖退出码）。

## 文件结构（D3 增量）

```
app/worker/providers/claude_highlight.py    # ClaudeHighlight
app/worker/providers/claude_packaging.py     # ClaudePackaging
app/worker/providers/__init__.py             # 工厂加 claude 分支
app/worker/steps/__init__.py                 # analyze_highlights 记真实 token/成本
app/core/pricing.py                          # 模型单价 + cost()
pyproject.toml                               # optional-deps 加 llm = [anthropic]
evals/__init__.py  evals/scoring.py  evals/run_eval.py  evals/gate.py
evals/dataset/samples/sample_synthetic_01/{source_meta,human_highlights,ai_highlights}.json
tests/{test_claude_providers,test_pricing,test_eval_scoring,test_eval_run}.py
README.md
```

---

### Task 1: Claude 高光/打包 adapter + 工厂 + 单价 + token 记账

**Files:**
- Create: `app/worker/providers/claude_highlight.py`, `app/worker/providers/claude_packaging.py`, `app/core/pricing.py`
- Modify: `app/worker/providers/__init__.py`, `app/worker/steps/__init__.py`, `pyproject.toml`
- Test: `tests/test_claude_providers.py`, `tests/test_pricing.py`

**Interfaces:**
- `pricing.PRICES: dict[model -> (in_per_m, out_per_m)]`；`pricing.cost(model, input_tokens, output_tokens) -> float`（None token → 0.0）。
- `ClaudeHighlight(model="claude-opus-4-8")`，`name="claude"`，`prompt_version="claude-hl-v1"`，`detect(...) -> list[HighlightCandidate]`，`last_usage: Optional[dict]`；`_client()` 懒加载 `anthropic.Anthropic()`；输出经 `validate_highlights`，失败重试一次。
- `ClaudePackaging(model="claude-opus-4-8")`，`name="claude"`，`generate(...) -> list[dict]`，`last_usage`。
- `get_providers`：`ACS_HIGHLIGHT_PROVIDER=claude` → ClaudeHighlight；`ACS_PACKAGING_PROVIDER=claude` → ClaudePackaging。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_pricing.py
from app.core import pricing

def test_cost_opus():
    c = pricing.cost("claude-opus-4-8", 1_000_000, 1_000_000)
    assert abs(c - (5.0 + 25.0)) < 1e-6

def test_cost_none_tokens():
    assert pricing.cost("claude-opus-4-8", None, None) == 0.0

def test_cost_unknown_model():
    assert pricing.cost("nope", 1000, 1000) == 0.0
```

```python
# tests/test_claude_providers.py
import json
from app.core.config import load_config
from app.core.schemas import Transcript, TopicSegment
from app.worker.providers.claude_highlight import ClaudeHighlight
from app.worker.providers.claude_packaging import ClaudePackaging
from app.worker import providers


class _Block:
    type = "text"
    def __init__(self, text): self.text = text

class _Usage:
    input_tokens = 120
    output_tokens = 60

class _Resp:
    def __init__(self, text):
        self.content = [_Block(text)]
        self.usage = _Usage()

class _Msgs:
    def __init__(self, text): self._text = text
    def create(self, **kw): return _Resp(self._text)

class _Client:
    def __init__(self, text): self.messages = _Msgs(text)


def _transcript():
    return Transcript(language="zh-CN", provider="mock", segments=[
        {"id": f"s{i}", "text": f"第{i}句观点。", "start_ms": i*5000, "end_ms": (i+1)*5000}
        for i in range(8)])


def test_claude_highlight_parses_and_validates(monkeypatch):
    hl = ClaudeHighlight()
    payload = {"highlights": [{
        "start_ms": 0, "end_ms": 30000, "title": "标题", "hook": "钩子",
        "transcript_text": "...", "score": 82.0, "reason": "理由",
        "type": "knowledge", "tags": ["观点"], "risks": []}]}
    monkeypatch.setattr(hl, "_client", lambda: _Client(json.dumps(payload, ensure_ascii=False)))
    t = _transcript()
    topics = [TopicSegment(id="t0", start_ms=0, end_ms=40000, text="x", summary="s", keywords=["k"])]
    out = hl.detect(t, topics, "knowledge", clip_count=5, duration_range=(20000, 90000))
    assert len(out) == 1 and out[0].score == 82.0
    assert hl.last_usage["input_tokens"] == 120

def test_claude_highlight_retries_once_then_raises(monkeypatch):
    from app.core.errors import AcsError
    hl = ClaudeHighlight()
    monkeypatch.setattr(hl, "_client", lambda: _Client('{"highlights": [{"bad": 1}]}'))
    import pytest
    with pytest.raises(AcsError) as e:
        hl.detect(_transcript(), [], "knowledge", clip_count=5, duration_range=(20000, 90000))
    assert e.value.code == "LLM_SCHEMA_INVALID"

def test_claude_packaging(monkeypatch):
    pk = ClaudePackaging()
    payload = {"variants": [{"title": "T", "hook": "H", "cover_text": "C",
                             "recommendation": "R", "tags": ["a"], "risk_level": "low"}]}
    monkeypatch.setattr(pk, "_client", lambda: _Client(json.dumps(payload, ensure_ascii=False)))
    from app.core.schemas import HighlightCandidate
    hc = HighlightCandidate(start_ms=0, end_ms=30000, title="t", hook="h",
                            transcript_text="...", score=70, reason="r", type="knowledge", tags=["a"])
    out = pk.generate(hc, "...")
    assert out[0]["title"] == "T" and pk.last_usage["output_tokens"] == 60

def test_factory_selects_claude(monkeypatch):
    monkeypatch.setenv("ACS_HIGHLIGHT_PROVIDER", "claude")
    monkeypatch.setenv("ACS_PACKAGING_PROVIDER", "claude")
    p = providers.get_providers(load_config())
    assert p["highlight"].__class__.__name__ == "ClaudeHighlight"
    assert p["packaging"].__class__.__name__ == "ClaudePackaging"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_pricing.py tests/test_claude_providers.py -q ; echo "exit=$?"`
Expected: FAIL（ModuleNotFoundError）

- [ ] **Step 3: 实现**

```python
# app/core/pricing.py
# 单价：每 1M token 美元（claude-api skill 当前表）
PRICES = {
    "claude-opus-4-8": (5.0, 25.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}

def cost(model: str, input_tokens, output_tokens) -> float:
    if not model or model not in PRICES or input_tokens is None or output_tokens is None:
        return 0.0
    pin, pout = PRICES[model]
    return (input_tokens / 1_000_000) * pin + (output_tokens / 1_000_000) * pout
```

```python
# app/worker/providers/claude_highlight.py
import json
from typing import Optional
from app.core.errors import AcsError
from app.core.schemas import validate_highlights
from app.worker.providers.base import HighlightProvider

_HL_ITEM = {
    "type": "object",
    "properties": {
        "start_ms": {"type": "integer"}, "end_ms": {"type": "integer"},
        "title": {"type": "string"}, "hook": {"type": "string"},
        "transcript_text": {"type": "string"}, "score": {"type": "number"},
        "reason": {"type": "string"}, "type": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "risks": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["start_ms", "end_ms", "title", "hook", "transcript_text",
                "score", "reason", "type", "tags", "risks"],
    "additionalProperties": False,
}
_HL_SCHEMA = {
    "type": "object",
    "properties": {"highlights": {"type": "array", "items": _HL_ITEM}},
    "required": ["highlights"],
    "additionalProperties": False,
}

_SYSTEM = (
    "你是中文短视频选题编辑。从长视频转写里挑出能独立发布的高光片段，"
    "不要找摘要。每条要有前3秒钩子、清晰观点、可复述结论；不确定就给低分，不硬凑数量；"
    "标题不得编造视频没表达的观点；起止点尽量落在句子边界，不卡半句。"
)


class ClaudeHighlight(HighlightProvider):
    name = "claude"
    prompt_version = "claude-hl-v1"

    def __init__(self, model: str = "claude-opus-4-8"):
        self.model = model
        self._c = None
        self.last_usage: Optional[dict] = None

    def _client(self):
        if self._c is None:
            import anthropic
            self._c = anthropic.Anthropic()
        return self._c

    def _build_prompt(self, transcript, topic_segments, content_type, clip_count, duration_range):
        lo, hi = duration_range
        lines = [f"[{s.start_ms}-{s.end_ms}] {s.text}" for s in transcript.segments]
        return (
            f"内容类型: {content_type}\n"
            f"目标片段数: 最多 {clip_count}\n"
            f"单条时长范围(ms): {lo}-{hi}\n"
            f"转写(每行 [起ms-止ms] 文本):\n" + "\n".join(lines) +
            "\n\n输出 JSON: {\"highlights\": [...]}，每条含 "
            "start_ms,end_ms,title,hook,transcript_text,score(0-100),reason,type,tags,risks。"
        )

    def _call(self, prompt):
        resp = self._client().messages.create(
            model=self.model,
            max_tokens=16000,
            thinking={"type": "adaptive"},
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"format": {"type": "json_schema", "schema": _HL_SCHEMA}},
        )
        text = next(b.text for b in resp.content if getattr(b, "type", None) == "text")
        u = getattr(resp, "usage", None)
        self.last_usage = {"input_tokens": getattr(u, "input_tokens", None),
                           "output_tokens": getattr(u, "output_tokens", None)} if u else None
        return json.loads(text).get("highlights", [])

    def _snap(self, transcript, items):
        bounds = sorted({s.start_ms for s in transcript.segments} |
                        {s.end_ms for s in transcript.segments})
        if not bounds:
            return items
        def nearest(v):
            return min(bounds, key=lambda b: abs(b - v))
        for it in items:
            it["start_ms"] = nearest(it["start_ms"])
            it["end_ms"] = max(nearest(it["end_ms"]), it["start_ms"] + 1)
        return items

    def detect(self, transcript, topic_segments, content_type, clip_count, duration_range):
        prompt = self._build_prompt(transcript, topic_segments, content_type, clip_count, duration_range)
        last_err = None
        for _ in range(2):  # 自动重试一次
            try:
                raw = self._call(prompt)
                return validate_highlights(self._snap(transcript, raw))
            except AcsError as e:
                if e.code != "LLM_SCHEMA_INVALID":
                    raise
                last_err = e
        raise last_err
```

```python
# app/worker/providers/claude_packaging.py
import json
from typing import Optional
from app.worker.providers.base import PackagingProvider

_VAR_ITEM = {
    "type": "object",
    "properties": {
        "title": {"type": "string"}, "hook": {"type": "string"},
        "cover_text": {"type": "string"}, "recommendation": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "risk_level": {"type": "string"},
    },
    "required": ["title", "hook", "cover_text", "recommendation", "tags", "risk_level"],
    "additionalProperties": False,
}
_PKG_SCHEMA = {
    "type": "object",
    "properties": {"variants": {"type": "array", "items": _VAR_ITEM}},
    "required": ["variants"],
    "additionalProperties": False,
}

_SYSTEM = (
    "你是中文短视频运营。基于给定高光片段，写出适合竖屏发布的标题、前3秒钩子、"
    "封面文案(<=12字)、一句推荐语、标签和风险等级(low/mid/high)。不得编造片段没有的信息。"
)


class ClaudePackaging(PackagingProvider):
    name = "claude"
    prompt_version = "claude-pkg-v1"

    def __init__(self, model: str = "claude-opus-4-8"):
        self.model = model
        self._c = None
        self.last_usage: Optional[dict] = None

    def _client(self):
        if self._c is None:
            import anthropic
            self._c = anthropic.Anthropic()
        return self._c

    def generate(self, candidate, transcript_text, platform_style=None, variants=1):
        prompt = (
            f"片段标题候选: {candidate.title}\n钩子候选: {candidate.hook}\n"
            f"平台风格: {platform_style or '通用'}\n变体数: {variants}\n"
            f"片段转写: {transcript_text[:1200]}\n"
            "输出 JSON: {\"variants\": [...]}。"
        )
        resp = self._client().messages.create(
            model=self.model,
            max_tokens=4000,
            thinking={"type": "adaptive"},
            system=_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"format": {"type": "json_schema", "schema": _PKG_SCHEMA}},
        )
        text = next(b.text for b in resp.content if getattr(b, "type", None) == "text")
        u = getattr(resp, "usage", None)
        self.last_usage = {"input_tokens": getattr(u, "input_tokens", None),
                           "output_tokens": getattr(u, "output_tokens", None)} if u else None
        return json.loads(text).get("variants", [])
```

```python
# app/worker/providers/__init__.py 替换 get_providers
from app.worker.providers.asr import MockAsr
from app.worker.providers.highlight import MockHighlight
from app.worker.providers.packaging import MockPackaging
from app.worker.providers.crop import CenterCrop


def get_providers(config) -> dict:
    if config.asr_provider == "whisper":
        from app.worker.providers.whisper import WhisperAsr
        asr = WhisperAsr(getattr(config, "whisper_model_size", "base"))
    else:
        asr = MockAsr()

    if config.highlight_provider == "claude":
        from app.worker.providers.claude_highlight import ClaudeHighlight
        highlight = ClaudeHighlight()
    else:
        highlight = MockHighlight()

    if config.packaging_provider == "claude":
        from app.worker.providers.claude_packaging import ClaudePackaging
        packaging = ClaudePackaging()
    else:
        packaging = MockPackaging()

    return {"asr": asr, "highlight": highlight, "packaging": packaging, "crop": CenterCrop()}
```

```python
# app/worker/steps/__init__.py  —  analyze_highlights 末尾的 record_prompt_run 替换为真实记账
# 把原来的：
#   ctx.repo.record_prompt_run(ctx.task_id, "analyze_highlights", hp.name, "mock",
#                              hp.prompt_version, None, None, None, 0.0)
# 替换为：
    from app.core import pricing
    usage = getattr(hp, "last_usage", None)
    in_tok = usage.get("input_tokens") if usage else None
    out_tok = usage.get("output_tokens") if usage else None
    model = getattr(hp, "model", "mock")
    ctx.repo.record_prompt_run(ctx.task_id, "analyze_highlights", hp.name, model,
                               hp.prompt_version, None, in_tok, out_tok,
                               pricing.cost(model, in_tok, out_tok))
```

```toml
# pyproject.toml [project.optional-dependencies] 追加
llm = ["anthropic>=0.69"]
```

- [ ] **Step 4: 跑测试确认通过 + 全量回归**

Run: `./.venv/bin/python -m pytest tests/test_pricing.py tests/test_claude_providers.py -q ; echo "exit=$?"`
Expected: PASS（exit=0）
Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿（mock pipeline 未受影响）

- [ ] **Step 5: 提交**

```bash
git add app/worker/providers/claude_highlight.py app/worker/providers/claude_packaging.py \
        app/core/pricing.py app/worker/providers/__init__.py app/worker/steps/__init__.py \
        pyproject.toml tests/test_pricing.py tests/test_claude_providers.py
git commit -m "feat: Claude 高光/打包 adapter（output_config.format+adaptive）+ 单价记账（默认仍 mock）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: 评测 scoring（IoU 匹配 + 指标）

**Files:**
- Create: `evals/__init__.py`, `evals/scoring.py`
- Test: `tests/test_eval_scoring.py`

**Interfaces:**
- `scoring.iou(a, b) -> float`（a,b 为 `{start_ms,end_ms}` 或对象；按时间区间）。
- `scoring.match(ai: list, human: list, thr=0.3) -> list[tuple(ai_idx, human_idx, iou)]`（贪心，按 iou 降序，一对一）。
- `scoring.acceptance_at_k(ai, human, k=10, thr=0.3) -> float`（top-k AI 中匹配到人工高光的比例 / min(k,len(ai))）。
- `scoring.recall_at_k(ai, human, k=10, thr=0.3) -> float`（人工高光被 top-k AI 覆盖的比例）。
- `scoring.boundary_delta(ai, human, thr=0.3) -> float`（匹配对的平均 |Δstart|+|Δend| 的一半，单位秒；无匹配返回 0）。
- `scoring.useful_clips_per_hour(matched_count, source_seconds) -> float`。

- [ ] **Step 1: 写失败测试**

```python
# tests/test_eval_scoring.py
from evals import scoring

AI = [{"start_ms": 0, "end_ms": 30000}, {"start_ms": 60000, "end_ms": 90000},
      {"start_ms": 200000, "end_ms": 230000}]
HUMAN = [{"start_ms": 2000, "end_ms": 31000}, {"start_ms": 61000, "end_ms": 89000}]

def test_iou():
    assert scoring.iou({"start_ms": 0, "end_ms": 100}, {"start_ms": 50, "end_ms": 150}) > 0.3
    assert scoring.iou({"start_ms": 0, "end_ms": 100}, {"start_ms": 200, "end_ms": 300}) == 0.0

def test_match_and_metrics():
    m = scoring.match(AI, HUMAN, thr=0.3)
    assert len(m) == 2
    assert abs(scoring.acceptance_at_k(AI, HUMAN, k=10) - (2 / 3)) < 1e-6
    assert scoring.recall_at_k(AI, HUMAN, k=10) == 1.0
    assert scoring.boundary_delta(AI, HUMAN) <= 2.0  # 秒

def test_useful_per_hour():
    assert abs(scoring.useful_clips_per_hour(3, 3600) - 3.0) < 1e-6
    assert scoring.useful_clips_per_hour(0, 0) == 0.0
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_eval_scoring.py -q ; echo "exit=$?"`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# evals/__init__.py
# 空文件
```

```python
# evals/scoring.py
def _se(x):
    if isinstance(x, dict):
        return x["start_ms"], x["end_ms"]
    return x.start_ms, x.end_ms


def iou(a, b) -> float:
    a0, a1 = _se(a)
    b0, b1 = _se(b)
    inter = max(0, min(a1, b1) - max(a0, b0))
    union = (a1 - a0) + (b1 - b0) - inter
    return inter / union if union > 0 else 0.0


def match(ai: list, human: list, thr: float = 0.3):
    pairs = []
    for i, a in enumerate(ai):
        for j, h in enumerate(human):
            v = iou(a, h)
            if v >= thr:
                pairs.append((v, i, j))
    pairs.sort(reverse=True)
    used_ai, used_h, out = set(), set(), []
    for v, i, j in pairs:
        if i in used_ai or j in used_h:
            continue
        used_ai.add(i)
        used_h.add(j)
        out.append((i, j, v))
    return out


def acceptance_at_k(ai: list, human: list, k: int = 10, thr: float = 0.3) -> float:
    top = ai[:k]
    if not top:
        return 0.0
    matched_ai = {i for (i, _, _) in match(top, human, thr)}
    return len(matched_ai) / min(k, len(ai))


def recall_at_k(ai: list, human: list, k: int = 10, thr: float = 0.3) -> float:
    if not human:
        return 0.0
    matched_h = {j for (_, j, _) in match(ai[:k], human, thr)}
    return len(matched_h) / len(human)


def boundary_delta(ai: list, human: list, thr: float = 0.3) -> float:
    m = match(ai, human, thr)
    if not m:
        return 0.0
    total = 0.0
    for i, j, _ in m:
        a0, a1 = _se(ai[i])
        h0, h1 = _se(human[j])
        total += (abs(a0 - h0) + abs(a1 - h1)) / 2.0
    return (total / len(m)) / 1000.0  # ms -> 秒


def useful_clips_per_hour(matched_count: int, source_seconds: float) -> float:
    if not source_seconds:
        return 0.0
    return matched_count / (source_seconds / 3600.0)
```

- [ ] **Step 4: 跑测试确认通过**

Run: `./.venv/bin/python -m pytest tests/test_eval_scoring.py -q ; echo "exit=$?"`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add evals/__init__.py evals/scoring.py tests/test_eval_scoring.py
git commit -m "feat: 离线评测 scoring（IoU 匹配 + Acceptance/Recall/BoundaryDelta）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: 评测 run + gate + 合成样本

**Files:**
- Create: `evals/run_eval.py`, `evals/gate.py`,
  `evals/dataset/samples/sample_synthetic_01/{source_meta,human_highlights,ai_highlights}.json`
- Test: `tests/test_eval_run.py`

**Interfaces:**
- `run_eval.run(dataset_dir) -> dict`（遍历样本子目录，读三份 json，按 source_meta.duration_ms 求每样本指标，聚合返回 `{samples:[...], aggregate:{Acceptance@10,Recall@10,UsefulClipsPerHour,BoundaryDelta,sample_count}}`）。
- `gate.evaluate(aggregate) -> dict`（返回 `{passed:bool, failures:[...]}`，门槛见 Global Constraints）。
- `gate.main(dataset_dir)`（跑 run + evaluate，打印，passed→exit 0 否则 1）。

- [ ] **Step 1: 写合成样本 + 失败测试**

```json
// evals/dataset/samples/sample_synthetic_01/source_meta.json
{ "sample_id": "sample_synthetic_01", "duration_ms": 3600000, "category": "knowledge", "lang": "zh-CN" }
```

```json
// evals/dataset/samples/sample_synthetic_01/human_highlights.json
[
  { "start_ms": 120000, "end_ms": 165000, "title": "为什么第一步最难", "type": "knowledge", "publishable": true },
  { "start_ms": 600000, "end_ms": 648000, "title": "复利的反直觉", "type": "knowledge", "publishable": true },
  { "start_ms": 1800000, "end_ms": 1840000, "title": "如何收敛选择", "type": "knowledge", "publishable": true }
]
```

```json
// evals/dataset/samples/sample_synthetic_01/ai_highlights.json
[
  { "start_ms": 122000, "end_ms": 166000, "title": "第一步为什么难", "score": 88 },
  { "start_ms": 602000, "end_ms": 647000, "title": "复利反直觉", "score": 81 },
  { "start_ms": 900000, "end_ms": 930000, "title": "一个跑题片段", "score": 60 }
]
```

```python
# tests/test_eval_run.py
import os
from evals import run_eval, gate

DATASET = os.path.join(os.path.dirname(os.path.dirname(__file__)), "evals", "dataset", "samples")

def test_run_eval_aggregate():
    r = run_eval.run(DATASET)
    agg = r["aggregate"]
    assert agg["sample_count"] >= 1
    assert 0.0 <= agg["Acceptance@10"] <= 1.0
    assert agg["Recall@10"] >= 0.5  # 合成样本 2/3 命中

def test_gate_pass_and_fail():
    good = {"Acceptance@10": 0.4, "Recall@10": 0.5, "UsefulClipsPerHour": 3.0, "BoundaryDelta": 5.0}
    bad = {"Acceptance@10": 0.1, "Recall@10": 0.2, "UsefulClipsPerHour": 1.0, "BoundaryDelta": 20.0}
    assert gate.evaluate(good)["passed"] is True
    res = gate.evaluate(bad)
    assert res["passed"] is False and res["failures"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_eval_run.py -q ; echo "exit=$?"`
Expected: FAIL

- [ ] **Step 3: 实现**

```python
# evals/run_eval.py
import json
import os
from evals import scoring


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _sample_metrics(sample_dir):
    meta = _load(os.path.join(sample_dir, "source_meta.json"))
    human = _load(os.path.join(sample_dir, "human_highlights.json"))
    ai = _load(os.path.join(sample_dir, "ai_highlights.json"))
    matched = len(scoring.match(ai[:10], human))
    dur_s = meta.get("duration_ms", 0) / 1000.0
    return {
        "sample_id": meta.get("sample_id", os.path.basename(sample_dir)),
        "Acceptance@10": scoring.acceptance_at_k(ai, human),
        "Recall@10": scoring.recall_at_k(ai, human),
        "BoundaryDelta": scoring.boundary_delta(ai, human),
        "UsefulClipsPerHour": scoring.useful_clips_per_hour(matched, dur_s),
    }


def run(dataset_dir) -> dict:
    samples = []
    for name in sorted(os.listdir(dataset_dir)):
        sd = os.path.join(dataset_dir, name)
        if os.path.isdir(sd) and os.path.exists(os.path.join(sd, "source_meta.json")):
            samples.append(_sample_metrics(sd))
    if not samples:
        return {"samples": [], "aggregate": {"sample_count": 0}}
    keys = ["Acceptance@10", "Recall@10", "BoundaryDelta", "UsefulClipsPerHour"]
    agg = {k: sum(s[k] for s in samples) / len(samples) for k in keys}
    agg["sample_count"] = len(samples)
    return {"samples": samples, "aggregate": agg}
```

```python
# evals/gate.py
import json
import sys
from evals import run_eval

THRESHOLDS = {
    "Acceptance@10": (">=", 0.30),
    "UsefulClipsPerHour": (">=", 3.0),
    "Recall@10": (">=", 0.40),
    "BoundaryDelta": ("<=", 8.0),
}


def evaluate(aggregate: dict) -> dict:
    failures = []
    for metric, (op, thr) in THRESHOLDS.items():
        v = aggregate.get(metric)
        if v is None:
            failures.append(f"{metric} 缺失")
            continue
        ok = (v >= thr) if op == ">=" else (v <= thr)
        if not ok:
            failures.append(f"{metric}={v:.3f} 未达 {op}{thr}")
    return {"passed": not failures, "failures": failures}


def main(dataset_dir):
    report = run_eval.run(dataset_dir)
    res = evaluate(report["aggregate"])
    print(json.dumps({"aggregate": report["aggregate"], **res}, ensure_ascii=False, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else "evals/dataset/samples"
    sys.exit(main(d))
```

- [ ] **Step 4: 跑测试确认通过**

Run: `./.venv/bin/python -m pytest tests/test_eval_run.py -q ; echo "exit=$?"`
Expected: PASS

- [ ] **Step 5: 提交**

```bash
git add evals/run_eval.py evals/gate.py evals/dataset tests/test_eval_run.py
git commit -m "feat: 评测 run+gate + 合成样本（门槛低于阈值退出码非0）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: README + 全量回归 + smoke

**Files:**
- Modify: `README.md`

- [ ] **Step 1: README 追加 Claude + 评测说明**

```markdown
## 真实 Claude 高光/打包

默认 mock。启用真实 Claude（官方 anthropic SDK）：

```bash
.venv/bin/pip install -e '.[llm]'
export ANTHROPIC_API_KEY=sk-ant-...
export ACS_HIGHLIGHT_PROVIDER=claude
export ACS_PACKAGING_PROVIDER=claude
```
默认 model `claude-opus-4-8`，结构化输出经 JSON schema 约束 + adaptive thinking，schema 不过自动重试一次。

## 离线评测

```bash
.venv/bin/python -m evals.gate evals/dataset/samples
```
指标 Acceptance@10/Recall@10/UsefulClipsPerHour/BoundaryDelta，低于门槛退出码非 0。
样本目录每条放 source_meta/human_highlights/ai_highlights.json。当前为 1 条合成样本占位；
真实 10 条中文样本（5 口播 + 3 访谈 + 2 直播）需补真实素材 + 人工标注后才能得到有意义的 Acceptance@10。
```

- [ ] **Step 2: 全量回归 + smoke**

Run: `./.venv/bin/python -m pytest -q ; echo "exit=$?"`
Expected: 全绿
Run: `bash scripts/smoke.sh >/tmp/acs_smoke.log 2>&1; echo "smoke_exit=$?"; tail -1 /tmp/acs_smoke.log`
Expected: `smoke_exit=0` 且 `SMOKE PASS ✅`

- [ ] **Step 3: 提交**

```bash
git add README.md
git commit -m "docs: 真实 Claude 高光/打包 + 离线评测说明

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

- spec §10/§14 D3「真实 Claude 高光/打包 + eval gate + 评估集」可交付部分 → Task 1（adapter）+ Task 2/3（评测框架）。真实 Acceptance@10 数字 gated on 真实素材+key，已在 README 标注。
- 不破坏 D1/D2：默认 mock 路径零新依赖；Claude/anthropic 懒加载；smoke 在 Task 4 回归。
- 占位扫描：无 TBD（合成样本是有意占位，已说明）。
- 类型一致：`ClaudeHighlight.detect`/`ClaudePackaging.generate` 匹配既有 provider 接口；`validate_highlights` 复用；`get_providers` 仍返回 asr/highlight/packaging/crop；scoring 区间用 `{start_ms,end_ms}`，与 schemas 一致。
- claude-api 合规：官方 anthropic SDK、`claude-opus-4-8`、`output_config.format`、adaptive thinking、token 经 `usage` 记账。

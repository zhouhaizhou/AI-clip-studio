# AI Clip Studio · Deliverable 2（真实中文 ASR + 中文断句质量）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans（或 subagent-driven-development）。Steps 用 `- [ ]` 跟踪。

**Goal:** 在 Deliverable 1 之上接入真实 faster-whisper 中文 ASR provider（adapter 可切换，默认仍 mock），并提升中文字幕断句质量；smoke 保持离线全绿，真实模型跑通由 env 开关 + 真实素材触发。

**Architecture:** `WhisperAsr` 实现既有 `AsrProvider` 接口，懒加载 faster-whisper（默认 mock 路径零新依赖）；`get_providers` 按 `ACS_ASR_PROVIDER=whisper` 选择。中文断句改为标点优先 + 每屏字数上限。单测用 fake 模型，不下载权重；真实集成测试 env-gated + 默认 skip。

**Tech Stack:** 既有栈 + 可选 `faster-whisper`（CTranslate2）。

## Global Constraints

- 不破坏 Deliverable 1：`bash scripts/smoke.sh` 仍 SMOKE PASS，默认 `ACS_ASR_PROVIDER=mock` 零外部依赖。
- `WhisperAsr` 输出必须经既有 `Transcript`/`TranscriptSegment`/`TranscriptWord` schema；中文 language 归一为 `zh`。
- 单元测试不得下载模型权重（用 fake 模型注入）。真实模型测试用 `ACS_RUN_WHISPER=1` 显式开启，否则 skip。
- TDD：先失败测试→实现→通过→提交；提交信息中文 + `Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>`。

## 文件结构（Deliverable 2 增量）

```
app/worker/providers/whisper.py     # 新增 WhisperAsr
app/worker/providers/__init__.py    # 工厂加 whisper 分支
app/core/config.py                  # 加 whisper_model_size
app/core/subtitles.py               # chinese_line_break 标点优先
pyproject.toml                      # optional-deps 加 asr = [faster-whisper]
tests/test_whisper_provider.py      # 新增（fake 模型映射 + env-gated 真实）
tests/test_subtitles.py             # 追加断句质量用例
README.md                           # 真实 ASR 开启说明
```

---

### Task 1: 中文断句质量（标点优先）

**Files:**
- Modify: `app/core/subtitles.py`（`chinese_line_break`）
- Test: `tests/test_subtitles.py`（追加）

**Interfaces:**
- Produces: `chinese_line_break(text, max_chars=16) -> list[str]`——优先在中文标点（，。！？；、,.!?;）后断行；任一行不超过 max_chars；行内不保留首尾标点空白；保证 `"".join(去标点无关)` 字符顺序不变（标点保留在行尾）。

- [ ] **Step 1: 追加失败测试**

```python
# tests/test_subtitles.py 追加
def test_line_break_prefers_punctuation():
    lines = subtitles.chinese_line_break("第一点很重要，第二点也关键。", max_chars=16)
    assert lines[0].endswith("，")
    assert all(len(l) <= 16 for l in lines)

def test_line_break_hard_wrap_when_no_punct():
    lines = subtitles.chinese_line_break("一二三四五六七八九十一二三四五六七八", max_chars=8)
    assert all(len(l) <= 8 for l in lines)
    assert "".join(lines) == "一二三四五六七八九十一二三四五六七八"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_subtitles.py -q`
Expected: `test_line_break_prefers_punctuation` FAIL（首行不以 `，` 结尾）

- [ ] **Step 3: 实现**

```python
# app/core/subtitles.py 替换 chinese_line_break
_PUNCT = "，。！？；、,.!?;"

def chinese_line_break(text: str, max_chars: int = 16):
    text = text.strip()
    if not text:
        return [""]
    lines = []
    cur = ""
    for ch in text:
        cur += ch
        if len(cur) >= max_chars:
            lines.append(cur)
            cur = ""
        elif ch in _PUNCT and len(cur) >= max(2, max_chars // 2):
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    return lines or [""]
```

- [ ] **Step 4: 跑测试确认通过**

Run: `./.venv/bin/python -m pytest tests/test_subtitles.py -q`
Expected: PASS（4 passed）

- [ ] **Step 5: 提交**

```bash
git add app/core/subtitles.py tests/test_subtitles.py
git commit -m "feat: 中文字幕断句改为标点优先

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: WhisperAsr adapter + 工厂接线 + 配置

**Files:**
- Create: `app/worker/providers/whisper.py`
- Modify: `app/worker/providers/__init__.py`, `app/core/config.py`, `pyproject.toml`
- Test: `tests/test_whisper_provider.py`

**Interfaces:**
- Consumes: `AsrProvider`、`Transcript/TranscriptSegment/TranscriptWord`。
- Produces:
  - `WhisperAsr(model_size="base", device="cpu", compute_type="int8")`，`name="faster-whisper"`，`transcribe(audio_path, duration_ms, language="zh-CN", need_word_timestamps=True) -> Transcript`；`_load()` 懒加载 `faster_whisper.WhisperModel`（仅真实调用时 import）。
  - `config.Config.whisper_model_size`（env `ACS_WHISPER_MODEL`，默认 `base`）。
  - `get_providers`：`ACS_ASR_PROVIDER=whisper` → `WhisperAsr(config.whisper_model_size)`，否则 `MockAsr`。

- [ ] **Step 1: 写失败测试（fake 模型，零下载）**

```python
# tests/test_whisper_provider.py
import os
import pytest
from app.core.schemas import Transcript
from app.worker.providers.whisper import WhisperAsr


class _W:
    def __init__(self, word, start, end, prob=0.9):
        self.word, self.start, self.end, self.probability = word, start, end, prob

class _Seg:
    def __init__(self, text, start, end, words):
        self.text, self.start, self.end, self.words = text, start, end, words

class _Info:
    language = "zh"

class _FakeModel:
    def transcribe(self, audio_path, language=None, word_timestamps=False):
        seg = _Seg(" 你好世界。", 0.0, 1.5,
                   [_W("你好", 0.0, 0.8), _W("世界", 0.8, 1.5)] if word_timestamps else None)
        return [seg], _Info()


def test_whisper_maps_to_transcript(monkeypatch):
    asr = WhisperAsr(model_size="base")
    monkeypatch.setattr(asr, "_load", lambda: _FakeModel())
    t = asr.transcribe("x.wav", duration_ms=1500, language="zh-CN", need_word_timestamps=True)
    assert isinstance(t, Transcript)
    assert t.provider == "faster-whisper" and t.language == "zh"
    assert t.segments[0].text == "你好世界。"
    assert t.segments[0].start_ms == 0 and t.segments[0].end_ms == 1500
    assert t.segments[0].words[0].text == "你好" and t.segments[0].words[1].end_ms == 1500


def test_factory_selects_whisper(monkeypatch):
    monkeypatch.setenv("ACS_ASR_PROVIDER", "whisper")
    from app.core.config import load_config
    from app.worker import providers
    p = providers.get_providers(load_config())["asr"]
    assert p.__class__.__name__ == "WhisperAsr"


@pytest.mark.skipif(os.environ.get("ACS_RUN_WHISPER") != "1",
                    reason="真实模型集成测试：需 ACS_RUN_WHISPER=1 + faster-whisper + 真实音频")
def test_whisper_real_smoke(tmp_path):
    from app.core import ffmpeg
    src = ffmpeg.make_synth_sample(str(tmp_path / "in.mp4"), seconds=3)
    wav = ffmpeg.extract_audio(src, str(tmp_path / "a.wav"))
    t = WhisperAsr(model_size="base").transcribe(wav, duration_ms=3000)
    assert isinstance(t, Transcript)  # 合成音无人声，断言结构即可
```

- [ ] **Step 2: 跑测试确认失败**

Run: `./.venv/bin/python -m pytest tests/test_whisper_provider.py -q`
Expected: FAIL（ModuleNotFoundError: app.worker.providers.whisper）

- [ ] **Step 3: 实现**

```python
# app/worker/providers/whisper.py
from app.core.schemas import Transcript, TranscriptSegment, TranscriptWord
from app.worker.providers.base import AsrProvider


class WhisperAsr(AsrProvider):
    name = "faster-whisper"

    def __init__(self, model_size: str = "base", device: str = "cpu", compute_type: str = "int8"):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel
            self._model = WhisperModel(self.model_size, device=self.device,
                                       compute_type=self.compute_type)
        return self._model

    def transcribe(self, audio_path, duration_ms, language="zh-CN", need_word_timestamps=True):
        model = self._load()
        lang = "zh" if str(language).startswith("zh") else language
        segments, info = model.transcribe(audio_path, language=lang,
                                          word_timestamps=need_word_timestamps)
        seg_models = []
        all_words = []
        for i, s in enumerate(segments):
            words = None
            if getattr(s, "words", None):
                words = [TranscriptWord(text=w.word.strip(), start_ms=int(w.start * 1000),
                                        end_ms=int(w.end * 1000),
                                        confidence=getattr(w, "probability", None))
                         for w in s.words]
                all_words.extend(words)
            seg_models.append(TranscriptSegment(
                id=f"s{i}", text=s.text.strip(),
                start_ms=int(s.start * 1000), end_ms=int(s.end * 1000), words=words))
        out_lang = getattr(info, "language", lang) or lang
        return Transcript(language=out_lang, provider=self.name, model=self.model_size,
                          segments=seg_models, words=all_words or None)
```

```python
# app/core/config.py 在 Config 加字段并在 load_config 填充
# Config 增加: whisper_model_size: str
# load_config 增加: whisper_model_size=os.environ.get("ACS_WHISPER_MODEL", "base"),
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
    highlight = {"mock": MockHighlight}.get(config.highlight_provider, MockHighlight)()
    packaging = {"mock": MockPackaging}.get(config.packaging_provider, MockPackaging)()
    return {"asr": asr, "highlight": highlight, "packaging": packaging, "crop": CenterCrop()}
```

```toml
# pyproject.toml [project.optional-dependencies] 追加
asr = ["faster-whisper>=1.0"]
```

> `config.py` 改动：在 `@dataclass Config` 增加 `whisper_model_size: str`，在 `load_config()` 返回里加
> `whisper_model_size=os.environ.get("ACS_WHISPER_MODEL", "base"),`。

- [ ] **Step 4: 跑测试确认通过**

Run: `./.venv/bin/python -m pytest tests/test_whisper_provider.py -q`
Expected: PASS（2 passed, 1 skipped）

- [ ] **Step 5: 全量回归 + 提交**

Run: `./.venv/bin/python -m pytest -q`
Expected: 全绿（含新增，real-whisper skipped）

```bash
git add app/worker/providers/whisper.py app/worker/providers/__init__.py app/core/config.py pyproject.toml tests/test_whisper_provider.py
git commit -m "feat: WhisperAsr 真实中文 ASR adapter + 工厂接线（默认仍 mock）

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: 文档 + smoke 回归

**Files:**
- Modify: `README.md`
- 回归: `scripts/smoke.sh`（不改，验证仍绿）

**Interfaces:** 无新接口。

- [ ] **Step 1: README 追加真实 ASR 开启说明**

```markdown
## 真实中文 ASR（faster-whisper）

默认 `ACS_ASR_PROVIDER=mock`（零依赖）。启用真实 ASR：

```bash
.venv/bin/pip install -e '.[asr]'           # 安装 faster-whisper
export ACS_ASR_PROVIDER=whisper
export ACS_WHISPER_MODEL=base                # tiny/base/small/medium/large-v3
bash scripts/dev.sh                          # worker 选用 WhisperAsr
```
首次运行会下载模型权重。真实模型集成测试：`ACS_RUN_WHISPER=1 .venv/bin/python -m pytest tests/test_whisper_provider.py -q`。
需真实中文人声素材才能得到有意义的转写质量；合成样本无人声仅验证链路。
```

- [ ] **Step 2: smoke 回归（默认 mock 仍全绿）**

Run: `bash scripts/smoke.sh`
Expected: `SMOKE PASS ✅`，pytest 全绿（real-whisper skipped）

- [ ] **Step 3: 提交**

```bash
git add README.md
git commit -m "docs: 真实 faster-whisper ASR 开启说明

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

- spec §14 D2「真实 faster-whisper ASR + 中文断句质量测试」→ Task 1（断句）+ Task 2（WhisperAsr）。
- 不破坏 D1：默认 mock 路径零新依赖；smoke 回归在 Task 3 验证。
- 占位扫描：无 TBD。
- 类型一致：`WhisperAsr.transcribe` 签名匹配 `AsrProvider`；输出 `Transcript` schema 与 D1 一致；`get_providers` 仍返回 asr/highlight/packaging/crop。
- 真实模型验证 env-gated + 默认 skip，符合「无真实素材不可有意义验证」的约束，已在 README 标注。

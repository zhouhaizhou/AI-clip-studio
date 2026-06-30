# AI Clip Studio

中文知识口播/访谈长视频 → AI 高光短视频草稿 → 审核保留/导出。

定位与方案见 [docs/](docs/)（中文编号主线 `00–07`）；本仓库 Phase 0 实现设计见
[docs/superpowers/specs/2026-06-30-ai-clip-studio-phase0-design.md](docs/superpowers/specs/2026-06-30-ai-clip-studio-phase0-design.md)。

当前进度：**Deliverable 1 薄垂直切片**——端到端可跑（建任务 → ASR/高光/打包 mock
→ 真实 ffmpeg 切片+9:16 低清预览 → 质检 → 审核台保留/删除 → 行为埋点），smoke 全绿。

## 架构

- API：FastAPI（薄；建任务/列表/详情/上传/审核/埋点 + 静态托管审核台）
- Worker：独立 Python 进程，轮询 SQLite 队列（CAS/lease 认领）执行 pipeline
- 存储：本地 `storage/`，经 StorageAdapter 生成 key
- Provider：ASR/高光/打包走 mock（统一 adapter，真实实现后续接入）；ffmpeg 真实执行

## 运行环境

- Python ≥ 3.9
- ffmpeg / ffprobe 在 PATH 中

## 快速开始

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
bash scripts/check-env.sh
bash scripts/smoke.sh           # 端到端冒烟（mock 驱动 + 真实 ffmpeg），输出 SMOKE PASS ✅
```

## 分开运行

```bash
bash scripts/dev.sh             # 起 API（默认 :8788），根路径即审核台
bash scripts/worker-once.sh     # 另开终端：处理一条任务后退出
```

审核台：<http://localhost:8788/>　健康检查：<http://localhost:8788/health>

> API 与 worker 必须指向同一套 `ACS_DB_PATH` / `ACS_STORAGE_DIR`（脚本已统一固定到仓库根的 `data/` 与 `storage/`）。

## 真实中文 ASR（faster-whisper）

默认 `ACS_ASR_PROVIDER=mock`（零依赖）。启用真实 ASR：

```bash
.venv/bin/pip install -e '.[asr]'           # 安装 faster-whisper
export ACS_ASR_PROVIDER=whisper
export ACS_WHISPER_MODEL=base                # tiny/base/small/medium/large-v3
bash scripts/dev.sh                          # worker 选用 WhisperAsr
```

首次运行会下载模型权重。真实模型集成测试：

```bash
ACS_RUN_WHISPER=1 .venv/bin/python -m pytest tests/test_whisper_provider.py -q
```

> 需真实中文人声素材才能得到有意义的转写质量；合成样本无人声，仅验证链路结构。

## 导出分离 / 成本台账 / Beta 限额

- 预览默认低清 540x960；`POST /api/clips/assets/{id}/export` 才生成 1080x1920 final（`_final.mp4`），轻微编辑不触发全量重跑。
- 批量导出：`POST /api/clips/tasks/{id}/export` 只处理 `kept`。
- 成本台账：`GET /api/clips/tasks/{id}/cost`（源分钟/LLM成本/渲染秒）、`GET /api/clips/analytics/cost`（聚合）。
- Free/Beta 限额：`ACS_BETA_MAX_TASKS`（默认 0=不限）超限建任务返回 429；单视频时长上限沿用 `ACS_MAX_INPUT_SECONDS`（超限 `INPUT_TOO_LONG`）。

## 审核台编辑闭环（增量重渲）

- 改起止点（审核台输入秒 → 保存并重渲）：只重切当前 clip，不重跑 ASR/高光。
- 改字幕：`PATCH /api/clips/assets/{id}/subtitle {vtt}` 只重写该 clip 字幕 sidecar。
- 改标题/Hook：`PATCH /api/clips/segments/{id}` 只改元数据，不重渲。
- 编辑动作写入埋点：`clip_trimmed` / `subtitle_edited` / `title_edited` / `hook_edited`（BoundaryDelta、SubtitleEditRate 的输入）。

## 真实 Claude 高光/打包

默认 mock。启用真实 Claude（官方 anthropic SDK）：

```bash
.venv/bin/pip install -e '.[llm]'
export ANTHROPIC_API_KEY=sk-ant-...
export ACS_HIGHLIGHT_PROVIDER=claude
export ACS_PACKAGING_PROVIDER=claude
```

默认 model `claude-opus-4-8`，结构化输出经 JSON schema 约束 + adaptive thinking，schema 不过自动重试一次；每次调用记 token 与成本（`acs_prompt_runs`）。

## 离线评测

```bash
.venv/bin/python -m evals.gate evals/dataset/samples
```

指标 Acceptance@10 / Recall@10 / UsefulClipsPerHour / BoundaryDelta，低于门槛退出码非 0。
样本目录每条放 `source_meta.json` / `human_highlights.json` / `ai_highlights.json`。当前为 1 条合成样本占位；
真实 10 条中文样本（5 口播 + 3 访谈 + 2 直播）需补真实素材 + 人工标注，才能得到有意义的 Acceptance@10。

## 测试

```bash
.venv/bin/python -m pytest -q
```

## 后续（Deliverable 2–5）

真实 faster-whisper ASR → 真实 Claude 高光/打包 + eval gate + 10 条样本评估集
→ 审核台编辑闭环（起止点/字幕/标题增量重渲）→ preview/final 导出分离 + 成本台账 + Free/Beta 限额。

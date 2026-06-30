# AI Clip Studio · Phase 0 实现设计（在 ai-clip-studio/ 从零重建）

> 状态: 已与用户对齐，待复核
> 日期: 2026-06-30
> 范围: 只实现 Phase 0 MVP 闭环。第一交付物是「薄垂直切片」：端到端可跑、mock 驱动、smoke 全绿。
> 依据文档: `docs/00`～`docs/07`（中文编号主线）。

---

## 1. 目标与非目标

### 1.1 目标
证明「中文知识口播/访谈长视频 → AI 高光短视频草稿 → 用户愿意保留/导出」这个闭环成立。
工程上交付一个可运行、可测试、可演进的异步任务系统 + 审核台，覆盖闭环：

```
上传 → ffprobe → 抽音频 → ASR(transcript.json) → 语义分段 → 高光(highlights.json)
  → 切片草稿 → 字幕 → 9:16 低清预览 → 质检(quality.json)
  → 审核台(保留/删除/改标题字幕/微调起止点) → 导出 + 行为埋点
```

### 1.2 非目标（Phase 0 明确不做，文档 00 §4）
完整账号/团队/套餐、平台 URL 抓取与自动发布、多轨时间线、复杂模板库、多语言配音、企业私有化、真实队列(Redis/Celery)、对象存储/CDN、人脸追踪裁切（先居中）。

### 1.3 命名
产品名 `AI Clip Studio`；代码内部前缀 `acs`（不沿用旧仓 `agcs`）。

---

## 2. 技术栈（单语言 Python）

| 层 | 选型 | 说明 |
|---|---|---|
| API | FastAPI + uvicorn | Phase 0 API 很薄：建任务/列表/详情/上传/审核/埋点；并静态托管审核台 |
| Worker | Python 独立进程 | 轮询 SQLite 队列，CAS/lease 认领，跑 pipeline |
| DB | SQLite（stdlib sqlite3） | 兼作队列表 |
| Storage | 本地 `storage/` | 经 StorageAdapter 生成 key，禁止业务层拼绝对路径 |
| 媒体 | FFmpeg / ffprobe | 探针、抽音频、切片、scale/pad/crop、烧/挂字幕 |
| ASR | mock → faster-whisper | adapter 接口统一 |
| LLM | mock → Claude | 高光/打包，adapter 接口统一 |
| 测试 | pytest | 单元 + 集成 + eval gate |

选 Python 单语言的理由：Phase 0 重活（faster-whisper、ffmpeg、numpy/PIL、OpenCV/MediaPipe）全是 Python 生态；单语言单工具链最少摩擦；文档要求的 queue/storage/provider 三层抽象在 Python 侧完全可保留；§15 生产迁移（SQLite→PG、本地→对象存储、表队列→Celery）不要求 API 是 Node。

---

## 3. 目录结构

```
ai-clip-studio/
  app/
    api/
      main.py        # FastAPI app 工厂 + 路由挂载 + 静态托管 web/
      tasks.py       # 建/列/详情/取消/重试/删除任务
      uploads.py     # 本地 MP4/MOV 上传
      review.py      # segment/asset 审核动作
      metrics.py     # 事件埋点 + 分析聚合
    worker/
      main.py        # 轮询/认领/心跳/收尾
      pipeline.py    # step 编排
      steps/         # prepare_video … persist_assets，每 step 一文件
      providers/     # asr/ highlight/ packaging/ crop（mock + 真实）
    core/
      db.py          # 连接 + migrations 执行
      queue.py       # claim/lease/heartbeat/CAS
      repository.py  # task/segment/asset/event/audit 数据访问
      storage.py     # StorageAdapter(local) + key 生成 + URL resolver
      schemas.py     # pydantic 模型 + artifact JSON schema 校验
      ffmpeg.py      # ffprobe/extract_audio/cut/scale_pad/render 封装
      config.py      # 环境配置 + provider 选择
      errors.py      # 错误码（文档 §11）
      ids.py         # task_/segment_/asset_ id 生成
  db/schema.sql
  evals/
    dataset/samples/{id}/{source_meta,transcript,human_highlights,ai_highlights}.json
    run_eval.py scoring.py schema.py gate.py
  web/               # 零依赖审核台：index.html app.js styles.css
  scripts/           # dev.sh worker-once.sh smoke.sh check-env.sh
  tests/             # pytest
  storage/  data/    # 运行产物，.gitignore
  pyproject.toml
  .gitignore
```

> 不动现有 `docs/`。代码与文档同仓共存。

---

## 4. 数据模型与状态机

### 4.1 表（fresh 命名，字段形态对齐文档 §4）
- `acs_tasks`：一条长视频处理任务。关键列：`id, status, phase, source_path, title, category, target_durations_json, target_aspects_json, target_languages_json, clip_count, growth_template, attempts, lease_owner, lease_expires_at, heartbeat_at, error_type, error_message, cost_json, created_at, updated_at`。
- `acs_segments`：高光候选。`id, task_id, start_ms, end_ms, title, hook, transcript_text, score, reason, type, tags_json, risks_json, status, created_at, updated_at`。
- `acs_assets`：某片段在某时长/画幅/语言/文案变体下的可审核资产。`id, task_id, segment_id, duration, aspect, language, variant, status, preview_path, final_path, cover_path, subtitle_path, created_at, updated_at`。
- `acs_prompt_runs`：每次 AI 调用成本。`id, task_id, step, provider, model, prompt_version, input_hash, input_tokens, output_tokens, cost, created_at`。
- `acs_step_runs`：每 step 运行。`id, task_id, step, status, started_at, finished_at, duration_ms, error_type, error_message, artifacts_json, metrics_json`。
- `acs_asset_metrics`：行为埋点。`id, task_id, segment_id, asset_id, event, payload_json, created_at`。
- `acs_audit_logs`：审核/取消/删除/导出关键操作。`id, task_id, action, payload_json, created_at`。

### 4.2 Task 状态机（文档 §5.1）
`queued → running → succeeded | failed | cancelled`
- API 建任务只写 `queued`。
- Worker 用 CAS/lease 认领 `queued → running`，定期 heartbeat；lease 过期可重入队/标失败。
- `succeeded/failed/cancelled` 为终态，不被普通进度更新覆盖。
- `phase`（probing/extracting_audio/transcribing/analyzing/rendering_preview/ready_for_review/exporting）只驱动审核台展示，不替代终态机。

### 4.3 Clip 级状态（文档06 §3）
`candidate/kept/rejected/edited/preview_rendering/preview_ready/exporting/exported/render_failed`。

### 4.4 幂等（文档 §5.3）
每 step 可重跑或安全跳过：probe/audio/transcript/segments/highlights 按 hash + provider/model/prompt_version 命中跳过；`build_clip_assets` 按 `(taskId,segmentId,duration,aspect,language,variant)` 去重；`quality_check` 总可重跑覆盖。

---

## 5. Worker Pipeline（文档 §6）

```
prepare_video → extract_audio → transcribe_audio → segment_transcript
  → analyze_highlights → analyze_visual_track → build_clip_drafts
  → build_subtitles → render_clip_previews → quality_check → persist_assets
```

| step | Phase 0 行为 | 输出 artifact |
|---|---|---|
| prepare_video | 校验输入，ffprobe(duration/fps/w/h/codec/hasAudio/sourceHash)，输入限额（时长/大小/格式） | `artifacts/probe.json` |
| extract_audio | ffmpeg 抽 16kHz mono WAV；记时长/峰值；无音轨报 `MEDIA_NO_AUDIO` | `audio/source.wav` |
| transcribe_audio | 调 AsrProvider；segment+（可选）word 时间戳；中文标点 | `artifacts/transcript.json` + `.vtt` |
| segment_transcript | 重组语义段（hook/完整度/密度/情绪信号） | `artifacts/topic_segments.json` |
| analyze_highlights | 5–10 候选，snap 边界，不硬凑，schema 校验 | `artifacts/highlights.json` |
| analyze_visual_track | **Phase 0 仅居中裁切**（人脸追踪留 adapter） | `artifacts/visual_track.json` |
| build_clip_drafts | 按候选×目标时长/画幅生成 clip 草稿记录 | `acs_assets` 行 |
| build_subtitles | transcript 切到 clip 段，时间轴归零，中文断句（每屏 8–16 字） | `clips/{seg}_{dur}.vtt` |
| render_clip_previews | ffmpeg 切片→9:16 低清(540x960) | `clips/{seg}_{dur}_{aspect}.mp4` |
| quality_check | 文件非空/时长在范围/字幕不越界/文案齐全/风险 → 分级 error/warn | `quality.json` |
| persist_assets | 落 asset 状态=preview_ready，task→succeeded/ready_for_review | — |

每 step 写 `acs_step_runs`（status/耗时/error/artifacts/metrics）。

---

## 6. Provider（mock 优先 + 真实预留，输出强制 schema 校验）

统一接口（pydantic 校验输出）：
- `AsrProvider.transcribe({audioPath, language?, needWordTimestamps}) -> Transcript`
  - `MockAsr`：确定性合成 transcript（零依赖端到端跑通）→ `WhisperAsr`(faster-whisper)。
- `HighlightProvider.detect({transcript, topicSegments, contentType, clipCount, durationRange}) -> HighlightCandidate[]`
  - `MockHighlight`：基于 transcript 的规则窗口 → `ClaudeHighlight`。
  - 输出 `{startMs,endMs,title,hook,transcriptText,score,reason,type,tags,risks}`，snap 到 word/segment 边界，不够允许少给。
- `PackagingProvider.generate(...) -> PackagingVariant[]`：`MockPackaging` → `ClaudePackaging`（title/hook/cover_text/recommendation/tags/risk）。
- `CropProvider.analyze(...) -> Record<id,CropConfig>`：Phase 0 居中裁切。

所有 AI 调用写 `acs_prompt_runs`（provider/model/prompt_version/input_hash/tokens/cost）。provider 选择经 `config.py` 环境变量（默认 mock）。

---

## 7. Artifact 与存储（文档 §7.1）

```
storage/tasks/{taskId}/source/original.mp4
storage/tasks/{taskId}/proxy/preview.mp4
storage/tasks/{taskId}/audio/source.wav
storage/tasks/{taskId}/artifacts/{probe,transcript,topic_segments,highlights,visual_track}.json
storage/tasks/{taskId}/clips/{segmentId}_{duration}_{aspect}.mp4
storage/tasks/{taskId}/clips/{segmentId}_{duration}.vtt
storage/tasks/{taskId}/covers/{segmentId}.jpg
storage/tasks/{taskId}/quality.json
```
全部经 `StorageAdapter` 生成 key；API 返回 URL 走 resolver，不直接暴露内部 key。

---

## 8. API（文档 §8，fresh 前缀 `/api/clips`）

```
POST   /api/clips/uploads
POST   /api/clips/tasks
GET    /api/clips/tasks
GET    /api/clips/tasks/:id
POST   /api/clips/tasks/:id/cancel
POST   /api/clips/tasks/:id/retry
DELETE /api/clips/tasks/:id
GET    /api/clips/tasks/:id/segments
GET    /api/clips/tasks/:id/assets
PATCH  /api/clips/segments/:id
POST   /api/clips/segments/:id/feedback
POST   /api/clips/assets/:id/review
POST   /api/clips/assets/:id/render
POST   /api/clips/metrics/events
GET    /health
```
进度先轮询 `GET tasks/:id`（SSE 留后）。错误码按文档 §11，用户文案按文档06 §4。

---

## 9. 审核台（文档06）

零依赖 HTML/JS。布局：顶部项目信息/状态/成本耗时/导出入口；左列高光列表；中间 9:16 预览；右侧标题/Hook/理由/风险/导出；底部轻量字幕与起止点编辑。
编辑原则（文档06 §5）：改标题/hook 不触发 ASR/高光重跑；改字幕只重建该 clip 字幕+预览；改起止点只重切该 clip；批量导出只处理 `kept`。
埋点覆盖文档06 §6 全部事件（project_created…project_abandoned）。

---

## 10. 评测（文档07）

`evals/dataset/samples/{id}/{source_meta,transcript,human_highlights,ai_highlights}.json`。
指标：`Acceptance@10(≥30%) / UsefulClipsPerHour(≥3) / Recall@10(≥40%) / BoundaryDelta(≤8s) / TitleRewriteRate(≤50%) / SubtitleEditRate(≤20%) / CostPerSourceHour`。
`gate.py` 低于门槛退出码非 0；每次记 `eval_run`（git/build id、provider/model、prompt_version、metrics、cost、notes）。
Phase 0 先放 1–2 条合成样本占位跑通框架；真实 10 条样本由用户后续补素材。

---

## 11. 错误码（文档 §11）+ 用户文案（文档06 §4）

`INPUT_NOT_FOUND / INPUT_UNSUPPORTED_FORMAT / INPUT_TOO_LONG / MEDIA_NO_AUDIO / FFPROBE_FAILED / AUDIO_EXTRACT_FAILED / ASR_FAILED / LLM_SCHEMA_INVALID / HIGHLIGHT_EMPTY / CROP_FAILED / RENDER_FAILED / STORAGE_WRITE_FAILED / TASK_CANCELLED`。集中在 `errors.py`，映射用户可见文案。

---

## 12. 第一交付物：薄垂直切片（Deliverable 1）

**目标**：端到端可跑、mock 驱动、零外部依赖、smoke 全绿。

链路：`建任务 → MockAsr → segment(简版) → MockHighlight → 居中裁切 → ffmpeg 切片+9:16 低清预览 → quality.json → 审核台可看/保留/删除 → 埋点写入`。

包含：
- `core`：db/schema、queue（claim/lease/heartbeat）、repository、storage、schemas、ffmpeg、config、errors、ids。
- `worker`：main 轮询 + pipeline + 全部 steps（mock/居中/真实 ffmpeg 切片）。
- `api`：建任务/列表/详情/上传/segments/assets/review(keep/delete)/metrics/health + 静态托管 web。
- `web`：最小审核台（列表 + 预览 + 保留/删除）。
- `scripts`：dev.sh / worker-once.sh / smoke.sh / check-env.sh。
- `tests`：见 §13。

**Deliverable 1 验收（smoke.sh）**：
1. `/health` 200。
2. smoke 用 ffmpeg 现场合成一个自包含短样本（如 testsrc 画面 + sine 音轨，约 30s，含音轨使 `hasAudio=true`）作为输入建任务——不依赖任何外部素材；`MockAsr` 与音频内容无关，返回确定性合成 transcript。
3. worker 跑一条 → task `succeeded`，`phase=ready_for_review`。
4. 产出 `transcript.json / highlights.json / quality.json` 且 schema 通过。
5. 至少 1 个 9:16 预览 mp4 非空、可经 API URL 访问。
6. 审核台能列出候选并完成保留/删除，埋点写入 `acs_asset_metrics`。
7. `pytest` 全绿。

> ffmpeg 必须真实执行（切片/转 9:16），只有 ASR/高光/打包走 mock。这样切片/渲染路径在切片即被真实验证。

---

## 13. 测试策略（文档 §13）

- 单元：artifact schema 校验；provider mock 输出；transcript 切片 + VTT 时间轴归零；起止点 snap；中文字幕断行；storage key 生成；错误码映射；queue 的 CAS/lease。
- 集成：建任务 → worker once → 生成 segment/asset；取消任务不被收尾覆盖；失败任务不留审核台可见半成品；review 动作写状态 + audit。
- 评测：`gate.py` 在样本上跑通并按门槛判定退出码。

---

## 14. 后续步骤（Deliverable 1 之后，按文档节奏 2–5）

2. 真实 faster-whisper ASR + 中文断句质量测试。
3. 真实 Claude 高光/打包 + schema 校验 + eval gate + 10 条样本评估集。
4. 审核台编辑闭环（起止点/字幕/标题增量重渲，文档 02 P4，不可跳过）。
5. preview/final 导出分离 + 成本台账 + Free/Beta 用量限制。

每步保持：smoke 可跑、任务状态机不变、artifact schema 向后兼容、成本/失败率可观测。

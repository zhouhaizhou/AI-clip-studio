# AI Clip Studio · AI 工作流

> 参考稿: 本文件是早期 AI 工作流稿, 保留用于追溯思路。当前实现依据以 [03-AI工作流.md](03-AI工作流.md) 和 [07-高光评估规范.md](07-高光评估规范.md) 为准。

## 1. 总体流水线

```text
原始视频
  -> 音频提取
  -> ASR 转写
  -> 语义分段
  -> 高光识别
  -> 标题/Hook 生成
  -> 画面分析
  -> 人脸/主体裁切
  -> 字幕包装
  -> 渲染导出
```

AI 视频剪辑不是一个模型解决所有问题,而是一条多模型、多规则的流水线。

---

## 2. ASR 转写

要求:

- 必须有 word-level timestamp。
- 支持中文口语。
- 输出 segment + word 两级结构。
- 记录置信度。
- 支持 provider adapter,避免绑定单一厂商。

输出结构:

```ts
interface TranscriptWord {
  text: string;
  startMs: number;
  endMs: number;
  confidence?: number;
}

interface TranscriptSegment {
  index: number;
  startMs: number;
  endMs: number;
  text: string;
  words: TranscriptWord[];
  speaker?: string;
}
```

MVP 可以先不做说话人分离,但播客/访谈场景后续会需要。

---

## 3. 语义分段

ASR 原始 segment 通常不适合直接剪辑,需要重新按语义组织:

- 话题切换。
- 问答结构。
- 观点 -> 论证 -> 结论。
- 故事起承转合。
- 明显金句。
- 情绪或音量变化。

候选段落一般控制在:

- 15-90 秒。
- 第一版推荐 25-60 秒更适合短视频。
- 必须有相对完整表达。

---

## 4. 高光识别

输入:

- 转写文本。
- 时间戳。
- 语义段落。
- 音量变化。
- 语速/停顿。
- 用户选择的内容类型: 知识、播客、直播、课程。

输出:

```ts
interface HighlightCandidate {
  startMs: number;
  endMs: number;
  title: string;
  hook: string;
  transcriptText: string;
  score: number;
  tags: string[];
  reason: string;
  risks?: string[];
}
```

评分维度:

| 维度 | 说明 |
|---|---|
| 开头吸引力 | 前 3-5 秒是否有问题、冲突、反常识、明确收益 |
| 表达完整性 | 是否有完整观点或故事闭环 |
| 信息密度 | 是否有可被观众带走的知识点 |
| 情绪强度 | 是否有语气、冲突、惊讶、兴奋 |
| 标题潜力 | 是否容易生成可点击标题 |
| 平台适配 | 时长和节奏是否适合短视频 |
| 裁切可行性 | 画面是否适合转竖屏 |

---

## 5. LLM Prompt 设计要点

不要让 LLM 只输出“最精彩片段”。它需要结构化判断。

推荐输出:

- 候选片段起止时间。
- 推荐分。
- 推荐理由。
- 片段类型。
- 标题。
- 开头 hook。
- 可能问题。
- 是否建议发布。

约束:

- 不允许编造视频中没有的观点。
- 标题不能夸大到改变原意。
- 片段必须可独立理解。
- 起止点要落在 word timestamp 附近。

---

## 6. 智能裁切

MVP:

- 横屏转 9:16。
- 人脸检测。
- 单人居中。
- 无人脸时居中裁切。

进阶:

- 多人脸跟踪。
- 说话人优先。
- PPT/屏幕内容识别。
- 主体框平滑移动。
- 分镜级 crop keyframes。

裁切配置:

```ts
interface CropConfig {
  mode: 'center' | 'face' | 'manual';
  aspectRatio: '9:16' | '1:1' | '16:9';
  keyframes?: Array<{
    timeMs: number;
    x: number;
    y: number;
    width: number;
    height: number;
  }>;
}
```

---

## 7. 字幕包装

字幕是用户感知质量最高的部分之一。

MVP 需要:

- 自动断句。
- 每屏字数限制。
- 关键词高亮。
- 字幕文本编辑。
- 2-3 套模板。
- 中英文/纯中文接口预留。

中文字幕断句规则:

- 一屏尽量 8-16 个中文字符。
- 避免把固定短语拆开。
- 重要词可以加高亮。
- 快语速时宁愿少字,不要满屏。

---

## 8. 反馈学习

从第一版开始记录用户行为,未来训练自己的评分模型。

正反馈:

- 用户保留片段。
- 用户导出片段。
- 用户下载片段。
- 用户几乎不改标题/字幕/起止点。
- 后续接入平台数据后,播放/完播/点赞表现好。

负反馈:

- 用户删除片段。
- 用户大幅调整起止点。
- 用户重写标题。
- 用户修改大量字幕。
- 用户生成后不导出。

可以逐步形成:

```text
LLM 候选生成
  -> 规则/模型评分
  -> 用户行为回流
  -> 垂直场景评分模型
```

护城河不在“会调用 ASR 和 LLM”,而在“知道什么样的中文内容片段更容易被用户保留和发布”。

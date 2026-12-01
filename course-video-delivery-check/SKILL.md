---
name: course-video-delivery-check
display_name: "课程视频交付检查"
display_name_en: "Course Video Delivery Check"
description: "批量检查课程视频是否满足交付验收要求，核对命名、封装、分辨率、编码、音轨缺失、声道、体积、时长与 MP4 faststart，输出可逐条核对的验收表和修复命令，全程只读不覆盖原片。Use when the user asks 视频交付前检查、验收、交片、完工检查、课程视频规格、批量检查视频、有没有缺音轨、能不能发给客户。"
description_zh: "批量检查课程视频能否交付：核对命名、封装、分辨率、编码、音轨、声道、体积、时长与 faststart，输出验收表和逐条修复命令，只读不改原片。"
description_en: "Batch-check course videos against a delivery spec, covering naming, container, resolution, codec, missing audio tracks, channels, size, duration and MP4 faststart. Outputs a per-file acceptance table plus fix commands, read-only."
version: 1.0.1
author: "一商校"
examples_zh: ["检查 D 盘课程视频文件夹里哪些文件还不能交付", "这批视频有没有缺音轨的", "按 1080p、mp4、单集不超过 800M 验收这个文件夹"]
examples_en: ["Check which videos in my courses folder are not ready to deliver", "Are any of these videos missing audio tracks?", "Verify this folder against 1080p, mp4, under 800MB per file"]
---

# 课程视频交付前检查

把“一堆视频能不能交给客户”变成一张可核对的验收表。**不做主观评价**（画面好不好、字幕对不对），只核对能验证的技术规格。

## 为什么值得用

买家通常是这样交付的：客户给一句“1080p、mp4、要有声音、单集别超 800M”，制作人员逐个点开 30 个文件核对，再手工做一张交接表。本技能把这一步变成一条命令，并且**不需要装 ffmpeg**——检查用内置解析器，只有真要修复时才需要 ffmpeg。

## 工作流程

### 1. 先确认两件事

- **待检查的文件夹**（不要问用户要文件，直接问路径）。
- **验收要求**。客户原话通常是一句，例如：“按 第01课_xxx 命名，1080p，mp4，要 H.264，必须有声音，单集不超过 800M，要能网页边下边播。”

把这句话翻译成 `spec.json`。字段对照见 [references/验收规范说明.md](references/验收规范说明.md)，可复制 [references/spec-example.json](references/spec-example.json) 修改。

**拿不准的字段不要自己填死**：宁可留空（表示不检查该项），也不要用一个猜出来的数字让报告误报。

### 2. 跑检查

```
python scripts/check_delivery.py "<待检查文件夹>" --spec "<spec.json>"
```

常用参数：

- 不传 `--spec`：用内置默认规范（1080p / h264 / 必须带音轨 / ≤800MB）。
- `--recursive`：文件夹里还有子目录时使用。
- `--builtin`：强制用内置解析器，忽略本机 ffprobe。
- `--ffprobe <路径>`：ffprobe 不在 PATH 时手动指定。

默认输出到 `<待检查文件夹>_交付检查/`，生成两份文件：

- `交付检查报告.md`：给制作人员和客户看。
- `交付检查结果.json`：机器可读，便于二次处理或汇总多批。

### 3. 交付给用户

回复时给出：**报告文件路径**、一句结论、以及**需补源文件的那几个**（因为这类必须找拍摄方，最费时间，要先发现）。

不要把整篇报告复述一遍——报告本身就是要给客户看的，让用户直接打开。样张见 [references/样例报告.md](references/样例报告.md)。

### 4. 修复（仅在用户明确要求时）

报告里每个可修复项都带了参考命令。执行前必须：

1. 确认本机有 `ffmpeg`（`ffmpeg -version`）。没有就让用户先装，不要试图下载。
2. **输出到独立目录**（如 `输出/`），绝不覆盖、不移动原片。
3. 修完后**用同一份 spec 复检一次**，把复检结果一并给用户。

缺音轨属于“需补源文件”，**不要尝试用转码补救**，转码补不出原本没有的声音。

## 硬性约束

- **只读**：不修改、不重命名、不移动、不删除任何被检查的文件。
- **不联网、不静默安装**：需要 ffmpeg 时明确告诉用户去装，不要代替用户安装。
- **不编造结论**：检查器报什么就说什么。`未发现视频文件`、`无法解析` 都要如实转达，不要为了给出“通过”而跳过文件。
- **不越界下判断**：字幕错别字、画面构图、音量是否合适，都不属于本技能范围，发现异常请提示用户人工确认。

## 自检

首次使用、或换到新机器时，先跑一次自检确认环境正常（会构造临时夹具并清理）：

```
python scripts/self_test.py
```

输出 `全部通过` 即说明解析器和检查流程可用。若失败，把失败明细转给用户，不要继续用。

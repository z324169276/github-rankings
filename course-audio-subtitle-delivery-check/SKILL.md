---
name: course-audio-subtitle-delivery-check
display_name: "课程音频字幕交付检查"
display_name_en: "Course Audio & Subtitle Delivery Check"
description: "批量检查课程音频（wav/mp3/m4a/flac）与字幕（srt/vtt/ass）能否交付，核对命名、格式、采样率、声道、体积、时长、字幕编码、字幕时间轴（重叠/越界/超长行/语速）以及音频与字幕是否配对，逐文件给出可交付/需修复/需补源文件的结论和具体处理方式，全程只读不覆盖原文件。Use when the user asks 音频交付检查、字幕交付检查、验收、交片、完工检查、字幕乱码、字幕时间轴不对、字幕对不上音频、音频采样率、批量检查音频字幕、课程录音交付。"
description_zh: "批量检查课程音频与字幕能否交付：核对命名、格式、采样率、声道、体积、时长、字幕编码与时间轴（重叠/越界/超长行/语速），检查音频与字幕是否一一配对，输出逐文件验收表和逐条处理方式，只读不改原文件。"
description_en: "Batch-check course audio (wav/mp3/m4a/flac) and subtitles (srt/vtt/ass) against a delivery spec, covering naming, format, sample rate, channels, size, duration, subtitle encoding and timeline issues, plus audio-subtitle pairing. Outputs a per-file acceptance table with concrete fix actions, read-only."
version: 1.0.0
author: "一商校"
examples_zh: ["检查 D 盘课程音频文件夹里哪些音频和字幕还不能交付", "这批字幕有没有乱码的、时间轴对不上的", "按 44100Hz、srt 字幕、单集不超过 300M 验收这个文件夹"]
examples_en: ["Check which audio and subtitle files in my course folder are not ready to deliver", "Are any subtitles garbled or out of sync?", "Verify this folder against 44100Hz, srt subtitles, under 300MB per file"]
---

# 课程音频 / 字幕交付前检查

把“这批录音和字幕能不能交给客户”变成一张可核对的验收表。**不做主观评价**（讲得好不好、字幕翻译对不对），只核对能验证的技术规格。

## 为什么值得用

课程交付里最容易被退回来的往往不是内容，而是这类细节：字幕是 GBK 编码，学员电脑上打开是乱码；字幕第三句和第四句挤在同一秒；某一讲漏做了字幕；录音采样率是 16k，客户要求 44.1k。这些逐个人工点开核对非常费时，本技能一条命令列全，并且**不需要装 ffmpeg**——检查全部走内置解析器。

它和「课程视频交付检查」「课件 PPTX 交付检查」是同一系列，报告格式、问题分级、结论口径一致，便于同一个买家连续复购。

## 工作流程

### 1. 先确认两件事

- **待检查的文件夹**（不要问用户要文件，直接问路径）。
- **验收要求**。客户原话通常是一句，例如：“音频要 mp3 或 wav，44.1k 以上，立体声，单集别超 300M，每一讲都要有 srt 字幕，字幕别超 40 字一行。”

把这句话翻译成 `spec.json`。字段对照见 [references/验收规范说明.md](references/验收规范说明.md)，可复制 [references/spec-example.json](references/spec-example.json) 修改，放到待检查文件夹里命名 `spec.json` 即可自动生效。

**拿不准的字段不要自己填死**：宁可留空（表示不检查该项），也不要用一个猜出来的数字让报告误报。

### 2. 跑检查

```
python scripts/check_av_delivery.py "<待检查文件夹>" --spec "<spec.json>"
```

常用参数：

- 不传 `--spec`：优先读文件夹里的 `spec.json`，没有就用内置默认规范（44.1k / 单双声道 / 要求字幕 / ≤500MB）。
- `--recursive`：文件夹里还有子目录时使用。
- `--builtin`：强制用内置解析器，忽略本机 ffprobe。
- `--ffprobe <路径>`：ffprobe 不在 PATH 时手动指定。

默认输出到 `<待检查文件夹>/_报告/`，生成两份文件：

- `音字幕检查报告.md`：给制作人员和客户看。
- `音字幕检查结果.json`：机器可读，便于二次处理或汇总多批。

### 3. 交付给用户

回复时给出：**报告文件路径**、一句结论、以及**需补源文件的那几个**（这类最费时间，要先发现），和**字幕相关的可修复项数量**（通常是可以批量处理的）。

不要把整篇报告复述一遍——报告本身就是要给客户看的，让用户直接打开。样张见 [references/样例报告.md](references/样例报告.md)。

### 4. 修复（仅在用户明确要求时）

报告里每个可修复项都带了参考命令或处理方式。执行前必须：

1. 涉及音频转码时，确认本机有 `ffmpeg`（`ffmpeg -version`）。没有就让用户先装，不要试图下载。
2. **输出到独立目录**（如 `输出/`），绝不覆盖、不移动原文件。
3. 修完后**用同一份 spec 复检一次**，把复检结果一并给用户。

字幕编码转换不需要 ffmpeg，用 Python 或文本编辑器另存为 UTF-8 即可，注意**只改编码、不改内容**。

## 硬性约束

- **只读**：不修改、不重命名、不移动、不删除任何被检查的文件。
- **不联网、不静默安装**：需要 ffmpeg 时明确告诉用户去装，不要代替用户安装。
- **不编造结论**：检查器报什么就说什么。`未发现音频或字幕文件`、`无法解析` 都要如实转达，不要为了给出“通过”而跳过文件。
- **不越界下判断**：字幕错别字、翻译准确度、录音是否有口误、音质听感，都不属于本技能范围，发现异常请提示用户人工确认。
- **分清三级**：`需补源文件`（必须找回原作者）、`可修复`（换台机器或跑一遍脚本就能解决）、`提醒`（建议但可接受）。不要把提醒项说成阻塞。

## 输出物

| 文件 | 用途 |
| --- | --- |
| `音字幕检查报告.md` | 逐文件验收表 + 按严重度分组的问题清单 + 参考命令 |
| `音字幕检查结果.json` | 机器可读，字段包含每个文件的 `meta` 与 `issues`，便于汇总多批 |

## 自检

首次使用、或换到新机器时，先跑一次自检确认环境正常（会构造临时夹具并在结束时清理）：

```
python scripts/self_test.py
```

输出 `[自检] 全部通过。` 即说明解析器和检查流程可用。若失败，把失败明细转给用户，不要继续用。

加 `--keep <目录>` 可以把夹具和报告保留下来，便于人工查看报告长什么样。

## 已知局限

- 音频与字幕按“文件名去掉扩展名”配对，命名不统一时会被判为未配对——这本身通常就是要修的问题。
- 没有 ffprobe 时，内置解析覆盖 WAV / FLAC / MP3 / M4A 与全部字幕格式；wma / ogg / aac 等需要先装 ffprobe。
- MP3 若没有 Xing 头，时长按码率估算，会标注 `duration_estimated`，此类文件不参与时长上下限判定。
- 字幕时间轴只核对重叠、越界、超长行与语速，不判断断句、标点是否合理。

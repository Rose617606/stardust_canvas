---
name: subtitle-timing
description: 从视频或音频转写字幕、整理时间轴并输出 ASS/SRT/VTT，再把正文与时间表放回画布并封装。
summary-cn: 转写、时间轴对齐与字幕格式封装
display-name-zh: 字幕与时间轴
tag-cn: 字幕
tag-en: subtitle
version: "0.1.0"
trigger-words: 字幕, 转写, 时间轴, 对齐字幕, ASS, SRT, VTT, 封装字幕
creator: Stardust Canvas
source: original
---

# 字幕与时间轴

本技能教 agent 把视频或音频变成可用的字幕：先拿到可信的转写与时间轴，再整理成 ASS／SRT／VTT，用画布文本卡或表格卡承接正文与时间表，最后封装回视频。时间轴只来自转写或可信来源，不猜。

## 一、何时用

- 用户要给视频或音频加字幕，但还没有时间轴。
- 用户已有 SRT，需要转换成 ASS／VTT，或按竖屏／横屏做排版。
- 用户要把字幕文本、逐句时间表放到画布上供编辑或审阅。
- 用户要把已对齐的字幕封装进视频（软字幕或烧录）。

不适用：需要重新配音或改写文案（先走文案流程）、需要逐帧对齐口型（本技能不做）、或没有任何音频／可信字幕来源的纯猜测任务。

## 二、前置检查

1. **素材**：确认视频或音频的本地绝对路径存在；确认语言（中文／英文／其他／自动）。
2. **是否已有可信时间轴**：用户手里已有对齐好的 SRT 时，直接用 `subtitle_format`，不要重复转写；只有没有可信时间轴时才调 `media_transcribe`。
3. **目标规格**：确认最终视频尺寸（`WxH`，如 `1080x1920`、`1920x1080`）、输出格式（ASS 适合烧录，SRT／VTT 适合外挂）、字幕位置与是否允许改变安全区。
4. **文本来源**：确认字幕文本来自语音转写还是用户提供的稿子；如果是用户稿子但没有时间轴，先说明需要转写或人工对齐，不能把稿子平均分配到时间轴上冒充对齐。
5. **画布承接**：确认正文放文本卡还是表格卡；已有节点时先读节点内容拿到内容哈希，避免覆盖别人的修改。

## 三、步骤

### 1. 转写拿时间轴

- 句级／字幕：调 `media_transcribe`，`mode` 用 `subtitle`，必填 `file_path`；`language` 可给 `auto`／`zh`／`en`／`other`；`filename` 可选。返回的是带时间码的 SRT 产物。
- 段落级（歌词分段）：调 `media_transcribe`，`mode` 用 `lyrics`，必填 `audio_path` 与 `total_duration`（秒）；返回逐段文本与起止时间。歌词模式不会自动判断时长，`total_duration` 必须由真实音频信息给出。
- 转写完成先核对：段数、首末时间、是否有空段或明显错位。时间轴不对就停下来说明，不要进入排版。

### 2. 排版成字幕格式

调 `subtitle_format`：

- `source_srt_path`：上一步的 SRT 绝对路径，或用户提供的可信 SRT。
- `output_size`：最终视频尺寸 `WxH`，必填；它决定纵横比、安全区与每行字数预算。
- `format`：`ass`／`srt`／`vtt`，默认 `ass`；要烧录时用 ASS。
- `style_preset` 默认 `social_safe`；只有用户明确给样式要求时才用 `custom`。
- `position` 默认 `bottom`；用户明确要顶部时才改。
- `max_lines` 默认 2；只有用户明确要单行时才改 1。
- `safe_area` 默认 `social`；用户明确要求忽略安全区时才改，并配合 `unsafe_override`。
- `font_name`／`font_size`／`font_scale`／边距等只在用户明确要求时给；字体不指定时让工具自动挑可用的中文字体。

### 3. 正文与时间表放回画布

用 `canvas_write_node`：

- `kind: "text"`，`content` 放 Markdown 正文（字幕全文或分段稿），`name` 给文件名；新建时不要传 `nodeId`。
- `kind: "table"`，用 `columns`／`rows` 承接逐句时间表（如序号、起、止、文本）；`rowHeight` 可选。
- 修改已有节点：传 `nodeId` 与 `mode`（`replace`／`append`／`prepend`），并带 `expectedContentHash`（来自最近一次 `canvas_get_node`／`canvas_read_text`）做并发保护。
- 新建媒体卡用 `kind: "media"`，`assetPath` 用工作区相对路径或可直接访问的媒体 URL。
- 写序是承重的：同一批里后一条依赖前一条时，按依赖顺序提交。

### 4. 封装回视频

用 `ffmpeg`：

- 软字幕：传两条 `-i`（视频、ASS／SRT），视频与音频流 `-c copy`，字幕流按容器选编码（mp4 用 `mov_text`，mkv 可用 `ass`／`srt`），`output_type` 选 `video`。
- 烧录：用 `-vf "subtitles=<绝对 ASS 路径>"` 并重新编码视频（如 `-c:v libx264`）。
- `filename` 用 2–3 个词的 kebab-case；不要手写输出路径，服务端会补。
- 封装后核对时长、字幕流是否存在、首句与末句时间是否仍对齐。

## 四、失败处理

- **转写失败**：报工具错误原文，不编造文本或时间码；请用户确认音频是否可解码、语言是否正确。
- **转写结果为空或极短**：如实说明，不要用空白字幕凑数；建议用户换清晰音源或提供稿子。
- **时间轴错位**：保留原始转写产物，报告偏移量与出现位置；不要静默整体平移或拉伸时间轴。
- **`subtitle_format` 拒绝参数**：把错误与不合法的 `output_size`／安全区设置原文交给用户；不要绕过校验。
- **封装失败**：保留原视频与原字幕文件，不覆盖、不删除；说明是容器／编码／路径哪一类问题。
- **画布写入冲突**：`expectedContentHash` 不匹配时重新读节点再决定，不要强行覆盖。
- 任何失败都要报原文并保留原文件；不要静默失败。

## 五、边界

- 时间轴只来自 `media_transcribe` 或用户提供的可信字幕；不猜时间、不平均分配、不伪造逐句时间。
- 不静默修改时间轴；发现漂移先报告，再等用户决定是否重转写或人工校正。
- `subtitle_format` 必须给 `source_srt_path` 与 `output_size`；不造未声明的样式参数。
- 不覆盖用户的原始 SRT／ASS／视频；产物另存新文件。
- 画布文本卡与表格卡只承接内容，不把字幕排版细节写成不可维护的表格；样式以 `subtitle_format` 为准。
- 长音频或长视频先说明处理时间；转写与封装不要并行抢同一份素材。
- 不承诺未验证的对齐质量；交付前至少核对首句、末句与中间一段的时间码。

## 来源

本技能由 Stardust Canvas 原创编写（source: original），只借用通用技能目录结构，不包含任何第三方技能文本。

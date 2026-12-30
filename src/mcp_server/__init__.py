r"""画布 MCP 服务器 —— 把画布的 HTTP 路由面暴露成 agent 的工具面。

## 这是什么

本包提供画布 MCP 层的**工具面**：工具名、描述、入参 schema 三者是固定的契约面
（`schemas.py` 与描述常量），执行则落到**本仓已有的画布路由**上。

类 1「画布读写」九件（`canvas_list_nodes` / `canvas_get_node` /
`canvas_grep_text` / `canvas_read_text` / `canvas_apply_text_edits` /
`canvas_group_nodes` / `canvas_group_recent_outputs` / `canvas_write_node` /
`canvas_ungroup_node`）；类 6「ComfyUI」十件（`list_comfyui_*` / `get_*` /
`run_*` / `edit_*` / `save_*` / `add_*` / `open_comfyui`）＋ 类 4「生成与能力发现」
六件（`generate_image` / `generate_video` / `generate_audio_speech` /
`list_capabilities` / `get_model_concurrency` / `audio_meta`）；类 5
「媒体与语音编辑」七件（`ffmpeg` / `merge_videos` / `image_remove_background` /
`media_transcribe` / `voice_prepare` / `select_image_recipe` / `subtitle_format`）
＋ 类 2「资产中心」两件（`asset_center_search` / `asset_center_use_entity`）
＋ 类 3「工具与文档」一件（`web_media`）＋ 类 8「记忆」一件（`memory`）
——共 **36 件**（全表里判"要做"的部分到此收官）。
★ 另加**自造面一件**：`read_manual`（手册）——`tools` 的 `list` 里排末尾，
共 **37 件**。

`tools` 的 `list` 的次序按族排列（类 4 → 类 5 的 `select_image_recipe` → 类 5 其余 →
类 1 → 类 8 → 类 6 → 类 2 → 类 3），见 `register_all_tools` 那张对照表。

★ **两件是「有名字、没有后端实现」**（`select_image_recipe` / `subtitle_format`）：
它们要的东西本仓没有（配方库＋文本生成路由／v2 字幕样式系统四个模块），所以仍发
名字/描述/schema、调用时回**可读失败**——理由与撤法写在各自模块的 docstring 里
（**不假装做过**）。

## 包名为什么是 `mcp_server` 而不是 `mcp`

`src/` 是 `sys.path` 的根（editable 安装，`pyproject.toml` 的
`[tool.setuptools.packages.find] where = ["src"]`）。包名取 `mcp` 会**遮蔽官方 SDK**
——`import mcp` 从本包解析，SDK 就再也 import 不进来。名字里带 `_server` 是这一条
约束的直接结果，不是风格偏好。

## 零接触隔离（画布路由面/运行时）

MCP 服务器是**独立进程**：

- 与画布服务器对话只走 HTTP（`client.py`，httpx 异步），基址由环境变量给
  （`config.py`，缺省 `http://127.0.0.1:8001`）；
- **不 import `server/`；对 `canvas/` 仅取无运行时状态的叶子语义模块
  （`value_semantics` 等）——画布路由面/运行时仍零接触**；
- 写操作**一律走路由**，不碰画布文件：服务端那边持锁与栅栏（`persistLocked` /
  写者栅栏），绕过它直写 `canvas.json` 就是绕过全部并发保护；
- 自带对外部依赖只有两个：官方 `mcp` SDK 与 `httpx`。

**三处"进程内"是刻意的例外，都不是绕过网关**：① 纯文本处理（grep / 行窗口 /
markdown 归一，`markdown_text.py`）——同样在工具进程里跑；② `audio_meta` 的
本地 ffprobe（`audio_probe.py`）——同样在工具进程内调用，与网关
无关；③ `ffmpeg` 工具的本机执行（`ffmpeg_runner.py`）——账 377 的判词就是
"做成 MCP 工具、不做 HTTP 版"，**但它的产物仍走既有路由**（入册 ＋ 上画布），不碰
画布文件。三处的判据都写在各自模块头上。

## 与既有代码的关系一览

| 面 | 谁提供 |
|---|---|
| 运输层 | 官方 `mcp` SDK（stdio，`server.py`） |
| 工具名 / 描述 / 入参 schema | 本包的契约表（`schemas.py` 与描述常量） |
| 干活的 | 本仓画布路由（`client.py` 逐个对应，映射说明见该模块的类 docstring） |
| 错误体 | 路由的 `{code, message}` → 工具的可读错误文本（`errors.py`，**不裸抛**） |

## 事件循环规矩

本包**全程异步**：`async def` 体内不许有阻塞调用（工程规范第 1 条，
机器闸（异步阻塞 I/O 检查脚本））。纯文本处理（grep / 行窗口 / markdown
归一）是 CPU 活、无 I/O，直接在事件循环上跑。
"""

from __future__ import annotations

__all__ = ["__version__"]

# 本包自己的版本（独立编号，不跟随宿主应用）：工具面每加一批就抬一次，
# 方便客户端在 `initialize` 的 serverInfo 里认出对面是哪一版。
# 0.4.0：37 件（36 对应 ＋ 1 自造 `read_manual`）＋ `instructions` 短指引。
__version__ = "0.4.0"

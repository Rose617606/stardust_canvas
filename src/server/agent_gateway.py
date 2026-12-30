r"""agent 聊天窗的 WS 服务端面（`/ws` 端点）。

本文件是「前端 agent 聊天窗口」的首包（产品化三件中的第①件；用户已定
「时机已到」）。它承担**服务端半边**：`/ws` 端点、收帧分派与收帧。

★ **「脑接线」包**（用户定案「opencode 随箱 spawn ＋ 脑接线」）在此补了两件：
① `submit_to_brain` 不再是只进不出的桩——真发 POST `${OPENCODE_URL}/session/{id}/message`
（10 s grace_window）；② SSE 泵订阅 `${OPENCODE_URL}/global/event`
并转成 WS 帧（`part_updated` / `part_delta` / `session_idle` / `session_error`）。渲染端 WS
客户端（待办 #1）仍不属本包。★ 脑侧回合错误的线上帧型固定为 **`session_error`**（由推帧桥
发出、渲染端消费），并非常见的 `error`——后者只用于
连接级/重启级失败（运行时重启通知）。

## 复用的四段（每段附行为判据）

| 段 | 行为要求 | 本文件落点 |
|---|---|---|
| 连接入口 | 解析 JSON → 校验 → 分派；解析失败回 `"Invalid JSON"`；分派抛异常回 `GATEWAY_INTERNAL` | `handle_connection` / `_receive_loop` |
| 分派 | 27 个分支；未知类型回 `Unknown message type: ${type}` | `route_message`（只建 `message` 与 `cancel` 两分支，见下文「未建面」） |
| 聊天受理 | 排水守卫 → 解析会话 → 校验 → `message_received` →（发给脑）→ `message_accepted` | `handle_chat_message` |
| 收帧三件 | 错误帧／已收帧／已受理帧 | 三者均用 snake_case 同名 |

**本文件放行的那个闸**（排水守卫）：`is_suspend_draining` 一旦为真，
`message` 即回 `RUNTIME_DRAINING`（可重试）——`lease_heartbeat.py` 模块 docstring
的「消费面」表内，`server/agent_gateway.py` 的 `route_message` 一行**已有消费者**。

## ★ 有意的差异（逐条附撤法；帧协议契约另有记录）

| # | 差异 | 契约要求 | 本文件做法 | 撤法 |
|---|---|---|---|---|
| ① | 未记录的 `session_id` | 会话须先经 `create_session` 建好；认不出就回 `No active session. Create or switch to a session first.` | **就地记一个最小会话**（进程内） | 会话服务（待办 #4）落地时恢复照旧的拒绝路径 |
| ④ | 会话与消息的存续 | 会话挂连接、消息历史存于脑侧 | 会话挂连接（沿旧例）＋ 本仓最小消息记录（`ChatSession.messages`） | 会话服务／脑接上后改用真历史 |
| ⑤ | `defer_if_busy` | 走排队（排队消息一族） | 与 `normal` 共用同一条急投路径 | 排队机制＝待办 #4（本仓 `agent_running` 恒 false，按产品语义也应立即投递） |
| ⑥ | **`GATEWAY_INTERNAL` 错误帧不回 `request_id`**（**按错误帧约定记录**；发送点核对＝`_receive_loop` 中包住 `await self.route_message(...)` 调用的那个 `except`——**不在 `route_message` 内**，其三条 `send_error` 分别是 RUNTIME_DRAINING／GATEWAY_NOT_IMPLEMENTED／GATEWAY_BAD_REQUEST） | 分派抛异常时回 `GATEWAY_INTERNAL` 错误帧（可重试），并带帧请求号——请求号取非空字符串，空或缺失则整键不带 | `send_error(websocket, GATEWAY_INTERNAL, INTERNAL_ERROR_MESSAGE, True)`——**不带第 6 个实参**（`send_error` 的 `request_id` 形参已保留）；同处注释即本差异的现场说明（仅述本仓调用，不含请求号） | **本次不改代码**——当前不可观测：渲染端主聊天窗那条 `message` 本身不带 `request_id`；改码还须重走复核。**兜底三样**：① **触发条件**＝渲染端开始发 `request_id` 之日；② **修法**＝把帧请求号提取封成小函数 ＋ `send_error(..., request_id=…)` 传第 6 个实参 ＋ 补一格测试「帧带非空 `request_id` ＋ 分派抛 → 出错帧带 `request_id`」；③ **落点**＝`_receive_loop` 那条 `send_error`（见左列）。 |

★ **差异 ②／③ 已收口（脑接线包）**：`accepted_by` 不再是占位值
`"pending_brain"`（`submit_to_brain` 回真值 `"opencode_http"` / `"grace_window"`）；
`send_message_accepted` 的 `!session.runtime_session_id` 守卫已按既有规则补回。

## 未建面（回得响亮，不假装）

帧协议定义了 27 个类型，本文件只建 `message` 与 `cancel`。其余回
`GATEWAY_NOT_IMPLEMENTED`（**本边界自造的码**，已记入契约文档）——**不回**
`Unknown message type`：那些类型协议里认识，回"未知"不诚实；也不静默丢弃（本仓规矩）。

另有三个**已知未建**（连接面，不是帧面）：连接期的身份守卫
（本仓 `STARDUST_WORKSPACE_CLAIM` 这一层整体未建，见 `app.py` 中
「`STARDUST_WORKSPACE_*` 是三把锁」一段）／连接注册表的 focused 语义（随
`focus_session` 未建）／断开时的会话 detach（本仓没有可 detach 的脑会话生命周期）。

## 与 `event_bus` 的关系

收帧路径不经过总线（总线只负责**推**：启动期订阅的那一族）。
本文件不碰 `event_bus`；推流面（`part_delta` / `session_idle`）归属待办 #6。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import math
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial
from typing import Any, Final
from urllib.parse import quote, urlsplit

import httpx
from starlette.websockets import WebSocket, WebSocketState

from canvas.text_units import utf16_length
# Why 借 `lease_heartbeat._js_string_of`：JS `String(value)` 那几格（`undefined` / 标量）
# 在本仓的既有落点是它（`node_views._js_string_of` 是另一份既有拷贝，见
# `incremental_layout` 里"本仓库有两个 undefined 哨兵"同族的记录）。**不添第三份**
# （规范第 4 条）；把它收成公共件属另一笔账，记录在契约文档。
from canvas.lease_heartbeat import _js_string_of, is_suspend_draining
from canvas.models import CHANGE_ORIGIN_GENERATION, CHANGE_ORIGIN_USER
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# `@WebSocketGateway({ path: "/ws" })`；渲染端默认连
# `ws://localhost:8001/ws`（`DEFAULT_RUNTIME_CONFIG.wsUrl`）。
WS_PATH: Final = "/ws"

# ★ 「画布变了」那一帧的 `type`。**原样照协议约定**——
# 渲染端按这个串分支（原样 `case "canvas_updated":`），改一个字就断链。
# 出帧时机：服务启动订阅总线后转发。
# ★ **生成来源的帧带增量桶，非生成来源的帧仍只有 `type` ＋ `origin`**。
# 这是对上面"本仓这一帧不带桶"（原有口径）的定向放宽，不是整体改道：
# - 带桶的那一档 = `incremental` 实参非空（服务侧 `_generation_change_payload` 只在三种
#   持久证据下给：生成状态翻转 / 新增占位卡 / 生成链入册的资产节点）；
# - 帧形：`{"type", "origin", "changeOrigin", "sequence", "version", "addedNodes"?,
#   "addedEdges"?, "updatedNodes"?, "removedEdgeIds"?}`——空桶不出现；`sequence` 是本服务
#   **单调递增**的落盘序号；`version` 是**这一笔写完之后盘上那一版**的版本凭证；
#   `changeOrigin` 是**改动来路**（`generation` / `user`，与写者 `origin` 不同维）；
# - 不带桶的那一档：字节与旧帧**原样相同**（`{"type", "origin"}`），旧对端只读 `type`
#   ⇒ 向后兼容；新对端见不到桶就走原来的"整份重取"（`realignAfterServerChange`）。
# ⚠️ **加了桶就会作废的一条论证**（协议约定那句话仍然有效，处理方式已落地）：服务侧那一跳
# 通知是**锁外** `await` 的（锁内同步 emit 时不会交错），并发两个写者时**两发通知可以交错**。
# 没有桶时"乱序不可观测"（接收侧只去拉最新）；带桶之后乱序会把旧状态并回活图。
# ⇒ 增量帧带 `sequence`，接收侧丢弃 `sequence <= 已见最大值` 的帧（前端
# `useCanvasDocument.applyServerCanvasUpdate` 的序号闸）。**别只加桶、不带序号。**
CANVAS_UPDATED_FRAME_TYPE: Final = "canvas_updated"

# 增量帧里允许出现的桶键（**原样**与 `applyIncremental` 读的键同名，
#  一族；也是前端 `canvasSocket.ts` 解析器的白名单）。`sequence` 单独列出
# ——它是序列号，不是桶。顺序＝出帧键序。
CANVAS_UPDATED_BUCKET_KEYS: Final = (
    "addedNodes",
    "addedEdges",
    "updatedNodes",
    "removedEdgeIds",
)
CANVAS_UPDATED_SEQUENCE_KEY: Final = "sequence"

# ★ 增量帧里的**版本凭证**键。值＝这一笔写完之后盘上那一版的
# 版本凭证（`canvas.service.canvas_version` 的稳定哈希）。
# Why 非有它不可：生成是**服务端写**，接收侧走"就地合并"而不重新 GET ⇒ 手里那张保存
# 凭证仍是写之前的版本，下一次整份保存必被版本闸拒（409 `CANVAS_STALE_VERSION_REJECTED`；
# 现场 base 与盘上版本不同）。帧带上"这一帧对应的版本"，接收侧
# 合并完成后即可换发，无需再发一次 GET。
# 与 `sequence` 同族：两者都是"这一笔写"的元数据，所以一起排在桶之前。没有桶的帧
# （非生成写）**不带它**——那一档接收侧会整份重取，GET 的响应头就是最新凭证。
CANVAS_UPDATED_VERSION_KEY: Final = "version"

# ★ 增量帧的**改动来路**键——`"generation"`（生成链落卡）或
# `"user"`（用户操作：粘贴/拖入/编辑）。**与帧上已有的 `origin` 是两个维度**：那个是
# **写者**（internal/mcp，见下面那段），这个是**这一笔的性质**。
# Why 非有它不可：桶只表明"值得就地合并"——用户跨窗口粘贴一批带来源边的 comfyui
# 资产，桶与生成落卡原样同形；前端按桶判"生成完成"就闪了一次没有发生的生成。
# 值域/语义的单一事实源在 `canvas.models.CanvasChangeOrigin`；本层只做**出网前的硬校验**
# （缺键/域外一个字节都不发）。
CANVAS_UPDATED_CHANGE_ORIGIN_KEY: Final = "changeOrigin"

# 增量帧必须带来路标记，且只认这两值。`"user"` 是**显式**的"用户操作"，不是缺省
# 兜底——缺键照样抛：旧帧缺键是**接收侧**的退化档（新版前端按"不闪"处理），拼帧这
# 一端必须每次都说清楚。
CANVAS_UPDATED_CHANGE_ORIGINS: Final = (CHANGE_ORIGIN_GENERATION, CHANGE_ORIGIN_USER)

# 上面那一帧的 `origin` 取值——**本仓的取值域是写者值**，照实标出来：
# - 另一套取值域记的是**改动种类**（实扫 `origin: "…"`：`generation-status` ×11、
#   `mcp-write` ×6、`user-add` ×3、`reconcile` ×2、`initial` ×2、`agent` ×2、
#   `restore` / `renderer` / `manual` 各 ×1），消费侧按它分支（
#   `isAuthoritativeReconcile` / `isGenerationStatusUpdate` / `suppressNewNodeAffordances`）；
# - 本仓的写漏斗（`Canvas._notify_canvas_changed`）只知道**写者**（`WriteSource`
#   ＝ `"renderer" | "internal" | "mcp"`），不知道"这一笔算哪一类改动"——那是各调用点
#   才知道的事，把它搬进漏斗要么改**每个调用点**的签名（AST 实扫：`replace_canvas(...)`
#   **28 处**；早先 grep 口径写过的 ~~41~~ **作废**）、
#   要么在漏斗里猜。
# ⇒ 本仓这一格发**写者**值（今天只可能是 `"internal"` / `"mcp"`；`"renderer"` 永不出现
#   ——那条路根本不发，见服务侧判据②）。**接收侧不按它分支**（本仓接收侧只有"去拉一次"
#   一条路）⇒ 这个键今天是**诊断信息**：真机日志靠它分辨这一帧是哪条写路径产生的。
#   哪天真要按种类的语义分支，得先把"种类"搬到调用点（那时这张词表按那九个值收口）。
CANVAS_UPDATED_ORIGIN_SOURCES: Final = ("internal", "mcp")

# ── 校验用的两个上限（/ ，构造函数里的 `this.MAX_*`）──────
MAX_CONTENT_LENGTH: Final = 1e5
MAX_SESSION_FIELD_LENGTH: Final = 256

# `QUEUED_USER_MESSAGE_LIMIT = 20`——`isQueuedMessageIdList` 用它
QUEUED_USER_MESSAGE_LIMIT: Final = 20

# ── 错误码。前四个沿用 `ErrorCodes` 的**值**；最后一个
#    是本边界自造的（协议约定没有"这一类我还没实现"这个概念）────────────────────────
GATEWAY_BAD_REQUEST: Final = "GATEWAY_BAD_REQUEST"
GATEWAY_INTERNAL: Final = "GATEWAY_INTERNAL"
RUNTIME_DRAINING: Final = "RUNTIME_DRAINING"
GATEWAY_NOT_IMPLEMENTED: Final = "GATEWAY_NOT_IMPLEMENTED"

# 回给调用方的那几句文案。**原样照协议约定**（客户端可能按这句话做分支，
# 意译一句"意思差不多"的就断了那条链）。
INVALID_JSON_MESSAGE: Final = "Invalid JSON"
INTERNAL_ERROR_MESSAGE: Final = "An internal error occurred."
NO_ACTIVE_SESSION_MESSAGE: Final = (
    "No active session. Create or switch to a session first."
)
CONTENT_REQUIRED_MESSAGE: Final = "Message content is required."
PAYLOAD_REQUIRED_MESSAGE: Final = "Message content or attachments required."
CONTENT_TOO_LONG_MESSAGE: Final = "Message content is too long."
DELIVERY_INVALID_MESSAGE: Final = "Invalid message delivery policy."
CLIENT_MESSAGE_ID_INVALID_MESSAGE: Final = "Invalid client message id."
QUEUE_ANCHOR_INVALID_MESSAGE: Final = "Queued message anchor is invalid."
MODEL_INVALID_MESSAGE: Final = "Invalid message model."
ATTACHMENTS_INVALID_MESSAGE: Final = "Invalid message attachments."
DRAINING_MESSAGE: Final = "Runtime is being suspended. Retry shortly."
UNKNOWN_TYPE_MESSAGE_PREFIX: Final = "Unknown message type: "
NOT_IMPLEMENTED_MESSAGE_PREFIX: Final = "Not implemented yet: "

# `delivery` 的两个合法取值：非空且限于 "normal" / "defer_if_busy"。
DELIVERY_NORMAL: Final = "normal"
DELIVERY_DEFER_IF_BUSY: Final = "defer_if_busy"
MESSAGE_DELIVERY_VALUES: Final = (DELIVERY_NORMAL, DELIVERY_DEFER_IF_BUSY)

# ── `cancel` 帧（`case "cancel":`）──────────────────────
CANCEL_FRAME_TYPE: Final = "cancel"
# `CANCEL_SOURCES`原样。
CANCEL_SOURCES: Final = (
    "message_stop_button",
    "plugin_chat_cancel",
    "stall_banner_stop",
    "unknown",
)
# `validateCancelMessage`的三句原样文案。
CANCEL_NO_ACTIVE_SESSION_MESSAGE: Final = "No active session."
CANCEL_SESSION_ID_INVALID_MESSAGE: Final = "Session ID is invalid."
CANCEL_SOURCE_INVALID_MESSAGE: Final = "Cancel source is invalid."
CANCEL_REASON_INVALID_MESSAGE: Final = "Cancel reason is invalid."
SESSION_CANCELLED_FRAME_TYPE: Final = "session_cancelled"
# 推帧型——本文件新代码只引这三处；
# 既有字面量按「不顺手改」的规矩留在原地。
SESSION_IDLE_FRAME_TYPE: Final = "session_idle"
PART_UPDATED_FRAME_TYPE: Final = "part_updated"
DONE_FRAME_TYPE: Final = "done"

# ── 回合终态兜底────────────────────────────────────────
# 现场：模型回空流 ⇒ 脑侧 assistant 只有 `step-finish`，没有 text / error，
# 而 `session.idle` 也没来 ⇒ 网关一条终态都不发 ⇒ UI 永久忙。
# 判据：回合结束有两个可观测信号——
#   ① 脑的 `POST /session/{id}/message` 返回（`_post_brain_message` 的 docstring：
#      `read=None`，这一发一直挂到整轮 turn 结束）——空流现场走的就是这一条；
#   ② SSE 依赖服务 EOF（正常关流或传输层异常）。
# 两个信号都可能**早于**在途的 SSE 终态事件到达（两条连接没有顺序保证），所以
# 信号①之后留一个收尾窗口；窗口内终态到了，兜底自动作废。
# Why 2 s：兜底是**最后手段**（正常回合在窗口内必有终态）；窗口越长，越不会抢在
# 用户刚点的"停止"之前插一条终态（取消帧处理晚于窗口时会把 UI 从"已停止"翻成"完成"）。
# 现场代价：空回复要多等 2 s 才解忙——远比原来的"永久忙"好。
TURN_END_FINALIZE_GRACE_SECONDS: Final = 2.0

# 空回复的**空态**（"不是失败"）：一条合成 text part ＋ 正常完成终态。
# Why 合成一条 part：现有帧表里没有"空态"这一型；渲染端只把 text part 画成助手
# 文本（`chatMessages.tsapplyPartUpdated`），这是唯一能让用户看见"模型没回内容"
# 而又不弹错误气泡的现有协议形状（不改 web 生产件）。
EMPTY_REPLY_NOTICE: Final = "模型这次没有返回内容。"
EMPTY_REPLY_PART_ID_PREFIX: Final = "gateway-empty-reply"

# ── 脑（opencode）接线────────────────────────────────────
# 契约：`POST ${OPENCODE_URL}/session/{id}/message`（body `parts:[{text}]`）；
# 10 秒内无错误即视为已受理（`SEND_ACCEPT_TIMEOUT_MS = 1e4`；竞态处理见实现）；
# 回值两档 `"opencode_http"` / `"grace_window"`。SSE：`${OPENCODE_URL}/global/event`。
OPENCODE_URL_ENV: Final = "OPENCODE_URL"

# 缺省地址（`DEFAULT_OPENCODE_URL = "http://127.0.0.1:4096"`）。
DEFAULT_OPENCODE_URL: Final = "http://127.0.0.1:4096"

# `SEND_ACCEPT_TIMEOUT_MS = 1e4`。
SEND_ACCEPT_TIMEOUT_SECONDS: Final = 10.0

# `RUNTIME_FETCH_DEADLINES_MS`：建会话/控制写 15 s、便宜读 5 s。
BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS: Final = 15.0
BRAIN_CHEAP_READ_TIMEOUT_SECONDS: Final = 5.0
BRAIN_CONNECT_TIMEOUT_SECONDS: Final = 5.0

# SSE 重连退避（`RECONNECT_DELAY_INITIAL = 1e3`、`RECONNECT_DELAY_MAX = 3e4`，
# 退避复位 、翻倍）。
SSE_RECONNECT_DELAY_INITIAL_SECONDS: Final = 1.0
SSE_RECONNECT_DELAY_MAX_SECONDS: Final = 30.0

# 发消息前等 SSE 流就绪的上限（`EVENT_STREAM_READY_TIMEOUT_MS = 1e4`，
# 等待点）。Why 必须等：订阅晚于首轮事件就会丢 `message.part.*`，
# 渲染端只见 `session_idle`、看不到回复。
EVENT_STREAM_READY_TIMEOUT_SECONDS: Final = 10.0

# 建运行时会话用的 agent 名（`ensureSession` → `createSession(session.name, "media-agent", …)`，
RUNTIME_SESSION_AGENT_NAME: Final = "media-agent"

# `accepted_by` 的两个真值。
ACCEPTED_BY_OPENCODE_HTTP: Final = "opencode_http"
ACCEPTED_BY_GRACE_WINDOW: Final = "grace_window"

# 脑侧错误码（`ErrorCodes` 的值）。
NETWORK_TIMEOUT: Final = "NETWORK_TIMEOUT"
NETWORK_UNREACHABLE: Final = "NETWORK_UNREACHABLE"
RUNTIME_SESSION_ERROR: Final = "RUNTIME_SESSION_ERROR"
RUNTIME_STREAM_ERROR: Final = "RUNTIME_STREAM_ERROR"
RUNTIME_CONNECTION_LOST: Final = "RUNTIME_CONNECTION_LOST"

# 回给用户的那几句——**原样**，客户端可能按文案分支。
GENERIC_RUNTIME_MESSAGE: Final = "The agent runtime returned an error. Please retry."
NETWORK_TIMEOUT_MESSAGE: Final = "The request timed out. Please retry."
NETWORK_UNAVAILABLE_MESSAGE: Final = "The connection was interrupted. Please retry."
# 同步发消息那条路的兜底文案（`normalizeRuntimeDeliveryError(err, "Failed to process message.")`，
# 事件流未就绪也走这句。
PROCESS_MESSAGE_FAILED_MESSAGE: Final = "Failed to process message."

# 日志里带出的脑侧错误文本上限（防一个超长 provider 响应把日志撑爆）。
BRAIN_ERROR_LOG_MAX_CHARS: Final = 500

# SSE 事件类型（`handleEvent` 的 switch）。
BRAIN_PART_DELTA_EVENT: Final = "message.part.delta"
BRAIN_PART_UPDATED_EVENT: Final = "message.part.updated"
BRAIN_MESSAGE_UPDATED_EVENT: Final = "message.updated"
BRAIN_SESSION_IDLE_EVENT: Final = "session.idle"
BRAIN_SESSION_ERROR_EVENT: Final = "session.error"
BRAIN_SESSION_CREATED_EVENT: Final = "session.created"
BRAIN_SESSION_UPDATED_EVENT: Final = "session.updated"
BRAIN_SESSION_DELETED_EVENT: Final = "session.deleted"

# `SessionEventBridge.MAX_TRACKED_MESSAGE_ROLES = 200`：messageID→role
# 映射的容量；满了丢最旧一条。
MAX_TRACKED_MESSAGE_ROLES: Final = 200

# JS `undefined` 哨兵（`JSON.stringify` 会**丢掉**值为 `undefined` 的键——不是写成 null）。
# 本仓已有五个同族的模块级哨兵（`zip_helpers` / `document_edit` / `group_layout` /
# `group_ops` / `placeholder_batch` 各一个）；它们是**模块私有**的，靠 `is` 认自己那一个，
# 这里照同一条规矩再立一个（不跨模块借，免得 `is` 判据认错人）。
JS_UNDEFINED: Any = object()

# `routeMessage` 认识、**本包未建**的 25 个 case（逐条如下）。
# 协议约定一共 27 个 case；`message`（第 13 个）与 `cancel`（第 17 个）已建）。表里每一行
# 都要能指出它在协议约定哪一行——这是"回 `GATEWAY_NOT_IMPLEMENTED` 而不是
# `Unknown message type`"的判据依据。
KNOWN_UNBUILT_FRAME_TYPES: Final = frozenset(
    {
        "ping",  # （回 pong；渲染端不发它）
        "create_session",
        "restore_session",
        "switch_session",
        "fork_session",
        "list_sessions",
        "get_session_tree",
        "delete_session",
        "focus_session",
        "rename_session",
        "update_model",
        "update_selected_media_models",
        "cancel_queued_user_message",
        "send_queued_user_message_now",
        "reorder_queued_user_messages",
        "user_reply",
        "skill_gui_event",
        "question_reply",
        "question_reject",
        "loop_guard_reply",
        "set_mode",
        "tool_confirm_reply",
        "credit_threshold_reply",
        "set_credit_reminder_config",
        "client_dialog_closed",
    }
)


# `message` 帧里**收下但不处理**的字段（按帧约定）：它们的消费端属会话服务／
# 编辑面（待办 #4 一族），本包不建——但**不许静默吞掉**，`handle_chat_message` 见到就记一条。
# 名单＝尚未接消费端的那些（`attachment_refs` 起 9 个）。
UNBUILT_MESSAGE_FIELDS: Final = (
    "attachment_refs",
    "document_edit_request",
    "text_edit_context",
    "plugin_edit_context",
    "language_detection_text",
    "browser_context",
    "async",
    "group_id",
    "source_type",
)

# ── 画布节点引用 → 可见清单 ──
# 那一块由 `resolveAttachments`里的 `buildAssetContext` 产出，最后拼在
# 发给脑的正文之前；本包原来只把 `canvas_node_attachments` 当"有载荷"的证据
# （`validate_message`），没有人消费它。这里补上那一跳。
# 块形状原样照协议约定：`<canvas_intent>` 包住 `You have N canvas node(s) attached:` 与
# 逐行 `- nodeId="…" (path: …)`。协议约定行尾还有 `model` / `connected to` 两段——那需要
# 查画布服务（`canvasService.getNodeDetails`），本包没有那一层；帧里自带
# `type/name/assetId`，就只翻帧里真有的字段（差异已记录在案）。
CANVAS_INTENT_OPEN_TAG: Final = "<canvas_intent>"
CANVAS_INTENT_CLOSE_TAG: Final = "</canvas_intent>"
CANVAS_INTENT_NOUN_SINGULAR: Final = "canvas node"
CANVAS_INTENT_NOUN_PLURAL: Final = "canvas nodes"

# 清单行尾允许出现的可选字段（键＝帧里的键，值＝行里印出来的标签）。
CANVAS_INTENT_OPTIONAL_FIELDS: Final = (
    ("name", "name"),
    ("type", "type"),
    ("assetId", "assetId"),
)

# ── 聊天附件（用户定案：输入区文件选择必须真附加，不做假按钮）──
# 形态与画布节点引用那一条（`_compose_canvas_intent_block`）一致：
# 文件经 `/api/upload` 真落进工作区后，把它的相对路径拼进正文的 `<attachments>`
# 块——脑（agent）本来就能读工作区文件，拿到路径即可自行打开。
# ⚠️ 不发明 OpenCode 的 `file` part 形状：那条链在本仓没有可验证的参照（`submit_to_brain`
# 的 docstring 已记录 `file` part 属未建），凭记忆写一个协议形状会把"传不过去"变成
# "脑返回 400"。路径块是**真能读**的最小传递。
ATTACHMENTS_OPEN_TAG: Final = "<attachments>"
ATTACHMENTS_CLOSE_TAG: Final = "</attachments>"
ATTACHMENT_NOUN_SINGULAR: Final = "file"
ATTACHMENT_NOUN_PLURAL: Final = "files"

# ── 本会话选定的媒体模型（用户定案：模型弹窗四类，媒体三类选了要真用上）──
# 形态照 `_compose_canvas_intent_block`（注入正文的清单块）：
#   <media_models>
#   The user selected these generation models for this conversation:
#   - image: <id> (name: …)
#   - video: <id>
#   - audio: <id>
#   </media_models>
# 让 agent 调 `generate_image` / `generate_video` / `generate_audio_speech`
# （MCP 生成工具模块）时用这里的 `model_id`。
# ⚠️ 记录：这是**指示性**注入（模型自己照办），不是强约束——真正把它钉死的做法是网关
# 在工具调用参数上覆写，那一层在本次不做（工具调用面不归聊天线改）。
MEDIA_MODELS_OPEN_TAG: Final = "<media_models>"
MEDIA_MODELS_CLOSE_TAG: Final = "</media_models>"
MEDIA_MODELS_HEADER: Final = (
    "The user selected these generation models for this conversation:"
)
# 帧里的键 → 清单行标签（顺序即输出顺序）。
MEDIA_MODEL_KEYS: Final = (
    ("image", "image"),
    ("video", "video"),
    ("audio", "audio"),
)

# ── 本轮指定技能（用户终稿：「还是要用户选中再加载 skill」）──
# **不做常驻清单注入**：agent 不会自动看到或加载任何技能。只有用户在选择页点选
# （chip）→ 帧带 `selected_skills` → 这里才拼一个 `<skills>` 指令块，告诉脑
# 「本轮用 `skill` 工具加载并遵循这些技能」。没选 ⇒ 正文一个字节都不加。
SKILLS_SELECTED_OPEN_TAG: Final = "<skills>"
SKILLS_SELECTED_CLOSE_TAG: Final = "</skills>"
SKILLS_SELECTED_HEADER: Final = (
    "The user pinned these skills for this turn. Load each one with the `skill` "
    "tool and follow it before doing the task:"
)

# ── 当前项目（用户拍板「只许当前项目」）──
# 形态照上面几条清单块：一条 XML 壳挂在正文最前，告诉脑"这一轮在哪个项目里"。
# ⚠️ **只印名字，绝不印路径**：工作区目录来自用户机器（`C:/Users/<用户名>/…`），
# 把它拼进每一次发给脑的正文等于外泄本机目录结构；工具面本来就按当前工作区解析，
# 脑不需要路径。名字＝工作区目录名（与 `server/projects.py::_entry_for` 的
# `name: directory.name` 同一口径，也就是 UI 上显示的那个项目名）。
# 第二行是**约束**：建/切项目已经从 MCP `project` 工具撤掉，在这里再说一遍，
# 省掉一次必被拒的工具调用，并明确"要换项目 ⇒ 请用户自己在应用里切"。
CURRENT_PROJECT_OPEN_TAG: Final = "<current_project>"
CURRENT_PROJECT_CLOSE_TAG: Final = "</current_project>"
CURRENT_PROJECT_HEADER_TEMPLATE: Final = 'The user is working in the project "{name}".'
CURRENT_PROJECT_CONSTRAINT: Final = (
    "Canvas, asset, and memory work in this conversation targets this project. "
    "You cannot create or switch projects; when the user wants another project, "
    "ask them to switch it in the app."
)


def _now_ms() -> int:
    """`Date.now`：Unix 毫秒，且**必须是整数**——这一格不接受浮点。"""
    return int(time.time() * 1000)


def _js_length_truthy(value: Any) -> bool:
    """`value?.length` 的 JS 真值口径（`hasMessagePayload` 即此语义）。

    共三格：`undefined`/`null`（包括缺键）→ 假；字符串或数组 → `.length > 0`；
    **其余情况一律为假**——JS 对象没有 `.length`（值为 `undefined`），数字同样没有。
    ⚠️ 因而 `len(value)` 的写法不正确：`{"a": 1}` 在脚本侧为假、Python 的 `len` 却得 1。
    """
    if isinstance(value, (str, list, tuple)):
        return len(value) > 0
    return False


def _js_array_of_message_ids(value: Any) -> bool:
    """`isQueuedMessageIdList` 的校验判据：

    - 必须是数组、非空，且长度 ≤ `QUEUED_USER_MESSAGE_LIMIT`；
    - 每项均为字符串，经 JS trim 后非空，且 UTF-16 码元长度 ≤ `MAX_SESSION_FIELD_LENGTH`。

    `id.trim` 走的是 **JS trim**（覆盖 25 个码位，`value_semantics.trim_text`）；`id.length` 按
    **UTF-16 码元**计（`utf16_length`）。
    """
    return (
        isinstance(value, list)
        and 0 < len(value) <= QUEUED_USER_MESSAGE_LIMIT
        and all(
            isinstance(item, str)
            and trim_text(item) != ""
            and utf16_length(item) <= MAX_SESSION_FIELD_LENGTH
            for item in value
        )
    )


def _escape_xml_content(value: str) -> str:
    """`escapeXmlContent` 的五个字符外加**换行**两格（加固处理）。

    清单本身带 XML 壳；字段里出现一个 `<` / `&` 就足以截断壳（模型读到的行会变成新标签）。

    ★ 转义表只处理 `& < > " '` 五字符，**不转 `\\n` / `\\r`**——而本包清单是
    **按行**提供给模型的结构（`- nodeId="…" (path: …)`），一个换行就能把一行劈成两行，
    伪造出一条看似合法的 `- nodeId="…"` 条目（提示注入：让模型把不存在的节点当成
    引用）。⇒ 两个换行符一律转实体：`\\r`→`&#13;`、`\\n`→`&#10;`；**`\\r\\n` 因此成为两个
    实体**（`&#13;&#10;`），不能只转 `\\n`（否则 `\\r` 仍会在某些下游按行断开）。
    转义后的实体由模型侧按文本读取，行结构不会被破坏。

    ★ 次序本身也是判据：**换行两格必须放在五字符链的最后**（不得前移）。若先转
    `\\n`→`&#10;`，随后第一步 `&`→`&amp;` 会把实体自身转成 `&amp;#10;`——安全，但模型
    看到的是乱码实体；且这会静默改变五字符路径的行为（硬判据 3）。
    """
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
        # 换行两格恒在链尾（理由见 docstring 末段）；\r\n 依次得到 &#13;&#10;，不特判。
        .replace("\r", "&#13;")
        .replace("\n", "&#10;")
    )


def _read_canvas_node_attachment(value: Any) -> dict[str, str] | None:
    """一条 `canvas_node_attachments` → 净化后的字段表；不合格回 `None` 并记一条 warn。

    判据是"id 与 path 都是非空字符串"：
    - 协议要求对每条 `a.path` 调用 `storage.safeResolve(a.path)`，失败即 `log.warn` 并丢弃
      ——本包没有文件系统这一跳，改用同义的形状闸；
    - 协议要求按 `a.nodeId` 去重，id 缺失便无法去重，按不合格处理。
    """
    if not isinstance(value, dict):
        logger.warning("[ws] canvas_node_attachments 里有一条不是对象，跳过：%r", value)
        return None
    node_id = value.get("id")
    if not isinstance(node_id, str) or trim_text(node_id) == "":
        logger.warning(
            "[ws] canvas_node_attachments 条目缺 id（须为非空字符串），跳过：%r", value
        )
        return None
    path = value.get("path")
    if not isinstance(path, str) or path == "":
        logger.warning(
            "[ws] canvas_node_attachments 条目缺 path（同路径解析器同样会丢），跳过：%r",
            value,
        )
        return None
    fields: dict[str, str] = {"id": node_id, "path": path}
    for key, _label in CANVAS_INTENT_OPTIONAL_FIELDS:
        raw = value.get(key)
        if isinstance(raw, str) and trim_text(raw) != "":
            fields[key] = raw
    return fields


def _compose_canvas_intent_block(attachments: Any) -> str | None:
    """把 `canvas_node_attachments` 转成注入正文的 `<canvas_intent>` 清单。

    对应物＝`buildCanvasIntentBlock`的返回串：
      - 空表返回 `null`（正文一个字节也不加）；
      - 键取 `nodeId` 做去重，次序保留**首次出现**（`uniqueByNodeId` 为 Map，协议下天然如此）；
      - 首行写 `You have N canvas node(s) attached:`，随后每行形如 `- nodeId="…" (path: …)`；
      - 整块套在 `<canvas_intent>` / `</canvas_intent>` 壳里，字段先过 `escapeXmlContent`。

    ⚠️ 形状闸必须由消费端自己做：`validate_message` 只按 JS `.length` 判真
    ，字符串 `"x"` 也能通过——不判类型就会 `for` 字符、当场 AttributeError。
    """
    if not isinstance(attachments, list):
        if attachments is not None:
            logger.warning(
                "[ws] canvas_node_attachments 不是数组（JS .length 判真但形状不对），不注入：%r",
                attachments,
            )
        return None
    ordered: dict[str, dict[str, str]] = {}
    for entry in attachments:
        node = _read_canvas_node_attachment(entry)
        if node is None or node["id"] in ordered:
            continue
        ordered[node["id"]] = node
    if not ordered:
        return None
    count = len(ordered)
    noun = CANVAS_INTENT_NOUN_SINGULAR if count == 1 else CANVAS_INTENT_NOUN_PLURAL
    lines = [CANVAS_INTENT_OPEN_TAG, f"You have {count} {noun} attached:"]
    for node in ordered.values():
        extras = [
            f"{label}: {_escape_xml_content(node[key])}"
            for key, label in CANVAS_INTENT_OPTIONAL_FIELDS
            if key in node
        ]
        suffix = f" — {'; '.join(extras)}" if extras else ""
        lines.append(
            f'- nodeId="{_escape_xml_content(node["id"])}" '
            f"(path: {_escape_xml_content(node['path'])}){suffix}"
        )
    lines.append(CANVAS_INTENT_CLOSE_TAG)
    logger.info("[ws] 画布节点引用清单已生成：%d 条（注入正文之前）", count)
    return "\n".join(lines)


def _read_file_attachment(value: Any) -> dict[str, str] | None:
    """一条 `attachments` → 净化后的字段表；不合格回 `None` 并记一条 warn。

    判据＝`path` 为非空字符串（它是 `/api/upload` 返回的真实落点，也是脑唯一可用的东西）；
    `name` / `mime` 均可选，只用于清单可读性。**此处不碰文件系统**——路径是否存在由
    上传接口的返回值保证，网关多一次 stat 只会在网络盘上增加延迟。
    """
    if not isinstance(value, dict):
        logger.warning("[ws] attachments 里有一条不是对象，跳过：%r", value)
        return None
    path = value.get("path")
    if not isinstance(path, str) or path == "":
        logger.warning(
            "[ws] attachments 条目缺 path（须为非空字符串），跳过：%r", value
        )
        return None
    fields: dict[str, str] = {"path": path}
    for key in ("name", "mime"):
        raw = value.get(key)
        if isinstance(raw, str) and trim_text(raw) != "":
            fields[key] = raw
    return fields


def _is_file_attachment_list(value: Any) -> bool:
    """`attachments` 的形状闸：必须是数组，且**每一项**都是带非空 `path` 的对象。

    Why 逐条从严：附件属于"用户以为已经传上去"的东西，混入一条坏项却照发，等于给出
    一个不存在的文件路径——宁可整条拒绝（客户端能看到 error 帧），也不发半份。
    """
    if not isinstance(value, list):
        return False
    return all(
        isinstance(entry, dict)
        and isinstance(entry.get("path"), str)
        and entry.get("path") != ""
        for entry in value
    )


def _compose_attachment_block(attachments: Any) -> str | None:
    """把 `attachments` 转成注入正文的 `<attachments>` 清单（与画布块同一形态）。

    - 空表或形状不符 → `None`（正文一个字节也不加）；
    - 以 `path` 为键去重，次序保留**首次出现**；
    - 首行写 `You have N file(s) attached:`，随后每行 `- path (name: …)`，
      整块套在 `<attachments>` / `</attachments>` 壳里，字段先过 `escapeXmlContent`。

    Why 采用路径块而非协议里的 `file` part：见 `ATTACHMENTS_OPEN_TAG` 上方的记录。
    """
    if not isinstance(attachments, list):
        if attachments is not None:
            logger.warning(
                "[ws] attachments 不是数组（JS .length 判真但形状不对），不注入：%r",
                attachments,
            )
        return None
    ordered: dict[str, dict[str, str]] = {}
    for entry in attachments:
        file = _read_file_attachment(entry)
        if file is None or file["path"] in ordered:
            continue
        ordered[file["path"]] = file
    if not ordered:
        return None
    count = len(ordered)
    noun = ATTACHMENT_NOUN_SINGULAR if count == 1 else ATTACHMENT_NOUN_PLURAL
    lines = [ATTACHMENTS_OPEN_TAG, f"You have {count} {noun} attached:"]
    for file in ordered.values():
        suffix = (
            f" (name: {_escape_xml_content(file['name'])})" if "name" in file else ""
        )
        lines.append(f"- {_escape_xml_content(file['path'])}{suffix}")
    lines.append(ATTACHMENTS_CLOSE_TAG)
    logger.info("[ws] 聊天附件清单已生成：%d 条（注入正文之前）", count)
    return "\n".join(lines)


def _compose_media_models_block(value: Any) -> str | None:
    """把 `selected_media_models` 转成注入正文的 `<media_models>` 清单。

    - 形状不符/三键全空 → `None`（正文不加任何一个字节）；
    - 只列确实给了的类目（`image` / `video` / `audio`），其值必须为非空字符串；
    - 行形如 `- image: <id>`（id 过 `escapeXmlContent`）。

    Why 需要这一块：媒体模型不同于语言模型——它不进 `message.model`（那属于脑的选择），
    而是供 agent **调用生成工具时**使用。工具参数面本次不归聊天线改，因此沿用
    `canvas_intent` 的"清单注入"路子，交给模型自行照办。
    """
    if not isinstance(value, dict):
        if value is not None:
            logger.warning(
                "[ws] selected_media_models 不是对象，不注入：%r", value
            )
        return None
    lines: list[str] = []
    for key, label in MEDIA_MODEL_KEYS:
        raw = value.get(key)
        if isinstance(raw, str) and trim_text(raw) != "":
            lines.append(f"- {label}: {_escape_xml_content(raw)}")
    if not lines:
        return None
    logger.info("[ws] 媒体模型清单已生成：%d 条（注入正文之前）", len(lines))
    return "\n".join(
        [MEDIA_MODELS_OPEN_TAG, MEDIA_MODELS_HEADER, *lines, MEDIA_MODELS_CLOSE_TAG]
    )


def _read_selected_skills(value: Any) -> list[str]:
    """`selected_skills` → 去重后的技能名列表；非法项**丢弃并 warn**（不静默）。"""
    if value is None:
        return []
    if not isinstance(value, list):
        logger.warning("[ws] selected_skills 不是数组，忽略：%r", value)
        return []
    names: list[str] = []
    for entry in value:
        if isinstance(entry, str) and trim_text(entry) != "":
            if entry not in names:
                names.append(entry)
        else:
            logger.warning(
                "[ws] selected_skills 里有一条不是非空字符串，丢弃：%r", entry
            )
    return names


def _compose_selected_skills_block(names: list[str]) -> str | None:
    """本轮强制技能 → `<skills>` 块；空表回 `None`（正文不加任何字节）。"""
    if not names:
        return None
    lines = [SKILLS_SELECTED_OPEN_TAG, SKILLS_SELECTED_HEADER]
    lines.extend(f"- {_escape_xml_content(name)}" for name in names)
    lines.append(SKILLS_SELECTED_CLOSE_TAG)
    logger.info("[ws] 本轮指定技能清单已生成：%d 条", len(names))
    return "\n".join(lines)


def _compose_current_project_block(name: Any) -> str | None:
    """当前项目名 → 注入正文的 `<current_project>` 块；拿不到名字回 `None`。

    - 形状不符/空串 → `None`（正文不加任何一个字节）；
    - 块里**只放名字**：路径不越过这一层（见常量段那两行 Why）；
    - 名字过 `escapeXmlContent`：目录名可由用户自定，一个 `<` / 换行就能截断壳或
      伪造出下一行（同一族：`_escape_xml_content` 连换行一起转实体）。
    """
    if not isinstance(name, str) or trim_text(name) == "":
        return None
    lines = [
        CURRENT_PROJECT_OPEN_TAG,
        CURRENT_PROJECT_HEADER_TEMPLATE.format(
            name=_escape_xml_content(trim_text(name))
        ),
        CURRENT_PROJECT_CONSTRAINT,
        CURRENT_PROJECT_CLOSE_TAG,
    ]
    logger.info("[ws] 当前项目块已生成（注入正文之前）")
    return "\n".join(lines)


def _read_message_model(value: Any) -> dict[str, str] | None:
    """`message.model` → `{providerID, modelID}`；不合格回 `None`。

    该形状对应 OpenCode HTTP API 的 `model` 字段（`{providerID, modelID}`）。**本仓没有
    可对照的 SDK 类型**（`@opencode-ai` 未装、docs 无记载），因此这里仅做"两个非空字符串"
    形状闸：不合法整条拒绝（响亮），合法就直接转给脑。真脑若回 400，错误帧会带上
    `RUNTIME_STREAM_ERROR`——不静默。
    """
    if not isinstance(value, dict):
        return None
    provider_id = value.get("providerID")
    model_id = value.get("modelID")
    if not isinstance(provider_id, str) or trim_text(provider_id) == "":
        return None
    if not isinstance(model_id, str) or trim_text(model_id) == "":
        return None
    return {"providerID": provider_id, "modelID": model_id}


def _reject_non_finite_json_constant(name: str) -> Any:
    """`json.loads` 的 `parse_constant`：**照 `JSON.parse` 拒掉 `NaN` / `±Infinity`**。

    Why 要加这一跳：Python 的 `json.loads` 缺省把 `NaN` 解析成 float（`allow_nan=True`），
    可是 JS 的 `JSON.parse("NaN")` 会**抛错**（`NaN` 并非合法 JSON 字面量）。缺了这一格，
    客户端发 `{"type":"message","content":NaN}` 就会落入"content 不是字符串"那一格，
    回出 `Message content is required.`——跟协议里的 `Invalid JSON` 不是同一句话。
    """
    raise ValueError(f"{name} is not valid JSON")


def _positive_timeout_or_default(value: Any, default: float, name: str) -> float:
    """构造参数里的超时注入点：非正/非有限数 → 记 error 并回默认值（不静默）。

    Why 需要这一跳：`SEND_ACCEPT_TIMEOUT_SECONDS` 是既定契约值（10 s），**不得改小**；
    测试若要缩短等待，只能走注入点。注入值本身也是外部输入，非法值必须响亮落日志，
    否则 `asyncio.wait(timeout=0/-1)` 会让所有消息立刻走 grace_window。
    """
    numeric: float | None = None
    if not isinstance(value, bool) and isinstance(value, (int, float)):
        try:
            numeric = float(value)
        except (TypeError, ValueError, OverflowError):
            # 超大整数转 float 会 OverflowError；按非法值处理（构造器不抛）。
            numeric = None
    if numeric is None or not math.isfinite(numeric) or numeric <= 0:
        logger.error(
            "[brain] %s 非法（%r），回默认 %.1fs", name, value, default
        )
        return default
    return numeric


def normalize_opencode_url(raw: Any) -> str | None:
    """把外部提供的脑地址收敛为 `scheme://host[:port][/path]`；不合法回 `None`。

    校验的必要性：`OPENCODE_URL`（env）与 `POST /api/runtime/opencode-url`（运行时告知）
    都属于**外部输入**——`file:`/`javascript:` 地址会让 httpx 触碰不该碰的协议，
    空串则使拼出的 URL 退化为相对路径。只放行 http/https，且 host 必须存在。
    末尾斜杠一并去掉，免得出现 `//session/...` 双斜杠（opencode 路由匹配不上）。
    """
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if value == "":
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or parsed.netloc == "":
        return None
    if parsed.query or parsed.fragment:
        # 基址不该带查询/片段；带上会被后续 `f"{base}/session/..."` 拼坏。
        return None
    return value.rstrip("/")


class BrainDeliveryError(Exception):
    """发给脑那一跳的**可呈现**失败（`handle_chat_message` 用它回 `error` 帧）。

    Why 单独设一个类型而不复用 `RuntimeError`：`_receive_loop` 的兜底会把任何异常翻成
    `GATEWAY_INTERNAL`（"内部错误，可重试"）。脑连不上/被拒属于**运行时可预期**的失败，
    客户端需要的是 `NETWORK_UNREACHABLE`／`RUNTIME_SESSION_ERROR` 那套码与文案
    ——而不是一句"网关内部错误"。这里只捕获该类型，未预期异常照旧
    落 `GATEWAY_INTERNAL`（不吞）。
    """

    def __init__(
        self,
        error_code: str,
        user_message: str,
        retryable: bool,
        detail: str,
    ) -> None:
        super().__init__(detail)
        self.error_code = error_code
        self.user_message = user_message
        self.retryable = retryable
        self.detail = detail


def _brain_error_detail(error: BaseException) -> str:
    """脑侧异常 → 日志用短文本（**不出网**：用户消息只用 `user_message`）。

    截断到 `BRAIN_ERROR_LOG_MAX_CHARS`：provider 错误有时会把整个请求体/提示词带回来，
    日志不应整段保存（规范：敏感信息不得完整落日志）。
    """
    text = f"{type(error).__name__}: {error}"
    return text[:BRAIN_ERROR_LOG_MAX_CHARS]


def _brain_error_for_http_status(status_code: int) -> BrainDeliveryError:
    """非 2xx → 归一表的两档。

    4xx（含 session 不存在）→ `RUNTIME_SESSION_ERROR`；5xx → `RUNTIME_STREAM_ERROR`；
    两者均 `retryable=True`、文案同为 `GENERIC_RUNTIME_MESSAGE`（原样）。
    """
    error_code = (
        RUNTIME_SESSION_ERROR
        if 400 <= status_code < 500
        else RUNTIME_STREAM_ERROR
    )
    return BrainDeliveryError(
        error_code,
        GENERIC_RUNTIME_MESSAGE,
        True,
        f"OpenCode responded with {status_code}",
    )


def _brain_error_for_transport(error: httpx.HTTPError) -> BrainDeliveryError:
    """连接失败/超时 → `NETWORK_TIMEOUT`／`NETWORK_UNREACHABLE`。"""
    if isinstance(error, httpx.TimeoutException):
        return BrainDeliveryError(
            NETWORK_TIMEOUT,
            NETWORK_TIMEOUT_MESSAGE,
            True,
            _brain_error_detail(error),
        )
    return BrainDeliveryError(
        NETWORK_UNREACHABLE,
        NETWORK_UNAVAILABLE_MESSAGE,
        True,
        _brain_error_detail(error),
    )


def _brain_event_session_id(properties: Mapping[str, Any]) -> str | None:
    """SSE 事件中的会话 id（`handleEvent` 首句的口径）：

    按序取 `sessionID`、`sessionId`、`part.sessionID`、`info.sessionID`，
    遇到第一个非空字符串即返回。

    JS 的 `||` 会跳过空串；`part`/`info` 非对象时 `?.` 给出 `undefined`。这里逐格照旧。
    """
    for key in ("sessionID", "sessionId"):
        value = properties.get(key)
        if isinstance(value, str) and value != "":
            return value
    for key in ("part", "info"):
        nested = properties.get(key)
        if isinstance(nested, dict):
            value = nested.get("sessionID")
            if isinstance(value, str) and value != "":
                return value
    return None


@dataclass
class ActiveDelivery:
    """`armActiveDelivery` 记下的那一条：客户端消息 id ＋ 三个布尔进度位
    （`accepted` / `started` / `startedNotified`，初值均为 `false`）。

    `started` / `startedNotified` 由**脑侧进度**推动（即
    `emitDeliveryStartedIfNeeded`，相应帧也在），本包没有脑 ⇒ 它们恒为 `False`、`message_started`
    这一帧本包发不出去（照旧）。契约文档记录。
    """

    client_message_id: str
    accepted: bool = False
    started: bool = False
    started_notified: bool = False


@dataclass
class ChatSession:
    """会话行。仅携带本包实际用到的字段；`createSession` 那份 15 键的形状
    （`uiSessionId` / `name` / `displayName` / `createdAt` /
    `modelId` / `explicitModelId` / `selectedMediaModels` / `runtimeSessionId` /
    `agentRunning` / …）属于会话服务（待办 #4），**本包不抄**——搬过来就是 15 个无人读取的键。
    """

    ui_session_id: str
    created_at: str
    # `runtimeSessionId` 建会话时是 `null`——它由 `ensureSession` 绑上脑。
    runtime_session_id: str | None = None
    agent_running: bool = False
    active_delivery: ActiveDelivery | None = None
    # ★ 本仓最小件（差异④）：会话历史住在脑侧；这一列是"接住"的证据面，
    #   形状（三键：`client_message_id` / `content` / `timestamp`）随会话服务落地替换。
    messages: list[dict[str, Any]] = field(default_factory=list)
    # `SessionEventBridge.setLastUserContent` 的两格：
    # 用来识别脑侧回显的第一条 user text part（跳过它，避免用户消息重复渲染）。
    last_user_content: str | None = None
    context_prefix_stripped: bool = False
    # 用户取消标记：取消受理即置（`handle_cancel` 在 abort await 之前预置；abort 失败支撤销），
    # 本轮随后的 `session.error` 是中止的副作用，不该弹错误
    # （`userCancelState.shouldSuppressTerminalError` 的对应物；下一回合 `submit_to_brain` 复位）。
    cancelled_by_user: bool = False
    # ── 回合终态兜底的三格（本仓最小件；没有推帧桥，兜底必须显式）──
    # 回合序号：延迟兜底必须核对序号——上一轮排的兜底不许打到新一轮上。
    turn_seq: int = 0
    # 本轮**已经真的给本会话的 UI 发过终态**（真实 idle/error、兜底、取消收尾）。
    # 只有这一格能让认领闸（`_claim_turn_terminal`）判"已有终态，不许重复发"。
    turn_terminal_sent: bool = False
    # 只压本轮**兜底**（`_finalize_turn_after_grace` / `_settle_turn_failed`）。
    # Why 与上一格分开：跨连接取消失败时，错误帧只到发起者 B，属主 A 的 UI
    # 什么都没收到——此时若标 `turn_terminal_sent`，A 随后真实的 idle/error 会被认领闸
    # 吞掉（A 永久忙）。所以那种情况只置本格：不补兜底，但 A 的真终态照常放行。
    turn_finalize_suppressed: bool = False
    # 本轮已有用户可见内容（非空 text part / 非空 delta）：兜底补"完成"还是"空回复"。
    turn_had_content: bool = False


@dataclass
class ConnectionState:
    """`registerConnection` 那个连接对象：`{sessions, focusedId, …}`。

    前两键之外暂不建——`focusIntentGeneration` 得等 `focus_session`（未建）落地才来。
    """

    sessions: dict[str, ChatSession] = field(default_factory=dict)
    focused_id: str | None = None


class AgentGateway:
    """`AppGateway` 的 WS 面（本仓实现）。**每个 app 一个实例**（挂在 `app.state.agent_gateway`）。

    缘由是不设模块级单例：本仓同 `Canvas` 遵循一条规矩——实例只建一次并挂在
    app 上（`create_app` 里那一行）。进程里只有一个 app，因此运行期语义等同于
    "进程级单例"；但测试各自起 app，互不串状态。
    """

    def __init__(
        self,
        *,
        send_accept_timeout_seconds: float = SEND_ACCEPT_TIMEOUT_SECONDS,
        event_stream_ready_timeout_seconds: float = EVENT_STREAM_READY_TIMEOUT_SECONDS,
        turn_end_finalize_grace_seconds: float = TURN_END_FINALIZE_GRACE_SECONDS,
        current_project_name_provider: Callable[[], str | None] | None = None,
    ) -> None:
        # 发消息 10 s grace 的注入点（默认＝`SEND_ACCEPT_TIMEOUT_MS = 1e4`
        # 。Why 要参数：单测不该真等 10 s；**默认值不许改小**（契约值）。
        # 也可在实例上直接改 `gateway.send_accept_timeout_seconds`（同一注入点）。
        self.send_accept_timeout_seconds = _positive_timeout_or_default(
            send_accept_timeout_seconds,
            SEND_ACCEPT_TIMEOUT_SECONDS,
            "send_accept_timeout_seconds",
        )
        # SSE 流就绪等待的注入点（默认＝`EVENT_STREAM_READY_TIMEOUT_MS = 1e4`
        # 。与上一条同族：测试夹具没有 SSE 时不必真等 10 s。
        self.event_stream_ready_timeout_seconds = _positive_timeout_or_default(
            event_stream_ready_timeout_seconds,
            EVENT_STREAM_READY_TIMEOUT_SECONDS,
            "event_stream_ready_timeout_seconds",
        )
        # 回合结束（POST 返回）到终态兜底之间的收尾窗口（默认 2 s）。
        # 注入点只为测试缩短等待；**默认值不许改小**（给在途 SSE 终态留余地）。
        self.turn_end_finalize_grace_seconds = _positive_timeout_or_default(
            turn_end_finalize_grace_seconds,
            TURN_END_FINALIZE_GRACE_SECONDS,
            "turn_end_finalize_grace_seconds",
        )
        # 在途的延后兜底：定时器句柄（收尾窗口）＋短任务（到点后的收口）。
        # 收尾（最后一个连接注销 / app shutdown）时一并取消，不留 pending task。
        self._turn_finalize_handles: set[asyncio.TimerHandle] = set()
        self._turn_finalize_tasks: set[asyncio.Task[None]] = set()
        # ★ 当前项目名的**只读**回调（装配点＝`create_app`，读到的是
        # `app.state.canvas_service.workspace_dir.name`；切项目是就地换绑，所以
        # 每次调用都拿当前那一格。缺省 `None` ⇒ 不注入项目块（未接线/单测起网关）。
        # Why 用回调、不让网关读 `app.state`：本类至今不碰 app 状态（唯一入口是路由层
        # `agent_gateway_for_app`），回调把"项目从哪来"留在装配点，单测起网关不必造 app。
        # Why 是公开属性：与上面三个超时同一个注入点惯例，用例可当场换掉。
        self.current_project_name_provider = current_project_name_provider
        # 本类连接注册表——键是连接本身。
        self._connections: dict[WebSocket, ConnectionState] = {}
        # ★ 脑地址优先级：**显式路由设置 > env > 缺省地址**（任务口径）。
        # env 在构造时收一次（桌面壳 spawn 时注入）；运行时告知走 `set_opencode_url`。
        configured = normalize_opencode_url(os.environ.get(OPENCODE_URL_ENV))
        env_raw = os.environ.get(OPENCODE_URL_ENV)
        if env_raw is not None and configured is None:
            logger.error(
                "[brain] %s 不是合法 http(s) 基址，已忽略：%r",
                OPENCODE_URL_ENV,
                env_raw,
            )
        self._env_opencode_url: str = configured or DEFAULT_OPENCODE_URL
        self._runtime_opencode_url: str | None = None
        self._opencode_auth_header: str | None = None
        # 会话创建串行化：两条消息同时到达同一个未绑定会话时，只许建一个运行时会话
        # （否则脑侧会出现两条互相不知道的会话，SSE 只追得到后建的那条）。
        self._runtime_session_lock = asyncio.Lock()
        # SSE 泵：一个 app 一条（`EventPump` 也是单条 + 多 bridge）。
        self._sse_task: asyncio.Task[None] | None = None
        # SSE 流就绪闸（`EventPump.isReady` / `waitUntilReady`）：
        # 流拿到 200 响应头才置位；断开即清。发消息前等它。
        self._sse_ready = asyncio.Event()
        # 递增代号：重启/停止时让旧泵自己退出（取消之外的第二道闸，防竞态里复活）。
        self._sse_generation = 0
        # 断线只在每个失败期播报一次；连上后复位（避免重连退避期间刷屏）。
        self._sse_disconnect_notified = False
        # 本次连接尝试是否真的建立过（用于断线后把退避复位到初始值）。
        self._sse_connected_this_attempt = False
        # 子会话 → 根运行时会话（`session.created/updated` 的 `info.parentID`；
        # `SessionEventBridge.trackChildSession` 的最小对应物）。
        self._child_runtime_sessions: dict[str, str] = {}
        # `message.updated` 学到的 messageID → role：part_updated
        # 靠它给 user text part 盖 `role:"user"`（`stampPartRole`）。
        self._message_roles: dict[str, str] = {}
        # 压缩消息的 id 集（`compactionMessageIds`）：其 part 一律不转发
        self._compaction_message_ids: set[str] = set()

    # ── 脑地址（观察面＋运行时告知）────────────────────────────────────
    @property
    def opencode_url(self) -> str:
        """脑基址的取值次序：**显式路由设置 > env > 缺省地址**——当前生效者即按此产生。"""
        return self._runtime_opencode_url or self._env_opencode_url

    def set_opencode_url(
        self,
        url: str,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        """`POST /api/runtime/opencode-url` 的落点（`RuntimeController.setOpenCodeUrl`）。

        协议要求 `setOpenCodeUrl`：`runtimeClient.setUrl` 加上
        `eventPump.setUrl`；EventPump 若正在运行则**断开并重连**。
        本文件语义相同：换地址 → 已绑会话在跑就重启 SSE 泵。

        ⚠️ 一处**有意收紧**：用户名/密码**要么都给、要么都不给**。若按
        `body.username || body.password` 判断，只给一个时会拼出空密码的 Basic 头、等于
        **静默无认证**——本文件让它在设置时立刻报错（ValueError）。
        """
        normalized = normalize_opencode_url(url)
        if normalized is None:
            raise ValueError(f"openCodeUrl 必须是 http(s) 基址：{url!r}")
        if (username is None) != (password is None):
            raise ValueError("username/password 必须同时提供")
        if username is not None:
            if not isinstance(username, str) or not isinstance(password, str):
                raise ValueError("username/password 必须是字符串")
            if username == "" or password == "":
                raise ValueError("username/password 不能为空串")
            token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
            auth_header: str | None = f"Basic {token}"
        else:
            auth_header = None
        logger.info(
            "[brain] OpenCode URL 更新：%s -> %s%s",
            self.opencode_url,
            normalized,
            "（带 Basic 认证）" if auth_header is not None else "",
        )
        self._runtime_opencode_url = normalized
        self._opencode_auth_header = auth_header
        if self._has_bound_sessions():
            # EventPump 在 running 时 stop+start。
            self._restart_sse_pump()

    def _has_bound_sessions(self) -> bool:
        return any(
            session.runtime_session_id is not None
            for connection in self._connections.values()
            for session in connection.sessions.values()
        )

    # ── 观察面（本仓，测试／运维用；不出网、协议约定没有对应物）──────────────
    def all_sessions(self) -> list[ChatSession]:
        """摊平全部连接的会话（`unregister_connection` 之后应为空）。"""
        return [
            session
            for connection in self._connections.values()
            for session in connection.sessions.values()
        ]

    # ── 连接生命周期（`handleConnection`／`handleDisconnect`）──
    async def handle_connection(self, websocket: WebSocket) -> None:
        """`handleConnection` 的处理。

        ⚠️ 协议的第一句是 `acceptWorkspaceWebSocket`（身份守卫），**本仓未建**
        （参见模块 docstring 的「未建面」一节）。
        """
        await websocket.accept()
        # `this.log.log("Client connected")`。
        logger.info("[ws] Client connected")
        self.register_connection(websocket)
        try:
            await self._receive_loop(websocket)
        except Exception:  # noqa: BLE001 —— 连接级的兜底：日志 + 关掉，不让它冒到 ASGI
            # Why 兜到 `Exception`：这一层之上是 Starlette 的异常中间件（对 websocket
            # 作用域没有 HTTP 那套"回 500"的出口），漏出去就是一条没有任何记录的断连。
            logger.exception("[ws] 连接循环抛异常，已断开")
        finally:
            # `handleDisconnect`：日志 + `unregisterConnection`。
            logger.info("[ws] Client disconnected")
            self.unregister_connection(websocket)

    def register_connection(self, websocket: WebSocket) -> ConnectionState:
        """`registerConnection`。"""
        connection = ConnectionState()
        self._connections[websocket] = connection
        return connection

    def unregister_connection(self, websocket: WebSocket) -> list[ChatSession]:
        """`unregisterConnection`——回它摘下来的会话。

        ⚠️ 协议接下来会调 `runtimeService.detachSessionsOnDisconnect(detachedSessions)`
        （脑侧会话得以继续运行）——**本仓未建**：会话继续挂在连接上，断开即丢
        （会话服务待办 #4）。脑侧会话本身还在（opencode 的 SQLite），只是本进程
        不再订阅它。
        """
        connection = self._connections.pop(websocket, None)
        if connection is None:
            return []
        # 最后一个连接走了 ⇒ 没有 UI 会话可推了，停泵（`sseLoop` 的
        # `while (!signal.aborted && this.bridges.size > 0)` 同义）。
        if not self._connections:
            self._stop_sse_pump()
            # 没有 UI 可通知 ⇒ 在途的终态兜底一并取消（不留 pending task）。
            self._cancel_turn_finalize_tasks()
        return list(connection.sessions.values())

    async def _receive_loop(self, websocket: WebSocket) -> None:
        """收帧循环：从 WebSocket 逐帧读入并分派。"""
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            raw = _frame_text(message)
            try:
                data = json.loads(raw, parse_constant=_reject_non_finite_json_constant)
            except ValueError:
                # `JSON.parse` 抛 → 回 `Invalid JSON`，**不重试**。
                await self.send_error(
                    websocket, GATEWAY_BAD_REQUEST, INVALID_JSON_MESSAGE, False
                )
                continue
            if not await self.validate_message(websocket, data):
                continue
            try:
                await self.route_message(websocket, data)
            except Exception:  # noqa: BLE001 ——  的 catch 全等价
                # 分派抛异常：记 error 日志 ＋ 回 `GATEWAY_INTERNAL`
                # （"An internal error occurred."）——**可重试**（帧协议 true）。
                logger.exception("[ws] 分派抛异常")
                await self.send_error(
                    websocket, GATEWAY_INTERNAL, INTERNAL_ERROR_MESSAGE, True
                )

    # ── 收帧校验（`validateMessage`）──────────────────
    async def validate_message(self, websocket: WebSocket, data: Any) -> bool:
        """`validateMessage`——**只建 `message` 与 `cancel` 两段**。

        ⚠️ 协议对 `user_reply` / `cancel_queued_user_message` / `reorder_*` / `cancel` /
        `rename_session` / `question_*` 各有各的闸——那几族本包
        未建（它们会先落入 `route_message` 的未建分支），因此这里不抄它们的校验：
        抄了也只是永远不会被读到的死代码。

        回 `False` = 已经回过错误帧了（协议语义：`if (!this.validateMessage(...)) return;`）。
        """
        if not isinstance(data, dict):
            # 非对象帧：`message` 之外的类型由 `route_message` 响亮回错。
            return True
        frame_type = data.get("type")
        if frame_type == CANCEL_FRAME_TYPE:
            # `validateCancelMessage`（调用点）。
            session_id = data.get("session_id")
            if session_id is not None and (
                not isinstance(session_id, str)
                or utf16_length(session_id) > MAX_SESSION_FIELD_LENGTH
            ):
                await self.send_error(
                    websocket, GATEWAY_BAD_REQUEST, CANCEL_SESSION_ID_INVALID_MESSAGE, False
                )
                return False
            source = data.get("source")
            if source is not None and (
                not isinstance(source, str) or source not in CANCEL_SOURCES
            ):
                await self.send_error(
                    websocket, GATEWAY_BAD_REQUEST, CANCEL_SOURCE_INVALID_MESSAGE, False
                )
                return False
            reason = data.get("reason")
            if reason is not None and (
                not isinstance(reason, str)
                or utf16_length(reason) > MAX_SESSION_FIELD_LENGTH
            ):
                await self.send_error(
                    websocket, GATEWAY_BAD_REQUEST, CANCEL_REASON_INVALID_MESSAGE, False
                )
                return False
            return True
        if frame_type != "message":
            # 不是 `message` 帧：各类型有各自的闸（未建的那些只管形状）；`message`
            # 之外的帧在这里一路放行，由 `route_message` 响亮回错。
            return True
        content = data.get("content")
        if not isinstance(content, str):
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, CONTENT_REQUIRED_MESSAGE, False
            )
            return False
        if not (
            trim_text(content) != ""
            or _js_length_truthy(data.get("attachments"))
            or _js_length_truthy(data.get("entity_refs"))
            or _js_length_truthy(data.get("canvas_node_attachments"))
            or _js_length_truthy(data.get("plugin_node_attachments"))
        ):
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, PAYLOAD_REQUIRED_MESSAGE, False
            )
            return False
        if utf16_length(content) > MAX_CONTENT_LENGTH:
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, CONTENT_TOO_LONG_MESSAGE, False
            )
            return False
        delivery = data.get("delivery")
        if delivery is not None and delivery not in MESSAGE_DELIVERY_VALUES:
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, DELIVERY_INVALID_MESSAGE, False
            )
            return False
        client_message_id = data.get("client_message_id")
        if client_message_id is not None and (
            not isinstance(client_message_id, str)
            or utf16_length(client_message_id) > MAX_SESSION_FIELD_LENGTH
        ):
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, CLIENT_MESSAGE_ID_INVALID_MESSAGE, False
            )
            return False
        queue_insert_before = data.get("queue_insert_before")
        if queue_insert_before is not None and not _js_array_of_message_ids(
            queue_insert_before
        ):
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, QUEUE_ANCHOR_INVALID_MESSAGE, False
            )
            return False
        # ★ 模型选择（用户令：不做假按钮）。
        # 只做形状闸：缺键＝老行为一个字节不变；给了但不合格＝整条拒（响亮）。
        # ⚠️ `attachments` **不在这里拒**：它在 `hasMessagePayload` 那一格里复用
        # JS `.length` 判真（字符串也算有载荷），严格化会改既有契约；
        # 真注入只在 `_compose_attachment_block` 里认合法数组，其余形状记 warn 后不注入。
        model = data.get("model")
        if model is not None and _read_message_model(model) is None:
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, MODEL_INVALID_MESSAGE, False
            )
            return False
        return True

    # ── 分派（`routeMessage`）────────────────────────
    async def route_message(self, websocket: WebSocket, data: Any) -> None:
        """`routeMessage` 的 switch 分派。

        ⚠️ 帧协议在这里还有一次收帧遥测（operation "received"）——本仓没有该层，
        未建（不记为差异：它与帧形状无关）。
        """
        # 非字典的帧（数组 / 标量 / 字符串）：取不到 `type`（空值不是异常），
        # 一律走未知类型分支。
        frame_type = data.get("type") if isinstance(data, dict) else None
        if frame_type == "message":
            # `case "message":`的第一句就是排水守卫——。
            if is_suspend_draining():
                await self.send_error(
                    websocket, RUNTIME_DRAINING, DRAINING_MESSAGE, True
                )
                return
            await self.handle_chat_message(websocket, data)
            return
        if frame_type == CANCEL_FRAME_TYPE:
            # `case "cancel":`——本包建最小语义：向脑发 abort，
            # 回 `session_cancelled` + `done` 并释放忙态；失败回错误帧。
            await self.handle_cancel(websocket, data)
            return
        type_text = _js_string_of(frame_type)
        if frame_type in KNOWN_UNBUILT_FRAME_TYPES:
            # 协议约定认识、本包没建（模块 docstring「未建面」）：**回一个响亮的码**。
            await self.send_error(
                websocket,
                GATEWAY_NOT_IMPLEMENTED,
                f"{NOT_IMPLEMENTED_MESSAGE_PREFIX}{type_text}",
                False,
            )
            return
        # `default:`原样。
        await self.send_error(
            websocket,
            GATEWAY_BAD_REQUEST,
            f"{UNKNOWN_TYPE_MESSAGE_PREFIX}{type_text}",
            False,
        )

    # ── 聊天受理（`handleChatMessage`， 起）────────────────────
    def _current_project_name(self) -> str | None:
        """当前项目名（只读回调）；拿不到则回 `None`（正文不加任何字节）。

        Why 容错但仍留 error：项目名仅是给脑的补充上下文——读不出它不该把用户这条
        消息打成 `GATEWAY_INTERNAL`；同时也不允许静默（工程底线 7：异常必须有日志）。
        返回值非字符串按接线问题处理：先记 warn，再不注入（不猜、也不用 `str` 硬转）。
        """
        provider = self.current_project_name_provider
        if provider is None:
            return None
        try:
            name = provider()
        except Exception:
            logger.error("[ws] 当前项目名读取失败，本次不注入项目块", exc_info=True)
            return None
        if not isinstance(name, str):
            if name is not None:
                logger.warning("[ws] 当前项目名不是字符串，忽略：%r", name)
            return None
        return name

    async def handle_chat_message(self, websocket: WebSocket, data: dict[str, Any]) -> None:
        """`handleChatMessage` 的**最小可用**那一段。

        这条路上还有一串本包不建的东西（逐项记录：`agent_type` 协议里就带下划线
        因而不用它、`source_type` 归一、`chatPreflights` 预检、安全审核、
        自动改名、幂等去重）——它们属于会话服务／安全服务
        的面（待办 #4 一族）。

        ★ `canvas_node_attachments` 不再只是"有载荷"的证据：这里增加了一跳
        翻译（`_compose_canvas_intent_block`，`resolveAttachments` 的
        `<canvas_intent>` 块），把引用清单拼在正文之前再交给脑。帧里的原字段保留
        （只读不弹），会话记录落下的也是**拼好之后真正发出去的那一份**。
        """
        session_id = data.get("session_id")
        session = self.resolve_session(websocket, session_id)
        if session is None:
            # `resolveSession` 回 undefined + 拒。
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, NO_ACTIVE_SESSION_MESSAGE, False
            )
            return
        # 闸在前（`validate_message` 已保证 `content` 是字符串）：这里直取；真漏了会以
        # KeyError 落进收帧循环那个 `GATEWAY_INTERNAL` 兜底（响亮，不是静默）。
        content = data["content"]
        # ★ 引用清单拼在正文**之前**（`resolveAttachments` 的返回形状：
        # `${contextBlocks}\n\n${content}`， 起）。空表/坏形状 ⇒ 一个字节不加。
        canvas_intent = _compose_canvas_intent_block(
            data.get("canvas_node_attachments")
        )
        if canvas_intent is not None:
            content = (
                f"{canvas_intent}\n\n{content}" if trim_text(content) != "" else canvas_intent
            )
        # ★ 聊天附件同一条路——文件已由 `/api/upload` 落进工作区，
        # 这里只把路径块拼进正文（脑拿路径自己读）。空表/形状不对 ⇒ 一个字节不加。
        attachment_block = _compose_attachment_block(data.get("attachments"))
        if attachment_block is not None:
            content = (
                f"{attachment_block}\n\n{content}"
                if trim_text(content) != ""
                else attachment_block
            )
        # 模型选择：只在帧里真给了才转（缺键＝老行为，body 不多一个字节）。
        message_model = _read_message_model(data.get("model"))
        # 媒体三类同理：选过才注入清单（指示 agent 调生成工具时用哪个模型）。
        media_models_block = _compose_media_models_block(
            data.get("selected_media_models")
        )
        if media_models_block is not None:
            content = (
                f"{media_models_block}\n\n{content}"
                if trim_text(content) != ""
                else media_models_block
            )
        # ★ 本轮指定技能（**不做常驻清单**：用户选中才加载）。
        selected_skills_block = _compose_selected_skills_block(
            _read_selected_skills(data.get("selected_skills"))
        )
        if selected_skills_block is not None:
            content = (
                f"{selected_skills_block}\n\n{content}"
                if trim_text(content) != ""
                else selected_skills_block
            )
        # ★ 当前项目（只给名字，不给路径）。拿不到 ⇒ 一个字节都不加。
        # 拼在**最外层**：项目身份比引用/附件/模型/技能都更"全局"，脑先读到它。
        current_project_block = _compose_current_project_block(
            self._current_project_name()
        )
        if current_project_block is not None:
            content = (
                f"{current_project_block}\n\n{content}"
                if trim_text(content) != ""
                else current_project_block
            )
        client_message_id = data.get("client_message_id")
        # `delivery = "normal"` 是形参默认——`None` 与缺键都落到它。
        delivery = data.get("delivery") or DELIVERY_NORMAL
        # 「收下但不处理」的字段：**记一条**（按帧约定）——不静默吞掉。
        unbuilt_present = [name for name in UNBUILT_MESSAGE_FIELDS if name in data]
        if unbuilt_present:
            logger.info(
                "[ws] 这些字段本包收下但不处理（会话/编辑面未建）：%s",
                ", ".join(unbuilt_present),
            )
        # `openTurnForSession` 之后**第一句**就是它（在发给脑之前）。
        await self.send_message_received(websocket, client_message_id, session.ui_session_id)
        # ★ 「接住 + 落一条会话消息」（本仓最小件，差异④）。
        session.messages.append(
            {
                "client_message_id": client_message_id,
                "content": content,
                "timestamp": _now_ms(),
            }
        )
        self.arm_active_delivery(session, client_message_id)
        session.agent_running = True  # （协议约定在发给脑那一跳之前置真）
        # ★★ 发给脑的那一跳（原件 `await this.runtimeService.sendMessage(...)`）
        try:
            accepted_by = await self.submit_to_brain(
                session, content, delivery, model=message_model
            )
        except BrainDeliveryError as error:
            # `sendMessageFailed` + `sendError`，并复位会话忙态。
            # 本文件没有 `message_failed` 帧（不在本包帧表里），只回那套 `error`——
            # **不静默**：连接失败必须让客户端看到可重试的错。
            logger.error(
                "[ws] 发给脑失败（session=%s code=%s）：%s",
                session.ui_session_id,
                error.error_code,
                error.detail,
            )
            self.clear_active_delivery(session, client_message_id)
            session.agent_running = False
            # 这条错误帧就是本轮的失败终态（兜底不再补）。
            self._mark_turn_terminal(session)
            await self.send_error(
                websocket,
                error.error_code,
                error.user_message,
                error.retryable,
                session.ui_session_id,
            )
            return
        await self.send_message_accepted(
            websocket, session, client_message_id, accepted_by
        )

    def clear_active_delivery(
        self, session: ChatSession, client_message_id: Any
    ) -> None:
        """`clearActiveDelivery`：只清**这一次**的那条投递记录。

        Why 比对 id：会话上可能已经切换到下一次投递（同一守卫在
        `sendMessageAccepted`/失败路径中也按 clientMessageId 比对）。
        """
        delivery = session.active_delivery
        if delivery is not None and delivery.client_message_id == client_message_id:
            session.active_delivery = None

    # ── 取消（`case "cancel":`）──────────────────────
    def _find_session_owner(
        self, websocket: WebSocket, session_id: str
    ) -> tuple[WebSocket, ChatSession] | None:
        """按 UI session id（或 runtime session id）查找会话**及其连接**。

        Why 不走 `resolve_session`：那条路遇到未记录 id 会**就地记录**（差异①），
        而 `cancel` 不该凭空造会话；`resolveSession` 查无结果只回
        `No active session.`。跨连接按 runtime id 找运行副本
        （`findRunningByRuntime`）的最小版同样落在这里。
        """
        connection = self._connections.get(websocket)
        if connection is not None:
            session = connection.sessions.get(session_id)
            if session is not None:
                return websocket, session
        for owner_websocket, owner_connection in list(self._connections.items()):
            for session in owner_connection.sessions.values():
                if session.ui_session_id == session_id:
                    return owner_websocket, session
                if session.runtime_session_id == session_id:
                    return owner_websocket, session
        return None

    async def handle_cancel(self, websocket: WebSocket, data: dict[str, Any]) -> None:
        """`case "cancel":` 的最小语义。

        只做以下三件（其余照实记录）：

        1. 解析会话：找不到 → `GATEWAY_BAD_REQUEST` + `No active session.`（原样，
）；不在忙（`agent_running`/`active_delivery` 都空）→ **静默**
           （`willCancel` 为假则 `break`）。
        2. 向脑发取消：`POST ${OPENCODE_URL}/session/{id}/abort`（
           control-write 15 s 截止）。未绑定 runtime id 时跳过 HTTP。
        3. 收尾：`session_cancelled` **广播** + 给发起连接
           `done`，并清忙态/投递记录；失败走 `error` 帧
           （码/文案使用脑错误归一表）。

        取消标记 `cancelled_by_user` 置在 abort await 之前（P-520：脑收到 abort 会立刻经
        SSE 推 `session.error`，先置标记才能把中止副作用压掉）；abort 失败支撤销该标记。

        ⚠️ 未建（照实登记，不粉饰）：排队消息的推进（`beginNextQueuedUserInputFlush`）、
        DAG/画布 handoff、把取消标记写回脑侧（`insertMessage(CANCELLED_MESSAGE_TEXT)`）、
        `close_remote_tool`、preflight 的跨连接归属、`recentlyCancelledTurnKeys` 去抖。
        """
        session_id = data.get("session_id")
        if not isinstance(session_id, str) or trim_text(session_id) == "":
            logger.error("[ws] cancel received without session_id - rejecting")
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, CANCEL_NO_ACTIVE_SESSION_MESSAGE, False
            )
            return
        owner = self._find_session_owner(websocket, session_id)
        if owner is None:
            logger.info("[ws] cancel received but no active session: %s", session_id)
            await self.send_error(
                websocket, GATEWAY_BAD_REQUEST, CANCEL_NO_ACTIVE_SESSION_MESSAGE, False
            )
            return
        # 属主连接不参与收尾路由：`session_cancelled` 走广播（属主也能收到），
        # `done` 只发发起连接的 `websocket`。保留变量名表示"解析出来了但不用"。
        _owner_websocket, session = owner
        source = data.get("source") or "unknown"
        reason = data.get("reason")
        is_busy = session.agent_running or session.active_delivery is not None
        logger.info(
            "[ws] cancel received（session=%s runtime=%s source=%s reason=%s busy=%s）",
            session.ui_session_id,
            session.runtime_session_id,
            source,
            reason,
            is_busy,
        )
        if not is_busy:
            # `if (!willCancel) break;`：空闲时取消不产生任何帧。
            return
        # P-520：脑收到 abort 后会立刻经 SSE 推 `session.error`（MessageAbortedError）；
        # `_push_session_error` 的抑制判据读的正是本格——标记必须早于
        # `await self._abort_brain_session(...)`，否则错误帧在 abort 的 await 窗口先到、
        # `_claim_turn_terminal` 被抢走，`session_cancelled` 被跳过（R4-45）。
        # 已知边界：置 True 之后到 abort 返回之前，若真有无关的 `session.error` 也会被抑制
        # （取消窗口内的语义）；abort 失败支撤销后补发的照常。
        session.cancelled_by_user = True
        runtime_session_id = session.runtime_session_id
        if runtime_session_id is not None:
            try:
                await self._abort_brain_session(runtime_session_id)
            except BrainDeliveryError as error:
                # 失败要说出来（协调口径：失败走错误帧）；忙态保持——脑侧回合可能还在跑。
                # ★ 有意差异：错误帧只发**发起连接**（它是这次请求的答复）；
                # 失败支若仍走 `emitCancelEnd`，会用取消终态误解锁属主。
                # ★ 两格分开（跨连接时绝不能标属主终态）：
                #   - 同一条连接（发起者就是属主 UI）：这条 error 就是**本会话 UI** 的终态，
                #     标 `turn_terminal_sent`（否则兜底还会补一条）；
                #   - 跨连接：错误帧只到 B，属主 A 的 UI 什么都没收到 ⇒ **不许**标 terminal
                #     （标了会把 A 随后的真 idle/error 吞掉，A 永久忙）；只置
                #     `turn_finalize_suppressed`，让兜底别替 A 造终态。
                logger.error(
                    "[ws] 取消失败（session=%s code=%s）：%s",
                    session.ui_session_id,
                    error.error_code,
                    error.detail,
                )
                await self.send_error(
                    websocket,
                    error.error_code,
                    error.user_message,
                    error.retryable,
                    session.ui_session_id,
                )
                # 这条错误帧已把 UI 收口（渲染端的 error 帧就是终态：清忙、关增量门）。
                # 但"哪个 UI"按连接分：同连接才标 terminal，跨连接只压兜底（见上）。
                if websocket is _owner_websocket:
                    self._mark_turn_terminal(session)
                else:
                    session.turn_finalize_suppressed = True
                # abort 失败＝取消未成功，不是「用户已取消」：撤销抑制，让属主后续真实的
                # `session.error` 照常放行（失败支其余语义一字不动：错误帧只发发起连接／
                # 同连接 `_mark_turn_terminal`／跨连接 `turn_finalize_suppressed=True`／忙态保留）。
                session.cancelled_by_user = False
                return
        # `done` 发给**发起取消的连接**（本方法的 `websocket`），不是属主连接：
        # 跨连接取消时发起者才在等这次请求的答复。
        await self._emit_cancel_end(websocket, session)

    async def _abort_brain_session(self, runtime_session_id: str) -> None:
        """`RuntimeClient.abortSession`：`POST /session/{id}/abort`。

        Why 采用 control-write 15 s：这一跳使用 `runtimeDeadlineSignal("control-write")`
        ；abort 属于可重放写（重复 abort 为 no-op）。
        """
        url = f"{self.opencode_url}/session/{quote(runtime_session_id, safe='')}/abort"
        timeout = httpx.Timeout(
            connect=BRAIN_CONNECT_TIMEOUT_SECONDS,
            read=BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS,
            write=BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS,
            pool=BRAIN_CONNECT_TIMEOUT_SECONDS,
        )
        logger.info("[brain] abortSession: POST %s", url)
        try:
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                response = await client.post(
                    url, headers=self._brain_request_headers()
                )
        except httpx.HTTPError as error:
            raise _brain_error_for_transport(error) from error
        if not response.is_success:
            raise _brain_error_for_http_status(response.status_code)

    async def _emit_cancel_end(
        self, websocket: WebSocket, session: ChatSession
    ) -> None:
        """`emitCancelEnd` 的最小三件：清忙态、广播、done。

        以下收尾一律记为未建：`sessionPending.clearSession`（本文件无 pending 面）、
        `close_remote_tool`（本文件无远程工具面板）、canvas handoff 的 peer done
        （本文件无 handoff）。

        ★ `websocket` 指**发起取消的那条连接**：`done` 走单发帧
        （帧由 `doneForSession` 构造，只发发起连接），
        不许发给 `handle_cancel` 解析出的属主连接。
        `session_cancelled` 依旧是**广播**，属主因此也能收到收口帧。

        ★ **一处有意差异**（已记录在 `tests/server/CONTRACT-opencode-brain.md`
        的 CR-01）：跨连接那条路会把 `cancelClient` 解析成 `owner.client`
        （原样 `cancelClient = owner.client;`），
        两者合计便成了 done 发属主；本仓遵循**「只发发起连接」的约定**，改发发起者。

        ★ 终态闸：先跑 `_claim_turn_terminal`，随后才广播。若真实 idle/error 已先收口，
        仅略过 `session_cancelled`，`done` 照旧回发起连接（它是取消请求的答复）。
        """
        session.agent_running = False
        session.active_delivery = None
        # 取消成功后抑制本轮随后的 `session.error`（userCancelState 同义）。
        # P-520 起 `handle_cancel` 已在 abort await 之前预置；此处保留幂等
        # （直调 `_emit_cancel_end` 的测试仍成立）。
        session.cancelled_by_user = True
        # ★ 首终态唯一：真实 idle/error 可能已经先收口。取消收尾改用**同步认领**：
        # 抢到才广播 `session_cancelled`；抢不到表示本轮已有终态，广播就成了第 3 条
        # （idle + cancelled + done），跳过并记日志。
        # `done` 是这次取消请求的答复，**必须**回给发起连接（即使是重复终态）。
        if self._claim_turn_terminal(session):
            await self.broadcast(
                {
                    "type": SESSION_CANCELLED_FRAME_TYPE,
                    "session_id": session.ui_session_id,
                }
            )
        else:
            logger.info(
                "[ws] 取消收尾时本轮终态已发过，跳过 session_cancelled 广播"
                "（session=%s，done 仍回发起连接）",
                session.ui_session_id,
            )
        await self.send_json(
            websocket,
            {"type": DONE_FRAME_TYPE, "session_id": session.ui_session_id},
        )

    # ── SSE 泵（`EventPump`）────────────────────
    # 形状：**一条** `/global/event` 长连接 × N 个 `SessionEventBridge`（每个 UI 会话
    # 一个），事件按 `properties.sessionID` 分发给 bridge，bridge 再 `emit` 成 WS 帧
    # 。本文件建**推帧最小面**：一条连接按运行时会话 id 找到 UI 会话，
    # 直接把 `part_updated` / `part_delta` / `session_idle` / `session_error` 写进对应 WS。
    # 未建（照实记录）：`session_compaction` / `question_request` /
    # tool 一族 / 子会话图 / benchmark 观察面——它们属于推流全面（待办 #6 的其余条目）。

    def _ensure_sse_pump(self) -> None:
        """有运行时会话绑定时起泵（`subscribe` 内：`if (!this.running) startConnection`，
）。"""
        if self._sse_task is not None and not self._sse_task.done():
            return
        self._sse_generation += 1
        generation = self._sse_generation
        self._sse_task = asyncio.create_task(
            self._sse_loop(generation), name="agent-gateway-sse"
        )
        logger.info(
            "[brain] SSE 泵已启动（generation=%s url=%s）",
            generation,
            self.opencode_url,
        )

    def _restart_sse_pump(self) -> None:
        """换地址/重启时先停后起（`setUrl` → `stopConnection` + `startConnection`，
）。"""
        self._stop_sse_pump()
        self._ensure_sse_pump()

    def _stop_sse_pump(self) -> None:
        self._sse_generation += 1
        task = self._sse_task
        self._sse_task = None
        # 清就绪闸：旧泵的连接已经不归新泵所有（`markNotReady`）。
        self._sse_ready.clear()
        if task is not None and not task.done():
            task.cancel()
            logger.info("[brain] SSE 泵停止")
        self._sse_disconnect_notified = False

    async def shutdown(self) -> None:
        """app 退场：停 SSE 泵，并等任务真正结束（不留 pending task / 半开连接）。

        Why 必须 await：`_stop_sse_pump` 只负责 cancel，任务里的 `httpx` 流要靠取消
        展开上下文管理器才会关闭连接；若不等它，事件循环收尾时会出现
        "Task was destroyed but it is pending"，真机上还可能是端口没有释放。
        """
        # 在途的终态兜底也一并取消（退场没有 UI 可通知）。
        self._cancel_turn_finalize_tasks()
        task = self._sse_task
        self._stop_sse_pump()
        if task is None or task.done():
            return
        try:
            await task
        except asyncio.CancelledError:
            return
        except Exception:  # noqa: BLE001 —— 退场路只记不抛（同 app 的关停纪律）
            logger.warning("[brain] SSE 泵退场时抛错，已忽略", exc_info=True)

    async def _sse_loop(self, generation: int) -> None:
        """`sseLoop`：断线时退避重连；连接成功后复位退避。"""
        delay = SSE_RECONNECT_DELAY_INITIAL_SECONDS
        consecutive_failures = 0
        while generation == self._sse_generation:
            url = f"{self.opencode_url}/global/event"
            self._sse_connected_this_attempt = False
            try:
                await self._consume_brain_stream(url, generation)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 —— SSE 断线必须重连，不能把泵带走
                if self._sse_connected_this_attempt:
                    # 拿到过 200 就是一次成功的连接：退避从初始值重来。
                    # 连续失败数**不**在这里清零（只在流正常结束时清）。
                    delay = SSE_RECONNECT_DELAY_INITIAL_SECONDS
                consecutive_failures += 1
                if consecutive_failures >= 3:
                    logger.error(
                        "[brain] SSE 连接失败（连续 %s 次）：%s：%s",
                        consecutive_failures,
                        url,
                        _brain_error_detail(error),
                        exc_info=True,
                    )
                else:
                    logger.warning(
                        "[brain] SSE 连接失败（连续 %s 次）：%s：%s",
                        consecutive_failures,
                        url,
                        _brain_error_detail(error),
                    )
                await self._notify_brain_disconnected_once()
            else:
                if generation != self._sse_generation:
                    return
                # 正常 EOF（服务端关流）也是一次断线，同样要重连。
                consecutive_failures = 0
                delay = SSE_RECONNECT_DELAY_INITIAL_SECONDS
                logger.warning("[brain] SSE 流结束（服务端关闭），准备重连：%s", url)
                # 这一条流不会再送本轮的终态 ⇒ 按"有内容→完成 / 无内容→空回复"
                # 补齐；不管的话 UI 会一直忙到下一次有事件（现场就是这么卡住的）。
                await self._finalize_turns_after_stream_end()
            finally:
                # `markNotReady`：这一条连接不再可用，
                # 发消息前的就绪闸必须立刻关上。
                self._sse_ready.clear()
            if generation != self._sse_generation:
                return
            logger.info("[brain] %.1fs 后重连 SSE…", delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, SSE_RECONNECT_DELAY_MAX_SECONDS)

    async def _consume_brain_stream(self, url: str, generation: int) -> None:
        """`consumeStream`：只认 `data:` 行，并逐行解析 JSON。

        Why 用 `read=None`：SSE 长连接可能长时间没有事件（fetch 不设读超时，
）；若设读超时，就会把"空闲"误判为"断线"。
        """
        timeout = httpx.Timeout(
            connect=BRAIN_CONNECT_TIMEOUT_SECONDS,
            read=None,
            write=BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS,
            pool=BRAIN_CONNECT_TIMEOUT_SECONDS,
        )
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            async with client.stream(
                "GET", url, headers=self._brain_request_headers()
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode(
                        "utf-8", errors="replace"
                    )[:200]
                    raise RuntimeError(
                        f"SSE connect failed: {response.status_code} {body}"
                    )
                self._sse_connected_this_attempt = True
                self._sse_disconnect_notified = False
                # `readyEpoch = epoch` + `resolveReadinessWaiters(true)`：
                # 拿到 200 与可读 body 就算就绪，**不等第一帧**（的注释）。
                self._sse_ready.set()
                logger.info("[brain] SSE 已连接：%s", url)
                async for line in response.aiter_lines():
                    if generation != self._sse_generation:
                        return
                    if not line.startswith("data:"):
                        continue
                    raw = trim_text(line[5:])
                    if raw == "":
                        continue
                    try:
                        event = json.loads(raw)
                    except ValueError:
                        # `try { JSON.parse } catch { continue }`。
                        continue
                    await self._dispatch_brain_event(event)

    async def _notify_brain_disconnected_once(self) -> None:
        """每个失败期内，断线只播报一次：仅通知**正在跑的那几条会话**，不静默。

        判据：必须满足 `agentRunning`／`turnStarting`／持有根回合之一，该会话才收到错误帧；
        空闲会话不该因为一次重连被弹出错误。本文件没有 `turnStarting` 那套回合表，
        判据改为 `agent_running or active_delivery is not None`。

        ★ 帧务必带 `session_id`：渲染端 `applyServerMessage` 仅接受**能解析出 sid**
        的 `error` 帧（原样 `if (sid && msg.type === "error")`）；
        缺 session_id 的 error 无法抵达 `handleRootErrorMessage`，busy 也就解不掉。
        码与文案走网络那一档（`NETWORK_UNREACHABLE` +  原样文案）：
        起因是 SSE 断开，并非"主进程上报 OpenCode 重启"；这一格属于
        **本仓近似**（记录在案），不去冒用 `RUNTIME_CONNECTION_LOST` 的
        "请重发"文案，以免误导用户。
        """
        if self._sse_disconnect_notified:
            return
        self._sse_disconnect_notified = True
        for websocket, connection in list(self._connections.items()):
            for session in connection.sessions.values():
                was_running = (
                    session.agent_running or session.active_delivery is not None
                )
                # SSE 断了就收不到本轮终止事件：忙态必须复位，否则 UI 永久锁在 busy。
                session.agent_running = False
                session.active_delivery = None
                if not was_running:
                    continue
                # 首终态唯一：兜底已认领时不再补一条 error。
                if not self._claim_turn_terminal(session):
                    continue
                await self.send_error(
                    websocket,
                    NETWORK_UNREACHABLE,
                    NETWORK_UNAVAILABLE_MESSAGE,
                    True,
                    session.ui_session_id,
                )

    async def _dispatch_brain_event(self, event: Any) -> None:
        """`dispatchEvent` 的 `payload` 拆包与分发。

        协议先读取 `event.payload`，再按 `payload.type` 交给 bridge 的 `handleEvent`
        。
        """
        if not isinstance(event, dict):
            return
        payload = event.get("payload")
        if not isinstance(payload, dict):
            return
        event_type = payload.get("type")
        properties = payload.get("properties")
        if not isinstance(event_type, str) or not isinstance(properties, dict):
            return

        if event_type in (BRAIN_SESSION_CREATED_EVENT, BRAIN_SESSION_UPDATED_EVENT):
            self._track_child_runtime_session(properties)
            return
        if event_type == BRAIN_SESSION_DELETED_EVENT:
            self._forget_child_runtime_session(properties)
            return

        runtime_session_id = _brain_event_session_id(properties)
        if runtime_session_id is None:
            # 对没有 sessionID 的事件按 GLOBAL_EVENTS 白名单丢弃、其余 debug 计数
            # 本文件不建那套计数，直接忽略（这些事件本包不消费）。
            return
        root_runtime_id, is_child = self._resolve_root_runtime(runtime_session_id)
        if root_runtime_id is None:
            return
        targets = self._sessions_for_runtime(root_runtime_id)
        if not targets:
            return
        if event_type == BRAIN_MESSAGE_UPDATED_EVENT:
            # 只学 role；不改帧。
            self._track_message_role(properties, is_child)
            return
        if event_type == BRAIN_PART_UPDATED_EVENT:
            # ★ part 的**创建/全量更新**：渲染端 partStore 只对已存在 part 追加 delta
            # 没有这一帧 `part_delta` 全部落空。
            # emit 在 `handlePartDelta` 之前。
            await self._push_part_updated(properties, is_child, targets)
            return
        if event_type == BRAIN_PART_DELTA_EVENT:
            await self._push_part_delta(properties, targets)
        elif event_type == BRAIN_SESSION_IDLE_EVENT:
            await self._push_session_idle(runtime_session_id, is_child, targets)
        elif event_type == BRAIN_SESSION_ERROR_EVENT:
            await self._push_session_error(
                properties, runtime_session_id, is_child, targets
            )

    def _track_child_runtime_session(self, properties: Mapping[str, Any]) -> None:
        """`session.created/updated` → 记住 `child id → root id`（子会话最小映射）。

        范围限于**根已绑定**的族：同一个 opencode 进程还可能服务别的 workspace，不能
        把无关会话收进本 app 的映射（`isForeignSession` 同义）。
        """
        info = properties.get("info")
        if not isinstance(info, dict):
            return
        child_id = info.get("id")
        parent_id = info.get("parentID")
        if (
            not isinstance(child_id, str)
            or child_id == ""
            or not isinstance(parent_id, str)
            or parent_id == ""
        ):
            return
        root_runtime_id = parent_id
        if not self._runtime_session_known(parent_id):
            root_runtime_id = self._child_runtime_sessions.get(parent_id, "")
        if root_runtime_id == "":
            return
        if self._child_runtime_sessions.get(child_id) == root_runtime_id:
            return
        self._child_runtime_sessions[child_id] = root_runtime_id
        logger.debug(
            "[brain] 子会话入册：child=%s -> root=%s", child_id, root_runtime_id
        )

    def _forget_child_runtime_session(self, properties: Mapping[str, Any]) -> None:
        info = properties.get("info")
        if not isinstance(info, dict):
            return
        child_id = info.get("id")
        if isinstance(child_id, str):
            self._child_runtime_sessions.pop(child_id, None)

    def _runtime_session_known(self, runtime_session_id: str) -> bool:
        return any(
            session.runtime_session_id == runtime_session_id
            for connection in self._connections.values()
            for session in connection.sessions.values()
        )

    def _resolve_root_runtime(self, runtime_session_id: str) -> tuple[str, bool]:
        """事件里的 sessionID → (根运行时会话 id, 是否子会话)。认不出则回 `("", False)`。"""
        if self._runtime_session_known(runtime_session_id):
            return runtime_session_id, False
        root_runtime_id = self._child_runtime_sessions.get(runtime_session_id)
        if root_runtime_id is None:
            return "", False
        return root_runtime_id, True

    def _sessions_for_runtime(
        self, root_runtime_id: str
    ) -> list[tuple[WebSocket, ChatSession]]:
        """同一根运行时会话名下绑定的全部 (ws, session) 对（多标签页亦然——Set 语义，
）。"""
        targets: list[tuple[WebSocket, ChatSession]] = []
        for websocket, connection in list(self._connections.items()):
            for session in connection.sessions.values():
                if session.runtime_session_id == root_runtime_id:
                    targets.append((websocket, session))
        return targets

    def _track_message_role(
        self, properties: Mapping[str, Any], is_child: bool
    ) -> None:
        """`handleMessageUpdated`：记录 messageID → role。

        子会话的消息**不记**（`if (isChild) return`）：子代理 transcript
        不靠 role 渲染，并且 id 碰撞时也不该让子消息覆盖父级 user part。
        压缩消息记入 `_compaction_message_ids`，其 part 后续一律丢弃。
        容量上限 200，满了丢最旧一条。
        """
        if is_child:
            return
        info = properties.get("info")
        if not isinstance(info, dict):
            return
        message_id = info.get("id")
        role = info.get("role")
        if (
            not isinstance(message_id, str)
            or message_id == ""
            or not isinstance(role, str)
            or role == ""
        ):
            return
        if (
            message_id not in self._message_roles
            and len(self._message_roles) >= MAX_TRACKED_MESSAGE_ROLES
        ):
            oldest = next(iter(self._message_roles), None)
            if oldest is not None:
                self._message_roles.pop(oldest, None)
        self._message_roles[message_id] = role
        is_compaction = role == "assistant" and (
            info.get("summary") is True
            or info.get("mode") == "compaction"
            or info.get("agent") == "compaction"
        )
        if is_compaction:
            if len(self._compaction_message_ids) >= MAX_TRACKED_MESSAGE_ROLES:
                # set 无序；超限时清空重来（压缩消息本就短命，宁可漏丢几条旧 id，
                # 也不让这个集合无限长）。
                self._compaction_message_ids.clear()
            self._compaction_message_ids.add(message_id)

    async def _push_part_updated(
        self,
        properties: Mapping[str, Any],
        is_child: bool,
        targets: list[tuple[WebSocket, ChatSession]],
    ) -> None:
        """`message.part.updated` → `part_updated`（bridge  + 网关补
        `session_id`）。

        本帧是 `part_delta` 的**前置**：渲染端 partStore 的 `handlePartDelta` 仅会向
        已存在的 part 追加文本（原样 `const part = this.parts.get(partId);
        if (!part) return;`）；所以一旦缺少 part 创建帧，流式文本就一条也上不了屏。

        复用的四格：

        1. **过滤**：`synthetic` / `ignored` / `type === "compaction"` 不转发
           ；压缩消息的 part 不转发。
        2. **回显跳过**：对每条会话的第一条 root text part，去首尾空白后若与上次发送的
           用户文本相同 → 不发 `part_updated`，改发 `user_message_id`；
           渲染端据此把本地乐观消息关联到 runtime message id。
           ⚠️ 按理还应先剥 `CONTEXT_PREFIX_RE`（IM/历史包装）；本文件未建那层包装，
           仅做 trim 比较——带包装的回显会多显示一条（记录在案）。
        3. **role 盖章**：由 `stampPartRole` 负责——仅当 role 表标记为
           `user` 的 text part 才补 `role: "user"`（浅拷贝，原对象不受污染）；
           其余一律原样透传（渲染端缺 role 时按 agent 处理）。
        4. **子会话 part 不跳过回显**（`agentName` 有值即免做 echo 检查，
             即 `!agentName` 条件）。

        本文件**未建**（照实记录）：tool/task 的子会话记录与 `first_*` 遥测
        ——它们属于子会话图/推流全面（待办 #6）。
        """
        part = properties.get("part")
        if not isinstance(part, dict):
            return
        part_id = part.get("id")
        part_type = part.get("type")
        if (
            not isinstance(part_id, str)
            or part_id == ""
            or not isinstance(part_type, str)
            or part_type == ""
        ):
            return
        message_id = part.get("messageID")
        if not isinstance(message_id, str):
            message_id = ""
        if (
            message_id != ""
            and message_id in self._compaction_message_ids
        ):
            return
        if (
            part.get("synthetic") is True
            or part.get("ignored") is True
            or part_type == "compaction"
        ):
            return
        for websocket, session in targets:
            skip_echo = False
            if (
                part_type == "text"
                and not is_child
                and not session.context_prefix_stripped
            ):
                # `this.contextPrefixStripped = true` 在比较之后无条件置真
                # 每条会话只认第一条 text part 是回显候选。
                session.context_prefix_stripped = True
                raw_text = part.get("text")
                if (
                    isinstance(raw_text, str)
                    and session.last_user_content
                    and trim_text(raw_text) == session.last_user_content
                ):
                    skip_echo = True
            if skip_echo:
                if message_id != "":
                    await self.send_json(
                        websocket,
                        {
                            "type": "user_message_id",
                            "runtime_message_id": message_id,
                            "session_id": session.ui_session_id,
                        },
                    )
                continue
            frame_part: Mapping[str, Any] = part
            is_user_text_part = (
                part_type == "text"
                and message_id != ""
                and self._message_roles.get(message_id) == "user"
            )
            if is_user_text_part:
                # 浅拷贝：不把 role 写回共享对象。
                frame_part = {**part, "role": "user"}
            if (
                part_type == "text"
                and not is_user_text_part
                and self._part_has_visible_text(part)
            ):
                # 兜底判据：这一轮**有内容** ⇒ 回合结束时补"完成"而不是"空回复"。
                # 用户自己的 part 不算（渲染端也把它当本地气泡、不上屏成助手回复）。
                session.turn_had_content = True
            await self.send_json(
                websocket,
                {
                    "type": "part_updated",
                    "part": frame_part,
                    "session_id": session.ui_session_id,
                },
            )

    @staticmethod
    def _part_has_visible_text(part: Mapping[str, Any]) -> bool:
        """text part 是否含有**用户可见内容**（空快照不计；口径同 JS `trim`）。"""
        text = part.get("text")
        return isinstance(text, str) and trim_text(text) != ""

    async def _push_part_delta(
        self,
        properties: Mapping[str, Any],
        targets: list[tuple[WebSocket, ChatSession]],
    ) -> None:
        """`message.part.delta` → `part_delta`（`handlePartDelta`）。

        协议守卫：`if (!delta) return; if (!partId) return;`——delta 或 partId 为空即不发。
        本文件再叠一层类型闸（非字符串一律不发）：帧里 `delta` 必须是字符串，若把对象
        发给渲染端，`partStore.handlePartDelta` 会拼出 `[object Object]`。
        """
        delta = properties.get("delta")
        part_id = properties.get("partID", properties.get("partId", ""))
        if not isinstance(delta, str) or delta == "":
            return
        if not isinstance(part_id, str) or part_id == "":
            return
        for websocket, session in targets:
            # 兜底判据：这一轮**有内容** ⇒ 回合结束时补"完成"而不是"空回复"。
            session.turn_had_content = True
            await self.send_json(
                websocket,
                {
                    "type": "part_delta",
                    "partId": part_id,
                    "delta": delta,
                    "session_id": session.ui_session_id,
                },
            )

    async def _push_session_idle(
        self,
        runtime_session_id: str,
        is_child: bool,
        targets: list[tuple[WebSocket, ChatSession]],
    ) -> None:
        """`session.idle` → `session_idle`。

        根帧：`{type, session_id}`；子帧：`{type, childSessionId, session_id}`（键序同
        bridge emit，gateway 再补 `session_id`）。
        根 idle 表示本轮结束：清 `agent_running` 与投递记录（`resetSessionToIdle`，
）；子 idle 不影响根的忙态。
        """
        for websocket, session in targets:
            if not is_child:
                # ★ 首终态唯一：兜底可能已经认领了本轮终态（它的发帧
                # 还在 await 中），这条**真实** idle 就不再重复发；反之本帧先到则认领，
                # 兜底到点会看到闸已关。
                if not self._claim_turn_terminal(session):
                    logger.info(
                        "[brain] 本轮终态已发过，晚到的 session_idle 不再重复"
                        "（session=%s）",
                        session.ui_session_id,
                    )
                    continue
            frame: dict[str, Any] = {"type": "session_idle"}
            if is_child:
                frame["childSessionId"] = runtime_session_id
            frame["session_id"] = session.ui_session_id
            await self.send_json(websocket, frame)
            if not is_child:
                session.agent_running = False
                session.active_delivery = None

    async def _push_session_error(
        self,
        properties: Mapping[str, Any],
        runtime_session_id: str,
        is_child: bool,
        targets: list[tuple[WebSocket, ChatSession]],
    ) -> None:
        """`session.error` → `session_error`（bridge emit 后由
        gateway 补 `session_id`）。

        协议先跑 `normalizeUserFacingError(props.error, {fallbackCode:
        RUNTIME_SESSION_ERROR, fallbackMessage: GENERIC_RUNTIME_MESSAGE, retryable: true})`
        ，再 emit：

        - 根帧：`{type: "session_error", content, error}`；
        - 子帧：`{type: "session_error", content, error, childSessionId}`。

        本文件**只出通用文案**（provider 原始错误可能夹带请求内容，不能整段上网），
        原始错误截断后**仅写日志**。`error` 对象共三键（`toStardustError`）。
        子会话错误**不触碰根的忙态**（子错误只调 `markChildRunTerminal`）。
        """
        raw_error = properties.get("error")
        logger.warning(
            "[brain] session.error：%s",
            str(raw_error)[:BRAIN_ERROR_LOG_MAX_CHARS],
        )
        error_payload = {
            "error_code": RUNTIME_SESSION_ERROR,
            "user_message": GENERIC_RUNTIME_MESSAGE,
            "retryable": True,
        }
        for websocket, session in targets:
            if not is_child and session.cancelled_by_user:
                # 用户刚取消：这一条是本轮中止的副作用，不再弹错误（
                # `userCancelState.shouldSuppressTerminalError` 同义）。
                continue
            if not is_child and not self._claim_turn_terminal(session):
                # 首终态唯一：兜底/取消已收口，这条晚到的错误不再重复发。
                logger.warning(
                    "[brain] 本轮终态已发过，晚到的 session.error 不再重复"
                    "（session=%s）",
                    session.ui_session_id,
                )
                continue
            frame: dict[str, Any] = {
                "type": "session_error",
                "content": GENERIC_RUNTIME_MESSAGE,
                "error": dict(error_payload),
            }
            if is_child:
                frame["childSessionId"] = runtime_session_id
            frame["session_id"] = session.ui_session_id
            await self.send_json(websocket, frame)
            if not is_child:
                session.agent_running = False
                session.active_delivery = None

    # ── 回合终态兜底（回合结束但脑没发终态）────────────────────────────
    # 三个入口：① 脑的 message POST 返回（回合结束，见 `submit_to_brain`）；
    # ② SSE 依赖服务正常 EOF（`_sse_loop`）；③ grace_window 之后的 POST 失败（失败终态）。
    # 判据与现场见 `TURN_END_FINALIZE_GRACE_SECONDS` 上面那段注释。

    def _mark_turn_terminal(self, session: ChatSession) -> None:
        """记下「**本会话 UI** 已收到终态」——服务于"帧先发出去、事后才记"的那几路
        （同连接取消失败的 error 答复、chat 受理失败的 error）。

        凡要发帧的终态（真实 idle/error、兜底）一律经由 `_claim_turn_terminal`（先同步
        认领，再发帧）；两条路写的是同一格 `turn_terminal_sent`。
        """
        session.turn_terminal_sent = True

    def _claim_turn_terminal(self, session: ChatSession) -> bool:
        """同步**认领**本轮终态：成功返回 True，已被认领返回 False。

        Why 必须先认领再发帧：真实终态（`session.idle`/`session.error`）可能
        插在"检查 turn_terminal_sent"与"await send"中间；两条路径若都先查后发，就会各发
        一条终态。认领是同步动作、不含 await，先到者胜，后到者静默跳过并记日志。
        """
        if session.turn_terminal_sent:
            return False
        session.turn_terminal_sent = True
        return True

    def _turn_targets(
        self, session: ChatSession
    ) -> list[tuple[WebSocket, ChatSession]]:
        """同一根运行时会话名下的全部 (连接, 会话)——多标签页同样要收口。"""
        if session.runtime_session_id is None:
            return []
        return self._sessions_for_runtime(session.runtime_session_id)

    async def _close_open_turn(
        self,
        session: ChatSession,
        turn_seq: int,
        *,
        empty_notice: bool,
    ) -> int:
        """补齐这一轮的终态，返回**实际收口的连接数**（0 ＝ 均已收口/已换回合）。

        当 `empty_notice=True` 时，先发一条空态 text part，再发完成终态。

        Why 要逐 target 核 `turn_seq` 并**同步认领**：延迟兜底与脑侧终态可能只差
        几毫秒；先认领者完成收口，后到的 target 直接跳过（不重复发终态）。
        """
        settled = 0
        for websocket, target in self._turn_targets(session):
            if target.turn_seq != turn_seq:
                continue
            # ★ 先同步认领、再 await 发帧：真实终态插在 await 之间时，
            # 认领闸会先关上，晚到的那条不会重复发。
            if not self._claim_turn_terminal(target):
                continue
            target.agent_running = False
            target.active_delivery = None
            if empty_notice:
                # 形状＝现有 `part_updated`＋ 一条合成 text part；
                # 这是现有协议里唯一能让"空态"上屏且不弹错误气泡的形状。
                await self.send_json(
                    websocket,
                    {
                        "type": PART_UPDATED_FRAME_TYPE,
                        "part": {
                            "id": f"{EMPTY_REPLY_PART_ID_PREFIX}-{turn_seq}",
                            "type": "text",
                            "text": EMPTY_REPLY_NOTICE,
                        },
                        "session_id": target.ui_session_id,
                    },
                )
            await self.send_json(
                websocket,
                {
                    "type": SESSION_IDLE_FRAME_TYPE,
                    "session_id": target.ui_session_id,
                },
            )
            settled += 1
        return settled

    def _schedule_turn_finalize(
        self, session: ChatSession, turn_seq: int
    ) -> None:
        """回合结束（POST 返回）之后延后补终态；窗口内若脑侧终态先到，则自动作废。

        Why 必须收 `turn_seq`，不能进来时读 `session.turn_seq`：调用可能落在上一轮
        的宽限回调里（已晚于下一轮开始），读快照会把旧轮的结束记到新轮头上。

        Why 用 `loop.call_later` 而非 `sleep` 任务：收尾窗口默认 2 s，测试/退场时
        连接可能先消失（`TestClient.close` 不跑 lifespan shutdown）；挂一个长睡眠任务
        会在事件循环关闭时留下 "Task was destroyed but it is pending"。定时器句柄在
        循环关闭时静默丢弃，到点后才起一个只跑几个 await 的短任务。
        """
        loop = asyncio.get_running_loop()
        handle_holder: list[asyncio.TimerHandle] = []

        def _on_timer() -> None:
            if handle_holder:
                self._turn_finalize_handles.discard(handle_holder[0])
            task = asyncio.create_task(
                self._finalize_turn_after_grace(session, turn_seq),
                name=f"agent-gateway-turn-finalize-{session.ui_session_id}",
            )
            self._turn_finalize_tasks.add(task)
            task.add_done_callback(self._turn_finalize_tasks.discard)

        handle = loop.call_later(
            self.turn_end_finalize_grace_seconds, _on_timer
        )
        handle_holder.append(handle)
        self._turn_finalize_handles.add(handle)

    async def _finalize_turn_after_grace(
        self, session: ChatSession, turn_seq: int
    ) -> None:
        if session.turn_seq != turn_seq:
            # 新一轮已开始（上一轮的窗口不该收口新回合）。
            return
        if session.turn_finalize_suppressed:
            # 跨连接取消失败：别人的失败答复不能替本会话造终态；真终态仍会
            # 从 `_push_session_idle/_push_session_error` 与 SSE 断线那几路正常到达。
            return
        # 终态闸在 `_close_open_turn` / `_settle_turn_failed` 里（同步认领）；
        # 这里不另查 `turn_terminal_sent`——那会成一道没有牙的影子闸。
        if not (session.agent_running or session.active_delivery is not None):
            # 不忙＝没有等待中的 UI，补终态没有意义。
            return
        if session.turn_had_content:
            settled = await self._close_open_turn(
                session, turn_seq, empty_notice=False
            )
            if settled:
                logger.info(
                    "[ws] 回合已结束但脑未发终态：补完成终态（session=%s，%s 条连接）",
                    session.ui_session_id,
                    settled,
                )
        else:
            settled = await self._close_open_turn(
                session, turn_seq, empty_notice=True
            )
            if settled:
                logger.info(
                    "[ws] 回合已结束且脑无任何内容：补空回复终态（session=%s，%s 条连接）",
                    session.ui_session_id,
                    settled,
                )

    async def _settle_turn_failed(
        self,
        session: ChatSession,
        turn_seq: int,
        error_code: str,
        user_message: str,
        detail: str,
    ) -> None:
        """异常没有终态可等（宽限窗口后 POST 失败）⇒ 补一个**失败**终态，UI 不许永久忙。

        终态闸只设在下面逐 target 的同步认领处（这里不再另设早退闸，免得留下一道没牙的影子闸）。
        """
        if session.turn_seq != turn_seq:
            return
        if session.turn_finalize_suppressed:
            # 同 `_finalize_turn_after_grace`：跨连接取消失败后不补合成终态。
            return
        settled = 0
        for websocket, target in self._turn_targets(session):
            if target.turn_seq != turn_seq:
                continue
            # 先同步认领、再 await 发帧（同 `_close_open_turn`）。
            if not self._claim_turn_terminal(target):
                continue
            target.agent_running = False
            target.active_delivery = None
            # 帧型取连接级 `error`：渲染端只处理**带 session_id** 的 error 帧
            # 这是能解忙的那一型（`session_error` 不在其帧表里）。
            await self.send_error(
                websocket,
                error_code,
                user_message,
                True,
                target.ui_session_id,
            )
            settled += 1
        if settled == 0:
            # 没有可通知的连接（已断开）：不改状态、不假装发过。
            return
        logger.error(
            "[brain] 回合失败且没有终态，已补失败终态（session=%s code=%s，%s 条连接）：%s",
            session.ui_session_id,
            error_code,
            settled,
            detail,
        )

    async def _finalize_turns_after_stream_end(self) -> None:
        """SSE 依赖服务正常 EOF：这条流不会再送本轮终态 ⇒ 按有无内容补齐。

        异常断流由 `_notify_brain_disconnected_once` 处理（失败终态），不在本处。
        """
        for connection in list(self._connections.values()):
            for session in list(connection.sessions.values()):
                if not (
                    session.agent_running or session.active_delivery is not None
                ):
                    continue
                turn_seq = session.turn_seq
                if session.turn_had_content:
                    settled = await self._close_open_turn(
                        session, turn_seq, empty_notice=False
                    )
                    if settled:
                        logger.warning(
                            "[brain] SSE 正常结束后补完成终态（session=%s，%s 条连接）",
                            session.ui_session_id,
                            settled,
                        )
                else:
                    settled = await self._close_open_turn(
                        session, turn_seq, empty_notice=True
                    )
                    if settled:
                        logger.warning(
                            "[brain] SSE 正常结束且本轮无内容：补空回复终态"
                            "（session=%s，%s 条连接）",
                            session.ui_session_id,
                            settled,
                        )

    def _cancel_turn_finalize_tasks(self) -> None:
        """取消在途兜底（没有 UI 可通知时无需再补；也避免收尾留下 pending task）。"""
        for handle in list(self._turn_finalize_handles):
            handle.cancel()
        self._turn_finalize_handles.clear()
        tasks = list(self._turn_finalize_tasks)
        self._turn_finalize_tasks.clear()
        for task in tasks:
            if not task.done():
                task.cancel()

    async def submit_to_brain(
        self,
        session: ChatSession,
        content: str,
        delivery: str,
        model: dict[str, str] | None = None,
    ) -> str:
        """原件＝`runtimeService.sendMessage`＋`sendMessage`。

        五件（原 TODO 逐条落地）：

        1. **先 `ensureSession`**：若还没有
           `runtime_session_id`，先 `POST ${OPENCODE_URL}/session`
           （body `{title, agent}`），把返回的 `id` 绑到会话上；
        2. **等事件流就绪**（默认上限 10 s；构造参数
           `event_stream_ready_timeout_seconds` 可注入）：未就绪就直接按 RUNTIME_STREAM_ERROR
           回错——否则首轮 `message.part.*` 会丢；
        3. **再 POST `${OPENCODE_URL}/session/{id}/message`**，body 为
           `{"parts": [{"type": "text", "text": content}]}`；
        4. **10 s grace_window**：10 s 内收到 2xx → `"opencode_http"`；
           10 s 内未回错 → `"grace_window"`（不掐断 fetch，后台继续盯；
            的 `reportBackgroundFailure` 对应物是
           `_log_grace_window_result`）。等待时长有**注入点**（构造参数
           `send_accept_timeout_seconds`，默认仍为 10 s；单测可缩短）；
        5. **失败**则抛 `BrainDeliveryError`（`handle_chat_message` 翻成那套
           `error` 帧）。

        ⚠️ 本包**仍未建**（照实登记，不粉饰）：附件 `file` part、
        `model`/`system`、`source_type`/语言检测 metadata
        （`createTextPart`）——均属于会话服务/附件面（待办 #4）。
        """
        runtime_session_id = await self._ensure_runtime_session(session)
        # ★ 先等 SSE 流就绪再发——订阅晚于首轮事件就会丢
        # `message.part.*`，用户只能看到"结束"看不到回复。上限 10 s。
        try:
            await asyncio.wait_for(
                self._sse_ready.wait(),
                timeout=self.event_stream_ready_timeout_seconds,
            )
        except asyncio.TimeoutError as error:
            # 这一格抛 `RuntimeMessageDeliveryError("OpenCode event stream is not ready")`
            # 由 `normalizeRuntimeDeliveryError` 翻成
            # RUNTIME_STREAM_ERROR + "Failed to process message."。
            raise BrainDeliveryError(
                RUNTIME_STREAM_ERROR,
                PROCESS_MESSAGE_FAILED_MESSAGE,
                True,
                "OpenCode event stream is not ready",
            ) from error
        # `session.sseBridge?.setLastUserContent(content)`：part_updated
        # 靠它识别脑侧回显的用户文本（跳过重复渲染）。
        session.last_user_content = trim_text(content)
        session.context_prefix_stripped = False
        # 新回合开始：上一轮的"用户取消"抑制标记作废（userCancelState 按回合清）。
        session.cancelled_by_user = False
        # 新回合重置兜底三格。`turn_seq` 递增 ⇒ 上一轮排的延后兜底核对不上，
        # 不会把旧回合的终态打到这一轮上。
        session.turn_seq += 1
        session.turn_terminal_sent = False
        session.turn_finalize_suppressed = False
        session.turn_had_content = False
        # ★ 本轮序号**在这里捕获**，后面所有回调都带它：宽限窗口的回调可能
        # 晚于下一轮开始才执行，届时读 `session.turn_seq` 会读到**新一轮**的号，
        # 把上一轮的结束记到下一轮头上（2 s 后把仍在跑的下一轮空回复收口）。
        turn_seq = session.turn_seq
        message_url = (
            f"{self.opencode_url}/session/{quote(runtime_session_id, safe='')}/message"
        )
        body: dict[str, Any] = {
            "parts": [{"type": "text", "text": content}],
        }
        # ★ 显式选过模型才带这一格——缺省路径的 body 与会话行为原样节不变
        # （老客户端/老测试不受影响）。形状闸在 `_read_message_model`。
        if model is not None:
            body["model"] = model
        logger.info(
            "[brain] sendMessage: POST %s（session=%s delivery=%s）",
            message_url,
            session.ui_session_id,
            delivery,
        )
        fetch_task: asyncio.Task[httpx.Response] = asyncio.create_task(
            self._post_brain_message(message_url, body),
            name=f"brain-send-{session.ui_session_id}",
        )
        try:
            done, _pending = await asyncio.wait(
                {fetch_task}, timeout=self.send_accept_timeout_seconds
            )
        except asyncio.CancelledError:
            # 连接被取消时 fetch 仍可能已经发出去：不掐断（`void fetchPromise`
            # 同义），但必须把异常取走，免得事件循环报
            # "Task exception was never retrieved"。
            if not fetch_task.done():
                fetch_task.add_done_callback(
                    partial(
                        self._log_grace_window_result,
                        session=session,
                        turn_seq=turn_seq,
                    )
                )
            raise
        if not done:
            # grace_window：10 s 后假定已受理，后台继续盯结果。
            fetch_task.add_done_callback(
                partial(
                    self._log_grace_window_result,
                    session=session,
                    turn_seq=turn_seq,
                )
            )
            logger.info(
                "[brain] sendMessage: still processing after %.0fs (SSE handles events) session=%s",
                self.send_accept_timeout_seconds,
                session.ui_session_id,
            )
            return ACCEPTED_BY_GRACE_WINDOW
        try:
            response = fetch_task.result()
        except httpx.HTTPError as error:
            raise _brain_error_for_transport(error) from error
        if not response.is_success:
            raise _brain_error_for_http_status(response.status_code)
        # 这一发返回＝整轮 turn 结束（`read=None`，见 `_post_brain_message`）。
        # 给在途的 SSE 终态留一个收尾窗口；窗口内没有终态就兜底补一条。
        # 带**本回合**的 turn_seq（不是回调触发时的会话快照）。
        self._schedule_turn_finalize(session, turn_seq)
        return ACCEPTED_BY_OPENCODE_HTTP

    async def _ensure_runtime_session(self, session: ChatSession) -> str:
        """`ensureSession` 的**最小那一半**：绑一个运行时会话。

        Why 要上锁：并发两条消息可能同时看到 `None`，于是各建一个运行时会话——脑侧
        会多出一条没人订阅的会话，回复也随之分叉。`ensureSession` 依赖调用时序/去重；
        本文件改用一把进程内锁，把"查-建-绑"收成一次临界区。
        """
        if session.runtime_session_id is not None:
            # 泵可能因换址重启/异常退出而停着；每次发消息前补一次（幂等）。
            # 对应 `ensureSession` 对既有 runtimeSessionId 重新订阅 bridge
            # （`claimDetachedBridge` 一族）。
            self._ensure_sse_pump()
            return session.runtime_session_id
        async with self._runtime_session_lock:
            if session.runtime_session_id is not None:
                return session.runtime_session_id
            url = f"{self.opencode_url}/session"
            body = {
                # 传的是 `session.name`；本仓会话行没有 name 列
                # （会话服务未建，见 `ChatSession` docstring），用 UI 会话 id 顶替——
                # 脑侧只把它当标题显示，不参与路由。
                "title": session.ui_session_id,
                "agent": RUNTIME_SESSION_AGENT_NAME,
            }
            timeout = httpx.Timeout(
                connect=BRAIN_CONNECT_TIMEOUT_SECONDS,
                read=BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS,
                write=BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS,
                pool=BRAIN_CONNECT_TIMEOUT_SECONDS,
            )
            try:
                async with httpx.AsyncClient(
                    timeout=timeout, trust_env=False
                ) as client:
                    response = await client.post(
                        url, json=body, headers=self._brain_request_headers()
                    )
            except httpx.HTTPError as error:
                raise _brain_error_for_transport(error) from error
            if not response.is_success:
                raise _brain_error_for_http_status(response.status_code)
            try:
                payload = response.json()
            except ValueError as error:
                raise BrainDeliveryError(
                    RUNTIME_SESSION_ERROR,
                    GENERIC_RUNTIME_MESSAGE,
                    True,
                    f"OpenCode 建会话返回了非 JSON：{_brain_error_detail(error)}",
                ) from error
            runtime_session_id = (
                payload.get("id") if isinstance(payload, dict) else None
            )
            if (
                not isinstance(runtime_session_id, str)
                or runtime_session_id.strip() == ""
            ):
                raise BrainDeliveryError(
                    RUNTIME_SESSION_ERROR,
                    GENERIC_RUNTIME_MESSAGE,
                    True,
                    f"OpenCode 建会话返回体缺 id：{str(payload)[:BRAIN_ERROR_LOG_MAX_CHARS]}",
                )
            session.runtime_session_id = runtime_session_id
            logger.info(
                "[brain] ensureSession: ui=%s ↔ runtime=%s",
                session.ui_session_id,
                runtime_session_id,
            )
            # `ensureSession` 之后才订阅 SSE（bridge 建立时 `startConnection`，
            self._ensure_sse_pump()
            return runtime_session_id

    def _brain_request_headers(self) -> dict[str, str]:
        """脑请求头：仅当设置过凭据才附 `Authorization`（`buildHeaders`）。"""
        if self._opencode_auth_header is None:
            return {}
        return {"Authorization": self._opencode_auth_header}

    async def _post_brain_message(
        self, url: str, body: Mapping[str, Any]
    ) -> httpx.Response:
        """`sendMessage` 的那一发 POST。

        `read=None` 是**按协议约定**：`runtimeDeadlineSignal("turn-submit-blocking")` 不设
        超时——OpenCode 会一直挂到整轮 turn 结束（可能 5+ 分钟）；
        何时回客户端由外层 10 s race 决定，本文件不靠 HTTP 超时。
        """
        timeout = httpx.Timeout(
            connect=BRAIN_CONNECT_TIMEOUT_SECONDS,
            read=None,
            write=BRAIN_CONTROL_WRITE_TIMEOUT_SECONDS,
            pool=BRAIN_CONNECT_TIMEOUT_SECONDS,
        )
        async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
            return await client.post(
                url, json=body, headers=self._brain_request_headers()
            )

    def _log_grace_window_result(
        self,
        task: asyncio.Task[httpx.Response],
        *,
        session: ChatSession,
        turn_seq: int,
    ) -> None:
        """grace_window 之后的后台结果（`reportBackgroundFailure`）。

        Why 必须读结果：不读便等于把异常留给事件循环（未取异常告警），读了才谈得上
        "失败不静默"。这里**不做重投**——只记录后台失败，由用户自行重发。

        ★ 这一发**就是**「整轮 turn 结束」的信号（`_post_brain_message` 的
        `read=None`，一直挂到回合结束）。所以除日志之外，还要按结果收口：
        2xx ⇒ 延后兜底（有内容→完成 / 无内容→空回复）；失败 ⇒ 失败终态。
        此前只记日志 ⇒ 空流现场 UI 永久忙。

        ★ `turn_seq` 是**发起本轮时捕获的号**（由 `submit_to_brain` 传入），
        不可在回调里读 `session.turn_seq`——回调可能晚于下一轮开始才执行。
        """
        if task.cancelled():
            return
        try:
            response = task.result()
        except Exception as error:  # noqa: BLE001 —— 后台回调必须自己兜住
            detail = _brain_error_detail(error)
            logger.error(
                "[brain] sendMessage background failure（grace_window 之后）：%s",
                detail,
            )
            if isinstance(error, httpx.HTTPError):
                delivery_error = _brain_error_for_transport(error)
            else:
                delivery_error = BrainDeliveryError(
                    RUNTIME_STREAM_ERROR,
                    GENERIC_RUNTIME_MESSAGE,
                    True,
                    detail,
                )
            self._spawn_turn_failure(session, turn_seq, delivery_error)
            return
        if not response.is_success:
            logger.error(
                "[brain] sendMessage background rejected（grace_window 之后）：HTTP %s",
                response.status_code,
            )
            self._spawn_turn_failure(
                session,
                turn_seq,
                _brain_error_for_http_status(response.status_code),
            )
            return
        # 回合正常结束：和在窗口内返回的那条路一样，延后补终态（窗口内到了就作废）。
        self._schedule_turn_finalize(session, turn_seq)

    def _spawn_turn_failure(
        self, session: ChatSession, turn_seq: int, error: BrainDeliveryError
    ) -> None:
        """后台失败需要出帧，但回调是同步的：起一个任务补**失败终态**。"""
        task = asyncio.create_task(
            self._settle_turn_failed(
                session,
                turn_seq,
                error.error_code,
                error.user_message,
                error.detail,
            ),
            name=f"agent-gateway-turn-failed-{session.ui_session_id}",
        )
        self._turn_finalize_tasks.add(task)
        task.add_done_callback(self._turn_finalize_tasks.discard)

    def resolve_session(self, websocket: WebSocket, session_id: Any) -> ChatSession | None:
        """`resolveSession`＋ 差异①（首见就地记录）。

        协议约定两格：`!sessionId` → 记一条 error 日志并回 `undefined`；查连接表（
        `sessionService.getSession`）——查不到同样回 `undefined`。
        本包第一格照旧；第二格在**查不到时**就地记录（本仓会话服务未建，撤法见 docstring）。
        """
        connection = self._connections.get(websocket)
        if connection is None:  # 理论上到不了（连接已在表里）；防御性早退，不静默
            logger.error("[ws] 收到消息时连接不在表里（状态不一致）")
            return None
        if not isinstance(session_id, str) or trim_text(session_id) == "":
            # `this.log.error("Client sent message without session_id - rejecting")`
            logger.error("[ws] Client sent message without session_id - rejecting")
            return None
        session = connection.sessions.get(session_id)
        if session is None:
            session = ChatSession(
                ui_session_id=session_id,
                created_at=_now_ms_iso(),
            )
            connection.sessions[session_id] = session
            logger.warning(
                "[ws] 未登记的 session_id 就地登记（兼容处理①，会话服务未建）：%s", session_id
            )
        return session

    def arm_active_delivery(self, session: ChatSession, client_message_id: Any) -> None:
        """`armActiveDelivery`——**整体替换**（并非合并）。"""
        if not client_message_id:
            # 协议约定：`armActiveDelivery(session, clientMessageId)` 无条件写；但 `sendMessage*`
            # 都以 `!clientMessageId` 早退，写进去也没人读。这里不写，免得留一条空壳。
            return
        session.active_delivery = ActiveDelivery(client_message_id=client_message_id)

    # ── 广播（`broadcast`）────────────────────────────
    async def broadcast(self, message: dict[str, Any]) -> int:
        """`broadcast(msg)`：**发给所有已连客户端**，并回写出去的帧数。

        帧协议语义：同一帧遍历客户端集合逐个发送；`open_remote_tool` /
        `close_remote_tool` 两种类型另记一次遥测；发送次序按集合的遍历序。

        三处与本仓的差别（均已记录在案，此处不假装一致）：

        1. **客户端集合**取自 `self._connections`（本层连接表），而非协议里的
           "服务器对象"连接集合——本仓没有那一层可问；两者在这条链上同进同出
           （`handle_connection` 登记、`finally`
           注销），是同一份事实。**先做 `list(...)` 快照**：`send_json` 会让出事件循环，
           期间可能有连接注销（直接改字典 ⇒ 边迭代边改会 RuntimeError）。
        2. 那两型帧的遥测（`this.rt.info`）
           本仓没有这一层，**未建**（不记作差异：它与帧形状无关）。
        3. 协议约定不返回值；本仓返回"成功写出几帧"——**观察面**（供测试与运维，不出网）。
           写失败的那几个由 `send_json` 自行记 warning（它本就带那条），这里不重复记。

        ⚠️ 协议里的守卫位于**连接期**（连接身份守卫），不在此跳
        ——因此凡握上手、进了注册表的连接都会收到（本仓该层身份守卫未建，见模块 docstring
        「未建面」）。
        """
        sent = 0
        for websocket in list(self._connections):
            if await self.send_json(websocket, message):
                sent += 1
        return sent

    async def broadcast_canvas_changed(
        self, origin: str, incremental: Mapping[str, Any] | None = None
    ) -> int:
        """『画布变了』——服务端自己写完画布后立即推的那一帧（`canvas:updated` 的出帧）。

        接线方＝`server/app.py` 的 `create_app`：`service.on_canvas_changed(
        app.state.agent_gateway.broadcast_canvas_changed)`。判据（哪档发、哪档不发、
        哪档带桶）落在服务侧（`Canvas._notify_canvas_changed` /
        `_generation_change_payload`），本方法只负责"拼帧 + 发给谁"。

        `origin`＝**写者**（由服务侧把 `WriteSource` 原样传下来），取值域与理由见
        `CANVAS_UPDATED_ORIGIN_SOURCES` 那段注释——它与"改动种类"的取值域并非同一套，
        本仓只把 `origin` 当诊断信息，接收侧不按它分支。

        `incremental`＝`None` 或生成来源的增量载荷（`sequence` ＋ 非空桶；形状见
        `CANVAS_UPDATED_FRAME_TYPE` 上面那一段）。**非生成写传 `None` ⇒ 帧字节按该类型
        默认形状生成**（向后兼容的第一条）。拼帧规则：

        - 键序：`type` → `origin` → `changeOrigin` → `sequence` → `version` → 四个桶
          （`CANVAS_UPDATED_BUCKET_KEYS` 的次序）；
        - 空桶/缺桶不出现（那一族 `?? []` 只在非空时并进载荷）；
        - 白名单外的键、非数组的桶值、缺整数序号、空/非字符串版本、缺/域外的
          `changeOrigin` ⇒ **发出之前**响亮抛（这是一帧会出网的内容；静默拼进去等于
          让对端收到它不认识的形状）。
        """
        if origin not in CANVAS_UPDATED_ORIGIN_SOURCES:
            # 防御：这是一个会出网的键，值域外的写法（比如哪天有人把渲染端那条路也接上）
            # 要在**发出去之前**响亮，而不是让对端收到一个没人认识的值。
            raise ValueError(f"未知的 canvas_updated origin：{origin!r}")
        frame: dict[str, Any] = {"type": CANVAS_UPDATED_FRAME_TYPE, "origin": origin}
        if incremental is not None:
            if not isinstance(incremental, Mapping):
                raise ValueError(f"canvas_updated 的增量载荷必须是对象：{incremental!r}")
            allowed = {
                CANVAS_UPDATED_CHANGE_ORIGIN_KEY,
                CANVAS_UPDATED_SEQUENCE_KEY,
                CANVAS_UPDATED_VERSION_KEY,
                *CANVAS_UPDATED_BUCKET_KEYS,
            }
            unknown = [key for key in incremental if key not in allowed]
            if unknown:
                raise ValueError(f"canvas_updated 增量载荷里有未知键：{unknown!r}")
            # ★ 来路标记是**必填**的。缺键（拼帧的一端漂了）或域外值（对端会
            # 读不懂、静默不闪）都在出网之前响亮——"没有标记"不许悄悄退化成"用户操作"
            # 或"生成"，那两种退化都会让 UI 说假话。
            change_origin = incremental.get(CANVAS_UPDATED_CHANGE_ORIGIN_KEY)
            if change_origin not in CANVAS_UPDATED_CHANGE_ORIGINS:
                raise ValueError(
                    "canvas_updated 增量载荷的 changeOrigin 必须是 "
                    f"{CANVAS_UPDATED_CHANGE_ORIGINS} 之一：{change_origin!r}"
                )
            frame[CANVAS_UPDATED_CHANGE_ORIGIN_KEY] = change_origin
            sequence = incremental.get(CANVAS_UPDATED_SEQUENCE_KEY)
            # 序号是乱序闸的判据：非整数/缺失都不许悄悄放过（不然增量帧退化成无序合并）。
            if not isinstance(sequence, int) or isinstance(sequence, bool):
                raise ValueError(f"canvas_updated 增量载荷缺整数 sequence：{sequence!r}")
            frame[CANVAS_UPDATED_SEQUENCE_KEY] = sequence
            # ★ 版本凭证。空串/非串是对端会采纳的假凭证 ⇒ 发帧之前响亮抛。
            if CANVAS_UPDATED_VERSION_KEY in incremental:
                version = incremental.get(CANVAS_UPDATED_VERSION_KEY)
                if not isinstance(version, str) or version == "":
                    raise ValueError(
                        f"canvas_updated 增量载荷的 version 必须是非空字符串：{version!r}"
                    )
                frame[CANVAS_UPDATED_VERSION_KEY] = version
            for key in CANVAS_UPDATED_BUCKET_KEYS:
                value = incremental.get(key)
                if value is None:
                    continue
                if not isinstance(value, (list, tuple)):
                    raise ValueError(f"canvas_updated 的桶 {key} 必须是数组：{value!r}")
                if value:
                    frame[key] = list(value)
        return await self.broadcast(frame)

    # ── 出帧（`sendJson` / `sendError` / `sendMessage*`）─────────────────
    async def send_json(self, websocket: WebSocket, message: dict[str, Any]) -> bool:
        """`sendJson`：socket 未开就**不写**（协议约定 `traceSend(…, "socket-not-open")`）。

        Why 再兜一层 try/except：协议侧写失败是异步错误（Node 的 ws
        把写失败交给 error 事件），而 Python 这边 `send_text` 会**就地抛**——抛出去便是
        一条没有记录的断连。写失败记 warning（本仓规矩：不许静默失败）。
        """
        if websocket.client_state is not WebSocketState.CONNECTED:
            return False
        try:
            # JSON 序列化：`ensure_ascii=False` 是**照协议约定**
            # ——写出的是 UTF-8 原字符，不是 `\uXXXX` 转义。
            await websocket.send_text(json.dumps(message, ensure_ascii=False))
            return True
        except Exception:  # noqa: BLE001 —— 见 docstring
            logger.warning("[ws] 写帧失败（连接可能刚断）", exc_info=True)
            return False

    async def send_error(
        self,
        websocket: WebSocket,
        error_code: str,
        user_message: str,
        retryable: bool,
        session_id: Any = JS_UNDEFINED,
        request_id: Any = JS_UNDEFINED,
    ) -> None:
        """错误帧的形状（帧协议事实）：

        - `type: "error"`、`content`＝用户可读文案、`session_id`；
        - `request_id` 仅在给了时附上，否则这个键整体不出现；
        - `error` 为 `{error_code, user_message, retryable}` 三键。

        ⚠️ `session_id` / `request_id` 的默认值是 `JS_UNDEFINED`（不是 `None`）：
        协议约定实参缺省时 `JSON.stringify` 会**丢弃该键**，写成 `null` 是另一回事。
        """
        message: dict[str, Any] = {"type": "error", "content": user_message}
        if session_id is not JS_UNDEFINED:
            message["session_id"] = session_id
        if request_id is not JS_UNDEFINED:
            message["request_id"] = request_id
        message["error"] = {
            "error_code": error_code,
            "user_message": user_message,
            "retryable": retryable,
        }
        await self.send_json(websocket, message)

    async def send_message_received(
        self, websocket: WebSocket, client_message_id: Any, session_id: str
    ) -> None:
        """`sendMessageReceived`。

        ⚠️ 首句 `if (!clientMessageId) return;`——缺了它这条帧就不发。
        """
        if not client_message_id:
            return
        await self.send_json(
            websocket,
            {
                "type": "message_received",
                "client_message_id": client_message_id,
                "session_id": session_id,
                "timestamp": _now_ms(),
            },
        )

    async def send_message_accepted(
        self,
        websocket: WebSocket,
        session: ChatSession,
        client_message_id: Any,
        accepted_by: str,
    ) -> None:
        """`sendMessageAccepted`。

        ⚠️ 协议守卫是 `if (!clientMessageId || !session.runtimeSessionId) return;`
        ——本文件**复用了两半**（接脑包补回后半；此前无脑绑定，
        补上后这条帧才发得出去）。
        尾段 `message_started` 的复用：它要求 `delivery.started`（由脑侧进度置位），
        本包没有置真点 ⇒ 这一帧本包发不出（照旧，不是省）。
        """
        if not client_message_id or not session.runtime_session_id:
            return
        delivery = session.active_delivery
        if delivery is not None and delivery.client_message_id == client_message_id:
            delivery.accepted = True
        await self.send_json(
            websocket,
            {
                "type": "message_accepted",
                "client_message_id": client_message_id,
                "session_id": session.ui_session_id,
                "runtime_session_id": session.runtime_session_id,
                "accepted_by": accepted_by,
            },
        )
        if (
            delivery is None
            or delivery.client_message_id != client_message_id
            or not delivery.started
            or delivery.started_notified
        ):
            return
        delivery.started_notified = True
        await self.send_json(
            websocket,
            {
                "type": "message_started",
                "client_message_id": client_message_id,
                "session_id": session.ui_session_id,
            },
        )


def _frame_text(message: dict[str, Any]) -> str:
    """一帧的文本：文本帧直接取；二进制帧按 UTF-8 解码后再解析。

    ⚠️ 二进制帧那一支必须 `errors="replace"`：非法字节序列要**替换成 U+FFFD**而非抛错
    （Python 的 `bytes.decode("utf-8")` 缺省会抛——这一格是"非法 JSON"与"服务端异常"
    的分界，照协议约定处理）。
    """
    text = message.get("text")
    if text is not None:
        return text
    payload = message.get("bytes")
    if payload is None:
        return ""
    return payload.decode("utf-8", errors="replace")


def _now_ms_iso() -> str:
    """`new Date.toISOString`（用于 `createdAt`）——UTC、毫秒精度、以 `Z` 结尾。"""
    return (
        datetime.fromtimestamp(time.time(), tz=timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def agent_gateway_for_app(app: Any) -> AgentGateway:
    """从 `app.state` 取网关实例（路由层唯一入口）。

    接线在 `server/app.py` 的 `create_app`（`app.state.agent_gateway = AgentGateway`）。
    取不到就**响亮抛**——那意味着接线断了，不是运行时状态。
    """
    gateway = getattr(app.state, "agent_gateway", None)
    if gateway is None:
        raise RuntimeError(
            "agent_gateway 未接线：create_app() 应把 AgentGateway 挂到 app.state.agent_gateway"
        )
    return gateway


__all__ = [
    "ACCEPTED_BY_GRACE_WINDOW",
    "ACCEPTED_BY_OPENCODE_HTTP",
    "CANVAS_UPDATED_BUCKET_KEYS",
    "CANVAS_UPDATED_CHANGE_ORIGIN_KEY",
    "CANVAS_UPDATED_CHANGE_ORIGINS",
    "CANVAS_UPDATED_FRAME_TYPE",
    "CANVAS_UPDATED_ORIGIN_SOURCES",
    "CANVAS_UPDATED_SEQUENCE_KEY",
    "DEFAULT_OPENCODE_URL",
    "GATEWAY_BAD_REQUEST",
    "GATEWAY_INTERNAL",
    "GATEWAY_NOT_IMPLEMENTED",
    "KNOWN_UNBUILT_FRAME_TYPES",
    "MAX_CONTENT_LENGTH",
    "MAX_SESSION_FIELD_LENGTH",
    "OPENCODE_URL_ENV",
    "RUNTIME_DRAINING",
    "SEND_ACCEPT_TIMEOUT_SECONDS",
    "UNBUILT_MESSAGE_FIELDS",
    "WS_PATH",
    "ActiveDelivery",
    "AgentGateway",
    "BrainDeliveryError",
    "ChatSession",
    "ConnectionState",
    "agent_gateway_for_app",
    "normalize_opencode_url",
]

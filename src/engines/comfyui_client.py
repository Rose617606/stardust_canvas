r"""ComfyUI 客户端 —— 生成层第一段的最底层：**跟 ComfyUI 说话的那一层**。

全段目标是「画布上按一下 → 跑到一台 ComfyUI 上 → 产物回到画布」。
本模块只管第一跳和最后一跳的**线上形状**：发活（`/prompt`）、问进度（`/history`）、
取货（`/view`）、传图（`/upload/image`）、叫停（`/interrupt`）。

## 线上形状（本模块与 ComfyUI 之间的契约）

| 这一段 | 形状 |
|---|---|
| `/prompt` 请求体 | `{client_id, prompt, extra_data:{comfy_usage_source}}` |
| 非 200 响应体 | `{error:{type,message,details}, node_errors}` |
| `node_errors` | 按节点 id 组织的错误对象；200 上也读，**原样**带出 |
| 2xx 但没有 `prompt_id` | 视同提交被拒 |
| `interrupt` | 有 id 带 `{"prompt_id"}`；无 id **不带 body**（清空队列） |
| 上传 / 取货 | 上传走 multipart；`/view` 取二进制 |
| 上传 MIME | **必带**；不带时云端回 400 |
| 上传文件名 | **必须 ASCII**；非 ASCII 到云端会变乱码 |
| `poll` 三态 | 不在 history ⇒ RUNNING；`completed` 且 `status_str == "success"` ⇒ DONE；`status_str == "error"` 或完成但不成 ⇒ FAILED |
| `wait` 等待上限 | 默认 6 小时（`DEFAULT_POLL_TIMEOUT_SECONDS`）；死线到点才抛 |
| `wait` 单次轮询失败 | 记警告后继续轮询，不中止这次等待 |
| history 无记录 | 先查 `GET /queue`；两处都没有 ⇒ **任务已不在**（不是继续等） |
| 端点路径 | **裸路径**（不加 `/api`） |
| 端口 | 默认 **6006**（云端实际监听端口）；基址 env 名 `COMFYUI_BASE_URL` |
| 产物键 | `images/videos/gifs/audio/files`；次序跟着服务端返回体的键序 |
| `OutputFile` | `filename/subfolder/type`，外加落点 digest 用的 `node_id` / `category` |

## 本模块**不做**什么

不做格式转换（运行链路只认提交格式）、不做参数注入、不做尺寸校验、
不做 WebSocket（一律轮询）、不做队列**编排**（不排程/不取消；`GET /queue` 只读一发，
用来判"任务还在不在"，见 `wait`）。

## 一个真网络请求都不发（测试时）

`http` 是注入点；测试一律塞 `httpx.MockTransport`，**不监听任何真端口**。
"""

from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

import httpx

from engines.proxy_policy import build_proxy_mounts, resolve_proxy_settings, resolve_tls_verify

logger = logging.getLogger(__name__)


# ── 路径前缀 ────────────────────────────────────────────────────────────
#
# ★ 这一个常量就是全部的前缀面，将来对不上**只改这里**。
#
# 两条路的口径不同，别揉成一句：
#   1. 有的部署（前端配套服务）走 **`/api` 前缀**：请求封装统一加 `/api`，
#      实际 URL 是 `POST <api_base>/api/prompt`；
#   2. 本模块所在的这条生成管道走**裸路径**：5 条端点一个 `/api` 都没有：
#      `POST /prompt`、`GET /history/<id>`、`GET /queue`、`GET /view`、`POST /upload/image`。
#      5 条全部实现：`GET /queue` 只作**只读**判活用（history 无记录时判"任务还在不在"）
#      ——不排程、不取消，队列管理不归本模块。
#
# ★ 默认取**裸路径**：与本管道已经跑通的那条线一致。
#
# ⚠ **两种前缀在服务端是否等价：未核** —— 手上没有 ComfyUI 服务端源码，
# `/api/prompt` 与 `/prompt` 是不是同一回事没有核实过。
# **把它做成单点常量，正是为了这个不确定性**：真到对不上的那天，
# 把这里改成 `"/api"`，全模块跟着走，别处一行不用动。
API_PREFIX: Final = ""

# ── 基址 ────────────────────────────────────────────────────────────────

# 6006 是**云端实际监听端口**（启动脚本 `--port 6006`），不是 ComfyUI 默认的 8188
# ——照 8188 写会连不上。
DEFAULT_BASE_URL: Final = "http://127.0.0.1:6006"
BASE_URL_ENV_VAR: Final = "COMFYUI_BASE_URL"

# ── 端点 ────────────────────────────────────────────────────────────────
#
# 端点名与形状照 ComfyUI 的机器接口名录。

ENDPOINT_PROMPT: Final = "/prompt"
ENDPOINT_HISTORY: Final = "/history"
# ★ 只读一发，判"任务是否还在 ComfyUI 的跑/排队表里"。
ENDPOINT_QUEUE: Final = "/queue"
ENDPOINT_VIEW: Final = "/view"
ENDPOINT_UPLOAD_IMAGE: Final = "/upload/image"
ENDPOINT_INTERRUPT: Final = "/interrupt"

# ── 请求体字段名（`/prompt` 请求体的形状）────────────────────────────────
FIELD_CLIENT_ID: Final = "client_id"
FIELD_PROMPT: Final = "prompt"
FIELD_EXTRA_DATA: Final = "extra_data"
FIELD_PROMPT_ID: Final = "prompt_id"

# `extra_data.comfy_usage_source = "comfyui-frontend"`：标明调用来自前端形态。
#
# ★ 本模块**不带** `extra_pnginfo.workflow`：那一格装的是**界面格式**，
# 而本管道只存提交格式——没有的东西不许编一份塞进去。
FIELD_COMFY_USAGE_SOURCE: Final = "comfy_usage_source"
COMFY_USAGE_SOURCE_FRONTEND: Final = "comfyui-frontend"

# 非 200 响应体的两个键：`error`（整体判词）与 `node_errors`（按节点拆的明细）。
FIELD_ERROR: Final = "error"
FIELD_ERROR_TYPE: Final = "type"
FIELD_ERROR_MESSAGE: Final = "message"
FIELD_NODE_ERRORS: Final = "node_errors"

# ── history 响应体字段名 ────────────────────────────────────────────────
#
# 形状：`{<prompt_id>: {status: {completed, status_str, messages}, outputs}}`


FIELD_STATUS: Final = "status"
FIELD_COMPLETED: Final = "completed"
FIELD_STATUS_STR: Final = "status_str"
FIELD_MESSAGES: Final = "messages"
FIELD_OUTPUTS: Final = "outputs"

# `status_str` 的两个判定值
STATUS_STR_SUCCESS: Final = "success"
STATUS_STR_ERROR: Final = "error"

# ── queue 响应体字段名（形状：`{queue_running, queue_pending}`）──────────────
#
# 两个数组里的每一项是数组，**第二格**才是 `prompt_id`（ComfyUI `/queue` 的原生形状）。
# 本模块按结构读、不靠字符串包含——避免 `p-1` 命中 `p-10` 这种前缀误判。
FIELD_QUEUE_RUNNING: Final = "queue_running"
FIELD_QUEUE_PENDING: Final = "queue_pending"

# 判活的两个阈值（成对出现，别单独调其中一个）：
#   - `QUEUE_PROBE_AFTER_MISSING_POLLS`：连续几次"history 里没这个 id"之后才开始查
#     `/queue`。Why 不第一拍就查：正常任务前几次轮询本来就查不到（history 是完成账本），
#     第一拍就多打一发是平白翻倍请求；给 3 拍（默认 5s 间隔≈15s）的宽限。
#   - `QUEUE_GONE_CONFIRM_POLLS`：连续几次"队列里也没有"才判丢失。Why 不是一次：
#     一次查不到可能是 ComfyUI 忙/刚出队尚未写 history 的窗口；连续两次（≈10s）
#     已经把这种窗口排除掉。两数相加＝最多 4~5 次轮询就收手（判活口径：3～5 次）。
QUEUE_PROBE_AFTER_MISSING_POLLS: Final = 3
QUEUE_GONE_CONFIRM_POLLS: Final = 2

# `status.messages` 里那条错误事件的名字
EVENT_EXECUTION_ERROR: Final = "execution_error"
# 错误正文那一格：`execution_error` 事件数据里的 `exception_message`
FIELD_EXCEPTION_MESSAGE: Final = "exception_message"

# 兜底文案：服务端判了失败，却既没给 `execution_error` 也没给 `status_str`。
# Why 宁可用一句写死的话也不回 `None`：`FAILED` + `error=None` 到上层会变成
# 一行"失败了，原因：None"——那正是"静默失败"的形状。
UNKNOWN_FAILURE_TEXT: Final = "服务端判了失败，但 status.messages 与 status_str 里都没有可读的错因"

# ── 产物 ────────────────────────────────────────────────────────────────
#
# ★ 顺序是**定的**，不是"随便排"：展平顺序 = 先节点 id 字符串序、再**服务端返回体的
# 键序**、最后数组内序。
#
# 两级要分开看：
#   - **节点 id 字符串序**与**数组内序**：按节点 id 的字符串序展平，同一节点内按数组序；
#   - **中间那级「类别序」**：遍历 `outputs[node_id]` 这个映射的**键序**（即服务端
#     JSON 的键序）；下面那个元组只做成员过滤（`.includes(group)` 式），是**成员白名单**，
#     不是排序表。
#
# ⚠ 记录一处**键集差异**（只记录，不裁谁对）：WebSocket 的 `executed` 消息里产物键是
# `images/audio/video/animated/text…`，而 history 的 `outputs` 是
# `images/videos/gifs/audio/files`——两处键集不同，本模块照 **history 那份**实现
# （运行链路一律轮询，不走 WS）。
#
# ★ 元组的**书写顺序不承重**（次序由返回体键序定）：这里按可读性书写，
# 不做排序依据。
# `images` 是图片产物的组名。★ 它也是 SaveVideo 一族的落点：那些节点把**视频文件**
# 塞在 `images` 下，另给一个与它逐项对齐的 `animated` 标志（见 `_animated_flags`）。
FIELD_IMAGES: Final = "images"
# `animated` **不是第六类产物**，是标志：值为 `true` 的那一格 `images` 其实是视频。
# 它不进 `OUTPUT_MEDIA_KEYS`（白名单只收"有文件的组"），也不产生 `OutputFile`。
FIELD_ANIMATED: Final = "animated"

# `animated: true` 的 `images` 条目归到**视频组**的组名。用 `videos`（视频组里
# 更一般的一格；本地轨的 `COMFYUI_VIDEO_CATEGORIES` 收 `videos` / `gifs` 两组）。
OUTPUT_ANIMATED_CATEGORY: Final = "videos"

OUTPUT_MEDIA_KEYS: Final = (FIELD_IMAGES, "videos", "gifs", "audio", "files")
OUTPUT_FILE_FIELDS: Final = ("filename", "subfolder", "type")

# ── 取货查询参数（`GET /view?filename=&type=&subfolder=`）───────────────

FIELD_FILENAME: Final = "filename"
FIELD_SUBFOLDER: Final = "subfolder"
FIELD_TYPE: Final = "type"

# ── 上传 ────────────────────────────────────────────────────────────────

# multipart 的字段名
FIELD_IMAGE: Final = "image"
# `overwrite` 取字符串 `"true"` —— ★ **本模块自定**：
#   服务端只按 multipart 的文本字段读它，字面值写成 `"true"` 即可；
#   与 `type=input`、可选 `subfolder` 并列发。
#
# ⚠ 另记一条核对：**布尔与字符串在线上没有差别**—— httpx 把 `True` 编码成同一个
#   `b"true"`。这里给字符串，只是与本管道其余字段的字面写法保持一致，不是为了绕开什么。
FIELD_OVERWRITE: Final = "overwrite"
VALUE_OVERWRITE_TRUE: Final = "true"

# ★ 回执里的那个名字键叫 `name`，**不是** `filename`——两处是不同的键，别混：
# `/view` 的查询参数是 `filename`，而 `/upload/image` 的回执是 `{name, subfolder, type}`。
FIELD_NAME: Final = "name"

# 认不出扩展名时的兜底 MIME。
#
# ⚠ **这一格是推断，未核对** —— 把话说准：
#   - **核对到的是**：上传请求**不带 MIME** 时，会**以** `application/octet-stream`
#     发出 ⇒ 云端回 400；
#   - 「**显式写上** `application/octet-stream` 会不会同样被回 400」——
#     **没有验过**。上面那条是"没带 type 的默认落点恰好是这个字符串"，
#     不等于"显式写这个字符串也会被拒"。这里按它推断，**标记在此，别当已验事实用**。
#
# Why 明知可能不好还这么兜：不兜的话"认不出扩展名"就等于**不给 MIME**，
# 而那一半是**核对过**的 400。带一个可能坏的，优于什么都不带。
#
# 所以走这条兜底时会**打警告**，不静默。等真有云端可连时该核对一次。
FALLBACK_CONTENT_TYPE: Final = "application/octet-stream"

# ── 其它 ────────────────────────────────────────────────────────────────

# 抛错时随附的响应正文片段长度上限——够定位问题，又不至于把整个响应体塞进日志
ERROR_BODY_SNIPPET_MAX_BYTES: Final = 200

# 自建 httpx 客户端的超时（秒）。
# Why 不直接用 httpx 默认的 5s：取货要下的是**成片**（几十 MB 过 SSH 隧道），
# 5s 读超时会稳定地误杀大文件。这一格是**按取货场景**选的。
DEFAULT_HTTP_TIMEOUT_SECONDS: Final = 60.0

# 等出活的**上限**（秒）：6 小时（任务年龄到 6 小时才判"等不到了"）。
# 本模块的死线量的是**这一次等待**（见 `wait`），数值取 6 小时；
# 产线建客户端是**无参**调用（`server/app.py` 的 `ComfyUIClient()`）
# ⇒ 改这一格就是改产线值（1 小时会让长活必然落进超时那一格）。
DEFAULT_POLL_TIMEOUT_SECONDS: Final = 21600.0

# 进程内稳定的 client_id：`client_id` 不给时用它（模块级生成一次）。
_PROCESS_CLIENT_ID: Final = str(uuid.uuid4())


class GenerationState(StrEnum):
    """一次生成的三种状态。"""

    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class OutputFile:
    """一个产物引用——`/view` 的三个查询参数 ＋ 落点 digest 用的另两格。

    `node_id` / `category` 这两格不是给 `/view` 用的，是**落点 digest 用的**：
    落点 key 由五格按空字符连接而成
    `[prompt_id, node_id, category, subfolder ?? "", filename]`——少了后两格，
    同一个 prompt 下"两个节点各出一份同名文件"会算出同一个 digest
    （只能靠"落点撞车"报失败兜着）。

    ★ `category` 是**界面组名**（`images` / `gifs` / `videos` / `audio`，即 outputs 里那一层的键），
    **不是** `outputKind` 映射出来的 `image|video|audio|file`（那是给资产类型用的另一格）
    ——两格混了 digest 就会算错。
    """

    filename: str
    subfolder: str
    type: str  # "output" | "temp" | "input"
    node_id: str
    category: str


@dataclass(frozen=True)
class UploadedFile:
    """上传回执——服务端说存成什么就叫什么（可能与送出的名字不同）。"""

    name: str
    subfolder: str
    type: str


@dataclass(frozen=True)
class SubmitResult:
    """一次发活的结局。

    ★ `node_errors` 的契约是「**原样**带出，不许吞、不许改写」：
    字段值就是服务端那句话对应的那个对象本身，一个键不加、一个键不减。
    """

    ok: bool
    prompt_id: str | None
    error: str | None
    node_errors: dict | None; status_code: int | None = None


@dataclass(frozen=True)
class PollResult:
    """一次问进度的结局。

    ★ `outputs` **不保证只在 `DONE` 时非空**：`RUNNING` / `FAILED` 时同样可能带回
    产物（`poll` 在任何状态都展平 `outputs`）。**调用方别假定「`DONE` 才有货」**
    ——写成 `if state is DONE: 取货` 会漏掉先落盘的那部分。
    """

    state: GenerationState
    outputs: tuple[OutputFile, ...]
    error: str | None
    # ★ 这一次 `/history` 里**有没有**该 prompt 的条目。
    # `RUNNING` 有两种完全不同的处境：①有条目但没完成（任务确实在跑）；
    # ②根本没有条目（还没轮到 / 被外部杀了 / 服务重启丢了账）。`wait` 只对②去查
    # `/queue` 判活；①不必多打一发。默认 `True`，已有构造点的语义不变。
    history_present: bool = True


class ComfyUIClientError(Exception):
    """本模块一切「自己判定的失败」的基类——调用方 catch 这一个就够。"""


class ComfyUIHTTPError(ComfyUIClientError):
    """服务端回了非 2xx。

    带状态码与**响应正文片段**：判 "连错了端口"（回 HTML）还是 "服务端真的报错"
    （回 JSON）靠的就是这两样。
    """

    def __init__(self, context: str, status_code: int, body_snippet: str) -> None:
        super().__init__(f"{context}：HTTP {status_code}，响应正文片段：{body_snippet}")
        self.status_code = status_code
        self.body_snippet = body_snippet


class ComfyUIFilenameError(ComfyUIClientError, ValueError):
    """上传文件名不合规（非 ASCII 到云端变乱码）。

    同时是 `ValueError`：这确实是"值不对"，调用方按哪种语义 catch 都拦得住。
    """


class ComfyUITimeoutError(ComfyUIClientError):
    """等出活等过了 `poll_timeout_seconds`。"""


class ComfyUITaskGoneError(ComfyUIClientError):
    """任务**已不在**：`/history` 没有它，`/queue` 里也没有。

    典型现场：ComfyUI 侧被手动杀掉进程 / ComfyUI 重启丢了队列与 history。
    与 `ComfyUITimeoutError` 分开：超时是"还在但等太久了"，这一格是"它已经不在了"
    ——上层要落**终态失败**并清账，不能留在 `cloud_pending` 里被反复恢复。
    """


class ComfyUIClient:
    """跟一台 ComfyUI 说话（发活 / 问进度 / 取货 / 传图 / 叫停）。

    `http` 是注入点：测试塞 `httpx.MockTransport`，**不监听真端口**。

    ★ **两处公开契约之外的行为**（都记在这里，免得被当成契约的一部分）：

    1. `aclose()`：httpx 的 `AsyncClient` 持有连接池、不关会漏；而公开契约里没有
       任何释放入口。只关**自建**的那一个，注入进来的归调用方（见 `aclose`）；
    2. `__init__` 里对两个时间参数多了一层**参数域校验**（负间隔 / 非正超时直接
       `ValueError`）——公开契约只给了默认值，没说非法值怎么办（见 `__init__` 注释）。
    """

    def __init__(
        self,
        base_url: str | None = None,
        client_id: str | None = None,
        poll_interval_seconds: float = 5.0,
        poll_timeout_seconds: float = DEFAULT_POLL_TIMEOUT_SECONDS,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        # 防御性：负间隔等于 `asyncio.sleep(0)` 的忙等轰炸，零/负超时等于永远等不到，
        # 两个都是配置事故——在这里拦比在轮询循环里表现成"卡住"好。
        #
        # ★ 两处都照本模块惯例**先记日志再抛**：配置事故的现场就在
        # 这一层，没日志时它只以"某个不相干的调用点炸了"的形式出现，看不出是配置写错。
        if poll_interval_seconds < 0:
            message = f"poll_interval_seconds 不能为负：{poll_interval_seconds!r}"
            logger.error(message)
            raise ValueError(message)
        if poll_timeout_seconds <= 0:
            message = f"poll_timeout_seconds 必须为正：{poll_timeout_seconds!r}"
            logger.error(message)
            raise ValueError(message)

        # ★ 运行时管家接线：显式参数照旧最优先；没传参数时**每次请求**
        # 重解析 env（见 `_url`），因为本客户端是 app 建时就缓存的单例，而托管实例
        # 是在启动之后才把 `COMFYUI_BASE_URL` 指向 18188 的。
        self._explicit_base_url = base_url
        self._follows_env = base_url is None or not base_url or base_url.isspace()
        self.base_url = _resolve_base_url(base_url)
        # ★ 只挡 `None`：显式传进来的 `""` **原样放行**——`client_id` 允许空串
        # （例如首帧 status 未到时调用方手上只有 `""`），本模块不替服务端判定它非法。
        self.client_id = client_id if client_id is not None else _PROCESS_CLIENT_ID
        self._poll_interval_seconds = poll_interval_seconds
        self._poll_timeout_seconds = poll_timeout_seconds
        # Who 造的谁关：自建的才由本模块释放（`aclose`）
        self._owns_http = http is None
        # ★ **惰性建**：注入的照收，自建的**留到第一次真发请求时**才造（见 `_client`）。
        # Why：`httpx.AsyncClient(verify=True)` 构造时要建一次 SSL 上下文（核对中位
        # ≈0.8s），而建这个客户端的人往往是"建 app 时顺手造一个"
        # （`server/app.py` 的 `_build_group_executor`，本仓 142 处 `create_app`
        # 调用点）——那些路径一次请求都不发，白付那一下。
        self._http = http

    # ── 发活 ────────────────────────────────────────────────────────────

    async def submit(self, workflow_api: dict[str, Any]) -> SubmitResult:
        """`POST {base}/prompt`——把**提交格式**的工作流塞进队列。

        `workflow_api` 原样进 `prompt` 字段（本模块不做格式转换、不做参数注入）。
        """
        request_body = {
            FIELD_CLIENT_ID: self.client_id,
            FIELD_PROMPT: workflow_api,
            FIELD_EXTRA_DATA: {FIELD_COMFY_USAGE_SOURCE: COMFY_USAGE_SOURCE_FRONTEND},
        }
        response = await self._client().post(self._url(ENDPOINT_PROMPT), json=request_body)
        payload = _read_json_object(response)
        node_errors = _node_errors_of(payload)

        if not response.is_success:
            # 服务端的判词才是真判词：`error.message` 优先，取不到才退回状态码 + 正文片段
            error = _error_text_of(payload, response)
            logger.error(
                "%s：HTTP %s，error=%s，node_errors=%s",
                "发活状态未知" if response.status_code == HTTP_STATUS_REQUEST_TIMEOUT or response.status_code >= HTTP_STATUS_SERVER_ERROR_MIN else "发活被拒", response.status_code,
                error,
                "有" if node_errors else "无",
            )
            return SubmitResult(ok=False, prompt_id=None, error=error, node_errors=node_errors, status_code=response.status_code)

        prompt_id = payload.get(FIELD_PROMPT_ID) if payload is not None else None
        if not isinstance(prompt_id, str) or not prompt_id:
            # 2xx 不等于收下了：没有 prompt_id 就是没进队列（按提交被拒处理）。
            logger.error("发活：服务端回了 2xx 但没给 prompt_id，按被拒处理")
            return SubmitResult(
                ok=False,
                prompt_id=None,
                error="服务端回了 2xx 但没给 prompt_id（等价于提交被拒）",
                node_errors=node_errors, status_code=response.status_code,
            )

        if node_errors:
            # 「成功提交但带 node_errors」时仍算入队成功（prompt_id 分支照走），
            # 客户端要把它读出来标错。所以本层**也读**，不许丢。
            #
            # ⚠ 这里断言的是**客户端侧的处置**，**不是**"服务端确实会这样回"：
            # 服务端什么时候会这样返回没有核实过，别把这条读成已证实的服务端事实。
            logger.warning("发活入队成功（prompt_id=%s）但服务端带回了 node_errors", prompt_id)
        return SubmitResult(ok=True, prompt_id=prompt_id, error=None, node_errors=node_errors)

    # ── 问进度 ──────────────────────────────────────────────────────────

    async def poll(self, prompt_id: str) -> PollResult:
        """`GET {base}/history/{prompt_id}`——判三态并展平产物。

        ★ **为什么这么判三态**：

        1. 该 id **不在**返回体里 → `RUNNING`。history 是"跑完的账本"，
           没记上就是还没轮到 / 还在跑；
        2. 在，且 `status.completed` 为真**且** `status_str == "success"` → `DONE`
           ——两个条件**都要**（`completed` 只说"这轮结束了"，不说"成了"）；
        3. `status_str == "error"`，或 `completed` 为真但 `status_str` 不是 success
           → `FAILED`。第 2、3 条合起来就是「完成 ≠ 成功」。

        ★ `outputs` **在任何状态都会展平返回** —— `RUNNING` / `FAILED` 时它同样
        可能是**非空**的。**调用方别假定「`DONE` 才有货」**：写成
        `if state is DONE: 才去 download` 会漏掉已经落了盘的那部分产物。
        """
        response = await self._client().get(self._url(f"{ENDPOINT_HISTORY}/{prompt_id}"))
        if not response.is_success:
            raise _http_error(response, f"问进度失败（prompt_id={prompt_id}）")

        payload = _read_json_object(response) or {}
        entry = payload.get(prompt_id)
        if not isinstance(entry, Mapping):
            # ★ 条目**不存在**与"有条目但没完成"是两种处境（见 `PollResult`）。
            return PollResult(
                state=GenerationState.RUNNING,
                outputs=(),
                error=None,
                history_present=False,
            )

        state, error = _classify_entry(entry, prompt_id=prompt_id)
        return PollResult(state=state, outputs=_flatten_outputs(entry), error=error)

    async def queue_contains(self, prompt_id: str) -> bool:
        """`GET {base}/queue`——这个 id 还在跑/排队吗（判活口）。

        只看 `queue_running` 与 `queue_pending` 两个数组里的第二格（`prompt_id`）。
        形状不认识（两个键都没有）⇒ **抛错**，由 `wait` 走宽网（"判不了"≠"已丢失"）；
        非 2xx 同样抛 `ComfyUIHTTPError`（不静默）。
        """
        response = await self._client().get(self._url(ENDPOINT_QUEUE))
        if not response.is_success:
            raise _http_error(response, f"查队列失败（prompt_id={prompt_id}）")
        payload = _read_json_object(response)
        if payload is None:
            raise ComfyUIClientError(
                f"查队列失败：响应不是 JSON 对象（prompt_id={prompt_id}）"
            )
        return _queue_contains_prompt(payload, prompt_id)

    async def wait(self, prompt_id: str) -> PollResult:
        """轮询到 `DONE` / `FAILED` / **任务已不在** 为止；等过 `poll_timeout_seconds` 就抛。

        ★ 死线判在**每次 poll 之后、下次 sleep 之前**：保证"最长等 N 秒"这句话
        不被一次 sleep 越过去。代价是实际等待可能比 N 多出「一个轮询间隔 + 一次
        请求」——这是有界的，且方向是"多等一点"而不是"提前放弃"。

        ★ **单次问进度失败不中止这次等待**——**宽网兜住**（catch 一切、记一条
        warning 接着问）：本地 ComfyUI 抖一下 / 回一次 5xx / 抛个程序错误 ＝"这一次问不到"，
        不是"这活没了"；只有**到达死线**才抛。★ 唯一的例外：`Exception` 之外的
        `BaseException`（`KeyboardInterrupt` / `SystemExit` / asyncio 的 `CancelledError`）
        照旧穿出去——JS 的 `catch` 没有"带内取消"这个形态，吞了它这个协程就不可取消。

        ★ **查不到就收手**。`/history` 里没有条目时，连续
        `QUEUE_PROBE_AFTER_MISSING_POLLS` 拍之后开始查 `/queue`；连续
        `QUEUE_GONE_CONFIRM_POLLS` 次两边都没有 ⇒ 抛 `ComfyUITaskGoneError`。
        「两边都没有＝已丢失」：`/history` 是完成账本，`/queue` 是跑/排队表，
        两处都不记就是任务已经不在了。**`/queue` 自己查失败不算丢失**（保守侧
        继续等，与单次轮询失败同一条宽网）。不查队列时，任务被外部杀掉后
        `/history` 恒空，只能一路问到 6 小时（核对曾 39 分钟 412 次仍未停）。
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._poll_timeout_seconds
        poll_count = 0
        failed_polls = 0
        # 两个连续计数：任何一次"查到活证据"或"查不到本身失败"都会清零
        # （要的是**连续**查不到，不是累计）。
        missing_history_polls = 0
        queue_gone_polls = 0
        while True:
            try:
                result = await self.poll(prompt_id)
            except Exception as exc:
                # 禁止静默失败：失败这一次也要留痕，
                # 否则"问不到"与"忘了问"在日志里完全一致。
                failed_polls += 1
                poll_count += 1
                missing_history_polls = 0
                queue_gone_polls = 0
                logger.warning(
                    "问进度失败（prompt_id=%s，第 %d 次）：%s——单次失败不中止这次等待，"
                    "继续轮询",
                    prompt_id,
                    poll_count,
                    exc,
                )
            else:
                poll_count += 1
                if result.state is not GenerationState.RUNNING:
                    return result
                if result.history_present:
                    # 有条目（哪怕还没完成）＝任务确实在，不必多打 `/queue`。
                    missing_history_polls = 0
                    queue_gone_polls = 0
                else:
                    missing_history_polls += 1
                    if missing_history_polls >= QUEUE_PROBE_AFTER_MISSING_POLLS:
                        try:
                            still_queued = await self.queue_contains(prompt_id)
                        except Exception as exc:
                            # 查队列自己失败＝判不了，**不当作丢失**（保守侧继续等）。
                            queue_gone_polls = 0
                            logger.warning(
                                "查队列失败（prompt_id=%s，第 %d 次）：%s——"
                                "本轮不判丢失，继续轮询（与单次问进度失败同一处置）",
                                prompt_id,
                                poll_count,
                                exc,
                            )
                        else:
                            if still_queued:
                                queue_gone_polls = 0
                            else:
                                queue_gone_polls += 1
                                if queue_gone_polls >= QUEUE_GONE_CONFIRM_POLLS:
                                    message = (
                                        f"任务已不在：prompt_id={prompt_id}，"
                                        f"连续 {queue_gone_polls} 次在 /history 与 /queue "
                                        f"都查不到（已轮询 {poll_count} 次）——"
                                        "可能被外部终止或 ComfyUI 重启，停止等待"
                                    )
                                    logger.error(message)
                                    raise ComfyUITaskGoneError(message)
            if loop.time() >= deadline:
                detail = f"，其中 {failed_polls} 次问不到" if failed_polls else ""
                message = (
                    f"等待出活超时：prompt_id={prompt_id}，"
                    f"已等 {self._poll_timeout_seconds}s、轮询 {poll_count} 次"
                    f"{detail}仍未结束"
                )
                logger.error(message)
                raise ComfyUITimeoutError(message)
            await asyncio.sleep(self._poll_interval_seconds)

    # ── 取货 ────────────────────────────────────────────────────────────

    async def download(self, file: OutputFile) -> bytes:
        """`GET {base}/view?filename=&subfolder=&type=`——取回产物**二进制**。"""
        params = {
            FIELD_FILENAME: file.filename,
            FIELD_SUBFOLDER: file.subfolder,
            FIELD_TYPE: file.type,
        }
        response = await self._client().get(self._url(ENDPOINT_VIEW), params=params)
        if not response.is_success:
            raise _http_error(response, f"取货失败（filename={file.filename}）")
        return response.content

    # ── 传图 ────────────────────────────────────────────────────────────

    async def upload_image(self, path: Path, *, filename: str | None = None) -> UploadedFile:
        """`POST {base}/upload/image`——multipart 传一张图/素材。

        ★ 两条核对到的坑都咬在这里：

        - **必带 MIME**：不带云端直接回 400 ⇒ 这里永远给出一个 `content_type`；
        - **文件名必须 ASCII**：非 ASCII 经 multipart 到云端会变乱码
          （核对 `黑金高级` → `�ڽ�߼�`）⇒ **拒绝并抛错**，不静默改名、不编码糊弄。
        """
        effective_name = filename if filename is not None else path.name
        _require_ascii_filename(effective_name)

        # Why 丢线程读盘：这是个 async 方法，直接 read_bytes 会把事件循环钉在
        # 磁盘 IO 上（成片素材几十 MB）；`to_thread` 是标准库给的那把梯子。
        content = await asyncio.to_thread(path.read_bytes)
        content_type = _guess_content_type(effective_name)

        response = await self._client().post(
            self._url(ENDPOINT_UPLOAD_IMAGE),
            files={FIELD_IMAGE: (effective_name, content, content_type)},
            data={FIELD_OVERWRITE: VALUE_OVERWRITE_TRUE},
        )
        if not response.is_success:
            raise _http_error(response, f"传图失败（filename={effective_name}）")

        payload = _read_json_object(response)
        if payload is None:
            raise ComfyUIClientError(f"传图回执不是 JSON 对象：filename={effective_name}")
        receipt = _uploaded_file_of(payload)
        if receipt is None:
            raise ComfyUIClientError(
                f"传图回执缺字段（要 name/subfolder/type）：filename={effective_name}，回执={payload!r}"
            )
        return receipt

    # ── 叫停 ────────────────────────────────────────────────────────────

    async def interrupt(self, prompt_id: str | None = None) -> None:
        """`POST {base}/interrupt`。

        ★ 有无 id 是**两种请求**：
        有 id 时 body `{"prompt_id": id}`；**没有 id 时干脆不带 body**
        ——不带＝清空队列，这两格在线上不是一回事，别"统一"成 `{"prompt_id": null}`。
        """
        url = self._url(ENDPOINT_INTERRUPT)
        if prompt_id is None:
            response = await self._client().post(url)
        else:
            response = await self._client().post(url, json={FIELD_PROMPT_ID: prompt_id})
        if not response.is_success:
            raise _http_error(response, f"叫停失败（prompt_id={prompt_id}）")

    # ── 生命周期 ────────────────────────────────────────────────────────

    async def aclose(self) -> None:
        """关掉**自建**的 httpx 客户端。

        ★ 注入进来的 `http` **一个指头都不碰**——那是调用方的对象，
        在这里替它关掉是个灾难性的副作用。幂等（httpx 自己扛得住重复关）。

        ★ 惰性建之后多一格：**一次请求都还没发过**时没有东西可关，直接过
        （不是"关了个空对象"，是真的什么都没造过）。
        """
        if not self._owns_http:
            return
        if self._http is None:
            return
        await self._http.aclose()

    # ── 内部 ────────────────────────────────────────────────────────────

    def _client(self) -> httpx.AsyncClient:
        """自建的 httpx 客户端：**第一次真发请求时**才造，造过就记住。

        Why 不做成属性初始化那一步：造的代价是**一次 SSL 上下文**（`verify=True`，
        核对 ≈0.8s），而大多数构造点（建 app）一次请求都不发。

        ★ 并发安全够用：这里没有 `await`——单线程事件循环里"判空 + 建"之间不会被打断，
        两个协程同时进来也只会建一份。真跨线程用（本仓没有）才需要锁。

        ★ 出网代理走 `engines/proxy_policy` 的口径：**只从环境变量取**
        ＋ **回环一律豁免**。Why 不用 httpx 那个 `trust_env`：它取环境代理走的是
        `urllib.request.getproxies()`，在 Windows 上是
        `getproxies_environment() or getproxies_registry()`——**env 里没有就翻注册表**，
        而且**不豁免回环**。演练核对：打向 `127.0.0.1:1`（关着的端口）那一发被送进
        注册表里那个代理（本机 `127.0.0.1:10808`）→ 代理回 502 → 引擎把"根本没连上"
        读成了"营业性拒绝"。`trust_env=False` 关掉的另一件
        （`SSL_CERT_FILE`／`SSL_CERT_DIR`）由 `resolve_tls_verify()` 原样补回。
        """
        if self._http is None:
            verify = resolve_tls_verify()
            mounts = build_proxy_mounts(resolve_proxy_settings(), verify=verify)
            self._http = httpx.AsyncClient(
                timeout=DEFAULT_HTTP_TIMEOUT_SECONDS,
                trust_env=False,
                verify=verify,
                mounts=mounts,
            )
            logger.debug("自建 httpx 客户端（惰性，第一次真发请求时建）")
        return self._http

    def _url(self, endpoint: str) -> str:
        """`base_url` + `API_PREFIX` + 端点——前缀只在这一个地方拼。

        ★ 没传显式 `base_url` 的客户端在每次拼之前**重解析一次 env**。Why：本客户端
        是 app 启动时缓存的单例（`server/app.py` 的 `_build_group_executor`），
        而运行时管家是在 ComfyUI 启动成功后才把 `COMFYUI_BASE_URL` 指向 18188
        （`comfyui_backend/manager.py`）——构造时解析一次会让缓存实例永远停在 6006。
        显式传了 `base_url` 参数的客户端不受 env 变化影响（参数最优先，外接用法不变）。
        """
        if self._follows_env:
            self.base_url = _resolve_base_url(None)
        return f"{self.base_url}{API_PREFIX}{endpoint}"


# ── 纯函数（可在测试里单独钉）────────────────────────────────────────────


def _resolve_base_url(explicit: str | None) -> str:
    """基址三级兜底：参数 → env `COMFYUI_BASE_URL` → `DEFAULT_BASE_URL`。

    ★ 空串 / 纯空白**按"没配"处理**，继续往下找——它几乎总是"配置项存在但没填"
    的产物；当成"配成了空地址"会拼出相对 URL，然后炸在一个跟配置毫无关系的地方。
    这一格**打警告**，不静默。

    末尾斜杠一并剪掉（`http://host:6006/` 拼端点会出 `//prompt`）。

    ⚠ **这里没用 `str.strip()`**：本仓有一条扫全 `src/` 的机械闸禁止无参
    `.strip()`（`tests/canvas/test_bare_strip_call_sites.py`），因为 `str.strip()` 与
    JS `String.trim()` 的空白集**双向不同**。

    ★ 把那道闸的口径说准：闸**自己留了白名单**，专门给"不模拟特定空白集语义的 trim"用
    （条件是注释里写清它不套任何外部空白集）。这里要剥的是**本模块自己的配置**，
    本来够格走豁免——**选更省事的写法**（判"空 / 纯空白"就够了），
    不是"按闸的口径不许用那个函数"。

    代价照实记（核对，MockTransport，零真网）：
      - **前导**空白（`" http://host:6006"`）→ 发请求时炸
        `ValueError: unknown url type: '/%20http…'`——炸是炸了，**但文案看不出
        是空格的事**，排查要绕一圈；
      - **尾随**空白（`"http://host:6006 "`）→ httpx **静默规范化吃掉**，
        请求照常发到 `http://host:6006/prompt`，行为一点不变。
    ⇒ 所以"响亮且不静默"这句**只对前导空白成立**，尾随那一侧是静默通过的。
    """
    candidates = (
        (explicit, "参数 base_url"),
        (os.environ.get(BASE_URL_ENV_VAR), f"环境变量 {BASE_URL_ENV_VAR}"),
    )
    for value, origin in candidates:
        if value is None:
            continue
        if not value or value.isspace():
            logger.warning("%s 是空串/纯空白，按「没配」处理，继续往下找", origin)
            continue
        return value.rstrip("/")
    return DEFAULT_BASE_URL


def _queue_contains_prompt(payload: Mapping[str, Any], prompt_id: str) -> bool:
    """`GET /queue` 的回体里找 `prompt_id`。

    形状：`{queue_running: [...], queue_pending: [...]}`，每一项是数组，**第二格**
    是 `prompt_id`（ComfyUI 原生形状）。

    ★ **形状不认识 ⇒ 抛错（判不了）**——不许回 `False`：调用方会把 `False` 当"任务
    已不在"落终态，而这里只是"看不懂服务端回了什么"。判"不认识"的三种：
    ①两个键都不在；②任一键存在但不是数组（局部坏形状也算——`queue_running` 是数组、
    `queue_pending` 是字符串时，后者里有没有这个 id **根本不知道**，跳过它再回 `False`
    就是拿"没看懂"冒充"没有"）；③回体不是对象（由调用方挡）。
    两格都是**合法空数组** ⇒ `False`（服务端明确说队列里没有）。
    """
    running = payload.get(FIELD_QUEUE_RUNNING)
    pending = payload.get(FIELD_QUEUE_PENDING)
    for key, group in (
        (FIELD_QUEUE_RUNNING, running),
        (FIELD_QUEUE_PENDING, pending),
    ):
        if not isinstance(group, Sequence) or isinstance(group, (str, bytes)):
            raise ComfyUIClientError(
                f"查队列失败：{key} 不是数组（形状不认识，拿到 {type(group).__name__}）"
            )
    for group in (running, pending):
        for item in group:
            if isinstance(item, Mapping):
                # 兼容"对象形状"（非 ComfyUI 原生，但防御性收下）。
                if item.get(FIELD_PROMPT_ID) == prompt_id:
                    return True
                continue
            if not isinstance(item, Sequence) or isinstance(item, (str, bytes)):
                continue
            # 原生形状的第二格才是 prompt_id；按结构读，避免 `p-1` 命中 `p-10`。
            if len(item) >= 2 and item[1] == prompt_id:
                return True
    return False


def _classify_entry(
    entry: Mapping[str, Any], *, prompt_id: str
) -> tuple[GenerationState, str | None]:
    """history 条目 → `(状态, 错误正文)`。三态的判据见 `ComfyUIClient.poll`。"""
    status = entry.get(FIELD_STATUS)
    if not isinstance(status, Mapping):
        # 契约破了：判不了就按"还在跑"处理——`wait` 的超时兜底会收场，
        # 比在这里猜一个 DONE / FAILED 安全（猜错会去取一份不存在的货）。
        logger.warning(
            "history 条目（prompt_id=%s）里没有可用的 status，判不了三态，按还在跑处理",
            prompt_id,
        )
        return GenerationState.RUNNING, None

    status_str = status.get(FIELD_STATUS_STR)
    completed = bool(status.get(FIELD_COMPLETED))
    if completed and status_str == STATUS_STR_SUCCESS:
        return GenerationState.DONE, None
    if status_str == STATUS_STR_ERROR or completed:
        text = _execution_error_text(status) or _as_text(status_str)
        return GenerationState.FAILED, text or UNKNOWN_FAILURE_TEXT
    return GenerationState.RUNNING, None


def _execution_error_text(status: Mapping[str, Any]) -> str | None:
    """从 `status.messages` 里挖错误正文。

    消息的形状是 `[事件名, 数据]` 的数组；错误正文在 `execution_error` 那条的数据里，
    键名 `exception_message`。**挖不到就返回 `None`**，由调用方退回 `status_str`
    ——不编一句话顶上。
    """
    messages = status.get(FIELD_MESSAGES)
    if not isinstance(messages, Sequence) or isinstance(messages, (str, bytes)):
        return None
    for message in messages:
        if not isinstance(message, Sequence) or isinstance(message, (str, bytes)):
            continue
        if len(message) < 2 or message[0] != EVENT_EXECUTION_ERROR:
            continue
        data = message[1]
        if isinstance(data, Mapping):
            text = data.get(FIELD_EXCEPTION_MESSAGE)
            if isinstance(text, str) and text:
                return text
        logger.warning("%s 消息里没有 %s，退回 status_str", EVENT_EXECUTION_ERROR, FIELD_EXCEPTION_MESSAGE)
        return None
    return None


def _flatten_outputs(entry: Mapping[str, Any]) -> tuple[OutputFile, ...]:
    """`outputs` → `tuple[OutputFile, ...]`，顺序**稳定**：

    先按**节点 id 的字符串序**（不是数值序——`"10"` 排在 `"2"` 前面），
    再按**服务端返回体的键序**（不是那个成员白名单的字面序），最后按数组内的原始顺序。

    ★ 组名白名单只决定"收哪些"（`OUTPUT_MEDIA_KEYS`）：白名单外的类别跳过并留痕，
    白名单内的按**它在返回体里出现的先后**收。

    ★ 同节点的 `animated` 与 `images` **逐项对齐**——`true` 的那一格其实
    是视频，`OutputFile.category` 映射成 `videos`（见 `_animated_flags`）。映射不改变
    展平顺序：仍按返回体键序走，只是组名换了。
    """
    outputs = entry.get(FIELD_OUTPUTS)
    if not isinstance(outputs, Mapping):
        return ()

    files: list[OutputFile] = []
    for node_id in sorted(outputs, key=str):
        node_output = outputs[node_id]
        if not isinstance(node_output, Mapping):
            logger.warning("节点 %s 的 outputs 不是对象，跳过", node_id)
            continue
        # Why 先算标志：`animated` 与 `images` 是按**下标**对齐的，等遍历到 `images`
        # 时再回头看也行——但那样每个条目都要重解一遍长度/非布尔，异常形状会按条目
        # 重复留痕。先在节点级对齐一次，后面的循环只吃布尔数组。
        image_items = node_output.get(FIELD_IMAGES)
        image_count = (
            len(image_items)
            if isinstance(image_items, Sequence) and not isinstance(image_items, (str, bytes))
            else 0
        )
        animated_flags = _animated_flags(
            node_output.get(FIELD_ANIMATED), node_id=node_id, image_count=image_count
        )
        for media_key in node_output:
            # ★ 遍历**返回体的键**（字典保序＝服务端给的先后），白名单只做成员过滤
            # ——次序由返回体键序定，不是照白名单数组的字面序。
            if media_key not in OUTPUT_MEDIA_KEYS:
                continue
            items = node_output.get(media_key)
            if items is None:
                continue
            if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
                logger.warning("节点 %s 的 %s 不是数组，跳过", node_id, media_key)
                continue
            for index, item in enumerate(items):
                parsed = _to_output_file(
                    item,
                    node_id=node_id,
                    media_key=media_key,
                    # `animated` 只改 `images` 的组名；别的组（videos/gifs/audio/files）照旧。
                    category_override=(
                        OUTPUT_ANIMATED_CATEGORY
                        if media_key == FIELD_IMAGES and animated_flags[index]
                        else None
                    ),
                )
                if parsed is not None:
                    files.append(parsed)

        # 不许**静默**丢：别的类别（如 WS 那套里的 `text`）本模块不认，但服务端既然给了，
        # 就得在日志里留痕。`animated` 已记录为**标志**，不再算"未记录的类别"。
        unknown_keys = sorted(
            key
            for key in node_output
            if key not in OUTPUT_MEDIA_KEYS and key != FIELD_ANIMATED
        )
        if unknown_keys:
            logger.warning(
                "节点 %s 带回了我方未登记的产物类别 %s，已跳过（本模块照 history 的五类实现）",
                node_id,
                unknown_keys,
            )
    return tuple(files)


def _animated_flags(
    raw: Any, *, node_id: str, image_count: int
) -> tuple[bool, ...]:
    """把节点的 `animated` 标志对齐成**每个 `images` 条目一格**。

    ComfyUI 的 SaveVideo / SaveAnimatedWEBP 一族在 history 里回的形状是
    `{"images": [...], "animated": [true, ...]}`：`images` 里装的是视频文件，
    `animated` 只是逐项标志。不映射的话视频会被当成图片，本地轨的
    `_select_outputs` 选不中 ⇒ 视频操作回 201 `{ok:false}`。

    ## 规则（确定不了的**不猜**）

    - 缺失 / `None` ⇒ 全 `False`（只按 `images` 收）；
    - 单个 `bool` ⇒ 整组同值；
    - 数组 ⇒ 逐项对齐：长度不足的格子按 `False`，多出的格子忽略；
    - 非布尔元素 ⇒ 该格按 `False`（**只按能确定的来**）。

    上面每一种"确定不了"的形状都**留痕**，但不抛——history
    是服务端产物，坏形状不该让整次轮询崩掉；能确定的那部分照常收。
    """
    if raw is None:
        return (False,) * image_count
    if image_count == 0:
        # 没有 `images` 可对齐：`animated` 只是个悬空标志，记一笔就走（不产生文件）。
        if raw:
            logger.warning(
                "节点 %s 带回了 %s=%r 但没有可对齐的 images，标志忽略",
                node_id,
                FIELD_ANIMATED,
                raw,
            )
        return ()
    if isinstance(raw, bool):
        return (raw,) * image_count
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        flags = [False] * image_count
        for index in range(min(len(raw), image_count)):
            value = raw[index]
            if isinstance(value, bool):
                flags[index] = value
            else:
                logger.warning(
                    "节点 %s 的 %s[%d] 不是布尔值（%r），该条目按图片处理",
                    node_id,
                    FIELD_ANIMATED,
                    index,
                    value,
                )
        if len(raw) < image_count:
            logger.warning(
                "节点 %s 的 %s 只有 %d 项，images 有 %d 项——缺的按图片处理",
                node_id,
                FIELD_ANIMATED,
                len(raw),
                image_count,
            )
        elif len(raw) > image_count:
            logger.warning(
                "节点 %s 的 %s 有 %d 项，images 只有 %d 项——多出的标志忽略",
                node_id,
                FIELD_ANIMATED,
                len(raw),
                image_count,
            )
        return tuple(flags)
    logger.warning(
        "节点 %s 的 %s 既不是布尔也不是数组（%s：%r），整组按图片处理",
        node_id,
        FIELD_ANIMATED,
        type(raw).__name__,
        raw,
    )
    return (False,) * image_count


def _to_output_file(
    item: Any,
    *,
    node_id: str,
    media_key: str,
    category_override: str | None = None,
) -> OutputFile | None:
    """一个产物条目 → `OutputFile`；缺字段的条目跳过并留痕。

    Why 不替缺字段补默认值：`subfolder` / `type` 是 `/view` 的**查询参数**，
    猜一个默认值等于去取一份可能根本不存在的东西——宁可少一个产物、日志里说清楚。

    `category_override`：`animated: true` 的 `images` 条目要归到视频组。
    只换 `OutputFile.category` 这一格；组名仍是**界面组名**（不是 `image|video`）。
    """
    if not isinstance(item, Mapping):
        logger.warning("节点 %s 的 %s 里有非对象条目，跳过：%r", node_id, media_key, item)
        return None
    values: dict[str, str] = {}
    for field in OUTPUT_FILE_FIELDS:
        value = item.get(field)
        if not isinstance(value, str):
            logger.warning(
                "节点 %s 的 %s 条目缺字段 %s，跳过：%r", node_id, media_key, field, item
            )
            return None
        values[field] = value
    if not values[FIELD_FILENAME]:
        logger.warning("节点 %s 的 %s 条目文件名为空，跳过", node_id, media_key)
        return None
    return OutputFile(
        filename=values[FIELD_FILENAME],
        subfolder=values[FIELD_SUBFOLDER],
        type=values[FIELD_TYPE],
        # 这两格手上本来就有（执行节点 id 与组名），一路带到 `OutputFile` 上：
        # 落点的 digest 要用它们。
        node_id=node_id,
        category=media_key if category_override is None else category_override,
    )


def _uploaded_file_of(payload: Mapping[str, Any]) -> UploadedFile | None:
    """上传回执 → `UploadedFile`；缺字段返回 `None`（错因已进日志，由调用方抛错）。

    `name` 要求**非空**（没有名字等于没传上去）；`subfolder` / `type` 允许空串
    ——传到根目录时 `subfolder` 本来就该是 `""`。
    """
    name = payload.get(FIELD_NAME)
    subfolder = payload.get(FIELD_SUBFOLDER)
    file_type = payload.get(FIELD_TYPE)
    if not isinstance(name, str) or not name:
        logger.error("传图回执里没有可用的 %s：%r", FIELD_NAME, payload)
        return None
    if not isinstance(subfolder, str) or not isinstance(file_type, str):
        logger.error(
            "传图回执的 %s / %s 不是字符串：%r", FIELD_SUBFOLDER, FIELD_TYPE, payload
        )
        return None
    return UploadedFile(name=name, subfolder=subfolder, type=file_type)


def _require_ascii_filename(filename: str) -> None:
    """非 ASCII 文件名的闸：**拒绝**，并且错因要能被一眼看懂。"""
    if not filename:
        message = "上传文件名不能是空串——multipart 里没有文件名，服务端存不下来"
        logger.error(message)
        raise ComfyUIFilenameError(message)
    if not filename.isascii():
        message = (
            "上传文件名必须只含 ASCII 字符：非 ASCII 文件名经 multipart 到云端会变乱码"
            "（实测 黑金高级 到云端变成乱码），请换一个 ASCII 文件名或显式传 filename=。"
            f"当前文件名：{filename!r}"
        )
        logger.error(message)
        raise ComfyUIFilenameError(message)


def _guess_content_type(filename: str) -> str:
    """按扩展名猜 MIME（请求里**必须**带一个 MIME）。

    猜得出时：用 `mimetypes` 的标准答案，**不带任何推断**。

    ⚠ 猜不出时（走兜底那一格）：退回 `FALLBACK_CONTENT_TYPE` **并打警告**。
    「显式写 `application/octet-stream` 也会被云端回 400」这句是**推断、未核对**
    ——核对的是"不给 type 会以这个字符串发出 ⇒ 400"，两者不是一回事。
    详见 `FALLBACK_CONTENT_TYPE` 上的标注。
    """
    guessed, _encoding = mimetypes.guess_type(filename)
    if guessed:
        return guessed
    logger.warning(
        "认不出 %r 的 MIME 类型，退回 %s（云端可能因此回 400，换个常见扩展名更稳）",
        filename,
        FALLBACK_CONTENT_TYPE,
    )
    return FALLBACK_CONTENT_TYPE


def _node_errors_of(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """取出 `node_errors` 并**原样**交出：不复制、不包装、不挑键。"""
    if payload is None:
        return None
    node_errors = payload.get(FIELD_NODE_ERRORS)
    return node_errors if isinstance(node_errors, dict) else None


def _error_text_of(payload: dict[str, Any] | None, response: httpx.Response) -> str:
    """非 2xx 时那句人话：`error.message` → `error.type` → `error` 本身 → 状态码 + 正文片段。"""
    if payload is not None:
        error = payload.get(FIELD_ERROR)
        if isinstance(error, Mapping):
            message = error.get(FIELD_ERROR_MESSAGE)
            if isinstance(message, str) and message:
                return message
            error_type = error.get(FIELD_ERROR_TYPE)
            if isinstance(error_type, str) and error_type:
                return error_type
        elif isinstance(error, str) and error:
            return error
    return f"HTTP {response.status_code}：{_body_snippet(response)}"


def _as_text(value: Any) -> str | None:
    """`status_str` 落成人话；不是字符串就 `str()` 一下（可能是数字/None）。"""
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)


def _read_json_object(response: httpx.Response) -> dict[str, Any] | None:
    """把响应体读成 JSON 对象；读不成**打警告后返回 `None`**（不是静默）。

    Why 不直接让 `response.json()` 抛：网关 / SSH 隧道挡在前面时回的是 HTML，
    那是**部署形态**的错而不是本模块的错——这一层该做的是把它当"没有结构化判词"
    处理，并把正文片段记下来，让上层看到"连错的端口"和"服务端报错"的区别。
    """
    try:
        payload = response.json()
    except ValueError:
        logger.warning(
            "服务端回的不是 JSON（HTTP %s），响应正文片段：%r",
            response.status_code,
            _body_snippet(response),
        )
        return None
    if not isinstance(payload, dict):
        logger.warning(
            "服务端回的 JSON 不是对象（HTTP %s），实际是 %s",
            response.status_code,
            type(payload).__name__,
        )
        return None
    return payload


def _body_snippet(response: httpx.Response) -> str:
    """响应正文的前若干字节，解成可读文本（坏字节用替代符，不抛）。"""
    raw = response.content[:ERROR_BODY_SNIPPET_MAX_BYTES]
    return raw.decode("utf-8", errors="replace")


def _http_error(response: httpx.Response, context: str) -> ComfyUIHTTPError:
    """造一个带状态码与正文片段的错，并**先记日志**。"""
    error = ComfyUIHTTPError(context, response.status_code, _body_snippet(response))
    logger.error("%s", error)
    return error


__all__ = [
    "API_PREFIX",
    "BASE_URL_ENV_VAR",
    "COMFY_USAGE_SOURCE_FRONTEND",
    "DEFAULT_BASE_URL",
    "DEFAULT_HTTP_TIMEOUT_SECONDS",
    "DEFAULT_POLL_TIMEOUT_SECONDS",
    "ENDPOINT_HISTORY",
    "ENDPOINT_INTERRUPT",
    "ENDPOINT_OBJECT_INFO",
    "ENDPOINT_PROMPT",
    "ENDPOINT_QUEUE",
    "ENDPOINT_UPLOAD_IMAGE",
    "ENDPOINT_VIEW",
    "ERROR_BODY_SNIPPET_MAX_BYTES",
    "EVENT_EXECUTION_ERROR",
    "FALLBACK_CONTENT_TYPE",
    "FIELD_ANIMATED",
    "FIELD_CLIENT_ID",
    "FIELD_COMPLETED",
    "FIELD_COMFY_USAGE_SOURCE",
    "FIELD_ERROR",
    "FIELD_ERROR_MESSAGE",
    "FIELD_ERROR_TYPE",
    "FIELD_EXCEPTION_MESSAGE",
    "FIELD_EXTRA_DATA",
    "FIELD_FILENAME",
    "FIELD_IMAGE",
    "FIELD_IMAGES",
    "FIELD_MESSAGES",
    "FIELD_NAME",
    "FIELD_NODE_ERRORS",
    "FIELD_OUTPUTS",
    "FIELD_OVERWRITE",
    "FIELD_PROMPT",
    "FIELD_PROMPT_ID",
    "FIELD_QUEUE_PENDING",
    "FIELD_QUEUE_RUNNING",
    "FIELD_STATUS",
    "FIELD_STATUS_STR",
    "FIELD_SUBFOLDER",
    "FIELD_TYPE",
    "MAX_OBJECT_INFO_BYTES",
    "OUTPUT_ANIMATED_CATEGORY",
    "OUTPUT_FILE_FIELDS",
    "OUTPUT_MEDIA_KEYS",
    "QUEUE_GONE_CONFIRM_POLLS",
    "QUEUE_PROBE_AFTER_MISSING_POLLS",
    "STATUS_STR_ERROR",
    "STATUS_STR_SUCCESS",
    "UNKNOWN_FAILURE_TEXT",
    "VALUE_OVERWRITE_TRUE",
    "ComfyUIClient",
    "ComfyUIClientError",
    "ComfyUIFilenameError",
    "ComfyUIHTTPError",
    "ComfyUITaskGoneError",
    "ComfyUITimeoutError",
    "GenerationState",
    "OutputFile",
    "PollResult",
    "SubmitResult",
    "UploadedFile",
]


# ══════════════════════════════════════════════════════════════════════
# 说明书端点 —— 参数草稿口的 `ComfyUIClient.object_info`
# ══════════════════════════════════════════════════════════════════════
#
# ## ★ 为什么整块长在文件末尾，而不是写进上面那个类体
#
# 往类体里插一个 `def` 会把它**后面**每一行的行号整体推走；而别的文件按行号
# 引用着本文件里的 `_resolve_base_url` 与 `_require_ascii_filename`。那些文件
# 不归本模块改，行号一推就会让引用落空 ⇒ "把新块放文件末尾"在这里是避免
# 行号漂移的硬约束（同类做法：`server/routers/comfyui_workflows.py` 的导出块、
# `generation_ledger.py` 的新块都放在类尾）。
#
# 方法本体因此先定义成一个模块级函数，再挂到类上（`ComfyUIClient.object_info = _object_info`）
# ——**挂上去之后与写在类体里完全等价**（函数是描述符，`self` 照样绑）：
# `client.object_info()` 走的是同一条码路。
#
# ## 端点的形状
#
# 路径是 `/object_info`，响应体上限 16MB。取的是 `{base_url}`：
# 网在哪台机器由 `COMFYUI_BASE_URL` 那三级兜底定（ComfyUI 永远在显卡那台，
# 本模块是跨网过去的那一侧）。

# 端点。路径 `"/object_info"`——裸路径，前缀那一格照本模块 `API_PREFIX` 的口径
# （与已经跑通的那条线一致）。
ENDPOINT_OBJECT_INFO: Final = "/object_info"

# 响应体上限 16MB——用在取说明书那一发。
MAX_OBJECT_INFO_BYTES: Final = 16 * 1024 * 1024


async def _object_info(self: ComfyUIClient) -> dict[str, Any]:
    """`GET {base}/object_info`——执行机那份**节点说明书**（节点类 → 输入声明表）。

    ## 16MB 上限：两道

    **content-length 预检** ＋ **实读字节数二次检查**。过线就抛——**不截断、不硬解析**：
    被砍了尾巴的 JSON 解出来是另一个东西，那比明确失败坏得多。

    ## 与同模块别的方法差一格：这里**一律抛**

    别的端点判"服务端没给"时回 `None` / 空结果；这一格不那样：说明书是"面板能答哪些
    旋钮"的唯一依据，拿一份空的顶上等于告诉用户"这台机器一个节点都没有"（静默失败）。
    HTTP 非 2xx 走 `_http_error`（带状态码与正文片段），体不是 JSON 对象也当场抛。
    """
    response = await self._client().get(self._url(ENDPOINT_OBJECT_INFO))
    if not response.is_success:
        raise _http_error(response, "取说明书失败（/object_info）")

    declared_text = response.headers.get("content-length")
    if declared_text is not None:
        # 预检这一格**只在前置声明可信时**起作用；解析不出来就跳过（不因为一个坏头部
        # 把一次正常的取说明书写成失败），下面那道实读检查照旧兜着。
        try:
            declared = int(declared_text)
        except ValueError:
            declared = None
            logger.warning("说明书的 content-length 不是整数：%r", declared_text)
        if declared is not None and declared > MAX_OBJECT_INFO_BYTES:
            message = (
                f"说明书超过 {MAX_OBJECT_INFO_BYTES} 字节（content-length={declared}）"
            )
            logger.error(message)
            raise ComfyUIClientError(message)
    if len(response.content) > MAX_OBJECT_INFO_BYTES:
        message = (
            f"说明书超过 {MAX_OBJECT_INFO_BYTES} 字节（实读 {len(response.content)}）"
        )
        logger.error(message)
        raise ComfyUIClientError(message)

    payload = _read_json_object(response)
    if payload is None:
        message = (
            f"说明书不是 JSON 对象（HTTP {response.status_code}），"
            f"响应正文片段：{_body_snippet(response)}"
        )
        logger.error(message)
        raise ComfyUIClientError(message)
    return payload


# 挂上去：`client.object_info()` 走的就是上面那一个函数（见本块头注）。
ComfyUIClient.object_info = _object_info


# ══════════════════════════════════════════════════════════════════════
# `SubmitResult.status_code` —— 说明放文件末尾
# ══════════════════════════════════════════════════════════════════════
#
# 非 2xx 时是服务端真实状态码；2xx 但没给 `prompt_id` 时是那个 2xx；成功那一支为 `None`。
# Why 要它：路由层要把「4xx＝明确拒收」与「5xx＝状态未知」折成不同的错误码
# （`SUBMIT_FAILED` / `SUBMIT_STATUS_UNKNOWN`），而本类原来只有一个布尔，分不出这两格。
# 给了默认值：四个关键字构造点一个不用改。
#
# ★ 这一段的 Why 放在文件末尾、`status_code` 字段与本类 docstring 能省则省，是为了
# 不把 `_resolve_base_url`/`upload_image`/`_require_ascii_filename` 的行号推走——它们被
# 别的文件按「路径＋行号」引用（注释里的行号不会自己变）。

# 判"状态未知"的两格：408 与 5xx。放在客户端这一层，是因为"发活那一发
# 到底算拒收还是未知"的第一手判据就在这里；引擎 import 同一对常量，不另写一份。
# ★ 同样放文件末尾：`submit` 在请求期才读它们，引擎在模块加载完后 import。
HTTP_STATUS_REQUEST_TIMEOUT: Final = 408
HTTP_STATUS_SERVER_ERROR_MIN: Final = 500

"""任务查询口：`GET /api/generate/tasks/{task_id}/query`（另有 `record` / `history` 两个只读口）。

用途：让壳能回答"在跑什么／成了没"；MCP 的 `runAsync` 以指数退避轮询本口。

| 项 | 值 | 依据 |
|---|---|---|
| 路径 | `/api/generate/tasks/{task_id}/query` | 本模块的 `TASK_QUERY_PATH` |
| 方法 | `GET` | 本模块的路由注册 |
| 状态码 | 200（默认）／400／404／409 | 业务分支显式给出；未预期异常交全局兜底 |
| 鉴权 | **无** | 本路由不挂鉴权依赖 |
| DTO | **无** | `task_id` 是裸字符串，校验在函数体第一行 |

## 逐支（触发与回体）

| 支 | 触发 | HTTP | 体 |
|---|---|---|---|
| **P** | 账本里有这条在途记录 | 200 | `{ok:true, task_id:<归一后的记录 id>, status:"processing", node_id?}`（`node_id` 是本口追加的条件键） |
| **S** | 账本里没有，但**产物落点在盘上** | 200 | `{ok:true, task_id, status:"succeeded", result, asset}` |
| **404** | 账本里没有、产物也没有 | 404 | `{ok:false, task_id:<入参>, error:"task_id 不存在", error_code:"TASK_NOT_FOUND", user_message:<本地化>, retryable:false}`（`retryable` 为追加的末键） |
| **400a** | `task_id` 空 | 400 | `{code:"INVALID_REQUEST", message:"缺少 task_id", retryable:false}` |
| **400b** | `task_id` 含冒号（D-10） | 400 | `{code:"INVALID_REQUEST", message:"task_id 无效", retryable:false}` |
| **409a** | 记录在、但不是媒体任务（`mediaType == "text"`） | 409 | `{ok:false, error:"text task is driven in-process, not via async query", error_code:"BACKEND_NOT_ASYNC_CAPABLE", retryable:false}`（★ **无 `task_id` 键**） |
| **409b** | 记录在、但 backend 不支持异步查 | 409 | `{ok:false, error:"backend recorded by sync path does not expose async query", error_code:"BACKEND_NOT_ASYNC_CAPABLE", retryable:false}`（★ **无 `task_id` 键**，与 409a **共码**） |
| **F** | 记录上已带**终态判词**（worker `status:"failed"` 或账本 `lastFailureDisposition:"terminal"`；且不是「留」的四族） | 200 | `{ok:false, task_id, status:"failed", cloud_terminal:true, error, error_code, user_message?, node_id?, retryable:false}`——★ **`ok:false` 但 HTTP 200**；答完按保留表**清账本**（terminal 族 ⇒ 清） |

## 失败回体的 `retryable` 分档

本口是**只读/幂等口**，失败体统一带 `retryable`：429／超时／5xx 等瞬态 ⇒ `true`；
4xx／参数错误／未知任务／业务冲突等终态 ⇒ `false`。分档判据在
`is_retryable_failure`（状态码为主、传输层异常类型为辅），**不套**语音服务那套
`speech_error_response` 判据——本口不调语音服务，`stage` / `upstream_status` /
官方码表在这里没有对端。

- `{code, message}` 那一族（两条 400、兜底异常）键序照既有失败体：`code → message → retryable`；
- 业务对象那两族（404 / 409）键位不动，`retryable` 追加在**末尾**；
- 成功体（200）不带 `retryable`——它不是失败体。

## 数据源映射

1. **在途**＝账本 `<工作区根>/.stardust/active-generations.json`（读口
   `GenerationLedger.read_active_records`；历史工作区按 `canvas.internal_storage`
   回退 `.stardust`）。命中 ⇒ **P**。本口 v1 **不 poll 云端**，所以"记录在"就等于"还在跑"。
2. **成功**＝两路，先查结果缓存（`<工作区根>/.stardust/generation-cache.sqlite`，
   `canvas.generation_result_cache`），命中 ⇒ 直接回 `succeeded`；未命中再扫落点——两棵树：
   - ComfyUI：`<落点根>/output_files/comfyui/<task_id>/<digest12>/<文件名>`
     （模板两段见 `comfyui_engine` 的 `OUTPUT_TEMPLATE_DIR` / `OUTPUT_TEMPLATE_SOURCE`）；
   - 语音（TTS）：`<落点根>/output_files/media_edit/txt2audio-*`
     （`media_asset_record.MEDIA_EDIT_OUTPUT_SUBDIR`；前端落名约定
     `web/src/nodes/MediaNode.tsx` 的 `SPEECH_FILENAME_PREFIX`，后端
     `generate_output_path` 只补扩展名与唯一化）。成品名带的是**节点 id**、任务号是
     `speech-<12hex>`（`generation.py` 的 `SPEECH_TASK_ID_PREFIX`）⇒ 先按任务号前缀对名，
     对不上时只对**语音族 ＋ 目录里唯一候选**这一格兜底（多份就不猜，见 `audio_landing_files`）。
     语音成品**不写** ComfyUI 那棵树，而引擎收口时又把账本清了 ⇒ 少了这一路，
     "成功之后一查就 404"。命中落点时**顺手附进缓存**。
   **记录在时这两支都不看**：缓存摆在账本之前是任务口径（记录在 ⇒ P 支优先）。
3. **别名归一：未实现**。本仓账本的记录里没有旧任务 id 那一族字段
   （`is_active_ownership_record` 也不认它）⇒ 不发明，记录。
4. **F 支（终态失败）**：判据是**记录上已有的终态判词**——worker 快照
   `status:"failed"`（worker 契约 `{job_id,status,progress,error?}`，
   云端 worker 的 README）或账本 `lastFailureDisposition:"terminal"`。
   本口 v1 **不 poll**，所以只消费别人已经写下的终态判词；**不自己发明失败**
   （无记录无产物仍是 404）。
   ⚠️ 账本那一路是**认得出、清不动**：`"terminal"` 不在读侧白名单里
   （`generation_sweep.is_active_ownership_record`），盘上真出现它时整份账本被判 unknown、
   写入方 `_assert_writable` 拒写（fail-closed）⇒ 答 F，清账本被账本自己拒绝（只留痕）。
   答 F 之后按保留表清账本：terminal 族 ⇒ 删这条在途记录；`local_transient` /
   `cloud_transient` / `unknown_after_submit` / `shutdown` 四族是表里**留**的判词
   （`generation_ledger.FAILURE_DISPOSITIONS`）⇒ 不是终态，仍答 `processing`、记录一个
   字节不动（留着给恢复编排）。
5. **不含**（无对端，逐条记录）：换任务全族、云端 poll、退款字段
   （`refund_status`／`refunded_credits`）、volatile 记录、`metrics`、
   `wait_ms`／长轮询（本接口本身没有；MCP 的指数退避是**客户端**行为）。
6. **4-A 起不再"纯读"**：本口只补两件：① 成功那一路写结果缓存
   `<ws>/.stardust/generation-cache.sqlite`；② **F 支答完按保留表清掉那条终态失败的
   账本记录**（terminal 族，见第 4 条）。不碰画布。缓存是加速件：读写失败只留痕，
   不改查询答案；清账本失败同样只留痕（失败这件事已经被记录说清）。

## 接线（给调度员）

`app.include_router(generation_task_query.router)` —— 本路由的依赖全从既有挂点读：
`app.state.canvas_group_executor.generate_engine` 的 `.ledger`（账本）与 `.output_root`
（落点根；`app.py` 建引擎时给的是**工作区根**）。**不在这里另建**：另建一份账本会与引擎
那份各写各的锁（`generation_queue.py` 模块头同一条理由），落点根另算会与真落点分岔
——"查得到的产物"与"真落盘的那棵树"必须是同一棵。

4-A 起多一个**可选**挂点：引擎上的 `result_cache`（`GenerationResultCache`，
库文件 `<工作区根>/.stardust/generation-cache.sqlite`，由 `app.py` 建引擎时装配）。
没接也能答（只是不缓存）；接法与"为什么放独立库 / 为什么挂在引擎上"见
`canvas/generation_result_cache.py` 模块头与 `_cache` 的 docstring。
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from canvas.files_read_service import MEDIA_EXTENSIONS
from canvas.generation_result_cache import (
    CACHE_KIND_GENERATE,
    CACHE_MEDIA_TYPE_UNKNOWN,
    CACHE_SOURCE_UNKNOWN,
    CACHE_STATUS_SUCCEEDED,
    GenerationResultCache,
)
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.placeholder_lifecycle import user_language
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    OUTPUT_TEMPLATE_DIR,
    OUTPUT_TEMPLATE_SOURCE,
    PATH_SEPARATOR_CHARS,
    UNSAFE_PATH_SEGMENTS,
)
from engines.generation_ledger import (
    FAILURE_DISPOSITIONS,
    TERMINAL_STATUS_FAILED,
    GenerationLedger,
    LedgerHandle,
    RecoveryOutcome,
    record_node_id,
)
from server.http_errors import error_response

logger = logging.getLogger(__name__)

router = APIRouter()

# 路由模板里的路径段名就是 `task_id`；FastAPI 的花括号占位符与路径参数同名。
TASK_QUERY_PATH: Final = "/api/generate/tasks/{task_id}/query"
TASK_RECORD_PATH: Final = "/api/generate/tasks/{task_id}/record"
TASK_HISTORY_PATH: Final = "/api/generate/tasks/{task_id}/history"

# 本边界的 400 体（`{code, message}`）：入参不可用时统一带错误码；
# "错误体必带码"是本边界的约定（与 `generation.py` 那三个码同源）。
INVALID_REQUEST_CODE: Final = "INVALID_REQUEST"
TASK_ID_REQUIRED_MESSAGE: Final = "缺少 task_id"

# D-10：task_id 语法上就不可当路径段（Windows 盘符相对/含冒号）时的 400 文案。
# 与 `缺少 task_id` 同一族——都是"入参本身不可用"，照旧 `INVALID_REQUEST` 体。
TASK_ID_INVALID_MESSAGE: Final = "task_id 无效"

# D-10：Windows 盘符相对形态的锚点。`C:` / `C:foo` / `c:` / `Z:relative` 不含 `/`、`\`，
# 也不是 `.`/`..` ⇒ 旧判据两样都不沾、放行；但 `PureWindowsPath(r"D:\ws") / "output_files"
# / "comfyui" / "C:"` 的结果就是 `C:`（指到 C 盘当前目录），不是落点根下的目录。
# Why 连任意位置的冒号一起拒：合法 task_id 由引擎产生（UUID / `p-xxxx` 类）不含冒号，
# 而冒号在 win32 上还会开启 NTFS 备用数据流（`file:stream`）——没有可放行的含冒号段。
WINDOWS_PATH_COLON: Final = ":"

# 对外 `status` 的三个值（第三个是 F 支）：
# `processing`／`succeeded`／`failed`。
STATUS_PROCESSING: Final = "processing"
STATUS_SUCCEEDED: Final = "succeeded"
STATUS_FAILED: Final = "failed"

# 回体里的节点身份（条件键）。
# Why 要带：成片台的失败卡「重试」调 `POST /api/generation/retry`、「定位来源卡」走画布
# 定位通道，两处入参都是 `node_id`；只回 task_id 时前端拿不到节点，只能造假按钮。
# 值来自记录本身（`generation_ledger.record_node_id`，与历史归档同一条判据），
# **没有就不出现**——不把空串或猜的 id 写进回体。
NODE_ID_KEY: Final = "node_id"

# ── F 支（终态失败）：判据与回体（4-A 补口）─────────────────
# 本口 v1 不 poll 云端（见模块头），所以"终态失败"只能从**别人写下的现场**认：
# worker 快照的 `status`／`error`（`{job_id,status,progress,error?}`，
# 云端 worker 的 README 的 job 契约）＋ 账本的终态判词
# `lastFailureDisposition:"terminal"`（`decideGenerationRecovery` 的末族）。
# ⚠️ 后者**落不进健康账本**：`"terminal"` 不在读侧白名单里
# （`generation_sweep.is_active_ownership_record`），盘上真出现它时整份账本被判
# unknown、写入方 `_assert_writable` 拒写（fail-closed）⇒ 认它、答 F，但清账本那一步
# 会被账本自己拒绝（只留痕；下一次查询还会看到它）。
RECORD_STATUS_KEY: Final = "status"
RECORD_STATUS_FAILED: Final = "failed"
RECORD_ERROR_KEY: Final = "error"
RECORD_ERROR_CODE_KEY: Final = "error_code"
RECORD_USER_MESSAGE_KEY: Final = "user_message"
LAST_FAILURE_DISPOSITION_KEY: Final = "lastFailureDisposition"
LAST_ERROR_CODE_KEY: Final = "lastErrorCode"
DISPOSITION_TERMINAL: Final = "terminal"
# `decideGenerationRecovery` 表里**留**的那几族就是读侧收的四格
# （`generation_ledger.FAILURE_DISPOSITIONS`；读侧白名单在 `generation_sweep.py`）
# ——拿它当"这条不是终态"的判据：记录即便同时带 worker 的
# `status:"failed"`，也以账本判词为准（否则一次查询会把「留给恢复编排的记录」
# 删掉，恢复编排再也看不到它）。
# F 体的两个兜底：`reason.message ?? "cloud terminal failure"`、
# `errorCode` 的兜底 `"cloud.terminal"`。
CLOUD_TERMINAL_FAILURE_ERROR: Final = "cloud terminal failure"
CLOUD_TERMINAL_FAILURE_CODE: Final = "cloud.terminal"
# 写 F 时收口账本用的判词——`keepRecord` 表的 terminal 族（`RecoveryOutcome(keep_record=False)`）。
TERMINAL_FAILURE_CLEAR: Final = RecoveryOutcome(keep_record=False)

# ── 语音落点（4-A 补口）──────────────────────────────────────────
# TTS 成品名：`filename ?? txt2audio-<nodeId>`（`web/src/nodes/MediaNode.tsx` 的
# `SPEECH_FILENAME_PREFIX`；生成契约文档同此约定）。后端 `generate_output_path`
# 只补扩展名/唯一化，前缀不改。
SPEECH_OUTPUT_FILENAME_PREFIX: Final = "txt2audio-"
# 语音提交口的本地任务号前缀（`speech-<12hex>`，`generation.py` 的
# `SPEECH_TASK_ID_PREFIX`）。语音成品名里带的是**节点 id**、不是任务号
# （`filename ?? txt2audio-<nodeId>`）⇒ 盘上没有"任务号 → 文件"的持久映射；
# 这一格唯一的兜底见 `audio_landing_files`（语音任务 ＋ 唯一候选）。
SPEECH_TASK_ID_PREFIX: Final = "speech-"
MEDIA_TYPE_AUDIO: Final = "audio"

# ── 失败回体的 `retryable` 分档（只读/幂等口）──────────
# 本口不调 TTS 服务，所以**不套** `speech_error_response` 那套 stage/upstream_status
# 判据；可重试性按失败本身的性质分：瞬态 ⇒ true，终态 ⇒ false。
#
# - 429（限流）、5xx：瞬态——原样重试有意义；
# - 4xx 其余：终态——入参错／任务不存在／业务冲突，重试只会再被拒；
# - 传输层超时/连接失败：即便映射出的状态码不在 5xx（防御性，当前映射表恒给 500），
#   也按瞬态算 true。
#
# ★ 判据的承重口径：状态码（出网契约，客户端只看得到它）为主，异常类型为辅。
# 不把"缺接线"（500）改成 503：那会改动既有 HTTP 状态码契约，不在本口的格子里。
HTTP_SERVER_ERROR_MIN: Final = status.HTTP_500_INTERNAL_SERVER_ERROR
HTTP_SERVER_ERROR_MAX: Final = 599  # RFC 9110 的 5xx 上界（starlette 无此名）
TRANSIENT_TRANSPORT_ERRORS: Final = (TimeoutError, ConnectionError)


def is_retryable_failure(status_code: int, error: BaseException) -> bool:
    """这一次失败值不值得**原样重试**（端点分档）。

    `True`：429 / 5xx / 传输层超时与连接失败；`False`：其余（含一切终态 4xx）。
    """
    if isinstance(error, TRANSIENT_TRANSPORT_ERRORS):
        return True
    if status_code == status.HTTP_429_TOO_MANY_REQUESTS:
        return True
    if status_code == status.HTTP_408_REQUEST_TIMEOUT:
        return True
    return HTTP_SERVER_ERROR_MIN <= status_code <= HTTP_SERVER_ERROR_MAX


# 404 那一支的错误句与本地化用户提示。
TASK_NOT_FOUND_ERROR: Final = "task_id 不存在"
TASK_NOT_FOUND_ERROR_CODE: Final = "TASK_NOT_FOUND"
TASK_NOT_FOUND_USER_MESSAGE_ZH: Final = (
    "上游生成任务未找到，可能已过期或被清理，请重新生成。"
)
TASK_NOT_FOUND_USER_MESSAGE_EN: Final = (
    "The upstream generation task was not found. It may have expired or been cleared; "
    "please generate again."
)

# 409 那两支的两句话——**共用同一个码**，
# 客户端只能靠 `error` 那句分辨。别"顺手"分开：这是对外契约。
TEXT_TASK_ERROR: Final = "text task is driven in-process, not via async query"
SYNC_BACKEND_ERROR: Final = "backend recorded by sync path does not expose async query"
BACKEND_NOT_ASYNC_CAPABLE_CODE: Final = "BACKEND_NOT_ASYNC_CAPABLE"

# 媒体任务记录的判据是 `mediaType !== "text"`——**"不是 text"**，
# 不是"在三种媒体里"（同一个值也在读侧：`generation_sweep.py`）。
MEDIA_TYPE_TEXT: Final = "text"

# 「后端有没有异步查询口」的白名单。本仓没有"后端对象表"，全仓唯一
# "先发活、再问它"的后端就是引擎这一个（`ENGINE_BACKEND`，由 `app.py` 建出来挂在
# 执行器上）。别的 backend 值只能来自不走这条异步链的写入方 ⇒ 那一支答 409b。
ASYNC_CAPABLE_BACKENDS: Final = frozenset({ENGINE_BACKEND})

# ── 4-A 结果缓存：媒体类型三档 ──────────────────────────────────────
# 缓存行的 `media_type` 是 NOT NULL；A4 手上只有产物路径，所以按扩展名归三档
# （映射复用 `canvas.files_read_service.MEDIA_EXTENSIONS`——本仓唯一那份扩展名表）。
CACHE_MEDIA_TYPES: Final = frozenset({"image", "video", "audio"})


class GenerationTaskQueryNotWiredError(RuntimeError):
    """这台 app 上没接引擎／账本／落点根（`app.state.canvas_group_executor.generate_engine`）。"""


# ── 依赖：两个既有挂点（引擎上的账本与落点根）──────────────────────


def _engine(request: Request) -> Any:
    engine = getattr(
        getattr(request.app.state, "canvas_group_executor", None), "generate_engine", None
    )
    if engine is None:
        raise GenerationTaskQueryNotWiredError(
            "这台 app 上没有接上生成引擎（app.state.canvas_group_executor.generate_engine）"
            "——这条查询口要它的账本与落点根两样，缺一样都答不了实话"
        )
    return engine


def _ledger(request: Request) -> GenerationLedger:
    """生成账本＝引擎上那一个（与 `generation_queue.py:_ledger` 同一处挂点、同一条理由）。

    Why 不另建一份：本类揣着"读-改-写"的进程内锁与两个根——另建一份就是第二个写入方，
    两个实例各写各的锁，等于把第 1 层并发串行化撤掉（`generation_ledger.py` 模块头）。
    """
    ledger = getattr(_engine(request), "ledger", None)
    if not isinstance(ledger, GenerationLedger):
        raise GenerationTaskQueryNotWiredError(
            "这台 app 上的生成引擎没有账本（generate_engine.ledger 不是 GenerationLedger）"
            "——在途那一路要读它那份文件，不能另建一份"
        )
    return ledger


def _output_root(request: Request) -> Path:
    """落点根＝引擎上那一个（`app.py` 建引擎时给的是**工作区根**）。

    Why 不自己按缺省算一遍：缺省有一套三级兜底（参数 → `COMFYUI_OUTPUT_DIR` → `comfyui-output`），
    另算一遍就等于给"查得到的产物"与"真落盘的那棵树"留一条分岔——那种分岔的表现是
    "产物明明在，查出来 404"。
    """
    root = getattr(_engine(request), "output_root", None)
    if not isinstance(root, (str, os.PathLike)):
        raise GenerationTaskQueryNotWiredError(
            f"这台 app 上的生成引擎没有可用的落点根（generate_engine.output_root 实际是 "
            f"{root!r}）——「成了没」那一路就是按它扫产物的，没有它就只剩在途那一支"
        )
    text = os.fspath(root)
    # 判"空／纯空白"不用 `str.strip()`：本仓有一条扫全 `src/` 的机械闸禁止无参 `.strip()`
    # （`tests/canvas/test_bare_strip_call_sites.py`），而这里要的只是"没配"那一格
    # （写法照 `comfyui_engine._resolve_output_root` 的同一条判据）。
    if not text or text.isspace():
        raise GenerationTaskQueryNotWiredError(
            f"这台 app 上的生成引擎落点根是空串/纯空白（{text!r}）——按「没配」处置："
            "扫不了产物就不许假装查过（与引擎那套三级兜底同一个口子，别在这里另挑一种接法）"
        )
    return Path(root)


def _cache(request: Request) -> GenerationResultCache | None:
    """结果缓存＝生成引擎上那一个（`app.py` 建引擎时挂的 `result_cache`）。

    ★ 与 `_ledger` / `_output_root` 同一个挂点、同一条理由：它按**工作区根**算库路径
    （`<ws>/.stardust/generation-cache.sqlite`；历史工作区按 `canvas.internal_storage`
    回退 `.stardust`）⇒ 属于"跟着工作区走"的那一族。挂在引擎上就跟着工作区一起换
    （`projects.switch_workspace` 重建执行器）。

    ★ 没接 ⇒ 回 `None`、**不报错**：缓存是加速件，不是事实源（成功仍可由落点遍历
    答出来）。与引擎/账本那两个必需件不同——缺它们这条口答不了实话，缺缓存只慢一点。
    挂了别的类型同样按"没接"处置（防呆：不猜一个形状不对的对象）。
    """
    cache = getattr(_engine(request), "result_cache", None)
    return cache if isinstance(cache, GenerationResultCache) else None


# ── 纯件：路径安全 / 落点 / 语言 / 两支体 ──────────────────────────


def is_safe_task_id_segment(task_id: str) -> bool:
    """`task_id` 能不能当落点**中间那一段目录**用（模板第三段，即 `<prompt_id>` 那一格）。

    Why 要判：`task_id` 是**外部输入**（URL 段），它直接进落点路径——带 `/` / `\\`
    或写成 `.` / `..` 就能把遍历指到落点根外面去（工程规范底线第 6 条）。

    ★ 判据与引擎那一份**同源**：`comfyui_engine._is_safe_prompt_id`（那个函数是私有的，
    本包按允许清单碰不了它）用的是同两个常量（`comfyui_engine` 的
    `UNSAFE_PATH_SEGMENTS` / `PATH_SEPARATOR_CHARS`）。两处判的是同一件事：
    "这个 id 能不能当一段目录名"。

    ★ **本文件比引擎那份多查一格（D-10）**：含冒号的段一律拒。`C:` / `C:foo` / `c:` /
    `Z:relative` 不含分隔符也不是点段，旧判据会放行，而 Windows 的 join 会把它当
    **盘符相对路径**（`PureWindowsPath(r"D:\\ws") / "C:"` 的结果就是 `C:`）；冒号还
    开启 NTFS 备用数据流（`file:stream`）。引擎侧私有件本文件不动（不在 D-10 的格子里）。
    """
    if not task_id or task_id in UNSAFE_PATH_SEGMENTS:
        return False
    if WINDOWS_PATH_COLON in task_id:
        return False
    return not any(character in task_id for character in PATH_SEPARATOR_CHARS)


def task_output_directory(output_root: Path, task_id: str) -> Path | None:
    """这条任务的落点目录：`<落点根>/output_files/comfyui/<task_id>`；
    不合判据（不能当目录段）时回 `None`——**调用方不许拿它去探盘**。
    """
    if not is_safe_task_id_segment(task_id):
        logger.warning(
            "查询的 task_id 不能当落点的一段目录名（%r）——不探盘，按查不到处置"
            "（判据＝comfyui_engine 那组常量 UNSAFE_PATH_SEGMENTS / PATH_SEPARATOR_CHARS"
            " ＋ D-10 的盘符/冒号一格）",
            task_id,
        )
        return None
    return output_root / OUTPUT_TEMPLATE_DIR / OUTPUT_TEMPLATE_SOURCE / task_id


def landed_output_files(directory: Path | None) -> list[Path]:
    """落点目录下的产物清单（按**路径字典序**）；目录不在 ⇒ 空表。

    ★ 次序：产物次序由本口按**路径字典序**重建（同一个盘面两次查询给同一个答案，
    不给"次序漂"留口子）。

    ★ 只收文件：落点模板最后两段是 `<digest12>/<文件名>`，所以"目录里的东西"
    就是产物本身。
    """
    if directory is None or not directory.is_dir():
        return []
    try:
        files = [path for path in directory.rglob("*") if path.is_file()]
    except OSError as exc:
        # 扫不动就按"没有产物"处置并留痕（禁止静默失败）：查询口不该因为一个坏目录 500。
        logger.warning("产物落点扫不动（%s）：%s——按没有产物处置", directory, exc)
        return []
    return sorted(files)


def audio_landing_files(output_root: Path, task_id: str) -> list[Path]:
    """语音成品：`<落点根>/output_files/media_edit/txt2audio-<task_id>*`（按路径字典序）。

    ★ 为什么在这里扫：语音合成不写 ComfyUI 那棵树（`comfyui_engine._output_target`
    只管 comfyui 模板），成品由 `media_asset_record.generate_output_path` 落在
    `MEDIA_EDIT_OUTPUT_SUBDIR`；而引擎成功收口会把账本清掉 ⇒ 只扫 comfyui 那一棵，
    "成功后第二次查询"必然是 404。

    ★ 只认**任务号前缀**：盘上没有"任务号 → 文件名"的持久映射，把同目录别人的
    `txt2audio-*` 当自己的产物是**错答成功**（比查不到更坏）——所以宁缺毋滥。
    ★ **唯一的兜底**（语音任务那一族才开）：语音提交口的成品名带的是**节点 id**
    （`txt2audio-<nodeId>`），任务号是 `speech-<12hex>`，两者本就没有字符串关系；
    所以当 ①任务是语音族（`task_id` 以 `speech-` 开头）且 ②目录里**恰好只有一份**
    候选时，它是唯一可能的归属（无歧义），认它。多于一份就不猜（并发语音任务会
    互相串产物——宁可 404 让调用方重查）。
    ★ 扩展名必须是音频（`_subtitle.json` 那类字幕件不算成品）。
    ★ 只扫**顶层**：`generate_output_path` 写的就是 media_edit 的下一层，不进子目录。
    """
    directory = output_root / MEDIA_EDIT_OUTPUT_SUBDIR
    if not directory.is_dir():
        return []
    prefix = f"{SPEECH_OUTPUT_FILENAME_PREFIX}{task_id}"
    try:
        candidates = [
            path
            for path in directory.iterdir()
            if path.is_file()
            and path.name.startswith(SPEECH_OUTPUT_FILENAME_PREFIX)
            and MEDIA_EXTENSIONS.get(path.suffix.lower()) == MEDIA_TYPE_AUDIO
        ]
    except OSError as exc:
        # 扫不动就按"没有产物"处置并留痕（与 `landed_output_files` 同一条规矩）。
        logger.warning("语音落点扫不动（%s）：%s——按没有语音产物处置", directory, exc)
        return []
    matched = [path for path in candidates if path.name.startswith(prefix)]
    if matched:
        return sorted(matched)
    if task_id.startswith(SPEECH_TASK_ID_PREFIX) and len(candidates) == 1:
        logger.info(
            "语音任务 %r 没有按任务号命中的成品名（成品名带节点 id）；目录里只有一份"
            "候选（%s）⇒ 认它（唯一归属）",
            task_id,
            candidates[0].name,
        )
        return candidates
    return []


def task_not_found_user_message(language: str | None = None) -> str:
    """按用户语言二选一返回 404 的本地化文案（`zh` 前缀走中文，其余英文）。

    ★ 判的是**前缀**、且**大小写敏感**（`"zh-Hans"` / `"zh_CN"` 算中文，`"ZH-CN"` 不算）
    ——与 JS 的 `startsWith` 同语义（这里两边都是字符串，没有 `??` 与真假的分岔）。

    语言从哪来：本仓同一个口子是 `canvas.placeholder_lifecycle.user_language()`
    （加载时快照，`group_execution.py` 同此用法）。★ **默认（env 没设）走英文句**。
    """
    resolved = user_language() if language is None else language
    return (
        TASK_NOT_FOUND_USER_MESSAGE_ZH
        if resolved.startswith("zh")
        else TASK_NOT_FOUND_USER_MESSAGE_EN
    )


def is_async_capable_backend(backend: Any) -> bool:
    """这个 backend 有没有"异步查询口"。

    ★ 媒体类型那一层**不做**：本仓唯一在册的后端三种媒体全支持，
    而 `text` 由 409a 拦在前面。
    """
    return backend in ASYNC_CAPABLE_BACKENDS


def processing_body(task_id: str, node_id: str | None = None) -> dict[str, Any]:
    """P 支的体（`{ok, task_id, status}`，键序固定为 `ok → task_id → status`）。

    记录上带节点身份时追加条件键 `node_id`（放在前三键之后）——处理中的任务
    也能被前端定位；没有就不出现（不发明）。
    """
    body: dict[str, Any] = {
        "ok": True,
        "task_id": task_id,
        "status": STATUS_PROCESSING,
    }
    if node_id is not None:
        body[NODE_ID_KEY] = node_id
    return body


def _non_empty_string(value: Any) -> str | None:
    """非空字符串才算"有"（空串/None/别的类型一律当没给——JS 真值口径）。"""
    return value if isinstance(value, str) and value else None


def terminal_failure_body(
    task_id: str, record: Mapping[str, Any]
) -> dict[str, Any] | None:
    """这条在途记录是不是**终态失败**？是 ⇒ 回 F 体；不是 ⇒ `None`。

    判据两路（模块头"数据源映射"第 4 条）：

    1. worker 快照 `status == "failed"`（云端 worker 的 README 的 job 契约）；
    2. 账本终态判词 `lastFailureDisposition == "terminal"`——认它是因为判据与
       恢复表同源；但这一格**落不进健康账本**（读侧白名单不收，
       `generation_sweep.py`），所以答完清账本会被账本拒绝（见
       `clear_terminal_failure_record`）。
    3. 终态**不成立**：账本保留表里「留」的四族判词
       （`generation_ledger.FAILURE_DISPOSITIONS`；读侧白名单在
       `generation_sweep.py`）——cloud_transient / local_transient /
       unknown_after_submit / shutdown，是"云端可能还在跑 / 本地还能重试"的**非终态**。
       即便记录同时带 `status:"failed"`（worker 那一刻的单点观测值），也以账本判词为准：
       否则一次查询会把「留给恢复编排的记录」删掉，恢复编排再也看不到它。

    ★ 回体的键序固定：`ok → task_id → status →
    cloud_terminal → error → error_code → [user_message] → [node_id] → retryable`。
    `user_message` 是**条件键**；`retryable`
    是追加的**末键**（终态失败固定 `false`）；`node_id` 是本口追加的**条件键**
    （记录上有节点身份才出现，放在 `retryable` 之前，保持末键不动）——失败卡的重试／
    定位来源卡都靠它。
    """
    disposition = record.get(LAST_FAILURE_DISPOSITION_KEY)
    if isinstance(disposition, str) and disposition in FAILURE_DISPOSITIONS:
        return None
    worker_failed = record.get(RECORD_STATUS_KEY) == RECORD_STATUS_FAILED
    ledger_terminal = disposition == DISPOSITION_TERMINAL
    if not (worker_failed or ledger_terminal):
        return None
    error = _non_empty_string(record.get(RECORD_ERROR_KEY)) or CLOUD_TERMINAL_FAILURE_ERROR
    error_code = (
        _non_empty_string(record.get(LAST_ERROR_CODE_KEY))
        or _non_empty_string(record.get(RECORD_ERROR_CODE_KEY))
        or CLOUD_TERMINAL_FAILURE_CODE
    )
    body: dict[str, Any] = {
        "ok": False,
        "task_id": task_id,
        "status": STATUS_FAILED,
        "cloud_terminal": True,
        "error": error,
        "error_code": error_code,
    }
    user_message = _non_empty_string(record.get(RECORD_USER_MESSAGE_KEY))
    if user_message is not None:
        body["user_message"] = user_message
    node_id = record_node_id(record)
    if node_id is not None:
        body[NODE_ID_KEY] = node_id
    body["retryable"] = False
    return body


async def clear_terminal_failure_record(
    ledger: GenerationLedger, record: Mapping[str, Any]
) -> bool:
    """按 `keepRecord` 表的 terminal 族**清掉这条在途记录**，回"清到了没"。

    ★ 这一步只删终态失败记录，不写画布、不重提。

    ★ 队列那张票：**不认领**。在途记录里没有队列 id（队列 id 是 `randomUUID`；
    `begin` 把它只放在 `LedgerHandle` 里）⇒ 这里拿在途 id 当 queue_id
    传进去：不可能与任何队列票相等（uuid hex 无冒号），等于只清在途那一条、队列原样。
    队列票由 settle 的 finally 放。

    ★ 清失败**只留痕、不改答案**：失败这件事已经被记录说清；删不掉是账本侧的故障
    （下一次查询还会看到它，不会丢事实）。
    """
    record_id = _non_empty_string(record.get("id"))
    if record_id is None:
        logger.warning(
            "终态失败记录没有可用的 id（task_id=%r）——无法按 id 清账本，原样留着",
            record.get("taskId"),
        )
        return False
    task_id = _non_empty_string(record.get("taskId")) or ""
    try:
        await ledger.settle(
            LedgerHandle(active_id=record_id, queue_id=record_id, task_id=task_id),
            TERMINAL_FAILURE_CLEAR,
            terminal={
                "status": TERMINAL_STATUS_FAILED,
                "error": record.get("error") or CLOUD_TERMINAL_FAILURE_ERROR,
                "errorCode": (
                    record.get("lastErrorCode")
                    or record.get("errorCode")
                    or record.get("error_code")
                    or CLOUD_TERMINAL_FAILURE_CODE
                ),
                "userMessage": record.get("userMessage") or record.get("user_message"),
                "outputs": record.get("outputs") or [],
            },
        )
    except Exception:  # noqa: BLE001 —— 见 docstring：清不掉不该把查询变成 500
        logger.exception(
            "终态失败记录清账本失败（id=%s）——查询照常回失败；下次查询还会看到它",
            record_id,
        )
        return False
    return True


def succeeded_body(task_id: str, outputs: Sequence[Path]) -> dict[str, Any]:
    """S 支的体：`{ok, task_id, status, result, asset}`。

    两个子键的形状**按本仓落点填**：

    - `result` ＝ **结果本体**——本仓引擎的成功回表形状：
      `{"ok": True, "prompt_id": <id>, "outputs": [<绝对路径>…]}`（`comfyui_engine.py`
      收活那一段的 `outputs = [str(path) for path in landed]`）；这里由落点重建。
    - `asset` ＝ **记录摘要**——承重键是 `path`；本仓没有记录摘要的持久痕
      （回画布那一跳 `CanvasMaterializer.materialize` 不回摘要）⇒ 摘要只能由落点重建：
      `{path: <第一份>, paths: [<全部>]}`。摘要里不填 `width` / `height` /
      `duration` / `providerTaskId` 四个条件键——落点里没有这四样。
    """
    paths = [str(path) for path in outputs]
    return {
        "ok": True,
        "task_id": task_id,
        "status": STATUS_SUCCEEDED,
        "result": {"ok": True, "prompt_id": task_id, "outputs": paths},
        "asset": {"path": paths[0] if paths else "", "paths": paths},
    }


def media_type_for_outputs(outputs: Sequence[Path]) -> str:
    """按产物扩展名归三档（`image` / `video` / `audio`）；认不出就 `unknown`。

    Why 从盘上推：缓存行要一条 NOT NULL 的 `media_type`，而 A4 这一跳拿不到账本
    那条记录（成功时引擎已经收口清掉）——扩展名是这一刻唯一的证据。认不出**不猜**：
    落 `unknown`（列没有 CHECK 约束，读侧也不按它筛）。
    """
    for output in outputs:
        media_type = MEDIA_EXTENSIONS.get(output.suffix.lower())
        if media_type in CACHE_MEDIA_TYPES:
            return media_type
    return CACHE_MEDIA_TYPE_UNKNOWN


def cached_success_body(task_id: str, response: Mapping[str, Any]) -> dict[str, Any]:
    """把缓存行里的 `result` / `asset` 两格拼成 S 支的体（键序同 `succeeded_body`）。

    `response` 的形状就是 `attach` 写进去的那份：`{"result": …, "asset": …}`。
    """
    return {
        "ok": True,
        "task_id": task_id,
        "status": STATUS_SUCCEEDED,
        "result": response["result"],
        "asset": response["asset"],
    }


def read_cached_success(
    cache: GenerationResultCache | None, task_id: str
) -> dict[str, Any] | None:
    """查缓存；命中回 `response`，未命中 / 读失败回 `None`。

    ★ 读失败只留痕、按未命中处置（缓存读取的 `safeCacheRead` 同一条规矩）：
    缓存库坏了不该把一条查询口变成 500。
    ★ `result.prompt_id` 必须就是这次查的任务号——缓存键与体自证同一个身份；
    不一致按未命中（坏行不删，删行是缓存层读判据的事）。
    """
    if cache is None:
        return None
    try:
        response = cache.lookup(task_id)
    except Exception:  # noqa: BLE001 —— 见 docstring：缓存是加速件
        logger.exception("结果缓存读取失败（task_id=%s）——按未命中处置", task_id)
        return None
    if response is None:
        return None
    result = response.get("result")
    asset = response.get("asset")
    if not isinstance(result, Mapping) or not isinstance(asset, Mapping):
        logger.warning("结果缓存行形状不对（task_id=%s）——按未命中处置", task_id)
        return None
    if result.get("prompt_id") != task_id:
        logger.warning(
            "结果缓存行里的 prompt_id（%r）与查询的任务号（%r）不一致——按未命中处置",
            result.get("prompt_id"),
            task_id,
        )
        return None
    return response


def attach_success_to_cache(
    cache: GenerationResultCache | None,
    task_id: str,
    body: Mapping[str, Any],
    outputs: Sequence[Path],
) -> None:
    """S 支成功取回结果后附缓存。

    ★ 写失败只留痕、不影响这条查询的答案（`safeCacheWrite` 同一条规矩）：
    落点已经把"成功"这件事说清楚了，缓存只是下一次的加速件。
    ★ `request_json` 写 `{}`：这一刻**没有原始请求**（账本记录成功时已被引擎收口
    清掉）。这一列由提交口 / DAG 写请求摘要，本口不持有它——NOT NULL 只要求一个串，
    **不伪造请求**。
    """
    if cache is None:
        return
    try:
        cache.attach(
            cache_key=task_id,
            kind=CACHE_KIND_GENERATE,
            source=CACHE_SOURCE_UNKNOWN,
            media_type=media_type_for_outputs(outputs),
            status=CACHE_STATUS_SUCCEEDED,
            request={},
            response={"result": body["result"], "asset": body["asset"]},
        )
    except Exception:  # noqa: BLE001 —— 见 docstring：缓存是加速件
        logger.exception("结果缓存写入失败（task_id=%s）——查询照常回成功", task_id)


def invalid_request_body(message: str) -> dict[str, Any]:
    """400 支的体：`{code, message, retryable:false}`（本口起带可重试档）。

    键序照既有失败体：`code → message → retryable`。两条 400（空 task_id /
    盘符 task_id）共用本文件——同一族入参错误，体不许各写一份。
    """
    return {
        "code": INVALID_REQUEST_CODE,
        "message": message,
        "retryable": False,
    }


def not_found_body(task_id: str) -> dict[str, Any]:
    """404 支的体（`{ok, task_id, error, error_code, user_message, retryable}`）。

    前五键的键序固定；`retryable` 是追加的**末键**——
    未知任务是终态（重试只会再查不到），固定 `false`。追加在末尾是为了让
    那五键的相对顺序一位不动。
    """
    return {
        "ok": False,
        "task_id": task_id,
        "error": TASK_NOT_FOUND_ERROR,
        "error_code": TASK_NOT_FOUND_ERROR_CODE,
        "user_message": task_not_found_user_message(),
        "retryable": False,
    }


def conflict_body(error: str) -> dict[str, Any]:
    """409 两支的体（`{ok, error, error_code, retryable}`，★ **没有 `task_id` 键**）。

    `retryable` 是追加的末键：两条 409 都是终态（后端能力/任务类型不会因为
    重试而改变），固定 `false`。
    """
    return {
        "ok": False,
        "error": error,
        "error_code": BACKEND_NOT_ASYNC_CAPABLE_CODE,
        "retryable": False,
    }


def find_active_record(
    records: Sequence[Any], task_id: str
) -> Mapping[str, Any] | None:
    """在在途记录里按任务号全等找一条。

    ★ **别名桥不实现**：记录里没有旧任务 id 那一族字段（`previousTaskIds`）
    ⇒ 只按 `taskId` 全等找（不发明旧 id 可查）。

    ★ 一条不是对象的记录（手改过的盘面）**跳过**，不抛：取"答查不到"那一侧
    （`read_active_records` 那一侧已经先丢过一遍，这里再防一层是因为本函数也可能
    被别处直接调用）。
    """
    for record in records:
        if isinstance(record, Mapping) and record.get("taskId") == task_id:
            return record
    return None


# ── 路由调用的那一个函数（状态码 ＋ 体一起回）──────────────────────


async def query_generation_task(
    *,
    task_id: str,
    ledger: GenerationLedger,
    output_root: Path,
    cache: GenerationResultCache | None = None,
) -> tuple[int, dict[str, Any]]:
    """本查询口的映射：回 `(状态码, 体)`。

    逐支的次序：

    1. `if (!taskId) …` ⇒ 400；
    1b. **本仓加的（D-10）**：含冒号的 `task_id`（`C:` / `C:foo` / `c:` /
        `Z:relative` …）⇒ 400 `INVALID_REQUEST`。它是 Windows 的**盘符相对**锚点，
        语法上不可能是一段目录名；放在账本与落点之前，不读账本、不探盘；
    2. **结果缓存**（4-A）：命中 ⇒ 直接回 S 支的成功体（`hit_count + 1` 在缓存层）；
    3. 在在途记录里找任务：命中时**归一后的 id 才是回出去的那个**；
    4. 成功那一路：缓存在第 2 步没命中时，按**两棵产物落点**重建 S 支（ComfyUI 那棵树
       ＋ 语音那棵树 `output_files/media_edit/txt2audio-<task_id>*`），**并附进缓存**；
       **记录在时这一支不看**；
    5. 没有在途记录且没有产物 ⇒ 404；
    6. `mediaType == "text"` ⇒ 409a；
    6b. **本仓 4-A 补的 F 支**：记录上已带 worker 终态快照 `status:"failed"`
        ⇒ **200** ＋ F 体，并按保留表的 terminal 族**清掉这条在途记录**。
        位置在 409b 之前：worker 记录今天还不在异步后端白名单里，F 必须先认出来，
        否则一律 409b；
    7. backend 不在异步能力白名单里 ⇒ 409b；
    8. 余下 ⇒ `{ok:true, task_id, status:"processing"}`。

    ★ 第 2 步的次序：缓存前置是任务口径（记录在 ⇒ P 支优先，见第 4 步）。账本那条在
    成功时会被引擎收口清掉（`keepRecord: false`），长期并存只可能是崩溃窗口里的残留
    ——那时缓存说的是"已经成功"这一份事实。
    ★ 第 8 步之后本口**不再往云端问一次**；v1 不 poll ⇒ 没有终态判词的记录就是
    processing。
    """
    if not task_id:
        return 400, invalid_request_body(TASK_ID_REQUIRED_MESSAGE)
    if WINDOWS_PATH_COLON in task_id:
        # D-10：盘符相对形态（`C:` / `C:foo` / `c:` / `Z:relative`）不是"查不到"，
        # 而是**入参语法上就不可能是一段目录名** ⇒ 400 `INVALID_REQUEST`（与空
        # task_id 同一族）。放在账本/落点之前：不读账本、不探盘，更不许落成 500。
        # `.` / `..` / 反斜杠那几格保持既有契约的 404（两条反证用例钉着）——同样不探盘。
        return 400, invalid_request_body(TASK_ID_INVALID_MESSAGE)

    cached = read_cached_success(cache, task_id)
    if cached is not None:
        return 200, cached_success_body(task_id, cached)

    records = await ledger.read_active_records()
    record = find_active_record(records, task_id)
    if record is None:
        outputs = landed_output_files(task_output_directory(output_root, task_id))
        # 语音成品不写 ComfyUI 那棵树（见 `audio_landing_files` 的 docstring）：
        # 两棵树的产物都算这条任务的（正常一次只落一棵）。
        audio_outputs = await asyncio.to_thread(
            audio_landing_files, output_root, task_id
        )
        outputs = outputs + audio_outputs
        if outputs:
            body = succeeded_body(task_id, outputs)
            attach_success_to_cache(cache, task_id, body, outputs)
            return 200, body
        return 404, not_found_body(task_id)
    if record.get("mediaType") == MEDIA_TYPE_TEXT:
        return 409, conflict_body(TEXT_TASK_ERROR)
    normalized_task_id = record.get("taskId")
    resolved_task_id = (
        normalized_task_id if isinstance(normalized_task_id, str) else task_id
    )
    # F 支（4-A 补口）：记录上已有终态失败判词 ⇒ 200 的 `ok:false` 体 ＋ 按表清账本。
    # 放在 409b 之前：worker 记录还不在异步后端白名单时，也必须先认出失败。
    failure_body = terminal_failure_body(resolved_task_id, record)
    if failure_body is not None:
        await clear_terminal_failure_record(ledger, record)
        return 200, failure_body
    if not is_async_capable_backend(record.get("backend")):
        return 409, conflict_body(SYNC_BACKEND_ERROR)
    return 200, processing_body(resolved_task_id, record_node_id(record))


# ── 路由 ────────────────────────────────────────────────────────────


def _task_read_error_response(error: Exception, context: str) -> JSONResponse:
    """任务只读口的统一错误映射；函数内 import 避免与 app 装配置环。"""
    from server.app import map_error_to_http

    mapped_status_code, _mapped_code = map_error_to_http(error)
    return error_response(
        error,
        context=context,
        retryable=is_retryable_failure(mapped_status_code, error),
    )


@router.get(TASK_QUERY_PATH)
async def generation_task_query_route(request: Request, task_id: str) -> Any:
    """`GET /api/generate/tasks/{task_id}/query`。

    状态码：200 是 GET 的**默认值**——本路由的装饰器只声明路径与方法，
    400／404／409 都从"函数体里判"出来。

    ★ 错误体的分工：404／409 用**业务对象**（统一带 `error` / `error_code`）；
    400 与一切未预期的异常走本边界自己的约定（`{code, message, retryable}`，
    本口起带第三格）。
    """
    try:
        status_code, body = await query_generation_task(
            task_id=task_id,
            ledger=_ledger(request),
            output_root=_output_root(request),
            cache=_cache(request),
        )
    except Exception as error:  # noqa: BLE001 — 统一转成 HTTP 映射
        # 缺接线（没引擎／没账本／没落点根）与账本读盘的意外都落这儿 ⇒ 500 ＋ INTERNAL_ERROR：
        # 缺的是服务端那一半，把它报成 404 会让调用方去改一个没写错的 task_id。
        #
        # 本口是**只读/幂等口**——失败体带 `retryable`。分档按 `error_response`
        # 将要用的同一张映射（`map_error_to_http`）取状态码，再用 `is_retryable_failure`
        # 判瞬态/终态；状态码与 `code` 仍由 `error_response` 定，这里只补第三格。
        # Why 函数内导入：`server/app.py` 会反向 import 本包（建 app 时装 router），
        # 模块级导入成环；调用这一刻 app 必然已装载（与 `error_response` 同一条理由）。
        return _task_read_error_response(error, "generate/tasks/query")
    return JSONResponse(status_code=status_code, content=body)


@router.get(TASK_RECORD_PATH)
async def generation_record_route(request: Request, task_id: str) -> Any:
    """`GET /api/generate/tasks/{task_id}/record`：只读在途账本记录（本仓自造）。

    这条不是完整历史口：成功终态会清账，查无记录同样回 TASK_NOT_FOUND。
    回体保留提交时 request、模型、后端与 recoveryPhase，供 agent 追溯在途执行。
    """
    try:
        records = await _ledger(request).read_active_records()
    except Exception as error:  # noqa: BLE001 — 与 query 同一错误体与 retryable 判据
        return _task_read_error_response(error, "generate/tasks/record")
    record = find_active_record(records, task_id)
    if record is None:
        return JSONResponse(
            status_code=404,
            content={
                "code": TASK_NOT_FOUND_ERROR_CODE,
                "message": TASK_NOT_FOUND_ERROR,
                "retryable": False,
            },
        )
    return record


@router.get(TASK_HISTORY_PATH)
async def generation_history_route(request: Request, task_id: str) -> Any:
    """只读终态历史；与在途 `record` 分口，查无记录同样回标准 TASK_NOT_FOUND。"""
    try:
        record = await _ledger(request).read_generation_history(task_id)
    except Exception as error:  # noqa: BLE001 — 与 query 同一错误体与 retryable 判据
        return _task_read_error_response(error, "generate/tasks/history")
    if record is None:
        return JSONResponse(
            status_code=404,
            content={
                "code": TASK_NOT_FOUND_ERROR_CODE,
                "message": TASK_NOT_FOUND_ERROR,
                "retryable": False,
            },
        )
    return record

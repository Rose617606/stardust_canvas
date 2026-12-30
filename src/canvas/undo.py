"""M9 撤销栈：每个工作区一条逆操作栈、一份变更队列、一处删除缓冲，以及撤销执行。

- `OperationStack`：每个工作区各维护一条逆操作栈，深度为 10；push 时淘汰栈底，并向 observer 发出通知。
- `MutationQueue`：同一工作区的任务按提交顺序串行；超时只拒绝本次等待，不取消已开跑的任务。
- `Trash`：负责把文件送进系统回收站；bridge 缺席时，非 production 降级成永久删除，
  production 则拒绝删除。
- `TrashBuffer`：删除先把文件改名进 `<workspace>/.stardust/trash/<uuid>/`，10 秒内可撤销，
  到期再推进回收站；启动与关闭时遍历残留，并按能力清掉资产行。
- 撤销执行器：空栈、入队失败、逐项执行与汇总，共三分支。

对外契约：op 为普通 Mapping（靠 `type` 判别）；失败体带 `ok` 与 `errorType`、
`errorMessage`、`restored`、`failed` 四格；`errorType` 可取 `empty-stack`、`expired` 与
`path-conflict` 及 `partial`，还有 `unknown`。
"""

from __future__ import annotations

import asyncio
from collections import deque
import errno
import json
import logging
import os
import shutil
import time
import urllib.error
import urllib.request
import uuid as uuid_module
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Final, Mapping, Sequence

from canvas import internal_storage
from canvas.asset_center.helpers import js_path_join

logger = logging.getLogger(__name__)

# ── 常量段 ────
# 名字与值**原样保持**，不改。

# 协议层的操作类型值。
BATCH_OP_TYPE: Final = "batch"
# 删除缓冲目录必须按平台分隔符 join——
# 不能手写 `.stardust/trash`：Windows 下应为 `.stardust\trash`（分隔符按平台）。
# 第一版本文件写的正是那个字面量，被 `test_buffer_root与entry_dir的形状` 当场抓住。
TRASH_BUFFER_DIRNAME: Final = js_path_join(
    internal_storage.WRITE_INTERNAL_DIR_NAME, "trash"
)
META_JSON_NAME: Final = internal_storage.PRIMARY_UNDO_META_JSON_NAME
META_JSON_NAMES: Final = frozenset({META_JSON_NAME})
OPERATION_STACK_DEPTH: Final = 10
# 撤销窗口 10 秒（协议值）。
DELETE_UNDO_TTL_MS: Final = 10_000
OPERATIONS_UNDO_PATH: Final = "/api/operations/undo"
# 撤销失败体的 `errorType` 取值——外部契约的一部分，五个字面量都不能变。
# 这一层只交出业务错误类型；出网状态码（expired→410 / path-conflict→409 /
# partial→207）与响应体形状由 `server/routers/undo.py` 的映射决定。
EMPTY_STACK_ERROR_TYPE: Final = "empty-stack"
EXPIRED_ERROR_TYPE: Final = "expired"
PATH_CONFLICT_ERROR_TYPE: Final = "path-conflict"
PARTIAL_ERROR_TYPE: Final = "partial"
UNKNOWN_ERROR_TYPE: Final = "unknown"

# 回收站桥接的协议值。
TRASH_ROUTE: Final = "/__main/trash"
BRIDGE_TIMEOUT_MS: Final = 10_000
STARDUST_MAIN_BRIDGE_URL_ENV: Final = "STARDUST_MAIN_BRIDGE_URL"
STARDUST_MAIN_BRIDGE_TOKEN_ENV: Final = "STARDUST_MAIN_BRIDGE_TOKEN"
NODE_ENV_ENV: Final = "NODE_ENV"
PRODUCTION_ENV_VALUE: Final = "production"

# 变更队列的协议值。
TASK_TIMEOUT_MS: Final = 5_500

# 大小写不敏感文件系统的平台集合。
CASE_INSENSITIVE_FS_PLATFORMS: Final = ("darwin", "win32")


# ── op 形状判定────────────────────────────────────


def is_batch_op(op: Mapping[str, Any]) -> bool:
    """`isBatchOp`：判断 `op.type === "batch"`。"""
    return op.get("type") == BATCH_OP_TYPE


def flatten_inverse_op(op: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """`flattenInverseOp`：batch 展开成它的子项，其余原样包成一层。"""
    return list(op.get("ops") or []) if is_batch_op(op) else [op]


def json_text(value: Any) -> str:
    """`JSON.stringify(value)` 的等价物——**只用于错误文案**。

    ⚠️ 与 `JSON.stringify` 的输出有两处差异（都只影响那句 message）：
    ① `json.dumps` 默认在分隔符后带空格，而 `JSON.stringify` 不带 ⇒ 显式用 `separators=(",", ":")`；
    ② `JSON.stringify` **不转义非 ASCII** ⇒ 采用 `ensure_ascii=False`。
    ⚠️ V8 对 `undefined` / 循环引用的处置无法模拟（同族说明见 `misc_ops.py` 的
    `JSON.parse` 那条）——本函数只吃本仓自己造出来的 op，这两类不会进来。
    """
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def workspace_key(workspace_root: str) -> str:
    """测试专用的工作区键归一——栈的查表键。

    `path.resolve(workspaceRoot)` + 按平台把大小写折成小写。**栈只有这一种键法**，
    `push` / `pop` / `peek` / `clear` / `clearAll` / `removeByUuid` 全都走它。
    """
    resolved = os.path.realpath(os.path.abspath(workspace_root))
    if os.sys.platform in CASE_INSENSITIVE_FS_PLATFORMS:
        return resolved.lower()
    return resolved


# ── 错误分类 ────
#
# 失败的机器码有两种来源：自定义异常自带的字符串 `code`，以及系统异常的
# 数值 `errno`。前者原样采用，后者先经 `errno.errorcode` 翻成名字，再统一
# 用同一张表归类；两种来源都没有或表里查不到时，一律归 `unknown`。

# 只有能明确对应的两个码进表；其余码不登记，靠调用处的 `unknown` 兜底。
_ERROR_TYPE_BY_CODE: Final[Mapping[str, str]] = {
    "ENOENT": EXPIRED_ERROR_TYPE,
    "EEXIST": PATH_CONFLICT_ERROR_TYPE,
}


def _error_code_name(error: BaseException) -> Any:
    """取出异常的机器码：鸭子类型 `code` 优先，缺失时才回退到 `OSError.errno`。

    优先级固定，目的是让分类结果只取决于异常自己声明的 `code`——若同时看
    `errno`，自带 `code` 的异常会因两处来源不一致而漂移。
    """
    code = getattr(error, "code", None)
    if code is None and isinstance(error, OSError):
        return errno.errorcode.get(error.errno)
    return code


def classify_error(error: BaseException) -> str:
    """把异常归类成撤销失败体的 `errorType`。

    判据：机器码必须为字符串才进入查表（数值 errno 先翻成名字，结果天然是字符串；
    若自定义异常给出非字符串 `code`，按无法识别处理）；查表不到与取码不到都落
    `unknown`——「未知即 unknown」属于保守方向，不冒充更具体的失败类型。
    """
    code = _error_code_name(error)
    if isinstance(code, str):
        return _ERROR_TYPE_BY_CODE.get(code, UNKNOWN_ERROR_TYPE)
    return UNKNOWN_ERROR_TYPE


_FAILURE_PATH_FIELD_BY_OP: Final[Mapping[str, str]] = {
    "rename": "to",
    "move": "to",
    "duplicate": "created",
    "delete": "originalPath",
}


def path_for_failure(op: Mapping[str, Any]) -> str:
    """失败项挂到哪条路径；未知 op 类型则抛异常。

    该异常会再次穿出 `execute_atomic` 的 catch，最终由 `undo()` 收成
    `unknown` 失败体——这条路径是外部契约，测试钉住。
    """
    op_type = op.get("type")
    field = (
        _FAILURE_PATH_FIELD_BY_OP.get(op_type) if isinstance(op_type, str) else None
    )
    if field is None:
        raise UnhandledAtomicOpTypeError(
            f"pathForFailure: unhandled atomic op type: {json_text(op)}"
        )
    return op.get(field)


class UnhandledAtomicOpTypeError(Exception):
    """遇到未知 op 类型抛出携带名字的异常；文案原样（外部契约，测试钉住）。"""


class MutationQueueTimeoutError(Exception):
    """异常名固定取 `MutationQueueTimeoutError`（并非默认的 `Error`）。"""

    name = "MutationQueueTimeoutError"


class TrashBridgeUnavailableError(Exception):
    """回收站桥缺席时抛此异常：production 下**拒绝永久删除**（文案原样，测试钉住）。"""

    code = "ENOTRASHBRIDGE"


class TrashBridgeFetchError(Exception):
    """bridge 返回非 2xx。`code` 取自响应体里的 `code`。"""

    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


# ── MutationQueue──────────────────────────────────


@dataclass
class _PendingPromotion:
    """待办表：uuid 映射到工作区根与到期定时器。"""

    workspace_root: str
    handle: asyncio.TimerHandle
    loop: asyncio.AbstractEventLoop


class MutationQueue:
    """按工作区串行执行任务的队列：同键任务排在当前链尾之后。

    链尾任务失败不影响后续任务；尾指针只在仍指向自己时才清除。
    """

    def __init__(self) -> None:
        self._chains: dict[str, asyncio.Future[Any]] = {}

    async def enqueue(self, workspace_root: str, task: Callable[[], Any]) -> Any:
        """把任务接到该工作区的链尾，返回任务结果。

        超时只拒绝本次等待（`TASK_TIMEOUT_MS`），不取消已开跑的任务：队列仍会继续
        处理后续任务。
        """
        previous = self._chains.get(workspace_root)
        chain = asyncio.ensure_future(
            self._run_after(previous, task, workspace_root)
        )
        self._chains[workspace_root] = chain
        chain.add_done_callback(
            lambda completed: self._drop_tail_if_current(workspace_root, chain)
        )
        return await chain

    async def _run_after(
        self,
        previous: asyncio.Future[Any] | None,
        task: Callable[[], Any],
        workspace_root: str,
    ) -> Any:
        """先等前一条链收口（即便失败也继续），再执行本任务。"""
        if previous is not None:
            try:
                await previous
            except BaseException:  # noqa: BLE001 —— 前一条的失败不传染
                pass
        return await self._with_timeout(task, workspace_root)

    def _drop_tail_if_current(
        self, workspace_root: str, chain: asyncio.Future[Any]
    ) -> None:
        """完成回调：仅在仍属于当前链尾时删除该键。"""
        if self._chains.get(workspace_root) is chain:
            self._chains.pop(workspace_root, None)

    @staticmethod
    async def _with_timeout(task: Callable[[], Any], workspace_root: str) -> Any:
        """在时限内等任务结果；超时只丢弃结果，不取消任务本身。

        Why 不用 `asyncio.wait_for`：它超时会 cancel 内层任务，让"改到一半"的
        文件停在半路；这里要的是"看着它跑、超时只把等待拒掉"。
        """
        running = asyncio.ensure_future(_as_future(task))
        done, _pending = await asyncio.wait({running}, timeout=TASK_TIMEOUT_MS / 1000)
        if not done:
            raise MutationQueueTimeoutError(
                f"MutationQueue task exceeded {TASK_TIMEOUT_MS}ms in workspace {workspace_root}"
            )
        return running.result()

    def active_workspaces(self) -> int:
        """当前有链的工作区数量（测试用）。"""
        return len(self._chains)


async def _as_future(task: Callable[[], Any]) -> Any:
    """`task()` 可能返回协程，也可能直接返回值（两种都接受）。"""
    result = task()
    if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
        return await result
    return result


# ── Trash──────────────────────────────────


class Trash:
    """把文件送进**系统回收站**的那座桥。

    **构造时读一次 env**：地址与令牌都配齐才启用；否则两个字段留空，并按
    `NODE_ENV` 分成两支——
    - production：**拒绝一切删除**，杜绝静默永久删除；
    - 非 production：**降级为递归强制删除**，并且只 warn 一次。

    ⚠️ 本仓库**从不设置**这两个 env ⇒ `trash_item` 只会走降级支
    （也就是该告警只在开发模式或单测下才会出现）。
    """

    def __init__(self) -> None:
        self.has_warned_no_bridge = False
        bridge_url = os.environ.get(STARDUST_MAIN_BRIDGE_URL_ENV)
        bridge_token = os.environ.get(STARDUST_MAIN_BRIDGE_TOKEN_ENV)
        self.is_production = os.environ.get(NODE_ENV_ENV) == PRODUCTION_ENV_VALUE
        if bridge_url and bridge_token:
            self.bridge_url: str | None = bridge_url
            self.bridge_token: str | None = bridge_token
            logger.info("Main bridge available at %s -- delete-to-trash enabled", bridge_url)
        else:
            self.bridge_url = None
            self.bridge_token = None
            if self.is_production:
                logger.error(
                    "%s / %s are absent in production -- delete-to-trash refuses every "
                    "delete rather than silently deleting permanently. Restart the desktop "
                    "main process to re-initialize the bridge, or supply these env vars by hand.",
                    STARDUST_MAIN_BRIDGE_URL_ENV,
                    STARDUST_MAIN_BRIDGE_TOKEN_ENV,
                )
            else:
                logger.warning(
                    "%s not set -- deletion falls back to fs.rm (permanent). This is expected "
                    "only in development or unit-test environments.",
                    STARDUST_MAIN_BRIDGE_URL_ENV,
                )

    async def trash_item(self, abs_path: str) -> None:
        """送文件进回收站的 `trashItem`。"""
        if not self.bridge_url or not self.bridge_token:
            if self.is_production:
                raise TrashBridgeUnavailableError(
                    "main bridge unavailable; refusing to permanently delete (set "
                    f"{STARDUST_MAIN_BRIDGE_URL_ENV}/{STARDUST_MAIN_BRIDGE_TOKEN_ENV}, or restart "
                    "Electron main to re-init the bridge)"
                )
            if not self.has_warned_no_bridge:
                logger.warning(
                    "[gw-trash] bridge is unavailable; falls back to fs.rm (later calls "
                    "silenced) path=%s",
                    abs_path,
                )
                self.has_warned_no_bridge = True
            await asyncio.to_thread(_remove_tree_force, abs_path)
            return

        response = await self.bridge_fetch(TRASH_ROUTE, {"path": abs_path})
        if response["ok"]:
            return
        detail = _safe_read_error_body(response)
        message = (
            f"[trash] bridge {TRASH_ROUTE} failed: {response['status']} "
            f"{response['statusText']}"
        )
        if detail.get("error"):
            message += f" -- {detail['error']}"
        raise TrashBridgeFetchError(message, detail.get("code"))


    async def bridge_fetch(self, route: str, body: Mapping[str, Any]) -> dict[str, Any]:
        """`bridgeFetch`。

        ⚠️ **代理语义存在差异（尚未真跑核对）**：裸 `fetch`（**不读** `HTTP(S)_PROXY`），
        本文件则用 `urllib.request.urlopen`（**会读** `HTTP(S)_PROXY`）。同族说明见
        `misc_ops.py` 里 yt-dlp `b10` 那条。**本仓走不到这里**（没有 bridge env），
        故该差异**从未真跑过**。
        """
        url = f"{self.bridge_url}{route}"
        payload = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=payload,
            headers={
                "content-type": "application/json",
                "authorization": f"Bearer {self.bridge_token}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=BRIDGE_TIMEOUT_MS / 1000
            ) as response:
                return {
                    "ok": 200 <= response.status < 300,
                    "status": response.status,
                    "statusText": response.reason,
                    "text": response.read().decode("utf-8", "replace"),
                }
        except urllib.error.HTTPError as error:
            return {
                "ok": False,
                "status": error.code,
                "statusText": error.reason,
                "text": error.read().decode("utf-8", "replace"),
            }


def _safe_read_error_body(response: Mapping[str, Any]) -> dict[str, Any]:
    """读取错误体：空体 → `{error: ""}`；JSON → 取 `error`/`code`；否则按整段文本处理。

    ⚠️ 响应体已在 `bridge_fetch` 里读完，本函数只经手字符串：JSON 解析失败时回
    `{error: text}`；文本本身为空则回 `{error: ""}`。第二层读取异常在此没有对象。
    """
    text = response.get("text") or ""
    if not text:
        return {"error": ""}
    try:
        parsed = json.loads(text)
    except ValueError:
        return {"error": text}
    if not isinstance(parsed, Mapping):
        return {"error": text}
    error_text = parsed.get("error")
    return {
        "error": error_text if isinstance(error_text, str) else text,
        "code": parsed.get("code") if isinstance(parsed.get("code"), str) else None,
    }


def _remove_tree_force(path_value: str) -> None:
    """`fs.rm` 的等价物，参数取 `recursive` 与 `force`——目录递归删、文件直接删、**不存在不算错**。

    `ignore_errors=True` 继承 force 的语义（force 会吞掉 ENOENT；
    Python 侧的 `rmtree` 遇到"文件不是目录"会另抛 `NotADirectoryError`，所以要分两支）。
    """
    target = Path(path_value)
    try:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target, ignore_errors=True)
        else:
            target.unlink(missing_ok=True)
    except OSError:
        # `force: true` 的语义是"删不掉也别抛"（平台只在 force 为假时抛 ENOENT，
        # 其余错误照抛）。这里收窄到"路径已经不在"，其余仍往上抛。
        if target.exists():
            raise


# ── OperationStack────────────────────────────────


class OperationStack:
    """每个工作区各维护一条逆操作栈，深度为 `OPERATION_STACK_DEPTH`。

    `push` 会同步完成"淘汰栈底 → 追加新项"，其间不让出事件循环：并发的 pop 看不到
    旧栈顶回魂。
    """

    def __init__(self) -> None:
        self._stacks: dict[str, deque[Mapping[str, Any]]] = {}
        self.on_evicted_from_bottom: Callable[[Mapping[str, Any]], None] | None = None

    def set_eviction_observer(
        self, observer: Callable[[Mapping[str, Any]], None] | None
    ) -> None:
        """安装或摘除淘汰观察者；`None` 表示不回调。"""
        self.on_evicted_from_bottom = observer

    @staticmethod
    def _is_skipped_delete(op: Mapping[str, Any], skip_uuid: str | None) -> bool:
        return bool(skip_uuid) and op.get("type") == "delete" and op.get("uuid") == skip_uuid

    def notify_eviction(
        self, op: Mapping[str, Any], skip_uuid: str | None = None
    ) -> None:
        """batch 展开后逐个通知观察者；`skip_uuid` 跳过对应的 delete 子项。"""
        observer = self.on_evicted_from_bottom
        if observer is None:
            return
        for child in flatten_inverse_op(op):
            if self._is_skipped_delete(child, skip_uuid):
                continue
            observer(child)

    def push(self, workspace_root: str, op: Mapping[str, Any]) -> None:
        """压入栈；达到满深度时先淘汰最旧一项，并同步发出通知。"""
        key = workspace_key(workspace_root)
        stack = self._stacks.get(key)
        if stack is None:
            stack = deque()
            self._stacks[key] = stack
        if len(stack) >= OPERATION_STACK_DEPTH:
            self.notify_eviction(stack.popleft())
        stack.append(op)

    def pop(self, workspace_root: str) -> Mapping[str, Any] | None:
        """弹出栈顶；空栈或键不存在时回 `None`（不抛错）。"""
        stack = self._stacks.get(workspace_key(workspace_root))
        return stack.pop() if stack else None

    def peek(self, workspace_root: str) -> Mapping[str, Any] | None:
        """查看栈顶但不弹出；空栈回 `None`。"""
        stack = self._stacks.get(workspace_key(workspace_root))
        return stack[-1] if stack else None

    @staticmethod
    def _holds_delete_uuid(op: Mapping[str, Any], uuid: str) -> bool:
        """判断该项是否包含指定 uuid 的 delete（batch 则看子项）。"""
        if is_batch_op(op):
            return any(
                child.get("type") == "delete" and child.get("uuid") == uuid
                for child in op.get("ops") or []
            )
        return op.get("type") == "delete" and op.get("uuid") == uuid

    def remove_by_uuid(self, workspace_root: str, uuid: str) -> bool:
        """移除包含指定 delete uuid 的那一项；batch 命中时整包移除，并通知其余子项。"""
        stack = self._stacks.get(workspace_key(workspace_root))
        if stack is None:
            return False
        for index, candidate in enumerate(stack):
            if not self._holds_delete_uuid(candidate, uuid):
                continue
            removed = stack[index]
            del stack[index]
            if is_batch_op(removed):
                self.notify_eviction(removed, uuid)
            return True
        return False

    def clear(self, workspace_root: str) -> None:
        """清空单个工作区的栈；存在观察者时逐项通知。"""
        key = workspace_key(workspace_root)
        stack = self._stacks.get(key)
        if not stack:
            return
        if self.on_evicted_from_bottom is not None:
            for op in list(stack):
                self.notify_eviction(op)
        self._stacks.pop(key, None)

    def clear_all(self) -> None:
        """清空全部工作区的栈；存在观察者时逐项通知。"""
        if self.on_evicted_from_bottom is not None:
            for stack in self._stacks.values():
                for op in stack:
                    self.notify_eviction(op)
        self._stacks.clear()

    def size(self, workspace_root: str) -> int:
        """指定工作区栈的深度（测试用）。"""
        return len(self._stacks.get(workspace_key(workspace_root)) or [])


# ── 缓冲条目的盘上两步（Why 合并见各函数）─────────────────────────────


def _move_into_buffer(
    original_path: str, buffered_path: str, meta_path: str, meta_text: str
) -> None:
    """把文件改名进缓冲并写 meta（盘上两步动作用一支承载）。

    合并的理由：这两步之间没有 await，收进一次 `to_thread` 既不新增取消点，
    又保住了「先 replace 成功、后写 meta；replace 失败则原样抛出」的次序。
    """
    os.replace(original_path, buffered_path)
    Path(meta_path).write_text(meta_text, encoding="utf-8")


def _restore_from_buffer(
    buffered_path: str, original_path: str, entry_dir: str
) -> None:
    """从缓冲改名回去并收条目目录（盘上两步动作合并）。

    理由同上：两步之间没有 await；合并既保次序，也不新增取消点。
    """
    os.replace(buffered_path, original_path)
    shutil.rmtree(entry_dir, ignore_errors=True)


# ── TrashBuffer────────────────────────────


class TrashBuffer:
    """10 秒"删除缓冲"：

    删除发生时，文件先**改名**移入 `<workspace>/.stardust/trash/<uuid>/<basename>`，再写
    `.stardust-meta.json`，并排一个 10 秒的定时器；10 秒内撤销就改名回去（`restore`），
    到期则把文件推进**系统回收站**（`promote`）。

    `workspace` / `assets` 两个构造入参都标了 `@Optional()`，本文件走的是
    **未注入的那一支**（工作区/资产存储均未注入）——见模块 docstring 的注入面说明。
    """

    def __init__(
        self,
        trash: Trash | None = None,
        workspace: Any = None,
        assets: Any = None,
    ) -> None:
        self.trash = trash if trash is not None else Trash()
        self.workspace = workspace
        self.assets = assets
        self.pending: dict[str, _PendingPromotion] = {}
        # 观察者默认未安装；安装后 promote 末行才会回调。
        self.observer: Callable[[str, str], None] | None = None

    async def on_module_init(self) -> None:
        """启动时扫一遍残留：fire-and-forget，失败仅告警。"""
        if self.workspace is None:
            return
        workspace_root = _base_dir(self.workspace)
        try:
            await self.scan_residuals(workspace_root)
        except Exception as error:  # noqa: BLE001 —— 失败只告警
            logger.warning("[trash-buffer] startup scanResiduals failed: %s", error)

    async def on_application_shutdown(self) -> None:
        """关闭时扫残留并 await：确保文件真的进入回收站。"""
        if self.workspace is None:
            return
        workspace_root = _base_dir(self.workspace)
        try:
            await self.scan_residuals(workspace_root)
        except Exception as error:  # noqa: BLE001
            logger.warning("[trash-buffer] shutdown scanResiduals failed: %s", error)

    def set_promotion_observer(
        self, observer: Callable[[str, str], None] | None
    ) -> None:
        """安装或摘除推进观察者；`None` 表示不回调。"""
        self.observer = observer

    def _cancel_pending(self, uuid: str) -> None:
        """移除该条目的定时器与内存记录（不存在时什么也不做）。"""
        pending = self.pending.pop(uuid, None)
        if pending is not None:
            pending.handle.cancel()

    async def _try_soft_delete(self, workspace_root: str, original_path: str) -> None:
        """资产存储具备软删能力时打上软删标记；失败仅告警，文件移动照常继续。"""
        if self.assets is None or not hasattr(self.assets, "soft_delete"):
            return
        rel = os.path.relpath(original_path, workspace_root).replace(os.sep, "/")
        try:
            await _maybe_await(self.assets.soft_delete(rel))
        except Exception as error:  # noqa: BLE001 —— 软删失败不阻断缓冲
            logger.warning(
                "[trash-buffer] softDelete failed for %s; continuing with file move "
                "(Tier 1 grace will eventually purge): %s",
                rel,
                error,
            )

    async def _try_clear_soft_delete(
        self, workspace_root: str, original_path: str
    ) -> None:
        """撤销时清除软删标记；失败仅告警，文件改名恢复照常继续。"""
        if self.assets is None or not hasattr(self.assets, "clear_soft_delete"):
            return
        rel = os.path.relpath(original_path, workspace_root).replace(os.sep, "/")
        try:
            await _maybe_await(self.assets.clear_soft_delete(rel))
        except Exception as error:  # noqa: BLE001 —— 清标记失败不阻断恢复
            logger.warning(
                "[trash-buffer] clearSoftDelete failed for %s; continuing with file "
                "restore (chokidar add will trigger fresh enrol with new asset_id): %s",
                rel,
                error,
            )

    async def _try_hard_delete_soft_deleted(self, uuid: str) -> None:
        """资产存储具备批量硬删能力时，顺带清掉早已过期的软删行；失败仅告警。"""
        if self.assets is None or not hasattr(
            self.assets, "hard_delete_soft_deleted_before"
        ):
            return
        cutoff = int(time.time() * 1000) - DELETE_UNDO_TTL_MS + 1000
        try:
            await _maybe_await(self.assets.hard_delete_soft_deleted_before(cutoff))
        except Exception as error:  # noqa: BLE001 —— 清旧行失败不阻断推进回收站
            logger.warning(
                "[trash-buffer] hardDeleteSoftDeletedBefore failed for uuid=%s: %s -- "
                "continuing with file promote (next scanResiduals or reconcile will "
                "catch the orphan row)",
                uuid,
                error,
            )

    async def _promote_entry_files(
        self, uuid: str, entry_dir: str
    ) -> tuple[bool, str | None, str | None]:
        """读取 meta 与缓冲文件名，然后把缓冲文件推进回收站。

        返回三元组 (是否已离开本地, originalPath, bufferedPath)；推进失败时首格为 False。
        读 meta 必须先于调用方收条目目录。
        """
        original_path = await asyncio.to_thread(_read_original_path_from_meta, entry_dir)
        buffered_path = await self.find_buffered_file(entry_dir)
        if buffered_path is None:
            return True, original_path, None
        try:
            await self.trash.trash_item(buffered_path)
        except Exception as error:  # noqa: BLE001 —— 推进失败保留条目，仅记录
            logger.error(
                "[trash-buffer] shell.trashItem invocation error (uuid=%s): %s", uuid, error
            )
            return False, original_path, buffered_path
        return True, original_path, buffered_path

    async def _remove_entry_directory(self, entry_dir: str) -> None:
        """收掉条目目录（盘上递归删除交给线程，不占用事件循环）。"""
        await asyncio.to_thread(shutil.rmtree, entry_dir, ignore_errors=True)

    async def _promote_residual_entry(
        self, workspace_root: str, uuid: str, entry_dir: str
    ) -> None:
        """处理一个残留条目：推进回收站 → 按能力清资产行 → 全部成功才收目录。"""
        buffered_path = await self.find_buffered_file(entry_dir)
        try:
            original_path = await asyncio.to_thread(
                _read_original_path_from_meta, entry_dir
            )
        except Exception as error:  # noqa: BLE001 —— 读 meta 失败只降级，不阻断遍历
            logger.warning(
                "[trash-buffer] failed to read originalPath from meta (uuid=%s): %s",
                uuid,
                error,
            )
            original_path = None
        if buffered_path is not None:
            try:
                await self.trash.trash_item(buffered_path)
            except Exception as error:  # noqa: BLE001 —— 推不进回收站就保留条目
                logger.error(
                    "[trash-buffer] promoting residual entry failed (uuid=%s): %s", uuid, error
                )
                return
        row_purged = False
        try:
            row_purged = await self._purge_asset_row_after_promote(
                workspace_root, uuid, original_path, buffered_path
            )
        except Exception as error:  # noqa: BLE001 —— 清行失败不阻断遍历
            logger.warning(
                "[trash-buffer] asset row purge failed after promoting residual "
                "(uuid=%s): %s -- the entry directory stays as next scan's retry target",
                uuid,
                error,
            )
        if row_purged:
            await self._remove_entry_directory(entry_dir)

    async def buffer_delete(self, workspace_root: str, original_path: str) -> str:
        """把文件改名进缓冲、排 10 秒定时器并回 uuid。

        缓冲失败会直接抛，不降级成永久删：文件留在原处，由调用方收到错误。
        """
        entry_uuid = str(uuid_module.uuid4())
        entry_dir = self.entry_dir_for(workspace_root, entry_uuid)
        # 盘上动作先挪线程；目录建好后不再参与后续取消点。
        await asyncio.to_thread(Path(entry_dir).mkdir, parents=True, exist_ok=True)

        await self._try_soft_delete(workspace_root, original_path)

        buffered_basename = _js_basename(original_path)
        buffered_path = js_path_join(entry_dir, buffered_basename)
        meta = {
            "originalPath": original_path,
            "uuid": entry_uuid,
            "deletedAt": int(time.time() * 1000),
        }
        # 改名与 meta 写合成一次线程跳：不新增取消点，也保住"改名成功才写 meta"。
        await asyncio.to_thread(
            _move_into_buffer,
            original_path,
            buffered_path,
            js_path_join(entry_dir, META_JSON_NAME),
            json_text(meta),
        )

        loop = asyncio.get_running_loop()
        handle = loop.call_later(
            DELETE_UNDO_TTL_MS / 1000,
            self._schedule_promotion,
            workspace_root,
            entry_uuid,
        )
        self.pending[entry_uuid] = _PendingPromotion(
            workspace_root=workspace_root, handle=handle, loop=loop
        )
        return entry_uuid

    async def restore(self, workspace_root: str, uuid: str, original_path: str) -> None:
        """撤销删除：取消定时器 → 清软删标记 → 文件改名回去 → 收条目目录。

        非幂等：条目若已被推进回收站，改名会抛 ENOENT，由调用方按 expired 处理。
        """
        self._cancel_pending(uuid)
        await self._try_clear_soft_delete(workspace_root, original_path)
        entry_dir = self.entry_dir_for(workspace_root, uuid)
        buffered_path = js_path_join(entry_dir, _js_basename(original_path))
        # 改名与收目录合成一次线程跳：保持"replace 成功才收目录"的次序。
        await asyncio.to_thread(
            _restore_from_buffer, buffered_path, original_path, entry_dir
        )

    async def promote(self, workspace_root: str, uuid: str) -> None:
        """将缓冲文件推进系统回收站；成功后再按能力清资产行并收条目目录。"""
        self._cancel_pending(uuid)
        entry_dir = self.entry_dir_for(workspace_root, uuid)

        await self._try_hard_delete_soft_deleted(uuid)
        trash_ok, original_path, buffered_path = await self._promote_entry_files(
            uuid, entry_dir
        )
        if trash_ok:
            row_purged = await self._purge_asset_row_after_promote(
                workspace_root, uuid, original_path, buffered_path
            )
            if row_purged:
                await self._remove_entry_directory(entry_dir)
        if self.observer is not None:
            self.observer(workspace_root, uuid)

    async def _purge_asset_row_after_promote(
        self,
        workspace_root: str,
        uuid: str,
        original_path: str | None,
        buffered_path: str | None,
    ) -> bool:
        """文件进回收站之后，把资产行**硬删**（`delete_row_by_path`）。

        `promote` 与 `scanResiduals` **走的是同一格**（后者不经过前者：它自带
        trash→rmtree 循环），`originalPath` 由调用方在条目目录被 rmtree 前读好传进来。

        Why 选择清行而不用软删：本仓 `Vault` 没有那套软删三件
        （`softDelete` / `clearSoftDelete` / `hardDeleteSoftDeletedBefore`）——
        定案为"promote 后清行"，不引入软删表。

        ★ 返回值充当**调用方的 rmtree 判据**（核对后补回）：
        `True` = 行已清 / 无需清（无资产存储、无此口、查无此行）⇒ 条目目录可收；
        `False` = 清行失败 ⇒ 调用方**不得 rmtree**，条目目录必须保留（文件已经离开，
        只剩 meta），充当下一次 `scanResiduals` 的重试靶子。旧形状"先 rmtree 后清行"
        会使失败日志中"下一轮 scanResiduals 会兜住孤儿行"这句话失真：
        目录都不在了，遍历自然无靶；`reconcile` 又只标 missing、不删行。
        """
        if self.assets is None or not hasattr(self.assets, "delete_row_by_path"):
            return True  # 能力守卫：没绑 vault / 资产存储没有这个口 ⇒ 保持绑定前的行为
        rel = _relative_path_for_row_purge(original_path, buffered_path, workspace_root)
        if rel is None:
            # 条目目录已经被更早的一次 promote 收掉（双触发），或 meta 与缓冲文件都不在。
            logger.debug(
                "[trash-buffer] row purge skipped on promote (uuid=%s): neither meta nor a "
                "buffered file remains to derive the workspace-relative path",
                uuid,
            )
            return True
        try:
            # Why to_thread：`Vault.delete_row_by_path` 是同步 SQLite 写
            # （`busy_timeout=5000`）——直调会在库被占时卡住全站唯一的事件循环至多
            # 5 秒；跨线程串行化由 vault_store 的 RLock + `check_same_thread=False`
            # 承担（同族做法：`file_ops.py` 的 `_delete_row_by_api` 走同一形态）。
            # 鸭子类型口也可能回 awaitable ⇒ 交给 `_maybe_await` 收尾。
            purge_result = await asyncio.to_thread(self.assets.delete_row_by_path, rel)
            deleted = await _maybe_await(purge_result)
        except Exception as error:  # noqa: BLE001 —— 清行失败不许让 promote 失败
            logger.warning(
                "[trash-buffer] deleteRowByPath failed for %s after promote: %s -- "
                "keeping entry directory (uuid=%s) as the retry target for the next "
                "scanResiduals (row stays until then)",
                rel,
                error,
                uuid,
            )
            return False
        if not deleted:
            logger.debug(
                "[trash-buffer] no asset row needs purge at %s (uuid=%s) — it is already gone "
                "or was never enrolled",
                rel,
                uuid,
            )
        return True

    async def cancel_all_for_workspace(self, workspace_root: str) -> None:
        """依次把该工作区所有待推进条目推入回收站。"""
        targets = [
            uuid
            for uuid, info in self.pending.items()
            if info.workspace_root == workspace_root
        ]
        for uuid in targets:
            await self.promote(workspace_root, uuid)

    async def scan_residuals(self, workspace_root: str) -> None:
        """扫描 `.stardust/trash/*` 下的残留条目，逐个推进回收站。

        不读内存 `pending`：文件系统才是事实来源。
        """
        # 残留清理不是"读逻辑文件"：崩溃后留下的条目还在写目录的 trash 里。
        trash_dir = Path(workspace_root) / internal_storage.internal_relative_subpath(
            "trash"
        )
        try:
            entries = await asyncio.to_thread(
                lambda: sorted(os.listdir(str(trash_dir)))
            )
        except OSError as error:
            if error.errno == errno.ENOENT:
                return
            raise
        for uuid in entries:
            entry_dir = js_path_join(str(trash_dir), uuid)
            try:
                is_directory = await asyncio.to_thread(Path(entry_dir).is_dir)
            except OSError:
                is_directory = False
            if is_directory:
                await self._promote_residual_entry(workspace_root, uuid, entry_dir)

    async def find_buffered_file(self, entry_dir: str) -> str | None:
        """条目目录里第一个非 meta 的名字。

        正常时每个条目目录只有两个文件（缓冲文件 + `.stardust-meta.json`）；这里防御式遍历
        是为了容忍"有人（或以后扩展）多丢了一个兄弟文件"——那时推**第一个**非 meta 的。
        """
        try:
            entries = await asyncio.to_thread(lambda: sorted(os.listdir(entry_dir)))
        except OSError:
            return None
        for name in entries:
            if name not in META_JSON_NAMES:
                return js_path_join(entry_dir, name)
        return None

    def buffer_root_for(self, workspace_root: str) -> str:
        """工作区缓冲根目录（由 `workspaceRoot + TRASH_BUFFER_DIRNAME` 组成）。"""
        return js_path_join(workspace_root, TRASH_BUFFER_DIRNAME)

    def entry_dir_for(self, workspace_root: str, uuid: str) -> str:
        """单个缓冲条目所在的目录。"""
        return js_path_join(self.buffer_root_for(workspace_root), uuid)

    def pending_count(self) -> int:
        """等待推进的条目数量（测试用）。"""
        return len(self.pending)

    def _schedule_promotion(self, workspace_root: str, uuid: str) -> None:
        """定时器到点后启动一个协程推进该条目，并在此处收掉异常。

        Why 单独一支：`call_later` 只收同步回调，协程必须在同一 loop 上起成任务；
        异常必须在这里收掉，否则会留下没人 await 的 task。
        """

        async def run() -> None:
            try:
                await self.promote(workspace_root, uuid)
            except Exception as error:  # noqa: BLE001 —— 逐条错误回调
                logger.error(
                    "[trash-buffer] automatic promotion error (uuid=%s): %s", uuid, error
                )

        asyncio.ensure_future(run())


async def _maybe_await(value: Any) -> Any:
    """`await` 一个未必是 awaitable 的对象（`assets.*` 是鸭子类型接口，同步或异步都可能）。"""
    if asyncio.iscoroutine(value) or isinstance(value, asyncio.Future):
        return await value
    return value


def _base_dir(workspace: Any) -> str:
    """取出注入对象的 base_dir；缺省时回落到 workspace_dir。"""
    return str(getattr(workspace, "base_dir", None) or getattr(workspace, "workspace_dir"))


def _js_basename(path_value: str) -> str:
    """`path.basename` 的等价物。

    Why 不采用 `os.path.basename`：win32 上两者处理 `\\` 的方式**基本一致**，而 POSIX 下
    这套实现只认 `/`，结果同样与它一致。
    ⚠️ 真正的差异落在**平台**：`path` 会按 `process.platform` 选实现，本进程
    就是那个平台，所以行为一致。**未做差分真跑**。
    """
    trimmed = path_value.rstrip("/\\") if path_value.rstrip("/\\") else path_value
    for separator in ("\\", "/"):
        if separator in trimmed:
            trimmed = trimmed[trimmed.rindex(separator) + 1 :]
    return trimmed


def _read_original_path_from_meta(entry_dir: str) -> str | None:
    """从条目的 `.stardust-meta.json` 里读回 `originalPath`。

    Why 要读盘：`promote` 有两条入口——10 秒定时器，以及 `scanResiduals`/`cancelAllForWorkspace`
    ——后者在进程重启后运行，内存 `pending` 里**没有**这条记录；`scanResiduals` 的
    docstring 也表达了同一意思：文件系统才是事实出处。
    读不到或解析不了时回 `None`，由调用方走"只知 basename"的降级支。
    """
    try:
        raw = Path(js_path_join(entry_dir, META_JSON_NAME)).read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, Mapping):
        return None
    original = parsed.get("originalPath")
    return original if isinstance(original, str) and original else None


def _relative_path_for_row_purge(
    original_path: str | None, buffered_path: str | None, workspace_root: str
) -> str | None:
    """清行所用的 **POSIX 相对工作区**路径：优先取 meta 的 `originalPath`。

    降级支手里只有**缓冲文件名**：条目目录里仅存 `<basename>`，目录信息只写在 meta 里
    ——所以它只对"文件就在工作区根下"这一格正确。清错了也不会误伤别的行：
    `delete_row_by_path` **按路径精确匹配**，查不到便回假。于是降级比"什么都不做"
    更接近目标，代价也有界。
    """
    if original_path:
        return _to_relative(original_path, workspace_root) or None
    if buffered_path:
        return _js_basename(buffered_path) or None
    return None


# ── 撤销执行器 ────────────────────────────────


class Undo:
    """撤销执行器——对应 `POST /api/operations/undo` 的那个方法。

    构造器接收五个注入：`workspace` / `stack` / `trashBuffer` / `queue` / `assets`。
    本仓只在 `undo()` 里读一次 `workspace`（工作区根目录），所以它由**调用方**
    传入 `workspace_root`（路由从 `app.state.canvas_service` 取）——这是有意的接口差异。
    """

    def __init__(
        self,
        stack: OperationStack,
        queue: MutationQueue,
        trash_buffer: TrashBuffer,
    ) -> None:
        self.stack = stack
        self.queue = queue
        self.trash_buffer = trash_buffer

    async def undo(self, workspace_root: str) -> dict[str, Any]:
        """`undo`——共三段：空栈、入队失败与汇总。

        - **空栈**：回 `{ok:false, errorType:"empty-stack"}`；由 HTTP 层翻成 409
          （模块 docstring 的契约更正里有说明）。
        - **入队拒绝**（`MutationQueue` 超时也归此）：`{ok:false, errorType:"unknown", errorMessage}`
        - **其余情况**：交汇总处理
        """
        op = self.stack.pop(workspace_root)
        if not op:
            return {"ok": False, "errorType": EMPTY_STACK_ERROR_TYPE}

        result: dict[str, Any]
        try:
            result = await self.queue.enqueue(
                workspace_root, lambda: self.execute(workspace_root, op)
            )
        except Exception as error:  # noqa: BLE001 —— 失败收进 unknown
            message = str(error)
            logger.warning(
                "[undo] %s execution rejected outside per-child handlers: %s",
                op.get("type"),
                message,
            )
            return {"ok": False, "errorType": UNKNOWN_ERROR_TYPE, "errorMessage": message}

        return self.summarize(op, result)

    async def execute(
        self, workspace_root: str, op: Mapping[str, Any]
    ) -> dict[str, list[Any]]:
        """`execute`：batch 扇出为按顺序的原子执行，并拼接结果。

        **从不抛**（每个子项自身的错误都被 `executeAtomic` 收进 `failed`）——本函数 docstring 明写。
        例外是 `path_for_failure`：该异常会从 `executeAtomic` 的 `catch` 里再次抛出。
        """
        if is_batch_op(op):
            merged: dict[str, list[Any]] = {"restored": [], "failed": []}
            for child in op.get("ops") or []:
                child_result = await self.execute_atomic(workspace_root, child)
                merged["restored"].extend(child_result["restored"])
                merged["failed"].extend(child_result["failed"])
            return merged
        return await self.execute_atomic(workspace_root, op)

    async def execute_atomic(
        self, workspace_root: str, op: Mapping[str, Any]
    ) -> dict[str, list[Any]]:
        """`executeAtomic`：四种逆操作加一个穷尽兜底。

        | 类型 | 逆操作 |
        |---|---|
        | `rename` / `move` | 用 `fs.rename` 把 `op.from` 改名为 `op.to`，产出 `restored:[op.to]` |
        | `duplicate` | 调 `assets.deleteByApi(rel(created))`（失败只 warn），再 `fs.rm` 掉 `op.created`（force） |
        | `delete` | 交给 `trashBuffer.restore`，参数为 `workspaceRoot`、`uuid`、`originalPath` |
        | 其余 | 抛出 `unhandled atomic op type`（本函数的 catch 会收成一项 `failed`） |

        ⚠️ **`fs.rename` 的覆盖语义**：win32 上的平台 `fs.rename` 走
        `MoveFileEx(MOVEFILE_REPLACE_EXISTING)`，**目标已存在就直接覆盖**；而 Python 的 `os.rename`
        在 Windows 上遇到已存在的目标会抛 `FileExistsError` ⇒ 这里只能改用 `os.replace`。
        同族做法：`text_versions.py` 的 `materialize`（Why 注释是同一句）。
        """
        try:
            op_type = op.get("type")
            if op_type in ("rename", "move"):
                await asyncio.to_thread(os.replace, op.get("from"), op.get("to"))
                return {"restored": [op.get("to")], "failed": []}
            if op_type == "duplicate":
                created = op.get("created")
                rel_created = _to_relative(created, workspace_root)
                try:
                    await _delete_asset_by_api(workspace_root, rel_created)
                except Exception as error:  # noqa: BLE001 —— 失败只告警后**继续**
                    logger.warning(
                        "[undo] duplicate path: deleteByApi call failed (%s): %s — proceeding "
                        "to fs.rm; chokidar reconciles via Tier 1 grace",
                        rel_created,
                        error,
                    )
                await asyncio.to_thread(_remove_tree_force, created)
                return {"restored": [created], "failed": []}
            if op_type == "delete":
                await self.trash_buffer.restore(
                    workspace_root, op.get("uuid"), op.get("originalPath")
                )
                return {"restored": [op.get("originalPath")], "failed": []}
            raise UnhandledAtomicOpTypeError(
                f"unhandled atomic op type: {json_text(op)}"
            )
        except Exception as error:  # noqa: BLE001 —— 失败收进 failed
            reason = str(error)
            error_type = classify_error(error)
            logger.warning(
                "[undo] %s inverse failed (errorType=%s): %s",
                op.get("type"),
                error_type,
                reason,
            )
            # ⚠️ `path_for_failure` 可能**在这条 catch 里再抛**（未知类型）——这是有意行为，保持。
            return {
                "restored": [],
                "failed": [
                    {
                        "path": path_for_failure(op),
                        "reason": reason,
                        "errorType": error_type,
                    }
                ],
            }

    def summarize(
        self, op: Mapping[str, Any], result: Mapping[str, list[Any]]
    ) -> dict[str, Any]:
        """汇总——三分支把内部结果翻译成出网形状。

        1. `failed` 空 → `{ok:true, restored}`
        2. `restored` 为空 → 视为"全失败"：原子 op 维持**批处理前的形状**（`errorType` 与
           `errorMessage`，**不含 `failed[]`**，以免老客户端意外）；batch op 取**第一个子项的**
           `errorType`，并把完整的 `failed[]`（只有 `path`/`reason` 两个键）交给 toast 枚举
        3. 其余 → `errorType:"partial"`，同时给出 `restored` 与 `failed`

        ⚠️ `first?.errorType ?? "unknown"`：`??` 仅拦截 `null`/`undefined`——
        若写成 `or`，**空串**也会被吞掉。真跑钉过：`errorType: ""` 输出的正是 **`""`**（并非 `"unknown"`）。

        ⚠️ `first?.reason` 缺席时结果为 `errorMessage: undefined`，而 **`JSON.stringify` 会把
        `undefined` 的键整体丢掉**（缺键与 `null` 都读作 `undefined`）
        ⇒ 本文件**不落这个键**（真跑：`{path,errorType}` 三项都缺 `reason` 时输出中没有
        `errorMessage`）。Python 侧无法区分"缺键"与"值为 `None`"，两者都按 `undefined` 处理——
        这一处是已知差异。
        """
        failed = result.get("failed") or []
        restored = result.get("restored") or []
        if not failed:
            return {"ok": True, "restored": restored}
        if not restored:
            first: Mapping[str, Any] = failed[0]
            error_type = first.get("errorType")
            error_type = UNKNOWN_ERROR_TYPE if error_type is None else error_type
            error_message = first.get("reason")
            body: dict[str, Any] = {"ok": False, "errorType": error_type}
            if error_message is not None:
                body["errorMessage"] = error_message
            if is_batch_op(op):
                body["failed"] = [
                    {"path": item.get("path"), "reason": item.get("reason")}
                    for item in failed
                ]
            return body
        return {
            "ok": False,
            "errorType": PARTIAL_ERROR_TYPE,
            "restored": restored,
            "failed": [
                {"path": item.get("path"), "reason": item.get("reason")}
                for item in failed
            ],
        }


# ── 资产存储口：`assets`（资产域服务）与相对路径 ──────────────────────


async def _delete_asset_by_api(workspace_root: str, rel_path: str) -> None:
    """资产域服务删除入口的**半边**。


    **对应到哪**：`vault.repo.deleteByPath(relPath)` —— 本仓对应物是
    `file_ops._vault_delete_by_path`（已实现、已入库、已核过）。
    **尚未对应的三段**：`sweepExpiredEchoes` / `cancelPendingDeletion` / `expectUnlink` ——
    三段都挂在 **chokidar 目录监听器**那一族的账上（"回声"去重、挂起的延迟删、预期 unlink），
    本仓没有目录监听器。**这并非漏项。**
    """
    from canvas.file_ops import _vault_delete_by_path

    vault = _vault_for_undo()
    if vault is None:
        logger.warning(
            "deleteByApi skipped row purge: vault init failed (%s): vault not wired",
            rel_path,
        )
        return
    # Why 挪线程：`delete_row_by_path` 是同步 SQLite 写（busy_timeout 5s），
    # 直调会在库被占时卡住事件循环至多 5 秒（与 `_delete_row_by_api` 同口径）。
    await asyncio.to_thread(_vault_delete_by_path, vault, rel_path)


def _vault_for_undo() -> Any:
    """撤销这一侧要用的那个 `Vault`。

    Why 需要间接层：本模块**不允许在导入期 import `Canvas`**（`file_ops.py`
    早已导入 `Canvas`，反向再导一次会拉起整条画布服务链）。
    真正的绑定由路由在请求期注入（`set_undo_vault`）。**未绑定即回 `None`**，
    调用点按"vault 起不来 → 仅 warn、不抛"那一支处理。
    """
    return _undo_vault


_undo_vault: Any = None


def set_undo_vault(vault: Any) -> None:
    """把工作区那个 `Vault` 绑定到撤销这一侧（**幂等**，路由每次请求都会绑一次）。

    ★：同一份 `vault` 同时绑定到进程级的 `trash_buffer.assets`
    ——构造注入（`@Optional()`）过去承担的就是这件事：让同一个资产服务实例
    既服务撤销执行、又服务删除缓冲；本仓没有 DI 容器，
    这两条路只能取这**一个**进程级口。
    绑定完成后：软删两处交给能力守卫跳过（本仓 `Vault` 没有 `soft_delete` /
    `clear_soft_delete`），`promote` 在文件进回收站后按 `delete_row_by_path` 清行。
    """
    global _undo_vault  # noqa: PLW0603 —— 进程级单例绑定，与构造注入的单例一致
    _undo_vault = vault
    # `reset_for_tests` 也走这里（传 `None`）⇒ 解绑与绑定同一个口，不会漏一半。
    trash_buffer.assets = vault


def _to_relative(abs_path: str | None, workspace_root: str) -> str:
    """把绝对路径换算成工作区相对路径（POSIX 分隔符）。

    ⚠️ **相较 `path.relative` 的差异**：路径与平台同名时返回 `""`，
    而 `os.path.relpath` 给出的是 `"."`。这里**没有**为它落地整个 `node:path.relative`
    ——该函数只喂给 `deleteByApi`（chokidar 侧那一族，本仓尚未建）。
    """
    if not abs_path:
        return ""
    rel = os.path.relpath(abs_path, workspace_root)
    if rel == ".":
        return ""
    return rel.replace(os.sep, "/")


# ── 进程级单例（对应依赖注入容器的 providers）─────────────
#
# 装配层把 `OperationStack` / `MutationQueue` / `TrashBuffer` /
# `TRASH_SERVICE` 四个都放进 `providers` **并 `exports`**——
# 也就是"文件域与撤销执行拿到的是同一个实例"。
# 本仓没有 DI 容器 ⇒ 用模块级单例表达同一件事（同族做法：`misc_ops.py` 的 `web_media_service`）。

trash_service: Final[Trash] = Trash()
operation_stack: Final[OperationStack] = OperationStack()
mutation_queue: Final[MutationQueue] = MutationQueue()
trash_buffer: Final[TrashBuffer] = TrashBuffer(trash=trash_service)
undo_controller: Final[Undo] = Undo(
    stack=operation_stack, queue=mutation_queue, trash_buffer=trash_buffer
)


def reset_for_tests() -> None:
    """把单例复位到初始态（**仅供测试**——测试容器每次重建）。

    Why 要有它：栈、队列、缓冲三件均属进程级状态，`TestClient` 用例之间会相互污染
    （同族做法：i18n 那对读写面也备了一个测试专用复位口，
    见 `tests/misc_ops_test.py` 的自动复位夹具）。

    ⚠️ **本段早先写过那个复位函数的全名，误伤了它的哨兵**——那条哨兵的判据是
    **裸子串**（在 `src/**/*.py` 中搜索写面那两个名字），于是 `reset_` 加名字后半截
    也被判成"写面多出了消费者"（全量 **1 failed**）。**本文件一个字都没引用它**，
    只是在文字里提了一句。**该哨兵的子串口径存在弱点**，
    按守则没有替别人改（也**不再在此复写那两个名字**——复写就是再踩一次）。
    """
    operation_stack.clear_all()
    operation_stack.on_evicted_from_bottom = None
    mutation_queue._chains.clear()  # noqa: SLF001 —— 测试专用复位
    trash_buffer.pending.clear()
    trash_buffer.observer = None
    set_undo_vault(None)


__all__: list[str] = [
    "BATCH_OP_TYPE",
    "BRIDGE_TIMEOUT_MS",
    "CASE_INSENSITIVE_FS_PLATFORMS",
    "DELETE_UNDO_TTL_MS",
    "EMPTY_STACK_ERROR_TYPE",
    "EXPIRED_ERROR_TYPE",
    "META_JSON_NAME",
    "META_JSON_NAMES",
    "MutationQueue",
    "MutationQueueTimeoutError",
    "OPERATIONS_UNDO_PATH",
    "OPERATION_STACK_DEPTH",
    "OperationStack",
    "PARTIAL_ERROR_TYPE",
    "PATH_CONFLICT_ERROR_TYPE",
    "TASK_TIMEOUT_MS",
    "TRASH_BUFFER_DIRNAME",
    "TRASH_ROUTE",
    "TrashBridgeFetchError",
    "TrashBridgeUnavailableError",
    "TrashBuffer",
    "Trash",
    "Undo",
    "UnhandledAtomicOpTypeError",
    "UNKNOWN_ERROR_TYPE",
    "classify_error",
    "flatten_inverse_op",
    "is_batch_op",
    "json_text",
    "mutation_queue",
    "operation_stack",
    "path_for_failure",
    "reset_for_tests",
    "set_undo_vault",
    "trash_buffer",
    "trash_service",
    "undo_controller",
    "workspace_key",
]

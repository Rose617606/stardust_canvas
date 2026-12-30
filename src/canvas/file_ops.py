"""文件写族：目录、改名、搬移、复制、删除、写入与 adopt 的服务层。

行为契约由字段级对照测试覆盖（92 例字段级 diff）。

## 进程与并发

- 同工作区的变更经 `_mutation_lock` 串行；单进程单工作区下，模块级锁即等价物。
- 生产删除走撤销缓冲：`trash_buffer` 把文件移进工作区删除缓冲，
  `operation_stack` 记录逆操作；两者都缺席时才走「清行 + 永久删」的对照分支。
- 改名/搬移后的资产行重绑由监听链负责，路由侧不写资产行；因此响应返回时索引
  可能尚未更新，客户端应以随后的事件为准。
- 文本版本、文件活动计数与事件总线不参与本服务。

## 存储分层

文件操作只管文件侧；资产行的插入、搬移、删除及其落盘由 `Vault` 的公开写口完成，
锁覆盖整段，避免「已回报成功」的行被后写的整份索引覆盖。

- `_vault_fork`：拷文件、失败时撤文件；行由 `Vault.insert_row_and_persist` 负责。
- `_vault_delete_by_path`：转发到 `Vault.delete_row_by_path`。
- 改名/搬移的路径重绑不归本模块；该职责由监听链承担。
"""

from __future__ import annotations

import asyncio
import errno
import functools
import json
import logging
import os
import posixpath
import re
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Sequence

from canvas import internal_storage
from canvas.durable_write import replace_durably
from canvas.value_semantics import trim_text
from canvas.service import Canvas
from canvas.undo import operation_stack, trash_buffer
from canvas.vault import Vault

logger = logging.getLogger(__name__)

# ── 常量 ──────────────────────────────────────────────────────────────

# 批量接口一次最多的路径数（Delete/Duplicate/Adopt 三族共用）。
MAX_BATCH_PATHS = 100

# writeContent 的 unique 模式撞名重试上限；超过即 400。
WRITE_CONTENT_MAX_ATTEMPTS = 100

# 写内容与 duplicate 入册前按小写扩展名查这张表；查不到就不入册。
EXT_TYPE_MAP: dict[str, str] = {
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".webp": "image",
    ".gif": "image",
    ".bmp": "image",
    ".svg": "image",
    ".heic": "image",
    ".heif": "image",
    ".mp4": "video",
    ".mov": "video",
    ".avi": "video",
    ".mkv": "video",
    ".webm": "video",
    ".mp3": "audio",
    ".wav": "audio",
    ".aac": "audio",
    ".flac": "audio",
    ".ogg": "audio",
    ".m4a": "audio",
    ".txt": "text",
    ".md": "text",
    ".json": "text",
    ".pdf": "file",
    ".docx": "file",
    ".csv": "file",
    ".xlsx": "file",
    ".pptx": "file",
    ".htable": "file",
}

# 内部目录内容读写白名单。前缀由底座同时认 `.stardust` 与 `.stardust`。
_INTERNAL_TABLE_PATH_RE = internal_storage.internal_relative_path_regex(
    r"tables/[A-Za-z0-9_-]+\.htable"
)
_INTERNAL_TEXTS_PATH_RE = internal_storage.internal_relative_path_regex(
    r"texts/[^\\/]+\.md"
)

# adopt 的 operationId 形状：UUID 版本 1-8、变体 89ab，大小写不敏感。
_ADOPT_OPERATION_ID_PATTERN = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$",
    re.IGNORECASE,
)

# adopt 账本目录；跨目录那支才用预留/暂存目录。
_ADOPT_OPERATION_LEDGER_DIR = os.path.join(
    internal_storage.WRITE_INTERNAL_DIR_NAME, "adopt-operations"
)
_ADOPT_OPERATION_LEDGER_VERSION = 1

# duplicate 撞名的最大尝试次数（attempts < 5）。
_DUPLICATE_MAX_ATTEMPTS = 5

# ── 错误族：路由层把它们映射成 `{code, message}` 边界体 ──────────────


class FileOpError(Exception):
    """文件写族的错误基类。"""


class FileOpBadRequestError(FileOpError):
    """400：请求本身语义不成立。"""


class FileOpTraversalError(FileOpError):
    """400 `检测到路径越界`：目标路径越出工作区边界。"""


class FileOpNotFoundError(FileOpError):
    """404：目标未找到。"""


class FileOpAssetNotFoundError(FileOpError):
    """404 `找不到该路径对应的资产：…`：fork-rename 缺少资产行。"""


class FileOpForbiddenError(FileOpError):
    """403：内部目录受限，或 mkdir 遇到文件系统权限墙。"""


class FileOpPathConflictError(FileOpError):
    """409：目标路径已被**非目录**实体占用。"""


class FileOpTooManyFilesError(FileOpError):
    """400 `同名文件太多，无法再生成唯一名称`：writeContent 的 unique 名称已耗尽。"""


class FileOpInternalError(FileOpError):
    """500：内部操作失败，附可读消息。"""


class FileOpPlainError(FileOpError):
    """500：存储层裸错误（`.fork` 一族，非 HTTP 语义异常）。"""


# 同工作区的写族串行：单进程单工作区，模块级锁即等价物。
_mutation_lock = asyncio.Lock()

# adopt 按 operationId 串行。
_adopt_operation_locks: dict[str, asyncio.Lock] = {}


# ── 路径件 ──────────────────────────────────────────────────────────


def _safe_resolve(workspace_dir: Path, rel: str) -> Path:
    """工作区相对路径 → 绝对路径；越界改抛 400。

    词法判据与 `realpath` 加固均落在 `media_files.safe_resolve`，本函数只做
    异常收口，不另写一份路径实现。

    ★ 阻塞（`realpath` 会读盘）：**async 体里一律经 `asyncio.to_thread` 调用**。
    """
    from server.routers.media_files import safe_resolve as media_safe_resolve

    try:
        return media_safe_resolve(workspace_dir, rel)
    except Exception as error:
        # 任何路径解析失败都收口为 400。
        raise FileOpTraversalError("检测到路径越界") from error


def _to_posix_relative(workspace_dir: Path, abs_path: Path) -> str:
    """绝对路径 → 工作区相对路径、正斜杠。"""
    rel = os.path.relpath(abs_path, workspace_dir)
    return rel.replace(os.sep, "/")


async def _path_exists(path: Path) -> bool:
    """路径存在即返回真。"""
    try:
        await asyncio.to_thread(os.stat, path)
        return True
    except OSError:
        return False


def validate_new_name(new_name: str) -> str:
    """trim + 分隔符/NUL 闸。

    Why 用 `trim_text` 而非 `strip`：`str.strip()` 不剥 `U+FEFF`——BOM 开头的名字若照
    `strip()` 清洗，会落盘成带不可见前缀的怪名文件；`trim_text` 的空白集包含 `U+FEFF`，
    先剥掉才安全（`vault.py` `ensure_md_name` 同一句 Why）。
    """
    trimmed = trim_text(new_name)
    if not trimmed:
        raise FileOpBadRequestError("new_name is required")
    if "/" in trimmed or "\\" in trimmed or "\0" in trimmed:
        raise FileOpBadRequestError("new_name 中不能包含路径分隔符")
    return trimmed


def assert_readable_stardust_path(rel_path: str) -> None:
    """内部目录树的内容读写闸。

    Why 仅放行 tables/texts 两个白名单：内部目录里还有画布与索引文件，渲染端按
    content 读写可触及的只有表格负载与粘贴文本两族。
    """
    normalized = rel_path.replace("\\", "/")
    if internal_storage.split_internal_relative_path(normalized) is None:
        return
    if _INTERNAL_TABLE_PATH_RE.fullmatch(normalized):
        return
    if _INTERNAL_TEXTS_PATH_RE.fullmatch(normalized):
        return
    raise FileOpForbiddenError(
        internal_storage.internal_path_restriction_message(rel_path)
    )


async def find_free_dest_path(directory: Path, name: str) -> Path:
    """撞名追加 `(1)`、`(2)`…；千次后用 `_<epochMs>` 兜底。"""
    ext = os.path.splitext(name)[1]
    base = name[: len(name) - len(ext)] if ext else name
    candidate = directory / name
    for index in range(1000):
        if not await _path_exists(candidate):
            return candidate
        candidate = directory / f"{base}({index + 1}){ext}"
    return directory / f"{base}_{int(time.time() * 1000)}{ext}"


# ── 撤销栈没有（M9 未建）→ 写族不压栈。记录见模块 docstring。─────────


def _make_directories(target: Path) -> None:
    """递归建目录的独立同步件。

    Why 单独成件：Windows 上权限失败无法用 `chmod` 制造，留一个测试可注入的缝。
    """
    os.makedirs(target, exist_ok=True)


async def mkdir_op(workspace_dir: Path, rel_path: str) -> dict[str, Any]:
    """递归创建目录。

    ## 同名文件冲突

    若目标是目录 ⇒ 成功 no-op；若目标是文件 ⇒ 不删除、不替换，盘上文件一字节不动。
    **本函数不会「先删后建」**：覆盖钮表达的是"不重命名、照原名再试一次"，失败
    就报错。冲突以 `FileExistsError` 冒到路由层，而本边界契约要求 `{code,message}`，
    且这种冲突客户端看得懂 ⇒ 转成 409 `PATH_CONFLICT`，**文件保持原样**。
    """
    # Why 挪线程：`_safe_resolve` 经 media_files 助手做 realpath（读盘），别卡事件循环。
    target = await asyncio.to_thread(_safe_resolve, workspace_dir, rel_path)
    try:
        await asyncio.to_thread(_make_directories, target)
    except FileExistsError as error:
        # `os.makedirs(exist_ok=True)` 只在"目标存在但不是目录"时重抛 EEXIST；
        # 这一格就是同名文件冲突。
        raise FileOpPathConflictError(
            f'Cannot create directory "{rel_path}": '
            "a file with the same name already exists"
        ) from error
    except PermissionError as error:
        # Why 403 而不是 500：权限墙是**可修**的（工作区目录 ACL），调用方该
        # 知道"不是服务端炸了"；本边界契约也不许把可预期的拒绝藏进 500。
        raise FileOpForbiddenError(
            f'创建目录 "{rel_path}" 时被系统拒绝（权限不足）'
        ) from error
    return {"ok": True}


async def rename_op(
    service: Canvas, rel_path: str, new_name: str
) -> dict[str, Any]:
    """改名 + 撞名加号 + 画布节点同步。

    画布同步按 fire-and-forget 语义设计：本函数会 await 它，单事件循环下与 fire-and-forget
    的可观察差异只有响应先于画布落盘的竞态窗口——已记录。

    **资产行重绑不在本路由里**：本函数只查 id 供画布使用、改名、压栈、改画布节点；
    行由监听器在事件到达后搬。⇒ **路由不写资产行**；可观察的一格是：
    **响应返回那一刻索引还没动**，客户端若想按新路径立刻取节点，得等 `renamed` 事件
    （生产出口 `server/entry.py` 的 `record_asset_change_event`）。
    """
    async with _mutation_lock:
        vault = service.vault
        workspace_dir = service.workspace_dir
        # Why 挪线程：realpath 读盘，与同函数 os.replace 的 to_thread 口径一致。
        src = await asyncio.to_thread(_safe_resolve, workspace_dir, rel_path)
        if not await _path_exists(src):
            raise FileOpNotFoundError("文件不存在")
        trimmed = validate_new_name(new_name)
        dst = await find_free_dest_path(src.parent, trimmed)
        dst_relative = _to_posix_relative(workspace_dir, dst)
        if dst_relative.startswith("..") or os.path.isabs(dst_relative):
            raise FileOpTraversalError("新名称检测到路径越界")
        asset_id_for_canvas: str | None = None
        try:
            # 用**客户端原串**查行；查不到或库起不来都吞成 None。
            # Why 挪线程：同步 SELECT；与 `write_content_op` 的 get_by_path 同一口径。
            row = await asyncio.to_thread(vault.get_by_path, rel_path)
            asset_id_for_canvas = row.get("id") if isinstance(row, Mapping) else None
        except Exception:  # noqa: BLE001 — 查询失败一律吞掉
            asset_id_for_canvas = None
        # POSIX rename 同路径是 no-op；Windows 的 os.replace 同路径行为不保证，
        # 显式跳过保住"成功且无事发生"的语义。
        if src != dst:
            # Why 走结算助手：取消落在 os.replace 在飞时，worker 仍可能完成改名；
            # 必须等它落定，再区分"没改成"与"改成了、要反做"。
            outcome = await _run_to_settlement(functools.partial(os.replace, src, dst))
            if outcome.cancellation is not None:
                inverse_op = {
                    "type": "rename",
                    "from": str(dst),
                    "to": str(src),
                }
                if outcome.landed:
                    # 取消=整轮不生效：已落盘的改名就地反做。反做同样走结算助手——
                    # 二次取消也要等它落定，别把回滚本身掀掉。
                    rollback_error: OSError | None = None
                    try:
                        rollback = await _run_to_settlement(
                            functools.partial(os.replace, dst, src)
                        )
                    except OSError as error:
                        rollback_error = error
                    else:
                        if not rollback.landed:
                            rollback_error = OSError(
                                f"rename rollback did not settle: {dst} -> {src}"
                            )
                    if rollback_error is not None:
                        # 回滚不成 ⇒ 文件停在新路径：补压逆操作，撤销入口不能丢；
                        # 只 warn 不静默（回滚失败是既有残留语义，见 `move_op` 的同一取舍）。
                        logger.warning(
                            "Rename rollback failed for %s: %s", dst, rollback_error
                        )
                        operation_stack.push(str(service.workspace_dir), inverse_op)
                raise outcome.cancellation
        # 逆操作：from＝**改后**、to＝**改前**。
        operation_stack.push(
            str(service.workspace_dir),
            {"type": "rename", "from": str(dst), "to": str(src)},
        )
        new_name_final = os.path.basename(dst)
        # 这里**没有**资产行重绑：路由不写资产行，行由监听器在事件到了之后搬。
        if asset_id_for_canvas:
            await rename_asset_nodes(service, asset_id_for_canvas, new_name_final, dst_relative)
        return {"ok": True, "new_path": dst_relative, "new_name": new_name_final}


async def rename_asset_nodes(
    service: Canvas, asset_id: str, new_name: str, new_path: str
) -> None:
    """画布上带这个 assetId 的节点同步 `data.name` / `data.path`。

    本函数走服务的公开读/写口（各自持锁），中间纯同步 map 存在一个可交错的窗口——
    已记录。失败只 warn、不抛。
    """
    if not asset_id or not new_name:
        return
    try:
        canvas = await service.get_canvas()
        changed = False
        updated_nodes: list[dict[str, Any]] = []
        next_nodes: list[dict[str, Any]] = []
        for node in canvas["nodes"]:
            if node.get("assetId") != asset_id:
                next_nodes.append(node)
                continue
            data = dict(node.get("data") or {})
            name_changed = data.get("name") != new_name
            path_changed = (
                isinstance(new_path, str)
                and len(new_path) > 0
                and data.get("path") != new_path
            )
            if not name_changed and not path_changed:
                next_nodes.append(node)
                continue
            if name_changed:
                data["name"] = new_name
            if path_changed:
                data["path"] = new_path
            updated = dict(node)
            updated["data"] = data
            updated_nodes.append(updated)
            changed = True
            next_nodes.append(updated)
        if not changed:
            return
        await service.replace_canvas(canvas={**canvas, "nodes": next_nodes}, source="internal")
        # eventBus emit("canvas:updated", {updatedNodes})——总线已裁。
    except Exception as error:  # noqa: BLE001 — 画布同步失败只 warn
        logger.warning(
            "renameAssetNodes failed (assetId=%s, newName=%s): %s",
            asset_id,
            new_name,
            error,
        )


async def fork_rename_op(
    vault: Vault, workspace_dir: Path, rel_path: str, new_name: str
) -> dict[str, Any]:
    """forkRename：兄弟资产行 + 新工作区文件。

    服务层先验名，存储层还有自己的形状闸（`.`/`..`/绝对/分隔符——`_vault_fork` 内）。
    本仓库无逐路由超时——已记录。
    """
    # Why 挪线程：realpath 读盘；仍然只验证不取返回值。
    await asyncio.to_thread(_safe_resolve, workspace_dir, rel_path)
    trimmed = validate_new_name(new_name)
    # Why 挪线程：同步 SELECT（同 `write_content_op` 的做法），别卡唯一的事件循环。
    source = await asyncio.to_thread(vault.get_by_path, rel_path)
    if source is None:
        raise FileOpAssetNotFoundError(f"找不到该路径对应的资产：{rel_path}")
    forked = await asyncio.to_thread(_vault_fork, vault, source["id"], trimmed)  # Why: copyfile 阻塞，挪线程
    return {
        "ok": True,
        "new_path": forked["path"],
        "new_id": forked["id"],
        "new_name": forked["name"],
        "type": forked["type"],
    }


def _vault_fork(vault: Vault, asset_id: str, new_name: str) -> dict[str, Any]:
    """存储层的 fork：拷文件 + 兄弟行（forkedFrom）。

    - 行的 `name` 是**调用方给的名字**（trim 后），不是唯一化后的 basename——
      `unique_path` 追加 `(N)` 时两者不同，保留这个不对称。
    - `contentFingerprint` 从 metadata 剥掉、`forkedFrom` 补上。
    - `quick_hash` 复用源行的：拷贝字节相同，重算一遍值也不变（本仓行形状需要
      这个键）。
    - 行插不进/落盘失败 → 新文件撤掉再抛。

    **行那一半**（插行 + 落盘 + 失败时从两张索引摘掉）在
    `Vault.insert_row_and_persist` 里——锁罩整段，见那里的 Why；这里只管文件那一半。
    """
    source = vault.get(asset_id)
    if source is None:
        raise FileOpPlainError(f"Asset not found: {asset_id}")
    if (
        len(new_name) == 0
        or new_name in (".", "..")
        or os.path.isabs(new_name)
        or os.path.basename(new_name) != new_name
        or "/" in new_name
        or "\\" in new_name
        or "\0" in new_name
    ):
        raise FileOpPlainError("Asset fork filename must be a safe basename")
    source_abs = vault.workspace_dir / source["path"]
    new_workspace_path = vault.unique_path(new_name)
    new_abs = vault.workspace_dir / new_workspace_path
    # `fs.copyFile` 只拷数据——用 copyfile 而不是 copy2（不带时间戳）。
    try:
        shutil.copyfile(source_abs, new_abs)
    except OSError:
        _unlink_if_exists(new_abs)
        raise
    source_metadata = source.get("metadata") or {}
    rest_metadata = {
        key: value
        for key, value in source_metadata.items()
        if key != "contentFingerprint"
    }
    forked: dict[str, Any] = {
        "id": vault._new_asset_id(),  # noqa: SLF001 — 同实例注入的口子（见模块 docstring）
        "path": new_workspace_path,
        "type": source["type"],
        "name": new_name,
        "time": vault._now(),  # noqa: SLF001
        "fileSize": source["fileSize"],
        "quick_hash": source["quick_hash"],
        "metadata": {**rest_metadata, "forkedFrom": asset_id},
    }
    try:
        inserted = vault.insert_row_and_persist(forked)
    except BaseException:
        # 落盘失败 = 行插入抛：文件撤掉、行不留。
        # 行不留是 `Vault.insert_row_and_persist` 的保证；这里管**文件**那一半。
        _unlink_if_exists(new_abs)
        raise
    if not inserted:
        existing = vault.get_by_path(forked["path"])
        if existing is not None:
            # emit created（事件总线已裁）→ 回既有行。
            return dict(existing)
        _unlink_if_exists(new_abs)
        raise FileOpPlainError(
            f"[AssetStore.fork] insertRecord returned false for path='{forked['path']}' "
            "but no existing row found — likely a non-UNIQUE constraint violation."
        )
    # emit created（事件总线已裁）。
    return dict(forked)


def _unlink_if_exists(path: Path) -> None:
    """删文件；遇到 ENOENT 按成功处理。"""
    try:
        path.unlink()
    except FileNotFoundError:
        pass


class _SettledOutcome(NamedTuple):
    """`_run_to_settlement` 的判定结果：取消请求 ＋ 本次 FS 操作是否真的落盘。

    - `cancellation`：外层任务在 worker 在飞时收到的第一个取消；`None` = 未被取消；
    - `landed`：worker **正常跑完**（操作已落盘）为真；worker 抛错/自身被取消为假。
    """

    cancellation: asyncio.CancelledError | None
    landed: bool


async def _run_to_settlement(operation: Callable[[], None]) -> _SettledOutcome:
    """把一次阻塞文件操作丢进线程跑，并保证**取消时也等到它落定**。

    Why 不用 `asyncio.wait_for`：线程里的 worker 无法中断——超时/取消只会掀掉**外层**，
    worker 照样把 `os.replace` / `copyfileobj` 做完（真跑所见）。这里要的语义是
    「取消延迟到在飞 FS 结算」：先记下外层取消，再等 worker 真正结束，把它**是否落盘**
    如实交给调用方去回滚或清残留。

    - 正常等待用 `asyncio.wait`（**不**取消子任务）；被取消后用 `asyncio.shield` 等结算，
      二次取消也只记录、继续等；
    - 未取消：worker 异常**原样抛**（duplicate 撞名的 `FileExistsError` 靠它重试）；
    - 已取消：worker 异常只记 warning、按「未落盘」返回，取消由调用方重抛。
    """
    worker = asyncio.ensure_future(asyncio.to_thread(operation))
    cancellation: asyncio.CancelledError | None = None
    while not worker.done():
        try:
            if cancellation is None:
                await asyncio.wait({worker})
            else:
                await asyncio.shield(worker)
        except asyncio.CancelledError as error:
            # Why 先记下、不立刻抛：worker 仍在跑，必须回循环继续等它落定；
            # 取消由调用方在结算（回滚/清残留）之后重抛。
            if cancellation is None:
                cancellation = error
            continue
        except Exception:
            # worker 的异常已存在它的结果里，交给下面 worker.result() 统一重抛/记账。
            break
    try:
        worker.result()
    except asyncio.CancelledError:
        if cancellation is None:
            raise
        return _SettledOutcome(cancellation, False)
    except Exception as error:
        if cancellation is None:
            raise
        logger.warning(
            "_run_to_settlement: operation failed while the caller was cancelled "
            "(error swallowed in favour of the cancellation): %s",
            error,
        )
        return _SettledOutcome(cancellation, False)
    return _SettledOutcome(cancellation, True)


async def move_op(
    workspace_dir: Path,
    paths: Sequence[str],
    target: str,
    *,
    vault: Vault | None = None,
) -> dict[str, Any]:
    """批量搬移：失败反向回滚，回滚失败只 warn。

    本路由不写资产行：行的重绑由监听链在事件到达后完成（搬移保留 dev+inode，
    落进同一个改名配对）。
    于是**回滚那一格**（中途失败 → 反向搬回）多了一层可观察结果：盘上终态是
    "文件还在原地" ⇒ 行的定位跟着终态走，**一行都不动**。

    **Why `vault` 这一口保留、却已不再被读**：本服务不碰资产行；对照夹具那一侧
    的 `assetsService` 是纯桩，没有行可重绑，因此它一开始就是可选的。摘内联之后正式
    路由仍在传它，**这句注释 + 这一口参数是一对留下的接口缝**：要收得连路由一起改，
    而路由不在本轮可动的文件里。保留且不改行为——这一支已经不读它了。
    """
    async with _mutation_lock:
        # Why 挪线程：realpath 读盘，与同函数 os.stat/os.replace 的 to_thread 同口径。
        target_dir = await asyncio.to_thread(_safe_resolve, workspace_dir, target)
        try:
            stat_result = await asyncio.to_thread(os.stat, target_dir)
        except OSError:
            stat_result = None
        if stat_result is None or not stat.S_ISDIR(stat_result.st_mode):
            raise FileOpNotFoundError("目标目录不存在")
        completed: list[tuple[Path, Path]] = []
        inverse_ops: list[dict[str, Any]] = []
        try:
            for path_text in paths:
                # Why 逐条挪线程：源路径要做 realpath；异常仍在本层 try 里，回滚语义不变。
                src = await asyncio.to_thread(_safe_resolve, workspace_dir, path_text)
                dst = target_dir / os.path.basename(src)
                # Why 走结算助手：取消可能落在 os.replace 在飞时——必须等它落定再谈回滚，
                # 且落定过的那一条要进 completed（漏掉它 = 目标侧留半成品）。
                outcome = await _run_to_settlement(
                    functools.partial(os.replace, src, dst)
                )
                if outcome.landed:
                    completed.append((src, dst))
                    # 逆操作：from＝**搬后**、to＝**搬前**。
                    inverse_ops.append(
                        {"type": "move", "from": str(dst), "to": str(src)}
                    )
                if outcome.cancellation is not None:
                    # 取消=整轮不生效：交给下面的 `except` 把已落盘的（含在飞那条）
                    # 反向搬回；压栈在 raise 之后不可达，正好不压。
                    raise outcome.cancellation
        except BaseException as error:
            for src, dst in reversed(completed):
                try:
                    await asyncio.to_thread(os.replace, dst, src)
                except OSError as rollback_error:
                    logger.warning(
                        "Move rollback failed for %s: %s", dst, rollback_error
                    )
            raise error
        # 单条直接压；多条包 batch；整轮失败已在上面回滚、不压栈。
        if len(inverse_ops) == 1:
            operation_stack.push(str(workspace_dir), inverse_ops[0])
        elif inverse_ops:
            operation_stack.push(str(workspace_dir), {"type": "batch", "ops": inverse_ops})
        return {"ok": True}


async def copy_op(workspace_dir: Path, paths: Sequence[str], target: str) -> dict[str, Any]:
    """复制，**不做回滚**（此格本来就没有回滚）。"""
    # Why 挪线程：realpath 读盘，与同函数 os.stat/copy2 的 to_thread 同口径。
    target_dir = await asyncio.to_thread(_safe_resolve, workspace_dir, target)
    try:
        stat_result = await asyncio.to_thread(os.stat, target_dir)
    except OSError:
        stat_result = None
    if stat_result is None or not stat.S_ISDIR(stat_result.st_mode):
        raise FileOpNotFoundError("目标目录不存在")
    for path_text in paths:
        # Why 逐条挪线程：源路径 realpath 读盘，别让一批复制卡在事件循环上。
        src = await asyncio.to_thread(_safe_resolve, workspace_dir, path_text)
        dst = target_dir / os.path.basename(src)
        # `fs.cp(..., {preserveTimestamps: true})` → copy2 保时间戳。
        await asyncio.to_thread(shutil.copy2, src, dst)
    return {"ok": True}


def _delete_row_by_api(vault: Vault, rel_path: str) -> bool:
    """API 写侧清一行的**四步**，一步不少、次序不动：

    ① 机会式清扫过期标记；② 取消待发的删除；③ 自己动行；④ 记一笔"接下来那个
    unlink 是我删的"。

    ★ **③ 必须夹在 ②④ 之间，不许把 ②④ 合成"取消 + 标记"二合一**：漏了 ②，
    一笔到点的待删会在动行之前把行从调用方脚下删掉；漏了 ④，随后那个 fs 事件会
    沿常规路径把**还活着**的行删掉。

    ⚠️ ② 这一步在本仓**量不出差异**：待删到点先按路径重查行再比 id，而这里要么
    已把行删掉（重查答 None）、要么被软删过滤挡掉。因此它是一行保险——牙齿在
    **次序**上（用例逐格记次序），不在库的效果上。

    **没有监听链的进程**（`create_app()` 起的测试进程、嵌入式用法）：没有 fs 事件
    源，也就没有回声要抑制 ⇒ 只动行、打一条 debug。**并非静默降级**：
    `entry.current_watcher_subscription()` 为 `None` 这件事有据可查。

    Why 这一格从 `canvas/` 反向 import `server.entry`（且**延迟到调用时**）：该
    模块在 import 期会拉 `server.app` → 路由 → 本模块，写死在顶上就是一条环。
    """
    return _with_unlink_guard(
        rel_path, lambda: _vault_delete_by_path(vault, rel_path)
    )


def _with_unlink_guard(
    rel_path: str, row_action: Callable[[], bool] | None
) -> bool | None:
    """删除的**回声抑制次序**：①扫 ②取消 ③动行 ④标记。

    `row_action` 即第 ③ 步：
    - **else 支（永久删）**传 `lambda: _vault_delete_by_path(...)`——③ 真删行；
    - **缓冲支**传 `None`——文件已被移进删除缓冲，行**不碰**，但 ①②④ 照样要做：
      文件被移走同样产生 unlink 回声。

    ★ ③ 必须夹在 ②④ 之间——两条支**共用这一个函数**，次序只有一份。
    """
    from server.entry import current_watcher_subscription

    subscription = current_watcher_subscription()
    if subscription is None:
        logger.debug(
            "deleteFiles: no live watcher subscription in this process; the echo marker is "
            "skipped (no fs event source, nothing to suppress): path=%s",
            rel_path,
        )
        return row_action() if row_action is not None else None

    handlers = subscription.handlers
    gate = subscription.gate
    if handlers is None or gate is None:
        # 半截链（构造器跑到一半就有人来删文件，同 `WatcherSubscription._on_raw_event` 那扇窗）。
        # 这条路上唯一安全的动作是**照旧动行**并喊一声：跳过标记会让随后的 fs 回声进 handler，
        # 而那正是本该被抑制的一条。
        logger.warning(
            "deleteFiles: watcher subscription is not fully assembled; the echo marker is "
            "skipped: path=%s",
            rel_path,
        )
        return row_action() if row_action is not None else None

    subscription.echo.sweep_expired_echoes()  # ①
    # ② 单路径取消在定时器池上。给它补独立入口要动 `asset_handlers.py`
    # ——不在本轮范围内，已按建议项记录。
    handlers.pending_deletions.cancel(rel_path)
    deleted = row_action() if row_action is not None else None  # ③ ★ 夹在中间，不合并
    gate.expect_unlink(rel_path)  # ④
    return deleted


def _push_delete_undo(workspace_dir: Path, pending: list[dict[str, Any]]) -> None:
    """把**已进删除缓冲**的 delete 项压进逆操作栈（单条原子／多条 batch）。

    Why 单独一支：缓冲支原来把 push 排在循环末尾——中途异常/取消时，已完成进缓冲
    的项会**整批丢撤销入口**。成功路径与失败路径共用此支，次序形状只有一份；
    调用条件仍是 `trash_buffer` / `operation_stack` 双非空。
    """
    if len(pending) == 1:
        operation_stack.push(str(workspace_dir), pending[0])
    elif pending:
        # 多条包 batch：撤销时逐个 `restore`。
        operation_stack.push(str(workspace_dir), {"type": "batch", "ops": pending})


async def delete_op(vault: Vault, workspace_dir: Path, paths: Sequence[str]) -> dict[str, Any]:
    """删除文件：生产走缓冲删，永久删只留给对照用例。

    `useUndoBuffer` 为真时走缓冲支（缓冲删 ＋ 压 `operation_stack`，不碰行）；
    `trash_buffer` / `operation_stack` 双双缺席时走 else 支（清行 + 永久删），
    该分支只在对照夹具临时摘掉单例时成立。500 那句话与文件不删属 else 支；清行四步也只在 else 支执行——
    **生产走不到 else**，撤销依赖 `operation_stack`。
    """
    async with _mutation_lock:
        # 生产里两个单例（`trash_buffer` / `operation_stack`）都是进程级 ⇒ 恒走缓冲支；`else` 支留给"同条件对照"：
        # 对照夹具会把单例临时摘掉，两边一起走 else——生产走不到 else。
        if trash_buffer is not None and operation_stack is not None:
            pending: list[dict[str, Any]] = []
            try:
                for path_text in paths:
                    # Why 挪线程：realpath 读盘；buffer_delete 是 async，入口这半也要让出循环。
                    target = await asyncio.to_thread(_safe_resolve, workspace_dir, path_text)
                    try:
                        entry_uuid = await trash_buffer.buffer_delete(
                            str(workspace_dir), str(target)
                        )
                    except FileNotFoundError:
                        # 目标不在了当无事发生。
                        continue
                    except OSError as error:
                        logger.warning(
                            "deleteFiles buffer failed (file stays in place): path=%s "
                            "code=%s msg=%s",
                            _to_posix_relative(workspace_dir, target),
                            error.errno,
                            error,
                        )
                        raise
                    # Why 先记账再打回声标记：文件一旦进 trash 就必须有撤销入口——
                    # 标记那一步如果出事，这一条也不能丢账。
                    pending.append(
                        {"type": "delete", "uuid": entry_uuid, "originalPath": str(target)}
                    )
                    # 文件已被 bufferDelete 移走 ⇒ 同样会产生 unlink 回声：①②④ 照做，
                    # ③ 动行不做（缓冲支不碰行）。次序与 else 支共用 `_with_unlink_guard`。
                    _with_unlink_guard(_to_posix_relative(workspace_dir, target), None)
            except (Exception, asyncio.CancelledError):
                # 中途结束（异常/取消）时已进缓冲的项不撤回（数据不丢），
                # 但撤销账必须**先补上再原样抛**——不能等循环走完（那正是丢账的旧形状）。
                # 显式列 CancelledError（BaseException 子类）：写 `except Exception` 会漏取消路径；
                # 也不用裸 BaseException——KeyboardInterrupt/SystemExit 不归这里管。
                _push_delete_undo(workspace_dir, pending)
                raise
            # 成功路径复用同一支；不做 finally 无条件刷，免成功路径双压。
            _push_delete_undo(workspace_dir, pending)
        else:
            # `else` 支（两个单例缺席的形状）：清行 + 永久删。**生产不可达**。
            for path_text in paths:
                # Why 挪线程：else 支虽生产不可达，仍是 async 体；realpath 同口径离开循环。
                target = await asyncio.to_thread(_safe_resolve, workspace_dir, path_text)
                rel = _to_posix_relative(workspace_dir, target)
                try:
                    try:
                        # ★ A-4（审查）：清行是 vault 写事务，
                        # 与同函数 `_delete_or_trash` 的 to_thread 口径对齐——阻塞
                        # I/O 不许留在事件循环上。
                        await asyncio.to_thread(_delete_row_by_api, vault, rel)
                    except Exception as error:
                        logger.error(
                            "deleteFiles vault purge failed: path=%s: %s", rel, error
                        )
                        raise FileOpInternalError(
                            f"更新文件登记失败（"
                            f"{os.path.basename(rel)}），请重试"
                        ) from error
                    try:
                        await _delete_or_trash(target)
                    except OSError as error:
                        logger.warning(
                            "deleteFiles trash failed AFTER row purge (file lingers, "
                            "reconcile will re-enrol with fresh asset_id): path=%s "
                            "code=%s msg=%s",
                            rel,
                            error.errno,
                            error,
                        )
                        raise
                except OSError as error:
                    # 外层那格只放 ENOENT 走。
                    if error.errno != errno.ENOENT:
                        raise
    return {"ok": True}


# ── 路由侧的资产行重绑已退休 ──────────────────────────────────────────
#
# 改名/搬移后的资产行重绑由监听链负责，路由不再内联写行；行的路径唯一性在加载时
# 校验，撞路径由监听侧 warn 后不发事件。响应与索引之间因此有一小段窗口，客户端以
# 随后的事件为准。


def _vault_delete_by_path(vault: Vault, rel_path: str) -> bool:
    """按路径硬删行；该行不存在则回假。

    行那一半（两张索引一并摘 + 落盘失败一并撤回）在 `Vault.delete_row_by_path` 里
    ——锁罩整段，见那里的 Why。
    """
    return vault.delete_row_by_path(rel_path)


async def _delete_or_trash(abs_path: Path) -> None:
    """永久删：目录递归删，否则 unlink；ENOENT 视为成功。"""
    try:
        # Why: is_dir/is_symlink 都是阻塞 stat，一次线程跳转判完（别留同步尾巴）。
        is_directory = await asyncio.to_thread(
            lambda: abs_path.is_dir() and not abs_path.is_symlink()
        )
        if is_directory:
            await asyncio.to_thread(shutil.rmtree, abs_path)
        else:
            await asyncio.to_thread(os.unlink, abs_path)
    except FileNotFoundError:
        pass


def _copy_file_exclusive(src: Path, final_dst: Path) -> None:
    """独占创建副本：撞名就换名再试。

    ★ 模块级同步件（不嵌在 async 体里）：阻塞 I/O 只在 `_run_to_settlement` 的线程里
      执行，静态闸才不会把它记成事件循环上的阻塞调用。
    """
    with open(src, "rb") as handle_in, open(final_dst, "xb") as handle_out:
        shutil.copyfileobj(handle_in, handle_out)


async def duplicate_op(
    vault: Vault, workspace_dir: Path, paths: Sequence[str]
) -> dict[str, Any]:
    """同目录撞名复制 + 入册。

    图片/视频探测尚未建（无 ffmpeg/sharp）⇒ `preprobedMeta` 恒缺席，走探测失败的
    降级支。入册**无条件**执行；入册失败不向上抛。
    """
    async with _mutation_lock:
        duplicated: list[dict[str, Any]] = []
        for path_text in paths:
            # Why 逐条挪线程：源路径 realpath 读盘，与同函数 os.stat/listdir 同口径。
            src = await asyncio.to_thread(_safe_resolve, workspace_dir, path_text)
            try:
                stat_result = await asyncio.to_thread(os.stat, src)
            except OSError:
                raise FileOpNotFoundError(f"文件不存在：{path_text}") from None
            if not stat.S_ISREG(stat_result.st_mode):
                raise FileOpBadRequestError(f"Cannot duplicate non-file: {path_text}")
            parent = src.parent
            stem, ext = os.path.splitext(src.name)
            try:
                entries = set(await asyncio.to_thread(os.listdir, parent))
            except OSError as error:
                logger.warning("duplicateFiles: readdir(%s) failed: %s", parent, error)
                entries = set()
            candidate = f"{stem}_copy{ext}"
            index = 2
            while candidate in entries:
                candidate = f"{stem}_copy_{index}{ext}"
                index += 1
            dst = parent / candidate
            final_dst = dst
            attempts = 0
            while attempts < _DUPLICATE_MAX_ATTEMPTS:
                try:
                    # 独占创建，撞了就换名再试。
                    # Why 走结算助手：取消落在 copyfileobj 在飞时，worker 仍会把副本写完
                    # ——等它落定后清掉这条在飞副本，再重抛取消。
                    outcome = await _run_to_settlement(
                        functools.partial(_copy_file_exclusive, src, final_dst)
                    )
                    if outcome.cancellation is not None:
                        if outcome.landed:
                            try:
                                await asyncio.to_thread(_unlink_if_exists, final_dst)
                            except OSError as cleanup_error:
                                logger.warning(
                                    "duplicateFiles: failed to remove in-flight copy "
                                    "after cancellation: %s: %s",
                                    final_dst,
                                    cleanup_error,
                                )
                        raise outcome.cancellation
                    break
                except FileExistsError:
                    entries.add(final_dst.name)
                    next_name = f"{stem}_copy{ext}"
                    next_index = index
                    while next_name in entries:
                        next_name = f"{stem}_copy_{next_index}{ext}"
                        next_index += 1
                    final_dst = parent / next_name
                    index = next_index + 1
                    attempts += 1
            if attempts >= _DUPLICATE_MAX_ATTEMPTS:
                raise FileOpInternalError(
                    f"无法为副本生成可用名称：{path_text}"
                )
            # 探测未建：image/video 两格在这里探宽高，本仓恒"探测不可用"。
            asset_id: str | None = None
            enroll_error: str | None = None
            try:
                # Why 挪线程：入册是长临界区（哈希 + 撞名重试 + 全局写锁），
                # 与同模块 `write_content_op` 的 enroll_asset 同一口径。
                outcome = await asyncio.to_thread(
                    vault.enroll_asset,
                    str(final_dst),
                    metadata={
                        "model": "duplicated_from",
                        "source_path": _to_posix_relative(workspace_dir, src),
                    },
                )
                if outcome.kind == "enrolled":
                    asset_id = outcome.record["id"]
                else:
                    enroll_error = outcome.reason
                    logger.warning(
                        "Failed to enroll duplicated asset %s: %s",
                        final_dst,
                        outcome.reason,
                    )
            except Exception as error:  # noqa: BLE001 — 入册失败收进 enrollError 不抛
                enroll_error = str(error)
                logger.warning("Enroll threw for duplicated asset %s: %s", final_dst, error)
            item: dict[str, Any] = {
                "src": _to_posix_relative(workspace_dir, src),
                "dst": _to_posix_relative(workspace_dir, final_dst),
            }
            if asset_id:
                item["id"] = asset_id
            if enroll_error:
                item["enrollError"] = enroll_error
            duplicated.append(item)
            # 逐条压（不包 batch）。
            operation_stack.push(
                str(workspace_dir), {"type": "duplicate", "created": str(final_dst)}
            )
    return {"duplicated": duplicated}


def _write_file_plain(path: Path, content: str) -> None:
    """写文件内容（按 UTF-8 原字节落盘）。

    Why `newline=""`：Python 文本模式默认把 `\\n` 翻成 `\\r\\n`（Windows）——
    而 Node 写的是**原字节**。这一格是"换行"三样里最容易出错的一格。
    """
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(content)


def _write_file_exclusive(path: Path, content: str) -> None:
    """写文件内容，并以独占方式创建。"""
    with open(path, "x", encoding="utf-8", newline="") as handle:
        handle.write(content)


async def write_content_op(
    vault: Vault, workspace_dir: Path, rel_path: str, content: str, unique: bool
) -> dict[str, Any]:
    """写文件内容 + 认得出扩展名→入册。

    unique 模式的撞名形状是**空格 + 序号**（`stem 2.ext`）——与创建文本资产的 `-2`
    是两套形状，别混。响应里的 `assetId` / `enrollError` 仅在赋值时出现。
    """
    assert_readable_stardust_path(rel_path)
    actual_rel_path = rel_path
    # Why 挪线程：realpath 读盘；后面 makedirs/写入都在 to_thread 上，入口归一。
    abs_path = await asyncio.to_thread(_safe_resolve, workspace_dir, actual_rel_path)
    await asyncio.to_thread(os.makedirs, abs_path.parent, exist_ok=True)
    if unique:
        ext = os.path.splitext(actual_rel_path)[1]
        stem = (
            actual_rel_path[: len(actual_rel_path) - len(ext)]
            if ext
            else actual_rel_path
        )
        counter = 1
        while True:
            try:
                await asyncio.to_thread(_write_file_exclusive, abs_path, content)
                break
            except FileExistsError:
                counter += 1
                if counter > WRITE_CONTENT_MAX_ATTEMPTS:
                    raise FileOpTooManyFilesError(
                        f"同名文件太多，无法生成唯一名称：{rel_path}"
                    ) from None
                actual_rel_path = f"{stem} {counter}{ext}"
                # Why 逐次挪线程：unique 撞名换的新路径要重新 realpath 校验，同样读盘。
                abs_path = await asyncio.to_thread(
                    _safe_resolve, workspace_dir, actual_rel_path
                )
    else:
        await asyncio.to_thread(_write_file_plain, abs_path, content)
    asset_id: str | None = None
    enroll_error: str | None = None
    is_internal_path = internal_storage.is_internal_relative_path(actual_rel_path)
    # ★ A-4（审查）：get_by_path 是同步 SELECT、enroll_asset 是
    # 长临界区（最多 4MB 哈希 + 撞名重试睡眠，全程握 vault 全局写锁）——写文件那半
    # 早在 to_thread 上，入册这半对齐（同模块两口径至此归一）。
    existing = (
        None
        if is_internal_path
        else await asyncio.to_thread(vault.get_by_path, actual_rel_path)
    )
    if existing is not None:
        asset_id = existing["id"]
    elif not is_internal_path:
        extension = os.path.splitext(actual_rel_path)[1].lower()
        file_type = EXT_TYPE_MAP.get(extension)
        if file_type:
            outcome = await asyncio.to_thread(vault.enroll_asset, str(abs_path))
            if outcome.kind == "enrolled":
                asset_id = outcome.record["id"]
            else:
                enroll_error = outcome.reason
                logger.warning("Failed to enroll asset: %s", enroll_error)
    # `unique && assetId` → 文本版本初始化：文本版本服务未建，不调。
    result: dict[str, Any] = {"ok": True, "path": actual_rel_path}
    if asset_id is not None:
        result["assetId"] = asset_id
    if enroll_error:
        result["enrollError"] = enroll_error
    return result


# ── adopt（领养：home-page 暂存 → 被锁定工作区 + 入册）─────────────────


def _normalize_adopt_source_path(source: str) -> str:
    """正斜杠归一 + 越界/绝对/盘符闸。

    Why 用 `posixpath.normpath` 而非 `os.path.normpath`：Windows 的 ntpath 会把分隔符
    翻成反斜杠，`startswith("../")` 那一格就再也判不中。
    """
    posix_source = source.replace("\\", "/")
    normalized = posixpath.normpath(posix_source)
    is_windows_drive_path = re.match(r"^[A-Za-z]:", posix_source) is not None
    if (
        len(source) == 0
        or "\0" in source
        or os.path.isabs(source)
        or posix_source.startswith("/")
        or is_windows_drive_path
        or normalized in (".", "..")
        or normalized.startswith("../")
    ):
        raise FileOpBadRequestError(f"Invalid adopt source path: {source}")
    return normalized


def _is_path_within(root: str, candidate: str) -> bool:
    """判定 candidate 是否落在 root 之内（含 root 本身）。"""
    relative = os.path.relpath(candidate, root)
    return (
        relative == ""
        or (
            not os.path.isabs(relative)
            and relative != ".."
            and not relative.startswith(".." + os.sep)
        )
    )


def _adopt_failure_message(error: BaseException, fallback: str) -> str:
    """有消息则用消息，否则用兜底句。"""
    message = str(error)
    return message if message else fallback


def _ensure_adopt_destination_dir(
    workspace_base_dir: str,
    target_root_real: str,
    destination_dir: str,
    source: str,
) -> None:
    """目的地目录的 realpath 边界 + 建目录。

    JS↔Python 差异（已记录）：`fs.realpath` 对不存在的路径抛 ENOENT、逐级上溯寻找
    最近的既有祖先；`os.path.realpath` 对不存在的后缀按字面返回——既有前缀照常解析、
    检查对象同样是"解析过的那部分"，两条路的可达出口一致。
    """
    ancestor_real = os.path.realpath(destination_dir)
    if not _is_path_within(target_root_real, ancestor_real):
        raise FileOpBadRequestError(f"Invalid adopt destination path: {source}")
    os.makedirs(destination_dir, exist_ok=True)
    destination_dir_real = os.path.realpath(destination_dir)
    if not _is_path_within(target_root_real, destination_dir_real):
        raise FileOpBadRequestError(f"Invalid adopt destination path: {source}")


def _adopt_ledger_path(workspace_base_dir: str, operation_id: str) -> str:
    return os.path.join(workspace_base_dir, _ADOPT_OPERATION_LEDGER_DIR, f"{operation_id}.json")


def _load_adopt_operation_ledger(
    workspace_base_dir: str, target_root_real: str, operation_id: str
) -> dict[str, str]:
    """读取账本并逐条做校验。"""
    _ensure_adopt_destination_dir(
        workspace_base_dir,
        target_root_real,
        os.path.join(workspace_base_dir, _ADOPT_OPERATION_LEDGER_DIR),
        "adoption operation ledger",
    )
    file_path = _adopt_ledger_path(workspace_base_dir, operation_id)
    try:
        with open(file_path, "r", encoding="utf-8") as handle:
            parsed = json.load(handle)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        raise FileOpBadRequestError("Invalid adoption operation ledger") from None
    if not isinstance(parsed, dict):
        raise FileOpBadRequestError("Invalid adoption operation ledger")
    if parsed.get("version") != _ADOPT_OPERATION_LEDGER_VERSION or not isinstance(
        parsed.get("mappings"), dict
    ):
        raise FileOpBadRequestError("Invalid adoption operation ledger")
    mappings: dict[str, str] = {}
    for source, destination_value in parsed["mappings"].items():
        if not isinstance(destination_value, str):
            raise FileOpBadRequestError("Invalid adoption operation ledger")
        normalized_source = _normalize_adopt_source_path(source)
        normalized_destination = _normalize_adopt_source_path(destination_value)
        destination_path = os.path.normpath(
            os.path.join(workspace_base_dir, *normalized_destination.split("/"))
        )
        if (
            normalized_source != source
            or normalized_destination != destination_value
            or not _is_path_within(workspace_base_dir, destination_path)
        ):
            raise FileOpBadRequestError("Invalid adoption operation ledger")
        mappings[source] = destination_value
    return mappings


def _persist_adopt_operation_ledger(
    workspace_base_dir: str, operation_id: str, mappings: Mapping[str, str]
) -> None:
    """把 adopt 账本持久化（原子写）。"""
    ledger = {
        "version": _ADOPT_OPERATION_LEDGER_VERSION,
        "mappings": dict(mappings),
    }
    replace_durably(
        Path(_adopt_ledger_path(workspace_base_dir, operation_id)),
        lambda handle: handle.write(
            json.dumps(ledger, ensure_ascii=False, indent=2).encode("utf-8")
        ),
        tmp_name=f".{operation_id}.ledger.tmp-{uuid.uuid4()}",
    )


async def adopt_files_op(
    vault: Vault,
    workspace_dir: Path,
    relative_paths: Sequence[str],
    target_dir: str,
    operation_id: str | None,
) -> dict[str, Any]:
    """领养：暂存目录 → 被锁定工作区，逐条入册。

    两处语义对应（已记录）：
    - `isWorkspaceLocked` = "storage.workspaceDir 配置存在"。本服务**恒**绑定单一
      工作区（canvas.json 的父目录），等价于恒锁定——那一格 400 不可达，守卫保留、
      分支永不进入。
    - `defaultBaseDir` = `storage.outputDir` 配置。本应用没有 outputDir / home-page
      暂存面——取"outputDir := 工作区"的合法配置，于是 `sourceRootReal` 与 `targetRootReal` 相等
      恒真，走**同目录支**（不复制、直接记录 + 入册）。
    - 跨目录那半套机器（预留/暂存/硬链回退/内容比对/prune）在本部署不可达 → 未建。
    """
    workspace_base = os.path.normpath(os.path.abspath(str(workspace_dir)))
    if operation_id and not _ADOPT_OPERATION_ID_PATTERN.fullmatch(operation_id):
        raise FileOpBadRequestError("Invalid file adoption operation id")

    async def _execute() -> dict[str, Any]:
        resolved_target_dir = os.path.normpath(os.path.abspath(target_dir))
        if resolved_target_dir != workspace_base:
            raise FileOpBadRequestError(
                "targetDir 必须和工作区锁定的基准目录一致"
            )
        source_dir = workspace_base
        normalized_sources = [_normalize_adopt_source_path(s) for s in relative_paths]
        # Why 挪线程：realpath 读盘；两值都只用于边界比较，逐条离开循环。
        source_root_real = await asyncio.to_thread(os.path.realpath, source_dir)
        target_root_real = await asyncio.to_thread(os.path.realpath, workspace_base)
        operation_key = operation_id or str(uuid.uuid4())
        operation_mappings: dict[str, str] | None = None
        if operation_id:
            # Why 挪线程：账本校验会建目录 + 读盘（open/read），不该卡事件循环。
            operation_mappings = await asyncio.to_thread(
                _load_adopt_operation_ledger,
                workspace_base,
                target_root_real,
                operation_id,
            )

        async def _persist_operation_mappings() -> None:
            if operation_id and operation_mappings is not None:
                await asyncio.to_thread(
                    _persist_adopt_operation_ledger,
                    workspace_base,
                    operation_id,
                    operation_mappings,
                )

        def _probe_adopt_sources() -> list[tuple[str | None, bool, OSError | None]]:
            """整批探测源文件：`(real 路径, 是否普通文件, 错误)`，路径与错误二选一。

            Why 整批：realpath/exists/isfile 每条都读盘；循环里逐个 `to_thread`
            会变成 N 次线程跳转，因此一次挪线程收全（与 `_ensure_adopt_destination_dirs`
            同一手法）。
            """
            probes: list[tuple[str | None, bool, OSError | None]] = []
            for source in normalized_sources:
                source_path = os.path.normpath(
                    os.path.join(source_dir, *source.split("/"))
                )
                try:
                    source_real = os.path.realpath(source_path)
                    if not os.path.exists(source_real):
                        raise FileNotFoundError(source_path)
                except OSError as error:
                    probes.append((None, False, error))
                else:
                    probes.append(
                        (source_real, os.path.isfile(source_real), None)
                    )
            return probes

        source_probes = await asyncio.to_thread(_probe_adopt_sources)
        errors: list[dict[str, Any]] = []
        candidates: list[dict[str, Any]] = []
        for index, source in enumerate(normalized_sources):
            requested_source = relative_paths[index]
            source_real, is_regular_file, probe_error = source_probes[index]
            if probe_error is not None:
                errors.append(
                    {
                        "source": requested_source,
                        "code": "source_not_found",
                        "message": _adopt_failure_message(
                            probe_error, "源文件不存在"
                        ),
                    }
                )
                continue
            if source_real is None:
                # 探针约定：路径与错误二选一。契约破了就响亮报，不把 None 当路径用。
                raise FileOpPlainError("探测接入源文件时没有拿到路径")
            if not _is_path_within(source_root_real, source_real):
                raise FileOpBadRequestError(
                    f"Invalid adopt source path: {requested_source}"
                )
            if not is_regular_file:
                errors.append(
                    {
                        "source": requested_source,
                        "code": "source_not_file",
                        "message": "Adopt source must be a regular file",
                    }
                )
                continue
            destination_relative_dir = os.path.dirname(source)  # posix dirname
            destination_dir = (
                workspace_base
                if destination_relative_dir == "."
                else os.path.normpath(
                    os.path.join(
                        workspace_base, *destination_relative_dir.split("/")
                    )
                )
            )
            candidates.append(
                {
                    "source": requested_source,
                    "sourcePath": source_real,
                    "destinationDir": destination_dir,
                    "destinationName": os.path.basename(source),
                    "destinationRelativePath": source,
                }
            )
        # Why: 循环里逐个 to_thread 会变成 N 次线程跳转；整批建目录一次挪线程。
        await asyncio.to_thread(
            _ensure_adopt_destination_dirs,
            workspace_base,
            target_root_real,
            [
                (candidate["destinationDir"], candidate["source"])
                for candidate in candidates
            ],
        )
        adopted: list[dict[str, Any]] = []
        # `sourceRootReal` 与 `targetRootReal` 相等（我们的部署恒真）→ 同目录支。
        for candidate in candidates:
            mapping = {
                "source": candidate["source"],
                "destination": candidate["destinationRelativePath"],
            }
            adopted.append(mapping)
            if operation_mappings is not None:
                operation_mappings[mapping["source"]] = mapping["destination"]
        await _persist_operation_mappings()
        for mapping in adopted:
            rel = mapping["destination"]
            extension = os.path.splitext(rel)[1].lower()
            file_type = EXT_TYPE_MAP.get(extension)
            if file_type:
                metadata: dict[str, Any] = {"model": "user_uploaded"}
                # 图片/视频探测未建 → 宽高不进 metadata（◐，duplicate 同族）。
                abs_path = os.path.join(workspace_base, rel)
                try:
                    # Why 挪线程：入册长临界区（同 duplicate_op / write_content_op）。
                    outcome = await asyncio.to_thread(
                        vault.enroll_asset, abs_path, metadata=metadata
                    )
                    if outcome.kind == "enrolled":
                        mapping["attachment_id"] = outcome.record["id"]
                    else:
                        logger.warning(
                            "Failed to enroll adopted asset: %s: %s",
                            rel,
                            outcome.reason,
                        )
                        errors.append(
                            {
                                "source": mapping["source"],
                                "destination": rel,
                                "code": "enroll_failed",
                                "message": outcome.reason,
                            }
                        )
                except Exception as error:  # noqa: BLE001 — 入册失败收进 errors 不抛
                    logger.warning("Failed to enroll adopted asset: %s", rel)
                    errors.append(
                        {
                            "source": mapping["source"],
                            "destination": rel,
                            "code": "enroll_failed",
                            "message": _adopt_failure_message(
                                error, "登记接入的资产失败"
                            ),
                        }
                    )
        return {
            "paths": [mapping["destination"] for mapping in adopted],
            "adopted": adopted,
            "errors": errors,
        }

    if operation_id:
        lock = _adopt_operation_locks.setdefault(operation_id, asyncio.Lock())
        async with lock:
            try:
                return await _execute()
            finally:
                _adopt_operation_locks.pop(operation_id, None)
    return await _execute()


def _ensure_adopt_destination_dirs(
    workspace_base_dir: str,
    target_root_real: str,
    destinations: list[tuple[str, str]],
) -> None:
    """批量建立目的地目录：只做一次线程跳转（循环内逐个 to_thread 会变成 N 次跳转）。"""
    for destination_dir, source in destinations:
        _ensure_adopt_destination_dir(
            workspace_base_dir, target_root_real, destination_dir, source
        )


__all__ = [
    "EXT_TYPE_MAP",
    "FileOpAssetNotFoundError",
    "FileOpBadRequestError",
    "FileOpError",
    "FileOpForbiddenError",
    "FileOpInternalError",
    "FileOpNotFoundError",
    "FileOpPathConflictError",
    "FileOpPlainError",
    "FileOpTooManyFilesError",
    "FileOpTraversalError",
    "MAX_BATCH_PATHS",
    "adopt_files_op",
    "assert_readable_stardust_path",
    "copy_op",
    "delete_op",
    "duplicate_op",
    "find_free_dest_path",
    "fork_rename_op",
    "mkdir_op",
    "move_op",
    "rename_asset_nodes",
    "rename_op",
    "validate_new_name",
    "write_content_op",
]

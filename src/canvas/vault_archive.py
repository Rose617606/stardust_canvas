"""项目归档的服务层：快照、资产哈希与路径重写。

- `snapshot_vault`：工作区守卫 → 建父目录 → 清旧快照 → `VACUUM INTO` → 返回大小。
  快照删除责任在调用方。
- `list_all_vault_rows_for_workspace`：工作区守卫 → 全行（按 path 序）。
- `build_asset_hashes`：active 且有 quick_hash 的行 → `q:<quick_hash>:<fileSize>`。
- `rewrite_vault_paths`：守卫绝对路径与 `index.sqlite` 文件名后，委托 `vault_store`
  的短命连接改写器；单条失败 warn 后继续。

所有盘/DB 动作都是同步实现，由既有调用方放在 `asyncio.to_thread` 上执行。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Final, Mapping, Sequence

from canvas.service import Canvas

# 开库点住在被豁免包（`vault_store/`）——路径改写器自带短命连接与逐条兜底。
from canvas.vault_store.path_rewrite import rewrite_asset_paths

logger = logging.getLogger(__name__)

# 归档包的格式标识（写入导出元数据、导入时校验）。
ARCHIVE_FORMAT: Final = "opencode-sessions-v1"

# 守卫认的那个文件名：只有它才算工作区库。
VAULT_DB_FILENAME: Final = "index.sqlite"

# JS 的 `undefined`：Python 里用哨兵区分"键不存在"与"键存在且为 null"——两者的
# 报错文案不同（`undefined` / `null`），照 f-string 直写会把它们压成同一个 `None`。
_JS_UNDEFINED: Final = object()


class WorkspaceMismatchError(Exception):
    """请求目录与网关绑定的库目录不一致——防「打错网关」。

    归档控制器一旦打错 per-workspace 网关，就不许悄悄快照/列出**别人家**工作区的
    库；按 fast-fail 直接报错，而不是产出一份“其实是另一个项目”的结果。
    """

    def __init__(self, requested_dir: Any, bound_dir: Any) -> None:
        self.requested_dir = requested_dir
        self.bound_dir = bound_dir
        # 空串照留；只有 None（JS 的 null/undefined）才换占位。
        rendered_bound = "<none>" if bound_dir is None else bound_dir
        super().__init__(
            "工作区不匹配：请求的是 "
            f"{requested_dir}，但网关资产库绑定的是 {rendered_bound}"
        )


class UnsupportedOpenCodeArchiveFormatError(ValueError):
    """归档格式标识不认识；抛出点成句 `Unsupported OpenCode archive format: <format>`。"""


class OpenCodeSessionStoreUnavailableError(Exception):
    """本构建没有会话存储，非空导入**不假装成功**。"""


def _js_template_text(value: Any) -> str:
    """JS 模板串 `${v}` 的 ToString——只覆盖 JSON 能产出的字面量族。

    用于 `Unsupported OpenCode archive format: ${payload.format}`：
    缺键 ⇒ `undefined`、显式 null ⇒ `null`、字符串原样、数组逗号连接、对象
    `[object Object]`。照 Python 的 f-string 直写，前两格会变成 `None`（分叉）。
    """
    if value is _JS_UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # 常规量级下 JS `String(n)` 与 Python `repr(n)` 同形（1.5 → "1.5"）；科学计数法
        # 那一族没核（记录在案）。
        return repr(value)
    if isinstance(value, list):
        # 数组的 toString：空位（null/undefined）渲染为空串，逗号连接。
        return ",".join(
            "" if item is None or item is _JS_UNDEFINED else _js_template_text(item)
            for item in value
        )
    return "[object Object]"


def _js_array_length(value: Any) -> int | None:
    """JS 读 `.length` 的结果：数组/字符串给数，**其余（含 undefined、对象、数字）给
    `undefined`**（用 `None` 表示）。

    Why 不按 Python 直觉用 `len()`：空支判据只认数组/字符串的长度——`sessions: {}`
    在 JS 里不是空数组，继续往下走；`len({}) == 0` 会把它错判成"空支"。
    """
    if isinstance(value, (list, str)):
        return len(value)
    return None


def check_workspace(expected_workspace_dir: Any, bound_workspace_dir: Any) -> None:
    """工作区严格相等校验——**不做路径归一**。

    Why 不做路径归一：这道闸防的是"打错网关"，要的正是**请求里的目录串与绑定值
    按原样对上**；归一化会把两个不同的目录串抹成同一个，闸就漏了。大小写也按原样比。
    """
    if expected_workspace_dir != bound_workspace_dir:
        raise WorkspaceMismatchError(expected_workspace_dir, bound_workspace_dir)


def _bound_workspace_dir(service: Canvas) -> str:
    return os.fspath(service.workspace_dir)


def _prepare_snapshot_parent(snapshot_abs_path: str) -> None:
    """建快照父目录；`dirname("x")` 给空串时补 `.`。"""
    os.makedirs(os.path.dirname(snapshot_abs_path) or ".", exist_ok=True)


def _discard_existing_snapshot(snapshot_abs_path: str) -> None:
    """先删旧快照；只吞 ENOENT（等价于 force 删除）。"""
    try:
        os.remove(snapshot_abs_path)
    except FileNotFoundError:
        pass


def _vacuum_into_snapshot(store: Any, snapshot_abs_path: str) -> None:
    """在写锁内执行 VACUUM INTO：拿住锁即此刻没有事务开着。"""
    with store.write_lock:
        store._connection.execute("VACUUM INTO ?", (snapshot_abs_path,))


def _write_snapshot(store: Any, snapshot_abs_path: str) -> int:
    """一次写出快照并回读大小：建父目录 → 清旧件 → 写锁内 VACUUM INTO。"""
    _prepare_snapshot_parent(snapshot_abs_path)
    _discard_existing_snapshot(snapshot_abs_path)
    _vacuum_into_snapshot(store, snapshot_abs_path)
    return os.stat(snapshot_abs_path).st_size


def snapshot_vault(
    service: Canvas,
    snapshot_abs_path: str,
    expected_workspace_dir: Any,
) -> dict[str, int]:
    """把活库快照到指定路径，返回 `{"sizeBytes": 快照大小}`。

    工作区守卫先于任何磁盘动作；通过后由 `_write_snapshot` 一次完成
    「建父目录 → 清旧件 → 写锁内 VACUUM INTO → 回读大小」。
    快照删除责任在调用方。
    """
    check_workspace(expected_workspace_dir, _bound_workspace_dir(service))
    size_bytes = _write_snapshot(service.vault_store, snapshot_abs_path)
    logger.info(
        "[vault] VACUUM INTO succeeded: %s (%sB) dir=%s",
        snapshot_abs_path,
        size_bytes,
        _bound_workspace_dir(service),
    )
    return {"sizeBytes": size_bytes}


def list_all_vault_rows_for_workspace(
    service: Canvas, expected_workspace_dir: Any
) -> list[dict[str, Any]]:
    """工作区守卫通过后返回全部资产行（按 path 序）。

    外部 HTTP 调用方必须带目录；无作用域的内部调用方走 `service.vault.list_all()`。
    """
    check_workspace(expected_workspace_dir, _bound_workspace_dir(service))
    return list(service.vault.list_all())


def _asset_hash_entry(row: Mapping[str, Any]) -> tuple[str, str] | None:
    """单行的去重键：只有 active 且 quick_hash 为真时才有值。"""
    if row.get("status") != "active":
        return None
    quick_hash = row.get("quick_hash")
    if not quick_hash:
        return None
    path_text = _js_template_text(row.get("path", _JS_UNDEFINED))
    size_text = _js_template_text(row.get("fileSize", _JS_UNDEFINED))
    return path_text, f"q:{quick_hash}:{size_text}"


def build_asset_hashes(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """path → `q:<quick_hash>:<fileSize>` 的去重键映射。

    非 active 或 quick_hash 为空的行静默跳过（调用方把“路径不在表里”当作不可去重）；
    同一 path 后出现者覆盖先出现者，与逐行赋值同序。
    """
    hashes: dict[str, str] = {}
    for row in rows:
        entry = _asset_hash_entry(row)
        if entry is not None:
            hashes[entry[0]] = entry[1]
    return hashes


def export_opencode_data(
    workspace_dir: str,
    log: logging.Logger,
    session_id: str | None = None,
) -> None:
    """会话导出的**恒空支**：本构建没有 OpenCode 会话库。

    没有库可读，导出永远走"跳过"分支并回 `None`；`session_id` 收下不用
    （会话子树属于本仓不存在的消费方），`workspace_dir` 只进日志语义。
    """
    log.info(
        "No OpenCode db — skipping session export "
        "(this build has no OpenCode session store)"
    )
    return None


def _zero_import_result() -> dict[str, int]:
    """空导入的四键结果。每次新起一份，别共享。"""
    return {
        "insertedSessions": 0,
        "insertedMessages": 0,
        "insertedParts": 0,
        "insertedTodos": 0,
    }


def import_opencode_data(
    payload: Mapping[str, Any],
    *,
    new_workspace_dir: str | None,
    old_workspace_dir: str | None,
    db_path: str | None,
    log: logging.Logger,
) -> dict[str, int]:
    """会话导入的**空支 + 不可用支**。

    执行序：① `format` 闸 → ② `sessions` 长度为零 ⇒ 四个 0 → ③（本构建没有
    会话表，明确拒绝）。

    `new_workspace_dir` / `old_workspace_dir` / `db_path` 由 DTO 校验后**收下、此支
    不消费**（消费它们的只有落库那条链）。`log` 在本支不落日志——空导入没有可记之事。
    """
    format_value = payload.get("format", _JS_UNDEFINED)
    if format_value != ARCHIVE_FORMAT:
        raise UnsupportedOpenCodeArchiveFormatError(
            f"Unsupported OpenCode archive format: {_js_template_text(format_value)}"
        )
    sessions = payload.get("sessions", _JS_UNDEFINED)
    if _js_array_length(sessions) == 0:
        return _zero_import_result()
    # 非空导入要落会话/消息/片段/待办四张表；本构建没有这些表，明确拒绝，
    # 而不是回一份假的成功结果。
    raise OpenCodeSessionStoreUnavailableError(
        "This build has no OpenCode session store; importing sessions is unavailable"
    )


def _js_basename(path_text: str) -> str:
    """路径的最后一段：**先剥尾部分隔符**再取。

    Why 不直接用 `os.path.basename`：尾分隔符路径（`…/index.sqlite/`）要给出
    `index.sqlite`，`os.path.basename` 给空串——守卫会多拒一格（行为分叉）。
    本机 `os.path` 是 ntpath（两种分隔符都认），纯分隔符那类边角两边都进守卫
    （都 ≠ `index.sqlite`），不承重。
    """
    stripped = path_text.rstrip("/\\")
    if stripped == "":
        return "" if path_text == "" else path_text[-1]
    return os.path.basename(stripped)


def _is_vault_db_path(db_path: str) -> bool:
    return os.path.isabs(db_path) and _js_basename(db_path) == VAULT_DB_FILENAME


def rewrite_vault_paths(
    db_path: str, renames: Sequence[Any], log: logging.Logger
) -> dict[str, int]:
    """在库存在且有改名项时，best-effort 改写 `path`/`candidate_path`。

    守卫要求绝对路径且文件名为 `index.sqlite`；库缺席或列表为空直接回 0。
    实际改写委托 `vault_store.path_rewrite`，单条失败由它 warn 后继续。
    """
    if not _is_vault_db_path(db_path):
        raise ValueError(f"refusing to rewrite non-vault db path: {db_path}")
    if not os.path.exists(db_path):
        log.info(f"vault path rewrite: no db at {db_path} — nothing to do")
        return {"rewritten": 0}
    if len(renames) == 0:
        return {"rewritten": 0}
    return rewrite_asset_paths(db_path, renames, log)


__all__ = [
    "ARCHIVE_FORMAT",
    "VAULT_DB_FILENAME",
    "OpenCodeSessionStoreUnavailableError",
    "UnsupportedOpenCodeArchiveFormatError",
    "WorkspaceMismatchError",
    "build_asset_hashes",
    "check_workspace",
    "export_opencode_data",
    "import_opencode_data",
    "list_all_vault_rows_for_workspace",
    "rewrite_vault_paths",
    "snapshot_vault",
]

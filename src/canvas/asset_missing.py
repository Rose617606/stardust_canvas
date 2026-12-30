"""missing 状态机三件的服务层：合并候选、删除死行、手工重新定位。

三支都建立在 `Vault` 之上，是存储门面之上的一层薄编排——与 `canvas/asset_surface.py`
（资产行面另一族的两条）同一层。**本模块不碰存储层**：合并要的那一串语句（依赖边改写
×2／清引用／删候选／迁移身份／写 metadata）由 `Vault.merge_missing_with_candidate` 在
**一个事务**里完成，这里只负责算出"合并成什么"。

## 取舍（每条一个理由）

1. **`asset_dependencies` 的两条去重/改写放在合并事务的最前面**
   （`vault_store/repo.py` 的 `AssetRepo.merge_missing_with_candidate`）：
   必须在删候选行之前跑——`child_id` / `parent_id` 的外键是 `ON DELETE CASCADE` /
   `SET NULL`（`src/canvas/vault_store/migrations/0001_stardust_vault.sql` 的 `asset_dependencies`），
   删行之后两条改写再也找不到该改的行；不跑等于静默毁血缘（候选的出边被级联删、
   入边被置空）。依赖边的写入者是 `canvas/media_asset_record.py` 的
   `insert_dependency_rows`。**不发事件**：
   这个边界不发布事件，也没有订阅者。
2. **不维护"这个 id 已并入谁"的进程内表**：本仓没有消费方。
3. **不造坏 metadata 的留证键**：这一层拿到的已经是读口解析过的 dict（坏值在
   `vault_store/repo.py` 的 `_split_metadata` 里落成 `{}` 并记一条 warn）——原始字节
   到不了这里，硬造一个留证键反而是发明。
4. **`type` 的合并**：`type` 在读口就被剥出成行上的独立键（`_split_metadata`）⇒
   合并结果是"missing 有字符串 `type` 就取它，否则继承候选的"（`_merged_missing_type`）。
   ⚠️ 一格到不了的边角：missing 行的 `__type` 是**非字符串**（只能手改文件造出来）时，
   读口按「是不是字符串」的判据判成 `None` ⇒ 走"继承候选"那一支；写侧本来也只写
   非空字符串（`vault_store/repo.py` 的 `_metadata_column_text`）。**不修**：两侧的
   判据一致，差别只在这个本来就写不出来的值上。
5. **异常消息塑形成 `ENOSPC: ...` 形状**（`_node_error_message`）：路由层的 500
   白名单是拿**消息文本**判的，Python 的 `str(OSError)` 里没有 `ENOSPC` / `EACCES`
   这串名字。理由与撤法都在那个函数的 docstring 里。
6. **拷入那一步自己搭排他创建**（`_copy_file_exclusive`）：Python 的
   `shutil.copyfile` 是无条件覆盖，而这一格要的是 `COPYFILE_EXCL` 语义
   （目标已存在就失败）。
7. **多一道：拷贝中途失败把刚建的目标删掉**（不留半截文件）。

## 三支的共同形状

- **前置校验全在开会话之前**（先判后做），失败抛 `MissingAssetRejectedError`，
  消息原样进 400 的体 —— 路由层按族把它收成 400（locate 另有 500 白名单，见
  `server/routers/asset_tags.py`）。
- **时钟**：这三支不自己取时钟，统一收 `now_ms` 参数（默认取
  `vault_reconcile._now_ms_default`，与 `vault_echo` 共用同一份实现）——不这么办，
  用例没法把 `updated_at` 钉成常量。
- **没有事件扇出**：本模块一行不发（事件发布方不在这个边界）。
"""

from __future__ import annotations

import errno
import logging
import ntpath
import os
import posixpath
from typing import Any, Mapping

from .asset_center.helpers import js_path_join
# Why 借这两支私有口：`vault.py` 里**已经写好的**助手——`_quick_hash` 是文件内容
# 指纹（前 4MB）、`_birthtime_ms` 是创建时刻（毫秒，取不到回 `None`）。重写一遍 =
# 两处会漂的同一份逻辑；`vault_echo` 借 `vault_reconcile._now_ms_default` 也是同一做法。
from .vault import (  # noqa: PLC2701
    ASSET_STATUS_ACTIVE,
    ASSET_STATUS_MISSING,
    Vault,
    _birthtime_ms,
    _quick_hash,
    infer_mime_type,
)
# 与 `vault.py` 的 `to_posix_relative` import 同一支、同一句 Why：路径归一只有一份
# 实现（在 `media_node`），路径形状必须与它一致（重写一份迟早分叉）。模块级 import
# 不成环——`media_node` 不 import 本模块，`vault.py` 早就这么引它了。
from .media_node import to_posix_relative
from .vault_reconcile import _now_ms_default  # noqa: PLC2701 —— 同一族，见上

logger = logging.getLogger(__name__)

# 拷贝的块大小。`shutil` 的默认值（64KB）与本仓其它分块读的地方无关，这里只是
# "别把大文件整个读进内存"（`_copy_file_exclusive` 的 Why）。
_COPY_CHUNK_BYTES = 1024 * 1024


class MissingAssetRejectedError(Exception):
    """missing 三件的业务拒绝 → 400（`BadRequestError` 的等价物）。

    这十几句话术各不同（"缺失资产 x 不存在" / "asset x is not in 'missing'
    state" / "candidate x is not 'active' (got y)" / "manual_locate：检测到路径越界，
    已拒绝：p" …）而**处置只有一种**：消息原样进 400 的体。所以这里**只有一个类**
    ——按消息分家会造出十几个没人按类型分支的类。
    """


def _now(now_ms: int | None) -> int:
    """这一次动作的时刻（毫秒）。默认取当前时刻（与对账族共用同一份实现）。"""
    return _now_ms_default() if now_ms is None else now_ms


def _node_error_code(error: BaseException) -> str | None:
    """异常的**机器可读名**（`ENOSPC` / `EACCES` / `SQLITE_BUSY`…）；取不到回 `None`。

    与 `repo` 的 `_is_row_conflict` 同一做法：两族各取各的机器名——`OSError` 走
    `errno.errorcode`（`errno.ENOSPC` → `"ENOSPC"`）、`sqlite3.Error` 走
    `sqlite_errorname`（较新版本的 Python 提供）。**取不到就是取不到**，不编。
    """
    name = getattr(error, "sqlite_errorname", None)
    if name:
        return str(name)
    error_number = getattr(error, "errno", None)
    if isinstance(error_number, int):
        return errno.errorcode.get(error_number)
    return None


def _node_error_message(error: BaseException) -> str:
    """把 Python 的异常塑形成 `ENOSPC: ...` 的**开头那一段**。

    Why 非做不可：路由层那句 500 白名单（`server/routers/asset_tags.py` 的
    `LOCATE_STORAGE_ERROR_RE`）是拿**消息文本**判的，而 Python 的 `str(OSError)` 只有
    数字（`[Errno 28] No space left on device`）——不补这一段，"磁盘满"会掉进 400
    那一支，白名单等于没写。

    机器名那一格见 `_node_error_code`；取不到名字就原样交 `str(error)`——**不编**。
    """
    name = _node_error_code(error)
    if name:
        return f"{name}: {error}"
    return str(error)


def _is_absolute_any_platform(path_value: str) -> bool:
    """两个平台各问一次绝对性：`ntpath.isabs` 或 `posixpath.isabs`。

    本机是 win32 ⇒ 两支同值；写成"两个平台各问一次"是为了让这段算术在别的平台上
    也答出同一件事（用例里那几条 `C:/…` 形状的输入不随跑测的机器变答案）。
    非字符串的输入由请求入口的单字符串 DTO 校验先挡（`@IsString()` 那一支，见
    `server/routers/asset_tags.py` 的 `_single_string_property_dto_message`）。
    """
    return ntpath.isabs(path_value) or posixpath.isabs(path_value)


def _merged_missing_type(missing_row: Mapping[str, Any], candidate_row: Mapping[str, Any]) -> Any:
    """合并结果里 `type` 取谁（覆盖方 missing 优先）。

    合并时 `__type` 当作普通 metadata 键处理（**覆盖方 missing 优先**）；读口把它剥成
    行上的独立键，于是这里的等价判据是"missing 有字符串 `type` 就用它，否则继承候选的"。
    """
    missing_type = missing_row.get("type")
    if isinstance(missing_type, str):
        return missing_type
    return candidate_row.get("type")


def merge_missing_candidate(
    vault: Vault,
    missing_id: str,
    candidate_id: str,
    now_ms: int | None = None,
) -> None:
    """把候选行的身份并进 missing 行，候选行随之删掉。

    四道前置闸，每一道都抛 → 400：

    1. missing 行不在册 → `缺失资产 <id> 不存在`；
    2. missing 行不是 `missing` 态 → `asset <id> is not in 'missing' state`
       （**这一句没有 `(got …)`**，与下面候选那一句不同——两句话术各自固定，别顺手统一）；
    3. 候选行不在册 → `候选资产 <id> 不存在`；
    4. 候选行不是 `active` → `candidate <id> is not 'active' (got <status>)`。

    第 5 条**只 warn 不拦**：missing 行上挂着的候选提示与调用方给的不是同一个 id 时，
    照**调用方**说的做（日志里写明 `honouring caller`）。

    过了闸就交给 `Vault.merge_missing_with_candidate`——那一串语句在一个写事务里
    （次序与逐条语义见 `AssetRepo.merge_missing_with_candidate` 的 docstring）。
    这里算两样：合并后的 `metadata`（`{**候选, **missing}`——**覆盖方是 missing**）
    与那一格的 `type`。
    """
    timestamp = _now(now_ms)
    missing = vault.get(missing_id)
    if missing is None:
        raise MissingAssetRejectedError(f"缺失资产 {missing_id} 不存在")
    if missing.get("status") != ASSET_STATUS_MISSING:
        raise MissingAssetRejectedError(f"asset {missing_id} is not in 'missing' state")
    candidate = vault.get(candidate_id)
    if candidate is None:
        raise MissingAssetRejectedError(f"候选资产 {candidate_id} 不存在")
    if candidate.get("status") != ASSET_STATUS_ACTIVE:
        raise MissingAssetRejectedError(
            f"candidate {candidate_id} is not 'active' (got {candidate.get('status')})"
        )
    hinted = missing.get("candidate_asset_id")
    if hinted is not None and hinted != candidate_id:
        logger.warning(
            "merge_missing_candidate: candidate mismatch -- missing row hints %s but caller supplied "
            "%s; honouring caller",
            hinted,
            candidate_id,
        )
    merged_metadata = {**(candidate.get("metadata") or {}), **(missing.get("metadata") or {})}
    vault.merge_missing_with_candidate(
        missing_id,
        candidate,
        merged_metadata,
        _merged_missing_type(missing, candidate),
        timestamp,
    )


def remove_missing_asset(vault: Vault, missing_id: str, now_ms: int | None = None) -> None:
    """把一条 missing 行从库里**删掉**（死行唯一的出口）。

    三处契约：**不在册静默**（调用方拿到的是 201 `{ok:true}`，与"删掉了"同形）、
    非 missing 态抛 400（这一句**有** `(got …)`，与 `merge_missing_candidate` 的第 2
    句不同——两句各自固定）、按 id 硬删。

    ★ 用 `Vault.delete_row_by_path(row["path"])` 实现按 id 删除：`path` 列上有
    UNIQUE，行是刚从 `get` 里取出来的，按路径删到的就是同一行。这一跳的代价是
    "行上的 path 必须是可用字符串"——写侧有 `vault.py` 的
    `_assert_row_path_is_usable` 把门。删不动（恒不该发生）**记一条 warn**，不静默。

    ⚠️ **本支不看时钟**（`now_ms` 收下不用）：这条 DELETE 一个时间戳都不盖，
    收这个参数只为三支同一个签名。
    """
    row = vault.get(missing_id)
    if row is None:
        return
    if row.get("status") != ASSET_STATUS_MISSING:
        raise MissingAssetRejectedError(
            f"asset {missing_id} is not in 'missing' state (got {row.get('status')})"
        )
    if not vault.delete_row_by_path(row.get("path")):
        logger.warning(
            "remove_missing_asset: delete missed for %s (path=%r); the row is still in the vault",
            missing_id,
            row.get("path"),
        )


def locate_missing_asset(
    vault: Vault,
    workspace_dir: str | os.PathLike[str],
    missing_id: str,
    new_path: str,
    now_ms: int | None = None,
    gate: Any = None,
) -> None:
    """手动重新定位一条 missing 行。

    路径算术也归这里：

    - 输入的路径是绝对路径时，先归成工作区相对路径（`_to_posix_relative`）；否则原样；
    - 反斜杠一律换成 `/`；
    - `escaped_workspace` = 归一后的路径以 `..` 开头，或仍是绝对路径；
    - `is_external` = **输入是绝对路径** 且 `escaped_workspace`。

    两句判据各管一段，**不是同一个问题**：第一段只在"给的本来就是绝对路径"时归一；
    `escaped_workspace` 是"归一之后还在不在工作区里"。`is_external` 要**两件都真**
    ——绝对路径 + 逃出去了。工作区内的绝对路径（归一后不带 `..`）走的是**区内那一支**。

    两支：区内 → `_manual_locate`（改绑现有行）；区外 → `_locate_external`（拷进来再改绑）。
    """
    timestamp = _now(now_ms)
    if _is_absolute_any_platform(new_path):
        # 跨盘符时 `os.path.relpath` 会抛 `ValueError`；`to_posix_relative` 内部已经
        # 把那一格兜成"回绝对路径"的同结果。
        raw_rel_path = _to_posix_relative(workspace_dir, new_path)
    else:
        raw_rel_path = new_path
    new_rel_path = raw_rel_path.replace("\\", "/")
    escaped_workspace = new_rel_path.startswith("..") or _is_absolute_any_platform(new_rel_path)
    is_external = _is_absolute_any_platform(new_path) and escaped_workspace
    if is_external:
        _locate_external(vault, workspace_dir, missing_id, new_path, timestamp, gate)
    else:
        _manual_locate(vault, workspace_dir, missing_id, new_rel_path, timestamp)


def _to_posix_relative(workspace_dir: str | os.PathLike[str], abs_or_rel: str) -> str:
    """把绝对路径归成工作区相对路径——用本仓**已经测过**的那一支。

    `media_node.to_posix_relative` 含跨盘符兜底与"非字符串抛 TypeError"；
    `vault.py` import 它时写的是同一句 Why。它判绝对用的是**平台**那一支
    （`os.path.isabs`）——本机 win32；`_is_absolute_any_platform` 那边两个平台各问
    一次，是为了让调用点的判据显形（不依赖"本机是哪台"这个隐含前提）。
    """
    return to_posix_relative(workspace_dir, abs_or_rel)


def _manual_locate(
    vault: Vault,
    workspace_dir: str | os.PathLike[str],
    missing_id: str,
    new_rel_path: str,
    now_ms: int,
) -> None:
    """工作区内的重新定位：改绑现有行（**不新建行**）。

    逐段：

    1. 反斜杠先归一，missing 行两道闸（不在册 / 不是 missing 态）；
    2. **路径穿越拒绝**：把路径相对化（`_js_path_relative_dot`）之后看 `..` 与绝对
       ——跨盘符的 `ValueError` 按"回绝对路径"那一支兜（下一句的绝对判据会把它拒掉）；
    3. `stat` 目标（失败 → `manual_locate: cannot stat <abs>: <err>`）；
    4. **占位判定**：那个路径上已经有**别人**的行 → 走**合并**（把占位行当候选并进
       这一行），**不再往下走**；
    5. 指纹三件套（`_quick_hash` / `infer_mime_type` / `stat`）→ `mark_active` **全量那一支**
       （带 `name`/`birthtimeMs`/`quickHash`/`mimeType`，所以四格一起刷），行回到 `active`。
    """
    missing = vault.get(missing_id)
    if missing is None:
        raise MissingAssetRejectedError(f"缺失资产 {missing_id} 不存在")
    if missing.get("status") != ASSET_STATUS_MISSING:
        raise MissingAssetRejectedError(f"asset {missing_id} is not in 'missing' state")
    # ⚠️ 这一句排在两道闸**之后**：一条不在册的 id 配一条穿越路径时，答的是"行不在"，
    # 不是"穿越被拒"。
    normalised = _js_path_relative_dot(new_rel_path)
    if normalised.startswith("..") or _is_absolute_any_platform(normalised):
        raise MissingAssetRejectedError(f"manual_locate：检测到路径越界，已拒绝：{new_rel_path}")
    abs_path = js_path_join(os.fspath(workspace_dir), new_rel_path)
    try:
        stat_result = os.stat(abs_path)
    except OSError as error:
        raise MissingAssetRejectedError(
            f"manual_locate: cannot stat {abs_path}: {_node_error_message(error)}"
        ) from error
    occupant = vault.get_by_path(new_rel_path)
    if occupant is not None and occupant.get("id") != missing.get("id"):
        # 占位行当候选并进这一行（走合并那一支：`merge_missing_candidate`）。
        merge_missing_candidate(vault, str(missing.get("id")), str(occupant.get("id")), now_ms)
        return
    try:
        quick_hash = _quick_hash(abs_path)
    except OSError as error:
        raise MissingAssetRejectedError(
            f"manual_locate：计算 quickHash 失败：{abs_path}（{_node_error_message(error)}）"
        ) from error
    vault.mark_active(
        missing.get("id"),
        {
            "path": new_rel_path,
            "size": stat_result.st_size,
            # mtime 毫秒值走 `st_mtime_ns` 整除（`vault._mtime_ms` 的同一份逻辑：
            # 浮点乘 1000 会在亚毫秒上进位；向下取整只在写口做一次）。
            "mtimeMs": _mtime_ms(stat_result),
            "devId": _finite_or_none(stat_result.st_dev),
            "inode": _finite_or_none(stat_result.st_ino),
            "name": posixpath.basename(new_rel_path),
            "birthtimeMs": _birthtime_ms(stat_result),
            "quickHash": quick_hash,
            "mimeType": infer_mime_type(abs_path),
        },
        now_ms,
    )


def _locate_external(
    vault: Vault,
    workspace_dir: str | os.PathLike[str],
    missing_id: str,
    src_abs_path: str,
    now_ms: int,
    gate: Any,
) -> None:
    """工作区**外**的定位：把外部文件拷进工作区，再走区内那一支。

    四步：

    1. 在工作区内**取名**：missing 行原来那个目录 ＋ 源文件的 basename，撞名加 `(n)`
       （`Vault.unique_path`）；
    2. **先标记后拷**：`expect_add(dest_rel)`——拷贝会唤起监听器的 `add` 回声，那一笔
       要被抑制（理由见 `vault_echo` 模块 docstring）；
    3. 排他拷贝（`COPYFILE_EXCL`）：**拷**不是**移**（外部原件原样留着）；
    4. 改绑同一行（`_manual_locate`）：`asset_id` / metadata 不变。

    两处失败各自"烧标记"：拷失败与改绑失败（后者连带把刚拷进来的那一份删掉——回滚）。
    **先烧标记、再删文件**是固定次序。
    """
    missing = vault.get(missing_id)
    if missing is None:
        raise MissingAssetRejectedError(f"缺失资产 {missing_id} 不存在")
    status = missing.get("status")
    if status != ASSET_STATUS_MISSING:
        raise MissingAssetRejectedError(
            f"asset {missing_id} is not in 'missing' state (got {status})"
        )
    dest_dir_rel = posixpath.dirname(str(missing.get("path") or ""))
    # `ntpath.basename` 两种分隔符都认；`posixpath.basename` 会把 `C:\a\b.png`
    # 整个当名字——这一格必须用 ntpath。
    base_name = ntpath.basename(src_abs_path)
    named = f"{dest_dir_rel}/{base_name}" if dest_dir_rel else base_name
    # `unique_path` 走的是"盘上有没有 / 表里有没有"两问 ＋ `(n)` 序号。它收的是
    # **一个含目录的名字**（`splitext` 对 `sub/x.png` 照样只切扩展名）。
    dest_rel = vault.unique_path(named)
    dest_abs = js_path_join(os.fspath(workspace_dir), dest_rel)
    os.makedirs(os.path.dirname(dest_abs), exist_ok=True)
    resolved_gate = _expect_add(gate, dest_rel)
    try:
        _copy_file_exclusive(src_abs_path, dest_abs)
    except OSError as error:
        _burn_expected_add(resolved_gate, dest_rel)
        message = _node_error_message(error)
        # 文案里机器名出现两次（括号里一次、消息开头再一次）——**保留这处重复**，
        # 别去重。
        error_code = _node_error_code(error)
        logger.error(
            "locate_external copy failed for %s: %s → %s (errno=%s): %s",
            missing_id,
            src_abs_path,
            dest_abs,
            error_code or "unknown",
            error,
        )
        raise MissingAssetRejectedError(
            f"locate_external：复制失败：{src_abs_path} \u2192 {dest_abs}"
            f"{f'（{error_code}）' if error_code else ''}：{message}"
        ) from error
    try:
        _manual_locate(vault, workspace_dir, missing_id, dest_rel, now_ms)
    except Exception as error:  # noqa: BLE001 —— 改绑失败要把刚拷进来的那份回滚掉
        _burn_expected_add(resolved_gate, dest_rel)
        try:
            os.remove(dest_abs)
        except OSError as remove_error:
            logger.warning(
                "locate_external rollback: failed to remove orphan copy %s: %s",
                dest_abs,
                remove_error,
            )
        logger.error(
            "locate_external rebind failed for %s → %s: %s", missing_id, dest_rel, error
        )
        raise


def _expect_add(gate: Any, dest_rel: str) -> Any:
    """标记"接下来那个 add 是我自己写的"；没有监听器时**跳过**并回 `None`。

    闸取不到（本进程没有活着的监听器）时跳过标记**不是失败**：没有 fs 事件源，
    就没有回声要抑制——`file_ops.py` 的 `_delete_row_by_api` 对同一格的处理是
    "照旧动行、记一条 debug"。
    """
    resolved = gate if gate is not None else _current_echo_gate()
    if resolved is None:
        logger.debug(
            "locate_external: no live watcher subscription; the echo marker is skipped "
            "(no fs event source, nothing to suppress): %s",
            dest_rel,
        )
        return None
    resolved.expect_add(dest_rel)
    return resolved


def _burn_expected_add(gate: Any, dest_rel: str) -> None:
    """把标记烧掉（`gate.echo.consume_expected_add`）。

    走 `gate.echo`（`AssetEventGate.echo` 是公开成员）：`consume_expected_add` 在闸上
    没有转发口，而 `file_ops.py` 的 `_with_unlink_guard` 早就在直接读
    `subscription.echo` 了（同一做法）。
    """
    if gate is None:
        return
    gate.echo.consume_expected_add(dest_rel)


def _current_echo_gate() -> Any:
    """进程里活着的那道事件闸；没有（或半截链）回 `None`。

    **延迟 import**：`canvas` 在 `server` 下面，模块级 import 会成环——`file_ops.py`
    的 `_with_unlink_guard` 也是同一句 Why。`current_watcher_subscription` 的
    docstring 自己就把 `expect_add` / `expect_unlink` 的"**将来 API 写侧那两个生产者
    口**"点了名（见 `src/server/entry.py` 的 `current_watcher_subscription`）——本文件
    就是那个 `expect_add` 的调用点。
    """
    from server.entry import current_watcher_subscription  # noqa: PLC0415 —— 见 docstring

    subscription = current_watcher_subscription()
    if subscription is None:
        return None
    gate = subscription.gate
    if gate is None:
        # 半截链（构造器跑到一半就有人来定位，同 `WatcherSubscription` 那扇窗）：
        # 跳过标记比"标到一张马上被丢掉的表上"安全，后果只是那一笔 add 走常规入册。
        logger.warning(
            "locate_external: watcher subscription is not fully assembled; the echo marker "
            "is skipped"
        )
        return None
    return gate


def _copy_file_exclusive(source: str, destination: str) -> None:
    """排他拷贝：目标已存在就抛 `FileExistsError`（`COPYFILE_EXCL` 语义）。

    Why 自己搭：`shutil.copyfile` 是**无条件覆盖**，而这一格的全部意义就是"绝不覆盖"
    （目标名是刚用 `unique_path` 挑出来的空位，跳到既有文件上等于毁别人的数据）。
    `os.open(..., O_CREAT | O_EXCL)` 是内核级的"独占创建"，查与建之间没有窗口。
    分块拷贝（1MB）而不是 `read()` 一把——外部件可以是几个 GB 的视频。

    ⚠️ 本仓多一道：中途失败把刚建的那个目标删掉（不留半截文件——那半截会被监听器
    当新文件入册）。
    """
    with open(source, "rb") as source_handle:
        # 目标已存在 ⇒ `os.open` 自己抛 `FileExistsError`（`EEXIST`，与 `COPYFILE_EXCL`
        # 语义一致），调用方按 OSError 一族收。
        destination_fd = os.open(
            destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        )
        try:
            with os.fdopen(destination_fd, "wb") as destination_handle:
                while True:
                    chunk = source_handle.read(_COPY_CHUNK_BYTES)
                    if not chunk:
                        break
                    destination_handle.write(chunk)
        except BaseException:
            _remove_quietly(destination)
            raise


def _remove_quietly(path_value: str) -> None:
    """尽力删掉一个半截文件；删不掉只记日志（回滚路径不该盖住原始异常）。"""
    try:
        os.remove(path_value)
    except OSError:
        logger.warning("failed to remove the partial copy at %s", path_value, exc_info=True)


def _js_path_relative_dot(path_value: str) -> str:
    """把路径相对化到当前目录。

    跨盘符时 `os.path.relpath` 会抛 `ValueError` ⇒ 兜成"原样返回"，下一句的绝对
    判据会把它拒掉——两支同结果。
    """
    try:
        return os.path.relpath(path_value, ".")
    except ValueError:
        return path_value


def _mtime_ms(info: os.stat_result) -> int:
    """mtime 毫秒值向下取整（`Math.floor` 语义）——走 `st_mtime_ns` 整除（不是浮点乘 1000）。

    与 `vault._mtime_ms` 的 Why 同源：浮点乘会进位，同一份没变过的文件两次 stat 可能
    差 1 毫秒。`mark_active` 那一格自己还会 `_floor_ms` 一次，两处都保留。
    """
    nano = getattr(info, "st_mtime_ns", None)
    if nano is not None:
        return int(nano) // 1_000_000
    return int(float(info.st_mtime) * 1000)


def _finite_or_none(value: Any) -> Any:
    """有限数值才回原值，其余回 `None`（`Number.isFinite(x) ? x : null` 的等价物；
    布尔不算数值）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    return None


__all__ = [
    "MissingAssetRejectedError",
    "locate_missing_asset",
    "merge_missing_candidate",
    "remove_missing_asset",
]

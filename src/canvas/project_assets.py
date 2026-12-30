r"""项目资产锚定族：把工作区外的文件锚进 `project-assets/`，维护锚点账本与写侧传播。

锚定把源文件以硬链接（跨卷/无权限时退 copy）落到工作区 `project-assets/` 下，
按源文件幂等：重锚同一文件回到同一锚点路径。带 assetId + projectFolderName 的
锚定同时写锚点账本（vault 的 `projectAssetAnchors` 键）；只带 path 的走无账本锚定。

## 关键语义

- **锚定不经过 import-external 入册**：入册会发 `asset_changed` → 画布重载长出
  节点——"添加到 agent"绝不能动画面。锚定 = 硬链接（copy 兜底）、零 vault 资产
  写入、零事件。
- **按源文件幂等**：重锚同一文件回到同一路径（账本身份匹配 / 硬链接 inode 匹配 /
  size+mtime 匹配），chat 的 by-path 去重才持续生效。
- **账本身份**（assetId + projectFolderName 双携带）：写 `projectAssetAnchors`
  账本，写侧传播（content-replaced / deleted / rekeyed）够得着。
- **逐条失败不炸批**：per-file 错误落 `errors[]`，回执 200/201。
- **propagate 每事件失败不炸批**：五个计数器全出、恒 200/201。

## 结构适配

- **账本存 `vault.json` 的 `projectAssetAnchors` 键**：本仓库 vault 是 JSON 索引
  （vault.py 模块 docstring），canvasTags / textVersions 同一种存法。行形状为
  camelCase 投影。
- **`source_rel_for` 的基准目录 = 工作区根**（`project_folder_name` 不参与计算）。
  越界判据（rel 以 `..` 开头或为绝对路径 → basename）与兜底不变。
- **`track_existing` 的锚点支不建**：本仓库没有物化 / 快照 staging 能力。锚点路径
  进来抛 `TrackAnchorMaterializeUnavailableError`（`ProjectAssetAnchorUnavailableError`
  子类，`server/app.py` 的 `map_error_to_http` 已注册 500
  `PROJECT_ASSET_ANCHOR_UNAVAILABLE`，与 media-node 同一条判据）——**响亮地失败**，
  不给指错方向的 404。
- **文档创建时的首版本记账不建**：fire-and-forget + catch 吞错、无观察面。
- **媒体探测不建**：track 回执与入册 metadata 不带 width/height/durationMs。
- **`track_existing` 的路径校验 = 词法**；不含 media 包那层 realpath 加固（那属
  媒体面自己的防线）。
- **启动期锚点对账 + 回填不建**：依赖 `project-assets.sqlite` 索引（只读
  打开）；不是路由面。
- **时间戳出处**：账本 `createdAt` / `updatedAt` 用毫秒时间戳，本模块 `_now_ms`
  同口径。
"""

from __future__ import annotations

import copy
import json
import logging
import os
import posixpath
import shutil
import stat as stat_module
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from canvas import internal_storage
from canvas.errors import ProjectAssetAnchorUnavailableError
from canvas.files_import import ASSET_MODEL_IMPORTED, EXT_TYPE_MAP
from canvas.media_node import PROJECT_ASSET_ANCHOR_DIRS, to_posix_relative
from canvas.value_semantics import trim_text

logger = logging.getLogger(__name__)

# ── 常量（去重后缀上限 / 日志前缀）────────────────────────────────────

MAX_ANCHOR_DEDUP_SUFFIX = 1000
ANCHOR_LOG = "[project-asset-anchor]"

# `atomic_relink` 的临时名后缀；资产遍历跳过它。
ANCHOR_TMP_RELINK_SUFFIX = ".tmp-relink"

# ── 账本读改写的串行闸（并发丢更新防护）───────────────────────────────

# Why 需要进程级锁：`anchor_ledgered` 的「读整块 → 改 → 写回整块」由两条 HTTP
# 请求各自在 `asyncio.to_thread` 里并发执行（同一服务进程、不同线程），两次读之间
# 没有任何互斥——后写者会用旧快照把先写者的行整块盖掉（静默丢更新）。锁必须覆盖
# **整个读改写窗口**，且优先与读写口共用同一把：真 `Vault` 的 `_index_lock` 就是
# `VaultStore.write_lock`（`Vault.project_asset_anchors` 读口与
# `set_project_asset_anchors` 写口用的都是它），所以进程内所有账本/资产写口会
# 在这把锁上排队。拿不到时（测试替身等没有 store 的 vault）退回本模块锁——同一
# 进程内的两个请求仍被串行化。
_ANCHOR_LEDGER_FALLBACK_LOCK = threading.RLock()


class AnchorLedgerLockInvariantError(RuntimeError):
    """真 vault 上的账本锁接线不变量被破坏——**响亮失败**，不许静默降级。

    Why：`anchor_ledgered` / `propagate_project_asset_events` 的「读整块 → 改 →
    写回整块」必须与 `Vault.project_asset_anchors` / `set_project_asset_anchors`
    的读写口进**同一把** `RLock`。退回模块锁只串行化本模块的调用方，挡不住
    `Vault` 自己的读写口——丢更新窗口会重新打开，且接口仍回 201。
    """


def _anchor_ledger_lock(vault: Any) -> Any:
    """返回覆盖账本读写的进程级锁：vault 与读写口共用的那把（`_index_lock`）。

    **不变量守卫**：真 `Vault` 同时带 `_store`（`VaultStore`）与
    `_index_lock`，且后者必须**就是** `store.write_lock` 那个对象。不一致
    （含缺 `_index_lock`）时记 error 日志并抛 `AnchorLedgerLockInvariantError`
    ——绝不静默退回模块锁：那样两发并发会重新丢更新，而回执仍是 201。

    测试替身没有 `_store`（不该被当成真 vault 来断言接线），退回模块锁；
    同一进程内本模块的两个调用仍被串行化，注释见
    `_ANCHOR_LEDGER_FALLBACK_LOCK` 上方。
    """
    store = getattr(vault, "_store", None)
    if store is None:
        return _ANCHOR_LEDGER_FALLBACK_LOCK
    lock = getattr(vault, "_index_lock", None)
    store_lock = getattr(store, "write_lock", None)
    if store_lock is None or lock is not store_lock:
        logger.error(
            "%s ledger lock invariant broken: vault._index_lock=%r is not "
            "store.write_lock=%r (vault=%s) — refusing to fall back to the "
            "module lock",
            ANCHOR_LOG,
            lock,
            store_lock,
            type(vault).__name__,
        )
        raise AnchorLedgerLockInvariantError(
            "_anchor_ledger_lock: vault._index_lock must be vault._store.write_lock "
            f"(got _index_lock={lock!r}, store.write_lock={store_lock!r})"
        )
    return lock


# ── 异常（上游异常在本边界换成 Python 异常 + 路由映射）───────────────


class ProjectAssetPathTraversalError(Exception):
    """路径越界那一格——400，message 为 `检测到路径越界：<rel>`
    （**带** rel 尾巴；`files_read_service` 的越界异常类措辞不带尾巴）。"""


class TrackFileNotFoundError(Exception):
    """`track_existing` 的 404 那一格——message 为
    `文件不存在：<relativePath>`。"""


class TrackEnrollFailedError(Exception):
    """`track_existing` 入册被拒那一格——500，message 为
    `资产入册失败：<relativePath>（<reason>）`。"""


class TrackAnchorMaterializeUnavailableError(ProjectAssetAnchorUnavailableError):
    """track 收到一条项目资产锚点路径，而物化能力本仓库未建——500。

    子类化 `ProjectAssetAnchorUnavailableError`：`server/app.py` 的
    `map_error_to_http` 按 isinstance 命中同一格
    `PROJECT_ASSET_ANCHOR_UNAVAILABLE`，不需要新接线。message 与本格措辞对齐
    （不是 placement 那句）。
    """

    def __init__(self, path: str) -> None:
        self.path = path
        Exception.__init__(
            self,
            f'暂不支持跟踪项目资产锚点："{path}"。'
            "该锚定资产无法快照到工作区中。",
        )


# ── 辅助 ─────────────────────────────────────────────────────────────────


def has_non_empty_string(value: Any) -> bool:
    """字符串且 trim 后非空。

    trim 用 `trim_text`（空白字符白名单窄于 Python strip，与 mention_search 同一
    口径）。
    """
    return isinstance(value, str) and len(trim_text(value)) > 0


def has_provenance(metadata: Any) -> bool:
    """四键（model / source_tool / backend / model_id）任一非空真值。"""
    if not isinstance(metadata, Mapping):
        return False
    return any(
        has_non_empty_string(metadata.get(key))
        for key in ("model", "source_tool", "backend", "model_id")
    )


def is_safe_project_folder_name(name: Any) -> bool:
    """项目文件夹名是否安全：非空、不是 `.`/`..`、不含 `/`、`\\`、NUL。"""
    return (
        isinstance(name, str)
        and len(name) > 0
        and name != "."
        and name != ".."
        and "/" not in name
        and "\\" not in name
        and "\0" not in name
    )


def normalize_project_asset_anchor_path(value: str) -> str | None:
    """把项目资产锚点路径归一成 POSIX 相对路径；不是锚点路径回 None。

    与 `media_node.is_project_asset_anchor_path` 同一函数族（那个只回布尔），
    这里要**归一后的路径**本体（track 的锚点支要用）。排除规则同
    `canvas/media_node.py` 的 `is_project_asset_anchor_path` 的 docstring。
    """
    posix = value.replace("\\", "/")
    if not posix or posixpath.isabs(posix):
        return None
    normalized = posixpath.normpath(posix.removeprefix("./"))
    if not any(
        normalized.startswith(anchor + "/") for anchor in PROJECT_ASSET_ANCHOR_DIRS
    ):
        return None
    if normalized in PROJECT_ASSET_ANCHOR_DIRS or normalized.endswith("/"):
        return None
    return normalized


# ── 账本 ─────────────────────────────────────────────────────────────────
#
# Why 账本是一个 dict[anchorRelPath → row]：冲突键是 `anchorRelPath`（upsert
# 按它覆盖），按身份查与按路径查各自线性扫 / 直取——行数规模（锚点数）与
# "先写对再写快"的次序都支持这个形状。行字段为 camelCase 投影。


def get_anchor_by_identity(
    rows: Mapping[str, dict[str, Any]], asset_id: str, project_folder: str
) -> dict[str, Any] | None:
    """按（assetId, projectFolder）身份查账本行。"""
    for row in rows.values():
        if row.get("assetId") == asset_id and row.get("projectFolder") == project_folder:
            return row
    return None


def get_anchor_by_path(
    rows: Mapping[str, dict[str, Any]], anchor_rel_path: str
) -> dict[str, Any] | None:
    """按锚点相对路径查账本行。"""
    return rows.get(anchor_rel_path)


def list_all_anchors(rows: Mapping[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """全部账本行，按 (projectFolder, assetId) 排序。"""
    return sorted(
        rows.values(),
        key=lambda row: (row.get("projectFolder", ""), row.get("assetId", "")),
    )


def delete_anchor_by_path(
    rows: dict[str, dict[str, Any]], anchor_rel_path: str
) -> bool:
    """按锚点相对路径删行；返回删没删到。"""
    return rows.pop(anchor_rel_path, None) is not None


def upsert_anchor(
    rows: dict[str, dict[str, Any]], input_row: Mapping[str, Any], *, now_ms: int
) -> None:
    """按冲突键 upsert 一行账本。

    两步语义：先删**同身份（assetId + projectFolder）且锚点路径不同**的旧行；
    再按 `anchorRelPath` 冲突键写入。覆盖更新时不改 `createdAt`——已有行的
    创建时间保留。
    """
    anchor_rel_path = input_row["anchorRelPath"]
    for key in [
        key
        for key, row in rows.items()
        if row.get("assetId") == input_row.get("assetId")
        and row.get("projectFolder") == input_row.get("projectFolder")
        and key != anchor_rel_path
    ]:
        del rows[key]
    existing = rows.get(anchor_rel_path)
    created_at = existing.get("createdAt", now_ms) if existing is not None else now_ms
    rows[anchor_rel_path] = {**dict(input_row), "createdAt": created_at, "updatedAt": now_ms}


def load_anchor_rows(vault: Any) -> dict[str, dict[str, Any]]:
    """账本当前行（副本）。没建过回 `{}`。"""
    rows = vault.project_asset_anchors()
    if not isinstance(rows, dict):
        return {}
    return copy.deepcopy(rows)


def save_anchor_rows(vault: Any, rows: Mapping[str, dict[str, Any]]) -> None:
    """整份替换账本（`set_project_asset_anchors`，与资产行同一次 `replace_durably`）。"""
    vault.set_project_asset_anchors(rows)


def _now_ms() -> int:
    return int(time.time() * 1000)


# ── 锚定 ─────────────────────────────────────────────────────────────────


def anchor_project_assets(
    items: list[dict[str, Any]],
    workspace_dir: str,
    vault: Any,
    *,
    link: Callable[[str, str], None] = os.link,
) -> dict[str, Any]:
    """把一批绝对路径文件锚进工作区。

    Why 逐条 try：per-file 失败落 `errors[]`，一批里照回其余成功（与
    import-external 入册同一处理方式）。回执 `errors` 键**只在有错误时出现**。
    """
    anchored: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for item in items:
        try:
            abs_path = item.get("path")
            if not os.path.isabs(abs_path):
                errors.append({"path": abs_path, "error": "Path must be absolute"})
                continue
            src_stat = os.stat(abs_path)
            if not stat_module.S_ISREG(src_stat.st_mode):
                errors.append(
                    {"path": abs_path, "error": "只能锚定常规文件"}
                )
                continue
            if item.get("assetId") and item.get("projectFolderName"):
                if not is_safe_project_folder_name(item["projectFolderName"]):
                    errors.append({"path": abs_path, "error": "Invalid projectFolderName"})
                    continue
                anchored.append(
                    anchor_ledgered(
                        abs_path,
                        src_stat,
                        item["assetId"],
                        item["projectFolderName"],
                        workspace_dir,
                        vault,
                        link=link,
                    )
                )
            else:
                logger.info(
                    "%s unledgered anchor (no assetId) for %s",
                    ANCHOR_LOG,
                    os.path.basename(abs_path),
                )
                anchor, _mode = anchor_one_project_asset(
                    abs_path, src_stat, workspace_dir, link=link
                )
                anchored.append(anchor)
        except Exception as error:  # noqa: BLE001 — 逐条 catch 后 warn + errors
            logger.warning("%s failed to anchor %s: %s", ANCHOR_LOG, abs_path, error)
            errors.append({"path": abs_path, "error": str(error)})
    result: dict[str, Any] = {"ok": True, "anchored": anchored}
    if errors:
        result["errors"] = errors
    return result


def anchor_ledgered(
    abs_path: str,
    src_stat: os.stat_result,
    asset_id: str,
    project_folder_name: str,
    workspace_dir: str,
    vault: Any,
    *,
    link: Callable[[str, str], None] = os.link,
) -> dict[str, Any]:
    """带账本锚定一个文件。

    Why 同一身份重锚时锚点路径**稳定**：原地刷新链接（源身份变了就 relink），
    而不是再铸一个 `(N)` 兄弟——chat 的 by-path 去重与历史引用跨源更新照常工作。
    """
    # Why 整段圈进同一临界区：读口、改、写口之间必须无窗口——两发并发
    # `POST /api/files/anchor-project-asset` 各走一个线程，读到的若是同一份旧块，
    # 后写者会整块盖掉先写者。锁是 vault 读写口共用的那把，见 `_anchor_ledger_lock`。
    with _anchor_ledger_lock(vault):
        rows = load_anchor_rows(vault)
        source_rel_path = source_rel_for(project_folder_name, abs_path, workspace_dir)
        existing = get_anchor_by_identity(rows, asset_id, project_folder_name)
        if existing is not None:
            anchor_abs = _anchor_abs(workspace_dir, existing["anchorRelPath"])
            stale = is_anchor_stale(existing, anchor_abs, src_stat)
            link_mode = existing["linkMode"]
            if stale is not None:
                link_mode = atomic_relink(abs_path, anchor_abs, src_stat, link=link)
                logger.info(
                    "%s re-anchored asset=%s anchor=%s mode=%s ino=%s\u2192%s reason=%s",
                    ANCHOR_LOG,
                    asset_id,
                    existing["anchorRelPath"],
                    link_mode,
                    existing.get("srcIno") if existing.get("srcIno") is not None else "-",
                    src_stat.st_ino,
                    stale,
                )
            upsert_anchor(
                rows,
                {
                    "anchorRelPath": existing["anchorRelPath"],
                    "assetId": asset_id,
                    "projectFolder": project_folder_name,
                    "sourceRelPath": source_rel_path,
                    "srcIno": src_stat.st_ino,
                    "srcSize": src_stat.st_size,
                    "srcMtimeMs": _mtime_ms(src_stat),
                    "linkMode": link_mode,
                },
                now_ms=_now_ms(),
            )
            save_anchor_rows(vault, rows)
            return {
                "path": existing["anchorRelPath"],
                "filename": posixpath.basename(existing["anchorRelPath"]),
            }
        anchor, mode = anchor_one_project_asset(abs_path, src_stat, workspace_dir, link=link)
        upsert_anchor(
            rows,
            {
                "anchorRelPath": anchor["path"],
                "assetId": asset_id,
                "projectFolder": project_folder_name,
                "sourceRelPath": source_rel_path,
                "srcIno": src_stat.st_ino,
                "srcSize": src_stat.st_size,
                "srcMtimeMs": _mtime_ms(src_stat),
                "linkMode": mode,
            },
            now_ms=_now_ms(),
        )
        save_anchor_rows(vault, rows)
        logger.info(
            "%s anchored asset=%s project=%s anchor=%s mode=%s ino=%s size=%s",
            ANCHOR_LOG,
            asset_id,
            project_folder_name,
            anchor["path"],
            mode,
            src_stat.st_ino,
            src_stat.st_size,
        )
        return anchor


def source_rel_for(project_folder_name: str, abs_path: str, workspace_dir: str) -> str:
    """诊断用的 POSIX relPath：相对**工作区根**求 rel。

    `project_folder_name` 不参与计算（调用面保留该参数）。越界判据：rel 以 `..`
    开头或为绝对路径 → 回 basename。兜底不变。
    """
    rel = to_posix_relative(workspace_dir, abs_path)
    if rel.startswith("..") or os.path.isabs(rel):
        return os.path.basename(abs_path)
    return rel


def is_anchor_stale(
    row: Mapping[str, Any], anchor_abs: str, src_stat: os.stat_result
) -> str | None:
    """账本锚点对**当前源 stat** 的陈旧判定。

    回原因字符串（logged）或 None（新鲜）。三格：锚点文件缺失 → 重建；
    hardlink 模式 inode/dev 漂移 → 源被替换；copy 模式 size+mtime 漂移 → 副本
    不再匹配（copy 兜底不保留 mtime，认领时用 utime 对齐，所以这条判据成立）。
    """
    try:
        anchor_stat = os.lstat(anchor_abs)
    except FileNotFoundError:
        return "anchor-missing"
    if row.get("linkMode") == "hardlink":
        if (
            anchor_stat.st_ino != src_stat.st_ino
            or anchor_stat.st_dev != src_stat.st_dev
        ):
            return "inode-drift"
        return None
    if (
        anchor_stat.st_size != src_stat.st_size
        or anchor_stat.st_mtime_ns != src_stat.st_mtime_ns
    ):
        return "copy-drift"
    return None


def atomic_relink(
    src_abs: str,
    anchor_abs: str,
    src_stat: os.stat_result,
    *,
    link: Callable[[str, str], None] = os.link,
) -> str:
    """原子地把锚点重新指向源。

    硬链接到一个临时名（EXDEV / EPERM 等一切链接错误退 copy + utime），再一步
    替换到锚点路径——读者永远看不到"锚点缺失"。替换失败时清掉 tmp 再抛。
    """
    tmp = f"{anchor_abs}{ANCHOR_TMP_RELINK_SUFFIX}"
    try:
        os.unlink(tmp)
    except OSError:
        pass
    try:
        link(src_abs, tmp)
        mode = "hardlink"
    except OSError:
        shutil.copyfile(src_abs, tmp)
        try:
            os.utime(tmp, ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns))
        except OSError:
            pass
        mode = "copy"
    try:
        os.replace(tmp, anchor_abs)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return mode


def anchor_one_project_asset(
    abs_path: str,
    src_stat: os.stat_result,
    workspace_dir: str,
    *,
    link: Callable[[str, str], None] = os.link,
) -> tuple[dict[str, Any], str]:
    """锚定一个文件，撞名加 `(N)`。

    每个候选的复用判据：同 inode+dev = 这份文件早先的硬链接；同 size+mtime =
    早先的 copy 兜底（认领时用 utime 对齐 mtime，这条才成立）。同名不同文件两条
    都不中 → 下一个序号。抢占是竞态安全的：硬链接 / 排他创建都是原子
    create-if-absent，输掉竞态表现为 EEXIST → 回到同一候选重看占用者。
    """
    anchor_dir = str(
        internal_storage.internal_subpath(
            workspace_dir, "project-assets", for_write=True
        )
    )
    os.makedirs(anchor_dir, exist_ok=True)
    source_name = os.path.basename(abs_path)
    stem, extension = os.path.splitext(source_name)
    i = 0
    while i <= MAX_ANCHOR_DEDUP_SUFFIX:
        candidate = os.path.join(
            anchor_dir, source_name if i == 0 else f"{stem}({i}){extension}"
        )
        existing: os.stat_result | None = None
        try:
            existing = os.lstat(candidate)
        except FileNotFoundError:
            pass
        if existing is not None:
            same_inode = (
                existing.st_ino == src_stat.st_ino and existing.st_dev == src_stat.st_dev
            )
            same_copy = (
                existing.st_size == src_stat.st_size
                and existing.st_mtime_ns == src_stat.st_mtime_ns
            )
            if same_inode or same_copy:
                return (
                    {
                        "path": to_posix_relative(workspace_dir, candidate),
                        "filename": os.path.basename(candidate),
                    },
                    "hardlink" if same_inode else "copy",
                )
            i += 1
            continue
        claimed = claim_anchor_candidate(abs_path, candidate, src_stat, link=link)
        if claimed is not None:
            return (
                {
                    "path": to_posix_relative(workspace_dir, candidate),
                    "filename": os.path.basename(candidate),
                },
                claimed,
            )
        # 抢占输掉（EEXIST）——停在同一个候选：下一轮 lstat 会看到赢家并按其
        # 复用判据走。
    raise RuntimeError(f"无法为 {source_name} 找到可用的锚点名称")


def claim_anchor_candidate(
    src: str,
    candidate: str,
    src_stat: os.stat_result,
    *,
    link: Callable[[str, str], None] = os.link,
) -> str | None:
    """原子认领候选。

    硬链接先行（免费、共享 inode——同卷常见情形）；其余链接错误（EXDEV 跨卷、
    怪文件系统的 EPERM）退**排他 copy**（`open("xb")` 即 O_EXCL 语义）。输掉
    竞态（EEXIST）回 None，调用方重看占用者；其余错误抛。
    """
    try:
        link(src, candidate)
        return "hardlink"
    except FileExistsError:
        return None
    except OSError:
        pass
    try:
        with open(src, "rb") as source_handle, open(candidate, "xb") as target_handle:
            shutil.copyfileobj(source_handle, target_handle)
    except FileExistsError:
        return None
    try:
        os.utime(candidate, ns=(src_stat.st_atime_ns, src_stat.st_mtime_ns))
    except OSError:
        pass
    return "copy"


def _anchor_abs(workspace_dir: str, anchor_rel_path: str) -> str:
    """账本锚点相对路径 → 绝对路径（账本行是我们自己写的词法安全相对路径，
    不需要再校验越界）。"""
    return os.path.join(workspace_dir, *anchor_rel_path.split("/"))


def _mtime_ms(src_stat: os.stat_result) -> int:
    """mtime 的**整数**毫秒（向下取整）。"""
    return src_stat.st_mtime_ns // 1_000_000


# ── 传播 ─────────────────────────────────────────────────────────────────


def propagate_project_asset_events(
    events: list[dict[str, Any]],
    workspace_dir: str,
    vault: Any,
    *,
    link: Callable[[str, str], None] = os.link,
) -> dict[str, Any]:
    """把写侧的资产事件传播到锚点与账本。

    写侧（`<project>/.assets/` 的唯一写者）在使锚点失效的变更后调这里：
    content-replaced 重链接、deleted 拆锚点删行、rekeyed 把账本行搬到新身份。
    **每事件失败绝不炸批**，每动作与失败都记 `[project-asset-anchor]` 日志。
    计数器五键（relinked / rekeyed / removed / noop / failed）全出。
    """
    result: dict[str, Any] = {
        "ok": True,
        "relinked": 0,
        "rekeyed": 0,
        "removed": 0,
        "noop": 0,
        "failed": 0,
    }
    # Why 整段圈进同一临界区：与 `anchor_ledgered` 共用同一把账本锁。
    # propagate 的「读整块 → 改 → 写回整块」若与 anchor 的读改写在时间上交错，
    # 后写者会用旧快照把先写者的行整块盖掉——两发都回 201，行却静默丢失。
    # 锁覆盖 load 与**每次** save 之间；RLock 可重入，save 内部的写口重入无碍。
    with _anchor_ledger_lock(vault):
        rows = load_anchor_rows(vault)
        for event in events:
            try:
                if (
                    not event.get("assetId")
                    or not event.get("projectFolderName")
                    or not is_safe_project_folder_name(event["projectFolderName"])
                    or event["type"] == "rekeyed"
                    and not event.get("previousAssetId")
                ):
                    logger.warning(
                        "%s propagate: malformed event %s",
                        ANCHOR_LOG,
                        json.dumps(event, ensure_ascii=False),
                    )
                    result["failed"] += 1
                    continue
                lookup_id = (
                    event["previousAssetId"]
                    if event["type"] == "rekeyed"
                    else event["assetId"]
                )
                row = get_anchor_by_identity(rows, lookup_id, event["projectFolderName"])
                if row is None:
                    result["noop"] += 1
                    continue
                if event["type"] == "deleted":
                    anchor_abs = _anchor_abs(workspace_dir, row["anchorRelPath"])
                    try:
                        os.unlink(anchor_abs)
                    except FileNotFoundError:
                        pass
                    delete_anchor_by_path(rows, row["anchorRelPath"])
                    save_anchor_rows(vault, rows)
                    result["removed"] += 1
                    logger.info(
                        "%s propagate: removed anchor=%s asset=%s (source deleted)",
                        ANCHOR_LOG,
                        row["anchorRelPath"],
                        event["assetId"],
                    )
                    continue
                if event["type"] == "content-replaced":
                    src_abs = event.get("sourcePath")
                    if not src_abs or not os.path.isabs(src_abs):
                        logger.warning(
                            "%s propagate: content-replaced without absolute sourcePath asset=%s",
                            ANCHOR_LOG,
                            event["assetId"],
                        )
                        result["failed"] += 1
                        continue
                    src_stat = os.stat(src_abs)
                    anchor_abs = _anchor_abs(workspace_dir, row["anchorRelPath"])
                    mode = atomic_relink(src_abs, anchor_abs, src_stat, link=link)
                    upsert_anchor(
                        rows,
                        {
                            "anchorRelPath": row["anchorRelPath"],
                            "assetId": event["assetId"],
                            "projectFolder": event["projectFolderName"],
                            "sourceRelPath": source_rel_for(
                                event["projectFolderName"], src_abs, workspace_dir
                            ),
                            "srcIno": src_stat.st_ino,
                            "srcSize": src_stat.st_size,
                            "srcMtimeMs": _mtime_ms(src_stat),
                            "linkMode": mode,
                        },
                        now_ms=_now_ms(),
                    )
                    save_anchor_rows(vault, rows)
                    result["relinked"] += 1
                    logger.info(
                        "%s propagate: relinked anchor=%s asset=%s mode=%s ino=%s\u2192%s",
                        ANCHOR_LOG,
                        row["anchorRelPath"],
                        event["assetId"],
                        mode,
                        row.get("srcIno") if row.get("srcIno") is not None else "-",
                        src_stat.st_ino,
                    )
                    continue
                if event["type"] == "rekeyed":
                    collision = get_anchor_by_identity(
                        rows, event["assetId"], event["projectFolderName"]
                    )
                    if collision is not None and collision["anchorRelPath"] != row["anchorRelPath"]:
                        delete_anchor_by_path(rows, row["anchorRelPath"])
                        logger.warning(
                            "%s propagate: rekey collision \u2014 kept anchor=%s for asset=%s, retired ledger row for %s (file kept)",
                            ANCHOR_LOG,
                            collision["anchorRelPath"],
                            event["assetId"],
                            row["anchorRelPath"],
                        )
                    else:
                        upsert_anchor(
                            rows,
                            {
                                "anchorRelPath": row["anchorRelPath"],
                                "assetId": event["assetId"],
                                "projectFolder": event["projectFolderName"],
                                "sourceRelPath": row["sourceRelPath"],
                                "srcIno": row["srcIno"],
                                "srcSize": row["srcSize"],
                                "srcMtimeMs": row["srcMtimeMs"],
                                "linkMode": row["linkMode"],
                            },
                            now_ms=_now_ms(),
                        )
                        logger.info(
                            "%s propagate: rekeyed anchor=%s asset=%s\u2192%s",
                            ANCHOR_LOG,
                            row["anchorRelPath"],
                            event["previousAssetId"],
                            event["assetId"],
                        )
                    save_anchor_rows(vault, rows)
                    result["rekeyed"] += 1
                    continue
                logger.warning(
                    "%s propagate: unknown event type %s",
                    ANCHOR_LOG,
                    str(event["type"]),
                )
                result["failed"] += 1
            except Exception as error:  # noqa: BLE001 — 每事件 catch 后 failed++ + warn
                result["failed"] += 1
                logger.warning(
                    "%s propagate: event failed asset=%s type=%s: %s",
                    ANCHOR_LOG,
                    event.get("assetId") if event.get("assetId") else "?",
                    event.get("type") if event.get("type") else "?",
                    error,
                )
    logger.info(
        "%s propagate: events=%s relinked=%s rekeyed=%s removed=%s noop=%s failed=%s",
        ANCHOR_LOG,
        len(events),
        result["relinked"],
        result["rekeyed"],
        result["removed"],
        result["noop"],
        result["failed"],
    )
    return result


# ── 记录（track）──────────────────────────────────────────────────────────


def track_existing(
    relative_path: str,
    options: Mapping[str, Any] | None,
    workspace_dir: str,
    vault: Any,
) -> dict[str, Any]:
    """记录一个**已经住在工作区里**的文件为资产。

    调用场景：MCP 工具下载/拷进会话子目录后调它。幂等：`relativePath` 已在册 →
    回现有资产（无 provenance 时补 `model: imported`）。与按 URL 入册的区别：
    调用方已把文件写盘，我们只入册；与 import-external 的区别：源**已在工作区内**
    （不 copy）。
    """
    anchor_rel_path = normalize_project_asset_anchor_path(relative_path)
    if anchor_rel_path is not None:
        # 锚点路径需要物化成工作区快照；本仓库没有物化 + 快照 staging 能力——
        # 响亮失败，不给"指错方向的 404"（与 media-node 同一条判据）。
        raise TrackAnchorMaterializeUnavailableError(relative_path)
    abs_path = _track_safe_resolve(workspace_dir, relative_path)
    if not os.access(abs_path, os.F_OK):
        raise TrackFileNotFoundError(f"文件不存在：{relative_path}")
    existing = vault.get_by_path(relative_path)
    if existing is not None:
        existing_metadata = existing.get("metadata") or {}
        if not has_provenance(existing_metadata):
            merged_metadata = {**existing_metadata, "model": ASSET_MODEL_IMPORTED}
            if options is not None and options.get("description"):
                merged_metadata["description"] = options["description"]
            updated = {**existing, "metadata": merged_metadata}
            # 已有资产的行内 metadata 更新走 `commit_changes`（与 tag_service
            # 走同一个写口）。
            vault.commit_changes([updated], vault.canvas_tags())
            return {
                "ok": True,
                "id": updated["id"],
                "path": updated["path"],
                "type": updated["type"],
                "metadata": updated.get("metadata") or {},
            }
        return {
            "ok": True,
            "id": existing["id"],
            "path": existing["path"],
            "type": existing["type"],
            "metadata": existing_metadata,
        }
    extension = os.path.splitext(relative_path)[1].lower()
    file_type = EXT_TYPE_MAP.get(extension)
    metadata: dict[str, Any] = {"model": ASSET_MODEL_IMPORTED}
    if options is not None and options.get("description"):
        metadata["description"] = options["description"]
    # 媒体探测不建 → width/height/durationMs 缺席。
    outcome = vault.enroll_asset(abs_path, metadata=metadata)
    if outcome.kind == "rejected":
        raise TrackEnrollFailedError(
            f"资产入册失败：{relative_path}（{outcome.reason}）"
        )
    # 文档创建时的首版本记账不建（fire-and-forget）。
    record = outcome.record
    return {
        "ok": True,
        "id": record["id"],
        "path": record["path"],
        "type": file_type if file_type is not None else "file",
        "metadata": record.get("metadata") or {},
    }


def _track_safe_resolve(workspace_dir: str, relative_path: str) -> str:
    """词法解析 relative_path 并拒绝越界路径（400）。

    解析 = `abspath(base)` 拼接后 `normpath`；越界 = 相对结果以 `..` 开头或仍是
    绝对路径。跨盘符兜底与 media 包的 `_relative_escapes` 同一条（Python
    `os.path.relpath` 跨盘符抛 ValueError → 当越界拒）。
    """
    base = os.path.abspath(workspace_dir)
    resolved = os.path.normpath(os.path.join(base, relative_path))
    try:
        relative = os.path.relpath(resolved, base)
    except ValueError:
        relative = resolved
    if relative.startswith("..") or os.path.isabs(relative):
        raise ProjectAssetPathTraversalError(f"检测到路径越界：{relative_path}")
    return resolved


__all__ = [
    "ANCHOR_LOG",
    "ANCHOR_TMP_RELINK_SUFFIX",
    "MAX_ANCHOR_DEDUP_SUFFIX",
    "ProjectAssetPathTraversalError",
    "TrackAnchorMaterializeUnavailableError",
    "TrackEnrollFailedError",
    "TrackFileNotFoundError",
    "anchor_ledgered",
    "anchor_one_project_asset",
    "anchor_project_assets",
    "atomic_relink",
    "claim_anchor_candidate",
    "delete_anchor_by_path",
    "get_anchor_by_identity",
    "get_anchor_by_path",
    "has_non_empty_string",
    "has_provenance",
    "is_anchor_stale",
    "is_safe_project_folder_name",
    "list_all_anchors",
    "load_anchor_rows",
    "normalize_project_asset_anchor_path",
    "propagate_project_asset_events",
    "save_anchor_rows",
    "source_rel_for",
    "track_existing",
    "upsert_anchor",
]

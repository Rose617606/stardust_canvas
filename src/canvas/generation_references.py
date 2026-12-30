r"""生成请求里的参考素材**路径** → **资产 id**（本地半边）。

## 这一件在链上的位置

`POST /api/generate/image|video`（`server/routers/generation.py`）→ **本文件** →
vault（按路径查行、查不到就入册）→ 卡的 `data.reference*Ids` →
执行器 `_reference_paths`（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._reference_paths`，读的就是**资产 id**）
→ 引擎载荷（本地件：`image_paths` 与 `video_paths` 上传远端并注入）。

Why 要这一跳：生成 DTO 的四个 path 数组（`image_paths` / `text_paths` / …）是**路径**，
而执行器读的是**资产 id**——两者之间原本**没有任何一处**做转换（本仓 `referenceImageIds`
的写入方只有占位卡那条链，而它的入参本来就是 id）。

## 判定表

| 位置 | 判据 | 本文件做法 |
|---|---|---|
| 空表 | 入参为空 | 回空表 |
| 逐条 best-effort | 每条自带 try/catch，**只丢这一条**、不炸整批 | 同（丢的那条记 warning——禁止静默失败） |
| URL | `http://` / `https://` 开头 ⇒ 跳过（CDN 引用走 params，不在这里） | 同（大小写不敏感） |
| 画布引用 URI | 画布引用 URI ⇒ 跳过 | 同（`group_execution.is_canvas_reference_uri`） |
| 物化目录 | 落在物化目录下 ⇒ 跳过 | 同（`canvas_references.CANVAS_REFERENCE_MATERIALIZED_DIRS`） |
| 归一 | POSIX 风格归一 | `posixpath.normpath(to_posix_relative(...))` |
| 越界 | 以 `..` 开头或绝对路径 ⇒ 跳过 | 同 |
| 临时目录 | 落在临时目录下 ⇒ 跳过 | 同 |
| 查库 | 按路径命中 ⇒ 用那一行 | `Vault.get_by_path`（同一条 `WHERE path = ?`，软删被它滤掉） |
| 没命中 | 幂等入册（与 watcher 竞态安全） | `Vault.enroll_asset`（同一族幂等入册；**拒绝不抛**，回 `EnrollOutcome`） |

## 三处**记录**的差异（不是漏读）

1. **`projectReferenceSnapshots` 那一格不做**：命中快照就直接取 `snapshot.assetId` 的捷径
   本文件没有请求上下文（`src/canvas/service.py` 的
   `Canvas.materialize_project_asset_reference` 在本仓是 `NotImplementedError`）⇒ 项目锚点路径
   （`.stardust/project-assets/…`）**照普通工作区路径走**（查库 → 入册），
   与"快照缺失时在完成阶段物化"那一支同结果。
2. **`resolveMedia(raw)` 的模糊匹配不做**：那一跳会纠"幻觉前缀"、按 basename 找文件；
   本文件只做词法越界闸（`asset_center/workspace_path.py` 的 `safe_resolve`）。
   对不上就查不到、入册也只会回一条 `rejected`（记 warning）——**不猜**。
3. **`expectedType` / `deduplicate` / `preservePositions` 三个选项不采纳**：
   本包对齐的两个调用点**都没传 options** ⇒ 行为等价。

⚠️ 顺序**保持**（先查库、后入册）：入册会给盘上新造一条资产行，先查那一跳让
"已经入过册的引用"零额外写；反过来的后果是每次生成都给同一张图**再插一行**。
"""

from __future__ import annotations

import logging
import os
import posixpath
from collections.abc import Sequence
from typing import Any

from . import internal_storage
from .canvas_references import CANVAS_REFERENCE_MATERIALIZED_DIRS
from .group_execution import is_canvas_reference_uri
from .media_asset_record import resolve_input_path
from .media_node import to_posix_relative

logger = logging.getLogger(__name__)

# 物化目录前缀：直接 import 目录表，不另写字面量
# （两处漂了就是"物化件被当成普通引用再入一次册"）。
_MATERIALIZED_PREFIXES: tuple[str, ...] = tuple(
    f"{directory}/" for directory in CANVAS_REFERENCE_MATERIALIZED_DIRS
)

# URL 判据：`/^https?:\/\//i`（大小写不敏感）。
_HTTP_SCHEMES: tuple[str, ...] = ("http://", "https://")

# `.stardust/.tmp/` 那一跳：临时件整段排除在入册之外。
# 两种布局的目录名都要认；写路径不是这里判的事。
_TMP_PREFIXES: tuple[str, ...] = tuple(
    f"{relative}/"
    for relative in internal_storage.internal_relative_subpaths(".tmp")
)


def _is_http_url(value: str) -> bool:
    r"""`/^https?:\/\//i`：大小写不敏感。"""
    lowered = value.lower()
    return any(lowered.startswith(scheme) for scheme in _HTTP_SCHEMES)


def resolve_reference_asset_ids(
    *,
    vault: Any,
    workspace_dir: str | os.PathLike[str],
    paths: Sequence[str],
) -> list[str]:
    """路径数组 → 资产 id 数组（**逐条 best-effort**，丢的那条记 warning）。

    `vault` 就是 `Canvas.vault`（同步口，与画布服务**同一个实例**——见
    `engines/vault_assets.py` 那条"不许另建一份"的 Why）。调用方在**线程**里调它
    （`asyncio.to_thread`），与 `vault.py` 那条"`enroll_asset` 有五条路由在线程里调"
    的既成事实同形。

    出参**不去重、不补位**：去重与补位只在 `options.deduplicate` / `preservePositions`
    时才动，而两个调用点都没传（见模块 docstring 差异 3）。
    """
    base_dir = os.fspath(workspace_dir)
    if not paths:
        return []
    ids: list[str] = []
    for raw in paths:
        if not isinstance(raw, str) or raw == "":
            continue
        if _is_http_url(raw):
            continue
        # 归一用 `posixpath.normpath`（不是 `os.path.normpath`——后者在 Windows 上
        # 会把分隔符换成反斜杠，下面那句前缀判据就再也匹配不上；
        # 同一条 Why 在 `media_node.is_project_asset_anchor_path` 的 docstring 里）。
        direct_rel = posixpath.normpath(to_posix_relative(base_dir, raw))
        if is_canvas_reference_uri(raw) or direct_rel.startswith(_MATERIALIZED_PREFIXES):
            continue
        try:
            abs_ref = resolve_input_path(base_dir, direct_rel)
        except Exception as error:  # noqa: BLE001 — 逐条 best-effort：这一条丢掉
            logger.warning(
                "参考素材路径解析失败，按不可用跳过 path=%s: %s", raw, error
            )
            continue
        rel = to_posix_relative(base_dir, abs_ref)
        if rel.startswith("..") or os.path.isabs(rel) or rel.startswith(_TMP_PREFIXES):
            continue
        try:
            hit = vault.get_by_path(rel)
            if hit is not None:
                ids.append(hit["id"])
                continue
            outcome = vault.enroll_asset(abs_ref)
            if outcome.kind == "enrolled" and outcome.record is not None:
                ids.append(outcome.record["id"])
            else:
                logger.warning(
                    "参考素材入册被拒，按不可用跳过 path=%s reason=%s",
                    rel,
                    outcome.reason,
                )
        except Exception as error:  # noqa: BLE001 — 逐条 best-effort：只丢这一条
            logger.warning("参考素材查库/入册失败，按不可用跳过 path=%s: %s", rel, error)
    return ids


__all__ = ["resolve_reference_asset_ids"]

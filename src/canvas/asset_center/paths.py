"""资产中心根目录解析 + 目录布局常量。

符号名与客户端键一一对应（`data_root` ↔ `dataRoot`，其余同名）；本仓只做常量化
与类型化，不另立语义：

- **优先级**：`STARDUST_ASSET_CENTER_DIR` env → 配置入参 → `<STARDUST_DATA_DIR>/.asset-center`
  → `~/StardustCanvas/.asset-center`。env/入参**都要 trim 且
  非空才算设了**（`?.trim()` falsy 语义）。
- **trim 走 `trim_text`**（`value_semantics.py`）：JS trim 与 Python strip 空白集不同
  （BOM 一边去一边不去，value_semantics.py 模块 docstring 有核对差集）。
- **路径是纯字符串拼接**（`path.join` 的词法语义），不 resolve 不 realpath。
"""

from __future__ import annotations

import os
from pathlib import Path

from canvas.value_semantics import trim_text

# 资产中心兜底落在 `~/StardustCanvas`（顺序即层级）。
STARDUST_ROOT_SEGMENTS: tuple[str, ...] = ("StardustCanvas",)

# 资产中心的布局目录（顺序即相对路径的层级）。
ASSET_CENTER_LAYOUT_DIRS: tuple[str, ...] = ("meta", "attachments", "entities", ".video-streams")

# 资产中心的布局文件（`.archived` 是唯一一项）。
ASSET_CENTER_LAYOUT_FILES: tuple[str, ...] = (".archived",)

# env 名常量化（工程规范底线 #1：不许魔法字符串）。
STARDUST_ASSET_CENTER_DIR_ENV = "STARDUST_ASSET_CENTER_DIR"
STARDUST_DATA_DIR_ENV = "STARDUST_DATA_DIR"


def data_root() -> str | None:
    """既有 `dataRoot` 的对应：`STARDUST_DATA_DIR` trim 后非空才要，否则 None。"""
    value = os.environ.get(STARDUST_DATA_DIR_ENV)
    if value is None:
        return None
    trimmed = trim_text(value)
    return trimmed if trimmed != "" else None


def default_asset_center_root() -> str:
    """既有 `defaultAssetCenterRoot` 的对应：`<STARDUST_DATA_DIR>/.asset-center`，
    没有 data root 就回落 `~/StardustCanvas/.asset-center`。"""
    root = data_root()
    if root is not None:
        return os.path.join(root, ".asset-center")
    return os.path.join(str(Path.home()), *STARDUST_ROOT_SEGMENTS, ".asset-center")


def resolve_asset_center_root(configured_asset_center_dir: str | None = None) -> str:
    """既有 `resolveAssetCenterRoot` 的对应。

    Why 优先级是这个顺序（env > 入参 > 默认）：网关自己**不**读
    `globalStorage.config.assetCenterDirectory`（桌面主进程管它）；env 是 CI/dev
    覆盖与「主进程 patchConfig 后广播」的同一通道。
    """
    env_override = os.environ.get(STARDUST_ASSET_CENTER_DIR_ENV)
    if env_override is not None:
        env_trimmed = trim_text(env_override)
        if env_trimmed != "":
            return env_trimmed
    if configured_asset_center_dir is not None:
        configured_trimmed = trim_text(configured_asset_center_dir)
        if configured_trimmed != "":
            return configured_trimmed
    return default_asset_center_root()

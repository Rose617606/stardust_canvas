"""工作区内部目录与协议常量的单一底座：只认 `.stardust`。

本模块只提供判定与打开方式，不改任何调用点。规则只有一代：

- 目录：`<workspace>/.stardust` 是唯一的内部目录。
- 环境变量：只读 `STARDUST_*`。
- 引用 URI：只解析/生成 `stardust-ref:`。
- 临时件/边车：只认 `.stardust-*` 前缀。
"""

from __future__ import annotations

import os
import posixpath
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Final

PRIMARY_INTERNAL_DIR_NAME: Final = ".stardust"
# 读侧候选：只有当前代。
INTERNAL_DIR_NAMES: Final = (PRIMARY_INTERNAL_DIR_NAME,)
WRITE_INTERNAL_DIR_NAME: Final = PRIMARY_INTERNAL_DIR_NAME

PRIMARY_ENV_PREFIX: Final = "STARDUST_"
PRIMARY_CANVAS_REFERENCE_PREFIX: Final = "stardust-ref:"

PRIMARY_WRITER_REVISION_HEADER: Final = "x-stardust-canvas-writer-revision"
PRIMARY_CANVAS_VERSION_HEADER: Final = "x-stardust-canvas-version"
PRIMARY_CANVAS_BASE_VERSION_HEADER: Final = "x-stardust-canvas-base-version"
PRIMARY_WORKSPACE_IDENTITY_HEADER: Final = "x-stardust-workspace"
PRIMARY_WORKSPACE_INSTANCE_HEADER: Final = "x-stardust-workspace-instance"
PRIMARY_WORKSPACE_GENERATION_HEADER: Final = "x-stardust-workspace-generation"

# 临时件/边车文件名前缀：只在这里保留字面量，消费者一律 import。
PRIMARY_EXPORT_TEMP_PREFIX: Final = ".stardust-export-"
PRIMARY_UPLOAD_COMMIT_TEMP_PREFIX: Final = ".stardust-upload-commit-"
PRIMARY_UNDO_META_JSON_NAME: Final = ".stardust-meta.json"


def resolve_internal_dir(
    workspace_dir: str | Path, *, for_write: bool = False
) -> Path:
    """内部目录绝对路径（只有 `.stardust`）。"""
    return internal_dir_for_write(workspace_dir) if for_write else Path(
        workspace_dir
    ) / PRIMARY_INTERNAL_DIR_NAME


# ── 目录选择（单代：只有 `.stardust`）────────────────────────────────────


def internal_dir_names_for_read(workspace_dir: str | Path) -> tuple[str, ...]:
    """目录级读选择：只有当前代；保留元组形态供调用方统一解包。"""
    return (PRIMARY_INTERNAL_DIR_NAME,)


def internal_dir_name_for_read(workspace_dir: str | Path) -> str:
    """读目录名：恒为 `.stardust`。"""
    return PRIMARY_INTERNAL_DIR_NAME


def internal_dir_for_write(workspace_dir: str | Path) -> Path:
    """唯一写目标目录 `.stardust`。"""
    return Path(workspace_dir) / WRITE_INTERNAL_DIR_NAME


def internal_subpath(
    workspace_dir: str | Path, *parts: str, for_write: bool = False
) -> Path:
    """拼内部路径：读写都只落 `.stardust`。"""
    root = Path(workspace_dir)
    return (root / WRITE_INTERNAL_DIR_NAME).joinpath(*parts)


def internal_subpaths(workspace_dir: str | Path, *parts: str) -> tuple[Path, ...]:
    """读侧路径（单代，只返回一个）；保留元组形态供统一解包。"""
    return (internal_subpath(workspace_dir, *parts),)


def _normalize_internal_parts(parts: tuple[str, ...]) -> str:
    """把相对片段归一成 POSIX 形态；拒绝绝对路径与 `..` 越界（防拼出工作区外）。"""
    for part in parts:
        if not isinstance(part, str) or "\0" in part:
            raise ValueError(f"内部路径片段必须是非空字符串：{part!r}")
    joined = posixpath.join(*(part.replace("\\", "/") for part in parts))
    normalized = posixpath.normpath(joined)
    if normalized.startswith("/") or normalized == ".." or normalized.startswith("../"):
        raise ValueError(f"内部路径片段越界：{parts!r}")
    return "" if normalized == "." else normalized


def internal_relative_subpath(*parts: str) -> str:
    """相对工作区的内部路径（只有 `.stardust`）。"""
    suffix = _normalize_internal_parts(parts)
    return f"{WRITE_INTERNAL_DIR_NAME}/{suffix}" if suffix else WRITE_INTERNAL_DIR_NAME


def internal_relative_subpaths(*parts: str) -> tuple[str, ...]:
    """相对写法（单代，只返回一个）；保留元组形态供统一解包。"""
    suffix = _normalize_internal_parts(parts)
    return (f"{WRITE_INTERNAL_DIR_NAME}/{suffix}" if suffix else WRITE_INTERNAL_DIR_NAME,)


def internal_relative_path_regex(tail_pattern: str) -> re.Pattern[str]:
    """构造认 `.stardust` 前缀的正则；`tail_pattern` 是未转义的相对路径正则。"""
    return re.compile(rf"^(?:{re.escape(PRIMARY_INTERNAL_DIR_NAME)})/(?:{tail_pattern})$")


def split_internal_relative_path(value: str) -> tuple[str, str] | None:
    """拆出（目录名，目录内相对路径）；不是 `.stardust` 内部路径回 `None`。

    反斜杠先归一成 `/`：Windows 调用方可能带着平台分隔符进来。
    """
    if not isinstance(value, str):
        return None
    normalized = value.replace("\\", "/")
    name = PRIMARY_INTERNAL_DIR_NAME
    if normalized == name:
        return name, ""
    prefix = f"{name}/"
    if normalized.startswith(prefix):
        return name, normalized[len(prefix):]
    return None


def is_internal_relative_path(value: str) -> bool:
    """`True` 当且仅当第一段是内部目录名 `.stardust`。"""
    return split_internal_relative_path(value) is not None


def internal_path_restriction_message(value: str) -> str:
    """内部目录内容白名单的 403 文案（读写两处共用一份，避免各写一句漂开）。"""
    return (
        "工作区内部目录的访问受限：仅允许 "
        "tables/<id>.htable 与 texts/<name>.md"
        f"（收到：{value}）"
    )


def env_value(
    primary_name: str,
    *,
    environ: Mapping[str, str] | None = None,
    default: str | None = None,
) -> str | None:
    """只读 `STARDUST_*`。"""
    env = os.environ if environ is None else environ
    return env.get(primary_name, default)


def read_header(
    headers: Mapping[str, str],
    primary_name: str,
    legacy_name: str,
    *,
    default: str | None = None,
) -> str | None:
    """服务端双读请求头：新名优先、旧名回退；名字大小写不敏感。"""
    lowered = {key.lower(): value for key, value in headers.items()}
    if primary_name.lower() in lowered:
        return lowered[primary_name.lower()]
    return lowered.get(legacy_name.lower(), default)


def canvas_reference_payload(value: Any) -> str | None:
    """引用 URI 的载荷：只认 `stardust-ref:`；不是引用 URI 回 `None`。"""
    if not isinstance(value, str):
        return None
    if value.startswith(PRIMARY_CANVAS_REFERENCE_PREFIX):
        return value[len(PRIMARY_CANVAS_REFERENCE_PREFIX):]
    return None


def build_canvas_reference_uri(payload: str) -> str:
    """统一使用 `stardust-ref:`。"""
    return PRIMARY_CANVAS_REFERENCE_PREFIX + payload

"""模型目录记录与启动参数规划（首启托管 MVP 第 5 件）。

## 这一件回答什么

「托管 ComfyUI 该从哪些目录找模型、`--extra-model-paths-config` 指向哪。」
负责 **active 解析/事务写 + 记录 + 生成 extra_model_paths YAML**：不下载模型、不遍历真机磁盘。

## 语义约束

- `model-paths.json` 四键：`{schemaVersion:1, activeDirectory, directories, managedDataDirectory}`。
  保留已记录的绝对路径，追加两处 `userdata/models`，
  `activeDirectory` 缺省指向安装根那一份。
- YAML 两族键：`hub_local_comfyui_<i>`（本机已有的 ComfyUI 基目录，类别值带 `models/` 前缀）
  与 `hub_registered_models_<i>`（已记录的 models 根，类别值去掉 `models/` 前缀）。
  两族用同一张类别表，只是类别值的前缀方向相反（一个带 `models/`、一个去掉）。
- 路径用 `json.dumps` 转义：JSON 双引号串是合法 YAML 双引号标量，Windows 反斜杠也安全。
  所以不用为 YAML 另写一套路径转义。
- 一个来路都没有时不生成 YAML，并删掉旧文件；启动参数因此不追加
  `--extra-model-paths-config`。
- 本仓**刻意不挂载 custom_nodes**（它会执行任意代码），所以 18 类里没有它。
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from .constants import (
    ACTIVE_DIRECTORY_COMMIT_FAILED_CODE,
    LOCAL_MODELS_YAML_FILENAME,
    LOCAL_MODEL_SUBDIRS,
    MODEL_PATHS_FILENAME,
    MODEL_PATHS_SCHEMA_VERSION,
    MODEL_ROOT_ALIGNMENT_FILENAME,
    MODEL_ROOT_ALIGNMENT_SCHEMA_VERSION,
    MODELS_DIRNAME,
    PYTHON_EDGE_WHITESPACE,
    USERDATA_SUBDIR,
)
from .downloader import _unique_temporary_path

logger = logging.getLogger(__name__)

_YAML_INDENT: Final = "    "
_YAML_HEADER_COMMENT: Final = (
    "# 自动生成：本机已安装 ComfyUI 的模型目录；每次启动重新探测，请勿手改"
)

# activeDirectory 的来路码：上屏文案在前端，这里只给稳定机器码。
ACTIVE_SOURCE_USER: Final = "user"
ACTIVE_SOURCE_DEFAULT: Final = "default"
ACTIVE_SOURCE_INVALID_FALLBACK: Final = "invalid-fallback"
# 老配置分叉对齐的一次性提示码（前端映射成人话）。
ALIGNMENT_NOTICE_CODE: Final = "models-root-aligned"


class ModelPathsError(ValueError):
    """`model-paths.json` 写入/对齐失败；路由按 `code` 回稳定状态码。"""

    def __init__(self, code: str, message: str = "", *, http_status: int = 500) -> None:
        self.code = code
        self.http_status = http_status
        super().__init__(message or code)


@dataclass(frozen=True)
class ActiveDirectory:
    """解析后的当前模型根（**真源**：产品与 ComfyUI 共用同一值）。"""

    path: Path
    source: str
    raw: str | None
    exists: bool


@dataclass(frozen=True)
class LegacyAlignment:
    """老配置分叉被对齐一次的结果（只用于提示，不含任何写动作）。"""

    previous_active: str
    aligned_to: str


def local_models_yaml_path(root: str | Path) -> Path:
    return Path(root) / LOCAL_MODELS_YAML_FILENAME


def _absolute(path: str) -> str:
    return os.path.abspath(path)


def _write_json_atomic(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _unique_temporary_path(path)
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_error:
            logger.warning("清理 model-paths 临时文件失败：%s", cleanup_error)
        raise


def register_managed_paths(
    control_root: str | Path, install_root: str | Path
) -> tuple[str, ...]:
    """维护 `model-paths.json`，返回「除托管目录外」可喂给 extra_model_paths 的目录。

    返回值的口径：剔除 `managed_models`（它就是托管实例自己的
    `userdata/models`，不需要重复挂载）。
    """
    control = Path(control_root)
    raw = _load_raw_model_paths(control)
    directories = _write_model_paths(
        control_root,
        install_root,
        _absolute_directories(raw),
        raw.get("activeDirectory"),
    )
    managed_models = _managed_models_root(install_root)
    return tuple(directory for directory in directories if directory != managed_models)


def default_model_roots(
    control_root: str | Path, install_root: str | Path
) -> tuple[str, str]:
    """产品自带的两处模型根：`<control>/userdata/models` 与托管 `userdata/models`。"""
    control = Path(control_root)
    managed_data = _absolute(str(Path(install_root) / USERDATA_SUBDIR))
    return (
        _absolute(str(control / USERDATA_SUBDIR / MODELS_DIRNAME)),
        _absolute(str(Path(managed_data) / MODELS_DIRNAME)),
    )


def read_model_directories(
    control_root: str | Path, install_root: str | Path
) -> tuple[str, ...]:
    """`model-paths.json` 里**用户记录的**模型根（已剔除产品自带的两处）。

    只认绝对的字符串项（与 `register_managed_paths` 同一条判据）；坏 JSON／缺文件
    一律当「还没记录」。**只读**——探测与列表都不许借这条路改配置。
    """
    raw = _load_raw_model_paths(Path(control_root))
    defaults = {
        os.path.normcase(root) for root in default_model_roots(control_root, install_root)
    }
    return tuple(
        directory
        for directory in _absolute_directories(raw)
        if os.path.normcase(directory) not in defaults
    )


def write_model_directories(
    control_root: str | Path,
    install_root: str | Path,
    directories: Sequence[str],
) -> tuple[str, ...]:
    """把用户记录的模型根整表写回（四键形状不变；`activeDirectory` 原样保留）。

    产品自带的两处由本函数补回 `directories`；返回值＝用户目录（剔除自带两处）。
    """
    control = Path(control_root)
    raw = _load_raw_model_paths(control)
    _write_model_paths(control, install_root, directories, raw.get("activeDirectory"))
    return read_model_directories(control_root, install_root)


def _load_raw_model_paths(control: Path) -> dict[str, object]:
    try:
        raw = json.loads((control / MODEL_PATHS_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _absolute_directories(raw: dict[str, object]) -> list[str]:
    directories_raw = raw.get("directories")
    if not isinstance(directories_raw, list):
        return []
    return [
        _absolute(value)
        for value in directories_raw
        if isinstance(value, str) and os.path.isabs(value)
    ]


def _managed_models_root(install_root: str | Path) -> str:
    managed_data = _absolute(str(Path(install_root) / USERDATA_SUBDIR))
    return _absolute(str(Path(managed_data) / MODELS_DIRNAME))


# ---------- activeDirectory：解析 / 事务写 / 老配置对齐 ----------


def _invalid_active_reason(active: object) -> bool:
    """非空字符串但不可用（相对路径/控制字符/不是目录）。"""
    return (
        not isinstance(active, str)
        or active.strip(PYTHON_EDGE_WHITESPACE) == ""
        or any(ord(character) < 32 for character in active)
        or not os.path.isabs(active.strip(PYTHON_EDGE_WHITESPACE))
    )


def resolve_active_directory(
    control_root: str | Path, install_root: str | Path
) -> ActiveDirectory:
    """解析当前模型根（唯一解析口：下载/已装判定/目录页/启动参数都取这里）。

    无效值回退托管根并标 `invalid-fallback`（界面显式警告）；合法但不存在
    的路径**不回落**（宁可 unknown，也不把 100 GB 静默下到 C 盘）。
    """
    managed = Path(_managed_models_root(install_root))
    active = _load_raw_model_paths(Path(control_root)).get("activeDirectory")
    if active is None or (
        isinstance(active, str)
        and active.strip(PYTHON_EDGE_WHITESPACE) == ""
    ):
        return ActiveDirectory(managed, ACTIVE_SOURCE_DEFAULT, None, managed.is_dir())
    if _invalid_active_reason(active):
        return ActiveDirectory(
            managed, ACTIVE_SOURCE_INVALID_FALLBACK, str(active), managed.is_dir()
        )
    text = str(active).strip(PYTHON_EDGE_WHITESPACE)
    path = Path(os.path.abspath(str(Path(text).expanduser())))
    if path.exists() and not path.is_dir():
        # 文件不是模型根：同属配置不可用，不把文件当目录用。
        return ActiveDirectory(
            managed, ACTIVE_SOURCE_INVALID_FALLBACK, text, managed.is_dir()
        )
    source = (
        ACTIVE_SOURCE_DEFAULT
        if os.path.normcase(str(path)) == os.path.normcase(str(managed))
        else ACTIVE_SOURCE_USER
    )
    # 「恢复默认」写回托管根后仍是同一个真源，来路显示为产品默认。
    return ActiveDirectory(path, source, text, path.is_dir())


def write_active_directory(
    control_root: str | Path, install_root: str | Path, active: str | Path
) -> Path:
    """原子写 `activeDirectory`：保留 `directories`/`managedDataDirectory`。

    写后读回；不一致时用旧文件原始字节原子恢复，再报 commit-failed。
    `directories` 不新增、不移除（老额外根只为兼容 ComfyUI 继续挂载）。
    """
    control = Path(control_root)
    target = Path(os.path.abspath(str(Path(active).expanduser())))
    raw = _load_raw_model_paths(control)
    directories = raw.get("directories")
    preserved_directories = directories if isinstance(directories, list) else []
    managed_data = raw.get("managedDataDirectory")
    preserved_managed_data = (
        managed_data
        if isinstance(managed_data, str) and managed_data != ""
        else _absolute(str(Path(install_root) / USERDATA_SUBDIR))
    )
    payload: dict[str, object] = {
        "schemaVersion": MODEL_PATHS_SCHEMA_VERSION,
        "activeDirectory": str(target),
        "directories": preserved_directories,
        "managedDataDirectory": preserved_managed_data,
    }

    path = control / MODEL_PATHS_FILENAME
    try:
        original_bytes = path.read_bytes() if path.is_file() else None
    except OSError as error:
        logger.error("读取旧 model-paths.json 失败：%s", error, exc_info=True)
        raise ModelPathsError(
            ACTIVE_DIRECTORY_COMMIT_FAILED_CODE,
            "读取旧模型目录配置失败，未写入。",
        ) from error

    try:
        _write_json_atomic(path, payload)
    except OSError as error:
        logger.error("写 model-paths.json 失败：%s", error, exc_info=True)
        raise ModelPathsError(
            ACTIVE_DIRECTORY_COMMIT_FAILED_CODE,
            "写模型目录配置失败（旧文件保持原样）。",
        ) from error

    readback = _load_raw_model_paths(control)
    active = readback.get("activeDirectory")
    matched = (
        isinstance(active, str)
        and os.path.normcase(active) == os.path.normcase(str(target))
        and readback.get("directories") == preserved_directories
        and readback.get("managedDataDirectory") == preserved_managed_data
    )
    if not matched:
        _restore_original_bytes(path, original_bytes)
        raise ModelPathsError(
            ACTIVE_DIRECTORY_COMMIT_FAILED_CODE,
            "model-paths.json 读回校验不一致，已恢复旧配置。",
        )
    return target


def _restore_original_bytes(path: Path, original_bytes: bytes | None) -> None:
    """回滚到写前字节；恢复失败只记日志（GET 以磁盘真值为准）。"""
    try:
        if original_bytes is None:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = _unique_temporary_path(path)
        temporary.write_bytes(original_bytes)
        os.replace(temporary, path)
    except OSError as error:
        logger.error("恢复 model-paths.json 旧字节失败：%s", error, exc_info=True)


def align_legacy_active_directory(
    control_root: str | Path, install_root: str | Path
) -> LegacyAlignment | None:
    """老配置分叉：以 ComfyUI 实际使用的目录为准对齐一次。

    Why 以托管根为准：升级前启动 ComfyUI 从不传 `--models-directory`，
    它实际用的就是托管 `<install>/userdata/models`；标记文件保证只做一次。
    """
    control = Path(control_root)
    marker = control / MODEL_ROOT_ALIGNMENT_FILENAME
    if marker.exists():
        return None
    resolved = resolve_active_directory(control_root, install_root)
    if resolved.source != ACTIVE_SOURCE_USER:
        return None
    managed = Path(_managed_models_root(install_root))
    if os.path.normcase(str(resolved.path)) == os.path.normcase(str(managed)):
        return None

    write_active_directory(control_root, install_root, managed)
    _write_alignment_marker(control, resolved.path, notice_pending=True)
    return LegacyAlignment(
        previous_active=str(resolved.path), aligned_to=str(managed)
    )


def take_alignment_notice(control_root: str | Path) -> str | None:
    """取「已对齐一次」提示；取走即清 pending，保证只提示一次。"""
    control = Path(control_root)
    marker = control / MODEL_ROOT_ALIGNMENT_FILENAME
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("noticePending") is not True:
        return None
    try:
        _write_alignment_marker(
            control,
            Path(str(payload.get("previous", ""))),
            notice_pending=False,
            aligned_to=str(payload.get("alignedTo", "")),
        )
    except OSError as error:
        # 提示已经给出；清 pending 失败只影响下次是否重复提示，记日志不吞。
        logger.warning("清理模型根对齐提示标记失败：%s", error)
    return ALIGNMENT_NOTICE_CODE


def mark_alignment_done(control_root: str | Path) -> None:
    """新代码写过的 active 不再参与老配置对齐（防止下次启动把用户选择改回去）。"""
    control = Path(control_root)
    _write_alignment_marker(control, Path(""), notice_pending=False)


def _write_alignment_marker(
    control: Path,
    previous: Path,
    *,
    notice_pending: bool,
    aligned_to: str = "",
) -> None:
    control.mkdir(parents=True, exist_ok=True)
    _write_json_atomic(
        control / MODEL_ROOT_ALIGNMENT_FILENAME,
        {
            "schemaVersion": MODEL_ROOT_ALIGNMENT_SCHEMA_VERSION,
            "previous": str(previous),
            "alignedTo": aligned_to,
            "noticePending": notice_pending,
        },
    )


def _write_model_paths(
    control_root: str | Path,
    install_root: str | Path,
    directories: Sequence[str],
    active_raw: object,
) -> tuple[str, ...]:
    """写四键 `model-paths.json`；补产品自带两处并返回整表（含自带两处）。"""
    control = Path(control_root)
    managed_data = _absolute(str(Path(install_root) / USERDATA_SUBDIR))
    managed_models = _managed_models_root(install_root)
    default_models = _absolute(
        str(control / USERDATA_SUBDIR / MODELS_DIRNAME)
    )
    merged: list[str] = [
        _absolute(directory)
        for directory in directories
        if isinstance(directory, str) and os.path.isabs(directory)
    ]
    for models_root in (default_models, managed_models):
        if models_root not in merged:
            merged.append(models_root)

    if isinstance(active_raw, str) and os.path.isabs(active_raw):
        active = _absolute(active_raw)
    else:
        active = managed_models

    _write_json_atomic(
        control / MODEL_PATHS_FILENAME,
        {
            "schemaVersion": MODEL_PATHS_SCHEMA_VERSION,
            "activeDirectory": active,
            "directories": merged,
            "managedDataDirectory": managed_data,
        },
    )
    return tuple(merged)


def direct_model_subdirs(value: str) -> str:
    """把 `models/checkpoints/` 这类值改成相对 models 根的 `checkpoints/`。"""
    return "\n".join(
        line[len("models/") :] if line.startswith("models/") else line
        for line in value.splitlines()
    )


def build_local_models_yaml(
    bases: Sequence[str],
    model_roots: Sequence[str],
    detected_roots: Sequence[str] = (),
) -> str:
    """生成 `--extra-model-paths-config` 指向的 YAML 文本；无来路时返回空串。

    `detected_roots` 是**环境自动探测到的裸 models 根**（如 `D:\\Models`），
    与用户显式记录的 `model_roots` 分开成 `hub_detected_models_<i>` 段：
    前者不需要用户先点「添加」（P-402），后者保留显式记录的语义。
    """
    if not bases and not model_roots and not detected_roots:
        return ""

    lines: list[str] = [_YAML_HEADER_COMMENT]
    for index, base in enumerate(bases):
        lines.append(f"hub_local_comfyui_{index}:")
        lines.append(f"{_YAML_INDENT}base_path: {json.dumps(base)}")
        for key, subdirectory in LOCAL_MODEL_SUBDIRS.items():
            lines.append(f"{_YAML_INDENT}{key}: {json.dumps(subdirectory)}")
    for index, models_root in enumerate(model_roots):
        lines.append(f"hub_registered_models_{index}:")
        lines.append(f"{_YAML_INDENT}base_path: {json.dumps(models_root)}")
        for key, subdirectory in LOCAL_MODEL_SUBDIRS.items():
            lines.append(
                f"{_YAML_INDENT}{key}: {json.dumps(direct_model_subdirs(subdirectory))}"
            )
    for index, detected_root in enumerate(detected_roots):
        lines.append(f"hub_detected_models_{index}:")
        lines.append(f"{_YAML_INDENT}base_path: {json.dumps(detected_root)}")
        for key, subdirectory in LOCAL_MODEL_SUBDIRS.items():
            lines.append(
                f"{_YAML_INDENT}{key}: {json.dumps(direct_model_subdirs(subdirectory))}"
            )
    return "\n".join(lines) + "\n"


def write_local_models_yaml(
    root: str | Path,
    bases: Sequence[str],
    model_roots: Sequence[str],
    detected_roots: Sequence[str] = (),
) -> Path | None:
    """原子写 YAML；没有来路时删旧文件并返回 None。"""
    path = local_models_yaml_path(root)
    text = build_local_models_yaml(bases, model_roots, detected_roots)
    if text == "":
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("删除旧 local-models.yaml 失败：%s", exc)
        return None

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _unique_temporary_path(path)
    try:
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_error:
            logger.warning("清理 local-models.yaml 临时文件失败：%s", cleanup_error)
        raise
    return path


def extra_model_paths_launch_args(
    root: str | Path,
    bases: Sequence[str],
    model_roots: Sequence[str],
    detected_roots: Sequence[str] = (),
) -> tuple[str, ...]:
    """写 YAML 并返回要追加的启动参数；没有来路时返回空元组。"""
    path = write_local_models_yaml(root, bases, model_roots, detected_roots)
    if path is None:
        return ()
    return ("--extra-model-paths-config", str(path))


__all__ = [
    "ACTIVE_SOURCE_DEFAULT",
    "ACTIVE_SOURCE_INVALID_FALLBACK",
    "ACTIVE_SOURCE_USER",
    "ALIGNMENT_NOTICE_CODE",
    "ActiveDirectory",
    "LOCAL_MODEL_SUBDIRS",
    "LegacyAlignment",
    "MODEL_ROOT_ALIGNMENT_FILENAME",
    "ModelPathsError",
    "align_legacy_active_directory",
    "build_local_models_yaml",
    "default_model_roots",
    "direct_model_subdirs",
    "extra_model_paths_launch_args",
    "local_models_yaml_path",
    "mark_alignment_done",
    "read_model_directories",
    "register_managed_paths",
    "resolve_active_directory",
    "take_alignment_notice",
    "write_active_directory",
    "write_local_models_yaml",
    "write_model_directories",
]

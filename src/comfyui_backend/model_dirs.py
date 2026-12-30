"""模型目录（P-307）——本机已有模型的自动探测、清点与「已记录目录」读写。

## 这一件回答什么

「用户自己的模型放在哪、里面有什么、加没加上。」两种来路：

- **当前根**（P-435 起是唯一真源）：`model-paths.json.activeDirectory`；产品下载、
  已装判定与 ComfyUI `--models-directory` 都用它——**只改指向，不搬文件**；
- **老记录目录**：`directories` 仅为兼容老配置继续挂给 ComfyUI（UI 不再新增/移除，
  后续版本删）——**只指路，不下载、不安装**；
- **自动探测**：本机常见位置里已经放了模型的目录。★ P-402 起，
  **裸 models 根（`<盘>:\\Models` 等）在托管启动时自动挂载**——新装/重装后
  用户没点过「添加」也能被 ComfyUI 看见；模型台的「添加」仍用于显式记录
  其他目录（写入 `model-paths.json`）。

## 探测来路（`hub/start-backend.py` 只读留证）

既有探测 `detect_local_comfy_bases` 三路：

1. ComfyUI Desktop 的 `config.json` 里 `basePath`（最可靠）；
2. `~/Documents`／`~`／`~/Desktop`／`~/Downloads` 下的 `ComfyUI` 与
   `ComfyUI_windows_portable/ComfyUI`；
3. Windows `C:`–`F:` 盘下同样两个名字。

「真有模型」判定＝`models/` 下 **10 个指示子目录**（`MODEL_INDICATORS`）
至少一个非空（跳过 `.` 开头项）。

★ **本仓扩展（单独记录）**：`D:\\Models` 可能是**裸 models 根**
（不是 ComfyUI 安装），上述三路都探不到 ⇒ 额外探 `<盘>:\\Models`／`<盘>:\\models` 与
`<home>\\Models`／`<home>\\models` 两路裸根（`source=bare-models`）。

## 启动挂载（P-260）

`prepare_local_models_config` 把「探测到的本机 ComfyUI 基目录」＋「已记录的 models 根」
写成 `<control>/local-models.yaml`，供托管启动传 `--extra-model-paths-config`。
bases 的探测**只走 `detect_model_roots` 这一套**（基目录 = `<ComfyUI>/models` 的上一级），
`bare-models` 是裸 models 根、不是 ComfyUI 安装，不冒充基目录。无来路时不生成 YAML。

## 只读边界

- 探测函数**不写任何文件**；`GET` 正常只读。唯一例外：P-435 老配置分叉时，
  首次快照会做**一次性对齐写**（对齐 `activeDirectory` + 写标记），之后不再写。
- 写动作：`set_active_directory` 事务写 `activeDirectory`（保留 `directories`）；
  `add_registered_directory`／`remove_registered_directory` 只动 `directories`
  （其余键原样保留，移除**只删记录、不动用户文件**）；`prepare_local_models_config`
  只在**启动前**写 `local-models.yaml`，不碰记录文件。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import uuid
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Final

from .constants import (
    ACTIVE_DIRECTORY_CREATE_FAILED_CODE,
    ACTIVE_DIRECTORY_NETWORK_UNSUPPORTED_CODE,
    ACTIVE_DIRECTORY_NOT_WRITABLE_CODE,
    ERROR_OPERATION_IN_PROGRESS_CODE,
    LOCAL_MODEL_SUBDIRS,
    PYTHON_EDGE_WHITESPACE,
)
from .model_paths import (
    ACTIVE_SOURCE_USER,
    ModelPathsError,
    default_model_roots,
    mark_alignment_done,
    read_model_directories,
    resolve_active_directory,
    write_active_directory,
    write_local_models_yaml,
    write_model_directories,
)

logger = logging.getLogger(__name__)

MODEL_DIRECTORY_SCHEMA_VERSION: Final = 2

# 判定「这里真有模型」的指示目录（10 个，顺序照既有判据；末尾加策展 FlashVSR 权重目录）。
MODEL_INDICATORS: Final = (
    "checkpoints",
    "loras",
    "vae",
    "unet",
    "diffusion_models",
    "text_encoders",
    "clip",
    "controlnet",
    "upscale_models",
    "embeddings",
    "FlashVSR",
)

# 来路码（上屏文案在 web 侧；这里只给稳定机器码）。
MODEL_SOURCE_REGISTERED: Final = "registered"
MODEL_SOURCE_DEFAULT: Final = "default"
MODEL_SOURCE_DESKTOP_CONFIG: Final = "desktop-config"
MODEL_SOURCE_USER_FOLDER: Final = "user-folder"
MODEL_SOURCE_DRIVE: Final = "drive"
MODEL_SOURCE_BARE_MODELS: Final = "bare-models"

# 这些来路的探测结果形如 `<ComfyUI 根>/models` ⇒ 基目录 = 上一级（只挂这类安装）。
# `bare-models` 是裸 models 根（本仓扩展的提示项），不是 ComfyUI 安装，不能冒充基目录。
_COMFY_BASE_SOURCES: Final = frozenset(
    {
        MODEL_SOURCE_DESKTOP_CONFIG,
        MODEL_SOURCE_USER_FOLDER,
        MODEL_SOURCE_DRIVE,
    }
)

# 清点的上界：模型目录可能很大，列表页只借它回答「有没有/大概几件」——
# 单类目扫到上限即停（不把整棵树走穿，页面不因超大目录卡死）。
MAX_FILES_PER_CATEGORY: Final = 20_000

_DESKTOP_CONFIG_DIRNAME: Final = "ComfyUI"
_DESKTOP_CONFIG_FILENAME: Final = "config.json"
_COMFYUI_DIRNAME: Final = "ComfyUI"
_PORTABLE_DIRNAME: Final = "ComfyUI_windows_portable"
_BARE_MODELS_DIRNAMES: Final = ("Models", "models")
_USER_FOLDER_NAMES: Final = ("Documents", "Desktop", "Downloads")
_WINDOWS_DRIVE_LETTERS: Final = ("C", "D", "E", "F")
_HIDDEN_PREFIX: Final = "."
_MODELS_DIRNAME_PREFIX: Final = "models/"
_COMFY_MODELS_SUBDIR: Final = "models"

ERROR_NOT_ABSOLUTE: Final = "directory-not-absolute"
ERROR_NOT_FOUND: Final = "directory-not-found"
ERROR_NOT_A_DIRECTORY: Final = "directory-not-a-directory"
ERROR_INVALID: Final = "directory-invalid"
ERROR_OPERATION_IN_PROGRESS: Final = ERROR_OPERATION_IN_PROGRESS_CODE

_ERROR_MESSAGES: Final = {
    ERROR_NOT_ABSOLUTE: "请填绝对路径（例如 D:\\Models）",
    ERROR_NOT_FOUND: "目录不存在，请检查路径是否写对",
    ERROR_NOT_A_DIRECTORY: "这个路径是文件，不是目录",
    ERROR_INVALID: "路径里有非法字符",
    ERROR_OPERATION_IN_PROGRESS: "模型下载正在进行，结束后再改模型目录。",
    ACTIVE_DIRECTORY_NETWORK_UNSUPPORTED_CODE: "暂不支持网络盘；请选择本机磁盘上的目录。",
    ACTIVE_DIRECTORY_CREATE_FAILED_CODE: "无法创建模型目录，请检查盘符和权限。",
    ACTIVE_DIRECTORY_NOT_WRITABLE_CODE: "这个目录不可写，请换一个目录。",
}


class ModelDirectoryError(ValueError):
    """模型目录的稳定错误码；路由按 `code` 与 `http_status` 回包，不按 HTTP 码猜。"""

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        http_status: int = 400,
        retryable: bool = False,
    ) -> None:
        self.code = code
        self.http_status = http_status
        self.retryable = retryable
        super().__init__(message or _ERROR_MESSAGES.get(code, code))


def register_directory_error(directory: str) -> str | None:
    """校验一条要记录的目录；返回稳定 code（None＝通过）。"""
    if not isinstance(directory, str):
        return ERROR_NOT_ABSOLUTE
    text = directory.strip()
    if text == "" or not os.path.isabs(text):
        return ERROR_NOT_ABSOLUTE
    if any(ord(character) < 32 for character in text):
        return ERROR_INVALID
    path = Path(text).expanduser()
    if not path.exists():
        return ERROR_NOT_FOUND
    if not path.is_dir():
        return ERROR_NOT_A_DIRECTORY
    return None


def add_registered_directory(
    control_root: str | Path, install_root: str | Path, directory: str
) -> tuple[str, ...]:
    """记录一条模型根（幂等）；返回更新后的用户目录表。"""
    code = register_directory_error(directory)
    if code is not None:
        raise ModelDirectoryError(code)
    normalized = os.path.abspath(os.path.expanduser(directory.strip()))
    current = read_model_directories(control_root, install_root)
    known = {os.path.normcase(item) for item in current}
    if os.path.normcase(normalized) not in known:
        current = (*current, normalized)
    return write_model_directories(control_root, install_root, current)


def remove_registered_directory(
    control_root: str | Path, install_root: str | Path, directory: str
) -> tuple[str, ...]:
    """移除一条模型根（幂等）；**只删记录，不动磁盘上的文件**。"""
    text = directory.strip() if isinstance(directory, str) else ""
    normalized = os.path.normcase(text) if text else ""
    current = read_model_directories(control_root, install_root)
    remaining = tuple(
        item for item in current if os.path.normcase(item) != normalized
    )
    if remaining == current:
        return current
    return write_model_directories(control_root, install_root, remaining)


def set_active_directory(
    control_root: str | Path,
    install_root: str | Path,
    directory: str,
    *,
    platform: str = sys.platform,
    drive_type_impl: Callable[[str], int] | None = None,
    operation_active: Callable[[], bool] | None = None,
) -> Path:
    """把 `directory` 设为唯一真源（产品与 ComfyUI 共用根）。

    校验 → 必要时建目录 → 写探针 → 原子写配置并读回；不搬文件、不改
    ComfyUI 进程；下载进行中直接 409（worker 已捕获旧根）。
    """
    if operation_active is not None and operation_active():
        raise ModelDirectoryError(
            ERROR_OPERATION_IN_PROGRESS, http_status=409, retryable=True
        )
    if (
        not isinstance(directory, str)
        or directory.strip(PYTHON_EDGE_WHITESPACE) == ""
    ):
        raise ModelDirectoryError(ERROR_NOT_ABSOLUTE)
    text = directory.strip(PYTHON_EDGE_WHITESPACE)
    if any(ord(character) < 32 for character in text):
        raise ModelDirectoryError(ERROR_INVALID)
    if not os.path.isabs(text):
        raise ModelDirectoryError(ERROR_NOT_ABSOLUTE)
    target = Path(os.path.abspath(str(Path(text).expanduser())))
    if _is_network_directory(target, platform=platform, drive_type_impl=drive_type_impl):
        raise ModelDirectoryError(ACTIVE_DIRECTORY_NETWORK_UNSUPPORTED_CODE)
    if target.exists() and not target.is_dir():
        raise ModelDirectoryError(ERROR_NOT_A_DIRECTORY)
    if not target.exists():
        # 只允许「父目录已存在」的创建：盘符/父目录不在时明确失败，不替用户造路径。
        if not target.parent.is_dir():
            raise ModelDirectoryError(ERROR_NOT_FOUND)
        try:
            target.mkdir()
        except OSError as error:
            logger.warning("创建模型目录失败：%s（%s）", target, error)
            raise ModelDirectoryError(ACTIVE_DIRECTORY_CREATE_FAILED_CODE) from error

    try:
        _probe_directory_writable(target)
    except OSError as error:
        logger.warning("模型目录写探针失败：%s（%s）", target, error)
        raise ModelDirectoryError(ACTIVE_DIRECTORY_NOT_WRITABLE_CODE) from error

    # 同路径幂等：不重写配置，但仍写对齐标记——新代码写过的 active 不再参与
    # 老配置对齐（否则下次启动会把用户刚选的目录按旧逻辑改回托管根）。
    current = resolve_active_directory(control_root, install_root)
    if (
        current.source == ACTIVE_SOURCE_USER
        and current.exists
        and os.path.normcase(str(current.path)) == os.path.normcase(str(target))
    ):
        _mark_alignment_done(control_root)
        return target

    _mark_alignment_done(control_root)
    try:
        return write_active_directory(control_root, install_root, target)
    except ModelPathsError as error:
        raise ModelDirectoryError(
            error.code, str(error), http_status=error.http_status
        ) from error


def _mark_alignment_done(control_root: str | Path) -> None:
    try:
        mark_alignment_done(control_root)
    except OSError as error:
        logger.error("写模型根对齐标记失败：%s", error, exc_info=True)
        raise ModelDirectoryError(
            ACTIVE_DIRECTORY_CREATE_FAILED_CODE,
            "无法写入模型目录配置（标记文件），请检查磁盘权限。",
            http_status=500,
        ) from error


def _probe_directory_writable(directory: Path) -> None:
    """建删一个隐藏临时文件；失败（只读/权限/满盘）交给调用方显式报错。"""
    probe = directory / f".stardust-write-probe.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        probe.write_bytes(b"")
    finally:
        try:
            probe.unlink(missing_ok=True)
        except OSError as cleanup_error:
            logger.warning("清理模型目录写探针失败：%s", cleanup_error)


def _is_network_directory(
    path: Path,
    *,
    platform: str,
    drive_type_impl: Callable[[str], int] | None,
) -> bool:
    text = str(path)
    if text.startswith(("\\\\", "//")):
        return True
    if platform != "win32":
        return False
    drive = os.path.splitdrive(text)[0]
    if len(drive) != 2 or not drive.endswith(":"):
        return False
    get_drive_type = drive_type_impl or _windows_drive_type
    try:
        return int(get_drive_type(f"{drive}\\")) == 4  # DRIVE_REMOTE
    except (OSError, ValueError):
        # 拿不到盘类型不误伤本地盘；真不可用在启动/写探针处再失败。
        return False


def _windows_drive_type(root: str) -> int:
    import ctypes  # 延迟导入：仅 Windows 路径需要。

    return int(ctypes.windll.kernel32.GetDriveTypeW(root))


def count_model_files(
    models_root: str | Path,
) -> tuple[int, tuple[tuple[str, int], ...]]:
    """按 18 个模型类别清点文件；返回 `(总数, ((类别, 件数), ...))`。

    类别映射照 `LOCAL_MODEL_SUBDIRS`（一个类别可覆盖多个子目录，如 `text_encoders`
    同时数 `models/text_encoders/` 与 `models/clip/`）。隐藏项跳过；不存在的目录按 0。
    """
    root = Path(models_root)
    if not root.is_dir():
        return (0, ())
    total = 0
    categories: list[tuple[str, int]] = []
    for name, value in LOCAL_MODEL_SUBDIRS.items():
        count = 0
        for relative in _category_subdirs(value):
            count += _count_files_in(root / relative)
        if count:
            categories.append((name, count))
            total += count
    return (total, tuple(categories))


def detect_model_roots(
    *,
    home: str | Path,
    appdata: str | Path | None = None,
    platform: str = sys.platform,
    drive_roots: Sequence[str | Path] | None = None,
    exclude: Iterable[str | Path] = (),
) -> list[dict[str, object]]:
    """探测本机已有模型的目录（**只读**）；返回按路径排序的条目表。

    `drive_roots` 是测试口：缺省在 Windows 上用 `C:`–`F:` 四个盘根，其它平台为空。
    """
    home_path = Path(home).expanduser()
    appdata_path = Path(appdata).expanduser() if appdata is not None else None
    roots = tuple(drive_roots) if drive_roots is not None else _default_drive_roots(platform)
    excluded = {_identity(path) for path in exclude}
    seen: set[str] = set()
    detected: list[dict[str, object]] = []
    for models_root, source in _candidate_models_roots(
        home_path, appdata_path, platform, roots
    ):
        if not _looks_like_models_root(models_root):
            continue
        identity = _identity(models_root)
        if identity in seen or identity in excluded:
            continue
        seen.add(identity)
        detected.append(describe_model_root(models_root, source))
    detected.sort(key=lambda entry: str(entry["path"]).lower())
    return detected


def detect_local_comfy_bases(
    *,
    home: str | Path,
    appdata: str | Path | None = None,
    platform: str = sys.platform,
    drive_roots: Sequence[str | Path] | None = None,
    exclude: Iterable[str | Path] = (),
) -> tuple[str, ...]:
    """本机已装 ComfyUI 的基目录（`hub_local_comfyui_*` 的 base_path）。

    Why 从 `detect_model_roots` 反推而不另写一套探测：候选位置与「真有模型」判据
    只许一套（`detect_local_comfy_bases` 的候选／指示目录判据已在该函数里）。
    基目录 = 探测到的 `<ComfyUI>/models` 的上一级；`bare-models` 不算。
    """
    detected = detect_model_roots(
        home=home,
        appdata=appdata,
        platform=platform,
        drive_roots=drive_roots,
        exclude=exclude,
    )
    return tuple(
        os.path.dirname(str(entry["path"]))
        for entry in detected
        if entry["source"] in _COMFY_BASE_SOURCES
    )


def prepare_local_models_config(
    control_root: str | Path,
    install_root: str | Path,
    *,
    home: str | Path | None = None,
    appdata: str | Path | None = None,
    platform: str = sys.platform,
    drive_roots: Sequence[str | Path] | None = None,
) -> Path | None:
    """托管启动前生成 `local-models.yaml`；返回配置路径，无来路时返回 None。

    - bases：本机已装 ComfyUI 的基目录；排除托管实例自己的 `userdata/models`
      （它就是后端的默认模型根，同样不重复挂载）；
    - model_roots：`model-paths.json` 里**用户记录的** models 根（产品自带的
      两处已在 `read_model_directories` 剔除）；
    - detected_roots：本机**自动探测到的裸 models 根**（如 `D:\\Models`），
      不需要用户先点「添加」（P-402）；与已记录同一路径时按 realpath 去重，
      不重复挂载；
    - 无来路 ⇒ `write_local_models_yaml` 删旧文件并返回 None（启动参数不追加）；
    - 写失败 ⇒ **原样抛 OSError**：调用方必须显式失败/记日志，不许静默降级成
      「没挂载」（否则用户看到的是「加了目录却没生效」）。
    """
    managed_models_root = default_model_roots(control_root, install_root)[1]
    # P-435：active 由 `--models-directory` 交给 ComfyUI；YAML 再挂一次会让同一
    # 目录以 extra 根重复出现（同名文件被遮挡/类别路径叠加），故按 realpath 剔除。
    active = resolve_active_directory(control_root, install_root)
    active_identity = _identity(active.path)
    # 只遍历一次：bases（ComfyUI 安装）与 detected_roots（裸 models 根）同源，
    # 分开喂给 YAML 的两段。Why 自动挂裸根（P-402）：新装/重装后用户没点过
    # 「模型目录→添加」，但 D:\Models 里已有模型；环境自己把它接上，ComfyUI
    # 才不会看到 0 个模型（Value not in list）。
    detected = detect_model_roots(
        home=Path(home) if home is not None else Path.home(),
        appdata=appdata,
        platform=platform,
        drive_roots=drive_roots,
        exclude=(managed_models_root, str(active.path)),
    )
    bases = tuple(
        os.path.dirname(str(entry["path"]))
        for entry in detected
        if entry["source"] in _COMFY_BASE_SOURCES
    )
    model_roots = tuple(
        path
        for path in read_model_directories(control_root, install_root)
        if _identity(path) != active_identity
    )
    registered_identities = {_identity(path) for path in model_roots}
    detected_roots = tuple(
        str(entry["path"])
        for entry in detected
        if entry["source"] == MODEL_SOURCE_BARE_MODELS
        and _identity(str(entry["path"])) not in registered_identities
        and _identity(str(entry["path"])) != active_identity
    )
    return write_local_models_yaml(
        control_root, bases, model_roots, detected_roots
    )


def describe_model_root(
    models_root: str | Path, source: str
) -> dict[str, object]:
    """一条模型根的展示形状（路径／来路／是否存在／清点结果）。"""
    path = os.path.abspath(str(Path(models_root).expanduser()))
    exists = Path(path).is_dir()
    total, categories = count_model_files(path) if exists else (0, ())
    return {
        "path": path,
        "source": source,
        "exists": exists,
        "modelFileCount": total,
        "categories": [
            {"name": name, "fileCount": count} for name, count in categories
        ],
    }


# ---------- 内部 ----------


def _identity(path: str | Path) -> str:
    """去重身份：realpath（解 junction/符号链接）＋ normcase（Windows 不区分大小写）。"""
    return os.path.normcase(os.path.realpath(str(Path(path).expanduser())))


def _default_drive_roots(platform: str) -> tuple[Path, ...]:
    if platform != "win32":
        return ()
    return tuple(Path(f"{letter}:\\") for letter in _WINDOWS_DRIVE_LETTERS)


def _candidate_models_roots(
    home: Path,
    appdata: Path | None,
    platform: str,
    drive_roots: Sequence[str | Path],
) -> Iterable[tuple[Path, str]]:
    base = _desktop_config_base(home, appdata, platform)
    if base is not None:
        yield (Path(base) / _COMFY_MODELS_SUBDIR, MODEL_SOURCE_DESKTOP_CONFIG)

    parents = (home / "Documents", home, home / "Desktop", home / "Downloads")
    for parent in parents:
        for candidate in (
            parent / _COMFYUI_DIRNAME,
            parent / _PORTABLE_DIRNAME / _COMFYUI_DIRNAME,
        ):
            yield (candidate / _COMFY_MODELS_SUBDIR, MODEL_SOURCE_USER_FOLDER)

    for drive_root in drive_roots:
        root = Path(drive_root)
        for candidate in (
            root / _PORTABLE_DIRNAME / _COMFYUI_DIRNAME,
            root / _COMFYUI_DIRNAME,
        ):
            yield (candidate / _COMFY_MODELS_SUBDIR, MODEL_SOURCE_DRIVE)
        for dirname in _BARE_MODELS_DIRNAMES:
            yield (root / dirname, MODEL_SOURCE_BARE_MODELS)

    for dirname in _BARE_MODELS_DIRNAMES:
        yield (home / dirname, MODEL_SOURCE_BARE_MODELS)


def _desktop_config_base(
    home: Path, appdata: Path | None, platform: str
) -> str | None:
    """ComfyUI Desktop 在 `config.json` 里记的 `basePath`（最可靠的一路）。"""
    if platform == "win32":
        conf_dir = appdata if appdata is not None else _env_path("APPDATA")
    elif platform == "darwin":
        conf_dir = home / "Library" / "Application Support"
    else:
        conf_dir = _env_path("XDG_CONFIG_HOME") or (home / ".config")
    if conf_dir is None:
        return None
    try:
        payload = json.loads(
            (conf_dir / _DESKTOP_CONFIG_DIRNAME / _DESKTOP_CONFIG_FILENAME).read_text(
                encoding="utf-8"
            )
        )
    except (OSError, ValueError):
        return None
    base = payload.get("basePath") if isinstance(payload, dict) else None
    return base if isinstance(base, str) and base.strip() != "" else None


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value != "" else None


def _looks_like_models_root(models_root: Path) -> bool:
    """`models/` 存在且 10 个指示子目录里至少一个非空（照既有判据）。"""
    if not models_root.is_dir():
        return False
    return any(_dir_has_entries(models_root / name) for name in MODEL_INDICATORS)


def _dir_has_entries(path: Path) -> bool:
    try:
        with os.scandir(path) as entries:
            return any(not entry.name.startswith(_HIDDEN_PREFIX) for entry in entries)
    except OSError:
        return False


def _category_subdirs(value: str) -> tuple[str, ...]:
    """把 `models/a/\\nmodels/b/` 这类值拆成相对 models 根的子目录。"""
    subdirs: list[str] = []
    for line in value.splitlines():
        relative = (
            line[len(_MODELS_DIRNAME_PREFIX) :]
            if line.startswith(_MODELS_DIRNAME_PREFIX)
            else line
        )
        relative = relative.strip().rstrip("/")
        if relative != "":
            subdirs.append(relative)
    return tuple(subdirs)


def _count_files_in(directory: Path) -> int:
    if not directory.is_dir():
        return 0
    count = 0
    for _current, dirnames, filenames in os.walk(directory, followlinks=False):
        dirnames[:] = [name for name in dirnames if not name.startswith(_HIDDEN_PREFIX)]
        for filename in filenames:
            if filename.startswith(_HIDDEN_PREFIX):
                continue
            count += 1
            if count >= MAX_FILES_PER_CATEGORY:
                return count
    return count


__all__ = [
    "MAX_FILES_PER_CATEGORY",
    "MODEL_DIRECTORY_SCHEMA_VERSION",
    "MODEL_INDICATORS",
    "MODEL_SOURCE_BARE_MODELS",
    "MODEL_SOURCE_DEFAULT",
    "MODEL_SOURCE_DESKTOP_CONFIG",
    "MODEL_SOURCE_DRIVE",
    "MODEL_SOURCE_REGISTERED",
    "MODEL_SOURCE_USER_FOLDER",
    "ModelDirectoryError",
    "add_registered_directory",
    "count_model_files",
    "default_model_roots",
    "describe_model_root",
    "detect_local_comfy_bases",
    "detect_model_roots",
    "prepare_local_models_config",
    "register_directory_error",
    "remove_registered_directory",
    "set_active_directory",
]

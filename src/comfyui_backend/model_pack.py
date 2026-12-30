"""模型包清单、已装/缺件计算与首启下载（0.2.0 第一纵切）。

## 这一件回答什么

「starter 模型包有哪几件、本机缺哪几件、把缺的按清单下到 models 根。」

它**不碰** ComfyUI 安装/启动状态机，也不读 bundle 清单；模型落点只按
`model_paths.resolve_active_directory` 的唯一真源（缺省是
`<install_root>/userdata/models`），再拼清单里的 `targetSubdir/<file>`。

## 安全边界

- 清单是打包资产，但仍按外部输入校验：裸文件名、目标子目录白名单、
  http/https/file 三种协议；`ftp://`、`data:`、`..`、路径分隔符一律拒绝。
- 目标路径最终 `resolve()` 后必须仍在 models 根内，防符号链接/盘符绕出。
- 日志只写相对路径与稳定 code，不写完整用户路径；下载在线程里跑，不占事件循环。
- `sha256` 是可选字段：没有 sha 时只按字节数判「已装」，**不把大小对写成完整性已验**。

## 状态形状（GET /api/runtime/models/status）

```json
{
  "schemaVersion": 1,
  "state": "missing|partial|installed|downloading|failed|unknown|cancelled",
  "packs": [{"id","kind","label","fileCount","totalBytes","installedBytes",
             "missingBytes","installed","files":[...]}],
  "totalBytes": 109397844437,
  "installedBytes": 0,
  "missingBytes": 109397844437,
  "operation": {...}|null,
  "error": {code,message,retryable,phase,at}|null,
  "updatedAt": 0.0,
  "modelsRoot": "D:\\Models" | null
}
```

`modelsRoot` 是只读诊断数值（前端不展示绝对路径）；根不可用时为 null。

`totalBytes`／`installedBytes`／`missingBytes` 是**按落点相对路径去重后**的全局数字：
包之间可以共享同一件（`h3-t2v` 复用 `video` 的编码器与两个 VAE，清单里同名同落点
出现两次），全局若按包求和会把共享件重复计数（见 `ModelPackManifest.unique_files`）。
包级 `totalBytes`／`fileCount` 仍是包内清单原样（h3-t2v 显示 5 件），安装 operation
的 `filesTotal`／`bytesTotal` 也按去重后的缺件算——共享件只下一次。

`files[].installed` 的判据是「文件存在且字节数与清单一致」；status 口**不做全量
sha256**（几十 GB 的哈希不能挂在轮询上）。有 sha 的完整性校验发生在下载提交时。
status 不回传清单 URL（清单以后可能放签名地址）。

同一时刻最多一个安装 operation：同一 **pack 集合**（去重、不比顺序）的重复请求
返回同一 operationId；不同集合返回 `operation-in-progress`（409）。下载顺序按请求
里的 pack 顺序，包内按清单文件顺序，串行执行。

`cancel()` 置取消事件后立即返回；worker 在下载块之间停下，清理当前 `.part`，把
operation 收口成 `phase=cancelled` / `state=cancelled`（错误体 code=`cancelled`）。
已提交的终态模型文件不删。取消后可以重新 install；恢复口径有三条边界：

1. **只删当前文件的 `.part`**：被取消的那一件不能续传，重装时从头下载；之前已提交
   的终态文件通过大小校验后跳过。非当前文件遗留的 `.part` 不在取消清理范围内。
2. **块间取消**：检查点只在 `download_model_file` 的读写循环与 `file://` 分块拷贝里；
   单次 `read()` 若正阻塞（网络慢／服务端不吐字节），要等它返回或请求超时才响应取消。
3. **注入下载器**：若只收 `progress` 不收 `cancel_event`，manager 只能退化为文件边界
   检查（`_run_install` 在每件下载前后各查一次 `cancel_event`），取消最迟在下一件开始前生效。
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from .constants import (
    DOWNLOAD_CHUNK_SIZE,
    DOWNLOAD_MAX_ATTEMPTS,
    DOWNLOAD_REQUEST_TIMEOUT_SEC,
    DOWNLOAD_RETRY_BACKOFF_BASE_SEC,
    DOWNLOAD_RETRY_BACKOFF_MAX_SEC,
    ERROR_OPERATION_IN_PROGRESS_CODE,
    LOCAL_MODEL_SUBDIRS,
    MODELS_ROOT_UNAVAILABLE_CODE,
    SUPPORTED_DOWNLOAD_SCHEMES,
)
from .downloader import DownloadError, verify_file
from .model_paths import ACTIVE_SOURCE_USER, resolve_active_directory
from .runtime_paths import RuntimePathError, RuntimePaths, resolve_runtime_paths

logger = logging.getLogger(__name__)

MODEL_PACK_SCHEMA_VERSION: Final = 1
MODEL_PACK_MANIFEST_ENV: Final = "STARDUST_MODEL_PACK_MANIFEST"
MODEL_PACK_DEFAULT_RELATIVE: Final = Path("packaging") / "model-packs" / "starter.json"
MODEL_PACK_KINDS: Final = frozenset({"image", "video"})
# 目标子目录白名单 = `model_paths` 已记录的 18 个类别；不在表里的值不许落盘。
MODEL_TARGET_SUBDIRS: Final = frozenset(LOCAL_MODEL_SUBDIRS)

MODEL_PACK_OPERATION_PREFIX: Final = "op-"
MODEL_PACK_OPERATION_KIND: Final = "model-install"
ACTION_ALREADY_INSTALLED: Final = "already-installed"
# 取消动作的幂等哨兵（不是 operationId；路由据此回 200 而不是 202）。
ACTION_NOT_RUNNING: Final = "not-running"
ACTION_ALREADY_CANCELLING: Final = "already-cancelling"

MODEL_STATE_MISSING: Final = "missing"
MODEL_STATE_PARTIAL: Final = "partial"
MODEL_STATE_INSTALLED: Final = "installed"
MODEL_STATE_DOWNLOADING: Final = "downloading"
MODEL_STATE_FAILED: Final = "failed"
MODEL_STATE_UNKNOWN: Final = "unknown"
MODEL_STATE_CANCELLED: Final = "cancelled"

MODEL_PHASE_DOWNLOADING: Final = "downloading"
MODEL_PHASE_READY: Final = "ready"
MODEL_PHASE_FAILED: Final = "failed"
MODEL_PHASE_CANCELLED: Final = "cancelled"

_SHA256_PATTERN: Final = re.compile(r"^[0-9a-fA-F]{64}$")
_PACK_ID_PATTERN: Final = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# Windows 文件名禁用字符 + 结尾点/空格会在落盘时被系统改写，提前拒绝。
_WINDOWS_INVALID_FILE_CHARS: Final = frozenset('<>:"/\\|?*')
# 重试退避期间分片睡眠，取消最多等这么久。
_CANCEL_POLL_INTERVAL_SEC: Final = 0.1
# 这些下载失败是「下次可能好」：网络中断/字节不齐/源暂时缺失。
_RETRYABLE_DOWNLOAD_CODES: Final = frozenset(
    {
        "download-failed",
        "size-mismatch",
        "missing-file",
        "cooldown-active",
        "commit-failed",
    }
)

ProgressCallback = Callable[[int], None]
SleepImpl = Callable[[float], None]
ModelFileDownloader = Callable[..., Path]


class ModelPackError(Exception):
    """模型包操作被拒/失败；`code` 是稳定判据，`http_status` 只给路由映射。"""

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        retryable: bool = False,
        http_status: int = 400,
        phase: str | None = None,
    ) -> None:
        self.code = code
        self.message = message or code
        self.retryable = retryable
        self.http_status = http_status
        self.phase = phase
        super().__init__(self.message)

    def payload(self, *, at: float) -> dict[str, Any]:
        """出网错误体：`{code, message, retryable, phase, at}`。"""
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "phase": self.phase,
            "at": at,
        }


@dataclass(frozen=True)
class ModelPackFile:
    """清单里的一件模型；`file` 是裸文件名，`target_subdir` 来自白名单。"""

    file: str
    url: str
    size_bytes: int
    target_subdir: str
    license: str
    sha256: str | None = None

    @property
    def relative_path(self) -> str:
        return f"{self.target_subdir}/{self.file}"


@dataclass(frozen=True)
class ModelPack:
    id: str
    kind: str
    label: str
    files: tuple[ModelPackFile, ...]

    @property
    def total_bytes(self) -> int:
        return sum(item.size_bytes for item in self.files)


@dataclass(frozen=True)
class ModelPackManifest:
    schema_version: int
    packs: tuple[ModelPack, ...]

    def unique_files(self) -> tuple[ModelPackFile, ...]:
        """按落点相对路径去重后的文件（保留清单首次出现顺序）。

        Why：包之间允许共享同一件——`h3-t2v` 复用 `video` 的编码器与两个 VAE，
        同一 `targetSubdir/file` 在两个包里各出现一次，盘上只有一份。全局
        total/installed/missing 与安装清单若按包遍历，会把共享件重复计数、重复
        下载；这里以落点为身份收口。包级数字（`ModelPack.total_bytes`/`fileCount`）
        仍按包内清单原样呈现，不在此处改。
        """
        deduped: dict[str, ModelPackFile] = {}
        for pack in self.packs:
            for model_file in pack.files:
                deduped.setdefault(model_file.relative_path, model_file)
        return tuple(deduped.values())

    @property
    def unique_total_bytes(self) -> int:
        return sum(model_file.size_bytes for model_file in self.unique_files())

    def select_packs(
        self, pack_ids: Sequence[str] | None = None
    ) -> tuple[ModelPack, ...]:
        """按请求顺序选包；`None` = 全部。重复 id 去重，未知 id 是稳定拒绝。"""
        if pack_ids is None:
            return self.packs
        if isinstance(pack_ids, (str, bytes)) or not isinstance(pack_ids, Sequence):
            raise ModelPackError("invalid-packs", "packs 必须是字符串数组")

        ordered: list[str] = []
        seen: set[str] = set()
        for raw in pack_ids:
            if not isinstance(raw, str) or raw.strip() == "":
                raise ModelPackError(
                    "invalid-packs", "packs 里每一项都必须是非空字符串"
                )
            pack_id = raw.strip()
            if pack_id in seen:
                continue
            seen.add(pack_id)
            ordered.append(pack_id)
        if not ordered:
            raise ModelPackError("invalid-packs", "packs 不能是空数组")

        by_id = {pack.id: pack for pack in self.packs}
        unknown = [pack_id for pack_id in ordered if pack_id not in by_id]
        if unknown:
            raise ModelPackError(
                "unknown-pack", f"未知模型包：{', '.join(unknown)}"
            )
        return tuple(by_id[pack_id] for pack_id in ordered)


# ---------- 清单解析 ----------

def _manifest_error(code: str, message: str) -> ModelPackError:
    # 清单是随包资产：缺失/坏形状是产品打包问题，不是用户输入错误。
    return ModelPackError(code, message, http_status=500)


def _require_mapping(value: object, context: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise _manifest_error("invalid-manifest", f"{context} 必须是对象")
    return value


def _require_text(payload: Mapping[str, Any], key: str, context: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or value.strip() == "":
        raise _manifest_error(
            "invalid-manifest", f"{context}.{key} 必须是非空字符串"
        )
    return value.strip()


def _validate_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    scheme = parsed.scheme.lower()
    if scheme not in SUPPORTED_DOWNLOAD_SCHEMES:
        raise _manifest_error(
            "unsupported-url-scheme", f"不支持的下载协议：{scheme or '（空）'}"
        )
    if scheme in ("http", "https") and parsed.netloc == "":
        raise _manifest_error("invalid-url", "http(s) 下载地址缺少主机名")
    if scheme == "file" and parsed.path == "":
        raise _manifest_error("invalid-url", "file 下载地址缺少路径")
    return url


def _validate_file_name(file_name: str) -> str:
    """裸文件名：不许 `..`、路径分隔符、盘符/ADS 冒号、控制字符。"""
    if (
        file_name.strip() == ""
        or file_name in (".", "..")
        or any(
            character in _WINDOWS_INVALID_FILE_CHARS
            or ord(character) < 32
            for character in file_name
        )
        or file_name.rstrip(" .") != file_name
        or Path(file_name).name != file_name
    ):
        raise _manifest_error("invalid-file-name", f"清单文件名非法：{file_name!r}")
    return file_name


def _validate_target_subdir(value: str) -> str:
    if value not in MODEL_TARGET_SUBDIRS:
        raise _manifest_error(
            "invalid-target-subdir", f"清单目标子目录不在白名单：{value!r}"
        )
    return value


def load_manifest(path: str | Path) -> ModelPackManifest:
    """读并校验机器可读清单；任何结构问题都抛稳定 `ModelPackError`。"""
    manifest_path = Path(path)
    try:
        raw_text = manifest_path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise _manifest_error(
            "manifest-missing",
            "模型包清单缺失；安装包应带 packaging/model-packs/starter.json",
        ) from error
    except OSError as error:
        raise _manifest_error(
            "manifest-unreadable",
            f"模型包清单读不了：{error.strerror or 'IO 错误'}",
        ) from error
    except UnicodeError as error:
        raise _manifest_error(
            "manifest-unreadable", "模型包清单不是合法 UTF-8 文本"
        ) from error

    try:
        payload_raw = json.loads(raw_text)
    except ValueError as error:
        raise _manifest_error(
            "invalid-manifest", f"模型包清单不是合法 JSON：{error.msg}"
        ) from error

    payload = _require_mapping(payload_raw, "清单")
    schema_raw = payload.get("schemaVersion")
    if isinstance(schema_raw, bool) or not isinstance(schema_raw, int):
        raise _manifest_error("invalid-manifest", "清单.schemaVersion 必须是整数")
    if schema_raw != MODEL_PACK_SCHEMA_VERSION:
        raise _manifest_error(
            "unsupported-manifest-version",
            f"不支持的模型包清单版本：{schema_raw}",
        )

    packs_raw = payload.get("packs")
    if not isinstance(packs_raw, list) or not packs_raw:
        raise _manifest_error("invalid-manifest", "清单.packs 必须是非空数组")

    packs: list[ModelPack] = []
    pack_ids: set[str] = set()
    # 落点 → 首次记录的文件；跨包同落点只有在「同一份文件」时才允许（共享件）。
    shared_targets: dict[str, ModelPackFile] = {}
    for pack_index, pack_raw in enumerate(packs_raw):
        pack_context = f"packs[{pack_index}]"
        pack_obj = _require_mapping(pack_raw, pack_context)

        pack_id = _require_text(pack_obj, "id", pack_context)
        if _PACK_ID_PATTERN.fullmatch(pack_id) is None:
            raise _manifest_error(
                "invalid-pack-id", f"{pack_context}.id 不是合法包 id：{pack_id!r}"
            )
        if pack_id in pack_ids:
            raise _manifest_error("duplicate-pack", f"模型包 id 重复：{pack_id}")
        pack_ids.add(pack_id)

        kind = _require_text(pack_obj, "kind", pack_context)
        if kind not in MODEL_PACK_KINDS:
            raise _manifest_error(
                "invalid-pack-kind", f"{pack_context}.kind 不支持：{kind!r}"
            )

        label_raw = pack_obj.get("label")
        if label_raw is None:
            label = pack_id
        elif isinstance(label_raw, str) and label_raw.strip() != "":
            label = label_raw.strip()
        else:
            raise _manifest_error(
                "invalid-manifest", f"{pack_context}.label 必须是非空字符串"
            )

        files_raw = pack_obj.get("files")
        if not isinstance(files_raw, list) or not files_raw:
            raise _manifest_error(
                "invalid-manifest", f"{pack_context}.files 必须是非空数组"
            )

        files: list[ModelPackFile] = []
        # 包内同落点一律拒绝（一个包不该对同一目的地写两份承诺）。
        pack_target_paths: set[str] = set()
        for file_index, file_raw in enumerate(files_raw):
            file_context = f"{pack_context}.files[{file_index}]"
            file_obj = _require_mapping(file_raw, file_context)

            file_name = _validate_file_name(
                _require_text(file_obj, "file", file_context)
            )
            url = _validate_url(_require_text(file_obj, "url", file_context))

            size_raw = file_obj.get("sizeBytes")
            if (
                isinstance(size_raw, bool)
                or not isinstance(size_raw, int)
                or size_raw <= 0
            ):
                raise _manifest_error(
                    "invalid-size", f"{file_context}.sizeBytes 必须是正整数"
                )

            target_subdir = _validate_target_subdir(
                _require_text(file_obj, "targetSubdir", file_context)
            )
            license_name = _require_text(file_obj, "license", file_context)

            sha_raw = file_obj.get("sha256")
            if sha_raw is None:
                sha256 = None
            elif isinstance(sha_raw, str) and _SHA256_PATTERN.fullmatch(sha_raw):
                sha256 = sha_raw.lower()
            else:
                raise _manifest_error(
                    "invalid-sha256", f"{file_context}.sha256 必须是 64 位十六进制"
                )

            relative_path = f"{target_subdir}/{file_name}"
            if relative_path in pack_target_paths:
                raise _manifest_error(
                    "duplicate-target", f"清单目标路径重复：{relative_path}"
                )
            pack_target_paths.add(relative_path)

            model_file = ModelPackFile(
                file=file_name,
                url=url,
                size_bytes=size_raw,
                target_subdir=target_subdir,
                license=license_name,
                sha256=sha256,
            )
            # 跨包共享同一落点：必须整条记录等值（`ModelPackFile` 是 frozen dataclass，
            # 等值即全字段——URL/字节/sha/许可全同）；任何字段不同都是对同一目的地的
            # 两份不同承诺，下载/展示结果会取决于先装哪个包——必须响亮拒绝。
            existing = shared_targets.get(relative_path)
            if existing is not None and existing != model_file:
                raise _manifest_error(
                    "duplicate-target",
                    f"清单目标路径重复且跨包规格不一致：{relative_path}",
                )
            shared_targets.setdefault(relative_path, model_file)
            files.append(model_file)

        packs.append(
            ModelPack(id=pack_id, kind=kind, label=label, files=tuple(files))
        )

    return ModelPackManifest(
        schema_version=schema_raw, packs=tuple(packs)
    )


# ---------- 路径解析 ----------

def _repository_root() -> Path | None:
    """开发态仓库根；打包态返回 `None`。"""
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "packaging").is_dir() and (candidate / "src").is_dir():
        return candidate
    return None


def default_manifest_path(
    environ: Mapping[str, str] | None = None,
) -> Path:
    """清单候选：env 注入 → 开发态 `packaging/model-packs/starter.json` → 随包。"""
    environment = os.environ if environ is None else environ
    override = environment.get(MODEL_PACK_MANIFEST_ENV)
    if isinstance(override, str) and override.strip() != "":
        return Path(override.strip()).expanduser()

    candidates: list[Path] = []
    root = _repository_root()
    if root is not None:
        candidates.append(root / MODEL_PACK_DEFAULT_RELATIVE)
    # 打包态网关在 `<resources>/backend/canvas-gateway.exe`，向上两级是 resources。
    packaged = Path(sys.executable).resolve().parent.parent / "model-packs" / "starter.json"
    candidates.append(packaged)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return candidates[0]


def resolve_models_root(
    control_root: str | Path, install_root: str | Path
) -> Path:
    """模型根：唯一真源 `activeDirectory`（缺失时托管 `userdata/models`）。

    Why 只走 `model_paths.resolve_active_directory`：产品下载、已装判定、
    目录页与 ComfyUI 启动参数必须是同一个值；本模块不再维护第二份解析。
    """
    return Path(resolve_active_directory(control_root, install_root).path)


def resolve_target_path(models_root: str | Path, file: ModelPackFile) -> Path:
    """拼出并校验最终落点；越出 models 根立即拒绝。"""
    # 即使调用方绕过 load_manifest 直接造 ModelPackFile，也不让未校验的名字落盘。
    _validate_file_name(file.file)
    _validate_target_subdir(file.target_subdir)
    try:
        root = Path(os.path.abspath(str(Path(models_root).expanduser())))
        resolved = (root / file.target_subdir / file.file).resolve(strict=False)
    except (OSError, ValueError) as error:
        raise ModelPackError(
            "invalid-target-path",
            f"模型落点无法解析：{file.relative_path}",
            http_status=500,
        ) from error
    try:
        resolved.relative_to(root.resolve(strict=False))
    except ValueError as error:
        raise ModelPackError(
            "target-outside-root",
            f"模型落点越界：{file.relative_path}",
            http_status=500,
        ) from error
    return resolved


# ---------- 下载执行（线程内） ----------

class _ResponseLike(Protocol):
    status: int

    def read(self, size: int = -1) -> bytes: ...

    def close(self) -> None: ...


Opener = Callable[[str, Mapping[str, str]], _ResponseLike]


def _default_opener(url: str, headers: Mapping[str, str]) -> _ResponseLike:
    request = urllib.request.Request(url, headers=dict(headers))
    return urllib.request.urlopen(request, timeout=DOWNLOAD_REQUEST_TIMEOUT_SEC)


def _notify_progress(progress: ProgressCallback | None, written: int) -> None:
    """进度回调不能反过来打断 GB 级下载，所以异常只记 debug。"""
    if progress is None:
        return
    try:
        progress(written)
    except Exception:  # noqa: BLE001
        logger.debug("模型下载进度回调抛错（忽略）", exc_info=True)


def _cancelled_error() -> ModelPackError:
    # 取消是用户主动行为，不标 retryable：自动重试会在用户刚取消后又开始下载。
    return ModelPackError(
        "cancelled",
        "下载已取消",
        retryable=False,
        http_status=409,
        phase=MODEL_PHASE_CANCELLED,
    )


def _remove_part(part: Path) -> None:
    try:
        part.unlink(missing_ok=True)
    except OSError as error:
        logger.warning(
            "清理取消分片失败：%s", error.strerror or error.__class__.__name__
        )


def _raise_if_cancelled(
    cancel_event: threading.Event | None, part: Path
) -> None:
    if cancel_event is None or not cancel_event.is_set():
        return
    _remove_part(part)
    raise _cancelled_error()


def _copy_file_url(
    url: str,
    part: Path,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> None:
    """`file://` 分块拷贝：与 HTTP 一样可在块间响应取消并清理 `.part`。"""
    parsed = urllib.parse.urlsplit(url)
    path_text = urllib.request.url2pathname(urllib.parse.unquote(parsed.path))
    if parsed.netloc and parsed.netloc not in ("", "localhost"):
        path_text = f"//{parsed.netloc}{path_text}"

    cancelled = False
    with open(path_text, "rb") as source, part.open("wb") as handle:
        written = 0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            chunk = source.read(DOWNLOAD_CHUNK_SIZE)
            if not chunk:
                break
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            handle.write(chunk)
            written += len(chunk)
            _notify_progress(progress, written)
    if cancelled:
        _remove_part(part)
        raise _cancelled_error()


def _prepare_part(part: Path, expected_size: int) -> int:
    if not part.is_file():
        return 0
    size = part.stat().st_size
    if size > expected_size:
        part.unlink(missing_ok=True)
        return 0
    return size


def _fetch_to_part(
    url: str,
    part: Path,
    opener: Opener,
    progress: ProgressCallback | None,
    cancel_event: threading.Event | None = None,
) -> int:
    """把 URL 拉到 `.part`；服务端不认 Range 时整段重下。返回保留的字节数。"""
    offset = part.stat().st_size if part.is_file() else 0
    headers: dict[str, str] = {"Range": f"bytes={offset}-"} if offset > 0 else {}
    response = opener(url, headers)
    cancelled = False
    try:
        status = int(response.status)
        if status not in (200, 206):
            raise ModelPackError(
                "download-failed",
                f"下载服务返回 HTTP {status}",
                retryable=True,
            )
        if offset > 0 and status != 206:
            offset = 0
            _notify_progress(progress, 0)
        mode = "ab" if offset > 0 else "wb"
        written = offset
        with part.open(mode) as handle:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                chunk = response.read(DOWNLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                if cancel_event is not None and cancel_event.is_set():
                    cancelled = True
                    break
                handle.write(chunk)
                written += len(chunk)
                _notify_progress(progress, written)
    finally:
        response.close()
    if cancelled:
        _remove_part(part)
        raise _cancelled_error()
    return offset


def _verify_size(path: Path, expected_size: int) -> None:
    if not path.is_file():
        raise ModelPackError("missing-file", "文件不存在", retryable=True)
    actual_size = path.stat().st_size
    if actual_size != expected_size:
        raise ModelPackError(
            "size-mismatch",
            f"字节数不符：期望 {expected_size}，实际 {actual_size}",
            retryable=True,
        )


def _verify_final(path: Path, file: ModelPackFile) -> None:
    _verify_size(path, file.size_bytes)
    if file.sha256 is None:
        return
    try:
        verify_file(path, file.sha256, file.size_bytes)
    except DownloadError as error:
        raise ModelPackError(error.code, error.message) from error


def _check_part(part: Path, file: ModelPackFile) -> ModelPackError | None:
    """校验 `.part`；返回 None 表示可提交，否则返回本次错误（短分片保留续传）。"""
    if not part.is_file():
        return ModelPackError("size-mismatch", "分片文件不存在", retryable=True)

    size = part.stat().st_size
    if size < file.size_bytes:
        return ModelPackError(
            "size-mismatch",
            f"下载不完整：{size}/{file.size_bytes} 字节",
            retryable=True,
        )
    if size > file.size_bytes:
        part.unlink(missing_ok=True)
        return ModelPackError(
            "size-mismatch",
            f"下载字节数超出预期：{size}>{file.size_bytes}",
            retryable=True,
        )

    if file.sha256 is not None:
        try:
            verify_file(part, file.sha256, file.size_bytes)
        except DownloadError as error:
            # 内容坏了，续传没有意义：删掉，下一轮从头下。
            part.unlink(missing_ok=True)
            return ModelPackError(
                error.code,
                error.message,
                retryable=error.code in _RETRYABLE_DOWNLOAD_CODES,
            )
    return None


def download_model_file(
    file: ModelPackFile,
    destination: str | Path,
    *,
    opener: Opener | None = None,
    sleep_impl: SleepImpl = time.sleep,
    max_attempts: int = DOWNLOAD_MAX_ATTEMPTS,
    progress: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """下载一件模型到 destination：`.part` 断点、Range 回退、重试、字节数（可选 sha）。

    `cancel_event` 置位后，在块间立即停止、删掉当前 `.part` 并抛 `cancelled`；
    已提交的终态文件不删（取消不碰已安装文件）。
    """
    if max_attempts < 1:
        raise ValueError("max_attempts 必须 >= 1")
    _validate_url(file.url)
    scheme = urllib.parse.urlsplit(file.url).scheme.lower()

    target = Path(destination)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ModelPackError(
            "target-unwritable",
            f"模型目录不可写：{error.strerror or error.__class__.__name__}",
            http_status=500,
        ) from error
    part = target.with_name(f"{target.name}.part")
    _raise_if_cancelled(cancel_event, part)

    if target.is_file():
        try:
            _verify_final(target, file)
        except ModelPackError as error:
            logger.warning(
                "已有模型校验失败，删除后重下（%s）：%s",
                error.code,
                file.file,
            )
            target.unlink(missing_ok=True)
            # 终态已坏时，旧 .part 可能是上一版/半成品；没有 sha 的情况下
            # 「大小对」不代表内容对，宁可从头下，不把旧分片续成新模型。
            part.unlink(missing_ok=True)
        else:
            _notify_progress(progress, file.size_bytes)
            return target

    fetch = opener or _default_opener
    last_error = ModelPackError("download-failed", "下载未开始", retryable=True)
    for attempt in range(1, max_attempts + 1):
        _raise_if_cancelled(cancel_event, part)
        resumed_from = _prepare_part(part, file.size_bytes)
        # P-173：续传起步先按盘上已有 `.part` 报一次进度（口径＝已下载量，
        # 不是新增量）。Why：首个真实块级进度要等第一块响应字节落盘；首包
        # 握手/CDN 冷启动可能耗几十秒，这期间哪怕盘上已有几十 GB，前端也只
        # 看到 0%。`file://` 不预置：它不支持 Range，`_copy_file_url` 会以
        # "wb" 从头重拷，先报续传量反而让进度倒退。
        if resumed_from > 0 and scheme != "file":
            _notify_progress(progress, resumed_from)
        try:
            if resumed_from < file.size_bytes:
                if scheme == "file":
                    _copy_file_url(file.url, part, progress, cancel_event)
                    resumed_from = 0
                else:
                    resumed_from = _fetch_to_part(
                        file.url, part, fetch, progress, cancel_event
                    )
        except ModelPackError as error:
            if error.code == "cancelled":
                raise
            _raise_if_cancelled(cancel_event, part)
            last_error = error
        except OSError as error:
            _raise_if_cancelled(cancel_event, part)
            last_error = ModelPackError(
                "download-failed",
                f"下载中断：{error.strerror or error.__class__.__name__}",
                retryable=True,
            )
        else:
            check_error = _check_part(part, file)
            if check_error is None:
                _raise_if_cancelled(cancel_event, part)
                try:
                    os.replace(part, target)
                except OSError as error:
                    # Windows 上目标被 ComfyUI 打开时 rename 会失败；留 .part 下轮再试。
                    last_error = ModelPackError(
                        "commit-failed",
                        f"提交模型文件失败：{error.strerror or error.__class__.__name__}",
                        retryable=True,
                    )
                else:
                    return target
            else:
                last_error = check_error

        if last_error.code == "cancelled":
            raise last_error
        logger.warning(
            "第 %s/%s 次模型下载失败（%s，%s）：%s",
            attempt,
            max_attempts,
            file.file,
            last_error.code,
            last_error.message,
        )
        if attempt < max_attempts:
            delay = min(
                DOWNLOAD_RETRY_BACKOFF_BASE_SEC**attempt,
                DOWNLOAD_RETRY_BACKOFF_MAX_SEC,
            )
            if cancel_event is None:
                sleep_impl(delay)
            else:
                remaining = delay
                while remaining > 0:
                    _raise_if_cancelled(cancel_event, part)
                    step = min(_CANCEL_POLL_INTERVAL_SEC, remaining)
                    sleep_impl(step)
                    remaining -= step
    _raise_if_cancelled(cancel_event, part)
    raise last_error


# ---------- 管家 ----------

@dataclass
class _Operation:
    operation_id: str
    kind: str
    phase: str
    started_at: float
    pack_ids: tuple[str, ...]
    files_total: int
    bytes_total: int
    current_file: str | None = None
    files_done: int = 0
    bytes_done: int = 0
    finished_at: float | None = None
    error: dict[str, Any] | None = None
    # 只作内部幂等判据，不进 to_dict（状态形状保持既有 13 键）。
    cancel_requested: bool = False

    @property
    def progress(self) -> float:
        if self.bytes_total <= 0:
            return 1.0 if self.finished_at is not None else 0.0
        return max(0.0, min(1.0, self.bytes_done / self.bytes_total))

    def to_dict(self) -> dict[str, Any]:
        return {
            "operationId": self.operation_id,
            "kind": self.kind,
            "phase": self.phase,
            "progress": round(self.progress, 4),
            "packs": list(self.pack_ids),
            "currentFile": self.current_file,
            "filesTotal": self.files_total,
            "filesDone": self.files_done,
            "bytesTotal": self.bytes_total,
            "bytesDone": self.bytes_done,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "error": self.error,
        }


def is_operation_id(value: object) -> bool:
    return isinstance(value, str) and value.startswith(MODEL_PACK_OPERATION_PREFIX)


def _stat_size(path: Path) -> int | None:
    try:
        if path.is_file():
            return path.stat().st_size
    except OSError:
        return None
    return None


def _supports_keyword(func: object, name: str) -> bool:
    """判断注入下载器是否收 `cancel_event`；老假件只收 progress 时保持兼容。"""
    try:
        signature = inspect.signature(func)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    parameters = signature.parameters
    if name in parameters:
        return True
    return any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )


class ModelPackManager:
    """模型包管家：清单校验、已装/缺件、后台顺序下载；不碰运行时状态机。"""

    def __init__(
        self,
        manifest_path: str | Path | None = None,
        *,
        paths: RuntimePaths | None = None,
        models_root: str | Path | None = None,
        download_impl: ModelFileDownloader | None = None,
        clock: Callable[[], float] = time.time,
        operation_id_factory: Callable[[], str] | None = None,
        logger_impl: logging.Logger | None = None,
    ) -> None:
        self._clock = clock
        self._logger = logger_impl or logger
        self._manifest_path = Path(manifest_path) if manifest_path is not None else None
        self._models_root = Path(models_root) if models_root is not None else None
        self._download_impl = download_impl or download_model_file
        self._download_accepts_cancel = _supports_keyword(
            self._download_impl, "cancel_event"
        )
        self._operation_id_factory = operation_id_factory or (
            lambda: f"{MODEL_PACK_OPERATION_PREFIX}{uuid.uuid4().hex}"
        )

        self._path_error: RuntimePathError | None = None
        if paths is None and models_root is None:
            try:
                paths = resolve_runtime_paths()
            except RuntimePathError as error:
                self._path_error = error
        self._paths = paths

        self._lock = threading.RLock()
        self._operation: _Operation | None = None
        self._operation_done = threading.Event()
        self._worker: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._cancel_event = threading.Event()
        self._shutting_down = False
        self._last_error: dict[str, Any] | None = None

    # ---------- 对外动作 ----------

    def status(self) -> dict[str, Any]:
        """只读快照；清单/模型根问题都落成 `error`，不在状态口抛。"""
        with self._lock:
            active = self._active_operation_locked() is not None
            last_operation = self._operation
            operation = (
                None if last_operation is None else last_operation.to_dict()
            )
            last_phase = None if last_operation is None else last_operation.phase
            last_error = self._last_error
            cancelled = (
                last_phase == MODEL_PHASE_CANCELLED and last_error is not None
            )

        try:
            manifest = load_manifest(self._manifest_path_value())
        except ModelPackError as error:
            return self._snapshot_without_manifest(error, operation, active)

        models_root, root_error = self._models_root_or_error()
        if models_root is None:
            packs = [
                self._pack_snapshot_unknown(pack) for pack in manifest.packs
            ]
            error = last_error if last_error is not None else root_error
            # 根不可用时「装没装」无从判断：unknown 比 missing 诚实；
            # 已经有过失败 operation 时仍报 failed，便于前端直接展示原因。
            if active:
                state = MODEL_STATE_DOWNLOADING
            elif cancelled:
                state = MODEL_STATE_CANCELLED
            elif last_error is not None:
                state = MODEL_STATE_FAILED
            else:
                state = MODEL_STATE_UNKNOWN
            return self._snapshot(
                state=state,
                packs=packs,
                # 根不可用时仍给出真实下载量：按落点去重，共享件不重复计数。
                total_bytes=manifest.unique_total_bytes,
                installed_bytes=None,
                missing_bytes=None,
                operation=operation,
                error=error,
            )

        packs = [self._pack_snapshot(pack, models_root) for pack in manifest.packs]
        total_bytes = manifest.unique_total_bytes
        # 共享件在多个包里各出现一次；已装字节同样按落点去重，否则 installed 会虚高。
        installed_bytes = sum(
            {
                item["relativePath"]: item["sizeBytes"]
                for pack in packs
                for item in pack["files"]
                if item["installed"]
            }.values()
        )
        file_error = next(
            (
                item["error"]
                for pack in packs
                for item in pack["files"]
                if item.get("error") is not None
            ),
            None,
        )
        error = last_error if last_error is not None else file_error
        state = self._state_locked(
            packs, active=active, cancelled=cancelled, error=error
        )
        return self._snapshot(
            state=state,
            packs=packs,
            total_bytes=total_bytes,
            installed_bytes=installed_bytes,
            missing_bytes=total_bytes - installed_bytes,
            operation=operation,
            error=error,
            models_root=models_root,
        )

    def install(self, pack_ids: Sequence[str] | None = None) -> str:
        """启动一个后台安装 operation；重复请求返回同一 operationId。

        全部已装时返回 `already-installed` 哨兵（路由回 200）。未知包/坏清单
        同步抛 `ModelPackError`，不假装受理。
        """
        with self._lock:
            self._raise_if_shutting_down()
            # 先校验请求（未知包永远 400），再判断是否有 operation 在跑；
            # 否则「正在下 image 时点 video」会被静默当成 image 的重复请求。
            manifest = load_manifest(self._manifest_path_value())
            selected = manifest.select_packs(pack_ids)

            requested_ids = frozenset(pack.id for pack in selected)
            active = self._active_operation_locked()
            if active is not None:
                if requested_ids == frozenset(active.pack_ids):
                    return active.operation_id
                raise ModelPackError(
                    ERROR_OPERATION_IN_PROGRESS_CODE,
                    f"另一个模型包安装正在进行：{', '.join(active.pack_ids)}",
                    retryable=True,
                    http_status=409,
                )

            models_root = self._require_models_root()

            # 同一落点可能在多个包里出现（共享件）：按落点去重，只下一次，
            # operation 的件数/字节也才与真实下载量一致。
            missing_by_path: dict[str, ModelPackFile] = {}
            for pack in selected:
                for model_file in pack.files:
                    target = resolve_target_path(models_root, model_file)
                    if _stat_size(target) != model_file.size_bytes:
                        missing_by_path.setdefault(
                            model_file.relative_path, model_file
                        )
            missing = tuple(missing_by_path.values())

            if not missing:
                self._last_error = None
                return ACTION_ALREADY_INSTALLED

            operation = _Operation(
                operation_id=self._operation_id_factory(),
                kind=MODEL_PACK_OPERATION_KIND,
                phase=MODEL_PHASE_DOWNLOADING,
                started_at=self._clock(),
                pack_ids=tuple(pack.id for pack in selected),
                files_total=len(missing),
                bytes_total=sum(item.size_bytes for item in missing),
            )
            cancel_event = threading.Event()
            self._operation = operation
            self._operation_done = threading.Event()
            self._cancel_event = cancel_event
            self._last_error = None
            self._start_worker_locked(
                operation, missing, models_root, cancel_event
            )
            return operation.operation_id

    def cancel(self) -> str:
        """请求取消当前 operation；无活跃 operation 时幂等返回哨兵。

        `cancel()` 只置取消事件并立即返回；worker 在块间停下后把 operation 收口为
        `cancelled`，同时清理当前 `.part`。已提交的终态模型文件不动。
        """
        with self._lock:
            self._raise_if_shutting_down()
            active = self._active_operation_locked()
            if active is None:
                return ACTION_NOT_RUNNING
            if active.cancel_requested:
                return ACTION_ALREADY_CANCELLING
            active.cancel_requested = True
            self._cancel_event.set()
            return active.operation_id

    def wait(self, timeout: float | None = None) -> dict[str, Any]:
        with self._lock:
            active = self._active_operation_locked()
            done_event = self._operation_done
        if active is not None:
            done_event.wait(timeout)
        return self.status()

    def shutdown(self) -> None:
        """进程退场：只置停止标记并短等，已下完的分片留给下次续传。"""
        with self._lock:
            self._shutting_down = True
            self._stop_event.set()
            worker = self._worker
        if (
            worker is not None
            and worker.is_alive()
            and worker is not threading.current_thread()
        ):
            worker.join(timeout=1.0)

    # ---------- 内部 ----------

    def _manifest_path_value(self) -> Path:
        return self._manifest_path or default_manifest_path()

    def _models_root_or_error(self) -> tuple[Path | None, ModelPackError | None]:
        if self._models_root is not None:
            root = self._models_root.expanduser()
            if not root.is_absolute():
                return None, ModelPackError(
                    "models-root-not-absolute",
                    "模型根必须是绝对路径",
                    http_status=500,
                )
            return Path(os.path.abspath(str(root))), None
        if self._path_error is not None:
            return None, ModelPackError(
                self._path_error.code,
                self._path_error.message,
                http_status=500,
            )
        if self._paths is None:
            return None, ModelPackError(
                "data-dir-missing", "运行时路径尚未解析", http_status=500
            )
        resolved = resolve_active_directory(
            self._paths.control_root, self._paths.install_root
        )
        if resolved.source == ACTIVE_SOURCE_USER and not resolved.exists:
            # 用户显式选的根不可用（拔盘/目录被移走）：不回落、不当成 missing，
            # 宁可 unknown 也不把下载静默写到 C 盘。
            return None, ModelPackError(
                MODELS_ROOT_UNAVAILABLE_CODE,
                "模型目录不可用（盘未连接或目录已被移动）；"
                "请到「模型目录」页重新选择。",
                http_status=500,
            )
        return resolved.path, None

    def _require_models_root(self) -> Path:
        root, error = self._models_root_or_error()
        if root is None:
            raise error or ModelPackError(
                MODELS_ROOT_UNAVAILABLE_CODE, "模型根不可用", http_status=500
            )
        return root

    def _active_operation_locked(self) -> _Operation | None:
        operation = self._operation
        if operation is None or operation.finished_at is not None:
            return None
        return operation

    def _start_worker_locked(
        self,
        operation: _Operation,
        files: Sequence[ModelPackFile],
        models_root: Path,
        cancel_event: threading.Event,
    ) -> None:
        thread = threading.Thread(
            target=self._run_install,
            args=(operation, tuple(files), models_root, cancel_event),
            name=f"model-pack-{operation.operation_id}",
            daemon=True,
        )
        self._worker = thread
        thread.start()

    def _run_install(
        self,
        operation: _Operation,
        files: tuple[ModelPackFile, ...],
        models_root: Path,
        cancel_event: threading.Event,
    ) -> None:
        base_bytes = 0
        current_target: Path | None = None
        try:
            for index, model_file in enumerate(files, start=1):
                if self._stop_event.is_set():
                    raise ModelPackError(
                        "shutting-down",
                        "模型包安装正在关停；下次启动会从断点继续。",
                        retryable=True,
                        http_status=503,
                        phase=MODEL_PHASE_FAILED,
                    )
                with self._lock:
                    operation.current_file = model_file.relative_path
                    operation.bytes_done = base_bytes

                def report(
                    written: int,
                    *,
                    _base: int = base_bytes,
                    _expected: int = model_file.size_bytes,
                ) -> None:
                    bounded = max(0, min(int(written), _expected))
                    with self._lock:
                        operation.bytes_done = _base + bounded

                current_target = resolve_target_path(models_root, model_file)
                # 下载器能收 cancel_event 就块间中断；老假件只收 progress 时，
                # 这里在文件边界仍会检查，取消最迟在下一件前生效。
                if cancel_event.is_set():
                    raise _cancelled_error()
                if self._download_accepts_cancel:
                    self._download_impl(
                        model_file,
                        current_target,
                        progress=report,
                        cancel_event=cancel_event,
                    )
                else:
                    self._download_impl(
                        model_file, current_target, progress=report
                    )
                if cancel_event.is_set():
                    raise _cancelled_error()

                base_bytes += model_file.size_bytes
                with self._lock:
                    operation.files_done = index
                    operation.bytes_done = base_bytes

            if cancel_event.is_set():
                raise _cancelled_error()
            with self._lock:
                self._finish_locked(operation)
        except ModelPackError as error:
            if error.code == "cancelled" or cancel_event.is_set():
                with self._lock:
                    self._cancel_locked(
                        operation, current_target, _cancelled_error()
                    )
            else:
                self._logger.warning(
                    "模型包安装失败（%s，%s）：%s",
                    operation.current_file or "-",
                    error.code,
                    error.message,
                )
                with self._lock:
                    self._fail_locked(operation, error)
        except Exception as error:  # noqa: BLE001 —— 线程必须收口，不能静默死掉
            if cancel_event.is_set():
                # 取消置位后仍抛非 ModelPackError：按取消收口，异常必须留痕（禁止静默失败）。
                self._logger.exception("模型包安装线程异常（取消已置位，按取消收口）")
                with self._lock:
                    self._cancel_locked(
                        operation, current_target, _cancelled_error()
                    )
                return
            mapped = self._as_model_pack_error(error)
            self._logger.exception("模型包安装线程异常（%s）", mapped.code)
            with self._lock:
                self._fail_locked(operation, mapped)

    def _as_model_pack_error(self, error: BaseException) -> ModelPackError:
        if isinstance(error, ModelPackError):
            return error
        code_raw = getattr(error, "code", None)
        message_raw = getattr(error, "message", None)
        code = str(code_raw) if code_raw else "model-download-failed"
        message = str(message_raw) if message_raw else "模型包安装失败"
        return ModelPackError(
            code,
            message,
            retryable=code in _RETRYABLE_DOWNLOAD_CODES,
            http_status=500,
            phase=MODEL_PHASE_FAILED,
        )

    def _finish_locked(self, operation: _Operation) -> None:
        operation.phase = MODEL_PHASE_READY
        operation.current_file = None
        operation.files_done = operation.files_total
        operation.bytes_done = operation.bytes_total
        operation.finished_at = self._clock()
        operation.error = None
        self._last_error = None
        self._operation_done.set()

    def _fail_locked(self, operation: _Operation, error: ModelPackError) -> None:
        now = self._clock()
        operation.phase = MODEL_PHASE_FAILED
        operation.finished_at = now
        payload = error.payload(at=now)
        # 下载线抛出的 ModelPackError 未必带 phase；落到 operation 上统一成 failed。
        payload["phase"] = error.phase or MODEL_PHASE_FAILED
        operation.error = payload
        self._last_error = operation.error
        self._operation_done.set()

    def _cancel_locked(
        self,
        operation: _Operation,
        current_target: Path | None,
        error: ModelPackError,
    ) -> None:
        """收口取消：只删当前 `.part`，不删任何已提交的终态文件。"""
        self._cleanup_part(current_target)
        now = self._clock()
        operation.phase = MODEL_PHASE_CANCELLED
        operation.finished_at = now
        payload = error.payload(at=now)
        payload["phase"] = MODEL_PHASE_CANCELLED
        operation.error = payload
        self._last_error = payload
        self._operation_done.set()

    def _cleanup_part(self, target: Path | None) -> None:
        if target is None:
            return
        _remove_part(target.with_name(f"{target.name}.part"))

    def _raise_if_shutting_down(self) -> None:
        if self._shutting_down:
            raise ModelPackError(
                "shutting-down",
                "模型包管家正在关停；稍后重启程序再试。",
                retryable=True,
                http_status=503,
            )

    def _pack_snapshot(self, pack: ModelPack, models_root: Path) -> dict[str, Any]:
        files = [self._file_snapshot(item, models_root) for item in pack.files]
        installed = all(item["installed"] for item in files)
        installed_bytes = sum(
            item["sizeBytes"] for item in files if item["installed"]
        )
        return {
            "id": pack.id,
            "kind": pack.kind,
            "label": pack.label,
            "fileCount": len(files),
            "totalBytes": pack.total_bytes,
            "installedBytes": installed_bytes,
            "missingBytes": pack.total_bytes - installed_bytes,
            "installed": installed,
            "files": files,
        }

    def _file_snapshot(
        self, file: ModelPackFile, models_root: Path
    ) -> dict[str, Any]:
        try:
            target = resolve_target_path(models_root, file)
        except ModelPackError as error:
            # 单个落点越界（例如用户把子目录做成了指向盘外的符号链接）不能把
            # 整个状态口打成 500；落成该文件的错误，状态快照仍然可读。
            return {
                "file": file.file,
                "targetSubdir": file.target_subdir,
                "relativePath": file.relative_path,
                "sizeBytes": file.size_bytes,
                "license": file.license,
                "sha256": file.sha256,
                "installed": False,
                "bytesOnDisk": None,
                "partialBytes": None,
                "error": error.payload(at=self._clock()),
            }
        final_bytes = _stat_size(target)
        part_bytes = _stat_size(target.with_name(f"{target.name}.part"))
        installed = final_bytes == file.size_bytes
        # 不回传 url：清单以后可能放签名地址，状态口不需要把它广播出去。
        return {
            "file": file.file,
            "targetSubdir": file.target_subdir,
            "relativePath": file.relative_path,
            "sizeBytes": file.size_bytes,
            "license": file.license,
            "sha256": file.sha256,
            "installed": installed,
            "bytesOnDisk": final_bytes,
            "partialBytes": 0 if installed else (part_bytes or 0),
            "error": None,
        }

    def _pack_snapshot_unknown(self, pack: ModelPack) -> dict[str, Any]:
        return {
            "id": pack.id,
            "kind": pack.kind,
            "label": pack.label,
            "fileCount": len(pack.files),
            "totalBytes": pack.total_bytes,
            "installedBytes": None,
            "missingBytes": None,
            "installed": None,
            "files": [
                {
                    "file": item.file,
                    "targetSubdir": item.target_subdir,
                    "relativePath": item.relative_path,
                    "sizeBytes": item.size_bytes,
                    "license": item.license,
                    "sha256": item.sha256,
                    "installed": None,
                    "bytesOnDisk": None,
                    "partialBytes": None,
                    "error": None,
                }
                for item in pack.files
            ],
        }

    def _state_locked(
        self,
        packs: Sequence[Mapping[str, Any]],
        *,
        active: bool,
        cancelled: bool,
        error: Mapping[str, Any] | None,
    ) -> str:
        if active:
            return MODEL_STATE_DOWNLOADING
        if cancelled:
            return MODEL_STATE_CANCELLED
        if error is not None:
            return MODEL_STATE_FAILED
        installed_flags = [
            item["installed"]
            for pack in packs
            for item in pack["files"]
        ]
        if installed_flags and all(installed_flags):
            return MODEL_STATE_INSTALLED
        if any(installed_flags):
            return MODEL_STATE_PARTIAL
        return MODEL_STATE_MISSING

    def _snapshot(
        self,
        *,
        state: str,
        packs: list[dict[str, Any]],
        total_bytes: int | None,
        installed_bytes: int | None,
        missing_bytes: int | None,
        operation: dict[str, Any] | None,
        error: ModelPackError | dict[str, Any] | None,
        models_root: Path | None = None,
    ) -> dict[str, Any]:
        now = self._clock()
        return {
            "schemaVersion": MODEL_PACK_SCHEMA_VERSION,
            "state": state,
            "packs": packs,
            # 只读诊断数值：API 可带，前端不展示绝对路径。
            "modelsRoot": None if models_root is None else str(models_root),
            "totalBytes": total_bytes,
            "installedBytes": installed_bytes,
            "missingBytes": missing_bytes,
            "operation": operation,
            "error": (
                None
                if error is None
                else error.payload(at=now)
                if isinstance(error, ModelPackError)
                else error
            ),
            "updatedAt": now,
        }

    def _snapshot_without_manifest(
        self,
        error: ModelPackError,
        operation: dict[str, Any] | None,
        active: bool,
    ) -> dict[str, Any]:
        return self._snapshot(
            state=MODEL_STATE_DOWNLOADING if active else MODEL_STATE_FAILED,
            packs=[],
            total_bytes=None,
            installed_bytes=None,
            missing_bytes=None,
            operation=operation,
            error=error,
        )


__all__ = [
    "ACTION_ALREADY_CANCELLING",
    "ACTION_ALREADY_INSTALLED",
    "ACTION_NOT_RUNNING",
    "MODEL_PACK_DEFAULT_RELATIVE",
    "MODEL_PACK_MANIFEST_ENV",
    "MODEL_PACK_OPERATION_KIND",
    "MODEL_PACK_OPERATION_PREFIX",
    "MODEL_PACK_SCHEMA_VERSION",
    "MODEL_PHASE_CANCELLED",
    "MODEL_PHASE_DOWNLOADING",
    "MODEL_PHASE_FAILED",
    "MODEL_PHASE_READY",
    "MODEL_STATE_CANCELLED",
    "MODEL_STATE_DOWNLOADING",
    "MODEL_STATE_FAILED",
    "MODEL_STATE_INSTALLED",
    "MODEL_STATE_MISSING",
    "MODEL_STATE_PARTIAL",
    "MODEL_STATE_UNKNOWN",
    "MODEL_TARGET_SUBDIRS",
    "ModelPack",
    "ModelPackError",
    "ModelPackFile",
    "ModelPackManager",
    "ModelPackManifest",
    "default_manifest_path",
    "download_model_file",
    "is_operation_id",
    "load_manifest",
    "resolve_models_root",
    "resolve_target_path",
]

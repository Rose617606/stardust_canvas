"""安装布局、校验解压、安装状态与原子提交（首启托管 MVP 第 3 件）。

## 这一件回答什么

「这个 bundle 装到哪、包怎么安全落到 staging、依赖怎么离线装、进度写到哪、
什么时候算装完。」
本文件覆盖**路径规划 + 校验后安全解压 + venv/离线 pip + 进度状态 +
目录级原子改名 + 就绪标记 + 总编排**；不下载、不启动 ComfyUI。

## 语义约定

- 版本目录名：`"b" + base64url(sha256(f"{version}\\0{buildId}\\0{target}")[:4]).rstrip("=")`
  （短且稳定，为 Windows 深层路径留空间）。
- Windows venv 在 `%USERPROFILE%\\.stardust-c\\<bundle-id>`；其他平台
  `<install_root>/backend/<id>/.venv`。
- 下载包先双校验（字节数 + sha256），再解压到
  `backend/<id>.tmp`，成功后 `os.replace` 原子改名。
- 包内顶层若有 `comfyui-backend/` 则展平一层；
  根下必须有 `ComfyUI/`。
- 安装完成判据 = **`.ready` + `current.json` 指向本版本目录**；`current.json` 记
  `{version,target,buildId,directory,launchArgs}`。
  总编排把 `.ready` **放到最后**写；指针写成功之前落标记会留下「标记在、指针缺」
  的半残现场，由 `install_bundle` 的补指针分支自愈（P-259）。
- `install-state.json` 只做**进度/诊断**：既有行为放在插件数据目录，
  是**全局单文件**（不按 bundle 分目录，多版本共存时
  互相覆盖）；本仓按任务书落到 `<install_root>/backend/`，同样全局一份。
  它**不参与完成判定**，**不替代** `.ready`，也**不替代** `current.json`。

## 防御边界

- 安装根必须是绝对路径（既有行为 `resolve_install_dir` 同判据）。
- 解压拒绝绝对路径、盘符、UNC、`..`、符号链接/硬链接与特殊成员；落盘前再
  用 `resolve()` 二次确认没有逃出 staging。
- 目标目录已存在时**绝不覆盖**：能证明是本安装的未完成残留（锁 pid 已死，
  或历史版本遗留的 `ComfyUI/main.py` 树）就改名隔离后重装；无法证明归属
  （用户数据 / 锁存活 / 无法判定）则 `target-exists` 拒绝。
- staging 所有权用兄弟锁文件（`backend/<id>.tmp.lock`，`O_CREAT|O_EXCL`）：
  pid 已死才隔离；存活/无法判定一律 `staging-exists`，不误伤另一进程。
- 拒绝分支都带稳定 `code`，供上层翻成人话。
"""

from __future__ import annotations

import base64
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import threading
import time
import zipfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Final

from .constants import (
    BACKEND_SUBDIR,
    BUNDLE_FLATTEN_DIRNAME,
    BUNDLED_GIT_BACKEND_PACKAGE,
    BUNDLED_GIT_BACKEND_WHEEL_GLOB,
    COMFYUI_DIRNAME,
    COMFYUI_ENTRY_FILENAME,
    CURRENT_POINTER_FILENAME,
    DIRECTML_REQUIREMENTS_FILENAME,
    DIRECTML_TARGET,
    DOWNLOADS_SUBDIR,
    INSTALL_PHASE_CREATING_VENV,
    INSTALL_PHASE_EXTRACTING,
    INSTALL_PHASE_FAILED,
    INSTALL_PHASE_INSTALLING,
    INSTALL_PHASE_READY,
    INSTALL_PHASE_VERIFYING,
    INSTALL_PHASES,
    INSTALL_STATE_FILENAME,
    ISOLATION_TIMESTAMP_FORMAT,
    LOGS_SUBDIR,
    MANAGER_REQUIREMENTS_FILENAME,
    PIP_INSTALL_TIMEOUT_SEC,
    PYTHON_EDGE_WHITESPACE,
    READY_MARKER_FILENAME,
    REQUIREMENTS_FILENAME,
    STAGING_CLAIM_SCHEMA_VERSION,
    STAGING_CLAIM_SUFFIX,
    STAGING_DIR_SUFFIX,
    STALE_STAGING_PREFIX,
    STALE_VERSION_PREFIX,
    USERDATA_SUBDIR,
    WHEELS_DIRNAME,
    WINDOWS_VENV_ROOT_DIRNAME,
    XPU_REQUIREMENTS_FILENAME,
    XPU_TARGET,
)
from .acceleration_check import (
    AccelerationStatus,
    bundled_acceleration_requirements,
    run_self_check,
    write_acceleration_status,
)
from .downloader import DownloadError, _unique_temporary_path, download_bundle, verify_file
from .manifest import Bundle, WheelOverride

logger = logging.getLogger(__name__)

_BUNDLE_ID_HASH_BYTES: Final = 4
_VENV_PYTHON_RELATIVE_WINDOWS: Final = Path("Scripts") / "python.exe"
_VENV_PYTHON_RELATIVE_POSIX: Final = Path("bin") / "python"
_DRIVE_PREFIX: Final = re.compile(r"^[A-Za-z]:")
_STDERR_TAIL_CHARS: Final = 500
_VENV_MODULE_ARGS: Final = ("-m", "venv")
_PIP_INSTALL_MODULE_ARGS: Final = ("-m", "pip", "install")
_PIP_NO_INDEX_FLAG: Final = "--no-index"
_PIP_FIND_LINKS_FLAG: Final = "--find-links"
_PIP_REQUIREMENTS_FLAG: Final = "-r"
WheelDownloadImpl = Callable[[WheelOverride, Path], object]

# Windows 进程存活探测（只用 stdlib ctypes，不引第三方依赖）。
# Why 不用 `os.kill(pid, 0)`：Windows 上 os.kill 走 TerminateProcess——探活会变成
# 真杀进程；必须走 OpenProcess/GetExitCodeProcess。
_WINDOWS_PROCESS_QUERY_LIMITED_INFORMATION: Final = 0x1000
_WINDOWS_STILL_ACTIVE: Final = 259
_WINDOWS_ERROR_ACCESS_DENIED: Final = 5
_WINDOWS_ERROR_INVALID_PARAMETER: Final = 87

# `runner(argv, cwd) -> 退出码`。注入点让单测不真跑 subprocess、不联网。
CommandRunner = Callable[[Sequence[str], Path], int]

# 本进程当前持有的 staging 锁（解析后的绝对路径）。Why 需要它：`install_bundle`
# 预检抢锁后，`extract_bundle` 还会再调一次 `_claim_staging`；没有这层，
# 同一进程会被自己的锁判成「另一进程正在安装」。
_CLAIM_LOCK = threading.Lock()
_ACTIVE_CLAIMS: set[str] = set()


class InstallClaimState(Enum):
    """staging 锁文件的四种判定；只有 DEAD 允许隔离，UNKNOWN 一律保守拒绝。"""

    ABSENT = "absent"
    ALIVE = "alive"
    DEAD = "dead"
    UNKNOWN = "unknown"


class InstallError(Exception):
    """安装布局/提交失败；`code` 是稳定判据。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class InstallLayout:
    install_root: Path
    bundle_id: str
    downloads_dir: Path
    backend_dir: Path
    version_dir: Path
    staging_dir: Path
    userdata_dir: Path
    venv_dir: Path
    ready_marker: Path
    current_pointer: Path
    logs_dir: Path
    install_state: Path


def bundle_directory(version: str, build_id: str, target: str = "") -> str:
    """版本目录名：与版本+buildId+target 绑定的短哈希。"""
    identity = f"{version}\0{build_id}\0{target}".encode("utf-8")
    suffix = (
        base64.urlsafe_b64encode(hashlib.sha256(identity).digest()[:_BUNDLE_ID_HASH_BYTES])
        .decode("ascii")
        .rstrip("=")
    )
    return f"b{suffix}"


def venv_directory(
    install_root: str | Path,
    directory: str,
    *,
    platform: str = sys.platform,
    home_dir: str | Path | None = None,
) -> Path:
    if platform == "win32":
        home = (
            Path(home_dir)
            if home_dir is not None
            else Path(os.environ.get("USERPROFILE") or Path.home())
        )
        return home / WINDOWS_VENV_ROOT_DIRNAME / directory
    return Path(install_root) / BACKEND_SUBDIR / directory / ".venv"


def venv_python(venv_dir: str | Path, *, platform: str = sys.platform) -> Path:
    relative = (
        _VENV_PYTHON_RELATIVE_WINDOWS
        if platform == "win32"
        else _VENV_PYTHON_RELATIVE_POSIX
    )
    return Path(venv_dir) / relative


def plan_install(
    bundle: Bundle,
    install_root: str | Path,
    *,
    platform: str = sys.platform,
    home_dir: str | Path | None = None,
) -> InstallLayout:
    """给出这套 bundle 的全部落点；不做任何 I/O。"""
    root = Path(install_root).expanduser()
    if not root.is_absolute():
        raise InstallError(
            "install-root-not-absolute", f"安装路径必须是绝对路径：{install_root}"
        )
    root = Path(os.path.abspath(str(root)))

    directory = bundle_directory(bundle.version, bundle.build_id, bundle.target)
    backend_dir = root / BACKEND_SUBDIR
    version_dir = backend_dir / directory
    return InstallLayout(
        install_root=root,
        bundle_id=directory,
        downloads_dir=root / DOWNLOADS_SUBDIR,
        backend_dir=backend_dir,
        version_dir=version_dir,
        staging_dir=backend_dir / f"{directory}{STAGING_DIR_SUFFIX}",
        userdata_dir=root / USERDATA_SUBDIR,
        venv_dir=venv_directory(
            root, directory, platform=platform, home_dir=home_dir
        ),
        ready_marker=version_dir / READY_MARKER_FILENAME,
        current_pointer=backend_dir / CURRENT_POINTER_FILENAME,
        logs_dir=root / LOGS_SUBDIR,
        install_state=backend_dir / INSTALL_STATE_FILENAME,
    )


# ---------- 安装所有权（P-221 H2） ----------

def staging_claim_path(layout: InstallLayout) -> Path:
    """staging 所有权锁：与 staging 同目录的兄弟文件（`<id>.tmp.lock`）。

    Why 放兄弟而不是 staging 内：锁必须先于目录存在，才能区分「另一进程正在
    解压」与「上次崩溃留下的目录」。写在 staging 内会留下「目录已建、锁还没写」
    的窗口，那段窗口里的目录会被误判成无主。
    """
    return layout.staging_dir.with_name(
        f"{layout.staging_dir.name}{STAGING_CLAIM_SUFFIX}"
    )


def _load_windows_kernel32():
    """加载 kernel32 并记录四个 Win32 API 的原型；平台不支持回 None。"""
    try:
        import ctypes
        from ctypes import wintypes
    except (ImportError, AttributeError):
        return None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    prototypes = (
        (
            "OpenProcess",
            (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD),
            wintypes.HANDLE,
        ),
        (
            "GetExitCodeProcess",
            (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)),
            wintypes.BOOL,
        ),
        ("CloseHandle", (wintypes.HANDLE,), wintypes.BOOL),
    )
    for name, argtypes, restype in prototypes:
        api = getattr(kernel32, name)
        api.argtypes = list(argtypes)
        api.restype = restype
    return ctypes, wintypes, kernel32


def _windows_pid_alive(pid: int) -> bool | None:
    """Windows：OpenProcess + GetExitCodeProcess；返回 None 表示无法判定。"""
    loaded = _load_windows_kernel32()
    if loaded is None:
        return None
    ctypes, wintypes, kernel32 = loaded

    try:
        handle = kernel32.OpenProcess(
            _WINDOWS_PROCESS_QUERY_LIMITED_INFORMATION, False, pid
        )
        if not handle:
            error_code = ctypes.get_last_error()
            if error_code == _WINDOWS_ERROR_INVALID_PARAMETER:
                return False
            if error_code == _WINDOWS_ERROR_ACCESS_DENIED:
                # 进程存在但当前权限打不开：按存活处理，绝不隔离别人的东西。
                return True
            logger.warning(
                "Windows 进程存活探测失败：pid=%s，GetLastError=%s",
                pid,
                error_code,
            )
            return None

        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                logger.warning(
                    "Windows GetExitCodeProcess 失败：pid=%s，GetLastError=%s",
                    pid,
                    ctypes.get_last_error(),
                )
                return None
            return exit_code.value == _WINDOWS_STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    except (OSError, AttributeError) as exc:
        logger.warning("Windows 进程存活探测异常：pid=%s：%s", pid, exc)
        return None


def _posix_pid_alive(pid: int) -> bool | None:
    """POSIX：`kill(pid, 0)` 只探活不发信号；权限不足说明进程存在。"""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        if exc.errno == errno.EPERM:
            return True
        logger.warning("POSIX 进程存活探测失败：pid=%s：%s", pid, exc)
        return None
    return True


def pid_is_alive(pid: object, *, platform: str | None = None) -> bool | None:
    """进程存活探测：True/False 为确定结论，None 为「无法判定」。

    `platform` 只给测试模拟用；生产一律用本机实际平台——布局参数里的
    `platform="win32"` 是**包格式**语义，不代表当前主机是 Windows。
    """
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    actual_platform = platform if platform is not None else sys.platform
    if actual_platform == "win32":
        return _windows_pid_alive(pid)
    if os.name == "posix":
        return _posix_pid_alive(pid)
    return None


def classify_install_claim(
    claim_path: str | Path, *, platform: str | None = None
) -> InstallClaimState:
    """读锁文件并判定持有者状态；任何读不懂的形状都归 UNKNOWN（保守）。"""
    path = Path(claim_path)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return InstallClaimState.ABSENT
    except OSError as exc:
        logger.warning("读安装锁失败（按无法判定处理）：%s：%s", path, exc)
        return InstallClaimState.UNKNOWN

    try:
        payload = json.loads(raw)
    except ValueError as exc:
        logger.warning("安装锁不是合法 JSON（按无法判定处理）：%s：%s", path, exc)
        return InstallClaimState.UNKNOWN
    if not isinstance(payload, dict):
        return InstallClaimState.UNKNOWN

    host = payload.get("host")
    # 缺 host 的旧格式/最小夹具按同机处理；显式写了另一台机器则无法判定。
    # 锁文件是自家格式，按纯 Python 行边空白归一（不是 JS trim 的对应物）。
    if isinstance(host, str):
        normalized_host = host.strip(PYTHON_EDGE_WHITESPACE)
        if normalized_host and normalized_host != socket.gethostname():
            logger.warning(
                "安装锁来自另一台主机（%s），无法判定持有者：%s", host, path
            )
            return InstallClaimState.UNKNOWN

    pid = payload.get("pid")
    # 读不懂的 pid 必须归 UNKNOWN：若落进 DEAD 会被当成残留而隔离，
    # 破坏「无法判定 ⇒ 保守回 in-progress」的边界。
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        logger.warning("安装锁的 pid 非法（按无法判定处理）：%s：%r", path, pid)
        return InstallClaimState.UNKNOWN

    alive = pid_is_alive(pid, platform=platform)
    if alive is None:
        return InstallClaimState.UNKNOWN
    return InstallClaimState.ALIVE if alive else InstallClaimState.DEAD


def _isolation_candidate(parent: Path, prefix: str) -> Path:
    """隔离目标名：`<prefix><YYYYmmdd-HHMMSS>`；重名追加 `-2`、`-3`…"""
    stamp = time.strftime(ISOLATION_TIMESTAMP_FORMAT, time.localtime())
    candidate = parent / f"{prefix}{stamp}"
    counter = 2
    while candidate.exists() or candidate.with_name(
        f"{candidate.name}{STAGING_CLAIM_SUFFIX}"
    ).exists():
        candidate = parent / f"{prefix}{stamp}-{counter}"
        counter += 1
    return candidate


def _isolate_directory(path: Path, *, prefix: str, what: str) -> Path:
    """把陈旧/无主目录改名保留（绝不删除），返回隔离后的路径。"""
    target = _isolation_candidate(path.parent, prefix)
    try:
        os.replace(path, target)
    except OSError as exc:
        raise InstallError(
            "isolation-failed", f"隔离{what}失败：{path}：{exc}"
        ) from exc
    logger.warning(
        "发现可判定为陈旧/无主的%s，已隔离（保留证据，未删除）：%s -> %s",
        what,
        path,
        target,
    )
    return target


def _move_claim_to_isolation(claim: Path, isolated: Path | None) -> None:
    """旧锁随残留一起改名；隔离失败就报错，不静默丢证据。"""
    if not claim.exists():
        return
    if isolated is not None:
        base = isolated
    else:
        base = _isolation_candidate(claim.parent, STALE_STAGING_PREFIX)
    target = base.with_name(f"{base.name}{STAGING_CLAIM_SUFFIX}")
    try:
        os.replace(claim, target)
    except OSError as exc:
        raise InstallError(
            "isolation-failed", f"隔离安装锁失败：{claim}：{exc}"
        ) from exc
    logger.warning("陈旧安装锁已随残留一起隔离：%s -> %s", claim, target)


def _create_claim(claim: Path) -> Path:
    """`O_CREAT|O_EXCL` 抢占锁文件；已存在时抛 FileExistsError 交给调用方重判。"""
    payload = {
        "schemaVersion": STAGING_CLAIM_SCHEMA_VERSION,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "createdAt": time.time(),
    }
    try:
        descriptor = os.open(
            claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
        )
    except FileExistsError:
        raise
    except OSError as exc:
        raise InstallError("claim-write-failed", f"写安装锁失败：{claim}：{exc}") from exc

    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
    except OSError as exc:
        _remove_file(claim)
        raise InstallError(
            "claim-write-failed", f"写安装锁失败：{claim}：{exc}"
        ) from exc
    return claim


def _claim_staging(layout: InstallLayout) -> Path:
    """抢占 staging 所有权；陈旧则改名隔离，存活/无法判定则拒绝。

    Why 需要这层：只按「staging 存在就拒绝」判，硬杀留下的目录会永久挡板
    （P-221 现场）。锁文件把「崩溃残留」与「另一进程正在写」分开：
    只有 pid 确定已死才隔离；读不懂/探测失败一律回 in-progress。
    """
    claim = staging_claim_path(layout)
    claim_key = str(claim.resolve())
    with _CLAIM_LOCK:
        if claim_key in _ACTIVE_CLAIMS:
            return claim

        claim.parent.mkdir(parents=True, exist_ok=True)
        for _attempt in range(2):
            state = classify_install_claim(claim)
            if state is InstallClaimState.DEAD:
                isolated: Path | None = None
                if layout.staging_dir.exists():
                    isolated = _isolate_directory(
                        layout.staging_dir,
                        prefix=STALE_STAGING_PREFIX,
                        what="解压中转目录",
                    )
                _move_claim_to_isolation(claim, isolated)
            elif state is InstallClaimState.ABSENT:
                if layout.staging_dir.exists():
                    _isolate_directory(
                        layout.staging_dir,
                        prefix=STALE_STAGING_PREFIX,
                        what="无锁解压中转目录（历史版本残留）",
                    )
            elif state is InstallClaimState.ALIVE:
                raise InstallError(
                    "staging-exists",
                    "另一个进程正在使用解压中转目录；请等它结束后重试"
                    f"（锁：{claim}）",
                )
            else:
                raise InstallError(
                    "staging-exists",
                    "无法判定解压中转目录的持有者是否存活；为避免误伤，暂不继续"
                    f"（锁：{claim}）",
                )

            try:
                _create_claim(claim)
            except FileExistsError:
                # 与另一进程赛跑：回到循环重新判定一次。
                continue
            _ACTIVE_CLAIMS.add(claim_key)
            return claim

        raise InstallError(
            "staging-exists",
            f"staging 锁在抢占时被其他进程拿走；稍后重试（锁：{claim}）",
        )


def _release_claim(layout: InstallLayout) -> None:
    """释放本进程持有的锁；只删锁文件，不碰 staging/版本目录。"""
    claim = staging_claim_path(layout)
    with _CLAIM_LOCK:
        _ACTIVE_CLAIMS.discard(str(claim.resolve()))
    try:
        claim.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("释放安装锁失败（不影响已完成安装）：%s：%s", claim, exc)


def _reconcile_target(layout: InstallLayout) -> None:
    """目标版本目录已存在但未 ready：按所有权/完整性决定隔离还是拒绝。

    - 锁判 DEAD（本安装提交后崩溃）⇒ 隔离版本目录与旧锁后重装；
    - 无锁但目录里有 `ComfyUI/main.py`（历史版本崩溃窗口）⇒ 隔离后重装；
    - 锁 ALIVE/UNKNOWN 或目录完全不像本安装 ⇒ `target-exists`，不覆盖。
    `target-exists` 由 manager 映射为 retryable——它不是永久死路。
    """
    version_dir = layout.version_dir
    if not version_dir.exists():
        return

    claim = staging_claim_path(layout)
    state = classify_install_claim(claim)
    looks_like_bundle = (
        version_dir / COMFYUI_DIRNAME / COMFYUI_ENTRY_FILENAME
    ).is_file()

    if state is InstallClaimState.DEAD:
        isolated = _isolate_directory(
            version_dir,
            prefix=STALE_VERSION_PREFIX,
            what="未完成的目标版本目录",
        )
        _move_claim_to_isolation(claim, isolated)
        return
    if state is InstallClaimState.ABSENT and looks_like_bundle:
        _isolate_directory(
            version_dir,
            prefix=STALE_VERSION_PREFIX,
            what="历史遗留的目标版本目录",
        )
        return
    if state is InstallClaimState.ALIVE:
        raise InstallError(
            "target-exists",
            f"目标版本目录的安装仍未结束（锁持有者存活）：{version_dir}",
        )
    if state is InstallClaimState.UNKNOWN:
        raise InstallError(
            "target-exists",
            f"无法判定目标版本目录的安装是否仍在进行：{version_dir}",
        )
    raise InstallError(
        "target-exists",
        f"目标安装目录已存在且不是本安装创建，拒绝覆盖：{version_dir}",
    )


def assert_bundle_tree(root: str | Path) -> None:
    """包结构硬要求：根下必须有 `ComfyUI/` 目录。"""
    comfyui_dir = Path(root) / COMFYUI_DIRNAME
    if comfyui_dir.is_dir():
        return
    raise InstallError("missing-comfyui-dir", "包结构异常：缺少 ComfyUI/ 目录")


def _read_current_pointer_payload(path: Path) -> dict[str, object] | None:
    """读 `current.json`；缺失/损坏/不是对象一律 None（判据只看「能否解析」）。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("读版本指针失败，按未装好处理：%s：%s", path, exc)
        return None
    return payload if isinstance(payload, dict) else None


def _pointer_points_at(layout: InstallLayout) -> bool:
    """指针存在、可解析，且 `directory` 指向本版本目录。"""
    payload = _read_current_pointer_payload(layout.current_pointer)
    if payload is None:
        return False
    return payload.get("directory") == layout.bundle_id


def _pointer_matches_bundle(layout: InstallLayout, bundle: Bundle) -> bool:
    """指针不仅指向本版本目录，四元身份也与本次 bundle 一致。"""
    payload = _read_current_pointer_payload(layout.current_pointer)
    if payload is None:
        return False
    return (
        payload.get("directory") == layout.bundle_id
        and payload.get("version") == bundle.version
        and payload.get("target") == bundle.target
        and payload.get("buildId") == bundle.build_id
    )


def _ready_install_in_place(layout: InstallLayout) -> bool:
    """版本目录 + `.ready` + 托管入口都在：包已解完，只差指针。"""
    return (
        layout.version_dir.is_dir()
        and layout.ready_marker.is_file()
        and version_dir_entry(layout).is_file()
    )


def is_installed(layout: InstallLayout) -> bool:
    """安装完整判据：版本目录 + `.ready` + `current.json` 指向本目录。

    Why 不再只看 `.ready`（P-259）：`.ready` 本身只在指针写成功后才落，但指针
    之后仍可能缺失（崩溃窗口、人工清理、历史版本覆盖）。只看 `.ready` 会把
    「目录与标记都在、指针没了」判成已装好——`install_bundle` 幂等分支直接
    返回「成功」，管理器却按指针判 not-installed，状态永远补不上。
    与 `manager._is_installed` 同判：指针必须存在且指向这套版本目录。
    """
    return (
        layout.version_dir.is_dir()
        and layout.ready_marker.is_file()
        and _pointer_points_at(layout)
    )


def commit_install(layout: InstallLayout, *, write_ready: bool = True) -> Path:
    """把 staging 原子改名为版本目录；默认同时写 `.ready`。

    `write_ready=False` 留给总编排：它必须先在指针写成功之后才落 `.ready`。
    """
    staging = layout.staging_dir
    _require_staging_directory(staging)
    assert_bundle_tree(staging)
    _require_absent_version_directory(layout.version_dir)
    _rename_staging_directory(staging, layout.version_dir)
    if write_ready:
        _write_ready_marker(layout)
    return layout.version_dir


def _require_staging_directory(staging: Path) -> None:
    if not staging.is_dir():
        raise InstallError("staging-missing", f"解压中转目录不存在：{staging}")


def _require_absent_version_directory(version_dir: Path) -> None:
    if version_dir.exists():
        raise InstallError(
            "target-exists", f"目标安装目录已存在，拒绝覆盖：{version_dir}"
        )


def _rename_staging_directory(staging: Path, version_dir: Path) -> None:
    try:
        os.replace(staging, version_dir)
    except OSError as exc:
        raise InstallError("rename-failed", f"原子改名失败：{exc}") from exc


def _write_ready_marker(layout: InstallLayout) -> Path:
    """写 `.ready`（内容 = 时间戳）。"""
    marker = layout.ready_marker
    try:
        _stamp_ready_marker(marker)
    except OSError as exc:
        raise InstallError("ready-marker-failed", f"写就绪标记失败：{exc}") from exc
    return marker


def _stamp_ready_marker(marker: Path) -> None:
    marker.write_text(str(time.time()), encoding="utf-8")


def write_current_pointer(layout: InstallLayout, bundle: Bundle) -> Path:
    """写 `backend/current.json`：启动脚本只认这个指针。"""
    payload = _current_pointer_payload(bundle)
    path = layout.current_pointer
    _write_current_pointer_payload(path, payload)
    return path


def _current_pointer_payload(bundle: Bundle) -> dict[str, object]:
    return {
        "version": bundle.version,
        "target": bundle.target,
        "buildId": bundle.build_id,
        "directory": bundle_directory(bundle.version, bundle.build_id, bundle.target),
        "launchArgs": list(bundle.launch_args),
    }


def _write_current_pointer_payload(
    path: Path, payload: Mapping[str, object]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise InstallError("current-pointer-failed", f"写版本指针失败：{exc}") from exc


# ---------- 安装状态（进度/诊断，不替代 .ready 与 current.json） ----------

def write_install_state(
    layout: InstallLayout,
    bundle: Bundle,
    phase: str,
    *,
    code: str = "",
    message: str = "",
    now: float | None = None,
) -> Path:
    """原子写 `backend/install-state.json`。

    Why 临时名 + `os.replace`：状态文件会被 UI 轮询读取；直接覆写可能让读取方
    看到半截 JSON。先写同目录临时文件再原子替换，读者要么看到历史版本、要么新版本。

    `code`/`message` 只在失败时有意义；成功/推进阶段留空。`archiveSha256` 记的是
    清单承诺值——`verify_file` 通过后它与实际文件相等（留证）。
    """
    if phase not in INSTALL_PHASES:
        raise InstallError("invalid-phase", f"未知安装阶段：{phase!r}")

    payload = {
        "version": bundle.version,
        "buildId": bundle.build_id,
        "target": bundle.target,
        "phase": phase,
        "code": code,
        "message": message,
        "updatedAt": float(now if now is not None else time.time()),
        "archiveSha256": bundle.sha256,
    }
    path = layout.install_state
    temporary = _unique_temporary_path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError as cleanup_exc:
            logger.warning("清理状态临时文件失败：%s：%s", temporary, cleanup_exc)
        raise InstallError("state-write-failed", f"写安装状态失败：{exc}") from exc
    return path


# ---------- 安全解压 ----------

def _member_destination(staging: Path, relative: str) -> Path:
    """把包内相对路径落到 staging，并二次确认没有逃出根（纵深防御）。"""
    destination = staging.joinpath(*relative.split("/"))
    root = staging.resolve()
    resolved = destination.resolve()
    if resolved != root and root not in resolved.parents:
        raise InstallError(
            "archive-unsafe-path", f"包内路径越出安装目录：{relative}"
        )
    return destination


def _validate_member_name(raw_name: str, *, platform: str) -> str:
    """校验包内成员名，返回规范化的相对路径（空串表示跳过该成员）。

    拒绝面：绝对路径、盘符、UNC、`..` 段；Windows 上额外拒绝
    冒号（NTFS 备用数据流）——`ComfyUI/x.txt:evil` 会写到主文件之外。
    """
    normalized = raw_name.replace("\\", "/")
    if normalized.startswith("/"):
        raise InstallError("archive-unsafe-path", f"包内路径是绝对路径：{raw_name}")
    if _DRIVE_PREFIX.match(normalized):
        raise InstallError("archive-unsafe-path", f"包内路径带盘符：{raw_name}")

    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise InstallError("archive-unsafe-path", f"包内路径含上跳段：{raw_name}")
    if platform == "win32" and any(":" in part for part in parts):
        raise InstallError(
            "archive-unsafe-path", f"包内路径含 Windows 备用数据流写法：{raw_name}"
        )
    return "/".join(parts)


def _extract_zip(archive_path: Path, staging: Path, *, platform: str) -> None:
    with zipfile.ZipFile(archive_path) as archive:
        for info in archive.infolist():
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise InstallError(
                    "archive-unsafe-link", f"包内不允许符号链接：{info.filename}"
                )
            relative = _validate_member_name(info.filename, platform=platform)
            if relative == "":
                continue
            destination = _member_destination(staging, relative)
            if info.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("wb") as sink:
                shutil.copyfileobj(source, sink)


def _extract_tar(archive_path: Path, staging: Path, *, platform: str) -> None:
    with tarfile.open(archive_path, "r:*") as archive:
        for member in archive.getmembers():
            # 链接一律拒绝：符号链接可指向 staging 外，硬链接可引用包外 inode。
            if member.issym() or member.islnk():
                raise InstallError(
                    "archive-unsafe-link", f"包内不允许链接：{member.name}"
                )
            relative = _validate_member_name(member.name, platform=platform)
            if relative == "":
                continue
            destination = _member_destination(staging, relative)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise InstallError(
                    "archive-unsafe-member",
                    f"包内成员类型不受支持：{member.name}",
                )
            destination.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise InstallError(
                    "extract-failed", f"读不出包内成员：{member.name}"
                )
            with source, destination.open("wb") as sink:
                shutil.copyfileobj(source, sink)


def _flatten_bundle_root(staging: Path) -> None:
    """顶层若有 `comfyui-backend/`，把它的内容上提一层（留证）。"""
    inner = staging / BUNDLE_FLATTEN_DIRNAME
    if not inner.is_dir():
        return
    for child in list(inner.iterdir()):
        destination = staging / child.name
        if destination.exists():
            raise InstallError(
                "bundle-layout-conflict",
                f"展平包内顶层目录时重名：{child.name}",
            )
        os.replace(child, destination)
    inner.rmdir()


def _remove_tree(path: Path) -> None:
    """best-effort 清理；失败只记日志，不掩盖原始错误。"""
    if not path.exists():
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        logger.warning("清理目录失败（best-effort）：%s：%s", path, exc)


def extract_bundle(
    archive_path: str | Path,
    layout: InstallLayout,
    bundle: Bundle,
    *,
    platform: str = sys.platform,
) -> Path:
    """校验后把包安全解压到 `backend/<id>.tmp`，返回 staging 路径。

    Why 先校验再 mkdir：3 GB 包解到一半才发现 sha 不对，既浪费 I/O 也会留下
    一个看似可用的半成品；`verify_file` 通过前一个字节都不落 staging。

    Why 用锁文件而不是「staging 存在就拒绝」：只有锁能区分「上次崩溃残留」
    与「另一进程正在写」（既有行为 `.install.lock` 语义）。确定已死的残留
    改名隔离（保留证据）后继续；存活/无法判定则报 `staging-exists`，不误删。

    所有权约定：本函数成功返回时**仍持有** staging 锁，调用方必须走
    `install_bundle`（它负责提交后/失败后释放）；直接调用者自行 `_release_claim`，
    否则锁会留到下次进程启动才被判定为死锁并隔离。
    """
    staging = layout.staging_dir
    # 先抢锁再读 3GB 安装包：陈旧锁在这里就被隔离，重试不再白做整包 sha256。
    # 抢锁失败说明 staging 可能属于另一进程：下面所有清理都必须跳过。
    _claim_staging(layout)
    claim_owned = True

    try:
        archive = Path(archive_path)
        try:
            verify_file(archive, bundle.sha256, bundle.size_bytes)
        except DownloadError as exc:
            raise InstallError(
                "archive-verify-failed", f"包校验失败（{exc.code}）：{exc.message}"
            ) from exc
        except OSError as exc:
            raise InstallError("archive-verify-failed", f"包校验失败：{exc}") from exc

        write_install_state(layout, bundle, INSTALL_PHASE_EXTRACTING)

        staging.mkdir(parents=True)
        if zipfile.is_zipfile(archive):
            _extract_zip(archive, staging, platform=platform)
        elif tarfile.is_tarfile(archive):
            _extract_tar(archive, staging, platform=platform)
        else:
            raise InstallError(
                "unsupported-archive", f"不认识的包格式：{archive.name}"
            )
        _flatten_bundle_root(staging)
        assert_bundle_tree(staging)
    except InstallError:
        if claim_owned:
            _remove_tree(staging)
            _release_claim(layout)
        raise
    except (OSError, RuntimeError, tarfile.TarError, zipfile.BadZipFile) as exc:
        if claim_owned:
            _remove_tree(staging)
            _release_claim(layout)
        raise InstallError("extract-failed", f"解压失败：{exc}") from exc
    return staging


# ---------- venv 与依赖安装 ----------

def _default_run_command(argv: Sequence[str], cwd: Path) -> int:
    """默认执行器：跑真命令；超时/退出码交给调用方判。"""
    completed = subprocess.run(
        [str(part) for part in argv],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=PIP_INSTALL_TIMEOUT_SEC,
        check=False,
    )
    if completed.returncode != 0:
        logger.warning(
            "命令退出码 %s：%s（stderr 末尾：%s）",
            completed.returncode,
            " ".join(str(part) for part in argv),
            (completed.stderr or "")[-_STDERR_TAIL_CHARS:],
        )
    return completed.returncode


def _run_command_checked(
    runner: CommandRunner,
    argv: Sequence[str],
    cwd: Path,
    *,
    code: str,
    what: str,
) -> None:
    try:
        returncode = runner(argv, cwd)
    except (OSError, subprocess.SubprocessError) as exc:
        raise InstallError(code, f"{what}执行失败：{exc}") from exc
    # bool 是 int 的子类：`True` 不能当退出码 0 的替身。
    if isinstance(returncode, bool) or not isinstance(returncode, int):
        raise InstallError(code, f"{what}返回码非法：{returncode!r}")
    if returncode != 0:
        raise InstallError(code, f"{what}退出码 {returncode}")


def _requirements_files(staging: Path, bundle: Bundle) -> list[Path]:
    """按 target 选包内 requirements（留证）。

    - XPU：`requirements-xpu.txt`，**无条件使用**（既有行为不做存在性检查）；
    - DirectML：`requirements-directml.txt` **存在才**优先，否则回落通用清单；
    - 其他：`requirements.txt`；
    - `manager_requirements.txt` 存在才追加。
    """
    comfyui_dir = staging / COMFYUI_DIRNAME
    if bundle.target == XPU_TARGET:
        primary = comfyui_dir / XPU_REQUIREMENTS_FILENAME
    elif bundle.target == DIRECTML_TARGET:
        directml = comfyui_dir / DIRECTML_REQUIREMENTS_FILENAME
        primary = directml if directml.is_file() else comfyui_dir / REQUIREMENTS_FILENAME
    else:
        primary = comfyui_dir / REQUIREMENTS_FILENAME

    if not primary.is_file():
        raise InstallError(
            "requirements-missing", f"包内缺少依赖清单：{primary}"
        )
    selected = [primary]
    manager = comfyui_dir / MANAGER_REQUIREMENTS_FILENAME
    if manager.is_file():
        selected.append(manager)
    return selected


def _bundled_git_backend_packages(wheels_dir: Path) -> list[str]:
    """随包带了 git 后端轮子时，返回要补装进 venv 的包名（当前只有 pygit2）。

    Why 不看 requirements：ComfyUI 的 `manager_requirements.txt` 只声明
    `comfyui_manager`，其元数据依赖 GitPython/PyGithub；pygit2 只是 dev
    extra。但干净机没有 git.exe，GitPython 导入即 `Bad git executable`，
    `git_compat` 只能回退 pygit2。候选 tar 已把 pygit2 轮子放进 `wheels/`，
    installer 不补装的话，这枚轮子永远进不了 venv（P-249 根因的那一环）。
    Why 按轮子存在与否决定：老包没有这枚轮子时保持原依赖面——不凭空多装，
    也不让离线 pip 因找不到包而把整次安装拖失败。
    """
    if not any(wheels_dir.glob(BUNDLED_GIT_BACKEND_WHEEL_GLOB)):
        return []
    return [BUNDLED_GIT_BACKEND_PACKAGE]


def _install_wheel_overrides(
    bundle: Bundle,
    staging: Path,
    download_impl: WheelDownloadImpl,
) -> None:
    """解压后补下载版本化轮子；仍走同一套字节＋SHA 校验，不在线猜版本。"""
    if not bundle.wheel_overrides:
        return
    wheels_dir = staging / WHEELS_DIRNAME
    for override in bundle.wheel_overrides:
        download_impl(override, wheels_dir)


def create_venv(
    layout: InstallLayout,
    bundle: Bundle,
    *,
    python_exe: str | Path,
    run_command: CommandRunner | None = None,
    platform: str = sys.platform,
    acceleration_check_impl: Callable[..., AccelerationStatus] | None = None,
    acceleration_status_callback: Callable[[AccelerationStatus], None] | None = None,
) -> Path:
    """建 venv 并用 venv 解释器离线装依赖，返回 venv 目录。

    Why 依赖对 **staging** 装而不是 version_dir：提交前版本目录还不存在；
    `--no-index --find-links <staging>/wheels` 是既有行为的离线语义
，提交改名后路径自然变成 `backend/<id>/wheels`。

    Why 失败即删 venv：半成品 venv 会让下一次 `is_installed` 之外的检查
    误以为环境可用；既有行为没有这层清理，本仓按任务书补上。
    """
    staging = layout.staging_dir
    if not staging.is_dir():
        raise InstallError(
            "staging-missing", f"解压中转目录不存在：{staging}"
        )
    requirements_files = _requirements_files(staging, bundle)
    wheels_dir = staging / WHEELS_DIRNAME
    if not wheels_dir.is_dir():
        raise InstallError(
            "wheels-missing", f"包内缺少离线依赖目录：{wheels_dir}"
        )

    write_install_state(layout, bundle, INSTALL_PHASE_CREATING_VENV)
    runner = run_command or _default_run_command
    interpreter = venv_python(layout.venv_dir, platform=platform)

    try:
        try:
            layout.venv_dir.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise InstallError(
                "venv-create-failed", f"建 venv 父目录失败：{exc}"
            ) from exc
        _run_command_checked(
            runner,
            [str(python_exe), *_VENV_MODULE_ARGS, str(layout.venv_dir)],
            layout.venv_dir.parent,
            code="venv-create-failed",
            what="创建 venv",
        )
        # 命令返回 0 不等于真有解释器（注入的 runner 可能说空话）；先验再装依赖。
        if not interpreter.is_file():
            raise InstallError(
                "venv-python-missing", f"venv 创建后找不到解释器：{interpreter}"
            )

        write_install_state(layout, bundle, INSTALL_PHASE_INSTALLING)
        pip_argv = [
            str(interpreter),
            *_PIP_INSTALL_MODULE_ARGS,
            _PIP_NO_INDEX_FLAG,
            _PIP_FIND_LINKS_FLAG,
            str(wheels_dir),
        ]
        for requirements in requirements_files:
            pip_argv.extend([_PIP_REQUIREMENTS_FLAG, str(requirements)])
        # B2：随包带加速闭包清单时，必须与主 requirements 同一次离线解析；
        # 清单不存在时保持老包依赖面（不凭空多装）。
        acceleration_requirements = bundled_acceleration_requirements(wheels_dir)
        if acceleration_requirements is not None:
            pip_argv.extend(
                [_PIP_REQUIREMENTS_FLAG, str(acceleration_requirements)]
            )
        # 覆盖件必须显式进 pip：torchaudio 不一定在 ComfyUI requirements 里；
        # 同时给同名 cu126/cu130 两件时，PEP 440 会选择更高的本地版本。
        pip_argv.extend(override.package for override in bundle.wheel_overrides)
        # 随包 git 后端轮子（pygit2）不在任何 -r 清单里，必须显式补进同一发离线 pip。
        bundled_git_packages = _bundled_git_backend_packages(wheels_dir)
        if bundled_git_packages:
            logger.info(
                "随包 git 后端轮子一并装入 venv：%s",
                ", ".join(bundled_git_packages),
            )
        pip_argv.extend(bundled_git_packages)
        _run_command_checked(
            runner,
            pip_argv,
            staging,
            code="pip-install-failed",
            what="pip 安装依赖",
        )
        if acceleration_requirements is not None:
            checker = acceleration_check_impl or run_self_check
            try:
                status = checker(interpreter, cwd=staging)
            except Exception as exc:  # noqa: BLE001 - 自检失败统一落稳定码
                raise InstallError(
                    "acceleration-selfcheck-failed",
                    f"加速件自检失败：{exc}",
                ) from exc
            # ★ 能力布尔 false 不是安装失败：Sage 是 opt-in、Triton 默认关、
            # 普通编辑不依赖 BSA；无 GPU/未装加速件的机器必须仍能装好 ComfyUI。
            # 状态文件由 install_bundle 在 commit/ready 成功后落盘，避免失败安装
            # 覆盖旧运行时的状态（P2）。
            if not (status.bsa and status.sage and status.triton):
                logger.warning(
                    "加速件能力未全过，安装继续（超分将由前置码拦截）："
                    "bsa=%s sage=%s triton=%s（%s）",
                    status.bsa,
                    status.sage,
                    status.triton,
                    status.detail,
                )
            if acceleration_status_callback is not None:
                acceleration_status_callback(status)
    except InstallError:
        _remove_tree(layout.venv_dir)
        raise
    return layout.venv_dir


# ---------- 总编排 ----------

# 这两类错误说明目录不归本次安装所有：清理会误伤别人的 staging / 正在跑的版本。
_FOREIGN_DIRECTORY_CODES: Final = frozenset({"target-exists", "staging-exists"})


def _as_install_error(exc: Exception) -> InstallError:
    if isinstance(exc, InstallError):
        return exc
    logger.error("安装流程非预期失败", exc_info=exc)
    return InstallError("install-failed", f"安装失败：{exc}")


def _write_failed_state_best_effort(
    layout: InstallLayout, bundle: Bundle, error: InstallError
) -> None:
    """失败状态是诊断信息：写不进去只记日志，不能掩盖真正的安装错误。"""
    try:
        write_install_state(
            layout,
            bundle,
            INSTALL_PHASE_FAILED,
            code=error.code,
            message=error.message,
        )
    except Exception as state_exc:  # noqa: BLE001 - 诊断失败不得顶替原始错误
        logger.error(
            "写失败状态失败（保留原始安装错误）：%s", state_exc, exc_info=state_exc
        )


def _remove_file(path: Path) -> None:
    """best-effort 删单个文件；失败只记日志，不掩盖原始错误。"""
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("清理文件失败（best-effort）：%s：%s", path, exc)


def _snapshot_pointer(path: Path) -> tuple[bool, bytes | None]:
    """动 `current.json` 前留一份原内容，供失败回滚恢复（它可能指向历史版本）。

    返回 `(是否读到真相, 原字节)`。读失败时标记未知——回滚宁可保留新指针，
    也不误删用户原有的旧指针。
    """
    try:
        if not path.is_file():
            return True, None
        return True, path.read_bytes()
    except OSError as exc:
        logger.error(
            "读原指针失败，回滚时不改动 current.json：%s", exc, exc_info=exc
        )
        return False, None


def _restore_previous_pointer(
    layout: InstallLayout, previous_pointer: bytes | None
) -> None:
    """把 `current.json` 恢复成安装前的样子（之前没有就删掉）。

    仍走临时文件 + `os.replace`：UI/启动器可能随时读这个文件，不能让它们看到
    半截 JSON。恢复失败只记日志——它是收尾清理，不能顶替原始安装错误。
    """
    path = layout.current_pointer
    temporary = path.with_name(f"{path.name}.tmp")
    try:
        if previous_pointer is None:
            path.unlink(missing_ok=True)
            return
        temporary.write_bytes(previous_pointer)
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        logger.error(
            "回滚版本指针失败，current.json 可能仍指向已回滚的版本目录：%s",
            exc,
            exc_info=exc,
        )


def _cleanup_failed_install(
    layout: InstallLayout,
    error: InstallError,
    *,
    staging_preexisted: bool,
    venv_preexisted: bool,
    version_committed: bool,
    ready_written: bool,
    pointer_written: bool,
    previous_pointer_known: bool,
    previous_pointer: bytes | None,
) -> None:
    """清理本次安装产生的半成品；不碰本次之前就存在的目录。

    `version_committed and not ready_written` = 原子改名已发生但安装没收尾
    （指针或 `.ready` 写失败）：版本目录与 `.ready` 都是本次产生的，必须回滚，
    否则下次幂等分支只看 `.ready`，会跳过重装、留下无指针的假完装。
    反向地，`.ready` 已写成功时安装本身完整，后续只剩诊断状态可能失败——不回滚。
    """
    if error.code in _FOREIGN_DIRECTORY_CODES:
        return
    if version_committed and not ready_written:
        # 先删 `.ready` 再删目录：两者同为完成判据的一部分；单独留下标记会让
        # 下一次安装把半成品当就绪目录。
        _remove_file(layout.ready_marker)
        _remove_tree(layout.version_dir)
        if pointer_written:
            if previous_pointer_known:
                _restore_previous_pointer(layout, previous_pointer)
            else:
                logger.error(
                    "安装前读不到旧 current.json，回滚保留本次新指针（可见错误优于误删旧指针）"
                )
    if not staging_preexisted:
        _remove_tree(layout.staging_dir)
    # 版本目录已出现 = 原子改名已发生且未回滚；此时删 venv 会把已提交版本弄坏。
    if not venv_preexisted and not layout.version_dir.exists():
        _remove_tree(layout.venv_dir)


def install_bundle(
    bundle: Bundle,
    archive_path: str | Path,
    install_root: str | Path,
    *,
    python_exe: str | Path,
    run_command: CommandRunner | None = None,
    platform: str = sys.platform,
    home_dir: str | Path | None = None,
    wheel_download_impl: WheelDownloadImpl | None = None,
    acceleration_check_impl: Callable[..., AccelerationStatus] | None = None,
) -> Path:
    """装一个已下载并校验的 bundle：解压 → venv → 依赖 → 原子提交 → 指针 → `.ready`。

    已完整安装且指针身份匹配时直接返回；目录与 `.ready` 都在但指针缺失/身份不符时
    只补指针，不重解包；目标目录归属无法证明时拒绝覆盖。任何失败都按本次产生的
    半成品回滚，保证下一次能重装。
    """
    layout = plan_install(
        bundle, install_root, platform=platform, home_dir=home_dir
    )

    if is_installed(layout) and _pointer_matches_bundle(layout, bundle):
        return _finish_already_installed(layout, bundle)

    if _ready_install_in_place(layout):
        return _repair_current_pointer(layout, bundle)

    try:
        _prepare_install_target(layout)
    except InstallError as error:
        _write_failed_state_best_effort(layout, bundle, error)
        raise

    run = _InstallRunState.capture(layout)
    try:
        _run_install_steps(
            bundle,
            archive_path,
            layout,
            run,
            python_exe=python_exe,
            run_command=run_command,
            platform=platform,
            wheel_download_impl=wheel_download_impl,
            acceleration_check_impl=acceleration_check_impl,
        )
    except Exception as exc:  # noqa: BLE001 - 所有失败都要落 failed 状态
        error = _as_install_error(exc)
        _cleanup_failed_install(
            layout,
            error,
            staging_preexisted=run.staging_preexisted,
            venv_preexisted=run.venv_preexisted,
            version_committed=run.version_committed,
            ready_written=run.ready_written,
            pointer_written=run.pointer_written,
            previous_pointer_known=run.previous_pointer_known,
            previous_pointer=run.previous_pointer,
        )
        _write_failed_state_best_effort(layout, bundle, error)
        _release_claim(layout)
        if error is exc:
            raise
        raise error from exc
    return layout.version_dir


def _finish_already_installed(layout: InstallLayout, bundle: Bundle) -> Path:
    """完整安装的幂等出口：释放残留锁，只刷新诊断状态。"""
    _release_claim(layout)
    write_install_state(layout, bundle, INSTALL_PHASE_READY)
    return layout.version_dir


def _repair_current_pointer(layout: InstallLayout, bundle: Bundle) -> Path:
    """版本目录与 `.ready` 已就绪但指针缺失/身份不符：补指针，不重解包。"""
    logger.warning(
        "检测到半残安装：版本目录已就绪但 current.json 缺失或不指向本版本，"
        "补写指针：%s",
        layout.version_dir,
    )
    try:
        write_current_pointer(layout, bundle)
        write_install_state(layout, bundle, INSTALL_PHASE_READY)
    except Exception as exc:  # noqa: BLE001 - 修复失败也要落 failed 状态
        error = _as_install_error(exc)
        _write_failed_state_best_effort(layout, bundle, error)
        _release_claim(layout)
        if error is exc:
            raise
        raise error from exc
    _release_claim(layout)
    return layout.version_dir


def _prepare_install_target(layout: InstallLayout) -> None:
    _reconcile_target(layout)
    _claim_staging(layout)


@dataclass
class _InstallRunState:
    """本次安装的可回滚状态：目录是否预存在、已提交/已落盘到哪一步、旧指针快照。"""

    staging_preexisted: bool
    venv_preexisted: bool
    acceleration: list[AccelerationStatus]
    version_committed: bool = False
    ready_written: bool = False
    pointer_written: bool = False
    previous_pointer_known: bool = True
    previous_pointer: bytes | None = None

    @classmethod
    def capture(cls, layout: InstallLayout) -> _InstallRunState:
        return cls(
            staging_preexisted=layout.staging_dir.exists(),
            venv_preexisted=layout.venv_dir.exists(),
            acceleration=[],
        )


def _run_install_steps(
    bundle: Bundle,
    archive_path: str | Path,
    layout: InstallLayout,
    run: _InstallRunState,
    *,
    python_exe: str | Path,
    run_command: CommandRunner | None,
    platform: str,
    wheel_download_impl: WheelDownloadImpl | None,
    acceleration_check_impl: Callable[..., AccelerationStatus] | None,
) -> None:
    """按固定次序执行安装步骤，并把收尾进度记进 `run`。"""
    write_install_state(layout, bundle, INSTALL_PHASE_VERIFYING)
    extract_bundle(archive_path, layout, bundle, platform=platform)
    downloader = wheel_download_impl or download_bundle
    _install_wheel_overrides(bundle, layout.staging_dir, downloader)
    create_venv(
        layout,
        bundle,
        python_exe=python_exe,
        run_command=run_command,
        platform=platform,
        acceleration_check_impl=acceleration_check_impl,
        acceleration_status_callback=run.acceleration.append,
    )
    run.previous_pointer_known, run.previous_pointer = _snapshot_pointer(
        layout.current_pointer
    )
    commit_install(layout, write_ready=False)
    run.version_committed = True
    write_current_pointer(layout, bundle)
    run.pointer_written = True
    _write_ready_marker(layout)
    run.ready_written = True
    if run.acceleration:
        write_acceleration_status(
            layout.install_root / BACKEND_SUBDIR, run.acceleration[-1]
        )
    write_install_state(layout, bundle, INSTALL_PHASE_READY)
    _release_claim(layout)


def version_dir_entry(layout: InstallLayout) -> Path:
    """托管入口：`<version_dir>/ComfyUI/main.py`（既有行为写死，、）。"""
    return layout.version_dir / COMFYUI_DIRNAME / COMFYUI_ENTRY_FILENAME


__all__ = [
    "InstallClaimState",
    "InstallError",
    "InstallLayout",
    "assert_bundle_tree",
    "bundle_directory",
    "classify_install_claim",
    "commit_install",
    "create_venv",
    "extract_bundle",
    "install_bundle",
    "is_installed",
    "pid_is_alive",
    "plan_install",
    "staging_claim_path",
    "venv_directory",
    "venv_python",
    "version_dir_entry",
    "write_current_pointer",
    "write_install_state",
]

"""托管 ComfyUI 运行时管家（最小纵切）。

## 这一件回答什么

「装、起、停、现在怎么样」四件事的**进程内状态机**：把已有的
`manifest` / `downloader` / `installer` / `launcher` 串成一条可被 HTTP 轮询的链。

## 公共面（测试线定；实现按这个形状对齐）

```python
RUNTIME_STATES
ComfyUiRuntimeManager(paths, *, install_impl, start_impl, stop_impl,
                      probe_impl, manifest_override)
manager.status() / install() / start() / stop() / wait(timeout) / shutdown()
```

- 三个动作返回 **operationId 字符串**（`op-…`）；幂等/已到位时返回稳定哨兵
  `already-installed` / `already-running` / `already-stopped` / `not-installed`。
- 同一时刻最多一个 operation；重复 install/start/stop 返回**同一个** operationId。
- `wait(timeout)` 阻塞到当前 operation 收尾（或超时），返回状态快照。
- `install_impl` / `start_impl` / `stop_impl` 都是**无参可调用**；缺省时走真链
  （下载→安装 / launcher→就绪 / launcher→停）。
- `manifest_override` 可传 `Bundle`（测试夹具）或清单路径；`None` 用
  `RuntimePaths.manifest_path`。

## 状态机

```
not-installed ──install──► installing ──成功──► installed ──start──► starting
                                                         ▲              │
                                                         │              ▼
                                                       stopping ◄── stop ── running
任意一步失败 ──► failed（`installed` 仍可能为 true）
```

- `installed`、`process.running`、`process.owned` 三个布尔**正交**。
- 安装成功后**不自动启动**：`install_impl` 是黑盒，自动 start 会让「只装不起」
  的注入夹具误伤；首启自动启动一次由前端在 `state=installed` 后显式 POST start。

## 安装进度口径（P-221 H1）

`operation.progress` 是**单调不减**的整体进度（同一 operation 内）：

- **下载中**：`.part` 字节 / 清单 `sizeBytes`，`phase=downloading`；每帧把观测值
  写回「最后已知值」；
- **下载完成**（downloader 已双校验并 `os.replace` 成终态）：抬到
  `INSTALL_PROGRESS_AFTER_DOWNLOAD`（0.4）并切 `phase=extracting`，不再停留在
  `downloading`；只读 `.part` 的话这一段之后永远读到 0.0，界面就是「卡 0%」；
- **失败**：保留最后已知值（不回填 0），`phase=failed`＋顶层 `error.code` 可见；
- **已完成**：1.0。

出网形状不变：`operation` 仍是 `{operationId, kind, bundle, phase, progress,
startedAt, finishedAt}` 七格，只有 `phase/progress` 的取值变准（前端按原字段解析）。

## 重启恢复

- 安装判据：`backend/current.json` 可读 **且** 指针指向的版本目录里有 `.ready`。
- 运行判据：上述成立时，对固定回环地址做**一次** `/system_stats` 探测。
  探测成功即采纳为 `running`，但 `owned=false`（网关重启后拿不到旧进程句柄，
  不假装能停它；PID 招聘是下一片）。`stop` 对 `owned=false` 回
  `already-stopped`，不声称停了别人的进程。
- **启动时的一次性采纳不是终局（P-256）**：每次 `status()` / `start()` 都对已有
  `_process` 复探（自有点看 `launcher.poll()`，收养点看 `/system_stats`）。
  自有进程退出即清态；**收养实例不单凭探针失败判死**——E68 第 11 节核过「外部
  curl 200、网关自身探针超时/404」是真实状态，因此再看端口：端口无监听才清
  进程态与**属于该实例的** `runtime-state.json`，端口仍开则保留 running、
  `health=unhealthy`，`start()` 仍幂等（不删 pid 落盘）。修复前 E68 现场：
  ComfyUI 已死仍报 `running/healthy`，`POST /start` 回 200 `accepted=false` 空转。

## 注入点（单测不真下载 3GB、不 spawn 真 ComfyUI）

`install_impl` / `start_impl` / `stop_impl` / `probe_impl` / `manifest_override`
是测试线钉住的五格；另留 `worker_runner` / `download_impl` / `launcher_factory`
/ `gpu_detector` / `clock` / `port_probe_impl` 供更细的注入。

## 时间口径

出网时间一律 **Unix 秒（float）**；`at` / `startedAt` / `finishedAt` /
`updatedAt` / `checkedAt` 同一口径。
"""

from __future__ import annotations

import json
import logging
import os
import platform as platform_module
import sys
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from .constants import (
    BACKEND_LOG_FILENAME_TEMPLATE,
    BACKEND_SUBDIR,
    COMFYUI_BASE_URL_ENV,
    CURRENT_POINTER_FILENAME,
    ERROR_OPERATION_IN_PROGRESS_CODE,
    HEALTH_HOST,
    INSTALL_PHASE_DOWNLOADING,
    INSTALL_PHASE_EXTRACTING,
    INSTALL_PROGRESS_AFTER_DOWNLOAD,
    INSTALL_STATE_FILENAME,
    LOGS_SUBDIR,
    MANAGED_BACKEND_LISTEN_HOST,
    MANAGED_BACKEND_PORT,
    PORT_PROBE_TIMEOUT_SEC,
    PYTHON_EDGE_WHITESPACE,
    READY_MARKER_FILENAME,
    RUNTIME_SCHEMA_VERSION,
    RUNTIME_STATE_FILENAME,
    STAGING_DIR_SUFFIX,
)
from .downloader import (
    DownloadError,
    DownloadResult,
    _unique_temporary_path,
    download_bundle,
)
from .custom_nodes import sync_flashvsr_custom_node
from .installer import (
    InstallError,
    InstallLayout,
    install_bundle,
    is_installed as install_layout_is_installed,
    plan_install,
    venv_directory,
)
from .launcher import (
    LaunchError,
    ManagedBackendLauncher,
    ProbeResult,
    port_occupied,
    probe_system_stats,
)
from .manifest import (
    Bundle,
    GpuInfo,
    ManifestError,
    detect_gpu,
    load_manifest,
    platform_key,
    resolve_bundle,
    select_target,
)
from .model_dirs import prepare_local_models_config
from .model_paths import (
    ModelPathsError,
    align_legacy_active_directory,
    resolve_active_directory,
)
from .runtime_paths import (
    DATA_DIR_MISSING_CODE,
    MANIFEST_MISSING_CODE,
    PYTHON_MISSING_CODE,
    RuntimePathError,
    RuntimePaths,
    resolve_runtime_paths,
)

logger = logging.getLogger(__name__)


def _gateway_log_path() -> Path | None:
    """网关文件日志的落点（`server.logging_setup` 当前持有的 handler）。

    Why 懒导入：`comfyui_backend` 要保持可独立验收；只有 status/错误需要
    「日志在哪」这一格时才碰 server 层，且导入失败只降级为 None。
    """
    try:
        from server.logging_setup import current_log_file
    except Exception:  # noqa: BLE001 —— 独立验收/裁剪打包时没有 server 包
        logger.debug("无法导入 server.logging_setup，日志路径不可见", exc_info=True)
        return None
    try:
        return current_log_file()
    except Exception:  # noqa: BLE001 —— 日志链状态异常不能拖垮状态口
        logger.warning("读取当前日志文件失败", exc_info=True)
        return None


# ---------- 状态 / operation 词表（出网契约） ----------

RUNTIME_STATE_NOT_INSTALLED: Final = "not-installed"
RUNTIME_STATE_INSTALLING: Final = "installing"
RUNTIME_STATE_INSTALLED: Final = "installed"
RUNTIME_STATE_STARTING: Final = "starting"
RUNTIME_STATE_RUNNING: Final = "running"
RUNTIME_STATE_STOPPING: Final = "stopping"
RUNTIME_STATE_FAILED: Final = "failed"

RUNTIME_STATES: Final = frozenset(
    {
        RUNTIME_STATE_NOT_INSTALLED,
        RUNTIME_STATE_INSTALLING,
        RUNTIME_STATE_INSTALLED,
        RUNTIME_STATE_STARTING,
        RUNTIME_STATE_RUNNING,
        RUNTIME_STATE_STOPPING,
        RUNTIME_STATE_FAILED,
    }
)

OPERATION_KIND_INSTALL: Final = "install"
OPERATION_KIND_START: Final = "start"
OPERATION_KIND_STOP: Final = "stop"

OPERATION_PHASE_INSTALLING: Final = "installing"
OPERATION_PHASE_STARTING: Final = "starting"
OPERATION_PHASE_STOPPING: Final = "stopping"
OPERATION_PHASE_READY: Final = "ready"
OPERATION_PHASE_FAILED: Final = "failed"

# 动作的幂等哨兵（不是 operationId；路由据此回 200 而不是 202）。
ACTION_ALREADY_INSTALLED: Final = "already-installed"
ACTION_ALREADY_RUNNING: Final = "already-running"
ACTION_ALREADY_STOPPED: Final = "already-stopped"
ACTION_NOT_INSTALLED: Final = "not-installed"

OPERATION_ID_PREFIX: Final = "op-"

HEALTH_UNKNOWN: Final = "unknown"
HEALTH_HEALTHY: Final = "healthy"
HEALTH_UNHEALTHY: Final = "unhealthy"

# 这些 code 大多是「等一下再试」：网络、冷启超时、进程没吐完。
# `staging-exists`/`target-exists` 也在此列（P-221 H2）：它们不再是永久挡板——
# 前者在持有进程结束后可重试，后者在隔离/外部清理后可重试。
_RETRYABLE_CODES: Final = frozenset(
    {
        "download-failed",
        "cooldown-active",
        "start-timeout",
        "spawn-failed",
        "stop-failed",
        "staging-exists",
        "target-exists",
        # 命名冲突/瞬时占用导致的一次隔离失败，重试会换新时间戳。
        "isolation-failed",
    }
)

# 启动前生成 local-models.yaml 失败（磁盘满/权限）。必须让本次启动显式失败，
# 不许降级成「没挂载」；不是「等一下再试」类错误，故不进 _RETRYABLE_CODES。
MODEL_PATHS_CONFIG_FAILED_CODE: Final = "model-paths-config-failed"

# 注入点签名（无参的是测试线钉住的公共面；其余是更细的可选注入）。
InstallImpl = Callable[[], object]
StartImpl = Callable[[], object]
StopImpl = Callable[[], object]
ProbeImpl = Callable[..., object]
# P-256：端口是否仍有监听（收养实例「探针失败但实例还在」的判别器）。
PortProbeImpl = Callable[[str, int], bool]
CommandRunner = Callable[[Sequence[str], Path], int]
DownloadImpl = Callable[..., DownloadResult]
LauncherFactory = Callable[[InstallLayout, Bundle], ManagedBackendLauncher]
GpuDetector = Callable[[], GpuInfo]


def is_operation_id(value: object) -> bool:
    """动作返回值是不是 operationId（否则是幂等哨兵）。"""
    return isinstance(value, str) and value.startswith(OPERATION_ID_PREFIX)


class RuntimeManagerError(Exception):
    """运行时操作被拒/失败；`code` 是稳定判据，`http_status` 只给路由做映射。"""

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        retryable: bool = False,
        http_status: int = 409,
        phase: str | None = None,
        log_path: str | None = None,
    ) -> None:
        self.code = code
        self.message = message or code
        self.retryable = retryable
        self.http_status = http_status
        self.phase = phase
        # 现场「四处找不到 backend.log」：错误体直接点名文件（加字段，不改旧键）。
        self.log_path = log_path
        super().__init__(self.message)

    def payload(self, *, at: float) -> dict[str, Any]:
        """出网错误体：`{code, message, retryable, phase, logPath, at}`。"""
        return {
            "code": self.code,
            "message": self.message,
            "retryable": self.retryable,
            "phase": self.phase,
            "logPath": self.log_path,
            "at": at,
        }


@dataclass(frozen=True)
class OperationView:
    """operation 的只读出网视图。"""

    operation_id: str
    kind: str
    phase: str
    progress: float
    bundle: str | None
    started_at: float
    finished_at: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "operationId": self.operation_id,
            "kind": self.kind,
            "bundle": self.bundle,
            "phase": self.phase,
            "progress": round(self.progress, 4),
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
        }


@dataclass
class _Operation:
    operation_id: str
    kind: str
    phase: str
    started_at: float
    bundle: str | None = None
    progress: float = 0.0
    download_path: Path | None = None
    bundle_size: int | None = None
    finished_at: float | None = None
    error: dict[str, Any] | None = None


@dataclass
class _ProcessState:
    pid: int | None
    base_url: str
    owned: bool
    recovered: bool
    # P-230：实例在跑，但它不是本机托管安装提供的（无 current.json/.ready/
    # 版本目录）。与 `owned` 正交：网关重启采纳自有安装时 owned=False、
    # external=False；接管外部实例时两者都为 False/True 的组合。
    external: bool = False


class ComfyUiRuntimeManager:
    """托管 ComfyUI 的进程内管家；所有副作用都可注入。"""

    def __init__(
        self,
        paths: RuntimePaths | None = None,
        *,
        install_impl: InstallImpl | None = None,
        start_impl: StartImpl | None = None,
        stop_impl: StopImpl | None = None,
        probe_impl: ProbeImpl | None = None,
        port_probe_impl: PortProbeImpl | None = None,
        manifest_override: Bundle | str | Path | None = None,
        worker_runner: CommandRunner | None = None,
        download_impl: DownloadImpl | None = None,
        launcher_factory: LauncherFactory | None = None,
        gpu_detector: GpuDetector | None = None,
        clock: Callable[[], float] = time.time,
        logger_impl: logging.Logger | None = None,
    ) -> None:
        self._clock = clock
        self._logger = logger_impl or logger
        self._platform = sys.platform
        self._machine = platform_module.machine()
        self._region = "domestic"

        self._path_error: RuntimePathError | None = None
        if paths is None:
            try:
                paths = resolve_runtime_paths()
            except RuntimePathError as error:
                self._path_error = error
        self._paths = paths

        self._install_impl = install_impl
        self._start_impl = start_impl
        self._stop_impl = stop_impl
        self._manifest_override = manifest_override
        self._worker_runner = worker_runner
        self._download_impl = download_impl or download_bundle
        self._launcher_factory = launcher_factory or self._default_launcher
        self._probe_impl = probe_impl or (
            lambda url: probe_system_stats(url)
        )
        self._port_probe = port_probe_impl or (
            lambda host, port: port_occupied(
                host, port, timeout=PORT_PROBE_TIMEOUT_SEC
            )
        )
        self._gpu_detector = gpu_detector or (
            lambda: detect_gpu(platform=self._platform)
        )

        self._lock = threading.RLock()
        self._recovery_lock = threading.Lock()
        self._operation: _Operation | None = None
        self._operation_done: threading.Event | None = None
        self._worker: threading.Thread | None = None
        self._launcher: ManagedBackendLauncher | None = None
        self._process: _ProcessState | None = None
        self._health: dict[str, Any] = {
            "status": HEALTH_UNKNOWN,
            "checkedAt": None,
        }
        self._last_error: dict[str, Any] | None = None
        self._installed = False
        self._recovered = False
        self._shutting_down = False
        # 托管桥的所有权：只恢复**我们自己填过**的 env 值（外部显式值最高优先）。
        self._base_url_env_owned = False
        self._base_url_env_previous: str | None = None
        self._updated_at = self._clock()

    # ---------- 对外动作 ----------

    def install(self) -> str:
        """启动安装 operation；已装/正在装都幂等（返回哨兵或同一 operationId）。"""
        self._ensure_recovered()
        with self._lock:
            self._raise_if_shutting_down()
            active = self._active_operation_locked()
            if active is not None:
                if active.kind == OPERATION_KIND_INSTALL:
                    return active.operation_id
                raise RuntimeManagerError(
                    ERROR_OPERATION_IN_PROGRESS_CODE,
                    f"另一个运行时操作正在进行：{active.kind}",
                    retryable=True,
                )
            paths = self._require_paths()
            if self._is_installed(paths):
                self._installed = True
                return ACTION_ALREADY_INSTALLED

            operation = self._begin_locked(
                OPERATION_KIND_INSTALL, OPERATION_PHASE_INSTALLING
            )
            self._start_worker_locked(self._run_install, operation)
            return operation.operation_id

    def start(self) -> str:
        """启动 operation；已在跑/正在起都幂等。"""
        self._ensure_recovered()
        # P-256：`_process` 不是「活着」的证据。先按当刻证据复探；已死就清掉
        # 进程态，下面的 already-running 才不会替一个死进程空转。
        self._refresh_process_liveness()
        with self._lock:
            self._raise_if_shutting_down()
            active = self._active_operation_locked()
            if active is not None:
                if active.kind == OPERATION_KIND_START:
                    return active.operation_id
                raise RuntimeManagerError(
                    ERROR_OPERATION_IN_PROGRESS_CODE,
                    f"另一个运行时操作正在进行：{active.kind}",
                    retryable=True,
                )
            if self._process is not None:
                return ACTION_ALREADY_RUNNING

            paths = self._require_paths()
            if not self._is_installed(paths):
                return ACTION_NOT_INSTALLED

            operation = self._begin_locked(
                OPERATION_KIND_START, OPERATION_PHASE_STARTING
            )
            self._start_worker_locked(self._run_start, operation)
            return operation.operation_id

    def stop(self) -> str:
        """停止本次会话拉起的实例；未运行/非自有都回 `already-stopped`。"""
        self._ensure_recovered()
        with self._lock:
            self._raise_if_shutting_down()
            active = self._active_operation_locked()
            if active is not None:
                if active.kind == OPERATION_KIND_STOP:
                    return active.operation_id
                raise RuntimeManagerError(
                    ERROR_OPERATION_IN_PROGRESS_CODE,
                    f"另一个运行时操作正在进行：{active.kind}",
                    retryable=True,
                )
            process = self._process
            if process is None or not process.owned:
                # 非自有实例可采纳为 running，但绝不声称「已停掉」别人的进程。
                return ACTION_ALREADY_STOPPED

            operation = self._begin_locked(
                OPERATION_KIND_STOP, OPERATION_PHASE_STOPPING
            )
            self._start_worker_locked(self._run_stop, operation)
            return operation.operation_id

    def wait(self, timeout: float | None = None) -> dict[str, Any]:
        """等当前 operation 收尾（或超时），返回状态快照。"""
        with self._lock:
            active = self._active_operation_locked()
            done_event = self._operation_done
        if active is not None and done_event is not None:
            done_event.wait(timeout)
        return self.status()

    def status(self) -> dict[str, Any]:
        """只读快照；永不抛（缺件/探测失败都落成 `error` 字段）。

        **含自愈副作用（P-256）**：每次调用都复探已有进程；证实已死时清理
        进程态并可能删除**属于该实例的** `runtime-state.json`。它不严格「纯
        只读」，但读的是同一份真值，副作用只朝「不谎报 running」方向收敛。
        """
        try:
            self._ensure_recovered()
        except Exception:  # noqa: BLE001 —— 状态口不能因为恢复失败而 500
            self._logger.error("运行时管家恢复检查失败", exc_info=True)
        try:
            # P-256：running/healthy 必须由**当刻**证据支撑，不能复读启动缓存。
            self._refresh_process_liveness()
        except Exception:  # noqa: BLE001 —— 探活异常只降级，不能拖垮状态口
            self._logger.error("运行时管家进程探活失败", exc_info=True)
        with self._lock:
            return self._snapshot_locked()

    def shutdown(self) -> None:
        """进程退场：只停本次拉起的实例，`owned=false` 一根手指都不碰。"""
        with self._lock:
            self._shutting_down = True
            launcher = self._launcher
            owned = self._process is not None and self._process.owned
            paths = self._paths
        if launcher is not None and owned:
            try:
                result = launcher.stop()
                if not result.ok:
                    self._logger.warning(
                        "关停时停止托管 ComfyUI 未完全成功：%s", result.reason
                    )
            except Exception:  # noqa: BLE001 —— 退场路径只记不抛
                self._logger.error("关停时停止托管 ComfyUI 抛错", exc_info=True)
            if paths is not None:
                self._remove_runtime_state(paths)
        # 进程退场也把托管桥恢复：下次启动重新探测/再填，避免残值指向已停实例。
        self._release_base_url_env()
        with self._lock:
            self._process = None
            self._launcher = None
            self._health = {"status": HEALTH_UNKNOWN, "checkedAt": None}
            self._updated_at = self._clock()

    # ---------- 后台 worker ----------

    def _run_install(self, operation: _Operation) -> None:
        try:
            impl = self._install_impl or self._default_install_impl
            impl()
            with self._lock:
                if self._paths is not None:
                    self._installed = self._is_installed(self._paths)
                self._finish_locked(operation)
            self._logger.info("托管 ComfyUI 安装完成：%s", operation.bundle)
        except Exception as error:  # noqa: BLE001 —— 全部失败都要落 failed 状态
            self._record_failure(operation, error, "安装")

    def _run_start(self, operation: _Operation) -> None:
        try:
            impl = self._start_impl or self._default_start_impl
            impl()
            # Why 环境桥放在这条公共路径而不是 `_default_start_impl` 里：注入实现也要
            # 有同一格；且 `_default_start_impl` 的 already-running 分支之前直接 return，
            # 会漏掉 env。启动成功＝实例已就绪（真链在 impl 内已 wait_for_ready）。
            self._apply_base_url_env()
            with self._lock:
                if self._process is None:
                    # 注入实现没有自报进程：按「本次拉起、自有」记账，stop 才有得停。
                    self._process = _ProcessState(
                        pid=None,
                        base_url=self._managed_base_url,
                        owned=True,
                        recovered=False,
                    )
                self._health = {
                    "status": HEALTH_HEALTHY,
                    "checkedAt": self._clock(),
                }
                self._finish_locked(operation)
            self._logger.info(
                "托管 ComfyUI 已就绪：%s", self._managed_base_url
            )
        except Exception as error:  # noqa: BLE001 —— 全部失败都要落 failed 状态
            with self._lock:
                if self._process is None:
                    self._launcher = None
            self._record_failure(operation, error, "启动")

    def _run_stop(self, operation: _Operation) -> None:
        try:
            impl = self._stop_impl or self._default_stop_impl
            impl()
            with self._lock:
                self._process = None
                self._launcher = None
                self._health = {"status": HEALTH_UNKNOWN, "checkedAt": None}
                # Why 在 finish 之前恢复：`wait()` 在 operation_done 一置位就返回快照，
                # 放到 finish 之后会有一瞬"操作已完成、env 还指着 18188"的假状态。
                # 缓存客户端按请求重解析 env（comfyui_client._url），不恢复就会继续打已停的 18188。
                self._release_base_url_env()
                self._finish_locked(operation)
            if self._paths is not None:
                self._remove_runtime_state(self._paths)
            self._logger.info("托管 ComfyUI 已停止")
        except Exception as error:  # noqa: BLE001 —— 全部失败都要落 failed 状态
            self._record_failure(operation, error, "停止")

    def _record_failure(
        self, operation: _Operation, error: BaseException, what: str
    ) -> None:
        manager_error = self._as_manager_error(error)
        if manager_error.log_path is None and self._paths is not None:
            # 失败态已由 installer 落盘（含 version），可据此给出最接近的日志点名。
            manager_error.log_path = self._current_log_path(self._paths)
        with self._lock:
            if self._paths is not None:
                self._installed = self._is_installed(self._paths)
            self._fail_locked(operation, manager_error)
        self._logger.error(
            "托管 ComfyUI %s失败：%s", what, manager_error.message, exc_info=error
        )

    # ---------- 默认实现（真链） ----------

    def _default_install_impl(self) -> Path:
        paths = self._require_paths()
        bundle, url = self._resolve_install_bundle(paths)
        home_dir = paths.venv_home.parent
        layout = plan_install(
            bundle,
            paths.install_root,
            platform=self._platform,
            home_dir=home_dir,
        )
        with self._lock:
            operation = self._active_operation_locked()
            if operation is not None:
                operation.bundle = f"{bundle.version}/{bundle.target}"
                operation.download_path = (
                    layout.downloads_dir / f"{bundle.file}.part"
                )
                operation.bundle_size = bundle.size_bytes
                # Why 到这里才切 downloading：之前是清单解析/显卡探测，还没发
                # 下载请求；提前报 downloading 会让 202 快照谎称正在下载。
                operation.phase = INSTALL_PHASE_DOWNLOADING
        archive = self._download_impl(
            bundle, layout.downloads_dir, url=url
        )
        with self._lock:
            operation = self._active_operation_locked()
            if operation is not None:
                # Why 返回即完成：downloader 只在双校验通过并 `os.replace` 成
                # 终态后才返回。此后 `.part` 不存在，字节比例永久读不到；保留
                # 最后已知值并抬到阶段下限、切走 downloading（P-221 H1：否则
                # 解压/venv/pip 全程显示 0%，看起来像没开始）。
                operation.phase = INSTALL_PHASE_EXTRACTING
                operation.progress = max(
                    operation.progress, INSTALL_PROGRESS_AFTER_DOWNLOAD
                )
        return install_bundle(
            bundle,
            archive.path,
            paths.install_root,
            python_exe=paths.base_python,
            run_command=self._worker_runner,
            platform=self._platform,
            home_dir=home_dir,
        )

    def _resolve_install_bundle(
        self, paths: RuntimePaths
    ) -> tuple[Bundle, str | None]:
        if not paths.base_python.is_file():
            raise RuntimeManagerError(
                PYTHON_MISSING_CODE,
                f"基础 Python 不存在：{paths.base_python}（开发态用 .venv312 或注入）",
                http_status=500,
            )
        if isinstance(self._manifest_override, Bundle):
            bundle = self._manifest_override
            return bundle, bundle.urls.get(self._region)
        if self._manifest_override is not None:
            manifest_path = Path(self._manifest_override).expanduser()
        else:
            manifest_path = paths.manifest_path
        if not manifest_path.is_file():
            raise RuntimeManagerError(
                MANIFEST_MISSING_CODE,
                f"找不到后端清单：{manifest_path}",
                http_status=500,
            )
        manifest = load_manifest(manifest_path)
        target_key = platform_key(self._platform, self._machine)
        decision = select_target(target_key, self._gpu_detector())
        resolved = resolve_bundle(
            manifest, decision.target, region=self._region
        )
        return resolved.bundle, resolved.url

    def _default_start_impl(self) -> None:
        paths = self._require_paths()
        layout, bundle = self._read_current_pointer(paths)
        # E96：老 runtime 不因“已安装”就永远缺节点；每次启动先同步随包策展代码。
        # P-462：ComfyUI 以 `--base-directory <install_root>/userdata` 启动，自定义节点
        # 目录随之是 `<userdata>/custom_nodes`；落到 `<version_dir>/ComfyUI` 下它看不见。
        synced_node = sync_flashvsr_custom_node(
            paths.curated_nodes_dir, layout.userdata_dir
        )
        if synced_node is None:
            self._logger.info("随包未带 FlashVSR 策展节点源码，本次跳过节点同步")
        else:
            self._logger.info("FlashVSR 策展节点已同步：%s", synced_node)
        launcher = self._launcher_factory(layout, bundle)
        start_result = launcher.start()
        if not start_result.ok:
            raise RuntimeManagerError(
                start_result.kind,
                start_result.detail or start_result.kind,
                retryable=start_result.kind in _RETRYABLE_CODES,
            )
        if start_result.kind == "already-running":
            self._mark_running(pid=None, owned=False, recovered=True)
            return

        self._launcher = launcher
        ready = launcher.wait_for_ready()
        if not ready.ok:
            try:
                launcher.stop()
            except Exception:  # noqa: BLE001 —— 清理失败不掩盖原始错误
                self._logger.warning("启动失败后清理子进程失败", exc_info=True)
            self._launcher = None
            raise RuntimeManagerError(
                ready.kind,
                ready.detail or ready.kind,
                retryable=ready.kind in _RETRYABLE_CODES,
            )
        if self._is_shutting_down():
            try:
                launcher.stop()
            except Exception:  # noqa: BLE001 —— 清理失败不掩盖原始结论
                self._logger.warning("关停竞态下清理子进程失败", exc_info=True)
            self._launcher = None
            raise RuntimeManagerError(
                "shutting-down",
                "运行时管家正在关停，本次启动已撤销。",
                retryable=True,
                http_status=503,
            )

        self._mark_running(
            pid=start_result.pid, owned=True, recovered=False
        )
        self._write_runtime_state(paths, pid=start_result.pid)

    def _default_stop_impl(self) -> None:
        with self._lock:
            launcher = self._launcher
        if launcher is None:
            return
        result = launcher.stop()
        if not result.ok:
            raise RuntimeManagerError(
                "stop-failed",
                result.reason or "停止托管 ComfyUI 失败",
                retryable=True,
            )

    # ---------- 恢复 ----------

    def _ensure_recovered(self) -> None:
        """进程内只做一次：判安装 + 一次 `/system_stats` 探测判 running。"""
        if self._recovered:
            return
        with self._recovery_lock:
            if self._recovered:
                return
            paths = self._paths
            if paths is None:
                self._recovered = True
                return

            installed = False
            healthy = False
            try:
                installed = self._is_installed(paths)
                if installed:
                    healthy = self._probe_healthy()
            except Exception:  # noqa: BLE001 —— 恢复失败按未运行处理，状态口不炸
                self._logger.error("重启恢复检查失败", exc_info=True)

            with self._lock:
                self._installed = installed
                if healthy:
                    state_payload = self._read_runtime_state(paths)
                    pid = state_payload.get("pid") if state_payload else None
                    self._process = _ProcessState(
                        pid=pid
                        if isinstance(pid, int) and not isinstance(pid, bool)
                        else None,
                        base_url=self._managed_base_url,
                        # 网关重启后控制不了旧进程：一律降为 owned=false。
                        owned=False,
                        recovered=True,
                    )
                    self._health = {
                        "status": HEALTH_HEALTHY,
                        "checkedAt": self._clock(),
                    }
                    self._apply_base_url_env()
                    self._logger.info(
                        "采纳已在运行的托管 ComfyUI：%s（owned=false）",
                        self._managed_base_url,
                    )
                else:
                    self._health = {"status": HEALTH_UNKNOWN, "checkedAt": None}
                    if installed and self._read_runtime_state(paths) is not None:
                        self._logger.info(
                            "%s 指向的实例已不在，清理陈旧状态",
                            RUNTIME_STATE_FILENAME,
                        )
                        self._remove_runtime_state(paths)
                self._updated_at = self._clock()
            self._recovered = True

    def _probe_healthy(self) -> bool:
        try:
            result = self._probe_impl(self._managed_base_url)
        except Exception:  # noqa: BLE001 —— 探测失败按不健康处理
            # P-256 P2：探针失败在状态轮询里会**每帧**发生（E68 第 11 节：网关自身
            # 探针超时/404 是真实常态）。这里只记 debug；用户可见的 warning
            # 由 `_set_health` 在 health 跃迁时发一次，别让 traceback 刷满日志。
            self._logger.debug("运行时探活失败", exc_info=True)
            return False
        if isinstance(result, ProbeResult):
            return result.healthy
        return bool(result)

    def _refresh_process_liveness(self) -> None:
        """按当刻证据复探已有进程态；已死则清态，允许 `start()` 重新拉起。

        Why（P-256）：`_ensure_recovered` 是**进程内一次性**。网关重启后采纳了
        已在跑的实例（owned=false/recovered=true）就再也不复探；ComfyUI 死后
        status 仍报 running/healthy、start 回 `already-running`（HTTP 200
        `accepted=false`），界面点启动无法自救。status/start 每次都要重判：

        - 自有进程（有 launcher 句柄）：`launcher.poll()` 是权威判据——退出码
          非 None 即已死；
        - 收养/外部进程（网关重启拿不到句柄）：**探针失败不等于已死**——E68 第 11 节
          核对「外部 curl 200、网关自身探针超时/404」。先看端口：无监听才清态；
          端口仍开则保留进程态、只降 `health=unhealthy`（pid 落盘也不删），
          `start()` 仍回 already-running，避免把活实例误杀成「port-conflict」；
        - 注入 start 实现产生的自有进程（owned 但无句柄）：测试替身无法验证
          死亡，维持「启动实现已成功」的 running（生产路径不会出现这一组合）。

        活着的自有进程探针失败只降 health=unhealthy，不推翻「进程在」——
        否则忙时一次探针超时就被误判死，下一次 start 只会撞 port-conflict。
        """
        with self._lock:
            process = self._process
            launcher = self._launcher
        if process is None or (process.owned and launcher is None):
            return

        if process.owned and launcher is not None:
            try:
                exit_code = launcher.poll()
            except Exception:  # noqa: BLE001 —— 拿不到退出码按未知处理，下一帧再判
                self._logger.warning(
                    "读取托管 ComfyUI 子进程退出码失败", exc_info=True
                )
                exit_code = None
            if exit_code is not None:
                self._clear_dead_process(
                    process, reason=f"子进程已退出（exit {exit_code}）"
                )
                return

        if self._probe_healthy():
            self._set_health(process, HEALTH_HEALTHY)
            return
        if process.owned:
            # 句柄还在且进程没退出：只降 health，不推翻「进程在」。
            self._set_health(process, HEALTH_UNHEALTHY)
            return
        # 收养实例：单次探针失败不足以判死（见 docstring）。端口仍开＝实例
        # 还在（ComfyUI 忙/网关探针自身超时都会这样），保留进程态与 pid 落盘。
        if self._port_still_open():
            self._set_health(process, HEALTH_UNHEALTHY)
            return
        self._clear_dead_process(process, reason="端口无监听且健康探针失败")

    def _port_still_open(self) -> bool:
        """托管端口是否仍有监听；探测自身异常按「还在」处理（宁可少杀）。"""
        try:
            return bool(self._port_probe(HEALTH_HOST, MANAGED_BACKEND_PORT))
        except Exception:  # noqa: BLE001 —— 端口探测异常不能当成「实例已死」的证据
            self._logger.debug("端口探活失败", exc_info=True)
            return True

    def _set_health(self, process: _ProcessState, status: str) -> None:
        """更新 health 数值；`checkedAt` 每帧刷新（证明刚刚探过，不是复读）。

        P-256 P2：warning 只在 **health 跃迁**时发一次（失败期间重复降 health
        是常态），避免状态轮询把日志刷成每帧一条 traceback。
        """
        now = self._clock()
        with self._lock:
            if self._process is not process:
                return  # 期间已被 stop/新启动替换
            previous = self._health.get("status")
            if previous != status:
                self._updated_at = now
                if status == HEALTH_UNHEALTHY:
                    self._logger.warning(
                        "托管 ComfyUI 探针失败但端口仍在（pid=%s），health 降为 unhealthy",
                        process.pid,
                    )
                elif previous == HEALTH_UNHEALTHY:
                    self._logger.info(
                        "托管 ComfyUI 探针恢复健康（pid=%s）", process.pid
                    )
            self._health = {"status": status, "checkedAt": now}

    def _clear_dead_process(
        self, process: _ProcessState, *, reason: str
    ) -> None:
        """清掉已死实例的进程态与陈旧 pid 落盘；`start()` 由此可重新拉起。"""
        with self._lock:
            if self._process is not process:
                return  # 期间已被 stop/新启动替换：不要动新的进程态
            self._process = None
            self._launcher = None
            self._health = {"status": HEALTH_UNKNOWN, "checkedAt": None}
            self._updated_at = self._clock()
            paths = self._paths
        if paths is not None:
            self._remove_runtime_state_if_owned(paths, process)
        self._logger.warning(
            "托管 ComfyUI 已不在（%s，pid=%s）；清理进程态，允许重新启动",
            reason,
            process.pid,
        )

    # ---------- 状态快照 ----------

    def _snapshot_locked(self) -> dict[str, Any]:
        paths = self._paths
        if paths is not None:
            # P-230：`installed` 必须以磁盘为唯一真相，不能拿启动/接管时
            # 缓存下来的 bool（现场出现过 backend/ 已消失、status 仍 true）。
            self._installed = self._is_installed(paths)
        generation_url = os.environ.get(COMFYUI_BASE_URL_ENV) or None
        install_state = (
            self._install_state_view(paths) if paths is not None else None
        )
        error = self._last_error
        if error is None and paths is None and self._path_error is not None:
            error = {
                "code": self._path_error.code,
                "message": self._path_error.message,
                "retryable": False,
                "phase": None,
                "logPath": None,
                "at": self._updated_at,
            }
        return {
            "schemaVersion": RUNTIME_SCHEMA_VERSION,
            "state": self._state_locked(),
            "installed": bool(self._installed),
            "operation": self._operation_dict_locked(),
            "paths": self._paths_dict(
                paths,
                log_path=(
                    install_state.get("logPath") if install_state else None
                ),
            ),
            "process": self._process_dict_locked(),
            "health": {
                "status": self._health.get("status", HEALTH_UNKNOWN),
                "checkedAt": self._health.get("checkedAt"),
            },
            "generation": {
                "baseUrlEnv": COMFYUI_BASE_URL_ENV,
                "baseUrl": generation_url,
                "managed": generation_url is not None
                and generation_url.rstrip("/") == self._managed_base_url,
            },
            # P-221 现场 install-state.json 有阶段但没人读：这里原样出网，
            # 前端/诊断包至少能看到「上次死在哪一步」与日志落点。
            "installState": install_state,
            "error": error,
            "updatedAt": self._updated_at,
        }

    def _state_locked(self) -> str:
        if self._paths is None and self._path_error is not None:
            return RUNTIME_STATE_FAILED
        active = self._active_operation_locked()
        if active is not None:
            if active.kind == OPERATION_KIND_INSTALL:
                return RUNTIME_STATE_INSTALLING
            if active.kind == OPERATION_KIND_START:
                return RUNTIME_STATE_STARTING
            return RUNTIME_STATE_STOPPING
        if self._process is not None:
            return RUNTIME_STATE_RUNNING
        if self._last_error is not None:
            return RUNTIME_STATE_FAILED
        if self._installed:
            return RUNTIME_STATE_INSTALLED
        return RUNTIME_STATE_NOT_INSTALLED

    def _process_dict_locked(self) -> dict[str, Any]:
        process = self._process
        if process is None:
            return {
                "pid": None,
                "baseUrl": None,
                "running": False,
                "owned": False,
                "recovered": False,
                "external": False,
            }
        return {
            "pid": process.pid,
            "baseUrl": process.base_url,
            "running": True,
            "owned": process.owned,
            "recovered": process.recovered,
            "external": process.external,
        }

    def _operation_dict_locked(self) -> dict[str, Any] | None:
        view = self._operation_view_locked()
        return None if view is None else view.to_dict()

    def _operation_view_locked(self) -> OperationView | None:
        operation = self._operation
        if operation is None:
            return None
        progress = operation.progress
        if (
            operation.kind == OPERATION_KIND_INSTALL
            and operation.finished_at is None
            and operation.download_path is not None
        ):
            # Why 把观测值写回 operation：`.part` 在下载完成后会被 downloader
            # rename 成终态，下一帧 stat 不到就会算成 0.0。写回「最后已知进度」
            # 才能让后续阶段与失败态共用同一组数值（P-221 H1）。
            observed = self._download_ratio(operation)
            if observed > operation.progress:
                operation.progress = observed
            progress = operation.progress
        return OperationView(
            operation_id=operation.operation_id,
            kind=operation.kind,
            phase=operation.phase,
            progress=progress,
            bundle=operation.bundle,
            started_at=operation.started_at,
            finished_at=operation.finished_at,
        )

    def _paths_dict(
        self, paths: RuntimePaths | None, *, log_path: str | None = None
    ) -> dict[str, Any] | None:
        if paths is None:
            return None
        return {
            "installRoot": str(paths.install_root),
            "controlRoot": str(paths.control_root),
            "runtimeState": str(paths.runtime_state),
            "manifest": str(paths.manifest_path),
            "basePython": str(paths.base_python),
            "venvHome": str(paths.venv_home),
            # 前端 `readPaths` 早已读这两格（当前恒 null；P-221 现场「找不到日志」）。
            "logsDir": str(paths.install_root / LOGS_SUBDIR),
            "logPath": log_path,
        }

    # ---------- 安装状态 / 日志点 ----------

    def _install_state_path(self, paths: RuntimePaths) -> Path:
        return paths.install_root / BACKEND_SUBDIR / INSTALL_STATE_FILENAME

    def _read_install_state(self, paths: RuntimePaths) -> dict[str, Any] | None:
        """读 `backend/install-state.json`；缺失/坏 JSON 都只当诊断信息缺失。"""
        path = self._install_state_path(paths)
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            self._logger.warning("读安装状态失败：%s：%s", path, exc)
            return None
        try:
            payload = json.loads(raw)
        except ValueError as exc:
            self._logger.warning("安装状态不是合法 JSON：%s：%s", path, exc)
            return None
        return payload if isinstance(payload, dict) else None

    def _install_state_view(self, paths: RuntimePaths) -> dict[str, Any]:
        payload = self._read_install_state(paths) or {}
        log_path = self._log_path_for(paths, payload)
        updated_at = payload.get("updatedAt")
        phase = payload.get("phase")
        code = payload.get("code")
        return {
            "phase": phase if isinstance(phase, str) else None,
            "code": code if isinstance(code, str) else "",
            "message": (
                payload.get("message")
                if isinstance(payload.get("message"), str)
                else ""
            ),
            "updatedAt": (
                float(updated_at)
                if isinstance(updated_at, (int, float))
                and not isinstance(updated_at, bool)
                else None
            ),
            "statePath": str(self._install_state_path(paths)),
            "logPath": str(log_path) if log_path is not None else None,
        }

    def _log_path_for(
        self, paths: RuntimePaths, payload: Mapping[str, Any] | None
    ) -> Path | None:
        """日志落点：优先网关 `backend.log`，否则 ComfyUI 版本日志。

        Why 两级：安装期错误由网关线程写日志（`backend.log`）；装好后 ComfyUI
        自身的输出在 `<installRoot>/logs/backend-<version>.log`。前者不可用时
        退回后者，至少给出一个可打开的路径。
        """
        gateway_log = _gateway_log_path()
        if gateway_log is not None:
            return gateway_log

        version = payload.get("version") if payload else None
        if not isinstance(version, str) or not version:
            try:
                _, bundle = self._read_current_pointer(paths)
                version = bundle.version
            except RuntimeManagerError:
                return None
        return (
            paths.install_root
            / LOGS_SUBDIR
            / BACKEND_LOG_FILENAME_TEMPLATE.format(version=version)
        )

    def _current_log_path(self, paths: RuntimePaths) -> str | None:
        log_path = self._log_path_for(paths, self._read_install_state(paths))
        return str(log_path) if log_path is not None else None

    def _download_ratio(self, operation: _Operation) -> float:
        """当前 `.part` 字节比（0..1）；读不到返回 0.0。

        只回答「此刻能测到多少」，不负责单调性——整体进度由调用方与
        `operation.progress` 取 max（P-221 H1）。
        """
        if (
            operation.download_path is None
            or operation.bundle_size is None
            or operation.bundle_size <= 0
        ):
            return 0.0
        try:
            downloaded = operation.download_path.stat().st_size
        except OSError:
            return 0.0
        return max(0.0, min(1.0, downloaded / operation.bundle_size))

    # ---------- 安装布局 / 指针 ----------

    def _is_installed(self, paths: RuntimePaths) -> bool:
        """与 `installer.is_installed` 同一判据：指针指向的版本目录 + `.ready`。

        Why 复用同一份（P-259）：之前 installer 幂等分支只看 `.ready`，这里却要求
        指针，半残状态（`.ready` 在、指针缺失）被一边判「装好」一边判「没装」，
        install 假成功且状态永远补不上。收敛后两边对同一现场给同一答案。
        """
        try:
            layout, _ = self._read_current_pointer(paths)
        except RuntimeManagerError:
            return False
        return install_layout_is_installed(layout)

    def _read_current_pointer(
        self, paths: RuntimePaths
    ) -> tuple[InstallLayout, Bundle]:
        pointer = (
            paths.install_root / BACKEND_SUBDIR / CURRENT_POINTER_FILENAME
        )
        try:
            raw = json.loads(pointer.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise RuntimeManagerError(
                "not-installed", f"没有版本指针：{pointer}"
            ) from error
        except (OSError, ValueError) as error:
            raise RuntimeManagerError(
                "current-pointer-invalid", f"读不了版本指针：{error}"
            ) from error
        if not isinstance(raw, dict):
            raise RuntimeManagerError(
                "current-pointer-invalid", "版本指针不是对象"
            )

        version = self._require_pointer_string(raw, "version")
        target = self._require_pointer_string(raw, "target")
        build_id = self._require_pointer_string(raw, "buildId")
        directory = self._require_pointer_string(raw, "directory")
        if (
            directory in (".", "..")
            or "/" in directory
            or "\\" in directory
            or ":" in directory
        ):
            raise RuntimeManagerError(
                "current-pointer-invalid",
                f"current.json 的 directory 不是裸目录名：{directory}",
            )
        launch_raw = raw.get("launchArgs", [])
        if not isinstance(launch_raw, list) or not all(
            isinstance(argument, str) for argument in launch_raw
        ):
            raise RuntimeManagerError(
                "current-pointer-invalid", "current.json 的 launchArgs 非法"
            )

        bundle = Bundle(
            target=target,
            version=version,
            build_id=build_id,
            file="",
            sha256="",
            size_bytes=0,
            installed_bytes=0,
            urls=MappingProxyType({}),
            launch_args=tuple(launch_raw),
        )
        try:
            base_layout = plan_install(
                bundle,
                paths.install_root,
                platform=self._platform,
                home_dir=paths.venv_home.parent,
            )
        except InstallError as error:
            raise RuntimeManagerError(error.code, error.message) from error
        if directory == base_layout.bundle_id:
            return base_layout, bundle

        # 指针目录名不必等于当前算法的哈希：夹具/历史版本可以带自己的目录名。
        version_dir = paths.install_root / BACKEND_SUBDIR / directory
        layout = InstallLayout(
            install_root=base_layout.install_root,
            bundle_id=directory,
            downloads_dir=base_layout.downloads_dir,
            backend_dir=base_layout.backend_dir,
            version_dir=version_dir,
            staging_dir=base_layout.backend_dir
            / f"{directory}{STAGING_DIR_SUFFIX}",
            userdata_dir=base_layout.userdata_dir,
            venv_dir=venv_directory(
                base_layout.install_root,
                directory,
                platform=self._platform,
                home_dir=paths.venv_home.parent,
            ),
            ready_marker=version_dir / READY_MARKER_FILENAME,
            current_pointer=base_layout.current_pointer,
            logs_dir=base_layout.logs_dir,
            install_state=base_layout.install_state,
        )
        return layout, bundle

    @staticmethod
    def _require_pointer_string(raw: Mapping[str, Any], key: str) -> str:
        value = raw.get(key)
        if not isinstance(value, str) or value.strip(PYTHON_EDGE_WHITESPACE) == "":
            raise RuntimeManagerError(
                "current-pointer-invalid", f"current.json 的 {key} 非法"
            )
        return value

    # ---------- 运行态文件 ----------

    def _read_runtime_state(
        self, paths: RuntimePaths
    ) -> dict[str, Any] | None:
        try:
            raw = json.loads(paths.runtime_state.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return raw if isinstance(raw, dict) else None

    def _write_runtime_state(
        self, paths: RuntimePaths, *, pid: int | None
    ) -> None:
        now = self._clock()
        payload = {
            "schemaVersion": RUNTIME_SCHEMA_VERSION,
            "pid": pid,
            "port": MANAGED_BACKEND_PORT,
            "baseUrl": self._managed_base_url,
            "owned": True,
            "recovered": False,
            "startedAt": now,
            "updatedAt": now,
        }
        temporary = _unique_temporary_path(paths.runtime_state)
        try:
            paths.runtime_state.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
            os.replace(temporary, paths.runtime_state)
        except OSError as error:
            # 启动已经成功；状态文件写不进去只丢「重启恢复的 pid 提示」，不改判成功。
            self._logger.warning(
                "写 %s 失败（启动已成功，不影响运行）：%s",
                RUNTIME_STATE_FILENAME,
                error,
            )
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def _remove_runtime_state(self, paths: RuntimePaths) -> None:
        try:
            paths.runtime_state.unlink(missing_ok=True)
        except OSError as error:
            self._logger.warning(
                "删除 %s 失败：%s", RUNTIME_STATE_FILENAME, error
            )

    def _remove_runtime_state_if_owned(
        self, paths: RuntimePaths, process: _ProcessState
    ) -> None:
        """只删「证明属于该实例」的 pid 落盘，避免误删其他网关写的状态。

        Why（P-256 P2）：`runtime-state.json` 是跨网关共享的落盘。若另一台网关
        刚写了新 pid，这里无条件 unlink 会把它的收养线索删掉。判据：
        - 文件里 pid 缺失/非法 ⇒ 无从归属，按旧口径清理；
        - pid 与已死实例一致 ⇒ 是本实例，删；
        - pid 存在但不一致（含实例 pid 未知）⇒ 保留并留日志。
        """
        payload = self._read_runtime_state(paths)
        if payload is None:
            return
        file_pid = payload.get("pid")
        has_pid = isinstance(file_pid, int) and not isinstance(file_pid, bool)
        if has_pid and file_pid != process.pid:
            self._logger.warning(
                "%s 的 pid=%s 不属于已死实例（pid=%s），保留不删",
                RUNTIME_STATE_FILENAME,
                file_pid,
                process.pid,
            )
            return
        self._remove_runtime_state(paths)

    # ---------- 杂项 ----------

    @property
    def _managed_base_url(self) -> str:
        return f"http://{MANAGED_BACKEND_LISTEN_HOST}:{MANAGED_BACKEND_PORT}"

    def _apply_base_url_env(self) -> bool:
        """`COMFYUI_BASE_URL` 仅在原为空时指向托管后端。

        ★ 只动「空值」：用户显式设了外接显卡机就一位不改（返回 False）。
        填之前记下原值（`_base_url_env_previous`），stop 时原样恢复——Why：
        已缓存客户端按请求重解析 env（`engines/comfyui_client.py` 的 `_url`），
        不像过去那样只在构造时读一次；stop 后不恢复就等于把生成链钉在已停的 18188 上。
        """
        with self._lock:
            current = os.environ.get(COMFYUI_BASE_URL_ENV)
            if current is not None and current and not current.isspace():
                if (
                    self._base_url_env_owned
                    and current.rstrip("/") == self._managed_base_url
                ):
                    return True
                return False
            if not self._base_url_env_owned:
                self._base_url_env_previous = current
            os.environ[COMFYUI_BASE_URL_ENV] = self._managed_base_url
            self._base_url_env_owned = True
        self._logger.info(
            "已把 %s 指向托管后端 %s（原先为空）",
            COMFYUI_BASE_URL_ENV,
            self._managed_base_url,
        )
        return True

    def _release_base_url_env(self) -> None:
        """stop/shutdown 后恢复 `COMFYUI_BASE_URL`——只恢复我们填过的那一次。

        外部在托管期间把 env 改成别的非空地址 ⇒ 那是用户的显式选择，**不覆盖**，
        只清掉所有权并打日志（外部基址最高优先）。
        """
        with self._lock:
            if not self._base_url_env_owned:
                return
            current = os.environ.get(COMFYUI_BASE_URL_ENV)
            still_ours = (
                current is None
                or not current
                or current.isspace()
                or current.rstrip("/") == self._managed_base_url
            )
            if not still_ours:
                self._base_url_env_owned = False
                self._base_url_env_previous = None
                self._logger.warning(
                    "%s 在托管期间被外部改成 %s，停止时不恢复（外部显式值优先）",
                    COMFYUI_BASE_URL_ENV,
                    current,
                )
                return
            previous = self._base_url_env_previous
            self._base_url_env_owned = False
            self._base_url_env_previous = None
            if previous is None:
                os.environ.pop(COMFYUI_BASE_URL_ENV, None)
            else:
                os.environ[COMFYUI_BASE_URL_ENV] = previous
        self._logger.info(
            "托管 ComfyUI 已停止，%s 恢复为 %r（生成链不再指向 %s）",
            COMFYUI_BASE_URL_ENV,
            previous,
            self._managed_base_url,
        )

    def _mark_running(
        self,
        *,
        pid: int | None,
        owned: bool,
        recovered: bool,
        installed: bool | None = None,
    ) -> None:
        """记账一个在跑实例；`installed` 默认按磁盘真实判据重算。

        Why 不再无条件置 true（P-230）：外部运行时接管只证明 18188 有实例，
        不证明本机有托管安装物。把 running 当成 installed 会得到
        `installed=true` 而 `current.json/.ready/backend/` 全无。
        """
        paths = self._paths
        resolved_installed = (
            installed
            if installed is not None
            else (self._is_installed(paths) if paths is not None else False)
        )
        external = not resolved_installed and not owned
        if external:
            self._logger.warning(
                "检测到外部 ComfyUI 实例（%s，pid=%s）：按 running 采纳，"
                "但托管安装物不完整，installed=false（external）",
                self._managed_base_url,
                pid,
            )
        with self._lock:
            self._process = _ProcessState(
                pid=pid,
                base_url=self._managed_base_url,
                owned=owned,
                recovered=recovered,
                external=external,
            )
            self._installed = resolved_installed
            self._last_error = None
            self._updated_at = self._clock()

    def _begin_locked(self, kind: str, phase: str) -> _Operation:
        now = self._clock()
        operation = _Operation(
            operation_id=f"{OPERATION_ID_PREFIX}{uuid.uuid4().hex}",
            kind=kind,
            phase=phase,
            started_at=now,
        )
        self._operation = operation
        self._operation_done = threading.Event()
        self._last_error = None
        self._updated_at = now
        return operation

    def _start_worker_locked(
        self, target: Callable[[_Operation], None], operation: _Operation
    ) -> None:
        thread = threading.Thread(
            target=target,
            args=(operation,),
            name=f"comfyui-runtime-{operation.kind}",
            daemon=True,
        )
        self._worker = thread
        thread.start()

    def _finish_locked(self, operation: _Operation) -> None:
        operation.phase = OPERATION_PHASE_READY
        operation.progress = 1.0
        operation.finished_at = self._clock()
        self._last_error = None
        self._updated_at = operation.finished_at
        if self._operation_done is not None:
            self._operation_done.set()

    def _fail_locked(
        self, operation: _Operation, error: RuntimeManagerError
    ) -> None:
        now = self._clock()
        if operation.kind == OPERATION_KIND_INSTALL:
            # Why 失败前先捕获最后一格：失败发生在下载中时 `.part` 还在，按
            # 实际字节记账；已 rename 成终态则 stat 不到（0.0），max 保留最后
            # 已知值。只抬不降——绝不把进度回填成 0（P-221 H1：0% 会让人
            # 以为安装没开始）。
            observed = self._download_ratio(operation)
            if observed > operation.progress:
                operation.progress = observed
        operation.phase = OPERATION_PHASE_FAILED
        operation.finished_at = now
        operation.error = error.payload(at=now)
        self._last_error = operation.error
        self._updated_at = now
        if self._operation_done is not None:
            self._operation_done.set()

    def _active_operation_locked(self) -> _Operation | None:
        operation = self._operation
        if operation is None or operation.finished_at is not None:
            return None
        return operation

    def _require_paths(self) -> RuntimePaths:
        if self._path_error is not None:
            raise RuntimeManagerError(
                self._path_error.code,
                self._path_error.message,
                http_status=500,
            )
        if self._paths is None:
            raise RuntimeManagerError(
                DATA_DIR_MISSING_CODE,
                "运行时路径尚未解析",
                http_status=500,
            )
        return self._paths

    def _raise_if_shutting_down(self) -> None:
        if self._shutting_down:
            raise RuntimeManagerError(
                "shutting-down",
                "运行时管家正在关停；稍后重启程序再试。",
                retryable=True,
                http_status=503,
            )

    def _is_shutting_down(self) -> bool:
        with self._lock:
            return self._shutting_down

    def _default_launcher(
        self, layout: InstallLayout, bundle: Bundle
    ) -> ManagedBackendLauncher:
        paths = self._require_paths()
        self._align_legacy_models_root(paths)
        active = resolve_active_directory(paths.control_root, paths.install_root)
        return ManagedBackendLauncher(
            layout=layout,
            bundle=bundle,
            port=MANAGED_BACKEND_PORT,
            platform=self._platform,
            base_env=dict(os.environ),
            extra_model_paths_config=self._prepare_local_models_config(paths),
            models_directory=active.path,
        )

    def _align_legacy_models_root(self, paths: RuntimePaths) -> None:
        """升级后首次启动：老配置分叉以 ComfyUI 实际根对齐一次。

        Why 不阻断启动：对齐写失败（权限/磁盘）时仍按磁盘上现有 active 启动，
        错误必须留日志；下次打开目录页还会再尝试，不静默吞掉。
        """
        try:
            alignment = align_legacy_active_directory(
                paths.control_root, paths.install_root
            )
        except (ModelPathsError, OSError) as error:
            self._logger.error(
                "老配置模型根对齐失败（继续使用当前配置）：%s",
                error,
                exc_info=True,
            )
            return
        if alignment is not None:
            self._logger.info(
                "老配置模型根已按 ComfyUI 实际目录对齐一次：%s → %s",
                alignment.previous_active,
                alignment.aligned_to,
            )

    def _prepare_local_models_config(self, paths: RuntimePaths) -> Path | None:
        """启动前生成 `local-models.yaml`（探测基目录 + 已记录 models 根）。

        Why 写失败直接让启动失败：用户记录了目录却静默不挂，表现就是
        「加了没用」；失败必须带稳定 code 落进 operation.error，并留下堆栈日志。
        """
        try:
            return prepare_local_models_config(
                paths.control_root,
                paths.install_root,
                platform=self._platform,
            )
        except OSError as error:
            self._logger.error(
                "生成 local-models.yaml 失败，本次启动不继续：%s",
                error,
                exc_info=True,
            )
            raise LaunchError(
                MODEL_PATHS_CONFIG_FAILED_CODE,
                f"生成模型目录配置失败（local-models.yaml）：{error}",
            ) from error

    def _as_manager_error(self, error: BaseException) -> RuntimeManagerError:
        if isinstance(error, RuntimeManagerError):
            return error
        code = getattr(error, "code", None)
        message = getattr(error, "message", None) or str(error)
        if isinstance(error, RuntimePathError):
            return RuntimeManagerError(
                error.code, error.message, http_status=500
            )
        if isinstance(
            error, (ManifestError, DownloadError, InstallError, LaunchError)
        ):
            stable_code = str(code) if code else "runtime-failed"
            return RuntimeManagerError(
                stable_code,
                str(message),
                retryable=stable_code in _RETRYABLE_CODES,
            )
        self._logger.error("运行时管家非预期失败", exc_info=error)
        return RuntimeManagerError(
            "runtime-failed",
            f"运行时操作失败：{error}",
            retryable=True,
            http_status=500,
        )


__all__ = [
    "ACTION_ALREADY_INSTALLED",
    "ACTION_ALREADY_RUNNING",
    "ACTION_ALREADY_STOPPED",
    "ACTION_NOT_INSTALLED",
    "ComfyUiRuntimeManager",
    "HEALTH_HEALTHY",
    "HEALTH_UNHEALTHY",
    "HEALTH_UNKNOWN",
    "MODEL_PATHS_CONFIG_FAILED_CODE",
    "OPERATION_ID_PREFIX",
    "OPERATION_KIND_INSTALL",
    "OPERATION_KIND_START",
    "OPERATION_KIND_STOP",
    "OPERATION_PHASE_FAILED",
    "OPERATION_PHASE_INSTALLING",
    "OPERATION_PHASE_READY",
    "OPERATION_PHASE_STARTING",
    "OPERATION_PHASE_STOPPING",
    "OperationView",
    "RUNTIME_STATES",
    "RUNTIME_STATE_FAILED",
    "RUNTIME_STATE_INSTALLED",
    "RUNTIME_STATE_INSTALLING",
    "RUNTIME_STATE_NOT_INSTALLED",
    "RUNTIME_STATE_RUNNING",
    "RUNTIME_STATE_STARTING",
    "RUNTIME_STATE_STOPPING",
    "RuntimeManagerError",
    "is_operation_id",
]

"""首启托管 ComfyUI 后端的共享常量。

★ 单一事实源：每个数字/字符串都注明本仓用途；改这里就是改契约。
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

# ---------- 清单 ----------

# 清单文档级 schemaVersion：本仓按 3 读。
MANIFEST_SCHEMA_VERSION: Final = 3
MANIFEST_FILENAME: Final = "backend-bundle.json"
# 未发布占位标记：bundle 的 file/sha256/buildId 或 urls.* 任一处含该子串即判
# 「尚未发布」；`allow_unpublished` 只给工具/测试读结构，安装路径仍会再拦。
FILL_MARKER: Final = "FILL"
# bundle 必需字段：缺一即判「清单格式无效」。
REQUIRED_BUNDLE_FIELDS: Final = (
    "target",
    "version",
    "buildId",
    "file",
    "sha256",
    "sizeBytes",
    "urls",
)

# ---------- 目标选择 ----------

# Blackwell（sm_120）的算力值 (12, 0)，作为契约值保留。现行目标选择不按算力
# 分档：所有 NVIDIA 统一走 cu130，唯一分界是驱动门槛（见
# MIN_CUDA13_DRIVER_VERSION）；读不到算力或驱动时按「需要装驱动」拒绝。
BLACKWELL_COMPUTE_CAPABILITY: Final = (12, 0)
# CUDA 13 包的 NVIDIA 驱动下限 (580, 0)：探测到的驱动按 (主版本, 次版本) 元组
# 比较，低于它按「驱动过旧」拒绝安装（driver-required）。
MIN_CUDA13_DRIVER_VERSION: Final = (580, 0)
# NVIDIA 的识别标记（小写，子串匹配）：PCI 厂商 ID `ven_10de` 与设备名
# `nvidia`；探测时对显卡命令输出转小写后逐个查找，命中任一即认 NVIDIA。
NVIDIA_VENDOR_MARKERS: Final = ("ven_10de", "nvidia")
AMD_VENDOR_MARKERS: Final = ("ven_1002", "amd", "radeon")
INTEL_VENDOR_MARKERS: Final = ("ven_8086", "intel")
# Windows 显卡探测命令：PowerShell `Get-CimInstance Win32_VideoController`。
POWERSHELL_VIDEO_CONTROLLER_COMMAND: Final = (
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-Command",
    "Get-CimInstance Win32_VideoController | Format-List Name,PNPDeviceID",
)
# NVIDIA 算力/驱动探测；超时 10s。
NVIDIA_SMI_GPU_QUERY_COMMAND: Final = (
    "nvidia-smi",
    "--query-gpu=compute_cap,driver_version",
    "--format=csv,noheader",
)
GPU_PROBE_TIMEOUT_SEC: Final = 10.0

# 非 win32-x64 的运行时标签（清单里各 target 的 runtime 值）。
NON_GPU_RUNTIME: Final = MappingProxyType(
    {
        "win32-arm64": "cpu",
        "darwin-arm64": "metal",
        "darwin-x64": "metal",
        "linux-x64": "cpu",
        "linux-arm64": "cpu",
    }
)

# ---------- 下载 ----------

DOWNLOAD_CHUNK_SIZE: Final = 1024 * 256
DOWNLOAD_MAX_ATTEMPTS: Final = 3
DOWNLOAD_RETRY_BACKOFF_BASE_SEC: Final = 2.0
DOWNLOAD_RETRY_BACKOFF_MAX_SEC: Final = 10.0
# 单次请求超时 180s（P-174）：60s 跑过会在续传首请求上超时（跨洋/CDN 冷启动，
# 真机记录）。这里只放宽「等首包」的预算；超时后的重试与 `Range`
# 续传仍由 `DOWNLOAD_MAX_ATTEMPTS` 那条路径负责，不改重试逻辑。
DOWNLOAD_REQUEST_TIMEOUT_SEC: Final = 180.0
# 失败冷却：失败后这段时间内不再发请求（本仓新增）。
DOWNLOAD_FAILURE_COOLDOWN_SEC: Final = 60.0
DOWNLOAD_COOLDOWN_FILENAME: Final = ".download-cooldown.json"
# 只放行 `file://` 与 http(s) 两种协议族（前者是本地包）。
SUPPORTED_DOWNLOAD_SCHEMES: Final = frozenset({"https", "http", "file"})

# ---------- 安装布局 ----------

BACKEND_SUBDIR: Final = "backend"
DOWNLOADS_SUBDIR: Final = "downloads"
USERDATA_SUBDIR: Final = "userdata"
LOGS_SUBDIR: Final = "logs"
# 启动日志文件名（`launcher.build_launch_plan` 与 manager 的 status 共用一份口径）。
BACKEND_LOG_FILENAME_TEMPLATE: Final = "backend-{version}.log"
MODELS_DIRNAME: Final = "models"
CURRENT_POINTER_FILENAME: Final = "current.json"
READY_MARKER_FILENAME: Final = ".ready"
STAGING_DIR_SUFFIX: Final = ".tmp"
# Windows 上 venv 放在用户目录。
WINDOWS_VENV_ROOT_DIRNAME: Final = ".stardust-c"
COMFYUI_DIRNAME: Final = "ComfyUI"
COMFYUI_ENTRY_FILENAME: Final = "main.py"
# `--database-url sqlite:///<userdata>/user/comfyui.db`。
COMFYUI_DATABASE_SUBDIR: Final = "user"
COMFYUI_DATABASE_FILENAME: Final = "comfyui.db"
# 包内顶层若带这层目录，解压后展平一层。
BUNDLE_FLATTEN_DIRNAME: Final = "comfyui-backend"

# ---------- 依赖安装 ----------

WHEELS_DIRNAME: Final = "wheels"
REQUIREMENTS_FILENAME: Final = "requirements.txt"
XPU_REQUIREMENTS_FILENAME: Final = "requirements-xpu.txt"
DIRECTML_REQUIREMENTS_FILENAME: Final = "requirements-directml.txt"
MANAGER_REQUIREMENTS_FILENAME: Final = "manager_requirements.txt"
# ComfyUI 的 Manager 在 `git_compat` 里探测 git 后端：没有 git.exe 时回退
# pygit2。构图把 pygit2 轮子放进 `wheels/`，但 manager_requirements 只声明
# GitPython/PyGithub（pygit2 只是 dev extra）⇒ installer 必须按轮子存在补装。
BUNDLED_GIT_BACKEND_PACKAGE: Final = "pygit2"
BUNDLED_GIT_BACKEND_WHEEL_GLOB: Final = "pygit2-*.whl"
# 只有这两个 target 的 requirements 选择有分支。
XPU_TARGET: Final = "win32-x64-intel-xpu"
DIRECTML_TARGET: Final = "win32-x64-amd-directml"
# pip 硬顶 45 分钟。
PIP_INSTALL_TIMEOUT_SEC: Final = 45 * 60

# ---------- 安装执行链：状态文件与阶段 ----------

# 状态文件写在 `<install_root>/backend/`，
# **只做进度/诊断**：`.ready` 仍是安装完成判据，`current.json` 仍是启动指针。
INSTALL_STATE_FILENAME: Final = "install-state.json"
INSTALL_PHASE_DOWNLOADING: Final = "downloading"
INSTALL_PHASE_VERIFYING: Final = "verifying"
INSTALL_PHASE_EXTRACTING: Final = "extracting"
INSTALL_PHASE_CREATING_VENV: Final = "creating-venv"
INSTALL_PHASE_INSTALLING: Final = "installing"
INSTALL_PHASE_READY: Final = "ready"
INSTALL_PHASE_FAILED: Final = "failed"
INSTALL_PHASES: Final = frozenset(
    {
        INSTALL_PHASE_DOWNLOADING,
        INSTALL_PHASE_VERIFYING,
        INSTALL_PHASE_EXTRACTING,
        INSTALL_PHASE_CREATING_VENV,
        INSTALL_PHASE_INSTALLING,
        INSTALL_PHASE_READY,
        INSTALL_PHASE_FAILED,
    }
)
# ---------- 安装所有权 / 陈旧残留（P-221 H2） ----------
#
# 锁文件与 staging 同目录、同名前缀（`backend/<id>.tmp.lock`），用
# `O_CREAT|O_EXCL` 抢占。内容记 pid/host；判定持有者已死才允许隔离。
# Why 不直接删：硬杀留下的完整解压树/版本目录是唯一事后证据，改名保留可复盘。
STAGING_CLAIM_SUFFIX: Final = ".lock"
STAGING_CLAIM_SCHEMA_VERSION: Final = 1
STALE_STAGING_PREFIX: Final = "stale-staging-"
STALE_VERSION_PREFIX: Final = "stale-version-"
# 隔离目录名的时间戳（与 d8 现场手工命名 `stale-staging-20261024-153708` 同形）。
ISOLATION_TIMESTAMP_FORMAT: Final = "%Y%m%d-%H%M%S"

# 纯 Python 场景的显式去空白字符集（只剥行边空白：空格/制表/CR/LF）。
# Why 显式而不是无参 `.strip()`：无参形态会被机械闸（P-239，
# `tests/canvas/test_bare_strip_call_sites.py`）判成「可能在模拟 JS String.trim()」；
# 本仓这些位置解析的是自家锁文件/配置/诊断文本，与 JS 的 25 码位集合无关。
# ★ 真正对应 JS `String.trim()` 的地方必须用 `canvas.value_semantics.trim_text`，不要用本常量。
PYTHON_EDGE_WHITESPACE: Final = " \t\r\n"

# 下载完成后的进度下限（P-221 H1）。
# Why：安装期唯一可测的进度信号是 `downloads/<file>.part` 的字节数；下载器
# 校验通过后会把 `.part` 改名成终态，之后解压／建 venv／离线 pip（最长的一段，
# 2.6GB torch）都没有字节可读。若进度随之归零，界面看起来就是「卡在 0%」
# （现场 P-221 的直接观感出处）。下载完成即把进度抬到该下限并切 phase；
# 此后进度只增不减。本仓取 0.4 作为进度上限。
INSTALL_PROGRESS_AFTER_DOWNLOAD: Final = 0.4

# ---------- 启动 / 健康检查 ----------

# 独立端口，避开用户本机 8188 的官方 ComfyUI。
MANAGED_BACKEND_PORT: Final = 18188
# 单次 `/system_stats` 探活超时 2s。
PROBE_TIMEOUT_SEC: Final = 2.0
# 就绪轮询 2s 一次。
READY_POLL_INTERVAL_SEC: Final = 2.0
# 冷启总限 180s：数据库迁移 + 加载全部节点。
READY_TIMEOUT_SEC: Final = 180.0
# 端口占用探测超时 1s。
PORT_PROBE_TIMEOUT_SEC: Final = 1.0
# 停进程：宽限 1s、强杀后再等 1s。
STOP_GRACE_SEC: Final = 1.0
KILL_WAIT_SEC: Final = 1.0
STOP_POLL_INTERVAL_SEC: Final = 1.0
# 启动前必须预建的 userdata 子目录。
USERDATA_SUBDIRS: Final = (
    "custom_nodes",
    "models",
    "input",
    "output",
    "temp",
    "user",
)
# ComfyUI 的默认模型根参数（P-435）：产品读/写/已装判定与 ComfyUI 共用同一个根。
MODELS_DIRECTORY_FLAG: Final = "--models-directory"
# 托管实例独占的启动参数：用户自定义参数里命中即丢。
# `--listen` 进独占表是安全修正：否则用户参数能把托管实例
# 暴露到 0.0.0.0，绕过「只监听回环」的产品边界。
MANAGED_LAUNCH_FLAGS: Final = frozenset(
    {
        "--port",
        "--listen",
        "--base-directory",
        "--database-url",
        "--enable-cors-header",
        "--extra-model-paths-config",
        MODELS_DIRECTORY_FLAG,
    }
)
SYSTEM_STATS_PATH: Final = "/system_stats"
# 监听主机与健康探针主机是同一枚事实：托管实例只许回环。
MANAGED_BACKEND_LISTEN_HOST: Final = "127.0.0.1"
HEALTH_HOST: Final = MANAGED_BACKEND_LISTEN_HOST
USER_LAUNCH_ARGS_FILENAME: Final = "user-launch-args.json"
# 24G 卡跑 H3 的显存碎片命门（P-499）：托管启动器强制写进子进程
# env，覆盖用户环境里的旧值——与 `PYTHONIOENCODING` 同理，子进程是自家 ComfyUI。
PYTORCH_CUDA_ALLOC_CONF_ENV: Final = "PYTORCH_CUDA_ALLOC_CONF"
PYTORCH_CUDA_ALLOC_CONF_VALUE: Final = "expandable_segments:True"

# ---------- 运行时管家（接线片） ----------

# 安装根：`$STARDUST_DATA_DIR/comfyui`。
# `STARDUST_DATA_DIR` 与 `canvas/asset_center/paths.py` 的 `STARDUST_DATA_DIR_ENV` 同值；
# 这里不复用那份常量，是为了让 `comfyui_backend` 保持可独立验收（不反向依赖 canvas）。
STARDUST_DATA_DIR_ENV: Final = "STARDUST_DATA_DIR"
COMFYUI_RUNTIME_DIRNAME: Final = "comfyui"
# 控制面目录：运行时状态 / 用户启动参数 / 模型路径记录，与版本目录分开。
RUNTIME_CONTROL_SUBDIR: Final = "control"
# 重启恢复用的运行态指针（pid/端口/owned）；原子写、缺失即视为未运行。
RUNTIME_STATE_FILENAME: Final = "runtime-state.json"
# 状态快照的 schemaVersion：出网形状变化就 +1，前端按它判兼容。
RUNTIME_SCHEMA_VERSION: Final = 1
# 基础 Python 与清单的注入口：桌面壳在打包态注入随包 CPython；开发/UAT 可显式覆盖。
RUNTIME_BASE_PYTHON_ENV: Final = "STARDUST_COMFYUI_BASE_PYTHON"
RUNTIME_MANIFEST_ENV: Final = "STARDUST_COMFYUI_MANIFEST"
# 随包策展节点源码目录（桌面壳注入）；与模型侧载目录分开，只由同步器白名单复制。
RUNTIME_CURATED_NODES_ENV: Final = "STARDUST_COMFYUI_CURATED_NODES"
# 生成链读取的基址 env（`engines/comfyui_client.py::BASE_URL_ENV_VAR` 同值）。
COMFYUI_BASE_URL_ENV: Final = "COMFYUI_BASE_URL"

# ---------- 模型目录记录 ----------

MODEL_PATHS_FILENAME: Final = "model-paths.json"
MODEL_PATHS_SCHEMA_VERSION: Final = 1
LOCAL_MODELS_YAML_FILENAME: Final = "local-models.yaml"

# ---------- 一个真源：activeDirectory 与 ComfyUI 共用根（P-435） ----------

# 老配置分叉的「只对齐一次」标记（与四键配置分文件，保持 model-paths.json 形状不变）。
MODEL_ROOT_ALIGNMENT_FILENAME: Final = "model-root-alignment.json"
MODEL_ROOT_ALIGNMENT_SCHEMA_VERSION: Final = 1
# 稳定错误码：路由与启动口都按 code 判，不按 HTTP 状态猜。
MODELS_DIRECTORY_UNAVAILABLE_CODE: Final = "models-directory-unavailable"
MODELS_ROOT_UNAVAILABLE_CODE: Final = "models-root-unavailable"
ERROR_OPERATION_IN_PROGRESS_CODE: Final = "operation-in-progress"
ACTIVE_DIRECTORY_NETWORK_UNSUPPORTED_CODE: Final = "active-directory-network-unsupported"
ACTIVE_DIRECTORY_CREATE_FAILED_CODE: Final = "active-directory-create-failed"
ACTIVE_DIRECTORY_NOT_WRITABLE_CODE: Final = "active-directory-not-writable"
ACTIVE_DIRECTORY_COMMIT_FAILED_CODE: Final = "active-directory-commit-failed"
# 18 个模型类别 → 相对 models/ 的子目录。
# 另加策展 FlashVSR 权重目录：它只是模型类别，绝不等于开放 custom_nodes 代码侧载。
# 值里的 `\n` 表示「一个类别对应多个子目录」，写 YAML 时保留这一形状。
LOCAL_MODEL_SUBDIRS: Final = MappingProxyType(
    {
        "checkpoints": "models/checkpoints/",
        "configs": "models/configs/",
        "loras": "models/loras/",
        "vae": "models/vae/",
        "text_encoders": "models/text_encoders/\nmodels/clip/",
        "diffusion_models": "models/unet/\nmodels/diffusion_models/",
        "clip_vision": "models/clip_vision/",
        "style_models": "models/style_models/",
        "embeddings": "models/embeddings/",
        "diffusers": "models/diffusers/",
        "vae_approx": "models/vae_approx/",
        "controlnet": "models/controlnet/\nmodels/t2i_adapter/",
        "gligen": "models/gligen/",
        "upscale_models": "models/upscale_models/",
        "hypernetworks": "models/hypernetworks/",
        "photomaker": "models/photomaker/",
        "model_patches": "models/model_patches/",
        "audio_encoders": "models/audio_encoders/",
        "FlashVSR": "models/FlashVSR/",
    }
)

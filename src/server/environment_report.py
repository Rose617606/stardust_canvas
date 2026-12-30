r"""首次启动环境自检 —— **机器可读的「现在缺什么」**（定案「做」）。

使用形态＝「agent ＋ 安装文档」：文档讲怎么装，本文件让程序/agent 知道缺什么；每格
`hint`＝能直接执行的指路（去哪装、装完要不要重启），不是教程。**本文件不是闸**：
只列出、不拦截；既有的「本地轨响亮拒绝」一行未动（本文件在拒绝路径之前补观测值）。

判据与证据：
- `comfyui`：`GET {base_url}/system_stats` 2 秒内回 2xx JSON（同一判据也用于
  `ensureBackend` 的探活）。
- `gpu`：ComfyUI `devices[]` 有 CUDA 设备；不可达时退回本机 `nvidia-smi`
  （输出按 `name, driver_version, memory.total` 三列 CSV 解析，timeout 10s）。
- `vram`：最大 `vram_total` ≥ 24 GB。证据：H3 10 秒档峰值 24.92 GB
  （未闭合清单 A9 段的记录）、4090 24G 峰值 23.8/24G
  （视频模型升级架构决策记录）、Qwen-Image-Edit 约 21.2 GB
  （未闭合清单）⇒ 24 GB 是**核对最低可用档**，不是新拍的数。
- `ffmpeg`：四档解析（env → 包内 vendor → PATH）到盘上存在的文件；只查不改。

四个探针各自 try/except：一项坏不拖塌另外三项。全部是同步 I/O 重活 ⇒ 本模块函数同步，
路由层必须 `asyncio.to_thread`。

## 脱敏边界（B65 R3）

- `base_url` 在出网体与诊断包里一律去 userinfo／query／fragment（`redact_base_url`），
  解析不了就整段隐藏；
- 日志与错误文本里的 URL、无 scheme 的 `user:pass@host`、UNC 前缀在写入前脱敏
  （`redact_urls_in_text`）；异常日志不再带原始 `exc_info`（改 `stack_info`）——
  日志过滤器明写不洗 traceback，原始异常末行会把凭据带进文件链；
- `ffmpeg`/`ffprobe` 的**本地路径按原样上报**：它是本机排障要看的“解析到哪一个 exe”。
  实际出口是 `manifest.environment` 与 `GET /api/environment` body——`diagnostics` 的
  `config.json` 白名单**不含** `FFMPEG_PATH`/`FFPROBE_PATH`；前端上屏前另有
  `redactDiagnosticValue` 遮路径。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeVar
from urllib.parse import urlsplit, urlunsplit

import httpx

# 只借这一条判据（env → 包内 vendor → PATH），不重写：两份会漂——自检绿、真调用报 FFMPEG_UNAVAILABLE。
from canvas.ffmpeg_tools import configured_path
from canvas.value_semantics import trim_text
# 托管实例的监听地址是单一事实源（`comfyui_backend/constants.py`）：提示文案不许再写
# 第二份端口/主机字面量——写死过 6006，而程序实际只监听 `MANAGED_BACKEND_PORT`（P-362）。
from comfyui_backend.constants import MANAGED_BACKEND_LISTEN_HOST, MANAGED_BACKEND_PORT
# 同一个基址三级兜底（跨模块用私有名是本仓既有做法，同款见 `src/server/routers/thumbnail.py`）。
from engines.comfyui_client import BASE_URL_ENV_VAR, _resolve_base_url
from engines.proxy_policy import build_proxy_mounts, resolve_proxy_settings, resolve_tls_verify
logger = logging.getLogger(__name__)

ENDPOINT_SYSTEM_STATS: Final = "/system_stats"
COMFYUI_PROBE_TIMEOUT_SECONDS: Final = 2.0
NVIDIA_SMI_TIMEOUT_SECONDS: Final = 10
LOCAL_TRACK_MIN_VRAM_GB: Final = 24  # 证据见模块头；换线只改这一处
MIB_PER_GIB: Final = 1024
BYTES_PER_MIB: Final = 1024 * 1024
SOURCE_COMFYUI: Final = "comfyui"
SOURCE_NVIDIA_SMI: Final = "nvidia-smi"
TOOL_FFMPEG: Final = "ffmpeg"
TOOL_FFPROBE: Final = "ffprobe"
_MEMORY_PREFIX: Final = re.compile(r"^\s*(\d+)")  # 历史版本可能在数字后带 `MiB`；`[N/A]` 落 None
_CREATION_FLAGS: Final = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# 默认兜底（env 未配置）：不展示试连地址——6006 是 `DEFAULT_BASE_URL` 兜底、不是用户
# 配置的地址；托管实例实际在 18188，两个端口同屏会自相矛盾（P-362 复核）。
COMFYUI_DEFAULT_HINT_TEMPLATE: Final = (
    "ComfyUI 没响应：本地运行时未启动。"
    "① 在「环境」页的「运行环境」里点「启动」——程序自带的 ComfyUI 只监听 {managed_host}:{managed_port}，"
    "没装过就先点「安装运行环境」；"
    "② 如果用另一台机器上的 ComfyUI，把环境变量 COMFYUI_BASE_URL 设成它的地址，改完重启本程序；"
    "只启动 ComfyUI 不用重启本程序。"
)
# 用户显式配置了 COMFYUI_BASE_URL（外部/云卡）：只谈用户配的那个地址，不引入托管 18188（P-362 复核）。
COMFYUI_EXTERNAL_HINT_TEMPLATE: Final = (
    "ComfyUI 没响应（试的是 {base_url}/system_stats）："
    "① 确认那台机器上的 ComfyUI 已启动、地址和端口没写错；"
    "② 改过地址要重启本程序；只启动 ComfyUI 不用重启本程序。"
)
GPU_HINT: Final = "没发现 NVIDIA 显卡：本地轨要求 ComfyUI 跑在 NVIDIA 卡上。① 本机有卡：装/更新 NVIDIA 驱动（https://www.nvidia.cn/drivers/），装完重启电脑；② 用云卡：本机不需要显卡，在租的显卡机上启动 ComfyUI，并把 COMFYUI_BASE_URL 指过去（改完重启本程序）。"
VRAM_HINT_TEMPLATE: Final = "显存 {total_gb} GB，低于本地轨要求 {required_gb} GB：① 换显存 ≥{required_gb} GB 的 NVIDIA 卡（RTX 4090 24GB / RTX 5090 32GB）；② 或用云卡跑 ComfyUI，把 COMFYUI_BASE_URL 指过去（改完重启本程序）。"
VRAM_UNKNOWN_HINT: Final = "拿不到显存总量：确认 ComfyUI 的 /system_stats 能返回 devices（或本机 nvidia-smi 可用），然后重启本程序。"
FFMPEG_HINT_TEMPLATE: Final = "没找到 {missing}：三条路任选其一——① 设环境变量 FFMPEG_PATH / FFPROBE_PATH 指向两个 exe 的完整路径；② 把 ffmpeg.exe 和 ffprobe.exe 放到程序旁边的 vendor/ffmpeg 目录；③ 安装 ffmpeg 并把它加进 PATH。改完重启本程序。"

# 文本里的 URL（日志/错误文本）：RedactionFilter 只洗 `sk-`/`Bearer`/`key=…`，**不洗
# URL 里的 userinfo 与 query**——那两处最容易夹凭据，所以本模块自己再过一遍。
_URL_IN_TEXT_PATTERN: Final = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://[^\s'\"<>()]+")
# 无 scheme 的 userinfo（`alice:hunter2@host:6006`）：保留主机，去掉凭据。
_BARE_USERINFO_PATTERN: Final = re.compile(
    r"(?<![A-Za-z0-9._~%+-])([A-Za-z0-9._~%+-]+):([^\s@/]+)@([A-Za-z0-9.\[\]:-]+)"
)
# UNC 前缀（`\\server\share`）：主机/共享名可能是机器名或用户名，整段遮。
_UNC_PREFIX_PATTERN: Final = re.compile(r"\\\\[^\\\s]+\\[^\\\s]+")
# 键值形态的凭据（`token: SECRET` / `password=xxx` / `"api_key":"..."`）：日志过滤器只在
# 落盘那一层洗 `key=…`，诊断包 manifest 与出网体不过那层，所以这里补同一口径。
# 键名集覆盖 OAuth 组合键（`client_secret` / `access_token` / `refresh_token`）——
# 单个 `secret`/`token` 在 `_` 后没有词边界，必须整名列出。
_CREDENTIAL_KV_PATTERN: Final = re.compile(
    r"(?i)\b(token|password|passwd|secret|client[_-]?secret|access[_-]?token|"
    r"refresh[_-]?token|api[_-]?key|access[_-]?key|key)\b"
    r"(\"?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
# `authorization: Bearer <x>` 的值含空格，要整段遮（到行尾/逗号/分号为止）。
_AUTHORIZATION_PATTERN: Final = re.compile(
    r"(?i)\b(authorization)\b(\s*[:=]\s*)([^\r\n,;]+)"
)
URL_REDACTED_FALLBACK: Final = "（地址已隐藏）"


def redact_base_url(url: str) -> str:
    """把基址脱敏成 `scheme://host[:port]/path`：去 userinfo、query、fragment。

    Why 只留 scheme/host/port/path：userinfo 与 query 是凭据最常出现的位置
    （`http://user:pass@host`、`?token=…`）；而"试的是哪台机器的哪个前缀"正是排障
    要看的那一条。解析不了（非法端口、缺 scheme/host）就整段隐藏——宁可少一条线索，
    不漏一个凭据。
    """
    text = trim_text(url)
    if not text:
        return URL_REDACTED_FALLBACK
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        return URL_REDACTED_FALLBACK
    host = parts.hostname
    if not parts.scheme or not host:
        return URL_REDACTED_FALLBACK
    if ":" in host:  # IPv6 字面量回填时方括号要补回来，否则拼出的 URL 不合法
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def _mask_credential_value(match: re.Match[str]) -> str:
    """`token: SECRET` / `"api_key":"sk-…"` → 值换成 `***`（引号形态原样保留）。"""
    value = match.group(3)
    quote = value[0] if value[:1] in ('"', "'") and value[-1:] == value[:1] else ""
    masked = f"{quote}***{quote}" if quote else "***"
    return f"{match.group(1)}{match.group(2)}{masked}"


def redact_urls_in_text(text: str) -> str:
    """把一段日志/错误文本里的地址与凭据类内容脱敏（其余文本原样保留）。

    四种形态：带 scheme 的 URL → `redact_base_url`；无 scheme 的 `user:pass@host`
    → 只留 host；UNC 前缀 `\\\\server\\share` → `\\\\…`；键值凭据
    （`token: …` / `password=…` / `"api_key":"…"`）→ 值换 `***`。
    """
    redacted = _URL_IN_TEXT_PATTERN.sub(lambda match: redact_base_url(match.group(0)), text)
    redacted = _BARE_USERINFO_PATTERN.sub(lambda match: match.group(3), redacted)
    redacted = _UNC_PREFIX_PATTERN.sub(r"\\\\…", redacted)
    redacted = _AUTHORIZATION_PATTERN.sub(
        lambda match: f"{match.group(1)}{match.group(2)}***", redacted
    )
    return _CREDENTIAL_KV_PATTERN.sub(_mask_credential_value, redacted)


def describe_error(error: BaseException) -> str:
    """异常 → 一行可入日志/出网的文本：类型名 ＋ 脱敏后的错误文本。

    Why 不直接 `exc_info=True`：traceback 末行是原始异常 message，而日志过滤器明写
    **不洗 `exc_info`**（`logging_setup.py`）——URL 里的 userinfo/query 会原样落盘。
    调用方改用 `stack_info=True`：保留调用栈（谁触发了这一格），异常文本只走这一行。
    """
    return f"{type(error).__name__}: {redact_urls_in_text(str(error))}"


@dataclass(frozen=True)
class GpuDeviceInfo:
    """一张卡的可上报事实；`source` 说明观测值来自远端 ComfyUI 还是本机。"""

    name: str
    cuda: bool = True
    driver_version: str | None = None
    vram_mb: int | None = None
    source: str = SOURCE_NVIDIA_SMI


@dataclass(frozen=True)
class ComfyUIProbeResult:
    ok: bool
    base_url: str
    version: str | None = None
    devices: tuple[GpuDeviceInfo, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class GpuProbeResult:
    ok: bool
    devices: tuple[GpuDeviceInfo, ...] = ()
    error: str | None = None


@dataclass(frozen=True)
class FfmpegProbeResult:
    ok: bool
    ffmpeg_path: str | None = None
    ffprobe_path: str | None = None
    missing: tuple[str, ...] = ()
    error: str | None = None


def parse_nvidia_smi_output(output: str) -> tuple[GpuDeviceInfo, ...]:
    """`name, driver_version, memory.total` 三列 CSV → 设备表；坏行跳过并留痕。"""
    devices: list[GpuDeviceInfo] = []
    for line in output.splitlines():
        if not trim_text(line):
            continue
        parts = [trim_text(part) for part in trim_text(line).split(",", 2)]
        if len(parts) < 3 or not parts[0]:
            logger.warning("环境自检：nvidia-smi 有一行解析不了，已跳过：%r", line)
            continue
        name, driver, memory_text = parts
        match = _MEMORY_PREFIX.match(memory_text)
        devices.append(
            GpuDeviceInfo(
                name=name,
                cuda=True,
                driver_version=None if driver in ("", "[N/A]") else driver,
                vram_mb=int(match.group(1)) if match else None,
                source=SOURCE_NVIDIA_SMI,
            )
        )
    return tuple(devices)


def parse_system_stats(payload: Mapping[str, Any], *, base_url: str) -> ComfyUIProbeResult:
    """ComfyUI `/system_stats` → 探针结果（`vram_total` 是字节，换成 MiB）。

    `type != "cuda"` 的设备照实保留但 `cuda=False`——GPU 那一格不许把 CPU 当显卡。
    """
    devices_raw = payload.get("devices")
    if not isinstance(devices_raw, list):
        return ComfyUIProbeResult(ok=False, base_url=base_url, error="ComfyUI 的 /system_stats 里没有 devices 列表")
    version: str | None = None
    system_raw = payload.get("system")
    if isinstance(system_raw, Mapping):
        raw_version = system_raw.get("comfyui_version")
        if isinstance(raw_version, str) and raw_version:
            version = raw_version
    devices: list[GpuDeviceInfo] = []
    for entry in devices_raw:
        if not isinstance(entry, Mapping):
            logger.warning("环境自检：system_stats.devices 里有一条不是对象，已跳过：%r", entry)
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            continue
        raw_vram = entry.get("vram_total")
        vram_ok = isinstance(raw_vram, (int, float)) and not isinstance(raw_vram, bool) and raw_vram > 0
        devices.append(
            GpuDeviceInfo(
                name=name,
                cuda=entry.get("type") == "cuda" or "nvidia" in name.lower(),
                vram_mb=int(raw_vram // BYTES_PER_MIB) if vram_ok else None,
                source=SOURCE_COMFYUI,
            )
        )
    return ComfyUIProbeResult(ok=True, base_url=base_url, version=version, devices=tuple(devices))


def probe_comfyui(base_url: str | None = None, *, http: httpx.Client | None = None) -> ComfyUIProbeResult:
    """`GET {base_url}/system_stats`（2 秒）；`http` 是测试注入点，注入的不归本函数关。"""
    resolved = _resolve_base_url(base_url)
    owns_client = http is None
    client = http
    try:
        if client is None:
            verify = resolve_tls_verify()
            client = httpx.Client(
                timeout=COMFYUI_PROBE_TIMEOUT_SECONDS, trust_env=False, verify=verify,
                mounts=build_proxy_mounts(resolve_proxy_settings(), verify=verify),
            )
        response = client.get(f"{resolved}{ENDPOINT_SYSTEM_STATS}")
        if not response.is_success:
            return ComfyUIProbeResult(ok=False, base_url=resolved, error=f"ComfyUI 回了 HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            return ComfyUIProbeResult(ok=False, base_url=resolved, error="ComfyUI 的 /system_stats 不是 JSON")
        if not isinstance(payload, Mapping):
            return ComfyUIProbeResult(ok=False, base_url=resolved, error="ComfyUI 的 /system_stats 不是 JSON 对象")
        return parse_system_stats(payload, base_url=resolved)
    except httpx.ConnectError:
        return ComfyUIProbeResult(ok=False, base_url=resolved, error="连不上（地址不对或 ComfyUI 没启动）")
    except httpx.TimeoutException:
        return ComfyUIProbeResult(ok=False, base_url=resolved, error=f"超时（{COMFYUI_PROBE_TIMEOUT_SECONDS:g} 秒内没有回应）")
    except Exception as error:  # noqa: BLE001 —— 探针不许把自检打崩
        logger.warning("环境自检：ComfyUI 探针失败（%s）", describe_error(error), stack_info=True)
        return ComfyUIProbeResult(ok=False, base_url=resolved, error=f"探测失败（{type(error).__name__}）")
    finally:
        if owns_client and client is not None:
            client.close()


def probe_nvidia_smi() -> GpuProbeResult:
    """本机 `nvidia-smi`（timeout 10s）——ComfyUI 不可达或没报显卡时的第二证人。"""
    command = ("nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits")
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True,
            timeout=NVIDIA_SMI_TIMEOUT_SECONDS, check=False, creationflags=_CREATION_FLAGS,
        )
    except FileNotFoundError:
        return GpuProbeResult(ok=False, error="没找到 nvidia-smi（本机没有 NVIDIA 驱动或显卡）")
    except subprocess.TimeoutExpired:
        return GpuProbeResult(ok=False, error=f"nvidia-smi 超过 {NVIDIA_SMI_TIMEOUT_SECONDS} 秒没有回应")
    except OSError as error:
        logger.warning("环境自检：nvidia-smi 起不来（%s）", describe_error(error), stack_info=True)
        return GpuProbeResult(ok=False, error=f"nvidia-smi 起不来（{type(error).__name__}）")
    if completed.returncode != 0:
        stderr = trim_text(completed.stderr or "")
        detail = f"nvidia-smi 退出码 {completed.returncode}"
        if stderr:
            detail += f"：{stderr.splitlines()[0]}"
        return GpuProbeResult(ok=False, error=detail)
    devices = parse_nvidia_smi_output(completed.stdout)
    if not devices:
        return GpuProbeResult(ok=False, error="nvidia-smi 没有报告任何显卡")
    return GpuProbeResult(ok=True, devices=devices)


def probe_ffmpeg() -> FfmpegProbeResult:
    """`ffmpeg`/`ffprobe` 能否按既有四档解析到**盘上存在**的文件（只查不改）。"""
    paths: dict[str, str] = {}
    missing: list[str] = []
    invalid: dict[str, str] = {}
    for tool in (TOOL_FFMPEG, TOOL_FFPROBE):
        try:
            path = configured_path(tool)
        except Exception as error:  # noqa: BLE001 —— 单件失败不拖累另一件
            logger.warning("环境自检：解析 %s 失败（%s）", tool, describe_error(error), stack_info=True)
            path = None
        if path is None:
            missing.append(tool)
        elif not _executable_available(path):
            missing.append(tool)
            invalid[tool] = path
        else:
            paths[tool] = path
    if missing:
        detail = "没找到 " + "、".join(missing)
        if invalid:
            detail += "（配置的路径不存在：" + "；".join(
                f"{tool}={path}" for tool, path in invalid.items()
            ) + "）"
        return FfmpegProbeResult(
            ok=False, ffmpeg_path=paths.get(TOOL_FFMPEG), ffprobe_path=paths.get(TOOL_FFPROBE),
            missing=tuple(missing), error=detail,
        )
    return FfmpegProbeResult(ok=True, ffmpeg_path=paths[TOOL_FFMPEG], ffprobe_path=paths[TOOL_FFPROBE])


def _executable_available(path: str) -> bool:
    """绝对/带分隔符的路径看盘，裸名看 PATH（`FFMPEG_PATH=ffmpeg` 是显式选择）。"""
    candidate = Path(path)
    has_separator = os.sep in path or (os.altsep is not None and os.altsep in path)
    if candidate.is_absolute() or has_separator:
        return candidate.is_file()
    return shutil.which(path) is not None


ProbeResultT = TypeVar("ProbeResultT")


def _run_probe(probe: Callable[[], ProbeResultT], failed: Callable[[str], ProbeResultT]) -> ProbeResultT:
    """跑一个探针；它自己炸了也只影响这一格（判据「每项独立触发」的代码面）。"""
    try:
        return probe()
    except Exception as error:  # noqa: BLE001 —— 一格炸不许带塌另外三格
        redacted = describe_error(error)
        logger.warning("环境自检：一个探针抛了未预期异常（%s）", redacted, stack_info=True)
        return failed(redacted)


def build_environment_report(
    *,
    comfyui_probe: Callable[[], ComfyUIProbeResult] | None = None,
    nvidia_smi_probe: Callable[[], GpuProbeResult] | None = None,
    ffmpeg_probe: Callable[[], FfmpegProbeResult] | None = None,
) -> dict[str, Any]:
    """跑四个探针 → 四格结果（同步；路由层必须 `asyncio.to_thread` 包着调）。"""
    comfyui_result = _run_probe(
        comfyui_probe or probe_comfyui,
        lambda error: ComfyUIProbeResult(ok=False, base_url=_resolve_base_url(None), error=f"探测失败：{error}"),
    )
    nvidia_result = _run_probe(
        nvidia_smi_probe or probe_nvidia_smi,
        lambda error: GpuProbeResult(ok=False, error=f"探测失败：{error}"),
    )
    ffmpeg_result = _run_probe(
        ffmpeg_probe or probe_ffmpeg,
        lambda error: FfmpegProbeResult(ok=False, error=f"探测失败：{error}"),
    )
    comfyui_item = _comfyui_item(
        comfyui_result,
        base_url_configured=_comfyui_base_url_is_explicitly_configured(),
    )
    devices = _selected_devices(comfyui_result, nvidia_result)
    gpu_item = _gpu_item(devices, comfyui_result, nvidia_result)
    vram_item = _vram_item(devices)
    ffmpeg_item = _ffmpeg_item(ffmpeg_result)
    return {
        "ok": all(item["ok"] for item in (comfyui_item, gpu_item, vram_item, ffmpeg_item)),
        "comfyui": comfyui_item, "gpu": gpu_item, "vram": vram_item, "ffmpeg": ffmpeg_item,
    }


def _selected_devices(
    comfyui_result: ComfyUIProbeResult, nvidia_result: GpuProbeResult
) -> tuple[GpuDeviceInfo, ...]:
    """执行机优先：ComfyUI 报的 CUDA 设备 > 本机 nvidia-smi 报的卡。"""
    comfyui_cuda = tuple(device for device in comfyui_result.devices if device.cuda)
    if comfyui_cuda:
        return comfyui_cuda
    return tuple(device for device in nvidia_result.devices if device.cuda)


def _comfyui_base_url_is_explicitly_configured() -> bool:
    """`COMFYUI_BASE_URL` 是否真的配了值（空串/纯空白按“没配”，与 `_resolve_base_url` 同口径）。

    Why 要分辨：没配时 `_resolve_base_url` 会回落到 `DEFAULT_BASE_URL=6006`，那是
    兜底常量、不是用户配置，不能当“我们试了哪里”写进指引——托管实例实际在
    18188，两个端口同屏会自相矛盾（P-362 复核）。
    """
    value = os.environ.get(BASE_URL_ENV_VAR)
    if value is None or value == "":
        return False
    return not value.isspace()


def _comfyui_item(result: ComfyUIProbeResult, *, base_url_configured: bool) -> dict[str, Any]:
    # Why 出口统一脱敏：这个 body 直出 HTTP（`GET /api/environment`）也被诊断包原样收进
    # manifest；env 里的 base_url 可能带 `user:pass@` 或 `?token=`，两处都不许见明文。
    base_url = redact_base_url(result.base_url)
    if result.ok:
        detail = f"已连接 ComfyUI {result.version}" if result.version else "已连接 ComfyUI"
        return {
            "ok": True, "base_url": base_url, "base_url_configured": base_url_configured,
            "detail": detail, "hint": None,
        }
    if base_url_configured:
        hint = COMFYUI_EXTERNAL_HINT_TEMPLATE.format(base_url=base_url)
    else:
        hint = COMFYUI_DEFAULT_HINT_TEMPLATE.format(
            managed_host=MANAGED_BACKEND_LISTEN_HOST,
            managed_port=MANAGED_BACKEND_PORT,
        )
    return {
        "ok": False, "base_url": base_url, "base_url_configured": base_url_configured,
        "detail": result.error or "连不上 ComfyUI", "hint": hint,
    }


def _gpu_item(
    devices: tuple[GpuDeviceInfo, ...],
    comfyui_result: ComfyUIProbeResult,
    nvidia_result: GpuProbeResult,
) -> dict[str, Any]:
    if devices:
        names = "、".join(dict.fromkeys(device.name for device in devices))
        driver = next((device.driver_version for device in devices if device.driver_version), None)
        suffix = f"（驱动 {driver}）" if driver else ("（ComfyUI 报告）" if devices[0].source == SOURCE_COMFYUI else "")
        return {"ok": True, "detail": names + suffix, "hint": None}
    if comfyui_result.ok and comfyui_result.devices:
        names = "、".join(dict.fromkeys(device.name for device in comfyui_result.devices if not device.cuda))
        detail = f"ComfyUI 报告的设备不是 NVIDIA CUDA：{names}"
    elif comfyui_result.ok:
        detail = "ComfyUI 没有报告任何显卡"
    else:
        detail = nvidia_result.error or "没有发现 NVIDIA 显卡"
    return {"ok": False, "detail": detail, "hint": GPU_HINT}


def _vram_item(devices: tuple[GpuDeviceInfo, ...]) -> dict[str, Any]:
    total_mb = max((device.vram_mb for device in devices if device.vram_mb is not None), default=None)
    if total_mb is None:
        return {
            "ok": False, "detail": "拿不到显存总量", "hint": VRAM_UNKNOWN_HINT,
            "total_gb": None, "required_gb": LOCAL_TRACK_MIN_VRAM_GB,
        }
    total_gb = round(total_mb / MIB_PER_GIB)  # 24GB 卡实报约 24,564 MiB（23.98 GiB），按 MiB 硬比会误杀
    ok = total_gb >= LOCAL_TRACK_MIN_VRAM_GB
    return {
        "ok": ok,
        "detail": f"{total_gb} GB（本地轨要求 ≥{LOCAL_TRACK_MIN_VRAM_GB} GB）",
        "hint": None if ok else VRAM_HINT_TEMPLATE.format(total_gb=total_gb, required_gb=LOCAL_TRACK_MIN_VRAM_GB),
        "total_gb": total_gb, "required_gb": LOCAL_TRACK_MIN_VRAM_GB,
    }


def _ffmpeg_item(result: FfmpegProbeResult) -> dict[str, Any]:
    if result.ok:
        return {
            "ok": True, "path": result.ffmpeg_path,
            "detail": f"ffmpeg: {result.ffmpeg_path}；ffprobe: {result.ffprobe_path}", "hint": None,
        }
    return {
        "ok": False, "path": result.ffmpeg_path,
        "detail": result.error or ("没找到 " + "、".join(result.missing)),
        "hint": FFMPEG_HINT_TEMPLATE.format(missing="、".join(result.missing) or "ffmpeg/ffprobe"),
    }

r"""`audio_meta` 的**本地 ffprobe** —— 工具进程内跑一次 `ffprobe -show_format`。

## 为什么是一个进程内件（不走路由）

`audio_meta` 就是**在 MCP 工具进程里** `execFile(FFPROBE_PATH, …)`——它跟画布网关
没关系，画布服务没起也答得出来。本包照同一个分工：这一件是工具侧的本地能力，
不是路由的代理。

## 为什么**不** import 画布侧的 `canvas/ffmpeg_tools.py`（那边有现成件）

`__init__.py` 的「零接触隔离」是**本包的硬约束**：`mcp_server` 不 import `server/`；
对 `canvas/` 只取无运行时状态的叶子语义模块（如 `value_semantics`）——画布路由面/
运行时仍零接触。`canvas/ffmpeg_tools.py` 带着
`canvas.async_semaphore`、`vendor/ffmpeg` 相对路径、以及一整套作业门（并发上限那一族
——那是**服务端**的排队纪律，工具进程里没有第二个调用方要排队）。所以这里**重新实现**
那一小段"找到可执行文件并跑一次"（解析档位与 `ffmpeg_tools.py` 的四档一致），
差异已记录：**不排队**（无作业门）。

## 四档兜底（用户定案；与 `canvas/ffmpeg_tools.py` 的 `configured_path` 同形）

1. 环境变量 `FFPROBE_PATH`；
2. 包内那份 `<exe 目录>/vendor/ffmpeg/ffprobe[.exe]`（打包产物；源码树里是
   `<仓根>/vendor/ffmpeg/`）；
3. 系统 `PATH`（`shutil.which("ffprobe")`）；
4. 三档都没有 ⇒ `AudioProbeError`，句子里点名三条修法（设 env／放进包内／装到 PATH）。

⚠️ 出厂位置按**本文件**解析（并额外认 exe 旁边的打包布局），不读 cwd——理由与
`ffmpeg_tools.py` 同一条：工具的工作目录由调用它的 agent 客户端给，不是本仓。

## 事件循环纪律

只用 `asyncio.create_subprocess_exec`（异步）+ `asyncio.wait_for`（超时），**没有**
同步阻塞调用（工程规范第 1 条）。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from canvas.value_semantics import trim_text

# 环境变量名与画布侧 `canvas/ffmpeg_tools.py` 的 `ENV_FFPROBE_PATH` 同名。
ENV_FFPROBE_PATH: Final = "FFPROBE_PATH"

# 随包那份的位置（`canvas/ffmpeg_tools.py` 的 `VENDOR_DIR` 同一公式，从 `src/mcp_server/` 数两级）。
VENDOR_SUBDIR: Final = Path("vendor") / "ffmpeg"
VENDOR_DIR: Final = Path(__file__).resolve().parents[2] / VENDOR_SUBDIR
FFPROBE_BASENAME: Final = "ffprobe"
EXECUTABLE_SUFFIX: Final = ".exe" if sys.platform == "win32" else ""

# 超时（与 `canvas/ffmpeg_tools.py` 的 `FFPROBE_TIMEOUT_MS` 同值）。
FFPROBE_TIMEOUT_MS: Final = 10_000

# 探测用的五个参数：安静、JSON 输出、只取 format 段。
FFPROBE_FORMAT_ARGS: Final = ("-v", "quiet", "-print_format", "json", "-show_format")

# 错误文案的统一前缀（工具失败文本以它开头）。
ERROR_PREFIX: Final = "获取音频元数据失败："


@dataclass(frozen=True)
class AudioMetadata:
    """`audio_meta` 的四个出网格。"""

    duration: float
    format_name: str | None = None
    size: int | None = None
    bit_rate: int | None = None

    def to_body(self) -> dict[str, Any]:
        """出网体：**条件键**（`...fmt.format_name ? {…} : {}`）——缺了就不出现。"""
        body: dict[str, Any] = {"duration": self.duration}
        if self.format_name is not None:
            body["format_name"] = self.format_name
        if self.size is not None:
            body["size"] = self.size
        if self.bit_rate is not None:
            body["bit_rate"] = self.bit_rate
        return body


class AudioProbeError(RuntimeError):
    """探测失败（没配／找不到／超时／非零退出／体不是 JSON）。

    文案一律带 `ERROR_PREFIX`，调用方把它原样作为工具的失败文本——
    **不在这里分格**（工具面只有"成不成"两格）。
    """


# 三档都没有时给 agent 的那一句（不许回裸名让 spawn 去猜）。
FFPROBE_NOT_FOUND_TEMPLATE: Final = (
    "ffprobe was not found. Fix any one of these: (1) set {env_name} to the full path "
    "of the ffprobe executable; (2) put ffprobe{suffix} in the bundled vendor/ffmpeg "
    "folder next to the application (looked in: {searched}); (3) install ffprobe and "
    "make sure it is on PATH."
)


def _executable_dir() -> Path:
    """本进程可执行文件所在目录（打包产物里 `vendor/ffmpeg` 就在 exe 旁边）。"""
    return Path(sys.executable).resolve().parent


def bundled_dirs() -> tuple[Path, ...]:
    """随包那份可能出现的位置（优先级顺序；与 `canvas/ffmpeg_tools.py` 同形）。

    本包**不 import** 画布路由面/运行时（零接触隔离；canvas 侧只取 `value_semantics`
    这类无状态叶模块），而 `ffmpeg_tools.py` 带运行时状态，所以这是有意的第二份实现；
    两份的顺序与落点必须一致，否则"网关能用、audio_meta 找不到"。
    """
    module_dir = Path(__file__).resolve().parent
    candidates = (
        _executable_dir() / VENDOR_SUBDIR,
        VENDOR_DIR,
        module_dir.parent / VENDOR_SUBDIR,
    )
    return tuple(dict.fromkeys(candidates))


def path_on_system() -> str | None:
    """系统 PATH 上找 ffprobe（第三档）；找不到回 `None`。"""
    return shutil.which(FFPROBE_BASENAME)


def ffprobe_executable() -> str:
    """四档解析 ffprobe：env → 包内 vendor → 系统 PATH → 人话报错。

    用户定案（随包 ＋ 程序按索引找）。找不到时抛 `AudioProbeError`
    并点名三条路——调用处（`audio_meta` 工具）把它原样作为失败文本。
    """
    configured = os.environ.get(ENV_FFPROBE_PATH)
    if configured:
        return configured
    for directory in bundled_dirs():
        candidate = directory / f"{FFPROBE_BASENAME}{EXECUTABLE_SUFFIX}"
        if candidate.is_file():
            return str(candidate)
    on_path = path_on_system()
    if on_path is not None:
        return on_path
    raise AudioProbeError(
        ERROR_PREFIX
        + FFPROBE_NOT_FOUND_TEMPLATE.format(
            env_name=ENV_FFPROBE_PATH,
            suffix=EXECUTABLE_SUFFIX,
            searched=", ".join(str(directory) for directory in bundled_dirs()),
        )
    )


async def probe_audio_metadata(
    audio_path: str, *, timeout_ms: int = FFPROBE_TIMEOUT_MS
) -> AudioMetadata:
    """跑一次 ffprobe 取 `format` 那一段。

    四条防御（工程规范第 5/6/7 条）：空路径当场拒；执行文件找不到 ⇒ 可读句；
    超时 ⇒ 杀掉并等它退出（不留僵尸）；非 JSON / 缺 `format` ⇒ 可读句，不静默
    给一份"0 秒"的假元数据。
    """
    if not isinstance(audio_path, str) or trim_text(audio_path) == "":
        raise AudioProbeError(f"{ERROR_PREFIX}audio_path 是必填参数")

    # Why 挪线程：解析要 `is_file()` 探包内候选并扫 PATH（同步盘调用）；
    # 本函数在 MCP 工具的事件循环里被 await，慢盘会把整条循环卡住。
    executable = await asyncio.to_thread(ffprobe_executable)
    argv = [*FFPROBE_FORMAT_ARGS, audio_path]
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except (FileNotFoundError, OSError) as error:
        raise AudioProbeError(
            f"{ERROR_PREFIX}未找到 ffprobe：{executable!r}（{error}）。"
            "请设置 FFPROBE_PATH 或随包提供 vendor/ffmpeg。"
        ) from error

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(), timeout=timeout_ms / 1000
        )
    except asyncio.TimeoutError as error:
        process.kill()
        # Why 必须 wait：kill() 只是发信号，不等它退出就会留下未回收的子进程。
        await process.wait()
        raise AudioProbeError(
            f"{ERROR_PREFIX}ffprobe 超时（{timeout_ms}ms 内未返回）"
        ) from error

    stderr = trim_text(stderr_bytes.decode("utf-8", errors="replace"))
    if process.returncode != 0:
        raise AudioProbeError(
            f"{ERROR_PREFIX}ffprobe 退出码 {process.returncode}：{stderr}"
        )
    return parse_probe_output(stdout_bytes.decode("utf-8", errors="replace"))


def parse_probe_output(stdout: str) -> AudioMetadata:
    """ffprobe 的 JSON → `AudioMetadata`。

    - `duration`：`Number.parseFloat(fmt.duration ?? "0")`——解析不出来时 JS 给 `NaN`
      （JSON 里会变成 `null`）；本实现**给 `0.0`** 并在这里实话说清（差一格已记录在案）。
    - `size` / `bit_rate`：`Number.parseInt(x, 10)`——非数字串给 `NaN`；本实现跳过该键。
    """
    try:
        info: Any = json.loads(stdout)
    except (ValueError, RecursionError) as error:
        raise AudioProbeError(f"{ERROR_PREFIX}ffprobe 输出不是 JSON：{error}") from error
    if not isinstance(info, dict):
        raise AudioProbeError(f"{ERROR_PREFIX}ffprobe 输出不是 JSON 对象")
    raw_format = info.get("format")
    fmt: dict[str, Any] = raw_format if isinstance(raw_format, dict) else {}

    duration = _parse_float(fmt.get("duration"))
    if duration is None:
        # `?? "0"` 只挡"缺键/串"；给了但解析不出来时 JS 得 NaN。本实现统一 0.0。
        duration = 0.0
    return AudioMetadata(
        duration=duration,
        format_name=_non_empty_text(fmt.get("format_name")),
        size=_parse_int(fmt.get("size")),
        bit_rate=_parse_int(fmt.get("bit_rate")),
    )


def _parse_float(value: Any) -> float | None:
    """`Number.parseFloat` 的对应物（字符串里取前缀数字；收不了回 `None`）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    stripped = trim_text(value)
    if stripped == "":
        return None
    # 与 `parseFloat` 同解的前缀遍历（不引正则：只认十进制与小数点/正负号）。
    index = 0
    if stripped[0] in "+-":
        index = 1
    while index < len(stripped) and (stripped[index].isdigit() or stripped[index] == "."):
        index += 1
    try:
        return float(stripped[:index]) if index > 0 and stripped[:index] not in ("+", "-", ".") else None
    except ValueError:
        return None


def _parse_int(value: Any) -> int | None:
    """`Number.parseInt(x, 10)` 的对应物（收不了回 `None` ⇒ 键不出现）。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if not isinstance(value, str):
        return None
    stripped = trim_text(value)
    index = 0
    if stripped[:1] in ("+", "-"):
        index = 1
    start = index
    while index < len(stripped) and stripped[index].isdigit():
        index += 1
    if index == start:
        return None
    try:
        return int(stripped[:index])
    except ValueError:
        return None


def _non_empty_text(value: Any) -> str | None:
    """非空字符串才落键（空串按"没给"处置——`...fmt.format_name ? {…} : {}` 的真值判）。"""
    if isinstance(value, str) and value != "":
        return value
    return None


__all__ = [
    "AudioMetadata",
    "AudioProbeError",
    "ENV_FFPROBE_PATH",
    "ERROR_PREFIX",
    "FFPROBE_FORMAT_ARGS",
    "FFPROBE_TIMEOUT_MS",
    "VENDOR_DIR",
    "ffprobe_executable",
    "parse_probe_output",
    "probe_audio_metadata",
]

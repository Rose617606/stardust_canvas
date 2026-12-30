"""ffmpeg / ffprobe 接入层 —— 定位可执行文件 → 调用（带超时）→ 分类报错 → 返回结果。

**媒体 1/2/3/4 四条路由共用这一层**（缩略图、视频流、播放转码、音频波形/峰值）。
对外只暴露两样东西：一组 `run_*` 函数，和一套把失败分成五类的异常——
没配（`FfmpegNotConfiguredError`）、找不到（`FfmpegNotFoundError`）、
超时（`FfmpegTimeoutError`）、非零退出（`FfmpegFailedError`）、
环境不支持（`FfmpegError` 带 spawn 说明）。

## ★ 可执行文件的位置：**env 优先 → 随包那份 → 系统 PATH → 人话报错**，不猜、不静默

判据是"**配了就用配的那个值；没配就用随包那份；包内也没有才往系统 PATH 找；
三档都不可用才报错**"（⇒ 路由 500 + `FFMPEG_UNAVAILABLE`）。三条不许破：

1. **不猜路径**："猜"指的是**去别人的机器上找**——不扫 `C:\\Program Files`、
   不找安装目录、不找注册表、不看兄弟进程的路径。随包那份不算"猜"：
   `vendor/ffmpeg/` 是**我们自己钉死的目录**，随包发出去、位置由**本模块
   所在路径**推出（`Path(__file__).resolve()` 往上第三层 = 仓库根），
   **不读 cwd**——cwd 随"谁在哪个目录敲命令"而变，拿它定位等于让启动目录决定
   跑哪份二进制。系统 PATH 是第三档（包内与 env 都没有时用 `shutil.which`），
   命中结果显式可解释，同样不算猜。
2. **不静默失败**：没配 → `FfmpegNotConfiguredError`，句子里写清**怎么修**。
   "没配"的含义是**三档都没有**——env 没给值、`vendor/ffmpeg/` 那份不在盘上、
   PATH 上也找不到；句子点名三条路（设 env、把 exe 放进包内 `vendor/ffmpeg`、
   装到 PATH）。上层四条路由 500 + `FFMPEG_UNAVAILABLE`。
3. **配了就照用**：`FFMPEG_PATH=ffmpeg`（裸名）是被允许的——那是使用者**显式**选择
   走 PATH 查找，与"我们替他猜"是两回事。配了一个不存在的路径 → 报
   `ffmpeg 在 "…" 处找不到。请安装 ffmpeg，或设置 FFMPEG_PATH 环境变量。`
   "env 优先"是硬的：配了一个指到空处的路径**不回落**随包那份——回落会把
   "我明明配了、它却没用"变成一桩查不出来的事（同一条规矩：不许静默）。
   **"配没配"的判据 = 真值语义**：只有**没设**与**空串**算没配；
   `"   "`、`"﻿"` 这类**非空**串都算配了，而且**原样拿去当路径**（不 trim）。
   判据与理由见 `configured_path`。

> 开发期怎么配 = 设 `FFMPEG_PATH` / `FFPROBE_PATH` 环境变量指向任一 ffmpeg 发行版；
> 产品化怎么换 = 由设置面板把同一个值写进进程环境（或把这里换成读配置对象，
> 换的只是 `configured_path` 一处）。**代码里永远不出现那个安装目录**——随包那份
> 靠本模块所在路径算出来，不写字面路径。
>
> **解析顺序共四档（用户定案：随包 ＋ 程序按索引找）：**
> **用户显式 env > 包内 `vendor/ffmpeg` > 系统 `PATH` > 三档都没有时人话报错**。
> 打包脚本把 `vendor/ffmpeg`（两个 exe，约 158 MiB，体积用户已拍板）随包放到
> **exe 旁边**；`bundled_dirs()` 同时认源码树（开发期）与 Nuitka 虚拟 `__file__`
> 的两种布局。开发机想用别的发行版请自己设 env。
>
> **随包那份的构建**：`vendor/ffmpeg/` 里放 `ffmpeg.exe`（82,807,744 B）＋
> `ffprobe.exe`（82,678,208 B），版本行
> `ffmpeg version 6.1.1-essentials_build-www.gyan.dev`，**GPL 构建**
> （`--enable-gpl --enable-version3 --enable-libx264`）。转码那条路要 `libx264`，
> 换 LGPL 构建就做不了；**同一份 ffmpeg 是参数行为可复现的前提**，所以不许换。

## 两道通用作业门：`run_ffmpeg` / `run_ffprobe` 过门，另外三条路不过

两道门的配置在模块加载时建好，门本体懒建（`job_gate`）。按"要跑的是哪个工具"分流：

| 门 | 名字 | 并发（兜底/硬顶） | 队伍（兜底/硬顶） | 排队超时 |
|---|---|---|---|---|
| `ffmpegJobs` | `ffmpeg-jobs` | 2 / 4 | 16 / 64 | 30s |
| `ffprobeJobs` | `ffprobe-jobs` | 4 / 8 | 32 / 128 | 10s |

四个 env：`STARDUST_FFMPEG_MAX_CONCURRENT_JOBS` / `STARDUST_FFMPEG_MAX_QUEUED_JOBS` /
`STARDUST_FFPROBE_MAX_CONCURRENT_JOBS` / `STARDUST_FFPROBE_MAX_QUEUED_JOBS`。
超上限的行为分两层：先**排队等**（队首一放行就轮到）⇒ 队伍满了**当场拒**
（`AsyncSemaphoreQueueFullError`）⇒ 等过了排队超时也拒（`AsyncSemaphoreAcquireTimeoutError`）。
解析器与**缩略图**那两个不同（那边把 `<1` 夹到 1，这边 `<1` **回兜底**），
所以是两份实现、不是复用。

**哪几条路走门、哪几条不走**：

| 我们的出口 | 走门？ | 说明 |
|---|---|---|
| `run_ffmpeg` | ✅ ffmpeg 门 | 转码/重封装那条 |
| `run_ffprobe` | ✅ ffprobe 门 | 媒体信息探测那条 |
| `run_ffmpeg_unbounded` | ❌ | 缩略图与共享占位图的裸 spawn |
| `run_ffprobe_unbounded` | ❌ | 探时长的裸 spawn；启动那句 `-version` 也走这条 |
| `audio_peaks_service.run_ffmpeg_pcm` | ❌ | 另一条 spawn 路，收二进制 |

⚠️ **缩略图自己的那道门（`.stardust/.thumbnails` 的 `thumbnailJobs`，2/4 · 32/128 · 30s）
与这两道不是同一道**：缩略图在自己的门里排队，但**跑 ffmpeg 那一步不过通用门**。
所以通用门占满**不该影响**缩略图——这一条有牙咬着（`test_thumbnail_service.py`
的"通用门堵死_缩略图照样出真图"）。

## 出网可见的两句错误文案

| 场景 | 句子 |
|---|---|
| 文件不在（spawn `ENOENT`） | `ffmpeg 在 "<path>" 处找不到。请安装 ffmpeg，或设置 FFMPEG_PATH 环境变量。` |
| 退出码非 0 | `ffmpeg 退出码 <code>：<stderr>` |

⚠️ 第一句**只管到 ffmpeg**：`probe_duration` 把一切异常吞成 0.0，不向外出句；
`FfmpegNotFoundError` 对 ffprobe 也有一句同形的（`FFPROBE_PATH`），
只是探测时长这条路会把它吞掉。

## 实现上的几处取舍

1. **读环境变量的时机**：`configured_path` **每次调用读** env——测试要能改它，
   产品化后配置可能来自设置面板而非进程环境。副作用只出现在"进程活着的时候
   改 env"这一格：改完立刻生效。
2. **包内缺失时的回落**：包内没有就回落 PATH，PATH 也没有才报错
   （见上面的四档解析顺序）。
3. **超时是显式异常**：到点 `kill()` 并 `await proc.wait()` 收尸，抛
   `FfmpegTimeoutError`——不等就会在 Windows 上留下杀不干净的句柄。
4. **stderr 截断**到 `STDERR_BUDGET_CHARS`：一个坏文件能让 ffmpeg 吐几十 MB，
   全塞进异常/日志没有意义。
5. **两道门落在模块级单例**（`job_gate`），不是各服务实例的属性：本仓有三个服务类
   （缩略图/视频流/波形），每一处调用各自造门会变成"每条路一道门"，并发上限被
   乘起来。模块级单例保证一个进程只有一道门——这也是并发上限的可解释口径。
6. **门配置的读 env 时机**：**首次用到那道门**时读一次（`job_gate` 懒建）。
   同第 1 条：只在"进程活着的时候改 env"这一格有差别。
7. **信号只接到门这一侧**：`run_ffmpeg` / `run_ffprobe` 收 `abort_event` 并交给门
   （排队中被取消 ⇒ 撤出队伍并拒）；**执行侧那一半（跑起来之后 abort ⇒ 杀进程）
   没做**：本仓没有请求中断那条链（与 `video_stream_service` 那两支的记录同一条
   理由），单独实现只能配一套没有入口的测试——那正是"看起来覆盖了、其实没跑过"
   的那类假绿。
8. **路径分流按工具名**：`run_ffmpeg` / `run_ffprobe` 各走各的门，判据是**哪个
   工具**，不是可执行文件字符串。若按字符串比较，两个 env 配成同一个字符串时
   ffprobe 的调用会被送进 ffmpeg 门——那是一个配错的部署，不该由分流逻辑放大
   它的后果。所以这里按工具名分流。
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Sequence

# ⚠️ 这里不 import `trim_text`：判"配没配"只看真值，不看空白——空白串也算配了
# （见 `configured_path` 的 docstring），所以"用哪套 trim"这个问题在这一处不存在。
from canvas.async_semaphore import AsyncSemaphore

logger = logging.getLogger(__name__)

# ── 配置面：两个环境变量名 ──────────────────────────────────────────
ENV_FFMPEG_PATH: Final = "FFMPEG_PATH"
ENV_FFPROBE_PATH: Final = "FFPROBE_PATH"

TOOL_FFMPEG: Final = "ffmpeg"
TOOL_FFPROBE: Final = "ffprobe"

_ENV_NAMES: Final[dict[str, str]] = {
    TOOL_FFMPEG: ENV_FFMPEG_PATH,
    TOOL_FFPROBE: ENV_FFPROBE_PATH,
}

# ── 随包带的那份（`vendor/ffmpeg/`）：env 没配时的兜底（媒体四件批）──
#
# Why 与 `_ENV_NAMES` 摆在一起：两条路回答的是同一个问题（"这个工具的路径从哪来"），
# 读的时候要能一眼看全，免得后来人只看 `configured_path` 以为"没配就是没配"。
#
# **相对本模块**解析，不读 cwd：`.../src/canvas/ffmpeg_tools.py`
# 往上三层 ＝ 仓库根 ⇒ `vendor/ffmpeg/`（钉死的落点，见模块 docstring）。
VENDOR_SUBDIR: Final = Path("vendor") / "ffmpeg"
VENDOR_DIR: Final = Path(__file__).resolve().parents[2] / VENDOR_SUBDIR


def _executable_dir() -> Path:
    """本进程可执行文件所在目录。

    Why 单独一个函数：打包产物里 `vendor/ffmpeg` 就躺在 `canvas-gateway.exe` 旁边，
    而 Nuitka 的 `__file__` 是**按源码树层级拼的虚拟路径**（见 `packaging/README.md`
    的「布局规则」）——只按 `__file__` 往上数会落到 dist 的**上一级**。测试也要能
    把这一档指到临时目录，所以留一个缝。
    """
    return Path(sys.executable).resolve().parent


def bundled_dirs() -> tuple[Path, ...]:
    """随包那份可能出现的位置（按优先级；去重保序）。

    三档布局都是**真实存在过的**，不是猜：

    1. 打包产物：`<canvas-gateway.exe 所在目录>/vendor/ffmpeg`
       （`build_backend.ps1` 的 `--include-raw-dir=...=vendor/ffmpeg`）；
    2. 源码树：`<repo>/vendor/ffmpeg`（本模块 `parents[2]`）；
    3. Nuitka 虚拟 `__file__`：`<dist>/canvas/ffmpeg_tools.py` ⇒ 上一级 `<dist>`
       （历史布局；留着是为了旧产物与"dist 在上一层"的摆法也能命中）。
    """
    module_dir = Path(__file__).resolve().parent
    candidates = (
        _executable_dir() / VENDOR_SUBDIR,
        VENDOR_DIR,
        module_dir.parent / VENDOR_SUBDIR,
    )
    return tuple(dict.fromkeys(candidates))

# 随包那份是 **Windows 构建**（`ffmpeg.exe` / `ffprobe.exe`）。别的平台上这个
# 后缀拼出来的文件根本不在 ⇒ 包内那一档不命中，继续走系统 PATH；PATH 也没有才报错。
EXECUTABLE_SUFFIX: Final = ".exe" if os.name == "nt" else ""

# 超时（毫秒）——按各调用点的实际需要定：
# 缩略图生成 15s、共享占位图 5s、ffprobe 10s。
FFMPEG_DEFAULT_TIMEOUT_MS: Final = 15_000
FFMPEG_PLACEHOLDER_TIMEOUT_MS: Final = 5_000
FFPROBE_TIMEOUT_MS: Final = 10_000

# 版本探测的超时：5s。
VERSION_PROBE_TIMEOUT_MS: Final = 5_000

# ── 两道通用作业门的配置 ──────────────────────────────────────────
#
# 十个数字**一个都不许改**（它们同时是"同时最多几个 ffmpeg 在跑"这条线上的承诺）。
# 四个 env 名固定为 `STARDUST_*`。
FFMPEG_DEFAULT_MAX_CONCURRENT_JOBS: Final = 2
FFMPEG_HARD_MAX_CONCURRENT_JOBS: Final = 4
FFPROBE_DEFAULT_MAX_CONCURRENT_JOBS: Final = 4
FFPROBE_HARD_MAX_CONCURRENT_JOBS: Final = 8
FFMPEG_DEFAULT_MAX_QUEUED_JOBS: Final = 16
FFMPEG_HARD_MAX_QUEUED_JOBS: Final = 64
FFPROBE_DEFAULT_MAX_QUEUED_JOBS: Final = 32
FFPROBE_HARD_MAX_QUEUED_JOBS: Final = 128
FFMPEG_QUEUE_ACQUIRE_TIMEOUT_MS: Final = 30_000
FFPROBE_QUEUE_ACQUIRE_TIMEOUT_MS: Final = 10_000

ENV_FFMPEG_MAX_CONCURRENT_JOBS: Final = "STARDUST_FFMPEG_MAX_CONCURRENT_JOBS"
ENV_FFMPEG_MAX_QUEUED_JOBS: Final = "STARDUST_FFMPEG_MAX_QUEUED_JOBS"
ENV_FFPROBE_MAX_CONCURRENT_JOBS: Final = "STARDUST_FFPROBE_MAX_CONCURRENT_JOBS"
ENV_FFPROBE_MAX_QUEUED_JOBS: Final = "STARDUST_FFPROBE_MAX_QUEUED_JOBS"

# 门名——**原样进错误句子**（`{name} queue is full ({maxQueue})`）。
FFMPEG_JOB_GATE_NAME: Final = "ffmpeg-jobs"
FFPROBE_JOB_GATE_NAME: Final = "ffprobe-jobs"

# stderr 上限（见模块 docstring 第 4 条）。
STDERR_BUDGET_CHARS: Final = 4_000

_NOT_FOUND_TEMPLATE: Final = (
    '{tool} 在 "{path}" 处找不到。请安装 ffmpeg，或设置 {env_name} 环境变量。'
)

_NOT_CONFIGURED_TEMPLATE: Final = (
    "找不到 {tool}。任选以下一种方式修好，然后重启：(1) 把 {env_name} 设为 "
    "{tool} 可执行文件的完整路径；(2) 把 {tool}{suffix} 放到应用旁边随包的 "
    "vendor/ffmpeg 目录（已查找：{searched}）；"
    "(3) 安装 {tool} 并确保它在 PATH 上。以上任一方式完成之前，媒体缩略图、流式播放、"
    "音频峰值与波形生成都不可用。"
)

_TIMEOUT_TEMPLATE: Final = "{tool} 在 {timeout_ms}ms 后超时，已被终止。"

_EXIT_CODE_TEMPLATE: Final = "{tool} 退出码 {code}：{stderr}"

# 子进程在"当前事件循环不支持子进程"时抛这个（Windows 上的 SelectorEventLoop）。
# 它不是调用方传错了参数，而是进程环境不对——单独一句，别让它混进"没配"那一格。
_EVENT_LOOP_TEMPLATE: Final = (
    "{tool} 无法启动：当前运行的 asyncio 事件循环不支持子进程（{error}）。"
    "在 Windows 上请使用默认的 ProactorEventLoop。"
)


class FfmpegError(Exception):
    """这一层所有失败的基类。上层（缩略图服务/路由）按它分类处置。"""


class FfmpegNotConfiguredError(FfmpegError):
    """三档都没有（env 没配、包内不在、PATH 上也没有）—— 句子告诉人**三条路**。

    "没配"的含义是**三档都没有**，不再只是"env 没设"；
    句子必须同时点名 env／包内目录／PATH，否则客户只看到"没装上"、不知道去哪放。
    """

    def __init__(self, tool: str) -> None:
        self.tool = tool
        self.env_name = _ENV_NAMES[tool]
        self.searched_dirs = bundled_dirs()
        super().__init__(
            _NOT_CONFIGURED_TEMPLATE.format(
                tool=tool,
                env_name=self.env_name,
                suffix=EXECUTABLE_SUFFIX,
                searched=", ".join(str(directory) for directory in self.searched_dirs),
            )
        )


class FfmpegNotFoundError(FfmpegError):
    """配了，但那个位置没有可执行文件（spawn `ENOENT`）；句子见 `_NOT_FOUND_TEMPLATE`。"""

    def __init__(self, tool: str, path: str) -> None:
        self.tool = tool
        self.path = path
        super().__init__(
            _NOT_FOUND_TEMPLATE.format(
                tool=tool, path=path, env_name=_ENV_NAMES[tool]
            )
        )


class FfmpegTimeoutError(FfmpegError):
    """超时被杀：已 `kill()` 并 `await proc.wait()` 收尸后抛出。"""

    def __init__(self, tool: str, timeout_ms: int) -> None:
        self.tool = tool
        self.timeout_ms = timeout_ms
        super().__init__(
            _TIMEOUT_TEMPLATE.format(tool=tool, timeout_ms=timeout_ms)
        )


class FfmpegFailedError(FfmpegError):
    """跑完了，退出码非 0；句子见 `_EXIT_CODE_TEMPLATE`。"""

    def __init__(self, tool: str, returncode: int, stderr: str) -> None:
        self.tool = tool
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(
            _EXIT_CODE_TEMPLATE.format(
                tool=tool, code=returncode, stderr=_truncate(stderr)
            )
        )


@dataclass(frozen=True)
class ToolResult:
    """一次调用的结果：标准输出、标准错误与退出码。"""

    executable: str
    stdout: str
    stderr: str
    returncode: int


# ── 定位可执行文件 ──────────────────────────────────────────────────


def bundled_path(tool: str) -> str | None:
    """随包带的那份（`bundled_dirs()` 里第一个命中的 `<tool>[.exe]`）；没有就 `None`。

    Why 先 `is_file()` 再回（而不是把路径照发）：本函数的契约是"这个工具**可用**的
    配置值"——回一个盘上不存在的路径，等于让 `configured_path(...) is not None`
    这类判据（`media_probe_support.ffmpeg_available` 那一族）以为工具可用。
    缺件要走**"都没找到"那一格**：`FfmpegNotConfiguredError` ⇒ 路由 500 + `FFMPEG_UNAVAILABLE`。
    """
    for directory in bundled_dirs():
        candidate = directory / f"{tool}{EXECUTABLE_SUFFIX}"
        if candidate.is_file():
            return str(candidate)
    return None


def path_on_system(tool: str) -> str | None:
    """系统 PATH 上找这个工具（第三档）；找不到回 `None`。

    用户定案新增：客户机器上可能自己装了 ffmpeg、也可能我们用包内那份；
    两样都没有时**允许**用 PATH（比"报错"多一条活路），但仍要响亮——PATH 也没有时
    上层给三档人话。单独一个函数是为了测试能把这一档按死。
    """
    return shutil.which(tool)


def configured_path(tool: str) -> str | None:
    """这个工具的可用路径：**env 优先 → 包内 → 系统 PATH → `None`**。

    ★ 判据（用户定案：随包 ＋ 程序按索引找）：

    1. `FFMPEG_PATH` / `FFPROBE_PATH` 是**真值** ⇒ **就是它**，而且**原样用**
       （不 trim、不看内容；哪怕它指到空处也不回落——见模块 docstring 第 3 条）。
    2. 假值（没设 / 空串）⇒ **包内那份**（`bundled_dirs()`，打包后就在 exe 旁边）。
    3. 包内也没有 ⇒ **系统 PATH**（`path_on_system`，`shutil.which`）。
    4. 三档都没有 ⇒ `None`（上层 `resolve_executable` 抛 `FfmpegNotConfiguredError`，
       句子里点名三条路）。

    ★ 之前第 3 档是**故意不兜 PATH** 的；这次按用户定案打开。理由：
    卖出去的机器上"自己装过 ffmpeg"是常见情形，而 PATH 命中是**显式可解释**的
    （`shutil.which` 的结果进日志/错误句），不再是"替使用者猜一个安装目录"。

    **判"配没配"只看真值**：`if raw:`——只有**没设**与**空串**算没配，
    所以 `"   "`、`"\\t\\r\\n"`、`"\\ufeff"`、`"  ffmpeg  "` **全算配了**，
    并且**原样**当路径用——`FFMPEG_PATH="   "` 的结局是
    `ffmpeg 在 "   " 处找不到`（响亮地报），不是悄悄换随包那份在跑。

    Why 不去空白：环境变量是人手填的，`"   "` 是**显式的错值**，应当响亮地报；
    把它当"没配"而回落包内那份，会把"我明明配了、它却没用"变成查不出来的事。
    """
    raw = os.environ.get(_ENV_NAMES[tool])
    if raw:
        return raw
    bundled = bundled_path(tool)
    if bundled is not None:
        return bundled
    return path_on_system(tool)


def resolve_executable(tool: str) -> str:
    """配好的可执行文件路径；没配 → `FfmpegNotConfiguredError`（带怎么配）。"""
    executable = configured_path(tool)
    if executable is None:
        raise FfmpegNotConfiguredError(tool)
    return executable


def ffmpeg_executable() -> str:
    """ffmpeg 的位置：`FFMPEG_PATH` 优先，其次包内，再次 PATH。"""
    return resolve_executable(TOOL_FFMPEG)


def ffprobe_executable() -> str:
    """ffprobe 的位置：`FFPROBE_PATH` 优先，其次包内，再次 PATH。"""
    return resolve_executable(TOOL_FFPROBE)


# ── 两道通用作业门（解析器 · 门本体）──────────────────────────────


def _js_falsy_env(raw: str | None) -> bool:
    """空值判据（与 `configured_path` 同一口径）：`None` 与 `""` 算没配，`"0"` **算配了**。

    ⚠️ 与 `thumbnail_service` 的同名助手是**两份**：那边的是缩略图解析器的一部分
    （已复核、不动它），而这里是通用解析器。合并的代价是让媒体层反向依赖缩略图服务，
    不值当（1 行判断，不是能被抄歪的逻辑）。
    """
    return raw is None or raw == ""


def parse_capped_positive_integer(raw: str | None, fallback: int, hard_cap: int) -> int:
    """解析并发/队伍上限的正整数：`<1` 与解析不出都**回兜底**，结果夹在 `[1, hard_cap]`。

    ⚠️ 与缩略图那个 `parse_capped_positive_integer` **语义不同**：
    那边把 `<1` 夹到 1，这边 `<1` 与解析不出都**回兜底**。同名的两个函数是两个行为，
    所以这里是两份实现（谁要是把两处合并，`STARDUST_FFMPEG_MAX_CONCURRENT_JOBS=0`
    的结局就从"回 2"变成"1"——测里有这一格）。
    """
    from canvas.files_read_service import js_parse_int

    if _js_falsy_env(raw):
        return fallback
    try:
        parsed = js_parse_int(raw)
    except OverflowError:
        # 超长数字串在这一格会让 `js_parse_int` 抛 OverflowError（它按 float64 收口，
        # 见 `test_video_stream_service.py` 里那条记录）——这里收成"回兜底"。
        return fallback
    if parsed is None or parsed < 1:
        return fallback
    return min(hard_cap, max(1, math.floor(parsed)))


def parse_capped_non_negative_integer(
    raw: str | None, fallback: int, hard_cap: int
) -> int:
    """解析并发/队伍上限的非负整数：下限 0（"一个都不许排"合法），`<0` 与解析不出都回兜底。"""
    from canvas.files_read_service import js_parse_int

    if _js_falsy_env(raw):
        return fallback
    try:
        parsed = js_parse_int(raw)
    except OverflowError:
        return fallback
    if parsed is None or parsed < 0:
        return fallback
    return min(hard_cap, math.floor(parsed))


@dataclass(frozen=True)
class JobGateConfig:
    """一道通用门的全部旋钮。"""

    name: str
    max_concurrent: int
    max_concurrent_cap: int
    max_queued: int
    max_queued_cap: int
    acquire_timeout_ms: int
    env_max_concurrent: str
    env_max_queued: str


# 两道门摆在一起：读的时候能一眼比出"哪个数字属于谁"。
JOB_GATE_CONFIGS: Final[dict[str, JobGateConfig]] = {
    TOOL_FFMPEG: JobGateConfig(
        name=FFMPEG_JOB_GATE_NAME,
        max_concurrent=FFMPEG_DEFAULT_MAX_CONCURRENT_JOBS,
        max_concurrent_cap=FFMPEG_HARD_MAX_CONCURRENT_JOBS,
        max_queued=FFMPEG_DEFAULT_MAX_QUEUED_JOBS,
        max_queued_cap=FFMPEG_HARD_MAX_QUEUED_JOBS,
        acquire_timeout_ms=FFMPEG_QUEUE_ACQUIRE_TIMEOUT_MS,
        env_max_concurrent=ENV_FFMPEG_MAX_CONCURRENT_JOBS,
        env_max_queued=ENV_FFMPEG_MAX_QUEUED_JOBS,
    ),
    TOOL_FFPROBE: JobGateConfig(
        name=FFPROBE_JOB_GATE_NAME,
        max_concurrent=FFPROBE_DEFAULT_MAX_CONCURRENT_JOBS,
        max_concurrent_cap=FFPROBE_HARD_MAX_CONCURRENT_JOBS,
        max_queued=FFPROBE_DEFAULT_MAX_QUEUED_JOBS,
        max_queued_cap=FFPROBE_HARD_MAX_QUEUED_JOBS,
        acquire_timeout_ms=FFPROBE_QUEUE_ACQUIRE_TIMEOUT_MS,
        env_max_concurrent=ENV_FFPROBE_MAX_CONCURRENT_JOBS,
        env_max_queued=ENV_FFPROBE_MAX_QUEUED_JOBS,
    ),
}

# 进程级那两道门（见模块 docstring 第 5 条：门是进程级，不是每个服务实例一份）。
_JOB_GATES: dict[str, AsyncSemaphore] = {}


def build_job_gate(tool: str) -> AsyncSemaphore:
    """**现造**一道门：按当前 env 解析四个上限（`job_gate` 首次用到时调它）。"""
    config = JOB_GATE_CONFIGS[tool]
    return AsyncSemaphore(
        parse_capped_positive_integer(
            os.environ.get(config.env_max_concurrent),
            config.max_concurrent,
            config.max_concurrent_cap,
        ),
        name=config.name,
        max_queue=parse_capped_non_negative_integer(
            os.environ.get(config.env_max_queued),
            config.max_queued,
            config.max_queued_cap,
        ),
        acquire_timeout_ms=config.acquire_timeout_ms,
    )


def job_gate(tool: str) -> AsyncSemaphore:
    """这个工具的通用作业门（进程级一份，懒建）。

    Why 懒建而不是模块加载时就造：那样 env 只能在导入**之前**改（测试与产品化后的
    设置面板都要能在进程活着的时候改配置）。差别记录在模块 docstring 第 6 条。
    """
    gate = _JOB_GATES.get(tool)
    if gate is None:
        gate = build_job_gate(tool)
        _JOB_GATES[tool] = gate
    return gate


# ── 调用 ────────────────────────────────────────────────────────────


async def run_ffmpeg(
    args: Sequence[str],
    *,
    timeout_ms: int = FFMPEG_DEFAULT_TIMEOUT_MS,
    abort_event: asyncio.Event | None = None,
) -> ToolResult:
    """跑一次 ffmpeg **（过通用 ffmpeg 门）**。失败按五种抛（没配/找不到/超时/非零退出/环境不支持）。

    先过门、再 spawn；门外那几条（缩略图/占位图/时长探测/版本探测）走
    `run_ffmpeg_unbounded` / `run_ffprobe_unbounded`——**别拿这条去跑它们**，
    否则并发上限会被缩略图那条路悄悄吃掉。

    ⚠️ 门**满了/等超时**时抛的是 `AsyncSemaphore*Error`（不是 `FfmpegError`）：
    调用方要不要把它收进"文件坏了"那一格，得自己决定（不替它决定）。
    """
    # 配置检查放在门前：没配就直接响亮地报，不占门里的位置。
    # Why 挪线程：解析要探随包目录/PATH（exists/stat），不该卡事件循环。
    executable = await asyncio.to_thread(resolve_executable, TOOL_FFMPEG)
    return await job_gate(TOOL_FFMPEG).run(
        lambda: run_tool(TOOL_FFMPEG, executable, args, timeout_ms=timeout_ms),
        abort_event=abort_event,
    )


async def run_ffprobe(
    args: Sequence[str],
    *,
    timeout_ms: int = FFPROBE_TIMEOUT_MS,
    abort_event: asyncio.Event | None = None,
) -> ToolResult:
    """跑一次 ffprobe **（过通用 ffprobe 门）**；超时缺省 `FFPROBE_TIMEOUT_MS`（10s）。
    """
    executable = await asyncio.to_thread(resolve_executable, TOOL_FFPROBE)
    return await job_gate(TOOL_FFPROBE).run(
        lambda: run_tool(TOOL_FFPROBE, executable, args, timeout_ms=timeout_ms),
        abort_event=abort_event,
    )


async def run_ffmpeg_unbounded(
    args: Sequence[str], *, timeout_ms: int = FFMPEG_DEFAULT_TIMEOUT_MS
) -> ToolResult:
    """跑一次 ffmpeg，**不过门**。

    走这条的是缩略图与共享占位图：这两处只取一帧/一张占位图，不该占通用门的
    并发额度。
    """
    executable = await asyncio.to_thread(resolve_executable, TOOL_FFMPEG)
    return await run_tool(
        TOOL_FFMPEG,
        executable,
        args,
        timeout_ms=timeout_ms,
    )


async def run_ffprobe_unbounded(
    args: Sequence[str], *, timeout_ms: int = FFPROBE_TIMEOUT_MS
) -> ToolResult:
    """跑一次 ffprobe，**不过门**（见 `probe_duration`：探时长只是抽帧的前置一步，
    不该排进通用门）。"""
    executable = await asyncio.to_thread(resolve_executable, TOOL_FFPROBE)
    return await run_tool(
        TOOL_FFPROBE,
        executable,
        args,
        timeout_ms=timeout_ms,
    )


async def run_tool(
    tool: str,
    executable: str,
    args: Sequence[str],
    *,
    timeout_ms: int,
) -> ToolResult:
    """调用骨架：spawn → 收 stdout/stderr（带超时）→ 分类。

    Why 收完再判退出码（而不是边读边判）：`proc.communicate()` 是唯一能同时排空
    两个管道又不死锁的写法。分成两次 `read()`，在 ffmpeg 往 stderr 猛写而 stdout
    没人读的时候会挂住——同时排空两个流才不会有这种死锁。
    """
    if timeout_ms <= 0:
        raise ValueError(f"timeout_ms must be positive, got {timeout_ms}")
    argv = [str(argument) for argument in args]
    try:
        process = await asyncio.create_subprocess_exec(
            executable,
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError as error:
        raise FfmpegNotFoundError(tool, executable) from error
    except NotImplementedError as error:
        raise FfmpegError(
            _EVENT_LOOP_TEMPLATE.format(tool=tool, error=error)
        ) from error
    except OSError as error:
        # Windows 上"这个文件不是可执行程序"（WinError 193）走这一支：
        # 位置是配的、文件也在，但它跑不起来。与"没找到"分开报，免得
        # 使用者拿一句 ENOENT 去查一个明明存在的文件。
        raise FfmpegNotFoundError(tool, executable) from error

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            process.communicate(), timeout=timeout_ms / 1000
        )
    except asyncio.TimeoutError as error:
        process.kill()
        # Why 必须 wait：kill() 只是发信号，不等它退出就会留下未回收的子进程
        # （Windows 上是句柄泄漏，反复超时会攒出成百上千个）。
        await process.wait()
        raise FfmpegTimeoutError(tool, timeout_ms) from error

    # 坏字节替换成 U+FFFD，不抛解码异常（errors="replace"）。
    # Why：**报错路径上再抛一次解码错，就把原始失败盖掉了。**
    stdout = stdout_bytes.decode("utf-8", errors="replace")
    stderr = stderr_bytes.decode("utf-8", errors="replace")
    returncode = process.returncode if process.returncode is not None else 0
    if returncode != 0:
        raise FfmpegFailedError(tool, returncode, stderr)
    return ToolResult(
        executable=executable,
        stdout=stdout,
        stderr=stderr,
        returncode=returncode,
    )


async def ffmpeg_version() -> str:
    """`ffmpeg -version` 的第一行。

    Why 单独给一个函数：没配/配错的时候，它是**唯一能在启动时就把话说清楚**的地方
    （`logger.error` + 这一层的异常消息）。接线由接线包做。

    ★ 走的是**不过门**那条，**不占** `ffmpegJobs` 的位置——启动探测不该把
    并发额度吃掉一格。
    """
    result = await run_ffmpeg_unbounded(
        ["-version"], timeout_ms=VERSION_PROBE_TIMEOUT_MS
    )
    return result.stdout.split("\n")[0] or "unknown"


# ── ffprobe 结果解析（只取缩略图这条路要的那一格）────────────────────

_JS_WHITESPACE: Final = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_FLOAT_PREFIX_REGEXP: Final = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")


def js_parse_float(value: object) -> float | None:
    """JS `Number.parseFloat`：跳前导空白 → 取最长数字前缀 → 其余丢弃。

    三处与 `float()` 不同，各对应一种真实的 ffprobe 输出：
    `"3.5x"` → 3.5（`float` 抛）、`" 2.0"` → 2.0（`float` 其实也认空白，但
    `"\u00a0 2.0"` 不认）、`"abc"` → None（= NaN）。
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    if not isinstance(value, str):
        return None
    match = _FLOAT_PREFIX_REGEXP.match(value.lstrip(_JS_WHITESPACE))
    if match is None:
        return None
    parsed = float(match.group(0))
    return parsed if math.isfinite(parsed) else None


def parse_duration_field(value: object) -> float | None:
    """解析时长字段：只认**正的有限数**，其余 None。

    Why 要求正数：ffprobe 对坏文件会回 `"0.000000"` 或 `"N/A"`，
    那两个值当"时长"算出来的海报秒数是 0——比"没有时长"更坏。
    """
    parsed = js_parse_float(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed


def resolve_media_duration_sec(
    format_duration: object, stream_duration: object
) -> float:
    """时长取值顺序：format 优先，退回 stream，再退回 0。"""
    return (
        parse_duration_field(format_duration)
        or parse_duration_field(stream_duration)
        or 0.0
    )


def find_primary_video_stream(streams: object) -> dict[str, object] | None:
    """找主视频流：跳过封面图那条 attached_pic。

    Why 必须跳：mp3/m4a 里嵌的专辑封面是一个 `codec_type: "video"` 的流，
    它的"下标第一帧"就是封面本身——拿它当海报，等于把封面又扫一遍。
    `attached_pic` 在 ffprobe 里可能是数字 1 也可能是字符串 "1"，两种都跳过。
    """
    if not isinstance(streams, list):
        return None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        if stream.get("codec_type") != "video":
            continue
        disposition = stream.get("disposition")
        if isinstance(disposition, dict) and disposition.get("attached_pic") in (1, "1"):
            continue
        return stream
    return None


async def probe_duration(file_path: str) -> float:
    """probe 文件时长——只取时长那一格。

    **任何失败都回 0.0**：没有 ffprobe 不该让缩略图整条路 500，退回
    `thumbnail_service.poster_seek_seconds(0)` 的 0.1 秒兜底。
    ⚠️ 这里**记一条 debug 日志**——行为不变，但"为什么回 0"在日志里查得到
    （工程规范第 7 条）；否则这一格是真·无声。

    ★ 走的是**不过门**那条（`run_ffprobe_unbounded`），不进 `ffprobeJobs`。
    反过来做的后果很具体：缩略图这条路上"探时长"是**为了抽帧**才探的，
    让它排在通用门后面等于给最轻的一步套上最重的那道闸。
    """
    args = [
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        file_path,
    ]
    try:
        result = await run_ffprobe_unbounded(args)
    except FfmpegError as error:
        logger.debug("ffprobe failed for %s: %s", file_path, error)
        return 0.0
    try:
        info = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        # stdout 不是 JSON → 同样被吞成 0（与其它失败同结局）。
        logger.debug("ffprobe returned non-JSON for %s: %s", file_path, error)
        return 0.0
    if not isinstance(info, dict):
        return 0.0
    info_format = info.get("format")
    primary = find_primary_video_stream(info.get("streams"))
    return resolve_media_duration_sec(
        info_format.get("duration") if isinstance(info_format, dict) else None,
        primary.get("duration") if primary is not None else None,
    )


def _truncate(text: str, limit: int = STDERR_BUDGET_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"…(+{len(text) - limit} chars)"


__all__: list[str] = [
    "ENV_FFMPEG_MAX_CONCURRENT_JOBS",
    "ENV_FFMPEG_MAX_QUEUED_JOBS",
    "ENV_FFMPEG_PATH",
    "ENV_FFPROBE_MAX_CONCURRENT_JOBS",
    "ENV_FFPROBE_MAX_QUEUED_JOBS",
    "ENV_FFPROBE_PATH",
    "EXECUTABLE_SUFFIX",
    "FFMPEG_DEFAULT_MAX_CONCURRENT_JOBS",
    "FFMPEG_DEFAULT_MAX_QUEUED_JOBS",
    "FFMPEG_DEFAULT_TIMEOUT_MS",
    "FFMPEG_HARD_MAX_CONCURRENT_JOBS",
    "FFMPEG_HARD_MAX_QUEUED_JOBS",
    "FFMPEG_JOB_GATE_NAME",
    "FFMPEG_PLACEHOLDER_TIMEOUT_MS",
    "FFMPEG_QUEUE_ACQUIRE_TIMEOUT_MS",
    "FFPROBE_DEFAULT_MAX_CONCURRENT_JOBS",
    "FFPROBE_DEFAULT_MAX_QUEUED_JOBS",
    "FFPROBE_HARD_MAX_CONCURRENT_JOBS",
    "FFPROBE_HARD_MAX_QUEUED_JOBS",
    "FFPROBE_JOB_GATE_NAME",
    "FFPROBE_QUEUE_ACQUIRE_TIMEOUT_MS",
    "FFPROBE_TIMEOUT_MS",
    "JOB_GATE_CONFIGS",
    "STDERR_BUDGET_CHARS",
    "TOOL_FFMPEG",
    "TOOL_FFPROBE",
    "VENDOR_DIR",
    "VENDOR_SUBDIR",
    "VERSION_PROBE_TIMEOUT_MS",
    "FfmpegError",
    "FfmpegFailedError",
    "FfmpegNotFoundError",
    "FfmpegNotConfiguredError",
    "FfmpegTimeoutError",
    "JobGateConfig",
    "ToolResult",
    "build_job_gate",
    "bundled_dirs",
    "bundled_path",
    "configured_path",
    "ffmpeg_executable",
    "ffmpeg_version",
    "ffprobe_executable",
    "find_primary_video_stream",
    "job_gate",
    "js_parse_float",
    "parse_capped_non_negative_integer",
    "parse_capped_positive_integer",
    "parse_duration_field",
    "path_on_system",
    "probe_duration",
    "resolve_executable",
    "resolve_media_duration_sec",
    "run_ffmpeg",
    "run_ffmpeg_unbounded",
    "run_ffprobe",
    "run_ffprobe_unbounded",
    "run_tool",
]

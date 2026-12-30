"""ffmpeg / ffprobe 接入层的测试：定位 → 调用 → 分类报错 → 解析。

分两组：

- **快组**（不需要真 ffmpeg）：把 `FFMPEG_PATH` 指向 `sys.executable`，**拿 Python 本身
  当"那个可执行文件"**——spawn / 收两个流 / 超时 / 退出码 / 分类这几格全都真跑一遍，
  不是打桩假装。这一组在任何机器上都跑，也是"没配时怎么办"那几格的守门人。
  ⚠️ 那几格要的是"**两份都没有**"这个状态：只 `delenv` 不够（随包那份会兜底），
  得再 `hide_bundled_tools(monkeypatch)` 把随包那份藏起来。
- **真跑组**（有可执行文件才跑）：真 ffmpeg 出素材、真 ffprobe 读时长。可执行文件经
  `configured_path` 取——**env → 包内 → 系统 PATH**；三档都没有 → `pytest.skip`
  （不猜路径：没有就明说没有）。
"""

from __future__ import annotations

import asyncio
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from canvas import ffmpeg_tools
from canvas.async_semaphore import (
    AsyncSemaphoreAcquireAbortedError,
    AsyncSemaphoreAcquireTimeoutError,
    AsyncSemaphoreQueueFullError,
)
from canvas.ffmpeg_tools import (
    ENV_FFMPEG_PATH,
    ENV_FFPROBE_PATH,
    EXECUTABLE_SUFFIX,
    FFMPEG_DEFAULT_TIMEOUT_MS,
    FFPROBE_TIMEOUT_MS,
    STDERR_BUDGET_CHARS,
    TOOL_FFMPEG,
    TOOL_FFPROBE,
    VENDOR_DIR,
    FfmpegError,
    FfmpegFailedError,
    FfmpegNotFoundError,
    FfmpegNotConfiguredError,
    FfmpegTimeoutError,
    ToolResult,
    bundled_path,
    configured_path,
    ffmpeg_executable,
    ffmpeg_version,
    ffprobe_executable,
    find_primary_video_stream,
    js_parse_float,
    parse_duration_field,
    probe_duration,
    resolve_executable,
    resolve_media_duration_sec,
    run_ffmpeg,
    run_ffprobe,
    run_tool,
)
from media_probe_support import (
    hide_bundled_tools,
    make_test_video,
    require_ffmpeg,
    require_ffprobe,
)

# 快组里那个"假的 ffmpeg"：Python 自己。选它不是为了方便——是要一个**任何机器上
# 都在**、且能按参数决定"成功/失败/挂住/吐坏字节"的可执行文件。
FAKE_EXECUTABLE = sys.executable

# 超时那格的睡眠时长：远比超时长，用来证明"到点真杀"，而不是"等它自己睡醒"。
LONG_SLEEP_SECONDS = 30
SHORT_TIMEOUT_MS = 300


def _python_args(code: str) -> list[str]:
    """`python -c <code>`——与真 ffmpeg 的 `-i <file>` 同位，只是换成 Python 的语法。"""
    return ["-c", code]


# ── 定位：不许猜、不许静默 ──────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),  # 没设 → 假值
        ("", None),  # 空串 → 假值（JS 里唯一的假字符串）
        # JS 真值语义：`undefined` 与 `""` 才是假值，其余一律真值；
        # 值**直接当路径用、不 trim**（空白也是值的一部分）。
        ("   ", "   "),
        ("\t\r\n", "\t\r\n"),
        ("\ufeff", "\ufeff"),
        ("\u0085", "\u0085"),
        ("ffmpeg", "ffmpeg"),  # 裸名是**显式**选择走 PATH，与"我们替他猜"是两回事
        (r"D:\tools\ffmpeg.exe", r"D:\tools\ffmpeg.exe"),
        ("  ffmpeg  ", "  ffmpeg  "),  # 前后空白是值的一部分：JS 没替使用者去它
    ],
)
def test_配置值_按JS真值语义判配没配(monkeypatch, raw, expected):
    """判据 = **JS 真值语义**：非空即真、**直接**使用（不 trim、不看内容）。

    非空一律算"配了"；假值才落到**兜底那一级**（随包那份；把兜底也藏掉，
    才看得见 `None`）。

    这一格的后果说得清：`FFMPEG_PATH="   "` 的部署会**响亮地**报
    `在 "   " 处找不到 ffmpeg`（spawn 找不到那个名字），而不是悄悄换一份在跑
    ——"我配了它却没用"必须在日志里看得见（不许静默）。


    """
    hide_bundled_tools(monkeypatch)
    if raw is None:
        monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    else:
        monkeypatch.setenv(ENV_FFMPEG_PATH, raw)
    assert configured_path(TOOL_FFMPEG) == expected


def test_没配时_话说清改哪个变量(monkeypatch):
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    with pytest.raises(FfmpegNotConfiguredError) as captured:
        resolve_executable(TOOL_FFMPEG)
    message = str(captured.value)
    assert captured.value.env_name == ENV_FFMPEG_PATH
    assert ENV_FFMPEG_PATH in message
    # 不是"配错了"那句：两句混在一起会让人去查一个根本没配的路径。
    assert "处找不到" not in message


def test_两个工具各认自己的变量(monkeypatch):
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setenv(ENV_FFPROBE_PATH, "probe-here")
    assert resolve_executable(TOOL_FFPROBE) == "probe-here"
    assert ffprobe_executable() == "probe-here"
    # ffprobe 配了不等于 ffmpeg 配了——一个变量的存在不许被当成另一个。
    with pytest.raises(FfmpegNotConfiguredError):
        resolve_executable(TOOL_FFMPEG)


def test_ffprobe没配_句子点名它自己的变量(monkeypatch):
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    with pytest.raises(FfmpegNotConfiguredError) as captured:
        ffprobe_executable()
    assert ENV_FFPROBE_PATH in str(captured.value)
    assert TOOL_FFPROBE in str(captured.value)


def test_配了就用配的那个值(monkeypatch):
    monkeypatch.setenv(ENV_FFMPEG_PATH, "custom-ffmpeg")
    assert ffmpeg_executable() == "custom-ffmpeg"


# ── 随包那份：env 没配时的兜底 ─────────────────────────────────────


def test_随包那份_落点就是包里的vendor目录():
    """落点钉死：`<repo>/vendor/ffmpeg`——不是"哪都可能"的搜索。

    从**本文件自己**的位置推（`tests/canvas/x.py` 往上第三层），与 `VENDOR_DIR` 那份
    推导互相印证：谁把落点搬了地方，这里立刻红。
    """
    assert VENDOR_DIR == Path(__file__).resolve().parents[2] / "vendor" / "ffmpeg"


def test_随包那份_env没配时它就是子进程要跑的那个(monkeypatch):
    """★ 兜底那一级的正身：`vendor/ffmpeg/ffmpeg[.exe]`，路径由 `__file__` 算出来。

    顺带钉"**假值**才走兜底"：`FFMPEG_PATH=""` 按 JS 真值语义不算配，
    于是落到这里（没设那一格在上面就有）。`"   "` 在 JS 里是**真值** ⇒ 就是它，
    不回落兜底（上面那一族已记）。

    ⚠️ 缺件那格（`vendor/ffmpeg/` 没带上）这一条**问不出东西** ⇒ skip：那台机器上
    该被验的是"没配 ⇒ 报错"，那是上一族与下一条反向格的事。落点本身另有
    `test_随包那份_落点就是包里的vendor目录` 钉着（那个两个世界都验得了）。
    """
    expected = str(VENDOR_DIR / f"ffmpeg{EXECUTABLE_SUFFIX}")
    if bundled_path(TOOL_FFMPEG) != expected:
        pytest.skip("no bundled ffmpeg under vendor/ffmpeg/; nothing to say about the fallback")

    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    assert resolve_executable(TOOL_FFMPEG) == expected
    monkeypatch.setenv(ENV_FFMPEG_PATH, "")
    assert configured_path(TOOL_FFMPEG) == expected


def test_随包那份_目录不在或文件不在都回没配(monkeypatch, tmp_path):
    """★ 反向格：包内那份没带上（且 PATH 上也没有）⇒ 回 `None`、报**没配**。

    这里真把 `bundled_dirs()` 指到两个不存在的地方，走的是产品里 `is_file()` 那道闸
    （**不是**把 `bundled_path` 打桩）：目录整个不在、目录在但里面没那个文件，两种都算没带。
    PATH 那档也一并藏掉——否则开发机上装着的 ffmpeg 会把它"救"回来。
    """
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_tools, "path_on_system", lambda tool: None)

    monkeypatch.setattr(
        ffmpeg_tools, "bundled_dirs", lambda: (tmp_path / "vendor-not-shipped",)
    )
    assert bundled_path(TOOL_FFMPEG) is None

    empty_dir = tmp_path / "vendor-empty"
    empty_dir.mkdir()
    monkeypatch.setattr(ffmpeg_tools, "bundled_dirs", lambda: (empty_dir,))
    assert bundled_path(TOOL_FFMPEG) is None

    with pytest.raises(FfmpegNotConfiguredError) as captured:
        resolve_executable(TOOL_FFMPEG)
    assert captured.value.env_name == ENV_FFMPEG_PATH
    # 还是"没配"那句：不该变成"配错了"（两句混起来，人会去查一个没配过的路径）。
    assert "处找不到" not in str(captured.value)


def test_env优先_指到空处也不回落随包那份(monkeypatch, tmp_path):
    """★ 优先级是**硬的**：配了就照配的那个走，哪怕它指到空处。

    Why 不回落：回落会把"我明明配了"变成一句谎——人改了变量、看着却是另一份在跑，
    排查时最费时间的就是这种"配了没用"。所以配错时的结局是**响亮地报找不到**
    （`FfmpegNotFoundError` 带路径），不是悄悄换一份。
    """
    bogus = tmp_path / "no-such-dir" / "ffmpeg.exe"
    monkeypatch.setenv(ENV_FFMPEG_PATH, str(bogus))

    assert configured_path(TOOL_FFMPEG) == str(bogus)
    assert resolve_executable(TOOL_FFMPEG) == str(bogus)


def test_随包那份_看的是包自己在哪_不是cwd(monkeypatch, tmp_path):
    """兜底路径由 `__file__` 算出 ⇒ 换 `cwd` 不变，`cwd` 里同布局的那份也不会被捡走。

    两个世界都咬得住：随包那份在 ⇒ 必须还是它；随包那份不在 ⇒ 仍然回 `None`
    （`cwd` 里那份假的**不许**被当成兜底）。
    """
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    before = bundled_path(TOOL_FFMPEG)

    (tmp_path / "vendor" / "ffmpeg").mkdir(parents=True)
    (tmp_path / "vendor" / "ffmpeg" / f"ffmpeg{EXECUTABLE_SUFFIX}").write_bytes(b"decoy")
    monkeypatch.chdir(tmp_path)

    decoy = str(tmp_path / "vendor" / "ffmpeg" / f"ffmpeg{EXECUTABLE_SUFFIX}")
    # 两个世界同一判据：`cwd` 里那份诱饵**不许**被当成兜底。
    # 包内那份在 ⇒ `configured_path` 必须仍是它；源码仓不托管 vendor 二进制后
    # 包内那份可以不在，此时按既有降级走系统 PATH / 回 `None`——但绝不会是诱饵。
    assert bundled_path(TOOL_FFMPEG) == before
    assert configured_path(TOOL_FFMPEG) != decoy
    assert (tmp_path / "vendor" / "ffmpeg" / f"ffmpeg{EXECUTABLE_SUFFIX}").is_file()


# ── 解析顺序：env > 包内 > 系统 PATH > 人话报错 ─────────────────────


def test_解析顺序_env压过包内与PATH(monkeypatch):
    """第一档：用户显式设的值就是它——包内与 PATH 都在也不换（env 优先是硬的）。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, "D:/user/ffmpeg.exe")
    monkeypatch.setattr(
        ffmpeg_tools, "bundled_dirs", lambda: (Path("D:/bundle/vendor/ffmpeg"),)
    )
    monkeypatch.setattr(
        ffmpeg_tools, "path_on_system", lambda tool: "D:/path/ffmpeg.exe"
    )
    assert configured_path(TOOL_FFMPEG) == "D:/user/ffmpeg.exe"


def test_解析顺序_没env时用包内那份(monkeypatch, tmp_path):
    """第二档：env 没配 ⇒ 包内 `vendor/ffmpeg/<tool>` 赢过 PATH。"""
    bundle = tmp_path / "vendor" / "ffmpeg"
    bundle.mkdir(parents=True)
    bundled_exe = bundle / f"ffmpeg{EXECUTABLE_SUFFIX}"
    bundled_exe.write_bytes(b"")

    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_tools, "bundled_dirs", lambda: (bundle,))
    monkeypatch.setattr(
        ffmpeg_tools, "path_on_system", lambda tool: "D:/path/ffmpeg.exe"
    )

    assert configured_path(TOOL_FFMPEG) == str(bundled_exe)


def test_解析顺序_包内不在时用系统PATH(monkeypatch, tmp_path):
    """第三档：包内也没有 ⇒ 走系统 PATH（`shutil.which`）。"""
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(
        ffmpeg_tools, "bundled_dirs", lambda: (tmp_path / "absent-bundle",)
    )
    monkeypatch.setattr(
        ffmpeg_tools.shutil, "which", lambda tool: f"/usr/local/bin/{tool}"
    )

    assert ffmpeg_tools.path_on_system(TOOL_FFMPEG) == "/usr/local/bin/ffmpeg"
    assert configured_path(TOOL_FFMPEG) == "/usr/local/bin/ffmpeg"


def test_解析顺序_三档都没有_人话点名三条路(monkeypatch, tmp_path):
    """第四档：都没有 ⇒ 一句能照着做的话（env／包内目录／PATH 三条都点到）。

    句子必须**不是** `在 "<path>" 处找不到`：那是"配了但指错"的句子；
    把两句混起来，人会去查一个根本没配过的路径。
    """
    absent = tmp_path / "absent-bundle"
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_tools, "bundled_dirs", lambda: (absent,))
    monkeypatch.setattr(ffmpeg_tools, "path_on_system", lambda tool: None)

    with pytest.raises(FfmpegNotConfiguredError) as captured:
        ffmpeg_executable()
    message = str(captured.value)
    assert ENV_FFMPEG_PATH in message
    assert "PATH" in message
    assert "vendor" in message
    assert str(absent) in message
    assert "处找不到" not in message


def test_打包布局_exe所在目录旁的vendor会被找到(monkeypatch, tmp_path):
    """★ 打包后的落点：`<canvas-gateway.exe 所在目录>\\vendor\\ffmpeg`。

    源码树的 `VENDOR_DIR` 与"虚拟 `__file__` 的上一级"都可能指到别处；打包产物里
    真正随包的那份在 **exe 旁边**。这一格把 exe 目录指到临时目录，证明它优先被找到。
    """
    exe_dir = tmp_path / "product"
    bundle = exe_dir / "vendor" / "ffmpeg"
    bundle.mkdir(parents=True)
    bundled_exe = bundle / f"ffmpeg{EXECUTABLE_SUFFIX}"
    bundled_exe.write_bytes(b"")

    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_tools, "_executable_dir", lambda: exe_dir)
    monkeypatch.setattr(ffmpeg_tools, "VENDOR_DIR", tmp_path / "source-tree-absent")
    monkeypatch.setattr(ffmpeg_tools, "path_on_system", lambda tool: None)

    assert ffmpeg_tools.bundled_dirs()[0] == bundle
    assert bundled_path(TOOL_FFMPEG) == str(bundled_exe)
    assert configured_path(TOOL_FFMPEG) == str(bundled_exe)


# ── 调用骨架（快组：拿 Python 当那个可执行文件，真跑）──────────────────


async def test_调用成功_两个流都收回来(monkeypatch):
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    result = await run_ffmpeg(
        _python_args("import sys; sys.stdout.write('out'); sys.stderr.write('err')")
    )
    assert isinstance(result, ToolResult)
    assert (result.returncode, result.stdout, result.stderr) == (0, "out", "err")
    assert result.executable == FAKE_EXECUTABLE


async def test_参数逐个透传_不经shell(monkeypatch):
    """带空格与 shell 元字符的参数要**完整**到达子进程。

    Why 值得钉：真 ffmpeg 的路径参数里空格是家常便饭（`桌面应用安装目录` 那个目录名就是），
    一旦哪天有人改成 `shell=True` 或字符串拼命令，这一格立刻红。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    arguments = ["a b", "a;b&c|d", "--q=1 2"]
    result = await run_ffmpeg(
        [*_python_args("import sys; print(repr(sys.argv[1:]))"), *arguments]
    )
    assert result.stdout.strip() == repr(arguments)


async def test_退出码非零_错误文案固定(monkeypatch):
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    with pytest.raises(FfmpegFailedError) as captured:
        await run_ffmpeg(
            _python_args("import sys; sys.stderr.write('boom'); sys.exit(3)")
        )
    error = captured.value
    assert (error.tool, error.returncode, error.stderr) == (TOOL_FFMPEG, 3, "boom")
    assert str(error) == "ffmpeg 退出码 3：boom"


async def test_可执行文件不在_点名路径与变量(monkeypatch, tmp_path):
    missing = tmp_path / "no-such-ffmpeg.exe"
    monkeypatch.setenv(ENV_FFMPEG_PATH, str(missing))
    with pytest.raises(FfmpegNotFoundError) as captured:
        await run_ffmpeg(["-version"])
    message = str(captured.value)
    assert captured.value.path == str(missing)
    assert str(missing) in message
    assert ENV_FFMPEG_PATH in message


async def test_坏字节不抛_照JS的toString口径(monkeypatch):
    """stdout 里的坏字节替换成 U+FFFD，**不抛**。

    Why：报错路径上再抛一次解码错，就把真正的失败（那条 stderr）盖掉了。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    result = await run_ffmpeg(
        _python_args("import sys; sys.stdout.buffer.write(b'ok\\xffbad')")
    )
    assert result.stdout.startswith("ok")
    assert result.stdout.endswith("bad")
    assert "\ufffd" in result.stdout


async def test_stderr超上限_消息里截断(monkeypatch):
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    long_stderr = "x" * (STDERR_BUDGET_CHARS * 2)
    with pytest.raises(FfmpegFailedError) as captured:
        await run_ffmpeg(
            _python_args(
                f"import sys; sys.stderr.write('{long_stderr}'); sys.exit(1)"
            )
        )
    message = str(captured.value)
    assert "…(+" in message
    assert len(message) < len(long_stderr)
    # 属性里留原件、只有消息截断：日志/异常里塞几十 MB 没有意义，
    # 但"要看全文"的调用方（调试时）仍然拿得到。
    assert captured.value.stderr == long_stderr


async def test_超时_到点就杀不等它睡醒(monkeypatch):
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    started_at = time.perf_counter()
    with pytest.raises(FfmpegTimeoutError) as captured:
        await run_ffmpeg(
            _python_args(f"import time; time.sleep({LONG_SLEEP_SECONDS})"),
            timeout_ms=SHORT_TIMEOUT_MS,
        )
    elapsed = time.perf_counter() - started_at
    assert captured.value.timeout_ms == SHORT_TIMEOUT_MS
    assert "超时" in str(captured.value)
    # 上限取得比睡眠时长短得多：证明"打回的是杀进程那条路"，
    # 而不是"等它自己睡醒再报个超时"。
    assert elapsed < LONG_SLEEP_SECONDS / 3


async def test_超时参数非正_响亮地拒(monkeypatch):
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    with pytest.raises(ValueError):
        await run_ffmpeg(["-version"], timeout_ms=0)


async def test_没配就跑_抛配置错而不是找不到(monkeypatch):
    """`run_ffmpeg` 的第一道是配置，不是 spawn —— 两句错别混。"""
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    with pytest.raises(FfmpegNotConfiguredError):
        await run_ffmpeg(["-version"])


def test_超时缺省值_逐调用点固定():
    """三个超时各自独立：ffmpeg 15s、ffprobe 10s、占位图与版本探测各 5s。"""
    assert (FFMPEG_DEFAULT_TIMEOUT_MS, FFPROBE_TIMEOUT_MS) == (15_000, 10_000)
    assert ffmpeg_tools.FFMPEG_PLACEHOLDER_TIMEOUT_MS == 5_000
    assert ffmpeg_tools.VERSION_PROBE_TIMEOUT_MS == 5_000


# ══════════════════════════════════════════════════════════════════════
# 两道通用作业门
#
# 门是**进程级**的：每个工具一道，并发上限与排队上限都写在门实例上；门内是
# `run_ffmpeg` / `run_ffprobe`，它们按"要跑的是哪个可执行文件"分流。
# **不**过门的那几条走各自的无界出口：`run_ffmpeg_unbounded` /
# `run_ffprobe_unbounded`（启动时的 `-version`、缩略图与占位图、`probe_duration`、
# 音频 peaks 那条）。
#
# ★ 门是**进程级**状态（一个服务实例同时服务四条路由：并发上限写在实例上，
#   不是每条路由一份）。所以这里每组用例都得先把门换掉，否则上一条留下的计数
#   会串到下一条。
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def fresh_job_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉进程级那两道门，让下一次 `job_gate()` 按**当前** env 现造一道。

    Why 允许碰这个私有名字：它就是"进程级状态"的落点，跟 `VENDOR_DIR` 同性质
    ——不换它，用例之间会互相污染（改坏了的后果是**红**，不是假绿）。
    """
    monkeypatch.setattr(ffmpeg_tools, "_JOB_GATES", {})


async def _hold_gate(gate) -> tuple[asyncio.Task[None], asyncio.Event]:
    """占满门里一个位置（**不 spawn 进程**：门是公开出口，直接用它）。

    回 `(任务, 放行事件)`；用完 `release.set()` 再 `await task`。
    """
    release = asyncio.Event()

    async def hold() -> None:
        async def job() -> None:
            await release.wait()

        await gate.run(job)

    task = asyncio.create_task(hold())
    await asyncio.sleep(0)
    return task, release


#: 有界等待的预算——**只当上限用**：负载把机器拖慢，只会让下面这些等待多等一会儿。
#: Why 不写"必须在 X 秒内跑完"那种断言：墙钟在并发负载下会成倍膨胀，那与
#: **门的行为**无关，却会把判据照红。
STEP_WAIT_BUDGET_SECONDS = 15.0
STEP_WAIT_POLL_SECONDS = 0.02

#: 被按着的那个替身**自己**的保命期限：万一用例红了、没人去放行，它也不许永远挂着。
#: 取 120s——远大于任何一条用例的正常耗时，所以它只在"漏网"那条路上生效。
BLOCKED_CHILD_DEADLINE_SECONDS = 120.0


async def _wait_until(predicate: Callable[[], bool], note: str) -> None:
    """等到 `predicate()` 为真；预算耗尽还不真 ⇒ 当场红（`note` 说明在等什么）。

    Why 用它取代"睡够 X 秒再看"：判据要落在**事件**（门计数／我们手里的放行文件）上，
    墙钟只当**上限**——负载只会让它多等几轮，不会把绿判成红。
    """
    deadline = time.monotonic() + STEP_WAIT_BUDGET_SECONDS
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(STEP_WAIT_POLL_SECONDS)
    pytest.fail(f"有界等待超预算（{STEP_WAIT_BUDGET_SECONDS}s）：{note}")


def _blocked_python_args(release_path: Path, stdout_text: str) -> list[str]:
    """一个"起来就等放行文件"的替身调用：**它什么时候回来，由我们手里的文件决定**。

    Why 要它：拿墙钟睡眠当"占住门"的手段，就只能靠"睡了多久"判——机器一忙就假红。
    换成"我们不放行它就不回来"之后，判据落在**事件序**上：谁先谁后由放行文件决定，
    与机器快慢无关（比墙钟**更强**）。

    ⚠️ 硬上限是 `run_ffmpeg` 自己那道缺省超时（15s，见 `FFMPEG_DEFAULT_TIMEOUT_MS`）：
    用例必须在它之内把文件放出去，否则子进程会被杀、调用方收到超时。
    """
    code = (
        "import os, sys, time\n"
        f"deadline = time.time() + {BLOCKED_CHILD_DEADLINE_SECONDS}\n"
        f"while not os.path.exists({str(release_path)!r}) and time.time() < deadline:\n"
        "    time.sleep(0.02)\n"
        f"sys.stdout.write({stdout_text!r})\n"
    )
    return _python_args(code)


def test_两道门的参数逐字固定():
    """十个上限/超时常量与两个门名——一个数字都不许改。"""
    assert (
        ffmpeg_tools.FFMPEG_DEFAULT_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.FFMPEG_HARD_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.FFMPEG_DEFAULT_MAX_QUEUED_JOBS,
        ffmpeg_tools.FFMPEG_HARD_MAX_QUEUED_JOBS,
        ffmpeg_tools.FFMPEG_QUEUE_ACQUIRE_TIMEOUT_MS,
    ) == (2, 4, 16, 64, 30_000)
    assert (
        ffmpeg_tools.FFPROBE_DEFAULT_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.FFPROBE_HARD_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.FFPROBE_DEFAULT_MAX_QUEUED_JOBS,
        ffmpeg_tools.FFPROBE_HARD_MAX_QUEUED_JOBS,
        ffmpeg_tools.FFPROBE_QUEUE_ACQUIRE_TIMEOUT_MS,
    ) == (4, 8, 32, 128, 10_000)
    # 门名会**直接进错误句子**（"ffmpeg-jobs queue is full (0)" 那种形状）。
    assert (ffmpeg_tools.FFMPEG_JOB_GATE_NAME, ffmpeg_tools.FFPROBE_JOB_GATE_NAME) == (
        "ffmpeg-jobs",
        "ffprobe-jobs",
    )
    assert (
        ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.ENV_FFMPEG_MAX_QUEUED_JOBS,
        ffmpeg_tools.ENV_FFPROBE_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.ENV_FFPROBE_MAX_QUEUED_JOBS,
    ) == (
        "STARDUST_FFMPEG_MAX_CONCURRENT_JOBS",
        "STARDUST_FFMPEG_MAX_QUEUED_JOBS",
        "STARDUST_FFPROBE_MAX_CONCURRENT_JOBS",
        "STARDUST_FFPROBE_MAX_QUEUED_JOBS",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 2),  # 没设
        ("", 2),  # 空串 = JS 假值
        ("   ", 2),  # 空白：按十进制读不出数字（NaN）⇒ 回兜底
        ("abc", 2),
        ("0", 2),  # ★ 与缩略图那个解析器**不同**：这里 <1 回兜底（不是夹到 1）
        ("-3", 2),
        ("1", 1),
        ("3", 3),
        ("3.9", 3),  # 取整截断
        ("4", 4),
        ("99", 4),  # 硬顶
        ("9" * 400, 2),  # JS 得 Infinity ⇒ 非有限数 ⇒ 回兜底
    ],
)
def test_并发上限_解析按契约(raw, expected):
    """`parse_capped_positive_integer`：`<1` 与解析不出都**回兜底**。"""
    assert (
        ffmpeg_tools.parse_capped_positive_integer(
            raw,
            ffmpeg_tools.FFMPEG_DEFAULT_MAX_CONCURRENT_JOBS,
            ffmpeg_tools.FFMPEG_HARD_MAX_CONCURRENT_JOBS,
        )
        == expected
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, 16),
        ("", 16),
        ("0", 0),  # ★ 队伍**可以**是 0（"一个都不许排"）
        ("1", 1),
        ("16", 16),
        ("64", 64),  # 正好硬顶
        ("1000", 64),  # 压不过硬顶
        ("-1", 16),  # 负数回兜底
        ("abc", 16),
        ("9" * 400, 16),
    ],
)
def test_队列上限_解析按契约(raw, expected):
    """`parse_capped_non_negative_integer`：下限 0、上限硬顶。"""
    assert (
        ffmpeg_tools.parse_capped_non_negative_integer(
            raw,
            ffmpeg_tools.FFMPEG_DEFAULT_MAX_QUEUED_JOBS,
            ffmpeg_tools.FFMPEG_HARD_MAX_QUEUED_JOBS,
        )
        == expected
    )


def test_门_按env现造_默认值固定(fresh_job_gates, monkeypatch):
    """env 没给值时两道门的**四个字段**取缺省值。"""
    for name in (
        ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.ENV_FFMPEG_MAX_QUEUED_JOBS,
        ffmpeg_tools.ENV_FFPROBE_MAX_CONCURRENT_JOBS,
        ffmpeg_tools.ENV_FFPROBE_MAX_QUEUED_JOBS,
    ):
        monkeypatch.delenv(name, raising=False)

    ffmpeg_gate = ffmpeg_tools.build_job_gate(TOOL_FFMPEG)
    assert (
        ffmpeg_gate.name,
        ffmpeg_gate.limit,
        ffmpeg_gate.max_queue,
        ffmpeg_gate.acquire_timeout_ms,
    ) == ("ffmpeg-jobs", 2, 16, 30_000)
    ffprobe_gate = ffmpeg_tools.build_job_gate(TOOL_FFPROBE)
    assert (
        ffprobe_gate.name,
        ffprobe_gate.limit,
        ffprobe_gate.max_queue,
        ffprobe_gate.acquire_timeout_ms,
    ) == ("ffprobe-jobs", 4, 32, 10_000)


def test_门_env可调_但压不过硬顶(fresh_job_gates, monkeypatch):
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "99")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_QUEUED_JOBS, "1000")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFPROBE_MAX_CONCURRENT_JOBS, "3")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFPROBE_MAX_QUEUED_JOBS, "7")

    ffmpeg_gate = ffmpeg_tools.build_job_gate(TOOL_FFMPEG)
    assert (ffmpeg_gate.limit, ffmpeg_gate.max_queue) == (4, 64)
    ffprobe_gate = ffmpeg_tools.build_job_gate(TOOL_FFPROBE)
    assert (ffprobe_gate.limit, ffprobe_gate.max_queue) == (3, 7)


def test_门_一个工具一道_两次拿到的是同一道(fresh_job_gates):
    """进程级一份：一个进程只有一个服务实例。"""
    assert ffmpeg_tools.job_gate(TOOL_FFMPEG) is ffmpeg_tools.job_gate(TOOL_FFMPEG)
    assert ffmpeg_tools.job_gate(TOOL_FFMPEG) is not ffmpeg_tools.job_gate(TOOL_FFPROBE)


async def test_牙_三个并发_第三个必须等(fresh_job_gates, monkeypatch, tmp_path):
    """★ 判据：造 **3 个并发**（> 2）⇒ 第 3 个必须**在门外等**。

    两路判据一起落：门计数（跑着 2、排队 1、被拒 0）与**事件序**——前两个被我们按着
    不放的时候第三个回不来；**只放走一个**它就轮到了（它等的是一格位置，不是整条队）。

    改坏了怎么红：把 `run_ffmpeg` 那道门去掉 ⇒ 计数翻成 0/0，第一条"等到 2"就等不到。

    Why 不用墙钟判据："第三个确实等了"与"它等的是**一个**、不是两个都跑完"由上面那对
    断言守（`not third.done()` 在放行前 / `third.done()` 时 `not second.done()`），
    与机器快慢无关——墙钟在并发负载下会成倍膨胀，判据会照红而门的行为没变。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)
    assert gate.limit == 2

    first_release = tmp_path / "release-first"
    second_release = tmp_path / "release-second"

    first = asyncio.create_task(run_ffmpeg(_blocked_python_args(first_release, "first")))
    second = asyncio.create_task(
        run_ffmpeg(_blocked_python_args(second_release, "second"))
    )
    await _wait_until(
        lambda: gate.snapshot().active_count == 2, "前两个该占住两格（门限 2）"
    )

    third = asyncio.create_task(
        run_ffmpeg(_python_args("import sys; sys.stdout.write('third')"))
    )
    await _wait_until(lambda: gate.snapshot().queued_count == 1, "第三个该排在门外")

    # 「必须等」的正身：一个放行文件都没写 ⇒ 三个调用谁都回不来。
    assert not first.done(), "没放行，第一个不该回来"
    assert not second.done(), "没放行，第二个不该回来"
    assert not third.done(), "第三个连位置都没拿到，绝不该跑完"
    in_flight = gate.snapshot()
    assert (in_flight.active_count, in_flight.queued_count) == (2, 1)
    assert in_flight.rejected_count == 0, "16 格的队伍没满 ⇒ 是「等」，不是「当场拒」"

    # 放走**一个**：第三个立刻顶上；第二个还按着 ⇒ 它等的不是"两个都跑完"。
    first_release.touch()
    await _wait_until(lambda: third.done(), "放走一个之后，第三个该轮到了")
    assert first.done(), "第一个被放走了，它该回来了"
    assert not second.done(), "第二个还按着——第三个等的是「一个」，不是「两个都跑完」"

    second_release.touch()
    await asyncio.gather(first, second, third)
    assert gate.snapshot().active_count == 0, "跑完都放行了"
    assert gate.snapshot().queued_count == 0
    assert gate.snapshot().rejected_count == 0, "一路没拒过谁"


async def test_反向_把门限调大就三个并跑(fresh_job_gates, monkeypatch, tmp_path):
    """反向格：同样的三个调用，门限调成 3（env 可调）就**不再排队**。

    Why 留着它：上一条读到的"排队 1"必须**归因给门限**，而不是别的东西让它慢。

    "三个真并着跑"由事件序守：三个孩子**都被按着不放**时三个调用都回不来 ⇒
    没有谁是"等前一个腾位置"，且三格是 3/0。

    这一格只证**门这一层**三口同开，不证**执行层**也真并行（三个调用若被底下别的
    机制串行化，耗时会是 3 倍）。现树的执行层只有这一道门，门之下没有第二层串行化
    机制；想补"执行层真并行"那一格，就得先硬造一个现树不存在的机制出来，那是假牙
    （判据不再指向真行为）。★ 这不是放宽：本条一条断言都没放宽——"三个同时进得来"
    由计数 `(3, 0)` 与"一个都没放行 ⇒ 三个都还在跑"守。
    """
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "3")
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)
    assert gate.limit == 3

    releases = [tmp_path / f"release-{index}" for index in range(3)]
    calls = [
        asyncio.create_task(
            run_ffmpeg(_blocked_python_args(release, f"call-{index}"))
        )
        for index, release in enumerate(releases)
    ]
    await _wait_until(
        lambda: gate.snapshot().active_count == 3, "三个该各占一格（门限 3）"
    )
    in_flight = gate.snapshot()
    assert (in_flight.active_count, in_flight.queued_count) == (3, 0)
    assert in_flight.rejected_count == 0
    assert not any(call.done() for call in calls), "一个都没放行 ⇒ 三个都该还在跑"

    for release in releases:
        release.touch()
    results = await asyncio.gather(*calls)
    assert [item.stdout for item in results] == ["call-0", "call-1", "call-2"]
    assert gate.snapshot().active_count == 0
    assert gate.snapshot().queued_count == 0


async def test_队伍满_当场拒_句子带门名(fresh_job_gates, monkeypatch):
    """队伍满（等待数达到 `max_queue`）就**当场拒**——"等"与"拒"必须分得开。

    队伍是**有界**的：等待有上限、队伍也有上限，两层都不许无声地无限堆。
    """
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_QUEUED_JOBS, "0")
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)
    assert (gate.limit, gate.max_queue) == (1, 0)

    holding = asyncio.create_task(
        run_ffmpeg(_python_args("import time; time.sleep(0.6)"))
    )
    await asyncio.sleep(0.1)
    with pytest.raises(AsyncSemaphoreQueueFullError) as captured:
        await run_ffmpeg(_python_args("import sys; sys.exit(0)"))
    assert str(captured.value) == "ffmpeg-jobs queue is full (0)"
    assert captured.value.name == "ffmpeg-jobs"
    assert gate.snapshot().rejected_count == 1
    await holding


async def test_排队超时_到点当场拒(fresh_job_gates, monkeypatch):
    """等超过了 `acquire_timeout_ms` 也拒。缺省 30s 见上一条常量格；
    这里把等待上限调短，只为当场跑得完。"""
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)
    monkeypatch.setattr(gate, "acquire_timeout_ms", 120)

    holding = asyncio.create_task(
        run_ffmpeg(_python_args("import time; time.sleep(0.8)"))
    )
    await asyncio.sleep(0.1)
    with pytest.raises(AsyncSemaphoreAcquireTimeoutError) as captured:
        await run_ffmpeg(_python_args("import sys; sys.exit(0)"))
    assert str(captured.value) == "ffmpeg-jobs acquire timed out after 120ms"
    await holding
    assert gate.snapshot().timed_out_count == 1
    assert gate.snapshot().active_count == 0, "被拒的那个不许占着位置"


async def test_信号联动_排队中被取消就撤出队伍(fresh_job_gates, monkeypatch):
    """过门的调用把取消信号交给门（Python 里用 `asyncio.Event`，见
    `canvas/async_semaphore.py` 的「三处实现取舍」）。

    ⚠️ 只到**门这一侧**：跑起来之后 abort ⇒ 杀进程那一半（无界出口那条）
    **没折**——本仓没有请求中断那条链。
    """
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)

    holding = asyncio.create_task(
        run_ffmpeg(_python_args("import time; time.sleep(0.6)"))
    )
    await asyncio.sleep(0.1)

    abort_event = asyncio.Event()
    queued = asyncio.create_task(
        run_ffmpeg(
            _python_args("import sys; sys.exit(0)"), abort_event=abort_event
        )
    )
    await asyncio.sleep(0.05)
    assert gate.snapshot().queued_count == 1

    abort_event.set()
    with pytest.raises(AsyncSemaphoreAcquireAbortedError) as captured:
        await queued
    assert str(captured.value) == "ffmpeg-jobs acquire aborted"
    assert gate.snapshot().queued_count == 0, "撤出队伍了，不许把位置留在那儿"
    assert gate.snapshot().aborted_count == 1

    # 已经取消的调用：连门都不进，直接拒（取消信号已置位那一格）。
    with pytest.raises(AsyncSemaphoreAcquireAbortedError):
        await run_ffmpeg(
            _python_args("import sys; sys.exit(0)"), abort_event=abort_event
        )
    await holding


async def test_两道门是两道_ffmpeg占满了ffprobe照样跑(
    fresh_job_gates, monkeypatch, tmp_path
):
    """★ ffmpeg 门与 ffprobe 门是**两道**。

    "ffprobe 没排在那道 ffmpeg 门后面"由**事件**守：ffmpeg 那格**被我们按着、
    自始至终没松过**（`not holding.done()` 与计数仍为 1），而 ffprobe 已经回来了
    ⇒ 它等的绝不是那格位置。不用墙钟：并发负载下墙钟会膨胀，判据会照红而门的
    行为没变。
    """
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    monkeypatch.setenv(ENV_FFPROBE_PATH, FAKE_EXECUTABLE)
    ffmpeg_gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)
    ffprobe_gate = ffmpeg_tools.job_gate(TOOL_FFPROBE)

    release = tmp_path / "release-ffmpeg"
    holding = asyncio.create_task(run_ffmpeg(_blocked_python_args(release, "")))
    await _wait_until(
        lambda: ffmpeg_gate.snapshot().active_count == 1, "ffmpeg 那道门该被占住一格"
    )

    result = await run_ffprobe(_python_args("import sys; print('{}')"))

    assert result.stdout.strip() == "{}"
    assert not holding.done(), "ffmpeg 那格没松过：ffprobe 不是等它放行才跑的"
    assert ffmpeg_gate.snapshot().active_count == 1, "门外那条不许动 ffmpeg 门的计数"
    assert ffprobe_gate.snapshot().active_count == 0
    assert ffprobe_gate.snapshot().rejected_count == 0

    release.touch()
    await holding
    assert ffmpeg_gate.snapshot().active_count == 0, "我们放行之后，那格才腾出来"


async def test_牙_缩略图那条路_通用门占满了也照跑(fresh_job_gates, monkeypatch):
    """★ 缩略图门（32/128）与这两道通用门**是不同的门**。

    缩略图那两处走的是无界出口——不是带门的 `run_ffmpeg`。所以通用 ffmpeg 门占满
    + 队伍 0 时，`run_ffmpeg_unbounded` 必须照跑，且**不占**通用门里的位置。

    "不过门"由两处**事件**守着：队伍只有 0 格（真排上去会当场
    `AsyncSemaphoreQueueFullError`，不是慢一点），且我们按着的那格**没松过**。
    不用墙钟：并发负载下墙钟会膨胀，判据会照红而门的行为没变。
    """
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_CONCURRENT_JOBS, "1")
    monkeypatch.setenv(ffmpeg_tools.ENV_FFMPEG_MAX_QUEUED_JOBS, "0")
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)

    holding, release = await _hold_gate(gate)
    assert gate.snapshot().active_count == 1

    result = await ffmpeg_tools.run_ffmpeg_unbounded(
        _python_args("import sys; print('ok')")
    )

    assert result.stdout.strip() == "ok"
    assert not holding.done(), "通用门那格没松过：这条不是等它放行才跑的"
    assert gate.snapshot().active_count == 1
    assert gate.snapshot().queued_count == 0
    assert gate.snapshot().rejected_count == 0

    release.set()
    await holding


async def test_版本探测不过门(fresh_job_gates, monkeypatch):
    """启动时那句 `-version` 走的是无界出口（`run_ffmpeg_unbounded`）⇒ 不过门。

    这一格把 IO 换成替身（只量**车道**，不量内容）：门占满时它必须照跑。
    """
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)

    async def fake_run_tool(tool, executable, args, *, timeout_ms):  # noqa: ARG001
        return ToolResult(
            executable=executable,
            stdout="ffmpeg version fake\nmore\n",
            stderr="",
            returncode=0,
        )

    monkeypatch.setattr(ffmpeg_tools, "run_tool", fake_run_tool)

    holding, release = await _hold_gate(gate)
    assert gate.snapshot().active_count == 1

    assert await ffmpeg_version() == "ffmpeg version fake"
    assert gate.snapshot().active_count == 1, "版本探测没去挤通用门"

    release.set()
    await holding


async def test_时长探测不过门(fresh_job_gates, monkeypatch):
    """`probe_duration` 走无界出口 ⇒ ffprobe 门占满时照样探得到。"""
    monkeypatch.setenv(ENV_FFPROBE_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFPROBE)

    async def fake_run_tool(tool, executable, args, *, timeout_ms):  # noqa: ARG001
        return ToolResult(
            executable=executable,
            stdout='{"format": {"duration": "2.000000"}, "streams": []}',
            stderr="",
            returncode=0,
        )

    monkeypatch.setattr(ffmpeg_tools, "run_tool", fake_run_tool)

    holding, release = await _hold_gate(gate)
    assert gate.snapshot().active_count == 1

    assert await probe_duration("any.mp4") == 2.0
    assert gate.snapshot().active_count == 1, "时长探测没去挤 ffprobe 门"

    release.set()
    await holding


async def test_门里失败_位置照样放行(fresh_job_gates, monkeypatch):
    """无论成功还是失败都要释放门里的位置——退出码非 0 也不许把它永久吃掉。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, FAKE_EXECUTABLE)
    gate = ffmpeg_tools.job_gate(TOOL_FFMPEG)

    with pytest.raises(FfmpegFailedError):
        await run_ffmpeg(_python_args("import sys; sys.exit(3)"))
    assert gate.snapshot().active_count == 0

    result = await run_ffmpeg(_python_args("import sys; print('after')"))
    assert result.stdout.strip() == "after"
    assert gate.snapshot().active_count == 0


# ── 数字与时长字段的解析 ───────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3.5", 3.5),
        ("3.5x", 3.5),  # 最长数字前缀，尾巴丢掉
        (" 2.0", 2.0),
        ("\u00a02.0", 2.0),  # JS 的空白表包含 NBSP，`float()` 不认
        ("\u30001.5", 1.5),
        ("1e3", 1000.0),
        (".5", 0.5),
        ("+2", 2.0),
        ("-2", -2.0),
        ("0x10", 0.0),  # JS 只吃到 "0"（不像 int(..., 0) 那样认进制）
        ("", None),
        ("abc", None),
        ("N/A", None),  # ffprobe 对坏文件就是这么回的
        ("Infinity", None),  # JS 认它，但这里要求有限数
        ("NaN", None),
        (7, 7.0),
        (2.5, 2.5),
        (True, None),  # bool 是 int 的子类，必须显式排掉
        (None, None),
        ([], None),
        (float("nan"), None),
        (float("inf"), None),
    ],
)
def test_js_parse_float(raw, expected):
    assert js_parse_float(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("12.5", 12.5), ("0.000000", None), ("0", None), ("-1", None), ("N/A", None), (None, None)],
)
def test_时长字段_只认正的有限数(raw, expected):
    assert parse_duration_field(raw) == expected


def test_时长取用顺序_format优先再stream再0():
    assert resolve_media_duration_sec("3.0", "9.0") == 3.0
    assert resolve_media_duration_sec("N/A", "9.0") == 9.0
    assert resolve_media_duration_sec(None, None) == 0.0
    assert resolve_media_duration_sec("0.000000", "0.000000") == 0.0


# ── find_primary_video_stream：跳过封面图那条 ──────────────────────


def test_挑主视频流_跳过attached_pic():
    cover = {"codec_type": "video", "disposition": {"attached_pic": 1}, "duration": "1"}
    real = {"codec_type": "video", "disposition": {"attached_pic": 0}, "duration": "60"}
    assert find_primary_video_stream([cover, real]) is real
    # ffprobe 也可能回字符串 "1"（两种形态都要认）
    cover_text = {"codec_type": "video", "disposition": {"attached_pic": "1"}}
    assert find_primary_video_stream([cover_text, real]) is real
    # audio 在前不影响挑的判据
    assert find_primary_video_stream([{"codec_type": "audio"}, real]) is real


@pytest.mark.parametrize(
    "streams",
    [
        None,
        [],
        "not-a-list",
        [{"codec_type": "audio"}],
        [{"codec_type": "video", "disposition": {"attached_pic": 1}}],  # 只有封面
        [None, "x", {"codec_type": "audio"}],  # 非字典项跳过，不炸
    ],
)
def test_挑主视频流_挑不到就是None(streams):
    assert find_primary_video_stream(streams) is None


# ── probe_duration 的解析分支（喂假 stdout，不启进程）───────────────


def _feed_ffprobe_stdout(monkeypatch, stdout: str) -> None:
    """把 `run_ffprobe_unbounded` 换成"回一段给定 stdout"的假货——**只替 IO，不替解析**。

    ⚠️ 替的是**不过门**那条出口：`probe_duration` 走的就是无界路径，
    不是带门的 `run_ffprobe`。
    """

    async def fake_run_ffprobe(args, *, timeout_ms: int = FFPROBE_TIMEOUT_MS):  # noqa: ARG001
        return ToolResult(
            executable="fake-ffprobe", stdout=stdout, stderr="", returncode=0
        )

    monkeypatch.setattr(ffmpeg_tools, "run_ffprobe_unbounded", fake_run_ffprobe)


async def test_时长_从format读(monkeypatch, tmp_path):
    _feed_ffprobe_stdout(
        monkeypatch,
        '{"format": {"duration": "2.000000"}, "streams": [{"codec_type": "video"}]}',
    )
    assert await probe_duration(str(tmp_path / "any.mp4")) == 2.0


async def test_时长_format没有就退到流上(monkeypatch, tmp_path):
    _feed_ffprobe_stdout(
        monkeypatch,
        '{"format": {"duration": "N/A"}, "streams": [{"codec_type": "video", "duration": "7.5"}]}',
    )
    assert await probe_duration(str(tmp_path / "any.mp4")) == 7.5


async def test_时长_只认封面那条不算数(monkeypatch, tmp_path):
    stream_name = (
        '{"format": {}, "streams": ['
        '{"codec_type": "video", "disposition": {"attached_pic": 1}, "duration": "1"},'
        '{"codec_type": "video", "duration": "42"}]}'
    )
    _feed_ffprobe_stdout(monkeypatch, stream_name)
    assert await probe_duration(str(tmp_path / "any.mp3")) == 42.0


@pytest.mark.parametrize(
    "stdout",
    [
        "not json at all",
        "[]",  # 合法 JSON，但不是对象
        "null",
        '{"format": {"duration": "0.000000"}}',  # 0 → 当没有
        "",
    ],
)
async def test_时长_读不出来就回0(monkeypatch, tmp_path, stdout):
    _feed_ffprobe_stdout(monkeypatch, stdout)
    assert await probe_duration(str(tmp_path / "any.mp4")) == 0.0


async def test_时长_ffprobe没配也回0_不抛(monkeypatch, tmp_path):
    """没有 ffprobe 也不抛：时长回 0，不该让缩略图整条路 500，退回
    `poster_seek_seconds(0)` 那个 0.1 秒兜底。"""
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    target = tmp_path / "clip.mp4"
    target.write_bytes(b"not really an mp4")
    assert await probe_duration(str(target)) == 0.0


async def test_时长_ffprobe配了但报错也回0(monkeypatch, tmp_path):
    monkeypatch.setenv(ENV_FFPROBE_PATH, str(tmp_path / "missing-ffprobe.exe"))
    assert await probe_duration(str(tmp_path / "clip.mp4")) == 0.0


# ── 真跑组（没配就 skip）────────────────────────────────────────────


async def test_真ffmpeg_版本第一行认得出它是谁(tmp_path):
    require_ffmpeg()
    first_line = await ffmpeg_version()
    assert "ffmpeg" in first_line.lower()


async def test_真ffmpeg_参数透传与退出码(tmp_path):
    require_ffmpeg()
    result = await run_ffmpeg(["-version"])
    assert result.returncode == 0
    assert "ffmpeg" in result.stdout.lower()
    with pytest.raises(FfmpegFailedError) as captured:
        # `-i` 后面跟一个不存在的文件：真 ffmpeg 必以非 0 退出。
        await run_ffmpeg(["-i", str(tmp_path / "nope.mp4"), "-f", "null", "-"])
    assert captured.value.returncode != 0
    assert captured.value.stderr.strip() != ""


async def test_真ffprobe_读得到两秒(tmp_path):
    require_ffmpeg()
    require_ffprobe()
    video = make_test_video(tmp_path / "clip.mp4")
    duration = await probe_duration(str(video))
    # 容差不用太窄：这条要钉的是"读到了真实时长"，不是"容器时间基精确"。
    assert 1.5 < duration < 2.5


async def test_真ffprobe_坏文件回0(tmp_path):
    require_ffprobe()
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"\x00\x01\x02 not a container")
    assert await probe_duration(str(broken)) == 0.0


async def test_真ffmpeg_没显式配时_子进程走的是随包那份(monkeypatch, tmp_path):
    """★ `FFMPEG_PATH` 没设时，`resolve_executable` 给的就是**随包那份**（不是 PATH 上碰运气）。

    这里不断言"等于环境变量里的值"：没配也有兜底，`os.environ[...]` 那种写法在没配的
    机器上会直接 `KeyError`。
    本格只对"带包的世界"有意义：`vendor/ffmpeg/` 不在就 skip（没包时这一格问不出东西）。
    """
    bundled = bundled_path(TOOL_FFMPEG)
    if bundled is None:
        pytest.skip("no bundled ffmpeg under vendor/ffmpeg/; this case is about the bundled world")
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)

    assert resolve_executable(TOOL_FFMPEG) == bundled
    assert Path(bundled).is_file()
    assert isinstance(FfmpegError, type)  # 家族基类的存在性（异常分类的根）


def test_真ffmpeg_素材助手造得出可读文件(tmp_path):
    require_ffmpeg()
    video = make_test_video(tmp_path / "clip.mp4")
    assert video.stat().st_size > 0


def test_路径常量_命名固定():
    """两个环境变量名是 `FFMPEG_PATH` 与 `FFPROBE_PATH`，与产品代码一致。"""
    assert (ENV_FFMPEG_PATH, ENV_FFPROBE_PATH) == ("FFMPEG_PATH", "FFPROBE_PATH")
    assert Path(FAKE_EXECUTABLE).exists()  # 快组那个可执行文件确实在

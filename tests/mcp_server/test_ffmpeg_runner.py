r"""`ffmpeg_runner` 的五道护栏 —— **纯单元**（不打 HTTP、不起服务器）。

这一层是 `ffmpeg` 工具的执行体：护栏判错一格，agent 就会拿到一条本仓自己跑的
`-y out.mp4`（或者反过来说"不能拼接"却不拦）。所以每一道护栏各钉几条**正反都钉**的
用例——只钉"该拒的拒了"会放过"把该放行的也拒了"。

真跑 ffmpeg 的那几条（`-version`、找不到可执行文件）也在本文件；**产物那一趟**
（入册 ＋ 上画布）在 `test_media_tools.py` 里走真路由。
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

from mcp_server import ffmpeg_runner
from mcp_server.ffmpeg_runner import (
    AUDIO_PRESERVE_MESSAGE,
    DEFAULT_FFMPEG_TIMEOUT_MS,
    ENV_BUNDLED_CJK_FONT_PATH,
    ENV_FFMPEG_PATH,
    ENV_FFMPEG_TIMEOUT_MS,
    FfmpegError,
    MERGE_ERROR,
    check_ffmpeg_audio_preserve,
    check_ffmpeg_command,
    check_ffmpeg_drawtext,
    ffmpeg_executable,
    ffmpeg_timeout_ms,
    inject_bundled_cjk_font,
    is_dry_run,
    is_pure_audio_replacement_mux,
    resolve_output_ext,
    run_ffmpeg,
    strip_dash_y,
    strip_output_path_argument,
)


# ── 护栏 1：容器/编码器 ＋ 尾输出路径 ────────────────────────────────


@pytest.mark.parametrize(
    ("output_type", "args", "expected"),
    [
        ("video", ["-i", "a.mp4"], ".mp4"),
        ("image", ["-i", "a.png"], ".png"),
        ("audio", ["-i", "a.mp4"], ".mp3"),
        # `-c:a` 一族能把 audio 的扩展名拽走：扩展名跟着编码器走，不跟 output_type。
        ("audio", ["-i", "a.mp4", "-c:a", "aac"], ".m4a"),
        ("audio", ["-i", "a.mp4", "-codec:a", "libmp3lame"], ".mp3"),
        ("audio", ["-i", "a.mp4", "-acodec", "PCM_S16LE"], ".wav"),
        # 视频容器装得下 mp3：`.mp4` 收得住 `libmp3lame` 这类音频编码器。
        ("video", ["-i", "a.mp4", "-c:a", "libmp3lame"], ".mp4"),
    ],
)
def test_容器推导_output_type与音频编码器两条路(
    output_type: str, args: list[str], expected: str
) -> None:
    """改坏它：只认 `output_type` 的缺省扩展 —— `.m4a`/`.wav` 那几支永远轮不到。"""
    codecs: dict[str, str] = {}
    from mcp_server.ffmpeg_runner import parse_ffmpeg_codecs

    codecs = parse_ffmpeg_codecs(args)
    assert resolve_output_ext(output_type, codecs) == expected


def test_装不下的编码器当场拒并给修复提示() -> None:
    """改坏它：放行 ⇒ ffmpeg 自己报 container 错，而 agent 拿到的是三行 stderr 而不是提示。"""
    from mcp_server.ffmpeg_runner import parse_ffmpeg_codecs

    codecs = parse_ffmpeg_codecs(["-i", "a.mp4", "-c:a", "pcm_s16le"])
    with pytest.raises(FfmpegError) as caught:
        resolve_output_ext("video", codecs)
    message = str(caught.value)
    assert "ffmpeg 编解码器/容器不兼容" in message
    assert ".mp4 装不下音频编码" in message
    # 给的是**修法**（`output_type=audio` 与 `-c:a aac` 两句），不是光说"不行"。
    assert "output_type=audio" in message and "-c:a aac" in message


def test_尾输出路径被丢掉() -> None:
    """改坏它：不丢 ⇒ 命令行里出现两个输出位（服务端拼的那个 + 调用方写的那个）。

    ⚠️ 判据不是"报错拒"而是**丢掉**——输出位由服务端托管，调用方写的那个直接舍掉。
    """
    assert strip_output_path_argument(["-i", "in.mp4", "out.mp4"]) == ["-i", "in.mp4"]
    assert strip_output_path_argument(["-i", "in.mp4", "C:/x/out.wav"]) == ["-i", "in.mp4"]
    # 不是路径（没有已知后缀）⇒ 留着不动（可能是滤镜表达式之类）。
    assert strip_output_path_argument(["-i", "in.mp4", "scale=2"]) == [
        "-i",
        "in.mp4",
        "scale=2",
    ]
    # 尾位正好是 `-i` 的值 ⇒ **不**动它（那是输入，不是输出）。
    assert strip_output_path_argument(["-i", "in.mp4"]) == ["-i", "in.mp4"]


def test_覆盖位一律由服务端补() -> None:
    """改坏它：留着调用方的 `-y` ⇒ 位置不定的覆盖位（覆盖位由服务端先剥掉再自己补上）。"""
    assert strip_dash_y(["-y", "-i", "a.mp4", "-y"]) == ["-i", "a.mp4"]


# ── 护栏 2：命令面 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        (
            ["-i", "a.mp4", "-filter_complex=scale=2", "out.mp4"],
            "Invalid FFmpeg option syntax",
        ),
        (["-i", "a.mp4", "-filter_complex_script", "graph.txt"], "File-based FFmpeg filter"),
        (["-i", "a.mp4", "-/filter_complex", "scale=2"], "File-based FFmpeg filter"),
        (["-i", "a.mp4", "-vf"], "Missing filter expression"),
    ],
)
def test_过滤图那几支一律拒(args: list[str], fragment: str) -> None:
    """改坏它：放行等号写法/脚本文件 ⇒ 服务端"无法校验的图"直接进 ffmpeg。"""
    outcome = check_ffmpeg_command(args, "video")
    assert outcome.ok is False
    assert fragment in (outcome.error or "")


def test_视频拼接两条路都拒() -> None:
    """改坏它：`concat` 滤镜与 `concat:` 协议至少有一条漏网 —— 那是 `merge_videos` 的活。"""
    by_filter = check_ffmpeg_command(
        ["-i", "a.mp4", "-i", "b.mp4", "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]"],
        "video",
    )
    assert by_filter.ok is False and by_filter.error == MERGE_ERROR

    by_protocol = check_ffmpeg_command(["-f", "concat", "-i", "list.txt"], "video")
    assert by_protocol.ok is False and by_protocol.error == MERGE_ERROR


def test_纯音频的concat与dry_run放行() -> None:
    """改坏它：把"只拼音频"（`v=0`）或 dry-run 也拒 —— 这两支本该放行。"""
    audio_only = check_ffmpeg_command(
        ["-i", "a.m4a", "-i", "b.m4a", "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[a]"],
        "audio",
    )
    assert audio_only.ok is True
    probe = check_ffmpeg_command(
        ["-i", "a.mp4", "-i", "b.mp4", "-filter_complex", "concat=n=2:v=1:a=0", "-f", "null"],
        "video",
    )
    assert probe.ok is True


def test_dry_run与输入计数() -> None:
    """改坏它：`-f` 与 `null` 不相邻也算 —— 那条闸会宽到把 `-f mp4` 当探针。"""
    assert is_dry_run(["-i", "a.mp4", "-f", "null"]) is True
    assert is_dry_run(["-f", "mp4", "-i", "a.mp4"]) is False
    assert is_dry_run(["-f"]) is False


# ── 护栏 4a：CJK 字体注入 ───────────────────────────────────────────


def test_CJK文本没给字体时注入随包字体(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：不注入 ⇒ 中文 drawtext 出豆腐块（这一格判据就是为它设的）。"""
    monkeypatch.setenv(ENV_BUNDLED_CJK_FONT_PATH, "C:/fonts/NotoSansCJK.ttc")
    outcome = inject_bundled_cjk_font(
        ["-i", "a.mp4", "-vf", "drawtext=text='你好':x=10:y=10"],
        file_exists=lambda _path: True,
    )
    assert outcome.ok is True
    # `-i a.mp4 -vf <这里>`：被改写的是**滤镜那一格**（第 4 个），不是选项名那一格。
    assert "fontfile='C\\:/fonts/NotoSansCJK.ttc':" in outcome.args[3]
    assert outcome.args[3].startswith("drawtext=fontfile=")


def test_非CJK文本不注入() -> None:
    """改坏它：见到 drawtext 就注入 —— 英文那几张卡会平白多一个字体依赖。"""
    outcome = inject_bundled_cjk_font(
        ["-vf", "drawtext=text='hello':x=1"],
        font_path="C:/fonts/f.ttc",
        file_exists=lambda _path: True,
    )
    assert outcome.args == ("-vf", "drawtext=text='hello':x=1")


def test_已给字体就不动它() -> None:
    """改坏它：把调用方给的 `fontfile` 顶掉 —— 那是用户明确指定的字体。"""
    args = ("-vf", "drawtext=fontfile='C\\:/my.ttf':text='你好'")
    outcome = inject_bundled_cjk_font(
        args, font_path="C:/fonts/f.ttc", file_exists=lambda _path: True
    )
    assert outcome.args == args


def test_没配字体路径就跳过注入(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：没配也硬注入一个空路径 ⇒ ffmpeg 拿 `fontfile=''` 报错（没配就该跳过这一格）。"""
    monkeypatch.delenv(ENV_BUNDLED_CJK_FONT_PATH, raising=False)
    args = ("-vf", "drawtext=text='你好'")
    outcome = inject_bundled_cjk_font(args, file_exists=lambda _path: False)
    assert outcome.ok is True and outcome.args == args


def test_配了字体但盘上没有时拒() -> None:
    """改坏它：静默不注入 ⇒ 中文照样出豆腐块，而调用方以为已经处理过了。"""
    outcome = inject_bundled_cjk_font(
        ["-vf", "drawtext=text='你好'"],
        font_path="C:/fonts/missing.ttc",
        file_exists=lambda _path: False,
    )
    assert outcome.ok is False
    assert "bundled Noto Sans CJK SC font is unavailable" in (outcome.error or "")


# ── 护栏 4b：drawtext 检查 ──────────────────────────────────────────


def test_坏换行转义被拒() -> None:
    """改坏它：放行 ⇒ ffmpeg 把 `\\n` 渲染成一个字母 n（这个写法不是换行转义）。"""
    outcome = check_ffmpeg_drawtext(["-vf", "drawtext=text='上\\n下'"])
    assert outcome.ok is False
    assert "renders `\\n` as a literal" in (outcome.error or "")


def test_指空的fontfile被拒() -> None:
    """改坏它：放行 ⇒ 每个字都渲染成豆腐块（`□`），而且没有别的线索。"""
    outcome = check_ffmpeg_drawtext(
        ["-vf", "drawtext=fontfile='C\\:/gone.ttf':text='x'"],
        file_exists=lambda _path: False,
    )
    assert outcome.ok is False
    assert "does not exist on disk" in (outcome.error or "")
    assert "C:/gone.ttf" in (outcome.error or "")


def test_drawtext检查在正常命令上放行() -> None:
    """改坏它：正常命令也拒 —— 工具直接没人能用。"""
    assert check_ffmpeg_drawtext(["-i", "a.mp4", "-c", "copy"]).ok is True
    assert (
        check_ffmpeg_drawtext(["-vf", "drawtext=text='ok'"], file_exists=lambda _p: True).ok
        is True
    )


# ── 护栏 4c：音轨保持 ───────────────────────────────────────────────


def test_声明保音轨却重采样时拒() -> None:
    """改坏它：放行 ⇒ 生成的干净音轨被 concat 滤镜重采样，加进嘶声（声明保音轨就该挡住它）。"""
    args = [
        "-i",
        "a.mp4",
        "-i",
        "b.mp4",
        "-filter_complex",
        "[0:a]aresample=44100[a0];[1:a]aresample=44100[a1];[a0][a1]concat=n=2:v=0:a=1[out]",
        "-map",
        # ★ 这一格必须是**音频标签形状** `[…a…]`（判据只看这个形状，不看标签名）：
        # `[out]` 里没有 `a` ⇒ 第四条判据不成立、护栏放行（不是 bug，判据面本就如此）。
        "[aout]",
    ]
    # ⚠️ 触发词是 `preserve original audio` 这个**具体形状**（这个短语整段出现才算命中）：
    # "preserving" 这种屈折形式**不**命中——判据就此钉死，不擅自放宽。
    outcome = check_ffmpeg_audio_preserve(
        args, {"description": "preserve original audio while concatenating"}
    )
    assert outcome.ok is False and outcome.error == AUDIO_PRESERVE_MESSAGE


@pytest.mark.parametrize(
    "metadata",
    [
        None,
        {},
        {"description": "把两段接起来"},
        {"prompt": "join two clips"},
    ],
)
def test_没声明保音轨就不拦(metadata: object) -> None:
    """改坏它：默认就拦 ⇒ 只要多输入 + concat 滤镜就报错，正常混音也被挡。"""
    args = [
        "-i",
        "a.mp4",
        "-i",
        "b.mp4",
        "-filter_complex",
        "[0:a]aresample=44100[a0];[0:a][a0]concat=n=2:v=0:a=1[out]",
        "-map",
        "[out]",
    ]
    assert check_ffmpeg_audio_preserve(args, metadata).ok is True


def test_故意处理音频时不拦() -> None:
    """改坏它：有 `amix` 这类**故意**的音频滤镜还拦 —— 那是"我就是要重采样"的正当用法。"""
    args = [
        "-i",
        "a.mp4",
        "-i",
        "b.mp4",
        "-filter_complex",
        "[0:a]aresample=44100[a0];[a0][1:a]amix=inputs=2[out]",
        "-map",
        "[out]",
    ]
    assert check_ffmpeg_audio_preserve(args, {"description": "preserve audio"}).ok is True


# ── 嵌音形状识别 ────────────────────────────────────────────────────


def test_嵌音形状被认成两输入加copy视频() -> None:
    """改坏它：认不出 ⇒ 那条"必须给 replace_node_id"的闸形同虚设。"""
    assert (
        is_pure_audio_replacement_mux(
            ["-i", "v.mp4", "-i", "a.mp3", "-c:v", "copy", "-c:a", "aac"], "video"
        )
        is True
    )
    assert (
        is_pure_audio_replacement_mux(
            ["-i", "v.mp4", "-i", "x.mp4", "-c:v", "copy"], "video"
        )
        is False
    )
    assert (
        is_pure_audio_replacement_mux(
            ["-i", "v.mp4", "-i", "a.mp3", "-c:v", "libx264"], "video"
        )
        is False
    )


# ── 可执行文件 ＋ 真跑 ──────────────────────────────────────────────


def test_可执行文件四级兜底_env优先(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：只认环境变量 ⇒ 随包 vendor 那份永远用不上（本仓就靠它）。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, "D:/custom/ffmpeg.exe")
    assert ffmpeg_executable() == "D:/custom/ffmpeg.exe"


def test_可执行文件四级兜底_包内其次(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """env 没配 ⇒ 包内 `vendor/ffmpeg/`（随包定案）。"""
    bundle = tmp_path / "vendor" / "ffmpeg"
    bundle.mkdir(parents=True)
    bundled_exe = bundle / "ffmpeg.exe"
    bundled_exe.write_bytes(b"")

    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_runner, "bundled_dirs", lambda: (bundle,))
    monkeypatch.setattr(ffmpeg_runner, "path_on_system", lambda: "D:/path/ffmpeg.exe")

    assert ffmpeg_executable() == str(bundled_exe)


def test_可执行文件四级兜底_再次是系统PATH(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(
        ffmpeg_runner, "bundled_dirs", lambda: (tmp_path / "absent-bundle",)
    )
    monkeypatch.setattr(ffmpeg_runner, "path_on_system", lambda: "/usr/bin/ffmpeg")
    assert ffmpeg_executable() == "/usr/bin/ffmpeg"


def test_可执行文件四级兜底_都没有给人话(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """★ 不许回裸名让 spawn 去猜：三档都没有就当场给一句能照着做的错。"""
    absent = tmp_path / "absent-bundle"
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    monkeypatch.setattr(ffmpeg_runner, "bundled_dirs", lambda: (absent,))
    monkeypatch.setattr(ffmpeg_runner, "path_on_system", lambda: None)

    with pytest.raises(FfmpegError) as caught:
        ffmpeg_executable()
    message = str(caught.value)
    assert ENV_FFMPEG_PATH in message
    assert "PATH" in message
    assert "vendor" in message
    assert str(absent) in message


def test_超时读env同名同缺省(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：缺省值/解析口径变了 —— 一次长转码的等待时间就跟着变。"""
    monkeypatch.delenv(ENV_FFMPEG_TIMEOUT_MS, raising=False)
    assert ffmpeg_timeout_ms() == DEFAULT_FFMPEG_TIMEOUT_MS
    monkeypatch.setenv(ENV_FFMPEG_TIMEOUT_MS, "1500")
    assert ffmpeg_timeout_ms() == 1500
    monkeypatch.setenv(ENV_FFMPEG_TIMEOUT_MS, "0")
    assert ffmpeg_timeout_ms() == DEFAULT_FFMPEG_TIMEOUT_MS
    monkeypatch.setenv(ENV_FFMPEG_TIMEOUT_MS, "abc")
    assert ffmpeg_timeout_ms() == DEFAULT_FFMPEG_TIMEOUT_MS


async def test_真跑一次ffmpeg最短命令() -> None:
    """`-version`：真起子进程、真收输出（**最短的真往返**）。"""
    run = await run_ffmpeg(["-version"])
    assert run.returncode == 0
    assert "ffmpeg version" in run.stdout


async def test_空args与找不到可执行文件都是可读错() -> None:
    """改坏它：`IndexError` / `FileNotFoundError` 直接冒出去 —— agent 读到的是栈不是话。"""
    with pytest.raises(FfmpegError):
        await run_ffmpeg([])
    with pytest.raises(FfmpegError) as caught:
        await run_ffmpeg(["-version"], timeout_ms=1)
    assert "timed out" in str(caught.value)


async def test_找不到ffmpeg时点名环境变量(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：错误里不提 `FFMPEG_PATH` —— 调用方只知道"没装上"，不知道本仓怎么配。"""
    monkeypatch.setenv(ENV_FFMPEG_PATH, str(Path(sys.executable).parent / "nope-ffmpeg"))
    with pytest.raises(FfmpegError) as caught:
        await run_ffmpeg(["-version"])
    assert "FFMPEG_PATH" in str(caught.value)


# ── ★ 线程约束：可执行文件解析不许跑在事件循环线程 ──────────────────────
#
# 牙的判据：把 `executable = await asyncio.to_thread(ffmpeg_executable)` 改回
# 直调 ⇒ 红；恢复后绿。判法与 `test_memory_routes_threading.py` 同源：
# pytest-asyncio 循环线程 == 当前线程，`recorded[0] != threading.get_ident()`。


class _ResolverProbe(Exception):
    """哨兵：解析一被调到就收手——本用例只量线程，不真起 ffmpeg。"""


async def test_解析可执行文件跑在worker线程(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：`ffmpeg_executable`（PATH/包内探测）直跑在事件循环线程。"""
    recorded: list[int] = []

    def recorder() -> str:
        recorded.append(threading.get_ident())
        raise _ResolverProbe()

    monkeypatch.setattr(ffmpeg_runner, "ffmpeg_executable", recorder)

    with pytest.raises(_ResolverProbe):
        await run_ffmpeg(["-version"])

    assert recorded, "ffmpeg_executable 没被调到"
    assert recorded[0] != threading.get_ident(), (
        "ffmpeg_executable 直跑在事件循环线程上（阻塞 I/O 回归）"
    )

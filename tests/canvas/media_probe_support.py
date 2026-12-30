"""真 ffmpeg / ffprobe 才用得上的测试助手：造素材、读 JPEG 头。

Why 单开一个模块：`tests/canvas/test_thumbnail_service.py` 与
`tests/server/test_thumbnail_routes.py` 两处都要"造一个能抽出帧的真视频"和
"从 JPEG 字节里读出宽高"，抄两份 = 两处会各自漂（工程规范第 4 条）。
本模块**不是**测试文件（不匹配 `*_test.py`），pytest 不会收集它。

⚠️ **不设任何默认路径**：可执行文件一律经 `canvas.ffmpeg_tools.configured_path` 取。
**用户定案口径**：`FFMPEG_PATH` / `FFPROBE_PATH`（用户显式指定）优先 →
**包内 `vendor/ffmpeg/`** → **系统 PATH**；三档都没有才 `pytest.skip`——与产品代码同一口径。
所以"包内那份也不在、PATH 上也没有"的机器上，这些用例是 **skipped** 而不是 failed。

⚠️ **要模拟"三档都没有"**（例如验"没配 ⇒ 500"那一格）：只 `delenv` 已经不够了，
得同时把包内那份与 PATH 都藏起来——用本模块的 `hide_bundled_tools(monkeypatch)`
（只缺一个工具时 `keep=(TOOL_FFMPEG,)`，见它的 docstring）。
"""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

import pytest

from canvas import ffmpeg_tools
from canvas.ffmpeg_tools import (
    TOOL_FFMPEG,
    TOOL_FFPROBE,
    configured_path,
    resolve_executable,
)

# 一个**不可能存在**的路径：Windows 文件名里不许有 `<` `>`（POSIX 上也没人会建它）。
# 拿它当"随包那份被搬走了"的落点，比 `mkdtemp` 干净——不留残留目录，也不用清理。
ABSENT_VENDOR_DIR = Path("<no-bundled-ffmpeg>")

# `testsrc` 的图案会动，所以 0.1 秒处抽出来的帧不是纯色——这正是"抽帧位置对不对"
# 看得见的前提（拿一张纯黑帧做断言，抽在 0 秒还是 0.1 秒都看不出差别）。
TEST_VIDEO_SIZE = "320x240"
TEST_VIDEO_DURATION_SECONDS = 2
TEST_VIDEO_RATE = 10

TEST_AUDIO_FREQUENCY_HZ = 440
TEST_AUDIO_DURATION_SECONDS = 1

# `make_test_audio` 只写这个容器（见它的 docstring）。
_AUDIO_CONTAINER_SUFFIX = ".wav"

# JPEG 的 SOI/EOI 与 SOF 标记族（ITU-T T.81 B.2 节）。
JPEG_START_OF_IMAGE = b"\xff\xd8"
JPEG_END_OF_IMAGE = b"\xff\xd9"
JPEG_MARKER_PREFIX = 0xFF
# SOF0…SOF15 里 **不是** 帧头的那几个：C4=Huffman 表、C8=JPEG 扩展、CC=算术编码条件。
_JPEG_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# 无长度字段的标记：SOI/EOI 与 RST0…RST7。
_JPEG_STANDALONE_MARKERS = frozenset({0xD8, 0xD9, *range(0xD0, 0xD8)})


def ffmpeg_available() -> bool:
    """有可用的 ffmpeg 吗：env → 包内 → PATH（定案的三档）。"""
    return configured_path(TOOL_FFMPEG) is not None


def ffprobe_available() -> bool:
    return configured_path(TOOL_FFPROBE) is not None


def hide_bundled_tools(
    monkeypatch: pytest.MonkeyPatch, *, keep: tuple[str, ...] = ()
) -> None:
    """让**随包带的那份**在这条用例里不存在（`keep` 里点名的工具除外）。

    Why 必须单开一条：`configured_path` 有三档（env → 包内 → PATH），只 `delenv`
    再也造不出"都没有"这个状态——那几句断言会**真的跑起包内那份或 PATH 上那份 ffmpeg**，
    于是"没配 ⇒ 500"变成"真跑 ⇒ 另一个结局"，红得莫名其妙（**跑过 21 条翻红**；
    加 PATH 档后同一个坑会再犯一次，所以这里把 PATH 一并藏掉）。

    - `hide_bundled_tools(monkeypatch)` ⇒ 包内那份与 PATH 都不存在：
      `bundled_dirs()` 指到一个**不存在**的目录，走产品里"包内那份不在"那条真分支
      （`is_file()` 那道闸）；`path_on_system()` 一律回 `None`。
    - `hide_bundled_tools(monkeypatch, keep=(TOOL_FFMPEG,))` ⇒ 假装只带了 ffmpeg：
      这一格要的是"ffprobe 没配"而**不是**"目录整个不在"，所以改把 `bundled_path`
      里那一个工具换成"没有"——**另一条机制**，因为前者藏不了单个工具。
      PATH 照样藏掉（否则 ffprobe 会从 PATH 上被找回来）。
    """
    if keep:
        real_bundled_path = ffmpeg_tools.bundled_path

        def without_kept(tool: str) -> str | None:
            return real_bundled_path(tool) if tool in keep else None

        monkeypatch.setattr(ffmpeg_tools, "bundled_path", without_kept)
    else:
        monkeypatch.setattr(ffmpeg_tools, "bundled_dirs", lambda: (ABSENT_VENDOR_DIR,))
    monkeypatch.setattr(ffmpeg_tools, "path_on_system", lambda tool: None)


def require_ffmpeg() -> None:
    if not ffmpeg_available():
        pytest.skip("no ffmpeg: FFMPEG_PATH is unset and the bundled copy is missing")


def require_ffprobe() -> None:
    if not ffprobe_available():
        pytest.skip("no ffprobe: FFPROBE_PATH is unset and the bundled copy is missing")


def _run_tool(tool: str, args: list[str]) -> None:
    """同步跑一次（测试里造素材用；产品代码那条异步链路走 `run_tool`）。"""
    completed = subprocess.run(  # noqa: S603 —— 参数是列表，不经 shell
        [resolve_executable(tool), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"{tool} failed to build a fixture (exit {completed.returncode}): "
            f"{completed.stderr[-500:]}"
        )


def make_test_video(
    destination: Path,
    *,
    duration_seconds: float = TEST_VIDEO_DURATION_SECONDS,
) -> Path:
    """造一段真视频（`testsrc` 图案 + `mpeg4` 内置编码器）。

    Why 用 `mpeg4` 而不是 `libx264`：内置编码器在**任何**构建里都在，
    而这里要验的"抽帧/缩放/编码"三件事与编码器无关——素材能不能造出来
    不该取决于哪个第三方库被编进了那份 ffmpeg。
    """
    require_ffmpeg()
    _run_tool(
        TOOL_FFMPEG,
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={TEST_VIDEO_SIZE}:rate={TEST_VIDEO_RATE}"
            f":duration={duration_seconds}",
            "-c:v",
            "mpeg4",
            "-q:v",
            "5",
            str(destination),
        ],
    )
    return destination


def make_test_audio(
    destination: Path,
    *,
    duration_seconds: float = TEST_AUDIO_DURATION_SECONDS,
) -> Path:
    """造一段真音频（440Hz 正弦 + 无损 PCM，`showwavespic` 一定画得出波形）。

    只写 WAV：`pcm_s16le` 是内置编码器，而 `.mp3` 这类容器要**第三方**编码器
    （libmp3lame）——它不在"任何构建里都在"那一类里（同 `make_test_video` 那条取舍）。
    容器不影响被测那一步（服务只看扩展名选分支，参数只有 `-i <path>` + 滤镜），
    所以这里用 WAV，而把"扩展名对不对"留给快组用例。
    """
    require_ffmpeg()
    if destination.suffix.lower() != _AUDIO_CONTAINER_SUFFIX:
        raise AssertionError(
            f"make_test_audio 只写 {_AUDIO_CONTAINER_SUFFIX}（pcm_s16le 是内置编码器；"
            f"压缩容器要第三方编码器，不该让素材能不能造出来取决于它）：收到 "
            f"{destination.name}"
        )
    _run_tool(
        TOOL_FFMPEG,
        [
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={TEST_AUDIO_FREQUENCY_HZ}:duration={duration_seconds}",
            "-c:a",
            "pcm_s16le",
            str(destination),
        ],
    )
    return destination


def read_jpeg_size(path_or_bytes: Path | bytes) -> tuple[int, int]:
    """从 JPEG 字节里读出 `(宽, 高)` —— 纯 Python 解析，**不借 ffprobe**。

    Why 自己解析而不是问 ffprobe：这是"产物到底是不是一张 160x120 的 JPEG"
    的**独立证据**。拿被测工具的兄弟工具去验被测工具，两者一起错就一起看不见。
    解析走 ITU-T T.81 的标记段：SOI → 逐个标记 → SOF 里的高/宽字段。

    收 `bytes` 是为了直接验**出网的那些字节**（`response.content`），
    而不必先落一个临时文件再读回来。
    """
    data = (
        path_or_bytes
        if isinstance(path_or_bytes, bytes)
        else Path(path_or_bytes).read_bytes()
    )
    label = "<bytes>" if isinstance(path_or_bytes, bytes) else path_or_bytes
    if not data.startswith(JPEG_START_OF_IMAGE):
        raise AssertionError(
            f"{label} is not a JPEG (starts with {data[:4]!r}, no SOI marker)"
        )
    if not data.endswith(JPEG_END_OF_IMAGE):
        raise AssertionError(f"{label} is a truncated JPEG (no EOI marker)")
    index = len(JPEG_START_OF_IMAGE)
    while index + 1 < len(data):
        if data[index] != JPEG_MARKER_PREFIX:
            raise AssertionError(
                f"{label} is not a valid JPEG (expected a marker at offset {index})"
            )
        marker = data[index + 1]
        if marker in _JPEG_STANDALONE_MARKERS:
            index += 2
            continue
        if index + 4 > len(data):
            break
        segment_length = struct.unpack(">H", data[index + 2 : index + 4])[0]
        if marker in _JPEG_SOF_MARKERS:
            # 段内布局：长度(2) 精度(1) 高(2) 宽(2) —— **高在前**。
            height, width = struct.unpack(">HH", data[index + 5 : index + 9])
            return width, height
        index += 2 + segment_length
    raise AssertionError(f"{label} has no SOF marker (cannot read its size)")

"""视频流两族测试（服务层 + 路由层）共用的助手：造 h264 素材、纯 Python 读 MP4 结构。

Why 单开一个模块：`tests/canvas/test_video_stream_service.py` 与
`tests/server/test_video_stream_routes.py` 两处都要"造一个 **h264** 的 mp4"和
"不看 ffprobe 就读出产物的结构"（工程规范第 4 条：>3 行的重复必须抽取）。
本模块**不是**测试文件（不匹配 `*_test.py`），pytest 不会收集它。

⚠️ 为什么不并进 `media_probe_support.py`：那里**故意**只用内置编码器
（`mpeg4`，"素材造不造得出来不该取决于第三方库"）。这一族测的正是
"h264 才走 direct"，所以非 libx264 不可——两条取舍各自成立，别混。
"""

from __future__ import annotations

import struct
import subprocess
from pathlib import Path

import pytest

from canvas.ffmpeg_tools import TOOL_FFMPEG, resolve_executable
from media_probe_support import require_ffmpeg

# 与 `media_probe_support` 的素材同尺寸同帧率（两族用例里"是不是这段素材"看得出一致性）。
H264_TEST_SIZE = "320x240"
H264_TEST_RATE = 10
H264_TEST_DURATION_SECONDS = 2

# MP4 顶层 box：`[长度(4)][类型(4)]`（ISO/IEC 14496-12 的 4.2 节）。
BOX_HEADER_SIZE = 8
# `avc1`（VisualSampleEntry，ISO/IEC 14496-12 的 8.5.2 节）内部的字段布局，**从类型串算起**：
#   [长度 4][类型 "avc1" 4] ← 锚点在这儿
#   [reserved 6][data_reference_index 2][pre_defined 2][reserved 2][pre_defined[3] 12]
#   [width 2][height 2] …
# ⇒ 宽在 4+6+2+2+2+12 = **28**（相对**盒起点**算才是 32 —— 第一版就栽在这个 4 字节上）。
AVC1_SIZE_OFFSET = 28


def make_h264_video(
    destination: Path,
    *,
    size: str = H264_TEST_SIZE,
    rate: int = H264_TEST_RATE,
    duration_seconds: float = H264_TEST_DURATION_SECONDS,
) -> Path:
    """造一段真 h264/yuv420p 的 mp4（无音轨）。

    构建里没有 libx264 就 **skip**：这四段参数**由产品实现固定**，
    不是我们的选择——环境满足不了它，这一格报 skip 比报 fail 诚实。
    """
    require_ffmpeg()
    completed = subprocess.run(  # noqa: S603 —— 参数是列表，不经 shell
        [
            resolve_executable(TOOL_FFMPEG),
            "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi",
            "-i", f"testsrc=size={size}:rate={rate}:duration={duration_seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-an", str(destination),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.returncode != 0:
        pytest.skip(
            "this ffmpeg build cannot encode h264/libx264, which the original "
            f"transcode arguments require: {completed.stderr[-200:]}"
        )
    return destination


def mp4_top_level_boxes(data: bytes) -> list[tuple[str, int]]:
    """走一遍 MP4 顶层 box 链 → `[(类型, 长度)]`。

    Why 自己解而不是问 ffprobe：ffprobe 是被测工具的兄弟——两者一起错就一起看不见。
    这一格要证明的是"产物是个真 MP4，而且 `moov` 在 `mdat` **前面**"
    （`-movflags +faststart` 的全部意义，也是"边下播"能秒开的前提）。
    """
    boxes: list[tuple[str, int]] = []
    offset = 0
    while offset + BOX_HEADER_SIZE <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        box_type = data[offset + 4 : offset + BOX_HEADER_SIZE].decode("latin-1")
        boxes.append((box_type, length))
        if length < BOX_HEADER_SIZE:  # 0 = "到文件尾"，别的都是坏数据
            break
        offset += length
    return boxes


def _first_box_end(data: bytes) -> int:
    """第一个顶层 box 的结尾（正常是 `ftyp`）——`avc1` 搜索必须从它**之后**开始。

    ⚠️ 踩过：ffmpeg 写的 `ftyp` 把 `avc1` 列在**兼容品牌**里
    （`…major_brand…minor_version…avc1mp41`），于是裸 `data.find(b"avc1")`
    命中的是文件第 24 字节那个品牌串，读出来的是 `(0, 0)`——一个"看起来跑通了"的假证据。
    """
    if len(data) < BOX_HEADER_SIZE:
        return 0
    length = struct.unpack(">I", data[:4])[0]
    return length if BOX_HEADER_SIZE <= length <= len(data) else 0


def mp4_video_size(data: bytes) -> tuple[int, int]:
    """从 `avc1` 样本描述里读出 `(宽, 高)`——纯 Python，不借 ffprobe。

    用来证明"缩放真的发生了"（`-vf scale=…` 有没有生效），而不是只看命令里带了参数。
    """
    index = data.find(b"avc1", _first_box_end(data))
    if index < 0:
        raise AssertionError("no avc1 box: the stream is not an AVC/H.264 video track")
    payload = index + AVC1_SIZE_OFFSET
    if payload + 4 > len(data):
        raise AssertionError("truncated avc1 box")
    width, height = struct.unpack(">HH", data[payload : payload + 4])
    return width, height

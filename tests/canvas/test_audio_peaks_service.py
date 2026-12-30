"""波形服务（`src/canvas/audio_peaks_service.py`）的测试。

## 期望值的出处

- **用例表**：分桶、夹紧、JSON 文本形状三组期望值都来自
  `tests/canvas/audio_peaks_cases.py` 的 `BUCKET_CASES`、`CLAMP_CASES`、
  `JSON_SHAPE_CASES`——这三组用例直接消费那几张表，不在用例里重算期望值。
- **符号对照**：正文里对被测实现的引用写成「`路径` 的 `符号名`」。
- **真 ffmpeg**：最后一段走真子进程；环境里找不到可执行文件（env 与随包目录
  都没有）就 skip。

## 这一族钉的是什么

`bucket_pcm_int16` 与 `parse_peaks_buckets` 是**纯函数**，逐格比对用例表；
`run_ffmpeg_pcm` 是**真子进程**，用 `sys.executable -c` 当替身进程钉
"二进制 stdout / 三种失败 / 越限即杀"；服务层钉缓存键、命中判据、去重、
以及**它与缩略图共用同一道作业门**。
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import struct
from pathlib import Path

import pytest

from canvas import audio_peaks_service
from canvas.audio_peaks_service import (
    DEFAULT_PEAKS_BUCKETS,
    FFMPEG_PCM_MAX_BYTES,
    FFMPEG_PCM_STDERR_MAX_BYTES,
    FFMPEG_PCM_TIMEOUT_MS,
    INT16_FULL_SCALE,
    MAX_PEAKS_BUCKETS,
    MIN_PEAKS_BUCKETS,
    PCM_BYTES_PER_SAMPLE,
    PEAKS_DIR_NAME,
    PEAKS_MEDIA_TYPE,
    PEAKS_SAMPLE_RATE,
    AudioPeaksInvalidBucketsError,
    AudioPeaks,
    AudioPeaksUnsupportedTypeError,
    FfmpegPcmOutputTooLargeError,
    FfmpegPcmTimeoutError,
    bucket_pcm_int16,
    build_peaks_argv,
    get_audio_peaks_service,
    parse_peaks_buckets,
    peaks_json,
    run_ffmpeg_pcm,
)
from canvas.ffmpeg_tools import (
    ENV_FFMPEG_PATH,
    FfmpegFailedError,
    FfmpegNotConfiguredError,
    FfmpegNotFoundError,
)
from canvas.thumbnail_service import (
    THUMBNAIL_DIR_NAME,
    ThumbnailBusyError,
    ThumbnailPathTraversalError,
    Thumbnail,
    ThumbnailSourceNotFoundError,
    get_thumbnail_service,
    number_to_text,
)

# 语料与测试助手都是**同目录**模块（本仓库 `tests/` 下没有 `__init__.py`、
# 也没有 conftest.py，pytest 默认的 prepend 导入模式会把本目录塞进 sys.path
# ——`tests/canvas/test_thumbnail_service.py` 同样直接
# `from media_probe_support import`，导入方式一致）。
from audio_peaks_cases import (
    BUCKET_CASES,
    CLAMP_CASES,
    JSON_SHAPE_CASES,
    WHOLE_PAYLOAD_BUCKETS,
    WHOLE_PAYLOAD_JS_TEXT,
    WHOLE_PAYLOAD_SAMPLES,
)
from media_probe_support import hide_bundled_tools, make_test_audio, require_ffmpeg

# ── 助手 ────────────────────────────────────────────────────────────


def int16_bytes(values: list[int], trailing_bytes: int = 0) -> bytes:
    """把有符号 16 位样本按**小端**（s16le）打成字节。

    ⚠️ 显式 `<`：`array("h").tobytes()` 用的是宿主字节序，在大端机器上会喂出
    另一种输入，而那正是被测函数要处理的输入（它会 byteswap），
    于是"素材"与"被测物"一起漂、用例还绿。
    """
    packed = struct.pack(f"<{len(values)}h", *values) if values else b""
    return packed + bytes([0xFF] * trailing_bytes)


PCM_SAMPLES = [0, 1000, -1000, 32767, -32768]


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """真工作区：`<ws>/media/` 下放素材，缓存落在 `<ws>/.stardust/.peaks/`。"""
    ws = tmp_path / "workspace"
    (ws / "media").mkdir(parents=True)
    return ws


@pytest.fixture
def thumbnails(workspace: Path) -> Thumbnail:
    """被测服务**包的**那个缩略图服务（门与根目录都在它身上）。

    Why 测试里自己造这两个对象、而不是 `get_audio_peaks_service`：本文件要看的
    是"服务层行为"，而 `get_audio_peaks_service` 是一张按 realpath 键的
    进程级表——逐个用例去那里取会带上跨用例的状态。
    """
    return Thumbnail(workspace)


@pytest.fixture
def service(thumbnails: Thumbnail) -> AudioPeaks:
    return AudioPeaks(thumbnails)


def seed_audio(workspace: Path, name: str = "tone.wav") -> Path:
    path = workspace / "media" / name
    path.write_bytes(b"seeded-not-really-audio")
    return path


def fake_pcm(monkeypatch, values: list[int], calls: list | None = None):
    """把真 ffmpeg 换成"直接回一段 PCM"的假货；`ffmpeg_executable()` 仍走真路径。

    打这一层桩而不是打 `bucket_pcm_int16`：要钉的是**服务层的编排**
    （缓存 / 去重 / 过门 / 落盘），解码那件事已经由语料 A 段逐格钉过，
    真解码留给最后一段。
    """

    async def runner(executable: str, args, *, timeout_ms: int = FFMPEG_PCM_TIMEOUT_MS):
        if calls is not None:
            calls.append((executable, list(args), timeout_ms))
        return int16_bytes(values)

    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", runner)
    monkeypatch.setenv(ENV_FFMPEG_PATH, "fake-ffmpeg-for-tests")
    return runner


def cache_files(workspace: Path) -> list[Path]:
    directory = workspace / THUMBNAIL_DIR_NAME / PEAKS_DIR_NAME
    if not directory.is_dir():
        return []
    return sorted(directory.iterdir())


def payloads_for(workspace: Path, values: list[int], buckets: int) -> dict:
    """按被测实现算一遍期望载荷（只在**已有语料钉住的两件**之上拼装）。"""
    samples = int16_bytes(values)
    peaks = bucket_pcm_int16(samples, len(values), buckets)
    return {"peaks": [peaks], "duration": len(values) / PEAKS_SAMPLE_RATE}


# ── A. 分桶取峰：逐格比对用例表 ─────────────────────────────────────


@pytest.mark.parametrize(
    "samples,buckets,trailing_bytes,expected",
    [case[1:] for case in BUCKET_CASES],
    ids=[case[0] for case in BUCKET_CASES],
)
def test_分桶取峰_与输出表逐格相等(
    samples: list[int], buckets: int, trailing_bytes: int, expected: list[float]
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `bucket_pcm_int16` 在 20 组输入上的取峰结果。

    这 20 行覆盖：空、单样本（0 / ±1 / ±满量程）、桶多于样本、桶等于样本、
    桶少于样本、余数不整（7→3、10→4、10→3、49→11）、**打平先来赢**（正反两行）、
    负的绝对值更大、全零、零里夹峰、桶内撞上 -32768、静音后有声、奇数尾随字节、
    **末桶尾巴上的峰值**（末桶必须收到 `total_samples`，否则尾巴上的峰值会丢）。
    """
    raw = int16_bytes(samples, trailing_bytes)
    total_samples = len(raw) // PCM_BYTES_PER_SAMPLE
    assert bucket_pcm_int16(raw, total_samples, buckets) == expected


def test_分桶_字节不够时响亮抛错() -> None:
    """内部不一致要**抛**，不许静默按短的算（那会给出"看着像对"的波形）。

    到不了：调用方按 `len(samples) // 2` 算 `total_samples`。到了就是有人
    改了那个算法——那时宁可 500，也别发一条悄悄短了一截的波形。
    """
    with pytest.raises(ValueError, match="need 4 bytes for 2 samples, got 2"):
        bucket_pcm_int16(b"\x01\x00", 2, 50)


def test_分桶_样本比桶少时不出现空桶() -> None:
    """`src/canvas/audio_peaks_service.py` 的 `bucket_pcm_int16` 里
    `effective_buckets = min(buckets, total_samples)` 单钉一条。

    语料 A 段里 `buckets-gt-samples` 已覆盖同一条，这里保留**一个最小例子**，
    让"桶数被样本数压回去"这件事在名字上就看得见（不然翻语料表要数半天）。
    """
    assert bucket_pcm_int16(int16_bytes([1, 2, 3]), 3, 4096) == [
        1 / INT16_FULL_SCALE,
        2 / INT16_FULL_SCALE,
        3 / INT16_FULL_SCALE,
    ]


# ── B. buckets 解析：逐格比对用例表 ─────────────────────────────────


@pytest.mark.parametrize(
    "raw_value,expected",
    [case[1:] for case in CLAMP_CASES],
    ids=[case[0] for case in CLAMP_CASES],
)
def test_buckets解析_与输出表逐格相等(raw_value: object, expected: int) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `parse_peaks_buckets` 的 23 组取值。

    含四格**超长数字串**：JS 的 `parseInt` 把十进制数字收进 float64，310 位
    以上溢出成 `±Infinity`；那四格正是"夹紧"救回来的格子（正 → 4096、负 → 50）。
    本仓库的 `js_parse_int` 在那一格会抛 `OverflowError`，本函数按符号收口。
    """
    assert parse_peaks_buckets(raw_value) == expected


def test_buckets解析_缺省那格是200而不是下限() -> None:
    """假值走默认 200 那一支，**不进**下限夹紧。

    这一格单钉一次是因为"没给 buckets"与"给了 0"两条路都该是 200，
    而 0 会先落到假值分支——`"0"` 是真值、走 parseInt → 50；Python 的 `0`
    是假值 → 200。
    """
    assert parse_peaks_buckets(None) == DEFAULT_PEAKS_BUCKETS
    assert parse_peaks_buckets("") == DEFAULT_PEAKS_BUCKETS
    assert parse_peaks_buckets(0) == DEFAULT_PEAKS_BUCKETS
    assert parse_peaks_buckets("0") == MIN_PEAKS_BUCKETS


# ── C. JSON 文本：数字形状 ──────────────────────────────────────────


@pytest.mark.parametrize(
    "value,js_text,our_text,same_shape",
    [case[1:] for case in JSON_SHAPE_CASES],
    ids=[case[0] for case in JSON_SHAPE_CASES],
)
def test_json数字形状_与前端的读数逐格对照(
    value: float, js_text: str, our_text: str, same_shape: bool
) -> None:
    """`JSON.stringify` 形状（语料 C 段）：①我们写出什么 ②与 JS 同不同形。

    第 ② 条断言是**已知差异**：`one-over-32768` / `three-over-32768` 两行明知
    不同形（`1e-7…1e-4` 那一带 JS 用定点、Python 用指数），数值恒等、文本异形。
    把它写成断言而不是注释，是为了让"哪天有人换了数字渲染"当场响——
    那时这两行要么一起变绿（好事，说明对齐了），要么多出新的不同形行。
    """
    assert (our_text == js_text) is same_shape
    assert (
        peaks_json({"peaks": [[value]], "duration": 0})
        == f'{{"peaks":[[{our_text}]],"duration":0}}'
    )


def test_整份载荷文本_与输出表同一串() -> None:
    """语料 C 段最后一行：`{"peaks":[[0,-1]],"duration":0.0005}`。

    ⚠️ 这串是**整条链路**的落点：`0` 不是 `0.0`、`-1` 不是 `-1.0`、
    `0.0005` 不是 `5e-04`。缓存文件与响应体用的是**同一串**（两处都走
    `peaks_json`），所以这一条同时钉住落盘与出网。
    """
    samples = WHOLE_PAYLOAD_SAMPLES
    peaks = bucket_pcm_int16(
        int16_bytes(samples), len(samples), WHOLE_PAYLOAD_BUCKETS
    )
    text = peaks_json(
        {"peaks": [peaks], "duration": len(samples) / PEAKS_SAMPLE_RATE}
    )
    assert text == WHOLE_PAYLOAD_JS_TEXT


# ── D. ffmpeg 参数 ──────────────────────────────────────────────────


def test_ffmpeg参数_逐格固定() -> None:
    """`src/canvas/audio_peaks_service.py` 的 `build_peaks_argv`：**顺序与每一格**
    都固定，一个参数都不许挪。

    ⚠️ `-ar` 那一格是 `str(PEAKS_SAMPLE_RATE)`，而 `PEAKS_SAMPLE_RATE` 是 int
    （`8_000`）——`str(8_000)` 是 `"8000"`。Python 若把常量写成 `8000.0`，
    `str()` 会给 `"8000.0"`：ffmpeg 仍能收，但 argv 形状变了。所以这一条断言
    顺带钉住"常量必须是 int"。
    """
    assert build_peaks_argv("C:/ws/media/tone.wav") == [
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        "C:/ws/media/tone.wav",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "8000",
        "-map",
        "0:a",
        "-c:a",
        "pcm_s16le",
        "-f",
        "s16le",
        "-",
    ]


def test_上限定值_固定那批数字() -> None:
    """`src/canvas/audio_peaks_service.py` 常量区的
    `MIN_PEAKS_BUCKETS` / `MAX_PEAKS_BUCKETS` / `PEAKS_SAMPLE_RATE` /
    `FFMPEG_PCM_TIMEOUT_MS` / `FFMPEG_PCM_MAX_BYTES` /
    `FFMPEG_PCM_STDERR_MAX_BYTES` / `DEFAULT_PEAKS_BUCKETS` /
    `PEAKS_MEDIA_TYPE` / `PEAKS_DIR_NAME`。

    Why 单列一条：这几组数各有各的后果（夹紧边界、采样率进 argv、
    超时与两个字节上限），散在别处看不出它们是同一组契约值。
    """
    assert (MIN_PEAKS_BUCKETS, MAX_PEAKS_BUCKETS) == (50, 4096)
    assert PEAKS_SAMPLE_RATE == 8_000
    assert (FFMPEG_PCM_TIMEOUT_MS, FFMPEG_PCM_MAX_BYTES, FFMPEG_PCM_STDERR_MAX_BYTES) == (
        30_000,
        64 * 1024 * 1024,
        2_000,
    )
    assert (DEFAULT_PEAKS_BUCKETS, PEAKS_MEDIA_TYPE, PEAKS_DIR_NAME) == (
        200,
        "audio-peaks",
        ".peaks",
    )


# ── E. run_ffmpeg_pcm：真子进程 ─────────────────────────────────────


class _ChunkedReader:
    """按块吐字节的假管道：模拟 `StreamReader.read()` **分多次**返回。

    Why 要这个替身：真管道上"一次 read 返回多少"由系统说了算，用例没法控制；
    而"上限是**总量**还是**每块**"这件事只有分块到达时才看得出差别
    （把 `room = limit` 写成每块重置，这条用例**全绿**，因为真 stderr 一次就
    把 6000 字节全给了我们，两种写法同形）。
    """

    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self.read_calls = 0

    async def read(self, _size: int) -> bytes:
        self.read_calls += 1
        return self._chunks.pop(0) if self._chunks else b""


def test_读干管道_上限是总量不是每块() -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_drain` 里
    `room = limit - kept_bytes`：**累加着算**，不是"每块都给满 limit"。

    4 块 × 700 字节、上限 2000：留下的是**头 2000 字节**，不是 2800。
    越限只回调**一次**（`overflowed` 标志只让它发一次）。
    """
    reader = _ChunkedReader([b"a" * 700] * 4)
    calls: list[str] = []
    kept, overflowed = asyncio.run(
        audio_peaks_service._drain(reader, 2000, on_overflow=lambda: calls.append("kill"))
    )
    assert kept == b"a" * 2000
    assert overflowed is True
    assert calls == ["kill"]
    # 越限之后**继续读到 EOF**（不排空管道会把子进程卡在写上）
    assert reader.read_calls == 5


def test_读干管道_没到上限就全留下且不回调() -> None:
    """反面那一格：上限内全部保留、`overflowed` 是 `False`、回调**一次都不发**。"""
    reader = _ChunkedReader([b"b" * 700] * 2)
    calls: list[str] = []
    kept, overflowed = asyncio.run(
        audio_peaks_service._drain(reader, 2000, on_overflow=lambda: calls.append("kill"))
    )
    assert kept == b"b" * 1400
    assert overflowed is False
    assert calls == []


def test_找不到可执行文件_句子告诉人设哪个变量(tmp_path: Path) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `run_ffmpeg_pcm`：可执行文件不存在
    （ENOENT）时抛 `FfmpegNotFoundError`，句子固定。
    """
    missing = str(tmp_path / "definitely-not-here.exe")
    with pytest.raises(FfmpegNotFoundError) as caught:
        asyncio.run(run_ffmpeg_pcm(missing, []))
    assert str(caught.value) == (
        f'ffmpeg 在 "{missing}" 处找不到。请安装 ffmpeg，或设置 FFMPEG_PATH 环境变量。'
    )


def test_运行成功_stdout是原样的二进制字节() -> None:
    """**这条是这一层存在的理由**：`ffmpeg_tools.run_tool` 会把 stdout 按 utf-8
    解出来，s16le 的字节过那一跳就烂了。这里回的是**同一串字节**。

    用 `sys.executable -c` 当替身进程：它写的是 `bytes(range(256))`，
    正好含全部高位字节（0x80-0xFF）与 NUL——utf-8 解码必然替换。
    """
    script = (
        "import sys; sys.stdout.buffer.write(bytes(range(256))); sys.stdout.flush()"
    )
    payload = asyncio.run(
        run_ffmpeg_pcm(_python_executable(), ["-c", script])
    )
    assert payload == bytes(range(256))
    assert len(payload) == 256


def test_非零退出_句子带退出码与stderr() -> None:
    """`src/canvas/audio_peaks_service.py` 的 `run_ffmpeg_pcm`：非零退出抛
    `FfmpegFailedError`，句子带退出码与 stderr。
    """
    script = "import sys; sys.stderr.write('boom-boom'); sys.exit(3)"
    with pytest.raises(FfmpegFailedError) as caught:
        asyncio.run(run_ffmpeg_pcm(_python_executable(), ["-c", script]))
    assert caught.value.returncode == 3
    assert caught.value.stderr == "boom-boom"
    assert "ffmpeg 退出码 3：boom-boom" in str(caught.value)


def test_stderr上限2000字节_留下了头2000字节() -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_drain` 配
    `FFMPEG_PCM_STDERR_MAX_BYTES`：到上限就不再收，**只留前 2000 字节**。

    喂 6000 字节：多了会**只留头部**（不是丢头部、也不是全留）。
    超出的部分照旧**读掉**（不排空管道会让子进程卡在写上）——这条由
    "子进程正常退出、我们拿到退出码"间接钉住：真卡住的话这个用例会挂。
    """
    script = (
        "import sys\n"
        "sys.stderr.write('a' * 6000)\n"
        "sys.stderr.flush()\n"
        "sys.exit(2)\n"
    )
    with pytest.raises(FfmpegFailedError) as caught:
        asyncio.run(run_ffmpeg_pcm(_python_executable(), ["-c", script]))
    assert caught.value.stderr == "a" * FFMPEG_PCM_STDERR_MAX_BYTES


def test_超时_被杀且句子是PCM那一句(monkeypatch) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `run_ffmpeg_pcm` 超时那一支：
    句子是 PCM 自己那一句。

    ⚠️ 与 `ffmpeg_tools.FfmpegTimeoutError` 的句子**不同**（那句是
    `ffmpeg 在 …ms 后超时，已被终止。`）——这里单独一句，不套用
    同族那一个。
    ⚠️ 替身进程睡 30 秒、超时 250ms：`kill` 若失效，本用例会先挂住约 30 秒
    （红得很丑，不是干脆的红）。
    """
    script = "import time; time.sleep(30)"
    with pytest.raises(FfmpegPcmTimeoutError) as caught:
        asyncio.run(
            run_ffmpeg_pcm(_python_executable(), ["-c", script], timeout_ms=250)
        )
    assert str(caught.value) == "ffmpeg PCM 解码在 250ms 后超时"


def test_超限_越限那一刻就要求杀掉子进程(monkeypatch) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_drain` 越限回调接
    `_kill_if_running`：**当场杀**。

    上限压到 4 KiB（不然要喂 64 MiB；上限是模块常量，两边读的是同一个值）。
    替身进程要写 4 MiB —— 远多于上限，也远多于一个管道缓冲。

    ⚠️ 断言打在 `_kill_if_running` 上（**要求杀**），不是"进程真的死了"：
    后者在测试进程里观察不到（我们手里没有 handle；4 MiB 那截子进程写完就
    卡在管道上，杀与不杀对返回值同形）。真杀那一步由超时用例的
    "`await process.wait()` 能返回"间接钉住。
    """
    killed: list[object] = []
    monkeypatch.setattr(audio_peaks_service, "_kill_if_running", killed.append)
    monkeypatch.setattr(audio_peaks_service, "FFMPEG_PCM_MAX_BYTES", 4096)
    script = (
        "import sys\n"
        "chunk = b'\\x00' * 65536\n"
        "for _ in range(64):\n"
        "    sys.stdout.buffer.write(chunk)\n"
        "sys.stdout.flush()\n"
    )
    with pytest.raises(FfmpegPcmOutputTooLargeError) as caught:
        asyncio.run(run_ffmpeg_pcm(_python_executable(), ["-c", script]))
    assert len(killed) == 1
    assert str(caught.value) == "ffmpeg PCM 输出超出 0 MiB"


def test_超限先到先得_退出码盖不过它(monkeypatch) -> None:
    """★ 越限与"退出码非 0"**同时**成立时，报的是**先到的那个**（越限）。

    `src/canvas/audio_peaks_service.py` 的 `run_ffmpeg_pcm` 在收到两路 drain
    结果后**先判越限、后判退出码**，所以两个条件同时成立时报越限。

    子进程越限即被杀 ⇒ 退出码必然非 0 ⇒ 两格同时成立是常态，不是边角料。
    顺序写反的话，这条会拿到 `FfmpegFailedError`（句子变成
    `ffmpeg exited with code …`）——一句与真相无关的话。
    """
    monkeypatch.setattr(audio_peaks_service, "FFMPEG_PCM_MAX_BYTES", 4096)
    script = (
        "import sys\n"
        "sys.stdout.buffer.write(b'\\x00' * 65536)\n"
        "sys.stdout.flush()\n"
        "sys.exit(3)\n"
    )
    with pytest.raises(FfmpegPcmOutputTooLargeError):
        asyncio.run(run_ffmpeg_pcm(_python_executable(), ["-c", script]))


def test_超限错误句子_上限变了句子跟着变() -> None:
    """`src/canvas/audio_peaks_service.py` 的 `FfmpegPcmOutputTooLargeError`：
    MiB 数是**算出来的**（`limit_bytes / 1024 / 1024` 四舍五入）。

    这条把"句子里的数字与常量绑定"钉住：谁把 64 写死进句子，改常量时就会漏。
    """
    assert str(FfmpegPcmOutputTooLargeError(FFMPEG_PCM_MAX_BYTES)) == (
        "ffmpeg PCM 输出超出 64 MiB"
    )
    assert str(FfmpegPcmOutputTooLargeError(3 * 1024 * 1024)) == (
        "ffmpeg PCM 输出超出 3 MiB"
    )


def _python_executable() -> str:
    """替身进程用的解释器：**当前这一个**（`sys.executable`），不猜路径。"""
    import sys

    return sys.executable


def read_wav_peak_scale(path: Path) -> float:
    """stdlib 读 WAV 的样本峰（÷32768）——**不借 ffmpeg** 的独立算法。

    Why 自己读：这是"链路幅度对不对"的**独立参照**。拿被测工具（ffmpeg）
    去核对被测链路，两者一起错就一起看不见。
    """
    import wave

    with wave.open(str(path), "rb") as handle:
        frames = handle.readframes(handle.getnframes())
    usable = len(frames) - len(frames) % 2
    samples = struct.unpack(f"<{usable // 2}h", frames[:usable])
    return max(abs(value) for value in samples) / INT16_FULL_SCALE


# ── F. 服务层：缓存 / 命中 / 去重 / 过门 ────────────────────────────


def test_载荷形状_是peaks套一层与duration(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `PeaksPayload` /
    `_generate_audio_peaks`：载荷是 `{peaks: [peaks], duration}`。

    ⚠️ **外层那一层不是多余的**：wavesurfer 要的是 `peaks: [Float32Array]`。
    少写一层括号，前端拿到的东西整个不对——所以这里按"外一层、里一层"钉死。
    """
    seed_audio(workspace)
    fake_pcm(monkeypatch, PCM_SAMPLES)
    payload = asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert payload == payloads_for(workspace, PCM_SAMPLES, 60)
    assert len(payload["peaks"]) == 1
    assert payload["duration"] == 5 / 8000


def test_缓存落在_stardust_peaks_下_内容与响应同一串(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_generate_audio_peaks` 落盘那一步：
    写 `<hash>.json`，文本与响应是同一串。
    """
    seed_audio(workspace)
    fake_pcm(monkeypatch, PCM_SAMPLES)
    payload = asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    files = cache_files(workspace)
    assert len(files) == 1
    assert files[0].name.endswith(".json")
    assert files[0].read_text(encoding="utf-8") == peaks_json(payload)


def test_缓存键带路径与buckets与mtime三格(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_cache_path`：键是
    `<relative>:b<buckets>:<mtimeMs>`——三格都要在键里。

    逐格验后果（而不是只比一个 md5 串）：
    - **buckets 变了** → 另一条缓存（否则换 buckets 会拿到上一次的波形）；
    - **mtime 变了** → 另一条缓存（文件被改了）；
    - **路径变了** → 另一条缓存。
    """
    first = seed_audio(workspace, "one.wav")
    fake_pcm(monkeypatch, PCM_SAMPLES)
    asyncio.run(service.get_audio_peaks("media/one.wav", 60))
    asyncio.run(service.get_audio_peaks("media/one.wav", 61))
    assert len(cache_files(workspace)) == 2

    os.utime(first, (2_000_000_000, 2_000_000_000))
    asyncio.run(service.get_audio_peaks("media/one.wav", 60))
    assert len(cache_files(workspace)) == 3

    seed_audio(workspace, "two.wav")
    asyncio.run(service.get_audio_peaks("media/two.wav", 60))
    assert len(cache_files(workspace)) == 4


def test_缓存键的构造_逐格固定(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_cache_path`：
    ``md5(`<相对路径>:b<buckets>:<mtimeMs>`).hexdigest()[:12] + ".json"``。

    Why 把公式写进测试：这一格**没有行为后果**（换种哈希写法同样能命中/失效），
    所以只有"按公式算一遍"能钉住它。公式里的三格与 `[:12]` 截断都是契约：
    少截一位看不出来，但缓存文件名就对不上了。

    `mtimeMs` 那一格用 `number_to_text`（= JS 的 `String(number)` 文本规则，
    整值不带小数点）：与缩略图那条路的键同一条取舍。这里用同一个函数算，
    所以它同时钉住"我们用的是它"——换 `str()` 会让整毫秒的 mtime 差一个 `.0`。
    """
    audio = seed_audio(workspace)
    fake_pcm(monkeypatch, PCM_SAMPLES)
    asyncio.run(service.get_audio_peaks("media/tone.wav", 60))

    mtime_ms = os.stat(audio).st_mtime * 1000
    expected_input = (
        f"{os.path.relpath(audio, workspace)}:b60:{number_to_text(mtime_ms)}"
    )
    expected_name = hashlib.md5(expected_input.encode("utf-8")).hexdigest()[:12] + ".json"
    assert [path.name for path in cache_files(workspace)] == [expected_name]


def test_第二次不跑ffmpeg_命中缓存(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_read_cached_payload` +
    `get_audio_peaks`：读缓存 → 解析 → 形状校验 → 命中就直接返回。
    """
    seed_audio(workspace)
    calls: list = []
    fake_pcm(monkeypatch, PCM_SAMPLES, calls)
    first = asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    second = asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert first == second
    assert len(calls) == 1


@pytest.mark.parametrize(
    "cached_text",
    [
        "{ not json at all",
        '{"peaks":"nope","duration":1}',
        '{"peaks":[],"duration":"1"}',
        '{"peaks":[],"duration":true}',
        '{"peaks":[],"duration":null}',
        '{"peaks":[],"duration":Infinity}',
        '{"peaks":[],"duration":NaN}',
        '{"duration":1}',
        "[]",
        "null",
        "5",
    ],
    ids=[
        "broken-json",
        "peaks-not-array",
        "duration-not-number",
        "duration-is-bool",
        "duration-null",
        "duration-infinity",
        "duration-nan",
        "peaks-missing",
        "top-level-array",
        "top-level-null",
        "top-level-number",
    ],
)
def test_缓存形状不对_当没有(
    monkeypatch, workspace: Path, service: AudioPeaks, cached_text: str
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_read_cached_payload` 的形状校验
    逐条给一个输入。

    ⚠️ `duration: true` 那一行是 **JS↔Python 的坑**：JS 的 `typeof true` 是
    `"boolean"`（不是 `"number"`）⇒ 不命中；Python 的 `isinstance(True, int)`
    为**真**，只判"是不是 int"就会把布尔当数字收下。所以实现里要显式排 bool。

    ⚠️ `Infinity` / `NaN` 两行同理，但**来路相反**：`JSON.stringify` 写不出这两个
    （它写 `null`），可是 Python 的 `json.loads` **收**它们（非标准扩展）。
    `_read_cached_payload` 的 `math.isfinite(duration)` 就是挡这一格的；
    少了它，一份被人手改过的缓存会把 `Infinity` 当合法时长发给前端。
    """
    seed_audio(workspace)
    calls: list = []
    fake_pcm(monkeypatch, PCM_SAMPLES, calls)
    asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert len(calls) == 1
    cache_files(workspace)[0].write_text(cached_text, encoding="utf-8")
    payload = asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert len(calls) == 2
    assert payload == payloads_for(workspace, PCM_SAMPLES, 60)


def test_同一个文件并发_只解码一次(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `AudioPeaks._inflight`：
    在跑的那一个直接给你，不排第二次队。
    """
    seed_audio(workspace)
    gate = asyncio.Event()
    calls: list = []

    async def runner(executable: str, args, *, timeout_ms: int = 0):
        calls.append(args)
        await gate.wait()
        return int16_bytes(PCM_SAMPLES)

    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", runner)
    monkeypatch.setenv(ENV_FFMPEG_PATH, "fake-ffmpeg-for-tests")

    async def scenario():
        tasks = [
            asyncio.create_task(service.get_audio_peaks("media/tone.wav", 60))
            for _ in range(3)
        ]
        await asyncio.sleep(0.01)
        gate.set()
        return await asyncio.gather(*tasks)

    results = asyncio.run(scenario())
    assert len(calls) == 1
    assert results[0] == results[1] == results[2]


def test_过的是缩略图那把门_字段是audio_peaks与buckets(
    monkeypatch, workspace: Path, thumbnails: Thumbnail, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_run_peaks_job`：
    `run_thumbnail_job({"mediaType": "audio-peaks", "buckets": …}, …)`。

    这条钉两件事：
    1. 走的是**缩略图那个服务对象**上的 `run_thumbnail_job` ⇒ 波形与缩略图
       **共用同一道信号量**，不是各排各的队；
    2. 字段名与值（`mediaType` / `buckets`），日志与门槛都按它分流。
    """
    seed_audio(workspace)
    fake_pcm(monkeypatch, PCM_SAMPLES)
    seen: list[dict] = []
    real = thumbnails.run_thumbnail_job

    async def spy(fields, task):
        seen.append(dict(fields))
        return await real(fields, task)

    monkeypatch.setattr(thumbnails, "run_thumbnail_job", spy)
    asyncio.run(service.get_audio_peaks("media/tone.wav", 128))
    assert seen == [{"mediaType": PEAKS_MEDIA_TYPE, "buckets": 128}]


def test_门忙时原样冒泡_不落缓存(
    monkeypatch, workspace: Path, service: AudioPeaks, thumbnails: Thumbnail
) -> None:
    """忙那一格：服务层**不吞**（路由层把它映射成 503，见
    `src/server/routers/audio_peaks.py` 的错误矩阵）。

    顺手钉"忙的时候没写缓存"——写了的话下一次请求会拿一份不存在的波形。
    """
    seed_audio(workspace)

    async def busy(fields, task):
        raise ThumbnailBusyError()

    monkeypatch.setattr(thumbnails, "run_thumbnail_job", busy)
    with pytest.raises(ThumbnailBusyError):
        asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert cache_files(workspace) == []


def test_解码失败_不留缓存也不留临时文件(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_generate_audio_peaks` 失败那一支：
    抛出去，且**盘上不留东西**。

    "不留临时文件"是这一条的重点：临时名是 `<peaksPath>.tmp-<pid>-<毫秒>`
    （`_now_ms`），写成功才 `os.replace`。写坏了要清，否则缓存目录会越积越多
    半截文件——而它们**看起来**像缓存。
    """

    async def failing(executable: str, args, *, timeout_ms: int = 0):
        raise FfmpegFailedError("ffmpeg", 1, "decoder exploded")

    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", failing)
    monkeypatch.setenv(ENV_FFMPEG_PATH, "fake-ffmpeg-for-tests")
    seed_audio(workspace)
    with pytest.raises(FfmpegFailedError):
        asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert cache_files(workspace) == []


def test_落盘失败_临时文件被清掉(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_generate_audio_peaks`：失败时
    清掉临时文件（`temp_path.unlink` 的 OSError 只记 debug）。

    让 `os.replace` 炸（磁盘满/权限/被占用那一类），然后看盘上：
    不许留下 `*.tmp-*`。顺手钉临时名的形状（`<peaksPath>.tmp-<pid>-<毫秒>`）。
    """
    seed_audio(workspace)
    fake_pcm(monkeypatch, PCM_SAMPLES)
    seen: list[str] = []
    real_replace = os.replace

    def failing_replace(source, destination):
        seen.append(str(source))
        raise OSError("simulated replace failure")

    monkeypatch.setattr(audio_peaks_service.os, "replace", failing_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    monkeypatch.setattr(audio_peaks_service.os, "replace", real_replace)

    assert len(seen) == 1
    assert seen[0].endswith(".json") is False  # 临时名不是缓存名本身
    assert ".json.tmp-" in seen[0]
    assert seen[0].rsplit(".tmp-", 1)[1].startswith(f"{os.getpid()}-")
    assert cache_files(workspace) == []


def test_失败会记日志_带mediaType与error(
    monkeypatch, workspace: Path, service: AudioPeaks, caplog
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `_generate_audio_peaks` finally 里
    调 `src/canvas/thumbnail_service.py` 的 `Thumbnail._log_thumbnail_perf`
    （字段 `{mediaType, buckets, result, error}`）。

    失败那条路上**必须**有一条日志，且带得上是什么坏了（`error=`）。
    """

    async def failing(executable: str, args, *, timeout_ms: int = 0):
        raise FfmpegFailedError("ffmpeg", 1, "decoder exploded")

    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", failing)
    monkeypatch.setenv(ENV_FFMPEG_PATH, "fake-ffmpeg-for-tests")
    seed_audio(workspace)
    with caplog.at_level("WARNING", logger="canvas.audio_peaks_service"):
        with pytest.raises(FfmpegFailedError):
            asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert "mediaType=audio-peaks" in caplog.text
    assert "result=failed" in caplog.text
    assert "error=" in caplog.text


# ── G. 拒绝那几格 ──────────────────────────────────────────────────


@pytest.mark.parametrize(
    "name,expected_extension",
    [("clip.mp4", ".mp4"), ("picture.png", ".png"), ("noext", "")],
)
def test_音频之外一律拒_句子带小写带点的扩展名(
    monkeypatch, workspace: Path, service: AudioPeaks, name: str, expected_extension: str
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `get_audio_peaks`：
    `EXT_TYPE_MAP.get(extension) != "audio"` 就拒。

    ⚠️ 视频也拒——这条路由**只吃音频**（三种扩展名：`.mp3`/`.wav`/`.m4a` 那一类，
    判据在 `canvas/media_file_types.py`）。把它当"缩略图的兄弟"就会连视频一起放进来。
    ⚠️ 没有扩展名那格句子尾巴拖一个空格——这是消息契约的一部分。
    """
    (workspace / "media" / name).write_bytes(b"x")
    fake_pcm(monkeypatch, PCM_SAMPLES)
    with pytest.raises(AudioPeaksUnsupportedTypeError) as caught:
        asyncio.run(service.get_audio_peaks(f"media/{name}", 60))
    assert str(caught.value) == (
        f"Unsupported file type for audio peaks: {expected_extension}"
    )
    assert caught.value.extension == expected_extension


def test_文件不在_是404那一句(workspace: Path, service: AudioPeaks) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `get_audio_peaks`：`stat` 的
    ENOENT → `ThumbnailSourceNotFoundError`（`File not found`）。
    """
    with pytest.raises(ThumbnailSourceNotFoundError):
        asyncio.run(service.get_audio_peaks("media/nope.wav", 60))


def test_越界路径_是400那一句(workspace: Path, service: AudioPeaks) -> None:
    """`src/canvas/thumbnail_service.py` 的 `Thumbnail._safe_resolve`——
    判据只有一份（波形借缩略图那条路的实现）。
    """
    outside = workspace.parent / "outside.wav"
    outside.write_bytes(b"x")
    with pytest.raises(ThumbnailPathTraversalError):
        asyncio.run(service.get_audio_peaks("../outside.wav", 60))


@pytest.mark.parametrize("buckets", [49, 4097, 0, -1, 200.5, True, "200", None])
def test_服务层的buckets闸_非整数与越界都拒(
    workspace: Path, service: AudioPeaks, buckets: object
) -> None:
    """`src/canvas/audio_peaks_service.py` 的 `get_audio_peaks`：
    `buckets` 必须是 `[50, 4096]` 里的整数，否则抛 `AudioPeaksInvalidBucketsError`。

    ⚠️ **从 HTTP 路由到不了这一格**（控制器刚夹过）：这一条只在"有人直接调服务"
    时成立。这是服务层自己的契约闸。
    ⚠️ `True` 与 `"200"` 那两行是 Python 侧必须显式排掉的：`bool` 是 `int`
    的子类（`isinstance(True, int)` 为真）、`"200"` 在 JS 里也不会走到这里
    （它是 `Query` 给的字符串，控制器先 parseInt）。这里收严，是因为
    服务层的契约是**整数**。
    """
    (workspace / "media" / "tone.wav").write_bytes(b"x")
    with pytest.raises(AudioPeaksInvalidBucketsError) as caught:
        asyncio.run(service.get_audio_peaks("media/tone.wav", buckets))
    assert str(caught.value) == "buckets must be between 50 and 4096"


def test_ffmpeg没配_句子告诉你设哪个变量(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """★ ffmpeg **不在**时必须是**清楚可执行**的错误。

    "没配"这个状态在本项目里是显式定义的：句子由 `ffmpeg_tools` 给
    （点名 `FFMPEG_PATH`），本层只负责**不吞**。
    ⚠️ 随包那份会兜底 ⇒ `delenv` 单独造不出"没配"，得连兜底一起藏。
    """
    hide_bundled_tools(monkeypatch)
    monkeypatch.delenv(ENV_FFMPEG_PATH, raising=False)
    seed_audio(workspace)
    with pytest.raises(FfmpegNotConfiguredError) as caught:
        asyncio.run(service.get_audio_peaks("media/tone.wav", 60))
    assert ENV_FFMPEG_PATH in str(caught.value)
    assert str(caught.value) != "Internal server error"
    assert cache_files(workspace) == []


# ── H. 实例表 ───────────────────────────────────────────────────────


def test_一个工作区一个实例_且与缩略图共用同一把门(workspace: Path) -> None:
    """`get_audio_peaks_service` 按 realpath 键；它**包着**同一个缩略图服务实例。

    第二条断言是这条约定的存在理由：波形与缩略图共用一道作业门，那个信号量是
    **一份**。两边各拿一个 `Thumbnail` 就会各排各的队，并发上限翻倍——
    这在真机上表现为"缩略图和波形把机器一起压满"。
    """
    first = get_audio_peaks_service(workspace)
    second = get_audio_peaks_service(workspace / ".")
    assert first is second
    assert first._thumbnails is get_thumbnail_service(workspace)


# ── I. 真 ffmpeg 端到端（没配就 skip）───────────────────────────────


def test_真音轨_端到端出波形(monkeypatch, workspace: Path, service: AudioPeaks) -> None:
    """真 440Hz 正弦 → 真 ffmpeg 解码 → 真 50 个桶。**幅度对着源文件本身核**。

    钉的是"这条链路真的能出波形"，而且**幅度对**。幅度不手算，也不背下来：
    用 stdlib `wave` **独立读一遍源文件**（不经 ffmpeg），拿它的样本峰当参照——
    两条路各自算出来的峰必须一致。少了这一条，字节序写反（大端读小端）或
    忘了 `/32768` 都会剩下一个"有一堆数、还在 [-1,1] 里"的假绿。

    ⚠️ 素材那段正弦的幅度是 **4095/32768 ≈ 0.125**（ffmpeg 的 `sine` 源就是这样，
    不是满量程）——所以"峰该是 1.0"是**错的**预期；参照值必须是源文件自己的峰值。
    """
    require_ffmpeg()
    audio_path = workspace / "media" / "tone.wav"
    make_test_audio(audio_path, duration_seconds=1)
    source_peak_scale = read_wav_peak_scale(audio_path)

    payload = asyncio.run(service.get_audio_peaks("media/tone.wav", 50))
    assert payload["duration"] == 1.0
    peaks = payload["peaks"]
    assert len(peaks) == 1
    assert len(peaks[0]) == 50
    assert all(-1.0 <= value <= 1.0 for value in peaks[0])
    assert max(abs(value) for value in peaks[0]) == pytest.approx(
        source_peak_scale, rel=0.01
    )
    # 每个桶都该看到波形（不只是头几个）：桶边界只盖住文件前半截的话，
    # 后半截会是 0，这一条当场红。
    assert min(abs(value) for value in peaks[0]) > source_peak_scale * 0.5


def test_真音轨_第二次命中缓存不再跑ffmpeg(
    monkeypatch, workspace: Path, service: AudioPeaks
) -> None:
    """真解码一次，第二次**不 spawn**：把 `run_ffmpeg_pcm` 换成会炸的替身。

    这条与"假 PCM"那条不同：第一次跑的是真 ffmpeg（于是缓存键里的 mtime
    是真文件系统的值），第二次换成"一跑就炸"——如果缓存没命中，用例当场红。
    """
    require_ffmpeg()
    make_test_audio(workspace / "media" / "tone.wav", duration_seconds=1)
    first = asyncio.run(service.get_audio_peaks("media/tone.wav", 50))

    async def exploding(executable: str, args, *, timeout_ms: int = 0):
        raise AssertionError("second call must not decode again")

    monkeypatch.setattr(audio_peaks_service, "run_ffmpeg_pcm", exploding)
    second = asyncio.run(service.get_audio_peaks("media/tone.wav", 50))
    assert first == second

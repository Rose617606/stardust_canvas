r"""E-01 水印执行体—— `src/canvas/watermark_apply.py` 的 `WatermarkApply`。

覆盖的行为：

- 构造：开关默认开，logo／marker 从环境变量或 vendor 目录解析，SVG 先栅格化；
- `_overlay_watermark`：探测宽度定目标宽、image／video 两支命令；
- `precheck`：五道拒格；
- `apply_staged`：临时名＋原地 rename＋best-effort；
- `_append_audio_marker`：concat 滤镜尾接。

期望值由实测行为钉住，不手算。执行体命令一律替身（记 argv），
真 ffmpeg 只两条小样用例（F-01：离线、小输入）。
"""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Any

import pytest

from canvas.ffmpeg_tools import (
    FfmpegFailedError,
    ToolResult,
    resolve_executable,
)
from canvas.watermark_apply import (
    FILTER_AUDIO,
    OVERLAY_DEFAULT_WIDTH,
    TOOL_KIND_AUDIO,
    TOOL_KIND_IMAGE,
    TOOL_KIND_VIDEO,
    WatermarkApply,
    js_boolean,
)
import canvas.watermark_apply as watermark_apply

logger_name = "canvas.watermark_apply"


# ── 替身 ────────────────────────────────────────────────────────────────


def _probe_stdout(width: int) -> str:
    """ffprobe 读的那份 JSON（`-show_streams -show_format -of json`）。"""
    import json

    return json.dumps(
        {"streams": [{"codec_type": "video", "width": width, "height": 10}]}
    )


class _FakeTools:
    """ffmpeg / ffprobe 替身：记 argv 与超时；ffmpeg 把落点写成真文件。"""

    def __init__(
        self,
        *,
        probe_width: int = 0,
        probe_broken: bool = False,
        ffmpeg_fail_after_write: bool = False,
    ) -> None:
        self.probe_width = probe_width
        self.probe_broken = probe_broken
        self.ffmpeg_fail_after_write = ffmpeg_fail_after_write
        self.probe_calls: list[list[str]] = []
        self.ffmpeg_calls: list[list[str]] = []

    async def probe(self, args: Any, *, timeout_ms: int | None = None) -> Any:
        self.probe_calls.append([str(a) for a in args])
        if self.probe_broken:
            raise FfmpegFailedError("ffprobe", 1, "broken")
        return ToolResult(
            executable="ffprobe",
            stdout=_probe_stdout(self.probe_width),
            stderr="",
            returncode=0,
        )

    async def ffmpeg(self, args: Any, *, timeout_ms: int | None = None) -> Any:
        self.ffmpeg_calls.append([str(a) for a in args])
        target = Path(str(args[-1]))
        # 只对**绝对路径**落盘：命令构造用例传相对路径，它们只查 argv、
        # 不该往工作目录里撒文件。
        if target.is_absolute():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"watermarked-bytes")
        if self.ffmpeg_fail_after_write:
            raise FfmpegFailedError("ffmpeg", 1, "exploded after write")
        return ToolResult(executable="ffmpeg", stdout="", stderr="", returncode=0)


def _install(monkeypatch: Any, tools: _FakeTools) -> _FakeTools:
    monkeypatch.setattr(watermark_apply, "run_ffprobe", tools.probe)
    monkeypatch.setattr(watermark_apply, "run_ffmpeg", tools.ffmpeg)
    return tools


def _bare_service() -> WatermarkApply:
    """只给命令构造用的空壳实例（命令口不读实例状态，self 只占位）。"""
    return WatermarkApply.__new__(WatermarkApply)


def _ready_service(tmp_path: Path, *, kind: str) -> WatermarkApply:
    """一个 precheck 能过的服务：staged 文件真在盘上、素材口摆真文件。"""
    extension = "mp3" if kind == TOOL_KIND_AUDIO else "png"
    staged = tmp_path / f"asset.{extension}"
    staged.write_bytes(b"original-bytes")
    logo = tmp_path / "logo.png"
    logo.write_bytes(b"png-bytes")
    marker = tmp_path / "marker.wav"
    marker.write_bytes(b"wav-bytes")
    service = WatermarkApply.__new__(WatermarkApply)
    service.enabled = True
    service.region = "domestic"
    service.logo_source_path = str(logo)
    service.cached_logo_path = str(logo)
    service.marker_path = str(marker)
    return service


# ── 值语义小件 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "value,expected",
    [
        (False, False),
        (True, True),
        (0, False),
        (0.0, False),
        (1, True),
        (-2, True),
        ("", False),
        ("0", True),  # JS 里非空串恒真——与 Python bool 不同
        ("false", True),
        (None, False),
        ([], True),  # JS 里数组恒真——Python bool([]) 是 False
        ({}, True),
    ],
    ids=[
        "false",
        "true",
        "零",
        "零点零",
        "一",
        "负二",
        "空串",
        "串零",
        "串false",
        "null",
        "空数组",
        "空对象",
    ],
)
def test_js_boolean_按JS真值表(value: Any, expected: bool) -> None:
    """`Boolean(value)` 的真值表——空数组／空对象／"0" 与 Python 分得开。"""
    assert js_boolean(value) is expected


def test_宽度目标_JS半程进位(monkeypatch) -> None:
    """`Math.round` 平局向大：870*0.35 = 304.5 ⇒ 305（Python round 给 304）。

    目标宽 = max(round(W*0.25), min(391, round(W*0.35)))。
    870*0.25 = 217.5 ⇒ 两边都给 218（不承重），承重的是 max_w 那一半。
    """
    tools = _install(monkeypatch, _FakeTools(probe_width=870))
    import asyncio

    asyncio.run(
        _bare_service()._overlay_watermark(
            "staged.png", "logo.png", "out.png", TOOL_KIND_IMAGE
        )
    )
    filter_complex = tools.ffmpeg_calls[0][6]
    assert "scale=305:-1" in filter_complex
    assert "scale=304:-1" not in filter_complex
    assert round(304.5) == 304  # 钉住两种语言在这一格分得开


# ── 两条命令逐参数 ──────────────────────────────────────────────────────


def test_image支_命令逐字(monkeypatch) -> None:
    """image 支：`-q:v 2 -frames:v 1` 收尾、无 -map。"""
    tools = _install(monkeypatch, _FakeTools(probe_width=640))
    import asyncio

    asyncio.run(
        _bare_service()._overlay_watermark(
            "in.png", "logo.png", "out.png", TOOL_KIND_IMAGE
        )
    )
    # 640：min=160、max=224 ⇒ target = max(160, min(391, 224)) = 224
    assert tools.ffmpeg_calls == [
        [
            "-y",
            "-i",
            "in.png",
            "-i",
            "logo.png",
            "-filter_complex",
            "[1:v]scale=224:-1:flags=lanczos[wm];[0:v][wm]overlay=W-w:H-h",
            "-q:v",
            "2",
            "-frames:v",
            "1",
            "out.png",
        ]
    ]


def test_video支_命令逐字(monkeypatch) -> None:
    """video 支：滤镜带 `[v]` 尾、`-map 0:a?` ＋ libx264 veryfast。"""
    tools = _install(monkeypatch, _FakeTools(probe_width=1280))
    import asyncio

    asyncio.run(
        _bare_service()._overlay_watermark(
            "in.mp4", "logo.png", "out.mp4", TOOL_KIND_VIDEO
        )
    )
    # 1280：min=320、max=448 ⇒ target = max(320, min(391, 448)) = 391（目标宽顶到上限）
    assert tools.ffmpeg_calls == [
        [
            "-y",
            "-i",
            "in.mp4",
            "-i",
            "logo.png",
            "-filter_complex",
            "[1:v]scale=391:-1:flags=lanczos[wm];[0:v][wm]overlay=W-w:H-h[v]",
            "-map",
            "[v]",
            "-map",
            "0:a?",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-c:a",
            "copy",
            "out.mp4",
        ]
    ]


def test_探不出宽_回落391(monkeypatch) -> None:
    """probe 拿不到宽（catch 回零值）⇒ 目标宽保持 `OVERLAY_DEFAULT_WIDTH` 391。"""
    tools = _install(monkeypatch, _FakeTools(probe_width=0, probe_broken=False))
    import asyncio

    asyncio.run(
        _bare_service()._overlay_watermark(
            "in.png", "logo.png", "out.png", TOOL_KIND_IMAGE
        )
    )
    assert "scale=391:-1" in tools.ffmpeg_calls[0][6]
    assert tools.probe_calls[0][:-1] == [
        "-v",
        "quiet",
        "-show_streams",
        "-show_format",
        "-of",
        "json",
    ]


def test_audio支_命令逐字(monkeypatch) -> None:
    """audio 支：concat 滤镜尾接、`-map [a]`。"""
    tools = _install(monkeypatch, _FakeTools())
    import asyncio

    asyncio.run(
        _bare_service()._append_audio_marker("in.mp3", "marker.wav", "tmp.mp3")
    )
    assert tools.ffmpeg_calls == [
        [
            "-y",
            "-i",
            "in.mp3",
            "-i",
            "marker.wav",
            "-filter_complex",
            FILTER_AUDIO,
            "-map",
            "[a]",
            "tmp.mp3",
        ]
    ]


# ── precheck（五道拒格）────────────────────────────────


def test_precheck_五道拒格(tmp_path: Path, caplog: Any) -> None:
    """`enabled=false` 跳过；非绝对路径／文件不存在／audio 无 marker／非 audio 无 logo ⇒ 拒。"""
    existing = tmp_path / "a.png"
    existing.write_bytes(b"x")
    service = WatermarkApply.__new__(WatermarkApply)
    service.enabled = True
    service.region = "domestic"
    service.logo_source_path = str(existing)
    service.cached_logo_path = str(existing)
    service.marker_path = str(tmp_path / "m.wav")

    with caplog.at_level(logging.DEBUG, logger=logger_name):
        assert service.precheck(str(existing), TOOL_KIND_IMAGE) is True
        service.enabled = False
        assert service.precheck(str(existing), TOOL_KIND_IMAGE) is False
        assert "enabled=false" in caplog.text
        service.enabled = True
        assert service.precheck("relative/path.png", TOOL_KIND_IMAGE) is False
        assert service.precheck(str(tmp_path / "gone.png"), TOOL_KIND_IMAGE) is False
        service.marker_path = None
        assert service.precheck(str(existing), TOOL_KIND_AUDIO) is False
        service.marker_path = str(tmp_path / "m.wav")
        service.cached_logo_path = None
        assert service.precheck(str(existing), TOOL_KIND_IMAGE) is False
        assert service.precheck(str(existing), TOOL_KIND_VIDEO) is False


# ── apply_staged：临时名／原地改名／best-effort ───────────────────────────


def test_apply_staged_音频_临时名与原地改名(monkeypatch, tmp_path: Path, caplog: Any) -> None:
    """临时名 `<path>.watermark-tmp.<ext>` → `rename` 原地覆盖
    → 成功日志 `watermark applied@staging`。tmp 跑完不存在。
    """
    service = _ready_service(tmp_path, kind=TOOL_KIND_AUDIO)
    tools = _install(monkeypatch, _FakeTools())
    staged = tmp_path / "asset.mp3"

    import asyncio

    with caplog.at_level(logging.INFO, logger=logger_name):
        outcome = asyncio.run(service.apply_staged(str(staged), TOOL_KIND_AUDIO))

    assert outcome is True
    tmp_name = f"{staged}.watermark-tmp.mp3"
    # argv 形状：["-y","-i",<staged>,"-i",<marker>,"-filter_complex",<滤镜>,"-map","[a]",<tmp>]
    assert tools.ffmpeg_calls[0][2:3] == [str(staged)]
    assert tools.ffmpeg_calls[0][4:5] == [str(tmp_path / "marker.wav")]
    assert tools.ffmpeg_calls[0][-1] == str(tmp_name)
    assert staged.read_bytes() == b"watermarked-bytes"  # 原地换成了产物
    assert not Path(tmp_name).exists()  # rename 走完 tmp 不在了
    assert "watermark applied@staging (audio)" in caplog.text


def test_apply_staged_失败_不抛_目标文件不动_tmp清掉(monkeypatch, tmp_path: Path, caplog: Any) -> None:
    """best-effort：失败 warn、输入文件**原样**、tmp 被清、**不抛**。"""
    service = _ready_service(tmp_path, kind=TOOL_KIND_IMAGE)
    # 替身「先写 tmp 再炸」——正好钉住 catch 里那次 unlink。
    tools = _install(monkeypatch, _FakeTools(ffmpeg_fail_after_write=True))
    staged = tmp_path / "asset.png"
    before = staged.read_bytes()

    import asyncio

    with caplog.at_level(logging.WARNING, logger=logger_name):
        outcome = asyncio.run(service.apply_staged(str(staged), TOOL_KIND_IMAGE))

    assert outcome is False  # 不抛、返回未打
    assert staged.read_bytes() == before  # 输入文件原样
    assert not Path(f"{staged}.watermark-tmp.png").exists()  # tmp 被清
    assert "watermark apply_staged failed (image)" in caplog.text
    assert tools.ffmpeg_calls != []


def test_apply_staged_关着_直接跳过(monkeypatch, tmp_path: Path, caplog: Any) -> None:
    """`enabled=false` ⇒ debug 跳过、**不碰 ffmpeg**。

    那句日志是 `debug` 级，捕获级别要放到 DEBUG。
    """
    service = _ready_service(tmp_path, kind=TOOL_KIND_AUDIO)
    service.enabled = False
    tools = _install(monkeypatch, _FakeTools())
    staged = tmp_path / "asset.mp3"

    import asyncio

    with caplog.at_level(logging.DEBUG, logger=logger_name):
        outcome = asyncio.run(service.apply_staged(str(staged), TOOL_KIND_AUDIO))

    assert outcome is False
    assert tools.ffmpeg_calls == []
    assert staged.read_bytes() == b"original-bytes"
    assert "enabled=false" in caplog.text


# ── set_enabled／素材解析 ────────────────────────────────────────────────


def test_set_enabled_值变化才记日志(caplog: Any) -> None:
    """同值提前返回：同值不记、变值记一句。"""
    service = WatermarkApply.__new__(WatermarkApply)
    service.enabled = True
    service.region = "domestic"
    with caplog.at_level(logging.INFO, logger=logger_name):
        service.set_enabled(True)
        assert "watermark enabled=" not in caplog.text
        service.set_enabled(False)
        service.set_enabled(False)
    assert caplog.text.count("watermark enabled=False") == 1
    assert "region=domestic" in caplog.text
    assert service.is_enabled() is False


def test_构造_默认开_素材从目录解析(monkeypatch, tmp_path: Path) -> None:
    """构造器：`enabled = true`；logo/marker 从素材目录落地
    （`stardust-watermark.svg` 与 `stardust-audio-marker.wav` 在盘）；
    SVG 无栅格化器 ⇒ cached=None（image/video OFF）。
    """
    vendor = tmp_path / "vendor-watermark"
    vendor.mkdir()
    (vendor / "stardust-watermark.svg").write_bytes(b"<svg/>")
    (vendor / "stardust-audio-marker.wav").write_bytes(b"RIFF")
    monkeypatch.setattr(watermark_apply, "WATERMARK_VENDOR_DIR", vendor)
    monkeypatch.delenv("STARDUST_WATERMARK_LOGO_PATH", raising=False)
    monkeypatch.delenv("STARDUST_WATERMARK_LOGO_DIR", raising=False)
    monkeypatch.delenv("STARDUST_WATERMARK_AUDIO_MARKER_PATH", raising=False)

    service = WatermarkApply()
    assert service.enabled is True
    assert service.logo_source_path is not None
    assert Path(service.logo_source_path).name == "stardust-watermark.svg"
    assert service.cached_logo_path is None  # 栅格化不可用——本机没有 SVG 栅格化器
    assert service.marker_path is not None
    assert Path(service.marker_path).name == "stardust-audio-marker.wav"


def test_构造_PNG直取_跳过栅格化(monkeypatch, tmp_path: Path) -> None:
    """logo 是 .png/.jpg ⇒ `cached_logo_path` 直取，不走栅格化。"""
    png = tmp_path / "stardust-watermark.png"
    png.write_bytes(b"png")
    monkeypatch.setenv("STARDUST_WATERMARK_LOGO_PATH", str(png))
    service = WatermarkApply()
    assert service.cached_logo_path == str(png)


def test_构造_env覆盖_优先级(monkeypatch, tmp_path: Path) -> None:
    """logo 解析优先级：`STARDUST_WATERMARK_LOGO_PATH`（须存在）
    → `STARDUST_WATERMARK_LOGO_DIR/<名>` → vendor 目录。marker 同构。
    """
    vendor = tmp_path / "vendor-watermark"
    vendor.mkdir()
    vendor_logo = vendor / "stardust-watermark.svg"
    vendor_logo.write_bytes(b"<svg/>")
    monkeypatch.setattr(watermark_apply, "WATERMARK_VENDOR_DIR", vendor)
    monkeypatch.delenv("STARDUST_WATERMARK_LOGO_PATH", raising=False)
    monkeypatch.delenv("STARDUST_WATERMARK_LOGO_DIR", raising=False)
    assert WatermarkApply().logo_source_path == str(vendor_logo)

    # ① dir env 优先于 vendor
    env_dir = tmp_path / "env-logo"
    env_dir.mkdir()
    dir_logo = env_dir / "stardust-watermark.svg"
    dir_logo.write_bytes(b"svg")
    monkeypatch.setenv("STARDUST_WATERMARK_LOGO_DIR", str(env_dir))
    service_dir = WatermarkApply()
    assert service_dir.logo_source_path == str(dir_logo)
    assert service_dir.logo_source_path != str(vendor_logo)

    # ② 绝对路径覆盖优先于一切
    abs_logo = tmp_path / "other.svg"
    abs_logo.write_bytes(b"svg2")
    monkeypatch.setenv("STARDUST_WATERMARK_LOGO_PATH", str(abs_logo))
    service_abs = WatermarkApply()
    assert service_abs.logo_source_path == str(abs_logo)

    # ③ 指到不存在的路径 ⇒ 覆盖作废、落回下一级
    monkeypatch.setenv("STARDUST_WATERMARK_LOGO_PATH", str(tmp_path / "nope.svg"))
    service_missing = WatermarkApply()
    assert service_missing.logo_source_path == str(dir_logo)


def test_构造_logo全缺_image_video自动off(caplog: Any, monkeypatch, tmp_path: Path) -> None:
    """logo 找不到 ⇒ warn 一句 ＋ `region=None`。

    把素材目录与两级 env 全指走（默认目录不存在时同样走这一支）。
    """
    monkeypatch.setattr(watermark_apply, "WATERMARK_VENDOR_DIR", tmp_path / "no-vendor")
    monkeypatch.setenv("STARDUST_WATERMARK_LOGO_DIR", str(tmp_path / "empty"))
    monkeypatch.delenv("STARDUST_WATERMARK_LOGO_PATH", raising=False)
    monkeypatch.delenv("STARDUST_WATERMARK_AUDIO_MARKER_PATH", raising=False)
    with caplog.at_level(logging.WARNING, logger=logger_name):
        service = WatermarkApply()
    assert service.cached_logo_path is None
    assert service.region is None
    assert service.marker_path is None
    assert service.precheck(str(tmp_path / "gone.png"), TOOL_KIND_IMAGE) is False
    assert "watermark logo not found; image/video overlay disabled." in caplog.text


# ── 真 ffmpeg（F-01：小样输入，离线）────────────────────────────────────


def _make_media(ffmpeg: str, target: Path, args: list[str]) -> None:
    completed = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args, str(target)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr


def _probe_duration(ffprobe: str, target: Path) -> float:
    import json

    completed = subprocess.run(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            str(target),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    info = json.loads(completed.stdout)
    return float(info["format"]["duration"])


def test_真ffmpeg_音频尾接marker_时长变长(tmp_path: Path) -> None:
    """audio 支：0.3s 正弦 ＋ 1s 测试标记 wav ⇒ 产物时长**大于**原输入。

    marker 由 ffmpeg 在 tmp_path 现造（`stardust-audio-marker.wav` 的标准形状）。
    """
    import asyncio
    import os

    from canvas.ffmpeg_tools import ffprobe_executable, resolve_executable, TOOL_FFMPEG

    ffmpeg = resolve_executable(TOOL_FFMPEG)
    ffprobe = ffprobe_executable()
    source = tmp_path / "tone.mp3"
    _make_media(
        ffmpeg,
        source,
        ["-f", "lavfi", "-i", "sine=frequency=440:duration=0.3", "-ac", "1", "-ar", "8000"],
    )
    marker = tmp_path / "stardust-audio-marker.wav"
    _make_media(
        ffmpeg,
        marker,
        ["-f", "lavfi", "-i", "sine=frequency=660:duration=1", "-ac", "1", "-ar", "8000"],
    )
    output = tmp_path / "staged.mp3.watermark-tmp.mp3"
    source.rename(tmp_path / "staged.mp3")
    staged = tmp_path / "staged.mp3"
    before = _probe_duration(ffprobe, staged)

    service = WatermarkApply.__new__(WatermarkApply)
    service.enabled = True
    service.region = "domestic"
    service.logo_source_path = None
    service.cached_logo_path = None
    service.marker_path = str(marker)

    outcome = asyncio.run(service.apply_staged(str(staged), TOOL_KIND_AUDIO))

    assert outcome is True
    assert not output.exists()  # rename 原地覆盖
    after = _probe_duration(ffprobe, staged)
    assert after > before


def test_真ffmpeg_图片叠标_可播且尺寸不变(tmp_path: Path) -> None:
    """image 支：64x64 PNG ＋ 32x32 PNG logo（ffmpeg 现造）⇒ 产物是可读 PNG、64x64。"""
    import asyncio

    from canvas.ffmpeg_tools import ffprobe_executable, resolve_executable, TOOL_FFMPEG

    ffmpeg = resolve_executable(TOOL_FFMPEG)
    staged = tmp_path / "pic.png"
    _make_media(
        ffmpeg,
        staged,
        ["-f", "lavfi", "-i", "color=c=red:s=64x64:d=0.1", "-frames:v", "1"],
    )
    logo = tmp_path / "logo.png"
    _make_media(
        ffmpeg,
        logo,
        ["-f", "lavfi", "-i", "color=c=blue:s=32x32:d=0.1", "-frames:v", "1"],
    )
    service = WatermarkApply.__new__(WatermarkApply)
    service.enabled = True
    service.region = "domestic"
    service.logo_source_path = str(logo)
    service.cached_logo_path = str(logo)
    service.marker_path = None

    outcome = asyncio.run(service.apply_staged(str(staged), TOOL_KIND_IMAGE))

    assert outcome is True
    assert not Path(f"{staged}.watermark-tmp.png").exists()
    completed = subprocess.run(
        [
            ffprobe_executable(),
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_streams",
            str(staged),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    import json

    streams = json.loads(completed.stdout)["streams"]
    assert int(streams[0]["width"]) == 64
    assert streams[0]["codec_name"] == "png"
    assert OVERLAY_DEFAULT_WIDTH == 391

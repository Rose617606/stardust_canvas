r"""`audio_probe.ffprobe_executable` 的解析顺序（2026-10-17 随包定案）。

`mcp_server` 的零接触隔离要求这一小段**不 import 画布侧代码**（见 `audio_probe.py`
模块头），所以它自带一份与 `canvas/ffmpeg_tools.py` 同形的三级解析。这里把三档
（env → 包内 → PATH）与"都没有时的人话"逐档咬住——两处分叉会直接表现为
"网关能用、MCP 工具找不到"。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from mcp_server import audio_probe
from mcp_server.audio_probe import ENV_FFPROBE_PATH, AudioProbeError, ffprobe_executable


def test_解析顺序_env压过包内与PATH(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(ENV_FFPROBE_PATH, "D:/user/ffprobe.exe")
    monkeypatch.setattr(
        audio_probe, "bundled_dirs", lambda: (Path("D:/bundle/vendor/ffmpeg"),)
    )
    monkeypatch.setattr(audio_probe, "path_on_system", lambda: "D:/path/ffprobe.exe")
    assert ffprobe_executable() == "D:/user/ffprobe.exe"


def test_解析顺序_没env时用包内那份(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    bundle = tmp_path / "vendor" / "ffmpeg"
    bundle.mkdir(parents=True)
    bundled_exe = bundle / f"ffprobe{audio_probe.EXECUTABLE_SUFFIX}"
    bundled_exe.write_bytes(b"")

    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    monkeypatch.setattr(audio_probe, "bundled_dirs", lambda: (bundle,))
    monkeypatch.setattr(audio_probe, "path_on_system", lambda: "D:/path/ffprobe.exe")
    assert ffprobe_executable() == str(bundled_exe)


def test_解析顺序_包内不在时用系统PATH(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    monkeypatch.setattr(
        audio_probe, "bundled_dirs", lambda: (tmp_path / "absent-bundle",)
    )
    monkeypatch.setattr(audio_probe, "path_on_system", lambda: "/usr/local/bin/ffprobe")
    assert ffprobe_executable() == "/usr/local/bin/ffprobe"


def test_解析顺序_三档都没有给人话(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """★ 不许回裸名：三档都没有就当场报一句点名三条路的错。"""
    absent = tmp_path / "absent-bundle"
    monkeypatch.delenv(ENV_FFPROBE_PATH, raising=False)
    monkeypatch.setattr(audio_probe, "bundled_dirs", lambda: (absent,))
    monkeypatch.setattr(audio_probe, "path_on_system", lambda: None)

    with pytest.raises(AudioProbeError) as caught:
        ffprobe_executable()
    message = str(caught.value)
    assert ENV_FFPROBE_PATH in message
    assert "PATH" in message
    assert "vendor" in message
    assert str(absent) in message

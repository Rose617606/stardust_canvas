"""未净关机标记（三态）。

- 标记文件 `.stardust/gateway-shutdown.marker`（`SHUTDOWN_MARKER_FILE`）；
- 优雅退出写它；
- 启动读取并删掉；只有“无标记且有记录”才判 unclean。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engines.generation_shutdown import (
    SHUTDOWN_MARKER_FILE,
    detect_and_clear_unclean_marker,
    write_shutdown_marker,
)


def marker_path(workspace: Path) -> Path:
    return workspace / ".stardust" / SHUTDOWN_MARKER_FILE


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    return tmp_path


# ── 三态 ────────────────────────────────────────────────────────


async def test_标记三态_无标记有记录unclean_有标记干净且删文件_无记录干净(
    workspace: Path,
) -> None:
    # ① 无标记 + 有记录 ⇒ unclean
    assert detect_and_clear_unclean_marker(workspace, has_records=True) is True

    # ② 有标记 ⇒ 干净，且文件被删（下一次不再判）
    write_shutdown_marker(workspace)
    assert marker_path(workspace).is_file()
    payload = json.loads(marker_path(workspace).read_text(encoding="utf-8"))
    assert isinstance(payload.get("writtenAt"), int)
    assert payload.get("signal") is None
    assert detect_and_clear_unclean_marker(workspace, has_records=True) is False
    assert not marker_path(workspace).exists()

    # ③ 无记录 ⇒ 干净（标记缺失也不喊）
    assert detect_and_clear_unclean_marker(workspace, has_records=False) is False


def test_有signal时标记写入该signal(workspace: Path) -> None:
    """`write_shutdown_marker(signal="SIGTERM")` 必须把信号原值写进标记 JSON。"""
    write_shutdown_marker(workspace, signal="SIGTERM")

    payload = json.loads(marker_path(workspace).read_text(encoding="utf-8"))
    assert isinstance(payload.get("writtenAt"), int)
    assert payload.get("signal") == "SIGTERM"

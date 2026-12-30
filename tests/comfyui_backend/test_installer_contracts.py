"""安装器的目录/标记契约：安装身份与协议文件名。

这些值决定"已有安装在哪、是否装好、锁文件叫什么"——改名会让老安装认不出或
并发保护失效。这里用字面量钉住，不经常量互证（常量被改时本件会红）。
"""

from __future__ import annotations

import os
import sys

import pytest

from comfyui_backend.constants import (
    COMFYUI_ENTRY_FILENAME,
    INSTALL_STATE_FILENAME,
    READY_MARKER_FILENAME,
    STAGING_CLAIM_SUFFIX,
)
from comfyui_backend.installer import (
    InstallClaimState,
    _windows_pid_alive,
    bundle_directory,
    classify_install_claim,
    pid_is_alive,
)


def test_protocol_file_names_are_pinned() -> None:
    assert READY_MARKER_FILENAME == ".ready"
    assert INSTALL_STATE_FILENAME == "install-state.json"
    assert STAGING_CLAIM_SUFFIX == ".lock"
    assert COMFYUI_ENTRY_FILENAME == "main.py"


def test_bundle_directory_identity_is_pinned() -> None:
    # 目录名＝版本 + buildId + target 的短哈希；变了＝已有安装目录改名。
    assert bundle_directory("1.0", "b1", "") == "bBrBgiA"
    assert bundle_directory("1.0", "b1", "win") == "bO9Vbjg"
    assert bundle_directory("2.0", "b1", "") != bundle_directory("1.0", "b1", "")


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 进程探测仅在本机 Windows 有意义")
def test_windows_pid_probe_reports_alive_and_dead() -> None:
    assert _windows_pid_alive(os.getpid()) is True
    assert _windows_pid_alive(2_147_483_647) is False


def test_invalid_pids_are_never_alive() -> None:
    for pid in (0, -1, True, "1", 1.0, None):
        assert pid_is_alive(pid) is False


def test_classify_claim_with_invalid_pid_is_unknown(tmp_path) -> None:
    claim = tmp_path / "claim.lock"
    claim.write_text('{"pid": 0}', encoding="utf-8")
    assert classify_install_claim(claim) is InstallClaimState.UNKNOWN

r"""P-492 打包输出根路径决策的可测接缝（红先行）。

## 它回答什么问题

`build_desktop.ps1` 的默认输出根 `packaging\dist` 在深层仓库/长路径下会把
FlashVSR 的 vendor 深路径顶过传统 MAX_PATH（260 含结尾空字符），拷贝到一半
才炸。本文件把「默认根选择／超长检测／自动短根／显式根拒绝」抽成
`packaging\build_path_helpers.ps1` 的纯函数，并用
`packaging\verify_dist_root_selection.ps1` 做正/负/边界控。

## 为什么用独立自检脚本 + pytest 包装

PowerShell 5.1 的纯函数没法被 pytest 直接 import；自检脚本 dot-source 与
build_desktop.ps1 同一份 helper（不复制第二份逻辑），pytest 只负责
「跑它、看退出码、看 PASS 标记」。真出包（4GB、vpk、真机）不在本测试范围。

★ 红先行：helper 未落地时 dot-source 失败 / 决策函数不存在，本文件红；
   当前全部用例（含 259/260 边界）通过后为绿。
"""

from __future__ import annotations

import locale
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VERIFY_SCRIPT = PROJECT_ROOT / "packaging" / "verify_dist_root_selection.ps1"
HELPERS_SCRIPT = PROJECT_ROOT / "packaging" / "build_path_helpers.ps1"
POWERSHELL_TIMEOUT_SECONDS = 120


def _decode_console(data: bytes) -> str:
    """解码 PowerShell 5.1 重定向输出（本机控制台码页是 cp936）。"""
    preferred_encoding = locale.getpreferredencoding(False) or "utf-8"
    for encoding in (preferred_encoding, "utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def test_输出根决策自检全部通过() -> None:
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(VERIFY_SCRIPT),
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        timeout=POWERSHELL_TIMEOUT_SECONDS,
    )
    output = _decode_console(result.stdout) + "\n" + _decode_console(result.stderr)
    assert result.returncode == 0, f"输出根决策自检失败（exit {result.returncode}）：\n{output}"
    assert "DIST-ROOT-CHECK PASS" in output, f"自检没有打印 PASS 标记：\n{output}"


def test_决策函数单独成文件且被构建脚本引用() -> None:
    """单一实现：build_desktop.ps1 必须 dot-source 同一份 helper，禁止复制第二份。"""
    assert HELPERS_SCRIPT.is_file(), f"缺少路径决策 helper：{HELPERS_SCRIPT}"
    build_script = (PROJECT_ROOT / "packaging" / "build_desktop.ps1").read_text(encoding="utf-8")
    assert "build_path_helpers.ps1" in build_script, "build_desktop.ps1 没有引用路径决策 helper"

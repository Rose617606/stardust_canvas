r"""P-153b 发版依赖锁闸的负控（`packaging/build_backend.ps1` 的 `-Release` 锁校验）。

Why 单独守这一条：锁校验是「发版产物能不能在干净机器上重建」的第一道门。
它坏了不会让任何功能测试变红——只会在发版当天把坏锁打进包（或把好锁拒掉）。
本文件做两件事：

1. 五类坏锁（缺锁／格式／包数／正文 SHA／全文件 SHA）各自必须 exit 2 且报对原因，
   并且**必须在锁校验阶段停下**（不许走到 Nuitka 安装/编译）；
2. 一条一致性守卫：仓库真实锁的两枚 SHA 必须与脚本内嵌的期望值一致——
   防止「改了锁、忘了改脚本」这种两边各自自洽、合起来发不出版的分叉。

★ 所有用例都在 pytest 的 `tmp_path` 里复制脚本与锁，绝不修改仓库内文件；
★ 用例只走锁的身份校验，不依赖当前解释器的包集合，因此不联网、不装包、不构建。
"""

from __future__ import annotations

import hashlib
import locale
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from packaging_support import require_python_executable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_SOURCE = PROJECT_ROOT / "packaging" / "build_backend.ps1"
LOCK_SOURCE = PROJECT_ROOT / "packaging" / "requirements-3.12.lock"

POWERSHELL_TIMEOUT_SECONDS = 60
EXPECTED_REJECT_EXIT_CODE = 2

# 只在构建阶段出现的两行；负控必须停在它们之前（出现了＝锁闸顺序坏了）。
FORBIDDEN_BUILD_MARKERS = ("安装 Nuitka", "开始 Nuitka 编译")

# 脚本里的三枚「锁身份」期望值变量名（一致性守卫按变量名从脚本文本取出字面值）。
LOCK_BODY_SHA_VARIABLE = "LockExpectedBodySha256"
LOCK_FILE_SHA_VARIABLE = "LockExpectedFileSha256"
LOCK_PACKAGE_COUNT_VARIABLE = "LockExpectedPackageCount"


def _decode_console(data: bytes) -> str:
    """解码 PowerShell 5.1 重定向输出的字节。

    Why 不写死 utf-8：Windows 控制台输出编码跟随系统码页（本机 cp936），
    中文报错是 GBK 字节；写死 utf-8 会把每条断言都变成「编码不对」的假红。
    """
    preferred_encoding = locale.getpreferredencoding(False) or "utf-8"
    for encoding in (preferred_encoding, "utf-8", "gbk"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _run_release_gate(
    tmp_path: Path, lock_bytes: bytes | None
) -> subprocess.CompletedProcess[bytes]:
    """在 tmp 目录里复制脚本（和锁），跑一次 `-Release`；不碰仓库内文件。

    解释器由 `packaging_support` 解析（环境变量 → 构建输入自动发现）；
    本机确实没有 3.12 构建环境时 skip 并点名变量，而不是把「缺件」报成测试红。
    """
    python_exe = require_python_executable()
    script_copy = tmp_path / SCRIPT_SOURCE.name
    shutil.copyfile(SCRIPT_SOURCE, script_copy)
    if lock_bytes is not None:
        (tmp_path / LOCK_SOURCE.name).write_bytes(lock_bytes)
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script_copy),
            "-Release",
            "-PythonExe",
            str(python_exe),
        ],
        cwd=tmp_path,
        capture_output=True,
        timeout=POWERSHELL_TIMEOUT_SECONDS,
    )


def _assert_rejected_before_build(
    result: subprocess.CompletedProcess[bytes], expected_message: str
) -> None:
    """判据三件套：退出码 2、中文报错命中、没进构建阶段。"""
    combined = f"{_decode_console(result.stdout)}\n{_decode_console(result.stderr)}"
    assert result.returncode == EXPECTED_REJECT_EXIT_CODE, (
        f"期望 exit {EXPECTED_REJECT_EXIT_CODE}（锁校验拒绝），实际 {result.returncode}；"
        f"输出：\n{combined}"
    )
    assert expected_message in combined, (
        f"输出里没有预期的中文报错「{expected_message}」；输出：\n{combined}"
    )
    for marker in FORBIDDEN_BUILD_MARKERS:
        assert marker not in combined, (
            f"负控走进了构建阶段（输出出现「{marker}」）；锁闸顺序坏了：\n{combined}"
        )


def _normalized_lock_lines() -> list[str]:
    """读仓库真实锁，CRLF→LF 后按行切开（与脚本 Get-LockNormalizedBytes 同口径）。"""
    normalized = LOCK_SOURCE.read_bytes().replace(b"\r\n", b"\n")
    return normalized.decode("utf-8", errors="replace").split("\n")


def _first_package_line_index(lines: list[str]) -> int:
    """返回第一条包行（非空、非注释）的下标。

    Why 不写死行号：锁头行数会变；写死行号＝测试自己先漂。
    """
    for index, line in enumerate(lines):
        if line and not line.startswith("#"):
            return index
    raise AssertionError("仓库锁里没有任何包行，锁本身已坏")


def _read_script_constant(script_text: str, variable_name: str) -> str:
    """从脚本源码取出 `$Variable = "..."` / `$Variable = 50` 的字面值。"""
    pattern = rf'\${re.escape(variable_name)}\s*=\s*(?:"([^"]*)"|(\d+))'
    match = re.search(pattern, script_text)
    assert match is not None, f"脚本里找不到 {variable_name} 的定义"
    literal = match.group(1) if match.group(1) is not None else match.group(2)
    return literal


@pytest.fixture()
def legal_lock_lines() -> list[str]:
    """每个用例一份可变副本，互不影响。"""
    return _normalized_lock_lines()


def test_缺锁时发版构建被拒绝(tmp_path: Path) -> None:
    result = _run_release_gate(tmp_path, lock_bytes=None)
    _assert_rejected_before_build(result, "缺少依赖锁")


def test_锁行不是名称等号版本时被拒绝(
    tmp_path: Path, legal_lock_lines: list[str]
) -> None:
    index = _first_package_line_index(legal_lock_lines)
    legal_lock_lines[index] = "requests>=2.0"
    lock_bytes = "\n".join(legal_lock_lines).encode("utf-8")
    result = _run_release_gate(tmp_path, lock_bytes)
    _assert_rejected_before_build(result, "格式不对")


def test_包数不是五十时被拒绝(
    tmp_path: Path, legal_lock_lines: list[str]
) -> None:
    index = _first_package_line_index(legal_lock_lines)
    del legal_lock_lines[index]  # 50 → 49 包
    lock_bytes = "\n".join(legal_lock_lines).encode("utf-8")
    result = _run_release_gate(tmp_path, lock_bytes)
    _assert_rejected_before_build(result, "包数不对")


def test_正文被改动时被拒绝(
    tmp_path: Path, legal_lock_lines: list[str]
) -> None:
    # 只改版本号，行格式仍合法、包数仍是 50 ⇒ 必须由正文 SHA 判据拒绝。
    index = _first_package_line_index(legal_lock_lines)
    package_name, package_version = legal_lock_lines[index].split("==", 1)
    legal_lock_lines[index] = f"{package_name}=={package_version}.0"
    lock_bytes = "\n".join(legal_lock_lines).encode("utf-8")
    result = _run_release_gate(tmp_path, lock_bytes)
    _assert_rejected_before_build(result, "正文 SHA256 不匹配")


def test_锁头被改动时被拒绝(
    tmp_path: Path, legal_lock_lines: list[str]
) -> None:
    # 只改注释行：正文（包行）不变 ⇒ 正文 SHA 仍对，必须由全文件 SHA 判据拒绝。
    header_index = next(
        index for index, line in enumerate(legal_lock_lines) if line.startswith("#")
    )
    legal_lock_lines[header_index] = f"{legal_lock_lines[header_index]} (tampered)"
    lock_bytes = "\n".join(legal_lock_lines).encode("utf-8")
    result = _run_release_gate(tmp_path, lock_bytes)
    _assert_rejected_before_build(result, "全文件 SHA256 不匹配")


def test_脚本内嵌的锁期望值与仓库真实锁一致() -> None:
    """防止「改了锁、忘了改脚本」：两枚 SHA 与包数必须两边相等。"""
    script_text = SCRIPT_SOURCE.read_text(encoding="utf-8")
    expected_body_sha = _read_script_constant(script_text, LOCK_BODY_SHA_VARIABLE).upper()
    expected_file_sha = _read_script_constant(script_text, LOCK_FILE_SHA_VARIABLE).upper()
    expected_package_count = int(
        _read_script_constant(script_text, LOCK_PACKAGE_COUNT_VARIABLE)
    )

    # 与脚本 Assert-ReleaseLockFile 完全同口径：CRLF→LF 归一、跳过锁头与空行、
    # 包行按 LF 连接且末尾补一个 LF。
    normalized = LOCK_SOURCE.read_bytes().replace(b"\r\n", b"\n")
    lines = normalized.decode("utf-8", errors="replace").split("\n")
    body_lines = [line for line in lines if line and not line.startswith("#")]
    body_sha = hashlib.sha256(
        ("\n".join(body_lines) + "\n").encode("utf-8")
    ).hexdigest().upper()
    file_sha = hashlib.sha256(normalized).hexdigest().upper()

    drift_hint = (
        "改了 requirements-3.12.lock 就必须同步更新 build_backend.ps1 里的 "
        "$LockExpected…（P-153b：两边分叉＝好锁被拒或坏锁放行）"
    )
    assert len(body_lines) == expected_package_count, (
        f"锁包数 {len(body_lines)} 与脚本期望 {expected_package_count} 不一致；{drift_hint}"
    )
    assert body_sha == expected_body_sha, (
        f"锁正文 SHA256 {body_sha} 与脚本期望 {expected_body_sha} 不一致；{drift_hint}"
    )
    assert file_sha == expected_file_sha, (
        f"锁全文件 SHA256 {file_sha} 与脚本期望 {expected_file_sha} 不一致；{drift_hint}"
    )

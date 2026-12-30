"""`packaging/apply_delta_update.ps1` 的脚本逻辑层回归。

覆盖：脚本逻辑层（分支判断/身份校验/CheckOnly/前置校验/回滚编排）
不覆盖：真 Update.exe patch/apply 的包合成语义、真实安装目录/备份/回滚、
        build_desktop.ps1 与真包构建（需 fullpy 与真 Update.exe，开发机不具备）

## 沙箱怎么造

纯临时目录：用 zip 造带 nuspec 的 full/delta nupkg；假 `Update.cmd` 只按环境变量
把预制的 reconstructed nupkg 复制到 `--output`，不碰真 Velopack；`-CheckOnly`
路径不传 `-CurrentDir`，因此不接触安装。apply 回滚用假 apply 删掉一个必需文件，
让脚本的后置校验失败，再断言备份恢复。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "packaging" / "apply_delta_update.ps1"
WINDOWS_POWERSHELL = Path(
    r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
)
POWERSHELL = (
    str(WINDOWS_POWERSHELL)
    if sys.platform == "win32" and WINDOWS_POWERSHELL.is_file()
    else None
)
pytestmark = pytest.mark.skipif(
    POWERSHELL is None or not SCRIPT.is_file(),
    reason="apply_delta_update.ps1 只在 Windows 开发机验证",
)


@pytest.fixture
def sandbox() -> Path:
    """ASCII 路径的临时沙箱（pytest 的 tmp_path 带中文用例名，robocopy 会添乱）。"""
    path = Path(tempfile.mkdtemp(prefix="h8-delta-"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)

_INSTALL_FILES = (
    "StardustCanvas.exe",
    "resources/backend/canvas-gateway.exe",
    "resources/web/index.html",
    "resources/python312/python.exe",
    "resources/workers/tts_local/server.py",
    "resources/runtime-bundle/backend-bundle.json",
    "resources/opencode/opencode.exe",
)


def _nuspec(*, package_id: str, version: str, channel: str = "stable") -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://schemas.microsoft.com/packaging/2010/07/nuspec.xsd">'
        "<metadata>"
        f"<id>{package_id}</id>"
        f"<version>{version}</version>"
        f"<channel>{channel}</channel>"
        "<mainExe>StardustCanvas.exe</mainExe>"
        "</metadata></package>"
    )


def _write_nupkg(
    path: Path,
    *,
    version: str,
    package_id: str = "StardustCanvas",
    main: bool,
    diff: bool = False,
) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "package.nuspec",
            _nuspec(package_id=package_id, version=version),
        )
        if main:
            archive.writestr("lib/app/StardustCanvas.exe", b"MZ-fake")
        if diff:
            archive.writestr("lib/app/old.diff", b"delta-bytes")


def _write_current(root: Path, version: str = "0.3.3") -> None:
    for relative in _INSTALL_FILES:
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"installed")
    (root / "sq.version").write_text(
        _nuspec(package_id="StardustCanvas", version=version), encoding="utf-8"
    )


def _write_fake_update(root: Path) -> Path:
    script = root / "Update.cmd"
    script.write_text(
        "\r\n".join(
            (
                "@echo off",
                'if not "%H8_PATCH_MARKER%"=="" echo patch>>"%H8_PATCH_MARKER%"',
                'if /I "%~1"=="patch" (',
                '  copy /Y "%H8_PATCH_SOURCE%" "%H8_PATCH_OUTPUT%" >nul',
                "  exit /b 0",
                ")",
                'if /I "%~1"=="apply" (',
                '  if "%H8_APPLY_BROKEN%"=="1" del "%H8_CURRENT_DIR%\\resources\\web\\index.html" >nul 2>&1',
                '  if "%H8_APPLY_SUCCESS%"=="1" copy /Y "%~dp0delta.version" "%H8_CURRENT_DIR%\\sq.version" >nul',
                "  exit /b 0",
                ")",
                "exit /b 0",
                "",
            )
        ),
        encoding="ascii",
    )
    return script


def _run(
    sandbox: Path,
    *,
    base: Path,
    delta: Path,
    patch_source: Path,
    current: Path | None = None,
    check_only: bool = False,
    broken_apply: bool = False,
    apply_success: bool = False,
) -> subprocess.CompletedProcess[str]:
    work = sandbox / "work"
    work.mkdir(exist_ok=True)
    marker = sandbox / "patch-called.txt"
    if apply_success:
        (sandbox / "delta.version").write_text(
            _nuspec(package_id="StardustCanvas", version="0.3.4"), encoding="utf-8"
        )
    env = {
        **os.environ,
        "H8_PATCH_MARKER": str(marker),
        "H8_PATCH_SOURCE": str(patch_source),
        "H8_PATCH_OUTPUT": str(work / "reconstructed-full.nupkg"),
        "H8_CURRENT_DIR": str(current or ""),
        "H8_APPLY_BROKEN": "1" if broken_apply else "0",
        "H8_APPLY_SUCCESS": "1" if apply_success else "0",
    }
    command = [
        POWERSHELL or "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(SCRIPT),
        "-UpdateExe",
        str(_write_fake_update(sandbox)),
        "-BaseNupkg",
        str(base),
        "-DeltaNupkg",
        str(delta),
        "-WorkDir",
        str(work),
    ]
    if current is not None:
        command.extend(["-CurrentDir", str(current)])
    if check_only:
        command.append("-CheckOnly")
    return subprocess.run(
        command,
        cwd=sandbox,
        env=env,
        capture_output=True,
        text=True,
        encoding="cp936",
        errors="replace",
        timeout=120,
        check=False,
    )


def _packages(sandbox: Path) -> dict[str, Path]:
    packages = {
        "full": sandbox / "full.nupkg",
        "delta": sandbox / "delta.nupkg",
        "reconstructed": sandbox / "reconstructed.nupkg",
    }
    _write_nupkg(packages["full"], version="0.3.3", main=True)
    _write_nupkg(packages["delta"], version="0.3.4", main=False, diff=True)
    _write_nupkg(packages["reconstructed"], version="0.3.4", main=True)
    return packages


def test_check_only_重建成功且不接触安装(sandbox: Path) -> None:
    packages = _packages(sandbox)
    result = _run(
        sandbox,
        base=packages["full"],
        delta=packages["delta"],
        patch_source=packages["reconstructed"],
        check_only=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "CHECK OK" in result.stdout
    assert (sandbox / "patch-called.txt").is_file()
    assert not (sandbox / "current").exists()


def test_delta_误当full基线_在patch前拒绝(sandbox: Path) -> None:
    packages = _packages(sandbox)
    delta_next = sandbox / "delta-next.nupkg"
    _write_nupkg(delta_next, version="0.3.5", main=False, diff=True)
    result = _run(
        sandbox,
        base=packages["delta"],
        delta=delta_next,
        patch_source=packages["reconstructed"],
        check_only=True,
    )

    assert result.returncode != 0
    assert "has no usable lib/app/StardustCanvas.exe" in result.stdout + result.stderr
    assert not (sandbox / "patch-called.txt").exists()


def test_包身份不一致拒绝(sandbox: Path) -> None:
    packages = _packages(sandbox)
    other = sandbox / "other.nupkg"
    _write_nupkg(other, version="0.3.4", package_id="OtherApp", main=False, diff=True)
    result = _run(
        sandbox,
        base=packages["full"],
        delta=other,
        patch_source=packages["reconstructed"],
        check_only=True,
    )

    assert result.returncode != 0
    assert "identities differ" in result.stdout + result.stderr
    assert not (sandbox / "patch-called.txt").exists()


def test_delta版本不高于基线拒绝(sandbox: Path) -> None:
    packages = _packages(sandbox)
    same_version = sandbox / "delta-same.nupkg"
    _write_nupkg(same_version, version="0.3.3", main=False, diff=True)
    result = _run(
        sandbox,
        base=packages["full"],
        delta=same_version,
        patch_source=packages["reconstructed"],
        check_only=True,
    )

    assert result.returncode != 0
    assert "must be newer than base" in result.stdout + result.stderr
    assert not (sandbox / "patch-called.txt").exists()


def test_重建包不是full_拒绝(sandbox: Path) -> None:
    packages = _packages(sandbox)
    bad = sandbox / "bad-reconstructed.nupkg"
    _write_nupkg(bad, version="0.3.3", main=True)
    result = _run(
        sandbox,
        base=packages["full"],
        delta=packages["delta"],
        patch_source=bad,
        check_only=True,
    )

    assert result.returncode != 0
    assert "version is 0.3.3, expected 0.3.4" in result.stdout + result.stderr
    assert (sandbox / "patch-called.txt").is_file()


def test_apply成功_打印UPDATE_OK且不进catch(sandbox: Path) -> None:
    """P-382：空数组在 StrictMode 下不能把成功 apply 误判成失败。"""
    packages = _packages(sandbox)
    current = sandbox / "current"
    _write_current(current)
    result = _run(
        sandbox,
        base=packages["full"],
        delta=packages["delta"],
        patch_source=packages["reconstructed"],
        current=current,
        apply_success=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout + result.stderr
    assert "UPDATE OK: 0.3.4 is applied" in output
    assert "Rollback" not in output
    assert "0.3.4" in (current / "sq.version").read_text(encoding="utf-8")


def test_apply后置校验失败_回滚恢复安装(sandbox: Path) -> None:
    """P-382：成功回滚必须打印 verified，不能被空数组 .Count 误报失败。"""
    packages = _packages(sandbox)
    current = sandbox / "current"
    _write_current(current)
    result = _run(
        sandbox,
        base=packages["full"],
        delta=packages["delta"],
        patch_source=packages["reconstructed"],
        current=current,
        broken_apply=True,
    )

    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "Post-apply validation failed" in output
    assert "Rollback completed and verified" in output
    assert (current / "resources" / "web" / "index.html").is_file()

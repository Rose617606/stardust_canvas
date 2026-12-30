"""P-492 test-only 补牙：构建脚本默认根自动短根端到端 ＋ 空 child/空源目录可达。

只新增本文件；不改 design 的 5 个文件。A 用合成树 + **被注入安全短根**的 helper 副本，
绝不写 C:\\stardust-dist / D:\\stardust-dist，也不跑 4GB 出包。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import test_packaging_runtime_bundle as _bundle_tests
from test_packaging_runtime_bundle import (
    _combined_output,
    _prepare_build_with_runtime_bundle,
    _run_powershell,
    require_python_runtime_dir,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HELPERS_SCRIPT = PROJECT_ROOT / "packaging" / "build_path_helpers.ps1"
POWERSHELL_TIMEOUT_SECONDS = 180


def test_A_构建脚本默认根超限_自动短根并写实际根记录(
    monkeypatch,
) -> None:
    """合成树默认根必然超 259 ⇒ build_desktop 自动改短根，记录写实际根/决策。

    安全注入：只改**合成树里的 helper 副本**，让短根候选落到临时 ASCII 短路径；
    真实 `packaging/build_path_helpers.ps1` 一字未动，也不会创建 C:\\stardust-dist。
    Why 不用 `tmp_path`：pytest 临时目录名带中文用例名，再叠 60 字符深目录会先在
    造树时撞 MAX_PATH；这里用 ASCII 短基座。
    """
    with tempfile.TemporaryDirectory(prefix="p492-a-") as temp_dir:
        base = Path(temp_dir)
        deep = base / ("d" * 60)
        project_root, bundle_dir, archive = _prepare_build_with_runtime_bundle(deep)
        safe_short_root = base / "safe-short"

        helper_copy = project_root / "packaging" / "build_path_helpers.ps1"
        override = """

function Get-ShortDistRootCandidate {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$PackagingDir,
        [Parameter(Mandatory = $true)][string]$ShortRootDirName
    )
    return (Join-Path $env:P492_SAFE_SHORT_ROOT $ShortRootDirName)
}
"""
        helper_copy.write_text(
            helper_copy.read_text(encoding="utf-8") + override, encoding="utf-8"
        )
        monkeypatch.setenv("P492_SAFE_SHORT_ROOT", str(safe_short_root))

        python_runtime_dir = require_python_runtime_dir()
        arguments = [
            "-ReleasesDir",
            str(base / "releases"),
            "-BackendDistDir",
            str(deep / "backend-dist"),
            "-PythonRuntimeDir",
            str(python_runtime_dir),
            "-RuntimeBundleDir",
            str(bundle_dir),
            "-LocalWorkerDir",
            str(deep / "local-worker"),
            "-SkipVpk",
            "-RuntimeBundleArchive",
            str(archive),
        ]
        result = _run_powershell(
            project_root / "packaging" / "build_desktop.ps1", arguments, deep
        )
        output = _combined_output(result)
        assert result.returncode == 0, f"合成构建失败（exit {result.returncode}）：\n{output}"

        actual_root = safe_short_root / "stardust-dist"
        record = (actual_root / "build-desktop-record.txt").read_text(encoding="utf-8")
        assert f"输出根: {actual_root}" in record, "记录没写实际短根"
        assert "输出根决策: 自动改用短根" in record, "记录没写自动短根决策"
        assert "上限 259" in record, "记录没写 MAX_PATH 上限口径"
        assert not (project_root / "packaging" / "dist" / "StardustCanvas-win32-x64").exists(), (
            "默认深根下不应再组装产物"
        )


def test_B_Join_OutputPath空child与空源目录可达() -> None:
    """空相对路径 ⇒ 直接返回根；空源目录 ⇒ 最长相对路径为空串。"""
    with tempfile.TemporaryDirectory(prefix="p492-b-") as temp_dir:
        base = Path(temp_dir)
        empty_dir = base / "empty-source"
        empty_dir.mkdir()
        probe = base / "probe.ps1"
        probe.write_text(
            "\n".join(
                [
                    f". '{HELPERS_SCRIPT}'",
                    "$joined = Join-OutputPath -Root 'C:\\root' -RelativePath ''",
                    f"$empty = Get-LongestRelativeFilePath -Root '{empty_dir}'",
                    "Write-Output \"JOIN=$joined\"",
                    "Write-Output \"EMPTY=$empty\"",
                ]
            ),
            encoding="utf-8",
        )
        result: subprocess.CompletedProcess[bytes] = _run_powershell(probe, [], base)
        output = _combined_output(result)
        assert result.returncode == 0, f"helper 探针失败：\n{output}"
        assert "JOIN=C:\\root" in output, f"空 child 未原样返回根：\n{output}"
        assert "EMPTY=" in output, f"空源目录未返回空串：\n{output}"


def test_C_runtime_bundle是唯一最深源_删掉它决策会变(
    monkeypatch,
) -> None:
    """runtime-bundle 必须进源收集列表：它是唯一最深源时决定短根决策。

    合成树给 runtime-bundle 造一条 150 字符相对路径；Python runtime 的 101 字符
    不是最长。基座刻意选短：含 150 字符 ⇒ 超 259 改短根；若删掉 runtime-bundle
    源项，最长退回 101 字符 ⇒ 默认根合格、决策变成 default，本用例红。
    """
    with tempfile.TemporaryDirectory(prefix="p492-c-") as temp_dir:
        base = Path(temp_dir)
        # 只给变异复咬用：把合成树要复制的 build_desktop.ps1 换成临时副本。
        build_script_override = os.environ.get("P492_BUILD_SCRIPT")
        if build_script_override:
            monkeypatch.setattr(_bundle_tests, "BUILD_SCRIPT", Path(build_script_override))
        project_root, bundle_dir, archive = _prepare_build_with_runtime_bundle(base)
        # 短根要落到**更短**的独立临时目录：base/safe-short 会让短根探针也超 259，
        # 决策会变成「两个候选都太深」而 throw（C 要验的是自动短根分支）。
        safe_short_root = Path(tempfile.mkdtemp(prefix="s-"))

        deep_relative = "a" * 50 + "\\" + "b" * 50 + "\\" + "c" * 42 + "\\f.bin"
        assert len(deep_relative) == 150
        deep_file = bundle_dir / deep_relative
        deep_file.parent.mkdir(parents=True, exist_ok=True)
        deep_file.write_text("x", encoding="utf-8")

        helper_copy = project_root / "packaging" / "build_path_helpers.ps1"
        override = """

function Get-ShortDistRootCandidate {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$PackagingDir,
        [Parameter(Mandatory = $true)][string]$ShortRootDirName
    )
    return (Join-Path $env:P492_SAFE_SHORT_ROOT $ShortRootDirName)
}
"""
        helper_copy.write_text(
            helper_copy.read_text(encoding="utf-8") + override, encoding="utf-8"
        )
        monkeypatch.setenv("P492_SAFE_SHORT_ROOT", str(safe_short_root))

        default_root = project_root / "packaging" / "dist"
        probe_prefix_length = len("StardustCanvas-win32-x64\\resources\\runtime-bundle")
        # 默认根探针长度（决定是否改短根）与短根探针长度（实际落点），两条都写死。
        expected_default_probe = len(str(default_root)) + 1 + probe_prefix_length + 1 + 150
        actual_root = safe_short_root / "stardust-dist"
        expected_short_probe = len(str(actual_root)) + 1 + probe_prefix_length + 1 + 150

        python_runtime_dir = require_python_runtime_dir()
        arguments = [
            "-ReleasesDir",
            str(base / "releases"),
            "-BackendDistDir",
            str(base / "backend-dist"),
            "-PythonRuntimeDir",
            str(python_runtime_dir),
            "-RuntimeBundleDir",
            str(bundle_dir),
            "-LocalWorkerDir",
            str(base / "local-worker"),
            "-SkipVpk",
            "-RuntimeBundleArchive",
            str(archive),
        ]
        result = _run_powershell(
            project_root / "packaging" / "build_desktop.ps1", arguments, base
        )
        output = _combined_output(result)
        assert result.returncode == 0, f"合成构建失败（exit {result.returncode}）：\n{output}"

        actual_root = safe_short_root / "stardust-dist"
        record = (actual_root / "build-desktop-record.txt").read_text(encoding="utf-8")
        assert "输出根决策: 自动改用短根" in record, (
            f"runtime-bundle 未被当作最深源（决策不是短根）：\n{record}"
        )
        assert f"最长预测 {expected_default_probe} 字符" in record, (
            f"默认根探针长度不是 runtime-bundle 决定的 {expected_default_probe}：\n{record}"
        )
        assert f"最长输出路径 {expected_short_probe} 字符" in record, (
            f"短根探针长度不是 {expected_short_probe}：\n{record}"
        )
        shutil.rmtree(safe_short_root, ignore_errors=True)

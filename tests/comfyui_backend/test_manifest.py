"""清单 schema ＋ win32-x64 目标选择（首启托管 MVP 第 1 件）。

判据：
- 清单字段与必需项：七项必需字段缺一即判「清单格式无效」；
  `schemaVersion` 非 3、`targets` 为空、缺 `bundle` 或 `sha256` 都按「清单格式无效」处理。
- `FILL` 占位拒绝：URL 或 sha256 含 `FILL` 即拒（仅 `allow_unpublished` 可读入）。
- 显卡判定：**所有 NVIDIA 统一走 CUDA13 单 target**（B1 定案：环境定死一套 cu130），
  要求驱动 >= (580,0)；AMD → DirectML；Intel → XPU（清单里是 candidate）；
  三者都无 → 拒绝。算力只用于「读不到就算未知 GPU」的守卫，不再分档。
- 示例清单落在 `packaging/comfyui-backend/backend-bundle.json`（安装包只带清单+脚本）。

本文件不跑 PowerShell、不跑 nvidia-smi：显卡探测的 `run_command` 是注入点；
区域地址、未发布与 candidate 分流在 `resolve_bundle` 的返回体与错误码上断言。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from comfyui_backend.manifest import (
    Bundle,
    GpuInfo,
    ManifestError,
    detect_gpu,
    load_manifest,
    parse_manifest,
    platform_key,
    resolve_bundle,
    select_target,
)


# ---------- 夹具 ----------

def _bundle_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "target": "win32-x64-nvidia-cuda12",
        "version": "0.1.11",
        "buildId": "20260926",
        "file": "comfyui-backend-win32-x64-nvidia-cuda12.tar.gz",
        "sha256": "a" * 64,
        "sizeBytes": 3_305_551_891,
        "installedBytes": 6_699_614_572,
        "urls": {
            "domestic": "https://cdn.example.test/domestic/backend.tar.gz",
            "overseas": "https://cdn.example.test/overseas/backend.tar.gz",
        },
        "launchArgs": ["--enable-manager"],
    }
    payload.update(overrides)
    return payload


def _manifest_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "comment": "测试清单",
        "schemaVersion": 3,
        "version": "0.1.12",
        "pluginVersion": "0.2.5",
        "frontendVersion": "1.53.3",
        "targets": {
            "win32-x64-nvidia-cuda12": {
                "status": "published",
                "runtime": "cuda12",
                "bundle": _bundle_payload(),
            },
            "win32-x64-nvidia-cuda13": {
                "status": "published",
                "runtime": "cuda13",
                "bundle": _bundle_payload(
                    target="win32-x64-nvidia-cuda13",
                    version="0.1.11",
                    launchArgs=["--enable-manager"],
                ),
            },
            "win32-x64-amd-directml": {
                "status": "published",
                "runtime": "directml",
                "bundle": _bundle_payload(
                    target="win32-x64-amd-directml",
                    version="0.1.7",
                    launchArgs=["--directml"],
                ),
            },
            "win32-x64-intel-xpu": {
                "status": "candidate",
                "runtime": "xpu",
                "candidateUrls": {
                    "domestic": "https://cdn.example.test/candidates/xpu.json",
                    "overseas": "https://cdn.example.test/candidates/xpu.json",
                },
            },
            "darwin-arm64": {
                "status": "published",
                "runtime": "metal",
                "bundle": _bundle_payload(
                    target="darwin-arm64",
                    version="0.1.12",
                    launchArgs=["--enable-manager"],
                ),
            },
        },
    }
    payload.update(overrides)
    return payload


# ---------- 平台键 ----------

@pytest.mark.parametrize(
    ("platform", "machine", "expected"),
    [
        ("win32", "AMD64", "win32-x64"),
        ("win32", "x86_64", "win32-x64"),
        ("win32", "ARM64", "win32-arm64"),
        ("darwin", "arm64", "darwin-arm64"),
        ("darwin", "x86_64", "darwin-x64"),
        ("linux", "x86_64", "linux-x64"),
        ("linux", "aarch64", "linux-arm64"),
    ],
)
def test_平台键按平台与架构拼(platform: str, machine: str, expected: str) -> None:
    assert platform_key(platform, machine) == expected


def test_不支持的平台直接拒绝() -> None:
    with pytest.raises(ManifestError) as excinfo:
        platform_key("freebsd", "x86_64")
    assert excinfo.value.code == "unsupported-platform"


# ---------- 目标选择（win32-x64 再分显卡） ----------

@pytest.mark.parametrize(
    ("gpu", "expected_target", "expected_runtime"),
    [
        # 4090（Ada，算力 8.9）驱动 610.47：B1 后与 Blackwell 同走 cuda13。
        (GpuInfo(frozenset({"nvidia"}), (8, 9), (610, 47)), "win32-x64-nvidia-cuda13", "cuda13"),
        # Blackwell（5090，算力 12.0）驱动 580.88：仍走 cuda13。
        (GpuInfo(frozenset({"nvidia"}), (12, 0), (580, 88)), "win32-x64-nvidia-cuda13", "cuda13"),
        (GpuInfo(frozenset({"amd"}), None, None), "win32-x64-amd-directml", "directml"),
        (GpuInfo(frozenset({"intel"}), None, None), "win32-x64-intel-xpu", "xpu"),
        # NVIDIA 优先于同机 AMD/Intel 核显（按 NVIDIA → AMD → Intel 顺序判定）；
        # 驱动换成满足门槛的 610.1，期望同样落到 cuda13。
        (GpuInfo(frozenset({"nvidia", "amd", "intel"}), (8, 6), (610, 1)), "win32-x64-nvidia-cuda13", "cuda13"),
    ],
)
def test_win32x64按显卡厂商选目标(
    gpu: GpuInfo, expected_target: str, expected_runtime: str
) -> None:
    decision = select_target("win32-x64", gpu)
    assert decision.target == expected_target
    assert decision.runtime == expected_runtime


def test_blackwell但驱动过旧拒绝安装() -> None:
    gpu = GpuInfo(frozenset({"nvidia"}), (12, 0), (579, 99))
    with pytest.raises(ManifestError) as excinfo:
        select_target("win32-x64", gpu)
    assert excinfo.value.code == "driver-required"


def test_所有NVIDIA统一门槛_低驱动拒绝安装() -> None:
    """非 Blackwell 卡（如 4090）驱动低于 R580 也必须拒绝：单套 cu130 没有 cuda12 退路。"""
    gpu = GpuInfo(frozenset({"nvidia"}), (8, 9), (550, 54))
    with pytest.raises(ManifestError) as excinfo:
        select_target("win32-x64", gpu)
    assert excinfo.value.code == "driver-required"
    assert "580" in excinfo.value.message


@pytest.mark.parametrize(
    ("gpu", "expected_target", "expected_runtime"),
    [
        # 守卫：非 NVIDIA 即使带着看似满足门槛的算力/驱动，也不得被误判成 cuda13。
        (GpuInfo(frozenset({"amd"}), (12, 0), (610, 0)), "win32-x64-amd-directml", "directml"),
        (GpuInfo(frozenset({"intel"}), (12, 0), (610, 0)), "win32-x64-intel-xpu", "xpu"),
    ],
)
def test_非NVIDIA不因算力或驱动被误判为cuda13(
    gpu: GpuInfo, expected_target: str, expected_runtime: str
) -> None:
    decision = select_target("win32-x64", gpu)
    assert decision.target == expected_target
    assert decision.runtime == expected_runtime


def test_有NVIDIA卡但读不到算力或驱动时要求装驱动() -> None:
    gpu = GpuInfo(frozenset({"nvidia"}), None, None)
    with pytest.raises(ManifestError) as excinfo:
        select_target("win32-x64", gpu)
    assert excinfo.value.code == "nvidia-driver-required"


def test_没有受支持的独立显卡时拒绝() -> None:
    with pytest.raises(ManifestError) as excinfo:
        select_target("win32-x64", GpuInfo(frozenset(), None, None))
    assert excinfo.value.code == "unsupported-gpu"


def test_非win32x64不探测显卡直接按平台键走() -> None:
    decision = select_target("darwin-arm64", GpuInfo(frozenset({"nvidia"}), (12, 0), (580, 0)))
    assert decision.target == "darwin-arm64"
    assert decision.runtime == "metal"


# ---------- 显卡探测解析（注入 run_command，不跑真命令） ----------

def test_探测解析NVIDIA算力与驱动() -> None:
    calls: list[list[str]] = []

    def run_command(argv: list[str]) -> str:
        calls.append(argv)
        if "Win32_VideoController" in argv[-1]:
            return "NVIDIA GeForce RTX 5090\nPCI\\VEN_10DE&DEV_2B85"
        if argv[0] == "nvidia-smi":
            return "12.0, 580.88\n"
        return ""

    gpu = detect_gpu(run_command, platform="win32")
    assert gpu.vendors == frozenset({"nvidia"})
    assert gpu.compute_capability == (12, 0)
    assert gpu.driver_version == (580, 88)
    assert [call[0] for call in calls] == ["powershell.exe", "nvidia-smi"]


def test_探测把AMD与Intel也认出来() -> None:
    def run_command(argv: list[str]) -> str:
        return "AMD Radeon RX 7900 XTX\nPCI\\VEN_1002\nIntel UHD Graphics\nVEN_8086"

    gpu = detect_gpu(run_command, platform="win32")
    assert gpu.vendors == frozenset({"amd", "intel"})
    assert gpu.compute_capability is None


def test_探测失败不抛错只回空集() -> None:
    def run_command(argv: list[str]) -> str:
        raise OSError("命令不存在")

    gpu = detect_gpu(run_command, platform="win32")
    assert gpu.vendors == frozenset()
    assert gpu.compute_capability is None


def test_非win32不跑探测命令() -> None:
    calls: list[list[str]] = []

    def run_command(argv: list[str]) -> str:
        calls.append(argv)
        return "NVIDIA"

    gpu = detect_gpu(run_command, platform="linux")
    assert gpu.vendors == frozenset()
    assert calls == []


# ---------- 清单 schema ----------

def test_清单解析出全部目标与bundle字段() -> None:
    manifest = parse_manifest(_manifest_payload(), allow_unpublished=False)
    assert manifest.schema_version == 3
    assert set(manifest.targets) == {
        "win32-x64-nvidia-cuda12",
        "win32-x64-nvidia-cuda13",
        "win32-x64-amd-directml",
        "win32-x64-intel-xpu",
        "darwin-arm64",
    }
    bundle = manifest.targets["win32-x64-nvidia-cuda12"].bundle
    assert isinstance(bundle, Bundle)
    assert bundle.target == "win32-x64-nvidia-cuda12"
    assert bundle.version == "0.1.11"
    assert bundle.build_id == "20260926"
    assert bundle.file == "comfyui-backend-win32-x64-nvidia-cuda12.tar.gz"
    assert bundle.sha256 == "a" * 64
    assert bundle.size_bytes == 3_305_551_891
    assert bundle.installed_bytes == 6_699_614_572
    assert bundle.launch_args == ("--enable-manager",)
    assert dict(bundle.urls) == {
        "domestic": "https://cdn.example.test/domestic/backend.tar.gz",
        "overseas": "https://cdn.example.test/overseas/backend.tar.gz",
    }


def test_candidate目标没有bundle但有候选清单地址() -> None:
    manifest = parse_manifest(_manifest_payload(), allow_unpublished=False)
    entry = manifest.targets["win32-x64-intel-xpu"]
    assert entry.status == "candidate"
    assert entry.bundle is None
    assert entry.candidate_urls["domestic"].endswith("xpu.json")


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda p: p.pop("schemaVersion"), "invalid-schema"),
        (lambda p: p.__setitem__("schemaVersion", 2), "invalid-schema"),
        (lambda p: p.__setitem__("targets", {}), "invalid-schema"),
        (lambda p: p["targets"]["win32-x64-nvidia-cuda12"].pop("bundle"), "invalid-schema"),
        (
            lambda p: p["targets"]["win32-x64-nvidia-cuda12"]["bundle"].pop("sha256"),
            "invalid-schema",
        ),
        (
            lambda p: p["targets"]["win32-x64-nvidia-cuda12"]["bundle"].__setitem__(
                "target", "darwin-arm64"
            ),
            "target-mismatch",
        ),
        (
            lambda p: p["targets"]["win32-x64-nvidia-cuda12"]["bundle"].__setitem__(
                "launchArgs", "--enable-manager"
            ),
            "invalid-schema",
        ),
        (
            lambda p: p["targets"]["win32-x64-nvidia-cuda12"].__setitem__(
                "status", "unknown"
            ),
            "invalid-schema",
        ),
    ],
)
def test_清单结构拒绝分支(mutate, expected_code: str) -> None:
    payload = _manifest_payload()
    mutate(payload)
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(payload, allow_unpublished=False)
    assert excinfo.value.code == expected_code


@pytest.mark.parametrize("field", ["sha256", "urls", "file", "buildId"])
def test_FILL占位一律拒绝(field: str) -> None:
    payload = _manifest_payload()
    bundle = payload["targets"]["win32-x64-nvidia-cuda12"]["bundle"]
    if field == "urls":
        bundle["urls"]["domestic"] = "https://cdn.example.test/FILL/backend.tar.gz"
    else:
        bundle[field] = "FILL"
    with pytest.raises(ManifestError) as excinfo:
        parse_manifest(payload, allow_unpublished=False)
    assert excinfo.value.code == "unpublished"


def test_允许未发布模式可读但解析时仍保留FILL值() -> None:
    payload = _manifest_payload()
    payload["targets"]["win32-x64-nvidia-cuda12"]["bundle"]["sha256"] = "FILL_SHA256"
    manifest = parse_manifest(payload, allow_unpublished=True)
    assert manifest.targets["win32-x64-nvidia-cuda12"].bundle.sha256 == "FILL_SHA256"


def test_wheelOverrides按清单解析出包名_文件名_校验值与地址() -> None:
    payload = _manifest_payload()
    payload["targets"]["win32-x64-nvidia-cuda12"]["bundle"]["wheelOverrides"] = [
        {
            "package": "torch",
            "file": "torch-2.14.0+cu130-cp312-cp312-win_amd64.whl",
            "sha256": "6a20371bf5af2af933a6149e5ec13f7ea7ad506276137dae9386f98d236c02ff",
            "sizeBytes": 1990604486,
            "urls": {
                "domestic": "https://download-r2.pytorch.org/whl/cu130/torch-2.14.0%2Bcu130-cp312-cp312-win_amd64.whl"
            },
        }
    ]

    manifest = parse_manifest(payload, allow_unpublished=False)
    bundle = manifest.targets["win32-x64-nvidia-cuda12"].bundle
    assert len(bundle.wheel_overrides) == 1
    override = bundle.wheel_overrides[0]
    assert override.package == "torch"
    assert override.file.endswith("win_amd64.whl")
    assert override.size_bytes == 1990604486
    assert override.urls["domestic"].startswith("https://download-r2.pytorch.org/")


def test_wheelOverrides拒绝路径型文件名() -> None:
    payload = _manifest_payload()
    payload["targets"]["win32-x64-nvidia-cuda12"]["bundle"]["wheelOverrides"] = [
        {
            "package": "torch",
            "file": "../escape.whl",
            "sha256": "a" * 64,
            "sizeBytes": 10,
            "urls": {"domestic": "https://cdn.example/escape.whl"},
        }
    ]
    with pytest.raises(ManifestError) as raised:
        parse_manifest(payload, allow_unpublished=False)
    assert raised.value.code == "invalid-schema"


def test_读JSON文件坏内容报错(tmp_path: Path) -> None:
    path = tmp_path / "backend-bundle.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ManifestError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "invalid-json"


# ---------- 取 bundle（区域 / 未发布 / candidate） ----------

def test_按区域取下载地址() -> None:
    manifest = parse_manifest(_manifest_payload(), allow_unpublished=False)
    resolved = resolve_bundle(manifest, "win32-x64-nvidia-cuda12", region="overseas")
    assert resolved.url == "https://cdn.example.test/overseas/backend.tar.gz"
    assert resolved.bundle.launch_args == ("--enable-manager",)


def test_清单没有该目标时报缺目标() -> None:
    manifest = parse_manifest(_manifest_payload(), allow_unpublished=False)
    with pytest.raises(ManifestError) as excinfo:
        resolve_bundle(manifest, "win32-x64-nvidia-cuda99", region="domestic")
    assert excinfo.value.code == "missing-target"


def test_candidate目标不可安装() -> None:
    manifest = parse_manifest(_manifest_payload(), allow_unpublished=False)
    with pytest.raises(ManifestError) as excinfo:
        resolve_bundle(manifest, "win32-x64-intel-xpu", region="domestic")
    assert excinfo.value.code == "candidate-not-published"


def test_区域没有地址时报区域不可用() -> None:
    payload = _manifest_payload()
    payload["targets"]["win32-x64-nvidia-cuda12"]["bundle"]["urls"] = {
        "domestic": "https://cdn.example.test/domestic/backend.tar.gz"
    }
    manifest = parse_manifest(payload, allow_unpublished=False)
    with pytest.raises(ManifestError) as excinfo:
        resolve_bundle(manifest, "win32-x64-nvidia-cuda12", region="overseas")
    assert excinfo.value.code == "region-unavailable"


def test_未发布清单取bundle时拒绝() -> None:
    payload = _manifest_payload()
    payload["targets"]["win32-x64-nvidia-cuda12"]["bundle"]["sha256"] = "FILL_SHA256"
    manifest = parse_manifest(payload, allow_unpublished=True)
    with pytest.raises(ManifestError) as excinfo:
        resolve_bundle(manifest, "win32-x64-nvidia-cuda12", region="domestic")
    assert excinfo.value.code == "unpublished"


# ---------- 随包示例清单 ----------

def _sample_manifest_path() -> Path:
    # tests/comfyui_backend/test_manifest.py → parents[2] = 仓库根
    return (
        Path(__file__).resolve().parents[2]
        / "packaging"
        / "comfyui-backend"
        / "backend-bundle.json"
    )


def test_随包示例清单结构合法且默认拒绝() -> None:
    sample = _sample_manifest_path()
    assert sample.is_file(), f"示例清单不存在：{sample}"
    with pytest.raises(ManifestError) as excinfo:
        load_manifest(sample)
    assert excinfo.value.code == "unpublished"

    manifest = load_manifest(sample, allow_unpublished=True)
    assert manifest.schema_version == 3
    assert manifest.targets["win32-x64-nvidia-cuda12"].status == "published"
    assert manifest.targets["win32-x64-nvidia-cuda13"].status == "published"
    assert manifest.targets["win32-x64-amd-directml"].status == "published"
    assert manifest.targets["win32-x64-intel-xpu"].status == "candidate"
    assert manifest.targets["darwin-arm64"].status == "published"
    # 下载体积与装完体积的期望值（字节）
    cuda12 = manifest.targets["win32-x64-nvidia-cuda12"].bundle
    assert (cuda12.size_bytes, cuda12.installed_bytes) == (3_305_551_891, 6_699_614_572)
    cuda13 = manifest.targets["win32-x64-nvidia-cuda13"].bundle
    assert (cuda13.size_bytes, cuda13.installed_bytes) == (2_692_010_146, 5_476_274_602)
    directml = manifest.targets["win32-x64-amd-directml"].bundle
    assert (directml.size_bytes, directml.installed_bytes) == (831_195_199, 1_743_603_890)
    assert directml.launch_args == ("--directml",)

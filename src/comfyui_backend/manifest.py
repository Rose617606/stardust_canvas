"""托管 ComfyUI 后端的清单 schema 与目标选择（首启托管 MVP 第 1 件）。

## 这一件回答什么

「这份 `backend-bundle.json` 能不能用、这台机器该装哪个 target、包从哪下。」
只做**读与判**：不下载、不解压、不起进程。

## 期望的清单布局

- 文档级字段：`schemaVersion`、`version`、`targets`；每个 target 的 bundle 字段见
  `constants.REQUIRED_BUNDLE_FIELDS`（`target` / `version` / `buildId` / `file` /
  `sha256` / `sizeBytes` / `urls`），另有可选的 `installedBytes` / `launchArgs` /
  `wheelOverrides`。
- `FILL` 占位拒绝：`file` / `sha256` / `buildId` / `urls.*` 含 `FILL` ⇒「bundle 尚未发布」。
- 目标选择：平台键决定 target 键；Windows x64 再按厂商探测（nvidia-smi 读算力/驱动）；
  NVIDIA 走 cu130 单包、要求驱动 >= 580；AMD → DirectML、Intel → XPU；都没有则拒绝。

## 安全边界

- 脚本**不信任**清单内容：类型、必需项、target 一致性、`FILL`、sha256 形状全部校验。
- 「候选目标」（`status == "candidate"`）**不可安装**：候选 target 只有
  `candidateUrls`、没有 `bundle` ⇒ 这里直接判 `candidate-not-published`。
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from .constants import (
    AMD_VENDOR_MARKERS,
    FILL_MARKER,
    GPU_PROBE_TIMEOUT_SEC,
    INTEL_VENDOR_MARKERS,
    MANIFEST_SCHEMA_VERSION,
    MIN_CUDA13_DRIVER_VERSION,
    NVIDIA_SMI_GPU_QUERY_COMMAND,
    NVIDIA_VENDOR_MARKERS,
    NON_GPU_RUNTIME,
    POWERSHELL_VIDEO_CONTROLLER_COMMAND,
    REQUIRED_BUNDLE_FIELDS,
)

_PUBLISHED_STATUS: Final = "published"
_CANDIDATE_STATUS: Final = "candidate"
_TARGET_WIN32_X64: Final = "win32-x64"
# 运行时环境定死一套（B1，会签 A）：所有 NVIDIA 都走 cu130 单 target，
# 不再按 Blackwell 算力分档。驱动门槛见 MIN_CUDA13_DRIVER_VERSION。
_TARGET_WIN32_X64_NVIDIA_CUDA13: Final = "win32-x64-nvidia-cuda13"
_RUNTIME_CUDA13: Final = "cuda13"
_SHA256_PATTERN: Final = re.compile(r"^[0-9a-fA-F]{64}$")


class ManifestError(Exception):
    """清单/目标选择失败；`code` 是稳定判据，人话在 `message`。"""

    def __init__(self, code: str, message: str = "") -> None:
        self.code = code
        self.message = message or code
        super().__init__(self.message)


@dataclass(frozen=True)
class WheelOverride:
    """随 bundle 一起安装的版本化轮子覆盖件（不重打整包）。"""

    package: str
    file: str
    sha256: str
    size_bytes: int
    urls: Mapping[str, str]


@dataclass(frozen=True)
class Bundle:
    """清单里一个已发布 target 的 bundle 元数据。"""

    target: str
    version: str
    build_id: str
    file: str
    sha256: str
    size_bytes: int
    installed_bytes: int
    urls: Mapping[str, str]
    launch_args: tuple[str, ...] = ()
    runtime: str = ""
    wheel_overrides: tuple[WheelOverride, ...] = ()


@dataclass(frozen=True)
class TargetEntry:
    target: str
    status: str
    runtime: str
    bundle: Bundle | None
    candidate_urls: Mapping[str, str]


@dataclass(frozen=True)
class Manifest:
    schema_version: int
    version: str
    targets: Mapping[str, TargetEntry]


@dataclass(frozen=True)
class ResolvedBundle:
    bundle: Bundle
    url: str


@dataclass(frozen=True)
class GpuInfo:
    """显卡探测结果。`vendors` 是小写标记集合（nvidia/amd/intel）。"""

    vendors: frozenset[str] = frozenset()
    compute_capability: tuple[int, int] | None = None
    driver_version: tuple[int, int] | None = None


@dataclass(frozen=True)
class TargetDecision:
    target: str
    runtime: str
    vendor: str


# ---------- 清单解析 ----------

def _fail(code: str, message: str) -> None:
    raise ManifestError(code, message)


def _require_mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        _fail("invalid-schema", f"{what} 不是对象")
    return value


def _require_non_empty_string(value: Any, what: str) -> str:
    if not isinstance(value, str) or value.strip() == "":
        _fail("invalid-schema", f"{what} 必须是非空字符串")
    return value


def _require_positive_int(value: Any, what: str) -> int:
    # bool 是 int 的子类：`True` 不能当字节数。
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _fail("invalid-schema", f"{what} 必须是正整数")
    return value


def _is_fill(value: str) -> bool:
    return FILL_MARKER in value


def _bundle_fill_fields(raw: Mapping[str, Any]) -> list[str]:
    """返回含 `FILL` 占位的字段名（空表＝已回填）。"""
    filled: list[str] = []
    for field in ("file", "sha256", "buildId"):
        value = raw.get(field)
        if isinstance(value, str) and _is_fill(value):
            filled.append(field)
    urls = raw.get("urls")
    if isinstance(urls, dict):
        for region, url in urls.items():
            if isinstance(url, str) and _is_fill(url):
                filled.append(f"urls.{region}")
    return filled


def _parse_wheel_overrides(raw: Any, *, allow_unpublished: bool) -> tuple[WheelOverride, ...]:
    """读可选 `wheelOverrides`；裸文件名与校验字段一个不省，防越界/坏包。"""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _fail("invalid-schema", "bundle.wheelOverrides 必须是数组")
    overrides: list[WheelOverride] = []
    seen: set[str] = set()
    for index, value in enumerate(raw):
        item = _require_mapping(value, f"bundle.wheelOverrides[{index}]")
        package = _require_non_empty_string(
            item.get("package"), f"bundle.wheelOverrides[{index}].package"
        )
        file_name = _require_non_empty_string(
            item.get("file"), f"bundle.wheelOverrides[{index}].file"
        )
        if (
            file_name in (".", "..")
            or "/" in file_name
            or "\\" in file_name
            or Path(file_name).name != file_name
            or not file_name.endswith(".whl")
            or file_name in seen
        ):
            _fail(
                "invalid-schema",
                f"bundle.wheelOverrides[{index}].file 必须是唯一的裸 wheel 文件名",
            )
        seen.add(file_name)
        sha256 = _require_non_empty_string(
            item.get("sha256"), f"bundle.wheelOverrides[{index}].sha256"
        )
        if not allow_unpublished and not _SHA256_PATTERN.match(sha256):
            _fail(
                "invalid-schema",
                f"bundle.wheelOverrides[{index}].sha256 必须是 64 位十六进制",
            )
        size_bytes = _require_positive_int(
            item.get("sizeBytes"), f"bundle.wheelOverrides[{index}].sizeBytes"
        )
        urls_raw = _require_mapping(
            item.get("urls"), f"bundle.wheelOverrides[{index}].urls"
        )
        if not urls_raw:
            _fail("invalid-schema", f"bundle.wheelOverrides[{index}].urls 不能为空")
        urls: dict[str, str] = {}
        for region, url in urls_raw.items():
            region_name = _require_non_empty_string(
                region, f"bundle.wheelOverrides[{index}].urls 的区域名"
            )
            urls[region_name] = _require_non_empty_string(
                url, f"bundle.wheelOverrides[{index}].urls.{region_name}"
            )
        overrides.append(
            WheelOverride(
                package=package,
                file=file_name,
                sha256=sha256,
                size_bytes=size_bytes,
                urls=MappingProxyType(urls),
            )
        )
    return tuple(overrides)


def _parse_bundle(
    raw: Mapping[str, Any], *, expected_target: str, allow_unpublished: bool
) -> Bundle:
    for field in REQUIRED_BUNDLE_FIELDS:
        if field not in raw:
            _fail("invalid-schema", f"bundle 缺必需字段 {field}")

    target = _require_non_empty_string(raw["target"], "bundle.target")
    if target != expected_target:
        _fail(
            "target-mismatch",
            f"bundle.target={target} 与清单键 {expected_target} 不一致",
        )

    version = _require_non_empty_string(raw["version"], "bundle.version")
    build_id = _require_non_empty_string(raw["buildId"], "bundle.buildId")
    file_name = _require_non_empty_string(raw["file"], "bundle.file")
    sha256 = _require_non_empty_string(raw["sha256"], "bundle.sha256")
    size_bytes = _require_positive_int(raw["sizeBytes"], "bundle.sizeBytes")

    installed_raw = raw.get("installedBytes", 0)
    if isinstance(installed_raw, bool) or not isinstance(installed_raw, int) or installed_raw < 0:
        _fail("invalid-schema", "bundle.installedBytes 必须是非负整数")
    installed_bytes = installed_raw

    urls_raw = _require_mapping(raw["urls"], "bundle.urls")
    if not urls_raw:
        _fail("invalid-schema", "bundle.urls 不能为空")
    urls: dict[str, str] = {}
    for region, url in urls_raw.items():
        region_name = _require_non_empty_string(region, "bundle.urls 的区域名")
        urls[region_name] = _require_non_empty_string(url, f"bundle.urls.{region_name}")

    launch_raw = raw.get("launchArgs", [])
    if not isinstance(launch_raw, list) or not all(
        isinstance(arg, str) for arg in launch_raw
    ):
        _fail("invalid-schema", "bundle.launchArgs 必须是字符串数组")
    launch_args = tuple(launch_raw)

    if not allow_unpublished:
        filled = _bundle_fill_fields(raw)
        if filled:
            _fail(
                "unpublished",
                "backend-bundle.json 未回填 CDN 地址/sha256（bundle 尚未发布）："
                + "、".join(filled),
            )
        if not _SHA256_PATTERN.match(sha256):
            _fail("invalid-schema", "bundle.sha256 必须是 64 位十六进制")

    return Bundle(
        target=target,
        version=version,
        build_id=build_id,
        file=file_name,
        sha256=sha256,
        size_bytes=size_bytes,
        installed_bytes=installed_bytes,
        urls=MappingProxyType(urls),
        launch_args=launch_args,
        wheel_overrides=_parse_wheel_overrides(
            raw.get("wheelOverrides"), allow_unpublished=allow_unpublished
        ),
    )


def _parse_entry(
    target_key: str, raw: Any, *, allow_unpublished: bool
) -> TargetEntry:
    entry = _require_mapping(raw, f"targets.{target_key}")
    status = _require_non_empty_string(entry.get("status"), f"targets.{target_key}.status")
    runtime = _require_non_empty_string(entry.get("runtime"), f"targets.{target_key}.runtime")
    if status not in (_PUBLISHED_STATUS, _CANDIDATE_STATUS):
        _fail("invalid-schema", f"targets.{target_key}.status 未知：{status}")

    candidate_urls: Mapping[str, str] = MappingProxyType({})
    if status == _PUBLISHED_STATUS:
        if "bundle" not in entry:
            _fail("invalid-schema", f"已发布 target {target_key} 缺 bundle")
        bundle = _parse_bundle(
            _require_mapping(entry["bundle"], f"targets.{target_key}.bundle"),
            expected_target=target_key,
            allow_unpublished=allow_unpublished,
        )
    else:
        if "bundle" in entry:
            _fail("invalid-schema", f"候选 target {target_key} 不应带 bundle")
        bundle = None
        raw_candidate_urls = entry.get("candidateUrls", {})
        candidate_map = _require_mapping(
            raw_candidate_urls, f"targets.{target_key}.candidateUrls"
        )
        parsed_candidate: dict[str, str] = {}
        for region, url in candidate_map.items():
            parsed_candidate[
                _require_non_empty_string(region, "candidateUrls 的区域名")
            ] = _require_non_empty_string(url, f"candidateUrls.{region}")
        candidate_urls = MappingProxyType(parsed_candidate)

    return TargetEntry(
        target=target_key,
        status=status,
        runtime=runtime,
        bundle=bundle,
        candidate_urls=candidate_urls,
    )


def parse_manifest(raw: Any, *, allow_unpublished: bool = False) -> Manifest:
    """校验清单并归一成 `Manifest`。

    `allow_unpublished=True` 只给工具/测试用：保留 `FILL` 占位以便检查结构；
    安装路径默认 False，占位清单一律拒绝（fail closed）。
    """
    payload = _require_mapping(raw, "清单根")

    schema_version = payload.get("schemaVersion")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        _fail("invalid-schema", "schemaVersion 必须是整数")
    elif schema_version != MANIFEST_SCHEMA_VERSION:
        _fail(
            "invalid-schema",
            f"不支持的清单 schemaVersion={schema_version}（期望 {MANIFEST_SCHEMA_VERSION}）",
        )

    raw_version = payload.get("version")
    version = (
        "" if raw_version is None else _require_non_empty_string(raw_version, "version")
    )

    raw_targets = _require_mapping(payload.get("targets"), "targets")
    if len(raw_targets) == 0:
        _fail("invalid-schema", "targets 不能为空")

    entries: dict[str, TargetEntry] = {}
    for raw_key, raw_entry in raw_targets.items():
        key = _require_non_empty_string(raw_key, "targets 的键")
        entries[key] = _parse_entry(key, raw_entry, allow_unpublished=allow_unpublished)

    return Manifest(
        schema_version=schema_version,
        version=version,
        targets=MappingProxyType(entries),
    )


def load_manifest(path: str | Path, *, allow_unpublished: bool = False) -> Manifest:
    manifest_path = Path(path)
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ManifestError("read-failed", f"读不到清单 {manifest_path}：{exc}") from exc
    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise ManifestError("invalid-json", f"清单不是合法 JSON：{exc}") from exc
    return parse_manifest(payload, allow_unpublished=allow_unpublished)


def resolve_bundle(
    manifest: Manifest, target: str, *, region: str = "domestic"
) -> ResolvedBundle:
    """取某个 target 的下载包与区域 URL；所有拒绝分支在这里收口。"""
    entry = manifest.targets.get(target)
    if entry is None:
        _fail("missing-target", f"当前清单没有 target：{target}")
    if entry.status != _PUBLISHED_STATUS or entry.bundle is None:
        _fail(
            "candidate-not-published",
            f"target {target} 是候选目标（未发布），不能安装",
        )
    bundle = entry.bundle

    # 即使调用方用 allow_unpublished 读进来了，安装路径也必须再拦一次。
    filled = []
    if _is_fill(bundle.sha256):
        filled.append("sha256")
    if _is_fill(bundle.file):
        filled.append("file")
    if _is_fill(bundle.build_id):
        filled.append("buildId")
    filled.extend(
        f"urls.{name}" for name, url in bundle.urls.items() if _is_fill(url)
    )
    if filled:
        _fail(
            "unpublished",
            "backend-bundle.json 未回填 CDN 地址/sha256（bundle 尚未发布）："
            + "、".join(filled),
        )

    url = bundle.urls.get(region)
    if not isinstance(url, str) or url.strip() == "":
        _fail("region-unavailable", f"当前清单未提供 {region} 区域的后端下载地址")
    return ResolvedBundle(bundle=bundle, url=url)


# ---------- 平台键与目标选择 ----------

def platform_key(platform: str, machine: str) -> str:
    """平台 + 架构 → 清单 target 键。"""
    machine_name = machine.strip().lower()
    if machine_name in ("amd64", "x86_64", "x64"):
        architecture = "x64"
    elif machine_name in ("arm64", "aarch64"):
        architecture = "arm64"
    else:
        architecture = ""

    if platform == "darwin":
        targets = {"arm64": "darwin-arm64", "x64": "darwin-x64"}
    elif platform == "win32":
        targets = {"x64": _TARGET_WIN32_X64, "arm64": "win32-arm64"}
    elif platform == "linux":
        targets = {"x64": "linux-x64", "arm64": "linux-arm64"}
    else:
        targets = {}
    target = targets.get(architecture)
    if target is not None:
        return target

    _fail(
        "unsupported-platform",
        f"不支持的平台/架构：{platform}/{machine}",
    )
    raise AssertionError("unreachable")  # pragma: no cover - _fail 已抛


def _version_at_least(actual: tuple[int, int], minimum: tuple[int, int]) -> bool:
    return actual >= minimum


def select_target(target_key: str, gpu: GpuInfo) -> TargetDecision:
    """平台键 → (target, runtime)。只有 win32-x64 继续分显卡。"""
    if target_key != _TARGET_WIN32_X64:
        runtime = NON_GPU_RUNTIME.get(target_key)
        if runtime is None:
            _fail("unsupported-platform", f"清单没有平台键 {target_key} 的运行时")
        return TargetDecision(target=target_key, runtime=runtime, vendor="platform")

    if "nvidia" in gpu.vendors:
        # nvidia-smi 读不到算力/驱动时按「需要装驱动」拒绝，不把它猜成 cuda13 包。
        if gpu.compute_capability is None or gpu.driver_version is None:
            _fail(
                "nvidia-driver-required",
                "检测到 NVIDIA 显卡，但读不到算力/驱动版本；请先安装或更新 NVIDIA 驱动",
            )
        # 所有 NVIDIA 统一 cu130（Ada 与 Blackwell 共用一包），驱动门槛是唯一分界。
        if not _version_at_least(gpu.driver_version, MIN_CUDA13_DRIVER_VERSION):
            major = gpu.driver_version[0]
            minor = gpu.driver_version[1]
            _fail(
                "driver-required",
                "NVIDIA 运行时需要驱动 >= 580.0（CUDA 13）；"
                f"当前驱动 {major}.{minor}，请先升级驱动",
            )
        return TargetDecision(
            target=_TARGET_WIN32_X64_NVIDIA_CUDA13,
            runtime=_RUNTIME_CUDA13,
            vendor="nvidia",
        )

    vendor_targets = (
        ("amd", "win32-x64-amd-directml", "directml"),
        ("intel", "win32-x64-intel-xpu", "xpu"),
    )
    for vendor, vendor_target, vendor_runtime in vendor_targets:
        if vendor in gpu.vendors:
            return TargetDecision(
                target=vendor_target, runtime=vendor_runtime, vendor=vendor
            )

    _fail("unsupported-gpu", "未检测到受支持的独立显卡（NVIDIA / AMD / Intel）")
    raise AssertionError("unreachable")  # pragma: no cover - _fail 已抛


# ---------- 显卡探测（命令注入，测试不跑真命令） ----------

def _parse_two_part_version(text: str) -> tuple[int, int] | None:
    numbers = re.findall(r"\d+", text)
    if not numbers:
        return None
    major = int(numbers[0])
    minor = int(numbers[1]) if len(numbers) > 1 else 0
    return (major, minor)


def _safe_run(run_command: Callable[[Sequence[str]], str], argv: Sequence[str]) -> str:
    try:
        output = run_command(list(argv))
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    return output if isinstance(output, str) else ""


def _default_run_command(argv: Sequence[str]) -> str:
    completed = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        timeout=GPU_PROBE_TIMEOUT_SEC,
        check=False,
    )
    return completed.stdout if completed.returncode == 0 else ""


def _contains_any(haystack: str, markers: Sequence[str]) -> bool:
    return any(marker in haystack for marker in markers)


def detect_gpu(
    run_command: Callable[[Sequence[str]], str] | None = None,
    *,
    platform: str,
) -> GpuInfo:
    """Windows 显卡探测；注入 `run_command` 让单测不碰真机。"""
    if platform != "win32":
        return GpuInfo()

    runner = run_command or _default_run_command
    video_text = _safe_run(runner, POWERSHELL_VIDEO_CONTROLLER_COMMAND).lower()
    vendor_markers = (
        ("nvidia", NVIDIA_VENDOR_MARKERS),
        ("amd", AMD_VENDOR_MARKERS),
        ("intel", INTEL_VENDOR_MARKERS),
    )
    vendors = {
        vendor
        for vendor, markers in vendor_markers
        if _contains_any(video_text, markers)
    }

    compute_capability: tuple[int, int] | None = None
    driver_version: tuple[int, int] | None = None
    if "nvidia" in vendors:
        smi_lines = _safe_run(runner, NVIDIA_SMI_GPU_QUERY_COMMAND).strip().splitlines()
        parts = [part.strip() for part in smi_lines[0].split(",")] if smi_lines else []
        if len(parts) >= 2:
            compute_capability = _parse_two_part_version(parts[0])
            driver_version = _parse_two_part_version(parts[1])

    return GpuInfo(
        vendors=frozenset(vendors),
        compute_capability=compute_capability,
        driver_version=driver_version,
    )

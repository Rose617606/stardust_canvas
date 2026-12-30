"""随包 ComfyUI 运行时 tar 的发布前闸（B1：环境定死一套 cu130 单 target）。

## 七条闸（B1 六条环境闸 ＋ launchArgs 闸）

① wheels 目录任何 `+cu126` / `cu126` 残留 ⇒ 红；
② torch / torchvision / torchaudio 各恰一份且都是 `+cu130`；
③ `bundle.json` 的 torch / comfyKitchenVersion 与 wheel 实读一致，
   且 `environment.lock.json` 的 comfyuiVersion / comfyKitchenVersion / torchVersion
   与 `bundle.json` 同值；
④ manifest 的 target / file / urls / buildId 四名与 tar 及 `bundle.json` 一致；
⑤ `environment.lock.json` 列出的**全部** wheels 逐项 sha256 / sizeBytes 与文件一致，
   tar 里也不许有锁外 wheel；
⑥ manifest 仍带 `wheelOverrides` ⇒ 红（单套环境不再做在线覆盖）；
⑦ manifest 每个带 bundle 的 target 的 `launchArgs` 非空且同时含
   `--disable-pinned-memory`、`--fp16-intermediates`（0.3.8 两 target 为空，
   24G 卡没吃到这两个开关）。

另有两条加固：tar 根必须存在 `comfyui-backend/environment.lock.json`；
给 `--build-record` 时，记录里的 lock sha256 必须与 tar 内文件一致。

## 用法

```
# 随包 tar：七闸全跑
python packaging/verify_runtime_bundle.py \
  --archive <comfyui-backend-...-win32-x64-nvidia-cuda13.tar.gz> \
  --manifest <backend-bundle.json> \
  --build-record <build-desktop-record.txt>

# CDN 清单（无 tar）：只跑 manifest 闸 ④⑥⑦，①②③⑤ 显式打 SKIP（不静默跳过）
python packaging/verify_runtime_bundle.py --manifest <backend-bundle.json>
```

退出码：0 = 全部通过；2 = 至少一条红（逐条点名，不早停）。

## 为什么独立于构建脚本

构建侧 `build_vendor_bundle.py` 只在**生成**时挡一次；本脚本对**已落盘的 tar**
再读一遍（sha/size 从文件流重算），防止「生成后又被换过一件」或「手改清单」。
两个文件共享 wheel 文件名解析（见 `parse_wheel_filename`），但闸的判据以本文件为准。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tarfile
import urllib.parse
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BUNDLE_ROOT_DIRNAME = "comfyui-backend"
BUNDLE_JSON_MEMBER = f"{BUNDLE_ROOT_DIRNAME}/bundle.json"
ENVIRONMENT_LOCK_MEMBER = f"{BUNDLE_ROOT_DIRNAME}/environment.lock.json"
WHEELS_MEMBER_PREFIX = f"{BUNDLE_ROOT_DIRNAME}/wheels/"

LOCK_SCHEMA_VERSION = 1
# 与 build_vendor_bundle.py 写进 lock 的 generator 同值；换生成器要同步改这里。
LOCK_GENERATOR = "packaging/build_vendor_bundle.py"
CUDA13_VARIANT = "cu130"
FORBIDDEN_VARIANT_MARKER = "cu126"
CUDA_WHEEL_PACKAGES = ("torch", "torchvision", "torchaudio")
KITCHEN_WHEEL_PACKAGE = "comfy_kitchen"
# B2：加速件 wheel 必须带 Windows/cp312 tag；Linux ELF 件混包直接红。
ACCELERATION_WHEEL_PACKAGES = ("block_sparse_attn", "block-sparse-attn", "sageattention", "triton")
WINDOWS_WHEEL_PLATFORM_TAG = "win_amd64"
CP312_WHEEL_ABI_TAG = "cp312"

# 24G 显存档的固定启动参数（B1 补充，c1/d8 2026-11-14）：0.3.8 出厂清单
# 两 target 的 launchArgs 均为空，24G 卡没吃到这两个开关。
REQUIRED_LAUNCH_ARGS = ("--disable-pinned-memory", "--fp16-intermediates")

WHEEL_HASH_CHUNK_SIZE = 1024 * 1024
SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")
# build record 的行形如 `environment.lock.json ... sha256: <hex>`；文件名与 sha 必须同段。
BUILD_RECORD_LOCK_SHA_PATTERN = re.compile(
    r"environment\.lock\.json[^\r\n]*?([0-9a-fA-F]{64})"
)

REQUIRED_BUNDLE_JSON_FIELDS = (
    "target",
    "version",
    "buildId",
    "comfyuiVersion",
    "comfyKitchenVersion",
    "torch",
)
REQUIRED_LOCK_FIELDS = (
    "schemaVersion",
    "generator",
    "comfyuiVersion",
    "comfyKitchenVersion",
    "torchVersion",
    "wheels",
)
REQUIRED_LOCK_WHEEL_FIELDS = (
    "file",
    "package",
    "version",
    "variant",
    "sizeBytes",
    "sha256",
)


@dataclass(frozen=True)
class WheelFile:
    """从 wheel 文件名解析出的身份（PEP 427：dist-version[-build]-py-abi-plat.whl）。"""

    file: str
    package: str
    version: str
    variant: str

    @property
    def version_text(self) -> str:
        return f"{self.version}+{self.variant}" if self.variant else self.version


@dataclass(frozen=True)
class WheelEntry:
    wheel: WheelFile
    size_bytes: int
    sha256: str


@dataclass
class VerifyReport:
    archive: str
    lock_sha256: str | None = None
    checks: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    # 无 archive（CDN 清单）时 wheel/lock 类闸无法执行；必须显式列出，不许静默放过。
    skipped: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def parse_wheel_filename(file_name: str) -> WheelFile | None:
    """解析裸 wheel 文件名；不是合法 PEP 427 名（5/6 段）时返回 None。

    Why 只取首两段与末三段：可选构建标签位于中间；包名里的 `-` 在 wheel
    文件名中已按规范替换成 `_`，所以前两段切分是稳定的。
    """
    if not isinstance(file_name, str) or not file_name.endswith(".whl"):
        return None
    stem = file_name[: -len(".whl")]
    parts = stem.split("-")
    if len(parts) not in (5, 6):
        return None
    package, version = parts[0], parts[1]
    if not package or not version:
        return None
    base_version, has_local, variant = version.partition("+")
    if not base_version:
        return None
    return WheelFile(
        file=file_name,
        package=package,
        version=base_version,
        variant=variant if has_local else "",
    )


def canonical_package_name(name: str) -> str:
    """包名比较口径：文件名用 `_`、清单常用 `-`，统一成小写下划线。"""
    return name.strip().lower().replace("-", "_")


def check_forbidden_variant(file_names: Sequence[str]) -> list[str]:
    """闸 ①：任何 `cu126` 字样的 wheel 文件名都是残留（含解析失败的坏名）。"""
    return [
        f"① wheels 残留 cu126：{file_name}"
        for file_name in file_names
        if FORBIDDEN_VARIANT_MARKER in file_name.lower()
    ]


def check_required_cuda_wheels(wheels: Sequence[WheelFile]) -> list[str]:
    """闸 ②：torch / torchvision / torchaudio 各恰一份且 +cu130。"""
    problems: list[str] = []
    for package in CUDA_WHEEL_PACKAGES:
        matches = [
            wheel
            for wheel in wheels
            if canonical_package_name(wheel.package) == package
        ]
        if len(matches) != 1:
            listed = "、".join(wheel.file for wheel in matches) or "无"
            problems.append(
                f"② {package} 必须恰有一份，实际 {len(matches)} 份（{listed}）"
            )
            continue
        wheel = matches[0]
        if wheel.variant != CUDA13_VARIANT:
            problems.append(
                f"② {wheel.file} 不是 +{CUDA13_VARIANT}"
                f"（variant={wheel.variant or '空'}）"
            )
    return problems


def check_acceleration_wheels(
    wheels: Sequence[WheelFile], *, has_acceleration_requirements: bool = False
) -> list[str]:
    """闸 ⑧：加速件（BSA/Sage/Triton）只能是 win_amd64/cp312 wheel。

    若 tar 带 `wheels/acceleration-requirements.txt`，至少要有 1 件加速 wheel
    （“就位”的最低判据；三件全量由 Gate B 验收）。
    """
    problems: list[str] = []
    acceleration_wheels = [
        wheel
        for wheel in wheels
        if canonical_package_name(wheel.package)
        in {canonical_package_name(name) for name in ACCELERATION_WHEEL_PACKAGES}
    ]
    if has_acceleration_requirements and not acceleration_wheels:
        problems.append(
            "⑧ tar 带 acceleration-requirements.txt，但 wheels/ 没有任何加速件"
        )
    for wheel in acceleration_wheels:
        package = canonical_package_name(wheel.package)
        if package not in {canonical_package_name(name) for name in ACCELERATION_WHEEL_PACKAGES}:
            continue
        lowered = wheel.file.lower()
        if WINDOWS_WHEEL_PLATFORM_TAG not in lowered:
            problems.append(f"⑧ {wheel.file} 不是 win_amd64 加速件（拒 Linux/ELF 混包）")
        if CP312_WHEEL_ABI_TAG not in lowered and "abi3" not in lowered:
            problems.append(f"⑧ {wheel.file} 不是 cp312/abi3 加速件")
    return problems


def check_no_elf_members(member_names: Sequence[str]) -> list[str]:
    """闸 ⑧ 加固：tar 内出现 .so 说明混进了 Linux ELF 件。"""
    return [
        f"⑧ tar 内混入 ELF/.so 件：{name}"
        for name in member_names
        if name.lower().endswith(".so") or ".so." in name.lower()
    ]


def check_wheel_set(wheels: Sequence[WheelFile]) -> list[str]:
    """闸 ①＋② 的合并入口（构建脚本在压 tar 前用）。"""
    return check_forbidden_variant([wheel.file for wheel in wheels]) + (
        check_required_cuda_wheels(wheels)
    )


def find_wheel(wheels: Sequence[WheelFile], package: str) -> WheelFile | None:
    matches = [
        wheel
        for wheel in wheels
        if canonical_package_name(wheel.package) == canonical_package_name(package)
    ]
    return matches[0] if len(matches) == 1 else None


def _read_member(archive: tarfile.TarFile, member_name: str) -> bytes | None:
    try:
        member = archive.getmember(member_name)
    except KeyError:
        return None
    if not member.isfile():
        return None
    extracted = archive.extractfile(member)
    if extracted is None:
        return None
    return extracted.read()


def _collect_wheels(
    archive: tarfile.TarFile,
) -> tuple[dict[str, WheelEntry], list[WheelFile], list[str], list[str]]:
    """读 tar 内 wheels/ 直系文件，逐个流式重算 sha256/size。

    返回 (entry 表, 解析成功的 wheel, 全部 wheel 文件名, 问题)。
    文件名单独返回：解析失败的名字也要参与闸 ① 的 cu126 扫描。
    """
    entries: dict[str, WheelEntry] = {}
    parsed: list[WheelFile] = []
    raw_file_names: list[str] = []
    problems: list[str] = []
    for member in archive.getmembers():
        if not member.isfile():
            continue
        member_name = member.name
        if not (
            member_name.startswith(WHEELS_MEMBER_PREFIX)
            and member_name.endswith(".whl")
        ):
            continue
        bare_name = member_name[len(WHEELS_MEMBER_PREFIX) :]
        if "/" in bare_name or "\\" in bare_name:
            problems.append(f"② wheels 目录下不允许子目录：{member_name}")
            continue
        raw_file_names.append(bare_name)
        wheel = parse_wheel_filename(bare_name)
        if wheel is None:
            problems.append(f"② wheels 文件名不符合 PEP 427：{member_name}")
            continue
        if bare_name in entries:
            problems.append(f"② wheels 出现重名成员：{member_name}")
            continue
        extracted = archive.extractfile(member)
        if extracted is None:
            problems.append(f"② wheels 成员读不出内容：{member_name}")
            continue
        digest = hashlib.sha256()
        size_bytes = 0
        for chunk in iter(lambda: extracted.read(WHEEL_HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
            size_bytes += len(chunk)
        entries[bare_name] = WheelEntry(
            wheel=wheel, size_bytes=size_bytes, sha256=digest.hexdigest()
        )
        parsed.append(wheel)
    return entries, parsed, raw_file_names, problems


def _load_json_object(
    raw: bytes | None, what: str
) -> tuple[dict[str, Any] | None, list[str]]:
    if raw is None:
        return None, [f"{what} 不存在"]
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return None, [f"{what} 不是合法 UTF-8 JSON：{exc}"]
    if not isinstance(payload, dict):
        return None, [f"{what} 根节点必须是对象"]
    return payload, []


def _check_lock_document(lock: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    for field_name in REQUIRED_LOCK_FIELDS:
        if field_name not in lock:
            problems.append(f"⑤ lock 缺字段 {field_name}")
    if lock.get("schemaVersion") != LOCK_SCHEMA_VERSION:
        problems.append(
            f"⑤ lock.schemaVersion={lock.get('schemaVersion')!r}"
            f"（期望 {LOCK_SCHEMA_VERSION}）"
        )
    if lock.get("generator") != LOCK_GENERATOR:
        problems.append(
            f"⑤ lock.generator={lock.get('generator')!r}（期望 {LOCK_GENERATOR!r}）"
        )
    for field_name in ("comfyuiVersion", "comfyKitchenVersion", "torchVersion"):
        value = lock.get(field_name)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"⑤ lock.{field_name} 必须是非空字符串")
    if not isinstance(lock.get("wheels"), list):
        problems.append("⑤ lock.wheels 必须是数组")
    return problems


def _check_lock_against_wheels(
    lock: dict[str, Any], entries: dict[str, WheelEntry]
) -> list[str]:
    problems: list[str] = []
    raw_wheels = lock.get("wheels")
    if not isinstance(raw_wheels, list):
        return problems
    seen: set[str] = set()
    for index, raw in enumerate(raw_wheels):
        if not isinstance(raw, dict):
            problems.append(f"⑤ lock.wheels[{index}] 不是对象")
            continue
        for field_name in REQUIRED_LOCK_WHEEL_FIELDS:
            if field_name not in raw:
                problems.append(f"⑤ lock.wheels[{index}] 缺字段 {field_name}")
        file_name = raw.get("file")
        if not isinstance(file_name, str) or not file_name:
            problems.append(f"⑤ lock.wheels[{index}].file 必须是非空字符串")
            continue
        if file_name in seen:
            problems.append(f"⑤ lock.wheels 重复列出 {file_name}")
            continue
        seen.add(file_name)

        actual = entries.get(file_name)
        if actual is None:
            problems.append(f"⑤ lock 列出的 wheel 不在 tar 里：{file_name}")
            continue

        size_bytes = raw.get("sizeBytes")
        if isinstance(size_bytes, bool) or not isinstance(size_bytes, int):
            problems.append(f"⑤ lock 的 {file_name} sizeBytes 不是整数")
        elif size_bytes != actual.size_bytes:
            problems.append(
                f"⑤ lock 的 {file_name} sizeBytes={size_bytes}"
                f" 与文件 {actual.size_bytes} 不一致"
            )

        sha256 = raw.get("sha256")
        if not isinstance(sha256, str) or not SHA256_PATTERN.match(sha256):
            problems.append(f"⑤ lock 的 {file_name} sha256 不是 64 位十六进制")
        elif sha256.lower() != actual.sha256:
            problems.append(
                f"⑤ lock 的 {file_name} sha256={sha256.lower()}"
                f" 与文件 {actual.sha256} 不一致"
            )

        # 锁里的身份字段必须与文件名自述一致，防止「文件是 cu130、锁写 cu126」。
        if raw.get("package") != actual.wheel.package:
            problems.append(
                f"⑤ lock 的 {file_name} package={raw.get('package')!r}"
                f" 与文件名 {actual.wheel.package!r} 不一致"
            )
        if raw.get("version") != actual.wheel.version:
            problems.append(
                f"⑤ lock 的 {file_name} version={raw.get('version')!r}"
                f" 与文件名 {actual.wheel.version!r} 不一致"
            )
        if raw.get("variant") != actual.wheel.variant:
            problems.append(
                f"⑤ lock 的 {file_name} variant={raw.get('variant')!r}"
                f" 与文件名 {actual.wheel.variant!r} 不一致"
            )

    missing = sorted(set(entries) - seen)
    if missing:
        problems.append(
            "⑤ tar 里有 wheel 未写进 lock："
            + "、".join(missing[:5])
            + (f" 等 {len(missing)} 个" if len(missing) > 5 else "")
        )
    return problems


def _check_bundle_json(
    bundle_json: dict[str, Any],
    lock: dict[str, Any] | None,
    wheels: Sequence[WheelFile],
) -> list[str]:
    problems: list[str] = []
    for field_name in REQUIRED_BUNDLE_JSON_FIELDS:
        value = bundle_json.get(field_name)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"③ bundle.json.{field_name} 必须是非空字符串")

    torch_wheel = find_wheel(wheels, "torch")
    if torch_wheel is not None:
        if bundle_json.get("torch") != torch_wheel.version_text:
            problems.append(
                f"③ bundle.json torch={bundle_json.get('torch')!r}"
                f" 与 wheel 实读 {torch_wheel.version_text!r} 不一致"
            )
    kitchen_wheel = find_wheel(wheels, KITCHEN_WHEEL_PACKAGE)
    if kitchen_wheel is not None:
        if bundle_json.get("comfyKitchenVersion") != kitchen_wheel.version_text:
            problems.append(
                "③ bundle.json comfyKitchenVersion="
                f"{bundle_json.get('comfyKitchenVersion')!r}"
                f" 与 wheel 实读 {kitchen_wheel.version_text!r} 不一致"
            )

    if lock is not None:
        for lock_field, bundle_field in (
            ("torchVersion", "torch"),
            ("comfyKitchenVersion", "comfyKitchenVersion"),
            ("comfyuiVersion", "comfyuiVersion"),
        ):
            if lock.get(lock_field) != bundle_json.get(bundle_field):
                problems.append(
                    f"③ lock.{lock_field}={lock.get(lock_field)!r}"
                    f" 与 bundle.json.{bundle_field}="
                    f"{bundle_json.get(bundle_field)!r} 不一致"
                )
    return problems


def _url_basename(url: str) -> str:
    decoded_path = urllib.parse.unquote(urllib.parse.urlparse(url).path)
    return decoded_path.rsplit("/", 1)[-1]


def _check_target_bundle_identity(
    target_key: str, bundle: dict[str, Any]
) -> list[str]:
    """单个 target 的 schema 级一致性：键=target、file 非空、urls 指向 file、buildId 非空。"""
    problems: list[str] = []
    if bundle.get("target") != target_key:
        problems.append(
            f"④ manifest target 名不一致：键 {target_key}"
            f" vs bundle.target {bundle.get('target')!r}"
        )
    file_name = bundle.get("file")
    if not isinstance(file_name, str) or not file_name.strip():
        problems.append(
            f"④ manifest target {target_key} 的 bundle.file 必须是非空字符串"
        )
    else:
        urls = bundle.get("urls")
        if not isinstance(urls, dict) or not urls:
            problems.append(f"④ manifest target {target_key} 的 urls 为空或不是对象")
        else:
            for region, url in urls.items():
                if not isinstance(url, str) or not url.strip():
                    problems.append(f"④ manifest urls.{region} 不是非空字符串")
                    continue
                if _url_basename(url) != file_name:
                    problems.append(
                        f"④ manifest urls.{region} 未指向 {file_name!r}：{url}"
                    )
    build_id = bundle.get("buildId")
    if not isinstance(build_id, str) or not build_id.strip():
        problems.append(
            f"④ manifest target {target_key} 的 buildId 必须是非空字符串"
        )
    return problems


def _check_manifest_names(
    manifest: dict[str, Any],
    bundle_json: dict[str, Any],
    archive_name: str,
) -> list[str]:
    """闸 ④（有 tar）：target/file/urls/buildId 四名与 tar 及 bundle.json 一致。"""
    problems: list[str] = []
    targets = manifest.get("targets")
    if not isinstance(targets, dict) or not targets:
        return ["④ manifest targets 为空或不是对象"]

    for target_key, entry in targets.items():
        if not isinstance(entry, dict):
            problems.append(f"④ manifest target {target_key} 不是对象")
            continue
        bundle = entry.get("bundle")
        if not isinstance(bundle, dict):
            continue
        problems.extend(_check_target_bundle_identity(target_key, bundle))

    target_key = bundle_json.get("target")
    if not isinstance(target_key, str) or not target_key:
        problems.append("④ bundle.json.target 缺失，无法核 manifest")
        return problems
    entry = targets.get(target_key)
    if not isinstance(entry, dict):
        problems.append(f"④ manifest 缺少 tar 描述的 target：{target_key}")
        return problems
    if entry.get("status") != "published":
        problems.append(f"④ manifest 的 {target_key} 状态不是 published")
    bundle = entry.get("bundle")
    if not isinstance(bundle, dict):
        problems.append(f"④ manifest 的 {target_key} 缺 bundle")
        return problems

    if bundle.get("file") != archive_name:
        problems.append(
            f"④ manifest bundle.file={bundle.get('file')!r}"
            f" 与实际 tar 名 {archive_name!r} 不一致"
        )
    if bundle.get("buildId") != bundle_json.get("buildId"):
        problems.append(
            f"④ manifest buildId={bundle.get('buildId')!r}"
            f" 与 bundle.json.buildId={bundle_json.get('buildId')!r} 不一致"
        )
    return problems


def _check_manifest_names_offline(manifest: dict[str, Any]) -> list[str]:
    """闸 ④（无 tar/CDN 清单）：只核 manifest 内部一致性，buildId 只能核非空。"""
    problems: list[str] = []
    targets = manifest.get("targets")
    if not isinstance(targets, dict) or not targets:
        return ["④ manifest targets 为空或不是对象"]
    bundle_target_count = 0
    for target_key, entry in targets.items():
        if not isinstance(entry, dict):
            problems.append(f"④ manifest target {target_key} 不是对象")
            continue
        bundle = entry.get("bundle")
        if not isinstance(bundle, dict):
            continue
        bundle_target_count += 1
        problems.extend(_check_target_bundle_identity(target_key, bundle))
    if bundle_target_count == 0:
        problems.append("④ manifest 没有任何带 bundle 的 target")
    return problems


def _check_wheel_overrides(manifest: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    targets = manifest.get("targets")
    if not isinstance(targets, dict):
        return ["⑥ manifest targets 不是对象"]
    for target_key, entry in targets.items():
        if not isinstance(entry, dict):
            continue
        bundle = entry.get("bundle")
        if isinstance(bundle, dict) and "wheelOverrides" in bundle:
            problems.append(
                f"⑥ manifest target {target_key} 仍带 wheelOverrides"
                "（单套 cu130 环境禁止在线覆盖）"
            )
    return problems


def _check_launch_args(manifest: dict[str, Any]) -> list[str]:
    """闸 ⑦：每个带 bundle 的 target 的 launchArgs 非空且含 24G 两固定 flag。

    candidate target 没有 bundle（schema 只允许 candidateUrls），不在本闸范围；
    但 manifest 必须至少有一个带 bundle 的 target，否则本闸无法核对。
    """
    problems: list[str] = []
    targets = manifest.get("targets")
    if not isinstance(targets, dict) or not targets:
        return ["⑦ manifest targets 为空或不是对象"]
    bundle_target_count = 0
    for target_key, entry in targets.items():
        if not isinstance(entry, dict):
            problems.append(f"⑦ manifest target {target_key} 不是对象")
            continue
        bundle = entry.get("bundle")
        if not isinstance(bundle, dict):
            continue
        bundle_target_count += 1
        launch_args = bundle.get("launchArgs")
        if not isinstance(launch_args, list) or not all(
            isinstance(argument, str) for argument in launch_args
        ):
            problems.append(
                f"⑦ manifest target {target_key} 的 launchArgs 不是字符串数组"
            )
            continue
        if not launch_args:
            problems.append(
                f"⑦ manifest target {target_key} 的 launchArgs 为空"
                "（24G 档必须带固定 flags）"
            )
            continue
        missing = [
            flag for flag in REQUIRED_LAUNCH_ARGS if flag not in launch_args
        ]
        if missing:
            problems.append(
                f"⑦ manifest target {target_key} 的 launchArgs 缺 "
                + "、".join(missing)
            )
    if bundle_target_count == 0:
        problems.append("⑦ manifest 没有任何带 bundle 的 target，无法核对 launchArgs")
    return problems


def _check_build_record(record_path: Path, lock_sha256: str) -> list[str]:
    try:
        text = record_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [f"build record 读不到：{record_path}：{exc}"]
    match = BUILD_RECORD_LOCK_SHA_PATTERN.search(text)
    if match is None:
        return [f"build record 未记录 environment.lock.json sha256：{record_path}"]
    recorded = match.group(1).lower()
    if recorded != lock_sha256:
        return [
            "build record 的 environment.lock.json sha256="
            f"{recorded} 与 tar 内 {lock_sha256} 不一致"
        ]
    return []


def _run_gate(report: VerifyReport, label: str, problems: Sequence[str]) -> None:
    if problems:
        report.failures.extend(problems)
    else:
        report.checks.append(f"{label} 通过")


def verify_runtime_bundle(
    archive_path: str | Path | None,
    manifest_path: str | Path,
    build_record_path: str | Path | None = None,
) -> VerifyReport:
    """对 tar ＋ manifest 跑七闸；无 tar（CDN 清单）时只跑 manifest 闸 ④⑥⑦。

    无 archive 时 ①②③⑤ 与 lock/build-record 显式写进 `report.skipped`，
    不静默跳过。
    """
    archive_file = Path(archive_path) if archive_path is not None else None
    manifest_file = Path(manifest_path)
    report = VerifyReport(archive=str(archive_file) if archive_file is not None else "")

    try:
        manifest_payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    except OSError as exc:
        report.failures.append(f"manifest 读不到：{manifest_file}：{exc}")
        manifest_payload = None
    except ValueError as exc:
        report.failures.append(f"manifest 不是合法 JSON：{manifest_file}：{exc}")
        manifest_payload = None
    manifest = manifest_payload if isinstance(manifest_payload, dict) else None
    if manifest_payload is not None and manifest is None:
        report.failures.append("manifest 根节点必须是对象")

    if archive_file is None:
        if build_record_path is not None:
            report.failures.append(
                "--build-record 需要 --archive：无 tar 时没有 lock sha256 可比"
            )
        if manifest is not None:
            _run_gate(
                report,
                "④ manifest target/file/urls/buildId 内部一致"
                "（无 archive：buildId 只核非空）",
                _check_manifest_names_offline(manifest),
            )
            _run_gate(
                report,
                "⑥ manifest 无 wheelOverrides",
                _check_wheel_overrides(manifest),
            )
            _run_gate(
                report,
                "⑦ manifest launchArgs 非空且含 24G 两 flag",
                _check_launch_args(manifest),
            )
        else:
            report.failures.append("④ manifest 不可解析，target/file/urls 无法核对")
        report.skipped.extend(
            [
                "① wheels cu126 残留（无 archive，未验）",
                "② torch 三件唯一且 +cu130（无 archive，未验）",
                "③ bundle.json 与 wheel 实读一致（无 archive，未验）",
                "⑤ environment.lock.json 与 wheels 逐项一致（无 archive，未验）",
            ]
        )
        if build_record_path is None:
            report.skipped.append(
                "build record 的 environment.lock.json sha256（无 archive，未验）"
            )
        return report

    # 类型收窄：上面的无 archive 分支已经 return。
    assert archive_file is not None
    try:
        archive = tarfile.open(archive_file, "r:gz")
    except (OSError, tarfile.TarError) as exc:
        report.failures.append(f"archive 打不开：{archive_file}：{exc}")
        return report

    with archive:
        lock_raw = _read_member(archive, ENVIRONMENT_LOCK_MEMBER)
        bundle_raw = _read_member(archive, BUNDLE_JSON_MEMBER)
        entries, wheels, raw_wheel_names, wheel_problems = _collect_wheels(archive)
        archive_member_names = [member.name for member in archive.getmembers()]

    lock: dict[str, Any] | None = None
    if lock_raw is None:
        report.failures.append(
            f"lock 缺失：tar 根必须有 {ENVIRONMENT_LOCK_MEMBER}"
        )
    else:
        report.lock_sha256 = hashlib.sha256(lock_raw).hexdigest()
        lock, lock_problems = _load_json_object(lock_raw, "environment.lock.json")
        report.failures.extend(lock_problems)
        if lock is not None:
            report.failures.extend(_check_lock_document(lock))

    bundle_json: dict[str, Any] | None = None
    if bundle_raw is None:
        report.failures.append(f"bundle.json 缺失：tar 内必须有 {BUNDLE_JSON_MEMBER}")
    else:
        bundle_json, bundle_problems = _load_json_object(
            bundle_raw, "comfyui-backend/bundle.json"
        )
        report.failures.extend(bundle_problems)

    _run_gate(
        report,
        "① wheels 无 cu126 残留",
        check_forbidden_variant(raw_wheel_names),
    )
    _run_gate(
        report,
        "② torch 三件各恰一份且 +cu130",
        check_required_cuda_wheels(wheels) + wheel_problems,
    )
    if bundle_json is not None:
        _run_gate(
            report,
            "③ bundle.json 与 wheel 实读一致",
            _check_bundle_json(bundle_json, lock, wheels),
        )
    else:
        report.failures.append("③ bundle.json 缺失，无法核对 torch/kitchen")
    if manifest is not None and bundle_json is not None:
        _run_gate(
            report,
            "④ manifest target/file/urls/buildId 四名一致",
            _check_manifest_names(manifest, bundle_json, archive_file.name),
        )
    elif manifest is None:
        report.failures.append("④ manifest 不可解析，四项名实无法核对")
    if lock is not None:
        _run_gate(
            report,
            "⑤ environment.lock.json 与 wheels 逐项 sha/size 一致",
            _check_lock_against_wheels(lock, entries),
        )
    if manifest is not None:
        _run_gate(report, "⑥ manifest 无 wheelOverrides", _check_wheel_overrides(manifest))
        _run_gate(
            report,
            "⑦ manifest launchArgs 非空且含 24G 两 flag",
            _check_launch_args(manifest),
        )
        has_acceleration_requirements = any(
            member_name.endswith("/wheels/acceleration-requirements.txt")
            for member_name in archive_member_names
        )
        _run_gate(
            report,
            "⑧ 加速件 wheel 平台/ABI tag/就位 且 tar 无 ELF",
            check_acceleration_wheels(
                wheels,
                has_acceleration_requirements=has_acceleration_requirements,
            )
            + check_no_elf_members(archive_member_names),
        )

    if build_record_path is not None:
        if report.lock_sha256 is None:
            report.failures.append("build record 核对缺少 lock sha256（lock 缺失或坏）")
        else:
            _run_gate(
                report,
                "build record 的 environment.lock.json sha256 一致",
                _check_build_record(Path(build_record_path), report.lock_sha256),
            )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="随包 ComfyUI 运行时 tar 八闸校验（cu130 单 target）"
    )
    parser.add_argument(
        "--archive",
        default=None,
        help="随包 runtime tar.gz（CDN 清单可省略；省略时只跑 manifest 闸 ④⑥⑦）",
    )
    parser.add_argument("--manifest", required=True, help="backend-bundle.json")
    parser.add_argument(
        "--build-record", default=None, help="构建记录（含 environment.lock.json sha256）"
    )
    args = parser.parse_args(argv)

    report = verify_runtime_bundle(
        archive_path=Path(args.archive) if args.archive else None,
        manifest_path=Path(args.manifest),
        build_record_path=Path(args.build_record) if args.build_record else None,
    )
    for line in report.checks:
        print(f"OK   {line}")
    for line in report.skipped:
        print(f"SKIP {line}")
    for line in report.failures:
        print(f"FAIL {line}")
    if report.ok:
        if report.archive:
            print(
                "runtime bundle 八闸通过："
                f"{Path(report.archive).name}（lock sha256={report.lock_sha256}）"
            )
        else:
            print(
                "runtime bundle manifest 闸通过"
                "（无 archive：①②③⑤ 未验，见 SKIP 行）"
            )
        return 0
    print(f"runtime bundle 校验失败：{len(report.failures)} 条红")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

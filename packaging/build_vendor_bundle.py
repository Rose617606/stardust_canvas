"""组装随包 ComfyUI vendor bundle（B1：cu130 单 target，环境定死一套）。

tar 布局（与 `verify_runtime_bundle.py` 的判据同源）：

```
comfyui-backend/
  ComfyUI/                      ← --comfyui-dir 原样入包
  wheels/                       ← --wheels-dir 原样入包（只允许 *.whl）
  bundle.json                   ← 目标/版本/torch/kitchen/launchArgs（trailer）
  environment.lock.json         ← 全部 wheels 的 file/package/version/variant/size/sha
```

## 为什么这些参数必须显式给

`--target` / `--version` / `--build-id` / `--torch-version` / `--kitchen-version` /
`--file-name` **没有默认值**。P-217b 那版脚本把旧 target 与旧 torch 本地版本号
写死在常量里，结果新的覆盖件与旧本体叠成双份 wheel（P-439）——默认值就是那次
事故的载体。缺参时 argparse 直接退 2，不生成 tar。

## 24G 显存档启动参数

生成的 manifest 每个 target 的 `launchArgs` **固定**含
`--disable-pinned-memory` 与 `--fp16-intermediates`（0.3.8 出厂清单两 target 为空，
24G 卡没吃到这两个开关）。`--extra-launch-arg` 只能追加，固定两项缺一即报错。

## 与校验器的分工

本脚本在**生成前**用 `verify_runtime_bundle.check_wheel_set` 拦一遍（不白压 3.6GB），
生成后仍要跑 `python packaging/verify_runtime_bundle.py` 对落盘文件复算 sha/size。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import tarfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from verify_runtime_bundle import (
    BUNDLE_JSON_MEMBER,
    BUNDLE_ROOT_DIRNAME,
    ENVIRONMENT_LOCK_MEMBER,
    KITCHEN_WHEEL_PACKAGE,
    LOCK_GENERATOR,
    LOCK_SCHEMA_VERSION,
    REQUIRED_LAUNCH_ARGS,
    WheelFile,
    check_wheel_set,
    find_wheel,
    parse_wheel_filename,
)

COMPRESS_LEVEL = 1
PYTHON_TAG = "3.12"
BUNDLE_JSON_SCHEMA_VERSION = 1
WHEELS_ARCHIVE_NAME = f"{BUNDLE_ROOT_DIRNAME}/wheels"
COMFYUI_ARCHIVE_NAME = f"{BUNDLE_ROOT_DIRNAME}/ComfyUI"
FILE_HASH_CHUNK_SIZE = 1024 * 1024


class BuildError(Exception):
    """构建输入不合格；CLI 捕获后逐条打印并非零退出。"""


def ensure_required_launch_args(launch_args: Sequence[str]) -> None:
    """24G 显存档的两个固定开关缺一不可（0.3.8 两 target 空 launchArgs 的事故面）。

    Why 单独成函数：生成侧与校验侧各守一道；这里在写 manifest 之前再断言一次，
    防止以后有人改组合逻辑时把固定项漏掉。
    """
    missing = [flag for flag in REQUIRED_LAUNCH_ARGS if flag not in launch_args]
    if missing:
        raise BuildError("manifest launchArgs 缺固定 flag：" + "、".join(missing))


def compose_launch_args(extra: Sequence[str]) -> list[str]:
    """固定两 flag 打底，额外参数去重追加；组合后再过一遍必含断言。"""
    launch_args = list(REQUIRED_LAUNCH_ARGS)
    for argument in extra:
        if argument not in launch_args:
            launch_args.append(argument)
    ensure_required_launch_args(launch_args)
    return launch_args


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(FILE_HASH_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _collect_source_wheels(wheels_dir: Path) -> list[tuple[WheelFile, Path, int, str]]:
    """读 wheels 目录；任何非 `.whl` 或不能解析的文件名都拒（fail closed）。"""
    collected: list[tuple[WheelFile, Path, int, str]] = []
    for path in sorted(wheels_dir.iterdir(), key=lambda item: item.name):
        if not path.is_file():
            raise BuildError(f"wheels 目录下不允许非文件项：{path}")
        if path.suffix.lower() != ".whl":
            raise BuildError(f"wheels 目录下只允许 *.whl：{path.name}")
        wheel = parse_wheel_filename(path.name)
        if wheel is None:
            raise BuildError(f"wheel 文件名不符合 PEP 427：{path.name}")
        collected.append((wheel, path, path.stat().st_size, sha256_file(path)))
    if not collected:
        raise BuildError(f"wheels 目录为空：{wheels_dir}")
    return collected


def _build_lock_document(
    *,
    comfyui_version: str,
    kitchen_version: str,
    torch_version: str,
    wheels: Sequence[tuple[WheelFile, Path, int, str]],
) -> dict[str, Any]:
    return {
        "schemaVersion": LOCK_SCHEMA_VERSION,
        "generator": LOCK_GENERATOR,
        "comfyuiVersion": comfyui_version,
        "comfyKitchenVersion": kitchen_version,
        "torchVersion": torch_version,
        # 排序稳定：按 wheel 文件名升序，任何机器生成同一份字节。
        "wheels": [
            {
                "file": wheel.file,
                "package": wheel.package,
                "version": wheel.version,
                "variant": wheel.variant,
                "sizeBytes": size_bytes,
                "sha256": sha256,
            }
            for wheel, _path, size_bytes, sha256 in sorted(
                wheels, key=lambda item: item[0].file
            )
        ],
    }


def _runtime_for_target(target: str) -> str:
    # 清单 runtime 取 target 末段：win32-x64-nvidia-cuda13 → cuda13。
    if "-" not in target:
        raise BuildError(f"--target 不符合 <platform>-<arch>-<vendor>-<runtime>：{target}")
    return target.rsplit("-", 1)[-1]


def _validate_file_name(file_name: str) -> None:
    if (
        not file_name.endswith(".tar.gz")
        or Path(file_name).name != file_name
        or "/" in file_name
        or "\\" in file_name
    ):
        raise BuildError(f"--file-name 必须是裸 .tar.gz 文件名：{file_name!r}")


def _json_bytes(payload: dict[str, Any]) -> bytes:
    return (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _add_bytes(archive: tarfile.TarFile, member_name: str, payload: bytes) -> None:
    info = tarfile.TarInfo(member_name)
    info.size = len(payload)
    info.mtime = int(time.time())
    archive.addfile(info, io.BytesIO(payload))


def build_vendor_bundle(args: argparse.Namespace) -> dict[str, Any]:
    """执行组装并返回读数；输入不合格抛 BuildError。"""
    comfyui_dir = Path(args.comfyui_dir)
    wheels_dir = Path(args.wheels_dir)
    out_dir = Path(args.out_dir)
    acceleration_requirements = (
        Path(args.acceleration_requirements)
        if getattr(args, "acceleration_requirements", None)
        else None
    )
    if acceleration_requirements is not None and not acceleration_requirements.is_file():
        raise BuildError(
            f"--acceleration-requirements 不是文件：{acceleration_requirements}"
        )
    if not comfyui_dir.is_dir():
        raise BuildError(f"--comfyui-dir 不是目录：{comfyui_dir}")
    if not wheels_dir.is_dir():
        raise BuildError(f"--wheels-dir 不是目录：{wheels_dir}")
    _validate_file_name(args.file_name)

    wheels = _collect_source_wheels(wheels_dir)
    wheel_problems = check_wheel_set([wheel for wheel, *_ in wheels])
    if wheel_problems:
        raise BuildError("wheels 不满足 cu130 单套要求：\n" + "\n".join(wheel_problems))

    torch_wheel = find_wheel([wheel for wheel, *_ in wheels], "torch")
    kitchen_wheel = find_wheel(
        [wheel for wheel, *_ in wheels], KITCHEN_WHEEL_PACKAGE
    )
    # check_wheel_set 已保证 torch 恰一份，这里保留断言式防御（类型收窄）。
    if torch_wheel is None or kitchen_wheel is None:
        raise BuildError("wheels 里缺 torch 或 comfy_kitchen（应由 check_wheel_set 拦住）")
    if torch_wheel.version_text != args.torch_version:
        raise BuildError(
            f"--torch-version={args.torch_version!r}"
            f" 与 wheel 实读 {torch_wheel.version_text!r} 不一致（{torch_wheel.file}）"
        )
    if kitchen_wheel.version_text != args.kitchen_version:
        raise BuildError(
            f"--kitchen-version={args.kitchen_version!r}"
            f" 与 wheel 实读 {kitchen_wheel.version_text!r} 不一致（{kitchen_wheel.file}）"
        )
    torchvision_wheel = find_wheel([wheel for wheel, *_ in wheels], "torchvision")
    torchaudio_wheel = find_wheel([wheel for wheel, *_ in wheels], "torchaudio")
    if torchvision_wheel is None or torchaudio_wheel is None:
        raise BuildError("wheels 里缺 torchvision 或 torchaudio 的唯一一份")

    out_dir.mkdir(parents=True, exist_ok=True)
    tar_path = out_dir / args.file_name
    lock_document = _build_lock_document(
        comfyui_version=args.comfyui_version,
        kitchen_version=args.kitchen_version,
        torch_version=args.torch_version,
        wheels=wheels,
    )
    lock_bytes = _json_bytes(lock_document)
    lock_sha256 = hashlib.sha256(lock_bytes).hexdigest()

    bundle_document = {
        "schemaVersion": BUNDLE_JSON_SCHEMA_VERSION,
        "target": args.target,
        "version": args.version,
        "buildId": args.build_id,
        "comfyuiVersion": args.comfyui_version,
        "python": PYTHON_TAG,
        "torch": torch_wheel.version_text,
        "torchvision": torchvision_wheel.version_text,
        "torchaudio": torchaudio_wheel.version_text,
        "comfyKitchenVersion": kitchen_wheel.version_text,
        "createdAtLocal": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "note": "single cu130 runtime; environment.lock.json is the authority for shipped wheels.",
    }

    started = time.monotonic()
    acceleration_requirements_sha = None
    with tarfile.open(tar_path, "w:gz", compresslevel=COMPRESS_LEVEL) as archive:
        archive.add(str(comfyui_dir), arcname=COMFYUI_ARCHIVE_NAME)
        archive.add(str(wheels_dir), arcname=WHEELS_ARCHIVE_NAME)
        if acceleration_requirements is not None:
            acceleration_bytes = acceleration_requirements.read_bytes()
            acceleration_requirements_sha = hashlib.sha256(
                acceleration_bytes
            ).hexdigest()
            _add_bytes(
                archive,
                f"{WHEELS_ARCHIVE_NAME}/acceleration-requirements.txt",
                acceleration_bytes,
            )
        _add_bytes(archive, BUNDLE_JSON_MEMBER, _json_bytes(bundle_document))
        _add_bytes(archive, ENVIRONMENT_LOCK_MEMBER, lock_bytes)
    elapsed = time.monotonic() - started

    size_bytes = tar_path.stat().st_size
    tar_sha256 = sha256_file(tar_path)
    tar_uri = tar_path.resolve().as_uri()
    launch_args = compose_launch_args(getattr(args, "extra_launch_arg", []))
    manifest = {
        "schemaVersion": 3,
        "version": args.version,
        "targets": {
            args.target: {
                "status": "published",
                "runtime": _runtime_for_target(args.target),
                "bundle": {
                    "schemaVersion": 3,
                    "target": args.target,
                    "version": args.version,
                    "buildId": args.build_id,
                    "file": args.file_name,
                    "sha256": tar_sha256,
                    "sizeBytes": size_bytes,
                    "installedBytes": 0,
                    "urls": {
                        "domestic": args.url_domestic or tar_uri,
                        "overseas": args.url_overseas or tar_uri,
                    },
                    "launchArgs": launch_args,
                },
            }
        },
    }
    manifest_path = out_dir / "backend-bundle.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    return {
        "tar": str(tar_path),
        "sizeBytes": size_bytes,
        "sha256": tar_sha256,
        "lockSha256": lock_sha256,
        "wheelCount": len(wheels),
        "accelerationRequirementsSha256": acceleration_requirements_sha,
        "manifest": str(manifest_path),
        "elapsedSec": round(elapsed, 1),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="组装 cu130 单 target 的 ComfyUI vendor bundle（无旧 cu 变体默认值）"
    )
    parser.add_argument("--comfyui-dir", required=True, help="ComfyUI 源码/便携树")
    parser.add_argument("--wheels-dir", required=True, help="离线 wheels 目录（只允许 *.whl）")
    parser.add_argument("--out-dir", required=True, help="输出目录（tar + backend-bundle.json）")
    parser.add_argument("--target", required=True, help="如 win32-x64-nvidia-cuda13")
    parser.add_argument("--version", required=True, help="bundle 版本（如 0.3.9）")
    parser.add_argument("--build-id", required=True, help="构建标识")
    parser.add_argument("--torch-version", required=True, help="必须与 torch wheel 实读一致")
    parser.add_argument(
        "--kitchen-version", required=True, help="必须与 comfy_kitchen wheel 实读一致"
    )
    parser.add_argument("--file-name", required=True, help="tar 裸文件名")
    parser.add_argument(
        "--acceleration-requirements",
        default=None,
        help="可选的加速件 requirements 文件；只注入 tar 的 wheels/，不进入 lock/wheel 集合",
    )
    parser.add_argument(
        "--comfyui-version",
        default="0.42.1",
        help="ComfyUI 版本（默认 0.42.1，B1 钉版）",
    )
    parser.add_argument("--url-domestic", default=None, help="清单 domestic 地址（缺省 file://）")
    parser.add_argument("--url-overseas", default=None, help="清单 overseas 地址（缺省 file://）")
    parser.add_argument(
        "--extra-launch-arg",
        action="append",
        default=[],
        help="追加额外 launchArgs（--disable-pinned-memory / --fp16-intermediates 始终保留）",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        result = build_vendor_bundle(args)
    except BuildError as exc:
        print(f"构建失败：{exc}")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

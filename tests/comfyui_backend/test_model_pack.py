"""模型包清单/状态机/恢复（0.2.0 第一纵切）。

契约基准：
1. `packaging/model-packs/starter.json`（随包产品真值：图像 4 件＋FLUX3 Klein 4 件＋
   视频 5 件＋h3-t2v 5 件＋图层拆分 3 件＋超分 1 件＋SDXL Inpainting 4 件＋
   FlashVSR 4 件，共 30 个条目／26 个唯一落点、150,359,222,316 B；2026-10-25 增
   h3-t2v；2026-10-26 增 layered/upscale/SDXL；2026-10-31 增 FlashVSR；B4b-2 增
   FLUX3 prompt upsampler w4a8）；
2. `src/comfyui_backend/model_pack.py` 的模块 docstring（状态形状、幂等/409、sha 可选、
   status 不做全量 sha、落点白名单）。

不联网：管理器的下载实现全部注入假件；`file://` 用例只读本机 tmp 文件。
本文件不启动真 ComfyUI、不写用户数据目录。
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from comfyui_backend.constants import MODELS_DIRNAME, USERDATA_SUBDIR
from comfyui_backend.model_pack import (
    ACTION_ALREADY_CANCELLING,
    ACTION_ALREADY_INSTALLED,
    ACTION_NOT_RUNNING,
    MODEL_PACK_MANIFEST_ENV,
    MODEL_PACK_OPERATION_KIND,
    MODEL_PACK_SCHEMA_VERSION,
    MODEL_PHASE_CANCELLED,
    MODEL_PHASE_DOWNLOADING,
    MODEL_PHASE_FAILED,
    MODEL_PHASE_READY,
    MODEL_STATE_CANCELLED,
    MODEL_STATE_DOWNLOADING,
    MODEL_STATE_FAILED,
    MODEL_STATE_INSTALLED,
    MODEL_STATE_MISSING,
    MODEL_STATE_PARTIAL,
    MODEL_STATE_UNKNOWN,
    ModelPackError,
    ModelPackFile,
    ModelPackManager,
    default_manifest_path,
    download_model_file,
    is_operation_id,
    load_manifest,
    resolve_models_root,
    resolve_target_path,
    MODEL_TARGET_SUBDIRS,
)
from comfyui_backend.runtime_paths import RuntimePaths

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
STARTER_MANIFEST_PATH = (
    REPOSITORY_ROOT / "packaging" / "model-packs" / "starter.json"
)

# 图像包逐件期望值：(文件, models 子目录, 字节, 许可, sha256)。
DESIGN_IMAGE_FILES: tuple[tuple[str, str, int, str, str], ...] = (
    (
        "qwen_image_edit_2511_fp8mixed.safetensors",
        "diffusion_models",
        20_533_762_817,
        "Apache-2.0",
        "c9fdc158e46d3b61ef75f21ae866ca2fe808bf4a53643120d1c1e87c19280a4e",
    ),
    (
        "qwen_2.5_vl_7b_fp8_scaled.safetensors",
        "text_encoders",
        9_384_670_680,
        "Apache-2.0",
        "cb5636d852a0ea6a9075ab1bef496c0db7aef13c02350571e388aea959c5c0b4",
    ),
    (
        "qwen_image_vae.safetensors",
        "vae",
        253_806_246,
        "Apache-2.0",
        "a70580f0213e67967ee9c95f05bb400e8fb08307e017a924bf3441223e023d1f",
    ),
    (
        "Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors",
        "loras",
        849_608_296,
        "Apache-2.0",
        "2a32ce938ec71db2b49a817b4844ae86995569518dea56ee0ddc209cbe8e1377",
    ),
)
DESIGN_VIDEO_FILES: tuple[tuple[str, str, int, str], ...] = (
    (
        "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
        "diffusion_models",
        20_970_379_616,
        "H3 Community License",
    ),
    (
        "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "text_encoders",
        15_687_142_551,
        "H3 Community License",
    ),
    (
        "minimax_h3_video_vae_fp16.safetensors",
        "vae",
        5_207_808_496,
        "H3 Community License",
    ),
    (
        "minimax_h3_audio_vae_fp32.safetensors",
        "vae",
        605_254_808,
        "H3 Community License",
    ),
    (
        "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
        "loras",
        1_956_193_000,
        "H3 Community License",
    ),
)
DESIGN_IMAGE_TOTAL_BYTES = 31_021_848_039
DESIGN_VIDEO_TOTAL_BYTES = 44_426_778_471

# h3-t2v 包：新增 2 件 + 复用视频包 3 件。
# 新增两件带 sha；共享 3 件在清单里保持无 sha（与 video 包同名条目字段全等，
# 不编造）。
DESIGN_H3_T2V_FILES: tuple[tuple[str, str, int, str, str | None], ...] = (
    (
        "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "diffusion_models",
        20_970_379_616,
        "H3 Community License",
        "e889202c41dafb67b10d67b97f0d8541508036a6090af23425a5c2615d03c47a",
    ),
    (
        "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
        "loras",
        1_956_193_000,
        "H3 Community License",
        "2339acdf19bfe123f46b971ea35d367a84adb85de43627e1eceafa5a5b2b111e",
    ),
    (
        "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "text_encoders",
        15_687_142_551,
        "H3 Community License",
        None,
    ),
    (
        "minimax_h3_video_vae_fp16.safetensors",
        "vae",
        5_207_808_496,
        "H3 Community License",
        None,
    ),
    (
        "minimax_h3_audio_vae_fp32.safetensors",
        "vae",
        605_254_808,
        "H3 Community License",
        None,
    ),
)
DESIGN_H3_T2V_TOTAL_BYTES = 44_426_778_471
# 视频包与 h3-t2v 共享的三件（同名同落点，manifest 里出现两次、盘上只有一份）。
SHARED_VIDEO_FILES = (
    "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
    "minimax_h3_video_vae_fp16.safetensors",
    "minimax_h3_audio_vae_fp32.safetensors",
)
SHARED_VIDEO_TOTAL_BYTES = 21_500_205_855

# FLUX3 Klein 包的逐件期望值（产品真值：`packaging/model-packs/starter.json` 的
# `flux3-klein`，2026-10-23 `d2bae130`）。
FLUX3_KLEIN_LICENSE = (
    "FLUX Kommunity License v1.0（免费授权仅覆盖 <$5M 商用 Outputs；"
    "打包进付费软件需 BFL 单独商用许可）"
)
FLUX3_UPSAMPLER_LICENSE = "未逐字留档；gated 仓库，发布前法务复核"
STARTER_FLUX3_FILES: tuple[tuple[str, str, int, str, str], ...] = (
    (
        "flux3-image-klein-int8-convrot.safetensors",
        "diffusion_models",
        5_827_874_779,
        FLUX3_KLEIN_LICENSE,
        "847d8933548afd93df4af2cac2498e70891bf28d9dae06d695f536992e168fe2",
    ),
    (
        "qwen3vl_4b_int8_convrot.safetensors",
        "text_encoders",
        4_858_559_240,
        FLUX3_KLEIN_LICENSE,
        "32de113cbf8282b02cbff0794b637b9d6676da09314a1db5a30bcea9bf4ee01c",
    ),
    (
        "flux2-vae.safetensors",
        "vae",
        336_211_292,
        FLUX3_KLEIN_LICENSE,
        "868fe7b343cc8f3a19dbcfcafbc3d5f888802be3f89bd81b65b3621a066ce8f3",
    ),
    (
        "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors",
        "text_encoders",
        6_724_090_780,
        FLUX3_UPSAMPLER_LICENSE,
        "e5d85a7421d197bf5a12474511936ecabce19a833252f16e9310a983194a4458",
    ),
)
STARTER_FLUX3_TOTAL_BYTES = 17_746_736_091
# 清单按包求和的字节数（共享件会被重复计一次）；状态口的全局 totalBytes 按落点
# 去重后是 STARTER_UNIQUE_TOTAL_BYTES。两个数都要钉，防「去重口径」被悄悄改回求和。
STARTER_PACK_SUM_BYTES = 181_244_098_851
STARTER_UNIQUE_TOTAL_BYTES = 150_359_222_316
STARTER_FILE_ENTRY_COUNT = 30
STARTER_UNIQUE_TARGET_COUNT = 26

# P-264（2026-10-26）新增图层拆分包：2 件新件＋复用 image 包的 clip 1 件。
SHARED_IMAGE_CLIP_FILE = "qwen_2.5_vl_7b_fp8_scaled.safetensors"
SHARED_IMAGE_CLIP_TOTAL_BYTES = 9_384_670_680
# P-264 新增超分包（Comfy-Org 官方 repackaged，safetensors）。
STARTER_UPSCALE_FILES: tuple[tuple[str, str, int, str, str], ...] = (
    (
        "RealESRGAN_x4plus.safetensors",
        "upscale_models",
        66_857_836,
        "BSD-3-Clause",
        "37f9a931c215f040aa6d50f711f2cb115f713c46df1d0d6469a8bd7bfe9a60bb",
    ),
)
STARTER_UPSCALE_TOTAL_BYTES = 66_857_836
STARTER_LAYERED_NEW_FILES: tuple[tuple[str, str, int, str, str], ...] = (
    (
        "qwen_image_layered_fp8mixed.safetensors",
        "diffusion_models",
        20_533_591_821,
        "Apache-2.0",
        "e68c406b1bc08c97382a46dce6ed46699bc18a0f50422d97952ee4e8b63ad50a",
    ),
    (
        "qwen_image_layered_vae.safetensors",
        "vae",
        253_816_616,
        "Apache-2.0",
        "c5320595fc61859ccdd0282184208f7b781c983b8ce4c6bc3e7723a807d3d28d",
    ),
)
STARTER_LAYERED_TOTAL_BYTES = 30_172_079_117

# SDXL-S（2026-10-26）新增扩图包：官方 diffusers fp16 四分件（ModelScope）。
# 字节＝ModelScope resolve 口 1 字节 range 的 Content-Range 总长（HEAD 不回长度），
# 与 hf-mirror 的 X-Linked-Size 在 unet 件上交叉一致。
STARTER_SDXL_FILES: tuple[tuple[str, str, int, str], ...] = (
    (
        "sd_xl_inpaint_unet_fp16.safetensors",
        "diffusion_models",
        5_135_178_560,
        "CreativeML OpenRAIL++-M",
    ),
    (
        "sd_xl_inpaint_vae_fp16.safetensors",
        "vae",
        167_335_338,
        "CreativeML OpenRAIL++-M",
    ),
    (
        "sd_xl_clip_l_fp16.safetensors",
        "text_encoders",
        246_144_867,
        "CreativeML OpenRAIL++-M",
    ),
    (
        "sd_xl_clip_g_fp16.safetensors",
        "text_encoders",
        1_389_382_884,
        "CreativeML OpenRAIL++-M",
    ),
)
STARTER_SDXL_TOTAL_BYTES = 6_938_041_649

# E96（2026-10-31）FlashVSR：字节与 SHA 取官方 HF API；posi_prompt 来自官方
# GitHub（HF 仓没有此件），只有字节数 ⇒ 不伪造 sha256。
STARTER_FLASHVSR_FILES: tuple[tuple[str, str, int, str, str | None], ...] = (
    (
        "diffusion_pytorch_model_streaming_dmd.safetensors",
        "FlashVSR",
        5_676_070_392,
        "Apache-2.0",
        "bd28180edcf3446c028e32fc6b731a80bf7e4da2ab4caac3186b9499964d37be",
    ),
    (
        "LQ_proj_in.ckpt",
        "FlashVSR",
        575_694_948,
        "Apache-2.0",
        "d6d011cdaaba6a52645086caa08fa04124e746f6ca568140a24007591142bfd2",
    ),
    (
        "TCDecoder.ckpt",
        "FlashVSR",
        189_018_333,
        "Apache-2.0",
        "e224bdcf2f52745cbf4d393ff5374c2ba09e90285d5d19062d2bf63b915b6161",
    ),
    ("posi_prompt.pth", "FlashVSR", 4_195_504, "Apache-2.0", None),
)
STARTER_FLASHVSR_TOTAL_BYTES = 6_444_979_177

SNAPSHOT_KEYS = frozenset(
    {
        "schemaVersion",
        "state",
        "packs",
        "totalBytes",
        "installedBytes",
        "missingBytes",
        "operation",
        "error",
        "updatedAt",
        "modelsRoot",
    }
)
PACK_KEYS = frozenset(
    {
        "id",
        "kind",
        "label",
        "fileCount",
        "totalBytes",
        "installedBytes",
        "missingBytes",
        "installed",
        "files",
    }
)
FILE_KEYS = frozenset(
    {
        "file",
        "targetSubdir",
        "relativePath",
        "sizeBytes",
        "license",
        "sha256",
        "installed",
        "bytesOnDisk",
        "partialBytes",
        "error",
    }
)
OPERATION_KEYS = frozenset(
    {
        "operationId",
        "kind",
        "phase",
        "progress",
        "packs",
        "currentFile",
        "filesTotal",
        "filesDone",
        "bytesTotal",
        "bytesDone",
        "startedAt",
        "finishedAt",
        "error",
    }
)


# ---------- 夹具零件 ----------


def _image_a() -> Mapping[str, Any]:
    return {
        "file": "image-a.safetensors",
        "url": "https://example.invalid/image-a.safetensors",
        "sizeBytes": 8,
        "targetSubdir": "diffusion_models",
        "license": "Apache-2.0",
    }


def _image_b() -> Mapping[str, Any]:
    return {
        "file": "image-b.safetensors",
        "url": "https://example.invalid/image-b.safetensors",
        "sizeBytes": 4,
        "targetSubdir": "loras",
        "license": "Apache-2.0",
    }


def _video_a() -> Mapping[str, Any]:
    return {
        "file": "video-a.safetensors",
        "url": "https://example.invalid/video-a.safetensors",
        "sizeBytes": 6,
        "targetSubdir": "vae",
        "license": "H3 Community License",
    }


def _manifest_payload() -> dict[str, Any]:
    """3 件、18 B 的小清单；包内/包间顺序与服务端断言一一对应。"""
    return {
        "schemaVersion": 1,
        "packs": [
            {
                "id": "image",
                "kind": "image",
                "label": "图像",
                "files": [dict(_image_a()), dict(_image_b())],
            },
            {
                "id": "video",
                "kind": "video",
                "label": "视频",
                "files": [dict(_video_a())],
            },
        ],
    }


def _write_manifest(
    tmp_path: Path,
    payload: Mapping[str, Any] | None = None,
    *,
    name: str = "manifest.json",
) -> Path:
    path = tmp_path / name
    path.write_text(
        json.dumps(_manifest_payload() if payload is None else payload),
        encoding="utf-8",
    )
    return path


def _mutated(mutator: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    payload = copy.deepcopy(_manifest_payload())
    mutator(payload)
    return payload


class _FakeDownloader:
    """假下载器：按 behaviors 逐次消费；默认写满清单声明的字节数。

    behavior：
    - ``"fail"``：抛可重试的 `ModelPackError("download-failed")`；
    - ``"crash"``：抛非 `ModelPackError` 的裸异常（验证线程兜底）；
    - callable：自行处理（阻塞/自定义）；
    - 其他/缺省：写 `b"x" * size` 并回报进度。
    """

    def __init__(
        self,
        behaviors: Sequence[object] | None = None,
        *,
        block_first: bool = False,
    ) -> None:
        self.calls: list[str] = []
        self.progress: list[int] = []
        self.gate = threading.Event()
        self._behaviors = list(behaviors or [])
        if block_first:
            self._behaviors.insert(0, self._block)

    def __call__(
        self,
        model_file: ModelPackFile,
        destination: str | Path,
        *,
        progress: Callable[[int], None] | None = None,
    ) -> Path:
        self.calls.append(model_file.file)
        target = Path(destination)
        behavior = self._behaviors.pop(0) if self._behaviors else None
        if callable(behavior):
            return behavior(model_file, target, progress)
        if behavior == "fail":
            raise ModelPackError("download-failed", "网络断了", retryable=True)
        if behavior == "crash":
            raise RuntimeError("boom")
        return self._write(model_file, target, progress)

    def _write(
        self,
        model_file: ModelPackFile,
        target: Path,
        progress: Callable[[int], None] | None,
    ) -> Path:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * model_file.size_bytes)
        if progress is not None:
            progress(model_file.size_bytes)
        self.progress.append(model_file.size_bytes)
        return target

    def _block(
        self,
        model_file: ModelPackFile,
        target: Path,
        progress: Callable[[int], None] | None,
    ) -> Path:
        if not self.gate.wait(timeout=5):
            raise AssertionError("测试未放行下载：_block 等满 5 秒")
        return self._write(model_file, target, progress)


def _manager(
    tmp_path: Path,
    *,
    manifest_path: Path | None = None,
    downloader: _FakeDownloader | None = None,
    models_root: Path | None = None,
) -> tuple[ModelPackManager, _FakeDownloader]:
    fake = downloader or _FakeDownloader()
    manifest = manifest_path or _write_manifest(tmp_path)
    operation_ids = iter(f"op-{index}" for index in range(1, 100))
    manager = ModelPackManager(
        manifest,
        models_root=models_root if models_root is not None else tmp_path / "models",
        download_impl=fake,
        operation_id_factory=lambda: next(operation_ids),
    )
    return manager, fake


def _manager_with_config_root(
    tmp_path: Path,
    *,
    active: str | None = None,
    manifest_path: Path | None = None,
) -> tuple[ModelPackManager, Path, Path]:
    """走 `RuntimePaths` 的 manager：模型根由 `model-paths.json.activeDirectory` 决定。"""
    control = tmp_path / "control"
    install = tmp_path / "install"
    control.mkdir(parents=True, exist_ok=True)
    if active is not None:
        (control / "model-paths.json").write_text(
            json.dumps({"schemaVersion": 1, "activeDirectory": active}),
            encoding="utf-8",
        )
    paths = RuntimePaths(
        install_root=install,
        control_root=control,
        runtime_state=control / "runtime-state.json",
        manifest_path=tmp_path / "manifest.json",
        curated_nodes_dir=tmp_path / "curated",
        base_python=tmp_path / "python.exe",
        venv_home=install / "userdata" / "venv",
    )
    manager = ModelPackManager(
        manifest_path or _write_manifest(tmp_path),
        paths=paths,
        download_impl=_FakeDownloader(),
        operation_id_factory=lambda: "op-config",
    )
    return manager, control, install


def _spec(
    source: Path,
    *,
    size_bytes: int | None = None,
    sha256: str | None = None,
) -> ModelPackFile:
    return ModelPackFile(
        file="local.bin",
        url=source.as_uri(),
        size_bytes=source.stat().st_size if size_bytes is None else size_bytes,
        target_subdir="vae",
        license="Apache-2.0",
        sha256=sha256,
    )


# ---------- 1. starter.json 与产品真值 ----------


def test_开发态默认清单指向随包starter且env空值被忽略() -> None:
    assert STARTER_MANIFEST_PATH.is_file(), f"随包清单缺失：{STARTER_MANIFEST_PATH}"
    assert default_manifest_path({}) == STARTER_MANIFEST_PATH
    # 纯空白 env 按「没设」处理（防御外部注入），仍回落随包清单。
    assert (
        default_manifest_path({MODEL_PACK_MANIFEST_ENV: "   "})
        == STARTER_MANIFEST_PATH
    )


def test_env显式覆盖清单路径(tmp_path: Path) -> None:
    custom = tmp_path / "custom.json"
    custom.write_text("{}", encoding="utf-8")
    assert (
        default_manifest_path({MODEL_PACK_MANIFEST_ENV: str(custom)}) == custom
    )


def test_starter清单与产品真值八包三十件逐字段一致() -> None:
    manifest = load_manifest(STARTER_MANIFEST_PATH)

    assert manifest.schema_version == MODEL_PACK_SCHEMA_VERSION == 1
    assert [pack.id for pack in manifest.packs] == [
        "image",
        "flux3-klein",
        "video",
        "h3-t2v",
        "layered",
        "upscale",
        "sdxl-inpaint",
        "flashvsr",
    ]
    assert [pack.kind for pack in manifest.packs] == [
        "image",
        "image",
        "video",
        "video",
        "image",
        "image",
        "image",
        "video",
    ]

    image, flux3, video, h3_t2v, layered, upscale, sdxl, flashvsr = manifest.packs
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in image.files
    ) == DESIGN_IMAGE_FILES
    # FLUX3 四件带 SHA（产品真值）；status 不做全量哈希，下载提交时才校验。
    assert tuple(
        (
            item.file,
            item.target_subdir,
            item.size_bytes,
            item.license,
            item.sha256,
        )
        for item in flux3.files
    ) == STARTER_FLUX3_FILES
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license)
        for item in video.files
    ) == DESIGN_VIDEO_FILES
    assert tuple(
        (
            item.file,
            item.target_subdir,
            item.size_bytes,
            item.license,
            item.sha256,
        )
        for item in h3_t2v.files
    ) == DESIGN_H3_T2V_FILES

    assert image.total_bytes == DESIGN_IMAGE_TOTAL_BYTES
    assert flux3.total_bytes == STARTER_FLUX3_TOTAL_BYTES
    assert video.total_bytes == DESIGN_VIDEO_TOTAL_BYTES
    assert h3_t2v.total_bytes == DESIGN_H3_T2V_TOTAL_BYTES
    # P-264：图层拆分包＝2 件新件＋复用 image 的 clip。
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in layered.files
        if item.file != SHARED_IMAGE_CLIP_FILE
    ) == STARTER_LAYERED_NEW_FILES
    assert layered.total_bytes == STARTER_LAYERED_TOTAL_BYTES
    # P-264：超分包＝Comfy-Org 官方 repackaged 的 safetensors 一件（带 sha）。
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in upscale.files
    ) == STARTER_UPSCALE_FILES
    assert upscale.total_bytes == STARTER_UPSCALE_TOTAL_BYTES
    # SDXL-S：扩图包＝官方 diffusers fp16 四分件（UNET/VAE/CLIP-L/CLIP-G）。
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license)
        for item in sdxl.files
    ) == STARTER_SDXL_FILES
    assert sdxl.total_bytes == STARTER_SDXL_TOTAL_BYTES
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in flashvsr.files
    ) == STARTER_FLASHVSR_FILES
    assert flashvsr.total_bytes == STARTER_FLASHVSR_TOTAL_BYTES
    # 包级数字按包内件求和（共享件在两个包里各算一次）……
    assert (
        image.total_bytes
        + flux3.total_bytes
        + video.total_bytes
        + h3_t2v.total_bytes
        + layered.total_bytes
        + upscale.total_bytes
        + sdxl.total_bytes
        + flashvsr.total_bytes
        == STARTER_PACK_SUM_BYTES
    )
    # ……全局口径按落点去重：video/h3-t2v 共享 3 件＋image/layered 共享 clip 只算一次
    # （下载/占盘的真实字节）。
    assert (
        STARTER_PACK_SUM_BYTES
        - SHARED_VIDEO_TOTAL_BYTES
        - SHARED_IMAGE_CLIP_TOTAL_BYTES
        == STARTER_UNIQUE_TOTAL_BYTES
    )
    assert manifest.unique_total_bytes == STARTER_UNIQUE_TOTAL_BYTES
    # 没有 SHA 时只按字节数判「已装」，不得写成「完整性已验」。
    # image 六件（含共享 clip）与 layered 两件带 sha；video 包仍无 sha ——
    # 这里保留「无 sha 包」的断言，别写成"全部已验"。
    assert all(item.sha256 is None for item in video.files)


# SDXL-S 的源站是 ModelScope 官方 diffusers 仓库：仓内路径是 upstream 目录结构
# （`unet/diffusion_pytorch_model.fp16.safetensors`），与落盘名**刻意不同**——落盘名
# 按 ComfyUI 加载器可读性命名。故不适用「URL 末段＝文件名」那条 hf-mirror 直链约定。
MODELSCOPE_DIFFUSERS_PREFIX = (
    "https://modelscope.cn/models/AI-ModelScope/"
    "stable-diffusion-xl-1.0-inpainting-0.1/resolve/master/"
)
DIFFUSERS_SPLIT_PACK_IDS = frozenset({"sdxl-inpaint"})
FLASHVSR_PROMPT_SOURCE_PREFIX = (
    "https://raw.githubusercontent.com/OpenImagingLab/FlashVSR/main/"
    "examples/WanVSR/prompt_tensor/"
)
# FLUX3 upsampler 的官方仓是 gated：hf-mirror 返 403，只有 huggingface.co 带 token
# 能下。这里锁官方站，不把 gated 件伪装成 hf-mirror 直链；自动下载不可行。
FLUX3_UPSAMPLER_FILE = (
    "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors"
)
FLUX3_UPSAMPLER_SOURCE_PREFIX = "https://huggingface.co/"


def _assert_model_file_landing(item: ModelPackFile) -> None:
    """模型直链的落点约定：白名单子目录 ＋ 可信 https 源 ＋ URL 末段=文件名。

    HF 件默认走 hf-mirror；`posi_prompt.pth` 只在官方 GitHub；FLUX3 upsampler
    是 gated，只有官方 huggingface.co 可带 token 下，源站不同不冒充镜像源。
    """
    assert item.target_subdir in MODEL_TARGET_SUBDIRS, (
        f"{item.file} 的目标子目录不在白名单：{item.target_subdir!r}"
    )
    if item.file == "posi_prompt.pth":
        expected_prefix = FLASHVSR_PROMPT_SOURCE_PREFIX
    elif item.file == FLUX3_UPSAMPLER_FILE:
        expected_prefix = FLUX3_UPSAMPLER_SOURCE_PREFIX
    else:
        expected_prefix = "https://hf-mirror.com/"
    assert item.url.startswith(expected_prefix), (
        f"{item.file} 的 URL 不在登记的可信源：{item.url}"
    )
    assert item.url.endswith("/" + item.file), (
        f"{item.file} 的 URL 末段与落盘文件名不一致：{item.url}"
    )


def _assert_diffusers_split_landing(item: ModelPackFile) -> None:
    """diffusers 分件包的落点约定：白名单子目录 ＋ ModelScope 官方 resolve 路径。

    落盘名与源路径的映射由清单负责（`relative_path`）；这里只咬「源站与协议」。
    """
    assert item.target_subdir in MODEL_TARGET_SUBDIRS, (
        f"{item.file} 的目标子目录不在白名单：{item.target_subdir!r}"
    )
    assert item.url.startswith(MODELSCOPE_DIFFUSERS_PREFIX), (
        f"{item.file} 的 URL 不是 ModelScope 官方 diffusers 路径：{item.url}"
    )


def test_starter_flux3klein四件字段与白名单与https镜像源及许可文本() -> None:
    """FLUX3 Klein 包的四件必须与清单真值字段全等（2026-10-23 `d2bae130`，B4b-2 加 w4a8）。

    期望值写在测试常量里；清单改了这里会响。
    """
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    pack = next(pack for pack in manifest.packs if pack.id == "flux3-klein")

    assert (pack.kind, pack.label) == ("image", "图像 · FLUX3 Klein")
    assert len(pack.files) == 4
    expected = {
        file: (target_subdir, size_bytes, license_text, sha256)
        for file, target_subdir, size_bytes, license_text, sha256 in STARTER_FLUX3_FILES
    }
    for item in pack.files:
        assert (
            item.target_subdir,
            item.size_bytes,
            item.license,
            item.sha256,
        ) == expected[item.file]
        _assert_model_file_landing(item)
        assert re.fullmatch(r"[0-9a-f]{64}", item.sha256 or "") is not None


def test_starter_h3t2v五件字段与共享件逐字复用视频包() -> None:
    """h3-t2v 包：新增 2 件＋复用视频包 3 件，共 5 件。

    共享 3 件必须与 video 包同名条目**字段全等**（URL/字节/许可/sha），否则两个
    包会往同一落点写两份不同承诺；共享件没有 sha 就保持缺省，不编造。
    """
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    pack = next(pack for pack in manifest.packs if pack.id == "h3-t2v")

    assert (pack.kind, pack.label) == ("video", "视频 · MiniMax H3 T2V")
    assert len(pack.files) == 5
    assert tuple(
        (
            item.file,
            item.target_subdir,
            item.size_bytes,
            item.license,
            item.sha256,
        )
        for item in pack.files
    ) == DESIGN_H3_T2V_FILES
    assert pack.total_bytes == DESIGN_H3_T2V_TOTAL_BYTES

    for item in pack.files:
        _assert_model_file_landing(item)

    video = next(pack for pack in manifest.packs if pack.id == "video")
    video_by_name = {item.file: item for item in video.files}
    shared = [item for item in pack.files if item.file in SHARED_VIDEO_FILES]
    assert [item.file for item in shared] == list(SHARED_VIDEO_FILES)
    for item in shared:
        source = video_by_name[item.file]
        assert (
            item.target_subdir,
            item.url,
            item.size_bytes,
            item.license,
            item.sha256,
        ) == (
            source.target_subdir,
            source.url,
            source.size_bytes,
            source.license,
            source.sha256,
        )
        assert item.sha256 is None

    # 只有新增两件带 sha。
    assert all(
        re.fullmatch(r"[0-9a-f]{64}", item.sha256 or "") is not None
        for item in pack.files[:2]
    )


def test_starter_layered包两件新件且clip逐字复用image包() -> None:
    """P-264：图层拆分＝2 件新件＋image 包的同一条 clip 记录（跨包去重契约）。

    五格（file/url/sizeBytes/targetSubdir/license）必须字段全等；写成两份不同承诺
    会在同一落点上互相覆盖，加载期按 `duplicate-target` 拒绝。
    """
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    image = next(pack for pack in manifest.packs if pack.id == "image")
    layered = next(pack for pack in manifest.packs if pack.id == "layered")

    assert (layered.kind, layered.label) == (
        "image",
        "图像 · Qwen-Image-Layered 图层拆分",
    )
    assert len(layered.files) == 3
    new_files = [item for item in layered.files if item.file != SHARED_IMAGE_CLIP_FILE]
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in new_files
    ) == STARTER_LAYERED_NEW_FILES
    assert layered.total_bytes == STARTER_LAYERED_TOTAL_BYTES

    image_clip = next(
        item for item in image.files if item.file == SHARED_IMAGE_CLIP_FILE
    )
    layered_clip = next(
        item for item in layered.files if item.file == SHARED_IMAGE_CLIP_FILE
    )
    assert (
        layered_clip.file,
        layered_clip.url,
        layered_clip.size_bytes,
        layered_clip.target_subdir,
        layered_clip.license,
    ) == (
        image_clip.file,
        image_clip.url,
        image_clip.size_bytes,
        image_clip.target_subdir,
        image_clip.license,
    )
    for item in layered.files:
        _assert_model_file_landing(item)
        assert item.relative_path == f"{item.target_subdir}/{item.file}"


def test_starter_upscale包一件逐字段与落点() -> None:
    """P-264：超分件来自 Comfy-Org 官方 repackaged（safetensors），工作流原样同名引用。"""
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    pack = next(pack for pack in manifest.packs if pack.id == "upscale")

    assert (pack.kind, pack.label) == ("image", "图像 · Real-ESRGAN 超分")
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in pack.files
    ) == STARTER_UPSCALE_FILES
    assert pack.total_bytes == STARTER_UPSCALE_TOTAL_BYTES
    for item in pack.files:
        _assert_model_file_landing(item)
        assert item.relative_path == f"{item.target_subdir}/{item.file}"


def test_starter_flashvsr包四件覆盖节点真实所需权重() -> None:
    """E96：前三件来自 HF v1.1；posi_prompt 在官方 GitHub，缺它时不得报“权重已装”。"""
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    pack = next(pack for pack in manifest.packs if pack.id == "flashvsr")

    assert (pack.kind, pack.label) == ("video", "视频 · FlashVSR 超分")
    assert tuple(
        (item.file, item.target_subdir, item.size_bytes, item.license, item.sha256)
        for item in pack.files
    ) == STARTER_FLASHVSR_FILES
    assert pack.total_bytes == STARTER_FLASHVSR_TOTAL_BYTES
    for item in pack.files[:3]:
        assert item.url == (
            f"https://hf-mirror.com/JunhaoZhuang/FlashVSR-v1.1/resolve/main/{item.file}"
        )
    prompt = pack.files[3]
    assert prompt.url == (
        "https://raw.githubusercontent.com/OpenImagingLab/FlashVSR/main/"
        "examples/WanVSR/prompt_tensor/posi_prompt.pth"
    )
    assert prompt.sha256 is None, "没有官方/实算 SHA 时只按字节判装，不伪造完整性凭证"


def test_layered与image同装时clip只算一份_改一字节报duplicate_target(
    tmp_path: Path,
) -> None:
    """跨包去重：同一落点只下一次、全局字节只算一份；规格不一致必须响亮拒绝。"""
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    unique_clip = [
        item
        for item in manifest.unique_files()
        if item.file == SHARED_IMAGE_CLIP_FILE
    ]
    assert len(unique_clip) == 1, "clip 在两个包各出现一次，去重后必须只剩一份"
    assert manifest.unique_total_bytes == STARTER_UNIQUE_TOTAL_BYTES

    payload = json.loads(STARTER_MANIFEST_PATH.read_text(encoding="utf-8"))
    layered_payload = next(
        pack for pack in payload["packs"] if pack["id"] == "layered"
    )
    clip_payload = next(
        item
        for item in layered_payload["files"]
        if item["file"] == SHARED_IMAGE_CLIP_FILE
    )
    clip_payload["sizeBytes"] += 1

    with pytest.raises(ModelPackError) as raised:
        load_manifest(_write_manifest(tmp_path, payload))

    assert raised.value.code == "duplicate-target"
    assert raised.value.http_status == 500


def test_starter每件都落在模型子目录白名单且URL是https镜像源() -> None:
    manifest = load_manifest(STARTER_MANIFEST_PATH)
    items = [item for pack in manifest.packs for item in pack.files]

    assert len(items) == STARTER_FILE_ENTRY_COUNT
    # 共享件在清单里出现两次（h3-t2v 3 件、layered 的 clip 1 件），盘上只有 26 个唯一落点。
    assert len({item.relative_path for item in items}) == STARTER_UNIQUE_TARGET_COUNT
    assert {item.target_subdir for item in items} == {
        "diffusion_models",
        "text_encoders",
        "vae",
        "loras",
        "upscale_models",
        "FlashVSR",
    }
    for pack in manifest.packs:
        for item in pack.files:
            if pack.id in DIFFUSERS_SPLIT_PACK_IDS:
                _assert_diffusers_split_landing(item)
            else:
                _assert_model_file_landing(item)


# ---------- 1.1 跨包共享件：同落点、同规格才允许 ----------


def test_跨包共享同落点同规格允许且全局字节按落点去重(tmp_path: Path) -> None:
    """h3-t2v 复用 video 的 3 件 ⇒ 同一落点在两个包里各出现一次，物理只有一份。

    Why 允许：产品把「按目的分包」和「共享件只下一次」同时要了；目标路径重复若
    一律拒绝，h3-t2v 无法表达。规格（URL/字节/sha）必须一致，否则是两份不同承诺。
    """
    payload = _manifest_payload()
    payload["packs"][0]["files"].append(dict(_video_a()))

    manifest = load_manifest(_write_manifest(tmp_path, payload))

    image, video = manifest.packs
    assert [item.file for item in image.files] == [
        "image-a.safetensors",
        "image-b.safetensors",
        "video-a.safetensors",
    ]
    # 包级数字仍按包内件求和；全局数字按落点去重。
    assert image.total_bytes == 18
    assert video.total_bytes == 6
    assert manifest.unique_total_bytes == 18
    assert [item.relative_path for item in manifest.unique_files()] == [
        "diffusion_models/image-a.safetensors",
        "loras/image-b.safetensors",
        "vae/video-a.safetensors",
    ]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sizeBytes", 7),
        ("url", "https://example.invalid/other-video-a.safetensors"),
        ("sha256", "0" * 64),
        # 许可也是同一落点的承诺：两个包对同一件写不同 license 会让展示取决于先装哪个包。
        ("license", "Apache-2.0"),
    ],
    ids=["字节不同", "URL不同", "sha不同", "license不同"],
)
def test_跨包同落点规格不一致报duplicate_target(
    field: str, value: object, tmp_path: Path
) -> None:
    payload = _manifest_payload()
    shared = dict(_video_a())
    shared[field] = value
    payload["packs"][0]["files"].append(shared)

    with pytest.raises(ModelPackError) as raised:
        load_manifest(_write_manifest(tmp_path, payload))

    assert raised.value.code == "duplicate-target"
    assert raised.value.http_status == 500


# ---------- 2. 非法清单必须响亮报错 ----------


BROKEN_MANIFEST_CASES = (
    pytest.param(
        lambda payload: payload.pop("schemaVersion"),
        "invalid-manifest",
        id="缺-schemaVersion",
    ),
    pytest.param(
        lambda payload: payload.__setitem__("schemaVersion", "1"),
        "invalid-manifest",
        id="schemaVersion-字符串",
    ),
    pytest.param(
        lambda payload: payload.__setitem__("schemaVersion", True),
        "invalid-manifest",
        id="schemaVersion-布尔",
    ),
    pytest.param(
        lambda payload: payload.__setitem__("schemaVersion", 2),
        "unsupported-manifest-version",
        id="schemaVersion-不支持",
    ),
    pytest.param(
        lambda payload: payload.pop("packs"), "invalid-manifest", id="缺-packs"
    ),
    pytest.param(
        lambda payload: payload.__setitem__("packs", []),
        "invalid-manifest",
        id="空-packs",
    ),
    pytest.param(
        lambda payload: payload.__setitem__("packs", {}),
        "invalid-manifest",
        id="packs-非数组",
    ),
    pytest.param(
        lambda payload: payload["packs"][0].pop("id"),
        "invalid-manifest",
        id="缺-pack-id",
    ),
    pytest.param(
        lambda payload: payload["packs"][0].__setitem__("id", "Image Pack"),
        "invalid-pack-id",
        id="pack-id-非法字符",
    ),
    pytest.param(
        lambda payload: payload["packs"].append(
            copy.deepcopy(payload["packs"][0])
        ),
        "duplicate-pack",
        id="pack-id-重复",
    ),
    pytest.param(
        lambda payload: payload["packs"][0].__setitem__("kind", "audio"),
        "invalid-pack-kind",
        id="pack-kind-不支持",
    ),
    pytest.param(
        lambda payload: payload["packs"][0].__setitem__("files", []),
        "invalid-manifest",
        id="空-files",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].pop("file"),
        "invalid-manifest",
        id="缺-file",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "file", "../evil.safetensors"
        ),
        "invalid-file-name",
        id="file-上跳",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "file", "sub/model.safetensors"
        ),
        "invalid-file-name",
        id="file-带路径",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "file", "C:model.safetensors"
        ),
        "invalid-file-name",
        id="file-盘符冒号",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "url", "ftp://example.invalid/model.safetensors"
        ),
        "unsupported-url-scheme",
        id="url-ftp",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "url", "https:///model.safetensors"
        ),
        "invalid-url",
        id="url-缺主机",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "url", "file://"
        ),
        "invalid-url",
        id="url-file-缺路径",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "sizeBytes", 0
        ),
        "invalid-size",
        id="size-零",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "sizeBytes", -1
        ),
        "invalid-size",
        id="size-负数",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "sizeBytes", "8"
        ),
        "invalid-size",
        id="size-字符串",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "sizeBytes", True
        ),
        "invalid-size",
        id="size-布尔",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].pop("targetSubdir"),
        "invalid-manifest",
        id="缺-targetSubdir",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "targetSubdir", "custom_nodes"
        ),
        "invalid-target-subdir",
        id="targetSubdir-白名单外",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].pop("license"),
        "invalid-manifest",
        id="缺-license",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "license", "   "
        ),
        "invalid-manifest",
        id="license-空白",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"][0].__setitem__(
            "sha256", "abc"
        ),
        "invalid-sha256",
        id="sha256-非64位",
    ),
    pytest.param(
        lambda payload: payload["packs"][0]["files"].append(
            {
                **copy.deepcopy(payload["packs"][0]["files"][0]),
                "url": "https://example.invalid/dup.safetensors",
            }
        ),
        "duplicate-target",
        id="目标路径重复",
    ),
)


@pytest.mark.parametrize(("mutator", "expected_code"), BROKEN_MANIFEST_CASES)
def test_非法清单抛稳定ModelPackError(
    mutator: Callable[[dict[str, Any]], None],
    expected_code: str,
    tmp_path: Path,
) -> None:
    path = _write_manifest(tmp_path, _mutated(mutator))

    with pytest.raises(ModelPackError) as raised:
        load_manifest(path)

    error = raised.value
    assert error.code == expected_code, (
        f"清单错误码：期望 {expected_code}，实际 {error.code}（{error.message}）"
    )
    # 清单是随包资产：任何结构问题都按 500 报，不伪装成用户输入 400。
    assert error.http_status == 500
    assert error.message
    assert str(error) == error.message


@pytest.mark.parametrize(
    "payload", [[], "text", 42, None], ids=["list", "string", "int", "null"]
)
def test_清单顶层不是对象报invalid_manifest(
    payload: object, tmp_path: Path
) -> None:
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ModelPackError) as raised:
        load_manifest(path)
    assert raised.value.code == "invalid-manifest"
    assert raised.value.http_status == 500


def test_清单文件缺失报manifest_missing(tmp_path: Path) -> None:
    with pytest.raises(ModelPackError) as raised:
        load_manifest(tmp_path / "absent.json")
    assert raised.value.code == "manifest-missing"
    assert raised.value.http_status == 500
    assert "starter.json" in raised.value.message


def test_清单坏JSON报invalid_manifest(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text("{oops", encoding="utf-8")

    with pytest.raises(ModelPackError) as raised:
        load_manifest(path)
    assert raised.value.code == "invalid-manifest"
    assert "JSON" in raised.value.message


def test_清单非UTF8报manifest_unreadable(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_bytes(b"\xff\xfe{\x00")

    with pytest.raises(ModelPackError) as raised:
        load_manifest(path)
    assert raised.value.code == "manifest-unreadable"
    assert raised.value.http_status == 500


def test_清单路径是目录报manifest_unreadable(tmp_path: Path) -> None:
    directory = tmp_path / "manifest-dir"
    directory.mkdir()

    with pytest.raises(ModelPackError) as raised:
        load_manifest(directory)
    assert raised.value.code == "manifest-unreadable"
    assert raised.value.http_status == 500


def test_label缺省回落id_空白label拒绝(tmp_path: Path) -> None:
    payload = _manifest_payload()
    payload["packs"][0].pop("label")
    payload["packs"][1]["label"] = "  视频  "
    manifest = load_manifest(_write_manifest(tmp_path, payload))
    assert manifest.packs[0].label == "image"
    assert manifest.packs[1].label == "视频"

    broken = _manifest_payload()
    broken["packs"][0]["label"] = "   "
    with pytest.raises(ModelPackError) as raised:
        load_manifest(_write_manifest(tmp_path, broken, name="broken.json"))
    assert raised.value.code == "invalid-manifest"


def test_清单文本字段两侧空白被strip后使用(tmp_path: Path) -> None:
    """`_require_text` 先 strip 再校验：两侧空白不是绕过，而是被规范化掉。"""
    payload = _manifest_payload()
    payload["packs"][0]["id"] = " image "
    payload["packs"][0]["files"][0]["file"] = "  image-a.safetensors  "

    manifest = load_manifest(_write_manifest(tmp_path, payload))
    assert manifest.packs[0].id == "image"
    assert manifest.packs[0].files[0].file == "image-a.safetensors"



def test_select_packs按请求顺序去重_未知包与空数组稳定拒绝() -> None:
    manifest = load_manifest(STARTER_MANIFEST_PATH)

    assert [pack.id for pack in manifest.select_packs(None)] == [
        "image",
        "flux3-klein",
        "video",
        "h3-t2v",
        "layered",
        "upscale",
        "sdxl-inpaint",
        "flashvsr",
    ]
    assert [
        pack.id
        for pack in manifest.select_packs(("video", "flux3-klein", "image", "video"))
    ] == ["video", "flux3-klein", "image"]
    assert [pack.id for pack in manifest.select_packs(("flux3-klein",))] == [
        "flux3-klein"
    ]
    assert [pack.id for pack in manifest.select_packs(("h3-t2v",))] == ["h3-t2v"]

    for pack_ids, expected_code in (
        (("audio",), "unknown-pack"),
        ((), "invalid-packs"),
        ("image", "invalid-packs"),
        (("image", "  "), "invalid-packs"),
    ):
        with pytest.raises(ModelPackError) as raised:
            manifest.select_packs(pack_ids)  # type: ignore[arg-type]
        assert raised.value.code == expected_code


# ---------- 3. 状态机：missing → downloading → installed/failed ----------


def test_未安装状态missing且快照形状与设计一致(tmp_path: Path) -> None:
    manager, downloader = _manager(tmp_path)

    snapshot = manager.status()

    assert set(snapshot) == SNAPSHOT_KEYS
    assert snapshot["schemaVersion"] == 1
    assert snapshot["state"] == MODEL_STATE_MISSING
    assert [pack["id"] for pack in snapshot["packs"]] == ["image", "video"]
    for pack in snapshot["packs"]:
        assert set(pack) == PACK_KEYS
        assert pack["installed"] is False
        for item in pack["files"]:
            assert set(item) == FILE_KEYS
            assert item["installed"] is False
            assert item["bytesOnDisk"] is None
            assert item["partialBytes"] == 0
            assert item["error"] is None
            assert item["sha256"] is None
            # 状态口不回传 URL（清单以后可能放签名地址）。
            assert "url" not in item
    assert snapshot["totalBytes"] == 18
    assert snapshot["installedBytes"] == 0
    assert snapshot["missingBytes"] == 18
    assert snapshot["operation"] is None
    assert snapshot["error"] is None
    assert isinstance(snapshot["updatedAt"], float)
    # GET 是只读快照：不得顺手建出模型目录。
    assert not (tmp_path / "models").exists()
    assert downloader.calls == []


def test_跨包共享件状态口按落点去重且只下载一次(tmp_path: Path) -> None:
    payload = _manifest_payload()
    payload["packs"][0]["files"].append(dict(_video_a()))
    manager, downloader = _manager(
        tmp_path, manifest_path=_write_manifest(tmp_path, payload)
    )

    snapshot = manager.status()
    image, video = snapshot["packs"]
    # 包级：image 3 件 18 B（含共享件）、video 1 件 6 B。
    assert (image["fileCount"], image["totalBytes"]) == (3, 18)
    assert (video["fileCount"], video["totalBytes"]) == (1, 6)
    # 全局：共享件只算一次 ⇒ 18 B，不是 24 B。
    assert snapshot["totalBytes"] == 18
    assert snapshot["missingBytes"] == 18

    manager.install()
    snapshot = manager.wait(5)
    assert snapshot["state"] == MODEL_STATE_INSTALLED
    assert snapshot["installedBytes"] == 18
    assert snapshot["missingBytes"] == 0
    # 共享落点只下一次；operation 的件数/字节也按去重后的 3 件算。
    assert downloader.calls == [
        "image-a.safetensors",
        "image-b.safetensors",
        "video-a.safetensors",
    ]
    operation = snapshot["operation"]
    assert operation is not None
    assert operation["filesTotal"] == 3
    assert operation["bytesTotal"] == 18
    assert operation["bytesDone"] == 18
    manager.shutdown()


def test_下载中状态downloading且operation进度可见(tmp_path: Path) -> None:
    downloader = _FakeDownloader(block_first=True)
    manager, _ = _manager(tmp_path, downloader=downloader)

    try:
        operation_id = manager.install()
        snapshot = manager.status()

        assert is_operation_id(operation_id)
        assert snapshot["state"] == MODEL_STATE_DOWNLOADING
        operation = snapshot["operation"]
        assert operation is not None and set(operation) == OPERATION_KEYS
        assert operation["operationId"] == operation_id
        assert operation["kind"] == MODEL_PACK_OPERATION_KIND
        assert operation["phase"] == MODEL_PHASE_DOWNLOADING
        assert operation["progress"] == 0.0
        assert operation["packs"] == ["image", "video"]
        assert operation["filesTotal"] == 3
        assert operation["bytesTotal"] == 18
        assert operation["filesDone"] == 0
        assert operation["bytesDone"] == 0
        # 线程可能尚未调度到 currentFile 那一行；两种都可接受。
        assert operation["currentFile"] in (
            None,
            "diffusion_models/image-a.safetensors",
        )
        assert operation["finishedAt"] is None
        assert operation["error"] is None
        assert snapshot["installedBytes"] == 0
    finally:
        downloader.gate.set()

    snapshot = manager.wait(5)
    manager.shutdown()
    assert snapshot["state"] == MODEL_STATE_INSTALLED


def test_安装完成installed且文件与operation收口(tmp_path: Path) -> None:
    downloader = _FakeDownloader()
    manager, _ = _manager(tmp_path, downloader=downloader)

    operation_id = manager.install()
    assert operation_id == "op-1"
    snapshot = manager.wait(5)

    assert snapshot["state"] == MODEL_STATE_INSTALLED
    assert snapshot["installedBytes"] == 18
    assert snapshot["missingBytes"] == 0
    assert snapshot["error"] is None
    operation = snapshot["operation"]
    assert operation is not None
    assert operation["operationId"] == operation_id
    assert operation["phase"] == MODEL_PHASE_READY
    assert operation["progress"] == 1.0
    assert operation["filesDone"] == operation["filesTotal"] == 3
    assert operation["bytesDone"] == operation["bytesTotal"] == 18
    assert operation["currentFile"] is None
    assert operation["finishedAt"] is not None
    assert operation["error"] is None

    assert downloader.calls == [
        "image-a.safetensors",
        "image-b.safetensors",
        "video-a.safetensors",
    ]
    assert downloader.progress == [8, 4, 6]
    for relative_path, expected_size in (
        ("diffusion_models/image-a.safetensors", 8),
        ("loras/image-b.safetensors", 4),
        ("vae/video-a.safetensors", 6),
    ):
        target = tmp_path / "models" / relative_path
        assert target.is_file()
        assert target.stat().st_size == expected_size
        assert not target.with_name(target.name + ".part").exists()
    for pack in snapshot["packs"]:
        assert pack["installed"] is True
        assert all(item["installed"] is True for item in pack["files"])

    # 已全部装好：install 返回幂等哨兵，不再调用下载器。
    calls_before = list(downloader.calls)
    assert manager.install() == ACTION_ALREADY_INSTALLED
    assert downloader.calls == calls_before
    manager.shutdown()


def test_同一包集合重复install返回同一operationId_其他集合409(
    tmp_path: Path,
) -> None:
    downloader = _FakeDownloader(block_first=True)
    manager, _ = _manager(tmp_path, downloader=downloader)

    try:
        first = manager.install()
        assert manager.install() == first  # 同一集合：幂等
        with pytest.raises(ModelPackError) as raised:
            manager.install(("video",))
        assert raised.value.code == "operation-in-progress"
        assert raised.value.http_status == 409
        assert raised.value.retryable is True
    finally:
        downloader.gate.set()

    assert manager.wait(5)["state"] == MODEL_STATE_INSTALLED
    manager.shutdown()


def test_同集合换顺序仍幂等返回同一operationId(tmp_path: Path) -> None:
    """契约：同一 **pack 集合**（去重、不比顺序）的重复请求返回同一 operationId。

    实现用 `frozenset` 比较请求集合与活跃 operation 的包集合。顺序不同 ⇒ 同一请求，
    返回同一 operation（不是 409）。下载顺序仍以**首次**请求为准。
    """
    downloader = _FakeDownloader(block_first=True)
    manager, _ = _manager(tmp_path, downloader=downloader)

    try:
        first = manager.install(("image", "video"))
        assert manager.install(("video", "image")) == first
        # 去重后仍是同一集合（重复项不比「多」）。
        assert manager.install(("video", "image", "video")) == first
        snapshot = manager.status()
        operation = snapshot["operation"]
        assert operation is not None
        # 首次请求的顺序被保留，换顺序的重复请求不会改写在跑 operation。
        assert operation["packs"] == ["image", "video"]
    finally:
        downloader.gate.set()
        manager.wait(5)
        manager.shutdown()


def test_选包安装后状态partial且逐包幂等(tmp_path: Path) -> None:
    downloader = _FakeDownloader()
    manager, _ = _manager(tmp_path, downloader=downloader)

    first = manager.install(("image",))
    snapshot = manager.wait(5)
    assert snapshot["state"] == MODEL_STATE_PARTIAL
    image, video = snapshot["packs"]
    assert image["installed"] is True
    assert image["installedBytes"] == 12
    assert video["installed"] is False
    assert video["installedBytes"] == 0
    assert snapshot["installedBytes"] == 12
    assert snapshot["missingBytes"] == 6

    assert manager.install(("image",)) == ACTION_ALREADY_INSTALLED
    second = manager.install(("video",))
    assert second != first
    snapshot = manager.wait(5)
    assert snapshot["state"] == MODEL_STATE_INSTALLED
    assert downloader.calls == [
        "image-a.safetensors",
        "image-b.safetensors",
        "video-a.safetensors",
    ]
    manager.shutdown()


def test_失败operation带code与可重试标记_再次install可成功(
    tmp_path: Path,
) -> None:
    # 第一次调用失败；重试时按清单顺序把 3 件全部写成功。
    downloader = _FakeDownloader(behaviors=["fail"])
    manager, _ = _manager(tmp_path, downloader=downloader)

    first = manager.install()
    snapshot = manager.wait(5)

    assert snapshot["state"] == MODEL_STATE_FAILED
    error = snapshot["error"]
    assert error is not None
    assert error["code"] == "download-failed"
    assert error["message"] == "网络断了"
    assert error["retryable"] is True
    assert error["phase"] == MODEL_PHASE_FAILED
    assert isinstance(error["at"], float)
    operation = snapshot["operation"]
    assert operation is not None
    assert operation["phase"] == MODEL_PHASE_FAILED
    assert operation["error"] == error
    assert operation["currentFile"] == "diffusion_models/image-a.safetensors"
    assert operation["finishedAt"] is not None
    assert snapshot["installedBytes"] == 0

    second = manager.install()
    assert second != first and second == "op-2"
    snapshot = manager.wait(5)
    assert snapshot["state"] == MODEL_STATE_INSTALLED
    assert snapshot["error"] is None
    assert snapshot["operation"] is not None
    assert snapshot["operation"]["error"] is None
    assert downloader.calls == [
        "image-a.safetensors",
        "image-a.safetensors",
        "image-b.safetensors",
        "video-a.safetensors",
    ]
    manager.shutdown()


def test_意外异常落成model_download_failed且写日志(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    downloader = _FakeDownloader(behaviors=["crash"])
    manager, _ = _manager(tmp_path, downloader=downloader)

    with caplog.at_level(logging.ERROR, logger="comfyui_backend.model_pack"):
        manager.install()
        snapshot = manager.wait(5)

    assert snapshot["state"] == MODEL_STATE_FAILED
    error = snapshot["error"]
    assert error is not None
    assert error["code"] == "model-download-failed"
    assert error["message"] == "模型包安装失败"
    assert error["retryable"] is False
    assert error["phase"] == MODEL_PHASE_FAILED
    # 线程必须收口且留日志，不许静默死掉。
    assert "模型包安装线程异常" in caplog.text
    manager.shutdown()


# ---------- 4. 持久化/恢复：磁盘重扫、半成品、损坏 ----------


def test_重启后从磁盘重建installed且不再下载(tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path)
    first, _ = _manager(tmp_path, manifest_path=manifest)
    first.install()
    assert first.wait(5)["state"] == MODEL_STATE_INSTALLED
    first.shutdown()

    # 模拟重启：同清单/同模型根，新管家；下载器一被调用就证明恢复失败。
    forbidden = _FakeDownloader(behaviors=["crash"] * 10)
    restarted = ModelPackManager(
        manifest,
        models_root=tmp_path / "models",
        download_impl=forbidden,
        operation_id_factory=lambda: "op-restart",
    )
    snapshot = restarted.status()
    assert snapshot["state"] == MODEL_STATE_INSTALLED
    assert snapshot["installedBytes"] == 18
    assert restarted.install() == ACTION_ALREADY_INSTALLED
    assert forbidden.calls == []
    restarted.shutdown()


def test_半成品part与损坏文件都被识别(tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path)
    models_root = tmp_path / "models"
    (models_root / "diffusion_models").mkdir(parents=True)
    (models_root / "diffusion_models" / "image-a.safetensors").write_bytes(
        b"x" * 8
    )
    (models_root / "loras").mkdir(parents=True)
    (models_root / "loras" / "image-b.safetensors.part").write_bytes(b"x" * 2)

    manager, _ = _manager(tmp_path, manifest_path=manifest)
    snapshot = manager.status()

    assert snapshot["state"] == MODEL_STATE_PARTIAL
    files = {
        item["file"]: item
        for pack in snapshot["packs"]
        for item in pack["files"]
    }
    assert files["image-a.safetensors"]["installed"] is True
    assert files["image-a.safetensors"]["bytesOnDisk"] == 8
    assert files["image-b.safetensors"]["installed"] is False
    assert files["image-b.safetensors"]["bytesOnDisk"] is None
    assert files["image-b.safetensors"]["partialBytes"] == 2
    assert snapshot["packs"][0]["installed"] is False
    manager.shutdown()


def test_损坏文件按字节数判未装且重新安装可修复(tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path)
    models_root = tmp_path / "models"
    (models_root / "diffusion_models").mkdir(parents=True)
    corrupted = models_root / "diffusion_models" / "image-a.safetensors"
    corrupted.write_bytes(b"bad")  # 8 B 的清单承诺，盘上只有 3 B

    manager, downloader = _manager(tmp_path, manifest_path=manifest)
    snapshot = manager.status()
    assert snapshot["state"] == MODEL_STATE_MISSING
    item = snapshot["packs"][0]["files"][0]
    assert item["installed"] is False
    assert item["bytesOnDisk"] == 3
    assert item["partialBytes"] == 0

    manager.install()
    assert manager.wait(5)["state"] == MODEL_STATE_INSTALLED
    assert corrupted.stat().st_size == 8
    assert downloader.calls[0] == "image-a.safetensors"
    manager.shutdown()


def test_模型根不可用时状态unknown且install拒绝(tmp_path: Path) -> None:
    manifest = _write_manifest(tmp_path)
    manager = ModelPackManager(
        manifest,
        models_root=Path("relative-models"),
        download_impl=_FakeDownloader(),
    )

    snapshot = manager.status()
    assert snapshot["state"] == MODEL_STATE_UNKNOWN
    assert snapshot["error"] is not None
    assert snapshot["error"]["code"] == "models-root-not-absolute"
    assert snapshot["totalBytes"] == 18
    assert snapshot["installedBytes"] is None
    assert snapshot["missingBytes"] is None
    assert all(pack["installed"] is None for pack in snapshot["packs"])
    assert all(
        item["installed"] is None
        for pack in snapshot["packs"]
        for item in pack["files"]
    )

    with pytest.raises(ModelPackError) as raised:
        manager.install()
    assert raised.value.code == "models-root-not-absolute"
    assert raised.value.http_status == 500


@pytest.mark.parametrize(
    ("name", "writer"),
    [
        ("missing", None),
        ("bad-json", lambda path: path.write_text("{oops", encoding="utf-8")),
        ("wrong-version", lambda path: path.write_text(
            json.dumps({"schemaVersion": 9, "packs": []}), encoding="utf-8"
        )),
    ],
    ids=["缺失", "坏JSON", "不支持版本"],
)
def test_清单问题在状态口落成failed_安装口同步报错(
    name: str,
    writer: Callable[[Path], object] | None,
    tmp_path: Path,
) -> None:
    manifest = tmp_path / f"{name}.json"
    if writer is not None:
        writer(manifest)
    manager = ModelPackManager(
        manifest,
        models_root=tmp_path / "models",
        download_impl=_FakeDownloader(),
    )

    snapshot = manager.status()  # 状态口不抛
    assert snapshot["state"] == MODEL_STATE_FAILED
    assert snapshot["packs"] == []
    assert snapshot["totalBytes"] is None
    assert snapshot["installedBytes"] is None
    assert snapshot["missingBytes"] is None
    assert snapshot["error"] is not None
    assert snapshot["error"]["retryable"] is False
    assert snapshot["error"]["phase"] is None

    with pytest.raises(ModelPackError) as raised:
        manager.install()
    assert raised.value.http_status == 500


# ---------- 5. 模型根/落点解析 ----------


def test_模型根优先model_paths的activeDirectory(tmp_path: Path) -> None:
    control_root = tmp_path / "control"
    control_root.mkdir()
    external = tmp_path / "external-models"
    (control_root / "model-paths.json").write_text(
        json.dumps({"schemaVersion": 1, "activeDirectory": str(external)}),
        encoding="utf-8",
    )

    resolved = resolve_models_root(control_root, tmp_path / "install")
    assert resolved == external


@pytest.mark.parametrize(
    ("payload", "use_file"),
    [
        (None, False),
        ("{oops", True),
        (json.dumps([]), True),
        (json.dumps({"activeDirectory": "relative/models"}), True),
        (json.dumps({"activeDirectory": "  "}), True),
    ],
    ids=["无文件", "坏JSON", "非对象", "相对路径", "空白值"],
)
def test_模型根回落install根的userdata_models(
    payload: str | None, use_file: bool, tmp_path: Path
) -> None:
    control_root = tmp_path / "control"
    control_root.mkdir()
    if use_file and payload is not None:
        (control_root / "model-paths.json").write_text(
            payload, encoding="utf-8"
        )
    install_root = tmp_path / "install"

    assert resolve_models_root(control_root, install_root) == (
        install_root / USERDATA_SUBDIR / MODELS_DIRNAME
    )


def test_状态快照带只读modelsRoot_与下载根同值(tmp_path: Path) -> None:
    manager, _downloader = _manager(tmp_path)

    snapshot = manager.status()

    assert snapshot["modelsRoot"] == str(tmp_path / "models")


def test_默认根未建时仍是missing而不是unknown(tmp_path: Path) -> None:
    manager, _control, install = _manager_with_config_root(tmp_path)

    snapshot = manager.status()

    assert snapshot["state"] == MODEL_STATE_MISSING
    assert snapshot["modelsRoot"] == str(install / USERDATA_SUBDIR / MODELS_DIRNAME)
    assert snapshot["error"] is None


def test_显式active不存在时unknown且modelsRoot为空(tmp_path: Path) -> None:
    missing = tmp_path / "M" / "Gone"
    manager, _control, _install = _manager_with_config_root(
        tmp_path, active=str(missing)
    )

    snapshot = manager.status()

    assert snapshot["state"] == MODEL_STATE_UNKNOWN
    assert snapshot["modelsRoot"] is None
    assert snapshot["error"]["code"] == "models-root-unavailable"
    # UI 错误卡原样渲染 message：不得带绝对路径。
    assert str(missing) not in snapshot["error"]["message"]
    assert all(pack["installed"] is None for pack in snapshot["packs"])
    with pytest.raises(ModelPackError) as raised:
        manager.install()
    assert raised.value.code == "models-root-unavailable"


def test_active切换后按新根重算已装(tmp_path: Path) -> None:
    active_root = tmp_path / "M" / "Models"
    file_path = active_root / "diffusion_models" / "image-a.safetensors"
    file_path.parent.mkdir(parents=True)
    file_path.write_bytes(b"x" * 8)
    manager, control, _install = _manager_with_config_root(
        tmp_path, active=str(active_root)
    )

    snapshot = manager.status()

    assert snapshot["modelsRoot"] == str(active_root)
    # 8 B 的 image-a 已装 ⇒ 图像包部分已装；视频包未装。
    assert snapshot["state"] == MODEL_STATE_PARTIAL
    image = next(pack for pack in snapshot["packs"] if pack["id"] == "image")
    assert [item["installed"] for item in image["files"]] == [True, False]

    # 切到一个空根：同一份清单全部变 missing，且不改磁盘文件。
    empty = tmp_path / "N" / "Empty"
    empty.mkdir(parents=True)
    (control / "model-paths.json").write_text(
        json.dumps({"schemaVersion": 1, "activeDirectory": str(empty)}),
        encoding="utf-8",
    )
    switched = manager.status()
    assert switched["modelsRoot"] == str(empty)
    assert switched["state"] == MODEL_STATE_MISSING
    assert file_path.is_file()


def test_active指向文件时回退托管根计算(tmp_path: Path) -> None:
    file_path = tmp_path / "not-a-dir.txt"
    file_path.write_text("x", encoding="utf-8")
    manager, _control, install = _manager_with_config_root(
        tmp_path, active=str(file_path)
    )

    snapshot = manager.status()

    assert snapshot["modelsRoot"] == str(install / USERDATA_SUBDIR / MODELS_DIRNAME)
    assert snapshot["state"] == MODEL_STATE_MISSING


def _standalone_file(
    file_name: str = "m.safetensors", target_subdir: str = "vae"
) -> ModelPackFile:
    return ModelPackFile(
        file=file_name,
        url="https://example.invalid/m.safetensors",
        size_bytes=8,
        target_subdir=target_subdir,
        license="Apache-2.0",
    )


def test_合法落点拼在模型根下(tmp_path: Path) -> None:
    target = resolve_target_path(tmp_path / "models", _standalone_file())
    assert target == (tmp_path / "models" / "vae" / "m.safetensors").resolve()


@pytest.mark.parametrize(
    "file_name",
    ["..", "../evil", "sub/m.safetensors", "C:evil.safetensors", "m. ", "m:ads"],
    ids=["上跳", "路径分隔", "子目录", "盘符", "尾空格", "ADS"],
)
def test_非法文件名不允许落盘(file_name: str, tmp_path: Path) -> None:
    with pytest.raises(ModelPackError) as raised:
        resolve_target_path(
            tmp_path / "models", _standalone_file(file_name=file_name)
        )
    assert raised.value.code == "invalid-file-name"
    assert raised.value.http_status == 500


def test_目标子目录不在白名单不允许落盘(tmp_path: Path) -> None:
    with pytest.raises(ModelPackError) as raised:
        resolve_target_path(
            tmp_path / "models",
            _standalone_file(target_subdir="custom_nodes"),
        )
    assert raised.value.code == "invalid-target-subdir"
    assert raised.value.http_status == 500


# ---------- 6. 下载器（file://，不联网）----------


def test_file协议下载完成且无part残留(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"abcdefgh")
    spec = _spec(source, sha256=hashlib.sha256(b"abcdefgh").hexdigest())
    destination = tmp_path / "models" / "vae" / "local.bin"
    progress: list[int] = []

    result = download_model_file(
        spec,
        destination,
        progress=progress.append,
        sleep_impl=lambda _seconds: None,
    )

    assert result == destination
    assert destination.read_bytes() == b"abcdefgh"
    assert not destination.with_name("local.bin.part").exists()
    assert progress[-1] == 8


def test_目标已存在且大小对时不发请求(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"abcdefgh")
    destination = tmp_path / "models" / "vae" / "local.bin"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"abcdefgh")
    progress: list[int] = []

    def _must_not_open(_url: str, _headers: Mapping[str, str]) -> object:
        raise AssertionError("目标已完整，不应发下载请求")

    result = download_model_file(
        _spec(source),
        destination,
        opener=_must_not_open,  # type: ignore[arg-type]
        progress=progress.append,
    )
    assert result == destination
    assert progress == [8]


def test_sha不匹配删除坏分片并可重试(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"abcdefgh")
    spec = _spec(source, sha256="0" * 64)
    destination = tmp_path / "models" / "vae" / "local.bin"

    with pytest.raises(ModelPackError) as raised:
        download_model_file(
            spec,
            destination,
            max_attempts=2,
            sleep_impl=lambda _seconds: None,
        )

    assert raised.value.code == "sha256-mismatch"
    assert raised.value.retryable is False
    assert not destination.exists()
    assert not destination.with_name("local.bin.part").exists()


def test_短分片保留供续传(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"abc")  # 清单承诺 5 B，源只有 3 B
    destination = tmp_path / "models" / "vae" / "local.bin"
    part = destination.with_name("local.bin.part")

    with pytest.raises(ModelPackError) as raised:
        download_model_file(
            _spec(source, size_bytes=5),
            destination,
            max_attempts=1,
            sleep_impl=lambda _seconds: None,
        )

    assert raised.value.code == "size-mismatch"
    assert raised.value.retryable is True
    assert not destination.exists()
    assert part.is_file()
    assert part.stat().st_size == 3


def test_进度回调抛错不打断下载(tmp_path: Path) -> None:
    source = tmp_path / "source.bin"
    source.write_bytes(b"abcdefgh")
    destination = tmp_path / "models" / "vae" / "local.bin"

    def _bad_progress(_written: int) -> None:
        raise RuntimeError("ui gone")

    result = download_model_file(
        _spec(source),
        destination,
        progress=_bad_progress,
        sleep_impl=lambda _seconds: None,
    )
    assert result == destination
    assert destination.read_bytes() == b"abcdefgh"


# ---------- 7. 取消：活跃 operation 中断、收口与重装 ----------


def test_取消活跃operation返回其id_重复取消与无活跃返回哨兵(
    tmp_path: Path,
) -> None:
    """`cancel()` 首次取消返回活跃 operationId；重复取消/无活跃回稳定哨兵。"""
    downloader = _FakeDownloader(block_first=True)
    manager, _ = _manager(tmp_path, downloader=downloader)

    assert manager.cancel() == ACTION_NOT_RUNNING
    operation_id = manager.install()
    try:
        assert manager.cancel() == operation_id
        assert manager.cancel() == ACTION_ALREADY_CANCELLING
    finally:
        downloader.gate.set()

    snapshot = manager.wait(5)
    manager.shutdown()
    assert snapshot["state"] == MODEL_STATE_CANCELLED


def test_取消后operation收口cancelled且清理当前part(tmp_path: Path) -> None:
    """取消语义：worker 在块间停下，删当前 `.part`，operation 落成 cancelled。

    取消不是失败：错误体 `code=cancelled`、`retryable=False`、`phase=cancelled`。
    """
    gate = threading.Event()

    def _write_part_then_block(
        model_file: ModelPackFile,
        destination: str | Path,
        progress: Callable[[int], None] | None,
    ) -> Path:
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.with_name(f"{target.name}.part").write_bytes(b"x" * 2)
        assert gate.wait(5), "测试未放行下载"
        return target

    downloader = _FakeDownloader(behaviors=[_write_part_then_block])
    manager, _ = _manager(tmp_path, downloader=downloader)

    operation_id = manager.install()
    assert manager.cancel() == operation_id
    gate.set()
    snapshot = manager.wait(5)

    assert snapshot["state"] == MODEL_STATE_CANCELLED
    operation = snapshot["operation"]
    assert operation is not None
    assert operation["phase"] == MODEL_PHASE_CANCELLED
    assert operation["finishedAt"] is not None
    error = operation["error"]
    assert error is not None
    assert error["code"] == "cancelled"
    assert error["retryable"] is False
    assert error["phase"] == MODEL_PHASE_CANCELLED
    # 当前分片被清掉；已提交的终态文件不动（本件 fake 没写终态文件）。
    part = tmp_path / "models" / "diffusion_models" / "image-a.safetensors.part"
    assert not part.exists()
    manager.shutdown()


def test_安装完成后取消返回无活跃哨兵(tmp_path: Path) -> None:
    manager, _ = _manager(tmp_path)

    manager.install()
    assert manager.wait(5)["state"] == MODEL_STATE_INSTALLED
    assert manager.cancel() == ACTION_NOT_RUNNING
    manager.shutdown()


def test_取消后可以重新install并最终装好(tmp_path: Path) -> None:
    """取消不是终局：operation 收口后可再发 install，新 operation 继续把缺件下完。"""
    downloader = _FakeDownloader(block_first=True)
    manager, _ = _manager(tmp_path, downloader=downloader)

    first = manager.install()
    manager.cancel()
    downloader.gate.set()
    assert manager.wait(5)["state"] == MODEL_STATE_CANCELLED

    second = manager.install()
    assert second != first
    assert manager.wait(5)["state"] == MODEL_STATE_INSTALLED
    manager.shutdown()

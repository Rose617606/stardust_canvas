"""SDXL 扩图改走 diffusers 四分件加载（SDXL-S 切片）。

## 为什么

SDXL 走**官方 diffusers 分件**（ModelScope
`AI-ModelScope/stable-diffusion-xl-1.0-inpainting-0.1`），不再现场把四件
合并成单文件 checkpoint（离线合并脚本与测试已退役）。
工作流随之从 `CheckpointLoaderSimple`（单文件）改成 ComfyUI 0.42.1 原生的
`UNETLoader` ＋ `DualCLIPLoader(type=sdxl)` ＋ `VAELoader` 三件套。

## 这份测试咬什么

1. 工作流里**一个 `CheckpointLoaderSimple` 都不许剩**，三个新加载器各一件；
2. 三个加载器里的模型名必须与 `starter.json` 的 `sdxl-inpaint` 包**完全一致**
   ——名字错一个字真机就报模型缺失，而静态测试看不出来；
3. `DualCLIPLoader.type` 必须是 `sdxl`（写错成 `sd` / `sdxl-base` 会静默加载错编码器，
   出图不是坏就是全黑）；
4. MODEL/CLIP/VAE 三路必须分别接到三个加载器上，不许有悬空引用。

## 字节数出处

`sizeBytes` 是 **Content-Range 总长**（ModelScope resolve 口
对 HEAD 不回 Content-Length，用 1 字节 range 请求拿 `Content-Range: bytes 0-0/<总长>`），
未下载任何权重。hf-mirror 同路径交叉核对（`X-Linked-Size`）见回执。
sha256 留空，由测试机下载后回填（本机不落权重）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from comfyui_backend.model_pack import ModelPack, load_manifest

from tests.comfyui_backend.test_workflow_model_manifest import WHITELISTED_MODELS

_REPOSITORY_ROOT: Final = Path(__file__).resolve().parents[2]
_WORKFLOW_PATH: Final = (
    _REPOSITORY_ROOT / "comfyui-workflows" / "sdxl_inpaint_outpaint.json"
)
_STARTER_PATH: Final = _REPOSITORY_ROOT / "packaging" / "model-packs" / "starter.json"

PACK_ID: Final = "sdxl-inpaint"
PACK_LICENSE: Final = "CreativeML OpenRAIL++-M"
MODELSCOPE_BASE: Final = (
    "https://modelscope.cn/models/AI-ModelScope/"
    "stable-diffusion-xl-1.0-inpainting-0.1/resolve/master/"
)

UNET_FILE: Final = "sd_xl_inpaint_unet_fp16.safetensors"
VAE_FILE: Final = "sd_xl_inpaint_vae_fp16.safetensors"
CLIP_L_FILE: Final = "sd_xl_clip_l_fp16.safetensors"
CLIP_G_FILE: Final = "sd_xl_clip_g_fp16.safetensors"

# 文件名 → (落点子目录, ModelScope 仓内路径, 字节数)
EXPECTED_PACK_FILES: Final = {
    UNET_FILE: (
        "diffusion_models",
        "unet/diffusion_pytorch_model.fp16.safetensors",
        5_135_178_560,
    ),
    VAE_FILE: ("vae", "vae/diffusion_pytorch_model.fp16.safetensors", 167_335_338),
    CLIP_L_FILE: (
        "text_encoders",
        "text_encoder/model.fp16.safetensors",
        246_144_867,
    ),
    CLIP_G_FILE: (
        "text_encoders",
        "text_encoder_2/model.fp16.safetensors",
        1_389_382_884,
    ),
}

LOADER_CLASS_TYPES: Final = ("UNETLoader", "DualCLIPLoader", "VAELoader")


def _workflow_api() -> dict[str, Any]:
    return json.loads(_WORKFLOW_PATH.read_text(encoding="utf-8"))


def _nodes_of(api: dict[str, Any], class_type: str) -> dict[str, dict[str, Any]]:
    return {
        node_id: node
        for node_id, node in api.items()
        if isinstance(node, dict) and node.get("class_type") == class_type
    }


def _single_node(api: dict[str, Any], class_type: str) -> dict[str, Any]:
    nodes = _nodes_of(api, class_type)
    assert len(nodes) == 1, (
        f"{class_type} 必须恰好一件，实际 {len(nodes)} 件：{sorted(nodes)}"
    )
    return next(iter(nodes.values()))


def _sdxl_pack() -> ModelPack:
    manifest = load_manifest(_STARTER_PATH)
    packs = [pack for pack in manifest.packs if pack.id == PACK_ID]
    assert len(packs) == 1, (
        f"starter.json 必须恰好有一个 {PACK_ID!r} 包，实际 {len(packs)} 个；"
        f"现有包：{[pack.id for pack in manifest.packs]}"
    )
    return packs[0]


def test_工作流不再使用单文件CheckpointLoader() -> None:
    api = _workflow_api()
    class_types = [
        node.get("class_type")
        for node in api.values()
        if isinstance(node, dict)
    ]
    assert "CheckpointLoaderSimple" not in class_types, (
        "SDXL 已改走 diffusers 四分件，工作流里不许再有 CheckpointLoaderSimple："
        f"{sorted(set(class_types))}"
    )
    for class_type in LOADER_CLASS_TYPES:
        _single_node(api, class_type)


def test_三个加载器的模型名与starter包逐字一致() -> None:
    api = _workflow_api()
    pack_files = {item.file for item in _sdxl_pack().files}

    unet = _single_node(api, "UNETLoader")
    assert unet["inputs"]["unet_name"] == UNET_FILE
    assert unet["inputs"]["weight_dtype"] == "default", (
        "fp16 分件走 weight_dtype=default；显式写 fp8 之类会静默降精度"
    )

    clip = _single_node(api, "DualCLIPLoader")
    assert clip["inputs"]["clip_name1"] == CLIP_L_FILE
    assert clip["inputs"]["clip_name2"] == CLIP_G_FILE

    vae = _single_node(api, "VAELoader")
    assert vae["inputs"]["vae_name"] == VAE_FILE

    referenced = {
        unet["inputs"]["unet_name"],
        clip["inputs"]["clip_name1"],
        clip["inputs"]["clip_name2"],
        vae["inputs"]["vae_name"],
    }
    assert referenced <= pack_files, (
        "工作流里的模型名不全在 starter 的 sdxl-inpaint 包内："
        f"缺 {sorted(referenced - pack_files)}"
    )


def test_DualCLIPLoader类型必须是sdxl() -> None:
    clip = _single_node(_workflow_api(), "DualCLIPLoader")
    assert clip["inputs"]["type"] == "sdxl", (
        "DualCLIPLoader.type 必须是 'sdxl'：写错会选到别的 CLIP 配置，"
        f"真机静默出坏图。实际 {clip['inputs']['type']!r}"
    )


def test_MODEL_CLIP_VAE三路各自接到对应加载器() -> None:
    """CheckpointLoaderSimple 拆开后的接线：不许留悬空引用或接错位。"""
    api = _workflow_api()
    unet_id = next(iter(_nodes_of(api, "UNETLoader")))
    clip_id = next(iter(_nodes_of(api, "DualCLIPLoader")))
    vae_id = next(iter(_nodes_of(api, "VAELoader")))

    assert api["sampler"]["inputs"]["model"] == [unet_id, 0]
    assert api["pos"]["inputs"]["clip"] == [clip_id, 0]
    assert api["neg"]["inputs"]["clip"] == [clip_id, 0]
    assert api["conditioning"]["inputs"]["vae"] == [vae_id, 0]
    assert api["decode"]["inputs"]["vae"] == [vae_id, 0]

    # 所有连线目标必须真实存在（拆节点最容易留下指向已删节点的引用）。
    dangling: list[str] = []
    for node_id, node in api.items():
        if not isinstance(node, dict):
            continue
        for input_name, value in node.get("inputs", {}).items():
            if (
                isinstance(value, list)
                and len(value) == 2
                and isinstance(value[0], str)
                and value[0] not in api
            ):
                dangling.append(f"{node_id}.{input_name} -> {value[0]}")
    assert not dangling, "工作流里有指向不存在节点的连线：\n  " + "\n  ".join(dangling)


def test_starter新增sdxl四分件包且落点与源路径正确() -> None:
    pack = _sdxl_pack()
    assert pack.kind == "image"
    assert len(pack.files) == 4, (
        f"{PACK_ID} 必须四件（UNET/VAE/CLIP-L/CLIP-G），实际 {len(pack.files)}"
    )
    assert {item.file for item in pack.files} == set(EXPECTED_PACK_FILES)

    for item in pack.files:
        subdir, remote_path, size_bytes = EXPECTED_PACK_FILES[item.file]
        assert item.target_subdir == subdir, f"{item.file} 落点目录错"
        assert item.relative_path == f"{subdir}/{item.file}"
        assert item.url == MODELSCOPE_BASE + remote_path, (
            f"{item.file} 的 URL 不是 ModelScope 官方 diffusers 路径：{item.url}"
        )
        assert item.size_bytes == size_bytes, (
            f"{item.file} 的 sizeBytes 必须与实测一致："
            f"期望 {size_bytes}，实际 {item.size_bytes}"
        )
        assert item.license == PACK_LICENSE
        assert item.sha256 is None, "本机不下载权重，sha256 留空由测试机回填"


def test_SDXL名字在包内且白名单无SDXL残留() -> None:
    pack_files = {item.file for item in _sdxl_pack().files}
    sdxl_whitelisted = [
        entry.name
        for entry in WHITELISTED_MODELS
        if "sd_xl" in entry.name.lower()
    ]
    assert not sdxl_whitelisted, (
        "SDXL 已入 starter 包，白名单里不许再有它的条目："
        f"{sdxl_whitelisted}"
    )
    assert {UNET_FILE, VAE_FILE, CLIP_L_FILE, CLIP_G_FILE} <= pack_files

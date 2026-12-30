r"""SDXL 1.0 Inpainting 扩图工作流对的静态契约。

## 判据出处（源码是唯一事实）

- 权重四件：官方 diffusers fp16 分发（`UNETLoader` ＋
  `DualCLIPLoader(type=sdxl)` ＋ `VAELoader`），不现场合成单文件 checkpoint；
- ComfyUI **v0.42.1 原生节点**实读（`https://cdn.jsdelivr.net/gh/comfyanonymous/ComfyUI@v0.42.1/`）：
  - `nodes.py` 的 `ImagePadForOutpaint`：输入 `image/left/top/right/bottom/feathering`，
    输出 `IMAGE, MASK`；扩区掩码＝1、源区掩码＝0，**源区像素按原值复制**；
  - `nodes.py` 的 `InpaintModelConditioning`：输入 `positive/negative/vae/pixels/mask/noise_mask`，
    输出 `positive/negative/latent`；把像素裁到 8 的倍数（居中偏移）；
  - `comfy_extras/nodes_mask.py` 的 `ImageCompositeMasked`（同文件 `composite()`）：
    **输出保持 `destination` 尺寸**，`source` 的左上角贴到 `(x, y)`；有 `mask` 时
    掩码按 **source** 尺寸插值（不是 destination 尺寸）；
  - `nodes.py` 的 `UNETLoader`：输出 `MODEL`；`DualCLIPLoader`：输出 `CLIP`
    （`type` 取 `sdxl`）；`VAELoader`：输出 `VAE`。

## 为什么回贴是「destination=解码图、source=原图」

写成 `destination=原图, source=解码图` 时，按 0.42.1 的 `composite()` 实读，
输出会**保持原图尺寸**（扩出来的边被裁掉），而且掩码按 source 尺寸插值后贴不全
源区——既不是扩图，也保不住「源区像素逐像素不变」。
把两者对调（destination=解码图、source=原图、x/y=left/top）才同时满足：
输出＝扩边尺寸；源区像素逐像素来自原图。本文件把这条结构判据钉死。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engines.workflow_library import WorkflowLibrary

WORKFLOW_ID = "sdxl_inpaint_outpaint"
WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"
STARTER_PATH = (
    Path(__file__).resolve().parents[2] / "packaging" / "model-packs" / "starter.json"
)
SDXL_PACK_ID = "sdxl-inpaint"

# 官方 diffusers fp16 四分件（starter 同一份名单；工作流引用必须与它完全一致）。
UNET_NAME = "sd_xl_inpaint_unet_fp16.safetensors"
VAE_NAME = "sd_xl_inpaint_vae_fp16.safetensors"
CLIP_L_NAME = "sd_xl_clip_l_fp16.safetensors"
CLIP_G_NAME = "sd_xl_clip_g_fp16.safetensors"

# 0.42.1 原生节点白名单：本工作流**只许**用这些（不新增自定义节点，不引 GPL）。
# 证据见模块头；`PrimitiveStringMultiline` / `PrimitiveFloat` 是同版本原生的
# 参数占位节点（既有货单同款，0.42.1 树内存在）。
NATIVE_NODE_CLASS_TYPES: dict[str, str] = {
    "LoadImage": "nodes.py: class LoadImage",
    "UNETLoader": "nodes.py: class UNETLoader",
    "DualCLIPLoader": "nodes.py: class DualCLIPLoader",
    "VAELoader": "nodes.py: class VAELoader",
    "CLIPTextEncode": "nodes.py: class CLIPTextEncode",
    "ImagePadForOutpaint": "nodes.py: class ImagePadForOutpaint",
    "InpaintModelConditioning": "nodes.py: class InpaintModelConditioning",
    "KSampler": "nodes.py: class KSampler",
    "VAEDecode": "nodes.py: class VAEDecode",
    "ImageCompositeMasked": "comfy_extras/nodes_mask.py: class ImageCompositeMasked",
    "SaveImage": "nodes.py: class SaveImage",
    "PrimitiveStringMultiline": "comfy_extras/nodes_primitive.py: node_id PrimitiveStringMultiline",
    "PrimitiveFloat": "comfy_extras/nodes_primitive.py: node_id PrimitiveFloat",
}

# 固定扩边量（像素）：左右各 256，上下不动。8 的倍数——`InpaintModelConditioning`
# 会把像素居中裁到 8 的倍数，源图/扩边不是 8 的倍数时回贴会差 ≤3px（此边界尚未验证）。
PAD_LEFT = 256
PAD_TOP = 0
PAD_RIGHT = 256
PAD_BOTTOM = 0
PAD_FEATHERING = 0


def _load_api() -> dict[str, Any]:
    path = WORKFLOW_DIR / f"{WORKFLOW_ID}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_manifest() -> dict[str, Any]:
    path = WORKFLOW_DIR / f"{WORKFLOW_ID}.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _link(node: dict[str, Any], input_name: str) -> list[Any]:
    return node["inputs"][input_name]


def _starter_sdxl_pack_files() -> set[str]:
    """starter 里 `sdxl-inpaint` 包的文件名集合（工作流引用必须与它完全一致）。"""
    manifest = json.loads(STARTER_PATH.read_text(encoding="utf-8"))
    packs = [pack for pack in manifest["packs"] if pack["id"] == SDXL_PACK_ID]
    assert len(packs) == 1, (
        f"starter.json 必须恰好有一个 {SDXL_PACK_ID!r} 包，实际 {len(packs)} 个"
    )
    return {item["file"] for item in packs[0]["files"]}


def test_工作流与货单成对存在且能被工作流库加载() -> None:
    """`<id>.json` ＋ `<id>.manifest.json` 都能被 `WorkflowLibrary.load()` 真读出来。"""
    workflow = WorkflowLibrary(root=WORKFLOW_DIR).load(WORKFLOW_ID)
    assert workflow.manifest is not None
    assert workflow.manifest.media_type == "image"
    assert "扩图" in (workflow.manifest.title or "")


def test_节点类全部落在_0_42_1_原生白名单内() -> None:
    """不启动 ComfyUI 的静态校验：任何自定义节点／写错类名都当场红。"""
    api = _load_api()
    used = {
        node_id: node["class_type"]
        for node_id, node in api.items()
        if isinstance(node, dict)
    }
    assert used, "工作流里一个节点都没有"
    unknown = {
        node_id: class_type
        for node_id, class_type in used.items()
        if class_type not in NATIVE_NODE_CLASS_TYPES
    }
    assert not unknown, (
        f"出现 0.42.1 原生白名单之外的节点：{unknown}——"
        "扩图主选必须只用原生节点（选型文 §2「不新增自定义节点」）"
    )


def test_链路按选型文4_2接线() -> None:
    """LoadImage → pad → InpaintModelConditioning → KSampler → VAEDecode → 回贴 → Save。"""
    api = _load_api()
    pad = api["pad"]
    assert pad["class_type"] == "ImagePadForOutpaint"
    assert _link(pad, "image") == ["load_source", 0]
    assert pad["inputs"]["left"] == PAD_LEFT
    assert pad["inputs"]["top"] == PAD_TOP
    assert pad["inputs"]["right"] == PAD_RIGHT
    assert pad["inputs"]["bottom"] == PAD_BOTTOM
    assert pad["inputs"]["feathering"] == PAD_FEATHERING

    conditioning = api["conditioning"]
    assert conditioning["class_type"] == "InpaintModelConditioning"
    assert _link(conditioning, "positive") == ["pos", 0]
    assert _link(conditioning, "negative") == ["neg", 0]
    assert _link(conditioning, "vae") == ["vae", 0]
    assert _link(conditioning, "pixels") == ["pad", 0]
    assert _link(conditioning, "mask") == ["pad", 1]
    assert conditioning["inputs"]["noise_mask"] is True

    sampler = api["sampler"]
    assert sampler["class_type"] == "KSampler"
    assert _link(sampler, "model") == ["unet", 0]
    assert _link(sampler, "positive") == ["conditioning", 0]
    assert _link(sampler, "negative") == ["conditioning", 1]
    assert _link(sampler, "latent_image") == ["conditioning", 2]
    # denoise 1.0＋noise_mask=true：扩区从零生成、源区每步被 noise_mask 锁回原 latent。
    assert sampler["inputs"]["denoise"] == 1.0

    decode = api["decode"]
    assert decode["class_type"] == "VAEDecode"
    assert _link(decode, "samples") == ["sampler", 0]
    assert _link(decode, "vae") == ["vae", 0]

    save = api["save"]
    assert save["class_type"] == "SaveImage"
    assert _link(save, "images") == ["composite", 0]

    assert api["pos"]["class_type"] == "CLIPTextEncode"
    assert api["neg"]["class_type"] == "CLIPTextEncode"
    assert _link(api["pos"], "clip") == ["clip", 0]
    assert _link(api["neg"], "clip") == ["clip", 0]
    assert api["pos"]["inputs"]["text"].strip() != ""
    assert api["neg"]["inputs"]["text"].strip() != ""


def test_源区像素逐像素不变_回贴结构判据() -> None:
    """回贴必须「解码图在外、原图在内、偏移＝扩边量、不缩放」。

    - `destination=decode`：输出保持**扩边后的**尺寸（`composite()` 保留 destination 尺寸）；
    - `source=load_source`：源区像素逐像素来自原图；
    - `x/y = pad.left/pad.top`：几何对齐；
    - `resize_source=false`：缩放会改动源区像素，禁止；
    - **不带 mask**：0.42.1 的 `composite()` 会把 mask 插值成 **source 尺寸**，
      传入按扩边尺寸生成的 `pad` 掩码等于把「原图区域」缩小再贴——源区会被解码图
      渗入，不再是逐像素不变。无 mask 时 `composite()` 用全 1 掩码，整块原图按原值贴上。
    """
    api = _load_api()
    composite = api["composite"]
    assert composite["class_type"] == "ImageCompositeMasked"
    assert _link(composite, "destination") == ["decode", 0]
    assert _link(composite, "source") == ["load_source", 0]
    assert composite["inputs"]["x"] == PAD_LEFT
    assert composite["inputs"]["y"] == PAD_TOP
    assert composite["inputs"]["x"] == api["pad"]["inputs"]["left"]
    assert composite["inputs"]["y"] == api["pad"]["inputs"]["top"]
    assert composite["inputs"]["resize_source"] is False
    assert "mask" not in composite["inputs"], (
        "回贴不许带 mask：`composite()` 按 source 尺寸插值掩码，"
        "扩边尺寸的 pad 掩码会被缩到原图尺寸，源区就不再是逐像素不变"
    )


def test_扩边量都是8的倍数_源图尺寸前提写进说明() -> None:
    """`InpaintModelConditioning` 把像素居中裁到 8 的倍数——扩边量错位会让回贴偏移。"""
    api = _load_api()
    for name in ("left", "top", "right", "bottom"):
        assert api["pad"]["inputs"][name] % 8 == 0, (
            f"pad.{name}={api['pad']['inputs'][name]} 不是 8 的倍数："
            "InpaintModelConditioning 会居中裁剪，回贴会错位"
        )
    title = api["pad"]["_meta"]["title"]
    assert "8" in title, f"pad 的标题要把「源图宽高需为 8 的倍数」这个前提写出来：{title!r}"


def test_四分件加载器各一件_模型名与starter逐字一致() -> None:
    """官方 diffusers 四分件：UNET／CLIP-L／CLIP-G／VAE 各走原生加载器，不吃单文件。"""
    api = _load_api()
    class_types = [
        node["class_type"] for node in api.values() if isinstance(node, dict)
    ]
    assert "CheckpointLoaderSimple" not in class_types, (
        "SDXL 已改走 diffusers 四分件，工作流里不许再有单文件 checkpoint："
        f"{sorted(set(class_types))}"
    )
    for class_type in ("UNETLoader", "DualCLIPLoader", "VAELoader"):
        count = class_types.count(class_type)
        assert count == 1, f"{class_type} 必须恰好一件，实际 {count} 件"

    unet = api["unet"]
    assert unet["class_type"] == "UNETLoader"
    assert unet["inputs"]["unet_name"] == UNET_NAME
    assert unet["inputs"]["weight_dtype"] == "default", (
        "fp16 分件走 weight_dtype=default；显式写 fp8 会静默降精度"
    )

    clip = api["clip"]
    assert clip["class_type"] == "DualCLIPLoader"
    assert clip["inputs"]["clip_name1"] == CLIP_L_NAME
    assert clip["inputs"]["clip_name2"] == CLIP_G_NAME
    assert clip["inputs"]["type"] == "sdxl", (
        "DualCLIPLoader.type 写错会静默选到别的 CLIP 配置，真机出坏图"
    )

    vae = api["vae"]
    assert vae["class_type"] == "VAELoader"
    assert vae["inputs"]["vae_name"] == VAE_NAME

    referenced = {
        unet["inputs"]["unet_name"],
        clip["inputs"]["clip_name1"],
        clip["inputs"]["clip_name2"],
        vae["inputs"]["vae_name"],
    }
    pack_files = _starter_sdxl_pack_files()
    assert len(pack_files) == 4, f"{SDXL_PACK_ID} 包必须四件，实际 {len(pack_files)}"
    assert referenced == pack_files, (
        "工作流引用的模型名必须与 starter 包逐字一致："
        f"多 {sorted(referenced - pack_files)}／缺 {sorted(pack_files - referenced)}"
    )


def test_货单说真话_prompt有落点_resolution与aspect_ratio如实ignored() -> None:
    """`params` 只留真消费的；没消费的进 `ignored_params` 且原因非空。"""
    workflow = WorkflowLibrary(root=WORKFLOW_DIR).load(WORKFLOW_ID)
    assert workflow.manifest is not None
    manifest = workflow.manifest
    params = manifest.params
    ignored = manifest.ignored_params

    assert "prompt" in params, "货单至少要有 prompt（选型文 §5 Gate 4）"
    assert not (set(params) & set(ignored)), "params 与 ignored_params 不许相交"
    assert set(ignored) == {"resolution", "aspect_ratio"}
    for name, reason in ignored.items():
        assert isinstance(reason, str) and reason.strip() != "", f"{name} 的忽略原因不能为空"

    # 落点真实存在（节点 id ＋ 输入名都在提交图里）。
    api = _load_api()
    for name, spec in params.items():
        spots = spec.spots
        assert spots, f"{name} 至少要有一个落点"
        for spot in spots:
            assert spot.node_id in api, f"{name} 指向不存在的节点 {spot.node_id}"
            assert spot.input_name in api[spot.node_id]["inputs"], (
                f"{name} 指向 {spot.node_id} 上不存在的输入 {spot.input_name}"
            )
    assert params["prompt"].spots[0].node_id == "pos"
    assert params["prompt"].spots[0].input_name == "text"
    assert params["source"].spots[0].node_id == "load_source"
    assert params["source"].spots[0].input_name == "image"


def test_扩图不消费resolution和aspect_ratio_由死端占位节点承接() -> None:
    """按现有口径：ignored 的名字要有同名 `sink_*` 占位节点，且它不可达。"""
    api = _load_api()
    for name in ("resolution", "aspect_ratio"):
        sink_id = f"sink_{name}"
        assert sink_id in api, f"缺少占位节点 {sink_id}"
    # 可达性由 `tests/engines/test_workflow_manifest_reachability.py` 统一钉；
    # 这里只补一条「占位值保持中性」的直觉判据。
    assert api["sink_resolution"]["inputs"]["value"] == "1K"
    assert api["sink_aspect_ratio"]["inputs"]["value"] == 0.0


@pytest.mark.parametrize(
    ("name", "reason_fragments"),
    [
        ("resolution", ("尺寸", "扩边")),
        ("aspect_ratio", ("比例", "扩边")),
    ],
)
def test_忽略原因是人话_能说清为什么不生效(
    name: str, reason_fragments: tuple[str, ...]
) -> None:
    ignored = _load_manifest()["ignored_params"]
    reason = ignored[name]
    for fragment in reason_fragments:
        assert fragment in reason, f"{name} 的原因缺少「{fragment}」：{reason!r}"

r"""`flux3_klein_redraw` 走官方管线（空潜空间 1248×1248 ＋ 源图参考条件）。

## 为什么用空潜空间

官方管线是**空潜空间 1248×1248 起步、denoise=1.0**：采样起始 latent 为空，
源图只作为 `ReferenceMultiLatent` 的参考条件进入模型，不构成采样的 latent 起点。
输出尺寸因此由空 latent 固定，源图内容只走参考通道。

## 本文件钉的六条

1. `KSampler.denoise == 1.0`；
2. `KSampler.latent_image` 指向的节点类必须是 `EmptyFlux2LatentImage`，宽高均 1248；
3. 工作流里**不存在** `VAEEncode` 节点，也没有 `vae_encode` 键或对它的引用；
4. 源图参考仍在，且按官方 `ReferenceMultiLatent`：`images.image0 ← load_source`、
   `resolution="resize"`、`resolution.megapixels=1.0`，positive/negative 仍 pos/neg；
5. `sink_resolution` 占位标题写明「输出固定 1248×1248 官方管线」，且不出现「跟随源图」；
6. `prompt` 主落点＝`raw.value`（上采样器输入），
   `legacy_params.prompt` 回退 `pos.text`；`ignored_params.bbox` 仍在（只读断言）。

## 改坏了会怎么红

- 把 `latent_image` 接到 VAEEncode／残留 `vae_encode` 引用 ⇒ 第 3 条红；
- 把 1248 改成 512、或 denoise 改成 0.55 ⇒ 第 1、2 条红；
- 误删源图参考 ⇒ 第 4 条红；
- 顺手改了货单 ⇒ 第 5 条红。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

from engines.workflow_library import WorkflowLibrary

_WORKFLOW_ID: Final = "flux3_klein_redraw"
_WORKFLOW_DIR: Final = Path(__file__).resolve().parents[2] / "comfyui-workflows"

# 官方管线空潜空间边长（像素；FLUX2 latent 侧 16 的倍数）。
_OFFICIAL_EMPTY_LATENT_SIZE: Final = 1248
# 官方 `ReferenceMultiLatent` 的参考缩放：resize 到 1.0 MP（保留宽高比）。
_OFFICIAL_REFERENCE_MEGAPIXELS: Final = 1.0


def _load_api() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _node(api: dict[str, Any], node_id: str) -> dict[str, Any]:
    assert node_id in api, f"工作流里没有节点 {node_id!r}"
    node = api[node_id]
    assert isinstance(node, dict), f"节点 {node_id!r} 不是对象：{node!r}"
    return node


def _link(api: dict[str, Any], node_id: str, input_name: str) -> Any:
    node = _node(api, node_id)
    inputs = node.get("inputs", {})
    assert input_name in inputs, f"节点 {node_id!r} 没有输入 {input_name!r}"
    return inputs[input_name]


def _iter_links(api: dict[str, Any]) -> Iterator[tuple[str, str, list[Any]]]:
    """遍历提交格式里的所有连线：`[节点id, 输出序号]`。"""
    for node_id, node in api.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for input_name, value in inputs.items():
            if (
                isinstance(value, list)
                and len(value) == 2
                and isinstance(value[0], str)
            ):
                yield node_id, input_name, value


# ── 1. denoise ────────────────────────────────────────────────────────────


def test_采样器denoise为1_0走官方全重绘() -> None:
    """官方管线从空潜空间起步，denoise 必须是 1.0（整图全重绘，不做部分保留）。"""
    api = _load_api()
    sampler = _node(api, "sampler")
    assert sampler["class_type"] == "KSampler"
    denoise = sampler["inputs"]["denoise"]
    assert denoise == 1.0, (
        f"KSampler.denoise 应为 1.0（E100 §10.9 官方空潜空间管线），实际 {denoise!r}；"
        "0.55 是上一轮 img2img 的参数，与空潜空间起点不配套。"
    )


# ── 2. 采样起点＝官方空潜空间 1248×1248 ───────────────────────────────────


def test_采样起点是官方空潜空间1248见方() -> None:
    """`latent_image` 指向的节点必须是 `EmptyFlux2LatentImage`，宽高 1248。"""
    api = _load_api()
    latent_link = _link(api, "sampler", "latent_image")
    assert isinstance(latent_link, list) and len(latent_link) == 2, (
        f"KSampler.latent_image 不是连线：{latent_link!r}"
    )
    latent = _node(api, latent_link[0])
    assert latent["class_type"] == "EmptyFlux2LatentImage", (
        "KSampler.latent_image 必须指向 EmptyFlux2LatentImage"
        f"（实际 {latent['class_type']!r}）——官方管线从空潜空间起步"
    )
    assert latent["inputs"]["width"] == _OFFICIAL_EMPTY_LATENT_SIZE, (
        f"空潜空间 width 应为 {_OFFICIAL_EMPTY_LATENT_SIZE}，实际 {latent['inputs']['width']!r}"
    )
    assert latent["inputs"]["height"] == _OFFICIAL_EMPTY_LATENT_SIZE, (
        f"空潜空间 height 应为 {_OFFICIAL_EMPTY_LATENT_SIZE}，实际 {latent['inputs']['height']!r}"
    )
    assert latent["inputs"]["batch_size"] == 1, (
        f"空潜空间 batch_size 应为 1，实际 {latent['inputs']['batch_size']!r}"
    )

    empties = [
        node_id
        for node_id, node in api.items()
        if isinstance(node, dict)
        and node.get("class_type") == "EmptyFlux2LatentImage"
    ]
    assert len(empties) == 1, (
        f"EmptyFlux2LatentImage 必须恰好一枚（留死节点＝空潜空间语义的误导源）：{empties}"
    )


# ── 3. VAEEncode 彻底移除 ─────────────────────────────────────────────────


def test_VAEEncode节点与vae_encode引用已彻底移除() -> None:
    """删节点要删干净：键、节点类、任何连线引用都不许残留。"""
    api = _load_api()
    assert "vae_encode" not in api, (
        "节点键 'vae_encode' 仍在——旧 img2img 起点必须整节点删除，不留死节点"
    )
    vae_encoders = [
        node_id
        for node_id, node in api.items()
        if isinstance(node, dict) and node.get("class_type") == "VAEEncode"
    ]
    assert vae_encoders == [], f"仍有 VAEEncode 节点：{vae_encoders}"

    references = [
        f"{node_id}.{input_name} → {link!r}"
        for node_id, input_name, link in _iter_links(api)
        if link[0] == "vae_encode"
    ]
    assert references == [], f"仍有指向 vae_encode 的悬空引用：{references}"


# ── 4. 源图参考保留 ───────────────────────────────────────────────────────


def test_源图参考仍走ReferenceMultiLatent且按官方resize_1MP() -> None:
    """源图参考必须保留在 `ReferenceMultiLatent` 上：图像、正负条件、vae 与缩放都要在。

    `resolution` 是 DynamicCombo（`nodes_edit_model.py`）：API 提交格式里
    它的嵌套键是**带点前缀**的 `resolution.megapixels`（组合值形如
    `{"rows": "on", "rows.x": 0.5}`）；不带点的裸 `megapixels`
    会被静默忽略，不会写进节点输入。
    """
    api = _load_api()
    reference = _node(api, "reference_latents")
    assert reference["class_type"] == "ReferenceMultiLatent"
    assert reference["inputs"]["images.image0"] == ["load_source", 0], (
        "reference_latents.images.image0 必须仍来自 load_source（源图参考不能丢）"
    )
    assert reference["inputs"]["positive"] == ["pos", 0], (
        "reference_latents.positive 必须仍接 pos"
    )
    assert reference["inputs"]["negative"] == ["neg", 0], (
        "reference_latents.negative 必须仍接 neg"
    )
    assert reference["inputs"]["vae"] == ["vae", 0], (
        "reference_latents.vae 必须仍接 vae 加载器"
    )
    assert reference["inputs"]["resolution"] == "resize", (
        "reference_latents.resolution 必须为 resize"
        "（E100 §10.8 官方 ReferenceMultiLatent；keep resolution 不是官方口径）"
    )
    assert reference["inputs"]["resolution.megapixels"] == _OFFICIAL_REFERENCE_MEGAPIXELS, (
        "reference_latents['resolution.megapixels'] 必须为 1.0"
        "（DynamicCombo 的 API 键带 resolution. 前缀；裸 megapixels 会被静默忽略）"
    )
    assert _node(api, "load_source")["class_type"] == "LoadImage"


def test_其余节点保持原样() -> None:
    """`pos`/`neg`/`vae`/`decode`/`save` 等节点的类必须保持不变，不许顺手删改。"""
    api = _load_api()
    expected = {
        "pos": "CLIPTextEncode",
        "neg": "CLIPTextEncode",
        "load_source": "LoadImage",
        "vae": "VAELoader",
        "unet": "UNETLoader",
        "clip": "CLIPLoader",
        "model_sampling": "ModelSamplingFlux",
        "decode": "VAEDecode",
        "save": "SaveImage",
    }
    actual = {
        node_id: _node(api, node_id)["class_type"] for node_id in expected
    }
    assert actual == expected


def test_占位标题写明输出固定1248且不再说跟随源图() -> None:
    """输出 latent 固定 1248×1248；resolution 占位文案不许出现「输出尺寸跟随源图」。"""
    api = _load_api()
    sink = _node(api, "sink_resolution")
    assert sink["class_type"] == "PrimitiveStringMultiline"
    assert sink["inputs"]["value"] == "1K"
    title = sink["_meta"]["title"]
    assert "1248" in title, f"sink_resolution 标题要写明输出固定 1248×1248：{title!r}"
    assert "官方" in title, f"sink_resolution 标题要写明官方管线：{title!r}"
    assert "跟随源图" not in title, (
        f"sink_resolution 标题仍说输出跟随源图（与 empty_latent 固定 1248 矛盾）：{title!r}"
    )


# ── 5. 货单只读断言 ───────────────────────────────────────────────────────


def test_货单prompt主落点raw且legacy回退pos_bbox仍占位() -> None:
    """`prompt` 主落点＝`raw.value`（上采样器输入）；`legacy_params.prompt` 回退 `pos.text`。

    `ignored_params.bbox` 必须仍在（无框纯指令版的占位说明）——货单其余部分不许改。
    """
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(_WORKFLOW_ID)
    assert workflow.manifest is not None, "货单没被读出来"

    prompt = workflow.manifest.params["prompt"]
    assert [(spot.node_id, spot.input_name) for spot in prompt.spots] == [
        ("raw", "value")
    ], "货单 prompt 主落点必须改为 raw.value（B4b-1 上采样器输入）"

    legacy = workflow.manifest.legacy_params["prompt"]
    assert [(spot.node_id, spot.input_name) for spot in legacy.spots] == [
        ("pos", "text")
    ], "legacy_params.prompt 必须回退 pos.text（旧用户工作流兼容）"
    assert workflow.api["pos"]["inputs"]["text"] == ["up", 0], (
        "新工作流的 pos.text 必须接上采样器输出，不许被注入写成字面量"
    )

    assert "bbox" in workflow.manifest.ignored_params, (
        "货单 ignored_params.bbox 必须仍在（无框纯指令版的登记）"
    )
    assert workflow.manifest.ignored_params["bbox"].strip(), (
        "ignored_params.bbox 的原因必须非空"
    )

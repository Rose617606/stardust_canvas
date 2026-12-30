r"""`flux3_klein_redraw` 必须走**官方空潜空间管线**（B4a，E100 口径）。

## 管线形状（B4a 官方管线，E100 口径）

- 采样起点＝`EmptyFlux2LatentImage(1248×1248)`、`denoise=1.0`（全重绘区间）；
- 源图只作为 `ReferenceMultiLatent` 的参考条件（`resize`／1.0 MP），
  **不当 latent 起点**；P-288 形状的「真 img2img」（`VAEEncode(load_source)` 起点、
  `denoise=0.55`）是明令反例，出现即红（第 1、3 条判据）；
- `ModelSamplingFlux.width/height ← GetImageSize(load_source)`——宽高跟随源图。

★ 文件名里的 `_img2img` 锚定 P-288 的回归面（不删文件），内容为 B4a 官方
空潜空间管线；该管线的独立静态测试见 `test_flux3_redraw_pipeline.py`。

## 官方管线的硬判据（逐条落成断言）

1. `KSampler.denoise == 1.0`（空潜空间起步＝全重绘，不是 0.55 的 img2img 区间）；
2. `KSampler.latent_image ← EmptyFlux2LatentImage(1248×1248×1)`；
3. 工作流里**不存在** `VAEEncode` 节点／`vae_encode` 键或任何引用；
4. `ReferenceMultiLatent`：`resolution="resize"`、`resolution.megapixels=1.0`，
   `images.image0 ← load_source`，positive/negative 仍 pos/neg；
5. `ModelSamplingFlux.width/height ← GetImageSize(load_source)`——宽高跟随源图。
   ★ **B4a 已知差异**：官方模板的 `model_sampling` 用 1024 方图，本工作流仍
   跟源图宽高；E100 未要求改这一点，shift 的最终表现以真机为准。

## 节点可用性（0.42.1 原生树）

ComfyUI 0.42.1 portable 源码树（`/object_info` 987 节点）里，本工作流用到的
原生节点形状如下：

- `EmptyFlux2LatentImage`：`comfy_extras/nodes_flux.py::EmptyFlux2LatentImage`，
  `inputs={width,height,batch_size}`（width/height 默认 1024、min 16、step 16），
  `output=[LATENT]`；
- `GetImageSize`：`comfy_extras/nodes_images.py`，`output=[INT, INT, INT]`，
  输出序号 0＝宽、1＝高；
- `ReferenceMultiLatent`：`comfy_extras/nodes_edit_model.py`，`resolution` 是
  DynamicCombo；`resize` 选项下嵌套 `megapixels`（default 1.0）。API 提交格式的
  嵌套键是带点前缀的 `resolution.megapixels`（同树
  `tests-unit/execution_test/dynamic_inputs_test.py` 的 `{"rows": "on", "rows.x": 0.5}`）。

`ReferenceMultiLatent` 是 0.42.1 原生节点（**不是**自定义节点）；
五条 flux3 工作流共用，本工作流**不新增**它。

## 改坏了会怎么红

- 把 `latent_image` 接回 VAEEncode／残留 `vae_encode` 引用 ⇒ 第 3 条红；
- 把 1248 改回 512、或 denoise 改回 0.55 ⇒ 第 1、2 条红；
- 把参考图条件改回 `keep resolution` ⇒ 第 4 条红；
- 误删源图参考／悬空连线 ⇒ 第 4 条、结构完整性红；
- 顺手改了货单 ⇒ 第 6 条红。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Final

from engines.workflow_library import WorkflowLibrary

_WORKFLOW_ID: Final = "flux3_klein_redraw"
_WORKFLOW_DIR: Final = Path(__file__).resolve().parents[2] / "comfyui-workflows"

# B4a（E100 口径）官方空潜空间管线：denoise 1.0 ＝ 从空 latent 全重绘。
DENOISE_OFFICIAL: Final = 1.0
# 官方空潜空间边长（`EmptyFlux2LatentImage` 默认 1024；E100 模板取 1248）。
OFFICIAL_EMPTY_LATENT_SIZE: Final = 1248
# 官方 `ReferenceMultiLatent`：resize 到 1.0 MP（保留宽高比）。
OFFICIAL_REFERENCE_MEGAPIXELS: Final = 1.0

# 真消费的参数（P-53 口径：落点必须从 Save* 可达；不许增删）。
_LIVE_MANIFEST_PARAMS: Final = frozenset({"source", "image_paths", "prompt", "seed"})

# 0.42.1 原生白名单（本工作流只许用这些）＋既有条件节点一并列入。
# 类名坐标与模块头「节点可用性」一致；同一写法见 `test_sdxl_inpaint_outpaint_workflow.py`
# 的白名单（0.42.1 原生树）。
# ★ B4a：VAEEncode 不在白名单——重新引入会当场红（采样起点只许空潜空间）。
_NODE_CLASS_TYPES: Final = {
    "LoadImage": "nodes.py: class LoadImage",
    "UNETLoader": "nodes.py: class UNETLoader",
    "CLIPLoader": "nodes.py: class CLIPLoader",
    "VAELoader": "nodes.py: class VAELoader",
    "CLIPTextEncode": "nodes.py: class CLIPTextEncode",
    "GetImageSize": (
        "comfy_extras/nodes_images.py: class GetImageSize"
        "（object_info 缓存 output=INT,INT,INT＝width,height,batch_size）"
    ),
    "EmptyFlux2LatentImage": (
        "comfy_extras/nodes_flux.py: class EmptyFlux2LatentImage"
        "（0.42.1 实读：width/height/batch_size → LATENT）"
    ),
    "ModelSamplingFlux": (
        "comfy_extras/nodes_model_advanced.py: class ModelSamplingFlux"
    ),
    "KSampler": "nodes.py: class KSampler",
    "VAEDecode": "nodes.py: class VAEDecode",
    "SaveImage": "nodes.py: class SaveImage",
    "PrimitiveStringMultiline": (
        "comfy_extras/nodes_primitive.py: node PrimitiveStringMultiline"
    ),
    "PrimitiveFloat": "comfy_extras/nodes_primitive.py: node PrimitiveFloat",
    # ★ B4b-1：官方 prompt upsampler 的两个 0.42.1 原生节点。
    "StringFormat": (
        "comfy_extras/nodes_string.py: class StringFormat"
        "（0.42.1 实读：Autogrow values ＋ f_string → STRING）"
    ),
    "TextGenerate": (
        "comfy_extras/nodes_textgen.py: class TextGenerate"
        "（0.42.1 实读：clip／prompt／image＋sampling_mode DynamicCombo → STRING）"
    ),
    # ★ 0.42.1 原生（不是自定义节点）：DynamicCombo 的 resolution ＋ Autogrow 的 images。
    "ReferenceMultiLatent": "comfy_extras/nodes_edit_model.py: class ReferenceMultiLatent",
}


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


def _reachable_from_save_nodes(api: dict[str, Any]) -> set[str]:
    """从所有 `Save*` 节点逆着连线往上溯，返回可达节点集合。"""
    save_nodes = [
        node_id
        for node_id, node in api.items()
        if isinstance(node, dict)
        and str(node.get("class_type", "")).startswith("Save")
    ]
    assert save_nodes, "工作流一个 Save* 节点都没有——可达性无从谈起"
    reachable: set[str] = set()
    stack = list(save_nodes)
    while stack:
        current = stack.pop()
        if current in reachable:
            continue
        reachable.add(current)
        node = api.get(current)
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            if isinstance(value, list) and len(value) == 2 and value[0] in api:
                stack.append(value[0])
    return reachable


# ── 1. denoise ────────────────────────────────────────────────────────────


def test_采样器denoise为1_0且标题写明官方管线() -> None:
    """空潜空间起步的全重绘：denoise 必须 1.0，标题不许写 img2img／0.55。"""
    api = _load_api()
    sampler = _node(api, "sampler")
    denoise = sampler["inputs"]["denoise"]
    assert denoise == DENOISE_OFFICIAL, (
        f"KSampler.denoise 应为 {DENOISE_OFFICIAL}（B4a 官方空潜空间管线），"
        f"实际 {denoise!r}；0.55 是上一轮 img2img 的参数，与空 latent 起点不配套。"
    )
    title = sampler["_meta"]["title"]
    assert "官方" in title, f"KSampler 标题要写明官方管线：{title!r}"
    assert "1.0" in title, f"KSampler 标题要写明 denoise 1.0：{title!r}"
    assert "img2img" not in title and "0.55" not in title, (
        f"KSampler 标题仍带旧 img2img／0.55 口径：{title!r}"
    )


# ── 2. 采样起点＝官方空潜空间 1248×1248 ───────────────────────────────────


def test_KSampler的latent来自官方空潜空间() -> None:
    """官方管线从空潜空间起步：`latent_image ← EmptyFlux2LatentImage(1248×1248)`。"""
    api = _load_api()
    assert _link(api, "sampler", "latent_image") == ["empty_latent", 0], (
        "KSampler.latent_image 必须接 empty_latent 的输出；接源图编码＝旧 img2img"
    )
    latent = _node(api, "empty_latent")
    assert latent["class_type"] == "EmptyFlux2LatentImage", (
        f"empty_latent 的 class_type 应为 EmptyFlux2LatentImage，"
        f"实际 {latent['class_type']!r}"
    )
    assert latent["inputs"]["width"] == OFFICIAL_EMPTY_LATENT_SIZE, (
        f"空潜空间 width 应为 {OFFICIAL_EMPTY_LATENT_SIZE}，"
        f"实际 {latent['inputs']['width']!r}"
    )
    assert latent["inputs"]["height"] == OFFICIAL_EMPTY_LATENT_SIZE, (
        f"空潜空间 height 应为 {OFFICIAL_EMPTY_LATENT_SIZE}，"
        f"实际 {latent['inputs']['height']!r}"
    )
    assert latent["inputs"]["batch_size"] == 1, (
        f"空潜空间 batch_size 应为 1，实际 {latent['inputs']['batch_size']!r}"
    )


# ── 3. 采样宽高跟随源图（B4a 已知差异）──────────────────────────────────


def test_采样宽高跟随源图尺寸而不是512() -> None:
    """`ModelSamplingFlux.width/height ← GetImageSize(load_source)`。

    ★ B4a 已知差异：官方模板 `model_sampling` 用 1024 方图，本工作流仍跟源图宽高；
    E100 未要求改这一点，shift 的最终表现以真机为准（见模块头）。
    """
    api = _load_api()
    assert _link(api, "model_sampling", "width") == ["image_size", 0], (
        "ModelSamplingFlux.width 必须接 GetImageSize 的输出 0（width）"
    )
    assert _link(api, "model_sampling", "height") == ["image_size", 1], (
        "ModelSamplingFlux.height 必须接 GetImageSize 的输出 1（height）"
    )
    image_size = _node(api, "image_size")
    assert image_size["class_type"] == "GetImageSize", (
        f"image_size 的 class_type 应为 GetImageSize，实际 {image_size['class_type']!r}"
    )
    assert image_size["inputs"]["image"] == ["load_source", 0], (
        "GetImageSize.image 必须来自 load_source"
    )


# ── 4. 空潜空间节点被真消费 ───────────────────────────────────────────────


def test_空潜空间节点被采样器真消费且不重复() -> None:
    """B4a 的 `EmptyFlux2LatentImage` 必须是**被 sampler 消费的那一枚**，不是死节点。

    id `latent` 也不许存在：双起点会让「到底从哪张 latent 起步」变得含糊。
    """
    api = _load_api()
    assert "latent" not in api, (
        "旧 id 'latent' 仍在——与 empty_latent 形成双起点，必须保持单一空潜空间"
    )
    empties = [
        node_id
        for node_id, node in api.items()
        if isinstance(node, dict) and node.get("class_type") == "EmptyFlux2LatentImage"
    ]
    assert empties == ["empty_latent"], (
        f"空潜空间节点应恰好一枚 empty_latent：{empties}"
    )
    assert _link(api, "sampler", "latent_image") == ["empty_latent", 0], (
        "empty_latent 没被 sampler 消费＝死节点，官方管线没接上"
    )


# ── 5. 结构完整性 ─────────────────────────────────────────────────────────


def test_所有连线都指向存在的节点() -> None:
    """删节点最怕漏摘引用；悬空连线在真机上才炸，这里当场红。"""
    api = _load_api()
    dangling: list[str] = []
    for node_id, node in api.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for input_name, value in inputs.items():
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                if value[0] not in api:
                    dangling.append(f"{node_id}.{input_name} → {value[0]!r}")
    assert dangling == [], f"悬空连线（目标节点不存在）：{dangling}"


def test_官方管线链从Save节点可达() -> None:
    """`save → decode → sampler → empty_latent` 与参考链、image_size 必须在闭包里。"""
    reachable = _reachable_from_save_nodes(_load_api())
    for expected in (
        "sampler",
        "empty_latent",
        "reference_latents",
        "image_size",
        "load_source",
    ):
        assert expected in reachable, (
            f"节点 {expected!r} 从 Save* 不可达——官方管线链没接上"
        )
    assert "vae_encode" not in reachable, "旧 VAEEncode 起点仍在可达链里"


# ── 6. 货单 ───────────────────────────────────────────────────────────────


def test_工作流与货单可加载且忽略项原因是官方固定尺寸口径() -> None:
    """`WorkflowLibrary` 真加载；标题与 resolution/aspect_ratio 的原因走官方管线口径。"""
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(_WORKFLOW_ID)
    assert workflow.manifest is not None, "货单没被读出来"

    manifest = workflow.manifest
    assert manifest.title is not None
    assert "官方管线" in manifest.title, (
        f"货单 title 要写明官方管线：{manifest.title!r}"
    )
    assert "img2img" not in manifest.title, (
        f"货单 title 仍带旧 img2img 文案：{manifest.title!r}"
    )
    assert set(manifest.params) == _LIVE_MANIFEST_PARAMS, (
        f"params 落点本轮不许增删：期望 {sorted(_LIVE_MANIFEST_PARAMS)}，"
        f"实际 {sorted(manifest.params)}"
    )
    assert not (set(manifest.params) & set(manifest.ignored_params)), (
        "params 与 ignored_params 不许相交"
    )

    for name in ("resolution", "aspect_ratio"):
        assert name in manifest.ignored_params, f"货单缺 ignored_params[{name!r}]"
        reason = manifest.ignored_params[name]
        assert isinstance(reason, str) and reason.strip(), (
            f"ignored_params[{name!r}] 原因必须非空"
        )
        assert "1248" in reason, (
            f"ignored_params[{name!r}] 要写明固定输出 1248：{reason!r}"
        )
        assert "官方管线" in reason, (
            f"ignored_params[{name!r}] 要写明官方管线：{reason!r}"
        )
        assert "跟随源图" not in reason, (
            f"ignored_params[{name!r}] 仍说输出跟随源图（与固定 1248 矛盾）：{reason!r}"
        )
        assert "512" not in reason, (
            f"ignored_params[{name!r}] 仍写死 512：{reason!r}"
        )


# ── 7. 参考图侧官方 resize 1.0MP（B4a）────────────────────────────────────
#
# P-447 的产品路径是**纯前端预缩放**：重绘 UI 在发请求前把源图长边缩到 2048
# （`web/src/edit/imageCanvasPort.ts` 的 `planSourceDownscale`）。B4a 的参考图
# 节点内部再按官方 `resize`／1.0 MP 重采样，两者不冲突；工作流侧不许加缩放节点
# （老安装工作流「存在即跳过」，加节点不会生效，而且会把小于 2048 的图放大）。

_PRESCALE_REFERENCE_CONSUMERS: Final = (
    ("reference_latents", "images.image0"),
    ("image_size", "image"),
)


def test_工作流按官方resize_1MP且图像消费者仍直连load_source() -> None:
    """B4a：`ReferenceMultiLatent` 走官方 `resize`／1.0 MP；源图直连消费、零缩放节点。"""
    api = _load_api()
    reference = _node(api, "reference_latents")
    assert reference["class_type"] == "ReferenceMultiLatent"
    assert reference["inputs"]["resolution"] == "resize", (
        "ReferenceMultiLatent.resolution 必须为 resize（E100 §10.8 官方口径）"
    )
    assert (
        reference["inputs"]["resolution.megapixels"] == OFFICIAL_REFERENCE_MEGAPIXELS
    ), (
        "ReferenceMultiLatent['resolution.megapixels'] 必须为 1.0"
        "（DynamicCombo 的 API 键带 resolution. 前缀）"
    )
    for node_id, input_name in _PRESCALE_REFERENCE_CONSUMERS:
        assert _link(api, node_id, input_name) == ["load_source", 0], (
            f"{node_id}.{input_name} 必须仍直连 load_source"
        )
    scale_nodes = [
        node_id
        for node_id, node in api.items()
        if isinstance(node, dict) and "ImageScale" in str(node.get("class_type", ""))
    ]
    assert scale_nodes == [], (
        f"工作流里出现缩放节点 {scale_nodes}——P-447 是前端预缩放，"
        "官方 resize 由 ReferenceMultiLatent 内部完成"
    )


def test_货单忽略原因写明固定1248官方管线且不写跟随源图() -> None:
    """B4a：原因必须写「本地重绘固定输出 1248×1248（官方管线），该参数不生效」。

    老安装的货单不会自动更新 ⇒ 原因必须自带真话；「2048／跟随源图」的写法
    与固定 1248×1248 的官方管线矛盾，不许出现。
    """
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(_WORKFLOW_ID)
    assert workflow.manifest is not None
    for name in ("resolution", "aspect_ratio"):
        reason = workflow.manifest.ignored_params[name]
        assert "1248×1248" in reason, (
            f"ignored_params[{name!r}] 要写明固定输出 1248×1248：{reason!r}"
        )
        assert "官方管线" in reason, (
            f"ignored_params[{name!r}] 要写明官方管线：{reason!r}"
        )
        assert "不生效" in reason, (
            f"ignored_params[{name!r}] 要保留「设置不生效」语义：{reason!r}"
        )
        assert "跟随源图" not in reason, (
            f"ignored_params[{name!r}] 不许再写「跟随源图」（输出已固定 1248）：{reason!r}"
        )
        assert "2048" not in reason, (
            f"ignored_params[{name!r}] 不许再写 2048（旧口径已退役）：{reason!r}"
        )


# ── 8. 节点可用性（0.42.1 原生白名单）──────────────────────────────────────

def test_节点类全部落在登记白名单内_空latent是0_42_1原生() -> None:
    """不启动 ComfyUI 的静态校验：写错类名／引白名单之外的节点当场红。

    白名单由 0.42.1 原生节点 ＋ 一枚既有条件节点（`ReferenceMultiLatent`）组成；
    B4a 的 `EmptyFlux2LatentImage` 是 0.42.1 原生
    （`comfy_extras/nodes_flux.py`），`VAEEncode` 不在管线里。
    """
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
        if class_type not in _NODE_CLASS_TYPES
    }
    assert not unknown, f"出现白名单之外的节点类：{unknown}"

    assert "EmptyFlux2LatentImage" in _NODE_CLASS_TYPES, (
        "B4a 换入的 EmptyFlux2LatentImage 必须在 0.42.1 原生白名单里"
    )
    assert used["empty_latent"] == "EmptyFlux2LatentImage"
    assert "VAEEncode" not in used.values(), "旧 VAEEncode 节点仍在（B4a 已移除）"
    assert "VAEEncode" not in _NODE_CLASS_TYPES, (
        "白名单仍登记 VAEEncode——旧 img2img 起点不许被悄悄放回来"
    )

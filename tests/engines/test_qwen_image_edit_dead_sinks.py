r"""`qwen_image_edit` 的四个**死端**参数节点（C3）。

## 判据从哪来

`comfyui-workflows/qwen_image_edit.json` 里 `sink_model` / `sink_resolution` /
`sink_aspect_ratio` / `sink_reference` 是 `PrimitiveStringMultiline` /
`PrimitiveFloat` 占位节点，**全文件没有任何节点引用它们**；但货单
`qwen_image_edit.manifest.json` 的 `params` 仍把
`model` / `resolution` / `aspect_ratio` / `reference` 四条落点指过去。

选「标死」而不是「接上」：这条工作流是**单模型本地轨**（2511 fp8，`unet` 直接加载），
输出尺寸由 `FluxKontextImageScale` 按源图定，而参考图本地轨当前不消费——
**没有任何节点消费 `sink_model`／`sink_resolution`／`sink_aspect_ratio`**，
硬接等于往不存在的能力上编一条线。
同一文件的 `sink_bbox` / `sink_mask` 也是这种写法：标题改成「确认废弃…本节点无消费者」。

## 两条同样要钉住的东西

1. **货单说真话（P-53）**：前端（`web/src/edit/mediaEditOps.ts` 那条链）
   仍会发这些字段；但落点指向死端节点 ⇒ 它们**不生效**。货单从此把它们放进
   `ignored_params`（名字 → 用户可读原因），由本地适配器过滤并随回体上屏；
   `params` 只留真被消费的 `source` / `prompt` / `mask` / `image_paths`
   （判据＝落点从 Save* 可达，见 `test_workflow_manifest_reachability.py`）。
   ⚠️ 旧约定「落点保留指向死节点、收下不报错」**已作废**：那种"收下"就是对用户
   谎称生效。
2. **mask 链不许破坏**：
   `load_mask → mask_to_mask → latent_mask → KSampler`。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"
_WORKFLOW_ID = "qwen_image_edit"

# 要钉死的四个死端（`sink_reference` 也在其中：同样零消费者）。
_DEAD_SINK_IDS: tuple[str, ...] = (
    "sink_model",
    "sink_resolution",
    "sink_aspect_ratio",
    "sink_reference",
)

# 标题必须同时含这三截（同 `sink_bbox` 的写法）。
_DEAD_TITLE_MARKERS: tuple[str, ...] = (
    "确认废弃（2026-10-17）",
    "本节点无消费者",
    "保留作历史说明",
)

# 货单：真消费的参数（P-53 起）——落点必须从 Save* 可达。
_LIVE_MANIFEST_PARAMS: tuple[str, ...] = ("source", "prompt", "mask", "image_paths")

# 被忽略的参数：名字 → 原因里必须出现的关键词（用户可读）。
_IGNORED_PARAM_HINTS: dict[str, str] = {
    "bbox": "蒙版",
    "model": "2511",
    "resolution": "尺寸",
    "aspect_ratio": "宽高比",
    "reference": "参考图",
}


def _load_workflow() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_manifest() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _consumers(api: dict[str, Any], node_id: str) -> list[tuple[str, str]]:
    """谁在引用 `node_id`：ComfyUI 提交格式里的连线是 `[node_id, output_index]`。"""
    consumers: list[tuple[str, str]] = []
    for consumer_id, node in api.items():
        inputs = node.get("inputs", {})
        if not isinstance(inputs, dict):
            continue
        for input_name, value in inputs.items():
            if isinstance(value, list) and len(value) == 2 and value[0] == node_id:
                consumers.append((consumer_id, input_name))
            elif value == node_id:
                consumers.append((consumer_id, input_name))
    return consumers


def test_四个死端节点_标题标了废弃且确实无人消费() -> None:
    """改坏了怎么红：节点标题改回"参数占位…"（语义上像接上了）或有人偷偷接了一条线。

    标题是**给人看的那一层**：货单落点还在，代码审查光看 `params` 会以为接了；
    只有标题把"没消费者"写在脸上，才不会被当成已接线的证据（C3 的事故原形）。
    """
    api = _load_workflow()
    for node_id in _DEAD_SINK_IDS:
        assert node_id in api, f"节点 {node_id} 不见了——货单落点会当场找不到落点"
        title = api[node_id]["_meta"]["title"]
        for marker in _DEAD_TITLE_MARKERS:
            assert marker in title, f"{node_id} 的标题缺「{marker}」：{title!r}"
        assert _consumers(api, node_id) == [], (
            f"{node_id} 本该是死端，却有人消费它：{_consumers(api, node_id)}"
            "——那就要么把标题改回真话，要么把这条线删掉"
        )


def test_货单说真话_死参数在ignored_params_且带原因() -> None:
    """P-53：这些字段**不生效**，就必须从 `params` 搬进 `ignored_params` 并写原因。

    改坏了怎么红：有人把它们搬回 `params`（指向死端节点）——用户又会以为改了、其实没改。
    """
    manifest = _load_manifest()
    params = manifest["params"]
    ignored = manifest.get("ignored_params", {})
    for name in _LIVE_MANIFEST_PARAMS:
        assert name in params, f"货单缺真消费的 {name!r}"
    for name, hint in _IGNORED_PARAM_HINTS.items():
        assert name not in params, f"{name!r} 是死参数，不许留在 params 里（用户会以为生效）"
        assert name in ignored, f"{name!r} 必须列进 ignored_params（带用户可读原因）"
        assert hint in ignored[name], (
            f"{name!r} 的原因要能让人看懂（期望含「{hint}」）：{ignored[name]!r}"
        )
    assert not (set(params) & set(ignored)), "params 与 ignored_params 不许相交"


def test_mask链保持_468ce346的接线不许被本件破坏() -> None:
    """`load_mask → mask_to_mask → latent_mask → KSampler.latent_image`。

    只动标题；这条是防手滑（比如把整段节点重排时弄断一条线）。
    """
    api = _load_workflow()
    assert api["mask_to_mask"]["inputs"]["image"] == ["load_mask", 0]
    assert api["latent_mask"]["inputs"]["mask"] == ["mask_to_mask", 0]
    assert api["sampler"]["inputs"]["latent_image"] == ["latent_mask", 0]
    assert "bbox" not in api["latent_mask"]["inputs"], (
        "latent_mask 不该再消费 bbox——重绘框已改走 mask 链（sink_bbox 的废弃理由）"
    )

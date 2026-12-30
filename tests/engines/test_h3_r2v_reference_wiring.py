r"""h3_r2v 全能参考接线（ref2va：官方独立节点 MiniMaxH3ReferenceToVideo）。

## 与 h3_t2v 的关键差异（只换 conditioning 节点，货单机制相同）

`h3_t2v` 的 `140:131` 是 `MiniMaxH3ImageToVideo`，吃 `first_frame` / `last_frame`
两个具名槽；`h3_r2v` 的 `140:131` 是 **`MiniMaxH3ReferenceToVideo`**，参考图走
**Autogrow 展开**的槽（打包版节点源码 `comfy_extras/nodes_minimax_h3.py` 的
`MiniMaxH3ReferenceToVideo.define_schema` 里写的是：
`io.Autogrow.TemplatePrefix(prefix="ref_image_", min=0, max=9)`）。

★ **提交格式里槽名必须带父输入 id**（P-399）：API prompt 的键是
`ref_images.ref_image_0`／`ref_images.ref_image_1`…，**不是**顶层 `ref_image_0`。
依据是 `comfy_api/latest/_io.py` 的 `Autogrow._expand_schema_for_dynamic`：它用
`expected_id = finalize_prefix(curr_prefix, name)` 拿「父输入 id ＋ 模板名」去
`live_inputs`（＝提交的 prompt `inputs`）里找槽；节点执行 `execute` 前再经
`_io.build_nested_inputs` 按点号拼成嵌套字典，所以 `execute` 收到的仍是
`ref_images={"ref_image_0": …}`。官方模板
`templates/h3_official/video_minimax_h3_r2v.json` 里该节点的输入名也是
`ref_images.ref_image_0/1/2`。

★ **Autogrow 0 基**（回源打包版 `comfy_api/latest/_io.py` 的
`Autogrow.TemplatePrefix.__init__` 里写的是：`self.names = [f"{self.prefix}{i}" for i in range(self.max)]`）
⇒ 第一个可用槽是 `ref_image_0`，**不是** `ref_image_1`。同文件
`MiniMaxH3ReferenceToVideo.execute` 的 `ref_video_audios.get("ref_video_audio_" + name.rsplit("_", 1)[-1])`
（按尾号配对视频与音轨）从另一路印证前缀是「`ref_image_` + 数字下标」。

## 钉哪几层

1. **conditioning 节点类名**：`140:131` 的 `class_type`（提交格式里的类名）；
2. **接线**：三个 `LoadImage`（`load_ref_1/2/3`）分别接到 `ref_images.ref_image_0/1/2`；
3. **货单落点**：`image_paths.spots` 的声明——**纯 r2v 列表对齐**：
   `image_paths` 列表直接就是参考图列表，`index: 0/1/2` 分别映射
   `load_ref_1/load_ref_2/load_ref_3`，**不保留首/尾帧落点**（h3_t2v 继续
   承担 t2v/首尾帧，不在本笔动）；
4. **零悬挂**：每条 link 的两端节点存在；货单每个落点都能在节点 `inputs` 里找到；
5. **加载/注入**：`WorkflowLibrary.load()`／`inject()` 全过（`load()` 走提交格式闸，
   `inject()` 按货单落点写值并支持 `index` 取第 N 项）。

## 纯 r2v 列表对齐（定案）

初版货单把首/尾帧占位节点也声明成 `image_paths` 落点（占住 0/1 两个下标），
调用方只发参考图时会被按位置误解。后改为：**`image_paths` 直接就是
参考图列表**——MCP 工具 `_video_image_paths` 只给参考图时输出 `[r1, r2, r3]`，
三张图应分别落到 `load_ref_1/load_ref_2/load_ref_3`（即提交格式里的
`ref_images.ref_image_0/1/2` 槽），不被误当首/尾帧。这一版落地该语义，
h3_t2v 承担 t2v/首尾帧的语义不变。

## 待真机首跑确认

- Autogrow 槽名是从打包版 `comfy_api/latest/_io.py` 源码推出来的（0 基）；
  若真机 object_info 报的是 `ref_image_1` 起（1 基），本工作流与货单要一起改
  ——**适配器零改动**（货单落点本身就是声明式的）。
- fl2va 权重跑 ref2va 能力（打包版 UNETLoader 用的是 `minimax_h3_fl2va_pruned_int8_convrot.safetensors`，
  ref2va 是否吃这个权重待真机确认）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engines.workflow_library import (
    LandingSpot,
    WorkflowLibrary,
    WorkflowLibraryError,
)

_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"
_WORKFLOW_ID = "h3_r2v"

_CONDITIONING_NODE = "140:131"
_REF_NODES = ("load_ref_1", "load_ref_2", "load_ref_3")
_REF_SLOTS = (
    "ref_images.ref_image_0",
    "ref_images.ref_image_1",
    "ref_images.ref_image_2",
)


def _load_workflow() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_manifest() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _library() -> WorkflowLibrary:
    return WorkflowLibrary(root=_WORKFLOW_DIR)


# ── 1. conditioning 节点类名 ────────────────────────────────────────────


def test_工作流_conditioning节点是MiniMaxH3ReferenceToVideo() -> None:
    api = _load_workflow()
    assert api[_CONDITIONING_NODE]["class_type"] == "MiniMaxH3ReferenceToVideo"


def test_工作流_conditioning节点的必备输入槽都在() -> None:
    """clip/prompt 必、width/height/length 复用既有接线、vae 保留接线（打包版 optional）。"""
    api = _load_workflow()
    inputs = api[_CONDITIONING_NODE]["inputs"]
    # 必接：clip / prompt（打包版 schema 里没标 optional=True）。
    assert "clip" in inputs and "prompt" in inputs
    # 复用既有接线：宽高从 ResolutionSelector、长从数学表达式、vae 从 140:119。
    assert inputs["width"] == ["115", 0]
    assert inputs["height"] == ["115", 1]
    assert inputs["length"] == ["140:132", 1]
    assert inputs["clip"] == ["140:128", 0]
    assert inputs["vae"] == ["140:119", 0]


def test_工作流_三个LoadImage节点分别接到ref_images父输入下的ref_image_0_1_2槽() -> None:
    """槽名 0 基，且带父输入 id（`ref_images.ref_image_0` 起）——见模块头 P-399。"""
    api = _load_workflow()
    for ref_node, slot in zip(_REF_NODES, _REF_SLOTS):
        assert api[ref_node]["class_type"] == "LoadImage"
        assert isinstance(api[ref_node]["inputs"]["image"], str)
        assert api[_CONDITIONING_NODE]["inputs"][slot] == [ref_node, 0]


def test_工作流_纯r2v没有first_frame_last_frame占位节点() -> None:
    """纯 r2v 语义（定案）：image_paths 直接就是参考图列表，
    不留首/尾帧占位节点——h3_t2v 继续承担 t2v/首尾帧。"""
    api = _load_workflow()
    assert "load_first_frame" not in api
    assert "load_last_frame" not in api


def test_工作流_conditioning节点不接first_frame_last_frame() -> None:
    """r2v 节点的 schema 里**没有** first_frame / last_frame 槽（与 h3_t2v 的本质差异）。"""
    api = _load_workflow()
    inputs = api[_CONDITIONING_NODE]["inputs"]
    assert "first_frame" not in inputs
    assert "last_frame" not in inputs


# ── 2. 货单落点 ─────────────────────────────────────────────────────────


def test_货单_image_paths的三个落点逐字() -> None:
    """纯 r2v 列表对齐：`image_paths` 直接就是参考图列表，下标 0/1/2 映射三个参考图。"""
    manifest = _load_manifest()
    spots = manifest["params"]["image_paths"]["spots"]
    assert spots == [
        {"node": "load_ref_1", "input": "image", "index": 0},
        {"node": "load_ref_2", "input": "image", "index": 1},
        {"node": "load_ref_3", "input": "image", "index": 2},
    ]

    workflow = _library().load(_WORKFLOW_ID)
    assert workflow.manifest is not None
    assert workflow.manifest.params["image_paths"].spots == (
        LandingSpot("load_ref_1", "image", 0),
        LandingSpot("load_ref_2", "image", 1),
        LandingSpot("load_ref_3", "image", 2),
    )


def test_货单_media_type是video_randomize_seed为真() -> None:
    manifest = _load_manifest()
    assert manifest["media_type"] == "video"
    assert manifest["randomize_seed"] is True


def test_货单_title与h3_t2v同款格式() -> None:
    manifest = _load_manifest()
    assert manifest["title"] == "H3 全能参考生视频（r2v）"


def test_货单其余参数与h3_t2v逐格一致() -> None:
    """prompt/duration/aspect_ratio/seed/megapixels 与 h3_t2v 一致（同一链）。

    ★ P-461-B：`megapixels` 是新增消费者，两卡的绑定与 schema 必须一起一致——
    只有 `image_paths` 因 r2v 的参考图槽不同而不同。
    """
    r2v = _load_manifest()
    t2v = json.loads(
        (_WORKFLOW_DIR / "h3_t2v.manifest.json").read_text(encoding="utf-8")
    )
    assert r2v["param_schema_version"] == t2v["param_schema_version"] == 1
    for key in ("seed", "prompt", "duration", "aspect_ratio", "megapixels"):
        assert r2v["params"][key] == t2v["params"][key], (
            f"参数 {key!r} 与 h3_t2v 货单不一致——同一引擎链应原样复用"
        )


# ── 3. 零悬挂 ───────────────────────────────────────────────────────────


def test_零悬挂_工作流里每条连线都指向存在的节点() -> None:
    api = _load_workflow()
    dangling: list[tuple[str, str, Any]] = []
    for node_id, node in api.items():
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for input_name, value in inputs.items():
            # ComfyUI 提交格式：两元列表＝连线 [源节点, 输出序号]。
            if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str):
                if value[0] not in api:
                    dangling.append((node_id, input_name, value))
    assert dangling == []


def test_零悬挂_货单每个落点都能在节点inputs里找到() -> None:
    api = _load_workflow()
    manifest = _load_manifest()
    missing: list[tuple[str, str, str]] = []
    for name, spec in manifest["params"].items():
        spots = spec["spots"] if "spots" in spec else [spec]
        for spot in spots:
            node_id = spot["node"]
            input_name = spot["input"]
            if node_id not in api or input_name not in api[node_id].get("inputs", {}):
                missing.append((name, node_id, input_name))
    assert missing == []


# ── 4. 加载 / 注入（适配器零改动：货单本身就是声明式落点）───────────────


def test_加载_工作流过load闸() -> None:
    workflow = _library().load(_WORKFLOW_ID)
    assert workflow.workflow_id == _WORKFLOW_ID
    assert workflow.manifest is not None


def test_注入_三张图_纯r2v列表对齐_分别落到ref_images下的ref_image_0_1_2() -> None:
    """★ 纯 r2v 列表对齐（定案）：MCP 只给参考图时
    `_video_image_paths` 输出 `[r1, r2, r3]`，三张图应分别落到
    `load_ref_1/load_ref_2/load_ref_3`（即 `ref_images.ref_image_0/1/2` 槽），
    不被误当首/尾帧。"""
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    out = library.inject(
        workflow,
        {"image_paths": ["r1.png", "r2.png", "r3.png"]},
    )

    assert out["load_ref_1"]["inputs"]["image"] == "r1.png"
    assert out["load_ref_2"]["inputs"]["image"] == "r2.png"
    assert out["load_ref_3"]["inputs"]["image"] == "r3.png"


def test_注入_两张图_前两张落到ref_image_0_1_第三张跳过() -> None:
    """退化路径：调用方只给两张参考图 ⇒ `load_ref_1`/`load_ref_2` 吃到，
    `load_ref_3` 跳过；节点本体保留（孤立节点不校验不执行）。"""
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    out = library.inject(workflow, {"image_paths": ["r1.png", "r2.png"]})

    assert out["load_ref_1"]["inputs"]["image"] == "r1.png"
    assert out["load_ref_2"]["inputs"]["image"] == "r2.png"
    assert "load_ref_3" in out
    assert out["load_ref_3"]["inputs"]["image"] == "example.png"


def test_注入_没带图_所有带index的落点都跳过_节点本体保留() -> None:
    """纯 prompt 路径：占位图不许进提交（与 h3_t2v 同款语义）。"""
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    out = library.inject(workflow, {"prompt": "纯参考生视频"})

    assert out[_CONDITIONING_NODE]["inputs"]["prompt"] == "纯参考生视频"
    for ref_node in _REF_NODES:
        assert ref_node in out


def test_注入_四张图_超过货单声明的三项_响亮失败() -> None:
    """货单只声明了 0..2 三项；第四项没有去处 ⇒ 适配器层面就不许静默丢。"""
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    with pytest.raises(WorkflowLibraryError) as caught:
        library.inject(
            workflow,
            {"image_paths": ["a.png", "b.png", "c.png", "d.png"]},
        )

    message = str(caught.value)
    assert "image_paths" in message
    assert "4" in message
    assert "没有落点" in message or "不许静默" in message


# ── 5. prompt / seed / duration 注入与 h3_t2v 同链 ────────────────────


def test_注入_prompt与duration与seed落到原节点() -> None:
    """换的是 conditioning 节点的类，prompt/duration/seed 的落点 id 保持不变。"""
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    out = library.inject(
        workflow,
        {
            "prompt": "参考图驱动的动作",
            "duration": "8",
            "seed": 42,
        },
    )

    assert out[_CONDITIONING_NODE]["inputs"]["prompt"] == "参考图驱动的动作"
    assert out["140:133"]["inputs"]["value"] == "8"
    assert out["140:129"]["inputs"]["noise_seed"] == 42

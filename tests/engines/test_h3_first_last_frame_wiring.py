r"""h3_t2v 首尾帧接线（甲方案：官方节点直连）。

## 钉哪几层

1. **工作流接线**：`load_first_frame` / `load_last_frame` 两个 `LoadImage` 节点，
   分别接到 `140:131`（`MiniMaxH3ImageToVideo`）的 `first_frame` / `last_frame`；
2. **货单落点**：`image_paths` 的两个 spot 逐项钉死（`node` / `input` / `index`）；
3. **第 N 项规则**：0 基下标，第 **0** 项＝首帧、第 **1** 项＝尾帧；按
   `image_paths` 的**列表顺序**（＝画布/上传的连接顺序）；只有一项时只接首帧，
   尾帧那条连线必须摘掉（否则会拿 `example.png` 当尾帧）；
4. **零悬挂**：工作流里每条 link 都指向存在的节点；货单每个落点都能在节点
   `inputs` 里找到。

## 为什么"没有图"也要摘连线

`h3_t2v` 同时承担文生视频（t2v）：没有 `image_paths` 时，若 `first_frame` /
`last_frame` 的连线还在，官方节点会把两个 `LoadImage` 的占位图当成真关键帧，
t2v 会静默变成"从占位图开始的图生视频"。所以带 `index` 的落点是**可选的**：
项不在 ⇒ 只跳过该落点并摘掉它那条连线。

## 为什么孤立节点可以留着

ComfyUI 的 `execution.py::validate_prompt` 从输出节点递归走 `validate_inputs`，
**只校验可达节点**；孤立节点既不校验也不执行。⇒ 摘掉连线后 `LoadImage` 节点
留在 prompt 里无害（本仓另有 `test_qwen_image_edit_dead_sinks.py` 同一口径）。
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
_WORKFLOW_ID = "h3_t2v"

_FIRST_FRAME_NODE = "load_first_frame"
_LAST_FRAME_NODE = "load_last_frame"
_CONSUMER_NODE = "140:131"


def _load_workflow() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_manifest() -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{_WORKFLOW_ID}.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _library() -> WorkflowLibrary:
    return WorkflowLibrary(root=_WORKFLOW_DIR)


# ── 1. 工作流接线 ─────────────────────────────────────────────────────────


def test_工作流_两个LoadImage节点分别接到first_frame与last_frame() -> None:
    """节点 id、类名、连线三样都逐项钉死（改坏了当场红）。"""
    api = _load_workflow()

    assert api[_FIRST_FRAME_NODE]["class_type"] == "LoadImage"
    assert api[_LAST_FRAME_NODE]["class_type"] == "LoadImage"
    assert isinstance(api[_FIRST_FRAME_NODE]["inputs"]["image"], str)
    assert isinstance(api[_LAST_FRAME_NODE]["inputs"]["image"], str)

    assert api[_CONSUMER_NODE]["class_type"] == "MiniMaxH3ImageToVideo"
    assert api[_CONSUMER_NODE]["inputs"]["first_frame"] == [_FIRST_FRAME_NODE, 0]
    assert api[_CONSUMER_NODE]["inputs"]["last_frame"] == [_LAST_FRAME_NODE, 0]


# ── 2. 货单落点 ───────────────────────────────────────────────────────────


def test_货单_image_paths的两个落点逐字_下标从0开始() -> None:
    """两个 spot 的位置、输入名、下标全部逐项固定；第 0 项＝首帧、第 1 项＝尾帧。"""
    manifest = _load_manifest()
    spots = manifest["params"]["image_paths"]["spots"]
    assert spots == [
        {"node": _FIRST_FRAME_NODE, "input": "image", "index": 0},
        {"node": _LAST_FRAME_NODE, "input": "image", "index": 1},
    ]

    workflow = _library().load(_WORKFLOW_ID)
    assert workflow.manifest is not None
    assert workflow.manifest.params["image_paths"].spots == (
        LandingSpot(_FIRST_FRAME_NODE, "image", 0),
        LandingSpot(_LAST_FRAME_NODE, "image", 1),
    )


# ── 3. 第 N 项规则（真货单注入）──────────────────────────────────────────


def test_注入_两张图_第0项首帧第1项尾帧_按列表顺序() -> None:
    library = _library()
    workflow = library.load(_WORKFLOW_ID)
    original_prompt = workflow.api[_CONSUMER_NODE]["inputs"]["prompt"]

    out = library.inject(
        workflow, {"image_paths": ["first.png", "last.png"]}
    )

    assert out[_FIRST_FRAME_NODE]["inputs"]["image"] == "first.png"
    assert out[_LAST_FRAME_NODE]["inputs"]["image"] == "last.png"
    assert out[_CONSUMER_NODE]["inputs"]["first_frame"] == [_FIRST_FRAME_NODE, 0]
    assert out[_CONSUMER_NODE]["inputs"]["last_frame"] == [_LAST_FRAME_NODE, 0]
    assert out[_CONSUMER_NODE]["inputs"]["prompt"] == original_prompt


@pytest.mark.parametrize("value", ["only.png", ["only.png"]])
def test_注入_单张图_只接首帧_尾帧连线被摘掉(value: Any) -> None:
    """引擎对**单元素列表**会解包成字符串（`comfyui_engine._reference_params`）
    ⇒ 两种形状都必须认；尾帧没有项 ⇒ 连线必须消失，不能留着占位图。"""
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    out = library.inject(workflow, {"image_paths": value})

    assert out[_FIRST_FRAME_NODE]["inputs"]["image"] == "only.png"
    assert "last_frame" not in out[_CONSUMER_NODE]["inputs"]
    # 节点本体留着（孤立节点不参与执行/校验，见模块头）。
    assert _LAST_FRAME_NODE in out


def test_注入_没带图_两条连线都摘掉_文生视频不被占位图污染() -> None:
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    out = library.inject(workflow, {"prompt": "纯文生视频"})

    assert "first_frame" not in out[_CONSUMER_NODE]["inputs"]
    assert "last_frame" not in out[_CONSUMER_NODE]["inputs"]
    assert out[_CONSUMER_NODE]["inputs"]["prompt"] == "纯文生视频"
    assert _FIRST_FRAME_NODE in out and _LAST_FRAME_NODE in out


def test_注入_超过两张_响亮失败_不静默丢掉多出来的项() -> None:
    library = _library()
    workflow = library.load(_WORKFLOW_ID)

    with pytest.raises(WorkflowLibraryError) as caught:
        library.inject(workflow, {"image_paths": ["a.png", "b.png", "c.png"]})

    message = str(caught.value)
    assert "image_paths" in message
    assert "3" in message
    assert "没有落点" in message or "不许静默" in message


# ── 4. 零悬挂自检 ─────────────────────────────────────────────────────────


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


# ── 5. 第 N 项规则的合成用例（不依赖真货单）──────────────────────────────


def _write_json(path: Path, payload: Any) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _indexed_workflow(tmp_path: Path, *, spots: list[dict[str, Any]]) -> Any:
    api = {
        "load_a": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
        "load_b": {"class_type": "LoadImage", "inputs": {"image": "b.png"}},
        "sink": {
            "class_type": "Sink",
            "inputs": {
                "image_a": ["load_a", 0],
                "image_b": ["load_b", 0],
            },
        },
    }
    _write_json(tmp_path / "w.json", api)
    _write_json(tmp_path / "w.manifest.json", {"params": {"paths": {"spots": spots}}})
    return WorkflowLibrary(root=tmp_path).load("w")


def test_第N项规则_0基下标_取第二个就是列表第1项(tmp_path: Path) -> None:
    workflow = _indexed_workflow(
        tmp_path,
        spots=[
            {"node": "load_a", "input": "image", "index": 1},
        ],
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"paths": ["x.png", "y.png"]})
    assert out["load_a"]["inputs"]["image"] == "y.png"
    # 没有声明的 load_b 那条连线不动。
    assert out["sink"]["inputs"]["image_b"] == ["load_b", 0]


def test_第N项规则_下标越界只跳过该落点_并摘掉它的连线(tmp_path: Path) -> None:
    workflow = _indexed_workflow(
        tmp_path,
        spots=[
            {"node": "load_a", "input": "image", "index": 0},
            {"node": "load_b", "input": "image", "index": 1},
        ],
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"paths": ["x.png"]})
    assert out["load_a"]["inputs"]["image"] == "x.png"
    assert out["sink"]["inputs"]["image_a"] == ["load_a", 0]
    assert "image_b" not in out["sink"]["inputs"]


def test_第N项规则_参数完全没带时_带索引的落点也摘连线(tmp_path: Path) -> None:
    workflow = _indexed_workflow(
        tmp_path,
        spots=[
            {"node": "load_a", "input": "image", "index": 0},
        ],
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {})
    assert "image_a" not in out["sink"]["inputs"]


def test_第N项规则_不带索引的落点行为不变_整个值照写(tmp_path: Path) -> None:
    workflow = _indexed_workflow(
        tmp_path,
        spots=[{"node": "load_a", "input": "image"}],
    )
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"paths": ["x.png", "y.png"]})
    assert out["load_a"]["inputs"]["image"] == ["x.png", "y.png"]
    assert out["sink"]["inputs"]["image_a"] == ["load_a", 0]


@pytest.mark.parametrize("bad_index", [-1, True, "0", 1.0, None])
def test_第N项规则_index必须是0基整数(tmp_path: Path, bad_index: Any) -> None:
    with pytest.raises(WorkflowLibraryError) as caught:
        _indexed_workflow(
            tmp_path,
            spots=[{"node": "load_a", "input": "image", "index": bad_index}],
        )
    message = str(caught.value)
    assert "index" in message
    assert "0 基" in message or "0基" in message


def test_第N项规则_index与spots并列写会被拒_不许静默忽略(tmp_path: Path) -> None:
    """`index` 是落点级的键：跟 `spots` 并列写会变成"每个落点都没有下标"的静默。"""
    _write_json(
        tmp_path / "w.json",
        {"load_a": {"class_type": "LoadImage", "inputs": {"image": "a.png"}}},
    )
    _write_json(
        tmp_path / "w.manifest.json",
        {
            "params": {
                "paths": {
                    "spots": [{"node": "load_a", "input": "image"}],
                    "index": 0,
                }
            }
        },
    )
    with pytest.raises(WorkflowLibraryError) as caught:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "index" in str(caught.value)


def test_第N项规则_单点写法也收index(tmp_path: Path) -> None:
    workflow = _indexed_workflow(
        tmp_path,
        spots=[{"node": "load_a", "input": "image", "index": 0}],
    )
    # 把 spots 写法换成单点写法（货单只认二选一）。
    _write_json(
        tmp_path / "w.manifest.json",
        {"params": {"paths": {"node": "load_a", "input": "image", "index": 0}}},
    )
    workflow = WorkflowLibrary(root=tmp_path).load("w")
    out = WorkflowLibrary(root=tmp_path).inject(workflow, {"paths": "x.png"})
    assert out["load_a"]["inputs"]["image"] == "x.png"

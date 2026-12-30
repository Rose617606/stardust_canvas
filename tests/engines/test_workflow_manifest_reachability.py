r"""货单的「真消费 / 声明忽略」闸（P-53）。

## 为什么需要这道闸

四张货单曾把**死参数**声明进 `params`，落点指向不可达的 `sink_*` 占位节点
（`realesrgan_enhance`／`qwen_image_edit`／`qwen_image_outpaint`／`iopaint_erase`）。
`WorkflowLibrary.inject` 只验"节点/输入存在"，**不验可达性** ⇒ 一个指向死端节点的
落点照样注入成功、照样 200/201，用户以为改了、其实没改。

⇒ 货单从此分两栏：

- `params`：**真被消费**的参数。判据＝每个落点都能从某个 `Save*` 节点溯到；
- `ignored_params`：名字 → **用户可读原因**。判据＝与 `params` 不相交、原因非空、
  且同名 `sink_<名字>` 占位节点**不可达**。

## 这条闸改坏了会怎么红

- 谁把一条死参数的落点从 `ignored_params` 搬回 `params` ⇒ 可达性断言当场红；
- 谁给 `ignored_params` 写空原因 ⇒ 解析期/加载期红；
- 谁偷偷把某个 `sink_*` 接进 Save 链（"看起来接上了"）⇒ `sink_*` 不可达断言红。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from engines.workflow_library import WorkflowLibrary, WorkflowLibraryError

_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"

# 这里点名的货单：P-53 的四张事故现场 ＋ FLUX3 Klein 五条
# （t2i／outpaint／redraw／erase／remove_bg）
# ＋ SDXL Inpainting 扩图主选。
# ★ P-461-B 的 H3 两卡不并入这张表：下表还钉「必须有 ignored_params」，而 H3 没有
# 死参数、不需要被忽略的条目；H3 的可达性单独钉（见文件末尾的 megapixels 用例）。
_MANIFEST_WORKFLOW_IDS: tuple[str, ...] = (
    "realesrgan_enhance",
    "qwen_image_edit",
    "qwen_image_outpaint",
    "iopaint_erase",
    "flux3_klein_t2i",
    "flux3_klein_outpaint",
    "flux3_klein_redraw",
    "flux3_klein_erase",
    "flux3_klein_remove_bg",
    "sdxl_inpaint_outpaint",
)

_NODE_KEY_INPUTS = "inputs"
_NODE_KEY_CLASS_TYPE = "class_type"
_SAVE_CLASS_PREFIX = "Save"
_SINK_NODE_PREFIX = "sink_"


def _load_api(workflow_id: str) -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{workflow_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _linked_node_ids(inputs: Any) -> list[str]:
    """提交格式里的连线：`[节点id, 输出序号]`（只看两格、首格是已知节点）。"""
    if not isinstance(inputs, dict):
        return []
    links: list[str] = []
    for value in inputs.values():
        if (
            isinstance(value, list)
            and len(value) == 2
            and isinstance(value[0], str)
        ):
            links.append(value[0])
    return links


def _reachable_from_save_nodes(api: dict[str, Any]) -> set[str]:
    """从所有 `Save*` 节点逆着连线往上溯，返回可达节点集合。"""
    save_nodes = [
        node_id
        for node_id, node in api.items()
        if isinstance(node, dict)
        and str(node.get(_NODE_KEY_CLASS_TYPE, "")).startswith(_SAVE_CLASS_PREFIX)
    ]
    assert save_nodes, "这份工作流一个 Save* 节点都没有——可达性无从谈起"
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
        stack.extend(
            linked
            for linked in _linked_node_ids(node.get(_NODE_KEY_INPUTS))
            if linked in api
        )
    return reachable


@pytest.mark.parametrize("workflow_id", _MANIFEST_WORKFLOW_IDS)
def test_每个params落点都从Save节点可达(workflow_id: str) -> None:
    """`params` 只许留**真消费**的：落点必须在 Save* 的上游闭包里。

    改坏了怎么红：把 `resolution` 之类的死参数从 `ignored_params` 搬回 `params`
    （落点仍指向 `sink_resolution`）⇒ 本用例当场红。
    """
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(workflow_id)
    assert workflow.manifest is not None
    reachable = _reachable_from_save_nodes(workflow.api)
    for name, spec in workflow.manifest.params.items():
        for spot in spec.spots:
            assert spot.node_id in workflow.api, f"{name} 的落点节点 {spot.node_id!r} 不存在"
            assert spot.node_id in reachable, (
                f"{workflow_id} 的 {name!r} 声明落在节点 {spot.node_id!r} 上，"
                "但那个节点从任何 Save* 节点都不可达——它是死参数，"
                "应搬进 ignored_params（并写用户可读原因），而不是留在 params 里假装生效。"
            )


@pytest.mark.parametrize("workflow_id", _MANIFEST_WORKFLOW_IDS)
def test_ignored_params_不相交_原因非空_且sink不可达(workflow_id: str) -> None:
    """被忽略的参数：与 `params` 不相交、原因非空、同名 `sink_*` 不可达。"""
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(workflow_id)
    assert workflow.manifest is not None
    manifest = workflow.manifest
    assert manifest.ignored_params, (
        f"{workflow_id} 的货单没有 ignored_params——这张货单有死参数，"
        "不声明它们就会以默认落点/键约定去撞 inject，或更糟：静默不生效。"
    )
    assert not (set(manifest.params) & set(manifest.ignored_params)), (
        "ignored_params 与 params 不许相交：同一个名字不能既声明生效又声明忽略"
    )

    reachable = _reachable_from_save_nodes(workflow.api)
    for name, reason in manifest.ignored_params.items():
        assert isinstance(reason, str) and reason.strip() != "", (
            f"{workflow_id} 的 ignored_params[{name!r}] 原因必须是非空字符串"
            "（它是上屏给用户看的那句话）"
        )
        sink_id = f"{_SINK_NODE_PREFIX}{name}"
        assert sink_id in workflow.api, (
            f"{workflow_id} 缺少占位节点 {sink_id!r}——被忽略的参数要有个说得清的落点，"
            "否则下一个人看不出它为什么被忽略"
        )
        assert sink_id not in reachable, (
            f"{workflow_id} 的 {sink_id!r} 从 Save* 可达——它已经接了线，"
            "要么把参数搬回 params，要么把线摘掉"
        )
    assert not [node_id for node_id in reachable if node_id.startswith(_SINK_NODE_PREFIX)], (
        f"{workflow_id} 有 sink_* 节点接进了 Save 链：{sorted(reachable)}"
    )


# ── 解析器：ignored_params 的加载期校验 ─────────────────────────────────


def _write_workflow(root: Path, manifest: dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "w.json").write_text(
        json.dumps(
            {
                "9": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
                "save": {"class_type": "SaveImage", "inputs": {"images": ["9", 0]}},
            }
        ),
        encoding="utf-8",
    )
    (root / "w.manifest.json").write_text(
        json.dumps({"title": "w", "media_type": "image", **manifest}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_货单收ignored_params_名字到原因(tmp_path: Path) -> None:
    _write_workflow(
        tmp_path,
        {
            "params": {"source": {"node": "9", "input": "image"}},
            "ignored_params": {"tool_version": "本地轨固定 ×4，画质档位仅云端轨生效"},
        },
    )
    manifest = WorkflowLibrary(root=tmp_path).load("w").manifest
    assert manifest is not None
    assert dict(manifest.ignored_params) == {
        "tool_version": "本地轨固定 ×4，画质档位仅云端轨生效"
    }


def test_ignored_params与params相交_加载期响亮失败(tmp_path: Path) -> None:
    """同一个名字既声明生效又声明忽略——没有"哪个算数"的答案，必须当场拒。"""
    _write_workflow(
        tmp_path,
        {
            "params": {"source": {"node": "9", "input": "image"}},
            "ignored_params": {"source": "不该同时出现"},
        },
    )
    with pytest.raises(WorkflowLibraryError) as raised:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "ignored_params" in str(raised.value)


@pytest.mark.parametrize("reason", ["", "   ", None, 5, ["原因"]])
def test_ignored原因必须是非空字符串(tmp_path: Path, reason: Any) -> None:
    """原因是**上屏给用户看的那句话**：空串/空白/非字符串都等于没解释。"""
    _write_workflow(
        tmp_path,
        {
            "params": {"source": {"node": "9", "input": "image"}},
            "ignored_params": {"tool_version": reason},
        },
    )
    with pytest.raises(WorkflowLibraryError) as raised:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "ignored_params" in str(raised.value)


def test_ignored_params不是对象_加载期响亮失败(tmp_path: Path) -> None:
    _write_workflow(
        tmp_path,
        {
            "params": {"source": {"node": "9", "input": "image"}},
            "ignored_params": ["tool_version"],
        },
    )
    with pytest.raises(WorkflowLibraryError) as raised:
        WorkflowLibrary(root=tmp_path).load("w")
    assert "ignored_params" in str(raised.value)


# ── P-461-B：`115.megapixels` 非死端 ──────────────────────────────────


@pytest.mark.parametrize("workflow_id", ["h3_t2v", "h3_r2v"])
def test_H3_megapixels_落点从_Save_节点可达(workflow_id: str) -> None:
    """`megapixels` 绑 `115.megapixels`；`115` 必须真在 Save* 上游闭包里。

    改坏它：把 `115` 从连线里摘掉——参数照样"注入成功"，但执行时没有任何输出
    受它影响（用户以为改了清晰度、其实没改）。

    H3 没有 `ignored_params`（也没有死参数），所以它不走上面那条「必须有
    ignored_params」的参数化用例；这里把**全部** params 的可达性一次钉住。
    """
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(workflow_id)
    assert workflow.manifest is not None
    reachable = _reachable_from_save_nodes(workflow.api)
    for name, spec in workflow.manifest.params.items():
        for spot in spec.spots:
            assert spot.node_id in reachable, (
                f"{workflow_id} 的 {name!r} 落在不可达节点 {spot.node_id!r} 上"
            )
    spec = workflow.manifest.params["megapixels"]
    assert [(spot.node_id, spot.input_name) for spot in spec.spots] == [
        ("115", "megapixels")
    ]
    assert "115" in reachable

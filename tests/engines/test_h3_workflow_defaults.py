r"""H3 系列工作流的默认档：t2v/r2v 默认启用 8 步闪电 LoRA，lipsync 保持关闭。

## 为什么要钉盘上的真 JSON

`140:139` 是 `PrimitiveBoolean`（"Enable Lightning LoRA"）开关，同时喂给两个
`ComfySwitchNode`：`140:135` 选模型、`140:136` 选步数。它的 `value` 就是
**运行时默认档**：

- `true`  ⇒ LoRA 分支：模型接 `140:134`（`LoraLoaderModelOnly`），步数接 `140:138`；
- `false` ⇒ 原 UNet 分支：模型接 `140:127`（`UNETLoader`），步数接 `140:137`（20 步）。

产品口径（B5）：t2v/r2v **默认 8 步加速**（产品档）；lipsync 因口型对齐质量
**保持 4 步 LoRA 关闭 / 20 步原模型**——本文件的 lipsync 断言是**哨兵**：防止
有人"顺手"把 lipsync 也打开。哨兵与目标改动共用同一条读盘路径，才能互相独立
地响：改坏 t2v/r2v 红自己的参数化用例，改坏 lipsync 红哨兵用例。

## LoRA 存在性为什么只查 starter.json

工作流里的 `lora_name` 是 ComfyUI 侧的**裸文件名**（不带目录）。它是否真的在
用户机器上，交给既有 ComfyUI `node_errors → model-missing` 上报（生产代码零
改动）；本测试只钉**打包清单是否列有**——starter.json 没列的话，用户按清单
下载后必然缺件，那是"清单漏列"，不是运行期可救的问题。

## 每个期望值的坐标

| 断言 | 出处 |
|---|---|
| `140:139` 默认值 | B5 派发单（t2v/r2v true；lipsync false） |
| `140:138` / `140:137` 步数 | 工作流本身的分支语义（8/4 与 20） |
| `140:135` / `140:136` 接线 | `ComfySwitchNode` 的 `switch/on_true/on_false` 三键 |
| `140:134` LoRA 文件名 | `comfyui-workflows/h3_*.json` 与 `packaging/model-packs/starter.json` 同名条目 |
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW_DIR = _REPO_ROOT / "comfyui-workflows"
_STARTER_PACK_PATH = _REPO_ROOT / "packaging" / "model-packs" / "starter.json"

_SWITCH_NODE = "140:139"
_TRUE_STEPS_NODE = "140:138"
_FALSE_STEPS_NODE = "140:137"
_STEPS_SWITCH_NODE = "140:136"
_MODEL_SWITCH_NODE = "140:135"
_LORA_NODE = "140:134"
_BASE_UNET_NODE = "140:127"

_SWITCH_CLASS_TYPE = "PrimitiveBoolean"
_STEPS_CLASS_TYPE = "PrimitiveInt"
_SWITCH_CLASS_NAME = "ComfySwitchNode"
_LORA_CLASS_NAME = "LoraLoaderModelOnly"
_LORAS_SUBDIR = "loras"

# B5 产品口径：每份工作流的默认档（lipsync 的 False 是哨兵，不许被"顺手"改掉）。
_DEFAULT_LORA_ENABLED: dict[str, bool] = {
    "h3_t2v": True,
    "h3_r2v": True,
    "h3_lipsync": False,
}

# `140:138`（true 分支步数）：t2v/r2v 用 8 步 LoRA；lipsync 用 4 步 LoRA。
_TRUE_BRANCH_STEPS: dict[str, int] = {
    "h3_t2v": 8,
    "h3_r2v": 8,
    "h3_lipsync": 4,
}

# `140:137`（false 分支步数）：三件都走原模型 20 步。
_FALSE_BRANCH_STEPS = 20

# `140:134` 的 LoRA 文件名（必须与 starter.json 里 `targetSubdir == "loras"` 的清单条目字符级一致）。
_LORA_FILENAME: dict[str, str] = {
    "h3_t2v": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
    "h3_r2v": "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
    "h3_lipsync": "minimax_h3_ref2v_turbo_4step_v0.1_comfyui_bf16.safetensors",
}

_WORKFLOW_IDS = tuple(_DEFAULT_LORA_ENABLED)


def _load_workflow(workflow_id: str) -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{workflow_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def workflows() -> dict[str, dict[str, Any]]:
    """一次性读盘上的三份真工作流（只读，零写）。"""
    return {workflow_id: _load_workflow(workflow_id) for workflow_id in _WORKFLOW_IDS}


@pytest.fixture(scope="module")
def starter_loras() -> set[str]:
    """starter.json 里所有 `targetSubdir == "loras"` 的文件名集合。"""
    data = json.loads(_STARTER_PACK_PATH.read_text(encoding="utf-8"))
    return {
        entry["file"]
        for pack in data["packs"]
        for entry in pack.get("files", [])
        if entry.get("targetSubdir") == _LORAS_SUBDIR
    }


# ── 默认档（t2v/r2v 为 True，lipsync 为 False 哨兵） ─────────────────────


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_默认闪电LoRA开关_按产品口径(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    node = workflows[workflow_id][_SWITCH_NODE]
    expected = _DEFAULT_LORA_ENABLED[workflow_id]

    assert node["class_type"] == _SWITCH_CLASS_TYPE, (
        f"{workflow_id}.json 节点 {_SWITCH_NODE} 期望 class_type={_SWITCH_CLASS_TYPE!r}，"
        f"实际 {node['class_type']!r}"
    )

    actual = node["inputs"]["value"]
    # 用 `is` 而不是 `==`：布尔档位必须真是 bool（1/0 也算错）。
    assert actual is expected, (
        f"{workflow_id}.json 节点 {_SWITCH_NODE}（Enable Lightning LoRA）"
        f"inputs.value 期望 {expected!r}，实际 {actual!r}"
    )


# ── 两条分支的步数 ───────────────────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_true分支步数_每种工作流各自钉住(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    node = workflows[workflow_id][_TRUE_STEPS_NODE]
    expected = _TRUE_BRANCH_STEPS[workflow_id]

    assert node["class_type"] == _STEPS_CLASS_TYPE, (
        f"{workflow_id}.json 节点 {_TRUE_STEPS_NODE} 期望 class_type={_STEPS_CLASS_TYPE!r}，"
        f"实际 {node['class_type']!r}"
    )
    assert node["inputs"]["value"] == expected, (
        f"{workflow_id}.json 节点 {_TRUE_STEPS_NODE}（true 分支步数）"
        f"inputs.value 期望 {expected}，实际 {node['inputs']['value']!r}"
    )


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_false分支步数_三件都20步(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    node = workflows[workflow_id][_FALSE_STEPS_NODE]

    assert node["class_type"] == _STEPS_CLASS_TYPE, (
        f"{workflow_id}.json 节点 {_FALSE_STEPS_NODE} 期望 class_type={_STEPS_CLASS_TYPE!r}，"
        f"实际 {node['class_type']!r}"
    )
    assert node["inputs"]["value"] == _FALSE_BRANCH_STEPS, (
        f"{workflow_id}.json 节点 {_FALSE_STEPS_NODE}（false 分支步数）"
        f"inputs.value 期望 {_FALSE_BRANCH_STEPS}，实际 {node['inputs']['value']!r}"
    )


# ── 两个 switch 的接线 ───────────────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_模型switch接线_开关选LoRA或原UNet(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    node = workflows[workflow_id][_MODEL_SWITCH_NODE]
    inputs = node["inputs"]

    assert node["class_type"] == _SWITCH_CLASS_NAME, (
        f"{workflow_id}.json 节点 {_MODEL_SWITCH_NODE} 期望 class_type={_SWITCH_CLASS_NAME!r}，"
        f"实际 {node['class_type']!r}"
    )
    assert inputs["switch"] == [_SWITCH_NODE, 0], (
        f"{workflow_id}.json 节点 {_MODEL_SWITCH_NODE} 的 switch 应指向 "
        f"{[_SWITCH_NODE, 0]!r}，实际 {inputs['switch']!r}"
    )
    assert inputs["on_true"] == [_LORA_NODE, 0], (
        f"{workflow_id}.json 节点 {_MODEL_SWITCH_NODE} 的 on_true（LoRA 分支）应指向 "
        f"{[_LORA_NODE, 0]!r}，实际 {inputs['on_true']!r}"
    )
    assert inputs["on_false"] == [_BASE_UNET_NODE, 0], (
        f"{workflow_id}.json 节点 {_MODEL_SWITCH_NODE} 的 on_false（原 UNet 分支）应指向 "
        f"{[_BASE_UNET_NODE, 0]!r}，实际 {inputs['on_false']!r}"
    )


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_步数switch接线_开关选快速或20步(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    node = workflows[workflow_id][_STEPS_SWITCH_NODE]
    inputs = node["inputs"]

    assert node["class_type"] == _SWITCH_CLASS_NAME, (
        f"{workflow_id}.json 节点 {_STEPS_SWITCH_NODE} 期望 class_type={_SWITCH_CLASS_NAME!r}，"
        f"实际 {node['class_type']!r}"
    )
    assert inputs["switch"] == [_SWITCH_NODE, 0], (
        f"{workflow_id}.json 节点 {_STEPS_SWITCH_NODE} 的 switch 应指向 "
        f"{[_SWITCH_NODE, 0]!r}，实际 {inputs['switch']!r}"
    )
    assert inputs["on_true"] == [_TRUE_STEPS_NODE, 0], (
        f"{workflow_id}.json 节点 {_STEPS_SWITCH_NODE} 的 on_true（快速分支）应指向 "
        f"{[_TRUE_STEPS_NODE, 0]!r}，实际 {inputs['on_true']!r}"
    )
    assert inputs["on_false"] == [_FALSE_STEPS_NODE, 0], (
        f"{workflow_id}.json 节点 {_STEPS_SWITCH_NODE} 的 on_false（20 步分支）应指向 "
        f"{[_FALSE_STEPS_NODE, 0]!r}，实际 {inputs['on_false']!r}"
    )


# ── LoRA 加载节点 ────────────────────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_LoRA节点_从原UNet加载且文件名逐字匹配(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    node = workflows[workflow_id][_LORA_NODE]
    inputs = node["inputs"]
    expected_name = _LORA_FILENAME[workflow_id]

    assert node["class_type"] == _LORA_CLASS_NAME, (
        f"{workflow_id}.json 节点 {_LORA_NODE} 期望 class_type={_LORA_CLASS_NAME!r}，"
        f"实际 {node['class_type']!r}"
    )
    assert inputs["model"] == [_BASE_UNET_NODE, 0], (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 model 应指向原 UNet "
        f"{[_BASE_UNET_NODE, 0]!r}，实际 {inputs['model']!r}"
    )
    assert inputs["lora_name"] == expected_name, (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 lora_name 期望 {expected_name!r}，"
        f"实际 {inputs['lora_name']!r}"
    )


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_lora名必须是裸文件名(
    workflows: dict[str, dict[str, Any]], workflow_id: str
) -> None:
    """工作流里的 LoRA 名会直接拼进 ComfyUI 的 loras 目录查找——带路径就是串目录。"""
    name = workflows[workflow_id][_LORA_NODE]["inputs"]["lora_name"]

    assert isinstance(name, str) and name, (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 lora_name 必须是非空字符串，实际 {name!r}"
    )
    assert "/" not in name and "\\" not in name, (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 lora_name 只能是裸文件名（不许带目录），"
        f"实际 {name!r}"
    )
    assert ".." not in name, (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 lora_name 不许含 `..`，实际 {name!r}"
    )
    assert not re.match(r"^[A-Za-z]:", name), (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 lora_name 不许带盘符，实际 {name!r}"
    )


# ── 打包清单条目（静态；运行期缺件交给 ComfyUI node_errors） ─────────────


@pytest.mark.parametrize("workflow_id", _WORKFLOW_IDS)
def test_lora在starter清单登记为loras文件(
    workflows: dict[str, dict[str, Any]],
    starter_loras: set[str],
    workflow_id: str,
) -> None:
    # 空集合说明 starter.json 形状被改坏（字段改名/层级变动），否则下面的 in 断言会
    # 变成永远失败或永远"看似通过"——先钉住集合本身非空。
    assert starter_loras, (
        f"{_STARTER_PACK_PATH} 里没有 targetSubdir == {_LORAS_SUBDIR!r} 的登记，"
        "说明清单形状变了，本测试的前提失效"
    )

    name = workflows[workflow_id][_LORA_NODE]["inputs"]["lora_name"]
    assert name in starter_loras, (
        f"{workflow_id}.json 节点 {_LORA_NODE} 的 lora_name {name!r} 未在 "
        f"{_STARTER_PACK_PATH} 的任何 pack 里以 targetSubdir={_LORAS_SUBDIR!r} 登记"
    )

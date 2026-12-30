r"""B4b-1／B4b-2：FLUX3 四编辑＋t2i 接入官方 prompt upsampler（静态真读盘）。

## 链路（i2i 四份）

    raw.value --\
                 fmt(f_string＝官方 i2i 模板) --> up.prompt
    sys.value --/                                 up.system_prompt
    up_clip -------------------------------------> up.clip
    load_source ---------------------------------> up.image
                                                   up.generated_text --> pos.text
                                                                          ↓
                                                        reference_latents.positive

## 链路（t2i，官方无 image 口、无 fmt）

    raw.value --------------------------------> up.prompt
    sys.value（官方 t2i 3404 字） -------------> up.system_prompt
    up_clip ----------------------------------> up.clip
                                               up.generated_text --> pos.text

## 判据来源（E100；本测试**不读仓外数据**）

- 官方 i2i system prompt：E100 记录 10.12 的官方模板与采样参数——
  `i2i` 键（2677 字，sha256 `95cec384…dd3bf`）与 `t2i` 键（3404 字，
  sha256 `8b235a42…5ab6f`）。两段 system prompt 已内嵌在五份工作流的 `sys.inputs.value`；
  本测试只认**仓内字节**——内嵌期望的 sha256 与长度。
- 官方 i2i 模板与采样参数：E100 记录 10.12 的 `flux3_klein_int8_i2i` 工作流
  `Prompt Upsampler` 子图（`TextGenerate` 的 `widgets_values_named`：`sampling_mode`
  on 的**扁平**键；`sampling_mode.seed = 758781618552631`）。

## 为什么 sampling_mode 必须扁平

ComfyUI 0.42.1 的 `TextGenerate.execute` 把 `sampling_mode` 当 dict 读
（`comfy_extras/nodes_textgen.py` 的 `sampling_mode.get("sampling_mode")`），
但 API 提交格式里 DynamicCombo 要的是「选择器 + 点前缀子键」：
`"sampling_mode": "on"` ＋ `"sampling_mode.temperature": ...`。写成一个嵌套 dict
会在 0.42.1 报 `missing sampling_mode`。

## 改坏了会怎么红

- 少一个节点／类名写错 ⇒ 节点用例红；
- `sampling_mode` 写成嵌套 dict／改了扁平键 ⇒ 采样参数用例红；
- system prompt 被手写改写 ⇒ 长度/sha 用例红；
- `pos.text` 没接 `["up", 0]` ⇒ 接线用例红；
- 货单把 prompt 指回 `pos.text` 或没声明 legacy 回退 ⇒ 货单用例红；
- 连线指向不存在节点／上采样器链不可达 ⇒ 结构用例红。
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Final

import pytest

from engines.workflow_library import Workflow, WorkflowLibrary

_WORKFLOW_DIR: Final = Path(__file__).resolve().parents[2] / "comfyui-workflows"

# 四份图像编辑工作流（i2i：带参考图与 fmt 包装）。
EDITING_WORKFLOW_IDS: Final = (
    "flux3_klein_erase",
    "flux3_klein_outpaint",
    "flux3_klein_remove_bg",
    "flux3_klein_redraw",
)
# t2i 是 B4b-2 的第五份：官方 t2i 模板**无 image 口、无 fmt**，raw 直连 up.prompt。
T2I_WORKFLOW_ID: Final = "flux3_klein_t2i"
UPSAMPLER_WORKFLOW_IDS: Final = EDITING_WORKFLOW_IDS + (T2I_WORKFLOW_ID,)

# 官方 prompt upsampler 权重（E100 记录 10.12 的 gated 文件名）。
UPSAMPLER_CLIP_NAME: Final = "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors"

# 官方 system prompt 的仓内字节判据（内容嵌在 sys.inputs.value）。
OFFICIAL_I2I_SYSTEM_PROMPT_LENGTH: Final = 2677
OFFICIAL_I2I_SYSTEM_PROMPT_SHA256: Final = (
    "95cec384d5b6d341caa9fb3f2c7ca45ee80c2364b3a95d4044aebf976f6dd3bf"
)
OFFICIAL_T2I_SYSTEM_PROMPT_LENGTH: Final = 3404
OFFICIAL_T2I_SYSTEM_PROMPT_SHA256: Final = (
    "8b235a421bce2213d11ada01f5a1244443dd72303ffbb4cc9e5a0d8b0de5ab6f"
)

# 官方 i2i 模板（StringFormat.f_string）。
OFFICIAL_I2I_F_STRING: Final = (
    "Reference images follow in order (the first image, the second image, ...).\n"
    "User request: {a}\n"
    "Output the caption."
)

# 官方 i2i 采样参数（TextGenerate 的 widgets_values_named；seed 来自官方模板）。
OFFICIAL_UPSAMPLER_SEED: Final = 758781618552631

# raw.value 的模板默认。erase/redraw 路由会发 prompt（空串等注入）；
# outpaint/remove_bg 路由**不发 prompt**，必须保留旧的固定指令，否则上采样器
# 收到空用户请求、旧扩边/去背指令丢失。两段文本取自 B4b-1 前的 pos.text。
RAW_DEFAULTS: Final[dict[str, str]] = {
    "flux3_klein_erase": "",
    "flux3_klein_outpaint": (
        "Continue the scene beyond the existing image borders, matching the existing "
        "perspective, lighting, colors and photographic medium. Fill the new areas "
        "naturally. Keep the original photo region unchanged."
    ),
    "flux3_klein_remove_bg": (
        "Remove the background completely and keep only the main subject on a plain "
        "white background. Preserve hair strands, fabric edges and fine detail. "
        "Do not invent a new background."
    ),
    "flux3_klein_redraw": "",
    "flux3_klein_t2i": "",
}

# 官方 TextGenerate 在 sampling_mode="on" 下的扁平输入。
_SAMPLING_INPUTS: Final[dict[str, Any]] = {
    "clip": ["up_clip", 0],
    "max_length": 3584,
    "thinking": False,
    "use_default_template": True,
    "mtp": "off",
    "system_prompt": ["sys", 0],
    "sampling_mode": "on",
    "sampling_mode.temperature": 1,
    "sampling_mode.top_k": 1,
    "sampling_mode.top_p": 0.95,
    "sampling_mode.min_p": 0,
    "sampling_mode.repetition_penalty": 1,
    "sampling_mode.presence_penalty": 0,
    "sampling_mode.seed": OFFICIAL_UPSAMPLER_SEED,
}
# i2i：参考图顺序模板 + 源图口。
EDITING_UP_INPUTS: Final[dict[str, Any]] = {
    **_SAMPLING_INPUTS,
    "prompt": ["fmt", 0],
    "image": ["load_source", 0],
}
# t2i：官方无 image 口、无 StringFormat，raw 直连 up.prompt。
T2I_UP_INPUTS: Final[dict[str, Any]] = {
    **_SAMPLING_INPUTS,
    "prompt": ["raw", 0],
}
EXPECTED_UP_INPUTS: Final[dict[str, dict[str, Any]]] = {
    **{workflow_id: EDITING_UP_INPUTS for workflow_id in EDITING_WORKFLOW_IDS},
    T2I_WORKFLOW_ID: T2I_UP_INPUTS,
}

# 五份货单的**唯一**改动：prompt 主落点 -> raw.value。
# 其余 params／ignored_params 必须一字不动（下表的期望值＝B4b-1 改动前的盘上内容）。
_EXPECTED_PARAMS: Final[dict[str, dict[str, Any]]] = {
    "flux3_klein_erase": {
        "source": {"node": "load_source", "input": "image"},
        "image_paths": {"node": "load_source", "input": "image"},
        "prompt": {"node": "raw", "input": "value"},
        "seed": {"node": "sampler", "input": "seed"},
        "width": {
            "spots": [
                {"node": "latent", "input": "width"},
                {"node": "model_sampling", "input": "width"},
            ]
        },
        "height": {
            "spots": [
                {"node": "latent", "input": "height"},
                {"node": "model_sampling", "input": "height"},
            ]
        },
    },
    "flux3_klein_outpaint": {
        "source": {"node": "load_source", "input": "image"},
        "image_paths": {"node": "load_source", "input": "image"},
        "prompt": {"node": "raw", "input": "value"},
        "seed": {"node": "sampler", "input": "seed"},
    },
    "flux3_klein_remove_bg": {
        "source": {"node": "load_source", "input": "image"},
        "image_paths": {"node": "load_source", "input": "image"},
        "prompt": {"node": "raw", "input": "value"},
    },
    "flux3_klein_redraw": {
        "source": {"node": "load_source", "input": "image"},
        "image_paths": {"node": "load_source", "input": "image"},
        "prompt": {"node": "raw", "input": "value"},
        "seed": {"node": "sampler", "input": "seed"},
    },
    "flux3_klein_t2i": {
        "prompt": {"node": "raw", "input": "value"},
        "aspect_ratio": {"node": "resolution", "input": "aspect_ratio"},
        "megapixels": {"node": "resolution", "input": "megapixels"},
        "seed": {"node": "sampler", "input": "seed"},
    },
}

_EXPECTED_TITLES: Final[dict[str, str]] = {
    "flux3_klein_erase": "擦除（FLUX3 Klein 本地轨——无框纯指令，需在提示词里描述目标）",
    "flux3_klein_outpaint": "扩图（FLUX3 Klein 本地轨——无框扩边，待产品拍板）",
    "flux3_klein_remove_bg": "去背景（FLUX3 Klein 本地轨——白底，非透明）",
    "flux3_klein_redraw": "重绘（FLUX3 Klein·官方管线）",
    "flux3_klein_t2i": "出图（FLUX3 Klein 本地轨——distilled 16 步）",
}

_EXPECTED_IGNORED: Final[dict[str, dict[str, str]]] = {
    "flux3_klein_erase": {
        "bboxes": (
            "FLUX3 无框纯指令版不消费框选区域：请在提示词里描述要擦除的对象"
            "（框约束版受 ComfyUI API 的 editor_state 限制，尚未可用）"
        ),
        "bbox": (
            "FLUX3 无框纯指令版不消费框选区域：请在提示词里描述要擦除的对象"
            "（框约束版受 ComfyUI API 的 editor_state 限制，尚未可用）"
        ),
        "resolution": (
            "FLUX3 本地轨输出尺寸跟随源图比例（长边上限 2048、按 16 取整），"
            "resolution 档位设置不生效"
        ),
        "aspect_ratio": "FLUX3 本地轨输出宽高比跟随源图比例，aspect_ratio 设置不生效",
    },
    "flux3_klein_outpaint": {
        "resolution": "FLUX3 本地轨输出尺寸由工作流模板固定（768×512），分辨率设置暂不生效",
        "aspect_ratio": "FLUX3 本地轨输出宽高比由工作流模板固定，比例设置暂不生效",
    },
    "flux3_klein_remove_bg": {
        "resolution": "FLUX3 本地轨输出尺寸由工作流模板固定（1024×1024），分辨率设置暂不生效",
        "aspect_ratio": "FLUX3 本地轨输出宽高比由工作流模板固定，比例设置暂不生效",
    },
    "flux3_klein_redraw": {
        "bbox": (
            "FLUX3 无框纯指令版不消费框选区域：本次按整图指令重绘，框内/框外不做区分"
            "（框约束版受 ComfyUI API 的 editor_state 限制，尚未可用）"
        ),
        "model": "本地轨固定 FLUX3 Klein 单模型，模型选择仅云端轨生效",
        "resolution": "本地重绘固定输出 1248×1248（官方管线），该参数不生效",
        "aspect_ratio": "本地重绘固定输出 1248×1248（官方管线），该参数不生效",
        "mask": "FLUX3 无框纯指令版不消费蒙版：蒙版输入不会写入工作流",
    },
    "flux3_klein_t2i": {
        "resolution": (
            "FLUX3 工作流不认单个 resolution 串：尺寸由 aspect_ratio"
            "（如 \"16:9 (Widescreen)\"）＋ megapixels 决定，本次 resolution 设置未生效"
        ),
        "filename": "本地轨产物名由工作流 filename_prefix 决定，本次 filename 设置未生效",
    },
}

# `reference_latents` 保持不动：红绘保留 B4a 的官方 resize／1.0 MP，其余 keep resolution。
_EXPECTED_REFERENCE_INPUTS: Final[dict[str, dict[str, Any]]] = {
    "flux3_klein_erase": {
        "positive": ["pos", 0],
        "negative": ["neg", 0],
        "vae": ["vae", 0],
        "resolution": "keep resolution",
        "images.image0": ["load_source", 0],
    },
    "flux3_klein_outpaint": {
        "positive": ["pos", 0],
        "negative": ["neg", 0],
        "vae": ["vae", 0],
        "resolution": "keep resolution",
        "images.image0": ["load_source", 0],
    },
    "flux3_klein_remove_bg": {
        "positive": ["pos", 0],
        "negative": ["neg", 0],
        "vae": ["vae", 0],
        "resolution": "keep resolution",
        "images.image0": ["load_source", 0],
    },
    "flux3_klein_redraw": {
        "positive": ["pos", 0],
        "negative": ["neg", 0],
        "vae": ["vae", 0],
        "resolution": "resize",
        "resolution.megapixels": 1.0,
        "images.image0": ["load_source", 0],
    },
}


def _load_api(workflow_id: str) -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{workflow_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _load_manifest(workflow_id: str) -> dict[str, Any]:
    path = _WORKFLOW_DIR / f"{workflow_id}.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _node(api: dict[str, Any], node_id: str) -> dict[str, Any]:
    assert node_id in api, f"工作流里没有节点 {node_id!r}"
    node = api[node_id]
    assert isinstance(node, dict), f"节点 {node_id!r} 不是对象：{node!r}"
    return node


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
            if (
                isinstance(value, list)
                and len(value) == 2
                and value[0] in api
            ):
                stack.append(value[0])
    return reachable


# ── 1. 五节点存在且类名正确 ─────────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_五份工作流都接了上采样器节点(workflow_id: str) -> None:
    api = _load_api(workflow_id)
    expected = {
        "up_clip": "CLIPLoader",
        "raw": "PrimitiveStringMultiline",
        "sys": "PrimitiveStringMultiline",
        "up": "TextGenerate",
    }
    if workflow_id in EDITING_WORKFLOW_IDS:
        expected["fmt"] = "StringFormat"
    actual = {
        node_id: _node(api, node_id)["class_type"] for node_id in expected
    }
    assert actual == expected, (
        f"{workflow_id} 的上采样器节点不全或类名不对：期望 {expected}，实际 {actual}"
    )
    if workflow_id == T2I_WORKFLOW_ID:
        assert "fmt" not in api, "官方 t2i 模板没有 StringFormat，别自造 i2i 包装"


# ── 2. up_clip ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_上采样器CLIPLoader参数与官方一致(workflow_id: str) -> None:
    node = _node(_load_api(workflow_id), "up_clip")
    assert node["class_type"] == "CLIPLoader"
    assert node["inputs"] == {
        "clip_name": UPSAMPLER_CLIP_NAME,
        "type": "flux3",
        "device": "default",
    }


# ── 3. raw：产品 prompt 落点；不发 prompt 的路由保留旧固定指令 ──────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_raw默认值按路由是否发prompt区分(workflow_id: str) -> None:
    node = _node(_load_api(workflow_id), "raw")
    assert node["class_type"] == "PrimitiveStringMultiline"
    assert set(RAW_DEFAULTS) == set(UPSAMPLER_WORKFLOW_IDS), (
        "RAW_DEFAULTS 必须覆盖五份工作流，漏一份就等于漏一条路由行为"
    )
    assert node["inputs"] == {"value": RAW_DEFAULTS[workflow_id]}, (
        f"{workflow_id} 的 raw 默认值不对：erase/redraw 应为空串（路由发 prompt），"
        "outpaint/remove_bg 必须保留旧固定指令（路由不发 prompt）"
    )


# ── 4. sys：官方系统提示词（i2i/t2i 各一份，只认仓内字节）──────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_sys系统提示词与官方模板逐字一致(workflow_id: str) -> None:
    node = _node(_load_api(workflow_id), "sys")
    assert node["class_type"] == "PrimitiveStringMultiline"
    value = node["inputs"]["value"]
    assert isinstance(value, str)
    encoded = value.encode("utf-8")
    if workflow_id == T2I_WORKFLOW_ID:
        expected_length = OFFICIAL_T2I_SYSTEM_PROMPT_LENGTH
        expected_sha = OFFICIAL_T2I_SYSTEM_PROMPT_SHA256
        expected_start = "You are the prompt upsampler of a text-to-image model."
        expected_end = "Output only the caption."
    else:
        expected_length = OFFICIAL_I2I_SYSTEM_PROMPT_LENGTH
        expected_sha = OFFICIAL_I2I_SYSTEM_PROMPT_SHA256
        expected_start = "You are the prompt upsampler of an image-editing model."
        expected_end = "Output only the instruction."
    assert len(value) == expected_length, (
        f"system prompt 长度应为 {expected_length}，"
        f"实际 {len(value)}——禁止手写/改写官方原文"
    )
    assert len(encoded) == expected_length
    digest = hashlib.sha256(encoded).hexdigest()
    assert digest == expected_sha, (
        f"system prompt sha256 应为 {expected_sha}，"
        f"实际 {digest}——原文已被改动"
    )
    assert value.startswith(expected_start)
    assert value.endswith(expected_end)


# ── 5. fmt：官方 i2i 模板与 raw 接线 ─────────────────────────────────────


@pytest.mark.parametrize("workflow_id", EDITING_WORKFLOW_IDS)
def test_StringFormat模板与raw接线逐字(workflow_id: str) -> None:
    node = _node(_load_api(workflow_id), "fmt")
    assert node["class_type"] == "StringFormat"
    assert node["inputs"] == {
        "f_string": OFFICIAL_I2I_F_STRING,
        "values.a": ["raw", 0],
    }, (
        "fmt 必须是官方 i2i 模板逐字，且 values.a 接 raw 的输出 0"
    )


def test_t2i无StringFormat且raw直连上采样器() -> None:
    """官方 t2i 的 TextGenerate.prompt 直接接用户 prompt，没有 i2i 的 fmt 包装。"""
    api = _load_api(T2I_WORKFLOW_ID)
    assert "fmt" not in api, "官方 t2i 模板没有 StringFormat"
    up = _node(api, "up")
    assert up["inputs"]["prompt"] == ["raw", 0], (
        "t2i 的 up.prompt 必须直连 raw 输出 0"
    )


# ── 6. up：TextGenerate 官方参数（sampling_mode 扁平键）──────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_TextGenerate参数与官方扁平sampling一致(workflow_id: str) -> None:
    node = _node(_load_api(workflow_id), "up")
    assert node["class_type"] == "TextGenerate"
    expected = EXPECTED_UP_INPUTS[workflow_id]
    assert node["inputs"] == expected, (
        f"{workflow_id} 的 TextGenerate 参数与官方模板不一致："
        f"{json.dumps(node['inputs'], ensure_ascii=False, sort_keys=True)}"
    )
    if workflow_id == T2I_WORKFLOW_ID:
        assert "image" not in node["inputs"], (
            "官方 t2i 的 TextGenerate.image 输入未接（无参考图），不许自造 image 口"
        )
    # 0.42.1 的 DynamicCombo：选择器是字符串，子参数是点前缀扁平键；
    # 写成嵌套 dict 会报 missing sampling_mode。
    assert isinstance(node["inputs"]["sampling_mode"], str), (
        "sampling_mode 必须是字符串 'on'，不是嵌套 dict"
    )
    assert not any(
        isinstance(value, dict) for value in node["inputs"].values()
    ), "TextGenerate 的输入里不许出现嵌套 dict（sampling_mode 要扁平键）"
    assert node["inputs"]["sampling_mode.temperature"] == 1
    assert node["inputs"]["sampling_mode.top_k"] == 1
    assert node["inputs"]["sampling_mode.top_p"] == 0.95
    assert node["inputs"]["sampling_mode.min_p"] == 0
    assert node["inputs"]["sampling_mode.repetition_penalty"] == 1
    assert node["inputs"]["sampling_mode.presence_penalty"] == 0
    assert node["inputs"]["sampling_mode.seed"] == OFFICIAL_UPSAMPLER_SEED


# ── 7. pos：正向编码改接 up；clip 仍接 4B ────────────────────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_正向编码改接上采样器且clip仍接4B(workflow_id: str) -> None:
    node = _node(_load_api(workflow_id), "pos")
    assert node["class_type"] == "CLIPTextEncode"
    assert node["inputs"] == {"clip": ["clip", 0], "text": ["up", 0]}, (
        "pos.text 必须改成 ['up', 0]（上采样器输出），pos.clip 仍接 4B 文本编码器"
    )


# ── 8. neg／reference_latents 不动 ──────────────────────────────────────


@pytest.mark.parametrize("workflow_id", EDITING_WORKFLOW_IDS)
def test_负向与参考图条件保持原样(workflow_id: str) -> None:
    api = _load_api(workflow_id)
    neg = _node(api, "neg")
    assert neg["class_type"] == "CLIPTextEncode"
    assert neg["inputs"] == {"clip": ["clip", 0], "text": ""}

    reference = _node(api, "reference_latents")
    assert reference["class_type"] == "ReferenceMultiLatent"
    assert reference["inputs"] == _EXPECTED_REFERENCE_INPUTS[workflow_id]
    # 参考图仍直连源图加载器（upsampler 只是文本侧增强，不改图像条件）。
    assert _node(api, "load_source")["class_type"] == "LoadImage"


def test_t2i负向保持且无参考图节点() -> None:
    """t2i 无源图：不该出现 ReferenceMultiLatent／LoadImage，负向仍是固定空串。"""
    api = _load_api(T2I_WORKFLOW_ID)
    neg = _node(api, "neg")
    assert neg["class_type"] == "CLIPTextEncode"
    assert neg["inputs"] == {"clip": ["clip", 0], "text": ""}
    assert "reference_latents" not in api
    assert "load_source" not in api


# ── 9. 货单：主落点 raw、legacy 回退 pos、其余一字不动 ────────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_货单params与ignored其余一字不动(workflow_id: str) -> None:
    manifest = _load_manifest(workflow_id)
    assert set(manifest) == {
        "title",
        "media_type",
        "params",
        "ignored_params",
        "legacy_params",
    }, f"{workflow_id} 货单顶层键被增删：{sorted(manifest)}"
    assert manifest["title"] == _EXPECTED_TITLES[workflow_id]
    assert manifest["media_type"] == "image"
    assert manifest["params"] == _EXPECTED_PARAMS[workflow_id], (
        f"{workflow_id} 的 params 除 prompt 落点外不许改动："
        f"{json.dumps(manifest['params'], ensure_ascii=False, sort_keys=True)}"
    )
    assert manifest["ignored_params"] == _EXPECTED_IGNORED[workflow_id], (
        f"{workflow_id} 的 ignored_params 必须一字不动"
    )


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_货单prompt主落点raw且legacy回退pos(workflow_id: str) -> None:
    manifest = _load_manifest(workflow_id)
    assert manifest["params"]["prompt"] == {"node": "raw", "input": "value"}
    assert manifest["legacy_params"] == {
        "prompt": {"node": "pos", "input": "text"}
    }, "legacy_params 只兼容旧用户工作流的 pos.text，不是第二条主声明"


# ── 10. Library 真加载与注入行为 ────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_五份工作流与货单可被WorkflowLibrary加载(workflow_id: str) -> None:
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(workflow_id)
    assert workflow.manifest is not None
    prompt_spots = [
        (spot.node_id, spot.input_name)
        for spot in workflow.manifest.params["prompt"].spots
    ]
    assert prompt_spots == [("raw", "value")]
    legacy_spots = [
        (spot.node_id, spot.input_name)
        for spot in workflow.manifest.legacy_params["prompt"].spots
    ]
    assert legacy_spots == [("pos", "text")]


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_注入写raw且不覆盖pos的上采样器接线(workflow_id: str) -> None:
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(workflow_id)
    injected = WorkflowLibrary(root=_WORKFLOW_DIR).inject(
        workflow, {"prompt": "把红底换成晚霞"}
    )
    assert injected["raw"]["inputs"]["value"] == "把红底换成晚霞"
    assert injected["pos"]["inputs"]["text"] == ["up", 0], (
        "注入 prompt 不许把 pos.text 的 upsampler 连线改成字面量"
    )
    if workflow_id in EDITING_WORKFLOW_IDS:
        assert injected["fmt"]["inputs"]["values.a"] == ["raw", 0]
    else:
        assert "fmt" not in injected
        assert injected["up"]["inputs"]["prompt"] == ["raw", 0]


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_旧用户工作流缺raw时回退写pos_text(workflow_id: str) -> None:
    """B4b-1a shim 的真实货单路径：旧文件没有 raw ⇒ 回退 pos.text。"""
    library = WorkflowLibrary(root=_WORKFLOW_DIR)
    workflow = library.load(workflow_id)
    old_api = copy.deepcopy(workflow.api)
    old_api.pop("raw")
    old_workflow = Workflow(
        workflow_id=workflow.workflow_id,
        api=old_api,
        manifest=workflow.manifest,
    )
    injected = library.inject(old_workflow, {"prompt": "旧用户提示词"})
    assert injected["pos"]["inputs"]["text"] == "旧用户提示词"


# ── 11. 结构完整性 ──────────────────────────────────────────────────────


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_所有连线都指向存在的节点(workflow_id: str) -> None:
    api = _load_api(workflow_id)
    dangling: list[str] = []
    for node_id, input_name, link in _iter_links(api):
        if link[0] not in api:
            dangling.append(f"{node_id}.{input_name} → {link[0]!r}")
        if not isinstance(link[1], int):
            dangling.append(f"{node_id}.{input_name} 的输出序号不是整数：{link[1]!r}")
    assert dangling == [], f"悬空/非法连线：{dangling}"


@pytest.mark.parametrize("workflow_id", UPSAMPLER_WORKFLOW_IDS)
def test_上采样器链从Save节点可达(workflow_id: str) -> None:
    reachable = _reachable_from_save_nodes(_load_api(workflow_id))
    expected = ("up", "up_clip", "raw", "sys", "pos")
    if workflow_id in EDITING_WORKFLOW_IDS:
        expected += ("fmt", "load_source")
    for node_id in expected:
        assert node_id in reachable, (
            f"{workflow_id} 的节点 {node_id!r} 从 Save* 不可达——上采样器链没接上"
        )

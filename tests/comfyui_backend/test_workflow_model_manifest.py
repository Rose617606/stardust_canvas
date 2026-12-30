"""工作流 ↔ 模型清单完整性闸（P-264）。

## 为什么需要这条闸

`starter.json` 是「用户按清单装完，产品功能就能用」的唯一承诺。跑过：
11 个功能只覆盖 6 个，去背／图层拆分／扩图／超分按钮在真机上报模型缺失。已有的包
清单测试只校验「清单内部自洽」（字段、许可、跨包去重），**不回答工作流要的模型买
齐了没有**——漏一件照样全绿，直到用户点下去。

⇒ 这套判据把「工作流里出现的模型文件名」与「starter.json 包内文件」逐一对账：
不在包内的必须进白名单，白名单每条都要写**理由**与**到期条件**。空到期条件＝永久
豁免，那正是这张白名单最容易退化成「什么都放行」的形态。

## 遍历口径

- 只看 `comfyui-workflows/*.json`（排除 `*.manifest.json` 货单）；
- 模型引用＝节点 `inputs` 里值为字符串，且（键名 ∈ `MODEL_FILE_INPUT_KEYS` 或值以
  模型扩展名结尾）。键名表是**实读发现**的：`bg_removal_name`（BiRefNet）与
  `dit`／`proj_pt`／`emb_pt`／`tcd_encoder`（FlashVSR）都在常见加载器键名之外；
- `test_模型扩展名值的键名必须先登记` 兜住「未来新加载器用新键名」：扩展名遍历保证
  它不会静默漏掉，红测逼人把键名列入进来。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import pytest

from comfyui_backend.model_pack import load_manifest

_REPOSITORY_ROOT: Final = Path(__file__).resolve().parents[2]
_WORKFLOW_DIR: Final = _REPOSITORY_ROOT / "comfyui-workflows"
_STARTER_MANIFEST_PATH: Final = (
    _REPOSITORY_ROOT / "packaging" / "model-packs" / "starter.json"
)
_MANIFEST_SUFFIX: Final = ".manifest.json"

# ComfyUI 各加载器可能落盘的模型文件扩展名（含旧式 .pt/.ckpt/.bin）。
MODEL_FILE_EXTENSIONS: Final = (
    ".safetensors",
    ".pth",
    ".pt",
    ".ckpt",
    ".bin",
    ".gguf",
    ".sft",
)

# 实读 `comfyui-workflows/*.json` 得到的模型名输入键（P-264 遍历，勿删条目）。
MODEL_FILE_INPUT_KEYS: Final = frozenset(
    {
        # 官方常用加载器
        "ckpt_name",
        "model_name",
        "lora_name",
        "vae_name",
        "clip_name",
        # ComfyUI 原生 DualCLIPLoader（`sdxl_inpaint_outpaint` 的 CLIP-L/CLIP-G 双件）
        "clip_name1",
        "clip_name2",
        "unet_name",
        "control_net_name",
        "style_model_name",
        "clip_vision_name",
        # ComfyUI 原生去背加载器（`birefnet_remove_bg`）
        "bg_removal_name",
        # ComfyUI-FlashVSR 自定义节点（`flashvsr_upscale`）
        "dit",
        "proj_pt",
        "emb_pt",
        "tcd_encoder",
    }
)


@dataclass(frozen=True)
class WhitelistedModel:
    """明确不随包安装的模型：必须写清「为什么」与「什么时候到期」。"""

    name: str
    reason: str
    expires_when: str


# 白名单只收两类：待产品/法务判定的阻断项，以及未挂路由、不随产品分发的欠账。
# 每条都必须能回答「谁、依据什么、什么条件下移除」，否则就是永久豁免。
# Why（P-434）：FlashVSR 四权重（diffusion_pytorch_model_streaming_dmd.safetensors／
# LQ_proj_in.ckpt／TCDecoder.ckpt／posi_prompt.pth）已随包（starter.json），
# 随包节点为 smthemex/ComfyUI_FlashVSR（Apache-2.0）；用户拍板认随包事实，四条豁免删除，
# 由下方「白名单不许与包内文件重叠」用例守住——再有人把已随包文件塞回白名单会立刻红。
WHITELISTED_MODELS: Final = (
    WhitelistedModel(
        name="birefnet.safetensors",
        reason=(
            "仅未挂路由工作流 birefnet_remove_bg 引用"
            "（产品去背走 flux3_klein_remove_bg）"
        ),
        expires_when="若该工作流挂路由则必须入包",
    ),
    WhitelistedModel(
        name="big-lama.pt",
        reason="仅未挂路由工作流引用，不随产品分发",
        expires_when="若该工作流挂路由则必须入包",
    ),
)


def _load_workflow_apis() -> dict[str, dict[str, Any]]:
    """读全部提交格式工作流（`*.manifest.json` 是货单，不是工作流）。"""
    workflows: dict[str, dict[str, Any]] = {}
    for path in sorted(_WORKFLOW_DIR.glob("*.json")):
        if path.name.endswith(_MANIFEST_SUFFIX):
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(payload, dict), f"{path.name} 不是提交格式对象"
        workflows[path.stem] = payload
    assert workflows, f"没扫到任何工作流：{_WORKFLOW_DIR}"
    return workflows


def _iter_model_references(
    api: dict[str, Any],
) -> list[tuple[str, str, str]]:
    """列出 (节点 id, 输入键, 模型文件名)。

    键名命中或扩展名命中都算——后者是防漏网兜底：新加载器换了键名也逃不掉。
    """
    references: list[tuple[str, str, str]] = []
    for node_id, node in api.items():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key, value in inputs.items():
            if not isinstance(value, str):
                continue
            if key in MODEL_FILE_INPUT_KEYS or value.lower().endswith(
                MODEL_FILE_EXTENSIONS
            ):
                references.append((str(node_id), str(key), value))
    return references


def _packaged_model_names() -> set[str]:
    manifest = load_manifest(_STARTER_MANIFEST_PATH)
    return {item.file for pack in manifest.packs for item in pack.files}


def test_工作流引用的每个模型名都在starter包内或白名单() -> None:
    packaged = _packaged_model_names()
    whitelisted = {entry.name for entry in WHITELISTED_MODELS}
    leaks: list[str] = []
    referenced: set[str] = set()

    for workflow_id, api in _load_workflow_apis().items():
        for node_id, key, value in _iter_model_references(api):
            referenced.add(value)
            if value not in packaged and value not in whitelisted:
                leaks.append(f"{workflow_id}:{node_id}.{key} = {value}")

    assert not leaks, (
        "以下模型被工作流引用，但既不在 starter.json 包内、也不在白名单：\n  "
        + "\n  ".join(leaks)
        + "\n补包，或进白名单并写清理由与到期条件。"
    )

    stale = sorted(whitelisted - referenced)
    assert not stale, (
        "白名单条目已不再被任何工作流引用，属于过期豁免，必须删掉：\n  "
        + "\n  ".join(stale)
    )


def test_t2i上采样器权重与starter_flux3包同名同sha() -> None:
    """t2i 的 up_clip 与 starter 的 w4a8 必须是同一件：名字变一处就红。"""
    t2i = _load_workflow_apis()["flux3_klein_t2i"]
    clip_name = t2i["up_clip"]["inputs"]["clip_name"]
    assert clip_name == (
        "qwen3.5_9b_flux3_prompt_upsampler_w4a8.safetensors"
    )
    manifest = load_manifest(_STARTER_MANIFEST_PATH)
    flux3 = next(pack for pack in manifest.packs if pack.id == "flux3-klein")
    item = next(file for file in flux3.files if file.file == clip_name)
    assert item.target_subdir == "text_encoders"
    assert item.size_bytes == 6_724_090_780
    assert item.sha256 == (
        "e5d85a7421d197bf5a12474511936ecabce19a833252f16e9310a983194a4458"
    )


def test_白名单不许与包内文件重叠() -> None:
    overlap = sorted({entry.name for entry in WHITELISTED_MODELS} & _packaged_model_names())
    assert not overlap, (
        "这些文件已在 starter.json 包内，白名单条目过期：\n  " + "\n  ".join(overlap)
    )


@pytest.mark.parametrize(
    "entry", WHITELISTED_MODELS, ids=[entry.name for entry in WHITELISTED_MODELS]
)
def test_白名单条目必须带非空理由与到期条件(entry: WhitelistedModel) -> None:
    assert entry.reason.strip(), (
        f"白名单 {entry.name!r} 缺理由：没有理由的豁免等于默认放行"
    )
    assert entry.expires_when.strip(), (
        f"白名单 {entry.name!r} 缺到期条件：空到期条件＝永久豁免，白名单会退化成什么都放行"
    )


def test_白名单名字不重复() -> None:
    names = [entry.name for entry in WHITELISTED_MODELS]
    assert len(names) == len(set(names)), "白名单里出现重复名字，两份额外承诺会各说各话"


def test_模型扩展名值的键名必须先登记() -> None:
    """扩展名兜底扫到了、但键名没列入 ⇒ 红。

    Why：模型文件输入键名就是「加载器契约」的一部分。新节点用新键名而没人列入时，
    下一个人无法从键名表看出这个键被纳管了；这里逼列入。
    """
    unknown: list[str] = []
    for workflow_id, api in _load_workflow_apis().items():
        for node_id, key, value in _iter_model_references(api):
            if key not in MODEL_FILE_INPUT_KEYS:
                unknown.append(f"{workflow_id}:{node_id}.{key} = {value}")
    assert not unknown, (
        "以下模型文件输入的键名未登记进 MODEL_FILE_INPUT_KEYS：\n  "
        + "\n  ".join(unknown)
    )


def test_starter清单确实被这把闸读到() -> None:
    """防「闸扫了个空」：真实清单必须至少覆盖一个工作流模型。"""
    assert _STARTER_MANIFEST_PATH.is_file()
    packaged = _packaged_model_names()
    referenced = {
        value
        for api in _load_workflow_apis().values()
        for _node_id, _key, value in _iter_model_references(api)
    }
    assert packaged & referenced, "starter.json 与工作流没有任何交集——清单路径或扫描口径坏了"

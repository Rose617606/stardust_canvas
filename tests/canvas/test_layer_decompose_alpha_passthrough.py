r"""P-371 行为测试：图层拆分的 alpha 在**本地轨落盘那一跳**字节不变。

## 本文件回答的问题

图层拆分出的 alpha 里应当有"背景透明＋主体完整"。本文件把**能离线证明的两段**钉住，
一段是后处理，一段是工作流节点：

1. **后处理不丢 alpha**：`LocalMediaEditor` 的 `output_dir` 分支把 ComfyUI `/view`
   回的字节直接 `write_bytes`（`src/canvas/media_editor_local.py` 的 `_publish`），
   不缩放、不重编码、不合成背景。⇒ 文件里的 alpha 就是模型输出里的 alpha。
2. **工作流按固定模板切层**：`qwen_image_layered.json` 的
   `LatentCut(dim=t, index=1)` 丢掉 composite 那一帧、`LatentCutToBatch(dim=t,
   slice_size=1)` 把 N 层转成 N 张；VAE 必须是 layered 专用权重。任何一格漂走，
   输出就不再是"模型原意的 N 层"。

## 边界（别读成"P-371 已修"）

真机产物里那层"很淡的残影"（E95）**不在本文件的覆盖面**：
那是模型输出本身，需要真 GPU 复验。本文件只证明"本地轨代码没有把 alpha 弄丢"，
不证明"模型分得好"。

## 另一条已证的输入面

模型把 `text` 当**源图内容描述**，不是"拆几层"的指令。判据：
同一提示词下产物画的是提示词描述的内容（海边女子），而不是源图（UI 截图
`02-home-1440.png`）的内容 ⇒ 提示词描述的是"要生成什么"，不是"从源图拆什么"。
工作流里残留的测试图描述会**静默描述错的画面**，工作流文件里这个值已清成
空串（`test_图层拆分工作流_仍按官方模板丢composite并逐层切批` 钉住）。产品侧"提示词框该写什么"是
P-365／P-370 的产品决定，不在本文件的验证范围。
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image

from canvas.media_editor import (
    INPUT_ROLE_SOURCE,
    OPERATION_LAYER_DECOMPOSE,
    MediaEditJob,
    MediaInput,
)
from canvas.media_editor_local import LocalMediaEditor
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary

_PROMPT_ID = "p-layered-0001"
_UPLOADED_NAME = "src-0001.png"
_LAYER_NAMES = ("layer_00.png", "layer_01.png")

# 仓库里的真工作流目录（由 `tests/canvas/` 上溯两级再加 `comfyui-workflows/`）。
_REPO_WORKFLOW_ROOT = Path(__file__).resolve().parents[2] / "comfyui-workflows"


def _rgba_png(*, opaque_box: tuple[int, int, int, int]) -> bytes:
    """一张带 alpha 的小图：默认全透明，指定矩形不透明，另加 1–3 的背景噪声。

    Why 加噪声：真机产物的透明背景上带 alpha=1–3 的不可见噪声——这层噪声
    恰好是"alpha 有没有被改写"最灵敏的探针（重编码/合成会把它抹平，
    断言会当场红）。
    """
    image = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    pixels = image.load()
    for y in range(48):
        for x in range(64):
            pixels[x, y] = (30, 40, 50, (x + y) % 4)  # 0–3 的背景噪声
    for y in range(opaque_box[1], opaque_box[3]):
        for x in range(opaque_box[0], opaque_box[2]):
            pixels[x, y] = (220, 180, 140, 255)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _layer_payloads() -> dict[str, bytes]:
    """两层产物：背景层（大片不透明）＋主体层（中间一块，其余透明）。"""
    return {
        _LAYER_NAMES[0]: _rgba_png(opaque_box=(0, 0, 64, 48)),
        _LAYER_NAMES[1]: _rgba_png(opaque_box=(16, 12, 48, 36)),
    }


def _write_workflow(root: Path) -> None:
    """一条最小的图层拆分工作流＋货单（真解析、真注入；只把 ComfyUI 换成替身）。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "qwen_image_layered.json").write_text(
        json.dumps(
            {"9": {"class_type": "SaveImage", "inputs": {"images": ["8", 0]}}}
        ),
        encoding="utf-8",
    )
    (root / "qwen_image_layered.manifest.json").write_text(
        json.dumps(
            {
                "title": "图层拆分",
                "media_type": "image",
                "params": {"source": {"node": "9", "input": "images"}},
            }
        ),
        encoding="utf-8",
    )


def _comfy_stub(payloads: dict[str, bytes]) -> httpx.MockTransport:
    """四跳替身：上传 / 提交 / 历史 / 取货；`/view` 按 filename 回对应字节。"""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/upload/image":
            return httpx.Response(
                200, json={"name": _UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == "/prompt":
            return httpx.Response(200, json={"prompt_id": _PROMPT_ID})
        if path.startswith("/history/"):
            return httpx.Response(
                200,
                json={
                    _PROMPT_ID: {
                        "status": {"completed": True, "status_str": "success"},
                        "outputs": {
                            "9": {
                                "images": [
                                    {
                                        "filename": name,
                                        "subfolder": "",
                                        "type": "output",
                                    }
                                    for name in payloads
                                ]
                            }
                        },
                    }
                },
            )
        if path == "/view":
            filename = request.url.params.get("filename")
            if filename not in payloads:
                raise AssertionError(f"取货要的文件不在夹具里：{filename}")
            return httpx.Response(200, content=payloads[filename])
        raise AssertionError(f"替身没摆这一跳：{path}")

    return httpx.MockTransport(handler)


async def test_图层拆分_RGBA产物过了本地轨一个字节都不变(tmp_path: Path) -> None:
    """★ P-371 的"后处理"这一层：`/view` 的字节 == 落盘文件字节，alpha 直方图一致。"""
    workflow_root = tmp_path / "comfyui-workflows"
    _write_workflow(workflow_root)
    payloads = _layer_payloads()
    http = httpx.AsyncClient(transport=_comfy_stub(payloads))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(workflow_root),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    source = tmp_path / "src.png"
    source.write_bytes(b"source-bytes")
    out_dir = tmp_path / "out"

    result = await editor.run(
        MediaEditJob(
            operation=OPERATION_LAYER_DECOMPOSE,
            inputs=(MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),),
            output_dir=str(out_dir),
        )
    )

    assert [Path(path).name for path in result.outputs] == list(_LAYER_NAMES)
    for path, name in zip(result.outputs, _LAYER_NAMES, strict=True):
        landed = Path(path).read_bytes()
        assert landed == payloads[name], f"{name} 被重编码/合成过——alpha 不再原样"
        with Image.open(io.BytesIO(landed)) as opened:
            assert opened.mode == "RGBA", f"{name} 丢了 alpha 通道"
            landed_alpha = opened.getchannel("A").tobytes()
        with Image.open(io.BytesIO(payloads[name])) as source_image:
            source_alpha = source_image.getchannel("A").tobytes()
        assert landed_alpha == source_alpha, f"{name} 的 alpha 像素被改过"


def test_图层拆分工作流_仍按官方模板丢composite并逐层切批() -> None:
    """★ P-371 的"工作流节点"这一层：切层语义按固定模板逐格钉死，防静默漂移。

    关键节点参数的期望值：
    `KSampler [0, "randomize", 20, 2.5, "euler", "simple", 1]`、
    `LatentCut ["t", 1, 16384]`、`LatentCutToBatch ["t", 1]`、
    `EmptyQwenImageLayeredLatentImage [.., 2, 1]`、VAE＝`qwen_image_layered_vae`。
    """
    workflow: dict[str, Any] = json.loads(
        (_REPO_WORKFLOW_ROOT / "qwen_image_layered.json").read_text(encoding="utf-8")
    )

    # ★ P-371 的输入面：模型把 `text` 当**源图内容描述**用（不是"拆几层"的指令）。
    # 工作流里若残留一张测试图（海边女子）的描述——源图换成别的，它会静默描述错的
    # 画面（例如源图是 UI 截图，产物却是海边女子）。这个值是空串才安全；
    # 产品路径该给描述时由调用方现给。
    assert workflow["116"]["inputs"]["value"] == "", (
        "node 116 的默认提示词必须是空串（官方模板同格）；"
        "残留某张测试图的描述会把别的源图拆成那张图的内容"
    )

    # 档位（fp8mixed / bf16）是产品选择，不在本测试里钉死；只钉"必须是 layered 系列"。
    assert workflow["37"]["inputs"]["unet_name"].startswith("qwen_image_layered_")
    assert workflow["39"]["inputs"]["vae_name"] == "qwen_image_layered_vae.safetensors"

    sampler = workflow["3"]["inputs"]
    assert (sampler["steps"], sampler["cfg"], sampler["denoise"]) == (20, 2.5, 1)
    assert (sampler["sampler_name"], sampler["scheduler"]) == ("euler", "simple")

    # 层数可以随产品调整（P-372）；切层语义必须对**任意 N** 成立：
    # 空潜骨架出 N+1 帧 → 丢第 0 帧（composite）→ 逐帧转批。
    latent = workflow["118"]["inputs"]
    assert isinstance(latent["layers"], int) and latent["layers"] >= 1
    assert latent["batch_size"] == 1
    assert latent["width"] == ["78", 0] and latent["height"] == ["78", 1]

    assert workflow["140"]["inputs"]["dim"] == "t"
    assert workflow["140"]["inputs"]["index"] == 1, (
        "LatentCut 必须从 index=1 起切：index=0 会把 composite 当成一层交出去"
    )
    assert workflow["140"]["inputs"]["amount"] == 16384
    assert workflow["76"]["inputs"]["dim"] == "t"
    assert workflow["76"]["inputs"]["slice_size"] == 1

    assert workflow["8"]["inputs"]["samples"] == ["76", 0]
    assert workflow["8"]["inputs"]["vae"] == ["39", 0]
    assert workflow["60"]["inputs"]["images"] == ["8", 0]

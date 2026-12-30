r"""扩图默认轨切到 SDXL 1.0 Inpainting 的切换钉。

## 三条判据

1. `OPERATION_SPECS[OPERATION_OUTPAINT].local_workflow` 指向
   `sdxl_inpaint_outpaint`（新主选）；
2. 旧的 `flux3_klein_outpaint` **文件不删**，且经选路缝
   `MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES` 仍能整条跑通（一行可回退）；
3. 新链路真跑时：`prompt` 落 `pos.text`；`resolution`／`aspect_ratio` 不注入提交图、
   如实进回体 `ignored_params`；提交图走 SDXL 四分件三加载器（`UNETLoader`／
   `DualCLIPLoader(type=sdxl)`／`VAELoader`），不再出现单文件 `ckpt`。

零真网、零显卡：ComfyUI 走 `httpx.MockTransport`，工作流库读仓库里**真**的工作流。
"""

from __future__ import annotations

import asyncio
import json
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image, ImageDraw

from canvas.media_editor import (
    INPUT_ROLE_SOURCE,
    OPERATION_OUTPAINT,
    OPERATION_SPECS,
    MediaEditJob,
    MediaInput,
    MediaEditUpstreamError,
)
from canvas.media_editor_local import (
    ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
    LocalMediaEditor,
)
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

SDXL_WORKFLOW_ID = "sdxl_inpaint_outpaint"
FLUX3_FALLBACK_ID = "flux3_klein_outpaint"
FLUX3_CLIP_TYPE = "flux3"

# SDXL 四分件的三加载器落点（工作流真值；这里只钉运行期没被注入改写）。
SDXL_UNET_FILE = "sd_xl_inpaint_unet_fp16.safetensors"
SDXL_VAE_FILE = "sd_xl_inpaint_vae_fp16.safetensors"
SDXL_CLIP_TYPE = "sdxl"

PROMPT_ID = "prompt-sdxl-outpaint"
PRODUCED_NAME = "sdxl_00001_.png"
UPLOADED_NAME = "uploaded.png"
PRODUCED_BYTES = b"produced-image-bytes"

# 真 1×1 PNG（与既有媒体编辑测试同一份夹具）。
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class _ComfyStub:
    """ComfyUI 四跳替身；`/prompt` 的请求体就是判据载体。"""

    def __init__(self, *, produced: bytes = PRODUCED_BYTES) -> None:
        self.requests: list[dict[str, Any]] = []
        self.produced = produced

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append({"path": path, "body": body})
        if path == "/upload/image":
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == "/prompt":
            return httpx.Response(200, json={"prompt_id": PROMPT_ID})
        if path.startswith("/history/"):
            return httpx.Response(
                200,
                json={
                    PROMPT_ID: {
                        "status": {"completed": True, "status_str": "success"},
                        "outputs": {
                            "save": {
                                "images": [
                                    {
                                        "filename": PRODUCED_NAME,
                                        "subfolder": "",
                                        "type": "output",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if path == "/view":
            return httpx.Response(200, content=self.produced)
        raise AssertionError(f"替身没摆这一跳：{path}")

    def submitted(self) -> dict[str, Any]:
        bodies = [item["body"] for item in self.requests if item["path"] == "/prompt"]
        assert len(bodies) == 1, f"应当恰提交一次，实际 {len(bodies)} 次"
        return bodies[0]["prompt"]


OUTPAINT_OUTPUT_NAME = "sdxl-outpaint.png"


async def _run(
    params: dict[str, Any],
    *,
    tmp_path: Path,
    produced: bytes = PRODUCED_BYTES,
) -> tuple[Any, _ComfyStub]:
    stub = _ComfyStub(produced=produced)
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    job = MediaEditJob(
        operation=OPERATION_OUTPAINT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI),),
        params=params,
        output_path=str(tmp_path / "out" / OUTPAINT_OUTPUT_NAME),
    )
    try:
        result = await editor.run(job)
    finally:
        await http.aclose()
    return result, stub


def _workflow(workflow_id: str) -> dict[str, Any]:
    return json.loads(
        (WORKFLOW_DIR / f"{workflow_id}.json").read_text(encoding="utf-8")
    )


# ── P-485：扩图灰边兜底的红测夹具 ──────────────────────────────────────
#
# 假产物＝一张按 offsets 几何造出来的「扩图成品」：源区＋四条边。
# `gray_sides` 里的边填 `ImagePadForOutpaint` 的同款 0.5 灰（128,128,128），
# 其余边填高饱和色（中性度判据一定判不出灰）；用来钉「请求了扩边、
# 成品那条边却还是灰底 ⇒ 不许当成功落盘」。
OUTPAINT_TEST_WIDTH = 160
OUTPAINT_TEST_HEIGHT = 120
OUTPAINT_TEST_LEFT = 16
OUTPAINT_TEST_TOP = 24
OUTPAINT_TEST_RIGHT = 16
OUTPAINT_TEST_BOTTOM = 24
OUTPAINT_TEST_OFFSETS = {
    "offset_left": OUTPAINT_TEST_LEFT,
    "offset_top": OUTPAINT_TEST_TOP,
    "offset_right": OUTPAINT_TEST_RIGHT,
    "offset_bottom": OUTPAINT_TEST_BOTTOM,
}
# 假产物里「源区」的框（offsets 之内的那块）——只用来把中间画成非灰。
OUTPAINT_TEST_SOURCE_BOX = (
    OUTPAINT_TEST_LEFT,
    OUTPAINT_TEST_TOP,
    OUTPAINT_TEST_WIDTH - OUTPAINT_TEST_RIGHT,
    OUTPAINT_TEST_HEIGHT - OUTPAINT_TEST_BOTTOM,
)
PAD_FILL_RGB = (128, 128, 128)
NON_GRAY_RGB = (200, 40, 40)


def _outpaint_night_png() -> bytes:
    """四边都画成「夜空」（深色底 ＋ 星点）：**不是**扩图灰底，不许被误判。"""
    image = Image.new("RGB", (OUTPAINT_TEST_WIDTH, OUTPAINT_TEST_HEIGHT), (10, 12, 20))
    draw = ImageDraw.Draw(image)
    for y in range(0, OUTPAINT_TEST_HEIGHT, 7):
        for x in range(0, OUTPAINT_TEST_WIDTH, 11):
            if (x + y) % 3 == 0:
                draw.point((x, y), fill=(230, 235, 255))
    left, top, right, bottom = OUTPAINT_TEST_SOURCE_BOX
    for y in range(top, bottom, 8):
        for x in range(left, right, 8):
            color = (40, 200, 90) if ((x // 8) + (y // 8)) % 2 == 0 else (40, 80, 220)
            draw.rectangle((x, y, x + 7, y + 7), fill=color)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _outpaint_fake_png(*, gray_sides: frozenset[str]) -> bytes:
    image = Image.new("RGB", (OUTPAINT_TEST_WIDTH, OUTPAINT_TEST_HEIGHT), PAD_FILL_RGB)
    draw = ImageDraw.Draw(image)
    bands = {
        "left": (0, 0, OUTPAINT_TEST_LEFT, OUTPAINT_TEST_HEIGHT),
        "right": (
            OUTPAINT_TEST_WIDTH - OUTPAINT_TEST_RIGHT,
            0,
            OUTPAINT_TEST_WIDTH,
            OUTPAINT_TEST_HEIGHT,
        ),
        "top": (0, 0, OUTPAINT_TEST_WIDTH, OUTPAINT_TEST_TOP),
        "bottom": (
            0,
            OUTPAINT_TEST_HEIGHT - OUTPAINT_TEST_BOTTOM,
            OUTPAINT_TEST_WIDTH,
            OUTPAINT_TEST_HEIGHT,
        ),
    }
    for side, box in bands.items():
        if side not in gray_sides:
            draw.rectangle(box, fill=NON_GRAY_RGB)
    # 源区画成棋盘格（非灰、有结构），模拟「原图被贴回」。
    left, top, right, bottom = OUTPAINT_TEST_SOURCE_BOX
    for y in range(top, bottom, 8):
        for x in range(left, right, 8):
            color = (40, 200, 90) if ((x // 8) + (y // 8)) % 2 == 0 else (40, 80, 220)
            draw.rectangle((x, y, x + 7, y + 7), fill=color)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_扩图默认映射已切到SDXL() -> None:
    assert (
        OPERATION_SPECS[OPERATION_OUTPAINT].local_workflow
        == SDXL_WORKFLOW_ID
    )


def test_旧flux3扩图文件仍在且可加载_回退不丢() -> None:
    """不删旧件：撤法是 `OPERATION_SPECS` 那一行改回（或走选路缝覆盖）。"""
    workflow = WorkflowLibrary(root=WORKFLOW_DIR).load(FLUX3_FALLBACK_ID)
    assert workflow.manifest is not None
    assert (WORKFLOW_DIR / f"{FLUX3_FALLBACK_ID}.json").is_file()


async def test_新链路真跑_prompt注入_分辨率比例ignored(tmp_path: Path) -> None:
    result, stub = await _run(
        {
            "resolution": "2K",
            "aspect_ratio": 1.333,
            "prompt": "把画面往左右两边自然延展",
        },
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    assert submitted["pos"]["inputs"]["text"] == "把画面往左右两边自然延展"
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["pad"]["class_type"] == "ImagePadForOutpaint"
    assert submitted["conditioning"]["class_type"] == "InpaintModelConditioning"
    assert submitted["composite"]["class_type"] == "ImageCompositeMasked"
    assert submitted["unet"]["class_type"] == "UNETLoader"
    assert submitted["unet"]["inputs"]["unet_name"] == SDXL_UNET_FILE
    assert submitted["clip"]["class_type"] == "DualCLIPLoader"
    assert submitted["clip"]["inputs"]["type"] == SDXL_CLIP_TYPE
    assert submitted["vae"]["class_type"] == "VAELoader"
    assert submitted["vae"]["inputs"]["vae_name"] == SDXL_VAE_FILE
    assert "ckpt" not in submitted, "默认轨仍是单文件 checkpoint（提交图里出现了 ckpt）"

    # 死端占位保持模板原值：写进去＝谎称"设置生效了"。
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert "2K" not in json.dumps(submitted, ensure_ascii=False)

    assert result.applied_params == ("prompt",)
    assert set(result.ignored_params) == {"resolution", "aspect_ratio"}


async def test_不给prompt时模板固定扩图提示词原样保留(tmp_path: Path) -> None:
    """扩图路由不发 prompt（`OUTPAINT_FIELDS` 五格）——模板那句必须保持不变。"""
    template_prompt = _workflow(SDXL_WORKFLOW_ID)["pos"]["inputs"]["text"]
    assert template_prompt.strip() != ""

    result, stub = await _run(
        {"resolution": "2K", "aspect_ratio": 1.333}, tmp_path=tmp_path
    )

    submitted = stub.submitted()
    assert submitted["pos"]["inputs"]["text"] == template_prompt
    assert result.applied_params == ()
    assert set(result.ignored_params) == {"resolution", "aspect_ratio"}


# ── P-485：扩图产物「灰底未回填」不许当成功 ────────────────────────────
#
# E99：扩图成品里，上/下两条边可能是 `ImagePadForOutpaint` 的
# 0.5 灰（约 128 的中性灰，均匀无内容）。工作流的 `ImageCompositeMasked` 会把源图
# 无条件贴回解码图，`SaveImage` 又无条件落盘 ⇒ 模型没画出扩区时，成品仍会
# 带灰边、路由仍会 201 入画布。这一组用例钉的是**失败路径**：
# 请求了扩边的方向，成品那条边仍是灰底 ⇒ 显式报错、**一个字节都不落盘**。


async def test_扩图产物上下仍是灰底_抛错且不落盘(tmp_path: Path) -> None:
    produced = _outpaint_fake_png(gray_sides=frozenset({"top", "bottom"}))

    with pytest.raises(MediaEditUpstreamError) as raised:
        await _run(
            {
                **OUTPAINT_TEST_OFFSETS,
                "resolution": "2K",
                "aspect_ratio": 1.0,
            },
            tmp_path=tmp_path,
            produced=produced,
        )

    message = str(raised.value)
    assert "灰底" in message, f"错误文案要说清「灰底未回填」：{message!r}"
    assert "上" in message and "下" in message, (
        f"错误文案要点名是哪几条边（本例上/下）：{message!r}"
    )
    assert not (tmp_path / "out" / OUTPAINT_OUTPUT_NAME).exists(), (
        "灰边成品不许落盘（失败路径要求：文件一个字节都不写）"
    )


async def test_扩图产物四边都有内容_正常落盘(tmp_path: Path) -> None:
    produced = _outpaint_fake_png(gray_sides=frozenset())

    result, _stub = await _run(
        {
            **OUTPAINT_TEST_OFFSETS,
            "resolution": "2K",
            "aspect_ratio": 1.0,
        },
        tmp_path=tmp_path,
        produced=produced,
    )

    target = tmp_path / "out" / OUTPAINT_OUTPUT_NAME
    assert result.outputs == (str(target),)
    assert target.read_bytes() == produced


async def test_扩图产物四边是夜空_不是灰底_正常落盘(tmp_path: Path) -> None:
    """判据只咬「均匀中性灰」：黑夜空/星野（深色）不许被当成灰底误杀。"""
    produced = _outpaint_night_png()

    result, _stub = await _run(
        {
            **OUTPAINT_TEST_OFFSETS,
            "resolution": "2K",
            "aspect_ratio": 1.0,
        },
        tmp_path=tmp_path,
        produced=produced,
    )

    target = tmp_path / "out" / OUTPAINT_OUTPUT_NAME
    assert result.outputs == (str(target),)
    assert target.read_bytes() == produced


async def test_扩图没有offsets的旧调用_不判灰边(tmp_path: Path) -> None:
    """不传 offsets 的调用形状保持不变：产物不是图片也不该被 P-485 兜底拦。

    Why 要钉：`offsets` 缺席时我们没有「哪几条边是扩出来的」这一事实，
    乱判会把只喂工作流验证的调用打成失败。
    """
    result, _stub = await _run(
        {"resolution": "2K", "aspect_ratio": 1.0}, tmp_path=tmp_path
    )

    assert (tmp_path / "out" / OUTPAINT_OUTPUT_NAME).exists()
    assert result.outputs == (str(tmp_path / "out" / OUTPAINT_OUTPUT_NAME),)


async def test_扩图产物读不出来_带offsets时抛错且不落盘(tmp_path: Path) -> None:
    with pytest.raises(MediaEditUpstreamError) as raised:
        await _run(
            {
                **OUTPAINT_TEST_OFFSETS,
                "resolution": "2K",
                "aspect_ratio": 1.0,
            },
            tmp_path=tmp_path,
            produced=b"not-a-png",
        )

    assert "读不出来" in str(raised.value)
    assert not (tmp_path / "out" / OUTPAINT_OUTPUT_NAME).exists()


async def test_选路缝仍能回退到flux3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """一行可回退：不改代码，只设 env，整条链仍跑 FLUX3。"""
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_OUTPAINT: FLUX3_FALLBACK_ID}),
    )

    result, stub = await _run(
        {"resolution": "2K", "aspect_ratio": 1.333}, tmp_path=tmp_path
    )

    submitted = stub.submitted()
    # FLUX3 的文本编码器是单件 CLIPLoader（type=flux3）；SDXL 是 DualCLIPLoader
    # （type=sdxl）——这两格是两轨唯一可靠的区分点（`unet` 两轨都有）。
    assert submitted["clip"]["class_type"] == "CLIPLoader", "回退轨没走 FLUX3"
    assert submitted["clip"]["inputs"]["type"] == FLUX3_CLIP_TYPE, (
        "回退轨没走 FLUX3（CLIPLoader.type 不是 flux3）"
    )
    assert all(
        node["class_type"] != "DualCLIPLoader"
        for node in submitted.values()
        if isinstance(node, dict)
    ), "回退轨混进了 SDXL 的分件加载器"
    assert result.applied_params == ()
    assert set(result.ignored_params) == {"resolution", "aspect_ratio"}

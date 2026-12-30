"""P-488 路由级 e2e：透明 PNG 源图 → 真路由 → 真 LocalMediaEditor → 送进 ComfyUI 的字节已合白底。

## 这份文件补什么（补 1110 班表 15:05 注明的路由级缺口）

`tests/canvas/test_p488_gate_teeth.py` 钉的是 `LocalMediaEditor._upload_inputs` 那一格
（直调编辑器、上传桩只记字节）；`tests/server/test_media_edit_image_routes.py` 的
redraw 钉的是**替身执行体**（`resolve_media_editor` 被换掉，根本看不到真上传字节）。
二者之间缺一枪：

    透明 PNG 真字节 → 真 POST /api/edit/redraw
    → 真 LocalMediaEditor（真货单/真注入/真 _publish）
    → httpx.MockTransport 抓 /upload/image 的 multipart 文件字节
    → 断言模型收到的是**白底合成图**、不是 alpha=0 的 RGB 0,0,0

本文件零真网、零显卡：ComfyUI 四跳（上传/提交/问进度/取货）全由 MockTransport 冒充，
其余全是真的（真路由、真工作区、真 `flux3_klein_redraw` 货单、真 LocalMediaEditor、
真画布/资产库）。生成回货按 P-485 同类件造假产物——本测试测的是「**送进模型的是什么**」，
不是模型画了什么。

## 判据出处

`src/canvas/media_editor_local.py` 的 `_flatten_redraw_source_transparency`（P-488，
E99 第 12/13 节）：ComfyUI 的 `LoadImage` 只取 RGB、alpha 单独出 MASK，而
`flux3_klein_redraw` 不消费 MASK ⇒ alpha=0 的区域会按 RGB 0,0,0 当纯黑喂给模型；
产品口径是「显示出来就是白底的」⇒ **送模型前**把透明区合成到白底（255,255,255）。
"""

from __future__ import annotations

import base64
import hashlib
import json
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image, ImageDraw

from canvas.media_editor_local import LocalMediaEditor
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from server.routers import media_edit
from server.routers.media_edit import REDRAW_ROUTE

# 同一目录的既有现场（真工作区＋真源卡＋真 app）；只借夹具/小助手，不改它。
from test_media_edit_image_routes import (  # noqa: E402
    IMAGE as SOURCE_IMAGE_REL,
    SOURCE_NODE_ID,
    _rel,
    scene,
)
# P-485 同类件里已经写好的两个替身：真入口装配（跑完关客户端）与 ffprobe。
from test_p485_outpaint_gray_route_e2e import (  # noqa: E402
    PRODUCT_HEIGHT,
    PRODUCT_WIDTH,
    _AutoCloseEditor,
    _FakeProbe,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

PROMPT_ID = "prompt-p488-transparent"
UPLOADED_NAME = "media_edit_00.png"
PRODUCED_FILENAME = "p488_transparent_00001_.png"
OUTPUT_FILENAME = "p488-transparent-redraw"
REDRAW_PROMPT = "把蓝色方块换成绿色方块"

# ── 素材几何（512×512）──────────────────────────────────────────────────
#
# 为什么这样摆：透明区必须**大面积**且**四角必透明**——这是产品现场（分层产物
# `Qwen-image-layers_00002_.png` 背景 alpha=0）的缩样。三个色块互不重叠、不碰角：
# 红方块＋蓝方块＋白圆占约 25.1%，其余 74.9%（≈任务书 74.8%）alpha=0、RGB 0,0,0。
# Why 白圆：白（250,250,250）与白底合成后的 255,255,255 只差 5，用来证明合底
# 只改透明区、不整图漂白；红/蓝两块用来证明不透明区一像素没动。
CANVAS_SIZE = 512
RED_BOX = (64, 64, 191, 191)
RED_COLOR = (220, 30, 30, 255)
BLUE_BOX = (320, 320, 447, 447)
BLUE_COLOR = (30, 60, 220, 255)
WHITE_CIRCLE = (153, 153, 358, 358)
WHITE_CIRCLE_COLOR = (250, 250, 250, 255)
TRANSPARENT_BACKGROUND = (0, 0, 0, 0)
EXPECTED_TRANSPARENT_RANGE = (0.70, 0.80)
CORNER_WHITE_TOLERANCE = 2
WHITE_BACKGROUND_RGB = (255, 255, 255)

PNG_DATA_URI_PREFIX = "data:image/png;base64,"
UPLOAD_FIELD_NAME = "image"


def _transparent_source_png() -> bytes:
    """现场缩样：大面积透明背景＋红/蓝方块＋白圆（角上一定是透明背景）。"""
    image = Image.new("RGBA", (CANVAS_SIZE, CANVAS_SIZE), TRANSPARENT_BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rectangle(RED_BOX, fill=RED_COLOR)
    draw.rectangle(BLUE_BOX, fill=BLUE_COLOR)
    draw.ellipse(WHITE_CIRCLE, fill=WHITE_CIRCLE_COLOR)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


TRANSPARENT_SOURCE_BYTES = _transparent_source_png()


def _data_uri(payload: bytes) -> str:
    return PNG_DATA_URI_PREFIX + base64.b64encode(payload).decode("ascii")


def _product_png() -> bytes:
    """生成回货替身：任意有效 PNG（本测试不测模型画了什么，只测送进去的是什么）。"""
    image = Image.new("RGB", (PRODUCT_WIDTH, PRODUCT_HEIGHT), (60, 120, 180))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


PRODUCT_BYTES = _product_png()


def _alpha_zero_fraction(image: Image.Image) -> float:
    rgba = image.convert("RGBA")
    histogram = rgba.getchannel("A").histogram()
    return histogram[0] / (rgba.width * rgba.height)


def _decode_multipart_file(content: bytes, content_type: str) -> bytes:
    """从 `/upload/image` 的 multipart 体里取回**文件那一格**的原始字节。

    Why 走标准库 email 解析而不是在体里搜 PNG 签名：PNG 压缩流可以包含任意字节，
    搜签名会在"签名恰好出现在压缩数据里"时切错；boundary 才是真边界。
    """
    raw = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
        + content
    )
    message = BytesParser(policy=policy.default).parsebytes(raw)
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        if part.get_param("name", header="content-disposition") != UPLOAD_FIELD_NAME:
            continue
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        return payload
    raise AssertionError("上传体里没找到文件那一格：夹具拒绝自己合成字节（#32）")


class _ComfyTransport:
    """ComfyUI 四跳替身；上传体**按原值记录**，取货固定回假产物。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append(
            {
                "path": path,
                "body": body,
                "content": request.content,
                "content_type": request.headers.get("content-type", ""),
            }
        )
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
                                        "filename": PRODUCED_FILENAME,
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
            return httpx.Response(200, content=PRODUCT_BYTES)
        raise AssertionError(f"没摆的 ComfyUI 路径：{path}")

    def uploaded_file_bytes(self) -> bytes:
        """唯一一次 `/upload/image` 里模型真收到的文件字节（**不是**夹具合成的）。"""
        uploads = [item for item in self.requests if item["path"] == "/upload/image"]
        assert len(uploads) == 1, f"应当恰上传一次源图，实际 {len(uploads)} 次"
        return _decode_multipart_file(uploads[0]["content"], uploads[0]["content_type"])

    def submitted_prompt(self) -> dict[str, Any]:
        bodies = [item["body"] for item in self.requests if item["path"] == "/prompt"]
        assert len(bodies) == 1, f"应当恰提交一次，实际 {len(bodies)} 次"
        return bodies[0]["prompt"]

    def viewed(self) -> int:
        return sum(1 for item in self.requests if item["path"] == "/view")


def _payload() -> dict[str, Any]:
    return {
        "image_data_uri": _data_uri(TRANSPARENT_SOURCE_BYTES),
        # bbox 是 RedrawDto 的必填嵌套对象；本测试只走路由。
        "bbox": {"x1": 100, "y1": 100, "x2": 400, "y2": 400},
        "resolution": "2K",
        "prompt": REDRAW_PROMPT,
        "source_node_id": SOURCE_NODE_ID,
        "filename": OUTPUT_FILENAME,
        "aspect_ratio": 1.0,
    }


def test_透明重绘源图_路由201_送模型的是白底合成图(
    scene: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())
    monkeypatch.setattr(
        media_edit,
        "resolve_media_editor",
        lambda *a, **k: _AutoCloseEditor(editor, http),
    )

    # 源卡的原图换成真透明 PNG（**与请求里的 data URI 同一份字节**）——这样
    # 「工作区原图文件字节不变」才有牙：真有谁改成原地合底，这里当场红。
    original_path = scene.workspace / SOURCE_IMAGE_REL
    original_path.write_bytes(TRANSPARENT_SOURCE_BYTES)
    original_digest = hashlib.sha256(original_path.read_bytes()).hexdigest()

    # 夹具自检：源图必须**真的大面积透明**。不做这一条，"上传无 alpha=0" 在
    # 源图本就不透明时会无条件成立——测试变成永远绿的假牙。
    with Image.open(BytesIO(TRANSPARENT_SOURCE_BYTES)) as seeded:
        zero_fraction = _alpha_zero_fraction(seeded)
        assert (
            EXPECTED_TRANSPARENT_RANGE[0]
            <= zero_fraction
            <= EXPECTED_TRANSPARENT_RANGE[1]
        ), f"夹具源图透明占比 {zero_fraction:.3f} 不在预期区间"
        rgba = seeded.convert("RGBA")
        for corner in (
            (0, 0),
            (CANVAS_SIZE - 1, 0),
            (0, CANVAS_SIZE - 1),
            (CANVAS_SIZE - 1, CANVAS_SIZE - 1),
        ):
            assert rgba.getpixel(corner)[3] == 0, f"夹具四角必须是透明背景：{corner}"

    response = scene.post(REDRAW_ROUTE, _payload())

    # ① 回体形状（成功面照 `_image_edit` 的六键：ok/path/width/height/两参数账）。
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    product_rel = _rel(scene, f"{OUTPUT_FILENAME}.png")
    assert body["path"] == product_rel
    assert body["width"] == PRODUCT_WIDTH and body["height"] == PRODUCT_HEIGHT
    assert isinstance(body["applied_params"], list)
    assert isinstance(body["ignored_params"], dict)

    # ② 模型真收到的是**合过白底**的图，不是 alpha=0 的原图。
    # 改坏会怎么红：摘掉 `_upload_inputs` 的合底分支 ⇒ 上传字节＝原透明 PNG
    # ⇒ `uploaded != 原图` 当场红（刀证跑出来第一红点）；alpha/白底断言是兜后手。
    uploaded = transport.uploaded_file_bytes()
    assert uploaded != TRANSPARENT_SOURCE_BYTES, "透明源图不许原样送模型"
    with Image.open(BytesIO(uploaded)) as sent:
        # 判据按任务口径：解码后**没有 alpha=0 像素**（即 alpha 全 255）——RGB 与
        # RGBA 全不透明两种承载都算过，不把"有没有 alpha 通道"当产品契约。
        rgba_sent = sent.convert("RGBA")
        assert rgba_sent.getchannel("A").getextrema() == (255, 255), (
            "上传图还有 alpha=0 像素（ComfyUI 只取 RGB ⇒ 模型会按 RGB 0,0,0 当纯黑）"
        )
        rgb = rgba_sent.convert("RGB")

        # ③ 四角近白（255,255,255，容差 ≤2）：透明背景必须按**显示口径的白底**合。
        # 改坏会怎么红：若按黑底合（或没合）⇒ 角像素是 (0,0,0) ⇒ 容差断言红；
        # 若整图被漂白 ⇒ 红/蓝块断言红（下面这一条）。
        for corner in (
            (0, 0),
            (CANVAS_SIZE - 1, 0),
            (0, CANVAS_SIZE - 1),
            (CANVAS_SIZE - 1, CANVAS_SIZE - 1),
        ):
            pixel = rgb.getpixel(corner)
            assert all(
                abs(channel - white) <= CORNER_WHITE_TOLERANCE
                for channel, white in zip(pixel, WHITE_BACKGROUND_RGB)
            ), f"角 {corner} 不是白底：{pixel}"

        # 不透明区一像素不动：红/蓝块中心仍是原色（证明只合成透明区，没整图重画）。
        assert rgb.getpixel((127, 127)) == RED_COLOR[:3], "红色方块被合底改动了"
        assert rgb.getpixel((383, 383)) == BLUE_COLOR[:3], "蓝色方块被合底改动了"

    # ④ 工作区原图文件**字节级不变**（合底只许写临时副本）。
    # 改坏会怎么红：若谁把合底改成原地写回（source.write_bytes），这里红。
    assert original_path.read_bytes() == TRANSPARENT_SOURCE_BYTES
    assert (
        hashlib.sha256(original_path.read_bytes()).hexdigest() == original_digest
    ), "工作区原图字节漂移"

    # ⑤ 真货单被走到：上传回执的名字绑到 `load_source.image`，用户提示词进了 `raw.value`
    # （B4b-1 上采样器输入），`pos.text` 接上采样器输出；
    # 取货一次、产物落到回体说的位置。改坏会怎么红：绑定断/注入断 ⇒ 提交表对不上。
    prompt = transport.submitted_prompt()
    assert prompt["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert prompt["raw"]["inputs"]["value"] == REDRAW_PROMPT
    assert prompt["pos"]["inputs"]["text"] == ["up", 0]
    assert transport.viewed() == 1
    product_path = scene.workspace / product_rel
    assert product_path.is_file()
    assert product_path.read_bytes() == PRODUCT_BYTES

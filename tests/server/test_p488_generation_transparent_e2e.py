"""P-488 生成口 e2e：`image_paths` 参考图带透明背景 → 送 ComfyUI 前按显示口径合白底。

## 这份文件补什么

编辑口那一枪在 `tests/server/test_p488_transparent_route_e2e.py`（B0：重绘路由 →
`LocalMediaEditor`）；生成口改前**没有任何合底**——透明参考图会被 ComfyUI 的
`LoadImage` 按 RGB `0,0,0` 当纯黑喂给模型（alpha 单独出 MASK，而参考图工作流不消费
MASK），成品黑底、用户看到的却是近白底卡片。本文件补的就是这一跳：

    透明 PNG 真字节 → 真 POST /api/generate/image → 真执行器 → 真 ComfyUIGenerateEngine
    → 真 `qwen_image_layered` 货单 → httpx.MockTransport 抓 /upload/image 的 multipart
    → 断言模型收到的是**白底合成图**、工作区原图一个字节没动

零真网、零显卡：ComfyUI 四跳（上传/提交/问进度/取货）全由 MockTransport 冒充，
其余全是真的（真路由、真工作区、真货单、真引擎、真执行器）。

## 断言分两层

- **路由级**（真 app）：透明图合白底、非透明图字节零改动、工作区原图 sha 不变；
- **`_reference_params` 直调**：多张 `image_paths` **每一张**都合底（不是只第一张）、
  视频/音频路径**不触发**合底也不建临时目录、坏 PNG 响亮抛且临时目录清掉。

## 三刀（改坏会怎么红）

1. 摘掉 `_reference_params` 的 `flatten_transparent_image_to_white` 调用 ⇒
   「上传字节 ≠ 原透明 PNG」当场红；
2. 让非透明图也重编码 ⇒ 「上传字节＝原字节」红；
3. 只合第一张（循环外提/取 index 0） ⇒ 多图用例第二张红。
"""

from __future__ import annotations

import hashlib
import tempfile
import threading
import time
from collections.abc import Iterator
from email import policy
from email.parser import BytesParser
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, PngImagePlugin

from canvas.group_execution import CanvasGroupExecutor
from engines import image_transparency as image_transparency_module
from engines.comfyui_client import ComfyUIClient, UploadedFile
from engines.comfyui_engine import ComfyUIGenerateEngine, _reference_params
from engines.image_transparency import TransparentImageUnreadableError
from engines.workflow_library import WorkflowLibrary
from server.app import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

IMAGE_URL = "/api/generate/image"
# 真货单：`qwen_image_layered` 的 `image_paths` 落在节点 74 的 `image` 输入上
# （`comfyui-workflows/qwen_image_layered.manifest.json` 的 `params.image_paths`）。
MODEL_ID = "qwen_image_layered"
UPLOAD_FIELD_NAME = "image"
REQUEST_BACKEND = "comfyui"
GENERATION_PROMPT = "把蓝色方块换成绿色方块"
OUTPUT_FILENAME = "p488-generation-transparent"

# ── 素材几何（512×512，同 B0 现场缩样）────────────────────────────────
#
# 透明区按产品现场（分层产物 `Qwen-image-layers_00002_.png`：背景 alpha=0、RGB=0）
# 缩样：红/蓝方块＋白圆占约 25.1%，其余（≈74.9%）透明且四角透明。
# Why 白圆：白（250,250,250）与白底 255 只差 5，用来证明合底只改透明区、不整图漂白。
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

CORNERS = (
    (0, 0),
    (CANVAS_SIZE - 1, 0),
    (0, CANVAS_SIZE - 1),
    (CANVAS_SIZE - 1, CANVAS_SIZE - 1),
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MULTIPART_FILE_FIELD_NAME = "image"

WAIT_TIMEOUT_SECONDS = 15.0
WAIT_POLL_SECONDS = 0.02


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


def _opaque_source_png() -> bytes:
    """非透明 PNG（RGB，无 alpha 通道）：合底这一跳必须原字节放行。

    ★ 带一个 `tEXt` 文本块：单色图即使被解码再编码，像素流也可能产出**完全一致**
    的 PNG（压缩器确定），"字节不变"就没有牙。任何一次 decode→encode 都会丢掉这个
    文本块 ⇒ 字节断言能咬住"非透明图也被重编码"的改动（刀②跑出来）。
    """
    image = Image.new("RGB", (64, 64), (11, 22, 33))
    info = PngImagePlugin.PngInfo()
    info.add_text("Software", "p488-generation-e2e-fixture")
    buffer = BytesIO()
    image.save(buffer, format="PNG", pnginfo=info)
    return buffer.getvalue()


def _product_png() -> bytes:
    """生成回货替身：本测试只测送进去的是什么，不测模型画了什么。"""
    image = Image.new("RGB", (64, 64), (60, 120, 180))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


TRANSPARENT_SOURCE_BYTES = _transparent_source_png()
OPAQUE_SOURCE_BYTES = _opaque_source_png()
PRODUCT_BYTES = _product_png()


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _alpha_zero_fraction(image: Image.Image) -> float:
    rgba = image.convert("RGBA")
    histogram = rgba.getchannel("A").histogram()
    return histogram[0] / (rgba.width * rgba.height)


def _decode_multipart_file(content: bytes, content_type: str) -> bytes:
    """从 `/upload/image` 的 multipart 体里取回文件那一格的原始字节。

    Why 走标准库 email 解析而不是在体里搜 PNG 签名：PNG 压缩流可以包含任意字节，
    搜签名会在"签名恰好出现在压缩数据里"时切错；boundary 才是真边界（B0 同一把尺）。
    """
    raw = (
        f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("ascii")
        + content
    )
    message = BytesParser(policy=policy.default).parsebytes(raw)
    for part in message.iter_parts():
        if part.get_content_disposition() != "form-data":
            continue
        if part.get_param("name", header="content-disposition") != MULTIPART_FILE_FIELD_NAME:
            continue
        payload = part.get_payload(decode=True)
        assert isinstance(payload, bytes)
        return payload
    raise AssertionError("上传体里没找到文件那一格：夹具拒绝自己合成字节")


class _ComfyTransport:
    """ComfyUI 四跳替身；上传体**按原值记录**，取货固定回假产物。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self._upload_count = 0
        self._prompt_count = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(
            {
                "path": path,
                "content": request.content,
                "content_type": request.headers.get("content-type", ""),
            }
        )
        if path == "/upload/image":
            self._upload_count += 1
            return httpx.Response(
                200,
                json={
                    "name": f"p488-upload-{self._upload_count}.png",
                    "subfolder": "",
                    "type": "input",
                },
            )
        if path == "/prompt":
            self._prompt_count += 1
            return httpx.Response(
                200, json={"prompt_id": f"p488-gen-{self._prompt_count}"}
            )
        if path.startswith("/history/"):
            prompt_id = path.rsplit("/", 1)[-1]
            return httpx.Response(
                200,
                json={
                    prompt_id: {
                        "status": {"completed": True, "status_str": "success"},
                        "outputs": {
                            "save": {
                                "images": [
                                    {
                                        "filename": f"{prompt_id}.png",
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

    def paths(self) -> list[str]:
        return [item["path"] for item in self.requests]

    def upload_bodies(self) -> list[bytes]:
        """每一次 `/upload/image` 里模型真收到的文件字节（不是夹具合成的）。"""
        return [
            _decode_multipart_file(item["content"], item["content_type"])
            for item in self.requests
            if item["path"] == "/upload/image"
        ]

    def view_count(self) -> int:
        return sum(1 for item in self.requests if item["path"] == "/view")


@pytest.fixture
def generation_client(tmp_path: Path) -> Iterator[tuple[TestClient, _ComfyTransport]]:
    """真 app ＋ 真执行器，只把引擎的 HTTP 那一头换成 MockTransport。"""
    transport = _ComfyTransport()
    http = httpx.AsyncClient(transport=httpx.MockTransport(transport.handler))
    app = create_app(tmp_path / "p488-generation-canvas.json")
    original = app.state.canvas_group_executor
    engine = ComfyUIGenerateEngine(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
        output_root=tmp_path,
    )
    app.state.canvas_group_executor = CanvasGroupExecutor(
        canvas_service=original.canvas_service,
        generate_engine=engine,
        assets=original.assets,
        event_bus=original.event_bus,
        workspace_path=original.workspace_path,
        model_registries=original.model_registries,
    )
    try:
        with TestClient(app) as test_client:
            yield test_client, transport
    finally:
        app.state.canvas_group_executor = original


def _post_generate(client: TestClient, image_paths: list[str]) -> Any:
    return client.post(
        IMAGE_URL,
        json={
            "backend": REQUEST_BACKEND,
            "model_id": MODEL_ID,
            "prompt": GENERATION_PROMPT,
            "filename": OUTPUT_FILENAME,
            "image_paths": image_paths,
        },
    )


def _wait_for_generation(
    transport: _ComfyTransport, *, expected_views: int = 1
) -> None:
    """等后台那一跳跑完（`execute_node` 走 `ensure_future`，与请求不同步）。

    有界等待；超时**当场红**并把已经见到的请求路径带出来（"没跑到"与"跑错了"分开报）。
    """
    deadline = time.monotonic() + WAIT_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if transport.view_count() >= expected_views:
            return
        time.sleep(WAIT_POLL_SECONDS)
    raise AssertionError(
        f"等生成收尾超时（{WAIT_TIMEOUT_SECONDS}s）：已见请求 {transport.paths()}"
    )


def _assert_white_flattened(uploaded: bytes) -> None:
    """送模型的图：无 alpha=0 像素、四角近白、不透明区原色不变。"""
    with Image.open(BytesIO(uploaded)) as sent:
        rgba_sent = sent.convert("RGBA")
        assert rgba_sent.getchannel("A").getextrema() == (255, 255), (
            "上传图还有 alpha=0 像素（ComfyUI 只取 RGB ⇒ 模型会按 RGB 0,0,0 当纯黑）"
        )
        rgb = rgba_sent.convert("RGB")
        for corner in CORNERS:
            pixel = rgb.getpixel(corner)
            assert all(
                abs(channel - white) <= CORNER_WHITE_TOLERANCE
                for channel, white in zip(pixel, WHITE_BACKGROUND_RGB)
            ), f"角 {corner} 不是白底：{pixel}"
        assert rgb.getpixel((127, 127)) == RED_COLOR[:3], "红色方块被合底改动了"
        assert rgb.getpixel((383, 383)) == BLUE_COLOR[:3], "蓝色方块被合底改动了"


def test_透明参考图_生成口_送模型前合白底_工作区原图不变(
    generation_client: tuple[TestClient, _ComfyTransport], tmp_path: Path
) -> None:
    client, transport = generation_client
    relative = "p488-gen-source.png"
    source_path = tmp_path / relative
    source_path.write_bytes(TRANSPARENT_SOURCE_BYTES)
    original_digest = _sha256(source_path.read_bytes())

    # 夹具自检：源图必须**真的大面积透明**且四角透明——否则"上传无 alpha=0"会
    # 在源图本就不透明时无条件成立，测试变成永远绿的假牙（B0 同一条）。
    with Image.open(BytesIO(TRANSPARENT_SOURCE_BYTES)) as seeded:
        zero_fraction = _alpha_zero_fraction(seeded)
        assert (
            EXPECTED_TRANSPARENT_RANGE[0]
            <= zero_fraction
            <= EXPECTED_TRANSPARENT_RANGE[1]
        ), f"夹具源图透明占比 {zero_fraction:.3f} 不在预期区间"
        rgba = seeded.convert("RGBA")
        for corner in CORNERS:
            assert rgba.getpixel(corner)[3] == 0, f"夹具四角必须是透明背景：{corner}"

    response = _post_generate(client, [relative])
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True

    _wait_for_generation(transport)

    uploads = transport.upload_bodies()
    assert len(uploads) == 1, f"应当恰上传一次参考图，实际 {len(uploads)} 次"
    assert uploads[0] != TRANSPARENT_SOURCE_BYTES, "透明参考图不许原样送模型"
    _assert_white_flattened(uploads[0])

    # 工作区原图字节级不变：合底只许写临时副本。
    assert source_path.read_bytes() == TRANSPARENT_SOURCE_BYTES
    assert _sha256(source_path.read_bytes()) == original_digest, "工作区原图字节漂移"


def test_非透明参考图_生成口_上传字节一个不改(
    generation_client: tuple[TestClient, _ComfyTransport], tmp_path: Path
) -> None:
    """这一步只修透明：非透明图**不许重编码**（字节级恒等）。"""
    client, transport = generation_client
    relative = "p488-gen-opaque.png"
    (tmp_path / relative).write_bytes(OPAQUE_SOURCE_BYTES)

    response = _post_generate(client, [relative])
    assert response.status_code == 201, response.text

    _wait_for_generation(transport)

    uploads = transport.upload_bodies()
    assert len(uploads) == 1
    assert uploads[0] == OPAQUE_SOURCE_BYTES, (
        "非透明参考图必须原样上传（不重编码、不改字节）"
    )


# ── `_reference_params` 直调：多图 / 视频音频守卫 / 坏 PNG ────────────────


class _RecordingUploadClient:
    """只截"上传那一刻的字节"，不碰网络。"""

    def __init__(self) -> None:
        self.uploaded: list[tuple[Path, str | None, bytes]] = []

    async def upload_image(self, path: Path, *, filename: str | None = None) -> Any:
        self.uploaded.append((Path(path), filename, Path(path).read_bytes()))
        return UploadedFile(
            name=f"ref-{len(self.uploaded)}.png", subfolder="", type="input"
        )


class _MkdtempRecorder:
    """记录 `tempfile.mkdtemp` 建了哪些目录（用于断言建/清时序）。"""

    def __init__(self) -> None:
        self.created: list[str] = []
        self._real = tempfile.mkdtemp

    def __call__(self, *args: Any, **kwargs: Any) -> str:
        path = self._real(*args, **kwargs)
        self.created.append(path)
        return path


async def test_reference_params_多张透明图_每一张都合白底_临时目录清掉(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    first = workspace / "first.png"
    second = workspace / "second.png"
    first_bytes = _transparent_source_png()
    second_bytes = _transparent_source_png()
    first.write_bytes(first_bytes)
    second.write_bytes(second_bytes)

    mkdtemp = _MkdtempRecorder()
    # 引擎在函数体内 `import tempfile`（保住文件顶部锚点，见 `_reference_params`）⇒
    # 打的是 `tempfile` 模块本身，而不是 `engines.comfyui_engine` 的模块属性。
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    upload_client = _RecordingUploadClient()

    params, failure = await _reference_params(
        client=upload_client,
        workspace_root=workspace,
        payload={"image_paths": ["first.png", "second.png"]},
    )

    assert failure is None, failure
    assert params == {"image_paths": ["ref-1.png", "ref-2.png"]}
    assert len(upload_client.uploaded) == 2, "两张参考图都要上传"
    # ★ 刀③的靶子：只合第一张（循环外提/索引写死 0）⇒ 第二张的字节断言红。
    for (uploaded_path, _filename, uploaded_bytes), original_bytes in zip(
        upload_client.uploaded, [first_bytes, second_bytes]
    ):
        assert uploaded_bytes != original_bytes, (
            f"{uploaded_path.name} 的透明背景没合白底（只合了第一张？）"
        )
        _assert_white_flattened(uploaded_bytes)
    assert len(mkdtemp.created) == 1, "一次生成只建一个合底临时目录"
    assert not Path(mkdtemp.created[0]).exists(), "上传 await 收完后临时目录必须清掉"


async def test_reference_params_视频与音频_不触发合底_不建临时目录(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    video_bytes = b"\x00\x00\x00\x18ftypmp42-fake-video"
    audio_bytes = b"RIFF-fake-audio"
    (workspace / "clip.mp4").write_bytes(video_bytes)
    (workspace / "tone.wav").write_bytes(audio_bytes)

    mkdtemp = _MkdtempRecorder()
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    flatten_calls: list[Path] = []

    def _spy_flatten(source: Path, tmp_dir: str, index: int) -> Path:
        flatten_calls.append(source)
        raise AssertionError("视频/音频路径不许触发合底")

    # 引擎在函数体内从本模块 import 这个符号（执行时按模块属性解析）⇒ 打这里。
    monkeypatch.setattr(
        image_transparency_module, "flatten_transparent_image_to_white", _spy_flatten
    )
    upload_client = _RecordingUploadClient()

    params, failure = await _reference_params(
        client=upload_client,
        workspace_root=workspace,
        payload={"video_paths": ["clip.mp4"], "audio_paths": ["tone.wav"]},
    )

    assert failure is None, failure
    assert flatten_calls == [], "只有 image_paths 走合底（视频/音频原样上传）"
    assert mkdtemp.created == [], "没有 image_paths 不许建合底临时目录"
    assert [uploaded[2] for uploaded in upload_client.uploaded] == [
        video_bytes,
        audio_bytes,
    ], "视频/音频必须原字节上传"
    assert params == {"video_paths": "ref-1.png", "audio_paths": "ref-2.png"}


async def test_reference_params_坏PNG_响亮抛_临时目录清掉(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "broken.png").write_bytes(PNG_SIGNATURE + b"not-a-real-png")

    mkdtemp = _MkdtempRecorder()
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    upload_client = _RecordingUploadClient()

    with pytest.raises(TransparentImageUnreadableError):
        await _reference_params(
            client=upload_client,
            workspace_root=workspace,
            payload={"image_paths": ["broken.png"]},
        )

    assert upload_client.uploaded == [], "坏图不许上传（合底失败要响亮、且零上传）"
    assert len(mkdtemp.created) == 1
    assert not Path(mkdtemp.created[0]).exists(), "异常早退同样要清掉临时目录"


async def test_生成口_合底经to_thread调度_不在主线程执行(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """牙⑤（c1 判 B0b ⑤ 存活＝测试缺口）：合底必须走 `asyncio.to_thread`。

    pytest-asyncio 的 auto 模式把事件循环跑在**主线程**；`asyncio.to_thread` 的实际
    调用落在 worker 线程。若产品把 `await asyncio.to_thread(flatten...)` 改成直接同步
    调用，这里就会在主线程被记录 ⇒ 当场红。

    Why 直调 `_reference_params` 而不是走 TestClient：Starlette 的 TestClient 把 app
    跑在 portal 线程——直接同步调用也会"非主线程"，牙会假绿；生成口这条链的判据必须
    跑在主线程的事件循环上才成立。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    source_path = workspace / "transparent.png"
    source_path.write_bytes(_transparent_source_png())

    real_flatten = image_transparency_module.flatten_transparent_image_to_white
    call_threads: list[threading.Thread] = []

    def _spy_flatten(source: Path, tmp_dir: str, index: int) -> Path:
        call_threads.append(threading.current_thread())
        return real_flatten(source, tmp_dir, index)

    monkeypatch.setattr(
        image_transparency_module, "flatten_transparent_image_to_white", _spy_flatten
    )
    upload_client = _RecordingUploadClient()

    params, failure = await _reference_params(
        client=upload_client,
        workspace_root=workspace,
        payload={"image_paths": ["transparent.png"]},
    )

    assert failure is None, failure
    assert params == {"image_paths": "ref-1.png"}
    assert len(call_threads) == 1, "透明参考图必须走一次合底（包装器要转调真实函数）"
    assert call_threads[0] is not threading.main_thread(), (
        "合底必须经 asyncio.to_thread 调度（worker 线程）——直接同步调用会阻塞事件循环"
    )
    assert len(upload_client.uploaded) == 1
    assert upload_client.uploaded[0][2] != source_path.read_bytes(), (
        "包装器没转调真实合底：上传字节仍是原透明 PNG"
    )
    _assert_white_flattened(upload_client.uploaded[0][2])

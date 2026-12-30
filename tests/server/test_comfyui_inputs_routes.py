r"""参考图上传口（`src/server/routers/comfyui_inputs.py` 的 `import_comfyui_input`）的路由体测试。

| 路由 | 状态码 |
|---|---|
| `POST /api/comfyui/inputs/import` | **200** / 400 / 413 / 502 / 503 / 500 |

错误体一律 `{code, message}`；回执三键 `filename` / `media_kind` / `workspace_path`（键序即书写序）。
成功状态码是 **200**：`import_comfyui_input` 的装饰器显式 `status_code=SUCCESS_STATUS_CODE`（值为 200）。

## 期望值

期望值一律写**字面量**，不从被测模块 import——从被测模块 import 常量就等于"常量写错时测试
跟着它走"。被测模块那两个常量由 `test_路径常量就是那个字面量` 与 `test_尺寸闸常数就是200MB`
单独钉。

命名那一组的逐格期望钉的是本仓定名链的行为（`comfyui_input_name`，`src/server/routers/comfyui_inputs.py`）：
清洗基名（违禁字符 → 空格、折叠空白、trim、去首部点、按 12 个**码点**截断再 trim）、抹掉非
ASCII 码点、空则退回 `media_kind`，再拼 `hub-<uuid>-<safe_base><extension>`。工作区那份的名字与
相对路径来自既有写面 `src/canvas/upload_commit.py` 的 `store_uploaded_file`；远端那一步走
`src/engines/comfyui_client.py` 的 `ComfyUIClient.upload_image`。

## 夹具与接线

`app.include_router(...)` **在夹具里**：本文件不依赖 `src/server/app.py` 是否装了本 router，
所以这里显式装上本包 router。被测的**处理函数、工作区写面、定名、上传那一步**全是真件；
夹具只补那一行 `include_router` ＋ 把**远端**换成 `httpx.MockTransport`（不连网）。

★ 代价摆在明面上：夹具自装 ⇒ `app.py` 那一行被删掉时本文件不会红。

## 硬规矩：一个真网络请求都不发

`upload_image` 打的每一发都进 `httpx.MockTransport`（`_FakeRemote`）——不监听真端口、
不碰 6006/8188/8002、不碰任何云端。断言写在**事后**（`remote.requests`），不写在 handler 里：
`MockTransport` 的 handler 抛异常会被 httpx 包成 `TransportError`（`tests/engines/test_comfyui_client.py`
的夹具 docstring 记着这条）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engines.comfyui_client import ComfyUIClient
from server.app import create_app
from server.routers.comfyui_inputs import comfyui_input_name
from server.routers.comfyui_inputs import router as comfyui_inputs_router

import server.routers.comfyui_inputs as comfyui_inputs_module

# ── 路径与文案：**字面量**，不从被测模块 import ─────────────────────────
#
# 期望值一律写死，从被测模块 import 常量就等于"常量写错时测试跟着它走"。
# 请求全打这个字面量；被测模块那个常量由 `test_路径常量就是那个字面量` 单独钉。
INPUT_IMPORT_URL = "/api/comfyui/inputs/import"

# 错误文案（字面量；被测模块另有同名常量，由各用例的响应体断言间接钉住）。
MEDIA_KIND_MESSAGE = "media_kind must be image, audio, or video"
FILE_REQUIRED_MESSAGE = "缺少文件"
TOO_LARGE_MESSAGE = "文件过大"
UNSUPPORTED_FILE_TYPE_TEMPLATE = "不支持的 {media_kind} 文件类型"

# 错误体里的 `code`（字面量，不从被测模块 import）。
MEDIA_KIND_INVALID = "MEDIA_KIND_INVALID"
FILE_REQUIRED = "FILE_REQUIRED"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
UNSUPPORTED_FILE_TYPE = "UNSUPPORTED_FILE_TYPE"
COMFYUI_UPLOAD_FAILED = "COMFYUI_UPLOAD_FAILED"
WORKSPACE_ENROLL_FAILED = "WORKSPACE_ENROLL_FAILED"
INTERNAL_ERROR = "INTERNAL_ERROR"

# 回执三格——键序即契约。
RECEIPT_KEYS = ["filename", "media_kind", "workspace_path"]

# 定名模板：`hub-<uuid>-<safe_base><extension>`；uuid 是标准 v4（版本位 4）。
STARDUST_NAME_RE = re.compile(
    r"^hub-[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}-.+$"
)

# 一个 1×1 PNG（与 `tests/server/test_upload_import_routes.py` 同一份字节）。
PNG_BYTES = bytes.fromhex(
    "89504e470d0a0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
    "00000049454e44ae426082"
)


# ── 假远端（唯一被换掉的那一个协作件）──────────────────────────────────


class _FakeRemote:
    """`httpx.MockTransport` 的 handler ＋ 收到过的请求清单。

    `receipt` / `failure` 两条路各管一格：回执（含坏回执）与"根本没连上/非 2xx"。
    """

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.receipt: httpx.Response | None = None
        self.failure: BaseException | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failure is not None:
            raise self.failure
        if self.receipt is not None:
            return self.receipt
        # ComfyUI 的回执三键（`src/engines/comfyui_client.py` 的 `UploadedFile`：`name` / `subfolder` / `type`）。
        # ★ 这一格的名字**随便给**：本路由回给客户端的是**服务端自己定的名**，
        # 不拿云端回执名当 `filename`。
        return httpx.Response(
            200, json={"name": "hub-from-remote.png", "subfolder": "", "type": "input"}
        )


@pytest.fixture
def remote() -> _FakeRemote:
    return _FakeRemote()


@pytest.fixture
def app(tmp_path: Path, remote: _FakeRemote) -> FastAPI:
    (tmp_path / "ws").mkdir()
    application = create_app(tmp_path / "ws" / "canvas.json")
    # 本文件自己装 router：不依赖 `src/server/app.py` 的接线行。
    application.include_router(comfyui_inputs_router)
    # 远端换成假远端：**客户端本身是真件**（`ComfyUIClient`），只有它手里那个
    # httpx 传输换了（不连网）。
    engine = application.state.canvas_group_executor.generate_engine
    engine.client = ComfyUIClient(
        base_url="http://fake-remote.test:6006",
        http=httpx.AsyncClient(transport=httpx.MockTransport(remote.handle)),
    )
    return application


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _upload(
    client: TestClient,
    data: bytes = PNG_BYTES,
    *,
    name: str = "frame.png",
    media_kind: str | None = "image",
    content_type: str = "image/png",
) -> httpx.Response:
    """发一次 multipart：`file` ＋（可选）`media_kind`。

    ★ `media_kind` 走 `data=`（**普通字段**）、`file` 走 `files=`（文件 part）——
    与路由只认的两个字段同形。
    """
    files = {"file": (name, data, content_type)}
    form: dict[str, Any] = {}
    if media_kind is not None:
        form["media_kind"] = media_kind
    return client.post(INPUT_IMPORT_URL, files=files, data=form)


def _sent_name(remote: _FakeRemote) -> str:
    """从假远端收到的那一发里抠出 multipart 的 `filename=` 那一格。"""
    assert len(remote.requests) == 1, f"远端收到的请求数不对：{len(remote.requests)}"
    match = re.search(rb'filename="([^"]*)"', remote.requests[0].content)
    assert match is not None, "multipart 里没有 filename= 那一格"
    return match.group(1).decode("utf-8")


# 定名里的 uuid 抠掉再比（`hub-<uuid>-<safe_base><extension>` 里只有它是随机的）。
_UUID_IN_STARDUST_NAME_RE = re.compile(r"^hub-[0-9a-f-]{36}-")


def _without_uuid(name: str) -> str:
    return _UUID_IN_STARDUST_NAME_RE.sub("hub-", name)


# ── 手拼 multipart（httpx 的 `files=` 发不出来的那几种形状）────────────────
#
# Why 要这一条路：httpx 会把**空文件名**那一格整个省掉（part 就成普通字段），
# 也表达不出"同名的两个 file part"。这两格都得手拼。

RAW_BOUNDARY = "c1a-raw-boundary"


def _raw_multipart(*parts: tuple[str, str | None, str]) -> bytes:
    """`(字段名, 文件名, 正文)` 逐条拼一份 multipart。

    `文件名=None` ⇒ 这个 part **没有** `filename=` 那一格（普通字段）；
    `文件名=""` ⇒ 有那一格、但值为空。
    """
    chunks: list[bytes] = []
    for name, filename, payload in parts:
        disposition = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            disposition += f'; filename="{filename}"'
        chunks.append(
            (
                f"--{RAW_BOUNDARY}\r\n{disposition}\r\n"
                "Content-Type: application/octet-stream\r\n\r\n"
                f"{payload}\r\n"
            ).encode("utf-8")
        )
    chunks.append(f"--{RAW_BOUNDARY}--\r\n".encode("utf-8"))
    return b"".join(chunks)


def _post_raw(test_client: TestClient, body: bytes) -> httpx.Response:
    return test_client.post(
        INPUT_IMPORT_URL,
        content=body,
        headers={"content-type": f"multipart/form-data; boundary={RAW_BOUNDARY}"},
    )


# ── 一、注册形状 ────────────────────────────────────────────────────────


def test_路径与方法固定(client: TestClient) -> None:
    """请求打到 `INPUT_IMPORT_URL` 回 200。

    没装 router 的 app 上同一请求必然是 404——所以这条同时是"装上了"的证明。
    """
    response = _upload(client)
    assert response.status_code == 200, response.text


def test_路径常量就是那个字面量() -> None:
    """被测模块那个常量必须**就是**请求打的那串（防"常量写对了、装饰器写歪了"）。"""
    assert comfyui_inputs_module.INPUT_IMPORT_PATH == INPUT_IMPORT_URL


def test_成功状态码是200_不是201(client: TestClient) -> None:
    """成功回 200，不是框架对 POST 的默认 201（`import_comfyui_input` 显式 `status_code=200`）。"""
    response = _upload(client)
    assert response.status_code == 200


def test_没有账号鉴权门(client: TestClient) -> None:
    """本 app **就是**工作区宿主本身，没有独立的网关角色层。

    这里钉的是**行为面**：不带任何头/账号信息也照常答。
    """
    response = client.post(
        INPUT_IMPORT_URL,
        files={"file": ("frame.png", PNG_BYTES, "image/png")},
        data={"media_kind": "image"},
    )
    assert response.status_code == 200


# ── 二、校验与闸（含**次序**）──────────────────────────────────────────


@pytest.mark.parametrize(
    ("media_kind", "name", "content_type"),
    [
        ("image", "frame.png", "image/png"),
        ("audio", "voice.mp3", "audio/mpeg"),
        ("video", "clip.mp4", "video/mp4"),
    ],
)
def test_三值枚举各过(
    client: TestClient, media_kind: str, name: str, content_type: str
) -> None:
    """三值逐条；回显那一格**与传入值相同**。"""
    response = _upload(client, name=name, media_kind=media_kind, content_type=content_type)
    assert response.status_code == 200, response.text
    assert response.json()["media_kind"] == media_kind


@pytest.mark.parametrize("media_kind", ["", "IMAGE", "Image", "text", "images", " image"])
def test_坏枚举拒(client: TestClient, media_kind: str) -> None:
    """**严格全等**三值之一，其余（含空串、大小写、带空格）一律 400。

    消息就是 `media_kind must be image, audio, or video`。
    """
    response = _upload(client, media_kind=media_kind)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": MEDIA_KIND_INVALID,
        "message": MEDIA_KIND_MESSAGE,
    }


def test_缺media_kind字段_拒(client: TestClient) -> None:
    """没带 `media_kind` 字段 ⇒ 取不到值 ⇒ 同样落 400 那一句。"""
    response = _upload(client, media_kind=None)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": MEDIA_KIND_INVALID,
        "message": MEDIA_KIND_MESSAGE,
    }


def test_缺file字段_拒(client: TestClient) -> None:
    """没有文件 part ⇒ 400 `缺少文件`。"""
    response = client.post(INPUT_IMPORT_URL, data={"media_kind": "image"})
    assert response.status_code == 400, response.text
    assert response.json() == {"code": FILE_REQUIRED, "message": FILE_REQUIRED_MESSAGE}


def test_空文件也拒(client: TestClient) -> None:
    """同一句闸的另一半：文件到了但**一个字节都没有**。"""
    response = _upload(client, b"")
    assert response.status_code == 400, response.text
    assert response.json() == {"code": FILE_REQUIRED, "message": FILE_REQUIRED_MESSAGE}


def test_尺寸闸_超一字节拒_压线过(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, remote: _FakeRemote
) -> None:
    """200MB 闸：把常数压小来打闸（`test_upload_import_routes.py` 同一手法）。

    ★ **413 + `文件过大` 的映射**：`_read_file_within_limit`（`src/server/routers/comfyui_inputs.py`）
    逐块累计字节，超过 `MAX_COMFY_INPUT_BYTES` 回 `None`；`import_comfyui_input` 随即回
    `_payload_too_large()`（413，message 就是 `文件过大`）。闸在读文件时，**先于媒种校验**，
    也先于任何写盘/上传。精确压线（字节数 == 上限）放行，超一字节即 413。
    """
    monkeypatch.setattr(comfyui_inputs_module, "MAX_COMFY_INPUT_BYTES", 10)

    response = _upload(client, b"x" * 11)
    assert response.status_code == 413, response.text
    assert response.json() == {"code": PAYLOAD_TOO_LARGE, "message": TOO_LARGE_MESSAGE}
    assert remote.requests == []  # 闸在**任何**写盘/上传之前

    response = _upload(client, b"x" * 10, name="exact.png")
    assert response.status_code == 200, response.text


def test_尺寸闸常数就是200MB() -> None:
    """`MAX_COMFY_INPUT_BYTES` 就是 200 * 1024 * 1024（`src/server/routers/comfyui_inputs.py`）。"""
    assert comfyui_inputs_module.MAX_COMFY_INPUT_BYTES == 200 * 1024 * 1024


def test_媒种先于文件判(client: TestClient) -> None:
    """**次序**：先查 `media_kind`，再查 `file`。

    所以"没文件 ＋ 坏媒种"这一格回的是**媒种**那一句。
    """
    response = client.post(INPUT_IMPORT_URL, data={"media_kind": "nope"})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == MEDIA_KIND_MESSAGE


def test_尺寸闸先于媒种判(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**次序**的另一半：尺寸闸在读文件时（媒种校验之前），
    所以"超限 ＋ 坏媒种"回 413，不是 400 那句媒种。
    """
    monkeypatch.setattr(comfyui_inputs_module, "MAX_COMFY_INPUT_BYTES", 4)
    response = _upload(client, b"x" * 5, media_kind="nope")
    assert response.status_code == 413, response.text


# 白名单（三个媒种共 17 个扩展名）。
ALLOWED_BY_KIND: dict[str, list[str]] = {
    "image": [".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"],
    "audio": [".wav", ".mp3", ".flac", ".ogg", ".m4a", ".aac"],
    "video": [".mp4", ".mov", ".webm", ".mkv", ".avi"],
}


@pytest.mark.parametrize(
    ("media_kind", "extension"),
    [(kind, ext) for kind, exts in ALLOWED_BY_KIND.items() for ext in exts],
)
def test_扩展名白名单_十七个全过(
    client: TestClient, media_kind: str, extension: str
) -> None:
    """三个集合逐条：17 个扩展名一个不落，全部 200。"""
    response = _upload(
        client,
        name=f"asset{extension.upper()}",  # ★ 大写扩展名也过：比较前已小写化（`_extension_of`）
        media_kind=media_kind,
        content_type="application/octet-stream",
    )
    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("media_kind", "name"),
    [
        ("image", "voice.mp3"),  # 音频扩展名混进 image
        ("image", "clip.mp4"),
        ("audio", "frame.png"),
        ("video", "frame.png"),
        ("video", "voice.wav"),
        ("image", "notes.txt"),
        ("image", "archive.tar.gz"),  # extname 只取最后一段 ⇒ `.gz`
    ],
)
def test_扩展名不属于该媒种拒(client: TestClient, media_kind: str, name: str) -> None:
    """`` `不支持的 {media_kind} 文件类型` ``——**模板串**，
    带变量；三种媒种各试一遍（消息里那个词跟着换）。
    """
    response = _upload(client, name=name, media_kind=media_kind)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": UNSUPPORTED_FILE_TYPE,
        "message": UNSUPPORTED_FILE_TYPE_TEMPLATE.format(media_kind=media_kind),
    }


@pytest.mark.parametrize("name", ["noext", "noext.", ".png", ".hidden.png", "..", "."])
def test_没有可认的扩展名拒(client: TestClient, name: str) -> None:
    """前导点文件与无后缀名字都按"没有扩展名"拒：`noext` → 空、`noext.` → `.`
    （不在白名单）、`.png` / `.hidden.png` / `..` / `.` → 基名以点开头 ⇒ 无扩展名
    ——**六个都不在三张集合里** ⇒ 400。

    ★ 顺带钉住"前导点文件"这一族：`.png` 看起来像 png、`.hidden.png` 看起来像 png，
    但基名以点开头就按无扩展名处置。
    """
    response = _upload(client, name=name)
    assert response.status_code == 400, response.text
    assert response.json()["code"] == UNSUPPORTED_FILE_TYPE


def test_前导点名字_按无扩展名拒绝(client: TestClient) -> None:
    r"""前导点文件按**无扩展名**处理：`..png` 的基名以点开头，扩展名那半是空串
    ⇒ 过不了白名单 ⇒ 400 `UNSUPPORTED_FILE_TYPE`（`_extension_of`）。

    这一格钉的是"前导点判据先于取后缀"：把前导点当普通字符、取最后一段后缀，
    `..png` 会拿到 `.png` 而被放行——本产品点名拒绝这类名字。
    """
    response = _upload(client, b"x", name="..png")
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": UNSUPPORTED_FILE_TYPE,
        "message": UNSUPPORTED_FILE_TYPE_TEMPLATE.format(media_kind="image"),
    }


def test_空文件名的part_当没有文件那一格() -> None:
    """手工拼一份 `filename=""` 的 multipart（**不走 httpx 的 files=**：它会把空文件名那一格
    整个省掉，part 就变成普通字段了——那是夹具行为，不是路由行为）。

    带 `filename=""` 的 part 到路由时等同于"文件没到"那一格（`file` 为 None，或 `file.filename`
    为空）⇒ 400 `缺少文件`。
    """
    bare = FastAPI()
    bare.include_router(comfyui_inputs_router)
    with TestClient(bare) as test_client:
        response = _post_raw(
            test_client,
            _raw_multipart(("media_kind", None, "image"), ("file", "", "PNGDATA")),
        )
    assert response.status_code == 400, response.text
    assert response.json() == {"code": FILE_REQUIRED, "message": FILE_REQUIRED_MESSAGE}


def test_两个file_part_取最后一个(client: TestClient, remote: _FakeRemote) -> None:
    """★ 多个同名 `file` part 时，落的是**最后一个**。

    Starlette 的 multipart 解析：同名字段后写覆盖先写 ⇒ 200 ＋ `second.png` 进工作区 ＋
    远端收到的也是它（第三个 part 的字节 `SECONDBYTES`）。

    本用例把这处**解析行为**钉住，免得将来（换 starlette / 换解析器）静默改成"取第一个"。
    """
    response = _post_raw(
        client,
        _raw_multipart(
            ("media_kind", None, "image"),
            ("file", "first.png", "FIRSTBYTES"),
            ("file", "second.png", "SECONDBYTES"),
        ),
    )
    assert response.status_code == 200, response.text
    assert response.json()["workspace_path"] == "second.png"
    assert (_workspace(client) / "second.png").read_bytes() == b"SECONDBYTES"
    assert not (_workspace(client) / "first.png").exists()
    assert len(remote.requests) == 1
    assert b"SECONDBYTES" in remote.requests[0].content
    assert b"FIRSTBYTES" not in remote.requests[0].content
    assert _sent_name(remote).endswith("-second.png")


# ── 三、服务端定名 ─────────────────────────────────────────────────────


def test_定名模板_hub_uuid_安全基_扩展名(client: TestClient, remote: _FakeRemote) -> None:
    """定名模板：`hub-<uuid>-<safe_base><extension>`（`comfyui_input_name`）。

    - uuid 是**标准 v4**（8-4-4-4-12、版本位 4）；
    - `safe_base` ＝ 清洗后的基名抹掉非 ASCII 码点、截 100 个码点，空则退回 `media_kind`；
    - 名字里那半扩展名是小写化过的那个，不是名字里写的那个。
    """
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 200, response.text
    filename = response.json()["filename"]
    assert STARDUST_NAME_RE.match(filename), filename
    assert filename.endswith(".png")


def test_大写扩展名_基名照样剥(
    client: TestClient, remote: _FakeRemote
) -> None:
    """剥后缀**大小写不敏感**：扩展名已统一小写，基名按同一口径比较后剥除
    （`_basename_without_extension`）⇒ `PHOTO.PNG` 的基名是 `PHOTO`，
    定名是 `hub-<uuid>-PHOTO.png`。
    """
    response = _upload(client, b"x", name="PHOTO.PNG")
    assert response.status_code == 200, response.text
    assert response.json()["filename"].endswith("-PHOTO.png")


def test_基名清洗_三条正则(client: TestClient) -> None:
    """`_sanitize_file_name` 的清洗步骤走**线上**这几格：

    | 原名 | 去掉扩展名的基名 | 清洗后基名 | 为什么 |
    |---|---|---|---|
    | `  spaced  name  .png` | `  spaced  name  ` | `spaced name` | 折叠空白 ＋ trim |
    | `a b c d e f g h i j k l m n o.png` | 15 个词 | `a b c d e f` | **12 个码点**（`DEFAULT_NAME_MAX_CHARS = 12`）再 trim |
    | `my  photo.jpg` | `my  photo` | `my photo` | 折叠空白 |
    | `trail. .png` | `trail. ` | `trail.` | trim（点留着 ⇒ 落地名里那两格点也留着） |

    ★ 前导点文件（`.hidden.png` 等）走不到这里：扩展名那一步先按无扩展名拒（400）。
    去首部点那一步由定名函数的直接调用钉着（`NAMING_CASES`）。

    ★ 制表符/换行那几格**不在这里**：httpx 会把文件名里的控制字符转义成 `%09`
    （夹具行为），要看那几格得直接调定名函数——见 `NAMING_CASES` 那一组用例。
    """
    cases = [
        ("  spaced  name  .png", "-spaced name.png"),
        ("a b c d e f g h i j k l m n o.png", "-a b c d e f.png"),
        ("my  photo.jpg", "-my photo.jpg"),
        ("trail. .png", "-trail..png"),
    ]
    for name, tail in cases:
        response = _upload(client, b"x", name=name)
        assert response.status_code == 200, (name, response.text)
        filename = response.json()["filename"]
        assert filename.endswith(tail), (name, filename)


# 定名函数的逐格期望（uuid 抠掉再比）。
# ★ 只收**平台无关**的那些名（`a:b*…` 那种 win32 的盘符语义不在里面）。
NAMING_CASES: tuple[tuple[str, str], ...] = (
    ("my photo.jpg", "hub-my photo.jpg"),
    ("my  photo.jpg", "hub-my photo.jpg"),  # 折叠空白
    ("  spaced  name  .png", "hub-spaced name.png"),
    (".hidden.png", "hub-hidden.png"),  # 去首部点
    ("  .leading.dot.png", "hub-leading.dot.png"),
    ("PHOTO.PNG", "hub-PHOTO.png"),  # ★ 大小写不敏感 ⇒ 剥得动
    ("x.MP4", "hub-x.mp4"),  # 扩展名那半统一小写后剥除
    ("..png", "hub-png"),  # 前导点 ⇒ 无扩展名；基名去首部点后是 `png`
    ("trail. .png", "hub-trail..png"),
    ("a b c d e f g h i j k l m n o.png", "hub-a b c d e f.png"),  # 12 个码点
    ("bracket[]name.png", "hub-bracket[]nam.png"),  # 12 个码点（**码点**不是字节）
    ("tab\tname.png", "hub-tab name.png"),  # \t 是 JS \s ⇒ 折叠成一个空格
    ("a-b_c.d.png", "hub-a-b_c.d.png"),  # 点与下划线都留着
    ("pct%20name.png", "hub-pct%20name.png"),  # `%` 不在禁字符里，留着
    ("quote'name.png", "hub-quote'name.png"),
    ("黑金高级.png", "hub-image.png"),  # 抹空 ⇒ 退媒种
    ("参考图-01.png", "hub--01.png"),  # 抹掉非 ASCII，剩下的 `-01` 留着
    ("中文 English 混排.png", "hub-English.png"),  # ★ 先按 12 个码点截，再抹非 ASCII
)


@pytest.mark.parametrize(("name", "expected"), NAMING_CASES)
def test_定名函数_逐格期望(name: str, expected: str) -> None:
    """定名那一路的逐格期望（uuid 抠掉再比）。

    ★ 表里最后三格（非 ASCII）：非 ASCII 码点被抹掉（`_ascii_base`），抹空则退回
    `media_kind`——例如 `黑金高级` → 空 → `image`、`参考图-01` → `-01`、
    `中文 English 混排` → `English`。
    """
    assert _without_uuid(comfyui_input_name(name, "image")) == expected


def test_非ASCII原名_回执名ASCII_工作区留原名(
    client: TestClient, remote: _FakeRemote
) -> None:
    """★★ 最要紧的一格。

    远端上传口 `_require_ascii_filename`（`src/engines/comfyui_client.py`）**一律拒收非 ASCII**；
    本路由的处置是**服务端先定一个 ASCII 名**（定名权在服务端）：非 ASCII 码点被抹掉，
    抹空则退回 `media_kind`（`comfyui_input_name`）。

    工作区那一份**留原名**（`store_uploaded_file` 的返回里 `relative` 是清洗后的原名）。
    """
    response = _upload(client, b"x", name="黑金高级.png")
    assert response.status_code == 200, response.text
    filename = response.json()["filename"]
    assert filename.isascii(), filename
    assert filename.endswith("-image.png"), filename  # 全抹空 ⇒ 退回媒种（`|| mediaKind`）
    assert response.json()["workspace_path"] == "黑金高级.png"

    # 远端收到的**也是**那个 ASCII 名（传输那一格不许漏出非 ASCII）。
    assert _sent_name(remote) == filename

    # 工作区根下那份留原名、字节一致。
    assert (_workspace(client) / "黑金高级.png").read_bytes() == b"x"


def test_中西混排_抹掉非ASCII后仍是ASCII(client: TestClient) -> None:
    """混排名：非 ASCII 抹掉、ASCII 留着（`参考图-01` → `-01`），且**整体仍 ASCII**。"""
    response = _upload(client, b"x", name="参考图-01.png")
    assert response.status_code == 200, response.text
    filename = response.json()["filename"]
    assert filename.isascii(), filename
    assert filename.endswith("--01.png"), filename


@pytest.mark.parametrize(
    "name",
    ["黑 金.png", "。。.png", "😀.png", "全中文名字.png", "中文 English 混排.png"],
)
def test_刁钻名字_前缀与ASCII不变(client: TestClient, name: str) -> None:
    """不管基名被抹成什么样，**名字一定是 `hub-` 开头 ＋ 全 ASCII ＋ 非空**
    （前两条是模板给的；第三条由 `or media_kind` 兜）。

    ★ 这几格是 ASCII 过滤的边界：抹空 ⇒ 退媒种；抹成只剩空格 ⇒ 补一次
    trim 后再判空（清洗那一步的 trim 在 ASCII 过滤**之前**，过滤会把中英混排留下前导/尾随空格）。
    """
    response = _upload(client, b"x", name=name)
    assert response.status_code == 200, response.text
    filename = response.json()["filename"]
    assert STARDUST_NAME_RE.match(filename), filename
    assert filename.isascii(), filename
    assert filename.endswith(".png")


def test_定名不拿远端回执名(client: TestClient, remote: _FakeRemote) -> None:
    """回给客户端的是**服务端自己定的名**，不是云端回执里那个 `name`
    （`UploadedFile` 的 docstring 明说回执名可能与送出的不同）。
    """
    response = _upload(client, b"x", name="frame.png")
    assert response.json()["filename"] != "hub-from-remote.png"


# ── 四、远端那一步（假远端）────────────────────────────────────────────


def test_上传的那一发_字节与名字与字段(
    client: TestClient, remote: _FakeRemote
) -> None:
    """②"调 `upload_image` 把字节传远端"这一跳的真身：

    - 端点是 `/upload/image`（`src/engines/comfyui_client.py` 的 `ENDPOINT_UPLOAD_IMAGE`）；方法 POST；
    - multipart 字段名 `image`（`FIELD_IMAGE`）＋ `overwrite` 那一格；
    - **文件字节完整**过去了（工作区写的是同一份字节）。
    """
    payload = PNG_BYTES
    response = _upload(client, payload, name="frame.png")
    assert response.status_code == 200, response.text

    assert len(remote.requests) == 1
    sent = remote.requests[0]
    assert sent.method == "POST"
    assert sent.url.path == "/upload/image"
    assert b'name="image"' in sent.content
    assert b'name="overwrite"' in sent.content
    assert payload in sent.content
    # 送出去的名字 = 回执里那个名字（同一格里出来的）。
    assert _sent_name(remote) == response.json()["filename"]


def test_远端非2xx_502且工作区那份还在(
    client: TestClient, remote: _FakeRemote
) -> None:
    """远端上传失败 ⇒ **报错不静默**。

    选 **502** 的理由：这一跳是替客户端打给**上游**的一发，失败不是客户端改入参
    能修的。工作区那份**已经在盘上**（步骤 ① 在前）⇒ 可重传，用例顺带钉住这一点。
    """
    remote.receipt = httpx.Response(500, text="<html>boom</html>")

    response = _upload(client, b"payload", name="frame.png")
    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == COMFYUI_UPLOAD_FAILED
    assert body["message"], "502 那一格必须带话（客户端要能看出发生了什么）"

    # ① 先于 ②：工作区那份已经落好了。
    assert (_workspace(client) / "frame.png").read_bytes() == b"payload"


def test_远端回执坏_502(client: TestClient, remote: _FakeRemote) -> None:
    """回执不是 JSON 对象 / 缺 `name` ⇒ `ComfyUIClientError` ⇒ 同样是 502（不静默吞）。"""
    remote.receipt = httpx.Response(200, text="not json at all")
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 502, response.text
    assert response.json()["code"] == COMFYUI_UPLOAD_FAILED


def test_远端连不上_502(client: TestClient, remote: _FakeRemote) -> None:
    """网络层失败（`httpx.ConnectError` 是 `httpx.HTTPError` 的一支）⇒ 502，不是 500。"""
    remote.failure = httpx.ConnectError("假装连不上")
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 502, response.text
    assert response.json()["code"] == COMFYUI_UPLOAD_FAILED


# ── 五、回执形状 ──────────────────────────────────────────────────────


def test_回执三格逐键与键序(client: TestClient) -> None:
    """回执三键：`filename` / `media_kind` / `workspace_path`（**键序即书写序**）。"""
    response = _upload(client, b"x", name="frame.png", media_kind="image")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == RECEIPT_KEYS
    assert isinstance(body["filename"], str)
    assert body["media_kind"] == "image"  # 回显的就是输入那一格
    assert body["workspace_path"] == "frame.png"


def test_工作区那一份_用原名_同一份字节(client: TestClient) -> None:
    """`workspace_path` 是"工作区根下**原名**那份"的相对路径。

    相对路径由既有写面给（`src/canvas/upload_commit.py` 的 `store_uploaded_file`）：
    落工作区根、解 multipart 名、`[/\\:\0]` → `_`、`relative` 用 `/`——**本路由不另造一份拼法**。
    """
    response = _upload(client, PNG_BYTES, name="my photo.jpg", content_type="image/jpeg")
    assert response.status_code == 200, response.text
    assert response.json()["workspace_path"] == "my photo.jpg"
    assert (_workspace(client) / "my photo.jpg").read_bytes() == PNG_BYTES
    # 工作区根**就是**那一层：没有子目录（`folder` / `use_default_dir` 都空 ⇒ 工作区根）。
    assert not response.json()["workspace_path"].startswith("/")
    assert "\\" not in response.json()["workspace_path"]


def test_同名再来一次_工作区让位_远端名字仍新(
    client: TestClient, remote: _FakeRemote
) -> None:
    """同名第二次：工作区那份走既有写面的 `(1)` 让位，
    而远端那半每次都带**新的 uuid**（`comfyui_input_name` 的模板）——两个名字各管各的。
    """
    first = _upload(client, b"one", name="dup.png")
    second = _upload(client, b"two", name="dup.png")
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["workspace_path"] == "dup.png"
    assert second.json()["workspace_path"] == "dup(1).png"
    assert first.json()["filename"] != second.json()["filename"]
    assert (_workspace(client) / "dup.png").read_bytes() == b"one"
    assert (_workspace(client) / "dup(1).png").read_bytes() == b"two"


# ── 六、入册失败与接线缺口 ─────────────────────────────────────────────


def test_入册失败_503_固定那句话(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """入册结果缺 `id` 或带真值 `enrollError` ⇒ 503，消息是
    `工作区资产入册失败：` ＋ 错误文案（缺键时兜底 `缺少资产 id`）。

    这一格由工作区写面（`store_uploaded_file`）回报：入册不成时它给 `enrollError`。
    **不吞**：吞掉就是"200 回执里那一格其实没入上册"（静默失败）。
    """
    from types import SimpleNamespace

    service = client.app.state.canvas_service  # type: ignore[attr-defined]

    def _fail(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(kind="rejected", reason="index says no", record=None)

    monkeypatch.setattr(service.vault, "enroll_asset", _fail, raising=False)
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 503, response.text
    assert response.json() == {
        "code": WORKSPACE_ENROLL_FAILED,
        "message": "工作区资产入册失败：index says no",
    }


@pytest.mark.parametrize(
    ("enroll_error", "expected_status"),
    [("", 200), ("boom", 503), (None, 200)],
)
def test_入册判据走JS真值_空串不算错(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    enroll_error: str | None,
    expected_status: int,
) -> None:
    r"""★ 条件那半是**真值**（truthy）判定，消息那半是 **nullish**（`??`）判定——两套语义别混：

    - 条件：`id` 假值 **或** `enrollError` 真值 ⇒ 503；空串是假值 ⇒ **不报错**；
    - 消息：`enrollError` 缺键 / `None` 才落 `"缺少资产 id"`；空串算有值，直接带出去。

    `enroll_error is not None` 会在"**有 id ＋ 空串**"那一格判成报错——与真值语义**正好相反**；
    `is_truthy` 才同判。

    ★ **这一格在现有接线下走不到**：既有写面
    （`src/canvas/upload_commit.py` 的 `store_uploaded_file`）的三个出口**互斥**——入册成功给 `{"id": …}`、
    失败给 `{"enrollError": …}`、扩展名认不出则**两个都不给**；所以"有 id 且 enrollError 为真"
    在盘上没有任何一条路径 ⇒ **挡住它的是写面那三支的互斥 ＋ `not is_truthy(id)` 那半**。
    本用例因此用**替身写面**（monkeypatch `store_uploaded_file` 的**返回值**）钉住 handler 这一格：
    将来写面若改成"两个键都给"，这一格的行为已经被钉死，不会静默翻面。
    """
    import server.routers.comfyui_inputs as module

    # 三格**都有 id**——差的只是 `enrollError` 那一格（本用例的靶子）。
    stored: dict[str, Any] = {
        "ok": True,
        "path": "frame.png",
        "relative": "frame.png",
        "id": "asset-1",
    }
    if enroll_error is not None:
        stored["enrollError"] = enroll_error

    workspace = client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]

    def _fake(raw: bytes, original_name: str, **kwargs: Any) -> Any:
        # 替身也得把"工作区那份"落到盘上：放行那两格会接着读它去传远端
        # （`upload_image` 收的是路径）。
        (workspace / "frame.png").write_bytes(raw)
        return stored

    monkeypatch.setattr(module, "store_uploaded_file", _fake)
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == expected_status, response.text
    if expected_status == 200:
        assert response.json()["workspace_path"] == "frame.png"


def test_入册判据_缺id那半照旧报错(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    r"""条件的**另一半**（`id` 那半）不受影响：没 id 就报 503（写面两个键都不给的那一格，
    例如入册时算不出资产 id —— 本用例用夹具把写面回成"只有 ok/path/relative"）。

    ★ 消息里的兜底那半走 **nullish**（`??`）——与条件那半的**真值**判定不是同一条：

    | `enrollError` | 条件那半（真值） | 消息那半（`??`） |
    |---|---|---|
    | 缺键 / `null` | 假 | 落 `"缺少资产 id"` |
    | **空串** | **假** | **直接带出去**（⇒ 消息以冒号空格收尾） |

    两格都钉住（第二格正是"两套语义别混"的靶子）。
    """
    import server.routers.comfyui_inputs as module

    stored: dict[str, Any] = {"ok": True, "path": "frame.png", "relative": "frame.png"}

    def _fake(*args: Any, **kwargs: Any) -> Any:
        return stored

    monkeypatch.setattr(module, "store_uploaded_file", _fake)
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 503, response.text
    assert response.json() == {
        "code": WORKSPACE_ENROLL_FAILED,
        "message": "工作区资产入册失败：缺少资产 id",
    }

    stored["enrollError"] = ""  # 空串：`??` **不兜**它
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 503, response.text
    assert response.json() == {
        "code": WORKSPACE_ENROLL_FAILED,
        "message": "工作区资产入册失败：",
    }


def test_裸app没接服务_500且不静默() -> None:
    """裸 app（连 `canvas_service` 都没有）⇒ 500 ＋ `INTERNAL_ERROR`，不是 404/200 的谎话。

    Why 500：缺的是**服务端**那一半接线（工作区与远端客户端两格
    都得在——`app.state.canvas_service` ＋ `…generate_engine.client`）。
    """
    bare = FastAPI()
    bare.include_router(comfyui_inputs_router)
    with TestClient(bare) as test_client:
        response = test_client.post(
            INPUT_IMPORT_URL,
            files={"file": ("frame.png", PNG_BYTES, "image/png")},
            data={"media_kind": "image"},
        )
    assert response.status_code == 500, response.text
    assert response.json()["code"] == INTERNAL_ERROR
    assert response.json()["message"]


def test_没接远端客户端_500且不静默(app: FastAPI) -> None:
    """工作区在、**远端客户端那一格缺**（`…generate_engine.client`）⇒ 同样 500 ＋ 有话。

    这条单独要走一遍：它是"上传那一跳没接上"，与上面那条（连工作区都没接）不是同一处缺口
    ——两处都得有自己的出口，不许有一处静默。
    """
    app.state.canvas_group_executor = None
    with TestClient(app) as test_client:
        response = test_client.post(
            INPUT_IMPORT_URL,
            files={"file": ("frame.png", PNG_BYTES, "image/png")},
            data={"media_kind": "image"},
        )
    assert response.status_code == 500, response.text
    assert response.json()["code"] == INTERNAL_ERROR
    assert "canvas_group_executor" in response.json()["message"]


def test_意外异常走统一出口500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """工作区写面抛了（不是路由认得出的那几种错）⇒ 走本仓统一出口 500，**不静默**。"""
    import server.routers.comfyui_inputs as module

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise OSError("盘写不动了")

    monkeypatch.setattr(module, "store_uploaded_file", _boom)
    response = _upload(client, b"x", name="frame.png")
    assert response.status_code == 500, response.text
    assert response.json()["code"] == INTERNAL_ERROR
    assert "盘写不动了" in response.json()["message"]

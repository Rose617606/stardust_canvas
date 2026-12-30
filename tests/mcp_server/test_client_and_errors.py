"""接缝的两端：**报文怎么发**（`client.py`）与**失败怎么翻**（`errors.py`）。

用 `httpx.MockTransport` 当假网关——它是"真请求对象"级别的替身（能看到方法、URL、
查询串、头、body），不是 mock 函数；所以"参数有没有发出去"这种事能真断言，
而不是断言"我们调了自己的方法"。
"""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from mcp_server.client import (
    GROUP_RECENT_OUTPUTS_PATH,
    CanvasHttpClient,
)
from mcp_server.config import (
    CANVAS_TRUST_ENV_ENV,
    DEFAULT_CANVAS_BASE_URL,
    SESSION_ID_HEADER,
    CanvasServerConfig,
)
from mcp_server.errors import (
    MISSING_MESSAGE_FALLBACK,
    CanvasResponseShapeError,
    CanvasRouteError,
    CanvasServerUnreachableError,
    parse_error_body,
    parse_error_details,
)

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
async def make_client() -> AsyncIterator[Callable[..., CanvasHttpClient]]:
    """造一个挂在假网关上的客户端；用例结束统一 `aclose`（约定：连接由建它的人关）。"""
    created: list[CanvasHttpClient] = []

    def _make(handler: Handler, **config: Any) -> CanvasHttpClient:
        client = CanvasHttpClient(
            CanvasServerConfig(**config),
            transport=httpx.MockTransport(handler),
        )
        created.append(client)
        return client

    yield _make
    for client in created:
        await client.aclose()


# ── 错误体解析（`errors.parse_error_body`）──────────────────────


def test_错误体解析_带码带话() -> None:
    """改坏它：只取 message 丢掉 code —— agent 失去"该不该重试"的分流依据，红。"""
    code, message = parse_error_body(400, '{"code":"INVALID_REQUEST","message":"bad shape"}')
    assert (code, message) == ("INVALID_REQUEST", "bad shape")


def test_错误体解析_不是JSON时保留原始文本() -> None:
    """改坏它：非 JSON 体静默成一句空话 —— 排障时唯一线索没了，红。"""
    code, message = parse_error_body(502, "<html>bad gateway</html>")
    assert code is None
    assert "bad gateway" in message


def test_错误体解析_空体也有话说() -> None:
    """改坏它：空体回空串 —— 工具会回一句 `Error: `（后面什么都没有），红。"""
    code, message = parse_error_body(502, "   ")
    assert code is None
    assert message == "HTTP 502 with an empty body"


def test_错误体解析_缺message时给兜底句而不是空() -> None:
    """改坏它：缺 message 就回 `"None"`（Python 的 str(None)）—— 那是对 agent 撒谎，红。"""
    code, message = parse_error_body(409, '{"code":"CONFLICT"}')
    assert code == "CONFLICT"
    assert message == MISSING_MESSAGE_FALLBACK


def test_错误体解析_超长原始文本被压成一行并截断() -> None:
    """改坏它：回执全文整段塞进文案 —— 一条错误能顶掉半个上下文窗口，红。"""
    _, message = parse_error_body(500, "x" * 5000)
    assert len(message) < 300
    assert message.endswith("…")


# ── P-57：结构化三键的白名单解析 ─────────────────────────────────────


def test_错误体解析_结构化三键_白名单() -> None:
    """只认声明过的类型：bool/int/str；其余值一律当"没给"。"""
    details = parse_error_details(
        503,
        json.dumps(
            {
                "code": "SPEECH_UNAVAILABLE",
                "message": "busy",
                "retryable": True,
                "upstream_status": 429,
                "upstream_code": 1002,
                "extra": "not forwarded",
            }
        ),
    )
    assert details.code == "SPEECH_UNAVAILABLE"
    assert details.message == "busy"
    assert details.retryable is True
    assert details.upstream_status == 429
    # 统一字符串：MCP 侧也按字符串透传。
    assert details.upstream_code == "1002"


@pytest.mark.parametrize("value", [1, 0, "true", None, [], {}])
def test_错误体解析_retryable只认bool(value: Any) -> None:
    details = parse_error_details(500, json.dumps({"retryable": value}))
    assert details.retryable is None


@pytest.mark.parametrize("value", [True, False, "500", 5.0, None, []])
def test_错误体解析_upstream_status只认int非bool(value: Any) -> None:
    details = parse_error_details(500, json.dumps({"upstream_status": value}))
    assert details.upstream_status is None


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2061, "2061"),
        ("2061", "2061"),
        ("", None),
        (True, None),
        (2.5, None),
        (None, None),
        ([], None),
    ],
)
def test_错误体解析_upstream_code转字符串(value: Any, expected: str | None) -> None:
    details = parse_error_details(502, json.dumps({"upstream_code": value}))
    assert details.upstream_code == expected


def test_错误体解析_旧函数签名与返回值不变() -> None:
    """`parse_error_body` 的 `(code, message)` 两元组一个字不破。"""
    parsed = parse_error_body(
        503,
        '{"code":"SPEECH_UNAVAILABLE","message":"busy","retryable":true}',
    )
    assert parsed == ("SPEECH_UNAVAILABLE", "busy")


def test_路由错误的文案带码带状态() -> None:
    """改坏它：`describe()` 漏掉 code —— 决策 7 的「带 code」那条验收就没了，红。"""
    described = CanvasRouteError(
        status_code=404, code="NOT_FOUND", message="Canvas node not found: n1"
    ).describe()
    assert described == "Canvas node not found: n1 (code: NOT_FOUND, status: 404)"


def test_路由错误的文案_没码时保留状态码() -> None:
    """改坏它：没码就整段省掉 —— 连"对面回了几"都读不到，红。"""
    described = CanvasRouteError(status_code=500, code=None, message="boom").describe()
    assert described == "boom (status: 500)"


# ── 报文形状 ────────────────────────────────────────────────────


async def test_列表只发送到场的参数(make_client: Callable[..., CanvasHttpClient]) -> None:
    """改坏它：`None` 也序列化成 `?limit=` —— 路由对"给了但空"是 400，一次好调用会红成 400。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"count": 0, "nodes": []})

    client = make_client(handler)
    await client.list_nodes(node_type="text", limit=None, offset=0)
    assert seen["url"] == "http://127.0.0.1:8001/api/canvas/nodes?type=text&offset=0"


async def test_节点详情把id表原样放进body(make_client: Callable[..., CanvasHttpClient]) -> None:
    """改坏它：body 的键写成 `node_ids` —— 路由的 DTO 闸回 400，红。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"nodes": []})

    client = make_client(handler)
    await client.get_node_details(["a", "b"])
    assert seen["path"] == "/api/canvas/nodes/detail"
    assert seen["body"] == {"nodeIds": ["a", "b"]}


async def test_图层拆分把指令与档位发到真实路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：路径或 snake_case 字段名写错，工具层再正确也只会收到路由 400/404。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            201,
            json={"ok": True, "asset_ids": ["a1"], "node_ids": ["n1"], "group_id": "g1"},
        )

    client = make_client(handler)
    body = {
        "image_path": "media/photo.png",
        "prompt": "拆出人物与背景",
        "largest_size": 1024,
        "layers": 2,
        "source_node_id": "source-1",
    }
    result = await client.layer_decompose(body)

    assert seen == {"method": "POST", "path": "/api/edit/layer-decompose", "body": body}
    assert result["group_id"] == "g1"


async def test_扩图经项目文件口取图再发data_uri(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：直接读绝对路径或漏掉 GET→POST 任一跳，agent 就无法只用项目素材扩图。"""
    source_bytes = b"\x89PNG\r\n\x1a\n-test-image"
    seen: dict[str, Any] = {"calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["calls"].append((request.method, request.url.path))
        if request.url.path == "/files/media/photo.png":
            return httpx.Response(
                200, content=source_bytes, headers={"Content-Type": "image/png"}
            )
        if request.url.path == "/api/edit/outpaint":
            seen["body"] = json.loads(request.content)
            return httpx.Response(201, json={"ok": True, "path": "media/wide.png"})
        return httpx.Response(404)

    client = make_client(handler)
    result = await client.outpaint(
        {
            "image_path": "media/photo.png",
            "resolution": "2K",
            "aspect_ratio": 1.5,
            "offset_left": 128,
            "offset_right": 128,
        }
    )

    expected_data_uri = "data:image/png;base64," + base64.b64encode(source_bytes).decode("ascii")
    assert seen["calls"] == [
        ("GET", "/files/media/photo.png"),
        ("POST", "/api/edit/outpaint"),
    ]
    assert seen["body"] == {
        "resolution": "2K",
        "aspect_ratio": 1.5,
        "offset_left": 128,
        "offset_right": 128,
        "image_data_uri": expected_data_uri,
    }
    assert result["path"] == "media/wide.png"


async def test_扩图读到非图片时拒绝且不发编辑请求(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：把文本字节包装成图片 data URI，真正错误会被推迟到模型侧且难以定位。"""
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(200, content=b"not an image", headers={"Content-Type": "text/plain"})

    client = make_client(handler)
    with pytest.raises(CanvasResponseShapeError, match="expected an image"):
        await client.outpaint(
            {"image_path": "media/note.txt", "resolution": "2K", "aspect_ratio": 1.0}
        )

    assert calls == ["/files/media/note.txt"]


async def test_擦除复用项目图片转换并保留区域参数(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：擦除走了另一条转换实现，路径安全或 bbox 字段就会在两个动作间漂移。"""
    source_bytes = b"\x89PNG\r\n\x1a\n-erase-image"
    seen: dict[str, Any] = {"calls": []}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["calls"].append((request.method, request.url.path))
        if request.url.path == "/files/media/photo.png":
            return httpx.Response(
                200, content=source_bytes, headers={"Content-Type": "image/png"}
            )
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"ok": True, "path": "media/clean.png"})

    client = make_client(handler)
    result = await client.erase(
        {
            "image_path": "media/photo.png",
            "resolution": "2K",
            "bboxes": [{"x1": 10, "y1": 20, "x2": 100, "y2": 120}],
            "prompt": "擦掉路人",
        }
    )

    assert seen["calls"] == [
        ("GET", "/files/media/photo.png"),
        ("POST", "/api/edit/erase"),
    ]
    assert seen["body"] == {
        "resolution": "2K",
        "bboxes": [{"x1": 10, "y1": 20, "x2": 100, "y2": 120}],
        "prompt": "擦掉路人",
        "image_data_uri": "data:image/png;base64,"
        + base64.b64encode(source_bytes).decode("ascii"),
    }
    assert result["path"] == "media/clean.png"


async def test_视频超分把档位与输出名发到FlashVSR路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：误打需要云端任务号的 H3 路由，普通项目视频就无法超分。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"ok": True, "path": "media/upscaled.mp4"})

    client = make_client(handler)
    body = {
        "video_path": "media/clip.mp4",
        "resolution": "1080p",
        "filename": "upscaled",
        "source_node_id": "source-1",
    }
    result = await client.super_resolution(body)

    assert seen == {"method": "POST", "path": "/api/edit/super-resolution", "body": body}
    assert result["path"] == "media/upscaled.mp4"


async def test_人声频带分离打到语音路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：误打音色克隆路由，输入音频不会经过既有的频带分离与血缘入册。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"ok": True, "path": "audio/voice-band.mp3"})

    client = make_client(handler)
    body = {
        "audio_path": "media/voice.mp3",
        "filename": "voice-band",
        "language": "zh",
        "source_node_id": "source-1",
    }
    result = await client.voice_isolation(body)

    assert seen == {"method": "POST", "path": "/api/speech/voice_isolation", "body": body}
    assert result["path"] == "audio/voice-band.mp3"


async def test_移物把单图与位置描述发到产品路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：回退成上游两图或打错路由，当前产品的单图移物契约就被破坏。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"ok": True, "path": "media/moved.png"})

    client = make_client(handler)
    body = {
        "image_paths": ["media/photo.png"],
        "prompt": "把人物移到画面左侧",
        "resolution": "2K",
        "source_node_id": "source-1",
    }
    result = await client.move_object(body)

    assert seen == {"method": "POST", "path": "/api/edit/move-object", "body": body}
    assert result["path"] == "media/moved.png"


async def test_模型目录查看使用只读路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：查看也走 POST，会把只读探测变成一次写库动作。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["action"] = request.headers.get("x-stardust-runtime-action")
        return httpx.Response(200, json={"schemaVersion": 1, "saved": [], "defaults": []})

    client = make_client(handler)
    result = await client.get_model_directories()

    assert seen == {
        "method": "GET",
        "path": "/api/runtime/models/directories",
        "action": None,
    }
    assert result["schemaVersion"] == 1


async def test_模型目录登记写带动作头与真实路径(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：漏掉动作头会被运行时 403 拒绝，路径写错则改到另一条目录记录。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["action"] = request.headers.get("x-stardust-runtime-action")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"schemaVersion": 1, "saved": [], "defaults": []})

    client = make_client(handler)
    await client.edit_model_directory("remove", "E:/models/custom")

    assert seen == {
        "method": "POST",
        "path": "/api/runtime/models/directories",
        "action": "1",
        "body": {"action": "remove", "path": "E:/models/custom"},
    }


async def test_模型包状态使用只读路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：状态查询误打 install，会在开发机直接触发模型下载。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(200, json={"phase": "idle", "packs": []})

    client = make_client(handler)
    result = await client.get_model_pack_status()

    assert seen == {"method": "GET", "path": "/api/runtime/models/status"}
    assert result["phase"] == "idle"


async def test_模型包安装带动作头与选包正文(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：漏动作头或 packs 键名写错，安装会被拒绝或变成错误的包集合。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["action"] = request.headers.get("x-stardust-runtime-action")
        seen["body"] = json.loads(request.content)
        return httpx.Response(202, json={"operationId": "op-install"})

    client = make_client(handler)
    await client.install_model_packs(["image"])

    assert seen == {
        "method": "POST",
        "path": "/api/runtime/models/install",
        "action": "1",
        "body": {"packs": ["image"]},
    }


async def test_模型包取消发送空对象与动作头(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：取消误发 packs 或打到 install，会把停止下载变成继续下载。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["action"] = request.headers.get("x-stardust-runtime-action")
        seen["body"] = json.loads(request.content)
        return httpx.Response(202, json={"operationId": "op-install"})

    client = make_client(handler)
    await client.cancel_model_pack_install()

    assert seen == {
        "method": "POST",
        "path": "/api/runtime/models/cancel",
        "action": "1",
        "body": {},
    }


async def test_ComfyUI运行时状态使用只读路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：状态查询误打 start，预检本身就会启动本地进程。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        return httpx.Response(200, json={"installed": True, "running": False})

    client = make_client(handler)
    result = await client.get_comfyui_runtime_status()

    assert seen == {"method": "GET", "path": "/api/runtime/comfyui/status"}
    assert result["installed"] is True


@pytest.mark.parametrize(
    ("action", "path"),
    [
        ("install", "/api/runtime/comfyui/install"),
        ("start", "/api/runtime/comfyui/start"),
        ("stop", "/api/runtime/comfyui/stop"),
    ],
)
async def test_ComfyUI运行时写动作带空对象与动作头(
    make_client: Callable[..., CanvasHttpClient], action: str, path: str
) -> None:
    """改坏它：三种动作路由或空对象写错，启停会被 403 或打到另一动作。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["action"] = request.headers.get("x-stardust-runtime-action")
        seen["body"] = json.loads(request.content)
        return httpx.Response(202, json={"operationId": f"op-{action}"})

    client = make_client(handler)
    await client.edit_comfyui_runtime(action)

    assert seen == {"method": "POST", "path": path, "action": "1", "body": {}}


async def test_项目资产缺省查询不带空参数(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：缺省也发 type=/sort=，路由会把正常清单当坏请求。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["query"] = request.url.query.decode()
        return httpx.Response(200, json={"files": [], "folders": []})

    client = make_client(handler)
    await client.list_project_assets()

    assert seen == {"method": "GET", "path": "/api/files", "query": ""}


async def test_项目资产过滤与排序进入查询串(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：过滤条件只留在工具层没发出去，agent 会误以为拿到的是图片子集。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = request.url.query.decode()
        return httpx.Response(200, json={"files": [], "folders": ["media"]})

    client = make_client(handler)
    await client.list_project_assets(type_filter="image", sort="name")

    assert seen == {"path": "/api/files", "query": "type=image&sort=name"}


@pytest.mark.parametrize(
    ("action", "route_path", "target"),
    [
        ("move", "/api/files/move", "archive"),
        ("duplicate", "/api/files/duplicate", None),
        ("delete", "/api/files/delete", None),
    ],
)
async def test_项目资产写动作发送真实路径与正文(
    make_client: Callable[..., CanvasHttpClient],
    action: str,
    route_path: str,
    target: str | None,
) -> None:
    """改坏它：动作路由或 paths/target 键名写错，资产会整理到错误位置或被 400。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"ok": True})

    client = make_client(handler)
    paths = ["media/photo.png"]
    await client.edit_project_assets(action, paths, target)

    expected_body: dict[str, Any] = {"paths": paths}
    if target is not None:
        expected_body["target"] = target
    assert seen == {"method": "POST", "path": route_path, "body": expected_body}


async def test_工作流删除使用DELETE与编码路径(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：直接拼 id 会把斜杠当路径分段，删除请求会打到另一条路由。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.raw_path.decode()
        return httpx.Response(200, json={"workflow_id": "a/b?", "deleted": True})

    client = make_client(handler)
    result = await client.delete_workflow("a/b?")

    assert seen == {"method": "DELETE", "path": "/api/comfyui/workflows/a%2Fb%3F"}
    assert result["deleted"] is True


async def test_工作流元数据使用PATCH与真实字段(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：元数据误打到图编辑口，displayName 不会进入元数据路由。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"workflow_id": "wf", "displayName": "新名称"})

    client = make_client(handler)
    await client.edit_workflow_metadata("wf", {"displayName": "新名称"})

    assert seen == {
        "method": "PATCH",
        "path": "/api/comfyui/workflows/wf/metadata",
        "body": {"displayName": "新名称"},
    }


async def test_工作流agent名单使用PATCH与布尔正文(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：enabled 变成字符串或漏掉 agent-access 路径，名单状态不会生效。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"workflow_id": "wf", "agent_enabled": False})

    client = make_client(handler)
    await client.edit_workflow_agent_access("wf", False)

    assert seen == {
        "method": "PATCH",
        "path": "/api/comfyui/workflows/wf/agent-access",
        "body": {"enabled": False},
    }


async def test_项目归档导出使用真实ZIP路由(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：destPath 键名或路由写错，服务端会另造文件或拒绝目的地。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"filePath": "D:/backups/project.zip", "size": 1024})

    client = make_client(handler)
    result = await client.export_project_archive("D:/backups/project.zip")

    assert seen == {
        "method": "POST",
        "path": "/api/projects/archive/export-zip",
        "body": {"destPath": "D:/backups/project.zip"},
    }
    assert result["filePath"] == "D:/backups/project.zip"


async def test_项目归档导入发送ZIP路径且不自动切换(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：误发成 switch 或上传流，导入目录与当前项目状态就会不一致。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"targetDir": "D:/projects/imported"})

    client = make_client(handler)
    result = await client.import_project_archive("D:/backups/project.zip", "D:/projects/imported")

    assert seen == {
        "method": "POST",
        "path": "/api/projects/archive/import-zip",
        "body": {"zipPath": "D:/backups/project.zip", "destDir": "D:/projects/imported"},
    }
    assert result["targetDir"] == "D:/projects/imported"


async def test_分组最近产出_没配会话就不发那个头(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：没配会话也硬塞一个空头 —— 路由会把空串当会话 id，分组退化且**看起来像成功**，红。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"groupId": None, "groupedCount": 0})

    client = make_client(handler, session_id=None)
    await client.group_recent_outputs(None)
    assert SESSION_ID_HEADER not in seen["headers"]
    assert seen["body"] == {}


async def test_分组最近产出_配了会话就带上头(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：配了也不发 —— `canvas_group_recent_outputs` 永远退到"没有作用域"那一支，红。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"groupId": "g1", "groupedCount": 2})

    client = make_client(handler, session_id="session-a")
    await client.group_recent_outputs("本轮")
    assert seen["headers"][SESSION_ID_HEADER] == "session-a"
    assert seen["body"] == {"label": "本轮"}


async def test_缺省不认系统代理(make_client: Callable[..., CanvasHttpClient]) -> None:
    """画布网关在**本机**，请求不该绕道系统代理。

    改坏它：把 `trust_env` 交回 httpx 那个 `True` 的缺省 —— 本机跑过的后果有三样：
    ① 画布流量（含正文）绕道一个第三方代理进程；② 代理不在时本机网关活着也连不上，
    而错误文案指向代理；③ "连不上"被代理编成 503，与"网关自己回了 503"分不开
    （证据见 `config.py` 模块 docstring）。
    """
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["seen"] = True
        return httpx.Response(200, json={"count": 0, "nodes": []})

    client = make_client(handler)
    assert client.trust_env is False


async def test_配上就认系统代理() -> None:
    """要经过代理的部署（基址指远端）必须能显式打开——否则本包只能直连。

    改坏它：把 `trust_env` 写死 `False` —— 那一类部署没有任何开关可用。
    """
    client = CanvasHttpClient(CanvasServerConfig(trust_env=True))
    try:
        assert client.trust_env is True
    finally:
        await client.aclose()


def test_代理开关的四种写法与环境变量(monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：`STARDUST_CANVAS_TRUST_ENV=1` 不生效 / 拼错的值静默当"不认" —— 两种都红。"""
    monkeypatch.delenv(CANVAS_TRUST_ENV_ENV, raising=False)
    assert CanvasServerConfig.from_env().trust_env is False
    for text, expected in (("1", True), ("TRUE", True), ("0", False), ("off", False)):
        monkeypatch.setenv(CANVAS_TRUST_ENV_ENV, text)
        assert CanvasServerConfig.from_env().trust_env is expected, text
    monkeypatch.setenv(CANVAS_TRUST_ENV_ENV, "maybe")
    with pytest.raises(ValueError):
        CanvasServerConfig.from_env()


async def test_单个路径常量示例与真路由一致(
    make_client: Callable[..., CanvasHttpClient], tmp_path: Path
) -> None:
    """**示例**：拿 `group_recent_outputs` 这一条走一遍"请求路径 ∈ 注册路径"的写法。

    ★ **它不是整张表的对账**（历史名字叫 `test_路径常量与真路由一致` 是名不副实，
    补测时改名）：只实际请求了 `group_recent_outputs` **一条**，其余
    `*_PATH` 一个没碰 —— `EMBED_AUDIO_PATH` 改成 `/api/edit/embed-audio-x` 时
    本条**照样绿**（当场复现过）。
    **整张表（79 个常量）的真路由对账在
    `tests/mcp_server/test_client_paths_vs_routes.py`** —— 新加路由常量时
    由那只哨兵自动覆盖，不要以为本条守住了。

    改坏它：路径抄错一个字母 —— 这一条示例命中 404。
    """
    from server.app import create_app

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(201, json={"groupId": None, "groupedCount": 0, "nodes": []})

    client = make_client(handler)
    await client.group_recent_outputs(None)

    app = create_app(tmp_path / "canvas.json")
    registered = {getattr(route, "path", None) for route in _flatten(app.routes)}
    for path in seen + [GROUP_RECENT_OUTPUTS_PATH]:
        assert path in registered, f"{path} 不在真路由表里"


# ── 失败翻译 ────────────────────────────────────────────────────


async def test_四xx翻成带码的路由错误(make_client: Callable[..., CanvasHttpClient]) -> None:
    """改坏它：非 2xx 不抛、当成功返回 —— 工具会拿着错误体当数据用，红。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": "INVALID_REQUEST", "message": "bad shape"})

    client = make_client(handler)
    with pytest.raises(CanvasRouteError) as caught:
        await client.ungroup_node("g1")
    assert caught.value.status_code == 400
    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.message == "bad shape"
    assert caught.value.describe() == "bad shape (code: INVALID_REQUEST, status: 400)"


async def test_连不上翻成不可达错误(make_client: Callable[..., CanvasHttpClient]) -> None:
    """改坏它：把连接失败混进"路由拒绝" —— agent 会去改参数而不是去看服务器起没起，红。"""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client = make_client(handler)
    with pytest.raises(CanvasServerUnreachableError) as caught:
        await client.list_nodes()
    assert caught.value.base_url == DEFAULT_CANVAS_BASE_URL
    assert "could not be reached" in caught.value.describe()


async def test_路由错误带结构化三键(make_client: Callable[..., CanvasHttpClient]) -> None:
    """三键跟着 `CanvasRouteError` 走到工具层；旧三样（status/code/message）不变。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503,
            json={
                "code": "SPEECH_UNAVAILABLE",
                "message": "busy",
                "retryable": True,
                "upstream_status": 429,
                "upstream_code": 1002,
            },
        )

    client = make_client(handler)
    with pytest.raises(CanvasRouteError) as caught:
        await client.generate_speech({"backend": "local"})
    error = caught.value
    assert error.status_code == 503
    assert error.code == "SPEECH_UNAVAILABLE"
    assert error.message == "busy"
    assert error.retryable is True
    assert error.upstream_status == 429
    assert error.upstream_code == "1002"
    assert error.describe() == "busy (code: SPEECH_UNAVAILABLE, status: 503)"


async def test_二xx但不是JSON翻成形状错误(make_client: Callable[..., CanvasHttpClient]) -> None:
    """改坏它：静默当空对象 —— 工具拿空数据继续跑，错误在很远的地方才爆，红。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    client = make_client(handler)
    with pytest.raises(CanvasResponseShapeError):
        await client.list_nodes()


async def test_导入URL失败时把errors里的原因带出来(
    make_client: Callable[..., CanvasHttpClient],
) -> None:
    """改坏它：`imported[]` 空就回一句"没路径" —— 真正的失败原因（HTTP 404 等）被吞掉，红。"""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={"ok": True, "imported": [], "errors": [{"url": "http://x/a.png", "error": "HTTP 404 Not Found"}]},
        )

    client = make_client(handler)
    with pytest.raises(CanvasResponseShapeError) as caught:
        await client.import_url("http://x/a.png")
    assert "HTTP 404 Not Found" in caught.value.describe()


def _flatten(routes: Any) -> list[Any]:
    """摊平路由表（钻进 `include_router` 的包装对象——形状见 `router_wiring_support`）。"""
    found: list[Any] = []
    for route in routes:
        if isinstance(getattr(route, "path", None), str):
            found.append(route)
            continue
        included = getattr(route, "original_router", None)
        if included is not None:
            found.extend(_flatten(included.routes))
    return found

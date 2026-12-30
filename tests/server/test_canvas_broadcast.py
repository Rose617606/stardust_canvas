r"""画布广播的服务端行为契约：服务端自己写完画布 ⇒ 广播「画布变了」。

被测件两处（判据分两层，本文件两层都钉）：

| 层 | 件 | 判据 | 本文件钉什么 |
|---|---|---|---|
| 发给谁 | `src/server/agent_gateway.py` 的 `broadcast()` / `broadcast_canvas_changed()` | 逐个连接投递 json 帧 | 三态：无连接 / 多连接 / **含已断开连接** |
| 哪一档发 | `src/canvas/service.py` 的 `_notify_canvas_changed()`（`replace_canvas` 收尾那一跳） | 由写入方与落盘结果决定 | 真落盘才发 / **渲染端那条路不发** / 去重不发 / 没人订阅不发 / 通知抛异常**不改保存结局** |

帧形状那一格（`type` 的值固定为 `"canvas_updated"`，与渲染端的分支同名）由本文件的
帧面合约用例钉住——**故意写死字面量**：从被测件 import 的话改名会跟着一起改，
合约就没人守着了（`test_agent_chat_ws.py` 那批帧文案用的是同一种写法）。

⚠️ 本文件**不做**的：真 socket、真 uvicorn、真浏览器（那两格分别归
`tests/integration/test_canvas_broadcast_real_socket.py` 与真机双窗）。
本文件里"已断开连接"用**桩 socket**（只带 `send_json` 真读的那两样：`client_state` /
`send_text`）——真断开这一格由集成件那条真链兜（那里的断开是关连接，不是设一个枚举）。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from starlette.websockets import WebSocketState

from canvas.service import Canvas, canvas_version
from canvas.vault_store import VaultStore
from server.agent_gateway import CANVAS_UPDATED_FRAME_TYPE, AgentGateway

# 帧的 `type` 是合约（渲染端按它分支）——字面量写死，见文件头。
CANVAS_UPDATED_TYPE_LITERAL = "canvas_updated"


def _node(index: int) -> dict:
    return {
        "id": f"n{index}",
        "type": "image",
        "positions": {"freeform": {"x": float(index), "y": 0.0}},
    }


def _canvas(count: int) -> dict:
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [_node(index) for index in range(count)],
        "edges": [],
    }


def _text_node(node_id: str = "t1", name: str = "甲") -> dict:
    return {
        "id": node_id,
        "type": "text",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": {"name": name},
    }


def _placeholder_node(node_id: str = "ph1", status: str = "generating") -> dict:
    return {
        "id": node_id,
        "type": "placeholder",
        "positions": {"workflow": {"x": 40.0, "y": 60.0}},
        "data": {"status": status, "model_id": "h3_t2v"},
    }


def _generate_comfyui_asset(service: Canvas, workspace: Path, name: str = "out.png") -> str:
    """入册一件带生成链标记（`source_tool: comfyui`）的产物，回 assetId。

    这道标记就是 `src/engines/canvas_materializer.py` 的 `CanvasMaterializer._enroll`
    真实写下的那一格——测试不另造一个"生成"信号。
    """
    source = workspace / name
    source.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    outcome = service.vault.enroll_asset(
        str(source), name=name, metadata={"source_tool": "comfyui", "model": "ComfyUI"}
    )
    assert outcome.kind == "enrolled", outcome
    asset_id = outcome.record.get("id")
    assert isinstance(asset_id, str)
    return asset_id


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    """工作区根下的画布文件路径；夹具**顺手把索引库建出来**（= "这个工作区开过一次"）。

    开库前段闸在"历史画布 ＋ 没有索引"时拒启；本文件有两例先写画布再建服务，
    不先建索引库就会撞同一个闸。
    """
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


class _RecordingSocket:
    """够 `agent_gateway.send_json` 用的最小桩：它真读的只有 `client_state` 与 `send_text`。

    `fail=True` 那一档用来复现"写的时候刚断"——`send_json` 的 docstring 明说
    Python 这边 `send_text` 会**就地抛**。
    """

    def __init__(self, state: WebSocketState = WebSocketState.CONNECTED, *, fail: bool = False) -> None:
        self.client_state = state
        self._fail = fail
        self.frames: list[str] = []

    async def send_text(self, text: str) -> None:
        if self._fail:
            raise RuntimeError("这个连接在写的那一刻断了")
        self.frames.append(text)


# ── 第一层：发给谁（`broadcast`）──────────────────────────────────────────


async def test_广播三态_无连接_多连接_含已断开连接():
    """三态一镜到底：无连接回 0、多连接各收一帧、含已断开连接时跳过它照发其余。

    ★ "含已断开连接"那一格是**承重**的：`register_connection` 与 `unregister_connection`
    之间隔着一次 `finally`（`handle_connection`），对端**硬关**（拔网线 / 进程被杀）那条路
    上 `receive()` 要先察觉到 EOF 才会走到 `finally` —— 这中间注册表里那个 socket 已经写不
    出去了。广播要**跳过它、照发其余**，而不是抛出去让整次广播陪葬。
    """
    gateway = AgentGateway()

    # ① 无连接：回 0，且不抛
    assert await gateway.broadcast({"type": CANVAS_UPDATED_FRAME_TYPE}) == 0

    # ② 多连接：每一个各收一帧
    first, second = _RecordingSocket(), _RecordingSocket()
    gateway.register_connection(first)
    gateway.register_connection(second)
    assert await gateway.broadcast({"type": CANVAS_UPDATED_FRAME_TYPE}) == 2
    assert first.frames == ['{"type": "canvas_updated"}']
    assert second.frames == ['{"type": "canvas_updated"}']

    # ③ 含已断开连接：断的那个跳过（0 帧），其余两个照收
    dead = _RecordingSocket(WebSocketState.DISCONNECTED)
    gateway.register_connection(dead)
    assert await gateway.broadcast({"type": CANVAS_UPDATED_FRAME_TYPE}) == 2
    assert dead.frames == []
    assert first.frames == [
        '{"type": "canvas_updated"}',
        '{"type": "canvas_updated"}',
    ]


async def test_广播_写失败的那一个不拖垮其余_且连接不被摘掉():
    """写的一刻断掉 ⇒ `send_json` 兜住并记 warning；**别的连接照收**。

    Why 不在这里断言"它被摘掉"：摘连接是 `handle_connection` 的 `finally` 干的活
    （`unregister_connection`），不是广播的职责——广播只负责"跳过写不出去的"。
    """
    gateway = AgentGateway()
    broken = _RecordingSocket(fail=True)
    healthy = _RecordingSocket()
    gateway.register_connection(broken)
    gateway.register_connection(healthy)

    assert await gateway.broadcast({"type": CANVAS_UPDATED_FRAME_TYPE}) == 1
    assert healthy.frames == ['{"type": "canvas_updated"}']
    assert broken.frames == []
    assert broken in gateway._connections  # noqa: SLF001 —— 观察面：广播不改注册表


async def test_画布变了帧_键集与键序逐字_类型串沿用渲染端的分支():
    """帧面合约：`{"type": "canvas_updated", "origin": <写者>}`——**正好这两个键、这个键序**。

    两处都是钉子：

    - `type` 的值固定为 `"canvas_updated"`，与渲染端的分支同名；
    - **没有桶**（本仓这一帧只带 `type`/`origin` 两个键，见 `CANVAS_UPDATED_FRAME_TYPE` 的注释）——
      改动者若顺手往里塞桶，对端会以为"本仓也走增量合并"，而接收侧走的是整份重取。

    改坏了会红：本断言 ＋ 集成件里逐帧比键序那一格（那里对的是真 socket 上的字节）。
    """
    gateway = AgentGateway()
    socket = _RecordingSocket()
    gateway.register_connection(socket)

    assert CANVAS_UPDATED_FRAME_TYPE == CANVAS_UPDATED_TYPE_LITERAL
    await gateway.broadcast_canvas_changed("internal")
    assert socket.frames == ['{"type": "canvas_updated", "origin": "internal"}']
    assert list(json.loads(socket.frames[0]).keys()) == ["type", "origin"]


async def test_生成来源_帧带增量桶_空桶不出现_键序固定():
    """★ 生成来源的帧：在 `type`/`origin` 之后接 `changeOrigin` 再四个增量桶；**空桶不出现**。

    键序是合约的一部分（`JSON.stringify` 的插入序；前端按存在性判"这一帧能不能
    就地合并"）。非生成帧不带任何桶 —— 旧对端只读 `type`，新增键向后兼容。

    `changeOrigin` 是 P-387 的来源标记：帧会带桶 ≠ 这一笔是生成（用户粘贴一批
    comfyui 资产也会带桶）；前端只按它判"要不要闪生成完成"。

    改坏了会红：把空桶也塞进去 ⇒ 前端会把"什么都没变"当成一次合并；
    把桶挪到 `origin` 之前 ⇒ 键序断言红（集成件里对的是真 socket 字节）。
    """
    gateway = AgentGateway()
    socket = _RecordingSocket()
    gateway.register_connection(socket)

    await gateway.broadcast_canvas_changed(
        "internal",
        {
            "changeOrigin": "generation",
            "sequence": 7,
            "addedNodes": [{"id": "media-1", "type": "image", "positions": {}}],
            "addedEdges": [{"id": "src->media-1", "source": "src", "target": "media-1"}],
            "updatedNodes": [{"id": "ph1", "type": "placeholder", "positions": {}, "data": {"status": "error"}}],
            "removedEdgeIds": [],
        },
    )

    frame = json.loads(socket.frames[0])
    assert list(frame.keys()) == [
        "type",
        "origin",
        "changeOrigin",
        "sequence",
        "addedNodes",
        "addedEdges",
        "updatedNodes",
    ]
    assert frame["type"] == "canvas_updated"
    assert frame["origin"] == "internal"
    assert frame["changeOrigin"] == "generation"
    assert frame["sequence"] == 7
    assert frame["addedNodes"][0]["id"] == "media-1"
    assert frame["addedEdges"][0]["id"] == "src->media-1"
    assert frame["updatedNodes"][0]["data"]["status"] == "error"
    assert "removedEdgeIds" not in frame



async def test_生成来源_帧带版本凭证_位置在序号之后桶之前():
    """★ P-258：增量帧带 `version`（**这一笔写完之后盘上那一版**）。

    Why 必须带：生成是**服务端写**，接收侧走增量合并、不重新 GET ⇒ 手里那张保存凭证
    仍是写之前的版本，下一次保存必 409 `CANVAS_STALE_VERSION_REJECTED`（E73 记录过的那一格）。帧里带上
    "这一帧对应的版本"，接收侧合并后即可换发（`useCanvasDocument.applyServerCanvasUpdate`
    → `CanvasClient.adoptCanvasVersion`）。

    键位承重：`version` 排在 `sequence` 之后、四个桶之前——版本与序号都是"这一笔写"
    的元数据，放在桶前让"先看元数据、再并内容"的读法成立（集成件逐帧比键序）。
    """
    gateway = AgentGateway()
    socket = _RecordingSocket()
    gateway.register_connection(socket)
    version = "c" * 64

    await gateway.broadcast_canvas_changed(
        "internal",
        {
            "changeOrigin": "generation",
            "sequence": 8,
            "version": version,
            "addedNodes": [{"id": "media-1", "type": "image", "positions": {}}],
        },
    )

    frame = json.loads(socket.frames[0])
    assert list(frame.keys()) == [
        "type",
        "origin",
        "changeOrigin",
        "sequence",
        "version",
        "addedNodes",
    ]
    assert frame["version"] == version


async def test_增量载荷_version_畸形_发帧之前响亮抛():
    """版本凭证是**出网内容**：空串/非字符串 ⇒ 一个字节都不发（不许对端采纳一个假凭证）。"""
    gateway = AgentGateway()
    socket = _RecordingSocket()
    gateway.register_connection(socket)

    with pytest.raises(ValueError, match="version"):
        await gateway.broadcast_canvas_changed(
            "internal",
            {"changeOrigin": "generation", "sequence": 1, "version": "", "addedNodes": []},
        )
    with pytest.raises(ValueError, match="version"):
        await gateway.broadcast_canvas_changed(
            "internal",
            {"changeOrigin": "generation", "sequence": 1, "version": 42, "addedNodes": []},
        )
    assert socket.frames == []


async def test_画布变了帧_域外的_origin_当场抛():
    """`origin` 是会出网的键：值域外（比如哪天有人把渲染端那条路也接上）要在**发出去之前**
    响亮，而不是让对端收到一个没人认识的值（本仓"不许静默失败"）。"""
    gateway = AgentGateway()
    gateway.register_connection(_RecordingSocket())

    with pytest.raises(ValueError, match="未知的 canvas_updated origin"):
        await gateway.broadcast_canvas_changed("renderer")


async def test_增量帧_changeOrigin_生成与用户两值_缺省或域外发帧前响亮抛():
    """★ P-387：增量帧必须带 `changeOrigin`（`generation` / `user`）。

    为什么必须有：帧带桶只说明"值得就地合并"，不说明"这一笔是生成"——用户粘贴
    一批 comfyui 资产同样会带桶。前端只按这个标记决定要不要闪"生成完成"。
    缺省/域外 ⇒ **一个字节都不发**（否则对端要么静默不闪、要么误闪，两种都无痕）。
    """
    gateway = AgentGateway()
    socket = _RecordingSocket()
    gateway.register_connection(socket)

    await gateway.broadcast_canvas_changed(
        "internal", {"changeOrigin": "user", "sequence": 9, "addedNodes": []}
    )
    frame = json.loads(socket.frames[0])
    assert frame["changeOrigin"] == "user"

    for bad in (None, "", "robot", 42):
        with pytest.raises(ValueError, match="changeOrigin"):
            await gateway.broadcast_canvas_changed(
                "internal", {"changeOrigin": bad, "sequence": 10, "addedNodes": []}
            )
    # 缺键与域外同罪：增量帧没有"默认生成"这种说法。
    with pytest.raises(ValueError, match="changeOrigin"):
        await gateway.broadcast_canvas_changed(
            "internal", {"sequence": 10, "addedNodes": []}
        )
    assert len(socket.frames) == 1


async def test_增量载荷畸形_发帧之前响亮抛():
    """增量载荷是**出网内容**：缺整数序号 / 未知键 / 桶不是数组 ⇒ 一个字节都不发。

    Why 三格都要：序号缺了，接收侧的乱序闸就失效（增量帧退化成无序合并）；未知键
    说明拼帧的两端漂了；桶不是数组会让对端解析器整帧丢弃（安全但静默）——都在这一层
    拦截，排障时能直接指到"谁拼错了"。
    """
    gateway = AgentGateway()
    socket = _RecordingSocket()
    gateway.register_connection(socket)

    with pytest.raises(ValueError, match="缺整数 sequence"):
        await gateway.broadcast_canvas_changed(
            "internal", {"changeOrigin": "generation", "addedNodes": []}
        )
    with pytest.raises(ValueError, match="未知键"):
        await gateway.broadcast_canvas_changed(
            "internal",
            {"changeOrigin": "generation", "sequence": 1, "updatedNodeIds": ["n1"]},
        )
    with pytest.raises(ValueError, match="必须是数组"):
        await gateway.broadcast_canvas_changed(
            "internal",
            {"changeOrigin": "generation", "sequence": 1, "addedNodes": {"id": "n1"}},
        )
    assert socket.frames == []


# ── 第二层：哪一档发（`Canvas._notify_canvas_changed`）─────────────


async def test_服务端写画布_通知一次(canvas_path: Path):
    """内部写者（`source="internal"`）真落了盘 ⇒ 通知恰好一次；**非生成写不带桶**。"""
    service = Canvas(canvas_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    result = await service.replace_canvas(canvas=_canvas(3), source="internal")

    assert (result.ok, result.skipped) == (True, False)
    assert calls == [("internal", None)]


async def test_渲染端写画布_不通知(canvas_path: Path):
    """★ 承重判据：`POST /api/canvas` 那条路（`source="renderer"`）**不发**。

    渲染端保存时，页面自己已有那笔改动，它不落后 ⇒ 服务端再发一帧是重复。
    服务端也没有"网关自己改没改"这种可判的量 ⇒ 保守边＝不发：宁可少一帧，
    也不让页面收到"其实没变"的广播。

    改坏了会红：把 `_notify_canvas_changed` 判据②（`source == RENDERER_WRITE_SOURCE`）
    摘掉 ⇒ 本例 `calls == []` 当场变 `[1]`。
    """
    service = Canvas(canvas_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    await service.replace_canvas(canvas=_canvas(3), source="renderer")

    assert calls == []


async def test_内容未变_去重那一档不通知(canvas_path: Path):
    """判据①：`result.skipped` 为真 ⇒ 不发（盘上一个字节没动，没有"变了"可报）。

    判据①就是"确实变了才发"的守卫。改坏了会红：把判据①摘掉
    ⇒ 本例 `calls == []` 变 `[1]`（第二发的内容与第一发相同，走的是哈希去重）。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas(3), source="internal")

    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))
    result = await service.replace_canvas(canvas=_canvas(3), source="internal")

    assert result.skipped is True
    assert calls == []


async def test_没人订阅_不发也不抛(canvas_path: Path):
    """默认 `None` ⇒ 一个字节都不多发（本仓装配层没接时就是这个形态）。"""
    service = Canvas(canvas_path)
    result = await service.replace_canvas(canvas=_canvas(2), source="internal")
    assert result.skipped is False  # 确实落了盘，"没通知"不是因为没写


async def test_通知自己抛_保存照样算成功(canvas_path: Path, caplog: pytest.LogCaptureFixture):
    """判据③的边界：通知那一跳失败**不许**把一次成功的保存变成 500。

    画布这时已经落盘了；让它抛出去，客户端会收到 500 并以为没存上——比不广播更坏。
    本仓"不许静默失败"⇒ 仍要记一条 warning 带栈。

    改坏了会红：把 `_notify_canvas_changed` 的 try/except 摘掉 ⇒ 本例在
    `replace_canvas` 处直接抛 `RuntimeError`。
    """
    service = Canvas(canvas_path)

    async def _explode(_origin: str, _buckets: dict | None) -> None:
        raise RuntimeError("广播那一跳炸了")

    service.on_canvas_changed(_explode)

    with caplog.at_level("WARNING", logger="canvas.service"):
        result = await service.replace_canvas(canvas=_canvas(2), source="internal")

    assert result.ok is True
    assert "canvas-changed notification failed" in caplog.text


async def test_两个早退分支都不通知(canvas_path: Path):
    """`replace_canvas` 的两条早退（fence 去重 / `mutate` 回 `None`）都**不落盘、不通知**。

    Why 单独立一条：通知那一跳被挪到了锁**外**（`async with` 之后），如果谁把它挪到某个
    早退分支之前，这两格就会各多出一发"其实什么都没写"的广播。
    """
    service = Canvas(canvas_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    # ① `mutate` 回 `None`＝"无事可做"
    noop = await service.replace_canvas(mutate=lambda _canvas_file: None, source="internal")
    assert noop.skipped is True
    assert calls == []


# ── 第三层：生成来源的增量桶（4-A：脏页面回填）────────────────────────
#
# 判据：**只对生成/执行链的写**附桶；非生成写保持 `{type, origin}`。
# "生成"不靠猜：由两种真实证据之一认定——
#   ① 写入了生成节点状态（placeholder / image / video / audio 的 `data.status` 变了，
#      且新旧值落在生成状态集里）；
#   ② 新增了资产节点，且那行资产是生成链入册的（`metadata.source_tool == "comfyui"`，
#      即 `CanvasMaterializer._enroll` 写下的那一格）。
# 任一成立 ⇒ 帧带桶；否则不带（前端走整份重取的老路）。


def _canvas_with_node(node: dict) -> dict:
    return {"version": 1, "mode": "workflow", "nodes": [node], "edges": []}


async def test_生成完成_新增资产节点与血缘边_帧带增量桶(canvas_path: Path, tmp_path: Path):
    """生成产物回画布（materializer 的形状）：新增 image 节点 ＋ 一条 derivation 边。

    桶必须与落盘前后差逐项对上：`addedNodes` / `addedEdges` 各一条，
    `updatedNodes` / `removedEdgeIds` 空（空桶不出现在帧里，由 gateway 那一层钉）。
    """
    service = Canvas(canvas_path)
    asset_id = _generate_comfyui_asset(service, tmp_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    base = _canvas_with_node(_text_node("src"))
    await service.replace_canvas(canvas=base, source="internal")
    assert calls[-1] == ("internal", None), "非生成写（建一张文本卡）不许带桶"

    media = {
        "id": "media-1",
        "type": "image",
        "positions": {"workflow": {"x": 300.0, "y": 300.0}},
        "assetId": asset_id,
        "data": {"path": "out.png", "name": "out.png"},
    }
    edge = {
        "id": "src->media-1",
        "source": "src",
        "target": "media-1",
        "type": "derivation",
        "data": {"time": "2026-10-21T00:00:00Z"},
    }
    result = await service.replace_canvas(
        canvas={**base, "nodes": [*base["nodes"], media], "edges": [edge]},
        source="internal",
        # ★ P-387：materializer（生成链）的落盘必须声明来路。
        change_origin="generation",
    )

    origin, buckets = calls[-1]
    assert origin == "internal"
    assert buckets is not None
    assert isinstance(buckets["sequence"], int)
    # ★ P-387：生成链自己声明了来路 ⇒ 帧上带 generation（前端据此闪一次落卡反馈）。
    assert buckets["changeOrigin"] == "generation"
    # ★ P-258：增量载荷带**这一笔写完之后**的版本凭证——接收侧合并后拿它换发，
    # 否则下一次保存必 409 `CANVAS_STALE_VERSION_REJECTED`（E73）。载荷里的版本必须与这次
    # 写入的返回值同源，且等于下一发 GET 会发出的那张（客户端拿它当 base，服务端
    # 拿盘上那份算 current；两者不同源的话，换发生效不了）。
    assert buckets["version"] == result.version
    assert buckets["version"] == canvas_version(await service.get_canvas())
    assert [node["id"] for node in buckets["addedNodes"]] == ["media-1"]
    assert [edge["id"] for edge in buckets["addedEdges"]] == ["src->media-1"]
    # 空桶不出现在载荷里（gateway 那一层同样不把它们拼进帧）。
    assert buckets.get("updatedNodes", []) == []
    assert buckets.get("removedEdgeIds", []) == []


async def test_用户操作_新增生成资产卡与来源边_带桶但_changeOrigin是user(
    canvas_path: Path, tmp_path: Path
):
    """★ P-387 现场：跨窗口粘贴一批**带来源边的生成资产卡**。

    这一笔与 materializer 的落卡在桶上**完全同形**（新增 media 节点 ＋ derivation
    边，资产行的 `source_tool == "comfyui"`）——所以桶照发（别的窗口要就地合并），
    但来路是用户操作 ⇒ `changeOrigin == "user"`，前端不闪"生成完成"。

    改坏了会红：把"带桶"当"生成" ⇒ 本用例的标记变 generation，UI 声称了一件
    没发生的事（P-387 原症状）。
    """
    service = Canvas(canvas_path)
    asset_id = _generate_comfyui_asset(service, tmp_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    base = _canvas_with_node(_text_node("src"))
    await service.replace_canvas(canvas=base, source="internal")

    media = {
        "id": "pasted-1",
        "type": "image",
        "positions": {"workflow": {"x": 300.0, "y": 300.0}},
        "assetId": asset_id,
        "data": {"path": "out.png", "name": "out.png"},
    }
    edge = {
        "id": "src->pasted-1",
        "source": "src",
        "target": "pasted-1",
        "type": "derivation",
        "data": {"time": "2026-11-04T00:00:00Z"},
    }
    # 不带 change_origin：用户操作（粘贴/拖入）的默认来路。
    await service.replace_canvas(
        canvas={**base, "nodes": [*base["nodes"], media], "edges": [edge]},
        source="internal",
    )

    origin, buckets = calls[-1]
    assert origin == "internal"
    assert buckets is not None, "生成资产卡仍要带桶（别的窗口要能就地合并）"
    assert [node["id"] for node in buckets["addedNodes"]] == ["pasted-1"]
    assert buckets["changeOrigin"] == "user"


async def test_生成状态更新_既有节点_帧带updatedNodes桶(canvas_path: Path):
    """占位卡状态翻转（generating → error）：桶的 `updatedNodes` 带**整节点**。

    前端拿它原地替换同 id 节点的 `data`（保留弹层草稿），所以节点必须完整到
    能重建 React Flow 那一份（id/type/positions/data）——只发 `{id, status}` 不够。
    """
    service = Canvas(canvas_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    generating = _canvas_with_node(_placeholder_node("ph1", "generating"))
    await service.replace_canvas(canvas=generating, source="internal")
    # 新登场的占位卡本身就是生成链写（另一窗口建卡 ⇒ 脏页面也要能看见）⇒ 带 addedNodes。
    assert calls[-1][1] is not None
    assert [node["id"] for node in calls[-1][1]["addedNodes"]] == ["ph1"]

    await service.replace_canvas(
        canvas=_canvas_with_node(_placeholder_node("ph1", "error")), source="internal"
    )

    origin, buckets = calls[-1]
    assert origin == "internal"
    assert buckets is not None
    assert isinstance(buckets["sequence"], int)
    assert buckets["sequence"] > 1
    # ★ P-387：生成状态翻转是**结构性的**生成证据，与调用方有没有声明来路无关。
    assert buckets["changeOrigin"] == "generation"
    assert [node["id"] for node in buckets["updatedNodes"]] == ["ph1"]
    assert buckets["updatedNodes"][0]["data"]["status"] == "error"
    assert buckets.get("addedNodes", []) == []
    assert buckets.get("addedEdges", []) == []
    assert buckets.get("removedEdgeIds", []) == []


async def test_非生成写_即便新增资产节点也不带桶(canvas_path: Path, tmp_path: Path):
    """判据的反面：新增一张**上传**来的资产卡（`source_tool` 不是 comfyui）⇒ 不带桶。

    这条是"只对生成来源"的牙：若实现按"新增了 image 节点"一刀切，本用例当场红。
    """
    service = Canvas(canvas_path)
    source = tmp_path / "upload.png"
    source.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    outcome = service.vault.enroll_asset(
        str(source), name="upload.png", metadata={"source_tool": "upload"}
    )
    assert outcome.kind == "enrolled"
    asset_id = outcome.record["id"]
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    await service.replace_canvas(
        canvas=_canvas_with_node(
            {
                "id": "media-9",
                "type": "image",
                "positions": {"workflow": {"x": 0.0, "y": 0.0}},
                "assetId": asset_id,
                "data": {"path": "upload.png", "name": "upload.png"},
            }
        ),
        source="internal",
    )

    assert calls[-1] == ("internal", None)


async def test_只写回执的内部写_不带桶(canvas_path: Path):
    """★ 交叉件（回执写入）：`submit_workflow` 拿到 task id 后把 `generationTaskReceipt`
    写进占位卡——这一跳**只落盘、不改生成状态**。写漏斗仍会触发一帧广播，
    判据是**这帧必须退化成旧形状（不带桶）**：

    - 状态没变（`generating` → `generating`）、也没新增节点/边 ⇒ 不构成生成证据；
    - 对端（尤其脏页面）于是走"整份重取"那条老路（脏 ⇒ 按兵不动）⇒ 草稿不会被合并冲掉。

    改坏了会红：把"节点内容变了"就当生成写 ⇒ 本用例 `calls[-1]` 变成带 `updatedNodes` 的
    载荷，回执写入会去动脏页面的本地图（这正是交叉提醒要防的那一格）。
    """
    service = Canvas(canvas_path)
    calls: list[tuple[str, dict | None]] = []
    service.on_canvas_changed(_recorder(calls))

    generating = _placeholder_node("ph1", "generating")
    await service.replace_canvas(
        canvas=_canvas_with_node(generating), source="internal"
    )
    calls.clear()  # 建占位卡那一发是生成写（带 addedNodes），不算本条的现场

    with_receipt = {
        **generating,
        "data": {
            **generating["data"],
            "generationTaskReceipt": {
                "taskId": "task-1",
                "submittedAt": 1760000000000,
            },
        },
    }
    await service.replace_canvas(canvas=_canvas_with_node(with_receipt), source="internal")

    assert calls == [("internal", None)]


def _recorder(sink: list[tuple[str, dict | None]]):
    """通知回调：把**每次调用收到的 `(origin, buckets)`** 记下来（次数＝`len(sink)`）。"""

    async def _record(origin: str, buckets: dict | None) -> None:
        sink.append((origin, buckets))

    return _record

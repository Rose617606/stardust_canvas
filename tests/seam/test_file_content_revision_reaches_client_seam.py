"""P-330：**编辑器经 `PUT /api/files/content` 直写 ⇒ 另一客户端仍拿到新 revision**（真接缝）。

## 被测承诺（与 P-323/P-329 同族、不同写者）

P-323 的修法＝画布服务的写路径把 revision 登记进服务内存、读面贴回。但**最常见的
编辑路径不走那条路**：表格编辑器（`TableNode.tsx`）与文本编辑器保存都走
`PUT /api/files/content` **直写** `.htable` / `.md`，绕开画布服务 ⇒ 服务内存登记处
不更新、一帧不发 ⇒ 全屏编辑器里改的东西，**别的窗口看不到变化**，P-321 的冲突防线
照样不触发。e1 判据三条（2026-10-28 问题总表）：

1. 经 `PUT /api/files/content` 改过 `.htable` 后，另一客户端能拿到**新** revision
   （帧或 GET，口径同 P-323——本仓两半都做：帧叫醒＋读面贴回）；
2. 编辑器自己保存不误报冲突（连续两次保存都得成功）；
3. 有一条接缝证明"文件 API 改表 ⇒ 客户端拿到新 revision"（本文件）。

## 真假边界

| 层 | 真/假 | 说明 |
|---|---|---|
| HTTP 路由 | **真** | 真 `create_app` ＋ `ASGITransport`（`tests/mcp_server/harness.py` 同骨架：真路由、真 DTO 闸、真落盘，不真的只是没有端口） |
| `.htable` / `.md` 落盘 | **真** | `write_content_op` 真写 |
| `/ws` 广播出口 | **真** | `on_canvas_changed`（生产装配点＝`create_app`） |
| 客户端 | **只取"帧＋GET"两格** | 判据①明说"帧或 GET"——这里两格都断言；整份重取的客户行为已在表格/文本两张接缝网里建模，不重复 |

## 四格

1. **改表**：`PUT` 一份新 `.htable` 文档 ⇒ 200、帧（`origin=internal`、载荷 `None`）、
   另一客户端 GET 回的表格节点带**数值** `tableRevision`，且盘上字节真的是新文档。
2. **连续两次保存**：都 200（判据②），间隔跨过毫秒撞值后 revision **前进**。
3. **改文本**：同一写口写 `.md` ⇒ 文本节点同样拿到数值 `textRevision`（登记处分流
   按扩展名，别只接了表格那一半）。
4. **反格**：写一个与节点无关的 `.txt` ⇒ 零帧——帧只替"有修订号可推进"的内容文件发，
   任意文件写不许把别的窗口全都叫起来重取。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx

from canvas.models import empty_canvas
from canvas.service import Canvas
from server.app import create_app

CONTENT_URL = "/api/files/content"

TABLE_DOC_V1 = {"columns": [{"title": "甲"}], "rows": [{"cells": ["一"]}]}
TABLE_DOC_V2 = {"columns": [{"title": "甲"}, {"title": "乙"}], "rows": [{"cells": ["一", "二"]}]}

REVISION_GAP_SECONDS = 0.01


class _FrameSpy:
    """`/ws` 广播出口的记录器（真回调签名、真 `await`）。"""

    def __init__(self) -> None:
        self.frames: list[tuple[str, dict[str, Any] | None]] = []

    async def __call__(self, source: str, payload: dict[str, Any] | None) -> None:
        self.frames.append((source, payload))


def _node_data(canvas: dict[str, Any], node_id: str) -> dict[str, Any]:
    node = next(
        (item for item in canvas.get("nodes", []) if item.get("id") == node_id),
        None,
    )
    assert node is not None, f"画布上没有节点 {node_id}"
    return node.get("data") or {}


async def _app_with_seeded_canvas(tmp_path: Path) -> tuple[httpx.AsyncClient, Canvas]:
    """真 `create_app`（ASGITransport，同环直跑）＋ 一张白画布。

    首帧走 `source="renderer"`：按广播判据②这条路**不发通知**，测试从"一张白纸"开始。
    spy **不在这里挂**——建卡（`create_table_node` / `create_text_node`）自己是
    internal 写、要发一帧；各用例先建完、再挂 spy，帧数才是"被测那一跳"的净读数
    （同表格/文本两张接缝网的次序）。
    """
    app = create_app(tmp_path / "canvas.json")
    service: Canvas = app.state.canvas_service
    canvas = empty_canvas()
    canvas["mode"] = "workflow"
    await service.replace_canvas(canvas=canvas, source="renderer")
    transport = httpx.ASGITransport(app=app)
    client = httpx.AsyncClient(transport=transport, base_url="http://test")
    return client, service


async def test_文件API改表_另一客户端拿到新revision(tmp_path: Path) -> None:
    """判据①＋③：编辑器直写 `.htable` ⇒ 帧叫醒＋GET 贴回新 `tableRevision`。

    红点（今天）：路由直写文件就返回，登记处不更新、一帧不发 ⇒ 帧数 0、
    GET 回来的表格节点没有 `tableRevision`。
    """
    http_client, service = await _app_with_seeded_canvas(tmp_path)
    async with http_client:
        created = await service.create_table_node(
            columns=TABLE_DOC_V1["columns"], rows=TABLE_DOC_V1["rows"]
        )
        table_path = created["tablePath"]
        observer = _node_data(await service.get_canvas(), created["nodeId"])
        assert "tableRevision" not in observer, (
            "开局就带着 revision，本测的前提（登记处还没被这个写口碰过）不成立"
        )
        spy = _FrameSpy()
        service.on_canvas_changed(spy)

        response = await http_client.put(
            CONTENT_URL,
            json={"path": table_path, "content": json.dumps(TABLE_DOC_V2)},
        )

        assert response.status_code == 200, response.text
        # 帧叫醒那一半：载荷是 None（整份重取口径，同 P-323 的补帧）。
        assert spy.frames, f"文件 API 改表后一帧都没发：{spy.frames!r}"
        assert all(payload is None for _, payload in spy.frames), (
            f"内容文件的补帧应带 None 载荷（整份重取口径）：{spy.frames!r}"
        )
        # GET 贴回那一半：另一客户端重取回来的节点带数值 revision。
        revision = _node_data(await service.get_canvas(), created["nodeId"]).get("tableRevision")
        assert isinstance(revision, int), (
            f"文件 API 改表后另一客户端拿不到 revision：data={_node_data(await service.get_canvas(), created['nodeId'])!r}"
        )
        # 顺带钉住"路由真的写了盘"（不是钩子把写吞了只做登记）。
        on_disk = json.loads((tmp_path / table_path).read_text(encoding="utf-8"))
        assert on_disk == TABLE_DOC_V2


async def test_编辑器连续两次保存_都成功且revision前进(tmp_path: Path) -> None:
    """判据②：编辑器自己保存不误报冲突——第一枪之后第二枪照样 200，且 revision 前进。"""
    http_client, service = await _app_with_seeded_canvas(tmp_path)
    async with http_client:
        created = await service.create_table_node(
            columns=TABLE_DOC_V1["columns"], rows=TABLE_DOC_V1["rows"]
        )
        table_path = created["tablePath"]
        spy = _FrameSpy()
        service.on_canvas_changed(spy)

        first = await http_client.put(
            CONTENT_URL,
            json={"path": table_path, "content": json.dumps(TABLE_DOC_V2)},
        )
        first_revision = _node_data(await service.get_canvas(), created["nodeId"]).get("tableRevision")
        await asyncio.sleep(REVISION_GAP_SECONDS)
        second = await http_client.put(
            CONTENT_URL,
            json={
                "path": table_path,
                "content": json.dumps({**TABLE_DOC_V2, "rows": [{"cells": ["一", "二"]}, {"cells": ["三", "四"]}]}),
            },
        )
        second_revision = _node_data(await service.get_canvas(), created["nodeId"]).get("tableRevision")

        assert first.status_code == 200, first.text
        assert second.status_code == 200, f"第二枪被误报冲突：{second.text}"
        assert isinstance(first_revision, int) and isinstance(second_revision, int), (
            f"两次保存后 revision 不都是数字：first={first_revision!r} second={second_revision!r}"
        )
        assert second_revision != first_revision, (
            f"两次保存拿到同一个 revision（{first_revision!r}）——写死常量过不了这一格"
        )


async def test_文件API改文本_另一客户端拿到新revision(tmp_path: Path) -> None:
    """文本编辑器保存走同一个写口：`.md` 也要推进 `textRevision`。

    红点（今天）：登记处分流没有这一跳，文本半边与表格半边一起缺。
    """
    http_client, service = await _app_with_seeded_canvas(tmp_path)
    async with http_client:
        created = await service.create_text_node(content="第一版正文")
        spy = _FrameSpy()
        service.on_canvas_changed(spy)

        response = await http_client.put(
            CONTENT_URL,
            json={"path": created["path"], "content": "编辑器里改的正文"},
        )

        assert response.status_code == 200, response.text
        assert spy.frames, f"文件 API 改文本后一帧都没发：{spy.frames!r}"
        revision = _node_data(await service.get_canvas(), created["nodeId"]).get("textRevision")
        assert isinstance(revision, int), (
            f"文件 API 改文本后另一客户端拿不到 revision：data={_node_data(await service.get_canvas(), created['nodeId'])!r}"
        )
        on_disk = (tmp_path / created["path"]).read_text(encoding="utf-8")
        assert on_disk == "编辑器里改的正文"


async def test_文件API写无关文件_零帧不广播(tmp_path: Path) -> None:
    """反格：写一个与节点无关的 `.txt` ⇒ 零帧。

    帧只替"有修订号可推进"的内容文件（`.htable` / `.md`）发——任意文件写不许把别的
    窗口全都叫起来重取（那会把无关写放大成全页刷新）。
    """
    http_client, service = await _app_with_seeded_canvas(tmp_path)
    async with http_client:
        await service.create_table_node(columns=TABLE_DOC_V1["columns"], rows=TABLE_DOC_V1["rows"])
        spy = _FrameSpy()
        service.on_canvas_changed(spy)

        response = await http_client.put(
            CONTENT_URL,
            json={"path": "随手记.txt", "content": "与画布无关"},
        )

        assert response.status_code == 200, response.text
        assert spy.frames == [], f"无关文件写却发了广播：{spy.frames!r}"

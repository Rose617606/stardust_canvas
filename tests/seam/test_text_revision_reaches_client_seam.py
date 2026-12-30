"""P-329：**外部改文本 ⇒ 客户端拿到的节点数据里 `textRevision` 前进**（真接缝）。

## 被测承诺（谁在等这一格）

`web/src/nodes/TextNode.tsx` 的 `readTextNodeData` 从节点数据里取 `data?.textRevision`
（正文重读 effect 把它列进依赖表；文件身份取 `data?.path`）。客户端要刷新卡面，
前提是拿到的节点数据里这一格真的变了：三条文本写路径（`update_text_node_content` /
`apply_text_node_edits` / `revert_text_node_edits`）在**真写盘之后**推进 revision
并发一帧，`get_canvas` 由 `canvas.text_node.attach_text_revisions` 把瞬时
`textRevision` 贴回节点；CAS 失败不写盘 ⇒ 不推进、不发帧。少了链上任何一环，
外部改 `.md` 后画布上的文本卡都不会重读。

## 客户端取哪一档（口径同表格版 P-323）

文本编辑器的内容走 `PUT /api/files/content`，**不碰节点 `data`** ⇒ 画布是干净的
⇒ 收帧那一跳走**整份重取**档（`web/src/canvas/useCanvasDocument.ts` 的
`applyServerCanvasUpdate` 干净页分支）。判据落在"**重取回来的那份画布**"上，不是"帧里的桶"上。

## 真假边界

| 层 | 真/假 | 说明 |
|---|---|---|
| `Canvas`（锁／裁剪／哈希去重） | **真** | 临时工作区，真 `canvas.json` |
| `.md` 落盘 | **真** | `create_text_node` / `update_text_node_content` 真写 |
| `/ws` 广播出口 | **真** | `on_canvas_changed`（生产装配点＝`server/app.py` 的 `create_app`） |
| 客户端 | **照前端现行为建模** | 见 `_ClientModel`：只有「收到帧 ⇒ 重取」与「没有帧 ⇒ 不动」两条 |

## 四格（每格写清"怎么红"）

1. **反格（先证哨兵不是橡皮图章）**：只读不写 ⇒ 一帧都没有。
2. **外部改文本内容**（`update_text_node_content`，replace）⇒ 画布字节一个没变，
   但写路径补发一帧把客户端叫醒 ⇒ 客户端整份重取。这一格同时考两腿：帧必须到，
   节点上必须有数值 revision（它属 `constants.TRANSIENT_DATA_KEYS`，不进
   `canvas.json`，只在 `get_canvas` 的读面上出现）。
3. **CAS 冲突**（`expected_content_hash` 对不上）⇒ 一个字节都没写 ⇒ **零帧、
   revision 缺席**。写失败不许假装"内容变了"——这一格钉的是
   「revision 推进只在真写盘之后」的次序（P-329 的这一格）。
4. **两次外部改文本**（内容各不相同，间隔跨过毫秒撞值）⇒ 客户端第二次看到的
   revision 必须**与第一次不同**。单列这一格：只断言"有个数字"，一个**恒返回
   常量**的修法也能绿；而重读 effect 判的是**变化**，不是"有值"。

2、4 是行为格：2 要求帧与 revision 两腿都到，4 钉"写死常量过不了"；
1、3 是哨兵与次序格——只读不发帧、CAS 失败不推进，任何时点都应当绿。

## 已知边界（不在本条内）

- `textRevision` 是**毫秒**数（`canvas.table_node.now_millis`）：同一毫秒内两次外部写会得到
  **相同**值 ⇒ 第二次不会触发重读。这是时间戳分辨率决定的，用例取 10ms 间隔跨过那一格，不放宽也不判红。
- 本条只判「客户端手上有这一格且是数值」。文本卡冲突 UI（若有）不在这里重复。
- 编辑器**自己**保存走 `PUT /api/files/content` 直写 `.md`、绕开画布服务——那是
  P-330 的格（与表格同族、不同写者），本接缝只考画布服务自己的写路径
  （agent／MCP 改文本），别把两条混在一张网里。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from canvas.models import empty_canvas
from canvas.service import Canvas
from canvas.text_node import TextContentConflictError

FIRST_CONTENT = "第一版正文"
NEXT_CONTENT = "外部改的正文"
THIRD_CONTENT = "外部又改的正文"

REVISION_KEY = "textRevision"

# 两次外部写之间的间隔。`textRevision` 是**毫秒**数（`canvas.table_node.now_millis`），
# 同一毫秒两次写会撞出相同值——这是时间戳分辨率的边界，不是缺陷；这里取 10ms 跨过那一格。
SECOND_WRITE_GAP_SECONDS = 0.01

# 必然对不上的 CAS 令牌：sha256 十六进制是 64 位，这里给另一段 64 位十六进制，
# 形状合法、值必不等——409 走的是"哈希不等"那一格，不是"形状不对"。
WRONG_CONTENT_HASH = "deadbeef" * 8


async def _service_with_empty_canvas(tmp_path: Path) -> Canvas:
    """起一个真服务：空白画布先落盘。

    首帧走 `source="renderer"`：这条写路**不发通知**，测试因此从"一张白纸"开始。
    """
    canvas_path = tmp_path / "canvas.json"
    service = Canvas(canvas_path)
    canvas = empty_canvas()
    canvas["mode"] = "workflow"
    await service.replace_canvas(canvas=canvas, source="renderer")
    return service


class _FrameSpy:
    """`/ws` 广播出口的记录器（真回调签名、真 `await`）。"""

    def __init__(self) -> None:
        self.frames: list[tuple[str, dict[str, Any] | None]] = []

    async def __call__(self, source: str, payload: dict[str, Any] | None) -> None:
        self.frames.append((source, payload))


class _ClientModel:
    """客户端：**画布干净、文本编辑器里有未落盘内容**（最常见处境）。

    按 `web/src/canvas/CanvasView.tsx` 收帧那一跳的两条现行为：

    - **收到帧 ⇒ 整份重取**：干净页无论帧带不带桶都走 `realignAfterServerChange()`
      （`web/src/canvas/useCanvasDocument.ts` 干净页分支）；
    - **没有帧 ⇒ 一格不动**：前端没有轮询，页面那份画布与服务端从此分叉。

    "重取"直接调 `service.get_canvas()`——`GET /api/canvas` 走的正是这一口。
    """

    def __init__(self, initial: dict[str, Any]) -> None:
        self._canvas = initial

    def node_data(self, node_id: str) -> dict[str, Any]:
        node = next(
            (item for item in self._canvas.get("nodes", []) if item.get("id") == node_id),
            None,
        )
        assert node is not None, f"客户端手上没有节点 {node_id}"
        return node.get("data") or {}

    async def absorb(self, spy: _FrameSpy, service: Canvas) -> None:
        if not spy.frames:
            return
        self._canvas = await service.get_canvas()


async def test_反格_只读不写_一帧都没有(tmp_path: Path) -> None:
    """哨兵自证：读画布不该触发任何通知——否则后两格的"红"无从判起。"""
    service = await _service_with_empty_canvas(tmp_path)
    await service.create_text_node(content=FIRST_CONTENT)
    spy = _FrameSpy()
    service.on_canvas_changed(spy)

    await service.get_canvas()

    assert spy.frames == [], f"只读却发了广播（哨兵不可信）：{spy.frames!r}"


async def test_外部改文本内容_客户端拿到revision(tmp_path: Path) -> None:
    """外部改了正文：客户端要被叫醒（帧），且重取回来带上数值 revision。

    两腿缺一不可：写路径在真写盘后补发一帧（否则客户端不知道要去重取）；
    `textRevision` 属 `TRANSIENT_DATA_KEYS`、不进 `canvas.json`，由 `get_canvas` 调用
    `canvas.text_node.attach_text_revisions` 在读面贴回——只看帧不够，还得看重取回来的画布。
    """
    service = await _service_with_empty_canvas(tmp_path)
    created = await service.create_text_node(content=FIRST_CONTENT)
    node_id = created["nodeId"]
    spy = _FrameSpy()
    service.on_canvas_changed(spy)
    client = _ClientModel(await service.get_canvas())
    assert REVISION_KEY not in client.node_data(node_id), (
        "开局就带着 revision，本测的前提（重取拿不到它）不成立"
    )

    await service.update_text_node_content(node_id, NEXT_CONTENT)
    await client.absorb(spy, service)

    revision = client.node_data(node_id).get(REVISION_KEY)
    assert isinstance(revision, int), (
        "外部改文本后客户端手上没有 revision ——"
        f"帧数 {len(spy.frames)}（0＝连叫醒都没有）；data={client.node_data(node_id)!r}"
    )


async def test_CAS冲突_写失败_零帧且revision缺席(tmp_path: Path) -> None:
    """CAS 对不上 ⇒ 一个字节没写 ⇒ 零帧、revision 不许出现。

    这一格钉的是「revision 推进（与帧）只在**真写盘之后**」的次序——
    若把推进挪到 CAS 判定之前，写失败也会推进 revision，客户端会拿着一个
    并不存在的"新内容"去重读。
    """
    service = await _service_with_empty_canvas(tmp_path)
    created = await service.create_text_node(content=FIRST_CONTENT)
    node_id = created["nodeId"]
    spy = _FrameSpy()
    service.on_canvas_changed(spy)
    client = _ClientModel(await service.get_canvas())

    with pytest.raises(TextContentConflictError):
        await service.update_text_node_content(
            node_id, NEXT_CONTENT, expected_content_hash=WRONG_CONTENT_HASH
        )
    await client.absorb(spy, service)

    assert spy.frames == [], f"写失败却发了广播：{spy.frames!r}"
    assert REVISION_KEY not in client.node_data(node_id), (
        "写失败却推进了 revision——登记跑到了写盘前面，次序错了"
    )


async def test_两次外部改文本_客户端看到的revision必须变(tmp_path: Path) -> None:
    """客户端判的是"这一格**变了**"——**写死一个常量过不了这一格**。

    为什么单列：只断言"有个数字"时，一个恒返回 `1` 的修法也能绿；而 `web/src/nodes/TextNode.tsx`
    的重读 effect 靠的是**值变化**，不是"有值"。两次写各改一层内容，中间隔
    `SECOND_WRITE_GAP_SECONDS` 跨过毫秒撞值那一格。
    """
    service = await _service_with_empty_canvas(tmp_path)
    created = await service.create_text_node(content=FIRST_CONTENT)
    node_id = created["nodeId"]
    spy = _FrameSpy()
    service.on_canvas_changed(spy)
    client = _ClientModel(await service.get_canvas())

    await service.update_text_node_content(node_id, NEXT_CONTENT)
    await client.absorb(spy, service)
    first = client.node_data(node_id).get(REVISION_KEY)

    await asyncio.sleep(SECOND_WRITE_GAP_SECONDS)

    await service.update_text_node_content(node_id, THIRD_CONTENT)
    await client.absorb(spy, service)
    second = client.node_data(node_id).get(REVISION_KEY)

    assert isinstance(first, int) and isinstance(second, int), (
        f"两次外部改文本后客户端手上的 revision 不都是数字：first={first!r} second={second!r}"
    )
    assert second != first, (
        f"两次外部改文本拿到同一个 revision（{first!r}）——客户端重读 effect 判的是变化，"
        "写死常量过不了这一格"
    )

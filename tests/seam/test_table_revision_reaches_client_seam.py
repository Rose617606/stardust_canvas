"""P-323：**外部改表 ⇒ 客户端拿到的节点数据里 `tableRevision` 前进**（真接缝）。

## 被测承诺（谁在等这一格）

`web/src/nodes/TableNode.tsx` 的正文重读 effect 依赖 `data.tableRevision`
（`TableNode.tsx` 里从 `data` 取 `tableRevision` 的那个局部常量；它进重读 effect 的依赖表）
——卡面就靠它做到"外部改表后刷新"。
P-321 的冲突防线（外部 revision 前进 ＋ 本地有未落盘改动 ⇒ 不许静默覆盖）**同样**
挂在这一格上。这一格永远不动 ⇒ P-321 的防线在当前接线里**不可能被触发**。

## 客户端取哪一档（当前口径）

P-321 的真实处境是「**画布干净、表格编辑器里有未落盘内容**」：

- `useCanvasDocument.ts` 的 `hasUnflushedChanges` 只看**画布**本地改动
  （`hasUnflushedChanges`：`localMutationRef` ＋ `debounceTimerRef` ＋ 保存队列）；
- 表格编辑器的内容走 `PUT /api/files/content`，**不碰节点 `data`** ⇒ 画布是干净的。

⇒ 收帧那一跳走的是**整份重取**档（`useCanvasDocument.ts` 的 `applyServerCanvasUpdate`
干净页分支），**不是**就地合并档。所以判据落在
"**重取回来的那份画布**"上，而不是"帧里的桶"上——只给帧加 `updatedNodes`
**到不了**这一档（干净页不并桶）。

## 真假边界

| 层 | 真/假 | 说明 |
|---|---|---|
| `Canvas`（锁／裁剪／哈希去重／版本凭证） | **真** | 临时工作区，真 `canvas.json` |
| `.htable` 落盘 | **真** | `create_table_node` / `replace_table_node_content` 真写 |
| `/ws` 广播出口 | **真** | `on_canvas_changed`（生产装配点＝`server/app.py` 的 `create_app`） |
| 客户端 | **照前端现行为建模** | 见 `_ClientModel`：只有「收到帧 ⇒ 重取」与「没有帧 ⇒ 不动」两条 |

## 四格（第 20 条：写清"怎么红"）

1. **反格（先证哨兵不是橡皮图章）**：只读不写 ⇒ 一帧都没有。
2. **只改内容**（`columns`/`rows`，不碰 `title`）⇒ `.htable` 变了、`canvas.json` 一个字节
   没变 ⇒ `replace_canvas` 判等价**跳过** ⇒ **今天一帧都不发** ⇒ 客户端连"去重取"的
   理由都收不到。
3. **内容＋标题**（`title` 也变）⇒ 真落盘、真发帧 ⇒ 客户端重取 ⇒
   `prune_canvas_file_for_persist` 已把 `tableRevision` 剥掉
   （`constants.TRANSIENT_DATA_KEYS`）⇒ **重取了也没有这一格**。

4. **两次外部改表**（内容各不相同）⇒ 客户端第二次看到的 revision 必须**与第一次不同**。
   单列这一格的理由：只断言"有个数字"，一个**恒返回常量**的修法也能绿；而客户端重读
   effect 判的是**变化**，不是"有值"（第 6 条：测试数据别挑顺手数、要能打"写死"）。

2、3、4 各打一端，且 2 与 3 打在**不同的半段**：**2 缺"叫醒"（帧）**、
**3 缺"内容"（重取带回 revision）**；4 是 2/3 都满足之后**必须同时成立**的那一格
（写死常量能过 2/3，过不了 4）。只补一半，另一条仍红——所以四格一起判。

## ★ 改之前先看这两条既有用例（别修一条红一片）

`tests/canvas/test_table_node.py` 里有两条用例**断言 GET/缓存里没有 `tableRevision`**
（`test_换内容时表格_revision_网关内存与盘上都没有` 一带）——它们钉的是
「网关缓存装的就是裁剪后的画布」（`cachedCanvas = repairedCanvas`）。
⇒ 修 P-323 的**任一条路**都可能与它们冲突：**若最终决定改裁剪/改缓存语义，那两条的
判据必须同步改写并在报告里点名**——不许静默删、也不许留红。

## 已知边界（既有行为，不在本条内）

- `tableRevision = Date.now()` 的**毫秒**数（`table_node.py` 的 `now_millis`）：
  同一毫秒内两次外部写会得到**相同**值 ⇒ 第二次不会触发重读。如实写明，不在此放宽也不判红。
- 本条只判「客户端手上有这一格且是数值」。**重读之后的冲突 UI 归 P-321**（已由
  `TableNode.test.tsx` 的 P-321 组钉住），不在这里重复。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from canvas.models import empty_canvas
from canvas.service import Canvas

TABLE_COLUMNS: list[dict[str, Any]] = [{"title": "姓名"}]
TABLE_ROWS: list[dict[str, Any]] = [{"cells": ["张三"]}]
NEXT_COLUMNS: list[dict[str, Any]] = [{"title": "姓名"}, {"title": "年龄"}]
NEXT_ROWS: list[dict[str, Any]] = [{"cells": ["张三"]}, {"cells": ["李四"]}]
NEXT_TITLE = "外部改的标题"

REVISION_KEY = "tableRevision"

# 两次外部写之间的间隔。`tableRevision` 是**毫秒**数（`Date.now()`），
# 同一毫秒两次写会撞出相同值——那是既有行为，不是缺陷；这里取 10ms 跨过那一格。
SECOND_WRITE_GAP_SECONDS = 0.01


async def _service_with_empty_canvas(tmp_path: Path) -> Canvas:
    """起一个真服务：空白画布先落盘。

    首帧走 `source="renderer"`：按广播判据②这条路**不发通知**，测试因此从"一张白纸"开始。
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
    """客户端：**画布干净、表格编辑器里有未落盘内容**（P-321 的真实处境）。

    照 `CanvasView.tsx` 收帧那一跳的两条现行为：

    - **收到帧 ⇒ 整份重取**：干净页无论帧带不带桶都走 `realignAfterServerChange()`
      （`web/src/canvas/useCanvasDocument.ts` 的 `realignAfterServerChange`）；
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
    await service.create_table_node(columns=TABLE_COLUMNS, rows=TABLE_ROWS)
    spy = _FrameSpy()
    service.on_canvas_changed(spy)

    await service.get_canvas()

    assert spy.frames == [], f"只读却发了广播（哨兵不可信）：{spy.frames!r}"


async def test_只改内容_外部改表_客户端拿到revision(tmp_path: Path) -> None:
    """外部**只改表内容**（不碰标题）：客户端也要被叫醒，并拿到一个数值 revision。

    红点：`.htable` 变了、`canvas.json` 一个字节没变 ⇒ `replace_canvas` 判等价
    跳过 ⇒ 一帧都不发 ⇒ 客户端根本不知道要去重取。
    """
    service = await _service_with_empty_canvas(tmp_path)
    created = await service.create_table_node(columns=TABLE_COLUMNS, rows=TABLE_ROWS)
    node_id = created["nodeId"]
    spy = _FrameSpy()
    service.on_canvas_changed(spy)
    client = _ClientModel(await service.get_canvas())
    assert REVISION_KEY not in client.node_data(node_id), (
        "开局就带着 revision，本测的前提（重取拿不到它）不成立"
    )

    await service.replace_table_node_content(
        node_id, columns=NEXT_COLUMNS, rows=TABLE_ROWS
    )
    await client.absorb(spy, service)

    revision = client.node_data(node_id).get(REVISION_KEY)
    assert isinstance(revision, int), (
        "外部只改表内容后客户端手上没有 revision ——"
        f"帧数 {len(spy.frames)}（0＝连叫醒都没有）；data={client.node_data(node_id)!r}"
    )


async def test_内容加标题_外部改表_客户端拿到revision(tmp_path: Path) -> None:
    """外部同时改了标题（画布真落盘、真发帧）：重取回来的那份也要带 revision。

    红点：帧发了，但客户端是干净页 ⇒ 整份重取 ⇒ GET 回的是裁剪后的画布
    （`tableRevision` 属 `TRANSIENT_DATA_KEYS`）⇒ 拿到手仍然没有这一格。
    """
    service = await _service_with_empty_canvas(tmp_path)
    created = await service.create_table_node(columns=TABLE_COLUMNS, rows=TABLE_ROWS)
    node_id = created["nodeId"]
    spy = _FrameSpy()
    service.on_canvas_changed(spy)
    client = _ClientModel(await service.get_canvas())
    assert REVISION_KEY not in client.node_data(node_id), (
        "开局就带着 revision，本测的前提（重取拿不到它）不成立"
    )

    await service.replace_table_node_content(
        node_id, columns=NEXT_COLUMNS, rows=TABLE_ROWS, title=NEXT_TITLE
    )
    assert spy.frames, "这一笔应当真落盘并广播——没有帧说明前提变了，先查这一格"
    await client.absorb(spy, service)

    revision = client.node_data(node_id).get(REVISION_KEY)
    assert isinstance(revision, int), (
        "外部改表（含标题）后客户端重取回来仍然没有 revision ——"
        f"帧数 {len(spy.frames)}（说明叫醒有、内容没有）；data={client.node_data(node_id)!r}"
    )


async def test_两次外部改表_客户端看到的revision必须变(tmp_path: Path) -> None:
    """客户端判的是"这一格**变了**"——**写死一个常量过不了这一格**。

    为什么单列：只断言"有个数字"时，一个恒返回 `1` 的修法也能绿；而 `TableNode` 的重读
    effect 靠的是**值变化**，不是"有值"。两次写各改一层内容，中间隔 `SECOND_WRITE_GAP_SECONDS`
    跨过毫秒撞值那一格。
    """
    service = await _service_with_empty_canvas(tmp_path)
    created = await service.create_table_node(columns=TABLE_COLUMNS, rows=TABLE_ROWS)
    node_id = created["nodeId"]
    spy = _FrameSpy()
    service.on_canvas_changed(spy)
    client = _ClientModel(await service.get_canvas())

    await service.replace_table_node_content(
        node_id, columns=NEXT_COLUMNS, rows=TABLE_ROWS
    )
    await client.absorb(spy, service)
    first = client.node_data(node_id).get(REVISION_KEY)

    await asyncio.sleep(SECOND_WRITE_GAP_SECONDS)

    await service.replace_table_node_content(
        node_id, columns=NEXT_COLUMNS, rows=NEXT_ROWS
    )
    await client.absorb(spy, service)
    second = client.node_data(node_id).get(REVISION_KEY)

    assert isinstance(first, int) and isinstance(second, int), (
        f"两次外部改表后客户端手上的 revision 不都是数字：first={first!r} second={second!r}"
    )
    assert second != first, (
        f"两次外部改表拿到同一个 revision（{first!r}）——客户端重读 effect 判的是变化，"
        "写死常量过不了这一格"
    )

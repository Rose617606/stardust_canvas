"""画布在途节点的「任务回执」写口——`src/canvas/service.py` 的 `Canvas.record_generation_task_receipt`。

本服务的行为判据（写口、清口、读方）：

| 这一格 | 判据 |
|---|---|
| 写口本体 | `Canvas.record_generation_task_receipt`：只改目标节点的 data，best-effort 回布尔 |
| 字段与时机（任务号一到就写） | 落盘形状 `{taskId, backend, mediaType, generationAttemptId?, submittedAt}` |
| 读方（形状的唯一裁判） | `src/canvas/generation_sweep.py` 的 `read_generation_task_receipt`：写侧先按它筛形状 |
| 成功终态清掉回执 | `Canvas.clear_generation_task_receipt`：按 `taskId` 对上才清 |
| 失败/取消保留 | 成功才清；失败/取消不删这一格（清口只被成功终态调用） |

## 判据落在"写盘那一份"上

读内存里的对象只能证明"我改了什么"；这里每条用例都从磁盘读回来，再用**读方**
（`generation_sweep.read_generation_task_receipt`）验形状——两半咬合才算过。

## 三条约束（本文件的全部理由）

1. **best-effort**：这一跳失败不许把生成搞挂——写口只回布尔的"写没写成"，
   真正的兜底在调用方（ComfyUI 执行器）。
2. **attempt 栅栏**：节点已经换了新尝试、旧回调再来盖回执 ⇒ 跳过。
   判据：**缺键**才算"没给"，`null` 算"给了"。
3. **不建撤销条目**：服务端写节点 data，不改节点/边结构；本仓的撤销栈在前端，
   后端这一跳不产生任何结构性改动（用例钉"节点与边的形状一字不动"）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable

import pytest

from canvas.generation_sweep import read_generation_task_receipt
from canvas.models import CanvasFile, CanvasNode
from canvas.service import Canvas, canvas_version
from canvas.vault_store import VaultStore

_NODE_ID = "node-1"
_TASK_ID = "task-abc"
_BACKEND = "comfyui"
_SUBMITTED_AT = 1_760_000_000_123


def _node(node_id: str, data: dict[str, Any] | None = None) -> CanvasNode:
    return {
        "id": node_id,
        "type": "image",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "data": dict(data or {}),
    }


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def _receipt(**overrides: Any) -> dict[str, Any]:
    receipt: dict[str, Any] = {
        "taskId": _TASK_ID,
        "backend": _BACKEND,
        "mediaType": "image",
        "submittedAt": _SUBMITTED_AT,
    }
    receipt.update(overrides)
    return receipt


def _persisted(canvas_path: Path) -> dict[str, Any]:
    return json.loads(canvas_path.read_text(encoding="utf-8"))


def _persisted_node(canvas_path: Path, node_id: str = _NODE_ID) -> dict[str, Any]:
    for node in _persisted(canvas_path)["nodes"]:
        if node["id"] == node_id:
            return node
    raise AssertionError(f"盘上没有这个节点：{node_id}")


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    # 与 tests/canvas/test_plugin_node_patch.py 的夹具同一条理由：先把索引库开出来，
    # 免得「历史画布 ＋ 没有索引」把服务挡在拒启闸上。
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


async def _service_with_node(
    canvas_path: Path, data: dict[str, Any] | None = None
) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas([_node(_NODE_ID, data)]), source="internal"
    )
    return service


# ── 1. 写：形状必须与读方咬合 ───────────────────────────────────────


async def test_写入_落盘后读方原样认得出(canvas_path: Path):
    """写入方与读方是同一份形状：写下去的那四条，读方逐条认。"""
    service = await _service_with_node(canvas_path, {"prompt": "画一只猫"})

    applied = await service.record_generation_task_receipt(_NODE_ID, _receipt())

    assert applied is True
    node = _persisted_node(canvas_path)
    assert node["data"]["generationTaskReceipt"] == _receipt()
    # 读方（`read_generation_task_receipt`）必须认得出同一份：
    assert read_generation_task_receipt(node) == _receipt()
    # 浅合并：节点 data 里原有键一个不少
    assert node["data"]["prompt"] == "画一只猫"


async def test_写入_带attemptId_读方照收(canvas_path: Path):
    service = await _service_with_node(canvas_path)

    applied = await service.record_generation_task_receipt(
        _NODE_ID, _receipt(generationAttemptId="att-1")
    )

    assert applied is True
    node = _persisted_node(canvas_path)
    assert read_generation_task_receipt(node) == _receipt(generationAttemptId="att-1")


async def test_写入_不改节点与边的结构(canvas_path: Path):
    """不建撤销条目：后端这一跳只碰目标节点的 data，节点集合与边表一字不动。"""
    service = await _service_with_node(canvas_path)
    before = _persisted(canvas_path)

    await service.record_generation_task_receipt(_NODE_ID, _receipt())

    after = _persisted(canvas_path)
    assert [node["id"] for node in after["nodes"]] == [
        node["id"] for node in before["nodes"]
    ]
    assert after["edges"] == before["edges"]
    assert after["nodes"][0]["type"] == before["nodes"][0]["type"]
    assert after["nodes"][0]["positions"] == before["nodes"][0]["positions"]


# ── 2. 节点不在：一字不写 ──────────────────────────────────────────


async def test_节点不在_回假且一个字节不写(canvas_path: Path):
    service = await _service_with_node(canvas_path)
    before = canvas_path.read_text(encoding="utf-8")

    applied = await service.record_generation_task_receipt("missing", _receipt())

    assert applied is False
    assert canvas_path.read_text(encoding="utf-8") == before


# ── 3. attempt 栅栏 ──────────────────────────────────────────────


async def test_stale_attempt_跳过且一字不写(canvas_path: Path, caplog: pytest.LogCaptureFixture):
    """节点已经换到新尝试（att-new），旧回调带着 att-old 来盖章 ⇒ 跳过。"""
    service = await _service_with_node(canvas_path, {"generationAttemptId": "att-new"})
    before = canvas_path.read_text(encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        applied = await service.record_generation_task_receipt(
            _NODE_ID, _receipt(generationAttemptId="att-old")
        )

    assert applied is False
    assert canvas_path.read_text(encoding="utf-8") == before
    assert any(
        "stale_attempt" in record.getMessage() for record in caplog.records
    ), "跳过要留痕（禁止静默失败）"


async def test_attempt一致_照写(canvas_path: Path):
    service = await _service_with_node(canvas_path, {"generationAttemptId": "att-1"})

    applied = await service.record_generation_task_receipt(
        _NODE_ID, _receipt(generationAttemptId="att-1")
    )

    assert applied is True
    assert _persisted_node(canvas_path)["data"]["generationTaskReceipt"][
        "generationAttemptId"
    ] == "att-1"


async def test_节点没记过attempt_回执带attempt_照写(canvas_path: Path):
    """节点没记过 `generationAttemptId` 不算"不一致"：缺键才算"没给"，`null` 算"给了"。"""
    service = await _service_with_node(canvas_path)

    applied = await service.record_generation_task_receipt(
        _NODE_ID, _receipt(generationAttemptId="att-1")
    )

    assert applied is True
    assert read_generation_task_receipt(_persisted_node(canvas_path)) is not None


# ── 4. 回执形状：写不进去的就不写（读方认不出的形状不许落盘）────────────


@pytest.mark.parametrize(
    "bad_receipt",
    [
        _receipt(taskId=""),
        _receipt(backend=""),
        _receipt(mediaType="text"),
        _receipt(submittedAt="x"),
        _receipt(submittedAt=float("inf")),
        {"taskId": _TASK_ID, "mediaType": "image", "submittedAt": _SUBMITTED_AT},
    ],
    ids=["空taskId", "空backend", "mediaType不认", "submittedAt非数字", "submittedAt非有限", "缺backend"],
)
async def test_回执形状读方认不出_拒写且不留桶(
    canvas_path: Path, caplog: pytest.LogCaptureFixture, bad_receipt: dict[str, Any]
):
    service = await _service_with_node(canvas_path)
    before = canvas_path.read_text(encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        applied = await service.record_generation_task_receipt(_NODE_ID, bad_receipt)

    assert applied is False
    assert canvas_path.read_text(encoding="utf-8") == before
    assert any("receipt" in record.getMessage().lower() for record in caplog.records)


# ── 5. 成功终态清掉；失败/取消保留（清的那一半）──────────────────────


async def test_成功清掉回执(canvas_path: Path):
    service = await _service_with_node(canvas_path)
    await service.record_generation_task_receipt(_NODE_ID, _receipt())

    cleaned = await service.clear_generation_task_receipt(_NODE_ID, task_id=_TASK_ID)

    assert cleaned is True
    node = _persisted_node(canvas_path)
    node_data = node.get("data") or {}
    assert "generationTaskReceipt" not in node_data
    assert read_generation_task_receipt(node) is None
    # 其余 data 不受影响（这一格写之前本来就是空的 ⇒ 裁剪后整个 data 键可以消失）
    assert node_data == {}


async def test_清理只认同一条任务(canvas_path: Path):
    """回执已经被新尝试换掉（taskId 不同）⇒ 旧任务的"成功"不许清掉新回执。"""
    service = await _service_with_node(canvas_path)
    await service.record_generation_task_receipt(_NODE_ID, _receipt(taskId="task-new"))
    before = canvas_path.read_text(encoding="utf-8")

    cleaned = await service.clear_generation_task_receipt(_NODE_ID, task_id=_TASK_ID)

    assert cleaned is False
    assert canvas_path.read_text(encoding="utf-8") == before


async def test_清理时没有回执_不落盘(canvas_path: Path):
    service = await _service_with_node(canvas_path)
    before = canvas_path.read_text(encoding="utf-8")

    cleaned = await service.clear_generation_task_receipt(_NODE_ID, task_id=_TASK_ID)

    assert cleaned is False
    assert canvas_path.read_text(encoding="utf-8") == before


async def test_清理时节点不在_回假且一字不写(canvas_path: Path):
    service = await _service_with_node(canvas_path)
    before = canvas_path.read_text(encoding="utf-8")

    cleaned = await service.clear_generation_task_receipt("missing", task_id=_TASK_ID)

    assert cleaned is False
    assert canvas_path.read_text(encoding="utf-8") == before


# ── 6. ★ P-258 复红（E76）：回执写推进了版本 ⇒ 必须补发一帧带新版本的 canvas_updated ──
#
# 旧判据「回执两跳一个通知都不发」已被推翻（落盘读数）：旧写法只落盘、
# 不发帧；生成完成链是「物化帧（带版本 V2）→ 清回执（版本推进到 V3、不发帧）」
# ——客户端拿帧上的 V2 当保存凭证，下一发保存必 409
# `CANVAS_STALE_VERSION_REJECTED`（全程仅 2 帧、事后 GET 版本领先 ≥2 版）。
# ⇒ 每一笔**真写盘**的回执跳，末尾补发一帧增量载荷（sequence ＋ version ＋ 桶），
# 把"盘上又推进了一版"告诉对端；没写盘（节点不在 / attempt 过期 /
# 没回执可清）不发。
#
# 桶照常带（`updatedNodes`）：脏页面靠它走增量合并（4-A），帧上的版本凭证只有到达
# 合并路才会被采纳——只发 `{sequence, version}` 的无桶帧在脏页面上会走整份重取闸
# （脏 ⇒ 按兵不动），版本到不了手里，409 照旧。


def _frame_recorder(
    sink: list[tuple[str, dict[str, Any] | None]],
) -> Callable[[str, dict[str, Any] | None], Awaitable[None]]:
    """帧订阅回调：把每次 `(origin, 载荷)` 记进 `sink`（次数＝`len(sink)`）。"""

    async def _record(source: str, payload: dict[str, Any] | None) -> None:
        sink.append((source, payload))

    return _record


async def _service_with_subscribed_node(
    canvas_path: Path, data: dict[str, Any] | None = None
) -> tuple[Canvas, list[tuple[str, dict[str, Any] | None]]]:
    """建好带一个节点的画布，再接上帧订阅；回 `(service, frames)`。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_node(_NODE_ID, data)]), source="internal")
    frames: list[tuple[str, dict[str, Any] | None]] = []
    service.on_canvas_changed(_frame_recorder(frames))
    return service, frames


async def test_回执真写盘_补发一帧_版本等于盘上当前版(canvas_path: Path):
    service, frames = await _service_with_subscribed_node(canvas_path, {"prompt": "画一只猫"})
    frames.clear()  # 建卡那一发是普通内部写（非生成 ⇒ 无载荷），不算本条的现场

    applied = await service.record_generation_task_receipt(_NODE_ID, _receipt())

    assert applied is True
    assert len(frames) == 1, f"回执真写盘必须补发恰好一帧，实发 {frames!r}"
    origin, payload = frames[0]
    assert origin == "internal"
    assert payload is not None
    assert isinstance(payload["sequence"], int)
    assert [node["id"] for node in payload["updatedNodes"]] == [_NODE_ID]
    # 版本凭证＝这一笔写完之后盘上那一版——P-258 的全部意义：客户端采纳它就不会 409
    assert payload["version"] == canvas_version(await service.get_canvas())


async def test_清回执真写盘_补发一帧_版本等于盘上当前版(canvas_path: Path):
    """E76 的决定性一格：物化帧（V2）之后清回执推进到 V3——这一帧必须发出去。"""
    service, frames = await _service_with_subscribed_node(canvas_path)
    await service.record_generation_task_receipt(_NODE_ID, _receipt())
    frames.clear()  # 写回执那一发自己也有补帧（另一条钉），不算本条的现场

    cleaned = await service.clear_generation_task_receipt(_NODE_ID, task_id=_TASK_ID)

    assert cleaned is True
    assert len(frames) == 1, f"清回执真写盘必须补发恰好一帧，实发 {frames!r}"
    origin, payload = frames[0]
    assert origin == "internal"
    assert payload is not None
    assert isinstance(payload["sequence"], int)
    assert [node["id"] for node in payload["updatedNodes"]] == [_NODE_ID]
    assert payload["version"] == canvas_version(await service.get_canvas())


async def test_回执没写盘_不补帧(canvas_path: Path):
    """没写盘就没有「版本推进」可宣布（节点不在 / 没回执可清 ⇒ 回 False）。"""
    service, frames = await _service_with_subscribed_node(canvas_path)
    frames.clear()

    assert await service.record_generation_task_receipt("missing", _receipt()) is False
    assert await service.clear_generation_task_receipt(_NODE_ID, task_id=_TASK_ID) is False
    assert frames == []

    # 正控：同一订阅口对**普通**内部写仍然响——否则上面那句可能只是"订阅没接上"。
    await service.replace_canvas(
        canvas=_canvas([_node(_NODE_ID), _node("node-2")]), source="internal"
    )
    assert len(frames) == 1

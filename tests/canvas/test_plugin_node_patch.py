"""画布插件节点 data 写口 —— `canvas/service.py` 的 `patch_node_data`。

补丁语义（本文件按行为钉住）：

1. 「读→改→写」整段进画布写锁：走 `replace_canvas(mutate=)`，改动作回调拿到的是
   盘上冷加载的那一份；
2. 目标节点不存在，或节点 `data.pluginId` 与入参不一致 ⇒ 回 `False`：
   **不抛**、**不落盘**、**不广播**；
3. 命中时先算 comfyui 副本序号，再把 patch **顶层浅合并**进节点 `data`
   （同名键整键替换，不深合）；
4. 落盘按**常态写**（不挂 `deletion_intent` / `system_mutation_intent`）；
   成功后向注入的 `event_bus` 广播 `canvas:updated`（载荷带 `updatedNodes`），回 `True`。

**这一件是 comfyui 四条待做项（#4-source／#5／#7／#8）的共同前置**：在本侧，它是
画布层**唯一**一个「写节点 `data`」的口。此前读侧齐、写侧零。

| 行为 | 落地 | 本文件钉它的用例 |
|---|---|---|
| 「读→改→写」整段在画布写锁内 | `replace_canvas(mutate=)` 把改动作搬进既有漏斗的锁内 | `test_mutate_在锁内跑_并发改动不丢更新` |
| 找不到节点／`pluginId` 不符 → 回 `False`，**不抛**、**不落盘** | 闸在合并与落盘之前 | `test_节点不存在_回假且一字不动` / `test_pluginId_不匹配_回假且一字不动` |
| 顶层浅合并，不深合 | `{**existing_data, **patch}` 语义 | `test_浅合并_同名键整键替换而不是深合` |
| 常态写：不挂 `deletion_intent` / `system_mutation_intent` | 写种固定为普通写 | `test_写种是非破坏性_不挂两种_intent` |
| 广播 `canvas:updated`，载荷带 `updatedNodes`；没做成不发 | `event_bus` 注入点（本仓无总线，`canvas/event_bus.py` 是既有做法） | `test_广播载荷形状` |
| 副本序号与 patch 在同一次写内分配 | `assign_comfyui_copy_ordinal` | `test_副本序号_*` 六格 |

判据落在**写入发生时**（与 `test_service.py` 同一条理由）：节点 data 的合并在终态上
很可能与"先读快照、改完整份覆盖"难以区分，所以关键两格（锁内 / 不落盘）测的是
**发生时的副作用**，不是最终内容。
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from canvas.models import CanvasFile, CanvasNode
from canvas.service import Canvas
from canvas.vault_store import VaultStore

COMFYUI_PLUGIN_ID = "comfyui"


def _node(index: int, **extra: Any) -> CanvasNode:
    node: CanvasNode = {
        "id": f"n{index}",
        "type": "file",
        "positions": {"freeform": {"x": float(index), "y": 0.0}},
    }
    node.update(extra)  # type: ignore[typeddict-item]
    return node


def _canvas(nodes: list[CanvasNode]) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def _comfy_node(node_id: str, data: dict[str, Any] | None = None) -> CanvasNode:
    return _node(
        0,
        id=node_id,
        data={"pluginId": COMFYUI_PLUGIN_ID, **(data or {})},
    )


def _persisted(canvas_path: Path) -> dict[str, Any]:
    return json.loads(canvas_path.read_text(encoding="utf-8"))


def _data_of(canvas_path: Path, node_id: str) -> dict[str, Any]:
    for node in _persisted(canvas_path)["nodes"]:
        if node["id"] == node_id:
            return node.get("data", {})
    raise AssertionError(f"node {node_id!r} not on disk")


class _RecordingBus:
    """记下发过什么。本仓没有真总线，钉的是**载荷形状**（`event_bus.py` 的既定做法）。"""

    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def emit(self, event: str, payload: Any) -> None:
        self.events.append((event, payload))


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    # 与 tests/canvas/test_service.py 的夹具同理由：先把索引库开出来，免得
    # 「历史画布 ＋ 没有索引」把服务挡在拒启闸上（recovery.py::preflight_index_files）。
    VaultStore.open(tmp_path).close()
    return tmp_path / "canvas.json"


# ── replace_canvas(mutate=) ──────────────────────────────────────


async def test_mutate_改的是磁盘那一份_不是调用方手里的快照(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_node(1)]), source="internal")

    def mutate(canvas: CanvasFile) -> CanvasFile:
        # 冷加载那一份里已经有 n1 ⇒ 回调拿到的是盘上状态
        assert [n["id"] for n in canvas["nodes"]] == ["n1"]
        return {**canvas, "nodes": [*canvas["nodes"], _node(2)]}

    await service.replace_canvas(mutate=mutate, source="internal")
    assert [n["id"] for n in _persisted(canvas_path)["nodes"]] == ["n1", "n2"]


async def test_mutate_在锁内跑_并发改动不丢更新(canvas_path: Path):
    """★ 这一格钉的是「改动作必须在画布写锁内跑」的理由。

    「读→改→写」若拆成锁外两步（先读快照、再整份覆盖），两次并发改动各自拿一份
    旧快照，后者会把前者整份覆盖掉——**丢更新**。判据落在**发生时的副作用**：第一个
    改动还停在临界区里时，第二个写者必须进不来；两个都做完之后，两次改动都得在盘上。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_node(1)]), source="internal")

    inside = asyncio.Event()
    release = asyncio.Event()

    async def first_mutate(canvas: CanvasFile) -> CanvasFile:
        inside.set()
        await release.wait()
        return {**canvas, "nodes": [*canvas["nodes"], _node(2)]}

    first = asyncio.ensure_future(
        service.replace_canvas(mutate=first_mutate, source="internal")
    )
    await inside.wait()

    second = asyncio.ensure_future(
        service.replace_canvas(
            mutate=lambda canvas: {**canvas, "nodes": [*canvas["nodes"], _node(3)]},
            source="internal",
        )
    )
    # 让它跑到"要取锁"那一步；锁被第一个 mutate 占着 ⇒ 它必须还停在门外。
    await asyncio.sleep(0)
    assert second.done() is False, "mutate 还在临界区里，第二个写者不该进来"

    release.set()
    await first
    await second

    assert [n["id"] for n in _persisted(canvas_path)["nodes"]] == ["n1", "n2", "n3"]


async def test_mutate_回_None_表示无事可做_不落盘不通知(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_node(1)]), source="internal")
    before = canvas_path.read_text(encoding="utf-8")

    calls: list[int] = []
    service.on_persisted(lambda: calls.append(1))

    result = await service.replace_canvas(mutate=lambda _canvas: None, source="internal")

    assert canvas_path.read_text(encoding="utf-8") == before
    assert calls == [], "没改动就不该报'落盘了'"
    assert result.superseded is False
    assert result.skipped is True


async def test_canvas_与_mutate_必须二选一(canvas_path: Path):
    service = Canvas(canvas_path)

    with pytest.raises(ValueError):
        await service.replace_canvas(canvas=_canvas([]), mutate=lambda c: c, source="internal")

    with pytest.raises(ValueError):
        await service.replace_canvas(source="internal")


# ── patch_node_data：闸 ───────────────────────────────────────────


async def test_命中_浅合并进_data_并落盘(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas([_comfy_node("n0", {"currentWorkflowName": "旧名"})]),
        source="internal",
    )

    applied = await service.patch_node_data(
        "n0", COMFYUI_PLUGIN_ID, {"currentWorkflowId": "wf-1"}
    )

    assert applied is True
    data = _data_of(canvas_path, "n0")
    # 旧键留着（浅合并），新键进来，pluginId 没被patch 抹掉
    assert data["currentWorkflowName"] == "旧名"
    assert data["currentWorkflowId"] == "wf-1"
    assert data["pluginId"] == COMFYUI_PLUGIN_ID


async def test_节点不存在_回假且一字不动(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")
    before = canvas_path.read_text(encoding="utf-8")

    applied = await service.patch_node_data("missing", COMFYUI_PLUGIN_ID, {"a": 1})

    # 节点不在 ⇒ 回 False——**不抛**（调用方拿它当"这一格没做成"的判据）
    assert applied is False
    assert canvas_path.read_text(encoding="utf-8") == before


async def test_pluginId_不匹配_回假且一字不动(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")
    before = canvas_path.read_text(encoding="utf-8")

    applied = await service.patch_node_data("n0", "别的插件", {"a": 1})

    assert applied is False
    assert canvas_path.read_text(encoding="utf-8") == before


async def test_没有_data_的节点_也按_pluginId_不匹配处理(canvas_path: Path):
    """没有 `data` 的节点按「`pluginId` 不匹配」处理：缺省 data 视为空表，其 `pluginId` 自然对不上。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_node(0)]), source="internal")
    before = canvas_path.read_text(encoding="utf-8")

    assert await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"a": 1}) is False
    assert canvas_path.read_text(encoding="utf-8") == before


async def test_patch_不是映射_抛类型错(canvas_path: Path):
    """用法错误（不是运行时条件）：与 `update_text_node_content` 一致，抛 `TypeError`。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")

    with pytest.raises(TypeError):
        await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, ["not", "a", "mapping"])  # type: ignore[arg-type]


async def test_浅合并_同名键整键替换而不是深合(canvas_path: Path):
    """`{...existing.data, ...patch}` 是**顶层**展开——同名键整键换掉。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas([_comfy_node("n0", {"nested": {"keep": 1, "drop": 2}})]),
        source="internal",
    )

    await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"nested": {"keep": 1}})

    assert _data_of(canvas_path, "n0")["nested"] == {"keep": 1}


async def test_只动目标节点_别的节点一字不变(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas([_comfy_node("n0", {"v": 1}), _comfy_node("n1", {"v": 1})]),
        source="internal",
    )

    await service.patch_node_data("n1", COMFYUI_PLUGIN_ID, {"v": 2})

    assert _data_of(canvas_path, "n0") == {"pluginId": COMFYUI_PLUGIN_ID, "v": 1}
    assert _data_of(canvas_path, "n1")["v"] == 2


async def test_写种是非破坏性_不挂两种_intent(
    canvas_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """patch 走**常态写**：不挂 `deletion_intent` / `system_mutation_intent`。

    本侧管线没有单独的"非破坏性写种"参数，常态写就是它的语义落点——**不新造参数**。
    本用例钉的就是"没挂两种 intent、且 source 仍是 internal"。

    直接看漏斗入口收到的 kwargs，而不是看终态：终态上"挂没挂 intent"区分不出来
    （本用例里的写既不删也不大改，挂不挂都过得去）。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")

    seen: dict[str, Any] = {}
    real_pipeline = service._persist_pipeline

    async def spy(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return await real_pipeline(**kwargs)

    monkeypatch.setattr(service, "_persist_pipeline", spy)

    assert await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"x": 1}) is True

    assert seen["deletion_intent"] is None
    assert seen["system_mutation_intent"] is None
    assert seen["source"] == "internal"


# ── patch_node_data：广播 ─────────────────────────────────────────


async def test_广播载荷形状(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")
    bus = _RecordingBus()

    await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"x": 1}, event_bus=bus)

    assert [name for name, _payload in bus.events] == ["canvas:updated"]
    _name, payload = bus.events[0]
    assert payload["type"] == "canvas_updated"
    assert [node["id"] for node in payload["updatedNodes"]] == ["n0"]
    assert payload["updatedNodes"][0]["data"]["x"] == 1


async def test_没给总线_不发也不炸(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")

    assert await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"x": 1}) is True


async def test_没做成的那两次_不发广播(canvas_path: Path):
    """闸在广播**之前** ⇒ 没做成就不广播。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")
    bus = _RecordingBus()

    await service.patch_node_data("missing", COMFYUI_PLUGIN_ID, {"x": 1}, event_bus=bus)
    await service.patch_node_data("n0", "别的插件", {"x": 1}, event_bus=bus)

    assert bus.events == []


# ── patch_node_data：副本序号 ─────────────────────────────────────


async def test_副本序号_写入_currentWorkflowId_时分配(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=_canvas([_comfy_node("n0")]), source="internal")

    await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"currentWorkflowId": "wf-1"})

    assert _data_of(canvas_path, "n0")["comfyuiTemplateCopyOrdinal"] == 1


async def test_副本序号_同工作流的第二张卡拿_2(canvas_path: Path):
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas(
            [
                _comfy_node("n0", {"currentWorkflowId": "wf-1", "comfyuiTemplateCopyOrdinal": 1}),
                _comfy_node("n1"),
            ]
        ),
        source="internal",
    )

    await service.patch_node_data("n1", COMFYUI_PLUGIN_ID, {"currentWorkflowId": "wf-1"})

    assert _data_of(canvas_path, "n1")["comfyuiTemplateCopyOrdinal"] == 2


async def test_副本序号_身份没变且已有序号_不重算(canvas_path: Path):
    """身份没变且已有序号 ⇒ 不重算，patch 透传。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas(
            [
                _comfy_node("n0", {"currentWorkflowId": "wf-1", "comfyuiTemplateCopyOrdinal": 7}),
                _comfy_node("n1", {"currentWorkflowId": "wf-1", "comfyuiTemplateCopyOrdinal": 9}),
            ]
        ),
        source="internal",
    )

    # 身份没变 ⇒ 直接透传 patch，不因别人有 9 就把它顶成 10
    await service.patch_node_data("n0", COMFYUI_PLUGIN_ID, {"currentWorkflowId": "wf-1"})

    assert _data_of(canvas_path, "n0")["comfyuiTemplateCopyOrdinal"] == 7


async def test_副本序号_身份认_sourceTemplateId_兜底(canvas_path: Path):
    """`readComfyUiWorkflowIdentity` 依次看 currentWorkflowId → sourceTemplateId。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas(
            [
                _comfy_node(
                    "n0",
                    {"sourceTemplateId": "tpl-1", "comfyuiTemplateCopyOrdinal": 3},
                ),
                _comfy_node("n1"),
            ]
        ),
        source="internal",
    )

    # patch 里没有 currentWorkflowId 键 ⇒ **整段不算**（`Object.hasOwn` 那一句）
    await service.patch_node_data("n1", COMFYUI_PLUGIN_ID, {"sourceTemplateId": "tpl-1"})
    assert "comfyuiTemplateCopyOrdinal" not in _data_of(canvas_path, "n1")

    # 带上 currentWorkflowId 才进那段；identity 取 currentWorkflowId（第一顺位）
    await service.patch_node_data(
        "n1", COMFYUI_PLUGIN_ID, {"currentWorkflowId": "wf-x", "sourceTemplateId": "tpl-1"}
    )
    assert _data_of(canvas_path, "n1")["comfyuiTemplateCopyOrdinal"] == 1


async def test_副本序号_判键在不在_不判值真不真(canvas_path: Path):
    """★ 判据是**键在不在**，不是值真不真。

    带一个 `None` 进来也算"动过"，副本序号那段照跑。这一格**下游要靠它**（#7 清绑定的
    反向那一半），而它极易被顺手写成"取值真不真"（`not patch.get(...)`），两者在本用例里
    分道扬镳：

    - **判键在**：键在 ⇒ 进那一段 ⇒ 身份由 `sourceTemplateId` 兜底认出来 ⇒ 分配序号 5；
    - 判值真（错写法）：值为 `None` ⇒ 当场早退 ⇒ **一个序号也不分配**。

    所以这条用例的判别力全在"`None` 也算动过"这一句上——断言的是**序号被写上了**。
    """
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas(
            [
                _comfy_node(
                    "n0",
                    {"sourceTemplateId": "tpl-1", "comfyuiTemplateCopyOrdinal": 4},
                ),
                _comfy_node("n1"),
            ]
        ),
        source="internal",
    )

    await service.patch_node_data(
        "n1", COMFYUI_PLUGIN_ID, {"currentWorkflowId": None, "sourceTemplateId": "tpl-1"}
    )

    data = _data_of(canvas_path, "n1")
    # `currentWorkflowId` 认不出身份（不是字符串）⇒ 落到 `sourceTemplateId` 这一顺位上
    assert data["comfyuiTemplateCopyOrdinal"] == 5  # n0 的 4 再 +1


async def test_副本序号_非_comfyui_插件不碰(canvas_path: Path):
    """非 comfyui 插件 ⇒ 副本序号那段整段跳过，不写 `comfyuiTemplateCopyOrdinal`。"""
    service = Canvas(canvas_path)
    await service.replace_canvas(
        canvas=_canvas([_node(0, data={"pluginId": "other"})]), source="internal"
    )

    await service.patch_node_data("n0", "other", {"currentWorkflowId": "wf-1"})

    assert "comfyuiTemplateCopyOrdinal" not in _data_of(canvas_path, "n0")

"""读链三钩子的行为钉：三步各自的写盘条件、保留条件、recovery/广播的互斥、宿主注入点。

纯函数的字段级行为由各函数自身契约钉住；本文件钉的是**三步本体**的编排行为
（写盘时机 / 早退 / 广播 / 账本推进）。本文件独立成立，不依赖外部进程。

末尾那一组是 **`matches_generation_refund_fence`**：它不在三步之内，行为矩阵
由本文件的断言钉住（假值早退、attempt 比对、收据比对、`node=None` 抛 TypeError）。
它的调用方属于退款对账流程（退款状态写入 / 补查无结论标记两条路由），
**本仓库尚未实现那两条路由**，所以它当前没有调用方，见
`src/canvas/generation_sweep.py` 的 `matches_generation_refund_fence`。
"""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from canvas import generation_sweep, placeholder_lifecycle
from canvas.asset_center.paths import STARDUST_DATA_DIR_ENV
from canvas.generation_sweep import (
    GENERATION_STATE_UNKNOWN_ERROR,
    PLACEHOLDER_STALE_ERROR,
    OwnerRecord,
    OwnershipSnapshot,
    build_generation_closure_hooks,
    expire_stale_placeholders,
    heal_deterministic_rejection_cards_on_load,
    read_generation_ownership_snapshots,
    sweep_stale_loading_slots_on_load,
)
from canvas.process_status import PROCESS_STATUS_DEAD, process_status

OLD = "2020-01-01T00:00:00.000Z"
RECENT = "2035-01-01T00:00:00.000Z"


def _canvas(nodes: list[dict[str, Any]]) -> dict[str, Any]:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def _node(node_id: str, node_type: str, data: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {"id": node_id, "type": node_type}
    if data is not None:
        out["data"] = data
    return out


class FakeBus:
    def __init__(self) -> None:
        self.emitted: list[tuple[str, Any]] = []

    def emit(self, event: str, payload: Any) -> None:
        self.emitted.append((event, payload))


class FakePersist:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, canvas: dict[str, Any]) -> None:
        self.calls.append(json.loads(json.dumps(canvas)))


def _absent_pair() -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
    return (
        OwnershipSnapshot(state="absent"),
        OwnershipSnapshot(state="absent"),
    )


async def _absent_reader() -> tuple[OwnershipSnapshot, OwnershipSnapshot]:
    return _absent_pair()


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ── heal_deterministic_rejection_cards_on_load ─────────────────────


def test_heal_读前脏_读后干净_写盘且广播():
    dirty = _canvas(
        [_node("n1", "image", {"status": "status_unknown", "errorMessage": "media-prepare: too big"})]
    )
    persist = FakePersist()
    bus = FakeBus()

    healed = _run(
        heal_deterministic_rejection_cards_on_load(dirty, persist=persist, event_bus=bus)
    )

    # 读前脏、读后干净（en：STARDUST_USER_LANG 未设或非 zh 前缀）
    assert dirty["nodes"][0]["data"]["status"] == "status_unknown"
    assert healed["nodes"][0]["data"]["status"] == "error"
    assert (
        healed["nodes"][0]["data"]["errorMessage"]
        == "The input media does not meet this model’s requirements. Adjust it and try again."
    )
    # 改了才写盘（无命中时原样返回，不写盘）
    assert len(persist.calls) == 1
    assert persist.calls[0]["nodes"][0]["data"]["status"] == "error"
    # 广播形状
    assert bus.emitted == [
        ("canvas:updated", {"type": "canvas_updated", "updatedNodes": [healed["nodes"][0]]})
    ]


def test_heal_中文分支_由语言读面驱动(monkeypatch):
    # ★ 语言读面是**加载时快照**（`placeholder_lifecycle.USER_LANGUAGE_AT_LOAD`）——
    # 运行期改 env **看不见**，所以这里钉的是快照本身。
    monkeypatch.setattr(placeholder_lifecycle, "USER_LANGUAGE_AT_LOAD", "zh-CN")
    dirty = _canvas(
        [_node("n1", "image", {"status": "status_unknown", "errorMessage": "media-prepare: x"})]
    )

    healed = _run(heal_deterministic_rejection_cards_on_load(dirty, persist=FakePersist()))

    assert healed["nodes"][0]["data"]["errorMessage"] == "该模型不接受这份素材，请调整后再试。"


def test_语言读面是加载时快照_运行期改env看不见(monkeypatch):
    """★ **牙齿**：`USER_LANGUAGE_AT_LOAD` 在模块加载时求值一次——之后改 env，
    读面看不见。

    若读面每次读 `os.environ`，第二段断言会立刻读到刚设的 `"zh-CN"` 而失败。
    与 `tests/misc_ops_test.py::test_读面是加载时快照_不是每次读env` 是同一条语义
    在**两个读面**上的钉法（那一条钉 `misc_ops`，这一条钉共用读面）。
    """
    monkeypatch.setattr(placeholder_lifecycle, "USER_LANGUAGE_AT_LOAD", "zh")
    assert placeholder_lifecycle.user_language() == "zh"

    # ★ 改 env 看不见——读面只认加载时的快照。
    monkeypatch.setenv("STARDUST_USER_LANG", "zh-CN")
    assert placeholder_lifecycle.user_language() == "zh"
    monkeypatch.delenv("STARDUST_USER_LANG", raising=False)
    assert placeholder_lifecycle.user_language() == "zh"

    # 没被钉过的那条自然路径：真值就是 import 那一刻的那一格，之后改 env 同样不动它。
    monkeypatch.undo()
    before = placeholder_lifecycle.user_language()
    monkeypatch.setenv("STARDUST_USER_LANG", "ja")
    assert placeholder_lifecycle.user_language() == before


def test_heal_无命中_不写盘不广播_原样返回():
    clean = _canvas([_node("n1", "image", {"status": "error", "errorMessage": "other"})])
    persist = FakePersist()
    bus = FakeBus()

    healed = _run(heal_deterministic_rejection_cards_on_load(clean, persist=persist, event_bus=bus))

    assert healed is clean  # 无命中时原样返回
    assert persist.calls == []
    assert bus.emitted == []


def test_heal_幂等_治好之后不再命中():
    dirty = _canvas(
        [_node("n1", "image", {"status": "status_unknown", "errorMessage": "media-prepare: x"})]
    )
    persist = FakePersist()

    first = _run(heal_deterministic_rejection_cards_on_load(dirty, persist=persist))
    second = _run(heal_deterministic_rejection_cards_on_load(first, persist=persist))

    assert len(persist.calls) == 1  # 第二次不写盘（status 已是 error，不再匹配）


# ── expire_stale_placeholders ──────────────────────────────────────


def test_expire_所有权快照不可得_保留在途节点():
    async def unknown_reader():
        return (
            OwnershipSnapshot(state="unknown"),
            OwnershipSnapshot(state="absent"),
        )

    dirty = _canvas([_node("ph", "placeholder", {"status": "generating", "createdAt": OLD})])
    persist = FakePersist()

    result = _run(
        expire_stale_placeholders(
            dirty, True, None, read_ownership=unknown_reader, persist=persist
        )
    )

    assert result is dirty  # fail-closed：原样返回
    assert persist.calls == []


def test_expire_无主陈旧占位符_判未知_写盘_推进recovery():
    dirty = _canvas([_node("ph", "placeholder", {"status": "generating", "createdAt": OLD})])
    persist = FakePersist()
    recovery: dict[str, list[Any]] = {
        "receiptOrphans": [],
        "refundRechecks": [],
        "legacyTerminalCandidates": [],
    }

    result = _run(
        expire_stale_placeholders(
            dirty, True, recovery, read_ownership=_absent_reader, persist=persist
        )
    )

    node_data = result["nodes"][0]["data"]
    assert node_data["status"] == "status_unknown"
    assert node_data["errorMessage"] == PLACEHOLDER_STALE_ERROR
    assert len(persist.calls) == 1
    assert recovery["receiptOrphans"] == []
    assert recovery["refundRechecks"] == []


def test_expire_认领的节点不动():
    # 认领判定看 queue.nodeIds / inProcess / owners[].nodeIds——active.nodeIds 不在其列。
    # 真实 active 记录两个账都进。
    async def owning_reader():
        return (
            OwnershipSnapshot(
                state="present",
                node_ids={"ph"},
                owners=[OwnerRecord(node_ids={"ph"}, task_id="t")],
            ),
            OwnershipSnapshot(state="absent"),
        )

    dirty = _canvas([_node("ph", "placeholder", {"status": "generating", "createdAt": OLD})])
    persist = FakePersist()

    result = _run(
        expire_stale_placeholders(dirty, True, None, read_ownership=owning_reader, persist=persist)
    )

    assert result is dirty  # 已认领 → 原样返回
    assert persist.calls == []


def test_expire_零变化_早退不写盘():
    # stale/orphan/backfill 全 0 → 原样返回（recovery 没给时先广播）。
    clean = _canvas([_node("ph", "placeholder", {"status": "error"})])
    persist = FakePersist()

    result = _run(
        expire_stale_placeholders(clean, True, None, read_ownership=_absent_reader, persist=persist)
    )

    assert result is clean
    assert persist.calls == []


def test_expire_广播与recovery互斥():
    dirty = _canvas([_node("ph", "placeholder", {"status": "generating", "createdAt": OLD})])
    bus = FakeBus()
    emitted_orphans: list[list[Any]] = []
    emitted_rechecks: list[list[Any]] = []

    # recovery 给进来：canvas:updated 照发，收据孤儿/退款复查的广播归链
    recovery: dict[str, list[Any]] = {
        "receiptOrphans": [],
        "refundRechecks": [],
        "legacyTerminalCandidates": [],
    }
    _run(
        expire_stale_placeholders(
            dirty,
            True,
            recovery,
            read_ownership=_absent_reader,
            persist=FakePersist(),
            event_bus=bus,
            emit_receipt_orphans=lambda orphans: emitted_orphans.append(list(orphans)),
            emit_refund_rechecks=lambda candidates: emitted_rechecks.append(list(candidates)),
        )
    )
    assert emitted_orphans == [] and emitted_rechecks == []
    # 广播照发（recovery 不影响 canvas:updated）
    assert len(bus.emitted) == 1
    assert bus.emitted[0][0] == "canvas:updated"

    # recovery 没给：三条广播各自发生
    bus2 = FakeBus()
    _run(
        expire_stale_placeholders(
            dirty,
            True,
            None,
            read_ownership=_absent_reader,
            persist=FakePersist(),
            event_bus=bus2,
            emit_receipt_orphans=lambda orphans: emitted_orphans.append(list(orphans)),
            emit_refund_rechecks=lambda candidates: emitted_rechecks.append(list(candidates)),
        )
    )
    assert emitted_orphans == [[]]
    assert emitted_rechecks == [[]]


# ── sweep_stale_loading_slots_on_load ──────────────────────────────


def test_sweep_loading_无身份脏卡_判未知_STALE消息():
    dirty = _canvas([_node("img", "image", {"status": "loading", "createdAt": OLD})])
    persist = FakePersist()

    result = _run(
        sweep_stale_loading_slots_on_load(
            dirty, None, read_ownership=_absent_reader, persist=persist
        )
    )

    node_data = result["nodes"][0]["data"]
    assert node_data["status"] == "status_unknown"
    assert node_data["errorMessage"] == PLACEHOLDER_STALE_ERROR
    assert "retryPayload" not in node_data  # retryPayload 被剥掉
    assert "error" not in node_data
    assert len(persist.calls) == 1


def test_sweep_loading_有持久身份_UNKNOWN消息():
    dirty = _canvas(
        [_node("img", "image", {"status": "loading", "createdAt": OLD, "generationAttemptId": "a"})]
    )

    result = _run(
        sweep_stale_loading_slots_on_load(
            dirty, None, read_ownership=_absent_reader, persist=FakePersist()
        )
    )

    assert result["nodes"][0]["data"]["errorMessage"] == GENERATION_STATE_UNKNOWN_ERROR


def test_sweep_loading_宽限窗内不动():
    dirty = _canvas([_node("img", "image", {"status": "loading", "createdAt": RECENT})])
    persist = FakePersist()

    result = _run(
        sweep_stale_loading_slots_on_load(
            dirty, None, read_ownership=_absent_reader, persist=persist
        )
    )

    assert result is dirty  # 宽限窗内不动
    assert persist.calls == []


def test_sweep_loading_receipt对账_orphan进sink_节点不动():
    receipt = {"taskId": "t1", "backend": "b", "mediaType": "image", "submittedAt": 1000}
    dirty = _canvas(
        [_node("img", "image", {"status": "loading", "createdAt": OLD, "generationTaskReceipt": receipt})]
    )
    sink: list[Any] = []

    result = _run(
        sweep_stale_loading_slots_on_load(
            dirty, sink, read_ownership=_absent_reader, persist=FakePersist()
        )
    )

    assert result is dirty  # 收据孤儿进 sink → 节点不动
    assert len(sink) == 1
    assert sink[0]["nodeId"] == "img"
    assert sink[0]["receipt"]["taskId"] == "t1"


def test_sweep_loading_非媒体类型不动():
    dirty = _canvas([_node("t", "text", {"status": "loading", "createdAt": OLD})])

    result = _run(
        sweep_stale_loading_slots_on_load(
            dirty, None, read_ownership=_absent_reader, persist=FakePersist()
        )
    )

    assert result is dirty  # 非媒体类型 → 类型闸


# ── 所有权快照读取 ─────────────────────────────────────────────────


def _write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_队列根认STARDUST_DATA_DIR_缺位才落home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`default_generation_queue_root` 的两支：`STARDUST_DATA_DIR` trim 后非空 ⇒
    **它就是队列根**；否则 homedir 下拼 `STARDUST_ROOT_SEGMENTS`。

    Why 这一格非补不可：写侧（`src/engines/generation_ledger.py` 的
    `_resolve_queue_root_dir`）缺省**继承本函数**——只做后半支的话，将来用
    `STARDUST_DATA_DIR` 挪数据根，读写两侧会一起跑到 `~/StardustCanvas`（**一致地错**，
    比各认一个根更难查）。trim 与 `data_root` 同源。
    """
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, str(tmp_path / "data"))
    assert generation_sweep.default_generation_queue_root() == Path(tmp_path / "data")

    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, "  ")  # trim 之后是空串 ⇒ 当没配
    assert generation_sweep.default_generation_queue_root() == Path(
        Path.home(), *generation_sweep.STARDUST_ROOT_SEGMENTS
    )

    monkeypatch.delenv(STARDUST_DATA_DIR_ENV, raising=False)
    assert generation_sweep.default_generation_queue_root() == Path(
        Path.home(), *generation_sweep.STARDUST_ROOT_SEGMENTS
    )


def test_read_ownership_文件都不在_absent(tmp_path: Path):
    # 队列根也要钉进 tmp：不注入会落 `~/StardustCanvas`，家里有真文件就会误判。
    queue_root = tmp_path / "hub"
    active, queue = _run(
        read_generation_ownership_snapshots(
            workspace_base_dir=tmp_path, queue_root_dir=queue_root
        )
    )
    assert active.state == "absent"
    assert queue.state == "absent"


def test_read_ownership_active_完整记录_present(tmp_path: Path):
    _write(
        tmp_path / ".stardust" / "active-generations.json",
        json.dumps(
            {
                "schemaVersion": 2,
                "records": [
                    {
                        "schemaVersion": 2,
                        "id": "a1",
                        "mediaType": "image",
                        "backend": "b",
                        "taskId": "task-1",
                        "request": {"replace_node_id": "img"},
                        "placeholderId": "ph",
                        "generationAttemptId": "att-1",
                        "startedAt": 1,
                        "updatedAt": 2,
                        "attempts": 1,
                    }
                ],
            }
        ),
    )

    active, _ = _run(read_generation_ownership_snapshots(workspace_base_dir=tmp_path))

    assert active.state == "present"
    assert active.node_ids == {"img", "ph"}
    assert active.owners == [
        OwnerRecord(node_ids={"img", "ph"}, task_id="task-1", attempt_id="att-1")
    ]


def test_read_ownership_active_坏schema_unknown(tmp_path: Path):
    _write(tmp_path / ".stardust" / "active-generations.json", '{"schemaVersion": 1, "records": []}')

    active, _ = _run(read_generation_ownership_snapshots(workspace_base_dir=tmp_path))

    assert active.state == "unknown"


def test_read_ownership_active_坏记录_unknown(tmp_path: Path):
    _write(
        tmp_path / ".stardust" / "active-generations.json",
        json.dumps({"schemaVersion": 2, "records": [{"schemaVersion": 2}]}),
    )

    active, _ = _run(read_generation_ownership_snapshots(workspace_base_dir=tmp_path))

    assert active.state == "unknown"


def test_read_ownership_queue_死进程跳过(tmp_path: Path):
    queue_root = tmp_path / "hub"
    # 用本进程 spawn 的短命子进程拿一个**确定死亡**的 pid。判死走产品同源
    # `process_status`（Windows 走 kernel32 GetExitCodeProcess），不用 `os.kill(pid, 0)`：
    # Windows 上 signal 0 == CTRL_C_EVENT，对已退出的 pid 也会返回「成功」
    # （P-74；死 pid 同样判活）。
    # ⚠️ 读快照之前**不关** Popen 句柄：Windows 进程对象要等最后一个句柄关闭才释放，
    # 句柄在 ⇒ pid 不会被系统复用，判定窗口内「死」是确定的。
    import subprocess
    import sys

    probe = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = probe.pid
    try:
        probe.wait()
        assert process_status(dead_pid) == PROCESS_STATUS_DEAD
        _write(
            queue_root / ".stardust" / "generation-queue.json",
            json.dumps(
                {
                    "schemaVersion": 1,
                    "records": [
                        {
                            "id": "q1",
                            "model": "m",
                            "backend": "b",
                            "mediaType": "image",
                            "source": "canvas",
                            "status": "queued",
                            "placeholderId": "ph",
                            "enqueuedAt": 1,
                            "updatedAt": 2,
                            "processId": dead_pid,
                        }
                    ],
                }
            ),
        )

        _, queue = _run(
            read_generation_ownership_snapshots(
                workspace_base_dir=tmp_path, queue_root_dir=queue_root
            )
        )

        assert queue.state == "present"
        assert queue.node_ids == set()  # 死进程的记录被跳过
    finally:
        probe._handle.Close()


def test_read_ownership_queue_本进程记录算拥有(tmp_path: Path):
    queue_root = tmp_path / "hub"
    # ⚠️ 认领了节点 id 的记录必须带 workspaceDir——否则整份快照判 unknown
    # （有节点 id 但 workspaceDir 缺失或为空）。
    _write(
        queue_root / ".stardust" / "generation-queue.json",
        json.dumps(
            {
                "schemaVersion": 1,
                "records": [
                    {
                        "id": "q1",
                        "model": "m",
                        "backend": "b",
                        "mediaType": "image",
                        "source": "canvas",
                        "status": "queued",
                        "placeholderId": "ph",
                        "workspaceDir": str(tmp_path),
                        "enqueuedAt": 1,
                        "updatedAt": 2,
                        "processId": os.getpid(),
                    }
                ],
            }
        ),
    )

    _, queue = _run(
        read_generation_ownership_snapshots(
            workspace_base_dir=tmp_path, queue_root_dir=queue_root
        )
    )

    assert queue.node_ids == {"ph"}  # processId 等于本进程 → 直接算


def test_read_ownership_queue_别的工作区记录跳过(tmp_path: Path):
    queue_root = tmp_path / "hub"
    _write(
        queue_root / ".stardust" / "generation-queue.json",
        json.dumps(
            {
                "schemaVersion": 1,
                "records": [
                    {
                        "id": "q1",
                        "model": "m",
                        "backend": "b",
                        "mediaType": "image",
                        "source": "canvas",
                        "status": "queued",
                        "placeholderId": "ph",
                        "workspaceDir": str(tmp_path / "别的workspace"),
                        "enqueuedAt": 1,
                        "updatedAt": 2,
                        "processId": os.getpid(),
                    }
                ],
            }
        ),
    )

    _, queue = _run(
        read_generation_ownership_snapshots(
            workspace_base_dir=tmp_path, queue_root_dir=queue_root
        )
    )

    assert queue.node_ids == set()  # workspaceDir 不匹配 → 跳过


# ── P-74：读侧判活不许调 os.kill（Windows）──────────────────────────


@pytest.mark.skipif(sys.platform != "win32", reason="P-74 的 Windows 分支专属")
def test_Windows读侧判活不调os_kill_且本进程判活(os_kill_tripwire: Any) -> None:
    """★ 真断言（tripwire，不是静态检查）：共享判活若退回 `os.kill(pid, 0)`，
    这里当场 `AssertionError`；`kill_calls` 必须为空。

    Why 读侧也要钉：`read_active_generation_ownership` /
    `read_generation_queue_ownership` 会跳过死 pid；早期实现在这里对**活 pid** 调
    `os.kill(pid, 0)`，Windows 上 signal 0 == CTRL_C_EVENT（P-74 第二处）。
    """
    assert generation_sweep._is_process_alive(os.getpid()) is True
    assert os_kill_tripwire.kill_calls == []


def test_读侧两态映射_只有dead判死(monkeypatch: pytest.MonkeyPatch) -> None:
    """P-74 读侧方向：alive／unknown 判活，只有 dead 才跳过。

    Why：读侧用它决定是否跳过某条记录；把「问不出死活」当死会误跳过活进程的
    记录，方向反了。锁侧同一方向（unknown 不打破）。
    """
    from canvas.process_status import (
        PROCESS_STATUS_ALIVE,
        PROCESS_STATUS_DEAD,
        PROCESS_STATUS_UNKNOWN,
    )

    for status, expected in (
        (PROCESS_STATUS_ALIVE, True),
        (PROCESS_STATUS_UNKNOWN, True),
        (PROCESS_STATUS_DEAD, False),
    ):
        monkeypatch.setattr(generation_sweep, "process_status", lambda _pid, s=status: s)
        assert generation_sweep._is_process_alive(12345) is expected


# ── 工厂：接线形状（src/canvas/service.py 读路径调用）──────────────


def test_build_hooks_三步签名对齐_且闭包接管宿主():
    persist = FakePersist()
    hooks = build_generation_closure_hooks(
        workspace_dir="C:/ws", persist=persist, event_bus=FakeBus()
    )

    dirty = _canvas(
        [
            _node("ph", "placeholder", {"status": "generating", "createdAt": OLD}),
            _node("img", "image", {"status": "loading", "createdAt": OLD}),
            _node("n", "image", {"status": "status_unknown", "errorMessage": "media-prepare: x"}),
        ]
    )
    recovery: dict[str, list[Any]] = {
        "receiptOrphans": [],
        "refundRechecks": [],
        "legacyTerminalCandidates": [],
    }

    canvas = _run(hooks.expire_stale_placeholders(dirty, True, recovery))
    canvas = _run(hooks.sweep_stale_loading_slots_on_load(canvas, recovery["receiptOrphans"]))
    canvas = _run(hooks.heal_deterministic_rejection_cards_on_load(canvas))

    by_id = {node["id"]: node for node in canvas["nodes"]}
    assert by_id["ph"]["data"]["status"] == "status_unknown"
    assert by_id["ph"]["data"]["errorMessage"] == PLACEHOLDER_STALE_ERROR
    assert by_id["img"]["data"]["status"] == "status_unknown"
    assert by_id["n"]["data"]["status"] == "error"
    # 三步各自写盘（改了才写）：heal 命中 1 张、expire 命中 1 张、sweep 命中 1 张
    assert len(persist.calls) == 3


# ── `matches_generation_refund_fence` ────────────────────────────────
#
# 这里钉关键几格：假值早退、attempt 比对、收据比对、`node=None` 抛 TypeError。


def _fence_node(data: Any) -> dict[str, Any]:
    return {"id": "n", "type": "image", "data": data}


def test_退款栅_fence_没给值就早退真():
    """fence 缺失，或 fence 的 `generationAttemptId` 与 `taskId` 都为空 ⇒ 早退回真。

    `null` / 空对象 / 两个空串 / 显式 `null` / 非对象（`5` / `"x"`）**全为真**；
    `fence: []` 也是真（空数组是真值，所以它不走早退那一格，但两个字段
    取不到 → 末了仍回真）。
    """
    node = _fence_node({"status": "error", "generationAttemptId": "att-1"})
    for fence in (None, {}, {"generationAttemptId": "", "taskId": ""}, {"generationAttemptId": None}, 5, "x", []):
        assert generation_sweep.matches_generation_refund_fence(node, fence) is True, fence


def test_退款栅_attempt_对不上就是假():
    """节点自己的 `data.generationAttemptId` **非空串且不同** → 立刻假。"""
    node = _fence_node({"status": "error", "generationAttemptId": "att-1"})
    assert generation_sweep.matches_generation_refund_fence(node, {"generationAttemptId": "att-1"}) is True
    assert generation_sweep.matches_generation_refund_fence(node, {"generationAttemptId": "att-2"}) is False


def test_退款栅_收据那一支():
    """收据在 → 拿 `receipt.taskId` 比；收据不在 → 要 `fence.taskId` 也拿不出来才假。

    三条判据的期望行为：

    | 节点 | fence | 结果 |
    |---|---|---|
    | 有 receipt（`task-9`）、无自己的 attemptId | `{"generationAttemptId": "att-1"}` | **假**（收据没有 attemptId、fence 也没有 taskId） |
    | 有 receipt（`task-9`）、无自己的 attemptId | `{"taskId": "task-9"}` | **真** |
    | 有 receipt（`task-9`）、无自己的 attemptId | `{"taskId": "task-1"}` | **假** |
    | 无 receipt、无 attemptId | `{"taskId": "task-9"}` | **假** |
    """
    receipt = {"taskId": "task-9", "backend": "backend-x", "mediaType": "image", "submittedAt": 1000}
    node = _fence_node({"status": "error", "generationTaskReceipt": receipt})
    assert generation_sweep.matches_generation_refund_fence(node, {"generationAttemptId": "att-1"}) is False
    assert generation_sweep.matches_generation_refund_fence(node, {"taskId": "task-9"}) is True
    assert generation_sweep.matches_generation_refund_fence(node, {"taskId": "task-1"}) is False
    bare = _fence_node({"status": "error"})
    assert generation_sweep.matches_generation_refund_fence(bare, {"taskId": "task-9"}) is False


def test_退款栅_node_是_null_时抛TypeError():
    """`node.data` 是**裸成员访问**——`node` 为 `None` 时抛 TypeError。

    本侧照抛（与 `read_placeholder_started_at_ms` 同一条处置）。⚠️ 顺序：
    fence 缺失的早退在它前面，所以 `node=None` + `fence=None` **不抛**、回真。
    """
    with pytest.raises(TypeError):
        generation_sweep.matches_generation_refund_fence(None, {"generationAttemptId": "att-1"})
    assert generation_sweep.matches_generation_refund_fence(None, None) is True

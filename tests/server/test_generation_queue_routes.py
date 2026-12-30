"""A5 三条路由的线上契约：队列汇总（200）＋两条取消（201 ＋ 201）。

## 期望值怎么定

每条期望值都能在实现处复查：路由与汇总/显示名解析在
`src/server/routers/generation_queue.py`（`generation_queue_summary_route`、
`summarize_queue_records`、`resolve_model_display_name`、
`generation_queue_cancel_route`、`mark_generation_queue_paused`、
`cancel_canvas_generation_route`）；账本落盘/读侧判据在
`src/engines/generation_ledger.py`（`is_queue_file_record`、`read_queue_records`、
`collect_cancellation_records`、`begin_cancellation`、`finish_cancellation`）；
显示名名册在 `src/canvas/model_registries.py` 的 `MODEL_REGISTRIES`。用例跑的是
**真件**（真路由、真账本、真画布落盘），不是手算的副本。

## 夹具与接线

`app.include_router(...)` 在夹具里显式再装一次本包 router。`create_app`
（`src/server/app.py` 的 `create_app`）本身也注册了同一条
`generation_queue_router`；同一 router 注册两次不改变路由匹配（同路径按注册序
取先到的那条）。被测的三条处理函数、账本、画布落盘全是真件；夹具只加这一行
`include_router`。

云端的 `interrupt` 是**外部边界**：E-11 的用例把它换成假的（`FakeInterrupt`），
只记调用与"抛不抛"——真的出网会打真 ComfyUI，单测不连网。
"""

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.generation_sweep import (
    ACTIVE_GENERATIONS_FILE,
    GENERATION_QUEUE_DIR,
    GENERATION_QUEUE_FILE,
)
from engines.generation_ledger import is_queue_file_record
from server.app import create_app
from server.routers.generation_queue import (
    router as generation_queue_router,
    resolve_model_display_name,
)

# 队列根的覆写环境变量（`generation_sweep.default_generation_queue_root`）：
# 缺省是 `~/StardustCanvas`——用例必须把它指进 tmp，否则会写**真机**那份全局队列表。
QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"

SUMMARY_KEYS = ["queued", "running", "total", "updatedAt", "items"]
ITEM_KEYS = ["model", "mediaType", "source", "queued", "running", "total"]


# ── 夹具 ────────────────────────────────────────────────────────────


@pytest.fixture
def queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """这一条 `setenv` 必须在 `create_app` **之前**跑：账本的两个根是建 app 时算的。"""
    root = tmp_path / "hub"
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(root))
    return root


@pytest.fixture
def workspace_dir(tmp_path: Path) -> Path:
    """`Canvas.workspace_dir` ＝ 画布文件的父目录（`src/canvas/service.py` 的 `Canvas.workspace_dir`）。"""
    return tmp_path


@pytest.fixture
def client(tmp_path: Path, queue_root: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    # 本包 router 在 `create_app` 里已注册；这里再装一次同一 router。
    app.include_router(generation_queue_router)
    with TestClient(app) as test_client:
        yield test_client


# ── 落盘夹具：直接写两份账本 ────────────────────────────────────────


def queue_file(queue_root: Path) -> Path:
    return queue_root / GENERATION_QUEUE_DIR / GENERATION_QUEUE_FILE


def active_file(workspace_dir: Path) -> Path:
    return workspace_dir / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE


def write_queue(queue_root: Path, records: list[dict[str, Any]]) -> Path:
    path = queue_file(queue_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schemaVersion": 1, "records": records}), encoding="utf-8"
    )
    return path


def read_queue(queue_root: Path) -> list[dict[str, Any]]:
    return json.loads(queue_file(queue_root).read_text(encoding="utf-8"))["records"]


def write_active(
    workspace_dir: Path, records: list[dict[str, Any]], *, schema_version: int = 2
) -> Path:
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schemaVersion": schema_version,
                "records": records,
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            }
        ),
        encoding="utf-8",
    )
    return path


def read_active(workspace_dir: Path) -> list[dict[str, Any]]:
    return json.loads(active_file(workspace_dir).read_text(encoding="utf-8"))["records"]


def queue_record(
    *,
    workspace_dir: Path,
    record_id: str = "q-1",
    model: str = "MiniMax-H3",
    backend: str = "minimax_v3",
    media_type: str = "video",
    source: str = "canvas_group",
    status: str = "running",
    node_id: str | None = "n1",
    enqueued_at: int = 1_700_000_000_000,
    updated_at: int = 1_700_000_000_001,
) -> dict[str, Any]:
    """一条**合读侧判据**的队列记录（`is_queue_ownership_record`）。

    `workspaceDir` 恒给（等于工作区根）：读侧对"有节点 id 却没工作区"的记录判整份
    unknown（`src/canvas/generation_sweep.py` 的 `read_generation_queue_ownership`）
    ——那会让 E-10 的写盘被 `_assert_writable` 拒掉。
    """
    record: dict[str, Any] = {
        "id": record_id,
        "model": model,
        "backend": backend,
        "mediaType": media_type,
        "source": source,
        "workspaceDir": os.path.abspath(os.fspath(workspace_dir)),
        "status": status,
        "enqueuedAt": enqueued_at,
        "updatedAt": updated_at,
        "processId": os.getpid(),
    }
    if node_id is not None:
        record["replaceNodeId"] = node_id
    return record


def active_record(
    *,
    workspace_dir: Path,
    task_id: str = "p-1",
    media_type: str = "video",
    backend: str = "minimax_v3",
    node_id: str = "n1",
    updated_at: int = 1_700_000_000_000,
    with_tombstone: bool = False,
) -> dict[str, Any]:
    """一条**合读侧判据**的在途记录（`is_active_ownership_record`）。"""
    record: dict[str, Any] = {
        "schemaVersion": 2,
        "id": f"{media_type}:{task_id}",
        "mediaType": media_type,
        "backend": backend,
        "taskId": task_id,
        "request": {"replace_node_id": node_id},
        "startedAt": 1_699_999_999_000,
        "updatedAt": updated_at,
        "attempts": 0,
        "recoveryPhase": "cloud_pending",
    }
    if with_tombstone:
        record["cancelRequestedAt"] = 1_700_000_000_500
    return record


def seed_canvas(client: TestClient, canvas: dict[str, Any]) -> None:
    # 整份保存要带回版本凭证：缺凭证一律拒。
    version = client.get("/api/canvas").headers["x-stardust-canvas-version"]
    response = client.post(
        "/api/canvas", json=canvas, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, response.text


def write_canvas_file(workspace_dir: Path, canvas: dict[str, Any]) -> Path:
    """直接写权威画布文件（`{"version","mode","nodes","edges"}`，形状见 `tests/server/test_app.py` 的 `_canvas`）。

    Why 有些用例必须走这一格、不能走 `POST /api/canvas`：那条是**渲染端**写，
    `replace_canvas` 会对它跑 `src/canvas/shrink_guard.py` 的 `sanitize_server_owner_data`
    ——磁盘上还没有的**服务端拥有字段**（`retryPayload` / `cloudTaskId` / 退款三键…）
    会被**当场摘掉**（`data.pop(key, None)`，见 `_copy_or_drop`）。要验"打 `queue_paused` 时
    把它们清掉"，盘上得先有它们。
    """
    path = workspace_dir / "canvas.json"
    path.write_text(json.dumps(canvas, ensure_ascii=False), encoding="utf-8")
    return path


def canvas_of(client: TestClient) -> dict[str, Any]:
    response = client.get("/api/canvas")
    assert response.status_code == 200, response.text
    return response.json()


def node_data(client: TestClient, node_id: str) -> dict[str, Any]:
    for node in canvas_of(client)["nodes"]:
        if node["id"] == node_id:
            return node.get("data") or {}
    raise AssertionError(f"画布上没有这个节点：{node_id}")


def now_ms() -> int:
    return time.time_ns() // 1_000_000


# ══════════════════════════════════════════════════════════════════
# E-09 · GET /api/generation-queue/summary（200）
# ══════════════════════════════════════════════════════════════════


def test_汇总_空队列_200与零值空清单(client: TestClient):
    """队列表**不存在**也回 200 空摘要（不是 404）。

    读侧 `GenerationLedger.read_queue_records`（`src/engines/generation_ledger.py`）
    对不存在的文件直接回空表、不抛（先查存在性再读，不产生日志）⇒ 汇总面数一份空 records。
    """
    response = client.get("/api/generation-queue/summary")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == SUMMARY_KEYS, "键序按响应常量表"
    assert body["queued"] == 0
    assert body["running"] == 0
    assert body["total"] == 0
    assert body["items"] == []
    # `updatedAt` 取服务端当刻（`_now_ms`），不是数据时间。
    assert isinstance(body["updatedAt"], int)
    assert abs(body["updatedAt"] - now_ms()) < 10_000


def test_汇总_分组计数与逐字段(client: TestClient, queue_root: Path, workspace_dir: Path):
    """分组键 `${model}\\0${mediaType}\\0${source}`、组内两个计数、顶层两计数。

    `src/server/routers/generation_queue.py` 的 `summarize_queue_records`：分组键由
    `GROUP_KEY_SEPARATOR` 连接三个字段；`status == "queued"` 顶层与组内各加一；
    `status == "running"` 同理；组内 `total` 逐条 `+= 1`；顶层
    `total = queued + running`；出网形状 `{queued, running, total, updatedAt, items}`。

    ★ 分组键用 **raw `model_id`**、`items[].model` 用**显示名**（显示名只影响展示，
    不影响分组）。
    """
    write_queue(
        queue_root,
        [
            queue_record(workspace_dir=workspace_dir, record_id="q-1", node_id="n1"),
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-2",
                status="queued",
                node_id="n2",
            ),
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-3",
                model="kling-video-o1",
                backend="kling",
                source="canvas",
                node_id="n3",
            ),
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-4",
                model="gpt-image-2",
                backend="openai",
                media_type="image",
                source="agent",
                node_id="n4",
            ),
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-5",
                model="no-such-model",
                backend="acme",
                source="unknown",
                node_id="n5",
            ),
        ],
    )

    body = client.get("/api/generation-queue/summary").json()

    assert list(body.keys()) == SUMMARY_KEYS
    assert body["queued"] == 1
    assert body["running"] == 4
    assert body["total"] == 5
    for item in body["items"]:
        assert list(item.keys()) == ITEM_KEYS, "每个 item 的键序按响应常量表"
    assert body["items"] == [
        {
            "model": "GPT Image 2",  # `gpt-image-2` 在 image 名册里的 `name`
            "mediaType": "image",
            "source": "agent",
            "queued": 0,
            "running": 1,
            "total": 1,
        },
        {
            "model": "Kling O1",  # `kling-video-o1`
            "mediaType": "video",
            "source": "canvas",
            "queued": 0,
            "running": 1,
            "total": 1,
        },
        {
            # 两条同一组：raw id 都是 MiniMax-H3
            "model": "MiniMax H3",
            "mediaType": "video",
            "source": "canvas_group",
            "queued": 1,
            "running": 1,
            "total": 2,
        },
        {
            # 名册里没有的名字：退回 raw id（`resolve_model_display_name` 的兜底）
            "model": "no-such-model",
            "mediaType": "video",
            "source": "unknown",
            "queued": 0,
            "running": 1,
            "total": 1,
        },
    ]


def test_汇总_不合判据的记录被丢掉_合判据的照算(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """`read_queue_records` 是**逐条过滤**，不是整份丢弃：不合判据的那几条丢掉、
    其余照算。

    ★ 判据是 `is_queue_file_record`，**不是**读侧那支 `is_queue_ownership_record`
    （`src/canvas/generation_sweep.py`）——两者的分界见下一条用例。

    ⚠️ `processId: 0` 这一格：`is_queue_file_record` 只要求数值类型 ⇒ **收**（负数、
    小数、`NaN` 都收）；汇总前的 `prune_unavailable_queue_records`
    （`src/server/routers/generation_queue.py`，经 `_queue_record_process_is_live`）
    按"非正整数 / 问不出死活"判死并剪掉 ⇒ 这一格**不再计数**。
    """
    write_queue(
        queue_root,
        [
            queue_record(workspace_dir=workspace_dir, record_id="q-1"),
            # 判据外：媒体类型不认识（`is_queue_file_record` 只收 image/video/audio）
            queue_record(workspace_dir=workspace_dir, record_id="q-2", media_type="text"),
            # 判据外：状态不认识（只收 queued/running）
            queue_record(workspace_dir=workspace_dir, record_id="q-3", status="done"),
            # 合判据（数值类型都收）——靠汇总前的剪枝丢掉
            {**queue_record(workspace_dir=workspace_dir, record_id="q-4"), "processId": 0},
        ],
    )

    body = client.get("/api/generation-queue/summary").json()
    assert (body["queued"], body["running"], body["total"]) == (0, 1, 1)
    assert len(body["items"]) == 1


def test_队列文件判据_是isRecord8_不是读侧那支(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """★ E-09 的过滤器用**队列表判据**（`is_queue_file_record`），不是读侧
    `is_queue_ownership_record`。

    | 格 | `is_queue_file_record` | `is_queue_ownership_record` |
    |---|---|---|
    | `id`／`model`／`backend` 是**空串** | **收**（只要求字符串类型） | 丢（要求非空） |
    | `workspaceDir: ""` | **收**（它根本不看这一格） | 丢（"给了就必须非空"） |
    | `placeholderId: ""`／`replaceNodeId: ""` | **收**（不看） | 丢 |
    | `canvasTarget` 不合形状 | **收**（不看） | 丢 |

    这一条走**真路由**：四种"读侧会丢、队列判据会收"的记录一起喂给 E-09，看它是**全数**
    还是全丢。
    """
    write_queue(
        queue_root,
        [
            queue_record(workspace_dir=workspace_dir, record_id="", node_id=None),
            {**queue_record(workspace_dir=workspace_dir, record_id="q-b"), "workspaceDir": ""},
            {**queue_record(workspace_dir=workspace_dir, record_id="q-c"), "placeholderId": ""},
            {
                **queue_record(workspace_dir=workspace_dir, record_id="q-d"),
                "canvasTarget": {"kind": "nope"},
            },
        ],
    )

    body = client.get("/api/generation-queue/summary").json()
    assert (body["queued"], body["running"], body["total"]) == (0, 4, 4)
    assert len(body["items"]) == 1


# ── E-09 的过滤器本体（`is_queue_file_record`，逐格）──────────────────


def _record8(**overrides: Any) -> dict[str, Any]:
    """一条最小合 `is_queue_file_record` 的记录（**记录形状**，不落盘）。"""
    record: dict[str, Any] = {
        "id": "q-1",
        "model": "MiniMax-H3",
        "backend": "minimax_v3",
        "mediaType": "video",
        "source": "canvas_group",
        "status": "running",
        "enqueuedAt": 1,
        "updatedAt": 2,
        "processId": 3,
    }
    record.update(overrides)
    return record


@pytest.mark.parametrize(
    ("overrides", "accepted"),
    [
        ({}, True),
        # 只要求字符串类型（空串也收；读侧那支要求非空——这是两支的分界）
        ({"id": ""}, True),
        ({"model": ""}, True),
        ({"backend": ""}, True),
        # 它**根本不看**的格子：给什么都不影响
        ({"workspaceDir": ""}, True),
        ({"placeholderId": ""}, True),
        ({"replaceNodeId": ""}, True),
        ({"canvasTarget": {"kind": "nope"}}, True),
        ({"canvasTarget": None}, True),
        # 只要求数值类型：0／小数／`NaN` 都算数（有限性那道闸在剪枝那一侧）
        ({"processId": 0}, True),
        ({"processId": 1.5}, True),
        ({"enqueuedAt": float("nan")}, True),
        ({"status": "queued"}, True),
        # 下面这些是不收的（`source` / `status` 是白名单，不是"随便一个字符串"）
        ({"id": 1}, False),
        ({"model": None}, False),
        ({"backend": True}, False),
        ({"mediaType": "text"}, False),
        ({"mediaType": None}, False),
        ({"source": "other"}, False),
        ({"status": "done"}, False),
        ({"enqueuedAt": "1"}, False),
        ({"updatedAt": True}, False),
        ({"processId": "3"}, False),
    ],
)
def test_isRecord8_逐格(overrides: dict[str, Any], accepted: bool):
    assert is_queue_file_record(_record8(**overrides)) is accepted


@pytest.mark.parametrize(
    "missing",
    ["id", "model", "backend", "mediaType", "source", "status", "enqueuedAt", "updatedAt", "processId"],
)
def test_isRecord8_缺任何一个必填键都不收(missing: str):
    """缺任何一个必填键都不收：缺键取到的既不是字符串也不是数值。"""
    record = _record8()
    record.pop(missing)
    assert not is_queue_file_record(record)


@pytest.mark.parametrize("value", [None, "", 0, True, [], "x", 1.5])
def test_isRecord8_非对象一律不收(value: Any):
    assert not is_queue_file_record(value)


def test_汇总_坏文件按空队列处理(client: TestClient, queue_root: Path, workspace_dir: Path):
    """解析错也按空队列处理（`read_queue_records` 的 `except (OSError, ValueError)`
    分支，`src/engines/generation_ledger.py`）——**不报错**（与读侧 ownership 的
    unknown 是两种处置）。
    """
    path = queue_file(queue_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ 这不是 JSON", encoding="utf-8")

    response = client.get("/api/generation-queue/summary")
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_汇总_裸常量字面量_按解析失败当空队列(
    client: TestClient, queue_root: Path, workspace_dir: Path, constant: str
):
    """★ 文件级那一格：`NaN` / `Infinity` / `-Infinity` **裸字面量** ⇒ **一条都不数**。

    这三个字面量不在 JSON 规格里 ⇒ 应当按解析失败处置。Python 的 `json.loads`
    **默认吃**它们（`parse_constant` 的缺省行为）；`read_queue_records`
    （`src/engines/generation_ledger.py`）显式挂了 `parse_constant=_reject_json_constant`
    ⇒ 抛 `ValueError`，落到既有的 `except (OSError, ValueError)` 分支 ⇒ 空摘要。
    ⚠️ **出口是空摘要、不是 500**：那一支就一句 warn ＋ `return []`。

    ⚠️ 与逐格参数化用例里 `({"enqueuedAt": float("nan")}, True)` 那一格**不矛盾**：
    那一条量的是**值级**（`is_queue_file_record` 只要求数值类型 ⇒ 收）；这一条量的是
    **文件级**（整份文件在**解析**那一步就死了，根本走不到判据）。两句话各自成立。
    """
    value = float(constant)
    path = write_queue(
        queue_root,
        [
            {
                **queue_record(workspace_dir=workspace_dir, record_id="q-1"),
                "enqueuedAt": value,
            }
        ],
    )
    raw = path.read_text(encoding="utf-8")
    assert constant in raw, "夹具得真把**裸字面量**写进文件，不是写成字符串"

    response = client.get("/api/generation-queue/summary")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["items"] == []
    assert (body["queued"], body["running"], body["total"]) == (0, 0, 0)


def test_汇总_信封不对也按空队列处理(client: TestClient, queue_root: Path):
    path = queue_file(queue_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 1, "records": "nope"}), encoding="utf-8")

    assert client.get("/api/generation-queue/summary").json()["items"] == []


def test_汇总_排序按码点序_与localeCompare差在大小写上(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """三级排序 model → mediaType → source，字符串按**码点序**。

    本实现用 Python 的 `str` 比较（`summarize_queue_records` 的排序键），与语言相关的
    排序**真的会分岔**：`"Kling O1"` 对 `"alpha-model"`，码点序 `K`(0x4B) < `a`(0x61)
    ⇒ `Kling O1` 在前；按基字母比较（`alpha` < `kling`）⇒ `alpha-model` 在前。
    这里钉的是**码点序**那一支。
    """
    write_queue(
        queue_root,
        [
            # 名册里有名字（video/kling）→ 显示名 `Kling O1`
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-1",
                model="kling-video-o1",
                backend="kling",
                node_id="n1",
            ),
            # 名册里没有 → 退回 raw id（小写开头）
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-2",
                model="alpha-model",
                backend="acme",
                node_id="n2",
            ),
        ],
    )

    models = [item["model"] for item in client.get("/api/generation-queue/summary").json()["items"]]
    assert models == ["Kling O1", "alpha-model"]


# ── P-344：读侧剪枝（`prune_unavailable_queue_records`，只读）──
#
# 三组判据分开钉：①**已完成/僵尸票不再算「生成中」**；
# ②**一个组不再记成「生成 2 合计 2」**；③画布目标终态（失败/暂停）不再算。
# 共同前提：`generation_queue_summary_route` 先跑 `read_queue_records`，再交给
# `prune_unavailable_queue_records` 剪两类记录，最后才计数。


def test_汇总_P344_僵尸票不再算生成中_活票照算(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """① 完成后再也收不了口的僵尸 `running` 票（死进程）不得计入「生成中」。

    死进程留下的 `running` 票不会自己消失；不剪的话，面板会把一个早已结束的任务一直记成「生成中」。
    汇总前的 `prune_unavailable_queue_records` 按 `_queue_record_process_is_live`
    丢掉死进程的记录（判据：`processId` 必须是正整数，且本进程或确认存活）——
    这里钉：`processId: 0` 不入计数，活进程那条照算。
    """
    write_queue(
        queue_root,
        [
            # 活进程（pytest 本进程）＋ 节点状态可读 ⇒ 照算「生成中」
            queue_record(workspace_dir=workspace_dir, record_id="q-live", node_id="n-live"),
            # 僵尸票：processId 不是正整数 ⇒ `_queue_record_process_is_live` 判死
            {**queue_record(workspace_dir=workspace_dir, record_id="q-stale", node_id="n-stale"), "processId": 0},
            # 另一条僵尸：整数值的浮点（0.0）也按 0 处理
            {**queue_record(workspace_dir=workspace_dir, record_id="q-stale-2", node_id="n-stale-2"), "processId": 0.0},
        ],
    )

    body = client.get("/api/generation-queue/summary").json()
    assert (body["queued"], body["running"], body["total"]) == (0, 1, 1)


def test_汇总_P344_单组两条记录其中一条是僵尸_不再记成生成2合计2(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """② 同一个组（同 model/mediaType/source）里一条活票 ＋ 一条僵尸票：

    同一组的死票若照算，组内会变成「生成 2 合计 2」而总组数只有 1（P-344）。
    剪掉僵尸票后，这一组应当是「生成 1 合计 1」——组数仍是 1（同一条活票）。
    """
    write_queue(
        queue_root,
        [
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-live",
                model="MiniMax-H3",
                media_type="video",
                source="canvas_group",
                node_id="n-live",
            ),
            {
                **queue_record(
                    workspace_dir=workspace_dir,
                    record_id="q-stale",
                    model="MiniMax-H3",
                    media_type="video",
                    source="canvas_group",
                    node_id="n-stale",
                ),
                "processId": 0,
            },
        ],
    )

    body = client.get("/api/generation-queue/summary").json()
    assert (body["queued"], body["running"], body["total"]) == (0, 1, 1)
    assert body["items"] == [
        {
            "model": "MiniMax H3",
            "mediaType": "video",
            "source": "canvas_group",
            "queued": 0,
            "running": 1,
            "total": 1,
        }
    ]


def test_汇总_P344_画布目标已终态_失败或暂停不再算生成中(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """③ 画布节点已经 `error` / `queue_paused` 的记录不再算「在跑」。

    `_record_target_is_terminal` 的两条判据：目标节点至少命中一个，且**命中的都**在
    `TERMINAL_CANVAS_QUEUE_STATUSES = {"error","queue_paused"}`
    （`src/server/routers/generation_queue.py`）。只命中一部分不是终态 ⇒ 保记录。
    """
    write_canvas_file(
        workspace_dir,
        {
            "version": 1,
            "mode": "light",
            "nodes": [
                {"id": "n-error", "type": "video", "data": {"status": "error"}},
                {"id": "n-paused", "type": "video", "data": {"status": "queue_paused"}},
                {"id": "n-running", "type": "video", "data": {"status": "generating"}},
                {"id": "n-idle", "type": "video", "data": {}},
            ],
            "edges": [],
        },
    )
    write_queue(
        queue_root,
        [
            queue_record(workspace_dir=workspace_dir, record_id="q-error", node_id="n-error"),
            queue_record(workspace_dir=workspace_dir, record_id="q-paused", node_id="n-paused"),
            queue_record(workspace_dir=workspace_dir, record_id="q-running", node_id="n-running"),
            queue_record(workspace_dir=workspace_dir, record_id="q-idle", node_id="n-idle"),
        ],
    )

    body = client.get("/api/generation-queue/summary").json()
    # 终态两条被剪；`generating` 与没有 status 的两条照算（判据只认 error/queue_paused）。
    assert (body["queued"], body["running"], body["total"]) == (0, 2, 2)


@pytest.mark.parametrize(
    "canvas_payload",
    [
        "{ not json".encode("utf-8"),
        # 非 UTF-8 字节（`read_text` 抛 `UnicodeDecodeError`）：同样算"判不了"
        b"\xff\xfe\x00not-utf8",
    ],
    ids=["bad-json", "bad-encoding"],
)
def test_汇总_P344_画布读不出来_不剪记录(
    client: TestClient, queue_root: Path, workspace_dir: Path, canvas_payload: bytes
):
    """安全方向：读不到 `canvas.json`（坏 JSON / 坏编码）⇒ **判不了，保记录**。

    `_read_canvas_status_map` 读不出来一律回 `None`，`_record_target_is_terminal`
    据此判不了 ⇒ `False`（保记录）——拿"读不到"当"已终态"去剪，会把活任务从面板上抹掉。
    """
    write_queue(
        queue_root,
        [
            queue_record(workspace_dir=workspace_dir, record_id="q-1", node_id="n1"),
            queue_record(
                workspace_dir=workspace_dir, record_id="q-2", node_id="n2",
                model="kling-video-o1", backend="kling", source="canvas",
            ),
        ],
    )
    canvas_path = workspace_dir / "canvas.json"
    canvas_path.write_bytes(canvas_payload)

    body = client.get("/api/generation-queue/summary").json()
    assert (body["queued"], body["running"], body["total"]) == (0, 2, 2)


def test_汇总_P344_多组计数_各组只数活记录(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """多组计数：两组各自的僵尸票都被剪掉，组内计数与顶层计数一致。"""
    write_queue(
        queue_root,
        [
            # 组 A：1 活 1 僵尸
            queue_record(workspace_dir=workspace_dir, record_id="a-live", node_id="na1"),
            {**queue_record(workspace_dir=workspace_dir, record_id="a-stale", node_id="na2"), "processId": 0},
            # 组 B：1 排队 1 僵尸
            queue_record(
                workspace_dir=workspace_dir, record_id="b-queued", node_id="nb1",
                media_type="image", model="gpt-image-2", backend="openai", source="agent",
                status="queued",
            ),
            {
                **queue_record(
                    workspace_dir=workspace_dir, record_id="b-stale", node_id="nb2",
                    media_type="image", model="gpt-image-2", backend="openai", source="agent",
                ),
                "processId": 0,
            },
        ],
    )

    body = client.get("/api/generation-queue/summary").json()
    assert (body["queued"], body["running"], body["total"]) == (1, 1, 2)
    assert [(item["model"], item["queued"], item["running"], item["total"]) for item in body["items"]] == [
        ("GPT Image 2", 1, 0, 1),
        ("MiniMax H3", 0, 1, 1),
    ]


# ── E-09 的显示名解析（纯函数）──────────────────────────────────────


@pytest.mark.parametrize(
    ("backend", "model_id", "media_type", "expected"),
    [
        # id 命中（`_matches_model_id` 的 `entry["id"]` 键）
        ("minimax_v3", "MiniMax-H3", "video", "MiniMax H3"),
        # `model_name` 命中
        ("kling", "kling-v3-omni", "video", "Kling 3.0 Omni"),
        # `publicToken` 命中（`gpt-image-2` 的 publicToken 是 `gpt_image_2`）
        ("openai", "gpt_image_2", "image", "GPT Image 2"),
        # `pricingId` 命中（image 名册里第一条挂 `midjourney` 的是 8.2）
        ("midjourney", "midjourney", "image", "Midjourney 8.2"),
        # `model_name` 命中（audio 名册）
        ("minimax_music", "music-3.0", "audio", "Music-3.0"),
        # 名册里没有 → 退回 raw id
        ("acme", "no-such-model", "video", "no-such-model"),
        # 空 model_id → 退回 backend（`resolve_model_display_name` 的第一句）
        ("minimax_v3", "", "video", "minimax_v3"),
        # mediaType 不是三族之一 → 退回 modelId（`REGISTRY_MEDIA_TYPES` 之外）
        ("minimax_v3", "MiniMax-H3", "text", "MiniMax-H3"),
    ],
)
def test_显示名解析_逐格(backend: str, model_id: str, media_type: str, expected: str):
    """`resolve_model_display_name(backend, model_id, media_type)`。

    ⚠️ 本实现的这一支**不带 region**（本仓没有 region 配置面）；这一点在函数
    docstring（`src/server/routers/generation_queue.py`）里写明。
    """
    assert resolve_model_display_name(backend, model_id, media_type) == expected


# ══════════════════════════════════════════════════════════════════
# E-10 · POST /api/generation-queue/cancel（201）
# ══════════════════════════════════════════════════════════════════


def placeholder_canvas(node_id: str = "n1", *, node_type: str = "placeholder") -> dict[str, Any]:
    """一张只带一个生成节点的画布（另有一条从 `img` 节点指来的边）。"""
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [
            {"id": "img", "type": "image", "positions": {}},
            {
                "id": node_id,
                "type": node_type,
                "positions": {},
                "data": {
                    "status": "pending",
                    "prompt": "旧提示词",
                    "model": "MiniMax-H3",
                    "mediaType": "video",
                    "backend": "minimax_v3",
                    "model_id": "MiniMax-H3",
                    "params": {"duration": "5"},
                    "retryPayload": {"kind": "video", "prompt": "重试用的"},
                    "errorMessage": "旧的错",
                    "errorReason": "old_reason",
                    "cloudTraceId": "trace-1",
                    "cloudTaskId": "task-1",
                    "estimatedRemainingWaitMinutes": 3,
                    "refundStatus": "refunding",
                    "refundedCredits": 5,
                    "refundRecheckedAt": 1,
                },
            },
        ],
        "edges": [{"id": "e-1", "source": "img", "target": node_id, "type": "derivation"}],
    }


def test_取消队列_空id早退_201与paused假(client: TestClient):
    """空 id ⇒ **2xx ＋ `{ok:true, paused:false}`**（**不报 400**）。

    `generation_queue_cancel_route`：`node_id` 取不到（非字符串/缺键/trim 后为空）⇒
    直接回 `{ok: true, paused: false}`。

    ★ 早退支与主支**同码 201**（同一个处理函数，没有分支级的状态码覆盖）。
    """
    response = client.post("/api/generation-queue/cancel", json={})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": False}


def test_取消队列_标量_body_按解析层_strict_回_400(client: TestClient) -> None:
    """★ 体在路由处理函数的**第一跳**就过 `_json_body`：它只接受对象或数组
    （`isinstance(payload, (dict, list))`），否则回 400 `INVALID_JSON`
    （`STRICT_BODY_MESSAGE`）⇒ 标量体（`null`/`5`/`"x"`/`true`）**在解析层就 400**、
    到不了读 `node_id` 那一步。"""
    for raw in (b"null", b"5", b'"x"', b"true"):
        response = client.post(
            "/api/generation-queue/cancel",
            content=raw,
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400, (raw, response.text)
        assert response.json()["code"] == "INVALID_JSON"


def test_取消队列_数组_body_放行回_201(client: TestClient) -> None:
    """数组体过得了 `_json_body`（`list` 是接受的两类之一）：`read_node_id` 对非映射
    取不到 `node_id` ⇒ 走空 id 早退支 ⇒ 201 ＋ `{ok:true, paused:false}`
    （解析层的"只收对象或数组"里，数组要放行）。"""
    response = client.post(
        "/api/generation-queue/cancel",
        content=b"[1]",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": False}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"node_id": None},
        {"node_id": 5},
        {"node_id": True},
        {"node_id": ""},
        {"node_id": "   "},  # trim 之后为空
        {"node_id": "\t\n"},  # 只去 ASCII 空白也不该漏（`trim_text`）
        # ⚠️ 标量体（`"n1"` / `3` 之类）**不在这一格**：`_json_body` 在解析层就 400、
        # 到不了处理函数（见 `test_取消队列_标量_body_按解析层_strict_回_400`）。
        # `[]` 是**数组体**：解析层放行 ⇒ 处理函数取键得空 ⇒ 早退。
        [],
    ],
)
def test_取消队列_id不合规一律早退(client: TestClient, body: Any):
    """`read_node_id` 的那两条合起来：只认字符串并 `trim_text`，非字符串 / 缺键 / 空串 /
    **纯空白** ⇒ 早退。多余键不读（`{"foo": 1}` 也是早退那一格）。
    """
    response = client.post("/api/generation-queue/cancel", json=body)
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": False}


def test_取消队列_删掉排队记录_节点打queue_paused(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """主支：删 `queued`、留 `running`；节点打 `queue_paused`、**留 retryPayload**、清错误族。

    两段（`src/server/routers/generation_queue.py`）：
    - `cancel_queued_by_node_id`（`src/engines/generation_ledger.py`）只删 `queued`，
      **running 一条不碰**；
    - `mark_generation_queue_paused` 的补丁：`status: "queue_paused"`；错误族
      （`errorMessage` / `errorReason` / `cloudTraceId` / `cloudTaskId` /
      `estimatedRemainingWaitMinutes`）抹键；`build_generation_refund_patch` 的退款三键
      一起抹；`retryPayload` **留节点上那份**。
    """
    # 直接写权威文件：`POST /api/canvas` 那条路会把 `retryPayload` 这类服务端拥有字段
    # 摘掉（见 `write_canvas_file`）——而"留着它"正是本条要验的一格。
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_queue(
        queue_root,
        [
            queue_record(workspace_dir=workspace_dir, record_id="q-queued", status="queued"),
            queue_record(workspace_dir=workspace_dir, record_id="q-running", status="running"),
        ],
    )

    response = client.post("/api/generation-queue/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": True}

    surviving = read_queue(queue_root)
    assert [record["id"] for record in surviving] == ["q-running"]

    data = node_data(client, "n1")
    assert data["status"] == "queue_paused"
    assert data["retryPayload"] == {"kind": "video", "prompt": "重试用的"}
    for cleared in (
        "errorMessage",
        "errorReason",
        "cloudTraceId",
        "cloudTaskId",
        "estimatedRemainingWaitMinutes",
        "refundStatus",
        "refundedCredits",
        "refundRecheckedAt",
    ):
        assert cleared not in data, f"{cleared} 该被抹掉"
    # 没提到的键照留（浅合并，`update_placeholder_data` 的语义）
    assert data["prompt"] == "旧提示词"
    assert data["model"] == "MiniMax-H3"
    assert data["params"] == {"duration": "5"}


def test_取消队列_没有排队记录_不碰节点(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """★ `paused` 的语义＝「有没有记录被删掉」；没有排队记录 ⇒ **一个字节都不动**。

    只回 `paused:false` 却把节点打成 `queue_paused`，用户会以为没生效、实际节点已被暂停
    并落盘——产品上是反向陷阱。所以 `generation_queue_cancel_route` 在
    `cancel_queued_by_node_id` 回空表时直接早退，不调 `mark_generation_queue_paused`。
    """
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_queue(
        queue_root,
        [queue_record(workspace_dir=workspace_dir, record_id="q-running", status="running")],
    )

    response = client.post("/api/generation-queue/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": False}
    # 节点状态**保持不变**（不是 `queue_paused`）——"没记录就什么都不做"
    assert node_data(client, "n1")["status"] != "queue_paused"
    # `running` 那条一个字节都不许动
    assert [record["id"] for record in read_queue(queue_root)] == ["q-running"]


def test_取消队列_多余键不报400_也不影响形状(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """请求体不带 schema：`_json_body` 解析成功后直接交给处理函数，不剥字段 ⇒
    **多余键不报 400**。

    回的形状只有 `{ok, paused}`——**没有** `cancelled` / `task_ids` / `dismissed`
    （那三个是 E-11 的键，别混）。
    """
    seed_canvas(client, placeholder_canvas())
    write_queue(queue_root, [])
    response = client.post(
        "/api/generation-queue/cancel",
        json={"node_id": "n1", "preserve_original": True, "cancelled": 1, "foo": {"bar": 1}},
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": False}


def test_取消队列_节点不存在_照样算删到了(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """`paused` 只看"删到几条记录"：节点不在画布上（打标那一跳自己吞掉）也回 `paused:true`。

    `mark_generation_queue_paused`（`src/server/routers/generation_queue.py`）：节点找不到 /
    类型不在 `MARKABLE_NODE_TYPES` 里 ⇒ `warn` ＋ `return`（**不抛**）。
    """
    write_queue(
        queue_root,
        [
            queue_record(
                workspace_dir=workspace_dir,
                record_id="q-queued",
                status="queued",
                node_id="no-such-node",
            )
        ],
    )
    response = client.post("/api/generation-queue/cancel", json={"node_id": "no-such-node"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "paused": True}
    assert read_queue(queue_root) == []


def test_取消队列_节点类型不在四类里_不打标(
    client: TestClient, queue_root: Path, workspace_dir: Path
):
    """类型闸：`MARKABLE_NODE_TYPES`（Placeholder / Image / Video / Audio）之外的节点不上标签。"""
    seed_canvas(client, placeholder_canvas(node_type="file"))
    write_queue(queue_root, [])
    response = client.post("/api/generation-queue/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert node_data(client, "n1")["status"] == "pending"


def test_取消队列_队列表读侧判unknown_500且一个字节都不动(
    client: TestClient, queue_root: Path
):
    """★ 本实现额外要守的一格：账本 `_assert_writable` 拒绝写时**不许破坏现场**。

    盘上那条记录不合读侧判据（少了 `backend`）⇒ 读侧整份判 `unknown`
    （`src/canvas/generation_sweep.py` 的 `is_queue_ownership_record`）⇒ 写入方拒绝写
    （`src/engines/generation_ledger.py` 的 `_assert_writable`）。
    出网体用本仓约定 `{code, message}`。
    """
    path = write_queue(
        queue_root,
        [{"id": "q-broken", "model": "MiniMax-H3", "status": "queued"}],
    )
    before = path.read_bytes()

    response = client.post("/api/generation-queue/cancel", json={"node_id": "n1"})
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR", body
    assert path.read_bytes() == before, "坏账本是现场证据：不许覆盖"


# ══════════════════════════════════════════════════════════════════
# E-11 · POST /api/generation/cancel（201）
# ══════════════════════════════════════════════════════════════════


class FakeInterrupt:
    """云端 `interrupt` 的假对端——**外部边界**（真发就是打真 ComfyUI，单测不连网）。

    它顺手当**次序探针**：每次被调用时把账本文件那一刻的样子抄下来
    （`active_at_call`），于是"墓碑先落盘、再请取消"这条次序**可被判**——
    这不是"夹具替被测撑腰"，是给一个本来只在时序上可见的性质装一个探针。
    """

    def __init__(self, workspace_dir: Path, *, error: Exception | None = None) -> None:
        self.workspace_dir = workspace_dir
        self.error = error
        self.calls: list[str | None] = []
        self.active_at_call: dict[str | None, list[dict[str, Any]]] = {}

    async def __call__(self, prompt_id: str | None = None) -> None:
        self.calls.append(prompt_id)
        self.active_at_call[prompt_id] = read_active(self.workspace_dir)
        if self.error is not None:
            raise self.error


@pytest.fixture
def fake_interrupt(
    client: TestClient, workspace_dir: Path, monkeypatch: pytest.MonkeyPatch
):
    """把 app 上那个真客户端的 `interrupt` 换掉（其余不动）。"""

    def install(*, error: Exception | None = None) -> FakeInterrupt:
        fake = FakeInterrupt(workspace_dir, error=error)
        engine = client.app.state.canvas_group_executor.generate_engine
        monkeypatch.setattr(engine.client, "interrupt", fake)
        return fake

    return install


def test_取消生成_空id早退_201与三键(client: TestClient):
    """空 id ⇒ `{ok:true, cancelled:false, task_ids:[]}`（**不报 400**，且**没有** `dismissed`）。

    `cancel_canvas_generation_route`：`read_node_id` 取不到 ⇒ 直接回三键。

    ★ `preserve_original` 是**早退之后**才读的 ⇒ 空 id ＋ `preserve_original:true`
    也只有三个键。
    """
    for body in ({}, {"preserve_original": True}, {"node_id": "   ", "preserve_original": True}):
        response = client.post("/api/generation/cancel", json=body)
        assert response.status_code == 201, response.text
        assert response.json() == {"ok": True, "cancelled": False, "task_ids": []}
        assert list(response.json().keys()) == ["ok", "cancelled", "task_ids"]


def test_取消生成_墓碑先落盘_确认成功才删记录(
    client: TestClient,
    workspace_dir: Path,
    fake_interrupt: Any,
    queue_root: Path,
):
    """主支三段（`cancel_canvas_generation_route` ＋ `GenerationLedger`）：

    ① `begin_cancellation` 先写墓碑（`cancelRequestedAt` ＋
    `updatedAt = max(旧, 墓碑)`）→ ② 逐 taskId 调 `interrupt` 请云端取消 →
    ③ `finish_cancellation` **只摘确认成功的那批**。这里的断言把①②③**逐段**钉住：
    假对端在被调用的那一刻抄下账本，所以"墓碑先于取消"这件事是**看得见**的。
    """
    fake = fake_interrupt()
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir,
        [active_record(workspace_dir=workspace_dir, task_id="p-1", node_id="n1")],
    )

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": True, "task_ids": ["p-1"]}
    assert list(response.json().keys()) == ["ok", "cancelled", "task_ids"]
    assert fake.calls == ["p-1"]

    # ① 取消**那一刻**盘上已经有墓碑
    seen = fake.active_at_call["p-1"]
    assert len(seen) == 1
    tombstone = seen[0]["cancelRequestedAt"]
    assert isinstance(tombstone, int)
    assert seen[0]["updatedAt"] == max(1_700_000_000_000, tombstone)

    # ③ 确认成功 ⇒ 记录从账本里没了
    assert read_active(workspace_dir) == []


def test_取消生成_取消没确认_记录带墓碑留在账本里(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any, queue_root: Path
):
    """取消失败/不确认 ⇒ **票还在**（记录带着墓碑留在账本里），而响应仍 `cancelled:true`。

    `interrupt` 失败是抛（`ComfyUIClientError` 族）；`cancel_canvas_generation_route`
    捕获每一条失败、只记日志并跳过——**不重算** `cancelled`：它只取决于"有没有在途记录"，
    与取没取消得成无关。
    """
    fake = fake_interrupt(error=RuntimeError("云端不确认"))
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir,
        [active_record(workspace_dir=workspace_dir, task_id="p-9", node_id="n1")],
    )

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": True, "task_ids": ["p-9"]}
    assert fake.calls == ["p-9"]

    remaining = read_active(workspace_dir)
    assert len(remaining) == 1
    assert remaining[0]["id"] == "video:p-9"
    assert isinstance(remaining[0]["cancelRequestedAt"], int)
    assert remaining[0]["updatedAt"] == max(1_700_000_000_000, remaining[0]["cancelRequestedAt"])


def test_取消生成_没有在途记录_回cancelled假(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any
):
    """账本里没有指向该节点的在途记录 ⇒ `{ok:true, cancelled:false, task_ids:[]}`。

    本实现这一格**只回形状，不动作画布**（没有"结算未知生成"那个能力；
    `cancel_canvas_generation_route` 的 `if not records: return …`）。
    """
    fake = fake_interrupt()
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir,
        [active_record(workspace_dir=workspace_dir, task_id="p-2", node_id="别的节点")],
    )

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": False, "task_ids": []}
    assert fake.calls == []
    # 别的节点的记录一个字节都不许动
    assert [record["id"] for record in read_active(workspace_dir)] == ["video:p-2"]


def test_取消生成_同一taskId多条记录_去重(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any
):
    """**按 taskId 去重**：一个 taskId 只请一次取消、只回一次
    （`begin_cancellation` 按首次出现序去重）。

    记录 id 是 `${mediaType}:${taskId}`（`src/engines/generation_ledger.py` 的
    `_resolve_active_id`），所以同一个 taskId 的 video / image 两条记录正好是这一格。
    """
    fake = fake_interrupt()
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir,
        [
            active_record(
                workspace_dir=workspace_dir, task_id="p-3", media_type="video", node_id="n1"
            ),
            active_record(
                workspace_dir=workspace_dir, task_id="p-3", media_type="image", node_id="n1"
            ),
        ],
    )

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json()["task_ids"] == ["p-3"]
    assert fake.calls == ["p-3"]
    assert read_active(workspace_dir) == []


def test_取消生成_preserve_original严格等于true(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any
):
    """`preserve_original` **严格全等 `True`** 才走丢弃支。

    | 给的值 | 判成 | 走哪支 |
    |---|---|---|
    | `true` | `true` | 丢弃支（`dismissed` 键**才出现**） |
    | `"true"` / `1` / 缺省 | `false` | 真取消支（**没有** `dismissed` 键） |

    ★ 丢弃支的键序是 `ok, cancelled, dismissed, task_ids`（`dismissed` 插在
    `task_ids` **之前**）。

    ⚠️ **本支未实现**：本仓画布侧没有"清空节点状态但保留原资产"的能力
    （`src/canvas/placeholder_lifecycle.py` 里没有对应物）⇒ **按 dismiss 没成功那一格
    早退**，账本一个字节都不动。
    """
    fake = fake_interrupt()
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir, [active_record(workspace_dir=workspace_dir, task_id="p-4", node_id="n1")]
    )

    response = client.post(
        "/api/generation/cancel", json={"node_id": "n1", "preserve_original": True}
    )
    assert response.status_code == 201, response.text
    assert response.json() == {
        "ok": True,
        "cancelled": False,
        "dismissed": False,
        "task_ids": [],
    }
    assert list(response.json().keys()) == ["ok", "cancelled", "dismissed", "task_ids"]
    assert fake.calls == []
    assert [record["id"] for record in read_active(workspace_dir)] == ["video:p-4"]
    assert "cancelRequestedAt" not in read_active(workspace_dir)[0]


@pytest.mark.parametrize("loose", ["true", 1, None])
def test_取消生成_非严格true按真取消走(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any, loose: Any
):
    """`"true"` / `1` / 缺省 ⇒ 一律 `false`（走真取消支，**没有** `dismissed` 键）。"""
    fake = fake_interrupt()
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir, [active_record(workspace_dir=workspace_dir, task_id="p-5", node_id="n1")]
    )

    response = client.post(
        "/api/generation/cancel", json={"node_id": "n1", "preserve_original": loose}
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": True, "task_ids": ["p-5"]}
    assert "dismissed" not in response.json()
    assert fake.calls == ["p-5"]


def test_取消生成_多余键不报400(client: TestClient, workspace_dir: Path, fake_interrupt: Any):
    """无 DTO ⇒ 多余键不报 400（与 E-10 同一格）。"""
    fake = fake_interrupt()
    write_canvas_file(workspace_dir, placeholder_canvas())
    write_active(
        workspace_dir, [active_record(workspace_dir=workspace_dir, task_id="p-6", node_id="n1")]
    )
    response = client.post(
        "/api/generation/cancel", json={"node_id": "n1", "paused": True, "junk": [1, 2]}
    )
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": True, "task_ids": ["p-6"]}


def test_取消生成_账本合判据面坏了_500且一个字节都不动(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any
):
    """★ 本实现额外要守的一格：账本 `_assert_writable` 拒绝写时**不许破坏现场**。

    盘上那份 `schemaVersion` 是 2，但那条记录不合读侧判据（`attempts` 不是数）
    ⇒ 读侧整份判 `unknown`（`src/canvas/generation_sweep.py` 的
    `is_active_ownership_record`）⇒ `begin_cancellation` 的写入前自检抛 ⇒ 500，
    且**盘上一个字节都不动**、云端一次都没打。

    ★ 本实现选 fail-closed：不隔离、不重建、把坏账本留在原地
    （见 `src/engines/generation_ledger.py` 模块头的"拒绝写入而不是自愈"）。

    出网体用本仓约定 `{code, message}`。
    """
    fake = fake_interrupt()
    record = active_record(workspace_dir=workspace_dir, task_id="p-7", node_id="n1")
    record["attempts"] = "零"  # 读侧要 `_js_is_number`
    path = write_active(workspace_dir, [record])
    before = path.read_bytes()

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"
    assert path.read_bytes() == before, "坏账本是现场证据：不许覆盖"
    assert fake.calls == []


def test_取消生成_schemaVersion为1的账本当空文件_201与三键(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any
):
    """`schemaVersion === 1` ⇒ **当空文件**（legacy 迁移），不报错、不写盘。

    `collect_cancellation_records`（`src/engines/generation_ledger.py`）对
    `schemaVersion == 1` 的账本按空账本读 —— **纯读，一个字节都不写** ⇒
    `cancel_canvas_generation_route` 落到"没有在途记录"那一格 ⇒ 出网
    **201 `{ok:true, cancelled:false, task_ids:[]}`**，一条 `interrupt` 都不打。

    ★ **盘上那份留着不动**：读这一跳只改内存态，没碰文件；本路由随后也不写
    ⇒ 本用例断言字节不变。之后只有某次**真实的写**才会把它覆盖。
    """
    fake = fake_interrupt()
    path = write_active(
        workspace_dir,
        [active_record(workspace_dir=workspace_dir, task_id="p-1", node_id="n1")],
        schema_version=1,
    )
    before = path.read_bytes()

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": False, "task_ids": []}
    assert fake.calls == []
    assert path.read_bytes() == before, "当空文件只发生在内存态：盘上那份不许动"


def test_取消生成_墓碑的updatedAt取旧值与墓碑的大者(
    client: TestClient, workspace_dir: Path, fake_interrupt: Any
):
    """★ 钉住 `max` 的那一格：记录的 `updatedAt` 落在**未来**时，写回的是**旧值**。

    `begin_cancellation`（`src/engines/generation_ledger.py`）写墓碑时
    `updatedAt = max(existing["updatedAt"], tombstone)`。

    夹具若把 `updatedAt` 摆得早于墓碑（默认夹具的取值就远早于当刻），
    `max` **恒等于墓碑**——那一格分不出 `max` 与"直接覆盖"。
    这里把 `updatedAt` 摆到**当刻之后 60s**：取 `max` ⇒ 保留那个未来值；直接覆盖 ⇒ 变成墓碑。
    """
    fake = fake_interrupt()
    future = now_ms() + 60_000
    write_active(
        workspace_dir,
        [
            active_record(
                workspace_dir=workspace_dir,
                task_id="p-8",
                node_id="n1",
                updated_at=future,
            )
        ],
    )

    response = client.post("/api/generation/cancel", json={"node_id": "n1"})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True, "cancelled": True, "task_ids": ["p-8"]}

    seen = fake.active_at_call["p-8"]
    assert len(seen) == 1
    tombstone = seen[0]["cancelRequestedAt"]
    assert isinstance(tombstone, int)
    assert tombstone < future, "墓碑是当刻，夹具那个 future 必须真的在未来"
    assert seen[0]["updatedAt"] == future, "取旧值与墓碑的大者 ⇒ 未来那个值赢"

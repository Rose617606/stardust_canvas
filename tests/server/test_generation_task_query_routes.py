r"""A4 一条路由的线上契约：`GET /api/generate/tasks/{task_id}/query`。

## 这一件在链上的位置

发活（`POST /api/canvas/execute-group`）之后，壳要回答"在跑什么／成了没"。
本路由就是这个问题的读面：在途答 `processing`、产物在盘答 `succeeded`、
查无此任务答 404、文本任务与不支持异步查询的后端答 409。

## 期望值从哪来

本文件的期望值＝**线上契约**：HTTP 状态码、响应体键序、载荷形状、错误码与错误文案。
它们与 `src/server/routers/generation_task_query.py` 的实现、`GenerationLedger` 的
落盘/读侧判据、引擎的落点模板（`output_files/comfyui/<prompt_id>/<digest12>/<文件名>`）
对齐；这些件在用例里用**真件**跑，不手算。

## 夹具与接线

`app.include_router(...)` **在夹具里**：接线是调度员的活（本包不改 `app.py`），
所以这里显式装上本包 router。⚠️ 这不是"夹具替被测撑腰"——被测的处理函数、账本读面、
落点查找全是真件；夹具只补那一行 `include_router`（与 `app.py` 里既有的那些
`app.include_router(...)` 同一个动作）。**没装 router 的 app 上必然 404**，
所以这一行不是装饰。

## 语言那一路是**可替换的缝**

用户语言判据在 `src/server/routers/generation_task_query.py` 的
`task_not_found_user_message`：`zh` 前缀（大小写敏感）走中文句，其余走英文句。
语言由 `canvas.placeholder_lifecycle.user_language()` 决定（加载时快照，
`STARDUST_USER_LANG`）。用例把 `server.routers.generation_task_query`
里那个名字换掉——**不是**改环境变量（那是加载时读的，用例里改看不见）。
"""

from __future__ import annotations

import ast
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.generation_result_cache import (
    CACHE_TTL_MS,
    GENERATION_CACHE_FILENAME,
    GenerationResultCache,
)

from canvas.generation_sweep import (
    ACTIVE_GENERATIONS_FILE,
    GENERATION_QUEUE_DIR,
    is_active_ownership_record,
)
from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    OUTPUT_TEMPLATE_DIR,
    OUTPUT_TEMPLATE_SOURCE,
)
from engines.generation_ledger import GenerationLedger
from server.app import create_app
from server.routers import generation_task_query as query_module
from server.routers.generation_task_query import (
    ASYNC_CAPABLE_BACKENDS,
    router as generation_task_query_router,
)

# 队列根的覆写环境变量（`generation_sweep.default_generation_queue_root`）：缺省是
# `~/StardustCanvas`——用例必须把它指进 tmp，否则会写**真机**那份全局队列表。
QUEUE_ROOT_ENV = "STARDUST_DATA_DIR"

TASK_ID = "p-7c1f2a"
# 语音提交口的任务号形态（`src/server/routers/generation.py` 的 `SPEECH_TASK_ID_PREFIX` 与 `SPEECH_TASK_ID_LENGTH`）。
SPEECH_TASK_ID = "speech-0123456789ab"

# 事实上的三套键序（响应对象字面量的书写顺序）。
# ★ P-385：`node_id` 是**条件键**（记录上有节点身份才出现），
# 排在其余键之后；P/F 两支都带，前端失败卡靠它调 retry／定位到产出它的卡片。
PROCESSING_KEYS = ["ok", "task_id", "status", "node_id"]
SUCCEEDED_KEYS = ["ok", "task_id", "status", "result", "asset"]
RESULT_KEYS = ["ok", "prompt_id", "outputs"]
ASSET_KEYS = ["path", "paths"]
NOT_FOUND_KEYS = ["ok", "task_id", "error", "error_code", "user_message", "retryable"]
CONFLICT_KEYS = ["ok", "error", "error_code", "retryable"]
# F 支的键序（P-111b 追加的末键 `retryable`）；
# `user_message` 是**条件键**（有文案才出现），另有一份不带它的。
FAILED_KEYS = [
    "ok",
    "task_id",
    "status",
    "cloud_terminal",
    "error",
    "error_code",
    "user_message",
    "node_id",
    "retryable",
]
FAILED_KEYS_WITHOUT_MESSAGE = [
    "ok",
    "task_id",
    "status",
    "cloud_terminal",
    "error",
    "error_code",
    "node_id",
    "retryable",
]
FAILED_DEFAULT_ERROR = "cloud terminal failure"
FAILED_DEFAULT_ERROR_CODE = "cloud.terminal"
TXT2AUDIO_PREFIX = "txt2audio-"

NOT_FOUND_USER_MESSAGE_ZH = "上游生成任务未找到，可能已过期或被清理，请重新生成。"
NOT_FOUND_USER_MESSAGE_EN = (
    "The upstream generation task was not found. It may have expired or been "
    "cleared; please generate again."
)


# ── 夹具 ────────────────────────────────────────────────────────────


@pytest.fixture
def queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """这一条 `setenv` 必须在 `create_app` **之前**跑：账本的两个根是建 app 时算的。"""
    root = tmp_path / "hub"
    monkeypatch.setenv(QUEUE_ROOT_ENV, str(root))
    return root


@pytest.fixture
def workspace_dir(tmp_path: Path) -> Path:
    """`Canvas.workspace_dir` ＝ 画布文件的父目录；落点根＝它（`app.py` 那一行）。"""
    return tmp_path


@pytest.fixture
def client(tmp_path: Path, queue_root: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    # 接线那一行（调度员在 `app.py` 里补；本任务禁止碰那个文件）。
    app.include_router(generation_task_query_router)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def language(monkeypatch: pytest.MonkeyPatch) -> Any:
    """把"用户语言"这条缝换成用例说了算（见模块头最后一段）。"""

    def _set(value: str) -> None:
        monkeypatch.setattr(
            "server.routers.generation_task_query.user_language", lambda: value
        )

    return _set


# ── 盘上帮手：直接写账本、直接摆产物 ────────────────────────────────


def active_file(workspace_dir: Path) -> Path:
    return workspace_dir / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE


def write_active(workspace_dir: Path, records: list[Any]) -> Path:
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": records,
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def active_record(
    *,
    task_id: str = TASK_ID,
    media_type: str = "image",
    backend: str = ENGINE_BACKEND,
    node_id: str | None = "n1",
) -> dict[str, Any]:
    """一条**合读侧判据**的在途记录（`canvas/generation_sweep.py` 的
    `is_active_ownership_record`）。

    `id = mediaType:taskId` 的形状——与 `src/engines/generation_ledger.py` 的
    `begin` 写下去的那条同形（那个函数的载荷由它自己拼，
    这里只造"盘上已经有一条"这个局面）。
    """
    record: dict[str, Any] = {
        "schemaVersion": 2,
        "id": f"{media_type}:{task_id}",
        "mediaType": media_type,
        "backend": backend,
        "taskId": task_id,
        "request": {"replace_node_id": node_id} if node_id else {},
        "startedAt": 1_699_999_999_000,
        "updatedAt": 1_700_000_000_000,
        "attempts": 0,
        "recoveryPhase": "cloud_pending",
    }
    return record


def output_directory(workspace_dir: Path, task_id: str = TASK_ID) -> Path:
    """落点目录＝引擎模板的前四段（`src/engines/comfyui_engine.py` 的 `OUTPUT_TEMPLATE_DIR`）。"""
    return (
        workspace_dir / OUTPUT_TEMPLATE_DIR / OUTPUT_TEMPLATE_SOURCE / task_id
    )


def write_output(
    workspace_dir: Path,
    *,
    task_id: str = TASK_ID,
    digest: str = "0123456789ab",
    name: str = "out.png",
    data: bytes = b"png",
) -> Path:
    """摆一份产物：`<落点根>/output_files/comfyui/<task_id>/<digest12>/<文件名>`。"""
    directory = output_directory(workspace_dir, task_id) / digest
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(data)
    return path


def write_audio_output(
    workspace_dir: Path,
    *,
    name: str = f"{TXT2AUDIO_PREFIX}{TASK_ID}.mp3",
    data: bytes = b"ID3",
) -> Path:
    """摆一份语音产物：`<工作区>/output_files/media_edit/<文件名>`。

    Why 用 `MEDIA_EDIT_OUTPUT_SUBDIR` 常量而不是手写字符串：音频落点与
    `media_asset_record.generate_output_path` 是同一棵树，常量漂了这里就该跟着漂
    （落点根不另算：与实现共用同一个常量）。
    """
    directory = workspace_dir / MEDIA_EDIT_OUTPUT_SUBDIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(data)
    return path


def failed_active_record(
    *,
    task_id: str = TASK_ID,
    media_type: str = "audio",
    backend: str = ENGINE_BACKEND,
    node_id: str | None = "n1",
    **failure_fields: Any,
) -> dict[str, Any]:
    """一条**已被标成终态失败**的在途记录（字段由调用方点名）。

    两种写法都是盘上可能出现的现场（本模块的判据见 `terminal_failure_body`）：
    worker 快照的 `status`/`error`，或账本终态判词的 `lastFailureDisposition`/
    `lastErrorCode`。夹具不替被测选一种——两路各有用例。
    `node_id=None` 造"记录上没有节点身份"那一格（P-385：不许凭空造 `node_id`）。
    """
    record = active_record(
        task_id=task_id, media_type=media_type, backend=backend, node_id=node_id
    )
    record.update(failure_fields)
    return record


def ledger_record_ids(workspace_dir: Path) -> list[Any]:
    """账本在途那份里**还剩哪几条 id**（查询之后看"清/留"的事实面）。"""
    envelope = json.loads(active_file(workspace_dir).read_text(encoding="utf-8"))
    return [record.get("id") for record in envelope.get("records", [])]


# ── 结果缓存（4-A）的盘上帮手 ───────────────────────────────────────


def cache_file(workspace_dir: Path) -> Path:
    """结果缓存的库文件：`<ws>/.stardust/generation-cache.sqlite`（`GENERATION_CACHE_FILENAME`）。"""
    return workspace_dir / ".stardust" / GENERATION_CACHE_FILENAME


def read_cache_rows(workspace_dir: Path) -> list[sqlite3.Row]:
    """另开一条只读连接看缓存的库文件（被测连接不对外递）。"""
    connection = sqlite3.connect(cache_file(workspace_dir))
    connection.row_factory = sqlite3.Row
    try:
        return list(connection.execute("SELECT * FROM generation_cache"))
    finally:
        connection.close()


def seed_cache_row(
    workspace_dir: Path,
    *,
    task_id: str = TASK_ID,
    output: Path,
    expires_at: int,
    hit_count: int = 0,
) -> None:
    """在**没有产物**的局面下预置一条缓存行（过期那一格要靠调用方给 `expires_at`）。

    Why 走真件：建表那一段就是被测的那一段（表不存在时 `attach` 会先迁移）。
    """
    cache = GenerationResultCache(workspace_dir)
    text = str(output)
    cache.attach(
        cache_key=task_id,
        kind="generate",
        source="unknown",
        media_type="image",
        status="succeeded",
        request={},
        response={
            "result": {"ok": True, "prompt_id": task_id, "outputs": [text]},
            "asset": {"path": text, "paths": [text]},
        },
    )
    assert cache._connection is not None
    cache._connection.execute(
        "UPDATE generation_cache SET expires_at = ?, hit_count = ? WHERE cache_key = ?",
        (expires_at, hit_count, task_id),
    )
    cache._connection.commit()
    cache.close()


def conflict_response_body(error: str) -> dict[str, Any]:
    """两条 409 共用的体：★ **没有 `task_id` 键**。"""
    return {
        "ok": False,
        "error": error,
        "error_code": "BACKEND_NOT_ASYNC_CAPABLE",
        "retryable": False,
    }


def test_夹具那条记录过读侧判据() -> None:
    """夹具自称"合读侧判据"——拿**读侧那个真函数**当考官（判据不自己说了算）。

    Why 值得单列：本路由的读面**不复判**，所以一条
    "形状怪但过得了"的记录在别处不会被拦。这一条把"P 支那种记录在真系统里到得了"
    这句话钉住——夹具真接错形状时，红的是这里，不是那条 P 支用例（它会照样绿）。
    """
    assert is_active_ownership_record(active_record()) is True
    assert is_active_ownership_record(active_record(media_type="text")) is True
    assert is_active_ownership_record(active_record(backend="minimax_v3")) is True


# ── 一、注册形状（路径 / 方法 / 无鉴权门 / 无 DTO）──────────────────


def test_路径与方法固定常量() -> None:
    """三条路径整条写在路由常量里；路由前缀为空 ⇒ 装饰器里那串就是完整路径。

    契约：`/api/generate/tasks/{task_id}/query`、`.../record`、`.../history`，
    三条都只收 GET（本用例逐条断言）。
    """
    routes = list(generation_task_query_router.routes)
    assert len(routes) == 3, [route.path for route in routes]
    assert routes[0].path == "/api/generate/tasks/{task_id}/query"
    assert routes[1].path == "/api/generate/tasks/{task_id}/record"
    assert routes[2].path == "/api/generate/tasks/{task_id}/history"
    assert all(route.methods == {"GET"} for route in routes)


def test_路由能被查出三支_说明装上了(client: TestClient, workspace_dir: Path) -> None:
    """没装 router 的 app 上必然是框架 404 —— 这一条是"夹具那一行确实起作用"的证人。"""
    write_active(workspace_dir, [active_record()])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "processing"


def test_终态历史按任务号返回_查无记录回标准404(client: TestClient, workspace_dir: Path) -> None:
    history_path = workspace_dir / GENERATION_QUEUE_DIR / "generation-history.json"
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "records": [
                    {
                        "schemaVersion": 1,
                        "id": f"image:{TASK_ID}",
                        "taskId": TASK_ID,
                        "mediaType": "image",
                        "backend": "comfyui",
                        "request": {"model_id": "w", "source_node_id": "n1"},
                        "sourceNodeId": "n1",
                        "previousTaskId": "task-before",
                        "terminalStatus": "failed",
                        "error": "cloud failed",
                        "outputs": [],
                        "attempts": 2,
                        "finishedAt": 123,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    found = client.get(f"/api/generate/tasks/{TASK_ID}/history")
    missing = client.get("/api/generate/tasks/no-such-task/history")

    assert found.status_code == 200, found.text
    assert found.json()["terminalStatus"] == "failed"
    assert found.json()["previousTaskId"] == "task-before"
    assert found.json()["attempts"] == 2
    assert missing.status_code == 404
    assert missing.json() == {
        "code": "TASK_NOT_FOUND",
        "message": "task_id 不存在",
        "retryable": False,
    }


def test_多余查询参数被忽略_没有长轮询(
    client: TestClient, workspace_dir: Path
) -> None:
    """这条接口**没有** `wait_ms` / `after_revision`（那是长轮询版的参数），v1 也不加。

    传了就当没看见：体与不传时完全相同（轮询节奏由调用方决定；这一口本身不长轮询）。
    """
    write_active(workspace_dir, [active_record()])
    plain = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    noisy = client.get(
        f"/api/generate/tasks/{TASK_ID}/query?wait_ms=25000&after_revision=7"
    ).json()
    assert plain == noisy


# ── 二、P 支：在途账本命中 ⇒ processing ────────────────────────────


def test_在途账本命中_答processing_逐字段(client: TestClient, workspace_dir: Path) -> None:
    """`{ok:true, task_id, status:"processing"}`。

    契约：`task_id` 取记录上的任务号（换任务后取刷新值），`status` 恒为
    `"processing"`。
    """
    write_active(workspace_dir, [active_record()])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == PROCESSING_KEYS, "键序按响应常量表"
    assert body == {
        "ok": True,
        "task_id": TASK_ID,
        "status": "processing",
        "node_id": "n1",
    }


def test_在途账本命中_一个字节都不写(client: TestClient, workspace_dir: Path) -> None:
    """v1 **纯读**：查询不写画布、不删记录（账本字节级不变）。"""
    path = write_active(workspace_dir, [active_record()])
    before = path.read_bytes()
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code == 200
    assert path.read_bytes() == before, "查一次不该动账本"


def test_别人的记录留着_只认自己那条(client: TestClient, workspace_dir: Path) -> None:
    """按 `taskId` **逐条找**，不是整份判。"""
    write_active(
        workspace_dir,
        [active_record(task_id="other-task", node_id="n2"), active_record()],
    )
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["task_id"] == TASK_ID
    unknown = client.get("/api/generate/tasks/other-task/query").json()
    assert unknown["task_id"] == "other-task"


def test_记录在_但产物也在_记录赢_仍答processing(
    client: TestClient, workspace_dir: Path
) -> None:
    """记录在 ⇒ 走记录那一路（只在**没有记录**时才按产物答 succeeded）。

    ★ 这一条钉的是**次序**：记录与产物同时存在时，本仓答 `processing`（以记录为准）。
    v1 **不 poll** 云端，所以答 processing。
    与"云端成了、本地记录没落地"那一格同结论：`{ok:true, status:"processing"}`。
    """
    write_active(workspace_dir, [active_record()])
    write_output(workspace_dir)
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert list(body.keys()) == PROCESSING_KEYS
    assert body["status"] == "processing"


# ── 三、S 支：产物在盘上 ⇒ succeeded ───────────────────────────────


def test_落点模板常量逐字固定() -> None:
    """`output_files` / `comfyui` 两段是引擎落点模板的一部分。

    ★ 本文件用它拼夹具路径——先在这一条里钉住它，别让夹具悄悄跟着实现漂。
    """
    assert OUTPUT_TEMPLATE_DIR == "output_files"
    assert OUTPUT_TEMPLATE_SOURCE == "comfyui"


def test_产物在盘上_答succeeded_逐字段(client: TestClient, workspace_dir: Path) -> None:
    """`{ok:true, task_id, status:"succeeded", result, asset}`。

    `result` ＝ **引擎的成功回表**（`src/engines/comfyui_engine.py` 那一份
    `{"ok": True, "prompt_id": ..., "outputs": [...]}`），这里按落点重建；
    `asset` ＝ **产物摘要**（承重键是 `path`；`paths` 给出全部产物）。
    """
    landed = write_output(workspace_dir)
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == SUCCEEDED_KEYS, "键序按响应常量表"
    assert body["ok"] is True
    assert body["task_id"] == TASK_ID
    assert body["status"] == "succeeded"
    assert list(body["result"].keys()) == RESULT_KEYS
    assert body["result"] == {
        "ok": True,
        "prompt_id": TASK_ID,
        "outputs": [str(landed)],
    }
    assert list(body["asset"].keys()) == ASSET_KEYS
    assert body["asset"] == {"path": str(landed), "paths": [str(landed)]}


def test_产物多条_按路径序_第一条进path(
    client: TestClient, workspace_dir: Path
) -> None:
    """落点重建的次序＝**路径字典序**。

    先摆 `b-*` 再摆 `a-*`：创建顺序与路径序相反，红起来才看得见。
    """
    second = write_output(workspace_dir, digest="b-2222", name="two.png")
    first = write_output(workspace_dir, digest="a-1111", name="one.png")
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["result"]["outputs"] == [str(first), str(second)]
    assert body["asset"]["paths"] == [str(first), str(second)]
    assert body["asset"]["path"] == str(first)


def test_产物在同一digest下多个_也全收(client: TestClient, workspace_dir: Path) -> None:
    """落点五段的最后两段（digest 目录 / 文件名）——同一个 digest 下多份产物都要收。"""
    one = write_output(workspace_dir, digest="a-1111", name="a.png")
    two = write_output(workspace_dir, digest="a-1111", name="b.png")
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["result"]["outputs"] == [str(one), str(two)]


def test_落点目录在_但一份产物都没有_仍算查不到(
    client: TestClient, workspace_dir: Path
) -> None:
    """空目录不是产物："成了"的判据是**有产物**（`asset.path` 非空），
    不是一个存在的目录。"""
    output_directory(workspace_dir).mkdir(parents=True, exist_ok=True)
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text


# ── 三·五、结果缓存（4-A）：成功附缓存 / 命中 / 过期 ────────────────
#
# 本仓 4-A 的缓存只有**一份**：**用 generation_cache 两表的形状记"某个 task_id
# 的成功结果"**，查询口先查它、未命中再查落点树。字段口径见模块
# `src/canvas/generation_result_cache.py` 的 docstring（cache_key ＝ 任务号是
# 一处有意的取舍）。


def test_成功那一路_把结果附进缓存_逐格(
    client: TestClient, workspace_dir: Path
) -> None:
    """S 支成功取回结果 ⇒ `attach`：11 个字段按缓存表的形状写下去：
    `status='succeeded'`、`expires_at=created_at+7d`、`hit_count=0`。
    """
    landed = write_output(workspace_dir)
    before = int(time.time() * 1000)
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code == 200
    rows = read_cache_rows(workspace_dir)
    assert len(rows) == 1
    row = rows[0]
    assert row["cache_key"] == TASK_ID
    assert row["kind"] == "generate"
    assert row["source"] == "unknown"
    assert row["media_type"] == "image"
    assert row["status"] == "succeeded"
    assert json.loads(row["request_json"]) == {}
    response = json.loads(row["response_json"])
    assert response["result"]["outputs"] == [str(landed)]
    assert response["asset"] == {"path": str(landed), "paths": [str(landed)]}
    assert row["created_at"] == row["updated_at"]
    assert row["created_at"] >= before
    assert row["expires_at"] == row["created_at"] + CACHE_TTL_MS
    assert row["hit_count"] == 0


def test_第二次查询命中缓存_hit_count自增(
    client: TestClient, workspace_dir: Path
) -> None:
    """`GenerationResultCache.lookup` 命中 ⇒ 回的就是缓存里存的那份体 ＋ `hit_count + 1`。

    ★ 命中判据看盘上的计数：第二次查询之后 `hit_count` 必须是 1；体与第一次完全相同。
    """
    write_output(workspace_dir)
    first = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    second = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert first == second
    assert list(second.keys()) == SUCCEEDED_KEYS
    # 命中那一发也要守住内层键序（响应 JSON **不排序**：只有请求走 stableStringify）。
    assert list(second["result"].keys()) == RESULT_KEYS
    assert list(second["asset"].keys()) == ASSET_KEYS
    assert read_cache_rows(workspace_dir)[0]["hit_count"] == 1


def test_缓存命中优先于在途记录(client: TestClient, workspace_dir: Path) -> None:
    """A4 先查缓存（4-A 口径）：命中直接回 `succeeded`——即便账本里还留着一条在途记录。

    ★ 次序是**本仓定案**：缓存摆在账本之前。账本里那条是"成功后被清掉"的同一件
    （引擎收口成功 ⇒ `keep_record=False`），所以两边不会长期并存；并存时答案仍是
    **已经成功**那一份事实。
    """
    write_output(workspace_dir)
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code == 200
    write_active(workspace_dir, [active_record()])
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert list(body.keys()) == SUCCEEDED_KEYS
    assert body["status"] == "succeeded"
    assert read_cache_rows(workspace_dir)[0]["hit_count"] == 1


def test_缓存过期_不命中_回落到落点扫描(
    client: TestClient, workspace_dir: Path
) -> None:
    """过期行在**读时**删掉，再走既有的落点查找。

    预置的过期行指向一份**别处的真文件**（`decoy/old.png`）——若过期判据失灵，
    答案会是那份旧产物；判据在，答案必须是本次落点里的 `out.png`。
    """
    decoy = workspace_dir / "decoy" / "old.png"
    decoy.parent.mkdir(parents=True)
    decoy.write_bytes(b"old")
    seed_cache_row(workspace_dir, output=decoy, expires_at=1)
    landed = write_output(workspace_dir)
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["result"]["outputs"] == [str(landed)]
    rows = read_cache_rows(workspace_dir)
    assert len(rows) == 1
    assert json.loads(rows[0]["response_json"])["result"]["outputs"] == [str(landed)]
    assert rows[0]["expires_at"] > 1


def test_缓存过期_盘上又没产物_404_且行被删(
    client: TestClient, workspace_dir: Path
) -> None:
    """过期行 **不是**"成功"：文件还在（decoy）也不能命中 —— 过期先于产物校验。

    若过期判据被跳过，`lookup` 会命中那条旧行并答 200 `succeeded`；判据在 ⇒ 404，
    且那条过期行被删掉。
    """
    decoy = workspace_dir / "decoy" / "old.png"
    decoy.parent.mkdir(parents=True)
    decoy.write_bytes(b"old")
    seed_cache_row(workspace_dir, output=decoy, expires_at=1)
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text
    assert read_cache_rows(workspace_dir) == []


def test_缓存行在_但产物被删_不命中_且行被删(
    client: TestClient, workspace_dir: Path
) -> None:
    """命中前先校验产物，不在了就删行、按未命中处置。"""
    landed = write_output(workspace_dir)
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code == 200
    landed.unlink()
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text
    assert read_cache_rows(workspace_dir) == []


# ── 三·六、音频落点（4-A 补口）：`output_files/media_edit/txt2audio-*` ────


def test_音频落点_账本清后答succeeded_绝对路径(
    client: TestClient, workspace_dir: Path
) -> None:
    """账本里没有、ComfyUI 落点也没有，但语音文件在 ⇒ 仍答 succeeded。

    ★ 为什么要有这一格：语音合成（`src/server/routers/generation.py` 的语音提交口）
    把成品写在 `<工作区>/output_files/media_edit/`
    （`src/canvas/media_asset_record.py` 的 `MEDIA_EDIT_OUTPUT_SUBDIR`），
    不写 ComfyUI 那棵树；账本在成功时又被引擎清掉 ⇒ 只扫 ComfyUI 落点会一清就 404。
    文件名前缀 `txt2audio-` 是语音那一族的落名约定（`web/src/nodes/MediaNode.tsx` 的
    `SPEECH_FILENAME_PREFIX`；后端 `media_asset_record.generate_output_path` 只补
    扩展名与唯一化）。
    """
    audio = write_audio_output(workspace_dir)
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == SUCCEEDED_KEYS
    assert body["ok"] is True
    assert body["task_id"] == TASK_ID
    assert body["status"] == "succeeded"
    assert list(body["result"].keys()) == RESULT_KEYS
    assert body["result"]["ok"] is True
    assert body["result"]["prompt_id"] == TASK_ID
    assert body["result"]["outputs"] == [str(audio)]
    assert Path(body["result"]["outputs"][0]).is_absolute(), body["result"]["outputs"]
    assert list(body["asset"].keys()) == ASSET_KEYS
    assert body["asset"]["path"] == str(audio)
    assert body["asset"]["paths"] == [str(audio)]
    assert Path(body["asset"]["path"]).is_absolute(), body["asset"]["path"]


def test_音频落点_第二次查询仍200_且第一次已附缓存(
    client: TestClient, workspace_dir: Path
) -> None:
    """账本清掉之后，**两次**查询都要 200：第一次扫落点并附缓存，第二次直接命中。

    ★ 判据是"清账本与可查询不二选一"：缓存是加速件，落点是事实源。
    """
    write_audio_output(workspace_dir)
    first = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert first.status_code == 200, first.text
    rows = read_cache_rows(workspace_dir)
    assert [row["cache_key"] for row in rows] == [TASK_ID]
    assert rows[0]["media_type"] == "audio"
    second = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert second.status_code == 200, second.text
    assert second.json() == first.json()
    rows_after = read_cache_rows(workspace_dir)
    assert rows_after[0]["hit_count"] == rows[0]["hit_count"] + 1


def test_音频落点_非音频文件不误扫(client: TestClient, workspace_dir: Path) -> None:
    """media_edit 里的**非音频**件（字幕 json / 文本）不算语音产物 ⇒ 404。

    `_speech_subtitle_path` 会在同一目录写 `…_subtitle.json`——那是字幕，不是成品。
    """
    for name in (
        f"{TXT2AUDIO_PREFIX}{TASK_ID}_subtitle.json",
        f"{TXT2AUDIO_PREFIX}{TASK_ID}.txt",
        "voice-clone-demo.mp3",
    ):
        write_audio_output(workspace_dir, name=name)
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text
    assert response.json()["error_code"] == "TASK_NOT_FOUND"


def test_音频落点_别的任务的文件不拿来充数(
    client: TestClient, workspace_dir: Path
) -> None:
    """同目录里别人的 `txt2audio-*` 不算这条任务的产物（查询按**任务号前缀**对名）。

    ★ 没有"任务号 → 文件名"的持久映射时，宁答 404 也不把别人的音频当自己的
    （错答成功比查不到更坏）。
    """
    write_audio_output(workspace_dir, name=f"{TXT2AUDIO_PREFIX}some-other-task.mp3")
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text


def test_音频落点_语音任务_唯一候选认它(
    client: TestClient, workspace_dir: Path
) -> None:
    """语音任务号（`speech-*`）对不上成品名时，**目录里唯一**的候选是唯一归属。

    Why 需要这一格：真实语音提交口的任务号是 `speech-<12hex>`（`src/server/routers/generation.py` 的 `SPEECH_TASK_ID_PREFIX` 与 `SPEECH_TASK_ID_LENGTH`），
    而成品名带的是**节点 id**（`txt2audio-<nodeId>`）——两者没有字符串关系，盘上
    也没有"任务号 → 文件"的映射。唯一候选时归属无歧义，认它；否则真机上永远 404。
    """
    audio = write_audio_output(workspace_dir, name=f"{TXT2AUDIO_PREFIX}audio-7.mp3")
    response = client.get(f"/api/generate/tasks/{SPEECH_TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["task_id"] == SPEECH_TASK_ID
    assert body["result"]["outputs"] == [str(audio)]
    assert Path(body["asset"]["path"]).is_absolute()


def test_音频落点_语音任务_多份候选不猜(
    client: TestClient, workspace_dir: Path
) -> None:
    """目录里多于一份 `txt2audio-*` ⇒ 不猜归属（并发语音任务会互相串产物）⇒ 404。"""
    write_audio_output(workspace_dir, name=f"{TXT2AUDIO_PREFIX}audio-7.mp3")
    write_audio_output(workspace_dir, name=f"{TXT2AUDIO_PREFIX}audio-8.mp3")
    response = client.get(f"/api/generate/tasks/{SPEECH_TASK_ID}/query")
    assert response.status_code == 404, response.text


def test_音频落点_账本在时记录赢_仍答processing(
    client: TestClient, workspace_dir: Path
) -> None:
    """记录在 ⇒ 记录那一路先答 processing（与"产物在盘上"那条同一次序：记录赢）。"""
    write_active(workspace_dir, [active_record(media_type="audio")])
    write_audio_output(workspace_dir)
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert list(body.keys()) == PROCESSING_KEYS
    assert body["status"] == "processing"


# ── 四、404 支：查不到 ─────────────────────────────────────────────


def test_查不到_404逐字段_默认语言走英文句(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """`{ok:false, task_id, error, error_code, user_message}` ＋ HTTP **404**。

    契约：`error` 是 `"task_id 不存在"`，`error_code` 是 `"TASK_NOT_FOUND"`。

    ★ 语言：`canvas.placeholder_lifecycle.user_language()` 读 `STARDUST_USER_LANG`
    （未设回空串）——**默认（env 没设）回英文句**。这里把缝设成空串＝默认那一格。
    """
    language("")
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text
    body = response.json()
    assert list(body.keys()) == NOT_FOUND_KEYS, "键序按响应常量表"
    assert body == {
        "ok": False,
        "task_id": TASK_ID,
        "error": "task_id 不存在",
        "error_code": "TASK_NOT_FOUND",
        "user_message": NOT_FOUND_USER_MESSAGE_EN,
        "retryable": False,
    }


def test_查不到_中文用户拿中文句(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """中文句内容：`\\u4E0A\\u6E38…`（26 个字符）。"""
    language("zh-CN")
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["user_message"] == NOT_FOUND_USER_MESSAGE_ZH
    assert len(NOT_FOUND_USER_MESSAGE_ZH) == 26


def test_查不到_查不到时回的是入参(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """404 支的 `task_id` ＝ **入参原值**（不做归一化）。"""
    language("")
    body = client.get("/api/generate/tasks/whatever-id/query").json()
    assert body["task_id"] == "whatever-id"


def test_查不到_账本文件不在_照样404不500(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """账本文件不存在是合法状态：读不到文件按空表处置，不是 500。"""
    language("")
    assert not active_file(workspace_dir).exists()
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code == 404


# ── 五、409 两支：文本任务 / 后端不支持异步 ─────────────────────────


def test_文本记录_409a_无task_id键(client: TestClient, workspace_dir: Path) -> None:
    """`{ok:false, error, error_code}` ＋ HTTP **409**。

    契约：`error` 是 `"text task is driven in-process, not via async query"`，
    `error_code` 是 `"BACKEND_NOT_ASYNC_CAPABLE"`，**没有 `task_id` 键**。

    ★ 判据是记录的 `mediaType` **不是 `"text"`**——不是"在三种媒体里"。
    """
    write_active(workspace_dir, [active_record(media_type="text")])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 409, response.text
    body = response.json()
    assert list(body.keys()) == CONFLICT_KEYS, "键序按响应常量表"
    assert body == conflict_response_body(
        "text task is driven in-process, not via async query"
    )
    assert "task_id" not in body, "★ 这一支不回 task_id 键"


def test_后端不支持异步_409b_无task_id键(client: TestClient, workspace_dir: Path) -> None:
    """`record.backend` 不在"有异步查询口"的白名单里 ⇒ 409。

    契约：`error` 是 `"backend recorded by sync path does not expose async query"`，
    `error_code` 是 `"BACKEND_NOT_ASYNC_CAPABLE"`，**没有 `task_id` 键**。

    ★ 判据落成一份白名单集合（`ASYNC_CAPABLE_BACKENDS`，唯一成员＝引擎后端）：
    不在册的后端按"同步路径写的记录、没有异步查询口"处置。
    """
    write_active(workspace_dir, [active_record(backend="minimax_v3")])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 409, response.text
    body = response.json()
    assert list(body.keys()) == CONFLICT_KEYS
    assert body == conflict_response_body(
        "backend recorded by sync path does not expose async query"
    )
    assert "task_id" not in body, "★ 这一支不回 task_id 键"


def test_两支409共用同一个码(client: TestClient, workspace_dir: Path) -> None:
    """409a 与 409b **共码**（`BACKEND_NOT_ASYNC_CAPABLE`）——
    客户端只能靠 `error` 那句分辨（别"顺手"分开）。"""
    write_active(workspace_dir, [active_record(media_type="text")])
    text_body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    write_active(workspace_dir, [active_record(backend="minimax_v3")])
    backend_body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert text_body["error_code"] == backend_body["error_code"]
    assert text_body["error"] != backend_body["error"]


def test_文本记录优先于后端闸(client: TestClient, workspace_dir: Path) -> None:
    """次序：先判"文本记录"、后判"后端白名单"——两条都不支持时，答的是**前一条**。"""
    write_active(
        workspace_dir, [active_record(media_type="text", backend="minimax_v3")]
    )
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["error"] == "text task is driven in-process, not via async query"


def test_记录那一路优先于产物那一路(
    client: TestClient, workspace_dir: Path
) -> None:
    """记录在 ⇒ 先判文本/后端两道闸，再答 processing；产物在不在都不改结论。

    （次序：记录命中之后才判这两道闸；产物那一路只在**没有记录**时才对。）
    """
    write_active(workspace_dir, [active_record(media_type="text")])
    write_output(workspace_dir)
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["error"] == "text task is driven in-process, not via async query"


def test_后端白名单_引擎后端在册(client: TestClient, workspace_dir: Path) -> None:
    """白名单唯一成员＝引擎后端（`ENGINE_BACKEND`）；它在册的证人＝P 支那条用例
    （`active_record` 的缺省 backend 就是它）。这一条钉住集合本身。"""
    assert ASYNC_CAPABLE_BACKENDS == frozenset({ENGINE_BACKEND})
    assert ENGINE_BACKEND == "comfyui"


# ── 六、400 支：task_id 空 ─────────────────────────────────────────


async def test_task_id空_400_本仓体(workspace_dir: Path, queue_root: Path) -> None:
    """`task_id` 为空 ⇒ 400，体是 `{code, message, retryable}`。

    ★ **HTTP 上到不了这一支**（下一条用例是证人）：路径段不匹配空串，框架先回 404。
    所以这一条直接调路由调用的那个函数——它才是"函数体校验"那一格的落点。
    体按**本仓约定** `{code, message}`（错误体契约见 `src/server/http_errors.py` 的
    `error_response`）。
    """
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    status_code, body = await query_module.query_generation_task(
        task_id="", ledger=ledger, output_root=workspace_dir
    )
    assert status_code == 400
    assert list(body.keys()) == ["code", "message", "retryable"]
    assert body == {
        "code": "INVALID_REQUEST",
        "message": "缺少 task_id",
        "retryable": False,
    }


def test_空段在HTTP上到不了_先被框架挡掉(
    client: TestClient, workspace_dir: Path
) -> None:
    """`GET /api/generate/tasks//query` ⇒ **框架** 404（`{"detail": "Not Found"}`）。

    这一条是上一条的证人：**我们的** 404 体长什么样（`ok/error/error_code`）与它不同，
    所以"400 支到底走不走得到 HTTP"这件事在本仓有实话可查。
    """
    response = client.get("/api/generate/tasks//query")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


def test_空白段不是空_照样走查不到那一路(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """JS 的 `!taskId` 对 `" "` 是**假**（空串才算空）——`" "` 要走到 404，不是 400。"""
    language("")
    response = client.get("/api/generate/tasks/%20/query")
    assert response.status_code == 404, response.text
    assert response.json()["error_code"] == "TASK_NOT_FOUND"


# ── 七、路径安全：task_id 直接进落点路径 ───────────────────────────


def test_点与点点_不当目录段() -> None:
    """`.` / `..` 的 `basename` 就等于自己——两段都不许当落点段（同一组常量）。"""
    assert query_module.is_safe_task_id_segment("a") is True
    assert query_module.is_safe_task_id_segment("") is False
    assert query_module.is_safe_task_id_segment(".") is False
    assert query_module.is_safe_task_id_segment("..") is False
    assert query_module.is_safe_task_id_segment("a/b") is False
    assert query_module.is_safe_task_id_segment("a\\b") is False


def test_点点task_id_不探到隔壁任务(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """`task_id` ＝ `..`：直接拼路径的话，探盘会探到**上一层**（`<落点根>/output_files/`），
    那里住着**别的任务**的产物 ⇒ 答一个 succeeded 出去（把隔壁任务的产物当自己的）。

    ★ 这是反证型用例：隔壁那份文件先摆好，实现一旦去掉判据就会红。
    （`%2E%2E` 是编码过的 `..`——Starlette 先解码再进处理函数，处理函数拿到的是
    解码后的字符串。）
    """
    language("")
    sibling = (
        workspace_dir
        / OUTPUT_TEMPLATE_DIR
        / OUTPUT_TEMPLATE_SOURCE
        / "other-task"
        / "aaaa"
        / "leak.png"
    )
    sibling.parent.mkdir(parents=True, exist_ok=True)
    sibling.write_bytes(b"leak")
    response = client.get("/api/generate/tasks/%2E%2E/query")
    assert response.status_code == 404, response.text
    assert response.json()["error_code"] == "TASK_NOT_FOUND"


def test_反斜杠task_id_不逃出落点根(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """`task_id` ＝ `..\\..\\secret`：Windows 上反斜杠也是分隔符——拼出来就逃出落点根了。

    条件：① `%5C` 是编码过的 `\\`（URL 段里它到得了处理函数，`%2F` 则被框架拦下，
    见下面那条用例）；② 逃出去的目标＝`<工作区根>/secret/`（落点根/`output_files`/
    `comfyui` 再上两级就是工作区根），先摆一份文件——答 succeeded 就是漏了。

    ★ 两级 `..` 是**算出来的**（不是随手写的）：`<落点根>/output_files/comfyui/../../secret`
    ＝ `<落点根>/secret`；多一级就落到 pytest 临时根上、这条用例会**没有牙**
    （突变测试抓到过：把路径判据放水（`return True`）时它必须红）。
    """
    language("")
    outside = workspace_dir / "secret" / "aaaa" / "leak.png"
    outside.parent.mkdir(parents=True, exist_ok=True)
    outside.write_bytes(b"leak")
    response = client.get("/api/generate/tasks/..%5C..%5Csecret/query")
    assert response.status_code == 404, response.text
    assert response.json()["error_code"] == "TASK_NOT_FOUND"


def test_盘符task_id_回400_INVALID_REQUEST(
    client: TestClient, workspace_dir: Path, language: Any
) -> None:
    """D-10：`C:` / `C:foo` / `c:` / `Z:relative` 是**盘符相对路径**，不是“查不到”。

    盘符相对形态语法上就不可能是一段目录名（`PureWindowsPath(r"D:\\ws") / "C:"`
    的结果就是 `C:`）⇒ 400 ＋ 本仓 `{code, message}` 体（与空 `task_id` 同一族），
    不是 500、也不是让调用方以为“换个 id 就好”的业务 404。
    """
    language("")
    for task_id in ("C:", "C:foo", "c:", "Z:relative"):
        response = client.get(f"/api/generate/tasks/{task_id}/query")
        assert response.status_code == 400, response.text
        assert response.json() == {
            "code": "INVALID_REQUEST",
            "message": "task_id 无效",
            "retryable": False,
        }


def test_盘符task_id_不探盘(
    client: TestClient, workspace_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """400 那一支必须**先于落点查找**：只要探了盘，这个探针就会炸成 500。"""

    def _must_not_probe(directory: Path | None) -> list[Path]:
        raise AssertionError(f"盘符 task_id 不该探盘：{directory!r}")

    monkeypatch.setattr(query_module, "landed_output_files", _must_not_probe)
    response = client.get("/api/generate/tasks/C:/query")
    assert response.status_code == 400, response.text


def test_斜杠task_id_根本到不了处理函数(
    client: TestClient, workspace_dir: Path
) -> None:
    """`%2F` 会被 Starlette **先解码再路由** ⇒ 路径段多出来 ⇒ 框架自己 404。

    这一条记的是**环境的实话**：带正斜杠的 id 连处理函数都进不去（那道防线在框架里），
    所以"不许拿 task_id 去拼路径"这条判据挡的是**另外那几种写法**（`.` / `..` / 反斜杠）。
    """
    sibling = workspace_dir / "secret" / "aaaa" / "leak.png"
    sibling.parent.mkdir(parents=True, exist_ok=True)
    sibling.write_bytes(b"leak")
    response = client.get("/api/generate/tasks/..%2F..%2Fsecret/query")
    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}


# ── 八、语言判据（前缀，不是等值）──────────────────────────────────


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("zh", NOT_FOUND_USER_MESSAGE_ZH),
        ("zh-CN", NOT_FOUND_USER_MESSAGE_ZH),
        ("zh-Hans", NOT_FOUND_USER_MESSAGE_ZH),
        ("zh_CN", NOT_FOUND_USER_MESSAGE_ZH),
        ("", NOT_FOUND_USER_MESSAGE_EN),
        ("en-US", NOT_FOUND_USER_MESSAGE_EN),
        # `startsWith("zh")` 是**大小写敏感**的（JS / Python 两边同）——`ZH` 不算中文。
        ("ZH-CN", NOT_FOUND_USER_MESSAGE_EN),
    ],
)
def test_语言判据是前缀且大小写敏感(lang: str, expected: str) -> None:
    """语言判据：`zh` 前缀、大小写敏感（`ZH` 不算中文）。"""
    assert query_module.task_not_found_user_message(lang) == expected


# ── 九、账本读面（本包新增的那一个口）──────────────────────────────


async def test_读面_文件不在_空表(workspace_dir: Path, queue_root: Path) -> None:
    """读面：文件不存在回空表（`GenerationLedger.read_active_records`）。"""
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    assert await ledger.read_active_records() == []


async def test_读面_坏文件_空表不抛(
    workspace_dir: Path, queue_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """读不出来／解析不出 ⇒ **空表 ＋ 留痕**、不抛（GET 不该 500；
    与 `GenerationLedger.read_queue_records` 用同一个判据）。"""
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    with caplog.at_level("WARNING"):
        assert await ledger.read_active_records() == []
    assert any("在途账本" in record.message for record in caplog.records), caplog.text


async def test_读面_schemaVersion为1的账本_按空表(
    workspace_dir: Path, queue_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`schemaVersion !== 2` 两支（v1 当空文件、其余 unknown）都回空表
    ——与 `GenerationLedger.collect_cancellation_records` 同一处置。"""
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schemaVersion": 1, "records": [active_record()]}),
        encoding="utf-8",
    )
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    with caplog.at_level("WARNING"):
        assert await ledger.read_active_records() == []
    assert any("schemaVersion" in record.message for record in caplog.records)


async def test_读面_裸常量字面量_按解析失败当空表(
    workspace_dir: Path, queue_root: Path
) -> None:
    """`JSON.parse` 对裸 `NaN` / `Infinity` 是**抛**的（JSON 规格里没有它们）；
    Python 的 `json.loads` 默认吃它们 ⇒ 必须显式拒（同 `read_queue_records`）。"""
    path = active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '{"schemaVersion": 2, "records": [{"taskId": NaN}]}', encoding="utf-8"
    )
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    assert await ledger.read_active_records() == []


async def test_读面_逐条原样_不替读侧判合规(
    workspace_dir: Path, queue_root: Path
) -> None:
    """读面回的就是文件里的 records（**不过滤**，过滤在读侧那些 reader 里）。

    所以一条"形状怪但没人判过"的记录也照样交出去——由调用方（本路由）自己挑。
    """
    records = [active_record(), {"taskId": "half-baked"}]
    write_active(workspace_dir, records)
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    assert await ledger.read_active_records() == records


async def test_读面_非对象记录_丢掉并留痕(
    workspace_dir: Path, queue_root: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """一条不是对象的记录：按防御性丢掉它并留痕，不让查询 500
    （工程规范底线第 5／7 条）。"""
    write_active(workspace_dir, [active_record(), "junk"])
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    with caplog.at_level("WARNING"):
        assert await ledger.read_active_records() == [active_record()]
    assert any("不是对象" in record.message for record in caplog.records)


# ── 十、接线缺口与 F 支哨兵 ────────────────────────────────────────


def test_没接引擎_500且不静默() -> None:
    """没有引擎（裸 app）时这条路由回 500 ＋ `INTERNAL_ERROR`，而不是 200/404 的谎话。

    Why 500：缺的是**服务端**那一半接线（调度员装 router 时还要有
    `app.state.canvas_group_executor.generate_engine`），把它报成 404 会让调用方
    去改一个没写错的 task_id。
    """
    bare = FastAPI()
    bare.include_router(generation_task_query_router)
    with TestClient(bare) as test_client:
        response = test_client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


def _engine_source() -> str:
    return (
        Path(__file__).resolve().parents[2] / "src" / "engines" / "comfyui_engine.py"
    ).read_text(encoding="utf-8")


def test_F支_worker状态failed_200逐字段与键序(
    client: TestClient, workspace_dir: Path
) -> None:
    """worker 快照式的终态失败 ⇒ **HTTP 200** ＋ `{ok:false, status:"failed",
    cloud_terminal:true, error, error_code, user_message?, retryable:false}`。

    `ok:false` 但 **HTTP 200** 是契约的一部分：调用方靠 `status`/`cloud_terminal`
    两格分流（HTTP 状态码只表示这次查询本身成功与否）。
    `retryable` 是 P-111b 追加的**末键**：终态失败固定 `false`。

    ★ 这里用 `backend:"cloud_worker"` 是承重的：F 判据必须在后端白名单**之前**，
    否则 worker 记录会先被 409b 拦掉（白名单当前只有 comfyui）。
    """
    record = failed_active_record(
        media_type="audio",
        backend="cloud_worker",
        status="failed",
        error="云端 worker 的 TTS job 失败：CUDA out of memory",
        error_code="JOB_FAILED",
        user_message="这次生成没有完成，请稍后重试。",
    )
    ledger_path = write_active(workspace_dir, [record])
    before = json.loads(ledger_path.read_text(encoding="utf-8"))
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == FAILED_KEYS, "键序按响应常量表，retryable 为末键"
    assert body == {
        "ok": False,
        "task_id": TASK_ID,
        "status": "failed",
        "cloud_terminal": True,
        "error": "云端 worker 的 TTS job 失败：CUDA out of memory",
        "error_code": "JOB_FAILED",
        "user_message": "这次生成没有完成，请稍后重试。",
        "node_id": "n1",
        "retryable": False,
    }
    # 清账本：终态失败按 `keep_record` 表的 terminal 那一族处置
    # （`clear_terminal_failure_record`）；查询支答完就把这条记录删掉。
    after = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert after.get("records") == [], before
    assert before.get("records"), "夹具没把记录写进去 = 这条用例没测到清账本"


def test_F支_worker失败无文案_用账本码兜底(
    client: TestClient, workspace_dir: Path
) -> None:
    """worker 只给了 `status:"failed"`、没给 `error` ⇒ 两格都落**兜底值**。

    兜底：`error` 落 `cloud terminal failure`，`error_code` 落 `cloud.terminal`；
    账本另带 `lastErrorCode` 时以账本码为准（账本终态判词里持久化下来的码）。
    `user_message` 是条件键，没有就**不出现**。
    """
    record = failed_active_record(
        task_id=TASK_ID,
        media_type="image",
        status="failed",
        lastErrorCode="EXECUTION_FAILED",
    )
    write_active(workspace_dir, [record])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == FAILED_KEYS_WITHOUT_MESSAGE
    assert body == {
        "ok": False,
        "task_id": TASK_ID,
        "status": "failed",
        "cloud_terminal": True,
        "error": FAILED_DEFAULT_ERROR,
        "error_code": "EXECUTION_FAILED",
        "node_id": "n1",
        "retryable": False,
    }
    assert ledger_record_ids(workspace_dir) == []


# ── 十一、P-385：回体带节点身份（失败卡要能「重试／定位产出卡」）──────
#
# 背景：成片台拿 `task_id` 查到失败后，卡片上的「重试」要调
# `POST /api/generation/retry`（入参 `node_id`）、「定位产出卡」要走画布定位通道
# （入参也是 `node_id`）。查询口只回 `task_id` 时，前端拿不到节点身份 ⇒ 只能造假按钮。
# 账本记录里本来就有这一格（`request.replace_node_id`，引擎/提交口写下的就是它），
# 所以修法只是**把已有事实带出来**，不新增存储。


def test_P385_P支_记录带节点id_回体带node_id(
    client: TestClient, workspace_dir: Path
) -> None:
    """P 支：在途记录带 `request.replace_node_id` ⇒ 回体带同一个 `node_id`。

    这是"处理中也能定位到产出它的卡片"的那一格；值必须与记录完全相同（不猜、不改写）。
    """
    write_active(workspace_dir, [active_record(node_id="n-p385")])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "processing"
    assert body["node_id"] == "n-p385"


def test_P385_F支_记录带节点id_回体带node_id(
    client: TestClient, workspace_dir: Path
) -> None:
    """F 支：终态失败记录带节点 id ⇒ 失败回体带 `node_id`（失败卡的真按钮就靠它）。

    ★ 次序承重：`node_id` 必须在**清账本之前**从这条记录读出来——F 支答完会删记录
    （`clear_terminal_failure_record`），删完再想拿就取不到了。
    """
    write_active(
        workspace_dir,
        [failed_active_record(status="failed", error="boom", node_id="n-fail")],
    )
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "failed"
    assert body["node_id"] == "n-fail"
    assert ledger_record_ids(workspace_dir) == [], "F 支答完仍要清账本（行为不变）"


def test_P385_记录没有节点id_不造该键(
    client: TestClient, workspace_dir: Path
) -> None:
    """记录上没有节点身份 ⇒ `node_id` 键**不出现**（不是空串、不是猜的 id）。

    前端据此不画「重试／定位产出卡」——宁可如实说"缺节点 id"，也不发一条必被
    `Node not found` 拒掉的假请求。
    """
    write_active(
        workspace_dir,
        [failed_active_record(status="failed", error="boom", node_id=None)],
    )
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["status"] == "failed"
    assert "node_id" not in body

    # P 支与 F 支共用同一个提取件（两条支路判据一致）。
    write_active(workspace_dir, [active_record(node_id=None)])
    processing = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert processing["status"] == "processing"
    assert "node_id" not in processing


def test_P385_载荷没带节点id时_认占位卡那一格(
    client: TestClient, workspace_dir: Path
) -> None:
    """`request` 里没有节点身份时，改用历史归档留下的兜底 `placeholderId`。

    Why 与历史归档**共用一个提取件**（`generation_ledger.record_node_id`）：两处要是
    各挑一套判据，同一张卡在查询口和历史里会指向两个节点。这里造的是外部 worker
    记录可能出现的现场（占位卡 id），不是本仓写入方当前会产出的形状。
    """
    record = failed_active_record(status="failed", error="boom", node_id=None)
    record["placeholderId"] = "n-placeholder"
    write_active(workspace_dir, [record])
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["node_id"] == "n-placeholder"


def test_F支_没有error也没账本码_用cloud点terminal兜底(
    client: TestClient, workspace_dir: Path
) -> None:
    """`status:"failed"` 之外什么都没有 ⇒ `error_code` 落兜底 `"cloud.terminal"`。"""
    write_active(workspace_dir, [failed_active_record(status="failed")])
    body = client.get(f"/api/generate/tasks/{TASK_ID}/query").json()
    assert body["error"] == FAILED_DEFAULT_ERROR
    assert body["error_code"] == FAILED_DEFAULT_ERROR_CODE
    assert ledger_record_ids(workspace_dir) == []


def test_F支_账本终态判词_答F但坏账本拒清_记录留着(
    client: TestClient, workspace_dir: Path
) -> None:
    """`lastFailureDisposition:"terminal"` 也是终态判词 ⇒ 答 F。

    ★ 但清账本这一步会被账本**自己**拒绝：`"terminal"` 不在读侧白名单里
    （`canvas/generation_sweep.py` 的 `is_active_ownership_record`），
    `src/engines/generation_ledger.py` 的 `_assert_writable` 把整份盘判 unknown
    并拒绝覆盖（fail-closed）⇒ 记录留着、查询仍答 F（事实不丢）。这条把"认得出、清不动"
    的边界钉住——**不是**测试迁就实现：账本拒写是有意的安全行为。
    """
    record = failed_active_record(
        task_id=TASK_ID,
        lastFailureDisposition="terminal",
        lastErrorCode="TIMED_OUT",
    )
    write_active(workspace_dir, [record])
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "failed"
    assert body["cloud_terminal"] is True
    assert body["error_code"] == "TIMED_OUT"
    assert body["error"] == FAILED_DEFAULT_ERROR
    assert ledger_record_ids(workspace_dir) == [f"audio:{TASK_ID}"], (
        "坏账本（terminal 判词）必须被 fail-closed 拒绝覆盖——清不掉就留着"
    )


def test_F支_表里留的判词不答失败(
    client: TestClient, workspace_dir: Path
) -> None:
    """`keep_record` 表里「留」的四族判词 ⇒ **不是终态**，仍答 processing、记录不动。

    表：`local_transient` ⇒ 留（本地物化没落地）；
    `cloud_transient` / `unknown_after_submit` / `shutdown` ⇒ 留（云端可能还在跑）。
    这几格即便同时带了 worker 的 `status:"failed"`，也以账本判词为准——否则等于
    用一次查询把"可能要恢复的记录"删掉（恢复编排就永远看不到它了）。
    """
    for disposition in (
        "cloud_transient",
        "unknown_after_submit",
        "local_transient",
        "shutdown",
    ):
        record = failed_active_record(
            status="failed",
            lastFailureDisposition=disposition,
            lastErrorCode="WAIT_LOST_TRACK",
        )
        ledger_path = write_active(workspace_dir, [record])
        before = ledger_path.read_bytes()
        response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
        assert response.status_code == 200, (disposition, response.text)
        body = response.json()
        assert list(body.keys()) == PROCESSING_KEYS, disposition
        assert body["status"] == "processing", disposition
        assert ledger_path.read_bytes() == before, f"{disposition} 那一格不该动账本"


def test_F支_清账本只清自己那条(
    client: TestClient, workspace_dir: Path
) -> None:
    """清的是**这条任务**的记录（按记录 id 删），别人的留着不动。"""
    write_active(
        workspace_dir,
        [
            failed_active_record(status="failed", error="boom"),
            active_record(task_id="other-task", node_id="n2"),
        ],
    )
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code == 200
    assert ledger_record_ids(workspace_dir) == ["image:other-task"]
    assert (
        client.get("/api/generate/tasks/other-task/query").json()["status"]
        == "processing"
    )


def test_F支_清完之后再查_落404(
    client: TestClient, workspace_dir: Path
) -> None:
    """终态失败是**一次性**答案：清掉记录后第二次查询落 404（记录删掉之后
    就没有可查的痕；客户端拿到 `status:"failed"` 即停止轮询）。
    """
    write_active(workspace_dir, [failed_active_record(status="failed", error="boom")])
    first = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert first.status_code == 200 and first.json()["status"] == "failed"
    second = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert second.status_code == 404, second.text
    assert second.json()["error_code"] == "TASK_NOT_FOUND"
    history = client.get(f"/api/generate/tasks/{TASK_ID}/history")
    assert history.status_code == 200, history.text
    assert history.json()["terminalStatus"] == "failed"
    assert history.json()["error"] == "boom"


def test_F支_无记录无产物仍是404_不凭空编失败(
    client: TestClient, workspace_dir: Path
) -> None:
    """F 只认**记录上已有的**终态判词：什么都没有时仍是 404，不发明失败。

    这是"不得把失败伪装成 processing"的另一面：也不许把"查无此任务"伪装成失败。
    """
    response = client.get(f"/api/generate/tasks/{TASK_ID}/query")
    assert response.status_code == 404, response.text
    body = response.json()
    assert "status" not in body
    assert "cloud_terminal" not in body


def test_哨兵_引擎不产终态失败痕_F由查询口消费外部记录() -> None:
    """F 支已实现；这条哨兵只守**引擎那一侧**的口径：引擎不留终态失败记录。

    引擎**留下来的**在途记录只有两个相位（`cloud_pending` /
    `local_materialization_pending`，都不是终态失败），"判得清的终态"一律
    `_OUTCOME_CLEAR`（`src/engines/comfyui_engine.py` 模块头写明的口径）。扫
    `src/engines/comfyui_engine.py` 的 AST：`RecoveryOutcome(keep_record=True, …)`
    的 `recovery_phase` 必须正好是那两个。

    ★ 引擎哪天开始**留**终态失败，那是好消息（F 有了自己的持久痕）；但那时要回来
    把这条哨兵的期望改掉，并确认 A4 的判据认得它写下的字段。
    """
    tree = ast.parse(_engine_source())
    kept_phases: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None)
        if name not in {"RecoveryOutcome"}:
            continue
        keywords = {keyword.arg: keyword for keyword in node.keywords}
        keep = keywords.get("keep_record")
        phase = keywords.get("recovery_phase")
        if keep is None or phase is None:
            continue
        if not (isinstance(keep.value, ast.Constant) and keep.value.value is True):
            continue
        # 相位常量在引擎里是 import 进来的（`Name`）——写成 `模块.常量` 也认。
        assert isinstance(phase.value, (ast.Name, ast.Attribute)), ast.unparse(phase.value)
        kept_phases.add(ast.unparse(phase.value).rsplit(".", 1)[-1])
    assert kept_phases, "扫不到保留点 = 这条哨兵什么都没测"
    assert kept_phases == {
        "RECOVERY_PHASE_CLOUD_PENDING",
        "RECOVERY_PHASE_LOCAL_MATERIALIZATION_PENDING",
    }, kept_phases


def test_F形状在本模块有产出_哨兵已撤() -> None:
    """F 形状（`status:"failed"` ＋ `cloud_terminal`）在本模块里**必须**存在。

    这一条是上一条哨兵的替换件（"实现 F 必须把哨兵改成 F 可达的新契约，
    不许留着哨兵又偷偷实现"）：扫 AST，`cloud_terminal` / `failed` 两个字符串与
    `STATUS_FAILED` 这个名字都应当在册。
    """
    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "server"
        / "routers"
        / "generation_task_query.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    string_literals = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert "cloud_terminal" in string_literals
    assert "failed" in string_literals
    assert any(
        isinstance(node, ast.Name) and node.id == "STATUS_FAILED"
        for node in ast.walk(tree)
    )


def test_哨兵_读的是真机那份引擎源码() -> None:
    """上一条的底座：扫的是**本仓那一份** `src/engines/comfyui_engine.py`。"""
    source = _engine_source()
    assert "_keep_cloud_pending" in source
    assert "\\.venv" not in source


def test_没有账号鉴权门(client: TestClient, workspace_dir: Path) -> None:
    """本路由**没有鉴权门**：不需要任何 authorization 头。

    ★ **只断言请求头不足以证明没有门**（给路由加一个真 401 门时本条必须红）：
    只看"这一发请求的**请求头**里没有 authorization"——那是**客户端**
    的事实，对**服务端**有没有门一无所知。所以本用例走两条腿，缺一条就拦不住一种走法：

    ① **行为面**：一个**什么头都不带**的裸请求要拿到真答案（200 ＋ `status:"processing"`）
       ——服务端真装了门（含中间件层装的）这里必然不是 200；
    ② **源码面**：本模块里**没有任何鉴权件**（AST：`Depends` / `Security` / `HTTPException`
       三个名字零命中；`status_code=401|403` 的响应构造也零命中）。
    """
    write_active(workspace_dir, [active_record()])
    bare = client.get(f"/api/generate/tasks/{TASK_ID}/query", headers={})
    assert bare.status_code == 200, bare.text
    assert bare.json()["status"] == "processing"

    source = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "server"
        / "routers"
        / "generation_task_query.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(source)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    auth_names = names & {"Depends", "Security", "HTTPException"}
    assert not auth_names, f"本模块里出现了鉴权件：{sorted(auth_names)}"
    guarded = [
        node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.keyword)
        and node.arg == "status_code"
        and isinstance(node.value, ast.Constant)
        and node.value.value in (401, 403)
    ]
    assert guarded == [], f"本模块里出现了 401/403 响应构造：{guarded}"


def test_不写画布_画布文件不被创建(client: TestClient, workspace_dir: Path) -> None:
    """v1 纯读的第二个证人：查询不碰画布。"""
    canvas_path = workspace_dir / "canvas.json"
    before = canvas_path.read_bytes() if canvas_path.exists() else None
    write_active(workspace_dir, [active_record()])
    write_output(workspace_dir)
    assert client.get(f"/api/generate/tasks/{TASK_ID}/query").status_code in (200, 404)
    after = canvas_path.read_bytes() if canvas_path.exists() else None
    assert after == before


def test_查询只写缓存库_不写画布与账本(
    client: TestClient, workspace_dir: Path
) -> None:
    """4-A 起这条口不再"一个字节都不写"：**只允许**落结果缓存那一族文件。

    ★ 这一条钉的不是"查询不落任何新文件"那种纯读口径——4-A 只补缓存那一件 ⇒
      钉住的判据收窄成：
      - 新文件**只能**是 `.stardust/generation-cache.sqlite` 及其 WAL/SHM 兄弟；
      - 账本与画布**字节级不变**。

    ★ 顺序：先把夹具摆好（账本 ＋ 一份产物）**再**取快照——比的是"查询往盘上写了什么"。
    """
    ledger_path = write_active(workspace_dir, [active_record()])
    ledger_before = ledger_path.read_bytes()
    canvas_path = workspace_dir / "canvas.json"
    canvas_before = canvas_path.read_bytes() if canvas_path.exists() else None
    write_output(workspace_dir)
    before = {path for path in workspace_dir.rglob("*") if path.is_file()}
    client.get(f"/api/generate/tasks/{TASK_ID}/query")
    client.get("/api/generate/tasks/no-such/query")
    after = {path for path in workspace_dir.rglob("*") if path.is_file()}
    new_files = after - before
    assert all(
        path.parent == workspace_dir / ".stardust"
        and path.name.startswith(GENERATION_CACHE_FILENAME)
        for path in new_files
    ), sorted(str(path) for path in new_files)
    assert ledger_path.read_bytes() == ledger_before
    after_canvas = canvas_path.read_bytes() if canvas_path.exists() else None
    assert after_canvas == canvas_before

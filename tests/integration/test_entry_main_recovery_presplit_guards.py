"""pre-split #3：启动守卫三条分支的**真入口 `entry.main` 串联**。

## 缺口是什么

pre-split 报告 #3 列的启动期行为里，「节点已完成/终态 ⇒ 丢账」已有真入口用例
（`test_entry_main_recovery.py` 的过时记录），但下面三条**没有** entry.main 级用例：

| 分支 | 产品判据（`generation_recovery.py` / `generation_recovery_task.py`） |
|---|---|
| `boot_limit=20` | 启动轮只取账本前 20 条（`MAX_RECOVERIES_PER_BOOT`），第 21 条留到下一轮 |
| 缓存短路 | `_cache_hit` ⇒ 只清账/清回执，**不查云端、不物化** |
| 账本 unknown | `read_active_generation_ownership` 判 unknown ⇒ fail-closed，一条都不恢复 |

三条都只在 `entry.main` 打开的恢复编排里发生（`create_app` 缺省 `generation_recovery=False`），
所以必须走真入口（`server_factory` 起的就是 `entry.main` 真进程）。

## 本文件的三条用例

1. **`test_启动轮只恢复前20条_第21条留账`**：盘上 21 条可恢复记录（21 个 loading
   占位），假 ComfyUI 每次 `/history` 都回 success。启动轮应只收口前 20 条：账本恰剩
   **第 21 条**、画布有 20 枚媒体节点、`/view` 恰 20 次；日志里有
   「在途记录 21 条，本轮恢复 20 条」（阈值 20 钉成 `BOOT_LIMIT` 常量，实现改数就红）。
2. **`test_缓存命中只清账清回执_不查云端不物化`**：预先在
   `<ws>/.stardust/generation-cache.sqlite` 写好这一 task 的成功行。启动轮应走缓存短路：
   账本清空、回执清掉，但节点**仍是 loading**、没有媒体节点/边、假 ComfyUI 一次都没
   被访问（缓存命中时云端查询这一步根本不该发生）。
3. **`test_账本判unknown_fail_closed_一条都不恢复`**：账本里混一条**不合
   `is_active_ownership_record`** 的记录（缺 `backend`/`taskId` 等）＋一条合法记录。
   `read_active_generation_ownership` 见一条不合判据就整份判 `unknown`，启动轮必须
   一条都不恢复：合法那条仍在账本、节点仍 loading、云端零请求；日志有
   「在途账本状态 unknown」与「在途记录 1 条，本轮恢复 1 条」（候选数算出来了、但被
   守卫拦下）。

## 哪一改动会让它们变红

- 去掉 `boot_limit` 截断（21 条全恢复）⇒ 用例 1 的账本/媒体节点计数红；
- 缓存短路改成"命中还去查云端/物化" ⇒ 用例 2 的调用计数或节点面红；
- 去掉 `recover_guarded` 第 1 步的 fail-closed ⇒ 用例 3 会去请求哑/假 ComfyUI 并把
  合法记录收口 ⇒ 账本面红（且日志里那句 unknown 不再出现）。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from canvas.generation_result_cache import (
    CACHE_KIND_GENERATE,
    CACHE_SOURCE_UNKNOWN,
    CACHE_STATUS_SUCCEEDED,
    GenerationResultCache,
)
from tests.integration.recovery_http_support import (
    FakeComfyUI,
    active_record,
    canvas_file,
    media_nodes,
    nodes_by_id,
    placeholder_node,
    read_active_records,
    read_cache_row,
    receipt_of,
    wait_until,
    write_active_records,
    write_canvas_file,
)

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
MODEL_ID: Final = "m-presplit"

# 启动轮上限 `MAX_RECOVERIES_PER_BOOT = 20`。**字面量**钉在这里——实现改数就红。
BOOT_LIMIT: Final = 20
SEEDED_RECORDS: Final = BOOT_LIMIT + 1

CACHE_TASK_ID: Final = "task-presplit-cache-hit"
UNKNOWN_TASK_ID: Final = "task-presplit-unknown"
# 结果缓存里的 media_type 是自由字符串（`generation_result_cache.py` 只钉了 `unknown`
# 那一格）；成功行按引擎的同一写法落 `image`。
CACHE_MEDIA_TYPE_IMAGE: Final = "image"


def _seed_records_and_nodes(
    workspace: Path, *, task_ids: list[str], node_prefix: str
) -> list[str]:
    """按给定 task id 摆账本 ＋ 画布占位；节点 id 按序号生成，返回 node id 表。"""
    records: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    node_ids: list[str] = []
    for index, task_id in enumerate(task_ids, start=1):
        node_id = f"{node_prefix}-{index}"
        node_ids.append(node_id)
        records.append(
            active_record(
                task_id=task_id,
                node_id=node_id,
                attempts=0,
                model_id=MODEL_ID,
            )
        )
        nodes.append(
            placeholder_node(node_id=node_id, task_id=task_id, model_id=MODEL_ID)
        )
    write_active_records(workspace, records)
    write_canvas_file(workspace, canvas_file(nodes=nodes))
    return node_ids


def _canvas(server: Any) -> dict[str, Any]:
    """每一探都新建连接（Windows keep-alive 复用会撞 WinError 10054）。"""
    with server.client() as probe:
        response = probe.get(CANVAS_ROUTE)
    assert response.status_code == 200, response.text
    return response.json()


def _materialized_nodes(canvas: dict[str, Any]) -> list[dict[str, Any]]:
    """恢复物化出来的媒体节点：带 `assetId` 的那些（占位节点没有这一格）。"""
    return [
        node
        for node in canvas.get("nodes", [])
        if isinstance(node, dict) and isinstance(node.get("assetId"), str) and node["assetId"]
    ]


def test_启动轮只恢复前20条_第21条留账(server_factory: Any, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    task_ids = [f"task-boot-limit-{index}" for index in range(1, SEEDED_RECORDS + 1)]
    _seed_records_and_nodes(workspace, task_ids=task_ids, node_prefix="node-boot-limit")
    last_task_id = task_ids[-1]

    fake = FakeComfyUI(output_bytes=b"\x89PNG-boot-limit", output_filename="boot.png")
    try:
        server = server_factory(
            workspace,
            comfyui_base_url=fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def boot_round_settled() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records is None or len(records) != 1:
                return None
            if records[0].get("taskId") != last_task_id:
                return None
            try:
                canvas = _canvas(server)
            except httpx.TransportError:
                return None
            produced = _materialized_nodes(canvas)
            if len(produced) < BOOT_LIMIT:
                return None
            return {"canvas": canvas, "records": records}

        settled = wait_until(
            boot_round_settled,
            description=f"启动轮收口前 {BOOT_LIMIT} 条、账本恰剩第 {SEEDED_RECORDS} 条",
            server=server,
            timeout_seconds=120.0,
        )
        records = settled["records"]
        canvas = settled["canvas"]

        # ① 账本：恰剩第 21 条（boot_limit 之后的那些没被这一轮碰）。
        assert len(records) == 1, records
        assert records[0]["taskId"] == last_task_id, records
        assert records[0]["recoveryPhase"] == "cloud_pending", records
        assert records[0]["attempts"] == 0, records

        # ② 已恢复面：前 20 张占位卡各自**原地回填**（带 assetId）、无派生边；
        #    第 21 张没被这一轮碰过（仍没有 assetId）。
        produced = _materialized_nodes(canvas)
        assert len(produced) == BOOT_LIMIT, (len(produced), canvas["nodes"])
        assert canvas["edges"] == [], canvas["edges"]
        untouched = nodes_by_id(canvas)[f"node-boot-limit-{SEEDED_RECORDS}"]
        assert "assetId" not in untouched, untouched

        # ③ HTTP 面：20 次取货；只查历史、不重提交。
        assert fake.view_calls == BOOT_LIMIT, fake.request_paths
        assert fake.history_calls == BOOT_LIMIT, fake.request_paths
        assert fake.prompt_calls == 0, fake.request_paths

        # ④ 日志里出现：候选 21 条、本轮只恢复 20 条。
        log_tail = server.log_tail(lines=300)
        assert (
            f"在途记录 {SEEDED_RECORDS} 条，本轮恢复 {BOOT_LIMIT} 条" in log_tail
        ), log_tail
    finally:
        fake.close()


def test_缓存命中只清账清回执_不查云端不物化(server_factory: Any, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    [node_id] = _seed_records_and_nodes(
        workspace, task_ids=[CACHE_TASK_ID], node_prefix="node-presplit-cache"
    )

    # 预置结果缓存：这一 task 已经成功过（崩溃窗口：缓存写了、账本还没清）。
    # `GenerationResultCache.attach` 的判据是"产物真在盘上"（`_files_exist`）——
    # 所以先把那份产物落出来，否则 attach 静默回 False、缓存行根本不写。
    cached_output = workspace / "output_files" / "comfyui" / CACHE_TASK_ID / "cached.png"
    cached_output.parent.mkdir(parents=True, exist_ok=True)
    cached_output.write_bytes(b"\x89PNG-presplit-cached")
    cache = GenerationResultCache(workspace)
    try:
        cache.attach(
            cache_key=CACHE_TASK_ID,
            kind=CACHE_KIND_GENERATE,
            source=CACHE_SOURCE_UNKNOWN,
            media_type=CACHE_MEDIA_TYPE_IMAGE,
            status=CACHE_STATUS_SUCCEEDED,
            request={"backend": "comfyui", "model_id": MODEL_ID},
            response={
                "result": {
                    "ok": True,
                    "prompt_id": CACHE_TASK_ID,
                    "outputs": [str(cached_output)],
                },
                "asset": {"path": str(cached_output), "paths": [str(cached_output)]},
            },
        )
    finally:
        cache.close()
    assert read_cache_row(workspace, CACHE_TASK_ID) is not None

    fake = FakeComfyUI(output_bytes=b"\x89PNG-should-not-be-fetched")
    try:
        server = server_factory(
            workspace,
            comfyui_base_url=fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def short_circuit_settled() -> dict[str, Any] | None:
            records = read_active_records(workspace)
            if records != []:
                return None
            try:
                canvas = _canvas(server)
            except httpx.TransportError:
                return None
            node = nodes_by_id(canvas)[node_id]
            if receipt_of(node) is not None:
                return None
            return {"canvas": canvas, "node": node}

        settled = wait_until(
            short_circuit_settled,
            description="缓存短路：账本清空、回执清掉",
            server=server,
        )
        canvas = settled["canvas"]
        node = settled["node"]

        # ① 只清账/清回执：节点仍是 loading，没有物化任何东西。
        assert node["data"]["status"] == "loading", node
        assert media_nodes(canvas, placeholder_id=node_id) == [], canvas["nodes"]
        assert canvas["edges"] == [], canvas["edges"]

        # ② 零云端访问：缓存命中在查云端之前短路。
        assert fake.history_calls == 0, fake.request_paths
        assert fake.prompt_calls == 0, fake.request_paths
        assert fake.view_calls == 0, fake.request_paths

        # ③ 缓存行还在（短路只消费、不删除）。
        cached = read_cache_row(workspace, CACHE_TASK_ID)
        assert cached is not None, "缓存命中后被删掉了"
        assert cached[2]["result"]["prompt_id"] == CACHE_TASK_ID, cached
    finally:
        fake.close()


def test_账本判unknown_fail_closed_一条都不恢复(
    server_factory: Any, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    [node_id] = _seed_records_and_nodes(
        workspace, task_ids=[UNKNOWN_TASK_ID], node_prefix="node-presplit-unknown"
    )
    # 混进一条**不合 `is_active_ownership_record`** 的记录：读侧见一条不合判据就整份
    # 判 unknown（`generation_sweep.py::read_active_generation_ownership`）。
    valid_records = read_active_records(workspace)
    assert valid_records is not None and len(valid_records) == 1
    write_active_records(
        workspace,
        [
            *valid_records,
            {"schemaVersion": 2, "id": "image:broken-presplit", "mediaType": "image"},
        ],
    )

    fake = FakeComfyUI(output_bytes=b"\x89PNG-unknown-should-not-be-fetched")
    try:
        server = server_factory(
            workspace,
            comfyui_base_url=fake.base_url,
            extra_env={"PYTHONIOENCODING": "utf-8"},
        )

        def guard_logged() -> bool:
            log_tail = server.log_tail(lines=300)
            return "在途账本状态 unknown" in log_tail and "fail-closed" in log_tail

        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline and not guard_logged():
            time.sleep(0.1)
        log_tail = server.log_tail(lines=300)
        assert "在途账本状态 unknown" in log_tail, log_tail
        assert "fail-closed" in log_tail, log_tail

        # 守卫之后再看一眼：账本两条都在、节点仍 loading、云端零请求。
        records = read_active_records(workspace)
        assert records is not None and len(records) == 2, records
        assert {record.get("id") for record in records} == {
            f"image:{UNKNOWN_TASK_ID}",
            "image:broken-presplit",
        }, records

        canvas = _canvas(server)
        node = nodes_by_id(canvas)[node_id]
        assert node["data"]["status"] == "loading", node
        assert receipt_of(node) is not None, node
        assert media_nodes(canvas, placeholder_id=node_id) == [], canvas["nodes"]

        assert fake.history_calls == 0, fake.request_paths
        assert fake.prompt_calls == 0, fake.request_paths
        assert fake.view_calls == 0, fake.request_paths

        # 候选数是真算出来的（1 条合法），只是被守卫拦下了——证明走到守卫而不是没扫到。
        assert f"在途记录 1 条，本轮恢复 1 条" in log_tail, log_tail
    finally:
        fake.close()

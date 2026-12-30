"""P-315：群组执行器**按画布边解析上游参考**的真接缝（2026-10-27 e1）。

## 被测承诺（用户话）

拉一条「上游卡 → 生成卡」的边，**节点上没有持久化 id**，群组跑起来也要带上参考。
P-297 只接了文本桶；P-315 把图/视频/音频三桶按同一取法接上。

## 真假边界

| 层 | 真/假 | 说明 |
|---|---|---|
| `canvas.json` | **真** | 落盘到临时工作区，由 `Canvas` 自己读 |
| `Vault` 资产解析 | **真** | 真工作区文件 ＋ 真资产行 |
| `CanvasGroupExecutor.dispatch_node` | **真** | 走 `_reference_paths` → `_live_upstream_paths` |
| `_EXECUTION_CANVAS` 快照 | **真** | 与 `execute_node` 同一处 ContextVar 语义 |
| **`run_generator`** | **假（唯一替身）** | 它是**引擎边界**；记录收到的四桶 |

## 四格＋一反格（第 20 条：写清"怎么红"）

1. **边 only**：上游只给 `assetId`、不给 `data.path` ⇒ 四桶里的图桶**含**真路径；
2. **持久化 only**：无边、只有 `referenceImageIds` ⇒ 仍含（证明没把旧路删了）；
3. **同源去重**：边与持久化指向同一张 ⇒ 该路径**只出现一次**；
4. **边在前**：边指 A、持久化指 B ⇒ 顺序 **[A, B]**；
5. **反格**：什么都没有 ⇒ 四桶**全空**（证明路径不是写死的常量）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from canvas.asset_center.workspace_path import WorkspacePaths
from canvas.group_execution import CanvasGroupExecutor, _EXECUTION_CANVAS
from canvas.service import Canvas
from canvas.vault import Vault
from engines.vault_assets import VaultAssets

BACKEND_SENTINEL = "local-seam-backend"
PROMPT = "画一只猫"

# ★ 必须是 UUID：画布服务会把非 UUID 的节点 id **改写成 UUID**（实测），
# 手写短 id 会让"写进去的 id"与"读回来的 id"对不上，边就解析不到。
SOURCE_ID = "11111111-1111-4111-8111-111111111111"
TARGET_ID = "22222222-2222-4222-8222-222222222222"

EDGE_IMAGE = "media/from-edge.png"
PERSISTED_IMAGE = "media/from-persisted.png"


def _make_workspace(tmp_path: Path) -> tuple[Path, Canvas, dict[str, str]]:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    for relative in (EDGE_IMAGE, PERSISTED_IMAGE):
        (workspace / relative).write_bytes(b"png-bytes")

    vault = Vault(workspace)
    edge_record = vault.enroll_asset(str(workspace / EDGE_IMAGE)).record
    persisted_record = vault.enroll_asset(str(workspace / PERSISTED_IMAGE)).record
    assert edge_record is not None and persisted_record is not None

    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "workflow", "nodes": [], "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    return workspace, service, {
        "edge": str(edge_record["id"]),
        "persisted": str(persisted_record["id"]),
    }


def _write_canvas(service: Canvas, canvas: dict[str, Any]) -> None:
    service._canvas_path.write_text(
        json.dumps(canvas, ensure_ascii=False), encoding="utf-8"
    )


def _target_node(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": TARGET_ID,
        "type": "image",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {"backend": BACKEND_SENTINEL, "prompt": PROMPT, **data},
    }


def _run_dispatch(
    workspace: Path, service: Canvas
) -> dict[str, tuple[list[str], list[str], list[str], list[str]]]:
    """真执行器跑一次 dispatch；只把 `run_generator` 换成记录器。

    ★ 目标节点**从读回的画布里取**（与 `execute_node` 同法）：画布服务在读取时会
    重建生成节点的 id（非 UUID／被占用的 id 都会被换掉，实测），用调用方手写的
    dict 去 dispatch 会与画布里的 id 对不上，边就解析不到——那是夹具错，不是产品。
    """
    executor = CanvasGroupExecutor(
        canvas_service=service,
        assets=VaultAssets(service.vault),
        workspace_path=WorkspacePaths(str(workspace)),
    )
    recorded: dict[str, tuple[list[str], list[str], list[str], list[str]]] = {}

    async def _record(
        node: Any,
        backend: str,
        model_id: str,
        prompt: str,
        display_prompt: str,
        params: dict[str, str],
        image_paths: list[str],
        video_paths: list[str],
        audio_paths: list[str],
        text_paths: list[str],
        filename: str,
    ) -> dict[str, Any]:
        recorded["paths"] = (image_paths, video_paths, audio_paths, text_paths)
        return {"nodeId": node.get("id"), "ok": True}

    executor.run_generator = _record  # type: ignore[method-assign]

    async def _go() -> None:
        canvas = await service.get_canvas()
        nodes = canvas.get("nodes") if isinstance(canvas, dict) else []
        target = next(
            (item for item in nodes if item.get("id") != SOURCE_ID), None
        )
        assert target is not None, "画布里找不到目标节点"
        token = _EXECUTION_CANVAS.set(canvas)
        try:
            await executor.dispatch_node(target)
        finally:
            _EXECUTION_CANVAS.reset(token)

    asyncio.run(_go())
    assert "paths" in recorded, "dispatch 没走到引擎边界——判据载体缺失"
    return recorded


def test_边only_上游只给资产id_图桶仍拿到真路径(
    tmp_path: Path,
) -> None:
    workspace, service, ids = _make_workspace(tmp_path)
    _write_canvas(
        service,
        {
            "version": 1,
            "mode": "workflow",
            "nodes": [
                # ★ 只给 assetId，**不给 data.path**——这正是 P-315 要兜的那一格。
                {
                    "id": SOURCE_ID,
                    "type": "image",
                    "positions": {"workflow": {"x": 0, "y": 0}},
                    "data": {},
                    "assetId": ids["edge"],
                },
                _target_node({}),
            ],
            "edges": [
                {"id": "e1", "type": "default", "source": SOURCE_ID, "target": TARGET_ID}
            ],
        },
    )

    recorded = _run_dispatch(workspace, service)
    image_paths = recorded["paths"][0]
    assert any(path.endswith("from-edge.png") for path in image_paths), (
        f"边上的上游卡没被解析进图桶：{image_paths!r}"
    )


def test_持久化only_无边仍拿到路径(tmp_path: Path) -> None:
    workspace, service, ids = _make_workspace(tmp_path)
    _write_canvas(
        service,
        {
            "version": 1,
            "mode": "workflow",
            "nodes": [_target_node({"referenceImageIds": [ids["persisted"]]})],
            "edges": [],
        },
    )

    recorded = _run_dispatch(workspace, service)
    image_paths = recorded["paths"][0]
    assert any(path.endswith("from-persisted.png") for path in image_paths), (
        f"持久化参考没被解析：{image_paths!r}"
    )


def test_同源去重_边与持久化同指一张只出现一次(tmp_path: Path) -> None:
    workspace, service, ids = _make_workspace(tmp_path)
    node = _target_node({"referenceImageIds": [ids["edge"]]})
    _write_canvas(
        service,
        {
            "version": 1,
            "mode": "workflow",
            "nodes": [
                {
                    "id": SOURCE_ID,
                    "type": "image",
                    "positions": {"workflow": {"x": 0, "y": 0}},
                    "data": {"path": EDGE_IMAGE},
                    "assetId": ids["edge"],
                },
                node,
            ],
            "edges": [
                {"id": "e1", "type": "default", "source": SOURCE_ID, "target": TARGET_ID}
            ],
        },
    )

    recorded = _run_dispatch(workspace, service)
    image_paths = recorded["paths"][0]
    assert sum(1 for path in image_paths if path.endswith("from-edge.png")) == 1, (
        f"同一张图出现多次（去重失效）：{image_paths!r}"
    )


def test_边在前_边A持久化B顺序为AB(tmp_path: Path) -> None:
    workspace, service, ids = _make_workspace(tmp_path)
    node = _target_node({"referenceImageIds": [ids["persisted"]]})
    _write_canvas(
        service,
        {
            "version": 1,
            "mode": "workflow",
            "nodes": [
                {
                    "id": SOURCE_ID,
                    "type": "image",
                    "positions": {"workflow": {"x": 0, "y": 0}},
                    "data": {"path": EDGE_IMAGE},
                    "assetId": ids["edge"],
                },
                node,
            ],
            "edges": [
                {"id": "e1", "type": "default", "source": SOURCE_ID, "target": TARGET_ID}
            ],
        },
    )

    recorded = _run_dispatch(workspace, service)
    image_paths = recorded["paths"][0]
    edge_index = next(
        (i for i, path in enumerate(image_paths) if path.endswith("from-edge.png")), None
    )
    persisted_index = next(
        (i for i, path in enumerate(image_paths) if path.endswith("from-persisted.png")),
        None,
    )
    assert edge_index is not None and persisted_index is not None, image_paths
    assert edge_index < persisted_index, f"边应当排在持久化之前：{image_paths!r}"


def test_反格_什么都没有四桶全空(tmp_path: Path) -> None:
    workspace, service, _ids = _make_workspace(tmp_path)
    node = _target_node({})
    _write_canvas(
        service,
        {"version": 1, "mode": "workflow", "nodes": [node], "edges": []},
    )

    recorded = _run_dispatch(workspace, service)
    image_paths, video_paths, audio_paths, text_paths = recorded["paths"]
    assert (image_paths, video_paths, audio_paths, text_paths) == ([], [], [], []), (
        f"没有任何参考却拿到了路径（说明是写死的）：{recorded['paths']!r}"
    )

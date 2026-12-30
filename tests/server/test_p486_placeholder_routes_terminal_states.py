"""P-486 送件测试（服务/路由层）：占位卡四态终态清理 + reconcile 在线入口。

覆盖 e1 的四项判据：

| 态 | 怎么触发 | 终态 |
|---|---|---|
| 成功 | 执行体正常出产物、登记 enrolled | **remove**（占位卡消失） |
| 失败 | 执行体抛错（含超时 `MediaEditUpstreamError`） | `status: "error"` |
| 超时 | 同上——本地轨 `client.wait` 超时被包成 `MediaEditUpstreamError`，走失败支 | `status: "error"` |
| 取消 | 请求任务被 `CancelledError` 取消 | `status: "error"`（shielded 写回，再 rethrow） |

外加：
- **清理失败必须出声**：`cleanup_placeholder` 抛错时，占位卡转 `error`（不许静默留
  `generating`），并落一条 error 日志；
- **reconcile 在线入口**：应用已加载不重载，25 分钟无主占位卡由
  `POST /api/canvas/generation/reconcile` 回收；幂等；本进程认领的不误清。

测试替身：执行体 `resolve_media_editor` 换掉（零真网、零显卡），ffprobe 换掉；
画布与路由走真 `create_app`。
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.media_editor import (
    INPUT_ROLE_SOURCE,
    MediaEditResult,
    MediaEditUpstreamError,
)
from canvas.placeholder_lifecycle import claim_placeholder_in_flight
from canvas.vault import Vault
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import TEXT_EDIT_ROUTE

SOURCE_NODE_ID = "src-node"
IMAGE = "media/photo.png"
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


# ── 执行体 / ffprobe 替身 ───────────────────────────────────────────────


class _FakeOperator:
    name = "fake"

    def __init__(self, *, error: BaseException | None = None) -> None:
        self.error = error
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        if self.error is not None:
            raise self.error
        path = job.output_path
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"produced-bytes")
        return MediaEditResult(outputs=(path,), applied_params=(), ignored_params={})


def _install(monkeypatch, operator: _FakeOperator) -> _FakeOperator:
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)
    return operator


class _FakeProbe:
    async def __call__(self, args, *, timeout_ms=None, abort_event=None):
        from canvas.ffmpeg_tools import ToolResult

        body = json.dumps(
            {"streams": [{"codec_type": "video", "width": 1280, "height": 720}], "format": {}}
        )
        return ToolResult(executable="ffprobe", stdout=body, stderr="", returncode=0)


def _install_probe(monkeypatch) -> None:
    monkeypatch.setattr(media_edit, "run_ffprobe", _FakeProbe())


# ── 工作区 / app ────────────────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any) -> None:
        self.workspace = workspace
        self.app = app

    @property
    def service(self) -> Any:
        return self.app.state.canvas_service

    def post(self, route: str, payload: Any) -> Any:
        with TestClient(self.app) as client:
            return client.post(route, json=payload)

    def canvas(self) -> dict[str, Any]:
        return json.loads((self.workspace / "canvas.json").read_text(encoding="utf-8"))

    def placeholders(self) -> list[dict[str, Any]]:
        return [
            node
            for node in self.canvas()["nodes"]
            if isinstance(node.get("data"), dict) and "status" in node["data"]
        ]


def _build_scene(tmp_path: Path) -> _Scene:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    (workspace / "media" / "photo.png").write_bytes(b"media-bytes")
    vault = Vault(workspace)
    row = vault.enroll_asset(str(workspace / "media" / "photo.png")).record
    assert row is not None
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": SOURCE_NODE_ID,
                        "type": "image",
                        "assetId": row["id"],
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        "data": {"path": IMAGE},
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    app = create_app(canvas_path)
    app.include_router(media_edit.router)
    return _Scene(workspace, app)


@pytest.fixture
def scene(tmp_path: Path, monkeypatch) -> _Scene:
    # 回收判据要读"队列根"（`generationQueueRoot()`）；把它指进临时目录，
    # 免得真机 `STARDUST_DATA_DIR` 下的账本文件把测试结果带偏。
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    return _build_scene(tmp_path)


def _text_edit_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "image_data_uri": PNG_DATA_URI,
        "prompt": "把包装上的英文改成中文",
        "filename": "text-edited",
        "source_node_id": SOURCE_NODE_ID,
    }
    payload.update(overrides)
    return payload


# ── 四态：成功 / 失败 / 超时 / 取消 ─────────────────────────────────────


def test_成功_占位卡被移除(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())

    assert response.status_code == 201
    assert scene.placeholders() == [], "成功之后占位卡不许残留"


def test_失败_占位卡翻错误态(scene: _Scene, monkeypatch) -> None:
    _install(monkeypatch, _FakeOperator(error=MediaEditUpstreamError("媒体服务不认")))

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())

    assert response.status_code == 500
    cards = scene.placeholders()
    assert [card["data"]["status"] for card in cards] == ["error"]
    assert "媒体服务不认" in cards[0]["data"]["errorMessage"]


def test_超时_占位卡翻错误态_并带出超时原因(scene: _Scene, monkeypatch) -> None:
    """超时在本地轨是 `ComfyUIClientTimeoutError` 被包成 `MediaEditUpstreamError`
    （`media_editor_local._call(... "等工作流出活")`）——走失败支，必须落 `error`。"""
    timeout_error = MediaEditUpstreamError(
        "等工作流出活失败：已等 3600.0s、轮询 600 次仍未完成（poll_timeout_seconds=3600）"
    )
    _install(monkeypatch, _FakeOperator(error=timeout_error))

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())

    assert response.status_code == 500
    cards = scene.placeholders()
    assert [card["data"]["status"] for card in cards] == ["error"]
    assert "3600" in cards[0]["data"]["errorMessage"], "超时原因不许被盖成泛化失败"


async def test_取消_占位卡翻错误态_异常继续上抛(scene: _Scene, monkeypatch) -> None:
    """取消（`asyncio.CancelledError`）不是 `Exception`：老的 `except Exception`
    够不着它 ⇒ 占位卡永远 `generating`。这里直接打 `_image_edit`，省掉 HTTP 层。"""
    _install(monkeypatch, _FakeOperator(error=asyncio.CancelledError()))
    service = scene.service

    with pytest.raises(asyncio.CancelledError):
        await media_edit._image_edit(
            service,
            operation="text-edit",
            model="Text Edit",
            inputs=(media_edit.MediaInput(role=INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI),),
            params={"prompt": "改成中文"},
            filename="text-edited",
            source_node_id=SOURCE_NODE_ID,
        )

    canvas = await service.get_canvas()
    cards = [
        node
        for node in canvas["nodes"]
        if isinstance(node.get("data"), dict) and "status" in node["data"]
    ]
    assert [card["data"]["status"] for card in cards] == ["error"], (
        "取消也必须离开 generating"
    )


def test_清理失败_占位卡转错误态且日志出声(scene: _Scene, monkeypatch, caplog) -> None:
    """`cleanup_placeholder` 失败时不许只 warn 就放过——占位卡必须转 `error`，
    并且日志里有可检索的 error。"""
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)

    async def _boom(service: Any, placeholder_id: Any) -> None:
        raise RuntimeError("canvas busy")

    monkeypatch.setattr(media_edit, "cleanup_placeholder", _boom)
    caplog.set_level(logging.ERROR, logger="server.routers.media_edit")

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())

    assert response.status_code == 201
    cards = scene.placeholders()
    assert [card["data"]["status"] for card in cards] == ["error"], (
        "清理失败必须显式终态，不许静默留 generating"
    )
    assert "cleanupPlaceholder failed" in caplog.text
    assert any(record.levelno >= logging.ERROR for record in caplog.records)


# ── reconcile：在线（不重载）入口 ───────────────────────────────────────


def _seed_stale_placeholder(scene: _Scene, *, minutes_old: int = 25) -> str:
    """经真路由把一张"25 分钟前的 generating 占位卡"写进已加载的画布。"""
    from datetime import datetime, timedelta, timezone

    created_at = (
        datetime.now(timezone.utc) - timedelta(minutes=minutes_old)
    ).isoformat().replace("+00:00", "Z")
    placeholder_id = "ph-online"
    with TestClient(scene.app) as client:
        version_response = client.get("/api/canvas")
        version = version_response.headers["x-stardust-canvas-version"]
        canvas = version_response.json()
        canvas["nodes"].append(
            {
                "id": placeholder_id,
                "type": "placeholder",
                "positions": {"workflow": {"x": 0, "y": 300}},
                "data": {
                    "model": "Text Edit",
                    "status": "generating",
                    "mediaType": "image",
                    "createdAt": created_at,
                    "generationStartedAt": created_at,
                },
            }
        )
        response = client.post(
            "/api/canvas",
            json=canvas,
            headers={"x-stardust-canvas-base-version": version},
        )
        assert response.status_code == 201, response.text
        # ★ 主红现场：应用已加载（不重载），画布上确实是 generating。
        current = client.get("/api/canvas").json()
        card = next(node for node in current["nodes"] if node["id"] == placeholder_id)
        assert card["data"]["status"] == "generating"
    return placeholder_id


def test_媒体编辑建卡前_顺手回收旧的无主占位卡(scene: _Scene, monkeypatch) -> None:
    """E99 的真实修法：用户下一次编辑时（不重载、不手动调 reconcile），
    建新占位卡之前把 25 分钟的无主卡收掉；本次编辑自己的卡按成功态移除。"""
    _install(monkeypatch, _FakeOperator())
    _install_probe(monkeypatch)
    stale_id = _seed_stale_placeholder(scene)

    response = scene.post(TEXT_EDIT_ROUTE, _text_edit_payload())

    assert response.status_code == 201
    assert scene.placeholders() == [], "旧幽灵卡与本次占位卡都不许残留"
    assert stale_id not in [node["id"] for node in scene.canvas()["nodes"]]


def test_reconcile_已加载不重载_回收25分钟无主占位卡(scene: _Scene) -> None:
    placeholder_id = _seed_stale_placeholder(scene)

    with TestClient(scene.app) as client:
        body = client.post("/api/canvas/generation/reconcile").json()
        assert body["ok"] is True
        assert body["loaded"] is True
        assert body["terminalized"] == 1
        assert body["updatedNodeIds"] == [placeholder_id]
        assert body["remaining"] == 0
        current = client.get("/api/canvas").json()
        assert placeholder_id not in [node["id"] for node in current["nodes"]]
        assert current["edges"] == []

        again = client.post("/api/canvas/generation/reconcile").json()
        assert again["terminalized"] == 0
        assert again["updatedNodeIds"] == []


def test_reconcile_本进程认领的占位卡不误清(scene: _Scene) -> None:
    placeholder_id = _seed_stale_placeholder(scene)
    claim_placeholder_in_flight(scene.service, placeholder_id)

    with TestClient(scene.app) as client:
        body = client.post("/api/canvas/generation/reconcile").json()
        assert body["terminalized"] == 0
        assert body["remaining"] == 1
        current = client.get("/api/canvas").json()
        assert placeholder_id in [node["id"] for node in current["nodes"]]


def test_reconcile_新鲜占位卡不误清(scene: _Scene) -> None:
    placeholder_id = _seed_stale_placeholder(scene, minutes_old=1)

    with TestClient(scene.app) as client:
        body = client.post("/api/canvas/generation/reconcile").json()
        assert body["terminalized"] == 0
        assert body["remaining"] == 1
        assert placeholder_id in [node["id"] for node in client.get("/api/canvas").json()["nodes"]]

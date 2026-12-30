"""超分只读预览（P-94）—— `GET /api/edit/super-resolution/preview` 的路由测试。

## 这一口解决什么

弹层打开时向后端问一次「这一档实际会输出多大」，把结果显示在上屏（P-94）——
每档的输出尺寸由后端算，前端不另估一套。
预览与提交**同源**：两边都走 `probe_media` ＋ `_super_resolution_target_params`，
所以同一 `video_path+resolution` 下预览的 `params` 与提交真正递给引擎的参数完全一致。

## 钉的六条（e1 判据）

1. **同源**：`preview.params == submit.job.params`（本地轨两档、多种源比例）；
2. **错误体三键** `{code,message,retryable}`，且不回显绝对路径／异常堆栈；
3. **探测失败回落** `{ok:false,error}`——不编造尺寸；
4. **只读**：预览不落任何产物、不建占位卡；
5. **外部输入校验**：穿越／绝对路径／UNC／ADS／设备名／URL 一律拒；
6. **不 SSRF**：探测只打工作区内的本地文件。

## 执行体一律替身

`resolve_media_editor` 被换掉、`probe_media` 被换掉——零真网、零显卡、零 ffprobe。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR
from canvas.media_editor import MediaEditResult
from canvas.vault import Vault
from server.app import create_app
from server.routers import media_edit
from server.routers.media_edit import (
    INVALID_REQUEST_CODE,
    SUPER_RESOLUTION_PREVIEW_INVALID_PATH_MESSAGE,
    SUPER_RESOLUTION_PREVIEW_ROUTE,
    SUPER_RESOLUTION_PREVIEW_UNAVAILABLE_MESSAGE,
    SUPER_RESOLUTION_ROUTE,
)

SOURCE_NODE_ID = "src-node"
VIDEO = "media/clip.mp4"


# ── 执行体替身（零真网、零显卡）─────────────────────────────────────────


class _FakeOperator:
    """`resolve_media_editor()` 的替身：记下作业并把产物**真写进盘**（入册那跳要它）。"""

    name = "fake"

    def __init__(self) -> None:
        self.jobs: list[Any] = []

    async def run(self, job: Any) -> MediaEditResult:
        self.jobs.append(job)
        target = Path(str(job.output_path))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"super-resolved-bytes")
        return MediaEditResult(outputs=(str(target),))


@pytest.fixture(autouse=True)
def _fake_operator(monkeypatch) -> _FakeOperator:
    operator = _FakeOperator()
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)
    return operator


# ── ffprobe 替身（默认"算不出"＝`probe_media` 自己的失败形态）────────────


@pytest.fixture(autouse=True)
def _probe_media_returns_zero(monkeypatch) -> None:
    async def _zero(_path: str) -> dict[str, Any]:
        return {"width": 0, "height": 0, "hasAudio": False, "duration": 0.0}

    monkeypatch.setattr(media_edit, "probe_media", _zero)


def _install_probe(monkeypatch, width: Any, height: Any) -> None:
    async def _probe(_path: str) -> dict[str, Any]:
        return {"width": width, "height": height, "hasAudio": False, "duration": 0.0}

    monkeypatch.setattr(media_edit, "probe_media", _probe)


# ── 工作区与 app ────────────────────────────────────────────────────────


class _Scene:
    def __init__(self, workspace: Path, app: Any, vault: Vault) -> None:
        self.workspace = workspace
        self.app = app
        self.vault = vault

    @property
    def client(self) -> TestClient:
        return TestClient(self.app)

    def get(self, route: str, params: dict[str, Any]) -> Any:
        with self.client as client:
            return client.get(route, params=params)

    def post(self, route: str, payload: Any) -> Any:
        with self.client as client:
            return client.post(route, json=payload)


@pytest.fixture
def scene(tmp_path: Path) -> _Scene:
    workspace = tmp_path / "ws"
    (workspace / "media").mkdir(parents=True)
    (workspace / "media" / "clip.mp4").write_bytes(b"media-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / "media" / "clip.mp4")).record
    assert source_row is not None

    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": SOURCE_NODE_ID,
                        "type": "video",
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        "data": {},
                        "assetId": source_row["id"],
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
    return _Scene(workspace, app, vault)


def _preview(
    scene: _Scene,
    video_path: Any = VIDEO,
    resolution: Any = "1080p",
    extra: dict[str, Any] | None = None,
) -> Any:
    params: dict[str, Any] = {"video_path": video_path}
    if resolution is not None:
        params["resolution"] = resolution
    if extra:
        params.update(extra)
    return scene.get(SUPER_RESOLUTION_PREVIEW_ROUTE, params)


def _submit(scene: _Scene, resolution: Any = "1080p") -> Any:
    return scene.post(
        SUPER_RESOLUTION_ROUTE,
        {
            "video_path": VIDEO,
            "resolution": resolution,
            "filename": "sr-src-node",
            "source_node_id": SOURCE_NODE_ID,
        },
    )


# ══════════════════════════════════════════════════════════════════════
# 一、成功面：实际输出尺寸 ＋ 与提交同源
# ══════════════════════════════════════════════════════════════════════


def test_预览成功体给实际输出尺寸(scene: _Scene, monkeypatch) -> None:
    _install_probe(monkeypatch, 768, 1376)
    response = _preview(scene, VIDEO, "1080p")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"ok", "output_width", "output_height", "params"}
    assert body == {
        "ok": True,
        "output_width": 1152,
        "output_height": 2048,
        # 默认档（`576×1024 / scale=2` ⇒ 输出 1152×2048）。
        "params": {"width": 576, "height": 1024, "scale": 2},
    }


@pytest.mark.parametrize(
    ("source_width", "source_height", "resolution"),
    [
        (768, 1376, "1080p"),  # 源片 768×1376
        (640, 360, "1080p"),  # 16:9
        (360, 640, "1080p"),  # 9:16
        (800, 600, "1080p"),  # 4:3
        (1024, 1024, "1080p"),  # 方形
        (640, 360, "2K"),  # 显式 2K
    ],
)
def test_预览params与提交逐字相等(
    scene: _Scene,
    monkeypatch,
    _fake_operator: _FakeOperator,
    source_width: int,
    source_height: int,
    resolution: str,
) -> None:
    """★ 同源契约：同一 `video_path+resolution`，预览的 params 与提交作业参数完全一致。

    Why 必须钉：前端上屏的是预览那一份；只要两边各算各的，弹层就会"报一个尺寸、
    跑另一个尺寸"——比不显示更糟。
    """
    _install_probe(monkeypatch, source_width, source_height)
    preview = _preview(scene, VIDEO, resolution)
    assert preview.status_code == 200
    body = preview.json()
    assert body["ok"] is True
    # 输出尺寸就是参数 × scale（不是另算一套）。
    assert body["output_width"] == body["params"]["width"] * body["params"]["scale"]
    assert body["output_height"] == body["params"]["height"] * body["params"]["scale"]

    submit = _submit(scene, resolution)
    assert submit.status_code == 201
    assert dict(_fake_operator.jobs[-1].params) == body["params"]


def test_不传分辨率按1080p算(scene: _Scene, monkeypatch) -> None:
    _install_probe(monkeypatch, 768, 1376)
    assert _preview(scene, VIDEO, None).json() == _preview(scene, VIDEO, "1080p").json()


# ══════════════════════════════════════════════════════════════════════
# 二、回落：探测失败／算不出／不认识的档 ⇒ `{ok:false,error}`，不编造尺寸
# ══════════════════════════════════════════════════════════════════════


def test_探测失败回两键体且不编造尺寸(
    scene: _Scene, monkeypatch, _fake_operator: _FakeOperator
) -> None:
    _install_probe(monkeypatch, 0, 0)
    response = _preview(scene, VIDEO, "1080p")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"ok", "error"}, "回落体是 in-band 两键，不许带半套尺寸"
    assert body["ok"] is False
    assert body["error"] == SUPER_RESOLUTION_PREVIEW_UNAVAILABLE_MESSAGE
    assert "output_width" not in body
    assert "params" not in body
    # 同参提交也走工作流默认档（params 空）——两边是同一支兜底。
    _submit(scene, "1080p")
    assert _fake_operator.jobs[-1].params == {}


def test_不认识的档也回回落体(scene: _Scene, monkeypatch) -> None:
    _install_probe(monkeypatch, 768, 1376)
    body = _preview(scene, VIDEO, "4K").json()
    assert body == {"ok": False, "error": SUPER_RESOLUTION_PREVIEW_UNAVAILABLE_MESSAGE}


# ══════════════════════════════════════════════════════════════════════
# 三、外部输入：路径一律先校验，错误体三键、不回显
# ══════════════════════════════════════════════════════════════════════


#: 每一条都是一种"让 ffprobe 读工作区外东西"或"指向设备而不是文件"的写法。
INVALID_PATHS = (
    "",
    "   ",
    "../secret.mp4",
    "media/../../secret.mp4",
    "/etc/passwd",
    "/media/clip.mp4",
    "C:\\Windows\\system32\\x.mp4",
    "\\\\server\\share\\x.mp4",
    "//server/share/x.mp4",
    "media/clip.mp4:stream",
    "media/CON.mp4",
    "media/nul",
    "http://example.com/x.mp4",
    "https://example.com/x.mp4",
    "file:///etc/passwd",
)


@pytest.mark.parametrize("bad_path", INVALID_PATHS)
def test_非法外部路径一律三键拒绝且不回显(
    scene: _Scene,
    monkeypatch,
    _fake_operator: _FakeOperator,
    bad_path: str,
) -> None:
    _install_probe(monkeypatch, 768, 1376)
    response = _preview(scene, bad_path, "1080p")
    assert response.status_code == 400
    body = response.json()
    assert set(body) == {"code", "message", "retryable"}
    assert body["code"] == INVALID_REQUEST_CODE
    assert body["message"] == SUPER_RESOLUTION_PREVIEW_INVALID_PATH_MESSAGE
    assert body["retryable"] is False
    dumped = json.dumps(body, ensure_ascii=False)
    assert str(scene.workspace) not in dumped, "错误体不许回显工作区绝对路径"
    assert "Traceback" not in dumped, "错误体不许回显异常原文"
    assert _fake_operator.jobs == [], "非法路径连作业都不该起"


def test_多余查询参数就挡(scene: _Scene, monkeypatch) -> None:
    _install_probe(monkeypatch, 768, 1376)
    response = _preview(scene, VIDEO, "1080p", extra={"url": "http://evil.example"})
    assert response.status_code == 400
    body = response.json()
    assert set(body) == {"code", "message", "retryable"}
    assert body["code"] == INVALID_REQUEST_CODE
    assert body["retryable"] is False


# ══════════════════════════════════════════════════════════════════════
# 四、只读与"只打本地"：不落产物、不 SSRF
# ══════════════════════════════════════════════════════════════════════


def test_预览只读不落产物(scene: _Scene, monkeypatch) -> None:
    _install_probe(monkeypatch, 768, 1376)
    assert _preview(scene, VIDEO, "1080p").json()["ok"] is True
    output_dir = scene.workspace / MEDIA_EDIT_OUTPUT_SUBDIR
    assert not output_dir.exists() or not any(output_dir.iterdir()), (
        "只读预览不许在盘上留任何产物"
    )


def test_探测只打工作区内的本地文件(scene: _Scene, monkeypatch) -> None:
    probed: list[str] = []

    async def _probe(path: str) -> dict[str, Any]:
        probed.append(path)
        return {"width": 768, "height": 1376, "hasAudio": False, "duration": 0.0}

    monkeypatch.setattr(media_edit, "probe_media", _probe)
    assert _preview(scene, VIDEO, "1080p").json()["ok"] is True
    assert probed, "预览必须真的走 probe_media（不是另算一套）"
    assert Path(probed[0]).resolve().is_relative_to(scene.workspace.resolve()), (
        "探测只许打工作区内的本地文件（不 SSRF、不读整台机器）"
    )

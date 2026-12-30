"""模型目录两条 HTTP 路由（`GET/POST /api/runtime/models/directories`）的契约（P-307）。

契约来源：
- `server/routers/comfyui_models.py` 模块 docstring（动作闸 403、错误体 code/message、
  探测只读）；
- `comfyui_backend/model_dirs.py` 模块 docstring（探测三路＋裸根扩展、探测只提示）；
- 用户 2026-10-27 验收：**D 盘模型能被识别；探测只提示不改配置**。

本文件用 `create_app()` 真路由；探测面注入假盘（`drive_roots`），**不扫真机任意盘符**。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from comfyui_backend.model_dirs import ModelDirectoryError
from server.routers import comfyui_models as models_router
from server.routers.comfyui_models import ModelDirectories
from server.routers.comfyui_runtime import (
    FORBIDDEN_CODE,
    RUNTIME_ACTION_HEADER,
    RUNTIME_ACTION_VALUE,
)
from tests.server.router_wiring_support import _real_app_client

DIRECTORIES_ROUTE = models_router.MODEL_DIRECTORIES_PATH
ACTION_HEADER = {RUNTIME_ACTION_HEADER: RUNTIME_ACTION_VALUE}
JSON_HEADERS = {**ACTION_HEADER, "Content-Type": "application/json"}
NO_STORE_HEADER = models_router.CACHE_CONTROL_HEADER
NO_STORE_VALUE = models_router.NO_STORE_HEADER


def _snapshot() -> dict[str, Any]:
    return {
        "schemaVersion": 2,
        "active": {
            "displayName": "Models（D 盘）",
            "source": "user",
            "exists": True,
            "fileCount": 2,
            "categoryCount": 1,
            "notice": None,
        },
        "saved": [
            {
                "path": "D:\\Models",
                "source": "registered",
                "exists": True,
                "modelFileCount": 2,
                "categories": [{"name": "diffusion_models", "fileCount": 2}],
            }
        ],
        "defaults": [
            {
                "path": "C:\\data\\comfyui\\userdata\\models",
                "source": "default",
                "exists": False,
                "modelFileCount": 0,
                "categories": [],
            }
        ],
        "detected": [
            {
                "path": "D:\\ComfyUI\\models",
                "source": "drive",
                "exists": True,
                "modelFileCount": 1,
                "categories": [{"name": "vae", "fileCount": 1}],
            }
        ],
    }


class _FakeService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.error: BaseException | None = None

    def snapshot(self) -> dict[str, Any]:
        return _snapshot()

    def add(self, path: str) -> dict[str, Any]:
        self.calls.append(("add", path))
        if self.error is not None:
            raise self.error
        return _snapshot()

    def remove(self, path: str) -> dict[str, Any]:
        self.calls.append(("remove", path))
        if self.error is not None:
            raise self.error
        return _snapshot()

    def set_active(self, path: str) -> dict[str, Any]:
        self.calls.append(("set-active", path))
        if self.error is not None:
            raise self.error
        return _snapshot()

    def set_active_default(self) -> dict[str, Any]:
        self.calls.append(("set-active-default", ""))
        if self.error is not None:
            raise self.error
        return _snapshot()


def _client_with_fake(tmp_path: Path) -> tuple[TestClient, _FakeService]:
    client, _workspace = _real_app_client(tmp_path)
    fake = _FakeService()
    client.app.state.model_directories_service = fake
    return client, fake


# ---------- GET ----------


def test_GET_只读快照_三组都在且不缓存(tmp_path: Path) -> None:
    client, _fake = _client_with_fake(tmp_path)

    response = client.get(DIRECTORIES_ROUTE)

    assert response.status_code == 200
    assert response.headers[NO_STORE_HEADER] == NO_STORE_VALUE
    body = response.json()
    assert set(body) == {"schemaVersion", "active", "saved", "defaults", "detected"}
    assert body["schemaVersion"] == 2
    assert set(body["active"]) == {
        "displayName",
        "source",
        "exists",
        "fileCount",
        "categoryCount",
        "notice",
    }
    assert body["saved"][0]["path"] == "D:\\Models"
    assert body["detected"][0]["source"] == "drive"


def test_GET_未注入时懒建真服务_并挂回app_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("STARDUST_DATA_DIR", str(data_dir))
    client, _workspace = _real_app_client(tmp_path)

    response = client.get(DIRECTORIES_ROUTE)

    assert response.status_code == 200
    assert isinstance(
        client.app.state.model_directories_service, ModelDirectories
    )
    assert set(response.json()) == {
        "schemaVersion",
        "active",
        "saved",
        "defaults",
        "detected",
    }


# ---------- 动作闸 ----------


def test_POST_缺动作头或非JSON体一律403(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)

    missing_header = client.post(
        DIRECTORIES_ROUTE,
        headers={"Content-Type": "application/json"},
        content='{"action":"add","path":"D:\\\\Models"}',
    )
    missing_json = client.post(
        DIRECTORIES_ROUTE,
        headers=ACTION_HEADER,
        content='{"action":"add","path":"D:\\\\Models"}',
    )
    non_object = client.post(
        DIRECTORIES_ROUTE, headers=JSON_HEADERS, content="[]"
    )

    for response in (missing_header, missing_json, non_object):
        assert response.status_code == 403
        assert response.json()["code"] == FORBIDDEN_CODE
    assert fake.calls == []


# ---------- 写动作 ----------


def test_POST_add与remove转给服务_回新快照(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)

    added = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "add", "path": "D:\\Models"},
    )
    removed = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "remove", "path": "D:\\Models"},
    )

    assert added.status_code == 200
    assert removed.status_code == 200
    assert fake.calls == [("add", "D:\\Models"), ("remove", "D:\\Models")]
    assert added.json()["saved"][0]["path"] == "D:\\Models"


def test_POST_set_active转给服务并回新快照(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "set-active", "path": "D:\\Models"},
    )

    assert response.status_code == 200
    assert fake.calls == [("set-active", "D:\\Models")]
    assert response.json()["active"]["displayName"] == "Models（D 盘）"


def test_POST_set_active_useDefault走恢复默认动作(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "set-active", "useDefault": True},
    )

    assert response.status_code == 200
    assert fake.calls == [("set-active-default", "")]


def test_POST_set_active_下载中409带可重试(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)
    fake.error = ModelDirectoryError(
        "operation-in-progress",
        "模型下载正在进行，结束后再改模型目录。",
        http_status=409,
        retryable=True,
    )

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "set-active", "path": "D:\\Models"},
    )

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "operation-in-progress"
    assert body["retryable"] is True


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({"action": "move", "path": "D:\\Models"}, "invalid-action"),
        ({"action": "add"}, "invalid-path"),
        ({"action": "add", "path": "  "}, "invalid-path"),
        ({"action": "add", "path": 42}, "invalid-path"),
        ({"action": "set-active"}, "invalid-path"),
        ({"action": "set-active", "path": "  "}, "invalid-path"),
    ],
)
def test_POST_坏action或坏path回400稳定码(
    tmp_path: Path, payload: dict[str, Any], code: str
) -> None:
    client, fake = _client_with_fake(tmp_path)

    response = client.post(DIRECTORIES_ROUTE, headers=JSON_HEADERS, json=payload)

    assert response.status_code == 400
    assert response.json()["code"] == code
    assert fake.calls == []


def test_POST_服务拒绝时回400带原码(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)
    fake.error = ModelDirectoryError(
        "directory-not-found", "目录不存在：D:\\Nope"
    )

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "add", "path": "D:\\Nope"},
    )

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "directory-not-found"
    assert body["retryable"] is False
    assert "不存在" in body["message"]


def test_POST_非预期失败回500且不裸抛(tmp_path: Path) -> None:
    client, fake = _client_with_fake(tmp_path)
    fake.error = RuntimeError("boom")

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "add", "path": "D:\\Models"},
    )

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == models_router.MODEL_DIRECTORY_INTERNAL_ERROR_CODE
    assert body["retryable"] is True


# ---------- 真服务端到端：干净安装看见已有模型 / 添加后可识别 ----------


def _real_service_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    """真 `ModelDirectories`，盘符与 home 都指到 tmp（不扫真机）。"""
    control = tmp_path / "control"
    install = tmp_path / "install"
    home = tmp_path / "home"
    home.mkdir()
    drive = tmp_path / "drive-D"
    (drive / "Models" / "diffusion_models").mkdir(parents=True)
    (drive / "Models" / "diffusion_models" / "flux3.safetensors").write_bytes(b"x")
    client, _workspace = _real_app_client(tmp_path)
    client.app.state.model_directories_service = ModelDirectories(
        control,
        install,
        home=home,
        appdata=tmp_path / "appdata",
        platform="win32",
        drive_roots=(drive,),
    )
    return client, control, drive / "Models"


def test_干净安装_自动探测能看见用户已有模型且不改配置(tmp_path: Path) -> None:
    client, control, bare_models = _real_service_client(tmp_path)

    response = client.get(DIRECTORIES_ROUTE)

    body = response.json()
    assert body["saved"] == []
    assert [(entry["path"], entry["source"]) for entry in body["detected"]] == [
        (str(bare_models), "bare-models")
    ]
    assert body["detected"][0]["modelFileCount"] == 1
    # ★ 探测只提示：一次 GET 之后配置文件仍不许出现（更不许被写）。
    assert not (control / "model-paths.json").exists()


def test_手动添加后_该目录进saved且从探测候选里消失(tmp_path: Path) -> None:
    client, control, bare_models = _real_service_client(tmp_path)

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "add", "path": str(bare_models)},
    )

    body = response.json()
    assert response.status_code == 200
    assert [entry["path"] for entry in body["saved"]] == [str(bare_models)]
    assert body["saved"][0]["modelFileCount"] == 1
    assert body["detected"] == []
    assert (control / "model-paths.json").is_file()


def test_移除后_目录退回探测候选_文件仍在(tmp_path: Path) -> None:
    client, control, bare_models = _real_service_client(tmp_path)
    client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "add", "path": str(bare_models)},
    )

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "remove", "path": str(bare_models)},
    )

    body = response.json()
    assert body["saved"] == []
    assert [entry["path"] for entry in body["detected"]] == [str(bare_models)]
    # 只删登记，不动用户文件（模型目录「只指路，不下载不安装」）。
    assert (bare_models / "diffusion_models" / "flux3.safetensors").is_file()


# ---------- 一个真源：active 快照与切换（P-435） ----------


def test_真服务快照active默认托管根_不吐绝对路径(tmp_path: Path) -> None:
    client, _control, _bare = _real_service_client(tmp_path)

    body = client.get(DIRECTORIES_ROUTE).json()

    active = body["active"]
    assert active["source"] == "default"
    assert active["displayName"] == "产品默认"
    assert active["exists"] is False
    assert active["fileCount"] == 0
    assert active["categoryCount"] == 0
    assert active["notice"] is None
    assert "\\" not in active["displayName"]


def test_真服务set_active后快照指向新根_目录名不含绝对路径(tmp_path: Path) -> None:
    client, control, bare_models = _real_service_client(tmp_path)

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "set-active", "path": str(bare_models)},
    )

    assert response.status_code == 200
    active = response.json()["active"]
    assert active["source"] == "user"
    assert active["exists"] is True
    assert active["displayName"].startswith("Models")
    assert str(bare_models) not in active["displayName"]
    assert active["fileCount"] == 1
    assert active["categoryCount"] == 1
    # 真服务 set-active 快照必须恰好六键（真 `_active_payload`，不是罐头快照）。
    # 多出 `path` 等键（把绝对路径塞进 active）时这里要红。
    assert set(active) == {
        "displayName",
        "source",
        "exists",
        "fileCount",
        "categoryCount",
        "notice",
    }
    # Why 不写成 `str(bare_models) not in json.dumps(active)`：json.dumps 会把
    # Windows 的 `\` 转义成 `\\`，与单反斜杠的 str(path) 永远对不上＝空断言。
    # 逐个值比对才真正咬住「active 里不许出现绝对路径」。
    assert all(str(bare_models) not in str(value) for value in active.values())
    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["activeDirectory"] == str(bare_models)


def test_真服务恢复默认回到托管根(tmp_path: Path) -> None:
    client, control, bare_models = _real_service_client(tmp_path)
    client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "set-active", "path": str(bare_models)},
    )

    response = client.post(
        DIRECTORIES_ROUTE,
        headers=JSON_HEADERS,
        json={"action": "set-active", "useDefault": True},
    )

    assert response.status_code == 200
    assert response.json()["active"]["source"] == "default"
    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["activeDirectory"].endswith(("userdata\\models", "userdata/models"))


def test_老配置分叉_首次快照对齐一次且只提示一次(tmp_path: Path) -> None:
    client, control, bare_models = _real_service_client(tmp_path)
    control.mkdir(parents=True, exist_ok=True)
    (control / "model-paths.json").write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "activeDirectory": str(bare_models),
                "directories": [str(bare_models)],
                "managedDataDirectory": str(tmp_path / "install" / "userdata"),
            }
        ),
        encoding="utf-8",
    )

    first = client.get(DIRECTORIES_ROUTE).json()
    assert first["active"]["source"] == "default"
    assert first["active"]["notice"] == "models-root-aligned"
    payload = json.loads((control / "model-paths.json").read_text(encoding="utf-8"))
    assert payload["activeDirectory"] == str(
        tmp_path / "install" / "userdata" / "models"
    )
    assert payload["directories"] == [str(bare_models)]

    second = client.get(DIRECTORIES_ROUTE).json()
    assert second["active"]["notice"] is None

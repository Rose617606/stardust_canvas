"""运行时管家四条 HTTP 路由（路由面契约；独立于产品接线）。

契约：
- `GET /api/runtime/comfyui/status` → 200 快照＋`Cache-Control: no-store`，未安装也 200；
- `POST install/start/stop` → 新动作 202、幂等 200，体带 `operationId`；
- 三个 POST 必须带 `X-Stardust-Runtime-Action: 1`＋JSON body `{}`，缺头 403。

本文件用 `create_app()` 真路由表；动作面把 manager 工厂替换成假件，绝不真下载/启动。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.routers import comfyui_runtime as runtime_router
from tests.server.router_wiring_support import _real_app_client

ACTION_HEADER = {"X-Stardust-Runtime-Action": "1"}
STATUS_ROUTE = "/api/runtime/comfyui/status"
ACTION_ROUTES = (
    "/api/runtime/comfyui/install",
    "/api/runtime/comfyui/start",
    "/api/runtime/comfyui/stop",
)


class _FakeManager:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def status(self) -> dict[str, Any]:
        return {
            "schemaVersion": 1,
            "state": "installed",
            "installed": True,
            "operation": None,
            "paths": {"installRoot": "C:/data/comfyui"},
            "process": {
                "pid": None,
                "baseUrl": None,
                "owned": False,
                "recovered": False,
                "external": False,
            },
            "health": {"ok": False, "checkedAt": None},
            "generation": {"baseUrl": None, "external": False},
            "installState": {
                "phase": "ready",
                "code": "",
                "message": "",
                "updatedAt": 1.0,
                "statePath": "C:/data/comfyui/backend/install-state.json",
                "logPath": None,
            },
            "error": None,
            "updatedAt": "2026-10-22T00:00:00.000Z",
        }

    def _act(self, name: str) -> str:
        self.calls.append(name)
        return f"op-{name}"

    def install(self) -> str:
        return self._act("install")

    def start(self) -> str:
        return self._act("start")

    def stop(self) -> str:
        return self._act("stop")


def test_status_200_no_store_且形状固定(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeManager()
    monkeypatch.setattr(runtime_router, "get_runtime_manager", lambda _request: fake)
    client, _ws = _real_app_client(tmp_path)
    with client:
        response = client.get(STATUS_ROUTE)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert set(body) >= {
        "schemaVersion",
        "state",
        "installed",
        "operation",
        "paths",
        "process",
        "health",
        "generation",
        "error",
        "updatedAt",
    }


@pytest.mark.parametrize("route", ACTION_ROUTES)
def test_post缺动作头一律403(
    route: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeManager()
    monkeypatch.setattr(runtime_router, "get_runtime_manager", lambda _request: fake)
    client, _ws = _real_app_client(tmp_path)
    with client:
        response = client.post(route, json={})
    assert response.status_code == 403, response.text
    assert fake.calls == []


@pytest.mark.parametrize(
    ("route", "action"),
    [(ACTION_ROUTES[0], "install"), (ACTION_ROUTES[1], "start"), (ACTION_ROUTES[2], "stop")],
)
def test_post带动作头返回202与operationId(
    route: str,
    action: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeManager()
    monkeypatch.setattr(runtime_router, "get_runtime_manager", lambda _request: fake)
    client, _ws = _real_app_client(tmp_path)
    with client:
        response = client.post(route, headers=ACTION_HEADER, json={})
    assert response.status_code == 202, response.text
    assert response.json()["operationId"] == f"op-{action}"
    assert fake.calls == [action]


def test_status_未安装不4xx(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class _NotInstalled(_FakeManager):
        def status(self) -> dict[str, Any]:
            body = super().status()
            body["installed"] = False
            body["state"] = "not-installed"
            return body

    monkeypatch.setattr(runtime_router, "get_runtime_manager", lambda _request: _NotInstalled())
    client, _ws = _real_app_client(tmp_path)
    with client:
        response = client.get(STATUS_ROUTE)
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "not-installed"


def test_status透传running与installed分离及外部标记(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-230 路由合同：外部实例在跑 ≠ 托管安装完成；新增字段必须完整透传出网。"""
    process = {
        "pid": None,
        "baseUrl": "http://127.0.0.1:18188",
        "running": True,
        "owned": False,
        "recovered": True,
        "external": True,
    }
    install_state = {
        "phase": "failed",
        "code": "staging-exists",
        "message": "另一进程正在安装",
        "updatedAt": 2.0,
        "statePath": "C:/data/comfyui/backend/install-state.json",
        "logPath": "C:/logs/backend.log",
    }

    class _External(_FakeManager):
        def status(self) -> dict[str, Any]:
            body = super().status()
            body["state"] = "running"
            body["installed"] = False
            body["process"] = process
            body["installState"] = install_state
            body["paths"]["logsDir"] = "C:/data/comfyui/logs"
            body["paths"]["logPath"] = "C:/logs/backend.log"
            return body

    monkeypatch.setattr(runtime_router, "get_runtime_manager", lambda _request: _External())
    client, _ws = _real_app_client(tmp_path)
    with client:
        response = client.get(STATUS_ROUTE)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == "running"
    assert body["installed"] is False
    assert body["process"] == process
    assert body["installState"] == install_state
    assert body["paths"]["logsDir"] == "C:/data/comfyui/logs"


def test_status原样转发operation七格(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-221 H1 只改 `phase/progress` 的取值，不改字段名/类型（路由零改名）。

    Why 单独钉：进度口径修复若顺手改了键名或把 progress 变成字符串，
    前端现有解析会静默失效；本用例对整格 operation 做严格相等断言。
    """
    operation = {
        "operationId": "op-install",
        "kind": "install",
        "bundle": "0.1.11/win32-x64-nvidia-cuda12",
        "phase": "downloading",
        "progress": 0.5,
        "startedAt": 1.0,
        "finishedAt": None,
    }

    class _Progressing(_FakeManager):
        def status(self) -> dict[str, Any]:
            body = super().status()
            body["state"] = "installing"
            body["installed"] = False
            body["operation"] = operation
            return body

    monkeypatch.setattr(runtime_router, "get_runtime_manager", lambda _request: _Progressing())
    client, _ws = _real_app_client(tmp_path)
    with client:
        response = client.get(STATUS_ROUTE)
    assert response.status_code == 200, response.text
    assert response.json()["operation"] == operation

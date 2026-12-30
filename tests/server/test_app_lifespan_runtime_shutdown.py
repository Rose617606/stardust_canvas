"""运行时管家的 lifespan 收尾：退场时关闭已绑定的运行时管家。

契约：`create_app()` 的 lifespan 退出时，若
`app.state.comfyui_runtime_manager` 在，必须调它的 `shutdown()`；
没有 manager 时不得因此崩（大多数 47 处 `with TestClient(app)` 没有 manager）。
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from server.app import create_app


class _FakeRuntimeManager:
    def __init__(self) -> None:
        self.shutdown_calls = 0

    def shutdown(self) -> None:
        self.shutdown_calls += 1


def test_lifespan退出时关闭运行时管家(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    app = create_app(workspace / "canvas.json")
    manager = _FakeRuntimeManager()
    app.state.comfyui_runtime_manager = manager

    with TestClient(app):
        pass

    assert manager.shutdown_calls == 1


def test_没有运行时管家时lifespan照常退出(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    app = create_app(workspace / "canvas.json")
    with TestClient(app):
        pass

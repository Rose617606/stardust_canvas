r"""P-226 Stage 2：`packaging/launcher.py` 的 `--mcp` 早分流契约。

同一枚随包 exe 有两种人格（`canvas-gateway.exe --mcp` = stdio MCP 服务器；
带工作区 = HTTP 网关）。这里钉三条**结构契约**：

1. `--mcp` 在 `import server.entry`（网关全栈：SQLite/迁移/监听）**之前**分流——
   MCP 模式不该被网关的依赖与工作区状态拖住；
2. MCP 模式不需要工作区参数（宿主按 stdio 拉起，没有"工作区"这个概念）；
3. 它把返回值直接转发给 `mcp_server.__main__.main`（协议入口唯一）。

测试不 import 真 `mcp_server` / `server.entry`：只验分流与转发，用假模块替换。
Why：真 import 会受 venv editable 指向哪棵树影响（P-130），契约测试不该跟着漂。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

LAUNCHER_PATH = Path(__file__).resolve().parents[1] / "packaging" / "launcher.py"


def _load_launcher() -> ModuleType:
    """按文件路径装载 launcher（它不在包内，无法按模块名 import）。"""
    spec = importlib.util.spec_from_file_location("canvas_launcher_under_test", LAUNCHER_PATH)
    assert spec is not None and spec.loader is not None, "取不到 launcher.py 的装载器"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_mcp_flag_早分流且不需要工作区(monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = _load_launcher()
    calls: list[str] = []

    def fake_run_mcp() -> int:
        calls.append("mcp")
        return 7

    monkeypatch.setattr(launcher, "_run_mcp", fake_run_mcp)

    # 没有 workspace 也必须走得通（MCP 模式没有工作区参数）。
    assert launcher.main(["--mcp"]) == 7
    # 开关出现在任意位置都算（宿主配置里命令是 exe + "--mcp"）。
    assert launcher.main(["ignored-workspace", "--mcp"]) == 7
    assert calls == ["mcp", "mcp"]


def test_run_mcp_转发到_mcp_server_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    launcher = _load_launcher()
    calls: list[str] = []

    fake_package = ModuleType("mcp_server")
    fake_package.__path__ = []  # 让 "mcp_server.__main__" 视为包内子模块
    fake_entry = ModuleType("mcp_server.__main__")

    def fake_main() -> int:
        calls.append("entry")
        return 5

    fake_entry.main = fake_main  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "mcp_server", fake_package)
    monkeypatch.setitem(sys.modules, "mcp_server.__main__", fake_entry)

    assert launcher._run_mcp() == 5
    assert calls == ["entry"]

r"""`GET /api/projects` 回体的**键集**：后端给什么 ↔ 前端读什么（补测 #7，`0e201cfb`）。

## 这条缝吃什么亏（已证读数）

后端 `src/server/projects.py::_entry_for` 把键 `"updatedAt"` 改成 `"updatedAt_x"` 时：
**后端 22 红，前端 0 红**。前端不报错——`web/src/projects/projectsApi.ts` 的
映射是 `updatedAt: typeof record.updatedAt === "number" ? record.updatedAt : 0`，
认不出的键**静默落 0**；卡片那一行 `formatProjectUpdatedAt(row.updatedAt)`
拿 0 就回 `null`，于是"最近更新"整行**不画**。用户看到的是"这页怎么没有时间"，
日志里什么都没有。

## 判据（两侧都读，缺一侧都会漏）

1. **后端**：真 `create_app` ＋ 真路由 `GET /api/projects`，把 `projects[]` 每一条的
   **键集钉死**（多一格少一格都红），并断 `updatedAt` 是**整数**——前端只认
   `typeof === "number"`，后端哪天回了字符串还是静默落 0；
2. **前端**：从 `web/src/projects/projectConstants.ts` 的 `ProjectRow` 接口里解析出
   它认的键，断言 **前端认的每一格后端都必须给**（`frontend_keys ⊆ backend_keys`）。

只读源码 ＋ 一个临时工作区，不碰真机项目根。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

MINIMAX_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_CONSTANTS = MINIMAX_ROOT / "web" / "src" / "projects" / "projectConstants.ts"

PROJECTS_PATH = "/api/projects"

#: 后端条目**应有**的完整键集（`_entry_for` 的返回字面量）。
#: 钉死是刻意的：加/删/改名都要来这里改一次——这就是"契约变更必须被看见"。
BACKEND_ENTRY_KEYS = frozenset(
    {
        "name",
        "dir",
        "canvasPath",
        "isCurrent",
        "createdAt",
        "updatedAt",
        "isRoot",
    }
)

#: 列表回体的顶层键。
LIST_KEYS = frozenset({"root", "current", "projects"})

#: 前端 `ProjectRow` 的接口名（改名时本件要红，而不是"解析不到 → 空集 → 假绿"）。
FRONTEND_INTERFACE_NAME = "ProjectRow"

_INTERFACE_HEADER = re.compile(
    r"export\s+interface\s+" + re.escape(FRONTEND_INTERFACE_NAME) + r"\s*\{"
)
_INTERFACE_FIELD = re.compile(r"^\s*([A-Za-z_$][A-Za-z0-9_$]*)\s*\??\s*:", re.MULTILINE)


def _frontend_project_row_keys() -> set[str]:
    """从 TS 源码里解析 `interface ProjectRow { ... }` 的字段名。

    Why 从源码读而不是 import 前端：本仓没有跑 TS 的测试进程；接口字面量本身就是
    契约（`projectsApi.ts` 按它取值）。解析不到就**红**——空集会让下面的
    "前端 ⊆ 后端"变成零对零的假绿。
    """
    source = FRONTEND_CONSTANTS.read_text(encoding="utf-8")
    header = _INTERFACE_HEADER.search(source)
    assert header is not None, (
        f"{FRONTEND_CONSTANTS} 里找不到 `interface {FRONTEND_INTERFACE_NAME}`"
        "——接口改名/挪走了，本件失去锚点"
    )
    start = header.end()
    end = source.find("}", start)
    assert end != -1, f"`interface {FRONTEND_INTERFACE_NAME}` 没有闭合花括号"
    body = source[start:end]
    keys = set(_INTERFACE_FIELD.findall(body))
    assert keys, f"`interface {FRONTEND_INTERFACE_NAME}` 里一个字段都没解析到"
    return keys


def _list_projects(tmp_path: Path, monkeypatch) -> dict:  # noqa: ANN001 —— pytest 夹具
    """起一个真 app，项目根下摆两格画布，走真 `GET /api/projects`。"""
    from server.app import create_app

    projects_root = tmp_path / "projects"
    current_workspace = projects_root / "当前项目"
    other_workspace = projects_root / "另一个项目"
    for workspace in (current_workspace, other_workspace):
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "canvas.json").write_text(
            json.dumps({"nodes": [], "edges": []}), encoding="utf-8"
        )
    monkeypatch.setenv("STARDUST_PROJECTS_DIR", str(projects_root))

    client = TestClient(create_app(current_workspace / "canvas.json"))
    response = client.get(PROJECTS_PATH)
    assert response.status_code == 200, response.text
    return response.json()


def test_项目列表回体键集与前端接口对齐(tmp_path: Path, monkeypatch) -> None:
    """改坏它：`_entry_for` 的 `"updatedAt"` 改成 `"updatedAt_x"` ⇒ 红在这条。

    （已证读数：那把刀下后端 22 红、**前端 0 红**——本条补的就是"前端静默降级"这一侧。）
    """
    body = _list_projects(tmp_path, monkeypatch)

    assert set(body) == LIST_KEYS, body
    entries = body["projects"]
    assert len(entries) == 2, entries

    for entry in entries:
        assert set(entry) == BACKEND_ENTRY_KEYS, (
            f"项目条目 {entry.get('name')!r} 的键集变了：{sorted(entry)}"
            f"（应恰为 {sorted(BACKEND_ENTRY_KEYS)}）——改键名前先想清楚前端怎么读"
        )
        # 前端 `typeof record.updatedAt === "number"` 那条判据：不是数值就静默落 0。
        for key in ("updatedAt", "createdAt"):
            value = entry[key]
            assert isinstance(value, int) and not isinstance(value, bool), (
                f"{entry.get('name')!r} 的 {key} 必须是整数毫秒，实际 {value!r}"
                "——前端对非 number 静默落 0（最近更新/最近创建两档会悄悄失效）"
            )
        assert entry["updatedAt"] > 0, entry

    frontend_keys = _frontend_project_row_keys()
    backend_keys = set(entries[0])
    missing_on_backend = sorted(frontend_keys - backend_keys)
    assert missing_on_backend == [], (
        "前端 `ProjectRow` 认这些键，后端条目里没有："
        f"{missing_on_backend}（前端会对它们静默降级）"
    )


def test_前端接口仍声明updatedAt(tmp_path: Path, monkeypatch) -> None:
    """把"最近更新"那一档的前端契约单独钉死：`ProjectRow.updatedAt` 必须在。

    改坏它：前端接口删掉/改名 `updatedAt` ⇒ 红在这条（本条不依赖后端）。
    """
    frontend_keys = _frontend_project_row_keys()
    assert "updatedAt" in frontend_keys, sorted(frontend_keys)
    assert "createdAt" in frontend_keys, sorted(frontend_keys)

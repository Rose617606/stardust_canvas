r"""`server.routers.memory` 五条路由的出网契约测试。

**对象**：`src/server/routers/memory.py` 的路由层（`list_memories` /
`search_memories` / `read_memory` / `write_memory` / `delete_memory`）、store 层
（`_memory_list` / `_memory_search` / `_memory_read` / `_memory_write` /
`_memory_delete`）与文件层（`_parse_memory_file` / `_serialize_memory_file` /
`_rebuild_memory_index`）。

| 路由 | 成功 | 路由函数 | store 入口 |
|---|---|---|---|
| `GET /api/memory` | 200 `{entries}` | `list_memories` | `_memory_list` |
| `GET /api/memory/search` | 200 `{entries}`（每项多 `match_in`） | `search_memories` | `_memory_search` |
| `GET /api/memory/{scope}/{name}` | 200 `{frontmatter, body, path}` | `read_memory` | `_memory_read` |
| `POST /api/memory` | 200 `{path, created}` | `write_memory` | `_memory_write` |
| `DELETE /api/memory/{scope}/{name}` | 200 `{deleted}` | `delete_memory` | `_memory_delete` |

**本文件自己 include_router**：自建 `FastAPI()` 并挂 `memory_router`，只测路由行为；
接线断言不在本文件。

★ 三处**行为保持**（逐条有牙）：

1. `DELETE` 删不到 ⇒ **200** `{deleted: false}`（不是 404）；
2. `name` **两道校验**：控制器/DTO 那道允许 `_` 且 ≤80（`CONTROLLER_NAME_RE`），store 那道
   **不许 `_`** 且 ≤64（`STORE_NAME_RE`）⇒ 过得了前一把、过不了后一把的名字回 **400**
   （store 那句，不是 404）；
3. 用户可见文案为中文，不暴露 `auto-stripped` 术语；本实现不做剥 type 前缀
   （`_assert_controller_name` 直接按 `CONTROLLER_NAME_RE` 判）。

**DTO 那一层**（`_dto_messages` 的白名单阶段）：三条带 DTO 的路由
（list / search / write）未知键 ⇒ 400 `property X should not exist`；`read` / `remove`
只吃路径参数、**没有 DTO** ⇒ 未知 query 放行（这处不对称保留）。

## 牙口说明

两条按名字宣称次序契约、但体里造不出可观察差异（改坏了照绿）的用例——
`test_write_白名单错误先于属性错误` 与 `test_write_属性间按DTO声明序`——已改成**双错体**
（各带一条独立的、会红的分支），并在下面两条用例的 docstring 里写清"什么样才会红"。

**明写"没有牙、靠谁挡住"的三处**（不假装有）：

| 处 | 为什么钉不住 | 靠谁挡住 |
|---|---|---|
| `_resolved_memory_scopes` 的 `exists` 跳过 | 目录不在时 `_list_memory_files` 本来就回 `[]`（吞 `FileNotFoundError`）⇒ 删掉那行**行为不变**、无用例能区分 | 无（纯等价优化；钉住的是"缺目录 ⇒ 200 空表"这个**可观察**契约） |
| `_locks` 键随索引路径无界增长 | 实现细节：`_lock_for` 对每个索引路径建一把 `threading.Lock`，不回收 | 无（无 HTTP 可观察面） |
| `frontmatter type invalid: None` 里那个 `None` | 该消息只可能从**被静默跳过**的解析失败里出（`_list_memory_files` / `_rebuild_memory_index` 都捕获 `_FrontmatterParseError` 后跳过）⇒ HTTP 面到不了 | 无（无 HTTP 可观察面） |
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers import memory as memory_routes
from server.routers.memory import router as memory_router

# 盘上固定的 mtime（ms）：`updated_at` 由 `_js_iso_from_ms` 精确换算。
_MEM_MTIME_MS = 1_700_000_000_000
_MEM_MTIME_ISO = "2023-11-14T22:13:20.000Z"
_LATER_MTIME_MS = _MEM_MTIME_MS + 60_000
_LATER_MTIME_ISO = "2023-11-14T22:14:20.000Z"

# 这两句是 `src/server/routers/memory.py` 的**用户可见**文案。
# 断言中文文案，不暴露 kebab-case / auto-stripped / regex 等开发术语。
_CONTROLLER_NAME_INVALID_MESSAGE = (
    "名称格式不正确：只能使用小写英文字母、数字、“-”符号和下划线，"
    "并且必须以字母或数字开头，长度 1-80 个字符。"
)
_STORE_NAME_INVALID_MESSAGE = (
    "名称格式不正确：只能使用小写英文字母、数字和“-”符号，不能使用下划线，"
    "并且必须以字母或数字开头，长度 1-64 个字符。"
)


class _CanvasServiceStub:
    """`request.app.state.canvas_service` 的最小形状（本族只取 `workspace_dir`）。"""

    def __init__(self, workspace_dir: str) -> None:
        self.workspace_dir = workspace_dir


class _EventRecorder:
    def __init__(self) -> None:
        self.events: list[tuple[str, Any]] = []

    def emit(self, event: str, payload: Any) -> None:
        self.events.append((event, payload))


def _client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_workspace: bool = True,
) -> tuple[TestClient, Path, Path]:
    """裸 `FastAPI()` ＋ 本族 router，回 `(client, user 目录, project 目录)`。

    `STARDUST_MEMORY_DIR` 指到 tmp：用户域目录由 `_user_memory_dir` 从这一格取，
    不设就会落到用户数据根下的 `memory/`（测试不许碰真家目录）。
    """
    hub_dir = tmp_path / "hub-memory"
    monkeypatch.setenv("STARDUST_MEMORY_DIR", str(hub_dir))
    workspace = tmp_path / "ws"
    app = FastAPI()
    app.state.canvas_service = _CanvasServiceStub(
        str(workspace) if with_workspace else ""
    )
    app.include_router(memory_router)
    return TestClient(app), hub_dir, workspace / ".stardust" / "memory"


def _seed_file(
    directory: Path,
    filename: str,
    *,
    name: str,
    description: str,
    memory_type: str = "user",
    body: str = "body text\n",
    mtime_ms: int = _MEM_MTIME_MS,
) -> Path:
    """按 `_serialize_memory_file` 的盘上形状手写一份记忆文件。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    # `newline=""`：盘上要 LF（`_serialize_memory_file` 与 `_atomic_write` 都不折行）；Windows 默认会把 `\n` 折成 `\r\n`。
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(
            f"---\nname: {name}\ndescription: {description}\ntype: {memory_type}\n---\n\n{body}"
        )
    os.utime(path, ns=(mtime_ms * 1_000_000, mtime_ms * 1_000_000))
    return path


def _write_body(**overrides: Any) -> dict[str, Any]:
    """`POST /api/memory` 的合法七键体（对应 `_WRITE_BODY_SPEC` 的七个键）。"""
    body: dict[str, Any] = {
        "scope": "user",
        "name": "alpha",
        "type": "user",
        "description": "first memory",
        "body": "line one\nline two",
    }
    body.update(overrides)
    return body


def _asset_pin_body(name: str) -> dict[str, Any]:
    """asset-pin 的合法七键体（必须 project 域 ＋ `stardust://asset/…` ＋ 模态；见 `_validate_asset_fields`）。"""
    return _write_body(
        scope="project",
        name=name,
        type="asset-pin",
        asset_uri="stardust://asset/pin",
        asset_modality="image",
    )


def _entry(path: Path, *, scope: str, name: str, description: str, memory_type: str = "user", mtime_iso: str = _MEM_MTIME_ISO) -> dict[str, Any]:
    return {
        "scope": scope,
        "name": name,
        "type": memory_type,
        "description": description,
        "updated_at": mtime_iso,
        "path": str(path),
    }


# ---------------------------------------------------------------------------
# GET /api/memory（`list_memories` / `_memory_list` / `_entry_from_file`）
# ---------------------------------------------------------------------------


def test_list_目录不在则跳过回空entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`exists` 标志为假 ⇒ 整个域跳过；回体是 `{entries: []}`。

    ⚠️ **牙口**：这一条钉住的是**可观察契约**（缺目录 ⇒ 200 空表），
    **钉不住** `if not exists: continue` 那一行——目录不在时 `_list_memory_files` 本来就回
    `[]`（吞 `FileNotFoundError`）⇒ 删掉那行**行为不变**，没有用例能区分。
    不假装它有牙；那一行是"等价优化"。
    """
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory")

    assert response.status_code == 200
    assert response.json() == {"entries": []}


def test_list_六键与键序与mtime降序(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """每项**六键**、键序 `scope,name,type,description,updated_at,path`（`_entry_from_file`），
    `updated_at` ＝ `_js_iso_from_ms` 换算的 ISO 8601 串，表按 mtime **降序**
    （`_memory_list` 的排序）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    older = _seed_file(hub_dir, "user_alpha.md", name="alpha", description="older one")
    newer = _seed_file(
        hub_dir,
        "user_beta.md",
        name="beta",
        description="newer one",
        mtime_ms=_LATER_MTIME_MS,
    )

    response = client.get("/api/memory")

    assert response.status_code == 200
    entries = response.json()["entries"]
    assert entries == [
        _entry(newer, scope="user", name="beta", description="newer one", mtime_iso=_LATER_MTIME_ISO),
        _entry(older, scope="user", name="alpha", description="older one"),
    ]
    assert list(entries[0].keys()) == [
        "scope",
        "name",
        "type",
        "description",
        "updated_at",
        "path",
    ]


def test_list_缺省scope为all并先project后user(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """缺省 `scope` 按 `"all"`；域序 **project 先、user 后**（`_resolved_memory_scopes`）。"""
    client, hub_dir, project_dir = _client(tmp_path, monkeypatch)
    project_file = _seed_file(
        project_dir, "project_p.md", name="p", description="project one", memory_type="project"
    )
    user_file = _seed_file(hub_dir, "user_u.md", name="u", description="user one")

    response = client.get("/api/memory")

    assert response.status_code == 200
    assert response.json()["entries"] == [
        _entry(project_file, scope="project", name="p", description="project one", memory_type="project"),
        _entry(user_file, scope="user", name="u", description="user one"),
    ]


def test_list_scope只收单域(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`scope` 只收单域：`_memory_list` 跳过与 `requested` 不同的作用域。"""
    client, hub_dir, project_dir = _client(tmp_path, monkeypatch)
    _seed_file(project_dir, "project_p.md", name="p", description="project one", memory_type="project")
    user_file = _seed_file(hub_dir, "user_u.md", name="u", description="user one")

    response = client.get("/api/memory", params={"scope": "user"})

    assert response.status_code == 200
    assert response.json()["entries"] == [
        _entry(user_file, scope="user", name="u", description="user one")
    ]


def test_list_坏文件静默跳过(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_list_memory_files` 对解析失败**静默跳过**；`MEMORY.md` 与
    `.snapshots` 不收。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    good = _seed_file(hub_dir, "user_ok.md", name="ok", description="fine")
    hub_dir.joinpath("user_broken.md").write_text("no frontmatter here\n", encoding="utf-8")
    hub_dir.joinpath("MEMORY.md").write_text("# Memory Index\n", encoding="utf-8")
    snapshots = hub_dir / ".snapshots"
    snapshots.mkdir()
    snapshots.joinpath("user_snap.md").write_text(
        "---\nname: snap\ndescription: d\ntype: user\n---\n\nx\n", encoding="utf-8"
    )

    response = client.get("/api/memory")

    assert response.status_code == 200
    assert [entry["name"] for entry in response.json()["entries"]] == ["ok"]
    assert response.json()["entries"][0]["path"] == str(good)


def test_list_scope非法值400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_LIST_QUERY_SPEC` 的 `scope`：`IsIn(LIST_SCOPE_OPTIONS)`。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory", params={"scope": "everywhere"})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "scope must be one of the following values: user, project, all",
    }


def test_list_未知query键400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_dto_messages` 的白名单阶段：未知键 ⇒ 400 `property X should not exist`。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory", params={"foo": "1"})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property foo should not exist",
    }


def test_list_无工作区400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_require_project_root`：`scope != "user"` 且无 baseDir ⇒ 400。"""
    client, _hub, _project = _client(tmp_path, monkeypatch, with_workspace=False)

    response = client.get("/api/memory")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Scope 'all' requires an open workspace; gateway has no baseDir.",
    }


def test_list_只要user域时不需要工作区(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`scope=user` 不要工作区：`list_memories` 对 `user` 传 `None`。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch, with_workspace=False)
    user_file = _seed_file(hub_dir, "user_u.md", name="u", description="user one")

    response = client.get("/api/memory", params={"scope": "user"})

    assert response.status_code == 200
    assert response.json()["entries"] == [
        _entry(user_file, scope="user", name="u", description="user one")
    ]


def test_list_重复query按上游服务形状回数组400逐字(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """重复 query 键 ⇒ **数组**（`files_read._query_value` 的形状）
    ⇒ DTO 的 `IsIn` 对数组败（`_dto_constraint_passes`）。出网同一句。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")

    response = client.get("/api/memory", params=[("scope", "user"), ("scope", "project")])

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "scope must be one of the following values: user, project, all",
    }


# ---------------------------------------------------------------------------
# GET /api/memory/search（`search_memories` / `_memory_search`）
# ---------------------------------------------------------------------------


def test_search_命中description带match_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """命中项在六键之外多一个 `match_in`（`_memory_search`）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    path = _seed_file(hub_dir, "user_alpha.md", name="alpha", description="about pricing", body="nothing here\n")

    response = client.get("/api/memory/search", params={"q": "pricing"})

    assert response.status_code == 200
    entry = response.json()["entries"][0]
    assert entry == {**_entry(path, scope="user", name="alpha", description="about pricing"), "match_in": ["description"]}
    assert list(entry.keys()) == ["scope", "name", "type", "description", "updated_at", "path", "match_in"]


def test_search_命中body带match_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    path = _seed_file(hub_dir, "user_alpha.md", name="alpha", description="plain", body="the body says notebook\n")

    response = client.get("/api/memory/search", params={"q": "notebook"})

    assert response.status_code == 200
    assert response.json()["entries"] == [
        {**_entry(path, scope="user", name="alpha", description="plain"), "match_in": ["body"]}
    ]


def test_search_两处都命中先description后body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`match_in` 次序：先 `description` 再 `body`（`_memory_search` 的追加序）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    path = _seed_file(hub_dir, "user_alpha.md", name="alpha", description="about pricing", body="pricing again\n")

    response = client.get("/api/memory/search", params={"q": "pricing"})

    assert response.status_code == 200
    assert response.json()["entries"] == [
        {**_entry(path, scope="user", name="alpha", description="about pricing"), "match_in": ["description", "body"]}
    ]


def test_search_大小写不敏感(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`needle` 与两侧（description / body）都小写化（`_memory_search`）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="About PRICING", body="x\n")

    response = client.get("/api/memory/search", params={"q": "PrIcInG"})

    assert response.status_code == 200
    assert len(response.json()["entries"]) == 1


def test_search_是纯子串不是分词(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`includes` 是**纯子串、不跨词**：`"pha-beta"` 不在 `"alpha beta"` 里 ⇒ 0 命中；
    反过来 `"ha be"`（跨了空格）**在**里面 ⇒ 1 命中（分词器给不出这个结果）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="alpha beta", body="x\n")

    assert client.get("/api/memory/search", params={"q": "pha-beta"}).json()["entries"] == []
    assert len(client.get("/api/memory/search", params={"q": "ha be"}).json()["entries"]) == 1


def test_search_type过滤(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`type` 给了就只收该类型（`_memory_search` 的类型过滤）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="shared word", memory_type="user")
    keeper = _seed_file(hub_dir, "reference_beta.md", name="beta", description="shared word", memory_type="reference")

    response = client.get("/api/memory/search", params={"q": "shared", "type": "reference"})

    assert response.status_code == 200
    assert response.json()["entries"] == [
        {**_entry(keeper, scope="user", name="beta", description="shared word", memory_type="reference"), "match_in": ["description"]}
    ]


def test_search_空q400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`q` 是空串 ⇒ `_SEARCH_QUERY_SPEC` 的 `IsNotEmpty` 先拦 ⇒ 400 `q should not be empty`。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory/search", params={"q": ""})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "q should not be empty",
    }


def test_search_缺q400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """缺 `q` ⇒ 两条约束**都**失败（`IsNotEmpty` 对缺席也失败），
    注册序（＝装饰器数组反序）里 `IsNotEmpty` 在前 ⇒ 出网的是 `q should not be empty`
    （`_dto_messages`；同口径见 `src/canvas/asset_center/dto_adapter.py` 的 `_constraint_passes` 注释）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory/search")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "q should not be empty",
    }


def test_search_type非法值400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`type` 不在六类 ⇒ `_SEARCH_QUERY_SPEC` 的 `IsIn` 先拦——store 那句
    `type invalid:`（`_memory_search`）从 REST **到不了**。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="word", body="word\n")

    response = client.get("/api/memory/search", params={"q": "word", "type": "audio"})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": (
            "type must be one of the following values: "
            "user, feedback, project, reference, media-style, asset-pin"
        ),
    }


def test_search_重复q回数组400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`?q=a&q=b` ⇒ 数组 ⇒ `IsString` 败（`IsNotEmpty` 对数组**过**）⇒ 出网 `q must be a string`。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory/search", params=[("q", "a"), ("q", "b")])

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "q must be a string",
    }


def test_search_未知query键400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory/search", params={"q": "x", "nope": "1"})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property nope should not exist",
    }


# ---------------------------------------------------------------------------
# GET /api/memory/{scope}/{name}（`read_memory` / `_memory_read`）
# ---------------------------------------------------------------------------


def test_read_200回frontmatter与body与path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """回体 `{frontmatter, body, path}`（`_memory_read`）；`frontmatter` 键序见
    `_parse_memory_file`。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    path = _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc", body="hello body\n")

    response = client.get("/api/memory/user/alpha")

    assert response.status_code == 200
    assert response.json() == {
        "frontmatter": {"name": "alpha", "description": "hello desc", "type": "user"},
        "body": "hello body\n",
        "path": str(path),
    }


def test_read_project域(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`scope=project` 时 `project_root` **必填**（`_user_only_project_root` → `_require_project_root`）。"""
    client, _hub, project_dir = _client(tmp_path, monkeypatch)
    path = _seed_file(
        project_dir, "project_p.md", name="p", description="project one", memory_type="project", body="x\n"
    )

    response = client.get("/api/memory/project/p")

    assert response.status_code == 200
    assert response.json()["path"] == str(path)
    assert response.json()["frontmatter"]["type"] == "project"


def test_read_查无404逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`记忆不存在：` 开头那条 ⇒ **404**（`_store_error_response`）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")

    response = client.get("/api/memory/user/missing")

    assert response.status_code == 404
    assert response.json() == {
        "code": "MEMORY_NOT_FOUND",
        "message": "记忆不存在：user/missing",
    }


def test_read_scope非法400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_assert_scope`。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory/everywhere/alpha")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "scope must be 'user' or 'project', got 'everywhere'",
    }


def test_read_名字形状非法400连auto_stripped句(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_assert_controller_name`：用户文案为中文；
    **不做“剥 type 前缀”**（直接按 `CONTROLLER_NAME_RE` 判），也不暴露 `auto-stripped` 术语。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.get("/api/memory/user/Alpha")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": _CONTROLLER_NAME_INVALID_MESSAGE,
    }


def test_read_下划线名过控制器不过store_400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ **两道校验**：控制器 `CONTROLLER_NAME_RE` 收 `_`，store `STORE_NAME_RE` **不收** ⇒ 400（store 那句），
    **不是 404**（`_memory_read` 先 `_validate_name` 再找文件）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_a_b.md", name="a_b", description="underscore name")

    response = client.get("/api/memory/user/a_b")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": _STORE_NAME_INVALID_MESSAGE,
    }


def test_read_project无工作区400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _hub, _project = _client(tmp_path, monkeypatch, with_workspace=False)

    response = client.get("/api/memory/project/p")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Scope 'project' requires an open workspace; gateway has no baseDir.",
    }


def test_read_asset_pin的frontmatter键序(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_parse_memory_file` 的键序：`name` / `description` / `type` / `asset_uri` /
    `asset_modality`——读侧与写侧同一份形状（`_serialize_memory_file`）。"""
    client, _hub, project_dir = _client(tmp_path, monkeypatch)
    client.post(
        "/api/memory",
        json=_write_body(
            scope="project",
            name="pin",
            type="asset-pin",
            asset_uri="stardust://asset/one",
            asset_modality="video",
            body="",
        ),
    )

    response = client.get("/api/memory/project/pin")

    assert response.status_code == 200
    assert list(response.json()["frontmatter"].keys()) == [
        "name",
        "description",
        "type",
        "asset_uri",
        "asset_modality",
    ]
    assert response.json()["frontmatter"]["asset_uri"] == "stardust://asset/one"
    assert response.json()["body"] == ""
    assert (project_dir / "asset_pin_pin.md").exists()


def test_write_带冒号的description加引号再读回原样(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_quote_if_needed`：带 `:` 的描述落盘时被引号包住，
    读回来由 `_unquote` 去引号——写读一圈不掉字。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)

    client.post("/api/memory", json=_write_body(description="tip: keep it short"))

    assert 'description: "tip: keep it short"' in (hub_dir / "user_alpha.md").read_text(
        encoding="utf-8"
    )
    assert client.get("/api/memory/user/alpha").json()["frontmatter"]["description"] == (
        "tip: keep it short"
    )


def test_read_手写文件的provenance与compacted_from也认(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_parse_memory_file` 的可选键：`source` / `extracted_at` 与流式列表
    `compacted_from`（`extracted_at` 的写侧校验要求 `source=auto`，见 `_validate_provenance`）。
    ⚠️ 这两键**写**侧从 REST 进不来（`_WRITE_BODY_SPEC` 只收七键），但**读**侧认盘上有它们的文件。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    hub_dir.mkdir(parents=True, exist_ok=True)
    with open(hub_dir / "user_auto.md", "w", encoding="utf-8", newline="") as handle:
        handle.write(
            "---\nname: auto-one\ndescription: from extractor\ntype: feedback\n"
            "source: auto\nextracted_at: 2026-10-03T01:02:03.000Z\n"
            "compacted_from: [alpha, \"b, c\"]\n---\n\nbody\n"
        )

    response = client.get("/api/memory/user/auto-one")

    assert response.status_code == 200
    assert response.json()["frontmatter"] == {
        "name": "auto-one",
        "description": "from extractor",
        "type": "feedback",
        "source": "auto",
        "extracted_at": "2026-10-03T01:02:03.000Z",
        "compacted_from": ["alpha", "b, c"],
    }


def test_read_未知query放行_没有DTO(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`read` 只吃路径参数、**没有 DTO** ⇒ 未知 query **放行**（这处不对称保留）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")

    response = client.get("/api/memory/user/alpha", params={"foo": "1"})

    assert response.status_code == 200


# ---------------------------------------------------------------------------
# POST /api/memory（`write_memory` / `_memory_write`）
# ---------------------------------------------------------------------------


def test_write_新建200回path与created_true(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """回体 `{path, created}`，成功码 **200**（不是默认的 201）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body())

    assert response.status_code == 200
    expected = hub_dir / "user_alpha.md"
    assert response.json() == {"path": str(expected), "created": True}


def test_write_盘上文件形状与MEMORY_md重建(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_serialize_memory_file` ＋ `_rebuild_memory_index`。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)

    client.post("/api/memory", json=_write_body(body="line one\nline two"))

    written = hub_dir / "user_alpha.md"
    assert written.read_text(encoding="utf-8") == (
        "---\nname: alpha\ndescription: first memory\ntype: user\n---\n\nline one\nline two\n"
    )
    # 头四行 ＝ `_INDEX_HEADER`；条目行 `- [name](file) — desc`；
    # 有条目时再补一个空元素 ⇒ 整串以**一个**换行收尾（`_rebuild_memory_index`）。
    assert (hub_dir / "MEMORY.md").read_text(encoding="utf-8") == (
        "# Memory Index\n\n"
        "<!-- AUTO-GENERATED by @stardust/mcp-tools memory_write/memory_delete; do not edit manually -->\n"
        "\n- [alpha](user_alpha.md) — first memory\n"
    )


def test_write_同内容再写created_false(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`created = not _file_exists(target)`——同名再写是**更新**，不是新建。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    assert client.post("/api/memory", json=_write_body()).json()["created"] is True
    second = client.post("/api/memory", json=_write_body(body="changed body"))

    assert second.status_code == 200
    assert second.json()["created"] is False
    assert client.get("/api/memory/user/alpha").json()["body"] == "changed body\n"


def test_write_七键透传_asset_pin落project域(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """七键透传（`_WRITE_BODY_SPEC`）；`asset-pin` 必须 `scope=project`
    ＋ `stardust://asset/<id>`（`_validate_asset_fields`）。"""
    client, _hub, project_dir = _client(tmp_path, monkeypatch)

    response = client.post(
        "/api/memory",
        json=_write_body(
            scope="project",
            name="pin",
            type="asset-pin",
            asset_uri="stardust://asset/Abc_123-x",
            asset_modality="image",
        ),
    )

    assert response.status_code == 200
    written = project_dir / "asset_pin_pin.md"
    assert response.json() == {"path": str(written), "created": True}
    assert written.read_text(encoding="utf-8") == (
        "---\nname: pin\ndescription: first memory\ntype: asset-pin\n"
        "asset_uri: \"stardust://asset/Abc_123-x\"\nasset_modality: image\n---\n\nline one\nline two\n"
    )


def test_write_非asset_pin带asset_uri400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_validate_asset_fields` 的 else 支。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(asset_uri="stardust://asset/x"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "asset_uri is only allowed when type='asset-pin' (got type='user')",
    }


def test_write_asset_pin非project域400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post(
        "/api/memory",
        json=_write_body(type="asset-pin", asset_uri="stardust://asset/x", asset_modality="image"),
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": (
            "type='asset-pin' requires scope='project' "
            "(asset URIs are not stable across projects)"
        ),
    }


def test_write_asset_uri形状非法400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`ASSET_URI_RE`（`_validate_asset_fields` 里用）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post(
        "/api/memory",
        json=_write_body(
            scope="project",
            type="asset-pin",
            asset_uri="stardust://asset/has space",
            asset_modality="image",
        ),
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "asset_uri must match /^stardust:\\/\\/asset\\/[a-zA-Z0-9_-]+$/: stardust://asset/has space",
    }


def test_write_description空400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_validate_description`；DTO 的 `IsNotEmpty` 先拦（`_WRITE_BODY_SPEC`）
    ⇒ 出网的是 DTO 那句。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(description=""))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "description should not be empty",
    }


def test_write_description带换行400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DTO 放行（是 string、非空、≤200）⇒ 落 store 那句 `description must be a single line`
    （`_validate_description`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(description="two\nlines"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "description must be a single line",
    }


def test_write_description超200400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`MAX_MEMORY_DESCRIPTION_LENGTH`（200）——DTO 那句先出。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(description="d" * 201))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "description must be shorter than or equal to 200 characters",
    }


def test_write_body超30720字节400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DTO 的 `MaxLength(61440)` 放行 40000 字（`DTO_MAX_MEMORY_BODY_LENGTH`），store 按 **UTF-8 字节**
    限 30720（`_validate_body` / `MAX_MEMORY_BODY_BYTES`）⇒ 落 store 那句。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(body="x" * 40_000))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "body exceeds 30720 bytes (got 40000)",
    }


def test_write_body按字节不是按字符(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_validate_body` 用 `len(body.encode("utf-8"))` 量字节：11000 个汉字 ＝ 33000 字节 > 30720；
    11000 个 ASCII 字符 ＝ 11000 字节 ≤ 30720 ⇒ 一拒一收。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    rejected = client.post("/api/memory", json=_write_body(body="汉" * 11_000))
    accepted = client.post("/api/memory", json=_write_body(name="beta", body="x" * 11_000))

    assert rejected.status_code == 400
    assert rejected.json()["message"] == "body exceeds 30720 bytes (got 33000)"
    assert accepted.status_code == 200


def test_write_名字非法400连auto_stripped句(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """控制器那道 `_assert_controller_name`：文案为中文；
    **不做“剥 type 前缀”**（直接按 `CONTROLLER_NAME_RE` 判），也不暴露 `auto-stripped`。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(name="user_Alpha"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": _CONTROLLER_NAME_INVALID_MESSAGE,
    }
    assert not hub_dir.exists()


def test_write_名字超80先落DTO那句(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`DTO_MAX_MEMORY_NAME_LENGTH`（80）在控制器那句之前跑（`_dto_messages` 先于 `_assert_controller_name`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(name="a" * 81))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "name must be shorter than or equal to 80 characters",
    }


def test_write_下划线名400_store那把尺子(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ **两道校验**：>64 字符或带 `_` 的名字过得了控制器、过不了 store（`STORE_NAME_RE`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(name="a_b"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": _STORE_NAME_INVALID_MESSAGE,
    }


@pytest.mark.parametrize(
    ("description", "expected_message"),
    [
        # `😀`×101：202 码元 − **101 个代理对** − 0 个 VS ＝ 101 ⇒ DTO 过；
        # store 按裸长度＝202 > 200 ⇒ 落 store 那句（`_is_length_units` 与 `_validate_description` 的量法之差）。
        ("😀" * 101, "description exceeds 200 chars (got 202)"),
        # `a`+VS16 ×101：202 码元 − 0 个代理对 − **101 个 VS 序列** ＝ 101 ⇒ DTO 过；
        # store 裸长度＝202 ⇒ 同一条 store 句（`_is_length_units` 的另一个减项）。
        ("a️" * 101, "description exceeds 200 chars (got 202)"),
    ],
)
def test_write_description按isLength量_不是裸码元(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, description: str, expected_message: str
) -> None:
    """★ **DTO 的 `MaxLength` 量的是 `isLength` 语义**
    （`_is_length_units`：`码元 − 变体选择符序列数 − 代理对个数`），
    **不是裸 `utf16_length`**。

    ⚠️ 差别在非 BMP 字符与变体选择符上：若改用裸码元量，这两格会**错出 DTO 那条
    `description must be shorter than or equal to 200 characters`**。BMP 字符（汉字/ASCII）
    上两种量法一致，所以其余用例盖不到这一格。
    """
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(description=description))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": expected_message,
    }


def test_write_name含emoji按isLength量(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`"😀"×41`：82 码元 − 41 代理对 ＝ 41 ⇒ **DTO 过** ⇒ 落**控制器**那句
    （`_assert_controller_name`）。若按裸码元量（82 > 80），出网的会是 DTO 的 maxLength 句。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(name="😀" * 41))

    assert response.status_code == 400
    assert response.json()["message"] == _CONTROLLER_NAME_INVALID_MESSAGE
    assert not hub_dir.exists()


def test_write_asset_pin时库缺失落一行warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """`_warn_if_asset_db_missing`：`<工作区>/.stardust/index.sqlite` 不在 ⇒
    打一行 `asset DB not found … asset_uri existence not verified`；库在 ⇒ **不打**。

    本实现落 logger——这一条钉的是"**打不打**"。
    """
    client, _hub, _project = _client(tmp_path, monkeypatch)

    with caplog.at_level(logging.WARNING, logger="server.routers.memory"):
        assert client.post("/api/memory", json=_asset_pin_body("one")).status_code == 200
    assert any("asset DB not found" in record.getMessage() for record in caplog.records)

    caplog.clear()
    (tmp_path / "ws" / ".stardust" / "index.sqlite").write_bytes(b"")
    with caplog.at_level(logging.WARNING, logger="server.routers.memory"):
        assert client.post("/api/memory", json=_asset_pin_body("two")).status_code == 200
    assert not [r for r in caplog.records if "asset DB not found" in r.getMessage()]


def test_write_scope非法值400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_WRITE_BODY_SPEC` 的 `scope`：`IsIn(SCOPE_OPTIONS)`（user / project）——**没有 all**。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(scope="all"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "scope must be one of the following values: user, project",
    }


def test_write_type非法值400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_WRITE_BODY_SPEC` 的 `type`：`IsIn(MEMORY_TYPES)`——store 那句
    `type invalid:`（`_memory_write`）从 REST **到不了**。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(type="audio"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": (
            "type must be one of the following values: "
            "user, feedback, project, reference, media-style, asset-pin"
        ),
    }


def test_write_未知body键400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_dto_messages` 的白名单阶段先于属性校验。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(source="auto"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property source should not exist",
    }


def test_write_白名单错误先于属性错误(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_dto_messages` 里白名单先于属性循环（同口径见 `src/canvas/asset_center/dto_adapter.py`）——
    体里**同时**有未知键与一条会失败的 DTO 属性（`scope="all"`）⇒ 出网的是**白名单**那句。

    ⚠️ **牙口**：体若只有 `name="Bad", foo=1`——`name="Bad"` 在 DTO 层**全过**
    （是 string、非空、≤80）⇒ 只有"白名单"一种错 ⇒ **次序对调也照绿**（名义牙）。
    本用例用双错体：把白名单错误挪到属性错误之后 ⇒ 出网变成
    `scope must be one of the following values: user, project` ⇒ **红**。
    """
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(scope="all", foo=1))

    assert response.status_code == 400
    assert response.json()["message"] == "property foo should not exist"


def test_write_属性间按DTO声明序(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """属性次序＝DTO 声明序：`scope` 在 `type` 之前（`_WRITE_BODY_SPEC`）⇒ 两处都坏时
    出网的是 **`scope`** 那句。

    ⚠️ **牙口**：体若只有 `scope="all", name="Bad"`——`name="Bad"` 在 DTO 层全过 ⇒
    只有**一条**属性错 ⇒ **属性遍历反序也照绿**（名义牙）。本用例用双错体：
    把属性遍历反序 ⇒ 出网变成 `type must be one of the following values: …` ⇒ **红**。
    """
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=_write_body(scope="all", type="audio"))

    assert response.status_code == 400
    assert response.json()["message"] == "scope must be one of the following values: user, project"


def test_write_数组体400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """体是数组 ⇒ plainToInstance 出**下标键**（`"0"`）⇒ 白名单拒（同 `dto.py` 引擎口径）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post("/api/memory", json=[1, 2])

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "property 0 should not exist",
    }


def test_write_畸形JSON400(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """JSON 解析在控制器之前失败 ⇒ 400 `INVALID_JSON`（`_parse_json_body` / `_invalid_json`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.post(
        "/api/memory", content=b"{", headers={"content-type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


def test_write_超100KB413(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """请求体上限 100KB（`JSON_BODY_LIMIT_BYTES` / `_read_json_body_within_limit`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)
    payload = b'{"name":"a","description":"d","type":"user","body":"' + b"x" * 110_000 + b'"}'

    response = client.post(
        "/api/memory", content=payload, headers={"content-type": "application/json"}
    )

    assert response.status_code == 413
    assert response.json() == {"code": "PAYLOAD_TOO_LARGE"}


def test_write_project无工作区400_服务那句先出(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`scope == "project"` 时 `write_memory` 先问 `_require_project_root` ⇒ 出网的是
    `Scope 'project' requires an open workspace; gateway has no baseDir.`
    （**不是** store 那句 `projectRoot is required when scope === 'project'`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch, with_workspace=False)

    response = client.post("/api/memory", json=_write_body(scope="project"))

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Scope 'project' requires an open workspace; gateway has no baseDir.",
    }


def test_write_发memory_changed事件_created(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """写成功**无条件**发事件（`_emit_changed`），`action` 按 `created` 二选一。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)
    recorder = _EventRecorder()
    memory_routes.set_event_bus(recorder)
    try:
        client.post("/api/memory", json=_write_body())
    finally:
        memory_routes.set_event_bus(None)

    assert recorder.events == [
        (
            "memory:changed",
            {
                "type": "memory_changed",
                "scope": "user",
                "name": "alpha",
                "action": "created",
            },
        )
    ]


def test_write_同内容再写事件action为updated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _hub, _project = _client(tmp_path, monkeypatch)
    client.post("/api/memory", json=_write_body())
    recorder = _EventRecorder()
    memory_routes.set_event_bus(recorder)
    try:
        client.post("/api/memory", json=_write_body())
    finally:
        memory_routes.set_event_bus(None)

    assert recorder.events[0][1]["action"] == "updated"


def test_write_默认总线吃掉载荷不炸(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """默认 `NullEventBus`：载荷照拼、emit 丢掉（`src/canvas/event_bus.py` 的 `NullEventBus`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    assert client.post("/api/memory", json=_write_body()).status_code == 200


# ---------------------------------------------------------------------------
# DELETE /api/memory/{scope}/{name}（`delete_memory` / `_memory_delete`）
# ---------------------------------------------------------------------------


def test_delete_存在200deleted_true并删盘(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`{deleted: true}` ＋ `_rebuild_memory_index`。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    seeded = _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")

    response = client.delete("/api/memory/user/alpha")

    assert response.status_code == 200
    assert response.json() == {"deleted": True}
    assert not seeded.exists()
    assert (hub_dir / "MEMORY.md").read_text(encoding="utf-8").startswith("# Memory Index\n")


def test_delete_删不到也回200_deleted_false(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ **行为保持**：找不到同名 ⇒ `{deleted: false}` ＋ **200**（不是 404）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")

    response = client.delete("/api/memory/user/missing")

    assert response.status_code == 200
    assert response.json() == {"deleted": False}
    assert (hub_dir / "user_alpha.md").exists()


def test_delete_unlink遇ENOENT也回deleted_false(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`os.unlink` 遇 `FileNotFoundError` ⇒ `{deleted: false}`（`_memory_delete`）——
    名字**查得到**、文件却在 `unlink` 前一刻没了（竞态）。

    造法：只把 `_list_memory_files` 这一跳换成"报一个不存在的路径"的桩（不动实现）。
    """
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    ghost = hub_dir / "user_ghost.md"
    hub_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(
        memory_routes,
        "_list_memory_files",
        lambda directory: [
            {
                "path": str(ghost),
                "frontmatter": {"name": "ghost", "description": "d", "type": "user"},
                "body": "",
                "mtime_ms": 0.0,
            }
        ],
    )

    response = client.delete("/api/memory/user/ghost")

    assert response.status_code == 200
    assert response.json() == {"deleted": False}
    assert not ghost.exists()


def test_delete_删不存在会建出空MEMORY_md_沿用的副作用(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ **可观察副作用**：`_with_memory_lock` 先 `os.makedirs(..., exist_ok=True)` ＋
    `open(target, "a")` 建索引（锁的就是索引路径）⇒ **删一个不存在的名字**也会把记忆目录与一份
    **空** `MEMORY.md` 建出来（`{deleted: false}` 那一支**不**重建索引，
    所以留下的是建索引时那个 0 字节文件）。

    **判定**：**不是缺陷**——它是 `_with_memory_lock` 这两步的直接后果；这一条把它钉住：
    将来谁把这行删了/挪了，会红。
    """
    client, hub_dir, _project = _client(tmp_path, monkeypatch)

    response = client.delete("/api/memory/user/nope")

    assert response.status_code == 200
    assert response.json() == {"deleted": False}
    index = hub_dir / "MEMORY.md"
    assert index.exists()
    assert index.read_text(encoding="utf-8") == ""


def test_delete_scope非法400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.delete("/api/memory/all/alpha")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "scope must be 'user' or 'project', got 'all'",
    }


def test_delete_名字形状非法400连auto_stripped句(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """大写过不了控制器那道校验（`CONTROLLER_NAME_RE`）⇒ 400 中文那句（`_CONTROLLER_NAME_INVALID_MESSAGE`）。"""
    client, _hub, _project = _client(tmp_path, monkeypatch)

    response = client.delete("/api/memory/user/Alpha_beta")

    assert response.status_code == 400
    assert response.json()["message"] == _CONTROLLER_NAME_INVALID_MESSAGE


def test_delete_下划线名400_store那把尺子(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """★ 两道校验的删侧：`_` 名过控制器、过 store 的前半、死在 store 那句上（400，不是 200）。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_a_b.md", name="a_b", description="underscore name")

    response = client.delete("/api/memory/user/a_b")

    assert response.status_code == 400
    assert response.json()["message"] == _STORE_NAME_INVALID_MESSAGE


def test_delete_事件只在真删时发(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`if removed["deleted"]: _emit_changed(...)`——删不到**不发**事件。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")
    recorder = _EventRecorder()
    memory_routes.set_event_bus(recorder)
    try:
        client.delete("/api/memory/user/missing")
        assert recorder.events == []
        client.delete("/api/memory/user/alpha")
    finally:
        memory_routes.set_event_bus(None)

    assert recorder.events == [
        (
            "memory:changed",
            {
                "type": "memory_changed",
                "scope": "user",
                "name": "alpha",
                "action": "deleted",
            },
        )
    ]


def test_delete_project无工作区400逐字(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _hub, _project = _client(tmp_path, monkeypatch, with_workspace=False)

    response = client.delete("/api/memory/project/p")

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "Scope 'project' requires an open workspace; gateway has no baseDir.",
    }


def test_delete_未知query放行_没有DTO(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`remove` 只吃路径参数、没有 DTO ⇒ 未知 query **放行**。"""
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_alpha.md", name="alpha", description="hello desc")

    response = client.delete("/api/memory/user/alpha", params={"foo": "1"})

    assert response.status_code == 200
    assert response.json() == {"deleted": True}


# ---------------------------------------------------------------------------
# 读盘：非法 UTF-8（`_read_text`；同口径见 `src/canvas/asset_preview.py` 的 `_read_text_lossy`）
# ---------------------------------------------------------------------------


def _write_bad_byte_memory(directory: Path, name: str) -> Path:
    """手写一份 frontmatter 合法、**正文含非法 UTF-8** 的记忆文件（`\\xff\\xfe`）。"""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"user_{name}.md"
    with open(path, "wb") as handle:
        handle.write(
            f"---\nname: {name}\ndescription: broken bytes\ntype: user\n---\n\nbody ".encode()
            + b"\xff\xfe"
            + b" tail\n"
        )
    return path


def test_坏字节的md按替换读_不把整族打成500(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`_read_text` 对非法 UTF-8 是**替换**（U+FFFD）、**永不抛**
    （`_list_memory_files` 与 `_rebuild_memory_index` 都走它）。

    ⚠️ **为什么要钉**：`_read_text` 若走**严格** UTF-8 ⇒ 目录里一个坏字节会把 list/read
    打成 **500**、把 POST 也打成 **500**（写已落盘、索引没重建）。同口径见
    `src/canvas/asset_preview.py` 的 `_read_text_lossy` ＋ `src/canvas/files_read_service.py`
    模块 docstring 的 UTF-8 解码段。
    """
    client, hub_dir, _project = _client(tmp_path, monkeypatch)
    _seed_file(hub_dir, "user_ok.md", name="ok", description="fine")
    bad = _write_bad_byte_memory(hub_dir, "bad")

    listing = client.get("/api/memory")
    assert listing.status_code == 200
    assert sorted(entry["name"] for entry in listing.json()["entries"]) == ["bad", "ok"]

    read = client.get("/api/memory/user/bad")
    assert read.status_code == 200
    assert "�" in read.json()["body"]
    assert read.json()["path"] == str(bad)

    # 写路径：坏字节文件在目录里时，写照样 200 且**索引照重建**（严格解码下这里会是 500）
    written = client.post("/api/memory", json=_write_body())
    assert written.status_code == 200
    index = (hub_dir / "MEMORY.md").read_text(encoding="utf-8")
    assert "- [ok](user_ok.md) — fine" in index
    assert "- [bad](user_bad.md) — broken bytes" in index

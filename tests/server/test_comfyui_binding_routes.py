r"""三条写/读绑定路由的**路由体**（被测件：`server/routers/comfyui_workflows.py`）。

| # | 路由 |
|---|---|
| #5 | `GET /api/comfyui/node-workflows/{source_node_id}` |
| #8 | `POST /api/comfyui/workflows/{workflow_id}/open` |
| #7 | `POST /api/comfyui/workflows/{workflow_id}/clear-deleted-bindings` |

## 期望值（按行为契约写，不从被测实现反推）

| 格 | 期望 |
|---|---|
| #5 回体键与键序 | 见 `NODE_WORKFLOW_KEYS` |
| #5 的降级：`graph` / `groups` / `models` / `short_desc` 恒不出现 | 条件键（有内容才出现，本仓恒不出现）；数据源是界面格式图，本仓只有提交格式 |
| #5 `inputs` / `outputs` / `link_count` 取空 | "空得看得见"同 G-11 `model_dependencies` 口径 |
| #5 的 400 | `INVALID_NODE_WORKFLOW`，三种不像话的节点同一句话 |
| #8 回体 | `{status, workflow_id, node_id}`；`request_id` / `delivered` 缺省（无 WS） |
| #8 的 400 | 四格形状闸逐句固定，见 `test_打开_body_四格形状闸_逐句` 的参数表 |
| #8 造出来的节点 | `type` 是 `file`、`data.pluginId` 是 `comfyui`、绑定的两格在、摆位键是 `workflow` |
| #7 回体 | `{workflow_id, cleared_node_ids}` |
| #7 的 400 | `INVALID_CLEAR_DELETED_BINDINGS`，一句固定文案 |
| #7 清掉/落下的那几格 | `undefined` 七格删键，另外三格落地；没点名的键不动 |

## 夹具

`client` 是**裸 `FastAPI()` ＋ 被测模块那个真 router**（接线归接线包，本文件不许碰 `app.py`）。
**额外**给它挂了一个**真的 `Canvas`**（`app.state.canvas_service`）——这三条路由的判据
就在画布上，假服务会把它们盖住。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.service import Canvas
from canvas.vault_store import VaultStore
from server.routers import comfyui_workflows
from server.routers.comfyui_workflows import (
    router as comfyui_workflows_router,
)

# ── 三条路径：**字面量**，不从被测模块 import ──────────────────────────

NODE_WORKFLOWS_LITERAL = "/api/comfyui/node-workflows/{source_node_id}"
CLEAR_DELETED_BINDINGS_LITERAL = (
    "/api/comfyui/workflows/{workflow_id}/clear-deleted-bindings"
)
OPEN_LITERAL = "/api/comfyui/workflows/{workflow_id}/open"

WORKFLOWS_JSON_NAME = "comfyui-workflows"
COMFYUI_PLUGIN_ID = "comfyui"

# 一份最小的**提交格式**本体。
_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"steps": 20}},
    "4": {"class_type": "LoadImage", "inputs": {"image": "in.png"}},
}

# #5 `detail` 的键与键序（`source_template_id` 是条件键，另算）。
NODE_WORKFLOW_KEYS: list[str] = [
    "id",
    "name",
    "title",
    "source",
    "node_count",
    "node_types",
    "inputs",
    "outputs",
    "link_count",
    "source_node_id",
    "effective_source",
    "source_sha256",
    "current_workflow_id",
    "state",
    "has_unsaved_changes",
]

# 降级那几族：三个界面格式派生字段取"空" ＋ 四个条件键恒不出现 ＋
# `draft_updated_at` 缺省（无草稿槽）。
DEGRADED_EMPTY_FIELDS: dict[str, Any] = {
    "inputs": [],
    "outputs": [],
    "link_count": 0,
}
DEGRADED_ABSENT_FIELDS: tuple[str, ...] = (
    "short_desc",
    "groups",
    "models",
    "graph",
    "draft_updated_at",
)


@pytest.fixture
def workflow_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """工作流目录（走被测件自己的三级兜底 env）。"""
    root = tmp_path / WORKFLOWS_JSON_NAME
    root.mkdir()
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))
    yield root


@pytest.fixture(autouse=True)
def plugin_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """插件数据目录（名单 / 显示覆盖）——`autouse`。"""
    root = tmp_path / "plugin-data"
    monkeypatch.setenv("STARDUST_PLUGIN_DATA_DIR", str(root))
    yield root / "comfyui"


@pytest.fixture(autouse=True)
def plugin_roots(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """插件安装根（#8 造节点时按它找 `comfyui/manifest.json`）——`autouse`，两个 env 根都指 tmp。

    插件根按 `[user, bundled?, installed]` 排序：bundled 走 `STARDUST_BUNDLED_PLUGINS_DIR`，
    installed 走 `STARDUST_PLUGINS_DIR`；user 那一支**没有 env 旋钮**，处置与
    `skills_service.user_skills_dir()` 一致：不存在就当没有这一支（本机与 CI 都没有它）。
    ⇒ 本夹具保证"盘上没有 comfyui 货单"是**默认态**（820×480 兜底那几条旧用例因此仍成立），
    要测"货单声明格"的用例自己往这个根里种一份。交出来的是 **bundled** 那个根。
    """
    bundled = tmp_path / "plugins"
    bundled.mkdir()
    installed = tmp_path / "installed-plugins"
    installed.mkdir()
    monkeypatch.setenv("STARDUST_BUNDLED_PLUGINS_DIR", str(bundled))
    monkeypatch.setenv("STARDUST_PLUGINS_DIR", str(installed))
    yield bundled


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    """这一份画布的权威文件（`Canvas` 的落点由这里给）。"""
    return tmp_path / "canvas.json"


@pytest.fixture
def client(tmp_path: Path, canvas_path: Path) -> Iterator[TestClient]:
    """裸 `FastAPI()` ＋ 真 router ＋ **真 `Canvas`**（见模块头）。"""
    # 先把索引库开出来，免得"历史画布 ＋ 没有索引"把服务挡在拒启闸上。
    VaultStore.open(tmp_path).close()
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    app.state.canvas_service = Canvas(canvas_path)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# ── 语料与读数小件 ──────────────────────────────────────────────────────


def _put_workflow(root: Path, workflow_id: str, *, api: Any = None, manifest: Any = None) -> None:
    (root / f"{workflow_id}.json").write_text(
        json.dumps(_API if api is None else api, ensure_ascii=False), encoding="utf-8"
    )
    if manifest is not None:
        (root / f"{workflow_id}.manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )


def _put_plugin_manifest(plugins_root: Path, manifest: Any) -> Path:
    """往插件根下种一份 `<root>/comfyui/manifest.json`（#8 读的那一份）。"""
    plugin_dir = plugins_root / COMFYUI_PLUGIN_ID
    plugin_dir.mkdir(parents=True, exist_ok=True)
    path = plugin_dir / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return path


def _comfy_node(
    node_id: str, *, workflow_id: str = "", name: str | None = None, **extra: Any
) -> dict[str, Any]:
    data: dict[str, Any] = {"pluginId": COMFYUI_PLUGIN_ID}
    if workflow_id:
        data["currentWorkflowId"] = workflow_id
    if name is not None:
        data["currentWorkflowName"] = name
    data.update(extra)
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "size": {"width": 820, "height": 480},
        "data": data,
    }


def _seed_canvas(canvas_path: Path, nodes: list[dict[str, Any]]) -> None:
    """直接把画布写到盘上（服务冷加载它）——播种不经过被测的那几条路。"""
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _persisted(canvas_path: Path) -> dict[str, Any]:
    return json.loads(canvas_path.read_text(encoding="utf-8"))


def _node_on_disk(canvas_path: Path, node_id: str) -> dict[str, Any]:
    for node in _persisted(canvas_path)["nodes"]:
        if node["id"] == node_id:
            return node
    raise AssertionError(f"node {node_id!r} not on disk")


def _sha256(api: Any) -> str:
    """用例里**现算**的 `sha256(提交格式本体)`（紧凑分隔＝`JSON.stringify` 默认）。"""
    return hashlib.sha256(
        json.dumps(api, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


# ══════════════════════════════════════════════════════════════════════
# 一、#5 `GET /api/comfyui/node-workflows/{source_node_id}`
# ══════════════════════════════════════════════════════════════════════


def test_节点工作流_正路_键与键序_且降级那几格逐格(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """回体**就是 detail**；键序由 `NODE_WORKFLOW_KEYS` 钉住。

    同一条用例把"降级"那几族一起钉住：三个界面派生字段取空、四个条件键与
    `draft_updated_at` 都不出现（见模块头那张表）。
    """
    _put_workflow(workflow_dir, "w")
    _seed_canvas(canvas_path, [_comfy_node("n1", workflow_id="w")])

    response = client.get(NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1"))
    assert response.status_code == 200, response.text
    body = response.json()

    assert list(body) == NODE_WORKFLOW_KEYS, body
    assert body["id"] == "w"
    assert body["name"] == "w"
    assert body["title"] == "w"
    assert body["source"] == "user"
    assert body["node_count"] == 2
    assert body["node_types"] == ["KSampler", "LoadImage"]
    assert body["source_node_id"] == "n1"
    assert body["effective_source"] == "node_draft"
    assert body["source_sha256"] == _sha256(_API)
    assert body["current_workflow_id"] == "w"
    assert body["state"] == "saved"
    assert body["has_unsaved_changes"] is False
    for key, value in DEGRADED_EMPTY_FIELDS.items():
        assert body[key] == value, (key, body[key])
    for key in DEGRADED_ABSENT_FIELDS:
        assert key not in body, (key, body)


def test_节点工作流_source_template_id_非空才出现(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """`source_template_id` 那一格：`.trim()` 之后**真值**才展开（空串不出现）。

    两格互为对照：带一个非空值 ⇒ 出现且**排在 `current_workflow_id` 之后**；
    带一个全空白 ⇒ 与"没给"同格（`.trim()` 之后是空串，按假值处理）。
    """
    _put_workflow(workflow_dir, "w")
    _seed_canvas(
        canvas_path,
        [_comfy_node("n1", workflow_id="w", sourceTemplateId="  tpl-a  ")],
    )
    body = client.get(NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1")).json()
    assert body["source_template_id"] == "tpl-a"
    assert list(body).index("source_template_id") == list(body).index(
        "current_workflow_id"
    ) + 1

    _seed_canvas(
        canvas_path,
        [_comfy_node("n1", workflow_id="w", sourceTemplateId="   ")],
    )
    other = client.get(NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1")).json()
    assert "source_template_id" not in other


def test_节点工作流_读三格闸逐格_不满足就回_400_那一句(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """三格闸：`type` 是 `"file"` ＋ `pluginId` 是 `"comfyui"` ＋ 非空 `currentWorkflowId`。

    逐格一个种子，每一格都必须是**同一句话**——三种"不像话的节点"收在同一个守卫里，
    分出来的话会让客户端去猜是哪一格坏了。
    """
    _put_workflow(workflow_dir, "w")
    cases: dict[str, list[dict[str, Any]]] = {
        "节点不在": [_comfy_node("other", workflow_id="w")],
        "type 不是 file": [
            {**_comfy_node("n1", workflow_id="w"), "type": "image"}
        ],
        "pluginId 不是 comfyui": [
            _comfy_node("n1", workflow_id="w", pluginId="other-plugin")
        ],
        "pluginId 是空白串": [_comfy_node("n1", workflow_id="w", pluginId="   ")],
        "没有 data": [{"id": "n1", "type": "file", "positions": {}}],
        "currentWorkflowId 缺键": [_comfy_node("n1")],
        "currentWorkflowId 空串": [_comfy_node("n1", workflow_id="")],
        "currentWorkflowId 全空白": [_comfy_node("n1", workflow_id="   ")],
        "currentWorkflowId 不是字符串": [
            _comfy_node("n1", **{"currentWorkflowId": 7})
        ],
    }
    for label, nodes in cases.items():
        _seed_canvas(canvas_path, nodes)
        response = client.get(NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1"))
        assert response.status_code == 400, (label, response.text)
        assert response.json() == {
            "code": "INVALID_NODE_WORKFLOW",
            "message": (
                "The selected canvas node is not bound to a local ComfyUI workflow"
            ),
        }, label


def test_节点工作流_currentWorkflowId_的_trim_走_js_口径(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """`data.currentWorkflowId.trim()`——**U+FEFF 算空白**（JS 认、`strip()` 不认）。

    留一个 `"\\ufeffw"`：`trim_text` 之后是 `w`（真 id，回 200）；写成 `strip()` 会拿着
    一个带 BOM 的 id 去查库 ⇒ 404。两个出口的差就是这一格。
    """
    _put_workflow(workflow_dir, "w")
    _seed_canvas(
        canvas_path, [_comfy_node("n1", workflow_id="﻿w")]
    )
    response = client.get(NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1"))
    assert response.status_code == 200, response.text
    assert response.json()["current_workflow_id"] == "w"


def test_节点工作流_绑的那条不在库里回_404(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """库层的存在性判据只有一处（与本仓 A1／A2／G-11 同一条）。"""
    _seed_canvas(canvas_path, [_comfy_node("n1", workflow_id="ghost")])
    response = client.get(NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1"))
    assert response.status_code == 404, response.text
    assert response.json() == {
        "code": "WORKFLOW_NOT_FOUND",
        "message": "工作流不存在",
    }


def test_节点工作流_title_走货单_改名的取显示覆盖(
    client: TestClient,
    workflow_dir: Path,
    canvas_path: Path,
    plugin_data_dir: Path,
) -> None:
    """`workflowName` 那一格 ＋ 显示覆盖（与 A1／G-11 的判据一致）。"""
    _put_workflow(workflow_dir, "w", manifest={"title": "货单名"})
    _seed_canvas(canvas_path, [_comfy_node("n1", workflow_id="w")])
    url = NODE_WORKFLOWS_LITERAL.replace("{source_node_id}", "n1")
    assert client.get(url).json()["title"] == "货单名"

    plugin_data_dir.mkdir(parents=True, exist_ok=True)
    # 覆盖那一条**两格都得是字符串**（`read_workflow_display_metadata` 的判据）。
    (plugin_data_dir / "workflow-metadata.json").write_text(
        json.dumps({"w": {"displayName": "改过的名", "shortDesc": ""}}),
        encoding="utf-8",
    )
    assert client.get(url).json()["title"] == "改过的名"


def test_节点工作流_路径常量就是那个字面量() -> None:
    """契约第一格 = 路径本身。★ 请求全打**字面量**。"""
    assert comfyui_workflows.NODE_WORKFLOWS_PATH == NODE_WORKFLOWS_LITERAL


# ══════════════════════════════════════════════════════════════════════
# 二、#8 `POST /api/comfyui/workflows/{workflow_id}/open`
# ══════════════════════════════════════════════════════════════════════


def _open(client: TestClient, workflow_id: str, body: Any = None) -> Any:
    url = OPEN_LITERAL.replace("{workflow_id}", workflow_id)
    return client.post(url, json={} if body is None else body)


def test_打开_正路_节点造出来_绑定也落盘(client: TestClient, workflow_dir: Path, canvas_path: Path) -> None:
    """`opened` 那一档：回 `{status, workflow_id, node_id}`。

    ★ 判据落在**盘上那份画布**上（不是回体）：节点 `type` 是 `file`、`data.pluginId`
    是 `comfyui`、绑定那两格在。
    """
    _put_workflow(workflow_dir, "w", manifest={"title": "标题"})
    response = _open(client, "w")
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body) == ["status", "workflow_id", "node_id"], body
    assert body["status"] == "opened"
    assert body["workflow_id"] == "w"

    node = _node_on_disk(canvas_path, body["node_id"])
    assert node["type"] == "file"
    assert node["data"]["pluginId"] == "comfyui"
    assert node["data"]["currentWorkflowId"] == "w"
    assert node["data"]["currentWorkflowName"] == "标题"
    # 两格**没有来源**的货单派生字段不许出现。
    for key in ("sourceTemplateId", "sourceTemplateName"):
        assert key not in node["data"], (key, node["data"])
    # ★ 盘上**没有** comfyui 货单时（`plugin_roots` 夹具的默认态）：货单派生那五格
    # 一格都不许出现（不拿 id 顶名字），尺寸走兜底 820×480。
    for key in ("name", "path", "pluginVersion", "pluginEntry", "pluginDisplayMode"):
        assert key not in node["data"], (key, node["data"])
    # 摆位写死 `workflow` 那个键，与画布当前 mode 无关。
    assert set(node["positions"]) == {"workflow"}
    assert node["size"] == {"width": 820, "height": 480}
    assert uuid.UUID(body["node_id"])  # 是个 uuid


def test_打开_货单声明格_尺寸与那五格照声明(
    client: TestClient,
    workflow_dir: Path,
    canvas_path: Path,
    plugin_roots: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """★ **有声明就用声明**，不许拿兜底值顶声明值。

    随包分发的货单（`resources/plugins/comfyui/manifest.json`）声明
    `width 711` / `height 400` / `displayMode "launcher"` ⇒ 节点就是 **711×400**
    ＋ 货单派生那五格。把读取摘掉（`_read_comfyui_manifest` 恒回 `None`）⇒ 回兜底
    820×480、五格一格不出 ⇒ 这条当场红。

    ★ 名字那一格走本地化选取（`_pick_localized` ＋ `STARDUST_USER_LANG`）：
    这里把用户语言设成 `zh-CN` ⇒ 取 `name["zh-CN"]`；**没设**时默认 `en-US`。
    """
    _put_workflow(workflow_dir, "w")
    monkeypatch.setenv("STARDUST_USER_LANG", "zh-CN")
    _put_plugin_manifest(
        plugin_roots,
        {
            "id": "comfyui",
            "name": {"zh-CN": "ComfyUI 工作流", "en-US": "ComfyUI"},
            "version": "0.2.6",
            "entry": "index.html",
            "displayMode": "launcher",
            "width": 711,
            "height": 400,
        },
    )

    body = _open(client, "w").json()
    assert body["status"] == "opened", body
    node = _node_on_disk(canvas_path, body["node_id"])

    assert node["size"] == {"width": 711, "height": 400}
    assert node["data"]["name"] == "ComfyUI 工作流"
    assert node["data"]["path"] == "index.html"
    assert node["data"]["pluginId"] == "comfyui"
    assert node["data"]["pluginVersion"] == "0.2.6"
    assert node["data"]["pluginEntry"] == "index.html"
    assert node["data"]["pluginDisplayMode"] == "launcher"
    # 键序：货单那五格在前，两个字面量在后，绑定那两格是后来补的。
    assert list(node["data"])[:8] == [
        "name",
        "path",
        "pluginId",
        "pluginVersion",
        "pluginEntry",
        "pluginDisplayMode",
        "viewMode",
        "model",
    ]


def test_打开_给了_position_就按它摆(client: TestClient, workflow_dir: Path, canvas_path: Path) -> None:
    """`_require_open_position` 收下来的那一份就是要落的那一份。"""
    _put_workflow(workflow_dir, "w")
    body = _open(client, "w", {"position": {"x": 12, "y": 34}}).json()
    node = _node_on_disk(canvas_path, body["node_id"])
    assert node["positions"]["workflow"] == {"x": 12, "y": 34}


def test_打开_工作流不在库里_回_200_带_status_那一档(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """这一档是 **200**（取工作流失败被收成一条 `status`）——
    ★ 它**不抛** 404，客户端读的是体里那个 `status`。"""
    response = _open(client, "ghost")
    assert response.status_code == 200, response.text
    assert response.json() == {
        "status": "workflow_not_found",
        "workflow_id": "ghost",
        "error": "工作流不存在",
    }


@pytest.mark.parametrize(
    ("label", "body", "message"),
    [
        ("target 不认", {"target": "elsewhere"}, "target must be current or new"),
        ("target 是 null", {"target": None}, "target must be current or new"),
        ("open_editor 不是布尔", {"open_editor": 1}, "open_editor must be a boolean"),
        ("open_editor 是 null", {"open_editor": None}, "open_editor must be a boolean"),
        (
            "position 是数组",
            {"position": [1, 2]},
            "position must be an object with numeric x / y",
        ),
        (
            "position 是 null",
            {"position": None},
            "position must be an object with numeric x / y",
        ),
        (
            "position.x 缺",
            {"position": {"y": 1}},
            "position.x and position.y must be finite numbers",
        ),
        (
            "position.y 不是数",
            {"position": {"x": 1, "y": "2"}},
            "position.x and position.y must be finite numbers",
        ),
        (
            "position 是布尔",
            {"position": {"x": True, "y": 1}},
            "position.x and position.y must be finite numbers",
        ),
        ("session_id 是空串", {"session_id": ""}, "缺少 session_id"),
        ("session_id 是 null", {"session_id": None}, "缺少 session_id"),
        ("session_id 全空白", {"session_id": " "}, "缺少 session_id"),
        ("session_id 不是串", {"session_id": 7}, "缺少 session_id"),
    ],
)
def test_打开_body_四格形状闸_逐句(
    client: TestClient, workflow_dir: Path, canvas_path: Path, label: str, body: Any, message: str
) -> None:
    """四格形状闸的 400 文案固定（逐句见参数表）。

    ★ 两种"给了但不合法"与"没给"分岔：`null` 在四格里**都不是**"缺键"。
    """
    _put_workflow(workflow_dir, "w")
    _seed_canvas(canvas_path, [])
    response = _open(client, "w", body)
    assert response.status_code == 400, (label, response.text)
    assert response.json() == {"code": "INVALID_WORKFLOW_OPEN", "message": message}, label
    assert _persisted(canvas_path)["nodes"] == [], label


def test_打开_session_id_缺键与给了正常值都放行(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """`session_id` 那一格的分岔：**键不在** ⇒ 走 workspace 支；给一个正常值 ⇒ 走会话支。

    两格在我方到得了的出口**一样**（没有 WS 可以分发）——但**都得过**，别把
    "有 session_id" 写成 400。
    """
    _put_workflow(workflow_dir, "w")
    assert _open(client, "w").json()["status"] == "opened"
    assert _open(client, "w", {"session_id": "s-1"}).json()["status"] == "opened"


def test_打开_路径常量就是那个字面量() -> None:
    assert comfyui_workflows.WORKFLOW_OPEN_PATH == OPEN_LITERAL


# ══════════════════════════════════════════════════════════════════════
# 三、#7 `POST /api/comfyui/workflows/{workflow_id}/clear-deleted-bindings`
# ══════════════════════════════════════════════════════════════════════


def _clear(client: TestClient, workflow_id: str) -> Any:
    url = CLEAR_DELETED_BINDINGS_LITERAL.replace("{workflow_id}", workflow_id)
    return client.post(url)


def test_清绑定_正路_七个键被抹掉_三个值落下去(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """那一补丁逐格：`undefined` 七格 = **删键**；另外三格落地。

    ★ 判据落在盘上那份 data 的**键集合**上（不是值）：给 `undefined` ⇒
    `JSON.stringify` 丢掉自有键；写成 `None` 会在盘上留一个 `null`——那**不是**同一格。
    """
    _put_workflow(workflow_dir, "w")
    _seed_canvas(
        canvas_path,
        [
            _comfy_node(
                "n1",
                workflow_id="w",
                name="被删掉的那本书",
                sourceTemplateId="tpl",
                sourceTemplateName="tpl-name",
                comfyuiInputBindings={"a": 1},
                comfyuiInputWorkflowId="w",
                comfyuiWorkflowDirty=True,
                comfyuiWorkflowError="boom",
                hasWorkflowContent=True,
                comfyuiTemplateCopyOrdinal=3,
                untouched="keep-me",
            )
        ],
    )
    response = _clear(client, "w")
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": "w", "cleared_node_ids": ["n1"]}

    data = _node_on_disk(canvas_path, "n1")["data"]
    for key in (
        "currentWorkflowId",
        "currentWorkflowName",
        "sourceTemplateId",
        "sourceTemplateName",
        "comfyuiInputBindings",
        "comfyuiInputWorkflowId",
        "comfyuiWorkflowError",
    ):
        assert key not in data, (key, data)
    assert data["comfyuiWorkflowDirty"] is False
    assert data["comfyuiWorkflowDeleted"] is True
    assert data["comfyuiDeletedWorkflowName"] == "被删掉的那本书"
    assert data["hasWorkflowContent"] is False
    assert isinstance(data["comfyuiWorkflowRevision"], int)
    # 没点名的键一个都不许动（浅合并）。
    assert data["untouched"] == "keep-me"
    assert data["pluginId"] == "comfyui"


def test_清绑定_没有名字的那一格落成_undefined_同格(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """`deletedWorkflowName` 取不到 ⇒ 与"没给"同格 ⇒ 那一格**不出现**。"""
    _put_workflow(workflow_dir, "w")
    _seed_canvas(canvas_path, [_comfy_node("n1", workflow_id="w")])
    assert _clear(client, "w").json()["cleared_node_ids"] == ["n1"]
    data = _node_on_disk(canvas_path, "n1")["data"]
    assert "comfyuiDeletedWorkflowName" not in data
    assert data["comfyuiWorkflowDeleted"] is True


def test_清绑定_三格筛节点_别的节点一个不动(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """筛节点的三格：`type` 是 `"file"` ＋ `pluginId` 是 `"comfyui"` ＋ **严格相等**的 id。

    ★ 第四格（`data.currentWorkflowId` 带空白）**不**被 trim 掉：判据是**严格不相等**
    ——绑定写从来不放带空白的值，所以这一格是"不相等语义"，不是漏做。
    """
    _put_workflow(workflow_dir, "w")
    _seed_canvas(
        canvas_path,
        [
            _comfy_node("n1", workflow_id="w"),
            _comfy_node("n2", workflow_id="other"),
            _comfy_node("n3"),  # 没有 currentWorkflowId
            {**_comfy_node("n4", workflow_id="w"), "type": "image"},
            _comfy_node("n5", workflow_id=" w "),
            {**_comfy_node("n6", workflow_id="w"), "data": {"pluginId": "other"}},
        ],
    )
    assert _clear(client, "w").json()["cleared_node_ids"] == ["n1"]
    # ★ 判据按**落款**收，不按 id 收：那个 `type: "image"` 的种子在冷加载期会被规范化
    # **换掉 id**（实测：媒体节点的 id 由画布自己重发，给什么 seed 都不作数）
    # ⇒ 只有"谁被落了款"这一件事是稳的。
    persisted = _persisted(canvas_path)
    assert len(persisted["nodes"]) == 6, "一个节点都不该少"
    marked = sorted(
        node["id"]
        for node in persisted["nodes"]
        if "comfyuiWorkflowDeleted" in node.get("data", {})
    )
    assert marked == ["n1"], marked


def test_清绑定_一条也没匹配上_回_200_空数组(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """空名字 ⇒ `cleared_node_ids: []`——不是 404。"""
    _seed_canvas(canvas_path, [_comfy_node("n1", workflow_id="other")])
    response = _clear(client, "ghost")
    assert response.status_code == 200, response.text
    assert response.json() == {"workflow_id": "ghost", "cleared_node_ids": []}


def test_清绑定_非法_id_回_400_那一句(
    client: TestClient, workflow_dir: Path, canvas_path: Path
) -> None:
    """`Only deleted user workflows can clear canvas bindings`（这句 400 文案固定）。

    我方 id 是裸名 ⇒ 等价判据是库层那把 id 闸（`engines/workflow_library.py` 的
    `_require_workflow_id`：空 / 路径分隔符 / 保留名）。★ 只挑**走得进路由**的那一格
    （反斜杠）试：空串与斜杠会被路径段本身挡在路由之前（那是 404，不是本条要钉的东西）。
    """
    url = CLEAR_DELETED_BINDINGS_LITERAL.replace("{workflow_id}", "a\\b")
    response = client.post(url)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_CLEAR_DELETED_BINDINGS",
        "message": "Only deleted user workflows can clear canvas bindings",
    }


def test_清绑定_路径常量就是那个字面量() -> None:
    assert (
        comfyui_workflows.WORKFLOW_CLEAR_DELETED_BINDINGS_PATH
        == CLEAR_DELETED_BINDINGS_LITERAL
    )

"""M6-d 路由测试（TestClient + 迷你 FastAPI，不依赖 node）。

**接线不在这**（生产装配在 `app.py`）——测试自己组装 app：
`FastAPI() + include_router(asset_center_router)`，与生产接线同一条 include 路径。

#14 drop-to-canvas 需要 `app.state.canvas_service`（真 Canvas——测试
用临时工作区，桥走真 vault/真落盘/真组队）。

每条断言在 docstring 里写「改坏了它会怎么红」。
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.service import Canvas
from server.app import create_app
from server.routers.asset_center import router as asset_center_router


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: Any) -> Any:
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app)


def _root(tmp_path: Path) -> Path:
    return tmp_path / "root"


def _write_blob(root: Path, relative: str, content: str = "BLOB-BYTES") -> None:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _create_entity_with_attachment(client: Any, tmp_path: Path) -> dict[str, Any]:
    """建一个带 1 附件的实体（blob 先写盘，POST entities 校验附件在盘）。"""
    _write_blob(_root(tmp_path), "attachments/x.png")
    response = client.post(
        "/api/asset-center/entities",
        json={
            "type": "custom",
            "name": "made",
            "attachments": [
                {
                    "blobPath": "attachments/x.png",
                    "kind": "image",
                    "originalFilename": "pic.png",
                    "byteSize": 10,
                }
            ],
        },
    )
    assert response.status_code == 201
    return response.json()["entity"]


def test_materialize_happy_path(client: Any, tmp_path: Path) -> None:
    """改坏：POST 的 status_code 从 201 改 200 → 断言红（上游服务 @Post() 默认
    201）；盘上 junction 判据删掉 → 断言红（物化真落盘）。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    response = client.post(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        json={"workspacePath": str(workspace)},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["workspacePath"] == str(
        workspace / ".stardust" / "materialized-entities" / entity["id"]
    )
    assert body["agentPayload"]["id"] == entity["id"]
    assert body["agentPayload"]["attachments"][0]["filename"] == "pic.png"
    assert os.path.isjunction(body["workspacePath"])
    assert os.path.isfile(_root(tmp_path) / "entities" / entity["id"] / "pic.png")


def test_materialize_errors(client: Any, tmp_path: Path) -> None:
    """改坏：workspacePath 必填/绝对两格删掉 → 相对路径物化进 cwd，红。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    missing = client.post(
        f"/api/asset-center/entities/{entity['id']}/materialize", json={}
    )
    assert missing.status_code == 400
    assert missing.json() == {
        "code": "invalid_request",
        "message": "workspacePath should not be empty; workspacePath must be a string",
        "httpStatus": 400,
    }
    relative = client.post(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        json={"workspacePath": "relative/path"},
    )
    assert relative.status_code == 400
    assert relative.json()["message"] == "workspacePath must be an absolute path"
    ghost = client.post(
        "/api/asset-center/entities/ghost/materialize",
        json={"workspacePath": str(tmp_path / "ws2")},
    )
    assert ghost.status_code == 404
    assert ghost.json() == {
        "code": "entity_not_found",
        "message": "Cannot materialize: 实体 ghost 不存在",
        "httpStatus": 404,
    }


def test_materialize_dto_whitelist(client: Any, tmp_path: Path) -> None:
    """改坏：白名单闸删掉 → 未知键静默通过，红。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    response = client.post(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        json={"workspacePath": str(tmp_path / "ws"), "extra": 1},
    )
    assert response.status_code == 400
    assert response.json()["message"] == "property extra should not exist"


def test_unmaterialize_happy_and_idempotent(client: Any, tmp_path: Path) -> None:
    """改坏：幂等语义删掉（不存在的 ref 也报错）→ 未知实体反物化 404，红
    （`Materializer.unmaterialize` 对不存在的链接按 ENOENT 容忍，静默成功）。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    workspace = tmp_path / "ws"
    workspace.mkdir()
    created = client.post(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        json={"workspacePath": str(workspace)},
    )
    assert created.status_code == 201
    link_path = workspace / ".stardust" / "materialized-entities" / entity["id"]
    assert os.path.isjunction(str(link_path))
    response = client.delete(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        params={"workspace": str(workspace)},
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    assert not os.path.lexists(link_path)
    # 幂等：再删一次、或删一个从未物化的实体都 ok
    again = client.delete(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        params={"workspace": str(workspace)},
    )
    assert again.json() == {"ok": True}
    unknown = client.delete(
        "/api/asset-center/entities/ghost/materialize",
        params={"workspace": str(workspace)},
    )
    assert unknown.status_code == 200


def test_unmaterialize_workspace_validation(client: Any, tmp_path: Path) -> None:
    """改坏：绝对路径闸删掉 → 相对 workspace 静默命中错误的 ref 行，红
    （缺 workspace 与相对 workspace 各回一格 400）。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    missing = client.delete(f"/api/asset-center/entities/{entity['id']}/materialize")
    assert missing.status_code == 400
    assert missing.json()["message"] == "workspace query param is required"
    relative = client.delete(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        params={"workspace": "relative"},
    )
    assert relative.status_code == 400
    assert relative.json()["message"] == "workspace must be an absolute path"


def test_delete_entity_global(client: Any, tmp_path: Path) -> None:
    """改坏：trash 计数或软删删掉 → 计数/删除状态断言红（部分失败容忍 +
    软删语义）。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    response = client.delete(f"/api/asset-center/entities/{entity['id']}")
    assert response.status_code == 200
    assert response.json() == {
        "trashedBlobs": 1,
        "trashFailed": 0,
        "cleanedWorkspaces": 0,
    }
    assert not os.path.exists(_root(tmp_path) / "entities" / entity["id"])
    # 已软删再删：零计数幂等
    again = client.delete(f"/api/asset-center/entities/{entity['id']}")
    assert again.json() == {
        "trashedBlobs": 0,
        "trashFailed": 0,
        "cleanedWorkspaces": 0,
    }
    # 不存在的实体：业务 404（两种 404 体形状可区分）
    ghost = client.delete("/api/asset-center/entities/ghost")
    assert ghost.status_code == 404
    assert ghost.json() == {
        "code": "entity_not_found",
        "message": "实体 ghost 不存在",
        "httpStatus": 404,
    }
    framework = client.get("/api/asset-center/no-such-route")
    assert framework.status_code == 404
    assert framework.json() == {"detail": "Not Found"}


def test_drop_to_canvas_empty_entity(client: Any, tmp_path: Path) -> None:
    """改坏：零附件的早退删掉 → 空实体读画布/爆错，红（零附件的合法返回是
    {nodeIds: [], groupId: null}，不是错误）。"""
    client.app.state.canvas_service = Canvas(tmp_path / "ws" / "canvas.json")  # type: ignore[attr-defined]
    response = client.post(
        "/api/asset-center/entities",
        json={"type": "custom", "name": "empty"},
    )
    entity_id = response.json()["entity"]["id"]
    drop = client.post(
        f"/api/asset-center/entities/{entity_id}/drop-to-canvas", json={}
    )
    assert drop.status_code == 201
    assert drop.json() == {"ok": True, "groupId": None, "nodeIds": []}


def test_drop_to_canvas_with_attachment(tmp_path: Path, monkeypatch: Any) -> None:
    """改坏：桥的 add_node_by_asset 落盘删掉 → 画布文件没有新节点，红
    （直接拷贝模型——真实 vault 行 + 真实画布节点 + 真实落盘）。

    ## ★ 这条起的是**真 `create_app()`**，迷你 app 夹具不参与

    全仓唯一一条"M6 真去写 M2/M3"的跨族用例：app 由生产装配起，
    `app.state.canvas_service` 由 `src/server/app.py` 的
    `service = Canvas(Path(canvas_path))` 给出——"路由挂着 +
    协作件真拿到手"两件事由同一条用例一起证。

    ## 判据一：响应信封

    `drop.status_code == 201` / `body["ok"] is True` /
    `body["groupId"] is None` / `len(body["nodeIds"]) == 1`。

    ## 判据二：vault 与画布真落盘

    `vault.get_by_path("pic.png")` 取得到 vault 行 / 盘上 `pic.png` 存在 /
    画布节点数与落位正确 / 画布节点的 `assetId` 等于 vault 行的 `id`——
    直接拷贝模型：真实 vault 行 + 真实画布节点 + 真实落盘。

    ## 判据三：接线由生产装配给出

    `_canvas_drop_service` 读的正是 `request.app.state.canvas_service`，
    服务由装配给出，不由测试自己往 `app.state` 上塞——`app.py` 的注册行
    删掉、或 `Canvas` 的构造参数变了，这条会红。
    这条用例同时钉住：装配给出服务、路由挂上、桥拿得到协作件。
    """
    # 迷你 app 那个夹具不参与：这条用例的 app 由 create_app 起，被钉的 env 得
    # 自己打（夹具里那一行 `monkeypatch.setenv` 就是干这个的）。
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(_root(tmp_path)))
    (tmp_path / "ws").mkdir()
    client = TestClient(create_app((tmp_path / "ws") / "canvas.json"))
    canvas_service = client.app.state.canvas_service  # type: ignore[attr-defined]
    entity = _create_entity_with_attachment(client, tmp_path)
    drop = client.post(
        f"/api/asset-center/entities/{entity['id']}/drop-to-canvas", json={}
    )
    assert drop.status_code == 201
    body = drop.json()
    assert body["ok"] is True
    assert body["groupId"] is None
    assert len(body["nodeIds"]) == 1
    # 盘上真核：vault 资产行在、画布节点在、blob 字节进了 vault
    vault_row = canvas_service.vault.get_by_path("pic.png")
    assert vault_row is not None
    assert (tmp_path / "ws" / "pic.png").exists()
    canvas = asyncio.run(canvas_service.get_canvas())
    assert len(canvas["nodes"]) == 1
    assert canvas["nodes"][0]["assetId"] == vault_row["id"]


def test_drop_to_canvas_dto_and_404(client: Any, tmp_path: Path) -> None:
    """改坏：DTO 的 isNumber 闸删掉 → 字符串坐标进落位算 NaN，红；
    404 翻译删掉 → 未知实体走 None 崩溃，红。"""
    client.app.state.canvas_service = Canvas(tmp_path / "ws" / "canvas.json")  # type: ignore[attr-defined]
    entity = _create_entity_with_attachment(client, tmp_path)
    bad_position = client.post(
        f"/api/asset-center/entities/{entity['id']}/drop-to-canvas",
        json={"position": {"x": "a", "y": 1}},
    )
    assert bad_position.status_code == 400
    assert bad_position.json()["message"] == (
        "position.x must be a number conforming to the specified constraints"
    )
    bad_ids = client.post(
        f"/api/asset-center/entities/{entity['id']}/drop-to-canvas",
        json={"attachmentIds": []},
    )
    assert bad_ids.status_code == 400
    assert bad_ids.json()["message"] == "attachmentIds should not be empty"
    ghost = client.post(
        "/api/asset-center/entities/ghost/drop-to-canvas", json={}
    )
    assert ghost.status_code == 404
    assert ghost.json()["code"] == "entity_not_found"


def test_drop_to_canvas_missing_canvas_service_500(client: Any, tmp_path: Path) -> None:
    """改坏：缺画布服务的 500 分支删掉 → None 桥被调用（AttributeError 的
    裸 500 而非带 warn 的信封 500），红（deploy-time 错线要大声失败）。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    response = client.post(
        f"/api/asset-center/entities/{entity['id']}/drop-to-canvas", json={}
    )
    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "内部错误",
        "httpStatus": 500,
    }


def test_materialize_route_uses_js_join_for_forward_slash_workspace(
    client: Any, tmp_path: Path
) -> None:
    """改坏：js_path_join 换回 os.path.join → 正斜杠 workspace 出网带 `/`，
    红（js_path_join 按 JS path.join 语义在段内归一）。"""
    entity = _create_entity_with_attachment(client, tmp_path)
    workspace = str(tmp_path / "ws").replace("\\", "/")
    response = client.post(
        f"/api/asset-center/entities/{entity['id']}/materialize",
        json={"workspacePath": workspace},
    )
    assert response.status_code == 201
    assert response.json()["workspacePath"] == str(
        tmp_path / "ws" / ".stardust" / "materialized-entities" / entity["id"]
    )

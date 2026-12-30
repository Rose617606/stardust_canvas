"""资产面两条路由的线上契约（`GET /api/assets/{folder}`、`PATCH /api/assets/:id/metadata`）。

逐格判据在 `tests/canvas/test_asset_surface.py`；
这一层只钉**线上看得见的东西**：

| 钉什么 | 为什么 |
|---|---|
| GET 回**裸数组**（无 `{assets}` 信封）、顺序按 path、不带 `metadata` 键 | 服务层按 path 排序、剥 metadata，路由不加信封直接回 |
| 逗号 → 斜杠（`folder.replace(",", "/")`） | 归一在路由层做，服务层不再动 |
| PATCH 200 回 `{ok, metadata}`（写后合并的那一份）；null 删键 | 服务层顶层浅合并，响应即合并结果 |
| 404 资产 → `ASSET_NOT_FOUND`、消息固定 `Asset not found: <id>` | 服务层找不到行时抛专用异常，路由转 404 |
| DTO 400：未知键 / patch 非对象 → `patch must be an object`；非空数组 body → `property 0 should not exist` | DTO 白名单只认 `patch`，值须为对象 |
| null / 字符串 / 数字 body → 400 `INVALID_JSON`（strict 解析先拒） | 请求体解析层拒收裸标量 |
| body 上限 100KB → 413 | 本路由不放宽 body 上限，落全局 JSON parser 默认兜底 |
| 改完 metadata 的读口：库里的那一行为新、`path` 不变、行数不变 | 写路径只改目标行，其余行不动 |
"""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

GET_ASSETS_BY_FOLDER_URL = "/api/assets/{folder}"
UPDATE_ASSET_METADATA_URL = "/api/assets/{asset_id}/metadata"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
INTERNAL_ERROR = "INTERNAL_ERROR"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
ASSET_NOT_FOUND = "ASSET_NOT_FOUND"

# 全局 JSON parser 默认 body 上限 100KB = 102400 字节。
MAX_BODY_BYTES = 100 * 1024


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed_asset(
    client: TestClient,
    name: str,
    content: bytes,
    *,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """经真实入册路径放一行资产（enroll 是唯一写者路径）。"""
    workspace = _workspace(client)
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    outcome = client.app.state.canvas_service.vault.enroll_asset(  # type: ignore[attr-defined]
        str(abs_path), metadata=metadata
    )
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


# ── GET /api/assets/{folder} ──────────────────────────────────────


def test_列文件夹_200_裸数组_顺序按path_无metadata键(client: TestClient) -> None:
    _seed_asset(client, "media/b.mp4", b"b", metadata={"w": 2})
    _seed_asset(client, "media/a.png", b"a", metadata={"w": 1})
    _seed_asset(client, "other/c.md", b"c")

    response = client.get(GET_ASSETS_BY_FOLDER_URL.format(folder="media"))

    assert response.status_code == 200
    assets = response.json()
    # 裸数组（不是 {assets: [...]}）；顺序按 path（a.png 在 b.mp4 前）
    assert [asset["path"] for asset in assets] == ["media/a.png", "media/b.mp4"]
    assert all("metadata" not in asset for asset in assets)


def test_列文件夹_逗号换斜杠(client: TestClient) -> None:
    """逗号当斜杠用（`folder.replace(",", "/")`）——URL 里逗号不转义也可达。"""
    _seed_asset(client, "media/sub/a.png", b"a")
    _seed_asset(client, "media/other/b.png", b"b")

    response = client.get(GET_ASSETS_BY_FOLDER_URL.format(folder="media,sub"))

    assert response.status_code == 200
    assert [asset["path"] for asset in response.json()] == ["media/sub/a.png"]


def test_列文件夹_子文件夹段(client: TestClient) -> None:
    """folder 段按 `:path` 通配多段：`/api/assets/media/sub` → folder="media/sub"。"""
    _seed_asset(client, "media/sub/a.png", b"a")
    _seed_asset(client, "media/sub/deep/b.png", b"b")
    _seed_asset(client, "media/other/c.png", b"c")

    response = client.get(GET_ASSETS_BY_FOLDER_URL.format(folder="media/sub"))

    assert response.status_code == 200
    assert [asset["path"] for asset in response.json()] == [
        "media/sub/a.png",
        "media/sub/deep/b.png",
    ]


def test_列文件夹_没有匹配_200空数组(client: TestClient) -> None:
    _seed_asset(client, "other/a.png", b"a")

    response = client.get(GET_ASSETS_BY_FOLDER_URL.format(folder="media"))

    assert response.status_code == 200
    assert response.json() == []


def test_列文件夹_尾斜杠空folder_空数组(client: TestClient) -> None:
    """`GET /api/assets/` 匹配到 folder="" → 前缀 "/" → 恒空数组。

    `:path` 通配段能匹配空串；空 folder 的前缀是 "/"，
    没有资产路径以它开头，所以回空数组。
    `/api/assets/` 落到这条通配路由（folder=""），
    不到精确的 `GET /api/assets`（那条回 `{assets}` 信封）。
    """
    _seed_asset(client, "other/a.png", b"a")

    response = client.get("/api/assets/")

    assert response.status_code == 200
    assert response.json() == []


# ── PATCH /api/assets/:id/metadata ────────────────────────────────


def test_改metadata_200_出网体逐键_盘上行同步(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi", metadata={"tagIds": ["t1"]})

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
        json={"patch": {"keep": "new", "added": 1}},
    )

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "metadata": {"tagIds": ["t1"], "keep": "new", "added": 1},
    }
    vault_row = client.app.state.canvas_service.vault.get(record["id"])  # type: ignore[attr-defined]
    assert vault_row["metadata"] == {"tagIds": ["t1"], "keep": "new", "added": 1}


def test_改metadata_null删键_200(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi", metadata={"tagIds": ["t1"], "keep": "x"})

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
        json={"patch": {"tagIds": None}},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "metadata": {"keep": "x"}}
    vault_row = client.app.state.canvas_service.vault.get(record["id"])  # type: ignore[attr-defined]
    assert "tagIds" not in vault_row["metadata"]


def test_改metadata_空patch_200_原样回(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi", metadata={"tagIds": ["t1"]})

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]), json={"patch": {}}
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "metadata": {"tagIds": ["t1"]}}


def test_改metadata_资产不存在_404(client: TestClient) -> None:
    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id="asset-zzz"), json={"patch": {"w": 1}}
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": ASSET_NOT_FOUND,
        "message": "Asset not found: asset-zzz",
    }


def test_改metadata_DTO_patch缺失_400(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]), json={}
    )

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "patch must be an object"}


def test_改metadata_DTO_patch非对象_400(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi")

    for patch in ("abc", 1, None, [1, 2]):
        response = client.patch(
            UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
            json={"patch": patch},
        )

        assert response.status_code == 400, patch
        assert response.json() == {
            "code": INVALID_REQUEST,
            "message": "patch must be an object",
        }, patch


def test_改metadata_DTO_未知键_400(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
        json={"extra": 1, "patch": {}},
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property extra should not exist",
    }


def test_改metadata_非对象body_400_INVALID_JSON(client: TestClient) -> None:
    """JSON 解析严格模式：首非空白字符不是 `{`/`[` 先拒，回 `INVALID_JSON`。"""
    record = _seed_asset(client, "a.md", b"hi")

    for raw in (b"null", b'"abc"', b"123", b"true"):
        response = client.patch(
            UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]), content=raw
        )

        assert response.status_code == 400, raw
        assert response.json() == {"code": INVALID_JSON}, raw


def test_改metadata_数组body_400_property_0(client: TestClient) -> None:
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]), content=b'[1, 2]'
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property 0 should not exist",
    }


def test_改metadata_proto三键剥掉_200(client: TestClient) -> None:
    """`_strip_proto_keys` 在 whitelist 前静默剥三键——合法。"""
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
        content=b'{"constructor": 1, "__proto__": 1, "patch": {"w": 1}}',
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "metadata": {"w": 1}}


def test_改metadata_嵌套proto剥掉_200(client: TestClient) -> None:
    """`_strip_proto_keys` 递归——patch 内部的 proto 键到不了服务层。"""
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
        json={"patch": {"nested": {"__proto__": 1, "ok": 1}}},
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "metadata": {"nested": {"ok": 1}}}


def test_改metadata_body超100KB_413(client: TestClient) -> None:
    """本路由不放宽 body 上限——落全局 JSON parser 默认 100KB。"""
    record = _seed_asset(client, "a.md", b"hi")

    body = json.dumps({"patch": {"payload": "x" * (110 * 1024)}})
    assert len(body.encode("utf-8")) > MAX_BODY_BYTES

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]), content=body.encode("utf-8")
    )

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


def test_改metadata_空body_400_patch必须对象(client: TestClient) -> None:
    """空 body 按 `{}` 处理 → patch 缺失 → 400。"""
    record = _seed_asset(client, "a.md", b"hi")

    response = client.patch(UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]))

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "patch must be an object"}


# ── 落库那一行（写后读口：metadata 是新的、别的行没动）────


def test_改完metadata_库里那一行就是新的(client: TestClient) -> None:
    """写后读口：**库里的那一行** metadata 是新的、`path` 不变、
    别的行没被碰。

    `vault_store/repo.py` 的 JSON 文本列契约（`ensure_ascii=False`
    的 `json.dumps`）管的是编码与键序，不归这条路由；
    这条路由只约定：改完 metadata 之后，
    库里那一行就是新的、别的行没动。
    """
    record = _seed_asset(client, "a.md", b"hi", metadata={"tagIds": ["t1"]})

    response = client.patch(
        UPDATE_ASSET_METADATA_URL.format(asset_id=record["id"]),
        json={"patch": {"w": 1}},
    )
    assert response.status_code == 200

    vault = client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    stored = vault.get(record["id"])
    assert stored["metadata"] == {"tagIds": ["t1"], "w": 1}
    assert stored["path"] == "a.md"
    assert len(vault.list()) == 1

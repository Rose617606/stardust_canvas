"""资产面两条路由（`GET /api/assets`、`POST /api/files/text-asset`）。

字段级判据不在这里；本文件只钉**线上看得见的行为**：

| 钉什么 | 为什么 |
|---|---|
| `GET` 回 **200**、`POST` 回 **201** | 创建语义按 201 出网，POST 不带自定义状态码 |
| 信封 `{assets: [...]}`；`?path=` 命中单元素、未命中**空数组**（不是 404） | 查询结果一律装在信封里，未命中不升级为错误 |
| 默认**没有** `metadata` 键、`?include=metadata` 才有 | 投影默认裁掉元数据，按 include 白名单放行 |
| 数组序 = path 升序 | 出网前按 path 排序 |
| DTO 400 两类消息（未知键 / content 非字符串）+ 单条字符串 + `INVALID_REQUEST` | 入参先校验键名白名单、再按字段校验，错误体统一为 code + message |
| body 上限 **100KB** → 413（不是 app 全局的 16MB） | 这条路由的上限由请求体解析器的默认值决定 |
| 撞名 100 次 → 400 固定文案；入册被拒 → 500 固定文案 | 两条失败路径各有固定文案，调用方可按文案断言 |
| 重复查询参数 → 500 | 重复值成数组到达，投影按字符串处理即抛错 |
"""

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

ASSETS_URL = "/api/assets"
TEXT_ASSET_URL = "/api/files/text-asset"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
INTERNAL_ERROR = "INTERNAL_ERROR"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
TEXT_ASSET_ENROLL_FAILED = "TEXT_ASSET_ENROLL_FAILED"

CONTENT_MUST_BE_STRING = "content must be a string"

# 请求体上限 100KB（100 × 1024 = 102400 字节）；超过即 413。
MAX_BODY_BYTES = 100 * 1024


@pytest.fixture
def assets_client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed_asset(client: TestClient, name: str, content: bytes) -> dict[str, Any]:
    """经真实入册路径放一行资产（enroll 是唯一写者路径）。"""
    workspace = _workspace(client)
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    outcome = client.app.state.canvas_service.vault.enroll_asset(str(abs_path))  # type: ignore[attr-defined]
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


def _post_text_asset(client: TestClient, payload: Any) -> Any:
    return client.post(TEXT_ASSET_URL, json=payload)


# ── GET /api/assets ──────────────────────────────────────────────


def test_空库回_assets_空数组(assets_client: TestClient) -> None:
    response = assets_client.get(ASSETS_URL)

    assert response.status_code == 200
    assert response.json() == {"assets": []}


def test_默认不带_metadata_键_平铺字段在(assets_client: TestClient) -> None:
    _seed_asset(assets_client, "notes/hello.md", "hi".encode("utf-8"))

    body = assets_client.get(ASSETS_URL).json()

    assert len(body["assets"]) == 1
    asset = body["assets"][0]
    assert "metadata" not in asset
    assert asset["id"]
    assert asset["path"] == "notes/hello.md"
    assert asset["name"] == "hello.md"
    assert asset["type"] == "text"
    assert asset["status"] == "active"
    assert asset["prompt"] == ""
    assert asset["time"].endswith("Z")


def test_include_metadata_带_metadata_键(assets_client: TestClient) -> None:
    _seed_asset(assets_client, "a.md", "hi".encode("utf-8"))

    body = assets_client.get(f"{ASSETS_URL}?include=metadata").json()

    assert body["assets"][0]["metadata"] == {}


def test_include_大小写不敏感_多值逗号分隔(assets_client: TestClient) -> None:
    """include 值大小写不敏感，逗号分隔多个值。"""
    _seed_asset(assets_client, "a.md", "hi".encode("utf-8"))

    assert "metadata" in assets_client.get(f"{ASSETS_URL}?include=METADATA").json()["assets"][0]
    assert "metadata" in assets_client.get(f"{ASSETS_URL}?include=foo,metadata").json()["assets"][0]
    assert "metadata" not in assets_client.get(f"{ASSETS_URL}?include=foo").json()["assets"][0]


def test_按_path_查_命中回单元素数组(assets_client: TestClient) -> None:
    record = _seed_asset(assets_client, "a.md", "hi".encode("utf-8"))

    body = assets_client.get(f"{ASSETS_URL}?path=a.md").json()

    assert [asset["id"] for asset in body["assets"]] == [record["id"]]
    assert "metadata" not in body["assets"][0]


def test_按_path_查_未命中回空数组(assets_client: TestClient) -> None:
    _seed_asset(assets_client, "a.md", "hi".encode("utf-8"))

    response = assets_client.get(f"{ASSETS_URL}?path=nope.md")

    assert response.status_code == 200
    assert response.json() == {"assets": []}


def test_按_path_全空白_回全表(assets_client: TestClient) -> None:
    """path 去空白后为空 → 走全表。"""
    _seed_asset(assets_client, "a.md", "hi".encode("utf-8"))

    body = assets_client.get(f"{ASSETS_URL}?path=%20%20").json()

    assert len(body["assets"]) == 1


def test_数组序_按_path_升序(assets_client: TestClient) -> None:
    # 入册顺序故意打乱（z 先、a 后）——出网必须 path 升序。
    _seed_asset(assets_client, "z.md", b"z")
    _seed_asset(assets_client, "b.md", b"b")
    _seed_asset(assets_client, "a.md", b"a")

    body = assets_client.get(ASSETS_URL).json()

    assert [asset["path"] for asset in body["assets"]] == ["a.md", "b.md", "z.md"]


def test_重复_include_参数_500(assets_client: TestClient) -> None:
    """重复 include 参数以数组到达 → 按字符串拆分时抛 TypeError → 500。"""
    response = assets_client.get(f"{ASSETS_URL}?include=metadata&include=foo")

    assert response.status_code == 500
    assert response.json()["code"] == INTERNAL_ERROR


def test_重复_path_参数_500(assets_client: TestClient) -> None:
    response = assets_client.get(f"{ASSETS_URL}?path=a.md&path=b.md")

    assert response.status_code == 500
    assert response.json()["code"] == INTERNAL_ERROR


def test_坏_time_行_整条_500(assets_client: TestClient) -> None:
    """库内 `created_at` 列被改成非整数 → 读口投影抛错 → 500。

    `time` 由 `created_at` 这个 **INTEGER 列**渲成 ISO 串；写口会把写入值转成毫秒，
    所以"坏值"只能**绕过写口直改列**（R15 那一格：读口不兜底，非整数 ⇒ 抛）。

    改坏会怎么红：投影若直取不校验，本用例的 500 断言红（坏值会以 200 出网）。
    """
    workspace = _workspace(assets_client)
    target = workspace / "a.md"
    target.write_text("hi", encoding="utf-8")
    vault = assets_client.app.state.canvas_service.vault  # type: ignore[attr-defined]
    enrolled = vault.enroll_asset(str(target))
    assert enrolled.kind == "enrolled"

    connection = sqlite3.connect(vault.index_path)
    try:
        connection.execute(
            "UPDATE assets SET created_at = ? WHERE id = ?", ("garbage", enrolled.record["id"])
        )
        connection.commit()
    finally:
        connection.close()

    response = assets_client.get(ASSETS_URL)

    assert response.status_code == 500
    assert response.json()["code"] == INTERNAL_ERROR


# ── POST /api/files/text-asset ───────────────────────────────────


def test_建件_201_回执三键_落盘_入册(assets_client: TestClient) -> None:
    response = _post_text_asset(assets_client, {"content": "标题行\n正文第一段"})

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"ok", "assetId", "path"}
    assert body["ok"] is True
    assert body["path"] == "标题行.md"
    assert re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", body["assetId"])
    # 落盘字节：UTF-8 无 BOM、换行符不做平台翻译。
    raw = (_workspace(assets_client) / "标题行.md").read_bytes()
    assert raw == "标题行\n正文第一段".encode("utf-8")
    # 入册：行在 vault、assetId 对得上。
    row = assets_client.app.state.canvas_service.vault.get_by_path("标题行.md")  # type: ignore[attr-defined]
    assert row is not None
    assert row["id"] == body["assetId"]


def test_建件_空内容_时间戳兜底名(assets_client: TestClient) -> None:
    response = _post_text_asset(assets_client, {"content": ""})

    assert response.status_code == 201
    assert re.fullmatch(r"text-\d{8}-\d{6}\.md", response.json()["path"])


def test_建件_撞名加_2(assets_client: TestClient) -> None:
    _seed_asset(assets_client, "标题.md", b"old")

    response = _post_text_asset(assets_client, {"content": "标题\n新内容"})

    assert response.status_code == 201
    assert response.json()["path"] == "标题-2.md"
    assert (_workspace(assets_client) / "标题.md").read_text(encoding="utf-8") == "old"
    assert (_workspace(assets_client) / "标题-2.md").read_text(encoding="utf-8") == "标题\n新内容"


def test_DTO_缺_content_400(assets_client: TestClient) -> None:
    response = _post_text_asset(assets_client, {})

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": CONTENT_MUST_BE_STRING}


def test_DTO_content_非字符串_400(assets_client: TestClient) -> None:
    for bad in (123, None, ["x"], {"a": 1}):
        response = _post_text_asset(assets_client, {"content": bad})
        assert response.status_code == 400
        assert response.json() == {"code": INVALID_REQUEST, "message": CONTENT_MUST_BE_STRING}


def test_DTO_未知键_400_原话(assets_client: TestClient) -> None:
    response = _post_text_asset(assets_client, {"content": "x", "foo": 1})

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": "property foo should not exist"}


def test_DTO_未知键在前_先于_content_校验(assets_client: TestClient) -> None:
    """先校验键名白名单、再按字段校验——两个都违规时第一条是未知键那句。"""
    response = _post_text_asset(assets_client, {"foo": 1})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property foo should not exist",
    }


def test_body_不是_JSON_400_INVALID_JSON(assets_client: TestClient) -> None:
    response = assets_client.post(
        TEXT_ASSET_URL,
        content=b"not json",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON}


def test_body_空_按_400_content_必填(assets_client: TestClient) -> None:
    """零长度 body 按 `{}` 解析 → DTO 因缺 content 拒收。"""
    response = assets_client.post(
        TEXT_ASSET_URL,
        content=b"",
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": CONTENT_MUST_BE_STRING}


def test_body_超_100KB_413(assets_client: TestClient) -> None:
    """这条路由的上限是请求体解析器的默认 100KB——不是 app 全局的 16MB。"""
    response = _post_text_asset(assets_client, {"content": "x" * (MAX_BODY_BYTES + 1)})

    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


def test_body_恰_100KB_放行(assets_client: TestClient) -> None:
    # 字节数恰为上限 102400 → 放行（判据是严格大于上限）。
    base = len(json.dumps({"content": ""}).encode("utf-8"))
    content_length = MAX_BODY_BYTES - base
    response = _post_text_asset(assets_client, {"content": "x" * content_length})

    assert response.status_code == 201


def test_入册失败_500_那句话_文件仍在(assets_client: TestClient) -> None:
    """库已关闭时入册被拒 → 500，文件仍已落盘。

    "库不可用"的成因是**库已经关了**（关机路径 P6：关库前先确保没有在途写；
    这条用例守的是"关掉之后来的那一次入册必须是拒绝，不是崩溃"）。
    判据：500 + 固定文案 + 文件已经落盘。
    """
    workspace = _workspace(assets_client)
    assets_client.app.state.canvas_service.vault._store.close()  # type: ignore[attr-defined]  # noqa: SLF001

    response = _post_text_asset(assets_client, {"content": "broken\ncontent"})

    assert response.status_code == 500
    assert response.json() == {
        "code": TEXT_ASSET_ENROLL_FAILED,
        "message": (
            "文本资产入册失败（vault-init-failed）；文件已写入 broken.md，"
            "但对齐完成前不可用"
        ),
    }
    # 文件已落盘、只是没有对应行。
    assert (workspace / "broken.md").read_text(encoding="utf-8") == "broken\ncontent"

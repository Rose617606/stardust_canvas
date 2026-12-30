"""资产中心「body 是 JSON 原语或 null」这一格：逐路由校验 400 + message。

## 这一格的行为

body 的首个非空白字符不是 `{` / `[`（或 body 全是空白）即为违规。违规的体一律回
三键信封 `{code, message, httpStatus}`、HTTP 400。message 由 body 解析步产生，
只吃正文一个输入，发生在路由与 DTO 校验之前——所以同一正文在所有路由上得到同一句。

`null` / `5` / `true` / `"abc"` 与全空白都算违规；零长度 body 特判为 `{}`，不进这一格。
判定按「前导空白参与列号」：`  null` 报 column 3，`\t5` 报 column 2；`\x0b` 不在跳过的
空白名单里，从字符 0 起算。

## 两条实现约定

1. 文案取 CPython json 的措辞：把正文从首个非空白字符起整段换成 `#` 再 `json.loads`，
   得到的列号与提示即 message（`_strict_violation_message`）。V8 对同一输入给出另一套
   措辞（会引用正文片段），这里不采用。
2. 正文不回显：message 里不带用户输入——CPython 的文案不含占位符，也不做把占位符换回
   正文的那一步。

## 本文件锁什么

- 逐路由（10 条读 body 的路由，含无 DTO 的 `reject`）过这一格：400 + 三键信封；
- 同一 body 在所有路由上 message 相同（message 与路由无关）；
- 算法细节：前导空白进列号（`  null` → column 3）、exotic 空白算违规；
- 次序：strict 先于解析（`x` 这种「又坏又不是原语」的正文落 strict 支）；
- 完整性闸：路由表 = `router.routes` 里所有调用 `_read_body` 的条数（加路由必须回来改这张表）。
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers import asset_center as asset_center_routes
from server.routers.asset_center import router as asset_center_router

# 正文从首个非空白字符起整段换成 `#` 后，CPython json 给出的文案。
# V8 对同一输入给出另一套措辞（会引用正文片段），这里取 CPython 的（见模块头第 1 条）。
STRICT_MESSAGE = "Expecting value: line 1 column 1 (char 0)"
STRICT_MESSAGE_LEADING_SPACE = "Expecting value: line 1 column 3 (char 2)"
STRICT_MESSAGE_LEADING_TAB = "Expecting value: line 1 column 2 (char 1)"

# asset-center 控制器上带 `@Body()` 的路由，加 `reject`（#29）——后者没有 `@Body()`，
# 但这条路由也读 body，同样落这一格。
# 路径用 FastAPI 的模板写法，与 `router.routes` 里的 `path` 同形，完整性闸靠它。
BODY_ROUTES: list[tuple[str, str]] = [
    ("POST", "/api/asset-center/entities"),
    ("PATCH", "/api/asset-center/entities/{entity_id}"),
    ("POST", "/api/asset-center/entities/{entity_id}/attachments-from-workspace"),
    ("POST", "/api/asset-center/entities-from-paths"),
    ("POST", "/api/asset-center/entities/{entity_id}/materialize"),
    ("POST", "/api/asset-center/entities/{entity_id}/drop-to-canvas"),
    ("POST", "/api/asset-center/suggestions"),
    ("POST", "/api/asset-center/suggestions/{suggestion_id}/approve"),
    ("POST", "/api/asset-center/suggestions/{suggestion_id}/reject"),
    ("PATCH", "/api/asset-center/attachments/{attachment_id}/prompt"),
]

# (body, 期望 message)：逐条验前导空白对列号的影响，以及 exotic 空白的判定。
STRICT_CASES: list[tuple[bytes, str]] = [
    (b"null", STRICT_MESSAGE),
    (b"5", STRICT_MESSAGE),
    (b"true", STRICT_MESSAGE),
    (b'"abc"', STRICT_MESSAGE),
    (b"   ", STRICT_MESSAGE),  # 全空白：`firstchar` 匹配不到 ⇒ partial 是空串
    (b"  null", STRICT_MESSAGE_LEADING_SPACE),
    (b"\t5", STRICT_MESSAGE_LEADING_TAB),
    # \x0b 不在 `FIRST_CHAR_REGEXP` 的跳过名单里 ⇒ 首字符是 \x0b、index=0
    # ⇒ partial 是整串 `#`（"\x0b{}" 三字节）⇒ 报 column 1
    (b"\x0b{}", STRICT_MESSAGE),
]


@pytest.fixture()
def client(tmp_path: Path, monkeypatch: Any) -> TestClient:
    """与生产同一条 include 路径；根落在 tmp 下，不碰 ~/StardustCanvas/.asset-center。"""
    app = FastAPI()
    app.include_router(asset_center_router)
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "root"))
    return TestClient(app)


def _concrete(path: str) -> str:
    """模板 → 具体路径：路径参数随便填（解析在路由体第一句，实体存不存在不影响这一格）。"""
    while "{" in path:
        start = path.index("{")
        end = path.index("}", start) + 1
        path = path[:start] + "nope" + path[end:]
    return path


def _send(client: TestClient, method: str, path: str, body: bytes) -> Any:
    return client.request(
        method, _concrete(path), content=body, headers={"content-type": "application/json"}
    )


# ── 完整性闸 ────────────────────────────────────────────────────────


def test_读body的路由表与实现逐条对齐() -> None:
    """改坏：往路由文件加一条读 body 的路由 → 红（这张表必须跟着长）。

    读法 = 逐条看 `router.routes` 的处理器源码里有没有 `_read_body(`——不与
    `_read_body` 的调用点做文本 grep（那种数法在装饰器多行、helper 复用时都会错）。
    """
    found: set[tuple[str, str]] = set()
    for route in asset_center_router.routes:
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None or "_read_body(" not in inspect.getsource(endpoint):
            continue
        for method in sorted(getattr(route, "methods", set())):
            found.add((method, route.path))
    assert found == set(BODY_ROUTES), (
        f"差集：实现里有而表里没有={sorted(found - set(BODY_ROUTES))}；"
        f"表里有而实现里没有={sorted(set(BODY_ROUTES) - found)}"
    )


# ── 逐路由：这一格 ──────────────────────────────────────────────────


@pytest.mark.parametrize(("method", "path"), BODY_ROUTES, ids=[f"{m} {p}" for m, p in BODY_ROUTES])
@pytest.mark.parametrize(("body", "message"), STRICT_CASES, ids=[str(b) for b, _ in STRICT_CASES])
def test_每条路由_原语与null体_400_同一条引擎文案(
    client: TestClient, method: str, path: str, body: bytes, message: str
) -> None:
    """改坏：`_read_body` 退回 `str(raw[:80])` → 本用例红（message 成了正文本身）。

    改坏：把 strict 检查挪到 `json.loads` 之后 → `null` / `5` / `"abc"` 那一半红
    （CPython 解析它们**不会失败**，check 永远够不到）。
    """
    response = _send(client, method, path, body)

    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": message,
        "httpStatus": 400,
    }


def test_同一正文在所有路由上回同一句(client: TestClient) -> None:
    """message 由 body 解析步产生 ⇒ **与路由无关**。

    改坏：任何一条路由自己造消息（比如把 body 回显进去）→ 本用例红。
    """
    messages = {}
    for method, path in BODY_ROUTES:
        response = _send(client, method, path, b"null")
        assert response.status_code == 400
        messages[f"{method} {path}"] = response.json()["message"]

    assert set(messages.values()) == {STRICT_MESSAGE}, messages


def test_正文绝不进错误消息(client: TestClient) -> None:
    """正文里的标记串不得出现在 message 里（V8 的文案会回显正文片段；这里不回显）。

    改坏：message 换回 `str(raw[:80])` / 或把 `createStrictSyntaxError` 那句
    `replace(/#+/g, …)` 也抄进来 → 本用例红。
    """
    marker = "zzz-marker-zzz"
    response = _send(client, "POST", "/api/asset-center/entities", f'"{marker}"'.encode())

    assert response.status_code == 400
    assert marker not in response.json()["message"]
    assert response.json()["message"] == STRICT_MESSAGE


def test_又坏又不是原语的正文落strict支(client: TestClient) -> None:
    """次序：body 解析步先判 strict、再做 JSON 解析。

    `x` 既不是合法 JSON、首字符也不是 `{`/`[` ⇒ 落 strict 支；`{not json` 首字符
    是 `{`、过得了 strict ⇒ 落解析支。两支的文案恰好同句（都从字符 0 起报），所以
    判据取这一对：解析支的文案带解析支独有的 `Expecting property name` 措辞，与
    strict 支不同。
    """
    strict_branch = _send(client, "POST", "/api/asset-center/entities", b"x")
    parse_branch = _send(client, "POST", "/api/asset-center/entities", b"{not json")

    assert strict_branch.status_code == 400
    assert parse_branch.status_code == 400
    # 解析支的文案由 CPython 的 JSONDecodeError 给（带 `Expecting property name` 一类措辞）
    assert parse_branch.json()["message"] != strict_branch.json()["message"]
    assert "Expecting property name" in parse_branch.json()["message"]


def test_合法体照旧进DTO闸_这一格没有吞掉正常请求(client: TestClient) -> None:
    """对照组：同一批路由上，合法 body 的行为一个字没变（201 + 落库）。"""
    response = client.post("/api/asset-center/entities", json={"type": "custom", "name": "ok"})

    assert response.status_code == 201
    assert response.json()["entity"]["name"] == "ok"


def test_空体是合法的空对象(client: TestClient) -> None:
    """零长度 body → `{}`（解析步的空体特判）→ 走到 DTO 闸而不是这一格。

    改坏：把 `if not raw: return {}` 删掉 → 空体落 strict 支，报的是
    `Expecting value`（本用例红：DTO 必填错才是对的）。
    """
    response = client.post(
        "/api/asset-center/entities", content=b"", headers={"content-type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json()["message"] == (
        "type must be one of the following values: character, scene, style_pack, "
        "prop, custom; name should not be empty; name must be a string"
    )


def test_超限仍是413_与这一格互不干扰(client: TestClient) -> None:
    """100KB 上限那一支没被这一格碰坏。"""
    response = client.post(
        "/api/asset-center/entities",
        content=b"x" * (asset_center_routes._BODY_LIMIT_BYTES + 1),
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json() == {
        "code": "file_too_large",
        "message": "request entity too large",
        "httpStatus": 413,
    }

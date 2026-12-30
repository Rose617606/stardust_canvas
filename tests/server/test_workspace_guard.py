"""请求期工作区身份守卫（`_WorkspaceGuard`）的行为表。

七组判据：
1. `STARDUST_WORKSPACE_CLAIM` 未配 ⇒ 放行，但 `stardust_workspace*` 查询键仍要剥掉；
2. `OPTIONS` ⇒ 放行（同样剥查询键）；
3. 缺身份 ⇒ 428 ＋ 冻结错误体；
4. claim/instance/generation 任一不符 ⇒ 409 ＋ 冻结错误体；
5. GET/HEAD 不要求完整 lifetime，写方法要求；
6. 浏览器身份 hostname（claim / instance）可替代显式身份；
7. header 与 query 是双源，冲突即 409，允许时都要从下游 query 中剥掉。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from server.app import create_app

CLAIM_ENV = "STARDUST_WORKSPACE_CLAIM"
INSTANCE_ENV = "STARDUST_WORKSPACE_INSTANCE_ID"
GENERATION_ENV = "STARDUST_WORKSPACE_GENERATION"

CLAIM_HEADER = "x-stardust-workspace"
CLAIM_QUERY = "stardust_workspace"
INSTANCE_HEADER = "x-stardust-workspace-instance"
INSTANCE_QUERY = "stardust_workspace_instance"
GENERATION_HEADER = "x-stardust-workspace-generation"
GENERATION_QUERY = "stardust_workspace_generation"

PROBE_PATH = "/__workspace_guard_probe__"
CLAIM = "0" * 64
CLAIM_HOST = f"w-{'0' * 50}.other.localhost"
NEW_CLAIM_HOST = f"w-{'0' * 50}.stardust.localhost"
INSTANCE = "12345678-1234-4234-9234-123456789abc"
INSTANCE_HOST = f"wi-{'12345678123442349234123456789abc'}-g2.other.localhost"
NEW_INSTANCE_HOST = f"wi-{'12345678123442349234123456789abc'}-g2.stardust.localhost"
GENERATION = 2

MISMATCH_BODY: dict[str, Any] = {
    "statusCode": 409,
    "error": "Conflict",
    "code": "WORKSPACE_IDENTITY_MISMATCH",
    "message": (
        "The gateway belongs to a different workspace. Refresh the runtime and retry."
    ),
}
REQUIRED_BODY: dict[str, Any] = {
    "statusCode": 428,
    "error": "Precondition Required",
    "code": "WORKSPACE_IDENTITY_REQUIRED",
    "message": (
        "Workspace identity is required. Refresh the workspace runtime and retry."
    ),
}


def _configure(
    monkeypatch: pytest.MonkeyPatch,
    *,
    claim: str | None = None,
    instance: str | None = None,
    generation: str | None = None,
) -> None:
    for name in (CLAIM_ENV, INSTANCE_ENV, GENERATION_ENV):
        monkeypatch.delenv(name, raising=False)
    if claim is not None:
        monkeypatch.setenv(CLAIM_ENV, claim)
    if instance is not None:
        monkeypatch.setenv(INSTANCE_ENV, instance)
    if generation is not None:
        monkeypatch.setenv(GENERATION_ENV, generation)


def _client(tmp_path: Path) -> TestClient:
    app = create_app(tmp_path / "canvas.json")

    @app.api_route(PROBE_PATH, methods=["GET", "HEAD", "POST", "OPTIONS"])
    async def probe(request: Request) -> dict[str, str]:
        return {"query": request.url.query, "path": request.url.path}

    return TestClient(app)


def test_守卫是纯ASGI且挂在追踪中间件内层(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, claim=CLAIM)
    app = create_app(tmp_path / "canvas.json")
    positions = {
        middleware.cls.__name__: index
        for index, middleware in enumerate(app.user_middleware)
    }
    guard = next(
        middleware
        for middleware in app.user_middleware
        if middleware.cls.__name__ == "_WorkspaceGuard"
    )
    assert positions["_RequestTrace"] < positions["_WorkspaceGuard"]
    assert not issubclass(guard.cls, BaseHTTPMiddleware)


def test_claim未配_放行且剥离三个查询键(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch)
    with _client(tmp_path) as client:
        response = client.get(
            PROBE_PATH
            + f"?keep=1&{CLAIM_QUERY}=anything&{INSTANCE_QUERY}=x&{GENERATION_QUERY}=2"
        )
    assert response.status_code == 200
    assert response.json()["query"] == "keep=1"


def test_OPTIONS_放行且剥离查询键(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, claim=CLAIM)
    with _client(tmp_path) as client:
        response = client.options(
            PROBE_PATH + f"?{CLAIM_QUERY}=wrong&keep=1",
            headers={CLAIM_HEADER: "wrong"},
        )
    assert response.status_code == 200
    assert response.json()["query"] == "keep=1"


def test_缺身份回428与冻结错误体(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, claim=CLAIM)
    with _client(tmp_path) as client:
        response = client.get(PROBE_PATH)
    assert response.status_code == 428
    assert response.json() == REQUIRED_BODY
    assert response.headers.get("x-request-id"), "守卫在追踪内层：拒绝响应也要带请求号"


@pytest.mark.parametrize(
    "headers",
    [
        {CLAIM_HEADER: "f" * 64},
        {CLAIM_HEADER: CLAIM, INSTANCE_HEADER: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"},
        {CLAIM_HEADER: CLAIM, INSTANCE_HEADER: INSTANCE, GENERATION_HEADER: "3"},
    ],
    ids=["claim", "instance", "generation"],
)
def test_身份不符回409与冻结错误体(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    headers: dict[str, str],
) -> None:
    _configure(
        monkeypatch,
        claim=CLAIM,
        instance=INSTANCE,
        generation=str(GENERATION),
    )
    with _client(tmp_path) as client:
        response = client.get(PROBE_PATH, headers=headers)
    assert response.status_code == 409
    assert response.json() == MISMATCH_BODY


def test_GET_HEAD不要求完整lifetime_写方法要求(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(
        monkeypatch,
        claim=CLAIM,
        instance=INSTANCE,
        generation=str(GENERATION),
    )
    claim_only = {CLAIM_HEADER: CLAIM}
    complete = {
        CLAIM_HEADER: CLAIM,
        INSTANCE_HEADER: INSTANCE,
        GENERATION_HEADER: str(GENERATION),
    }
    with _client(tmp_path) as client:
        assert client.get(PROBE_PATH, headers=claim_only).status_code == 200
        assert client.head(PROBE_PATH, headers=claim_only).status_code == 200
        assert client.post(PROBE_PATH, headers=claim_only).status_code == 428
        assert client.post(PROBE_PATH, headers=complete).status_code == 200


def test_浏览器hostname_只认当前子域_其它子域拒绝(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, claim=CLAIM)
    with _client(tmp_path) as client:
        other_response = client.get(PROBE_PATH, headers={"host": CLAIM_HOST})
        current_response = client.get(PROBE_PATH, headers={"host": NEW_CLAIM_HOST})
    assert other_response.status_code == 428, "非 stardust 子域不接受"
    assert current_response.status_code == 200


def test_当前子域instance身份匹配_其它子域拒绝(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(
        monkeypatch,
        claim=CLAIM,
        instance=INSTANCE,
        generation=str(GENERATION),
    )
    with _client(tmp_path) as client:
        other_response = client.get(PROBE_PATH, headers={"host": INSTANCE_HOST})
        current_response = client.get(PROBE_PATH, headers={"host": NEW_INSTANCE_HOST})
    assert other_response.status_code == 428
    assert current_response.status_code == 200


def test_浏览器hostname_instance配置优先于claim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(
        monkeypatch,
        claim=CLAIM,
        instance=INSTANCE,
        generation=str(GENERATION),
    )
    with _client(tmp_path) as client:
        claim_browser = client.get(PROBE_PATH, headers={"host": NEW_CLAIM_HOST})
        instance_browser = client.get(PROBE_PATH, headers={"host": NEW_INSTANCE_HOST})
        wrong_browser = client.get(
            PROBE_PATH, headers={"host": f"w-{'1' * 50}.stardust.localhost"}
        )
        other_browser = client.get(
            PROBE_PATH, headers={"host": f"w-{'1' * 50}.other.localhost"}
        )
    assert claim_browser.status_code == 409, "配了 instance 时 claim host 不再作为匹配 host"
    assert instance_browser.status_code == 200
    assert wrong_browser.status_code == 409
    assert other_browser.status_code == 428, "非 stardust 子域不接受"


def test_header与query双源_同值放行且剥离_冲突409(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(monkeypatch, claim=CLAIM)
    with _client(tmp_path) as client:
        query_only = client.get(PROBE_PATH + f"?{CLAIM_QUERY}={CLAIM}&keep=1")
        header_only = client.get(PROBE_PATH, headers={CLAIM_HEADER: CLAIM})
        both_same = client.get(
            PROBE_PATH + f"?{CLAIM_QUERY}={CLAIM}",
            headers={CLAIM_HEADER: CLAIM},
        )
        both_conflict = client.get(
            PROBE_PATH + f"?{CLAIM_QUERY}={CLAIM}",
            headers={CLAIM_HEADER: "f" * 64},
        )
    assert query_only.status_code == 200
    assert query_only.json()["query"] == "keep=1"
    assert header_only.status_code == 200
    assert both_same.status_code == 200
    assert both_conflict.status_code == 409
    assert both_conflict.json() == MISMATCH_BODY


def test_instance与generation也可来自query(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure(
        monkeypatch,
        claim=CLAIM,
        instance=INSTANCE,
        generation=str(GENERATION),
    )
    with _client(tmp_path) as client:
        response = client.post(
            PROBE_PATH
            + f"?{INSTANCE_QUERY}={INSTANCE}&{GENERATION_QUERY}={GENERATION}&keep=1",
            headers={CLAIM_HEADER: CLAIM},
        )
    assert response.status_code == 200
    assert response.json()["query"] == "keep=1"

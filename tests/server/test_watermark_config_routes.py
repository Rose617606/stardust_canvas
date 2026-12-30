r"""E-01 水印开关—— `src/server/routers/watermark_config.py` 单条路由。

路由契约：

| 本条 | 行为 |
|---|---|
| `POST api/watermark/config` ＋ 显式 200 | 不是 POST 默认 201 |
| `enabled` 缺省 ⇒ 开；否则按 JS 真值折算 | `enabled === void 0 ? true : Boolean(...)` |
| 开关只存进程内存、默认开 | 无任何落盘 |
| 值变化才记日志 | 同值重复推送不重复记 |

★ 本路由**整包宽收**：请求体不设 DTO（paramtype `Object`）⇒ 校验层
整段跳过——多带的键**不会被 400 拒**。与 E-30 的多键 400 正相反。

"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server.routers import watermark_config
from server.routers.watermark_config import WATERMARK_CONFIG_ROUTE

LOGGER_NAME = "canvas.watermark_apply"


@pytest.fixture()
def client(tmp_path: Path) -> Any:
    """迷你 FastAPI ＋ 本路由（路由装配在测试内完成，不依赖 `app.py`）。"""
    app = FastAPI()
    app.include_router(watermark_config.router)
    return TestClient(app)


def _service(client: Any) -> Any:
    return client.app.state.watermark_apply_service


def test_路径写死() -> None:
    """路径**全等**断言一次：路由常量就是 `POST /api/watermark/config`。"""
    assert WATERMARK_CONFIG_ROUTE == "/api/watermark/config"


def test_缺省_开_200(client: Any) -> None:
    """`{}` ⇒ enabled=true（键缺席按 JS 的 `undefined` 分支处理）；状态码 200。

    200 是路由显式钉死的——不是 POST 默认 201。
    """
    response = client.post(WATERMARK_CONFIG_ROUTE, json={})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "enabled": True}


def test_空体_开(client: Any) -> None:
    """连 body 都没有 ⇒ `body?.enabled` 是 undefined ⇒ 开。"""
    response = client.post(WATERMARK_CONFIG_ROUTE)
    assert response.status_code == 200
    assert response.json() == {"ok": True, "enabled": True}


@pytest.mark.parametrize(
    "raw,expected",
    [
        (False, False),
        (True, True),
        (0, False),
        (1, True),
        ("", False),
        ("0", True),  # 非空串恒真——前端真值判据，不是 Python bool
        ("false", True),
        (None, False),  # null 不是 undefined ⇒ Boolean(null) = false
        ([], True),
        ({}, True),
    ],
    ids=["false", "true", "零", "一", "空串", "串零", "串false", "null", "空数组", "空对象"],
)
def test_enabled三态_归一化回显(client: Any, raw: Any, expected: bool) -> None:
    """响应里的 `enabled` 是**归一化后**的值（按 JS 真值折算），不是入参回显。"""
    response = client.post(WATERMARK_CONFIG_ROUTE, json={"enabled": raw})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "enabled": expected}
    assert _service(client).is_enabled() is expected


def test_多键宽收(client: Any) -> None:
    """多带的键**不拒**（请求体声明为对象类型，校验层整段跳过）——与 E-30 正相反。"""
    response = client.post(
        WATERMARK_CONFIG_ROUTE, json={"enabled": False, "region": "cn", "x": 1}
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True, "enabled": False}


def test_非对象体_按缺省开(client: Any) -> None:
    """体是数组／串 ⇒ `body?.enabled` 取不到 ⇒ 开（JS 可选链取值语义）。"""
    for payload in ("[]", '"abc"', "7", "null"):
        response = client.post(
            WATERMARK_CONFIG_ROUTE, content=payload, headers={"content-type": "application/json"}
        )
        assert response.status_code == 200, payload
        assert response.json() == {"ok": True, "enabled": True}


def test_非法JSON_400(client: Any) -> None:
    """非法 JSON ⇒ 400（读体在本路由内自实现，解析失败即拒）。"""
    response = client.post(
        WATERMARK_CONFIG_ROUTE,
        content="{broken",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {"code": "INVALID_JSON"}


def test_幂等_同值两次只记一次日志(client: Any, caplog: Any) -> None:
    """幂等开关：同值推两次，日志只一条。"""
    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        first = client.post(WATERMARK_CONFIG_ROUTE, json={"enabled": False})
        second = client.post(WATERMARK_CONFIG_ROUTE, json={"enabled": False})
    assert first.status_code == second.status_code == 200
    assert caplog.text.count("watermark enabled=False") == 1


def test_开关在进程内存_默认开(client: Any) -> None:
    """新 app 的服务**默认开**（构造时 `enabled = true`；无任何落盘）。

    服务是懒建的——不推任何开关、直接取装配口构造一份，看它的初值。
    """
    service = watermark_config._watermark_service_for_app(client.app)
    assert service.is_enabled() is True


def test_体超100KB_413(client: Any) -> None:
    """读体计量 > 100KB ⇒ 413 `{code:"PAYLOAD_TOO_LARGE"}`（全局读体上限默认值）。

    本条把这一行为钉成用例——超限读体与 413 回应一起断言
    （E-30 与 E-01 两侧各一条）。
    """
    oversized = b"x" * (watermark_config.JSON_BODY_LIMIT_BYTES + 1)
    response = client.post(
        WATERMARK_CONFIG_ROUTE,
        content=oversized,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json() == {"code": "PAYLOAD_TOO_LARGE"}

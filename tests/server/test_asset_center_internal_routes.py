r"""D-5 reset—— `src/server/routers/asset_center_internal.py` ＋ `canvas/asset_center/wipe.py`。

行为判据（源码引用＝路径 ＋ 符号名；期望值按实现实读核对）：

| 判据 | 落点 |
|---|---|
| `POST internal/reset`（前缀 `api/asset-center` 已含在路径常量里），显式 **201** | `src/server/routers/asset_center_internal.py` 的 `ASSET_CENTER_RESET_ROUTE` / `reset_route` |
| 处理函数分叉：仅小写 `wipe == "disk"` 走清根支，其余一切值走换根支 | 同文件 `reset_route` 的 `WIPE_DISK_VALUE` 比较 |
| 换根支：`dir` 给值（`trim_text` 后非空）改写 env，空/缺省删 env 回落默认根 | `canvas/asset_center/bundle.py` 的 `AssetCenterBundleOps.set_active_root` |
| 清根支：先关库再删根，`dir` 完全忽略；目标不在盘上按成功办 | `canvas/asset_center/wipe.py` 的 `wipe_all` |
| 信封三键 `{code, message, httpStatus}` | `canvas/asset_center/error_envelope.py` 的 `build_asset_center_error_body` |

不碰真资产中心根——夹具的根在 `tmp_path`。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.asset_center import paths
from server.routers import asset_center_internal
from server.routers.asset_center import router as asset_center_router
from server.routers.asset_center_internal import ASSET_CENTER_RESET_ROUTE

WIPE_DISABLED_MESSAGE = (
    "Asset-center disk wipe is disabled. Set STARDUST_RESET_ALLOW_WIPE=1 to enable "
    "(dev/test only)."
)


@pytest.fixture()
def app(tmp_path: Path, monkeypatch: Any) -> Any:
    """迷你 FastAPI：本路由 ＋ asset_center 路由（换根语义要拿读端点当证词）。"""
    fast_app = FastAPI()
    fast_app.include_router(asset_center_router)
    fast_app.include_router(asset_center_internal.router)
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(tmp_path / "root"))
    return fast_app


@pytest.fixture()
def client(app: Any) -> Any:
    return TestClient(app)


def _make_root(root: Path, *, with_db: bool = True) -> None:
    """在给定根里摆一个真库＋附件目录（wipe 的靶子）。"""
    (root / "meta").mkdir(parents=True, exist_ok=True)
    (root / "attachments").mkdir(exist_ok=True)
    (root / "attachments" / "a.bin").write_bytes(b"a")
    if with_db:
        (root / "meta" / "asset-center.sqlite").write_bytes(b"sqlite-bytes")


def test_路径写死() -> None:
    """路径**按完整字符串**断言一次（`ASSET_CENTER_RESET_ROUTE` 常量自带 `api/asset-center` 前缀与 `internal/reset` 末段）。"""
    assert ASSET_CENTER_RESET_ROUTE == "/api/asset-center/internal/reset"


# ── 换根支（?dir=，主职）────────────────────────────────────────────────


def test_缺省_201_ok单键_回落默认(client: Any) -> None:
    """无 query ⇒ `setActiveRoot(undefined)` ⇒ **删 env** 回落默认；201 ＋ `{ok:true}`。

    分叉判据（`reset_route`）：除小写 `"disk"` 之外的一切 wipe 值都走这支。
    """
    assert paths.STARDUST_ASSET_CENTER_DIR_ENV in os.environ
    response = client.post(ASSET_CENTER_RESET_ROUTE)
    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert paths.STARDUST_ASSET_CENTER_DIR_ENV not in os.environ


def test_换根_给值_env改写_库跟根走(client: Any, tmp_path: Path) -> None:
    """`?dir=<abs>` ⇒ env 写成它；下一次读端点按新根解析（缓存已 reset 丢掉）。

    证据链：老根先建库（initialized true）→ 换根 → 新根没库 ⇒ initialized false。
    """
    old_root = tmp_path / "root"
    _make_root(old_root)
    assert client.get("/api/asset-center/library-status").json() == {
        "initialized": True
    }

    new_root = tmp_path / "elsewhere"
    response = client.post(ASSET_CENTER_RESET_ROUTE, params={"dir": str(new_root)})

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert os.environ[paths.STARDUST_ASSET_CENTER_DIR_ENV] == str(new_root)
    assert client.get("/api/asset-center/library-status").json() == {
        "initialized": False
    }


def test_换根_空串与纯空白_同样回落默认(client: Any) -> None:
    """`?dir=`（空串）与 `?dir=<空白>`（`trim_text` 后空）都走 reset-to-default。"""
    for value in ("", "   "):
        response = client.post(ASSET_CENTER_RESET_ROUTE, params={"dir": value})
        assert response.status_code == 201, value
        assert response.json() == {"ok": True}, value
        assert paths.STARDUST_ASSET_CENTER_DIR_ENV not in os.environ, value


def test_非disk的wipe值_也走换根支(client: Any, tmp_path: Path) -> None:
    """`wipe=DISK`／`wipe=1`（≠ 小写 `"disk"`）⇒ 换根支，不清任何东西（分叉只认小写 `"disk"`）。"""
    response = client.post(
        ASSET_CENTER_RESET_ROUTE, params={"wipe": "DISK", "dir": str(tmp_path / "n")}
    )
    assert response.status_code == 201
    assert os.environ[paths.STARDUST_ASSET_CENTER_DIR_ENV] == str(tmp_path / "n")


# ── 清根支（?wipe=disk，破坏支）─────────────────────────────────────────


def test_wipe未开闸_400逐字_根不动(client: Any, tmp_path: Path, caplog: Any) -> None:
    """`STARDUST_RESET_ALLOW_WIPE` 不是 "1" ⇒ 400 三键信封（固定文案）＋
    先记 warn（`canvas/asset_center/wipe.py` 的 `wipe_all` 拒绝分支）＋ 根分毫未动在盘上。
    """
    root = tmp_path / "root"
    _make_root(root)

    with caplog.at_level(logging.WARNING, logger="canvas.asset_center.wipe"):
        response = client.post(
            ASSET_CENTER_RESET_ROUTE,
            params={"wipe": "disk", "dir": str(tmp_path / "ignored")},
        )

    assert response.status_code == 400
    assert response.json() == {
        "code": "invalid_request",
        "message": WIPE_DISABLED_MESSAGE,
        "httpStatus": 400,
    }
    assert root.exists()  # 根分毫未动
    assert 'wipeAll refused: STARDUST_RESET_ALLOW_WIPE is not "1"' in caplog.text


def test_wipe开闸_清根_目录被忽略(client: Any, tmp_path: Path, monkeypatch: Any, caplog: Any) -> None:
    """开闸（=1）⇒ 先关库再 `rm -rf` 根（`canvas/asset_center/wipe.py` 的 `wipe_all`）；`dir` 被完全忽略
    （清根支不读 `dir`）；成功日志文案固定。
    """
    monkeypatch.setenv("STARDUST_RESET_ALLOW_WIPE", "1")
    root = tmp_path / "root"
    _make_root(root)
    other = tmp_path / "other-root"
    _make_root(other)

    with caplog.at_level(logging.WARNING, logger="canvas.asset_center.wipe"):
        response = client.post(
            ASSET_CENTER_RESET_ROUTE,
            params={"wipe": "disk", "dir": str(other)},
        )

    assert response.status_code == 201
    assert response.json() == {"ok": True}
    assert not root.exists()  # 根被整棵 rm
    assert other.exists()  # dir 被忽略——别的根分毫未动
    assert client.get("/api/asset-center/library-status").json() == {
        "initialized": False
    }
    assert f"wipeAll: removed asset-center root {root}" in caplog.text


def test_wipe开闸_根不存在_也成功(client: Any, tmp_path: Path, monkeypatch: Any) -> None:
    """目标不在盘上 ⇒ 照样 `{ok:true}`（`wipe_all` 把 `FileNotFoundError` 按成功办）。"""
    monkeypatch.setenv("STARDUST_RESET_ALLOW_WIPE", "1")
    response = client.post(ASSET_CENTER_RESET_ROUTE, params={"wipe": "disk"})
    assert response.status_code == 201
    assert response.json() == {"ok": True}


def test_rm失败_500信封(client: Any, tmp_path: Path, monkeypatch: Any, caplog: Any) -> None:
    """`rm` 失败（盘占用/权限）⇒ 500 三键 `{internal_error, 内部错误, 500}`
    （`canvas/asset_center/error_envelope.py` 的非 Http 兜底格）；filter 对非 Http 记 warn 带栈。
    """
    import canvas.asset_center.wipe as wipe_module

    monkeypatch.setenv("STARDUST_RESET_ALLOW_WIPE", "1")
    root = tmp_path / "root"
    _make_root(root)

    def exploding_rmtree(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("file in use")

    monkeypatch.setattr(wipe_module.shutil, "rmtree", exploding_rmtree)

    with caplog.at_level(logging.WARNING):
        response = client.post(ASSET_CENTER_RESET_ROUTE, params={"wipe": "disk"})

    assert response.status_code == 500
    assert response.json() == {
        "code": "internal_error",
        "message": "内部错误",
        "httpStatus": 500,
    }
    assert root.exists()  # rm 失败 ⇒ 根还在


def test_信封形状_与既有26条同一把尺子(client: Any) -> None:
    """换根支无抛点 ⇒ 只有 201 一格；本条钉的是：任何错误都走三键信封，
    不会漏出 FastAPI 裸 `{"detail": ...}`。
    """
    response = client.post(ASSET_CENTER_RESET_ROUTE, params={"wipe": "disk"})
    body = response.json()
    assert set(body.keys()) == {"code", "message", "httpStatus"}
    assert response.status_code == 400


def test_装配口_与asset_center同一实例(app: Any) -> None:
    """两处装配**共用同一 app.state 挂点** ⇒ 取回同一份 bundle 服务实例。

    （本文件不再 import `asset_center` 那份路由的私有名
    `_bundle_service`，改为本地装配——「同一库只能有一个 bundle」这条不变量
    因此落在挂点字符串上，由本条钉住两处装配不漂。）
    """
    from canvas.asset_center.bundle import AssetCenterBundleOps
    from server.routers import asset_center

    mine = asset_center_internal._bundle_service_for_app(app)
    theirs = asset_center._bundle_service_for_app(app)
    assert mine is theirs
    assert isinstance(mine, AssetCenterBundleOps)
    # 两次取回之后 app.state 上只有这一个挂点值（没有第二份被建出来）。
    assert getattr(app.state, "asset_center_bundle_service", None) is mine

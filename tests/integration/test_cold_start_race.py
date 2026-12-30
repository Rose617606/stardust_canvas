"""★ T-7 集成用例：资产中心冷开库竞态（审查记录 2026-10-07 A-2 的效果裁判）。

## 场景

A-2 的病：`get_bundle` 是 check-then-act（查缓存 → 开库 → 赋值，无互斥）——
库文件**已存在**但进程内缓存为空时（典型：重启后的首批请求），两条线程同时
首次取 ⇒ 各开一条连接并发跑迁移 ⇒ 输家 `SQLITE_BUSY` → 503 且连接泄漏。

## 复现三步（本用例的确定性设计）

1. **预造**一个合法的资产中心库（用产品自己的 `SqliteStore` 建——同一份迁移
   代码，不是手搓 schema），然后**关掉**；
2. 起真服务（缓存空、库文件在——竞态窗口就位）；
3. barrier 卡齐 8 条请求同时首次触库 → **应答里不许出现 503
   `asset_center_unavailable`**（修复后：`_open_lock` 保证只构造一次）。

修复前若两条线程同时冲进开库段，第二条连接的迁移撞 `BEGIN IMMEDIATE` ⇒ 503；
修复后确定性全 200。
"""

from __future__ import annotations

import threading
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.integration

ENTITIES_URL = "/api/asset-center/entities"


def _precreate_asset_center_db(root: Path) -> None:
    """用产品自己的代码建一个合法库（迁移跑全），随后关闭连接。"""
    from canvas.asset_center.bundle import (
        ASSET_CENTER_SQLITE_FILENAME,
        META_DIR_NAME,
    )
    from canvas.asset_center.store import SqliteStore

    db_path = root / META_DIR_NAME / ASSET_CENTER_SQLITE_FILENAME
    store = SqliteStore(str(db_path))
    store.close()


def test_冷开库竞态_并发首触不许503(server_factory, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    asset_root = tmp_path / "asset-center"
    asset_root.mkdir()
    _precreate_asset_center_db(asset_root)

    server = server_factory(
        workspace, extra_env={"STARDUST_ASSET_CENTER_DIR": str(asset_root)}
    )

    # barrier 卡齐 8 条并发首触（读口即可：库文件在，读路径也会进开库段）
    workers = 8
    barrier = threading.Barrier(workers)
    responses: list[httpx.Response] = []
    errors: list[Exception] = []

    def probe() -> None:
        try:
            with httpx.Client(base_url=server.base_url, timeout=30.0) as client:
                barrier.wait(timeout=15)
                responses.append(client.get(ENTITIES_URL))
        except Exception as error:  # noqa: BLE001 — 收齐后统一断言
            errors.append(error)

    threads = [threading.Thread(target=probe) for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == [], f"并发首触出现传输层异常：{errors!r}"
    assert len(responses) == workers, f"应答数不对：{len(responses)}"
    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200] * workers, (
        "并发首触出现非 200——冷开库竞态（A-2 回归）："
        f"{[(r.status_code, r.text[:120]) for r in responses if r.status_code != 200]!r}"
    )

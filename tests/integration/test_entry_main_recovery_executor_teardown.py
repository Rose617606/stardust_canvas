"""E4：旧执行器退场——`_close_generation_http_client` 真的关掉旧工作区的资源。

## 缺口是什么（班表 E4 ／ delta 缺口 #6）

`switch_workspace` 换绑后会把旧执行器整个换下去，并调
`server.projects._close_old_executor` → `server.app._close_generation_http_client`：
- 关掉引擎上的 `result_cache`（`<旧工作区>/.stardust/generation-cache.sqlite` 的 SQLite 连接）；
- `await` 引擎自建 `ComfyUIClient` 的 `aclose()`（httpx 连接池）。

pre-split 报告项 5 明确记着：真进程切工作区「200 通过只说明构建与启动没炸」，
`_close_generation_http_client` **零测试**（delta 缺口 #6）。也就是说，把这一跳整段
删掉，现有用例仍会绿——旧缓存库的连接与旧 httpx 连接池会一直漏到进程退出。

## 怎么在真入口上观察「关了没有」

服务是 `entry.main` 真子进程，测试既看不到 Python 对象，就只能看**副作用**：

1. **旧缓存库**：Windows 上 SQLite 连接未关时文件被占用，`rename` 会 `WinError 32`。
   先让旧工作区真跑一次恢复（落点已有产物支）→ `cache.attach` 把库打开；切工作区后
   该文件应立刻可改名。改不了 ⇒ 连接没关（本用例红）。
2. **旧 httpx 连接池**：恢复走真 ComfyUI HTTP（`/history` ＋ `/view`），
   `ComfyUIClient` 自建的 httpx 客户端会留住一条 keep-alive 连接（默认空闲 5s 才过期）。
   切工作区后假服务应在**远早于 5s** 内看到连接被关（`FakeComfyUI.connections_closed`
   由 `finish()` 计数）。等 3s 仍不关 ⇒ `aclose()` 没被调（本用例红）。

## 判据

1. 切工作区 200、`changed == true`、`dir` 是目标；
2. 换绑后画布/写入都落在**新**工作区（POST 一枚标记节点，GET 能读到）；
3. 旧工作区 `generation-cache.sqlite` 在切换返回后即可改名（SQLite 连接已关）；
4. 假 ComfyUI 在 3s 内看到旧连接被关（httpx 池已 `aclose`）；
5. 日志有 `workspace switched`（真走到了 `switch_workspace` 的末行）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

import httpx
import pytest

from tests.integration.recovery_http_support import (
    GENERATION_CACHE_FILE,
    FakeComfyUI,
    active_record,
    canvas_file,
    placeholder_node,
    read_active_records,
    refilled_node,
    wait_until,
    wait_until_closed,
    write_active_records,
    write_canvas_file,
)

pytestmark = pytest.mark.integration

CANVAS_ROUTE: Final = "/api/canvas"
PROJECTS_SWITCH_ROUTE: Final = "/api/projects/switch"
BASE_VERSION_HEADER: Final = "x-stardust-canvas-base-version"
CURRENT_VERSION_HEADER: Final = "x-stardust-canvas-version"
TASK_ID: Final = "task-e4-teardown"
NODE_ID: Final = "node-e4-teardown"
MODEL_ID: Final = "m-e4"
LANDED_FILENAME: Final = "recovered.png"
LANDED_BYTES: Final = b"\x89PNG-e4-teardown"
MARKER_NODE_ID: Final = "node-e4-new-workspace-marker"
# httpx 默认空闲连接 5s 才过期；3s 内观察到关闭才说明是 `aclose()` 关的，
# 不是 keep-alive 自己过期（超时取 3s 就是这条判据的牙）。
CONNECTION_CLOSE_DEADLINE_SECONDS: Final = 3.0


def _seed(workspace: Path) -> None:
    write_active_records(
        workspace,
        [
            active_record(
                task_id=TASK_ID,
                node_id=NODE_ID,
                attempts=0,
                model_id=MODEL_ID,
            )
        ],
    )
    write_canvas_file(
        workspace,
        canvas_file(
            nodes=[placeholder_node(node_id=NODE_ID, task_id=TASK_ID, model_id=MODEL_ID)]
        ),
    )


def test_切换工作区_旧执行器缓存库与httpx池真关闭_新工作区可写(
    server_factory: Any, tmp_path: Path
) -> None:
    projects = tmp_path / "projects"
    one = projects / "one"
    two = projects / "two"
    one.mkdir(parents=True)
    two.mkdir(parents=True)
    _seed(one)

    fake = FakeComfyUI(output_bytes=LANDED_BYTES, output_filename=LANDED_FILENAME)
    try:
        server = server_factory(
            one,
            comfyui_base_url=fake.base_url,
            extra_env={
                "STARDUST_PROJECTS_DIR": str(projects),
                "PYTHONIOENCODING": "utf-8",
            },
        )

        def recovered() -> dict[str, Any] | None:
            if read_active_records(one) != []:
                return None
            try:
                with server.client() as probe:
                    response = probe.get(CANVAS_ROUTE)
            except httpx.TransportError:
                return None
            assert response.status_code == 200, response.text
            # E96-Ⅴ-8：一次出一个结果 ⇒ 占位卡自己回填成产物卡。
            return refilled_node(response.json(), placeholder_id=NODE_ID)

        wait_until(
            recovered,
            description="旧工作区恢复成功（缓存库已打开、httpx 已发过请求）",
            server=server,
        )
        assert fake.history_calls >= 1, fake.request_paths
        assert fake.view_calls == 1, fake.request_paths

        old_cache = one / ".stardust" / GENERATION_CACHE_FILE
        assert old_cache.is_file(), old_cache
        # ★ 硬前置：切换前旧连接必须**还活着**（httpx 默认空闲 5s 才过期；恢复刚跑完）。
        # 若这里已经关了，说明这一枪没造出「aclose 才能关」的窗口，后面的观察不能当牙。
        assert fake.connections_closed == 0, (
            "旧 httpx 连接在切换前就已关闭（keep-alive 空闲过期）——"
            "这一枪没造出可观察窗口，不能当 `aclose()` 的回归牙；请重新设计夹具后再跑。"
        )

        # ── 切工作区：真入口 + 真 switch_workspace ────────────────────────
        with server.client() as client:
            switched = client.post(PROJECTS_SWITCH_ROUTE, json={"dir": str(two)})
            assert switched.status_code == 200, switched.text
            body = switched.json()
            assert body["ok"] is True, body
            assert body["changed"] is True, body
            assert body["dir"] == str(two.resolve()), body

            # 换绑后的写必须落新工作区（证明 service.rebind 真发生，不只是回了个 200）。
            current = client.get(CANVAS_ROUTE)
            assert current.status_code == 200, current.text
            base_version = current.headers[CURRENT_VERSION_HEADER]
            marker_canvas = canvas_file(
                nodes=[
                    {
                        "id": MARKER_NODE_ID,
                        "type": "image",
                        "positions": {"workflow": {"x": 1.0, "y": 2.0}},
                        "data": {"status": "idle"},
                    }
                ]
            )
            saved = client.post(
                CANVAS_ROUTE,
                json=marker_canvas,
                headers={BASE_VERSION_HEADER: base_version},
            )
            assert saved.status_code in (200, 201), saved.text
            reloaded = client.get(CANVAS_ROUTE)
            assert reloaded.status_code == 200, reloaded.text
            node_ids = {node.get("id") for node in reloaded.json()["nodes"]}
            assert MARKER_NODE_ID in node_ids, reloaded.json()

        # ── 判据 1：旧缓存库的 SQLite 连接已关（Windows 文件占用会拒绝改名）──
        moved = old_cache.with_name(f"{old_cache.name}.closed-proof")

        def cache_renamed() -> bool:
            try:
                old_cache.rename(moved)
            except OSError:
                return False
            return True

        wait_until_closed(
            cache_renamed,
            description="旧工作区结果缓存库可改名（= SQLite 连接已关）",
            timeout_seconds=5.0,
        )
        assert moved.is_file(), moved

        # ── 判据 2：旧 httpx 连接池已 aclose（假服务看到连接关闭，且早于 5s 空闲过期）──

        def old_connection_closed() -> bool:
            return fake.connections_closed >= 1

        wait_until_closed(
            old_connection_closed,
            description="假 ComfyUI 看到旧执行器的 keep-alive 连接被关",
            timeout_seconds=CONNECTION_CLOSE_DEADLINE_SECONDS,
        )

        # ── 判据 3：真走到了 switch_workspace 末行 ─────────────────────────
        log_tail = server.log_tail(lines=200)
        assert "workspace switched" in log_tail, log_tail
    finally:
        fake.close()

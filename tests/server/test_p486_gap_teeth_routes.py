"""P-486 补牙（test-only）：K2b 真 Task.cancel ＋ X2 路由级在途认领保护。

只补测试面缺口，不碰生产码；复用送件测试的真 app/画布夹具。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from canvas.placeholder_lifecycle import in_flight_placeholder_ids
from server.routers import media_edit

from test_p486_placeholder_routes_terminal_states import (
    SOURCE_NODE_ID,
    PNG_DATA_URI,
    _build_scene,
)


class _BlockingOperator:
    """真挂起：`run` 停在 Event 上，等测试从外部 `task.cancel()`。"""

    name = "blocking"

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def run(self, job):
        self.started.set()
        await asyncio.Event().wait()


def _install(monkeypatch, operator: _BlockingOperator) -> None:
    monkeypatch.setattr(media_edit, "resolve_media_editor", lambda *a, **k: operator)


def _start_text_edit(scene, operator: _BlockingOperator):
    return asyncio.create_task(
        media_edit._image_edit(
            scene.service,
            operation="text-edit",
            model="Text Edit",
            inputs=(
                media_edit.MediaInput(role=media_edit.INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI),
            ),
            params={"prompt": "改成中文"},
            filename="text-edited",
            source_node_id=SOURCE_NODE_ID,
        )
    )


async def _cards(scene) -> list[dict]:
    canvas = await scene.service.get_canvas()
    return [
        node
        for node in canvas["nodes"]
        if isinstance(node.get("data"), dict) and "status" in node["data"]
    ]


async def _wait_terminal_cards(scene, timeout: float = 5.0) -> list[dict]:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        cards = await _cards(scene)
        if [card["data"]["status"] for card in cards] == ["error"]:
            return cards
        await asyncio.sleep(0.01)
    raise AssertionError(f"占位卡未在 {timeout}s 内翻成 error：{await _cards(scene)}")


@pytest.fixture
def scene(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    return _build_scene(tmp_path)


async def test_K2b_真Taskcancel_卡翻error_异常上抛_shield写回完成(
    scene, monkeypatch
) -> None:
    """不是从替身里 `raise CancelledError`，而是真的 `Task.cancel()`，且**写回途中再取消一次**。

    判据三件：①`await task` 真的拿到 `CancelledError`（取消语义不被吞）；
    ②占位卡最终 `status=error`（`asyncio.shield` 让写回在第二次取消后仍跑完）；
    ③本进程认领表已释放。

    Why 要第二次取消：`Task.cancel()` 只在下一个 await 点投递一次；任务吞掉第一次
    `CancelledError` 后，普通 await 仍会继续。只有写回**正在进行**时再取消一次，
    才能区分 `asyncio.shield(...)` 与裸 `await ...`——裸 await 会被第二次取消打断，
    占位卡留在 generating。
    """
    operator = _BlockingOperator()
    _install(monkeypatch, operator)

    real_fail = media_edit.fail_placeholder
    write_started = asyncio.Event()
    release_write = asyncio.Event()

    async def _slow_fail(service, placeholder_id, message, options=None):
        write_started.set()
        await release_write.wait()
        return await real_fail(service, placeholder_id, message, options=options)

    monkeypatch.setattr(media_edit, "fail_placeholder", _slow_fail)

    task = _start_text_edit(scene, operator)
    await asyncio.wait_for(operator.started.wait(), timeout=5)

    task.cancel()
    await asyncio.wait_for(write_started.wait(), timeout=5)
    task.cancel()
    release_write.set()

    with pytest.raises(asyncio.CancelledError):
        await task

    cards = await _wait_terminal_cards(scene)
    assert "请求已取消" in cards[0]["data"]["errorMessage"]
    assert in_flight_placeholder_ids(scene.service) == frozenset()


async def test_X2_路由级_在途编辑认领_时reconcile不删(scene, monkeypatch) -> None:
    """真路由 `POST /api/canvas/generation/reconcile`：**超龄但在途认领** ⇒ 不删。

    Why 路由级：纯函数 `plan_orphan_placeholder_sweep` 已测 `in_process_ids`，
    但变异里「路由/服务层没把认领表传进去」能存活——这里钉的是整条接线。
    Why 要先把卡改老：宽限窗内（<10min）本来就不回收，不验不到认领这道闸；
    把 createdAt 打到 25 分钟前，只有认领能拦住。
    """
    operator = _BlockingOperator()
    _install(monkeypatch, operator)
    task = _start_text_edit(scene, operator)
    await asyncio.wait_for(operator.started.wait(), timeout=5)

    try:
        canvas = await scene.service.get_canvas()
        placeholder = next(
            node
            for node in canvas["nodes"]
            if isinstance(node.get("data"), dict) and node["data"].get("status") == "generating"
        )
        old = "2020-01-01T00:00:00Z"
        placeholder["data"]["createdAt"] = old
        placeholder["data"]["generationStartedAt"] = old
        await scene.service.replace_canvas(canvas=canvas, source="internal")

        transport = httpx.ASGITransport(app=scene.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/api/canvas/generation/reconcile")
        body = response.json()
        assert response.status_code == 201, response.text
        assert body["terminalized"] == 0
        assert body["updatedNodeIds"] == []
        assert body["remaining"] == 1
        cards = await _cards(scene)
        assert [card["data"]["status"] for card in cards] == ["generating"], (
            "在途请求的占位卡不许被 reconcile 删掉"
        )
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # 若前面的断言已经发现卡被删（被证伪的那一刀），这里不再等终态，免得
        # finally 的异常盖住真正的断言失败。
        if await _cards(scene):
            await _wait_terminal_cards(scene)

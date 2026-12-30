"""P-486 补牙（test-only）：ASR 三条链的取消收尾，用**真** `Task.cancel()`。

只补测试面缺口，不碰生产码。三条链各一个用例，判据三件：

1. 占位卡真的翻成 `error`（`_fail_placeholder_on_cancel` 的 shielded 写回跑完）；
2. `CancelledError` 继续上抛（取消语义不被收尾吞掉）；
3. 本进程在途认领表清空（`release_placeholder_in_flight` 在 `finally` 里）。

Why 用真 `Task.cancel()`：替身里同步 `raise CancelledError` 测不出"取消发生在 await
途中、写回还要在**已取消的任务**里靠 `asyncio.shield` 完成"这条真实时序。三个执行体
（transcriber / `_run_media_edit`）都换成挂 Event 的真协程，由测试从外部取消。

Why 覆盖三条：`asr_media_kit` / `asr_whisper` / `layer_decompose` 各有一处
`except asyncio.CancelledError`；剔掉任一处，对应用例都会留下 `generating` 僵尸卡。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from canvas.placeholder_lifecycle import in_flight_placeholder_ids
from canvas.service import Canvas
from server.routers import media_edit

SOURCE_NODE_ID = "src-node"
CANCEL_MESSAGE = "请求已取消"
POLL_INTERVAL_SECONDS = 0.01
WAIT_TIMEOUT_SECONDS = 5.0


class _BlockingTranscriber:
    """真挂起：`transcribe` 停在 Event 上，等测试从外部 `task.cancel()`。"""

    name = "blocking-asr"

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def transcribe(self, job: Any) -> Any:
        self.started.set()
        await asyncio.Event().wait()


class _BlockingMediaEdit:
    """`_run_media_edit` 的替身：同样挂在 Event 上等取消。"""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def __call__(self, job: Any) -> Any:
        self.started.set()
        await asyncio.Event().wait()


class _NoQueueEditor:
    """没有 `queue_is_idle` 的执行体替身 ⇒ 孤儿清扫不探队列（同路由测试的口径）。"""

    name = "no-queue"


def _install_no_queue_editor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        media_edit, "resolve_media_editor", lambda *args, **kwargs: _NoQueueEditor()
    )


def _seed_workspace(tmp_path: Path) -> Path:
    """一张带源图的画布；`add_placeholder` 只要求源节点在画布上。"""
    (tmp_path / "media").mkdir(parents=True, exist_ok=True)
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [
                    {
                        "id": SOURCE_NODE_ID,
                        "type": "image",
                        "positions": {"workflow": {"x": 0, "y": 0}},
                        # Why 不留 `data.path`：带资产痕迹的手工画布会被索引层判成
                        # "历史画布"而拒启（`canvas_state.historical`）；源解析只认节点 id。
                        "data": {},
                    }
                ],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return canvas_path


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Canvas:
    # 所有权快照会读"队列根"；指进临时目录，免得真机 `STARDUST_DATA_DIR` 把结果带偏。
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    return Canvas(_seed_workspace(tmp_path))


async def _cards(service: Canvas) -> list[dict[str, Any]]:
    canvas = await service.get_canvas()
    return [
        node
        for node in canvas["nodes"]
        if isinstance(node.get("data"), dict) and "status" in node["data"]
    ]


async def _wait_generating_card(service: Canvas) -> dict[str, Any]:
    """等到恰好一张 `generating` 占位卡——证明建卡已落盘、请求确实在途。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_TIMEOUT_SECONDS
    while loop.time() < deadline:
        cards = await _cards(service)
        if len(cards) == 1 and cards[0]["data"]["status"] == "generating":
            return cards[0]
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
    raise AssertionError(f"占位卡未在 {WAIT_TIMEOUT_SECONDS}s 内进入 generating：{await _cards(service)}")


async def _wait_error_card(service: Canvas) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + WAIT_TIMEOUT_SECONDS
    while loop.time() < deadline:
        cards = await _cards(service)
        if len(cards) == 1 and cards[0]["data"]["status"] == "error":
            return cards[0]
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
    raise AssertionError(f"占位卡未在 {WAIT_TIMEOUT_SECONDS}s 内翻成 error：{await _cards(service)}")


async def _cancel_and_assert(service: Canvas, task: "asyncio.Task[Any]") -> None:
    """取消 → 等任务结束 → 卡翻 error、取消上抛、认领表清空（三个用例共用）。"""
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    card = await _wait_error_card(service)
    assert CANCEL_MESSAGE in card["data"]["errorMessage"], (
        "取消收尾必须写回用户能看懂的原因"
    )
    assert in_flight_placeholder_ids(service) == frozenset(), (
        "取消收尾必须释放本进程认领"
    )


async def test_mediakit取消_卡翻error_取消上抛_认领清空(
    service: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcriber = _BlockingTranscriber()
    monkeypatch.setattr(
        media_edit, "resolve_asr_transcriber", lambda *args, **kwargs: transcriber
    )
    _install_no_queue_editor(monkeypatch)

    task = asyncio.create_task(
        media_edit.asr_media_kit(
            service,
            video_path="media/photo.png",
            audio_path=None,
            language="zh",
            filename="asr",
            source_node_id=SOURCE_NODE_ID,
            record_asset=False,
        )
    )
    await asyncio.wait_for(transcriber.started.wait(), timeout=WAIT_TIMEOUT_SECONDS)

    card = await _wait_generating_card(service)
    assert in_flight_placeholder_ids(service) == frozenset({card["id"]})

    await _cancel_and_assert(service, task)


async def test_whisper取消_卡翻error_取消上抛_认领清空(
    service: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    transcriber = _BlockingTranscriber()
    monkeypatch.setattr(
        media_edit, "resolve_asr_transcriber", lambda *args, **kwargs: transcriber
    )
    _install_no_queue_editor(monkeypatch)

    task = asyncio.create_task(
        media_edit.asr_whisper(
            service,
            video_path="media/photo.png",
            audio_path=None,
            filename="asr",
            source_node_id=SOURCE_NODE_ID,
            record_asset=False,
        )
    )
    await asyncio.wait_for(transcriber.started.wait(), timeout=WAIT_TIMEOUT_SECONDS)

    card = await _wait_generating_card(service)
    assert in_flight_placeholder_ids(service) == frozenset({card["id"]})

    await _cancel_and_assert(service, task)


async def test_图层拆分取消_卡翻error_取消上抛_认领清空(
    service: Canvas, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocking_edit = _BlockingMediaEdit()
    monkeypatch.setattr(media_edit, "_run_media_edit", blocking_edit)
    _install_no_queue_editor(monkeypatch)

    task = asyncio.create_task(
        media_edit.layer_decompose(
            service,
            image_path="media/photo.png",
            prompt="",
            largest_size=None,
            layers=None,
            source_node_id=SOURCE_NODE_ID,
            filename="layers",
        )
    )
    await asyncio.wait_for(blocking_edit.started.wait(), timeout=WAIT_TIMEOUT_SECONDS)

    card = await _wait_generating_card(service)
    assert in_flight_placeholder_ids(service) == frozenset({card["id"]})

    await _cancel_and_assert(service, task)

"""★ 集成用例：重活期间事件循环不僵（A-1 / A-3+A-4 的端到端判据）。

## 断言形状（诚实降级，先说清）

阻塞修复的**绝对延迟**在测试数据规模下测不出区分度（小库 VACUUM、小文件
enroll 都是毫秒级——修与不修都快）。所以本文件的判据是**并发正确性**：

- 重活（归档快照 / 4MB 文件写入+入册）在飞时，并发的轻读（GET /api/canvas）
  **全部必须正常应答**（200）——事件循环被整段占住 + 锁排队时，
  这类读会超时或异常；
- 重活本身也要成功（归档 201 / 写入 200）——证明「拆线程」没有拆坏功能。

**层间分工**：阻塞调用是否跑在 worker 线程由单测钉死（`test_project_archive_threading.py`
断言服务跑在 worker 线程）；本文件的判据是端到端不僵。真实工作区规模下的
延迟手感不在本文件断言范围内。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.integration

CANVAS_URL = "/api/canvas"
ARCHIVE_URL = "/api/projects/archive/prepare-export"
CONTENT_URL = "/api/files/content"


def _seed_two_text_nodes(client: httpx.Client) -> None:
    body = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "t1",
                "type": "text",
                "positions": {"workflow": {"x": 0, "y": 0}},
                "data": {"name": "第一张", "path": ".stardust/texts/a.md"},
            },
            {
                "id": "t2",
                "type": "text",
                "positions": {"workflow": {"x": 300, "y": 0}},
                "data": {"name": "第二张", "path": ".stardust/texts/b.md"},
            },
        ],
        "edges": [],
    }
    # 整份保存要带回版本凭证（扩展要求 #18／#21①）：缺凭证一律拒。
    version = client.get(CANVAS_URL).headers["x-stardust-canvas-version"]
    response = client.post(
        CANVAS_URL, json=body, headers={"x-stardust-canvas-base-version": version}
    )
    assert response.status_code == 201, f"种子画布失败：{response.status_code} {response.text}"


def _start_concurrent_reads(
    server, count: int
) -> tuple[list[tuple[int, float]], threading.Event, list[threading.Thread]]:
    """起 N 条持续打 GET /api/canvas 的读线程，记录 (状态码, 延迟秒)。"""
    results: list[tuple[int, float]] = []
    stop = threading.Event()

    def loop() -> None:
        with httpx.Client(base_url=server.base_url, timeout=30.0) as client:
            while not stop.is_set():
                started = time.monotonic()
                try:
                    response = client.get(CANVAS_URL)
                    results.append((response.status_code, time.monotonic() - started))
                except Exception:  # noqa: BLE001
                    # 瞬时连接异常（keep-alive 被服务端主动断开等客户端侧竞态）
                    # 不能据此断定服务端僵住——重试一次再判；重试仍败才记 0 码。
                    time.sleep(0.05)
                    try:
                        response = client.get(CANVAS_URL)
                        results.append((response.status_code, time.monotonic() - started))
                    except Exception:  # noqa: BLE001 — 两次都败，真异常，记 0 码
                        results.append((0, time.monotonic() - started))

    threads = [threading.Thread(target=loop, daemon=True) for _ in range(count)]
    for thread in threads:
        thread.start()
    return results, stop, threads


def _stop_and_join(stop: threading.Event, threads: list[threading.Thread]) -> None:
    stop.set()
    for thread in threads:
        thread.join(timeout=10)


def test_归档在飞_并发读全部正常应答(server_factory, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace)

    with server.client() as client:
        _seed_two_text_nodes(client)

    results, stop, threads = _start_concurrent_reads(server, count=3)

    with httpx.Client(base_url=server.base_url, timeout=60.0) as client:
        archive = client.post(ARCHIVE_URL, json={"dir": str(workspace)})

    _stop_and_join(stop, threads)

    assert archive.status_code == 201, f"归档失败：{archive.status_code} {archive.text[:200]}"
    assert results, "并发读一条都没跑成（基建问题）"
    bad = [entry for entry in results if entry[0] != 200]
    assert bad == [], f"归档在飞时出现异常应答/超时（A-1 回归）：{bad[:5]!r}"
    slowest = max(latency for _, latency in results)
    assert slowest < 15.0, f"单次读延迟 {slowest:.1f}s——事件循环疑似被占住"


def test_大文件写入入册在飞_并发读全部正常应答(server_factory, tmp_path: Path) -> None:
    """4MB 内容写入（含入册：哈希+写库）期间，并发读不许出事（A-3/A-4 回归）。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace)

    with server.client() as client:
        _seed_two_text_nodes(client)

    results, stop, threads = _start_concurrent_reads(server, count=3)

    big_content = "长" * (4 * 1024 * 1024)  # 4M 个 CJK 字符（UTF-8 下 ≈12MB 字节）
    with httpx.Client(base_url=server.base_url, timeout=120.0) as client:
        written = client.put(
            CONTENT_URL,
            json={"path": "notes/big.md", "content": big_content, "unique": True},
        )

    _stop_and_join(stop, threads)

    assert written.status_code in (200, 201), (
        f"大文件写入失败：{written.status_code} {written.text[:200]}"
    )
    assert results, "并发读一条都没跑成（基建问题）"
    bad = [entry for entry in results if entry[0] != 200]
    assert bad == [], f"入册在飞时出现异常应答/超时（A-3/A-4 回归）：{bad[:5]!r}"

"""项目元数据 `.project.json` 的并发写（单元层欠账 U4/P1）。

现状（2026-10-21）：`_write_project_meta` 的临时名已带唯一段，同一进程内多线程
并发写同一项目不再撞同一个临时文件；本件按普通用例钉行为（原 strict xfail 已摘）。
"""

from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from server.projects import PROJECT_META_FILE_NAME, _write_project_meta

WRITER_COUNT = 8


def test_并发写项目元数据_不抛错且最终JSON完整(tmp_path: Path) -> None:
    barrier = threading.Barrier(WRITER_COUNT)
    errors: list[BaseException] = []

    def writer(value: int) -> None:
        try:
            barrier.wait(timeout=10)
            _write_project_meta(tmp_path, value)
        except BaseException as error:  # noqa: BLE001 —— 收集后统一断言
            errors.append(error)

    with ThreadPoolExecutor(max_workers=WRITER_COUNT) as pool:
        list(pool.map(writer, range(WRITER_COUNT)))

    assert errors == [], f"并发写抛错：{[type(e).__name__ for e in errors]!r}"
    meta_path = tmp_path / PROJECT_META_FILE_NAME
    payload = json.loads(meta_path.read_text(encoding="utf-8"))
    assert payload["createdAt"] in range(WRITER_COUNT), (
        f"最终值不是任一次写入：{payload!r}"
    )
    leftovers = list(tmp_path.glob(f"{PROJECT_META_FILE_NAME}.tmp-*"))
    assert leftovers == [], f"原子写残留临时文件：{leftovers!r}"

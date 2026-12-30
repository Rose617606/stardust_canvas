"""结果缓存（`generation_cache` / `generation_cache_runs`）的落盘契约。

## 落盘形状

- 库文件：`<ws>/.stardust/generation-cache.sqlite`（单独一只库，不并进 `index.sqlite`）
- 两张表 ＋ 两条索引：建表 DDL 见 `canvas/generation_result_cache.py` 的 `_SCHEMA_SQL`
- TTL：7 天（`CACHE_TTL_MS`）
- 命中：过期先删、再校验产物、`hit_count + 1`
- 写入：UPSERT，产物不在就不写
- 裁剪：过期 / 超 `MAX_CACHE_ROWS` 行 / runs 超 `MAX_CACHE_RUN_ROWS` 行

## 两处有意保留的取舍

1. **`cache_key` ＝ 任务号**：A4 查询按任务号找结果 ⇒ 本仓把任务号直接当键。
   「请求摘要 → 缓存行」的映射要等提交口接缓存时才有对端，本件不伪造摘要。
2. **产物路径允许工作区内绝对路径**：产物路径校验在本仓放宽为「落在工作区里」的
   绝对路径也放行；引擎的成功回表给的就是绝对路径，越界照样判不命中。

## 本文件固定的判据

建表（两表 ＋ 两条索引，逐列形状）／附结果（十一个字段）／命中（`hit_count` 自增）／
过期不命中（读时删行）／产物不在不命中（读时删行）／UPSERT 保留 `created_at` 与
`hit_count`（`ON CONFLICT` 只更新六格）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from canvas.generation_result_cache import (
    CACHE_TTL_MS,
    GENERATION_CACHE_FILENAME,
    MAX_CACHE_ROWS,
    GenerationResultCache,
)

TASK_ID = "p-7c1f2a"

# `PRAGMA table_info` 的四元组：(列名, 类型, notnull, pk)——顺序即 DDL 的书写顺序。
GENERATION_CACHE_COLUMNS = (
    ("cache_key", "TEXT", 0, 1),  # TEXT PRIMARY KEY：pk=1，且**不是** NOT NULL
    ("kind", "TEXT", 1, 0),
    ("source", "TEXT", 1, 0),
    ("media_type", "TEXT", 1, 0),
    ("status", "TEXT", 1, 0),
    ("request_json", "TEXT", 1, 0),
    ("response_json", "TEXT", 1, 0),
    ("created_at", "INTEGER", 1, 0),
    ("updated_at", "INTEGER", 1, 0),
    ("expires_at", "INTEGER", 0, 0),
    ("hit_count", "INTEGER", 1, 0),
)

GENERATION_CACHE_RUN_COLUMNS = (
    ("run_id", "TEXT", 0, 1),
    ("cache_key", "TEXT", 1, 0),
    ("synthetic", "INTEGER", 1, 0),
    ("recorded", "INTEGER", 1, 0),
    ("source", "TEXT", 0, 0),
    ("request_json", "TEXT", 0, 0),
    ("source_node_id", "TEXT", 0, 0),
    ("placeholder_id", "TEXT", 0, 0),
    ("created_at", "INTEGER", 1, 0),
    ("updated_at", "INTEGER", 1, 0),
)


class _Clock:
    """可拨的毫秒时钟：TTL 判据要确定，时间由测试拨动。"""

    def __init__(self, now: int = 1_700_000_000_000) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


@pytest.fixture
def clock() -> _Clock:
    return _Clock()


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    return workspace


@pytest.fixture
def output_file(workspace: Path) -> Path:
    """一份真产物：`<ws>/output_files/comfyui/<task>/<digest>/out.png`。"""
    path = workspace / "output_files" / "comfyui" / TASK_ID / "0123456789ab" / "out.png"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"png")
    return path


def success_response(output_file: Path) -> dict[str, Any]:
    """A4 成功体的两格（`result` ＋ `asset`），与路由交给缓存的形状一致。"""
    text = str(output_file)
    return {
        "result": {"ok": True, "prompt_id": TASK_ID, "outputs": [text]},
        "asset": {"path": text, "paths": [text]},
    }


def attach(cache: GenerationResultCache, output_file: Path, **overrides: Any) -> bool:
    """一条合契约形状的写入（11 个字段里由调用方覆盖的都是可选）。"""
    fields: dict[str, Any] = {
        "cache_key": TASK_ID,
        "kind": "generate",
        "source": "unknown",
        "media_type": "image",
        "status": "succeeded",
        "request": {},
        "response": success_response(output_file),
    }
    fields.update(overrides)
    return cache.attach(**fields)


def read_rows(cache_path: str) -> list[sqlite3.Row]:
    """另开一条只读连接看盘面（被测连接不对外递，测试走文件）。

    库文件不存在 ⇒ 空表：「产物不在就不写」是**开库之前**
    早退的，所以那一格连库文件都不会建。
    """
    if not Path(cache_path).is_file():
        return []
    connection = sqlite3.connect(cache_path)
    connection.row_factory = sqlite3.Row
    try:
        return list(connection.execute("SELECT * FROM generation_cache"))
    finally:
        connection.close()


# ── 一、建表：路径 / 两表 / 两条索引 / 逐列形状 / pragma ──────────────


def test_库落在_工作区_stardust_下_并且是单独的库(workspace: Path, output_file: Path) -> None:
    """库文件是 `<ws>/.stardust/generation-cache.sqlite`。

    ★ 这批表是**另一批库**：不许并进 `index.sqlite`、不许并进画布文件。
    """
    cache = GenerationResultCache(workspace)
    attach(cache, output_file)
    expected = workspace / ".stardust" / GENERATION_CACHE_FILENAME
    assert Path(cache.cache_path) == expected
    assert expected.is_file()


def test_两表与两条索引_逐列固定(workspace: Path, output_file: Path) -> None:
    """两表 ＆ 两条索引，逐列形状见 `GENERATION_CACHE_COLUMNS` 与
    `GENERATION_CACHE_RUN_COLUMNS`。

    ★ 列顺序即建表 DDL 的书写顺序（`PRAGMA table_info` 按书写顺序返回）。
    """
    cache = GenerationResultCache(workspace)
    attach(cache, output_file)
    connection = sqlite3.connect(cache.cache_path)
    try:
        generation_columns = tuple(
            (row[1], (row[2] or "").upper(), int(row[3]), int(row[5]))
            for row in connection.execute("PRAGMA table_info(generation_cache)")
        )
        run_columns = tuple(
            (row[1], (row[2] or "").upper(), int(row[3]), int(row[5]))
            for row in connection.execute("PRAGMA table_info(generation_cache_runs)")
        )
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            )
        }
    finally:
        connection.close()
    assert generation_columns == GENERATION_CACHE_COLUMNS
    assert run_columns == GENERATION_CACHE_RUN_COLUMNS
    assert "idx_generation_cache_kind_updated" in indexes
    assert "idx_generation_cache_runs_cache_key" in indexes


def test_开库照本仓规矩_WAL_busy_timeout_foreign_keys_锁(
    workspace: Path, output_file: Path
) -> None:
    """本仓 SQLite 规矩（`vault_store/store.py` 的 `PRAGMA_STATEMENTS` 那一族）：
    WAL（库级，另开连接也读得到）＋ `busy_timeout=5000` ＋ `foreign_keys=ON`（连接级）。
    """
    cache = GenerationResultCache(workspace)
    attach(cache, output_file)
    connection = sqlite3.connect(cache.cache_path)
    try:
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
    finally:
        connection.close()
    assert journal_mode.lower() == "wal"
    # 连接级 pragma 只能在被测连接上读（另开的连接有它自己的缺省值）。
    assert cache._connection is not None
    assert cache._connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    assert cache._connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


# ── 二、附结果：十一个字段逐格 ─────────────────────────────────────


def test_成功附结果_十一个字段逐格(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """写入行的取值：`status='succeeded'`、`created_at=updated_at=now`、
    `expires_at=now+7d`、`hit_count=0`。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    assert attach(cache, output_file) is True
    rows = read_rows(cache.cache_path)
    assert len(rows) == 1
    row = rows[0]
    assert row["cache_key"] == TASK_ID
    assert row["kind"] == "generate"
    assert row["source"] == "unknown"
    assert row["media_type"] == "image"
    assert row["status"] == "succeeded"
    assert json.loads(row["request_json"]) == {}
    assert json.loads(row["response_json"]) == success_response(output_file)
    assert row["created_at"] == clock.now
    assert row["updated_at"] == clock.now
    assert row["expires_at"] == clock.now + CACHE_TTL_MS
    assert row["hit_count"] == 0


def test_产物不在_不写行(workspace: Path) -> None:
    """落点不在的"成功"不许进缓存：写入前先校验产物存在，不在就回 `False`、不落行。
    """
    missing = workspace / "output_files" / "comfyui" / TASK_ID / "0123456789ab" / "out.png"
    cache = GenerationResultCache(workspace)
    assert attach(cache, missing) is False
    assert read_rows(cache.cache_path) == []


def test_同键重写_UPSERT_保留_created_at_与_hit_count(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """`ON CONFLICT(cache_key) DO UPDATE` 只更六格：
    `created_at` 与 `hit_count` **不动**，`updated_at` / `expires_at` 跟着新写入走。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    attach(cache, output_file)
    first = read_rows(cache.cache_path)[0]
    cache.lookup(TASK_ID)  # hit_count → 1
    clock.now += 60_000
    new_file = output_file.with_name("out-2.png")
    new_file.write_bytes(b"png2")
    assert attach(cache, new_file) is True
    second = read_rows(cache.cache_path)[0]
    assert second["created_at"] == first["created_at"]
    assert second["hit_count"] == 1
    assert second["updated_at"] == clock.now
    assert second["expires_at"] == clock.now + CACHE_TTL_MS
    assert json.loads(second["response_json"])["result"]["outputs"] == [str(new_file)]


# ── 三、命中：`hit_count + 1` ──────────────────────────────────────


def test_命中返回响应体_并自增_hit_count(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """命中时执行 `UPDATE … hit_count = hit_count + 1, updated_at = ?`，并回响应体。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    attach(cache, output_file)
    clock.now += 1_000
    assert cache.lookup(TASK_ID) == success_response(output_file)
    row = read_rows(cache.cache_path)[0]
    assert row["hit_count"] == 1
    assert row["updated_at"] == clock.now
    assert cache.lookup("no-such-task") is None


# ── 四、过期不命中：读时删行 ───────────────────────────────────────


def test_过期不命中_并且当场删行(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """过期判据：`expires_at` 非空且已早于当前时刻 ⇒ 当场删行、回 `None`。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    attach(cache, output_file)
    clock.now += CACHE_TTL_MS + 1
    assert cache.lookup(TASK_ID) is None
    assert read_rows(cache.cache_path) == []


def test_过期判断是严格小于_边界那一刻仍命中(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """判据是 `expires_at` 严格小于当前时刻（不是 `<=`）——边界那一刻仍算命中。"""
    cache = GenerationResultCache(workspace, clock=clock)
    attach(cache, output_file)
    clock.now += CACHE_TTL_MS
    assert cache.lookup(TASK_ID) is not None


# ── 五、产物不在：命中前先校验，不在了删行 ─────────────────────────


def test_产物被删_不命中_并且删行(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """命中前先校验：响应不成形状或产物不在 ⇒ 当场删行、回 `None`。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    attach(cache, output_file)
    output_file.unlink()
    assert cache.lookup(TASK_ID) is None
    assert read_rows(cache.cache_path) == []


def test_越界路径不命中(workspace: Path, tmp_path: Path) -> None:
    """产物路径必须落在工作区里——工作区外的绝对路径不许当"产物在"。
    """
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"png")
    cache = GenerationResultCache(workspace)
    assert attach(cache, outside) is False
    assert read_rows(cache.cache_path) == []


# ── 五b、坏响应：解析不出对象 ⇒ 当场删行 ─────────────────────────


def test_坏响应_不命中_并且删行(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """`response_json` 解析不出对象（这里是非法 JSON `{bad`）⇒ 与产物缺失同一条口径：
    当场删行、回 `None`。

    行未过期（`expires_at` 还在将来）⇒ 这一步走的必然是 `lookup` 里
    「`_parse_response` 回 `None` ⇒ `_delete` ⇒ 回 `None`」那一支，不是过期分支。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    assert attach(cache, output_file) is True  # 先落一行合法的：expires_at = now + TTL，未过期
    connection = sqlite3.connect(cache.cache_path)
    try:
        connection.execute(
            "UPDATE generation_cache SET response_json = ? WHERE cache_key = ?",
            ("{bad", TASK_ID),
        )
        connection.commit()
    finally:
        connection.close()
    assert cache.lookup(TASK_ID) is None
    assert read_rows(cache.cache_path) == []


# ── 六、裁剪：过期行与超 1000 行 ──────────────────────────────────


def test_写入时裁剪过期行与超额行(
    workspace: Path, output_file: Path, clock: _Clock
) -> None:
    """裁剪：先删过期行，再按 `updated_at` 只留最新 `MAX_CACHE_ROWS` 行。
    """
    cache = GenerationResultCache(workspace, clock=clock)
    attach(cache, output_file)
    # 直接塞一条过期行 ＋ MAX_CACHE_ROWS 条"更老"的行，再写一次触发 prune。
    expired = output_file.with_name("expired.png")
    expired.write_bytes(b"png")
    connection = sqlite3.connect(cache.cache_path)
    try:
        connection.execute(
            "INSERT INTO generation_cache (cache_key, kind, source, media_type, status,"
            " request_json, response_json, created_at, updated_at, expires_at, hit_count)"
            " VALUES (?, 'generate', 'unknown', 'image', 'succeeded', '{}', ?, 1, 1, ?, 0)",
            (
                "expired-task",
                json.dumps(success_response(expired)),
                clock.now - 1,
            ),
        )
        for index in range(MAX_CACHE_ROWS):
            connection.execute(
                "INSERT INTO generation_cache (cache_key, kind, source, media_type, status,"
                " request_json, response_json, created_at, updated_at, expires_at, hit_count)"
                " VALUES (?, 'generate', 'unknown', 'image', 'succeeded', '{}', ?, 1, 1, ?, 0)",
                (
                    f"bulk-{index}",
                    json.dumps(success_response(output_file)),
                    clock.now + CACHE_TTL_MS,
                ),
            )
        connection.commit()
    finally:
        connection.close()
    attach(cache, output_file)
    rows = read_rows(cache.cache_path)
    assert len(rows) == MAX_CACHE_ROWS
    assert [row["cache_key"] for row in rows if row["cache_key"] == "expired-task"] == []
    assert [row["cache_key"] for row in rows if row["cache_key"] == TASK_ID] == [TASK_ID]

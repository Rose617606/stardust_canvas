"""`canvas/mention_search.py` 单测：打分形状、gitignore 判定与搜索服务行为。

打分与忽略判定的期望值按行为断言写在本文件（子序列形状、多行/空行/父链规则）；
搜索服务部分钉空查询排序、命中得分字段、缓存 TTL/LRU、截断与线程归属。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import canvas.mention_search as module
from canvas.mention_search import (
    CACHE_TTL_MS,
    GitIgnoreMatcher,
    MAX_CACHE_ENTRIES,
    MentionSearch,
    score_match,
    subsequence_score,
    to_posix,
)


def _touch(path: Path, mtime_seconds: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(path.name, encoding="utf-8")
    os.utime(path, (mtime_seconds, mtime_seconds))


# ── 打分：形状与单调性 ─────────────────────────────────────────────────


def test_score_match_shapes() -> None:
    """命中得分是非负整数；完整命中高于前缀命中，前缀命中高于无命中。"""
    exact = score_match("alpha.png", "alpha")
    prefix = score_match("alpha.png", "alp")
    missing = score_match("alpha.png", "zzz")
    assert exact > prefix > missing
    assert missing == 0
    assert isinstance(exact, int)


def test_subsequence_score_shapes() -> None:
    # 空查询 / 查询比目标长 / 没匹配 → 0。
    assert subsequence_score("abc", "") == 0
    assert subsequence_score("ab", "abc") == 0
    assert subsequence_score("abc", "xyz") == 0


# ── gitignore 判定 ─────────────────────────────────────────────────────


def test_gitignore_glob_and_directory_rules() -> None:
    matcher = GitIgnoreMatcher().add("*.log\n/dist\nnode_modules/")
    assert matcher.ignores("a.log")
    assert matcher.ignores("dist") and matcher.ignores("dist/x")
    assert not matcher.ignores("sub/dist")
    assert matcher.ignores("node_modules/pkg/index.js")
    assert not matcher.ignores("src/app.py")


def test_gitignore_multi_line_and_empty() -> None:
    matcher = GitIgnoreMatcher().add("*.log\n\n# comment\n/dist\n")
    assert matcher.ignores("a.log")
    assert matcher.ignores("dist") and matcher.ignores("dist/x")
    assert not matcher.ignores("sub/dist")


def test_gitignore_parent_ignored_not_reincludeable() -> None:
    """`_t` 的父链先判：被忽略的父目录下，`!` 取不回来。"""
    matcher = GitIgnoreMatcher().add("dir/\n!dir/keep.txt")
    assert matcher.ignores("dir/keep.txt")
    assert matcher.ignores("dir/other.txt")


# ── 搜索服务行为 ──────────────────────────────────────────────


@pytest.fixture
def search_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    _touch(ws / "alpha.png", 100)
    _touch(ws / "beta.png", 300)
    _touch(ws / "sub" / "gamma.md", 200)
    _touch(ws / "sub" / "delta.md", 400)
    _touch(ws / "node_modules" / "skip.png", 900)  # ALWAYS_EXCLUDED_DIRS
    _touch(ws / ".stardust" / "x.png", 900)  # 名册排除表
    _touch(ws / "hidden.log", 500)
    return ws


def test_search_empty_query_orders_by_mtime_desc(search_workspace: Path) -> None:
    import asyncio

    service = MentionSearch()
    result = asyncio.run(service.search(str(search_workspace), "", 50))
    assert result["truncated"] is False
    assert [item["path"] for item in result["items"]] == [
        "hidden.log",
        "sub/delta.md",
        "beta.png",
        "sub/gamma.md",
        "alpha.png",
    ]
    first = result["items"][0]
    assert first["name"] == "hidden.log"
    assert first["kind"] == "other"  # .log 不在 MEDIA_EXTENSIONS → detectFileType "file" → other
    assert first["mtimeMs"] == 500000  # floor(stat.mtimeMs)
    gamma = [item for item in result["items"] if item["path"] == "sub/gamma.md"][0]
    assert gamma["kind"] == "text"
    assert "score" not in gamma  # 空查询不带 score


def test_search_scored_query_with_score_field(search_workspace: Path) -> None:
    import asyncio

    service = MentionSearch()
    result = asyncio.run(service.search(str(search_workspace), "gam", 50))
    assert [item["path"] for item in result["items"]] == ["sub/gamma.md"]
    item = result["items"][0]
    assert item["score"] == 72  # score_match("sub/gamma.md", "gam") 的参考得分
    assert item["mtimeMs"] == 200000


async def test_空查询_mtime探测不阻塞事件循环(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """循环里的逐条 stat 必须整批挪线程（`_search_entry` 空查询分支）。

    Why 用"事件循环是否还在推进"当判据：同步替身阻塞时，直调版本在整个循环期间
    停摆，但对调用方照样返回成功——只有旁观协程看得见区别。
    改坏了怎么红：把那一次 `asyncio.to_thread` 撤回成循环里直调 ⇒ 执行线程 ==
    事件循环线程，且 ticks 不会累积。
    """
    import asyncio
    import threading
    import time

    workspace = tmp_path / "workspace"
    files: list[dict[str, str]] = []
    for index in range(6):
        path = workspace / f"f{index}.png"
        _touch(path, index + 1)
        files.append({"name": path.name, "path": path.name})

    real_stat_or_none = module._stat_or_none
    stat_threads: list[int] = []

    def blocking_stat(path: str) -> os.stat_result | None:
        stat_threads.append(threading.get_ident())
        time.sleep(0.02)
        return real_stat_or_none(path)

    monkeypatch.setattr(module, "_stat_or_none", blocking_stat)
    entry = {
        "scannedAt": 0,
        "files": files,
        "root": str(workspace),
        "truncated": False,
    }
    ticks = 0

    async def ticker() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker_task = asyncio.create_task(ticker())
    await asyncio.sleep(0)  # 让 ticker 先起来，直调版本的 ticks 才会是 0 而不是"没轮到"
    try:
        await MentionSearch()._search_entry(entry, "", 50, True)
    finally:
        ticker_task.cancel()

    assert stat_threads, "_stat_or_none 没被调到"
    assert all(thread != threading.get_ident() for thread in stat_threads), (
        "空查询的 mtime 探测跑在事件循环线程上——循环 I/O 没有整批 to_thread"
    )
    assert ticks >= 3, "空查询的 mtime 探测期间事件循环停摆了——循环 I/O 没有整批 to_thread"


def test_search_limit_caps_results(search_workspace: Path) -> None:
    import asyncio

    service = MentionSearch()
    result = asyncio.run(service.search(str(search_workspace), "", 2))
    assert len(result["items"]) == 2


def test_search_cache_hit_does_not_rescan(search_workspace: Path) -> None:
    """缓存命中（TTL 内）不重新遍历目录：删掉文件后 30s 内仍是旧结果。"""
    import asyncio

    service = MentionSearch()
    first = asyncio.run(service.search(str(search_workspace), "", 50))
    assert len(first["items"]) == 5
    (search_workspace / "alpha.png").unlink()
    second = asyncio.run(service.search(str(search_workspace), "", 50))
    assert len(second["items"]) == 5  # 缓存里的旧条目


def test_search_cache_ttl_expiry_and_lru_eviction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ws = tmp_path / "workspace"
    _touch(ws / "a.png", 1)
    service = MentionSearch()
    fake_time = {"now": 1_000_000}
    monkeypatch.setattr(module, "_now_ms", lambda: fake_time["now"])

    # TTL 过期 → 重建缓存（删掉的文件会消失）。
    first = asyncio.run(service.search(str(ws), "", 50))
    assert len(first["items"]) == 1
    (ws / "a.png").unlink()
    fake_time["now"] += CACHE_TTL_MS + 1
    second = asyncio.run(service.search(str(ws), "", 50))
    assert len(second["items"]) == 0

    # LRU：满员后淘汰最旧**插入**的键。
    for index in range(MAX_CACHE_ENTRIES + 1):
        other = tmp_path / f"ws{index}"
        _touch(other / "x.png", 1)
        asyncio.run(service.search(str(other), "", 50))
    assert str(ws) not in service.cache  # 最旧插入的被淘汰
    assert len(service.cache) == MAX_CACHE_ENTRIES


def test_search_truncation_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    ws = tmp_path / "workspace"
    _touch(ws / "a.png", 1)
    _touch(ws / "b.png", 2)
    monkeypatch.setattr(module, "MAX_FILES", 1)
    service = MentionSearch()
    result = asyncio.run(service.search(str(ws), "", 50))
    assert result["truncated"] is True
    assert len(result["items"]) <= 1


def test_search_deep_dir_truncates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    ws = tmp_path / "workspace"
    _touch(ws / "level1" / "level2" / "level3" / "a.png", 1)
    monkeypatch.setattr(module, "MAX_DEPTH", 2)
    service = MentionSearch()
    result = asyncio.run(service.search(str(ws), "", 50))
    assert result["truncated"] is True
    assert result["items"] == []  # a.png 在深度 3 之下，越界不列


def test_to_posix_identity() -> None:
    assert to_posix(r"a\b") == "a/b"
    assert to_posix("a/b") == "a/b"

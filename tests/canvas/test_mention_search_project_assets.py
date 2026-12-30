r"""M4 · `MentionSearch` 工程资产三件（`searchProjectAssets` /
`invalidateProjectAssets` / `projectAssetCache`）的契约测试：直接调用
service 的公开方法，断言返回形状、排序、上限、缓存与失效行为。

覆盖范围：目录遍历的形状与排序、查询打分、limit 封顶、缓存 TTL 与失效、
中止信号；每个用例从独立的临时工作区开始。

行为判据：

- 遍历对象 = `<workspace>/.stardust/project-assets/`（内部存储的
  `project-assets` 子目录）；目录不存在 → **空 entry**（`{items: [], truncated: false}`），
  不是报错。
- 目录不是目录 / 是符号链接 → 空 entry。
- 条目过滤：非普通文件（`Dirent.isFile()`，不跟符号链接）与 `.tmp-relink`
  结尾的跳过。
- **空查询按 mtime 降序**（stat 失败按 0）再按 `path` 平序；
  有查询按 score 降序 + `path` 平序，**对 `name` 打分**
  （`matchRelativePath=false`，目录段不参与）。
- `cappedLimit = max(1, min(limit || DEFAULT_LIMIT, MAX_LIMIT))`。
- 缓存：TTL 30s、最多 8 条、键 = `path.resolve(workspace)`；
  `invalidateProjectAssets` 删的正是这个键。
- 与普通搜索**两个缓存**：project 搜索挤不掉 file 搜索条目。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import pytest

from canvas.mention_search import (
    DEFAULT_LIMIT,
    MAX_CACHE_ENTRIES,
    MAX_LIMIT,
    MentionSearch,
)

ANCHOR_DIR_NAME = ".stardust/project-assets"


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _anchor_dir(workspace: Path) -> Path:
    return workspace / ".stardust" / "project-assets"


def _put_anchor(workspace: Path, name: str, content: bytes = b"x") -> Path:
    target = _anchor_dir(workspace) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    return target


def _set_mtime_ms(path: Path, mtime_ms: int) -> None:
    atime_ns = os.stat(path).st_atime_ns
    os.utime(path, ns=(atime_ns, mtime_ms * 1_000_000))


async def _search(
    service: MentionSearch,
    workspace: Path,
    query: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    return await service.search_project_assets(
        str(workspace), query, limit, is_aborted=None
    )


# ── 目录遍历（search_project_assets）──────────────────────────────────────


async def test_目录不存在_空_entry(workspace: Path) -> None:
    result = await _search(MentionSearch(), workspace)
    assert result == {"items": [], "truncated": False}


async def test_目录是普通文件_空_entry(workspace: Path) -> None:
    workspace.joinpath(".stardust").mkdir()
    (workspace / ".stardust" / "project-assets").write_bytes(b"not a dir")
    result = await _search(MentionSearch(), workspace)
    assert result == {"items": [], "truncated": False}


async def test_目录是符号链接_空_entry(workspace: Path, tmp_path: Path) -> None:
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    workspace.joinpath(".stardust").mkdir()
    link = workspace / ".stardust" / "project-assets"
    try:
        os.symlink(real_dir, link)
    except OSError:
        pytest.skip("本机建不了符号链接（需要特权）")
    result = await _search(MentionSearch(), workspace)
    assert result == {"items": [], "truncated": False}


async def test_目录为空_空_entry(workspace: Path) -> None:
    _anchor_dir(workspace).mkdir(parents=True)
    result = await _search(MentionSearch(), workspace)
    assert result == {"items": [], "truncated": False}


async def test_tmp_relink_后缀跳过(workspace: Path) -> None:
    _put_anchor(workspace, "photo.png")
    _put_anchor(workspace, "photo.png.tmp-relink")
    result = await _search(MentionSearch(), workspace)
    assert [item["name"] for item in result["items"]] == ["photo.png"]


async def test_子目录条目不进_只普通文件(workspace: Path) -> None:
    _put_anchor(workspace, "photo.png")
    (_anchor_dir(workspace) / "subdir").mkdir()
    result = await _search(MentionSearch(), workspace)
    assert [item["name"] for item in result["items"]] == ["photo.png"]


# ── 排序与形状（search_project_assets）──────────────────────────────────


async def test_空查询_mtime_降序_path_平序(workspace: Path) -> None:
    _put_anchor(workspace, "a.png")
    _put_anchor(workspace, "b.png")
    _set_mtime_ms(_anchor_dir(workspace) / "a.png", 1000)
    _set_mtime_ms(_anchor_dir(workspace) / "b.png", 2000)
    result = await _search(MentionSearch(), workspace)
    assert [item["name"] for item in result["items"]] == ["b.png", "a.png"]
    item = result["items"][0]
    assert item["path"] == f"{ANCHOR_DIR_NAME}/b.png"
    assert item["mtimeMs"] == 2000
    assert "score" not in item


async def test_有查询_对_name_打分(workspace: Path) -> None:
    _put_anchor(workspace, "alpha.png")
    _put_anchor(workspace, "bravo.png")
    result = await _search(MentionSearch(), workspace, query="alph")
    assert [item["name"] for item in result["items"]] == ["alpha.png"]
    assert "score" in result["items"][0]
    # 查询串是路径段（`.stardust` / `project-assets`）——**不命中**（matchRelativePath=false）
    result2 = await _search(MentionSearch(), workspace, query="project-assets")
    assert result2["items"] == []


async def test_kind_来自扩展名(workspace: Path) -> None:
    _put_anchor(workspace, "pic.png")
    _put_anchor(workspace, "notes.txt")
    result = await _search(MentionSearch(), workspace)
    kinds = {item["name"]: item["kind"] for item in result["items"]}
    assert kinds == {"pic.png": "image", "notes.txt": "text"}


async def test_limit_封顶与下限(workspace: Path) -> None:
    for index in range(120):
        _put_anchor(workspace, f"f{index:03d}.png")
        _set_mtime_ms(_anchor_dir(workspace) / f"f{index:03d}.png", 1000 + index)
    result = await _search(MentionSearch(), workspace)
    assert len(result["items"]) == DEFAULT_LIMIT  # limit 缺席 → 50，120 个文件 → 前 50
    result = await _search(MentionSearch(), workspace, limit=7)
    assert len(result["items"]) == 7
    result = await _search(MentionSearch(), workspace, limit=1000)
    assert len(result["items"]) == MAX_LIMIT
    result = await _search(MentionSearch(), workspace, limit=0)
    # 0 是 falsy → DEFAULT_LIMIT（`limit || DEFAULT_LIMIT`）
    assert len(result["items"]) == DEFAULT_LIMIT
    result = await _search(MentionSearch(), workspace, limit=-5)
    # max(1, min(-5, 100)) = 1
    assert len(result["items"]) == 1


async def test_truncated_恒为_false(workspace: Path) -> None:
    _put_anchor(workspace, "a.png")
    result = await _search(MentionSearch(), workspace)
    assert result["truncated"] is False


# ── 缓存与失效（TTL、容量、键规范化）────────────────────────────────────────────


async def test_缓存_TTL内不重扫(workspace: Path) -> None:
    service = MentionSearch()
    _put_anchor(workspace, "one.png")
    await _search(service, workspace)
    _put_anchor(workspace, "two.png")
    result = await _search(service, workspace)
    assert [item["name"] for item in result["items"]] == ["one.png"]


async def test_invalidate_后重扫(workspace: Path) -> None:
    service = MentionSearch()
    _put_anchor(workspace, "one.png")
    await _search(service, workspace)
    _put_anchor(workspace, "two.png")
    service.invalidate_project_assets(str(workspace))
    result = await _search(service, workspace)
    assert sorted(item["name"] for item in result["items"]) == ["one.png", "two.png"]


async def test_invalidate_不同拼法同目录_也删得掉(workspace: Path) -> None:
    # 键 = path.resolve(workspace)——换一种拼法（带 . 段）也命中同一个键
    service = MentionSearch()
    _put_anchor(workspace, "one.png")
    await _search(service, workspace)
    service.invalidate_project_assets(str(workspace / "."))
    _put_anchor(workspace, "two.png")
    result = await _search(service, workspace)
    assert len(result["items"]) == 2


async def test_project_缓存与普通缓存互不挤占(workspace: Path) -> None:
    service = MentionSearch()
    _put_anchor(workspace, "anchored.png")
    await _search(service, workspace)
    # 普通搜索的缓存是另一张表
    await service.search(str(workspace), "anchored", None, None)
    assert service.project_asset_cache
    assert service.cache
    service.invalidate_project_assets(str(workspace))
    assert not service.project_asset_cache
    # 普通缓存在失效后仍在
    assert service.cache


async def test_缓存最多八条_淘汰最旧插入(workspace: Path, tmp_path: Path) -> None:
    service = MentionSearch()
    keys: list[str] = []
    for index in range(MAX_CACHE_ENTRIES + 2):
        ws = tmp_path / f"ws{index}"
        ws.mkdir()
        _put_anchor(ws, "a.png")
        await _search(service, ws)
        keys.append(os.path.abspath(ws))
    assert len(service.project_asset_cache) == MAX_CACHE_ENTRIES
    # 淘汰最旧**插入**的键
    assert keys[0] not in service.project_asset_cache
    assert keys[2] in service.project_asset_cache


async def test_中止信号_空_entry(workspace: Path) -> None:
    _put_anchor(workspace, "a.png")

    async def aborted() -> bool:
        return True

    service = MentionSearch()
    result = await service.search_project_assets(
        str(workspace), "", None, is_aborted=aborted
    )
    assert result == {"items": [], "truncated": False}

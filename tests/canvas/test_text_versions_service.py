"""文本版本服务（`TextVersion`）的单测——正常 + 边界 + 异常。

本层钉**服务行为**：行表读写、CAS 落盘与去重、基线回填、保留策略，以及
恢复/物化在磁盘上的效果——每个断言的"改坏了会怎么红"写在用例 docstring
里，改坏时按那一句就能定位该红的断言。

存储形状（见 `text_versions.py` 模块 docstring）：
- 行在库里的 `textVersions` 键（camelCase 行）；
- codec = zstd（标准库 `compression.zstd`，PEP 784）：不引第三方压缩依赖，
  读回与物化都走 Python 自身；object 文件以 `.zst` 扩展名落盘，codec 字段
  与之一致。
"""

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from canvas.text_versions import (
    TEXT_VERSION_CODEC,
    TextVersionContentBudgetExceededError,
    TextVersionDiffBudgetExceededError,
    TextVersionDocumentNotFoundError,
    TextVersionFileNotFoundError,
    TextVersionMaterializeCollisionError,
    TextVersionNotFoundError,
    TextVersionObjectMissingError,
    TextVersionObjectUnavailableError,
    TextVersionPathTraversalError,
    TextVersion,
    TextVersionSnapshotUnstableError,
)
from canvas.vault import Vault

# 返回的版本对象键序（`rowToVersion` 构造对象时的 JS 字面量序）。
# 首条版本没有 baseVersionId（`...latest ? {...} : {}`）。
VERSION_KEY_ORDER = [
    "id",
    "assetId",
    "seq",
    "title",
    "note",
    "noteSource",
    "contentHash",
    "contentBytes",
    "storedBytes",
    "codec",
    "storageKind",
    "objectState",
    "origin",
    "relPath",
    "pinned",
    "createdAt",
]


def _service(workspace: Path) -> TextVersion:
    return TextVersion(Vault(workspace), workspace)


def _write(workspace: Path, name: str, text: str) -> Path:
    """写文件**不换行翻译**——落盘的是字面字节（`\n` 就是 `\n`）。

    Python `write_text` 默认 newline=None 会在 Windows 上把 `\n` 翻成 `\r\n`
    ——快照哈希与内容断言就全错位了。
    """
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    with open(abs_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return abs_path


def _seed_asset(workspace: Path, name: str = "doc.md", content: str = "# hello\n") -> dict[str, Any]:
    """经真实入册路径放一行资产 + 一份盘上文件。"""
    abs_path = _write(workspace, name, content)
    outcome = Vault(workspace).enroll_asset(str(abs_path))
    assert outcome.kind == "enrolled" and outcome.record is not None
    return outcome.record


def _rows(workspace: Path) -> dict[str, Any]:
    raw = Vault(workspace).text_versions()
    return raw or {}


# ── save ───────────────────────────────────────────────────────────


def test_save_返回完整版本对象_键序固定(tmp_path: Path) -> None:
    """改坏方向：键序换位 / 少键 → `list(version) == VERSION_KEY_ORDER` 红。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    result = service.save({"assetId": asset["id"], "title": "  v1  ", "note": " n "})

    assert result["ok"] is True
    version = result["version"]
    assert list(version.keys()) == VERSION_KEY_ORDER
    assert version["assetId"] == asset["id"]
    assert version["seq"] == 1
    assert version["title"] == "v1"  # normalizeTitle：trim
    assert version["note"] == "n"
    assert version["noteSource"] == "manual"  # 没给 → manual
    assert version["origin"] == "manual"
    assert version["storageKind"] == "full"
    assert version["objectState"] == "present"
    assert version["codec"] == TEXT_VERSION_CODEC
    assert version["pinned"] is False
    assert version["relPath"] == "doc.md"
    assert len(version["contentHash"]) == 64
    assert version["contentBytes"] == len("# hello\n".encode("utf-8"))
    assert version["storedBytes"] > 0
    assert "baseVersionId" not in version  # 第一条没有 base
    assert result["deduped"] is False
    assert result["prunedIds"] == []
    assert result["quota"] == {
        "documentStoredBytes": version["storedBytes"],
        "workspaceStoredBytes": version["storedBytes"],
        "workspaceQuotaExceeded": False,
        "maxPerDocument": 20,
    }
    # 行落在库里的 `textVersions` 键（`Vault.text_versions()` 读回就是判据）
    assert list(_rows(workspace)) == [version["id"]]


def test_save_相同内容去重(tmp_path: Path) -> None:
    """改坏方向：第二次 save 不复用对象 → `deduped` False 红、storedBytes 翻倍红。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    first = service.save({"assetId": asset["id"]})
    second = service.save({"assetId": asset["id"]})

    assert second["deduped"] is True
    assert second["version"]["contentHash"] == first["version"]["contentHash"]
    assert second["version"]["storedBytes"] == first["version"]["storedBytes"]
    assert second["version"]["seq"] == 2
    assert second["version"]["baseVersionId"] == first["version"]["id"]
    # 工作区配额按 distinct (hash, storedBytes) 只算一次
    assert second["quota"]["workspaceStoredBytes"] == first["version"]["storedBytes"]
    # 对象文件只有一份
    objects = list((workspace / ".stardust" / "text-versions" / "objects").rglob("*.zst"))
    assert len(objects) == 1


def test_save_内容变化后_baseVersionId_指向最新(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    first = service.save({"assetId": asset["id"]})
    _write(workspace, "doc.md", "# hello\nmore\n")
    second = service.save({"assetId": asset["id"], "title": "v2"})

    assert second["version"]["baseVersionId"] == first["version"]["id"]
    assert second["version"]["contentHash"] != first["version"]["contentHash"]
    assert second["version"]["seq"] == 2


def test_save_restore_origin_带_restoredFromVersionId(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    result = service.save(
        {
            "assetId": asset["id"],
            "origin": "restore",
            "restoredFromVersionId": "some-version",
        }
    )

    assert result["version"]["origin"] == "restore"
    assert result["version"]["restoredFromVersionId"] == "some-version"
    # 键序：restoredFromVersionId 紧跟在 origin 之后
    assert list(result["version"].keys()) == [
        "id",
        "assetId",
        "seq",
        "title",
        "note",
        "noteSource",
        "contentHash",
        "contentBytes",
        "storedBytes",
        "codec",
        "storageKind",
        "objectState",
        "origin",
        "restoredFromVersionId",
        "relPath",
        "pinned",
        "createdAt",
    ]


def test_save_document_not_found(tmp_path: Path) -> None:
    """改坏方向：把 404 消息的拼法改掉 → 断言红。"""
    service = _service(tmp_path)

    with pytest.raises(TextVersionDocumentNotFoundError) as error:
        service.save({"assetId": "missing"})

    assert str(error.value) == "Document not found (assetId: missing, path: -)"


def test_save_空引用_两者都缺(tmp_path: Path) -> None:
    service = _service(tmp_path)

    with pytest.raises(TextVersionDocumentNotFoundError) as error:
        service.save({})

    assert str(error.value) == "Document not found (assetId: -, path: -)"


def test_save_按路径引用也通(tmp_path: Path) -> None:
    workspace = tmp_path
    _seed_asset(workspace, "sub/note.md")
    service = _service(workspace)

    result = service.save({"path": "sub/note.md"})

    assert result["version"]["relPath"] == "sub/note.md"


def test_save_文件不存在_404消息(tmp_path: Path) -> None:
    """行在、文件没了 → `文件不存在：<abs>`。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    (workspace / "doc.md").unlink()
    service = _service(workspace)

    with pytest.raises(TextVersionFileNotFoundError) as error:
        service.save({"assetId": asset["id"]})

    assert str(error.value) == f"文件不存在：{workspace / 'doc.md'}"


def test_save_快照不稳定_三次重试后_400消息(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏方向：把"前后不一致 → 重试"那一支删掉 → 这条红（会直接成功）。

    触发方式：让 os.stat 对目标文件每次回不同 mtime（读完之后的那次 stat
    永远对不上）——模拟"并发写者动了文件"。
    """
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    import os

    real_stat = os.stat
    counter = {"n": 0}

    class _FakeStat:
        st_size = 0
        st_mtime_ns = 0

        def __init__(self, inner: Any) -> None:
            self.inner = inner
            for attribute in ("st_size", "st_mtime_ns", "st_mode", "st_ino", "st_dev"):
                setattr(self, attribute, getattr(inner, attribute))

    def fake_stat(path: Any, *args: Any, **kwargs: Any) -> Any:
        result = real_stat(path, *args, **kwargs)
        target = str(workspace / "doc.md")
        if str(path) == target and args == () and kwargs == {}:
            counter["n"] += 1
            if counter["n"] > 1:  # 第一次 stat（快照前）不动，之后每次都"变了"
                inner = _FakeStat(result)
                inner.st_mtime_ns = result.st_mtime_ns + counter["n"]
                return inner
        return result

    monkeypatch.setattr("canvas.text_versions.os.stat", fake_stat)

    with pytest.raises(TextVersionSnapshotUnstableError) as error:
        service.save({"assetId": asset["id"]})

    assert str(error.value) == (
        "连续 3 次尝试后仍无法取得一致的快照：File changed while snapshotting"
    )


def test_save_标题超长截断到120(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    result = service.save({"assetId": asset["id"], "title": "x" * 300})

    assert result["version"]["title"] == "x" * 120


def test_save_noteSource_ai(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    result = service.save({"assetId": asset["id"], "noteSource": "ai"})

    assert result["version"]["noteSource"] == "ai"


# ── list 与基线 ─────────────────────────────────────────────────────


def test_list_首次调用自动建_initial_基线(tmp_path: Path) -> None:
    """改坏方向：把 `ensureBaselineVersion` 从 list 里拆掉 → 红（空 versions）。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    result = service.list({"assetId": asset["id"]})

    assert len(result["versions"]) == 1
    assert result["versions"][0]["origin"] == "initial"
    assert result["versions"][0]["title"] == ""
    assert result["versions"][0]["note"] == ""
    assert result["versions"][0]["seq"] == 1


def test_list_第二次调用不重复建基线(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    service.list({"assetId": asset["id"]})
    second = service.list({"assetId": asset["id"]})

    assert len(second["versions"]) == 1


def test_list_非跟踪扩展名不建基线(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, "data.json")
    service = _service(workspace)

    result = service.list({"assetId": asset["id"]})

    assert result["versions"] == []
    # settled 短路口也钉住：再 list 一次仍为空（不是"没轮到"）
    assert service.list({"assetId": asset["id"]})["versions"] == []


def test_list_顺序_createdAt倒序_seq倒序(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)

    first = service.save({"assetId": asset["id"]})["version"]
    _write(workspace, "doc.md", "# hello\nv2\n")
    second = service.save({"assetId": asset["id"]})["version"]

    versions = service.list({"assetId": asset["id"]})["versions"]
    assert [version["id"] for version in versions] == [second["id"], first["id"]]


def test_list_两参数都缺由路由挡_服务层按文档查不到走(tmp_path: Path) -> None:
    service = _service(tmp_path)
    with pytest.raises(TextVersionDocumentNotFoundError):
        service.list({})


# ── get / 行投影 ───────────────────────────────────────────────────


def test_get_查不到_404消息(tmp_path: Path) -> None:
    service = _service(tmp_path)

    with pytest.raises(TextVersionNotFoundError) as error:
        service.get("nope")

    assert str(error.value) == "文本版本不存在：nope"


# ── read_content ───────────────────────────────────────────────────


def test_read_content_来回读一致(tmp_path: Path) -> None:
    """改坏方向：把 readRange 的切片边界写错 → content 与保存时的内容对不上。"""
    workspace = tmp_path
    asset = _seed_asset(workspace, content="第一行\n第二行\n第三行\n")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]

    full = service.read_content(saved["id"])
    assert full["content"] == "第一行\n第二行\n第三行\n"
    assert full["offset"] == 0
    assert full["length"] == saved["contentBytes"]
    assert full["totalBytes"] == saved["contentBytes"]
    assert full["eof"] is True
    assert full["tier"] == "S"

    # 字节窗口：offset 10 起 7 字节 = 第二(6B) + 行(3B) 的前 1 字节。
    # 尾部切断多字节 → trimUtf8Window 砍到 16（"行" 的引导字节在 16、装不下）。
    window = service.read_content(saved["id"], 10, 7)
    assert window["content"] == "第二"
    assert window["offset"] == 10
    assert window["length"] == 6
    assert window["eof"] is False


def test_read_content_对象文件被删_标记missing并404(tmp_path: Path) -> None:
    """改坏方向：把 markObjectMissing 拆掉 → 第二次读还是"missing on disk"而
    行上 objectState 没变 → 红。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]
    (workspace / ".stardust" / "text-versions" / "objects" / saved["contentHash"][:2] /
     f"{saved['contentHash']}.zst").unlink()

    with pytest.raises(TextVersionObjectMissingError) as error:
        service.read_content(saved["id"])

    assert str(error.value) == "版本内容对象在磁盘上缺失"
    assert _rows(workspace)[saved["id"]]["objectState"] == "missing"
    # 再读：行上是 missing → 改抛不可用错误
    with pytest.raises(TextVersionObjectUnavailableError) as error2:
        service.read_content(saved["id"])
    assert str(error2.value) == "Version content is not available locally (state: missing)"


# ── diff ───────────────────────────────────────────────────────────


def test_diff_对当前盘上内容(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="a\nb\nc\n")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]
    _write(workspace, "doc.md", "a\nb2\nc\n")

    result = service.diff({"from": saved["id"]})

    assert result["total"] == 1
    assert result["truncated"] is False
    assert result["coarse"] is False
    assert result["addedLines"] == 1
    assert result["removedLines"] == 1
    assert result["tier"] == "S"
    assert result["offset"] == 0
    kinds = [line["kind"] for line in result["hunks"][0]["lines"]]
    assert kinds.count("del") == 1 and kinds.count("add") == 1
    added = [line for line in result["hunks"][0]["lines"] if line["kind"] == "add"]
    assert added[0]["text"] == "b2"


def test_diff_两版本之间(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="a\nb\nc\n")
    service = _service(workspace)
    first = service.save({"assetId": asset["id"]})["version"]
    _write(workspace, "doc.md", "a\nb2\nc\n")
    second = service.save({"assetId": asset["id"]})["version"]

    result = service.diff({"from": first["id"], "to": second["id"]})

    assert result["total"] == 1
    added = [line for line in result["hunks"][0]["lines"] if line["kind"] == "add"]
    assert added[0]["text"] == "b2"


def test_diff_tier到contextLines那一跳_L档1行上下文(tmp_path: Path) -> None:
    """钉 `tier → TEXT_VERSION_DIFF_CONTEXT_LINES[tier]` 这一跳
    （`S`/`M`/`L` 三档分别为 3/3/1 行上下文）。

    纯函数层把 contextLines **直接喂引擎**、从不经这一跳——把 S 的 3
    改成 4 一条都不红。这里走真服务 `diff()`：L 档（contentBytes > 8MB）的
    hunk 上下文必须是 **1 行**（改坏方向：把 L 档的值改成 3 → kinds 里
    context 从 2 个变 6 个，红）。
    """
    workspace = tmp_path
    line = "L" * 99
    lines_count = 84_000  # 100 字节/行 × 84000 = 8.4MB > 8MB → tier L
    content = (line + "\n") * lines_count
    asset = _seed_asset(workspace, content=content)
    service = _service(workspace)
    first = service.save({"assetId": asset["id"]})["version"]
    changed_line_index = lines_count // 2
    changed = (line + "\n") * changed_line_index + ("L" * 98 + "X\n") + (line + "\n") * (
        lines_count - changed_line_index - 1
    )
    _write(workspace, "doc.md", changed)
    second = service.save({"assetId": asset["id"]})["version"]

    result = service.diff({"from": first["id"], "to": second["id"]})

    assert result["tier"] == "L"
    kinds = [entry["kind"] for entry in result["hunks"][0]["lines"]]
    assert kinds == ["context", "del", "add", "context"]


def test_diff_tier到contextLines那一跳_M档3行上下文(tmp_path: Path) -> None:
    """M 档（1MB < contentBytes ≤ 8MB）上下文 3 行——与 S 同值、与 L 不同。

    钉的是映射表的 M 那一格（改坏方向：把 M 档的值改成 1 → kinds 里
    context 从 6 个变 2 个，红）。
    """
    workspace = tmp_path
    line = "M" * 99
    lines_count = 11_000  # 100 字节/行 × 11000 = 1.1MB → tier M
    content = (line + "\n") * lines_count
    asset = _seed_asset(workspace, content=content)
    service = _service(workspace)
    first = service.save({"assetId": asset["id"]})["version"]
    changed_line_index = lines_count // 2
    changed = (line + "\n") * changed_line_index + ("M" * 98 + "X\n") + (line + "\n") * (
        lines_count - changed_line_index - 1
    )
    _write(workspace, "doc.md", changed)
    second = service.save({"assetId": asset["id"]})["version"]

    result = service.diff({"from": first["id"], "to": second["id"]})

    assert result["tier"] == "M"
    kinds = [entry["kind"] for entry in result["hunks"][0]["lines"]]
    assert kinds == ["context", "context", "context", "del", "add", "context", "context", "context"]


def test_diff_超大预算_413消息(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏方向：把 `DIFF_MAX_TOTAL_BYTES` 判据挪走 → 红（这格不回 413 直接算）。

    触发：把行上 contentBytes 谎报成超预算值——`from.content_bytes + current`
    超过 64MB 走 **DiffBudget** 那一句（ContentBudget 在 diff 路径上
    是防御死代码：单版本超预算必然先撞合计预算，`readWholeVersion` 的预算格
    由 summarize 那族用）。
    """
    workspace = tmp_path
    asset = _seed_asset(workspace, content="x")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]
    rows = _rows(workspace)
    lied_bytes = 65 * 1024 * 1024
    rows[saved["id"]]["contentBytes"] = lied_bytes
    Vault(workspace).set_text_versions(rows)
    # 改的是盘上的行表——重建一个服务（旧实例的 vault 内存缓存还是旧行）。
    service = _service(workspace)

    with pytest.raises(TextVersionDiffBudgetExceededError) as error:
        service.diff({"from": saved["id"]})

    assert str(error.value) == (
        f"diff 输入为 {lied_bytes + 1} 字节，超出 {64 * 1024 * 1024} 字节的上限"
    )


# ── restore ────────────────────────────────────────────────────────


def test_restore_覆写文件_并自动快照当前内容(tmp_path: Path) -> None:
    """改坏方向：把"先自动快照"那一支拆掉 → autoSnapshot 键消失红；把 rename
    换成直写 → 中途崩溃语义丢失（这条只钉前者）。"""
    workspace = tmp_path
    asset = _seed_asset(workspace, content="v1\n")
    service = _service(workspace)
    first = service.save({"assetId": asset["id"], "title": "one"})["version"]
    _write(workspace, "doc.md", "v2\n")
    second = service.save({"assetId": asset["id"], "title": "two"})["version"]

    result = service.restore(first["id"], {"autoSnapshotNote": "before restore"})

    assert result["ok"] is True
    assert result["path"] == "doc.md"
    assert "autoSnapshot" in result
    auto = result["autoSnapshot"]
    assert auto["origin"] == "restore"
    assert auto["restoredFromVersionId"] == first["id"]
    assert auto["note"] == "before restore"
    assert auto["baseVersionId"] == second["id"]
    assert auto["contentHash"] == second["contentHash"]  # 快的是当前（v2）
    # 文件已回到 v1
    assert (workspace / "doc.md").read_text(encoding="utf-8") == "v1\n"


def test_restore_内容没变_不自动快照(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="v1\n")
    service = _service(workspace)
    first = service.save({"assetId": asset["id"]})["version"]

    result = service.restore(first["id"])

    assert result == {"ok": True, "path": "doc.md"}


def test_restore_查不到版本_404消息(tmp_path: Path) -> None:
    service = _service(tmp_path)

    with pytest.raises(TextVersionNotFoundError) as error:
        service.restore("nope")

    assert str(error.value) == "文本版本不存在：nope"


# ── materialize ────────────────────────────────────────────────────


def test_materialize_另存新md并入册(tmp_path: Path) -> None:
    """改坏方向：把 stem 清洗换掉 → path/name 对不上红；把 enroll 拆掉 →
    assetId 查不到红。"""
    workspace = tmp_path
    asset = _seed_asset(workspace, content="正文\n")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "title": "最终定稿"})["version"]

    result = service.materialize(saved["id"])

    assert result["ok"] is True
    assert result["path"] == "最终定稿.md"
    assert result["name"] == "最终定稿.md"
    assert (workspace / "最终定稿.md").read_text(encoding="utf-8") == "正文\n"
    enrolled = Vault(workspace).get(result["assetId"])
    assert enrolled is not None
    assert enrolled["path"] == "最终定稿.md"


def test_materialize_撞名加序号(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="正文\n")
    _write(workspace, "定稿.md", "已有\n")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "title": "定稿"})["version"]

    result = service.materialize(saved["id"])

    assert result["path"] == "定稿-2.md"
    assert (workspace / "定稿-2.md").read_text(encoding="utf-8") == "正文\n"


def test_materialize_标题全空白_时间戳兜底名(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="正文\n")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "title": "   "})["version"]

    result = service.materialize(saved["id"])

    assert result["path"].startswith("version-")
    assert result["path"].endswith(".md")


def test_materialize_撞名100次_400消息(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="正文\n")
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "title": "s"})["version"]
    (workspace / "s.md").write_text("x", encoding="utf-8")
    for counter in range(2, 102):
        (workspace / f"s-{counter}.md").write_text("x", encoding="utf-8")

    with pytest.raises(TextVersionMaterializeCollisionError) as error:
        service.materialize(saved["id"])

    assert str(error.value) == "同名文件太多，无法生成唯一名称：s.md"


# ── update ─────────────────────────────────────────────────────────


def test_update_改title_note_pinned(tmp_path: Path) -> None:
    """改坏方向：把 `=== void 0` 判据换成 `??` → title:null 那格红（见下条）。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "title": "t"})["version"]

    updated = service.update(saved["id"], {"title": "新名", "note": "注", "pinned": True})

    assert updated["title"] == "新名"
    assert updated["note"] == "注"
    assert updated["pinned"] is True
    assert updated["noteSource"] == "manual"  # note 动了、noteSource 没给 → manual


def test_update_title_null_清成空串(tmp_path: Path) -> None:
    """`patch.title === void 0 ? row.title : normalizeTitle(patch.title)`——
    null **不是** undefined，`normalizeTitle(null)` → `""`。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "title": "t"})["version"]

    updated = service.update(saved["id"], {"title": None})

    assert updated["title"] == ""


def test_update_noteSource_单独给_保留note不动时继承旧值(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"], "noteSource": "ai"})["version"]

    updated = service.update(saved["id"], {"title": "x"})
    assert updated["noteSource"] == "ai"  # note 没动 → 继承行上旧值


# ── remove ─────────────────────────────────────────────────────────


def test_remove_删行删对象(tmp_path: Path) -> None:
    """改坏方向：把"最后引用删对象"拆掉 → 对象文件还在红。"""
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]

    service.remove(saved["id"])

    assert _rows(workspace) == {}
    assert not (workspace / ".stardust" / "text-versions" / "objects" /
                saved["contentHash"][:2] / f"{saved['contentHash']}.zst").exists()


def test_remove_共享哈希不删对象(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    first = service.save({"assetId": asset["id"]})["version"]
    second = service.save({"assetId": asset["id"]})["version"]
    assert first["contentHash"] == second["contentHash"]

    service.remove(first["id"])

    object_path = (workspace / ".stardust" / "text-versions" / "objects" /
                   first["contentHash"][:2] / f"{first['contentHash']}.zst")
    assert object_path.exists()
    assert list(_rows(workspace)) == [second["id"]]


def test_remove_查不到静默跳过(tmp_path: Path) -> None:
    """改坏方向：把静默跳过改成抛 NotFound → 红（DELETE 未知 id 必须 200）。"""
    service = _service(tmp_path)
    service.remove("nope")  # 不抛
    assert _rows(tmp_path) == {}


# ── 保留策略 ───────────────────────────────────────────────────────


def test_保留策略_超20条逐出最旧(tmp_path: Path) -> None:
    """改坏方向：把逐出阈值改错（如 ≤21）→ prunedIds 数量红。"""
    workspace = tmp_path
    asset = _seed_asset(workspace, content="v0\n")
    service = _service(workspace)
    saved_ids = []
    for index in range(21):
        _write(workspace, "doc.md", f"v{index}\n")
        result = service.save({"assetId": asset["id"]})
        saved_ids.append(result["version"]["id"])

    # 第 21 次保存逐出 1 条（最旧的）
    assert result["prunedIds"] == [saved_ids[0]]
    remaining = _rows(workspace)
    assert len(remaining) == 20
    assert saved_ids[0] not in remaining


def test_保留策略_钉住行不逐出(tmp_path: Path) -> None:
    workspace = tmp_path
    asset = _seed_asset(workspace, content="v0\n")
    service = _service(workspace)
    first = service.save({"assetId": asset["id"]})["version"]
    service.update(first["id"], {"pinned": True})
    for index in range(20):
        _write(workspace, "doc.md", f"v{index + 1}\n")
        service.save({"assetId": asset["id"]})

    remaining = _rows(workspace)
    assert len(remaining) == 20  # 21 行 − 逐出 1 条（最旧**未钉**的）
    assert first["id"] in remaining


# ── 路径闸 ─────────────────────────────────────────────────────────


def test_路径越界_400消息(tmp_path: Path) -> None:
    """改坏方向：把 safeResolve 的 `..` 判据删掉 → 写到工作区外红。

    触发点在 restore（resolve_asset → safeResolve(asset.path)）——
    `read_content` 只按 hash 找对象、不碰路径，所以这格要借"资产行路径被手改坏"
    来打。
    """
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]
    # 资产行路径手改坏（restore 走资产行路径；版本行的 relPath 只作展示）。
    # `path` 是库里的一列 ⇒ **绕过写口直改列**（写口会挡身份变更），这正是
    # "手工改坏一份索引"的样子。
    connection = sqlite3.connect(Vault(workspace).index_path)
    try:
        connection.execute(
            "UPDATE assets SET path = ? WHERE id = ?", ("../outside.md", asset["id"])
        )
        connection.commit()
    finally:
        connection.close()
    service = _service(workspace)

    with pytest.raises(TextVersionPathTraversalError) as error:
        service.restore(saved["id"])

    assert str(error.value) == "检测到路径越界：../outside.md"


# ── 库里的读回 ──────────────────────────────────────────────────


def test_库里_text_versions_那一块读写来回(tmp_path: Path) -> None:
    """改坏方向：版本块与资产行分开写 → 读回的键对不上红。

    两支各有自己的**读口**：版本块走 `Vault.text_versions()`，资产行用
    `Vault.get()` 读；两边分开写、各读各的，键才对得上。
    """
    workspace = tmp_path
    asset = _seed_asset(workspace)
    service = _service(workspace)
    saved = service.save({"assetId": asset["id"]})["version"]

    stored = Vault(workspace)
    assert stored.text_versions()[saved["id"]]["assetId"] == asset["id"]
    # 资产行没被版本写入碰坏
    assert stored.get(asset["id"])["path"] == "doc.md"

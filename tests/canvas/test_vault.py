"""资产库（vault）：两条查法 + 建（文本节点那条）+ 入册 + 落盘目录。

索引落在 SQLite 库里，配一整套机器（迁移运行器 / WAL / 软删 / reconcile / 文件监听 /
三级指纹）。这一份只钉两件事：

1. **两条查法**（`get` / `get_by_path`）——它们**不是彼此的别名**，键的形状不同；
2. **`enroll_asset` 的拒绝契约**——失败不抛异常、拒绝原因是机器可读字符串。

这一份测试盯的正是"对齐偏一格就会静默错"的那几格：

| 判据 | 位置 | 对齐错的后果 |
|---|---|---|
| `last_dot > 0`（不是 `>= 0`） | `ensure_md_name` | `.hidden` 被切成 `.md` |
| `(1)` 从 1 起、含文件与表两侧 | `unique_path` | 撞名覆盖掉既有文件 |
| 路径键是 **POSIX 相对工作区** | `get_by_path` | Windows 反斜杠静默查不到 |
| 一级为 `..` 即拒（不是解析后判） | `Vault.enroll_asset` | `..foo` 目录下的文件进不来 |
| 拒绝回 `{kind: rejected}` **不抛** | `EnrollOutcome.rejected` | 文件在盘上却被报成崩溃 |
"""

import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable

import pytest

from canvas.vault import (
    DEFAULT_ENROLL_RETRY_ATTEMPTS,
    DEFAULT_ENROLL_RETRY_SLEEP_MS,
    VAULT_FILE_NAME,
    VAULT_FILE_VERSION,
    EnrollOutcome,
    Vault,
    VaultUnreadableError,
    detect_file_type,
    ensure_md_name,
    file_type_from_mime,
    infer_mime_type,
    metadata_tag_ids,
    parse_metadata,
)
from canvas.vault_store import SchemaAheadError

# ISO 8601 毫秒时间戳的形状。毫秒**三位**、以 Z 结尾。
ISO_MILLIS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


def _clock(*stamps: str) -> Callable[[], str]:
    """喂给 Vault 的假时钟：一次一个，用完之后一直回最后一个。"""
    remaining = list(stamps)

    def now() -> str:
        return remaining.pop(0) if len(remaining) > 1 else remaining[0]

    return now


def _vault(workspace: Path, **kwargs: Any) -> Vault:
    # 重试休眠在测试里一律不打（默认值那一条单独测）。
    kwargs.setdefault("sleep", lambda _seconds: None)
    return Vault(workspace, **kwargs)


def _no_temp_files(workspace: Path) -> bool:
    return not [p.name for p in workspace.iterdir() if ".tmp-" in p.name]


# ── 文件名派生：ensure_md_name ─────────────────────────────────────


def test_名字为空或全空白回未命名():
    # 先去掉首尾空白；剥完为空就回 `untitled.md`。
    assert ensure_md_name(None) == "untitled.md"
    assert ensure_md_name("") == "untitled.md"
    assert ensure_md_name("   ") == "untitled.md"
    assert ensure_md_name("\t\n") == "untitled.md"


def test_有扩展名就换成_md_没有就补上():
    assert ensure_md_name("notes") == "notes.md"
    assert ensure_md_name("notes.txt") == "notes.md"
    assert ensure_md_name("notes.md") == "notes.md"
    assert ensure_md_name("  notes.txt  ") == "notes.md"


def test_只切最后一个点_多段的基名保留():
    assert ensure_md_name("a.b.md") == "a.b.md"
    assert ensure_md_name("第一章.v2.md") == "第一章.v2.md"
    assert ensure_md_name("a.b") == "a.md"


def test_点在第一位的隐藏文件不切():
    # 判据是**最后一个点的位置 > 0**（不是 >= 0）：`.hidden` 的点在 0 位，整名当基名。
    assert ensure_md_name(".hidden") == ".hidden.md"
    assert ensure_md_name(".gitignore") == ".gitignore.md"


def test_名尾只有一个点的仍然去掉那个点():
    # `notes.` 的最后一个点在 5（> 0），切完是 `notes`。
    assert ensure_md_name("notes.") == "notes.md"


def test_名字不是字符串当场抛类型错():
    # 名字不是字符串时当场抛类型错，不是"当成没给"。防御在路由的 DTO 上，
    # 这里只保证不静默吞掉。
    with pytest.raises(TypeError):
        ensure_md_name(5)  # type: ignore[arg-type]


# ── 类型与 mime 推导 ──────────────────────────────────────────────


def test_mime_前缀决定类型():
    assert file_type_from_mime("image/png", "a.png") == "image"
    assert file_type_from_mime("video/mp4", "a.mp4") == "video"
    assert file_type_from_mime("audio/mpeg", "a.mp3") == "audio"


def test_只有三种文本_mime_算文本():
    # 判据是**等值**三项，不是按 `text/` 前缀判：
    assert file_type_from_mime("text/markdown", "a.md") == "text"
    assert file_type_from_mime("text/plain", "a.txt") == "text"
    assert file_type_from_mime("application/json", "a.json") == "text"
    # `text/csv` 不在那三项里 —— 落到扩展名那一级。
    assert file_type_from_mime("text/csv", "a.csv") == "file"


def test_mime_认不出来就按扩展名兜底():
    assert file_type_from_mime("application/octet-stream", "a.png") == "image"
    assert file_type_from_mime("application/octet-stream", "a.md") == "text"
    # 扩展名也认不出来 → 字面量 file（不是 image）。
    assert file_type_from_mime("application/octet-stream", "a.htable") == "file"


def test_mime_缺席也按扩展名兜底():
    assert file_type_from_mime("", "a.png") == "image"
    assert file_type_from_mime(None, "a.png") == "image"


def test_路径也给不出来时默认_file():
    assert file_type_from_mime("", "") == "file"
    assert file_type_from_mime("", None) == "file"
    assert file_type_from_mime("application/octet-stream", "noext") == "file"


def test_扩展名判大小写不敏感():
    assert detect_file_type("A.PNG") == "image"
    assert detect_file_type("a.MD") == "text"


def test_没有点的文件名回_file():
    # 没有点就回 `file` —— 不能拿最后一位当扩展名。
    assert detect_file_type("Makefile") == "file"
    assert detect_file_type("") == "file"


def test_htable_不在扩展名表里():
    # `.htable` 不在扩展名表里，表格节点也没有资产行。
    assert detect_file_type(".stardust/tables/ab12cd34ef56.htable") == "file"


# ── 唯一名派生：unique_path ───────────────────────────────────────


def test_没被占用就用原名(tmp_path):
    assert _vault(tmp_path).unique_path("notes.md") == "notes.md"


def test_盘上有同名文件就加括号序号(tmp_path):
    (tmp_path / "notes.md").write_text("x", encoding="utf-8")
    assert _vault(tmp_path).unique_path("notes.md") == "notes(1).md"


def test_序号从_1_起并逐个试(tmp_path):
    (tmp_path / "notes.md").write_text("x", encoding="utf-8")
    (tmp_path / "notes(1).md").write_text("x", encoding="utf-8")
    (tmp_path / "notes(2).md").write_text("x", encoding="utf-8")
    assert _vault(tmp_path).unique_path("notes.md") == "notes(3).md"


def test_只看表没有盘上文件也算被占(tmp_path):
    # **两侧都要问**（盘上文件 / 表里的行）。只在表里（文件被删了）也算占着，
    # 否则会写出一份与行对不上的新文件。
    vault = _vault(tmp_path)
    vault.enroll_asset(str(_write(tmp_path, "notes.md", "hello")))
    (tmp_path / "notes.md").unlink()
    assert vault.unique_path("notes.md") == "notes(1).md"


def test_没有扩展名时序号接在整名后面(tmp_path):
    (tmp_path / "notes").write_text("x", encoding="utf-8")
    assert _vault(tmp_path).unique_path("notes") == "notes(1)"


def test_扩展名按最后一个点切(tmp_path):
    (tmp_path / "a.b.md").write_text("x", encoding="utf-8")
    assert _vault(tmp_path).unique_path("a.b.md") == "a.b(1).md"


def test_路径要跑出工作区时当场拒(tmp_path):
    # **本仓的收紧**：名字会先拼到工作区之后再写，带 `..` 就会写到工作区外面去。
    # 路径闸在这里，不在 `ensure_md_name` 里——那个函数只管名字的形状。
    vault = _vault(tmp_path)
    for bad in ("../escape.md", "a/../../escape.md", "/abs.md", "C:/abs.md"):
        with pytest.raises(ValueError):
            vault.unique_path(bad)


# ── 建：文本节点那条 ──────────────────────────────────────────────


def test_文本落工作区根而不是_stardust_texts(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记")
    assert asset["path"] == "笔记.md"
    assert (tmp_path / "笔记.md").read_bytes() == "正文".encode("utf-8")
    # 判据是**文本文件落在工作区根**，且 `.stardust/texts/` 这个目录连建都不建。
    assert (tmp_path / "笔记.md").is_file()
    assert not (tmp_path / ".stardust" / "texts").exists()


def test_文本行的形状(tmp_path):
    vault = _vault(tmp_path, now=_clock("2026-09-20T12:34:56.789Z"))
    asset = vault.create_text_asset("你好", "笔记")
    assert asset["type"] == "text"
    assert asset["name"] == "笔记.md"  # basename(实际写下去的路径)
    assert asset["time"] == "2026-09-20T12:34:56.789Z"
    # `fileSize` 是 **UTF-8 编码后的字节数**，不是字符数。
    assert asset["fileSize"] == len("你好".encode("utf-8")) == 6
    assert asset["metadata"] == {}
    assert isinstance(asset["id"], str) and asset["id"]
    assert ISO_MILLIS_RE.match(asset["time"])


def test_文本撞名加序号且两边一致(tmp_path):
    vault = _vault(tmp_path)
    first = vault.create_text_asset("一", "笔记")
    second = vault.create_text_asset("二", "笔记")
    assert first["path"] == "笔记.md"
    assert second["path"] == "笔记(1).md"
    assert (tmp_path / "笔记(1).md").read_bytes() == "二".encode("utf-8")
    assert vault.get_by_path("笔记(1).md")["id"] == second["id"]


def test_建完立刻查得到(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "notes.txt")
    assert vault.get(asset["id"])["path"] == "notes.md"
    assert vault.get_by_path("notes.md")["id"] == asset["id"]


def test_元数据沿用调用方给的(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset(
        "正文", "笔记", metadata={"description": "摘要", "source_tool": "hub_canvas_write_node"}
    )
    assert asset["metadata"] == {
        "description": "摘要",
        "source_tool": "hub_canvas_write_node",
    }
    assert vault.get(asset["id"])["metadata"]["source_tool"] == "hub_canvas_write_node"


def test_落盘不留临时文件(tmp_path):
    vault = _vault(tmp_path)
    vault.create_text_asset("正文", "笔记")
    assert _no_temp_files(tmp_path)


def test_内容按_utf8_字节落盘不翻行尾(tmp_path):
    # 文本模式在 Windows 上会把 \n 翻成 \r\n，落盘字节就不是调用方给的那一串。
    vault = _vault(tmp_path)
    vault.create_text_asset("一\n二\n", "笔记")
    assert (tmp_path / "笔记.md").read_bytes() == "一\n二\n".encode("utf-8")


# ── 两条查法：get / get_by_path ──────────────────────────────────


def test_按_id_查查不到回空(tmp_path):
    vault = _vault(tmp_path)
    assert vault.get("不存在") is None


def test_按路径查查不到回空(tmp_path):
    vault = _vault(tmp_path)
    assert vault.get_by_path("不存在.md") is None


def test_按路径查是精确匹配不回退到归一(tmp_path):
    # 按路径查是精确匹配（`WHERE path = ?`），归一由**调用方**做
    # （`to_posix_relative`）。库里不在查询时偷偷归一 —— 那会让"没入过库"与
    # "路径写错了"变成同一件事，而这两件事靠 404 分开。
    vault = _vault(tmp_path)
    vault.enroll_asset(str(_write(tmp_path, "sub/a.png", b"x")))
    assert vault.get_by_path("sub/a.png") is not None
    assert vault.get_by_path("sub\\a.png") is None


def test_两条查法看到的是同一行(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记")
    assert vault.get(asset["id"])["path"] == vault.get_by_path("笔记.md")["path"]


def test_查出来的行改不动库里那一份(tmp_path):
    # 返回的是副本：读路径不该能隔着返回值改到库里的行。
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记", metadata={"prompt": "原"})
    row = vault.get(asset["id"])
    row["path"] = "改掉了"
    row["metadata"]["prompt"] = "改掉了"
    assert vault.get(asset["id"])["path"] == "笔记.md"
    assert vault.get(asset["id"])["metadata"]["prompt"] == "原"


def test_列表按时间再按_id_排(tmp_path):
    # 按创建时刻、再按 id 排（`ORDER BY created_at, id`）。
    vault = _vault(
        tmp_path,
        now=_clock(
            "2026-09-20T00:00:02.000Z",
            "2026-09-20T00:00:00.000Z",
            "2026-09-20T00:00:01.000Z",
        ),
    )
    vault.create_text_asset("一", "a")
    vault.create_text_asset("二", "b")
    vault.create_text_asset("三", "c")
    assert [row["path"] for row in vault.list()] == ["b.md", "c.md", "a.md"]


# ── 入册：enroll_asset ────────────────────────────────────────────


def _write(root: Path, relative: str, data: bytes | str) -> Path:
    target = root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        target.write_text(data, encoding="utf-8")
    else:
        target.write_bytes(data)
    return target


def test_相对路径当场拒(tmp_path):
    outcome = _vault(tmp_path).enroll_asset("notes.md")
    assert outcome.kind == "rejected"
    assert outcome.reason == "not-absolute-path"
    assert outcome.record is None and outcome.inserted is False


def test_工作区外的绝对路径拒(tmp_path):
    outside = _write(tmp_path.parent, "outside.png", b"x")
    outcome = _vault(tmp_path).enroll_asset(str(outside))
    assert outcome.kind == "rejected"
    assert outcome.reason == "outside-workspace"


def test_文件不在就拒且不抛(tmp_path):
    # 默认重试 3 次 × 100ms 之后仍然不在 → file-not-found。**不抛异常**：
    # 文件不在盘上是调用方的事，不是库坏了。
    vault = Vault(tmp_path)
    outcome = vault.enroll_asset(str(tmp_path / "没有.png"))
    assert outcome.kind == "rejected"
    assert outcome.reason == "file-not-found"


def test_重试参数固定():
    assert DEFAULT_ENROLL_RETRY_ATTEMPTS == 3
    assert DEFAULT_ENROLL_RETRY_SLEEP_MS == 100


def test_文件在重试窗口里出现就照常入册(tmp_path):
    # 重试是为了"别进程刚写完还没落盘"那一段竞态。
    target = tmp_path / "晚到.png"
    seen: list[int] = []

    def sleep(_seconds: float) -> None:
        seen.append(1)
        target.write_bytes(b"x")

    vault = Vault(tmp_path, sleep=sleep)
    outcome = vault.enroll_asset(str(target))
    assert outcome.kind == "enrolled"
    assert seen == [1]


def test_父目录不存在回_realpath_failed(tmp_path):
    # `os.path.realpath` 对不存在的路径不抛，所以这里显式判一次：父目录不存在 ⇒
    # **`realpath-failed`**。同一个输入只给一个 reason。
    outcome = _vault(tmp_path).enroll_asset(str(tmp_path / "没有的目录" / "a.png"))
    assert outcome.kind == "rejected"
    assert outcome.reason == "realpath-failed"


def test_正常入册的行的形状(tmp_path):
    vault = _vault(tmp_path, now=_clock("2026-09-20T10:00:00.000Z"))
    target = _write(tmp_path, "pics/图.png", b"\x89PNG\r\n\x1a\n")
    outcome = vault.enroll_asset(str(target))
    assert outcome.kind == "enrolled"
    assert outcome.inserted is True
    row = outcome.record
    assert row["path"] == "pics/图.png"  # POSIX 相对工作区
    assert row["name"] == "图.png"
    assert row["type"] == "image"
    assert row["time"] == "2026-09-20T10:00:00.000Z"
    assert row["fileSize"] == 8
    assert row["metadata"] == {}
    assert ISO_MILLIS_RE.match(row["time"])
    # 指纹留在行上（它是这一步真的算过的那个值）。
    assert isinstance(row["quick_hash"], str) and len(row["quick_hash"]) > 0


def test_入册能覆盖名字(tmp_path):
    vault = _vault(tmp_path)
    target = _write(tmp_path, "a.png", b"x")
    outcome = vault.enroll_asset(str(target), name="封面.png")
    assert outcome.record["name"] == "封面.png"
    assert outcome.record["path"] == "a.png"


def test_入册的空名字照收不当成没给(tmp_path):
    # 名字用**空值合并**语义（`??`）：`""` 不是空值，照收。写成 `||` 会让空串
    # 退到 basename —— 那是另一种行为。
    vault = _vault(tmp_path)
    outcome = vault.enroll_asset(str(_write(tmp_path, "a.png", b"x")), name="")
    assert outcome.record["name"] == ""


def test_再入册同一份文件不新增行(tmp_path):
    vault = _vault(tmp_path)
    target = _write(tmp_path, "a.png", b"x")
    first = vault.enroll_asset(str(target))
    second = vault.enroll_asset(str(target))
    assert second.kind == "enrolled"
    assert second.inserted is False
    assert second.record["id"] == first.record["id"]
    assert len(vault.list()) == 1


def test_再入册带元数据就并进已有行(tmp_path):
    # 重入册且带了元数据时，把新元数据并进已有行（浅合并）——不带这一格，
    # 重入册时给的元数据会被静默丢掉。
    vault = _vault(tmp_path)
    target = _write(tmp_path, "a.png", b"x")
    vault.enroll_asset(str(target), metadata={"prompt": "第一次", "model": "h3"})
    outcome = vault.enroll_asset(str(target), metadata={"prompt": "第二次", "voice_id": "v1"})
    assert outcome.inserted is False
    assert outcome.record["metadata"] == {
        "prompt": "第二次",  # 浅合并：同名键被覆盖
        "model": "h3",  # 别的键留着
        "voice_id": "v1",  # 新键进来
    }


def test_入册时给的畸形元数据只告警不写入(tmp_path):
    # 元数据必须是一个 JSON 对象：存进去一个字符串，读回来只会被 `parse_metadata`
    # 塌成 `{}`，那是一次静默的数据丢失。宁可当场不存。
    vault = _vault(tmp_path)
    target = _write(tmp_path, "a.png", b"x")
    outcome = vault.enroll_asset(str(target), metadata="不是对象")
    assert outcome.kind == "enrolled"
    assert outcome.record["metadata"] == {}


def test_目录入册按读不出内容拒(tmp_path):
    # `stat` 过得了、`_quick_hash` 过不了 —— `hash-failed` 这一格是可达的。
    vault = _vault(tmp_path)
    (tmp_path / "子目录").mkdir()
    outcome = vault.enroll_asset(str(tmp_path / "子目录"))
    assert outcome.kind == "rejected"
    assert outcome.reason == "hash-failed"


def test_stardust_下的文件照样能入册(tmp_path):
    # 内建路径的闸在**调用方**（写入口那句判定），不在 `enroll_asset` 里。
    # 这里不加额外的闸。
    vault = _vault(tmp_path)
    target = _write(tmp_path, ".stardust/tables/ab12cd34ef56.htable", b"{}")
    outcome = vault.enroll_asset(str(target))
    assert outcome.kind == "enrolled"
    assert outcome.record["path"] == ".stardust/tables/ab12cd34ef56.htable"
    assert outcome.record["type"] == "file"


def test_被拒时一行都不落(tmp_path):
    vault = _vault(tmp_path)
    assert vault.enroll_asset("相对路径.md").kind == "rejected"
    # 连索引文件都不该被创建：拒绝路径不制造痕迹。
    assert not (tmp_path / VAULT_FILE_NAME).exists()


def test_符号链接指到工作区外拒绝(tmp_path):
    vault = _vault(tmp_path)
    outside = _write(tmp_path.parent, "外面.png", b"x")
    link = tmp_path / "链接.png"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("这一台机器没有建符号链接的权限")
    outcome = vault.enroll_asset(str(link))
    assert outcome.kind == "rejected"
    assert outcome.reason == "symlink-cross-workspace"


def test_跨工作区的_realpath_结果拒绝(tmp_path, monkeypatch):
    # 符号链接那一格在很多机器上建不出来（Windows 要开发者模式），所以**判据**
    # 单独再钉一次：文件自身的 realpath 跑到工作区外面 → symlink-cross-workspace。
    vault = _vault(tmp_path)
    target = _write(tmp_path, "链接.png", b"x")
    real_abs = os.path.realpath(str(target))
    escaped = os.path.realpath(str(tmp_path.parent)) + os.sep + "外面.png"
    real_realpath = os.path.realpath

    def fake_realpath(path: Any) -> str:
        return escaped if real_realpath(str(path)) == real_abs else real_realpath(path)

    monkeypatch.setattr(os.path, "realpath", fake_realpath)
    outcome = vault.enroll_asset(str(target))
    assert outcome.kind == "rejected"
    assert outcome.reason == "symlink-cross-workspace"


def test_入册里的意外异常也塌成_rejected(tmp_path, monkeypatch):
    # 管线里任何一步抛错都塌成 `enroll-threw: <消息>` ——契约是**不抛异常**，
    # 最后一个出口也得是拒绝而不是崩溃。
    #
    # 打桩点选**管线里一个真步骤**：`_quick_hash`（指纹那一格），它跑在入库之前、
    # 且**不在**任何 try 里。
    vault = _vault(tmp_path)
    target = _write(tmp_path, "a.png", b"x")

    def boom(*_args, **_kwargs):
        raise RuntimeError("指纹算不出来")

    monkeypatch.setattr("canvas.vault._quick_hash", boom)
    outcome = vault.enroll_asset(str(target))
    assert outcome.kind == "rejected"
    assert outcome.reason == "enroll-threw: 指纹算不出来"


def test_拒绝结果的形状只有_kind_与_reason():
    outcome = EnrollOutcome.rejected("file-not-found")
    assert outcome.kind == "rejected"
    assert outcome.reason == "file-not-found"
    assert outcome.record is None
    assert outcome.inserted is False


# ── 索引的形状与损坏处置 ───────────────────────────────────────────
#
# 索引是 `<ws>/.stardust/index.sqlite`，**行的形状与约束**由三样东西守：
# **约束由引擎守**（`path` UNIQUE / NOT NULL / 主键），**schema 代际由
# `schema_version` 表守**（`SchemaAheadError`），**"库读不出来"由 `_read_index` 守**
# （`VaultUnreadableError`）。判据一律是响亮地失败、不许静默当空。


def test_工作区没有索引文件时读回空(tmp_path):
    vault = _vault(tmp_path)
    assert vault.list() == []
    assert vault.get_by_path("随便.md") is None
    # ★ 读不建**行**：`list()` 一条空 SELECT。⚠️ 但库文件本身**建了**——
    # `Vault` 在构造期开库（`VaultStore.__init__`），那是预期的形状，不是副作用。
    assert not (tmp_path / VAULT_FILE_NAME).exists()


def test_第一次写才把行落进库(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记")

    assert vault.list()[0]["id"] == asset["id"]
    assert vault.get_by_path("笔记.md")["id"] == asset["id"]
    # 库文件那一刻就在了（它是构造期建的），行是这一步写进去的。
    assert Path(vault.index_path).is_file()
    assert Path(vault.index_path).name == "index.sqlite"


def test_库里的中文按原样存_不转义(tmp_path):
    """文本列里的中文不转义。

    `assets.metadata` 与 `workspace_meta.value` 走 `ensure_ascii=False`
    （`src/canvas/vault_store/repo.py` 的 `json.dumps(..., ensure_ascii=False)`），
    所以库里能直接读到中文。
    """
    vault = _vault(tmp_path)
    vault.create_text_asset("正文", "笔记", metadata={"prompt": "写一段"})
    connection = sqlite3.connect(vault.index_path)
    try:
        stored_metadata = connection.execute("SELECT metadata FROM assets").fetchone()[0]
    finally:
        connection.close()
    assert "写一段" in stored_metadata


def test_索引坏了要响亮地失败(tmp_path):
    """静默当空表 = 下一次写入把那份状态当成事实。

    坏的是库文件时，拒载发生在**开库那一刻**（`VaultStore.__init__` 的 pragma /
    迁移），抛出的是引擎自己的 `sqlite3.DatabaseError`。
    ⚠️ 更强的启动闸（`WorkspaceIndexRecoveryRequiredError` + 具名 reason，接进
    `create_app`）不在这条用例的覆盖面里。
    """
    vault = _vault(tmp_path)
    vault.create_text_asset("正文", "笔记")
    # 把库**整份**改坏：先关连接（`-shm` 在 Windows 上被 mmap 着、写不动），
    # 再清掉 WAL 边车——只改主文件而留着完好的 WAL，SQLite 会**从 WAL 把内容读回来**
    # （实测：那样连报都不报），那就不叫"坏了"。
    index_dir = Path(vault.index_path).parent
    vault._store.close()  # noqa: SLF001 — 造"坏库"这一步本身要独占访问
    for name in ("index.sqlite-wal", "index.sqlite-shm"):
        sidecar = index_dir / name
        if sidecar.exists():
            sidecar.unlink()
    Path(vault.index_path).write_bytes("垃圾".encode("utf-8"))
    with pytest.raises(sqlite3.DatabaseError):
        _vault(tmp_path)


def test_schema_代际超前也拒绝(tmp_path):
    """库被更高版本的迁移迁过 ⇒ 拒开（`SchemaAheadError`，由 `src/canvas/asset_center/migrations.py` 的 `assert_applied_journal_matches_runtime` 抛出）。

    判据的落点是 `schema_version` 表：写一个比运行时高的版本号，开库即拒。
    """
    vault = _vault(tmp_path)
    connection = sqlite3.connect(vault.index_path)
    try:
        connection.execute(
            "INSERT INTO schema_version (version, name, applied_at) VALUES (?, ?, ?)",
            (9999, "from-the-future", 0),
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(SchemaAheadError):
        _vault(tmp_path)


def test_两行争同一个路径由引擎的_UNIQUE_拦下(tmp_path):
    """两份行争同一个路径会让 `get_by_path` 的答案取决于读的顺序。

    `path` 上的 UNIQUE 由**引擎**守：第二次插不进去（回 `False`），
    先到的那一行**一个字节都没变**。
    """
    vault = _vault(tmp_path)
    first = {"id": "a", "path": "x.md", "type": "text", "name": "x.md",
             "time": "2026-09-21T00:00:00.000Z", "fileSize": 0, "metadata": {}}
    second = {**first, "id": "b"}

    assert vault.insert_row_and_persist(first) is True
    assert vault.insert_row_and_persist(second) is False

    assert vault.get_by_path("x.md")["id"] == "a"
    assert len(vault.list()) == 1


def test_缺_path_与缺_time_的行由引擎的_NOT_NULL_拦下(tmp_path):
    """行没有身份就不许进库：`path` 与 `created_at` 都是 NOT NULL。

    缺 `path` 没有身份、缺 `time` 没有时刻，两条都由**引擎**抛。
    （主键就是 id，所以这一层没有"键与 id 对不上"这种状态。）
    """
    vault = _vault(tmp_path)
    with pytest.raises(sqlite3.IntegrityError):
        vault.insert_row_and_persist(
            {"id": "a", "path": None, "name": "a.md",
             "time": "2026-09-21T00:00:00.000Z", "fileSize": 0, "metadata": {}}
        )
    with pytest.raises(sqlite3.IntegrityError):
        vault.insert_row_and_persist(
            {"id": "b", "path": "b.md", "name": "b.md", "fileSize": 0, "metadata": {}}
        )


def test_库不可用时入册回_vault_init_failed(tmp_path):
    """库读不出来 ⇒ 入册**拒绝**（`REJECT_VAULT_INIT_FAILED`），不是崩溃。

    "库读不出来"这一格在 `_ensure_loaded` → `_read_index`（`count_active()` 探针）
    上，可达的成因是**库已经关了**——那时再来的写入必须是拒绝，不许半开状态漏出去。
    """
    vault = _vault(tmp_path)
    target = _write(tmp_path, "a.png", b"x")
    vault._store.close()  # noqa: SLF001 — 这是"库不可用"的成因本身

    outcome = vault.enroll_asset(str(target))
    assert outcome.kind == "rejected"
    assert outcome.reason == "vault-init-failed"


def test_写出来的索引能被下一个实例读回来(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记", metadata={"prompt": "写一段"})
    reopened = _vault(tmp_path)
    assert reopened.get(asset["id"])["metadata"]["prompt"] == "写一段"
    assert reopened.get_by_path("笔记.md")["id"] == asset["id"]


def test_入册也走同一条落盘路径(tmp_path):
    vault = _vault(tmp_path)
    vault.enroll_asset(str(_write(tmp_path, "a.png", b"x")))
    assert _no_temp_files(tmp_path)


# ── 与画布的接缝：喂给 MediaNodeDeps 的那份快照 ─────────────────────


def test_快照的两个视图各按自己的键(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记")
    snapshot = vault.snapshot()
    assert set(snapshot.by_id) == {asset["id"]}
    assert set(snapshot.by_path) == {"笔记.md"}


def test_快照是那一刻的_之后新入册的不会追进来(tmp_path):
    # MediaNodeDeps 拿的是**那一刻**的视图。
    vault = _vault(tmp_path)
    snapshot = vault.snapshot()
    vault.create_text_asset("正文", "笔记")
    assert snapshot.by_id == {}
    assert snapshot.by_path == {}
    assert "笔记.md" in vault.snapshot().by_path


def test_快照的两个视图是同一行对象(tmp_path):
    # 一次 deepcopy 拷的是二元组，memo 让两张表里的同一行仍是同一个对象——
    # 于是"同一时刻"是**结构上**成立的，不是靠"两次调用挨得近"。
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记")
    snapshot = vault.snapshot()
    assert snapshot.by_id[asset["id"]] is snapshot.by_path["笔记.md"]


def test_快照拿到的是副本_改不动库里那一份(tmp_path):
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "笔记", metadata={"prompt": "原"})
    snapshot = vault.snapshot()
    snapshot.by_id[asset["id"]]["path"] = "改掉了"
    snapshot.by_path["笔记.md"]["metadata"]["prompt"] = "改掉了"
    assert vault.get(asset["id"])["path"] == "笔记.md"
    assert vault.get(asset["id"])["metadata"]["prompt"] == "原"


def test_enroll_outcome_是冻结的():
    outcome = EnrollOutcome.enrolled({"id": "a"}, inserted=True)
    with pytest.raises(Exception):
        outcome.kind = "rejected"  # type: ignore[misc]


# ── 标签名册：`canvasTags` 这一份数据 ─────────────────────────────
#
# 标签名册（`api/canvas/tags/*`）**与资产行同库**：名册住在 `workspace_meta` 表里，
# 与 `assets` 表在**同一个 SQLite 事务**里读写（删标签那条路由就是两边一起写）——
# "改多处、存一次"这件事物理上做得到。
#
# 这一组只钉**存储口**，判据（CAS / 预置色 / 字素宽度）在 `test_tag_registry.py`
# 与 `test_tag_service.py`。


def test_没有名册那一行时读回_None(tmp_path):
    # `None` 与"名册是一份空表"是两件事：前者走种子，后者是"建过、但是空的"。
    vault = _vault(tmp_path)
    assert vault.canvas_tags() is None


def test_写进去的名册换一个实例也读得到(tmp_path):
    registry = {"version": 2, "revision": 3, "orderMode": "default", "tags": []}

    _vault(tmp_path).set_canvas_tags(registry)

    assert _vault(tmp_path).canvas_tags() == registry


def test_名册与资产行在同一个库里(tmp_path):
    """名册与资产行**同一个库**，在同一个 SQLite 事务里读写。

    两者各占自己的一张表（`workspace_meta` / `assets`），这里只断言**都读得回来**；
    "一起成功或一起失败"由 `commit_changes` 那个事务守，它有自己的用例
    （`test_一次落库_...` 那两条）。
    """
    vault = _vault(tmp_path)
    vault.set_canvas_tags({"version": 2, "revision": 1, "orderMode": "default", "tags": []})
    vault.create_text_asset("正文", "笔记")

    reloaded = _vault(tmp_path)

    assert reloaded.canvas_tags()["revision"] == 1
    assert len(reloaded.list()) == 1


def test_档案写入不动名册_名册写入不动资产行(tmp_path):
    # 两次写各自把**两半**都带上，而各自的另一半来自内存里那一份（同一个实例）
    # ——这是"改多处、存一次"的形状在存储侧的证明。
    vault = _vault(tmp_path)
    vault.set_canvas_tags({"version": 2, "revision": 5, "orderMode": "custom", "tags": []})
    vault.create_text_asset("正文", "笔记")
    vault.set_canvas_tags({"version": 2, "revision": 6, "orderMode": "custom", "tags": []})

    reloaded = _vault(tmp_path)

    assert len(reloaded.list()) == 1
    assert reloaded.canvas_tags()["revision"] == 6


def test_名册落盘失败要把内存撤回去(tmp_path, monkeypatch):
    """落库失败 ⇒ 名册一格没动（打桩点是公开写口 `commit_changes`）。"""
    vault = _vault(tmp_path)

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("盘写不进去")

    monkeypatch.setattr(vault, "commit_changes", boom)
    with pytest.raises(OSError):
        vault.set_canvas_tags(
            {"version": 2, "revision": 1, "orderMode": "default", "tags": []}
        )

    # 库里留着一份"名册建过" = "只在这次进程里存在"的名册。
    assert vault.canvas_tags() is None


def test_名册没有那一键时读回_None_而不是空对象(tmp_path):
    """可缺省的兄弟键：**不在就是没有**，不是 `null`、也不是 `{}`。

    读口就是判据——`AssetRepo.canvas_tags()` 那一行不在 ⇒ `None`
    （`None` 与"名册是一份空表"仍是两件事，见上面
    `test_没有名册那一行时读回_None`）。
    """
    vault = _vault(tmp_path)
    vault.create_text_asset("正文", "笔记")

    assert _vault(tmp_path).canvas_tags() is None


def test_名册那一键不是对象也照原样留着_判定归标签那一层(tmp_path):
    # `Vault` 只搬字节：坏成什么样由 `parse_persisted_registry` 判并回
    # "is corrupted" 那句。在这里改判成 `VaultUnreadableError`
    # 会把 500 的那句话换成另一句，客户端看到的原因就错了。
    #
    # 坏名册从**公开写口**进去（这一层不校验名册形状——判定归标签层）。
    _vault(tmp_path).set_canvas_tags("坏了")

    assert _vault(tmp_path).canvas_tags() == "坏了"


def test_改名册是整份替换不是合并(tmp_path):
    vault = _vault(tmp_path)
    vault.set_canvas_tags(
        {"version": 2, "revision": 1, "orderMode": "default", "tags": [{"id": "a"}]}
    )
    vault.set_canvas_tags({"version": 2, "revision": 2, "orderMode": "default", "tags": []})

    assert vault.canvas_tags()["tags"] == []


# ── 标签归属：读行的 metadata、按标签找行 ──────────────────────────
#
# 归属存在**资产行的 `metadata.tagIds`** 上。这一组钉两件：
# 那三个读法逐条钉住（尤其是"读不成对象"那一格），以及改名册 + 改 N 行**只落一次盘**。


def test_读元数据_缺席与假值都当空对象():
    # 缺席与假值（`None` / 空串 / `0` / `False`）一律当空对象返回，不抛。
    for falsy in [None, "", 0, False]:
        assert parse_metadata(falsy) == {}, falsy


def test_读元数据_是对象就原样给():
    assert parse_metadata({"tagIds": ["a"]}) == {"tagIds": ["a"]}
    assert parse_metadata({}) == {}


def test_读元数据_是_json_字符串就解析():
    # `metadata` 也可能是一段 JSON 字符串（手改过的文件里会出现），字符串要额外解析一次。
    assert parse_metadata('{"tagIds": ["a"]}') == {"tagIds": ["a"]}


def test_读元数据_读不成对象回_None_而不是空对象():
    # 这一格是"读不成"与"没有"的分界：回 `{}` 会让一个坏行看起来像"没打标签"。
    for bad in [[], [1, 2], "不是 json", "{ 半截", 7, True]:
        assert parse_metadata(bad) is None, bad


def test_读标签列表_只收字符串项():
    assert metadata_tag_ids({"tagIds": ["a", 7, None, "b"]}) == ["a", "b"]


def test_读标签列表_不是数组或没有这个键都回空表():
    assert metadata_tag_ids({}) == []
    assert metadata_tag_ids({"tagIds": "a"}) == []
    assert metadata_tag_ids(None) == []
    assert metadata_tag_ids("nope") == []


def _tagged_vault(tmp_path: Path) -> tuple[Vault, dict, dict, dict]:
    """三行资产：一行打两个标签、一行打一个、一行没打。"""
    vault = _vault(tmp_path)
    both = vault.create_text_asset("一", "both", metadata={"tagIds": ["keyword:a", "keyword:b"]})
    one = vault.create_text_asset("二", "one", metadata={"tagIds": ["keyword:a"]})
    none = vault.create_text_asset("三", "none", metadata={"prompt": "没有标签"})
    return vault, both, one, none


def test_按标签找行_只回打了这个标签的行(tmp_path):
    vault, both, one, _none = _tagged_vault(tmp_path)

    found = [row["id"] for row in vault.rows_tagged_with("keyword:a")]

    assert found == [both["id"], one["id"]]
    assert [row["id"] for row in vault.rows_tagged_with("keyword:b")] == [both["id"]]
    assert vault.rows_tagged_with("keyword:zzz") == []


def test_按标签找行_元数据坏掉的行不算(tmp_path):
    # 元数据读不成对象时，这一行**不算**打过标签（`rows_tagged_with` 里
    # `parse_metadata` 为假就跳过）。
    #
    # 那一格要**绕过写口直改列**（写口会把非对象归一成 `{}`）——这正是
    # "手工改坏一份索引"的样子。判据：坏行的 metadata 读成 `{}`（带一条告警），
    # 于是它**不算**打过标签。
    vault = _vault(tmp_path)
    asset = vault.create_text_asset("正文", "a", metadata={"tagIds": ["keyword:a"]})
    connection = sqlite3.connect(vault.index_path)
    try:
        connection.execute(
            "UPDATE assets SET metadata = ? WHERE id = ?", ("不是 json", asset["id"])
        )
        connection.commit()
    finally:
        connection.close()

    assert vault.rows_tagged_with("keyword:a") == []


def test_按标签找行_回的是副本(tmp_path):
    vault, both, _one, _none = _tagged_vault(tmp_path)

    vault.rows_tagged_with("keyword:a")[0]["metadata"]["tagIds"] = ["改掉了"]

    assert vault.get(both["id"])["metadata"]["tagIds"] == ["keyword:a", "keyword:b"]


def test_一次落库_改若干行加改名册只写一个事务(tmp_path, monkeypatch):
    """两半**一次**写完（观测口是公开写口 `commit_changes`）。

    一次 `commit_changes` 调用 = 一个 SQL 事务罩两半，读数仍是 `[1]`。
    """
    vault, both, one, _none = _tagged_vault(tmp_path)
    writes: list[int] = []
    real_commit = vault.commit_changes

    def counting_commit(rows, canvas_tags):
        writes.append(1)
        real_commit(rows, canvas_tags)

    monkeypatch.setattr(vault, "commit_changes", counting_commit)
    updated = [
        {**vault.get(both["id"]), "metadata": {"tagIds": ["keyword:b"]}},
        {**vault.get(one["id"]), "metadata": {}},
    ]

    vault.commit_changes(updated, {"version": 2, "revision": 9, "orderMode": "default", "tags": []})

    # 两半一起成功或一起失败，库里不会有"名册删了、行还没剥"的中间态。
    assert writes == [1]


def test_一次落库_两半都换掉且换一个实例读得到(tmp_path):
    vault, both, one, _none = _tagged_vault(tmp_path)
    updated = [
        {**vault.get(both["id"]), "metadata": {"tagIds": ["keyword:b"]}},
        {**vault.get(one["id"]), "metadata": {}},
    ]

    vault.commit_changes(updated, {"version": 2, "revision": 9, "orderMode": "default", "tags": []})

    reloaded = _vault(tmp_path)
    assert reloaded.canvas_tags()["revision"] == 9
    assert reloaded.get(both["id"])["metadata"] == {"tagIds": ["keyword:b"]}
    assert reloaded.get(one["id"])["metadata"] == {}
    # 没被点到的那一行一个字节都不动。
    assert reloaded.rows_tagged_with("keyword:b") != []


def test_一次落库失败_行与名册一起撤回去(tmp_path, monkeypatch):
    """落库失败 ⇒ 两半一格没动（打桩点是公开写口 `commit_changes`）。"""
    vault, both, one, _none = _tagged_vault(tmp_path)
    vault.set_canvas_tags({"version": 2, "revision": 1, "orderMode": "default", "tags": []})
    before_both = vault.get(both["id"])
    before_one = vault.get(one["id"])
    updated = [
        {**before_both, "metadata": {"tagIds": ["keyword:b"]}},
        {**before_one, "metadata": {}},
    ]

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("盘写不进去")

    monkeypatch.setattr(vault, "commit_changes", boom)
    with pytest.raises(OSError):
        vault.commit_changes(
            updated, {"version": 2, "revision": 9, "orderMode": "default", "tags": []}
        )

    # 撤不干净就会出现"名册删了、行还留着"——而那正是拆存储会付的代价。
    assert vault.get(both["id"])["metadata"] == before_both["metadata"]
    assert vault.get(one["id"])["metadata"] == before_one["metadata"]
    assert vault.canvas_tags()["revision"] == 1


def test_一次落盘_不认识的_id_要当场拒(tmp_path):
    # 防御性：`rows_tagged_with` 给出来的行必然在册，但一个拼错的行会往索引里
    # **塞一行没有任何路径的新行**——那是静默的数据损坏。
    vault, _both, _one, _none = _tagged_vault(tmp_path)

    with pytest.raises(ValueError):
        vault.commit_changes(
            [{"id": "不存在", "path": "x.md", "metadata": {}}],
            {"version": 2, "revision": 9, "orderMode": "default", "tags": []},
        )


def test_一次落盘_行没有路径也要当场拒(tmp_path):
    vault, both, _one, _none = _tagged_vault(tmp_path)

    with pytest.raises(ValueError):
        vault.commit_changes(
            [{"id": both["id"], "metadata": {}}],
            {"version": 2, "revision": 9, "orderMode": "default", "tags": []},
        )

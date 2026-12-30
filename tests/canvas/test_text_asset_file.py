"""`text_asset_file` 模块：粘贴文本建 `.md` 的行为契约。

本文件钉**手写的结构与边界**：

| 钉什么 |
|---|
| 基名 = 首行 → 清洗（12 字符上限、按代码点计数）→ 空则时间戳兜底 |
| 清洗的**三步替换**：违禁字符→空格、空白折叠（**不含** U+0085）、去前导点；两次去两端空白 |
| 写盘 = `wx` 独占（`O_EXCL`）；撞名加 `-2`、`-3`…；超过 100 次 → 400 文案 |
| 落盘字节 = UTF-8 **无 BOM、无换行翻译**（`newline=""`，按字符串原样写） |
| 入册失败 → 500 文案（含 reason 与路径） |
| 回执 `{ok:true, assetId, path}`，`assetId` = 入册那一行的 id、`path` = 实际写下去的相对路径 |
| 落工作区根、不在 `.stardust/texts/` |
| 越界闸：路径解析越界 → `"Path traversal detected"`；基名洗不出分隔符，**当前不可达**，仍保留该闸 |
"""

from datetime import datetime
from typing import Any

import pytest

from canvas.text_asset_file import (
    STARDUST_TEXTS_MAX_RENAME_ATTEMPTS,
    TextAssetEnrollFailedError,
    TextAssetNameCollisionsExhaustedError,
    TextAssetPathTraversalError,
    _resolve_under_workspace,
    create_text_asset_file,
    derive_text_asset_stem,
    sanitize_file_name,
    timestamp_fallback_name,
)
from canvas.vault import Vault


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


# ── sanitize_file_name ──────────────────────────────────────────


def test_普通名原样() -> None:
    assert sanitize_file_name("hello world") == "hello world"


def test_空与全空白_回空串() -> None:
    assert sanitize_file_name("") == ""
    assert sanitize_file_name("   ") == ""


def test_违禁字符换成空格并折叠() -> None:
    # `[\\/:*?"<>|\u0000-\u001f]` → " "，然后 `\s+` → " "。
    # 折叠后 19 字符 → 12 上限截断 → "a b c d e f"（截断点后去两端空白）。
    assert sanitize_file_name('a/b\\c:d*e?f"g<h>i|j') == "a b c d e f"


def test_控制字符与换行折叠成单空格() -> None:
    assert sanitize_file_name("a\tb\t\tc") == "a b c"
    assert sanitize_file_name("abc\ndef") == "abc def"
    assert sanitize_file_name("abc\rdef") == "abc def"
    assert sanitize_file_name("a\x00b\x01c") == "a b c"


def test_JS_空白类折叠_nbsp_但_x85_不算空白() -> None:
    # 空白折叠包含 \u00a0、**不含** \x85；Python `re` 的 `\s` 包含 \x85，
    # 因此必须用自定义字符类。
    assert sanitize_file_name("\u00a0\u00a0nb\u00a0sp") == "nb sp"
    assert sanitize_file_name("a\x85b") == "a\x85b"


def test_前导点去掉_中间点保留() -> None:
    assert sanitize_file_name("..hidden") == "hidden"
    assert sanitize_file_name(".....") == ""
    assert sanitize_file_name("a..b") == "a..b"
    assert sanitize_file_name("trailing...") == "trailing..."


def test_两端_JS_trim() -> None:
    assert sanitize_file_name("   padded   ") == "padded"


def test_十二字符上限_按代码点切() -> None:
    assert sanitize_file_name("1234567890123") == "123456789012"
    assert sanitize_file_name("café au lait") == "café au lait"  # 恰 12
    # 12 个代码点：9 个 ascii + 3 个 emoji（emoji 各算 1 个代码点，不是 2 个码元）。
    assert sanitize_file_name("abcdefghi😀😁😂x") == "abcdefghi😀😁😂"
    assert sanitize_file_name("标题很长的中文名字超过十二个字符") == "标题很长的中文名字超过十"


def test_上限截断后再_trim() -> None:
    # 前 12 个代码点以空格结尾 → 拼接后去两端空白。
    # "a b c d e f g" = 13 个代码点 → 切 12 → "a b c d e f " → 去空白 → "a b c d e f"。
    assert sanitize_file_name("a b c d e f g") == "a b c d e f"


# ── timestamp_fallback_name ─────────────────────────────────────


def test_时间戳兜底名_UTC_定宽() -> None:
    now = _utc("2026-09-21T12:34:56.789Z")
    assert timestamp_fallback_name(now) == "text-20260921-123456"


def test_时间戳兜底名_跨日边界() -> None:
    assert timestamp_fallback_name(_utc("1970-01-01T00:00:00.000Z")) == "text-19700101-000000"
    assert timestamp_fallback_name(_utc("2026-12-31T23:59:59.999Z")) == "text-20261231-235959"


def test_时间戳兜底名_默认取当前_UTC() -> None:
    """不传 `now` 即取当前 UTC 时间——形状断言，不钉具体值。"""
    assert timestamp_fallback_name().startswith("text-")
    assert len(timestamp_fallback_name()) == len("text-20260921-123456")


# ── derive_text_asset_stem ──────────────────────────────────────


def test_基名取首行() -> None:
    assert derive_text_asset_stem("标题行\n正文第一段") == "标题行"
    assert derive_text_asset_stem("no newline single line") == "no newline s"  # 12 代码点截断


def test_首行含_CR_按违禁字符洗掉() -> None:
    # split("\n", 1) 只按 `\n` 切——"abc\r" 是首行；\r 属 \u0000-\u001f → 空格 → trim。
    assert derive_text_asset_stem("abc\r\ndef") == "abc"


def test_首行洗不出名字_落时间戳兜底() -> None:
    now = _utc("2026-09-21T12:34:56.000Z")
    assert derive_text_asset_stem("", now) == "text-20260921-123456"
    assert derive_text_asset_stem("\n\n正文", now) == "text-20260921-123456"
    assert derive_text_asset_stem("....\n正文", now) == "text-20260921-123456"
    assert derive_text_asset_stem("a/b\\c:d", now) == "a b c d"


def test_非字符串_抛TypeError() -> None:
    """非字符串输入在服务层直接抛 TypeError（DTO 闸在路由层挡，服务层同抛不静默）。"""
    with pytest.raises(TypeError):
        derive_text_asset_stem(123)  # type: ignore[arg-type]


# ── _resolve_under_workspace 的不可达越界闸 ────────────────────


def test_越界闸_词法判据() -> None:
    from pathlib import Path

    workspace = Path("C:/ws")
    with pytest.raises(TextAssetPathTraversalError):
        _resolve_under_workspace(workspace, "../outside/x.md")
    with pytest.raises(TextAssetPathTraversalError):
        _resolve_under_workspace(workspace, "C:/win.ini")
    # 名字以 `..` 开头但不是越界段 → 放行（`a..b.md` 是正常文件名，vault 的越界判据相同）。
    assert _resolve_under_workspace(workspace, "a..b.md") == Path("C:/ws/a..b.md")


def test_越界闸_盘符_拒() -> None:
    from pathlib import Path

    with pytest.raises(TextAssetPathTraversalError):
        _resolve_under_workspace(Path("C:/ws"), "D:/other.md")


# ── create_text_asset_file ──────────────────────────────────────


def test_建件_落盘字节_UTF8_无翻译_回执三键(tmp_path: Any) -> None:
    vault = Vault(tmp_path, new_asset_id=lambda: "asset-0001")
    content = "标题行\n正文 line\n第三行\n"

    result = create_text_asset_file(vault, content)

    assert result == {
        "ok": True,
        "assetId": "asset-0001",
        "path": "标题行.md",
    }
    # 落盘字节：UTF-8 无 BOM、\n 不被翻译成 \r\n（按字符串原样写）。
    raw = (tmp_path / "标题行.md").read_bytes()
    assert raw == content.encode("utf-8")
    assert not raw.startswith(b"\xef\xbb\xbf")
    # 入册：行在 vault 里，type=text。
    row = vault.get_by_path("标题行.md")
    assert row is not None
    assert row["id"] == "asset-0001"
    assert row["type"] == "text"
    assert row["fileSize"] == len(content.encode("utf-8"))


def test_建件_撞名加_2_再撞加_3(tmp_path: Any) -> None:
    vault = Vault(tmp_path, new_asset_id=lambda: "asset-0001")
    (tmp_path / "标题.md").write_text("occupied", encoding="utf-8")
    (tmp_path / "标题-2.md").write_text("occupied", encoding="utf-8")

    result = create_text_asset_file(vault, "标题\n正文")

    assert result["path"] == "标题-3.md"  # 本体与 -2 都被占 → 落到 -3
    assert (tmp_path / "标题-3.md").read_bytes() == "标题\n正文".encode("utf-8")


def test_建件_撞名_写的是内容不是旧文件(tmp_path: Any) -> None:
    vault = Vault(tmp_path, new_asset_id=lambda: "asset-0001")
    (tmp_path / "x.md").write_text("old", encoding="utf-8")
    result = create_text_asset_file(vault, "x\nnew")
    assert result["path"] == "x-2.md"
    assert (tmp_path / "x.md").read_text(encoding="utf-8") == "old"


def test_建件_超过一百次撞名_抛_400_那句话(tmp_path: Any) -> None:
    """`STARDUST_TEXTS_MAX_RENAME_ATTEMPTS = 100`：`-2` … `-100` 全被占 →
    第 101 次撞名抛 `TextAssetNameCollisionsExhaustedError`，错误文案固定。"""
    vault = Vault(tmp_path)
    for suffix in ["", *[f"-{n}" for n in range(2, STARDUST_TEXTS_MAX_RENAME_ATTEMPTS + 2)]]:
        (tmp_path / f"Many{suffix}.md").write_text("occupied", encoding="utf-8")

    with pytest.raises(TextAssetNameCollisionsExhaustedError) as caught:
        create_text_asset_file(vault, "Many\ncontent")

    assert str(caught.value) == "同名文件太多，无法生成唯一名称：Many.md"
    # 没有覆盖任何既有文件（wx 语义：绝不覆盖）。
    assert (tmp_path / "Many.md").read_text(encoding="utf-8") == "occupied"


def test_建件_入册失败_抛_500_那句话(tmp_path: Any) -> None:
    """入册被拒（库不可用触发 `vault-init-failed`）→ 错误文案含 reason 与路径。

    "库不可用"的成因是**库已经关了**（关机路径 P6：关库前先确保没有在途写；这条用例守的正是
    "关掉之后来的那一次入册必须是拒绝，不是崩溃"）。
    """
    vault = Vault(tmp_path)
    vault._store.close()  # noqa: SLF001 — 这是"库不可用"的成因本身

    with pytest.raises(TextAssetEnrollFailedError) as caught:
        create_text_asset_file(vault, "broken\ncontent")

    assert str(caught.value) == (
        "文本资产入册失败（vault-init-failed）；文件已写入 broken.md，"
        "但对齐完成前不可用"
    )
    # 文件已落盘、只是没有行。
    assert (tmp_path / "broken.md").read_text(encoding="utf-8") == "broken\ncontent"


def test_建件_非字符串_TypeError(tmp_path: Any) -> None:
    vault = Vault(tmp_path)
    with pytest.raises(TypeError):
        create_text_asset_file(vault, None)  # type: ignore[arg-type]


def test_建件_空内容_时间戳兜底名(tmp_path: Any) -> None:
    vault = Vault(tmp_path)
    result = create_text_asset_file(vault, "")
    assert result["path"].startswith("text-")
    assert result["path"].endswith(".md")
    assert (tmp_path / result["path"]).read_bytes() == b""


def test_建件_撞名回执_assetId_是既有行的_id(tmp_path: Any) -> None:
    """盘上文件被删、行还在 → wx 建新文件，入册命中既有行（`inserted:false`），
    回执 assetId = **既有那一行**的 id（缓存快速路径）。"""
    vault = Vault(tmp_path, new_asset_id=lambda: "asset-0001")
    first = create_text_asset_file(vault, "dup\ncontent")
    (tmp_path / "dup.md").unlink()  # 只删盘、行还在

    second = create_text_asset_file(vault, "dup\ncontent2")

    assert second["assetId"] == first["assetId"] == "asset-0001"
    assert (tmp_path / "dup.md").read_text(encoding="utf-8") == "dup\ncontent2"

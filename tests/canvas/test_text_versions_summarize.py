"""summarize（C 族收尾件）服务层与机械拼装器单测。

路由层那半（DTO/状态码/错误体）在 `tests/server/test_text_versions_routes.py`；
这一层钉**三段降级链、声明优先（截 50 CJK）、统计兜底、活文档头窗**。每个断言
的"改坏了会怎么红"写在用例 docstring 里。

内容来源：本侧不出网调 LLM——声明优先（已存 title/note）＋统计兜底；端点形状
（三段降级／回体 `{title, note, wholeDocument}`／空守卫）按端点契约实现。
"""

from pathlib import Path
from typing import Any

import pytest

from canvas.text_versions import (
    SUMMARY_HEAD_BYTES,
    TextVersionNotFoundError,
    TextVersion,
    summarize_diff_mechanically,
    truncate_cjk,
)
from canvas.vault import Vault


def _service(workspace: Path) -> TextVersion:
    return TextVersion(Vault(workspace), workspace)


def _write(workspace: Path, name: str, text: str) -> Path:
    """写文件不换行翻译（快照哈希按字面字节，见 `test_text_versions_service._write` 同款 Why）。"""
    abs_path = workspace / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    with open(abs_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return abs_path


def _seed_asset(
    workspace: Path, name: str = "doc.md", content: str = "line1\nline2\n"
) -> dict[str, Any]:
    abs_path = _write(workspace, name, content)
    outcome = Vault(workspace).enroll_asset(str(abs_path))
    assert outcome.kind == "enrolled" and outcome.record is not None
    return outcome.record


# ── 三段降级 · 第一段：diff 支（total > 0）───────────────────────────


def test_summarize_diff支_统计兜底_逐字(tmp_path: Path) -> None:
    """两版有差异且无声明 → 机械统计句。改坏方向：句子模板换字／added-removed
    接反／contentBytes 换成 v1 的 → 红。字面值取自 `TextVersion.diff`
    的实际返回（"line1\\nline2\\n" → "line1\\nline2 changed\\nline3\\n" ⇒ +2/−1）。"""
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)
    service.save({"assetId": asset["id"]})
    _write(tmp_path, "doc.md", "line1\nline2 changed\nline3\n")
    v2 = service.save({"assetId": asset["id"]})["version"]

    result = service.summarize({"assetId": asset["id"], "versionId": v2["id"]})

    assert list(result.keys()) == ["title", "note", "wholeDocument"]
    assert result["title"] == "改动 +2 −1"
    assert result["note"] == "＋2 行，−1 行，26 字节"
    assert result["wholeDocument"] is False


def test_summarize_diff支_声明优先(tmp_path: Path) -> None:
    """目标版本存了 title/note → 声明值直接回，不动统计句。改坏方向：声明被统计句
    顶掉 / noteSource 混进判断 → 红。"""
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)
    service.save({"assetId": asset["id"]})
    _write(tmp_path, "doc.md", "line1\nline2 changed\nline3\n")
    v2 = service.save(
        {"assetId": asset["id"], "title": "补第三章", "note": "新增第三章并改写第二章结尾"}
    )["version"]

    result = service.summarize({"assetId": asset["id"], "versionId": v2["id"]})

    assert result == {"title": "补第三章", "note": "新增第三章并改写第二章结尾", "wholeDocument": False}


def test_summarize_声明截50_CJK(tmp_path: Path) -> None:
    """声明 note 截到 ≤50 个 CJK 字，截点=第 50 个汉字处（非汉字字符随行保留、
    不补位）。截断只作用于 summarize 回体，库里存的 note 全文不动（#53 范围阀）。
    改坏方向：截 60 / 截 50 个码点（把 ABC 算进去）→ 红。"""
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)
    service.save({"assetId": asset["id"]})
    declared = "汉" * 45 + "ABC" + "字" * 10
    v2 = service.save({"assetId": asset["id"], "note": declared})["version"]

    result = service.summarize({"assetId": asset["id"], "versionId": v2["id"]})

    assert result["note"] == "汉" * 45 + "ABC" + "字" * 5
    # 库里不动：行上仍是全文
    assert service.get(v2["id"])["note"] == declared


def test_summarize_整50_CJK_不截(tmp_path: Path) -> None:
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)
    service.save({"assetId": asset["id"]})
    declared = "字" * 50
    v2 = service.save({"assetId": asset["id"], "note": declared})["version"]

    result = service.summarize({"assetId": asset["id"], "versionId": v2["id"]})

    assert result["note"] == "字" * 50


def test_summarize_baseVersionId_空串_按转换语义跳过diff(tmp_path: Path) -> None:
    """`baseVersionId` 为空串 → 空值回退不收、真值判断判假 → 跳过 diff 落
    target 头窗支（`src/canvas/text_versions.py` 的 `TextVersion.summarize`
    的空值回退＋真值判断两半）。改坏方向：把空串当有效 base 去 diff
    （→ 404）→ 红。"""
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)
    v1 = service.save({"assetId": asset["id"]})["version"]

    result = service.summarize(
        {"assetId": asset["id"], "versionId": v1["id"], "baseVersionId": ""}
    )

    assert result["wholeDocument"] is True
    assert result["title"] == "初始版本"


def test_summarize_versionId查无_404(tmp_path: Path) -> None:
    """`src/canvas/text_versions.py` 的 `TextVersion.summarize` 按
    `versionId` 查行，查无即抛 `TextVersionNotFoundError`（路由层映射 404）。
    改坏方向：静默按无 target 走活文档支 → 红。"""
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)

    with pytest.raises(TextVersionNotFoundError):
        service.summarize({"assetId": asset["id"], "versionId": "no-such-id"})


# ── 三段降级 · 第二段：target 头窗支 ─────────────────────────────────


def test_summarize_target头窗支_统计兜底_全文句(tmp_path: Path) -> None:
    """单版（无 base 可 diff）→ readContent 头窗 → `全文 N 字节`。改坏方向：
    wholeDocument 回 False（diff 支的值）→ 红。"""
    content = "line1\nline2\n"
    asset = _seed_asset(tmp_path, content=content)
    service = _service(tmp_path)
    v1 = service.save({"assetId": asset["id"]})["version"]

    result = service.summarize({"assetId": asset["id"], "versionId": v1["id"]})

    assert result == {
        "title": "初始版本",
        "note": f"全文 {len(content.encode('utf-8'))} 字节",
        "wholeDocument": True,
    }


def test_summarize_target头窗支_声明优先_wholeDocument仍True(tmp_path: Path) -> None:
    """声明优先不分支——头窗支里声明照样赢，但 wholeDocument 该支恒 True
    （`src/canvas/text_versions.py` 的 `summarize_document_mechanically`）。
    改坏方向：声明存在时 wholeDocument 回 False → 红。"""
    asset = _seed_asset(tmp_path, content="第一章\n第二章\n")
    service = _service(tmp_path)
    v1 = service.save(
        {"assetId": asset["id"], "title": "初稿", "note": "全书头两章"}
    )["version"]

    result = service.summarize({"assetId": asset["id"], "versionId": v1["id"]})

    assert result == {"title": "初稿", "note": "全书头两章", "wholeDocument": True}


# ── 三段降级 · 第三段：活文档头窗支 ──────────────────────────────────


def test_summarize_活文档支_无版本_按path引用(tmp_path: Path) -> None:
    """不带 versionId、盘上无任何版本 → readCurrentHead 活文档支。改坏方向：
    字节数取头窗长而非 stat 全文长 → 红（下面内容 > 头窗也不炸）。"""
    content = "初" * 20000  # 40000 字节 > SUMMARY_HEAD_BYTES(24576)
    asset = _seed_asset(tmp_path, content=content)
    service = _service(tmp_path)

    result = service.summarize({"path": asset["path"]})

    assert result == {
        "title": "初始版本",
        "note": f"全文 {len(content.encode('utf-8'))} 字节",
        "wholeDocument": True,
    }


def test_read_current_head_截断与UTF8边界(tmp_path: Path) -> None:
    """`src/canvas/text_versions.py` 的 `TextVersion.read_current_head`：
    小文件整读、大文件截断标记、窗口切在多字节中间时回退到合法边界。
    改坏方向：truncated 取反／边界切出 U+FFFD → 红。"""
    workspace = tmp_path
    service = _service(workspace)

    small = _write(workspace, "small.md", "hello")
    asset_small = Vault(workspace).enroll_asset(str(small)).record
    head = service.read_current_head({"assetId": asset_small["id"]}, SUMMARY_HEAD_BYTES)
    assert head == {"head": "hello", "truncated": False}

    big_text = "a" * 24575 + "汉" * 100  # 24576 字节处正好切在"汉"中间
    big = _write(workspace, "big.md", big_text)
    asset_big = Vault(workspace).enroll_asset(str(big)).record
    head = service.read_current_head({"assetId": asset_big["id"]}, SUMMARY_HEAD_BYTES)
    assert head["head"] == "a" * 24575
    assert head["truncated"] is True
    assert len(head["head"].encode("utf-8")) == 24575


def test_get_latest_version_id_空与最新(tmp_path: Path) -> None:
    """`src/canvas/text_versions.py` 的 `TextVersion.get_latest_version_id`：
    无行回 None；有行回 `createdAt` DESC、`seq` DESC 最先那条。
    改坏方向：回最早一条 → 红。"""
    asset = _seed_asset(tmp_path)
    service = _service(tmp_path)

    assert service.get_latest_version_id({"assetId": asset["id"]}) is None

    service.save({"assetId": asset["id"]})
    first = service.save({"assetId": asset["id"]})["version"]
    second = service.save({"assetId": asset["id"]})["version"]

    latest = service.get_latest_version_id({"assetId": asset["id"]})
    assert latest in (first["id"], second["id"])
    rows = Vault(tmp_path).text_versions()
    assert latest == max(rows.values(), key=lambda row: (row["createdAt"], row["seq"]))["id"]


# ── 机械拼装器（纯函数）───────────────────────────────────────────────


def test_拼装器_diff支_空diff文本守卫回零体() -> None:
    """`src/canvas/text_versions.py` 的 `summarize_diff_mechanically`：空 diff
    文本守卫回零体 `{title:"", note:"", wholeDocument:false}`，整段跳声明跳统计。
    改坏方向：守卫漏写 → 回机械句 → 红。（渲染器 `_render_diff_text_for_summary`
    在 `rendered < total_hunks` 时补 "未展示" 行，所以真空文本当且仅当 hunks 空
    且 `total_hunks=0`；服务链上 `total>0` 到不了这里，此守卫是纯函数上的防御位，
    直接在纯函数上钉。）"""
    result = summarize_diff_mechanically(
        hunks=[], total_hunks=0, added_lines=1, removed_lines=1, content_bytes=26, target=None
    )

    assert result == {"title": "", "note": "", "wholeDocument": False}


def test_拼装器_文档支_空头守卫回零体() -> None:
    """`src/canvas/text_versions.py` 的 `summarize_document_mechanically`：
    空头守卫回零体——wholeDocument 是 True（该支标记）。
    改坏方向：按 diff 支回 False → 红。"""
    from canvas.text_versions import summarize_document_mechanically

    result = summarize_document_mechanically(head="  ", truncated=False, content_bytes=0, target=None)

    assert result == {"title": "", "note": "", "wholeDocument": True}


def test_truncate_cjk_边界() -> None:
    """截 50 执行器：恰好 50 不动；超了在第 50 个汉字处整段砍（不等 ASCII
    补位）。改坏方向：把非汉字也算进 50 → 红。"""
    assert truncate_cjk("字" * 50, 50) == "字" * 50
    assert truncate_cjk("字" * 51, 50) == "字" * 50
    assert truncate_cjk("汉" * 45 + "ABC" + "字" * 10, 50) == "汉" * 45 + "ABC" + "字" * 5
    assert truncate_cjk("ABC", 50) == "ABC"
    assert truncate_cjk("", 50) == ""

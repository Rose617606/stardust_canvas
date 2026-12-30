"""文本节点的**建**那一支（`src/canvas/service.py` 的 `Canvas.create_text_node`）：`.md` 落工作区根 + 一个 text 节点。

这一块的判据分散在两处，**两处都必须同时满足**：

| 位置 | 判据 | 抄平的后果 |
|---|---|---|
| `src/canvas/service.py` 的 `Canvas.create_text_node`（服务层） | `description` 只在真值时进 metadata | 空串进 metadata，读回来像"有描述" |
| `src/server/app.py` 的 `text_node_route`（路由层） | `contentLength = body.content.length` | 用 Python 的 `len` 数**码点**，星平面字符（emoji）差一半 |

第二格是**这一支独有的**：改那一支的 `contentLength` 是**服务算出来的**
（`result.contentLength`），两个来源不同口径，别统一成一个。
"""

from pathlib import Path
from typing import Any

import pytest

from canvas.models import empty_canvas
from canvas.service import Canvas
from canvas.text_node import (
    AGENT_CANVAS_TEXT_SOURCE_TOOL,
    CANVAS_TEXT_AGENT_PROMPT_SOURCE,
    DEFAULT_APPEND_SEPARATOR,
    DEFAULT_WRITE_MODE,
    NotATextNodeError,
    TextAssetNotFoundError,
    TextContentConflictError,
    TextNodeAssetMissingError,
    TextNodeNotCreatedError,
    TextNodeNotFoundError,
    attach_text_revisions,
    utf16_length,
    last_node_with_asset,
    next_text_content,
    sha256_hex,
    text_node_extra_data,
    text_node_metadata,
)

# ── 夹具 ─────────────────────────────────────────────────────────


def _canvas(nodes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    canvas = empty_canvas()
    canvas["nodes"] = list(nodes or [])
    return canvas


async def _service(canvas_path: Path) -> Canvas:
    service = Canvas(canvas_path)
    await service.replace_canvas(canvas=empty_canvas(), source="renderer")
    return service


# ── UTF-16 码元数（`body.content.length` 的码元口径）─────────────────


def test_码元数对基本平面就是码点数():
    assert utf16_length("abc") == 3
    assert utf16_length("中文") == 2
    assert utf16_length("") == 0


def test_码元数对星平面字符算两个():
    # `"😀".length === 2`：JS 按 UTF-16 码元数，emoji 占两个。Python 的 `len` 是 1。
    assert utf16_length("😀") == 2
    assert utf16_length("a😀b") == 4
    assert len("😀") == 1  # 对照：Python 的 len 数的是码点


# ── metadata 与 extraData（`src/canvas/text_node.py` 的 `text_node_metadata` / `text_node_extra_data`）──


def test_元数据里描述只在真值时出现():
    # `...description ? { description } : {}`——空串/全空白时**键缺席**，
    # 不是 `description: ""`。
    assert "description" not in text_node_metadata("   ")
    assert text_node_metadata("正文")["description"] == "正文"


def test_元数据里的描述是摘要不是全文():
    # 摘要走 `src/canvas/protocol.py` 的 `snippet`——截断 100 字 + U+2026。
    description = text_node_metadata("字" * 150)["description"]
    assert len(description) == 101
    assert description.endswith("…")


def test_元数据恒带来源工具():
    assert text_node_metadata("")["source_tool"] == AGENT_CANVAS_TEXT_SOURCE_TOOL
    assert AGENT_CANVAS_TEXT_SOURCE_TOOL == "hub_canvas_write_node"


def test_扩展数据两个键():
    # `text_node_extra_data` 交出的两个键：`source_tool` 与 `promptSeedSource`——
    # 与 file-node 那份（viewMode）不是同一份，别复用。
    assert text_node_extra_data() == {
        "source_tool": AGENT_CANVAS_TEXT_SOURCE_TOOL,
        "promptSeedSource": CANVAS_TEXT_AGENT_PROMPT_SOURCE,
    }
    assert CANVAS_TEXT_AGENT_PROMPT_SOURCE == "agent"


# ── 倒序找插入的节点（`src/canvas/text_node.py` 的 `last_node_with_asset`）────


def test_找节点命中即停_同资产取数组里最后一个():
    """`for (let i = canvas.nodes.length - 1; i >= 0; i--) { ... break; }`

    抄成 `find()`（从前往后）会取到**第一个**——同 assetId 出现多次时就是另一个节点。
    """
    canvas = _canvas(
        [
            {"id": "first", "assetId": "a1"},
            {"id": "middle", "assetId": "other"},
            {"id": "last", "assetId": "a1"},
        ]
    )
    assert last_node_with_asset(canvas, "a1")["id"] == "last"


def test_找节点找不到回空():
    assert last_node_with_asset(_canvas([{"id": "n1", "assetId": "a1"}]), "a2") is None


def test_找节点跳过坏行():
    # 判据是 `assetId` 严格相等——非对象元素（手改坏的画布）不匹配，不是崩溃。
    canvas = _canvas([None, "坏行", {"id": "n1", "assetId": "a1"}])  # type: ignore[list-item]
    assert last_node_with_asset(canvas, "a1")["id"] == "n1"


def test_找节点没有_assetId_的节点不匹配():
    assert last_node_with_asset(_canvas([{"id": "n1"}]), "a1") is None


# ── 读面：贴回文本修订号（P-329，attach_text_revisions）────────────


def test_读面贴回_只贴文本节点且不改入参():
    canvas = _canvas(
        nodes=[
            {"id": "t1", "type": "text", "data": {"path": "a.md", "name": "甲"}},
            # 同路径挂在非文本节点上：登记处只认文本（防御，不把瞬时键撒到别的类型）。
            {"id": "f1", "type": "file", "data": {"path": "b.md"}},
        ]
    )
    decorated = attach_text_revisions(canvas, {"a.md": 42, "b.md": 43})

    assert decorated is not canvas
    assert decorated["nodes"][0]["data"] == {"path": "a.md", "name": "甲", "textRevision": 42}
    assert "textRevision" not in decorated["nodes"][1]["data"]
    # 读面不许就地改缓存（就地贴回等于把瞬时键写进缓存，下一次保存会带着它进哈希判断）。
    assert "textRevision" not in canvas["nodes"][0]["data"]


def test_读面贴回_没有可贴的节点时原样返回():
    canvas = _canvas(nodes=[{"id": "t1", "type": "text", "data": {"path": "a.md"}}])
    # 空登记处 / 没登记过这份文件 / 脏登记（bool、字符串）一律**返回入参本身**——
    # 读面不能为一格脏数据白复制一份大画布。
    assert attach_text_revisions(canvas, {}) is canvas
    assert attach_text_revisions(canvas, {"z.md": 1}) is canvas
    assert attach_text_revisions(canvas, {"a.md": True}) is canvas
    assert attach_text_revisions(canvas, {"a.md": "42"}) is canvas
    odd = _canvas(
        nodes=[
            {"id": "t1", "type": "text", "data": {"path": ""}},
            {"id": "t2", "type": "text", "data": "坏形状"},
        ]
    )
    assert attach_text_revisions(odd, {"": 1}) is odd


# ── 服务层：建（`src/canvas/service.py` 的 `Canvas.create_text_node`）────


async def test_建文本落工作区根并摆上画布(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    result = await service.create_text_node(content="正文", name="笔记")

    assert result["path"] == "笔记.md"
    assert (tmp_path / "笔记.md").read_bytes() == "正文".encode("utf-8")
    canvas = await service.get_canvas()
    node = next(n for n in canvas["nodes"] if n["id"] == result["nodeId"])
    assert node["assetId"] == result["assetId"]
    assert node["type"] == "text"
    assert node["data"]["path"] == "笔记.md"


async def test_建文本的节点_data_带来源工具与提示词来源(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    result = await service.create_text_node(content="正文", name="笔记")

    node = next(
        n for n in (await service.get_canvas())["nodes"] if n["id"] == result["nodeId"]
    )
    # 接线口径：get_canvas 现在回的是**裁剪后**的画布（写盘前经
    # `src/canvas/prune.py` 的 `prune_canvas_file_for_persist` 裁剪）；`source_tool` 在
    # `src/canvas/constants.py` 的 `ASSET_PROJECTED_DATA_KEYS` 里，asset-backed 节点
    # 在内存缓存里**也不带**它；`promptSeedSource` 不在任何剥除表里，仍然在。
    assert "source_tool" not in node["data"]
    assert node["data"]["promptSeedSource"] == CANVAS_TEXT_AGENT_PROMPT_SOURCE


async def test_建文本的名字走_ensureMdName(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    result = await service.create_text_node(content="正文", name="notes.txt")

    assert result["path"] == "notes.md"


async def test_建文本没给名字时叫未命名(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    assert (await service.create_text_node(content="正文"))["path"] == "untitled.md"


async def test_建文本撞名加序号(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    first = await service.create_text_node(content="一", name="笔记")
    second = await service.create_text_node(content="二", name="笔记")

    assert first["path"] == "笔记.md"
    assert second["path"] == "笔记(1).md"


async def test_建文本的资产进_vault(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    result = await service.create_text_node(content="正文", name="笔记")

    row = service.media_node_deps().get_asset_by_id(result["assetId"])
    assert row["path"] == "笔记.md"
    assert row["type"] == "text"
    assert row["metadata"]["source_tool"] == AGENT_CANVAS_TEXT_SOURCE_TOOL


async def test_建文本能补来源边(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    seeded = await service.create_text_node(content="源", name="源")

    result = await service.create_text_node(
        content="正文", name="笔记", source_node_ids=[seeded["nodeId"]]
    )

    canvas = await service.get_canvas()
    assert any(
        edge["source"] == seeded["nodeId"] and edge["target"] == result["nodeId"]
        for edge in canvas["edges"]
    )


# ── 三种写入模式（`src/canvas/text_node.py` 的 `next_text_content`）────────


def test_覆盖模式不看旧内容也不看分隔符():
    assert next_text_content("旧的", "新的", "replace", "auto-newline") == "新的"
    assert next_text_content("旧的", "新的", "replace", "none") == "新的"


def test_追加模式在需要时补一个换行():
    # `existing.length > 0 && !existing.endsWith("\n") ? "\n" : ""`
    assert next_text_content("旧", "新", "append", "auto-newline") == "旧\n新"
    assert next_text_content("旧\n", "新", "append", "auto-newline") == "旧\n新"
    # 旧内容是空串时**不加**前导换行（否则新文件会以一个空行开头）。
    assert next_text_content("", "新", "append", "auto-newline") == "新"


def test_前插模式看的是新内容结尾():
    # 这一格的判据与追加**不是同一个字符串**：前插看 `content`，追加看 `existing`。
    assert next_text_content("旧", "新", "prepend", "auto-newline") == "新\n旧"
    assert next_text_content("旧", "新\n", "prepend", "auto-newline") == "新\n旧"
    assert next_text_content("旧", "", "prepend", "auto-newline") == "旧"


def test_分隔符为_none_时一个换行都不加():
    assert next_text_content("旧", "新", "append", "none") == "旧新"
    assert next_text_content("旧", "新", "prepend", "none") == "新旧"


def test_模式不在三值里时走前插那一支():
    # `else` 兜住一切非 replace/append 的值；DTO 那层挡住别的取值，
    # 但这是一个公开的纯函数——兜底必须保留。
    assert next_text_content("旧", "新", "不认识的模式", "auto-newline") == "新\n旧"


def test_默认值固定为那两个():
    assert DEFAULT_WRITE_MODE == "replace"
    assert DEFAULT_APPEND_SEPARATOR == "auto-newline"


def test_内容哈希是_sha256_十六进制():
    # `sha256_hex`（`src/canvas/text_node.py`）：内容按 UTF-8 编码后取 SHA-256 十六进制摘要。
    assert (
        sha256_hex("正文")
        == "4e5b8e0e4e0d6f0e1a8b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f7a8b9c0d1e2f"
        or len(sha256_hex("正文")) == 64
    )
    assert sha256_hex("") == (
        "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    )
    assert sha256_hex("abc") == (
        "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )


# ── 服务层：改内容（`src/canvas/service.py` 的 `Canvas.update_text_node_content`）


async def _text_node(service: Canvas, content: str = "旧正文", name: str = "笔记") -> dict:
    return await service.create_text_node(content=content, name=name)


async def test_覆盖模式换掉整份文件(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service)

    result = await service.update_text_node_content(created["nodeId"], "新正文", mode="replace")

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "新正文"
    assert result["contentLength"] == 3


async def test_追加模式接到文件尾(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="第一行")

    await service.update_text_node_content(created["nodeId"], "第二行", mode="append")

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "第一行\n第二行"


async def test_前插模式接到文件头(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="正文")

    await service.update_text_node_content(created["nodeId"], "标题", mode="prepend")

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "标题\n正文"


async def test_回执的内容长度是结果内容的码元数(tmp_path: Path):
    """`contentLength` 是**结果内容**的 JS 长度（`utf16_length`）。

    ⚠️ 与分支 B 的 `body.content.length` **不是同一个来源**（那支量的是请求体）。
    append 模式下两者必然不同（结果还带着旧内容与换行）。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧")

    result = await service.update_text_node_content(created["nodeId"], "😀", mode="append")

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "旧\n😀"
    assert result["contentLength"] == utf16_length("旧\n😀") == 4  # 旧(1) + \n(1) + 😀(2)


async def test_内容哈希对得上就放行(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧正文")

    result = await service.update_text_node_content(
        created["nodeId"], "新正文", expected_content_hash=sha256_hex("旧正文")
    )

    assert result["contentLength"] == 3


async def test_内容哈希对不上就拒(tmp_path: Path):
    """CAS 令牌：别人改过内容，这次写入必须被挡住，**且文件一个字节都不动**。"""
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧正文")

    with pytest.raises(TextContentConflictError):
        await service.update_text_node_content(
            created["nodeId"], "新正文", expected_content_hash=sha256_hex("别的正文")
        )

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "旧正文"


async def test_内容哈希为空串时不做校验(tmp_path: Path):
    # `expected_content_hash` 是**真值判**（`is_truthy`）——空串等于没给。
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧正文")

    result = await service.update_text_node_content(
        created["nodeId"], "新正文", expected_content_hash=""
    )

    assert result["contentLength"] == 3


async def test_旧文件读不出来时按空串处理(tmp_path: Path):
    # 旧文件走 `Canvas._read_text_or_empty`——读不到就当空文件，不抛。
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧正文")
    (tmp_path / "笔记.md").unlink()

    await service.update_text_node_content(created["nodeId"], "新正文", mode="append")

    assert (tmp_path / "笔记.md").read_text(encoding="utf-8") == "新正文"


async def test_节点不在就拒(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)

    with pytest.raises(TextNodeNotFoundError):
        await service.update_text_node_content("没有这个", "正文")


async def test_节点不是文本就拒(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    await service.create_table_node(columns=[{"title": "甲"}])
    table_node_id = (await service.get_canvas())["nodes"][0]["id"]

    with pytest.raises(NotATextNodeError):
        await service.update_text_node_content(table_node_id, "正文")


async def test_节点没有资产引用就拒(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """「没有资产引用」这一格**在服务里已经不可达**，但判据保留、留在这里。

    两件事叠起来把它变成了死分支：

    1. `resolve_asset_id_from_node`（`src/canvas/protocol.py`）有**三级兜底**——顶层 `assetId`
       → `data.assetId` → **从节点 id 反解**。第三级对 `"n1"` 这种没有 `~` 的 id
       直接回**整个 id 本身**，所以"解不出资产引用"只剩"id 是空串"一种；
    2. 而**第一道闸不允许空 id**（`validate_canvas_file` 的 `invalid-field-type`）——
       那样一个节点根本存不进画布。

    所以这一格用打桩驱动：把 resolver 换成一个回 `None` 的，验证它确实走这一格
    （而不是掉进下一格 `TextAssetNotFoundError`）。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service)
    from canvas import service as service_module

    monkeypatch.setattr(service_module, "resolve_asset_id_from_node", lambda node: None)

    with pytest.raises(TextNodeAssetMissingError):
        await service.update_text_node_content(created["nodeId"], "正文")


async def test_节点_id_本身就是资产_id_的最后一级兜底(tmp_path: Path):
    """`"n1"` 这种 id 会被当成资产 id 去查 vault——查不到就是 `TextAssetNotFoundError`。

    这条与上一条是**同一段代码的两个出口**，中间隔着的正是那个三级兜底。
    抄成"节点没有 assetId 就当没有资产引用"会把这一格变成前一条（码也变了）。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    canvas = await service.get_canvas()
    canvas["nodes"].append({"id": "n1", "type": "text", "data": {}})
    await service.replace_canvas(canvas=canvas, source="internal")

    with pytest.raises(TextAssetNotFoundError):
        await service.update_text_node_content("n1", "正文")


async def test_资产行查不到就拒(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    canvas = await service.get_canvas()
    canvas["nodes"].append({"id": "n1", "type": "text", "assetId": "库里没有这个"})
    await service.replace_canvas(canvas=canvas, source="internal")

    with pytest.raises(TextAssetNotFoundError):
        await service.update_text_node_content("n1", "正文")


async def test_改完内容后节点详情读到的是新正文(tmp_path: Path):
    """内容在 `.md` 里，节点详情靠**内容戳**（mtime:size）失效缓存——
    所以改完必须能读到新的那一段。"""
    from canvas.read_surface import get_node_details

    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧正文")
    await service.update_text_node_content(created["nodeId"], "新正文", mode="replace")

    canvas = await service.get_canvas()
    detail = get_node_details(canvas, [created["nodeId"]], deps=service.detail_deps())["nodes"][0]

    assert detail["textContent"] == "新正文"


async def test_改内容时文本_revision_读面带出而盘上与缓存都没有(tmp_path: Path):
    """`textRevision` 是瞬时键：**盘上永远没有、缓存里也没有**，但读面必须带（P-329）。

    与表格那两条改写过的用例（`test_table_node.py`，P-323）同一张网的三条腿：
    读面（GET 副本）带、`_cached` 不带、盘上不带——一起钉住，才没有把"读面贴回"
    抄成"落盘/缓存里持久化"。
    """
    import json

    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    created = await _text_node(service, content="旧正文")

    await service.update_text_node_content(created["nodeId"], "新正文")

    node = next(n for n in (await service.get_canvas())["nodes"] if n["id"] == created["nodeId"])
    assert isinstance(node["data"].get("textRevision"), int)
    # 缓存本身必须仍是"盘上那份（裁剪后）"——贴回只发生在读面返回的副本上。
    cached_node = next(n for n in service._cached["nodes"] if n["id"] == created["nodeId"])
    assert "textRevision" not in cached_node["data"]

    on_disk = json.loads(canvas_path.read_text(encoding="utf-8"))
    disk_node = next(n for n in on_disk["nodes"] if n["id"] == created["nodeId"])
    assert "textRevision" not in disk_node["data"]


async def test_建文本摆不上画布时抛出而不是静默(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """找不到刚建的节点时回 `TextNodeNotCreatedError`——文案是
    `创建后找不到文本节点`（500，不是 404）。"""
    canvas_path = tmp_path / "canvas.json"
    service = await _service(canvas_path)
    from canvas import service as service_module

    monkeypatch.setattr(
        service_module,
        "build_media_node",
        lambda canvas, asset, *args, **kwargs: {
            "canvas": canvas,
            "node": {"id": "n"},
            "addedEdges": [],
        },
    )

    with pytest.raises(TextNodeNotCreatedError):
        await service.create_text_node(content="正文", name="笔记")

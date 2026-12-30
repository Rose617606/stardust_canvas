"""表格节点：文档构造、名字派生、建成与换内容。

这一块最容易做错的是**四组判据**，每组都对应一种真实取值：

| 判据 | 用在哪 | 做错的后果 |
|---|---|---|
| `??`（只挡 null/undefined） | 列的 `type` | `type: ""` 被悄悄改成 `"text"` |
| `!= null` | 列的 `width` | `width: 0` 被吞掉 |
| `=== false` 严格判等 | 列的 `visible` | `visible: 0` 也被写成 `false` |
| JS 真值（`{}` 为真） | 落位 `position` | 给了 `{}` 却自己另算一个位置 |

另有三格是**既定的行为差异**，按现状保留：`.htable` 走裸写（不是原子写）、
`positions` 的键写死 `workflow`（而位置按当前 mode 算）、表格不碰 vault。
"""

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.models import empty_canvas
from canvas.service import Canvas
from canvas.table_node import (
    ATTACHMENT_FIELD_TYPE,
    DEFAULT_COLUMN_TITLE,
    TABLE_CARD_DEFAULT_SIZE,
    TABLES_DIR,
    NotATableNodeError,
    TableColumnsRequiredError,
    TableNodeMissingPathError,
    TableNodeNotFoundError,
    attach_table_revisions,
    build_table_document,
    build_table_node,
    create_empty_document,
    default_column_width,
    new_condition_id,
    new_column_id,
    new_row_id,
    new_table_path,
    resolve_table_target,
    serialize_table_document,
    short_id,
    table_absolute_path,
)

# ── 夹具 ─────────────────────────────────────────────────────────


def _canvas(mode: str = "workflow", nodes: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    canvas = empty_canvas()
    canvas["mode"] = mode
    canvas["nodes"] = list(nodes or [])
    return canvas


def _columns_of(doc: dict[str, Any]) -> list[dict[str, Any]]:
    return doc["columns"]


# ── 名字与 id 派生 ───────────────────────────────────────────────


def test_表格路径的形状与落点():
    # `.stardust/tables/<6 位 36 进制><6 位 36 进制>.htable`。
    path = new_table_path()
    assert path.startswith(f"{TABLES_DIR}/")
    assert path.endswith(".htable")
    assert path == f"{TABLES_DIR}/{path[len(TABLES_DIR) + 1:-len('.htable')]}.htable"
    stem = path[len(TABLES_DIR) + 1 : -len(".htable")]
    assert len(stem) == 12
    assert all(character in "0123456789abcdefghijklmnopqrstuvwxyz" for character in stem)


def test_表格路径两次不同():
    assert new_table_path() != new_table_path()


def test_三种文档_id_的前缀():
    assert short_id() != short_id()
    assert len(short_id()) == 8
    assert new_column_id().startswith("col_")
    assert new_row_id().startswith("row_")
    assert new_condition_id().startswith("cond_")


def test_列宽默认值只有_number_是例外():
    # attachment 也是 200，只有 number 是 120。别"统一"。
    assert default_column_width("number") == 120
    assert default_column_width("text") == 200
    assert default_column_width("attachment") == 200
    assert default_column_width("不认识的类型") == 200


def test_表格绝对路径拼在工作区根下():
    # 相对路径是 POSIX 的（`canvas/table_node.py` 的 `new_table_path` 就是 `a/b`），
    # 拼绝对路径时按本机分隔符归一——与 `canvas/media_node.py` 的 `to_posix_relative`
    # 是**反方向**的同一件事。
    absolute = table_absolute_path(str(Path("/ws")), ".stardust/tables/ab.htable")
    assert absolute == str(Path("/ws") / ".stardust" / "tables" / "ab.htable")


# ── 文档构造：列 ─────────────────────────────────────────────────


def test_列缺席时建单列空表():
    # `const llmColumns = input.columns ?? []; if (llmColumns.length === 0) createEmptyDocument()`
    # ——对齐 UI 右键"添加表格"。
    doc = build_table_document({})
    assert doc["version"] == 1
    assert doc["rows"] == []
    assert len(_columns_of(doc)) == 1
    column = _columns_of(doc)[0]
    assert column["title"] == DEFAULT_COLUMN_TITLE
    assert column["type"] == "text"
    assert column["visible"] is True
    assert column["width"] == 200
    assert column["id"].startswith("col_")


def test_列是空表时也是单列空表():
    # 与 `canvas/table_node.py` 的 `create_empty_document()` 相同，除了列 id 是随机的那一格。
    doc = build_table_document({"columns": []})
    expected = create_empty_document()
    assert doc["rows"] == expected["rows"] == []
    assert doc["version"] == expected["version"]
    assert [column["title"] for column in doc["columns"]] == ["Text"]
    assert [(column["type"], column["visible"], column["width"]) for column in doc["columns"]] == [
        ("text", True, 200)
    ]


def test_列的类型缺键补_text_空串照收():
    # `type: col.type ?? "text"`——`??` 只挡 null/undefined。
    doc = build_table_document({"columns": [{"title": "甲"}, {"title": "乙", "type": ""}]})
    assert _columns_of(doc)[0]["type"] == "text"
    assert _columns_of(doc)[1]["type"] == ""  # 空串不是"没给"


def test_列的宽度零照收_缺键不写():
    # `if (col.width != null) out.width = col.width;`
    doc = build_table_document({"columns": [{"title": "甲", "width": 0}, {"title": "乙"}]})
    assert _columns_of(doc)[0]["width"] == 0
    assert "width" not in _columns_of(doc)[1]


def test_列的_visible_是严格判等_false():
    # `if (col.visible === false) out.visible = false;`——
    # `true` / `0` / `""` / 缺键都**不写**这个键。
    doc = build_table_document(
        {
            "columns": [
                {"title": "甲", "visible": False},
                {"title": "乙", "visible": True},
                {"title": "丙", "visible": 0},
                {"title": "丁"},
            ]
        }
    )
    columns = _columns_of(doc)
    assert columns[0]["visible"] is False
    for column in columns[1:]:
        assert "visible" not in column, column


def test_每列各自拿一个_id():
    doc = build_table_document({"columns": [{"title": "甲"}, {"title": "乙"}]})
    ids = [column["id"] for column in _columns_of(doc)]
    assert len(set(ids)) == 2


# ── 文档构造：行 ─────────────────────────────────────────────────


def test_行按下标对列_缺格不写():
    doc = build_table_document(
        {"columns": [{"title": "甲"}, {"title": "乙"}], "rows": [{"cells": ["一"]}]}
    )
    cells = doc["rows"][0]["cells"]
    assert list(cells.values()) == ["一"]
    assert len(cells) == 1  # 第二格没有键，不是 null


def test_行的值_null_跳过():
    # `if (value === void 0 || value === null) return;`
    doc = build_table_document(
        {"columns": [{"title": "甲"}, {"title": "乙"}], "rows": [{"cells": [None, "二"]}]}
    )
    cells = doc["rows"][0]["cells"]
    assert list(cells.values()) == ["二"]


def test_数组值只给_attachment_列():
    # `if (Array.isArray(value)) { if (col.type !== "attachment") return; ... }`
    doc = build_table_document(
        {
            "columns": [{"title": "附件", "type": ATTACHMENT_FIELD_TYPE}, {"title": "文字"}],
            "rows": [{"cells": [["a.png", "b.png"], ["x.png"]]}],
        }
    )
    cells = doc["rows"][0]["cells"]
    assert list(cells.values()) == [["a.png", "b.png"]]  # 第二列整格不写


def test_行_id_各不同且带前缀():
    doc = build_table_document({"columns": [{"title": "甲"}], "rows": [{"cells": [1]}, {"cells": [2]}]})
    ids = [row["id"] for row in doc["rows"]]
    assert all(row_id.startswith("row_") for row_id in ids)
    assert len(set(ids)) == 2


# ── 文档构造：筛选与行高 ─────────────────────────────────────────


def test_筛选条件为空时连键都不出现():
    doc = build_table_document({"columns": [{"title": "甲"}], "filter": {"match": "all", "conditions": []}})
    assert "filter" not in doc


def test_筛选命中的条件换成_columnId():
    doc = build_table_document(
        {
            "columns": [{"title": "甲"}, {"title": "乙"}],
            "filter": {
                "match": "any",
                "conditions": [{"columnIndex": 1, "op": "equals", "value": "x"}],
            },
        }
    )
    condition = doc["filter"]["conditions"][0]
    assert doc["filter"]["match"] == "any"
    assert condition["columnId"] == _columns_of(doc)[1]["id"]
    assert condition["op"] == "equals"
    assert condition["value"] == "x"
    assert condition["id"].startswith("cond_")


def test_筛选条件的_value_缺键时不补_null():
    """★ `value: cond.value`：缺席是 `undefined`，`JSON.stringify`
    **把整个键丢掉**；补成 `None` 会落出 `"value": null`。

    `op: "empty"` 这类条件按定义不需要 `value`，正是最可能不传的那一批。
    """
    doc = build_table_document(
        {
            "columns": [{"title": "甲"}],
            "filter": {"match": "all", "conditions": [{"columnIndex": 0, "op": "empty"}]},
        }
    )
    assert "value" not in doc["filter"]["conditions"][0]
    assert '"value"' not in serialize_table_document(doc)


def test_筛选条件的_value_显式_null_照写():
    """反面格：`null` 是"给了个 null"——键要在、值是 `null`（与缺键不是一回事）。"""
    doc = build_table_document(
        {
            "columns": [{"title": "甲"}],
            "filter": {
                "match": "all",
                "conditions": [{"columnIndex": 0, "op": "empty", "value": None}],
            },
        }
    )
    condition = doc["filter"]["conditions"][0]
    assert "value" in condition
    assert condition["value"] is None
    assert '"value": null' in serialize_table_document(doc)


def test_筛选指不到列的那一条丢掉():
    doc = build_table_document(
        {
            "columns": [{"title": "甲"}],
            "filter": {"match": "all", "conditions": [{"columnIndex": 9, "op": "empty"}]},
        }
    )
    assert "filter" not in doc  # 一条都不剩 → 连 filter 键都没有


def test_筛选下标为负不绕回最后一列():
    # **Python 特有的坑**：`columns[-1]` 会取到最后一列，而 JS 那边是 `undefined`
    # （越界）→ 那条条件丢掉。DTO 那层挡了负数，但这是公开的纯函数。
    doc = build_table_document(
        {
            "columns": [{"title": "甲"}, {"title": "乙"}],
            "filter": {"match": "all", "conditions": [{"columnIndex": -1, "op": "empty"}]},
        }
    )
    assert "filter" not in doc


def test_行高是真值才写():
    assert build_table_document({"columns": [{"title": "甲"}], "rowHeight": "tall"})["rowHeight"] == "tall"
    assert "rowHeight" not in build_table_document({"columns": [{"title": "甲"}], "rowHeight": ""})


# ── 序列化 ───────────────────────────────────────────────────────


def test_序列化形状与_JSON_stringify_一致():
    # 缩进 2、成员之间逗号换行、空表写 `[]`。
    text = serialize_table_document({"version": 1, "columns": [], "rows": []})
    assert text == '{\n  "version": 1,\n  "columns": [],\n  "rows": []\n}'


def test_序列化不转义中文():
    # JS 的 JSON.stringify 把非 ASCII 原样写出去。
    text = serialize_table_document({"columns": [{"title": "姓名"}], "version": 1, "rows": []})
    assert "姓名" in text
    assert "\\u" not in text


# ── 建：节点与边（createTableNode）────────────────────────────────


def test_落位键写死_workflow_哪怕画布是自由模式():
    # 位置按**当前 mode** 算，却写进写死的 workflow 键。
    outcome = build_table_node(
        _canvas(mode="freeform"), table_path=".stardust/tables/a.htable", node_id="n1"
    )
    assert list(outcome["node"]["positions"]) == ["workflow"]


def test_尺寸恒为表格卡片的默认尺寸():
    # 表格不像图片那样按原始比例算。
    node = build_table_node(_canvas(), table_path=".stardust/tables/a.htable", node_id="n1")["node"]
    assert node["size"] == dict(TABLE_CARD_DEFAULT_SIZE)
    assert node["size"] == {"width": 350, "height": 200}


def test_节点的键次序与契约表一致():
    node = build_table_node(_canvas(), table_path=".stardust/tables/a.htable", node_id="n1")["node"]
    assert list(node) == ["id", "type", "positions", "size", "data"]


def test_节点上没有_assetId():
    # 表格不碰 vault，节点上只有 data.tablePath。
    node = build_table_node(_canvas(), table_path=".stardust/tables/a.htable", node_id="n1")["node"]
    assert "assetId" not in node
    assert node["data"] == {"tablePath": ".stardust/tables/a.htable"}
    assert node["type"] == "table"


def test_标题去空白之后才进_data():
    node = build_table_node(
        _canvas(), table_path=".stardust/tables/a.htable", title="  我的表  ", node_id="n1"
    )["node"]
    assert node["data"]["title"] == "我的表"


@pytest.mark.parametrize("title", [None, "", "   ", 5, ["x"]])
def test_标题拿不出内容时键缺席(title: Any):
    # `const title = opts.title?.trim(); if (title) data.title = title;`
    node = build_table_node(_canvas(), table_path=".stardust/tables/a.htable", title=title, node_id="n1")["node"]
    assert "title" not in node["data"]


def test_调用方给了位置就用给的():
    position = {"x": 12, "y": 34}
    node = build_table_node(
        _canvas(), table_path=".stardust/tables/a.htable", position=position, node_id="n1"
    )["node"]
    assert node["positions"]["workflow"] == position


def test_位置是空对象也算给了():
    # `if (!position)` 是 **JS 真值**：`{}` 在 JS 里为真 → 照用。
    # Python 的 `if not {}` 为假，写错就会自己另算一个位置。
    node = build_table_node(
        _canvas(), table_path=".stardust/tables/a.htable", position={}, node_id="n1"
    )["node"]
    assert node["positions"]["workflow"] == {}


def test_没给位置就自己算一个():
    node = build_table_node(_canvas(), table_path=".stardust/tables/a.htable", node_id="n1")["node"]
    assert isinstance(node["positions"]["workflow"], dict)


def test_来源节点补派生边():
    canvas = _canvas(nodes=[{"id": "src", "type": "image"}])
    outcome = build_table_node(
        canvas, table_path=".stardust/tables/a.htable", source_node_ids=["src"], node_id="n1"
    )
    assert len(outcome["addedEdges"]) == 1
    assert outcome["addedEdges"][0]["source"] == "src"
    assert outcome["addedEdges"][0]["target"] == "n1"
    assert outcome["addedEdges"][0]["type"] == "derivation"


def test_没有来源时不补边且画布原样():
    canvas = _canvas()
    outcome = build_table_node(canvas, table_path=".stardust/tables/a.htable", node_id="n1")
    assert outcome["addedEdges"] == []
    assert outcome["canvas"]["edges"] == []


def test_节点追加进画布():
    outcome = build_table_node(_canvas(), table_path=".stardust/tables/a.htable", node_id="n1")
    assert [node["id"] for node in outcome["canvas"]["nodes"]] == ["n1"]


# ── 改：定位既有表格节点（replaceTableNodeContent）──


def test_节点不在就报找不到():
    with pytest.raises(TableNodeNotFoundError):
        resolve_table_target(_canvas(), "没有这个")


def test_节点不是表格时报类型不对():
    # 分开这两格是为了让 MCP 层分清"工具用错了"与"节点没了"。
    canvas = _canvas(nodes=[{"id": "n1", "type": "image", "data": {}}])
    with pytest.raises(NotATableNodeError) as raised:
        resolve_table_target(canvas, "n1")
    assert raised.value.node_type == "image"


def test_表格节点没有_tablePath_时报缺路径():
    canvas = _canvas(nodes=[{"id": "n1", "type": "table", "data": {}}])
    with pytest.raises(TableNodeMissingPathError):
        resolve_table_target(canvas, "n1")


def test_tablePath_为空串也算没有():
    # `if (!tablePath)`——JS 真值，空串与缺键一样算没有。
    canvas = _canvas(nodes=[{"id": "n1", "type": "table", "data": {"tablePath": ""}}])
    with pytest.raises(TableNodeMissingPathError):
        resolve_table_target(canvas, "n1")


def test_定位成功时回节点与路径():
    canvas = _canvas(nodes=[{"id": "n1", "type": "table", "data": {"tablePath": "t.htable"}}])
    target = resolve_table_target(canvas, "n1")
    assert target["tablePath"] == "t.htable"
    assert target["node"]["id"] == "n1"


# ── 读面：贴回表格修订号（P-323，`canvas/table_node.py` 的 `attach_table_revisions`）


def test_读面贴回_只贴表格节点且不改入参():
    canvas = _canvas(
        nodes=[
            {"id": "t1", "type": "table", "data": {"tablePath": "a.htable", "title": "甲"}},
            # 同路径挂在非表格节点上：登记处只认表格（防御，不把瞬时键撒到别的类型）。
            {"id": "i1", "type": "image", "data": {"tablePath": "b.htable"}},
        ]
    )
    decorated = attach_table_revisions(canvas, {"a.htable": 42, "b.htable": 43})

    assert decorated is not canvas
    assert decorated["nodes"][0]["data"] == {"tablePath": "a.htable", "title": "甲", "tableRevision": 42}
    assert "tableRevision" not in decorated["nodes"][1]["data"]
    # 读面不许就地改缓存（内存里那份会被下一次保存带进哈希判断）。
    assert "tableRevision" not in canvas["nodes"][0]["data"]


def test_读面贴回_没有可贴的节点时原样返回():
    canvas = _canvas(nodes=[{"id": "t1", "type": "table", "data": {"tablePath": "a.htable"}}])
    # 空登记处 / 没登记过这张表 / 脏登记（bool、字符串、缺 tablePath、data 不是对象）
    # 一律原样返回——读面不能为一格脏数据白复制一份大画布。
    assert attach_table_revisions(canvas, {}) is canvas
    assert attach_table_revisions(canvas, {"z.htable": 1}) is canvas
    assert attach_table_revisions(canvas, {"a.htable": True}) is canvas
    assert attach_table_revisions(canvas, {"a.htable": "42"}) is canvas
    odd = _canvas(
        nodes=[
            {"id": "t1", "type": "table", "data": {"tablePath": ""}},
            {"id": "t2", "type": "table", "data": "坏形状"},
        ]
    )
    assert attach_table_revisions(odd, {"": 1}) is odd


# ── 服务层：落盘、建、换 ─────────────────────────────────────────


async def _service_with_empty_canvas(canvas_path: Path, mode: str = "workflow") -> Canvas:
    service = Canvas(canvas_path)
    canvas = empty_canvas()
    canvas["mode"] = mode
    await service.replace_canvas(canvas=canvas, source="renderer")
    return service


async def test_建表把_htable_落在_stardust_tables(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    result = await service.create_table_node(columns=[{"title": "姓名"}], rows=[{"cells": ["张三"]}])

    table_path = result["tablePath"]
    assert table_path.startswith(f"{TABLES_DIR}/")
    on_disk = (tmp_path / table_path).read_bytes()
    doc = json.loads(on_disk.decode("utf-8"))
    assert doc["columns"][0]["title"] == "姓名"
    assert result["columnCount"] == 1
    assert result["rowCount"] == 1


async def test_建表落盘用的是_lf_不是_crlf(tmp_path: Path):
    # 裸写在 Windows 上若走文本模式会把 \n 翻成 \r\n，落盘字节就和序列化结果对不上。
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    result = await service.create_table_node(columns=[{"title": "甲"}])
    raw = (tmp_path / result["tablePath"]).read_bytes()
    assert b"\r\n" not in raw


async def test_建表把节点摆上画布且没有_assetId(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    result = await service.create_table_node(columns=[{"title": "甲"}])

    canvas = await service.get_canvas()
    node = canvas["nodes"][0]
    assert node["id"] == result["nodeId"]
    assert node["type"] == "table"
    assert node["data"]["tablePath"] == result["tablePath"]
    assert "assetId" not in node


async def test_建表落位按当前模式算而键写死_workflow(tmp_path: Path):
    # 自由画布：位置算在自由画布、却写进 workflow 键。
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path, mode="freeform")
    await service.create_table_node(columns=[{"title": "甲"}], position={"x": 5, "y": 6})

    node = (await service.get_canvas())["nodes"][0]
    assert node["positions"] == {"workflow": {"x": 5, "y": 6}}


async def test_建两份表落两个不同的_htable(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    first = await service.create_table_node(columns=[{"title": "甲"}])
    second = await service.create_table_node(columns=[{"title": "乙"}])
    assert first["tablePath"] != second["tablePath"]
    assert (tmp_path / first["tablePath"]).exists()
    assert (tmp_path / second["tablePath"]).exists()


async def test_空入参也能建出一张单列空表(tmp_path: Path):
    # `WriteTableNodeDto` 八个字段全是 `@IsOptional()`——`{}` 是合法请求。
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    result = await service.create_table_node()
    assert result["columnCount"] == 1
    assert result["rowCount"] == 0


async def test_换内容同时换掉_htable_与节点数据(tmp_path: Path):
    """两样都动：`.htable` 换成新文档，节点的 `data` 换成 `nextData`。

    第二步只发广播（**没有 `persistLocked`**），闭环靠渲染端回存；我们没有渲染端，
    若"不落盘"，`title` 的更新会被静默丢掉——所以这里直接落盘，
    与**结果**对齐。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    created = await service.create_table_node(columns=[{"title": "甲"}])

    result = await service.replace_table_node_content(
        created["nodeId"], columns=[{"title": "乙"}, {"title": "丙"}]
    )

    assert result["tablePath"] == created["tablePath"]
    assert result["columnCount"] == 2
    doc = json.loads((tmp_path / created["tablePath"]).read_text(encoding="utf-8"))
    assert [column["title"] for column in doc["columns"]] == ["乙", "丙"]
    node = next(n for n in (await service.get_canvas())["nodes"] if n["id"] == created["nodeId"])
    assert node["data"]["tablePath"] == created["tablePath"]
    # ★ P-323：旧断言钉的是「网关内存里也不带 tableRevision」
    # （`cachedCanvas = repairedCanvas = prune` 输出）。那一半的核心
    # 仍然成立——**缓存**装的还是裁剪后的画布（见下一条用例对 `service._cached` 的断言），
    # 但**读面**必须贴回这一格：客户端靠 `data.tableRevision` 的变化触发重读，
    # 缺了它"外部改表后卡面刷新"不成立（接缝红测见 `tests/seam/test_table_revision_reaches_client_seam.py`
    # 的 `test_只改内容_外部改表_客户端拿到revision`）。
    assert isinstance(node["data"].get("tableRevision"), int)


async def test_换内容时表格_revision_读面带出而盘上没有(tmp_path: Path):
    """`tableRevision` 是瞬时键：**盘上永远没有**，但读面必须带（P-323）。

    **判据（P-323）**：本用例当前钉三件事：GET 带、缓存不带、盘上没有。第一条在
    P-323 里定下——只钉"缓存不带"会让客户端永远拿不到这一格（外部改表后卡面不
    刷新），所以读面由 `canvas/service.py` 的 `Canvas.get_canvas` 在**返回
    副本**上贴回服务端内存登记的修订号（`canvas/table_node.py` 的
    `attach_table_revisions`）。
    **后两件照旧**：盘上仍然没有（`canvas/constants.py` 的
    `TRANSIENT_DATA_KEYS` 剥除表），缓存本身也仍是裁剪后的画布（`cachedCanvas =
    repairedCanvas`）——这三条一起钉住，才没有把"读面贴回"做成"落盘/缓存里持久化"。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    created = await service.create_table_node(columns=[{"title": "甲"}])
    await service.replace_table_node_content(created["nodeId"], columns=[{"title": "乙"}])

    node = next(n for n in (await service.get_canvas())["nodes"] if n["id"] == created["nodeId"])
    assert isinstance(node["data"].get("tableRevision"), int)
    # 缓存本身必须仍是"盘上那份（裁剪后）"——贴回只发生在读面返回的副本上。
    cached_node = next(n for n in service._cached["nodes"] if n["id"] == created["nodeId"])
    assert "tableRevision" not in cached_node["data"]

    on_disk = json.loads(canvas_path.read_text(encoding="utf-8"))
    disk_node = next(n for n in on_disk["nodes"] if n["id"] == created["nodeId"])
    assert "tableRevision" not in disk_node["data"]


async def test_换内容时标题为真才覆盖(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    created = await service.create_table_node(columns=[{"title": "甲"}], title="旧标题")

    await service.replace_table_node_content(
        created["nodeId"], columns=[{"title": "乙"}], title="  新标题  "
    )

    node = next(n for n in (await service.get_canvas())["nodes"] if n["id"] == created["nodeId"])
    assert node["data"]["title"] == "新标题"  # trim 之后才写


async def test_换内容时空标题清不掉旧标题(tmp_path: Path):
    """`const updatedTitle = input.title?.trim(); if (updatedTitle) ...`

    **空串与全空白是假值**——旧标题被原样带过来（`...tableData` 那一次铺开）。
    要改标题只能给一个有内容的标题。这是既定行为，不是漏写。
    """
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    created = await service.create_table_node(columns=[{"title": "甲"}], title="旧标题")

    for blank in ("", "   "):
        await service.replace_table_node_content(
            created["nodeId"], columns=[{"title": "乙"}], title=blank
        )
        node = next(
            n for n in (await service.get_canvas())["nodes"] if n["id"] == created["nodeId"]
        )
        assert node["data"]["title"] == "旧标题", blank


async def test_换内容时没给标题也保留旧标题(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    created = await service.create_table_node(columns=[{"title": "甲"}], title="旧标题")

    await service.replace_table_node_content(created["nodeId"], columns=[{"title": "乙"}])

    node = next(n for n in (await service.get_canvas())["nodes"] if n["id"] == created["nodeId"])
    assert node["data"]["title"] == "旧标题"


async def test_换内容时列空就拒(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    created = await service.create_table_node(columns=[{"title": "甲"}])

    with pytest.raises(TableColumnsRequiredError):
        await service.replace_table_node_content(created["nodeId"], columns=[])


async def test_换内容时节点不在就拒(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)

    with pytest.raises(TableNodeNotFoundError):
        await service.replace_table_node_content("没有这个", columns=[{"title": "甲"}])


async def test_换内容时节点不是表格就拒(tmp_path: Path):
    canvas_path = tmp_path / "canvas.json"
    service = await _service_with_empty_canvas(canvas_path)
    canvas = await service.get_canvas()
    canvas["nodes"].append({"id": "n1", "type": "image", "data": {}, "positions": {}})
    await service.replace_canvas(canvas=canvas, source="internal")

    with pytest.raises(NotATableNodeError):
        await service.replace_table_node_content("n1", columns=[{"title": "甲"}])

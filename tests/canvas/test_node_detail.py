"""节点详情 `compose_node_detail`：把画布节点折叠成 agent 可消费的详情视图。

任务 2A-4。下面每条要点各有用例。

一件要说清的事：**`assetId` / `position` / `size` 刻意不出现在详情里**。
生成/编辑工具拿的是 `source_node_id` 不是 assetId，
agent 规划时也不消费坐标与像素尺寸。**这是设计，不是遗漏**——所以它是本文件里
最该被钉住的一条。

依赖包 `NodeDetailDeps` 把资产行、子节点索引、画布节点、memo 与根目录打成一包：资产行可注入（vault 未落地时为空），
根目录是**真目录**——文本内容与内容戳都走真文件，不给测试开专用钩子。
"""

import hashlib
from pathlib import Path

import pytest

from canvas.constants import NODE_DETAIL_CHILD_IDS_LIMIT
from canvas.node_views import (
    NodeDetailDeps,
    NodeDetailMemo,
    compose_node_detail,
    resolve_content_stamp,
)


def _node(node_id: str, node_type: str = "image", **extra: object) -> dict:
    return {
        "id": node_id,
        "type": node_type,
        "positions": {"freeform": {"x": 1.0, "y": 2.0}},
        "size": {"width": 350, "height": 350},
        **extra,
    }


def _deps(
    tmp_path: Path,
    *,
    assets: dict | None = None,
    children: dict | None = None,
    memo: NodeDetailMemo | None = None,
    files: dict[str, str] | None = None,
) -> NodeDetailDeps:
    """造一个依赖包；`files` 里的每一项都会在 tmp_path 下写成真文件。"""
    for rel_path, content in (files or {}).items():
        target = tmp_path / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return NodeDetailDeps(
        base_dir=tmp_path,
        asset_by_id=assets or {},
        group_child_ids_by_parent=children or {},
        memo=memo,
    )


def _detail(node, deps, *, incoming=None, outgoing=None):
    return compose_node_detail(
        node, incoming=incoming or [], outgoing=outgoing or [], deps=deps
    )


# ── 刻意不给的三样（这是设计，不是遗漏）─────────────────────────


def test_详情里没有_assetId_位置与尺寸(tmp_path):
    node = _node("n1", assetId="a1", data={"name": "x.png"})
    out = _detail(node, _deps(tmp_path, assets={"a1": {"name": "资产名"}}))
    for key in ("assetId", "position", "positions", "size", "sizes"):
        assert key not in out, key


# ── name 是三级兜底（摘要那侧只有两级）──────────────────────────────


def test_名称三级_资产优先_其次身份_最后持久化名(tmp_path):
    node = _node("n1", "file", data={"name": "节点上的名字"})
    assert _detail(node, _deps(tmp_path, assets={"n1": {"name": "资产名"}}))["name"] == "资产名"
    assert _detail(node, _deps(tmp_path))["name"] == "节点上的名字"


def test_名称第三级_节点没写名字时取路径的文件名(tmp_path):
    node = _node("n1", "file", data={"path": "assets/说明书.pdf"})
    assert _detail(node, _deps(tmp_path))["name"] == "说明书.pdf"


def test_名称_两级判据的_trim_规则不一样(tmp_path):
    """**文件节点上的名字整串给出去（不去空格）**，而"从路径取的文件名"是 trim 过的。

    Why 值得单独钉（我第一版把两者当成一回事，红了）：`resolve_file_node_data_identity`
    读出的 `name` 那一级**判据 trim、取值不 trim**；而 `persisted_name` 那一级
    **判据取值都 trim**。
    同一个输入走两条规则，结果就不一样：
    前者保住首尾空格，后者削掉首尾空格。
    所以文件节点的 `data.name = "  说明书.pdf  "` 出来是**带空格的**，
    而非文件节点同名输入出来是去空格的。**两级连判据都不一样。**
    """
    file_node = _node("n1", "file", data={"name": "  说明书.pdf  "})
    assert _detail(file_node, _deps(tmp_path))["name"] == "  说明书.pdf  "  # 不去空格
    image_node = _node("n1", "image", data={"name": "  说明书.pdf  "})
    assert _detail(image_node, _deps(tmp_path))["name"] == "说明书.pdf"  # 去空格

    # 文件节点但名字全是空白 → 判据不成立，落到路径那一级（那一级是 trim 的）
    blank_named = _node("n1", "file", data={"name": "   ", "path": "a/b.md"})
    assert _detail(blank_named, _deps(tmp_path))["name"] == "b.md"


# ── 边：为空则键不出现 ──────────────────────────────────────────────


def test_没有入边出边时这两个键都不出现(tmp_path):
    out = _detail(_node("n1"), _deps(tmp_path))
    assert "incomingEdges" not in out
    assert "outgoingEdges" not in out


def test_有边时给的是三字段摘要(tmp_path):
    edges = [
        {
            "id": "e1",
            "source": "n0",
            "target": "n1",
            "type": "derivation",
            "data": {"time": "t", "prompt": "猫"},
        }
    ]
    out = _detail(_node("n1"), _deps(tmp_path), incoming=edges)
    assert out["incomingEdges"] == [{"source": "n0", "target": "n1", "type": "derivation"}]
    assert "outgoingEdges" not in out


# ── prompt / metadata ──────────────────────────────────────────────


def test_prompt_与_metadata_来自资产行(tmp_path):
    assets = {"n1": {"metadata": {"prompt": "画只猫", "model": "H3", "x": "别的"}}}
    out = _detail(_node("n1"), _deps(tmp_path, assets=assets))
    assert out["prompt"] == "画只猫"
    assert out["metadata"] == {"model": "H3"}


def test_资产行没有的那两样不出现(tmp_path):
    out = _detail(_node("n1"), _deps(tmp_path, assets={"n1": {}}))
    assert "prompt" not in out
    assert "metadata" not in out


# ── 按类型分出的字段 ────────────────────────────────────────────────


def test_媒体节点给_filePath_资产路径优先_否则节点自称的路径(tmp_path):
    node = _node("n1", "video", data={"path": "media/a.mp4"})
    assert _detail(node, _deps(tmp_path))["filePath"] == "media/a.mp4"
    out = _detail(node, _deps(tmp_path, assets={"n1": {"path": "assets/真/a.mp4"}}))
    assert out["filePath"] == "assets/真/a.mp4"


def test_文本节点给内容与_sha256_哈希(tmp_path):
    node = _node("n1", "text")
    deps = _deps(tmp_path, assets={"n1": {"path": "notes/a.md"}}, files={"notes/a.md": "正文"})
    out = _detail(node, deps)
    assert out["textContent"] == "正文"
    assert out["textContentHash"] == hashlib.sha256("正文".encode("utf-8")).hexdigest()


def test_文本节点读不到文件时静默少这两个字段(tmp_path):
    # 读文件那一步的 OSError 是**吞掉的**——读不到就少给两样，不抛。
    node = _node("n1", "text")
    deps = _deps(tmp_path, assets={"n1": {"path": "notes/missing.md"}})
    out = _detail(node, deps)
    assert "textContent" not in out
    assert "textContentHash" not in out


def test_文本节点没有资产行时也不去读文件(tmp_path):
    # 判据是"文本节点且有资产行"——**要有 asset 才读**。
    node = _node("n1", "text")
    out = _detail(node, _deps(tmp_path, files={"notes/a.md": "不该被读到"}))
    assert "textContent" not in out


def test_分组节点的子节点_不超上限时全给(tmp_path):
    out = _detail(_node("g1", "group"), _deps(tmp_path, children={"g1": ["n1", "n2"]}))
    assert out["childIds"] == ["n1", "n2"]
    assert "childIdsTotal" not in out


def test_分组节点的子节点_超上限时给前_N_个加总数(tmp_path):
    ids = [f"n{i}" for i in range(NODE_DETAIL_CHILD_IDS_LIMIT + 7)]
    out = _detail(_node("g1", "group"), _deps(tmp_path, children={"g1": ids}))
    assert out["childIds"] == ids[:NODE_DETAIL_CHILD_IDS_LIMIT]
    assert out["childIdsTotal"] == len(ids)


def test_分组节点没有索引时现场筛_并且排序(tmp_path):
    # 没有索引时的兜底：从画布节点里现场筛出子节点、再排序
    # ——**排序不能省**：索引那条路是插入序，兜底那条路是字典序。
    deps = NodeDetailDeps(base_dir=tmp_path, canvas_nodes=[
        {"id": "n2", "type": "image", "parentId": "g1"},
        {"id": "n1", "type": "image", "parentId": "g1"},
        {"id": "n9", "type": "image"},
    ])
    assert _detail(_node("g1", "group"), deps)["childIds"] == ["n1", "n2"]


def test_表格节点的_tableContent_未实现_键不出现(tmp_path):
    # 这里的决定：tableContent 要走真解析器的两步（解析表格文档、
    # 再转成给模型的内容）。**硬写半吊子比缺省更坏**
    # ——它会以"看起来对"的形状混进 agent 的输入。当前未实现。
    node = _node("n1", "table", data={"tablePath": "t.htable"})
    assert "tableContent" not in _detail(node, _deps(tmp_path))


# ── 内容戳与缓存 ────────────────────────────────────────────────────


def test_内容戳_不需要戳的类型返回空串_没有路径也返回空串(tmp_path):
    assert resolve_content_stamp(_node("n1"), None, tmp_path) == ""
    assert resolve_content_stamp(_node("n1", "text"), None, tmp_path) == ""
    assert resolve_content_stamp(_node("n1", "table"), {}, tmp_path) == ""


def test_内容戳_读不到时是字面量_missing(tmp_path):
    node = _node("n1", "text")
    assert resolve_content_stamp(node, {"path": "a.md"}, tmp_path) == "missing"
    # 没有根目录也算读不到
    assert resolve_content_stamp(node, {"path": "a.md"}, None) == "missing"


def test_内容戳_是_mtime_与_size_的拼接(tmp_path):
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    stamp = resolve_content_stamp(_node("n1", "text"), {"path": "a.md"}, tmp_path)
    mtime_ns, size = stamp.split(":")
    assert mtime_ns.isdigit()
    assert size == "1"


def test_文本文件改了_缓存不命中(tmp_path):
    # Why 这条是内容戳存在的全部理由：内容在文件里，不在节点上。
    # 只按节点 id 缓存的话，用户改完文件再问，拿到的还是旧内容。
    path = tmp_path / "a.md"
    path.write_text("第一版", encoding="utf-8")
    memo = NodeDetailMemo(generation=1, max_entries=8)
    node = _node("n1", "text")
    deps = _deps(tmp_path, assets={"n1": {"path": "a.md"}}, memo=memo)

    first = _detail(node, deps)
    assert first["textContent"] == "第一版"

    path.write_text("第二版更长一些", encoding="utf-8")
    second = _detail(node, deps)

    assert second is not first
    assert second["textContent"] == "第二版更长一些"
    assert len(memo.memo) == 2


def test_缓存命中时回的是副本(tmp_path):
    # Why 这里有一处**差异**：调用方拿到就立刻序列化，改不到缓存；
    # Python 把可变 dict 交出去，下一个调用方一改就污染缓存。
    memo = NodeDetailMemo(generation=1, max_entries=8)
    deps = _deps(tmp_path, memo=memo)
    node = _node("n1")
    first = _detail(node, deps)
    first["name"] = "被调用方改掉了"
    assert _detail(node, deps).get("name") != "被调用方改掉了"


def test_缓存满了丢最早插入的那个_不是最近最少使用(tmp_path):
    # 取的是**最早插入**的键；命中时**不**重排
    # （Python 的 dict 对已存在的键不改插入序）。
    # 按 LRU 写出来，这份输入上被淘汰的是另一个。
    memo = NodeDetailMemo(generation=1, max_entries=2)
    deps = _deps(tmp_path, memo=memo)
    for node_id in ("a", "b"):
        _detail(_node(node_id), deps)
    _detail(_node("a"), deps)  # 命中：FIFO 不动插入序，LRU 会把 a 挪到最新
    _detail(_node("c"), deps)
    assert list(memo.memo) == ["1:b:", "1:c:"]


def test_世代变了_旧缓存不再命中(tmp_path):
    memo = NodeDetailMemo(generation=1, max_entries=8)
    deps = _deps(tmp_path, memo=memo)
    node = _node("n1")
    first = _detail(node, deps)
    memo.generation = 2
    assert _detail(node, deps) is not first


@pytest.mark.parametrize("node_type", ["text", "table"])
def test_只有文本与表格会去算内容戳(tmp_path, node_type):
    # 只有文本与表格节点才进内容戳类型（`_CONTENT_STAMPED_TYPES`）。
    node = _node("n1", node_type, data={"tablePath": "t.htable"})
    memo = NodeDetailMemo(generation=1, max_entries=8)
    deps = _deps(tmp_path, assets={"n1": {"path": "a.md"}}, memo=memo)
    _detail(node, deps)
    assert list(memo.memo)[0].endswith((":missing", ":0"))

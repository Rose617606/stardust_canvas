"""多图槽位组的读侧。

**与"帧组"（parentId / type:group）是两套东西**：帧组有一个组节点、子节点坐标相对；
槽位组**没有组节点**，`groupId` 只是个标签，成员各自绝对定位，只有"主图"可见。

本文件覆盖读侧纯函数与提升侧两件：成员收集、主图解析、继任者挑选、换主图、删主图后提升继任者。
"""

from canvas.slot_group import (
    MAX_SAFE_INTEGER,
    collect_group_members,
    is_grouped_node,
    pick_successor_main,
    promote_deleted_group_mains,
    promote_to_main,
    resolve_main_node,
)


def _member(node_id: str, group_id: str = "asset-1", **extra: object) -> dict:
    return {"id": node_id, "type": "image", "positions": {}, "groupId": group_id, **extra}


# ── 收集成员 ────────────────────────────────────────────────────────


def test_只收挂在这个组上的():
    nodes = [_member("a"), _member("b", "other"), {"id": "c", "type": "image", "positions": {}}]
    assert [n["id"] for n in collect_group_members(nodes, "asset-1")] == ["a"]


def test_按_round_排序():
    nodes = [_member("r2", round=2), _member("r0", round=0), _member("r1", round=1)]
    assert [n["id"] for n in collect_group_members(nodes, "asset-1")] == ["r0", "r1", "r2"]


def test_没有_round_的排到最后():
    # Why 不当 0：`round` 缺失是常态。当 0 会让它抢到第一张的位置——而"没标第几轮"
    # 恰恰是最不该被当成主图的那一类。
    nodes = [_member("none"), _member("r5", round=5)]
    assert [n["id"] for n in collect_group_members(nodes, "asset-1")] == ["r5", "none"]


def test_同一个_round_的按它们在数组里的先后():
    # 第二级判据不能省：一次生成出 4 张图时 round 相同，没有稳定的内部顺序。
    nodes = [_member("first", round=1), _member("second", round=1), _member("third", round=1)]
    assert [n["id"] for n in collect_group_members(nodes, "asset-1")] == [
        "first",
        "second",
        "third",
    ]


def test_round_不是整数时按没有处理():
    nodes = [_member("float", round=1.5), _member("int", round=2), _member("bool", round=True)]
    assert [n["id"] for n in collect_group_members(nodes, "asset-1")] == ["int", "float", "bool"]


def test_round_是整数值的浮点照整数排():
    """⚠️ **值判据不是类型判据**：`Number.isInteger(a.node.round)` 对
    `2.0` 回**真**——JS 里 `2.0` 与 `2` 是同一个值。

    照 `isinstance(x, int)` 写会把 `round: 2.0` 判成"没标第几轮"排到最后，
    **改变成员次序、进而改变谁被当成主图**（主图是第一个非 hidden 的成员）。
    同族的坑见 `value_semantics.is_integer`——整数判定按值不按类型。
    """
    # ⚠️ 形状要挑对：`2.0` 必须**排在两个整数之间**才区分得出来。
    # 若写成 `[r2_float, r1, none]`，`r2_float` 与 `none` 同键，
    # 靠下标 tie-break 也轮不到它露馅——那样钉子就失去了区分力，
    # 坏实现也能通过。
    nodes = [_member("r3", round=3), _member("r2_float", round=2.0), _member("r1", round=1)]
    assert [n["id"] for n in collect_group_members(nodes, "asset-1")] == [
        "r1",
        "r2_float",
        "r3",
    ]


def test_空组回空表():
    assert collect_group_members([], "asset-1") == []


# ── 认主图 ──────────────────────────────────────────────────────────


def test_主图是第一个没被藏起来的():
    members = [
        _member("hidden-1", meta={"hidden": True}),
        _member("visible"),
        _member("hidden-2", meta={"hidden": True}),
    ]
    assert resolve_main_node(members)["id"] == "visible"


def test_全被藏起来时仍然给第一个():
    # 返回 None 会让调用方以为这个组空了。
    members = [_member("a", meta={"hidden": True}), _member("b", meta={"hidden": True})]
    assert resolve_main_node(members)["id"] == "a"


def test_空组没主图():
    assert resolve_main_node([]) is None


def test_hidden_为假值时算可见():
    # 判据是 `meta?.hidden !== true`——**宽松**：`false` / `0` / 缺失都算可见。
    for value in (False, 0, None, "yes"):
        assert resolve_main_node([_member("a", meta={"hidden": value})])["id"] == "a", value


# ── 挑继任者 ────────────────────────────────────────────────────────


def test_继任者取被删那个位置上的顺位():
    remaining = [_member("r0", round=0), _member("r2", round=2)]
    # 被删的是原位第 1 个（r1）→ 顶上来的该是现在第 1 个（r2）
    assert pick_successor_main(remaining, 1) == "r2"


def test_下标越界时取最后一个():
    remaining = [_member("r0", round=0), _member("r1", round=1)]
    assert pick_successor_main(remaining, 99) == "r1"


def test_负数下标夹到零而不是从尾部数():
    # 负数在 Python 切片里会从尾部数起——静默给出另一个答案。
    remaining = [_member("r0", round=0), _member("r1", round=1)]
    assert pick_successor_main(remaining, -1) == "r0"


def test_没有剩下的成员时没有继任者():
    assert pick_successor_main([], 0) is None


def test_继任者按_round_序挑_不看入参顺序():
    remaining = [_member("late", round=9), _member("early", round=1)]
    assert pick_successor_main(remaining, 0) == "early"


def test_哨兵值就是_JS_的安全整数上界():
    assert MAX_SAFE_INTEGER == 2**53 - 1


# ── 换主图 ──────────────────────────────────────────────────────────


def test_换主图_两个_id_都还在_只是可见性对调():
    nodes = [
        _member("main", round=0, positions={"freeform": {"x": 1, "y": 2}}),
        _member("other", round=1, meta={"hidden": True}, positions={"freeform": {"x": 9, "y": 9}}),
    ]
    out = promote_to_main(nodes, "other")
    assert out["removedIds"] == []  # 换主图不是删节点
    by_id = {n["id"]: n for n in out["nodes"]}
    assert by_id["other"]["meta"]["hidden"] is False
    assert by_id["other"]["positions"] == {"freeform": {"x": 1, "y": 2}}  # 接过旧主图的坐标
    assert by_id["main"]["meta"]["hidden"] is True
    assert by_id["main"]["positions"] == {}  # 退位要清空坐标


def test_换主图_旧主图不保留_parentId():
    nodes = [
        _member("main", round=0, parentId="frame-1"),
        _member("other", round=1, meta={"hidden": True}),
    ]
    by_id = {n["id"]: n for n in promote_to_main(nodes, "other")["nodes"]}
    assert "parentId" not in by_id["main"]


def test_换主图_新主图继承旧主图的_parentId():
    nodes = [
        _member("main", round=0, parentId="frame-1"),
        _member("other", round=1, meta={"hidden": True}),
    ]
    by_id = {n["id"]: n for n in promote_to_main(nodes, "other")["nodes"]}
    assert by_id["other"]["parentId"] == "frame-1"


def test_换主图_没挂组的节点是空操作():
    nodes = [{"id": "free", "type": "image", "positions": {}}]
    out = promote_to_main(nodes, "free")
    assert out["updatedIds"] == []
    assert out["nodes"] == nodes


def test_换主图_空串_groupId_不算挂了组():
    nodes = [{"id": "free", "type": "image", "positions": {}, "groupId": ""}]
    assert promote_to_main(nodes, "free")["updatedIds"] == []


def test_换主图_提自己也是空操作():
    # Why 这条不能少：少了它，一次"提自己"会把 meta.hidden **显式写成 false**
    # ——一个"没被藏过"的节点凭空多出一个字段。
    nodes = [_member("main", round=0), _member("other", round=1, meta={"hidden": True})]
    out = promote_to_main(nodes, "main")
    assert out["updatedIds"] == []
    assert out["nodes"][0] == nodes[0]  # 一字节没动


def test_换主图_更新的是两个节点_顺序跟随数组():
    # Why 顺序跟随**数组顺序**而不是"先新主图后旧主图"：实现是一次遍历
    # `nodes` 走下来的，谁在前面谁先进 updatedIds，与新旧主图无关。
    nodes = [
        _member("main", round=0),
        _member("other", round=1, meta={"hidden": True}),
    ]
    assert promote_to_main(nodes, "other")["updatedIds"] == ["main", "other"]
    # 把顺序倒过来，结果跟着倒
    assert promote_to_main(list(reversed(nodes)), "other")["updatedIds"] == ["other", "main"]


def test_换主图_不动别的组的节点():
    nodes = [
        _member("a-main", "asset-1", round=0),
        _member("a-next", "asset-1", round=1, meta={"hidden": True}),
        _member("b-main", "asset-2", round=0),
    ]
    by_id = {n["id"]: n for n in promote_to_main(nodes, "a-next")["nodes"]}
    assert by_id["b-main"] == nodes[2]


# ── 删掉主图时提升继任者 ────────────────────────────────────────────


def _canvas_of(nodes: list[dict]) -> dict:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []}


def test_删主图_继任者被提上来():
    nodes = [
        _member("main", round=0),
        _member("next", round=1, meta={"hidden": True}),
    ]
    out = promote_deleted_group_mains(_canvas_of(nodes), ["main"])
    by_id = {n["id"]: n for n in out["canvas"]["nodes"]}
    assert by_id["next"]["meta"]["hidden"] is False
    assert [n["id"] for n in out["updatedNodes"]] == ["next"]


def test_删普通成员_什么都不做():
    # 删的不是主图 → 主图还在，可见性没变。
    nodes = [
        _member("main", round=0),
        _member("other", round=1, meta={"hidden": True}),
    ]
    out = promote_deleted_group_mains(_canvas_of(nodes), ["other"])
    assert out["updatedNodes"] == []
    assert out["canvas"]["nodes"] == nodes


def test_整组被删光_没有继任者就不提升():
    nodes = [_member("main", round=0)]
    out = promote_deleted_group_mains(_canvas_of(nodes), ["main"])
    assert out["updatedNodes"] == []


def test_没被碰过的组一个都不进循环():
    nodes = [
        _member("a-main", "asset-1", round=0),
        _member("a-next", "asset-1", round=1, meta={"hidden": True}),
        _member("free"),
    ]
    out = promote_deleted_group_mains(_canvas_of(nodes), ["free"])
    assert out["updatedNodes"] == []


def test_继任者下标用的是主图在完整成员表里的位次():
    # 喂给 pickSuccessorMain 的下标来自**完整**成员表，而参与挑选的成员表
    # 已经过滤掉被删的——要的就是"主图被删前在完整表里的位次"。
    nodes = [
        _member("m0", round=0),
        _member("m1", round=1, meta={"hidden": True}),
        _member("m2", round=2, meta={"hidden": True}),
    ]
    # 删掉主图 m0（位次 0）→ 剩下 [m1, m2]，取位次 0 → m1
    out = promote_deleted_group_mains(_canvas_of(nodes), ["m0"])
    assert out["updatedNodes"][0]["id"] == "m1"


def test_提升之后会调用注入的边重接钩子():
    nodes = [_member("main", round=0), _member("next", round=1, meta={"hidden": True})]
    called: list[int] = []

    def _repoint(edges, canvas_nodes):
        called.append(len(canvas_nodes))
        return [{"id": "repointed"}]

    out = promote_deleted_group_mains(_canvas_of(nodes), ["main"], repoint_edges=_repoint)
    assert called == [2]
    assert out["canvas"]["edges"] == [{"id": "repointed"}]


def test_没提升任何人时_不调用边重接钩子():
    # 判据是"有提升才重接边"——一次空转不该触发一次边重接钩子。
    nodes = [_member("main", round=0)]
    called: list[int] = []

    def _repoint(edges, canvas_nodes):
        called.append(1)
        return []

    promote_deleted_group_mains(_canvas_of(nodes), ["main"], repoint_edges=_repoint)
    assert called == []

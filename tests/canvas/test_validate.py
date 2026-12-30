from canvas.models import CanvasFile, CanvasNode
from canvas.validate import MAX_ISSUES, validate_canvas_file

import random


def _node(node_id: str, **extra: object) -> CanvasNode:
    base: dict[str, object] = {
        "id": node_id,
        "type": "image",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
    }
    base.update(extra)
    return base  # type: ignore[return-value]


def _raw_node(**fields: object) -> CanvasNode:
    """形状可疑的节点（缺 id 之类），供防御性用例构造入站数据。"""
    return fields  # type: ignore[return-value]


def _canvas(nodes: list[CanvasNode], edges: list | None = None) -> CanvasFile:
    return {"version": 1, "mode": "freeform", "nodes": nodes, "edges": edges or []}


def _malformed_canvas(**fields: object) -> CanvasFile:
    """形状不合规的画布（缺容器 / 掺了非对象元素），供防御性用例构造入站数据。"""
    return fields  # type: ignore[return-value]


def _codes(issues: list) -> list[str]:
    return [i.code for i in issues]


def test_节点_id_重复_reject():
    assert "duplicate-node-id" in _codes(validate_canvas_file(_canvas([_node("n1"), _node("n1")])))


def test_Text_节点共享同一_assetId_reject():
    issues = validate_canvas_file(
        _canvas([_node("n1", type="text", assetId="a1"), _node("n2", type="text", assetId="a1")])
    )
    assert "duplicate-text-asset" in _codes(issues)


def test_非_Text_节点共享_assetId_允许():
    # 一个资产可对应多个节点（origin + clone）。
    issues = validate_canvas_file(
        _canvas([
            _node("n1", assetId="a1"),
            _node("n2", assetId="a1", meta={"cloneOf": "n1"}),
        ])
    )
    assert issues == []


def test_边_id_重复_reject():
    edges = [
        {"id": "e1", "source": "n1", "target": "n2", "type": "derivation"},
        {"id": "e1", "source": "n1", "target": "n2", "type": "derivation"},
    ]
    assert "duplicate-edge-id" in _codes(validate_canvas_file(_canvas([_node("n1"), _node("n2")], edges)))


def test_边的端点不存在_reject():
    edges = [{"id": "e1", "source": "n1", "target": "ghost", "type": "derivation"}]
    assert "dangling-edge-endpoint" in _codes(validate_canvas_file(_canvas([_node("n1")], edges)))


def test_悬空_parentId_reject():
    assert "dangling-parent" in _codes(validate_canvas_file(_canvas([_node("n1", parentId="gone")])))


def test_悬空_parentId_在历史基线里已存在且位置未变_容忍():
    previous = _canvas([_node("n1", parentId="gone")])
    incoming = _canvas([_node("n1", parentId="gone")])
    assert validate_canvas_file(incoming, previous) == []


def test_历史悬空_parentId_但位置变了_仍_reject():
    # Why: 位置变了说明这是新改动，不是历史脏数据。
    previous = _canvas([_node("n1", parentId="gone")])
    incoming = _canvas([_node("n1", parentId="gone", positions={"freeform": {"x": 99.0, "y": 0.0}})])
    assert "dangling-parent" in _codes(validate_canvas_file(incoming, previous))


def test_历史悬空_parentId_但_parentId_改了_仍_reject():
    previous = _canvas([_node("n1", parentId="gone")])
    incoming = _canvas([_node("n1", parentId="also-gone")])
    assert "dangling-parent" in _codes(validate_canvas_file(incoming, previous))


def test_parentId_成环_reject():
    issues = validate_canvas_file(
        _canvas([_node("g1", type="group", parentId="g2"), _node("g2", type="group", parentId="g1")])
    )
    assert "parent-cycle" in _codes(issues)


def test_最多收集_5_条_issue():
    many = [_node("dup") for _ in range(12)]
    assert len(validate_canvas_file(_canvas(many))) <= 5


# ── 边界与防御性补充用例 ────────────────────────────────────────
# 两类：① 主用例之外的行为（missing-node-id、5 条上限的等号、
# positions 键集）；② 防御性钉子——坏形状必须产出 issue 而不是抛异常。


def test_合法画布_放行():
    # 对照组：父节点在位、边端点齐全、链上无环 —— 一条 issue 都不该冒出来。
    # 没有这条，任何"见到 parentId 就报悬空"的实现也能骗过上面所有用例。
    canvas = _canvas(
        [_node("g1", type="group"), _node("n1", parentId="g1"), _node("n2", parentId="n1")],
        edges=[{"id": "e1", "source": "n1", "target": "n2", "type": "derivation"}],
    )
    assert validate_canvas_file(canvas) == []


# ── 字段类型层：类型不合格的数据归这一层拒，下面几条的 code 归属随之改变 ──
#
# 校验分**两层**：先查字段类型，再查图不变量。若只有容器形状那一句，这些
# "某个字段类型不对"的输入会被**图不变量那一层**兜住——行为一样是拒，但归属错了，
# 而且字段类型一失败就**短路、一条图不变量都不跑**。
#
# 有了这一层：这些输入的 code 从 `missing-node-id` / `dangling-*` / `invalid-canvas-shape`
# 变成 `invalid-field-type`。**断言的是"哪一层拒的"，不是"拒不拒"**。


def test_缺_id_的节点_reject():
    # 节点 id 必须是**非空字符串**：缺 id 的节点由字段类型层拒。
    issues = validate_canvas_file(_canvas([_raw_node(type="image", positions={"freeform": {"x": 0.0, "y": 0.0}})]))
    assert "invalid-field-type" in _codes(issues)


def test_空串_id_的节点_reject():
    # 空串 id 是个查不到的引用目标，字段类型层把它挡在门外。
    issues = validate_canvas_file(
        _canvas([_raw_node(id="", type="image", positions={"freeform": {"x": 0.0, "y": 0.0}})])
    )
    assert "invalid-field-type" in _codes(issues)


def test_缺_id_且带_parentId_的节点_拒绝而不是抛异常():
    # Why: 校验函数的契约是"对任意 JSON 形状都返回 issue"。若后续环节拿
    # node["id"] 去取值，这种节点会让坏数据从"被拒"变成 500——而校验函数
    # 存在的意义恰恰是处理坏结构。
    issues = validate_canvas_file(
        _canvas([_raw_node(type="group", positions={"freeform": {"x": 0.0, "y": 0.0}}, parentId="gone")])
    )
    assert "invalid-field-type" in _codes(issues)


def test_不可哈希的_parentId_拒绝而不是抛异常():
    # Why: 入站 JSON 的形状由客户端决定，parentId 可能是 list/dict。直接拿去
    # `in` 集合会抛 TypeError(unhashable)，坏数据同样变成 500。
    # 这一条由字段类型层挡，**不是**图不变量。
    issues = validate_canvas_file(_canvas([_node("n1", parentId=["gone"])]))
    assert "invalid-field-type" in _codes(issues)


def test_不可哈希的边端点_拒绝而不是抛异常():
    # 同 parentId：端点值不可哈希时也不能抛；由字段类型层挡它。
    edges = [{"id": "e1", "source": ["n1"], "target": "n1", "type": "derivation"}]
    issues = validate_canvas_file(_canvas([_node("n1")], edges))
    assert "invalid-field-type" in _codes(issues)


def test_缺_source_的边_拒绝而不是抛异常():
    # 端点的另一半：source 缺键（不是"不可哈希"）也要拒，不能抛。
    edges = [{"id": "e1", "target": "n1", "type": "derivation"}]
    issues = validate_canvas_file(_canvas([_node("n1")], edges))
    assert "invalid-field-type" in _codes(issues)


def test_缺_nodes_键的画布_拒绝而不是抛异常():
    # Why: 入站 body 的形状由客户端决定。入口直接 json.loads 原始 body、
    # 不过 pydantic 模型，所以 {"version":1,"mode":"freeform","edges":[]} 这种缺
    # nodes 键的体真会走到这儿——不能退化成 500。
    # nodes 是必填键：缺键由字段类型层直接拒。
    canvas = _malformed_canvas(version=1, mode="freeform", edges=[])
    assert "invalid-field-type" in _codes(validate_canvas_file(canvas))


def test_缺_edges_键的画布_拒绝而不是抛异常():
    canvas = _malformed_canvas(version=1, mode="freeform", nodes=[_node("n1")])
    assert "invalid-field-type" in _codes(validate_canvas_file(canvas))


def test_容器里掺了非对象元素_拒绝而不是抛异常():
    # nodes / edges 里塞了字符串这种非对象元素：数组元素必须是对象，
    # 所以两条都归字段层，且**短路**——图不变量一条都不跑。
    canvas = _malformed_canvas(
        version=1, mode="freeform", nodes=[_node("n1"), "junk"], edges=["junk"]
    )
    codes = _codes(validate_canvas_file(canvas))
    assert len(codes) == 2
    assert set(codes) == {"invalid-field-type"}


# ── 字段类型层 ───────────────────────────────────────────────────
# 每个可选字段、必填字段与容器形状各有一条用例：类型不合格一律拒。
# 下面每一条对应一格字段约束。


def test_显式_null_不合格_缺键才合格():
    """可选字段只接受**缺键**，显式 null 一律不合格。

    Why 这是最容易漏的一格：Python 的 `.get()` 把"缺键"与"值为 None"合并成
    同一个值，而校验要区分"没给"与"给了 null"。用 `raw.get(k) is None` 判
    "有没有给"，显式 null 这一整类就会全部漏过去。
    """
    base = _node("n1")
    for field in ("hiddenAssetIds",):
        issues = validate_canvas_file(_canvas([base]) | {field: None})  # type: ignore[operator]
        assert "invalid-field-type" in _codes(issues), field
    # 缺键照常放行（对照组：证明上一条拒的是 null，不是这个字段本身）。
    assert _codes(validate_canvas_file(_canvas([base]))) == []


def test_节点上的可选字段_给_null_一律不合格():
    for field in ("assetId", "parentId", "groupId", "round", "isEmpty", "data", "meta", "size"):
        node = {**_node("n1"), field: None}
        issues = validate_canvas_file(_canvas([node]))
        assert "invalid-field-type" in _codes(issues), field


def test_顶层_version_与_mode_是必填且必须是数字与字符串():
    canvas = _canvas([_node("n1")])
    assert "invalid-field-type" not in _codes(validate_canvas_file(canvas))

    for broken in ({"version": "1"}, {"version": None}, {"mode": 1}, {"mode": None}):
        issues = validate_canvas_file({**canvas, **broken})
        assert "invalid-field-type" in _codes(issues), broken

    for missing in ("version", "mode"):
        partial = {k: v for k, v in canvas.items() if k != missing}
        assert "invalid-field-type" in _codes(validate_canvas_file(partial)), missing


def test_布尔不算数字():
    # Why 必须单独钉：Python 里 `isinstance(True, int)` 是**真**（`True == 1`），
    # 布尔会被当成数字混过去。少这一句，`version: true` / `round: false` 都会被放行。
    assert "invalid-field-type" in _codes(validate_canvas_file({**_canvas([_node("n1")]), "version": True}))
    assert "invalid-field-type" in _codes(
        validate_canvas_file(_canvas([{**_node("n1"), "round": True}]))
    )
    assert "invalid-field-type" in _codes(
        validate_canvas_file(_canvas([{**_node("n1"), "isEmpty": 1}]))
    )


def test_data_与_meta_必须是对象_数组和标量都不行():
    # data / meta 是记录类型：数组不算记录，标量更不行。
    for bad in ([], "oops", 1):
        assert "invalid-field-type" in _codes(
            validate_canvas_file(_canvas([{**_node("n1"), "data": bad}]))
        ), bad


def test_边的_type_是必填():
    # Why 这条容易看漏：边虽然只有 derivation 一种常用值，但 type 是必填的
    # 字符串键。读侧默认（`edge.type ?? "derivation"`）管的是**历史上已经
    # 存在的**无 type 边，不是**新提交**的。
    edges = [{"id": "e1", "source": "n1", "target": "n1"}]
    assert "invalid-field-type" in _codes(validate_canvas_file(_canvas([_node("n1")], edges)))
    ok = [{"id": "e1", "source": "n1", "target": "n1", "type": ""}]
    assert _codes(validate_canvas_file(_canvas([_node("n1")], ok))) == []


def test_空串_parentId_视同没有父_放行():
    """空串 parentId 视同没有父：**真值判断**里 `""` 是假值。

    Why 这条容易误报：按 `is None` 判"有没有父"，空串两关都过得去，
    于是会推出一条 `dangling-parent`。前端把"没有父"写成 `""` 是常见写法。
    """
    assert _codes(validate_canvas_file(_canvas([{**_node("n1"), "parentId": ""}]))) == []


def test_字段类型不过时_短路_图不变量一条都不跑():
    # 字段类型不过即短路：不再跑图不变量。照跑的后果不是多报几条，而是
    # **把诊断挤掉**——形状坏时每条边都被顺带报成悬空，真正的原因淹没在噪音里。
    canvas = _malformed_canvas(
        version=1,
        mode="freeform",
        nodes=[{"id": 123, "type": "image"}],
        edges=[{"id": "e1", "source": "nope", "target": "nope", "type": "derivation"}],
    )
    codes = set(_codes(validate_canvas_file(canvas)))
    assert codes == {"invalid-field-type"}


def test_入站不是一个对象_拒绝而不是抛异常():
    # json.loads 的产物可能是数组或标量。
    issues = validate_canvas_file(["not", "a", "canvas"])  # type: ignore[arg-type]
    assert _codes(issues) == ["invalid-canvas-shape"]


def test_历史悬空_但_positions_多出一个_mode_仍_reject():
    # Why: "positions 未变"是按整张 positions 比的——每个 mode 都得对得上。
    # 若被放宽成"只看当前 mode"或"只看 freeform"，多出一个 workflow mode（用户
    # 在工作流视图里挪过它）会被当成没动过，历史容忍的范围就悄悄扩大了。
    previous = _canvas([_node("n1", parentId="gone")])
    incoming = _canvas([
        _node(
            "n1",
            parentId="gone",
            positions={"freeform": {"x": 0.0, "y": 0.0}, "workflow": {"x": 5.0, "y": 5.0}},
        )
    ])
    assert "dangling-parent" in _codes(validate_canvas_file(incoming, previous))


def test_历史悬空_节点是这次新加的_仍_reject():
    # 容忍以 (nodeId, parentId) 为单位，不是"上次基线里有悬空就整份放行"。
    previous = _canvas([_node("n1")])
    incoming = _canvas([_node("n1"), _node("n2", parentId="gone")])
    assert "dangling-parent" in _codes(validate_canvas_file(incoming, previous))


def test_历史悬空_换个节点挂同一个父_仍_reject():
    # 上一版是 n1 挂着已经消失的 gone，这一版 n1 没了、换成 n2 挂同一个 gone。
    # 父 id 与位置都对得上，但节点不是同一个 —— 不是同一段历史，必须拒。
    # （这条同时钉住容忍集构造里"上一版那个节点在入站里已经不存在"的分支。）
    previous = _canvas([_node("n1", parentId="gone")])
    incoming = _canvas([_node("n2", parentId="gone")])
    assert "dangling-parent" in _codes(validate_canvas_file(incoming, previous))


def test_本次保存删掉父节点_子节点原地不动_仍_reject():
    # Why: 容忍的判据是"这一对在**上次基线里就**是悬空的"，不是"父在入站里不在位"
    # （"历史脏数据不能把 last-good 永远卡死"）。上一版里 g1 还在、n1 好好挂在它
    # 下面；这一版把 g1 删了、n1 就在原地——这个悬空是**本次保存新产生**的，
    # 是活的编辑问题，不是陈年烂账。
    # 漏掉"父在上一版里也就位"这一条，这类孤儿会被当成历史脏数据放行落盘。
    previous = _canvas([_node("g1", type="group"), _node("n1", parentId="g1")])
    incoming = _canvas([_node("n1", parentId="g1")])
    assert "dangling-parent" in _codes(validate_canvas_file(incoming, previous))


def test_自指的_parentId_成环_reject():
    # 环检测的边界：一跳就回到自己（seen 初值里已含起点）。
    issues = validate_canvas_file(_canvas([_node("g1", type="group", parentId="g1")]))
    assert "parent-cycle" in _codes(issues)


def test_issue_收满_5_条就停():
    # Why: 上限是"前 5 条"，不是"最多报 5 类"。12 个重名节点应恰好
    # 产出 5 条，且全是 duplicate-node-id——后来的问题不再收集。
    # 上面那条 `<= 5` 单独看，被改成"只收集 1 条"也能过，所以这条要钉等号。
    issues = validate_canvas_file(_canvas([_node("dup") for _ in range(12)]))
    assert len(issues) == MAX_ISSUES
    assert set(_codes(issues)) == {"duplicate-node-id"}


# ── "绝不抛"的**面**证据：原子值 × 位置的穷举扫描 + 固定种子的随机结构 ────
#
# 上面每一条用例都是"点"，本函数的契约却是"**任意** JSON 形状都只报 issue、绝不抛"
# （模块 docstring 第一段）。这一组把"点"铺成"面"：把感兴趣的原子值放到每个字段
# 位置上扫一遍，再用固定种子随机拼出上千个嵌套结构。
#
# Why 种子固定：失败必须可复现——随机测试不能变成"有时红"，那等于没有证据。

_ATOMS: list[object] = [
    None, True, False, 0, 1, -1, 0.5, -0.0, 10**40,
    float("nan"), float("inf"), float("-inf"),
    "", "n1", "0", "gone", "\ud800",
    [], [1], [None], [[]], ["n1"],
    {}, {"x": 1}, {"freeform": {"x": 0, "y": 0}}, {"0": "a"},
]

_TOP_LEVEL_FIELDS = ("version", "mode", "nodes", "edges", "hiddenAssetIds")
_NODE_FIELDS = (
    "id", "type", "positions", "size", "sizes",
    "assetId", "groupId", "round", "parentId", "isEmpty", "data", "meta",
)
_EDGE_FIELDS = ("id", "source", "sourceHandle", "target", "targetHandle", "type", "data")

_RANDOM_SEED = 20260921
_RANDOM_SAMPLES = 2000
_RANDOM_MAX_DEPTH = 4
_RANDOM_KEYS = ("id", "type", "nodes", "edges", "parentId", "x", "y", "0", "gone", "positions")


def _random_json(rng: random.Random, depth: int) -> object:
    """带种子的随机 JSON 值；到顶就只回标量。

    分布刻意不均匀：真实的坑多半在"值本身是容器、里面又是怪东西"那一层
    （`positions` / `sizes` / `data` / `meta` 都是一层 record），所以容器占一半。
    """
    if depth >= _RANDOM_MAX_DEPTH or rng.random() < 0.5:
        return rng.choice(_ATOMS)
    if rng.random() < 0.5:
        return [_random_json(rng, depth + 1) for _ in range(rng.randrange(4))]
    return {
        rng.choice(_RANDOM_KEYS): _random_json(rng, depth + 1)
        for _ in range(rng.randrange(4))
    }


def _no_raise_problem(
    canvas: object, previous: object, label: str, *, probe=validate_canvas_file
) -> str | None:
    """跑一次；抛了 / 没回列表 / 越过上限都回一条可读描述，否则 None。

    `probe` 可注入，只为让 `test_扫描探针本身是活的` 拿一个会抛的假探针
    验证"判据真的看得见异常"——不必去改模块全局。
    """
    try:
        issues = probe(canvas, previous)
    except Exception as error:  # noqa: BLE001 - 契约就是"绝不抛"，任何异常都要被看见
        return f"{label} → {type(error).__name__}: {error}"
    if not isinstance(issues, list):
        return f"{label} → 没回列表，回了 {type(issues).__name__}"
    if len(issues) > MAX_ISSUES:
        return f"{label} → 吐了 {len(issues)} 条，越过 MAX_ISSUES"
    return None


def _run_cases(cases: list[tuple[object, object, str]], expected: int) -> None:
    """跑一批 (canvas, previous, label)。

    Why 先钉 `len(cases)`：清单被写成一个**空**的推导式（或筛选条件写反）时，
    下面那条 `assert not problems` 会**全绿**——"什么都没跑"与"跑了都没问题"
    必须分得开。
    """
    assert len(cases) == expected, f"用例清单自己就少了：{len(cases)} != {expected}"
    problems = [
        problem
        for canvas, previous, label in cases
        for problem in [_no_raise_problem(canvas, previous, label)]
        if problem is not None
    ]
    assert not problems, (
        f"第一道闸抛异常（或在结果上越界），共 {len(problems)} 例：\n  " + "\n  ".join(problems[:20])
    )


def test_任意原子值放到任意顶层字段_只报_issue_不抛():
    cases = [
        ({**_canvas([_node("n1")]), field: atom}, None, f"{field}={atom!r}")
        for atom in _ATOMS
        for field in _TOP_LEVEL_FIELDS
    ]
    _run_cases(cases, len(_ATOMS) * len(_TOP_LEVEL_FIELDS))


def test_任意原子值放到任意节点字段_只报_issue_不抛():
    cases = [
        (_canvas([{**_node("n1"), field: atom}]), None, f"node.{field}={atom!r}")
        for atom in _ATOMS
        for field in _NODE_FIELDS
    ]
    _run_cases(cases, len(_ATOMS) * len(_NODE_FIELDS))


def test_任意原子值放到任意边字段_只报_issue_不抛():
    cases = [
        (
            _canvas([_node("n1")], [{"id": "e1", "source": "n1", "target": "n1", "type": "derivation", field: atom}]),
            None,
            f"edge.{field}={atom!r}",
        )
        for atom in _ATOMS
        for field in _EDGE_FIELDS
    ]
    _run_cases(cases, len(_ATOMS) * len(_EDGE_FIELDS))


def test_任意原子值当基线_只报_issue_不抛():
    # 基线从盘上来，形状由老文件决定——nodes 不是数组这种坏基线也要只报 issue。
    canvas = _canvas([_node("n1", parentId="gone")])
    cases = [
        (canvas, previous, f"previous={previous!r}")
        for atom in _ATOMS
        for previous in (atom, {"version": 1, "mode": "freeform", "nodes": atom, "edges": []})
    ]
    _run_cases(cases, len(_ATOMS) * 2)


def test_随机结构_只报_issue_不抛():
    """固定种子随机结构的扫描——"任意形状"那句话的**面**证据。

    Why 同时随机 `previous`：历史容忍集那一段的入参也来自盘上，是另一半攻击面。
    """
    rng = random.Random(_RANDOM_SEED)
    cases = []
    for index in range(_RANDOM_SAMPLES):
        canvas = _random_json(rng, 0)
        previous = None if index % 2 else _random_json(rng, 0)
        cases.append((canvas, previous, f"#{index} canvas={canvas!r} previous={previous!r}"))
    _run_cases(cases, _RANDOM_SAMPLES)


def test_扫描探针本身是活的_能抓到崩溃():
    """★ 上面那几条若被写成"永远不抛"，全绿也是假的。

    拿一个**必定会抛**的假探针喂给同一条判据，要求它报出问题——
    判据抓不到异常，上面那 2000+ 次扫描就什么都没验。
    """
    def explode(*_args: object) -> list:
        raise RuntimeError("探针在岗")

    problem = _no_raise_problem({}, None, "探针自检", probe=explode)
    assert problem is not None and "RuntimeError" in problem, problem

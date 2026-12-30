"""第一道闸：结构校验。

Why: 只校验 durable 不变量（id 唯一性、引用完整性、父子关系），
业务 payload 一律放开。

本函数的另一条契约：**对任意 JSON 形状都返回 issue 列表，绝不抛异常**。
它存在的意义就是处理坏结构，若在坏结构上抛 KeyError / TypeError，坏数据
就从"被拒"退化成 500。本仓的 HTTP 入口是 `json.loads` 原始 body、不经
pydantic 模型——入口什么都不兜——所以形状判定必须落在本文件。

同理，"什么算画布容器"（`is_canvas_container`）也只在这里定义一份：第一道闸与冷加载
的容器闸判的是同一件事，两处各写一遍就会各自漂移——同一个文件在一条路上是画布、
在另一条路上是坏的。
"""

from collections.abc import Callable
import math
from typing import Any

from .constants import MAX_ISSUES
from .errors import ValidationIssue
from .models import CanvasFile, CanvasNode

ReportIssue = Callable[[str, str], None]


def _is_object_entry(item: object) -> bool:
    """元素级判据：容器里的一个条目必须是对象。

    Why 单独成一个函数：这是**两道闸共用的那一句**。入站校验（本文件的
    `_object_entries`）与冷加载的容器闸（`is_canvas_container`）对"什么算画布"
    只能有一份实现——各写一遍就会各自漂移，同一个文件在一条路上是画布、在另一条路上
    是坏的。
    """
    return isinstance(item, dict)


def _is_object_list(value: object) -> bool:
    """它是不是"对象数组"：数组，且**每个元素都是对象**。

    Why 元素这一层不能省：只判"是数组"时，`{"nodes": [1]}` 会被放行到写盘裁剪，
    `prune._prune_node` 的 `node.get(...)` 当场 AttributeError——本该是"文件坏了 →
    留证后放行替换"，实际表现成一次 500，而且留证那一步根本没跑到。
    """
    return isinstance(value, list) and all(_is_object_entry(item) for item in value)


def is_canvas_container(value: object) -> bool:
    """它是不是一份画布文件该有的容器形状：对象，且 nodes / edges 都是对象数组。

    Why 判据与第一道闸同源（`_is_object_entry`）：冷加载与入站校验对"什么算画布"
    不能有两套说法，否则同一个文件在一条路上是画布、在另一条路上是坏的。
    """
    if not isinstance(value, dict):
        return False
    return _is_object_list(value.get("nodes")) and _is_object_list(value.get("edges"))


def _object_entries(value: object, field: str, report: ReportIssue) -> list[CanvasNode]:
    """取出容器里的对象元素；形状不对就报一条 issue，返回能读的那部分。

    Why: 入站画布是客户端给的 JSON——`nodes` / `edges` 可能缺键、不是数组，
    或掺了字符串这种非对象元素。契约是"坏形状 → issue"，不是抛
    KeyError / AttributeError。（HTTP 入口直接 json.loads 原始 body，没有
    pydantic 兜形状。）
    """
    if not isinstance(value, list):
        report("invalid-canvas-shape", f"canvas.{field} is missing or not a list")
        return []
    # Why 用共用的元素判据取可读部分：与 is_canvas_container 判的是同一件事
    # （非对象元素 = 不是画布容器），只是这里要留下 issue、并且把能读的带下去。
    entries = [item for item in value if _is_object_entry(item)]
    if len(entries) != len(value):
        report("invalid-canvas-shape", f"canvas.{field} contains non-object entries")
    return entries  # type: ignore[return-value]


def _node_id(node: CanvasNode) -> str | None:
    """节点的可用 id：非空字符串才算，其余（缺键 / null / 空串 / 非字符串）返回 None。"""
    node_id = node.get("id")
    if isinstance(node_id, str) and node_id != "":
        return node_id
    return None


# `undefined` 的哨兵。Python 里 `None` 已经是 `null`，两者**不相等**
# （严格不等会区分 undefined 与 null），
# 所以缺键必须有自己的哨兵。与下面 `_MISSING` 分开：那个区分"字段缺键"，
# 这个模拟运行时值，两者在可选链短路语义上要能分辨。
_UNDEFINED = object()


def _object_keys(value: object) -> list[object]:
    """取 JS 对象自有可枚举键的等价物。

    Why 不能只判 `isinstance(dict)`：空值合并只把 **null / undefined** 退化成空集，
    其余值按 ToObject 语义走——数组与字符串有下标键
    （字符串 "ab" 给出 ["0", "1"]），数字与布尔没有自有可枚举属性（给空集）。
    判据写窄了，"两边都读不出"会被读成"形状不对 → 变了"，
    方向恰好与契约相反（本判据要求判相等 → 容忍）。
    """
    if value is None or value is _UNDEFINED:
        return []
    if isinstance(value, dict):
        return list(value.keys())
    if isinstance(value, str):
        # JS 的键是 UTF-16 码元下标；星平面字符（U+10000 以上）在 JS 里占两个键、
        # 在 Python 里是一个码点。这一格只影响"positions 是字符串"这种畸形基线，
        # 判定方向不受影响（两边都是"读不出 x/y"），故不追这个差。
        return [str(index) for index in range(len(value))]
    if isinstance(value, list):
        return [str(index) for index in range(len(value))]
    return []


def _js_index(value: object, key: str) -> object:
    """按 JS 可选链取属性：null / undefined 短路成 undefined，其余取属性，缺则 undefined。"""
    if value is None or value is _UNDEFINED:
        return _UNDEFINED
    if isinstance(value, dict):
        return value.get(key, _UNDEFINED)
    if isinstance(value, (list, str)):
        if key.isdigit() and int(key) < len(value):
            return value[int(key)]
        return _UNDEFINED
    return _UNDEFINED


def _js_member(value: object, name: str) -> object:
    """按 JS 可选链取命名属性：只有 null / undefined 短路；标量没有这个属性，也回 undefined。"""
    if value is None or value is _UNDEFINED:
        return _UNDEFINED
    if isinstance(value, dict):
        return value.get(name, _UNDEFINED)
    return _UNDEFINED


def _js_strict_eq(left: object, right: object) -> bool:
    """JS 严格相等的原始值语义。

    Why 不能直接用 Python 的 `==`：0 与 False、1 与 True 在 Python 里都判**真**，
    而 JS 的严格不等看类型——0 与 false 类型不同即不等。类型不同即不等。
    NaN 与自身也判不等，Python 的 nan 与自身同样判不等，
    所以数字这一支直接用 `==` 就够。
    """
    if left is None or right is None or left is _UNDEFINED or right is _UNDEFINED:
        return left is right
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right  # 只有同为同一个布尔值才算相等（1 与 true 类型不同）
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, str) and isinstance(right, str):
        return left == right
    return left is right


def _positions_equal(old_node: CanvasNode, new_node: CanvasNode) -> bool:
    """判断两次 positions 是否相等。

    Why 不能按直觉判"形状一致才算没变"：本判据有三处反直觉，
    任何一处按直觉写都会与契约分道扬镳，而且**每一处的方向都不同**：

    1. 取空集语义 —— `null` 与 `undefined` 都**退化成空集**，于是"两边都读不出"
       判**相等**（容忍）。老画布里 `positions: null` 或整个键缺失完全可能
       （基线存的是 JSON 解析的原始产物，不是规范化之后的），
       按直觉判"形状不对 → 变了"会让**本该放行的保存被 409**。
    2. `undefined` 与 `null` **不等** —— 一侧取成 undefined、另一侧显式 null 时
       判**不等**；Python 的 `None == None` 会判相等（更松）。
    3. `0` 与 `false` **不等** —— 类型不同即严格不等；Python 的 `0 == False`
       会判相等（更松，少拒一次）。

    另外最后一支比较"这一侧到底有没有这个 mode"：两边都缺时相等，不会误判。
    """
    left = old_node.get("positions", _UNDEFINED)
    right = new_node.get("positions", _UNDEFINED)
    # Why 去重同时保序：同一 mode 出现两次没有意义。
    modes = list(dict.fromkeys([*_object_keys(left), *_object_keys(right)]))
    for mode in modes:
        key = str(mode)
        left_position = _js_index(left, key)
        right_position = _js_index(right, key)
        if (
            not _js_strict_eq(_js_member(left_position, "x"), _js_member(right_position, "x"))
            or not _js_strict_eq(_js_member(left_position, "y"), _js_member(right_position, "y"))
            or (left_position is _UNDEFINED) != (right_position is _UNDEFINED)
        ):
            return False
    return True


def _build_tolerated_dangling(
    nodes: list[CanvasNode], previous: CanvasFile | None
) -> set[tuple[str, str]]:
    """历史容忍集：上次 durable 基线里就存在的完全相同 (nodeId, parentId)
    悬空关系，且 positions 未变。

    nodes 是入站画布**已过滤**的节点列表（见 validate_canvas_file 的 ⓪ 步）。

    Why: 不能让历史脏数据把 last-good 永远卡死。

    结构两步：先收集基线节点 id；再建 "id -> 节点" 的映射
    （同 id 时后写覆盖），消费端**按 id 查一条**。
    """
    tolerated: set[tuple[str, str]] = set()
    if previous is None:
        return tolerated

    # Why: 基线读不出节点清单时宁可不容忍——少容忍只会多拒，是安全方向。
    previous_nodes = previous.get("nodes") if isinstance(previous, dict) else None
    if not isinstance(previous_nodes, list):
        return tolerated

    previous_ids: set[str] = set()
    for node in previous_nodes:
        if not isinstance(node, dict):
            continue
        node_id = _node_id(node)
        if node_id is not None:
            previous_ids.add(node_id)

    # ★ 第二步：建 "id -> 节点" 的映射。同 id **后写覆盖**——
    # 基线里同 id 出现两条时只看得到**最后一条**。
    #
    # Why 不能"任何一条对上就容忍"：基线里同 id 挂了两个
    # 不同父是畸形数据，只认最后一条，于是入站取第一条时**对不上、拒**；
    # 逐条遍历则任何一条对上就放行——把一次拒绝变成落盘。
    legacy_dangling_by_id: dict[str, CanvasNode] = {}
    for old_node in previous_nodes:
        if not isinstance(old_node, dict):
            continue
        old_id = _node_id(old_node)
        parent_id = old_node.get("parentId")
        # Why: 父 id 必须是字符串才算一条"历史悬空关系"。非字符串进不了容忍集
        # （它也没法当集合元素——不可哈希值会抛 TypeError），落回正常判定被拒。
        # 判真值而不是判 None：按 parentId 的真值判断，空串是假值。
        if old_id is None or not parent_id or not isinstance(parent_id, str):
            continue
        # ⚠️ 关键判据，漏了它容忍会比预期宽：这一对必须在**上次基线里就**是悬空的。
        # 父若在 previous 里存在，说明本次保存**新产生**了这个悬空（典型：删掉
        # group 而子节点留在原地）——那是活的编辑问题，不是历史脏数据。
        # 容忍的理由只是"历史脏数据不能把 last-good 永远卡死"：
        # 它救的是陈年烂账，不是本次的误操作。
        if parent_id in previous_ids:
            continue
        # 后写覆盖：不判"已存在就跳过"，直接赋值。
        legacy_dangling_by_id[old_id] = old_node

    # 消费端：按 id 取基线节点，比较 parentId 与 positions。
    # Why 遍历**入站节点原表**而不是按 id 去重后的 dict：第四步循环走的是
    # 节点原表，同 id 两条各判各的；去重会漏掉前一条。
    for new_node in nodes:
        node_id = _node_id(new_node)
        parent_id = new_node.get("parentId")
        if node_id is None or not parent_id or not isinstance(parent_id, str):
            continue
        legacy_node = legacy_dangling_by_id.get(node_id)
        if legacy_node is None or legacy_node.get("parentId") != parent_id:
            continue
        if not _positions_equal(legacy_node, new_node):
            continue
        tolerated.add((node_id, parent_id))
    return tolerated


def _find_parent_cycles(nodes: list[CanvasNode]) -> list[str]:
    """走一遍 parentId 链，返回**每个检出环的起点节点 id**（按 nodes 顺序）。

    Why 返回列表而不是"第一个环就 return"：已解析集合只标记
    **走过的路径**、外层按节点顺序跳过已解析的起点。
    两个**不相交**的环因此各报一条。只报第一个会让
    n 个环在诊断里缩成 1 条——决定（拒不拒）不受影响，丢的是排障信息。

    Why 用 dict 而不是遍历查找父：映射保存 id→父，同 id **后写覆盖**，
    取的是最后一条。
    """
    parent_of: dict[str, object] = {}
    for node in nodes:
        node_id = _node_id(node)
        parent_id = node.get("parentId")
        # Why 判真值而不是判 None：按 parentId 的真值判断——
        # 空串是假值，整条不进映射。
        if node_id is None or not parent_id:
            continue
        parent_of[node_id] = parent_id

    cycles: list[str] = []
    resolved: set[str] = set()
    for node in nodes:
        start = _node_id(node)
        if start is None or start in resolved:
            continue
        path: list[str] = []
        path_indexes: set[str] = set()
        current: object = start
        # Why 每次迭代都重判 `isinstance(current, str)`：父 id 可能不是字符串
        # （基线里什么形状都有），取不到就自然收尾，
        # 这里靠类型判停，不能让它变成不可哈希的集合查找。
        while isinstance(current, str) and current and current not in resolved:
            if current in path_indexes:
                cycles.append(start)
                break
            path_indexes.add(current)
            path.append(current)
            current = parent_of.get(current)
        # 整条路径（含环上的节点）标记为已解析，后续起点不再重走。
        resolved.update(path)
    return cycles


# 区分"**缺键**"与"值为 null"。这是本层全部要点所在：
# zod 的可选字段只接受缺键（undefined），**显式 null 一律不合格**。
# Python 的 `dict.get(key)` 把两者都回成 None——用它判就等于把 null 当没给。
_MISSING = object()


def _is_json_number(value: object) -> bool:
    """它算不算一个 JSON 数字。

    Why 必须排掉 bool：Python 里布尔是 int 的子类（True 等价于 1），
    而布尔不是数字，必须单独排。
    少这一句，`version: true` / `round: false` 都会被放行。

    Why 必须排掉 `NaN`：数字校验把 NaN **单列**成 nan 类型并拒掉
    （真跑消息 `version: Expected number, received nan`）。
    Python 这边 `isinstance(float("nan"), float)` 是**真**，不显式排就放行。
    这一格在本侧**可达**——HTTP 入口是 `json.loads` 原始 body，
    而 Python 的 json 默认认 `NaN` 字面量（标准 JSON 解析遇到 NaN 字面量会先抛）。

    `±Infinity` **不排**：数字校验收它（`received number`），
    两边真跑一致——所以这里判的是"是不是 JSON 数字"，不是"是不是有限"。
    """
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return not (isinstance(value, float) and math.isnan(value))


def _type_issue(path: str, expected: str, value: object) -> ValidationIssue:
    return ValidationIssue(
        code="invalid-field-type",
        detail=f"{path} {expected} but is {type(value).__name__}",
    )


def _check_string(
    raw: dict[str, Any], key: str, path: str, issues: list[ValidationIssue], *, min_length: int = 0
) -> None:
    value = raw.get(key, _MISSING)
    if value is _MISSING:
        issues.append(ValidationIssue(code="invalid-field-type", detail=f"{path}.{key} is required"))
        return
    if not isinstance(value, str):
        issues.append(_type_issue(f"{path}.{key}", "must be a string", value))
    elif len(value) < min_length:
        issues.append(
            ValidationIssue(
                code="invalid-field-type", detail=f"{path}.{key} must not be empty"
            )
        )


def _check_optional(
    raw: dict[str, Any], key: str, path: str, issues: list[ValidationIssue], predicate, expected: str
) -> None:
    """可选字段：**缺键放行**；在就必须满足判据（`null` 不满足）。"""
    value = raw.get(key, _MISSING)
    if value is _MISSING:
        return
    if not predicate(value):
        issues.append(_type_issue(f"{path}.{key}", expected, value))


def _is_record(value: object) -> bool:
    """zod 的记录校验：普通对象。数组、null、标量都不算。"""
    return isinstance(value, dict)


def _is_position(value: object) -> bool:
    return (
        isinstance(value, dict)
        and _is_json_number(value.get("x"))
        and _is_json_number(value.get("y"))
    )


def _is_size(value: object) -> bool:
    return (
        isinstance(value, dict)
        and _is_json_number(value.get("width"))
        and _is_json_number(value.get("height"))
    )


def _check_record_of(
    raw: dict[str, Any],
    key: str,
    path: str,
    issues: list[ValidationIssue],
    element_predicate,
    *,
    required: bool,
) -> None:
    value = raw.get(key, _MISSING)
    if value is _MISSING:
        if required:
            issues.append(ValidationIssue(code="invalid-field-type", detail=f"{path}.{key} is required"))
        return
    if not _is_record(value):
        issues.append(_type_issue(f"{path}.{key}", "must be an object", value))
        return
    for element_key, element in value.items():
        if not element_predicate(element):
            issues.append(
                ValidationIssue(
                    code="invalid-field-type",
                    detail=f"{path}.{key}[{element_key}] has the wrong shape",
                )
            )


def _list_entries(raw: dict[str, Any], key: str) -> list:
    """字段值是数组时取它，否则取空——**非数组绝不迭代**。

    Why 不能写 `raw.get(key) or []`：`or` 只接得住**假值**。真值但不可迭代的标量
    （`3` / `0.5` / `True`）会径直进 `enumerate` → `TypeError`，本该 409 的输入
    退化成 500——而"坏形状 → issue，不是抛"正是本文件的立身契约。
    另一头，字符串与字典**是可迭代的**，于是被逐**字符** / 逐**键**各报一遍：
    `nodes: "n1"` 会产出 3 条（`n`、`1`、容器本身），而正确判据只报 1 条。

    这一格由数组校验在字段层接住，且**失败即短路**——
    元素这一层根本不会跑。所以形状不对时：容器本身的
    `isinstance(value, list)` 判据报一条，元素层保持沉默。
    """
    value = raw.get(key)
    return value if isinstance(value, list) else []


def validate_field_types(incoming: object) -> list[ValidationIssue]:
    """第一层：字段类型（入口 schema 校验）。

    **这一层之前整段缺失**。缺它的后果不是"少报几条 issue"，
    而是**本该 409 的输入被收下并落盘**：`hiddenAssetIds: null`、`parentId: null`、
    `assetId: null`、顶层缺 `version` / `mode`。它与本项目"缺失 ≠ null"的立身理由
    正面对冲——那本是对这道陷阱的**第二层保险**，却被拆掉了。

    字段清单：
    - 画布：`version` 键必须在且是数字；`mode` 非空字符串；`nodes` / `edges` 必须是数组；
      `hiddenAssetIds` 可选，若在必须是字符串数组。
    - 节点：`id` 非空字符串；`type` 字符串；`positions` 可选，若在必须是 `{x,y}` 数字对象；
      `size` 可选 `{width,height}`；`sizes` 可选同类记录的记录；`assetId` / `groupId` /
      `parentId` 可选字符串；`round` 可选数字；`isEmpty` 可选布尔；`data` / `meta` 可选对象。
    - 边：`id` / `source` / `target` 非空字符串；`type` 字符串；`sourceHandle` /
      `targetHandle` 可选字符串；`data` 可选对象。

    两处有意放宽：
    - `positions` 在完整校验里是**必填**，但写路径先规范化 positions，
      会把非法/缺失的 positions 修成 `{}`，所以那条 required 在这里是**死条款**。
      本实现没有做 positions 规范化，若在这里套用 required，会**更严**。所以：
      **缺键放行、在就必须合形状**。
    - `type` 在两边都是"任意 string"——**不查枚举**。节点类型全集是业务侧的事。
    """
    issues: list[ValidationIssue] = []
    if not isinstance(incoming, dict):
        return [ValidationIssue(code="invalid-field-type", detail="canvas is not an object")]

    _check_optional(incoming, "version", "canvas", issues, _is_json_number, "must be a number")
    if "version" not in incoming:
        issues.append(ValidationIssue(code="invalid-field-type", detail="canvas.version is required"))
    _check_string(incoming, "mode", "canvas", issues)

    for field in ("nodes", "edges"):
        value = incoming.get(field, _MISSING)
        if value is _MISSING:
            issues.append(ValidationIssue(code="invalid-field-type", detail=f"canvas.{field} is required"))
        elif not isinstance(value, list):
            issues.append(_type_issue(f"canvas.{field}", "must be an array", value))

    hidden = incoming.get("hiddenAssetIds", _MISSING)
    if hidden is not _MISSING:
        if not isinstance(hidden, list) or not all(isinstance(item, str) for item in hidden):
            issues.append(_type_issue("canvas.hiddenAssetIds", "must be an array of strings", hidden))

    for index, node in enumerate(_list_entries(incoming, "nodes")):
        path = f"nodes[{index}]"
        if not isinstance(node, dict):
            issues.append(_type_issue(path, "must be an object", node))
            continue
        _check_string(node, "id", path, issues, min_length=1)
        _check_string(node, "type", path, issues)
        _check_record_of(node, "positions", path, issues, _is_position, required=False)
        _check_optional(node, "size", path, issues, _is_size, "must be an object with width/height")
        _check_record_of(node, "sizes", path, issues, _is_size, required=False)
        for key in ("assetId", "groupId", "parentId"):
            _check_optional(node, key, path, issues, lambda v: isinstance(v, str), "must be a string")
        _check_optional(node, "round", path, issues, _is_json_number, "must be a number")
        _check_optional(node, "isEmpty", path, issues, lambda v: isinstance(v, bool), "must be a boolean")
        for key in ("data", "meta"):
            _check_optional(node, key, path, issues, _is_record, "must be an object")

    for index, edge in enumerate(_list_entries(incoming, "edges")):
        path = f"edges[{index}]"
        if not isinstance(edge, dict):
            issues.append(_type_issue(path, "must be an object", edge))
            continue
        for key in ("id", "source", "target", "type"):
            _check_string(edge, key, path, issues, min_length=1 if key != "type" else 0)
        for key in ("sourceHandle", "targetHandle"):
            _check_optional(edge, key, path, issues, lambda v: isinstance(v, str), "must be a string")
        _check_optional(edge, "data", path, issues, _is_record, "must be an object")

    return issues


def validate_canvas_file(
    incoming: CanvasFile, previous: CanvasFile | None = None
) -> list[ValidationIssue]:
    """校验入站画布的结构；返回 issue 列表，空列表 = 放行。

    previous 是上次落盘的 last-good 基线，只用于悬空 parentId 的历史容忍。
    """
    issues: list[ValidationIssue] = []

    def push(code: str, detail: str) -> None:
        # Why: 只留前 5 条就收手——调用方只需要"被拒 + 大致原因"，
        # 一份彻底损坏的画布能产出成千上万条 issue。
        if len(issues) < MAX_ISSUES:
            issues.append(ValidationIssue(code=code, detail=detail))

    # ⓪ 容器形状：画布本身是对象吗，nodes / edges 是对象数组吗
    if not isinstance(incoming, dict):
        # Why: json.loads 的产物可能是数组或标量，读 .get 就 AttributeError 了。
        return [ValidationIssue(code="invalid-canvas-shape", detail="canvas is not an object")]

    # ⓪′ **字段类型层**（入口 schema 校验）。
    # Why 位置在容器形状之后、图不变量之前：先做 schema 校验，**类型不过就短路**。
    # 照跑图不变量的后果不是多报几条，
    # 而是**把诊断挤掉**：形状坏时每条边都被顺带报成 dangling-edge-endpoint，
    # 真正的原因淹没在噪音里。
    field_issues = validate_field_types(incoming)
    if field_issues:
        return field_issues[:MAX_ISSUES]

    nodes = _object_entries(incoming.get("nodes"), "nodes", push)
    edges = _object_entries(incoming.get("edges"), "edges", push)

    # ① 节点 id 重复
    node_ids: set[str] = set()
    for node in nodes:
        node_id = _node_id(node)
        if node_id is None:
            push("missing-node-id", "node without a non-empty id")
            continue
        if node_id in node_ids:
            push("duplicate-node-id", f"node id repeated: {node_id}")
        node_ids.add(node_id)

    # ② Text 节点共享同一 assetId。非 Text 节点共享是合法的：同一资产可以有
    #    origin + clone 两个节点。
    text_asset_owners: dict[str, str] = {}
    for node in nodes:
        if node.get("type") != "text":
            continue
        asset_id = node.get("assetId")
        if not isinstance(asset_id, str) or asset_id == "":
            continue
        node_id = _node_id(node)
        if node_id is None:
            continue  # 缺 id 已在 ① 报过，整份保存必被拒
        owner = text_asset_owners.get(asset_id)
        if owner is not None:
            push("duplicate-text-asset", f"text asset {asset_id} shared by {owner} and {node_id}")
        else:
            # ★ 判据是"主人已存在就报、否则写入"——
            # **撞了就只报不改**：主人一旦定下就不再覆盖，后面每条都跟**第一个**
            # 主人配对。无条件覆盖会让第二条 issue 的主人变成上一个节点（`n2` 而不是
            # `n1`），条数一样、人不一样——条数对照抓不到这种差。
            text_asset_owners[asset_id] = node_id

    # ③ 边 id 重复 / 边的端点必须指向真实节点
    edge_ids: set[str] = set()
    for edge in edges:
        edge_id = edge.get("id")
        if isinstance(edge_id, str):
            if edge_id in edge_ids:
                push("duplicate-edge-id", f"edge id repeated: {edge_id}")
            edge_ids.add(edge_id)
        # Why: 端点先判字符串再查集合——入站 JSON 的端点可能是 list/dict，
        # 直接 `in` 会抛 TypeError(unhashable)。
        source = edge.get("source")
        if not isinstance(source, str) or source not in node_ids:
            push("dangling-edge-endpoint", f"edge {edge_id} source missing: {source}")
        target = edge.get("target")
        if not isinstance(target, str) or target not in node_ids:
            push("dangling-edge-endpoint", f"edge {edge_id} target missing: {target}")

    # ④ 悬空 parentId（新增 / 移动 / 改挂的才拒；历史脏数据见容忍集）
    tolerated = _build_tolerated_dangling(nodes, previous)
    for node in nodes:
        parent_id = node.get("parentId")
        # Why 判的是**真值**而不是 `is None`：
        # 按 parentId 的真值判断——空串是假值，整条跳过。
        # 若判 `is None`，空串两关（None 判 + isinstance 判）
        # 都过得去，于是推出 `dangling-parent` ——**一份本该放行的保存被 409**，
        # 而且 detail 里 group 名是空的，排障时会误以为父节点丢了。
        # 前端把"没有父"写成 `""` 是常见写法，可达性不低。
        #
        # 走到这里时 parent_id 只可能是三种：非空字符串 / 空串 / 缺键——字段类型层
        # 已经把 list / dict / 数字 / 布尔挡在前面并短路了。
        # 所以 `not parent_id` 在这里恰好等价于 JS 的假值判断。
        if not parent_id:
            continue
        node_id = _node_id(node)
        if node_id is None:
            continue  # 缺 id 已被字段层挡下（`string().min(1)`），这里只是防御
        # Why: 父 id 是字符串才可能命中真实节点；非字符串一律算悬空——直接拿去
        # `in` 集合会抛 TypeError。（非字符串现在到不了这里，见上。）
        if isinstance(parent_id, str):
            if parent_id in node_ids:
                continue
            if (node_id, parent_id) in tolerated:
                continue
        push("dangling-parent", f"node {node_id} points at missing group {parent_id}")

    # ⑤ parentId 环。按每个未解析的起点各报一条，
    #    所以不相交的多个环要各报一条，不能只报第一个。
    for cycle_at in _find_parent_cycles(nodes):
        push("parent-cycle", f"parentId cycle through node {cycle_at}")

    return issues


# MAX_ISSUES 的唯一定义处在 constants.py，这里只是再导出（调用方按原接口取值）。
# is_canvas_container 也在这里导出：它是"什么算画布容器"的唯一定义处，冷加载
# （service._parse_canvas）必须用同一份，不能自己再写一遍。
__all__: list[str] = ["MAX_ISSUES", "is_canvas_container", "validate_canvas_file"]

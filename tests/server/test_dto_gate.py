"""`server/dto_whitelist.py` —— 带 DTO 类的路由缺的那道未知字段闸。

这一层只钉**判据与文案**，不碰 HTTP（应答体由 `app.py` 拼，接线是调度员的活）。

期望行为按路由分组列在下面各节；白名单与嵌套结构以 `src/server/dto_whitelist.py` 的
`WHITELIST_CHILDREN` / `DTO_ALLOWED_FIELDS` 为准。

行为一览：

| 请求 | 期望输出 |
|---|---|
| 六条路由各 + `foo` | `400 {"message":["property foo should not exist"],"error":"Bad Request","statusCode":400}` |
| 六条路由的干净体 | 放行（路由照跑） |
| `{"nodeIds":[],"foo":1}` | `["property foo should not exist","nodeIds must contain at least 2 elements"]` |
| `{"nodeIds":…,"z":2,"0":1}` | `["property 0 should not exist","property z should not exist"]` |
| `{"nodeIds":…,"b":2,"2":1,"a":3}` | `["property 2 should not exist","property b should not exist","property a should not exist"]` |
| `{"nodeIds":…,"foo":1,"bar":2}` | `["property foo should not exist","property bar should not exist"]` |
| **`POST api/canvas`（无 DTO 声明）** | **放行**（未知字段原样过） |

⚠️ 最后一行是本包**最该被钉住**的一条：这道闸**不覆盖 `POST api/canvas`**。
"""

import pytest

from canvas.plugin_data import bucket_keys
from server.dto_whitelist import (
    DTO_ALLOWED_FIELDS,
    DTO_ROUTE_ADD_NODE,
    DTO_ROUTE_EXECUTE_GROUP,
    DTO_ROUTE_FILE_NODE,
    DTO_ROUTE_FOCUS,
    DTO_ROUTE_GENERATE_IMAGE,
    DTO_ROUTE_GENERATE_VIDEO,
    DTO_ROUTE_GROUP,
    DTO_ROUTE_GROUP_RECENT_OUTPUTS,
    DTO_ROUTE_MEDIA_NODE,
    DTO_ROUTE_NODES_DELETE,
    DTO_ROUTE_NODES_DETAIL,
    DTO_ROUTE_NODES_GROUP,
    DTO_ROUTE_PLACEHOLDER,
    DTO_ROUTE_PLACEHOLDER_CLEANUP,
    DTO_ROUTE_PLACEHOLDER_FAIL,
    DTO_ROUTE_PLACEHOLDER_GROUP,
    DTO_ROUTE_PLUGIN_DATA,
    DTO_ROUTE_PLUGIN_DATA_READ,
    DTO_ROUTE_SELECTION,
    DTO_ROUTE_TABLE_NODE,
    DTO_ROUTE_TEXT_EDIT_STATE,
    DTO_ROUTE_TAGS_CREATE,
    DTO_ROUTE_TAGS_DELETE,
    DTO_ROUTE_TAGS_ORDER,
    DTO_ROUTE_TAGS_UPDATE,
    DTO_ROUTE_TEXT_NODE,
    DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
    DTO_ROUTE_TEXT_NODE_REVERT_EDITS,
    DTO_ROUTE_UNGROUP,
    WHITELIST_CHILDREN,
    check_dto_gate,
    report_unknown_dto_fields,
    unknown_dto_field_messages,
    unknown_dto_fields,
)
from server.dto_whitelist import (
    _PROTOTYPE_BLIND_KEYS,
    PROTOTYPE_BLIND_KEYS,
)

# 消息模板：未知键一律报这一句（`{name}` 是字段名），不做转义或截断。
WHITELIST_MESSAGE = "property {name} should not exist"

# 六条路由，与 `DTO_ALLOWED_FIELDS` 的键一致。
# 路由键的拼法是 "<METHOD> api/canvas/<path>"，见 `src/server/dto_whitelist.py` 的
# `DTO_ROUTE_GROUP` 等常量。
ALL_SIX_ROUTES = (
    DTO_ROUTE_GROUP,
    DTO_ROUTE_UNGROUP,
    DTO_ROUTE_TAGS_CREATE,
    DTO_ROUTE_TAGS_UPDATE,
    DTO_ROUTE_TAGS_ORDER,
    DTO_ROUTE_TAGS_DELETE,
)

# 后补的十条（本包）。每条都在下面第 6 节里有：白名单、嵌套与输出形状。
ALL_TEN_ROUTES = (
    DTO_ROUTE_ADD_NODE,
    DTO_ROUTE_NODES_DETAIL,
    DTO_ROUTE_NODES_DELETE,
    DTO_ROUTE_FOCUS,
    DTO_ROUTE_TEXT_NODE,
    DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
    DTO_ROUTE_TEXT_NODE_REVERT_EDITS,
    DTO_ROUTE_TABLE_NODE,
    DTO_ROUTE_MEDIA_NODE,
    DTO_ROUTE_FILE_NODE,
)

# 小修批收进来的七条（原先在各自的路由文件里手写闸）。每条都在第 7 节里有：
# 白名单、嵌套与输出形状。
ALL_SEVEN_ROUTES = (
    DTO_ROUTE_NODES_GROUP,
    DTO_ROUTE_SELECTION,
    DTO_ROUTE_TEXT_EDIT_STATE,
    DTO_ROUTE_PLUGIN_DATA,
    DTO_ROUTE_PLUGIN_DATA_READ,
    DTO_ROUTE_PLACEHOLDER_GROUP,
    DTO_ROUTE_GROUP_RECENT_OUTPUTS,
)

# 欠账清理①收进来的四条（原先在 `routers/generation.py` 里手写闸）。每条在第 8 节
# 里有：白名单与嵌套结构。四条**都平铺**（无 `@ValidateNested`）。
ALL_FOUR_ROUTES = (
    DTO_ROUTE_PLACEHOLDER,
    DTO_ROUTE_PLACEHOLDER_FAIL,
    DTO_ROUTE_PLACEHOLDER_CLEANUP,
    DTO_ROUTE_EXECUTE_GROUP,
)

# E 族四件批（2026-10-01）收进来的两条（`GenerateController` 的两条生成口）。
# 两条**都平铺**（`@ValidateNested` 在 `GenerateImageDto` / `GenerateVideoDto` /
# `GenerateBaseDto` 三类里出现 0 次）⇒ 不建 `WHITELIST_CHILDREN` 条目，走平铺那条路。
# 白名单见下面两条生成路由的用例。
ALL_TWO_GENERATE_ROUTES = (
    DTO_ROUTE_GENERATE_IMAGE,
    DTO_ROUTE_GENERATE_VIDEO,
)

# 每条路由一个**合法**的请求体（全部落在白名单内），用来证明闸不误伤。
CLEAN_BODIES = {
    DTO_ROUTE_GROUP: {"nodeIds": ["a", "b"]},
    DTO_ROUTE_UNGROUP: {"groupId": "g"},
    DTO_ROUTE_TAGS_CREATE: {"name": "n", "kind": "keyword", "revision": 0},
    DTO_ROUTE_TAGS_UPDATE: {"revision": 0},
    DTO_ROUTE_TAGS_ORDER: {"tagIds": [], "revision": 0},
    DTO_ROUTE_TAGS_DELETE: {"revision": 0},
}


# ── 1. 白名单本身：逐条对照六个 DTO 类 ───────────────────────────────
#
# 每条断言右边那串键与 `DTO_ALLOWED_FIELDS` 的对应条目一致。
# 名单的判据：一个键上挂着至少一个 DTO 校验器 装饰器，它就在名单里。


def test_register_covers_exactly_the_twenty_nine_checked_routes() -> None:
    """表里只许有这**二十九条**——十二条平铺 + 十七条带 schema。

    多一条就是"又推广了"，而推广正是本轮翻过车的地方。
    判据是"核过没有"，不是"像不像"：每条路由的白名单都在下面第 6 / 7 / 8 / 9 节
    逐条钉住；没核过的一条都不在里面。
    """
    assert (
        set(DTO_ALLOWED_FIELDS)
        == set(ALL_SIX_ROUTES)
        | set(ALL_TEN_ROUTES)
        | set(ALL_SEVEN_ROUTES)
        | set(ALL_FOUR_ROUTES)
        | set(ALL_TWO_GENERATE_ROUTES)
    )
    assert set(WHITELIST_CHILDREN) == (
        set(ALL_TEN_ROUTES) | set(ALL_SEVEN_ROUTES) | {"table_filter_input"}
    )
    # 平铺那十二条不进 `WHITELIST_CHILDREN`（它们没有嵌套孩子），
    # 所以 `check_dto_gate` 对它们走的是原来那条平铺路径。
    assert (
        set(WHITELIST_CHILDREN)
        & (set(ALL_SIX_ROUTES) | set(ALL_FOUR_ROUTES) | set(ALL_TWO_GENERATE_ROUTES))
        == set()
    )


def test_生成两条的白名单逐块等于那两个_DTO_类() -> None:
    """E 族四件批那两条：白名单 = 基类 ＋ 本类。

    - `GenerateImageDto` **继承** `GenerateBaseDto`：基类九键 ＋ 本类三键
      ＝ **12 键**；
    - `GenerateVideoDto` **不继承**、自己写全＝ **15 键**（与图片那条的差：
      多 `video_paths` / `audio_paths` / `new_round`，少…… 一条不少——两条的
      `prompt` 都在，只是视频那条**没有** `@IsNotEmpty`）。
    """
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_GENERATE_IMAGE] == frozenset(
        {
            "backend",
            "model_id",
            "prompt",
            "display_prompt",
            "params",
            "source_node_id",
            "replace_node_id",
            "source_tool",
            "filename",
            "image_paths",
            "text_paths",
            "count",
        }
    )
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_GENERATE_VIDEO] == frozenset(
        {
            "backend",
            "model_id",
            "prompt",
            "display_prompt",
            "params",
            "image_paths",
            "video_paths",
            "audio_paths",
            "text_paths",
            "source_node_id",
            "replace_node_id",
            "new_round",
            "count",
            "source_tool",
            "filename",
        }
    )
    # 反向：视频那条**没有**图片那条没有的键，图片那条也没有视频独有的键。
    assert "new_round" not in DTO_ALLOWED_FIELDS[DTO_ROUTE_GENERATE_IMAGE]
    assert "video_paths" not in DTO_ALLOWED_FIELDS[DTO_ROUTE_GENERATE_IMAGE]
    assert "audio_paths" not in DTO_ALLOWED_FIELDS[DTO_ROUTE_GENERATE_IMAGE]


def test_生成两条_未知键报_400_且合法体放行() -> None:
    """两条都走平铺路径：未知键报 `property x should not exist`，合法键一条不报。"""
    for route in ALL_TWO_GENERATE_ROUTES:
        assert check_dto_gate(route, {"backend": "comfyui", "prompt": "p"}) is None
        assert (
            check_dto_gate(route, {"backend": "comfyui", "not_a_key": 1})
            == "property not_a_key should not exist"
        )
    # 两条的白名单**不共用**：`image_paths` 在两条上都合法，`new_round` 只视频合法。
    assert check_dto_gate(DTO_ROUTE_GENERATE_IMAGE, {"new_round": True}) == (
        "property new_round should not exist"
    )
    assert check_dto_gate(DTO_ROUTE_GENERATE_VIDEO, {"new_round": True}) is None


def test_post_api_canvas_is_not_a_registered_route() -> None:
    """★ `POST api/canvas` **不在**表里，而且问它就是抛。

    这条路由的 body 没有登记 DTO 白名单，因此不登记在 `DTO_ALLOWED_FIELDS` 里；
    `unknown_dto_fields` 对它抛 `ValueError`。
    """
    with pytest.raises(ValueError):
        unknown_dto_fields("POST api/canvas", {"nodes": [], "foo": 1})


def test_group_whitelist_is_group_nodes_dto() -> None:
    """`GroupNodesDto` —— 三个键。"""
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_GROUP] == frozenset(
        {"nodeIds", "label", "layout"}
    )


def test_ungroup_whitelist_is_ungroup_dto() -> None:
    """`UngroupDto` —— 一个键：`groupId`。"""
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_UNGROUP] == frozenset({"groupId"})


def test_create_tag_whitelist_is_create_canvas_tag_dto() -> None:
    """`CreateCanvasTagDto` —— `name` / `kind` / `revision`。"""
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_CREATE] == frozenset(
        {"name", "kind", "revision"}
    )


def test_update_tag_whitelist_is_update_canvas_tag_dto() -> None:
    """`UpdateCanvasTagDto` —— 多一个 `color`（创建那条没有）。"""
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_UPDATE] == frozenset(
        {"name", "color", "revision"}
    )


def test_reorder_tags_whitelist_is_reorder_canvas_tags_dto() -> None:
    """`ReorderCanvasTagsDto` —— `tagIds` / `revision`。"""
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_ORDER] == frozenset(
        {"tagIds", "revision"}
    )


def test_delete_tag_whitelist_is_delete_canvas_tag_dto() -> None:
    """`DeleteCanvasTagDto` —— 只有 `revision`（id 在路径上）。"""
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_DELETE] == frozenset({"revision"})


def test_kind_is_whitelisted_on_create_but_not_on_update() -> None:
    """`kind` 只在创建那条的白名单上，改那条没有它。

    这一格容易"顺手统一"：两条标签路由看起来是同一族，但白名单不一样——
    拿创建那张表去判 `PATCH`，`kind` 会被误放行。
    """
    assert "kind" in DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_CREATE]
    assert "kind" not in DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_UPDATE]


def test_color_is_whitelisted_on_update_but_not_on_create() -> None:
    """反向那一格：`color` 只在改那条上。"""
    assert "color" in DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_UPDATE]
    assert "color" not in DTO_ALLOWED_FIELDS[DTO_ROUTE_TAGS_CREATE]


# ── 2. `Object.keys` 的键序 ──────────────────────────────────────────


def test_bucket_keys_hoists_array_index_keys() -> None:
    """键序：`{"nodeIds":…,"z":2,"0":1}` → `["property 0 …","property z …"]`。

    也就是 `"0"` 被提到了 `"z"` **前面**——即使它在 JSON 文本里排在后面。
    """
    assert bucket_keys({"nodeIds": [], "z": 2, "0": 1}) == ["0", "nodeIds", "z"]


def test_bucket_keys_sorts_index_half_numerically_not_lexically() -> None:
    """键序：`{"nodeIds":…,"b":2,"2":1,"a":3}` → `["2","nodeIds","b","a"]`。

    `"2"` 那个键整块提到最前；剩下三个**保持插入序**（`nodeIds` 在 `b` 前、`b` 在
    `a` 前）——**不能按字母排**，否则 `a` 会跑到 `b` 前面。
    """
    assert bucket_keys({"nodeIds": [], "b": 2, "2": 1, "a": 3}) == [
        "2",
        "nodeIds",
        "b",
        "a",
    ]


def test_bucket_keys_index_half_ascending() -> None:
    """下标样那一半按**数值**升序，不是字典序（`"10"` 在 `"9"` 后面）。"""
    assert bucket_keys({"z": 0, "10": 0, "9": 0, "0": 0}) == [
        "0",
        "9",
        "10",
        "z",
    ]


@pytest.mark.parametrize("key", ["01", "-1", "1.0", " 1", "1e0", "0x1", ""])
def test_bucket_keys_rejects_non_canonical_index_strings(key: str) -> None:
    """`"01"` / `"-1"` / `"1.0"` 这些**不是** array index（ECMA-262 §6.1.7）。

    判的是**规范写法**，不是"能不能转成数"——`int("01")` 能转，但 JS 不把它
    当下标键。把它们也算进去，键序就会与 `Object.keys` 的规则分叉。
    """
    assert bucket_keys({"z": 0, key: 0}) == ["z", key]


def test_bucket_keys_boundary_of_the_index_range() -> None:
    """`2**32 - 2` 是下标键、`2**32 - 1` **不是**（上界是**开**的）。

    `src/canvas/plugin_data.py` 的 `bucket_keys` 把这一条写成了 `"4294967295"` 不是
    ——两处实现取的是同一条规范，这里把它钉死。
    """
    assert bucket_keys({"z": 0, str(2**32 - 2): 0}) == [str(2**32 - 2), "z"]
    assert bucket_keys({"z": 0, str(2**32 - 1): 0}) == ["z", str(2**32 - 1)]


def test_bucket_keys_refuses_non_string_keys() -> None:
    """非字符串键要**叫得响**，不能当成"未知字段"混过去。

    JS 的对象键只可能是字符串，Python 侧收到非字符串键说明调用方用错了——
    凭空发明一种处理方式比抛出来更糟。正常路径到不了这里（`json.loads` 的键必是 `str`）。
    """
    with pytest.raises(TypeError):
        bucket_keys({1: "a"})  # type: ignore[dict-item]


def test_bucket_keys_keeps_plain_insertion_order() -> None:
    """没有下标键时，**原样**是插入序（这条与 Python 的 `dict` 恰好同结果）。"""
    assert bucket_keys({"foo": 0, "bar": 0, "baz": 0}) == ["foo", "bar", "baz"]


# ── 3. 未知字段的判定 ────────────────────────────────────────────────


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_a_single_unknown_field_is_caught_on_every_route(route: str) -> None:
    """六条路由各加一个 `foo`：六条都判为未知字段（400）。"""
    payload = dict(CLEAN_BODIES[route])
    payload["foo"] = 1
    assert unknown_dto_fields(route, payload) == ("foo",)


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_clean_body_has_no_unknown_field(route: str) -> None:
    """干净体一个都不报（放行）。"""
    assert unknown_dto_fields(route, CLEAN_BODIES[route]) == ()


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_empty_body_has_no_unknown_field(route: str) -> None:
    """空体没有"未知字段"这回事——那一格是**形状**错误（`_extract_*` 管）。

    `{}` 与"整个 body 缺席"都回 400，但消息**全是约束的**
    （例如 group：`nodeIds must be an array` 那三条），**没有一条 whitelist**。
    """
    assert unknown_dto_fields(route, {}) == ()


def test_multiple_unknown_fields_come_back_in_object_keys_order() -> None:
    """多个未知字段按 `Object.keys` 序返回：`["foo …","bar …"]`。"""
    payload = {"nodeIds": ["a", "b"], "foo": 1, "bar": 2}
    assert unknown_dto_fields(DTO_ROUTE_GROUP, payload) == ("foo", "bar")


def test_unknown_field_order_uses_js_key_order_not_json_text_order() -> None:
    """键序：`{"nodeIds":…,"z":2,"0":1}` → 数组**第一条是 `"0"`**。

    所以两条都未知时，发出去那句必须是 `property 0 should not exist`
    ——按 JSON 文本序会发成 `property z …`。
    """
    payload = {"nodeIds": ["a", "b"], "z": 2, "0": 1}
    assert unknown_dto_fields(DTO_ROUTE_GROUP, payload) == ("0", "z")


def test_whitelist_membership_ignores_the_value() -> None:
    """键在不在名单里与**值**无关：判据是"这个键在不在白名单里"。

    所以 `label: null` 放行、`foo: null` 照报——用 `value is not None` 判会把
    后一格漏掉（而 `{"…","foo":null}` 仍是 400）。
    """
    assert unknown_dto_fields(DTO_ROUTE_GROUP, {"nodeIds": ["a", "b"], "label": None}) == ()
    assert unknown_dto_fields(DTO_ROUTE_GROUP, {"nodeIds": ["a", "b"], "foo": None}) == ("foo",)


# ── 3b. 十三个逃得掉的键名（**两条机制**）────────────────────────────
#
# ⚠️ 这一节分两半，因为**逃掉的原因有两条**，只看一条就会漏（漏过一次）：
#
#   A. 白名单查的是"这个键有没有登记元数据"；登记表是**对象字面量**——
#      原型链上的名字读出来都是真值。
#      → `Object.getOwnPropertyNames(Object.prototype)`，**12** 个。
#   B. `stripProtoKeys` 在实例化**之前** `delete` 掉三个键名：`__proto__`、
#      `prototype`、`constructor`，**并且递归**。
#      三个里两个已被 A 覆盖，**`prototype` 是 A 盖不住的补集**，**1** 个。
#
# **两半都手抄一遍**（而不是直接用模块里那个常量），否则常量写错时测试跟着一起错。
# ⚠️ 但**手抄不是校验方式**——漏格正是"只看表里有几个、没有逐个验"造成的。
# 所以下面除了"表 == 两半的并集"，还单钉一条**把 B 的三个名字逐个过一遍**
# （`test_strip_proto_keys_...`）。

# 机制 A：原型链上的十二个名字（逐个键名单独喂进去都不报）。
MEASURED_PROTOTYPE_CHAIN_KEYS = (
    "constructor",
    "__defineGetter__",
    "__defineSetter__",
    "hasOwnProperty",
    "__lookupGetter__",
    "__lookupSetter__",
    "isPrototypeOf",
    "propertyIsEnumerable",
    "toString",
    "valueOf",
    "__proto__",
    "toLocaleString",
)

# 机制 B：`stripProtoKeys` 删的那**三个**。
# 注意这里是"它删了哪三个"，**不是**"哪三个逃"——其中两个已被 A 覆盖。
MEASURED_STRIPPED_PROTO_KEYS = ("__proto__", "prototype", "constructor")

# 消费的那一份 = 两半的并集（13 个）。`sorted` 只为让用例次序稳定。
MEASURED_ESCAPING_KEYS = tuple(
    sorted(set(MEASURED_PROTOTYPE_CHAIN_KEYS) | set(MEASURED_STRIPPED_PROTO_KEYS))
)


def test_module_table_matches_the_measured_set_exactly() -> None:
    """模块里那张表与两半的并集**十三个**相等——多一个少一个都不行。

    多一个 = 把一个本该报的键放走；少一个 = 把一个本该放走的键报成 400。
    **两半都要在**：只有 A 那十二个，`prototype` 就是活分叉（曾经如此）。
    """
    assert PROTOTYPE_BLIND_KEYS == frozenset(MEASURED_ESCAPING_KEYS)
    assert len(PROTOTYPE_BLIND_KEYS) == 13
    # 两半都是真子集，且 A 那半一个不能少。
    assert set(MEASURED_PROTOTYPE_CHAIN_KEYS) <= PROTOTYPE_BLIND_KEYS
    assert set(MEASURED_STRIPPED_PROTO_KEYS) <= PROTOTYPE_BLIND_KEYS
    # A 盖不住的那一个，必须靠 B 进来——这条把"删掉 B 那半"钉红。
    assert set(MEASURED_PROTOTYPE_CHAIN_KEYS) != PROTOTYPE_BLIND_KEYS


@pytest.mark.parametrize("key", MEASURED_STRIPPED_PROTO_KEYS)
@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_strip_proto_keys_three_names_escape_individually(route: str, key: str) -> None:
    """★ `stripProtoKeys` 删的**三个**键名，**逐个**单独喂进去都不报。

    Why 逐个而不是"看表里有几个"：复核那次靠逐个验才发现表里少了 `prototype`
    ——"表里列了几个"根本不是校验方式。这条对三个名字各跑一遍，
    将来 `stripProtoKeys` 多删一个键名，改表时漏了就会红在这儿。
    """
    payload = dict(CLEAN_BODIES[route])
    payload[key] = 1
    assert unknown_dto_fields(route, payload) == ()
    assert unknown_dto_field_messages(route, payload) == ()


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_prototype_escapes_at_the_top_level_of_a_six_route(route: str) -> None:
    """`prototype` 单独钉一条（它是**新补的**那一个，值得有自己的用例）。

    `{"nodeIds":["a","b"],"prototype":1}` → **放行**。
    补之前我们对它报 `property prototype should not exist`。
    """
    payload = dict(CLEAN_BODIES[route])
    payload["prototype"] = 1
    assert unknown_dto_fields(route, payload) == ()
    assert check_dto_gate(route, payload) is None


def test_the_private_alias_is_the_same_object() -> None:
    """下划线别名与公开名指向**同一个** `frozenset`——不是第二份名单。

    `src/server/routers/small_routes.py`（另一个包，同一条闸）import 的就是
    那个下划线名；它那边写明"这些名字必须两处一致"。这条钉住"只有一份"。
    """
    assert _PROTOTYPE_BLIND_KEYS is PROTOTYPE_BLIND_KEYS


@pytest.mark.parametrize("key", MEASURED_ESCAPING_KEYS)
@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_prototype_named_keys_escape_the_gate(route: str, key: str) -> None:
    """★ 这十三个键名在**六条路由上**都不报——放行。

    方向：这十三个是**放行**的。若报 400，就与白名单语义反向分叉
    （那次是"我们放行、期望 400"）。**两个方向都要防。**
    """
    payload = dict(CLEAN_BODIES[route])
    payload[key] = 1
    assert unknown_dto_fields(route, payload) == ()


@pytest.mark.parametrize(
    "key",
    [
        "foo",
        "zzz-probe",
        "0",
        "toString2",
        "ToString",
        "toString ",
        # `prototype` 补进来之后，这些近似写法必须**照报**——
        # 防的是"把豁免写成前缀/大小写不敏感匹配"那种过度放宽。
        "Prototype",
        "prototype2",
        "prototype ",
        "_prototype",
    ],
)
def test_near_misses_of_the_prototype_keys_are_still_flagged(key: str) -> None:
    """逃掉的**只有**那十三个精确名字——近似写法照报。

    这条防的是"把豁免写成前缀/大小写不敏感匹配"那种过度放宽。
    `group` 路由上逐个单独喂：

    | 键名 | 期望输出 |
    |---|---|
    | `foo` / `zzz-probe` / `0` | `["property <名> should not exist"]` |
    | `toString2` / `ToString` / `toString ` | 同上 |
    | **`Prototype` / `prototype2` / `prototype ` / `_prototype`** | **同上（照报）** |
    | `prototype_x` / `__proto__x` | 同上 |

    —— 后两行是**补 `prototype` 之后专门补测的**：豁免是**精确匹配**，
    不是前缀/后缀/大小写不敏感。
    """
    payload = {"nodeIds": ["a", "b"], key: 1}
    assert unknown_dto_fields(DTO_ROUTE_GROUP, payload) == (key,)


def test_prototype_escape_does_not_swallow_a_real_unknown_neighbour() -> None:
    """逃掉的是**那一个键**，不是整张表。

    `{"nodeIds":…,"toString":1,"baz":1}` → message 里**只有 `baz`**
    ——`toString` 不在里面。这条把"只漏一个"钉死。
    """
    payload = {"nodeIds": ["a", "b"], "toString": 1, "baz": 1}
    assert unknown_dto_fields(DTO_ROUTE_GROUP, payload) == ("baz",)


def test_nested_objects_are_not_whitelisted_here() -> None:
    """本模块对六条路由**只看顶层**——这六条的白名单里一个嵌套 `@ValidateNested` 都没有。

    ⚠️ 这是"这六条不需要"，不是"嵌套不存在"：嵌套的白名单与父路径前缀由
    `unknown_dto_field_messages` 对 `WHITELIST_CHILDREN` 的十条/七条处理。

    | 请求体 | 嵌套输出 |
    |---|---|
    | `{"assetPath":"/a/b.png","position":{"x":1,"y":2,"z":3}}` | `["position.property z should not exist"]` |
    | `{"…","position":{"x":1,"y":2,"foo":9,"0":8}}` | `["position.property 0 should not exist","position.property foo should not exist"]` |
    | `{"…","position":{"x":1,"y":2,"toString":3}}` | 放行（原型豁免在嵌套层**同样**生效） |

    前缀由 `_nested_whitelist_message` 按整句加上去、
    嵌套层里 `"0"` 也照样提到 `"foo"` 前面。**六条路由不走这一层**（它们的 schema
    没有孩子）；带嵌套的那几条路由在下面的第 6 / 7 节。
    """
    payload = {"nodeIds": ["a", "b"], "layout": {"nested": 1}}
    # `layout` 在白名单里，所以顶层不报；它**值**不合法是另一道闸（`_extract_*`）的事。
    assert unknown_dto_fields(DTO_ROUTE_GROUP, payload) == ()


@pytest.mark.parametrize(
    "payload",
    ["str", 5, 5.5, True, None, ["a", "b"], [], [{"foo": 1}]],
)
def test_non_mapping_payload_is_not_this_gate_s_business(payload: object) -> None:
    """非对象体回空表 —— **有意的收窄**。

    非对象体也都 400，但消息不同——数组体会出 whitelist 消息
    （`[1,2]` → `property 0 should not exist` / `property 1 should not exist`），
    字符串/数字/布尔/`null` 只出约束消息。本边界把非对象体整块归 `_extract_*`
    那一族形状错误（同为 400，消息体不同）。
    """
    assert unknown_dto_fields(DTO_ROUTE_GROUP, payload) == ()


def test_unknown_route_raises_instead_of_silently_passing() -> None:
    """路由名写错要**当场炸**，不能静默放行。

    Why 单钉一条：静默放行的样子与"检查通过"一模一样——那正是本模块要修的毛病。
    """
    with pytest.raises(ValueError, match="unknown DTO route"):
        unknown_dto_fields("POST api/canvas/gruop", {"nodeIds": ["a", "b"], "foo": 1})


def test_unknown_dto_fields_does_not_mutate_the_payload() -> None:
    """判据不该动入参。

    这道闸只判定、不删键：`unknown_dto_fields` 对入参只读，一个键都不该被删。
    """
    payload = {"nodeIds": ["a", "b"], "foo": 1}
    unknown_dto_fields(DTO_ROUTE_GROUP, payload)
    assert payload == {"nodeIds": ["a", "b"], "foo": 1}


# ── 4. 消息文案 ──────────────────────────────────────────────────────


def test_message_is_verbatim_the_original_template() -> None:
    """消息模板是 `` `property ${property} should not exist` ``。

    返回的那一串：
    `{"message":["property foo should not exist"],"error":"Bad Request","statusCode":400}`。
    """
    assert report_unknown_dto_fields(("foo",)) == WHITELIST_MESSAGE.format(name="foo")
    assert report_unknown_dto_fields(("foo",)) == "property foo should not exist"


def test_message_uses_the_single_message_convention() -> None:
    """多条未知字段时**只发第一条**。

    本边界的 `message` 是单条字符串（`app.py` 的约定），所以取第一条；
    完整消息元组由 `unknown_dto_field_messages` 返回。
    """
    assert report_unknown_dto_fields(("foo", "bar")) == "property foo should not exist"


def test_message_is_not_a_python_repr() -> None:
    """防一次具体的退化：把 tuple 直接塞进模板会写出 `property ('foo',)`。

    这句是给客户端看的文案，不是调试输出。
    """
    message = report_unknown_dto_fields(("foo", "bar"))
    assert "(" not in message
    assert "[" not in message
    assert "'" not in message


def test_message_is_never_empty_for_an_unknown_field() -> None:
    """字段名再怪，消息也必须是一句非空的话。

    模板对任何字符串都成立（它就是字符串插值），没有转义、没有截断
    ——所以这里也不许"清洗"。
    """
    assert report_unknown_dto_fields(("",)) == "property  should not exist"
    assert report_unknown_dto_fields(("a b",)) == "property a b should not exist"
    assert report_unknown_dto_fields(("🙂",)) == "property 🙂 should not exist"


def test_reporting_no_unknown_fields_raises() -> None:
    """空输入没有"第一条"可取，抛出来比回一句空话好。"""
    with pytest.raises(ValueError):
        report_unknown_dto_fields(())


# ── 5. 对调用点的那个唯一入口 ────────────────────────────────────────


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_check_returns_none_for_a_clean_body(route: str) -> None:
    assert check_dto_gate(route, CLEAN_BODIES[route]) is None


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_check_returns_the_message_for_an_unknown_field(route: str) -> None:
    payload = dict(CLEAN_BODIES[route])
    payload["foo"] = 1
    assert check_dto_gate(route, payload) == "property foo should not exist"


def test_check_propagates_the_unknown_route_error() -> None:
    """入口与底层同一条规矩：路由名不认识就抛，不静默放行。"""
    with pytest.raises(ValueError):
        check_dto_gate("POST api/canvas", {"foo": 1})


def test_check_ignores_unknown_fields_when_the_body_is_not_an_object() -> None:
    assert check_dto_gate(DTO_ROUTE_GROUP, "str") is None


# ══════════════════════════════════════════════════════════════════════
# 6. 后补的十条（本包）—— 白名单 / 嵌套 / 输出形状
# ══════════════════════════════════════════════════════════════════════
#
# 每条的顶层白名单在下面 6.1 逐条列出；"在名单里"的判据 = 那个键上挂着
# **至少一个 DTO 校验器 装饰器**（`@IsOptional` 单独一个也算，
# 它会往元数据里登记）。
#
# 行为（十条 × 各类请求体）：
#
# | 请求 | 期望输出 |
# |---|---|
# | 十条 × 干净体（只带必填） | **放行** |
# | 十条 × 全可选字段都带上的体 | **放行** |
# | 十条 × 干净体 + `foo` | `400 ["property foo should not exist"]` |
# | 十条 × 干净体 + `toString` | **放行**（十三个逃逸键在十条上同样逃） |
# | `add-node {assetId, position:{x,y,z}}` | `["position.property z should not exist"]` |
# | `text-node {content, position:{x,y,z}}` | `["position.property z should not exist"]` |
# | `media-node` / `file-node` / `table-node` 同上 | `["position.property z should not exist"]` |
# | `table-node {columns:[{title,z}]}` | `["columns.0.property z should not exist"]` |
# | `table-node {rows:[{cells:[],z}]}` | `["rows.0.property z should not exist"]` |
# | `table-node {filter:{match,conditions,z}}` | `["filter.property z should not exist"]` |
# | `table-node {filter:{…,conditions:[{…,z}]}}` | `["filter.conditions.0.property z should not exist"]` |
# | `apply-edits {…,edits:[{…,z}]}` | `["edits.0.property z should not exist"]` |
# | `revert-edits {…,edits:[{…,z}]}` | `["edits.0.property z should not exist"]` |
#
# ⚠️ 两条"干净体放行"是**最重要**的一列：它同时证明白名单**不长**（多写一个键就会
# 被报出来）也**不短**（少写一个必需键会出约束错、根本走不到放行）。

# 十条的最小合法体（只带必填字段）——期望：**放行**。
TEN_CLEAN_BODIES = {
    DTO_ROUTE_ADD_NODE: {"assetId": "a1"},
    DTO_ROUTE_NODES_DETAIL: {"nodeIds": ["n1"]},
    DTO_ROUTE_NODES_DELETE: {"nodeIds": ["n1"]},
    DTO_ROUTE_FOCUS: {"nodeIds": ["n1"]},
    DTO_ROUTE_TEXT_NODE: {"content": "hi"},
    DTO_ROUTE_TEXT_NODE_APPLY_EDITS: {
        "nodeId": "n1",
        "expectedContentHash": "h",
        "edits": [{"annotationId": "a1", "exact": "e", "replacement": "r"}],
    },
    DTO_ROUTE_TEXT_NODE_REVERT_EDITS: {
        "nodeId": "n1",
        "edits": [{"annotationId": "a1", "exact": "e", "replacement": "r"}],
    },
    DTO_ROUTE_TABLE_NODE: {
        "columns": [{"title": "t"}],
        "rows": [{"cells": []}],
        "filter": {"match": "all", "conditions": [{"columnIndex": 0, "op": "equals"}]},
    },
    DTO_ROUTE_MEDIA_NODE: {"assetPath": "/a/b.png"},
    DTO_ROUTE_FILE_NODE: {"assetPath": "/a/b.png"},
}

# 十条的"全可选字段都带上"体——期望同样**放行**。
# 这条证明白名单**不短**：任何一个字段少登记了，这里就会被报成未知字段。
TEN_FULL_BODIES = {
    DTO_ROUTE_ADD_NODE: {
        "assetId": "a1",
        "position": {"x": 1, "y": 2},
        "sourceNodeId": "s",
        "replaceNodeId": "r",
        "targetNodeId": "t",
    },
    DTO_ROUTE_NODES_DETAIL: {"nodeIds": ["n1"]},
    DTO_ROUTE_NODES_DELETE: {"nodeIds": ["n1"]},
    DTO_ROUTE_FOCUS: {"nodeIds": ["n1"], "padding": 1, "duration": 100},
    DTO_ROUTE_TEXT_NODE: {
        "content": "hi",
        "nodeId": "n1",
        "name": "nm",
        "position": {"x": 1, "y": 2},
        "sourceNodeIds": ["s"],
        "mode": "append",
        "appendSeparator": "none",
        "expectedContentHash": "h",
        "review": "auto",
    },
    DTO_ROUTE_TEXT_NODE_APPLY_EDITS: {
        "requestId": "q",
        "editSessionId": "es",
        "nodeId": "n1",
        "expectedContentHash": "h",
        "edits": [
            {
                "annotationId": "a1",
                "targetIndex": 0,
                "exact": "e",
                "prefix": "p",
                "suffix": "s",
                "occurrence": 1,
                "replacement": "r",
            }
        ],
    },
    DTO_ROUTE_TEXT_NODE_REVERT_EDITS: {
        "nodeId": "n1",
        "edits": [
            {
                "annotationId": "a1",
                "targetIndex": 0,
                "exact": "e",
                "prefix": "p",
                "suffix": "s",
                "occurrence": 1,
                "replacement": "r",
            }
        ],
    },
    DTO_ROUTE_TABLE_NODE: {
        "nodeId": "n1",
        "title": "T",
        "position": {"x": 1, "y": 2},
        "sourceNodeIds": ["s"],
        "columns": [{"title": "t", "type": "text", "visible": True, "width": 100}],
        "rows": [{"cells": []}],
        "filter": {
            "match": "all",
            "conditions": [{"columnIndex": 0, "op": "equals", "value": "v"}],
        },
        "rowHeight": "low",
    },
    DTO_ROUTE_MEDIA_NODE: {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2},
        "sourceNodeIds": ["s"],
        "allowDuplicate": True,
    },
    DTO_ROUTE_FILE_NODE: {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2},
        "sourceNodeIds": ["s"],
        "allowDuplicate": True,
        "viewMode": "card",
        "width": 100,
        "height": 200,
    },
}


@pytest.mark.parametrize("route", ALL_TEN_ROUTES)
def test_ten_clean_bodies_have_no_unknown_field(route: str) -> None:
    """十条 × 干净体 → **放行**。"""
    assert unknown_dto_field_messages(route, TEN_CLEAN_BODIES[route]) == ()
    assert check_dto_gate(route, TEN_CLEAN_BODIES[route]) is None


@pytest.mark.parametrize("route", ALL_TEN_ROUTES)
def test_ten_full_bodies_have_no_unknown_field(route: str) -> None:
    """十条 × 全可选字段都带上 → **放行**。

    ⚠️ 这条才是"白名单逐条核过"的**硬证据**：少登记一个字段，
    那个字段在这里就会被报成未知字段而红。
    """
    assert unknown_dto_field_messages(route, TEN_FULL_BODIES[route]) == ()


@pytest.mark.parametrize("route", ALL_TEN_ROUTES)
def test_ten_single_unknown_field(route: str) -> None:
    """十条 × 干净体 + `foo` → `property foo should not exist`。"""
    payload = dict(TEN_CLEAN_BODIES[route])
    payload["foo"] = 1
    assert unknown_dto_field_messages(route, payload) == (
        "property foo should not exist",
    )


@pytest.mark.parametrize("route", ALL_TEN_ROUTES)
def test_ten_prototype_named_keys_escape(route: str) -> None:
    """十三个逃逸键在**十条上同样**逃——同一份 `PROTOTYPE_BLIND_KEYS`，不分岔。

    `media-node {assetPath, toString}` → 放行；嵌套层 `position.toString`
    也放行（十三个在嵌套层逐个测过，见 6.5）。
    """
    payload = dict(TEN_CLEAN_BODIES[route])
    payload["toString"] = 1
    assert unknown_dto_field_messages(route, payload) == ()


# ── 6.1 顶层白名单：逐条对照 schema ──────────────────────────────────
#
# 每条右边那串键与 `DTO_ALLOWED_FIELDS[route]` 一致，一条不是从邻条推的。

# (路由, DTO 类名, schema 符号, 白名单)
TEN_WHITELISTS = [
    (
        DTO_ROUTE_ADD_NODE,
        "AddCanvasNodeDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_ADD_NODE].allowed",
        {"assetId", "position", "sourceNodeId", "replaceNodeId", "targetNodeId"},
    ),
    (
        DTO_ROUTE_NODES_DETAIL,
        "GetNodeDetailsDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_NODES_DETAIL].allowed",
        {"nodeIds"},
    ),
    (
        DTO_ROUTE_NODES_DELETE,
        "DeleteNodesDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_NODES_DELETE].allowed",
        {"nodeIds"},
    ),
    (
        DTO_ROUTE_FOCUS,
        "FocusNodesDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_FOCUS].allowed",
        {"nodeIds", "padding", "duration"},
    ),
    (
        DTO_ROUTE_TEXT_NODE,
        "WriteTextNodeDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_TEXT_NODE].allowed",
        {
            "content",
            "nodeId",
            "name",
            "position",
            "sourceNodeIds",
            "mode",
            "appendSeparator",
            "expectedContentHash",
            "review",
        },
    ),
    (
        DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
        "ApplyDocumentTextEditsDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_TEXT_NODE_APPLY_EDITS].allowed",
        {"requestId", "editSessionId", "nodeId", "expectedContentHash", "edits"},
    ),
    (
        DTO_ROUTE_TEXT_NODE_REVERT_EDITS,
        "RevertDocumentTextEditsDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_TEXT_NODE_REVERT_EDITS].allowed",
        {"nodeId", "edits"},
    ),
    (
        DTO_ROUTE_TABLE_NODE,
        "WriteTableNodeDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_TABLE_NODE].allowed",
        {
            "nodeId",
            "title",
            "position",
            "sourceNodeIds",
            "columns",
            "rows",
            "filter",
            "rowHeight",
        },
    ),
    (
        DTO_ROUTE_MEDIA_NODE,
        "WriteMediaNodeDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_MEDIA_NODE].allowed",
        {"assetPath", "position", "sourceNodeIds", "allowDuplicate"},
    ),
    (
        DTO_ROUTE_FILE_NODE,
        "WriteFileNodeDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_FILE_NODE].allowed",
        {
            "assetPath",
            "position",
            "sourceNodeIds",
            "allowDuplicate",
            "viewMode",
            "width",
            "height",
        },
    ),
]


@pytest.mark.parametrize(
    ("route", "dto_name", "schema_symbol", "allowed"), TEN_WHITELISTS
)
def test_ten_whitelists_are_read_off_the_named_dto_class(
    route: str, dto_name: str, schema_symbol: str, allowed: set[str]
) -> None:
    """十条的顶层白名单，逐条等于 `DTO_ALLOWED_FIELDS` 里那张表的键。

    `dto_name` 与 `schema_symbol` 进用例是为了**让失败的用例自己说出**
    是哪条路由的哪个类、对应哪个符号——不是装饰。
    """
    assert dto_name and schema_symbol  # 符号参照是证据，不许留空
    assert set(DTO_ALLOWED_FIELDS[route]) == allowed
    # 十条都在孩子表里（各自带嵌套挂点）。
    assert route in WHITELIST_CHILDREN


@pytest.mark.parametrize("route", ALL_SIX_ROUTES)
def test_six_stay_out_of_the_schema_table(route: str) -> None:
    """那六条**不进** `WHITELIST_CHILDREN`——它们没有嵌套，走原来的平铺路径。

    这条把"补十条时顺手把六条改成同一个形状"钉住：改了就说明有人重写了
    已经接好线的那六条。
    """
    assert route not in WHITELIST_CHILDREN


def test_children_table_covers_exactly_the_validate_nested_sites() -> None:
    """孩子表里的条目 = 全部 `@ValidateNested` 挂点，一条不多一条不少。

    十条路由的顶层孩子 10 处，加上 `TableFilterInputDto.conditions` 这处
    子类里的嵌套，共 11 处。
    """
    sites = {
        (DTO_ROUTE_ADD_NODE, "position"),
        (DTO_ROUTE_TEXT_NODE, "position"),
        (DTO_ROUTE_TEXT_NODE_APPLY_EDITS, "edits"),
        (DTO_ROUTE_TEXT_NODE_REVERT_EDITS, "edits"),
        (DTO_ROUTE_TABLE_NODE, "position"),
        (DTO_ROUTE_TABLE_NODE, "columns"),
        (DTO_ROUTE_TABLE_NODE, "rows"),
        (DTO_ROUTE_TABLE_NODE, "filter"),
        (DTO_ROUTE_MEDIA_NODE, "position"),
        (DTO_ROUTE_FILE_NODE, "position"),
    }
    measured = {
        (route, field)
        for route in ALL_TEN_ROUTES
        for field in WHITELIST_CHILDREN[route]
    }
    assert measured == sites
    # 加上 `TableFilterInputDto.conditions` 这一处**子类里的**嵌套，
    # 才是全部 11 处：10 + 1。
    assert set(WHITELIST_CHILDREN["table_filter_input"]) == {"conditions"}
    assert (
        WHITELIST_CHILDREN["table_filter_input"]["conditions"]
        == "table_filter_condition_input"
    )
    assert len(measured) + 1 == 11


# ── 6.2 嵌套：父路径前缀 ─────────────────────────────────────────────
#
# 前缀加在**整句消息**前面（`_nested_whitelist_message` 里 `f"{path}.{base}"`），
# 所以是 `position.property z should not exist`，
# **不是** `property position.z should not exist`。下面把形状钉住。

# (说明, 路由, 请求体, 期望输出)
NESTED_CASES = [
    (
        "add-node position",
        DTO_ROUTE_ADD_NODE,
        {"assetId": "a1", "position": {"x": 1, "y": 2, "z": 3}},
        ["position.property z should not exist"],
    ),
    (
        "text-node position",
        DTO_ROUTE_TEXT_NODE,
        {"content": "hi", "position": {"x": 1, "y": 2, "z": 3}},
        ["position.property z should not exist"],
    ),
    (
        "media-node position",
        DTO_ROUTE_MEDIA_NODE,
        {"assetPath": "/a/b.png", "position": {"x": 1, "y": 2, "z": 3}},
        ["position.property z should not exist"],
    ),
    (
        "file-node position",
        DTO_ROUTE_FILE_NODE,
        {"assetPath": "/a/b.png", "position": {"x": 1, "y": 2, "z": 3}},
        ["position.property z should not exist"],
    ),
    (
        "table-node position",
        DTO_ROUTE_TABLE_NODE,
        {"position": {"x": 1, "y": 2, "z": 3}},
        ["position.property z should not exist"],
    ),
    (
        "table-node columns[]",
        DTO_ROUTE_TABLE_NODE,
        {"columns": [{"title": "t", "z": 3}]},
        ["columns.0.property z should not exist"],
    ),
    (
        "table-node rows[]",
        DTO_ROUTE_TABLE_NODE,
        {"rows": [{"cells": [], "z": 3}]},
        ["rows.0.property z should not exist"],
    ),
    (
        "table-node filter",
        DTO_ROUTE_TABLE_NODE,
        {"filter": {"match": "all", "conditions": [], "z": 3}},
        ["filter.property z should not exist"],
    ),
    (
        "table-node filter.conditions[]（第二层）",
        DTO_ROUTE_TABLE_NODE,
        {
            "filter": {
                "match": "all",
                "conditions": [{"columnIndex": 0, "op": "equals", "z": 3}],
            }
        },
        ["filter.conditions.0.property z should not exist"],
    ),
    (
        "apply-edits edits[]",
        DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
        {
            "nodeId": "n1",
            "expectedContentHash": "h",
            "edits": [{"annotationId": "a", "exact": "e", "replacement": "r", "z": 3}],
        },
        ["edits.0.property z should not exist"],
    ),
    (
        "revert-edits edits[]",
        DTO_ROUTE_TEXT_NODE_REVERT_EDITS,
        {
            "nodeId": "n1",
            "edits": [{"annotationId": "a", "exact": "e", "replacement": "r", "z": 3}],
        },
        ["edits.0.property z should not exist"],
    ),
]


@pytest.mark.parametrize(
    ("label", "route", "payload", "expected"),
    NESTED_CASES,
    ids=[case[0] for case in NESTED_CASES],
)
def test_nested_unknown_field_gets_the_parent_path_prefix(
    label: str, route: str, payload: dict, expected: list[str]
) -> None:
    """嵌套层的未知键 → 带父路径前缀的那一句。与期望输出逐条对照。"""
    assert label  # 用例名自带说明
    assert list(unknown_dto_field_messages(route, payload)) == expected


def test_nested_message_is_not_the_dotted_property_form() -> None:
    """★ 形状易错点：`position.property z …`，**不是** `property position.z …`。

    前缀加的是**整句**（`_nested_whitelist_message` 里 `f"{path}.{base}"`），
    所以点落在 `property` 这个词**前面**。这条把形状钉住。
    """
    payload = {"assetPath": "/a/b.png", "position": {"x": 1, "y": 2, "z": 3}}
    messages = unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload)
    assert messages == ("position.property z should not exist",)
    assert "property position.z should not exist" not in messages


def test_nested_index_key_sorts_before_a_named_key() -> None:
    """嵌套层里 `"0"` 也照样提到 `foo` 前面（`Object.keys` 的两半在每层都成立）。

    键序：`{"…","position":{"x":1,"y":2,"foo":9,"0":8}}`
    → `["position.property 0 should not exist","position.property foo should not exist"]`。
    """
    payload = {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2, "foo": 9, "0": 8},
    }
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload) == (
        "position.property 0 should not exist",
        "position.property foo should not exist",
    )


def test_each_array_element_keeps_its_own_index() -> None:
    """数组元素的**真实下标**进路径，不是"缩到 0"。

    `edits[2]` 带未知键（前两个干净）→ `["edits.2.property z should not exist"]`；
    两个元素各有未知键 → `["edits.0.property foo …","edits.1.property bar …"]`。
    """
    clean = {"annotationId": "a", "exact": "e", "replacement": "r"}
    payload = {
        "nodeId": "n1",
        "expectedContentHash": "h",
        "edits": [dict(clean), dict(clean), {**clean, "z": 1}],
    }
    assert unknown_dto_field_messages(DTO_ROUTE_TEXT_NODE_APPLY_EDITS, payload) == (
        "edits.2.property z should not exist",
    )

    two = {
        "nodeId": "n1",
        "expectedContentHash": "h",
        "edits": [{**clean, "foo": 1}, {**clean, "bar": 2}],
    }
    assert unknown_dto_field_messages(DTO_ROUTE_TEXT_NODE_APPLY_EDITS, two) == (
        "edits.0.property foo should not exist",
        "edits.1.property bar should not exist",
    )


# ── 6.3 次序：顶层永远在前，嵌套按**声明序** ────────────────────────


def test_top_level_unknown_fields_come_before_nested_ones() -> None:
    """顶层未知字段**永远排在嵌套前面**——先本层白名单，再按孩子表递归。

    `{"assetPath":…,"position":{"x":1,"y":2,"z":3},"foo":1}`
    → `["property foo should not exist","position.property z should not exist"]`，
    把 `foo` 写到 `position` **后面**（JSON 文本序）也是这个次序。
    """
    payload = {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2, "z": 3},
        "foo": 1,
    }
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload) == (
        "property foo should not exist",
        "position.property z should not exist",
    )
    # `check_dto_gate` 只发第一条 → 发出去的是**顶层**那句
    assert (
        check_dto_gate(DTO_ROUTE_MEDIA_NODE, payload)
        == "property foo should not exist"
    )


def test_nested_fields_are_ordered_by_decorator_not_by_body() -> None:
    """★ 嵌套那几段的次序 = **schema 孩子表的声明序**，与请求体里的键序无关。

    `WriteTableNodeDto` 的孩子顺序是 position → columns → rows → filter
    （见 `src/server/dto_whitelist.py` 的 `WHITELIST_CHILDREN[DTO_ROUTE_TABLE_NODE]`）。
    传 `{filter{z},columns[z],position{z}}` → 出
    `["position.property z …","columns.0.property z …","filter.property z …"]`
    ——**反着传也是这个次序**。这条钉的就是"别按请求体序、也别按字母序"。
    """
    payload = {
        "filter": {"match": "all", "conditions": [], "z": 3},
        "columns": [{"title": "t", "z": 3}],
        "position": {"x": 1, "y": 2, "z": 3},
    }
    assert unknown_dto_field_messages(DTO_ROUTE_TABLE_NODE, payload) == (
        "position.property z should not exist",
        "columns.0.property z should not exist",
        "filter.property z should not exist",
    )


def test_filter_recurses_into_conditions_after_its_own_keys() -> None:
    """`filter` 这一层同样是"本层在前、孩子在后"。

    `filter {match,conditions:[{z}],z}` →
    `["filter.property z should not exist","filter.conditions.0.property z should not exist"]`。
    """
    payload = {
        "filter": {
            "match": "all",
            "conditions": [{"columnIndex": 0, "op": "equals", "z": 3}],
            "z": 3,
        }
    }
    assert unknown_dto_field_messages(DTO_ROUTE_TABLE_NODE, payload) == (
        "filter.property z should not exist",
        "filter.conditions.0.property z should not exist",
    )


# ── 6.4 数组还是对象：**由值决定**，不由 `each: true` 决定 ──────────
#
# 递归分叉只读 value：`Array.isArray(value)`（含 Set/Map）→ 逐元素、下标进路径；
# 否则 `value instanceof Object` → 就地对这个对象递归。**`each` 从头到尾没被读。**
# 我们的 `_descend_dto_value` 取同一判据：先判 `isinstance(current, list)`。


def test_validate_nested_without_each_still_recurses_into_an_array() -> None:
    """★ `@ValidateNested()`（**没有** `each`）收到数组时，**照样逐元素递归**。

    `media-node.position` 是 `@IsOptional @ValidateNested()`，没有 `each`。
    `position:[{x,y,z}]` → `["position.0.property z should not exist"]`；
    `position:[{x,y},{x,y,z}]` → 只报**第 1 个**元素。
    """
    one = {"assetPath": "/a/b.png", "position": [{"x": 1, "y": 2, "z": 3}]}
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, one) == (
        "position.0.property z should not exist",
    )

    two = {
        "assetPath": "/a/b.png",
        "position": [{"x": 1, "y": 2}, {"x": 1, "y": 2, "z": 3}],
    }
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, two) == (
        "position.1.property z should not exist",
    )


def test_validate_nested_with_each_recurses_into_a_plain_object() -> None:
    """★ 反过来：`@ValidateNested({each:true})` 收到**普通对象**时，就地递归。

    `table-node.columns` / `rows` 与 `apply-edits.edits` 都带 `each:true`。
    `columns:{title,z}` → `["columns.property z should not exist"]`（**没有下标**）；
    `edits:{…,z}` → `["edits.property z should not exist"]`。
    两条合起来就是"`each` 不参与分岔"的**双向**证据。
    """
    assert unknown_dto_field_messages(
        DTO_ROUTE_TABLE_NODE, {"columns": {"title": "t", "z": 3}}
    ) == ("columns.property z should not exist",)

    assert unknown_dto_field_messages(
        DTO_ROUTE_TABLE_NODE, {"rows": {"cells": [], "z": 3}}
    ) == ("rows.property z should not exist",)

    assert unknown_dto_field_messages(
        DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
        {
            "nodeId": "n1",
            "expectedContentHash": "h",
            "edits": {"annotationId": "a", "exact": "e", "replacement": "r", "z": 3},
        },
    ) == ("edits.property z should not exist",)


def test_array_inside_array_keeps_descending_by_index() -> None:
    """★ 数组套数组**接着往下走**，每层加一个下标段。

    数组那一支里逐元素调的仍是**同一批嵌套元数据**，所以它会一层层再进来。

    | 请求体 | 期望输出 |
    |---|---|
    | `position:[[{x,y,z}]]` | `["position.0.0.property z should not exist"]` |
    | `position:[[[{x,y,z}]]]` | `["position.0.0.0.property z should not exist"]` |
    | `position:[[{x,y},{x,y,z}]]` | `["position.0.1.property z should not exist"]` |
    | `columns:[[{title,z}]]` | `["columns.0.0.property z should not exist"]` |
    | `edits:[[{…,z}]]` | `["edits.0.0.property z should not exist"]` |
    | `filter.conditions:[[{…,z}]]` | `["filter.conditions.0.0.property z should not exist"]` |

    "套一层就够"是本包第一版写漏的一格——这条把反例钉住。
    """
    def position(value: object) -> tuple[str, ...]:
        return unknown_dto_field_messages(
            DTO_ROUTE_MEDIA_NODE, {"assetPath": "/a/b.png", "position": value}
        )

    assert position([[{"x": 1, "y": 2, "z": 3}]]) == (
        "position.0.0.property z should not exist",
    )
    assert position([[[{"x": 1, "y": 2, "z": 3}]]]) == (
        "position.0.0.0.property z should not exist",
    )
    assert position([[{"x": 1, "y": 2}, {"x": 1, "y": 2, "z": 3}]]) == (
        "position.0.1.property z should not exist",
    )
    assert unknown_dto_field_messages(
        DTO_ROUTE_TABLE_NODE, {"columns": [[{"title": "t", "z": 3}]]}
    ) == ("columns.0.0.property z should not exist",)
    assert unknown_dto_field_messages(
        DTO_ROUTE_TEXT_NODE_APPLY_EDITS,
        {
            "nodeId": "n1",
            "expectedContentHash": "h",
            "edits": [[{"annotationId": "a", "exact": "e", "replacement": "r", "z": 3}]],
        },
    ) == ("edits.0.0.property z should not exist",)
    assert unknown_dto_field_messages(
        DTO_ROUTE_TABLE_NODE,
        {
            "filter": {
                "match": "all",
                "conditions": [[{"columnIndex": 0, "op": "equals", "z": 3}]],
            }
        },
    ) == ("filter.conditions.0.0.property z should not exist",)


def test_deep_array_descent_does_not_recurse_on_the_python_stack() -> None:
    """★ 数组能套多深是**请求体说了算**的，不能把 400 变成 RecursionError。

    输出形状是每层一个下标；`_descend_dto_value` 走显式栈，不把深度压在
    Python 的调用栈上。这条用一个远超默认递归上限的嵌套深度钉住它，
    并顺带确认路径形状仍然是"每层一个下标"。
    """
    depth = 3000  # 远超默认 recursionlimit（1000）
    payload = {"assetPath": "/a/b.png"}
    node: object = {"x": 1, "y": 2, "z": 3}
    for _ in range(depth):
        node = [node]
    payload["position"] = node

    messages = unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload)
    expected_path = "position." + "0." * depth
    assert messages == (f"{expected_path}property z should not exist",)


def test_empty_array_recurses_into_nothing() -> None:
    """空数组 → 没有孩子可走：`position:[]` → 放行。"""
    assert (
        unknown_dto_field_messages(
            DTO_ROUTE_MEDIA_NODE, {"assetPath": "/a/b.png", "position": []}
        )
        == ()
    )


def test_non_object_nested_value_does_not_recurse() -> None:
    """嵌套值不是对象（字符串/数字/None）→ **不出** whitelist 消息，也不该崩。

    `position:"str"` / `position:5` → 只有
    `nested property position must be either object or array`（一条**约束**消息），
    whitelist 消息**一条都没有**；`position:null` 连约束消息都没有
    （`@IsOptional` 把条件校验整段跳过），**放行**。

    那几条约束消息归 `_extract_*` 那一族，不是本模块的事——本模块对它们回空表，
    与既有"非映射体整块归形状错误"是同一条边界。
    """
    for value in ("str", 5, 5.5, True, None):
        payload = {"assetPath": "/a/b.png", "position": value}
        assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload) == ()
    # `null` 与其余几个行为不同（放行 vs 约束错），但对**本模块**都是空表。
    null_position = {"assetPath": "/a/b.png", "position": None}
    assert check_dto_gate(DTO_ROUTE_MEDIA_NODE, null_position) is None


def test_absent_nested_field_is_not_walked() -> None:
    """嵌套键**不在**体里 → 那一支根本不走：`position` 缺席 → 放行。"""
    without_position = {"assetPath": "/a/b.png"}
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, without_position) == ()


# ── 6.5 十三个逃逸键在**嵌套层**同样逃 ───────────────────────────────
#
# 两条机制在嵌套层一样成立：
#   A. **每一层**的白名单都做同一次查表 → 十二个照样逃；
#   B. `stripProtoKeys` 是**递归**的 → `prototype` 在每一层也被 `delete` 掉。
# 十三条逐个喂进 `position`：十三条**全部**放行；
# `ToString` / `toString ` / `toString2` / `__proto__x` 四个近似写法**照报**。


@pytest.mark.parametrize("key", MEASURED_ESCAPING_KEYS)
def test_prototype_keys_escape_inside_a_nested_object(key: str) -> None:
    """十三条在 `position` 里**都不报**——十三条全放行。"""
    payload = {"assetPath": "/a/b.png", "position": {"x": 1, "y": 2, key: 3}}
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload) == ()


@pytest.mark.parametrize("key", MEASURED_ESCAPING_KEYS)
def test_prototype_keys_escape_inside_an_array_element(key: str) -> None:
    """十三条在**数组元素**里也不报（`edits[0]` 那一层）——机制 B 是递归的。"""
    payload = {
        "nodeId": "n1",
        "expectedContentHash": "h",
        "edits": [{"annotationId": "a", "exact": "e", "replacement": "r", key: 3}],
    }
    assert unknown_dto_field_messages(DTO_ROUTE_TEXT_NODE_APPLY_EDITS, payload) == ()


@pytest.mark.parametrize(
    "key",
    ["ToString", "toString ", "toString2", "__proto__x", "zzz", "Prototype", "prototype2"],
)
def test_nested_near_misses_are_still_flagged(key: str) -> None:
    """嵌套层的近似写法**照报**，且带父路径前缀——豁免是精确匹配，不是前缀/大小写。

    `media-node.position` 逐个单独喂：
    `Prototype` / `prototype2` / `prototype ` / `_prototype` 四条**全部照报**
    （`["position.property <名> should not exist"]`）——即机制 B 在嵌套层
    也是**精确名字**豁免，不是"删掉 prototype 开头的任何东西"。
    """
    payload = {"assetPath": "/a/b.png", "position": {"x": 1, "y": 2, key: 3}}
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload) == (
        f"position.property {key} should not exist",
    )


def test_nested_escape_does_not_swallow_a_real_neighbour() -> None:
    """嵌套层逃掉的是**那一个键**，不是整张表。"""
    payload = {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2, "toString": 3, "baz": 4},
    }
    assert unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload) == (
        "position.property baz should not exist",
    )


# ── 6.6 递归**不动入参**、表外路由仍然抛 ────────────────────────────


def test_nested_walk_does_not_mutate_the_payload() -> None:
    """递归只读不改——`unknown_dto_field_messages` 对入参不做任何删除。"""
    payload = {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2, "z": 3},
        "foo": 1,
    }
    before = {
        "assetPath": "/a/b.png",
        "position": {"x": 1, "y": 2, "z": 3},
        "foo": 1,
    }
    unknown_dto_field_messages(DTO_ROUTE_MEDIA_NODE, payload)
    assert payload == before


@pytest.mark.parametrize(
    "route",
    [
        "POST api/canvas",
        "POST api/canvas/gruop",
        "POST api/canvas/media-nodes",
        "POST api/canvas/add_node",
        "",
    ],
)
def test_unknown_route_raises_through_the_new_entry_point(route: str) -> None:
    """★ 新增的 schema 表**没有**开出"查不到就放行"第二个口子。

    表外路由走平铺那条路 → 由 `unknown_dto_fields` 抛。这条防的正是本模块
    一开始要修的毛病：静默放行看起来和"检查通过"一模一样。
    """
    with pytest.raises(ValueError, match="unknown DTO route"):
        unknown_dto_field_messages(route, {"assetPath": "/a/b.png", "foo": 1})


def test_unknown_route_raises_even_for_a_clean_body() -> None:
    """干净体也抛——不能"体合法就跳过路由检查"。"""
    with pytest.raises(ValueError, match="unknown DTO route"):
        unknown_dto_field_messages("POST api/canvas/media-nodes", {"assetPath": "/a"})


# ══════════════════════════════════════════════════════════════════════
# 7. 小修批收进来的七条 —— 白名单 / 嵌套 / 输出形状
# ══════════════════════════════════════════════════════════════════════
#
# 这七条原先是**各自路由文件里手写的闸**（`routers/nodes_group.py` 一份、
# `routers/small_routes.py` 一份），两处都登记着"这笔账欠着，留给下一波统一收"。
# 本批把它们登记进 `WHITELIST_CHILDREN`，调用点改走 `check_dto_gate`——**白名单只剩一份**。
#
# 每条的顶层键在 7.1 逐条列出，没有一条从邻条推。
#
# | 请求 | 期望输出 |
# |---|---|
# | 七条 × 干净体（只带必填） | **放行** |
# | 七条 × 全可选字段都带上的体 | **放行** |
# | 七条 × 干净体 + `foo` | `400 ["property foo should not exist"]` |
# | 七条 × 干净体 + `toString` / `prototype` | **放行**（13 个逃逸键照逃） |
# | `placeholder-group {sourceNodeId, cells:[{prompt,model,z}]}` | `["cells.0.property z should not exist"]` |
# | 同上，未知键在**第二**格 | `["cells.1.property foo should not exist"]` |
# | 同上，**同时**带顶层 `foo` | `["property foo should not exist","cells.0.property z should not exist"]` |
# | `placeholder-group {…, cells:[{prompt,model,toString}]}` | **放行**（嵌套层也逃） |
# | `nodes-group {sourceNodeId, assetIds:[{z}]}` | **没有 whitelist 消息**（`assetIds` 不是 `@ValidateNested`） |
# | `placeholder-group {…, cells:["p"]}` | **没有 whitelist 消息**（非对象元素不递归） |
#
# ⚠️ 最后两行是**反向**证据：多登记一个孩子，就会把 `assetIds[0]` 里的 `z`
# 报成未知字段（期望不报）。第一条"顶层在前、嵌套在后"证明的是次序契约。
#
# ⚠️ `normalizeGroupLabel` 是 `@Transform` 的目标；class-transformer 的装饰器
# **不往 DTO 校验器 的元数据里登记**（`DTO_ALLOWED_FIELDS` 上面那段写过
# 同一条），所以它不改变白名单结论。

# 七条的最小合法体（只带必填字段）——期望：**放行**。
SEVEN_CLEAN_BODIES = {
    DTO_ROUTE_NODES_GROUP: {"sourceNodeId": "s", "assetIds": ["a1"]},
    DTO_ROUTE_SELECTION: {"nodeIds": []},
    DTO_ROUTE_TEXT_EDIT_STATE: {
        "nodeId": "n1",
        "editSessionId": "es",
        "active": True,
    },
    DTO_ROUTE_PLUGIN_DATA: {"nodeId": "n1", "key": "k"},
    DTO_ROUTE_PLUGIN_DATA_READ: {"nodeId": "n1"},
    DTO_ROUTE_PLACEHOLDER_GROUP: {
        "sourceNodeId": "s",
        "cells": [{"prompt": "p", "model": "m"}],
    },
    DTO_ROUTE_GROUP_RECENT_OUTPUTS: {},
}

# 七条的"全可选字段都带上"体——期望同样**放行**。
# 这条证明白名单**不短**：少登记一个字段，它在这里就会被报成未知字段。
SEVEN_FULL_BODIES = {
    DTO_ROUTE_NODES_GROUP: {
        "sourceNodeId": "s",
        "assetIds": ["a1"],
        "label": "L",
        "layout": "grid",
    },
    DTO_ROUTE_SELECTION: {"nodeIds": ["n1"]},
    DTO_ROUTE_TEXT_EDIT_STATE: {
        "nodeId": "n1",
        "editSessionId": "es",
        "active": True,
    },
    DTO_ROUTE_PLUGIN_DATA: {
        "nodeId": "n1",
        "key": "k",
        "value": {"any": 1},
        "deleteKey": False,
    },
    DTO_ROUTE_PLUGIN_DATA_READ: {"nodeId": "n1", "key": "k"},
    DTO_ROUTE_PLACEHOLDER_GROUP: {
        "sourceNodeId": "s",
        "cells": [
            {
                "prompt": "p",
                "model": "m",
                "mediaType": "image",
                "aspectRatio": "1:1",
            }
        ],
        "label": "L",
        "layout": "vertical",
    },
    DTO_ROUTE_GROUP_RECENT_OUTPUTS: {"label": "L"},
}


@pytest.mark.parametrize("route", ALL_SEVEN_ROUTES)
def test_seven_clean_bodies_have_no_unknown_field(route: str) -> None:
    """七条 × 干净体 → **放行**。"""
    assert unknown_dto_field_messages(route, SEVEN_CLEAN_BODIES[route]) == ()
    assert check_dto_gate(route, SEVEN_CLEAN_BODIES[route]) is None


@pytest.mark.parametrize("route", ALL_SEVEN_ROUTES)
def test_seven_full_bodies_have_no_unknown_field(route: str) -> None:
    """七条 × 全可选字段都带上 → **放行**（白名单不短的硬证据）。"""
    assert unknown_dto_field_messages(route, SEVEN_FULL_BODIES[route]) == ()


@pytest.mark.parametrize("route", ALL_SEVEN_ROUTES)
def test_seven_single_unknown_field(route: str) -> None:
    """七条 × 干净体 + `foo` → `property foo should not exist`。"""
    payload = dict(SEVEN_CLEAN_BODIES[route])
    payload["foo"] = 1
    assert unknown_dto_field_messages(route, payload) == (
        "property foo should not exist",
    )


@pytest.mark.parametrize("route", ALL_SEVEN_ROUTES)
def test_seven_prototype_named_keys_escape(route: str) -> None:
    """13 个逃逸键在**七条上同样**逃——同一份 `PROTOTYPE_BLIND_KEYS`，不分岔。

    七条 × `{…clean, toString}` 与 `{…clean, prototype}` 全部**放行**。
    """
    for name in ("toString", "prototype"):
        payload = dict(SEVEN_CLEAN_BODIES[route])
        payload[name] = 1
        assert unknown_dto_field_messages(route, payload) == (), name


# ── 7.1 顶层白名单：逐条对照 schema ──────────────────────────────────
#
# 每条右边那串键与 `DTO_ALLOWED_FIELDS[route]` 一致。
# `AddNodesGroupDto` 那一格与 `routers/nodes_group.py` 原先手写的那份**相同**
# ——两份独立维护的表撞到同一结论（本批删掉了手写那份）。

# (路由, DTO 类名, schema 符号, 白名单, 平铺背书)
SEVEN_WHITELISTS = [
    (
        DTO_ROUTE_NODES_GROUP,
        "AddNodesGroupDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_NODES_GROUP].allowed",
        {"sourceNodeId", "assetIds", "label", "layout"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_NODES_GROUP]",
    ),
    (
        DTO_ROUTE_SELECTION,
        "PushSelectionDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_SELECTION].allowed",
        {"nodeIds"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_SELECTION]",
    ),
    (
        DTO_ROUTE_TEXT_EDIT_STATE,
        "PushTextEditStateDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_TEXT_EDIT_STATE].allowed",
        {"nodeId", "editSessionId", "active"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_TEXT_EDIT_STATE]",
    ),
    (
        DTO_ROUTE_PLUGIN_DATA,
        "WritePluginDataDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLUGIN_DATA].allowed",
        {"nodeId", "key", "value", "deleteKey"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLUGIN_DATA]",
    ),
    (
        DTO_ROUTE_PLUGIN_DATA_READ,
        "ReadPluginDataDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLUGIN_DATA_READ].allowed",
        {"nodeId", "key"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLUGIN_DATA_READ]",
    ),
    (
        DTO_ROUTE_PLACEHOLDER_GROUP,
        "AddPlaceholderGroupDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER_GROUP].allowed",
        {"sourceNodeId", "cells", "label", "layout"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER_GROUP]",
    ),
    (
        DTO_ROUTE_GROUP_RECENT_OUTPUTS,
        "GroupRecentOutputsDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_GROUP_RECENT_OUTPUTS].allowed",
        {"label"},
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_GROUP_RECENT_OUTPUTS]",
    ),
]


@pytest.mark.parametrize(
    "route,name,schema_symbol,expected,backing_symbol", SEVEN_WHITELISTS
)
def test_seven_whitelist_is_the_sed_dto_class(
    route: str, name: str, schema_symbol: str, expected: set, backing_symbol: str
) -> None:
    """白名单与 `DTO_ALLOWED_FIELDS[route]` 对齐（多一个少一个都红）。"""
    assert DTO_ALLOWED_FIELDS[route] == frozenset(expected), (name, schema_symbol, backing_symbol)


def test_seven_only_placeholder_group_has_a_nested_child() -> None:
    """七个孩子表的**唯一**一条：`AddPlaceholderGroupDto.cells`。

    `assetIds` 是 `@IsString({each:true})`——**不是** `@ValidateNested`，
    所以它不在孩子表里。反面证据：`nodes-group {…, assetIds:[{z:1}]}`
    **没有** whitelist 消息（只有约束消息 `each value in assetIds must be a string`）；
    若把 `assetIds` 登记成孩子，就会多报一句 `assetIds.0.property z …`。
    """
    for route in ALL_SEVEN_ROUTES:
        if route == DTO_ROUTE_PLACEHOLDER_GROUP:
            assert dict(WHITELIST_CHILDREN[route]) == {
                "cells": "placeholder_cell"
            }
        else:
            assert dict(WHITELIST_CHILDREN[route]) == {}, route


def test_nodes_group_asset_ids_does_not_recurse() -> None:
    """`assetIds[0]` 里的未知键**不报**（它没有 `@ValidateNested`）。"""
    payload = {"sourceNodeId": "s", "assetIds": [{"z": 1}]}
    assert unknown_dto_field_messages(DTO_ROUTE_NODES_GROUP, payload) == ()
    assert check_dto_gate(DTO_ROUTE_NODES_GROUP, payload) is None


def test_placeholder_group_cell_unknown_key_carries_parent_path() -> None:
    """★ 嵌套消息带**父路径前缀**（`cells.0.` / `cells.1.`）。

    | 请求 | 期望输出 |
    |---|---|
    | `{sourceNodeId, cells:[{prompt,model,z}]}` | `["cells.0.property z should not exist"]` |
    | `{sourceNodeId, cells:[{…},{prompt,model,foo}]}` | `["cells.1.property foo should not exist"]` |
    | `{sourceNodeId, foo, cells:[{prompt,model,z}]}` | `["property foo should not exist","cells.0.property z should not exist"]` |
    | `{sourceNodeId, cells:[{prompt,model,toString}]}` | **放行** |

    ⚠️ 第三行是**次序**：顶层未知键排在嵌套前面；
    只发第一条，所以发出去的是 `property foo should not exist`。
    """
    cell = {"prompt": "p", "model": "m"}
    assert unknown_dto_field_messages(
        DTO_ROUTE_PLACEHOLDER_GROUP, {"sourceNodeId": "s", "cells": [{**cell, "z": 3}]}
    ) == ("cells.0.property z should not exist",)
    assert unknown_dto_field_messages(
        DTO_ROUTE_PLACEHOLDER_GROUP,
        {"sourceNodeId": "s", "cells": [cell, {**cell, "foo": 1}]},
    ) == ("cells.1.property foo should not exist",)
    assert unknown_dto_field_messages(
        DTO_ROUTE_PLACEHOLDER_GROUP,
        {"sourceNodeId": "s", "foo": 1, "cells": [{**cell, "z": 3}]},
    ) == (
        "property foo should not exist",
        "cells.0.property z should not exist",
    )
    assert check_dto_gate(
        DTO_ROUTE_PLACEHOLDER_GROUP,
        {"sourceNodeId": "s", "foo": 1, "cells": [{**cell, "z": 3}]},
    ) == "property foo should not exist"
    # 嵌套层的 13 个逃逸键同样逃（`cells[0].toString` → 放行）
    assert unknown_dto_field_messages(
        DTO_ROUTE_PLACEHOLDER_GROUP,
        {"sourceNodeId": "s", "cells": [{**cell, "toString": 3}]},
    ) == ()


def test_placeholder_group_non_object_cell_has_no_whitelist_message() -> None:
    """`cells: ["p"]` **没有** whitelist 消息（非对象元素不递归）。

    本模块同样回空表——形状错误（`cells.each value … must be either object or array`）
    由路由那一层的约束闸发，与白名单无关。
    """
    assert unknown_dto_field_messages(
        DTO_ROUTE_PLACEHOLDER_GROUP, {"sourceNodeId": "s", "cells": ["p"]}
    ) == ()


# ── 8. 欠账清理①那四条（`routers/generation.py` 原先手写闸的那一批）─────
#
# 白名单在下面这张表里逐条列出，四条都核过，无遗漏。
#
# ⚠️ 本节的「干净体放行 / 未知键 400」只有**本模块这一侧**的断言；那四条都平铺，
# 与第 6 / 7 节共用同一条 `check_dto_gate` 判据。

# (路由, DTO 类名, schema 符号, 白名单, 平铺背书)
FOUR_WHITELISTS = [
    (
        DTO_ROUTE_PLACEHOLDER,
        "AddPlaceholderDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER]",
        {"sourceNodeId", "prompt", "model", "mediaType", "aspectRatio"},
        "WHITELIST_CHILDREN 中无条目（平铺）",
    ),
    (
        DTO_ROUTE_PLACEHOLDER_FAIL,
        "FailPlaceholderDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER_FAIL]",
        {"placeholderId", "errorMessage", "errorReason", "retryPayload"},
        "WHITELIST_CHILDREN 中无条目（平铺）",
    ),
    (
        DTO_ROUTE_PLACEHOLDER_CLEANUP,
        "CleanupPlaceholderDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER_CLEANUP]",
        {"placeholderId"},
        "WHITELIST_CHILDREN 中无条目（平铺）",
    ),
    (
        DTO_ROUTE_EXECUTE_GROUP,
        "ExecuteGroupDto",
        "DTO_ALLOWED_FIELDS[DTO_ROUTE_EXECUTE_GROUP]",
        {"groupId"},
        "WHITELIST_CHILDREN 中无条目（平铺）",
    ),
]


@pytest.mark.parametrize(
    "route,name,schema_symbol,expected,backing_symbol", FOUR_WHITELISTS
)
def test_four_whitelist_is_the_sed_dto_class(
    route: str, name: str, schema_symbol: str, expected: set, backing_symbol: str
) -> None:
    """白名单与 `DTO_ALLOWED_FIELDS[route]` 对齐（多一个少一个都红）。"""
    assert DTO_ALLOWED_FIELDS[route] == frozenset(expected), (name, schema_symbol, backing_symbol)
    # 四条都平铺：没有嵌套孩子，所以**不许**进 `WHITELIST_CHILDREN`
    # （进了就走递归那条路，而递归那条路的次序与平铺那条不同）。
    assert route not in WHITELIST_CHILDREN


def test_four_routes_are_the_only_new_flat_ones() -> None:
    """这四条是这一批**唯一**新增的登记（防"顺手多登记一条"）。

    ⚠️ 这条钉的是**清单**，不是"像不像"：`generation/reconcile` 那条**不登记**
    ——它不声明任何 `@Body()` 参数，本闸在它上面从来没有跑过。
    `{"foo":1,"bar":2}` → **201**（放行）。
    """
    assert DTO_ROUTE_PLACEHOLDER not in WHITELIST_CHILDREN
    assert "POST api/canvas/generation/reconcile" not in DTO_ALLOWED_FIELDS


# 四条的最小合法体（只带必填字段）。
FOUR_CLEAN_BODIES = {
    DTO_ROUTE_PLACEHOLDER: {"sourceNodeId": "s", "prompt": "p", "model": "m"},
    DTO_ROUTE_PLACEHOLDER_FAIL: {"placeholderId": "p", "errorMessage": "e"},
    DTO_ROUTE_PLACEHOLDER_CLEANUP: {"placeholderId": "p"},
    DTO_ROUTE_EXECUTE_GROUP: {"groupId": "g"},
}

# 四条把**所有**可选字段也带上的体。这条证明白名单**不短**：少登记一个字段，
# 它在这里就会被报成未知字段（`mediaType` / `aspectRatio` / `errorReason` /
# `retryPayload` 四个可选键各自钉住了自己那一格）。
FOUR_FULL_BODIES = {
    DTO_ROUTE_PLACEHOLDER: {
        "sourceNodeId": "s",
        "prompt": "p",
        "model": "m",
        "mediaType": "image",
        "aspectRatio": "1:1",
    },
    DTO_ROUTE_PLACEHOLDER_FAIL: {
        "placeholderId": "p",
        "errorMessage": "e",
        "errorReason": "r",
        "retryPayload": {"any": 1},
    },
    DTO_ROUTE_PLACEHOLDER_CLEANUP: {"placeholderId": "p"},
    DTO_ROUTE_EXECUTE_GROUP: {"groupId": "g"},
}


@pytest.mark.parametrize("route", ALL_FOUR_ROUTES)
def test_four_clean_bodies_have_no_unknown_field(route: str) -> None:
    """四条 × 干净体 → 放行（闸不许误伤）。"""
    assert unknown_dto_field_messages(route, FOUR_CLEAN_BODIES[route]) == ()
    assert check_dto_gate(route, FOUR_CLEAN_BODIES[route]) is None


@pytest.mark.parametrize("route", ALL_FOUR_ROUTES)
def test_four_full_bodies_have_no_unknown_field(route: str) -> None:
    """四条 × 所有可选字段都带上 → 放行（白名单不短的硬证据）。"""
    assert unknown_dto_field_messages(route, FOUR_FULL_BODIES[route]) == ()
    assert check_dto_gate(route, FOUR_FULL_BODIES[route]) is None


@pytest.mark.parametrize("route", ALL_FOUR_ROUTES)
def test_four_single_unknown_field(route: str) -> None:
    """四条 × 干净体 + `foo` → `property foo should not exist`（与前面各节同一条模板）。"""
    payload = dict(FOUR_CLEAN_BODIES[route])
    payload["foo"] = 1
    assert unknown_dto_field_messages(route, payload) == (
        "property foo should not exist",
    )
    assert check_dto_gate(route, payload) == "property foo should not exist"


@pytest.mark.parametrize("route", ALL_FOUR_ROUTES)
def test_four_unknown_field_comes_before_the_shape_error(route: str) -> None:
    """未知字段 + 缺必填字段同时存在 → 发**未知字段**那一句。

    这一条钉的是调用点的**次序**（`check_dto_gate` 必须排在 `_extract_*` 之前）：
    反过来写，发出去的会是形状错误那一句。
    """
    assert check_dto_gate(route, {"foo": 1}) == "property foo should not exist"


@pytest.mark.parametrize("route", ALL_FOUR_ROUTES)
def test_four_prototype_named_keys_escape(route: str) -> None:
    """13 个逃逸键在**这四条上同样**逃——同一份 `PROTOTYPE_BLIND_KEYS`，不分岔。"""
    for name in ("toString", "prototype"):
        payload = dict(FOUR_CLEAN_BODIES[route])
        payload[name] = 1
        assert unknown_dto_field_messages(route, payload) == (), name


def test_fail_retry_payload_key_is_whitelisted_but_unconstrained() -> None:
    """`retryPayload` 在**白名单内**，但没有任何类型约束。

    两半都要：键不在白名单 → 一个正常请求会被误报 400；键在但**约束**被"顺手"补上
    → `{"retryPayload": 5}` 会被误挡。而本闸只判键、不判值，它**收任何值**。
    """
    assert "retryPayload" in DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER_FAIL]
    for value in (5, "x", [], {"a": 1}, None):
        payload = {**FOUR_CLEAN_BODIES[DTO_ROUTE_PLACEHOLDER_FAIL], "retryPayload": value}
        assert check_dto_gate(DTO_ROUTE_PLACEHOLDER_FAIL, payload) is None, value


def test_execute_group_and_cleanup_share_a_key_name_but_not_a_route() -> None:
    """两条都只有 `groupId` / `placeholderId` 这一类单键——**不许互相顶替**。

    反证：拿 `execute-group` 的体去问
    `placeholder/cleanup` 的路由键，`groupId` 就成了未知字段。
    """
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_EXECUTE_GROUP] == frozenset({"groupId"})
    assert DTO_ALLOWED_FIELDS[DTO_ROUTE_PLACEHOLDER_CLEANUP] == frozenset(
        {"placeholderId"}
    )
    assert unknown_dto_field_messages(
        DTO_ROUTE_PLACEHOLDER_CLEANUP, {"groupId": "g"}
    ) == ("property groupId should not exist",)

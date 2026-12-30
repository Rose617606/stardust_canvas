"""底座的两件：**入参校验**（`validation.py`）与**注册表 + 出网形状**（`registry.py`）。

这两件是每一批工具都要踩的地板，所以它们的判据比单个工具更严：
一处不对，整张工具表会以同一种方式不对。
"""

from __future__ import annotations

from typing import Any

import pytest

from mcp import types

from mcp_server.errors import CanvasRouteError, CanvasServerUnreachableError
from mcp_server.registry import (
    SERVER_NAME,
    ToolRegistry,
    ToolSpec,
    compact_json,
    error_result,
    structured_result,
)
from mcp_server.schemas import INPUT_SCHEMAS, described_strings, top_level_params
from mcp_server.validation import SUPPORTED_KEYWORDS, validate_arguments

# 36 个工具名（次序 = 注册次序）。**写死字面量**：这是工具清单方法的对外契约，
# 任何增删改序都必须在表里显式发生。
TOOL_NAMES: tuple[str, ...] = (
    # 类 4 · 生成与能力发现（6）
    "get_model_concurrency",
    "generate_image",
    "generate_video",
    "generate_audio_speech",
    "list_capabilities",
    # 类 5 · `select_image_recipe`（排在上一条 `list_capabilities` 与 `audio_meta` 之间）
    "select_image_recipe",
    "audio_meta",
    # 类 5 · 媒体与语音编辑（其余 6）
    "media_transcribe",
    "voice_prepare",
    "subtitle_format",
    "ffmpeg",
    "merge_videos",
    "image_remove_background",
    # 类 1 · 画布读写（9）
    "canvas_list_nodes",
    "canvas_get_node",
    "canvas_grep_text",
    "canvas_read_text",
    "canvas_apply_text_edits",
    "canvas_group_nodes",
    "canvas_group_recent_outputs",
    "canvas_write_node",
    "canvas_ungroup_node",
    # 类 8 · 记忆（1）
    "memory",
    # 类 6 · ComfyUI（10）
    "list_comfyui_template",
    "list_comfyui_workflow",
    "get_comfyui_workflow",
    "run_comfyui_workflow",
    "edit_comfyui_workflow",
    "save_comfyui_workflow",
    "save_comfyui_run_as_workflow",
    "get_comfyui_run_status",
    "add_comfyui_workflow",
    "open_comfyui",
    # 类 2 · 资产中心（2）＋ 类 3 · 工具与文档（1）
    "asset_center_search",
    "asset_center_use_entity",
    "web_media",
)


# ── schema 面 ────────────────────────────────────────────────────


#: **合法地为空**的那一件：`list_comfyui_workflow` 的 `inputSchema` 就是 `{}`
#: ——它没有任何入参，也没有任何描述。除它之外每件都必须有属性
#: （否则就是"某件漏了 schema"，而那正是这条用例要抓的）。
EMPTY_SCHEMA_TOOLS: tuple[str, ...] = ("list_comfyui_workflow",)

#: **schema 里一条 `description` 都没有**的那几件：
#: `list_comfyui_template`（`locale` 无描述）、
#: `get_comfyui_workflow`、
#: `get_comfyui_run_status`、`list_comfyui_workflow`。
#: 这几件的描述面**就是空的**——"每件都要有描述"那份断言对它们不成立，
#: 对其余各件仍成立（那一份是"某条描述漏了"的哨兵）。
DESCRIPTION_FREE_TOOLS: tuple[str, ...] = (
    "list_comfyui_template",
    "list_comfyui_workflow",
    "get_comfyui_workflow",
    "get_comfyui_run_status",
)


def test_36个工具的schema齐备且非空() -> None:
    """改坏它：某件漏掉 —— 客户端在工具清单里看不到它。"""
    assert tuple(INPUT_SCHEMAS) == TOOL_NAMES
    for name, schema in INPUT_SCHEMAS.items():
        assert schema.get("type") == "object", name
        properties = schema.get("properties")
        assert isinstance(properties, dict), name
        if name in EMPTY_SCHEMA_TOOLS:
            assert properties == {}, f"{name} 的空 schema 不该长出属性"
            continue
        assert properties, name
        if name in DESCRIPTION_FREE_TOOLS:
            continue
        assert described_strings(schema), f"{name} 一条描述都没有"


def test_schema只用得到校验器认的关键字() -> None:
    """改坏它：schema 里冒出 `pattern` / `oneOf` 这类没实现的关键字 —— 校验会**静默放过**它。

    这是本包最容易漂的一处：schema 与校验器是两份东西，加了 schema 忘了校验器，
    规则就只写在说明书上、服务端不执行。
    """
    seen: set[str] = set()

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            # ⚠️ `properties` 里的**键是属性名不是关键字**——不排掉的话，
            # 每个入参名都会被当成"未支持的关键字"报出来（第一版就是这么红的）。
            seen.update(key for key in node if key != "properties")
            properties = node.get("properties")
            if isinstance(properties, dict):
                for value in properties.values():
                    _walk(value)
            items = node.get("items")
            if isinstance(items, dict):
                _walk(items)
            for branch in node.get("anyOf") or ():
                _walk(branch)
        elif isinstance(node, list):
            for entry in node:
                _walk(entry)

    for schema in INPUT_SCHEMAS.values():
        _walk(schema)
    unsupported = seen - SUPPORTED_KEYWORDS
    assert unsupported == set(), f"schema 用了校验器不认的关键字：{sorted(unsupported)}"


def test_必填与可选在schema里自洽() -> None:
    """改坏它：`required` 里写了一个 `properties` 里不存在的名字 —— 校验器会永远判它缺。"""
    for name, schema in INPUT_SCHEMAS.items():
        properties = set(schema["properties"])
        required = set(schema.get("required") or [])
        assert required <= properties, f"{name}: required 里有不存在的属性 {required - properties}"
        assert all(
            isinstance(optional, bool) for _, optional in top_level_params(schema)
        ), name


# ── 校验器 ───────────────────────────────────────────────────────


def test_必填缺失被点名() -> None:
    """改坏它：缺必填不报 —— 处理函数会拿到 `None` 再炸在别处，错误消息离真因很远。"""
    problems = validate_arguments(INPUT_SCHEMAS["canvas_ungroup_node"], {})
    assert problems == ["missing required property `groupId`"]


def test_类型不对当场报而不是硬转() -> None:
    """改坏它：宽松放行 —— 路由会收到 `{"nodeId": 5}` 并回 400，错误指向错的地方。"""
    problems = validate_arguments(INPUT_SCHEMAS["canvas_ungroup_node"], {"groupId": 5})
    assert problems == ["`groupId` must be a string, got a number"]


def test_布尔不算整数() -> None:
    """改坏它：`isinstance(True, int)` 放行 —— `{"limit": true}` 会被当成 1 发出去。"""
    problems = validate_arguments(INPUT_SCHEMAS["canvas_list_nodes"], {"limit": True})
    assert problems == ["`limit` must be an integer, got a boolean"]


def test_显式null与没给是两种输入() -> None:
    """改坏它：`None` 当"没给"放行 —— zod 的 `.optional()` 不接受 `null`，两边语义分叉。

    客户端发 `{"nodeId": null}` 是它自己的 bug，得当场告诉它，而不是替它抹平。
    """
    problems = validate_arguments(INPUT_SCHEMAS["canvas_ungroup_node"], {"groupId": None})
    assert problems == ["`groupId` must be a string, got null"]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"type": "nope"}, ["`type` must be one of image, video, audio, text, file, placeholder, table, group, sticker; got 'nope'"]),
        ({"limit": 0}, ["`limit` must be >= 1"]),
        ({"limit": 501}, ["`limit` must be <= 500"]),
        ({"offset": -1}, ["`offset` must be >= 0"]),
    ],
)
def test_枚举与边界逐条报(arguments: dict[str, Any], expected: list[str]) -> None:
    """改坏它：`minimum`/`maximum`/`enum` 任一条不判 —— schema 上写着 1..500 而服务端不看。"""
    assert validate_arguments(INPUT_SCHEMAS["canvas_list_nodes"], arguments) == expected


def test_数组的条数上限与元素类型都判() -> None:
    """改坏它：只判外层是数组 —— `nodeIds: [1]` 会带着一个非字符串元素发到路由。"""
    problems = validate_arguments(INPUT_SCHEMAS["canvas_group_nodes"], {"nodeIds": ["a"]})
    assert problems == ["`nodeIds` must have at least 2 item(s)"]

    problems = validate_arguments(INPUT_SCHEMAS["canvas_group_nodes"], {"nodeIds": ["a", 2]})
    assert problems == ["`nodeIds[1]` must be a string, got a number"]


def test_嵌套对象的必填与类型都判() -> None:
    """改坏它：不递归 —— `edits: [{}]` 会带着一条没有 `exact` 的编辑发出去。"""
    problems = validate_arguments(
        INPUT_SCHEMAS["canvas_apply_text_edits"],
        {
            "nodeId": "n1",
            "expectedContentHash": "h",
            "edits": [{"replacement": "x"}],
        },
    )
    assert problems == ["missing required property `edits[0].exact`"]


def _write_node_problems(cells: list[Any]) -> list[str]:
    """走**真路**校验一列单元格（`canvas_write_node` → rows[] → cells[]）。

    Why 不直接拿那张 union schema 调 `validate_arguments`：那个入口的契约是
    "整个 arguments 对象"，拿一个裸 `anyOf` 去调会在第一层就报
    "arguments must be an object"（第一版就是这么红的）。
    """
    return validate_arguments(
        INPUT_SCHEMAS["canvas_write_node"],
        {"kind": "table", "rows": [{"cells": cells}]},
    )


def test_联合类型至少一支通过() -> None:
    """改坏它：`anyOf` 只要有一支存在就放行 —— 表格单元格可以塞任意东西。"""
    assert _write_node_problems(["文字", 3, None]) == []
    assert _write_node_problems([[], [{"assetId": "a", "name": "n", "kind": "image"}]]) == []
    # 附件缺 `kind` → 四支都不匹配（字符串/数字/数组/null 都不成立）。
    assert _write_node_problems([[{"assetId": "a", "name": "n"}]]) == [
        "`rows[0].cells[0]` did not match any allowed shape"
    ]


def test_多余的键被丢掉不报错() -> None:
    """改坏它：多一个键就拒 —— 多余键会被丢弃且不报错，即 `unknownKeys: "strip"` 语义。"""
    problems = validate_arguments(
        INPUT_SCHEMAS["canvas_ungroup_node"], {"groupId": "g", "extra": 1}
    )
    assert problems == []


def test_顶层不是对象时报一句人话() -> None:
    """改坏它：直接 `.get` —— 会炸成 AttributeError（一条没有上下文的崩溃）。"""
    assert validate_arguments(
        INPUT_SCHEMAS["canvas_ungroup_node"], ["g1"]
    ) == ["arguments must be an object, got an array"]


# ── 出网形状 ────────────────────────────────────────────────────


def test_成功结果同时带结构化内容与同一份JSON文本() -> None:
    """改坏它：只给 structuredContent —— 只看文本的老客户端会拿到空；两份不一致更糟。"""
    result = structured_result({"count": 1, "nodes": []})
    assert result.structured_content == {"count": 1, "nodes": []}
    assert result.content == [types.TextContent(type="text", text='{"count":1,"nodes":[]}')]
    assert result.is_error is False


def test_紧凑JSON不转义非ASCII也不加空格() -> None:
    """改坏它：用 `json.dumps` 的默认参数 —— 中文变 `\\uXXXX`、分隔符后带空格。"""
    assert compact_json({"a": "中文", "b": [1, 2]}) == '{"a":"中文","b":[1,2]}'


def test_失败结果的文案带Error前缀且isError为真() -> None:
    """改坏它：不设 `isError` —— 客户端会把失败当成功读。"""
    result = error_result("boom (code: X, status: 400)")
    assert result.is_error is True
    assert result.content == [
        types.TextContent(type="text", text="Error: boom (code: X, status: 400)")
    ]
    assert result.structured_content is None


# ── 注册表 ───────────────────────────────────────────────────────


def _spec(name: str = "demo_tool") -> ToolSpec:
    return ToolSpec(
        name=name,
        description="demo",
        input_schema={"type": "object", "properties": {"value": {"type": "string"}}},
    )


def test_重名注册当场报错() -> None:
    """改坏它：静默覆盖 —— 少一个工具而没有任何人知道。"""
    registry = ToolRegistry()
    registry.register(_spec(), _handler_returning({}))
    with pytest.raises(ValueError):
        registry.register(_spec(), _handler_returning({}))


def test_注册次序就是列表次序() -> None:
    """改坏它：用 dict 排序 —— 工具清单的次序会变，客户端看到的工具表每次不同。"""
    registry = ToolRegistry()
    registry.register(_spec("b"), _handler_returning({}))
    registry.register(_spec("a"), _handler_returning({}))
    assert registry.names() == ["b", "a"]


async def test_未知工具名抛出去由协议层翻() -> None:
    """改坏它：未知工具也回 `isError` —— 那是协议级错误（客户端问了不存在的东西），会被读成"工具跑失败"。"""
    registry = ToolRegistry()
    with pytest.raises(KeyError):
        await registry.call("nope", {})


async def test_入参不合法回可读文本而不是抛() -> None:
    """改坏它：校验失败就抛 —— 会话断掉，agent 读不到"该怎么改"。"""
    registry = ToolRegistry()
    registry.register(_spec(), _handler_returning({}))
    result = await registry.call("demo_tool", {"value": 1})
    assert result.is_error is True
    assert result.content[0].text.startswith("Error: invalid arguments for demo_tool:")


async def test_路由错误被翻成带码的文本() -> None:
    """改坏它：不捕 `CanvasRouteError` —— 决策 7 要的"可读错误文本（带 code）"就没了。"""

    async def _boom(arguments: Any) -> types.CallToolResult:
        raise CanvasRouteError(status_code=404, code="NOT_FOUND", message="missing")

    registry = ToolRegistry()
    registry.register(_spec(), _boom)
    result = await registry.call("demo_tool", {})
    assert result.is_error is True
    assert result.content[0].text == "Error: missing (code: NOT_FOUND, status: 404)"


async def test_不可达被翻成点名基址的文本() -> None:
    """改坏它：与"路由拒绝"混成一句 —— agent 不知道该改参数还是去看服务器。"""

    async def _boom(arguments: Any) -> types.CallToolResult:
        raise CanvasServerUnreachableError(base_url="http://127.0.0.1:8001", detail="refused")

    registry = ToolRegistry()
    registry.register(_spec(), _boom)
    result = await registry.call("demo_tool", {})
    assert result.is_error is True
    assert "http://127.0.0.1:8001" in result.content[0].text


async def test_未预期异常也回文本但记日志(caplog: Any) -> None:
    """改坏它：`except Exception: pass` —— 本包自己的 bug 被吞掉，**永远看不见**。"""

    async def _boom(arguments: Any) -> types.CallToolResult:
        raise ZeroDivisionError("division by zero")

    registry = ToolRegistry()
    registry.register(_spec(), _boom)
    with caplog.at_level("ERROR", logger="mcp_server.registry"):
        result = await registry.call("demo_tool", {})
    assert result.is_error is True
    assert "ZeroDivisionError" in result.content[0].text
    assert any(record.exc_info for record in caplog.records), "崩溃必须落 traceback"


async def test_多余参数记warning但仍执行(caplog: Any) -> None:
    """改坏它：静默 strip —— 客户端把参数名写错（`nodeid`）时没有任何提示。"""
    seen: dict[str, Any] = {}

    async def _record(arguments: Any) -> types.CallToolResult:
        seen.update(arguments)
        return structured_result({})

    registry = ToolRegistry()
    registry.register(_spec(), _record)
    with caplog.at_level("WARNING", logger="mcp_server.registry"):
        await registry.call("demo_tool", {"value": "ok", "nodeid": "n1"})
    assert seen == {"value": "ok", "nodeid": "n1"}
    assert any("nodeid" in record.getMessage() for record in caplog.records)


def test_服务器名的字面量() -> None:
    """改坏它：改名字 —— 客户端 `initialize` 里认的那一栏变了（有意的改动请连用例一起改）。"""
    assert SERVER_NAME == "stardust-canvas"


def _handler_returning(payload: dict[str, Any]) -> Any:
    async def _handler(arguments: Any) -> types.CallToolResult:
        return structured_result(payload)

    return _handler

"""节点视图：摘要与详情（读面的输出形状）。

覆盖 `build_node_summary` 与它依赖的两件小事：`snippet` 的截断、
`resolve_file_node_data_identity` 的身份字段解析。

摘要的条件字段在缺席时表现为「键不出现」，而不是值为 null。
"""

from canvas.constants import PROMPT_SNIPPET_LIMIT
from canvas.node_views import build_node_summary
from canvas.protocol import resolve_file_node_data_identity, snippet


def _node(node_id: str, **extra: object) -> dict:
    return {"id": node_id, "type": "image", "positions": {}, **extra}


# ── snippet：假值、空白与 UTF-16 码元截断 ─────────────────────────


def test_snippet_空值一律不出现():
    # 假值判据 `if (!text) return void 0`：null / undefined / 空串都算「没有」，返回 None。
    assert snippet(None) is None
    assert snippet("") is None
    assert snippet("   ") is None


def test_snippet_去掉首尾空白():
    assert snippet("  一只猫  ") == "一只猫"


def test_snippet_正好到上限时不截断():
    text = "猫" * PROMPT_SNIPPET_LIMIT
    assert snippet(text) == text


def test_snippet_超一位就截断并加省略号():
    # Why 边界要钉死：判据是 `trimmed.length > LIMIT`——**大于**，不是大于等于。
    # 截断后加的是 U+2026（…），不是三个点。
    text = "猫" * (PROMPT_SNIPPET_LIMIT + 1)
    result = snippet(text)
    assert result == "猫" * PROMPT_SNIPPET_LIMIT + "…"
    assert len(result) == PROMPT_SNIPPET_LIMIT + 1


# ── 长度与切片按 **UTF-16 码元**计，不是码点 ─────────────────────
#
# 上限比较 `len > PROMPT_SNIPPET_LIMIT` 与截断都按码元计；`.length` 与 `.slice()` 的语义相同。
# 基本平面（中文、拉丁）码元与码点相同，星平面字符（emoji）才分岔：
# `"😀"` 一个字符占 2 个码元、1 个码点（`len("😀") == 1`）。
#
# 以 `"😀" × 60` 为例：码点 60 不超上限，码元 120 超上限——
# 截到前 100 个码元得 50 个 emoji，再加省略号，共 101 个码元；按码点数就会判成不截。


def test_snippet_上限数的是码元不是码点():
    """★ `"😀"×60`：码点 60（不超）、**码元 120**（超）。

    JS 截到前 100 个码元 = 50 个 emoji，再加省略号。
    """
    result = snippet("😀" * 60)

    assert result == "😀" * 50 + "…"
    assert len(result.encode("utf-16-le")) // 2 == 101


def test_snippet_正好到码元上限时不截断():
    """50 个 emoji = 100 个码元，**正好**到上限 → 判据是 `>`，不截。"""
    text = "😀" * 50
    assert snippet(text) == text


def test_snippet_码元超一位就截在代理对边界上():
    """50 个 emoji + `a` = 101 个码元 → 截前 100 个码元（正好 50 个 emoji）。"""
    assert snippet("😀" * 50 + "a") == "😀" * 50 + "…"


# ── resolve_file_node_data_identity：文件节点的身份字段 ─────────────


def test_身份字段只对_file_类型节点有():
    # 第一句判据是 `if (node.type !== "file") return {}`——别的类型一律空。
    assert resolve_file_node_data_identity(_node("n1", data={"name": "x"})) == {}


def test_文件节点的_name_要非空白():
    assert resolve_file_node_data_identity(_node("n1", type="file", data={"name": "说明书.pdf"})) == {
        "name": "说明书.pdf"
    }
    assert resolve_file_node_data_identity(_node("n1", type="file", data={"name": "   "})) == {}


def test_插件字段全部挂在_pluginId_上():
    # 除了 name，其余六个都以 `pluginId &&` 起头——没有 pluginId 就一个都不出现。
    node = _node("n1", type="file", data={
        "name": "x",
        "currentWorkflowId": "w1",
        "sourceTemplateId": "t1",
        "hasWorkflowContent": True,
    })
    assert resolve_file_node_data_identity(node) == {"name": "x"}


def test_comfyui_模板序号只认_comfyui_插件且必须正整数():
    base = {"name": "x", "sourceTemplateId": "t1"}
    comfy = {**base, "comfyuiTemplateCopyOrdinal": 2}
    assert resolve_file_node_data_identity(
        _node("n1", type="file", data={**comfy, "pluginId": "comfyui"})
    )["comfyuiTemplateCopyOrdinal"] == 2
    # 换一个插件 → 序号不出现（`pluginId === "comfyui"` 是前置条件）。
    assert "comfyuiTemplateCopyOrdinal" not in resolve_file_node_data_identity(
        _node("n1", type="file", data={**comfy, "pluginId": "other"})
    )
    for bad in (0, -1, 1.5, True):
        assert "comfyuiTemplateCopyOrdinal" not in resolve_file_node_data_identity(
            _node("n1", type="file", data={**base, "pluginId": "comfyui", "comfyuiTemplateCopyOrdinal": bad})
        ), bad


def test_hasWorkflowContent_必须是布尔_true():
    node = _node("n1", type="file", data={"pluginId": "p", "hasWorkflowContent": 1})
    assert resolve_file_node_data_identity(node) == {"pluginId": "p"}


# ── build_node_summary：名称优先、分组标签与条件字段 ───────────────


def test_摘要_名称只有两级_资产优先():
    node = _node("n1", type="file", assetId="a1", data={"name": "节点上的名字"})
    out = build_node_summary(node, {"a1": {"name": "资产上的名字"}})
    assert out["name"] == "资产上的名字"
    # 资产缺席时退回 dataIdentity.name
    assert build_node_summary(node, {})["name"] == "节点上的名字"


def test_摘要_id_与_type_原样带过():
    out = build_node_summary(_node("n1", type="video"), {})
    assert (out["id"], out["type"]) == ("n1", "video")


def test_摘要_分组的_label_存的是原始值不是去空白后的():
    # 判据 `if (typeof raw === "string" && raw.trim().length > 0) label = raw;`
    # ——判空用 trim，**赋值保留未去空白的值**。两者混成一个就会悄悄改掉用户写的标题。
    node = _node("g1", type="group", data={"label": "  第一章  "})
    assert build_node_summary(node, {})["label"] == "  第一章  "
    assert "label" not in build_node_summary(_node("g1", type="group", data={"label": "   "}), {})
    assert "label" not in build_node_summary(_node("g1", type="group", data={}), {})


def test_摘要_promptSnippet_先取_prompt_再取_description():
    # Why 节点必须带 assetId：不带的话三级兜底会拿**节点 id 本身**当 assetId 去查
    # （`resolve_asset_id_from_node` 的最后一级），查不到资产，摘要里就没有这两样。
    # 这不是缺陷，是那条兜底在生效。
    node = _node("n1", assetId="a1")
    assert build_node_summary(node, {"a1": {"metadata": {"prompt": "画只猫"}}})[
        "promptSnippet"
    ] == "画只猫"
    assert build_node_summary(
        node, {"a1": {"metadata": {"description": "一段描述"}}}
    )["promptSnippet"] == "一段描述"
    # 两者都空 → 字段不出现（值为 undefined，JS 序列化会丢掉这个键）
    assert "promptSnippet" not in build_node_summary(node, {"a1": {"metadata": {}}})


def test_摘要_不带_assetId_时按节点_id_反解去查():
    # 上一条的反面：节点 id 与资产 id 同名时（`id === assetId`），不带顶层 assetId 也能查到。
    out = build_node_summary(_node("a1"), {"a1": {"name": "反解到的资产"}})
    assert out["name"] == "反解到的资产"


def test_摘要_没有资产时_name_与_promptSnippet_都不出现():
    out = build_node_summary(_node("n1"), {})
    assert "name" not in out or out["name"] is None
    assert "promptSnippet" not in out or out["promptSnippet"] is None


def test_摘要_条件字段缺席时键不存在():
    # 条件字段用 `...cond ? {k: v} : {}` 展开——缺席是**键不出现**，不是值为 null。
    out = build_node_summary(_node("n1", type="file", data={"name": "x"}), {})
    for key in (
        "pluginId",
        "currentWorkflowId",
        "currentWorkflowName",
        "comfyuiTemplateCopyOrdinal",
        "sourceTemplateId",
        "sourceTemplateName",
        "hasWorkflowContent",
        "label",
    ):
        assert key not in out, key

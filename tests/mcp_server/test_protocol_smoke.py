r"""协议冒烟（类 1 那九件）：**MCP 客户端 ↔ 工具 ↔ 真路由 ↔ 真画布模块** 走一整趟。

骨架（真到哪一层、哪一层不真）见 `tests/mcp_server/harness.py` 的模块 docstring；
本文件只写"类 1 这九件各要验什么"。类 4 / 类 6 的往返分别在
`test_generation_tools.py` / `test_comfyui_tools.py` 里；那四类分别在同目录的
`test_media_tools.py`（类 5）／ `test_asset_center_tools.py`（类 2）／
`test_web_media_tool.py`（类 3）／ `test_memory_tool.py`（类 8）里。

★ 本文件顶上那张 `TOOL_NAMES` 是**整台服务器的工具表**（**60 件** = 36 件对应 ＋
24 件自造）——它是"少一件 / 次序变了"的第一道哨兵，别的用例只管各族自己的行为。
各自造件的行为面另有专档。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.mcp_server.harness import mcp_against_real_canvas

# 60 个工具名：前 36 个的次序 = MCP 服务端工具包 `mcp_server.tools` 的
# `register_all_tools` 调用次序；后 24 个是本包新增的对外面 ⇒ 只能排末尾。
# 写死字面量：从被测物导入的话，少一件会跟着一起少，合约就没人守着了。
TOOL_NAMES: tuple[str, ...] = (
    # 类 4 · 生成与能力发现（6）
    "get_model_concurrency",
    "generate_image",
    "generate_video",
    "generate_audio_speech",
    "list_capabilities",
    # 类 5 · `select_image_recipe`（次序夹在 `list_capabilities` 与 `audio_meta` 之间）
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
    # ★ 自造面（10）——手册、项目、资产、节点、执行快照、计划、预检、在途记录与媒体操作。
    "read_manual",
    "project",
    "asset_lineage",
    "asset_import",
    "node",
    "execution_snapshot",
    "plan",
    "workflow_preflight",
    "generation_record",
    "media_edit",
    "generation_history",
    "edit_history",
    "edit_undo",
    "model_directories",
    "model_directory_edit",
    "model_packs",
    "model_pack_edit",
    "comfyui_runtime",
    "comfyui_runtime_edit",
    "project_assets",
    "project_asset_edit",
    "workflow_delete",
    "workflow_metadata_edit",
    "project_archive",
)


async def test_协议冒烟_tools_list六十件齐全且带说明与schema(tmp_path: Path) -> None:
    """改坏它：某件没挂 / 次序变了 / schema 没跟着走 —— 客户端那张工具表就是错的。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        listed = await session.list_tools()
        assert [tool.name for tool in listed.tools] == list(TOOL_NAMES)
        for tool in listed.tools:
            assert tool.description, tool.name
            assert tool.input_schema["type"] == "object", tool.name
            if tool.name == "list_comfyui_workflow":
                continue  # 零入参工具：`inputSchema` 只有 `type`、没有 `properties`
            assert tool.input_schema["properties"], tool.name


async def test_协议冒烟_读工具真往返_空画布(tmp_path: Path) -> None:
    """改坏它：读工具不回 `{count, nodes}`（或 structuredContent 丢了）—— 红。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("canvas_list_nodes", {})
        assert result.is_error is False
        assert result.structured_content == {"count": 0, "nodes": []}
        # 文本那一格与结构化那一格**是同一份字节**（同一份响应按紧凑分隔符序列化两次）。
        assert result.content[0].text == json.dumps(
            {"count": 0, "nodes": []}, ensure_ascii=False, separators=(",", ":")
        )


async def test_协议冒烟_写工具真落盘_再读回来(tmp_path: Path) -> None:
    """写一件、读一件，**跨三次调用**（写 → 详情 → grep），验的是同一条链的往返。

    改坏它：写工具的 body 与路由 DTO 对不上（那会回 400）、或读面没读回同一份内容 —— 红。
    """
    content = "# 标题\n\n第一段正文。\n\n第二段正文。\n"
    async with mcp_against_real_canvas(tmp_path) as session:
        written = await session.call_tool(
            "canvas_write_node",
            {"kind": "text", "name": "冒烟笔记", "content": content},
        )
        assert written.is_error is False, written.content[0].text
        body = written.structured_content
        assert body is not None and body["ok"] is True, body
        assert body["kind"] == "text"
        assert body["created"] is True
        node_id = body["nodeId"]
        assert isinstance(node_id, str) and node_id != ""

        # ① 详情：短文档**内联**全文（`<= 4000` 那一支），并带两个统计与哈希。
        detail = await session.call_tool("canvas_get_node", {"nodeId": node_id})
        assert detail.is_error is False
        node = detail.structured_content["nodes"][0]
        assert node["textContent"] == content
        assert node["textTotalLines"] == _count_lines(content)
        assert node["textTotalChars"] == len(content)
        assert isinstance(node["textContentHash"], str) and node["textContentHash"]

        # ② grep：拿回来的 `contentHash` 与详情**同一个**（CAS 令牌同源）。
        grep = await session.call_tool(
            "canvas_grep_text", {"nodeId": node_id, "query": "第二段"}
        )
        assert grep.is_error is False
        grep_body = grep.structured_content
        assert grep_body["contentHash"] == node["textContentHash"]
        assert grep_body["totalMatches"] == 1
        assert grep_body["matches"][0]["line"] == 5
        assert grep_body["matches"][0]["matchedText"] == "第二段"

        # ③ 读窗口：行号与内容对得上。
        window = await session.call_tool(
            "canvas_read_text", {"nodeId": node_id, "offsetLine": 5, "limitLines": 1}
        )
        assert window.is_error is False
        assert window.structured_content["text"] == "5: 第二段正文。"
        assert window.structured_content["totalLines"] == _count_lines(content)

        # ④ 列表能看见它（摘要与详情是两条不同的路）。
        listed = await session.call_tool("canvas_list_nodes", {})
        assert listed.structured_content["count"] == 1
        assert listed.structured_content["nodes"][0]["id"] == node_id


async def test_协议冒烟_节点不在时报可读文本而不是崩会话(tmp_path: Path) -> None:
    """改坏它：把"节点不在"抛成协议级错误 —— 会话断，agent 读不到该怎么改。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "canvas_grep_text", {"nodeId": "nope", "query": "x"}
        )
        assert result.is_error is True
        assert result.content[0].text == "Error: Canvas node not found: nope"
        # 会话还活着：紧接着再发一条，照常拿到结果。
        alive = await session.call_tool("canvas_list_nodes", {})
        assert alive.is_error is False


async def test_协议冒烟_未知工具名走协议级错误(tmp_path: Path) -> None:
    """改坏它：未知工具名也回 `isError` —— "客户端问了个不存在的东西"会被读成"工具失败"。

    ⚠️ 这一条同时钉住 SDK 的**类名**：2.x 里是 `mcp.shared.exceptions.MCPError`，
    1.x 的 `mcp.types.McpError` 已经没了——写错的话 `on_call_tool` 会抛 AttributeError，
    对外表现是 INTERNAL_ERROR（协议错仍然是错，但码不对，客户端的重试策略会跟着错）。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        with pytest.raises(Exception) as caught:
            await session.call_tool("canvas_does_not_exist", {})
        message = str(caught.value)
        assert "Unknown tool" in message, message

        # 会话没死：紧接着发一条正常的照常拿到结果。
        alive = await session.call_tool("canvas_list_nodes", {})
        assert alive.is_error is False


async def test_协议冒烟_入参不合法由本端挡住并给可读文案(tmp_path: Path) -> None:
    """改坏它：不校验就透传 —— 路由回 400，错误来源指向"网关"而不是"你参数写错了"。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("canvas_ungroup_node", {})
        assert result.is_error is True
        assert "missing required property `groupId`" in result.content[0].text


async def test_协议冒烟_路由拒绝时错误文本带码(tmp_path: Path) -> None:
    """改坏它：错误文本不带 `code` —— 这一格要的正是"带 code 的可读错误"。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        # `expectedContentHash` 对不上 + 节点不存在 → 路由拒绝（不是工具自己拦的）。
        result = await session.call_tool(
            "canvas_apply_text_edits",
            {
                "nodeId": "missing-node",
                "expectedContentHash": "0" * 64,
                "edits": [{"exact": "a", "replacement": "b"}],
            },
        )
        assert result.is_error is True
        text = result.content[0].text
        assert text.startswith("Error: ")
        assert "status: " in text, text


async def test_协议冒烟_批量写逐条顺序落盘(tmp_path: Path) -> None:
    """批量 ≤20 逐条**顺序**发（写序敏感）。改坏它：改并发 —— 后一条依赖前一条时会竞态。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "canvas_write_node",
            {
                "items": [
                    {"kind": "text", "name": "一", "content": "第一份\n"},
                    {"kind": "text", "name": "二", "content": "第二份\n"},
                    {"kind": "text", "name": "三", "content": "第三份\n"},
                ]
            },
        )
        assert result.is_error is False, result.content[0].text
        body = result.structured_content
        assert body["batch"] is True
        assert body["ok"] is True
        assert (body["count"], body["successCount"], body["errorCount"]) == (3, 3, 0)
        assert [entry["index"] for entry in body["results"]] == [0, 1, 2]
        assert "errors" not in body, "没有失败时不许出现 errors 键（原文）"

        listed = await session.call_tool("canvas_list_nodes", {"type": "text"})
        assert listed.structured_content["count"] == 3
        # 摘要里的 `name` 是**资产名**（= 落盘的 `.md` 文件名），不是入参那个无扩展名的
        # `name`——两格不同源，这里如实断言（免得以后有人以为入参没生效）。
        assert [node["name"] for node in listed.structured_content["nodes"]] == [
            "一.md",
            "二.md",
            "三.md",
        ]


async def test_协议冒烟_批量里一条失败不打断整批(tmp_path: Path) -> None:
    """改坏它：整批抛 —— 一条坏输入会把它前面的成功也变成"不知道成没成"。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "canvas_write_node",
            {
                "items": [
                    {"kind": "text", "name": "好", "content": "行\n"},
                    {"kind": "text", "content": "没给 name，建不成\n"},
                ]
            },
        )
        body = result.structured_content
        assert body["ok"] is False
        assert body["successCount"] == 1
        assert body["errorCount"] == 1
        assert body["results"][0]["ok"] is True
        assert body["results"][1]["kind"] == "text"
        assert body["errors"] == [body["results"][1]]


async def test_协议冒烟_超长文本分块写且读回来一字不差(tmp_path: Path) -> None:
    """>2800 字走"首块建 + 后续 append（无分隔符）"，读回来必须与写入的正文**完全相同**。

    改坏它：分块时多加/少加一个分隔符、或把 `append` 的次序弄反 —— 读回来的正文
    会在接缝处多一个换行或少一段（这是"看着没事、内容已经坏了"的典型）。
    """
    body_lines = [f"第{i:04d}行-" + "字" * 50 for i in range(150)]
    content = "".join(line + "\n" for line in body_lines)
    assert len(content) > 2800 * 3, "样例要跨过三块以上，否则这条用例验不到「续写」那一支"

    async with mcp_against_real_canvas(tmp_path) as session:
        written = await session.call_tool(
            "canvas_write_node", {"kind": "text", "name": "长文", "content": content}
        )
        assert written.is_error is False, written.content[0].text
        body = written.structured_content
        assert body["ok"] is True, body
        # 建那一支的 `contentLength` 取的是**请求体的**长度；分块之后服务端那一支
        # 回的是**最后一块**的长度——所以这里只断言它是个正整数，正文另用读回路核。
        assert isinstance(body["contentLength"], int) and body["contentLength"] > 0

        read_back = await session.call_tool(
            "canvas_get_node", {"nodeId": body["nodeId"]}
        )
        node = read_back.structured_content["nodes"][0]
        # 超长 → 被裁成 preview + outline（`>4000` 那一支），所以**按字符比对**要走读窗口。
        assert "textContent" not in node
        assert node["textTotalChars"] == len(content)

        window = await session.call_tool(
            "canvas_read_text",
            {"nodeId": body["nodeId"], "offsetLine": 1, "limitLines": 150},
        )
        lines = window.structured_content["text"].split("\n")
        assert len(lines) == len(body_lines)
        # 每行出网时是 `序号: 内容`，把编号剥掉接回来——与写进去的那份按字符比对。
        rebuilt = "\n".join(line.split(": ", 1)[1] for line in lines)
        assert rebuilt + "\n" == content


async def test_协议冒烟_嵌套JSON内容被拆开并给warnings(tmp_path: Path) -> None:
    """模型把整个入参序列化进 `content` 时，**拆开继续写**并回一条 `warnings` 教它。

    改坏它：把它当普通正文写进去 —— 画布上会多出一坨 JSON 文本，而且没人知道为什么。
    """
    nested = json.dumps(
        {"content": "真正的正文\n", "name": "被包住的"}, ensure_ascii=False
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        written = await session.call_tool(
            "canvas_write_node", {"kind": "text", "name": "外层的", "content": nested}
        )
        body = written.structured_content
        assert body["ok"] is True, body
        assert body["wrapped"] is True
        assert "nested" in body["warnings"][0]

        detail = await session.call_tool("canvas_get_node", {"nodeId": body["nodeId"]})
        assert detail.structured_content["nodes"][0]["textContent"] == "真正的正文\n"


async def test_协议冒烟_建文本节点必须给name(tmp_path: Path) -> None:
    """工具层硬性要求：建文本节点那一支没有 `name` 就拒。

    改坏它：放行 —— 画布上会出现一堆"没有名字"的文本卡（本仓路由允许，工具层不允许）。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "canvas_write_node", {"kind": "text", "content": "没有名字\n"}
        )
        assert result.is_error is False
        assert result.structured_content["ok"] is False
        assert "name" in result.structured_content["error"]


async def test_协议冒烟_分组与解组走真路由(tmp_path: Path) -> None:
    """`canvas_group_nodes` → `canvas_ungroup_node` 一整趟，含**跳过后给 hint** 那一支。

    改坏它：`updatedNodes` → `affectedNodeIds` 的塑形丢了、或 `layout: "grid"` 没发
    （后者会让分组缺坐标 → 路由回结构化 400）。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        ids: list[str] = []
        for index in range(3):
            written = await session.call_tool(
                "canvas_write_node",
                {"kind": "text", "name": f"件{index}", "content": f"第{index}份\n"},
            )
            assert written.structured_content["ok"] is True
            ids.append(written.structured_content["nodeId"])

        grouped = await session.call_tool(
            "canvas_group_nodes", {"nodeIds": ids[:2], "label": "测试组"}
        )
        assert grouped.is_error is False, grouped.content[0].text
        group = grouped.structured_content
        assert group["groupId"] is not None, group
        assert group["addedGroupId"] == group["groupId"]
        assert sorted(group["affectedNodeIds"]) == sorted(ids[:2])

        # 拿"一个已在组里的 + 一个外散的"再分一次：外散的只有一个 → 建不成组，
        # 但**跳过名单与 hint** 要给出来（`mcp_server.tools.canvas_write` 的
        # `_group_hint` 在工具层拼：列出被跳过的 nodeId 与原因，并给并入已有组的重试提示）。
        partial = await session.call_tool(
            "canvas_group_nodes", {"nodeIds": [ids[0], ids[2]]}
        )
        partial_body = partial.structured_content
        assert partial_body["groupId"] is None
        assert partial_body["skippedNodes"], partial_body
        assert partial_body["skippedNodes"][0]["reason"] == "already-grouped"
        assert partial_body["skippedNodes"][0]["parentId"] == group["groupId"]
        assert partial_body["hint"].startswith("1 nodeId(s) skipped:")
        assert f'nodeIds=["{group["groupId"]}", ' in partial_body["hint"]

        ungrouped = await session.call_tool(
            "canvas_ungroup_node", {"groupId": group["groupId"]}
        )
        assert ungrouped.is_error is False
        assert ungrouped.structured_content["removed"] is True
        assert ungrouped.structured_content["removedNodeIds"] == [group["groupId"]]
        assert sorted(ungrouped.structured_content["affectedNodeIds"]) == sorted(ids[:2])

        # 再解一次：`removed: false` 是**正常结果**（不是错误），别重试。
        again = await session.call_tool(
            "canvas_ungroup_node", {"groupId": group["groupId"]}
        )
        assert again.is_error is False
        assert again.structured_content == {
            "removed": False,
            "removedNodeIds": [],
            "affectedNodeIds": [],
        }


async def test_协议冒烟_媒体节点找不到资产时回ok假带码(tmp_path: Path) -> None:
    """单写失败**不是** `isError`，而是 `{ok:false, error}`（路由错误文本收进 `error` 字段）。

    改坏它：把路由错误抛出去 —— 一次"资产路径写错了"会断掉整个会话。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "canvas_write_node",
            {"kind": "media", "assetPath": "assets/does-not-exist.png"},
        )
        assert result.is_error is False, result.content[0].text
        assert result.structured_content["ok"] is False
        assert result.structured_content["kind"] == "media"
        assert "status: " in result.structured_content["error"]


async def test_协议冒烟_媒体URL先过import_url(tmp_path: Path) -> None:
    """`assetPath` 是 http(s) 时**先走 import-url**（`mcp_server.tools.canvas_write`
    的 `_write_media_node`：先取回落盘后的相对路径，再建媒体节点）。

    改坏它：把 URL 直接当工作区相对路径发给 media-node —— 会回一条"找不到资产"，
    而这句错误会把人引向"文件在哪"而不是"URL 下载没成"。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            "canvas_write_node",
            {"kind": "media", "assetPath": "http://127.0.0.1:1/never.png"},
        )
        assert result.is_error is False
        failed = result.structured_content
        assert failed["ok"] is False
        # 两处都能证明"走的是 import-url"：失败文案里点名 URL，或带的是那条路由的 status。
        assert "never.png" in failed["error"] or "import" in failed["error"].lower(), failed


# ── 类 6 / 类 4 各一条真往返（都在这里走一遍协议）──────────────


async def test_协议冒烟_类6工具真往返(tmp_path: Path) -> None:
    """`list_comfyui_workflow` 经协议走一趟真网关（类 6 的往返代表）。

    改坏它：`workflows` 信封丢了 / 路由换路径 —— 客户端拿到的不是清单。
    ⚠️ 这一条**不钉条数**：库根是 `COMFYUI_WORKFLOW_DIR`（没配就是 cwd 下的
    `comfyui-workflows`，内容随仓变）——钉形状，不钉内容（内容在
    `test_comfyui_tools.py` 里用自建库钉）。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("list_comfyui_workflow", {})
        assert result.is_error is False, result.content[0].text
        assert isinstance(result.structured_content["workflows"], list)


async def test_协议冒烟_类4工具真往返(tmp_path: Path) -> None:
    """`list_capabilities` 经协议走一趟真网关（类 4 的往返代表）。

    改坏它：四档少了（尤其 `audio.music` 那一档空着也要在）/ `region` 丢了。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool("list_capabilities", {})
        assert result.is_error is False, result.content[0].text
        body = result.structured_content
        assert body["ok"] is True and body["region"] == "domestic"
        assert {item["modality"] for item in body["modalities"]} == {
            "image",
            "video",
            "audio.tts",
            "audio.music",
        }


# ── 四类各一件（"四类至少各 1 件真往返"的哨兵）──────────────


async def test_协议冒烟_批三那四类各一件真往返(tmp_path: Path) -> None:
    """新增的四类**各一件**真往返（骨架与本文件其它用例同一套：真 MCP 帧 ＋ 真 app）。

    - **类 5**：`ffmpeg` —— **真跑一次本机 ffmpeg**。这里用 dry-run 探针（`-f null`）
      对着 `lavfi` 现生成的输入跑：不依赖任何素材文件、又不产产物，跑完能把真 stderr
      读回来（`Stream #0:0` 那一行）。产物支（入册 ＋ 上画布）在 `test_media_tools.py`。
    - **类 2**：`asset_center_search` —— 真查一次资产中心（空库回 200 `{entities: []}`）。
    - **类 3**：`web_media` —— 真发一次 `/api/web-media/yt-dlp`（回环地址被 SSRF 闸拒，
      但那是一次**完整的**往返：请求到了真服务、答复回了工具）。
    - **类 8**：`memory` —— 真读一次记忆目录（空库回 `{"action":"list","entries":[]}`）。
    """
    async with mcp_against_real_canvas(tmp_path) as session:
        ffmpeg = await session.call_tool(
            "ffmpeg",
            {
                "args": [
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=duration=0.2:size=32x32",
                    "-f",
                    "null",
                ],
                "filename": "smoke",
            },
        )
        assert ffmpeg.is_error is False, ffmpeg.content[0].text
        assert "Stream #0:0" in ffmpeg.structured_content["probe"]

        search = await session.call_tool("asset_center_search", {"q": "冒烟"})
        assert search.is_error is False, search.content[0].text
        assert search.structured_content == {"entities": []}

        media = await session.call_tool(
            "web_media", {"type": "inspect", "url": "http://127.0.0.1/smoke"}
        )
        # 路由回 `{ok:false, …}` ⇒ 工具把 `isError` 置真（工具层把 `ok:false` 映射成 `isError`）。
        assert media.is_error is True
        assert media.structured_content["ok"] is False
        assert media.structured_content["error"].startswith(
            "网络访问安全策略拒绝了该 URL："
        )

        memory = await session.call_tool("memory", {"action": "list", "scope": "project"})
        assert memory.is_error is False, memory.content[0].text
        assert memory.structured_content == {"action": "list", "entries": []}


def _count_lines(content: str) -> int:
    """与实现同口径的行数（空串 0 行）。"""
    return 0 if content == "" else content.count("\n") + 1

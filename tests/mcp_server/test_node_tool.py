r"""0.3.5 既有媒体节点参数更新与类型连线。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from canvas.vault_store import VaultStore
from tests.mcp_server.harness import mcp_against_real_canvas

NODE_TOOL_NAME = "node"
IMAGE_ID = "11111111-1111-4111-8111-111111111111"
VIDEO_ID = "22222222-2222-4222-8222-222222222222"
AUDIO_ID = "33333333-3333-4333-8333-333333333333"
TEXT_ID = "44444444-4444-4444-8444-444444444444"
GROUP_ID = "55555555-5555-4555-8555-555555555555"


def _asset_id(node_id: str) -> str:
    return f"aaaaaaaa-aaaa-4aaa-8aaa-{node_id[-12:]}"


def _node(node_id: str, node_type: str, data: dict[str, object] | None = None) -> dict[str, object]:
    node: dict[str, object] = {
        "id": node_id,
        "type": node_type,
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {} if data is None else data,
    }
    if node_type != "group":
        # 资产型节点缺 assetId 会触发冷加载 id 迁移；夹具必须是产品可达的稳定形态。
        node["assetId"] = _asset_id(node_id)
    return node


def _seed_canvas(workspace: Path) -> None:
    workspace.mkdir(exist_ok=True)
    canvas = {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            _node(
                IMAGE_ID,
                "image",
                {"prompt": "旧提示", "model_id": "h3_t2i", "params": {"steps": 8, "seed": 1},
                 "path": "images/result.png", "name": "result.png", "status": "succeeded",
                 "taskId": "task-1", "backend": "comfyui"},
            ),
            _node(VIDEO_ID, "video"),
            _node(AUDIO_ID, "audio"),
            _node(TEXT_ID, "text"),
            _node(GROUP_ID, "group"),
        ],
        "edges": [],
    }
    (workspace / "canvas.json").write_text(json.dumps(canvas), encoding="utf-8")
    store = VaultStore.open(workspace)
    try:
        with store.write_transaction():
            for node in canvas["nodes"]:
                if node["type"] == "group":
                    continue
                asset_id = _asset_id(str(node["id"]))
                extension = {"text": "md", "table": "htable"}.get(str(node["type"]), "png")
                asset_path = (
                    "images/result.png"
                    if node["id"] == IMAGE_ID
                    else f"{asset_id}.{extension}"
                )
                (workspace / asset_path).parent.mkdir(parents=True, exist_ok=True)
                (workspace / asset_path).write_bytes(b"node-tool-fixture")
                store._connection.execute(
                    "INSERT INTO assets"
                    " (id, path, status, size, mtime_ms, name, created_at, updated_at)"
                    " VALUES (?, ?, 'active', 1, 1, ?, 1, 1)",
                    (asset_id, asset_path, asset_path),
                )
    finally:
        store.close()


def _read_canvas(workspace: Path) -> dict[str, object]:
    return json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))


def _workflow_library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "workflow-library"
    root.mkdir()
    for workflow_id, media_type in (("image-flow", "image"), ("video-flow", "video")):
        (root / f"{workflow_id}.json").write_text(
            json.dumps({"1": {"class_type": "KSampler", "inputs": {}}}),
            encoding="utf-8",
        )
        (root / f"{workflow_id}.manifest.json").write_text(
            json.dumps({"title": workflow_id, "media_type": media_type}),
            encoding="utf-8",
        )
    (root / "untyped.json").write_text(
        json.dumps({"1": {"class_type": "KSampler", "inputs": {}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))


# ── P-474：统一注册表（云行进选型）────────────────────────────────────

PLUGIN_DATA_DIR_ENV = "STARDUST_PLUGIN_DATA_DIR"
REGISTRY_RELATIVE_PATH = Path("plugin-data") / "comfyui" / "workflow-registry.json"
_PLACEHOLDER_VERSION = "0" * 64


def _cloud_entry(
    workflow_id: str,
    *,
    display_name: str,
    media_type: str | None,
    model_name: str | None = None,
    enabled: bool = True,
) -> dict[str, object]:
    """一条合法的云注册表条目（与 `canvas/workflow_registry.py` 的 schema 同形）。"""
    return {
        "id": workflow_id,
        "display_name": display_name,
        "track": "cloud",
        "media_type": media_type,
        "executor": {
            "kind": "minimax_v3",
            "model_name": workflow_id if model_name is None else model_name,
        },
        "enabled": enabled,
        "source": "cloud",
        "version": _PLACEHOLDER_VERSION,
    }


def _write_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    entries: list[dict[str, object]],
) -> None:
    """把注册表放到 `<STARDUST_PLUGIN_DATA_DIR>/comfyui/workflow-registry.json`。

    走 env 而不是给路由塞参数：`_plugin_data_dir()` 就是插件数据目录的落点，
    路由每次请求现算路径（与 `COMFYUI_WORKFLOW_DIR` 同一条）。
    """
    plugin_data_root = tmp_path / "plugin-data"
    path = tmp_path / REGISTRY_RELATIVE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"schema_version": 1, "workflows": entries}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv(PLUGIN_DATA_DIR_ENV, str(plugin_data_root))


def _node_from_disk(workspace: Path, node_id: str) -> dict[str, object]:
    nodes = _read_canvas(workspace)["nodes"]
    return next(node for node in nodes if node["id"] == node_id)  # type: ignore[index]


async def test选择已策展且类型相符的工作流(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """改坏它：只写 model_id 不查清单，或拿 ComfyUI 七键清单冒充媒体能力清单。"""
    _seed_canvas(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "update", "nodeId": IMAGE_ID, "modelId": "image-flow"},
        )

    assert result.is_error is False, result.content
    assert result.structured_content["updatedFields"] == ["modelId"]
    assert _node_from_disk(tmp_path, IMAGE_ID)["data"]["model_id"] == "image-flow"


@pytest.mark.parametrize(
    ("model_id", "reason"),
    [
        ("video-flow", "mediaType"),
        ("untyped", "does not declare mediaType"),
        ("missing-flow", "不存在"),
    ],
)
async def test不存在或类型不符的工作流不得写入节点(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, model_id: str, reason: str
) -> None:
    """改坏它：错模型也落盘，执行时才变成一条没有处置方向的通用失败。"""
    _seed_canvas(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    async with mcp_against_real_canvas(tmp_path) as session:
        await session.call_tool("canvas_list_nodes", {})
        before = (tmp_path / "canvas.json").read_bytes()
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "update", "nodeId": IMAGE_ID, "modelId": model_id},
        )

    assert result.is_error is True
    assert reason in result.content[0].text
    assert (tmp_path / "canvas.json").read_bytes() == before


async def test云端H3条目可被选为视频节点的模型(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """① 云 H3 行经**同一条合并视图**进入 `_select_workflow`，并真的落到 `model_id`。

    改坏它：`_select_workflow` 只认 `COMFYUI_WORKFLOW_DIR` 里的本地工作流，云条目进不来——
    用户选云端 H3，节点侧回 `工作流不存在`（P-474：云条目必须可被选中）。
    """
    _seed_canvas(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    _write_registry(
        tmp_path,
        monkeypatch,
        [_cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video")],
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "update", "nodeId": VIDEO_ID, "modelId": "MiniMax-H3"},
        )

    assert result.is_error is False, result.content
    assert result.structured_content["updatedFields"] == ["modelId"]
    assert _node_from_disk(tmp_path, VIDEO_ID)["data"]["model_id"] == "MiniMax-H3"


async def test云端视频工作流写到图片节点仍被拒且文案逐字(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """② 媒体类型不符：云条目与本地条目**同一句**拒绝文案（文本完全一致，P-474）。

    改坏它：云条目绕过 mediaType 校验——图片节点被写上视频工作流，执行时才炸成
    一条没有处置方向的通用失败。
    """
    _seed_canvas(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    _write_registry(
        tmp_path,
        monkeypatch,
        [_cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video")],
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        await session.call_tool("canvas_list_nodes", {})
        before = (tmp_path / "canvas.json").read_bytes()
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "update", "nodeId": IMAGE_ID, "modelId": "MiniMax-H3"},
        )

    assert result.is_error is True
    # MCP 层统一给失败文本加 `Error: ` 前缀；**错误文案本身**必须与下面断言的字面量完全相等
    # （P-474：两条错误文案的文本不得改写）。
    assert result.content[0].text.removeprefix("Error: ") == (
        "workflow MiniMax-H3 has mediaType video; node requires image"
    )
    assert (tmp_path / "canvas.json").read_bytes() == before


async def test注册表禁用条目给可读拒绝且不落盘(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """⑦-b `enabled:false` ⇒ **可读拒绝**，不是静默过滤成 "工作流不存在"。

    Why：用户把一条工作流关掉后，再选它时应看到"关了"；看到"找不到"会去查盘。
    """
    _seed_canvas(tmp_path)
    _workflow_library(tmp_path, monkeypatch)
    _write_registry(
        tmp_path,
        monkeypatch,
        [
            _cloud_entry(
                "MiniMax-H3",
                display_name="MiniMax H3",
                media_type="video",
                enabled=False,
            )
        ],
    )
    async with mcp_against_real_canvas(tmp_path) as session:
        await session.call_tool("canvas_list_nodes", {})
        before = (tmp_path / "canvas.json").read_bytes()
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "update", "nodeId": VIDEO_ID, "modelId": "MiniMax-H3"},
        )

    assert result.is_error is True
    assert result.content[0].text.removeprefix("Error: ") == (
        "工作流 MiniMax-H3 已被禁用"
    )
    assert (tmp_path / "canvas.json").read_bytes() == before


async def test更新提示词与参数时合并且版本化保存(tmp_path: Path) -> None:
    """改坏它：整份替换 params 把 seed 丢掉，或只改内存没有落盘。"""
    _seed_canvas(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {
                "action": "update",
                "nodeId": IMAGE_ID,
                "prompt": "新提示",
                "params": {"steps": 12, "cfg": 5.5},
            },
        )

    assert result.is_error is False, result.content
    assert result.structured_content["save"]["ok"] is True
    assert result.structured_content["updatedFields"] == ["prompt", "params"]
    data = _node_from_disk(tmp_path, IMAGE_ID)["data"]
    assert data["prompt"] == "新提示"
    assert data["model_id"] == "h3_t2i"
    assert data["params"] == {"steps": 12, "seed": 1, "cfg": 5.5}


async def test图片可连视频且重复连接被挡(tmp_path: Path) -> None:
    """改坏它：连边类型与前端不一致，或重复调用就写出两条同端点边。"""
    _seed_canvas(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        connected = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "connect", "sourceNodeId": IMAGE_ID, "targetNodeId": VIDEO_ID},
        )
        assert connected.is_error is False, connected.content
        assert connected.structured_content["save"]["ok"] is True

        duplicate = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "connect", "sourceNodeId": IMAGE_ID, "targetNodeId": VIDEO_ID},
        )
        assert duplicate.is_error is True
        assert "连接已存在" in duplicate.content[0].text

    edges = _read_canvas(tmp_path)["edges"]
    assert edges == [
        {
            "id": f"{IMAGE_ID}->{VIDEO_ID}",
            "source": IMAGE_ID,
            "target": VIDEO_ID,
            "type": "default",
        }
    ]


@pytest.mark.parametrize(
    ("source_id", "target_id"),
    [
        (IMAGE_ID, AUDIO_ID),
        (IMAGE_ID, IMAGE_ID),
        (GROUP_ID, VIDEO_ID),
        (IMAGE_ID, "missing-node"),
    ],
)
async def test不兼容或非法连线不落盘(
    tmp_path: Path, source_id: str, target_id: str
) -> None:
    """改坏它：类型不兼容、自连、组端点或不存在的节点也写成一条看似成功的边。"""
    _seed_canvas(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            NODE_TOOL_NAME,
            {"action": "connect", "sourceNodeId": source_id, "targetNodeId": target_id},
        )

    assert result.is_error is True
    assert _read_canvas(tmp_path)["edges"] == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "update", "nodeId": IMAGE_ID},
        {"action": "update", "nodeId": IMAGE_ID, "params": {"nested": {"x": 1}}},
        {"action": "update", "nodeId": TEXT_ID, "prompt": "不该走这里"},
        {"action": "update", "nodeId": "missing-node", "prompt": "x"},
    ],
)
async def test更新边界与空操作回可读失败(
    tmp_path: Path, arguments: dict[str, object]
) -> None:
    """改坏它：空更新报成功、嵌套对象混进标量参数、或绕过文本专用 CAS 编辑链。"""
    _seed_canvas(tmp_path)
    async with mcp_against_real_canvas(tmp_path) as session:
        # 首次读取会做冷加载归一化；先让这件事完成，再取“拒绝不得有副作用”的基准。
        await session.call_tool("canvas_list_nodes", {})
        before = (tmp_path / "canvas.json").read_bytes()
        result = await session.call_tool(NODE_TOOL_NAME, arguments)

    assert result.is_error is True
    assert (tmp_path / "canvas.json").read_bytes() == before


__all__: list[str] = []

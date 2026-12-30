r"""列工作流的机器接口：`GET /api/canvas/workflows`（200）。

## P-474（2026-11-08）：这条路由现在是**统一注册表的合并视图**

每行带 `track`：本地行＝工作流目录扫描派生（`track:"local"`），云行＝
`<pluginDataDir>/comfyui/workflow-registry.json` 里的条目（`track:"cloud"`）。
**旧三键 `workflowId` / `displayName` / `mediaType` 的值与行序不变**，新键只追加在
后面（`track` / `enabled` / `executor` / `source`）——见本文件「三个键与键序」那条。

无注册表文件 ⇒ **回落纯扫描**（今天的行为一字不改，只是多四个新键）。
注册表文件坏 ⇒ **500 响亮失败**（不静默回一份少了几条的清单）。
云行与本地行 **id 撞名** ⇒ 读层拒绝那条云行并留一条 warning（本地行优先）。

## 数据来源

清单来自 `engines/workflow_library.py`：盘上的工作流目录就是数据源。本路由挂在
`/api/canvas/...` 下，与网关那侧的 `/api/comfyui/workflows` **不是**同一条
（别混：那条是网关的，这条是画布的）。

## 期望值依据

| 用例 | 期望值 | 依据 |
|---|---|---|
| 回 **200** | 200 | 纯读的 GET（FastAPI 对 GET 的默认值）；本路由自定状态码 |
| 成功体 `{"workflows": [{"workflowId","displayName","mediaType"}]}` | 同左 | 本路由自定：键名遵循本仓的驼峰约定（`nodeId` / `tagId` / `groupId` 同一族）；外层包一个对象与 `GET /api/assets` 的 `{assets: [...]}` 同款 |
| 每一行的三格来自哪里 | 见 `WorkflowSummary` | `engines.workflow_library` 那侧是**唯一**一处判据（本文件不另判一遍） |
| 目录不存在 / 盘上文件坏了 → **500 ＋ 码** | `INTERNAL_ERROR` | 这两件都是**服务端配置**问题（客户端改入参改不动它）；500 走 `error_response` 的兜底映射，见路由 docstring |

## ★ 这条路由**不碰画布**

它读的是工作流目录，与画布那份文件毫无关系——所以下面有**一条**用例专门在
"一张画布都没种"的 app 上打它（种画布是别的用例的夹具动作，这里不借）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

import pytest
from fastapi.testclient import TestClient

from server.app import create_app

WORKFLOWS_URL = "/api/canvas/workflows"

# P-474：注册表落点＝`<pluginDataDir>/comfyui/workflow-registry.json`
# （`comfyui_workflows._plugin_data_dir`；env `STARDUST_PLUGIN_DATA_DIR` 是它的测试隔离旋钮）。
PLUGIN_DATA_DIR_ENV = "STARDUST_PLUGIN_DATA_DIR"
PLUGIN_DATA_DIR_NAME = "plugin-data"
COMFYUI_PLUGIN_DIR_NAME = "comfyui"
REGISTRY_FILE_NAME = "workflow-registry.json"
# P-474 首启 seed：桌面壳落到 `<STARDUST_DATA_DIR>/comfyui/workflow-registry.seed.json`，
# 后端在用户文件不存在时读它并原子提拔。
STARDUST_DATA_DIR_ENV = "STARDUST_DATA_DIR"
STARDUST_DATA_DIR_NAME = "data"
REGISTRY_SEED_FILE_NAME = "workflow-registry.seed.json"
REGISTRY_SCHEMA_VERSION = 1
# 本文件不校验 version 与内容 hash 的相等（那是写者的责任，见生成器测试）；
# 读面只要求它是一枚非空字符串。这里给 64 个 0，形状与 sha256 十六进制一致。
_PLACEHOLDER_VERSION = "0" * 64
# 本地行四个新键的缺省值（P-474 口径：本地缺省 comfyui_workflow、bundled、enabled）。
_LOCAL_ROW_DEFAULTS: dict[str, Any] = {
    "track": "local",
    "enabled": True,
    "executor": {"kind": "comfyui_workflow"},
    "source": "bundled",
}

# 一份**提交格式**本体（与 `tests/engines/test_workflow_library_list.py` 同一素材）。
_API: dict[str, Any] = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}
# 一份**界面格式**：顶层带 `nodes` / `links` 数组。
_UI_FORMAT: dict[str, Any] = {"nodes": [], "links": [], "version": 0.4}


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """**只走 `create_app`**（与 `test_placeholder_routes.py` 同一个理由：自己
    `include_router` 会把"注册到底生效没有"这一格盖住）。

    ★ P-474：`STARDUST_PLUGIN_DATA_DIR` 也指到 `tmp_path` 下。不隔离的话，路由会去读
    开发机 `~/.stardust/plugin-data/comfyui/workflow-registry.json`——那份文件一存在，
    本文件"纯扫描"那几条就会随宿主机变化（同一份代码两种结果）。`STARDUST_DATA_DIR`
    同理（首启种子落点），否则会读开发机真实数据根下的 seed。
    """
    monkeypatch.setenv(PLUGIN_DATA_DIR_ENV, str(tmp_path / PLUGIN_DATA_DIR_NAME))
    monkeypatch.setenv(STARDUST_DATA_DIR_ENV, str(tmp_path / STARDUST_DATA_DIR_NAME))
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def workflow_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作流目录指向 `tmp_path` 下一个空目录——**不碰仓库里任何一个字节**。

    走 env（`COMFYUI_WORKFLOW_DIR`）而不是给路由塞参数：三级兜底里那一格就是
    "部署时配在哪"，路由也只认它。★ 路由**每次请求**才构造那个库（它无状态），
    所以这个 env 在请求那一刻读得到。
    """
    root = tmp_path / "comfyui-workflows"
    root.mkdir()
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))
    return root


def _put(root: Path, name: str, payload: Any) -> None:
    (root / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _workflow(root: Path, workflow_id: str, *, manifest: Any = None) -> None:
    _put(root, f"{workflow_id}.json", _API)
    if manifest is not None:
        _put(root, f"{workflow_id}.manifest.json", manifest)


def _rows(response: Any) -> list[dict[str, Any]]:
    body = response.json()
    assert set(body) == {"workflows"}, body
    return body["workflows"]


def _old_three(row: Mapping[str, Any]) -> dict[str, Any]:
    """旧三键投影：P-474 要求这三格的值与行序**与改造前相同**。"""
    return {
        "workflowId": row["workflowId"],
        "displayName": row["displayName"],
        "mediaType": row["mediaType"],
    }


def _cloud_entry(
    workflow_id: str,
    *,
    display_name: str,
    media_type: str | None,
    model_name: str | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    """一条合法的云注册表条目（字段名＝文件 schema 的 snake_case）。"""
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


def _registry_path(tmp_path: Path) -> Path:
    return (
        tmp_path
        / PLUGIN_DATA_DIR_NAME
        / COMFYUI_PLUGIN_DIR_NAME
        / REGISTRY_FILE_NAME
    )


def _write_registry(
    tmp_path: Path,
    entries: list[dict[str, Any]],
    *,
    schema_version: Any = REGISTRY_SCHEMA_VERSION,
) -> Path:
    path = _registry_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"schema_version": schema_version, "workflows": entries},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _seed_registry_path(tmp_path: Path) -> Path:
    return (
        tmp_path
        / STARDUST_DATA_DIR_NAME
        / COMFYUI_PLUGIN_DIR_NAME
        / REGISTRY_SEED_FILE_NAME
    )


def _write_seed_registry(
    tmp_path: Path,
    entries: list[dict[str, Any]],
    *,
    raw: str | None = None,
) -> Path:
    path = _seed_registry_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        raw
        if raw is not None
        else json.dumps(
            {"schema_version": REGISTRY_SCHEMA_VERSION, "workflows": entries},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


# ── 200 与响应体 ─────────────────────────────────────────────────────


def test_列出工作流回_200_带_workflows(
    client: TestClient, workflow_dir: Path
) -> None:
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "图生视频", "media_type": "video"})
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 200, response.text
    assert _rows(response) == [
        {
            "workflowId": "h3_t2v",
            "displayName": "图生视频",
            "mediaType": "video",
            **_LOCAL_ROW_DEFAULTS,
        }
    ]


def test_每一行的旧三键在前_新键在后(client: TestClient, workflow_dir: Path) -> None:
    """键序也是契约（与 `http_errors.error_body` 那条同一条口径）：字典保插入序、
    `JSONResponse` 不重排，所以写下的顺序就是线上的顺序。

    ★ P-474：旧三键必须仍是**最前面三个**（值不变），四个新键只追加在后面。
    """
    _workflow(workflow_dir, "w")
    row = _rows(client.get(WORKFLOWS_URL))[0]
    assert list(row) == [
        "workflowId",
        "displayName",
        "mediaType",
        "track",
        "enabled",
        "executor",
        "source",
    ]


def test_显示名来自货单的_title(client: TestClient, workflow_dir: Path) -> None:
    _workflow(workflow_dir, "w", manifest={"title": "首尾帧"})
    assert _rows(client.get(WORKFLOWS_URL))[0]["displayName"] == "首尾帧"


def test_货单没给名字时显示名退回_id(client: TestClient, workflow_dir: Path) -> None:
    _workflow(workflow_dir, "bare")
    assert _rows(client.get(WORKFLOWS_URL))[0]["displayName"] == "bare"


def test_类型原样带出来(client: TestClient, workflow_dir: Path) -> None:
    _workflow(workflow_dir, "w", manifest={"media_type": "audio"})
    assert _rows(client.get(WORKFLOWS_URL))[0]["mediaType"] == "audio"


def test_类型没声明就是_null(client: TestClient, workflow_dir: Path) -> None:
    """★ 这一格**不编**（见 `WorkflowSummary`）：缺了就是 `null`，不是 `"image"`。"""
    _workflow(workflow_dir, "w", manifest={"title": "没写类型"})
    assert _rows(client.get(WORKFLOWS_URL))[0]["mediaType"] is None


def test_多条一起列_按_id_排序稳定(client: TestClient, workflow_dir: Path) -> None:
    for workflow_id in ("zeta", "alpha", "mid"):
        _workflow(workflow_dir, workflow_id)
    first = _rows(client.get(WORKFLOWS_URL))
    assert [row["workflowId"] for row in first] == ["alpha", "mid", "zeta"]
    assert _rows(client.get(WORKFLOWS_URL)) == first


def test_空目录回空清单(client: TestClient, workflow_dir: Path) -> None:
    """盘上一条都没有是**合法状态**——回空数组，不是错误，也不是 404。"""
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 200, response.text
    assert _rows(response) == []


# ── P-474：统一注册表合并视图 ────────────────────────────────────────


def test_无注册表时回落纯扫描_旧三键与行序不变(
    client: TestClient, workflow_dir: Path
) -> None:
    """无注册表文件 ⇒ 纯扫描；旧三键与行序**保持不变**，新键按本地缺省补齐。

    改坏它：把"没有注册表"当错误（菜单整个消失），或者顺手把本地行也塞进注册表
    读面（盘上 16 对从此要等一份文件才看得见）。
    """
    _workflow(workflow_dir, "zeta", manifest={"title": "Z", "media_type": "video"})
    _workflow(workflow_dir, "alpha", manifest={"title": "A", "media_type": "image"})
    _workflow(workflow_dir, "mid")
    rows = _rows(client.get(WORKFLOWS_URL))

    # 旧三键：值与行序都必须是今天那份（按 id 排）。
    assert [_old_three(row) for row in rows] == [
        {"workflowId": "alpha", "displayName": "A", "mediaType": "image"},
        {"workflowId": "mid", "displayName": "mid", "mediaType": None},
        {"workflowId": "zeta", "displayName": "Z", "mediaType": "video"},
    ]
    # 新键：本地行四格都是缺省值。
    for row in rows:
        assert {key: row[key] for key in _LOCAL_ROW_DEFAULTS} == _LOCAL_ROW_DEFAULTS


def test_本地16对一条不丢(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """仓里随包的 16 对工作流，在"无注册表"的纯扫描下一条都不能丢。

    Why 钉在真目录上：P-474 的卖点之一是"本地行照旧"；拿合成目录测只能证明循环
    没写错，证明不了随包那 16 对的名字与条数。
    """
    repository_workflows = Path(__file__).resolve().parents[2] / "comfyui-workflows"
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(repository_workflows))

    rows = _rows(client.get(WORKFLOWS_URL))

    assert len(rows) == 16, [row["workflowId"] for row in rows]
    assert {row["workflowId"] for row in rows} == {
        "birefnet_remove_bg",
        "flashvsr_upscale",
        "flux3_klein_erase",
        "flux3_klein_outpaint",
        "flux3_klein_redraw",
        "flux3_klein_remove_bg",
        "flux3_klein_t2i",
        "h3_lipsync",
        "h3_r2v",
        "h3_t2v",
        "iopaint_erase",
        "qwen_image_edit",
        "qwen_image_layered",
        "qwen_image_outpaint",
        "realesrgan_enhance",
        "sdxl_inpaint_outpaint",
    }
    assert all(row["track"] == "local" for row in rows)


def test_云端H3条目出现在合并视图里(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    """云 H3 行出现在清单里：track=cloud、mediaType=video、executor 带 model_name。

    改坏它：只扫目录（云条目永远 "workflow not found"——P-474 的病根），或者把云行
    塞到本地行前面（旧行序变了）。
    """
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "本地文生视频", "media_type": "video"})
    _write_registry(
        tmp_path,
        [
            _cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video"),
            _cloud_entry("MiniMax-H3 Audio", display_name="MiniMax H3 Audio", media_type="audio"),
        ],
    )

    rows = _rows(client.get(WORKFLOWS_URL))

    assert [_old_three(row) for row in rows] == [
        {"workflowId": "h3_t2v", "displayName": "本地文生视频", "mediaType": "video"},
        {"workflowId": "MiniMax-H3", "displayName": "MiniMax H3", "mediaType": "video"},
        {"workflowId": "MiniMax-H3 Audio", "displayName": "MiniMax H3 Audio", "mediaType": "audio"},
    ]
    cloud = rows[1]
    assert cloud["track"] == "cloud"
    assert cloud["enabled"] is True
    assert cloud["executor"] == {"kind": "minimax_v3", "model_name": "MiniMax-H3"}
    assert cloud["source"] == "cloud"


def test_有注册表种子时云行出现并提拔为用户文件(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    """P-474 首启 seed：用户文件不在 ⇒ 读种子，云行出现，并原子提拔到用户路径。

    改坏它：只认用户文件（打包应用永远纯扫描），或者读完不提拔（每次请求都读种子、
    用户此后改不到"自己那份"）。
    """
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "本地", "media_type": "video"})
    seed_path = _write_seed_registry(
        tmp_path,
        [_cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video")],
    )
    seed_before = seed_path.read_bytes()

    rows = _rows(client.get(WORKFLOWS_URL))

    assert [_old_three(row) for row in rows] == [
        {"workflowId": "h3_t2v", "displayName": "本地", "mediaType": "video"},
        {"workflowId": "MiniMax-H3", "displayName": "MiniMax H3", "mediaType": "video"},
    ]
    assert rows[1]["track"] == "cloud"
    user_path = _registry_path(tmp_path)
    assert user_path.is_file(), "种子没有被提拔为用户文件"
    promoted = json.loads(user_path.read_text(encoding="utf-8"))
    assert [row["id"] for row in promoted["workflows"]] == ["MiniMax-H3"]
    assert promoted["workflows"][0]["track"] == "cloud"
    assert seed_path.read_bytes() == seed_before, "提拔不应改写种子文件"


@pytest.mark.parametrize("seed_action", ["modified", "deleted"])
def test_提拔成功后种子改或删都不再影响用户文件(
    client: TestClient,
    workflow_dir: Path,
    tmp_path: Path,
    seed_action: str,
) -> None:
    """首读提拔成功后，用户文件就是唯一事实；改/删 seed 都不再被读。

    改坏它：每次 GET 都从 seed 重新推导（用户改动/后续 seed 变更会悄悄改菜单），
    或者提拔后仍把 seed 当第二来源。
    """
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "本地", "media_type": "video"})
    seed_path = _write_seed_registry(
        tmp_path,
        [_cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video")],
    )
    first_response = client.get(WORKFLOWS_URL)
    first_rows = _rows(first_response)
    user_path = _registry_path(tmp_path)
    assert user_path.is_file()
    user_before = user_path.read_bytes()

    if seed_action == "modified":
        _write_seed_registry(
            tmp_path,
            [_cloud_entry("MiniMax-H3-Max", display_name="另一个种子", media_type="video")],
        )
    else:
        seed_path.unlink()

    second_response = client.get(WORKFLOWS_URL)

    assert second_response.status_code == 200, second_response.text
    assert _rows(second_response) == first_rows, "种子变化影响了已提拔的用户文件"
    assert user_path.read_bytes() == user_before, "用户文件被重写"


def test_后端seed路径公式与STARDUST_DATA_DIR同源(
    client: TestClient, tmp_path: Path
) -> None:
    """后端只按 `<STARDUST_DATA_DIR>/comfyui/workflow-registry.seed.json` 拼。"""
    from server.routers.comfyui_workflows import workflow_registry_seed_file

    assert workflow_registry_seed_file() == _seed_registry_path(tmp_path)


def test_无注册表种子时回落纯扫描(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    """P-474 首启 seed：用户文件与种子都不在 ⇒ 与今天同形的纯扫描。"""
    _workflow(workflow_dir, "alpha", manifest={"title": "A", "media_type": "image"})

    rows = _rows(client.get(WORKFLOWS_URL))

    assert [_old_three(row) for row in rows] == [
        {"workflowId": "alpha", "displayName": "A", "mediaType": "image"}
    ]
    assert rows[0]["track"] == "local"
    assert not _registry_path(tmp_path).exists()
    assert not _seed_registry_path(tmp_path).exists()


def test_用户注册表存在时用户优先且种子不被覆盖(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    """P-474 首启 seed：用户文件在 ⇒ 永远用户优先；种子原样保留、不被改写。

    改坏它：种子每次都覆盖用户文件（用户改过的注册表在下次启动被随包版本顶掉）。
    """
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "本地", "media_type": "video"})
    user_path = _write_registry(
        tmp_path,
        [_cloud_entry("MiniMax-H3", display_name="用户 H3", media_type="video")],
    )
    seed_path = _write_seed_registry(
        tmp_path,
        [_cloud_entry("MiniMax-H3-Max", display_name="种子 H3", media_type="video")],
    )
    user_before = user_path.read_bytes()
    seed_before = seed_path.read_bytes()

    rows = _rows(client.get(WORKFLOWS_URL))

    assert [row["workflowId"] for row in rows] == ["h3_t2v", "MiniMax-H3"]
    assert rows[1]["displayName"] == "用户 H3"
    assert user_path.read_bytes() == user_before, "用户注册表被改写"
    assert seed_path.read_bytes() == seed_before, "种子被改写"


def test_种子读出后用户文件才出现_第二次检查返回用户且不提拔(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-474：seed 读完、提拔前的**第二次用户文件检查**必须用户优先。

    场景：第一次查用户文件不存在 → 读 seed → 第二次查用户文件时用户条目已出现。
    改坏它（删掉第二处检查）：会把 seed 提拔到用户路径并返回 seed，用户刚写下的
    条目被随包种子覆盖——本用例的返回值和 write spy 两条都会红。
    """
    from canvas import workflow_registry as registry

    seed_entry = registry.RegistryEntry(
        workflow_id="MiniMax-H3",
        display_name="种子 H3",
        track="cloud",
        media_type="video",
        executor={"kind": "minimax_v3", "model_name": "MiniMax-H3"},
        enabled=True,
        source="cloud",
        version=_PLACEHOLDER_VERSION,
    )
    user_entry = registry.RegistryEntry(
        workflow_id="MiniMax-H3",
        display_name="用户 H3",
        track="cloud",
        media_type="video",
        executor={"kind": "minimax_v3", "model_name": "MiniMax-H3"},
        enabled=True,
        source="cloud",
        version=_PLACEHOLDER_VERSION,
    )
    user_path = tmp_path / "workflow-registry.json"
    seed_path = tmp_path / "workflow-registry.seed.json"
    seed_bytes = b'{"schema_version": 1, "workflows": []}'
    seed_path.write_bytes(seed_bytes)

    calls: list[Path] = []

    def fake_load_registry(path: str | Path) -> tuple[registry.RegistryEntry, ...] | None:
        resolved = Path(path)
        calls.append(resolved)
        if resolved == user_path:
            # 第一次未命中；seed 读完后再查时用户文件已出现。
            return None if calls.count(user_path) == 1 else (user_entry,)
        if resolved == seed_path:
            return (seed_entry,)
        raise AssertionError(f"意外的注册表路径：{resolved}")

    monkeypatch.setattr(registry, "load_registry", fake_load_registry)
    store = registry.RegistryStore(user_path, seed_path=seed_path)
    writes: list[tuple[registry.RegistryEntry, ...]] = []
    monkeypatch.setattr(store, "write", lambda entries: writes.append(tuple(entries)))

    result = store.read()

    assert result == (user_entry,), "第二次检查应返回用户条目"
    assert writes == [], "用户文件已出现，不许再提拔 seed（write 应为 0 次）"
    assert seed_path.read_bytes() == seed_bytes, "种子字节被改写"
    assert calls == [user_path, seed_path, user_path], "检查顺序应是用户 → seed → 用户"


def test_注册表种子坏时回500并点名种子文件(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    """P-474 首启 seed：种子坏 ⇒ **响亮 500**，不静默回落纯扫描。

    Why：种子是构建期产物；坏掉意味着打包缺陷。静默回落正是 P-474 的病根
    （菜单少了 40 条云行，用户只会以为“这个版本没有云模型”）。
    """
    _workflow(workflow_dir, "local_wf")
    _write_seed_registry(tmp_path, [], raw="{ not json")

    response = client.get(WORKFLOWS_URL)

    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert REGISTRY_SEED_FILE_NAME in body["message"]


def test_种子提拔写失败时回200只读种子且每进程只记一次error(
    client: TestClient,
    workflow_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`write` 抛 OSError ⇒ 200 ＋ 只读种子（云行仍出现）＋ error 留痕。

    并钉「每次读都重试写」的处置：重试仍在（磁盘恢复能自愈），但同路径每进程
    只记一条 error，不刷屏。
    """
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "本地", "media_type": "video"})
    _write_seed_registry(
        tmp_path,
        [_cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video")],
    )
    attempts: list[str] = []

    def failing_replace(*args: Any, **kwargs: Any) -> None:
        attempts.append(str(args[0]))
        raise OSError("injected disk full")

    monkeypatch.setattr("canvas.workflow_registry.replace_durably", failing_replace)

    with caplog.at_level("ERROR", logger="canvas.workflow_registry"):
        first = client.get(WORKFLOWS_URL)
        second = client.get(WORKFLOWS_URL)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    for response in (first, second):
        assert [row["workflowId"] for row in _rows(response)] == [
            "h3_t2v",
            "MiniMax-H3",
        ]
    assert len(attempts) == 2, f"写失败后没有按请求重试：{attempts}"
    assert not _registry_path(tmp_path).exists(), "提拔失败不应留下半截用户文件"
    promotion_errors = [
        record
        for record in caplog.records
        if record.name == "canvas.workflow_registry" and record.levelname == "ERROR"
    ]
    assert len(promotion_errors) == 1, (
        "同路径的提拔失败每进程只应记一条 error；"
        f"实际 {[record.getMessage() for record in promotion_errors]}"
    )
    assert "提拔失败" in promotion_errors[0].getMessage()


def test_禁用的云条目仍列在清单里且enabled为false(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    """禁用条目**不许静默过滤**：它还在清单里，`enabled:false` 让选择侧给可读拒绝。

    Why：过滤掉就退化成 "workflow not found"——用户看不出是"没有"还是"关了"。
    """
    _write_registry(
        tmp_path,
        [
            _cloud_entry(
                "MiniMax-H3",
                display_name="MiniMax H3",
                media_type="video",
                enabled=False,
            )
        ],
    )

    rows = _rows(client.get(WORKFLOWS_URL))

    assert [(row["workflowId"], row["enabled"]) for row in rows] == [
        ("MiniMax-H3", False)
    ]


def test_云本地id撞名时读层拒绝云条目并留痕(
    client: TestClient, workflow_dir: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """云行与本地行同 id ⇒ **读层拒绝那条云行**（本地优先）并留一条 warning。

    改坏它：让云行覆盖本地行（用户盘上那条被一份注册表无声顶掉），或者两条都发出去
    （同一个 id 在菜单上出现两次，选哪条看顺序）。
    """
    _workflow(workflow_dir, "h3_t2v", manifest={"title": "本地那条", "media_type": "video"})
    _write_registry(
        tmp_path,
        [
            _cloud_entry("h3_t2v", display_name="云上同名", media_type="video"),
            _cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video"),
        ],
    )

    with caplog.at_level("WARNING", logger="canvas.workflow_registry"):
        rows = _rows(client.get(WORKFLOWS_URL))

    assert [_old_three(row) for row in rows] == [
        {"workflowId": "h3_t2v", "displayName": "本地那条", "mediaType": "video"},
        {"workflowId": "MiniMax-H3", "displayName": "MiniMax H3", "mediaType": "video"},
    ]
    assert rows[0]["track"] == "local"
    messages = " | ".join(record.getMessage() for record in caplog.records)
    assert "h3_t2v" in messages
    assert "拒绝" in messages


@pytest.mark.parametrize(
    ("name", "raw"),
    [
        ("不是合法JSON", "{ not json"),
        ("顶层不是对象", "[]"),
        ("schema版本不对", '{"schema_version": 2, "workflows": []}'),
        ("条目缺字段", '{"schema_version": 1, "workflows": [{"id": "x"}]}'),
        (
            "条目带未知键",
            json.dumps(
                {
                    "schema_version": 1,
                    "workflows": [
                        {
                            **_cloud_entry("x", display_name="X", media_type="video"),
                            "unexpected": True,
                        }
                    ],
                }
            ),
        ),
        (
            "文件内重复id",
            json.dumps(
                {
                    "schema_version": 1,
                    "workflows": [
                        _cloud_entry("x", display_name="X", media_type="video"),
                        _cloud_entry("x", display_name="X2", media_type="video"),
                    ],
                }
            ),
        ),
    ],
)
def test_注册表坏时回500并点名文件(
    client: TestClient, workflow_dir: Path, tmp_path: Path, name: str, raw: str
) -> None:
    """注册表坏 ⇒ **响亮 500**（码 ＋ 点名文件），不静默回一份少了几条的清单。

    Why 必须响亮：注册表是构建期 seed 的产物，坏掉意味着打包/发布环节出问题；
    安静地少 40 条云行，用户只会以为"这个版本没有云模型"。
    """
    _workflow(workflow_dir, "local_wf")
    path = _registry_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(raw, encoding="utf-8")

    response = client.get(WORKFLOWS_URL)

    assert response.status_code == 500, f"{name}: {response.text}"
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert REGISTRY_FILE_NAME in body["message"]


# ── 边界：不做搜索 / 分组 —— 查询参数一律不过筛 ───────────────────────


def test_带查询参数也照原样列全部(client: TestClient, workflow_dir: Path) -> None:
    """边界：**不做搜索**。

    这不是"忘了实现"——它是**签了字的边界**，所以拿一条用例钉住：给出 `?q=` 也照原样
    列全部。哪天有人"顺手"加个搜索，这条就会红，红的理由是"边界变了"，得先讨论。
    """
    _workflow(workflow_dir, "a")
    _workflow(workflow_dir, "b")
    assert _rows(client.get(WORKFLOWS_URL, params={"q": "a"})) == _rows(
        client.get(WORKFLOWS_URL)
    )


# ── 失败面：**响亮**（500 ＋ 码），不静默给一份空清单 ─────────────────


def test_目录不存在回_500_且带码(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 目录配错时**不许**回空清单。

    空清单与"目录不存在"在菜单上长得一模一样（都是"没东西可选"），而这句谎会把
    人引向"我是不是没放文件"——真正的原因在**服务端那个配置项**上。所以这里回 500，
    且 `message` 带着三级兜底那句话（照着它就能改）。
    """
    missing = tmp_path / "根本没有这个目录"
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(missing))
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert "目录" in body["message"]
    assert str(missing) in body["message"]


def test_界面格式的文件让整条路由回_500_并点名(
    client: TestClient, workflow_dir: Path
) -> None:
    """盘上摆错导出格式是**真会踩**的坑（界面格式 POST 上去云端直接 500）。

    这一格**不许**静默跳过那一条——"菜单里少了一条"是没人会去查的症状。500 的
    `message` 里带着是哪条（`bad`）与为什么（界面格式）。
    """
    _workflow(workflow_dir, "good")
    _put(workflow_dir, "bad.json", _UI_FORMAT)
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert "bad" in body["message"]
    assert "界面格式" in body["message"]


# ── 接线：挂在那**一个** router 上，且 `create_app` 真的注册了 ────────


def test_这条路由不碰画布(client: TestClient, workflow_dir: Path) -> None:
    """★ 一张画布都没种（`canvas.json` 还没落盘）也照样列得出来。

    Why 值得单列：工作流清单与画布那份文件**毫无关系**，哪天有人把它接进
    `Canvas`（"顺手复用它那个锁"之类），这条就会红——而红的方向是对的：
    列清单不该被画布的状态拖住，也不该在画布坏了的时候跟着坏。
    """
    _workflow(workflow_dir, "w")
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 200, response.text
    assert len(_rows(response)) == 1


def test_路由挂在被_app_py_import_的那个_router_上(client: TestClient) -> None:
    """两半一起钉（照 `test_placeholder_routes.py` 那两条的写法）：

    ① 它挂在 `app.py` import 的那个 `router` 对象上（没有另起一个 `APIRouter()`）；
    ② `create_app` 真的把它注册上了（判据取 OpenAPI 的路径表——它是 FastAPI 从
    **真的挂上去的路由**生成出来的）。
    """
    from server.routers import generation

    assert WORKFLOWS_URL in {getattr(route, "path", None) for route in generation.router.routes}
    assert WORKFLOWS_URL in client.app.openapi()["paths"]


def test_这条路由是同步def避免事件循环阻塞() -> None:
    """这条路由读盘/解析/首读写盘，必须是同步 `def`（FastAPI 走线程池）。

    改坏它：改回 `async def` 会把 `WorkflowLibrary.list_workflows()` 与
    `RegistryStore.read()`（含 `replace_durably` 的 fsync/rename）跑在事件循环线程上。
    `异步阻塞 I/O 检查脚本` 对跨文件同步方法有盲区，所以用这条钉住。
    """
    import inspect

    from server.routers.generation import list_workflows_route

    assert not inspect.iscoroutinefunction(list_workflows_route)


def test_这条路由是_GET_不是_POST(client: TestClient, workflow_dir: Path) -> None:
    """纯读的一条口——`POST` 该是 405（方法不对），而不是"悄悄当 GET 处理"。"""
    assert client.post(WORKFLOWS_URL, json={}).status_code == 405


# ── P-461-B：可选 `paramSchema`（有 / 无两态）─────────────────────────

_REPO_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"

_H3_ASPECT_RATIO_VALUES = [
    "1:1 (Square)",
    "2:3 (Portrait Photo)",
    "3:2 (Photo)",
    "3:4 (Portrait Standard)",
    "4:3 (Standard)",
    "9:16 (Portrait Widescreen)",
    "16:9 (Widescreen)",
    "21:9 (Ultrawide)",
]

_PARAM_VIEW_KEYS = [
    "label",
    "control",
    "default",
    "min",
    "max",
    "step",
    "integer",
    "options",
    "group",
    "order",
    "advanced",
    "unit",
    "help",
    "required",
    "visibleWhen",
    "verifiedMax",
    "unverifiedHint",
    "display",
    "randomizePerRun",
    "mediaKind",
    "maxItems",
]


def _schema_manifest(**overrides: Any) -> dict[str, Any]:
    """一份带一个数字参数 schema 的货单。"""
    schema: dict[str, Any] = {
        "label": "清晰度（MP）",
        "control": "number",
        "min": 0.1,
        "max": 16,
        "step": 0.1,
        "default": 0.4,
        "group": "resolution",
        "order": 20,
        "unit": "MP",
    }
    schema.update(overrides)
    return {
        "title": "带参数的工作流",
        "media_type": "video",
        "param_schema_version": 1,
        "params": {
            "megapixels": {
                "node": "115",
                "input": "megapixels",
                "schema": schema,
            }
        },
    }


def test_有schema的行尾追加paramSchema_无schema的行不带键(
    client: TestClient, workflow_dir: Path
) -> None:
    """硬约束 1：`paramSchema` 可选；**无 schema 的行不带空信封**。"""
    _workflow(workflow_dir, "with_schema", manifest=_schema_manifest())
    _workflow(workflow_dir, "without_schema", manifest={"title": "老货单"})

    rows = {row["workflowId"]: row for row in _rows(client.get(WORKFLOWS_URL))}

    assert "paramSchema" in rows["with_schema"]
    assert "paramSchema" not in rows["without_schema"]
    # 旧三键在两种行上都保持不变。
    assert _old_three(rows["with_schema"]) == {
        "workflowId": "with_schema",
        "displayName": "带参数的工作流",
        "mediaType": "video",
    }
    assert _old_three(rows["without_schema"]) == {
        "workflowId": "without_schema",
        "displayName": "老货单",
        "mediaType": None,
    }


def test_paramSchema_在键序最后_旧三键仍最前(
    client: TestClient, workflow_dir: Path
) -> None:
    _workflow(workflow_dir, "with_schema", manifest=_schema_manifest())
    row = _rows(client.get(WORKFLOWS_URL))[0]
    assert list(row) == [
        "workflowId",
        "displayName",
        "mediaType",
        "track",
        "enabled",
        "executor",
        "source",
        "paramSchema",
    ]


def test_无schema的行键序与_改造前一致_多出的四键仍在(
    client: TestClient, workflow_dir: Path
) -> None:
    _workflow(workflow_dir, "plain")
    row = _rows(client.get(WORKFLOWS_URL))[0]
    assert list(row) == [
        "workflowId",
        "displayName",
        "mediaType",
        "track",
        "enabled",
        "executor",
        "source",
    ]


def test_paramSchema_视图剥绑定_不出现节点内部键(
    client: TestClient, workflow_dir: Path
) -> None:
    """API 返回的 `paramSchema` 里不出现 `node` / `input` / `115` 等内部键。"""
    _workflow(workflow_dir, "with_schema", manifest=_schema_manifest())
    payload = _rows(client.get(WORKFLOWS_URL))[0]["paramSchema"]
    assert payload["version"] == 1
    assert payload["source"] == "manifest:with_schema"
    param = payload["params"]["megapixels"]
    assert list(param) == _PARAM_VIEW_KEYS
    assert param["label"] == "清晰度（MP）"
    assert (param["min"], param["max"], param["step"]) == (0.1, 16, 0.1)
    assert param["default"] == 0.4
    serialized = json.dumps(payload, ensure_ascii=False)
    for forbidden in ('"node"', '"input"', '"spots"', '"index"', "115"):
        assert forbidden not in serialized, forbidden


def test_云行没有paramSchema_即使同时在盘上有schema行(
    client: TestClient, workflow_dir: Path, tmp_path: Path
) -> None:
    _workflow(workflow_dir, "with_schema", manifest=_schema_manifest())
    _write_registry(
        tmp_path,
        [_cloud_entry("MiniMax-H3", display_name="MiniMax H3", media_type="video")],
    )
    rows = _rows(client.get(WORKFLOWS_URL))
    cloud = [row for row in rows if row["track"] == "cloud"]
    assert len(cloud) == 1
    assert "paramSchema" not in cloud[0]


def test_坏schema让整条路由回_500(
    client: TestClient, workflow_dir: Path
) -> None:
    """schema 是加载期契约：坏掉就响亮失败，不静默少一条或退回旧渲染。"""
    _workflow(
        workflow_dir,
        "bad_schema",
        manifest={
            "param_schema_version": 1,
            "params": {
                "megapixels": {
                    "node": "115",
                    "input": "megapixels",
                    "schema": {
                        "label": "清晰度",
                        "control": "number",
                        "min": 0.1,
                        "max": 16,
                        "step": 0.1,
                        "default": 99,
                    },
                }
            },
        },
    )
    response = client.get(WORKFLOWS_URL)
    assert response.status_code == 500, response.text
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    # 路由层也要能直接看出坏在哪：参数名与坏键（单元层已有，这里补线上文案）。
    message = body["message"]
    assert "megapixels" in message, message
    assert "default" in message, message


def test_没有schema但声明了版本的行_不带空信封(
    client: TestClient, workflow_dir: Path
) -> None:
    _workflow(
        workflow_dir,
        "version_only",
        manifest={"param_schema_version": 1, "params": {}},
    )
    assert "paramSchema" not in _rows(client.get(WORKFLOWS_URL))[0]


def test_H3_真实视图_三格齐全且无内部形状(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真货单：`aspect_ratio` / `megapixels` / `seed` 三格，按 order 排。"""
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(_REPO_WORKFLOW_DIR))
    rows = {row["workflowId"]: row for row in _rows(client.get(WORKFLOWS_URL))}
    payload = rows["h3_t2v"]["paramSchema"]
    assert payload["version"] == 1
    assert payload["source"] == "manifest:h3_t2v"
    assert list(payload["params"]) == ["aspect_ratio", "megapixels", "seed"]

    ratio = payload["params"]["aspect_ratio"]
    assert ratio["label"] == "宽高比"
    assert ratio["control"] == "enum"
    assert ratio["default"] == "16:9 (Widescreen)"
    assert [option["value"] for option in ratio["options"]] == _H3_ASPECT_RATIO_VALUES
    assert [option["label"] for option in ratio["options"]] == [
        value.split(" (")[0] for value in _H3_ASPECT_RATIO_VALUES
    ]

    megapixels = payload["params"]["megapixels"]
    assert megapixels["label"] == "清晰度（MP）"
    assert megapixels["control"] == "number"
    assert (megapixels["min"], megapixels["max"], megapixels["step"]) == (0.1, 16, 0.1)
    assert megapixels["default"] == 0.4
    assert megapixels["verifiedMax"] == 0.4
    assert megapixels["unverifiedHint"] == "未验证：可能显存不足/更慢"
    assert megapixels["display"] == {
        "kind": "resolution",
        "aspectRatioParam": "aspect_ratio",
        "multiple": 32,
    }
    assert megapixels["randomizePerRun"] is False

    seed = payload["params"]["seed"]
    assert seed["control"] == "seed"
    # 卡链 data.params 只收字符串；视图必须给十进制整数字符串。
    assert seed["default"] == "0"
    assert isinstance(seed["default"], str)
    assert seed["randomizePerRun"] is True
    assert seed["display"] is None

    serialized = json.dumps(payload, ensure_ascii=False)
    for forbidden in ('"node"', '"input"', '"spots"', '"index"', "115", "140:", "ResolutionSelector"):
        assert forbidden not in serialized, forbidden


def test_H3_视图不依赖前端白名单_新id也照样出行(
    client: TestClient, workflow_dir: Path
) -> None:
    """视图只由 manifest 派生：`cardParams.ts` 里没有这个 id 也照出。

    `schema_only_workflow` 故意不在 `CARD_PARAM_SPECS` 里——后端不读那张表。
    """
    _workflow(
        workflow_dir,
        "schema_only_workflow",
        manifest={
            "title": "全新参数面",
            "media_type": "video",
            "param_schema_version": 1,
            "params": {
                "scratch_ratio": {
                    "node": "88",
                    "input": "ratio",
                    "schema": {
                        "label": "草稿比例",
                        "control": "number",
                        "min": 0.5,
                        "max": 2.5,
                        "step": 0.01,
                        "default": 1.25,
                        "advanced": True,
                    },
                }
            },
        },
    )
    row = _rows(client.get(WORKFLOWS_URL))[0]
    param = row["paramSchema"]["params"]["scratch_ratio"]
    assert param["label"] == "草稿比例"
    assert param["advanced"] is True
    assert (param["min"], param["max"], param["step"]) == (0.5, 2.5, 0.01)
    assert "node" not in json.dumps(row["paramSchema"], ensure_ascii=False)
    # 这张表（前端白名单）在仓里存在，但后端视图与它无关：id 不在里面仍是完整视图。
    whitelist = (
        Path(__file__).resolve().parents[2]
        / "web"
        / "src"
        / "canvas"
        / "cardParams.ts"
    )
    assert whitelist.is_file()
    assert "schema_only_workflow" not in whitelist.read_text(encoding="utf-8")


def test_后端参数视图不读取前端白名单() -> None:
    """结构面：后端视图链路里不出现 `CARD_PARAM_SPECS`。

    视图必须只由 manifest/适配器派生；一旦后端去读前端那张表，白名单移除/禁用
    就会重新影响渲染（今天的病根）。
    """
    source_root = Path(__file__).resolve().parents[2] / "src"
    paths = [
        source_root / "canvas" / "param_schema.py",
        source_root / "canvas" / "workflow_registry.py",
        source_root / "engines" / "workflow_library.py",
        source_root / "server" / "routers" / "generation.py",
    ]
    for path in paths:
        assert "CARD_PARAM_SPECS" not in path.read_text(encoding="utf-8"), path

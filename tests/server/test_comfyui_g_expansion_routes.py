r"""ComfyUI 扩容四件路由的线上契约（被测件：`src/server/routers/comfyui_workflows.py`）。

| 路由 | 状态码 | 实现处 |
|---|---|---|
| `GET /api/comfyui/runs/{run_id}/status` | 200 / 400 / 404 | `run_status_route` |
| `POST /api/comfyui/workflows/edit` | 200 / 400 / 503 | `edit_workflow_route` |
| `POST /api/comfyui/workflows/save-node-workflow` | 200 / 400 / 409 | `save_node_workflow_route` |
| `POST /api/comfyui/runs/{run_id}/save-workflow` | 200 / 400 / 409 | `save_run_workflow_route` |

## 期望值的对应符号

每条期望值都对应实现处的常量与拼接：

- **报文与错误码**：期望文案逐条对应实现处的常量与拼接（`BATCH_NOT_FOUND_MESSAGE`、
  `INPUT_BINDINGS_COUNT_MESSAGE`、`MODE_SAVE_MESSAGE`、`MODE_RUN_MESSAGE`、
  `NAME_REQUIRED_SAVE_AS_MESSAGE`、`NAME_REQUIRED_COPY_MESSAGE`、`NAME_TOO_LONG_MESSAGE`、
  `EDIT_SOURCE_CHANGED_MESSAGE`、`SAVE_SOURCE_CHANGED_MESSAGE`、
  `SOURCE_NODE_ID_REQUIRED_MESSAGE`、`RUN_NOT_COMPLETED_MESSAGE`，以及
  `_workflow_name_conflict_message`、「`Unsupported workflow edit operation: `」前缀与
  「`ComfyUI node … is not editable`」一句）；错误码用同一模块的
  `INVALID_WORKFLOW_EDIT_CODE`、`INVALID_WORKFLOW_SAVE_CODE`、
  `INVALID_RUN_WORKFLOW_SAVE_CODE`、`COMFYUI_BATCH_NOT_FOUND_CODE`、
  `WORKFLOW_NAME_CONFLICT_CODE`。
- **账本与落点**：账本记录的形状与 `src/engines/generation_ledger.py` 的 `begin` 一致；
  落点模板 `<落点根>/output_files/comfyui/<task_id>/<digest12>/<文件名>` 由
  `src/engines/comfyui_engine.py` 的 `OUTPUT_TEMPLATE_DIR`／`OUTPUT_TEMPLATE_SOURCE`
  拼出；货单拒收未知键的判据在 `src/engines/workflow_library.py` 的
  `_reject_unknown_keys`。用例里用**真件**跑，不是手算。

## 共同约定与逐件裁剪

四条路由的共同约定：不建 session 路由（`runtimeSessionId` 不接收，钥匙用本地实体）、
不加角色门、成功码恒 200、body 宽收＋标量 ⇒ 400、错误体 `{code,message}`、
全挂本模块既有 router（免接线）。逐件的裁剪格（`source_node_id` 常 `""`、
`output_node_ids` 恒空、`timed_out` 恒不投、save＝幂等确认……）在各自用例 docstring 里说明。
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.generation_sweep import ACTIVE_GENERATIONS_FILE, GENERATION_QUEUE_DIR
from canvas.vault_store import VaultStore
from engines.comfyui_client import ComfyUIClient
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    OUTPUT_TEMPLATE_DIR,
    OUTPUT_TEMPLATE_SOURCE,
)
from engines.generation_ledger import GENERATION_HISTORY_FILE
from engines.object_info_store import WORKSPACE_DIR_ENV_VAR, ObjectInfoStore
from server.app import create_app
from server.routers import comfyui_workflows, workflow_draft_params
from server.routers.comfyui_workflows import router as comfyui_workflows_router

# ── 路径：**字面量**，不从被测模块 import ——断的才是对外契约 ────────

STATUS_URL_TEMPLATE = "/api/comfyui/runs/{run_id}/status"
EDIT_URL = "/api/comfyui/workflows/edit"
SAVE_NODE_URL = "/api/comfyui/workflows/save-node-workflow"
RUN_SAVE_URL_TEMPLATE = "/api/comfyui/runs/{run_id}/save-workflow"

# 一条像 prompt_id 的 run 钥匙（36 位十六进制加连字符——云端 `randomUUID()` 的形状）。
TASK_ID = "0b34ff1d-1234-5678-9abc-def012345678"

# 一份**提交格式**本体（KSampler 单节点；说明书里它的输入没有媒体族 ⇒ issues 恒空）。
_API: dict[str, Any] = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}

# 说明书样张（只留 KSampler／LoadImage 两类，覆盖两种输入形状）。
OBJECT_INFO: dict[str, Any] = {
    "KSampler": {
        "input": {
            "required": {
                "seed": ["INT", {"default": 0}],
                "image": ["IMAGE", {}],
            }
        }
    },
    "LoadImage": {
        "input": {"required": {"image": [["in.png", "other.png"], {"image_upload": True}]}}
    },
}

# ── ① 的回体骨架（键序按 `run_status_route` 的回体组装，`src/server/routers/comfyui_workflows.py`）──────

RUN_STATUS_KEYS = [
    "batch_id",
    "workflow_id",
    "source_node_id",
    "status",
    "terminal",
    "requested_count",
    "submitted_count",
    "queued_count",
    "running_count",
    "materializing_count",
    "succeeded_count",
    "failed_count",
    "completed_count",
    "elapsed_ms",
    "revision",
    "has_temporary_inputs",
    "requires_workflow_save",
    "runs",
    "output_paths",
    "output_node_ids",
]
RUN_ENTRY_KEYS = ["prompt_id", "index", "status", "output_paths", "output_node_ids"]


# ══════════════════════════════════════════════════════════════════════
# 夹具
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def workflow_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作流目录走被测件自己的 env 兜底（`COMFYUI_WORKFLOW_DIR` 指进 tmp）。"""
    root = tmp_path / "comfyui-workflows"
    root.mkdir()
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(root))
    return root


@pytest.fixture(autouse=True)
def plugin_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """插件数据目录（显示覆盖那一格的落点）——`autouse`，别让任何一格摸宿主 home。"""
    root = tmp_path / "plugin-data"
    monkeypatch.setenv("STARDUST_PLUGIN_DATA_DIR", str(root))
    yield root


@pytest.fixture
def object_info_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """说明书缓存的工作区（`<工作区>/.stardust/object_info.json`）——走 env 指进 tmp。"""
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(WORKSPACE_DIR_ENV_VAR, str(root))
    return root


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch, object_info_workspace: Path) -> Iterator[dict[str, Any]]:
    """假执行机（`httpx.MockTransport`）装进 `workflow_draft_params.build_object_info_store`。

    被测件就是 `from server.routers.workflow_draft_params import build_object_info_store`
    拿它的（函数内 import ⇒ 每次调用现取属性）⇒ 这一 patch 生效；回话由用例改
    `answer["handler"]`。
    """
    answer: dict[str, Callable[[httpx.Request], httpx.Response]] = {
        "handler": lambda request: httpx.Response(200, json=OBJECT_INFO),
    }
    opened: list[httpx.AsyncClient] = []

    def _factory() -> ObjectInfoStore:
        def _recording(request: httpx.Request) -> httpx.Response:
            return answer["handler"](request)

        http = httpx.AsyncClient(transport=httpx.MockTransport(_recording))
        opened.append(http)
        return ObjectInfoStore(client=ComfyUIClient(http=http))

    monkeypatch.setattr(workflow_draft_params, "build_object_info_store", _factory)
    yield answer
    for http in opened:
        asyncio.run(http.aclose())


@pytest.fixture
def canvas_path(tmp_path: Path) -> Path:
    return tmp_path / "canvas.json"


@pytest.fixture
def canvas_client(tmp_path: Path, canvas_path: Path) -> Iterator[TestClient]:
    """裸 `FastAPI()` ＋ 真 router ＋ 真 `Canvas`（②③ 的 `source_node_id` 支要它）。"""
    VaultStore.open(tmp_path).close()
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    from canvas.service import Canvas

    app.state.canvas_service = Canvas(canvas_path)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def bare_client(workflow_dir: Path) -> Iterator[TestClient]:
    """裸 `FastAPI()` ＋ 真 router（② 的 `workflow_id` 支不碰画布）。"""
    app = FastAPI()
    app.include_router(comfyui_workflows_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def queue_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """队列根的覆写（缺省会写**宿主**那份全局队列表）——必须在 `create_app` 之前。"""
    root = tmp_path / "hub"
    monkeypatch.setenv("STARDUST_DATA_DIR", str(root))
    return root


@pytest.fixture
def app_client(
    tmp_path: Path,
    queue_root: Path,
    workflow_dir: Path,
) -> Iterator[TestClient]:
    """`create_app` ＋ 本包 router（①④ 要 `app.state` 上的引擎账本与落点根）。"""
    app = create_app(tmp_path / "canvas.json")
    app.include_router(comfyui_workflows_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


# ── 账本与落点的种盘帮手（真件、直接写盘）────────────


def _active_file(workspace_dir: Path) -> Path:
    return workspace_dir / GENERATION_QUEUE_DIR / ACTIVE_GENERATIONS_FILE


def write_active(workspace_dir: Path, records: list[Any]) -> Path:
    path = _active_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schemaVersion": 2,
                "records": records,
                "cancelTombstones": [],
                "turnHandoffMarkers": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _history_file(workspace_dir: Path) -> Path:
    return workspace_dir / GENERATION_QUEUE_DIR / GENERATION_HISTORY_FILE


def write_history(workspace_dir: Path, records: list[Any]) -> Path:
    """终态历史信封（`generation_ledger.SCHEMA_VERSION_HISTORY`＝1）；与在途同一工作区。"""
    path = _history_file(workspace_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"schemaVersion": 1, "records": records},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def active_record(
    *,
    task_id: str = TASK_ID,
    model_id: str = "w",
    params: Any = None,
    image_paths: Any = None,
    recovery_phase: str = "cloud_pending",
    node_id: str | None = "n1",
) -> dict[str, Any]:
    """一条合读侧判据的在途记录（形状与 `generation_ledger.begin` 写下去的那条一致）。"""
    request: dict[str, Any] = {"model_id": model_id}
    if params is not None:
        request["params"] = params
    if image_paths is not None:
        request["image_paths"] = image_paths
    if node_id is not None:
        request["replace_node_id"] = node_id
    return {
        "schemaVersion": 2,
        "id": f"video:{task_id}",
        "mediaType": "video",
        "backend": ENGINE_BACKEND,
        "taskId": task_id,
        "request": request,
        "startedAt": 1_699_999_999_000,
        "updatedAt": 1_700_000_000_000,
        "attempts": 0,
        "recoveryPhase": recovery_phase,
    }


def history_record(
    *,
    task_id: str = TASK_ID,
    model_id: str = "w",
    params: Any = None,
    image_paths: Any = None,
    terminal_status: str = "succeeded",
    outputs: list[str] | None = None,
) -> dict[str, Any]:
    """一条终态历史记录（形状与 `generation_ledger._archive_terminal_record` 写下去的那条一致：
    在途记录副本 ＋ `finishedAt`／`updatedAt` ＋ `terminalStatus` ＋ `outputs`）。"""
    finished_at = 1_700_000_000_123
    record = active_record(
        task_id=task_id, model_id=model_id, params=params, image_paths=image_paths
    )
    record["schemaVersion"] = 1
    record["finishedAt"] = finished_at
    record["updatedAt"] = finished_at
    record["terminalStatus"] = terminal_status
    record["outputs"] = [] if outputs is None else outputs
    return record


def seed_output(workspace_dir: Path, task_id: str = TASK_ID, name: str = "out.png") -> Path:
    """摆一份产物：`<落点根>/output_files/comfyui/<task_id>/<digest12>/<文件名>`。"""
    directory = workspace_dir / OUTPUT_TEMPLATE_DIR / OUTPUT_TEMPLATE_SOURCE / task_id / "0123456789ab"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"png")
    return path


def put_workflow(root: Path, workflow_id: str, *, api: Any = None, manifest: Any = None) -> None:
    (root / f"{workflow_id}.json").write_text(
        json.dumps(_API if api is None else api, ensure_ascii=False), encoding="utf-8"
    )
    if manifest is not None:
        (root / f"{workflow_id}.manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
        )


# ── 画布绑定帮手 ────────────────────────────────────


def _comfy_node(node_id: str, workflow_id: str) -> dict[str, Any]:
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "size": {"width": 820, "height": 480},
        "data": {"pluginId": "comfyui", "currentWorkflowId": workflow_id},
    }


def seed_canvas(canvas_path: Path, nodes: list[dict[str, Any]]) -> None:
    """直接把画布写到盘上（服务冷加载它）——信封用 version/mode/nodes/edges 四键。"""
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


# ══════════════════════════════════════════════════════════════════════
# 注册形状（四条各一；缺一条即红）
# ══════════════════════════════════════════════════════════════════════


def test_四条路由的注册形状() -> None:
    """四条路径与方法按本模块 router 注册（`RUN_STATUS_PATH`、`WORKFLOWS_EDIT_PATH`、
    `WORKFLOWS_SAVE_NODE_PATH`、`RUN_SAVE_WORKFLOW_PATH`）。"""
    registered = {
        (method, route.path)
        for route in comfyui_workflows_router.routes
        for method in route.methods
    }
    assert ("GET", STATUS_URL_TEMPLATE) in registered
    assert ("POST", EDIT_URL) in registered
    assert ("POST", SAVE_NODE_URL) in registered
    assert ("POST", RUN_SAVE_URL_TEMPLATE) in registered


# ══════════════════════════════════════════════════════════════════════
# 一、① status
# ══════════════════════════════════════════════════════════════════════


def test_status_在途记录_答running_骨架逐格(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """`cloud_pending` ＋ 盘上无产物 ⇒ running／非终态（`run_status_route` 的相位映射）。

    骨架按 `RUN_STATUS_KEYS`：counts 全投、`runs` 恒一条、`materializing_count` 恒 0、
    `output_node_ids` 恒空、`workflow_title` 条件键（库里没有 ⇒ 不出现）、
    `timed_out` 恒不投（长轮询降级）。
    """
    write_active(tmp_path, [active_record()])
    response = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID))
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == RUN_STATUS_KEYS
    assert body["batch_id"] == TASK_ID
    assert body["workflow_id"] == "w"
    assert body["source_node_id"] == "n1"
    assert body["status"] == "running"
    assert body["terminal"] is False
    assert body["requested_count"] == 1
    assert body["submitted_count"] == 1
    assert body["queued_count"] == 0
    assert body["running_count"] == 1
    assert body["materializing_count"] == 0
    assert body["succeeded_count"] == 0
    assert body["failed_count"] == 0
    assert body["completed_count"] == 0
    assert isinstance(body["elapsed_ms"], int) and body["elapsed_ms"] >= 0
    assert body["revision"] == 1_700_000_000_000
    assert body["has_temporary_inputs"] is False
    assert body["requires_workflow_save"] is False
    assert "workflow_title" not in body
    assert "timed_out" not in body
    assert "error_code" not in body
    assert len(body["runs"]) == 1
    run = body["runs"][0]
    assert list(run.keys()) == RUN_ENTRY_KEYS
    assert run["prompt_id"] == TASK_ID
    assert run["index"] == 0
    assert run["status"] == "running"
    assert run["output_paths"] == []
    assert run["output_node_ids"] == []
    assert body["output_paths"] == []
    assert body["output_node_ids"] == []


def test_status_查无_404_报文逐字(app_client: TestClient, tmp_path: Path) -> None:
    """账本里没有 ⇒ 404 `ComfyUI 批次不存在`（码 `COMFYUI_BATCH_NOT_FOUND_CODE` 由本边界补）。"""
    write_active(tmp_path, [active_record(task_id="another-one-1234-5678-9abc-def012345678")])
    response = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID))
    assert response.status_code == 404, response.text
    assert response.json() == {
        "code": "COMFYUI_BATCH_NOT_FOUND",
        "message": "ComfyUI 批次不存在",
    }


@pytest.mark.xfail(
    strict=True,
    reason=(
        "W-03 第一版判据（记录没了+产物在 ⇒ 成功）已撤回：复核证伪『失败不留残骸』"
        "——落点冲突与产物超限两支都在已落盘之后才清账。等带完成标记的新判据落地后"
        "摘掉本标记；届时这条必须自然转绿，不得手改断言。"
    ),
)
def test_status_账本已清_产物还在_回成功而不是404(
    app_client: TestClient, tmp_path: Path
) -> None:
    """★ 目标：成功终态会**清账**（`_OUTCOME_CLEAR`）
    ⇒ 记录没了；但**成功后状态口必须仍能回「成功」＋产物路径**。

    Why：清账后的终态窗口比前端轮询间隔还短 ⇒ 轮询**必然错过**，
    客户端永远读不到「成功」。

    ★★ **本用例当前是 xfail（strict）**：只凭「产物在 ⇒ 成功」判不了——
    失败也会留残骸（`src/engines/comfyui_engine.py` 的 `ERROR_CODE_OUTPUT_COLLISION`、
    `ERROR_CODE_OUTPUT_TOO_LARGE` 两支都在已落盘之后才清账）。正确判据必须带**完成标记**，
    不能只看"文件在不在"。**完成标记落地后摘掉本标记，本用例必须自己转绿。**
    """
    write_active(tmp_path, [])  # 账本里没有这条（成功后被清账）
    seeded = seed_output(tmp_path)  # 但产物在盘上
    response = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["terminal"] is True
    assert body["succeeded_count"] == 1
    assert body["runs"][0]["status"] == "succeeded"
    assert body["runs"][0]["output_paths"] == [str(seeded)]
    assert body["output_paths"] == body["runs"][0]["output_paths"]


def test_status_after_revision_非整数_400_报文逐字(
    app_client: TestClient, tmp_path: Path
) -> None:
    """`_query_integer_gate`：不是安全整数 ⇒ 400，报文带域名与上下界。"""
    write_active(tmp_path, [active_record()])
    response = app_client.get(
        STATUS_URL_TEMPLATE.format(run_id=TASK_ID) + "?after_revision=abc"
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "after_revision must be an integer from 0 to 9007199254740991",
    }


def test_status_wait_ms_超上界_400_报文逐字(
    app_client: TestClient, tmp_path: Path
) -> None:
    """`wait_ms` 的域是 0..`MAX_STATUS_WAIT_MS`（25000）。"""
    write_active(tmp_path, [active_record()])
    response = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID) + "?wait_ms=25001")
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "wait_ms must be an integer from 0 to 25000",
    }


def test_status_长轮询降级_恒即回_不投timed_out(
    app_client: TestClient, tmp_path: Path
) -> None:
    """长轮询降级：`wait_ms=25000` 也**恒即回**、`timed_out` 恒不投。"""
    write_active(tmp_path, [active_record()])
    started = time.monotonic()
    response = app_client.get(
        STATUS_URL_TEMPLATE.format(run_id=TASK_ID) + "?wait_ms=25000&after_revision=999999999"
    )
    took = time.monotonic() - started
    assert response.status_code == 200, response.text
    assert took < 5, took
    assert "timed_out" not in response.json()


def test_status_落地产出_答succeeded(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """`local_materialization_pending`（云端成了、画布没落地）⇒ succeeded／终态。

    `output_paths` 从盘上落点目录读出（绝对路径）。
    """
    record = active_record(recovery_phase="local_materialization_pending")
    write_active(tmp_path, [record])
    landed = seed_output(tmp_path)
    response = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["terminal"] is True
    assert body["succeeded_count"] == 1
    assert body["failed_count"] == 0
    assert body["completed_count"] == 1
    assert body["running_count"] == 0
    assert body["runs"][0]["status"] == "succeeded"
    assert body["runs"][0]["output_paths"] == [str(landed)]
    assert body["output_paths"] == [str(landed)]


def test_status_仅产物落地_不靠recoveryPhase_答succeeded(
    app_client: TestClient, tmp_path: Path
) -> None:
    """兜底支（`run_status_route` 的 `or outputs` 半句）：
    `recoveryPhase` 没到 `local_materialization_pending`、产物已落地 ⇒ 仍 `succeeded`。

    上一条带 `recovery_phase="local_materialization_pending"`，只钉得住 `recoveryPhase`
    前半句；摘掉 `or outputs` 半句时上一条仍绿——本条补这一支。
    """
    write_active(tmp_path, [active_record(recovery_phase="cloud_pending")])
    landed = seed_output(tmp_path)
    response = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded"
    assert body["terminal"] is True
    assert body["succeeded_count"] == 1
    assert body["running_count"] == 0
    assert body["completed_count"] == 1
    assert body["runs"][0]["status"] == "succeeded"
    assert body["runs"][0]["output_paths"] == [str(landed)]


def test_status_request带params_两个标记都真(
    app_client: TestClient, tmp_path: Path
) -> None:
    """`has_temporary_inputs`／`requires_workflow_save` 的判据：该 run request 有
    overrides（账本 request 的 `params` 键）⇒ true。"""
    write_active(tmp_path, [active_record(params={"steps": 5})])
    body = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID)).json()
    assert body["has_temporary_inputs"] is True
    assert body["requires_workflow_save"] is True


def test_status_库里有这条_workflow_title出现(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """`workflow_title` 条件键：库里有 ⇒ 带货单 title；没有 ⇒ 不出现。"""
    put_workflow(workflow_dir, "w", manifest={"title": "首尾帧"})
    write_active(tmp_path, [active_record()])
    body = app_client.get(STATUS_URL_TEMPLATE.format(run_id=TASK_ID)).json()
    assert body["workflow_title"] == "首尾帧"


# ══════════════════════════════════════════════════════════════════════
# 二、② edit
# ══════════════════════════════════════════════════════════════════════


def test_edit_恰一闸_0个_400_报文逐字(bare_client: TestClient) -> None:
    """恰一选择器闸：0 个（或 2 个）⇒ 400（码 `INVALID_WORKFLOW_SELECTOR`）。"""
    response = bare_client.post(EDIT_URL, json={})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_SELECTOR",
        "message": "Provide exactly one of workflow_id or source_node_id",
    }


def test_edit_恰一闸_2个_400_报文逐字(bare_client: TestClient) -> None:
    response = bare_client.post(
        EDIT_URL, json={"workflow_id": "w", "source_node_id": "n1", "operations": []}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Provide exactly one of workflow_id or source_node_id"


def test_edit_operations缺失_400_报文逐字(bare_client: TestClient) -> None:
    """`operations` 必填（`_require_edit_operations`），缺键走条数那一格。"""
    response = bare_client.post(EDIT_URL, json={"workflow_id": "w"})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_EDIT",
        "message": "operations must contain from 1 to 100 edits",
    }


def test_edit_operations未知type_400_报文逐字(bare_client: TestClient) -> None:
    """未知 `type` ⇒ 400。"""
    response = bare_client.post(
        EDIT_URL, json={"workflow_id": "w", "operations": [{"type": "nope"}]}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Unsupported workflow edit operation: nope"


def test_edit_input_bindings条数闸_400_报文逐字(bare_client: TestClient) -> None:
    """条数闸（`_require_run_input_bindings`）：`null` 不是 `undefined` ⇒ 也进这一格。"""
    response = bare_client.post(
        EDIT_URL, json={"workflow_id": "w", "operations": [{"type": "nope"}], "input_bindings": None}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "input_bindings must contain from 1 to 100 values"


def test_edit_input_bindings逐条闸_400_报文逐字(bare_client: TestClient) -> None:
    """逐条闸：node_id 空 ⇒ invalid。"""
    response = bare_client.post(
        EDIT_URL,
        json={
            "workflow_id": "w",
            "operations": [{"type": "nope"}],
            "input_bindings": [{"node_id": "", "parameter": "p", "workspace_path": "/x"}],
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "input_bindings[0].node_id is invalid"


def test_edit_input_bindings先于operations判(bare_client: TestClient) -> None:
    """闸的次序：两闸都坏时回 **input_bindings** 那句。"""
    response = bare_client.post(
        EDIT_URL, json={"workflow_id": "w", "operations": "bad", "input_bindings": "bad"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "input_bindings must contain from 1 to 100 values"


def test_edit_workflow_id查无_400_报文逐字(bare_client: TestClient) -> None:
    """查无工作流 ⇒ 400 `workflow does not exist`（不是 404）。"""
    response = bare_client.post(
        EDIT_URL,
        json={"workflow_id": "w", "operations": [{"type": "set_node_parameter", "node_id": "3", "parameter": "steps", "value": 30}]},
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "WORKFLOW_DOES_NOT_EXIST",
        "message": "workflow does not exist",
    }


def test_edit_set_node_parameter_改库(
    bare_client: TestClient, workflow_dir: Path, machine: dict[str, Any]
) -> None:
    """`set_node_parameter` ⇒ `inputs[parameter]`；改完落库内文件（`_write_json_atomically`）。"""
    put_workflow(workflow_dir, "w")
    response = bare_client.post(
        EDIT_URL,
        json={
            "workflow_id": "w",
            "operations": [
                {"type": "set_node_parameter", "node_id": "3", "parameter": "steps", "value": 30}
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == [
        "saved",
        "workflow_id",
        "source_sha256",
        "operations_applied",
        "issues",
    ]
    assert body["saved"] is True
    assert body["workflow_id"] == "w"
    assert body["operations_applied"] == 1
    assert body["issues"] == []
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["3"]["inputs"]["steps"] == 30
    import hashlib

    expected_sha = hashlib.sha256(
        json.dumps(on_disk, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert body["source_sha256"] == expected_sha


def test_edit_sha不符_400_报文逐字(
    bare_client: TestClient, workflow_dir: Path, machine: dict[str, Any]
) -> None:
    """sha＝提交格式本体；不符 ⇒ **一个字节都不写**。"""
    put_workflow(workflow_dir, "w")
    before = (workflow_dir / "w.json").read_bytes()
    response = bare_client.post(
        EDIT_URL,
        json={
            "workflow_id": "w",
            "expected_source_sha256": "0" * 64,
            "operations": [
                {"type": "set_node_parameter", "node_id": "3", "parameter": "steps", "value": 30}
            ],
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "The canvas workflow changed before it could be edited"
    assert (workflow_dir / "w.json").read_bytes() == before


def test_edit_remove_node_清悬空引用(
    bare_client: TestClient, workflow_dir: Path, machine: dict[str, Any]
) -> None:
    """`remove_node` 删节点＋清指向它的悬空引用（补偿动作——没有编译桥可用）。"""
    put_workflow(
        workflow_dir,
        "w",
        api={
            "3": {"class_type": "KSampler", "inputs": {"image": ["1", 0]}},
            "1": {"class_type": "LoadImage", "inputs": {"image": "in.png"}},
        },
    )
    response = bare_client.post(
        EDIT_URL, json={"workflow_id": "w", "operations": [{"type": "remove_node", "node_id": "1"}]}
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert "1" not in on_disk
    assert "image" not in on_disk["3"]["inputs"]


def test_edit_add_connect_disconnect(
    bare_client: TestClient, workflow_dir: Path, machine: dict[str, Any]
) -> None:
    """三个操作一串落：`add_node`（position 收下忽略）→ `connect` 落 `[node_id, slot]`
    引用 → `disconnect` 删引用。`node_ref` 指向同批 `add_node` 的 ref。"""
    put_workflow(workflow_dir, "w")
    response = bare_client.post(
        EDIT_URL,
        json={
            "workflow_id": "w",
            "operations": [
                {
                    "type": "add_node",
                    "ref": "n1",
                    "node_type": "LoadImage",
                    "position": [10.0, 20.0],
                    "parameters": {"image": "in.png"},
                },
                {
                    "type": "connect",
                    "from_node_id": "3",
                    "from_output": 0,
                    "to_node_ref": "n1",
                    "to_input": "image",
                },
            ],
        },
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert on_disk["n1"] == {"class_type": "LoadImage", "inputs": {"image": ["3", 0]}}
    assert "position" not in on_disk["n1"]

    response = bare_client.post(
        EDIT_URL,
        json={"workflow_id": "w", "operations": [{"type": "disconnect", "node_id": "n1", "input": "image"}]},
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "w.json").read_text(encoding="utf-8"))
    assert "image" not in on_disk["n1"]["inputs"]


def test_edit_体检不可用_503_且不落盘(
    bare_client: TestClient, workflow_dir: Path, machine: dict[str, Any]
) -> None:
    """体检不可用 ⇒ 503 `OBJECT_INFO_UNAVAILABLE`；503 ⇒ **一个字节都不写**
    （object_info 在写盘之前取，503 时不落盘）。"""
    put_workflow(workflow_dir, "w")
    before = (workflow_dir / "w.json").read_bytes()
    machine["handler"] = lambda request: httpx.Response(500, text="boom")
    response = bare_client.post(
        EDIT_URL,
        json={
            "workflow_id": "w",
            "operations": [
                {"type": "set_node_parameter", "node_id": "3", "parameter": "steps", "value": 30}
            ],
        },
    )
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "OBJECT_INFO_UNAVAILABLE"
    assert (workflow_dir / "w.json").read_bytes() == before


def test_edit_source_node_id支_改绑定的那份(
    canvas_client: TestClient,
    tmp_path: Path,
    canvas_path: Path,
    workflow_dir: Path,
    machine: dict[str, Any],
) -> None:
    """`_resolve_bound_node` 换钥匙后同样改库内那份（写的是库内文件）。"""
    put_workflow(workflow_dir, "bound")
    seed_canvas(canvas_path, [_comfy_node("node-1", "bound")])
    response = canvas_client.post(
        EDIT_URL,
        json={
            "source_node_id": "node-1",
            "operations": [
                {"type": "set_node_parameter", "node_id": "3", "parameter": "steps", "value": 99}
            ],
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workflow_id"] == "bound"
    assert body["source_node_id"] == "node-1"
    assert body["operations_applied"] == 1
    on_disk = json.loads((workflow_dir / "bound.json").read_text(encoding="utf-8"))
    assert on_disk["3"]["inputs"]["steps"] == 99


def test_edit_source_node_id未绑定_400_报文逐字(
    canvas_client: TestClient, canvas_path: Path
) -> None:
    """未绑定 ⇒ 400（读三格闸）。"""
    seed_canvas(canvas_path, [])
    response = canvas_client.post(
        EDIT_URL,
        json={
            "source_node_id": "node-1",
            "operations": [
                {"type": "set_node_parameter", "node_id": "3", "parameter": "steps", "value": 30}
            ],
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == (
        "The selected canvas node is not bound to a local ComfyUI workflow"
    )


def test_edit_标量body_400(bare_client: TestClient) -> None:
    """body 宽收＋标量 ⇒ 400（`workflow_draft_params._read_body_object`）。"""
    response = bare_client.post(EDIT_URL, content=b"5", headers={"content-type": "application/json"})
    assert response.status_code == 400, response.text


# ══════════════════════════════════════════════════════════════════════
# 三、③ save-node-workflow
# ══════════════════════════════════════════════════════════════════════


def _seed_bound(canvas_path: Path, workflow_dir: Path, workflow_id: str = "bound") -> None:
    put_workflow(workflow_dir, workflow_id)
    seed_canvas(canvas_path, [_comfy_node("node-1", workflow_id)])


def test_save_node_source_node_id必填_400_报文逐字(bare_client: TestClient) -> None:
    """缺 `source_node_id` ⇒ 400。"""
    response = bare_client.post(SAVE_NODE_URL, json={})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_SAVE",
        "message": "缺少 source_node_id",
    }


def test_save_node_mode非法_400_报文逐字(canvas_client: TestClient, tmp_path: Path, workflow_dir: Path) -> None:
    """`mode` 非法 ⇒ 400。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    response = canvas_client.post(SAVE_NODE_URL, json={"source_node_id": "node-1", "mode": "x"})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "mode must be save or save_as"


def test_save_node_save_as缺name_400_报文逐字(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """`save_as` 缺 `name` ⇒ 400。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    response = canvas_client.post(SAVE_NODE_URL, json={"source_node_id": "node-1", "mode": "save_as"})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "mode 为 save_as 时必须提供 name"


def test_save_node_name超200_400_报文逐字(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """长度按 JS `.length`（UTF-16 码元数）。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    response = canvas_client.post(
        SAVE_NODE_URL,
        json={"source_node_id": "node-1", "mode": "save_as", "name": "名" * 201},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "name must be at most 200 characters"


def test_save_node未绑定_400_报文逐字(canvas_client: TestClient, canvas_path: Path) -> None:
    response = canvas_client.post(SAVE_NODE_URL, json={"source_node_id": "node-1"})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == (
        "The selected canvas node is not bound to a local ComfyUI workflow"
    )


def test_save_node_sha不符_400_报文逐字(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """sha 不符 ⇒ 400（saved，不是 edited）。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    response = canvas_client.post(
        SAVE_NODE_URL,
        json={"source_node_id": "node-1", "expected_source_sha256": "0" * 64},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "The canvas workflow changed before it could be saved"


def test_save_node_save_幂等确认_不落盘(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """参数草稿**不落盘**（`src/server/routers/workflow_draft_params.py` 全文零写盘）⇒
    save＝幂等确认——回 `{saved, mode, workflow_id, source_node_id, source_sha256}`，
    盘上一个字节不变。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    before = {p.name: p.read_bytes() for p in sorted(workflow_dir.iterdir())}
    response = canvas_client.post(SAVE_NODE_URL, json={"source_node_id": "node-1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == ["saved", "mode", "workflow_id", "source_node_id", "source_sha256"]
    assert body == {
        "saved": True,
        "mode": "save",
        "workflow_id": "bound",
        "source_node_id": "node-1",
        "source_sha256": body["source_sha256"],
    }
    after = {p.name: p.read_bytes() for p in sorted(workflow_dir.iterdir())}
    assert after == before


def test_save_node_save_as_复制进库(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """save_as＝复制绑定工作流（提交格式）＋新名存库（import 写通道）；
    参数固化＝提交格式本体已带现值。货单跟着复制。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    put_workflow(workflow_dir, "bound", manifest={"title": "母版"})
    response = canvas_client.post(
        SAVE_NODE_URL, json={"source_node_id": "node-1", "mode": "save_as", "name": "副本"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["saved"] is True
    assert body["mode"] == "save_as"
    assert body["workflow_id"] == "副本"
    assert body["source_node_id"] == "node-1"
    new_file = workflow_dir / "副本.json"
    assert new_file.is_file()
    assert json.loads(new_file.read_text(encoding="utf-8")) == _API
    assert (workflow_dir / "副本.manifest.json").is_file()


def test_save_node_save_as_重名_409_报文逐字(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """重名 ⇒ 409；冲突文案里的 `filename` 是**带 .json 的文件名**。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    put_workflow(workflow_dir, "taken")
    response = canvas_client.post(
        SAVE_NODE_URL, json={"source_node_id": "node-1", "mode": "save_as", "name": "taken"}
    )
    assert response.status_code == 409, response.text
    assert response.json() == {
        "code": "workflow_name_conflict",
        "message": 'A workflow named "taken.json" already exists',
    }


def test_save_node_save_as_重名但overwrite_existing_覆盖(
    canvas_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """`overwrite_existing === true` 放行覆盖。"""
    _seed_bound(tmp_path / "canvas.json", workflow_dir)
    put_workflow(workflow_dir, "taken", api={"9": {"class_type": "Empty", "inputs": {}}})
    response = canvas_client.post(
        SAVE_NODE_URL,
        json={
            "source_node_id": "node-1",
            "mode": "save_as",
            "name": "taken",
            "overwrite_existing": True,
        },
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads((workflow_dir / "taken.json").read_text(encoding="utf-8"))
    assert on_disk == _API


# ══════════════════════════════════════════════════════════════════════
# 四、④ save-workflow
# ══════════════════════════════════════════════════════════════════════


def _seed_completed(
    tmp_path: Path,
    workflow_dir: Path,
    *,
    task_id: str = TASK_ID,
    params: Any = None,
    image_paths: Any = None,
    clear_record: bool = False,
) -> Path:
    """种一条「云端成了、产物落地」的现场：账本记录在（或已清）＋ 产物落点在盘上。"""
    put_workflow(workflow_dir, "w")
    if not clear_record:
        write_active(
            tmp_path, [active_record(task_id=task_id, params=params, image_paths=image_paths)]
        )
    return seed_output(tmp_path, task_id)


def test_save_run_查无完成现场_400_报文逐字(app_client: TestClient, tmp_path: Path) -> None:
    """账本里没有这条 ⇒ 400（不是 404）。
    ★ body 用 `overwrite`（`copy` 的 name 闸先于现场查找，别让测试撞错闸）。"""
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_RUN_WORKFLOW_SAVE",
        "message": "Completed ComfyUI run not found for this session and output selection",
    }


def test_save_run_记录在但无产物_也是400(app_client: TestClient, tmp_path: Path) -> None:
    """记录在、产物没落地（云端还没成）⇒ 同一句 400（completed 的判据＝产物落地）。"""
    write_active(tmp_path, [active_record()])
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == (
        "Completed ComfyUI run not found for this session and output selection"
    )


def test_save_run_完成即清账_查无也是400(app_client: TestClient, tmp_path: Path) -> None:
    """成功即清账 ⇒ 完全收口的 run 查无 ⇒ 400（只覆盖账本还留着的那段窗口）。"""
    seed_output(tmp_path)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 400, response.text


def test_save_run_mode非法_400_报文逐字(app_client: TestClient, tmp_path: Path, workflow_dir: Path) -> None:
    """`mode` 非法 ⇒ 400。"""
    _seed_completed(tmp_path, workflow_dir)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "x"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "mode must be copy or overwrite"


def test_save_run_copy缺name_400_报文逐字(app_client: TestClient, tmp_path: Path, workflow_dir: Path) -> None:
    """`copy` 缺 `name` ⇒ 400。"""
    _seed_completed(tmp_path, workflow_dir)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "copy"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "mode 为 copy 时必须提供 name"


def test_save_run_copy_新库带配方sidecar(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """配方快照＝源提交格式（库内当前版）＋固化的 overrides／参数／参考图绑定
    ＋工作流版本号＝source_sha256。★ 货单 `manifest.json` 的解析器**拒收未知键**
    （`src/engines/workflow_library.py` 的 `_reject_unknown_keys`）⇒ 配方节落
    `<库根>/recipes/<id>.json` sidecar（库层 `iterdir` 非递归 ⇒ 看不见）。"""
    landed = _seed_completed(
        tmp_path, workflow_dir, params={"steps": 7}, image_paths=["/refs/a.png"]
    )
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "copy", "name": "存档"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == [
        "saved",
        "mode",
        "source_run_id",
        "source_workflow_id",
        "workflow_id",
    ]
    assert body == {
        "saved": True,
        "mode": "copy",
        "source_run_id": TASK_ID,
        "source_workflow_id": "w",
        "workflow_id": "存档",
    }
    new_file = workflow_dir / "存档.json"
    assert json.loads(new_file.read_text(encoding="utf-8")) == _API
    recipe = json.loads(
        (workflow_dir / "recipes" / "存档.json").read_text(encoding="utf-8")
    )
    assert recipe["source_run_id"] == TASK_ID
    assert recipe["source_workflow_id"] == "w"
    assert recipe["params"] == {"steps": 7}
    assert recipe["reference_image_paths"] == ["/refs/a.png"]
    assert isinstance(recipe["source_sha256"], str) and len(recipe["source_sha256"]) == 64
    assert landed.is_file()


def test_save_run_copy_重名_409_报文逐字(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """重名 ⇒ 409。"""
    _seed_completed(tmp_path, workflow_dir)
    put_workflow(workflow_dir, "taken")
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "copy", "name": "taken"}
    )
    assert response.status_code == 409, response.text
    assert response.json() == {
        "code": "workflow_name_conflict",
        "message": 'A workflow named "taken.json" already exists',
    }


def test_save_run_overwrite_覆盖源工作流(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """overwrite＝覆盖源工作流；回体的 `workflow_id`＝源。配方 sidecar 落源 id 名下。"""
    _seed_completed(tmp_path, workflow_dir, params={"steps": 9})
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workflow_id"] == "w"
    assert body["source_workflow_id"] == "w"
    recipe = json.loads((workflow_dir / "recipes" / "w.json").read_text(encoding="utf-8"))
    assert recipe["params"] == {"steps": 9}


def test_save_run_output_node_id不在图_400(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """`output_node_id` 收下校验存在性（无 receipts ⇒ 恒按 run 记录选现场；
    这一格的报文由本边界定）。"""
    _seed_completed(tmp_path, workflow_dir)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID),
        json={"mode": "overwrite", "output_node_id": "nope"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "ComfyUI node nope is not editable"


def test_save_run_终态历史_succeeded_清账后_copy成功(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """成功收口即清账（在途查无）；终态历史那条 succeeded 记录顶上 ⇒ copy 照常 200，
    配方 sidecar 各项同「在途记录」那一路。"""
    put_workflow(workflow_dir, "w")
    write_history(
        tmp_path,
        [history_record(params={"steps": 7}, image_paths=["/refs/a.png"])],
    )
    landed = seed_output(tmp_path)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "copy", "name": "存档"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert list(body.keys()) == [
        "saved",
        "mode",
        "source_run_id",
        "source_workflow_id",
        "workflow_id",
    ]
    assert body == {
        "saved": True,
        "mode": "copy",
        "source_run_id": TASK_ID,
        "source_workflow_id": "w",
        "workflow_id": "存档",
    }
    new_file = workflow_dir / "存档.json"
    assert json.loads(new_file.read_text(encoding="utf-8")) == _API
    recipe = json.loads(
        (workflow_dir / "recipes" / "存档.json").read_text(encoding="utf-8")
    )
    assert recipe["source_run_id"] == TASK_ID
    assert recipe["source_workflow_id"] == "w"
    assert recipe["params"] == {"steps": 7}
    assert recipe["reference_image_paths"] == ["/refs/a.png"]
    assert isinstance(recipe["source_sha256"], str) and len(recipe["source_sha256"]) == 64
    assert landed.is_file()


def test_save_run_终态历史_succeeded_清账后_overwrite成功(
    app_client: TestClient, tmp_path: Path, workflow_dir: Path
) -> None:
    """同上（终态历史回退），overwrite ⇒ 200 覆盖源工作流（`workflow_id`＝源 id）。"""
    put_workflow(workflow_dir, "w")
    write_history(tmp_path, [history_record(params={"steps": 9})])
    seed_output(tmp_path)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workflow_id"] == "w"
    assert body["source_workflow_id"] == "w"
    assert json.loads((workflow_dir / "w.json").read_text(encoding="utf-8")) == _API
    recipe = json.loads((workflow_dir / "recipes" / "w.json").read_text(encoding="utf-8"))
    assert recipe["params"] == {"steps": 9}


def test_save_run_终态历史_succeeded_但无产物_仍是400(
    app_client: TestClient, tmp_path: Path
) -> None:
    """终态历史 succeeded 但盘上无产物 ⇒ 「Completed」仍以产物落地为准 ⇒ 400 原句。"""
    write_history(tmp_path, [history_record()])
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_RUN_WORKFLOW_SAVE",
        "message": "Completed ComfyUI run not found for this session and output selection",
    }


def test_save_run_终态历史_failed_不算完成_400(
    app_client: TestClient, tmp_path: Path
) -> None:
    """失败终态不算 Completed（只认 `terminalStatus == succeeded`）⇒ 产物在也 400 原句。"""
    write_history(tmp_path, [history_record(terminal_status="failed")])
    seed_output(tmp_path)
    response = app_client.post(
        RUN_SAVE_URL_TEMPLATE.format(run_id=TASK_ID), json={"mode": "overwrite"}
    )
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_RUN_WORKFLOW_SAVE",
        "message": "Completed ComfyUI run not found for this session and output selection",
    }

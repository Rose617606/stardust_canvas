r"""参数草稿口的路由契约（被测件：`src/server/routers/workflow_draft_params.py`）。

| 路由 | 状态码 | 实现处 |
|---|---|---|
| `POST /api/comfyui/workflows/draft-parameters` | **200** / 400 / 404 / 503 / 500 | `draft_parameters_route`（路径 `DRAFT_PARAMETERS_PATH`、成功码 `SUCCESS_STATUS_CODE`） |

## 期望值从哪来

每条期望都能在实现处复查：

- **外层键与键序**：`draft_parameters_route` 的 `body` 组装——`workflow_id`、
  `workflow_title`、条件键 `source_node_id`（只 `source_node_id` 支出现）、
  `source_sha256`、`draft_parameters`；降级时末位多一格 `object_info_stale`
  （`KEY_OBJECT_INFO_STALE`，只在该出现时出现）。
- **`workflow_title`**：`_display_name_for` 取显示覆盖，缺了退回 `WorkflowLibrary`
  摘要里的显示名。
- **`source_sha256`**：`_source_sha256`——对提交格式 `api` 做紧凑 JSON 序列化后取
  sha256，64 位小写 hex。
- **清单每项**：`_draft_item` 的键序
  `node_id, parameter, label, control, value, values?, min?, max?, step?, integer?, media_kind?`。
- **`control` 六档**：`_draft_control` 的判定链（`media → enum → boolean → number →
  textarea → text`）；`textarea` 的末档正则是 `PROMPT_PARAMETER_PATTERN`。
- **`label`**：`_draft_label`——`options.label` 优先（缺键或 `null` 才用 `display_name`），
  `trim_text` 后非空才用，否则退参数名。
- **`min`/`max`/`step`**：`_finite_option`——是有限数才带；超界整数（`math.isfinite`
  抛 `OverflowError`）与裸 `NaN` 一样省略该格、整请求照答。
- **`values`**：`_draft_parameter_enum_values`——数组型定义取其中字符串元素；否则取
  `options` 里的字符串或对象的 `key`；两处都截到 `ENUM_VALUES_MAX`（500）个。
- **`integer`**：`_draft_item`——输入类型恰是 `INT` 才带，恒 `true`，没有 `false` 那一格。
- **`media_kind`**：`_draft_parameter_media_kind`（上传标优先）＋ `_comfy_input_media_kind`
  （节点类型属别 ＋ 参数名白名单）。
- **跳过三格**：参数名恰是 `UPLOAD_PARAMETER_NAME`（`"upload"`）跳过；值不是
  `null`/字符串/数/布尔的不进草稿（对象、数组一律不进）；`inputs` 不是对象整节点跳过。
- **「恰一个」闸**：`EXACTLY_ONE_CODE` / `EXACTLY_ONE_MESSAGE`——0 个与 2 个同一格 400，
  非字符串/全空白都算「没给」（`_body_text`，空白集走 `trim_text`）。
- **404 的码与句**：`src/server/routers/comfyui_workflows.py` 的 `_not_found`
  （`{code:"WORKFLOW_NOT_FOUND", message:"工作流不存在"}`），与详情路由同码同文。

## 与本仓其它路由对齐的几格

1. **`source_node_id` 支**：`_resolve_bound_node` 读三格闸解出节点绑的工作流，闸不过
   400（码 `INVALID_SOURCE_NODE`，消息是闸里抛的那一句）；不写
   `comfyui.workflow-draft.v1` 槽（本仓没有 pluginStorage）；
2. **说明书来自缓存**：`build_object_info_store().read()` 读缓存，缓存读不动才向执行机拉取；
3. **库层判「工作流不存在」走 `_not_found`** ⇒ **404 `WORKFLOW_NOT_FOUND`**，不向调用方
   抛 500；
4. **错误体是 `{code, message}`**（全仓约定，`src/server/http_errors.py` 的 `error_response`）。

## 夹具不替被测撑腰

`client` 只做两件事：建一个**空壳 app**、把被测那个 router 对象挂上去（同形夹具见
`tests/server/test_comfyui_workflows_routes.py` 的 `client`）。**没有**假库、**没有**替被测
判过的入参。

唯一被替换的是**网络那一跳**：`machine` 夹具用 `httpx.MockTransport` 当假执行机
（测试全部 mock，不发真请求），把它装进被测路由的接缝 `build_object_info_store`
（路由模块自己导出的那个工厂）。除此之外整条路由——闸、库读盘、装配、出网体——都是真件。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engines.comfyui_client import ComfyUIClient
from engines.object_info_store import CACHE_FILE_NAME, STARDUST_DIR_NAME, ObjectInfoStore
from server.routers import workflow_draft_params
from server.routers.workflow_draft_params import (
    router as workflow_draft_params_router,
)

# ── 路径：**字面量**，不从被测模块 import —— 断的才是对外契约 ─────────────
#
# ★ 期望值一律**写死**，从被测模块 import 常量就等于"常量写错时测试跟着它走"。
# 被测模块那个常量由 `test_路径常量就是那个字面量` 单独钉。
#
# 完整路径由前缀 `/api/comfyui` 与资源段 `workflows/draft-parameters` 拼成，
# 资源段不带前导斜杠。
DRAFT_URL = "/api/comfyui/workflows/draft-parameters"

WORKFLOW_DIR_ENV_VAR = "COMFYUI_WORKFLOW_DIR"
WORKSPACE_DIR_ENV_VAR = "COMFYUI_WORKSPACE_DIR"
WORKFLOW_DIR_NAME = "comfyui-workflows"

# ── 两份语料 ────────────────────────────────────────────────────────────

# 假执行机的**说明书**：覆盖 control 六档 ＋ 十一个键的每一种。
OBJECT_INFO: dict[str, Any] = {
    "KSampler": {
        "input": {
            "required": {
                "seed": [
                    "INT",
                    {"default": 0, "min": 0, "max": 100, "step": 1, "label": "随机种子"},
                ],
                "cfg": ["FLOAT", {"default": 8.0, "min": 0.0, "max": 30.0, "step": 0.5}],
                "sampler_name": [["euler", "dpmpp_2m"], {"default": "euler"}],
                "positive_prompt": ["STRING", {"default": "", "multiline": True}],
                "negative_prompt": ["STRING", {"default": ""}],
                "filename_prefix": ["STRING", {"default": "ComfyUI"}],
            },
            "optional": {"add_noise": ["BOOLEAN", {"default": True}]},
        }
    },
    "LoadImage": {
        "input": {
            "required": {
                # ★ 一个能把**十一个键**同时凑齐的参数：`INT`（⇒ `integer:true`）
                # ＋ 选项表（⇒ `values`）＋ `min/max/step` ＋ 节点类型含 `loadimage`
                # 且参数名在 `MEDIA_INPUT_NAMES.image` 里（⇒ `media_kind`）。四格互不排斥。
                "image": [
                    "INT",
                    {
                        "options": ["1", "2"],
                        "min": 0,
                        "max": 9,
                        "step": 1,
                        "label": "图片",
                        "image_upload": True,
                    },
                ]
            }
        }
    },
}

# 一份**提交格式**本体（顶层键是节点 id、每节点带非空 `class_type`——库层那道闸）。
API: dict[str, Any] = {
    "3": {
        "class_type": "KSampler",
        "inputs": {
            "seed": 12345,
            "cfg": 7.5,
            "sampler_name": "euler",
            "positive_prompt": "一只猫",
            "negative_prompt": "模糊",
            "filename_prefix": "ComfyUI",
            "add_noise": True,
        },
    },
    "4": {"class_type": "LoadImage", "inputs": {"image": 3}},
}


# ── 夹具 ────────────────────────────────────────────────────────────────


@pytest.fixture
def workflow_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作流目录走 env（`COMFYUI_WORKFLOW_DIR`，被测件自己的目录兜底之一）。"""
    root = tmp_path / WORKFLOW_DIR_NAME
    root.mkdir()
    monkeypatch.setenv(WORKFLOW_DIR_ENV_VAR, str(root))
    return root


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """工作区（缓存落点 `<工作区>/.stardust/`）走 env——同样是被测件自己的三级兜底。"""
    root = tmp_path / "ws"
    root.mkdir()
    monkeypatch.setenv(WORKSPACE_DIR_ENV_VAR, str(root))
    return root


# 显示覆盖文件的**目录与文件名**——字面量；`STARDUST_PLUGIN_DATA_DIR` 是插件数据目录的
# env 旋钮（`src/server/routers/comfyui_workflows.py` 的 `_plugin_data_dir` 读它），
# 被测路由每次请求现算路径。
PLUGIN_DATA_ENV_VAR = "STARDUST_PLUGIN_DATA_DIR"
WORKFLOW_METADATA_FILE_NAME = "workflow-metadata.json"
AGENT_ACCESS_FILE_NAME = "agent-workflow-access.json"


@pytest.fixture(autouse=True)
def plugin_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """插件数据目录指向 `tmp_path`——**本文件全部用例自动生效**。

    ★ Why autouse：本路由现在**每次都读显示覆盖**（`draft_parameters_route` 调
    `read_workflow_display_metadata`）。不隔开的话它读的是**宿主机上真实的**
    `~/.stardust/plugin-data/comfyui/`——同一份代码在别人机器上会给另一种结果，而且不隔开
    还不报错，只是读数悄悄变（同形处置见 `tests/server/test_comfyui_workflows_routes.py`
    的 `hub_data_dir`：走 env 旋钮、不动被测件）。
    """
    root = tmp_path / "plugin-data"
    monkeypatch.setenv(PLUGIN_DATA_ENV_VAR, str(root))
    return root / "comfyui"


@pytest.fixture
def machine(monkeypatch: pytest.MonkeyPatch, workspace: Path):
    """假执行机 ＋ 把它装进路由的接缝。回话由用例改 `answer["handler"]`。"""
    requests: list[httpx.Request] = []
    answer: dict[str, Callable[[httpx.Request], httpx.Response]] = {
        "handler": lambda request: httpx.Response(200, json=OBJECT_INFO),
    }
    opened: list[httpx.AsyncClient] = []

    def _factory() -> ObjectInfoStore:
        def _recording(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return answer["handler"](request)

        http = httpx.AsyncClient(transport=httpx.MockTransport(_recording))
        opened.append(http)
        return ObjectInfoStore(client=ComfyUIClient(http=http))

    monkeypatch.setattr(workflow_draft_params, "build_object_info_store", _factory)
    yield answer, requests
    for http in opened:
        asyncio.run(http.aclose())


@pytest.fixture
def client() -> Iterator[TestClient]:
    """裸 `FastAPI()` ＋ 被测模块那个真 router（接线归接线包，本件不许碰 `app.py`）。"""
    app = FastAPI()
    app.include_router(workflow_draft_params_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _put(dir_path: Path, name: str, payload: Any, *, raw: str | None = None) -> None:
    if raw is not None:
        (dir_path / name).write_text(raw, encoding="utf-8")
        return
    (dir_path / name).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _workflow(
    dir_path: Path,
    workflow_id: str = "w",
    *,
    api: Any = None,
    manifest: Any = None,
) -> None:
    _put(dir_path, f"{workflow_id}.json", API if api is None else api)
    if manifest is not None:
        _put(dir_path, f"{workflow_id}.manifest.json", manifest)


def _post(client: TestClient, body: Any) -> Any:
    return client.post(DRAFT_URL, json=body)


def _seed_cache(
    workspace: Path,
    object_info: Any = None,
    *,
    stale: bool = False,
    raw: str | None = None,
) -> None:
    """**旁路铺法**：直接把一份缓存写进 `<工作区>/.stardust/`（不调被测件的写口）。

    Why 铺盘而不是给路由塞参数：工作区与工作流目录一样是从 env 读的（被测件自己的三级
    兜底），而这张缓存扮演的是"上一轮留下的盘面"——拿它当输入，被测件那一整条读策略
    （读得动就读、读不动就现拉、拉不到就看有没有旧的）才是真跑，不是被夹具替掉。

    `raw` 是"**读不动的那一份**"（坏 JSON 之类）：它逼出"现拉"那条路。
    """
    target = workspace / STARDUST_DIR_NAME / CACHE_FILE_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    if raw is not None:
        target.write_text(raw, encoding="utf-8")
        return
    target.write_text(
        json.dumps(
            {
                "version": 1,
                "fetched_at": "2020-01-01T00:00:00+00:00",
                "stale": stale,
                "object_info": OBJECT_INFO if object_info is None else object_info,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _draft(client: TestClient, body: Any = None) -> dict[str, Any]:
    """发一发、断 200、把体交出来（省掉每条用例三行同样的断言）。"""
    response = _post(client, {"workflow_id": "w"} if body is None else body)
    assert response.status_code == 200, response.text
    return response.json()


def _write_override(dir_path: Path, workflow_id: str, display_name: str) -> None:
    """旁路铺一份显示覆盖（`{id: {displayName, shortDesc}}` 两条都要是字符串才被 `read_workflow_display_metadata` 收）。"""
    target = dir_path / WORKFLOW_METADATA_FILE_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {workflow_id: {"displayName": display_name, "shortDesc": "覆盖说明"}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def _write_agent_list(dir_path: Path, payload: Any) -> None:
    """按**生产路径的形状**写可见性名单（`<pluginDataDir>/comfyui/agent-workflow-access.json`）。"""
    target = dir_path / AGENT_ACCESS_FILE_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )


def _disable_agent(dir_path: Path, workflow_id: str) -> None:
    _write_agent_list(dir_path, {"disabled_workflow_ids": [workflow_id]})


def _bound_node(node_id: str, workflow_id: str, **extra: Any) -> dict[str, Any]:
    """一个绑了 comfyui 工作流的 `file` 节点（三格闸全过那一格）。"""
    data: dict[str, Any] = {"pluginId": "comfyui", "currentWorkflowId": workflow_id}
    data.update(extra)
    return {
        "id": node_id,
        "type": "file",
        "positions": {"freeform": {"x": 0.0, "y": 0.0}},
        "size": {"width": 820, "height": 480},
        "data": data,
    }


def _attach_canvas(client: TestClient, tmp_path: Path, nodes: list[dict[str, Any]]) -> None:
    """给这条用例那个**裸 app** 挂一个真 `Canvas`——`source_node_id` 支要读画布。

    Why 单列一个助手而不是改 `client` 夹具：那个夹具刻意**不挂画布**（模块头：这条路
    只读工作流库）。画布是这一支**新引入**的依赖，所以只给用它的用例挂，别的用例照旧
    证明"不碰画布"（同形助手见 `tests/server/test_comfyui_workflows_routes.py` 的
    `_attach_canvas`）。
    """
    from canvas.service import Canvas  # 本节专用，别进文件顶部
    from canvas.vault_store import VaultStore

    VaultStore.open(tmp_path).close()
    canvas_path = tmp_path / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {"version": 1, "mode": "freeform", "nodes": nodes, "edges": []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    client.app.state.canvas_service = Canvas(canvas_path)


def _items(body: dict[str, Any]) -> list[dict[str, Any]]:
    return body["draft_parameters"]


def _item(body: dict[str, Any], parameter: str, *, node_id: str | None = None) -> dict[str, Any]:
    for item in _items(body):
        if item["parameter"] == parameter and (node_id is None or item["node_id"] == node_id):
            return item
    raise AssertionError(f"没找到参数 {parameter!r}：{_items(body)!r}")


# ══════════════════════════════════════════════════════════════════════
# 一、路径与成功面
# ══════════════════════════════════════════════════════════════════════


def test_路径常量就是那个字面量() -> None:
    assert workflow_draft_params.DRAFT_PARAMETERS_PATH == DRAFT_URL


def test_成功恒_200_外层键与键序(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """外层**四键**与键序按 `draft_parameters_route` 的回体组装：`source_node_id` 是条件键，
    本件只做 `workflow_id` 支 ⇒ 恒不出现；新鲜缓存下**也不带** `object_info_stale`
    （那是本件自加的降级标，只在该出现时出现）。"""
    _workflow(workflow_dir)
    body = _draft(client)
    assert list(body.keys()) == [
        "workflow_id",
        "workflow_title",
        "source_sha256",
        "draft_parameters",
    ], body
    assert body["workflow_id"] == "w"
    assert body["workflow_title"] == "w"  # 没货单 ⇒ 显示名退回 id（库层判据）
    assert body["source_sha256"] == hashlib.sha256(
        json.dumps(API, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert isinstance(body["draft_parameters"], list) and body["draft_parameters"]


def test_货单_title_当显示名(client: TestClient, workflow_dir: Path, machine) -> None:
    _workflow(workflow_dir, manifest={"title": "文生图配方", "params": {}})
    assert _draft(client)["workflow_title"] == "文生图配方"


def test_显示覆盖优先于货单标题(
    client: TestClient, workflow_dir: Path, machine, plugin_data_dir: Path
) -> None:
    """`workflow_title` 取**显示覆盖**、缺了才退回货单（`_display_name_for`，与详情路由同一条）。

    ★ 两格互为对照（同一份货单、只差覆盖文件在不在）——覆盖文件里有的 id 必须以覆盖为准。
    """
    _workflow(workflow_dir, manifest={"title": "文生图配方", "params": {}})
    assert _draft(client)["workflow_title"] == "文生图配方"  # 没有覆盖 ⇒ 货单

    _write_override(plugin_data_dir, "w", "改过的名")
    assert _draft(client)["workflow_title"] == "改过的名"


def test_没给_body_不认识_的键一律忽略(client: TestClient, workflow_dir: Path, machine) -> None:
    """body 裸收、不做 DTO 校验（`_read_body_object`）⇒ 多余键不读、不报错。"""
    _workflow(workflow_dir)
    assert _post(
        client,
        {"workflow_id": "w", "count": 3, "overrides": {"x": 1}, "repair_operations": []},
    ).status_code == 200


# ══════════════════════════════════════════════════════════════════════
# 二、恰一个闸（`draft_parameters_route` 的计数判据）
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"workflow_id": "w", "source_node_id": "n"},  # 两个都给
        {"workflow_id": 123},  # 非字符串 ⇒ 当「没给」
        {"workflow_id": None},
        {"workflow_id": {"a": 1}},
        {"workflow_id": ["w"]},
        {"workflow_id": True},
        {"workflow_id": ""},  # 空串
        {"workflow_id": "   "},  # 全空白 ⇒ trim 后为空
        {"workflow_id": "﻿"},  # ★ JS 的 trim 认 U+FEFF、Python 的 strip 不认
    ],
)
def test_不是恰一个就_400_消息逐字(
    client: TestClient, workflow_dir: Path, machine, body: dict[str, Any]
) -> None:
    """「0 个」与「2 个」**同一格**；消息文本取自 `EXACTLY_ONE_MESSAGE`。

    ★ 倒数第二条是**空白集**那一格：JS 的 `trim` 认 U+FEFF 而 `str.strip()` 不认
    （`src/canvas/prune.py` 的 `trim_text` 就是为这一族建的）。判据写成 `strip` 它就会
    变成一个真 id 去查盘（404），这一条当场红。
    """
    response = _post(client, body)
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_SELECTOR",
        "message": "Provide exactly one of workflow_id or source_node_id",
    }


def test_U0085_不是_JS_的空白_所以它是一个真_id(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """★ **反向**那一格：JS 的 `trim` **不**认 U+0085（`trim_text` 那张双向差集表）。

    它因此过得了「恰一个」闸、一路走到查盘 ⇒ 404。判据若写成 `str.strip()`，
    U+0085 会被削成空串 ⇒ 400，这一条当场红（而上面那条 U+FEFF 也跟着红）。
    """
    response = _post(client, {"workflow_id": "\u0085"})
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


@pytest.mark.parametrize("body", [5, "w", [1, 2], None])
def test_body_不是对象也落那一格(
    client: TestClient, workflow_dir: Path, machine, body: Any
) -> None:
    """非对象取不到键（`_read_body_object` 回空表）⇒ 两个都算「没给」⇒ 400（不是 422）。"""
    response = _post(client, body)
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Provide exactly one of workflow_id or source_node_id"


def test_body_根本不是_JSON_也落同一格(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    response = client.post(
        DRAFT_URL, content=b"{not json", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Provide exactly one of workflow_id or source_node_id"


# ══════════════════════════════════════════════════════════════════════
# 三、`source_node_id` 支
#
# 与 `preflight_route` **同一支**：`_resolve_bound_node` 读三格闸解出节点绑的工作流，
# `workflow_id` 换成它。
# ══════════════════════════════════════════════════════════════════════


def test_source_node_id_支_回体多那一格(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path
) -> None:
    """三格闸解出绑定工作流；回体多出条件键 `source_node_id`（就在 `workflow_title` 之后）。

    键序按 `draft_parameters_route` 的组装序；`draft_parameters` 仍按**节点绑的
    那条工作流**装配（节点值取自同一个 `workflow.api`）。
    """
    _workflow(workflow_dir)
    _attach_canvas(client, tmp_path, [_bound_node("n1", "w")])

    body = _draft(client, {"source_node_id": "n1"})
    assert list(body.keys()) == [
        "workflow_id",
        "workflow_title",
        "source_node_id",
        "source_sha256",
        "draft_parameters",
    ], body
    assert body["workflow_id"] == "w"
    assert body["source_node_id"] == "n1"
    assert body["source_sha256"] == hashlib.sha256(
        json.dumps(API, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    assert _item(body, "seed")["value"] == 12345


def test_source_node_id_支_标题也走显示覆盖(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path, plugin_data_dir: Path
) -> None:
    """那一支的 `workflow_id` 换成节点绑的那个之后，覆盖照**解析出来的 id** 查。"""
    _workflow(workflow_dir, manifest={"title": "货单名", "params": {}})
    _attach_canvas(client, tmp_path, [_bound_node("n1", "w")])
    _write_override(plugin_data_dir, "w", "覆盖名")

    assert _draft(client, {"source_node_id": "n1"})["workflow_title"] == "覆盖名"


def test_source_node_id_支_节点没绑_回_400_那一句(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path
) -> None:
    """三格闸不过 ⇒ 400 ＋ 闸里那一句消息（与 `preflight_route` 同一句、同一个闸）。

    码用本路由自己的（`INVALID_SOURCE_NODE`）——同族路由各用各的错误码；
    消息那一句是 `_resolve_bound_node` 抛的，本路由一个字都不另写。
    """
    _workflow(workflow_dir)
    _attach_canvas(client, tmp_path, [{"id": "n1", "type": "file", "data": {}}])

    response = _post(client, {"source_node_id": "n1"})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_SOURCE_NODE",
        "message": "The selected canvas node is not bound to a local ComfyUI workflow",
    }


def test_source_node_id_支_绑的那条不在库里是_404(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path
) -> None:
    """闸过了解出 id，但库里没有那条 ⇒ 与本路由 `workflow_id` 支同码同文（404）。"""
    _workflow(workflow_dir)
    _attach_canvas(client, tmp_path, [_bound_node("n1", "missing")])

    response = _post(client, {"source_node_id": "n1"})
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


def test_source_node_id_空白当没给(client: TestClient, machine) -> None:
    """`{"source_node_id": " "}` 经 `trim_text` 后是空串 ⇒ 与「没给」同一格（400 恰一个闸）。

    判据写成 `in body` 或 `is not None` 的，这一条当场红。
    """
    response = _post(client, {"source_node_id": " "})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_WORKFLOW_SELECTOR",
        "message": "Provide exactly one of workflow_id or source_node_id",
    }


# ══════════════════════════════════════════════════════════════════════
# 四、agent 可见性门
#
# 只 `workflow_id` 支查（`draft_parameters_route` 的 `not source_node_id and …`）；
# 名单读不了 ⇒ 整支拒（`_agent_enabled_for` 对 `None` 回假）。
# ══════════════════════════════════════════════════════════════════════


def test_agent_门_不在名单里照常_在名单里_400_报文逐字(
    client: TestClient, workflow_dir: Path, machine, plugin_data_dir: Path
) -> None:
    """两格**互为对照**（同一份库、只差名单文件）：名单不在 ⇒ 照常 200；`w` 在名单里 ⇒ 400。

    报文取自 `NOT_AGENT_ENABLED_MESSAGE`（`preflight_route` 用同一串）——两层判据一起钉：状态码 ＋ 体。
    """
    _workflow(workflow_dir)
    assert _draft(client)["workflow_id"] == "w"  # 名单文件不在 ⇒ 空集 ⇒ 照常

    _disable_agent(plugin_data_dir, "w")
    response = _post(client, {"workflow_id": "w"})
    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "WORKFLOW_NOT_AGENT_ENABLED",
        "message": "Workflow is not enabled for Agent use",
    }


def test_agent_门_名单读不了整支拒(
    client: TestClient, workflow_dir: Path, machine, plugin_data_dir: Path
) -> None:
    """坏名单 ⇒ 读口回 `None` ⇒ `_agent_enabled_for` 回假。"""
    _workflow(workflow_dir)
    _write_agent_list(plugin_data_dir, "{not json")

    response = _post(client, {"workflow_id": "w"})
    assert response.status_code == 400, response.text
    assert response.json()["message"] == "Workflow is not enabled for Agent use"


def test_agent_门_source_node_id_支不查(
    client: TestClient, workflow_dir: Path, machine, tmp_path: Path, plugin_data_dir: Path
) -> None:
    """★ 分支那一格：`not source_node_id and …` ⇒ 走 `source_node_id` 时**不查名单**。

    节点上的绑定等于"人已经把它摆上画布了"。把这一格写成
    "两支都查"或"两支都不查"，本条与上一条**必有一红**。
    """
    _workflow(workflow_dir)
    _attach_canvas(client, tmp_path, [_bound_node("n1", "w")])
    _disable_agent(plugin_data_dir, "w")

    rejected = _post(client, {"workflow_id": "w"})
    assert rejected.status_code == 400, rejected.text

    accepted = _post(client, {"source_node_id": "n1"})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["source_node_id"] == "n1"


# ══════════════════════════════════════════════════════════════════════
# 五、失败面：404 / 500 / 503
# ══════════════════════════════════════════════════════════════════════


def test_工作流不在是_404_与_A1_同码同文(
    client: TestClient, workflow_dir: Path, machine
) -> None:
    """★ 库自己列出的 id 集合里没有 ⇒ 404（`_not_found`），与详情路由**同码同文**。"""
    response = _post(client, {"workflow_id": "nope"})
    assert response.status_code == 404, response.text
    assert response.json() == {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}


def test_库层坏了是_500_INTERNAL_ERROR(client: TestClient, workflow_dir: Path, machine) -> None:
    _put(workflow_dir, "w.json", None, raw="{ 坏 JSON")
    response = _post(client, {"workflow_id": "w"})
    assert response.status_code == 500, response.text
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_无缓存又拉不到是_503(client: TestClient, workflow_dir: Path, machine) -> None:
    answer, requests = machine
    answer["handler"] = lambda request: httpx.Response(503, json={"error": "down"})
    _workflow(workflow_dir)
    response = _post(client, {"workflow_id": "w"})
    assert response.status_code == 503, response.text
    body = response.json()
    assert body["code"] == "OBJECT_INFO_UNAVAILABLE"
    assert body["message"]
    assert len(requests) == 1, requests


def test_盘上那份标了过期_照常_200_并带过期标_且零请求(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """盘上那份记录带着"上次没刷新成功"的标 ⇒ 响应照答、把标挂上。

    ★ 这条钉两件事：`ObjectInfoStore.read()` 读得动就**一个请求都不发**（`requests == []`，
    handler 一旦被调到就会留下记录）；标随记录原样带出（`object_info_stale: true`）。
    （"拉不到 ⇒ 降级"那条路**不在本路由**上，见 `test_缓存读不动又拉不到_真发那一发_503`
    与 `tests/engines/test_object_info_store.py` 的
    `test_态三_拉不到但有旧缓存就降级并标过期`。）
    """
    _seed_cache(workspace, stale=True)
    _workflow(workflow_dir)
    _answer, requests = machine
    body = _draft(client)
    assert requests == [], requests
    assert body["object_info_stale"] is True
    assert list(body.keys()) == [
        "workflow_id",
        "workflow_title",
        "source_sha256",
        "draft_parameters",
        "object_info_stale",
    ], body


def test_缓存读不动又拉不到_真发那一发_503(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """**本路由上真能发生的拉取失败**：缓存读不动（坏 JSON）⇒ 现场拉 ⇒ 拉不到 ⇒ 503。

    ★ 与上一条互为对照：那一条一条请求都不发，这一条**恰好发一发**（断言 `requests` 长度）。
    """
    answer, requests = machine
    answer["handler"] = lambda request: httpx.Response(503, json={"error": "down"})
    _seed_cache(workspace, raw="not json at all")
    _workflow(workflow_dir)
    response = _post(client, {"workflow_id": "w"})
    assert response.status_code == 503, response.text
    assert response.json()["code"] == "OBJECT_INFO_UNAVAILABLE"
    assert len(requests) == 1, requests


# ══════════════════════════════════════════════════════════════════════
# 五、说明书缺节点 ⇒ 该节点退化 ＋ 挂标，但不炸整张
# ══════════════════════════════════════════════════════════════════════


def test_说明书里没有的节点照出条目并挂标(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    _seed_cache(workspace, object_info={"KSampler": OBJECT_INFO["KSampler"]})
    _workflow(workflow_dir)
    body = _draft(client)
    assert body["object_info_stale"] is True

    # ★ 退化**不等于无条件 `text`**：`_draft_control` 那六档里有几档**不看说明书**
    # （`media` 看节点类型属别 ＋ 参数名白名单、`boolean` 看值本身、`number` 看值本身），
    # 说明书缺了这一格也不影响它们。
    image = _item(body, "image", node_id="4")
    assert image["control"] == "media"
    assert image["media_kind"] == "image"
    assert "values" not in image and "min" not in image and "integer" not in image

    # KSampler 那一份说明书在 ⇒ 它照常
    seed = _item(body, "seed")
    assert seed["control"] == "number" and seed["min"] == 0


# ══════════════════════════════════════════════════════════════════════
# 六、清单每项的字段（键与键序、六档 control、取值来源）
# ══════════════════════════════════════════════════════════════════════


def test_十一个键在同一项上凑齐(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`image` 那一项把十一个键**全部**占上（`_draft_item` 的逐格组装）。"""
    _seed_cache(workspace)
    _workflow(workflow_dir)
    item = _item(_draft(client), "image", node_id="4")
    assert list(item.keys()) == [
        "node_id",
        "parameter",
        "label",
        "control",
        "value",
        "values",
        "min",
        "max",
        "step",
        "integer",
        "media_kind",
    ], item
    assert item == {
        "node_id": "4",
        "parameter": "image",
        "label": "图片",
        "control": "media",
        "value": 3,
        "values": ["1", "2"],
        "min": 0,
        "max": 9,
        "step": 1,
        "integer": True,
        "media_kind": "image",
    }


def test_控制档六档各一格(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    _seed_cache(workspace)
    _workflow(workflow_dir)
    body = _draft(client)
    controls = {item["parameter"]: item["control"] for item in _items(body)}
    assert controls == {
        "seed": "number",
        "cfg": "number",
        "sampler_name": "enum",
        "positive_prompt": "textarea",  # 靠 `multiline` 那一支
        "negative_prompt": "textarea",  # ★ 靠参数名正则那一支（`PROMPT_PARAMETER_PATTERN` 末档）
        "filename_prefix": "text",
        "add_noise": "boolean",
        "image": "media",
    }, controls


def test_值就是提交格式里的现值(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`value` 那一格＝提交格式 `inputs` 的现值（`collect_draft_parameters` 的取值来源）。"""
    _seed_cache(workspace)
    _workflow(workflow_dir)
    body = _draft(client)
    assert _item(body, "seed")["value"] == 12345
    assert _item(body, "cfg")["value"] == 7.5
    assert _item(body, "sampler_name")["value"] == "euler"
    assert _item(body, "positive_prompt")["value"] == "一只猫"
    assert _item(body, "add_noise")["value"] is True


def test_null_值留住_非标量不进草稿(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`collect_draft_parameters` 的两道跳过：`null` 留住（它是合法的可编辑值），
    数组（连线）与对象一律不进草稿；`upload` 这个参数名整格跳过。"""
    _seed_cache(workspace)
    _workflow(
        workflow_dir,
        api={
            "3": {
                "class_type": "KSampler",
                "inputs": {
                    "seed": None,
                    "cfg": ["4", 0],  # 连线：数组
                    "sampler_name": {"nested": True},  # 对象
                    "upload": "x",  # 参数名恰是 upload
                },
            }
        },
    )
    body = _draft(client)
    items = _items(body)
    assert [item["parameter"] for item in items] == ["seed"], items
    assert items[0]["value"] is None


def test_节点顺序与输入顺序都照文件里的键序(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """按提交格式的键序遍历（`collect_draft_parameters` 的 `api.items()`）。

    ★ 特意用 `"10"` 在 `"2"` 前面：**不许**排成字符串序或数值序。
    """
    _seed_cache(workspace)
    _workflow(
        workflow_dir,
        api={
            "10": {"class_type": "KSampler", "inputs": {"cfg": 1.0, "seed": 1}},
            "2": {"class_type": "KSampler", "inputs": {"seed": 2, "cfg": 2.0}},
        },
    )
    body = _draft(client)
    assert [(item["node_id"], item["parameter"]) for item in _items(body)] == [
        ("10", "cfg"),
        ("10", "seed"),
        ("2", "seed"),
        ("2", "cfg"),
    ]


def test_label_三格(client: TestClient, workflow_dir: Path, workspace: Path, machine) -> None:
    """`_draft_label`：`label` 优先、缺键才用 `display_name`，trim 后非空才用，否则退参数名。"""
    _seed_cache(
        workspace,
        object_info={
            "KSampler": {
                "input": {
                    "required": {
                        "seed": ["INT", {"label": "  随机 种子  "}],  # 用了 trim
                        "cfg": ["FLOAT", {"display_name": "无分类器引导"}],  # 取 display_name
                        "sampler_name": ["STRING", {"label": "   "}],  # 全空白 ⇒ 退参数名
                    }
                }
            }
        },
    )
    _workflow(
        workflow_dir,
        api={
            "3": {
                "class_type": "KSampler",
                "inputs": {"seed": 1, "cfg": 1.0, "sampler_name": "euler"},
            }
        },
    )
    body = _draft(client)
    assert _item(body, "seed")["label"] == "随机 种子"
    assert _item(body, "cfg")["label"] == "无分类器引导"
    assert _item(body, "sampler_name")["label"] == "sampler_name"


def test_integer_只认_INT(client: TestClient, workflow_dir: Path, workspace: Path, machine) -> None:
    """输入类型恰是 `INT` 才带 `integer`（`_draft_item`）——FLOAT 不给（也没有 `false` 那格）。"""
    _seed_cache(workspace)
    _workflow(workflow_dir)
    body = _draft(client)
    assert _item(body, "seed")["integer"] is True
    assert "integer" not in _item(body, "cfg")


def test_边界不是数字就不带(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`_finite_option`：是数且是有限数才带。

    这里咬的是类型那一半：`"0"`（字符串）不是数 ⇒ 不带；`true` 也不是数 ⇒ 不带。
    """
    _seed_cache(
        workspace,
        object_info={
            "KSampler": {
                "input": {"required": {"seed": ["INT", {"min": "0", "max": True}]}}
            }
        },
    )
    _workflow(workflow_dir, api={"3": {"class_type": "KSampler", "inputs": {"seed": 1}}})
    item = _item(_draft(client), "seed")
    assert "min" not in item and "max" not in item


def test_四百位整数当边界_该格省略_整请求照答(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """★ **超界整数不许把整张打成 500**。

    `json.loads` 给的是**任意精度 `int`**，而 `math.isfinite(10**400)` 直接抛
    `OverflowError`——不在这里收住，它就从装配那一步裸穿到框架兜底（**笼统 500**，
    连本仓的 `{code,message}` 都不是）。`_finite_option` 收住之后这一格与
    非有限数分支同出口：**省略该格、整请求照常 200**。这条用例钉的就是这个出口。
    """
    huge = int("9" * 400)
    _seed_cache(
        workspace,
        object_info={
            "KSampler": {
                "input": {
                    "required": {"seed": ["INT", {"min": huge, "max": huge, "step": huge}]}
                }
            }
        },
    )
    _workflow(workflow_dir, api={"3": {"class_type": "KSampler", "inputs": {"seed": 1}}})
    item = _item(_draft(client), "seed")  # `_draft` 已断言 200
    assert "min" not in item and "max" not in item and "step" not in item
    assert item["value"] == 1


def test_四百位整数当现值_整请求照答(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """同族的**另一个数值格**：工作流里那个现值本身是 400 位整数——它一路不被换算，
    所以整请求照答（`_is_js_number` 只判类型、`_json_response` 照原样出）。

    ⚠ 这里给的是任意精度原值，而 JS 那边同一个字面量是 `Infinity`
    （`JSON.stringify(Infinity)` → `null`）——**这是已知差异，本件不修**：
    `src/canvas/json_finite.py` 的 `finite_json_number` 写明"`int` 值域里没有非有限数……
    那是另一个岔口，由调用方在更上游挡，不在这里假装处理"。
    """
    huge = int("9" * 400)
    _workflow(workflow_dir, api={"3": {"class_type": "KSampler", "inputs": {"seed": huge}}})
    item = _item(_draft(client), "seed")
    assert item["value"] == huge


def test_现值是裸_NaN_那一格锁住现状(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """★ **锁现状的一条（修它必红）**：工作流文件里写了个裸 `NaN` 当现值。

    `json.loads` **收**这个非标准字面量（JS 的 `JSON.parse` 不收），于是 `value` 是
    `float("nan")`；而出口那个 `_json_response` 的 `json.dumps(..., allow_nan=False)`
    编不出它 ⇒ 抛 `ValueError` ⇒ 框架兜底 **500（裸文本，不是本仓的 `{code,message}`）**。

    **500 这个状态码是既定行为，体形状不同**。本件**不修**
    （要修得先定"文件里出现裸 NaN 该算谁的错"，那是另一件的事）。
    """
    _workflow(
        workflow_dir,
        api={"3": {"class_type": "KSampler", "inputs": {"seed": float("nan")}}},
    )
    response = _post(client, {"workflow_id": "w"})
    assert response.status_code == 500, response.text
    # 不是本仓那套 `{code,message}`——这正是要登记的那半格
    assert response.headers.get("content-type", "").startswith("text/plain"), response.headers


def test_values_上限五百_数组那一格(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`_draft_parameter_enum_values` 第一支：数组型定义取其中字符串元素，截到 `ENUM_VALUES_MAX`（500）个。"""
    choices: list[Any] = [f"c{index}" for index in range(600)]
    choices.append(7)  # 非字符串不进
    _seed_cache(
        workspace,
        object_info={"KSampler": {"input": {"required": {"seed": [choices, {}]}}}},
    )
    _workflow(workflow_dir, api={"3": {"class_type": "KSampler", "inputs": {"seed": 1}}})
    item = _item(_draft(client), "seed")
    assert len(item["values"]) == 500
    assert item["values"][0] == "c0" and item["values"][-1] == "c499"


def test_values_options_那一格取字符串或_key(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """第二支：`options` 里字符串直接用、对象取 `.key`，非字符串非对象的丢掉（`_draft_parameter_enum_values`）。"""
    _seed_cache(
        workspace,
        object_info={
            "KSampler": {
                "input": {
                    "required": {
                        "seed": ["INT", {"options": ["a", {"key": "b"}, 7, {"nope": 1}, None]}]
                    }
                }
            }
        },
    )
    _workflow(workflow_dir, api={"3": {"class_type": "KSampler", "inputs": {"seed": 1}}})
    assert _item(_draft(client), "seed")["values"] == ["a", "b"]


def test_media_kind_三档_上传标优先(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`_draft_parameter_media_kind`：`image_upload`/`audio_upload`/`video_upload` 优先。"""
    _seed_cache(
        workspace,
        object_info={
            "KSampler": {
                "input": {
                    "required": {
                        "a": ["STRING", {"audio_upload": True}],
                        "b": ["STRING", {"video_upload": True}],
                        "c": ["STRING", {"image_upload": True}],
                    }
                }
            }
        },
    )
    _workflow(workflow_dir, api={"3": {"class_type": "KSampler", "inputs": {"a": "x", "b": "y", "c": "z"}}})
    body = _draft(client)
    assert _item(body, "a")["media_kind"] == "audio"
    assert _item(body, "b")["media_kind"] == "video"
    assert _item(body, "c")["media_kind"] == "image"


def test_媒体节点按类型属别判_别的节点不判(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`_comfy_input_media_kind`：先看节点类型属别（含 `loadimage` 等），再看参数名白名单。

    `LoadImage` 的 `image` 参数名本身就在白名单里 ⇒ 没有 `image_upload` 标也判 `media`；
    而 `KSampler` 上的同名参数**不判**（属别为空 ⇒ 直接回 `None`）。
    """
    _seed_cache(
        workspace,
        object_info={
            "LoadImage": {"input": {"required": {"image": ["STRING", {}]}}},
            "KSampler": {"input": {"required": {"image": ["STRING", {}]}}},
        },
    )
    _workflow(
        workflow_dir,
        api={
            "1": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
            "2": {"class_type": "KSampler", "inputs": {"image": "b.png"}},
        },
    )
    body = _draft(client)
    assert _item(body, "image", node_id="1")["media_kind"] == "image"
    assert "media_kind" not in _item(body, "image", node_id="2")


def test_一份空工作流回空清单(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`draft_parameters` 可为空数组，**不是错误**（`collect_draft_parameters` 遍历空 `api`
    回空清单）——提交格式里没有节点就是这个处境。"""
    _seed_cache(workspace)
    _workflow(workflow_dir, api={})
    assert _draft(client)["draft_parameters"] == []


# ══════════════════════════════════════════════════════════════════════
# 七、接缝与缓存的两格
# ══════════════════════════════════════════════════════════════════════


def test_真工厂造出来的_store_落点跟着_env(workflow_dir: Path, workspace: Path) -> None:
    """`build_object_info_store()` **真跑一次**（不带替身）：落点必须跟着
    `COMFYUI_WORKSPACE_DIR`（三级兜底那一格）。**不发任何请求**。"""
    store = workflow_draft_params.build_object_info_store()
    assert isinstance(store, ObjectInfoStore)
    assert store.cache_path == workspace / STARDUST_DIR_NAME / CACHE_FILE_NAME


def test_第二次请求读缓存_不再拉(client: TestClient, workflow_dir: Path, machine) -> None:
    """首请求落盘、次请求读盘（`ObjectInfoStore.read()` 的读策略：读得动就不再拉）。"""
    _workflow(workflow_dir)
    _answer, requests = machine
    first = _post(client, {"workflow_id": "w"})
    assert first.status_code == 200, first.text
    assert len(requests) == 1, requests
    second = _post(client, {"workflow_id": "w"})
    assert second.status_code == 200, second.text
    assert len(requests) == 1, requests
    assert first.json() == second.json()


def test_铺好的缓存那一格要能自证被读到(
    client: TestClient, workflow_dir: Path, workspace: Path, machine
) -> None:
    """`_seed_cache` 铺的是**一份和假执行机不同**的说明书：路由回的那份必须是铺的这份。

    Why 单列一条：上面好几条断言只咬"有哪些参数"，而这一条咬的是**数据来源**——
    铺盘 → 读盘 → 出网，中间没有悄悄换成现拉的那一份。
    """
    _seed_cache(workspace, object_info={"OnlyThis": {"input": {"required": {}}}})
    _workflow(
        workflow_dir,
        api={"3": {"class_type": "OnlyThis", "inputs": {"widget": "v"}}},
    )
    _answer, requests = machine
    body = _draft(client)
    # 一个请求都没发 ⇒ 数据确实来自铺好的那一份（假执行机回的说明书里没有 `OnlyThis`，
    # 要是现拉了，`object_info_stale` 会出现、`widget` 也会退化成另一副样子）。
    assert requests == [], requests
    assert "object_info_stale" not in body
    assert _item(body, "widget") == {
        "node_id": "3",
        "parameter": "widget",
        "label": "widget",
        "control": "text",
        "value": "v",
    }

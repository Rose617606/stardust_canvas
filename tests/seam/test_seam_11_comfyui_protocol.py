r"""接缝网 #11：**网关 ↔ ComfyUI 协议**——脚本化假 ComfyUI HTTP 服务上的真接缝。

## 这条接缝查什么

真 `ComfyUIClient`（`engines/comfyui_client.py` 的 `ComfyUIClient.submit` / `poll` /
`wait` / `download`）与**真网关路径**（`server.app.create_app` 装配出来的
`POST /api/generate/image/submit`，路由在 `server/routers/generation.py` 的
`generate_image_submit_route`）打一个**跑在 127.0.0.1 随机端口的脚本化假 ComfyUI**。

判据是**协议对上／错误响亮**，不是真出片：

- 提交体形状（`client_id` / `prompt` / `extra_data.comfy_usage_source`）；
- `/history/<prompt_id>` 未完成 → 完成，`outputs` 的 `images` ＋ `animated` 展平；
- `/view?filename=&subfolder=&type=` 取回二进制；
- 上游 4xx：客户端交 `SubmitResult(ok=False)`（不是抛），网关折
  `502 SUBMIT_FAILED`、`retryable=true`（明确拒收，活没接）；
- 上游 5xx / 408 / 连接被掐 / 读超时：网关折 `502 SUBMIT_STATUS_UNKNOWN`
  且 `retryable=false`（“接没接不明”，不许盲目重发）；
- 轮询中单次 `/history` 500 **不中止**等待（那张宽网）。

## 替身的边界

唯一替身就是 ComfyUI 那一侧的网络（假服务）。不连真 ComfyUI、不占显卡、不碰
`6006/8188`；假服务只 bind `127.0.0.1:0`。网关侧没有装 `TestClient` 之外的假件：
`create_app` 装配的 `ComfyUIClient()` 靠 env `COMFYUI_BASE_URL` 指向假服务。

## 红→绿

本文件先于 `fake_comfyui.py` 落地（TDD 红：`ModuleNotFoundError`），再补假服务
（绿；两跑结果一致。）
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any, Iterator

import httpx
import pytest
from fastapi.testclient import TestClient

# 假服务是测试件（不是产品件）：同目录 import。pytest 默认 prepend 会插这个目录，
# 但显式插一次，换 importmode 也不会"测不到"（本仓有前科，见 frontend-discipline
# 同族的 cwd 陷阱）。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_comfyui import (  # noqa: E402  —— 必须在 sys.path 插入之后
    FakeComfyUI,
    ScriptedResponse,
    done_entry,
    failed_entry,
    running_entry,
)

from engines.comfyui_client import (  # noqa: E402
    ComfyUIClient,
    ComfyUIHTTPError,
    ComfyUITimeoutError,
    GenerationState,
    OutputFile,
)
from server.app import create_app  # noqa: E402

# ── 网关侧的字面量（不从被测模块 import 路径常量：契约要能独立成文） ─────

SUBMIT_URL = "/api/generate/image/submit"
WORKFLOW_ID = "seam-comfyui-probe"
PROMPT_TEXT = "接缝探针：一只猫"
LANDED_BYTES = b"\x89PNG-seam-view-bytes"
VIEW_FILENAME = "seam.png"

SYSTEM_STATS_KEYS = {"system", "devices"}


# ── 夹具 ────────────────────────────────────────────────────────────────


@pytest.fixture
def fake_comfyui() -> Iterator[FakeComfyUI]:
    """一个 scripted 假 ComfyUI（真 TCP，127.0.0.1 随机端口）。"""
    fake = FakeComfyUI()
    fake.start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
async def client(fake_comfyui: FakeComfyUI) -> Any:
    """**真** `ComfyUIClient` 打假服务（自建 httpx 连接；收尾由**本测试**关）。"""
    comfy = ComfyUIClient(
        base_url=fake_comfyui.base_url,
        poll_interval_seconds=0.01,
        poll_timeout_seconds=5.0,
    )
    try:
        yield comfy
    finally:
        await comfy.aclose()


def _write_workflow(library_dir: Path) -> None:
    """给网关一条可解析的提交格式工作流 ＋ 提示词落点货单。

    形状照 `tests/integration/test_retryable_end_to_end.py` 的 `_write_workflow`：
    `model_id` 就是工作流 id，`prompt` 的落点由货单声明（`node` / `input`）。
    """
    library_dir.mkdir(parents=True, exist_ok=True)
    (library_dir / f"{WORKFLOW_ID}.json").write_text(
        '{"1": {"class_type": "SeamProbe", "inputs": {"prompt": ""}}}',
        encoding="utf-8",
    )
    (library_dir / f"{WORKFLOW_ID}.manifest.json").write_text(
        '{"params": {"prompt": {"node": "1", "input": "prompt"}}}',
        encoding="utf-8",
    )


@pytest.fixture
def gateway(
    tmp_path: Path, fake_comfyui: FakeComfyUI, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, Path]]:
    """**真 `create_app`** 装配的网关，ComfyUI 地址指向假服务。

    三处 env 是这条接缝的接线点（都在 `server/app.py` 的
    `_build_group_executor` 邻近读取）：

    - `COMFYUI_BASE_URL` → 真 `ComfyUIClient()` 的基址；
    - `COMFYUI_WORKFLOW_DIR` → 真 `WorkflowLibrary()` 的目录；
    - `STARDUST_DATA_DIR` → 生成账本队列根，别落进真机 `~/StardustCanvas`。
    """
    library_dir = tmp_path / "workflows"
    _write_workflow(library_dir)
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    monkeypatch.setenv("COMFYUI_BASE_URL", fake_comfyui.base_url)
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(library_dir))
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "asset-center"))
    # 写者栅栏身份未配时不许继承外层值（缺省关闭；与 tests/integration/conftest.py 同口径）
    monkeypatch.delenv("STARDUST_WORKSPACE_INSTANCE_ID", raising=False)
    monkeypatch.delenv("STARDUST_WORKSPACE_GENERATION", raising=False)

    app = create_app(workspace / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client, workspace


def _submit_body() -> dict[str, Any]:
    """生成图片提交口的最小合法 DTO（`IMAGE_FIELD_CHECKS`）。"""
    return {
        "backend": "comfyui",
        "model_id": WORKFLOW_ID,
        "prompt": PROMPT_TEXT,
        "filename": "seam",
    }


def _wait_for_landed_output(workspace: Path, prompt_id: str, timeout: float = 10.0) -> Path:
    """等网关长尾（wait → download → 写盘）落地；返回第一个产物文件。"""
    pattern = f"output_files/comfyui/{prompt_id}/*/{VIEW_FILENAME}"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        landed = list(workspace.glob(pattern))
        if landed:
            return landed[0]
        time.sleep(0.05)
    raise AssertionError(
        f"{timeout}s 内没等到产物落地：{workspace / 'output_files'} 下没有 {pattern}"
        f"（该目录现有：{[p.name for p in (workspace / 'output_files').glob('**/*')][:20]}）"
    )


# ── 客户端层（真 ComfyUIClient ↔ 假服务）────────────────────────────────


def test_假服务_system_stats_按协议可读(fake_comfyui: FakeComfyUI) -> None:
    """`GET /system_stats` 是协议面的一部分（本链不消费，但假服务要提供）。"""
    response = httpx.get(f"{fake_comfyui.base_url}/system_stats", timeout=2.0)
    assert response.status_code == 200
    assert set(response.json()) == SYSTEM_STATS_KEYS


async def test_提交体形状_只三格且值逐字(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """`POST /prompt` 的体：`{client_id, prompt, extra_data.comfy_usage_source}`。"""
    workflow = {"1": {"class_type": "SaveImage", "inputs": {"filename_prefix": "seam"}}}
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": "p-shape"}))

    result = await client.submit(workflow)

    assert result.ok is True
    assert result.prompt_id == "p-shape"
    assert result.error is None
    assert result.node_errors is None

    posted = fake_comfyui.requests_for("POST", "/prompt")
    assert len(posted) == 1
    assert posted[0].json_body == {
        "client_id": client.client_id,
        "prompt": workflow,
        "extra_data": {"comfy_usage_source": "comfyui-frontend"},
    }
    # “只三格”：多一格就是协议面漂了（比如偷偷塞界面格式的 workflow）。
    assert set(posted[0].json_body) == {"client_id", "prompt", "extra_data"}


async def test_history_未完成到成功_展平_images_与_animated_并按_view取货(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """`/history` 未完成 → 完成；`animated` 把 `images` 里那一格归到视频组。"""
    prompt_id = "p-poll"
    fake_comfyui.script_history(
        prompt_id,
        running_entry(),
        done_entry(
            prompt_id,
            {
                "9": {
                    "images": [
                        {"filename": "clip.mp4", "subfolder": "", "type": "output"},
                        {"filename": "still.png", "subfolder": "v1", "type": "output"},
                    ],
                    # 与 images 逐项对齐：第一项是视频，第二项是图片（P-88）
                    "animated": [True, False],
                }
            },
        ),
    )

    first = await client.poll(prompt_id)
    assert first.state is GenerationState.RUNNING
    assert first.outputs == ()

    second = await client.poll(prompt_id)
    assert second.state is GenerationState.DONE
    assert [file.filename for file in second.outputs] == ["clip.mp4", "still.png"]
    assert [file.category for file in second.outputs] == ["videos", "images"]
    assert [file.node_id for file in second.outputs] == ["9", "9"]
    assert second.outputs[1].subfolder == "v1"

    # /history 的路径就是 `/history/<prompt_id>`（裸路径，无 /api 前缀）
    history_paths = [
        request.path
        for request in fake_comfyui.requests_for("GET")
        if request.path.startswith("/history/")
    ]
    assert history_paths == [f"/history/{prompt_id}", f"/history/{prompt_id}"]

    fake_comfyui.script_view(
        ScriptedResponse(body=LANDED_BYTES, content_type="application/octet-stream")
    )
    data = await client.download(second.outputs[0])
    assert data == LANDED_BYTES

    views = fake_comfyui.requests_for("GET", "/view")
    assert len(views) == 1
    assert views[0].query == {
        "filename": "clip.mp4",
        "subfolder": "",
        "type": "output",
    }


async def test_history_失败态从_messages_取错因(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """`status_str=error` ＋ `execution_error.exception_message` → FAILED ＋ 正文。"""
    prompt_id = "p-failed"
    fake_comfyui.script_history(
        prompt_id, failed_entry(prompt_id, "CUDA out of memory（假服务脚本）")
    )

    result = await client.poll(prompt_id)

    assert result.state is GenerationState.FAILED
    assert result.error == "CUDA out of memory（假服务脚本）"


async def test_上游400_交拒绝回执_带_node_errors_原值(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """上游 400：`submit` **不抛**，交 `ok=False`；`node_errors` **原值**带出。"""
    node_errors = {
        "3": {
            "errors": [
                {"message": "Required input is missing: prompt", "type": "required_input_missing"}
            ]
        }
    }
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=400,
            json_body={
                "error": {
                    "type": "prompt_outputs_failed_validation",
                    "message": "Prompt outputs failed validation",
                    "details": "",
                },
                "node_errors": node_errors,
            },
        )
    )

    result = await client.submit({"3": {"class_type": "KSampler", "inputs": {}}})

    assert result.ok is False
    assert result.prompt_id is None
    assert result.error == "Prompt outputs failed validation"
    assert result.node_errors == node_errors


async def test_上游500_交拒绝回执_正文取_error_message(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """上游 500：客户端这一层同样交 `ok=False`（不是抛）——既有契约。"""
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=500,
            json_body={
                "error": {"type": "server_error", "message": "upstream exploded（假服务脚本）"}
            },
        )
    )

    result = await client.submit({"1": {"class_type": "SeamProbe", "inputs": {}}})

    assert result.ok is False
    assert result.error == "upstream exploded（假服务脚本）"


async def test_轮询中单次_history_500_不中止等待(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """一次 `/history` 500 ⇒ `wait` 记下来接着问（同前一条约定）。"""
    prompt_id = "p-poll-retry"
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": prompt_id}))
    await client.submit({"1": {"class_type": "SeamProbe", "inputs": {}}})
    fake_comfyui.script_history(
        prompt_id,
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "temporary"}},
        ),
        done_entry(prompt_id, {}),
    )

    result = await client.wait(prompt_id)

    assert result.state is GenerationState.DONE
    assert len(fake_comfyui.requests_for("GET", f"/history/{prompt_id}")) == 2


async def test_history_永远未完成_等待窗口到点抛超时(
    fake_comfyui: FakeComfyUI,
) -> None:
    """轮询超时是 `ComfyUITimeoutError`（等待窗口到点＝终态，不是“状态未知”）。"""
    comfy = ComfyUIClient(
        base_url=fake_comfyui.base_url,
        poll_interval_seconds=0.01,
        poll_timeout_seconds=0.12,
    )
    try:
        with pytest.raises(ComfyUITimeoutError) as excinfo:
            await comfy.wait("p-never")
    finally:
        await comfy.aclose()

    message = str(excinfo.value)
    assert "p-never" in message
    assert "轮询" in message


async def test_history_持续500_短超时到点抛超时且不泄地址(
    fake_comfyui: FakeComfyUI,
) -> None:
    """`/history` 每次都 500 ⇒ 续轮询到死线才抛 `ComfyUITimeoutError`（钉当前行为）。

    三件一起钉：①不是假 done / 静默成功；②单次 500 不中止等待、确实续轮询
    （至少问到第二次）；③抛错的类型与文案脱敏——只带 prompt_id 与轮询情况，
    不带基址 URL / token。
    """
    prompt_id = "p-history-500-forever"
    # 队列只剩最后一条时假服务**重复**它 ⇒ `/history` 每一问都回 500。
    fake_comfyui.script_history(
        prompt_id,
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "history exploded"}},
        ),
    )
    comfy = ComfyUIClient(
        base_url=fake_comfyui.base_url,
        poll_interval_seconds=0.01,
        poll_timeout_seconds=1.0,  # 短窗口：默认 6h 会让这条用例永远跑不完
    )
    try:
        with pytest.raises(ComfyUITimeoutError) as excinfo:
            await comfy.wait(prompt_id)
    finally:
        await comfy.aclose()

    # ② 续轮询：至少问到第二次，证明确实不是一次 500 就放弃
    history_calls = fake_comfyui.requests_for("GET", f"/history/{prompt_id}")
    assert len(history_calls) >= 2

    # ③ 脱敏：错误是超时族（不是 HTTPError 直接穿出），文案不带基址 / token
    message = str(excinfo.value)
    assert prompt_id in message
    assert "轮询" in message
    assert "问不到" in message  # 每次 poll 都失败，失败次数要留痕
    assert fake_comfyui.base_url not in message
    assert "http://" not in message
    assert "token" not in message.lower()


async def test_提交时连接被掐_传输异常原样穿出(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """假服务不回任何字节直接断 ⇒ `httpx.TransportError`（客户端不包传输层）。"""
    fake_comfyui.script_prompt(ScriptedResponse(drop=True))

    with pytest.raises(httpx.TransportError):
        await client.submit({"1": {"class_type": "SeamProbe", "inputs": {}}})


async def test_提交读超时_传输异常原样穿出(fake_comfyui: FakeComfyUI) -> None:
    """假服务拖过客户端超时 ⇒ `httpx.TimeoutException`（同属 TransportError 族）。"""
    fake_comfyui.script_prompt(
        ScriptedResponse(json_body={"prompt_id": "p-slow"}, delay_seconds=0.5)
    )
    http = httpx.AsyncClient(timeout=httpx.Timeout(0.15))
    comfy = ComfyUIClient(
        base_url=fake_comfyui.base_url,
        poll_interval_seconds=0.01,
        poll_timeout_seconds=1.0,
        http=http,
    )
    try:
        with pytest.raises(httpx.TimeoutException):
            await comfy.submit({"1": {"class_type": "SeamProbe", "inputs": {}}})
    finally:
        await http.aclose()
        # 注入的 http 归调用方；`ComfyUIClient.aclose` 对它一个指头都不碰（幂等空操作）
        await comfy.aclose()


async def test_取货上游500_抛带状态码的_HTTPError(
    client: ComfyUIClient, fake_comfyui: FakeComfyUI
) -> None:
    """`/view` 500 ⇒ `ComfyUIHTTPError`（带状态码与正文片段）。"""
    fake_comfyui.script_view(
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "view exploded"}},
        )
    )
    file = OutputFile(
        filename="x.png", subfolder="", type="output", node_id="1", category="images"
    )

    with pytest.raises(ComfyUIHTTPError) as excinfo:
        await client.download(file)

    assert isinstance(excinfo.value, ComfyUIHTTPError)
    assert excinfo.value.status_code == 500


# ── 网关层（真 create_app ↔ 真引擎 ↔ 真 ComfyUIClient ↔ 假服务）────────


def test_网关提交_轮询_view_落盘_全链(
    gateway: tuple[TestClient, Path], fake_comfyui: FakeComfyUI
) -> None:
    """真网关路径：201 → 后台 wait → `/view` → 产物落进工作区。"""
    client, workspace = gateway
    prompt_id = "p-gateway-success"
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": prompt_id}))
    fake_comfyui.script_history(
        prompt_id,
        done_entry(
            prompt_id,
            {"7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}},
        ),
    )
    fake_comfyui.script_view(
        ScriptedResponse(body=LANDED_BYTES, content_type="image/png")
    )

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["task_id"] == prompt_id
    assert body["status"] == "processing"

    landed = _wait_for_landed_output(workspace, prompt_id)
    assert landed.read_bytes() == LANDED_BYTES

    # 提交体真到了假服务，且提示词经货单注入进了工作流
    posted = fake_comfyui.requests_for("POST", "/prompt")
    assert len(posted) == 1
    assert posted[0].json_body["prompt"]["1"]["inputs"]["prompt"] == PROMPT_TEXT
    assert posted[0].json_body["extra_data"] == {
        "comfy_usage_source": "comfyui-frontend"
    }

    # 轮询与取货都走了协议面
    assert fake_comfyui.requests_for("GET", f"/history/{prompt_id}")
    views = fake_comfyui.requests_for("GET", "/view")
    assert views[0].query == {
        "filename": VIEW_FILENAME,
        "subfolder": "",
        "type": "output",
    }


def test_网关_上游200带prompt_id与node_errors_折503_model_missing_模型原名带出(
    gateway: tuple[TestClient, Path], fake_comfyui: FakeComfyUI
) -> None:
    """P-267：**200＋prompt_id＋非空 node_errors（缺模型）是前置错误**，不是网关失败。

    迁移依据：**P-267（`f060ce12f`）把 200＋node_errors 支升级为前置错误；P-232a
    （`9ca879090`）旧口径断 502**。现行行为：`comfyui_engine` 的 `_dispatch_submit`
    在 200 支上仍先问 `media_editor.precondition_from_submit`——`value_not_in_list` 的
    `unet_name` 认成缺模型（`model-missing`），路由 `_FAILURE_TABLE` 折 **503**、
    `retryable=true`（活没出门，用户把模型装好后原样重试能成）。

    真 `ComfyUIClient` 按同一约定把这一发交成 `ok=True`（客户端契约不变），引擎在产品边界
    改判前置错误 ⇒ 网关必回**非 2xx**，且 `node_errors` 里的模型原名必须出现在 `message`
    里——那是给用户/agent 的唯一修法提示。提交幂等台账落 `rejected`（明确拒收）；生成
    账本不许留"在途/成功"记录。
    """
    client, workspace = gateway
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=200,
            json_body={
                "prompt_id": "p-200-node-errors",
                "node_errors": {
                    "140:127": {
                        "errors": [
                            {
                                "type": "value_not_in_list",
                                "message": "Value not in list",
                                "details": (
                                    "unet_name: "
                                    "'minimax_h3_fl2va_pruned_int8_convrot.safetensors'"
                                    " not in ['flux3-image-klein-int8-convrot.safetensors']"
                                ),
                            }
                        ],
                        "dependent_outputs": ["92"],
                        "class_type": "UNETLoader",
                    }
                },
            },
        )
    )

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 503, response.text
    body = response.json()
    assert body["code"] == "model-missing"
    assert body["retryable"] is True
    # 模型原名（node_errors 里那句"缺哪个文件"）原样带进 message，不许吞。
    assert (
        "minimax_h3_fl2va_pruned_int8_convrot.safetensors" in body["message"]
    ), body["message"]
    # 提交幂等台账：明确拒收（活没出门）⇒ rejected，重试安全。
    records = json.loads(
        (workspace / ".stardust" / "submit-idempotency.json").read_text(
            encoding="utf-8"
        )
    )["records"]
    assert [record["status"] for record in records.values()] == ["rejected"]
    # 生成账本不留这条：发活没被产品认下来，查询口就不该答得出它。
    query = client.get("/api/generate/tasks/p-200-node-errors/query")
    assert query.status_code == 404, query.text


def test_网关_上游400_折502_SUBMIT_FAILED_retryable_true(
    gateway: tuple[TestClient, Path], fake_comfyui: FakeComfyUI
) -> None:
    """上游 400 不折成 500：网关按既有 `_FAILURE_TABLE` 回 502＋retryable。"""
    client, _workspace = gateway
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=400,
            json_body={
                "error": {
                    "type": "prompt_outputs_failed_validation",
                    "message": "Prompt outputs failed validation",
                },
                "node_errors": {"3": {"errors": [{"message": "bad", "type": "x"}]}},
            },
        )
    )

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == "SUBMIT_FAILED"
    assert body["retryable"] is True  # 明确拒收＝活没接
    assert "Prompt outputs failed validation" in body["message"]
    # node_errors **原值**带进网关判词（不许吞）
    assert "node_errors" in body["message"]


def test_网关_上游500_折502_SUBMIT_STATUS_UNKNOWN_不折成500(
    gateway: tuple[TestClient, Path], fake_comfyui: FakeComfyUI
) -> None:
    """上游 500 ⇒ 502 `SUBMIT_STATUS_UNKNOWN`（不是透传 500）；活可能已进队列 ⇒ retryable=false。"""
    client, _workspace = gateway
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "upstream 500（假服务脚本）"}},
        )
    )

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == "SUBMIT_STATUS_UNKNOWN"
    assert body["retryable"] is False
    assert "upstream 500（假服务脚本）" in body["message"]


def test_网关_提交连接被掐_折502_SUBMIT_STATUS_UNKNOWN_retryable_false(
    gateway: tuple[TestClient, Path], fake_comfyui: FakeComfyUI
) -> None:
    """传输断＝“接没接不明” ⇒ 502 `SUBMIT_STATUS_UNKNOWN` ＋ `retryable=false`（不许让 agent 盲目重试）。"""
    client, _workspace = gateway
    fake_comfyui.script_prompt(ScriptedResponse(drop=True))

    response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 502, response.text
    body = response.json()
    assert body["code"] == "SUBMIT_STATUS_UNKNOWN"
    assert body["retryable"] is False
    assert "发活失败" in body["message"]

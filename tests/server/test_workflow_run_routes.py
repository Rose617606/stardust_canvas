r"""直跑口 `POST /api/comfyui/workflows/{workflow_id}/run`（A3）的路由体。

| 路由 | 状态码 |
|---|---|
| `POST /api/comfyui/workflows/{workflow_id}/run` | **200** / 400 / 404 / 502 / 503 / 500 |

## 期望形状（实现见 `src/server/routers/workflow_run.py`）

| 期望形状 | 本仓行为 |
|---|---|
| 成功 **200**（不是 201） | 成功体显式用 `workflow_run.SUCCESS_STATUS_CODE`（＝200） |
| body 宽收（多余键不报 400） | 请求体按普通映射读，多给的键不校验、不读取 |
| `count` 的域 | 只认 1..50 的整数（`workflow_run._read_count`），越界 ⇒ 400 `"count must be an integer from 1 to 50"` |
| `count` 的缺省（含显式 `null`） | `null` 与"没给"同解，按 1 处置（`workflow_run._read_count`） |
| `overrides` 的形状闸 | 必须是非数组对象（`null`／数组／串／数都不是）⇒ 400 `"overrides must be an object"`（`workflow_run._read_overrides`） |
| 执行模型：提交即回、长尾在后台 | 发活成功即回 200，等出活／取货在后台任务里跑 |
| `task_id` ＝ 账本 `taskId` ＝ 云端 `prompt_id` | `comfyui_engine.py` 的 `WorkflowSubmission.task_id`（`submit_workflow` 成功支）；A4 的判据 ＝ `generation_task_query.py` 的 `find_active_record`（从 `GenerationLedger.read_active_records()` 的结果里按 `taskId` 全等找） |
| 本路由不收的面（响应形状 / 角色门 / `inputs` 一族 / `count>1`） | `count>1` ⇒ 400 `COUNT_UNSUPPORTED`；`inputs` 一族等多余键一个都不读（见 `test_宽收_多余键不报400`） |

## 这一层管什么、不管什么

- **管**：这条路由的线上形状（状态码 / 体 / 错误面）＋"提交即回"的执行模型。
- **不管**：`app.py` 的接线——本文件**一个字都不碰 `app.py`**，注册归「接线包」。
  所以 `client` 夹具是**裸 `FastAPI()` ＋ `include_router(被测模块那一个真 router)`**：
  同型夹具见 `tests/server/test_comfyui_workflows_routes.py`（A1）、`test_workflow_draft_params_routes.py`（A2）。
- **夹具不替被测撑腰**：引擎是**真件**（`ComfyUIGenerateEngine`），工作流库是**真件**
  （`WorkflowLibrary` 读 tmp 里的真目录）、账本是**真件**（`GenerationLedger` 写 tmp）；
  只有云端客户端是假件（不连网的红线）。唯一的替身是"账本预检必炸"那一格的账本替身
  （要造的是盘面故障，不是路由逻辑）。
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from engines.comfyui_client import (
    ComfyUIHTTPError,
    ComfyUITimeoutError,
    GenerationState,
    OutputFile,
    PollResult,
    SubmitResult,
    UploadedFile,
)
from engines.comfyui_engine import ComfyUIGenerateEngine
from engines.generation_ledger import GenerationLedger
from engines.workflow_library import WorkflowLibrary
from server.routers import workflow_run
from server.routers.generation import router as generation_router
from server.routers.generation_task_query import router as generation_task_query_router
from server.routers.workflow_run import router as workflow_run_router

# ── 两条路径：**字面量**，不从被测模块 import（与 A1 同一条纪律）───────────

RUN_URL_PREFIX = "/api/comfyui/workflows/"
RUN_PATH_LITERAL = "/api/comfyui/workflows/{workflow_id}/run"
RUN_URL = RUN_URL_PREFIX + "w1/run"
A4_QUERY_URL = "/api/generate/tasks/{task_id}/query"

# 两个 400 的固定文案（模块常量单独钉一遍：写错了对应用例红）。
COUNT_INVALID_LITERAL = "count must be an integer from 1 to 50"
OVERRIDES_INVALID_LITERAL = "overrides must be an object"
# 404 与 A1/A2 两条口同码同句。
WORKFLOW_NOT_FOUND_LITERAL = {"code": "WORKFLOW_NOT_FOUND", "message": "工作流不存在"}

_PROMPT_ID = "p-run-1"
_WORKFLOW_ID = "w1"

# 提交格式：节点 `3` 有三个输入（`steps` / `cfg` / `seed`），够验"只动拧过的那一个"。
_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"steps": 20, "cfg": 7.0, "seed": 1}}
}
# 参考图那一格要一个"input 名叫 image"的节点（货单把参数名声明到它上面）。
_API_WITH_IMAGE: dict[str, Any] = {
    "3": {"class_type": "LoadImage", "inputs": {"image": "none.png", "steps": 20}}
}
_MANIFEST_WITH_IMAGE: dict[str, Any] = {
    "title": "带参考图的",
    "media_type": "video",
    "params": {"image_paths": {"node": "3", "input": "image"}},
}


# ── 假件（云端客户端；不连网）───────────────────────────────────────────


class _FakeClient:
    """假 ComfyUI 客户端：五个口子各记一笔，各带开关。

    ★ `wait` 可以挂在一扇 `threading.Event` 门上（`await asyncio.to_thread(gate.wait)`）：
    "提交即回"那条用例靠它把长尾钉在门上——响应回来时**长尾还没跑完**。
    """

    def __init__(
        self,
        *,
        submit_result: SubmitResult | None = None,
        poll_result: PollResult | None = None,
        submit_error: Exception | None = None,
        wait_error: Exception | None = None,
        upload_error: Exception | None = None,
        upload_name: str = "hub-echo-cat.png",
        gate: threading.Event | None = None,
        submit_gate: threading.Event | None = None,
        submit_errors: list[Exception] | None = None,
        submit_results: list[SubmitResult] | None = None,
    ) -> None:
        self.submit_result = submit_result
        self.poll_result = poll_result
        self.submit_error = submit_error
        self.wait_error = wait_error
        self.upload_error = upload_error
        self.upload_name = upload_name
        self.gate = gate
        self.submit_gate = submit_gate
        self.submit_errors = list(submit_errors or [])
        self.submit_results = list(submit_results or [])
        self.submitted: list[Any] = []
        self.waited: list[str] = []
        self.waits_done = 0
        self.downloaded: list[OutputFile] = []
        self.uploaded: list[tuple[Any, str | None]] = []

    async def submit(self, workflow_api: dict[str, Any]) -> SubmitResult:
        self.submitted.append(workflow_api)
        if self.submit_gate is not None:
            await asyncio.to_thread(self.submit_gate.wait)
        if self.submit_errors:
            raise self.submit_errors.pop(0)
        if self.submit_error is not None:
            raise self.submit_error
        if self.submit_results:
            return self.submit_results.pop(0)
        if self.submit_result is None:
            raise AssertionError("假 client：这条用例没摆发活回执")
        return self.submit_result

    async def wait(self, prompt_id: str) -> PollResult:
        self.waited.append(prompt_id)
        if self.gate is not None:
            await asyncio.to_thread(self.gate.wait)
        self.waits_done += 1
        if self.wait_error is not None:
            raise self.wait_error
        if self.poll_result is None:
            raise AssertionError("假 client：这条用例没摆等出活回执")
        return self.poll_result

    async def download(self, file: OutputFile) -> bytes:
        self.downloaded.append(file)
        return b"\x89PNG-run-fake"

    async def interrupt(self, prompt_id: str) -> None:
        return None

    async def upload_image(self, path: Any, *, filename: str | None = None) -> UploadedFile:
        self.uploaded.append((path, filename))
        if self.upload_error is not None:
            raise self.upload_error
        return UploadedFile(name=self.upload_name, subfolder="", type="input")


# ── 夹具 ────────────────────────────────────────────────────────────────


def _write_workflow(
    directory: Path,
    *,
    workflow_id: str = _WORKFLOW_ID,
    api: Mapping[str, Any] | None = None,
    manifest: Mapping[str, Any] | None = None,
) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{workflow_id}.json").write_text(
        json.dumps(_API if api is None else api), encoding="utf-8"
    )
    if manifest is not None:
        (directory / f"{workflow_id}.manifest.json").write_text(
            json.dumps(manifest), encoding="utf-8"
        )


class _Harness:
    """一套装好的件：真引擎（真库＋真账本）＋假 client ＋ 裸 app。"""

    def __init__(
        self,
        root: Path,
        fake: _FakeClient,
        *,
        ledger: Any = None,
        include_generation: bool = False,
    ) -> None:
        self.root = root
        self.fake = fake
        self.workflow_dir = root / "workflows"
        self.workflow_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = (
            GenerationLedger(
                workspace_dir=root / "ws", queue_root_dir=root / "hub"
            )
            if ledger is None
            else ledger
        )
        self.engine = ComfyUIGenerateEngine(
            library=WorkflowLibrary(root=self.workflow_dir),
            client=fake,  # type: ignore[arg-type]
            output_root=root / "ws",
            ledger=self.ledger,
        )
        self.app = FastAPI()
        self.app.include_router(workflow_run_router)
        self.app.include_router(generation_task_query_router)
        if include_generation:
            self.app.include_router(generation_router)
        self.app.state.canvas_group_executor = SimpleNamespace(generate_engine=self.engine)

    def active_records(self) -> list[dict[str, Any]]:
        """直接读账本那份盘（A4 读的是同一个文件、同一条记录）。"""
        path = self.ledger.active_path
        if not path.exists():
            return []
        return list(json.loads(path.read_text(encoding="utf-8"))["records"])


@pytest.fixture
def harness(tmp_path: Path) -> Callable[..., _Harness]:
    def _build(
        fake: _FakeClient | None = None,
        *,
        ledger: Any = None,
        api: Mapping[str, Any] | None = None,
        manifest: Mapping[str, Any] | None = None,
        workflow_id: str = _WORKFLOW_ID,
        write_workflow: bool = True,
        include_generation: bool = False,
    ) -> _Harness:
        root = tmp_path
        built = _Harness(
            root,
            fake or _FakeClient(),
            ledger=ledger,
            include_generation=include_generation,
        )
        if write_workflow:
            _write_workflow(built.workflow_dir, workflow_id=workflow_id, api=api, manifest=manifest)
        return built

    return _build


@pytest.fixture
def gate() -> Iterator[threading.Event]:
    """长尾那扇门。**用例无论成功失败都要放行**——不放行的话后台任务挂在门上，
    `TestClient` 退场时会死等（那是夹具自己造的死锁，不是被测件的问题）。"""
    event = threading.Event()
    yield event
    event.set()


@pytest.fixture
def client() -> Iterator[Callable[[FastAPI], TestClient]]:
    opened: list[TestClient] = []

    def _open(app: FastAPI) -> TestClient:
        test_client = TestClient(app)
        test_client.__enter__()
        opened.append(test_client)
        return test_client

    yield _open
    for test_client in reversed(opened):
        test_client.__exit__(None, None, None)


def _submit_ok(prompt_id: str = _PROMPT_ID) -> SubmitResult:
    return SubmitResult(ok=True, prompt_id=prompt_id, error=None, node_errors=None)


def _submit_fail(status_code: int, error: str = "bad request") -> SubmitResult:
    """上游明确回非 2xx 的替身回执（4xx 走 rejected，5xx 走 unknown）。"""
    return SubmitResult(
        ok=False, prompt_id=None, error=error, node_errors=None, status_code=status_code
    )


def _poll_done(*outputs: OutputFile) -> PollResult:
    return PollResult(state=GenerationState.DONE, outputs=tuple(outputs), error=None)


def _file(filename: str = "cat_00001_.png") -> OutputFile:
    return OutputFile(
        filename=filename, subfolder="", type="output", node_id="1", category="images"
    )


def _wait_for(predicate: Callable[[], bool], *, timeout: float = 15.0) -> None:
    """等后台长尾跑到某一步（本进程内的假件、通常几十毫秒）。

    ★ 预算给得比"够用"宽：这一格等的是**事件循环的调度**——机器忙时（全量跑、
    别的任务在编译）单条用例能慢到几十秒，5 秒的预算会把调度延迟读成"没发生"
    （一次全量跑实测抓到过一次：`test_成功支_200加task_id_与A4同源` 在机器忙时
    把「长尾还没被排上」读成了「没进 wait」）。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("等超时：后台长尾没在预算内走到那一步")


# ── 1. 契约：路径与两句固定文案 ─────────────────────────────────────────


def test_契约_路径与成功码就是这两个字面量() -> None:
    """请求打的是字面量；被测模块的常量单独钉一遍（写错了这里红）。"""
    assert workflow_run.WORKFLOW_RUN_PATH == RUN_PATH_LITERAL
    assert workflow_run.SUCCESS_STATUS_CODE == 200


def test_契约_那两句逐字固定() -> None:
    """`count` 与 `overrides` 的消息常量必须等于本文件钉死的字面量。"""
    assert workflow_run.COUNT_INVALID_MESSAGE == COUNT_INVALID_LITERAL
    assert workflow_run.OVERRIDES_INVALID_MESSAGE == OVERRIDES_INVALID_LITERAL


# ── 2. 成功支：200 ＋ task_id，且 A4 用同一个 id 查得到 ──────────────────


def test_成功支_200加task_id_与A4同源(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """★ 一条走完：POST → 200 `{ok, task_id}` → 拿这个 id 去 A4 查 ⇒ `processing`。

    "同源"是**查出来的**：A4 读的是账本那条 `taskId`
    （`generation_task_query.find_active_record`），与响应里那个 id 必须**完全相同**。
    """
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()), gate=gate)
    built = harness(fake, manifest=None)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"overrides": {"3.steps": 33}})

    assert response.status_code == 200
    assert response.json() == {"ok": True, "task_id": _PROMPT_ID}
    # ★ 提交即回：长尾**进了** `wait` 却还挂在门上（响应没有等它）。
    #   ★ 这一句要**等**长尾被事件循环排上（全量跑时机器忙，`create_task` 到
    #   "真跑进 wait"之间有一小段调度空档——直接断言会把调度延迟读成"没进 wait"，
    #   那是夹具的竞态，不是被测件的问题）。
    _wait_for(lambda: fake.waited == [_PROMPT_ID])
    assert fake.downloaded == []
    # ★ 与 A4 同源：同一个 id 查得到，且那条记录就在账本里
    query = test_client.get(A4_QUERY_URL.format(task_id=_PROMPT_ID))
    assert query.status_code == 200
    assert query.json() == {"ok": True, "task_id": _PROMPT_ID, "status": "processing"}
    assert [record["taskId"] for record in built.active_records()] == [_PROMPT_ID]

    # 放门：长尾跑完（取货落盘、账本收干净）
    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    landed = built.root / "ws" / "output_files" / "comfyui" / _PROMPT_ID
    _wait_for(lambda: landed.exists())
    _wait_for(lambda: built.active_records() == [])


def test_成功支_只发一次活(harness: Callable[..., _Harness], client: Any) -> None:
    """长尾是**同一次提交**的后半，不是第二次发活（云端只烧一份算力）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={})

    assert response.status_code == 200
    _wait_for(lambda: fake.waits_done == 1)
    assert len(fake.submitted) == 1
    assert fake.uploaded == []


def test_长尾失败也不改响应_且必须留痕(
    harness: Callable[..., _Harness], client: Any, caplog: Any
) -> None:
    """长尾炸了（等出活断了线索：传输错 / 5xx）：响应**照样** 200＋task_id（提交即回的另一半），
    但**不许静默**——要有一条 error 级日志，账本那条按引擎的留/清表留着。"""
    fake = _FakeClient(
        submit_result=_submit_ok(),
        wait_error=ComfyUIHTTPError("问进度失败", 500, "bad gateway（本件摆的）"),
    )
    built = harness(fake)
    test_client = client(built.app)

    with caplog.at_level("ERROR"):
        response = test_client.post(RUN_URL, json={})
        assert response.status_code == 200
        assert response.json() == {"ok": True, "task_id": _PROMPT_ID}
        _wait_for(lambda: fake.waits_done == 1)
        _wait_for(lambda: any("长尾" in record.message for record in caplog.records))

    assert any(
        record.levelname == "ERROR" and "长尾" in record.message for record in caplog.records
    )
    # 云端那笔活可能还在跑 ⇒ 账本那条**留着**（引擎的 cloud_pending 那一格）
    assert [record["taskId"] for record in built.active_records()] == [_PROMPT_ID]
    assert fake.downloaded == []


def test_长尾超时_响应不变_账本不再钉在运行中(
    harness: Callable[..., _Harness], client: Any, caplog: Any
) -> None:
    """★ 等待窗口到点：响应照样 200＋task_id、照样留一条 error 日志，但账本那条**清掉**。

    超时判**终态**（`comfyui_engine.py` 的 `_await_and_collect` 等出活那一支：
    回表是 terminal 失败、账本按终态清）——不再按 `cloud_pending` 的"有人在跑"留着：
    留在盘上就永远答 processing / running。
    """
    fake = _FakeClient(
        submit_result=_submit_ok(),
        wait_error=ComfyUITimeoutError("等待出活超时：已等 21600.0s（本件摆的）"),
    )
    built = harness(fake)
    test_client = client(built.app)

    with caplog.at_level("ERROR"):
        response = test_client.post(RUN_URL, json={})
        assert response.status_code == 200
        assert response.json() == {"ok": True, "task_id": _PROMPT_ID}
        _wait_for(lambda: fake.waits_done == 1)
        _wait_for(lambda: any("长尾" in record.message for record in caplog.records))

    assert any(
        record.levelname == "ERROR" and "长尾" in record.message for record in caplog.records
    )
    # 终态 ⇒ 那两条清掉：读侧回到"文件在、没人在跑"（不再恒答 processing）
    assert built.active_records() == []
    assert fake.downloaded == []


# ── 3. overrides：注入落点 ─────────────────────────────────────────────


def test_overrides_注入落点逐字(harness: Callable[..., _Harness], client: Any) -> None:
    """★ 拧过的两个旋钮落到点上、没拧的那个**原样**——提交上去的就是注入后的格式。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"overrides": {"3.steps": 33, "3.cfg": 4.5}})

    assert response.status_code == 200
    assert fake.submitted[0]["3"]["inputs"] == {"steps": 33, "cfg": 4.5, "seed": 1}
    # 工作流本体一点没动（`inject` 回的是新对象）
    assert _API["3"]["inputs"] == {"steps": 20, "cfg": 7.0, "seed": 1}


def test_overrides_缺省时不动工作流(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """不给 `overrides` ⇒ 交上去的就是工作流原样（载荷里那一格也不出现）。

    ★ 载荷的形状从**账本那条记录的 `request` 格**读（引擎把它整份记在那儿）——
    长尾挂在门上，记录还在。
    """
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()), gate=gate)
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={})

    assert response.status_code == 200
    assert fake.submitted[0]["3"]["inputs"] == {"steps": 20, "cfg": 7.0, "seed": 1}
    assert built.active_records()[0]["request"] == {"backend": "comfyui", "model_id": _WORKFLOW_ID}
    gate.set()


# ── 4. image_paths：上传 → 注入远端名 ──────────────────────────────────


def test_image_paths_走C1b链_上传后注入远端名(
    harness: Callable[..., _Harness], client: Any
) -> None:
    """★ 参考图是**引擎那条上传注入链**走的：路由只把路径放进载荷；
    上传发生（假 client 记一笔）、远端那个名字被注入提交格式。"""
    built = harness(
        _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file())),
        api=_API_WITH_IMAGE,
        manifest=_MANIFEST_WITH_IMAGE,
    )
    reference = built.root / "ws" / "assets" / "cat.png"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_bytes(b"\x89PNG-ref")
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"image_paths": ["assets/cat.png"]})

    assert response.status_code == 200
    assert len(built.fake.uploaded) == 1
    assert Path(built.fake.uploaded[0][0]).name == "cat.png"
    # 2026-10-17 订正（原先断言 `["hub-echo-cat.png"]`）：引擎 `630db25d` 起把
    # **单元素**参考桶解包成字符串（`comfyui_engine._reference_params`：多件才保留
    # 列表）——LoadImage.image 吃单字符串，列表会被 ComfyUI 400 拒。本断言跟着引擎
    # 的真行为走；这条用例当时没跟改，是存量红，不是本次 fl2v 改动引入的。
    assert built.fake.submitted[0]["3"]["inputs"]["image"] == "hub-echo-cat.png"


def test_参考图传远端失败_502(
    harness: Callable[..., _Harness], client: Any
) -> None:
    """上传那一发炸了 ⇒ 502（与上传口同一族的语义），**不发活**。"""
    fake = _FakeClient(
        upload_error=ComfyUIHTTPError("上传失败（本件摆的）", 500, "<html>boom</html>")
    )
    built = harness(fake, api=_API_WITH_IMAGE, manifest=_MANIFEST_WITH_IMAGE)
    reference = built.root / "ws" / "assets" / "cat.png"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_bytes(b"\x89PNG-ref")
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"image_paths": ["assets/cat.png"]})

    assert response.status_code == 502
    assert response.json()["code"] == "REFERENCE_UPLOAD_FAILED"
    assert "上传失败（本件摆的）" in response.json()["message"]
    assert fake.submitted == []


def test_参考图不是数组_400(harness: Callable[..., _Harness], client: Any) -> None:
    """形状不对在引擎第 1 步就被拦（`reference-paths-unsupported`）⇒ 400。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"image_paths": "assets/cat.png"})

    assert response.status_code == 400
    assert fake.submitted == []


# ── 5. 404：库里没有这一条 ──────────────────────────────────────────────


def test_404_工作流不在库里(harness: Callable[..., _Harness], client: Any) -> None:
    """判据取"库列出的 id 集合"（与 A1 详情路由同一判据）⇒ 同码同句，且**不发活**。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake, write_workflow=False)
    test_client = client(built.app)

    response = test_client.post(RUN_URL_PREFIX + "没有这条/run", json={})

    assert response.status_code == 404
    assert response.json() == WORKFLOW_NOT_FOUND_LITERAL
    assert fake.submitted == []


# ── 6. 400：注入失败 / count / overrides 形状 ───────────────────────────


def test_400_注入失败_带出库层原话(harness: Callable[..., _Harness], client: Any) -> None:
    """参数找不到落点 ⇒ 400 `WORKFLOW_UNUSABLE`，消息＝库层判词原样（含那个名字）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"overrides": {"9.steps": 1}})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "WORKFLOW_UNUSABLE"
    assert "9.steps" in body["message"]
    assert fake.submitted == []


@pytest.mark.parametrize("value", [0, 51, "2", 1.5, True, [], {}])
def test_400_count域外_消息逐字固定(
    harness: Callable[..., _Harness], client: Any, value: Any
) -> None:
    """`count` 不是 1..50 的整数 ⇒ 400，消息等于固定文案。`true` 不算整数（布尔按非整数处置）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"count": value})

    assert response.status_code == 400
    assert response.json() == {"code": "COUNT_INVALID", "message": COUNT_INVALID_LITERAL}
    assert fake.submitted == []


@pytest.mark.parametrize("value", [1, 1.0, None])
def test_count合法值照跑(harness: Callable[..., _Harness], client: Any, value: Any) -> None:
    """`1` / `1.0` / `null`（`?? 1` 把 null 当没给）都按一条跑。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"count": value})

    assert response.status_code == 200
    assert len(fake.submitted) == 1


def test_400_count大于1_显式拒绝不静默降级(
    harness: Callable[..., _Harness], client: Any
) -> None:
    """★ 当前只支持一条：`count: 2` 是 **400**，不是"悄悄只跑一条"。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"count": 2})

    assert response.status_code == 400
    body = response.json()
    assert body["code"] == "COUNT_UNSUPPORTED"
    assert "count" in body["message"]
    assert fake.submitted == []


@pytest.mark.parametrize("value", [[], "x", 5, None])
def test_400_overrides不是对象_消息逐字固定(
    harness: Callable[..., _Harness], client: Any, value: Any
) -> None:
    """数组 / 字符串 / 数 / `null` 都不是对象 ⇒ 400，消息等于固定文案。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"overrides": value})

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": OVERRIDES_INVALID_LITERAL,
    }
    assert fake.submitted == []


def test_overrides_空表放行(harness: Callable[..., _Harness], client: Any) -> None:
    """★ `{}` ＝"没拧任何旋钮" ⇒ 照跑，提交格式原样。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={"overrides": {}})

    assert response.status_code == 200
    assert fake.submitted[0]["3"]["inputs"] == {"steps": 20, "cfg": 7.0, "seed": 1}


def test_400_body不是合法JSON(harness: Callable[..., _Harness], client: Any) -> None:
    """body 解不开 ⇒ 400 `INVALID_REQUEST`。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(
        RUN_URL,
        content=b"{not json at all",
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_REQUEST"
    assert fake.submitted == []


# ── 7b. ★ 解析层三层（标量 body）────────────────────────────────────────


@pytest.mark.parametrize("raw", [b"null", b'"x"', b"5", b"true"])
def test_400_标量body_解析层(
    harness: Callable[..., _Harness], client: Any, raw: bytes
) -> None:
    """★ 标量 body（`null`／串／数／布尔）：解析层就 400（`workflow_run._read_body_object`
    只收对象／数组，标量在**取键那一步之前**就被拒）——**根本到不了路由的取键那一步**。

    不许把它当"没给键"照跑：那是"坏 body 也白发一发真活"（云端真烧算力、账本真起一条）。
    """
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(
        RUN_URL, content=raw, headers={"content-type": "application/json"}
    )

    assert response.status_code == 400
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "request body must be a JSON object",
    }
    assert fake.submitted == []


def test_数组body_照跑(harness: Callable[..., _Harness], client: Any) -> None:
    """数组**过得了**解析层（首字符 `[`）——取键全落空，按"一个键都没给"处置
    ⇒ **照跑**（与标量不同处置）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(
        RUN_URL, content=b"[1, 2]", headers={"content-type": "application/json"}
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "task_id": _PROMPT_ID}
    assert len(fake.submitted) == 1
    # 没有键被读到 ⇒ 交上去的是工作流原样
    assert fake.submitted[0]["3"]["inputs"] == {"steps": 20, "cfg": 7.0, "seed": 1}


def test_空body_照跑(harness: Callable[..., _Harness], client: Any) -> None:
    """空 body：解析层按 `{}` 处置（`workflow_run._read_body_object`）⇒ 照跑（＝没给键）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL)

    assert response.status_code == 200
    assert response.json() == {"ok": True, "task_id": _PROMPT_ID}
    assert len(fake.submitted) == 1
    assert fake.submitted[0]["3"]["inputs"] == {"steps": 20, "cfg": 7.0, "seed": 1}


# ── 7. 宽收：多余键原样不读 ─────────────────────────────────────────────


def test_宽收_多余键不报400(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """★ 这条 body 不收未知字段闸：多给的键**一个都不读**，
    工作流仍按**路径**里那一个跑（body 里的 `workflow_id` 不认）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()), gate=gate)
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(
        RUN_URL,
        json={
            "workflow_id": "别的",
            "source_node_id": "node-9",
            "inputs": [{"node_id": "3", "parameter": "steps", "value": 1}],
            "input_values": [{"node_id": "3", "parameter": "steps", "value": 2}],
            "input_bindings": [],
            "repair_operations": [],
            "expected_source_sha256": "0" * 64,
            "target": "new",
            "session_id": "s-1",
            "随便一个键": {"a": 1},
        },
    )

    assert response.status_code == 200
    assert response.json() == {"ok": True, "task_id": _PROMPT_ID}
    # 交上去的载荷只有那两格（多给的键一个都没进；`params` 只在给了 overrides 时才出现）
    assert built.active_records()[0]["request"] == {"backend": "comfyui", "model_id": _WORKFLOW_ID}
    assert fake.submitted[0]["3"]["inputs"] == {"steps": 20, "cfg": 7.0, "seed": 1}
    gate.set()


# ── 8. 502 / 503：发活失败与未接 ────────────────────────────────────────


def test_502_发活状态未知_原话带上(harness: Callable[..., _Harness], client: Any) -> None:
    """发活那一发状态未知（传输断/超时）⇒ 502 `SUBMIT_STATUS_UNKNOWN`，消息带上引擎的判词。"""
    fake = _FakeClient(submit_error=ComfyUITimeoutError("发活读超时（本件摆的）"))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={})

    assert response.status_code == 502
    body = response.json()
    assert body["code"] == "SUBMIT_STATUS_UNKNOWN"
    assert body["retryable"] is False
    assert "发活读超时（本件摆的）" in body["message"]
    assert built.active_records() == []


def test_503_账本预检不过(harness: Callable[..., _Harness], client: Any) -> None:
    """盘面自判 unknown（在途账本那份坏了）⇒ 引擎**不发活**（fail-closed）⇒ 503。
    ★ 造的是**盘面故障**，不是替身。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    broken = built.ledger.active_path
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{ 这不是合法 JSON", encoding="utf-8")
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={})

    assert response.status_code == 503
    assert response.json()["code"] == "RECORD_PREFLIGHT_FAILED"
    assert fake.submitted == []


def test_503_挂点没接() -> None:
    """这台 app 上没接引擎 ⇒ 503（不是 500、更不是静默 200）。"""
    app = FastAPI()
    app.include_router(workflow_run_router)
    with TestClient(app) as test_client:
        response = test_client.post(RUN_URL, json={})

    assert response.status_code == 503
    assert response.json()["code"] == "ENGINE_NOT_WIRED"


def test_503_引擎没带账本(harness: Callable[..., _Harness], client: Any) -> None:
    """★ 没有账本 ⇒ "提交即回 + A4 可查"不成立 ⇒ 503（与 A4 那条口同一判据）。"""
    fake = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(_file()))
    built = harness(fake)
    built.engine.ledger = None
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={})

    assert response.status_code == 503
    assert response.json()["code"] == "ENGINE_NOT_WIRED"
    assert fake.submitted == []


# ── 9. retryable 分流（审查记录 2026-10-07 B-3）──────────────────────


def test_失败面_retryable_按引擎码全表分流() -> None:
    """★ B-3：agent 靠结构化信号决定重不重试，不许让它猜状态码。

    逐格语义（判据＝引擎侧真行为，`comfyui_engine.py`）：

    | 引擎码 | retryable | 为什么 |
    |---|---|---|
    | 载荷/模型/工作流/参考路径四族 400 | False | 请求本身错，重试原样再错 |
    | SUBMIT_REJECTED | True | 云端**明确拒收**＝没接活，重试安全 |
    | SUBMIT_TRANSPORT | **False** | 传输断＝云端接没接**不明**，盲目重试可能双份算力 |
    | BAD_PROMPT_ID | **False** | 活可能已发出（id 拿不回≠没发出） |
    | REFERENCE_UPLOAD | True | 参考图都传不上去，主活未提交 |
    | RECORD_PREFLIGHT_FAILED | True | 预检在发活**之前**，活没出过门 |
    | RECORD_PERSIST_FAILED | True | 云端任务已请求取消**并得到确认**（`comfyui_engine.py` 的 `_resolve_untracked_task`），重试安全 |
    | 未登记码 | False | 按最保守处置 |
    """
    import json as _json

    from server.routers.workflow_run import (
        ERROR_CODE_BAD_PROMPT_ID,
        ERROR_CODE_INVALID_PAYLOAD,
        ERROR_CODE_MODEL_ID_MISSING,
        ERROR_CODE_RECORD_PERSIST_FAILED,
        ERROR_CODE_RECORD_PREFLIGHT_FAILED,
        ERROR_CODE_REFERENCE_PATHS,
        ERROR_CODE_REFERENCE_UPLOAD,
        ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED,
        ERROR_CODE_SUBMIT_REJECTED,
        ERROR_CODE_SUBMIT_TRANSPORT,
        ERROR_CODE_WORKFLOW_UNUSABLE,
        _engine_failure_response,
    )

    expectations = {
        ERROR_CODE_INVALID_PAYLOAD: False,
        ERROR_CODE_MODEL_ID_MISSING: False,
        ERROR_CODE_WORKFLOW_UNUSABLE: False,
        ERROR_CODE_REFERENCE_PATHS: False,
        ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED: False,
        ERROR_CODE_SUBMIT_REJECTED: True,
        ERROR_CODE_SUBMIT_TRANSPORT: False,
        ERROR_CODE_BAD_PROMPT_ID: False,
        ERROR_CODE_REFERENCE_UPLOAD: True,
        ERROR_CODE_RECORD_PREFLIGHT_FAILED: True,
        ERROR_CODE_RECORD_PERSIST_FAILED: True,
    }
    for error_code, expected in expectations.items():
        response = _engine_failure_response(
            {"error_code": error_code, "error": f"probe:{error_code}"}
        )
        body = _json.loads(response.body)
        assert body["retryable"] is expected, (
            f"{error_code} 的 retryable 应为 {expected}，实得 {body.get('retryable')!r}"
        )


def test_失败面_retryable_未登记码按最保守处置() -> None:
    import json as _json

    from server.routers.workflow_run import _engine_failure_response

    response = _engine_failure_response(
        {"error_code": "NOT_IN_TABLE", "error": "probe"}
    )
    body = _json.loads(response.body)
    assert body["retryable"] is False
    assert body["code"] == "INTERNAL_ERROR"


def test_失败面_retryable_真出网(harness: Callable[..., _Harness], client: Any) -> None:
    """集成一格：传输失败经 HTTP 出网时 retryable 字段真的在体里（防构造点脱节）。"""
    fake = _FakeClient(submit_error=ComfyUITimeoutError("发活读超时（本件摆的）"))
    built = harness(fake)
    test_client = client(built.app)

    response = test_client.post(RUN_URL, json={})

    assert response.status_code == 502
    assert response.json()["retryable"] is False, (
        "SUBMIT_TRANSPORT（接没接不明）必须挡住 agent 的盲目重试（B-3 回归）"
    )


# ══════════════════════════════════════════════════════════════════════
# 10. P-95 提交幂等：12 格回归
# ══════════════════════════════════════════════════════════════════════

IMAGE_SUBMIT_URL = "/api/generate/image/submit"
VIDEO_SUBMIT_URL = "/api/generate/video/submit"
_IDEMPOTENCY_FILE = Path(".stardust") / "submit-idempotency.json"


def _idempotency_records(built: _Harness) -> dict[str, dict[str, Any]]:
    """读工作区里的幂等台账（测试侧只读盘；不 import 被测存储的私有实现）。"""
    path = built.ledger.workspace_dir / _IDEMPOTENCY_FILE
    if not path.exists():
        return {}
    envelope = json.loads(path.read_text(encoding="utf-8"))
    return dict(envelope["records"])


def _expire_idempotency_records(built: _Harness) -> None:
    """把台账里每条的 `created_at` 拨到很久以前，用来钉派生键 TTL 的窗外那一格。"""
    path = built.ledger.workspace_dir / _IDEMPOTENCY_FILE
    envelope = json.loads(path.read_text(encoding="utf-8"))
    for record in envelope["records"].values():
        record["created_at"] = "2000-01-01T00:00:00+00:00"
    path.write_text(json.dumps(envelope, ensure_ascii=False), encoding="utf-8")


async def _await_until(
    predicate: Callable[[], bool], *, timeout: float = 10.0
) -> None:
    """异步版 `_wait_for`：并发用例里不能拿同步 sleep 堵住事件循环。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("等超时：条件没在预算内成立")


def test_幂等_顺序重复同payload_上游1发_同task_id(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 1：同键同载荷顺序两发 ⇒ 上游恰 1 发、同一 task_id、账本 1 条、长尾 1 次。"""
    fake = _FakeClient(
        submit_result=_submit_ok("p-seq"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake)
    test_client = client(built.app)
    headers = {"Idempotency-Key": "seq-key"}
    body = {"overrides": {"3.steps": 33}}

    first = test_client.post(RUN_URL, json=body, headers=headers)
    second = test_client.post(RUN_URL, json=body, headers=headers)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json() == second.json() == {"ok": True, "task_id": "p-seq"}
    assert len(fake.submitted) == 1
    records = _idempotency_records(built)
    assert len(records) == 1, records
    assert next(iter(records.values()))["status"] == "submitted", records
    assert [record["taskId"] for record in built.active_records()] == ["p-seq"]

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])
    assert fake.waits_done == 1


def test_幂等_不同payload_两次新任务(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 2：payload 变一格（steps）⇒ 不同键、不同 task_id、上游 2 发。"""
    fake = _FakeClient(
        submit_result=_submit_ok("p-a"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake)
    test_client = client(built.app)

    first = test_client.post(RUN_URL, json={"overrides": {"3.steps": 33}})
    fake.submit_result = _submit_ok("p-b")
    second = test_client.post(RUN_URL, json={"overrides": {"3.steps": 34}})

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["task_id"] == "p-a"
    assert second.json()["task_id"] == "p-b"
    assert len(fake.submitted) == 2

    gate.set()
    _wait_for(lambda: len(fake.downloaded) == 2)
    _wait_for(lambda: built.active_records() == [])


def test_幂等_并发双击_上游1发_同task_id(
    harness: Callable[..., _Harness], gate: threading.Event
) -> None:
    """格 3：并发同键双提交 ⇒ 上游恰 1 发、两端同 task_id、不挂死。"""
    submit_gate = threading.Event()
    fake = _FakeClient(
        submit_result=_submit_ok("p-double"),
        poll_result=_poll_done(_file()),
        gate=gate,
        submit_gate=submit_gate,
    )
    built = harness(fake)
    headers = {"Idempotency-Key": "double-key"}
    body = {"overrides": {"3.steps": 33}}

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=built.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as async_client:
            try:
                first_task = asyncio.create_task(
                    async_client.post(RUN_URL, json=body, headers=headers)
                )
                await _await_until(lambda: len(fake.submitted) == 1)
                second_task = asyncio.create_task(
                    async_client.post(RUN_URL, json=body, headers=headers)
                )
                # 让第二发真的走到 per-key 闸上，再放第一发过提交点。
                await asyncio.sleep(0.2)
                submit_gate.set()
                first, second = await asyncio.gather(first_task, second_task)

                assert first.status_code == 200, first.text
                assert second.status_code == 200, second.text
                assert first.json() == second.json() == {
                    "ok": True,
                    "task_id": "p-double",
                }
                assert len(fake.submitted) == 1

                gate.set()
                await _await_until(
                    lambda: fake.waits_done == 1 and not built.active_records()
                )
            finally:
                # 用例失败也不许把线程门/长尾门永远关着（否则收尾会死等）。
                submit_gate.set()
                gate.set()

    asyncio.run(scenario())


def test_幂等_拒收后同键重试_失败不消耗键(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 4：4xx 明确拒收不消耗键；改好上游后同键可成功，失败不缓存成假成功。"""
    fake = _FakeClient(
        submit_result=_submit_fail(400, "发活被拒（本件摆的）"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake)
    test_client = client(built.app)
    headers = {"Idempotency-Key": "retry-rejected"}
    body = {"overrides": {"3.steps": 33}}

    first = test_client.post(RUN_URL, json=body, headers=headers)
    assert first.status_code == 502, first.text
    assert first.json()["code"] == "SUBMIT_FAILED"
    assert first.json()["retryable"] is True

    fake.submit_result = _submit_ok("p-after-reject")
    second = test_client.post(RUN_URL, json=body, headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["task_id"] == "p-after-reject"
    assert len(fake.submitted) == 2
    assert next(iter(_idempotency_records(built).values()))["status"] == "submitted"

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])


def test_幂等_未知态不缓存_同键可重试(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 5：传输断/5xx 的 unknown 不缓存；同键重试可重新发活。"""
    fake = _FakeClient(
        submit_error=ComfyUITimeoutError("发活读超时（本件摆的）"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake)
    test_client = client(built.app)
    headers = {"Idempotency-Key": "retry-unknown"}
    body = {"overrides": {"3.steps": 33}}

    first = test_client.post(RUN_URL, json=body, headers=headers)
    assert first.status_code == 502, first.text
    assert first.json()["code"] == "SUBMIT_STATUS_UNKNOWN"
    assert first.json()["retryable"] is False

    fake.submit_error = None
    fake.submit_result = _submit_ok("p-after-unknown")
    second = test_client.post(RUN_URL, json=body, headers=headers)
    assert second.status_code == 200, second.text
    assert second.json()["task_id"] == "p-after-unknown"
    assert len(fake.submitted) == 2

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])


def test_幂等_带参考图_第二次不再上传发活(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 6：随机远端上传名不进键；同载荷第二发不再上传、不再 /prompt。"""
    fake = _FakeClient(
        submit_result=_submit_ok("p-ref"),
        poll_result=_poll_done(_file()),
        gate=gate,
        upload_name="hub-random-1.png",
    )
    built = harness(fake, api=_API_WITH_IMAGE, manifest=_MANIFEST_WITH_IMAGE)
    reference = built.root / "ws" / "assets" / "cat.png"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_bytes(b"\x89PNG-ref")
    test_client = client(built.app)
    body = {"image_paths": ["assets/cat.png"]}

    first = test_client.post(RUN_URL, json=body)
    second = test_client.post(RUN_URL, json=body)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["task_id"] == second.json()["task_id"] == "p-ref"
    assert len(fake.uploaded) == 1
    assert len(fake.submitted) == 1
    assert len(_idempotency_records(built)) == 1

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])


def test_幂等_同路径参考内容变更_仍按路径身份重放(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 7：路径即身份——同路径文件内容变了仍命中旧键，第二发不重发。"""
    fake = _FakeClient(
        submit_result=_submit_ok("p-path-identity"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake, api=_API_WITH_IMAGE, manifest=_MANIFEST_WITH_IMAGE)
    reference = built.root / "ws" / "assets" / "cat.png"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_bytes(b"\x89PNG-first")
    test_client = client(built.app)
    body = {"image_paths": ["assets/cat.png"]}

    first = test_client.post(RUN_URL, json=body)
    reference.write_bytes(b"\x89PNG-second")
    second = test_client.post(RUN_URL, json=body)

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["task_id"] == second.json()["task_id"] == "p-path-identity"
    assert len(fake.uploaded) == 1
    assert len(fake.submitted) == 1

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])


def test_幂等_路由隔离_同key三条口不共享(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 8：同一调用方键在 A3 / image / video 三条口上各成一段，3 条任务。"""
    fake = _FakeClient(
        submit_result=_submit_ok("p-route-1"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    api = {
        "3": {
            "class_type": "KSampler",
            "inputs": {"steps": 20, "cfg": 7.0, "seed": 1, "prompt": "none"},
        }
    }
    manifest = {
        "title": "路由隔离探针",
        "media_type": "video",
        "params": {"prompt": {"node": "3", "input": "prompt"}},
    }
    built = harness(
        fake,
        include_generation=True,
        workflow_id="h3_t2v",
        api=api,
        manifest=manifest,
    )
    test_client = client(built.app)
    headers = {"Idempotency-Key": "same-key"}
    run_url_h3 = RUN_URL_PREFIX + "h3_t2v/run"

    first = test_client.post(
        run_url_h3, json={"overrides": {"3.steps": 33}}, headers=headers
    )
    fake.submit_result = _submit_ok("p-route-2")
    second = test_client.post(
        IMAGE_SUBMIT_URL,
        json={
            "backend": "nano_banana",
            "model_id": "h3_t2v",
            "prompt": "一只猫",
            "filename": "cat.png",
        },
        headers=headers,
    )
    fake.submit_result = _submit_ok("p-route-3")
    third = test_client.post(
        VIDEO_SUBMIT_URL,
        json={"backend": "minimax", "model_id": "h3_t2v", "filename": "clip.mp4"},
        headers=headers,
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 201, second.text
    assert third.status_code == 201, third.text
    assert first.json()["task_id"] == "p-route-1"
    assert second.json()["task_id"] == "p-route-2"
    assert third.json()["task_id"] == "p-route-3"
    assert len(fake.submitted) == 3
    assert len(_idempotency_records(built)) == 3

    gate.set()
    _wait_for(lambda: len(fake.downloaded) == 3)
    _wait_for(lambda: built.active_records() == [])


def test_幂等_派生键TTL_窗口内重放_窗口外新任务(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 9：派生键 completed 在 TTL 内重放；拨旧 created_at 后同载荷按新任务发。"""
    fake = _FakeClient(
        submit_result=_submit_ok("p-ttl-1"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake)
    test_client = client(built.app)
    body = {"overrides": {"3.steps": 33}}

    first = test_client.post(RUN_URL, json=body)
    assert first.status_code == 200, first.text
    assert first.json()["task_id"] == "p-ttl-1"

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])
    _wait_for(
        lambda: next(iter(_idempotency_records(built).values()))["status"]
        == "completed"
    )

    second = test_client.post(RUN_URL, json=body)
    assert second.status_code == 200, second.text
    assert second.json()["task_id"] == "p-ttl-1"
    assert len(fake.submitted) == 1

    _expire_idempotency_records(built)
    fake.submit_result = _submit_ok("p-ttl-2")
    third = test_client.post(RUN_URL, json=body)
    assert third.status_code == 200, third.text
    assert third.json()["task_id"] == "p-ttl-2"
    assert len(fake.submitted) == 2

    _wait_for(lambda: len(fake.downloaded) == 2)
    _wait_for(lambda: built.active_records() == [])


def test_幂等_键规范化_键序与路径写法(
    harness: Callable[..., _Harness], client: Any, gate: threading.Event
) -> None:
    """格 10：JSON 键序、反斜杠与 `/` 路径写法都归一到同一个键。"""
    api = {
        "3": {
            "class_type": "LoadImage",
            "inputs": {"image": "none.png", "steps": 20, "cfg": 7.0},
        }
    }
    manifest = {
        "title": "规范化探针",
        "media_type": "video",
        "params": {"image_paths": {"node": "3", "input": "image"}},
    }
    fake = _FakeClient(
        submit_result=_submit_ok("p-norm"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built = harness(fake, api=api, manifest=manifest)
    reference = built.root / "ws" / "assets" / "cat.png"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_bytes(b"\x89PNG-norm")
    test_client = client(built.app)

    first = test_client.post(
        RUN_URL,
        json={
            "params": {"steps": 20, "cfg": 7.0},
            "image_paths": ["assets/cat.png"],
        },
    )
    second = test_client.post(
        RUN_URL,
        json={
            "image_paths": ["assets\\cat.png"],
            "params": {"cfg": 7.0, "steps": 20},
        },
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["task_id"] == second.json()["task_id"] == "p-norm"
    assert len(fake.uploaded) == 1
    assert len(fake.submitted) == 1
    assert len(_idempotency_records(built)) == 1

    gate.set()
    _wait_for(lambda: fake.downloaded == [_file()])
    _wait_for(lambda: built.active_records() == [])


def test_幂等_首发生效前失败_并发第二发_锁释放(
    harness: Callable[..., _Harness], gate: threading.Event
) -> None:
    """格 11：首发 4xx 失败时并发第二发；锁在 finally 释放，第二发可成功。"""
    submit_gate = threading.Event()
    fake = _FakeClient(
        submit_results=[
            _submit_fail(400, "发活被拒（本件摆的）"),
            _submit_ok("p-second"),
        ],
        poll_result=_poll_done(_file()),
        gate=gate,
        submit_gate=submit_gate,
    )
    built = harness(fake)
    headers = {"Idempotency-Key": "fail-then-second"}
    body = {"overrides": {"3.steps": 33}}

    async def scenario() -> None:
        transport = httpx.ASGITransport(app=built.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as async_client:
            try:
                first_task = asyncio.create_task(
                    async_client.post(RUN_URL, json=body, headers=headers)
                )
                await _await_until(lambda: len(fake.submitted) == 1)
                second_task = asyncio.create_task(
                    async_client.post(RUN_URL, json=body, headers=headers)
                )
                await asyncio.sleep(0.2)
                submit_gate.set()
                first, second = await asyncio.gather(first_task, second_task)

                assert first.status_code == 502, first.text
                assert first.json()["code"] == "SUBMIT_FAILED"
                assert first.json()["retryable"] is True
                assert second.status_code == 200, second.text
                assert second.json()["task_id"] == "p-second"
                assert len(fake.submitted) == 2

                gate.set()
                await _await_until(
                    lambda: fake.waits_done == 1 and not built.active_records()
                )
            finally:
                submit_gate.set()
                gate.set()

    asyncio.run(scenario())


def test_幂等_新app实例_同工作区_显式键持久重放(
    harness: Callable[..., _Harness], gate: threading.Event
) -> None:
    """格 12：新 app 实例读同一工作区台账；显式键 completed 仍回同一 task_id。"""
    fake1 = _FakeClient(
        submit_result=_submit_ok("p-restart"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built1 = harness(fake1)
    headers = {"Idempotency-Key": "restart-key"}
    body = {"overrides": {"3.steps": 33}}

    with TestClient(built1.app) as first_client:
        first = first_client.post(RUN_URL, json=body, headers=headers)
        assert first.status_code == 200, first.text
        assert first.json()["task_id"] == "p-restart"
        gate.set()
        _wait_for(lambda: fake1.downloaded == [_file()])
        _wait_for(lambda: built1.active_records() == [])
        _wait_for(
            lambda: next(iter(_idempotency_records(built1).values()))["status"]
            == "completed"
        )

    fake2 = _FakeClient(
        submit_result=_submit_ok("p-should-not-submit"),
        poll_result=_poll_done(_file()),
        gate=gate,
    )
    built2 = harness(fake2)
    with TestClient(built2.app) as second_client:
        second = second_client.post(RUN_URL, json=body, headers=headers)
        assert second.status_code == 200, second.text
        assert second.json() == {"ok": True, "task_id": "p-restart"}

    assert fake2.submitted == []
    assert len(_idempotency_records(built2)) == 1


def test_aimdo失败码经直跑口出400原码(
    harness: Callable[..., _Harness], client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B2：h3-aimdo-size-unsupported 必须原码出网、400、retryable=false。"""
    from engines.comfyui_engine import ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED

    built = harness()
    failure = {
        "ok": False,
        "error": "768P/15s 会触发 aimdo 崩溃，请降低尺寸",
        "error_code": ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED,
    }

    async def _fail(*_args, **_kwargs):
        return None, failure

    monkeypatch.setattr(built.engine, "submit_workflow", _fail)
    response = client(built.app).post(RUN_URL, json={})

    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED
    assert body["retryable"] is False
    assert "aimdo" in body["message"]


def test_aimdo失败码经画布提交口出400原码(
    harness: Callable[..., _Harness], client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """画布提交口与直跑口 wiring 不同；同一 `_engine_failure_response` 必须同码。"""
    from engines.comfyui_engine import ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED

    built = harness(include_generation=True)
    failure = {
        "ok": False,
        "error": "768P/15s 会触发 aimdo 崩溃，请降低尺寸",
        "error_code": ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED,
    }

    async def _fail(*_args, **_kwargs):
        return None, failure

    monkeypatch.setattr(built.engine, "submit_workflow", _fail)
    response = client(built.app).post(
        VIDEO_SUBMIT_URL,
        json={"backend": "minimax", "model_id": "h3_t2v", "filename": "clip.mp4"},
    )

    assert response.status_code == 400, response.text
    body = response.json()
    assert body["code"] == ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED
    assert body["retryable"] is False

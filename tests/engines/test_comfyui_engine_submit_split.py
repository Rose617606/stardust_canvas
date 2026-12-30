r"""ComfyUI 生成的两段缝（`submit_workflow` / `finish_workflow`）——A3 直跑口的落点。

## 两段缝的语义

单入口 `generate_video` 把五步串成一条链：读载荷 → 读库/注入 → 预检/发活/记账 →
等出活 → 取货落盘/回画布/收口。A3 直跑口（`POST /api/comfyui/workflows/{id}/run`）
要求「**提交即回**」：响应带上账本 taskId（＝云端 `prompt_id`），而 `prompt_id` 只有
发活之后才存在。`submit_workflow` 因此只做前半（读载荷 → 读库/注入 → 预检/发活 →
账本 `begin`；记账没成 ⇒ 易失票＋试取消），`finish_workflow` 只做后半
（`_await_and_collect` ＋ `_settle_ledger`）。两段拼接后的回表、落盘与账本状态，
与单入口同场景的结果一致；下方「等价」那几条用同场景两次跑守住这一点。

## 测试面

- 契约：两个口的名字、签名、`WorkflowSubmission` 不可变；
- 切点：提交一回来就有 taskId，而等出活/取货还没发生，账本那条已写下（A4 立刻查得到）；
- 等价：成功一条与失败面（含账本预检不过）逐项比对单入口的结果；
- 记账没成那一路留在前半；P-232 的 200＋node_errors 判失败；P-267 的三类前置
  （运行时未启动／缺模型／缺节点）。

## 一个真网络请求都不发

假 library ＋ 假 client ＋ 假账本（要写盘时用 `tmp_path` 里的真 `GenerationLedger`）。
不监听端口、不碰云端、不往仓库里写任何文件。
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from canvas.group_execution import normalize_group_generation_result_failure
from engines.comfyui_client import (
    ComfyUITimeoutError,
    GenerationState,
    OutputFile,
    PollResult,
    SubmitResult,
)
from engines.comfyui_engine import (
    ComfyUIGenerateEngine,
    WorkflowSubmission,
    submit_idempotency_scope,
)
from engines.generation_ledger import (
    GenerationLedger,
    GenerationLedgerError,
    LedgerHandle,
    MEDIA_TYPE_VIDEO,
)
from engines.workflow_library import Workflow, WorkflowLibraryError

# ── 素材（字面量，不从被测模块 import）──────────────────────────────────

_PROMPT_ID = "p-sub-1"
_MODEL_ID = "w1"
_MEDIA_TYPE = "video"
# 落点模板的两段路径名＋ key 的分隔符。
_TEMPLATE_DIR = "output_files"
_TEMPLATE_SOURCE = "comfyui"
_KEY_SEPARATOR = "\0"

_BASE_API: dict[str, Any] = {"3": {"class_type": "KSampler", "inputs": {"steps": 20}}}


# ── 假件（各自只做到本文件要用到的程度）────────────────────────────────


class _FakeLibrary:
    """假工作流库：记调用；注入回一个**唯一哨兵对象**（供 `is` 判等）。"""

    def __init__(
        self, *, load_error: Exception | None = None, inject_error: Exception | None = None
    ) -> None:
        self.load_error = load_error
        self.inject_error = inject_error
        self.loaded_ids: list[str] = []
        self.injected: list[tuple[str, dict[str, Any]]] = []
        self.injected_result: dict[str, Any] = {"__injected__": "本件只认这一个对象"}

    def load(self, workflow_id: str) -> Workflow:
        self.loaded_ids.append(workflow_id)
        if self.load_error is not None:
            raise self.load_error
        return Workflow(workflow_id=workflow_id, api=_BASE_API, manifest=None)

    def inject(self, workflow: Workflow, params: Mapping[str, Any]) -> dict[str, Any]:
        if self.inject_error is not None:
            raise self.inject_error
        self.injected.append((workflow.workflow_id, dict(params)))
        return self.injected_result


class _FakeClient:
    """假 ComfyUI 客户端：三个口子各记一笔，各带一个开关。

    ★ **没摆回执的口子被调到就 `AssertionError`**——「这一步根本不该发生」的断言靠它咬。
    """

    def __init__(
        self,
        *,
        submit_result: SubmitResult | None = None,
        poll_result: PollResult | None = None,
        submit_error: Exception | None = None,
        upload_error: Exception | None = None,
        wait_error: Exception | None = None,
        interrupt_error: Exception | None = None,
        content: bytes = b"\x89PNG-split-fake",
    ) -> None:
        self.submit_result = submit_result
        self.poll_result = poll_result
        self.submit_error = submit_error
        self.upload_error = upload_error
        self.wait_error = wait_error
        self.interrupt_error = interrupt_error
        self.content = content
        self.submitted: list[Any] = []
        self.uploaded: list[tuple[Any, str | None]] = []
        self.waited: list[str] = []
        self.downloaded: list[OutputFile] = []
        self.interrupted: list[str] = []

    async def submit(self, workflow_api: dict[str, Any]) -> SubmitResult:
        self.submitted.append(workflow_api)
        if self.submit_error is not None:
            raise self.submit_error
        if self.submit_result is None:
            raise AssertionError("假 client：这条用例没摆发活回执")
        return self.submit_result

    async def upload_image(self, path: Any, *, filename: str | None = None) -> Any:
        self.uploaded.append((path, filename))
        if self.upload_error is not None:
            raise self.upload_error
        return SimpleNamespace(name=filename or Path(path).name)

    async def wait(self, prompt_id: str) -> PollResult:
        self.waited.append(prompt_id)
        if self.wait_error is not None:
            raise self.wait_error
        if self.poll_result is None:
            raise AssertionError("假 client：这条用例没摆等出活回执（这一步不该发生）")
        return self.poll_result

    async def interrupt(self, prompt_id: str) -> None:
        self.interrupted.append(prompt_id)
        if self.interrupt_error is not None:
            raise self.interrupt_error

    async def download(self, file: OutputFile) -> bytes:
        self.downloaded.append(file)
        return self.content


class _FakeMaterializer:
    """假协作件（产物回画布）：记一次调用，`outputs` 按**同一对象**记（`is` 判等用）。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def materialize(
        self, *, payload: Mapping[str, Any], prompt_id: str, outputs: Sequence[str]
    ) -> None:
        self.calls.append({"payload": payload, "prompt_id": prompt_id, "outputs": outputs})


class _BrokenPreflightLedger:
    """账本替身：预检抛 ⇒ 前半必须**当场回失败、绝不发活**（fail-closed）。"""

    async def assert_ready_for_submit(self) -> None:
        raise GenerationLedgerError("盘面自判 unknown（本件摆的）")


class _BeginFailsLedger:
    """账本替身：预检过、`begin` 抛 ⇒ 走「易失票＋试取消」那一路。"""

    def __init__(self) -> None:
        self.begun: list[dict[str, Any]] = []

    async def assert_ready_for_submit(self) -> None:
        return None

    async def begin(self, **kwargs: Any) -> Any:
        self.begun.append(kwargs)
        raise GenerationLedgerError("盘上那份坏了（本件摆的）")


def _file(
    filename: str = "cat_00001_.png",
    *,
    subfolder: str = "",
    type: str = "output",
    node_id: str = "1",
    category: str = "images",
) -> OutputFile:
    return OutputFile(
        filename=filename, subfolder=subfolder, type=type, node_id=node_id, category=category
    )


def _submit_ok(prompt_id: str = _PROMPT_ID) -> SubmitResult:
    return SubmitResult(ok=True, prompt_id=prompt_id, error=None, node_errors=None)


# P-232：ComfyUI 校验失败的判词形状——节点 id → errors（含不在可选集里的输入值）
# ＋ dependent_outputs ＋ class_type。P-267 起，`unet_name` 那类**模型缺失**判词
# 单独升级成前置错误（`model-missing`，见下方缺模型一组）；该夹具用一个**不是模型**的
# 枚举输入，专门守 P-232 的"其它校验判词仍判失败并带出判词细节"那一支。
_NODE_ERRORS: dict[str, Any] = {
    "140:127": {
        "errors": [
            {
                "type": "value_not_in_list",
                "message": "Value not in list",
                "details": (
                    "sampler_name: 'euler_ancestral' "
                    "not in ['euler', 'dpmpp_2m']"
                ),
            }
        ],
        "dependent_outputs": ["92"],
        "class_type": "KSampler",
    }
}

# P-267：缺模型那一格的同形判词（`unet_name` 是模型加载器输入名 ⇒ `model-missing`）。
_MISSING_MODEL_NODE_ERRORS: dict[str, Any] = {
    "140:127": {
        "errors": [
            {
                "type": "value_not_in_list",
                "message": "Value not in list",
                "details": (
                    "unet_name: 'minimax_h3_fl2va_pruned_int8_convrot.safetensors' "
                    "not in ['flux3-image-klein-int8-convrot.safetensors']"
                ),
            }
        ],
        "dependent_outputs": ["92"],
        "class_type": "UNETLoader",
    }
}


def _poll_done(*outputs: OutputFile) -> PollResult:
    return PollResult(state=GenerationState.DONE, outputs=outputs, error=None)


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "backend": "comfyui",
        "model_id": _MODEL_ID,
        "params": {"3.steps": 20},
    }
    payload.update(overrides)
    return payload


def _engine(tmp_path: Path, library: Any, client: Any, **kwargs: Any) -> ComfyUIGenerateEngine:
    return ComfyUIGenerateEngine(
        library=library, client=client, output_root=tmp_path, **kwargs
    )  # type: ignore[arg-type]


def _landing_path(root: Path, prompt_id: str, file: OutputFile) -> Path:
    """按约定独立拼出落点（key 五段：prompt_id、节点、类别、子目录、文件名；
    **不** import 实现的私有函数）。"""
    key = _KEY_SEPARATOR.join(
        [prompt_id, file.node_id, file.category, file.subfolder, file.filename]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return root / _TEMPLATE_DIR / _TEMPLATE_SOURCE / prompt_id / digest / file.filename


def _ledger(tmp_path: Path) -> GenerationLedger:
    return GenerationLedger(
        workspace_dir=tmp_path / "ws", queue_root_dir=tmp_path / "hub"
    )


# ── 1. 契约：两个口的名字、签名、返回值形状 ─────────────────────────────


def test_契约_两个口都在且都是协程() -> None:
    """`submit_workflow` / `finish_workflow` 是公开协程（路由要 `create_task` 后半）。"""
    for name in ("submit_workflow", "finish_workflow"):
        method = getattr(ComfyUIGenerateEngine, name, None)
        assert method is not None, f"缺方法 {name}——A3 直跑口就按这两个名字切"
        assert inspect.iscoroutinefunction(method), f"{name} 必须是协程"


def test_契约_签名形参与次序() -> None:
    """形参名与次序也算契约：`submit_workflow(payload, *, media_type)`、
    `finish_workflow(*, payload, submission, recovery=False)`。

    `recovery` 是恢复编排（G-02 4-A）用的开关：恢复期超时要留账而不是按终态清，
    成功要先写缓存再清账。默认 `False` ⇒ 运行期那条链保持现有行为。
    """
    submit = inspect.signature(ComfyUIGenerateEngine.submit_workflow)
    submit_params = list(submit.parameters.values())[1:]
    assert [parameter.name for parameter in submit_params] == ["payload", "media_type"]
    assert submit_params[1].kind is inspect.Parameter.KEYWORD_ONLY

    finish = inspect.signature(ComfyUIGenerateEngine.finish_workflow)
    finish_params = list(finish.parameters.values())[1:]
    assert [parameter.name for parameter in finish_params] == [
        "payload",
        "submission",
        "recovery",
    ]
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY for parameter in finish_params
    )
    assert finish_params[-1].default is False


def test_契约_提交结果是冻的且两格照契约() -> None:
    """`WorkflowSubmission(task_id, handle)`——`task_id` 是**成功那一支才存在**的东西，
    所以它不可变（拿到手就不该被谁改）。"""
    assert [field.name for field in dataclasses.fields(WorkflowSubmission)] == [
        "task_id",
        "handle",
    ]
    submission = WorkflowSubmission(task_id=_PROMPT_ID, handle=None)
    with pytest.raises(dataclasses.FrozenInstanceError):
        submission.task_id = "别的"  # type: ignore[misc]


# ── 2. ★ 切点：提交一回来就拿到 taskId，而链**还没往下走** ────────────────


async def test_切点_提交一回来就有taskId_而等出活取货都还没发生(tmp_path: Path) -> None:
    """这条就是缝的全部意义：`submit_workflow` 返回时
    ①`task_id` 已在手上（＝云端 `prompt_id`）；②`wait` / `download` **一次都没调**；
    ③账本那条已经写下（A4 立刻查得到）。"""
    library = _FakeLibrary()
    # 假 client **故意不摆**等出活回执：调了就 AssertionError。
    client = _FakeClient(submit_result=_submit_ok())
    ledger = _ledger(tmp_path)
    engine = _engine(tmp_path, library, client, ledger=ledger)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert failure is None
    assert submission is not None
    assert submission.task_id == _PROMPT_ID
    # 提交上去的**恰是**注入产物（`is` 判等）
    assert client.submitted == [library.injected_result]
    assert client.submitted[0] is library.injected_result
    # 链还没往下走
    assert client.waited == []
    assert client.downloaded == []
    assert list(tmp_path.glob(f"{_TEMPLATE_DIR}/{_TEMPLATE_SOURCE}/**/*")) == []
    # 账本那条已经写下：taskId 就是交出去的 task_id（A4 认的同一个 id）
    records = await ledger.read_active_records()
    assert [record["taskId"] for record in records] == [_PROMPT_ID]
    assert submission.handle is not None
    assert submission.handle.task_id == _PROMPT_ID


async def test_切点_handle是账本交出来的那一个(tmp_path: Path) -> None:
    """`handle` 直接带出来（后半要靠它收口），不是重新拼一个。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok())
    ledger = _ledger(tmp_path)
    engine = _engine(tmp_path, library, client, ledger=ledger)

    submission, _ = await engine.submit_workflow(_payload(), media_type=MEDIA_TYPE_VIDEO)

    assert isinstance(submission.handle, LedgerHandle)
    assert submission.handle.active_id == f"{MEDIA_TYPE_VIDEO}:{_PROMPT_ID}"


# ── 3. 等价：两段合成 ≡ 单入口（成功一条逐项比对）────────────────────────


async def test_等价_成功一条_两段合成与入口逐字相同(tmp_path: Path) -> None:
    """同场景两次跑：入口一次、两段一次。回表相等、落盘文件字节相等、
    账本都收干净（成功 ⇒ 清两条）。"""
    payload = _payload()
    file = _file()

    entry_root = tmp_path / "entry"
    entry_engine = _engine(
        entry_root,
        _FakeLibrary(),
        _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file)),
    )
    entry_result = await entry_engine.generate_video(payload)

    split_root = tmp_path / "split"
    split_materializer = _FakeMaterializer()
    split_ledger = _ledger(split_root)
    split_engine = _engine(
        split_root,
        _FakeLibrary(),
        _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file)),
        materializer=split_materializer,
        ledger=split_ledger,
    )
    submission, failure = await split_engine.submit_workflow(
        payload, media_type=MEDIA_TYPE_VIDEO
    )
    assert failure is None
    split_result = await split_engine.finish_workflow(payload=payload, submission=submission)

    assert split_result["ok"] is True
    assert split_result["prompt_id"] == entry_result["prompt_id"] == _PROMPT_ID
    # `outputs` 是**绝对路径**：两次跑挂在不同的根下 ⇒ 先各自剥掉自己的根再逐项比。
    assert [Path(item).relative_to(split_root) for item in split_result["outputs"]] == [
        Path(item).relative_to(entry_root) for item in entry_result["outputs"]
    ]
    landed = _landing_path(split_root, _PROMPT_ID, file)
    assert landed.read_bytes() == b"\x89PNG-split-fake"
    assert split_result["outputs"] == [str(landed)]
    # 账本：跑完清干净（成功 ⇒ `_OUTCOME_CLEAR`）
    assert await split_ledger.read_active_records() == []
    assert json.loads(split_ledger.queue_path.read_text(encoding="utf-8"))["records"] == []


async def test_等价_成功一条_两段各干各的那几步(tmp_path: Path) -> None:
    """分工逐项：前半＝load/inject/submit/记账；后半＝wait/download/materialize/收口。
    **两次 load、两次 submit 都不许有**（那是双跑，云端会真烧两份）。"""
    payload = _payload()
    file = _file()
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    materializer = _FakeMaterializer()
    ledger = _ledger(tmp_path)
    engine = _engine(tmp_path, library, client, materializer=materializer, ledger=ledger)

    submission, _ = await engine.submit_workflow(payload, media_type=MEDIA_TYPE_VIDEO)

    assert library.loaded_ids == [_MODEL_ID]
    assert library.injected == [(_MODEL_ID, {"3.steps": 20})]
    assert len(client.submitted) == 1
    assert client.waited == []
    assert materializer.calls == []
    assert await ledger.read_active_records() != []

    await engine.finish_workflow(payload=payload, submission=submission)

    assert client.waited == [_PROMPT_ID]
    assert client.downloaded == [file]
    assert len(materializer.calls) == 1
    call = materializer.calls[0]
    assert call["prompt_id"] == _PROMPT_ID
    assert call["payload"] is payload
    assert call["outputs"] == [str(_landing_path(tmp_path, _PROMPT_ID, file))]
    # 前半的调用记录**一条都没多**
    assert library.loaded_ids == [_MODEL_ID]
    assert len(client.submitted) == 1


# ── 4. 等价：失败面（前半的回表 ≡ 入口的回表；后半一次都不进）─────────────


@dataclass(frozen=True)
class _Scenario:
    """一种失败场景：载荷 ＋ 两个假件的开关（＋要不要账本）。"""

    payload: dict[str, Any]
    library_kwargs: dict[str, Any] = dataclasses.field(default_factory=dict)
    client_kwargs: dict[str, Any] = dataclasses.field(default_factory=dict)
    submit_result: SubmitResult | None = None
    use_ledger: bool = False


_SCENARIOS: dict[str, _Scenario] = {
    "载荷类型": _Scenario(payload=None),  # type: ignore[arg-type]
    "后端不对": _Scenario(payload=_payload(backend="别的")),
    "模型id缺": _Scenario(payload=_payload(model_id="")),
    "提示词不是串": _Scenario(payload=_payload(prompt=5)),
    "参数不是对象": _Scenario(payload=_payload(params=[])),
    "参考图不是数组": _Scenario(payload=_payload(image_paths="a.png")),
    "参考视频项用不了": _Scenario(payload=_payload(video_paths=[123])),
    "读库失败": _Scenario(
        payload=_payload(), library_kwargs={"load_error": WorkflowLibraryError("盘上没这条")}
    ),
    "注入失败": _Scenario(
        payload=_payload(), library_kwargs={"inject_error": WorkflowLibraryError("没落点")}
    ),
    "发活传输错": _Scenario(
        payload=_payload(),
        # 发活那一跳会遇到的是 httpx 的传输超时（读超时）；`ComfyUITimeoutError`
        # 是 `wait` 的等待窗口到点那条死线，判**终态**（见
        # `test_失败_发活窗口超时判词是终态`），别混进"传输错"这一格。
        client_kwargs={"submit_error": httpx.ReadTimeout("发活读超时")},
    ),
    "发活被拒": _Scenario(
        payload=_payload(),
        submit_result=SubmitResult(
            ok=False, prompt_id=None, error="节点 3 报错", node_errors={"3": {}}
        ),
    ),
    # P-232：HTTP 200 ＋ prompt_id ＋ 非空 node_errors。客户端把它算"入队成功"，
    # 但本产品口径是**失败**（单输出工作流的目标输出被校验拒绝＝永远等不到产物）。
    # 摆一份等出活回执：若把这一格判成成功，链会一路走到落盘后才暴露误判。
    "发活200带node_errors": _Scenario(
        payload=_payload(),
        submit_result=SubmitResult(
            ok=True,
            prompt_id=_PROMPT_ID,
            error=None,
            node_errors=_NODE_ERRORS,
            status_code=200,
        ),
        client_kwargs={"poll_result": _poll_done(_file())},
    ),
    "没给prompt_id": _Scenario(payload=_payload(), submit_result=_submit_ok(prompt_id="")),
    "prompt_id不能用": _Scenario(payload=_payload(), submit_result=_submit_ok(prompt_id="../x")),
    "账本预检不过": _Scenario(payload=_payload(), use_ledger=True),
}


async def _run_entry(tmp_path: Path, scenario: _Scenario) -> dict[str, Any]:
    ledger: Any = _BrokenPreflightLedger() if scenario.use_ledger else None
    engine = _engine(
        tmp_path,
        _FakeLibrary(**scenario.library_kwargs),
        _FakeClient(submit_result=scenario.submit_result, **scenario.client_kwargs),
        ledger=ledger,
    )
    return await engine.generate_video(scenario.payload)


@pytest.mark.parametrize("name", sorted(_SCENARIOS))
async def test_等价_失败支_前半回表与入口逐字相同(tmp_path: Path, name: str) -> None:
    """每一条失败：入口的回表 ≡ `submit_workflow` 的失败回表（含 `error_code` 与判词），
    且**提交结果那一格恒为 `None`**、后半一次都不进（`wait` 一次没调）。"""
    scenario = _SCENARIOS[name]
    entry_result = await _run_entry(tmp_path / "entry", scenario)

    client = _FakeClient(submit_result=scenario.submit_result, **scenario.client_kwargs)
    ledger: Any = _BrokenPreflightLedger() if scenario.use_ledger else None
    engine = _engine(
        tmp_path / "split", _FakeLibrary(**scenario.library_kwargs), client, ledger=ledger
    )
    submission, failure = await engine.submit_workflow(
        scenario.payload, media_type=MEDIA_TYPE_VIDEO
    )

    assert entry_result["ok"] is False
    assert submission is None
    assert failure == entry_result
    assert client.waited == []


async def test_失败_发活被拒时不发第二次(tmp_path: Path) -> None:
    """被拒 ⇒ 前半当场回表（`submit-rejected`），账本一条记录都没写。"""
    ledger = _ledger(tmp_path)
    client = _FakeClient(
        submit_result=SubmitResult(ok=False, prompt_id=None, error="被拒了", node_errors=None)
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "submit-rejected"
    assert len(client.submitted) == 1
    assert await ledger.read_active_records() == []


# ── 4b. P-232：200 ＋ prompt_id ＋ 非空 node_errors ＝ 发活失败（产品口径）────


class _RecordingSink:
    """幂等落账口替身：只记事件次序，不落盘（接口与 `SubmitIdempotencySink` 一致）。"""

    def __init__(self) -> None:
        self.events: list[Any] = []
        self.recorded = False

    async def record_pending(self) -> bool:
        self.events.append("pending")
        return True

    async def record_aborted(self) -> bool:
        self.events.append("aborted")
        return True

    async def record_rejected(self) -> bool:
        self.events.append("rejected")
        return True

    async def record_unknown(self) -> bool:
        self.events.append("unknown")
        return True

    async def record_submitted(
        self, task_id: str, *, active_id: str | None, queue_id: str | None
    ) -> bool:
        self.events.append(("submitted", task_id))
        self.recorded = True
        return True


def _node_errors_submit(
    *, prompt_id: str = _PROMPT_ID, node_errors: dict[str, Any] | None = None
) -> SubmitResult:
    return SubmitResult(
        ok=True,
        prompt_id=prompt_id,
        error=None,
        node_errors=_NODE_ERRORS if node_errors is None else node_errors,
        status_code=200,
    )


async def test_失败_200带prompt_id与node_errors判发活被拒_判词带原始文本(
    tmp_path: Path,
) -> None:
    """P-232：ComfyUI 校验不过但回了 200＋prompt_id 时，**不许当成发活成功**。

    判据四格：①交不出 `WorkflowSubmission`；②失败码是"明确拒收"那一格
    （不是 `submit-status-unknown`——校验判词是确定的，重试同一份只会再被拒）；
    ③`node_errors` 的细节（节点 id、类名、不在可选集里的输入值）都在给人看的话里；
    ④不再往下等活（`wait` 一次都不调）。

    ★ P-267 之后这一支**只收"认不出前置"的校验判词**：缺模型/缺节点会先被
    `precondition_from_submit` 认走（文案换成可执行的中文句，不再带 node_errors 细节）。
    """
    client = _FakeClient(submit_result=_node_errors_submit())
    engine = _engine(tmp_path, _FakeLibrary(), client)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["ok"] is False
    assert failure["error_code"] == "submit-rejected"
    # `_submit_error_text` 把 node_errors 整体 json 化：键与细节值都必须活着。
    assert "node_errors" in failure["error"]
    assert "140:127" in failure["error"]
    assert "euler_ancestral" in failure["error"]
    assert client.waited == []
    assert client.downloaded == []


async def test_成功_200带空node_errors不误伤(tmp_path: Path) -> None:
    """边界：`node_errors={}` 是**空判词**，不是失败——正常成功路径必须保持成功。

    单列一条的理由：`{"node_errors": {}}` 是 ComfyUI 成功回体的常见形状；
    判据必须用**真值**（非空字典）而不是 `is not None`——后者会把每一条正常生成
    都误伤成失败，代价比 P-232 的漏判更高。
    """
    client = _FakeClient(
        submit_result=_node_errors_submit(node_errors={}),
        poll_result=_poll_done(_file()),
    )
    ledger = _ledger(tmp_path)
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert failure is None
    assert submission is not None
    assert submission.task_id == _PROMPT_ID
    assert await ledger.read_active_records() != []
    result = await engine.finish_workflow(payload=_payload(), submission=submission)
    assert result["ok"] is True


async def test_失败_node_errors判失败_账本不记账_幂等记拒收不记成功(
    tmp_path: Path,
) -> None:
    """P-232 的账目面：这条路径**不许留下"成功"**。

    - 账本：`_begin_ledger` 在发活成功之后才写；判失败 ⇒ 一条 active 记录都没有
      （A4 不会把一张永远出不了产物的卡报成在途）；
    - 幂等：墓碑 `pending` 必须收口成 `rejected`（不是 `submitted`）——同键重放的
      处置由它决定，留 `pending` 会把人钉在 502「状态未知」上。
    """
    ledger = _ledger(tmp_path)
    client = _FakeClient(submit_result=_node_errors_submit())
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)
    sink = _RecordingSink()

    with submit_idempotency_scope(sink):
        submission, failure = await engine.submit_workflow(
            _payload(), media_type=MEDIA_TYPE_VIDEO
        )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "submit-rejected"
    assert sink.events == ["pending", "rejected"]
    assert sink.recorded is False
    assert await ledger.read_active_records() == []


async def test_失败_发活窗口超时判词是终态(tmp_path: Path) -> None:
    """★ `ComfyUITimeoutError` 是"等待窗口到点"那条死线 ⇒ 判词是**终态**（`terminal`），
    不再算"状态未知"——同一判据的两个消费方（发活这一路；等出活那一路见
    `test_等出活超时是终态失败_账本清掉`）必须给同一个说法，否则回表与账本判词打架。

    ⚠ 别与**读超时**混：发活那一跳会遇到的是 `httpx` 的传输超时，
    它仍走 `status_unknown`——`_SCENARIOS` 里"发活传输错"那一格钉的就是它。
    """
    client = _FakeClient(
        submit_error=ComfyUITimeoutError("等待出活超时：已等 21600.0s、轮询 3 次仍未结束")
    )
    engine = _engine(tmp_path, _FakeLibrary(), client)

    result = await engine.generate_video(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "submit-transport-failed"
    assert result["failure_presentation"] == "terminal"
    assert len(client.submitted) == 1  # 发活那一发确实出去了（只是没等到回执）
    assert client.waited == []


# ── 5. 记账没成那一路：留在前半 ──────────────────────────────────────────


async def test_记账写不进去_取消没确认_前半照跑并交出taskId(tmp_path: Path) -> None:
    """账本写不进、精确取消也没确认 ⇒ **照常往下走**——提交结果照给，`handle` 为
    `None`，taskId 记入 `volatile_task_ids`。"""
    client = _FakeClient(submit_result=_submit_ok(), interrupt_error=RuntimeError("取消没确认"))
    ledger = _BeginFailsLedger()
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert failure is None
    assert submission is not None
    assert submission.task_id == _PROMPT_ID
    assert submission.handle is None
    assert client.interrupted == [_PROMPT_ID]
    assert engine.volatile_task_ids == {_PROMPT_ID}
    assert ledger.begun[0]["task_id"] == _PROMPT_ID


async def test_记账写不进去_取消得到确认_前半回失败且不入后半(tmp_path: Path) -> None:
    """同一支的另一格：取消**得到确认** ⇒ 回 `record-persist-failed`、不再等活
    （等一个已经停了的活是白等）。"""
    client = _FakeClient(submit_result=_submit_ok())
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=_BeginFailsLedger())

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "record-persist-failed"
    assert client.waited == []


# ── 6. P-267：三类前置（运行时未启动／缺模型／缺节点）──────────────────────
#
# 判据与编辑链（P-261）共用同一套：
# - 连接类异常（ConnectError／ConnectTimeout／ProxyError／ConnectionError）⇒ 运行时不可达；
# - ComfyUI 校验判词里的 `value_not_in_list` ⇒ 缺模型；
# - `Cannot execute because node X does not exist` ⇒ 缺节点。
# 文案与错误码复用 `canvas.media_editor.MediaEditPreconditionError`；
# 路由层把这三个码折成 503（`workflow_run._FAILURE_TABLE`）。


async def test_发活连不上_判运行时未启动(tmp_path: Path) -> None:
    """连不上＝请求根本没出门，不是"状态未知"——必须给可执行的启动指引。

    P-267：运行时未启动时，用户应看到启动指引，而不是 httpx 的裸异常文本。
    """
    client = _FakeClient(submit_error=httpx.ConnectError("[Errno 111] Connection refused"))
    engine = _engine(tmp_path, _FakeLibrary(), client)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "runtime-not-running"
    assert "本地运行时未启动或不可达" in failure["error"]
    assert "「环境」页" in failure["error"]
    assert "「启动」" in failure["error"]
    # 用户面不许出现底层异常文本／地址／环境变量名（与编辑链同一口径）。
    surfaced = failure["error"]
    for leaked in ("httpx", "Connection refused", "Errno", "COMFYUI_BASE_URL", "http://"):
        assert leaked not in surfaced
    assert failure.get("failure_presentation") != "status_unknown"
    # 发活那一发在客户端里就断了（`_FakeClient` 记的是"调用过"，不是"送达过"）：
    # 后半一步都不许走。
    assert client.waited == []


async def test_前置失败_画布文案是可执行中文句(tmp_path: Path) -> None:
    """P-267 的用户面：画布取的是 outcome 的 `userMessage`——必须是那句可执行中文。

    单列一条的理由：提交回表正确不等于卡面正确。执行器把失败回表折成画布文案时
    走 `normalize_group_generation_result_failure`（`group_execution.py`），
    卡面显示的是 `userMessage`；这一跳不钉住，"回表改了、卡上还是那句老话"
    就没人发现。
    """
    client = _FakeClient(submit_error=httpx.ConnectError("[Errno 111] Connection refused"))
    engine = _engine(tmp_path, _FakeLibrary(), client)

    _submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert failure is not None
    outcome = normalize_group_generation_result_failure(failure)
    assert outcome["userMessage"] == failure["error"]
    assert outcome["errorStatus"] == "error"
    assert "「环境」页" in outcome["userMessage"]


async def test_发活连不上_幂等记aborted_运行时起来后同键可重试(
    tmp_path: Path,
) -> None:
    """P-267 不许做成"永远 503"：连不上时活没出门 ⇒ 墓碑收口成 `aborted`（键不消耗）。

    `aborted` 在重放决策里直接回 `PROCEED`（`submit_idempotency.decide_replay`）——
    用户启动运行时后用同一个 Idempotency-Key 重试能真的发出去；记 `unknown` 会把人
    钉在"先查任务再重试"上（明明什么都没提交）。
    """
    client = _FakeClient(submit_error=httpx.ConnectError("[Errno 111] Connection refused"))
    engine = _engine(tmp_path, _FakeLibrary(), client)
    sink = _RecordingSink()

    with submit_idempotency_scope(sink):
        submission, failure = await engine.submit_workflow(
            _payload(), media_type=MEDIA_TYPE_VIDEO
        )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "runtime-not-running"
    assert sink.events == ["pending", "aborted"]


async def test_参考素材上传连不上_也判运行时未启动(tmp_path: Path) -> None:
    """参考素材那一发先打远端：连不上同样是运行时不可达，不许漏成"上传失败"。

    Why 单列一条：参考素材在 `client.submit` 之前就发请求（`_reference_params`），
    不在这里拦，"运行时未启动"就会被更早的上传失败抢先分类（P-267 的同类缺口）。
    """
    (tmp_path / "ref.png").write_bytes(b"ref")
    client = _FakeClient(upload_error=httpx.ConnectError("[Errno 111] Connection refused"))
    engine = _engine(tmp_path, _FakeLibrary(), client)

    submission, failure = await engine.submit_workflow(
        _payload(image_paths=["ref.png"]), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "runtime-not-running"
    assert "本地运行时未启动或不可达" in failure["error"]
    assert client.submitted == []


async def test_提交被拒_缺模型_判缺模型(tmp_path: Path) -> None:
    """ComfyUI 的 `value_not_in_list`（`ckpt_name: 'x' not in [...]`）⇒ 缺模型。"""
    client = _FakeClient(
        submit_result=SubmitResult(
            ok=False,
            prompt_id=None,
            error="Prompt outputs failed validation",
            node_errors=_MISSING_MODEL_NODE_ERRORS,
            status_code=400,
        )
    )
    engine = _engine(tmp_path, _FakeLibrary(), client)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "model-missing"
    assert "minimax_h3_fl2va_pruned_int8_convrot.safetensors" in failure["error"]
    assert "模型包" in failure["error"]
    assert "node_errors" not in failure["error"]
    assert "value_not_in_list" not in failure["error"]


async def test_提交200带node_errors_缺模型_同样判缺模型(tmp_path: Path) -> None:
    """200 ＋ `prompt_id` ＋ 非空 `node_errors`（P-232 形状）里的缺模型也升级。"""
    client = _FakeClient(
        submit_result=SubmitResult(
            ok=True,
            prompt_id=_PROMPT_ID,
            error=None,
            node_errors=_MISSING_MODEL_NODE_ERRORS,
            status_code=200,
        )
    )
    engine = _engine(tmp_path, _FakeLibrary(), client)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "model-missing"
    assert "minimax_h3_fl2va_pruned_int8_convrot.safetensors" in failure["error"]
    # 认出前置后不许再等活（活根本不会产出可用结果）。
    assert client.waited == []


async def test_提交被拒_缺节点_判缺节点(tmp_path: Path) -> None:
    """`Cannot execute because node FooBarNode does not exist.` ⇒ 缺节点。"""
    client = _FakeClient(
        submit_result=SubmitResult(
            ok=False,
            prompt_id=None,
            error="Cannot execute because node FooBarNode does not exist.",
            node_errors=None,
            status_code=400,
        )
    )
    engine = _engine(tmp_path, _FakeLibrary(), client)

    submission, failure = await engine.submit_workflow(
        _payload(), media_type=MEDIA_TYPE_VIDEO
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == "node-missing"
    assert "FooBarNode" in failure["error"]
    assert "自建" in failure["error"]
    assert "Cannot execute because" not in failure["error"]

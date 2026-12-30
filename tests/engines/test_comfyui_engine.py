r"""ComfyUI 生成适配器（`src/engines/comfyui_engine.py`）——契约测试。

## 硬规矩：一个真网络请求都不发

本模块连端口都不碰：**假 library ＋ 假 client**（两个都是本文件里的小类），落点写在
`tmp_path` 里。**不监听 6006 / 8188、不碰云端、不往仓库里写一个字节**，也不建默认的
`comfyui-output` 目录（那条兜底只用常量断言，不落盘）。

## 本文件钉住的行为（实现在 `src/engines/comfyui_engine.py`，客户端契约为
`src/engines/comfyui_client.py`）

- 类名 / 三个方法 / 构造签名（`output_root` 三级兜底：参数 → `COMFYUI_OUTPUT_DIR` → 默认目录名）
- `backend` 必须等于 `"comfyui"`，否则回 `unsupported-backend:<值>`
- `model_id` 就是工作流库 id；空 / 缺 ⇒ 回失败
- 提示词 `payload["prompt"]`；`params` **整包**交注入，落点由货单管
- 五步流程（读 → 注入 → 发活 → 等出活 → 逐个取货落盘）
- ★ 落点模板 `<root>/output_files/comfyui/<promptId>/<sha256(key)[:12]>/<filename>`
- `key` 五格 `[promptId, executionNodeId, group, subfolder ?? "", filename]`（`_output_digest`）
- 256MB 上限（`MAX_OUTPUT_BYTES`）
- 成功回 `{ok, prompt_id, outputs}`（多带两键无害）；`src/canvas/group_execution.py` 的
  `CanvasGroupExecutor.run_generator` 只读 `ok`
- 可选协作件 `materializer`（默认 `None` ＝ 旧行为）；**下载成功后**调一次；抛错 ⇒ 整件按失败回表
- materializer 收到的 `outputs` **就是**回给上层那一个对象
- 失败四键语义（`error` 优先 / `error_code` 只作诊断 / `failure_presentation` 定错误态）：
  `src/canvas/group_execution.py` 的 `normalize_failure`、`unwrap_nested_error`、
  `pick_user_message` 收口
- 哪一种失败给 `status_unknown`（传输类 / 5xx / 408 → `status_unknown`；**等出活到上限 →
  终态 `terminal`**；判不了 → 普通错误）
- 三种空 prompt 处置**别统一**（image 空串也带、video 空串省略、audio 空串也带）
- 提示词以参数名 `prompt` 进注入（Director"两处同写"就是一格 `prompt`），注入由
  `src/engines/workflow_library.py` 的 `WorkflowLibrary.inject` 收口
- 参考素材上传（`image_paths`／`video_paths`／`audio_paths` → `ComfyUIClient.upload_image`
  → 注入提交格式）见第 12 节
"""

from __future__ import annotations

import asyncio
import copy
import errno
import hashlib
import inspect
import json
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas.generation_sweep import (
    ACTIVE_GENERATIONS_FILE,
    GENERATION_QUEUE_DIR,
    GENERATION_QUEUE_FILE,
    read_generation_ownership_snapshots,
)
from engines import comfyui_engine as engine_module
from engines import workflow_library as workflow_library_module
from engines.canvas_materializer import CanvasMaterializerError
from engines.comfyui_client import (
    ComfyUIClient,
    ComfyUIClientError,
    ComfyUIHTTPError,
    ComfyUITaskGoneError,
    ComfyUITimeoutError,
    GenerationState,
    OutputFile,
    PollResult,
    SubmitResult,
)
from engines.comfyui_engine import (
    DEFAULT_OUTPUT_ROOT_NAME,
    MAX_OUTPUT_BYTES,
    OUTPUT_ROOT_ENV_VAR,
    TASK_GONE_LAST_ERROR,
    ComfyUIGenerateEngine,
    _output_digest,
)
from engines.generation_ledger import (
    GenerationLedger,
    GenerationLedgerError,
    LedgerHandle,
)
from engines.workflow_library import (
    LandingSpot,
    ParamSpec,
    Workflow,
    WorkflowLibrary,
    WorkflowLibraryError,
    WorkflowManifest,
)


# ── 假件与素材 ──────────────────────────────────────────────────────────


# 一份**提交格式**本体（顶层就是 `{节点id: {class_type, inputs}}`）。
_BASE_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"steps": 20}}
}

#: P-361 的种子夹具：工作流本体里种子仍是占位值（0＝随机，官方模板同义）。
_SEED_API: dict[str, Any] = {
    "3": {"class_type": "KSampler", "inputs": {"seed": 0}}
}

# 落点模板的两段目录（`output_files/comfyui/…`）。
# ★ 这里**故意写字面量**，不 import 实现里的常量——用实现自己的常量去算期望值，
# 等于拿被测对象当考官（模板抄错时两边一起错，测试还是绿的）。
_TEMPLATE_DIR = "output_files"
_TEMPLATE_SOURCE = "comfyui"

# 键分隔符：五格按 `"\0"` 连接（`_output_digest` 的 `KEY_SEPARATOR`）。
_KEY_SEPARATOR = "\0"

_PROMPT_ID = "p-1a2b3c"


class _FakeLibrary:
    """假工作流库：**只**把"被怎么调的"记下来，注入回一个**唯一哨兵对象**。

    Why 回哨兵而不是回一份像样的工作流：第 2 条用例要钉的是"提交上去的**就是**注入的
    产物"（`is` 判等），回一个每次都新建的字典就只能用 `==` 判，而 `==` 对"实现又拷了
    一遍"这种改动是绿的——那正是本文件不许干的事。

    真库的行（读盘 / 拦界面格式 / 参数落哪）不在本文件重复。
    """

    def __init__(
        self,
        api: Any = None,
        *,
        load_error: Exception | None = None,
        inject_error: Exception | None = None,
        manifest: WorkflowManifest | None = None,
    ) -> None:
        self.api = _BASE_API if api is None else api
        self.load_error = load_error
        self.inject_error = inject_error
        # P-361：种子随机化由货单声明驱动；默认 None 保持老用例的行为不变。
        self.manifest = manifest
        self.loaded_ids: list[str] = []
        self.injected: list[tuple[str, dict[str, Any]]] = []
        # 注入产物：一个谁也没见过的字典，供 `is` 判等
        self.injected_result: dict[str, Any] = {"__injected__": "本件只认这一个对象"}

    def load(self, workflow_id: str) -> Workflow:
        self.loaded_ids.append(workflow_id)
        if self.load_error is not None:
            raise self.load_error
        return Workflow(
            workflow_id=workflow_id,
            api=copy.deepcopy(self.api),
            manifest=self.manifest,
        )

    def inject(self, workflow: Workflow, params: dict[str, Any]) -> dict[str, Any]:
        if self.inject_error is not None:
            raise self.inject_error
        self.injected.append((workflow.workflow_id, dict(params)))
        return self.injected_result


class _FakeClient:
    """假 ComfyUI 客户端：发活 / 等出活 / 取货三个口子，各带一个"要不要炸"的开关。

    记下每一次调用（含**炸掉之前**已经收到的载荷）——"没有真的去提交"这种断言靠它咬。
    """

    def __init__(
        self,
        *,
        submit_result: SubmitResult | None = None,
        poll_result: PollResult | None = None,
        submit_error: Exception | None = None,
        wait_error: Exception | None = None,
        download_error: Exception | None = None,
        download_fail_on: str | None = None,
        interrupt_error: Exception | None = None,
        upload_error: Exception | None = None,
        upload_receipt_name: str | None = None,
        content: bytes = b"\x89PNG-fake-bytes",
    ) -> None:
        self.submit_result = submit_result
        self.poll_result = poll_result
        self.submit_error = submit_error
        self.wait_error = wait_error
        self.download_error = download_error
        self.download_fail_on = download_fail_on
        self.interrupt_error = interrupt_error
        # P-517 默认蒙版：上传口的"要不要炸 / 回执叫什么"两个开关；
        # 回执名缺省＝收到的 filename（正常路径不触发"回执不一致"告警）。
        self.upload_error = upload_error
        self.upload_receipt_name = upload_receipt_name
        self.content = content
        self.submitted: list[Any] = []
        self.waited: list[str] = []
        self.downloaded: list[OutputFile] = []
        self.interrupted: list[str] = []
        self.uploaded: list[tuple[Path, Any]] = []
        # 临时文件在上传返回后就被 rmtree ⇒ 必须**上传那一刻**把字节快照下来。
        self.uploaded_contents: list[bytes] = []
        self.closed = 0

    async def upload_image(self, path: Path, *, filename: Any = None) -> Any:
        """上传口（P-517 默认蒙版用）：记调用与上传那一刻的字节，带回执/炸开关。"""
        self.uploaded.append((Path(path), filename))
        self.uploaded_contents.append(Path(path).read_bytes())
        if self.upload_error is not None:
            raise self.upload_error
        name = (
            self.upload_receipt_name
            if self.upload_receipt_name is not None
            else str(filename or "uploaded.png")
        )
        return _FakeReceipt(name=name, subfolder="", type="input")

    async def submit(self, workflow_api: dict[str, Any]) -> SubmitResult:
        self.submitted.append(workflow_api)
        if self.submit_error is not None:
            raise self.submit_error
        if self.submit_result is None:
            raise AssertionError("假 client：这条用例没摆发活回执")
        return self.submit_result

    async def wait(self, prompt_id: str) -> PollResult:
        self.waited.append(prompt_id)
        if self.wait_error is not None:
            raise self.wait_error
        if self.poll_result is None:
            raise AssertionError("假 client：这条用例没摆等出活回执")
        return self.poll_result

    async def interrupt(self, prompt_id: str) -> None:
        """精确取消（`ComfyUIClient.interrupt` 那个口子）：记一笔，带一个"要不要炸"的开关。"""
        self.interrupted.append(prompt_id)
        if self.interrupt_error is not None:
            raise self.interrupt_error

    async def download(self, file: OutputFile) -> bytes:
        self.downloaded.append(file)
        if self.download_error is not None:
            raise self.download_error
        if self.download_fail_on is not None and file.filename == self.download_fail_on:
            raise ComfyUIHTTPError(f"取货失败（filename={file.filename}）", 404, "<html>没有</html>")
        return self.content

    async def aclose(self) -> None:  # ComfyUI 适配器**不该**调它（谁造的谁关）
        self.closed += 1


class _FakeMaterializer:
    """假协作件（产物回画布）：只记"被怎么调的"，带一个"要不要炸"的开关。

    ★ `outputs` **按原对象记下来**（不拷贝）：第 7 条用例要的就是 `is` 判等
    ——ComfyUI 适配器交出去的与回给上层的必须是同一个对象。
    """

    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def materialize(
        self, *, payload: Mapping[str, Any], prompt_id: str, outputs: Sequence[str]
    ) -> None:
        self.calls.append(
            {"payload": payload, "prompt_id": prompt_id, "outputs": outputs}
        )
        if self.error is not None:
            raise self.error


def _file(
    filename: str,
    subfolder: str = "",
    type: str = "output",
    node_id: str = "1",
    category: str = "images",
) -> OutputFile:
    """一个产物引用（`/view` 的三个查询参数 ＋ 落点 digest 要的 `node_id`／`category` 两格）。"""
    return OutputFile(
        filename=filename,
        subfolder=subfolder,
        type=type,
        node_id=node_id,
        category=category,
    )


def _poll_done(*outputs: OutputFile) -> PollResult:
    return PollResult(state=GenerationState.DONE, outputs=outputs, error=None)


def _submit_ok(prompt_id: str = _PROMPT_ID) -> SubmitResult:
    return SubmitResult(ok=True, prompt_id=prompt_id, error=None, node_errors=None)


def _payload(**overrides: Any) -> dict[str, Any]:
    """一份最省的合法载荷（image 那一路：`prompt` 空串也带）。"""
    payload: dict[str, Any] = {
        "backend": "comfyui",
        "model_id": "w1",
        "prompt": "画一只猫",
    }
    payload.update(overrides)
    return payload


def _engine(tmp_path: Path, library: Any, client: Any, **kwargs: Any) -> ComfyUIGenerateEngine:
    return ComfyUIGenerateEngine(
        library=library, client=client, output_root=tmp_path, **kwargs
    )  # type: ignore[arg-type]


def _expected_path(root: Path, prompt_id: str, file: OutputFile) -> Path:
    """独立算一遍落点：`<root>/output_files/comfyui/<promptId>/<sha256(key)[:12]>/<filename>`。

    key 的**五格**是 `[promptId, executionNodeId, group, subfolder ?? "", filename]`
    （`_output_digest`）——这里也**独立**按那五格拼一遍
    （不 import 实现的私有函数），拼错了两边不会一起错。
    """
    key = _KEY_SEPARATOR.join(
        [prompt_id, file.node_id, file.category, file.subfolder, file.filename]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return root / _TEMPLATE_DIR / _TEMPLATE_SOURCE / prompt_id / digest / file.filename


# ── 1. 契约形状（名字与签名都是契约，不许改）────────────────────────────


# `GenerateEngine` Protocol 的三个方法（`src/canvas/group_execution.py` 的 `GenerateEngine`）。
_PROTOCOL_METHODS = ("generate_image", "generate_video", "generate_audio")


def test_契约_三个入口方法齐且都是协程() -> None:
    """Protocol 的三个方法名就是这三个，且都是 `async def`。"""
    for name in _PROTOCOL_METHODS:
        method = getattr(ComfyUIGenerateEngine, name, None)
        assert method is not None, f"缺方法 {name}——画布就按这三个名字调"
        assert inspect.iscoroutinefunction(method), f"{name} 必须是协程"


def test_契约_构造签名的形参与次序照简报() -> None:
    """`(library, client, output_root=None, materializer=None, ledger=None)`
    ——次序也算契约；三个可选件默认都是 `None`（＝旧行为）。"""
    signature = inspect.signature(ComfyUIGenerateEngine.__init__)
    parameters = list(signature.parameters.values())[1:]  # 去掉 self
    assert [parameter.name for parameter in parameters] == [
        "library",
        "client",
        "output_root",
        "materializer",
        "ledger",
    ]
    assert parameters[2].default is None
    assert parameters[3].default is None
    assert parameters[4].default is None


def test_契约_错误类型是ValueError的子类() -> None:
    """`WorkflowLibraryError` 是 `ValueError` 子类——本文件按它 catch。"""
    assert issubclass(WorkflowLibraryError, ValueError)


# ── 2. 正常一条（第 2 条用例：提交的载荷恰是注入后的工作流）──────────────


async def test_正常一条_提交的载荷恰是注入后的工作流(tmp_path: Path) -> None:
    """**恰是**注入后的工作流——用 `is` 判，不是 `==`。"""
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert library.loaded_ids == ["w1"]
    assert len(client.submitted) == 1
    assert client.submitted[0] is library.injected_result
    assert client.waited == [_PROMPT_ID]
    assert client.downloaded == [file]


async def test_正常一条_返回三键且键序照简报(tmp_path: Path) -> None:
    """成功回 `{ok, prompt_id, outputs}`——多带的两键是给下一件的。"""
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert list(result) == ["ok", "prompt_id", "outputs"]
    assert result["ok"] is True
    assert result["prompt_id"] == _PROMPT_ID
    assert result["outputs"] == [str(_expected_path(tmp_path, _PROMPT_ID, file))]


async def test_正常一条_文件真的落到盘上内容一致(tmp_path: Path) -> None:
    """第 5 步的实体：`download` 回的字节**不改一个字节**写进落点文件。"""
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(
        submit_result=_submit_ok(), poll_result=_poll_done(file), content=b"\x89PNG\r\nreal-bytes"
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    landed = Path(result["outputs"][0])
    assert landed.is_file()
    assert landed.read_bytes() == b"\x89PNG\r\nreal-bytes"


async def test_三个入口共用同一条流程(tmp_path: Path) -> None:
    """三个方法只是三个入口——同一份载荷走下来结局一样。

    ★ 三者的**载荷形状**不同，但差别在**调用方**那一侧；
    ComfyUI 这一侧不重新分类，见下一条用例（空 prompt 的三种处置）。
    """
    for method_name in _PROTOCOL_METHODS:
        library = _FakeLibrary()
        file = _file("out.png")
        client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
        engine = _engine(tmp_path, library, client)

        result = await getattr(engine, method_name)(_payload())

        assert result["ok"] is True, f"{method_name} 没跑通"
        assert client.waited == [_PROMPT_ID], f"{method_name} 没去等出活"


# ── 3. 提示词与参数怎么进注入（★ 别自己统一）────────────────────────────


async def test_注入的参数是提示词加货单参数整包(tmp_path: Path) -> None:
    """`params` **整包**交注入；提示词以参数名 `prompt` 一起进去。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload(params={"steps": 30, "size": "1280x720"}))

    assert library.injected == [("w1", {"steps": 30, "size": "1280x720", "prompt": "画一只猫"})]


async def test_params缺失时照常跑且不凭空补键(tmp_path: Path) -> None:
    """`params` 缺 ⇒ 照常跑（载荷里那格本来就不带）。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert library.injected == [("w1", {"prompt": "画一只猫"})]


async def test_空串提示词_货单有落点_照样注入(tmp_path: Path) -> None:
    """★ image 的 `prompt` **空串也带**——不许自作主张省掉。

    ★ 适用面（见下一条）：这条**只在货单声明了 `prompt` 落点时**成立
    ——有落点 ⇒ 空串照带。
    """
    from engines.workflow_library import WorkflowLibrary

    workflows = tmp_path / "wf"
    workflows.mkdir()
    (workflows / "w1.json").write_text(
        json.dumps(
            {"9": {"class_type": "SomeNode", "inputs": {"prompt": "旧的"}}}
        ),
        encoding="utf-8",
    )
    (workflows / "w1.manifest.json").write_text(
        json.dumps({"params": {"prompt": {"node": "9", "input": "prompt"}}}), encoding="utf-8"
    )
    library = WorkflowLibrary(workflows)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload(prompt=""))

    # 真库：注入的是**改过的 api**（不是"注入了什么"的回执）⇒ 直接核那一格
    assert client.submitted[0]["9"]["inputs"]["prompt"] == ""


async def test_空串提示词_货单没落点_跳过(tmp_path: Path) -> None:
    """★ 货单**没有** `prompt` 落点（去背景／图中超分那类纯变换货单）时，
    **空白串＝"没给" ⇒ 跳过**——若照常带上空串，整件会 `workflow-unusable`
    （E 记录-11／-15）。

    判据＝**值**是否为空（不是键在不在），与参考桶"空列表＝没带"同一条口径；
    ★ **非空值仍照旧响亮失败**——有内容却没落点是真错，不许静默丢（工程规范第 7 条）。
    """
    library = _FakeLibrary()  # 默认 `manifest=None` ⇒ 没有 prompt 落点
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload(prompt=""))

    assert library.injected == [("w1", {})]


async def test_载荷没有prompt键时不补空串(tmp_path: Path) -> None:
    """★ video 的空 `prompt` 是**省略**，engine 按调用方给的来——不补一格空串。

    这条与上一条是同一个不变式的两半：`prompt` 在不在载荷里由**调用方**定，
    ComfyUI 这一侧只读、不统一（"别统一"）。
    """
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_video({"backend": "comfyui", "model_id": "w1", "params": {"steps": 8}})

    assert library.injected == [("w1", {"steps": 8})]


async def test_提示词顶掉params里的同名键并留痕(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """两个来源都叫 `prompt` 时：**载荷里那一格赢**（它是画布上那个提示词框），并打警告。

    Why 不静默取一个：这一格差的是"出片内容"，两处都给值时人得知道哪个算数
    ——禁止静默失败（工程规范第 7 条）。
    """
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    with caplog.at_level(logging.WARNING, logger="engines.comfyui_engine"):
        await engine.generate_image(_payload(params={"prompt": "货单里写的", "steps": 1}))

    assert library.injected == [("w1", {"prompt": "画一只猫", "steps": 1})]
    assert any(
        "prompt" in record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    )


async def test_不改动调用方的params字典(tmp_path: Path) -> None:
    """`payload` 是外部输入（画布给的）——适配器读它，**不动它**。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)
    params = {"steps": 30}

    await engine.generate_image(_payload(params=params))

    assert params == {"steps": 30}


# ── 4. 入口三闸：backend / model_id / 载荷形状 ─────────────────────────


@pytest.mark.parametrize(
    ("backend", "expected_code"),
    [
        ("minimax", "unsupported-backend:minimax"),
        ("nano_banana", "unsupported-backend:nano_banana"),
        # 空串**不**被当成"没给"：带原值就得看得出是"给了个空的"
        ("", "unsupported-backend:''"),
        # 非字符串走 repr——`str(42)` 与真的字符串 "42" 在日志里分不出来
        (42, "unsupported-backend:42"),
    ],
)
async def test_backend不是comfyui时回失败且带原值(
    tmp_path: Path, backend: Any, expected_code: str
) -> None:
    """不是 `comfyui` ⇒ 直接回失败，`error_code` 带**原值**——且没去提交。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload(backend=backend))

    assert result["ok"] is False
    assert result["error_code"] == expected_code
    assert client.submitted == []
    assert library.loaded_ids == []


async def test_backend缺失时也回失败(tmp_path: Path) -> None:
    """载荷里没有 `backend` 这格 —— 同上，回失败（不许当默认值放过去）。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image({"model_id": "w1", "prompt": "画一只猫"})

    assert result["ok"] is False
    assert result["error_code"] == "unsupported-backend:None"
    assert client.submitted == []


@pytest.mark.parametrize("model_id", ["", None])
async def test_model_id空或缺失时回失败(tmp_path: Path, model_id: Any) -> None:
    """`model_id` 空串 / 缺失 ⇒ 回失败（它是工作流库的 id，认不出来就不跑）。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)
    payload = _payload()
    if model_id is None:
        del payload["model_id"]
    else:
        payload["model_id"] = model_id

    result = await engine.generate_image(payload)

    assert result["ok"] is False
    assert result["error_code"] == "model-id-missing"
    assert client.submitted == []
    assert library.loaded_ids == []


@pytest.mark.parametrize(
    "payload",
    [
        ["not", "a", "mapping"],
        "comfyui",
        None,
    ],
)
async def test_载荷不是对象时回失败(tmp_path: Path, payload: Any) -> None:
    """载荷是**外部输入**：先校验再处理（工程规范第 6 条）——不是对象就回失败。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(payload)

    assert result["ok"] is False
    assert result["error_code"] == "invalid-payload"
    assert client.submitted == []


async def test_prompt不是字符串时回失败(tmp_path: Path) -> None:
    """提示词是给人看的文本——类型不对就回失败，不许 `str()` 一裹了事。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload(prompt=123))

    assert result["ok"] is False
    assert result["error_code"] == "invalid-payload"
    assert client.submitted == []


async def test_params不是对象时回失败(tmp_path: Path) -> None:
    """`params` 是外部输入：不是对象（映射）就回失败，不猜。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload(params=["steps", 30]))

    assert result["ok"] is False
    assert result["error_code"] == "invalid-payload"
    assert client.submitted == []


@pytest.mark.parametrize(
    "key", ["image_paths", "video_paths", "audio_paths", "text_paths"]
)
async def test_载荷带参考素材路径时回失败不是静默丢(tmp_path: Path, key: str) -> None:
    """★ 参考素材**不许默默丢**（`image_paths`、`video_paths`、`audio_paths` 已放行）。

    ★ 这条用例钉的是**失败面**：四个键的值 `["a.png"]` 在工作区里都不存在 ⇒ 图／视频／音频
    落「必须是工作区里的文件」那道闸（`_reference_source_file`，见第 12 节与
    `test_参考图_用不了的形态_回失败不静默`）；只剩文本落"只放行三个键"那道闸。

    Why 回失败而不是"照跑、只是不传素材"：不传参考素材**照样能出片**，但那片子不是用户要的
    ——静默丢一个输入比报错糟得多（禁止静默失败，工程规范第 7 条）。
    载荷里这四个键的产地：`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._live_upstream_paths`。
    """
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload(**{key: ["a.png"]}))

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert key in result["error"]
    assert client.submitted == []


async def test_空数组的参考图键不算带参考图(tmp_path: Path) -> None:
    """那几格是"真值才带"——空数组本来就不会出现在载荷里；
    真出现了也等于没带，别拿它当失败。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload(image_paths=[]))

    assert result["ok"] is True


# ── 5. 第 2 步：工作流库抛错 ⇒ 失败形状 ────────────────────────────────


@pytest.mark.parametrize("stage", ["load", "inject"])
async def test_工作流库抛错时折成失败形状(tmp_path: Path, stage: str) -> None:
    """读库 / 注入失败 ⇒ 按失败形状回（不许把异常甩给画布、更不许照跑）。"""
    library = _FakeLibrary(
        load_error=WorkflowLibraryError("工作流 'w1' 的目录不存在")
        if stage == "load"
        else None,
        inject_error=WorkflowLibraryError("参数 'steps' 找不到落点")
        if stage == "inject"
        else None,
    )
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "workflow-unusable"
    assert "找不到落点" in result["error"] or "目录不存在" in result["error"]
    assert client.submitted == []
    # 库自己的判词是确定性的（工作流没发出去）⇒ 普通错误，不是"状态未知"
    assert "failure_presentation" not in result


# ── 6. 第 3 步：发活 ───────────────────────────────────────────────────


async def test_发活被拒时失败形状正确且node_errors没被吞(tmp_path: Path) -> None:
    """`ok=False` 带 `node_errors` ⇒ 失败形状正确，**信息落到 `error` 里**。

    客户端契约（`SubmitResult` 的 docstring）：`node_errors` **整格带出、不许吞**——
    本文件是它的下游，同样不许把这份判词吃掉。
    """
    node_errors = {"3": {"errors": [{"message": "size 不合法：1280x710"}]}}
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=SubmitResult(
            ok=False,
            prompt_id=None,
            error="发活被拒：HTTP 400",
            node_errors=node_errors,
        )
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "submit-rejected"
    assert "HTTP 400" in result["error"]
    assert "1280x710" in result["error"]
    assert client.waited == []
    # 服务端给了判词 ⇒ 确定失败，不给"状态未知"
    assert "failure_presentation" not in result


async def test_发活被拒且没有node_errors时也回失败(tmp_path: Path) -> None:
    """`node_errors` 是"可能没有"的一格（`ComfyUIClient.submit`）——没有也得回失败。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=SubmitResult(ok=False, prompt_id=None, error=None, node_errors=None)
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "submit-rejected"
    assert result["error"]


async def test_发活时传输错时状态未知(tmp_path: Path) -> None:
    """`classify_generation_submit_failure_presentation`：
    传输类错误 ⇒ `status_unknown`——**发出去没有、云端收下没有，这一层判不了**。

    ★ P-267 起：**连不上**（ConnectError/ConnectTimeout/ProxyError）不再走这一格——
    那是本地运行时未启动，另判 `runtime-not-running`（`submit_workflow` 里那条
    专门的 except）。这一格留的是"真可能已出门"的读超时。
    """
    library = _FakeLibrary()
    client = _FakeClient(submit_error=httpx.ReadTimeout("发活读超时"))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["failure_presentation"] == "status_unknown"
    assert result["error_code"] == "submit-transport-failed"


async def test_发活时客户端自身报错也折成失败(tmp_path: Path) -> None:
    """客户端自己的错（`ComfyUIClientError` 家族）同理：回失败形状，不甩异常。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_error=ComfyUIClientError("发活：服务端回了个不像 JSON 的东西")
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "submit-transport-failed"


# ── 7. 第 4 步：等出活 ─────────────────────────────────────────────────


async def test_等出活回FAILED时失败形状正确(tmp_path: Path) -> None:
    """`FAILED` ⇒ 回失败，服务端的错因进 `error`。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=PollResult(
            state=GenerationState.FAILED,
            outputs=(),
            error="execution_error: K 采样炸了",
        ),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "execution-failed"
    assert "K 采样炸了" in result["error"]
    # 服务端给了终态判词 ⇒ 确定失败，不给"状态未知"
    assert "failure_presentation" not in result
    assert client.downloaded == []


async def test_FAILED时带回来的产物不取(tmp_path: Path) -> None:
    """★ 五步流程是"`FAILED` ⇒ 回失败"——**不取货**。

    `PollResult` 的 docstring 提醒"任何状态都可能带产物"，
    但本文件第 4 步只认 `DONE` 才往下走。按流程回失败，**产物留在服务端**（不静默丢：
    失败文案里点名有几个没取）。
    """
    library = _FakeLibrary()
    file = _file("half_done.png")
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=PollResult(
            state=GenerationState.FAILED, outputs=(file,), error="炸在半路"
        ),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert client.downloaded == []
    assert not _expected_path(tmp_path, _PROMPT_ID, file).exists()


@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("读超时"),
        ComfyUIHTTPError("问进度失败", 500, "<html>502</html>"),
        ComfyUIHTTPError("问进度失败", 408, "timeout"),
    ],
)
async def test_等出活丢线索时状态未知(tmp_path: Path, error: Exception) -> None:
    """传输类 / 5xx / 408 ⇒ `status_unknown`：作业**已经进了队列**、只是适配器丢了它的
    线索 ⇒ 状态未知。画布那句"为避免重复生成，系统不会自动重试"说的正是这一格。

    ★ 超时（`ComfyUITimeoutError`）**不在这一格里**：那是"等待窗口到点"的**终态失败**，
    见 `test_等出活超时是终态失败_账本清掉`。
    """
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), wait_error=error)
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["failure_presentation"] == "status_unknown"
    assert result["error_code"] == "wait-lost-track"


async def test_等出活超时是终态失败_账本清掉(tmp_path: Path) -> None:
    """★ 等待窗口到点 ⇒ **终态失败**：回表**不带 `error_code`**、不落任何产物。

    三格一起钉：

    1. 回表是**普通错误**（`presentation` 给 `terminal`，不给 `status_unknown`
       ——后者会让画布说"为避免重复生成，系统不会自动重试"，而这一格重试权在人手里）；
    2. `error_code` **不带**（`wait-lost-track` 那句判词也不对——线索没丢，是等到头了）；
    3. 账本按 `terminal` 那一族**清**（`_OUTCOME_CLEAR`）——不许留在 `cloud_pending`：
       本仓没有恢复编排，留着＝这条记录永远答"还在跑"（本文件的核心）。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    client = _FakeClient(
        submit_result=_submit_ok(),
        wait_error=ComfyUITimeoutError(
            "等待出活超时：prompt_id=p-1a2b3c，已等 21600.0s、轮询 3 次仍未结束"
        ),
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert result["failure_presentation"] == "terminal"
    assert "error_code" not in result
    # ★ `lastError` 是画布上给人看的那句话（`_failure` 的 `error` 恒进回表）；
    # prompt_id 与轮询细节由 `wait` 自己的 `logger.error`（`ComfyUIClient.wait`）留痕，
    # 不挤进这句。
    assert result["error"] == "Timed out waiting for ComfyUI output"
    assert client.downloaded == []  # 不落产物：等待窗口到点后连 `/history` 都不再问
    active, queue = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active.node_ids == set()
    assert queue.node_ids == set()
    assert json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"] == []


async def test_等出活任务已不在是终态失败_账本清掉(tmp_path: Path) -> None:
    """★ P-456：`/history` 与 `/queue` 连续查不到 ⇒ **终态失败**、账本清掉。

    Why 不落 `status_unknown`（那张"线索丢了、可能还在跑"的网）：这不是"这一次问不到"，
    是两边都**没有它**——重试也等不回来。留在账本里只会让状态口永远答 running
    （一个任务永远停在"还在跑"的那个形状）。

    三格与超时那一支同口径：`presentation=terminal`（普通错误）、不带 `error_code`、
    账本按 terminal 清。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    client = _FakeClient(
        submit_result=_submit_ok(),
        wait_error=ComfyUITaskGoneError(
            "任务已不在：prompt_id=p-1a2b3c，连续 2 次在 /history 与 /queue 都查不到"
        ),
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert result["failure_presentation"] == "terminal"
    assert "error_code" not in result
    assert result["error"] == TASK_GONE_LAST_ERROR
    assert client.downloaded == []  # 不落产物：任务不在了，没有货可取
    active, queue = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active.node_ids == set()
    assert queue.node_ids == set()
    assert json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"] == []


async def test_等出活时被服务端判400时是普通错误(tmp_path: Path) -> None:
    """4xx 且非 408 ⇒ `terminal` ⇒ 画布上就是**普通错误**。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=_submit_ok(),
        wait_error=ComfyUIHTTPError("问进度失败", 400, "bad request"),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert "failure_presentation" not in result


async def test_客户端回了契约外的状态时回失败(tmp_path: Path) -> None:
    """防御性：`wait` 按契约只在 `DONE` / `FAILED` 收口（`comfyui_client.py` 的 `wait`（含 `poll`）；
    另有超时与"任务已不在"两条异常出口），真回了别的状态**不许往下走**
    （往下走＝拿一个没跑完的东西当成品）。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=PollResult(state=GenerationState.RUNNING, outputs=(), error=None),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert client.downloaded == []


async def test_服务端没给prompt_id时回失败(tmp_path: Path) -> None:
    """防御性：`ok=True` 却拿不到 id（`ComfyUIClient.submit` 的契约说不可能）
    ——真发生了就不许去 `wait("")`（那等于问一个不存在的作业）。

    ★ 这一格有**两道闸**（"根本没给可用的 id" 与 "id 不能当目录名用"），空串两道都拦得住
    ——所以只判 `error_code` 是**咬不住**的（M15：只拿掉第一道，空串照样被第二道
    拦下、码也一样）。这里多钉一句"**判词是哪一种**"：空串该报的是"没给"，不是"给了个不安全的"
    ——两种诊断对不上人要去查的地方（一个查服务端回执，一个查路径穿越）。
    """
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=SubmitResult(ok=True, prompt_id="", error=None, node_errors=None),
        poll_result=_poll_done(),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "bad-prompt-id"
    assert "不能当目录名用" not in result["error"]
    assert client.waited == []


@pytest.mark.parametrize("prompt_id", ["../escape", "a/b", "a\\b", ".."])
async def test_服务端给的路由不进落点路径(tmp_path: Path, prompt_id: str) -> None:
    """服务端的 id 是**外部输入**、又直接进落点路径（落点模板的第二段）
    ⇒ 先校验（工程规范第 6 条）：带分隔符 / `..` 的 id 一律回失败，**不写到根外**。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=_submit_ok(prompt_id=prompt_id), poll_result=_poll_done()
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "bad-prompt-id"
    assert client.downloaded == []


# ── 8. 第 5 步：取货落盘（★ 落点模板）──────────────────────────────────


async def test_落点路径照模板且返回绝对路径(tmp_path: Path) -> None:
    """落点模板：

    `<工作区根>/output_files/comfyui/<promptId>/<sha256(key)[:12]>/<filename>`，
    `digest = sha256(key).hex[:12]`，
    `key = [promptId, …, …, subfolder ?? "", filename].join("\\0")`。
    """
    library = _FakeLibrary()
    file = _file("cat_00001_.png", subfolder="2026-09-27")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    expected = _expected_path(tmp_path, _PROMPT_ID, file)
    assert result["outputs"] == [str(expected)]
    assert Path(result["outputs"][0]).is_absolute()
    assert expected.is_file()
    # 模板的每一段都在（逐段钉，失败时一眼看出是哪一段错了）
    relative = expected.relative_to(tmp_path)
    assert relative.parts[0] == _TEMPLATE_DIR
    assert relative.parts[1] == _TEMPLATE_SOURCE
    assert relative.parts[2] == _PROMPT_ID
    assert len(relative.parts[3]) == 12
    assert relative.parts[4] == file.filename


async def test_落点digest按五格算出(tmp_path: Path) -> None:
    """★ `key` 的五格就是 `[promptId, executionNodeId, group, subfolder ?? "", filename]`。

    判据是一条**独立算好的金值**：拿这五格在本文件里拼一遍
    （`_expected_path`）、并把 sha256 前 12 位**写死在下面**——次序错了（比如把
    `node_id` 与 `category` 对调）金值立刻对不上。写死而不是现算：现算与实现共用
    同一条公式，公式抄错时两边一起错，测试还是绿的。
    """
    library = _FakeLibrary()
    file = _file("cat.png", subfolder="sub/dir", node_id="7", category="images")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    # 金值 = sha256("p-1a2b3c\\07\\0images\\0sub/dir\\0cat.png").hex[:12]
    golden = "5940edfc1d62"
    assert _expected_path(tmp_path, _PROMPT_ID, file).parent.name == golden
    assert Path(result["outputs"][0]).parent.name == golden
    assert Path(result["outputs"][0]).name == "cat.png"


@pytest.mark.parametrize(
    "second_kwargs",
    [{"node_id": "2", "category": "images"}, {"node_id": "1", "category": "gifs"}],
    ids=["只换executionNodeId", "只换group"],
)
async def test_key里那两格换了_digest就换(
    tmp_path: Path, second_kwargs: dict[str, str]
) -> None:
    """★ 两条产物**只差 `executionNodeId` / `group`** 时落点必须分开——这正是补那两格
    换来的东西（补之前它俩算出同一个 digest，只能靠"落点撞车"报失败兜着）。

    分工就是这样：同名同子目录的两份产物靠这两格分开。
    """
    library = _FakeLibrary()
    first = _file("same.png", node_id="1", category="images")
    second = _file("same.png", **second_kwargs)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(first, second))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True, result
    assert len(result["outputs"]) == 2
    assert result["outputs"][0] != result["outputs"][1]
    assert all(Path(path).is_file() for path in result["outputs"])


async def test_空子目录按空串进key不省略那一格(tmp_path: Path) -> None:
    """`subfolder ?? ""`：没有子目录时那一格是**空串**，不是"少一格"。
    少一格与空串算出来的 digest 完全不同——这一条钉住落点值。
    """
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    # 金值 = sha256("p-1a2b3c\\01\\0images\\0\\0cat_00001_.png").hex[:12]
    assert Path(result["outputs"][0]).parent.name == "8be2e30410bf"
    assert _expected_path(tmp_path, _PROMPT_ID, file).is_file()


async def test_同名不同目录的两份产物不互相覆盖(tmp_path: Path) -> None:
    """`key` 里那格 `subfolder` 就是干这个的：同名文件在两个子目录下
    ⇒ 两个不同的 digest ⇒ 两条落点，谁也不盖谁。"""
    library = _FakeLibrary()
    first = _file("out.png", subfolder="a")
    second = _file("out.png", subfolder="b")
    client = _FakeClient(
        submit_result=_submit_ok(), poll_result=_poll_done(first, second)
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert len(result["outputs"]) == 2
    assert result["outputs"][0] != result["outputs"][1]
    assert all(Path(path).is_file() for path in result["outputs"])


async def test_两条产物撞同一个落点时回失败不静默覆盖(tmp_path: Path) -> None:
    """★ `key` 五格**全同**的两条产物才会撞同一个落点。

    同一次运行里服务端把同一份产物列两遍属于异常 ⇒ **回失败**：宁可报错也不许把先落
    的那份悄悄盖掉（禁止静默失败）。适配器没有 receipt 账本，所以不做"同 key 跳过"，
    这一格是有意的行为取舍。"""
    library = _FakeLibrary()
    first = _file("same.png")
    second = _file("same.png")
    client = _FakeClient(
        submit_result=_submit_ok(), poll_result=_poll_done(first, second)
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "output-collision"
    # 先落的那份还在（没被半路清掉，也没被第二份盖掉）
    assert _expected_path(tmp_path, _PROMPT_ID, first).is_file()


@pytest.mark.parametrize("type", ["temp", "input", ""])
async def test_非output类型的产物被跳过并留痕(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, type: str
) -> None:
    """`type !== "output"` 跳过（只收落盘的产物，预览那种 `temp` 不收）。
    跳过**要留痕**（禁止静默失败）。"""
    library = _FakeLibrary()
    skipped = _file("preview.png", type=type)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(skipped))
    engine = _engine(tmp_path, library, client)

    with caplog.at_level(logging.INFO, logger="engines.comfyui_engine"):
        result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert result["outputs"] == []
    assert client.downloaded == []
    assert any("preview.png" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(
    "filename", ["../evil.png", "a/b.png", "..", ".", "\0bad.png"]
)
async def test_文件名不安全的产物被跳过不写到根外(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, filename: str
) -> None:
    """文件名要安全（基名等于自身且不含 `\\0`）
    ——落点是拿文件名拼出来的（落点模板最后一段），不安全的名字等于写到根外。

    ★ 多判两格（`.` / `..`）：它俩基名就等于自己，而落到落点上就是"往 digest 目录的
    父级写"——这是有意加严，理由见实现里的注释。
    """
    library = _FakeLibrary()
    bad = _file(filename)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(bad))
    engine = _engine(tmp_path, library, client)

    with caplog.at_level(logging.WARNING, logger="engines.comfyui_engine"):
        result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert result["outputs"] == []
    assert client.downloaded == []
    # 警告要**点名是哪个文件**被跳过（禁止静默失败）。这里拿 `repr` 对：
    # 日志那一格用 `%r` 写（含 NUL 的名字不能直接进日志行，会把行截断/污染终端），
    # 于是消息里是转义形态——判据仍是"这个名字出现了"，少了它这条照样红。
    assert any(
        record.levelno >= logging.WARNING and repr(filename) in record.getMessage()
        for record in caplog.records
    )
    # 根外面没有多出东西
    assert not (tmp_path.parent / "evil.png").exists()


@pytest.mark.parametrize("subfolder", ["..", ".", "a/../b", "a//b", "a/./b", "a\\..\\b"])
async def test_子目录不安全的产物被跳过不写(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, subfolder: str
) -> None:
    """子目录要安全（**每段非空、非 `.`、非 `..`**，`_is_safe_subfolder`）——
    子目录不安全的产物**整条不收**。

    ★ 本文件这一格与"文件名"不同：subfolder **不进落点路径**（落点模板是
    `<promptId>/<digest>/<filename>`），它只喂 `key` 的第二格 ⇒ 不构成目录穿越。
    仍然保留这道闸，理由是**与落点 key 的口径一致**：不收的东西不落盘，
    否则"落了哪些产物"就会与 digest 记账对不上（"文件名/子目录安全的"这条判据）。
    """
    library = _FakeLibrary()
    skipped = _file("cat_00001_.png", subfolder=subfolder)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(skipped))
    engine = _engine(tmp_path, library, client)

    with caplog.at_level(logging.WARNING, logger="engines.comfyui_engine"):
        result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert result["outputs"] == []
    assert client.downloaded == []
    assert any(
        record.levelno >= logging.WARNING and repr(subfolder) in record.getMessage()
        for record in caplog.records
    )


@pytest.mark.parametrize("subfolder", ["", "2026-09-27", "a/b", "a.b/c-d_1"])
async def test_子目录安全的产物照收(tmp_path: Path, subfolder: str) -> None:
    """★ 反面：空子目录（＝没有子目录）与正常子目录**不许**被上面那道闸误伤
    ——误伤的代价是产物永远落不下来，而这属于"看起来在跑、其实丢了"。"""
    library = _FakeLibrary()
    file = _file("cat_00001_.png", subfolder=subfolder)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert result["outputs"] == [str(_expected_path(tmp_path, _PROMPT_ID, file))]
    assert client.downloaded == [file]


async def test_超过上限的产物不落盘(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`MAX_OUTPUT_BYTES` 的 256MB 上限。这里把常量调小来试（真跑 256MB 会把测试拖死），
    判的是"上限这道闸在写盘**之前**"——不通关就不落盘。"""
    monkeypatch.setattr("engines.comfyui_engine.MAX_OUTPUT_BYTES", 8)
    library = _FakeLibrary()
    file = _file("huge.bin")
    client = _FakeClient(
        submit_result=_submit_ok(), poll_result=_poll_done(file), content=b"x" * 9
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "output-too-large"
    assert not _expected_path(tmp_path, _PROMPT_ID, file).exists()


async def test_取货失败时回失败不静默半成功(tmp_path: Path) -> None:
    """取货抛错 ⇒ 失败形状（**不许半路静默返回成功**）。

    已落盘的那份保留（"落了就记上，下次续传"），
    失败文案里点名是哪个文件没取回来，以及已经落了几个。
    """
    library = _FakeLibrary()
    landed = _file("ok.png")
    broken = _file("broken.png")
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(landed, broken),
        download_fail_on="broken.png",
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "download-failed"
    assert "broken.png" in result["error"]
    assert _expected_path(tmp_path, _PROMPT_ID, landed).is_file()
    assert not _expected_path(tmp_path, _PROMPT_ID, broken).exists()
    # 片子已经跑完（服务端到了终态），只是搬运失败 ⇒ 普通错误，不是"状态未知"
    assert "failure_presentation" not in result


async def test_取货时传输错也是普通错误(tmp_path: Path) -> None:
    """同上：`DONE` 之后取货阶段的传输错**不给** `status_unknown`——生成已经完成，
    状态并不未知；`status_unknown` 那句文案（"为避免重复生成…"）
    在这一格是错的话。"""
    library = _FakeLibrary()
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(_file("a.png")),
        download_error=httpx.ConnectError("连接被拒"),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "download-failed"
    assert "failure_presentation" not in result


async def test_写盘失败时回失败(tmp_path: Path) -> None:
    """落点建不出来（这里让中间那一段是个**文件**）⇒ 回失败，不静默。"""
    library = _FakeLibrary()
    file = _file("a.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    # 把 `<root>/output_files/comfyui/<promptId>` 这一格先占成一个**文件**
    blocked = tmp_path / _TEMPLATE_DIR / _TEMPLATE_SOURCE / _PROMPT_ID
    blocked.parent.mkdir(parents=True, exist_ok=True)
    blocked.write_bytes(b"i-am-a-file-not-a-directory")
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "output-write-failed"
    assert "a.png" in result["error"]


async def test_一个产物都不带时回成功但outputs空(tmp_path: Path) -> None:
    """`DONE` 但一个产物都没有 ⇒ 回成功、`outputs` 空表（"completed ＋ 零产物"的账）。
    别把它当失败，也别偷偷补一个假路径。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert result["outputs"] == []


# ── 9. 目录三级兜底与客户端归属 ────────────────────────────────────────


def test_落点根_参数优先(tmp_path: Path) -> None:
    """`output_root` 参数第一优先——给了就照给的用（env 也在也不听）。"""
    engine = _engine(tmp_path, _FakeLibrary(), _FakeClient())
    assert engine.output_root == tmp_path


def test_落点根_env第二优先(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`None` ⇒ env `COMFYUI_OUTPUT_DIR`。"""
    monkeypatch.setenv(OUTPUT_ROOT_ENV_VAR, str(tmp_path / "from-env"))
    engine = ComfyUIGenerateEngine(library=_FakeLibrary(), client=_FakeClient())  # type: ignore[arg-type]
    assert engine.output_root == tmp_path / "from-env"


def test_落点根_默认值(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """env 也没有 ⇒ 默认 `comfyui-output`（★ **不落盘**，只断言常量）。"""
    monkeypatch.delenv(OUTPUT_ROOT_ENV_VAR, raising=False)
    engine = ComfyUIGenerateEngine(library=_FakeLibrary(), client=_FakeClient())  # type: ignore[arg-type]
    assert engine.output_root == Path(DEFAULT_OUTPUT_ROOT_NAME)
    assert not Path(DEFAULT_OUTPUT_ROOT_NAME).exists()


@pytest.mark.parametrize("blank", ["", "   "])
def test_落点根_空串按没配处理并留痕(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, blank: str
) -> None:
    """空串 / 纯空白**按"没配"处理**，继续往下找——与 `comfyui_client.py` 的
    `_resolve_base_url`、`workflow_library.py` 的 `_resolve_workflow_dir` 同一口径。
    这一格**打警告**，不静默。"""
    monkeypatch.setenv(OUTPUT_ROOT_ENV_VAR, str(tmp_path / "from-env"))
    with caplog.at_level(logging.WARNING, logger="engines.comfyui_engine"):
        engine = ComfyUIGenerateEngine(
            library=_FakeLibrary(), client=_FakeClient(), output_root=blank
        )  # type: ignore[arg-type]
    assert engine.output_root == tmp_path / "from-env"
    assert any("没配" in record.getMessage() for record in caplog.records)


def test_上限常量固定() -> None:
    """`MAX_OUTPUT_BYTES = 256 * 1024 * 1024`。"""
    assert MAX_OUTPUT_BYTES == 256 * 1024 * 1024


async def test_引擎不关客户端(tmp_path: Path) -> None:
    """谁造的谁关（与 `ComfyUIClient.aclose` 同一条口径）：客户端是**注入**进来的，
    它的生命周期归调用方——适配器跑完不许把它关了（下一件还要用同一个客户端）。"""
    library = _FakeLibrary()
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload())

    assert client.closed == 0


# ── 10. 产物回画布（可选协作件 materializer）────────────────────────────


async def test_没给materializer_回表逐字不变(tmp_path: Path) -> None:
    """默认 `None` ＝ **旧行为不变**——回表还是那三键三值
    （多一个键都算改了口径，`outcome_from_result` 虽然只读 `ok`，但下游还会看
    `outputs`）。"""
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert engine.materializer is None
    assert result == {
        "ok": True,
        "prompt_id": _PROMPT_ID,
        "outputs": [str(_expected_path(tmp_path, _PROMPT_ID, file))],
    }


async def test_给了materializer_回表形状也不变(tmp_path: Path) -> None:
    """回画布那一步**不改回表形状**：它在成功之后跑，回表仍是那三键。"""
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    materializer = _FakeMaterializer()
    engine = _engine(tmp_path, library, client, materializer=materializer)

    result = await engine.generate_image(_payload())

    assert list(result) == ["ok", "prompt_id", "outputs"]
    assert len(materializer.calls) == 1
    assert materializer.calls[0]["prompt_id"] == _PROMPT_ID


async def test_产物回画布_收到的是引擎手里那两件原件(tmp_path: Path) -> None:
    """`outputs` 交出去的**就是**回给上层那一个对象
    （`is` 判等，不是等于）；载荷同理——画布要看的 `replace_node_id` 就在里面
    （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._live_upstream_paths`）。

    Why 用 `is`：拷贝一份迟早与原物分岔，而分岔的表现是"画布上少一个节点"
    ——那时候两份各自都自洽，谁也说不清是谁丢的。
    """
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    materializer = _FakeMaterializer()
    engine = _engine(tmp_path, library, client, materializer=materializer)
    payload = _payload(replace_node_id="n-src")

    result = await engine.generate_image(payload)

    call = materializer.calls[0]
    assert call["outputs"] is result["outputs"]
    assert call["payload"] is payload


async def test_产物回画布_在取货那一步失败就不调(tmp_path: Path) -> None:
    """**下载成功后**才调——取货半路失败时一次都不许调（画布上不该出现
    一份没落成的产物；已落盘的那份留着，按"落了就记上"的口径）。"""
    library = _FakeLibrary()
    landed = _file("ok.png")
    broken = _file("broken.png")
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(landed, broken),
        download_fail_on="broken.png",
    )
    materializer = _FakeMaterializer()
    engine = _engine(tmp_path, library, client, materializer=materializer)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "download-failed"
    assert materializer.calls == []


async def test_产物回画布_被跳过的产物不交给它(tmp_path: Path) -> None:
    """交给 materializer 的是**真落了盘的那几份**：`type != "output"` 被跳过的预览件
    不许混进那份清单（否则画布上会多一个指不到文件的节点）。"""
    library = _FakeLibrary()
    kept = _file("cat_00001_.png")
    skipped = _file("preview.png", type="temp")
    client = _FakeClient(
        submit_result=_submit_ok(), poll_result=_poll_done(skipped, kept)
    )
    materializer = _FakeMaterializer()
    engine = _engine(tmp_path, library, client, materializer=materializer)

    result = await engine.generate_image(_payload())

    assert result["outputs"] == [str(_expected_path(tmp_path, _PROMPT_ID, kept))]
    assert materializer.calls[0]["outputs"] is result["outputs"]


async def test_产物回画布_零产物也交一次空表(tmp_path: Path) -> None:
    """`DONE` 但零产物（回成功、`outputs` 空表）⇒ 空表也交给它一次。

    Why 不在这层再判一次空：**"空表＝没事可做"这条知识只在 materializer 那一侧**
    （它自己早退，`canvas_materializer.py` 的 `if not outputs`），在这儿再判一遍
    就是同一条知识两个副本——两边迟早只有一个被改。
    """
    library = _FakeLibrary()
    skipped = _file("preview.png", type="temp")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(skipped))
    materializer = _FakeMaterializer()
    engine = _engine(tmp_path, library, client, materializer=materializer)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert result["outputs"] == []
    assert len(materializer.calls) == 1
    assert materializer.calls[0]["outputs"] is result["outputs"]


@pytest.mark.parametrize(
    "error",
    [
        CanvasMaterializerError("入册被拒：outside-workspace"),
        RuntimeError("未预料的炸"),
    ],
    ids=["本链自己的错", "任何别的异常"],
)
async def test_产物回画布_抛错整件按失败回表(
    tmp_path: Path, error: Exception
) -> None:
    """★ materializer 抛错 ⇒ **整件按失败回表**（产物落了、画布没变，
    属"没干完"），不许回成功。

    判据是"任何异常"（不只本链自己的错）：这一格是**最后一步交付**，它炸了就是没交付；
    放它过去＝回了成功而画布上什么都没有。`error_code` 是 `canvas-write-failed`
    （诊断用，画布文案看 `error`）。

    ★ 顺带钉住：不给 `failure_presentation`——片子跑完了、产物也落了，状态**并不未知**
    （给 `status_unknown` 会顶替成"为避免重复生成…"那句错话）。
    """
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    materializer = _FakeMaterializer(error=error)
    engine = _engine(tmp_path, library, client, materializer=materializer)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "canvas-write-failed"
    assert str(error) in result["error"]
    assert _PROMPT_ID in result["error"]
    # 产物落了但没回画布 ⇒ 文案里要点名"落了几份"，人才知道去哪儿找
    assert "本次已落盘 1 份" in result["error"]
    assert "failure_presentation" not in result
    # 已落盘的产物保留（它不是被回滚的那部分）
    assert _expected_path(tmp_path, _PROMPT_ID, file).is_file()


async def test_产物回画布_只在下载全成功之后跑一次(tmp_path: Path) -> None:
    """次序钉子：三份产物 → `download` 三次全成功 → 才轮到一个 `materialize`。

    两半都钉：调用的**次数**（一次，不是每份一次）与**先后**（下载都已发生）。
    """
    library = _FakeLibrary()
    files = [_file(f"out-{index}.png") for index in range(3)]
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(*files))
    order: list[str] = []
    materializer = _FakeMaterializer()
    original_download = client.download

    async def spy_download(file: OutputFile) -> bytes:
        order.append(f"download:{file.filename}")
        return await original_download(file)

    async def spy_materialize(**kwargs: Any) -> None:
        order.append("materialize")
        await materializer.materialize(**kwargs)

    class _SpyMaterializer:
        """只多记一条次序，其余照假件——适配器调的是 `materializer.materialize(...)`。"""

        async def materialize(self, **kwargs: Any) -> None:
            await spy_materialize(**kwargs)

    client.download = spy_download  # type: ignore[method-assign]
    engine = _engine(tmp_path, library, client, materializer=_SpyMaterializer())

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert order == [
        "download:out-0.png",
        "download:out-1.png",
        "download:out-2.png",
        "materialize",
    ]


async def test_产物回画布_取消异常照常上抛(tmp_path: Path) -> None:
    """★ 那一处 `except Exception` **不碰 `BaseException`**（`src/engines/comfyui_engine.py` 的 `_await_and_collect`）。

    `asyncio.CancelledError` 自 3.8 起是 `BaseException` 的子类——它说的是**这一趟被取消**
    （上层在收摊、或调用方不再等结果），不是"这一步失败"。把它折成 `ok=False` 回表，
    上层会以为"还能接着读结果"，于是取消被降级成一次普通失败。

    钉法：materializer 抛 `CancelledError` ⇒ 本条**必须**看到它穿出来（`pytest.raises`）。
    把那一处改成 `except BaseException` ⇒ 本条红（`DID NOT RAISE`）。
    """
    library = _FakeLibrary()
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    engine = _engine(
        tmp_path,
        library,
        client,
        materializer=_FakeMaterializer(error=asyncio.CancelledError()),
    )

    with pytest.raises(asyncio.CancelledError):
        await engine.generate_image(_payload())

    # 取消不是"这一步失败"：产物照旧落了盘（回表那一步根本没走到）
    assert _expected_path(tmp_path, _PROMPT_ID, file).is_file()


# ── 11. 生成账本（发活成功后写、终态按表收口）────────────────────────────
#
# 位次：发活前先过预检（`GenerationLedger.assert_ready_for_submit`）→
# 发活成功后 `GenerationLedger.begin` 写下在途记录 → 终态按 `RecoveryOutcome`
# 的 `keep_record` 表收口：
#
# | 这一格 | 结局 | 含义 |
# |---|---|---|
# | `result.ok && assetRecorded` | 清（`complete`） | 干完了 |
# | 丢了线索（超时/传输/5xx） | **留**，相位 `cloud_pending` | 云端可能还在跑 |
# | 取货失败 / 写盘失败 / 回画布失败 | **留**（相位见下） | 云端成了、本地没落地 |
# | 跑挂 / 契约外状态 / 撞落点 / 超上限 | 清 | 判得清的终态 |
#
# 两个文件的落点与判据复用见 `tests/engines/test_generation_ledger.py` 的头注。

_NODE_ID = "node-42"


class _FakeLedger:
    """假账本：只记"被怎么调的"，带三个"要不要炸"的开关（炸之前先记下这次调用）。"""

    def __init__(
        self,
        *,
        preflight_error: Exception | None = None,
        begin_error: Exception | None = None,
        settle_error: Exception | None = None,
    ) -> None:
        self.preflight_error = preflight_error
        self.begin_error = begin_error
        self.settle_error = settle_error
        self.preflights = 0
        self.begins: list[dict[str, Any]] = []
        self.settled: list[tuple[LedgerHandle, Any]] = []
        self.terminal_results: list[Any] = []

    async def assert_ready_for_submit(self) -> None:
        """发活前的预检（`GenerationLedger.assert_ready_for_submit`）——只记次数。"""
        self.preflights += 1
        if self.preflight_error is not None:
            raise self.preflight_error

    async def begin(
        self,
        *,
        media_type: str,
        backend: str,
        model_id: str,
        task_id: str,
        request: Any,
    ) -> LedgerHandle:
        self.begins.append(
            {
                "media_type": media_type,
                "backend": backend,
                "model_id": model_id,
                "task_id": task_id,
                "request": request,
            }
        )
        if self.begin_error is not None:
            raise self.begin_error
        return LedgerHandle(
            active_id=f"{media_type}:{task_id}", queue_id="q-1", task_id=task_id
        )

    async def settle(
        self, handle: LedgerHandle, outcome: Any, *, terminal: Any = None
    ) -> None:
        """终态收口：同时记下真实结果有没有交给历史归档。"""
        self.settled.append((handle, outcome))
        self.terminal_results.append(terminal)
        if self.settle_error is not None:
            raise self.settle_error


class _LedgerWatchingClient(_FakeClient):
    """在"等出活"那一刻顺手读一眼账本。

    真记录只在**发活成功之后、终态之前**存在，所以这是唯一能证明"确实写下去了"的时点
    ——只看收尾之后的状态，分不清"写完又清了"与"从来没写过"（那种断言对
    "begin/finish 一个都不接"的实现也是绿的）。
    """

    def __init__(self, *, workspace_dir: Path, queue_root: Path, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.workspace_dir = workspace_dir
        self.queue_root = queue_root
        self.during_wait: tuple[Any, Any] | None = None

    async def wait(self, prompt_id: str) -> PollResult:
        self.during_wait = await read_generation_ownership_snapshots(
            workspace_base_dir=self.workspace_dir, queue_root_dir=self.queue_root
        )
        return await super().wait(prompt_id)


def _active_record(ledger: GenerationLedger, record_id: str) -> dict[str, Any]:
    """在途账本里那一条的**逐格**（按 id 找）——收口之后写进去的相位/判词靠它钉。"""
    records = json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"]
    return next(item for item in records if item["id"] == record_id)


async def test_账本_发活后写下两条_终态后清空(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 本段的中心用例，三头都钉（写的时点 / 读侧认得出 / 终态清掉）。

    读侧一律走**真函数**（`read_generation_ownership_snapshots`）——它是账本的考官，
    自己解析 JSON 判对错等于拿被测对象当考官。

    "预检跑过"这一格在**真账本**上加一层计数壳，不给生产代码塞只给测试看的计数器。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    preflight_calls: list[None] = []
    real_preflight = ledger.assert_ready_for_submit

    async def _counting_preflight() -> None:
        preflight_calls.append(None)
        await real_preflight()

    monkeypatch.setattr(ledger, "assert_ready_for_submit", _counting_preflight)
    file = _file("cat_00001_.png")
    client = _LedgerWatchingClient(
        workspace_dir=workspace_dir,
        queue_root=queue_root,
        submit_result=_submit_ok(),
        poll_result=_poll_done(file),
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is True
    assert preflight_calls == [None]  # 发活前那道预检跑过（`assert_ready_for_submit`）
    # ① 在途那一刻：这个节点归我（两份快照都要认得出——只写一份就是残缺的归属）
    assert client.during_wait is not None
    active, queue = client.during_wait
    assert active.state == "present" and active.node_ids == {_NODE_ID}
    assert queue.state == "present" and queue.node_ids == {_NODE_ID}
    # ② 终态之后：两条都清了（读侧回到"文件在、没人在跑"）
    active_after, queue_after = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active_after.state == "present" and active_after.node_ids == set()
    assert queue_after.state == "present" and queue_after.node_ids == set()
    # ③ 两个文件确实被写过（"从来没建过"与"写完又清了"是两回事）
    assert ledger.active_path.is_file() and ledger.queue_path.is_file()
    assert json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"] == []
    assert json.loads(ledger.queue_path.read_text(encoding="utf-8"))["records"] == []


async def test_账本_跑挂了也清掉(tmp_path: Path) -> None:
    """服务端给了终态判词（`FAILED`）⇒ 结局判得清 ⇒ 那两条清掉（`terminal` 那一支）。"""
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=PollResult(state=GenerationState.FAILED, outputs=(), error="显存炸了"),
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert json.loads(ledger.active_path.read_text(encoding="utf-8"))["records"] == []
    assert json.loads(ledger.queue_path.read_text(encoding="utf-8"))["records"] == []


async def test_账本_等出活丢了线索_在途那条留着_队列那张票放掉(tmp_path: Path) -> None:
    """★ 一格**留**：等出活时断了线索（传输错 / 5xx）⇒ 云端的活可能还在跑。

    这一格是 `cloud_transient || unknown_after_submit` ⇒ `{keepRecord: true,
    recoveryPhase: "cloud_pending"}`——留着才不会被孤儿清扫当成
    "没人要的节点"。
    ★ 队列那张票照放（`ticket.release()` 在 `finally` 里）：
    "这个节点归我"要留着，"我占着并发槽"这一件事已经结束了。
    ★ 代价要认：本仓没有恢复编排（那一件没做），所以这条记录**今天没有人清**。
    ★ 摆的是传输错（`httpx.ReadTimeout`）——真会从 `wait` 里冒出来的那一类；
    `ComfyUITimeoutError` 是"等待窗口到点"，走的是**终态清账**那一支
    （`test_等出活超时是终态失败_账本清掉`），两条别混。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    client = _FakeClient(
        submit_result=_submit_ok(), wait_error=httpx.ReadTimeout("读超时")
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert result["failure_presentation"] == "status_unknown"
    active, queue = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active.node_ids == {_NODE_ID}
    assert queue.node_ids == set()
    record = _active_record(ledger, f"image:{_PROMPT_ID}")
    assert record["recoveryPhase"] == "cloud_pending"
    assert record["lastFailureDisposition"] == "cloud_transient"
    assert record["lastErrorCode"] == "wait-lost-track"


@pytest.mark.parametrize(
    ("entry", "media_type"),
    [
        ("generate_image", "image"),
        ("generate_video", "video"),
        ("generate_audio", "audio"),
    ],
)
async def test_账本_三个入口各写各的媒体类型(
    tmp_path: Path, entry: str, media_type: str
) -> None:
    """媒体类型由**入口**给（`_generate` 自己不按节点类型重新分类）——三格各写各的，
    而 `task_id` 就是云端给的 `prompt_id`（`SubmitResult.prompt_id`）。"""
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    ledger = _FakeLedger()
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await getattr(engine, entry)(_payload())

    assert result["ok"] is True
    assert [call["media_type"] for call in ledger.begins] == [media_type]
    assert ledger.begins[0]["backend"] == "comfyui"
    assert ledger.begins[0]["model_id"] == "w1"
    assert ledger.begins[0]["task_id"] == _PROMPT_ID
    assert ledger.begins[0]["request"]["prompt"] == "画一只猫"
    assert [handle.active_id for handle, _ in ledger.settled] == [f"{media_type}:{_PROMPT_ID}"]
    # 成功那一格＝清（`result.ok && assetRecorded` ⇒ `keepRecord: false`）
    assert [outcome.keep_record for _, outcome in ledger.settled] == [False]


async def test_账本_成功结果先交终态归档(tmp_path: Path) -> None:
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    ledger = _FakeLedger()
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert ledger.terminal_results == [
        {"status": "succeeded", "outputs": result["outputs"]}
    ]


async def test_账本_失败原因随终态归档(tmp_path: Path) -> None:
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=PollResult(state=GenerationState.FAILED, outputs=(), error="cloud boom"),
    )
    ledger = _FakeLedger()
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert ledger.terminal_results == [
        {
            "status": "failed",
            "error": result["error"],
            "errorCode": result["error_code"],
            "userMessage": result.get("user_message"),
        }
    ]


@pytest.mark.parametrize(
    "submit_result",
    [
        SubmitResult(ok=False, prompt_id=None, error="被拒了", node_errors=None),
        _submit_ok(prompt_id=""),
    ],
    ids=["发活被拒", "回了空prompt_id"],
)
async def test_账本_发活没成功_一条都不写(
    tmp_path: Path, submit_result: SubmitResult
) -> None:
    """★ 位次钉子：账本写在**发活成功之后**——没有云端任务号
    就没有 `taskId` 可写，所以"发活被拒"与"回了空 `prompt_id`"这两格一条都不许写。"""
    client = _FakeClient(submit_result=submit_result)
    ledger = _FakeLedger()
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert ledger.begins == []
    assert ledger.settled == []


async def test_账本_发活那一跳就炸_同样一条不写(tmp_path: Path) -> None:
    """发活这一步抛传输错 ⇒ 同上一格：写账本的那一句根本没走到。"""
    client = _FakeClient(submit_error=httpx.ConnectError("连不上"))
    ledger = _FakeLedger()
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert ledger.begins == []


async def test_账本_预检没过_一次发活都不发(tmp_path: Path) -> None:
    """★ 那道闸：**盘面自判 unknown ⇒ 不许发活**。

    `GenerationLedger.assert_ready_for_submit` 在云端提交**之前**调用，
    抛出来就折成 `ERROR_CODE_RECORD_PREFLIGHT_FAILED`（HTTP 503）。
    判据钉两头：① 云端一个字节都没提交（这笔钱还没花）；② 回表带上那个码。
    """
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    ledger = _FakeLedger(
        preflight_error=GenerationLedgerError("在途账本读侧判了 unknown——拒绝发活")
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "record-preflight-failed"
    assert client.submitted == []  # 活没发出去
    assert ledger.begins == []


async def test_账本_记账失败取消确认了_回失败且不去等活(tmp_path: Path) -> None:
    """★ 发活成功、账本却没记上 ⇒ **先登记 taskId、再试精确取消**。

    取到确认（`interrupt` 没抛）⇒ 云端的活已经停了 ⇒ 按失败回表（文案
    "generation could not be tracked locally; cloud cancellation was confirmed.
    Contact support before retrying"），**不再往下等活**——等一个已经停了的活是白等。
    """
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    ledger = _FakeLedger(begin_error=GenerationLedgerError("盘上那份坏了，拒绝写"))
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "record-persist-failed"
    assert client.interrupted == [_PROMPT_ID]
    assert client.waited == []
    assert ledger.settled == []  # 没有 handle 可收口


async def test_账本_记账失败取消失败_易失票留着照常跑(tmp_path: Path) -> None:
    """取消**没确认** ⇒ 只记错误、把这张易失的票留在进程里、**照常往下跑**。

    同一格的处置：`logger.error("… exact cloud cancellation
    unconfirmed; retained volatile ownership")` ＋ **回一份正常的提交响应**。
    Why 不按失败回表：活可能真的还在跑——按失败回表等于告诉画布"这次没成"，
    而云端那边可能正在烧算力出片（这里连"易失的票"都留在内存里，就是为了别丢它）。
    """
    file = _file("cat_00001_.png")
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(file),
        interrupt_error=ComfyUIClientError("取消请求也没送出去"),
    )
    ledger = _FakeLedger(begin_error=GenerationLedgerError("盘上那份坏了，拒绝写"))
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert client.interrupted == [_PROMPT_ID]  # 试过了，只是没确认
    assert _PROMPT_ID in engine.volatile_task_ids  # 易失的票留着（适配器的 volatile_task_ids）
    assert ledger.settled == []  # 没有 handle 可收口，也就不会去收
    assert _expected_path(tmp_path, _PROMPT_ID, file).is_file()


async def test_账本_本地物化失败_在途留着标本地相位(tmp_path: Path) -> None:
    """★★ 承重面：**云端成了、本地那一步没落地** ⇒ 留记录并标那个相位。

    落账写三格：`recoveryPhase: "local_materialization_pending"`、
    `lastFailureDisposition: "local_transient"`、`lastErrorCode` 取本次的错码；
    判据是 `assetRecorded`（物化没失败、且 `filled` 等于 `outputPaths.length`），
    表的同一格是 `result.ok || local_transient`。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    file = _file("cat_00001_.png")
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    materializer = _FakeMaterializer(CanvasMaterializerError("画布那边没写进去"))
    engine = _engine(
        tmp_path, _FakeLibrary(), client, materializer=materializer, ledger=ledger
    )

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert result["error_code"] == "canvas-write-failed"
    active, queue = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active.node_ids == {_NODE_ID}  # 留：清扫别动这个节点
    assert queue.node_ids == set()  # 票放掉
    record = _active_record(ledger, f"image:{_PROMPT_ID}")
    assert record["recoveryPhase"] == "local_materialization_pending"
    assert record["lastFailureDisposition"] == "local_transient"
    assert record["lastErrorCode"] == "canvas-write-failed"


async def test_账本_取货失败_在途留着标云端相位(tmp_path: Path) -> None:
    """取货那一步失败 ⇒ 也是"云端成了、本地没落地" ⇒ **留**；相位落在**云端**。

    Why 是 `cloud_pending` 而不是 `local_materialization_pending`：按**错因**定相位
    ——取货是网络那一跳，超时/传输类落 `cloud_transient` ⇒ 相位 `cloud_pending`；
    只有本地写盘/落库那一族的 errno（`LOCAL_MATERIALIZATION_ERRNOS`）
    才落 `local_transient`。

    ★ 摆的是 `httpx.ReadTimeout`：**取货那一跳真会冒出来的**传输超时。
    `ComfyUITimeoutError` 只由 `wait` 的等待窗口抛（`comfyui_client.py` 里只有那一处
    `raise`），从 `download` 里出不来——拿它当取货夹具等于测一个不存在的情形，
    而且它判的是**终态**（不是云端暂态），会把这一格的判词带偏。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(_file("cat_00001_.png")),
        download_error=httpx.ReadTimeout("取货读超时"),
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert result["error_code"] == "download-failed"
    active, queue = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active.node_ids == {_NODE_ID}
    assert queue.node_ids == set()
    record = _active_record(ledger, f"image:{_PROMPT_ID}")
    assert record["recoveryPhase"] == "cloud_pending"
    assert record["lastFailureDisposition"] == "cloud_transient"
    assert record["lastErrorCode"] == "download-failed"


@pytest.mark.parametrize(
    ("code", "phase", "disposition"),
    [
        (errno.ENOSPC, "local_materialization_pending", "local_transient"),
        (errno.ENOTDIR, "cloud_pending", "unknown_after_submit"),
    ],
    ids=["盘满了（本地那一族的errno）", "落点建不出来（分不出类别）"],
)
async def test_账本_写盘失败_在途留着_相位按errno分格(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    phase: str,
    disposition: str,
) -> None:
    """写盘失败也是"本地没落地"⇒ 留；相位按 errno 分两格。

    盘满、或 errno 落在 `LOCAL_MATERIALIZATION_ERRNOS`
    （EACCES/EBUSY/EIO/ENOSPC/EPERM/EROFS/EXDEV）⇒ `local_transient`；
    判不出来又有云端任务 ⇒ `unknown_after_submit`。
    """
    workspace_dir = tmp_path / "ws"
    queue_root = tmp_path / "hub"
    ledger = GenerationLedger(workspace_dir=workspace_dir, queue_root_dir=queue_root)
    client = _FakeClient(
        submit_result=_submit_ok(), poll_result=_poll_done(_file("cat_00001_.png"))
    )
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    def _boom(target: Path, data: bytes) -> None:
        raise OSError(code, "落盘失败（测试里造的）")

    monkeypatch.setattr(engine_module, "_write_bytes", _boom)

    result = await engine.generate_image(_payload(replace_node_id=_NODE_ID))

    assert result["ok"] is False
    assert result["error_code"] == "output-write-failed"
    active, queue = await read_generation_ownership_snapshots(
        workspace_base_dir=workspace_dir, queue_root_dir=queue_root
    )
    assert active.node_ids == {_NODE_ID}
    assert queue.node_ids == set()
    record = _active_record(ledger, f"image:{_PROMPT_ID}")
    assert record["recoveryPhase"] == phase
    assert record["lastFailureDisposition"] == disposition
    assert record["lastErrorCode"] == "output-write-failed"


async def test_账本_收口失败也不改结局(tmp_path: Path) -> None:
    """收口（留/清）失败同样只记日志：结局（成功/失败）已经定了，收尾失败不许改写判词。"""
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    ledger = _FakeLedger(settle_error=GenerationLedgerError("收口的时候锁超时"))
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True
    assert len(ledger.settled) == 1
    assert ledger.settled[0][1].keep_record is False


async def test_账本_取消时不折成失败回表(tmp_path: Path) -> None:
    """★ `CancelledError` 那条路照常上抛（与第 5 步 materializer 同一口径）。

    `_begin_ledger` / `_settle_ledger` 收的都是 `Exception`：取消不是"记账失败"，
    折成 `ok=False` 会让上层以为还能接着读结果。钉法：假账本的 `begin` 抛
    `CancelledError` ⇒ 它必须穿出来。
    """
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    ledger = _FakeLedger(begin_error=asyncio.CancelledError())
    engine = _engine(tmp_path, _FakeLibrary(), client, ledger=ledger)

    with pytest.raises(asyncio.CancelledError):
        await engine.generate_image(_payload())


# ── 12. 参考素材：工作区路径 → 传远端 → 注入参数值（图／视频／音频）──
#
# 这一节的链路：工作区路径 → `ComfyUIClient.upload_image` → 回执名注入提交格式。
# 值写进提交格式由 `WorkflowLibrary.inject` 收口（货单声明落点或键约定）。
#
# ★ 上传那一发**走 `httpx.MockTransport` 假远端**：这一格考的正是真客户端的坑①MIME、
# 坑②ASCII、`overwrite=true`、回执三格（`upload_image`，`comfyui_client.py`）
# ——手搓一个"直接回个名字"的假客户端会把这一整层从射程里抹掉（夹具替被测撑腰）。
# 发活 / 等出活 / 取货那三格复用第 6~8 节的既有假件（本文件一个字没改它们）。


def _upload_receipt(name: str, *, subfolder: str = "") -> httpx.Response:
    """假远端的上传回执（键名照 `/upload/image` 的真回执：`name` / `subfolder` / `type`）。"""
    return httpx.Response(200, json={"name": name, "subfolder": subfolder, "type": "input"})


@pytest.fixture
async def make_upload_client():
    """造一个"上传只连 MockTransport"的客户端，并交出它收到的请求清单。

    Why 交出请求清单而不是在 handler 里直接 assert：`httpx.MockTransport` 的 handler
    抛出的异常会被 httpx 包成 `TransportError`，断言失败会变成"网络错"的假象
    （`test_comfyui_client.py` 那条同款理由）。
    Why import 写在函数体内：不动顶部的 import 块，就在用到的地方取。
    """
    from engines.comfyui_client import ComfyUIClient

    opened: list[httpx.AsyncClient] = []

    def _make(handler: Any, **kwargs: Any) -> tuple[Any, list[httpx.Request]]:
        requests: list[httpx.Request] = []

        def _recording(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return handler(request)

        http = httpx.AsyncClient(transport=httpx.MockTransport(_recording))
        opened.append(http)
        return ComfyUIClient(http=http, **kwargs), requests

    yield _make
    for http in opened:
        await http.aclose()


class _UploadingClient(_FakeClient):
    """`_FakeClient` ＋ 一个**真的** `upload_image`（打假远端）。

    Why 只有上传这一格换真件：本文件要考的就是"图怎么上去、名字怎么回来、值怎么进注入"；
    发活 / 等出活 / 取货那三格复用既有假件。
    """

    def __init__(
        self, uploader: Any, upload_requests: list[httpx.Request], **kwargs: Any
    ) -> None:
        super().__init__(**kwargs)
        self.uploader = uploader
        self.upload_requests = upload_requests
        self.uploaded: list[tuple[Path, Any]] = []

    async def upload_image(self, path: Path, *, filename: Any = None) -> Any:
        self.uploaded.append((path, filename))
        return await self.uploader.upload_image(path, filename=filename)


class _EmptyNameUploader:
    """替身上传口：回一个**空名**的回执。

    ★ 牙与可达性：真客户端**今天挡住这一格**——`_uploaded_file_of`
    （`comfyui_client.py`）要求 `name` 非空，空名会当场抛
    `ComfyUIClientError`。本替身钉的是**本层契约**：真从哪儿弄来一个空名，
    也不许把空名注进工作流（那等于让云端那边找不到文件）。
    """

    async def upload_image(self, path: Path, *, filename: Any = None) -> Any:
        return _FakeReceipt(name="", subfolder="", type="input")


class _FakeReceipt:
    """一个最小的回执替身（适配器只读 `name` / `subfolder` / `type` 三格）。"""

    def __init__(self, *, name: str, subfolder: str, type: str) -> None:
        self.name = name
        self.subfolder = subfolder
        self.type = type


def _workspace_with_reference(
    tmp_path: Path, relative: str, data: bytes = b"\x89PNG-ref"
) -> Path:
    """造工作区 ＋ 里面一个参考图文件，回**工作区根**（＝适配器那一格 `output_root`
    ——接线时传的就是工作区根，`app.py` 建适配器那一段）。

    ★ 客户端与服务端的约定是**双落**：参考图在工作区里是**原名**，
    所以这里也按原名落。
    """
    workspace = tmp_path / "ws"
    target = workspace / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return workspace


# ── 12.1 主路径（路径 → 上传 → 注入 → 发活）─────────────────────────────


async def test_参考图_路径形态_上传后注入远端文件名(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """主路径：**工作区路径 → 传远端 → 回执那个名字进 `params` → 发活**。

    期望值：源必须是工作区里**普通文件**（`_reference_source_file`）、
    远端落地名是 `hub-<uuid>-<safeBase><ext>`（`comfyui_input_name`）、
    值最后进提交格式（`WorkflowLibrary.inject`）。

    ★ 送出去的名字**不是**工作区那个原名：客户端坑②闸（`_require_ascii_filename`）
    拒收非 ASCII，中文原名会当场被拒 ⇒ 走定名 helper（`_reference_upload_name`，
    落到 `comfyui_input_name`）另起一个 ASCII 名——服务端另起名，工作区原名不动。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_image(_payload(image_paths=["refs/cat.png"]))

    assert result["ok"] is True
    # ① 上传那一发：远端 `/upload/image`、multipart 字段名 `image`、字节就是那份文件
    assert len(client.upload_requests) == 1
    request = client.upload_requests[0]
    assert request.method == "POST"
    assert request.url.path == "/upload/image"
    assert request.headers["content-type"].startswith("multipart/form-data")
    sent_name = client.uploaded[0][1]
    assert sent_name.startswith("hub-") and sent_name.endswith(".png")
    assert sent_name.isascii() and "cat" in sent_name
    assert f'filename="{sent_name}"'.encode() in request.content
    assert b'name="image"' in request.content
    assert b"\x89PNG-ref" in request.content
    # `overwrite=true` 是**自定**那一格（`comfyui_client.py` 的 `FIELD_OVERWRITE`）
    assert b'name="overwrite"' in request.content
    assert b"\r\n\r\ntrue\r\n" in request.content
    # ② 注入：以载荷那个键名为参数名，值是**回执**里的名字
    assert library.injected == [
        ("w1", {"image_paths": "hub-echo-cat.png", "prompt": "画一只猫"})
    ]
    # ③ 发活：交出去的就是注入产物（老规矩，`is` 判等）
    assert client.submitted == [library.injected_result]


async def test_参考图_注入落点逐字核_真货单那一格(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """★ 落点核：货单声明 `image_paths` 落在节点 `3` 的输入 `image` 上 ⇒
    **提交格式那一格**（`api[<节点id>]["inputs"][<参数>]`）的值就是回执那个名字。

    binding 值经 `WorkflowLibrary.inject` 写进提交格式那一格
    （`api[<node_id>]["inputs"][<parameter>] = value`）——落点由货单声明或键约定定，
    本层不发明落点。
    """
    from engines.workflow_library import WorkflowLibrary

    workspace = _workspace_with_reference(tmp_path, "cat.png")
    workflows = tmp_path / "wf"
    workflows.mkdir()
    (workflows / "w1.json").write_text(
        json.dumps(
            {
                "3": {"class_type": "LoadImage", "inputs": {"image": "placeholder.png"}},
                "9": {"class_type": "SomeNode", "inputs": {"prompt": "旧的"}},
            }
        ),
        encoding="utf-8",
    )
    (workflows / "w1.manifest.json").write_text(
        json.dumps(
            {
                "params": {
                    "prompt": {"node": "9", "input": "prompt"},
                    "image_paths": {"node": "3", "input": "image"},
                }
            }
        ),
        encoding="utf-8",
    )
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, WorkflowLibrary(workflows), client)

    result = await engine.generate_image(_payload(image_paths=["cat.png"]))

    assert result["ok"] is True
    assert client.submitted == [
        {
            "3": {"class_type": "LoadImage", "inputs": {"image": "hub-echo-cat.png"}},
            "9": {"class_type": "SomeNode", "inputs": {"prompt": "画一只猫"}},
        }
    ]


async def test_参考图_多值按载荷顺序逐个上传_中文名另起ASCII名(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """一格里多项 ⇒ **逐个**上传、**顺序照载荷**（`REFERENCE_PATH_KEYS` 是复数）。

    ★ 中文原名这一格：坑②闸拒收非 ASCII ⇒ 适配器先另起 ASCII 名（`_reference_upload_name`
    落到 `comfyui_input_name`：`_ascii_base` 抹空后 `or media_kind` 兜底）——中文基名
    被抹空后落**媒种名** `image`。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/cat.png")
    (workspace / "refs" / "猫.png").write_bytes(b"\x89PNG-cat2")

    names = iter(["hub-1.png", "hub-2.png"])

    def handler(request: httpx.Request) -> httpx.Response:
        return _upload_receipt(next(names))

    uploader, requests = make_upload_client(handler)
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_image(
        _payload(image_paths=["refs/cat.png", "refs/猫.png"])
    )

    assert result["ok"] is True
    assert [path.name for path, _ in client.uploaded] == ["cat.png", "猫.png"]
    assert library.injected[0][1]["image_paths"] == ["hub-1.png", "hub-2.png"]
    sent_names = [filename for _, filename in client.uploaded]
    assert sent_names[0].startswith("hub-") and sent_names[0].endswith("cat.png")
    assert sent_names[1].isascii() and "-image.png" in sent_names[1]  # 抹空后退回媒种名


async def test_参考图_引用值排在载荷自带参数之后_且不动调用方那份(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """值的写入次序是**后写覆盖先写**，参考图值**最后**写
    ——本侧 v1 只有参考图这一个来源，照"参考图值最后写"：
    它排在载荷自带参数**之后**（万一同一落点撞车，参考图赢）。

    ★ 同时钉住：合并**不改调用方那份 `params`**（它是画布给的外部对象）。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)
    params = {"steps": 8}

    result = await engine.generate_image(_payload(params=params, image_paths=["cat.png"]))

    assert result["ok"] is True
    assert list(library.injected[0][1]) == ["steps", "image_paths", "prompt"]
    assert params == {"steps": 8}


# ── 12.2 回执、失败面与不认的形态 ───────────────────────────────────────


async def test_参考图_回执与预期不一致_按回执注入并留痕(
    tmp_path: Path, make_upload_client: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """回执说存成了别的名字（`UploadedFile` 的 docstring："服务端说存成什么就叫什么"）
    ⇒ 注入**回执那个名字**（远端真正认的是它），
    但两个名字都留痕（不许静默）；`subfolder` 非空同样留痕。

    ★ 有一处有意为之：适配器注入的是**回执那个名字**，不是自己拼的那个名字
    ——本侧走网络，名字听远端的。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    uploader, requests = make_upload_client(
        lambda request: _upload_receipt("hub-server-side.png", subfolder="sub")
    )
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    with caplog.at_level(logging.WARNING, logger="engines.comfyui_engine"):
        result = await engine.generate_image(_payload(image_paths=["cat.png"]))

    assert result["ok"] is True
    assert library.injected[0][1]["image_paths"] == "hub-server-side.png"
    assert client.uploaded[0][1] != "hub-server-side.png"  # 送出去的不是这个名
    warnings = [
        record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert any("hub-server-side.png" in message for message in warnings)
    assert any("sub" in message for message in warnings)


async def test_参考图_上传失败_回失败带客户端原话(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """远端那一发失败 ⇒ **回失败**（`reference-upload-failed`）＋ 客户端报的消息，且**不发活**。

    ★ 这一格是本侧处境新增：上传走网络，失败要当下报
    （与上传路由的 502 `COMFYUI_UPLOAD_FAILED` 同一条理由）。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    uploader, requests = make_upload_client(
        lambda request: httpx.Response(400, json={"error": {"message": "invalid image"}})
    )
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_image(_payload(image_paths=["cat.png"]))

    assert result["ok"] is False
    assert result["error_code"] == "reference-upload-failed"
    assert "HTTP 400" in result["error"] and "invalid image" in result["error"]
    assert client.submitted == [] and library.injected == []


async def test_参考图_回执没给名字_回失败(tmp_path: Path, make_upload_client: Any) -> None:
    """替身回一个**空名** ⇒ 不许把空名注进工作流（那等于让云端那边找不到文件）。

    牙与可达性见 `_EmptyNameUploader` 的头注（真客户端今天挡着这一格）。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    client.uploader = _EmptyNameUploader()
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_image(_payload(image_paths=["cat.png"]))

    assert result["ok"] is False
    assert result["error_code"] == "reference-upload-failed"
    assert "名字" in result["error"]  # 判词要说清是"回执没给名字"这一格
    assert client.submitted == [] and library.injected == []


@pytest.mark.parametrize(
    ("value", "needle"),
    [
        (["missing.png"], "工作区里没有"),
        (["../outside.png"], "落在工作区"),
        ("cat.png", "必须是路径数组"),
        ([123], "不是非空字符串"),
        (["stardust-ref:%7B%22kind%22%3A%22image%22%7D"], "工作区里没有"),
    ],
    ids=["盘上没有那个文件", "越出工作区", "整格不是数组", "项不是字符串", "画布引用URI"],
)
async def test_参考图_用不了的形态_回失败不静默(
    tmp_path: Path, make_upload_client: Any, value: Any, needle: str
) -> None:
    """用不了的形态**一律回失败**（`reference-paths-unsupported`）＋ 把值带进判词。

    四格：① 盘上没有那个文件 ⇐ `_reference_source_file` 的「工作区里没有」判词；
    ② 越出工作区 ⇐ 同一函数的「落在工作区外面」判词；
    ③ 整格不是数组 / 项不是字符串 ⇐ 四个键的产地就是 `list[str]`
    （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._live_upstream_paths`）；
    ④ `stardust-ref:` 画布引用 URI（`src/canvas/group_execution.py` 的 `CANVAS_REFERENCE_PREFIX`）
    **本文件不认**——把它变成文件是执行器那一层的事
    （`src/canvas/group_execution.py` 的 `canvas_references.prepare`），
    适配器手上没有那个服务。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    (tmp_path / "outside.png").write_bytes(b"\x89PNG-outside")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_image(_payload(image_paths=value))

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "image_paths" in result["error"] and needle in result["error"]
    assert client.upload_requests == [] and client.submitted == []


async def test_参考图_裸文件名不当直喂_一样走工作区那道闸(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """**直喂（"已是远端文件名"）本文件不做**——这一格把它钉住，免得被当成漏了。

    Why 不做（不是偷懒）：适配器**分不出**"远端文件名"与"工作区路径"——判据只在远端
    （那个名字在不在它的 input 区），而适配器没有查它的口子（`/object_info` 那一套本仓没接）。
    猜着直喂＝把一个可能不存在的名字注进工作流，失败点被推到云端出片那一刻
    （中间那几格要真机验）。
    ⇒ 唯一认的形状是**工作区里的文件**；这一格**不支持**。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_image(_payload(image_paths=["hub-1f0a-cat.png"]))

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "工作区里没有" in result["error"]
    assert client.upload_requests == [] and client.submitted == []


async def test_参考素材_文本路径照旧不放行(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """四键里**放行 `image_paths`、`video_paths` 与 `audio_paths`**
    （三个媒种走同一个上传口 `/upload/image`，multipart 字段名
    就是 `image`）——只剩 `text_paths` 回失败，判词里写明"只放行"这一层，不许把参考
    素材悄悄丢掉照跑（禁止静默失败）。

    ★ `text_paths` 为什么不放行：它是**执行器自己吃掉的引用文本**
    （`src/canvas/group_execution.py` 的 `CanvasGroupExecutor._live_upstream_text_paths`），没有往远端传的道理——这条论证没变过。
    """
    workspace = _workspace_with_reference(tmp_path, "cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_image(_payload(text_paths=["cat.png"]))

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "text_paths" in result["error"] and "只放行" in result["error"]
    assert client.upload_requests == [] and client.submitted == []


# ── 12.3 视频参考素材：与图同一条路 ─────────────────────────────────────
#
# ★ 本文件**不新造能力**：只是把 ComfyUI 适配器这道比路由层更窄的闸**对齐**过来——
# 路由层 `MEDIA_KINDS`（`comfyui_inputs.py`）本来就收 `"video"`，定名模板的媒种兜底
# 那一格（`comfyui_input_name`）早就认得它。
# ⚠ 远端 `/upload/image` 收不收**视频**文件：**未核**——本包不连云端，留作残留。


async def test_参考视频_路径形态_上传后注入远端文件名(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """视频参考素材主路径：**工作区里的视频 → 传远端 → 回执那个名字进 `params` → 发活**。

    与图共用同一路：同一个 `_reference_source_file`（工作区那道闸）、同一个
    `_reference_upload_name`（定名 helper）；只有媒种名换成 `video`
    （`REFERENCE_VIDEO_MEDIA_KIND`）——它是定名模板的第二参。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/clip.mp4", b"\x00\x00mp4-ref")
    uploader, requests = make_upload_client(
        lambda request: _upload_receipt("hub-echo-clip.mp4")
    )
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(_payload(video_paths=["refs/clip.mp4"]))

    assert result["ok"] is True
    # ① 上传那一发：同一个 `/upload/image` 口、multipart 字段名 `image`、字节就是那份文件
    assert len(client.upload_requests) == 1
    request = client.upload_requests[0]
    assert request.method == "POST"
    assert request.url.path == "/upload/image"
    sent_name = client.uploaded[0][1]
    assert sent_name.startswith("hub-") and sent_name.endswith(".mp4")
    assert f'filename="{sent_name}"'.encode() in request.content
    assert b'name="image"' in request.content
    assert b"\x00\x00mp4-ref" in request.content
    # ② 注入：以载荷那个键名为参数名（`video_paths`），值是回执里的名字
    assert library.injected == [
        ("w1", {"video_paths": "hub-echo-clip.mp4", "prompt": "画一只猫"})
    ]
    assert client.submitted == [library.injected_result]


async def test_参考素材_图与视频同带_两个键都上传都注入(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """边界：`image_paths` 与 `video_paths` 同时带 ⇒ **两个键都放行、各传各的**，
    各以**自己的键名**注入；上传顺序照 `REFERENCE_PATH_KEYS`（图在前、视频在后）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/cat.png")
    (workspace / "refs" / "clip.mp4").write_bytes(b"\x00\x00mp4-ref")

    names = iter(["hub-echo-cat.png", "hub-echo-clip.mp4"])

    def handler(request: httpx.Request) -> httpx.Response:
        return _upload_receipt(next(names))

    uploader, requests = make_upload_client(handler)
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(
        _payload(image_paths=["refs/cat.png"], video_paths=["refs/clip.mp4"])
    )

    assert result["ok"] is True
    assert [path.name for path, _ in client.uploaded] == ["cat.png", "clip.mp4"]
    assert library.injected == [
        (
            "w1",
            {
                "image_paths": "hub-echo-cat.png",
                "video_paths": "hub-echo-clip.mp4",
                "prompt": "画一只猫",
            },
        )
    ]
    assert client.submitted == [library.injected_result]


async def test_参考视频_中文名另起ASCII名_抹空后退回媒种名video(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """媒种名那一格：中文基名被抹空 ⇒ 定名 helper 退回 `REFERENCE_VIDEO_MEDIA_KIND`
    （`video`）——与图那条路退回 `image` 是同一格（`_ascii_base` 抹空后 `or media_kind`）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/片段.mp4", b"\x00\x00mp4-cn")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo.mp4"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(_payload(video_paths=["refs/片段.mp4"]))

    assert result["ok"] is True
    sent_name = client.uploaded[0][1]
    assert sent_name.isascii() and "-video.mp4" in sent_name
    assert library.injected[0][1]["video_paths"] == "hub-echo.mp4"


@pytest.mark.parametrize(
    ("value", "needle"),
    [
        (["missing.mp4"], "工作区里没有"),
        (["../outside.mp4"], "落在工作区"),
        ("clip.mp4", "必须是路径数组"),
        ([123], "不是非空字符串"),
    ],
    ids=["盘上没有那个文件", "越出工作区", "整格不是数组", "项不是字符串"],
)
async def test_参考视频_用不了的形态_回失败不静默(
    tmp_path: Path, make_upload_client: Any, value: Any, needle: str
) -> None:
    """视频项用不了 ⇒ 与图**同一个失败形状**（`reference-paths-unsupported`）＋判词里带
    键名与值；上传一发没打、发活没发（判据同 `test_参考图_用不了的形态_回失败不静默`）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/clip.mp4", b"\x00\x00mp4-ref")
    (tmp_path / "outside.mp4").write_bytes(b"\x00\x00outside")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo.mp4"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_video(_payload(video_paths=value))

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "video_paths" in result["error"] and needle in result["error"]
    assert client.upload_requests == [] and client.submitted == []


async def test_参考素材_视频形状不对时图一发都不传_先校验再处理(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """边界：图好好的、视频那格形状不对 ⇒ 整件回失败，且**图一发都没传**。

    Why 形状校验要**先于任何一发上传**：上传是收不回来的副作用（远端真的会多一份文件），
    而"外部输入先校验再处理"是底线第 6 条——两个键各自的形状都验完，才轮到传。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_video(
        _payload(image_paths=["refs/cat.png"], video_paths="refs/clip.mp4")
    )

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "video_paths" in result["error"] and "必须是路径数组" in result["error"]
    assert client.upload_requests == [] and client.submitted == []


async def test_参考视频_上传失败_回失败带客户端原话(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """远端那一发失败 ⇒ **回失败**（`reference-upload-failed`）＋客户端报的消息，且不发活
    （与图那条同一条路：上传走网络）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/clip.mp4", b"\x00\x00mp4-ref")
    uploader, requests = make_upload_client(
        lambda request: httpx.Response(400, json={"error": {"message": "invalid video"}})
    )
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(_payload(video_paths=["refs/clip.mp4"]))

    assert result["ok"] is False
    assert result["error_code"] == "reference-upload-failed"
    assert "HTTP 400" in result["error"] and "invalid video" in result["error"]
    assert client.submitted == [] and library.injected == []


# ── 12.4 音频参考素材：与前两个键同一条路 ──────────────────────────────
#
# ★ 放行的理由：① 路由层 `MEDIA_KINDS`（`comfyui_inputs.py`）**本来就收 `"audio"`**、
# 定名模板的媒种兜底那一格（`comfyui_input_name`）早就认得它 ⇒ 本文件仍是把 ComfyUI 侧
# 这道比路由层更窄的闸**对齐**过来（与视频那条同一个理由，不是新造能力）。
# ⚠ 远端 `/upload/image` 收不收**音频**文件：**未核**——本包不连云端，留作残留。


async def test_参考音频_路径形态_上传后注入远端文件名(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """音频参考素材主路径：**工作区里的音频 → 传远端 → 回执那个名字进 `params` → 发活**。

    与图／视频共用同一路：同一个 `_reference_source_file`（工作区那道闸）、同一个
    `_reference_upload_name`（定名 helper）；只有媒种名换成 `audio`
    （`REFERENCE_AUDIO_MEDIA_KIND`）——它是定名模板的第二参。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/tone.wav", b"RIFF-tone-ref")
    uploader, requests = make_upload_client(
        lambda request: _upload_receipt("hub-echo-tone.wav")
    )
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(_payload(audio_paths=["refs/tone.wav"]))

    assert result["ok"] is True
    # ① 上传那一发：同一个 `/upload/image` 口、multipart 字段名 `image`、字节就是那份文件
    assert len(client.upload_requests) == 1
    request = client.upload_requests[0]
    assert request.method == "POST"
    assert request.url.path == "/upload/image"
    sent_name = client.uploaded[0][1]
    assert sent_name.startswith("hub-") and sent_name.endswith(".wav")
    assert f'filename="{sent_name}"'.encode() in request.content
    assert b'name="image"' in request.content
    assert b"RIFF-tone-ref" in request.content
    # ② 注入：以载荷那个键名为参数名（`audio_paths`），值是回执里的名字
    assert library.injected == [
        ("w1", {"audio_paths": "hub-echo-tone.wav", "prompt": "画一只猫"})
    ]
    assert client.submitted == [library.injected_result]


async def test_参考素材_图视频音频同带_三个键都上传都注入(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """边界：三个参考键同时带 ⇒ **三个键都放行、各传各的**，各以**自己的键名**注入；
    上传顺序照 `REFERENCE_PATH_KEYS`（图在前、视频居中、音频在末）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/cat.png")
    (workspace / "refs" / "clip.mp4").write_bytes(b"\x00\x00mp4-ref")
    (workspace / "refs" / "tone.wav").write_bytes(b"RIFF-tone-ref")

    names = iter(["hub-echo-cat.png", "hub-echo-clip.mp4", "hub-echo-tone.wav"])

    def handler(request: httpx.Request) -> httpx.Response:
        return _upload_receipt(next(names))

    uploader, requests = make_upload_client(handler)
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(
        _payload(
            image_paths=["refs/cat.png"],
            video_paths=["refs/clip.mp4"],
            audio_paths=["refs/tone.wav"],
        )
    )

    assert result["ok"] is True
    assert [path.name for path, _ in client.uploaded] == ["cat.png", "clip.mp4", "tone.wav"]
    assert library.injected == [
        (
            "w1",
            {
                "image_paths": "hub-echo-cat.png",
                "video_paths": "hub-echo-clip.mp4",
                "audio_paths": "hub-echo-tone.wav",
                "prompt": "画一只猫",
            },
        )
    ]
    assert client.submitted == [library.injected_result]


async def test_参考音频_中文名另起ASCII名_抹空后退回媒种名audio(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """媒种名那一格：中文基名被抹空 ⇒ 定名 helper 退回 `REFERENCE_AUDIO_MEDIA_KIND`
    （`audio`）——与图那条路退回 `image`、视频那条退回 `video` 是同一格
    （`_ascii_base` 抹空后 `or media_kind`）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/片段.wav", b"RIFF-tone-cn")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo.wav"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(_payload(audio_paths=["refs/片段.wav"]))

    assert result["ok"] is True
    sent_name = client.uploaded[0][1]
    assert sent_name.isascii() and "-audio.wav" in sent_name
    assert library.injected[0][1]["audio_paths"] == "hub-echo.wav"


@pytest.mark.parametrize(
    ("value", "needle"),
    [
        (["missing.wav"], "工作区里没有"),
        (["../outside.wav"], "落在工作区"),
        ("tone.wav", "必须是路径数组"),
        ([123], "不是非空字符串"),
        (["stardust-ref:%7B%22kind%22%3A%22audio%22%7D"], "工作区里没有"),
    ],
    ids=["盘上没有那个文件", "越出工作区", "整格不是数组", "项不是字符串", "画布引用URI"],
)
async def test_参考音频_用不了的形态_回失败不静默(
    tmp_path: Path, make_upload_client: Any, value: Any, needle: str
) -> None:
    """音频项用不了 ⇒ 与图／视频**同一个失败形状**（`reference-paths-unsupported`）＋
    判词里带键名与值；上传一发没打、发活没发（判据同 `test_参考图_用不了的形态_回失败不静默`）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/tone.wav", b"RIFF-tone-ref")
    (tmp_path / "outside.wav").write_bytes(b"RIFF-outside")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo.wav"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_video(_payload(audio_paths=value))

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "audio_paths" in result["error"] and needle in result["error"]
    assert client.upload_requests == [] and client.submitted == []


async def test_参考素材_音频形状不对时图一发都不传_先校验再处理(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """边界：图好好的、音频那格形状不对 ⇒ 整件回失败，且**图一发都没传**。

    Why 形状校验要**先于任何一发上传**：上传是收不回来的副作用（远端真的会多一份文件），
    而"外部输入先校验再处理"是底线第 6 条——三个键各自的形状都验完，才轮到传。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/cat.png")
    uploader, requests = make_upload_client(lambda request: _upload_receipt("hub-echo-cat.png"))
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    engine = _engine(workspace, _FakeLibrary(), client)

    result = await engine.generate_video(
        _payload(image_paths=["refs/cat.png"], audio_paths="refs/tone.wav")
    )

    assert result["ok"] is False
    assert result["error_code"] == "reference-paths-unsupported"
    assert "audio_paths" in result["error"] and "必须是路径数组" in result["error"]
    assert client.upload_requests == [] and client.submitted == []


async def test_参考音频_上传失败_回失败带客户端原话(
    tmp_path: Path, make_upload_client: Any
) -> None:
    """远端那一发失败 ⇒ **回失败**（`reference-upload-failed`）＋客户端报的消息，且不发活
    （与图／视频那条同一条路：上传走网络）。
    """
    workspace = _workspace_with_reference(tmp_path, "refs/tone.wav", b"RIFF-tone-ref")
    uploader, requests = make_upload_client(
        lambda request: httpx.Response(400, json={"error": {"message": "invalid audio"}})
    )
    client = _UploadingClient(
        uploader, requests, submit_result=_submit_ok(), poll_result=_poll_done()
    )
    library = _FakeLibrary()
    engine = _engine(workspace, library, client)

    result = await engine.generate_video(_payload(audio_paths=["refs/tone.wav"]))

    assert result["ok"] is False
    assert result["error_code"] == "reference-upload-failed"
    assert "HTTP 400" in result["error"] and "invalid audio" in result["error"]
    assert client.submitted == [] and library.injected == []


# ── P-88 专项：`animated` → `videos` 对 digest key 与落点的影响 ─────────────
#
# 为什么单钉这一组（不只靠总数）：`category` 不只是"挑哪一组"的标签，它还进落点
# digest 的五格 key（`_output_digest`：`[promptId, executionNodeId, group,
# subfolder ?? "", filename]`）。`images` → `videos` 会**改变落点目录**
# ——必须逐格断言，不能被一个"全绿总数"盖过去。
#
# 金值**写死**（不现算）：现算与实现共用同一条公式，公式错时两边一起错。

_P88_NODE_ID = "9"
_P88_FILENAME = "clip_00001_.webm"
# sha256("p-1a2b3c\09\0images\0\0clip_00001_.webm").hex[:12]
_P88_IMAGES_DIGEST = "d0748099bab9"
# sha256("p-1a2b3c\09\0videos\0\0clip_00001_.webm").hex[:12]
_P88_VIDEOS_DIGEST = "5cfa4e2971a2"


async def _poll_outputs_from_history(
    history_outputs: Mapping[str, Any],
) -> tuple[OutputFile, ...]:
    """让**真解析器**（`ComfyUIClient.poll`）读一份 history outputs，拿回产物。

    Why 不直接手搓 `OutputFile(category=...)`：这一组钉的是"解析层把 `animated`
    认成视频"这件事；手搓会把被测的那一跳整个绕过去。
    """
    body = {
        _PROMPT_ID: {
            "status": {"completed": True, "status_str": "success", "messages": []},
            "outputs": history_outputs,
        }
    }
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=body))
    )
    try:
        polled = await ComfyUIClient(http=http).poll(_PROMPT_ID)
    finally:
        await http.aclose()
    return polled.outputs


async def test_P88_images_only_category与digest路径不变(tmp_path: Path) -> None:
    """①＋③：没有 `animated` ⇒ `category` 仍是 `images`，digest 与旧口径相同。"""
    outputs = await _poll_outputs_from_history(
        {
            _P88_NODE_ID: {
                "images": [
                    {"filename": _P88_FILENAME, "subfolder": "", "type": "output"}
                ]
            }
        }
    )

    assert [file.category for file in outputs] == ["images"]
    file = outputs[0]
    # key 五格（`_output_digest`）：逐格钉，次序错一位金值就对不上。
    assert [
        _PROMPT_ID,
        file.node_id,
        file.category,
        file.subfolder,
        file.filename,
    ] == [_PROMPT_ID, _P88_NODE_ID, "images", "", _P88_FILENAME]
    assert _output_digest(_PROMPT_ID, file) == _P88_IMAGES_DIGEST

    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    result = await _engine(tmp_path, _FakeLibrary(), client).generate_image(_payload())

    assert result["ok"] is True, result
    assert Path(result["outputs"][0]).parent.name == _P88_IMAGES_DIGEST
    assert Path(result["outputs"][0]) == _expected_path(tmp_path, _PROMPT_ID, file)


async def test_P88_animated_true_category是videos且digest按videos算(
    tmp_path: Path,
) -> None:
    """②＋③＋④：`images + animated:[true]` ⇒ `videos`；digest／落点走 videos 那一格。"""
    outputs = await _poll_outputs_from_history(
        {
            _P88_NODE_ID: {
                "images": [
                    {"filename": _P88_FILENAME, "subfolder": "", "type": "output"}
                ],
                "animated": [True],
            }
        }
    )

    assert [file.category for file in outputs] == ["videos"]
    file = outputs[0]
    assert [
        _PROMPT_ID,
        file.node_id,
        file.category,
        file.subfolder,
        file.filename,
    ] == [_PROMPT_ID, _P88_NODE_ID, "videos", "", _P88_FILENAME]
    assert _output_digest(_PROMPT_ID, file) == _P88_VIDEOS_DIGEST
    assert _P88_VIDEOS_DIGEST != _P88_IMAGES_DIGEST

    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done(file))
    result = await _engine(tmp_path, _FakeLibrary(), client).generate_video(_payload())

    assert result["ok"] is True, result
    assert Path(result["outputs"][0]).parent.name == _P88_VIDEOS_DIGEST
    assert Path(result["outputs"][0]) == _expected_path(tmp_path, _PROMPT_ID, file)


# ── P-361：未显式给种子时，本次提交换一枚随机种子 ──────────────────────
#
# 语义（三条一起才成立）：
# 1. 货单声明 `randomize_seed: true` ⇒ 调用方没给种子时，适配器在**本次提交**换一枚；
# 2. 调用方显式给（`params.seed`）⇒ 照给出的值用（可复现）；
# 3. 没声明的货单 ⇒ 一个字节都不动（不许把别的生成工作流一起改了）。


#: 仓库里的真工作流目录（本文件在 `<repo>/tests/engines/`）。
_REPO_WORKFLOW_ROOT = Path(__file__).resolve().parents[2] / "comfyui-workflows"

#: 两个 H3 工作流的种子落点（`RandomNoise.noise_seed`）。
_H3_SEED_NODE_ID = "140:129"
_H3_SEED_INPUT = "noise_seed"
_H3_WORKFLOW_IDS = ("h3_t2v", "h3_lipsync")


def _randomize_seed_manifest(param_name: str = "seed") -> WorkflowManifest:
    """一份声明了 `randomize_seed` 的货单；种子参数的落点指向 `_BASE_API` 里的节点。"""
    return WorkflowManifest(
        title=None,
        media_type=None,
        params={
            param_name: ParamSpec(spots=(LandingSpot("3", param_name),)),
        },
        randomize_seed=True,
    )


async def test_货单要求随机种子_未给时两次提交换到不同种子(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 核心判据：两次提交的 seed 不同，且都来自适配器这一层（调用方没给）。"""
    draws = iter([111, 222])
    seen_upper_bounds: list[int] = []

    def _draw(upper_bound: int) -> int:
        seen_upper_bounds.append(upper_bound)
        return next(draws)

    monkeypatch.setattr(workflow_library_module.secrets, "randbelow", _draw)
    library = _FakeLibrary(api=_SEED_API, manifest=_randomize_seed_manifest())
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload())
    await engine.generate_image(_payload())

    assert [params["seed"] for _, params in library.injected] == [111, 222]
    assert seen_upper_bounds == [workflow_library_module.RANDOM_SEED_UPPER_BOUND] * 2


async def test_货单要求随机种子_调用方显式给了就照用(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """可复现那一半：显式 seed 照给出的值进注入，适配器**不许**再换一枚。"""

    def _must_not_draw(upper_bound: int) -> int:
        raise AssertionError("调用方已显式给种子，引擎不该再换")

    monkeypatch.setattr(workflow_library_module.secrets, "randbelow", _must_not_draw)
    library = _FakeLibrary(api=_SEED_API, manifest=_randomize_seed_manifest())
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload(params={"seed": 424242}))

    assert library.injected == [("w1", {"seed": 424242, "prompt": "画一只猫"})]


async def test_货单没要求随机种子_一个种子都不补(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """炸半径：未声明的货单行为与今天完全一致（不因适配器改动被顺带随机化）。"""

    def _must_not_draw(upper_bound: int) -> int:
        raise AssertionError("货单没声明 randomize_seed，不该动种子")

    monkeypatch.setattr(workflow_library_module.secrets, "randbelow", _must_not_draw)
    manifest = WorkflowManifest(
        title=None,
        media_type=None,
        params={"seed": ParamSpec(spots=(LandingSpot("3", "seed"),))},
        randomize_seed=False,
    )
    library = _FakeLibrary(manifest=manifest)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload())

    assert library.injected == [("w1", {"prompt": "画一只猫"})]


def test_两个h3货单都声明随机种子_落点是140_129的noise_seed() -> None:
    """★ 两套工作流一起覆盖：`h3_t2v` 与 `h3_lipsync` 都必须声明同一套语义。"""
    library = WorkflowLibrary(_REPO_WORKFLOW_ROOT)

    for workflow_id in _H3_WORKFLOW_IDS:
        workflow = library.load(workflow_id)
        assert workflow.manifest is not None, workflow_id
        assert workflow.manifest.randomize_seed is True, workflow_id
        spec = workflow.manifest.params.get("seed")
        assert spec is not None, f"{workflow_id} 货单缺 seed 参数"
        assert [(spot.node_id, spot.input_name) for spot in spec.spots] == [
            (_H3_SEED_NODE_ID, _H3_SEED_INPUT)
        ], workflow_id
        # 工作流本体里种子是占位值 0（0＝随机，H3 也不例外），不是对照实验的固定种子。
        assert workflow.api[_H3_SEED_NODE_ID]["inputs"][_H3_SEED_INPUT] == 0, workflow_id


async def test_真h3工作流_两次提交注入的种子不同(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """端到端（真货单＋真注入，假 client）：提交体里的 `noise_seed` 两次不同。"""
    draws = iter([111, 222])
    monkeypatch.setattr(workflow_library_module.secrets, "randbelow", lambda upper: next(draws))
    library = WorkflowLibrary(_REPO_WORKFLOW_ROOT)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    for workflow_id in _H3_WORKFLOW_IDS:
        await engine.generate_video(_payload(model_id=workflow_id))

    assert [
        submitted[_H3_SEED_NODE_ID]["inputs"][_H3_SEED_INPUT]
        for submitted in client.submitted
    ] == [111, 222]


async def test_货单要求随机种子_键约定写法给的种子也算显式(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 显式种子的第二种写法：`140:129.noise_seed`（键约定）也必须赢。

    回归点：随机种子若只查货单名 `seed`，会追加在参数表尾部、注入时后写赢——
    调用方给的 `140:129.noise_seed` 被静默覆盖，"同种子可复现"当场失效。
    """
    monkeypatch.setattr(
        workflow_library_module.secrets,
        "randbelow",
        lambda upper: (_ for _ in ()).throw(AssertionError("显式给了就不该换")),
    )
    library = WorkflowLibrary(_REPO_WORKFLOW_ROOT)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_video(
        _payload(model_id="h3_t2v", params={"140:129.noise_seed": 424242})
    )

    assert (
        client.submitted[0][_H3_SEED_NODE_ID]["inputs"][_H3_SEED_INPUT] == 424242
    )


async def test_货单要求随机种子_但工作流里已钉死种子就尊重(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ "在图上把种子持久改成固定值"也是用户意图：随机值不许覆盖它。"""
    monkeypatch.setattr(
        workflow_library_module.secrets,
        "randbelow",
        lambda upper: (_ for _ in ()).throw(AssertionError("固定种子不许覆盖")),
    )
    pinned_api = {"3": {"class_type": "KSampler", "inputs": {"seed": 9}}}
    library = _FakeLibrary(api=pinned_api, manifest=_randomize_seed_manifest())
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    await engine.generate_image(_payload())

    assert library.injected == [("w1", {"prompt": "画一只猫"})]


# ── P-517：货单 params 声明了 mask 落点、载荷没给 ⇒ 补一张全图白蒙版 ────────
#
# 现场：`qwen_image_edit` 生成 ⇒ ComfyUI 400（`load_mask` 默认 `example_mask.png`
# 在运行时 input 目录不存在，`Invalid image file`）。生成链没有传蒙版的通道 ⇒
# 引擎在 library.load 之后、inject 之前补一张全图白 PNG 并传远端，回执名写进
# `params["mask"]`。判据只看 `manifest.params`（`ignored_params` 里的 mask 不算）。


def _mask_manifest(**kwargs: Any) -> WorkflowManifest:
    """一份 `params.mask → load_mask.image` 落点的货单（形状照 qwen_image_edit）。"""
    return WorkflowManifest(
        title=None,
        media_type="image",
        params={
            "mask": ParamSpec(spots=(LandingSpot("load_mask", "image"),)),
            "prompt": ParamSpec(spots=(LandingSpot("pos", "prompt"),)),
        },
        **kwargs,
    )


async def test_默认蒙版_货单声明mask落点且载荷没给_上传全图白并注入回执名(
    tmp_path: Path,
) -> None:
    """★ 主路径：上传 1 次全图白 PNG（64×64 RGB），`params["mask"]`＝回执名。"""
    import io

    from PIL import Image

    library = _FakeLibrary(manifest=_mask_manifest())
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(),
        upload_receipt_name="hub-echo-mask.png",
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True, result
    # 只 load 一次（`_load_injected_workflow` 改 async 后也不许多读）。
    assert library.loaded_ids == ["w1"]
    # 上传 1 次：名是既有定名规则（ASCII、.png）；字节是有效全白 PNG。
    assert len(client.uploaded) == 1
    assert len(client.uploaded_contents) == 1
    upload_path, upload_name = client.uploaded[0]
    assert isinstance(upload_path, Path)
    sent_name = str(upload_name)
    assert sent_name.startswith("hub-") and sent_name.endswith(".png")
    assert sent_name.isascii()
    raw = client.uploaded_contents[0]
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (64, 64)
        assert image.mode == "RGB"
        assert image.getpixel((0, 0)) == (255, 255, 255)
    # 注入收到回执名（`params["mask"]`），发活交的就是注入产物。
    assert library.injected == [
        ("w1", {"mask": "hub-echo-mask.png", "prompt": "画一只猫"})
    ]
    assert client.submitted == [library.injected_result]


async def test_默认蒙版_载荷已给mask_不调上传且原值进注入(tmp_path: Path) -> None:
    """载荷自己给了 `params.mask` ⇒ 不补（不调上传），原值原样进注入。"""
    library = _FakeLibrary(manifest=_mask_manifest())
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload(params={"mask": "m.png"}))

    assert result["ok"] is True, result
    assert client.uploaded == [] and client.uploaded_contents == []
    assert library.injected == [("w1", {"mask": "m.png", "prompt": "画一只猫"})]


async def test_默认蒙版_货单无mask落点_不调上传(tmp_path: Path) -> None:
    """无 mask 落点的货单零影响：一个上传都不发（`ignored_params` 不算落点）。"""
    no_mask_manifest = WorkflowManifest(
        title=None,
        media_type="image",
        params={"prompt": ParamSpec(spots=(LandingSpot("pos", "prompt"),))},
    )
    library = _FakeLibrary(manifest=no_mask_manifest)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True, result
    assert client.uploaded == []
    assert library.injected == [("w1", {"prompt": "画一只猫"})]


async def test_默认蒙版_ignored_params里有mask_不算落点不触发(tmp_path: Path) -> None:
    """★ `ignored_params` 里的 `mask` 是「声明忽略」——判据只看 `manifest.params`。

    `flux3_klein_redraw.manifest.json` 的 `ignored_params` 就有 `mask` 键；
    若拿它当落点，会凭空上传一张蒙版把别的货单也改了。
    """
    ignored_only = WorkflowManifest(
        title=None,
        media_type="image",
        params={"prompt": ParamSpec(spots=(LandingSpot("pos", "prompt"),))},
        ignored_params={"mask": "声明忽略，不算落点"},
    )
    library = _FakeLibrary(manifest=ignored_only)
    client = _FakeClient(submit_result=_submit_ok(), poll_result=_poll_done())
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is True, result
    assert client.uploaded == []
    assert library.injected == [("w1", {"prompt": "画一只猫"})]


async def test_默认蒙版_上传连不上_回运行时未启动且不发活(tmp_path: Path) -> None:
    """上传抛 `httpx.ConnectError` ⇒ 判 `runtime-not-running`（活没出门），不提交。"""
    library = _FakeLibrary(manifest=_mask_manifest())
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(),
        upload_error=httpx.ConnectError("连不上"),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "runtime-not-running"
    assert client.submitted == [] and library.injected == []


async def test_默认蒙版_上传被拒_回reference_upload_failed且不发活(
    tmp_path: Path,
) -> None:
    """上传抛 `ComfyUIClientError` ⇒ `reference-upload-failed`，判词点名全图蒙版。"""
    library = _FakeLibrary(manifest=_mask_manifest())
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(),
        upload_error=ComfyUIClientError("HTTP 500 上传失败"),
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "reference-upload-failed"
    assert "全图蒙版" in result["error"]
    assert client.submitted == [] and library.injected == []


async def test_默认蒙版_回执空名_回reference_upload_failed且不发活(
    tmp_path: Path,
) -> None:
    """回执没给出可用的名字 ⇒ 不许把空名注进工作流（同 `_reference_params` 同门）。"""
    library = _FakeLibrary(manifest=_mask_manifest())
    client = _FakeClient(
        submit_result=_submit_ok(),
        poll_result=_poll_done(),
        upload_receipt_name="",
    )
    engine = _engine(tmp_path, library, client)

    result = await engine.generate_image(_payload())

    assert result["ok"] is False
    assert result["error_code"] == "reference-upload-failed"
    assert "名字" in result["error"]
    assert client.submitted == [] and library.injected == []

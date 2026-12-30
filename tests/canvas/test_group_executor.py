"""执行器本体的单测：`canvas.group_execution.CanvasGroupExecutor`。

## 这一层钉什么

执行器要拉整个 `Canvas` + 工作区 + 真引擎；本文件把引擎边界全部换成
替身：`GenerateEngineStub` / `TextEngineStub` 记录载荷并按序回出参，`AssetsStub`
回资产行，`RecorderEventBus` 收事件，`FakeCanvasService` 回画布。

覆盖的契约：

- 入参闸与 400 门：groupId / nodeId 非字符串、重入、节点不存在、类型不对；
- noop 早退：空组与全被跳过的文案、executionId 照耗一个；
- 启动与后台链：`task:completed` 的 outputs 是字符串值、running 清空；
- `run_layers`：分层、失败即停、失败原因聚合与去重、skipped 计数；
- `dispatch_node`：图/视频/音频/文本四支的载荷形状、backend 解析、错误归一；
- 文本参考与画布边：按边解析上游图/视频/音频/文本，拼进 prompt 但不外传；
- 层间刷新：第二层起重新读画布，失败时继续用入口快照；
- `execute_node` 单卡入口与按 executionId 的组状态（登记/推进/终态/驱逐）。

夹具里的名册条目用与画布名册同形的模型 id 与 backend 值。
"""

import asyncio
import copy
import logging
import re
from typing import Any

import pytest

import canvas.group_execution as group_execution_module
from canvas.group_execution import (
    UNKNOWN_GENERATION_FAILURE,
    BadRequestError,
    CanvasGroupExecutor,
    build_group_failure_user_message,
)
from canvas.placeholder_lifecycle import compose_prompt_with_reference_text


# ── 替身（引擎边界以内的桩：只记录载荷、按设定回出参形状）───────────


class RecorderEventBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, payload))


class GenerateEngineStub:
    """记录每次调用；回什么由 `responses` 按顺序给（缺省 `{"ok": True}`）。"""

    def __init__(self, responses: list[Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.responses = responses or []

    async def _record(self, method: str, payload: dict[str, Any]) -> Any:
        self.calls.append((method, payload))
        if len(self.calls) <= len(self.responses):
            return self.responses[len(self.calls) - 1]
        return {"ok": True}

    async def generate_image(self, payload: dict[str, Any]) -> Any:
        return await self._record("generate_image", payload)

    async def generate_video(self, payload: dict[str, Any]) -> Any:
        return await self._record("generate_video", payload)

    async def generate_audio(self, payload: dict[str, Any]) -> Any:
        return await self._record("generate_audio", payload)


class TextEngineStub:
    def __init__(self, responses: list[Any] | None = None) -> None:
        self.calls: list[tuple[dict[str, Any], Any]] = []
        self.responses = responses or []

    async def generate_text(self, payload: dict[str, Any], signal: Any) -> Any:
        self.calls.append((payload, signal))
        if len(self.calls) <= len(self.responses):
            return self.responses[len(self.calls) - 1]
        return {"ok": True}


class AssetsStub:
    def __init__(self, records: dict[str, Any] | None = None) -> None:
        self.records = records or {}
        self.requested: list[str] = []

    async def get(self, asset_id: str) -> Any:
        self.requested.append(asset_id)
        return self.records.get(asset_id)


class FakeCanvasService:
    def __init__(self, canvas: dict[str, Any]) -> None:
        self.canvas = canvas

    async def get_canvas(self) -> dict[str, Any]:
        return self.canvas


# ── 夹具 ──────────────────────────────────────────────────────────────


def _node(node_id: str, node_type: str, data: dict | None = None, parent: str | None = None) -> dict:
    node: dict[str, Any] = {"id": node_id, "type": node_type, "positions": {}}
    if data is not None:
        node["data"] = data
    if parent is not None:
        node["parentId"] = parent
    return node


def _group_canvas(children: list[dict]) -> dict[str, Any]:
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [_node("g1", "group"), *children],
        "edges": [],
    }


def _executor(
    canvas: dict[str, Any],
    *,
    generate: GenerateEngineStub | None = None,
    text: TextEngineStub | None = None,
    assets: AssetsStub | None = None,
    bus: RecorderEventBus | None = None,
    model_registries: dict[str, list[dict[str, Any]]] | None = None,
) -> tuple[CanvasGroupExecutor, RecorderEventBus]:
    event_bus = bus or RecorderEventBus()
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(canvas),
        generate_engine=generate,
        text_engine=text,
        assets=assets,
        event_bus=event_bus,
        model_registries=model_registries,
    )
    return executor, event_bus


class _TextReferenceWorkspace:
    """文本参考夹具的工作区解析：`notes/brief.md` → `/ws/notes/brief.md`。"""

    def safe_resolve(self, relative: str) -> str:
        return f"/ws/{relative}"


async def _text_reference_read(path: str) -> str:
    """文本参考夹具的读文件口（只认夹具里那一条路径）。"""
    assert path == "/ws/notes/brief.md"
    return "  参考正文  \n"


def _text_reference_executor(generate: GenerateEngineStub) -> CanvasGroupExecutor:
    """带工作区读口的执行器：`t1` → `notes/brief.md`，正文固定「参考正文」。

    用来钉「文本参考桶进 executor 后由 `compose_media_prompt` 拼 prompt、
    **不进 image/video 引擎载荷**」这一族（三处载荷各一条）。
    """
    return CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])),
        generate_engine=generate,
        assets=AssetsStub({"t1": {"path": "notes/brief.md"}}),
        workspace_path=_TextReferenceWorkspace(),
        read_file=_text_reference_read,
    )


# ── 事件循环：整份文件共用一个 loop（execute 的后台 task 要活在同一 loop 上）──

import atexit

_EVENT_LOOP = asyncio.new_event_loop()
atexit.register(_EVENT_LOOP.close)


def _run(coro: Any) -> Any:
    return _EVENT_LOOP.run_until_complete(coro)


def _pump() -> None:
    """让后台 task 跑完（execute 里 ensure_future 的那一条链）。"""
    _EVENT_LOOP.run_until_complete(asyncio.sleep(0.05))


# ── execute：入参闸与 400 门 ──────────────────────────────────────


@pytest.mark.parametrize(
    "group_id",
    [None, "", 0, False, 5, ["g1"], {"id": "g1"}],
    ids=["null", "空串", "0", "false", "数字", "数组", "对象"],
)
def test_execute_groupId_不合契约_抛_400_原句(group_id: Any) -> None:
    """groupId 为空或不是字符串时抛 `BadRequestError("groupId is required")`。"""
    executor, _ = _executor(_group_canvas([]))
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute(group_id, "s1"))
    assert str(raised.value) == "groupId is required"


def test_execute_重入_抛_400_带_executionId() -> None:
    """`running` 的重入判据先于取画布——连画布都不取。"""
    executor, _ = _executor(_group_canvas([]))
    executor.running["g1"] = {"executionId": "abc-1", "groupId": "g1", "startedAt": 1}
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute("g1", "s1"))
    assert str(raised.value) == (
        "Group g1 is already executing (executionId=abc-1). Wait for the "
        "current run to finish or cancel via chat stop."
    )


def test_execute_组节点不在_抛_400_原句() -> None:
    executor, _ = _executor(_group_canvas([]))
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute("nope", "s1"))
    assert str(raised.value) == "Group node not found: nope"


def test_execute_不是组_抛_400_带类型名() -> None:
    """非组节点的消息模板；消息里的 `{type:'group'}` 是字面文本。"""
    canvas = {"version": 1, "mode": "freeform", "nodes": [_node("g1", "image")], "edges": []}
    executor, _ = _executor(canvas)
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute("g1", "s1"))
    assert str(raised.value) == (
        'Node g1 is type "image", not a group. Use canvas_get_node to inspect, '
        "or canvas_list_nodes({type:'group'}) to find a real group."
    )


# ── execute：noop 早退 ────────────────────────────────────────────


def test_execute_空组_noop_回计划与原句() -> None:
    """空组的 noop 文案。"""
    executor, _ = _executor(_group_canvas([]))
    result = _run(executor.execute("g1", "s1"))
    assert result["noop"] is True
    assert result["totalLayers"] == 0
    assert result["executableCount"] == 0
    assert result["totalChildren"] == 0
    assert result["skipped"] == {"nonExecutableCount": 0}
    assert result["message"] == "Group g1 is empty — nothing to execute."
    assert re.fullmatch(r"[0-9a-z]+-1", result["executionId"])


def test_execute_全被跳过_noop_文案带三个数字() -> None:
    """不可执行孩子的 noop 文案：总数与被跳过数进句子。"""
    canvas = _group_canvas([
        _node("a", "placeholder", {"status": "pending"}, parent="g1"),
        _node("b", "image", {"status": "pending"}, parent="g1"),
        _node("c", "table", parent="g1"),
        _node("d", "image", {"model_id": "m1", "status": "generating"}, parent="g1"),
        _node("e", "text", {"model_id": ""}, parent="g1"),
    ])
    executor, _ = _executor(canvas)
    result = _run(executor.execute("g1", "s1"))
    assert result["noop"] is True
    assert result["totalChildren"] == 5
    assert result["skipped"] == {"nonExecutableCount": 5}
    assert result["message"] == (
        "Group g1 has no re-executable children. All 5 child(ren) were skipped: "
        "5 non-re-executable node(s) (user uploads, placeholders, tables, or "
        "nested groups). No background task was started; the agent should "
        "respond now instead of waiting for a notification."
    )


def test_execute_noop_也消耗_executionId() -> None:
    """`next_execution_id` 在 noop 判据**之前**——计数器照推。"""
    executor, _ = _executor(_group_canvas([]))
    _run(executor.execute("g1", "s1"))
    assert executor.execution_counter == 1
    _run(executor.execute("g1", "s1"))
    assert executor.execution_counter == 2


# ── execute：启动路径 ─────────────────────────────────────────────


def test_execute_启动_回计划与启动句() -> None:
    """启动 payload 的五个键与启动句；启动句里的破折号是 em-dash。"""
    canvas = _group_canvas([
        _node("a", "image", {"model_id": "m1"}, parent="g1"),
        _node("b", "image", {"model_id": "m1"}, parent="g1"),
    ])
    generate = GenerateEngineStub()
    executor, _ = _executor(canvas, generate=generate)
    result = _run(executor.execute("g1", "s1"))
    assert result["noop"] is False
    assert result["totalLayers"] == 1
    assert result["executableCount"] == 2
    assert result["totalChildren"] == 2
    assert result["skipped"] == {"nonExecutableCount": 0}
    assert result["message"] == (
        "组执行已经启动（2 个节点，分布在 1 层）。"
        "跑完后系统会通过 task:completed 通知你。"
        "现在请结束当前回合——不要轮询。"
    )
    _pump()


def test_execute_启动_后台跑完清重入发_task_completed() -> None:
    """后台链：running 清空；`task:completed` 的 outputs 是**字符串**值。"""
    canvas = _group_canvas([
        _node("a", "image", {"model_id": "m1"}, parent="g1"),
        _node("b", "image", {"model_id": "m1"}, parent="g1"),
    ])
    generate = GenerateEngineStub()
    bus = RecorderEventBus()
    executor, _ = _executor(canvas, generate=generate, bus=bus)
    result = _run(executor.execute("g1", "s1"))
    assert "g1" in executor.running  # 立即返回时还在跑
    _pump()
    assert "g1" not in executor.running  # finally 清掉
    task_events = [p for (e, p) in bus.events if e == "task:completed"]
    assert len(task_events) == 1
    payload = task_events[0]
    assert payload["task_id"] == f"group-exec-{result['executionId']}"
    assert payload["status"] == "succeeded"
    assert payload["outputs"] == {
        "group_id": "g1",
        "completed_count": "2",
        "failed_count": "0",
        "skipped_count": "0",
    }
    assert "error_message" not in payload  # 空 error_message 整个键不带
    assert payload["session_id"] == "s1"  # session_id 非空才带


def test_execute_启动_engine_没接_节点失败_组失败() -> None:
    """引擎没接线 → dispatch 的 catch 归一化成 `ok: false` → 组 `failed`，
    错误消息是用户面中文聚合句（P-275：无英文壳、无节点 id），**不是** crash 那条
    （crash 只在 `run_layers` 自己抛时走，见下一条）。"""
    canvas = _group_canvas([
        _node("a", "image", {"model_id": "m1"}, parent="g1"),
    ])
    bus = RecorderEventBus()
    executor, _ = _executor(canvas, bus=bus)  # generate_engine=None
    _run(executor.execute("g1", "s1"))
    _pump()
    task_events = [p for (e, p) in bus.events if e == "task:completed"]
    assert len(task_events) == 1
    assert task_events[0]["status"] == "failed"
    assert task_events[0]["error_message"] == (
        "失败 1 个任务：Generation engine is not wired"
    )
    assert "g1" not in executor.running


def test_run_layers_自己抛_走_crash_handler(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`run_layers` **本身**抛时：用户面中文句 + running 清掉（finally 与 catch
    双删幂等），技术错误只进日志。"""

    class CrashingExecutor(CanvasGroupExecutor):
        async def run_layers(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("runner exploded")

    bus = RecorderEventBus()
    executor = CrashingExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])), event_bus=bus,
    )
    executor.running["g1"] = {"executionId": "x-1", "groupId": "g1", "startedAt": 1}
    plan = {"groupId": "g1", "layers": [], "executableCount": 0,
            "layerCount": 0, "totalChildren": 0, "skipped": {"nonExecutable": []}}
    _run(executor._run_layers_with_crash_handler(plan, {}, "x-1", "s1"))
    task_events = [p for (e, p) in bus.events if e == "task:completed"]
    assert len(task_events) == 1
    assert task_events[0]["status"] == "failed"
    assert task_events[0]["error_message"] == (
        "组执行异常退出——请重试；反复出现请反馈问题。"
    )
    assert "Group executor crashed" not in task_events[0]["error_message"]
    # P-275：技术错误只进日志（排障用），不上用户面。
    assert "runner exploded" in caplog.text
    assert "g1" not in executor.running


# ── run_layers：分层 / fail-fast / 计数 ──────────────────────────


def test_run_layers_失败即停_后面层不跑() -> None:
    """一层有失败就 break——第三层一次都不派。"""
    canvas = _group_canvas([])
    generate = GenerateEngineStub([
        {"ok": True},                     # 层 1：a 成功
        {"ok": False, "error": "boom"},   # 层 1：b 失败
    ])
    bus = RecorderEventBus()
    executor, _ = _executor(canvas, generate=generate, bus=bus)
    plan = {
        "groupId": "g1",
        "layers": [["a", "b"], ["c"], ["d", "e"]],
        "executableCount": 5,
        "layerCount": 3,
        "totalChildren": 5,
        "skipped": {"nonExecutable": []},
    }
    node_map = {
        "a": _node("a", "image", {"model_id": "m1"}),
        "b": _node("b", "image", {"model_id": "m1"}),
        "c": _node("c", "image", {"model_id": "m1"}),
        "d": _node("d", "image", {"model_id": "m1"}),
        "e": _node("e", "image", {"model_id": "m1"}),
    }
    _run(executor.run_layers(plan, node_map, "x-1", "s1"))
    assert [c[0] for c in generate.calls] == ["generate_image", "generate_image"]
    task_events = [p for (e, p) in bus.events if e == "task:completed"]
    payload = task_events[-1]
    assert payload["status"] == "failed"
    assert payload["outputs"] == {
        "group_id": "g1",
        "completed_count": "1",
        "failed_count": "1",
        "skipped_count": "0",
    }
    assert payload["error_message"] == "失败 1 个任务：boom"


def test_run_layers_失败文案_中文无英文壳无节点id_节点id只进日志(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """P-275：用户面 `error_message` 是中文聚合句，**不含**英文壳与内部节点 id；
    节点 id 只进结构日志（带 id＋原因）。"""
    generate = GenerateEngineStub([
        {"ok": False, "error": "原因甲"},
        {"ok": False, "error": "原因乙"},
    ])
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=generate, bus=bus)
    plan = {
        "groupId": "g1",
        "layers": [["ns-1001", "ns-1002"]],
        "executableCount": 2, "layerCount": 1, "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    node_map = {
        node_id: _node(node_id, "image", {"model_id": "m1"})
        for node_id in ("ns-1001", "ns-1002")
    }
    with caplog.at_level(logging.WARNING, logger="CanvasGroupExecutorService"):
        _run(executor.run_layers(plan, node_map, "x-1", "s1"))

    payload = [p for (e, p) in bus.events if e == "task:completed"][-1]
    message = payload["error_message"]
    assert message == "失败 2 个任务：原因甲；原因乙"
    assert "node(s) failed" not in message
    assert "ns-1001" not in message
    assert "ns-1002" not in message
    # 节点 id 只进日志：结构日志里 id 与原因都在。
    assert "ns-1001" in caplog.text
    assert "原因甲" in caplog.text


# ── P-275：引擎未给原因时，内部英文常量不许端上屏 ───────────────────


def test_build_group_failure_user_message_未知原因_翻成中文再参与去重() -> None:
    """`UNKNOWN_GENERATION_FAILURE` 是**内部英文常量**，不是给用户看的原因。

    引擎没给原因时 `normalize_failure` 必落这个值；原样进聚合句 ⇒ 用户读到
    「原因：unknown generation failure。」。这里先做**精确等值**替换成中文，
    再参与去重——同一个兜底原因挂在多个节点上时仍只列一次。
    """
    message = build_group_failure_user_message(
        [
            {"id": "a", "error": UNKNOWN_GENERATION_FAILURE},
            {"id": "b", "error": UNKNOWN_GENERATION_FAILURE},
        ]
    )
    assert message == "失败 2 个任务：未知原因"
    assert "unknown generation failure" not in message

    # 替换发生在去重之前：兜底常量与中文字面「未知原因」合并成一条。
    mixed = build_group_failure_user_message(
        [
            {"id": "a", "error": UNKNOWN_GENERATION_FAILURE},
            {"id": "b", "error": "未知原因"},
        ]
    )
    assert mixed == "失败 2 个任务：未知原因"


def test_build_group_failure_user_message_只做精确等值_不误伤含该短语的整句() -> None:
    """只替换**整条原因恰好等于**兜底常量——包含该短语的诊断句原样保留。"""
    sentence = f"engine said: {UNKNOWN_GENERATION_FAILURE}"
    message = build_group_failure_user_message([{"id": "a", "error": sentence}])
    assert message == f"失败 1 个任务：{sentence}"


def test_build_group_failure_user_message_未知原因与其它原因并存_兄弟原因不丢() -> None:
    """兜底原因被翻译后仍与其它兄弟原因并排出现，顺序按节点失败顺序。"""
    message = build_group_failure_user_message(
        [
            {"id": "a", "error": UNKNOWN_GENERATION_FAILURE},
            {"id": "b", "error": "工作流坏了"},
        ]
    )
    assert message == "失败 2 个任务：未知原因；工作流坏了"


def test_run_layers_相同原因_合并去重_失败数照实() -> None:
    """同一原因在多个节点上重复时合并成一句；`N` 仍按**失败节点数**照实报。"""
    generate = GenerateEngineStub([
        {"ok": False, "error": "同一个原因"},
        {"ok": False, "error": "同一个原因"},
    ])
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=generate, bus=bus)
    plan = {
        "groupId": "g1",
        "layers": [["a", "b"]],
        "executableCount": 2, "layerCount": 1, "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    node_map = {
        node_id: _node(node_id, "image", {"model_id": "m1"})
        for node_id in ("a", "b")
    }
    _run(executor.run_layers(plan, node_map, "x-1", "s1"))
    payload = [p for (e, p) in bus.events if e == "task:completed"][-1]
    assert payload["error_message"] == "失败 2 个任务：同一个原因"


def test_run_layers_失败超过三条_原因全部保留不吞() -> None:
    """P-275：失败原因全部保留（去重后），不截断成前三条（用户拿得到可行动线索）。"""
    generate = GenerateEngineStub([
        {"ok": False, "error": "e1"},
        {"ok": False, "error": "e2"},
        {"ok": False, "error": "e3"},
        {"ok": False, "error": "e4"},
        {"ok": False, "error": "e5"},
    ])
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=generate, bus=bus)
    plan = {
        "groupId": "g1",
        "layers": [["a", "b", "c", "d", "e"]],
        "executableCount": 5, "layerCount": 1, "totalChildren": 5,
        "skipped": {"nonExecutable": []},
    }
    node_map = {
        name: _node(name, "image", {"model_id": "m1"})
        for name in ("a", "b", "c", "d", "e")
    }
    _run(executor.run_layers(plan, node_map, "x-1", "s1"))
    payload = [p for (e, p) in bus.events if e == "task:completed"][-1]
    assert payload["error_message"] == "失败 5 个任务：e1；e2；e3；e4；e5"


def test_run_layers_skipped_count_进_outputs() -> None:
    executor, bus = _executor(_group_canvas([]), generate=GenerateEngineStub())
    plan = {
        "groupId": "g1",
        "layers": [["a"]],
        "executableCount": 1, "layerCount": 1, "totalChildren": 4,
        "skipped": {"nonExecutable": ["s1", "s2", "s3"]},
    }
    _run(executor.run_layers(plan, {"a": _node("a", "image", {"model_id": "m1"})}, "x-1", "s1"))
    payload = [p for (e, p) in bus.events if e == "task:completed"][-1]
    assert payload["outputs"]["skipped_count"] == "3"


# ── dispatch：引擎载荷的形状 ────────────────────────────────────


def test_dispatch_image_载荷键序与内容() -> None:
    """image 载荷：`prompt` 原样、空值键省略。"""
    generate = GenerateEngineStub()
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=generate, bus=bus)
    node = _node("n1", "image", {"model_id": "m1", "prompt": "画一只猫"})
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_image"
    assert list(payload.keys()) == [
        "backend", "model_id", "prompt", "display_prompt",
        "replace_node_id", "source_tool", "filename",
    ]
    # ★ 兜底＝**本地引擎那一个 backend**（E-16/E-17 同一条）：名册没有命中时走
    # `group_execution.default_backend_for` 的本地默认值；菜单卡带来的远端 backend
    # 值（如 nano_banana / minimax）在引擎闸前归一（见该方法的 docstring）。
    assert payload["backend"] == "comfyui"  # 名册没有 → default_backend_for
    assert payload["model_id"] == "m1"
    assert payload["prompt"] == "画一只猫"
    assert payload["display_prompt"] == "画一只猫"
    assert payload["replace_node_id"] == "n1"
    assert payload["source_tool"] == "canvas_execute_group"
    assert payload["filename"] == "group-rerun-n1"


def test_dispatch_image_空model_id与空prompt_键省略() -> None:
    """model_id 空值不带键；image 的 prompt 原样带（空串也带）。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "image", {"model_id": "", "prompt": ""})
    _run(executor.dispatch_node(node))
    payload = generate.calls[0][1]
    assert "model_id" not in payload  # model_id 空值不带键
    assert payload["prompt"] == ""  # image 的 prompt 是原样，空串也带


def test_dispatch_image_带视频引用路径_改走_generate_video() -> None:
    """image + 视频引用 → `generate_video`，载荷带 image_paths。"""
    generate = GenerateEngineStub()
    assets = AssetsStub({"v1": {"path": "media/ref.mp4"}})
    executor, _ = _executor(_group_canvas([]), generate=generate, assets=assets)
    node = _node("n1", "image", {
        "model_id": "m1", "prompt": "p",
        "referenceVideoIds": ["v1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_video"
    # image_paths 空表 → 不带键
    assert "image_paths" not in payload
    assert payload["video_paths"] == ["media/ref.mp4"]


def test_dispatch_image_文本引用拼进_prompt_且不把_text_paths_交给引擎() -> None:
    """`referenceTextIds` → 读文件 → `compose_media_prompt` 拼进 prompt。

    ★ 引擎只放行图/视频/音频三个参考桶；`text_paths` 必须由执行器吃掉
    （`src/engines/comfyui_engine.py` 的 `_reference_params` 带它会回
    `reference-paths-unsupported`）。这条钉子钉住"拼进去、但不外传"两半。
    """
    generate = GenerateEngineStub()
    executor = _text_reference_executor(generate)
    node = _node("n1", "image", {
        "model_id": "m1", "prompt": "画猫", "referenceTextIds": ["t1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_image"
    assert "text_paths" not in payload
    assert "<reference_text>" in payload["prompt"]
    assert "参考正文" in payload["prompt"]
    assert "<user_prompt>" in payload["prompt"]
    assert "画猫" in payload["prompt"]


def test_dispatch_image_带视频引用_文本参考仍拼进prompt_且video载荷不带text_paths() -> None:
    """image ＋ 视频引用 ⇒ 走 `generate_video`；文本桶同样只拼不外传。"""
    generate = GenerateEngineStub()
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])),
        generate_engine=generate,
        assets=AssetsStub({
            "t1": {"path": "notes/brief.md"},
            "v1": {"path": "media/ref.mp4"},
        }),
        workspace_path=_TextReferenceWorkspace(),
        read_file=_text_reference_read,
    )
    node = _node("n1", "image", {
        "model_id": "m1", "prompt": "画猫",
        "referenceVideoIds": ["v1"], "referenceTextIds": ["t1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_video"
    assert payload["video_paths"] == ["media/ref.mp4"]
    assert "text_paths" not in payload
    assert "<reference_text>" in payload["prompt"]
    assert "参考正文" in payload["prompt"]


def test_dispatch_video_文本参考拼进prompt_且video载荷不带text_paths() -> None:
    """video 节点：文本桶拼进去、不外传。"""
    generate = GenerateEngineStub()
    executor = _text_reference_executor(generate)
    node = _node("n1", "video", {
        "model_id": "m1", "prompt": "做成视频", "referenceTextIds": ["t1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_video"
    assert "text_paths" not in payload
    assert "<reference_text>" in payload["prompt"]
    assert "参考正文" in payload["prompt"]


def test_dispatch_image_prompt_已是拼装结果_组执行不套娃() -> None:
    """P-516：前端把提交体写回卡 `data.prompt` 后再走组执行器，compose 幂等不套娃。"""
    generate = GenerateEngineStub()
    executor = _text_reference_executor(generate)
    composed = compose_prompt_with_reference_text("参考正文", "画猫")
    node = _node("n1", "image", {
        "model_id": "m1", "prompt": composed, "referenceTextIds": ["t1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_image"
    assert payload["prompt"] == compose_prompt_with_reference_text("参考正文", "画猫")
    # 前导句本身含 `<reference_text>` 字样，按真正的参考段标记计段数。
    assert payload["prompt"].count("\n\n<reference_text>\n") == 1


def test_dispatch_image_空prompt带文本引用_参考正文兼作主指令() -> None:
    """空 prompt ＋ 文本引用 ⇒ 载荷恒带 `<user_prompt>` 段，参考正文兼作主指令。"""
    generate = GenerateEngineStub()
    executor = _text_reference_executor(generate)
    node = _node("n1", "image", {
        "model_id": "m1", "prompt": "", "referenceTextIds": ["t1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_image"
    assert "\n\n<user_prompt>\n参考正文\n</user_prompt>" in payload["prompt"]


def test_dispatch_audio_文本参考保持现状_仍带text_paths() -> None:
    """audio 分支：不拼 prompt，`text_paths` 照旧交给引擎。

    ★ 这一条与上面三条是一对：image/video 是"执行器吃掉"，audio 是"照旧传下去"。
    把三处一起删掉 `text_paths` 就会失败——防"顺手统一"。
    """
    generate = GenerateEngineStub()
    executor = _text_reference_executor(generate)
    node = _node("n1", "audio", {
        "model_id": "m1", "prompt": "念这段", "referenceTextIds": ["t1"],
    })
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    method, payload = generate.calls[0]
    assert method == "generate_audio"
    assert payload["text_paths"] == ["notes/brief.md"]
    # audio 不拼 prompt（`compose_media_prompt` 只对 image/video 生效）。
    assert payload["prompt"] == "念这段"


def _text_edge_canvas() -> dict[str, Any]:
    """群组夹具：文本卡（无模型 → 被跳过）→ 图像生成卡（可执行），两卡同组、一条边。

    节点 data 里**没有** `referenceTextIds`——上游文本只由画布边指出（P-297
    的形状）。
    """
    canvas = _group_canvas([
        _node("t1", "text", {"path": "notes/brief.md"}, parent="g1"),
        _node("n1", "image", {"model_id": "m1", "prompt": "画猫"}, parent="g1"),
    ])
    canvas["edges"] = [{"id": "e1", "source": "t1", "target": "n1"}]
    return canvas


def _text_edge_executor(canvas: dict[str, Any], generate: GenerateEngineStub) -> CanvasGroupExecutor:
    return CanvasGroupExecutor(
        canvas_service=FakeCanvasService(canvas),
        generate_engine=generate,
        assets=AssetsStub({"t1": {"path": "notes/brief.md"}}),
        workspace_path=_TextReferenceWorkspace(),
        read_file=_text_reference_read,
    )


def test_execute_首跑_上游文本节点正文拼进prompt_且节点data不写referenceTextIds() -> None:
    """P-297 首跑：群组执行按画布边解析上游文本节点。

    解析口径：
    - 先用**全图边**按目标节点归并（不限于组内边），再逐节点取入边源 id；
    - 文本桶 = 入边源文本卡的路径 + 节点 data 的 `referenceTextIds`，两者去重；
    - image/video 把文本拼进最终提示词，**不写回节点 data**。

    ★ 本用例钉住 P-297：首跑就要有正文，且边不落成持久化 id。
    """
    canvas = _text_edge_canvas()
    generate = GenerateEngineStub()
    executor = _text_edge_executor(canvas, generate)

    result = _run(executor.execute("g1", "s1"))
    assert result["executableCount"] == 1  # 文本卡无 model_id → 跳过
    _pump()

    method, payload = generate.calls[0]
    assert method == "generate_image"
    assert "<reference_text>" in payload["prompt"]
    assert "参考正文" in payload["prompt"]
    assert "<user_prompt>" in payload["prompt"] and "画猫" in payload["prompt"]
    # 文本桶由执行器吃掉，不外传给引擎（`comfyui_engine` 只放行图/视频/音频）。
    assert "text_paths" not in payload
    # ★ 不写回节点 data：画布边不落成持久化 id。
    image_data = next(n for n in canvas["nodes"] if n["id"] == "n1")["data"]
    assert "referenceTextIds" not in image_data


def test_execute_重跑_上游文本节点正文仍拼进prompt() -> None:
    """P-297 重跑：同一组连跑两次，第二次的提示词里仍带上游正文。

    重跑走的是同一条 `dispatch_node`（组内卡没有持久化 `referenceTextIds`，
    第一次跑也不会写它）——所以"第二次就没有正文"是这条链最容易漏的一格。
    """
    canvas = _text_edge_canvas()
    generate = GenerateEngineStub()
    executor = _text_edge_executor(canvas, generate)

    _run(executor.execute("g1", "s1"))
    _pump()
    _run(executor.execute("g1", "s1"))
    _pump()

    assert len(generate.calls) == 2
    for call_index, (method, payload) in enumerate(generate.calls, start=1):
        assert method == "generate_image"
        assert "<reference_text>" in payload["prompt"], f"第 {call_index} 次跑丢了参考段"
        assert "参考正文" in payload["prompt"], f"第 {call_index} 次跑丢了正文"
        assert "text_paths" not in payload


# ── P-315：图/视频/音频三桶按边解析 ─────────────────────────────


def _media_edge_canvas(
    upstream: dict,
    target: dict,
    *,
    extra_nodes: list[dict] | None = None,
    extra_edges: list[dict] | None = None,
) -> dict[str, Any]:
    """P-315 夹具：一张上游卡 → 一张目标卡、一条边（同组；边是全图口径）。

    上游卡不带 `model_id` ⇒ 不可重跑（`is_reexecutable_generation_node` 的
    model_id 闸），只当参考源——与 `_text_edge_canvas` 里文本卡的角色同形。
    """
    canvas = _group_canvas([upstream, target, *(extra_nodes or [])])
    canvas["edges"] = [
        {"id": "e1", "source": upstream["id"], "target": target["id"]},
        *(extra_edges or []),
    ]
    return canvas


def _media_edge_executor(
    canvas: dict[str, Any],
    generate: GenerateEngineStub,
    assets: AssetsStub | None = None,
) -> CanvasGroupExecutor:
    """媒体桶夹具的执行器：媒体参考不读工作区，无需接 `read_file`。"""
    return CanvasGroupExecutor(
        canvas_service=FakeCanvasService(canvas),
        generate_engine=generate,
        assets=assets,
    )


_UPSTREAM_IMAGE = _node("img1", "image", {"path": "imgs/up.png"}, parent="g1")
_IMAGE_TARGET = _node("n1", "image", {"model_id": "m1", "prompt": "画猫"}, parent="g1")


def test_execute_上游图片卡按边解析进image_paths() -> None:
    """P-315 图桶：连图卡跑组 ⇒ 工作流带 `image_paths`。

    图桶按画布边取上游卡的 `data.path`，再与持久化 `referenceImageIds`
    合并去重；执行后不把边写回节点 data。
    """
    canvas = _media_edge_canvas(_UPSTREAM_IMAGE, _IMAGE_TARGET)
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)

    result = _run(executor.execute("g1", "s1"))
    assert result["executableCount"] == 1  # 上游图卡无 model_id → 跳过
    _pump()

    method, payload = generate.calls[0]
    assert method == "generate_image"
    assert payload["image_paths"] == ["imgs/up.png"]
    # ★ 不写回节点 data：画布边不落成持久化 id（P-297 同款）。
    image_data = next(n for n in canvas["nodes"] if n["id"] == "n1")["data"]
    assert "referenceImageIds" not in image_data


def test_execute_重跑_上游图片卡仍进image_paths() -> None:
    """P-315 重跑：同一组连跑两次，第二次的 `image_paths` 仍在。

    目标卡没有持久化 `referenceImageIds`，第一次跑也不写——"第二次就没有
    上游图"是这条链最容易漏的一格（P-297 重跑同形）。
    """
    canvas = _media_edge_canvas(_UPSTREAM_IMAGE, _IMAGE_TARGET)
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)

    _run(executor.execute("g1", "s1"))
    _pump()
    _run(executor.execute("g1", "s1"))
    _pump()

    assert len(generate.calls) == 2
    for call_index, (method, payload) in enumerate(generate.calls, start=1):
        assert method == "generate_image"
        assert payload["image_paths"] == ["imgs/up.png"], (
            f"第 {call_index} 次跑丢了上游图"
        )


def test_execute_上游视频卡按边解析进video_paths() -> None:
    """P-315 视频桶：上游视频卡 → 视频生成卡，`video_paths` 按边进来。

    上游卡按 `type` 分桶（`video` 只进视频桶）；资产元回落口径见
    `group_execution._live_upstream_paths` 的 docstring。
    """
    canvas = _media_edge_canvas(
        _node("vid1", "video", {"path": "vids/up.mp4"}, parent="g1"),
        _node("n1", "video", {"model_id": "m1", "prompt": "动起来"}, parent="g1"),
    )
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)

    _run(executor.execute("g1", "s1"))
    _pump()

    method, payload = generate.calls[0]
    assert method == "generate_video"
    assert payload["video_paths"] == ["vids/up.mp4"]


def test_execute_上游音频卡进音频桶_image节点改走generate_video带audio_paths() -> None:
    """P-315 音频桶：上游音频卡连**图片**卡 ⇒ 改走 `generate_video` 且带
    `audio_paths`。

    Why 断言落在 image 节点上：audio 节点自身的引擎载荷只带 `text_paths`
    （`group_execution._run_generator_inner` 的 audio 支）——音频桶可见的出口
    是 image/video 节点：image 带音频参考时改走视频生成。
    """
    canvas = _media_edge_canvas(
        _node("aud1", "audio", {"path": "auds/up.mp3"}, parent="g1"),
        _node("n1", "image", {"model_id": "m1", "prompt": "配乐"}, parent="g1"),
    )
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)

    _run(executor.execute("g1", "s1"))
    _pump()

    method, payload = generate.calls[0]
    assert method == "generate_video"
    assert payload["audio_paths"] == ["auds/up.mp3"]
    assert "image_paths" not in payload


def test_execute_入边上游在前_持久化id在后_按路径去重() -> None:
    """P-315 次序与去重：入边上游卡在前、持久化 id 解析在后、同路径只留一次。

    两段共用一个去重集合（`group_execution._merge_reference_paths_live_first`）。
    夹具刻意让上游路径 ≠ 任何持久化路径、且持久化里有一条 dup 指回上游路径
    ——这样"次序颠倒"与"没去重"都会失败，不是碰巧绿。
    """
    canvas = _media_edge_canvas(
        _UPSTREAM_IMAGE,
        _node(
            "n1",
            "image",
            {
                "model_id": "m1",
                "prompt": "画猫",
                "referenceImageIds": ["a1", "a-dup"],
            },
            parent="g1",
        ),
    )
    assets = AssetsStub({
        "a1": {"path": "imgs/persisted.png"},
        "a-dup": {"path": "imgs/up.png"},  # 指回入边上游同路径 → 被去重
    })
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate, assets=assets)

    _run(executor.execute("g1", "s1"))
    _pump()

    _, payload = generate.calls[0]
    assert payload["image_paths"] == ["imgs/up.png", "imgs/persisted.png"]


def test_execute_两条入边同路径_只进一次() -> None:
    """P-315 桶内去重：两条入边指到同一路径，桶里只出现一次。"""
    canvas = _media_edge_canvas(
        _UPSTREAM_IMAGE,
        _IMAGE_TARGET,
        extra_nodes=[_node("img2", "image", {"path": "imgs/up.png"}, parent="g1")],
        extra_edges=[{"id": "e2", "source": "img2", "target": "n1"}],
    )
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)

    _run(executor.execute("g1", "s1"))
    _pump()

    _, payload = generate.calls[0]
    assert payload["image_paths"] == ["imgs/up.png"]


@pytest.mark.parametrize(
    "attach_where",
    ["node", "data"],
    ids=["顶层assetId", "data对应assetId"],
)
def test_execute_上游图片卡无path_按assetId回落资产行(attach_where: str) -> None:
    """P-315 assetId 回落：上游卡没有 `data.path` 时按 `assetId` 查资产行。

    先读节点 `data.path`；缺失时用顶层 `assetId`（其次 `data.assetId` 那份
    同名键）查资产行取 `path`；图/视频/音频桶同一口径。
    """
    upstream = _node("img1", "image", {}, parent="g1")
    if attach_where == "node":
        upstream["assetId"] = "a9"
    else:
        upstream["data"]["assetId"] = "a9"
    canvas = _media_edge_canvas(upstream, _IMAGE_TARGET)
    generate = GenerateEngineStub()
    executor = _media_edge_executor(
        canvas, generate, assets=AssetsStub({"a9": {"path": "imgs/fallback.png"}})
    )

    _run(executor.execute("g1", "s1"))
    _pump()

    _, payload = generate.calls[0]
    assert payload["image_paths"] == ["imgs/fallback.png"]


def test_execute_上游视频卡连图片卡_只进视频桶不进图桶() -> None:
    """P-315 类型分区：上游视频卡连图片卡，进的是目标节点的**视频桶**（按源卡
    `type=video` 收）→ 触发 image 的 video/audio 改道；但**不进图桶**
    （image_paths 必须缺席）。"""
    canvas = _media_edge_canvas(
        _node("vid1", "video", {"path": "vids/up.mp4"}, parent="g1"),
        _IMAGE_TARGET,
    )
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)

    _run(executor.execute("g1", "s1"))
    _pump()

    method, payload = generate.calls[0]
    assert method == "generate_video"
    assert payload["video_paths"] == ["vids/up.mp4"]
    assert "image_paths" not in payload


# ── P-421：同一组内层间刷新，上游新产物路径要进下游参考 ─────────────


class _RefreshCanvasService:
    """两层链的假画布服务：第一次读入口快照，第二次由场景决定返回什么。

    Why 不直接用 `FakeCanvasService`：P-421 要模拟「第一层跑完、第二层开始前，
    真画布上已经有了上游 `data.path`」这件事；读次数本身就是修复的观察量。
    """

    def __init__(self, canvas: dict[str, Any], second: Any) -> None:
        self.canvas = canvas
        self.second = second
        self.reads = 0

    async def get_canvas(self) -> Any:
        self.reads += 1
        if self.reads == 1:
            return copy.deepcopy(self.canvas)
        if self.second == "raise":
            raise RuntimeError("层间读画布失败")
        if self.second == "no-nodes":
            return {"version": 1}
        fresh = copy.deepcopy(self.canvas)
        if self.second == "changed-edges":
            fresh["edges"] = []
        return fresh


class _PathWritingEngine(GenerateEngineStub):
    """上游 `up` 生成成功时，把产物路径写回假画布（模拟 materializer 落盘）。"""

    def __init__(self, service: _RefreshCanvasService, source_node_id: str) -> None:
        super().__init__()
        self.service = service
        self.source_node_id = source_node_id

    async def generate_image(self, payload: dict[str, Any]) -> Any:
        result = await super().generate_image(payload)
        if payload.get("replace_node_id") == self.source_node_id:
            for node in self.service.canvas.get("nodes", []):
                if isinstance(node, dict) and node.get("id") == self.source_node_id:
                    node.setdefault("data", {})["path"] = "outputs/up-new.png"
        return result


def _two_layer_canvas() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """up（第 1 层，可重跑）→ down（第 2 层）；入口快照里 up 还没有 path。"""
    up = _node("up", "image", {"model_id": "m1", "prompt": "上游"}, parent="g1")
    down = _node("down", "image", {"model_id": "m1", "prompt": "下游"}, parent="g1")
    canvas = _group_canvas([up, down])
    canvas["edges"] = [{"id": "e-up-down", "source": "up", "target": "down"}]
    plan = {
        "groupId": "g1",
        "layers": [["up"], ["down"]],
        "executableCount": 2,
        "layerCount": 2,
        "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    return canvas, {"up": up, "down": down}, plan


def _run_two_layers(
    service: _RefreshCanvasService,
    *,
    caplog: pytest.LogCaptureFixture | None = None,
) -> tuple[list[tuple[str, dict[str, Any]]], list[dict[str, Any]]]:
    canvas = service.canvas
    node_map = {
        node["id"]: node
        for node in canvas["nodes"]
        if node.get("id") in {"up", "down"}
    }
    plan = {
        "groupId": "g1",
        "layers": [["up"], ["down"]],
        "executableCount": 2,
        "layerCount": 2,
        "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    engine = _PathWritingEngine(service, "up")
    executor = CanvasGroupExecutor(canvas_service=service, generate_engine=engine)
    # 入口快照必须是独立副本：真实执行里 materializer 写的是真画布，快照不会
    # 跟着变；共用同一对象时，即使没刷新也会读到新 path，测试就测不出刷新缺失。
    token = group_execution_module._EXECUTION_CANVAS.set(copy.deepcopy(canvas))
    try:
        if caplog is None:
            _run(executor.run_layers(plan, node_map, "x-421", "s1"))
        else:
            with caplog.at_level(logging.WARNING, logger="CanvasGroupExecutorService"):
                _run(executor.run_layers(plan, node_map, "x-421", "s1"))
    finally:
        group_execution_module._EXECUTION_CANVAS.reset(token)
    return engine.calls, plan["layers"]  # 第二项只为让调用方确认层序


def _down_payload(calls: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    down = [payload for method, payload in calls if payload.get("replace_node_id") == "down"]
    assert len(down) == 1, calls
    return down[0]


def test_run_layers_层间刷新_上游新产物路径进下游image_paths() -> None:
    """P-421：up 在第 1 层写出 path 后，down 第 2 层必须把它当参考图。

    首读（层 1 前）无 path、次读（层 2 前）有 path；执行器在每层 dispatch 前
    重新读画布，down 拿到的 `image_paths` 才不会是空的。
    """
    service = _RefreshCanvasService(_two_layer_canvas()[0], second="fresh")
    calls, _ = _run_two_layers(service)

    assert service.reads == 2, "两层链应在每层 dispatch 前各读一次画布"
    assert _down_payload(calls)["image_paths"] == ["outputs/up-new.png"]


def test_run_layers_层间刷新失败_沿用旧快照不崩(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """次读抛错：warn ＋ 继续用入口快照，组继续跑，不把一次读盘失败变成组崩溃。"""
    service = _RefreshCanvasService(_two_layer_canvas()[0], second="raise")
    calls, _ = _run_two_layers(service, caplog=caplog)

    payload = _down_payload(calls)
    assert "image_paths" not in payload
    assert caplog.records, "层间刷新失败必须留下 warning，不能静默"


def test_run_layers_层间刷新无nodes键_不崩且视为空表() -> None:
    """次读回 `{"version": 1}`（没有 nodes）：按空表处理，不炸、也不编路径。"""
    service = _RefreshCanvasService(_two_layer_canvas()[0], second="no-nodes")
    calls, _ = _run_two_layers(service)

    assert "image_paths" not in _down_payload(calls)


def test_run_layers_层间刷新只换nodes_edges保留入口快照() -> None:
    """刷新后 edges 被换空：仍按入口快照的边找到 up→down，路径不丢。

    边在开跑时定格；刷新只换 nodes，若把 edges 也换成新画布，下游就拿不到上游。
    """
    service = _RefreshCanvasService(_two_layer_canvas()[0], second="changed-edges")
    calls, _ = _run_two_layers(service)

    assert _down_payload(calls)["image_paths"] == ["outputs/up-new.png"]


def test_dispatch_node_无快照_上游媒体边不解析() -> None:
    """P-315 无快照契约（P-297 同款）：直接调 `dispatch_node` 的调用方看不到
    `_EXECUTION_CANVAS` 快照 ⇒ 不解析上游媒体边。"""
    canvas = _media_edge_canvas(_UPSTREAM_IMAGE, _IMAGE_TARGET)
    generate = GenerateEngineStub()
    executor = _media_edge_executor(canvas, generate)
    node = next(n for n in canvas["nodes"] if n["id"] == "n1")

    outcome = _run(executor.dispatch_node(node))

    assert outcome == {"nodeId": "n1", "ok": True}
    _, payload = generate.calls[0]
    assert "image_paths" not in payload


def test_dispatch_video_空prompt_键省略() -> None:
    """video 的空串 prompt 整个键不带。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "video", {"model_id": "m1", "prompt": ""})
    _run(executor.dispatch_node(node))
    payload = generate.calls[0][1]
    assert "prompt" not in payload
    assert payload["display_prompt"] == ""
    assert payload["backend"] == "comfyui"  # Video 的兜底 backend → 归一见上


def test_dispatch_audio_载荷只有四个路径键之外的最小集() -> None:
    """audio 载荷：没有 display_prompt / image_paths / video_paths。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "audio", {"model_id": "m1", "prompt": "p"})
    _run(executor.dispatch_node(node))
    method, payload = generate.calls[0]
    assert method == "generate_audio"
    assert "display_prompt" not in payload
    assert "image_paths" not in payload
    assert payload["backend"] == "comfyui"  # Audio 的兜底 backend → 归一见上


def test_dispatch_不支持的类型_unsupported_type() -> None:
    """default 分支：`unsupported-type:<type>`。

    ⚠️ 走得到这一格的前提是**过了 backend 闸**——不带 backend 的非媒体类型先死在
    `无法解析后端`，所以这里给一个 `data.backend` 让它走到 default
    分支。
    """
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "table", {"model_id": "m1", "backend": "x"})
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {
        "nodeId": "n1",
        "ok": False,
        "error": "unsupported-type:table",
        # displayError 有信息量 → userMessage = error 本身
        "userMessage": "unsupported-type:table",
        "errorStatus": "error",
    }
    assert generate.calls == []


def test_dispatch_backend_三级定夺_data_backend_优先() -> None:
    """`data.backend` 非空字符串才用；空串落下。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "image", {"model_id": "m1", "prompt": "p", "backend": ""})
    _run(executor.dispatch_node(node))
    assert generate.calls[0][1]["backend"] == "comfyui"  # 空串 → 落下 → 兜底（归一见上）

    generate2 = GenerateEngineStub()
    executor2, _ = _executor(_group_canvas([]), generate=generate2)
    node2 = _node("n1", "image", {"model_id": "m1", "prompt": "p", "backend": "my_backend"})
    _run(executor2.dispatch_node(node2))
    assert generate2.calls[0][1]["backend"] == "my_backend"


def test_dispatch_backend_名册命中() -> None:
    """名册条目按 `id` 或 `model_name` 命中。"""
    registry_image = [{
        "id": "banana-2",
        "name": "General Image 2",
        "seriesId": "banana",
        "publicToken": "banana_2",
        "region": "domestic",
        "backend": "nano_banana",
        "model_name": "nano_banana_2_flash",
    }]
    generate = GenerateEngineStub()
    executor, _ = _executor(
        _group_canvas([]), generate=generate,
        model_registries={"image": registry_image},
    )
    node = _node("n1", "image", {"model_id": "nano_banana_2_flash", "prompt": "p"})
    _run(executor.dispatch_node(node))
    assert generate.calls[0][1]["backend"] == "nano_banana"


def test_dispatch_没有backend_回_unable_to_resolve() -> None:
    """三级都空 → 回 outcome——**不抛**。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "sticker", {"model_id": "m1"})
    outcome = _run(executor.dispatch_node(node))
    assert outcome["ok"] is False
    assert outcome["error"] == "无法为 sticker 节点 n1 解析后端（model_id=m1）"
    assert generate.calls == []


def test_dispatch_engine_抛_归一化成_outcome() -> None:
    """catch 路径：抛错归一化 + mark 带 error（无 startedAt）。"""
    class ThrowingEngine(GenerateEngineStub):
        async def generate_image(self, payload: dict[str, Any]) -> Any:
            raise RuntimeError("vendor exploded")

    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=ThrowingEngine(), bus=bus)
    node = _node("n1", "image", {"model_id": "m1", "prompt": "p"})
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {
        "nodeId": "n1",
        "ok": False,
        "error": "vendor exploded",
        # displayError 有信息量 → userMessage = error 本身
        "userMessage": "vendor exploded",
        "errorStatus": "error",
    }
    marks = [p for (e, p) in bus.events if e == "canvas:node-generating" and p["action"] == "mark"]
    # 两个 mark：先 generating（无 error → 有 startedAt），后失败（有 error → 无 startedAt）
    assert len(marks) == 2
    assert "generationStartedAt" in marks[0]
    assert marks[1]["error"] == "vendor exploded"
    assert "generationStartedAt" not in marks[1]


def test_dispatch_engine_ok_false_同一条失败链() -> None:
    """引擎回 ok:false → mark 带 error 与 errorStatus。"""
    generate = GenerateEngineStub([{"ok": False, "error": "boom"}])
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=generate, bus=bus)
    node = _node("n1", "image", {"model_id": "m1", "prompt": "p"})
    outcome = _run(executor.dispatch_node(node))
    assert outcome["ok"] is False
    assert outcome["error"] == "boom"
    marks = [p for (e, p) in bus.events if p.get("action") == "mark"]
    assert marks[-1]["error"] == "boom"
    assert marks[-1]["errorStatus"] == "error"


def test_dispatch_text_名册命中_id覆盖_model_id() -> None:
    """TEXT_MODELS 命中：`entry.id` 覆盖 model_id；backend 值来自名册条目。"""
    registry_text = [{
        "id": "minimaxHub/MiniMax-M3",
        "name": "MiniMax M3",
        "model_name": "MiniMax-M3",
        "provider": "minimaxHub",
        "backend": "text_anthropic",
    }]
    text = TextEngineStub()
    bus = RecorderEventBus()
    executor, _ = _executor(
        _group_canvas([]), text=text, bus=bus,
        model_registries={"text": registry_text},
    )
    node = _node("n1", "text", {"model_id": "MiniMax-M3", "prompt": "p", "params": {"temperature": "0.7"}})
    outcome = _run(executor.dispatch_node(node))
    assert outcome == {"nodeId": "n1", "ok": True}
    payload, signal = text.calls[0]
    assert payload == {
        "model_id": "minimaxHub/MiniMax-M3",  # entry.id 覆盖
        "prompt": "p",
        "params": {"temperature": "0.7"},
        "replace_node_id": "n1",
        "source_node_id": "n1",
    }
    assert signal is None
    # pending 的 mark：有 backend（名册带），**没有** generationStartedAt
    marks = [p for (e, p) in bus.events if p.get("action") == "mark"]
    assert marks[0]["phase"] == "pending"
    assert marks[0]["model"] == "minimaxHub/MiniMax-M3"
    assert marks[0]["backend"] == "text_anthropic"
    assert "generationStartedAt" not in marks[0]
    # 成功 → clear
    assert any(e == "canvas:node-generating" and p["action"] == "clear" for (e, p) in bus.events)


def test_dispatch_text_名册未命中_model_id原样() -> None:
    text = TextEngineStub()
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), text=text, bus=bus)
    node = _node("n1", "text", {"model_id": "raw-model", "prompt": "p"})
    _run(executor.dispatch_node(node))
    assert text.calls[0][0]["model_id"] == "raw-model"
    marks = [p for (e, p) in bus.events if p.get("action") == "mark"]
    assert "backend" not in marks[0]  # 名册没命中 → presentation 不带 backend


def test_dispatch_text_空params_键省略() -> None:
    """空 params 整个键不带。"""
    text = TextEngineStub()
    executor, _ = _executor(_group_canvas([]), text=text)
    node = _node("n1", "text", {"model_id": "m1", "prompt": "p", "params": {}})
    _run(executor.dispatch_node(node))
    assert "params" not in text.calls[0][0]


def test_dispatch_params_只收字符串值() -> None:
    """`read_string_record`：非字符串值全丢。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_group_canvas([]), generate=generate)
    node = _node("n1", "image", {
        "model_id": "m1", "prompt": "p",
        "params": {"a": "1", "b": 2, "c": None, "d": ["x"], "e": True},
    })
    _run(executor.dispatch_node(node))
    assert generate.calls[0][1]["params"] == {"a": "1"}


def test_read_string_record_非对象恒回空表() -> None:
    """非对象恒回空表 `{}`（不是 None）。"""
    executor = CanvasGroupExecutor(canvas_service=FakeCanvasService(_group_canvas([])))
    assert executor.read_string_record(None) == {}
    assert executor.read_string_record(5) == {}
    assert executor.read_string_record("x") == {}
    assert executor.read_string_record([]) == {}  # 数组也是对象，但没有条目
    assert executor.read_string_record(["a", 1, "b"]) == {"0": "a", "2": "b"}


def test_resolve_asset_paths_静默跳过找不到的() -> None:
    """资产行的 `path` 真值才收；`path: ""` 不带。"""
    assets = AssetsStub({"a1": {"path": "m/a.png"}, "a2": {}, "a3": {"path": ""}})
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])), assets=assets,
    )
    assert _run(executor.resolve_asset_paths(["a1", "a2", "a3", "a4"])) == ["m/a.png"]
    assert _run(executor.resolve_asset_paths([])) == []


def test_next_execution_id_形状() -> None:
    """时间戳的 36 进制 + 计数器。"""
    executor = CanvasGroupExecutor(canvas_service=FakeCanvasService(_group_canvas([])))
    first = executor.next_execution_id()
    second = executor.next_execution_id()
    assert re.fullmatch(r"[0-9a-z]+-1", first)
    assert re.fullmatch(r"[0-9a-z]+-2", second)
    assert first.rsplit("-", 1)[0] == second.rsplit("-", 1)[0]


def test_compose_media_prompt_空路径原样回() -> None:
    executor = CanvasGroupExecutor(canvas_service=FakeCanvasService(_group_canvas([])))
    assert _run(executor.compose_media_prompt("p", [])) == "p"


def test_compose_media_prompt_引用服务没接_抛() -> None:
    """引用服务没接 → `Reference service unavailable`；是引用 URI 就重抛——
    实体目标除外。"""
    import json as _json
    from urllib.parse import quote

    def ref_uri(ref: dict) -> str:
        return "stardust-ref:" + quote(
            _json.dumps(ref, separators=(",", ":")),
            safe="A-Za-z0-9-_.!~*'()",
        )

    executor = CanvasGroupExecutor(canvas_service=FakeCanvasService(_group_canvas([])))
    uri = ref_uri({"source": "project", "id": "a", "scope": "s", "name": "n", "kind": "text"})
    with pytest.raises(RuntimeError, match="参考服务不可用"):
        _run(executor.compose_media_prompt("p", [uri]))


def test_compose_media_prompt_实体目标_直接空串() -> None:
    """实体目标 → 空串——不碰引用服务。"""
    import json as _json
    from urllib.parse import quote

    def ref_uri(ref: dict) -> str:
        return "stardust-ref:" + quote(
            _json.dumps(ref, separators=(",", ":")),
            safe="A-Za-z0-9-_.!~*'()",
        )

    executor = CanvasGroupExecutor(canvas_service=FakeCanvasService(_group_canvas([])))
    uri = ref_uri({
        "source": "subject", "id": "s1", "scope": "s1", "name": "n",
        "kind": "text", "target": "entity",
    })
    # 实体目标 → 空串 → 被过滤掉 → 与 prompt 原样拼接 → 原样回
    assert _run(executor.compose_media_prompt("p", [uri])) == "p"


def test_compose_media_prompt_普通路径读文件并拼接() -> None:
    """非 URI 路径：读文件 + trim + 按参考段格式拼。"""
    read_files: list[str] = []

    async def fake_read(path: str) -> str:
        read_files.append(path)
        return " 引用文本 \n"

    class Workspace:
        def safe_resolve(self, relative: str) -> str:
            return f"/ws/{relative}"

    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])),
        workspace_path=Workspace(),
        read_file=fake_read,
    )
    result = _run(executor.compose_media_prompt("画猫", ["notes/a.md"]))
    assert read_files == ["/ws/notes/a.md"]
    # 参考段：正文包在 <reference_text>，用户提示词包在 <user_prompt>
    assert "<reference_text>" in result
    assert "引用文本" in result
    assert "<user_prompt>" in result
    assert "画猫" in result


def test_emit_node_generating_空值字段不带() -> None:
    """prompt/model/backend/phase 空串不带；error 只看键是否存在。"""
    bus = RecorderEventBus()
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])), event_bus=bus,
    )
    executor.emit_node_generating("n1", "mark", {
        "prompt": "", "model": "", "modelId": "", "backend": "", "phase": "pending",
        "params": {}, "error": "",
    })
    payload = bus.events[-1][1]
    assert payload == {
        "type": "canvas_node_generating",
        "nodeId": "n1",
        "action": "mark",
        "phase": "pending",  # 非空字符串带上
        "error": "",  # error 只看键是否存在：给了空串也带
    }


def test_emit_task_completed_空字段不带() -> None:
    """outputs / error_message / session_id 空值不带。"""
    bus = RecorderEventBus()
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])), event_bus=bus,
    )
    executor.emit_task_completed("x-1", "", {"status": "succeeded"})
    payload = bus.events[-1][1]
    assert payload == {"task_id": "group-exec-x-1", "status": "succeeded"}


# ── execute_node：单节点入口（散卡直接执行）────────────────────


def _single_card_canvas(**data: Any) -> dict[str, Any]:
    """一张散卡（没有组）：`/api/generate/*` 建出来的就是它。"""
    return {
        "version": 1,
        "mode": "freeform",
        "nodes": [_node("card-1", "image", {"model_id": "m1", **data})],
        "edges": [],
    }


@pytest.mark.parametrize(
    "node_id",
    [None, "", 0, False, 5, ["c"], {"id": "c"}],
    ids=["null", "空串", "0", "false", "数字", "数组", "对象"],
)
def test_execute_node_nodeId_不合契约_抛_400(node_id: Any) -> None:
    """与 `execute` 同一条判据：id 为空或不是字符串。"""
    executor, _ = _executor(_single_card_canvas())
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute_node(node_id, "s1"))
    assert str(raised.value) == "nodeId is required"


def test_execute_node_找不到节点_抛_400() -> None:
    executor, _ = _executor(_single_card_canvas())
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute_node("nope", "s1"))
    assert str(raised.value) == "Node not found: nope"


def test_execute_node_不可重跑_抛_400_带类型名() -> None:
    """占位卡（没有 `model_id`）走不进执行——组那支是**跳过**它，本入口只有它一个
    ⇒ 跳过等于"什么都没干却说已开始"，所以这里回 400。"""
    canvas = {
        "version": 1,
        "mode": "freeform",
        "nodes": [_node("p1", "placeholder", {"status": "pending"})],
        "edges": [],
    }
    executor, _ = _executor(canvas)
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute_node("p1", "s1"))
    assert str(raised.value).startswith('Node p1 is type "placeholder" and cannot be executed')


def test_execute_node_重入_抛_400_带_executionId() -> None:
    """重入闸在取画布**之前**（与 `execute()` 同一条）——连画布都不取。"""
    executor, _ = _executor(_single_card_canvas())
    executor.running["card-1"] = {"executionId": "abc-1", "groupId": "card-1", "startedAt": 0}
    with pytest.raises(BadRequestError) as raised:
        _run(executor.execute_node("card-1", "s1"))
    assert str(raised.value) == (
        "Node card-1 is already executing (executionId=abc-1). Wait for the "
        "current run to finish or cancel via chat stop."
    )


def test_execute_node_启动_回计划_后台跑完清重入() -> None:
    """单卡一层；后台走同一个 `_run_layers_with_crash_handler`
    ——`running` 里那条在启动那一刻在、跑完清。"""
    generate = GenerateEngineStub()
    executor, _ = _executor(_single_card_canvas(), generate=generate)
    result = _run(executor.execute_node("card-1", "s1"))
    assert result["noop"] is False
    assert result["totalLayers"] == 1
    assert result["executableCount"] == 1
    assert result["totalChildren"] == 1
    assert result["skipped"] == {"nonExecutableCount": 0}
    assert result["message"].startswith("生成已经启动（1 个节点，1 层）")
    assert result["executionId"]
    assert "card-1" in executor.running  # 立即返回时还在跑
    _pump()
    assert "card-1" not in executor.running
    assert [name for (name, _) in generate.calls] == ["generate_image"]


# ── P-04：按 executionId 的组状态（查询口可撤，回退轮询）─────────
#
# 状态只到**执行终态**：`completed` ＝生成收口成功（`run_layers` 的 `outcome.ok`；
# 引擎 `finish_workflow` 等 ComfyUI `/history` 完成），**不是产物落画布**——产物上屏
# 仍以画布更新为准。内存态有界（TTL ＋ 容量），查不到由路由回 404——本文件只钉
# 执行器这一侧的登记/推进/终态/驱逐。


def test_execution_state_开始登记_running_终态_succeeded() -> None:
    executor, _ = _executor(
        _group_canvas([_node("a", "image", {"model_id": "m1"}, parent="g1")]),
        generate=GenerateEngineStub([{"ok": True}]),
    )
    plan = {
        "groupId": "g1",
        "layers": [["a"]],
        "executableCount": 1, "layerCount": 1, "totalChildren": 1,
        "skipped": {"nonExecutable": []},
    }
    node_map = {"a": _node("a", "image", {"model_id": "m1"})}
    executor.register_execution("x-1", "g1", 1)
    assert executor.execution_status("x-1") == {
        "status": "running", "completed": 0, "failed": 0, "pending": 1,
        "error_message": None,
    }

    _run(executor.run_layers(plan, node_map, "x-1", "s1"))

    assert executor.execution_status("x-1") == {
        "status": "succeeded", "completed": 1, "failed": 0, "pending": 0,
        "error_message": None,
    }


def test_execution_state_失败即停_pending_是没跑的() -> None:
    """一层失败就 break：后面层的节点既没成功也没失败 ⇒ 记 pending（不许算成 done）。"""
    generate = GenerateEngineStub([{"ok": False, "error": "boom"}])
    executor, _ = _executor(_group_canvas([]), generate=generate)
    plan = {
        "groupId": "g1",
        "layers": [["a"], ["b"]],
        "executableCount": 2, "layerCount": 2, "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    node_map = {
        "a": _node("a", "image", {"model_id": "m1"}),
        "b": _node("b", "image", {"model_id": "m1"}),
    }
    executor.register_execution("x-2", "g1", 2)
    _run(executor.run_layers(plan, node_map, "x-2", "s1"))

    assert executor.execution_status("x-2") == {
        "status": "failed", "completed": 0, "failed": 1, "pending": 1,
        "error_message": "失败 1 个任务：boom",
    }


def test_execution_state_失败终态_error_message_是引擎原话_node_errors_模型名不丢() -> None:
    """P-232b：失败终态必须把 `task:completed` 的错误消息完整带进状态快照。

    引擎给的 `node_errors` / 模型名是排障的锚——状态口截断或改写它，前端就只能
    显示一句"失败了"（用户无法据此判断是模型侧还是画布侧）。
    """
    raw_error = (
        'model m1 failed: node_errors=[{"node_id": "3", "message": "CUDA out of memory"}]'
    )
    generate = GenerateEngineStub([{"ok": False, "error": raw_error}])
    bus = RecorderEventBus()
    executor, _ = _executor(_group_canvas([]), generate=generate, bus=bus)
    plan = {
        "groupId": "g1",
        "layers": [["a"]],
        "executableCount": 1, "layerCount": 1, "totalChildren": 1,
        "skipped": {"nonExecutable": []},
    }
    executor.register_execution("x-err", "g1", 1)
    _run(executor.run_layers(
        plan, {"a": _node("a", "image", {"model_id": "m1"})}, "x-err", "s1"
    ))

    snapshot = executor.execution_status("x-err")
    expected_message = f"失败 1 个任务：{raw_error}"
    assert snapshot == {
        "status": "failed", "completed": 0, "failed": 1, "pending": 0,
        "error_message": expected_message,
    }
    emitted = [p for (e, p) in bus.events if e == "task:completed"][-1]
    assert snapshot["error_message"] == emitted["error_message"]
    assert "node_errors" in snapshot["error_message"]
    assert "m1" in snapshot["error_message"]


def test_execution_state_成功终态_error_message_是_null() -> None:
    """P-232b：成功终态不许带一句过期/上一轮的错话——`error_message` 恒 `None`。"""
    executor, _ = _executor(_group_canvas([]), generate=GenerateEngineStub())
    plan = {
        "groupId": "g1",
        "layers": [["a"]],
        "executableCount": 1, "layerCount": 1, "totalChildren": 1,
        "skipped": {"nonExecutable": []},
    }
    executor.register_execution("x-ok", "g1", 1)
    _run(executor.run_layers(
        plan, {"a": _node("a", "image", {"model_id": "m1"})}, "x-ok", "s1"
    ))

    snapshot = executor.execution_status("x-ok")
    assert snapshot["status"] == "succeeded"
    assert snapshot["error_message"] is None


def test_execution_state_失败但没有原话_error_message_是_null() -> None:
    """P-232b：没有错误消息就照实 `None`，不编一句占位文案。"""
    executor, _ = _executor(_group_canvas([]))
    executor.record_execution_terminal("x-silent", "g1", "failed", 0, 1, 2)
    assert executor.execution_status("x-silent") == {
        "status": "failed", "completed": 0, "failed": 1, "pending": 1,
        "error_message": None,
    }


def test_execution_state_execute_起跑登记_noop_直接终态() -> None:
    executor, _ = _executor(_group_canvas([]))
    result = _run(executor.execute("g1", "s1"))
    assert result["noop"] is True
    assert executor.execution_status(result["executionId"]) == {
        "status": "succeeded", "completed": 0, "failed": 0, "pending": 0,
        "error_message": None,
    }


def test_execution_state_execute_起跑后running_后台跑完转终态() -> None:
    executor, _ = _executor(
        _group_canvas([_node("a", "image", {"model_id": "m1"}, parent="g1")]),
        generate=GenerateEngineStub(),
    )
    result = _run(executor.execute("g1", "s1"))
    execution_id = result["executionId"]
    assert executor.execution_status(execution_id) == {
        "status": "running", "completed": 0, "failed": 0, "pending": 1,
        "error_message": None,
    }
    _pump()
    assert executor.execution_status(execution_id) == {
        "status": "succeeded", "completed": 1, "failed": 0, "pending": 0,
        "error_message": None,
    }


def test_execution_state_crash_handler_落_failed_终态() -> None:
    """`run_layers` 自己抛 ⇒ 状态必须钉成 failed，不许留在 running；
    `error_message` 与 `task:completed` 是**同一句用户面中文**（P-232b/P-275）。"""

    class CrashingExecutor(CanvasGroupExecutor):
        async def run_layers(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("boom")

    bus = RecorderEventBus()
    executor = CrashingExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])), event_bus=bus,
    )
    plan = {
        "groupId": "g1", "layers": [["a"]],
        "executableCount": 2, "layerCount": 1, "totalChildren": 2,
        "skipped": {"nonExecutable": []},
    }
    executor.register_execution("x-crash", "g1", 2)
    _run(executor._run_layers_with_crash_handler(plan, {}, "x-crash", "s1"))

    snapshot = executor.execution_status("x-crash")
    assert snapshot == {
        "status": "failed", "completed": 0, "failed": 0, "pending": 2,
        "error_message": "组执行异常退出——请重试；反复出现请反馈问题。",
    }
    assert "Group executor crashed" not in snapshot["error_message"]
    emitted = [p for (e, p) in bus.events if e == "task:completed"][-1]
    assert snapshot["error_message"] == emitted["error_message"]


def test_execution_state_未知_id_回_None() -> None:
    executor, _ = _executor(_group_canvas([]))
    assert executor.execution_status("never-seen-1") is None


def test_execution_state_TTL_过期即查不到(monkeypatch: pytest.MonkeyPatch) -> None:
    # Why 冻结时钟：Windows 上 `time.monotonic()` 走 GetTickCount64（分辨率约
    # 16ms），注册与查询常落在同一刻度，`ttl=0` 会因 elapsed=0 而误判为未过期。
    # 把时钟推进 1 秒，测的仍是"过期即查不到"，不依赖系统时钟精度。
    now = [1000.0]
    monkeypatch.setattr(group_execution_module.time, "monotonic", lambda: now[0])
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])),
        execution_state_ttl_seconds=0,
    )
    executor.register_execution("x-ttl", "g1", 1)
    now[0] += 1.0
    assert executor.execution_status("x-ttl") is None


def test_execution_state_容量满_最旧的被驱逐() -> None:
    executor = CanvasGroupExecutor(
        canvas_service=FakeCanvasService(_group_canvas([])),
        execution_state_max_entries=2,
    )
    executor.register_execution("x-1", "g1", 1)
    executor.register_execution("x-2", "g1", 1)
    executor.register_execution("x-3", "g1", 1)
    assert executor.execution_status("x-1") is None
    assert executor.execution_status("x-2") is not None
    assert executor.execution_status("x-3") is not None

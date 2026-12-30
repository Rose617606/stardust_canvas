r"""故障注入接缝 ①：**上游 ComfyUI 传输面**。

## 这条接缝查什么

真 `server.entry.main` 子进程 ＋ 真 HTTP ＋ 真盘，打一个真 TCP 的假 ComfyUI
（`fake_comfyui.FakeComfyUI`，已在 #11 用过）。故障只发生在外部的 ComfyUI 网络边界，
网关侧零替身、产品源码零改动。

覆盖四格（判据只钉用户可见契约）：

| 用例 | 故障 | 判据 |
|---|---|---|
| 上游断连 | `/prompt` 收到请求后直接掐断 | 不假 201；502 三键；无账本；随后可重试成功 |
| 客户端中断 | 客户端读超时（服务端仍在等上游） | 不半写：要么没发、要么发了就有账；恢复后产物完整 |
| 上游超时 | 假服务拖过客户端 HTTP 超时 | 不假 201；502 `retryable=false`（接没接不明）；可恢复 |
| 上游 5xx | `/prompt` 单次 500 / 持续 500 | 502 `SUBMIT_STATUS_UNKNOWN`／`retryable=false`（接没接不明）；不自动重发；不记假账 |

## 窗口证中

- 断连/超时：假服务**先记录到请求**，再断/拖；用例先断 `fake.requests_for("POST","/prompt")`
  有这条，再断网关末态。
- 超时：服务端 bootstrap 的 `[FAULT-HOOK] comfyui-timeouts` 行必须在日志里；
  响应用时必须**短于假服务的延迟**（证明是客户端超时，不是上游答完了）。
- 客户端中断：客户端确实收到 `ReadTimeout`；服务端随后写出的账本里必须有那条 taskId
  （证明"发出去了就有账"；没有账反而是要报的产品问题）。

## 两跑

每条独立两跑；结果见发布记录。不 commit、不改产品。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Iterator

import httpx
import pytest

# 测试件同目录：显式插一次 sys.path，换 importmode 也不会"测不到"（本仓有前科）。
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_comfyui import (  # noqa: E402
    FakeComfyUI,
    ScriptedResponse,
    done_entry,
    running_entry,
)

from fault_harness import (  # noqa: E402
    ManagedServer,
    active_records,
    ledger_task_ids,
    output_files,
    require_hook,
    require_structured_error,
    start_server,
    wait_until,
    write_workflow,
)

SUBMIT_URL = "/api/generate/image/submit"
TASK_QUERY_URL = "/api/generate/tasks/{task_id}/query"
WORKFLOW_ID = "fault-probe"
PROMPT_TEXT = "故障注入探针：一只猫"
VIEW_BYTES = b"\x89PNG-fault-injection-view-bytes"
VIEW_FILENAME = "fault.png"

#: 客户端中断用例里，服务端等上游的时长（必须显著长于客户端超时）。
UPSTREAM_DELAY_SECONDS = 1.2
CLIENT_ABORT_TIMEOUT_SECONDS = 0.25

#: 上游超时用例注入的 HTTP 超时（必须显著短于假服务延迟）。
INJECTED_HTTP_TIMEOUT_SECONDS = 0.4
UPSTREAM_STALL_SECONDS = 2.0


# ── 夹具 ────────────────────────────────────────────────────────────────


@pytest.fixture
def fake_comfyui() -> Iterator[FakeComfyUI]:
    fake = FakeComfyUI()
    fake.start()
    try:
        yield fake
    finally:
        fake.close()


@pytest.fixture
def servers(tmp_path: Path) -> Iterator[Any]:
    """起真服务的工厂；收尾统一 kill（不跑关闭扫，与故障场景同口径）。"""
    started: list[ManagedServer] = []

    def _start(**kwargs: Any) -> ManagedServer:
        server = start_server(tmp_path, **kwargs)
        started.append(server)
        return server

    yield _start
    for server in started:
        server.kill()


@pytest.fixture
def workflow_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "workflows"
    write_workflow(directory, WORKFLOW_ID)
    return directory


def _submit_body() -> dict[str, Any]:
    return {
        "backend": "comfyui",
        "model_id": WORKFLOW_ID,
        "prompt": PROMPT_TEXT,
        "filename": "fault",
    }


def _script_success(fake: FakeComfyUI, prompt_id: str) -> None:
    """把一条成功的出活链摆进假服务（提交 → history → view）。"""
    fake.script_prompt(ScriptedResponse(json_body={"prompt_id": prompt_id}))
    fake.script_history(
        prompt_id,
        running_entry(),
        done_entry(
            prompt_id,
            {"7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}},
        ),
    )
    fake.script_view(ScriptedResponse(body=VIEW_BYTES, content_type="image/png"))


def _assert_no_ledger(workspace: Path) -> None:
    assert ledger_task_ids(workspace) == set(), (
        f"发活失败却留下了账本记录：{active_records(workspace)!r}"
    )


# ── 1. 上游断连 ─────────────────────────────────────────────────────────


def test_上游断连_不假201_无账本_随后可重试成功(
    tmp_path: Path, workflow_dir: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    """`/prompt` 收到请求后掐断 ⇒ 502；不许回 201、不许记假账；再发一次可成功。"""
    server = servers(comfyui_base_url=fake_comfyui.base_url)

    # 第一发：断连；第二发：成功（一次摆两格：队列只剩最后一条时会重复，
    # 所以不能先摆断连、之后再追加——追加前的那条会被再取一次）。
    fake_comfyui.script_prompt(
        ScriptedResponse(drop=True),
        ScriptedResponse(json_body={"prompt_id": "p-retry"}),
    )
    fake_comfyui.script_history(
        "p-retry",
        running_entry(),
        done_entry(
            "p-retry",
            {"7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}},
        ),
    )
    fake_comfyui.script_view(ScriptedResponse(body=VIEW_BYTES, content_type="image/png"))

    with server.client() as client:
        first = client.post(SUBMIT_URL, json=_submit_body())

        # 窗口证中：请求确实到了上游，然后才被掐断。
        upstream_calls = fake_comfyui.requests_for("POST", "/prompt")
        assert len(upstream_calls) == 1, (
            f"断连没有发生在「请求已到上游」之后：/prompt 收到 {len(upstream_calls)} 发"
        )

        assert first.status_code != 201, (
            f"上游把连接掐断了，网关却回了 201（假成功）：{first.status_code} {first.text}"
        )
        body = require_structured_error(first, keys=("code", "message", "retryable"))
        assert body["code"] == "SUBMIT_STATUS_UNKNOWN", body
        # 传输断＝“接没接不明”——盲目重试可能双发。
        assert body["retryable"] is False, body
        _assert_no_ledger(server.workspace)
        assert output_files(server.workspace) == []
        print(
            "[UPSTREAM-DROP-READING] "
            f"status={first.status_code} code={body['code']} "
            f"retryable={body['retryable']} upstream_calls=1 ledger=[] "
            f"elapsed_before_retry=ok"
        )

        # 可恢复：同一个数据库/盘上再发一次，成功并落账。
        second = client.post(SUBMIT_URL, json=_submit_body())
        assert second.status_code == 201, second.text
        assert second.json()["task_id"] == "p-retry"

        wait_until(
            lambda: "p-retry" in ledger_task_ids(server.workspace),
            timeout=10.0,
            description="重试成功后账本里有 p-retry",
        )
        landed = wait_until(
            lambda: output_files(server.workspace, "p-retry"),
            timeout=15.0,
            description="重试成功后产物落盘",
        )
        assert landed[0].read_bytes() == VIEW_BYTES

    # 两发各一次上游请求：没有内部重发。
    assert len(fake_comfyui.requests_for("POST", "/prompt")) == 2


# ── 2. 客户端中断 ───────────────────────────────────────────────────────


def test_客户端请求中断_不半写_任务可查且最终落盘(
    tmp_path: Path, workflow_dir: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    """客户端读超时后服务端仍完成提交：账本有账、查询口可查、产物最终完整。

    「不半写」在这里的具体含义：客户端没拿到 201 是事实（它自己断了），但服务端
    **要么没发、要么发了就有账**——绝不允许“上游已经在跑、本机无记录”。本用例证明
    后一种：`/prompt` 只有一发、账本里有那个 taskId、查询口不是 404。
    """
    server = servers(comfyui_base_url=fake_comfyui.base_url)
    prompt_id = "p-client-abort"
    fake_comfyui.script_prompt(
        ScriptedResponse(json_body={"prompt_id": prompt_id}, delay_seconds=UPSTREAM_DELAY_SECONDS)
    )
    fake_comfyui.script_history(
        prompt_id,
        done_entry(
            prompt_id,
            {"7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}},
        ),
    )
    fake_comfyui.script_view(ScriptedResponse(body=VIEW_BYTES, content_type="image/png"))

    # 客户端在服务端还等着上游时断开（读超时）。
    with httpx.Client(
        base_url=server.base_url,
        timeout=CLIENT_ABORT_TIMEOUT_SECONDS,
        trust_env=False,
    ) as client:
        with pytest.raises(httpx.TimeoutException):
            client.post(SUBMIT_URL, json=_submit_body())

    # 窗口证中：上游确实收到了这一发（不是“客户端断得太早、请求根本没到”）。
    wait_until(
        lambda: fake_comfyui.requests_for("POST", "/prompt"),
        timeout=5.0,
        description="客户端断开前后，上游收到提交",
    )
    assert len(fake_comfyui.requests_for("POST", "/prompt")) == 1

    # 服务端照常完成提交并落账；查询口给出可恢复的身份。
    wait_until(
        lambda: prompt_id in ledger_task_ids(server.workspace),
        timeout=10.0,
        description="客户端中断后服务端仍把任务记进账本（不丢更新）",
    )
    with server.client() as client:
        queried = client.get(TASK_QUERY_URL.format(task_id=prompt_id))
        assert queried.status_code == 200, (
            "客户端中断后任务查询口查不到这条任务（上游可能已在跑、本机无账）："
            f"{queried.status_code} {queried.text}"
        )
        assert queried.json().get("task_id") == prompt_id

        # 长尾照常完成：产物完整落盘，查询口转为 succeeded。
        landed = wait_until(
            lambda: output_files(server.workspace, prompt_id),
            timeout=20.0,
            description="客户端中断后长尾仍把产物落盘",
        )
        assert landed[0].read_bytes() == VIEW_BYTES

        final = client.get(TASK_QUERY_URL.format(task_id=prompt_id))
        assert final.status_code == 200, final.text
        assert final.json().get("status") == "succeeded", final.text
        print(
            "[CLIENT-ABORT-READING] "
            f"client=ReadTimeout upstream_calls=1 ledger_task={prompt_id} "
            f"query=200 status=succeeded landed_bytes={len(landed[0].read_bytes())}"
        )

    # 没有双发：中断没有让网关再发一次。
    assert len(fake_comfyui.requests_for("POST", "/prompt")) == 1


# ── 3. 上游超时 ─────────────────────────────────────────────────────────


def test_上游超时_折502_SUBMIT_STATUS_UNKNOWN_retryable_false_不假201(
    tmp_path: Path, workflow_dir: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    """假服务拖过客户端 HTTP 超时 ⇒ 502 `SUBMIT_STATUS_UNKNOWN`／`retryable=false`；不假 201、不记假账、可恢复。"""
    server = servers(
        comfyui_base_url=fake_comfyui.base_url,
        http_timeout_seconds=INJECTED_HTTP_TIMEOUT_SECONDS,
    )
    require_hook(server, "comfyui-timeouts")
    assert "http=0.4" in "\n".join(
        line for line in server.log_text().splitlines() if "[FAULT-HOOK]" in line
    ), server.log_tail()

    fake_comfyui.script_prompt(
        ScriptedResponse(
            json_body={"prompt_id": "p-too-slow"}, delay_seconds=UPSTREAM_STALL_SECONDS
        )
    )

    with server.client() as client:
        started = time.monotonic()
        response = client.post(SUBMIT_URL, json=_submit_body())
        elapsed = time.monotonic() - started

        # 窗口证中：上游收到了请求；响应短于假服务的延迟 ⇒ 确实是客户端超时。
        assert len(fake_comfyui.requests_for("POST", "/prompt")) == 1
        assert elapsed < UPSTREAM_STALL_SECONDS, (
            f"响应用了 {elapsed:.2f}s（上游要 {UPSTREAM_STALL_SECONDS}s 才回）——"
            "这不像是超时那一格"
        )

        assert response.status_code != 201, (
            f"上游超时却回了 201（假成功）：{response.status_code} {response.text}"
        )
        body = require_structured_error(response, keys=("code", "message", "retryable"))
        assert body["code"] == "SUBMIT_STATUS_UNKNOWN", body
        assert body["retryable"] is False, (
            "传输超时＝接没接不明，契约是 SUBMIT_STATUS_UNKNOWN／retryable=false"
            "（不许让 agent 盲目双发）："
            f"{body}"
        )
        _assert_no_ledger(server.workspace)
        print(
            "[UPSTREAM-TIMEOUT-READING] "
            f"hook=http_timeout={INJECTED_HTTP_TIMEOUT_SECONDS}s "
            f"upstream_stall={UPSTREAM_STALL_SECONDS}s elapsed={elapsed:.2f}s "
            f"status={response.status_code} code={body['code']} "
            f"retryable={body['retryable']} ledger=[]"
        )
        # 可恢复：假服务改成秒回，再发一次 201。
        fake_comfyui.prompt_responses.clear()
        fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": "p-after-timeout"}))
        retried = client.post(SUBMIT_URL, json=_submit_body())
        assert retried.status_code == 201, retried.text
        assert retried.json()["task_id"] == "p-after-timeout"

    wait_until(
        lambda: ledger_task_ids(server.workspace) == {"p-after-timeout"},
        timeout=10.0,
        description="超时那一发没有留下账；重试那一发有账",
    )


# ── 4. 上游 5xx：单次与持续 ─────────────────────────────────────────────


def test_发活单次500_状态未知retryable_false_随后成功(
    tmp_path: Path, workflow_dir: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    """`/prompt` 单次 500 ⇒ 502 `SUBMIT_STATUS_UNKNOWN`／`retryable=false`；下一发成功且只记它。"""
    server = servers(comfyui_base_url=fake_comfyui.base_url)
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "upstream 500（假服务）"}},
        ),
        ScriptedResponse(json_body={"prompt_id": "p-after-500"}),
    )

    with server.client() as client:
        first = client.post(SUBMIT_URL, json=_submit_body())
        assert first.status_code == 502, first.text
        body = require_structured_error(first, keys=("code", "message", "retryable"))
        assert body["code"] == "SUBMIT_STATUS_UNKNOWN", body
        # 5xx 是“接没接不明”：活可能已进队列，盲目重发会双份算力 ⇒ retryable=false。
        assert body["retryable"] is False, body
        assert "upstream 500（假服务）" in body["message"], body
        _assert_no_ledger(server.workspace)
        print(
            "[PROMPT-500-READING] single "
            f"status={first.status_code} code={body['code']} "
            f"retryable={body['retryable']} ledger=[]"
        )

        second = client.post(SUBMIT_URL, json=_submit_body())
        assert second.status_code == 201, second.text
        assert second.json()["task_id"] == "p-after-500"

    wait_until(
        lambda: ledger_task_ids(server.workspace) == {"p-after-500"},
        timeout=10.0,
        description="只记成功那一发",
    )
    assert len(fake_comfyui.requests_for("POST", "/prompt")) == 2


def test_发活持续500_每次一发不自动重发_不记假账(
    tmp_path: Path, workflow_dir: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    """`/prompt` 持续 500（脚本重复最后一格）⇒ 两发都 502、每次一发、零账本。"""
    server = servers(comfyui_base_url=fake_comfyui.base_url)
    fake_comfyui.script_prompt(
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "upstream 500 持续（假服务）"}},
        )
    )

    with server.client() as client:
        for attempt in (1, 2):
            response = client.post(SUBMIT_URL, json=_submit_body())
            assert response.status_code == 502, f"第 {attempt} 发：{response.status_code} {response.text}"
            body = require_structured_error(response, keys=("code", "message", "retryable"))
            assert body["code"] == "SUBMIT_STATUS_UNKNOWN", body
            assert body["retryable"] is False, body
            assert "upstream 500 持续（假服务）" in body["message"], body

    # 每次客户端请求只对应一次上游请求：网关没有替客户端自动重发。
    upstream = fake_comfyui.requests_for("POST", "/prompt")
    assert len(upstream) == 2, (
        f"两发客户端请求对应了 {len(upstream)} 次上游请求——自动重发会造成双份算力"
    )
    _assert_no_ledger(server.workspace)
    assert output_files(server.workspace) == []
    print(
        "[PROMPT-500-READING] sustained "
        f"client_requests=2 upstream_calls={len(upstream)} "
        "statuses=[502,502] retryable=[False,False] ledger=[] outputs=[]"
    )


# ── 5. 取货时上游断连（长尾那一跳）────────────────────────────────────────


def test_取货时上游断连_不落半截_不假成功(
    tmp_path: Path, workflow_dir: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    """`/history` 说完成、`/view` 取货时断连 ⇒ 不落半截、不假成功、失败留痕。

    当前产品把取货失败归到“云端成了、本地没落地”那一族（账本保留、相位
    `cloud_pending`）⇒ 查询口仍答 `processing`。本用例钉的是**不假成功**：
    查询口不许答 `succeeded`、落点目录不许出现半截文件、日志必须有“取货失败”。
    “保留之后谁来清”是已记录的产品缺口（`generation_ledger.py` 模块头注），
    本用例不替产品发明一个清理时限。
    """
    server = servers(comfyui_base_url=fake_comfyui.base_url)
    prompt_id = "p-view-drop"
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": prompt_id}))
    fake_comfyui.script_history(
        prompt_id,
        done_entry(
            prompt_id,
            {"7": {"images": [{"filename": VIEW_FILENAME, "subfolder": "", "type": "output"}]}},
        ),
    )
    fake_comfyui.script_view(ScriptedResponse(drop=True))

    with server.client() as client:
        submitted = client.post(SUBMIT_URL, json=_submit_body())
        assert submitted.status_code == 201, submitted.text

        # 窗口证中：长尾真的走到了取货那一发，并且被掐断。
        wait_until(
            lambda: fake_comfyui.requests_for("GET", "/view"),
            timeout=10.0,
            description="长尾向 /view 发出取货请求",
        )
        wait_until(
            lambda: "取货失败" in server.log_text(),
            timeout=10.0,
            description="取货断连后日志里留下失败判词",
        )

        # 不落半截：取货失败的那份产物不在盘上。
        assert output_files(server.workspace, prompt_id) == [], (
            "取货断连后落点目录里出现了文件（半截产物）"
        )

        # 不假成功：查询口不许答 succeeded。
        queried = client.get(TASK_QUERY_URL.format(task_id=prompt_id))
        assert queried.status_code == 200, queried.text
        assert queried.json().get("status") != "succeeded", (
            f"取货失败却答 succeeded（假成功）：{queried.text}"
        )
        # 账本保留（当前产品行为：本地没落地 ⇒ 不把它当终态清掉）。
        assert prompt_id in ledger_task_ids(server.workspace)
        print(
            "[VIEW-DROP-READING] "
            f"view_calls={len(fake_comfyui.requests_for('GET', '/view'))} "
            f"query_status={queried.json().get('status')} "
            f"outputs=0 ledger_kept=True log_has_取货失败=True"
        )

r"""故障注入接缝 ②：**`/history` 持续 500**。

## 这条接缝查什么

真 `server.entry.main` ＋ 真 HTTP ＋ 真账本：提交成功（201）之后，上游
`/history/<prompt_id>` **持续 500**。判据只钉用户可见契约：

1. **不假成功**：查询口不许回 `succeeded`、落点目录不许有产物；
2. **不永久在途**：等待窗口到点后账本收口，查询口从 `processing` 变成“查不到”
   （404 `TASK_NOT_FOUND`），不是一直在途；
3. **不静默**：日志里每次问不到都留痕（`问进度失败`），到点留一条 `等待出活超时`；
4. **确实在重试**：`/history` 的请求次数远多于 1（单次失败不中止等待——上游宽网）。

## 时间窗口怎么来（不是替产品猜）

产线 `ComfyUIClient()` 的三个默认值是 60s HTTP / 5s 轮询 / **6h** 等待窗口
（`engines/comfyui_client.py` 的 `DEFAULT_HTTP_TIMEOUT_SECONDS` /
`DEFAULT_POLL_TIMEOUT_SECONDS`）。6h 无法在接缝用例里等，所以测试侧 bootstrap 把
**同一组参数**调短（`[FAULT-HOOK] comfyui-timeouts` 行必须在日志里）——代码路径
一个分支都没改，只是把观察窗口缩到 1.5s。

★ **本次刻意没做的事**：没有断言“连续 N 次 5xx 就该提前失败”。产品今天没有这个
阈值契约；凭空编一个 N 就是替产品猜。当前真实行为是**一路重试到等待窗口死线**
（#11 契约风险②），生产默认即 6h。本用例证明的是“到点会收口、不会假成功/永久在途”；
“6h 太长”另记产品风险，见发布记录。

## 窗口证中

`[FAULT-HOOK]` 行 ＋ `/history` 请求次数（≥5）＋ `processing` 至少被观察到一次
＋ 从 201 到 404 的用时覆盖等待窗口。任何一条不成立都先红，不让“没踩中”冒充绿。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any, Iterator

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_comfyui import FakeComfyUI, ScriptedResponse  # noqa: E402

from fault_harness import (  # noqa: E402
    ManagedServer,
    active_records,
    output_files,
    require_hook,
    start_server,
    wait_until,
    write_workflow,
)

SUBMIT_URL = "/api/generate/image/submit"
TASK_QUERY_URL = "/api/generate/tasks/{task_id}/query"
WORKFLOW_ID = "fault-history-500"
PROMPT_TEXT = "持续 500 探针"
PROMPT_ID = "p-history-500"

#: 注入的等待窗口：短到能在用例里等完，又长到能观察到多次轮询。
INJECTED_POLL_TIMEOUT_SECONDS = 1.5
INJECTED_POLL_INTERVAL_SECONDS = 0.1
#: 至少问到这么多次才证明“单次 500 不中止等待”真的在发生。
MIN_HISTORY_CALLS = 5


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
    started: list[ManagedServer] = []

    def _start(**kwargs: Any) -> ManagedServer:
        server = start_server(tmp_path, **kwargs)
        started.append(server)
        return server

    yield _start
    for server in started:
        server.kill()


def _submit_body() -> dict[str, Any]:
    return {
        "backend": "comfyui",
        "model_id": WORKFLOW_ID,
        "prompt": PROMPT_TEXT,
        "filename": "fault-history",
    }


def test_history持续500_到点收口_不假成功_不永久在途(
    tmp_path: Path, fake_comfyui: FakeComfyUI, servers: Any
) -> None:
    workflow_dir = tmp_path / "workflows"
    write_workflow(workflow_dir, WORKFLOW_ID)

    server = servers(
        comfyui_base_url=fake_comfyui.base_url,
        poll_interval_seconds=INJECTED_POLL_INTERVAL_SECONDS,
        poll_timeout_seconds=INJECTED_POLL_TIMEOUT_SECONDS,
    )
    require_hook(server, "comfyui-timeouts")
    assert f"poll_timeout={INJECTED_POLL_TIMEOUT_SECONDS}" in server.log_text(), (
        "注入的等待窗口不是本用例要的那个值：\n" + server.log_tail()
    )

    # 提交成功；history 永远 500（脚本只剩最后一条时会重复它）。
    fake_comfyui.script_prompt(ScriptedResponse(json_body={"prompt_id": PROMPT_ID}))
    fake_comfyui.script_history(
        PROMPT_ID,
        ScriptedResponse(
            status=500,
            json_body={"error": {"type": "server_error", "message": "history exploded（假服务）"}},
        ),
    )

    with server.client() as client:
        started = time.monotonic()
        submitted = client.post(SUBMIT_URL, json=_submit_body())
        assert submitted.status_code == 201, submitted.text
        assert submitted.json()["task_id"] == PROMPT_ID

        # 在途阶段：查询口必须是 processing（证明它真的进了“等出活”这一段）。
        def _processing() -> bool:
            response = client.get(TASK_QUERY_URL.format(task_id=PROMPT_ID))
            return (
                response.status_code == 200
                and response.json().get("status") == "processing"
            )

        assert wait_until(
            _processing,
            timeout=5.0,
            description="提交后查询口进入 processing",
        ), "没有观察到 processing 阶段，用例不能证明“在途 → 收口”"

        # 等待窗口到点：账本收口 ⇒ 查询口变 404（不是 succeeded、不是一直 processing）。
        def _settled() -> bool:
            response = client.get(TASK_QUERY_URL.format(task_id=PROMPT_ID))
            return response.status_code == 404

        assert wait_until(
            _settled,
            timeout=15.0,
            description="持续 500 到点后查询口收口（404）",
        )
        elapsed = time.monotonic() - started
        final = client.get(TASK_QUERY_URL.format(task_id=PROMPT_ID))
        body = final.json()
        assert final.status_code == 404, final.text
        assert body.get("error_code") == "TASK_NOT_FOUND", body
        assert body.get("status") != "succeeded", body

    # 窗口证中：确实问了多次（不是一次 500 就放弃）。
    history_calls = fake_comfyui.requests_for("GET", f"/history/{PROMPT_ID}")
    assert len(history_calls) >= MIN_HISTORY_CALLS, (
        f"`/history` 只被问了 {len(history_calls)} 次——不足以证明“单次失败不中止等待”"
    )
    # 窗口证中：用时覆盖了注入的等待窗口（不是提前放弃）。
    assert elapsed >= INJECTED_POLL_TIMEOUT_SECONDS * 0.8, (
        f"从提交到收口只用了 {elapsed:.2f}s，短于注入的等待窗口"
        f" {INJECTED_POLL_TIMEOUT_SECONDS}s——不像“到点才收口”"
    )

    # 不假成功、不落半截产物。
    assert output_files(server.workspace, PROMPT_ID) == []
    # 不静默：每次失败留痕，到点留一条超时。
    log = server.log_text()
    assert "问进度失败" in log, "持续 500 没有在日志里留痕（静默失败）"
    assert "等待出活超时" in log, "到点收口没有留下超时日志"

    # 账本已清：文件里没有这条记录（收口＝不再答“在途”）。
    remaining = [
        record
        for record in active_records(server.workspace)
        if record.get("taskId") == PROMPT_ID
    ]
    assert remaining == [], f"收口后账本仍留着在途记录：{remaining!r}"
    print(
        "[HISTORY-500-READING] "
        f"injected_poll_timeout={INJECTED_POLL_TIMEOUT_SECONDS}s "
        f"history_calls={len(history_calls)} elapsed={elapsed:.2f}s "
        f"final_status={body.get('status')} error_code={body.get('error_code')} "
        "outputs=0 ledger_cleared=True log_has_问进度失败/等待出活超时=True"
    )

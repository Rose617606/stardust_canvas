"""★ T-3 集成用例：并发双发恰一发过闸（审查记录 B-1 的效果裁判）。

## 场景与判据

B-1 的病：`execute`/`execute_node` 的重入闸是跨 `await get_canvas()` 的
check-then-act——两个并发请求双双过闸、各起一条云端生成（agent 重试场景）。

真服务上的判据：同一组**两发并发** `POST /api/canvas/execute-group` ⇒
恰一发 200（execute-group 显式 HTTP 200）、另一发 400
`already executing`。

## 确定性构造（防假绿的关键两格，都是跑出来补的）

后台生成任务必须**钉在提交阶段**（不能毫秒级失败退出——那会把 `running`
清空，第二发就"合法"过闸）。两格缺一不可：

1. ComfyUI 地址指到测试自建的哑服务（`DumbTcpServer`：只 accept 不响应）
   ⇒ 提交请求悬挂；
2. **工作流库必须种好**（`it-gate-model.json` + 货单）⇒ 引擎先过
   `library.load` 才走到 HTTP 提交。⚠️ 头一版没种库：引擎在库解析处就
   秒败（`WORKFLOW_UNUSABLE`）、后台任务毫秒级弹出 `running`——全量跑
   机器忙时第二发晚到几毫秒就"合法"过闸，出现 `[200,200]` 假红；
   单跑绿全是时序侥幸。

## 全链 vs 单测

单测（`tests/canvas/test_group_execution_reentry_gate.py`）用挂起的假
Canvas 验证机制；本用例把同一断言放到**真服务 + 真 HTTP + 真并发**
上——两条互补：单测锁机制、集成测锁端到端（含路由/装配/事件循环）。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.integration

EXECUTE_GROUP_URL = "/api/canvas/execute-group"
CANVAS_URL = "/api/canvas"


def _group_canvas() -> dict:
    """一个组 + 一个可重跑的 image 子节点（execute 的 plan 至少要有一个可执行孩子）。

    子节点判据（`is_reexecutable_generation_node`）：type ∈ {image,...}、
    `data` 真值、status 非五态字符串、`model_id` 非空串——`succeeded` 全部满足。
    """
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": [
            {
                "id": "g1",
                "type": "group",
                "positions": {"workflow": {"x": 0, "y": 0}},
                "size": {"width": 400, "height": 300},
                "data": {"label": "一组"},
            },
            {
                "id": "c1",
                "type": "image",
                "parentId": "g1",
                "positions": {"workflow": {"x": 20, "y": 20}},
                # backend 写死 "comfyui"（显式过闸）。历史病灶（诊断实例跑过）：
                # 改前派发兜底会落到上游世界的值，后台任务在载荷校验处
                # 秒败 `error_code=unsupported-backend:nano_banana`；现兜底已归一
                # （`group_execution.default_backend_for` 的例外记录），本条保留显式
                # 写法继续钉"载荷带 comfyui 才能过闸"。prompt 给非空，让注入有东西可落。
                "data": {
                    "model_id": "it-gate-model",
                    "backend": "comfyui",
                    "status": "succeeded",
                    "prompt": "玫瑰",
                },
            },
        ],
        "edges": [],
    }


def _seed_executable_library(library_dir: Path) -> None:
    """种一份可解析、可注入的工作流（引擎要先过库解析才走到 HTTP 提交）。"""
    library_dir.mkdir(parents=True, exist_ok=True)
    (library_dir / "it-gate-model.json").write_text(
        json.dumps({"1": {"class_type": "ITProbe", "inputs": {"prompt": ""}}}),
        encoding="utf-8",
    )
    (library_dir / "it-gate-model.manifest.json").write_text(
        json.dumps({"params": {"prompt": {"node": "1", "input": "prompt"}}}),
        encoding="utf-8",
    )


def test_并发双发_恰一发过闸(server_factory, tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    library = tmp_path / "library"
    _seed_executable_library(library)
    server = server_factory(
        workspace, extra_env={"COMFYUI_WORKFLOW_DIR": str(library)}
    )

    with server.client() as client:
        # 整份保存要带回版本凭证（本仓延伸，决定 #18／#21①）：缺凭证一律拒。
        version = client.get(CANVAS_URL).headers["x-stardust-canvas-version"]
        saved = client.post(
            CANVAS_URL, json=_group_canvas(), headers={"x-stardust-canvas-base-version": version}
        )
        assert saved.status_code == 201, f"画布保存失败：{saved.status_code} {saved.text}"

        # 并发两发：barrier 卡齐再同时发——最大化撞进竞窗的机会
        barrier = threading.Barrier(2)
        responses: dict[int, httpx.Response] = {}

        def fire(index: int) -> None:
            with httpx.Client(base_url=server.base_url, timeout=30.0) as worker:
                barrier.wait(timeout=10)
                responses[index] = worker.post(
                    EXECUTE_GROUP_URL, json={"groupId": "g1"}
                )

        threads = [threading.Thread(target=fire, args=(i,)) for i in (0, 1)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

    codes = sorted(response.status_code for response in responses.values())
    detail = {i: (r.status_code, r.text[:200]) for i, r in responses.items()}
    assert codes == [200, 400], (
        f"并发双发过闸数不对（B-1 回归）：{detail!r}——期望恰一发 200、一发 400"
    )

    loser = next(r for r in responses.values() if r.status_code == 400)
    assert "already executing" in loser.text, f"400 该是重入闸拒绝：{loser.text[:200]}"

    # 顺手验「后台真挂着」：哑 ComfyUI 收到过连接（证明执行真的走下去了，
    # 不是因为 plan 为空 noop 而没起后台任务——那样重入闸根本没被考验）
    running_probe = responses[0].json() if responses[0].status_code == 200 else responses[1].json()
    assert running_probe.get("noop") is False, (
        f"执行是 noop（没真起后台任务，重入闸没被考验）：{running_probe!r}"
    )

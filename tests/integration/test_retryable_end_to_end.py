"""★ T-5 集成用例：retryable 端到端出网（审查记录 B-3 的效果裁判）。

## 判据（两极性都验）

B-3 的契约：agent 靠结构化信号决定重不重试。两格端到端断言：

| 场景 | 期望 |
|---|---|
| 库解析不出工作流（`WORKFLOW_UNUSABLE`，请求侧问题） | 400 ＋ `retryable: false`（重试照旧再错） |
| 在途账本坏了（`RECORD_PREFLIGHT_FAILED`，活没出事） | 503 ＋ `retryable: true`（重试安全） |

引擎次序（`comfyui_engine.submit_workflow`）：载荷校验 → 参考参数 → **library.load**
→ 账本预检 → 发活。所以 Case A 需要**先种一份可解析的工作流**
（`<modelId>.json`，名字即 id——`load(model_id)` 直取），坏账本才轮得到出场。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

SUBMIT_URL = "/api/generate/image/submit"
MODEL_ID = "it-probe-model"


def _submit_body() -> dict:
    """生成提交口的 DTO 是 snake_case（`src/server/routers/generation.py` 的 `IMAGE_FIELD_CHECKS`）：
    backend / prompt / filename 必填，model_id 可选（本用例要它——引擎靠它找库）。"""
    return {
        "backend": "comfyui",
        "model_id": MODEL_ID,
        "prompt": "一朵玫瑰在窗台",
        "filename": "it-probe",
    }


def _write_workflow(library_dir: Path, workflow_id: str) -> None:
    """合法工作流 + 货单：prompt 参数的落点声明在货单里（形状照
    tests/engines/test_workflow_library.py 的 params 样例）——没有它，
    inject 会在「参数找不到落点」处就失败（WORKFLOW_UNUSABLE），够不到账本预检。"""
    library_dir.mkdir(parents=True, exist_ok=True)
    (library_dir / f"{workflow_id}.json").write_text(
        json.dumps({"1": {"class_type": "ITProbe", "inputs": {"prompt": ""}}}),
        encoding="utf-8",
    )
    (library_dir / f"{workflow_id}.manifest.json").write_text(
        json.dumps({"params": {"prompt": {"node": "1", "input": "prompt"}}}),
        encoding="utf-8",
    )


def test_库不可用_400_retryable_false(server_factory, tmp_path: Path) -> None:
    """空库 → `library.load` 失败 → 400 WORKFLOW_UNUSABLE ＋ retryable false。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    empty_library = tmp_path / "empty-library"
    empty_library.mkdir()
    server = server_factory(
        workspace, extra_env={"COMFYUI_WORKFLOW_DIR": str(empty_library)}
    )

    with server.client() as client:
        response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 400, f"{response.status_code}: {response.text}"
    body = response.json()
    assert body["code"] == "WORKFLOW_UNUSABLE", body
    assert body["retryable"] is False, f"请求侧问题不该让 agent 重试：{body}"


def test_账本预检不过_503_retryable_true(server_factory, tmp_path: Path) -> None:
    """库可解析、账本坏了 → 503 RECORD_PREFLIGHT_FAILED ＋ retryable true。

    Why 先种工作流：引擎次序里 `library.load` 在账本预检**之前**——空库会在
    第一关就 400，账本那格轮不到出场（这是本用例最容易被写错的次序）。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    library = tmp_path / "library"
    _write_workflow(library, MODEL_ID)
    server = server_factory(workspace, extra_env={"COMFYUI_WORKFLOW_DIR": str(library)})

    # 服务已起后把在途账本写坏（读侧判 unknown ⇒ 预检 fail-closed 拒绝发活）
    broken = workspace / ".stardust" / "active-generations.json"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("{ 这不是合法 JSON", encoding="utf-8")

    with server.client() as client:
        response = client.post(SUBMIT_URL, json=_submit_body())

    assert response.status_code == 503, f"{response.status_code}: {response.text}"
    body = response.json()
    assert body["code"] == "RECORD_PREFLIGHT_FAILED", body
    assert body["retryable"] is True, f"活没出门、重试安全，该放行重试：{body}"

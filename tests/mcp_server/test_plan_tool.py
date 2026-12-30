r"""0.3.5 创作计划：项目记忆承载，修订号防止无意覆盖。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.mcp_server.harness import mcp_against_real_canvas
from tests.mcp_server.test_node_tool import IMAGE_ID, VIDEO_ID, _seed_canvas

PLAN_TOOL_NAME = "plan"


def _steps() -> list[dict[str, str]]:
    return [
        {"id": "prepare", "title": "准备素材", "status": "in_progress"},
        {"id": "generate", "title": "生成图片", "status": "pending"},
    ]


async def test没有创作计划时明确回不存在(tmp_path: Path) -> None:
    """改坏它：查无记忆被当成一份空计划，agent 会以为用户已经确认过目标。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(PLAN_TOOL_NAME, {"action": "get"})

    assert result.is_error is False, result.content
    assert result.structured_content == {"exists": False}


async def test计划新建读取再按修订更新(tmp_path: Path) -> None:
    """改坏它：步骤状态写不进项目记忆，或更新不带修订就覆盖别人刚改的计划。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        created = await session.call_tool(
            PLAN_TOOL_NAME,
            {"action": "upsert", "goal": "做一张产品图", "steps": _steps()},
        )
        assert created.is_error is False, created.content
        assert created.structured_content["plan"]["revision"] == 1
        assert created.structured_content["plan"]["steps"] == _steps()

        read = await session.call_tool(PLAN_TOOL_NAME, {"action": "get"})
        assert read.structured_content["exists"] is True
        assert read.structured_content["plan"]["goal"] == "做一张产品图"

        stale = await session.call_tool(
            PLAN_TOOL_NAME,
            {
                "action": "upsert",
                "goal": "被旧窗口覆盖的目标",
                "steps": _steps(),
            },
        )
        assert stale.is_error is True
        assert "PLAN_STALE_VERSION" in stale.content[0].text

        updated_steps = [
            {"id": "prepare", "title": "准备素材", "status": "pending"},
            {"id": "generate", "title": "生成图片", "status": "in_progress"},
        ]
        updated = await session.call_tool(
            PLAN_TOOL_NAME,
            {
                "action": "upsert",
                "goal": "做一张产品图",
                "steps": updated_steps,
                "expectedRevision": 1,
            },
        )
        assert updated.is_error is False, updated.content
        assert updated.structured_content["plan"]["revision"] == 2

        current = await session.call_tool(PLAN_TOOL_NAME, {"action": "get"})
        assert current.structured_content["plan"]["goal"] == "做一张产品图"
        assert current.structured_content["plan"]["steps"][1]["status"] == "in_progress"


@pytest.mark.parametrize(
    "steps",
    [
        [
            {"id": "same", "title": "一", "status": "pending"},
            {"id": "same", "title": "二", "status": "pending"},
        ],
        [
            {"id": "one", "title": "一", "status": "in_progress"},
            {"id": "two", "title": "二", "status": "in_progress"},
        ],
    ],
)
async def test重复步骤id或多人并行阶段都拒绝(
    tmp_path: Path, steps: list[dict[str, str]]
) -> None:
    """改坏它：阶段 id 无法引用，或多个步骤同时声称自己正在执行。"""
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            PLAN_TOOL_NAME,
            {"action": "upsert", "goal": "坏计划", "steps": steps},
        )
        assert result.is_error is True

        current = await session.call_tool(PLAN_TOOL_NAME, {"action": "get"})
        assert current.structured_content == {"exists": False}


async def test完成步骤可带真实节点与任务证据(tmp_path: Path) -> None:
    """改坏它：nodeId/taskId 被 schema 或归一化丢掉，计划无法追溯真实执行。"""
    _seed_canvas(tmp_path)
    step = {
        "id": "generate",
        "title": "生成图片",
        "status": "completed",
        "nodeId": IMAGE_ID,
        "taskId": "task-1",
    }
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            PLAN_TOOL_NAME,
            {"action": "upsert", "goal": "留下执行证据", "steps": [step]},
        )

    assert result.is_error is False, result.content
    assert result.structured_content["plan"]["steps"][0] == step


@pytest.mark.parametrize("node_id", [None, VIDEO_ID])
async def test完成步骤缺证据或节点未成功都拒绝(
    tmp_path: Path, node_id: str | None
) -> None:
    """改坏它：没有节点证据，或拿一张没有成功结果的卡，也能把步骤标成完成。"""
    _seed_canvas(tmp_path)
    step: dict[str, str] = {
        "id": "generate",
        "title": "生成图片",
        "status": "completed",
    }
    if node_id is not None:
        step["nodeId"] = node_id
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            PLAN_TOOL_NAME,
            {"action": "upsert", "goal": "伪造完成", "steps": [step]},
        )

    assert result.is_error is True
    assert "completed" in result.content[0].text


async def test任务id必须与成功节点上的真实任务一致(tmp_path: Path) -> None:
    """改坏它：拿别的任务号贴在成功节点上，血缘仍能伪造通过。"""
    _seed_canvas(tmp_path)
    step = {
        "id": "generate",
        "title": "生成图片",
        "status": "completed",
        "nodeId": IMAGE_ID,
        "taskId": "other-task",
    }
    async with mcp_against_real_canvas(tmp_path) as session:
        result = await session.call_tool(
            PLAN_TOOL_NAME,
            {"action": "upsert", "goal": "错任务号", "steps": [step]},
        )

    assert result.is_error is True
    assert "taskId" in result.content[0].text


__all__: list[str] = []

"""适配层红线测试：golden 全量比对（163 条）。

验收面：`tests/fixtures/dto_nest_cases.json` 的 163 条（116 条失败 + 47 条通过）
每条都走 `dto_validation._validate`（模型判定＋消息适配），`messages` 与 fixture
完全一致（通过格必须回空表）。fixture 是消息契约的独立事实源。

改坏的典型形状：适配层漏掉同字段第二条约束 → golden 消息少一条；拍平
丢了父路径前缀 → 嵌套格红；白名单按规格序而非输入键序 → 多未知键格红；
判据放宽（裸 int 放行数字串/布尔）→ 拒绝格红。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from canvas.asset_center import dto_validation

GOLDEN_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "dto_nest_cases.json"


def _load_cases() -> dict[str, Any]:
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def _new_messages(spec_name: str, body: Any) -> list[str]:
    """模型判定 + 消息适配层。"""
    return dto_validation._validate(spec_name, body)


def _format_mismatches(mismatches: list[tuple[str, Any, list[str], list[str]]]) -> str:
    lines = [f"{len(mismatches)} 条对扫不一致"]
    for spec_name, body, want, got in mismatches[:10]:
        lines.append(f"spec={spec_name} body={json.dumps(body, ensure_ascii=False, default=str)}")
        lines.append(f"  want={json.dumps(want, ensure_ascii=False)}")
        lines.append(f"  got ={json.dumps(got, ensure_ascii=False)}")
    return "\n".join(lines)


# ── golden 全量（163 条，失败格消息完全一致、通过格回空表）────────


def test_contract_all_cases_match_new_path() -> None:
    """改坏：适配层的消息模板/顺序/嵌套前缀任一格偏离 → 红（fixture 是契约源）。"""
    cases = _load_cases()["cases"]
    assert len(cases) == 163
    mismatches: list[tuple[str, Any, list[str], list[str]]] = []
    for case in cases:
        got = _new_messages(case["spec"], case["input"])
        want = case.get("messages", [])
        if got != want:
            mismatches.append((case["id"], case["input"], want, got))
    assert mismatches == [], _format_mismatches(mismatches)


def test_contract_failure_and_ok_case_counts() -> None:
    """改坏：fixture 被截断/改写 → 红（163＝116 失败格 + 47 通过格）。"""
    cases = _load_cases()["cases"]
    failures = [case for case in cases if case.get("messages")]
    oks = [case for case in cases if case.get("ok")]
    assert len(failures) == 116
    assert len(oks) == 47
    assert len(failures) + len(oks) == len(cases)

# -*- coding: utf-8 -*-
"""组跑失败聚合句 · **后端模板与前端拆句前缀跨侧对表**（P-275 收尾）。

## 这条证明什么 / 不证明什么

**证明**（两侧都从自己的真源取值，本文件不手抄模板与分隔符的值）：

1. 前端 `web/src/canvas/errorCopy.ts` 的
   `GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN`（正则字面量）能匹配**后端模板逐位拼出的
   句子**（`src/canvas/group_execution.py` 的 `GROUP_FAILED_USER_MESSAGE_TEMPLATE`），
   且匹配段**恰好等于**模板里 `{reasons}` 之前的那截前缀；
2. 前端 `GROUP_FAILURE_REASON_SEPARATOR` 与后端 `GROUP_FAILED_REASON_SEPARATOR`
   **完全相同**。

**不证明**：前端在运行时真的调用了 `groupFailureReasonCopy`（那是
`web/src/nodes/GroupNode.test.tsx` 的活）、也不证明翻译表认得每个原因（那是
`errorCopy.test.ts` 的活）。本文件只钉"两侧声明一致"这一格：**后端改模板、前端
不知道 ⇒ 静默停止拆句，英文原因**直接**上屏**的洞。

## 怎么红（第 20 条）

- 后端把模板改成别的形状（如 `失败 {failed_count} 项任务：`、分隔符换半角）⇒ 前端
  正则不再匹配后端拼出的句子 ⇒ 红；
- 前端把常量写成裸字符串/改了正则 ⇒ 提取不到或匹配不上 ⇒ 红；
- 任一侧形状变了（常量名不在、不是正则/字符串字面量）⇒ 直接红并说明"闸失去锚点"，
  不静默跳过。

## 只读

按源码文本解析，不 import 前端、不起服务。
"""

from __future__ import annotations

import re
from pathlib import Path

from canvas.group_execution import (
    GROUP_FAILED_REASON_SEPARATOR,
    GROUP_FAILED_USER_MESSAGE_TEMPLATE,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_SOURCE = PROJECT_ROOT / "web/src/canvas/errorCopy.ts"

# 提取前端两份常量的**声明**（只认 export const，不认注释里的字眼）。
_PREFIX_PATTERN_DECL = re.compile(
    r"export const GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN = /(.+)/;"
)
_SEPARATOR_DECL = re.compile(
    r'export const GROUP_FAILURE_REASON_SEPARATOR = "([^"]*)";'
)

# 模板里 `{reasons}` 左侧的固定前缀（由模板自己格式化得出，不手抄）。
_SAMPLE_FAILED_COUNT = 7
_EXPECTED_PREFIX = GROUP_FAILED_USER_MESSAGE_TEMPLATE.format(
    failed_count=_SAMPLE_FAILED_COUNT, reasons=""
)


def _frontend_source() -> str:
    assert FRONTEND_SOURCE.is_file(), (
        f"前端文案件不见了：{FRONTEND_SOURCE}（本闸失去锚点，不是跳过）"
    )
    return FRONTEND_SOURCE.read_text(encoding="utf-8")


def _prefix_pattern_source() -> str:
    match = _PREFIX_PATTERN_DECL.search(_frontend_source())
    assert match is not None, (
        "`web/src/canvas/errorCopy.ts` 里找不到 "
        "`export const GROUP_FAILURE_AGGREGATE_PREFIX_PATTERN = /…/;`——"
        "常量名/声明形状变了，本闸失去锚点"
    )
    return match.group(1)


def test_前端前缀正则能拆开后端模板原样拼出的聚合句() -> None:
    """后端模板拼句 ⇒ 前端前缀正则必须命中，且只摘掉固定前缀、原因正文完整留下。"""
    reasons = ["原因甲", "原因乙"]
    sample = GROUP_FAILED_USER_MESSAGE_TEMPLATE.format(
        failed_count=_SAMPLE_FAILED_COUNT,
        reasons=GROUP_FAILED_REASON_SEPARATOR.join(reasons),
    )

    match = re.match(_prefix_pattern_source(), sample)

    assert match is not None, (
        f"前端前缀正则 {_prefix_pattern_source()!r} 匹配不上后端模板拼出的句子 {sample!r}"
        "——后端改了模板而前端没跟，组跑原因会静默停止翻译"
    )
    assert match.group(0) == _EXPECTED_PREFIX, (
        f"前端摘掉的前缀 {match.group(0)!r} ≠ 后端模板前缀 {_EXPECTED_PREFIX!r}"
    )
    assert sample[match.end():] == GROUP_FAILED_REASON_SEPARATOR.join(reasons), (
        "摘掉前缀后剩下的不是原因正文——拆句边界与后端模板不一致"
    )


def test_前端原因分隔符与后端同值() -> None:
    match = _SEPARATOR_DECL.search(_frontend_source())
    assert match is not None, (
        "`web/src/canvas/errorCopy.ts` 里找不到 "
        '`export const GROUP_FAILURE_REASON_SEPARATOR = "…";`——常量名/声明形状变了'
    )
    assert match.group(1) == GROUP_FAILED_REASON_SEPARATOR, (
        f"前端分隔符 {match.group(1)!r} ≠ 后端 {GROUP_FAILED_REASON_SEPARATOR!r}"
    )

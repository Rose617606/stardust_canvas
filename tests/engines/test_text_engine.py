r"""文本引擎（`src/engines/text_engine.py`）——契约测试。

## 这一件是"明确的未实现"，不是"没写完"

已定口径（账 229，任务 6）：**让模型出文本是宿主智能体（Claude Code／Codex）
自带的活，本仓不做**。⇒ 它恒回失败、把话说清楚；**不许静默、不许假装成功、不许调任何模型**。

## 那些牙

| 用例 | 它钉住的事 |
|---|---|
| `test_generate_text_恒回失败_话说明白` | `ok is False` ＋ `error` 明确说明"宿主智能体的活"，`error_code` 是那个常量 |
| `test_generate_text_失败也记日志_不静默` | 工程规范底线第 7 条（不静默失败） |
| `test_generate_text_不建任何网络连接` | **socket 一造出来就炸**——静态面之外的行为面 |
| `test_模块静态面_没有网络与模型依赖` | 源码 AST：不 import 网络 / 模型 SDK，且**不许动态 import** |
| `test_载荷不是对象_也回失败_不抛异常` | 载荷是外部输入（规范第 6 条）；坏载荷与"不实现"各有各的码，两条都回失败 |
| `test_返回形状_被群组执行器的归一认作普通失败` | 交给下游那一份**真的**能走通画布文案（`normalize_group_generation_result_failure`） |
| `test_签名与_TextEngine_协议逐字一致` | `(payload, signal)`——执行器按位置传两个参（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_text_node`） |

## 一个真网络请求都不发

本模块不碰端口、不落盘：所有用例只调一个纯函数（本引擎的全部实现）。
"""
from __future__ import annotations

import ast
import inspect
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from canvas.group_execution import normalize_group_generation_result_failure
from engines import text_engine as text_engine_module
from engines.text_engine import (
    ERROR_CODE_INVALID_PAYLOAD,
    ERROR_CODE_TEXT_GENERATION_UNIMPLEMENTED,
    HostAgentTextEngine,
)

# 群里那一格文案的判据词：说清"谁做"与"本引擎不做"。
HOST_JOB_NEEDLES = ("宿主智能体", "本引擎不做")


@contextmanager
def _forbid_network():
    """把 socket 造出来那一刻炸掉——"不调任何模型/网络"的行为面牙。"""
    with mock.patch("socket.socket", side_effect=AssertionError("本引擎不许建 socket")):
        with mock.patch(
            "socket.create_connection",
            side_effect=AssertionError("本引擎不许建连接"),
        ):
            yield


async def _call(payload: Any) -> dict[str, Any]:
    """按执行器的调用点调（`src/canvas/group_execution.py` 的 `CanvasGroupExecutor.dispatch_text_node`：两个位置参，signal 恒 None）。"""
    return await HostAgentTextEngine().generate_text(payload, None)


# ── 回失败 ＋ 把话说清楚 ────────────────────────────────────────────────


async def test_generate_text_恒回失败_话说明白():
    result = await _call({"model_id": "text-1", "prompt": "写一段开场白"})
    assert result["ok"] is False
    assert result["error_code"] == ERROR_CODE_TEXT_GENERATION_UNIMPLEMENTED
    error = result["error"]
    assert isinstance(error, str) and error.strip() != ""
    for needle in HOST_JOB_NEEDLES:
        assert needle in error, f"文案里少了 {needle!r}：{error!r}"
    # 不许带 `user_message`（那会另起一条更软的画布文案，把这句话盖掉）。
    assert "user_message" not in result


async def test_generate_text_失败也记日志_不静默(caplog: pytest.LogCaptureFixture):
    with caplog.at_level(logging.ERROR, logger=text_engine_module.logger.name):
        await _call({"model_id": "text-1", "prompt": "x"})
    assert any(record.levelno == logging.ERROR for record in caplog.records), caplog.text


# ── 不调任何模型 / 网络 ─────────────────────────────────────────────────


async def test_generate_text_不建任何网络连接():
    with _forbid_network():
        result = await _call({"model_id": "text-1", "prompt": "写一段开场白"})
    assert result["ok"] is False


# 网络与模型 SDK 的顶层模块名——本引擎一个都不许 import。
FORBIDDEN_TOP_LEVEL_MODULES = frozenset(
    {
        "aiohttp",
        "anthropic",
        "google",
        "http",
        "httpx",
        "importlib",
        "minimax",
        "openai",
        "requests",
        "socket",
        "ssl",
        "urllib",
        "zhipuai",
    }
)


def test_模块静态面_没有网络与模型依赖():
    source_path = Path(text_engine_module.__file__).resolve()
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            imported.add(node.module.split(".")[0])
        elif isinstance(node, ast.Call):
            # 动态 import 也是 import：`__import__("httpx")` / `importlib.import_module(…)`。
            function = node.func
            name = getattr(function, "id", None) or getattr(function, "attr", None)
            assert name not in {"__import__", "import_module"}, (
                f"本引擎不许动态 import：{ast.dump(node)[:120]}"
            )
    assert imported & FORBIDDEN_TOP_LEVEL_MODULES == set(), (
        f"本引擎不许碰网络/模型 SDK，实际 import 了：{sorted(imported & FORBIDDEN_TOP_LEVEL_MODULES)}"
    )


# ── 载荷是外部输入：坏载荷也回失败，不抛 ──────────────────────────────


@pytest.mark.parametrize("payload", [None, "写一段开场白", 42, [], (), b"x"])
async def test_载荷不是对象_也回失败_不抛异常(payload: Any):
    with _forbid_network():
        result = await _call(payload)
    assert result["ok"] is False
    assert result["error_code"] == ERROR_CODE_INVALID_PAYLOAD
    assert "载荷" in result["error"]


async def test_坏载荷的那句话_仍点出宿主智能体():
    """坏载荷与"不实现"各有各的码，但两句话都指向同一个出口（宿主的活）。"""
    result = await _call(None)
    for needle in HOST_JOB_NEEDLES:
        assert needle in result["error"], result["error"]


# ── 交给下游：画布看见的是普通错误，不是"状态未知" ───────────────────


async def test_返回形状_被群组执行器的归一认作普通失败():
    result = await _call({"model_id": "text-1", "prompt": "写一段开场白"})
    normalized = normalize_group_generation_result_failure(result)
    assert normalized["errorStatus"] == "error"
    assert "宿主智能体" in normalized["userMessage"]


# ── 接口形状 ────────────────────────────────────────────────────────────


def test_签名与_TextEngine_协议逐字一致():
    signature = inspect.signature(HostAgentTextEngine.generate_text)
    assert list(signature.parameters) == ["self", "payload", "signal"]
    assert inspect.iscoroutinefunction(HostAgentTextEngine.generate_text)

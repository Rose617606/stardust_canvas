r"""云端 `MiniMax-H3-Max` 薄适配器契约（P-461-B C4）。

只验样本视图：与本地同一 21 键形状、i18n 中文、`visibleWhen`、
不可表达约束留痕、不接路由/不改注册表。真 manifest / 合成 schema 的解析不在本文件。

本文件与 `src/canvas/cloud_param_schema.py` 同笔（C4）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from canvas.model_registries import VIDEO_MODELS
from canvas.param_schema import (
    CONTROL_ENUM,
    PARAM_SCHEMA_VERSION,
    PARAM_VIEW_KEYS,
    ParamSchemaError,
    validate_param_schema_view,
)


# ── 11. 云端真实块（薄适配器；不上路由）──────────────────────────────


def _cloud_entry() -> dict[str, Any]:
    matches = [entry for entry in VIDEO_MODELS if entry.get("id") == "MiniMax-H3-Max"]
    assert len(matches) == 1
    return matches[0]


def test_云端样本与本地同一视图形状() -> None:
    from canvas.cloud_param_schema import build_cloud_param_schema_view

    view = build_cloud_param_schema_view()
    payload = view.to_api_dict()
    validate_param_schema_view(payload, subject="cloud")
    assert view.version == PARAM_SCHEMA_VERSION
    assert view.source == "cloud:MiniMax-H3-Max"
    assert list(payload["params"]) == [
        "image_mode",
        "aspect_ratio",
        "resolution",
        "duration",
        "prompt_expansion_mode",
    ]
    for param in payload["params"].values():
        assert tuple(param) == PARAM_VIEW_KEYS


def test_云端_i18n_键翻成中文_未知键回退末段并告警(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from canvas.cloud_param_schema import (
        _translate_label,  # noqa: PLC2701 — 本文件钉作者侧翻译一层
    )

    assert _translate_label("canvas.params.ratio") == "宽高比"
    assert _translate_label("canvas.params.imageMode") == "图像模式"
    assert _translate_label("plain.label") == "plain.label"
    with caplog.at_level("WARNING", logger="canvas.cloud_param_schema"):
        assert _translate_label("canvas.params.unknownThing") == "unknownThing"
    assert any(
        "没有中文翻译" in record.getMessage() for record in caplog.records
    ), [record.getMessage() for record in caplog.records]


def test_云端缺省值与选项来自注册表真实条目() -> None:
    from canvas.cloud_param_schema import build_cloud_param_schema_view

    entry = _cloud_entry()
    view = build_cloud_param_schema_view().to_api_dict()
    for name, raw in entry["params"].items():
        param = view["params"][name]
        assert param["control"] == CONTROL_ENUM
        assert [option["value"] for option in param["options"]] == raw["options"]
        assert param["default"] == raw["default"]
        assert param["label"] != raw["label"]
        assert not param["label"].startswith("canvas.params.")


def test_云端_hiddenParamsByImageMode_变成_visibleWhen() -> None:
    from canvas.cloud_param_schema import build_cloud_param_schema_view

    view = build_cloud_param_schema_view().to_api_dict()
    assert view["params"]["image_mode"]["visibleWhen"] is None
    assert view["params"]["aspect_ratio"]["visibleWhen"] == {
        "param": "image_mode",
        "notEquals": "first-last-frame",
    }


def test_云端不可表达的_paramConstraints_留痕() -> None:
    """v1 的 visibleWhen 只能表达整参可见性，表达不了「某条件下禁用某些选项」。"""
    from canvas.cloud_param_schema import UNREPRESENTED_CLOUD_CONSTRAINTS

    assert len(UNREPRESENTED_CLOUD_CONSTRAINTS) == 1
    item = UNREPRESENTED_CLOUD_CONSTRAINTS[0]
    assert item.model_id == "MiniMax-H3-Max"
    assert item.kind == "option-disable"
    assert item.param == "aspect_ratio"
    assert item.when == {"param": "image_mode", "eq": "text-to-video"}
    assert item.disabled_options == ("adaptive",)


def test_云端样本不进路由_也不改注册表文件() -> None:
    """硬约束 3：样本只做契约，不接线、不上路由、不改 `model_registries.py`。"""
    server_dir = Path(__file__).resolve().parents[2] / "src" / "server"
    offenders = [
        path.name
        for path in server_dir.rglob("*.py")
        if "cloud_param_schema" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_适配器异常先记日志再抛(caplog: pytest.LogCaptureFixture) -> None:
    """工程规范第 7 条：作者侧适配器失败也要留痕，不许只剩一条裸异常。"""
    from canvas.cloud_param_schema import _find_model, _translate_label

    with caplog.at_level("ERROR", logger="canvas.cloud_param_schema"):
        with pytest.raises(ParamSchemaError):
            _find_model("不存在的模型")
        with pytest.raises(ParamSchemaError):
            _translate_label("")
    messages = [record.getMessage() for record in caplog.records]
    assert any("不存在的模型" in message for message in messages), messages
    assert any("标签" in message for message in messages), messages
    assert sum(record.levelname == "ERROR" for record in caplog.records) == 2

r"""P-461-B 契约：本地 H3 ＋ 云端样本与**冻结夹具**严格相等。

## 这份夹具是什么

`tests/fixtures/param_schema_views.json` 是前端通用渲染器读到的**同一个 JSON 形状**：
两个真实块的 `paramSchema` 信封（本地 `h3_t2v`、云端 `MiniMax-H3-Max` 薄适配器）。
它不是"实现生成的快照"就算完——它被冻在这里，任何一方的形状漂移都会让本文件红，
从而逼着改的人回答："这是有意的契约变更，还是某一侧自己长歪了？"

## 为什么是两个真实块

技术方案 9.1.1 节第 4 条：**不要只用一个实现就冻结「通用」接口**。本地 manifest 与云端
名册是两种完全不同的数据源；两边都过同一把尺（21 键、同版本、剥绑定），
"通用"才不是本地实现的别名。

## 边界

- 云端样本**不上路由**：本文件只比较适配器产出，不经过 `GET /api/canvas/workflows`。
- 夹具是**只读期望值**；要改它必须同时改契约说明（先改测试，再改实现）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from canvas.cloud_param_schema import build_cloud_param_schema_view
from canvas.param_schema import PARAM_SCHEMA_VERSION, PARAM_VIEW_KEYS, validate_param_schema_view
from engines.workflow_library import WorkflowLibrary

_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"
_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "param_schema_views.json"


def _fixture() -> dict[str, Any]:
    return json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))


def _local_view() -> dict[str, Any]:
    summaries = {
        summary.workflow_id: summary
        for summary in WorkflowLibrary(root=_WORKFLOW_DIR).list_workflows()
    }
    payload = summaries["h3_t2v"].param_schema
    assert payload is not None
    return payload


def test_本地_H3_视图与夹具逐字一致() -> None:
    assert _local_view() == _fixture()["localH3T2V"]


def test_云端样本与夹具逐字一致() -> None:
    assert build_cloud_param_schema_view().to_api_dict() == _fixture()["cloudMiniMaxH3Max"]


def test_夹具里_seed_default_是十进制整数字符串() -> None:
    """已批契约：卡链只收字符串；视图 seed default 必须是 `"0"`，不是整数 `0`。"""
    seed = _fixture()["localH3T2V"]["params"]["seed"]
    assert seed["default"] == "0"
    assert isinstance(seed["default"], str)


def test_两个真实块过同一套视图校验() -> None:
    fixture = _fixture()
    assert set(fixture) == {"localH3T2V", "cloudMiniMaxH3Max"}
    for name, view in fixture.items():
        validate_param_schema_view(view, subject=f"夹具 {name}")
        assert view["version"] == PARAM_SCHEMA_VERSION
        assert view["source"]
        for param_name, param in view["params"].items():
            assert tuple(param) == PARAM_VIEW_KEYS, (name, param_name)


def test_两个块的来源与键序不同_但形状同一() -> None:
    fixture = _fixture()
    local = fixture["localH3T2V"]
    cloud = fixture["cloudMiniMaxH3Max"]
    assert local["source"] == "manifest:h3_t2v"
    assert cloud["source"] == "cloud:MiniMax-H3-Max"
    assert list(local["params"]) == ["aspect_ratio", "megapixels", "seed"]
    assert list(cloud["params"]) == [
        "image_mode",
        "aspect_ratio",
        "resolution",
        "duration",
        "prompt_expansion_mode",
    ]
    # 两边都是"参数名 → 21 键"，没有一边偷偷多一层包装。
    assert set(local) == set(cloud) == {"version", "source", "params"}


def test_两个块都不含绑定键与节点内部形状() -> None:
    # 只看两个视图本体（夹具的外层键是测试命名，不属于线上形状）。
    fixture = _fixture()
    for name in ("localH3T2V", "cloudMiniMaxH3Max"):
        serialized = json.dumps(fixture[name], ensure_ascii=False)
        for forbidden in (
            '"node"',
            '"input"',
            '"spots"',
            '"index"',
            '"class_type"',
            '"inputs"',
            "115",
            "140:",
            "ResolutionSelector",
            "MiniMaxH3",
        ):
            assert forbidden not in serialized, (name, forbidden)


def test_云端样本没有接进路由_路由侧不引用云端适配器() -> None:
    """硬约束 3：样本只做契约。C4 只扫 `src/server/`，不依赖 C2 的注册表文件。

    云行不带 `paramSchema` 的线上断言在 C2 的路由测试里；这里只钉"云端适配器
    不进服务端路由"。
    """
    server_dir = Path(__file__).resolve().parents[2] / "src" / "server"
    offenders = [
        path.name
        for path in server_dir.rglob("*.py")
        if "cloud_param_schema" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []
r"""H3 两卡的真 schema 以作者侧 object_info 为参照校验（P-461-B C1）。

- 两卡（`h3_t2v` / `h3_r2v`）的 manifest 必须解析出完全一致的 `aspect_ratio` /
  `megapixels` / `seed` schema；
- H3 视图必须自足、无绑定键；
- `tests/fixtures/object_info_h3_resolution.json` 是**入库**的最小节点快照
  （provenance 见文件内部），缺文件或字段不符直接 fail——skip 不是 pass。

本文件与两张 H3 manifest 同笔（C1）；不含云端，也不含合成 schema 解析。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from canvas.param_schema import CONTROL_ENUM, CONTROL_NUMBER, CONTROL_SEED
from engines.workflow_library import WorkflowLibrary

_WORKFLOW_DIR = Path(__file__).resolve().parents[2] / "comfyui-workflows"


# ── 10. 真 H3 两卡（schema 完全一致）──────────────────────────────────


def _real_h3_schema(workflow_id: str) -> dict[str, Any]:
    workflow = WorkflowLibrary(root=_WORKFLOW_DIR).load(workflow_id)
    assert workflow.manifest is not None
    return {
        name: spec.schema
        for name, spec in workflow.manifest.params.items()
        if spec.schema is not None
    }


def test_H3_t2v_真_schema_逐字段() -> None:
    schemas = _real_h3_schema("h3_t2v")
    assert list(schemas) == ["seed", "aspect_ratio", "megapixels"]
    assert {name: schema.order for name, schema in schemas.items()} == {
        "aspect_ratio": 10,
        "megapixels": 20,
        "seed": 30,
    }
    assert schemas["aspect_ratio"].control == CONTROL_ENUM
    assert schemas["aspect_ratio"].default == "16:9 (Widescreen)"
    assert [option.value for option in schemas["aspect_ratio"].options] == [
        "1:1 (Square)",
        "2:3 (Portrait Photo)",
        "3:2 (Photo)",
        "3:4 (Portrait Standard)",
        "4:3 (Standard)",
        "9:16 (Portrait Widescreen)",
        "16:9 (Widescreen)",
        "21:9 (Ultrawide)",
    ]
    assert schemas["megapixels"].control == CONTROL_NUMBER
    assert (
        schemas["megapixels"].minimum,
        schemas["megapixels"].maximum,
        schemas["megapixels"].step,
        schemas["megapixels"].default,
        schemas["megapixels"].verified_max,
    ) == (0.1, 16, 0.1, 0.4, 0.4)
    assert schemas["megapixels"].display.aspect_ratio_param == "aspect_ratio"
    assert schemas["megapixels"].display.multiple == 32
    assert schemas["seed"].control == CONTROL_SEED
    assert schemas["seed"].default == 0


def test_H3_两卡的_schema_逐字一致() -> None:
    """`h3_t2v` ＋ `h3_r2v` 两张卡是首消费者：同参数必须同说明，整份 schema 必须相等。"""
    t2v = _real_h3_schema("h3_t2v")
    r2v = _real_h3_schema("h3_r2v")
    assert t2v == r2v


def test_H3_视图自足且无绑定键() -> None:
    summaries = {
        summary.workflow_id: summary
        for summary in WorkflowLibrary(root=_WORKFLOW_DIR).list_workflows()
    }
    view_payload = summaries["h3_t2v"].param_schema
    assert view_payload is not None
    assert view_payload["source"] == "manifest:h3_t2v"
    assert list(view_payload["params"]) == ["aspect_ratio", "megapixels", "seed"]
    serialized = json.dumps(view_payload, ensure_ascii=False)
    for forbidden in ('"node"', '"input"', '"spots"', '"index"', "115", "140:", "ResolutionSelector"):
        assert forbidden not in serialized, forbidden
    assert view_payload["params"]["megapixels"]["randomizePerRun"] is False
    assert view_payload["params"]["seed"]["randomizePerRun"] is True
    assert view_payload["params"]["seed"]["default"] == "0"


# ── 12. 作者侧 object_info 一致性（入库 fixture，缺失/不符直接 fail）────

_OBJECT_INFO_FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "object_info_h3_resolution.json"
)


def _object_info_fixture() -> dict[str, Any]:
    """入库的最小节点快照；**不在就 fail**（skip 不是 pass）。"""
    assert _OBJECT_INFO_FIXTURE.is_file(), (
        f"作者侧对照 fixture 缺失：{_OBJECT_INFO_FIXTURE}——"
        "它是入库件，不允许「本机没有就跳过」"
    )
    return json.loads(_OBJECT_INFO_FIXTURE.read_text(encoding="utf-8"))


def test_object_info_作者侧对照_五个关键字段() -> None:
    """`ResolutionSelector` 与 `MiniMaxH3ImageToVideo` 的真实能力字段：五个关键字段逐项断言。

    ★ fixture 只活在**作者侧**（测试），不进界面运行时；缺文件或字段不符直接 fail。
    """
    payload = _object_info_fixture()
    provenance = payload["provenance"]
    assert provenance["source"] == ".stardust/object_info.json（1202 节点快照）"
    assert provenance["fetched_at"] == "2026-10-09T23:40:45Z"
    assert provenance["nodes"] == {
        "ResolutionSelector": [
            "input.required.megapixels",
            "input.required.multiple",
        ],
        "MiniMaxH3ImageToVideo": [
            "input.required.width",
            "input.required.height",
            "input.required.length",
        ],
    }

    object_info = payload["object_info"]
    resolution = object_info["ResolutionSelector"]["input"]["required"]
    megapixels_type, megapixels_options = resolution["megapixels"]
    assert megapixels_type == "FLOAT"
    assert megapixels_options == {
        "min": 0.1,
        "max": 16.0,
        "step": 0.1,
        "default": 1.0,
    }
    multiple_type, multiple_options = resolution["multiple"]
    assert multiple_type == "INT"
    assert multiple_options == {"min": 8, "max": 128, "step": 4, "default": 8}

    condition = object_info["MiniMaxH3ImageToVideo"]["input"]["required"]
    assert condition["width"] == ["INT", {"min": 32, "max": 16384, "step": 32}]
    assert condition["height"] == ["INT", {"min": 32, "max": 16384, "step": 32}]
    assert condition["length"] == ["INT", {"min": 5, "max": 3600, "step": 17}]

    # ① manifest schema 的边界必须与节点能力一致（产品层不发明范围）。
    schema = _real_h3_schema("h3_t2v")["megapixels"]
    assert schema.minimum == megapixels_options["min"] == 0.1
    assert schema.maximum == megapixels_options["max"] == 16.0
    assert schema.step == megapixels_options["step"] == 0.1
    # 产品缺省 0.4 是**策展值**（工作流现值＋唯一已验证档），故意不等于节点 default 1.0。
    assert megapixels_options["default"] != schema.default

    # ② 派生显示的 `multiple` 必须等于工作流节点真值，且落在节点声明的档上。
    workflow = json.loads(
        (_WORKFLOW_DIR / "h3_t2v.json").read_text(encoding="utf-8")
    )
    workflow_multiple = workflow["115"]["inputs"]["multiple"]
    display = schema.display
    assert display is not None
    assert workflow_multiple == display.multiple == 32
    assert multiple_options["min"] <= workflow_multiple <= multiple_options["max"]
    assert (
        workflow_multiple - multiple_options["min"]
    ) % multiple_options["step"] == 0

    # ③ width/height/length 是**派生链**（不是假控件）：宽高由 115 的两个输出喂，
    #    时长由 140:132 的输出喂；视图里不出现这些内部输入名。
    condition_inputs = workflow["140:131"]["inputs"]
    assert condition_inputs["width"] == ["115", 0]
    assert condition_inputs["height"] == ["115", 1]
    assert condition_inputs["length"] == ["140:132", 1]
    summaries = {
        summary.workflow_id: summary
        for summary in WorkflowLibrary(root=_WORKFLOW_DIR).list_workflows()
    }
    view_payload = summaries["h3_t2v"].param_schema
    assert view_payload is not None
    assert not {"width", "height", "length", "multiple"} & set(view_payload["params"])

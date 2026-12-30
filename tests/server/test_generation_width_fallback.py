r"""生成口落位：源卡宽度的**两级兜底**（`generation._source_card_width_for_offset`）。

判据源（路径 ＋ 符号名，行号只作附注）：

- `src/server/routers/generation.py` 的 `_source_card_width_for_offset`：
  ① 读宽 `resolve_node_footprint(source_node, mode).get("width")` 抛任何 `Exception`
     ⇒ 落**该类型的默认宽**；
  ② 读到的宽不是「非 bool 的 int/float、有限、> 0」⇒ 同一处置；
  两条都**不许把异常抛出去打断生成**。
- 默认宽的出处是 `canvas.node_size.default_node_size_for_type` 的类型表
  （text 400 / image 350 / audio 350 / sticker 56……）——本文件一律从生产常量取，
  不把数字抄成第二份，避免默认表调整时测试还钉着旧值。

## 测到哪一层

最窄的纯函数 `_source_card_width_for_offset` ＋ 它的**直接调用方**
`_placement_position_for_source`（假画布服务，只回 `get_canvas()`）。不起真 app、
不连网、不碰 GPU、不下载。调用方那两条用例证明兜底之后**落位照常给出坐标**，
而不是把异常转成请求失败（那正是"打断生成"的形状）。
"""

from __future__ import annotations

import logging
import math
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from canvas.node_size import (
    AUDIO_CARD_SIZE,
    IMAGE_CARD_DEFAULT_SIZE,
    STICKER_CARD_SIZE,
    TEXT_CARD_DEFAULT_SIZE,
)
from server.routers import generation
from server.routers.generation import (
    GENERATION_TASK_CARD_GAP_PX,
    _placement_position_for_source,
    _source_card_width_for_offset,
)

SOURCE_CARD_ID = "source-card-1"
CANVAS_MODE = "workflow"

# 画布上的源卡坐标（测试输入，不是产品默认值）。
SOURCE_ORIGIN_X = 2000.0
SOURCE_ORIGIN_Y = 1500.0

# 一张普通卡的高度（读宽只关心 width，height 只是让 size 形状完整）。
CARD_HEIGHT_PX = 100

# 一个"正常、有限、为正、且不等于 text 默认宽"的源卡宽——用来防"一律退回"。
NORMAL_SOURCE_WIDTH_PX = 222.5

# 当前模式尺寸与旧字段 `size` 分叉时，前者必须赢（`resolve_node_footprint` 的四级兜底）。
CURRENT_MODE_WIDTH_PX = 287.5
STALE_SIZE_WIDTH_PX = 111.0


def _card(node_type: str, **extra: Any) -> dict[str, Any]:
    """造一张最小源卡；`extra` 放 `size` / `sizes` / `positions` 等格。"""
    return {"id": SOURCE_CARD_ID, "type": node_type, **extra}


# ── 一级兜底：读宽这一步自己抛错 ─────────────────────────────────────


@pytest.mark.parametrize(
    ("node_type", "default_size"),
    [
        pytest.param("text", TEXT_CARD_DEFAULT_SIZE, id="text-400"),
        pytest.param("image", IMAGE_CARD_DEFAULT_SIZE, id="image-350"),
        pytest.param("audio", AUDIO_CARD_SIZE, id="audio-350"),
        pytest.param("sticker", STICKER_CARD_SIZE, id="sticker-56"),
    ],
)
def test_读宽抛错_退回该类型的默认宽且不外抛(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    node_type: str,
    default_size: Mapping[str, int],
) -> None:
    """`resolve_node_footprint` 抛错 ⇒ 回**该类型**默认宽（不是某个固定数）。

    这里用 monkeypatch 让"读宽"这一步抛——生产代码的 `except Exception` 必须接住；
    调用本身能返回就已经证明异常没外抛。同时要求留一条 warning：
    静默降级会让排障看不见"这次为什么按默认宽让位"。
    """

    def raise_on_read(node: Mapping[str, Any], mode: str) -> Mapping[str, Any]:
        raise RuntimeError("模拟 resolve_node_footprint 在坏形状上抛错")

    monkeypatch.setattr(generation, "resolve_node_footprint", raise_on_read)

    with caplog.at_level(logging.WARNING, logger=generation.__name__):
        width = _source_card_width_for_offset(_card(node_type), CANVAS_MODE)

    assert width == float(default_size["width"])
    assert any(
        "读来源卡" in record.getMessage() and record.levelno == logging.WARNING
        for record in caplog.records
    ), "读宽抛错必须留 warning——静默降级不算兜底"


def test_读宽返回非映射_同样退回默认宽(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`.get("width")` 本身抛（读宽回了个裸标量）也归第一级兜底。

    `resolve_node_footprint` 的契约是回 mapping；但兜底接的是"读宽这一步的任何异常"，
    `.get` 抛 `AttributeError` 同样必须被接住。
    """

    monkeypatch.setattr(generation, "resolve_node_footprint", lambda node, mode: 5)

    width = _source_card_width_for_offset(_card("text"), CANVAS_MODE)

    assert width == float(TEXT_CARD_DEFAULT_SIZE["width"])


# ── 二级兜底：读到了宽，但宽不可用 ───────────────────────────────────


@pytest.mark.parametrize(
    "bad_width",
    [
        pytest.param(float("nan"), id="nan"),
        pytest.param(math.inf, id="inf"),
        pytest.param(-math.inf, id="neg-inf"),
        pytest.param(0, id="zero-int"),
        pytest.param(0.0, id="zero-float"),
        pytest.param(-3, id="negative-int"),
        pytest.param(-0.5, id="negative-float"),
    ],
)
def test_宽度不可用_退回类型默认宽(
    caplog: pytest.LogCaptureFixture, bad_width: float | int
) -> None:
    """`NaN` / `±inf` / `0` / 负数 ⇒ 回类型默认宽，且不外抛。

    走**真** `resolve_node_footprint`（`size` mapping 是按原值透传的），
    钉的是生产判据 `math.isfinite(width) and width > 0` 那一行。
    """
    node = _card(
        "text",
        size={"width": bad_width, "height": CARD_HEIGHT_PX},
    )

    with caplog.at_level(logging.WARNING, logger=generation.__name__):
        width = _source_card_width_for_offset(node, CANVAS_MODE)

    assert width == float(TEXT_CARD_DEFAULT_SIZE["width"])
    assert any(
        "没有可用的宽度" in record.getMessage() for record in caplog.records
    ), "降级到默认宽必须留 warning"


@pytest.mark.parametrize(
    "size_shape",
    [
        pytest.param({"width": True, "height": CARD_HEIGHT_PX}, id="bool-true"),
        pytest.param({"width": "222", "height": CARD_HEIGHT_PX}, id="numeric-string"),
        pytest.param({"height": CARD_HEIGHT_PX}, id="width-missing"),
    ],
)
def test_非数或缺失宽度_同样退回类型默认宽(
    size_shape: Mapping[str, Any],
) -> None:
    """源码判据不认 bool / 数字字符串 / 缺键——三者都走默认宽。

    这三格是源码真判据（`not isinstance(width, bool)` 与 `isinstance(width, (int,
    float))`）的直接后果，不是"顺手加"：bool 在 Python 里是 int 的子类，漏了
    第一句就会把 `True` 当成 1px 宽。
    """
    node = _card("text", size=size_shape)

    assert _source_card_width_for_offset(node, CANVAS_MODE) == float(
        TEXT_CARD_DEFAULT_SIZE["width"]
    )


# ── 不退回：正常宽必须原值保留 ───────────────────────────────────────


@pytest.mark.parametrize("kept_width", [1, 222, NORMAL_SOURCE_WIDTH_PX])
def test_正常有限正宽_保留原宽(kept_width: float | int) -> None:
    """正有限宽 ⇒ 原值返回（取 float）。

    `1` 也收：源码只判 `> 0`，没有额外下限——这格防的是"顺手加个最小宽度"改变行为。
    三个输入都 ≠ text 默认宽 `400`，所以"一律退回"会被这条咬住。
    """
    node = _card(
        "text",
        size={"width": kept_width, "height": CARD_HEIGHT_PX},
    )

    width = _source_card_width_for_offset(node, CANVAS_MODE)

    assert width == float(kept_width)
    assert width != float(TEXT_CARD_DEFAULT_SIZE["width"])


def test_当前模式的尺寸优先于旧字段size() -> None:
    """读的是 `sizes[mode]`，不是旧字段 `size`——证明 `mode` 真的传进了读宽。

    `resolve_node_footprint` 的优先级是 `sizes[mode]` → `size`；
    若这里读成旧字段，会返回 `111.0` 而不是 `287.5`。
    """
    node = _card(
        "text",
        sizes={CANVAS_MODE: {"width": CURRENT_MODE_WIDTH_PX, "height": CARD_HEIGHT_PX}},
        size={"width": STALE_SIZE_WIDTH_PX, "height": CARD_HEIGHT_PX},
    )

    assert (
        _source_card_width_for_offset(node, CANVAS_MODE) == CURRENT_MODE_WIDTH_PX
    )


# ── 直接调用方：兜底之后落位照常给坐标（不打断生成）─────────────────


class _FakeCanvasService:
    """落位只读 `get_canvas()`；给一份内存画布就够，不需要真服务。"""

    def __init__(self, canvas: dict[str, Any]) -> None:
        self._canvas = canvas

    async def get_canvas(self) -> dict[str, Any]:
        return self._canvas


def _placement_request(canvas: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(canvas_service=_FakeCanvasService(canvas))
        )
    )


@pytest.mark.parametrize(
    "break_width_read",
    [
        pytest.param(True, id="read-raises"),
        pytest.param(False, id="unusable-width"),
    ],
)
async def test_宽度兜底后_落位仍给出右侧坐标(
    monkeypatch: pytest.MonkeyPatch, break_width_read: bool
) -> None:
    """两条兜底路径都不许把落位吞掉：新卡 x = 源卡 x ＋ 默认宽 ＋ 间隙。

    若异常从 `_source_card_width_for_offset` 漏出去，`_placement_position_for_source`
    不会给出坐标（落到 `_handle_generate` 的 `except Exception` ⇒ 请求失败）——
    这条断言"坐标还在、且按默认宽让开"，正是"不打断生成"的直接证据。
    """
    node = _card(
        "text",
        positions={CANVAS_MODE: {"x": SOURCE_ORIGIN_X, "y": SOURCE_ORIGIN_Y}},
    )
    if break_width_read:

        def raise_on_read(inner_node: Mapping[str, Any], mode: str) -> Mapping[str, Any]:
            raise RuntimeError("模拟读宽抛错")

        monkeypatch.setattr(generation, "resolve_node_footprint", raise_on_read)
    else:
        node["size"] = {"width": float("nan"), "height": CARD_HEIGHT_PX}

    canvas = {"mode": CANVAS_MODE, "nodes": [node], "edges": []}
    request = _placement_request(canvas)

    position = await _placement_position_for_source(
        request, {"source_node_id": SOURCE_CARD_ID}
    )

    assert position is not None, "宽度兜底失败会把落位整格吞掉——那正是要防的打断"
    assert position == {
        "x": (
            SOURCE_ORIGIN_X
            + float(TEXT_CARD_DEFAULT_SIZE["width"])
            + GENERATION_TASK_CARD_GAP_PX
        ),
        "y": SOURCE_ORIGIN_Y,
    }

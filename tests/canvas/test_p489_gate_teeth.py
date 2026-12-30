"""P-489 test-only 补牙：文字编辑框蒙版外扩的贴边钳位 ＋ 用户自带蒙版优先。

只新增本文件；不改 design 的 `media_editor_local.py` / `test_media_editor_local.py`。
"""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

import canvas.media_editor_local as media_editor_local
from canvas.media_editor import (
    INPUT_ROLE_MASK,
    INPUT_ROLE_SOURCE,
    OPERATION_TEXT_EDIT,
    MediaEditJob,
    MediaInput,
)
from canvas.media_editor_local import ensure_text_edit_mask


def _png_data_uri(width: int = 100, height: int = 50) -> str:
    image = Image.new("RGB", (width, height), (12, 34, 56))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def _text_edit_job(
    tmp_path: Path,
    bbox: dict[str, int] | None,
    *,
    width: int = 100,
    height: int = 50,
) -> MediaEditJob:
    params = {} if bbox is None else {"bbox": bbox}
    return MediaEditJob(
        operation=OPERATION_TEXT_EDIT,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=_png_data_uri(width, height)),),
        params=params,
        output_path=str(tmp_path / "out.png"),
    )


def _mask_of(job: MediaEditJob) -> Image.Image:
    item = next(item for item in job.inputs if item.role == INPUT_ROLE_MASK)
    _mime, payload = item.data_uri.split(",", 1)[0], base64.b64decode(item.data_uri.split(",", 1)[1])
    return Image.open(BytesIO(payload)).convert("L")


def test_A_文字编辑框贴右下边_外扩后钳在源图内_坐标写死(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """100×50 源图、bbox 贴右/下边（x2=99/y2=49）；外扩 8px 后必须钳回 99/49。

    期望源图坐标**写死**：x1 72、y1 22、x2 99、y2 49。
    Why 用 `_map_axis_to_target` 的入参当判据：PIL 会把越界矩形裁到画布边，单看
    像素抓不到「x2/y2 没钳位」；这里直接钉死映射前的源图坐标。钳位删掉后
    x2/y2 会变成 107/57，本用例当场红。
    """
    calls: list[int] = []
    original = media_editor_local._map_axis_to_target

    def spy(value, *args, **kwargs):
        calls.append(value)
        return original(value, *args, **kwargs)

    monkeypatch.setattr(media_editor_local, "_map_axis_to_target", spy)

    # 归一化 bbox 799/599/999/999 → 源图 80/30/99/49（100×50）；
    # 外扩 max(8, round(0.02*100))=8 ⇒ 72/22/99/49。
    job = _text_edit_job(
        tmp_path, {"x1": 799, "y1": 599, "x2": 999, "y2": 999}
    )
    masked = ensure_text_edit_mask(job)

    assert calls == [72, 22, 99, 49], (
        f"外扩后的源图坐标不对（钳位/顺序漂了）：{calls!r}"
    )
    mask = _mask_of(masked)
    assert mask.size == (1456, 720)
    assert mask.getpixel((0, 0)) == 0, "左上角在框外，不许被外扩绕成白色"
    assert mask.getpixel((1455, 719)) == 255, "右下角在框内，贴边处必须是白"


def test_B_文字编辑_用户自带蒙版加bbox_原样返回(
    tmp_path: Path,
) -> None:
    """用户自带 mask ＋ bbox：不重造、不外扩，直接返回传入的那个对象（is 同一实例）。"""
    job = _text_edit_job(tmp_path, {"x1": 0, "y1": 0, "x2": 499, "y2": 999})
    with_mask = MediaEditJob(
        operation=job.operation,
        inputs=job.inputs + (MediaInput(role=INPUT_ROLE_MASK, data_uri=_png_data_uri()),),
        params=job.params,
        output_path=job.output_path,
    )

    assert ensure_text_edit_mask(with_mask) is with_mask


def test_K11_外扩半像素_必须半上_1025长边(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.02×1025=20.5：必须 **21**（半上），不许被 Python `round` 落成 20。

    Why 1025×800：现有用例的长边乘积都是整数（1000×0.02=20.0、100×0.02=2.0），
    半上/银行家舍入不可区分；K11 变异把 `_round_half_up` 换成 `round` 能全绿。
    这里 bbox 在中间（400,200–600,400），外扩 21 后仍是 379/179/621/421；
    若 padding 落成 20，就是 380/180/620/420，spy 当场红。
    """
    calls: list[int] = []
    original = media_editor_local._map_axis_to_target

    def spy(value, *args, **kwargs):
        calls.append(value)
        return original(value, *args, **kwargs)

    monkeypatch.setattr(media_editor_local, "_map_axis_to_target", spy)

    job = _text_edit_job(
        tmp_path,
        {"x1": 390, "y1": 250, "x2": 585, "y2": 500},
        width=1025,
        height=800,
    )
    ensure_text_edit_mask(job)

    assert calls == [379, 179, 621, 421], (
        f"0.02×1025=20.5 必须半上取 21；实际源图坐标 {calls!r}"
    )

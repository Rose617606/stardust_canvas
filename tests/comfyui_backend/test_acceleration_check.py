"""加速件安装后自检：状态读写、闭包入口、自检输出解析。

只测纯函数与注入点；不 spawn 真 Python、不碰 GPU、不装 wheel。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from comfyui_backend.acceleration_check import (
    ACCELERATION_REQUIREMENTS_FILENAME,
    ACCELERATION_STATUS_FILENAME,
    AccelerationCheckError,
    AccelerationStatus,
    bundled_acceleration_requirements,
    parse_self_check_output,
    read_acceleration_status,
    write_acceleration_status,
)


def test_无加速闭包入口时不触发自检(tmp_path: Path) -> None:
    assert bundled_acceleration_requirements(tmp_path) is None


def test_有加速闭包入口时返回该文件(tmp_path: Path) -> None:
    requirements = tmp_path / ACCELERATION_REQUIREMENTS_FILENAME
    requirements.write_text("block-sparse-attn==0.0.0\n", encoding="utf-8")
    assert bundled_acceleration_requirements(tmp_path) == requirements


def test_状态写入后可原样读回(tmp_path: Path) -> None:
    status = AccelerationStatus(
        bsa=True,
        sage=False,
        triton=True,
        detail="bsa import ok; sage missing",
    )
    write_acceleration_status(tmp_path, status)

    raw = json.loads(
        (tmp_path / ACCELERATION_STATUS_FILENAME).read_text(encoding="utf-8")
    )
    assert raw == {
        "bsa": True,
        "sage": False,
        "triton": True,
        "detail": "bsa import ok; sage missing",
    }
    assert read_acceleration_status(tmp_path) == status


def test_状态文件缺失返回None(tmp_path: Path) -> None:
    assert read_acceleration_status(tmp_path) is None


def test_状态文件坏JSON响亮报错(tmp_path: Path) -> None:
    path = tmp_path / ACCELERATION_STATUS_FILENAME
    path.write_text("{not-json", encoding="utf-8")
    with pytest.raises(AccelerationCheckError):
        read_acceleration_status(tmp_path)


def test_自检输出必须带标记且为对象() -> None:
    assert parse_self_check_output(
        'noise\nACCELERATION_SELF_CHECK:{"bsa": true, "sage": false, "triton": true}'
    ) == AccelerationStatus(bsa=True, sage=False, triton=True)


@pytest.mark.parametrize(
    "output",
    [
        "",
        "ACCELERATION_SELF_CHECK:not-json",
        'ACCELERATION_SELF_CHECK:["bsa"]',
        'ACCELERATION_SELF_CHECK:{"bsa": "yes", "sage": false, "triton": true}',
    ],
)
def test_自检输出坏形状响亮报错(output: str) -> None:
    with pytest.raises(AccelerationCheckError):
        parse_self_check_output(output)

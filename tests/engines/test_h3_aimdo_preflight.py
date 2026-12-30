"""H3 aimdo 大尺寸前置拦截：768P/15s 拦，768P/10s 与 640P/15s 放。

只测提交前判据；不跑 ComfyUI、不传文件、不写工作区。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engines.workflow_library import WorkflowLibraryError
from engines.comfyui_engine import (
    ENGINE_BACKEND,
    ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED,
    H3_AIMDO_BLOCK_DURATION_SEC,
    H3_AIMDO_BLOCK_MEGAPIXELS,
    ComfyUIGenerateEngine,
)


class _MissingWorkflowLibrary:
    def load(self, model_id: str):
        raise WorkflowLibraryError(f"missing: {model_id}")


def _engine(tmp_path: Path) -> ComfyUIGenerateEngine:
    return ComfyUIGenerateEngine(
        library=_MissingWorkflowLibrary(), client=object(), output_root=tmp_path
    )


def _payload(model_id: str, *, duration: float, megapixels: float) -> dict:
    return {
        "backend": ENGINE_BACKEND,
        "model_id": model_id,
        "params": {
            "prompt": "test",
            "duration": duration,
            "aspect_ratio": "16:9 (Widescreen)",
            "megapixels": megapixels,
        },
    }


async def test_h3_768p_15s在提交前被拦(tmp_path: Path) -> None:
    engine = _engine(tmp_path)

    submission, failure = await engine.submit_workflow(
        _payload(
            "h3_t2v",
            duration=H3_AIMDO_BLOCK_DURATION_SEC,
            megapixels=H3_AIMDO_BLOCK_MEGAPIXELS,
        ),
        media_type="video",
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED
    assert "Fatal" not in failure["error"]  # 给人看的话不吓人
    assert "15" in failure["error"] or "降低" in failure["error"]


@pytest.mark.parametrize(
    ("duration", "megapixels"),
    [
        (10, H3_AIMDO_BLOCK_MEGAPIXELS),
        (15, 0.65),
        (15, 0.4),
    ],
)
async def test_h3_较小尺寸不拦(
    tmp_path: Path, duration: float, megapixels: float
) -> None:
    engine = _engine(tmp_path)

    submission, failure = await engine.submit_workflow(
        _payload("h3_r2v", duration=duration, megapixels=megapixels),
        media_type="video",
    )

    # 放行后会在 library.load 处失败（object 没有 load），但绝不能是 aimdo 前置码。
    assert submission is None
    assert failure is not None
    assert failure["error_code"] != ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED


async def test_h3_lipsync_无面积参数不误拦(tmp_path: Path) -> None:
    """lipsync manifest 不暴露 megapixels；缺面积时不能凭时长硬拦。"""
    engine = _engine(tmp_path)
    payload = _payload("h3_lipsync", duration=15, megapixels=1.0)
    payload["params"].pop("megapixels")
    payload["params"].pop("aspect_ratio")

    submission, failure = await engine.submit_workflow(payload, media_type="video")

    assert submission is None
    assert failure is not None
    assert failure["error_code"] != ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED


async def test_h3_lipsync_有面积参数按同边界拦(tmp_path: Path) -> None:
    engine = _engine(tmp_path)

    submission, failure = await engine.submit_workflow(
        _payload("h3_lipsync", duration=15, megapixels=1.0),
        media_type="video",
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] == ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED


async def test_非h3模型不套aimdo闸(tmp_path: Path) -> None:
    engine = _engine(tmp_path)

    submission, failure = await engine.submit_workflow(
        _payload("flux3_klein_t2i", duration=15, megapixels=0.4),
        media_type="image",
    )

    assert submission is None
    assert failure is not None
    assert failure["error_code"] != ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED


@pytest.mark.parametrize(
    ("duration", "megapixels"),
    [
        (True, 1.0),
        ("not-a-number", 1.0),
        (-1, 1.0),
        (15, True),
        (15, "not-a-number"),
        (15, -0.4),
    ],
)
async def test_坏数值不触发aimdo拦截(
    tmp_path: Path, duration: object, megapixels: object
) -> None:
    """bool/非数值串/负数 ⇒ 判不了尺寸，不许误拦；交后续校验/上游。"""
    engine = _engine(tmp_path)
    payload = _payload("h3_t2v", duration=15, megapixels=1.0)
    payload["params"]["duration"] = duration
    payload["params"]["megapixels"] = megapixels

    submission, failure = await engine.submit_workflow(payload, media_type="video")

    assert submission is None
    assert failure is not None
    assert failure["error_code"] != ERROR_CODE_H3_AIMDO_SIZE_UNSUPPORTED

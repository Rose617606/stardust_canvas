"""P-488 test-only 补牙：合白底 gate 的边界（非重绘不碰、全不透明不重编码、path 输入不动源文件、坏 PNG 响亮失败）。

只新增本文件；不改 design 的 `media_editor_local.py` / `test_media_editor_local.py`。
直接调 `LocalMediaEditor._upload_inputs` 隔离上传 gate，不跑整条工作流。
"""

from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from canvas.media_editor import (
    INPUT_ROLE_MASK,
    INPUT_ROLE_SOURCE,
    OPERATION_ERASE,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_TEXT_EDIT,
    MediaEditJob,
    MediaEditUnreadableImageError,
    MediaInput,
)
from canvas.media_editor_local import LocalMediaEditor
from engines.comfyui_client import UploadedFile

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class _UploadStub:
    """只截“上传那一刻的字节”，不碰网络。"""

    def __init__(self) -> None:
        self.uploaded: list[bytes] = []

    async def upload_image(self, path, *, filename=None):
        self.uploaded.append(Path(path).read_bytes())
        return UploadedFile(name="uploaded.png", subfolder="", type="input")


def _png_bytes(image: Image.Image) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _transparent_rgba() -> bytes:
    image = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    image.putpixel((0, 0), (200, 0, 0, 255))
    return _png_bytes(image)


def _data_uri(payload: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(payload).decode("ascii")


def _job(operation: str, item: MediaInput, tmp_path: Path) -> MediaEditJob:
    return MediaEditJob(
        operation=operation,
        inputs=(item,),
        params={},
        output_path=str(tmp_path / "out.png"),
    )


@pytest.mark.parametrize(
    "operation",
    [OPERATION_ERASE, OPERATION_TEXT_EDIT, OPERATION_OUTPAINT],
)
async def test_A_非重绘操作_透明源原样上传_不合底(
    operation: str, tmp_path: Path
) -> None:
    original = _transparent_rgba()
    stub = _UploadStub()
    editor = LocalMediaEditor(client=stub)

    await editor._upload_inputs(
        _job(operation, MediaInput(role=INPUT_ROLE_SOURCE, data_uri=_data_uri(original)), tmp_path),
        str(tmp_path),
    )

    assert stub.uploaded == [original], f"{operation} 不属于 P-488 的重绘口径，不许合底"


async def test_B_重绘RGBA但alpha全255_上传字节原样(tmp_path: Path) -> None:
    original = _png_bytes(Image.new("RGBA", (3, 3), (12, 34, 56, 255)))
    stub = _UploadStub()
    editor = LocalMediaEditor(client=stub)

    await editor._upload_inputs(
        _job(
            OPERATION_REDRAW,
            MediaInput(role=INPUT_ROLE_SOURCE, data_uri=_data_uri(original)),
            tmp_path,
        ),
        str(tmp_path),
    )

    assert stub.uploaded == [original], "有 alpha 但全不透明：不许重编码"


async def test_C_重绘path输入_目标文件字节不变_只动临时副本(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    original = _transparent_rgba()
    source.write_bytes(original)
    stub = _UploadStub()
    editor = LocalMediaEditor(client=stub)

    await editor._upload_inputs(
        _job(
            OPERATION_REDRAW,
            MediaInput(role=INPUT_ROLE_SOURCE, path=str(source)),
            tmp_path,
        ),
        str(tmp_path),
    )

    assert source.read_bytes() == original, "path 输入必须只读；不许原地改用户文件"
    assert stub.uploaded and stub.uploaded[0] != original
    with Image.open(BytesIO(stub.uploaded[0])) as sent:
        assert sent.mode == "RGB"
        assert sent.getpixel((3, 3)) == (255, 255, 255)


async def test_D_重绘损坏PNG_响亮失败_零上传(tmp_path: Path) -> None:
    broken = PNG_SIGNATURE + b"not-a-real-png"
    stub = _UploadStub()
    editor = LocalMediaEditor(client=stub)

    with pytest.raises(MediaEditUnreadableImageError):
        await editor._upload_inputs(
            _job(
                OPERATION_REDRAW,
                MediaInput(role=INPUT_ROLE_SOURCE, data_uri=_data_uri(broken)),
                tmp_path,
            ),
            str(tmp_path),
        )

    assert stub.uploaded == [], "坏图不许上传"


async def test_E_重绘非source角色_原样上传_不合底(tmp_path: Path) -> None:
    original = _transparent_rgba()
    stub = _UploadStub()
    editor = LocalMediaEditor(client=stub)

    await editor._upload_inputs(
        _job(
            OPERATION_REDRAW,
            MediaInput(role=INPUT_ROLE_MASK, data_uri=_data_uri(original)),
            tmp_path,
        ),
        str(tmp_path),
    )

    assert stub.uploaded == [original], "合底只针对重绘的 source 输入"


async def test_F_半透明像素_按白底合成(tmp_path: Path) -> None:
    semi = _png_bytes(Image.new("RGBA", (1, 1), (200, 0, 0, 128)))
    stub = _UploadStub()
    editor = LocalMediaEditor(client=stub)

    await editor._upload_inputs(
        _job(
            OPERATION_REDRAW,
            MediaInput(role=INPUT_ROLE_SOURCE, data_uri=_data_uri(semi)),
            tmp_path,
        ),
        str(tmp_path),
    )

    with Image.open(BytesIO(stub.uploaded[0])) as sent:
        assert sent.mode == "RGB"
        assert sent.getpixel((0, 0)) == (227, 127, 127)

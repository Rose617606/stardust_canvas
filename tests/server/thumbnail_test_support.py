"""缩略图宽度链的测试素材：**真 PNG 字节** ＋ **独立的 PNG 头读取**。

Why 单独一个模块：四条读路由（`files_read` / `files_by_id` / `media_files` /
`asset_center` cover）共用同一份“造一张真图、量出它真宽高”的判据。抄四份 =
四处会各自漂（工程规范第 4 条）。本模块不匹配 `*_test.py`，pytest 不会收集它。

Why **不拿 Pillow 读回被测输出**：产品缩略图链就是 Pillow。用**同一套实现**量自己，
“压缩成功但 PNG 头写坏了”这类错误会一起看不见。`read_png_size` 直接按 PNG 规范
（IHDR 是第一个 chunk，签名后 4 字节长度 + 4 字节类型 + 宽高各 4 字节大端）
解字节，与被测实现无共享代码。同族**同类件**＝`tests/canvas/media_probe_support.py`
的 `read_jpeg_size`（不拿 ffprobe 验 ffmpeg 的输出）。
"""

from __future__ import annotations

import io
import struct

from PIL import Image

#: PNG 的 8 字节签名（PNG 规范 5.2 节）。
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: IHDR 数据的起点：8 签名 + 4 长度 + 4 类型。
_PNG_IHDR_DATA_OFFSET = 16


def make_png_bytes(
    width: int,
    height: int,
    color: tuple[int, int, int] = (190, 40, 40),
) -> bytes:
    """造一张**真 PNG**（纯色，够大就会被缩略图链真正缩小）。"""
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def read_png_size(payload: bytes) -> tuple[int, int]:
    """从 PNG 字节里读 `(宽, 高)`；不是 PNG / 被截断就**响亮地**失败。"""
    assert payload.startswith(PNG_SIGNATURE), (
        f"不是 PNG 字节（前 8 字节 = {payload[:8]!r}）"
    )
    assert len(payload) >= _PNG_IHDR_DATA_OFFSET + 8, "PNG 短到没有完整 IHDR"
    width, height = struct.unpack(">II", payload[_PNG_IHDR_DATA_OFFSET:_PNG_IHDR_DATA_OFFSET + 8])
    return width, height

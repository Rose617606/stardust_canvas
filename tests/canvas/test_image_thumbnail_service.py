"""`canvas/image_thumbnail_service.py` 的单元判据（`ImageThumbnail` / 宽度解析）。

判据全部来自产品源码（`src/canvas/image_thumbnail_service.py`）：

- `parse_image_thumbnail_width`：JS `parseInt` 语义（前缀截断 / 前导空白 / 数组强转），
  夹到 `1…2048`；**解析不出回 `None`**（不像 `parse_thumbnail_width` 那样回 1——
  拼错的宽度不该悄悄变成 1px 图）；`parseInt("9"*400)` 溢出 → 上限 2048。
- `ImageThumbnail.get`：宽度闸；**只缩不放**（源宽 ≤ 目标宽 → `None`）；
  缓存键 = realpath + 宽 + mtime + 输出格式 + 策略版本（mtime 变 ⇒ 新键）；
  同键并发共享一次生成（`_inflight` 去重）。
- `_generate`：解码失败 → `None` + `WARNING`（四条读路由照发原字节，不当 5xx）。
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import pytest
from PIL import Image

from canvas.image_thumbnail_service import (
    MAX_IMAGE_THUMBNAIL_WIDTH,
    MIN_IMAGE_THUMBNAIL_WIDTH,
    ImageThumbnail,
    parse_image_thumbnail_width,
)

SOURCE_WIDTH = 400
SOURCE_HEIGHT = 200
TARGET_WIDTH = 100
TARGET_HEIGHT = 50


def _write_png(path: Path, width: int = SOURCE_WIDTH, height: int = SOURCE_HEIGHT) -> None:
    Image.new("RGB", (width, height), (190, 40, 40)).save(path, format="PNG")


def _service(tmp_path: Path) -> ImageThumbnail:
    return ImageThumbnail(tmp_path / "cache")


def _read_size(path: Path) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.size


# ── 宽度解析：五类输入 ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # ① 缺席
        (None, None),
        ("", None),
        ([], None),
        # ② 解析不出（不是数字）——本族**不许**退化成 1
        ("abc", None),
        ("px", None),
        # ③ 合法值（含 JS parseInt 的三条差异：前缀空白 / 前缀截断 / 数组强转）
        ("200", 200),
        (200, 200),
        (" 120", 120),
        ("120px", 120),
        (["120", "300"], 120),
        # ④ 下界夹取
        ("0", MIN_IMAGE_THUMBNAIL_WIDTH),
        ("-5", MIN_IMAGE_THUMBNAIL_WIDTH),
        ("0.9", MIN_IMAGE_THUMBNAIL_WIDTH),
        # ⑤ 上界夹取（含 float64 溢出：JS parseInt("9"*400) = Infinity）
        ("9999", MAX_IMAGE_THUMBNAIL_WIDTH),
        ("9" * 400, MAX_IMAGE_THUMBNAIL_WIDTH),
    ],
)
def test_宽度解析_五类输入(raw: object, expected: int | None) -> None:
    assert parse_image_thumbnail_width(raw) == expected


# ── 生成：只缩不放 / 格式 / 失败回退 / 缓存键 / 并发去重 ─────────────


async def test_真图_按目标宽等比缩且保PNG格式(tmp_path: Path) -> None:
    source = tmp_path / "photo.png"
    _write_png(source)
    service = _service(tmp_path)

    result = await service.get(str(source), TARGET_WIDTH)

    assert result is not None
    assert result.suffix == ".png"  # `.png` 在保格式白名单里
    assert _read_size(result) == (TARGET_WIDTH, TARGET_HEIGHT)


async def test_源图不比目标宽_回None且不生成文件(tmp_path: Path) -> None:
    """只缩不放：400 宽的图要 400/800/2048 宽都回 `None`，不重编码、不放大。"""
    source = tmp_path / "photo.png"
    _write_png(source, TARGET_WIDTH, 50)
    service = _service(tmp_path)
    cache_dir = tmp_path / "cache"

    for width in (TARGET_WIDTH, 800, MAX_IMAGE_THUMBNAIL_WIDTH):
        assert await service.get(str(source), width) is None

    assert list(cache_dir.iterdir()) == []


async def test_损坏图_回None并记warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """坏图不抛：回 `None`，由路由发原字节；warning 里能看见是哪张图。"""
    source = tmp_path / "broken.png"
    source.write_bytes(b"not an image")
    service = _service(tmp_path)

    with caplog.at_level("WARNING"):
        result = await service.get(str(source), TARGET_WIDTH)

    assert result is None
    assert any(
        "image thumbnail decode failed" in record.message for record in caplog.records
    )


async def test_mtime变_旧缓存不再命中(tmp_path: Path) -> None:
    """键里带源 mtime：源文件一改，旧缓存不能被当命中（否则发的是上一版画面）。"""
    source = tmp_path / "photo.png"
    _write_png(source)
    service = _service(tmp_path)

    first = await service.get(str(source), TARGET_WIDTH)
    assert first is not None

    os.utime(source, (1_000_000_000, 1_000_000_000))
    second = await service.get(str(source), TARGET_WIDTH)

    assert second is not None
    assert second != first
    assert first.exists() and second.exists()  # 没有 GC：旧键文件留着（登记在案）


async def test_同键并发_只生成一次(tmp_path: Path) -> None:
    """`_inflight` 去重：两个并发请求共享一次解码/缩放/编码。"""
    source = tmp_path / "photo.png"
    _write_png(source)
    service = _service(tmp_path)
    calls: list[tuple[object, ...]] = []
    original_generate = service._generate

    def counting_generate(*args: object) -> Path | None:
        calls.append(args)
        time.sleep(0.05)  # 把生成窗口拉宽，让第二个请求一定落在 inflight 那一格
        return original_generate(*args)

    service._generate = counting_generate  # type: ignore[method-assign]

    first, second = await asyncio.gather(
        service.get(str(source), TARGET_WIDTH),
        service.get(str(source), TARGET_WIDTH),
    )

    assert first is not None
    assert first == second
    assert len(calls) == 1

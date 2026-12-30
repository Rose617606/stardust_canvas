"""透明图合白底——**生成口与编辑口共用的一把尺**（叶子模块，只依赖 PIL/标准库）。

## 为什么存在这一跳

ComfyUI 的 `LoadImage` 经 `InputImpl.VideoFromFile` **只取 RGB**，alpha 单独出 MASK；
`flux3_klein_redraw`／`qwen_image_layered` 这类工作流**不消费 MASK** ⇒ 透明图
（分层产物 `Qwen-image-layers_00002_.png` 是 RGBA、背景 alpha=0、RGB=0）送上去后，
alpha=0 的区域会按 RGB `0,0,0` 当纯黑喂给模型。而显示端是卡片
`<img class="bg-background">`（`#f7f5f4` 近白）——用户看到白底、模型收到黑底。

口径（用户定界「透明的就是透明的 不要改」＋「显示出来就是白底的」）：**显示与处理
必须同一合成口径**。本仓这两条轨的模型都是 RGB 输出，全链保 alpha 不可行 ⇒ 在
**送模型前**把透明区合成到显示口径的白底上。

## 为什么抽成叶子模块（两条入口共用一个实现）

同一件事有两个调用点：编辑轨（`canvas/media_editor_local.py` 的重绘源图）与生成轨
（`engines/comfyui_engine.py` 的 `image_paths` 参考图）。两份实现会漂，而"漂"的表现
是某一入口静默拍成黑底——正是本文件要根除的那类静默。所以本模块**不 import `canvas.*`**：
编辑口把 `TransparentImageUnreadableError` 翻成它自己那族的
`MediaEditUnreadableImageError`，生成口按引擎原有的失败面处置。

## 失败面

- 读盘失败 ⇒ `TransparentImageUnreadableError`（坏图送上去只会换回黑底成品，用户看不出真因）；
- 坏 PNG ⇒ 同一条错误（既判不了 alpha、也合不了底）；
- 非 PNG 且读不出来 ⇒ 记 warning 后**原路径返回**（不把正常格式挡在门外）；
- 不带 alpha／alpha 全 `(255, 255)` ⇒ **原路径返回，一个字节不改**（这一步只修透明）。
"""

from __future__ import annotations

import logging
from io import BytesIO
from pathlib import Path
from typing import Final

from PIL import Image

logger = logging.getLogger(__name__)

# 显示口径的白底（用户口径是"白底"；纯白是这条口径最稳的锚——后端图像处理不该依赖
# 前端主题 token，主题换色会静默改模型输入）。
TRANSPARENT_BACKGROUND_RGB: Final = (255, 255, 255)

PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"

# 合底临时文件名：`flattened_00.png`（两位序号与编辑口 `UPLOAD_NAME_ORDINAL_DIGITS`
# 同口径；序号在同一批输入内唯一，避免多图互相覆盖）。
FLATTENED_FILE_NAME_PREFIX: Final = "flattened_"
FLATTENED_FILE_ORDINAL_DIGITS: Final = 2


class TransparentImageUnreadableError(Exception):
    """这张图读不出来（读盘失败或坏 PNG）。调用方翻成本层能上屏的那族错误。"""


def flatten_transparent_image_to_white(
    source: Path, tmp_dir: str, index: int
) -> Path:
    """把图的透明区合到白底；不需要处理时返回**原路径**。

    返回值形态与调用方的"盘上路径"一致，上传那一跳无需知道有没有换过文件。
    `tmp_dir` 由调用方建、调用方清（谁建谁清，生命周期比本函数长）。
    """
    try:
        payload = source.read_bytes()
    except Exception as error:  # noqa: BLE001 —— 读盘失败也属"这张图读不出来"
        logger.error(
            "图读不出来（%s）：%s", source, type(error).__name__, exc_info=True
        )
        raise TransparentImageUnreadableError(f"图读不出来：{source}") from error
    is_png = payload.startswith(PNG_SIGNATURE)
    try:
        with Image.open(BytesIO(payload)) as opened:
            has_alpha = "A" in opened.getbands() or "transparency" in opened.info
            if not has_alpha:
                return source
            rgba = opened.convert("RGBA")
    except Exception as error:  # noqa: BLE001 —— 读图口要兜住第三方解码栈的任意异常
        if is_png:
            # Why 抛而不是原样放行：PNG 读不出来时既判不了 alpha、也合不了底，
            # 送上去的结局是模型按错误像素画或校验失败；在这里把真因说清。
            logger.error(
                "图是 PNG 但读不出来（%s）：%s",
                source,
                type(error).__name__,
                exc_info=True,
            )
            raise TransparentImageUnreadableError(f"PNG 读不出来：{source}") from error
        logger.warning(
            "图读不出来（%s），无法判定透明通道：按原样上传", source, exc_info=True
        )
        return source
    if rgba.getchannel("A").getextrema() == (255, 255):
        # 有 alpha 通道但全不透明：不重编码，避免无谓地改一个正常文件的字节。
        return source
    background = Image.new("RGBA", rgba.size, (*TRANSPARENT_BACKGROUND_RGB, 255))
    flattened = Image.alpha_composite(background, rgba).convert("RGB")
    target = (
        Path(tmp_dir)
        / f"{FLATTENED_FILE_NAME_PREFIX}"
        f"{index:0{FLATTENED_FILE_ORDINAL_DIGITS}d}.png"
    )
    with BytesIO() as buffer:
        flattened.save(buffer, format="PNG")
        target.write_bytes(buffer.getvalue())
    logger.info(
        "透明背景（%d×%d）已按白底 %s 合成后送模型",
        rgba.width,
        rgba.height,
        TRANSPARENT_BACKGROUND_RGB,
    )
    return target

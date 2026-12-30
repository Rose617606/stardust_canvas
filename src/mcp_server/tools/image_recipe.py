r"""类 5 的 `select_image_recipe`（挂载点在元工具组）。

## 为什么单独一个模块

它在类号上属类 5，但挂载点在元工具组的**第三件**——而
`tools` 的 `list` 的次序 = `register_all_tools` 的调用次序，所以它排在
`list_capabilities` 与 `audio_meta` 之间，跟类 1 / 类 6 都不挨着。单独成模块、
在 `register_all_tools` 里**照原位**插一行，是让"次序承重"这件事看得见
（类 1 也是两个模块，同样处理）。

## 它要什么：两样本仓都没有的东西

本件做两件事：

1. **找配方库**：`resolveKnowledgeDir()` ⇒ `STARDUST_KNOWLEDGE_DIR` 或
   profile 的 `knowledge/`，再读 `<knowledgeDir>/image-recipes/<id>.md`
   （内置只有一张 `poster`）；
2. **问分类模型**：`gw.generateTextMessages({model: "MiniMax-M3", …})`
   让模型判"这条请求要不要挂配方"。

本仓 grep 过：**没有** `STARDUST_KNOWLEDGE_DIR` 的任何引用（`src/` 全仓无命中），**没有**
文本生成路由（`/api/generate/text` 一族不存在——账 229 明确"不做"）。⇒ 配方库与分类器
**两样都没有**。

## 所以：无对应实现、不假装（回一条可读失败）

★ 有一格**刻意不做**：分类器拿不到/解析不了时回
`{ok:true, selected:false}` 属**静默降级**，
本包在同族上已经立过反例（`list_capabilities` 那一节："拿不到目录时不降级"，
理由：假"没有"比一条带码的失败更坏，agent 会照着它放弃）。所以这里回
`plain_error_result`（**裸消息**——裸消息本就不带
`Error: ` 前缀，见 `registry.plain_error_result`）。
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

from mcp_server.client import CanvasHttpClient
from mcp_server.descriptions import DESCRIPTIONS
from mcp_server.registry import ToolRegistry, ToolSpec, plain_error_result
from mcp_server.schemas import SELECT_IMAGE_RECIPE_INPUT
from mcp_server.tools.binding import bind_client

logger = logging.getLogger(__name__)

# 裸消息形状同那句（它讲的是"知识目录不在哪儿找"）；本包再加一句
# 说清"分类器那条路也没有"，好让 agent 一眼知道这不是路径配错、是**能力没建**。
NOT_BUILT_MESSAGE: Final = (
    "No recipe library found. Expected STARDUST_KNOWLEDGE_DIR (or the active profile "
    "knowledge directory) with image-recipes/<id>.md, plus a text-generation route for "
    'the classifier model (this repository has neither, and exposes no "/api/generate/text") '
    "— so select_image_recipe cannot classify a request against the recipe cards. Compile "
    "the direct prompt yourself (or set vendor_params on generate_image) instead."
)


async def select_image_recipe(
    client: CanvasHttpClient, arguments: Mapping[str, Any]
) -> Any:
    """`select_image_recipe`：**无对应实现**——回一条可读失败。

    名字 / 描述 / schema 在 `tools` 的 `list` 里照发（对应哨兵守着）；执行面没有对应实现：
    理由与撤法写在模块 docstring 里。
    """
    del client, arguments  # 无对应实现：这条路一个字节都不该写出去
    logger.warning(
        "select_image_recipe：本仓既没有配方库、也没有文本生成路由，按「无对位、不假装」"
        "回可读失败"
    )
    return plain_error_result(NOT_BUILT_MESSAGE)


def register_image_recipe_tools(
    registry: ToolRegistry, client: CanvasHttpClient
) -> None:
    """挂 `select_image_recipe`（**一件**，次序 = 元工具组的第三件）。"""
    registry.register(
        ToolSpec(
            name="select_image_recipe",
            description=DESCRIPTIONS["select_image_recipe"],
            input_schema=SELECT_IMAGE_RECIPE_INPUT,
        ),
        bind_client(client, select_image_recipe),
    )


__all__ = ["register_image_recipe_tools", "select_image_recipe"]

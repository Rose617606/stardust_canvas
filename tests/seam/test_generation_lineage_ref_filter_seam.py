r"""血缘过滤接缝：`stardust-ref:` 画布引用 URI **不许**变成 `asset_dependencies` 的边。

## 这条接缝查什么

生成产物入册后，`CanvasMaterializer._write_lineage` 按载荷的
`image_paths` / `video_paths` / `audio_paths` 三个桶补血缘边。三个桶里**除普通
工作区路径外**还会混进两类"不是资产路径"的值：URL 与**画布引用 URI**
（`@[...]` 提示词提到的那类 `stardust-ref:` 串）。本文件钉住后者的过滤。

## 为什么 `stardust-ref:` 应被过滤（判据三条）

1. **URI 前缀与材料化目录前缀并列过滤**：血缘补边逐条判「是不是画布引用 URI」
   （前缀 `stardust-ref:`）⇒ 是就跳过；与材料化目录前缀
   （`.stardust/canvas-references/`）判据**并列**，命中任一条都不写依赖行
   （保留位置时补空串）。
2. **参考图解析那一跳的同族过滤已存在**：`canvas/generation_references.py` 的
   `resolve_reference_asset_ids` 明确 `if is_canvas_reference_uri(raw) or
   direct_rel.startswith(_MATERIALIZED_PREFIXES): continue`——同一族过滤在血缘
   这一层也必须成立：材料化目录与 URI 前缀两半都要挡住。
3. **`_write_lineage` 的契约要求三个桶都过滤**：`canvas_materializer.py` 的
   `_write_lineage` 写着「URL／画布引用 URI **三个桶都过滤、不写**」，
   `_is_non_asset_reference` 对 URL、材料化目录前缀与画布引用 URI 都回 `True`
   （`src/engines/canvas_materializer.py` 的 `_NON_ASSET_SCHEMES` /
   `_NON_ASSET_PREFIXES` / `_is_non_asset_reference`）。

过滤按条生效、三个桶一视同仁：任何一条 `stardust-ref:` 值都不许写成依赖行。

## 它不是纯理论值：生产载荷真的会带进来

执行器 `_reference_paths` 调 `restore_canvas_reference_paths`
（`src/canvas/group_execution.py` 的 `_reference_paths`；helper 本体
`restore_canvas_reference_paths` 里 `restored[bucket] = [*restored[bucket], uri]`）——
提示词里 `@[...]` 提到的画布引用会**按 kind 补进对应桶**，补进去的就是
`stardust-ref:` 开头的 URI。这些桶随引擎载荷进入 `_write_lineage`，过滤必须在
写依赖行之前生效。

## 过滤缺位时的失效形态

`_is_non_asset_reference("stardust-ref:…")` 若回 `False` ⇒ 该值被当成资产路径进
`insert_dependency_rows`；`_find_parent_id` 按 id、按路径都查不到 ⇒ 写出一条
`parent_id IS NULL` 的**悬空边**（`metadata.parent_path` 记的就是这串 URI）。
`select_upstream` 的 `LEFT JOIN` 会把它读出来 ⇒ 本文件「恰好只有有效路径的边」的
断言当场失败；当前实现由 `src/engines/canvas_materializer.py` 的 `_NON_ASSET_SCHEMES` /
`_NON_ASSET_PREFIXES` 与 `canvas.group_execution.is_canvas_reference_uri` 挡住这类值。

## 本文件的口径

- **只写测试、不改产品**；本文件钉的契约是：`stardust-ref:` 值不进依赖表。
- 三个桶各给「一条 `stardust-ref:` ＋ 一条真文件」，一次同时证明：
  ① URI 被过滤；② **有效同事没被整批连坐**（过滤按条生效，不是整批丢弃）；
  ③ 有效边的 role / input_index / parent 仍按原口径落（图片原下标、视频 NULL、
  音频原下标）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from canvas.service import Canvas
from canvas.vault import Vault
from canvas.vault_store.dependencies_repo import select_upstream
from engines.canvas_materializer import CanvasMaterializer

_PROMPT_ID = "p-stardust-ref"
_SOURCE_NODE_ID = "src-node"

# 三个桶各一条真文件（有效引用）＋一条画布引用 URI（应被过滤）。
_IMAGE_REL = "inputs/ref.png"
_VIDEO_REL = "inputs/clip.mp4"
_AUDIO_REL = "inputs/voice.mp3"

# 真实形态：`stardust-ref:` ＋ `encodeURIComponent(JSON.stringify(reference))`
# （`group_execution.encode_canvas_reference` 的形状）。
_STARDUST_REF_PREFIX = "stardust-ref:"
_IMAGE_STARDUST_REF = (
    "stardust-ref:%7B%22source%22%3A%22project%22%2C%22id%22%3A%22ref-1%22"
    "%2C%22scope%22%3A%22scope-a%22%2C%22name%22%3A%22ref.png%22"
    "%2C%22kind%22%3A%22image%22%7D"
)
_VIDEO_STARDUST_REF = (
    "stardust-ref:%7B%22source%22%3A%22project%22%2C%22id%22%3A%22clip-1%22"
    "%2C%22scope%22%3A%22scope-a%22%2C%22name%22%3A%22clip.mp4%22"
    "%2C%22kind%22%3A%22video%22%7D"
)
_AUDIO_STARDUST_REF = (
    "stardust-ref:%7B%22source%22%3A%22project%22%2C%22id%22%3A%22voice-1%22"
    "%2C%22scope%22%3A%22scope-a%22%2C%22name%22%3A%22voice.mp3%22"
    "%2C%22kind%22%3A%22audio%22%7D"
)

# 真文件内容只要能被 vault 入册即可（与 `tests/engines/test_generation_lineage.py`
# 的夹具同形：PNG 魔数／mp4 `ftyp`／mp3 `ID3`）。
_INPUT_FILES = (
    (_IMAGE_REL, b"\x89PNG-input"),
    (_VIDEO_REL, b"\x00\x00\x00\x18ftypmp42"),
    (_AUDIO_REL, b"ID3\x03\x00"),
)


def _node(node_id: str, **extra: Any) -> dict[str, Any]:
    """一份最小节点（`mode` 所在的画布形状照 materializer 测试夹具）。"""
    return {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {},
        **extra,
    }


def _workspace(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """建工作区＋三份真输入并全部入册，回（工作区, 相对路径 → 资产 id）。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    for relative, content in _INPUT_FILES:
        absolute = workspace / relative
        absolute.parent.mkdir(parents=True, exist_ok=True)
        absolute.write_bytes(content)
    vault = Vault(workspace)
    rows: dict[str, str] = {}
    for relative, _content in _INPUT_FILES:
        outcome = vault.enroll_asset(str(workspace / relative))
        rows[relative] = outcome.record["id"]
    return workspace, rows


def _open_materializer(
    workspace: Path, image_asset_id: str
) -> tuple[Vault, CanvasMaterializer]:
    """先开库 → 摆画布（带一个源节点）→ 开服务 → 造出 materializer。"""
    vault = Vault(workspace)
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": "workflow",
                "nodes": [_node(_SOURCE_NODE_ID, assetId=image_asset_id)],
                "edges": [],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    return vault, CanvasMaterializer(vault=vault, canvas_service=service)


def _product(workspace: Path) -> Path:
    product = (
        workspace / "output_files" / "comfyui" / _PROMPT_ID / "abc123" / "x.png"
    )
    product.parent.mkdir(parents=True, exist_ok=True)
    product.write_bytes(b"\x89PNG-product")
    return product


def _describe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """失败时把「读到了什么」摊开：role / 下标 / parent / metadata。"""
    return [
        {
            "role": row["role"],
            "input_index": row["input_index"],
            "parent_id": row["parent_id"],
            "metadata": row["metadata"],
        }
        for row in rows
    ]


async def test_stardust_ref引用不写血缘边_有效路径照写(tmp_path: Path) -> None:
    """三个桶各一条 `stardust-ref:` ⇒ **不产生**依赖边；同桶真文件照常写。

    过滤缺位时三条 URI 各写成一条悬空边（`parent_id IS NULL`），依赖行数会从 3
    变成 6。
    """
    workspace, rows = _workspace(tmp_path)
    vault, materializer = _open_materializer(workspace, rows[_IMAGE_REL])
    product = _product(workspace)

    await materializer.materialize(
        payload={
            "replace_node_id": _SOURCE_NODE_ID,
            "image_paths": [_IMAGE_STARDUST_REF, _IMAGE_REL],
            "video_paths": [_VIDEO_STARDUST_REF, _VIDEO_REL],
            "audio_paths": [_AUDIO_STARDUST_REF, _AUDIO_REL],
        },
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    created = json.loads(
        (workspace / "canvas.json").read_text(encoding="utf-8")
    )["nodes"][-1]
    product_asset_id = created["assetId"]
    dependencies = select_upstream(vault._store, product_asset_id, 1)

    # ① 三条 URI 一条边都不许留（多出来的会是 parent_id 为 NULL 的悬空边）。
    assert len(dependencies) == 3, _describe(dependencies)

    # ② 有效同事照写，且 role / 下标仍是原口径：
    #    图片＝reference＋原下标 1；视频＝reference＋NULL；音频＝audio_track＋原下标 1。
    assert {(row["role"], row["input_index"]) for row in dependencies} == {
        ("reference", 1),
        ("reference", None),
        ("audio_track", 1),
    }, _describe(dependencies)

    # ③ 三条边的 parent 都是真资产 id（悬空边会把 None 带进来）。
    assert {row["parent_id"] for row in dependencies} == {
        rows[_IMAGE_REL],
        rows[_VIDEO_REL],
        rows[_AUDIO_REL],
    }, _describe(dependencies)

    # ④ 点名悬空边：没有任何一行的 metadata.parent_path 是 `stardust-ref:` 串。
    dangling_paths = [
        json.loads(row["metadata"]).get("parent_path")
        for row in dependencies
        if row["metadata"] and "parent_path" in json.loads(row["metadata"])
    ]
    assert not [
        path
        for path in dangling_paths
        if isinstance(path, str) and path.startswith(_STARDUST_REF_PREFIX)
    ], f"stardust-ref: 被当成资产路径写成了悬空边：{dangling_paths}"

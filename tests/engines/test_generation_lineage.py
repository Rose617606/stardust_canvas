r"""生成口血缘：产物入册后写 `asset_dependencies`（首尾帧记 `frame`）。

## 这一组测试钉住什么

`CanvasMaterializer._materialize_one` 在"入册 → 建节点 → 连画布推导边"之外，
还要为产物写依赖行：`asset_dependencies` 里出现「产物 ← 输入」的行，`parent_id`
是输入资产的 id，`input_index` 对齐输入数组下标；role 按槽位判定——
`first-last-frame` 模式下图片下标 0/1 记 `frame`，其余参考图记 `reference`。
视频与音频各走自己的桶：`video_paths` 每项写 `reference`、`input_index` 为 NULL，
桶名与桶内下标进 `metadata`；`audio_paths` 每项写 `audio_track`、下标用数组下标。
三桶同时存在时靠唯一键约束互不覆盖。URL 与画布引用 URI 解析不到本库资产 id，
不写依赖行；写失败只记日志、不抛，产物照常落画布——血缘是增强项，
不阻断主流程。

## 判据

1. 生成产物入册后，`asset_dependencies` 有「产物 ← `image_paths`」的行；
2. **首尾帧槽位（下标 0/1，`first-last-frame` 模式）role = `frame`**；
3. 其余参考图 role = `reference`；
4. `input_index` 对齐**输入 `image_paths` 的下标**（不是卡上 `referenceImageIds`
   的下标——后者会因首帧缺失而整体前移）；
5. URL 与画布引用 URI **不写**（只认能解析到资产 id 的路径）；
6. 血缘写失败**不抛**、不影响产物落画布。

## 实现要点

- 产物入册路径要调 `insert_dependency_rows` 写依赖行；
- `src/canvas/media_asset_record.py` 的 `ROLE_DEFS` 须包含 `frame` / `reference`；
  缺角色定义时 `_ensure_role_defs` 会抛 `DependencyWriteError`（折成依赖错误、
  静默不写）。

## 相关符号

- 产物入册入口：`src/engines/canvas_materializer.py` 的 `_materialize_one`
- 依赖写入：`src/canvas/media_asset_record.py` 的 `insert_dependency_rows`
- role 表：`src/canvas/vault_store/dependencies_repo.py` 的 `ASSET_ROLE_DEFS`
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from canvas.service import Canvas
from canvas.vault import Vault
from canvas.vault_store.dependencies_repo import select_upstream
from engines.canvas_materializer import CanvasMaterializer

_PROMPT_ID = "p-lineage"
_SOURCE_NODE_ID = "src-node"
_FIRST_REL = "inputs/first.png"
_TAIL_REL = "inputs/tail.png"
_REF_REL = "inputs/ref.png"
_VIDEO_REL = "inputs/clip.mp4"
_AUDIO_REL = "inputs/voice.mp3"

# 工作区里的输入文件：三张图 ＋ 一段视频 ＋ 一段音频（全部真入册）。
_INPUT_FILES = (
    (_FIRST_REL, b"\x89PNG-input"),
    (_TAIL_REL, b"\x89PNG-input"),
    (_REF_REL, b"\x89PNG-input"),
    (_VIDEO_REL, b"\x00\x00\x00\x18ftypmp42"),
    (_AUDIO_REL, b"ID3\x03\x00"),
)


def _node(node_id: str, **extra: Any) -> dict[str, Any]:
    """一份最小节点（只含建节点必需的字段）。"""
    return {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {},
        **extra,
    }


def _canvas(*nodes: dict[str, Any]) -> dict[str, Any]:
    """一份最小可用画布（`mode` 是建节点定位的必读键，缺了会在 `media_node.py` 抛）。"""
    return {"version": 1, "mode": "workflow", "nodes": list(nodes), "edges": []}


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"replace_node_id": _SOURCE_NODE_ID}
    payload.update(overrides)
    return payload


def _workspace_with_inputs(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """建工作区＋五份输入（首/尾/参考三图 ＋ 视频 ＋ 音频），全部真入册。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    rows: dict[str, str] = {}
    for relative, content in _INPUT_FILES:
        absolute = workspace / relative
        absolute.parent.mkdir(parents=True, exist_ok=True)
        absolute.write_bytes(content)
    vault = Vault(workspace)
    for relative, _content in _INPUT_FILES:
        outcome = vault.enroll_asset(str(workspace / relative))
        rows[relative] = outcome.record["id"]
    return workspace, rows


def _open_materializer(workspace: Path, rows: dict[str, str]) -> tuple[
    Vault, Canvas, CanvasMaterializer
]:
    """先开库（非空索引）→ 摆画布 → 开服务（服务建在已入册的画布上）。"""
    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(workspace / _FIRST_REL)).record
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            _canvas(_node(_SOURCE_NODE_ID, assetId=source_row["id"])), ensure_ascii=False
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    return vault, service, CanvasMaterializer(vault=vault, canvas_service=service)


def _product(workspace: Path) -> Path:
    product = workspace / "output_files" / "comfyui" / _PROMPT_ID / "abc123" / "x.png"
    product.parent.mkdir(parents=True, exist_ok=True)
    product.write_bytes(b"\x89PNG-product")
    return product


def _product_dependencies(workspace: Path, vault: Vault) -> list[dict[str, Any]]:
    """读画布上最后一个节点（产物）的入边。"""
    created = json.loads(
        (workspace / "canvas.json").read_text(encoding="utf-8")
    )["nodes"][-1]
    return select_upstream(vault._store, created["assetId"], 1)


async def test_产物入册后写image_paths血缘_首尾帧frame_参考图reference(
    tmp_path: Path,
) -> None:
    """★ 主判据：三条输入 ⇒ 三行依赖，role 与下标逐条对上。

    `parent_id` 指向输入图的资产 id，不是输入路径。
    """
    workspace, rows = _workspace_with_inputs(tmp_path)
    vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    await materializer.materialize(
        payload=_payload(
            image_paths=[_FIRST_REL, _TAIL_REL, _REF_REL],
            params={"mode": "first-last-frame"},
        ),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    created = json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))["nodes"][-1]
    product_asset_id = created["assetId"]
    dependencies = select_upstream(vault._store, product_asset_id, 1)

    actual = {
        (dependency["role"], dependency["input_index"]) for dependency in dependencies
    }
    assert ("frame", 0) in actual, f"首帧槽位没记成 frame：{actual}"
    assert ("frame", 1) in actual, f"尾帧槽位没记成 frame：{actual}"
    assert ("reference", 2) in actual, f"参考图没记成 reference：{actual}"
    # 输入方向：parent 是输入图的资产 id，不是路径
    parent_ids = {dependency["parent_id"] for dependency in dependencies}
    assert parent_ids == {rows[_FIRST_REL], rows[_TAIL_REL], rows[_REF_REL]}


async def test_URL与画布引用不写血缘(tmp_path: Path) -> None:
    """非资产路径（URL／画布引用 URI）不写依赖行：解析不到本库资产 id 的输入被跳过。

    不在本库资产表里的路径若强行写，会留下悬空边。
    """
    workspace, rows = _workspace_with_inputs(tmp_path)
    _vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    await materializer.materialize(
        payload=_payload(
            image_paths=[
                "https://example.com/remote.png",
                ".stardust/canvas-references/materialized/abc.png",
                _REF_REL,
            ],
            params={"mode": "first-last-frame"},
        ),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    created = json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))["nodes"][-1]
    dependencies = select_upstream(_vault._store, created["assetId"], 1)

    assert [(d["role"], d["input_index"]) for d in dependencies] == [("reference", 2)]


async def test_血缘写失败不抛_产物照样落画布(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """依赖写入失败只记日志，**不许**把"产物已落画布"变成失败。

    桩会抛异常；`insert_dependency_rows` 必须被调用，否则这一格没接上。
    失败只影响依赖行，落下画布的产物节点不受影响。
    """
    called: list[str] = []

    def _explode(*args: Any, **kwargs: Any) -> None:
        called.append("insert")
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "engines.canvas_materializer.insert_dependency_rows", _explode, raising=False
    )

    workspace, rows = _workspace_with_inputs(tmp_path)
    _vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    # 不抛即通过；产物节点必须在
    await materializer.materialize(
        payload=_payload(image_paths=[_REF_REL], params={"mode": "first-last-frame"}),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )
    persisted = json.loads((workspace / "canvas.json").read_text(encoding="utf-8"))
    assert len(persisted["nodes"]) == 2
    assert called == ["insert"], "实现必须调用依赖写入；没调用说明这一格还没接"


# ── 血缘扩展：video_paths ＋ audio_paths ────────────────────────────────


async def test_视频参考写reference边_带桶元数据(tmp_path: Path) -> None:
    """`video_paths` 每项 → role=reference、input_index=NULL、metadata 带桶与下标。

    Why NULL：图片的 reference 边占用 0/1，SQLite 的 UNIQUE 视 NULL 互异，
    视频边用 NULL 才不会与图片撞键；输入桶与顺序放进 metadata。
    """
    workspace, rows = _workspace_with_inputs(tmp_path)
    vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    await materializer.materialize(
        payload=_payload(video_paths=[_VIDEO_REL]),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    dependencies = _product_dependencies(workspace, vault)
    assert len(dependencies) == 1, dependencies
    dependency = dependencies[0]
    assert dependency["role"] == "reference"
    assert dependency["input_index"] is None
    assert json.loads(dependency["metadata"]) == {
        "bucket": "video_paths",
        "bucket_index": 0,
    }
    assert dependency["parent_id"] == rows[_VIDEO_REL]


async def test_音频参考写audio_track边(tmp_path: Path) -> None:
    """`audio_paths` 每项 → role=audio_track、input_index=原数组下标。"""
    workspace, rows = _workspace_with_inputs(tmp_path)
    vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    await materializer.materialize(
        payload=_payload(audio_paths=[_AUDIO_REL]),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    dependencies = _product_dependencies(workspace, vault)
    assert [(d["role"], d["input_index"]) for d in dependencies] == [
        ("audio_track", 0)
    ]
    assert dependencies[0]["parent_id"] == rows[_AUDIO_REL]


async def test_三桶混合_不撞唯一键(tmp_path: Path) -> None:
    """图片 reference 0/1/2、视频 reference NULL、音频 audio_track 0 同时存在。

    不给 `first-last-frame` 模式 ⇒ 图片全落 reference（0/1/2），
    视频那条 reference 用 NULL 与它们共存。
    """
    workspace, rows = _workspace_with_inputs(tmp_path)
    vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    await materializer.materialize(
        payload=_payload(
            image_paths=[_FIRST_REL, _TAIL_REL, _REF_REL],
            video_paths=[_VIDEO_REL],
            audio_paths=[_AUDIO_REL],
        ),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    dependencies = _product_dependencies(workspace, vault)
    actual = {(d["role"], d["input_index"]) for d in dependencies}
    assert len(dependencies) == 5, actual
    assert actual == {
        ("reference", 0),
        ("reference", 1),
        ("reference", 2),
        ("reference", None),
        ("audio_track", 0),
    }
    # 视频那条的桶元数据仍在（与图片的 reference 区分开）
    video_rows = [
        d for d in dependencies if d["role"] == "reference" and d["input_index"] is None
    ]
    assert json.loads(video_rows[0]["metadata"])["bucket"] == "video_paths"


async def test_重复materialize_幂等(tmp_path: Path) -> None:
    """同一产物跑两次：第二次不抛、边数不增（只补缺的那些）。"""
    workspace, rows = _workspace_with_inputs(tmp_path)
    vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)
    payload = _payload(
        image_paths=[_FIRST_REL, _REF_REL],
        video_paths=[_VIDEO_REL],
        audio_paths=[_AUDIO_REL],
        params={"mode": "first-last-frame"},
    )

    await materializer.materialize(
        payload=payload, prompt_id=_PROMPT_ID, outputs=[str(product)]
    )
    first_count = len(_product_dependencies(workspace, vault))
    assert first_count == 4, "首跑应有 4 条边（frame0/ref1/video NULL/audio0）"

    # 第二次不许抛（撞 UNIQUE 会折成 warn，但边数会露馅）
    await materializer.materialize(
        payload=payload, prompt_id=_PROMPT_ID, outputs=[str(product)]
    )
    second_count = len(_product_dependencies(workspace, vault))
    assert second_count == first_count, f"重复 materialize 写重了：{second_count}"


async def test_视频音频的URL与画布引用被过滤(tmp_path: Path) -> None:
    """URL／画布引用 URI 的过滤对 video_paths 与 audio_paths 同样生效。"""
    workspace, rows = _workspace_with_inputs(tmp_path)
    vault, _service, materializer = _open_materializer(workspace, rows)
    product = _product(workspace)

    await materializer.materialize(
        payload=_payload(
            video_paths=[
                "https://example.com/remote.mp4",
                ".stardust/canvas-references/materialized/abc.mp4",
                _VIDEO_REL,
            ],
            audio_paths=[
                "https://example.com/remote.mp3",
                ".stardust/canvas-references/materialized/abc.mp3",
                _AUDIO_REL,
            ],
        ),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    dependencies = _product_dependencies(workspace, vault)
    assert sorted(
        (d["role"], d["input_index"]) for d in dependencies
    ) == [("audio_track", 2), ("reference", None)]
    assert {d["parent_id"] for d in dependencies} == {
        rows[_VIDEO_REL],
        rows[_AUDIO_REL],
    }

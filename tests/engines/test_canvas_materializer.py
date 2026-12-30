r"""`CanvasMaterializer`（`src/engines/canvas_materializer.py`）——契约测试。

它接的是链上最后一跳：**产物落了盘之后，回到画布上**。

## 契约表（每一格都有用例钉住）

| 这一段 | 约定 |
|---|---|
| 四步 | 入册 → 建节点 → 连一条 `derivation` 边 → 存画布 |
| 入册 metadata | `prompt` / `model` / `description` / `time` / `source_tool` |
| 默认形状 | 新节点 ＋ 一条推导边，不是"写回源节点" |
| 边字面量 | `{id: "<source>-><target>", source, target, type: "derivation", data: {prompt, model, time}}` |
| 源节点已被删 | 不加边，节点照样落 |
| 该资产已有节点 | 复用，不重复建节点 |
| 入册被拒 | 抛错并带 reason |
| 入册口 | `Vault.enroll_asset`（不抛异常、回 `EnrollOutcome`） |
| 建节点＋落盘 | `build_media_node` ＋ `replace_canvas(source="internal")` |
| 补边 | `ensure_derivation_edges`（幂等、没加时回同一个画布引用） |

## 口径（**本测试**自己定的两条，测试钉住）

1. **路径边界**：产物回来的是 native 绝对路径（引擎 `str(Path)` 交出来的）——
   绝对路径直接用、相对路径按 `vault.workspace_dir` 解析。**转 POSIX 相对是 vault 的事**
   （`vault.py` 的 `Vault.enroll_asset` 调 `to_posix_relative`），本层不自己转一遍。
2. **一份产物一条边**：多份产物各自建自己的节点与边，互不牵连。

## 一个真网络请求都不发

假 vault ＋ 假 canvas_service（本文件里的小类）；最后一条用例用**真** `Vault` ＋
**真** `Canvas`，但全落在 `tmp_path` 里——不碰 6006 / 8188、不碰云端。
"""

from __future__ import annotations

import itertools
import json
import os
from pathlib import Path
from typing import Any

import pytest

import engines.canvas_materializer as materializer_module
from canvas.service import Canvas
from canvas.vault import EnrollOutcome, Vault
from engines.canvas_materializer import CanvasMaterializer, CanvasMaterializerError

# 产物类别 → 节点类型那条映射（`src/canvas/asset_projection.py` 的 `_MEDIA_TYPE_TO_NODE_TYPE`）在真 vault 那一侧生效；
# 假 vault 直接给行，所以本文件只按"图片"一种走。
_IMAGE_TYPE = "image"

_SOURCE_NODE_ID = "src-node"
_PROMPT_ID = "p-1a2b3c"

# 入册 metadata 的**五格字面量**。
# ★ 故意写字面量、不 import 实现里的常量：拿被测对象当考官，写错时两边一起错。
_EXPECTED_MODEL = "ComfyUI"
_EXPECTED_DESCRIPTION = "ComfyUI workflow output"
_EXPECTED_SOURCE_TOOL = "comfyui"


# ── 假件 ────────────────────────────────────────────────────────────────


class _Recorder:
    """一条流水账：谁在什么时候被调了（四步顺序靠它咬）。"""

    def __init__(self) -> None:
        self.events: list[str] = []

    def note(self, name: str) -> None:
        self.events.append(name)


class _FakeVault:
    """假 vault：记下**被怎么调的**，回一行照真库形状拼的行（`src/canvas/vault.py` 的 `Vault._enroll`）。

    ★ 照真库的三处承重细节：

    - 行的 `path` 是 **POSIX 相对工作区**（真库在 `src/canvas/vault.py` 的 `Vault._enroll` 用
      `to_posix_relative` 算，查重的键也是它）；
    - 契约是"**失败不抛**、回 `EnrollOutcome`"（`src/canvas/vault.py` 的 `Vault.enroll_asset`）；
    - **一份产物一行、id 各不相同**（真库的 `id` 是新造的，`src/canvas/vault.py` 的 `Vault._enroll`）——
      同一个 id 会让第二份产物误判成"这个资产画布上已经有节点了"。

    `row=None` 那一格是给"行里没有可用 id"这条用例摆的（真库理论上不会回这种行，
    但调用方的防御要在）。
    """

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        row: dict[str, Any] | None = None,
        reject_reason: str | None = None,
        recorder: _Recorder | None = None,
    ) -> None:
        self.workspace_dir = workspace_dir
        self.row = row
        self.reject_reason = reject_reason
        self.recorder = recorder
        self.calls: list[dict[str, Any]] = []

    def enroll_asset(
        self, abs_path: Any, *, name: Any = None, metadata: Any = None
    ) -> EnrollOutcome:
        self.calls.append({"abs_path": abs_path, "name": name, "metadata": metadata})
        if self.recorder is not None:
            self.recorder.note("enroll")
        if self.reject_reason is not None:
            return EnrollOutcome.rejected(self.reject_reason)
        if self.row is not None:
            return EnrollOutcome.enrolled(self.row, inserted=True)
        relative = os.path.relpath(abs_path, str(self.workspace_dir)).replace(os.sep, "/")
        return EnrollOutcome.enrolled(
            {
                "id": f"asset-{len(self.calls)}",
                "path": relative,
                "type": _IMAGE_TYPE,
                "name": os.path.basename(abs_path),
                "metadata": dict(metadata or {}),
            },
            inserted=True,
        )


class _FakeCanvasService:
    """假 Canvas：`get_canvas` 回当前那份（写成功后就换成新的那份）。

    Why 写成功要换：真服务落盘后会刷缓存，下一次 `get_canvas` 读到的就是**新**画布
    ——多份产物那条用例（第二份要看见第一份建的节点）靠的就是这一格。
    """

    def __init__(self, canvas: dict[str, Any], *, recorder: _Recorder | None = None) -> None:
        self.canvas = canvas
        self.recorder = recorder
        self.reads = 0
        self.writes: list[dict[str, Any]] = []

    async def get_canvas(self) -> dict[str, Any]:
        self.reads += 1
        if self.recorder is not None:
            self.recorder.note("get_canvas")
        return self.canvas

    async def replace_canvas(self, *, canvas: Any, source: Any) -> Any:
        self.writes.append({"canvas": canvas, "source": source})
        if self.recorder is not None:
            self.recorder.note("replace_canvas")
        self.canvas = canvas
        return None


def _canvas(*nodes: dict[str, Any], edges: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """一份最小可用的画布（形状照 `models.py` 的 `CanvasFile`）。"""
    return {
        "version": 1,
        "mode": "workflow",
        "nodes": list(nodes),
        "edges": list(edges or []),
    }


def _node(node_id: str, **overrides: Any) -> dict[str, Any]:
    node: dict[str, Any] = {
        "id": node_id,
        "type": "image",
        "positions": {"workflow": {"x": 0, "y": 0}},
        "data": {},
    }
    node.update(overrides)
    return node


def _materializer(
    tmp_path: Path,
    *,
    canvas: dict[str, Any] | None = None,
    vault: Any = None,
    recorder: _Recorder | None = None,
) -> tuple[CanvasMaterializer, _FakeVault, _FakeCanvasService]:
    fake_vault = _FakeVault(tmp_path, recorder=recorder) if vault is None else vault
    service = _FakeCanvasService(canvas if canvas is not None else _canvas(), recorder=recorder)
    return (
        CanvasMaterializer(vault=fake_vault, canvas_service=service),
        fake_vault,
        service,
    )


def _output_path(tmp_path: Path, filename: str = "x.png") -> Path:
    """一份落在工作区里的产物（形状照引擎落点模板 `src/engines/comfyui_engine.py` 的 `_load_injected_workflow`）。"""
    return tmp_path / "comfyui-output" / "output_files" / "comfyui" / _PROMPT_ID / "abc123" / filename


def _payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"replace_node_id": _SOURCE_NODE_ID}
    payload.update(overrides)
    return payload


# ── 1. 空表：一步都不做 ─────────────────────────────────────────────────


async def test_空产物表_一步都不做(tmp_path: Path) -> None:
    """没有产物就没有这一跳（循环体一次都不进）。

    改坏了怎么红：在循环外先去 `get_canvas` 或先入册 ⇒ 本用例红（空跑也动了库）。
    """
    materializer, vault, service = _materializer(tmp_path)

    assert await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[]
    ) is None

    assert vault.calls == []
    assert service.reads == 0
    assert service.writes == []


# ── 2. 正常一条：四步顺序与三件产物 ─────────────────────────────────────


async def test_四步顺序_入册_建节点_连边_存画布(tmp_path: Path) -> None:
    """顺序是承重的（四步：入册、建节点、连边、落盘）：**先入册、再读画布、再落盘**。

    改坏了怎么红：把入册挪到落盘之后 ⇒ 本用例红（顺序对了才谈得上"产物行的 id
    能进节点"）。
    """
    recorder = _Recorder()
    materializer, vault, service = _materializer(tmp_path, recorder=recorder)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    assert recorder.events == ["enroll", "get_canvas", "replace_canvas"]
    assert len(vault.calls) == 1
    assert len(service.writes) == 1
    # 内部写者那一格：由画布服务自己保存，不是渲染端保存。
    assert service.writes[0]["source"] == "internal"


class _ChangeOriginAwareCanvasService(_FakeCanvasService):
    """生产写口的形状（P-387）：`replace_canvas` 多收一个 `change_origin`。

    Why 不能直接用 `_FakeCanvasService`：那个是旧口（只收 canvas/source），
    `_accepts_change_origin` 会按鸭子类型退回"不传"——那就测不到**本测试**的接线。
    """

    async def replace_canvas(
        self, *, canvas: Any, source: Any, change_origin: Any = None
    ) -> Any:
        self.writes.append(
            {"canvas": canvas, "source": source, "change_origin": change_origin}
        )
        self.canvas = canvas
        return None


async def test_P387_落盘声明来路为生成(tmp_path: Path) -> None:
    """★ P-387：**本测试**是**生成链**的落卡点 ⇒ 写入必须声明 `change_origin="generation"`。

    改坏了怎么红：删掉 `_persist` 里那一格 ⇒ 写口收到的是默认 `user`，前端把真生成
    当用户操作 ⇒ UX-14 **静默失效**（从此不闪）。这一格只在**本测试**的接线上咬得住——
    服务那一层的用例直传实参，看不见"谁传的"。
    """
    fake_vault = _FakeVault(tmp_path)
    service = _ChangeOriginAwareCanvasService(_canvas())
    materializer = CanvasMaterializer(vault=fake_vault, canvas_service=service)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    assert len(service.writes) == 1
    assert service.writes[0]["change_origin"] == "generation"


async def test_入册的入参字面量(tmp_path: Path) -> None:
    """入册行对象的字段，以及本层能对上的三样。

    行对象的字段：`path` / `type` / `name` / `prompt` / `model` / `description` /
    `time` / `source_tool`；本层能对上的是 `path` / `name` / `metadata` 三样。

    ★ `prompt` 那一格**是空串**，不是"漏了提示词"：提示词在**源节点**上，
    产物行留空是既定行为。
    ★ `type: output.kind` 这一格本层入册口不吃（行的 `type` 由 vault 按 mime 判，
    `vault.py`）——如实**写明**，见模块 docstring。
    """
    path = _output_path(tmp_path)
    materializer, vault, _ = _materializer(tmp_path)

    await materializer.materialize(payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(path)])

    call = vault.calls[0]
    assert call["abs_path"] == str(path)
    assert call["name"] == "x.png"
    metadata = call["metadata"]
    assert metadata["prompt"] == ""
    assert metadata["model"] == _EXPECTED_MODEL
    assert metadata["description"] == _EXPECTED_DESCRIPTION
    assert metadata["source_tool"] == _EXPECTED_SOURCE_TOOL
    # `time: (new Date()).toISOString()` —— ISO 形状（`src/canvas/media_node.py` 的 `_now_iso` 同款）
    assert metadata["time"].endswith("Z")
    assert "T" in metadata["time"]


def _generation_card(node_id: str) -> dict[str, Any]:
    """一张**已经有旧图**的生成卡（E96-Ⅴ-8 的源卡形状）。

    `data` 里刻意混着两类键：
    - **生成身份**（`model_id` / `prompt` / `params` / `backend` / `aspectRatio` /
      参考 id）——物化后必须还在；
    - **旧资产投影**（`name` / `path` / `description` / `model`）与**执行痕迹**
      （`status` / `errorMessage`）——物化后必须被新资产的投影取代／清掉。
    """
    return _node(
        node_id,
        assetId="old-asset",
        positions={"workflow": {"x": 120, "y": 340}},
        size={"width": 350, "height": 350},
        data={
            "model_id": "flux3_klein_t2i",
            "prompt": "旧提示词",
            "params": {"order": "old"},
            "backend": "comfyui",
            "aspectRatio": "1:1",
            "referenceImageIds": ["ref-old"],
            "name": "old.png",
            "path": "old/old.png",
            "description": "old description",
            "model": "old-model",
            "status": "succeeded",
            "errorMessage": "旧错",
        },
    )


async def test_单结果照资产行投影写回源卡(tmp_path: Path) -> None:
    """★ E96-Ⅴ-8：一次出一个结果 ⇒ **回原卡**（同 id），不再新建节点与派生边。

    ### 两件最容易被"复用旧写法"骗过去的事

    1. **`data` 是替换、不是叠加**：旧卡的 `name` / `path` / `description` / `model`
       必须被**新资产行**的投影取代。若直接复用 `_generation_fill_data` 的
       "保留全部非痕迹键"，`extra_data` 会覆盖 `build_asset_node_data` 的同名键
       （`src/canvas/asset_projection.py` 的 `build_asset_node_data`）⇒ 新 `assetId` 配旧 `path`，卡继续指向旧图。
    2. **新资产没有宽高时 `size` 要保住**：`fill_placeholder_node` 在
       `compute_node_size` 回 `None` 时**删掉** `size` 键（`src/canvas/media_node.py` 的 `fill_placeholder_node`），
       卡会塌。本用例的假资产行没有 `width`/`height`，所以必须走
       `size_override=原节点 size`。

    改坏了怎么红：任何一处仍是"新建节点" ⇒ 节点数变 2；走了旧数据保留 ⇒ `path`
    仍是 `old/old.png`；漏 `size_override` ⇒ `size` 键消失。
    """
    canvas = _canvas(_generation_card(_SOURCE_NODE_ID))
    materializer, _, service = _materializer(tmp_path, canvas=canvas)
    path = _output_path(tmp_path)

    await materializer.materialize(payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(path)])

    persisted = service.writes[0]["canvas"]
    assert len(persisted["nodes"]) == 1
    refilled = persisted["nodes"][0]
    assert refilled["id"] == _SOURCE_NODE_ID
    assert refilled["assetId"] == "asset-1"
    assert refilled["type"] == _IMAGE_TYPE
    # 原位置与原尺寸保留（源卡是用户摆好的那张，不许动）
    assert refilled["positions"] == {"workflow": {"x": 120, "y": 340}}
    assert refilled["size"] == {"width": 350, "height": 350}
    # data 是**新资产行**的投影：name/path 指向新资产，不是旧 path
    assert refilled["data"]["name"] == "x.png"
    new_path = os.path.relpath(path, str(tmp_path)).replace(os.sep, "/")
    assert refilled["data"]["path"] == new_path
    assert refilled["data"]["path"] != "old/old.png"
    assert refilled["data"]["description"] == _EXPECTED_DESCRIPTION
    assert refilled["data"]["model"] == _EXPECTED_MODEL
    # 生成身份那几格照旧（下次点生成还要靠它们）
    assert refilled["data"]["model_id"] == "flux3_klein_t2i"
    assert refilled["data"]["prompt"] == "旧提示词"
    assert refilled["data"]["params"] == {"order": "old"}
    assert refilled["data"]["backend"] == "comfyui"
    assert refilled["data"]["aspectRatio"] == "1:1"
    assert refilled["data"]["referenceImageIds"] == ["ref-old"]
    # 执行痕迹清掉
    assert "status" not in refilled["data"]
    assert "errorMessage" not in refilled["data"]
    # 回原卡不再产边
    assert persisted["edges"] == []


async def test_单结果回原卡_保留卡上直选参考落点(tmp_path: Path) -> None:
    """E96-Ⅴ-10：卡上直选的参考源（`data.image_paths`）是**生成输入**，回填后必须还在。

    现场（用户报「全能参考无参考源」）：上传视频卡切到 h3_r2v、在「参考图 1/2/3」
    选好三张图再点生成。产物回原卡之后，`image_paths` 若被当成旧资产投影丢掉，
    卡上三个槽会变回「未选」——用户就看不到自己给的参考源了；而执行器仍按
    `referenceImageIds` 用着那三张图（看不见、也改不掉）。

    改坏了怎么红：从 `GENERATION_IDENTITY_DATA_KEYS` 拿掉 `image_paths` ⇒
    回填后该键消失，本用例红。
    """
    source = _generation_card(_SOURCE_NODE_ID)
    source["data"]["image_paths"] = ["refs/a.png", "refs/b.png", "refs/c.png"]
    canvas = _canvas(source)
    materializer, _, service = _materializer(tmp_path, canvas=canvas)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    refilled = service.writes[0]["canvas"]["nodes"][0]
    assert refilled["data"]["image_paths"] == [
        "refs/a.png",
        "refs/b.png",
        "refs/c.png",
    ]
    # 产物路径仍是新资产的投影，不是参考图路径（两个键互不串位）。
    assert refilled["data"]["path"] != "refs/a.png"


async def test_单结果_新资产有宽高时按新资产算尺寸(tmp_path: Path) -> None:
    """回原卡时 `size` 三级取值的中间那一级：新资产量得到尺寸 ⇒ **按新资产算**。

    与上一条合起来才是完整判据：只测"保住原尺寸"会让 `size_override` 变成无条件
    覆盖（新产物是竖图也**用**旧方卡）；只测"按新资产算"会漏掉量不到尺寸那一格
    （卡被 `fill_placeholder_node` 删掉 `size` 而塌掉）。
    """
    row = {
        "id": "asset-1",
        "path": "output_files/product.png",
        "type": _IMAGE_TYPE,
        "name": "product.png",
        # 1024×768 → 长边贴 350、短边 262.5 按 JS `Math.round` 进到 263
        # （`node_size.compute_node_size`）。
        "metadata": {"width": 1024, "height": 768},
    }
    vault = _FakeVault(tmp_path, row=row)
    canvas = _canvas(_generation_card(_SOURCE_NODE_ID))
    materializer, _, service = _materializer(tmp_path, canvas=canvas, vault=vault)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    persisted = service.writes[0]["canvas"]
    assert persisted["nodes"][0]["size"] == {"width": 350, "height": 263}


async def test_多结果才新建节点与派生边(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """E96-Ⅴ-8 的另一半：**一次出多个结果仍落新卡**（将来 ×N 的形状）。

    边字面量：`{id: "<source>-><target>", source, target, type, data}`，
    `data = {prompt, model, time}`。两份产物 ⇒ 两个新节点、各一条派生边；
    源卡一个字节都不动（不参与回填）。

    ★ `time` 与资产行上的 `time` 是**同一个**值——改坏了怎么红：两次各取一次时钟
    ⇒ 本用例红。

    ★ 时钟换成**一格一跳的假表**（`monkeypatch` 打在模块那一格 `_now_iso` 上）：
    真时钟只到毫秒，两次取钟很可能落在同一毫秒里、把"取了两次"这个错**照绿**
    （首轮突变**跑出来**：这条用例漏咬、靠真件那条大红）。假表让"取了几次"变成确定的**次数**。
    """
    ticks = itertools.count(1)
    monkeypatch.setattr(
        materializer_module,
        "_now_iso",
        lambda: f"2026-01-01T00:00:0{next(ticks)}.000Z",
    )
    source = _generation_card(_SOURCE_NODE_ID)
    canvas = _canvas(source)
    materializer, vault, service = _materializer(tmp_path, canvas=canvas)

    await materializer.materialize(
        payload=_payload(),
        prompt_id=_PROMPT_ID,
        outputs=[str(_output_path(tmp_path, "a.png")), str(_output_path(tmp_path, "b.png"))],
    )

    persisted = service.writes[-1]["canvas"]
    assert len(persisted["nodes"]) == 3
    # 源卡**保持不动**（多结果路径不碰它）
    assert persisted["nodes"][0] == source
    created_ids = [node["id"] for node in persisted["nodes"][1:]]
    assert len(set(created_ids)) == 2
    assert len(persisted["edges"]) == 2
    assert {edge["id"] for edge in persisted["edges"]} == {
        f"{_SOURCE_NODE_ID}->{created_id}" for created_id in created_ids
    }
    for edge, vault_call in zip(persisted["edges"], vault.calls, strict=True):
        assert edge["source"] == _SOURCE_NODE_ID
        assert edge["target"] in created_ids
        assert edge["type"] == "derivation"
        assert edge["data"]["prompt"] == ""
        assert edge["data"]["model"] == _EXPECTED_MODEL
        assert edge["data"]["time"] == vault_call["metadata"]["time"]
    assert [edge["data"]["time"] for edge in persisted["edges"]] == [
        "2026-01-01T00:00:01.000Z",
        "2026-01-01T00:00:02.000Z",
    ]


# ── 3. 源节点缺席的两种 ────────────────────────────────────────────────


async def test_源节点不在画布上_不连边而节点照样落(tmp_path: Path) -> None:
    """源节点不在画布上（`canvas.nodes.some(n => n.id === asset.sourceNodeId)`
    不成立）⇒ **一条边都不加**，节点仍然作为独立节点落画布。

    改坏了怎么红：硬连一条指向不存在节点的边 ⇒ 本用例红（悬空边会让整份画布存不回去）。

    ★ 画布上**留着别的节点**（"源节点被删了、别的还在"才是真现场）：这样"不连边"
    不是靠"画布是空的"侥幸成立。
    """
    materializer, _, service = _materializer(tmp_path, canvas=_canvas(_node("other-node")))

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    persisted = service.writes[0]["canvas"]
    assert len(persisted["nodes"]) == 2
    assert persisted["edges"] == []


@pytest.mark.parametrize("payload", [{}, {"replace_node_id": ""}, {"replace_node_id": None}])
async def test_载荷没给源节点_同样不连边(tmp_path: Path, payload: dict[str, Any]) -> None:
    """载荷那一格缺席 / 空串 / 显式 null（画布的空串等于"没给"，`src/canvas/media_node.py` 的 `build_media_node` 的 `is_truthy` 判据）⇒
    当"没有源节点"办——与源节点被删那一格**同一种处置**，节点照样落。
    """
    materializer, _, service = _materializer(tmp_path, canvas=_canvas(_node(_SOURCE_NODE_ID)))

    await materializer.materialize(
        payload=payload, prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    persisted = service.writes[0]["canvas"]
    # 源节点还在画布上，只是这一跳**不认它**：新节点照落（源节点 + 新节点 = 2）
    assert len(persisted["nodes"]) == 2
    assert persisted["edges"] == []


async def test_载荷不是对象_当没有源节点办(tmp_path: Path) -> None:
    """防御性（工程规范底线第 6 条）：载荷不是对象时**不炸**，按"没有源节点"走
    ——产物已经落盘了，这一格不该把一次成功的生成拖垮。
    """
    materializer, _, service = _materializer(tmp_path, canvas=_canvas(_node(_SOURCE_NODE_ID)))

    await materializer.materialize(
        payload=None, prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]  # type: ignore[arg-type]
    )

    persisted = service.writes[0]["canvas"]
    assert len(persisted["nodes"]) == 2
    assert persisted["edges"] == []


# ── 4. 该资产已有节点：复用，不重建 ─────────────────────────────────────


async def test_资产已有节点_复用并只补边(tmp_path: Path) -> None:
    """已有节点复用已有 id ⇒ **不重复建节点**，但那条链接还要。

    改坏了怎么红：不看 `primary_node_id` 一律建新节点 ⇒ 节点数变 2，本用例红。
    """
    existing = _node("existing-node", assetId="asset-1")
    canvas = _canvas(_node(_SOURCE_NODE_ID), existing)
    materializer, _, service = _materializer(tmp_path, canvas=canvas)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    persisted = service.writes[0]["canvas"]
    assert len(persisted["nodes"]) == 2
    assert len(persisted["edges"]) == 1
    edge = persisted["edges"][0]
    assert edge["source"] == _SOURCE_NODE_ID
    assert edge["target"] == "existing-node"


async def test_资产已有节点且边已存在_不落盘(tmp_path: Path) -> None:
    """幂等：那一对端点上的边已经在画布上 ⇒ **一个字节都不写**。

    判据是 `ensure_derivation_edges` 的"没加任何边时**不动任何一格**、回同一个画布对象"
    （`src/canvas/media_node.py` 的 `add_derivation_edges` 的 Why）——改坏了怎么红：无条件 `replace_canvas`
    ⇒ 本用例红（每次重跑都多一次落盘，还会把画布指纹刷掉）。
    """
    target = "existing-node"
    canvas = _canvas(
        _node(_SOURCE_NODE_ID),
        _node(target, assetId="asset-1"),
        edges=[
            {
                "id": f"{_SOURCE_NODE_ID}->{target}",
                "source": _SOURCE_NODE_ID,
                "target": target,
                "type": "derivation",
                "data": {"time": "2020-01-01T00:00:00.000Z"},
            }
        ],
    )
    materializer, _, service = _materializer(tmp_path, canvas=canvas)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
    )

    assert service.reads == 1
    assert service.writes == []


# ── 5. 失败：入册被拒 / 行不可用 ────────────────────────────────────────


async def test_入册被拒_抛错并带出来自库的原因(tmp_path: Path) -> None:
    """入册被拒的文案是 `failed to enroll <path>: <reason>`。

    ★ 入册失败**不静默**、也不"当没发生过"：调用方（引擎）据此把这件判成失败。
    改坏了怎么红：把 rejected 当成功往下走 ⇒ 节点拿着一个不存在的 assetId 落画布。
    """
    vault = _FakeVault(tmp_path, reject_reason="outside-workspace")
    materializer, _, service = _materializer(tmp_path, vault=vault)

    with pytest.raises(CanvasMaterializerError) as error:
        await materializer.materialize(
            payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
        )

    assert "outside-workspace" in str(error.value)
    # 入册都没成，画布那一侧一个字节都不许动
    assert service.reads == 0
    assert service.writes == []


@pytest.mark.parametrize("row", [{}, {"path": "x.png"}, {"id": ""}])
async def test_行里没有可用id_抛错(tmp_path: Path, row: dict[str, Any]) -> None:
    """行上没有可用 id ⇒ 建出来的节点会带一个空 assetId（节点指不回资产）。

    这是"库给了不成形状的东西"那一格——**不许硬着头皮往下走**（禁止静默失败）。

    ★ 三格走的是**两道不同的闸**：`{}` 在"整条记录是假值"那一格就被挡下，另两格
    （缺 `id` / `id` 是空串）是**非空**的行、要走到"id 不成形状"那一格才被挡。
    两道闸各自都要有格子在，否则拆掉一道测试不会红。
    """
    vault = _FakeVault(tmp_path, row=row)
    materializer, _, service = _materializer(tmp_path, vault=vault)

    with pytest.raises(CanvasMaterializerError):
        await materializer.materialize(
            payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(_output_path(tmp_path))]
        )

    assert service.writes == []


# ── 6. 路径边界 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("native", [True, False])
async def test_路径边界_绝对照用_相对按工作区根解析(tmp_path: Path, native: bool) -> None:
    """引擎交出来的是本机原生绝对路径；相对路径按 `vault.workspace_dir` 解析。
    **转 POSIX 相对是 vault 的事**（`Vault.enroll_asset` 调 `to_posix_relative`），
    本层不自己转。
    """
    file = _output_path(tmp_path)
    given = (
        str(file)
        if native
        # 混着写（POSIX 风格的分隔符 + 相对路径）：引擎交出来的是本机口径，
        # 但这一格的口子要能吃下画布/前端那边可能给的 POSIX 风格相对路径。
        else "comfyui-output/output_files/comfyui/" + _PROMPT_ID + "/abc123/x.png"
    )
    materializer, vault, _ = _materializer(tmp_path)

    await materializer.materialize(payload=_payload(), prompt_id=_PROMPT_ID, outputs=[given])

    assert vault.calls[0]["abs_path"] == str(file)


# ── 7. 多份产物 ─────────────────────────────────────────────────────────


async def test_多份产物_各建各的节点与边(tmp_path: Path) -> None:
    """一份产物一条边（每一份都有自己的入册记录与自己的节点）。

    第二份读到的画布必须**已经含第一份建的节点**（真服务落盘后刷缓存是同一形状）
    ——改坏了怎么红：把画布读一次之后复用到底 ⇒ 第二个节点会把第一个覆盖掉。
    """
    canvas = _canvas(_node(_SOURCE_NODE_ID))
    materializer, vault, service = _materializer(tmp_path, canvas=canvas)
    first = _output_path(tmp_path, "a.png")
    second = _output_path(tmp_path, "b.png")

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(first), str(second)]
    )

    assert [call["abs_path"] for call in vault.calls] == [str(first), str(second)]
    assert service.reads == 2
    assert len(service.writes) == 2
    final = service.writes[-1]["canvas"]
    assert len(final["nodes"]) == 3
    assert len(final["edges"]) == 2
    assert {edge["source"] for edge in final["edges"]} == {_SOURCE_NODE_ID}


# ── 8. 接上真件：链真的通了 ─────────────────────────────────────────────


async def test_接上真vault真画布_一份产物落成一节点一边一行(tmp_path: Path) -> None:
    """★ **本测试**存在的理由：**真 `Vault` ＋ 真 `Canvas` 能跑通这一跳**。

    三样一起验：磁盘上的画布多了"新节点 ＋ 一条推导边"、资产库里多了一行
    （`path` 是 POSIX 相对）、**产物文件本体没被复制**。

    ## 真件咬出来的三处现场（不是随意摆的，都是跑出来的）

    1. **画布与资产库同一个根**：`canvas.json` 落在工作区里 ⇒ 服务的 `workspace_dir`
       （= 画布文件的父目录）与 vault 的 `workspace_dir` 是同一个。分开摆会撞上
       `historical-index-missing`（`vault_store/recovery.py` 的同类判据：画布有资产
       来历、索引文件却不在 ⇒ 拒绝开库）。
    2. **先开 vault、再开服务**：vault 一开就建出非空的 `.stardust/index.sqlite`，
       `preflight_index_files` 才放行（`recovery.py` 那一支是"索引在、非空
       ⇒ 直接过"）。反过来（先服务后库）冷加载当场抛。
    3. **源节点必须带 `assetId`**：不带的话冷加载的 **node-id 迁移**会把它的 id 换成
       新 uuid、把老 id 降级成 `assetId`（`cold_load.py` 的
       `NODE_ID_MIGRATION_REASON` 与 `node_needs_migration`）——边就指向了一个
       不存在的节点、被整条丢掉。所以这里**真入册一份源素材**、拿它的真 id 当
       `assetId`（生产里源节点本就都是资产节点）。

    ## 盘上那两处"少了的键"是**共用裁剪表的行为**，不是漏写

    - 新节点的 `data` 盘上只有 `name` / `path`：`description` / `model` 属
      `ASSET_PROJECTED_DATA_KEYS`，有 `assetId` 的节点落盘时被剥掉，权威在资产行
      （`constants.py`、`prune.py` 的 `_prune_node_data`）。
    - 边上只有 `time`：`prompt` / `model` 是"当次生成的血缘快照"，
      `EDGE_DATA_KEEP_KEYS = ("time",)`（`constants.py`）——**本测试**在内存里写足三格，
      落盘由裁剪定形。两条都用断言钉住。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    # 源素材（跨目录，好让"没复制产物"那条断言看得出"多没多出 png"）
    source = workspace / "inputs" / "source.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x89PNG-source")
    product = workspace / "output_files" / "comfyui" / _PROMPT_ID / "abc123" / "x.png"
    product.parent.mkdir(parents=True)
    product.write_bytes(b"\x89PNG-fake-bytes")

    # ② 先开库（建出非空索引）——再摆画布、再开服务
    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(source)).record
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            _canvas(_node(_SOURCE_NODE_ID, assetId=source_row["id"])), ensure_ascii=False
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    materializer = CanvasMaterializer(vault=vault, canvas_service=service)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(product)]
    )

    persisted = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert len(persisted["nodes"]) == 2
    assert persisted["nodes"][0]["id"] == _SOURCE_NODE_ID  # 源节点没被改名、没被动过
    created = persisted["nodes"][1]
    asset_id = created["assetId"]
    assert isinstance(asset_id, str) and asset_id != source_row["id"]
    assert created["type"] == _IMAGE_TYPE
    assert set(created["data"]) == {"name", "path"}  # 见 docstring：投影键落盘即剥
    assert created["data"]["path"] == f"output_files/comfyui/{_PROMPT_ID}/abc123/x.png"
    assert len(persisted["edges"]) == 1
    edge = persisted["edges"][0]
    assert edge["id"] == f"{_SOURCE_NODE_ID}->{created['id']}"
    assert edge["type"] == "derivation"
    assert edge["source"] == _SOURCE_NODE_ID
    assert edge["target"] == created["id"]
    assert set(edge["data"]) == {"time"}  # 见 docstring：prompt/model 落盘即剥
    assert edge["data"]["time"].endswith("Z")

    row = vault.get(asset_id)
    assert row is not None
    assert row["path"] == f"output_files/comfyui/{_PROMPT_ID}/abc123/x.png"
    assert row["metadata"]["source_tool"] == _EXPECTED_SOURCE_TOOL
    assert row["metadata"]["time"] == edge["data"]["time"]  # 同一枚时钟只取一次
    # 文件本体**不复制**（只 append 一行 + 一个节点）——工作区里的 png 还是那两张
    assert sorted(p.relative_to(workspace).as_posix() for p in workspace.rglob("*.png")) == [
        "inputs/source.png",
        f"output_files/comfyui/{_PROMPT_ID}/abc123/x.png",
    ]


async def test_非媒体产物_照同一条四步_落成file节点(tmp_path: Path) -> None:
    """★ 「非媒体产物」的处置口径（任务 5 的约定）：**按同一条四步走**，
    不给它另开一条"跳过"的路。

    ## 为什么是"建 file 节点"而不是"跳过并留痕"

    1. **只有一条路**：五组产物一视同仁，组名只决定 `kind`（`files → file`）；
       入册与建节点两处**都不看产物类别**。跳过会在画布上少一个本会有的节点。
    2. **本仓这一层本来就认 `file`**：`asset_projection.py` 认不出的类型落 `file`
       节点而不是抛（认不出来的东西当"一个不认识的文件"，比当成一张图片诚实）。
       跳过等于替用户丢掉一份他真拿到手的产物。
    3. 类型分岔只有一处、已**记录**：入册行的 `type` 由 vault 按 mime ＋ 扩展名判
       （`vault.py`、`detect_file_type`），组名映射则是（`files → file`）——
       `.zip` / `.glb` 这类两边同为 `file`，`text/plain` 那类**本仓**会判成 `text`
       （比组名映射更细），不改变"走四步"这条口径。

    ## 钉法

    真 `Vault` ＋ 真 `Canvas`（同 `test_接上真vault真画布…` 那套现场约束），
    产物换成 `.zip` ⇒ 画布上多一个 `type == "file"` 的节点 ＋ 一条推导边、库里多一行。
    改坏了怎么红：让 `materialize` 按扩展名/类别把非媒体产物 `continue` 掉 ⇒ 本条红。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    source = workspace / "inputs" / "source.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x89PNG-source")
    product = (
        workspace / "output_files" / "comfyui" / _PROMPT_ID / "abc123" / "model.zip"
    )
    product.parent.mkdir(parents=True)
    product.write_bytes(b"PK\x03\x04-fake-zip-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(source)).record
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            _canvas(_node(_SOURCE_NODE_ID, assetId=source_row["id"])), ensure_ascii=False
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    materializer = CanvasMaterializer(vault=vault, canvas_service=service)

    await materializer.materialize(
        payload=_payload(), prompt_id=_PROMPT_ID, outputs=[str(product)]
    )

    persisted = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert len(persisted["nodes"]) == 2
    created = persisted["nodes"][1]
    assert created["type"] == "file"
    assert created["data"]["path"] == (
        f"output_files/comfyui/{_PROMPT_ID}/abc123/model.zip"
    )
    assert len(persisted["edges"]) == 1
    assert persisted["edges"][0]["target"] == created["id"]

    row = vault.get(created["assetId"])
    assert row is not None
    assert row["type"] == "file"
    assert row["path"] == f"output_files/comfyui/{_PROMPT_ID}/abc123/model.zip"


# ── 8. 血缘失败：只告警，物化照常完成 ─────────────────────────────────


async def _real_materializer(
    tmp_path: Path,
) -> tuple[CanvasMaterializer, Path, Path]:
    """真 Vault ＋ 真 Canvas 的最小现场（按本文件真件用例的约束摆放）。

    返回 (materializer, canvas_path, product)；源素材真入册，源节点带真 assetId，
    避免冷加载时 node-id 迁移把边打断。
    """
    workspace = tmp_path / "ws"
    workspace.mkdir()
    source = workspace / "inputs" / "source.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"\x89PNG-source")
    product = (
        workspace / "output_files" / "comfyui" / _PROMPT_ID / "abc123" / "x.png"
    )
    product.parent.mkdir(parents=True)
    product.write_bytes(b"\x89PNG-fake-bytes")

    vault = Vault(workspace)
    source_row = vault.enroll_asset(str(source)).record
    canvas_path = workspace / "canvas.json"
    canvas_path.write_text(
        json.dumps(
            _canvas(_node(_SOURCE_NODE_ID, assetId=source_row["id"])),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    service = Canvas(canvas_path)
    return CanvasMaterializer(vault=vault, canvas_service=service), canvas_path, product


async def test_血缘写入失败_只告警_物化照常完成(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """血缘是账，产物落画布是主事：写依赖炸了也不许把一次成功的生成拖垮。"""
    materializer, canvas_path, product = await _real_materializer(tmp_path)

    def failing_insert(**_: Any) -> None:
        raise RuntimeError("lineage store unavailable")

    monkeypatch.setattr(
        materializer_module, "insert_dependency_rows", failing_insert
    )
    caplog.set_level("WARNING", logger="engines.canvas_materializer")

    await materializer.materialize(
        payload=_payload(image_paths=["refs/a.png"]),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    persisted = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert len(persisted["nodes"]) == 2
    assert len(persisted["edges"]) == 1
    assert any(
        record.levelname == "WARNING" and "[lineage]" in record.getMessage()
        for record in caplog.records
    )


async def test_血缘查账失败_只告警_物化照常完成(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """查已有依赖失败时按"还没写过"处理：告警后照常往下走，不阻断物化。"""
    materializer, canvas_path, product = await _real_materializer(tmp_path)

    def failing_select(*_: Any, **__: Any) -> list[Any]:
        raise RuntimeError("lineage read unavailable")

    monkeypatch.setattr(materializer_module, "select_inputs", failing_select)
    caplog.set_level("WARNING", logger="engines.canvas_materializer")

    await materializer.materialize(
        payload=_payload(image_paths=["refs/a.png"]),
        prompt_id=_PROMPT_ID,
        outputs=[str(product)],
    )

    persisted = json.loads(canvas_path.read_text(encoding="utf-8"))
    assert len(persisted["nodes"]) == 2
    assert len(persisted["edges"]) == 1
    assert any(
        record.levelname == "WARNING" and "[lineage]" in record.getMessage()
        for record in caplog.records
    )

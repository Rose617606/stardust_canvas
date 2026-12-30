r"""P-405：`generate_image` / `generate_video` 接受**本地工作流 id**（`vendor="local"`）。

## 本单钉的三件事

1. **schema**：`vendor="local"` 与任意非空 `model_id` 过得了入参校验；云 id 的接受面
   一点不变（未知 id 的处置交给 `library.load` 已有的闸，不在这里另造一道）。
2. **提交体**：local 只把**货单认识的键**放进 `params`；云端专有旋钮（`quality` /
   `background` / `stylize` / `mode` / `resolution` …）记 warning 后丢弃，不静默。
   `aspect_ratio` 由云端短串（`16:9`）映射成工作流节点认的整串（`16:9 (Widescreen)`）。
3. **`list_capabilities`**：`GET /api/canvas/workflows` 里 `mediaType` ∈ image/video 的
   本地工作流并进对应 modality，`vendor: "local"`、`models: [workflowId]`；
   `mediaType` 为 `None` 跳过并留痕。

## 为什么参数表在本包（而不是运行时读货单）

MCP 工具是网关的 HTTP 客户端：货单在网关那侧，而现有路由里没有"读一份货单"的口
（`GET /api/canvas/workflows` 只回 id/displayName/mediaType）。所以本包持一份
「工作流 id → 货单声明的参数名」的静态表，由本文件的**读盘**用例守着——货单
一改、表没跟上就红（与 `web/src/canvas/cardParams.ts` 的 `CARD_PARAM_SPECS` 同一
条原则：前端也读不到后端货单，两份一致性靠一条测试守住）。

## 源码事实（与既有描述的两处出入，按源码实现）

- `flux3_klein_t2i.manifest.json` 的 `aspect_ratio` **没有** `allowed` 格；它的
  取值集来自落点节点类 `ResolutionSelector`（`.stardust/object_info.json` 的
  `options` 8 档）。校验用例对这一条走节点定义，而不是货单。
- `qwen_image_edit.manifest.json` 的 `aspect_ratio` 在 `ignored_params`（不在
  `params`）⇒ 本地提交体**不转发**它。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from mcp_server.schemas import (
    GENERATE_IMAGE_INPUT,
    GENERATE_VIDEO_INPUT,
    IMAGE_MODEL_IDS,
    VIDEO_MODEL_IDS,
)
from mcp_server.tools.generation import generate_image, generate_video, list_capabilities
from mcp_server.validation import validate_arguments

# 契约字面量（不从实现导入——实现改名时这里要跟着改，合约才有人守着）。
LOCAL_VENDOR = "local"

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"
OBJECT_INFO_PATH = REPO_ROOT / ".stardust" / "object_info.json"

#: P-405 点名的四条可执行本地工作流（`run_comfyui_workflow` 不在本单射程里）。
LOCAL_EXECUTABLE_WORKFLOW_IDS = (
    "flux3_klein_t2i",
    "qwen_image_edit",
    "h3_t2v",
    "h3_r2v",
)

#: `ResolutionSelector` 的 8 档整串（`.stardust/object_info.json` 的 `options`，同值同序；
#: 与 `web/src/canvas/cardParams.ts` 的 `RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES` 同源）。
RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES = (
    "1:1 (Square)",
    "2:3 (Portrait Photo)",
    "3:2 (Photo)",
    "3:4 (Portrait Standard)",
    "4:3 (Standard)",
    "9:16 (Portrait Widescreen)",
    "16:9 (Widescreen)",
    "21:9 (Ultrawide)",
)


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


class GenerationStubClient:
    """只答生成两跳的替身：**记下工具发出的体**，查询口直接回成功。"""

    def __init__(self, *, outputs: tuple[str, ...] = ("output_files/local-result.png",)) -> None:
        self.image_bodies: list[dict[str, Any]] = []
        self.video_bodies: list[dict[str, Any]] = []
        self.queries: list[str] = []
        self._outputs = list(outputs)

    async def submit_image(self, body: dict[str, Any]) -> dict[str, Any]:
        self.image_bodies.append(body)
        return {"ok": True, "task_id": "local-image", "status": "processing"}

    async def submit_video(self, body: dict[str, Any]) -> dict[str, Any]:
        self.video_bodies.append(body)
        return {"ok": True, "task_id": "local-video", "status": "processing"}

    async def query_task(self, task_id: str) -> tuple[int, Any]:
        self.queries.append(task_id)
        return 200, {"status": "succeeded", "result": {"outputs": self._outputs}}


# ── schema 面 ───────────────────────────────────────────────────────


def test_local_image_schema_过校验且云id接受面不变() -> None:
    """改坏它：vendor/model_id 仍是云端枚举 —— 本地 id 在工具入口就被拒（本单要修的那一格）。"""
    local = {
        "vendor": LOCAL_VENDOR,
        "model_id": "flux3_klein_t2i",
        "prompt": "一只猫",
        "filename": "cat",
        "vendor_params": {"aspect_ratio": "1:1"},
    }
    assert validate_arguments(GENERATE_IMAGE_INPUT, local) == []

    cloud = {
        "vendor": "banana",
        "model_id": "banana_2",
        "prompt": "一只猫",
        "filename": "cat",
        "vendor_params": {"aspect_ratio": "1:1"},
    }
    assert validate_arguments(GENERATE_IMAGE_INPUT, cloud) == []

    # 未知 id 不在 schema 层拒：`library.load` 的失败可读，才是那条判据。
    unknown = {**local, "model_id": "no-such-workflow"}
    assert validate_arguments(GENERATE_IMAGE_INPUT, unknown) == []

    # 空串仍被挡（`minLength: 1`），不是"什么字符串都收"。
    empty = {**local, "model_id": ""}
    problems = validate_arguments(GENERATE_IMAGE_INPUT, empty)
    assert any("model_id" in problem and "at least 1" in problem for problem in problems), problems


def test_local_video_schema_过校验且云id接受面不变() -> None:
    """视频那条同款：local 过、云 id 过、空串挡。"""
    local = {
        "vendor": LOCAL_VENDOR,
        "mode": "t2v",
        "model_id": "h3_t2v",
        "prompt": "p",
        "filename": "v",
        "vendor_params": {"aspect_ratio": "16:9", "duration": 5},
    }
    assert validate_arguments(GENERATE_VIDEO_INPUT, local) == []

    cloud = {**local, "vendor": "MiniMax", "model_id": "MiniMax-H3"}
    assert validate_arguments(GENERATE_VIDEO_INPUT, cloud) == []

    unknown = {**local, "model_id": "no-such-workflow"}
    assert validate_arguments(GENERATE_VIDEO_INPUT, unknown) == []

    empty = {**local, "model_id": ""}
    problems = validate_arguments(GENERATE_VIDEO_INPUT, empty)
    assert any("model_id" in problem and "at least 1" in problem for problem in problems), problems


@pytest.mark.parametrize("model_id", IMAGE_MODEL_IDS)
def test_原有云图片id逐个仍能通过schema(model_id: str) -> None:
    """放宽成 `string` 不等于"云 id 掉了"：原表里每一个都必须照旧过校验。"""
    arguments = {
        "vendor": "banana",
        "model_id": model_id,
        "prompt": "一只猫",
        "filename": "cat",
        "vendor_params": {"aspect_ratio": "1:1"},
    }
    assert validate_arguments(GENERATE_IMAGE_INPUT, arguments) == []


@pytest.mark.parametrize("model_id", VIDEO_MODEL_IDS)
def test_原有云视频id逐个仍能通过schema(model_id: str) -> None:
    """同上（视频那条）。"""
    arguments = {
        "vendor": "MiniMax",
        "mode": "t2v",
        "model_id": model_id,
        "prompt": "p",
        "filename": "v",
        "vendor_params": {"aspect_ratio": "16:9"},
    }
    assert validate_arguments(GENERATE_VIDEO_INPUT, arguments) == []


# ── 提交体（云 vendor 回归：本单只动 local 那一支）────────────────────


async def test_云vendor提交体原样透传不受本地轨影响() -> None:
    """云 vendor 走 else 分支：`vendor_params` **一个字节不动**（本单只动 local）。"""
    client = GenerationStubClient()
    arguments = {
        "vendor": "banana",
        "model_id": "banana_2",
        "prompt": "p",
        "filename": "cloud",
        "vendor_params": {"aspect_ratio": "1:1", "quality": "high", "background": "opaque"},
    }
    result = await generate_image(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.image_bodies[0]
    assert body["params"] == {
        "aspect_ratio": "1:1",
        "quality": "high",
        "background": "opaque",
    }


async def test_云vendor视频提交体原样透传不受本地轨影响() -> None:
    """云视频那条的 else 分支同款：`mode` / `duration` / `vendor_params` 合并后整份透传。"""
    client = GenerationStubClient(outputs=("output_files/cloud.mp4",))
    arguments = {
        "vendor": "MiniMax",
        "mode": "t2v",
        "model_id": "MiniMax-H3",
        "prompt": "p",
        "filename": "cloud",
        "duration": 5,
        "vendor_params": {"aspect_ratio": "16:9", "resolution": "2K"},
    }
    result = await generate_video(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.video_bodies[0]
    assert body["params"] == {
        "aspect_ratio": "16:9",
        "resolution": "2K",
        "mode": "t2v",
        "duration": 5,
    }


# ── 提交体（image · local）────────────────────────────────────────────


async def test_generate_image_local_只转发货单认识的键(caplog: Any) -> None:
    """flux3：`aspect_ratio` 映射成整串；四个云端专有旋钮记 warning 后丢弃。

    改坏它：把 `vendor_params` 整块塞 `params` —— 云端词表会被 `inject` 拒
    （`16:9` 不在 `ResolutionSelector` 的取值集里），而 `quality` / `background`
    根本没有落点，整次生成 `workflow-unusable`。
    """
    client = GenerationStubClient()
    arguments = {
        "vendor": LOCAL_VENDOR,
        "model_id": "flux3_klein_t2i",
        "prompt": "一只猫",
        "filename": "cat",
        "image_paths": ["refs/cat.png"],
        "vendor_params": {
            "aspect_ratio": "16:9",
            "quality": "high",
            "background": "transparent",
            "stylize": 120,
            "resolution": "2K",
        },
    }
    with caplog.at_level("WARNING", logger="mcp_server.tools.generation"):
        result = await generate_image(client, arguments)

    assert result.is_error is False, result.content[0].text
    assert len(client.image_bodies) == 1
    body = client.image_bodies[0]
    assert body["backend"] == LOCAL_VENDOR
    assert body["model_id"] == "flux3_klein_t2i"
    assert body["prompt"] == "一只猫"
    assert body["filename"] == "cat"
    # 参考图桶整份保留（走 body 的 `image_paths`，由 ComfyUI 侧上传后注入）。
    assert body["image_paths"] == ["refs/cat.png"]
    assert body["params"] == {"aspect_ratio": "16:9 (Widescreen)"}

    messages = " | ".join(record.getMessage() for record in caplog.records)
    for dropped in ("quality", "background", "stylize", "resolution"):
        assert dropped in messages, f"丢弃 {dropped} 必须留 warning：{messages}"
    # 警告文案不许带用户内容（工程规范：敏感信息不进日志）。
    assert "一只猫" not in messages


async def test_generate_image_local_qwen_不转发未生效的比例(caplog: Any) -> None:
    """qwen：`aspect_ratio` 在 `ignored_params`（货单没声明生效）⇒ 不转发；其余声明的键照转。"""
    client = GenerationStubClient()
    arguments = {
        "vendor": LOCAL_VENDOR,
        "model_id": "qwen_image_edit",
        "prompt": "把背景换成海滩",
        "filename": "edit",
        "image_paths": ["refs/source.png"],
        "vendor_params": {"aspect_ratio": "1:1", "largest_size": "640", "resolution": "2K"},
    }
    with caplog.at_level("WARNING", logger="mcp_server.tools.generation"):
        result = await generate_image(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.image_bodies[0]
    assert body["params"] == {"largest_size": "640"}
    assert body["image_paths"] == ["refs/source.png"]

    messages = " | ".join(record.getMessage() for record in caplog.records)
    assert "aspect_ratio" in messages
    assert "resolution" in messages
    assert "把背景换成海滩" not in messages


# ── 提交体（video）────────────────────────────────────────────────────


async def test_generate_video_local_丢弃云端键但保留货单声明的旋钮(caplog: Any) -> None:
    """h3_t2v：`duration` / `seed` / 映射后的 `aspect_ratio` 保留；`mode` / `resolution` /
    `generate_audio` 丢弃并留 warning。"""
    client = GenerationStubClient(outputs=("output_files/local.mp4",))
    arguments = {
        "vendor": LOCAL_VENDOR,
        "mode": "t2v",
        "model_id": "h3_t2v",
        "prompt": "一只猫在跳舞",
        "filename": "dance",
        "duration": 5,
        "first_frame_image": "frames/first.png",
        "vendor_params": {
            "aspect_ratio": "9:16",
            "resolution": "2K",
            "generate_audio": True,
            "seed": 7,
        },
    }
    with caplog.at_level("WARNING", logger="mcp_server.tools.generation"):
        result = await generate_video(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.video_bodies[0]
    assert body["backend"] == LOCAL_VENDOR
    assert body["model_id"] == "h3_t2v"
    assert body["params"] == {
        "aspect_ratio": "9:16 (Portrait Widescreen)",
        "duration": 5,
        "seed": 7,
    }
    # 首帧走 body 的 `image_paths`（ComfyUI 侧上传后注入货单声明的落点）。
    assert body["image_paths"] == ["frames/first.png"]

    messages = " | ".join(record.getMessage() for record in caplog.records)
    for dropped in ("mode", "resolution", "generate_audio"):
        assert dropped in messages, f"丢弃 {dropped} 必须留 warning：{messages}"
    assert "一只猫在跳舞" not in messages


async def test_generate_video_local_r2v_参考图全进image_paths() -> None:
    """h3_r2v：三张参考图按顺序进 `image_paths`；`1:1` 映射成整串。"""
    client = GenerationStubClient(outputs=("output_files/r2v.mp4",))
    arguments = {
        "vendor": LOCAL_VENDOR,
        "mode": "multimodal",
        "model_id": "h3_r2v",
        "prompt": "参考这三张图",
        "filename": "r2v",
        "reference_image_paths": ["a.png", "b.png", "c.png"],
        "vendor_params": {"aspect_ratio": "1:1"},
    }
    result = await generate_video(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.video_bodies[0]
    assert body["image_paths"] == ["a.png", "b.png", "c.png"]
    assert body["params"] == {"aspect_ratio": "1:1 (Square)"}


@pytest.mark.parametrize("model_id", ("h3_t2v", "h3_r2v"))
async def test_generate_video_local_转发megapixels(model_id: str, caplog: Any) -> None:
    """P-481：h3 两份货单都声明了 `megapixels`，MCP 参数表必须同步转发。

    改坏它：`LOCAL_WORKFLOW_PARAM_KEYS` 只补了 h3_r2v（或一条都没补）——agent
    传 `0.4` 时该键被当"货单不认"静默丢弃，清晰度旋钮在本地轨等于不存在。
    """
    client = GenerationStubClient(outputs=("output_files/megapixels.mp4",))
    arguments = {
        "vendor": LOCAL_VENDOR,
        "mode": "t2v",
        "model_id": model_id,
        "prompt": "p",
        "filename": "mp",
        "vendor_params": {"megapixels": 0.4, "aspect_ratio": "16:9"},
    }
    # MCP 入口这一关也要放行：`vendor_params` 是自由对象，`megapixels` 不该被 schema 挡掉。
    assert validate_arguments(GENERATE_VIDEO_INPUT, arguments) == []
    with caplog.at_level("WARNING", logger="mcp_server.tools.generation"):
        result = await generate_video(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.video_bodies[0]
    assert body["params"] == {
        "aspect_ratio": "16:9 (Widescreen)",
        "megapixels": 0.4,
    }
    messages = " | ".join(record.getMessage() for record in caplog.records)
    assert "megapixels" not in messages, f"megapixels 被当未知旋钮丢了：{messages}"


async def test_generate_video_local_映射不了的比值丢弃并留痕(caplog: Any) -> None:
    """`adaptive`（云端词表有、本地节点没有）不许直接转发——丢弃并留 warning。"""
    client = GenerationStubClient(outputs=("output_files/adaptive.mp4",))
    arguments = {
        "vendor": LOCAL_VENDOR,
        "mode": "t2v",
        "model_id": "h3_t2v",
        "prompt": "p",
        "filename": "v",
        "vendor_params": {"aspect_ratio": "adaptive"},
    }
    with caplog.at_level("WARNING", logger="mcp_server.tools.generation"):
        result = await generate_video(client, arguments)

    assert result.is_error is False, result.content[0].text
    body = client.video_bodies[0]
    assert "params" not in body
    messages = " | ".join(record.getMessage() for record in caplog.records)
    assert "aspect_ratio" in messages


# ── 参数表 / 映射表校验（读盘）────────────────────────────────────────


def _image_video_workflow_ids_on_disk() -> set[str]:
    """盘上 `media_type` ∈ image/video 的工作流 id（就是 `list_capabilities` 会并进菜单的那一批）。"""
    ids: set[str] = set()
    for path in WORKFLOW_DIR.glob("*.manifest.json"):
        manifest = _load_json(path)
        if manifest.get("media_type") in ("image", "video"):
            ids.add(path.name[: -len(".manifest.json")])
    return ids


def test_local参数表与盘上全部image_video货单逐项对照() -> None:
    """表的覆盖面必须等于盘上 image/video 货单的集合，且每个工作流的键**逐项等于** `params`。

    改坏它：货单加/删一个参数而本包的表没跟上 —— agent 传的旋钮会被静默丢
    （或者一个不该转发的键被转发去撞 `inject`）。表只写四条验收件也不够：
    `list_capabilities` 会把盘上每一条 image/video 工作流都列进菜单。
    """
    from mcp_server.tools.generation import LOCAL_WORKFLOW_PARAM_KEYS

    on_disk = _image_video_workflow_ids_on_disk()
    assert set(LOCAL_EXECUTABLE_WORKFLOW_IDS) <= on_disk
    assert set(LOCAL_WORKFLOW_PARAM_KEYS) == on_disk
    for workflow_id in sorted(on_disk):
        manifest = _load_json(WORKFLOW_DIR / f"{workflow_id}.manifest.json")
        declared = set(manifest.get("params", {}))
        assert set(LOCAL_WORKFLOW_PARAM_KEYS[workflow_id]) == declared, workflow_id
        # `ignored_params` 与 `params` 不相交（货单加载期已保证；这里复述契约面）。
        assert not (declared & set(manifest.get("ignored_params", {}))), workflow_id


def test_local_aspect_ratio映射表与货单及节点定义对照() -> None:
    """每个短串都能在**对应货单的 `allowed`**（h3 两份）或**节点定义**（flux3）里找到整串。

    flux3 的货单没有 `allowed`（源码事实）：它的取值集由落点节点类
    `ResolutionSelector` 决定，所以那一份校验读 `.stardust/object_info.json`。
    `qwen_image_edit` 的 `aspect_ratio` 在 `ignored_params` ⇒ 表里不该出现它。
    """
    from mcp_server.tools.generation import (
        LOCAL_ASPECT_RATIO_BY_SHORT,
        LOCAL_WORKFLOW_PARAM_KEYS,
    )

    # 短串与整串一一对应（整串＝短串 ＋ 括号注）。
    assert {
        full.split(" (")[0] for full in LOCAL_ASPECT_RATIO_BY_SHORT.values()
    } == set(LOCAL_ASPECT_RATIO_BY_SHORT)
    assert len(set(LOCAL_ASPECT_RATIO_BY_SHORT.values())) == len(
        LOCAL_ASPECT_RATIO_BY_SHORT
    )

    for workflow_id in ("h3_t2v", "h3_r2v"):
        manifest = _load_json(WORKFLOW_DIR / f"{workflow_id}.manifest.json")
        allowed = tuple(manifest["params"]["aspect_ratio"]["allowed"])
        assert set(LOCAL_ASPECT_RATIO_BY_SHORT.values()) <= set(allowed), workflow_id

    # flux3：货单不写 allowed，取值集来自节点类 ResolutionSelector。
    flux3_manifest = _load_json(WORKFLOW_DIR / "flux3_klein_t2i.manifest.json")
    aspect_spec = flux3_manifest["params"]["aspect_ratio"]
    assert "allowed" not in aspect_spec
    flux3_workflow = _load_json(WORKFLOW_DIR / "flux3_klein_t2i.json")
    node = flux3_workflow[aspect_spec["node"]]
    assert node["class_type"] == "ResolutionSelector"
    assert node["inputs"][aspect_spec["input"]] in LOCAL_ASPECT_RATIO_BY_SHORT.values()

    # qwen：比例不生效 ⇒ 参数表里没有它（转发它会在 `inject` 那层找不到落点）。
    assert "aspect_ratio" not in LOCAL_WORKFLOW_PARAM_KEYS["qwen_image_edit"]


def test_local参数表里的每个键都能真的注入对应工作流() -> None:
    """表的键不仅要"货单声明过"，还要**落点真的存在**（真 `WorkflowLibrary.inject` 走一遍）。

    Why 单独一条：货单解析只校验声明形状，不校验"那个节点/输入在提交格式里存在"；
    `inject` 才是真正的校验。表里某一格若指向一个已删掉的节点，agent 传它就会整次
    `workflow-unusable`——而这条用例在没有 ComfyUI 的机器上也能当场抓到。
    """
    from engines.workflow_library import WorkflowLibrary

    from mcp_server.tools.generation import (
        LOCAL_ASPECT_RATIO_BY_SHORT,
        LOCAL_WORKFLOW_PARAM_KEYS,
    )

    library = WorkflowLibrary(WORKFLOW_DIR)
    for workflow_id, keys in LOCAL_WORKFLOW_PARAM_KEYS.items():
        workflow = library.load(workflow_id)
        for key in sorted(keys):
            value = (
                LOCAL_ASPECT_RATIO_BY_SHORT["16:9"]
                if key == "aspect_ratio"
                else "1"
            )
            # 不抛 `WorkflowLibraryError` ＝ 这个键在该工作流里有落点。
            library.inject(workflow, {key: value})


@pytest.mark.skipif(
    not OBJECT_INFO_PATH.is_file(),
    reason=f"没有节点定义快照：{OBJECT_INFO_PATH}（取不到不算漂）",
)
def test_local_aspect_ratio整串等于ResolutionSelector的options() -> None:
    """8 档同值同序等于 `.stardust/object_info.json` 的 `options`。"""
    from mcp_server.tools.generation import LOCAL_ASPECT_RATIO_BY_SHORT

    options = _load_json(OBJECT_INFO_PATH)["object_info"]["ResolutionSelector"]["input"][
        "required"
    ]["aspect_ratio"][1]["options"]
    assert list(LOCAL_ASPECT_RATIO_BY_SHORT.values()) == list(
        RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES
    )
    assert options == list(RESOLUTION_SELECTOR_ASPECT_RATIO_VALUES)


# ── `list_capabilities` 合并本地工作流 ───────────────────────────────


class CapabilitiesStubClient:
    """只答 `list_capabilities` 四跳的替身（模型目录 / 语音目录 / 并发 / 本地工作流）。"""

    def __init__(self, workflows: list[dict[str, Any]]) -> None:
        self._workflows = workflows

    async def list_models(self) -> dict[str, Any]:
        return {
            "imageModels": [{"backend": "banana", "id": "banana_2"}],
            "videoModels": [{"backend": "MiniMax", "id": "MiniMax-H3"}],
            "audioModels": [],
            "textModels": [],
            "defaultTextModelId": "",
        }

    async def list_speech_models(self) -> list[Any]:
        return [{"backend": "official", "id": "speech-2.8-hd"}]

    async def concurrency_limits(self) -> dict[str, Any]:
        return {"items": [{"model": "banana_2", "total_concurrency": 2}]}

    async def list_generation_workflows(self) -> dict[str, Any]:
        return {"workflows": self._workflows}


async def test_list_capabilities_合并本地工作流并按mediaType分档(caplog: Any) -> None:
    """image/video 各并进一条 `vendor: "local"`；`mediaType=None` 跳过并留痕。

    改坏它：不并本地工作流 —— agent 的能力面里看不到本地 id，P-405 的整条链
    仍然在入口被拒（或者只能靠猜 id）。
    """
    client = CapabilitiesStubClient(
        [
            {"workflowId": "flux3_klein_t2i", "displayName": "出图", "mediaType": "image"},
            {"workflowId": "h3_t2v", "displayName": "文生视频", "mediaType": "video"},
            {"workflowId": "h3_r2v", "displayName": "参考生视频", "mediaType": "video"},
            # P-474：云条目选型放行、**执行未接** ⇒ 不进 `vendor:"local"` 的能力清单
            # （否则 agent 会以为本地能跑 H3，到 generate_* 撞 workflow-unusable）。
            {
                "workflowId": "MiniMax-H3",
                "displayName": "云 H3",
                "mediaType": "video",
                "track": "cloud",
                "enabled": True,
            },
            {"workflowId": "mystery", "displayName": "缺类型", "mediaType": None},
            {"workflowId": "music", "displayName": "音乐", "mediaType": "audio"},
        ]
    )
    with caplog.at_level("WARNING", logger="mcp_server.tools.generation"):
        result = await list_capabilities(client, {})

    assert result.is_error is False, result.content[0].text
    modalities = {item["modality"]: item for item in result.structured_content["modalities"]}

    image_vendors = {vendor["vendor"]: vendor for vendor in modalities["image"]["vendors"]}
    assert image_vendors["local"]["models"] == ["flux3_klein_t2i"]
    video_vendors = {vendor["vendor"]: vendor for vendor in modalities["video"]["vendors"]}
    assert video_vendors["local"]["models"] == ["h3_t2v", "h3_r2v"]
    # P-474：云条（track:"cloud"）不进 local 档——执行器未接，列进来就是谎报能力。
    assert "MiniMax-H3" not in video_vendors["local"]["models"]

    # 云 vendor 不动（只加一条 local，不改既有分组）。
    assert image_vendors["banana"]["models"] == ["banana_2"]
    assert image_vendors["banana"]["task_concurrency"]["models"]["banana_2"] == {
        "limited": True,
        "limit": 2,
    }
    # local 的并发格与云同形：未登记 ⇒ limited False / limit 0（`withStaticTaskConcurrency`）。
    assert video_vendors["local"]["task_concurrency"]["models"]["h3_t2v"] == {
        "limited": False,
        "limit": 0,
    }

    # `mediaType=None` 跳过，并在日志里点名（不静默少一条）。
    messages = " | ".join(record.getMessage() for record in caplog.records)
    assert "mystery" in messages
    listed = {
        model
        for item in modalities.values()
        for vendor in item["vendors"]
        for model in vendor["models"]
    }
    assert "mystery" not in listed
    assert "music" not in listed


async def test_list_capabilities_本地工作流不改变modality过滤() -> None:
    """`modality="image"` 只留 image 那一档，local 也在它里面。"""
    client = CapabilitiesStubClient(
        [{"workflowId": "flux3_klein_t2i", "displayName": "出图", "mediaType": "image"}]
    )
    result = await list_capabilities(client, {"modality": "image"})
    assert result.is_error is False, result.content[0].text
    modalities = result.structured_content["modalities"]
    assert [item["modality"] for item in modalities] == ["image"]
    assert any(vendor["vendor"] == "local" for vendor in modalities[0]["vendors"])

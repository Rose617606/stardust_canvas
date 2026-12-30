"""FLUX3「全图像」lane 的契约红样——**本地轨／真货单／选路缝**这一层。

契约：`tests/canvas/CONTRACT-flux3-all-image.md`。

本文件钉四件事：

1. **C1 映射**：擦除／去背（＋重绘回归守卫）的产品默认本地轨指向 `flux3_klein_*`；
   扩图默认切到 `sdxl_inpaint_outpaint`，FLUX3 那条留作回退；
2. **C2 擦除提示词**：缺省常量＋FLUX3 把 `prompt` 注入 `raw.value`
   （B4b-1 起经官方上采样器进 `pos.text`，不再直写正向编码）；
3. **C3 `ignored_params` 如实**：货单说 ignored 的参数**不进提交图**（含死端 `sink_*`），
   说 applied 的参数真有落点；去背路由一个参数都不发 ⇒ 不许无中生有报 ignored；
4. **C4 回退不回归**：`MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES` 仍生效；钉回 IOPaint 时
   框四落点／多框出网前拒绝／提示词如实 ignored。

零真网、零显卡：ComfyUI 走 `httpx.MockTransport`，工作流库读仓库里**真**的
`comfyui-workflows/`（不是临时副本）。
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from canvas.media_editor import (
    DEFAULT_ERASE_PROMPT,
    INPUT_ROLE_SOURCE,
    OPERATION_ERASE,
    OPERATION_OUTPAINT,
    OPERATION_REDRAW,
    OPERATION_REMOVE_BACKGROUND,
    OPERATION_SPECS,
    MediaEditJob,
    MediaEditUnsupportedError,
    MediaInput,
)
from canvas.media_editor_local import (
    ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
    LocalMediaEditor,
    resolve_local_workflow,
)
from engines.comfyui_client import ComfyUIClient
from engines.workflow_library import WorkflowLibrary
from PIL import Image

# 仓库根：本文件在 tests/canvas/ 里，向上两级。
REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_DIR = REPO_ROOT / "comfyui-workflows"

ERASE_WORKFLOW_ID = "flux3_klein_erase"
OUTPAINT_WORKFLOW_ID = "flux3_klein_outpaint"
# 扩图默认走 SDXL Inpainting；FLUX3 那条留作回退。
SDXL_OUTPAINT_WORKFLOW_ID = "sdxl_inpaint_outpaint"
REMOVE_BG_WORKFLOW_ID = "flux3_klein_remove_bg"
REDRAW_WORKFLOW_ID = "flux3_klein_redraw"
IOPAINT_WORKFLOW_ID = "iopaint_erase"

PROMPT_ID = "prompt-flux3all"
PRODUCED_NAME = "flux3_00001_.png"
UPLOADED_NAME = "uploaded.png"
PRODUCED_BYTES = b"produced-image-bytes"

# 真 1×1 PNG（与既有媒体编辑测试同一份夹具）。
PNG_DATA_URI = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

BOX = {"x1": 10, "y1": 20, "x2": 30, "y2": 40}


class _ComfyStub:
    """ComfyUI 四跳替身；`/prompt` 的请求体就是判据载体。"""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body: Any = None
        # `/upload/image` 是 multipart；只有提交那一跳是 JSON（同 P46 真接缝的口径）。
        if request.content and "json" in request.headers.get("content-type", ""):
            body = json.loads(request.content)
        self.requests.append({"path": path, "body": body})
        if path == "/upload/image":
            return httpx.Response(
                200, json={"name": UPLOADED_NAME, "subfolder": "", "type": "input"}
            )
        if path == "/prompt":
            return httpx.Response(200, json={"prompt_id": PROMPT_ID})
        if path.startswith("/history/"):
            return httpx.Response(
                200,
                json={
                    PROMPT_ID: {
                        "status": {"completed": True, "status_str": "success"},
                        "outputs": {
                            "save": {
                                "images": [
                                    {
                                        "filename": PRODUCED_NAME,
                                        "subfolder": "",
                                        "type": "output",
                                    }
                                ]
                            }
                        },
                    }
                },
            )
        if path == "/view":
            return httpx.Response(200, content=PRODUCED_BYTES)
        raise AssertionError(f"替身没摆这一跳：{path}")

    def submitted(self) -> dict[str, Any]:
        bodies = [item["body"] for item in self.requests if item["path"] == "/prompt"]
        assert len(bodies) == 1, f"应当恰提交一次，实际 {len(bodies)} 次"
        return bodies[0]["prompt"]

    def upload_count(self) -> int:
        return sum(1 for item in self.requests if item["path"] == "/upload/image")


async def _run(
    operation: str,
    params: dict[str, Any],
    *,
    tmp_path: Path,
    workflow_dir: Path = WORKFLOW_DIR,
    source_path: str | None = None,
) -> tuple[Any, _ComfyStub]:
    """跑一次本地轨；返回 `(回体, 替身)`——替身里留着提交给 ComfyUI 的那份 prompt。

    产物落 `tmp_path`：测试不许往仓库根写文件（否则每跑一次都留 `out/` 残渣）。
    """
    stub = _ComfyStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(workflow_dir),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    output_path = tmp_path / "out" / "flux3all.png"
    job = MediaEditJob(
        operation=operation,
        inputs=(
            MediaInput(
                role=INPUT_ROLE_SOURCE,
                path=source_path,
                data_uri=None if source_path is not None else PNG_DATA_URI,
            ),
        ),
        params=params,
        output_path=str(output_path),
    )
    try:
        result = await editor.run(job)
    finally:
        await http.aclose()
    return result, stub


def _manifest(workflow_id: str) -> dict[str, Any]:
    path = WORKFLOW_DIR / f"{workflow_id}.manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _workflow(workflow_id: str) -> dict[str, Any]:
    path = WORKFLOW_DIR / f"{workflow_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))


# ── C1：三条映射 ＋ 货单完整性 ─────────────────────────────────────────


def test_C1_图像默认映射_三条FLUX3_扩图SDXL() -> None:
    """擦除／去背／重绘默认走 `flux3_klein_*`；扩图默认走 `sdxl_inpaint_outpaint`。

    扩图求稳优先：`flux3_klein_outpaint` 保留作回退，选路缝仍可覆盖（C4 有用例）。
    其余三条（擦除／去背／重绘）默认轨不变。
    ★ #35：口径变更处留删改痕、不删整句。
    四条断言合起来钉住选路默认值，改任何一条都会在此响亮失败。

    断言对象：`src/canvas/media_editor.py` 的 `OPERATION_SPECS` 三行 `local_workflow=`
    （擦除／去背／重绘）。
    """
    assert OPERATION_SPECS[OPERATION_ERASE].local_workflow == ERASE_WORKFLOW_ID
    assert (
        OPERATION_SPECS[OPERATION_OUTPAINT].local_workflow
        == SDXL_OUTPAINT_WORKFLOW_ID
    )
    assert OPERATION_SPECS[OPERATION_REMOVE_BACKGROUND].local_workflow == REMOVE_BG_WORKFLOW_ID
    # 653P 已切、本 lane 只做回归守卫。
    assert OPERATION_SPECS[OPERATION_REDRAW].local_workflow == REDRAW_WORKFLOW_ID


def test_C1_四条FLUX3货单_声明互不重叠且落点真实存在() -> None:
    """「声明 applied 却无落点」是假接线：每个点都要指到**真节点＋真输入**。

    同时钉住 `params`／`ignored_params` 不相交——同一个名字不许既说生效又说忽略。
    """
    expected_ignored = {
        ERASE_WORKFLOW_ID: {"bboxes", "bbox", "resolution", "aspect_ratio"},
        OUTPAINT_WORKFLOW_ID: {"resolution", "aspect_ratio"},
        REMOVE_BG_WORKFLOW_ID: {"resolution", "aspect_ratio"},
        REDRAW_WORKFLOW_ID: {"bbox", "mask", "resolution", "aspect_ratio"},
    }
    for workflow_id, ignored_names in expected_ignored.items():
        manifest = _manifest(workflow_id)
        workflow = _workflow(workflow_id)
        params = manifest.get("params", {})
        ignored = manifest.get("ignored_params", {})
        assert set(params).isdisjoint(ignored), f"{workflow_id} 的 params/ignored 相交"
        assert ignored_names <= set(ignored), f"{workflow_id} 缺 ignored 声明：{ignored_names - set(ignored)}"
        for name, spec in params.items():
            spots = spec["spots"] if "spots" in spec else [spec]
            for spot in spots:
                node_id = spot["node"]
                input_name = spot["input"]
                assert node_id in workflow, f"{workflow_id} 的参数 {name} 指向不存在的节点 {node_id}"
                assert input_name in workflow[node_id].get("inputs", {}), (
                    f"{workflow_id} 的参数 {name} 指向 {node_id} 上不存在的输入 {input_name}"
                )


def test_C2_擦除缺省提示词_逐字() -> None:
    """缺省句是产品文案：改了要同步契约与测试，不许静默漂移。"""
    assert DEFAULT_ERASE_PROMPT == (
        "Erase the selected object and reconstruct the area from the surrounding background."
    )
    from canvas import media_editor

    assert "DEFAULT_ERASE_PROMPT" in media_editor.__all__


# ── C3：FLUX3 的声明 ↔ 提交图 ↔ 回体 ──────────────────────────────────


async def test_C3_FLUX3擦除_提示词注入_框与分辨率比例不注入且如实ignored(
    tmp_path: Path,
) -> None:
    """擦除默认轨＝无框纯指令：`prompt` 是唯一目标，框／分辨率／比例一个都不进图。"""
    result, stub = await _run(
        OPERATION_ERASE,
        {
            "resolution": "2K",
            "aspect_ratio": 1.333,
            "prompt": "擦掉画面左侧的行人",
            "bboxes": [BOX],
        },
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    assert submitted["raw"]["inputs"]["value"] == "擦掉画面左侧的行人"
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert stub.upload_count() == 1

    # 死端节点保持模板原值：写进去＝谎称"框/设置生效了"。
    assert submitted["sink_bboxes"]["inputs"]["value"] == "[]"
    assert submitted["sink_bbox"]["inputs"]["value"] == ""
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert json.dumps([BOX], ensure_ascii=False) not in json.dumps(submitted, ensure_ascii=False)

    assert result.applied_params == ("prompt",)
    assert set(result.ignored_params) == {"resolution", "aspect_ratio", "bboxes"}
    assert "跟随源图" in result.ignored_params["resolution"]
    assert "512×512" not in result.ignored_params["resolution"]
    assert "宽高比" in result.ignored_params["aspect_ratio"]
    assert "不消费框选区域" in result.ignored_params["bboxes"]


async def test_E96_FLUX3擦除_非方源图_潜空间与采样位移都跟随源图(
    tmp_path: Path,
) -> None:
    """160×80 源图不能再被两处写死的 512×512 改成方图。"""
    source = tmp_path / "wide.png"
    Image.new("RGB", (160, 80), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        source_path=str(source),
    )

    submitted = stub.submitted()
    for node_id in ("latent", "model_sampling"):
        assert submitted[node_id]["inputs"]["width"] == 160, node_id
        assert submitted[node_id]["inputs"]["height"] == 80, node_id


def _legacy_erase_workflow_dir(tmp_path: Path) -> Path:
    """0.3.4 版随包货单的替身：图不变，但 `params` 里**没有** width／height 落点。

    Why 不直接用仓库货单：桌面壳首启把随包工作流复制进
    `<STARDUST_DATA_DIR>\\comfyui-workflows` 时是「**存在即跳过**」（`packaging/README.md`
    的「首启」一节）——老安装升级后仍是旧货单。⇒ 仓库里的货单修好了，不等于用户
    机器上修好了；代码必须自己认得尺寸节点，不能把"有没有落点"押在货单版本上。
    """
    legacy_dir = tmp_path / "legacy-workflows"
    legacy_dir.mkdir()
    workflow = _workflow(ERASE_WORKFLOW_ID)
    (legacy_dir / f"{ERASE_WORKFLOW_ID}.json").write_text(
        json.dumps(workflow, ensure_ascii=False), encoding="utf-8"
    )
    manifest = _manifest(ERASE_WORKFLOW_ID)
    legacy_manifest = {
        **manifest,
        "params": {
            name: spec
            for name, spec in manifest["params"].items()
            if name not in ("width", "height")
        },
    }
    (legacy_dir / f"{ERASE_WORKFLOW_ID}.manifest.json").write_text(
        json.dumps(legacy_manifest, ensure_ascii=False), encoding="utf-8"
    )
    return legacy_dir


def _erase_size(submitted: dict[str, Any]) -> tuple[tuple[int, int], tuple[int, int]]:
    """提交图里两个尺寸消费点各自拿到的 (宽, 高)——必须一致。"""
    latent = (
        submitted["latent"]["inputs"]["width"],
        submitted["latent"]["inputs"]["height"],
    )
    sampling = (
        submitted["model_sampling"]["inputs"]["width"],
        submitted["model_sampling"]["inputs"]["height"],
    )
    return latent, sampling


async def test_E96_擦除_旧货单无宽高落点_仍按源图比例覆盖模板512(
    tmp_path: Path,
) -> None:
    """老安装的货单没有 width／height 落点，尺寸也必须按源图比例写进提交图。

    1600×900 ⇒ 长边 1600（已是 16 的倍数）、短边按比例 900 → 取整到 896。
    若只依赖货单落点，512×512 会被直接提交 ⇒ 用户看到的方图。

    旧货单的 ignored 原因写的是"模板固定 512×512"——派生尺寸生效时回体必须改口，
    否则图是 1600×896、话却是 512×512。
    """
    source = tmp_path / "wide.png"
    Image.new("RGB", (1600, 900), (20, 40, 60)).save(source)
    legacy_dir = _legacy_erase_workflow_dir(tmp_path)
    result, stub = await _run(
        OPERATION_ERASE,
        {"resolution": "2K", "prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        workflow_dir=legacy_dir,
        source_path=str(source),
    )

    latent_size, sampling_size = _erase_size(stub.submitted())
    assert latent_size == (1600, 896), "latent 没按源图比例覆盖模板 512×512"
    assert sampling_size == latent_size, "model_sampling 与 latent 尺寸必须一致"
    assert "2048" in result.ignored_params["resolution"]
    assert "512×512" not in result.ignored_params["resolution"]


async def test_E96_擦除_货单只声明一边落点_另一节点也补齐(
    tmp_path: Path,
) -> None:
    """货单只声明 `latent.width` 时，`model_sampling.width` 也要补上——尺寸不许分叉。"""
    legacy_dir = _legacy_erase_workflow_dir(tmp_path)
    manifest_path = legacy_dir / f"{ERASE_WORKFLOW_ID}.manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["params"]["width"] = {"node": "latent", "input": "width"}
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    source = tmp_path / "wide.png"
    Image.new("RGB", (1600, 900), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        workflow_dir=legacy_dir,
        source_path=str(source),
    )

    latent_size, sampling_size = _erase_size(stub.submitted())
    assert latent_size == (1600, 896)
    assert sampling_size == latent_size, "货单漏声明的那个节点必须由适配器补齐"


async def test_E96_擦除_尺寸输入是连线时不被覆盖(
    tmp_path: Path,
) -> None:
    """`latent.width` 若已是一条连线，适配器不许把它改成字面量（那会改工作流结构）。"""
    legacy_dir = _legacy_erase_workflow_dir(tmp_path)
    workflow_path = legacy_dir / f"{ERASE_WORKFLOW_ID}.json"
    workflow = json.loads(workflow_path.read_text(encoding="utf-8"))
    workflow["latent"]["inputs"]["width"] = ["size_source", 0]
    workflow_path.write_text(
        json.dumps(workflow, ensure_ascii=False), encoding="utf-8"
    )
    source = tmp_path / "wide.png"
    Image.new("RGB", (1600, 900), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        workflow_dir=legacy_dir,
        source_path=str(source),
    )

    submitted = stub.submitted()
    assert submitted["latent"]["inputs"]["width"] == ["size_source", 0], "连线被改成了字面量"
    # 另一节点仍是字面量 ⇒ 照常按源图比例覆盖。
    assert submitted["model_sampling"]["inputs"]["width"] == 1600
    assert submitted["model_sampling"]["inputs"]["height"] == 896


async def test_E96_擦除_长边超2048_按比例封顶(
    tmp_path: Path,
) -> None:
    """4000×3000 源图不能原尺寸进潜空间：长边封顶 2048，短边按比例 1536。"""
    source = tmp_path / "big.png"
    Image.new("RGB", (4000, 3000), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        source_path=str(source),
    )

    latent_size, sampling_size = _erase_size(stub.submitted())
    assert latent_size == (2048, 1536), "长边没有封顶到 2048"
    assert sampling_size == latent_size


async def test_E96_擦除_竖图_比例方向不翻转(
    tmp_path: Path,
) -> None:
    """900×1600 竖图：宽 896（900 取整到 16 的倍数）、高 1600，不许横竖颠倒。"""
    source = tmp_path / "tall.png"
    Image.new("RGB", (900, 1600), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        source_path=str(source),
    )

    latent_size, sampling_size = _erase_size(stub.submitted())
    assert latent_size == (896, 1600)
    assert sampling_size == latent_size


async def test_E96_擦除_奇数尺寸_两边都取16的倍数且比例误差小于百分之一(
    tmp_path: Path,
) -> None:
    """1366×768 这类奇数边长：两边都要是 16 的倍数，宽高比误差 < 1%。"""
    source = tmp_path / "odd.png"
    Image.new("RGB", (1366, 768), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        source_path=str(source),
    )

    width, height = _erase_size(stub.submitted())[0]
    assert width % 16 == 0 and height % 16 == 0, f"{width}×{height} 不是 16 的倍数"
    assert abs(width / height - 1366 / 768) / (1366 / 768) < 0.01


async def test_E96_擦除_极小图_下界16(
    tmp_path: Path,
) -> None:
    """8×8 源图也要给一个非零潜空间：两边至少 16。"""
    source = tmp_path / "tiny.png"
    Image.new("RGB", (8, 8), (20, 40, 60)).save(source)
    _result, stub = await _run(
        OPERATION_ERASE,
        {"prompt": "擦掉左侧的行人"},
        tmp_path=tmp_path,
        source_path=str(source),
    )

    assert _erase_size(stub.submitted())[0] == (16, 16)


async def test_C3_FLUX3擦除_多框不拒_框如实ignored(tmp_path: Path) -> None:
    """FLUX3 无框版不消费框 ⇒ 多框**不该**再走 IOPaint 那条"一次 1 框"的闸。

    这是有意的行为切换（用户拍板）；框的"没用上"由回体 ignored 如实上屏。
    撤法＝把默认改回 `iopaint_erase`，那条多框拒绝会随货单声明自动回来
    （`src/canvas/media_editor_local.py` 的 `_prepare_job`）。
    """
    boxes = [BOX, {"x1": 50, "y1": 60, "x2": 70, "y2": 80}]
    result, stub = await _run(
        OPERATION_ERASE,
        {"resolution": "1K", "prompt": DEFAULT_ERASE_PROMPT, "bboxes": boxes},
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    assert "bboxes" not in result.applied_params
    assert "bboxes" in result.ignored_params
    assert json.dumps(boxes, ensure_ascii=False) not in json.dumps(
        submitted, ensure_ascii=False
    )
    assert submitted["sink_bboxes"]["inputs"]["value"] == "[]"


async def test_C3_FLUX3擦除_单框bbox也如实ignored(tmp_path: Path) -> None:
    """路由的 `bbox`（单数）那一支也要如实：FLUX3 不消费它，原因点名"不消费框选区域"。"""
    result, stub = await _run(
        OPERATION_ERASE,
        {"resolution": "2K", "prompt": "擦掉左边的行人", "bbox": BOX},
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    assert submitted["sink_bbox"]["inputs"]["value"] == ""
    assert json.dumps(BOX, ensure_ascii=False) not in json.dumps(submitted, ensure_ascii=False)
    assert result.applied_params == ("prompt",)
    assert set(result.ignored_params) == {"resolution", "bbox"}
    assert "不消费框选区域" in result.ignored_params["bbox"]


async def test_C3_FLUX3扩图回退轨_分辨率比例ignored_提示词走上采样器(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """扩图路由不发 prompt ⇒ `raw.value` 保持模板里的旧扩边指令（不能为空）；
    正向编码接上采样器输出（B4b-1）。

    扩图默认是 SDXL（见 C1）；本用例用选路缝显式覆盖到
    `flux3_klein_outpaint`，继续钉住**回退轨**的旧口径（不删旧件、不回归）。
    """
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_OUTPAINT: OUTPAINT_WORKFLOW_ID}),
    )
    workflow = _workflow(OUTPAINT_WORKFLOW_ID)
    assert workflow["pos"]["inputs"]["text"] == ["up", 0], (
        "扩图模板的正向编码必须接上采样器输出"
    )
    workflow_raw = workflow["raw"]["inputs"]["value"]
    assert workflow_raw.startswith("Continue the scene beyond the existing image borders"), (
        "扩图路由不发 prompt ⇒ 模板必须保留旧扩边指令，不能是空串"
    )

    result, stub = await _run(
        OPERATION_OUTPAINT,
        {"resolution": "2K", "aspect_ratio": 1.333},
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    assert submitted["raw"]["inputs"]["value"] == workflow_raw
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert "2K" not in json.dumps(submitted, ensure_ascii=False)

    assert result.applied_params == ()
    assert set(result.ignored_params) == {"resolution", "aspect_ratio"}
    assert "768×512" in result.ignored_params["resolution"]


async def test_C3_FLUX3去背_空参数无ignored_源图注入(tmp_path: Path) -> None:
    """去背路由一个参数都不发：`ignored_params` 必须是空表，不许无中生有。

    同时钉"默认轨真是 FLUX3"：提交图里有 `unet`，**没有** BiRefNet 的 `bg_model`。
    产物是白底 RGB（无 alpha）——这是本 lane 的既定口径，不在单测里造像素。
    """
    result, stub = await _run(OPERATION_REMOVE_BACKGROUND, {}, tmp_path=tmp_path)

    submitted = stub.submitted()
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert "unet" in submitted, "默认轨不是 FLUX3（提交图里没有 UNETLoader）"
    assert "bg_model" not in submitted, "默认轨仍是 BiRefNet（提交图里还有 bg_model）"
    # B4b-1：去背路由不发 prompt ⇒ raw 保持模板里的旧去背指令（不能为空）；
    # 正向编码接上采样器输出。
    workflow_raw = _workflow(REMOVE_BG_WORKFLOW_ID)["raw"]["inputs"]["value"]
    assert workflow_raw.startswith("Remove the background completely")
    assert submitted["raw"]["inputs"]["value"] == workflow_raw
    assert submitted["pos"]["inputs"]["text"] == ["up", 0]
    assert submitted["up"]["class_type"] == "TextGenerate"
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"

    assert result.applied_params == ()
    assert result.ignored_params == {}


# ── C4：选路缝与 IOPaint 回退 ─────────────────────────────────────────


def test_C4_选路缝_只换被覆盖的操作_其余仍走各自默认() -> None:
    """`MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES` 的语义：**整表校验、逐操作生效、其余不动**。"""
    environ = {
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES: json.dumps(
            {OPERATION_ERASE: IOPAINT_WORKFLOW_ID}
        )
    }
    assert (
        resolve_local_workflow(OPERATION_SPECS[OPERATION_ERASE], environ=environ)
        == IOPAINT_WORKFLOW_ID
    )
    # 扩图默认是 SDXL；覆盖表没点它 ⇒ 解析结果仍是 SDXL。
    assert (
        resolve_local_workflow(OPERATION_SPECS[OPERATION_OUTPAINT], environ=environ)
        == SDXL_OUTPAINT_WORKFLOW_ID
    )
    assert (
        resolve_local_workflow(OPERATION_SPECS[OPERATION_REMOVE_BACKGROUND], environ=environ)
        == REMOVE_BG_WORKFLOW_ID
    )
    assert (
        resolve_local_workflow(OPERATION_SPECS[OPERATION_REDRAW], environ=environ)
        == REDRAW_WORKFLOW_ID
    )


async def test_C4_覆盖回IOPaint_擦除旧口径_框四落点_prompt如实ignored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """显式回退到 IOPaint：框仍按旧口径映射四落点；prompt 如实"没被读"。

    ★ P-216：判据落在**真实注入点**（文本落点的值有没有被写成用户 prompt），
    不扫「prompt」这个**词**——P-214 给本图补的死端占位 `sink_prompt`（货单
    ignored 的占位落点）节点名与 title 都含 "prompt"，扫子串会假阳性。
    """
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_ERASE: IOPAINT_WORKFLOW_ID}),
    )
    user_prompt = "擦掉左边的人"

    result, stub = await _run(
        OPERATION_ERASE,
        {
            "resolution": "2K",
            "aspect_ratio": 1.333,
            "prompt": user_prompt,
            "bboxes": [BOX],
        },
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    for node_id in ("bbox_x1", "bbox_y1", "bbox_x2", "bbox_y2"):
        assert submitted[node_id]["inputs"]["values.a"] == BOX, f"{node_id} 没拿到整框"
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"

    # IOPaint 图不该有 FLUX3 的 pos* 文本节点：出现即选路/注入串轨。
    pos_nodes = sorted(node_id for node_id in submitted if node_id.startswith("pos"))
    assert pos_nodes == [], f"IOPaint 提交图里混进了 FLUX3 文本节点：{pos_nodes}"

    # 逐点判"真实注入点"：任何字符串输入都不许被写成用户 prompt。
    # （旧判据扫整串 "prompt" 子串，会被 `sink_prompt` 这个**节点名**假阳性。）
    text_inputs = {
        f"{node_id}.{input_name}": value
        for node_id, node in submitted.items()
        for input_name, value in node.get("inputs", {}).items()
        if isinstance(value, str)
    }
    injected_spots = sorted(
        spot for spot, value in text_inputs.items() if user_prompt in value
    )
    assert injected_spots == [], (
        f"IOPaint 不读提示词：用户 prompt 被写进了提交图 {injected_spots}"
    )

    # 死端占位保持模板原值（空串）：写进去＝谎称"IOPaint 读到了提示词"。
    assert submitted["sink_prompt"]["inputs"]["value"] == ""

    assert result.applied_params == ("bboxes",)
    assert set(result.ignored_params) == {"resolution", "aspect_ratio", "prompt"}
    assert "IOPaint" in result.ignored_params["prompt"]
    assert "FLUX3" in result.ignored_params["prompt"]


async def test_C4_覆盖回qwen扩图_回体与提交体不回归(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """选路缝把扩图钉回 `qwen_image_outpaint`：旧固定提示词与 ignored 口径不变。"""
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_OUTPAINT: "qwen_image_outpaint"}),
    )
    manifest = _manifest("qwen_image_outpaint")
    template_prompt = _workflow("qwen_image_outpaint")["pos"]["inputs"]["prompt"]

    result, stub = await _run(
        OPERATION_OUTPAINT,
        {"resolution": "2K", "aspect_ratio": 1.333},
        tmp_path=tmp_path,
    )

    submitted = stub.submitted()
    assert submitted["pos"]["inputs"]["prompt"] == template_prompt
    assert submitted["load_source"]["inputs"]["image"] == UPLOADED_NAME
    assert submitted["sink_resolution"]["inputs"]["value"] == "1K"
    assert submitted["sink_aspect_ratio"]["inputs"]["value"] == 0.0
    assert "2K" not in json.dumps(submitted, ensure_ascii=False)

    assert result.applied_params == ()
    assert result.ignored_params == {
        "resolution": manifest["ignored_params"]["resolution"],
        "aspect_ratio": manifest["ignored_params"]["aspect_ratio"],
    }


async def test_C4_覆盖回IOPaint_多框出网前拒绝(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回退轨的旧闸还活着：多框在**出网之前**响亮失败（零上传、零提交）。"""
    monkeypatch.setenv(
        ENV_MEDIA_EDIT_LOCAL_WORKFLOW_OVERRIDES,
        json.dumps({OPERATION_ERASE: IOPAINT_WORKFLOW_ID}),
    )
    stub = _ComfyStub()
    http = httpx.AsyncClient(transport=httpx.MockTransport(stub.handler))
    editor = LocalMediaEditor(
        library=WorkflowLibrary(WORKFLOW_DIR),
        client=ComfyUIClient(base_url="http://comfy.test", http=http),
    )
    job = MediaEditJob(
        operation=OPERATION_ERASE,
        inputs=(MediaInput(role=INPUT_ROLE_SOURCE, data_uri=PNG_DATA_URI),),
        params={
            "resolution": "2K",
            "prompt": DEFAULT_ERASE_PROMPT,
            "bboxes": [BOX, {"x1": 50, "y1": 60, "x2": 70, "y2": 80}],
        },
        output_path=str(tmp_path / "out" / "multi.png"),
    )
    try:
        with pytest.raises(MediaEditUnsupportedError) as raised:
            await editor.run(job)
    finally:
        await http.aclose()

    assert "1 个框" in str(raised.value)
    assert "云轨" in str(raised.value)
    assert stub.requests == [], "拒绝要在出网之前"

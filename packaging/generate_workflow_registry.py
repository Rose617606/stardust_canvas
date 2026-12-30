r"""构建期生成**云轨**工作流注册表（P-474）。

## 它做什么

把 `src/canvas/model_registries.py` 的云模型名册机械展开成注册表文件：

| 名册 | 行数 | `media_type` |
|---|---|---|
| `IMAGE_MODELS` | 6 | `image` |
| `VIDEO_MODELS` | 8 | `video` |
| `AUDIO_MODELS` | 5 | `audio` |
| **合计** | **19** | |

每条＝条目级 schema（`id` / `display_name` / `track:"cloud"` / `media_type` /
`executor:{kind:<该条名册的 backend>, model_name:<model_name 或 id>}` /
`enabled:true` / `source:"cloud"` / `version`＝内容 hash）。**参数级不复制**——
`label` / `type` / `enum` / `range` / `default` 仍归名册与货单。

## 谁调用它

`packaging/build_desktop.ps1` 步骤⑦b：**组装产物**的
`resources/runtime-bundle/workflow-registry.json` 由本脚本现生成。

★ **不写 `-RuntimeBundleDir`（源目录）**：那可能是用户的 build-input
（如 `E:\R3.1-...\build-input`），构建过程不该往里落任何字节。
★ **不写 `comfyui-workflows/`**：`WorkflowLibrary.list_workflows` 会把该目录下每个
`*.json`（除 `.manifest.json`）当工作流 `load()`——注册表放进去，整张清单抛错。
本脚本在写盘**之前**拒绝这种 `--output`。

## 可复现

输出不含时间戳/随机序：同一份 `model_registries.py` 两次生成逐字节相同
（`tests/test_packaging_workflow_registry.py` 钉住这一条）。`version` 是条目内容
hash，由 `canvas.workflow_registry.entry_content_version` 计算——生成器不自己拼算法。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Final

# 构建脚本用随包 CPython 直接跑本文件；`src/` 不在 sys.path 里（不是安装态），
# 这里按脚本位置回溯到项目根。Why 不用 cwd：构建脚本的契约是"不读 cwd"。
PROJECT_ROOT: Final = Path(__file__).resolve().parents[1]
SRC_DIR: Final = PROJECT_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from canvas.model_registries import (  # noqa: E402 — 依赖上面的 sys.path 注入
    AUDIO_MODELS,
    IMAGE_MODELS,
    VIDEO_MODELS,
)
from canvas.workflow_registry import (  # noqa: E402
    MEDIA_TYPE_AUDIO,
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_VIDEO,
    RegistryEntry,
    RegistryStore,
    make_cloud_entry,
)

#: 验收口径：云目录全集 6 图 ＋ 8 视频 ＋ 5 音频 = 19。
EXPECTED_CLOUD_ENTRY_COUNT: Final = 19

#: 名册 → 媒体类型。顺序就是注册表文件里的行序（图 → 视频 → 音频）。
CLOUD_MODEL_SOURCES: Final = (
    (IMAGE_MODELS, MEDIA_TYPE_IMAGE),
    (VIDEO_MODELS, MEDIA_TYPE_VIDEO),
    (AUDIO_MODELS, MEDIA_TYPE_AUDIO),
)

#: 工作流库目录名（与 `engines.workflow_library.DEFAULT_WORKFLOW_DIR_NAME` 同值）。
#: Why 这里写字面量而不是 import 引擎层：生成器只需要这一个判据，装引擎层会把
#: 整个库（含 logger/格式闸）拖进构建期进程；同值关系由测试的落点用例守。
FORBIDDEN_OUTPUT_DIRECTORY_NAME: Final = "comfyui-workflows"


def build_cloud_entries() -> tuple[RegistryEntry, ...]:
    """名册机械展开 → 19 条云条目（顺序固定：图 → 视频 → 音频）。"""
    entries: list[RegistryEntry] = []
    for models, media_type in CLOUD_MODEL_SOURCES:
        for model in models:
            workflow_id = model["id"]
            raw_display_name = model.get("name")
            display_name = (
                raw_display_name
                if isinstance(raw_display_name, str) and raw_display_name != ""
                else workflow_id
            )
            # 执行器 kind 是**该条名册的 backend**（minimax_v3 / kling / seedance /
            # veo3 / openai / …）——不是统一写成 minimax_v3。
            backend = model.get("backend")
            if not isinstance(backend, str) or backend == "":
                raise SystemExit(
                    f"名册条目 {workflow_id!r} 缺 backend，无法派生 executor.kind"
                )
            # 名册里少数条目没有 `model_name`（Midjourney 家族、Speech-2.8-HD）；
            # v1 的云执行器仍要一个可指名的模型名 ⇒ 用 id 兜底（与名册 id 同值）。
            raw_model_name = model.get("model_name")
            model_name = (
                raw_model_name
                if isinstance(raw_model_name, str) and raw_model_name != ""
                else workflow_id
            )
            entries.append(
                make_cloud_entry(
                    workflow_id=workflow_id,
                    display_name=display_name,
                    media_type=media_type,
                    executor_kind=backend,
                    model_name=model_name,
                )
            )

    if len(entries) != EXPECTED_CLOUD_ENTRY_COUNT:
        raise SystemExit(
            f"云注册表条数不符：期望 {EXPECTED_CLOUD_ENTRY_COUNT}，实际 {len(entries)}"
        )
    ids = [entry.workflow_id for entry in entries]
    if len(set(ids)) != len(ids):
        duplicates = sorted({workflow_id for workflow_id in ids if ids.count(workflow_id) > 1})
        raise SystemExit(f"云注册表 id 重号：{duplicates}")
    return tuple(entries)


def _reject_workflow_directory_output(output_path: Path) -> None:
    """拒绝把注册表写进工作流库目录（扫描坑，见模块头）。"""
    if any(
        part.lower() == FORBIDDEN_OUTPUT_DIRECTORY_NAME
        for part in output_path.parts
    ):
        raise SystemExit(
            f"拒绝把注册表写进 {FORBIDDEN_OUTPUT_DIRECTORY_NAME}/："
            "WorkflowLibrary.list_workflows 会把该目录下每个 *.json 当工作流 load()"
            f"（--output {output_path}）"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="生成云轨工作流统一注册表（P-474，构建期）"
    )
    parser.add_argument(
        "--output",
        required=True,
        help="注册表落点（JSON 文件；父目录不存在会创建）",
    )
    arguments = parser.parse_args(argv)
    output_path = Path(arguments.output).resolve()
    _reject_workflow_directory_output(output_path)

    entries = build_cloud_entries()
    RegistryStore(output_path).write(entries)
    print(f"工作流注册表：{len(entries)} 条云行 → {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

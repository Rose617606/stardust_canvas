r"""P-474 构建期云注册表生成器：**19 条云行、H3 四条字段正确、可复现**。

## 这一件钉什么

`packaging/generate_workflow_registry.py` 是**构建期**那一半：它把
`src/canvas/model_registries.py` 的 `IMAGE_MODELS`（6）／`VIDEO_MODELS`（8）／
`AUDIO_MODELS`（5）机械展开成 **19 条**云行，落到 `--output` 指的那份 JSON。

红先行：生成器不存在时本文件 collection 就红；生成器写歪（少一条、H3 字段错、
带时间戳不可复现、把文件写进 `comfyui-workflows/`）时下面每条各自红。

## 为什么钉 H3 四条

H3 家族是 P-474 的验收夹具（3 视频＋1 音频）。其余 15 条只钉"条数/媒体分布/
公共字段"，不把每个云模型的展示名抄进测试——那是 `model_registries.py` 的事，
抄一份只会让两边一起改、没人守约。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
GENERATOR = PROJECT_ROOT / "packaging" / "generate_workflow_registry.py"
EXPECTED_CLOUD_ROW_COUNT = 19
EXPECTED_MEDIA_COUNTS = {"image": 6, "video": 8, "audio": 5}
HEX_DIGEST_PATTERN = re.compile(r"^[0-9a-f]{64}$")


def _run_generator(output: Path) -> subprocess.CompletedProcess[str]:
    # Why 强制 UTF-8：拒绝路径的中文消息在 Windows 上会按控制台代码页写 stderr，
    # 父进程按 UTF-8 读会炸在解码线程里（读回 None，断言变成 TypeError 而不是红）。
    environment = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    return subprocess.run(
        [sys.executable, str(GENERATOR), "--output", str(output)],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=environment,
        timeout=120,
    )


def _load_rows(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1, payload
    rows = payload["workflows"]
    assert isinstance(rows, list)
    return rows


def _assert_versions_are_content_hashes(path: Path) -> None:
    """`version` 必须是**条目内容 hash**，不只是 64 位十六进制。

    Why 单独一条：形状对了但算法漂了（比如把时间戳/键序算进去），两份"看起来
    都合法"的注册表其实是两个版本号体系——将来做增量更新会当场失效。
    """
    from canvas.workflow_registry import entry_content_version, parse_registry_payload

    payload = json.loads(path.read_text(encoding="utf-8"))
    for entry in parse_registry_payload(payload, source=path):
        assert entry.version == entry_content_version(entry), entry.workflow_id


def test_生成器产出19条云行且H3四条字段正确(tmp_path: Path) -> None:
    output = tmp_path / "workflow-registry.json"

    result = _run_generator(output)

    assert result.returncode == 0, f"stdout={result.stdout}\nstderr={result.stderr}"
    rows = _load_rows(output)
    _assert_versions_are_content_hashes(output)
    assert len(rows) == EXPECTED_CLOUD_ROW_COUNT, len(rows)
    assert {row["media_type"] for row in rows} == {"image", "video", "audio"}
    media_counts = {
        media_type: sum(1 for row in rows if row["media_type"] == media_type)
        for media_type in EXPECTED_MEDIA_COUNTS
    }
    assert media_counts == EXPECTED_MEDIA_COUNTS
    for row in rows:
        assert row["track"] == "cloud"
        assert row["source"] == "cloud"
        assert row["enabled"] is True
        assert isinstance(row["executor"]["kind"], str)
        assert row["executor"]["kind"], row
        assert isinstance(row["executor"]["model_name"], str)
        assert row["executor"]["model_name"]
        assert HEX_DIGEST_PATTERN.fullmatch(row["version"]), row

    by_id = {row["id"]: row for row in rows}
    # P-474：executor.kind 必须**按各条名册的 backend 派生**，不能统一写成
    # minimax_v3（Kling/Seedance/Veo/OpenAI/Midjourney… 都不是它）。
    expected_executors = {
        "MiniMax-H3": {"kind": "minimax_v3", "model_name": "MiniMax-H3"},
        "kling-video-o1": {"kind": "kling", "model_name": "kling-video-o1"},
        "seedance2.0": {"kind": "seedance", "model_name": "seedance2.0"},
        "veo-3.1-generate-001": {"kind": "veo3", "model_name": "veo-3.1-generate-001"},
        "gpt-image-2": {"kind": "openai", "model_name": "gpt-image-2"},
        # 名册里没有 `model_name` 的条目：用 id 兜底。
        "midjourney-8.2": {"kind": "midjourney", "model_name": "midjourney-8.2"},
        "speech-2.8-hd": {"kind": "minimax_tts", "model_name": "speech-2.8-hd"},
    }
    for workflow_id, expected_executor in expected_executors.items():
        assert workflow_id in by_id, workflow_id
        assert by_id[workflow_id]["executor"] == expected_executor, workflow_id
    expected_h3 = {
        "MiniMax-H3": {
            "display_name": "MiniMax H3",
            "media_type": "video",
            "model_name": "MiniMax-H3",
        },
        "MiniMax-H3-Max": {
            "display_name": "MiniMax H3 Max",
            "media_type": "video",
            "model_name": "MiniMax-H3-Max",
        },
        "MiniMax-H3-Max-Turbo": {
            "display_name": "MiniMax H3 Max Turbo",
            "media_type": "video",
            "model_name": "MiniMax-H3-Max-Turbo",
        },
        "MiniMax-H3 Audio": {
            "display_name": "MiniMax H3 Audio",
            "media_type": "audio",
            "model_name": "MiniMax-H3 Audio",
        },
    }
    for workflow_id, expected in expected_h3.items():
        assert workflow_id in by_id, workflow_id
        row = by_id[workflow_id]
        assert row["display_name"] == expected["display_name"]
        assert row["media_type"] == expected["media_type"]
        assert row["executor"] == {
            "kind": "minimax_v3",
            "model_name": expected["model_name"],
        }


def test_生成器产出可复现(tmp_path: Path) -> None:
    """同一份源码两次生成**字节级相同**——注册表里不许藏时间戳/随机序。"""
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"

    assert _run_generator(first).returncode == 0
    assert _run_generator(second).returncode == 0

    assert first.read_bytes() == second.read_bytes()


def test_生成器拒绝把注册表写进工作流目录(tmp_path: Path) -> None:
    """★ 落点坑：`WorkflowLibrary.list_workflows` 会把 `comfyui-workflows/` 下每个
    `*.json`（除 `.manifest.json`）当工作流 `load()`——注册表放进去会让整张清单抛错。

    生成器必须在**写盘之前**拒绝这种 --output。
    """
    output = tmp_path / "comfyui-workflows" / "workflow-registry.json"

    result = _run_generator(output)

    assert result.returncode != 0
    assert "comfyui-workflows" in (result.stdout + result.stderr)
    assert not output.exists()

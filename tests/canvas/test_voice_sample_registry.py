"""P-36 边车单元测试：`canvas.voice_sample_registry`。

钉的是“克隆 demo 音频 → 按 voice_id 可查的边车 → voices 合并”的本地半面：
原子写、坏文件不炸、并发不丢行/不半写、上游样本优先。
"""

from __future__ import annotations

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from canvas.voice_sample_registry import (
    VOICE_SAMPLE_REGISTRY_FILENAME,
    merge_voice_samples,
    read_voice_samples,
    record_voice_sample,
    voice_sample_registry_path,
)

VOICE_A = "hub_voice_a"
VOICE_B = "hub_voice_b"
SAMPLE_A = "output_files/media_edit/demo-a.mp3"
SAMPLE_B = "output_files/media_edit/demo-b.mp3"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_记录后读回_落点与形状(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    asyncio.run(record_voice_sample(workspace, VOICE_A, SAMPLE_A))

    registry = voice_sample_registry_path(workspace)
    assert registry.name == VOICE_SAMPLE_REGISTRY_FILENAME
    assert registry.parent == workspace / "output_files" / "media_edit"
    assert json.loads(registry.read_text(encoding="utf-8")) == {VOICE_A: SAMPLE_A}
    assert asyncio.run(read_voice_samples(workspace)) == {VOICE_A: SAMPLE_A}


def test_缺文件_读回空表(tmp_path: Path) -> None:
    assert asyncio.run(read_voice_samples(tmp_path / "ws")) == {}


def test_坏JSON_读回空表并warn(tmp_path: Path, caplog: Any) -> None:
    workspace = tmp_path / "ws"
    _write(voice_sample_registry_path(workspace), "{not-json")

    assert asyncio.run(read_voice_samples(workspace)) == {}
    assert "voice sample registry is not valid JSON" in caplog.text


def test_非对象与坏行_跳过但保留好行(tmp_path: Path, caplog: Any) -> None:
    workspace = tmp_path / "ws"
    _write(
        voice_sample_registry_path(workspace),
        json.dumps(
            {
                VOICE_A: SAMPLE_A,
                "": "output_files/media_edit/empty-id.mp3",
                VOICE_B: 123,
                "hub_ok": SAMPLE_B,
            }
        ),
    )

    assert asyncio.run(read_voice_samples(workspace)) == {
        VOICE_A: SAMPLE_A,
        "hub_ok": SAMPLE_B,
    }
    assert "skipped an invalid row" in caplog.text


def test_坏JSON后记录_覆盖成合法表(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    _write(voice_sample_registry_path(workspace), "[]")
    asyncio.run(record_voice_sample(workspace, VOICE_A, SAMPLE_A))

    assert asyncio.run(read_voice_samples(workspace)) == {VOICE_A: SAMPLE_A}


def test_并发记录_不丢行且无半写残留(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    entries = [(f"hub_{index}", f"output_files/media_edit/demo-{index}.mp3") for index in range(20)]

    async def record_all() -> None:
        await asyncio.gather(
            *(record_voice_sample(workspace, voice_id, sample) for voice_id, sample in entries)
        )

    asyncio.run(record_all())

    registry = voice_sample_registry_path(workspace)
    payload = json.loads(registry.read_text(encoding="utf-8"))
    assert payload == dict(entries)
    temp_files = list(registry.parent.glob(f".{registry.name}.tmp-*"))
    assert temp_files == [], f"原子写残留临时文件：{temp_files!r}"


def test_同步并发写_锁串行不丢行(tmp_path: Path) -> None:
    """`_record_sync` 是锁内的临界区；线程池并发也只留完整表。"""
    from canvas.voice_sample_registry import _record_sync

    workspace = tmp_path / "ws"
    entries = [(f"hub_sync_{index}", f"output_files/media_edit/sync-{index}.mp3") for index in range(20)]

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda pair: _record_sync(voice_sample_registry_path(workspace), *pair), entries))

    payload = json.loads(voice_sample_registry_path(workspace).read_text(encoding="utf-8"))
    assert payload == dict(entries)


def test_合并_边车补缺_上游优先() -> None:
    voices = [
        {"voice_id": VOICE_A, "name": "A"},
        {"voice_id": VOICE_B, "name": "B", "sample_audio": "https://upstream.example/b.mp3"},
        {"voice_id": "hub_no_sample", "name": "C"},
    ]
    samples = {VOICE_A: SAMPLE_A, VOICE_B: SAMPLE_B, "hub_no_sample": "output_files/media_edit/c.mp3"}

    merged = merge_voice_samples(voices, samples)

    assert merged[0]["sample_audio"] == SAMPLE_A
    assert merged[1]["sample_audio"] == "https://upstream.example/b.mp3", "上游样本优先，边车不许覆盖"
    assert merged[2]["sample_audio"] == "output_files/media_edit/c.mp3"
    # 不改原对象（调用方拿到的裸数组不被修改）。
    assert "sample_audio" not in voices[0]

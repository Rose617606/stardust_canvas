r"""克隆音色的试听样本边车（P-36）。

## 为什么需要它

MiniMax 平台 `POST /v1/get_voice` 的 `voice_cloning` 组**只回**
`{voice_id, description, created_time}`（官方 OpenAPI schema `VoiceCloningInfo`；
实读 `platform.minimax.cn/docs/api-reference/voice-management-get` 的
`.md` 副本）——**没有** `sample_audio`。而 `GET /api/speech/voices` 是音色面板
行首播放钮的唯一数据源（`web/src/voice/VoicePanel.tsx` 的 `voice-play-sample`，
只在 `voice.sample_audio !== undefined` 时渲染）。

声音克隆成功时平台可能回 `demo_audio`（只有调用方传了 `demo_text` 才会有；官方音色克隆页
注明预览按 T2A 计费）。**记录优先级**（用户定案）：

1. **有 `demo_audio`：记录 demo**（优先——那才是真正的克隆声音，且已计费）；
2. **没有 `demo_audio`**：由 `src/server/routers/voice_isolation.py` 的
   `voice_clone_route` 把**本次上传的输入素材**（`POST /api/upload` 落工作区的那份）
   的工作区相对路径交给本模块记录——**零额外 T2A**。

`speech_voices_route` 读到边车后并进对应音色克隆条目的 `sample_audio`。

★ **仍不偷偷加计量**：两种情形都**不替调用方补默认 `demo_text`**、不额外打 T2A；
边车格式与读写行为不变（形状见下节）。

## 形状与位置

- 落点：`<workspace>/output_files/media_edit/voice-samples.json`——与 demo 音频同目录
  （`media_asset_record.MEDIA_EDIT_OUTPUT_SUBDIR`），**不新开数据库**；
- 形状：`{"<voice_id>": "<工作区相对 POSIX 路径或 http(s) URL>"}`——两种值都吃
  `web/src/voice/voiceConstants.ts` 的 `voiceAudioUrl` 口径（http(s) 原样用，
  其余走 `/files/{path}`）；
- 写：整份读-改-写 ＋ 同目录临时名 → `os.replace`（原子替换；并发由模块级锁串行化），
  整段在 `asyncio.to_thread` 里做，不占事件循环；
- 读：文件缺失/不是 JSON/键值不合格**都不抛**——试听是可选增强，不能把音色列表拉挂；
  失败只 `logger.warning`（工程规范第 7 条：不静默）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from canvas.media_asset_record import MEDIA_EDIT_OUTPUT_SUBDIR

logger = logging.getLogger(__name__)

__all__: list[str] = [
    "VOICE_SAMPLE_REGISTRY_FILENAME",
    "VOICE_SAMPLE_REGISTRY_SUBDIR",
    "merge_voice_samples",
    "read_voice_samples",
    "record_voice_sample",
    "voice_sample_registry_path",
]

# 与 demo 音频同目录：`output_files/media_edit/`（`generate_output_path` 的默认落点）。
VOICE_SAMPLE_REGISTRY_SUBDIR: Final = MEDIA_EDIT_OUTPUT_SUBDIR
VOICE_SAMPLE_REGISTRY_FILENAME: Final = "voice-samples.json"

# 读-改-写是一段临界区：两个音色克隆请求并发收尾时，各自读到旧表再写回会丢一条。
# Why 用线程锁而不是 asyncio.Lock：临界区整段跑在 to_thread 的工作线程里，
# 事件循环上的协程锁跨不到那个线程。
_REGISTRY_LOCK: Final = threading.Lock()


def voice_sample_registry_path(workspace_dir: str | os.PathLike[str]) -> Path:
    """边车文件在盘上的绝对路径（目录不一定已存在）。"""
    return (
        Path(workspace_dir)
        / VOICE_SAMPLE_REGISTRY_SUBDIR
        / VOICE_SAMPLE_REGISTRY_FILENAME
    )


def _read_registry_sync(path: Path) -> dict[str, str]:
    """读边车；任何坏形状都折成"没有可用样本"（warn 后继续）。"""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as error:
        logger.warning("voice sample registry read failed: %s", error)
        return {}
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        logger.warning("voice sample registry is not valid JSON: %s", path)
        return {}
    if not isinstance(payload, Mapping):
        logger.warning("voice sample registry is not a JSON object: %s", path)
        return {}
    samples: dict[str, str] = {}
    for voice_id, sample_audio in payload.items():
        if (
            isinstance(voice_id, str)
            and voice_id != ""
            and isinstance(sample_audio, str)
            and sample_audio != ""
        ):
            samples[voice_id] = sample_audio
        else:
            logger.warning(
                "voice sample registry skipped an invalid row (voice_id=%r)", voice_id
            )
    return samples


def _write_registry_sync(path: Path, samples: Mapping[str, str]) -> None:
    """原子写：同目录临时名 → `os.replace`（半截文件不会成为下一次读的输入）。

    临时名含 `.tmp-`：资产走查的恒定忽略集把它盖住
    （`vault_reconcile.ATOMIC_RENAME_TEMP_GLOBS`），窗口期内不会被当成孤儿入册。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex}")
    try:
        temp_path.write_text(
            json.dumps(dict(samples), ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(temp_path, path)
    finally:
        try:
            temp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            logger.warning(
                "voice sample registry temp cleanup failed: %s", temp_path
            )


def _record_sync(path: Path, voice_id: str, sample_audio: str) -> None:
    """读-改-写整段在锁内（并发音色克隆不丢行）。"""
    with _REGISTRY_LOCK:
        samples = _read_registry_sync(path)
        if samples.get(voice_id) == sample_audio:
            return
        samples[voice_id] = sample_audio
        _write_registry_sync(path, samples)


async def record_voice_sample(
    workspace_dir: str | os.PathLike[str], voice_id: str, sample_audio: str
) -> None:
    """记录一条 `voice_id → 试听样本`（best-effort：失败只 warn，不拖垮已成功的音色克隆）。

    调用方已保证两者来自一次成功的音色克隆；这里仍做形状校验（防御外部/未来调用方）。
    """
    if not isinstance(voice_id, str) or voice_id == "":
        logger.warning("voice sample registry ignored an empty voice_id")
        return
    if not isinstance(sample_audio, str) or sample_audio == "":
        logger.warning(
            "voice sample registry ignored an empty sample for voice_id=%s", voice_id
        )
        return
    path = voice_sample_registry_path(workspace_dir)
    try:
        await asyncio.to_thread(_record_sync, path, voice_id, sample_audio)
    except (OSError, TypeError, ValueError) as error:
        # 磁盘满/只读、序列化怪异等：试听没了，但音色克隆本身已经成功——不把它变成请求失败。
        logger.warning(
            "voice sample registry write failed (voice_id=%s): %s",
            voice_id,
            error,
            exc_info=True,
        )


async def read_voice_samples(
    workspace_dir: str | os.PathLike[str],
) -> dict[str, str]:
    """读整张边车；没有/坏掉 ⇒ 空表（调用方照常回音色列表）。"""
    path = voice_sample_registry_path(workspace_dir)
    return await asyncio.to_thread(_read_registry_sync, path)


def merge_voice_samples(
    voices: Sequence[Mapping[str, Any]], samples: Mapping[str, str]
) -> list[dict[str, Any]]:
    """把边车里的 `sample_audio` 并进对应条目；上游自己给的优先。

    Why 上游优先：将来平台若在 `get_voice` 里真的回了样本，那份比本地边车新；
    边车只补"上游没有"的那一格。
    """
    merged: list[dict[str, Any]] = []
    for voice in voices:
        row = dict(voice)
        voice_id = row.get("voice_id")
        upstream_sample = row.get("sample_audio")
        has_upstream_sample = isinstance(upstream_sample, str) and upstream_sample != ""
        if isinstance(voice_id, str) and not has_upstream_sample:
            sample = samples.get(voice_id)
            if sample is not None:
                row["sample_audio"] = sample
        merged.append(row)
    return merged

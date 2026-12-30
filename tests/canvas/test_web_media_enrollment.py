"""P4 · yt-dlp 入册尾段——候选搬进落点 ＋ 入册。

被测的那一段：`classifyAsset` → `generatePath(outputType, requestedName,
extension)` → `fs.rename(staging→target)` → `relativePath` → `recordAsset({path,
type, prompt:"", model:"yt-dlp", description:`Downloaded from ${request.url}`,
session_id, turn_id, source_tool:"yt-dlp", time}, source_node_id)` →
`assets.push({kind, path})` → `{ok:true, type, assets}`。

夹具：**真** `Canvas`（真 vault ＋ 真 `canvas.json`）＋ 假 `run_process`（把
"下载产物"写进**真** staging 目录）——不出网、不碰 8102、不碰一次性端到端工作区。
staging 的落点从命令行 `--paths` 那一格读（那是 `web_media_download_args` 自己拼进去的
位置，不是测试另算的）。
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest

from canvas import file_move, misc_ops
from canvas.media_asset_record import MediaRecordingError, RecordingOutcome
from canvas.service import Canvas

URL = "https://example.com/watch?v=p4"
SUBDIR = "output_files/yt_dlp"


# ── 夹具 ────────────────────────────────────────────────────────────────


def _service(workspace: Path) -> Canvas:
    """真 `Canvas`（一构造就建工作区/.stardust、开库——`src/canvas/service.py` 的 `Canvas.__init__`）。"""
    return Canvas(workspace / "canvas.json")


def _install_download(monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes]) -> list[str]:
    """把 `run_process` 换成"下载成功"的桩：产物写进**真** staging 目录。"""
    seen: list[str] = []

    async def fake_run(executable: str, args: list[str]) -> str:
        staging = args[args.index("--paths") + 1]
        seen.append(staging)
        Path(staging).mkdir(parents=True, exist_ok=True)
        for name, payload in files.items():
            (Path(staging) / name).write_bytes(payload)
        return ""

    monkeypatch.setattr(misc_ops, "run_process", fake_run)
    return seen


async def _download(
    service: Canvas | None,
    base_dir: Path | str,
    *,
    session_id: str | None = None,
    **request: Any,
) -> dict[str, Any]:
    web = misc_ops.WebMedia(str(base_dir))
    payload = {"type": "download_subtitles", "url": URL, **request}
    return await web.download(
        payload, "python", "/yt-dlp", canvas_service=service, session_id=session_id
    )


# ── 主路径 ──────────────────────────────────────────────────────────────


async def test_尾段_产物搬进output_files_入册_回体assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """★ 主路径：搬进落点 → 入册一行 → 回体 `{ok,type,assets}`。

    单候选、没给 `filename` ⇒ 名字＝`path.basename(sourcePath, extension)`。
    """
    workspace = tmp_path / "ws"
    service = _service(workspace)
    payload = b"1\n00:00:00,000 --> 00:00:01,000\nhi\n"
    _install_download(monkeypatch, {"demo.en.srt": payload})

    result = await _download(service, tmp_path / "cwd")

    relative = f"{SUBDIR}/demo.en.srt"
    assert result == {
        "ok": True,
        "type": "download_subtitles",
        "assets": [{"kind": "subtitle", "path": relative}],
    }
    assert (workspace / relative).read_bytes() == payload
    # 收尾的 `finally`：staging 目录本体删掉，父目录留空。
    tmp_root = tmp_path / "cwd" / ".stardust" / "tmp"
    assert list(tmp_root.iterdir()) == []
    # 入册行的 metadata —— 各字段期望值见下方断言。
    row = service.vault.get_by_path(relative)
    assert row is not None
    metadata = row["metadata"]
    assert metadata["prompt"] == ""
    assert metadata["model"] == "yt-dlp"
    assert metadata["description"] == f"Downloaded from {URL}"
    assert metadata["source_tool"] == "yt-dlp"
    assert metadata["time"].endswith("Z")
    # 没给 session ⇒ **省键**（JSON 序列化会丢掉值为 undefined 的键）。
    assert "session_id" not in metadata
    assert "turn_id" not in metadata
    # 画布那一半：新节点挂在资产行上（`assetId` 在节点顶层，
    # 索引口径见 `src/canvas/protocol.py` 的 `build_asset_index`）。
    canvas = await service.get_canvas()
    assert [n.get("assetId") for n in canvas.get("nodes") or []] == [row["id"]]


async def test_给了session_写进行metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`session_id: rootSessionId`——值来自请求头那一支（`x-session-id`）。"""
    workspace = tmp_path / "ws"
    service = _service(workspace)
    _install_download(monkeypatch, {"demo.mp3": b"audio"})

    result = await _download(
        service, tmp_path / "cwd", session_id="sess-p4", type="download_audio"
    )

    relative = f"{SUBDIR}/demo.mp3"
    assert result == {"ok": True, "type": "download_audio", "assets": [{"kind": "audio", "path": relative}]}
    metadata = service.vault.get_by_path(relative)["metadata"]
    assert metadata["session_id"] == "sess-p4"
    # `turn_id`：本仓没有回合计数器 ⇒ 恒 None ⇒ 省键（`src/canvas/recent_outputs.py` 的 `current_turn_id`）。
    assert "turn_id" not in metadata


async def test_给了filename_多候选带序号(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`request.filename ? (candidates.length === 1 ? filename : `${filename}-${index+1}`)`
    ——两个候选 ⇒ 各带 `-1` / `-2` 序号。"""
    workspace = tmp_path / "ws"
    service = _service(workspace)
    _install_download(monkeypatch, {"a.mp4": b"A" * 10, "b.mp4": b"B" * 10})

    result = await _download(
        service, tmp_path / "cwd", filename="素材", type="download_video"
    )

    paths = sorted(asset["path"] for asset in result["assets"])
    assert paths == [f"{SUBDIR}/素材-1.mp4", f"{SUBDIR}/素材-2.mp4"]
    assert sorted((workspace / path).stat().st_size for path in paths) == [10, 10]


# ── 搬移：同盘原子 / 跨盘回退（P2 同源面）────────────────────────────────


async def test_同盘_仍走原子replace_copy不跑(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同盘不许退化：搬移那一跳仍是 `os.replace`（原子性照旧），copy 只留给跨盘。"""
    workspace = tmp_path / "ws"
    service = _service(workspace)
    _install_download(monkeypatch, {"demo.mp4": b"x"})
    calls: list[tuple[str, str]] = []
    real_replace = file_move.os.replace

    def recording_replace(src: Any, dst: Any) -> None:
        calls.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(file_move.os, "replace", recording_replace)
    monkeypatch.setattr(
        file_move.shutil, "copy2", lambda *args, **kwargs: pytest.fail("同盘不该走 copy")
    )

    await _download(service, tmp_path / "cwd")

    expected = str(workspace / SUBDIR / "demo.mp4")
    assert any(dst == expected for _src, dst in calls), calls


async def test_跨盘_staging在另一只盘_搬得进落点(monkeypatch: pytest.MonkeyPatch) -> None:
    """★ P2 同源面（`fs.rename` 跨盘必败）：staging 在**另一只盘**（服务进程 cwd）时，
    落点那一跳要回退 copy（`EXDEV`），产物依然进工作区、依然入册。

    用**真跨盘 fixture**（工作区建在本仓那只盘上），不靠 mock 造 errno。
    没有第二只盘的环境 skip（判据＝盘符；不是假绿）。
    """
    base = Path(__file__).resolve().parents[2] / "temp" / "p4-verify"
    base.mkdir(parents=True, exist_ok=True)
    workspace = Path(tempfile.mkdtemp(prefix="ws-", dir=base))
    cwd_dir = Path(tempfile.mkdtemp(prefix="cwd-p4-"))
    try:
        if Path(tempfile.gettempdir()).drive.lower() == workspace.drive.lower():
            pytest.skip("本机临时目录与工作区同盘，跨盘这一格测不到")
        service = _service(workspace)
        _install_download(monkeypatch, {"demo.mp4": b"cross-drive"})

        result = await _download(service, cwd_dir)

        assert result["ok"] is True
        landed = workspace / SUBDIR / "demo.mp4"
        assert landed.read_bytes() == b"cross-drive"
        assert service.vault.get_by_path(f"{SUBDIR}/demo.mp4") is not None
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
        shutil.rmtree(cwd_dir, ignore_errors=True)


# ── 失败面 ──────────────────────────────────────────────────────────────


async def test_未接线_响亮拒而不是静默跳过(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """没注入工作区服务时**响亮拒**——静默跳过入册＝"文件在盘上、库里没行"（本仓出现过这种故障）。"""
    _install_download(monkeypatch, {"demo.mp4": b"x"})

    with pytest.raises(RuntimeError) as raised:
        await _download(None, tmp_path / "cwd")

    assert str(raised.value) == misc_ops.ENROLLMENT_NOT_WIRED_MESSAGE


async def test_入册被拒_整条回失败(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`recordAsset` 入册被拒是**抛** ⇒ 整条 `download` 失败。

    共用件 `record()` 不抛（它按 `tryRecordAsset` 的"失败只 warn"语义）⇒ 尾段
    必须**看返回值**把那一格重新抛出来，否则会回一个"成功但没入册"的假体。
    """
    workspace = tmp_path / "ws"
    service = _service(workspace)
    _install_download(monkeypatch, {"demo.mp4": b"x"})
    reason = f"recordAsset: failed to enroll {SUBDIR}/demo.mp4: rejected"

    class _RejectingRecorder:
        def __init__(self, **_kwargs: Any) -> None: ...

        async def record(self, **_kwargs: Any) -> RecordingOutcome:
            return RecordingOutcome(enrolled=False, reason=reason)

    monkeypatch.setattr(misc_ops, "MediaAssetRecorder", _RejectingRecorder)

    with pytest.raises(MediaRecordingError) as raised:
        await _download(service, tmp_path / "cwd")

    assert str(raised.value) == reason
    # 产物已经在盘上（搬移先于入册）——失败不回滚盘上那一件。
    assert (workspace / SUBDIR / "demo.mp4").read_bytes() == b"x"

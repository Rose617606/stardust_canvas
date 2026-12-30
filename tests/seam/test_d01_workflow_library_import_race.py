r"""D-01 接缝红测：工作流库**同名导入**的查-写竞态（test-only）。

## 这条证什么

两个**真 OS 进程**同时把同名（`w.json`）工作流导入同一个库目录。产品出口只有
**一种**（协调方独立复核钉死）：

- **A 自动唯一命名**：两发都成功（200）；第一发拿 `w`、第二发自动退避到 `w-1`；
  盘上是 `w.json` ＋ `w-1.json`，两份内容各自保留；**先落的 `w.json` 字节不被
  后写者改动**。

依据（三处同口径）：
- `server/routers/comfyui_workflows.py` 的导入出口表：「重名｜自动退避 `名字-1`、
  `名字-2`…」（`import_workflow_route` 的 docstring）；
- 正常绿测 `tests/server/test_comfyui_workflows_routes.py` 已钉「同名导入 200、
  新 id `w-1`、旧文件字节不变」；
- 既有并发哨兵 `tests/server/test_workflow_library_write_concurrency.py` 期望
  两 200 ＋ `w/w-1`。

**409／423「明确冲突」不是本路由的产品出口**，本文件不接受它。

修前（早期实现）：`_unique_workflow_id` 先查存在性、路由随后 `write_bytes`
（`server/routers/comfyui_workflows.py` 的 `_unique_workflow_id` 与
`import_workflow_route`）——两发都选中 `w`、都回 200，后写者覆盖先写者，盘上只剩
一个文件。**这就是本文件修前红的位置**；现在路由走 `WorkflowLibrary.save` 的
「暂存件 → `os.link` 原子发布」，本文件应绿，栅栏见下节。

## 判据（每条单独响，不只断状态码）

1. 两发状态**都是 200**（非 200 即契约外出口）；
2. 两发回体的 `workflow.id` 合起来**恰好是** `w` 与 `w-1`；
3. 盘上恰好是 `w.json` ＋ `w-1.json` 两个文件；
4. 每个文件的内容**字节完全等于**拿到那个 id 的那一发载荷——`w.json` 的字节属于拿
   `w` 的那发，也就是"先落的旧文件字节不变"；后写者若盖过它，内容就归错人；
5. 目录里不许留下临时件（`.tmp`／`.part`／`~$…` 一族）——EXDEV／写失败的清理
   契约也落在这条上。

## 确定性：栅栏钉在哪（改到新发布点）

子进程装**两道 rendezvous**，每一道都是「报到 → 父进程等两个 ready 都出现 → 放行」：

1. `WorkflowLibrary.save` 入口（`_save_with_barrier`）——两发都站在 D-01 发布例程
   的起点；
2. **内容写入那一刻**（`Path.write_bytes`，同目录）——修复态写的是
   `.import-*.pending` 暂存件，变异态（撤 staging+link）写的是候选名。
   ⇒ 两发**必在窗口会合**：修复态各自写唯一临时名、随后 `os.link` 发布；
   变异态两发同时站在「exists 已过、write 未落」。

子进程另记一个**证据点**：`os.link` 是否真的被走到（修复态的发布点）。
测试先断「两发都是 `save:released,write:released` 且 `publish=link`」——
栅栏没踩中就直接红，不让「没撞上」冒充绿。父进程等两个 ready 的上限见
`_READY_TIMEOUT_SECONDS`；超时仍放行，但 `_run_two_imports` 的 meeting 断言会响。

## 不证明

- 不证明 D-06（单写者启动检查，另有哨兵）；
- 不证明真机网关（8822／8823）的并发行为——本测试用真进程直调真路由，不占端口；
- 不证明真实世界"不加栅栏也丢"；栅栏只负责把窗口钉死。

## 隔离

库目录、`STARDUST_PLUGIN_DATA_DIR`、载荷、脚本全部在 pytest `tmp_path` 下；
不碰用户真实目录、不占 GPU、不占卡、不占固定端口、不改产品。
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from starlette.datastructures import UploadFile

import server.routers.comfyui_workflows as comfyui_workflows

# ── 契约面常量 ─────────────────────────────────────────────────────────

_WORKFLOW_DIR_ENV = "COMFYUI_WORKFLOW_DIR"
_PLUGIN_DATA_ENV = "STARDUST_PLUGIN_DATA_DIR"

#: 同名导入的那个名字——本测试的全部冲突都由"两发都叫它"引起。
_WORKFLOW_FILE_SUFFIX = ".json"
_UPLOAD_STEM = "w"
_UPLOAD_FILENAME = f"{_UPLOAD_STEM}{_WORKFLOW_FILE_SUFFIX}"

#: 产品出口表（`import_workflow_route` 的 docstring）：「重名｜自动退避
#: `名字-1`、`名字-2`…」——同名的第二发必须落在第一个退避名上。
_FIRST_FALLBACK_INDEX = 1
_FIRST_WORKFLOW_ID = _UPLOAD_STEM
_SECOND_WORKFLOW_ID = f"{_UPLOAD_STEM}-{_FIRST_FALLBACK_INDEX}"
_EXPECTED_WORKFLOW_IDS: frozenset[str] = frozenset(
    {_FIRST_WORKFLOW_ID, _SECOND_WORKFLOW_ID}
)
_EXPECTED_FILE_NAMES: frozenset[str] = frozenset(
    f"{workflow_id}{_WORKFLOW_FILE_SUFFIX}" for workflow_id in _EXPECTED_WORKFLOW_IDS
)

_TAG_A = "a"
_TAG_B = "b"

#: 两份内容必须可按字节区分：哪份留在盘上＝内容归谁，断言直接读字节。
_PAYLOADS: dict[str, bytes] = {
    _TAG_A: (
        b'{"1": {"class_type": "KSampler", '
        b'"inputs": {"seed": 11, "marker": "payload-a"}}}'
    ),
    _TAG_B: (
        b'{"1": {"class_type": "KSampler", '
        b'"inputs": {"seed": 22, "marker": "payload-b"}}}'
    ),
}

#: 本路由唯一的产品成功码（`IMPORT_SUCCESS_STATUS_CODE`，`HttpCode(200)`）。
_ACCEPTED_STATUS = 200

#: 临时件判据（EXDEV／写失败必须清掉的东西）。`.lock` 一族不算——那是修法可能
#: 留下的**常驻锁文件**，不是写盘临时件；把它判红会冤枉"库内写锁"那条修法。
_TEMP_NAME_MARKERS: tuple[str, ...] = (
    ".tmp",
    ".temp",
    ".part",
    ".partial",
    ".swp",
    ".swx",
)
_LOCK_SUFFIXES: tuple[str, ...] = (".lock",)
_OFFICE_TEMP_PREFIX = "~$"

#: 父进程等两个 ready 的上限。修法若把锁加在候选之前，第二个写者会被锁挡在
#: 栅栏外——到点就放行（它拿到 go 后会直接穿过去），仍按 A 断言。
_READY_TIMEOUT_SECONDS = 10.0
_FINISH_TIMEOUT_SECONDS = 90.0
_POLL_SECONDS = 0.01

#: 子进程在栅栏上最多等这么久；超时＝"另一个写者被更外层的锁挡住了"，
#: 照常继续（见模块头注"确定性"）。
_BARRIER_TIMEOUT_SECONDS = 20.0


# ── 子进程脚本（真路由、真进程；测试侧只包一层栅栏）────────────────────


_TWO_PROCESS_IMPORT_SCRIPT = r'''
import asyncio, io, json, os, sys, time
from pathlib import Path

workflow_dir = Path(sys.argv[1])
payload_path = Path(sys.argv[2])
tag = sys.argv[3]
barrier = Path(sys.argv[4])
src = sys.argv[5]
sys.path.insert(0, src)

from starlette.datastructures import UploadFile
import server.routers.comfyui_workflows as workflows

_barrier_save = "not_called"
_barrier_write = "not_called"
_publish_seen = False
_write_stage_done = False


def _wait_for_go(stage):
    """报到后等父进程放行；回 "released" / "timeout"（父进程一直没放行）。"""
    ready = Path(str(barrier) + "-ready-" + stage + "-" + tag)
    go = Path(str(barrier) + "-go-" + stage)
    ready.write_text("ready", encoding="utf-8")
    deadline = time.monotonic() + float(os.environ.get("D01_BARRIER_TIMEOUT", "20"))
    while not go.exists():
        if time.monotonic() >= deadline:
            return "timeout"
        time.sleep(0.005)
    return "released"


# 栅栏点①：两发都站在 `WorkflowLibrary.save` 入口（D-01 的发布例程起点）。
from engines.workflow_library import WorkflowLibrary

_original_save = WorkflowLibrary.save


def _save_with_barrier(self, filename, raw):
    global _barrier_save
    _barrier_save = _wait_for_go("save")
    return _original_save(self, filename, raw)


WorkflowLibrary.save = _save_with_barrier

# 栅栏点②：内容写入那一刻。修复态是 `.import-*.pending` 暂存写；变异态是
# 候选名直写。两发在这里**必在窗口会合**——修复态各自写唯一临时名、随后
# `os.link` 发布；变异态两发同时站在「exists 已过、write 未落」。
_original_write_bytes = Path.write_bytes


def _write_bytes_with_barrier(self, data):
    global _barrier_write, _write_stage_done
    if self.parent == workflow_dir and not _write_stage_done:
        _write_stage_done = True
        _barrier_write = _wait_for_go("write")
    return _original_write_bytes(self, data)


Path.write_bytes = _write_bytes_with_barrier

# 证据点（不设栅栏）：修复态的发布点 `os.link` 是否真的走到。
# 变异态（撤 staging+link）不会走到这里 ⇒ `publish="none"`，测试据此先响。
_original_link = os.link


def _link_with_marker(*args, **kwargs):
    global _publish_seen
    _publish_seen = True
    return _original_link(*args, **kwargs)


os.link = _link_with_marker


async def main():
    payload = payload_path.read_bytes()
    upload = UploadFile(file=io.BytesIO(payload), filename="w.json")
    started = time.time()
    response = await workflows.import_workflow_route(file=upload)
    ended = time.time()
    print(json.dumps({
        "tag": tag,
        "started": started,
        "ended": ended,
        "status": response.status_code,
        "body": response.body.decode("utf-8", errors="replace"),
        "barrier": "save:" + _barrier_save + ",write:" + _barrier_write,
        "publish": "link" if _publish_seen else "none",
    }), flush=True)


asyncio.run(main())
'''


@dataclass(frozen=True)
class _Reading:
    """一个进程的回体结果（原始 body 留着，状态码之外还要看错误体形状）。"""

    tag: str
    started: float
    ended: float
    status: int
    body: str
    barrier: str
    publish: str


# ── 解析与诊断 ─────────────────────────────────────────────────────────


def _json_object(text: str) -> dict[str, Any] | None:
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return payload if isinstance(payload, dict) else None


def _accepted_workflow_id(reading: _Reading) -> str | None:
    """200 回体里的 `workflow.id`；形状不对就是 `None`（由调用方判红）。"""
    payload = _json_object(reading.body)
    if payload is None:
        return None
    row = payload.get("workflow")
    if not isinstance(row, dict):
        return None
    workflow_id = row.get("id")
    return workflow_id if isinstance(workflow_id, str) and workflow_id else None


def _structured_error(reading: _Reading) -> dict[str, Any] | None:
    """错误体必须是 `{code: 非空串, message: 非空串}`（本仓错误体契约）。"""
    payload = _json_object(reading.body)
    if payload is None:
        return None
    code = payload.get("code")
    message = payload.get("message")
    if not isinstance(code, str) or not code.strip():
        return None
    if not isinstance(message, str) or not message.strip():
        return None
    return payload


def _workflow_files(root: Path) -> list[Path]:
    return sorted(path for path in root.iterdir() if path.is_file())


def _payload_owner(data: bytes) -> str:
    """这段字节属于哪一发的载荷；不属于任何一发＝混写／半截。"""
    for tag, payload in _PAYLOADS.items():
        if data == payload:
            return f"载荷 {tag}"
    return "未知内容（半截或混写）"


def _disk_report(root: Path) -> str:
    lines: list[str] = []
    for path in sorted(root.iterdir()):
        if path.is_file():
            lines.append(f"{path.name}={_payload_owner(path.read_bytes())}")
        else:
            lines.append(f"{path.name}=非文件")
    return "；".join(lines) if lines else "（空目录）"


def _readings_report(readings: list[_Reading]) -> str:
    lines: list[str] = []
    for reading in readings:
        workflow_id = _accepted_workflow_id(reading)
        structured = _structured_error(reading)
        lines.append(
            f"[{reading.tag}] 状态={reading.status} id={workflow_id!r} "
            f"barrier={reading.barrier!r} publish={reading.publish!r} "
            f"错误码={None if structured is None else structured.get('code')!r} "
            f"body={reading.body[:300]!r}"
        )
    return "\n".join(lines)


def _looks_like_temporary(name: str) -> bool:
    lowered = name.lower()
    if lowered.endswith(_LOCK_SUFFIXES) or lowered == ".lock":
        return False
    if name.startswith(_OFFICE_TEMP_PREFIX):
        return True
    return any(marker in lowered for marker in _TEMP_NAME_MARKERS)


def _temporary_leftovers(tmp_path: Path) -> list[Path]:
    return sorted(path for path in tmp_path.rglob("*") if _looks_like_temporary(path.name))


# ── 两进程执行面 ───────────────────────────────────────────────────────


def _release_stage(barrier: Path, stage: str, tags: list[str], timeout: float) -> bool:
    """等本道 rendezvous 的两个 ready 都出现再放行；回「两个都到齐了没」。

    ★ 返回值是**踩中判据**：超时放行时回 `False`，调用方据此判红——不然
    「一个进程先跑完、另一个才到」也会被当成"撞上了"。
    """
    ready_paths = [Path(f"{barrier}-ready-{stage}-{tag}") for tag in tags]
    go_path = Path(f"{barrier}-go-{stage}")
    deadline = time.monotonic() + timeout
    while not all(path.exists() for path in ready_paths):
        if time.monotonic() >= deadline:
            break
        time.sleep(_POLL_SECONDS)
    all_ready = all(path.exists() for path in ready_paths)
    go_path.write_text("go", encoding="utf-8")
    return all_ready


def _run_two_imports(tmp_path: Path, root: Path, plugin_data: Path) -> list[_Reading]:
    """起两个真进程同时导入同名工作流；回两边的回体结果。"""
    barrier = tmp_path / "import-go"
    src = Path(__file__).resolve().parents[2] / "src"
    script = tmp_path / "child-import.py"
    script.write_text(_TWO_PROCESS_IMPORT_SCRIPT, encoding="utf-8")

    payload_paths: dict[str, Path] = {}
    for tag, payload in _PAYLOADS.items():
        payload_path = tmp_path / f"payload-{tag}.json"
        payload_path.write_bytes(payload)
        payload_paths[tag] = payload_path

    environment = dict(os.environ)
    environment[_WORKFLOW_DIR_ENV] = str(root)
    environment[_PLUGIN_DATA_ENV] = str(plugin_data)
    environment["D01_BARRIER_TIMEOUT"] = str(_BARRIER_TIMEOUT_SECONDS)
    previous_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        str(src)
        if not previous_pythonpath
        else str(src) + os.pathsep + previous_pythonpath
    )

    processes: list[tuple[str, subprocess.Popen[str]]] = []
    for tag, payload_path in payload_paths.items():
        processes.append(
            (
                tag,
                subprocess.Popen(
                    [
                        sys.executable,
                        str(script),
                        str(root),
                        str(payload_path),
                        tag,
                        str(barrier),
                        str(src),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=environment,
                ),
            )
        )

    # 两道 rendezvous 依次放行：① 两发都进 `library.save`；② 两发都到
    # 内容写入那一刻（修复态＝写暂存件，变异态＝写候选名）。两道都**必须**
    # 两个 ready 到齐，否则这一跑不能用来证明竞态（模块头注"确定性"）。
    tags = list(payload_paths)
    save_meeting = _release_stage(barrier, "save", tags, _READY_TIMEOUT_SECONDS)
    write_meeting = _release_stage(barrier, "write", tags, _READY_TIMEOUT_SECONDS)
    assert save_meeting and write_meeting, (
        "两发没有都在新发布窗口会合（栅栏未踩中），本跑不能用来证明竞态："
        f" save_meeting={save_meeting} write_meeting={write_meeting}"
    )

    readings: list[_Reading] = []
    failures: list[str] = []
    for tag, process in processes:
        stdout, stderr = process.communicate(timeout=_FINISH_TIMEOUT_SECONDS)
        if process.returncode != 0:
            failures.append(f"子进程 {tag} 退出码 {process.returncode}；stderr:\n{stderr}")
            continue
        for line in stdout.splitlines():
            payload = _json_object(line)
            if payload is None or not {"tag", "started", "ended", "status"} <= set(payload):
                continue
            readings.append(
                _Reading(
                    tag=str(payload["tag"]),
                    started=float(payload["started"]),
                    ended=float(payload["ended"]),
                    status=int(payload["status"]),
                    body=str(payload.get("body", "")),
                    barrier=str(payload.get("barrier", "")),
                    publish=str(payload.get("publish", "")),
                )
            )
    assert not failures, "\n".join(failures)
    assert len(readings) == 2, f"两进程的读数没都读出来：{readings}"
    return readings


# ── 主测试：两进程同名导入 ─────────────────────────────────────────────


def test_两进程同导同名工作流_两发都成功且自动退避(tmp_path: Path) -> None:
    """产品唯一的出口：两发 200、id `w`/`w-1`、盘上两份、内容各归各。"""
    root = tmp_path / "workflows"
    root.mkdir()
    plugin_data = tmp_path / "plugin-data"
    plugin_data.mkdir()

    readings = _run_two_imports(tmp_path, root, plugin_data)

    # ★ 先证"两道栅栏都踩中、发布点走到了"：两发都报 `save:released,write:released`
    # 且 `publish=link`，否则下面的绿可能是"没撞上"的假绿。标记的原数据打到输出里。
    meeting = [
        reading
        for reading in readings
        if reading.barrier == "save:released,write:released"
    ]
    assert len(meeting) == 2, (
        "两发没有都在新发布窗口会合（栅栏未踩中），下面的绿不算数：\n"
        f"{_readings_report(readings)}"
    )
    assert all(reading.publish == "link" for reading in readings), (
        "修复态的发布点 `os.link` 没有走到（publish!=link）——实现或栅栏换了形状，"
        "请把栅栏改到新的原子发布点：\n"
        f"{_readings_report(readings)}"
    )
    print(
        "[D01-BARRIER-HIT] "
        + "; ".join(
            f"{reading.tag}: barrier={reading.barrier} publish={reading.publish}"
            for reading in readings
        )
    )

    # 再证"真的撞上了"：两个导入区间必须有交集，否则下面的断言证明不了竞态。
    # 栅栏正常工作时这必然成立；若某修法把串行化放在候选之前，第二个进程的
    # 区间仍覆盖了它等锁的那段，交集照样成立。
    overlap_start = max(reading.started for reading in readings)
    overlap_end = min(reading.ended for reading in readings)
    assert overlap_start < overlap_end, (
        "两进程的导入区间没有交集——这一跑没撞上，下面的断言无意义（重跑一次）：\n"
        f"{_readings_report(readings)}"
    )

    accepted = [reading for reading in readings if reading.status == _ACCEPTED_STATUS]
    rejected = [reading for reading in readings if reading.status != _ACCEPTED_STATUS]
    assert not rejected, (
        "同名导入只认「两发都成功」这一种出口（重名自动退避）；出现非 200 就是"
        "契约外出口（本路由没有冲突出口）：\n"
        f"{_readings_report(readings)}\n盘上：{_disk_report(root)}"
    )
    assert len(accepted) == 2, (
        "两发都应成功（重名自动退避到 `w-1`），实际成功数不对：\n"
        f"{_readings_report(readings)}\n盘上：{_disk_report(root)}"
    )

    leftovers = _temporary_leftovers(tmp_path)
    assert not leftovers, (
        "工作流库目录留下了临时件——写盘成功／失败都必须清理："
        f"{[str(path) for path in leftovers]}"
    )

    _assert_unique_naming(root, accepted)


def _assert_unique_naming(root: Path, accepted: list[_Reading]) -> None:
    """A 出口：两发 200 ⇒ id `w`/`w-1`、盘上两份、内容各归各、旧文件不被盖。"""
    ids = {reading.tag: _accepted_workflow_id(reading) for reading in accepted}
    missing_ids = [tag for tag, workflow_id in ids.items() if workflow_id is None]
    assert not missing_ids, (
        "200 回体里没有可用的 workflow.id——成功响应给不出那一发落成了谁："
        f"{_readings_report(accepted)}"
    )
    assert set(ids.values()) == _EXPECTED_WORKFLOW_IDS, (
        "两发都回 200，但 id 不是产品出口表钉的 `w` / `w-1`——同 id 就是后写者"
        "覆盖先写者（D-01 静默丢文件），其它名字也对不上自动退避契约：\n"
        f"期望={sorted(_EXPECTED_WORKFLOW_IDS)} 实际={sorted(set(ids.values()))}\n"
        f"{_readings_report(accepted)}\n盘上：{_disk_report(root)}"
    )

    files = _workflow_files(root)
    actual_names = {path.name for path in files}
    assert actual_names == _EXPECTED_FILE_NAMES, (
        "两发都成功，但盘上的文件不是 `w.json` ＋ `w-1.json`——有文件被丢了、"
        "或写到了别的名字：\n"
        f"期望={sorted(_EXPECTED_FILE_NAMES)} 实际={sorted(actual_names)}\n"
        f"{_readings_report(accepted)}\n盘上：{_disk_report(root)}"
    )
    for reading in accepted:
        workflow_id = ids[reading.tag]
        assert workflow_id is not None
        data = (root / f"{workflow_id}{_WORKFLOW_FILE_SUFFIX}").read_bytes()
        # 这条同时钉「旧文件字节不变」：拿到 `w` 的那发先落盘，后写者若盖过它，
        # `w.json` 的字节就会属于拿到 `w-1` 的那发，这里当场响。
        assert data == _PAYLOADS[reading.tag], (
            f"文件 {workflow_id}{_WORKFLOW_FILE_SUFFIX} 的内容不属于拿到它的那一发"
            f"（tag={reading.tag!r}）——旧文件被后写者盖掉或内容串写：\n"
            f"期望={_PAYLOADS[reading.tag]!r}\n实际={data!r}\n盘上：{_disk_report(root)}"
        )


# ── 第二个契约面：写盘失败必须结构化报错且不留临时件 ──────────────────


def test_写盘失败_回结构化错误且不留下临时件(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """库根是一个普通文件 ⇒ 写盘必然失败。

    契约不是"失败也要成功"，而是：①失败要**明确**（`{code, message}`，不许静默
    200）；②失败路径不许把临时件留在盘上（EXDEV／rename 失败的清理同一条）；
    ③原有路径不许被写坏。

    ★ 为什么把库根做成文件而不是把目标文件设成只读：只读目标在旧查-写实现里会
    先被 `exists()` 命中、退避到 `w-1`，写盘反而成功。现在 `WorkflowLibrary.save`
    第一步就是 `_require_workflow_dir(self.root)`：库根不是目录 ⇒ 在创建任何名字
    之前失败，任何写入（含 `.pending` 暂存件）都不会发生——失败路径仍测得到。
    """
    library_path = tmp_path / "library-is-a-file"
    library_path.write_bytes(b"not a directory")
    plugin_data = tmp_path / "plugin-data"
    plugin_data.mkdir()

    monkeypatch.setenv(_WORKFLOW_DIR_ENV, str(library_path))
    monkeypatch.setenv(_PLUGIN_DATA_ENV, str(plugin_data))

    async def _import_once() -> tuple[int, str]:
        upload = UploadFile(
            file=io.BytesIO(_PAYLOADS[_TAG_A]), filename=_UPLOAD_FILENAME
        )
        response = await comfyui_workflows.import_workflow_route(file=upload)
        return response.status_code, response.body.decode("utf-8", errors="replace")

    status, body = asyncio.run(_import_once())
    reading = _Reading(
        tag=_TAG_A,
        started=0.0,
        ended=0.0,
        status=status,
        body=body,
        barrier="n/a",
        publish="n/a",
    )

    assert status != _ACCEPTED_STATUS, (
        "写盘必然失败，却回了 200——这是静默成功，比报错更坏：\n"
        f"{_readings_report([reading])}"
    )
    structured = _structured_error(reading)
    assert structured is not None, (
        "写盘失败没有回 `{code, message}` 错误体——调用方无从分流：\n"
        f"{_readings_report([reading])}"
    )
    assert library_path.read_bytes() == b"not a directory", (
        "写盘失败把库根（原本是文件）写坏了或删掉了"
    )
    leftovers = _temporary_leftovers(tmp_path)
    assert not leftovers, (
        "写盘失败后盘上留下了临时件——EXDEV／rename 失败必须清理："
        f"{[str(path) for path in leftovers]}"
    )

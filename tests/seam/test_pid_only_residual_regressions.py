"""P2 pid-only 残差回归（原「已知缺陷」三件，2026-10-22 修复后转绿）。

对应口径：
- P-167：同目标 `replace` 的瞬时 `PermissionError` 走
  `durable_write.rename_with_retry`（[80,200,500,1000]ms 有界退避）。
- P-168：`Skills` 实例级 `RLock` 包住 toggle 的「读-改-写＋落盘」；
  `set_user_overrides` 同锁。
- P-169：`persist_overrides` 失败时清临时件。

**覆盖边界（必须一起读）**：本文件只证**同一 workspace／同一进程／同一
Skills 实例**内的并发安全。家目录／数据根这类共享层（两个应用实例、
两个进程）未覆盖；跨进程丢更新另立 seam，不能拿这里的实例锁当证据。
"""

from __future__ import annotations

import errno
import json
import os
import threading
from pathlib import Path

import pytest

from canvas import durable_write
from canvas.skills_service import Skills

WRITER_COUNT = 8
REPLACE_ROUNDS = 3
LOCK_WAIT_SEC = 0.5


def _service(tmp_path: Path) -> Skills:
    return Skills(
        skills_dirs=[str(tmp_path / "scan")],
        permissions_file=str(tmp_path / "skill-permissions.json"),
        base_config_path=str(tmp_path / "base.json"),
    )


def _write_skill(base: Path, name: str) -> None:
    skill_dir = base / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_bytes(
        f"---\nname: {name}\n---\n\n# {name}\n".encode("utf-8")
    )


def test_同实例并发persist最终JSON完整且不抛错(tmp_path: Path) -> None:
    """唯一临时名＋`rename_with_retry` 下，同实例 8 线程直接并发 persist：
    不抛错、最终 JSON 完整、无临时件。

    ★ 本件**不证明 P-168 锁**：去掉锁后本件仍可能绿（唯一名与有界重试单独
    就够吃掉撞名/瞬时占用）。锁的证据在 `test_并发toggle不丢更新`——那条在
    去锁突变下会因“旧快照后落盘”变红。修复前 Windows 实测 20/20 轮至少一发
    `PermissionError [WinError 5]`；本件是那条红测转绿后的守卫。
    """
    service = _service(tmp_path)
    service.set_user_overrides({"demo": "allow"})
    errors: list[BaseException] = []

    for _round in range(REPLACE_ROUNDS):
        barrier = threading.Barrier(WRITER_COUNT)

        def worker() -> None:
            try:
                barrier.wait(timeout=10)
                service.persist_overrides()
            except BaseException as error:  # noqa: BLE001 —— 收集后统一断言
                errors.append(error)

        threads = [threading.Thread(target=worker) for _ in range(WRITER_COUNT)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

    assert errors == [], (
        f"同实例并发 persist 仍抛错：{[(type(e).__name__, e) for e in errors]!r}"
    )
    payload = json.loads(
        (tmp_path / "skill-permissions.json").read_text(encoding="utf-8")
    )
    assert payload == {"demo": "allow"}
    assert list(tmp_path.glob("skill-permissions.json.tmp*")) == []


def test_并发toggle不丢更新(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P-168 守卫：alpha 在 replace 前被卡住时，beta 的 toggle 必须等锁。

    造法：第一发（alpha）持锁走到 `os.replace` 前停住，最多等 0.5s 看第二发
    能否完成替换。
    - 有锁：beta 卡在 `toggle_skill` 入口，等不到第二发 replace；第一发超时后
      用旧快照落盘并释放锁，beta 再写入 `{alpha, beta}` ⇒ 最终两条都在。
    - 外层锁管「读 base→改内存→查清单」的原子；落盘由 persist 的同一把 RLock
      串行化；两锁同去才复现丢更新（突变证据：单去外层锁绿、两锁同去红）。
    """
    base = tmp_path / "scan"
    _write_skill(base, "alpha")
    _write_skill(base, "beta")
    # P-308 之后 base 缺失即默认 allow；默认 allow 下 toggle-ON 走“删覆盖”，
    # 落盘是空表，这条并发守卫就测不到写更新。显式给拒绝基线，toggle-ON 才会
    # 真正写 allow，第二发与第一发的丢更新关系才成立。
    (tmp_path / "base.json").write_text(
        json.dumps(
            {"agent": {"media-agent": {"permission": {"skill": {"*": "deny"}}}}}
        ),
        encoding="utf-8",
    )
    service = Skills(
        skills_dirs=[str(base)],
        permissions_file=str(tmp_path / "skill-permissions.json"),
        base_config_path=str(tmp_path / "base.json"),
    )

    real_replace = os.replace
    first_at_replace = threading.Event()
    second_replaced = threading.Event()
    call_lock = threading.Lock()
    call_count = [0]

    def controlled_replace(source: object, destination: object) -> None:
        with call_lock:
            call_count[0] += 1
            index = call_count[0]
        if index == 1:
            first_at_replace.set()
            # 有锁时第二发到不了这里，最多等 0.5s；无锁时第二发会在此窗口内完成。
            second_replaced.wait(timeout=LOCK_WAIT_SEC)
        real_replace(source, destination)
        if index > 1:
            second_replaced.set()

    results: dict[str, object] = {}
    monkeypatch.setattr(os, "replace", controlled_replace)

    def toggle(name: str) -> None:
        try:
            results[name] = service.toggle_skill(name, True)
        except BaseException as error:  # noqa: BLE001 —— 收集后统一断言
            results[name] = error

    first = threading.Thread(target=toggle, args=("alpha",), name="toggle-alpha")
    first.start()
    assert first_at_replace.wait(timeout=10), (
        f"第一发没有走到 os.replace；结果={results!r}；调用次数={call_count[0]}"
    )
    second = threading.Thread(target=toggle, args=("beta",), name="toggle-beta")
    second.start()
    first.join(timeout=15)
    second.join(timeout=15)

    assert not isinstance(results.get("alpha"), BaseException), results.get("alpha")
    assert not isinstance(results.get("beta"), BaseException), results.get("beta")
    payload = json.loads(
        (tmp_path / "skill-permissions.json").read_text(encoding="utf-8")
    )
    assert payload == {"alpha": "allow", "beta": "allow"}, (
        "P-168 失守：并发 toggle 丢更新；"
        f"最终盘上只有 {payload!r}"
    )


def test_瞬时PermissionError重试后成功(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P-167 守卫：前两次 replace 抛 EACCES，第三次成功（有界退避吃掉瞬时错）。

    `rename_with_retry` 的退避表是 [80,200,500,1000]ms；这里把 sleep 换成
    空操作，只验重试次数与最终落盘。
    """
    service = _service(tmp_path)
    service.set_user_overrides({"demo": "allow"})

    real_replace = os.replace
    attempts = [0]

    def flaky_replace(source: object, destination: object) -> None:
        attempts[0] += 1
        if attempts[0] <= 2:
            raise PermissionError(errno.EACCES, "transient occupancy")
        real_replace(source, destination)

    monkeypatch.setattr(os, "replace", flaky_replace)
    monkeypatch.setattr(durable_write.time, "sleep", lambda _seconds: None)

    service.persist_overrides()

    assert attempts[0] == 3
    payload = json.loads(
        (tmp_path / "skill-permissions.json").read_text(encoding="utf-8")
    )
    assert payload == {"demo": "allow"}
    assert list(tmp_path.glob("skill-permissions.json.tmp*")) == []

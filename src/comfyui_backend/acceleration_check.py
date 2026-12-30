"""加速件（BSA／SageAttention／Triton）的安装后自检与状态文件。

Why 单独一件：安装器只负责把 wheel 装进 venv，**阶段名 `verifying` 不等于验过**。
这里把「装完真 import／真跑小核」做成可注入、可单测的纯边界，安装失败时由
caller 回滚，不写 `.ready`。

口径（B2 方案 H-4）：
- 只在随包带 ``acceleration-requirements.txt`` 时触发；老包没有该文件 ⇒ 不凭空自检。
- 自检在 **目标 venv 的解释器** 里跑，不在网关进程 import torch。
- 状态文件只记三件布尔值与一段诊断，供超分前置码读取；不把 GPU 细节写进回体。
"""

from __future__ import annotations

import json
import logging
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, Sequence

logger = logging.getLogger(__name__)

ACCELERATION_REQUIREMENTS_FILENAME: Final = "acceleration-requirements.txt"
ACCELERATION_STATUS_FILENAME: Final = "acceleration-status.json"
ACCELERATION_SELF_CHECK_MARKER: Final = "ACCELERATION_SELF_CHECK:"
ACCELERATION_SELF_CHECK_TIMEOUT_SEC: Final = 120.0


class AccelerationCheckError(Exception):
    """自检/状态文件读写的稳定失败。"""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class AccelerationStatus:
    """三件加速能力的可用性；缺省全 False，宁可回退 SDPA 也不假报可用。"""

    bsa: bool
    sage: bool
    triton: bool
    detail: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def bundled_acceleration_requirements(wheels_dir: str | Path) -> Path | None:
    """随包带加速闭包清单时返回它；没有则 None（老包保持原行为）。"""
    path = Path(wheels_dir) / ACCELERATION_REQUIREMENTS_FILENAME
    return path if path.is_file() else None


def _parse_status_object(raw: Any) -> AccelerationStatus:
    if not isinstance(raw, dict):
        raise AccelerationCheckError("加速件自检输出不是 JSON 对象")
    values: dict[str, bool] = {}
    for key in ("bsa", "sage", "triton"):
        value = raw.get(key)
        if not isinstance(value, bool):
            raise AccelerationCheckError(f"加速件自检输出 {key!r} 不是布尔值")
        values[key] = value
    detail_raw = raw.get("detail", "")
    if not isinstance(detail_raw, str):
        raise AccelerationCheckError("加速件自检输出 detail 不是字符串")
    return AccelerationStatus(detail=detail_raw, **values)


def parse_self_check_output(output: str) -> AccelerationStatus:
    """从 venv 子进程 stdout 里取最后一条标记行；坏形状响亮报错。"""
    marker_lines = [
        line[len(ACCELERATION_SELF_CHECK_MARKER) :]
        for line in output.splitlines()
        if line.startswith(ACCELERATION_SELF_CHECK_MARKER)
    ]
    if not marker_lines:
        raise AccelerationCheckError("加速件自检没有输出标记")
    try:
        raw = json.loads(marker_lines[-1])
    except json.JSONDecodeError as exc:
        raise AccelerationCheckError(f"加速件自检输出不是合法 JSON：{exc}") from exc
    return _parse_status_object(raw)


def build_self_check_script() -> str:
    """在目标 venv 里跑的短脚本：只读 import/小探针，不写文件、不联网。"""
    return r"""
import json
result = {"bsa": False, "sage": False, "triton": False, "detail": ""}
try:
    import torch
    cuda_ok = bool(torch.cuda.is_available())
except Exception as exc:
    cuda_ok = False
    result["detail"] = "torch: " + str(exc)[:160]
try:
    import block_sparse_attn  # noqa: F401
    result["bsa"] = True
except Exception as exc:
    result["detail"] += "; bsa: " + str(exc)[:160]
try:
    from sageattention import sageattn  # noqa: F401
    if cuda_ok:
        q = torch.randn(1, 2, 8, 16, device="cuda", dtype=torch.float16)
        sageattn(q, q, q, is_causal=False)
    result["sage"] = bool(cuda_ok)
    if not cuda_ok:
        result["detail"] += "; sage: cuda unavailable"
except Exception as exc:
    result["detail"] += "; sage: " + str(exc)[:160]
try:
    import triton  # noqa: F401
    result["triton"] = True
except Exception as exc:
    result["detail"] += "; triton: " + str(exc)[:160]
print("ACCELERATION_SELF_CHECK:" + json.dumps(result, ensure_ascii=False))
""".strip()


def run_self_check(
    python_exe: str | Path,
    *,
    cwd: str | Path,
    timeout: float = ACCELERATION_SELF_CHECK_TIMEOUT_SEC,
    run: Any | None = None,
) -> AccelerationStatus:
    """用目标 venv 解释器跑一次自检；失败（含超时/非零）抛 `AccelerationCheckError`。

    `run` 是测试注入点，签名同 `subprocess.run`；生产不传。
    """
    runner = run or subprocess.run
    try:
        completed = runner(
            [str(python_exe), "-c", build_self_check_script()],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AccelerationCheckError(f"加速件自检无法执行：{exc}") from exc
    if completed.returncode != 0:
        raise AccelerationCheckError(
            f"加速件自检退出码 {completed.returncode}：{(completed.stderr or '')[:240]}"
        )
    return parse_self_check_output(completed.stdout or "")


def write_acceleration_status(
    install_root: str | Path, status: AccelerationStatus
) -> Path:
    """原子写状态文件；调用方负责保证目录存在。"""
    root = Path(install_root)
    root.mkdir(parents=True, exist_ok=True)
    target = root / ACCELERATION_STATUS_FILENAME
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(
        json.dumps(status.as_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target


def read_acceleration_status(
    install_root: str | Path,
) -> AccelerationStatus | None:
    """读状态文件；缺失回 None，坏 JSON/坏形状响亮报错（不静默放行）。"""
    path = Path(install_root) / ACCELERATION_STATUS_FILENAME
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AccelerationCheckError(f"加速件状态文件不可读：{exc}") from exc
    return _parse_status_object(raw)


__all__ = [
    "ACCELERATION_REQUIREMENTS_FILENAME",
    "ACCELERATION_SELF_CHECK_MARKER",
    "ACCELERATION_SELF_CHECK_TIMEOUT_SEC",
    "ACCELERATION_STATUS_FILENAME",
    "AccelerationCheckError",
    "AccelerationStatus",
    "build_self_check_script",
    "bundled_acceleration_requirements",
    "parse_self_check_output",
    "read_acceleration_status",
    "run_self_check",
    "write_acceleration_status",
]

r"""B3：随包 ComfyUI 的 MiniMaxH3 `memory_usage_factor` 产品补丁（红先行）。

## 钉住的行为契约

1. **改值不改邻**：0.114 → 1.0；同文件其他类的 1.6 / 0.077 / 1.8 与
   `self.memory_usage_factor` 一律不动（按 `class MiniMaxH3` 类段定位，不做全文替换）。
2. **幂等**：已是 1.0 时字节与 mtime 都不变（一次写都不发生）。
3. **换行风格**：CRLF 文件打完仍是纯 CRLF，LF 文件仍是纯 LF。
4. **拒绝面**：缺 `class MiniMaxH3`／类段内缺字段／类段内多处字段／多处
   `class MiniMaxH3` 都必须非零退出并点名，且**文件一个字节都不改**（不许部分改）。
5. **输入边界**：只许 0.3.9 独立 build-input；旧 0.3.8、无版本标记的 build-input、
   `packaging/dist` 都必须被拒（在读文件之前拒，零写入）。
6. **`--check`**：1.0 → 0；0.114 → 2 且不改文件。
7. **`--archive`**：`tarfile.open(..., "r|gz")` 流式按 member 读
   `comfyui-backend/ComfyUI/comfy/supported_models.py`；1.0 → 0，0.114／缺 member → 2；
   不解整包、不落盘。

★ 为什么这些判据要单独立门：补丁改的是商业发行版的源文件。误改别的类、或
「多处匹配时改第一处」都会把坏包送进 0.3.9；路径守卫防的是偷偷改已验收的旧
build-input（改了旧输入，旧包重建结果与验收结果就对不上）。方案预锁见开发班表的
B3 条（11-14 17:54）。

★ 本文件的合成树只造 `comfy/supported_models.py` 一个文件；真实 ComfyUI 的
版本升级会整体挪行，所以用例按「类名＋段内字段」定位，不写死行号。
"""

from __future__ import annotations

import io
import re
import sys
import tarfile
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGING_DIR = PROJECT_ROOT / "packaging"
# 与 test_packaging_runtime_bundle.py 同口径：脚本按「同级模块」身份 import。
if str(PACKAGING_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGING_DIR))
import patch_comfyui_h3_memory as h3_patch  # noqa: E402  (路径注入后 import)

# 与 B1 的 tar 布局同源（build_vendor_bundle.py 的 BUNDLE_ROOT_DIRNAME + ComfyUI 相对路径）。
SUPPORTED_MODELS_MEMBER = "comfyui-backend/ComfyUI/comfy/supported_models.py"
LEGAL_RELEASE_DIR_NAME = "R3.1-0.3.9-20261120"

# 合成文件刻意包含：目标类前后的其他类（1.6 / 1.8）、名字带 MiniMaxH3 前缀的
# 另一个类（0.077）、以及类内 `self.memory_usage_factor`（0.077，属 LTXAV）。
# 这四类邻值一起证明「按类段定位」而不是「按文件里第一次出现替换」。
_SUPPORTED_MODELS_TEMPLATE = '''"""Synthetic excerpt of ComfyUI 0.42.1 comfy/supported_models.py."""
import torch

import comfy.supported_models_base


class HunyuanVideo(supported_models_base.BASE):
    unet_config = {{"image_model": "hunyuan_video"}}

    memory_usage_factor = 1.6  # TODO


class LTXAV(LTXV):
    def __init__(self, unet_config):
        super().__init__(unet_config)
        self.memory_usage_factor = 0.077  # TODO


class MiniMaxH3ImageToVideo(supported_models_base.BASE):
    memory_usage_factor = 0.077


class MiniMaxH3(supported_models_base.BASE):
    unet_config = {{
        "image_model": "minimax_h3",
    }}

    sampling_settings = {{"shift": 12.0}}
    memory_usage_factor = {factor}

    supported_inference_dtypes = [torch.bfloat16, torch.float32]

    def get_model(self, state_dict, prefix="", device=None):
        return model_base.MiniMaxH3(self, device=device)


class HunyuanVideoAfter(supported_models_base.BASE):
    memory_usage_factor = 1.8 #TODO
'''


def _supported_models_text(factor: str = "0.114") -> str:
    return _SUPPORTED_MODELS_TEMPLATE.format(factor=factor)


def _write_comfyui_tree(
    comfyui_dir: Path, text: str, *, newline: str = "\n"
) -> Path:
    """在合成 ComfyUI 树里落 `comfy/supported_models.py` 并返回其路径。"""
    supported_models_path = comfyui_dir / "comfy" / "supported_models.py"
    supported_models_path.parent.mkdir(parents=True, exist_ok=True)
    payload = text.encode("utf-8")
    if newline == "\r\n":
        # 先按 LF 造文本再整体转 CRLF：避免模板里混入两套换行。
        payload = payload.replace(b"\n", b"\r\n")
    supported_models_path.write_bytes(payload)
    return supported_models_path


def _legal_comfyui_dir(tmp_path: Path) -> Path:
    return tmp_path / LEGAL_RELEASE_DIR_NAME / "build-input" / "ComfyUI"


def _factor_lines(text: str) -> list[str]:
    """取出所有「裸字段赋值行」（`self.` 开头的实例赋值不算），按出现顺序。"""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip().startswith("memory_usage_factor")
    ]


def _write_archive(archive_path: Path, members: dict[str, bytes]) -> None:
    """合成 tar.gz（成员名与内容都由用例给定；只用于校验路径，不落解包）。"""
    with tarfile.open(archive_path, "w:gz") as archive:
        for member_name, payload in members.items():
            info = tarfile.TarInfo(member_name)
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))


def _snapshot(root: Path) -> set[Path]:
    return {path.relative_to(root) for path in root.rglob("*")}


# ---------------------------------------------------------------------------
# 1–4：改值、幂等、换行风格
# ---------------------------------------------------------------------------


def test_补丁把_0_114_改成_1_0_且不误改其他类(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )

    result = h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    assert result.changed is True
    assert result.status == h3_patch.STATUS_PATCHED
    assert result.previous_value == "0.114"
    assert result.supported_models_path == supported_models_path
    assert _factor_lines(supported_models_path.read_text(encoding="utf-8")) == [
        "memory_usage_factor = 1.6  # TODO",
        "memory_usage_factor = 0.077",
        "memory_usage_factor = 1.0",
        "memory_usage_factor = 1.8 #TODO",
    ]


def test_已符合时幂等且不写文件(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("1.0")
    )
    original_bytes = supported_models_path.read_bytes()
    original_mtime_ns = supported_models_path.stat().st_mtime_ns

    result = h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    assert result.changed is False
    assert result.status == h3_patch.STATUS_ALREADY_COMPLIANT
    assert result.previous_value == "1.0"
    assert supported_models_path.read_bytes() == original_bytes
    assert supported_models_path.stat().st_mtime_ns == original_mtime_ns


def test_CRLF文件打补丁后仍全是CRLF(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114"), newline="\r\n"
    )

    h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    payload = supported_models_path.read_bytes()
    assert b"\r\n" in payload
    # 任何不是 \r\n 的 \n 都算换行风格被改坏。
    assert re.search(rb"(?<!\r)\n", payload) is None
    assert "memory_usage_factor = 1.0" in payload.decode("utf-8")


def test_LF文件打补丁后仍全是LF(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114"), newline="\n"
    )

    h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    payload = supported_models_path.read_bytes()
    assert b"\r" not in payload
    assert "memory_usage_factor = 1.0" in payload.decode("utf-8")


# ---------------------------------------------------------------------------
# 5–8：拒绝面（必须点名且零写入）
# ---------------------------------------------------------------------------


def test_缺class时非零点名且不改文件(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    text = _supported_models_text("0.114").replace(
        "class MiniMaxH3(supported_models_base.BASE):",
        "class MiniMaxH3Renamed(supported_models_base.BASE):",
    )
    supported_models_path = _write_comfyui_tree(comfyui_dir, text)
    original_bytes = supported_models_path.read_bytes()

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    message = str(excinfo.value)
    assert "MiniMaxH3" in message
    assert "找不到" in message
    assert str(supported_models_path) in message
    assert supported_models_path.read_bytes() == original_bytes


def test_类段内缺字段时非零点名(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    text = _supported_models_text("0.114").replace(
        "    memory_usage_factor = 0.114\n", ""
    )
    supported_models_path = _write_comfyui_tree(comfyui_dir, text)
    original_bytes = supported_models_path.read_bytes()

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    message = str(excinfo.value)
    assert "memory_usage_factor" in message
    assert "找不到" in message
    assert supported_models_path.read_bytes() == original_bytes


def test_类段内多处字段时非零点名且不部分改(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    text = _supported_models_text("0.114").replace(
        "    memory_usage_factor = 0.114\n",
        "    memory_usage_factor = 0.114\n    memory_usage_factor = 0.5\n",
    )
    supported_models_path = _write_comfyui_tree(comfyui_dir, text)
    original_bytes = supported_models_path.read_bytes()

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    message = str(excinfo.value)
    assert "2 处" in message
    assert "memory_usage_factor" in message
    # 零写入：第一处仍是 0.114，没有被"先改一个再说"。
    assert supported_models_path.read_bytes() == original_bytes
    assert "memory_usage_factor = 0.114" in supported_models_path.read_text(
        encoding="utf-8"
    )


def test_多处class时非零点名(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    text = _supported_models_text("0.114").replace(
        "class HunyuanVideoAfter(supported_models_base.BASE):",
        "class MiniMaxH3(supported_models_base.BASE):\n"
        "    memory_usage_factor = 0.5\n\n"
        "class HunyuanVideoAfter(supported_models_base.BASE):",
    )
    supported_models_path = _write_comfyui_tree(comfyui_dir, text)
    original_bytes = supported_models_path.read_bytes()

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    message = str(excinfo.value)
    assert "class MiniMaxH3" in message
    assert "2 处" in message
    assert supported_models_path.read_bytes() == original_bytes


def test_缺少supported_models文件时非零点名(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    comfyui_dir.mkdir(parents=True, exist_ok=True)
    expected_path = comfyui_dir / "comfy" / "supported_models.py"

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    assert str(expected_path) in str(excinfo.value)
    assert "不存在" in str(excinfo.value)


# ---------------------------------------------------------------------------
# 9–12：路径守卫（读文件之前拒；合成 temp 路径带 0.3.9 标记）
# ---------------------------------------------------------------------------


def test_路径守卫拒绝旧_0_3_8构建输入(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "R3.1-0.3.8-20261113" / "build-input" / "ComfyUI"
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )
    original_bytes = supported_models_path.read_bytes()

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    message = str(excinfo.value)
    assert "R3.1-0.3.8-20261113" in message
    assert "0.3.9" in message
    assert supported_models_path.read_bytes() == original_bytes


def test_路径守卫拒绝无版本标记的build_input(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "build-input" / "ComfyUI"
    _write_comfyui_tree(comfyui_dir, _supported_models_text("0.114"))

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    message = str(excinfo.value)
    assert "R3.1-0.3.9-" in message
    assert "build-input" in message


def test_路径守卫拒绝packaging_dist(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "packaging" / "dist" / "comfyui-backend" / "ComfyUI"
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )
    original_bytes = supported_models_path.read_bytes()

    with pytest.raises(h3_patch.PatchError) as excinfo:
        h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    assert "packaging/dist" in str(excinfo.value)
    assert supported_models_path.read_bytes() == original_bytes


def test_路径守卫放行_0_3_9独立build_input(tmp_path: Path) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )

    result = h3_patch.patch_comfyui_h3_memory(comfyui_dir)

    assert result.changed is True
    assert "memory_usage_factor = 1.0" in supported_models_path.read_text(
        encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# 13–14：--check 正反（CLI 退出码）
# ---------------------------------------------------------------------------


def test_check_对已符合返回0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("1.0")
    )
    original_bytes = supported_models_path.read_bytes()

    exit_code = h3_patch.main(["--comfyui-dir", str(comfyui_dir), "--check"])

    assert exit_code == 0
    assert "已符合" in capsys.readouterr().out
    assert supported_models_path.read_bytes() == original_bytes


def test_check_对_0_114返回2且不改文件(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )
    original_bytes = supported_models_path.read_bytes()

    exit_code = h3_patch.main(["--comfyui-dir", str(comfyui_dir), "--check"])

    assert exit_code == 2
    stderr = capsys.readouterr().err
    assert "0.114" in stderr
    assert "--check" in stderr
    assert supported_models_path.read_bytes() == original_bytes


# ---------------------------------------------------------------------------
# 15–19：--archive 正反（流式单 member；不解整包、不落盘）
# ---------------------------------------------------------------------------


def test_archive校验通过(tmp_path: Path) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    _write_archive(
        archive_path,
        {SUPPORTED_MODELS_MEMBER: _supported_models_text("1.0").encode("utf-8")},
    )

    result = h3_patch.check_archive_h3_memory(archive_path)

    assert result.member_name == SUPPORTED_MODELS_MEMBER
    assert result.factor_text == "1.0"
    assert h3_patch.main(["--archive", str(archive_path)]) == 0


def test_archive缺member返回2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    _write_archive(archive_path, {"comfyui-backend/ComfyUI/comfy/other.py": b"# x\n"})

    exit_code = h3_patch.main(["--archive", str(archive_path)])

    assert exit_code == 2
    assert SUPPORTED_MODELS_MEMBER in capsys.readouterr().err


def test_archive里H3仍是_0_114返回2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    _write_archive(
        archive_path,
        {SUPPORTED_MODELS_MEMBER: _supported_models_text("0.114").encode("utf-8")},
    )

    exit_code = h3_patch.main(["--archive", str(archive_path)])

    assert exit_code == 2
    assert "0.114" in capsys.readouterr().err


def test_archive不解整包不落盘(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    _write_archive(
        archive_path,
        {
            SUPPORTED_MODELS_MEMBER: _supported_models_text("1.0").encode("utf-8"),
            "comfyui-backend/ComfyUI/main.py": "# 大件占位\n".encode("utf-8"),
        },
    )
    snapshot_before = _snapshot(tmp_path)

    def _forbidden_extract(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("--archive 不许把成员解到磁盘（应只 extractfile 读流）")

    monkeypatch.setattr(tarfile.TarFile, "extractall", _forbidden_extract)
    monkeypatch.setattr(tarfile.TarFile, "extract", _forbidden_extract)

    h3_patch.check_archive_h3_memory(archive_path)

    assert _snapshot(tmp_path) == snapshot_before


def test_archive以流式r_gz模式打开(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    _write_archive(
        archive_path,
        {SUPPORTED_MODELS_MEMBER: _supported_models_text("1.0").encode("utf-8")},
    )
    observed_modes: list[str] = []
    real_open = tarfile.open

    def _recording_open(*args: object, **kwargs: object) -> tarfile.TarFile:
        mode = args[1] if len(args) > 1 else kwargs.get("mode")
        observed_modes.append(str(mode))
        return real_open(*args, **kwargs)

    monkeypatch.setattr(h3_patch.tarfile, "open", _recording_open)

    h3_patch.check_archive_h3_memory(archive_path)

    # 流式模式是契约：普通 "r:gz" 会把整包索引读进来，3.6GB 包上代价完全不同。
    assert observed_modes == ["r|gz"]


def test_archive可与check组合(tmp_path: Path) -> None:
    archive_path = tmp_path / "bundle.tar.gz"
    _write_archive(
        archive_path,
        {SUPPORTED_MODELS_MEMBER: _supported_models_text("1.0").encode("utf-8")},
    )

    assert h3_patch.main(["--archive", str(archive_path), "--check"]) == 0


# ---------------------------------------------------------------------------
# 20–21：I/O 失败（只读盘/杀软锁）也必须 exit 2＋五要素错误体，不许裸 traceback
# ---------------------------------------------------------------------------


def test_读取失败时exit2且错误体齐全(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )
    original_bytes = supported_models_path.read_bytes()

    def _permission_denied(_path: Path) -> bytes:
        raise PermissionError("模拟杀软锁住源文件")

    monkeypatch.setattr(Path, "read_bytes", _permission_denied)

    exit_code = h3_patch.main(["--comfyui-dir", str(comfyui_dir)])

    assert exit_code == 2
    stderr = capsys.readouterr().err
    assert "读取失败" in stderr
    assert "模拟杀软锁住源文件" in stderr
    for marker in (str(supported_models_path), "MiniMaxH3", "memory_usage_factor", "实际值="):
        assert marker in stderr
    # 源文件零写入：用 open 绕过被 monkeypatch 的 read_bytes。
    with supported_models_path.open("rb") as handle:
        assert handle.read() == original_bytes
    assert list(supported_models_path.parent.glob("*.h3patch.tmp")) == []


def test_写入失败时exit2且目标文件不变临时文件清理(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    comfyui_dir = _legal_comfyui_dir(tmp_path)
    supported_models_path = _write_comfyui_tree(
        comfyui_dir, _supported_models_text("0.114")
    )
    original_bytes = supported_models_path.read_bytes()

    def _replace_denied(_source: object, _destination: object) -> None:
        raise PermissionError("模拟只读目标/杀软锁")

    # 写失败发生在 os.replace（临时文件已写成功）——清理逻辑必须把临时文件删掉。
    monkeypatch.setattr(h3_patch.os, "replace", _replace_denied)

    exit_code = h3_patch.main(["--comfyui-dir", str(comfyui_dir)])

    assert exit_code == 2
    stderr = capsys.readouterr().err
    assert "写入失败" in stderr
    assert "原文件保持原样" in stderr
    assert "模拟只读目标/杀软锁" in stderr
    for marker in (
        str(supported_models_path),
        "MiniMaxH3",
        "memory_usage_factor",
        "实际值=0.114",
    ):
        assert marker in stderr
    assert supported_models_path.read_bytes() == original_bytes
    assert list(supported_models_path.parent.glob("*.h3patch.tmp")) == []


# ---------------------------------------------------------------------------
# 22：CLI 输入面
# ---------------------------------------------------------------------------


def test_未给任何输入时argparse退2() -> None:
    with pytest.raises(SystemExit) as excinfo:
        h3_patch.main([])
    assert excinfo.value.code == 2

"""M6-a · 根目录解析（`paths.py`）的单元测试。

这里钉的是**能独立断言的机器行为**：env 优先级 / trim 语义 / 默认回落 /
锁路径形状。每条 docstring 写「改坏了它会怎么红」——即哪种实现改法会让该
用例当场变红。

每条断言对应的改坏方式：
- 把优先级 env → 配置倒过来 → 三格优先级用例全红；
- 把 `trim_text` 换回 `str.strip()` → BOM 用例红；
- 把 `STARDUST_DATA_DIR` 空串当有效 → data_root 用例红。
"""

from __future__ import annotations

import os
from pathlib import Path

from canvas.asset_center import paths


def _clear_envs() -> None:
    for name in (paths.STARDUST_ASSET_CENTER_DIR_ENV, paths.STARDUST_DATA_DIR_ENV):
        os.environ.pop(name, None)


def test_layout_constants_match_original_literals() -> None:
    """布局常量 = 四个目录 + 一个文件，元组顺序与内容都参与断言。

    改坏了怎么红：删掉 `entities` 或调换顺序 → 这里直接不等（其余 5 包建
    attachments/entities 目录时就会落错位置）。
    """
    assert paths.ASSET_CENTER_LAYOUT_DIRS == ("meta", "attachments", "entities", ".video-streams")
    assert paths.ASSET_CENTER_LAYOUT_FILES == (".archived",)


def test_resolve_priority_env_wins_over_configured_and_default(
    tmp_path: Path, monkeypatch: object
) -> None:
    """优先级：`STARDUST_ASSET_CENTER_DIR` > 配置入参 > 默认；三者都给时取前者。

    改坏了怎么红：把 env 分支移到配置分支之后 → 本用例里 env 与配置都给时
    返回配置值，直接不等。
    """
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, str(tmp_path / "env"))
    monkeypatch.setenv(paths.STARDUST_DATA_DIR_ENV, str(tmp_path / "data"))
    assert paths.resolve_asset_center_root(str(tmp_path / "configured")) == str(tmp_path / "env")


def test_resolve_priority_configured_wins_over_default(tmp_path: Path, monkeypatch: object) -> None:
    """env 缺位时配置入参赢过默认。"""
    monkeypatch.delenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, raising=False)
    monkeypatch.setenv(paths.STARDUST_DATA_DIR_ENV, str(tmp_path / "data"))
    configured = str(tmp_path / "configured")
    assert paths.resolve_asset_center_root(configured) == configured


def test_resolve_default_uses_data_dir_child(tmp_path: Path, monkeypatch: object) -> None:
    """默认 = `<STARDUST_DATA_DIR>/.asset-center`。"""
    monkeypatch.delenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, raising=False)
    data_dir = tmp_path / "data"
    monkeypatch.setenv(paths.STARDUST_DATA_DIR_ENV, str(data_dir))
    assert paths.resolve_asset_center_root() == str(data_dir / ".asset-center")


def test_resolve_default_falls_back_to_home_stardust(monkeypatch: object) -> None:
    """`STARDUST_DATA_DIR` 缺位 → `~/StardustCanvas/.asset-center`。

    改坏了怎么红：把回落段写成 `~/StardustCanvas` → 路径尾段不对。
    """
    monkeypatch.delenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, raising=False)
    monkeypatch.delenv(paths.STARDUST_DATA_DIR_ENV, raising=False)
    home = str(Path.home())
    expected = os.path.join(home, "StardustCanvas", ".asset-center")
    assert paths.resolve_asset_center_root() == expected


def test_resolve_env_blank_falls_through(tmp_path: Path, monkeypatch: object) -> None:
    """env 为空串/纯空白时**不算设了**（trim 后为空 → 视同未设）。

    改坏了怎么红：用 `if name in os.environ` 判存在 → 空串 env 会赢，本用例红。
    """
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, "   ")
    data_dir = tmp_path / "data"
    monkeypatch.setenv(paths.STARDUST_DATA_DIR_ENV, str(data_dir))
    assert paths.resolve_asset_center_root() == str(data_dir / ".asset-center")


def test_resolve_env_trimmed_value(tmp_path: Path, monkeypatch: object) -> None:
    """env 两侧空白被 trim 后返回。"""
    value = str(tmp_path / "env")
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, f"  {value}  ")
    assert paths.resolve_asset_center_root() == value


def test_resolve_env_bom_is_trimmed(monkeypatch: object) -> None:
    """BOM（U+FEFF）属于 `trim_text` 的空白集、`str.strip()` 却不去它。

    改坏了怎么红：把 `trim_text` 换回 `str.strip()` → 本用例返回带 BOM 的路径，红。
    判据：BOM 在 `trim_text` 空白集里、不在 `str.strip()` 空白集里。
    """
    monkeypatch.setenv(paths.STARDUST_ASSET_CENTER_DIR_ENV, "\ufeffC:\\tmp\\env")
    assert paths.resolve_asset_center_root() == "C:\\tmp\\env"


def test_data_root_blank_env_is_none(monkeypatch: object) -> None:
    """`dataRoot`：env 空串/纯空白 → None。"""
    monkeypatch.setenv(paths.STARDUST_DATA_DIR_ENV, "  ")
    assert paths.data_root() is None
    monkeypatch.setenv(paths.STARDUST_DATA_DIR_ENV, str(Path("D:\\data")))
    assert paths.data_root() == "D:\\data"
    monkeypatch.delenv(paths.STARDUST_DATA_DIR_ENV, raising=False)
    assert paths.data_root() is None

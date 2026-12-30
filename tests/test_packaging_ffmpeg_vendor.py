r"""随包 ffmpeg 的两条**结构契约**（用户定案）。

这不是行为测试（真跑 ffmpeg 的用例在 `tests/canvas/test_ffmpeg_tools.py`），
它守的是两件"改一行就会静默退回旧世界"的事：

1. **打包脚本必须把 `vendor/ffmpeg` 打进产物**，并在自检里点名两个 exe——
   否则卖出去的机器上第一次跑媒体功能就撞 `FFMPEG_UNAVAILABLE`；
2. **`启动工作台.bat` 不许再出现旧安装目录**（`C:\\ExternalVendor\\App\\…`），
   且开发期要能用包内那份。写死成缺省＝卖出即坏（发布前清单第 8b 行③）。
"""

from __future__ import annotations

from pathlib import Path


def _repo_root() -> Path:
    """仓根按锚定位（pyproject.toml＋src/，与 checkout 形态无关）；找不到即 raise。"""
    origin = Path(__file__).resolve()
    for candidate in origin.parents:
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    raise RuntimeError(f"找不到仓库根：从 {origin} 上溯未见 pyproject.toml + src/")


PROJECT_ROOT = _repo_root()
BUILD_SCRIPT = PROJECT_ROOT / "packaging" / "build_backend.ps1"
PROBE_SCRIPT = PROJECT_ROOT / "packaging" / "probe_bare.py"
LAUNCHER_BAT = PROJECT_ROOT / "启动工作台.bat"

# 负向哨兵样本：任意外部安装目录（占位，不指向真实路径；守卫语义＝启动器永不以
# 外部安装目录为 ffmpeg 来源——见本文件对启动器的两条负向断言）。
EXTERNAL_INSTALL_DIR = "C:\\ExternalVendor\\App"


def test_构建脚本把随包ffmpeg打进产物() -> None:
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    # ★ 必须是 raw-dir：Nuitka 的 --include-data-dir 默认跳过 `.exe`（跑过时只会
    #   打一行 `No data files in directory` 然后照样"构建成功"）。
    assert '--include-raw-dir=$VendorFfmpeg=vendor/ffmpeg' in text, (
        "Nuitka 缺 --include-raw-dir=vendor/ffmpeg（data-dir 会静默跳过 .exe）"
    )
    assert "vendor\\ffmpeg" in text, "产物自检没看 vendor\\ffmpeg"
    assert '"ffmpeg.exe"' in text, "产物自检没点名 ffmpeg.exe"
    assert '"ffprobe.exe"' in text, "产物自检没点名 ffprobe.exe"


def test_裸包探针在干净环境里检查随包ffmpeg() -> None:
    text = PROBE_SCRIPT.read_text(encoding="utf-8")
    assert '"--check-deps"' in text or "'--check-deps'" in text
    # "干净"的新定义：PATH 上的 ffmpeg/ffprobe 也要摘掉，否则验不出随包那份是否生效。
    assert "ffmpeg" in text and "ffprobe" in text
    assert "ENV_KEYS_TO_STRIP" in text


def test_启动器不再指向历史版本安装目录() -> None:
    # 该 .bat 是 GBK（文件头注释自己写着理由：cmd 的 936 码页）。
    text = LAUNCHER_BAT.read_text(encoding="gbk")
    assert EXTERNAL_INSTALL_DIR.lower() not in text.lower()
    assert "vendor\\ffmpeg" in text.lower()

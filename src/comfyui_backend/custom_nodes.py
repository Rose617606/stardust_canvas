"""随包策展 ComfyUI 节点的最小同步器。

只承认 `ComfyUI_FlashVSR` 这一个白名单目录。模型侧载仍只挂权重目录；
节点代码不能借 `extra-model-paths-config` 或用户 models 根进入进程。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Final

from .launcher import LaunchError

FLASHVSR_NODE_DIRNAME: Final = "ComfyUI_FlashVSR"
_CUSTOM_NODES_DIRNAME: Final = "custom_nodes"
_REQUIRED_SOURCE_FILES: Final = ("__init__.py", "FlashVSR_node.py", "LICENSE")
_IGNORED_SOURCE_ENTRIES: Final = ("__pycache__", "*.pyc", ".git")


def sync_flashvsr_custom_node(
    source_root: str | Path,
    comfyui_dir: str | Path,
) -> Path | None:
    """把随包 FlashVSR 节点更新到当前运行时；老包没有源码目录时返回 None。

    每次启动都同步（不是只在安装时）：应用升级后，旧 runtime 也能拿到修复后的
    策展代码。只覆盖这个插件自己的文件，不删除用户在同目录放的其它节点。
    """
    source = Path(source_root) / FLASHVSR_NODE_DIRNAME
    if not source.exists():
        return None
    if source.is_symlink() or not source.is_dir():
        raise LaunchError(
            "custom-nodes-invalid", f"策展 FlashVSR 节点源不是正常目录：{source}"
        )
    for name in _REQUIRED_SOURCE_FILES:
        required = source / name
        if required.is_symlink() or not required.is_file():
            raise LaunchError(
                "custom-nodes-invalid", f"策展 FlashVSR 节点缺必需文件：{required}"
            )
    # Why 全树拒符号链接：copytree 会跟随链接读源外内容；随包代码不该借此越界。
    for entry in source.rglob("*"):
        if entry.is_symlink():
            raise LaunchError(
                "custom-nodes-invalid", f"策展 FlashVSR 节点含符号链接：{entry}"
            )

    target = (
        Path(comfyui_dir)
        / _CUSTOM_NODES_DIRNAME
        / FLASHVSR_NODE_DIRNAME
    )
    if target.is_symlink():
        raise LaunchError(
            "custom-nodes-invalid", f"FlashVSR 节点落点被符号链接替换：{target}"
        )
    shutil.copytree(
        source,
        target,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns(*_IGNORED_SOURCE_ENTRIES),
    )
    return target


__all__ = ["FLASHVSR_NODE_DIRNAME", "sync_flashvsr_custom_node"]

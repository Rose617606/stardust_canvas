r"""P0 runtime-bundle 的两道打包闸（红先行）。

## 钉住的行为契约

1. **布局断言**（`verify_desktop_layout.ps1`）：随包目录里必须出现
   `resources\runtime-bundle\backend-bundle.json` 与 `comfyui-workflows` 的验收件；
   缺了 → `exit 2` 且逐条点名缺件；补齐 → `70/70` 全绿。
   其中也钉住 P-240 的本地 TTS worker 布局（源＋site-packages＋NOTICE＋无
   `__pycache__`；合成树用 `-SkipWorkerSmoke` 跳过真导入）。
2. **组装早失败**（`build_desktop.ps1 -RuntimeBundleDir`）：清单/工作流的源
   在**组装之前**就要校验；缺目录或缺件 → 非零退出并点名完整路径，
   不许先在步骤⑦白拷几百 MB 再炸。

## 为什么在合成树上跑

两个脚本都以 `$PSScriptRoot` 反推项目根；`verify_desktop_layout.ps1` 只读
`-PackDir`，`build_desktop.ps1` 需要一棵最小的项目树（版本三处同值、Electron
运行时、后端产物、完整 CPython）。用例全部在 pytest `tmp_path` 里造树，
**不写仓库内文件、不调用 vpk（-SkipVpk）**。

★ 红先行：产品未合入时布局项数不足、`-RuntimeBundleDir` / `-LocalWorkerDir`
是未知参数，本文件的用例会先红；当前完整树为 70 项（含 P-240 worker 与 P-474 注册表）。
"""

from __future__ import annotations

import hashlib
import io
import json
import locale
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from typing import Any

import pytest

from packaging_support import require_python_runtime_dir


def _repo_root() -> Path:
    """仓根按锚定位（pyproject.toml＋src/，与 checkout 形态无关）；找不到即 raise。"""
    origin = Path(__file__).resolve()
    for candidate in origin.parents:
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    raise RuntimeError(f"找不到仓库根：从 {origin} 上溯未见 pyproject.toml + src/")


PROJECT_ROOT = _repo_root()
PACKAGING_DIR = PROJECT_ROOT / "packaging"
# B1：两个打包脚本以「同级模块」身份互相 import（build_vendor_bundle →
# verify_runtime_bundle 共享 wheel 解析）。pytest 从仓库根跑，必须把 packaging\
# 放进 sys.path 才能按脚本身份 import；Python 直接执行脚本时 sys.path[0] 已同级。
if str(PACKAGING_DIR) not in sys.path:
    sys.path.insert(0, str(PACKAGING_DIR))
import build_vendor_bundle  # noqa: E402  (路径注入后 import)
import verify_runtime_bundle  # noqa: E402
VERIFY_SCRIPT = PACKAGING_DIR / "verify_desktop_layout.ps1"
BUILD_SCRIPT = PACKAGING_DIR / "build_desktop.ps1"
HELPERS_SCRIPT = PACKAGING_DIR / "build_record_helpers.ps1"
# P-492：build_desktop.ps1 现在 dot-source 输出根路径决策 helper；合成树也要带上，
# 否则脚本在路径解析阶段就 CommandNotFoundException。
PATH_HELPERS_SCRIPT = PACKAGING_DIR / "build_path_helpers.ps1"
# P-474：构建期云注册表生成器与它要 import 的最小源码面。合成项目树必须带上，
# 否则 build_desktop.ps1 新增的那一步会在"项目树里没有 src/"上失败。
GENERATOR_SCRIPT = PACKAGING_DIR / "generate_workflow_registry.py"
# `canvas/constants.py` 在 import 期读 `asset_projected_data_keys.json`（没有它
# `constants` 直接 RuntimeError）——生成器走 `durable_write → constants` 那条链，
# 所以这份数据文件也必须进合成树。
SOURCE_CANVAS_MODULES = (
    "__init__.py",
    "asset_projected_data_keys.json",
    "constants.py",
    "durable_write.py",
    "model_registries.py",
    "workflow_registry.py",
)
REGISTRY_RELATIVE = (
    Path("resources") / "runtime-bundle" / "workflow-registry.json"
)
EXPECTED_CLOUD_REGISTRY_ROWS = 19

POWERSHELL_TIMEOUT_SECONDS = 180
EXPECTED_LAYOUT_FAILURE_EXIT_CODE = 2
EXPECTED_LAYOUT_CHECK_COUNT = 70

RUNTIME_MANIFEST_RELATIVE = Path("resources") / "runtime-bundle" / "backend-bundle.json"
# P-436：NVIDIA 运行时分档键（与 src/comfyui_backend/manifest.py 的 select_target 同值）。
# Blackwell（算力 ≥12.0，如 5090）选 cuda13，其余 NVIDIA 选 cuda12——清单缺 cuda13
# 时 resolve_bundle() 直接 missing-target，5090 用户装不上运行时。
CUDA12_TARGET_KEY = "win32-x64-nvidia-cuda12"
CUDA13_TARGET_KEY = "win32-x64-nvidia-cuda13"
DEFAULT_RUNTIME_TARGET_KEYS = (CUDA12_TARGET_KEY, CUDA13_TARGET_KEY)
WORKFLOWS_RELATIVE = Path("resources") / "runtime-bundle" / "comfyui-workflows"
FLASHVSR_NODE_RELATIVE = (
    Path("resources") / "runtime-bundle" / "custom_nodes" / "ComfyUI_FlashVSR"
)
ACCEPTANCE_WORKFLOW_IDS = ("h3_lipsync", "qwen_image_edit")
# P-449 打包闸的数据：仓库 comfyui-workflows 当前 16 对（16 本体 ＋ 16 货单）＝32 文件。
EXPECTED_REPO_WORKFLOW_FILE_COUNT = 32

# 源清单（不是 pack 里复制出来的那份）：随包清单的 launchArgs 源头在这里。
SOURCE_MANIFEST_PATH = PACKAGING_DIR / "comfyui-backend" / "backend-bundle.json"
# P-249：ComfyUI 0.42.1 把 Manager 当核心 pip 包，带这枚 flag 会在干净机启动即失败。
FORBIDDEN_LAUNCH_ARG = "--enable-manager"

# 完整 CPython 3.12（venv/ensurepip 可用）——与 test_packaging_lock_gate.py 同源。
# 输入解析收在 tests/packaging_support.py：环境变量 → 仓库/build-input 自动发现；
# 本机没有构建输入时由 require_* skip 并点名变量（P-394：默认值不再写死绝对路径）。

# 布局断言的基础件（当前完整树 70 项；本文件覆盖 runtime-bundle、P-240 worker 与
# P-474 云注册表增补）。
BASE_REQUIRED_FILES = (
    "StardustCanvas.exe",
    "resources.pak",
    "icudtl.dat",
    "resources/app/main.js",
    "resources/app/backend.js",
    "resources/app/preload.js",
    "resources/app/credentialVault.js",
    "resources/app/icons/stardust.ico",
    "resources/app/package.json",
    "resources/app/node_modules/velopack/package.json",
    "resources/app/node_modules/velopack/lib/index.js",
    "resources/app/node_modules/velopack/lib/native/velopack_nodeffi_win_x64_msvc.node",
    "resources/app/node_modules/@neon-rs/load/dist/index.js",
    "resources/backend/canvas-gateway.exe",
    "resources/backend/vendor/ffmpeg/ffmpeg.exe",
    "resources/backend/vendor/ffmpeg/ffprobe.exe",
    "resources/python312/python.exe",
    "resources/python312/Lib/venv/__init__.py",
    "resources/python312/Lib/ensurepip/__init__.py",
    "resources/python312/LICENSE.txt",
    "resources/python312/libcrypto-3.dll",
    "resources/python312/libssl-3.dll",
    "resources/opencode/rg.exe",
    "resources/opencode/NOTICE.txt",
    "resources/workers/local_worker_paths.py",
    "resources/workers/tts_local/server.py",
    "resources/workers/NOTICE.txt",
    "resources/workers/site-packages/typing_extensions.py",
    "resources/workers/site-packages/pydantic_core/_pydantic_core.cp312-win_amd64.pyd",
    "resources/web/index.html",
    "resources/web/favicon.svg",
    "resources/web/favicon.ico",
)
BASE_REQUIRED_DIRECTORIES = (
    "locales",
    "resources/python312/DLLs",
    "resources/python312/include",
    "resources/python312/libs",
    "resources/python312/Lib/ensurepip/_bundled",
    "resources/workers/site-packages",
    *(
        f"resources/workers/site-packages/{name}"
        for name in (
            "fastapi",
            "starlette",
            "pydantic",
            "pydantic_core",
            "anyio",
            "h11",
            "click",
            "uvicorn",
            "idna",
            "annotated_doc",
            "annotated_types",
            "typing_inspection",
            "opentelemetry",
        )
    ),
    "resources/web/assets",
)
BASE_MIGRATION_DIRECTORIES = (
    "resources/backend/canvas/vault_store/migrations",
    "resources/backend/canvas/asset_center/migrations",
)


def _decode_console(data: bytes) -> str:
    """解码 PowerShell 5.1 重定向输出（本机控制台码页是 cp936）。

    Why 逐行双编码：同一块 stdout 里混两种来源——PowerShell 自己的 `Write-Host`
    走控制台码页（cp936），被它调起的 Python 子进程透传输出走 UTF-8。整块按单一
    编码解必有一半变成 U+FFFD，中文断言就永远读不到（全量实撞：P-449 正控等
    多条一直读不到「工作流闸：32 个仓库文件…」那句放行读数）。逐行按 UTF-8 →
    本机首选 → GBK 严格解，解出即用——UTF-8 必须先试：GBK 编码域几乎覆盖任意
    双字节高位序列，把 UTF-8 行先喂给 cp936 会「成功」解成锟斤拷形态的乱码；
    反过来 GBK 行喂 UTF-8 几乎必抛（非法起始字节）。
    """
    preferred_encoding = locale.getpreferredencoding(False) or "utf-8"
    lines = []
    for raw_line in data.split(b"\n"):
        for encoding in ("utf-8", preferred_encoding, "gbk"):
            try:
                lines.append(raw_line.decode(encoding))
                break
            except UnicodeDecodeError:
                continue
        else:
            lines.append(raw_line.decode("utf-8", errors="replace"))
    return "\n".join(lines)


def _combined_output(result: subprocess.CompletedProcess[bytes]) -> str:
    return f"{_decode_console(result.stdout)}\n{_decode_console(result.stderr)}"


def _without_whitespace(text: str) -> str:
    """去掉全部空白。

    Why：PowerShell 5.1 的控制台格式化会按窗口宽度折行，长路径可能在中间被
    插入换行/对齐空格（跑过时见 `pytest-of-Ent|erprise\\py    test-13874`）。
    判「输出有没有点名某条完整路径」时先抹掉空白，免得把折行误判成漏报。
    """
    return re.sub(r"\s+", "", text)


def _run_powershell(
    script: Path, arguments: list[str], working_dir: Path
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            *arguments,
        ],
        cwd=working_dir,
        capture_output=True,
        timeout=POWERSHELL_TIMEOUT_SECONDS,
    )


def _write_file(path: Path, content: str = "x") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _write_json(path: Path, content: str = "{}") -> None:
    _write_file(path, content)


def _write_runtime_bundle(pack_dir: Path) -> None:
    """写入布局断言要求的清单、工作流、云注册表与 FlashVSR 策展节点必需件。"""
    _write_json(pack_dir / RUNTIME_MANIFEST_RELATIVE)
    _write_json(pack_dir / REGISTRY_RELATIVE)
    workflows_dir = pack_dir / WORKFLOWS_RELATIVE
    workflows_dir.mkdir(parents=True, exist_ok=True)
    for workflow_id in ACCEPTANCE_WORKFLOW_IDS:
        _write_json(workflows_dir / f"{workflow_id}.json")
        _write_json(workflows_dir / f"{workflow_id}.manifest.json")
    for name in ("__init__.py", "FlashVSR_node.py", "LICENSE"):
        _write_file(pack_dir / FLASHVSR_NODE_RELATIVE / name)


def _build_complete_pack_dir(pack_dir: Path) -> None:
    for relative in BASE_REQUIRED_FILES:
        _write_file(pack_dir / relative)
    # opencode.exe 的判据是最小体积（1 MB），不能用 1 字节占位。
    _write_file(pack_dir / "resources" / "opencode" / "opencode.exe", "x" * (1024 * 1024))
    _write_json(
        pack_dir / "resources" / "opencode" / "assistant.json",
        json.dumps({
            "default_agent": "media-agent",
            "agent": {
                "build": {"disable": True},
                "plan": {"disable": True},
                "explore": {"disable": True},
                "general": {"disable": True},
                "media-agent": {"mode": "primary", "tools": {"*": False}},
            },
        }),
    )
    for relative in BASE_REQUIRED_DIRECTORIES:
        (pack_dir / relative).mkdir(parents=True, exist_ok=True)
    for relative in BASE_MIGRATION_DIRECTORIES:
        _write_file(pack_dir / relative / "001_initial.sql")
    _write_json(pack_dir / "resources" / "model-packs" / "starter.json")
    _write_runtime_bundle(pack_dir)


def _write_local_runtime_archive(
    pack_dir: Path,
    *,
    tar_bytes: bytes = b"candidate-runtime-tar",
    sha_override: str | None = None,
) -> Path:
    """写一个随包 tar 与其清单条目（合成树用小占位，不复制 3.6GB）。"""
    bundle_root = pack_dir / "resources" / "runtime-bundle"
    bundle_root.mkdir(parents=True, exist_ok=True)
    archive_name = "comfyui-backend-candidate.tar.gz"
    archive_path = bundle_root / archive_name
    archive_path.write_bytes(tar_bytes)
    manifest = {
        "schemaVersion": 3,
        "version": "0.1.12-p217b-candidate",
        "targets": {
            "win32-x64-nvidia-cuda12": {
                "status": "published",
                "runtime": "cuda12",
                "bundle": {
                    "schemaVersion": 3,
                    "target": "win32-x64-nvidia-cuda12",
                    "version": "0.1.12-p217b-candidate",
                    "buildId": "p217b-cu126-20261024",
                    "file": archive_name,
                    "sha256": sha_override or hashlib.sha256(tar_bytes).hexdigest(),
                    "sizeBytes": len(tar_bytes),
                    "urls": {
                        "domestic": "https://cdn.example.invalid/domestic.tar.gz",
                        "overseas": "https://cdn.example.invalid/overseas.tar.gz",
                    },
                },
            }
        },
    }
    (bundle_root / "backend-bundle.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return archive_path


def _write_runtime_bundle_source(
    bundle_dir: Path,
    archive_path: Path,
    *,
    tar_bytes: bytes,
    target_keys: tuple[str, ...] = DEFAULT_RUNTIME_TARGET_KEYS,
    build_id: str | None = None,
    launch_args: tuple[str, ...] | None = None,
) -> None:
    """准备 build_desktop -RuntimeBundleDir 的源：清单 + 验收工作流 + 候选 tar 引用。

    `target_keys` 决定清单里声明哪几档运行时；缺省两档齐全（和发布清单一致），
    两档指向同一个 tar（P-436 用例的合成形态，不复制两份几十 MB 占位）。

    ★ P-449：工作流源**整目录复制仓库的 `comfyui-workflows/`**——build_desktop
    新增的打包闸以仓库为基准逐文件 sha256 比对；合成树里若只写两条占位工作流，
    正控用例会被闸判成"运行时源缺 30 个仓库工作流"（夹具事故，不是产品坏）。
    """
    bundle_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PROJECT_ROOT / "comfyui-workflows", bundle_dir / "comfyui-workflows")
    for name in ("__init__.py", "FlashVSR_node.py", "LICENSE"):
        _write_file(bundle_dir / "custom_nodes" / "ComfyUI_FlashVSR" / name)
    targets: dict[str, object] = {}
    for target_key in target_keys:
        runtime = "cuda13" if target_key == CUDA13_TARGET_KEY else "cuda12"
        targets[target_key] = {
            "status": "published",
            "runtime": runtime,
            "bundle": {
                "schemaVersion": 3,
                "target": target_key,
                "version": "0.1.12-p217b-candidate",
                "buildId": build_id or f"p217b-{runtime}-20261024",
                "file": archive_path.name,
                "sha256": hashlib.sha256(tar_bytes).hexdigest(),
                "sizeBytes": len(tar_bytes),
                # B1 verifier 闸 ④：urls 末段必须与 bundle.file 同名。
                "urls": {
                    "domestic": f"https://cdn.example.invalid/{archive_path.name}",
                    "overseas": (
                        f"https://cdn.example.invalid/overseas/{archive_path.name}"
                    ),
                },
                # B1 verifier 闸 ⑦：24G 档固定两 flag。
                "launchArgs": list(
                    launch_args
                    if launch_args is not None
                    else verify_runtime_bundle.REQUIRED_LAUNCH_ARGS
                ),
            },
        }
    manifest = {
        "schemaVersion": 3,
        "version": "0.1.12-p217b-candidate",
        "targets": targets,
    }
    (bundle_dir / "backend-bundle.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )


def _prepare_synthetic_project(tmp_path: Path) -> Path:
    """造一棵最小项目树，让 build_desktop.ps1 能走到 runtime-bundle 校验。"""
    project_root = tmp_path / "project"
    packaging_dir = project_root / "packaging"
    packaging_dir.mkdir(parents=True)
    for script in (
        BUILD_SCRIPT,
        VERIFY_SCRIPT,
        HELPERS_SCRIPT,
        PATH_HELPERS_SCRIPT,
        GENERATOR_SCRIPT,
        # B1：build_desktop.ps1 的 ⑦c 会真调用它；合成树缺了会在运行期 FileNotFound。
        RUNTIME_VERIFIER_SCRIPT,
        # B3：⑦d 会真调用它。
        H3_MEMORY_PATCH_SCRIPT,
    ):
        shutil.copyfile(script, packaging_dir / script.name)
    # P-449：build_desktop 的工作流打包闸以「脚本同级 ../comfyui-workflows」为基准；
    # 合成树把仓库工作流按原值搬进来，闸才有可比对的基准（不是另造一份夹具）。
    shutil.copytree(PROJECT_ROOT / "comfyui-workflows", project_root / "comfyui-workflows")
    # P-474：生成器从 `<项目根>/src/canvas/` import 名册与注册表 schema；合成树必须有
    # 同一份最小源码面（否则步骤⑦b 的生成调用会 ModuleNotFoundError）。
    for source_name in SOURCE_CANVAS_MODULES:
        source_file = PROJECT_ROOT / "src" / "canvas" / source_name
        target_file = project_root / "src" / "canvas" / source_name
        target_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_file, target_file)

    # 版本三处同值（脚本的第一道断言）。
    _write_json(project_root / "desktop" / "package.json", '{"version":"0.2.0"}')
    _write_json(project_root / "web" / "package.json", '{"version":"0.2.0"}')
    _write_file(
        project_root / "pyproject.toml",
        '[project]\nname = "stardust-canvas"\nversion = "0.2.0"\n',
    )
    # 第四方版本闸（build_desktop.ps1 在 5a451151c 引入）：要求项目根下存在
    # `src/server/routers/project_archive.py`，且正则取到的 `ARCHIVE_APP_VERSION`
    # 字面量与三处版本同值，缺件或取不到即 fail-closed。合成树必须造这份源码面，
    # 否则合成构建在版本闸就红（与真实文件同形状，值跟三处合成版本）。
    _write_file(
        project_root / "src" / "server" / "routers" / "project_archive.py",
        'from typing import Final\n\nARCHIVE_APP_VERSION: Final = "0.2.0"\n',
    )

    # Electron 运行时与随包 npm 依赖（只被 Test-Path 检查）。
    _write_file(project_root / "desktop" / "node_modules" / "electron" / "dist" / "electron.exe")
    _write_file(project_root / "desktop" / "node_modules" / "electron" / "dist" / "resources.pak")
    _write_file(project_root / "desktop" / "node_modules" / "electron" / "dist" / "icudtl.dat")
    (project_root / "desktop" / "node_modules" / "electron" / "dist" / "locales").mkdir(
        parents=True, exist_ok=True
    )
    _write_json(
        project_root / "desktop" / "node_modules" / "velopack" / "package.json",
        '{"version":"1.2.161"}',
    )
    _write_file(
        project_root / "desktop" / "node_modules" / "velopack" / "lib" / "index.js"
    )
    _write_file(
        project_root
        / "desktop"
        / "node_modules"
        / "velopack"
        / "lib"
        / "native"
        / "velopack_nodeffi_win_x64_msvc.node"
    )
    _write_json(
        project_root / "desktop" / "node_modules" / "@neon-rs" / "load" / "package.json"
    )
    _write_file(
        project_root / "desktop" / "node_modules" / "@neon-rs" / "load" / "dist" / "index.js"
    )
    _write_file(
        project_root / "desktop" / "main.js",
        'require("./backend.js");\nrequire("./credentialVault.js");\n',
    )
    for shell_file in ("backend.js", "preload.js", "credentialVault.js"):
        _write_file(project_root / "desktop" / shell_file)
    _write_file(project_root / "desktop" / "icons" / "stardust.ico")
    # 合成构建只验证编排；rcedit 真写图标由 desktop/test/setMainIcon.test.js 与真跑验收。
    _write_file(project_root / "desktop" / "scripts" / "set-main-icon.js", "// fixture no-op\n")

    # 前端产物与源码（新鲜度判据）。
    _write_file(project_root / "web" / "dist" / "index.html")
    _write_file(project_root / "web" / "dist" / "favicon.svg")
    _write_file(project_root / "web" / "dist" / "favicon.ico")
    (project_root / "web" / "dist" / "assets").mkdir(parents=True, exist_ok=True)
    _write_file(project_root / "web" / "src" / "app.js")
    # 新鲜度判据要求 dist 晚于源码；同一秒内写入会判「过期」。
    future = time.time() + 60
    os.utime(project_root / "web" / "dist" / "index.html", (future, future))

    # 随箱 opencode 源件（build_desktop 在 runtime-bundle 校验之前会先查它）。
    opencode_source = project_root / "packaging" / "opencode"
    _write_file(opencode_source / "opencode.exe", "x" * (1024 * 1024))
    for name in ("rg.exe", "NOTICE.txt"):
        _write_file(opencode_source / name)
    _write_json(
        project_root / "opencode" / "assistant.json",
        json.dumps({
            "default_agent": "media-agent",
            "agent": {
                "build": {"disable": True},
                "plan": {"disable": True},
                "explore": {"disable": True},
                "general": {"disable": True},
                "media-agent": {"mode": "primary", "tools": {"*": False}},
            },
        }),
    )
    _write_json(project_root / "packaging" / "model-packs" / "starter.json", '{"packs":[]}')

    # 随包技能源（P-357）：build_desktop 的 ④b 会整目录复制并逐件验收两件必备文件。
    for skill_name in ("video-ffmpeg", "comfyui-local", "subtitle-timing"):
        _write_file(
            project_root / "bundled-skills" / skill_name / "SKILL.md",
            f"---\nname: {skill_name}\ndescription: fixture\n---\nfixture body\n",
        )
        _write_file(
            project_root / "bundled-skills" / skill_name / "meta.yaml",
            f'display-name-zh: "{skill_name}"\nversion: "0.1.0"\n',
        )

    # 本地 TTS worker staging（P-240）：build_desktop 的步骤⑨按原值复制它。
    # 依赖文件只需「存在且非空」——合成布局断言用 -SkipWorkerSmoke，不做真导入。
    worker_staging = tmp_path / "local-worker"
    _write_file(worker_staging / "local_worker_paths.py")
    _write_file(
        worker_staging / "tts_local" / "server.py",
        "class App:\n    title = 'tts-local'\n\n\napp = App()\n",
    )
    _write_file(worker_staging / "NOTICE.txt")
    _write_file(worker_staging / "site-packages" / "typing_extensions.py")
    for dependency in (
        "fastapi",
        "starlette",
        "pydantic",
        "anyio",
        "h11",
        "click",
        "uvicorn",
        "idna",
        "annotated_doc",
        "annotated_types",
        "typing_inspection",
        "opentelemetry",
    ):
        _write_file(worker_staging / "site-packages" / dependency / "__init__.py")
    _write_file(
        worker_staging
        / "site-packages"
        / "pydantic_core"
        / "_pydantic_core.cp312-win_amd64.pyd"
    )

    # 后端产物（-BackendDistDir 指向它）。
    backend_dist_dir = tmp_path / "backend-dist"
    _write_file(backend_dist_dir / "canvas-gateway.exe")
    _write_file(backend_dist_dir / "canvas" / "vault_store" / "migrations" / "001_initial.sql")
    _write_file(backend_dist_dir / "canvas" / "asset_center" / "migrations" / "001_initial.sql")
    _write_file(backend_dist_dir / "vendor" / "ffmpeg" / "ffmpeg.exe")
    _write_file(backend_dist_dir / "vendor" / "ffmpeg" / "ffprobe.exe")
    return project_root


def _run_build_desktop(
    tmp_path: Path,
    project_root: Path,
    runtime_bundle_dir: Path,
    *,
    runtime_bundle_archive: Path | None = None,
    acceleration_requirements: Path | None = None,
) -> subprocess.CompletedProcess[bytes]:
    python_runtime_dir = require_python_runtime_dir()
    arguments = [
        "-DistRoot",
        str(tmp_path / "dist"),
        "-ReleasesDir",
        str(tmp_path / "releases"),
        "-BackendDistDir",
        str(tmp_path / "backend-dist"),
        "-PythonRuntimeDir",
        str(python_runtime_dir),
        "-RuntimeBundleDir",
        str(runtime_bundle_dir),
        "-LocalWorkerDir",
        str(tmp_path / "local-worker"),
        "-SkipVpk",
    ]
    if runtime_bundle_archive is not None:
        arguments.extend(["-RuntimeBundleArchive", str(runtime_bundle_archive)])
    if acceleration_requirements is not None:
        arguments.extend(["-AccelerationRequirements", str(acceleration_requirements)])
    return _run_powershell(
        project_root / "packaging" / "build_desktop.ps1",
        arguments,
        tmp_path,
    )


def _assert_stopped_before_assembly(
    result: subprocess.CompletedProcess[bytes], tmp_path: Path
) -> str:
    """负控三件套：非零退出、输出命中预期中文、未进入组装阶段。"""
    output = _combined_output(result)
    assert result.returncode != 0, f"期望非零退出，实际 0；输出：\n{output}"
    assert "==> ①" not in output, f"走进了组装阶段（输出出现步骤①）：\n{output}"
    assert not (tmp_path / "dist" / "StardustCanvas-win32-x64").exists(), "组装目录被创建了"
    return output


# ---------------------------------------------------------------- ⑦ 布局断言


def test_布局断言在完整树上通过70项(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == 0, f"期望 exit 0，实际 {result.returncode}；输出：\n{output}"
    assert f"布局断言通过（{EXPECTED_LAYOUT_CHECK_COUNT} 项检查全绿）" in output, (
        f"没有读到 {EXPECTED_LAYOUT_CHECK_COUNT} 项全绿；输出：\n{output}"
    )


def test_布局断言缺FlashVSR节点许可文件时exit2(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    (pack_dir / FLASHVSR_NODE_RELATIVE / "LICENSE").unlink()

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"缺 FlashVSR LICENSE 仍通过；输出：\n{output}"
    )
    assert "ComfyUI_FlashVSR" in output and "LICENSE" in output


def test_布局断言缺云工作流注册表时exit2(tmp_path: Path) -> None:
    """P-474：旁路组装缺 `resources/runtime-bundle/workflow-registry.json` ⇒ 布局闸红。

    Why 单独一条：`build_desktop.ps1` 自己会拒绝缺注册表的包，但**旁路组装**
    （手工拼资源目录/别的打包脚本）可以绕过它；布局验证是最后一道。
    """
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    (pack_dir / REGISTRY_RELATIVE).unlink()

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"缺云工作流注册表仍通过布局断言；输出：\n{output}"
    )
    assert "workflow-registry.json" in output, f"没有点名缺失的注册表；输出：\n{output}"


def test_布局断言有随包tar时按清单校验sha与字节(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    archive_path = _write_local_runtime_archive(pack_dir)

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == 0, f"期望 exit 0，实际 {result.returncode}；输出：\n{output}"
    assert (
        f"布局断言通过（{EXPECTED_LAYOUT_CHECK_COUNT + 1} 项检查全绿）" in output
    ), f"有随包 tar 时应多一项检查；输出：\n{output}"
    assert archive_path.name in output, f"没有点名随包 tar；输出：\n{output}"


def test_布局断言随包tar的sha不符时exit2(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    _write_local_runtime_archive(pack_dir, sha_override="0" * 64)

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"期望 exit {EXPECTED_LAYOUT_FAILURE_EXIT_CODE}，实际 {result.returncode}；输出：\n{output}"
    )
    assert "sha256 不符" in output, f"没有点名 sha 不符；输出：\n{output}"


def test_布局断言随包tar字节不符时exit2(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    archive_path = _write_local_runtime_archive(pack_dir)
    archive_path.write_bytes(b"changed-size")

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"期望 exit {EXPECTED_LAYOUT_FAILURE_EXIT_CODE}，实际 {result.returncode}；输出：\n{output}"
    )
    assert "字节数不符" in output, f"没有点名字节数不符；输出：\n{output}"


def test_布局断言缺credentialVault时exit2点名(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    (pack_dir / "resources" / "app" / "credentialVault.js").unlink()

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"期望 exit {EXPECTED_LAYOUT_FAILURE_EXIT_CODE}，实际 {result.returncode}；输出：\n{output}"
    )
    assert "缺文件: resources\\app\\credentialVault.js" in output, (
        f"没有点名缺 credentialVault.js；输出：\n{output}"
    )


def test_布局断言缺runtime_bundle时exit2点名缺件_补齐后再次全绿(tmp_path: Path) -> None:
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    shutil.rmtree(pack_dir / "resources" / "runtime-bundle")

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"期望 exit {EXPECTED_LAYOUT_FAILURE_EXIT_CODE}，实际 {result.returncode}；输出：\n{output}"
    )
    assert "缺文件: resources\\runtime-bundle\\backend-bundle.json" in output, (
        f"没有点名缺运行时清单；输出：\n{output}"
    )
    assert "缺目录: resources\\runtime-bundle\\comfyui-workflows" in output, (
        f"没有点名缺工作流目录；输出：\n{output}"
    )

    # 恢复后必须重新回到 70/70（幂等，不残留红状态）。
    _write_runtime_bundle(pack_dir)
    restored = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    restored_output = _combined_output(restored)
    assert restored.returncode == 0, f"补齐后仍失败：\n{restored_output}"
    assert f"布局断言通过（{EXPECTED_LAYOUT_CHECK_COUNT} 项检查全绿）" in restored_output, (
        f"补齐后没有回到 {EXPECTED_LAYOUT_CHECK_COUNT} 项全绿；输出：\n{restored_output}"
    )


def test_布局断言缺TTS_worker入口时exit2点名缺件(tmp_path: Path) -> None:
    """P-240 红测：没有 resources\\workers\\tts_local\\server.py 必须 exit 2。

    Why 单列：这条正是 0.3.0 安装包 `/api/speech/voices` 503 的根因面——
    布局脚本过去没有 worker 断言，会「假绿」放行一个缺 worker 的包。
    """
    pack_dir = tmp_path / "StardustCanvas-win32-x64"
    _build_complete_pack_dir(pack_dir)
    (pack_dir / "resources" / "workers" / "tts_local" / "server.py").unlink()

    result = _run_powershell(
        VERIFY_SCRIPT,
        ["-PackDir", str(pack_dir), "-SkipPythonSmoke", "-SkipWorkerSmoke"],
        tmp_path,
    )
    output = _combined_output(result)

    assert result.returncode == EXPECTED_LAYOUT_FAILURE_EXIT_CODE, (
        f"期望 exit {EXPECTED_LAYOUT_FAILURE_EXIT_CODE}，实际 {result.returncode}；输出：\n{output}"
    )
    assert "缺文件: resources\\workers\\tts_local\\server.py" in output, (
        f"没有点名缺 worker 入口；输出：\n{output}"
    )


# ---------------------------------------------------------------- ⑧ 组装早失败


def test_组装前缺runtime_bundle目录即失败并点名路径(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    missing_bundle_dir = tmp_path / "not-created-runtime-bundle"

    result = _run_build_desktop(tmp_path, project_root, missing_bundle_dir)
    output = _assert_stopped_before_assembly(result, tmp_path)

    assert "运行时清单与工作流源目录" in output, f"没点名源目录用途；输出：\n{output}"
    assert _without_whitespace(str(missing_bundle_dir)) in _without_whitespace(output), (
        f"没点名缺失的完整路径；输出：\n{output}"
    )


def test_组装前源目录缺清单即失败并点名路径(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-without-manifest"
    bundle_dir.mkdir()

    result = _run_build_desktop(tmp_path, project_root, bundle_dir)
    output = _assert_stopped_before_assembly(result, tmp_path)

    assert "运行时清单（backend-bundle.json）" in output, f"没点名缺清单；输出：\n{output}"
    assert _without_whitespace(str(bundle_dir / "backend-bundle.json")) in _without_whitespace(output), (
        f"没点名缺失清单的完整路径；输出：\n{output}"
    )


def test_组装带候选tar时复制到resources_runtime_bundle并写记录(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-source"
    # B1：build_desktop 的 ⑦c 会真读 tar（wheels/lock），占位字节不再能过；用合成 tar。
    archive_path, _, _ = _build_synthetic_runtime_bundle(tmp_path)
    tar_bytes = archive_path.read_bytes()
    _write_runtime_bundle_source(
        bundle_dir, archive_path, tar_bytes=tar_bytes, build_id=RUNTIME_BUILD_ID
    )

    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        runtime_bundle_archive=archive_path,
    )
    output = _combined_output(result)

    assert result.returncode == 0, f"期望 exit 0，实际 {result.returncode}；输出：\n{output}"
    pack_dir = tmp_path / "dist" / "StardustCanvas-win32-x64"
    copied = pack_dir / "resources" / "runtime-bundle" / archive_path.name
    assert copied.read_bytes() == tar_bytes, "随包 tar 未按字节复制到 pack"
    # P-357：④b 的三件技能必须真的落进 <resources>\skills（整目录复制，不是只写日志）。
    bundled_skills = pack_dir / "resources" / "skills"
    for skill_name in ("video-ffmpeg", "comfyui-local", "subtitle-timing"):
        assert (bundled_skills / skill_name / "SKILL.md").is_file(), (
            f"随包技能 {skill_name}/SKILL.md 没有落进 pack"
        )
        assert (bundled_skills / skill_name / "meta.yaml").is_file(), (
            f"随包技能 {skill_name}/meta.yaml 没有落进 pack"
        )
    assert (pack_dir / FLASHVSR_NODE_RELATIVE / "FlashVSR_node.py").is_file(), (
        "FlashVSR 策展节点没有随 runtime-bundle 复制进包"
    )
    assert (pack_dir / FLASHVSR_NODE_RELATIVE / "LICENSE").is_file(), (
        "FlashVSR 的 Apache-2.0 许可文件没有随包"
    )
    assert (
        pack_dir / "resources" / "runtime-bundle" / "backend-bundle.json"
    ).read_bytes() == (bundle_dir / "backend-bundle.json").read_bytes(), "清单未随包复制"
    # P-474：云注册表由构建期生成器写进 pack 的 runtime-bundle（**不写源目录**，
    # 那可能是用户的 build-input；也不许落进 comfyui-workflows/——遍历坑）。
    registry_target = pack_dir / REGISTRY_RELATIVE
    assert registry_target.is_file(), "随包 runtime-bundle 缺 workflow-registry.json"
    registry_payload = json.loads(registry_target.read_text(encoding="utf-8"))
    registry_rows = registry_payload["workflows"]
    assert len(registry_rows) == EXPECTED_CLOUD_REGISTRY_ROWS, len(registry_rows)
    assert "MiniMax-H3" in {row["id"] for row in registry_rows}
    assert not (pack_dir / WORKFLOWS_RELATIVE / "workflow-registry.json").exists(), (
        "注册表落进了工作流目录：WorkflowLibrary.list_workflows 会把它当工作流 load()"
    )
    # ★ 不写 build-input：生成器只写组装产物。源目录（可能就是用户的 build-input）
    # 事后必须一字节不多。
    assert not (bundle_dir / "workflow-registry.json").exists(), (
        "注册表写进了 -RuntimeBundleDir 源目录（可能是用户的 build-input）"
    )
    assert not (bundle_dir / WORKFLOWS_RELATIVE.name / "workflow-registry.json").exists(), (
        "注册表写进了源工作流目录"
    )
    record = (tmp_path / "dist" / "build-desktop-record.txt").read_text(encoding="utf-8")
    assert archive_path.name in record, "构建记录没点名随包 tar"
    assert "内部候选" in record, "构建记录没写内部候选声明"
    # P-492：记录必须写**实际输出根**与决策类型（显式传了 -DistRoot 就是「显式」），
    # 否则出了短根包没人能从记录追到产物落在哪。
    assert f"输出根: {tmp_path / 'dist'}" in record, "构建记录没写实际输出根"
    assert "输出根决策: 显式" in record, "构建记录没写显式输出根决策"
    assert "上限 259" in record, "构建记录没写 MAX_PATH 上限口径"


def _prepare_build_with_runtime_bundle(tmp_path: Path) -> tuple[Path, Path, Path]:
    """合成项目树 ＋ 与仓库工作流一致的运行时源 ＋ 可过 ⑦c 的合成 tar。"""
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-source"
    archive_path, _, _ = _build_synthetic_runtime_bundle(tmp_path)
    _write_runtime_bundle_source(
        bundle_dir,
        archive_path,
        tar_bytes=archive_path.read_bytes(),
        build_id=RUNTIME_BUILD_ID,
    )
    return project_root, bundle_dir, archive_path


def test_组装工作流源与仓库逐文件一致时通过(tmp_path: Path) -> None:
    """P-449 正控：运行时源与仓库 `comfyui-workflows/` 逐文件 sha256 一致 ⇒ 构建通过。

    Why 单独一条：闸若写歪成"永远 throw"，只测失败面逮不到；这里的结果行是
    闸真跑过并且放行的证据。
    """
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode == 0, f"一致时构建失败；输出：\n{output}"
    workflow_file_count = len(
        [path for path in (PROJECT_ROOT / "comfyui-workflows").rglob("*") if path.is_file()]
    )
    assert workflow_file_count == EXPECTED_REPO_WORKFLOW_FILE_COUNT, (
        f"仓库工作流文件数漂了：期望 {EXPECTED_REPO_WORKFLOW_FILE_COUNT}，"
        f"实际 {workflow_file_count}（新增/删除工作流时同步更新本常量）"
    )
    assert (
        f"工作流闸：{EXPECTED_REPO_WORKFLOW_FILE_COUNT} 个仓库文件与运行时源逐文件 sha256 一致"
        in output
    ), f"没有读到工作流闸放行读数；输出：\n{output}"


def test_组装运行时工作流与仓库不一致时失败并点名文件与两串sha(
    tmp_path: Path,
) -> None:
    """P-449：运行时源（可能是冻结副本/build-input）与仓库工作流漂移 ⇒ 拒出包。

    改一字节即可（内容变、文件名不变）；报错必须点名相对路径与两串 sha256，
    否则排障时只能看到"某个文件不一样"。
    """
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    relative_path = Path("comfyui-workflows") / "realesrgan_enhance.manifest.json"
    target = bundle_dir / relative_path
    original_bytes = target.read_bytes()
    mutated_bytes = bytearray(original_bytes)
    mutated_bytes[0] ^= 0x01
    target.write_bytes(bytes(mutated_bytes))

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"运行时源与仓库不一致仍构建成功；输出：\n{output}"
    normalized = _without_whitespace(output).lower()
    assert "realesrgan_enhance.manifest.json" in normalized, (
        f"没有点名漂移的相对路径；输出：\n{output}"
    )
    assert hashlib.sha256(original_bytes).hexdigest() in normalized, (
        f"没有点名仓库侧 sha256；输出：\n{output}"
    )
    assert hashlib.sha256(bytes(mutated_bytes)).hexdigest() in normalized, (
        f"没有点名运行时源侧 sha256；输出：\n{output}"
    )


def test_组装运行时工作流多出vendor文件时通过并warn(tmp_path: Path) -> None:
    """P-449 边界：运行时源多出的**非 JSON** vendor 文件允许随包，打一行 warn。

    Why 放行：运行时源可能带仓库没有的厂商件（许可证/说明/二进制）；闸只问
    "仓库里的每个文件在不在、相不相等"，不把非 JSON 多出件当漂移。
    """
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    extra_file = bundle_dir / "comfyui-workflows" / "vendor_only_extra.txt"
    extra_file.write_text("vendor-only", encoding="utf-8")

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode == 0, f"多出 vendor 文件不应阻止构建；输出：\n{output}"
    assert "vendor_only_extra.txt" in output, f"warn 没点名多出的文件；输出：\n{output}"
    assert "运行时源多出" in output, f"没有打 warn（缺省静默放行）；输出：\n{output}"


def test_组装运行时工作流多出json时失败并点名(tmp_path: Path) -> None:
    """P-449：运行时源多出的 `*.json` 必须拒——`WorkflowLibrary.list_workflows`
    会把每个 `<id>.json` 当工作流 `load()`，仓库没列入过的 JSON 是幽灵工作流，
    坏 JSON 更会让清单口 500。非 JSON 多出件才走 warn 放行。

    ★ 额外 JSON 连同货单一起造：既有「工作流本体必须有货单」闸在更前面；
    这样才真正落到 P-449 新闸的多出 JSON 分支。
    """
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    extra_json = bundle_dir / "comfyui-workflows" / "vendor_only_extra.json"
    extra_json.write_text("{}", encoding="utf-8")
    (extra_json.parent / "vendor_only_extra.manifest.json").write_text(
        "{}", encoding="utf-8"
    )

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"多出未登记的 JSON 仍构建成功；输出：\n{output}"
    normalized = _without_whitespace(output)
    assert "vendor_only_extra.json" in normalized, (
        f"没有点名多出的 JSON 文件；输出：\n{output}"
    )
    assert "JSON 工作流文件" in output, f"没有说明拒绝原因；输出：\n{output}"


def test_组装运行时源缺仓库某个工作流时失败并点名(tmp_path: Path) -> None:
    """P-449：运行时源缺仓库里某个文件（这里删一条工作流本体）⇒ 失败并点名相对路径。

    Why 删本体不删货单：货单缺失会被更前面的「本体必须有货单」闸拦下；删本体
    （且不是验收项）才落到 P-449 新闸的缺失分支。
    """
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    missing_relative = Path("comfyui-workflows") / "h3_t2v.json"
    repo_bytes = (PROJECT_ROOT / missing_relative).read_bytes()
    (bundle_dir / missing_relative).unlink()

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"运行时源缺文件仍构建成功；输出：\n{output}"
    normalized = _without_whitespace(output)
    assert "h3_t2v.json" in normalized, (
        f"没有点名缺失的相对路径；输出：\n{output}"
    )
    assert hashlib.sha256(repo_bytes).hexdigest() in normalized, (
        f"没有点名仓库侧 sha256（缺件也要能核对是不是同一条工作流）；输出：\n{output}"
    )
    assert "运行时源缺仓库工作流" in output, f"没有说明是缺件；输出：\n{output}"


def test_组装缺credentialVault源时失败并点名(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-source"
    tar_bytes = b"candidate-runtime-tar-placeholder"
    archive_path = tmp_path / "comfyui-backend-candidate.tar.gz"
    archive_path.write_bytes(tar_bytes)
    _write_runtime_bundle_source(bundle_dir, archive_path, tar_bytes=tar_bytes)
    (project_root / "desktop" / "credentialVault.js").unlink()

    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        runtime_bundle_archive=archive_path,
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"缺 credentialVault.js 仍构建成功；输出：\n{output}"
    assert "credentialVault.js" in output, f"没有点名缺 credentialVault.js；输出：\n{output}"


def test_组装拒只有cuda12缺cuda13的运行时清单并点名原因(tmp_path: Path) -> None:
    """P-436：清单只有 cuda12、缺 cuda13 → 打包期必须拒。

    Why 这是阻断项：5090（Blackwell，算力 ≥12.0）在
    `src/comfyui_backend/manifest.py::select_target()` 里映射到
    `win32-x64-nvidia-cuda13`；清单缺这档时 `resolve_bundle()` 直接
    `missing-target`，用户装不上运行时。0.3.6 出厂清单只有 cuda12 一档，
    正是这条闸要堵的事故——错误信息必须点名两档并给出原因，不能只报「缺件」。
    """
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-cuda12-only"
    tar_bytes = b"candidate-runtime-tar-placeholder"
    archive_path = tmp_path / "comfyui-backend-candidate.tar.gz"
    archive_path.write_bytes(tar_bytes)
    _write_runtime_bundle_source(
        bundle_dir,
        archive_path,
        tar_bytes=tar_bytes,
        target_keys=(CUDA12_TARGET_KEY,),
    )

    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        runtime_bundle_archive=archive_path,
    )
    output = _combined_output(result)

    assert result.returncode != 0, (
        f"只有 cuda12 的清单被打进了包（5090 用户会装不上运行时）；输出：\n{output}"
    )
    assert CUDA13_TARGET_KEY in output, (
        f"没有点名缺失的档位 {CUDA13_TARGET_KEY}；输出：\n{output}"
    )
    assert CUDA12_TARGET_KEY in output, (
        f"没有点名现有档位 {CUDA12_TARGET_KEY}；输出：\n{output}"
    )
    assert "Blackwell" in output and "12.0" in output, (
        f"没有说明原因（Blackwell 算力 ≥12.0 选 cuda13）；输出：\n{output}"
    )


def test_组装双档运行时清单不被缺档闸拦(tmp_path: Path) -> None:
    """P-436 正控：cuda12 + cuda13 两档（指向同一 tar）→ 越过缺档闸。

    Why 单独一条：只测「拒缺档」而不测「放行双档」，闸写歪成「只要 cuda13 就拒」
    或「任何清单都拒」也会绿。这里只钉「不因缺档而失败」，build 后续因别的原因
    失败不算红（报错不能是缺档这条）。
    """
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-both-targets"
    archive_path, _, _ = _build_synthetic_runtime_bundle(tmp_path)
    tar_bytes = archive_path.read_bytes()
    _write_runtime_bundle_source(
        bundle_dir, archive_path, tar_bytes=tar_bytes, build_id=RUNTIME_BUILD_ID
    )

    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        runtime_bundle_archive=archive_path,
    )
    output = _combined_output(result)

    assert "缺 Blackwell 档" not in output, (
        f"双档清单仍被缺档闸拦下；输出：\n{output}"
    )
    # 步骤⑦末尾的结果行：出现它即证明已越过缺档检查（之后的失败与这条闸无关）。
    assert "（JSON 可解析，无 FILL）" in output, (
        f"没有走到步骤⑦末尾的清单读数行；输出：\n{output}"
    )


def test_主exe在改名后vpk前写入内嵌图标() -> None:
    """E96：--icon 只管 Setup/Update；快捷方式要求 StardustCanvas.exe 自身带图标。"""
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    rename_at = text.index('Rename-Item -LiteralPath (Join-Path $PackDir "electron.exe")')
    icon_at = text.index("$MainIconScript")
    vpk_at = text.index("& vpk @VpkArgs")
    assert "set-main-icon.js" in text
    assert "StardustCanvas.exe 内嵌图标" in text
    assert rename_at < icon_at < vpk_at


# ---------------------------------------------------------------- B1 运行时八闸
#
# 合成 tar 只用假 wheel 文件名与假字节：闸的判据是「文件名里的 cu 变体」与
# 「tar 内字节的 sha/size」，不需要真 3.6GB 输入，也不下载 wheel。

RUNTIME_TARGET = "win32-x64-nvidia-cuda13"
RUNTIME_ARCHIVE_NAME = "comfyui-backend-0.3.9-win32-x64-nvidia-cuda13.tar.gz"
RUNTIME_BUILD_ID = "b1-cu130-20261115"
RUNTIME_LOCK_MEMBER = "comfyui-backend/environment.lock.json"
RUNTIME_BUNDLE_JSON_MEMBER = "comfyui-backend/bundle.json"
RUNTIME_WHEELS_MEMBER_DIR = "comfyui-backend/wheels"
# B3：⑦d 对包内该 member 断言 MiniMaxH3.memory_usage_factor = 1.0。
H3_SUPPORTED_MODELS_MEMBER = "comfyui-backend/ComfyUI/comfy/supported_models.py"
BUILDER_SCRIPT = PACKAGING_DIR / "build_vendor_bundle.py"
RUNTIME_VERIFIER_SCRIPT = PACKAGING_DIR / "verify_runtime_bundle.py"
H3_MEMORY_PATCH_SCRIPT = PACKAGING_DIR / "patch_comfyui_h3_memory.py"


def _good_wheel_names() -> list[str]:
    return [
        "torch-2.14.0+cu130-cp312-cp312-win_amd64.whl",
        "torchvision-0.29.0+cu130-cp312-cp312-win_amd64.whl",
        "torchaudio-2.14.0+cu130-cp312-cp312-win_amd64.whl",
        "comfy_kitchen-0.2.39-cp312-abi3-win_amd64.whl",
        "torchsde-0.2.6-py3-none-any.whl",
    ]


def _wheel_bytes(file_name: str) -> bytes:
    return f"wheel-bytes::{file_name}".encode("utf-8")


def _supported_models_source(factor: str = "1.0") -> str:
    """合成 ComfyUI `supported_models.py`：只造 B3 定位所需的 MiniMaxH3 类段。"""
    return (
        '"""Synthetic ComfyUI supported_models.py excerpt (B3 gate)."""\n'
        "\n"
        "class MiniMaxH3(supported_models_base.BASE):\n"
        f"    memory_usage_factor = {factor}\n"
    )


def _add_tar_bytes(archive: tarfile.TarFile, member_name: str, payload: bytes) -> None:
    info = tarfile.TarInfo(member_name)
    info.size = len(payload)
    info.mtime = 0
    archive.addfile(info, io.BytesIO(payload))


def _lock_entry(file_name: str, payload: bytes) -> dict[str, Any]:
    wheel = verify_runtime_bundle.parse_wheel_filename(file_name)
    assert wheel is not None, file_name
    return {
        "file": wheel.file,
        "package": wheel.package,
        "version": wheel.version,
        "variant": wheel.variant,
        "sizeBytes": len(payload),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def _build_synthetic_runtime_bundle(
    tmp_path: Path,
    *,
    extra_wheel_names: tuple[str, ...] = (),
    omitted_wheel_names: tuple[str, ...] = (),
    bundle_overrides: dict[str, Any] | None = None,
    manifest_mutator: Any = None,
    lock_mutator: Any = None,
    include_lock: bool = True,
    supported_models_factor: str = "1.0",
) -> tuple[Path, Path, str | None]:
    """造一份可过八闸的 tar ＋ manifest；各负控只改一处。"""
    wheel_names = [
        name for name in _good_wheel_names() if name not in omitted_wheel_names
    ] + list(extra_wheel_names)
    wheels = {name: _wheel_bytes(name) for name in wheel_names}
    lock_document: dict[str, Any] = {
        "schemaVersion": 1,
        "generator": "packaging/build_vendor_bundle.py",
        "comfyuiVersion": "0.42.1",
        "comfyKitchenVersion": "0.2.39",
        "torchVersion": "2.14.0+cu130",
        "wheels": sorted(
            (_lock_entry(name, payload) for name, payload in wheels.items()),
            key=lambda entry: entry["file"],
        ),
    }
    if lock_mutator is not None:
        lock_mutator(lock_document)
    lock_bytes = (
        json.dumps(lock_document, indent=2, ensure_ascii=False) + "\n"
    ).encode("utf-8")

    bundle_document: dict[str, Any] = {
        "schemaVersion": 1,
        "target": RUNTIME_TARGET,
        "version": "0.3.9",
        "buildId": RUNTIME_BUILD_ID,
        "comfyuiVersion": "0.42.1",
        "torch": "2.14.0+cu130",
        "torchvision": "0.29.0+cu130",
        "torchaudio": "2.14.0+cu130",
        "comfyKitchenVersion": "0.2.39",
    }
    if bundle_overrides:
        bundle_document.update(bundle_overrides)

    tar_path = tmp_path / RUNTIME_ARCHIVE_NAME
    with tarfile.open(tar_path, "w:gz") as archive:
        for file_name, payload in sorted(wheels.items()):
            _add_tar_bytes(
                archive, f"{RUNTIME_WHEELS_MEMBER_DIR}/{file_name}", payload
            )
        _add_tar_bytes(
            archive,
            RUNTIME_BUNDLE_JSON_MEMBER,
            (json.dumps(bundle_document, indent=2, ensure_ascii=False) + "\n").encode(
                "utf-8"
            ),
        )
        if include_lock:
            _add_tar_bytes(archive, RUNTIME_LOCK_MEMBER, lock_bytes)
        # B3：⑦d 的包内验收 member（默认 1.0 放行；负控传 0.114）。
        _add_tar_bytes(
            archive,
            H3_SUPPORTED_MODELS_MEMBER,
            _supported_models_source(supported_models_factor).encode("utf-8"),
        )

    manifest: dict[str, Any] = {
        "schemaVersion": 3,
        "version": "0.3.9",
        "targets": {
            RUNTIME_TARGET: {
                "status": "published",
                "runtime": "cuda13",
                "bundle": {
                    "schemaVersion": 3,
                    "target": RUNTIME_TARGET,
                    "version": "0.3.9",
                    "buildId": RUNTIME_BUILD_ID,
                    "file": RUNTIME_ARCHIVE_NAME,
                    "sha256": hashlib.sha256(tar_path.read_bytes()).hexdigest(),
                    "sizeBytes": tar_path.stat().st_size,
                    "urls": {
                        "domestic": f"https://cdn.example.test/{RUNTIME_ARCHIVE_NAME}",
                        "overseas": (
                            "https://cdn.example.test/overseas/"
                            f"{RUNTIME_ARCHIVE_NAME}"
                        ),
                    },
                    "launchArgs": list(
                        verify_runtime_bundle.REQUIRED_LAUNCH_ARGS
                    ),
                },
            }
        },
    }
    if manifest_mutator is not None:
        manifest_mutator(manifest)
    manifest_path = tmp_path / "backend-bundle.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    lock_sha256 = (
        hashlib.sha256(lock_bytes).hexdigest() if include_lock else None
    )
    return tar_path, manifest_path, lock_sha256


def _run_runtime_verifier(
    tar_path: Path, manifest_path: Path, build_record: Path | None = None
) -> verify_runtime_bundle.VerifyReport:
    return verify_runtime_bundle.verify_runtime_bundle(
        tar_path, manifest_path, build_record
    )


def test_运行时bundle八闸正控通过_函数与CLI同读数(tmp_path: Path) -> None:
    tar_path, manifest_path, lock_sha256 = _build_synthetic_runtime_bundle(tmp_path)
    assert lock_sha256 is not None
    record_path = tmp_path / "build-desktop-record.txt"
    record_path.write_text(
        f"随包运行时 tar: {RUNTIME_ARCHIVE_NAME}\n"
        f"environment.lock.json sha256: {lock_sha256}\n",
        encoding="utf-8",
    )

    report = _run_runtime_verifier(tar_path, manifest_path, record_path)
    assert report.ok, "\n".join(report.failures)
    assert report.lock_sha256 == lock_sha256
    assert len(report.checks) == 9, report.checks  # 八闸 + build record

    result = subprocess.run(
        [
            sys.executable,
            str(RUNTIME_VERIFIER_SCRIPT),
            "--archive",
            str(tar_path),
            "--manifest",
            str(manifest_path),
            "--build-record",
            str(record_path),
        ],
        capture_output=True,
    )
    output = _combined_output(result)
    assert result.returncode == 0, output
    assert "八闸通过" in output, output
    assert lock_sha256 in output, output


def test_闸一_wheels残留cu126必红(tmp_path: Path) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=(
            "numpy-2.0.0+cu126-cp312-cp312-win_amd64.whl",
        ),
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("①" in failure and "cu126" in failure for failure in report.failures), (
        report.failures
    )


def test_闸二_torchvision不是cu130必红(tmp_path: Path) -> None:
    """不删件、只把 torchvision 换成 cu128：闸一不看 cu128，必须由闸二自己咬住。"""
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=(
            "torchvision-0.29.0+cu128-cp312-cp312-win_amd64.whl",
        ),
        omitted_wheel_names=(
            "torchvision-0.29.0+cu130-cp312-cp312-win_amd64.whl",
        ),
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("②" in failure and "torchvision" in failure for failure in report.failures), (
        report.failures
    )


@pytest.mark.parametrize(
    ("label", "kwargs"),
    [
        ("缺torchvision", {"omitted_wheel_names": (
            "torchvision-0.29.0+cu130-cp312-cp312-win_amd64.whl",
        )}),
        ("torch重复", {"extra_wheel_names": (
            "torch-2.14.1+cu130-cp312-cp312-win_amd64.whl",
        )}),
    ],
)
def test_闸二_torch三件必须各恰一份(tmp_path: Path, label: str, kwargs: Any) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(tmp_path, **kwargs)

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok, label
    assert any("②" in failure for failure in report.failures), report.failures


@pytest.mark.parametrize(
    "bundle_overrides",
    [
        {"torch": "2.14.0+cu126"},
        {"comfyKitchenVersion": "0.2.31"},
    ],
)
def test_闸三_bundlejson与wheel实读不一致必红(
    tmp_path: Path, bundle_overrides: dict[str, Any]
) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, bundle_overrides=bundle_overrides
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("③" in failure for failure in report.failures), report.failures


def _rename_target_key(manifest: dict[str, Any]) -> None:
    targets = manifest["targets"]
    targets["win32-x64-nvidia-cuda12"] = targets.pop(RUNTIME_TARGET)


@pytest.mark.parametrize(
    ("label", "mutator"),
    [
        ("target键与bundle.target不一致", lambda m: m["targets"][RUNTIME_TARGET][
            "bundle"
        ].__setitem__("target", "win32-x64-nvidia-cuda12")),
        ("file与实际tar名不一致", lambda m: m["targets"][RUNTIME_TARGET][
            "bundle"
        ].__setitem__("file", "other.tar.gz")),
        ("urls未指向file", lambda m: m["targets"][RUNTIME_TARGET]["bundle"][
            "urls"
        ].__setitem__("domestic", "https://cdn.example.test/other.tar.gz")),
        ("buildId与bundlejson不一致", lambda m: m["targets"][RUNTIME_TARGET][
            "bundle"
        ].__setitem__("buildId", "different-build")),
        ("manifest缺tar描述的target", _rename_target_key),
    ],
)
def test_闸四_manifest四名不一致必红(
    tmp_path: Path, label: str, mutator: Any
) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, manifest_mutator=mutator
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok, label
    assert any("④" in failure for failure in report.failures), report.failures


def _mutate_lock_sha(lock: dict[str, Any]) -> None:
    for entry in lock["wheels"]:
        if entry["file"].startswith("torchsde-"):
            entry["sha256"] = "0" * 64
            return
    raise AssertionError("合成 lock 里没有 torchsde")


def _mutate_lock_size(lock: dict[str, Any]) -> None:
    for entry in lock["wheels"]:
        if entry["file"].startswith("torchsde-"):
            entry["sizeBytes"] = int(entry["sizeBytes"]) + 1
            return
    raise AssertionError("合成 lock 里没有 torchsde")


def _drop_lock_entry(lock: dict[str, Any]) -> None:
    lock["wheels"] = [
        entry for entry in lock["wheels"] if not entry["file"].startswith("torchsde-")
    ]


def _append_lock_entry(lock: dict[str, Any]) -> None:
    lock["wheels"].append(
        {
            "file": "ghost-1.0.0-py3-none-any.whl",
            "package": "ghost",
            "version": "1.0.0",
            "variant": "",
            "sizeBytes": 1,
            "sha256": "1" * 64,
        }
    )


@pytest.mark.parametrize(
    ("label", "lock_mutator"),
    [
        ("sha不一致", _mutate_lock_sha),
        ("size不一致", _mutate_lock_size),
        ("tar有wheel未写进lock", _drop_lock_entry),
        ("lock列了tar里没有的wheel", _append_lock_entry),
    ],
)
def test_闸五_lock与wheels逐项不一致必红(
    tmp_path: Path, label: str, lock_mutator: Any
) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, lock_mutator=lock_mutator
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok, label
    assert any("⑤" in failure for failure in report.failures), report.failures


def test_闸六_manifest仍带wheelOverrides必红(tmp_path: Path) -> None:
    def add_wheel_overrides(manifest: dict[str, Any]) -> None:
        manifest["targets"][RUNTIME_TARGET]["bundle"]["wheelOverrides"] = []

    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, manifest_mutator=add_wheel_overrides
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("⑥" in failure for failure in report.failures), report.failures


def test_闸七_launchArgs为空必红(tmp_path: Path) -> None:
    """0.3.8 出厂清单两 target launchArgs 为空：24G 卡没吃到固定 flags。"""

    def empty_launch_args(manifest: dict[str, Any]) -> None:
        manifest["targets"][RUNTIME_TARGET]["bundle"]["launchArgs"] = []

    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, manifest_mutator=empty_launch_args
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("⑦" in failure for failure in report.failures), report.failures


@pytest.mark.parametrize("missing_flag", verify_runtime_bundle.REQUIRED_LAUNCH_ARGS)
def test_闸七_launchArgs缺固定flag必红(
    tmp_path: Path, missing_flag: str
) -> None:
    def drop_flag(manifest: dict[str, Any]) -> None:
        bundle = manifest["targets"][RUNTIME_TARGET]["bundle"]
        bundle["launchArgs"] = [
            argument
            for argument in bundle["launchArgs"]
            if argument != missing_flag
        ]

    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, manifest_mutator=drop_flag
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any(
        "⑦" in failure and missing_flag in failure for failure in report.failures
    ), report.failures


def test_闸七_launchArgs不是字符串数组必红(tmp_path: Path) -> None:
    def wrong_type(manifest: dict[str, Any]) -> None:
        manifest["targets"][RUNTIME_TARGET]["bundle"]["launchArgs"] = (
            "--disable-pinned-memory"
        )

    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, manifest_mutator=wrong_type
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("⑦" in failure for failure in report.failures), report.failures


def test_lock缺失必红(tmp_path: Path) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, include_lock=False
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("lock 缺失" in failure for failure in report.failures), report.failures
    assert report.lock_sha256 is None


def test_build_record的lock_sha不一致或缺行必红(tmp_path: Path) -> None:
    tar_path, manifest_path, lock_sha256 = _build_synthetic_runtime_bundle(tmp_path)
    assert lock_sha256 is not None

    mismatched = tmp_path / "record-mismatch.txt"
    mismatched.write_text(
        f"environment.lock.json sha256: {'0' * 64}\n", encoding="utf-8"
    )
    report = _run_runtime_verifier(tar_path, manifest_path, mismatched)
    assert not report.ok
    assert any("build record" in failure for failure in report.failures), (
        report.failures
    )

    missing_line = tmp_path / "record-missing.txt"
    missing_line.write_text("没有这一行\n", encoding="utf-8")
    report = _run_runtime_verifier(tar_path, manifest_path, missing_line)
    assert not report.ok
    assert any("未记录" in failure for failure in report.failures), report.failures


def test_构建脚本无cu126默认_缺必填参数报错() -> None:
    """加固：不得保留 cu126 旧默认；--target/--torch-version 等缺参必须报错。"""
    script_text = BUILDER_SCRIPT.read_text(encoding="utf-8")
    assert "cu126" not in script_text.lower(), "构建脚本残留 cu126 默认/字样"

    result = subprocess.run(
        [sys.executable, str(BUILDER_SCRIPT)], capture_output=True
    )
    output = _combined_output(result)
    assert result.returncode != 0, output
    for required in (
        "--comfyui-dir",
        "--wheels-dir",
        "--out-dir",
        "--target",
        "--torch-version",
        "--kitchen-version",
        "--file-name",
    ):
        assert required in output, f"缺参报错没点名 {required}：\n{output}"
    assert "required" in output.lower(), output


def test_构建脚本launchArgs固定两项_缺一报错() -> None:
    """构建侧自守：固定 flags 打底；任何缺项的清单组合在落盘前就报错。"""
    required = list(verify_runtime_bundle.REQUIRED_LAUNCH_ARGS)
    assert build_vendor_bundle.compose_launch_args([]) == required
    assert build_vendor_bundle.compose_launch_args(["--extra-flag"]) == (
        required + ["--extra-flag"]
    )
    with pytest.raises(build_vendor_bundle.BuildError):
        build_vendor_bundle.ensure_required_launch_args([])
    with pytest.raises(build_vendor_bundle.BuildError):
        build_vendor_bundle.ensure_required_launch_args(required[:1])


def test_构建脚本产出tar含lock并能过八闸(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "ComfyUI"
    comfyui_dir.mkdir()
    (comfyui_dir / "main.py").write_text("print('comfyui')\n", encoding="utf-8")
    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    for file_name in _good_wheel_names():
        (wheels_dir / file_name).write_bytes(_wheel_bytes(file_name))
    out_dir = tmp_path / "out"

    result = subprocess.run(
        [
            sys.executable,
            str(BUILDER_SCRIPT),
            "--comfyui-dir",
            str(comfyui_dir),
            "--wheels-dir",
            str(wheels_dir),
            "--out-dir",
            str(out_dir),
            "--target",
            RUNTIME_TARGET,
            "--version",
            "0.3.9",
            "--build-id",
            RUNTIME_BUILD_ID,
            "--torch-version",
            "2.14.0+cu130",
            "--kitchen-version",
            "0.2.39",
            "--file-name",
            RUNTIME_ARCHIVE_NAME,
        ],
        capture_output=True,
    )
    output = _combined_output(result)
    assert result.returncode == 0, output

    tar_path = out_dir / RUNTIME_ARCHIVE_NAME
    manifest_path = out_dir / "backend-bundle.json"
    assert tar_path.is_file() and manifest_path.is_file()
    with tarfile.open(tar_path, "r:gz") as archive:
        names = archive.getnames()
        assert RUNTIME_LOCK_MEMBER in names, names
        assert RUNTIME_BUNDLE_JSON_MEMBER in names, names
        lock_payload = json.loads(
            archive.extractfile(RUNTIME_LOCK_MEMBER).read().decode("utf-8")
        )
        bundle_payload = json.loads(
            archive.extractfile(RUNTIME_BUNDLE_JSON_MEMBER).read().decode("utf-8")
        )
    assert bundle_payload["target"] == RUNTIME_TARGET
    assert bundle_payload["torch"] == "2.14.0+cu130"
    assert bundle_payload["comfyuiVersion"] == "0.42.1"
    assert bundle_payload["comfyKitchenVersion"] == "0.2.39"
    manifest_payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    launch_args = manifest_payload["targets"][RUNTIME_TARGET]["bundle"]["launchArgs"]
    assert "--disable-pinned-memory" in launch_args
    assert "--fp16-intermediates" in launch_args
    lock_files = [entry["file"] for entry in lock_payload["wheels"]]
    assert lock_files == sorted(lock_files), "lock wheels 未按文件名稳定排序"

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert report.ok, "\n".join(report.failures)


def test_构建脚本拒绝cu126源wheel(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "ComfyUI"
    comfyui_dir.mkdir()
    (comfyui_dir / "main.py").write_text("print('comfyui')\n", encoding="utf-8")
    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    for file_name in _good_wheel_names():
        (wheels_dir / file_name).write_bytes(_wheel_bytes(file_name))
    (wheels_dir / "numpy-2.0.0+cu126-cp312-cp312-win_amd64.whl").write_bytes(
        _wheel_bytes("numpy-2.0.0+cu126-cp312-cp312-win_amd64.whl")
    )

    result = subprocess.run(
        [
            sys.executable,
            str(BUILDER_SCRIPT),
            "--comfyui-dir",
            str(comfyui_dir),
            "--wheels-dir",
            str(wheels_dir),
            "--out-dir",
            str(tmp_path / "out"),
            "--target",
            RUNTIME_TARGET,
            "--version",
            "0.3.9",
            "--build-id",
            RUNTIME_BUILD_ID,
            "--torch-version",
            "2.14.0+cu130",
            "--kitchen-version",
            "0.2.39",
            "--file-name",
            RUNTIME_ARCHIVE_NAME,
        ],
        capture_output=True,
    )
    output = _combined_output(result)
    assert result.returncode != 0, output
    assert "cu126" in output, output
    assert not (tmp_path / "out" / RUNTIME_ARCHIVE_NAME).exists(), "坏输入仍产出了 tar"


# ---------------------------------------------------------------- ⑦c 构建期接线
#
# build_desktop.ps1 必须在 vpk 前真调用 verify_runtime_bundle.py；这些用例走
# 完整合成树（-SkipVpk），断言「接线存在」与「红时中止并点名」两件事。

def test_构建期verifier与H3补丁闸_正常清单与合成tar放行(tmp_path: Path) -> None:
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode == 0, output
    assert "⑦c 运行时八闸" in output, f"没有走到 ⑦c 接线步骤；输出：\n{output}"
    assert "runtime bundle 八闸通过" in output, f"没有八闸放行读数；输出：\n{output}"
    assert "⑦d H3 内存补丁闸" in output, f"没有走到 ⑦d 接线步骤；输出：\n{output}"
    assert "[h3-archive] 已符合" in output, f"没有 ⑦d 放行读数；输出：\n{output}"
    assert "memory_usage_factor = 1.0" in output, output
    record = (tmp_path / "dist" / "build-desktop-record.txt").read_text(encoding="utf-8")
    assert "environment.lock.json sha256" in record, record


def test_构建期verifier_launchArgs为空时中止并点名(tmp_path: Path) -> None:
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    manifest_path = bundle_dir / "backend-bundle.json"
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    for entry in payload["targets"].values():
        if isinstance(entry.get("bundle"), dict):
            entry["bundle"]["launchArgs"] = []
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"launchArgs 为空仍构建成功；输出：\n{output}"
    assert "运行时八闸失败" in output, f"没有点名八闸失败；输出：\n{output}"
    assert "launchArgs 为空" in output, f"没有点名 launchArgs；输出：\n{output}"
    assert "⑦" in output, f"没有点名闸 ⑦；输出：\n{output}"


def test_构建期verifier_非cu130时中止并点名(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-bad-cu"
    bad_tar, _, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=(
            "torchvision-0.29.0+cu128-cp312-cp312-win_amd64.whl",
        ),
        omitted_wheel_names=(
            "torchvision-0.29.0+cu130-cp312-cp312-win_amd64.whl",
        ),
    )
    _write_runtime_bundle_source(
        bundle_dir,
        bad_tar,
        tar_bytes=bad_tar.read_bytes(),
        build_id=RUNTIME_BUILD_ID,
    )

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=bad_tar
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"非 cu130 tar 仍构建成功；输出：\n{output}"
    assert "运行时八闸失败" in output, output
    assert "不是 +cu130" in output, f"没有点名 cu 变体；输出：\n{output}"
    assert "torchvision" in output, output


def test_构建期verifier_无tar时仍执行manifest闸并显式SKIP(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-cdn"
    archive_path = tmp_path / "comfyui-backend-cdn.tar.gz"
    _write_runtime_bundle_source(
        bundle_dir,
        archive_path,
        tar_bytes=b"cdn-placeholder",
        build_id=RUNTIME_BUILD_ID,
    )

    result = _run_build_desktop(tmp_path, project_root, bundle_dir)
    output = _combined_output(result)

    # 既有「组装后必须带 tar」硬闸仍拒出包；但 verifier 的 manifest 闸必须先跑过
    # 并打印 SKIP ——「无 tar」不等于「静默跳过」。
    assert result.returncode != 0, f"无 tar 仍出包；输出：\n{output}"
    assert "⑦c 运行时八闸" in output, output
    assert "manifest 闸通过" in output, f"没有 manifest 闸放行读数；输出：\n{output}"
    assert "SKIP" in output, f"没有显式 SKIP 行；输出：\n{output}"
    assert "SKIP ⑦d" in output, f"没有 ⑦d 的显式 SKIP；输出：\n{output}"
    assert output.index("SKIP ⑦d") < output.index("随包运行时 tar 缺失"), (
        "⑦d SKIP 必须出现在无 tar 硬闸之前（不许静默跳过）"
    )
    assert "随包运行时 tar 缺失" in output, output


def test_构建期H3补丁闸_0_114时中止并点名(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-h3-0114"
    bad_tar, _, _ = _build_synthetic_runtime_bundle(
        tmp_path, supported_models_factor="0.114"
    )
    _write_runtime_bundle_source(
        bundle_dir,
        bad_tar,
        tar_bytes=bad_tar.read_bytes(),
        build_id=RUNTIME_BUILD_ID,
    )

    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=bad_tar
    )
    output = _combined_output(result)

    assert result.returncode != 0, f"H3 因子 0.114 仍构建成功；输出：\n{output}"
    assert "⑦d" in output, output
    assert "H3 内存补丁闸失败" in output, f"没有点名 ⑦d 失败；输出：\n{output}"
    assert "0.114" in output, f"没有点名实际因子 0.114；输出：\n{output}"


def test_无archive时只跑manifest闸并显式SKIP(tmp_path: Path) -> None:
    _, manifest_path, _ = _build_synthetic_runtime_bundle(tmp_path)

    report = verify_runtime_bundle.verify_runtime_bundle(None, manifest_path)
    assert report.ok, report.failures
    assert len(report.checks) == 3, report.checks  # ④⑥⑦
    assert len(report.skipped) == 5, report.skipped  # ①②③⑤＋build record
    assert report.lock_sha256 is None

    result = subprocess.run(
        [sys.executable, str(RUNTIME_VERIFIER_SCRIPT), "--manifest", str(manifest_path)],
        capture_output=True,
    )
    output = _combined_output(result)
    assert result.returncode == 0, output
    assert "SKIP" in output, output
    assert "manifest 闸通过" in output, output


def test_无archive时launchArgs为空必红(tmp_path: Path) -> None:
    def empty_launch_args(manifest: dict[str, Any]) -> None:
        manifest["targets"][RUNTIME_TARGET]["bundle"]["launchArgs"] = []

    _, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path, manifest_mutator=empty_launch_args
    )

    report = verify_runtime_bundle.verify_runtime_bundle(None, manifest_path)
    assert not report.ok
    assert any("⑦" in failure for failure in report.failures), report.failures


# ---------------------------------------------------------------- 源清单启动参数

def test_源清单所有target不带enable_manager启动参数() -> None:
    """P-249：源清单的任何 target 都不许带 `--enable-manager`。

    Why 钉在源清单而不是 pack 里的副本：pack 里的清单只是源清单的字节拷贝，
    源头改回来（或下一次回填时照旧骨架改）会让所有已出的包复现同一故障。
    Why 这枚 flag 是阻断项：ComfyUI 0.42.1 把 ComfyUI-Manager 当核心 pip 包，
    带它时核心启动期 import Manager → `git_compat.py` 在导入期探测 git/pygit2；
    干净机无 git 且 pygit2 未安装 → 后端启动即 `Bad git executable`。
    本产品的 14 条工作流不使用 Manager，因此这枚 flag 只有代价、没有收益。
    """
    assert SOURCE_MANIFEST_PATH.is_file(), f"源清单不存在：{SOURCE_MANIFEST_PATH}"
    payload = json.loads(SOURCE_MANIFEST_PATH.read_text(encoding="utf-8"))
    targets = payload.get("targets")
    assert isinstance(targets, dict) and targets, (
        f"源清单缺 targets 或为空：{SOURCE_MANIFEST_PATH}"
    )

    violations: list[str] = []
    for target_name, entry in targets.items():
        bundle = entry.get("bundle") or {}
        launch_args = bundle.get("launchArgs", [])
        assert isinstance(launch_args, list), (
            f"{target_name} 的 launchArgs 必须是字符串数组，实际：{launch_args!r}"
        )
        if FORBIDDEN_LAUNCH_ARG in launch_args:
            violations.append(f"{target_name} → {launch_args!r}")

    assert not violations, (
        f"源清单仍带 {FORBIDDEN_LAUNCH_ARG}（干净机无 git 会启动即失败）：\n"
        + "\n".join(violations)
    )


# ---------------------------------------------------------------- B2 闸⑧：加速件


def test_闸八_加速件win_amd64_cp312放行(tmp_path: Path) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=(
            "block_sparse_attn-0.1.0+cu130-cp312-cp312-win_amd64.whl",
        ),
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert report.ok, "\n".join(report.failures)
    assert any("⑧" in check for check in report.checks), report.checks


def test_闸八_加速件linux平台必红(tmp_path: Path) -> None:
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=(
            "block_sparse_attn-0.1.0+cu130-cp312-cp312-linux_x86_64.whl",
        ),
    )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("⑧" in failure and "win_amd64" in failure for failure in report.failures), (
        report.failures
    )


def test_闸八_有加速清单但无加速件必红(tmp_path: Path) -> None:
    """build_desktop 的就位判据：清单在、wheel 不在 ⇒ 不许出包。"""
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(tmp_path)
    # 往合成 tar 里补 acceleration-requirements.txt（无对应 wheel）。
    with tarfile.open(tar_path, "r:gz") as source:
        members = {m.name: source.extractfile(m).read() for m in source.getmembers() if m.isfile()}
    with tarfile.open(tar_path, "w:gz") as archive:
        for name, payload in members.items():
            _add_tar_bytes(archive, name, payload)
        _add_tar_bytes(
            archive,
            f"{RUNTIME_WHEELS_MEMBER_DIR}/acceleration-requirements.txt",
            b"block-sparse-attn==0.0.0\n",
        )

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("⑧" in failure and "没有任何加速件" in failure for failure in report.failures), (
        report.failures
    )


def test_闸八_no_elf成员拒so与so点版本() -> None:
    """K3 牙：`.so` 与 `.so.1` 都必须被 `check_no_elf_members` 咬住。"""
    problems = verify_runtime_bundle.check_no_elf_members(
        ["comfyui-backend/lib/libfoo.so", "comfyui-backend/lib/libbar.so.1"]
    )
    assert len(problems) == 2, problems
    assert any("libfoo.so" in problem for problem in problems), problems
    assert any("libbar.so.1" in problem for problem in problems), problems


def test_闸八_合成tar含so成员时verifier必红(tmp_path: Path) -> None:
    """K3b 接线牙：必须有用例走 verifier 的 `+ check_no_elf_members` 那一行。"""
    tar_path, manifest_path, _ = _build_synthetic_runtime_bundle(tmp_path)
    with tarfile.open(tar_path, "r:gz") as source:
        members = {
            member.name: source.extractfile(member).read()
            for member in source.getmembers()
            if member.isfile()
        }
    with tarfile.open(tar_path, "w:gz") as archive:
        for name, payload in members.items():
            _add_tar_bytes(archive, name, payload)
        _add_tar_bytes(archive, "comfyui-backend/x.so", b"\x7fELF")

    report = _run_runtime_verifier(tar_path, manifest_path)
    assert not report.ok
    assert any("⑧" in failure and ".so" in failure for failure in report.failures), (
        report.failures
    )


def test_构建脚本注入加速清单member且不进lock(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "ComfyUI"
    comfyui_dir.mkdir()
    (comfyui_dir / "main.py").write_text("print('comfyui')\n", encoding="utf-8")
    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    for file_name in _good_wheel_names():
        (wheels_dir / file_name).write_bytes(_wheel_bytes(file_name))
    requirements = tmp_path / "acceleration-requirements.txt"
    requirements.write_text("block_sparse_attn==0.0.2+cu130\n", encoding="utf-8")
    out_dir = tmp_path / "out"

    result = subprocess.run(
        [
            sys.executable,
            str(BUILDER_SCRIPT),
            "--comfyui-dir",
            str(comfyui_dir),
            "--wheels-dir",
            str(wheels_dir),
            "--out-dir",
            str(out_dir),
            "--target",
            RUNTIME_TARGET,
            "--version",
            "0.3.9",
            "--build-id",
            RUNTIME_BUILD_ID,
            "--torch-version",
            "2.14.0+cu130",
            "--kitchen-version",
            "0.2.39",
            "--file-name",
            RUNTIME_ARCHIVE_NAME,
            "--acceleration-requirements",
            str(requirements),
        ],
        capture_output=True,
    )
    output = _combined_output(result)
    assert result.returncode == 0, output
    tar_path = out_dir / RUNTIME_ARCHIVE_NAME
    member = f"{RUNTIME_WHEELS_MEMBER_DIR}/acceleration-requirements.txt"
    with tarfile.open(tar_path, "r:gz") as archive:
        assert member in archive.getnames()
        assert archive.extractfile(member).read() == requirements.read_bytes()
        lock_payload = json.loads(
            archive.extractfile(RUNTIME_LOCK_MEMBER).read().decode("utf-8")
        )
    assert [entry["file"] for entry in lock_payload["wheels"]] == sorted(
        entry["file"] for entry in lock_payload["wheels"]
    )
    assert not any(entry["file"].endswith(".txt") for entry in lock_payload["wheels"])
    assert len(lock_payload["wheels"]) == len(_good_wheel_names())
    assert json.loads(output)["wheelCount"] == len(_good_wheel_names()), output


def test_build_desktop未传加速清单时SKIP(tmp_path: Path) -> None:
    project_root, bundle_dir, archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir, runtime_bundle_archive=archive_path
    )
    output = _combined_output(result)
    assert result.returncode == 0, output
    assert "SKIP ⑦e" in output, output


def test_build_desktop传加速清单但无tar时SKIP(tmp_path: Path) -> None:
    project_root, bundle_dir, _archive_path = _prepare_build_with_runtime_bundle(tmp_path)
    requirements = tmp_path / "acceleration-requirements.txt"
    requirements.write_text("block_sparse_attn==0.0.2+cu130\n", encoding="utf-8")
    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        acceleration_requirements=requirements,
    )
    output = _combined_output(result)
    assert "SKIP ⑦e" in output, output
    # 无 tar 时 ⑦e 只能 SKIP；随后「组装后硬闸」会因清单声明的 tar 缺失中止，
    # 这是产品既有行为，不是 ⑦e 失败（exit 0 在此路径不可达）。
    assert result.returncode != 0, output
    assert "随包运行时 tar 缺失" in output, output


def test_构建脚本加速清单文件不存在时BuildError(tmp_path: Path) -> None:
    comfyui_dir = tmp_path / "ComfyUI"
    comfyui_dir.mkdir()
    (comfyui_dir / "main.py").write_text("print('comfyui')\n", encoding="utf-8")
    wheels_dir = tmp_path / "wheels"
    wheels_dir.mkdir()
    for file_name in _good_wheel_names():
        (wheels_dir / file_name).write_bytes(_wheel_bytes(file_name))

    result = subprocess.run(
        [
            sys.executable,
            str(BUILDER_SCRIPT),
            "--comfyui-dir", str(comfyui_dir),
            "--wheels-dir", str(wheels_dir),
            "--out-dir", str(tmp_path / "out"),
            "--target", RUNTIME_TARGET,
            "--version", "0.3.9",
            "--build-id", RUNTIME_BUILD_ID,
            "--torch-version", "2.14.0+cu130",
            "--kitchen-version", "0.2.39",
            "--file-name", RUNTIME_ARCHIVE_NAME,
            "--acceleration-requirements", str(tmp_path / "missing.txt"),
        ],
        capture_output=True,
    )
    output = _combined_output(result)
    assert result.returncode != 0, output
    assert "acceleration-requirements" in output, output


def _prepare_build_with_acceleration_requirements(
    tmp_path: Path,
    *,
    requirements_bytes: bytes = b"block_sparse_attn==0.0.2+cu130\n",
    include_member: bool = True,
    member_bytes: bytes | None = None,
) -> tuple[Path, Path, Path, Path]:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-source"
    archive_path, _, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=("sageattention-2.2.0+cu130-cp312-cp312-win_amd64.whl",),
    )
    requirements = tmp_path / "acceleration-requirements.txt"
    requirements.write_bytes(requirements_bytes)
    if include_member:
        with tarfile.open(archive_path, "r:gz") as source:
            members = {
                member.name: source.extractfile(member).read()
                for member in source.getmembers()
                if member.isfile()
            }
        with tarfile.open(archive_path, "w:gz") as archive:
            for name, payload in members.items():
                _add_tar_bytes(archive, name, payload)
            _add_tar_bytes(
                archive,
                f"{RUNTIME_WHEELS_MEMBER_DIR}/acceleration-requirements.txt",
                requirements_bytes if member_bytes is None else member_bytes,
            )
    _write_runtime_bundle_source(
        bundle_dir, archive_path, tar_bytes=archive_path.read_bytes(), build_id=RUNTIME_BUILD_ID
    )
    return project_root, bundle_dir, archive_path, requirements


def test_build_desktop加速清单member缺失时失败(tmp_path: Path) -> None:
    project_root, bundle_dir, archive_path, requirements = (
        _prepare_build_with_acceleration_requirements(tmp_path, include_member=False)
    )
    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir,
        runtime_bundle_archive=archive_path,
        acceleration_requirements=requirements,
    )
    output = _combined_output(result)
    assert result.returncode != 0, output
    assert "⑦e" in output, output
    assert ("KeyError" in output) or ("就位校验失败" in output), output


def test_build_desktop加速清单字节不符时失败(tmp_path: Path) -> None:
    project_root, bundle_dir, archive_path, requirements = (
        _prepare_build_with_acceleration_requirements(
            tmp_path, member_bytes=b"different\n"
        )
    )
    result = _run_build_desktop(
        tmp_path, project_root, bundle_dir,
        runtime_bundle_archive=archive_path,
        acceleration_requirements=requirements,
    )
    output = _combined_output(result)
    assert result.returncode != 0, output
    assert "⑦e" in output and "就位校验失败" in output, output


def test_build_desktop加速清单就位与record(tmp_path: Path) -> None:
    project_root = _prepare_synthetic_project(tmp_path)
    bundle_dir = tmp_path / "runtime-bundle-source"
    archive_path, _, _ = _build_synthetic_runtime_bundle(
        tmp_path,
        extra_wheel_names=(
            "sageattention-2.2.0+cu130-cp312-cp312-win_amd64.whl",
        ),
    )
    requirements = tmp_path / "acceleration-requirements.txt"
    requirements.write_text("block_sparse_attn==0.0.2+cu130\n", encoding="utf-8")
    with tarfile.open(archive_path, "r:gz") as source:
        members = {
            member.name: source.extractfile(member).read()
            for member in source.getmembers()
            if member.isfile()
        }
    with tarfile.open(archive_path, "w:gz") as archive:
        for name, payload in members.items():
            _add_tar_bytes(archive, name, payload)
        _add_tar_bytes(
            archive,
            f"{RUNTIME_WHEELS_MEMBER_DIR}/acceleration-requirements.txt",
            requirements.read_bytes(),
        )
    _write_runtime_bundle_source(
        bundle_dir, archive_path, tar_bytes=archive_path.read_bytes(), build_id=RUNTIME_BUILD_ID
    )

    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        runtime_bundle_archive=archive_path,
        acceleration_requirements=requirements,
    )
    output = _combined_output(result)
    assert result.returncode == 0, output
    assert "⑦e 加速件 requirements 就位" in output, output
    record = (tmp_path / "dist" / "build-desktop-record.txt").read_text(encoding="utf-8")
    assert hashlib.sha256(requirements.read_bytes()).hexdigest() in record, record


def test_record加速件块在lock块外_静态结构() -> None:
    """record 块必须在 `if ($RuntimeLockShaMatch.Success)` 之外。"""
    text = BUILD_SCRIPT.read_text(encoding="utf-8")
    lock_start = text.index("if ($RuntimeLockShaMatch.Success) {")
    lock_end = text.index("\n}\n", lock_start)
    accel_record = text.index('$Record.Add("加速件 requirements:')
    assert accel_record > lock_end, "加速件 record 被嵌在 lock 块内"


def test_build_desktop加速清单同长度异字节时失败(tmp_path: Path) -> None:
    """咬 sha 而非长度：member 与 requirements 同为 31B，仅 cu130→cu131 一字节不同。"""
    requirements_bytes = b"block_sparse_attn==0.0.2+cu130\n"
    member_bytes = requirements_bytes.replace(b"cu130", b"cu131")
    assert len(member_bytes) == len(requirements_bytes)
    assert member_bytes != requirements_bytes

    project_root, bundle_dir, archive_path, requirements = (
        _prepare_build_with_acceleration_requirements(
            tmp_path,
            requirements_bytes=requirements_bytes,
            member_bytes=member_bytes,
        )
    )
    result = _run_build_desktop(
        tmp_path,
        project_root,
        bundle_dir,
        runtime_bundle_archive=archive_path,
        acceleration_requirements=requirements,
    )
    output = _combined_output(result)
    assert result.returncode != 0, output
    assert "⑦e" in output, output
    assert "就位校验失败" in output, output

#!/usr/bin/env python3
"""导出树合规门禁扫描（六方向，口径写死＝证据化）。

用法：
    python scripts/compliance_scan.py <导出树根>        # 退出码 0 = 干净；1 = 有未豁免命中
    python scripts/compliance_scan.py . --summary      # 只打方向汇总（仍逐条打印）

扫描口径：
- 扫导出树全部文本文件（跳过扩展名 .ico/.png/.jpg/.jpeg/.gif/.zip/.exe/.pyc/.woff/.woff2；
  目录按 SKIP_DIR_NAMES 整棵跳过：.git/node_modules/.venv/.venv312/dist/__pycache__/
  .pytest_cache，相对路径任一段命中即跳过——CI 在导出树 `npm ci` 后仍只扫产品文本），
  逐行匹配，命中打印 `文件:行:方向:片段`。
- 六方向 D1–D6 的定义见下方 PATTERNS（每条写死，不读外部配置）。
- 豁免表写死在 EXEMPT_RULES（逐条带理由）；命中行须与对应白名单正则匹配才豁免。

豁免表（写死，带理由）：
  ① `License-Expression` 于 THIRD_PARTY_NOTICES.md —— SPDX 法律事实行，不是壳名引用（D5）。
  ⑤ `.gitignore` 文件里的 D3 命中行：忽略条目是 ignore 数据（如 `temp/`、`workers/`），
     不是对内部文档目录的引用，按行豁免（D3）。
  ⑥ 依赖镜像语境（D4 `镜像`）：`electron-mirror`/`npmmirror`/「npm|registry|官方|国内|规范|依赖…镜像」
     「镜像源/站/地址」——包管理镜像源，不是照搬原产品义。窄 regex，见 MIRROR_CONTEXT。
  ⑦ 资产/节点复制语义（D4 `克隆`）：`cloneOf`/`is_clone_node`/`clone node`/「克隆…节点|资产|素材」——
     产品自身的节点/资产复制，不是仿制义。窄 regex，见 ASSET_CLONE_CONTEXT。
  ⑧ 声音克隆语境（D4 `克隆`）：「音色|声音|语音|voice|tts|asr … 克隆」或「克隆 … 样本|音频|音色|声音|voice」——
     声音克隆产品语义。窄 regex，见 VOICE_CLONE_CONTEXT。
  ⑨ 声音模块产品串（D4 `克隆`）：文件相对路径匹配 `(web/src/)?voice/` 或 `(src/canvas/)?(voice|tts|asr)`——
     声音克隆产品功能词；相对匹配使子树扫描（root=web/src、root=src/canvas）与整树同判。
     按 token 豁免，同一行的其它主词（原版/照搬/镜像等）照报；理由打印含路径。
     路径判据见 VOICE_MODULE_PATH。
  ⑩ 安装布局路径（D3 `workers/`）：命中 token 前紧邻 `resources/`（即 `resources/workers/`）——
     桌面打包安装布局目录，不是仓内 `workers/` 内部目录引用。`temp/workers/`、行首 `workers/`
     等不豁免（按 token × 命中位置判定）。
  ⑪ 遗留持久化备注格式（D4 `还原`）：同一行含「自动保存」——旧历史备注兼容的格式串，
     不是行为词/照搬义。按 token × 行豁免，同行其它主词照报。
  ⑫a 产品路径段内 `tools/`（D3）：命中 token 前紧邻 `/`（如 `src/mcp_server/tools/…`）——
     随导出的产品面路径，不是仓内工具目录引用；行首 `tools/`（前缀空）不豁免。
  ⑫b MCP 协议方法名（D3）：`tools/` 起头的完整 token 为 `tools/list` / `tools/call`（带词界）——
     JSON-RPC 契约方法名，不是目录引用；`tools/check_xyz.py` 等仍照报。
  ★ `还原` / `原版` / `照搬` / `移植` 等主词**不设词级豁免**（例外仅⑪的「还原」×「自动保存」行；其余照报）。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Windows 控制台/管道默认可能是 GBK；统一按 UTF-8 输出，避免命中片段里的 ⇒ 之类字符炸掉扫描。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

SKIP_EXTENSIONS = {
    ".ico", ".png", ".jpg", ".jpeg", ".gif", ".zip", ".exe", ".pyc", ".woff", ".woff2",
}

#: 目录级跳过（A-6 批）：相对路径任一段命中即整棵跳过。node_modules/.venv*/dist/
#: __pycache__/.pytest_cache 是依赖与构建产物——CI 在导出树里 `npm ci` 之后，
#: 第三方包（Express/mirror 等词）不得进入读数；`.git` 沿用旧行为。
SKIP_DIR_NAMES = {
    ".git",
    "node_modules",
    ".venv",
    ".venv312",
    "dist",
    "__pycache__",
    ".pytest_cache",
}

#: D1 词表用拼接构造：门禁规则表自身的文本不得出现品牌三词（新名/旧中文名/旧代称），
#: 这样对导出树做品牌 grep 时，读数只剩产品代码里的真实残留。
_D1_BRAND = "Flow" + "Smith"
_D1_LEGACY_DIR = "流" + "坊"
_D1_OLD_GEN = "旧" + "一代"

#: A-6 批新增宿主族（同样用拼接构造，规则表不落字面）：
#: - `minimax-canvas`：上游宿主应用/旧产品名；`(?i:)` 内联不区分大小写——品牌串写成
#:   `MiniMax-Canvas` 也算痕迹；
#: - `\bHUB_`：宿主侧大写常量/环境变量命名空间（如 HUB_MEMORY_DIR / HUB_TOOL_PREFIX2），
#:   属宿主痕迹（D1）；词界＋大写限定，产品自身的小写 `hub_`（语音 id / hub_root）不误伤。
_D1_HOST_APP = "minimax" + "-canvas"
_D1_HOST_CONST = r"\bHUB_"

#: 方向 → (标签, 编译后的正则)。方向顺序即输出顺序。
PATTERNS: dict[str, tuple[str, re.Pattern[str]]] = {
    "D1": (
        "品牌痕迹",
        re.compile(
            "|".join(
                (
                    _D1_BRAND,
                    _D1_LEGACY_DIR,
                    _D1_OLD_GEN,
                    f"(?i:{_D1_HOST_APP})",
                    _D1_HOST_CONST,
                )
            )
        ),
    ),
    "D2": (
        "原版产物/坐标",
        re.compile(
            r"parity_support|run_js_cases|original_bundle|original_descriptions"
            r"|transcribe_descriptions|test_original_mirror|ours_[a-z_]+"
            r"|\b[BGMH]:[\\/]"
        ),
    ),
    "D3": (
        "内部目录引用",
        # 词界口径（2026-12-10 校准）：左侧不许是字母/数字/@/_/./-，消灭
        # `@csstools/`、`css-tools/` 这类包名假阳性（同族见 D5 的 Express 词界）。
        re.compile(
            r"(?<![A-Za-z0-9@_.-])docs/(design|prd|plans|research|testing|references)"
            r"|(?<![A-Za-z0-9@_.-])temp/"
            r"|(?<![A-Za-z0-9@_.-])diagrams/"
            r"|(?<![A-Za-z0-9@_.-])tools/"
            r"|code review"
            r"|design-system"
            r"|(?<![A-Za-z0-9@_.-])workers/"
            r"|\.agents"
            r"|\.hub-dev"
            # A-6 批新增：`.hub-c`（宿主数据/运行时目录，与 `.hub-dev` 同族）与
            # `bundled-plugins`（宿主内置插件目录）——宿主侧内部路径名，不是本仓目录。
            r"|\.hub-c"
            r"|bundled-plugins"
        ),
    ),
    "D4": (
        "违禁词",
        # A-6 批新增（逆向对照口径词，进 OSS 即泄露内部工作痕迹）：
        # - `从 JS(?![A-Za-z])`：负向先行只放行「从 JS」后面不是 ASCII 字母的形态
        #   （`从 JS 侧`/`从 JS侧`/`从 JS的` 命中；`从 JSON`/`从 JSX`/`从 JSON.parse` 不命中）；
        # - `同名复用` 本身是产品标签的合法语义（web/src/tags 与 web/e2e 现有 11 行），故只禁宿主语境
        #   （审计词形「同名复用（宿主）」）：`同名复用…宿主` 或 `宿主…同名复用`（≤8 字）才报。
        re.compile(
            r"旧版|旧实现|参考实现|老版|原实现|旧产品|镜像|仿制|照搬|克隆|参考面"
            r"|既有形态|参考产品|上游实现|对标软件|外部实现|它实现|原版|复刻|移植"
            r"|还原|模仿|照抄|仿造"
            r"|JS 侧|JS 语义|JS 版|从 JS(?![A-Za-z])|语义迁移|逐列对齐|逐格对齐"
            r"|装机盘|实际形状|对拍|预言机"
            r"|同名复用[^。\n]{0,8}宿主|宿主[^。\n]{0,8}同名复用"
        ),
    ),
    "D5": (
        "壳名与 js_ 旧名",
        # Express 词界（2026-12-10 校准）：`ComfyMathExpression` / `License-Expression`
        # 这类复合词不是壳名引用；Nest 已是 `\bNest\b` 词界。
        # ExpressAdapter（2026-12-10 定稿）：显式单列——它是真实壳名引用（Nest 的
        # Express 适配器），不许被上面的词界静默。
        re.compile(
            r"\bNest\b|(?<![A-Za-z])Express(?![A-Za-z])|ExpressAdapter"
            r"|multer|busboy|body-parser|class-validator"
            r"|js_trim|js_object_keys|js_truthy|js_is_integer|js_path_extname"
            r"|js_number_to_text|_NestHttpException|_is_js_error"
            # 退役名族（W2-B5）：旧 dto_gate 模块退役 → 现 server/dto_whitelist.py
            # （路径/点分两形态；边界与退役名闸 check_retired_names 同口径的 ASCII lookaround）。
            r"|(?<![A-Za-z0-9_])server/dto_gate\.py(?![A-Za-z0-9_])"
            r"|(?<![A-Za-z0-9_])server\.dto_gate(?![A-Za-z0-9_])"
            # 退役名族（B3）：旧 asset_center 的 dto 模块（dto.py）退役 → 现
            # asset_center/dto_validation.py（消息适配引擎在 asset_center/dto_adapter.py）。
            r"|(?<![A-Za-z0-9_])(?:canvas/)?asset_center/dto\.py(?![A-Za-z0-9_])"
            r"|(?<![A-Za-z0-9_])asset_center\.dto(?![A-Za-z0-9_])"
            # 退役名族（W2）：旧 js_text 模块退役 → 现 mcp_server/text_norm.py。
            r"|(?<![A-Za-z0-9_])js_text\.py(?![A-Za-z0-9_])"
        ),
    ),
    "D6": (
        "商业授权面",
        re.compile(
            r"license_service|web/src/license|licenseBroker|LicenseProvider"
            r"|licenseApi|/license/query"
        ),
    ),
}

#: 豁免⑥：依赖镜像语境（D4 `镜像`）。窄 regex：只认包管理镜像源/镜像站/镜像地址，
#: 不认「与官方镜像一致」这类对照语气（此类句若带主词仍由主扫照报）。
MIRROR_CONTEXT = re.compile(
    r"(?i)(electron[_-]?mirror|npmmirror"
    r"|(npm|registry|官方|国内|规范|依赖)[^。\n]{0,8}镜像"
    r"|镜像[^。\n]{0,8}(源|站|地址))"
)

#: 豁免⑦：资产/节点复制产品语义（D4 `克隆`）。cloneOf / is_clone_node / clone node /
#: 「克隆…节点|资产|素材」。窄 regex，不认「克隆原版产品」这类仿制义。
ASSET_CLONE_CONTEXT = re.compile(
    r"(?i)cloneOf|is_clone_node|clone[_ -]?node"
    r"|(克隆|clone)[^。\n]{0,6}(节点|资产|素材|node|asset)"
)

#: 豁免⑧：声音克隆语境（D4 `克隆`）。窄 regex：音色/声音/语音/voice/tts/asr 与「克隆」
#: 相距 ≤12 字（双向）；英文不区分大小写。
VOICE_CLONE_CONTEXT = re.compile(
    r"(音色|声音|语音|voice|tts|asr)[^。\n]{0,12}克隆"
    r"|克隆[^。\n]{0,12}(样本|音频|音色|声音|voice)",
    re.IGNORECASE,
)

#: 豁免⑨：声音模块路径（相对匹配：子树扫描与整树同判）。`(web/src/)?voice/` 覆盖前端
#: 声音模块（root=web/src 时 rel 为 `voice/…`）；`(src/canvas/)?(voice|tts|asr)` 覆盖后端
#: 平铺的声音模块文件（root=src/canvas 时 rel 为 `tts_cloud_platform.py` 等）。
#: 只豁免该路径下的 `克隆` token；同一行的其它主词照报，理由打印含路径。
VOICE_MODULE_PATH = re.compile(
    r"(^|/)(web/src/)?voice/"
    r"|(^|/)(src/canvas/)?(voice|tts|asr)"
)

#: 豁免①：SPDX 法律事实文件的文件名。
LICENSE_EXPRESSION_FILE = "THIRD_PARTY_NOTICES.md"


def _is_mcp_tools_method(line: str, match_start: int) -> bool:
    """⑫b 判据：`tools/` 起头的完整词为 `tools/list` / `tools/call`（后续字符须是词界）。"""
    rest = line[match_start:]
    for method in ("tools/list", "tools/call"):
        if rest.startswith(method):
            after = rest[len(method) : len(method) + 1]
            if not after or not (after.isalnum() or after == "_"):
                return True
    return False


def is_exempt(
    direction: str, token: str, line: str, rel_path: str, match_start: int
) -> str | None:
    """返回豁免理由；None = 不豁免。豁免按「命中 token × 行」判定：
    同一行里的其它主词（原版/复刻/照搬/移植…）不会被本行豁免连带放过。
    `match_start` 是该 token 在本行的起始下标，供需要前缀语境的豁免（如⑩）判定。"""
    if direction == "D5" and token == "Express":
        if Path(rel_path).name == LICENSE_EXPRESSION_FILE and "License-Expression" in line:
            return "豁免①：THIRD_PARTY_NOTICES.md 的 License-Expression（法律事实行）"
    if direction == "D4" and token == "镜像" and MIRROR_CONTEXT.search(line):
        return "豁免⑥：依赖镜像语境（electron-mirror/npmmirror/镜像源）"
    if direction == "D4" and token == "克隆" and ASSET_CLONE_CONTEXT.search(line):
        return "豁免⑦：资产/节点复制语义（cloneOf/is_clone_node/克隆节点）"
    if direction == "D4" and token == "克隆" and VOICE_CLONE_CONTEXT.search(line):
        return "豁免⑧：声音克隆语境（音色/声音/tts…克隆）"
    if direction == "D4" and token == "克隆" and VOICE_MODULE_PATH.search(rel_path):
        return f"豁免⑨：声音模块产品串（{rel_path}）"
    if direction == "D3" and token == "workers/" and line[:match_start].endswith("resources/"):
        return "豁免⑩：安装布局 resources/workers/ 非仓内目录"
    if direction == "D4" and token == "还原" and "自动保存" in line:
        return "豁免⑪：遗留持久化备注格式（旧历史备注兼容）"
    if direction == "D3" and token == "tools/" and line[:match_start].endswith("/"):
        return "豁免⑫a：产品路径段内 tools/（src/mcp_server/tools/ 属随导出产品面，非仓内工具目录）"
    if direction == "D3" and token == "tools/" and _is_mcp_tools_method(line, match_start):
        return "豁免⑫b：MCP 协议方法名（JSON-RPC 契约）"
    if direction == "D3" and Path(rel_path).name == ".gitignore":
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return "豁免⑤：.gitignore 忽略条目（ignore 数据，不是文档目录引用）"
    return None


def iter_text_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIR_NAMES for part in rel_parts):
            continue
        if path.suffix.lower() in SKIP_EXTENSIONS:
            continue
        yield path


def scan(root: Path, summary_only: bool = False) -> int:
    hits: list[tuple[str, str, int, str, str]] = []  # (direction, rel, line_no, token, line)
    exempted: list[tuple[str, str, int, str]] = []
    file_count = 0

    for path in iter_text_files(root):
        rel = str(path.relative_to(root)).replace("\\", "/")
        # 门禁规则表自身不参与扫描：D1–D6 的模式串与豁免表含检测词，扫自己必然自命中
        # （self-reference）。判据按文件名死写＝`compliance_scan.py`，覆盖导出树内的
        # 副本 <root>/scripts/compliance_scan.py（按 __file__ 只护运行中的本体，护不到副本）。
        if path.name == "compliance_scan.py":
            print(f"[SKIP] {rel}：扫描器自身（规则/豁免表内含检测词，自扫无意义）")
            continue
        file_count += 1
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as error:
            print(f"[compliance] 读取失败（按空文件跳过）：{rel}: {error}", file=sys.stderr)
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            for direction, (_label, pattern) in PATTERNS.items():
                for match in pattern.finditer(line):
                    token = match.group(0)
                    reason = is_exempt(direction, token, line, rel, match.start())
                    record = (direction, rel, line_no, token, line.strip())
                    if reason is None:
                        hits.append(record)
                    else:
                        exempted.append((direction, rel, line_no, reason))

    print(f"[compliance] 扫描文本文件 {file_count} 个；根目录 {root}")
    if not summary_only:
        for direction, rel, line_no, _token, line in hits:
            snippet = line if len(line) <= 160 else line[:157] + "..."
            print(f"{rel}:{line_no}:{direction}:{snippet}")

    counts: dict[str, int] = {direction: 0 for direction in PATTERNS}
    for direction, *_rest in hits:
        counts[direction] += 1
    print("[compliance] 方向汇总：" + "  ".join(f"{d}={counts[d]}" for d in sorted(counts)))
    print(f"[compliance] 未豁免命中 {len(hits)} 条；已豁免 {len(exempted)} 条")
    if exempted and not summary_only:
        for direction, rel, line_no, reason in exempted:
            print(f"  [EXEMPT] {rel}:{line_no}:{direction}:{reason}")

    if hits:
        print("[compliance] FAIL：存在未豁免命中（exit 1）")
        return 1
    print("[compliance] PASS：0 命中（exit 0）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出树六方向合规门禁扫描")
    parser.add_argument("root", help="导出树根目录")
    parser.add_argument("--summary", action="store_true", help="只打方向汇总（不逐条列命中）")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"[compliance] 目录不存在：{root}", file=sys.stderr)
        return 2
    return scan(root, summary_only=args.summary)


if __name__ == "__main__":
    sys.exit(main())

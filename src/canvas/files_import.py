r"""把工作区**外**的文件带进来：`POST api/files/import-external` 与 `POST api/files/import-url`。

`FilesImportService` 的两个方法 + `files-import` 的
SSRF 门与目标派生。锚定族（anchor/propagate/track）不在此
（认领片与 M4 的活），本模块只含两条导入链。

## 两条链的组成

| 入口 | 组成 |
|---|---|
| `import_external` | 本地路径探测＋资产域入册 |
| `import_urls` | 逐 URL 下载＋入册 |
| `vet_url_for_ssrf` 族 | SSRF 门（`vet_url_for_ssrf` / `is_private_address` / `is_private_ipv4` / `is_private_ipv6`） |
| `derive_import_target` | 目标路径派生 |
| `download_timeout_ms` | 下载总超时（按文件类型） |

## 关键语义（按本模块契约，不另立）

- **import-external 逐条失败不炸批**：per-file 错误落 `errors[]`，200 照回。
  目录不支持（`Directories are not supported`）、非绝对路径（`Path must be absolute`）。
- **import-external 的 `type` 回执**：回执的 `type` = `AssetStore.inferType` =
  `MEDIA_EXTENSIONS2`，**不是** `detectFileType` 那张全表。
- **import-url 的 SSRF 门**：非 http(s) / 私网 / 回环 / 链路本地 / ULA 一律拒；
  每 URL 失败（DNS / HTTP / 超时）**绝不抛**，落 `errors[]`。
- **import-url 幂等**：目标 basename 已入册 → 不下载，回现有行投影。
- **import-url 的 `type`**：`deriveImportTarget` 的 `detectFileType` = **全表**
  ——与上一条**两个口径**，保持不统一。

## 本实现的取舍

- **媒体探测（尺寸 / 时长）不建**：
  ffprobe/sharp 一族在本仓库没有依赖（media 包已核对），`width/height/durationMs`
  一律缺席、入册 metadata 不带尺寸。
- **媒体导入遥测不建**：本仓库没有事件总线，遥测族同款处置。
- **下载走 `httpx.Client`（同步，调用方丢线程）**：`timeout=` 覆盖连接与读，
  **近似**总超时——未逐格核对网络层。
- **出网那一跳只吃 env 代理**（照 `engines/proxy_policy` 的口径，与引擎那条链**同一份**判定）：
  `trust_env=False`（httpx 那条"env 没有就翻注册表"的路整条关掉）＋ `mounts`（env 代理两条腿
  ＋ 回环豁免）＋ `verify=resolve_tls_verify()`（把 `trust_env=False` 顺手关掉的 SSL 两格补回来）。
  代理这一格有**两半**：网关那半只吃 env（本实现照同一口径），App 层那半把系统代理解析出来注入子进程
  env——**那半不折**（本实现不是它的子进程，折进来等于凭空造一个读注册表的口子），
  理由见 `engines/proxy_policy` 的 docstring。
- **DNS 解析走 `socket.getaddrinfo`**：IDN 主机名需要显式
  punycode（`host.encode("idna")`）——已做；其余未逐格核。
- **入册拒绝时**：import-url 抛 `Failed to enroll downloaded file …`
  （固定句）；import-external 的"入册失败"由 vault
  `enroll_asset` 回拒绝态——reason 进 `errors[].error`，同为"逐条失败不炸批"。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import socket
import ssl
import stat as stat_module
import time
import urllib.parse
from pathlib import Path
from typing import Any, Mapping, Sequence

import httpx

from canvas.media_file_types import ASSET_STORE_TYPE_MAP, EXT_TYPE_MAP, asset_store_infer_type, detect_file_type
from canvas.value_semantics import trim_text, is_truthy
from canvas.text_asset_file import (
    _JS_FORBIDDEN_CHARACTER_RE,
    _JS_WHITESPACE_RE,
    _LEADING_DOTS_RE,
)
from engines.proxy_policy import (
    MOUNT_PATTERN_HTTP,
    MOUNT_PATTERN_HTTPS,
    ProxySettings,
    build_proxy_mounts,
    resolve_proxy_settings,
    resolve_tls_verify,
)

logger = logging.getLogger(__name__)

# ── 线上常量（**名字与值**固定，不改）──────────────────────────────────

MAX_BATCH_PATHS = 100
ASSET_MODEL_IMPORTED = "imported"
URL_BASENAME_MAX_CHARS = 60
ALLOWED_SCHEMES = frozenset({"http:", "https:"})

# 下载超时（毫秒）：video 120s / audio 60s / image 30s / 其余 60s。
DOWNLOAD_TIMEOUT_MS_BY_TYPE: Mapping[str, int] = {
    "video": 120 * 1000,
    "audio": 60 * 1000,
    "image": 30 * 1000,
}

# 子目录路由。
IMPORT_SUBDIR_BY_TYPE: Mapping[str, str] = {
    "image": "images",
    "video": "videos",
    "audio": "audios",
    "text": "texts",
}


def download_timeout_ms(file_type: str | None) -> int:
    """`downloadTimeoutMs`。"""
    if file_type in DOWNLOAD_TIMEOUT_MS_BY_TYPE:
        return DOWNLOAD_TIMEOUT_MS_BY_TYPE[file_type]
    return 60 * 1000


def import_subdir_for(file_type: str) -> str:
    """`deriveImportTarget` 的 switch：认不出落 `files/`。"""
    return IMPORT_SUBDIR_BY_TYPE.get(file_type, "files")


# ── SSRF 门 ───────────────────────────────────────────────────────────


def is_private_ipv4(ip: str) -> bool:
    """`isPrivateIPv4`。"""
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    values: list[int] = []
    for part in parts:
        try:
            number = int(part)
        except ValueError:
            return False
        if number < 0 or number > 255:
            return False
        values.append(number)
    a, b = values[0], values[1]
    if a == 0:
        return True
    if a == 127:
        return True
    if a == 10:
        return True
    if a == 172 and 16 <= b <= 31:
        return True
    if a == 192 and b == 168:
        return True
    if a == 169 and b == 254:
        return True
    return False


def is_private_ipv6(ip: str) -> bool:
    """`isPrivateIPv6`。"""
    lower = ip.lower()
    if lower == "::1" or lower == "::":
        return True
    mapped = re.match(r"^::ffff:(?:0:)?([0-9a-f.:]+)$", lower)
    if mapped:
        v4 = mapped.group(1)
        if "." in v4:
            return is_private_ipv4(v4)
        hex_parts = v4.split(":")
        if len(hex_parts) == 2:
            try:
                hi = int(hex_parts[0], 16)
                lo = int(hex_parts[1], 16)
            except ValueError:
                hi = lo = 0
            if hi >= 0 and lo >= 0:
                dotted = f"{(hi >> 8) & 255}.{hi & 255}.{(lo >> 8) & 255}.{lo & 255}"
                return is_private_ipv4(dotted)
    first_segment = lower.split(":", 1)[0]
    if len(first_segment) > 0:
        first_byte = int(first_segment.zfill(4)[:2], 16)
        if first_byte == 252 or first_byte == 253:
            return True
    if re.match(r"^fe[89ab][0-9a-f]?:", lower):
        return True
    return False


def _is_ip_literal(host: str) -> int:
    """`isIP`（Node net 模块）的等价物：4 = IPv4、6 = IPv6、0 = 不是。"""
    try:
        import ipaddress

        address = ipaddress.ip_address(host)
    except ValueError:
        return 0
    return 4 if address.version == 4 else 6


def is_private_address(ip: str) -> bool:
    """`isPrivateAddress`。"""
    family = _is_ip_literal(ip)
    if family == 4:
        return is_private_ipv4(ip)
    if family == 6:
        return is_private_ipv6(ip)
    return False


def vet_url_for_ssrf(url: str) -> dict[str, Any]:
    """`vetUrlForSsrf`。

    IP 字面量直接判；主机名先 DNS 解析再判——**与 fetch 的二次解析是两个时刻**
    （两次解析天然存在时间差，TOCTOU 保持不修）。DNS 失败本身也是拒（`dns-lookup-failed`）。
    """
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return {"ok": False, "reason": "invalid-url", "detail": url}
    # 无 scheme → 按无效 URL 拒。
    # `urlsplit` 不抛（`"not a url"` 会被读成 path）——这里补回"当场抛"的语义。
    if not parsed.scheme:
        return {"ok": False, "reason": "invalid-url", "detail": url}
    if parsed.scheme + ":" not in ALLOWED_SCHEMES:
        return {"ok": False, "reason": "scheme-not-allowed", "detail": parsed.scheme + ":"}
    hostname = parsed.hostname
    if not hostname:
        return {"ok": False, "reason": "invalid-url", "detail": url}
    bare_host = hostname[1:-1] if hostname.startswith("[") and hostname.endswith("]") else hostname
    ip_family = _is_ip_literal(bare_host)
    if ip_family != 0:
        if is_private_address(bare_host):
            return {"ok": False, "reason": "private-address", "detail": bare_host}
        return {"ok": True}
    try:
        lookup_host = bare_host.encode("idna").decode("ascii")
        result = socket.getaddrinfo(lookup_host, None)
    except (OSError, UnicodeError) as error:
        return {"ok": False, "reason": "dns-lookup-failed", "detail": str(error)}
    address = result[0][4][0]
    if is_private_address(address):
        return {"ok": False, "reason": "private-address", "detail": f"{bare_host} 解析为 {address}"}
    return {"ok": True}


# ── 目标派生（`deriveImportTarget`）───────────────────────────────────


def sanitize_import_file_name(seed: Any, max_chars: int = URL_BASENAME_MAX_CHARS) -> str:
    """`sanitizeFileName(seed, 60)`。

    与 `text_asset_file.sanitize_file_name` 是**同一个算法**（违禁字符→空格、JS
    空白折叠、两次 JS trim、去前导点、代码点截断）——那边写死了 12，这里是 60。
    正则与 `trim_text` 从 text_asset_file 引，避免同一份规则两处漂移。
    """
    if not is_truthy(seed):
        return ""
    if not isinstance(seed, str):
        raise TypeError(f"file name seed must be a string, got {type(seed).__name__}")
    cleaned = _JS_FORBIDDEN_CHARACTER_RE.sub(" ", seed)
    cleaned = _JS_WHITESPACE_RE.sub(" ", cleaned)
    cleaned = trim_text(cleaned)
    cleaned = _LEADING_DOTS_RE.sub("", cleaned)
    cleaned = trim_text(cleaned)
    if not cleaned:
        return ""
    chars = list(cleaned)
    if len(chars) > max_chars:
        cleaned = trim_text("".join(chars[:max_chars]))
    return cleaned


def derive_import_target(url: str, now_ms: int | None = None) -> dict[str, str]:
    """`deriveImportTarget`。"""
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    try:
        pathname = urllib.parse.urlsplit(url).path
    except ValueError:
        pathname = ""
    trimmed_path = re.sub(r"/+$", "", pathname)
    raw_name = trimmed_path.rsplit("/", 1)[-1]
    dot_index = raw_name.rfind(".")
    has_ext = 0 < dot_index < len(raw_name) - 1
    raw_stem = raw_name[:dot_index] if has_ext else raw_name
    raw_ext = raw_name[dot_index:] if has_ext else ""
    try:
        decoded_stem = urllib.parse.unquote(raw_stem)
    except Exception:  # noqa: BLE001 — 解码失败就原样保留
        decoded_stem = raw_stem
    clean_stem = sanitize_import_file_name(decoded_stem)
    if clean_stem and has_ext:
        filename = f"{clean_stem}{raw_ext.lower()}"
    elif has_ext:
        filename = f"download-{now_ms}{raw_ext.lower()}"
    elif clean_stem:
        filename = clean_stem
    else:
        filename = f"download-{now_ms}"
    file_type = detect_file_type(filename)
    return {"subdir": import_subdir_for(file_type), "filename": filename, "fileType": file_type}


# ── import-external ───────────────────────────────────────────────────


def _import_one_external(abs_path: str, workspace_dir: str, vault: Any) -> dict[str, Any]:
    """`probeAndImportLocalFile`——探测不建，其余照同一口径。"""
    extension = os.path.splitext(abs_path)[1].lower()
    file_type = EXT_TYPE_MAP.get(extension, "file")
    source_name = os.path.basename(abs_path)
    # `AssetStore.import` 第一步：`uniquePath(sourceName)`（问盘也问表）→ copyFile。
    workspace_path = vault.unique_path(source_name)
    target = os.path.join(workspace_dir, workspace_path)
    shutil.copyfile(abs_path, target)
    # `insertRecord` 的 metadata：`{model: "imported", ...{model: ""}}` = `{model: ""}`。
    outcome = vault.enroll_asset(target, metadata={"model": ""})
    if outcome.kind != "enrolled" or not outcome.record:
        raise RuntimeError(
            f"[AssetStore.import] enroll returned {outcome.kind}"
            + (f": {outcome.reason}" if outcome.reason else "")
        )
    record = outcome.record
    # 回执 type = 记录行的 `type`（按扩展名表推断）。
    response_type = asset_store_infer_type(os.path.basename(record["path"]))
    result: dict[str, Any] = {"id": record["id"], "path": record["path"], "type": response_type}
    # `mediaMeta`（width/height/durationMs）——探测不建，字段缺席（◐ 见模块 docstring）。
    return result


def import_external(absolute_paths: Sequence[str], workspace_dir: str, vault: Any) -> dict[str, Any]:
    """`FilesImportService.importExternal`。"""
    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for abs_path in absolute_paths:
        try:
            if not os.path.isabs(abs_path):
                errors.append({"path": abs_path, "error": "Path must be absolute"})
                continue
            stat_result = os.stat(abs_path)
            if stat_module.S_ISDIR(stat_result.st_mode):
                errors.append({"path": abs_path, "error": "不支持导入目录"})
                continue
            imported.append(_import_one_external(abs_path, workspace_dir, vault))
        except Exception as error:  # noqa: BLE001 — 逐条失败记 errors，不炸批
            logger.warning("Failed to import external file %s: %s", abs_path, error)
            errors.append({"path": abs_path, "error": str(error)})
    result: dict[str, Any] = {"ok": True, "imported": imported}
    if errors:
        result["errors"] = errors
    return result


# ── 出网那一跳（口径照 `engines/proxy_policy`，与引擎那条链同一份判定）─────


def _proxy_leg_url_for(pattern: str, settings: ProxySettings) -> str | None:
    """某一格挂载 pattern 该配哪条腿（与 `build_proxy_mounts` 里那一对**同形**）。

    Why 这里要重写那三个字：httpx 的代理是"按挂载格各配一个传输"，而腿与格的对应
    （尤其是 https 没配就跟着 http 兜）写在 `build_proxy_mounts` 的循环里、不在返回值里
    （返回值只有传输对象，没有地址）。所以这一格只能照同一份逻辑；**这部分由测试钉住**
    （`tests/canvas/test_files_import_proxy.py` 的"只配 HTTP_PROXY ⇒ https 那格也走它"）。
    """

    if pattern == MOUNT_PATTERN_HTTP:
        return settings.http_proxy
    if pattern == MOUNT_PATTERN_HTTPS:
        return settings.https_proxy or settings.http_proxy
    return None


def _mounts_for_sync_client(
    settings: ProxySettings, *, verify: ssl.SSLContext | bool
) -> dict[str, httpx.HTTPTransport | None]:
    """把判定翻成**同步**客户端的 `mounts`（键是 pattern，值是传输或 `None`＝直连）。

    Why 不直接用 `build_proxy_mounts` 的返回值：那一份的值是 `httpx.AsyncHTTPTransport`
    ——同步 `Client` 的挂载表要的是**同步**传输，塞错的症状不是构造时报错，而是第一次
    请求拿回一个协程（异步传输的 `handle_request`）。所以这里只做一件事：**照那份的
    键与"哪格是直连"重挂同形的同步传输**——该不该装代理、装哪几格、豁免长什么样这三件
    事的口径全在 `build_proxy_mounts` 里（本函数一条都不重判）。

    Why 不把 `mounts` 那份翻译挪到 `proxy_policy`：本文件只改这条链的接线；
    要真·单一出处得给那份翻译加一格"传输类"参数——作为已知的边界取舍，
    退路就是本函数退化成一个带参数的调用。
    """

    mounts: dict[str, httpx.HTTPTransport | None] = {}
    for pattern, transport in build_proxy_mounts(settings, verify=verify).items():
        if transport is None:
            # 豁免格／`*`／直连：那份的结论就是"这一格走默认传输"，照挂。
            mounts[pattern] = None
            continue
        proxy_url = _proxy_leg_url_for(pattern, settings)
        if proxy_url is None:
            # 防御：认不出的挂载格（将来那份翻译多出一种代理 pattern 时会走到这儿）。
            # 宁可按直连挂，也不能拿一条猜的地址去代理——但这件事不许静默。
            logger.warning("出网代理：认不出的挂载格 %s ⇒ 这一格按直连挂（不代理）", pattern)
            mounts[pattern] = None
            continue
        mounts[pattern] = httpx.HTTPTransport(proxy=proxy_url, verify=verify)
    return mounts


def _download_client() -> httpx.Client:
    """import-url 那条链的出网客户端：httpx 自己那条取代理的路**整条关掉**，
    代理与豁免改由我们的判定摆（口径见 `engines/proxy_policy` 的 docstring）。

    Why 非关不可：`trust_env` 缺省 `True` 时 httpx 取环境代理走的是
    `urllib.request.getproxies()`——在 Windows 上那是
    `getproxies_environment() or getproxies_registry()`：**env 里没有就翻注册表**，
    且**不豁免回环**（核对现场：打向一个关着的回环端口，被送进注册表里那只
    代理 ⇒ 代理回 502 ⇒ 读成"营业性拒绝"）。`trust_env=False` 顺手关掉的另外两格
    （`SSL_CERT_FILE`／`SSL_CERT_DIR`）由 `resolve_tls_verify()` 原样补回。

    Why 每次调用现造：判定的读值时点跟着走——与引擎那条链 `_client()` 同一个时点
    （客户端出生时读一次，之后跑到底）。`timeout=60.0` 是兜底：逐 URL 那一发会另给
    `httpx.Timeout(downloadTimeoutMs)`。
    """

    verify = resolve_tls_verify()
    return httpx.Client(
        timeout=60.0,
        follow_redirects=True,
        trust_env=False,
        verify=verify,
        mounts=_mounts_for_sync_client(resolve_proxy_settings(), verify=verify),
    )


# ── import-url ────────────────────────────────────────────────────────


def _existing_row_projection(existing: Mapping[str, Any]) -> dict[str, Any]:
    """`importOneUrl` 命中已有行那一支。"""
    metadata = existing.get("metadata")
    if not isinstance(metadata, Mapping):
        metadata = {}
    width = metadata.get("width")
    height = metadata.get("height")
    duration = metadata.get("duration")
    result: dict[str, Any] = {"id": existing["id"], "path": existing["path"], "type": existing["type"]}
    if isinstance(width, (int, float)):
        result["width"] = width
    if isinstance(height, (int, float)):
        result["height"] = height
    if isinstance(duration, (int, float)):
        result["durationMs"] = round(duration * 1000)
    return result


def _import_one_url(
    url: str, workspace_dir: str, vault: Any, http_client: httpx.Client
) -> dict[str, Any]:
    decision = vet_url_for_ssrf(url)
    if not decision["ok"]:
        raise RuntimeError(
            f"SSRF 策略拒绝了该 URL（{decision['reason']}）：{decision.get('detail') or url}"
        )
    target = derive_import_target(url)
    rel_dir = target["subdir"]
    rel_path = f"{rel_dir}/{target['filename']}"
    abs_dir = os.path.join(workspace_dir, rel_dir)
    abs_path = os.path.join(workspace_dir, rel_path)
    existing = vault.get_by_path(rel_path)
    if existing:
        return _existing_row_projection(existing)
    os.makedirs(abs_dir, exist_ok=True)
    timeout_ms = download_timeout_ms(target["fileType"])
    try:
        # 这里要的是**总**超时；httpx 的 timeout 是
        # 分阶段（连接/读）——近似总超时（已记录，见模块 docstring）。
        response = http_client.get(url, timeout=httpx.Timeout(timeout_ms / 1000.0))
    except httpx.HTTPError as error:
        cause = ""
        inner: Any = getattr(error, "__cause__", None)
        if isinstance(inner, BaseException):
            cause = f": {inner}"
        elif isinstance(inner, str):
            cause = f": {inner}"
        raise RuntimeError(f"拉取失败（{error}{cause}）") from None
    if response.status_code < 200 or response.status_code >= 300:
        reason = response.reason_phrase or ""
        raise RuntimeError(f"HTTP {response.status_code} {reason}".rstrip())
    payload = response.content
    with open(abs_path, "wb") as handle:
        handle.write(payload)
    metadata: dict[str, Any] = {"model": ASSET_MODEL_IMPORTED}
    # `probeMedia` 不建：width/height/duration 缺席（◐ 见模块 docstring）。
    outcome = vault.enroll_asset(abs_path, metadata=metadata)
    if outcome.kind != "enrolled" or not outcome.record:
        reason = outcome.reason or "rejected"
        raise RuntimeError(f"下载的文件登记失败（{rel_path}）：{reason}")
    record = outcome.record
    result: dict[str, Any] = {
        "id": record["id"],
        "path": record["path"],
        "type": target["fileType"],
    }
    return result


def import_urls(urls: Sequence[str], workspace_dir: str, vault: Any) -> dict[str, Any]:
    """`FilesImportService.importUrls`。

    每 URL 一个超时上限（`downloadTimeoutMs`）。**任何失败都落 errors[]，不抛**。
    """
    imported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    with _download_client() as http_client:
        for url in urls:
            try:
                result = _import_one_url(url, workspace_dir, vault, http_client)
                imported.append({"url": url, **result})
            except Exception as error:  # noqa: BLE001 — 逐条失败记 errors，不炸批
                logger.warning("Failed to import URL %s: %s", url, error)
                errors.append({"url": url, "error": str(error)})
    result: dict[str, Any] = {"ok": True, "imported": imported}
    if errors:
        result["errors"] = errors
    return result


__all__ = [
    "ALLOWED_SCHEMES",
    "ASSET_MODEL_IMPORTED",
    "MAX_BATCH_PATHS",
    "URL_BASENAME_MAX_CHARS",
    "derive_import_target",
    "download_timeout_ms",
    "import_external",
    "import_subdir_for",
    "import_urls",
    "is_private_address",
    "is_private_ipv4",
    "is_private_ipv6",
    "sanitize_import_file_name",
    "vet_url_for_ssrf",
]

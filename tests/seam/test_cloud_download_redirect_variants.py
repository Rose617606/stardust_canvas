r"""接缝覆盖：云端 TTS 下载的 3xx 重定向变体（P-97/P-98/P-99 的缺口）。

## 为什么单独一件

接缝专项**第三条**：`CloudHttpAdapterBase._download`（`src/canvas/cloud_http_common.py`）是
**手动跟随**重定向——每跳 `follow_redirects=False`、按该跳目标 origin 重算凭据、
上限 `CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS`（5）。既有三件只覆盖 302 的单格
（P-97 凭据作用域 / P-98 坏 IDNA / P-99 协议相对），本文件**补齐**的缺口：

1. 五种 3xx（301/302/303/307/308）× 同 origin / 跨主机：`Location` 被消费、
   最终字节正确、凭据按每跳 origin 带（同 origin 带、跨主机后续跳不带）；
2. 上限边界：恰好 5 跳跟随成功；第 6 跳响亮失败、**不落半截内容**；
3. 3xx 缺 `Location`：响亮失败、零后续请求；
4. 坏 `Location`：非法 scheme（`ftp:` 有 host）、坏 IDNA（`xn--a`）、
   scheme-only（`javascript:`）、协议相对（`//host/x`）；
5. 相对 `Location`（含 `../` 点段）按 RFC 3986 join，凭据仍按 origin 带。

## ★ P-110 已修：本文件钉**修复后**契约

`Location: javascript:alert(1)`（有 scheme、无 authority）曾让 `httpx.InvalidURL`
**裸穿** `_download`：httpx 的
`AsyncClient._send_handling_redirects` **即使 `follow_redirects=False` 也会**调
`AsyncClient._build_redirect_request`（为 `response.next_request` 做准备），其
`_redirect_url` 对「有 scheme 无 host」走 `copy_with(host=...)`，在绝对 URL 路径
校验时抛 `InvalidURL`；而 `_download` 当时只捕 `UnicodeError` 与 `httpx.HTTPError`
（`InvalidURL` 不属于这两族）。修复后 `CloudHttpAdapterBase._download` 单独捕
`httpx.InvalidURL` ⇒ 折成 `TtsUpstreamError`（502）、坏目标零出网。本格因此由
`xfail(strict=True)` 改为**正向断言**（原 v0 见同目录 `.orig`）。

## 真行为与任务书措辞的一处差异

任务书把「协议相对」列在「坏 URL ⇒ 响亮错误」下；按 P-99 已修行为，协议相对
`Location` 是**合法**的 RFC 3986 network-path reference（继承当前 scheme），因此本文件
钉的是「跟随 + 跨 origin 不带凭据」，不是报错。

## 不证明

- 不证明真实 DNS／代理／TLS 层行为（全部 `httpx.MockTransport`，零真网）；
- 不证明 300/304（`CLOUD_TTS_REDIRECT_STATUS_CODES` 明确不含）；
- 不证明重试语义与错误分档（**按**既有错误表，不额外收窄）。

## 隔离

产物只落 pytest `tmp_path`；不建音色、不碰云端。每格发请求前先证「已观察请求 = 0」。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Final

import httpx
import pytest

from canvas.cloud_http_common import (
    CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS,
    CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    CLOUD_TTS_REDIRECT_STATUS_CODES,
    CloudHttpAdapterBase,
)
from canvas.tts_synthesizer import TtsUpstreamError

BASE_URL = "https://gateway.example"
BASE_URL_RAW_HOST = b"gateway.example"
API_KEY = "k-redirect-variants-seam-test"

AUDIO_PATH = "/downloads/audio.mp3"
AUDIO_URL = f"{BASE_URL}{AUDIO_PATH}"
SAME_ORIGIN_TARGET_PATH = "/downloads/b.mp3"
NEVER_REQUESTED_PATH = "/downloads/never.mp3"

# RFC 3986 相对引用：相对当前路径 `/downloads/` 合并 + 消去 `..` 点段。
RELATIVE_LOCATION = "../media/c.mp3"
RELATIVE_DOT_SEGMENT_TARGET_PATH = "/media/c.mp3"

FOREIGN_HOST = "cdn.foreign.example"
FOREIGN_RAW_HOST = b"cdn.foreign.example"
FOREIGN_PATH = "/final.mp3"
FOREIGN_LOCATION = f"https://{FOREIGN_HOST}{FOREIGN_PATH}"

# 坏 Location 三族。
BAD_IDNA_LOCATION = "https://xn--a/a.mp3"
BAD_IDNA_RAW_HOST = b"xn--a"
ILLEGAL_SCHEME_LOCATION = "ftp://cdn.example/x"
ILLEGAL_SCHEME_HOST = "cdn.example"
SCHEME_ONLY_LOCATION = "javascript:alert(1)"
PROTOCOL_RELATIVE_LOCATION = "//cloud.example/x"
PROTOCOL_RELATIVE_HOST = "cloud.example"
PROTOCOL_RELATIVE_RAW_HOST = b"cloud.example"
PROTOCOL_RELATIVE_PATH = "/x"

FAKE_AUDIO_BYTES = b"MP3-REDIRECT-VARIANTS"
MAX_REDIRECTS: Final = CLOUD_TTS_DOWNLOAD_MAX_REDIRECTS
REDIRECT_STATUS_CODES: Final[tuple[int, ...]] = tuple(
    sorted(CLOUD_TTS_REDIRECT_STATUS_CODES)
)

# 上限边界：恰好 MAX 次 3xx 后再回 200（最后一次 3xx 的 Location 是 hop1…hop5）。
BOUNDARY_HOP_PATHS: Final[tuple[str, ...]] = tuple(
    f"/downloads/hop{index}.mp3" for index in range(1, MAX_REDIRECTS + 1)
)
# 超限：MAX+1 次 3xx；第 MAX+1 次响应仍给 Location，但循环已耗尽、那一跳不得被请求。
OVER_LIMIT_HOP_PATHS: Final[tuple[str, ...]] = tuple(
    f"/downloads/over{index}.mp3" for index in range(1, MAX_REDIRECTS + 2)
)

# 已知承载凭据的头名（小写）。值里含 API key 的自定义头也由下面那只手抓。
CREDENTIAL_HEADER_NAMES = frozenset(
    {"authorization", "token", "x-api-key", "api-key", "cookie"}
)

MockHandler = Callable[[httpx.Request], httpx.Response]

# (method, scheme, raw host, path, 可能承载凭据的头名)
SeenRequest = tuple[str, str, bytes, str, tuple[str, ...]]


def _credential_header_names(headers: httpx.Headers, api_key: str) -> tuple[str, ...]:
    """请求里**可能承载凭据**的头名（小写、去重、排序）；绝不返回值本身。

    Why 同时按值查一遍：修复若把凭据改名（如自定义头）而不是删掉，按名字枚举会漏。
    """
    names = {
        name.lower()
        for name, value in headers.multi_items()
        if name.lower() in CREDENTIAL_HEADER_NAMES or api_key in value
    }
    return tuple(sorted(names))


def _record(request: httpx.Request) -> SeenRequest:
    return (
        request.method,
        request.url.scheme,
        request.url.raw_host or b"",
        request.url.path,
        _credential_header_names(request.headers, API_KEY),
    )


def _sequence(seen: list[SeenRequest]) -> list[tuple[str, bytes, str]]:
    """失败信息只报「方法 + raw host + 路径」，不打印 URL/头值。"""
    return [
        (method, raw_host, path) for method, _, raw_host, path, _ in seen
    ]


def _download_paths(seen: list[SeenRequest]) -> list[str]:
    return [path for method, _, _, path, _ in seen if method == "GET"]


class _DownloadAdapter(CloudHttpAdapterBase):
    def _base_url(self) -> str:
        return BASE_URL


def _adapter(handler: MockHandler) -> _DownloadAdapter:
    return _DownloadAdapter(
        base_url=BASE_URL,
        api_key=API_KEY,
        http=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


async def _download(handler: MockHandler, tmp_path: Path) -> None:
    await _adapter(handler)._download(
        AUDIO_URL,
        str(tmp_path / "out.mp3"),
        timeout=CLOUD_TTS_DOWNLOAD_TIMEOUT_SECONDS,
    )


def _assert_no_request_before_start(seen: list[SeenRequest]) -> None:
    """每格发请求前先证 0：场景开始前不得有任何请求（隔离没干净就不能当证据）。"""
    assert seen == [], (
        "场景开始前已经观察到请求（期望 0 次）——替身没隔离干净，"
        f"本格不能作为证据：{_sequence(seen)!r}"
    )


def _assert_output_absent(tmp_path: Path) -> None:
    output_path = tmp_path / "out.mp3"
    assert not output_path.exists(), (
        "失败路径落下了半截内容——下载未成功时不得写输出文件。"
    )


def _assert_no_credential(text: str, *, where: str) -> None:
    assert API_KEY not in text, f"{where} 出现测试凭据（只报出现，不打印值）。"


def _assert_error_message(message: str, *, scenario: str) -> None:
    assert message.strip(), f"{scenario}：TtsUpstreamError 消息为空，排障无从下手。"
    assert "下载" in message, (
        f"{scenario}：消息没有点明失败环节（未含「下载」）：{message!r}。"
        "调用方要能一眼看出是拿 CDN 产物那一跳失败。"
    )


def _assert_no_credential_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    _assert_no_credential(caplog.text, where="捕获到的日志")
    for record in caplog.records:
        _assert_no_credential(record.getMessage(), where=f"日志 {record.name}")


def test_重定向上限与状态码集合是本文件的契约底表() -> None:
    """边界语义由这两个常量决定：上限 5、只认五个 3xx（300/304 不算）。"""
    assert MAX_REDIRECTS == 5, f"重定向上限变了（{MAX_REDIRECTS}）；边界格需重算。"
    assert set(REDIRECT_STATUS_CODES) == {301, 302, 303, 307, 308}, (
        f"3xx 集合变了：{REDIRECT_STATUS_CODES!r}"
    )


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx同origin_location被消费且凭据仍带(
    tmp_path: Path, status: int
) -> None:
    """同 origin 跳转：跟随到 200、Location 被消费、每跳都带凭据。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status, headers={"location": SAME_ORIGIN_TARGET_PATH})
        if path == SAME_ORIGIN_TARGET_PATH:
            return httpx.Response(200, content=FAKE_AUDIO_BYTES)
        return httpx.Response(599)  # 非预期路径：计数/路径断言会先失败

    _assert_no_request_before_start(seen)
    await _download(handler, tmp_path)

    assert (tmp_path / "out.mp3").read_bytes() == FAKE_AUDIO_BYTES, (
        f"{status} 跳转后的最终字节没有落到输出文件——跟随没有真正完成。"
    )
    assert len(seen) == 2, (
        f"{status}：请求次数不对（期望 下载2）：{_sequence(seen)!r}"
    )
    downloads = [entry for entry in seen if entry[0] == "GET"]
    assert [entry[3] for entry in downloads] == [AUDIO_PATH, SAME_ORIGIN_TARGET_PATH], (
        f"{status} 的 Location 没有被消费（期望第二跳 {SAME_ORIGIN_TARGET_PATH!r}）："
        f"{[entry[3] for entry in downloads]!r}"
    )
    for entry in downloads:
        assert entry[1] == "https" and entry[2] == BASE_URL_RAW_HOST, (
            f"{status}：同 origin 跳转跑到了别的主机：{entry[1:3]!r}"
        )
        assert entry[4] == ("authorization", "token"), (
            f"{status}：同 origin 的下载请求没带凭据（只报头名）：{entry[4]!r}。"
            "正控失败——需确认 _headers_for 仍给同 origin 发凭据。"
        )


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx跨主机_location被消费且后续跳不带凭据(
    tmp_path: Path, status: int
) -> None:
    """跨主机跳转：首跳同 origin 带凭据，后续外站跳不带任何凭据头。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status, headers={"location": FOREIGN_LOCATION})
        if path == FOREIGN_PATH:
            return httpx.Response(200, content=FAKE_AUDIO_BYTES)
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    await _download(handler, tmp_path)

    assert (tmp_path / "out.mp3").read_bytes() == FAKE_AUDIO_BYTES, (
        f"{status} 跨主机跳转后的最终字节没有落到输出文件。"
    )
    assert len(seen) == 2, (
        f"{status}：请求次数不对（期望 下载2）：{_sequence(seen)!r}"
    )
    downloads = [entry for entry in seen if entry[0] == "GET"]
    assert [entry[3] for entry in downloads] == [AUDIO_PATH, FOREIGN_PATH], (
        f"{status} 的跨主机 Location 没有被消费："
        f"{[entry[3] for entry in downloads]!r}"
    )
    same_origin, foreign = downloads
    assert same_origin[2] == BASE_URL_RAW_HOST and same_origin[4] != (), (
        f"{status}：首跳（同 origin）本应带凭据，实际 {same_origin[4]!r}。"
        "若首跳也没带，本格的「跨站被剥」就证明不了是按 origin 判的。"
    )
    assert foreign[1] == "https" and foreign[2] == FOREIGN_RAW_HOST, (
        f"{status}：跨主机跳转没有打到外站主机：{foreign[1:3]!r}"
    )
    assert foreign[4] == (), (
        f"{status}：跨主机后续跳带了凭据头（只报头名）：{foreign[4]!r}。"
        "按 P-97 凭据只应发往与 base URL 同 origin 的目标。"
    )


async def test_恰好五次跳转在上限内_跟随成功(tmp_path: Path) -> None:
    """边界：5 次 3xx 是上限内的最后一格，第 6 次下载请求回 200 ⇒ 必须成功。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(302, headers={"location": BOUNDARY_HOP_PATHS[0]})
        if path in BOUNDARY_HOP_PATHS:
            index = BOUNDARY_HOP_PATHS.index(path)
            if index + 1 == len(BOUNDARY_HOP_PATHS):
                return httpx.Response(200, content=FAKE_AUDIO_BYTES)
            return httpx.Response(
                302, headers={"location": BOUNDARY_HOP_PATHS[index + 1]}
            )
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    await _download(handler, tmp_path)

    assert (tmp_path / "out.mp3").read_bytes() == FAKE_AUDIO_BYTES, (
        "5 次跳转（上限内）应跟随成功并落最终字节。"
    )
    expected_downloads = [AUDIO_PATH, *BOUNDARY_HOP_PATHS]
    assert _download_paths(seen) == expected_downloads, (
        f"5 次跳转的请求序列不对：期望 {expected_downloads!r}，"
        f"实际 {_download_paths(seen)!r}"
    )
    assert len(seen) == len(expected_downloads), (
        f"请求次数不对（期望 下载{len(expected_downloads)}）：{_sequence(seen)!r}"
    )


async def test_第六次3xx触发重定向超限_响亮失败且不落半截内容(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """超限：第 6 次 3xx（上限 5）⇒ 502 上游错误、不写输出、不再发下一跳。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(302, headers={"location": OVER_LIMIT_HOP_PATHS[0]})
        if path in OVER_LIMIT_HOP_PATHS:
            index = OVER_LIMIT_HOP_PATHS.index(path)
            if index + 1 < len(OVER_LIMIT_HOP_PATHS):
                next_path = OVER_LIMIT_HOP_PATHS[index + 1]
            else:
                next_path = NEVER_REQUESTED_PATH
            return httpx.Response(302, headers={"location": next_path})
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, tmp_path)

    error = exc_info.value
    assert error.status_code == 502, (
        f"重定向超限应是 502 上游错误，实际 status_code={error.status_code}。"
    )
    assert error.upstream_status == 302, (
        f"重定向超限应带最后一次上游 3xx 状态，实际 {error.upstream_status}。"
    )
    message = str(error)
    _assert_error_message(message, scenario="重定向超限")
    assert "重定向" in message, (
        f"重定向超限的消息没有点明原因（未含「重定向」）：{message!r}"
    )
    _assert_no_credential(message, where="重定向超限的异常消息")
    _assert_no_credential(repr(error), where="重定向超限的异常 repr")

    expected_downloads = [AUDIO_PATH, *OVER_LIMIT_HOP_PATHS[:MAX_REDIRECTS]]
    assert _download_paths(seen) == expected_downloads, (
        "超限前的请求序列不对（第 "
        f"{MAX_REDIRECTS + 1} 次 3xx 后不得再发请求）：期望 {expected_downloads!r}，"
        f"实际 {_download_paths(seen)!r}"
    )
    assert NEVER_REQUESTED_PATH not in _download_paths(seen), (
        "超限后仍然发起了下一跳请求——上限没有真正生效。"
    )
    assert len(seen) == len(expected_downloads), (
        f"请求次数不对（期望 下载{len(expected_downloads)}）：{_sequence(seen)!r}"
    )
    _assert_output_absent(tmp_path)
    _assert_no_credential_in_logs(caplog)


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx缺location_响亮失败且零后续请求(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    """3xx 但没给 Location：不得猜目标，响亮失败且只发过初始下载那一跳。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status)  # 缺 Location
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, tmp_path)

    error = exc_info.value
    message = str(error)
    _assert_error_message(message, scenario=f"{status} 缺 Location")
    _assert_no_credential(message, where=f"{status} 缺 Location 的异常消息")
    _assert_no_credential(repr(error), where=f"{status} 缺 Location 的异常 repr")
    assert _download_paths(seen) == [AUDIO_PATH], (
        f"{status} 缺 Location 后仍发起了后续请求：{_download_paths(seen)!r}"
    )
    assert len(seen) == 1, (
        f"{status} 缺 Location：请求次数不对（期望 下载1）：{_sequence(seen)!r}"
    )
    _assert_output_absent(tmp_path)
    _assert_no_credential_in_logs(caplog)


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx_location非法scheme_响亮失败且目标零出网(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    """`Location: ftp://…`（有 host、scheme 不在白名单）：发请求前拦下，目标零出网。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status, headers={"location": ILLEGAL_SCHEME_LOCATION})
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, tmp_path)

    error = exc_info.value
    message = str(error)
    _assert_error_message(message, scenario=f"{status} Location 非法 scheme")
    rendered = f"{message}\n{error!r}"
    assert ILLEGAL_SCHEME_LOCATION not in rendered, (
        f"{status}：异常消息/repr 带出了完整 Location（只报出现，不打印值）。"
    )
    assert ILLEGAL_SCHEME_HOST not in rendered, (
        f"{status}：异常消息/repr 带出了非法 scheme 的主机（只报出现，不打印值）。"
    )
    _assert_no_credential(message, where=f"{status} 非法 scheme 的异常消息")
    assert [entry[2] for entry in seen] == [BASE_URL_RAW_HOST], (
        f"{status}：非法 scheme 的目标被真的发起了请求（只报 raw host）："
        f"{[entry[2] for entry in seen]!r}"
    )
    assert len(seen) == 1, (
        f"{status} 非法 scheme：请求次数不对（期望 下载1）：{_sequence(seen)!r}"
    )
    _assert_output_absent(tmp_path)
    _assert_no_credential_in_logs(caplog)


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx_location坏idna_响亮失败且坏主机零出网(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    """`Location: https://xn--a/…`：坏 punycode 主机在发请求前/构造下一跳时折成上游错误。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status, headers={"location": BAD_IDNA_LOCATION})
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, tmp_path)

    error = exc_info.value
    message = str(error)
    _assert_error_message(message, scenario=f"{status} Location 坏 IDNA")
    rendered = f"{message}\n{error!r}"
    assert "xn--a" not in rendered, (
        f"{status}：异常消息/repr 带出了坏 IDNA 主机（只报出现，不打印值）。"
    )
    _assert_no_credential(message, where=f"{status} 坏 IDNA 的异常消息")
    assert BAD_IDNA_RAW_HOST not in [entry[2] for entry in seen], (
        f"{status}：坏 IDNA 主机被真的发起了请求（只报 raw host 出现）。"
    )
    assert len(seen) == 1, (
        f"{status} 坏 IDNA：请求次数不对（期望 下载1）：{_sequence(seen)!r}"
    )
    _assert_output_absent(tmp_path)
    _assert_no_credential_in_logs(caplog)


async def test_3xx_location仅scheme_折成上游错误且坏目标零出网(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """`Location: javascript:alert(1)` ⇒ 502 `TtsUpstreamError`、坏目标零出网。

    P-110 修复后的真行为：`httpx.InvalidURL` 在 `_download` 里被单独接住、折成
    上游错误（`httpx.InvalidURL` 不属于 `httpx.HTTPError` 族，必须单独捕）。
    """
    seen: list[SeenRequest] = []
    status = 302

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status, headers={"location": SCHEME_ONLY_LOCATION})
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(TtsUpstreamError) as exc_info:
            await _download(handler, tmp_path)

    error = exc_info.value
    assert error.status_code == 502, (
        f"坏 Location 应折成 502 上游错误，实际 status_code={error.status_code}。"
    )
    message = str(error)
    _assert_error_message(message, scenario="Location 仅 scheme")
    assert "下载地址无效" in message, (
        f"消息没有点明「下载地址无效」（P-99/P-110 同一句口径）：{message!r}"
    )
    rendered = f"{message}\n{error!r}\n{caplog.text}"
    assert SCHEME_ONLY_LOCATION not in rendered, (
        "异常消息/repr/日志带出了坏 Location 原始文本（只报出现，不打印值）。"
    )
    assert "javascript" not in rendered.lower(), (
        "异常消息/repr/日志带出了坏 scheme 字样（只报出现，不打印值）。"
    )
    _assert_no_credential(message, where="Location 仅 scheme 的异常消息")
    assert API_KEY not in rendered, (
        "异常消息/repr/日志出现测试凭据（只报出现，不打印值）。"
    )
    assert len(seen) == 1, (
        f"仅 scheme 的 Location 不应出网：{_sequence(seen)!r}"
    )
    _assert_output_absent(tmp_path)
    _assert_no_credential_in_logs(caplog)


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx_protocol相对location_按rfc跟随且不带凭据(
    tmp_path: Path, status: int
) -> None:
    """协议相对 `//host/x`：合法 network-path reference ⇒ 继承 scheme 跟随、跨 origin 剥凭据。

    ★ 与任务书措辞的差异（单列）：P-99 已修行为是「跟随」，不是「响亮错误」。
    """
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(
                status, headers={"location": PROTOCOL_RELATIVE_LOCATION}
            )
        if path == PROTOCOL_RELATIVE_PATH:
            return httpx.Response(200, content=FAKE_AUDIO_BYTES)
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    await _download(handler, tmp_path)

    assert (tmp_path / "out.mp3").read_bytes() == FAKE_AUDIO_BYTES, (
        f"{status} 协议相对 Location 跟随后的最终字节没有落盘。"
    )
    downloads = [entry for entry in seen if entry[0] == "GET"]
    assert [entry[3] for entry in downloads] == [AUDIO_PATH, PROTOCOL_RELATIVE_PATH], (
        f"{status} 协议相对 Location 没有被消费："
        f"{[entry[3] for entry in downloads]!r}"
    )
    same_origin, external = downloads
    assert same_origin[4] != (), (
        f"{status}：首跳同 origin 本应带凭据（正控），实际 {same_origin[4]!r}。"
    )
    assert external[1] == httpx.URL(BASE_URL).scheme, (
        f"{status}：协议相对 Location 应继承当前 scheme"
        f"（{httpx.URL(BASE_URL).scheme!r}），实际 {external[1]!r}。"
    )
    assert external[2] == PROTOCOL_RELATIVE_RAW_HOST, (
        f"{status}：协议相对 Location 的主机不对：{external[2]!r}"
    )
    assert external[4] == (), (
        f"{status}：协议相对 Location 的跨 origin 请求带了凭据头：{external[4]!r}"
    )


@pytest.mark.parametrize("status", REDIRECT_STATUS_CODES)
async def test_3xx相对location按rfc3986join且凭据按origin带(
    tmp_path: Path, status: int
) -> None:
    """`Location: ../media/c.mp3`：按 RFC 3986 合并 + 消点段，仍算同 origin ⇒ 带凭据。"""
    seen: list[SeenRequest] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(_record(request))
        path = request.url.path
        if path == AUDIO_PATH:
            return httpx.Response(status, headers={"location": RELATIVE_LOCATION})
        if path == RELATIVE_DOT_SEGMENT_TARGET_PATH:
            return httpx.Response(200, content=FAKE_AUDIO_BYTES)
        return httpx.Response(599)

    _assert_no_request_before_start(seen)
    await _download(handler, tmp_path)

    assert (tmp_path / "out.mp3").read_bytes() == FAKE_AUDIO_BYTES, (
        f"{status} 相对 Location 跟随后的最终字节没有落盘（join 没按 RFC 3986）。"
    )
    downloads = [entry for entry in seen if entry[0] == "GET"]
    assert [entry[3] for entry in downloads] == [
        AUDIO_PATH,
        RELATIVE_DOT_SEGMENT_TARGET_PATH,
    ], (
        f"{status}：相对 Location 应解析为 {RELATIVE_DOT_SEGMENT_TARGET_PATH!r}"
        f"（当前路径合并 + 消点段），实际 {[entry[3] for entry in downloads]!r}。"
    )
    for entry in downloads:
        assert entry[2] == BASE_URL_RAW_HOST, (
            f"{status}：相对 Location 仍应留在同 origin，实际 raw host {entry[2]!r}。"
        )
        assert entry[4] == ("authorization", "token"), (
            f"{status}：同 origin 的相对跳转没带凭据（只报头名）：{entry[4]!r}"
        )

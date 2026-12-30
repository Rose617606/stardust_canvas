"""条件请求 16 格 —— `src/server/routers/media_files.py` 的 ETag/304/412/Range/416/HEAD 行为。

## 期望值的构成

- ETag 形状 `W/"<size16>-<mtime16>"`：弱标签、小写十六进制、无补零、毫秒
  （实现见 `src/server/routers/media_files.py` 的 `_build_weak_etag`）；
- 条件头优先级：precondition（`If-Match` / `If-Unmodified-Since`）先于
  freshness（`If-None-Match` / `If-Modified-Since`），两者都在 Range 之前
  （见同文件的 `_serve_static_file` 判据顺序）；
- Range 分档：非 `bytes=` 单位回全量 200；单段 206；多段回全量 200；
  不可满足段 416（判定入口 `_serve_static_file`，解析 `_parse_byte_range`）。

探针文件：10 字节 `ABCDEFGHIJ`、mtime 钉死 1700000000.0（秒）→
ETag `W/"a-18bcfe56800"`（size16=`a`、mtime_ms16=`18bcfe56800`）、
Last-Modified `Tue, 14 Nov 2023 22:13:20 GMT`。

## 16 格 → 测试名对照

| 格 | 测试 |
|---|---|
| 1 ETag 形状 | `test_etag_matches_send_shape` |
| 2 INM 命中（弱比较三向/列表）| `test_if_none_match_hit_is_304` 族 |
| 3 INM `*` | `test_if_none_match_star_is_304` |
| 4 IMS ≥ LM | `test_if_modified_since_fresh_is_304` |
| 5 If-Match 不符 | `test_if_match_mismatch_is_412` |
| 6 If-Match 空列表 `","` | `test_if_match_empty_list_is_412` |
| 7 IUS < LM | `test_if_unmodified_since_stale_is_412` |
| 8 Range 多段 → 200 | `test_multi_range_is_full_200` |
| 9 Range 非 bytes 单位 | `test_non_bytes_unit_is_full_200` |
| 10 `bytes =0-1` | `test_space_before_equals_is_full_200` |
| 11 `bytes=` 空 → 416 | `test_empty_range_is_416` |
| 12 `bytes=abc` → 416 | `test_garbage_range_is_416` |
| 13 416 出网形状 | `test_416_wire_shape` |
| 14 If-Range（子串/日期）| `test_if_range_etag_substring` / `test_if_range_date` |
| 15 HEAD | `test_head_mirrors_get_headers_with_empty_body` 族 |
| 16 组合格 INM+Range | `test_conditional_wins_over_range` |
"""

import os
from pathlib import Path

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from server.app import create_app
from server.routers import media_files

PROBE_CONTENT = b"ABCDEFGHIJ"
PROBE_SIZE = len(PROBE_CONTENT)  # 10
PROBE_MTIME_EPOCH = 1700000000.0
# ETag 形状：'"' + size16 + "-" + mtime_ms16 + '"'，弱前缀 W/。
# format(10, "x") == "a"；format(1700000000000, "x") == "18bcfe56800"。
EXPECTED_ETAG = 'W/"a-18bcfe56800"'
EXPECTED_LAST_MODIFIED = "Tue, 14 Nov 2023 22:13:20 GMT"


@pytest.fixture
def probe(tmp_path: Path) -> Path:
    ws = tmp_path / "workspace"
    ws.mkdir()
    probe_file = ws / "probe.bin"
    probe_file.write_bytes(PROBE_CONTENT)
    # 钉死 mtime：ETag 与 Last-Modified 两格都从它派生，不钉死就没法写固定期望。
    os.utime(probe_file, (PROBE_MTIME_EPOCH, PROBE_MTIME_EPOCH))
    return ws


@pytest.fixture
def client(probe: Path):
    # 接线在 `src/server/app.py` 的 `create_app`（`include_router`），夹具不自己装链。
    app = create_app(probe / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _assert_cache_headers(response) -> None:
    """四个缓存头——200/206/304/412/416 全带。"""
    assert response.headers["etag"] == EXPECTED_ETAG
    assert response.headers["last-modified"] == EXPECTED_LAST_MODIFIED
    assert response.headers["cache-control"] == "public, max-age=0"
    assert response.headers["accept-ranges"] == "bytes"


# ── 格 1：ETag 形状 ──────────────────────────────────────────────────


def test_etag_matches_send_shape(client: TestClient) -> None:
    """`W/"<size16>-<mtime16>"`——弱标签、小写十六进制、无补零、**毫秒**。

    弱标签：标签由文件 stat 派生（`_build_weak_etag` 固定加 `W/` 前缀）。
    形状是缓存键的一部分——形状一变，客户端旧缓存全部失配（一次性代价）。
    """
    response = client.get("/files/probe.bin")
    assert response.status_code == 200
    assert response.headers["etag"] == EXPECTED_ETAG
    _assert_cache_headers(response)
    assert response.content == PROBE_CONTENT
    assert "content-range" not in response.headers


# ── 格 2/3/4：304 族 ─────────────────────────────────────────────────


def test_if_none_match_hit_is_304(client: TestClient) -> None:
    """INM 命中 → 304：只留 Accept-Ranges/Cache-Control/Last-Modified/ETag，空体。

    304 的处置：Content-* 全摘、状态码 304、空体结束（`_not_modified_response`）。
    """
    response = client.get("/files/probe.bin", headers={"If-None-Match": EXPECTED_ETAG})
    assert response.status_code == 304
    assert response.content == b""
    # 摘净：Content-* 一个都不许出现。
    assert set(response.headers) == {"accept-ranges", "cache-control", "etag", "last-modified"}
    _assert_cache_headers(response)


def test_if_none_match_weak_compare_three_ways(client: TestClient) -> None:
    """弱比较三向：`W/` 允许出现在任一侧。

    - 客户端拿着强形式 `"a-18bcfe56800"`（同值、无弱前缀）→ 命中；
    - `W/` 前缀加在候选上、或加在响应 etag 上，都算命中。
    """
    for candidate in (
        '"a-18bcfe56800"',
        EXPECTED_ETAG,
        f'W/"{PROBE_SIZE:x}-18bcfe56800"',
    ):
        response = client.get("/files/probe.bin", headers={"If-None-Match": candidate})
        assert response.status_code == 304, f"candidate={candidate}: {response.status_code}"


def test_if_none_match_list_with_hit_is_304(client: TestClient) -> None:
    """列表里任一候选命中 → 304（候选按空格/逗号切分后逐 token 比较）。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-None-Match": f'"deadbeef", {EXPECTED_ETAG}'},
    )
    assert response.status_code == 304


def test_if_none_match_star_is_304(client: TestClient) -> None:
    """`*` 必须**整串严格等于** → 304。"""
    response = client.get("/files/probe.bin", headers={"If-None-Match": "*"})
    assert response.status_code == 304
    assert response.content == b""


def test_if_none_match_miss_is_200(client: TestClient) -> None:
    """INM 存在但不命中 → 立即不新鲜，IMS 不再看。"""
    response = client.get(
        "/files/probe.bin",
        headers={
            "If-None-Match": '"deadbeef"',
            # IMS 取未来值：若实现看了 IMS 会 304——这条钉的是"INM 优先，不命中就 200"。
            "If-Modified-Since": "Wed, 15 Nov 2023 00:00:00 GMT",
        },
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_if_modified_since_fresh_is_304(client: TestClient) -> None:
    """IMS ≥ LM（秒级比较）→ 304。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-Modified-Since": "Tue, 14 Nov 2023 22:13:20 GMT"},
    )
    assert response.status_code == 304
    assert response.content == b""


def test_if_modified_since_stale_is_200(client: TestClient) -> None:
    """IMS < LM → 200 全量。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-Modified-Since": "Tue, 14 Nov 2023 22:13:19 GMT"},
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_if_modified_since_garbage_is_200(client: TestClient) -> None:
    """IMS 解析失败（JS `Date.parse` NaN）→ 恒不新鲜 → 200。"""
    response = client.get(
        "/files/probe.bin", headers={"If-Modified-Since": "not-a-date"}
    )
    assert response.status_code == 200


def test_request_no_cache_overrides_hit(client: TestClient) -> None:
    """请求头 `Cache-Control: no-cache` **压过**命中的 INM → 200。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-None-Match": EXPECTED_ETAG, "Cache-Control": "no-cache"},
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


# ── 格 5/6/7：412 族 ─────────────────────────────────────────────────


def test_if_match_mismatch_is_412(client: TestClient) -> None:
    """If-Match 与 ETag 不符 → 412 + `{code, message}` 体 + 四个缓存头。

    体形状按本仓库错误体约定 `{code, message}`（`_precondition_failed_response`），
    CT 为 `application/json; charset=utf-8`。
    """
    response = client.get("/files/probe.bin", headers={"If-Match": '"deadbeef"'})
    assert response.status_code == 412
    assert response.json() == {
        "code": "PRECONDITION_FAILED",
        "message": "前置条件失败",
    }
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    _assert_cache_headers(response)


def test_if_match_empty_list_is_412(client: TestClient) -> None:
    """空列表陷阱：`If-Match: ","` 跳过空 token 后切出**空数组**，
    「每个候选都弱比较失配」对空数组为真 → **412**。"""
    response = client.get("/files/probe.bin", headers={"If-Match": ","})
    assert response.status_code == 412
    assert response.json()["code"] == "PRECONDITION_FAILED"


def test_if_match_star_passes(client: TestClient) -> None:
    """`If-Match: *` 恒过 → 放行 200。"""
    response = client.get("/files/probe.bin", headers={"If-Match": "*"})
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_if_match_hit_passes(client: TestClient) -> None:
    """If-Match 命中（弱比较）→ 放行 200。"""
    response = client.get(
        "/files/probe.bin", headers={"If-Match": '"a-18bcfe56800"'}
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_if_unmodified_since_stale_is_412(client: TestClient) -> None:
    """无 If-Match 但 IUS 可解析且 < LM → 412。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-Unmodified-Since": "Tue, 14 Nov 2023 22:13:19 GMT"},
    )
    assert response.status_code == 412
    assert response.json()["code"] == "PRECONDITION_FAILED"
    _assert_cache_headers(response)


def test_if_unmodified_since_fresh_passes(client: TestClient) -> None:
    """IUS ≥ LM → 放行 200。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-Unmodified-Since": "Tue, 14 Nov 2023 22:13:20 GMT"},
    )
    assert response.status_code == 200


def test_if_unmodified_since_garbage_passes(client: TestClient) -> None:
    """IUS 解析失败（NaN）→ 跳过，不判 412。"""
    response = client.get(
        "/files/probe.bin", headers={"If-Unmodified-Since": "not-a-date"}
    )
    assert response.status_code == 200


# ── 格 8-13：Range/416 族 ────────────────────────────────────────────


def test_single_range_is_206(client: TestClient) -> None:
    """单段 → 206 + `Content-Range: bytes s-e/size` + CL=段长。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=0-3"})
    assert response.status_code == 206
    assert response.content == b"ABCD"
    assert response.headers["content-range"] == "bytes 0-3/10"
    assert response.headers["content-length"] == "4"
    _assert_cache_headers(response)


def test_suffix_range_is_206(client: TestClient) -> None:
    """`-4` 后缀 = 最后 4 字节。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=-4"})
    assert response.status_code == 206
    assert response.content == b"GHIJ"
    assert response.headers["content-range"] == "bytes 6-9/10"


def test_range_clamps_to_size(client: TestClient) -> None:
    """`0-999999` 越上界 → 钳到 size-1。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=0-999999"})
    assert response.status_code == 206
    assert response.content == PROBE_CONTENT
    assert response.headers["content-range"] == "bytes 0-9/10"


def test_multi_range_is_full_200(client: TestClient) -> None:
    """**多段 → 200 全量，不是 multipart**（只有单段才进 206）。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=0-1,3-4"})
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT
    assert "content-range" not in response.headers


def test_adjacent_ranges_combine_to_single_206(client: TestClient) -> None:
    """相邻段被合并成单段（`_combine_ranges`）→ 206。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=0-1,2-3"})
    assert response.status_code == 206
    assert response.content == b"ABCD"
    assert response.headers["content-range"] == "bytes 0-3/10"


def test_non_bytes_unit_is_full_200(client: TestClient) -> None:
    """非 bytes 单位：门禁正则 `/^ *bytes=/`（大小写敏感）不认 → 全量 200。"""
    response = client.get("/files/probe.bin", headers={"Range": "items=0-3"})
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT
    assert "content-range" not in response.headers


def test_space_before_equals_is_full_200(client: TestClient) -> None:
    """`bytes =0-1`：`=` 前有空格 → 正则不认 → 全量 200。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes =0-1"})
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_empty_range_is_416(client: TestClient) -> None:
    """`bytes=`（空）→ 无可满足段（-1）→ 416。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes="})
    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */10"


def test_garbage_range_is_416(client: TestClient) -> None:
    """`bytes=abc` → -1 → 416。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=abc"})
    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */10"


def test_out_of_bounds_range_is_416(client: TestClient) -> None:
    """`bytes=999999-`：start 越界 → continue 掉 → -1 → 416。"""
    response = client.get("/files/probe.bin", headers={"Range": "bytes=999999-"})
    assert response.status_code == 416
    assert response.headers["content-range"] == "bytes */10"


def test_416_wire_shape(client: TestClient) -> None:
    """416 出网：四个缓存头 + `Content-Range: bytes */10` + JSON 体 + CT。

    416 时四个缓存头照常带（`_cache_headers`）、`Content-Range` 为 `bytes */<size>`
    （`_range_not_satisfiable_response`）、体走错误体约定 `{code, message}`。
    """
    response = client.get("/files/probe.bin", headers={"Range": "bytes=999999-"})
    assert response.status_code == 416
    assert response.json() == {
        "code": "RANGE_NOT_SATISFIABLE",
        "message": "Range Not Satisfiable",
    }
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.headers["content-range"] == "bytes */10"
    assert response.headers["content-length"] == str(len(response.content))
    _assert_cache_headers(response)


def test_if_range_etag_substring(client: TestClient) -> None:
    """If-Range 值含 `"` → ETag 路径：**子串匹配**（不是等值）。

    方向钉死：是**响应 etag**（弱形式 `W/"a-18bcfe56800"`）必须作为子串出现在
    If-Range 值里。客户端回显收到的弱 etag → 新鲜 → 206；带后缀的怪值也新鲜
    （子串不是等值）。
    """
    fresh = client.get(
        "/files/probe.bin",
        headers={"Range": "bytes=0-3", "If-Range": EXPECTED_ETAG},
    )
    assert fresh.status_code == 206
    assert fresh.content == b"ABCD"

    substring = client.get(
        "/files/probe.bin",
        headers={"Range": "bytes=0-3", "If-Range": EXPECTED_ETAG + "x"},
    )
    assert substring.status_code == 206
    assert substring.content == b"ABCD"


# ── ★ 同名请求头的合并：按名字分档，不是"一律并" ──────────────────────
#
# 同名头按名字分四档合并（合并实现：`media_files._merge_duplicate_headers`）：
#   ① `set-cookie` → 数组（留多条）；　② `cookie` → `"; "` 拼；
#   ③ 18 个名字（age / authorization / content-length / content-type / etag / expires /
#      from / host / **if-modified-since** / **if-unmodified-since** / last-modified /
#      location / max-forwards / proxy-authorization / referer / retry-after / server /
#      user-agent）→ **第一条胜出、其余丢弃**；
#   ④ 其余（含 `range` / `if-range` / `if-match` / `if-none-match` / `cache-control`）
#      → `", "` 拼成一条。
# 若只看第一条（`Headers.get` 的语义），④ 那一档会判错、③ 那一档恰好同结局。
# 合并落在共享入口 `_serve_static_file` 的第一句（`_merge_duplicate_headers`），
# 所以下面每一格都是**多条路由共用**的判据。


def test_重复IfNoneMatch_并成一条后命中_304(client: TestClient) -> None:
    """★ 格 C（`If-None-Match` 不符 + 相符）→ 并成 `'"nope", W/"a-…"'` ⇒ 命中 ⇒ **304**。

    判据链：合并后的串按空格/逗号切 token、**逐 token** 弱比较，第二条命中就够。
    **牙齿**：把合并删掉（回到"只取第一条"）→ 这一格变 **200**。
    """
    response = client.get(
        "/files/probe.bin",
        headers=[("If-None-Match", '"nope"'), ("If-None-Match", EXPECTED_ETAG)],
    )
    assert response.status_code == 304
    assert response.content == b""


def test_重复IfMatch_星加不符_412(client: TestClient) -> None:
    """★ 格 B（`If-Match` `*` + 不符）→ 并成 `'*, "nope"'` ⇒ 整串不等于 `*`
    ⇒ 逐 token 全失配 ⇒ **412**。

    **牙齿**：只取第一条（`*`）→ `*` 短路恒过 ⇒ **200**。
    这一格还钉住"并的是两条、顺序照发送序"：反过来（`"nope"` 在前）两边都是 412。
    """
    response = client.get(
        "/files/probe.bin", headers=[("If-Match", "*"), ("If-Match", '"nope"')]
    )
    assert response.status_code == 412
    assert response.json()["code"] == "PRECONDITION_FAILED"


def test_重复IfRange_不符加相符_206(client: TestClient) -> None:
    """★ 格 A（`If-Range` 不符 + 相符，+ `Range`）→ 并成一条 ⇒ 响应 etag 是其子串
    ⇒ **新鲜** ⇒ 单段 **206**（子串匹配，不是等值）。

    **牙齿**：只取第一条（`"nope"`）→ 子串不含 etag ⇒ 过期 ⇒ 区间判定作废
    （`_RANGE_STALE`）⇒ **200 全量**。
    """
    response = client.get(
        "/files/probe.bin",
        headers=[
            ("Range", "bytes=0-3"),
            ("If-Range", '"nope"'),
            ("If-Range", EXPECTED_ETAG),
        ],
    )
    assert response.status_code == 206
    assert response.content == b"ABCD"
    assert response.headers["content-range"] == f"bytes 0-3/{PROBE_SIZE}"


def test_重复CacheControl_第二条no_cache压过命中_200(client: TestClient) -> None:
    """★ 格 D（`Cache-Control` 非 no-cache + `no-cache`，配 IMS 命中）→ 并成
    `"max-age=10, no-cache"` ⇒ no-cache 正则命中 ⇒ **恒不新鲜** ⇒ **200 全量**。

    **牙齿**：只取第一条（`max-age=10`）→ 正则不命中 ⇒ IMS 新鲜 ⇒ **304**（红）。
    这一格是"同名头"族里**条件头之外**的那一格（`cache-control` 也在 `", "` 那一档）。
    """
    response = client.get(
        "/files/probe.bin",
        headers=[
            ("If-Modified-Since", EXPECTED_LAST_MODIFIED),
            ("Cache-Control", "max-age=10"),
            ("Cache-Control", "no-cache"),
        ],
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_重复Range头_并成一条后_200全量(client: TestClient) -> None:
    """★ 重复 `Range` 两段：并成 `"bytes=0-1, bytes=5-7"` ⇒ **两段** ⇒ **200 全量**。

    只取第一条 → 单段 → **206**。**牙齿**：合并退回任何单条路由（或只留在视频路由上）
    → 这一格变 **206**。

    ⚠️ 第二段的 `bytes=` 前缀会被 `_parse_js_int(" bytes=5")` 读成 NaN ⇒ 按
    **后缀式**算成 `size-7 … size-1`（= `3-9`）——所以这里选 `5-7`：派生的第二段与 `0-1`
    **不相邻**，仍是两段。选 `bytes=6-8`（派生 `2-9`）就会与 `0-1` 相邻而被合并成
    `0-9` ⇒ 单段 206。**这不是缺陷，是 `_parse_byte_range` + `_combine_ranges` 的既有规则**
    （同族判别格见 `tests/server/test_video_stream_routes.py` 的
    `test_重复Range头_按Node的合并语义判` 的 ③/④ 两格，别"顺手修好"）。
    """
    response = client.get(
        "/files/probe.bin", headers=[("Range", "bytes=0-1"), ("Range", "bytes=5-7")]
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT
    assert "content-range" not in response.headers


def test_重复IfModifiedSince_取第一条_304(client: TestClient) -> None:
    """★ **反向格**（不合并名单）：`If-Modified-Since` 在名单里 ⇒ 取**第一条**
    （未来那条）⇒ 新鲜 ⇒ **304**。这一档不合并。

    **牙齿**（诚实交代）：这一格钉的是**结局**——若 `_parse_http_date` 收紧成 `Date.parse` 的判据
    （逗号串 → NaN），而这一档又被并了起来，它就会变 **200**。但**在本实现里**"把这一档
    也并起来"这个错**出网看不见**：日期解析器对逗号串**取前导日期**（实测
    `"Tue, 14 Nov 2023 22:13:21 GMT, …19 GMT"` → `1700000001`；JS `Date.parse` 给 NaN）
    ⇒ 并完仍读作第一条。分档表的直接钉子是下面那条白盒用例
    `test_同名头_分档与运行时一致`（③ 档的短路被改成合并时只有它会红）。
    """
    response = client.get(
        "/files/probe.bin",
        headers=[
            ("If-Modified-Since", "Tue, 14 Nov 2023 22:13:21 GMT"),
            ("If-Modified-Since", "Tue, 14 Nov 2023 22:13:19 GMT"),
        ],
    )
    assert response.status_code == 304


def test_重复IfUnmodifiedSince_取第一条_412(client: TestClient) -> None:
    """★ **反向格**（不合并名单）：`If-Unmodified-Since` 也在名单里 ⇒ 取**第一条**
    （旧的那条）⇒ LM > IUS ⇒ **412**。

    **牙齿**（诚实交代）：同上一格——结局由"取第一条"给出；把这一档并起来在本实现里
    **出网看不见**（逗号串被读作前导日期），分档表的直接钉子见白盒用例。
    """
    response = client.get(
        "/files/probe.bin",
        headers=[
            ("If-Unmodified-Since", "Tue, 14 Nov 2023 22:13:19 GMT"),
            ("If-Unmodified-Since", "Tue, 14 Nov 2023 22:13:21 GMT"),
        ],
    )
    assert response.status_code == 412


def test_同名头_分档与运行时一致() -> None:
    """★ **分档表本身**（白盒，不经过 HTTP）：同名头合并的四档逐档钉住。

    | 档 | 名字 | 期望 |
    |---|---|---|
    | ② | `cookie` | `"a=1; b=2"`（`"; "`） |
    | ③ | `if-modified-since` / `if-unmodified-since` / `etag` / `host` | **只剩第一条** |
    | ④ | `range` / `if-none-match` / `cache-control` | `", "` 拼成一条 |
    | ① | `set-cookie` | 留**两条**（数组形状） |
    | — | 单条的名字（`user-agent`）与没有同名头时 | 一个字节都不动 |

    **牙齿**：把 ③ 那一档也并起来（把 `_merged_header_value` 里那个 `in` 判断短路掉）
    → `if-modified-since` / `if-unmodified-since` / `etag` / `host` 四行断言立刻红。
    前两条 HTTP 用例抓不到这个错（见那两条的"诚实交代"），所以这一格是 ③ 档唯一的钉子。
    """
    headers = [
        (b"if-modified-since", b"Tue, 14 Nov 2023 22:13:21 GMT"),
        (b"if-modified-since", b"Tue, 14 Nov 2023 22:13:19 GMT"),
        (b"if-unmodified-since", b"Tue, 14 Nov 2023 22:13:19 GMT"),
        (b"if-unmodified-since", b"Tue, 14 Nov 2023 22:13:21 GMT"),
        (b"etag", b'W/"a"'),
        (b"etag", b'W/"b"'),
        (b"host", b"a.example"),
        (b"host", b"b.example"),
        (b"range", b"bytes=0-1"),
        (b"range", b"bytes=5-7"),
        (b"if-none-match", b'"x"'),
        (b"if-none-match", b'"y"'),
        (b"cache-control", b"max-age=10"),
        (b"cache-control", b"no-cache"),
        (b"cookie", b"a=1"),
        (b"cookie", b"b=2"),
        (b"set-cookie", b"s=1"),
        (b"set-cookie", b"s=2"),
        (b"user-agent", b"probe/1.0"),
    ]
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/files/probe.bin",
            "query_string": b"",
            "headers": list(headers),
        }
    )

    media_files._merge_duplicate_headers(request)

    merged: dict[bytes, list[bytes]] = {}
    for name, value in request.scope["headers"]:
        merged.setdefault(name, []).append(value)

    # ③ 不合并名单：第一条胜出、其余丢弃。
    assert merged[b"if-modified-since"] == [b"Tue, 14 Nov 2023 22:13:21 GMT"]
    assert merged[b"if-unmodified-since"] == [b"Tue, 14 Nov 2023 22:13:19 GMT"]
    assert merged[b"etag"] == [b'W/"a"']
    assert merged[b"host"] == [b"a.example"]
    # ④ 其余：`", "` 拼成一条（**顺序照发送序**）。
    assert merged[b"range"] == [b"bytes=0-1, bytes=5-7"]
    assert merged[b"if-none-match"] == [b'"x", "y"']
    assert merged[b"cache-control"] == [b"max-age=10, no-cache"]
    # ② cookie 用 `"; "`。
    assert merged[b"cookie"] == [b"a=1; b=2"]
    # ① set-cookie 是**数组** ⇒ scope 里就该留两条。
    assert merged[b"set-cookie"] == [b"s=1", b"s=2"]
    # 单条的名字一个字节都不动（大小写也照原样）。
    assert merged[b"user-agent"] == [b"probe/1.0"]
    # 位置照第一次出现的地方：首键没被挪到后面。
    assert request.scope["headers"][0][0] == b"if-modified-since"

    # 没有同名头时：连列表对象都不换（"一个字节都不动"）。
    single = [(b"range", b"bytes=0-1")]
    untouched = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/files/probe.bin",
            "query_string": b"",
            "headers": single,
        }
    )
    media_files._merge_duplicate_headers(untouched)
    assert untouched.scope["headers"] is single


def test_if_range_strong_form_is_stale(client: TestClient) -> None:
    """★ 方向格：`If-Range: "a-18bcfe56800"`（强形式）**不含**响应弱 etag
    `W/"a-18bcfe56800"` → 过期 → 200 全量（子串匹配）。"""
    response = client.get(
        "/files/probe.bin",
        headers={"Range": "bytes=0-3", "If-Range": '"a-18bcfe56800"'},
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_if_range_etag_substring_miss_is_200(client: TestClient) -> None:
    """If-Range 子串不含当前 etag → 过期（`_RANGE_STALE`）→ 全量 200。"""
    response = client.get(
        "/files/probe.bin",
        headers={"Range": "bytes=0-3", "If-Range": '"deadbeef"'},
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


def test_if_range_date_path(client: TestClient) -> None:
    """If-Range 无 `"` → 日期路径：`Date.parse(LM) <= Date.parse(If-Range)`。"""
    fresh = client.get(
        "/files/probe.bin",
        headers={
            "Range": "bytes=0-3",
            "If-Range": "Tue, 14 Nov 2023 22:13:20 GMT",
        },
    )
    assert fresh.status_code == 206
    assert fresh.content == b"ABCD"

    stale = client.get(
        "/files/probe.bin",
        headers={
            "Range": "bytes=0-3",
            "If-Range": "Tue, 14 Nov 2023 22:13:19 GMT",
        },
    )
    assert stale.status_code == 200
    assert stale.content == PROBE_CONTENT


def test_stale_if_range_overrides_unsatisfiable(client: TestClient) -> None:
    """★ 边界格：`bytes=abc`（-1）+ If-Range 过期 → **200 全量**，不是 416。

    过期判定**无条件覆盖** Range 解析的任何结果（含 -1）：`_serve_static_file` 在
    门禁通过后先看 If-Range 新鲜度，过期就把结果置 `_RANGE_STALE`，`bytes=abc`
    因此不单独走 416。
    """
    response = client.get(
        "/files/probe.bin",
        headers={"Range": "bytes=abc", "If-Range": '"deadbeef"'},
    )
    assert response.status_code == 200
    assert response.content == PROBE_CONTENT


# ── 格 15：HEAD ──────────────────────────────────────────────────────


def test_head_mirrors_get_headers_with_empty_body(client: TestClient) -> None:
    """HEAD → 200 的纯头版：头与 GET 一致（含 CL），体恒空。

    HEAD 走与 GET 相同的处理链，只在出网时省略响应体（JSON 族由
    `_HeadSuppressedJsonResponse` 处理；文件响应由 `FileResponse` 处理）。
    """
    response = client.head("/files/probe.bin")
    assert response.status_code == 200
    assert response.content == b""
    assert response.headers["content-length"] == "10"
    _assert_cache_headers(response)


def test_head_range_is_206_headers_only(client: TestClient) -> None:
    """HEAD + Range → 206 纯头版（CR/CL 与 GET 一致）。"""
    response = client.head("/files/probe.bin", headers={"Range": "bytes=0-3"})
    assert response.status_code == 206
    assert response.content == b""
    assert response.headers["content-range"] == "bytes 0-3/10"
    assert response.headers["content-length"] == "4"


def test_head_with_inm_hit_is_304(client: TestClient) -> None:
    """HEAD + INM 命中 → 304（同一处理链）。"""
    response = client.head(
        "/files/probe.bin", headers={"If-None-Match": EXPECTED_ETAG}
    )
    assert response.status_code == 304
    assert response.content == b""


def test_head_with_if_match_mismatch_is_412_headers_only(client: TestClient) -> None:
    """HEAD + If-Match 不符 → 412 纯头版：头（含 CL）与 GET 一致，体被摘。

    出网层对 HEAD 一律不送体：处理链照常走完，体在 JSON 响应写出时省略
    （`_HeadSuppressedJsonResponse`）。
    """
    response = client.head("/files/probe.bin", headers={"If-Match": '"deadbeef"'})
    assert response.status_code == 412
    assert response.content == b""
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.headers["content-length"] == str(
        len('{"code":"PRECONDITION_FAILED","message":"前置条件失败"}'.encode("utf-8"))
    )


# ── 格 16：组合格 ────────────────────────────────────────────────────


def test_conditional_wins_over_range(client: TestClient) -> None:
    """INM 命中 + Range → **304**（不是 206）：条件请求判在 Range 之前。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-None-Match": EXPECTED_ETAG, "Range": "bytes=0-3"},
    )
    assert response.status_code == 304
    assert response.content == b""
    assert "content-range" not in response.headers

    # 不可满足段（416 那条是**提前 return** 的）：INM 命中照样 304，不能先给 416。
    unsatisfiable = client.get(
        "/files/probe.bin",
        headers={"If-None-Match": EXPECTED_ETAG, "Range": "bytes=abc"},
    )
    assert unsatisfiable.status_code == 304
    assert unsatisfiable.content == b""


def test_precondition_wins_over_freshness(client: TestClient) -> None:
    """If-Match 不符 + INM 命中 → **412**：precondition 先行。"""
    response = client.get(
        "/files/probe.bin",
        headers={"If-Match": '"deadbeef"', "If-None-Match": EXPECTED_ETAG},
    )
    assert response.status_code == 412
    assert response.json()["code"] == "PRECONDITION_FAILED"

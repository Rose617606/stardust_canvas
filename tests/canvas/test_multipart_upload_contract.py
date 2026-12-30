"""`canvas/multipart_upload.py` 的 golden 对照。

fixture（`tests/fixtures/multipart_upload_cases.json`）由一次性生成器产出；
本文件逐条喂现解析器 `parse_multipart_upload`，归一化后与 expected
**全等**（甲案零行为差异——不设 expected-divergence 白名单）。

fixture 的 `parts_b64` 是请求体按 chunk 切开的 base64（覆盖跨 chunk 的流式状态机）；
`limits_override.file_size_limit` 是文件大小判定点的等价缩小（生成与回放都改
同一个常量的数值；常量名随改名从旧名变为 `_MULTIPART_FILE_SIZE_LIMIT`）。

file 格的 `content_sha256` / `tmp_exists_after` 钉落盘收尾：成功路径临时文件留给
调用方（本测试在 finally 里清理）；错误路径由解析器删除。`mapped` 是错误经
`upload_error_to_exception` → `build_asset_center_error_body` 后的信封三键。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
from typing import Any, AsyncIterator

import pytest

from canvas.asset_center import multipart_upload
from canvas.asset_center.error_envelope import build_asset_center_error_body

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_GOLDEN = json.loads(
    (_FIXTURES / "multipart_upload_cases.json").read_text(encoding="utf-8")
)
_CASES = _GOLDEN["cases"]


async def _feed(chunks: list[bytes]) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


def _normalize_file(outcome: Any) -> dict[str, Any] | None:
    file = outcome.file
    if file is None:
        return None
    exists = os.path.exists(file.path)
    sha = None
    if exists:
        with open(file.path, "rb") as handle:
            sha = hashlib.sha256(handle.read()).hexdigest()
    return {
        "fieldname": file.fieldname,
        "originalname": file.originalname,
        "encoding": file.encoding,
        "mimetype": file.mimetype,
        "size": file.size,
        "content_sha256": sha,
        "tmp_exists_after": exists,
    }


def _normalize_error(outcome: Any) -> dict[str, Any] | None:
    error = outcome.error
    if error is None:
        return None
    return {
        "code": error.code,
        "message": error.message,
        "field_name": error.field_name,
        "filename": error.filename,
    }


def _normalize_mapped(outcome: Any) -> dict[str, Any] | None:
    if outcome.error is None:
        return None
    exception = multipart_upload.upload_error_to_exception(outcome.error)
    body = build_asset_center_error_body(exception)
    return {"status": body["httpStatus"], "body": body}


def test_contract_语料覆盖完整() -> None:
    """改坏：语料被删格/换 ID → 覆盖断言红（成功路径全语料＋红线错误体逐字）。"""
    ids = [case["id"] for case in _CASES]
    assert len(ids) == len(set(ids)) >= 25
    required = {
        "success-single-field",
        "success-single-file",
        "success-field-and-file",
        "success-empty-file",
        "success-empty-filename-skip",
        "success-unicode-filename-utf8-bytes",
        "success-percent22-filename",
        "success-forward-slash-path-basename",
        "success-backslash-path-basename",
        "success-filename-star-utf8",
        "success-file-size-threshold-at-limit",
        "redline-file-size-threshold-plus-one",
        "redline-missing-boundary",
        "redline-two-files-too-many-files",
        "redline-65-fields-too-many-fields",
        "redline-parts-over-limit-too-many-parts",
        "redline-field-value-too-long",
        "redline-malformed-header",
        "redline-wrong-field-name-quirk",
        "redline-multipart-mixed-unsupported",
        "redline-eof-without-epilogue",
    }
    assert required <= set(ids)


@pytest.mark.parametrize("case", _CASES, ids=[case["id"] for case in _CASES])
def test_multipart_upload_与_cases_逐条相等(
    case: dict[str, Any], monkeypatch: Any
) -> None:
    """改坏：任一格行为偏离生成时（字段/错误/信封/落盘 SHA）→ 该条红。"""
    override = case.get("limits_override")
    if override is not None:
        assert set(override) == {"file_size_limit"}
        monkeypatch.setattr(
            multipart_upload, "_MULTIPART_FILE_SIZE_LIMIT", override["file_size_limit"]
        )
    chunks = [base64.b64decode(part) for part in case["parts_b64"]]
    outcome = asyncio.run(
        multipart_upload.parse_multipart_upload(
            case["content_type"], case["has_body_hint"], _feed(chunks)
        )
    )
    try:
        actual = {
            "file": _normalize_file(outcome),
            "error": _normalize_error(outcome),
            "mapped": _normalize_mapped(outcome),
        }
        assert actual == case["expected"]
    finally:
        if outcome.file is not None and os.path.exists(outcome.file.path):
            os.unlink(outcome.file.path)

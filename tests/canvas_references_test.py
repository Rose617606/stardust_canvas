r"""引用三条路由的判据（`src/canvas/canvas_references.py` + `src/server/routers/canvas_references.py`）。

## 期望值

期望值以字面量常量钉在本文件里（`_DETECT_CASES`、`_THUMB_WIDTH_CASES`）；
`JS_PATH_EXTNAME_CASES` 在 `src/canvas/asset_center/helpers.py`。每条断言都能在
Python 侧直接复核。

## 两处降级与一条已登记的行为差

1. `ProjectReferenceSource.resolve` 在本宿主恒抛（项目索引不在这边）；
   `check_availability` 的 catch 把非 `ENOENT` 的错误塌成 `unavailable`，
   `ENOENT` 记 `missing`；目录 / 缺失文件则由常规文件判据直接记 `missing`。
2. `probe_image_dimensions` 恒回 `None`，图片元数据只剩 `file_size`；
   `_probe_media` 在 ffmpeg 缺席时抛 `FfmpegUnavailableError`，被
   `probe_metadata` 的裸 catch 吞掉。
3. `text_units.slice_text` 在一个代理对中间切断时，JS 留**半个代理**、我们按
   `errors="ignore"` 把那一半丢掉（`src/canvas/text_units.py` 模块头已登记）：

| 输入 | JS `slice(0, 256)` | 我们 |
|---|---|---|
| `"a" + "😀"×128` 取 `slice(0, 256)` | `"a" + "😀"×127 + "\ud83d"`（`length` 256） | `"a" + "😀"×127`（`length` 255） |

判别在第十二节那条已知行为差的用例——**它钉的是"我们知道自己少"**
（`text_units.py` 模块头已登记，改它不在本文件范围内）。

## 这一层管什么、不管什么

- **管**：三条路由的线上形状（状态码、错误体三格、响应头）、服务层每一个分支、
  两个引用源（一个落地、一个判死）。
- **不管**：`app.py` 的接线——现已接线，`client` 夹具不再自己 `include_router`，
  所以本文件的用例同时为 `app.py` 上 `canvas_references_router` /
  `asset_center_router` 的接线背书。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from canvas.asset_center.helpers import (
    JS_PATH_EXTNAME_CASES,
    path_extname,
)
from canvas.canvas_references import (
    CANVAS_REFERENCE_API,
    CANVAS_REFERENCE_MATERIALIZED_DIR,
    MAX_REFERENCES_PER_RESOLVE,
    REFERENCE_KINDS,
    SEARCH_QUERY_MAX_CHARS,
    SOURCE_LINK_HASH_PREFIX_CHARS,
    SUBJECT_SEARCH_LIMIT,
    CanvasReferences,
    FfmpegUnavailableError,
    InvalidReferenceIdentityError,
    InvalidReferencesError,
    ProjectReferenceIndexUnavailableError,
    ProjectReferenceSource,
    ReferenceUnavailableError,
    SubjectLibraryUnavailableError,
    SubjectReferenceSource,
    _reference_kind,
)
from canvas.group_execution import (
    canvas_reference_identity,
    map_canvas_direct_reference,
)
from canvas.media_file_types import detect_file_type
from canvas.vault_store import VaultStore
from server.app import create_app
from server.routers.canvas_references import (
    CACHE_CONTROL_NO_STORE,
    CONTENT_PATH,
    INCLUDE_METADATA_TRUE,
    REFERENCE_UNAVAILABLE_CODE,
    RESOLVE_PATH,
    SEARCH_PATH,
    _map_references,
    _thumbnail_width,
    router as canvas_references_router,
)
from server.routers.asset_center import router as asset_center_router

# ══════════════════════════════════════════════════════════════════════
# 一、协议常量
# ══════════════════════════════════════════════════════════════════════


def test_协议常量逐字() -> None:
    """`CANVAS_REFERENCE_API` 的三条路径 + 物化目录常量（`src/canvas/canvas_references.py`）。

    改坏了怎么红：把 `search` 的值改一个字符 → 第一条断言红；三条路由的**线上路径**
    全来自这张表，所以这一条同时是"路径没写错"的判别格。
    """
    assert CANVAS_REFERENCE_API == {
        "search": "/api/canvas-references/search",
        "resolve": "/api/canvas-references/resolve",
        "content": "/api/canvas-references/content",
    }
    assert CANVAS_REFERENCE_MATERIALIZED_DIR == ".stardust/canvas-references"
    # 控制器与路由层用的三个路径常量直接取自这张表（同一个值，两处命名）
    assert (SEARCH_PATH, RESOLVE_PATH, CONTENT_PATH) == (
        CANVAS_REFERENCE_API["search"],
        CANVAS_REFERENCE_API["resolve"],
        CANVAS_REFERENCE_API["content"],
    )


def test_三个上限逐字() -> None:
    """`SEARCH_QUERY_MAX_CHARS` 256 / `MAX_REFERENCES_PER_RESOLVE` 100 /
    `SUBJECT_SEARCH_LIMIT` 50 与四个字面量常量（`src/canvas/canvas_references.py`、
    `src/server/routers/canvas_references.py`）。"""
    assert SEARCH_QUERY_MAX_CHARS == 256
    assert MAX_REFERENCES_PER_RESOLVE == 100
    assert SUBJECT_SEARCH_LIMIT == 50
    assert SOURCE_LINK_HASH_PREFIX_CHARS == 16
    assert INCLUDE_METADATA_TRUE == "true"
    assert CACHE_CONTROL_NO_STORE == "no-store"
    assert REFERENCE_UNAVAILABLE_CODE == "REFERENCE_UNAVAILABLE"
    # 五个 kind（`REFERENCE_KINDS`；校验见 `canvas/group_execution.py` 的
    # `map_canvas_direct_reference`）
    assert REFERENCE_KINDS == ("image", "video", "audio", "text", "other")


# ══════════════════════════════════════════════════════════════════════
# 二、`path.extname` 收编（55 例语料在 `canvas/asset_center/helpers.py`）
# ══════════════════════════════════════════════════════════════════════


def test_路径扩展名_收编后_55例逐字对实跑Node() -> None:
    """`JS_PATH_EXTNAME_CASES`（`src/canvas/asset_center/helpers.py`）的条目数与
    逐条判据（win32 语义）。

    ⚠️ **条目数是 55**：55 个输入**无重复**（第二条断言逐条检查），这里按量出来的
    数钉。**没有去改别人的文件**。

    改坏了怎么红：把 `path_extname` 换成 `os.path.splitext(p)[1]` →
    `("..foo", ".foo")` 与 `("...", ".")` 两格红（下一条单独钉这两格）。
    """
    assert len(JS_PATH_EXTNAME_CASES) == 55
    assert len({value for value, _ in JS_PATH_EXTNAME_CASES}) == 55
    for value, expected in JS_PATH_EXTNAME_CASES:
        assert path_extname(value) == expected, value


def test_路径扩展名_与_splitext_分叉的两格() -> None:
    """node:path 的那条守卫 vs `os.path.splitext`：只有"点在 basename 首位且是最后一个点"
    才当整名（`.gitignore`）。

    改坏了怎么红：换成 `splitext` → 这两格红（其余 53 格两个实现同结果）。
    """
    assert os.path.splitext("..foo")[1] == ""
    assert path_extname("..foo") == ".foo"
    assert os.path.splitext("...")[1] == ""
    assert path_extname("...") == "."
    assert path_extname(".gitignore") == ""


def test_路径扩展名_非字符串从宽回空串() -> None:
    """非字符串输入从宽回空串（不抛 TypeError）。"""
    assert path_extname(None) == ""
    assert path_extname(7) == ""


def test_收编欠账_asset_preview里还留着一份() -> None:
    """`path_extname` 的家是 `src/canvas/asset_center/helpers.py`，但
    `src/canvas/asset_preview.py` 里那一份还在——这是一笔**欠账**。

    那一份换成 `from canvas.asset_center.helpers import path_extname` 之后，
    **这一条会红**——那一刻把它删掉，别改它。
    """
    source = (
        Path(__file__).resolve().parents[1] / "src" / "canvas" / "asset_preview.py"
    ).read_text(encoding="utf-8")
    assert "def path_extname(" in source


# ══════════════════════════════════════════════════════════════════════
# 三、`detect_file_type` → 引用 kind（10 例）
# ══════════════════════════════════════════════════════════════════════

# 左 = `detect_file_type` 的输出，右 = `_reference_kind` 塌成五类之后的结果。
_DETECT_CASES: tuple[tuple[str, str, str], ...] = (
    ("a.png", "image", "image"),
    ("a.mp4", "video", "video"),
    ("a.mp3", "audio", "audio"),
    ("a.txt", "text", "text"),
    ("a.pdf", "file", "other"),
    ("a.docx", "file", "other"),
    ("a.htable", "file", "other"),
    ("noext", "file", "other"),
    ("A.PNG", "image", "image"),
    ("a.b/c", "file", "other"),
)


@pytest.mark.parametrize("name,detected,kind", _DETECT_CASES)
def test_引用kind_塌成五类(name: str, detected: str, kind: str) -> None:
    """用的是 `src/canvas/media_file_types.py` 的 `detect_file_type`（`EXT_TYPE_MAP`），
    不是 `src/canvas/vault.py` 的 `detect_file_type`（`_MEDIA_TYPE_BY_EXTENSION`）——
    两张表在 `.svg` / `.json` / `.pdf` 一族上不同（见 `media_file_types.py` 模块头）。

    改坏了怎么红：把 `media_file_types.detect_file_type` 换成
    `vault.detect_file_type` → 这 10 例同结果（两表在这些扩展名上一致）；两表
    分叉的扩展名收进本表就会红；把 `_reference_kind` 的塌陷去掉 → 右边那列全红。
    """
    assert detect_file_type(name) == detected
    assert _reference_kind(name) == kind


# ══════════════════════════════════════════════════════════════════════
# 四、`SubjectReferenceSource`
# ══════════════════════════════════════════════════════════════════════

ENTITY = {"id": "ent-1", "name": "小猫", "type": "character", "description": "一只猫"}


class _Subjects:
    """`AssetCenter` 的两个原语（**桩只负责给数据**，判据全在被测件里）。"""

    def __init__(self, *, present: bool = True) -> None:
        self.present = present
        self.list_entities_options: Any = None

    def list_entities(self, options: Any) -> list[dict[str, Any]]:
        self.list_entities_options = options
        if not self.present:
            return []
        if "q" in options and not options["q"]:
            return []
        return [ENTITY]

    def resolve_entity_with_attachments(self, entity_id: str) -> Any:
        if not self.present or entity_id != "ent-1":
            return None
        return {
            "entity": ENTITY,
            "attachments": [dict(row) for row in _ATTACHMENT_ROWS],
            "rootPath": self.root,
        }


class _Bundle:
    def __init__(self, *, present: bool = True) -> None:
        self.present = present
        self.options: Any = None

    def get_bundle(self, require_write: bool = False) -> Any:
        self.options = {"requireWrite": require_write}
        return {"rootPath": "/root"} if self.present else None


# 四个附件，覆盖 kind 塌陷的三格（image / text / other×2）
_ATTACHMENT_ROWS: tuple[dict[str, Any], ...] = (
    {"id": "att-img", "entityId": "ent-1", "kind": "image", "blobPath": "attachments/a1.png",
     "originalFilename": "a1.png", "byteSize": 9, "ord": 0, "meta": {}},
    {"id": "att-pdf", "entityId": "ent-1", "kind": "document", "blobPath": "attachments/a2.pdf",
     "originalFilename": "a2.pdf", "byteSize": 9, "ord": 1, "meta": {}},
    {"id": "att-txt", "entityId": "ent-1", "kind": "text", "blobPath": "attachments/缺失name.txt",
     "originalFilename": "缺失name.txt", "byteSize": 3, "ord": 2, "meta": {}},
    {"id": "att-dir", "entityId": "ent-1", "kind": "document", "blobPath": "attachments/dir-blob",
     "originalFilename": "dir-blob", "byteSize": 0, "ord": 3, "meta": {}},
)

# `js_path_join` 在 win32 上把正斜杠也当分隔符：`js_path_join("/root", "blobs/a1.png")`
# = `"\\root\\blobs\\a1.png"`，**不是** POSIX 形状的 `/root/blobs/a1.png`。
_JOINED_PREFIX = "\\root\\attachments\\"

# `search` 返回项的字面量形状（键序也是判据）。
_SEARCH_ENTITY: dict[str, Any] = {
    "id": "ent-1",
    "name": "小猫",
    "source": "subject",
    "entityType": "character",
    "references": [
        {"source": "subject", "scope": "ent-1", "id": "att-img", "name": "a1.png",
         "subjectName": "小猫", "kind": "image"},
        {"source": "subject", "scope": "ent-1", "id": "att-pdf", "name": "a2.pdf",
         "subjectName": "小猫", "kind": "other"},
        {"source": "subject", "scope": "ent-1", "id": "att-txt", "name": "缺失name.txt",
         "subjectName": "小猫", "kind": "text"},
        {"source": "subject", "scope": "ent-1", "id": "att-dir", "name": "dir-blob",
         "subjectName": "小猫", "kind": "other"},
    ],
}


@pytest.fixture
def subjects() -> _Subjects:
    source = _Subjects()
    source.root = "/root"  # type: ignore[attr-defined]
    return source


def test_搜主体_键序与内容逐字(subjects: _Subjects) -> None:
    """`search` 返回项的字面量比对（键序也是形状的一部分）。

    改坏了怎么红：`entityType` 取 `entity["type"]` 写成常量 → 红；
    `references` 的键序换成 `id` 在前 → **字典比较不看键序**，这条不红——
    键序由下一条单独钉（下一条只比键序）。
    """
    result = SubjectReferenceSource(subjects, _Bundle()).search("")
    assert result == [_SEARCH_ENTITY]


def test_搜主体_键序逐字(subjects: _Subjects) -> None:
    """`search` 返回项与引用项的键序。"""
    item = SubjectReferenceSource(subjects, _Bundle()).search("")[0]
    assert list(item) == ["id", "name", "source", "entityType", "references"]
    assert list(item["references"][0]) == [
        "source", "scope", "id", "name", "subjectName", "kind",
    ]


def test_搜主体_空串不落_q_键(subjects: _Subjects) -> None:
    """空查询不落 `q` 键：`is_truthy(query)` 为假时不写 `q`
    （`SubjectReferenceSource.search`）。

    改坏了怎么红：写成 `options["q"] = query`（无条件落键）→ 第一条断言红；
    写成 `if query is not None` → 空串那一格红。
    """
    service = SubjectReferenceSource(subjects, _Bundle())
    service.search("")
    assert subjects.list_entities_options == {"limit": 50}
    service.search("猫")
    assert subjects.list_entities_options == {"limit": 50, "q": "猫"}
    assert SUBJECT_SEARCH_LIMIT == 50


def test_搜主体_实体不在就整个丢掉(subjects: _Subjects) -> None:
    """实体解析不出来时整条丢掉（`continue`），不产出空壳。

    改坏了怎么红：把 `continue` 换成 `references=[]` 的壳 → 断言红。
    """
    subjects.resolve_entity_with_attachments = lambda entity_id: None  # type: ignore[method-assign]
    assert SubjectReferenceSource(subjects, _Bundle()).search("") == []


def test_snapshot_逐字与键序(subjects: _Subjects) -> None:
    """`snapshot` 的返回形状：`{name, description, attachments}`，
    附件是 `{name, absolutePath, reference}`。"""
    snapshot = SubjectReferenceSource(subjects, _Bundle()).snapshot("ent-1")
    assert snapshot is not None
    assert list(snapshot) == ["name", "description", "attachments"]
    assert snapshot["name"] == "小猫"
    assert snapshot["description"] == "一只猫"
    assert list(snapshot["attachments"][0]) == ["name", "absolutePath", "reference"]
    assert snapshot["attachments"][0]["absolutePath"] == _JOINED_PREFIX + "a1.png"
    assert snapshot["attachments"][0]["reference"] == {
        "source": "subject", "scope": "ent-1", "id": "att-img", "name": "a1.png",
        "subjectName": "小猫", "kind": "image",
    }
    assert len(snapshot["attachments"]) == 4


def test_snapshot_描述缺键或_null_都塌成空串(subjects: _Subjects) -> None:
    """描述为 `None` 或缺键都塌成空串，**空串照给**（`??` 与 `or` 在这一格同结果，
    但判据不同，按 `??` 语义）。

    改坏了怎么红：改成 `str(description)` → 缺键那一格红（`"None"`）。
    """
    service = SubjectReferenceSource(subjects, _Bundle())
    subjects.resolve_entity_with_attachments = lambda entity_id: {  # type: ignore[method-assign]
        "entity": {"id": entity_id, "name": "n", "type": "t"},
        "attachments": [],
        "rootPath": "/root",
    }
    assert service.snapshot("ent-1")["description"] == ""  # type: ignore[index]
    subjects.resolve_entity_with_attachments = lambda entity_id: {  # type: ignore[method-assign]
        "entity": {"id": entity_id, "name": "n", "type": "t", "description": None},
        "attachments": [],
        "rootPath": "/root",
    }
    assert service.snapshot("ent-1")["description"] == ""  # type: ignore[index]


def test_snapshot_库缺席要抛不是回空(subjects: _Subjects) -> None:
    """`SubjectReferenceSource.snapshot` 在 `get_bundle(require_write=False)` 为假时抛
    `SubjectLibraryUnavailableError`。

    改坏了怎么红：把抛改成 `return None` → 那两条断言红（`None` 是"实体不在"
    那一格的出口，两件事不能塌成一件）。
    """
    with pytest.raises(SubjectLibraryUnavailableError) as info:
        SubjectReferenceSource(subjects, _Bundle(present=False)).snapshot("ent-1")
    assert str(info.value) == "主体库不可用"
    # 实体不在是**另一个出口**：回 None
    assert SubjectReferenceSource(subjects, _Bundle()).snapshot("nope") is None


def test_resolve_中间点与_绝对路径(subjects: _Subjects) -> None:
    """`·` 是 U+00B7，`absolutePath` 是 `js_path_join(rootPath, blobPath)`。

    改坏了怎么红：把 `·` 写成 `·` 以外的字符（如 `-`）→ 第一条断言红；
    `js_path_join` 换成字符串相加 → 分隔符那一格红（这里 rootPath 无尾斜杠）。
    """
    resolved = SubjectReferenceSource(subjects, _Bundle()).resolve(
        {"source": "subject", "scope": "ent-1", "id": "att-img", "name": "a1.png",
         "subjectName": "小猫", "kind": "image"}
    )
    assert resolved == {
        "name": "小猫 · a1.png",
        "absolutePath": _JOINED_PREFIX + "a1.png",
    }
    assert "·" in resolved["name"]  # type: ignore[operator]


def test_resolve_三格拒绝(subjects: _Subjects) -> None:
    """source 不是 `subject` 时抛 `InvalidSubjectReferenceError`；附件不在回 `None`；
    实体不在也回 `None`。"""
    service = SubjectReferenceSource(subjects, _Bundle())
    with pytest.raises(Exception) as info:
        service.resolve({"source": "project", "scope": "p", "id": "i", "name": "n",
                         "kind": "image"})
    assert str(info.value) == "Invalid subject reference"
    assert service.resolve({"source": "subject", "scope": "ent-1", "id": "nope",
                            "name": "x", "kind": "other"}) is None
    assert service.resolve({"source": "subject", "scope": "ghost", "id": "att-img",
                            "name": "x", "kind": "image"}) is None


def test_两个方法都用_requireWrite_false(subjects: _Subjects) -> None:
    """两个方法都以 `require_write=False` 取 bundle——只读那一档。

    改坏了怎么红：传 `True` → 断言红（`True` 会去建库，一个读请求不该有写副作用）。
    """
    bundle = _Bundle()
    service = SubjectReferenceSource(subjects, bundle)
    service.snapshot("ent-1")
    assert bundle.options == {"requireWrite": False}
    service.resolve({"source": "subject", "scope": "ent-1", "id": "att-img",
                     "name": "a1.png", "kind": "image"})
    assert bundle.options == {"requireWrite": False}


# ══════════════════════════════════════════════════════════════════════
# 五、`CanvasReferences.check_availability`
# ══════════════════════════════════════════════════════════════════════


class _Workspace:
    def __init__(self, base: Path) -> None:
        self.base = str(base)

    def safe_resolve(self, rel: str) -> str:
        from canvas.asset_center.helpers import js_path_resolve

        return js_path_resolve(self.base, rel)


@pytest.fixture
def tree(tmp_path: Path) -> dict[str, Any]:
    """一棵真目录：`root/attachments/` 里一个真文件 + 一个真目录。"""
    root = tmp_path / "asset-root"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a1.png").write_bytes(b"PNG-BYTES")
    (root / "attachments" / "缺失name.txt").write_bytes(b"TXT")
    (root / "attachments" / "dir-blob").mkdir()
    subjects = _Subjects()
    subjects.root = str(root)  # type: ignore[attr-defined]
    workspace = tmp_path / "ws"
    workspace.mkdir()
    service = CanvasReferences(
        _Workspace(workspace), ProjectReferenceSource(),
        SubjectReferenceSource(subjects, _Bundle()), None,
    )
    return {"root": root, "subjects": subjects, "service": service,
            "workspace": workspace}


def _ref(**kwargs: Any) -> dict[str, Any]:
    mapped = map_canvas_direct_reference(kwargs)
    assert mapped is not None
    return mapped


ENTITY_REF = _ref(source="subject", id="ent-1", scope="ent-1", name="小猫",
                  kind="image", target="entity", subjectName="小猫",
                  attachmentKinds=["image", "text"])
ATT_REF = _ref(source="subject", scope="ent-1", id="att-img", name="a1.png",
               subjectName="小猫", kind="image")
PROJECT_REF = _ref(source="project", scope="demo", id="asset-9", name="x.png",
                   kind="image")


def test_可用性_entity_支_不带元数据(tree: dict[str, Any]) -> None:
    """entity 支不带元数据：回 `{reference, status, name}`。"""
    assert tree["service"].check_availability([ENTITY_REF], None) == [
        {"reference": ENTITY_REF, "status": "available", "name": "小猫"}
    ]


def test_可用性_entity_支_带元数据_media_键要消失(tree: dict[str, Any]) -> None:
    """★ 带元数据的 entity 支：`metadata` 只有 `attachments`，**没有 `media` 键**。

    值为 `None` 的键不出网（`JSON.stringify` 丢掉 `undefined` 的语义；实现见
    `_availability_for_entity`）。写成 `{"media": None}` 会出成 `"media": null`，
    那是**另一个值**。

    改坏了怎么红：把 `metadata` 写成 `{"media": None, "attachments": …}` →
    `"media"` 出现在键集里，第一条断言红。
    """
    result = tree["service"].check_availability(
        [ENTITY_REF], {"include_metadata": True}
    )
    metadata = result[0]["metadata"]
    assert list(metadata) == ["attachments"]  # 没有 media 键
    assert [list(item) for item in metadata["attachments"]] == [
        ["id", "kind", "metadata"],   # a1.png：真文件，画像器缺席 → 只有 file_size
        ["id", "kind"],               # a2.pdf：文件不在 → metadata 键不出现
        ["id", "kind", "metadata"],   # 缺失name.txt：真文件
        ["id", "kind"],               # dir-blob：是个目录 → 同上
    ]
    assert metadata["attachments"][0] == {
        "id": "att-img", "kind": "image", "metadata": {"file_size": 9},
    }
    assert metadata["attachments"][3] == {"id": "att-dir", "kind": "other"}


def test_可用性_entity_支_那四条附件逐格(tree: dict[str, Any]) -> None:
    """一个目录 + 两个真文件（`a2.pdf` 那个夹具文件**没建**）。

    不是常规文件 → `read_metadata` 回 `None` → **键不出现**。
    """
    attachments = tree["service"].check_availability(
        [ENTITY_REF], {"include_metadata": True}
    )[0]["metadata"]["attachments"]
    assert attachments[0]["metadata"] == {"file_size": 9}       # a1.png
    assert attachments[1] == {"id": "att-pdf", "kind": "other"}  # 文件不在
    assert attachments[2]["metadata"] == {"file_size": 3}        # 缺失name.txt
    assert attachments[3] == {"id": "att-dir", "kind": "other"}  # 是个目录


def test_可用性_直接引用_两格(tree: dict[str, Any]) -> None:
    """`name` 取 `SubjectReferenceSource.resolve` 拼出的显示名（`小猫 · a1.png`）。

    带元数据时 `metadata` 是 `{media, attachments}`——`media` 在**这一支**是**有的**
    （与 entity 支相反），`attachments` 恒空表。
    """
    assert tree["service"].check_availability([ATT_REF], None) == [
        {"reference": ATT_REF, "status": "available", "name": "小猫 · a1.png"}
    ]
    with_meta = tree["service"].check_availability(
        [ATT_REF], {"include_metadata": True}
    )
    assert with_meta[0]["metadata"] == {
        "media": {"file_size": 9}, "attachments": [],
    }
    assert list(with_meta[0]["metadata"]) == ["media", "attachments"]


def test_可用性_目录或缺失回_missing(tree: dict[str, Any]) -> None:
    """非普通文件（目录 / 不存在）→ `missing`（`_is_regular_file` 为假）。

    改坏了怎么红：把 `S_ISREG` 换成 `os.path.exists` → 目录那一格从 `missing`
    变 `available`，红。
    """
    dir_ref = _ref(source="subject", scope="ent-1", id="att-dir", name="dir-blob",
                   subjectName="小猫", kind="text")
    assert tree["service"].check_availability([dir_ref], None) == [
        {"reference": dir_ref, "status": "missing"}
    ]
    gone_ref = _ref(source="subject", scope="ent-1", id="att-pdf", name="a2.pdf",
                    subjectName="小猫", kind="other")
    assert tree["service"].check_availability([gone_ref], None) == [
        {"reference": gone_ref, "status": "missing"}
    ]


def test_可用性_引用查不到回_deleted(tree: dict[str, Any]) -> None:
    """引用查不到（`source(...)` 回假）→ `deleted`——**与 `missing` 是两格**。"""
    ghost = _ref(source="subject", scope="ent-1", id="nope", name="x", subjectName="小猫",
                 kind="image")
    assert tree["service"].check_availability([ghost], None) == [
        {"reference": ghost, "status": "deleted"}
    ]


def test_可用性_project_引用回_unavailable_判死那一半(tree: dict[str, Any]) -> None:
    """★ 判死的那一半（`ProjectReferenceSource`）：项目索引库在本宿主不存在，
    `resolve` 恒抛。

    **出口是 `unavailable`**：`check_availability` 的裸 catch 按 `_error_code`
    分流，非 `ENOENT` 的错误 → `status: "unavailable"`。

    改坏了怎么红：把 `ProjectReferenceSource.resolve` 改成 `return None` →
    这一格从 `unavailable` 变 `deleted`，红（**一个错的答案**：客户端会照着
    `deleted` 把引用删掉）。
    """
    assert tree["service"].check_availability([PROJECT_REF], None) == [
        {"reference": PROJECT_REF, "status": "unavailable"}
    ]
    # 带元数据也是同一格（异常在拿 metadata 之前就抛了）
    assert tree["service"].check_availability([PROJECT_REF], {"include_metadata": True}) == [
        {"reference": PROJECT_REF, "status": "unavailable"}
    ]
    # scope 非法（含分隔符）那一格：错误在开库之前就抛，被同一个 catch 收掉
    bad_scope = _ref(source="project", scope="a/b", id="asset-9", name="x.png",
                     kind="image")
    assert tree["service"].check_availability([bad_scope], None) == [
        {"reference": bad_scope, "status": "unavailable"}
    ]


def test_可用性_逐条独立_一条炸不影响别条(tree: dict[str, Any]) -> None:
    """每条自带 try/catch（`check_availability` 的循环）：**顺序不变、互不牵连**。

    改坏了怎么红：把 try 提到循环外面 → 顺序与"后面那条照样出结果"两条都红。
    """
    result = tree["service"].check_availability(
        [PROJECT_REF, ATT_REF, PROJECT_REF], None
    )
    assert [item["status"] for item in result] == [
        "unavailable", "available", "unavailable",
    ]
    assert result[1]["reference"] is ATT_REF


def test_可用性_include_metadata_是_JS_真值(tree: dict[str, Any]) -> None:
    """`include_metadata` 走 JS 真值（`is_truthy`）：`{}` 与 `[]` 都算"要"。

    改坏了怎么红：写成 `is True` → `{}` 那一格红。
    """
    for options in ({"include_metadata": {}}, {"include_metadata": []},
                    {"include_metadata": True}):
        result = tree["service"].check_availability([ATT_REF], options)
        assert "metadata" in result[0], options
    for options in ({"include_metadata": 0}, {"include_metadata": ""}, {}):
        result = tree["service"].check_availability([ATT_REF], options)
        assert "metadata" not in result[0], options


# ══════════════════════════════════════════════════════════════════════
# 六、`prepare` / `prepare_file`
# ══════════════════════════════════════════════════════════════════════


def test_物化_路径三段逐字(tree: dict[str, Any]) -> None:
    """物化路径的形状：`${CANVAS_REFERENCE_MATERIALIZED_DIR}/${sha256(身份)}/${basename}/${链接名}/${basename}`
    （`CanvasReferences.prepare_file` 的返回值）。

    改坏了怎么红：把 hash 的输入换成引用的原始 JSON（而不是
    `canvas_reference_identity`）→ 第二条断言红；`posix.dirname` 换成平台 dirname
    → 第一条的前两段红。
    """
    rel = tree["service"].prepare(ATT_REF)
    parts = rel.split("/")
    assert len(parts) == 5
    assert parts[0] == ".stardust"
    assert parts[1] == "canvas-references"
    expected_hash = hashlib.sha256(
        canvas_reference_identity(ATT_REF).encode("utf-8")
    ).hexdigest()
    assert parts[2] == expected_hash
    assert len(parts[2]) == 64
    assert parts[4] == "a1.png"
    assert parts[3].startswith("source-")
    assert len(parts[3]) == len("source-") + SOURCE_LINK_HASH_PREFIX_CHARS


def test_物化_清单内容与目录(tree: dict[str, Any]) -> None:
    """`reference.json` 是紧凑 JSON、非 ASCII 不转义（`_js_json_stringify`）。

    改坏了怎么红：`json.dumps` 去掉 `ensure_ascii=False` → 清单里出现 `\\u5c0f`，红；
    去掉 `separators` → 出现空格，红。
    """
    rel = tree["service"].prepare(ATT_REF)
    directory = tree["workspace"] / ".stardust" / "canvas-references" / rel.split("/")[2]
    manifest = (directory / "reference.json").read_text(encoding="utf-8")
    # 期望值是字面量，键序 = `map_canvas_direct_reference` 的展开次序
    # （source / id / scope / name / kind / subjectName）——字典比较不看键序，
    # 所以这一条单独用字符串比。
    assert manifest == (
        '{"source":"subject","id":"att-img","scope":"ent-1","name":"a1.png",'
        '"kind":"image","subjectName":"小猫"}'
    )
    assert json.loads(manifest) == ATT_REF
    assert sorted(os.listdir(directory)) == ["reference.json", rel.split("/")[3]]
    # 崩在半路的那份 `.tmp` 不许留下（`finally` 里删除）。
    assert not [name for name in os.listdir(directory) if name.endswith(".tmp")]


def test_物化_目录链接真的通到源目录(tree: dict[str, Any]) -> None:
    """`source-<loc>` 是一条**目录链接**（win32 用 junction，见
    `canvas/asset_center/symlink_dir.py` 的 `_create_junction`）。

    判别方式是**穿过链接读一个文件**——只断言"目录存在"的话，一个空目录也会绿。

    改坏了怎么红：把 `_create_junction` 换成 `os.makedirs` → 穿链接读文件那一步
    抛 `FileNotFoundError`，红。
    """
    rel = tree["service"].prepare(ATT_REF)
    through_link = tree["workspace"] / ".stardust" / "canvas-references" / rel.split("/")[2] / rel.split("/")[3]
    assert (through_link / "a1.png").read_bytes() == b"PNG-BYTES"
    # 链接名是 sha256(源目录) 的前 `SOURCE_LINK_HASH_PREFIX_CHARS` 个 hex
    source_dir = str(tree["root"] / "attachments")
    expected = hashlib.sha256(source_dir.encode("utf-8")).hexdigest()[
        :SOURCE_LINK_HASH_PREFIX_CHARS
    ]
    assert rel.split("/")[3] == f"source-{expected}"


def test_物化_再来一次是幂等的(tree: dict[str, Any]) -> None:
    """第二次落到同一条 rel，且 **EEXIST 那一格照过**（指向同一处就放行，
    `prepare_file` 的 `except FileExistsError`）。

    改坏了怎么红：把 `except FileExistsError` 删掉 →
    `_winapi.CreateJunction` 的 183 直接抛出来，红。
    """
    first = tree["service"].prepare(ATT_REF)
    second = tree["service"].prepare(ATT_REF)
    assert first == second


def test_物化_源不在_404_文案用_subjectName(tree: dict[str, Any]) -> None:
    """404 文案 `引用不可用：<subjectName ?? name>`（`_unavailable_message`）。

    改坏了怎么红：把 `??` 写成 `or` → 第三条那格（`subjectName` 是**空串**）
    会回 `top-name` 而不是空，红。
    """
    ghost = _ref(source="subject", scope="ent-1", id="nope", name="top-name",
                 subjectName="小猫", kind="image")
    with pytest.raises(ReferenceUnavailableError) as info:
        tree["service"].prepare(ghost)
    assert str(info.value) == "引用不可用：小猫"

    no_subject_name = _ref(source="subject", scope="ent-1", id="nope", name="top-name",
                           kind="image")
    with pytest.raises(ReferenceUnavailableError) as info:
        tree["service"].prepare(no_subject_name)
    assert str(info.value) == "引用不可用：top-name"

    empty_subject_name = _ref(source="subject", scope="ent-1", id="nope", name="top-name",
                              subjectName="", kind="image")
    with pytest.raises(ReferenceUnavailableError) as info:
        tree["service"].prepare(empty_subject_name)
    assert str(info.value) == "引用不可用："


def test_物化_引用查得到但字节不在_抛原始_ENOENT_不是_404(tree: dict[str, Any]) -> None:
    """★ `prepare` 里的 `os.stat`（经 `_is_regular_file`）**没有 try**。

    所以"附件行在、盘上的字节没了"这一格抛的是**原始的** `ENOENT`（→ 500），
    **不是**那句 404 的 `ReferenceUnavailableError`——与 `check_availability`
    （同一个 `stat` 在那儿**被** catch 成 `missing`）是**两格**，各自按实现。

    改坏了怎么红：给 `prepare` 的 `stat` 包一层 `except OSError` →
    这个 `pytest.raises(OSError)` 拿不到（成了 `ReferenceUnavailableError`），红。
    """
    with pytest.raises(FileNotFoundError):
        tree["service"].prepare(
            _ref(source="subject", scope="ent-1", id="att-pdf", name="a2.pdf",
                 subjectName="小猫", kind="other")
        )


def test_判死_项目引用的异常带得出坐标(tree: dict[str, Any]) -> None:
    """`ProjectReferenceSource.resolve` 恒抛，且 message 里**写清缺的是什么**
    （`scope` 与 `id` 都进 message；见 `canvas/canvas_references.py` 的实现）。

    改坏了怎么红：把 message 换成一句笼统的 → 后两条断言红。
    """
    with pytest.raises(ProjectReferenceIndexUnavailableError) as info:
        tree["service"].prepare(PROJECT_REF)
    message = str(info.value)
    assert "project asset index" in message
    assert "scope='demo'" in message
    assert "id='asset-9'" in message


# ══════════════════════════════════════════════════════════════════════
# 七、`probe_metadata` 的两处降级
# ══════════════════════════════════════════════════════════════════════


def test_元数据_图片支只有_file_size(tree: dict[str, Any]) -> None:
    """◐ 图像解析器缺席（`probe_image_dimensions` 恒回 `None`）→ 只剩 `file_size`。

    维度判不出来时不带 `width`/`height`（`_js_positive` 判假）。

    改坏了怎么红：给 `probe_image_dimensions` 编一个尺寸 → 第一条断言红
    （**它挡的正是"顺手编一个字段"**）。
    """
    metadata = tree["service"].probe_metadata(
        str(tree["root"] / "attachments" / "a1.png"), "image", 9
    )
    assert metadata == {"file_size": 9}


def test_元数据_视频与音频支只有_file_size(tree: dict[str, Any]) -> None:
    """◐ 无 ffmpeg → `_probe_media` 抛 `FfmpegUnavailableError`，被 `probe_metadata`
    的裸 catch 吞掉。

    改坏了怎么红：把 `_probe_media` 的抛改成回 `{}` → 两边都只剩 `file_size`，
    这一条咬不住；咬住它的是下一条（直接调 `_probe_media`）。
    """
    for kind in ("video", "audio"):
        assert tree["service"].probe_metadata("/nope", kind, 7) == {"file_size": 7}


def test_探媒体_无_ffmpeg_要抛(tree: dict[str, Any]) -> None:
    """`_probe_media` 缺席时**显式抛 `FfmpegUnavailableError`**：`None` 上没有
    `probe_media` 方法，直接调用会是另一种故障（`AttributeError`）。

    改坏了怎么红：删掉那个 `if self.ffmpeg is None` → 抛的是 `AttributeError`，红。
    """
    with pytest.raises(FfmpegUnavailableError):
        tree["service"]._probe_media("/nope")


def test_元数据_有_ffmpeg_时的字段映射与值语义() -> None:
    """`Number.isFinite(media.duration) && media.duration > 0` 的**值语义**
    （`_is_js_finite_number`）：`3`（int）算数字，`float("nan")` 不是有限数，
    `0` / 负数被 `> 0` 挡掉。

    改坏了怎么红：把 `_is_js_finite_number` 写成 `isinstance(value, float)` →
    `3` 那一格从"有 duration_sec"变"没有"，红。
    """

    class _Ffmpeg:
        def __init__(self, payload: dict[str, Any]) -> None:
            self.payload = payload

        def probe_media(self, absolute_path: str) -> dict[str, Any]:
            return self.payload

    service = CanvasReferences(_Workspace(Path("/ws")), None, None, _Ffmpeg(
        {"duration": 3, "width": 1920, "height": 1080}
    ))
    assert service.probe_metadata("/nope", "video", 5) == {
        "file_size": 5, "duration_sec": 3, "width": 1920, "height": 1080,
    }
    # 音频不带 width/height（只有 `kind == "video"` 才取宽高）
    assert service.probe_metadata("/nope", "audio", 5) == {
        "file_size": 5, "duration_sec": 3,
    }
    for bad in (float("nan"), float("inf"), 0, -1, None, "3"):
        service.ffmpeg = _Ffmpeg({"duration": bad, "width": bad, "height": bad})
        assert service.probe_metadata("/nope", "video", 5) == {"file_size": 5}, bad


def test_元数据_认不出的_kind_只有_file_size(tree: dict[str, Any]) -> None:
    """`probe_metadata` 只认 image / video / audio 三支，其余只留 `file_size`。"""
    assert tree["service"].probe_metadata("/nope", "other", 4) == {"file_size": 4}
    assert tree["service"].probe_metadata("/nope", None, 4) == {"file_size": 4}


def test_读元数据_不是常规文件就回_None(tree: dict[str, Any]) -> None:
    """`read_metadata` 的两格：不是常规文件 → `None`；`stat` 抛 → 也一样
    （裸 catch）。**都不抛**。"""
    service = tree["service"]
    assert service.read_metadata(
        {"absolutePath": str(tree["root"] / "attachments" / "dir-blob")}, "other"
    ) is None
    assert service.read_metadata({"absolutePath": "/definitely/not/here"}, "image") is None


# ══════════════════════════════════════════════════════════════════════
# 八、`?w=` 那一格的夹取（`_THUMB_WIDTH_CASES`）
# ══════════════════════════════════════════════════════════════════════

# 期望值对应 `Math.min(512, Math.max(32, Number(w) || 64))` 的语义（win32）。
_THUMB_WIDTH_CASES: tuple[tuple[Any, float], ...] = (
    (None, 64.0),
    ("", 64.0),
    ("0", 64.0),
    ("1", 32.0),
    ("10", 32.0),
    ("100", 100.0),
    ("999", 512.0),
    ("abc", 64.0),
    ("0x10", 32.0),      # Number("0x10") = 16 → 夹到 32（**不是** float() 能给的）
    (" 100 ", 100.0),    # Number 容忍 ECMAScript 空白
    ("-5", 32.0),
    (["1", "2"], 64.0),  # Number(["1","2"]) = NaN → 64
)


@pytest.mark.parametrize("width,expected", _THUMB_WIDTH_CASES)
def test_缩略图宽度_13例逐字对实跑Node(width: Any, expected: float) -> None:
    """改坏了怎么红：`js_number` 换成 `float()` → `"0x10"` 与 `" 100 "` 两格红
    （前者抛、后者 100 但 `?w= 100 ` 走 URL 时不会被保留）；去掉 `|| 64` → `"0"` 那格红；
    去掉 `min/max` → `"999"` / `"1"` 两格红。
    """
    assert _thumbnail_width(width) == expected


# ══════════════════════════════════════════════════════════════════════
# 九、三条路由（TestClient；工作区 + 真资产中心，数据全走资产中心自己的路由搭）
# ══════════════════════════════════════════════════════════════════════


@pytest.fixture
def client(tmp_path: Path, monkeypatch: Any):
    """真画布 app（`create_app` 自带 `canvas_service`）——两个 router 的接线都在 `app.py`。

    夹具不自己 `include_router`；`app.py` 上 `canvas_references_router` /
    `asset_center_router` 的接线没了会红。

    Why 资产中心的数据**走它自己的路由**搭（不是直接写库）：夹具的职责是**造数据**，
    不是把被测件装上去——资产中心那两个服务于是被它自己的懒建路径装配出来的。
    """
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    # ★ 先把索引库建出来（= "这个工作区开过一次"）：下面那份 `canvas.json` 写的是 `{}`，
    # 按 `canvas/vault_store/recovery.py` 的 `canvas_state` 判据 (c)（"顶层不是 record、
    # 或 `nodes` 不是数组"）**算历史画布**，而本夹具没有旧 `vault.json` ⇒ 开库前段闸会判
    # `historical-index-missing`（`REASON_HISTORICAL_INDEX_MISSING`）**拒启**。
    # 本文件测的是引用/取内容路由。
    VaultStore.open(workspace).close()
    (workspace / "canvas.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "asset-center-root"))
    app = create_app(workspace / "canvas.json")
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


def _seed_entity_with_attachments(client: TestClient, tmp_path: Path) -> str:
    """走 `POST/PATCH /api/asset-center/entities` 建一个实体 + 三条附件。

    三条覆盖 `checkAvailability` 的两格：真文件（image）/ 真文件（text）/
    **行在、字节没了**（document）。

    ⚠️ `a2.pdf` 那条的字节是**建完附件之后**才删的——资产中心的附件校验器不允许
    指向一个盘上不存在的 blob，而"行在、字节没了"正是 ENOENT 那一格要走的处境。
    （"是个目录"那一格在服务层的 `tree` 夹具上钉，路由这一层不必重来一遍。）
    """
    created = client.post(
        "/api/asset-center/entities", json={"type": "custom", "name": "小猫"}
    )
    assert created.status_code == 201
    entity_id = created.json()["entity"]["id"]
    root = tmp_path / "asset-center-root"
    (root / "attachments").mkdir(parents=True)
    (root / "attachments" / "a1.png").write_bytes(b"PNG-BYTES")
    (root / "attachments" / "a2.pdf").write_bytes(b"PDF-BYTES")
    (root / "attachments" / "缺失name.txt").write_bytes(b"TXT")
    patched = client.patch(
        f"/api/asset-center/entities/{entity_id}",
        json={
            "attachments": [
                {"kind": "image", "blobPath": "attachments/a1.png",
                 "originalFilename": "a1.png", "byteSize": 9},
                {"kind": "document", "blobPath": "attachments/a2.pdf",
                 "originalFilename": "a2.pdf", "byteSize": 9},
                {"kind": "text", "blobPath": "attachments/缺失name.txt",
                 "originalFilename": "缺失name.txt", "byteSize": 3},
            ]
        },
    )
    assert patched.status_code == 200, patched.text
    os.unlink(root / "attachments" / "a2.pdf")
    return entity_id


def _first_attachment_id(client: TestClient, entity_id: str) -> str:
    canvas = client.get(f"/api/asset-center/entities/{entity_id}?fields=canvas")
    return canvas.json()["entity"]["attachments"][0]["id"]


# ── #4 GET /api/canvas-references/search ────────────────────────────


def test_搜索_线上形状(client: TestClient, tmp_path: Path) -> None:
    """`GET /api/canvas-references/search` → 200 + 主体数组。

    改坏了怎么红：把 `entityType` 换成 `kind` → 红；路径写错（漏 `api`）→ 404 红。
    """
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    response = client.get(SEARCH_PATH)
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 1
    assert body[0]["id"] == entity_id
    assert body[0]["name"] == "小猫"
    assert body[0]["source"] == "subject"
    assert body[0]["entityType"] == "custom"
    assert list(body[0]) == ["id", "name", "source", "entityType", "references"]
    assert [item["kind"] for item in body[0]["references"]] == [
        "image", "other", "text",
    ]


def test_搜索_q_超长按码元截到_256(client: TestClient) -> None:
    """`query.slice(0, 256)` 按**码元**截。

    300 个 ASCII → 256；200 个 `😀` → 256 码元（= 128 个字）；
    `"a" + 128×😀` → 256 码元，**最后是一个落单的高代理**。

    改坏了怎么红：换成 `query[:256]`（码点）→ emoji 那两格红
    （`len(q)` 会是 128 或 129，而不是 256 码元）。
    """
    assert client.get(SEARCH_PATH, params={"q": "a" * 300}).status_code == 200
    # 引擎侧的截断本身由 `slice_text` 的判别格钉（这里只钉"到得了 200 且不炸"）
    assert client.get(SEARCH_PATH, params={"q": "😀" * 200}).status_code == 200


def test_搜索_q_截断值从日志里看得见(
    client: TestClient, tmp_path: Path, caplog: Any
) -> None:
    """★ 上面那一条**咬不住"路由到底用没用 `slice_text`"**（用码点切也回 200）。

    这一条把它变成可观测的：资产中心的 `list_entities` 会把它收到的 `opts`
    打进 INFO 日志（`src/canvas/asset_center/service.py` 的 `[cover-diagnostic] … opts=%s`，
    `repo._json_dumps` 是**非 ASCII 不转义**的），所以从日志里读回来的就是
    路由真正传下去的那个 `q`。

    两个覆盖格：
    - `"a"×300` → 日志里是 **256 个 a**；
    - `"a" + "😀"×128`（257 码元 / 129 码点）→ 日志里是 **`"a" + "😀"×127`**，
      即 255 码元（我们那条已登记的"半个代理丢掉"）。**用码点切会原样 257 码元**。

    改坏了怎么红：`slice_text` 换成 `query[:256]` → 第二条断言红。
    """
    from canvas.text_units import utf16_length

    _seed_entity_with_attachments(client, tmp_path)
    with caplog.at_level(logging.INFO, logger="canvas.asset_center.service"):
        client.get(SEARCH_PATH, params={"q": "a" * 300})
        assert '"q":"' + "a" * 256 + '"' in caplog.text
        caplog.clear()
        client.get(SEARCH_PATH, params={"q": "a" + "😀" * 128})
        sliced = "a" + "😀" * 127
        assert json.dumps(sliced, ensure_ascii=False) in caplog.text
        assert utf16_length(sliced) == SEARCH_QUERY_MAX_CHARS - 1


def test_搜索_重复_q_两端都炸(client: TestClient, tmp_path: Path) -> None:
    """`?q=a&q=b`：查询参数给**数组**，数组也有 `.slice`——`["a","b"].slice(0,256)`
    回**同一个数组**，于是它被当 `q` 往下传，`list_entities` 拿到数组炸
    （`trim_text(列表)` 抛 AttributeError → 500）。

    **两种切法都是 500**，改坏了怎么红：把 `_query_value` 换成"静默取第一个"
    → 这一条从 500 变 200，红。
    """
    _seed_entity_with_attachments(client, tmp_path)
    response = client.get(f"{SEARCH_PATH}?q=a&q=b")
    assert response.status_code == 500


def test_映射引用_两句_400_的类型() -> None:
    """`_map_references` 直接判别（上面那两条路由断言咬不住**异常类型**）。

    改坏了怎么红：两句 400 塌成同一个异常类 → 断言红。
    """
    with pytest.raises(InvalidReferencesError):
        _map_references({"a": 1})
    with pytest.raises(InvalidReferencesError):
        _map_references([{}] * (MAX_REFERENCES_PER_RESOLVE + 1))
    with pytest.raises(InvalidReferenceIdentityError):
        _map_references([{}])
    assert _map_references([]) == []
    valid = {"source": "subject", "scope": "s", "id": "i", "name": "n", "kind": "image"}
    assert _map_references([valid, valid]) == [valid, valid]


# ── #5 POST /api/canvas-references/resolve ──────────────────────────


def test_解析_线上形状(client: TestClient, tmp_path: Path) -> None:
    """`POST /api/canvas-references/resolve` → 200 + 可用性数组。"""
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    attachment_id = _first_attachment_id(client, entity_id)
    response = client.post(
        RESOLVE_PATH,
        json=[{"source": "subject", "scope": entity_id, "id": attachment_id,
               "name": "a1.png", "subjectName": "小猫", "kind": "image"}],
    )
    assert response.status_code == 200
    body = response.json()
    assert body[0]["status"] == "available"
    assert body[0]["name"] == "小猫 · a1.png"
    assert "metadata" not in body[0]


def test_解析_include_metadata_是严格等值(client: TestClient, tmp_path: Path) -> None:
    """`include_metadata` 严格等于 `"true"`（`INCLUDE_METADATA_TRUE`）才为真——
    `1` / `TRUE` / 空 都**不是**。

    改坏了怎么红：写成"非空即真" → `?include_metadata=1` 那一格红。
    """
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    attachment_id = _first_attachment_id(client, entity_id)
    payload = [{"source": "subject", "scope": entity_id, "id": attachment_id,
                "name": "a1.png", "subjectName": "小猫", "kind": "image"}]
    with_meta = client.post(RESOLVE_PATH, json=payload,
                            params={"include_metadata": "true"}).json()
    assert list(with_meta[0]["metadata"]) == ["media", "attachments"]
    for value in ("1", "TRUE", "", "true "):
        body = client.post(RESOLVE_PATH, json=payload,
                           params={"include_metadata": value}).json()
        assert "metadata" not in body[0], value


def test_解析_两句_400_的次序(client: TestClient) -> None:
    """★ 两条 400 的次序（`_map_references`）：**先**判数组/长度 → `引用参数无效`；
    **再**逐条 map → `引用标识无效`。

    改坏了怎么红：两句对调 → `[{}]` 那一格会拿到 `引用参数无效`，红；
    把 `body.length > 100` 写成 `>= 100` → 100 条那一格红（下一条）。
    """
    too_many = client.post(RESOLVE_PATH, json=[{}] * (MAX_REFERENCES_PER_RESOLVE + 1))
    assert too_many.status_code == 400
    assert too_many.json() == {"code": "INVALID_REQUEST", "message": "引用参数无效"}
    # 101 条**合法**引用 → 长度闸先说话，拿到的还是第一句
    valid = {"source": "subject", "scope": "s", "id": "i", "name": "n", "kind": "image"}
    assert client.post(
        RESOLVE_PATH, json=[valid] * (MAX_REFERENCES_PER_RESOLVE + 1)
    ).json()["message"] == "引用参数无效"
    # 100 条**非法** → 长度闸放行，第二句说话
    assert client.post(
        RESOLVE_PATH, json=[{}] * MAX_REFERENCES_PER_RESOLVE
    ).json()["message"] == "引用标识无效"
    # 不是数组（对象 / 空体）
    assert client.post(RESOLVE_PATH, json={"a": 1}).json()["message"] == "引用参数无效"
    assert client.post(RESOLVE_PATH, json=[]).json() == []
    identity = client.post(RESOLVE_PATH, json=[{}])
    assert identity.status_code == 400
    assert identity.json() == {
        "code": "INVALID_REQUEST", "message": "引用标识无效",
    }


def test_解析_坏_json_与_超限(client: TestClient) -> None:
    """body 走本仓的 JSON 解析层（strict 只收对象/数组，100KB）。

    `null` / 字符串 / 数字 body **都被这一层挡掉**（不是走到"是不是数组"那句）——
    所以这里是 `INVALID_JSON` 而不是 `引用参数无效`。
    """
    bad = client.post(RESOLVE_PATH, content=b"{not json",
                      headers={"content-type": "application/json"})
    assert bad.status_code == 400
    assert bad.json() == {"code": "INVALID_JSON"}
    for raw in (b"null", b'"5"', b"5"):
        rejected = client.post(RESOLVE_PATH, content=raw,
                               headers={"content-type": "application/json"})
        assert rejected.status_code == 400, raw
        assert rejected.json() == {"code": "INVALID_JSON"}, raw
    huge = client.post(RESOLVE_PATH, content=b"[" + b" " * (100 * 1024 + 1) + b"]",
                       headers={"content-type": "application/json"})
    assert huge.status_code == 413
    assert huge.json() == {"code": "PAYLOAD_TOO_LARGE"}


def test_解析_项目引用那一半回_unavailable(client: TestClient) -> None:
    """判死那一半在**线上**也回 200 + `unavailable`（不是 500）——
    `check_availability` 的 catch 收掉了它。"""
    response = client.post(
        RESOLVE_PATH,
        json=[{"source": "project", "scope": "demo", "id": "asset-9",
               "name": "x.png", "kind": "image"}],
    )
    assert response.status_code == 200
    assert response.json() == [
        {"reference": {"source": "project", "id": "asset-9", "scope": "demo",
                       "name": "x.png", "kind": "image"},
         "status": "unavailable"}
    ]


# ── #6 GET /api/canvas-references/content ───────────────────────────


def _encode(reference: dict[str, Any]) -> str:
    """构造 `stardust-ref:` 引用串（`CANVAS_REFERENCE_PREFIX`）：
    前缀 + URI 编码的紧凑 JSON。"""
    from urllib.parse import quote

    return "stardust-ref:" + quote(
        json.dumps(reference, ensure_ascii=False, separators=(",", ":"))
    )


def test_取内容_发原字节与_no_store(client: TestClient, tmp_path: Path) -> None:
    """发原字节 + `Cache-Control: no-store`（`reference_content`）。

    改坏了怎么红：去掉那个头 → 第二条断言红；把 `prepare` 的返回值直接当绝对路径发
    → 404/500（`rel` 是工作区相对的），红。
    """
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    attachment_id = _first_attachment_id(client, entity_id)
    ref = _encode({"source": "subject", "scope": entity_id, "id": attachment_id,
                   "name": "a1.png", "subjectName": "小猫", "kind": "image"})
    response = client.get(CONTENT_PATH, params={"ref": ref})
    assert response.status_code == 200
    assert response.content == b"PNG-BYTES"
    assert response.headers["cache-control"] == CACHE_CONTROL_NO_STORE


def test_取内容_非法引用_400(client: TestClient) -> None:
    """`parse_reference` 回 `None` → 400 `引用标识无效`。

    改坏了怎么红：把判据写成"没有 ref 参数才拒" → `?ref=nope` 那一格红。
    """
    for value in ("", "nope", "stardust-ref:not-json", "http://x"):
        response = client.get(CONTENT_PATH, params={"ref": value})
        assert response.status_code == 400, value
        assert response.json() == {
            "code": "INVALID_REQUEST", "message": "引用标识无效",
        }, value
    assert client.get(CONTENT_PATH).status_code == 400


def test_取内容_项目引用_500_带真因(client: TestClient) -> None:
    """判死那一半在 `content` 上**没有兜底**：`_error_response` 的末支回
    500 `INTERNAL_ERROR`。

    改坏了怎么红：把 `_error_response` 的兜底改成 404 → 状态码红。
    """
    ref = _encode({"source": "project", "scope": "demo", "id": "asset-9",
                   "name": "x.png", "kind": "image"})
    response = client.get(CONTENT_PATH, params={"ref": ref})
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "INTERNAL_ERROR"
    assert "project asset index" in body["message"]


def test_取内容_附件不在_404(client: TestClient, tmp_path: Path) -> None:
    """`ReferenceUnavailableError` 那一格 → 404（`_error_response`）。

    改坏了怎么红：把 `ReferenceUnavailableError` 也归进 500 兜底 → 状态码红。
    """
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    ref = _encode({"source": "subject", "scope": entity_id, "id": "ghost",
                   "name": "ghost.png", "subjectName": "小猫", "kind": "image"})
    response = client.get(CONTENT_PATH, params={"ref": ref})
    assert response.status_code == 404
    assert response.json() == {
        "code": "REFERENCE_UNAVAILABLE",
        "message": "引用不可用：小猫",
    }


def test_取内容_w_两支降级_发原字节并记_warning(
    client: TestClient, tmp_path: Path, caplog: Any
) -> None:
    """◐ `?w=` 的缩略图两支：无图像处理依赖 → 记 warning + 发原字节。

    ⚠️ 三支的**判据**真的算出来（`_thumbnail_width`）：`width &&` 的真值 +
    `Number(w) || 64` + `[32, 512]` 夹取。`?w=`（空串）走的是**最后那一支**
    （真值假），不是缩略图支。

    改坏了怎么红：把 `"0"` 也当成假值（用 Python 真值判）→ 第二条断言红
    （`?w=0` 在 JS 里是真值，进缩略图支）；去掉 warning → 日志断言红。
    """
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    attachment_id = _first_attachment_id(client, entity_id)
    ref = _encode({"source": "subject", "scope": entity_id, "id": attachment_id,
                   "name": "a1.png", "subjectName": "小猫", "kind": "image"})
    with caplog.at_level(logging.WARNING, logger="server.routers.canvas_references"):
        swatch = client.get(CONTENT_PATH, params={"ref": ref, "w": "999"})
        assert swatch.status_code == 200
        assert swatch.content == b"PNG-BYTES"
        assert "w=512" in caplog.text  # 999 被夹到 512
        caplog.clear()
        # `?w=0` 是真值（JS）→ 进缩略图支
        assert client.get(CONTENT_PATH, params={"ref": ref, "w": "0"}).status_code == 200
        assert "w=64" in caplog.text
        caplog.clear()
        # `?w=`（空串）是假值 → 走最后那一支，**没有** warning
        assert client.get(CONTENT_PATH, params={"ref": ref, "w": ""}).status_code == 200
        assert caplog.text == ""


def test_取内容_视频与音频也走降级那一支(
    client: TestClient, tmp_path: Path, caplog: Any
) -> None:
    """video/audio 与 image 是**两支**（`THUMBNAIL_MEDIA_KINDS` /
    `THUMBNAIL_IMAGE_KIND`），都降级；`text` 一支**根本不看 w**。

    改坏了怎么红：把 `reference.kind` 判据删掉（只按 `width`）→ `wText` 那一格红。
    """
    entity_id = _seed_entity_with_attachments(client, tmp_path)
    attachment_id = _first_attachment_id(client, entity_id)
    with caplog.at_level(logging.WARNING, logger="server.routers.canvas_references"):
        for kind in ("video", "audio"):
            ref = _encode({"source": "subject", "scope": entity_id, "id": attachment_id,
                           "name": "a1.png", "subjectName": "小猫", "kind": kind})
            assert client.get(CONTENT_PATH, params={"ref": ref, "w": "64"}).status_code == 200
            assert "kind=video" in caplog.text or "kind=audio" in caplog.text
            caplog.clear()
        text_ref = _encode({"source": "subject", "scope": entity_id, "id": attachment_id,
                            "name": "a1.png", "subjectName": "小猫", "kind": "text"})
        assert client.get(CONTENT_PATH, params={"ref": text_ref, "w": "64"}).status_code == 200
        assert caplog.text == ""


# ── 路由表本身 ──────────────────────────────────────────────────────


def test_三条路由逐字() -> None:
    """三条路由的路径与方法（`SEARCH_PATH` / `RESOLVE_PATH` / `CONTENT_PATH`）。

    改坏了怎么红：路径少一个 `-` 或方法写错 → 断言红。
    """
    declared = {
        (route.path, tuple(sorted(route.methods)))
        for route in canvas_references_router.routes
    }
    assert declared == {
        ("/api/canvas-references/search", ("GET",)),
        ("/api/canvas-references/resolve", ("POST",)),
        ("/api/canvas-references/content", ("GET",)),
    }


# ══════════════════════════════════════════════════════════════════════
# 十、收编到 `canvas/vault.py` 的 `asset_status` / `asset_resolve`
# ══════════════════════════════════════════════════════════════════════


class _Assets:
    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self._rows = rows

    def get(self, asset_id: Any) -> dict[str, Any] | None:
        return self._rows.get(asset_id)


def test_vault_资产状态_直接判别(tmp_path: Path) -> None:
    """`canvas/vault.py` 的 `asset_status` / `asset_resolve`
    ——**收编后的那一份**（vault 读面，防多处各抄一份）。

    改坏了怎么红：把 `os.path.exists` 换成 `os.path.isfile` → 目录那一格
    从 `active` 变 `missing`，红。
    """
    from canvas.vault import asset_resolve, asset_status

    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "here.png").write_bytes(b"x")
    (workspace / "sub").mkdir()
    assets = _Assets({
        "a": {"id": "a", "path": "here.png", "type": "image"},
        "b": {"id": "b", "path": "gone.png", "type": "image"},
        "c": {"id": "c", "path": "sub", "type": "file"},
    })
    assert asset_status(str(workspace), assets, "a") == {
        "id": "a", "status": "active", "path": "here.png",
    }
    assert list(asset_status(str(workspace), assets, "a")) == ["id", "status", "path"]
    assert asset_status(str(workspace), assets, "b")["status"] == "missing"
    # **目录也算 active**（`os.path.exists` 不看类型）
    assert asset_status(str(workspace), assets, "c")["status"] == "active"
    assert asset_status(str(workspace), assets, "zzz") is None
    assert asset_resolve(str(workspace), assets, "a") == str(workspace / "here.png")
    assert asset_resolve(str(workspace), assets, "b") is None
    assert asset_resolve(str(workspace), assets, "zzz") is None


def test_收编欠账_asset_preview里还留着一份状态判别() -> None:
    """`asset_status` / `asset_resolve` 的家现在是 `canvas/vault.py`，但
    **`canvas/asset_preview.py` 里那两份还在**。

    那一份换成 `from canvas.vault import asset_status, asset_resolve` 之后，
    **这一条会红**——那一刻把它删掉，别改它。
    """
    source = (
        Path(__file__).resolve().parents[1] / "src" / "canvas" / "asset_preview.py"
    ).read_text(encoding="utf-8")
    assert "def asset_status(" in source
    assert "def asset_resolve(" in source


# ══════════════════════════════════════════════════════════════════════
# 十一、接线
# ══════════════════════════════════════════════════════════════════════
#
# 守这条线的是
# `tests/server/test_app_router_wiring_m7_preview_references.py::test_create_app_registers_m7_routes`。


# ══════════════════════════════════════════════════════════════════════
# 十二、已知行为差（登记过，不是 bug）
# ══════════════════════════════════════════════════════════════════════


def test_已知偏离_q_切在代理对中间_我们少半个码元() -> None:
    """`query.slice(0, 256)` 切在一个代理对中间时，前端留**半个高代理**、
    我们按 `errors="ignore"` 丢掉那一半（`text_units.py` 模块头已登记）。

    前端那一格：`("a" + "😀"×128).slice(0, 256)` → `"a" + "😀"×127 + "\\ud83d"`（256 码元）。
    我们：`"a" + "😀"×127`（255 码元）。

    **这一条钉的是"我们知道自己少"**，不是"我们做对了"。改它不在本文件范围内。
    """
    from canvas.text_units import slice_text, utf16_length

    value = "a" + "😀" * 128
    sliced = slice_text(value, 0, SEARCH_QUERY_MAX_CHARS)
    assert utf16_length(value) == 257
    assert sliced == "a" + "😀" * 127
    assert utf16_length(sliced) == 255
    # 前端那一格是 256 码元、末位一个落单的高代理
    assert utf16_length(sliced) == SEARCH_QUERY_MAX_CHARS - 1


def test_界限_q_正好_256_码元_不切() -> None:
    """`slice(0, 256)` 对**正好 256 码元**的输入回原串（含 `"😀"×128`）。

    改坏了怎么红：把 `slice_text(value, 0, 256)` 写成 `value[:256]` → 第二条断言红
    （码点切会得到 128 个字，长度 128≠256）。
    """
    from canvas.text_units import slice_text, utf16_length

    exact = "😀" * 128
    assert utf16_length(exact) == 256
    assert slice_text(exact, 0, SEARCH_QUERY_MAX_CHARS) == exact

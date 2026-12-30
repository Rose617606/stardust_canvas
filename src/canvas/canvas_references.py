"""Canvas reference service: subject/project sources and three read routes.

Subject references are backed by asset-center entities. Project references
need an Electron-owned project asset index that this gateway does not host;
resolution is therefore unavailable and availability checks report those
references as unavailable. Optional metadata probing is best-effort: missing
files or probe failures omit optional keys without changing availability.
"""

from __future__ import annotations

import errno as errno_module
import hashlib
import json
import logging
import math
import ntpath
import os
import posixpath
import stat as stat_module
import uuid
from typing import Any

from canvas import internal_storage
from canvas.asset_center import helpers
from canvas.asset_center.symlink_dir import _create_junction
from canvas.group_execution import (
    CANVAS_REFERENCE_PREFIX,
    canvas_reference_identity,
    parse_canvas_reference,
)
from canvas.media_file_types import detect_file_type
from canvas.value_semantics import is_truthy

logger = logging.getLogger(__name__)

# ── 协议常量（名字与值固定）────────────────────────────────────────────

CANVAS_REFERENCE_API: dict[str, str] = {
    "search": "/api/canvas-references/search",
    "resolve": "/api/canvas-references/resolve",
    "content": "/api/canvas-references/content",
}
# 物化目录名由内部目录底座派生；读侧/过滤侧同时保留两代前缀。
# 写路径跟当前目标目录走；`..._DIRS` 是读侧/过滤侧的两套前缀。
CANVAS_REFERENCE_MATERIALIZED_DIR = internal_storage.internal_relative_subpath(
    "canvas-references"
)
CANVAS_REFERENCE_MATERIALIZED_DIRS = internal_storage.internal_relative_subpaths(
    "canvas-references"
)

# 引用身份的五个 kind。
REFERENCE_KINDS = ("image", "video", "audio", "text", "other")
OTHER_KIND = "other"
# 文件类型识别不认识时返回的字面量，随后被塌成 other。
UNKNOWN_FILE_TYPE = "file"

# 搜索词最多 256 个码元，用 slice_text 截。
SEARCH_QUERY_MAX_CHARS = 256
# 一次解析最多 100 条引用。
MAX_REFERENCES_PER_RESOLVE = 100
# 主体搜索默认 50 条。
SUBJECT_SEARCH_LIMIT = 50
# 物化路径识别的两个正则；当前不建对应方法，常量为后续实现保留。
MATERIALIZED_HASH_PATTERN = r"^[a-f0-9]{64}$"
MATERIALIZED_SOURCE_LINK_PATTERN = r"^source-[a-f0-9]{16}$"
# source-<location> 链接名取源目录哈希前 16 个 hex。
SOURCE_LINK_HASH_PREFIX_CHARS = 16

# `parse_reference` 的重导出：路由层与消费点都从本模块取，免得各自去 import
# `group_execution`（那五个函数 M7 之前就落地了，住在那儿，**没有搬**）。
parse_reference = parse_canvas_reference


# ── 异常（本边界用 Python 异常 + 路由映射）────────────────────────────


class InvalidReferencesError(Exception):
    """Invalid request: references payload is malformed (HTTP 400)."""


class InvalidReferenceIdentityError(Exception):
    """Invalid request: reference identity is malformed (HTTP 400)."""


class ReferenceUnavailableError(Exception):
    """The referenced source no longer resolves (HTTP 404).

    The display name prefers ``subjectName`` and falls back to ``name`` only when
    the former is null/absent; an empty string is preserved.
    """


class SubjectLibraryUnavailableError(Exception):
    """The subject library is unavailable (HTTP 500).

    Raised when the asset bundle gate fails or cannot be opened. Availability
    checks collapse this into an ``unavailable`` status; direct preparation keeps
    the error.
    """


class InvalidSubjectReferenceError(Exception):
    """Invalid subject reference (HTTP 500)."""


class ProjectReferenceIndexUnavailableError(Exception):
    """Project reference resolution is unavailable in this host (HTTP 500).

    Raised instead of returning a fabricated answer when the project-asset index
    that would supply the relation is absent. Availability checks collapse it into
    ``unavailable``; direct preparation surfaces the failure.
    """


class FfmpegUnavailableError(Exception):
    """Video/audio metadata probing is unavailable; callers treat it as no metadata."""


# ── SubjectReferenceSource ─────────────────────────────────────────────


class SubjectReferenceSource:
    """Asset-center entity attachments exposed as referenceable subjects.

    Collaborators are supplied explicitly by the route layer; this class performs
    no dependency injection.
    """

    def __init__(self, subjects: Any, bundle: Any) -> None:
        self.subjects = subjects
        self.bundle = bundle

    def search(self, query: Any) -> list[dict[str, Any]]:
        """Search entities and flatten their attachments into reference rows.

        An empty query is omitted from the entity query options. Entities that cannot
        be resolved are skipped, and non-media attachment kinds collapse to ``other``.
        """
        options: dict[str, Any] = {"limit": SUBJECT_SEARCH_LIMIT}
        if is_truthy(query):
            options["q"] = query
        entities = self.subjects.list_entities(options)
        results: list[dict[str, Any]] = []
        for entity in entities:
            resolved = self.subjects.resolve_entity_with_attachments(entity["id"])
            if not resolved:
                continue
            entity_id = entity["id"]
            entity_name = entity["name"]
            references: list[dict[str, Any]] = []
            for attachment in resolved["attachments"]:
                references.append(
                    {
                        "source": "subject",
                        "scope": entity_id,
                        "id": attachment["id"],
                        "name": attachment["originalFilename"],
                        "subjectName": entity_name,
                        "kind": _reference_kind(attachment["originalFilename"]),
                    }
                )
            results.append(
                {
                    "id": entity_id,
                    "name": entity_name,
                    "source": "subject",
                    "entityType": entity["type"],
                    "references": references,
                }
            )
        return results

    def snapshot(self, entity_id: str) -> dict[str, Any] | None:
        """Return a full attachment snapshot for one entity.

        The asset bundle gate runs first and raises when the subject library is not
        available. A missing entity returns ``None``; a missing description becomes an
        empty string.
        """
        if not self.bundle.get_bundle(require_write=False):
            raise SubjectLibraryUnavailableError("主体库不可用")
        resolved = self.subjects.resolve_entity_with_attachments(entity_id)
        if not resolved:
            return None
        entity = resolved["entity"]
        entity_name = entity["name"]
        attachments: list[dict[str, Any]] = []
        for attachment in resolved["attachments"]:
            original_filename = attachment["originalFilename"]
            attachments.append(
                {
                    "name": original_filename,
                    "absolutePath": helpers.js_path_join(
                        resolved["rootPath"], attachment["blobPath"]
                    ),
                    "reference": {
                        "source": "subject",
                        "scope": entity_id,
                        "id": attachment["id"],
                        "name": original_filename,
                        "subjectName": entity_name,
                        "kind": _reference_kind(original_filename),
                    },
                }
            )
        description = entity.get("description")
        return {
            "name": entity_name,
            "description": "" if description is None else description,
            "attachments": attachments,
        }

    def resolve(self, reference: dict[str, Any]) -> dict[str, Any] | None:
        """Resolve one subject attachment to its display name and absolute path.

        Returns ``None`` when the entity or attachment no longer exists. The display
        name joins the entity name, a middle dot, and the attachment filename.
        """
        if reference.get("source") != "subject":
            raise InvalidSubjectReferenceError("Invalid subject reference")
        if not self.bundle.get_bundle(require_write=False):
            raise SubjectLibraryUnavailableError("主体库不可用")
        resolved = self.subjects.resolve_entity_with_attachments(reference["scope"])
        attachment = None
        if resolved:
            for item in resolved["attachments"]:
                if item["id"] == reference["id"]:
                    attachment = item
                    break
        if not resolved or attachment is None:
            return None
        return {
            "name": (
                f"{resolved['entity']['name']} · "
                f"{attachment['originalFilename']}"
            ),
            "absolutePath": helpers.js_path_join(
                resolved["rootPath"], attachment["blobPath"]
            ),
        }


def _reference_kind(filename: Any) -> str:
    """Map a detected file type to one of the five reference kinds.

    Non-media and unknown types collapse to ``other``. The media extension table
    used here is the protocol-facing one, not the wider asset-vault table.
    """
    detected = detect_file_type(filename)
    if detected in ("image", "video", "audio", "text"):
        return detected
    return OTHER_KIND


# ── ProjectReferenceSource —— 没有对应物，判死 ───────────────────────────


class ProjectReferenceSource:
    """Project references require a project-asset index this gateway does not host.

    The reference shape needs an authoritative SQLite index of project assets and a
    project-level ``.assets/`` directory. Neither is produced by this gateway, so
    there is no authoritative source for ``rel_path`` or ``name``.

    Mapping the local anchor ledger onto that shape was rejected for three reasons:
    its asset identity field is populated by callers rather than verified against a
    project index; its relative paths use the workspace root rather than the
    project ``.assets/`` root; and it covers only explicitly anchored assets while
    a project index covers every asset. Such a mapping would turn "not resolvable"
    into a wrong answer, including false deletions.

    ``resolve`` therefore always raises ``ProjectReferenceIndexUnavailableError``.
    Availability checks collapse that into ``unavailable``, which matches the
    behavior when an index cannot be opened.
    """

    def resolve(self, reference: dict[str, Any]) -> dict[str, Any] | None:
        """Always raises: project references have no resolver in this host."""
        raise ProjectReferenceIndexUnavailableError(
            "Project references cannot be resolved: the project asset index "
            "is owned by the Electron main process and this gateway has no hub "
            f"(scope={reference.get('scope')!r}, id={reference.get('id')!r})"
        )


# ── CanvasReferences ───────────────────────────────────────────


class CanvasReferences:
    """Reference lookup, availability checks, and materialization.

    Project resolution is unavailable, and ffmpeg-backed media probing may be
    absent; both degrade without changing the availability of a source file.
    """

    def __init__(
        self,
        workspace: Any,
        projects: Any,
        subjects: Any,
        ffmpeg: Any = None,
    ) -> None:
        self.workspace = workspace
        self.projects = projects
        self.subjects = subjects
        self.ffmpeg = ffmpeg

    def search_subjects(self, query: Any) -> list[dict[str, Any]]:
        """Return subject search results for the route layer."""
        return self.subjects.search(query)

    def source(self, reference: dict[str, Any]) -> dict[str, Any] | None:
        """Dispatch a reference to its configured source.

        The dispatch key is the reference's ``source`` field. A ``project`` reference
        has no resolver and raises; a subject reference resolves normally.
        """
        if reference.get("source") == "project":
            return self.projects.resolve(reference)
        return self.subjects.resolve(reference)

    def check_availability(
        self, references: list[dict[str, Any]], options: Any = None
    ) -> list[dict[str, Any]]:
        """Check availability for a batch of references.

        Each reference is independent: one failure does not affect the others. A
        failed item collapses to ``unavailable`` unless its error code is ``ENOENT``,
        which becomes ``missing``.

        Status taxonomy: ``deleted`` when identity exists but the source does not;
        ``missing`` when the path is not a regular file or is absent; ``unavailable``
        for all other failures. ``include_metadata`` follows truthiness semantics, so
        empty containers count as requested.
        """
        include_metadata = is_truthy((options or {}).get("include_metadata"))
        results: list[dict[str, Any]] = []
        for reference in references:
            try:
                if reference.get("target") == "entity":
                    results.append(
                        self._availability_for_entity(reference, include_metadata)
                    )
                    continue
                results.append(
                    self._availability_for_direct(reference, include_metadata)
                )
            except Exception as error:  # noqa: BLE001 —— 这一格故意裸 catch
                status = "missing" if _error_code(error) == "ENOENT" else "unavailable"
                logger.debug(
                    "reference availability failed (%s): %s", status, error
                )
                results.append({"reference": reference, "status": status})
        return results

    def _availability_for_entity(
        self, reference: dict[str, Any], include_metadata: bool
    ) -> dict[str, Any]:
        """Availability branch for entity references."""
        subject = self.subjects.snapshot(reference["id"])
        if not subject:
            return {"reference": reference, "status": "deleted"}
        if not include_metadata:
            return {
                "reference": reference,
                "status": "available",
                "name": subject["name"],
            }
        attachments: list[dict[str, Any]] = []
        for attachment in subject["attachments"]:
            attachment_reference = attachment["reference"]
            kind = attachment_reference["kind"]
            entry: dict[str, Any] = {
                "id": attachment_reference["id"],
                "kind": kind,
            }
            metadata = self.read_metadata(attachment, kind)
            # `metadata: await readMetadata(...)` 回 undefined 时 JSON 整个丢掉这个键
            # ——不写成 `None`（那会出成 null，是另一个值）。
            if metadata is not None:
                entry["metadata"] = metadata
            attachments.append(entry)
        return {
            "reference": reference,
            "status": "available",
            "name": subject["name"],
            # 这里 media 键不出网。
            "metadata": {"attachments": attachments},
        }

    def _availability_for_direct(
        self, reference: dict[str, Any], include_metadata: bool
    ) -> dict[str, Any]:
        """Availability branch for direct file references."""
        source = self.source(reference)
        if not source:
            return {"reference": reference, "status": "deleted"}
        if not _is_regular_file(source["absolutePath"]):
            return {"reference": reference, "status": "missing"}
        result: dict[str, Any] = {
            "reference": reference,
            "status": "available",
            "name": source["name"],
        }
        if include_metadata:
            media = self.read_metadata(source, reference["kind"])
            metadata: dict[str, Any] = {"attachments": []}
            if media is not None:
                # 键序固定为 media、attachments。
                metadata = {"media": media, "attachments": []}
            result["metadata"] = metadata
        return result

    def read_metadata(
        self, source: dict[str, Any], kind: Any
    ) -> dict[str, Any] | None:
        """Read optional metadata for a source.

        Metadata probing never changes whether the source exists and never
        materializes files. Missing files and probe failures both return ``None``;
        callers decide whether to omit the key.
        """
        try:
            if not _is_regular_file(source["absolutePath"]):
                return None
            size = os.stat(source["absolutePath"]).st_size
            return self.probe_metadata(source["absolutePath"], kind, size)
        except Exception:  # noqa: BLE001 —— 这一格故意裸 catch
            return None

    def probe_metadata(
        self, absolute_path: str, kind: Any, size: int
    ) -> dict[str, Any]:
        """Probe optional metadata for a direct file.

        ``file_size`` is always present; other keys depend on the kind. Image probing
        is currently unavailable. Video/audio probing requires an ffmpeg service, and
        probe failures only remove this branch's optional keys without raising.
        """
        metadata: dict[str, Any] = {"file_size": size}
        try:
            if kind == "image":
                dimensions = probe_image_dimensions(absolute_path)
                width = _js_positive(_dimension(dimensions, "width"))
                if width is not None:
                    metadata["width"] = width
                height = _js_positive(_dimension(dimensions, "height"))
                if height is not None:
                    metadata["height"] = height
            elif kind == "video" or kind == "audio":
                media = self._probe_media(absolute_path)
                duration = media.get("duration") if isinstance(media, dict) else None
                if _is_js_finite_number(duration) and duration > 0:
                    metadata["duration_sec"] = duration
                if kind == "video":
                    media_width = media.get("width") if isinstance(media, dict) else None
                    media_height = (
                        media.get("height") if isinstance(media, dict) else None
                    )
                    if _is_js_finite_number(media_width) and media_width > 0:
                        metadata["width"] = media_width
                    if _is_js_finite_number(media_height) and media_height > 0:
                        metadata["height"] = media_height
        except Exception:  # noqa: BLE001 —— 这一格故意裸 catch
            pass
        return metadata

    def _probe_media(self, absolute_path: str) -> Any:
        """Probe video/audio metadata through the configured ffmpeg service.

        The service may be absent in this host; callers treat that as "no metadata"
        rather than as a failure of the referenced file.
        """
        if self.ffmpeg is None:
            raise FfmpegUnavailableError(
                "媒体探测不可用：该网关没有 FfmpegService"
            )
        return self.ffmpeg.probe_media(absolute_path)

    def prepare(self, reference: dict[str, Any]) -> str:
        """Materialize a reference and return its workspace-relative path.

        Missing or non-regular sources raise ``ReferenceUnavailableError``. The source
        stat deliberately propagates raw filesystem errors for cases where the
        reference resolves but its bytes are gone.
        """
        source = self.source(reference)
        if not source:
            raise ReferenceUnavailableError(_unavailable_message(reference))
        if not _is_regular_file(source["absolutePath"]):
            raise ReferenceUnavailableError(_unavailable_message(reference))
        return self.prepare_file(reference, source)

    def prepare_file(
        self, reference: dict[str, Any], source: dict[str, Any]
    ) -> str:
        """Materialize a resolved reference as a source-following link.

        Three artifacts are written under the workspace's materialized-references
        directory: a file linked to the source, a directory link back to the source
        directory, and a JSON manifest. The manifest is written atomically through a
        temporary file. The returned path is POSIX-shaped regardless of platform.
        """
        identity_digest = hashlib.sha256(
            canvas_reference_identity(reference).encode("utf-8")
        ).hexdigest()
        basename = _win32_basename(source["absolutePath"])
        rel = f"{CANVAS_REFERENCE_MATERIALIZED_DIR}/{identity_digest}/{basename}"
        target = self.workspace.safe_resolve(rel)
        target_dir = _win32_dirname(target)
        os.makedirs(target_dir, exist_ok=True)

        source_dir = _win32_dirname(source["absolutePath"])
        location = hashlib.sha256(source_dir.encode("utf-8")).hexdigest()[
            :SOURCE_LINK_HASH_PREFIX_CHARS
        ]
        link_name = f"source-{location}"
        link_path = os.path.join(target_dir, link_name)
        try:
            # Why 用 junction 而不是 `os.symlink(..., target_is_directory=True)`：
            # 这里使用无条件 junction：Windows 上真符号链接需要提权，junction 不需要——同时是能跑的支。
            # 而 Windows 上真符号链接要 SeCreateSymbolicLinkPrivilege（管理员/开发者
            # 复用的是已在真机验证过的 junction 实现。
            # 复用的是 M6-d 真机验证过的那份实现（`symlink_dir._create_junction`）。
            _create_junction(source_dir, link_path)
        except FileExistsError:
            if os.path.realpath(link_path) != os.path.realpath(source_dir):
                raise

        manifest = os.path.join(target_dir, "reference.json")
        temporary_manifest = f"{manifest}.{uuid.uuid4()}.tmp"
        try:
            with open(temporary_manifest, "w", encoding="utf-8") as handle:
                handle.write(_js_json_stringify(reference))
            os.replace(temporary_manifest, manifest)
        finally:
            try:
                os.remove(temporary_manifest)
            except FileNotFoundError:
                pass

        return f"{posixpath.dirname(rel)}/{link_name}/{basename}"


# ── 纯助手 ────────────────────────────────────────────────────────────


def probe_image_dimensions(absolute_path: str) -> dict[str, Any] | None:
    """Image dimension probing is unavailable in this host.

    Returns ``None`` so metadata probing simply omits width/height. Replacing this
    function alone would enable dimensions without changing callers.
    """
    return None


def _is_regular_file(absolute_path: Any) -> bool:
    """Return whether a path is a regular file, following symlinks.

    This stat may raise; callers choose whether to swallow the error or propagate
    it.
    """
    return stat_module.S_ISREG(os.stat(absolute_path).st_mode)


def _dimension(dimensions: Any, key: str) -> Any:
    """Read an optional dimension value; non-mapping inputs yield ``None``."""
    if not isinstance(dimensions, dict):
        return None
    return dimensions.get(key)


def _js_positive(value: Any) -> Any:
    """Apply JavaScript truthiness plus a positive-number check.

    Booleans, non-numbers, non-finite values, and values at or below zero yield
    ``None``; otherwise the input value is returned.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value <= 0:
        return None
    return value


def _is_js_finite_number(value: Any) -> bool:
    """JavaScript ``Number.isFinite`` value semantics.

    Numbers are accepted regardless of Python int/float representation; booleans
    and non-numbers are rejected.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def _unavailable_message(reference: dict[str, Any]) -> str:
    """Build the ``引用不可用`` message.

    The subject name wins when present, including the empty string; the plain name
    is used only when the subject name is null/absent.
    """
    subject_name = reference.get("subjectName")
    name = subject_name if subject_name is not None else reference.get("name")
    return f"引用不可用：{name}"


def _js_json_stringify(value: Any) -> str:
    """Compact JSON serialization with non-ASCII text preserved.

    Equivalent to ``json.dumps`` without spaces and without ASCII escaping.
    """
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _win32_basename(path_value: str) -> str:
    """Windows-style basename: both slash kinds are separators.

    ``ntpath`` is used explicitly so behavior does not vary with the host platform.
    """
    return ntpath.basename(path_value)


def _win32_dirname(path_value: str) -> str:
    """Windows-style dirname; see ``_win32_basename``."""
    return ntpath.dirname(path_value)


def _error_code(error: BaseException) -> Any:
    """Return a JavaScript-style error code for an exception.

    ``OSError`` exposes ``errno`` rather than ``code``; mapping ``ENOENT`` here lets
    availability distinguish ``missing`` from ``unavailable``. Non-OSError
    exceptions without a code remain ``unavailable``.
    """
    code = getattr(error, "code", None)
    if code is not None:
        return code
    if isinstance(error, OSError) and error.errno == errno_module.ENOENT:
        return "ENOENT"
    return None


__all__ = [
    "CANVAS_REFERENCE_API",
    "CANVAS_REFERENCE_MATERIALIZED_DIR",
    "CANVAS_REFERENCE_MATERIALIZED_DIRS",
    "CANVAS_REFERENCE_PREFIX",
    "FfmpegUnavailableError",
    "InvalidReferenceIdentityError",
    "InvalidReferencesError",
    "InvalidSubjectReferenceError",
    "MAX_REFERENCES_PER_RESOLVE",
    "MATERIALIZED_HASH_PATTERN",
    "MATERIALIZED_SOURCE_LINK_PATTERN",
    "ProjectReferenceIndexUnavailableError",
    "ProjectReferenceSource",
    "REFERENCE_KINDS",
    "ReferenceUnavailableError",
    "SEARCH_QUERY_MAX_CHARS",
    "SUBJECT_SEARCH_LIMIT",
    "SubjectLibraryUnavailableError",
    "SubjectReferenceSource",
    "CanvasReferences",
    "canvas_reference_identity",
    "parse_reference",
    "probe_image_dimensions",
]

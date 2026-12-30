r"""O-1 · 项目归档网关五条路由（`server/routers/project_archive.py` + `canvas/vault_archive.py`）。

期望值来源（铁律：手算不算证据）：

- **契约来源** —— 路由契约表：DTO 类
  （本文用到的五个：`OpenCodeExportRequestDto`、
  `PrepareExportRequestDto`、`AssetHashesRequestDto`
、`OpenCodeImportRequestDto`、
  `VaultPathRewriteRequestDto`）；
  控制器五条方法体
  （装饰器，**五条都只有
  `@Post` + `@Body`、无 `@HttpCode`** ⇒ 上游服务默认 201）；
  服务侧 `snapshotVault`、`WorkspaceMismatchError`、
  `listAllVaultRowsForWorkspace`、`exportOpenCodeData`、
  `importOpenCodeData`、`rewriteVaultPaths`。
- **量具**：素材档按 `read().split("\n")` 的行读法口径核过；本文没有
  再跑一遍 bundle——**逐字文案**是从素材档 §2-§6 与简报 §一 抄下来的，素材档自己标明
  已按该量具实测。
- **对照边界**：服务层三件（快照/哈希/改写）在 `canvas/vault_archive.py`，路由线在
  `server/routers/project_archive.py`。本文件钉**路由线**：状态码族（五条恒 201 /
  400 / 413 / 500 / 503）、出网体逐键、DTO 逐格消息、以及三条真库往返
  （VACUUM INTO 快照、资产哈希、路径改写）。

⚠️ 接线：`src/server/app.py` 的注册由调度者做（本包不碰它）。本文件的 `client` 夹具
自己 `include_router`（`tests/lease_heartbeat_test.py` 的 `client` 夹具：裸
`FastAPI()`、接线断了本文件照跑）；接线后的判别格另加在接线族里。

## 偏离登记（报告栏 2 的摘要，逐条细节见交付报告）

- **export 恒空支**：本仓无 OpenCode 会话库 ⇒ `payload` 恒 `null`（有库时才发内容）。
- **import 非空 sessions ⇒ 503** `OPENCODE_SESSION_STORE_UNAVAILABLE`（有会话库时会落库；本仓
  无会话存储，**不静默假成功**）；`sessions` 缺失/非数组同归此支（那两格按
  TypeError→400）。
- **asset-hashes 键序**：`full_hash` 只进
  `metadata`、不占行键（`src/canvas/vault.py` 的 `Vault` 的「行形状」）⇒ 只发 `q:<quick_hash>:<size>` 一种键。
- **rewrite 自开连接**：`sqlite3.connect` 另开一条，
），不走仓库单连接纪律——第 6 个 assets 写者，欠账已列过。
"""

from __future__ import annotations

import logging
import re
import sqlite3
import tomllib
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from canvas.service import Canvas
from server.app import _DEFAULT_JSON_BODY_LIMIT_BYTES
from server.routers.assets import TEXT_ASSET_MAX_BODY_BYTES
from server.routers.project_archive import (
    ARCHIVE_APP_VERSION,
    ARCHIVE_JSON_LIMIT_BYTES,
    router as project_archive_router,
)

PREPARE_EXPORT_URL = "/api/projects/archive/prepare-export"
EXPORT_URL = "/api/projects/archive/export"
ASSET_HASHES_URL = "/api/projects/archive/asset-hashes"
IMPORT_URL = "/api/projects/archive/import"
REWRITE_VAULT_PATHS_URL = "/api/projects/archive/rewrite-vault-paths"
# ★ 自创面两条（O-2 第二段加进同一个 router；用例不在这边，在 O-2 的测试件里）。
EXPORT_ZIP_URL = "/api/projects/archive/export-zip"
IMPORT_ZIP_URL = "/api/projects/archive/import-zip"

ARCHIVE_FORMAT = "opencode-sessions-v1"

INVALID_REQUEST = "INVALID_REQUEST"
INVALID_JSON = "INVALID_JSON"
INTERNAL_ERROR = "INTERNAL_ERROR"
PAYLOAD_TOO_LARGE = "PAYLOAD_TOO_LARGE"
SESSION_STORE_UNAVAILABLE = "OPENCODE_SESSION_STORE_UNAVAILABLE"

ARCHIVE_LOGGER_NAME = "ProjectArchive"

# `path.posix.join(".stardust", ".tmp", `vault-snapshot-${randomUUID()}.sqlite`)`
#：uuid4 的规范写法（小写、连字符八-四-四-四-十二）。
SNAPSHOT_REL_PATH_RE = re.compile(
    r"^\.stardust/\.tmp/vault-snapshot-"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.sqlite$"
)

FOUR_ZEROS: dict[str, int] = {
    "insertedSessions": 0,
    "insertedMessages": 0,
    "insertedParts": 0,
    "insertedTodos": 0,
}


@contextmanager
def _client_for(service: Any) -> Iterator[TestClient]:
    """裸 `FastAPI()` + 自挂 router（接线归调度者；夹具只测路由体）。"""
    app = FastAPI()
    app.state.canvas_service = service
    app.include_router(project_archive_router)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    """真工作区 + 真 `Canvas`（`.stardust/index.sqlite` 真开库）——三条真库往返要用。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    service = Canvas(workspace / "canvas.json")
    with _client_for(service) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _vault(client: TestClient) -> Any:
    return client.app.state.canvas_service.vault  # type: ignore[attr-defined]


def _seed_asset(client: TestClient, name: str, content: bytes) -> dict[str, Any]:
    """经真实入册路径放一行资产（enroll 是唯一写者路径，先例 `test_assets_routes.py`）。"""
    target = _workspace(client) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    outcome = _vault(client).enroll_asset(str(target))
    assert outcome.kind == "enrolled"
    assert outcome.record is not None
    return outcome.record


class _StubVault:
    """行源替身：本族只消费 `list_all()` 与绑定目录两样。"""

    def __init__(self, workspace_dir: Any, rows: list[dict[str, Any]] | None = None) -> None:
        self.workspace_dir = workspace_dir
        self._rows = rows if rows is not None else []
        self.list_all_calls = 0

    def list_all(self) -> list[dict[str, Any]]:
        self.list_all_calls += 1
        return self._rows


class _BoomVault(_StubVault):
    """`list_all()` 炸的替身——哈希支的降级格（SQLite I/O/盘满/初始化失败的同一格）。"""

    def list_all(self) -> list[dict[str, Any]]:
        raise RuntimeError("vault exploded")


class _StubService:
    """`canvas_service` 替身：本族路由只读 `workspace_dir` 与 `vault`。"""

    def __init__(self, workspace_dir: Any, vault: Any) -> None:
        self.workspace_dir = workspace_dir
        self.vault = vault


# ══════════════════════════════════════════════════════════════════════
# 路由表：五条都在，都是 POST，路径逐字
# ══════════════════════════════════════════════════════════════════════


def test_五条路由都在_router_上() -> None:
    """`@Controller("api/projects/archive")`+ 五个 `@Post(<字面量>)`。

    ★ **订正（O-2 第二段，2026-10-01）**：本 router 同时成了 `export-zip` / `import-zip`
    两条**自创面**路由的宿主（本仓自创，见路由件 docstring
    的"自创面两条"一节；派发简报 §〇-1 明写复用本件）⇒ 路由表由 5 条变 7 条，本断言
    随之扩。**原五条契约面没有被稀释**：路径仍在下表逐条钉住，成功码 201 由 `tests/canvas/test_archive_bundler.py` 的
    `test_路由表_七条且新两条是200`（整表钉死）与本文件 `test_prepare_export_恒_201_并落快照文件` 钉住。
    """
    table = {
        (route.path, tuple(sorted(route.methods)))  # type: ignore[attr-defined]
        for route in project_archive_router.routes
    }
    assert table == {
        (PREPARE_EXPORT_URL, ("POST",)),
        (EXPORT_URL, ("POST",)),
        (ASSET_HASHES_URL, ("POST",)),
        (IMPORT_URL, ("POST",)),
        (REWRITE_VAULT_PATHS_URL, ("POST",)),
        (EXPORT_ZIP_URL, ("POST",)),
        (IMPORT_ZIP_URL, ("POST",)),
    }


def test_限流常量单源_三方同值() -> None:
    """`ARCHIVE_JSON_LIMIT_BYTES` 不是第二份真相（对照残留②的处置＝**单源钉**）。

    三方必须同值，任一方单独漂了这条就红：

    1. 本路由声明的 `ARCHIVE_JSON_LIMIT_BYTES`（四条路由宣称的口径）；
    2. `app.py` 中间件那条默认兜底 `_DEFAULT_JSON_BODY_LIMIT_BYTES`
       （`src/server/app.py` 的 `_DEFAULT_JSON_BODY_LIMIT_BYTES`，注解值 `102400`——无参 `json()` 的默认）；
    3. 四条路由**实际借用**的 reader 上限 `assets.py` 的 `TEXT_ASSET_MAX_BODY_BYTES`。
    """
    assert ARCHIVE_JSON_LIMIT_BYTES == _DEFAULT_JSON_BODY_LIMIT_BYTES
    assert TEXT_ASSET_MAX_BODY_BYTES == _DEFAULT_JSON_BODY_LIMIT_BYTES


def test_归档应用版本单源_与pyproject同值() -> None:
    """`ARCHIVE_APP_VERSION` 不是第二份真相（防漂钉，体例照上面那条三方单源）。

    该常量自称「与 `pyproject.toml` 的 `version` 同值」（路由件 `ARCHIVE_APP_VERSION`
    的 Why 注释 ＋ 模块 docstring）——两边任一方单独漂（改了 `pyproject` 版本忘了它、
    或反过来）这条就红。`pyproject.toml` 由本测试文件按仓根定位，不依赖 cwd。
    """
    pyproject = Path(__file__).resolve().parents[2] / "pyproject.toml"
    version = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]["version"]
    assert ARCHIVE_APP_VERSION == version


# ══════════════════════════════════════════════════════════════════════
# ① prepare-export（装饰器）
# ══════════════════════════════════════════════════════════════════════


def test_prepare_export_恒_201_并落快照文件(client: TestClient) -> None:
    """`{dir}` ⇒ 201 `{snapshotRelPath, sizeBytes}`，快照落 `<ws>/.stardust/.tmp/` 且是真库。"""
    workspace = _workspace(client)
    _seed_asset(client, "hero.png", b"hello world")

    response = client.post(PREPARE_EXPORT_URL, json={"dir": str(workspace)})

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"snapshotRelPath", "sizeBytes"}
    rel_path = body["snapshotRelPath"]
    assert SNAPSHOT_REL_PATH_RE.match(rel_path) is not None

    snapshot = workspace / ".stardust" / ".tmp" / rel_path.rsplit("/", 1)[1]
    assert snapshot.is_file()
    assert body["sizeBytes"] == snapshot.stat().st_size

    # VACUUM INTO 的产物是能打开的真库，且带走了已提交的那一行（单读事务一致时点）。
    connection = sqlite3.connect(snapshot)
    try:
        count = connection.execute("SELECT COUNT(*) FROM assets").fetchone()[0]
    finally:
        connection.close()
    assert count == 1


def test_prepare_export_两次调用文件名不同(client: TestClient) -> None:
    """`randomUUID()` 每次新起——两次调用两个快照，互不覆盖。"""
    workspace = _workspace(client)
    first = client.post(PREPARE_EXPORT_URL, json={"dir": str(workspace)})
    second = client.post(PREPARE_EXPORT_URL, json={"dir": str(workspace)})
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["snapshotRelPath"] != second.json()["snapshotRelPath"]


def test_prepare_export_mismatch_400_文案逐字(client: TestClient) -> None:
    """`body.dir` ≠ 绑定工作区 ⇒ 400，文案 = 原句两句拼接（+）。"""
    workspace = _workspace(client)
    other = str(workspace.parent / "somewhere-else")

    response = client.post(PREPARE_EXPORT_URL, json={"dir": other})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": (
            f"资产库快照失败：工作区不匹配：请求的是 {other}，"
            f"但网关资产库绑定的是 {workspace}"
        ),
    }


def test_prepare_export_快照失败_500(client: TestClient) -> None:
    """非 mismatch 的失败 ⇒ 500 `资产库快照失败：<message>`。

    造法：把 `<ws>/.stardust/.tmp` 先占成一个**文件**——`mkdir -p` 那步必然炸
    （的对位物）。用哨兵格证 500 支在，不钉 Python 的报错文案
    （V8 的 ENOTDIR 文案不可复现，登记在报告栏 2）。
    """
    workspace = _workspace(client)
    (workspace / ".stardust" / ".tmp").write_text("not a directory", encoding="utf-8")

    response = client.post(PREPARE_EXPORT_URL, json={"dir": str(workspace)})

    assert response.status_code == 500
    body = response.json()
    assert body["code"] == INTERNAL_ERROR
    assert body["message"].startswith("资产库快照失败：")


# ══════════════════════════════════════════════════════════════════════
# ② export（装饰器）
# ══════════════════════════════════════════════════════════════════════


def test_export_恒空支_payload_null(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    """`{dir}` ⇒ 201 `{payload: null}`：`payload === null` 是**没会话可打包**，不是错误
；同时落一条 `No OpenCode db … skipping` 风格 info。"""
    caplog.set_level(logging.INFO, logger=ARCHIVE_LOGGER_NAME)
    workspace = _workspace(client)

    response = client.post(EXPORT_URL, json={"dir": str(workspace)})

    assert response.status_code == 201
    assert response.json() == {"payload": None}
    assert any(
        "No OpenCode db" in record.getMessage() for record in caplog.records
    )


def test_export_带_sessionId_收下不用(client: TestClient) -> None:
    """`sessionId` 过 DTO（可选非空串）但**不消费**（我方无会话库）——恒空支不变。"""
    workspace = _workspace(client)
    response = client.post(EXPORT_URL, json={"dir": str(workspace), "sessionId": "ses_abc"})
    assert response.status_code == 201
    assert response.json() == {"payload": None}


def test_export_sessionId_为_null_照过_DTO(client: TestClient) -> None:
    """`@IsOptional` 对 `null` 同样放行——不是 400。"""
    workspace = _workspace(client)
    response = client.post(EXPORT_URL, json={"dir": str(workspace), "sessionId": None})
    assert response.status_code == 201
    assert response.json() == {"payload": None}


# ══════════════════════════════════════════════════════════════════════
# ③ asset-hashes（装饰器）
# ══════════════════════════════════════════════════════════════════════


def test_asset_hashes_真库_键是_q_hash_size(client: TestClient) -> None:
    """`{dir}` ⇒ 201 `{hashes: {path: "q:<quick_hash>:<size>"}}`。"""
    workspace = _workspace(client)
    row = _seed_asset(client, "hero.png", b"hello world")

    response = client.post(ASSET_HASHES_URL, json={"dir": str(workspace)})

    assert response.status_code == 201
    assert response.json() == {
        "hashes": {"hero.png": f"q:{row['quick_hash']}:{row['fileSize']}"}
    }
    assert row["fileSize"] == len(b"hello world")


def test_asset_hashes_选键矩阵() -> None:
    """行过滤逐格：非 active 丢、quick_hash 空丢、**size 0 照进键**（JS 真假值）。"""
    rows = [
        {"path": "keep.png", "status": "active", "quick_hash": "qh", "fileSize": 10},
        {"path": "zero.png", "status": "active", "quick_hash": "zh", "fileSize": 0},
        {"path": "blank.png", "status": "active", "quick_hash": "", "fileSize": 1},
        {"path": "null.png", "status": "active", "quick_hash": None, "fileSize": 1},
        {"path": "missing.png", "status": "missing", "quick_hash": "mh", "fileSize": 2},
    ]
    stub = _StubService("/ws", _StubVault("/ws", rows))
    with _client_for(stub) as client:
        response = client.post(ASSET_HASHES_URL, json={"dir": "/ws"})
    assert response.status_code == 201
    assert response.json() == {"hashes": {"keep.png": "q:qh:10", "zero.png": "q:zh:0"}}


def test_asset_hashes_mismatch_400_文案逐字(tmp_path: Path) -> None:
    """mismatch ⇒ 400 `asset-hashes 工作区不匹配：<原句 mismatch 句>`。"""
    requested = str(tmp_path / "requested")
    bound = str(tmp_path / "bound")
    # 绑定值是**服务自己**的 workspace_dir——请求里的 dir 是另一串。
    stub = _StubService(bound, _StubVault(bound))
    with _client_for(stub) as client:
        response = client.post(ASSET_HASHES_URL, json={"dir": requested})

    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": (
            "asset-hashes 工作区不匹配：工作区不匹配："
            f"请求的是 {requested}，但网关资产库绑定的是 {bound}"
        ),
    }


def test_asset_hashes_vault_炸_降级空表并_warn(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """其余 vault 错 ⇒ 201 `{hashes: {}}` + warn——导出不许被 hash 查询卡死。"""
    caplog.set_level(logging.WARNING, logger=ARCHIVE_LOGGER_NAME)
    stub = _StubService("/ws", _BoomVault("/ws"))
    with _client_for(stub) as client:
        response = client.post(ASSET_HASHES_URL, json={"dir": "/ws"})

    assert response.status_code == 201
    assert response.json() == {"hashes": {}}
    assert any(
        record.getMessage()
        == "asset-hashes failed for dir=/ws: vault exploded (returning empty map)"
        for record in caplog.records
    )


# ══════════════════════════════════════════════════════════════════════
# ④ import（装饰器）
# ══════════════════════════════════════════════════════════════════════


def test_import_空_sessions_回四个_0(client: TestClient) -> None:
    """`sessions.length === 0` ⇒ 四个 0——201，不碰任何别的东西。"""
    response = client.post(
        IMPORT_URL,
        json={
            "payload": {"format": ARCHIVE_FORMAT, "sessions": []},
            "oldDir": "C:/old",
            "newDir": "C:/new",
        },
    )
    assert response.status_code == 201
    assert response.json() == FOUR_ZEROS


def test_import_空串_sessions_同为长度零(client: TestClient) -> None:
    """JS 口径是 `.length === 0`——`""` 的长度也是 0 ⇒ 与空数组同格（照此实现，不按 Python 直觉）。"""
    response = client.post(
        IMPORT_URL,
        json={
            "payload": {"format": ARCHIVE_FORMAT, "sessions": ""},
            "oldDir": "C:/old",
            "newDir": "C:/new",
        },
    )
    assert response.status_code == 201
    assert response.json() == FOUR_ZEROS


def test_import_带_dbPath_零支行仍回四零(client: TestClient) -> None:
    """`dbPath` 收下（DTO 可选非空串）、此支不消费（登记）——不影响四零形状。"""
    response = client.post(
        IMPORT_URL,
        json={
            "payload": {"format": ARCHIVE_FORMAT, "sessions": []},
            "oldDir": "C:/old",
            "newDir": "C:/new",
            "dbPath": "C:/data/opencode.db",
        },
    )
    assert response.status_code == 201
    assert response.json() == FOUR_ZEROS


def test_import_坏_format_400_文案逐字(client: TestClient) -> None:
    """`format` 不认识 ⇒ 经 catch 归 400，文案 = 外层前缀 + 内层逐字（+）。"""
    response = client.post(
        IMPORT_URL,
        json={
            "payload": {"format": "nope", "sessions": []},
            "oldDir": "C:/old",
            "newDir": "C:/new",
        },
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": (
            "项目归档导入失败："
            "Unsupported OpenCode archive format: nope"
        ),
    }


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        pytest.param({}, "undefined", id="缺_format_键"),
        pytest.param({"format": None}, "null", id="format_是_null"),
        pytest.param({"format": 7}, "7", id="format_是数字"),
    ],
)
def test_import_format_缺或_null_的_JS_文案(
    client: TestClient, payload: Any, expected: str
) -> None:
    """`${payload.format}` 是 JS 模板串的 ToString：缺键 → `undefined`、null → `null`。"""
    response = client.post(
        IMPORT_URL,
        json={"payload": payload, "oldDir": "C:/old", "newDir": "C:/new"},
    )
    assert response.status_code == 400
    assert response.json()["message"] == (
        "项目归档导入失败："
        f"Unsupported OpenCode archive format: {expected}"
    )


@pytest.mark.parametrize(
    "sessions",
    [
        pytest.param([{"id": "ses_1"}], id="非空数组"),
        pytest.param({}, id="sessions_是对象"),
        pytest.param(5, id="sessions_是数字"),
        pytest.param("ab", id="sessions_是长度二的串"),
    ],
)
def test_import_非空_sessions_503(client: TestClient, sessions: Any) -> None:
    """★ 偏离：我方无 OpenCode 会话存储 ⇒ 503，**不静默假成功**（报告栏 2 逐条登记）。"""
    payload = {"format": ARCHIVE_FORMAT, "sessions": sessions}
    response = client.post(
        IMPORT_URL,
        json={"payload": payload, "oldDir": "C:/old", "newDir": "C:/new"},
    )
    assert response.status_code == 503
    assert response.json()["code"] == SESSION_STORE_UNAVAILABLE
    assert isinstance(response.json()["message"], str)
    assert response.json()["message"] != ""


def test_import_sessions_缺键_同归_503(client: TestClient) -> None:
    """`sessions` 整个缺：读 `.length` 处 TypeError ⇒ 经 catch 归 400；
    我方与"非空"同归 503（两种都不可导入）——登记在报告栏 2。"""
    response = client.post(
        IMPORT_URL,
        json={
            "payload": {"format": ARCHIVE_FORMAT},
            "oldDir": "C:/old",
            "newDir": "C:/new",
        },
    )
    assert response.status_code == 503
    assert response.json()["code"] == SESSION_STORE_UNAVAILABLE


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(None, id="payload_是_null"),
        pytest.param("x", id="payload_是字符串"),
        pytest.param(5, id="payload_是数字"),
        pytest.param([], id="payload_是数组"),
    ],
)
def test_import_payload_非对象_400_文案逐字(client: TestClient, payload: Any) -> None:
    """`payload` 非对象 ⇒ 400 `payload must be an object`。"""
    response = client.post(
        IMPORT_URL,
        json={"payload": payload, "oldDir": "C:/old", "newDir": "C:/new"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "payload must be an object",
    }


def test_import_payload_缺键_400(client: TestClient) -> None:
    """`payload` 整个缺 ⇒ DTO `@IsObject()` 先报同句。"""
    response = client.post(
        IMPORT_URL, json={"oldDir": "C:/old", "newDir": "C:/new"}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "payload must be an object",
    }


# ══════════════════════════════════════════════════════════════════════
# ⑤ rewrite-vault-paths（装饰器）
# ══════════════════════════════════════════════════════════════════════


def test_rewrite_真库_只计_path_命中(client: TestClient) -> None:
    """`rewritten` 只累计 `path` 的 changes；`candidate_path` 同步跑但**不计数**。"""
    workspace = _workspace(client)
    _seed_asset(client, "a.png", b"aaa")
    _seed_asset(client, "b.png", b"bbb")
    db_path = workspace / ".stardust" / "index.sqlite"

    # candidate_path 没有公开写口（候选合并口不在本包）——直改列摆现场，先例
    # `test_assets_routes.py:175-195` 的"手工改坏一份索引"同一手法。
    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "UPDATE assets SET candidate_path = ? WHERE path = ?", ("cand.png", "b.png")
        )
        connection.commit()
    finally:
        connection.close()

    response = client.post(
        REWRITE_VAULT_PATHS_URL,
        json={
            "vaultDbPath": str(db_path),
            "renames": [
                {"from": "a.png", "to": "a2.png"},
                {"from": "cand.png", "to": "cand2.png"},
            ],
        },
    )

    assert response.status_code == 201
    # path 命中 1 条（a.png），candidate 命中 1 条但不算分。
    assert response.json() == {"rewritten": 1}
    assert _vault(client).get_by_path("a.png") is None
    assert _vault(client).get_by_path("a2.png") is not None
    assert _vault(client).get_by_path("b.png")["candidate_path"] == "cand2.png"


def test_rewrite_空_renames_回零(client: TestClient) -> None:
    """`renames.length === 0` ⇒ `{rewritten: 0}`，连库都不开。"""
    workspace = _workspace(client)
    db_path = workspace / ".stardust" / "index.sqlite"
    response = client.post(
        REWRITE_VAULT_PATHS_URL, json={"vaultDbPath": str(db_path), "renames": []}
    )
    assert response.status_code == 201
    assert response.json() == {"rewritten": 0}


def test_rewrite_库不存在_回零(client: TestClient, tmp_path: Path) -> None:
    """绝对路径 + `index.sqlite` 但库不在 ⇒ 201 `{rewritten: 0}` + info。"""
    missing = str(tmp_path / "nope" / "index.sqlite")
    response = client.post(
        REWRITE_VAULT_PATHS_URL,
        json={"vaultDbPath": missing, "renames": [{"from": "a", "to": "b"}]},
    )
    assert response.status_code == 201
    assert response.json() == {"rewritten": 0}


@pytest.mark.parametrize(
    "db_path_factory",
    [
        pytest.param(lambda workspace: "relative/index.sqlite", id="非绝对路径"),
        pytest.param(lambda workspace: str(workspace / "other.sqlite"), id="basename_不对"),
    ],
)
def test_rewrite_守卫_500_文案逐字(
    client: TestClient, db_path_factory: Any
) -> None:
    """守卫抛 ⇒ 控制器 catch ⇒ 500 `资产库路径重写失败：<内层句>`。"""
    db_path = db_path_factory(_workspace(client))
    response = client.post(
        REWRITE_VAULT_PATHS_URL,
        json={"vaultDbPath": db_path, "renames": [{"from": "a", "to": "b"}]},
    )
    assert response.status_code == 500
    assert response.json() == {
        "code": INTERNAL_ERROR,
        "message": (
            "资产库路径重写失败：refusing to rewrite non-vault db path: "
            f"{db_path}"
        ),
    }


def test_rewrite_软跳非法条目(client: TestClient) -> None:
    """非字符串/空串的 `from`/`to` 软跳——不报错、计数零。"""
    workspace = _workspace(client)
    _seed_asset(client, "a.png", b"aaa")
    db_path = str(workspace / ".stardust" / "index.sqlite")
    response = client.post(
        REWRITE_VAULT_PATHS_URL,
        json={
            "vaultDbPath": db_path,
            "renames": [
                {"from": "", "to": "x.png"},
                {"from": "a.png", "to": ""},
                {"from": 1, "to": "x.png"},
                {"from": "a.png", "to": 2},
                {},
                "junk",
                7,
            ],
        },
    )
    assert response.status_code == 201
    assert response.json() == {"rewritten": 0}
    assert _vault(client).get_by_path("a.png") is not None


# ══════════════════════════════════════════════════════════════════════
# DTO 闸 + 解析层（全局 ValidationPipe 的 forbidNonWhitelisted 那一半）
# ══════════════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("url", "body", "message"),
    [
        pytest.param(PREPARE_EXPORT_URL, {}, "dir should not be empty", id="dir_缺"),
        pytest.param(PREPARE_EXPORT_URL, {"dir": ""}, "dir should not be empty", id="dir_空串"),
        pytest.param(PREPARE_EXPORT_URL, {"dir": None}, "dir should not be empty", id="dir_null"),
        pytest.param(PREPARE_EXPORT_URL, {"dir": 5}, "dir must be a string", id="dir_数字"),
        pytest.param(PREPARE_EXPORT_URL, {"dir": True}, "dir must be a string", id="dir_布尔"),
        pytest.param(
            PREPARE_EXPORT_URL,
            {"dir": "x", "extra": 1},
            "property extra should not exist",
            id="未知键先行",
        ),
        pytest.param(EXPORT_URL, {}, "dir should not be empty", id="export_dir_缺"),
        pytest.param(
            EXPORT_URL,
            {"dir": "x", "sessionId": ""},
            "sessionId should not be empty",
            id="sessionId_空串",
        ),
        pytest.param(
            EXPORT_URL,
            {"dir": "x", "sessionId": 7},
            "sessionId must be a string",
            id="sessionId_数字",
        ),
        pytest.param(ASSET_HASHES_URL, {}, "dir should not be empty", id="hash_dir_缺"),
        pytest.param(
            ASSET_HASHES_URL,
            {"dir": "x", "foo": 1},
            "property foo should not exist",
            id="hash_未知键",
        ),
        pytest.param(
            IMPORT_URL,
            {"oldDir": "a", "newDir": "b"},
            "payload must be an object",
            id="import_payload_缺",
        ),
        pytest.param(
            IMPORT_URL,
            {"payload": {}, "newDir": "b"},
            "oldDir should not be empty",
            id="import_oldDir_缺",
        ),
        pytest.param(
            IMPORT_URL,
            {"payload": {}, "oldDir": "a"},
            "newDir should not be empty",
            id="import_newDir_缺",
        ),
        pytest.param(
            IMPORT_URL,
            {"payload": {}, "oldDir": "a", "newDir": "b", "dbPath": ""},
            "dbPath should not be empty",
            id="import_dbPath_空串",
        ),
        pytest.param(
            IMPORT_URL,
            {"payload": {}, "oldDir": "a", "newDir": "b", "dbPath": 5},
            "dbPath must be a string",
            id="import_dbPath_数字",
        ),
        pytest.param(
            REWRITE_VAULT_PATHS_URL,
            {"renames": []},
            "vaultDbPath should not be empty",
            id="rewrite_vaultDbPath_缺",
        ),
        pytest.param(
            REWRITE_VAULT_PATHS_URL,
            {"vaultDbPath": "x"},
            "renames must be an array",
            id="rewrite_renames_缺",
        ),
        pytest.param(
            REWRITE_VAULT_PATHS_URL,
            {"vaultDbPath": "x", "renames": None},
            "renames must be an array",
            id="rewrite_renames_null",
        ),
        pytest.param(
            REWRITE_VAULT_PATHS_URL,
            {"vaultDbPath": "x", "renames": "nope"},
            "renames must be an array",
            id="rewrite_renames_字符串",
        ),
    ],
)
def test_dto_第一条消息逐字(client: TestClient, url: str, body: Any, message: str) -> None:
    """违规 ⇒ 400 `{code: INVALID_REQUEST, message: <第一条>}`；次序照 DTO 校验器
    （whitelist 先于逐字段，字段序 = 装饰器块次序，字段内 = 源装饰器序的倒序）。"""
    response = client.post(url, json=body)
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_REQUEST, "message": message}


def test_原型盲区键不算未知(client: TestClient) -> None:
    """`prototype` / `constructor` / `toString` 等十三键**不报** `should not exist`
    （M10-b 实跑过的两条机制，`dto_whitelist.PROTOTYPE_BLIND_KEYS` 同一把尺子）。"""
    workspace = _workspace(client)
    response = client.post(
        PREPARE_EXPORT_URL,
        json={"dir": str(workspace), "toString": 1, "constructor": 2, "prototype": 3},
    )
    assert response.status_code == 201


def test_数组_body_下标键先行(client: TestClient) -> None:
    """非空数组 body：whitelist 把下标当键 ⇒ 首条 `property 0 should not exist`
    （M10-b 实跑口径平移；本族未单独实跑，登记在报告栏 4）。"""
    response = client.post(
        PREPARE_EXPORT_URL,
        content=b'["a"]',
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "property 0 should not exist",
    }


def test_空_body_按空对象走_DTO(client: TestClient) -> None:
    """空 body ⇒ 请求体解析器回 `{}`（兜底那层）⇒ 掉进 DTO 第一条。"""
    response = client.post(
        PREPARE_EXPORT_URL, content=b"", headers={"content-type": "application/json"}
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "dir should not be empty",
    }


def test_坏_JSON_400_INVALID_JSON(client: TestClient) -> None:
    """strict 层：首字符不是 `{`/`[` 或解析失败 ⇒ 400 `{code: INVALID_JSON}`（无 message）。"""
    response = client.post(
        PREPARE_EXPORT_URL,
        content=b"nope",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400
    assert response.json() == {"code": INVALID_JSON}


def test_超过_100KB_413(client: TestClient) -> None:
    """四条无放宽挂载的路由落 请求体解析器默认 100kb⇒ 413。"""
    oversized = b"{}" + b" " * (100 * 1024)
    response = client.post(
        PREPARE_EXPORT_URL,
        content=oversized,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 413
    assert response.json() == {"code": PAYLOAD_TOO_LARGE}


def test_import_上限_是_256MB(client: TestClient) -> None:
    """`/api/projects/archive/import` 走 256mb 专用 parser（
    `src/server/app.py` 的 `_FILES_CONTENT_JSON_LIMIT_BYTES` 同值）——同一份 200KB 的体在别的路由 413，在这里**过得去**解析层。"""
    big = "x" * 200_000
    response = client.post(
        IMPORT_URL,
        json={"payload": big, "oldDir": "C:/old", "newDir": "C:/new"},
    )
    assert response.status_code == 400
    assert response.json() == {
        "code": INVALID_REQUEST,
        "message": "payload must be an object",
    }

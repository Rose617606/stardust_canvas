"""★ 接线测试：`app.py` 那几行 `include_router` 真在不在。

## 这个文件为什么存在

几条路由各自的测试文件里，夹具自己把 router 装了上去：

| 文件 | 夹具里那一行 |
|---|---|
| `tests/server/test_files_read_routes.py` | `app.include_router(files_read_router)`（夹具 `client`） |
| `tests/server/test_file_writes_routes.py` | `app.include_router(file_writes_router)`（夹具 `files_client`） |
| `tests/server/test_upload_import_routes.py` | `app.include_router(upload_import_router)`（夹具 `client`） |
| `tests/server/test_text_versions_routes.py` | `app.include_router(router)`（夹具 `client`） |
| `tests/server/test_project_assets_routes.py` | `app.include_router(project_assets_router)`（夹具 `client`） |
| `tests/server/test_thumbnail_routes.py` | `app.include_router(thumbnail.router)`（夹具 `client`） |
| `tests/server/test_video_stream_routes.py` | `app.include_router(video_stream.router)`（夹具 `client`） |
| `tests/server/test_video_playback_routes.py` | `app.include_router(video_playback.router)`（夹具 `client`） |
| `tests/server/test_audio_peaks_routes.py` | `app.include_router(audio_peaks.router)`（夹具 `client`） |

⇒ 那些用例测的是路由体。夹具把被测的那一段自己装上了，`app.py` 那一行有没有它们都照绿
——被测的那一段永远走不到、也永远不红。本文件补的正是这一段：自己 `create_app(...)`，
直接问「那条 include 在不在」。

## 一条判据：404 在这条路上有两种身份

| 情形 | 这一格回什么 |
|---|---|
| (a) `app.py` 那一行没写（路由根本没注册） | 404，框架体 `{"detail": "Not Found"}` |
| (b) 注册了、但业务对象找不到 | 也是 404（体是 `{"code": ..., "message": ...}`） |

分不开这两者的用例是装饰。所以下面几条一律挑一定成功的路径拿 200/201（M5 那条例外：
它挑的是「一定回业务 400 且带 `code`」——框架 404 给不出 `code`，这本身就是「接上了」的证据）。

⚠️ 例外不止一条：

- 存储 · 对账触发（`POST /api/assets/reconcile`）被 `GET /api/assets/{folder:path}` 盖住，
  「没接线」看到的是 405 + `allow: GET`，不是 404；判据见
  `test_未接线_这条路回的是405不是404_且说明是GET`。
- A2 的参数草稿口（`POST /api/comfyui/workflows/draft-parameters`）被同前缀的 GET
  `/api/comfyui/workflows/{workflow_id}` 按方法 PARTIAL 掉，「没接线」看到的同样是
  405 + `allow: GET`；判据见 A2 那一格的常量块。

## 每条用例分别盯哪一行（按名字搜，别按行号——行号会漂）

| 用例 | 路由模块 | `app.py` 注册区那一行 |
|---|---|---|
| `test_create_app_registers_files_read_route` | `server.routers.files_read` | `app.include_router(files_read_router)` |
| `test_create_app_registers_file_writes_route` | `server.routers.file_writes` | `app.include_router(file_writes_router)` |
| `test_create_app_registers_upload_import_route` | `server.routers.upload_import` | `app.include_router(upload_import_router)` |
| `test_create_app_registers_text_versions_route` | `server.routers.text_versions` | `app.include_router(text_versions_router)` |
| `test_create_app_registers_project_assets_route` | `server.routers.project_assets` | `app.include_router(project_assets_router)` |
| `test_create_app_registers_asset_center_routes` | `server.routers.asset_center` | `app.include_router(asset_center_router)` |
| `test_create_app_registers_m7_routes` | `server.routers.asset_preview`（3）+ `server.routers.canvas_references`（3） | `app.include_router(asset_preview_router)` / `app.include_router(canvas_references_router)` |
| `test_create_app_registers_m10_health_probe_routes` | `server.routers.health_probe`（3） | `app.include_router(health_probe_router)` |
| `test_create_app_registers_m10_lease_heartbeat_routes` | `server.routers.lease_heartbeat`（2） | `app.include_router(lease_heartbeat_router)` |
| `test_create_app_registers_m10_misc_ops_routes` | `server.routers.misc_ops`（3） | `app.include_router(misc_ops_router)` |
| `test_create_app_registers_m8_static_file_by_id_route` | `server.routers.files_by_id`（1） | `app.include_router(files_by_id_router)`（★ 次序承重） |
| `test_create_app_registers_m9_undo_route` | `server.routers.undo`（1） | `app.include_router(undo_router)` |
| `test_create_app_registers_assets_reconcile_route` | `server.routers.assets_reconcile`（1） | `app.include_router(assets_reconcile_router)` |
| `test_create_app_registers_thumbnail_route` | `server.routers.thumbnail`（2 个路由对象 / 1 条操作） | `app.include_router(thumbnail_router)` |
| `test_create_app_registers_video_stream_route` | `server.routers.video_stream`（2 个路由对象 / 1 条操作） | `app.include_router(video_stream_router)` |
| `test_create_app_registers_video_playback_route` | `server.routers.video_playback`（2 个路由对象 / 1 条操作） | `app.include_router(video_playback_router)` |
| `test_create_app_registers_audio_peaks_route` | `server.routers.audio_peaks`（2 个路由对象 / 1 条操作） | `app.include_router(audio_peaks_router)` |

★ 末四行是「守 2 个路由对象、但只守 1 条操作」的那一族（GET + HEAD 叠在同一个处理函数上），
也是第二个证人不能用路由表那份路径的四条：缩略图是 `openapi()` 里 `:path` 被抹掉 **+**
HEAD 不进 schema；视频流、播放与波形都没有转换器可抹、只差 HEAD 那一格（进不了 schema）。
四条差别都在各自的 docstring / 常量块里逐条写清了。

**第 6 条（M6 资产中心）与第 7 条（M7 预览 + 引用）是例外**：上面那套「挑一条一定成功的
路径拿 200/201/400」它们一条都没用——M6 一被请求就会在盘上建真库真附件；M7-c 那三条一被
请求就走同一套 M6 懒建服务（同一个根 → `~/StardustCanvas/.asset-center`）。那个目录已经污染过
两次（一次是 M6 的测试记下的；另一次未复核，这里只登记）。所以第 6 条改看 `app.routes`
里那 26 条在不在、第 7 条看那 6 条在不在，一个请求都不发。代价与换来的东西写在它们各自的
docstring 里。

## 终包（M10 a/b/c + M8 + M9）+ 存储 + 媒体两条各走哪条路——家族性质不同，别错套

| 族 | 条数 | 形状 | 为什么 |
|---|---|---|---|
| M10-a 探针 | 4 | 发请求（挑一定成功的路径 + 钉回话） | 前三条只回常量，不建库、不落盘、不碰 `app.state`；第四条 `GET /api/health/activity` 要 `app.state`（账本/易失票/在跑表三个源），但仍只读、源缺席也照回 200（`?drain=1` 那一半会真改租约那个进程级单例，本文件不打，归 `tests/server/test_health_activity_routes.py`） |
| M10-b 租约与心跳 | 2 | 不发请求（只读路由表） | 与 M10-a 性质相反，见该条 docstring（不是不想发，是本文件不替一个没有消费者的进程级单例撑腰） |
| M10-c 杂项 | 3 | 不发请求 | 三条里 `heic-preview` 要真 HEIC 字节、`yt-dlp` 的第二格会出网下二进制 |
| M8 静态文件第 2 条 | 1 | 不发请求 + ★ 次序哨兵 | 本文件不替 `asset_resolve` 造资产行；次序由「路由表里的先后」判，比发请求更直接（见该条 docstring） |
| M9 撤销栈 | 1 | 不发请求 | 它是进程级单例的写面（`vault` 绑定），发请求就得在用例里管收尾 |
| 存储 · 对账触发 | 1 | 不发请求（+ 一条不守 `app.py` 的 405 哨兵） | 一被请求就真走盘 + 写回整份 `vault.json` |
| 媒体第 1 条 · 缩略图 | 2 | 发请求（挑一定失败的那格：业务 404 + 钉体） | `os.stat` 在 `mkdir` 之前（`src/canvas/thumbnail_service.py` 的 `Thumbnail.get_thumbnail`）⇒ 文件不在时一个字节都不落盘；200 那格要看 ffmpeg，不进本文件 |
| 媒体第 2 条 · 视频流 | 2 | 发请求（没给 `path` 的 400 + 文件不在的 404，都钉体） | `os.stat` 在扩展名那关与 `_require_ffmpeg()` 之前（`src/canvas/video_stream_service.py` 的 `get_video_playback_for_absolute_path`）⇒ 这两格一个字节都不落盘、也不问 ffmpeg；200 / `Range` 那两格要看 ffmpeg，不进本文件 |
| 媒体第 3 条 · 播放 | 2 | 发请求（没给 `source` 的 400 + 坏 `source` 的 400 + 文件不在的 404，都钉体） | 前两格在处理器的判据段就回（`video_playback.py` 的 `serve_video_playback` 开头连 URL 都不解、`resolve_playback_source` 那一步解 URL 失败）；第三格 `os.stat` 在扩展名那关与 `_require_ffmpeg()` 之前 ⇒ 三格一个字节都不落盘；200 / `Range` 那两格要看 ffmpeg，不进本文件 |
| 媒体第 4 条 · 波形 | 2 | 发请求（没给 `path` 的 400 + 越界的 400 + 文件不在的 404，都钉体） | 第一格在处理器的第一句就回（`src/server/routers/audio_peaks.py` 的 `serve_audio_peaks` 开头连 stat 都不做）；第二格死在服务层 `_safe_resolve`，它排在 `os.stat`（同模块的 `_stat_mtime_ms`）之前；第三格在扩展名那关（同模块的 `EXT_TYPE_MAP` 判据）与 `mkdir`（同模块的 `peaks_dir.mkdir`）之前 ⇒ 三格一个字节都不落盘；200 / 500 那两格要看 ffmpeg，不进本文件 |

**那张表是集合相等**：接完本文件守着的接线账 = 26（M6）+ 6（M7）+ 9（M10 a4+b2+c3）
+ 1（M8）+ 1（M9）+ 1（存储 · 对账触发）+ 2（媒体第 1 条 · 缩略图）+ 2（媒体第 2 条 · 视频流）
+ 2（媒体第 3 条 · 播放）+ 2（媒体第 4 条 · 波形）= 52 条（按路由对象计）。
⚠️ 52 是本文件的合计，不是任何一张表的条数闸——每张表各自还有自己的条数闸
（M6 是 26、M7 是 6、M10-a 是 4、缩略图是 2、视频流是 2、播放是 2、波形是 2…）。

⚠️ 上表只列「守某一行 `include_router`」的用例。存储那两族多了一条不守任何行的用例
——`test_未接线_这条路回的是405不是404_且说明是GET`：它守的是「这条路上『没接线』的签名
是 405 不是 404」这条判据本身（那一条路被 `GET /api/assets/{folder:path}` 盖住），
与 `app.py` 接没接无关。

`app.py` 的注册区就在 `create_app` 体内（import 写在函数体里——那些模块
`from server import app as server_app`，绑模块不绑属性，写在文件头会当场 `ImportError`；
服务不传参，各模块从 `request.app.state.canvas_service` 取，再建一个 `Canvas`
就是第二个写者）。

## 本文件守的家族与同组文件

本文件守 M1-a / M1-b / M1-c / M5 / M4 五条，以及后来追加到本文件的各条；
其余家族在各自的 `test_app_router_wiring_*.py` 里：M6 资产中心、M7 预览 + 引用、
终包五族（M10-a/b/c + M8 + M9）、存储 · 对账触发、媒体四条（缩略图 / 视频流 / 播放 / 波形）、
D8-B 依赖图。`test_diagnostics.py` 自带 A7 诊断包的接线牙，没有独立哨兵文件。

## 跑法

* 整组（同组文件一起）：`python -m pytest -q tests/server -k app_router_wiring`
* 全量（真闸，别只跑一个文件就算过）：`python -m pytest -q`
* 本文件的精确路径只跑本文件这 22 条（其余家族搬去了各自的文件）。

## 末尾那些「牙齿台账」是历史读数

各节台账是更早的实测记录（「逐条注释掉 `app.py` 那一行 → 对应用例红」那一轮）。
那些 `1 failed, 4 passed` 之类的读数是当时跑的，不是本次重跑的；新族没有重做那些突变，
只做了四族各一刀。读台账时请按「这一族有过这样的牙」读，别按「现在跑一次也长这样」读。
"""


from __future__ import annotations

from pathlib import Path

import pytest

from tests.server.router_wiring_support import (
    FRAMEWORK_NOT_FOUND_DETAIL,
    _assert_family_registered,
    _created_app,
    _real_app_client,
)


def test_create_app_registers_files_read_route(tmp_path: Path) -> None:
    """M1-a `server.routers.files_read` → `GET /api/workspace` → 200 + `{"dir": <工作区根>}`。

    挑它的理由：这条只读内存、不碰盘（`files_read.get_workspace`：`{dir:
    workspace.baseDir}`），所以成败只取决于「这条路由在不在 app 上」。

    只断言状态码不够——再加一层：`dir` 必须等于 `create_app` 收到的那个 canvas 文件的
    父目录。200 只有「路由接上了且回话的是我们那个处理函数」才出得来（别的路由不会恰好
    回出这个目录）。

    ## 这一条的「牙」

    把 `app.py` 的 `app.include_router(files_read_router)` 注释掉再跑本文件 → 本用例红
    （`AssertionError: {"detail":"Not Found"}`）；改回来即绿。五条逐行的实测记录见本文件
    末尾「牙齿台账」。
    """
    client, workspace = _real_app_client(tmp_path)

    response = client.get("/api/workspace")

    assert response.status_code == 200, response.text
    assert response.json() == {"dir": str(workspace)}


def test_create_app_registers_file_writes_route(tmp_path: Path) -> None:
    """M1-b `server.routers.file_writes` → `POST /api/files/mkdir` → 201 + `{"ok": True}`。

    挑它的理由：`mkdir` 的入参只有 `path`、目标目录一定建得出来（工作区里一个相对路径），
    不依赖任何既有资产。

    断言里还有一条盘上证据：那个子目录真的被建出来了——201 之外再钉住「请求确实走到了
    处理函数里、而且真干了活」。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例）。
    """
    client, workspace = _real_app_client(tmp_path)

    response = client.post("/api/files/mkdir", json={"path": "wired/sub"})

    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True}
    assert (workspace / "wired" / "sub").is_dir()


def test_create_app_registers_upload_import_route(tmp_path: Path) -> None:
    """M1-c `server.routers.upload_import` → `POST /api/upload/staging/delete` → 201 + `{"ok": True}`。

    挑它的理由：空数组是这条路由最省的一定成功路径——`delete_staged_files` 拿到空列表
    什么都不做，直接回话；不需要先造一个暂存文件（那要经服务层落盘，会把本用例的成败
    绑到别的模块上）。

    ⚠️ 这一格不是 200 而是 201：状态码是契约，以本仓路由声明为准，别按「删除是写语义
    还是读语义」去推。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例）。
    """
    client, _ = _real_app_client(tmp_path)

    response = client.post("/api/upload/staging/delete", json={"paths": []})

    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True}


def test_create_app_registers_text_versions_route(tmp_path: Path) -> None:
    """M5 `server.routers.text_versions` → `GET /api/files/versions` → 400 + 业务 `code`。

    这一条故意挑了一条「一定失败」的路径：两个参数都缺时，路由自己回
    `{"code": "INVALID_REQUEST", "message": "assetId or path is required"}`。

    ## Why 它照样是「接上了」的证据

    框架的 404 长这样：`{"detail": "Not Found"}`——没有 `code` 键。
    所以这一条断言三样：① 状态码是 400（不是 404）② 体是我们那句业务体
    ③ 体里没有 `detail` 这个键。三条一起，路由没接上时一条都过不去。

    （与 `test_media_files_routes.py` 那条同一个道理：那边靠「200 + 真字节」，
    这边靠「业务码 + 我们自己那句话」。）

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例，且失败消息正是
    `{"detail":"Not Found"}`——上面那张两身份表就是这么来的）。
    """
    client, _ = _real_app_client(tmp_path)

    response = client.get("/api/files/versions")

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "INVALID_REQUEST",
        "message": "assetId or path is required",
    }
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


def test_create_app_registers_project_assets_route(tmp_path: Path) -> None:
    """M4 `server.routers.project_assets` → `GET /api/files/project-asset-mention-search`
    → 200 + `{"items": [], "truncated": False}`。

    挑它的理由：空工作区没有锚点 ⇒ 扫描结果恒为空信封。这条与 `GET /api/files/workspace`
    不同——它真的走一遍工作区扫描，所以 200 还顺带证明「路由挂上了、服务也拿到手了」
    （服务是模块级单例 `canvas.mention_search.get_mention_search_service()`，不依赖
    `app.state`）。

    键序也钉住（`items` 在前）：键序是响应契约的一部分，改顺序就是改契约。

    牙齿见末尾「牙齿台账」（注释掉那一行 → 只红本用例）。
    """
    client, _ = _real_app_client(tmp_path)

    response = client.get("/api/files/project-asset-mention-search")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {"items": [], "truncated": False}
    assert list(body) == ["items", "truncated"]


# ── 牙齿台账（2026-09-22 实测：逐条注释掉 `app.py` 那一行 → 对应用例红）──────
#
# 跑法：把 `app.include_router(<route>_router)` 那一行注释掉 → 跑本文件
# （`.venv\Scripts\python.exe -m pytest tests\server\test_app_router_wiring.py -q`）
# → 恢复 → 下一行。
#
# | 注释掉的行 | 结果 | 是哪一条红 |
# |---|---|---|
# | `files_read_router`      | 1 failed, 4 passed | `test_create_app_registers_files_read_route`      |
# | `file_writes_router`     | 1 failed, 4 passed | `test_create_app_registers_file_writes_route`     |
# | `upload_import_router`   | 1 failed, 4 passed | `test_create_app_registers_upload_import_route`   |
# | `text_versions_router`   | 1 failed, 4 passed | `test_create_app_registers_text_versions_route`   |
# | `project_assets_router`  | 1 failed, 4 passed | `test_create_app_registers_project_assets_route`  |
#
# 五行的失败消息相同：`AssertionError: {"detail":"Not Found"}`——
# 这正是上面那张「两种身份」表里 (a) 那一格，实测撞出来的，不是推断的。
#
# 1:1 映射（每一行只红它自己那一个用例）：所以这份台账同时证明两件事——
# ① 五条用例各自都有牙；② 没有一条是「被别人的行连累红的」（否则某一行会红两条）。
# 全程 `app.py` 末尾 `git diff` 为空（注释是临时动作，已恢复），改回后重跑 5 passed。
#


# ── A1 · comfyui 工作流清单 / 详情（7 个路由对象 / 7 条操作）──────────────────
#
# 家族：`server.routers.comfyui_workflows`。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(comfyui_workflows_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/comfyui/workflows` | `src/server/routers/comfyui_workflows.py` 的 `WORKFLOWS_PATH` + `list_workflows_route` 的装饰器 |
# | 2 | `GET /api/comfyui/workflows/{workflow_id}` | 同模块的 `WORKFLOW_DETAIL_PATH`（= 上一条 + `"/{workflow_id}"`）+ `get_workflow_route` 的装饰器 |
# | 3 | `DELETE /api/comfyui/workflows/{workflow_id}` | 与第 2 条同路径、不同方法 |
# | 4 | `POST /api/comfyui/runs` | 同模块的 `RUNS_REGISTER_PATH` + `register_run_route` 的装饰器 |
# | 5 | `GET /api/comfyui/workflows/{workflow_id}/dependencies` | 同模块的 `WORKFLOW_DEPENDENCIES_PATH` + `workflow_dependencies_route` 的装饰器 |
# | 6 | `PUT /api/comfyui/workflows/{workflow_id}/executable` | 同模块的 `WORKFLOW_EXECUTABLE_PATH` + `save_executable_snapshot_route` 的装饰器 |
# | 7 | `PUT /api/comfyui/workflows/{workflow_id}/editable` | 同模块的 `WORKFLOW_EDITABLE_PATH` + `save_edited_workflow_route` 的装饰器 |
#
# 参数段名 `{workflow_id}` 以本仓 router 的常量与装饰器为准——钉的是落进
# `app.routes` 的那一串。
#
# ## 与 `tests/server/test_comfyui_workflows_routes.py` 的分工（别把两条当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `include_router(被测模块那个真 router)`，测的是
# 路由体（状态码 / 体形状 / 七个键）——夹具自己把 router 装了上去，全程不碰 `app.py`
# ⇒ 它测不到「那一行在不在」这一格。本用例测的正是那一格——两者互补。
#
# ## 为什么不发请求（本文件一条「只读路由表」的族）
#
# 两条只读路由的处理器都要真读工作流库（`WorkflowLibrary()` 会去列/读本机那个工作流
# 目录）——打一枪就把本用例的成败绑到宿主机上那个目录的内容（目录配错 / 盘上有坏文件
# ⇒ 500）。本用例问的是「那条 include 在不在」，读路由表比发请求更近、且一个字节都不
# 落盘、不碰 `app.state`。
# ⚠️ 代价照实说：本用例证明了「这些都在表里」，没有证明「请求真回 200 / 404」——
# 后一半由 `tests/server/test_comfyui_workflows_routes.py` 那一族负责（它真出体）。
#
A1_COMFYUI_WORKFLOWS_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/comfyui/workflows"),
    ("GET", "/api/comfyui/workflows/{workflow_id}"),
    # ★ DELETE 与 A1 详情同一条路径、不同方法。
    # 本族按路径收（`router_wiring_support.py` 的 `if route.path in expected_paths`）
    # ⇒ 不补这一格，集合相等与条数两处会一起红（那条红是对的：本族的 HTTP 面真变了）。
    ("DELETE", "/api/comfyui/workflows/{workflow_id}"),
    # ★ 四条同属本族：它们吃的是同一个 router 对象 ⇒ `app.py` 零改动；
    # 注册行现读 `src/server/app.py` 的 `create_app`。
    # 四条 `(方法, 路径)` 取自 router 模块的常量与装饰器（见上面那张表的第 4～7 行）。
    # ⚠️ 成功状态码不进本用例的判据：判据钉的是 `(方法, 路径, 模块)` 三元组与条数；
    # 状态码与体形状归 `tests/server/test_comfyui_workflows_routes.py` 那一族。
    # ⚠️ 覆盖面照实登记：本族落在 `app.routes` 上的路由不止这 7 条——
    # `…/{workflow_id}/export`／`…/agent-access`／`…/metadata` 这些兄弟没有收进来。
    # 判据按路径收（`router_wiring_support.py` 的 `if route.path in expected_paths`）
    # ⇒ 没进期望表的路径不影响红绿；收哪些是覆盖面的决定，不是漏做。
    ("POST", "/api/comfyui/runs"),
    ("GET", "/api/comfyui/workflows/{workflow_id}/dependencies"),
    ("PUT", "/api/comfyui/workflows/{workflow_id}/executable"),
    ("PUT", "/api/comfyui/workflows/{workflow_id}/editable"),
)
A1_COMFYUI_WORKFLOWS_ROUTE_COUNT = 7
A1_COMFYUI_WORKFLOWS_ROUTES_MODULE = "server.routers.comfyui_workflows"


def test_create_app_registers_comfyui_workflows_routes(tmp_path: Path) -> None:
    """A1 `server.routers.comfyui_workflows`（7）→ 那七条都挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一个判据，期望值是本族自己的表。

    ## ★ 次序：无冲突（本仓那条硬约束在这里不适用）

    本仓那条硬约束说的是 `/files/id/...` 必须排在 `/files/{requested_path:path}`
    之前（通配的 `path` 转换器吃斜杠，排到后面就被吃掉）。本族两条路径问下来是无冲突：

    1. 全表三条吃斜杠的通配是 `/files/{requested_path:path}`、
       `/api/assets/{folder:path}`、`/api/thumbnail/{requested_path:path}`——前缀都不是
       `/api/comfyui/`，一条都盖不到本族。
    2. 实测（真 `create_app()` 摊平路由表，只建 app 不发请求）：
       `/api/comfyui/workflows` 与 `/api/comfyui/workflows/wf-a` 各恰好命中本模块 1 条，
       没有一条既有路由能接走这两个请求 ⇒ `app.py` 里那一行放哪儿都行，本用例不断言
       次序。

    ## 牙齿台账

    把 `app.include_router(comfyui_workflows_router)` 注释掉 → 本用例红，失败消息不是
    框架那条 `{"detail":"Not Found"}`，而是差集打印出缺的元组
    （`_assert_family_registered` 的第 ② 层）。恢复后重跑全绿；恢复前后的 `app.py`
    sha256 相同。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        A1_COMFYUI_WORKFLOWS_OPERATIONS,
        A1_COMFYUI_WORKFLOWS_ROUTES_MODULE,
        A1_COMFYUI_WORKFLOWS_ROUTE_COUNT,
    )


# ── A5 · 队列汇总 / 两条取消（3 个路由对象 / 3 条操作）────────────────────────
#
# 家族：`server.routers.generation_queue`（1 只读 + 2 写）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(generation_queue_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/generation-queue/summary` | `generation_queue.py` 的 `@router.get("/api/generation-queue/summary")` |
# | 2 | `POST /api/generation-queue/cancel` | 同模块的 `@router.post(…, status_code=201)` |
# | 3 | `POST /api/generation/cancel` | 同模块的 `@router.post(…, status_code=201)` |
#
# 三条的路径都是内联字面量（该模块没有 PATH 常量可引）——钉的是落进 `app.routes` 的
# 那一串，所以以装饰器为准。
# ⚠️ 后两条的 `status_code=status.HTTP_201_CREATED` 不进本用例的判据：本用例钉的是
# `(方法, 路径, 模块)` 三元组与条数，状态码归
# `tests/server/test_generation_queue_routes.py` 那一族（它真发请求、真钉 201）。
#
# ## 与 `tests/server/test_generation_queue_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是 `create_app(...)` + 自己再 `include_router(generation_queue_router)`
# 补一行，测的是路由体（状态码 / 体形状 / 早退支）——正因为它自己补了那一行，
# `app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例测的正是
# 那一格——两者互补。
#
# ## 为什么不发请求（本文件一条「只读路由表」的族）
#
# 三条的处理器都要 `app.state.canvas_group_executor.generate_engine`（账本 / 云端客户端）
# ——那是进程级单例，发请求就得在用例里管它的收尾（同 M10-b 那一条的理由）。而
# `POST /api/generation/cancel` 的主支会真打云端 `interrupt`（那一族的用例把它换成
# `_FakeInterrupt` 才敢跑）。本用例问的是「那条 include 在不在」，读路由表比发请求更近、
# 且一个字节都不落盘、不碰 `app.state`、不出网。
# ⚠️ 代价照实说：本用例证明了「三条都在表里」，没有证明「请求真回 200 / 201 / 413」。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 本族三条与 `/api/generate*` 那一族路径逐条不同（`/api/generation-queue/summary`、
#    `/api/generation-queue/cancel`、`/api/generation/cancel` 对 `/api/generate/image…`
#    那一族；第三段是 `generation` 而非 `generate`）⇒ 两边互不吃请求；且
#    `generation_router` 是另一条 include 行，本族的注册位与它无关。请求体解析器限额表
#    按段边界匹配（`path == prefix or path.startswith(prefix + "/")`，
#    `_mount_path_matches`），与路由表是两码事；本族三条都不命中 `/api/generate` 前缀
#    （走默认上限 `MAX_REQUEST_BODY_BYTES`）。
# 2. 真正的近邻是 `/api/canvas/generation/reconcile`、`/api/canvas/generation-task`
#    （前缀不同）——一条都盖不到本族。
# 3. 全表五条吃斜杠的通配是 `/api/assets/{folder:path}`、`/files/{requested_path:path}`
#    （HEAD + GET）、`/api/thumbnail/{requested_path:path}`（HEAD + GET）——前缀都不是
#    `/api/generation`，一条都盖不到本族。
# 4. 实测（真 `create_app()` 摊平路由表，只建 app 不发请求）：三条样路径各恰好命中
#    本模块 1 条；反向（本族三条的正则去匹配全表其余路径）命中 0 条。⇒ 两个方向都
#    恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
A5_GENERATION_QUEUE_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/generation-queue/summary"),
    ("POST", "/api/generation-queue/cancel"),
    ("POST", "/api/generation/cancel"),
)
A5_GENERATION_QUEUE_ROUTE_COUNT = 3
A5_GENERATION_QUEUE_ROUTES_MODULE = "server.routers.generation_queue"


def test_create_app_registers_generation_queue_routes(tmp_path: Path) -> None:
    """A5 `server.routers.generation_queue`（3）→ 那三条都挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：三条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形。

    次序与「`/api/generate*` 邻座」这条担心的证据，逐条写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(generation_queue_router)` 注释掉 → 本用例红，失败消息是差集
    打印出缺的三条（`_assert_family_registered` 的第 ② 层）。恢复后重跑全绿；恢复前后的
    `app.py` sha256 相同。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        A5_GENERATION_QUEUE_OPERATIONS,
        A5_GENERATION_QUEUE_ROUTES_MODULE,
        A5_GENERATION_QUEUE_ROUTE_COUNT,
    )


# ── A4 · 任务查询口（1 个路由对象 / 1 条操作）────────────────────────────────
#
# 家族：`server.routers.generation_task_query`（1 条只读）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(generation_task_query_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/generate/tasks/{task_id}/query` | `generation_task_query.py` 的 `TASK_QUERY_PATH` + `generation_task_query_route` 上的 `@router.get(TASK_QUERY_PATH)` |
#
# 段名 `{task_id}`（下划线、不是驼峰）不是随手起的：它跟着本仓 `TASK_QUERY_PATH`
# 常量走，参数段写在花括号里——钉的是落进 `app.routes` 的那一串。
# ⚠️ 本族只有 GET、没有 HEAD 同形的那一格（与媒体四条不同），所以是 1 个路由对象 /
# 1 条操作。
#
# ## 与 `tests/server/test_generation_task_query_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是 `create_app(...)` + 自己再 `include_router(generation_task_query_router)`
# 补一行，测的是路由体（P／S／404／400／409a／409b 六支的状态码与体）——正因为它自己
# 补了那一行，`app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。
# 本用例测的正是那一格——两者互补。
#
# ## 为什么不发请求（本文件一条「只读路由表」的族）
#
# 处理函数要 `app.state.canvas_group_executor.generate_engine` 的两样东西：账本
# （`.ledger`）与落点根（`.output_root`，`app.py` 建引擎时给的是工作区根）——六支里
# 除 400 那一支外，每一支都要真读盘（在途那支读
# `<工作区根>/.stardust/active-generations.json`；成功／404 那支按落点模板扫产出目录树）。
# 发一枪就把本用例的成败绑到宿主机上那两棵树的内容上（同 M10-b / A5 那一条理由）。
# 本用例问的是「那条 include 在不在」，读路由表比发请求更近、且一个字节都不读、不碰
# `app.state`。
# ⚠️ 代价照实说：本用例证明了「那一条在表里」，没有证明「请求真回 200 / 404 / 409」。
# 后一半由 `tests/server/test_generation_task_query_routes.py` 那一族负责。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. ★ 与 A5 那格口径不同的一条：本族路径 `/api/generate/tasks/{task_id}/query`
#    确实落在 请求体解析器限额挂载行 `("/api/generate", "json", _GENERATE_JSON_LIMIT_BYTES)`
#    （`src/server/app.py` 的 `_body_parser_mounts`）的段边界前缀下——实测
#    `_mount_path_matches("/api/generate/tasks/abc/query", "/api/generate")` → True，
#    `_effective_parser_limit(那条路径, "application/json")` → 16777216（= 16MB）。
#    ⚠️ 但这不构成路由冲突：那是中间件那一侧的上限表（不是路由）、不接走请求；而本族
#    这条是 GET、处理函数一个字节 body 都不读 ⇒ 上限配多少都不改这条路的回话。
#    照实登记，不当作冲突（A5 那格量的是「不命中」，本格量的是「命中但不承重」）。
# 2. 本族路径与其它 `/api/generate*` 路径逐条不同（`/api/generate/image|video`、
#    `/api/generate/metrics`、两条 `/submit` 口都在别的族）——本族的样路径仍恰好命中
#    本模块 1 条，次序结论不变。
# 3. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/files/{requested_path:path}`、
#    `/api/assets/{folder:path}`、`/api/thumbnail/{requested_path:path}`——前缀都不是
#    `/api/generate`，一条都盖不到本族。
# 4. 实测（真 `create_app()` 摊平路由表 `_iter_registered_routes`，只建 app、不发请求）：
#    本族路径恰好命中 1 条；反向（本族这条的正则去匹配全表其余路径）命中 0 条。
#    ⇒ 两个方向都恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
A4_GENERATION_TASK_QUERY_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/generate/tasks/{task_id}/query"),
)
A4_GENERATION_TASK_QUERY_ROUTE_COUNT = 1
A4_GENERATION_TASK_QUERY_ROUTES_MODULE = "server.routers.generation_task_query"


def test_create_app_registers_generation_task_query_route(tmp_path: Path) -> None:
    """A4 `server.routers.generation_task_query`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形。

    次序与「`/api/generate` 限额挂载行」这一格的证据，逐条写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(generation_task_query_router)` 注释掉 → 本用例红，失败消息是
    差集打印出缺的那一条（`_assert_family_registered` 的第 ② 层）。恢复后重跑全绿；
    恢复前后的 `app.py` sha256 相同。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        A4_GENERATION_TASK_QUERY_OPERATIONS,
        A4_GENERATION_TASK_QUERY_ROUTES_MODULE,
        A4_GENERATION_TASK_QUERY_ROUTE_COUNT,
    )


# ── B1 · 模型目录六条（6 个路由对象 / 6 条操作）────────────────────────────────
#
# 家族：`server.routers.model_catalog`（6 条只读，六条全是 GET）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(model_catalog_router)`。
#
# ## 六条 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/models` | `model_catalog.py` 的 `MODELS_PATH` + `@router.get(MODELS_PATH)` |
# | 2 | `GET /api/v1/models/config` | 同模块的 `MODELS_CONFIG_PATH` + `@router.get(...)` |
# | 3 | `GET /api/models/image` | 同模块的 `IMAGE_MODELS_PATH` + `@router.get(...)` |
# | 4 | `GET /api/models/video` | 同模块的 `VIDEO_MODELS_PATH` + `@router.get(...)` |
# | 5 | `GET /api/mention-models` | 同模块的 `MENTION_MODELS_PATH` + `@router.get(...)` |
# | 6 | `GET /api/models/speech` | 同模块的 `SPEECH_MODELS_PATH` + `@router.get(...)` |
#
# 六条路径没有一条带参数段（没有 `{}`）——该模块的路径常量不带前导斜杠，装饰器里那串
# 就是完整路径。钉的是落进 `app.routes` 的那一串，所以以常量/装饰器为准。
# ⚠️ 本族 6 个路由对象 / 6 条操作（六条都是 GET、没有 HEAD 同形那一格，与媒体四条不同）。
# ⚠️ `/api/models/music` 不在本表（该目录已撤），守卫在
# `tests/server/test_model_catalog_routes.py` 的专用用例里。
#
# ## 与 `tests/server/test_model_catalog_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是 `create_app(...)` + 自己再 `include_router(model_catalog_router)`
# 补一行，测的是路由体（体形状 / 键序 / 云条目形状）——正因为它自己补了那一行，
# `app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例测的正是
# 那一格——两者互补。
#
# ## 为什么不发请求（本文件一条「只读路由表」的族）——照实说，这条理由与前几族不同
#
# 前面那几族（M10-b / M10-c / M8 / M9 四族 + A1 / A5 / A4 三族）各自都有实打实的理由
# （进程级单例、出网下二进制、真读盘、真读工作流库）。本族没有那类理由：处理器只读
# `canvas.model_registries` 那四张模块级表，不碰 `app.state`、不落盘、不出网
# （该模块 docstring 自证「不依赖任何服务实例」）⇒ 发请求在本族是安全的。
# 本用例仍然选只读路由表，图的是两件事：① 与前面各族同形（同一判据、同一条摊平路
# `_iter_registered_routes`，将来复核一眼能对）；② 本用例要证的是「那一行在不在」，
# 读路由表比发请求更近。
# ⚠️ 代价照实说：本用例证明了「六条都在表里」，没有证明「请求真回 200 与体形状」。
# 后一半由 `tests/server/test_model_catalog_routes.py` 那一族负责。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 五条路径之间：`/api/models` 与 `/api/models/image`（另两条同形）只差后缀，但不会
#    互相盖住——本仓（starlette）对无参路径生成的是锚定正则（实测：`^/api/models$` /
#    `^/api/models/image$` / `^/api/models/video$` / `^/api/v1/models/config$` /
#    `^/api/mention\-models$`），不是前缀匹配 ⇒ 四个字的差别不会被短的吃掉。这与 M8
#    那条通配的处境（`{x:path}` 吃斜杠）是两回事，别把那条的形状套过来。
# 2. 全表吃斜杠的通配是 `/files/{requested_path:path}`、`/api/assets/{folder:path}`、
#    `/api/thumbnail/{requested_path:path}` 三条——前缀都碰不到本族（零条能匹配）。
# 3. 实测（真 `create_app()` 摊平路由表，只建 app、不发请求）：本族样路径各恰好命中
#    本模块 1 条；反向（本族这些正则去匹配全表其余路径）各命中 0 条。⇒ 两个方向都
#    恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
# 4. 请求体解析器限额挂载（`src/server/app.py` 的 `_body_parser_mounts`）：实测六条路径
#    一条都不落在任何挂载前缀的段边界下（`_mount_path_matches` 逐条实测，全空）。
#    ⚠️ 与 A4 那格结论相反（A4 的路径确实落在 `/api/generate` 下）；本族连「命中但不
#    承重」这种情形都没有——量的是「不命中」，照实登记。
B1_MODEL_CATALOG_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/models"),
    ("GET", "/api/v1/models/config"),
    ("GET", "/api/models/image"),
    ("GET", "/api/models/video"),
    ("GET", "/api/mention-models"),
    ("GET", "/api/models/speech"),
)
# `/api/models/music` 已撤、不在本表：计数为 6，判据仍是那四层、仍是这一张表。
B1_MODEL_CATALOG_ROUTE_COUNT = 6
B1_MODEL_CATALOG_ROUTES_MODULE = "server.routers.model_catalog"


def test_create_app_registers_model_catalog_routes(tmp_path: Path) -> None:
    """B1 `server.routers.model_catalog`（6）→ 那六条都挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：六条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形。

    次序与「两条近邻」的证据，逐条写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(model_catalog_router)` 注释掉 → 本用例红，失败消息是差集
    打印出缺的元组（`_assert_family_registered` 的第 ② 层）。恢复后重跑全绿；恢复前后的
    `app.py` sha256 相同。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        B1_MODEL_CATALOG_OPERATIONS,
        B1_MODEL_CATALOG_ROUTES_MODULE,
        B1_MODEL_CATALOG_ROUTE_COUNT,
    )


# ── B2 · 指标快照口（1 个路由对象 / 1 条操作）────────────────────────────────
#
# 家族：`server.routers.generation_metrics`（1 条只读）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(generation_metrics_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/generate/metrics` | `generation_metrics.py` 的 `METRICS_PATH` + `generate_metrics_route` 的 `@router.get` |
#
# 路径以 `METRICS_PATH` 为准；该模块 docstring 说明它就是路径字面量。钉的是落进
# `app.routes` 的那一串。⚠️ 本族只有 GET、没有 HEAD 同形的那一格（与媒体四条不同），
# 所以是 1 个路由对象 / 1 条操作。
#
# ## 与 `tests/server/test_generation_metrics_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是 `create_app(...)` + 自己再 `include_router(generation_metrics_router)`
# 补一行，测的是路由体（体形状 / 键序 / 空账本 / 越界相位 / 500 格 / 无鉴权门等）——
# 正因为它自己补了那一行，`app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」
# 这一格。本用例测的正是那一格——两者互补。
#
# ## 为什么不发请求（本文件一条「只读路由表」的族）
#
# 处理函数要 `app.state.canvas_group_executor.generate_engine.ledger`——账本是进程级
# 单例（该模块的 Why：另建一份就是第二个写入方），且 `read_active_records()` 是真读盘
# （在途账本那份文件）⇒ 发一枪就把本用例的成败绑到宿主机上那份文件的内容与那个单例的
# 收尾上（同 M10-b / A5 / A4 那一条理由）。本用例问的是「那条 include 在不在」，读
# 路由表比发请求更近、且一个字节都不读、不碰 `app.state`。
# ⚠️ 代价照实说：本用例证明了「那一条在表里」，没有证明「请求真回 200 / 500」。
# 后一半由 `tests/server/test_generation_metrics_routes.py` 那一族负责。
#
# ## ★ 次序：无冲突——逐条给证据（与 A4 同前缀，是本件最该核的一格）
#
# 1. 与 A4 那条同住 `/api/generate` 前缀下，两条互不覆盖：本族的正则是锚定的
#    `^/api/generate/metrics$`、A4 那条是 `^/api/generate/tasks/(?P<task_id>[^/]+)/query$`
#    （`{task_id}` 是默认转换器、不吃斜杠）——两者长度与字面段都不同。
#    实测（真 `create_app()` 摊平路由表，只建 app、不发请求）：本族样路径恰好命中本模块
#    1 条；A4 样路径恰好命中 A4 那条。
# 2. 反向：本族这条的正则去匹配全表其余路径 ⇒ 命中 0 条（本族不会吃掉任何别人的请求）。
#    ⇒ 两个方向都恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
# 3. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`、`/api/thumbnail/{requested_path:path}`——前缀都不是
#    `/api/generate`，一条都盖不到本族。
# 4. ★ 请求体解析器限额挂载（`src/server/app.py` 的 `_body_parser_mounts`）：本族路径
#    确实落在 `("/api/generate", "json", _GENERATE_JSON_LIMIT_BYTES)` 的段边界前缀下
#    ——实测 `_mount_path_matches("/api/generate/metrics", "/api/generate")` → True，
#    `_effective_parser_limit(那条路径, "application/json")` → 16777216（= 16MB）。
#    与 A4 那格结论相同（「命中但不承重」）：那是中间件那一侧的上限表（不是路由）、
#    不接走请求；而本族这条是 GET、处理函数一个字节 body 都不读 ⇒ 上限配多少都不改
#    这条路的回话。照实登记，不当作冲突。
B2_GENERATION_METRICS_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/generate/metrics"),
)
B2_GENERATION_METRICS_ROUTE_COUNT = 1
B2_GENERATION_METRICS_ROUTES_MODULE = "server.routers.generation_metrics"


def test_create_app_registers_generation_metrics_route(tmp_path: Path) -> None:
    """B2 `server.routers.generation_metrics`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形。

    次序与「与 A4 同前缀、以及 `/api/generate` 限额挂载行」这两格的证据，逐条写在上面
    那个常量块里。

    ## 牙齿台账

    把 `app.include_router(generation_metrics_router)` 注释掉 → 本用例红，失败消息是差集
    打印出缺的那一条（`_assert_family_registered` 的第 ② 层）。恢复后重跑全绿；恢复前后的
    `app.py` sha256 相同。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        B2_GENERATION_METRICS_OPERATIONS,
        B2_GENERATION_METRICS_ROUTES_MODULE,
        B2_GENERATION_METRICS_ROUTE_COUNT,
    )


# ── 参考图上传口（1 个路由对象 / 1 条操作）────────────────────────────────
#
# 家族：`server.routers.comfyui_inputs`（1 条写口；吃 multipart；成功 200）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(comfyui_inputs_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `POST /api/comfyui/inputs/import` | `comfyui_inputs.py` 的 `INPUT_IMPORT_PATH` + `import_comfyui_input` 路由的 `@router.post(...)` |
#
# 路径里一个 `{}` 都没有（没有参数段）。钉的是落进 `app.routes` 的那一串，所以以常量/
# 装饰器为准。⚠️ 本族 1 个路由对象 / 1 条操作——只有 POST，没有 HEAD 同形那一格
# （与媒体四条不同：那四条的 GET + HEAD 叠在同一个处理函数上）。
# ⚠️ 成功状态码是 200（`SUCCESS_STATUS_CODE`，`comfyui_inputs.py`；该路由装饰器显式
# 使用它），但它不进本用例的判据：判据钉的是 `(方法, 路径, 模块)` 三元组与条数，状态码
# 归 `tests/server/test_comfyui_inputs_routes.py` 那一族（它真出体、逐格钉
# 200/400/413/500/502/503 六类）。
#
# ## 与 `tests/server/test_comfyui_inputs_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是 `create_app(...)` + 自己再 `include_router(comfyui_inputs_router)`
# 补一行，测的是路由体（六类失败的体 / 定名 / 工作区那一份 / 远端那一跳——远端换成
# `httpx.MockTransport`，不连网）。正因为它自己补了那一行，`app.py` 里那一行有没有它
# 都照绿（该文件自己 docstring 的「夹具与接线」一节写着代价照实登记）⇒ 它测不到
# 「那一行在不在」这一格。本用例测的正是那一格——两者互补。
# ⚠️ 登记（本件没动它）：那一行是活的自装行，接线落地之后它变成重复注册——本件实测
# （只 import + 数对象 + 收 warning，不发请求）：单挂 152 个路由对象 / 0 条重名警告；
# 照那一族夹具同形再挂一次 ⇒ 153 个对象 / 1 条警告，警告文本是
# `Duplicate Operation ID import_comfyui_input_api_comfyui_inputs_import_post for function
# import_comfyui_input`，命中本路径的对象 2 条（Starlette 取第一个命中 ⇒ 行为不变）。
# 与视频流/播放/波形/指标四格同形。判别与处置归复核，不归本件（本件只接线，红线禁碰
# 别的文件）。
#
# ## 为什么本族敢发请求
#
# 前几族的理由各自不同（真读工作流库 / 进程级单例 / 真读盘…）。本族的处理器确实会落盘
# （工作区根那一份）+ 打远端（`upload_image`）——但那只在前面的判据段全过之后才发生：
# 处理函数第 2 步就是 `media_kind` 闸（`comfyui_inputs.py` 的 `import_comfyui_input` 里
# `media_kind not in MEDIA_KINDS` 那一句），它排在 `_service(request)` 与
# `_remote_client(request)` 之前。⇒ 挑「媒种坏」这一格打一枪：不进服务层、不落盘、
# 不出网、不碰 `app.state`，而它回的 400 带业务码（框架 404 给不出 `code`）——正是本
# 文件开头那张「两身份」表要的那件东西。实测（`TestClient` 进程内）：空体 →
# `400 {"code":"MEDIA_KIND_INVALID","message":"media_kind must be image, audio, or video"}`；
# 坏媒种 + 一个真 multipart 文件段 → 同一个体（连文件那一步都只在内存里读）。
#
# ## ★ 次序：无冲突——逐条给证据（本族与 A1 同住 `/api/comfyui` 前缀下）
#
# 1. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`（HEAD + GET）、`/api/thumbnail/{requested_path:path}`
#    （HEAD + GET）——前缀都不是 `/api/comfyui`，一条都盖不到本族。
# 2. 实测（真 `create_app()` 摊平路由表，只建 app、不发请求）：
#    `/api/comfyui/inputs/import` 恰好命中本模块 1 条；反向（本族这条的正则去匹配全表
#    其余路径）命中 0 条。
# 3. A1 那两条读数不变：`/api/comfyui/workflows` 与 `/api/comfyui/workflows/wf-a` 各自
#    仍恰好命中 1 条。同前缀既有路由里，第 3 条（`…/workflows/{workflow_id}/export`）
#    不在 A1 的期望表里，所以 A1 那格照绿（判据按 `expected_paths` 收）。
# 4. ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，共 16 行）：
#    本路由吃 multipart，而需要核的那一行是 `("/api/comfyui/workflows", "json", …)`——
#    段边界对不上：`_mount_path_matches("/api/comfyui/inputs/import", "/api/comfyui/workflows")`
#    → False（判据是全等、或前缀 + `/`；两条路径第三段 `inputs` ≠ `workflows`）。
#    16 行一条都不命中本路径（逐行实测，含角色门那一条）。判据自检（证明它不是裸
#    `startswith`）：`("/api/comfyui/workflows", "/api/comfyui/workflows")` → True；
#    `("/api/comfyui/workflowsX", "/api/comfyui/workflows")` → False。
#    ⇒ 对 multipart：`_effective_parser_limit(本路径, "multipart/form-data; boundary=…")`
#    → None（这一层不设限），与 `limit_body_size` 中间件那句 docstring 对得上
#    （「multipart 不被任何 json/raw parser 认领，这一层对它不设限」）⇒ 本路由那条
#    200MB 闸是路由自己那一句（`comfyui_inputs.py` 的 `_read_file_within_limit` /
#    `MAX_COMFY_INPUT_BYTES`），与限额挂载表无接口。⚠️ 同一条路径送
#    `application/json` 会回 102400（全局兜底的 100KB）——与本路由无关（它只吃
#    multipart）。照实登记，不当作冲突。
# 5. ⇒ 两个方向都恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
C1A_COMFYUI_INPUTS_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/comfyui/inputs/import"),
)
C1A_COMFYUI_INPUTS_ROUTE_COUNT = 1
C1A_COMFYUI_INPUTS_ROUTES_MODULE = "server.routers.comfyui_inputs"


def test_create_app_registers_comfyui_inputs_route(tmp_path: Path) -> None:
    """参考图上传口 `server.routers.comfyui_inputs`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形（实测 schema 里是 `post`）。

    外加一枪：本族比只读路由表的族多打一个真请求——挑「媒种坏」那一格，理由与实测
    读数逐条写在上面那个常量块里（不进服务层、不落盘、不出网）。这一枪是「接线前是
    404、接线后是我们的 400」这句话的自动夹具：框架 404 的体里没有 `code`，所以三条
    断言（状态码 / 体 / 不含 `detail`）一起，那一行被注释掉时一条都过不去。

    次序与「`/api/comfyui/workflows` 限额挂载行」这两格的证据，逐条写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(comfyui_inputs_router)` 注释掉 → 本用例红，失败消息是差集
    打印出缺的那一条（`_assert_family_registered` 的第 ② 层）。同一窗口里另打了一枪
    （`TestClient` 进程内，不发真网络请求）：那条路回的是 `404 {"detail":"Not Found"}`
    ——框架那条、体里没有 `code`；接上之后同一枪回的是业务 400（三条断言逐条对得上）。
    恢复后重跑全绿；恢复前后的 `app.py` sha256 相同。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        C1A_COMFYUI_INPUTS_OPERATIONS,
        C1A_COMFYUI_INPUTS_ROUTES_MODULE,
        C1A_COMFYUI_INPUTS_ROUTE_COUNT,
    )

    response = client.post("/api/comfyui/inputs/import")

    assert response.status_code == 400, response.text
    assert response.json() == {
        "code": "MEDIA_KIND_INVALID",
        "message": "media_kind must be image, audio, or video",
    }
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── F1 · 媒体固化三件 + ASR 三条 + 图片编辑八条（14 个路由对象 / 14 条操作）──
#
# `server.routers.media_edit`——1 个 router 对象 / 14 条操作，路径都自带 `api/` 前缀、
# 不另加 prefix。路径取自该模块的模块级常量（`src/server/routers/media_edit.py`）：
#
# | # | 方法 + 路径 | 路径常量 |
# |---|---|---|
# | 1 | `POST /api/edit/concatenate-videos` | `CONCATENATE_ROUTE` |
# | 2 | `POST /api/edit/embed-audio` | `EMBED_AUDIO_ROUTE` |
# | 3 | `POST /api/edit/extract-audio` | `EXTRACT_AUDIO_ROUTE` |
# | 4 | `POST /api/edit/asr` | `ASR_ROUTE` |
# | 5 | `POST /api/edit/asr-mediakit` | `ASR_MEDIAKIT_ROUTE` |
# | 6 | `POST /api/edit/asr-whisper` | `ASR_WHISPER_ROUTE` |
# | 7 | `POST /api/edit/lip-sync` | `LIP_SYNC_ROUTE` |
# | 8 | `POST /api/edit/enhance-image` | `ENHANCE_IMAGE_ROUTE` |
# | 9 | `POST /api/edit/erase` | `ERASE_ROUTE` |
# | 10 | `POST /api/edit/redraw` | `REDRAW_ROUTE` |
# | 11 | `POST /api/edit/outpaint` | `OUTPAINT_ROUTE` |
# | 12 | `POST /api/edit/move-object` | `MOVE_OBJECT_ROUTE` |
# | 13 | `POST /api/edit/remove-background` | `REMOVE_BACKGROUND_ROUTE` |
# | 14 | `POST /api/edit/layer-decompose` | `LAYER_DECOMPOSE_ROUTE` |
#
# 十四条装饰器都带 `status_code=status.HTTP_201_CREATED`（= 201）——但它不进本用例的
# 判据：判据钉的是 `(方法, 路径, 模块)` 三元组与条数，状态码那一格归
# `tests/server/test_media_edit_routes.py` 那一族（它真出体、逐格钉 201/400/500）。
#
# ## 与 `tests/server/test_media_edit_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是 `create_app(...)` + 自己再 `include_router(media_edit.router)` 补一行
# （该文件自己写着 include 由它自己的 fixture 加），测的是路由体 +
# 服务链 + 登记三件（vault 行 / `asset_dependencies` / 画布节点与边）。正因为它自己补了
# 那一行，`app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例
# 测的正是那一格——两者互补。
# ⚠️ 登记（本件没动它）：那一行是活的自装行，接线落地之后它变成重复注册——本件实测
# （只 import + 数对象 + 收 warning，不发请求）：单挂 155 个路由对象 / 137 条 schema
# 路径 / 0 条重名警告；照那一族夹具同形再挂一次 ⇒ 158 个对象 / 137 条 schema 路径 /
# 3 条警告，警告文本是
# `Duplicate Operation ID concatenate_videos_route_api_edit_concatenate_videos_post
# for function concatenate_videos_route`（`embed_audio_route` / `extract_audio_route`
# 两条同形），命中每条路径的对象 2 条（Starlette 取第一个命中 ⇒ 行为不变）。与视频流 /
# 播放 / 波形 / 指标 / 参考图上传口五格同形。判别与处置归复核，不归本件。
#
# ## 为什么本族敢发请求
#
# 前几族的理由各自不同（真读工作流库 / 进程级单例 / 真读盘…）。本族十四条的处理器确实
# 会跑 ffmpeg、会落盘、会入册——但那只在前面几段判据全过之后才发生：处理器第 1 步
# `_read_payload` 只读体、第 2 步 `_unknown_property` 与第 3 步 `_extract_*_request`
# 是纯函数校验，都排在 `request.app.state.canvas_service` 之前。⇒ 挑「体校验失败」这一格
# 打枪：不进服务层、不落盘、不跑 ffmpeg、不碰 `app.state`，而它回的 400 带业务码（框架
# 404 给不出 `code`）——正是本文件开头那张「两身份」表要的那件东西。十四条各打一枪，
# 实测（`TestClient` 进程内）：
#
# | 请求 | 回话 |
# |---|---|
# | `POST /api/edit/concatenate-videos` + `{}` | `400` / `video_paths must contain at least 2 elements` |
# | `POST /api/edit/embed-audio` + `{}` | `400` / `video_path should not be empty` |
# | `POST /api/edit/extract-audio` + `{}` | `400` / `video_path should not be empty` |
# | `POST /api/edit/asr` + `{}` | `400` / `audio_path should not be empty` |
# | `POST /api/edit/asr-mediakit` + `{"audio_path":"media/tone.mp3","language":"ja"}` | `400` / `language must be one of the following values: auto, zh, en` |
# | `POST /api/edit/asr-whisper` + 同体 | `400` / `property language should not exist` |
# | 八条图片编辑路径 + 各自不认的键 | `property X should not exist`（见 `F1_VALIDATION_SHOTS`） |
#
# ⚠️ 这些消息都来自本族路由模块的校验模板（`_js_is_string` 那几张模板 /
# `SHOULD_NOT_BE_EMPTY_TEMPLATE`），不是本边界自创——所以这些断言钉得比「接上了」更细
# 一层：通到的是哪一条处理函数（拼接的闸在 `video_paths` 上、嵌音与抽音的在 `video_path`
# 上、ASR 三格两两可辨）。
#
# ## ★ 新增 ASR 三条的枪：`asr-mediakit`／`asr-whisper` 改用带 `language` 的体
#
# 三条 + `{}` 的回话里后两条同字面（都是 `filename should not be empty`——两条 DTO 的
# `filename` 都是必填非空，而「正好一条路径」那句 assert 排在体校验之后）。改枪后三条的
# 回话互不相同，「通到的是哪一条处理函数」才有牙：
#
# | 请求 | 回话 |
# |---|---|
# | `POST /api/edit/asr` + `{}` | `400 INVALID_REQUEST` / `audio_path should not be empty` |
# | `POST /api/edit/asr-mediakit` + `{"audio_path":"media/tone.mp3","language":"ja"}` | `400` / `language must be one of the following values: auto, zh, en` |
# | `POST /api/edit/asr-whisper` + 同体 | `400` / `property language should not exist` |
#
# Why 这三格：`asr` 钉的是 `audio_path` 那关（DTO 首字段）、`asr-mediakit` 钉的是
# `language` 的 `IsIn(["auto","zh","en"])` 那关、`asr-whisper` 钉的是「没有 `language`
# 键」那一处差别——两份 DTO 的差别正是这一处，三格合起来三条处理函数两两可辨。三枪都死
# 在体校验那三步里，不进服务层、不落盘、不跑 ffmpeg、不出网（与旧三条同一格）。
#
# ## ★ 图片编辑八条的枪：每条打一个「它不认的、兄弟的真字段」
#
# 先按老办法打「体校验失败的必填格」，实测八条里四组撞车（`image_path` 撞 3 次、
# `image_data_uri` 撞 3 次、`video_path` 撞 1 次且与既有的 `embed-audio` 那枪同字面）
# ⇒ 等于没牙。改打每条各自不认的一个键：`_unknown_property` 在本族路由里跑在取字段
# 之前，所以体给一个该条不认的键，回话就是 `property X should not exist`。键都是同族
# 某条兄弟的真字段（对照表见 `F1_VALIDATION_SHOTS` 上方那几行注释），这样八句回话全
# 不同，且万一哪一条被接到兄弟路由的处理函数上，那句回话当场就变——「通到的是哪一条」
# 才有牙。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`、`/api/thumbnail/{requested_path:path}`——前缀都不是
#    `/api/edit`，一条都盖不到本族。
# 2. 实测（真 `create_app()` 摊平路由表，只建 app、不发请求）：本族各样路径恰好命中
#    本模块 1 条；反向（本族这些正则去匹配全表其余路径）命中 0 条。
# 3. 本族路径里一个 `{}` 都没有（全固定字面量）：既不会被别人吃、也吃不到别人
#    ⇒ 两个方向都恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
# 4. ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，共 16 行）：
#    本族路径的第二段恰好与表里四条 `/api/edit/*` 行同前缀（`move-object` /
#    `erase` / `redraw` / `outpaint`）——但段边界对不上：
#    `_mount_path_matches("/api/edit/concatenate-videos", "/api/edit/move-object")`
#    → False（判据是全等、或前缀 + `/`；两条路径第三段不同）。16 行一条都不命中本族
#    路径（逐行实测，含角色门那一条）⇒ 本族是「不命中」那一格（与 A5 / B1 两格同一
#    结论、与 A4 / B2 那两格「命中但不承重」相反）。
#    ⇒ `_effective_parser_limit(本路径, "application/json")` → 102400——它落的是全局
#    全局默认的 100KB 兜底，不是任何专属挂载行。判据自检（证明它不是裸
#    `startswith`）：`("/api/edit/move-object", "/api/edit/move-object")` → True。
#    ★ 本族路由读闸的上限（`media_edit.py` 的 `_payload_limit_bytes`）是从这张表推的
#    ——不是「表里给本族配了一行」。
F1_MEDIA_EDIT_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/edit/concatenate-videos"),
    ("POST", "/api/edit/embed-audio"),
    ("POST", "/api/edit/extract-audio"),
    # ★ ASR 三条落同一个 router 对象，`app.py` 零改动。
    ("POST", "/api/edit/asr"),
    ("POST", "/api/edit/asr-mediakit"),
    ("POST", "/api/edit/asr-whisper"),
    # ★ 图片编辑八条同样落本 router 对象，`app.py` 零改动。
    ("POST", "/api/edit/lip-sync"),
    ("POST", "/api/edit/enhance-image"),
    ("POST", "/api/edit/erase"),
    ("POST", "/api/edit/redraw"),
    ("POST", "/api/edit/outpaint"),
    ("POST", "/api/edit/move-object"),
    ("POST", "/api/edit/remove-background"),
    ("POST", "/api/edit/layer-decompose"),
)
F1_MEDIA_EDIT_ROUTE_COUNT = 14
F1_MEDIA_EDIT_ROUTES_MODULE = "server.routers.media_edit"

# 十四条各打一枪要钉的体（`(路径, 请求体, 消息)`——状态码与码共用）。消息来自本族路由
# 模块的校验模板，见上面那张表的出处。ASR 的 `mediakit`／`whisper` 两条故意不带 `{}`
# （改用带 `language` 的体）：那两条 + `{}` 的回话同字面，改用这份体后三格互不相同
# （理由与三格回话见上面「新增 ASR 三条的枪」那一节）。
#
# ★ 图片编辑八条的键都是同族兄弟的真字段，键与各条 `allowed` 集合的实测对应如下：
#
#   | 路径 | 打它不认的键 | 这个键是谁的真字段 |
#   |---|---|---|
#   | `lip-sync` | `image_paths` | `move-object` |
#   | `enhance-image` | `audio_path` | `lip-sync` |
#   | `erase` | `video_path` | `lip-sync` |
#   | `redraw` | `image_path` | `enhance-image`／`remove-background`／`layer-decompose` |
#   | `outpaint` | `model` | `redraw` |
#   | `move-object` | `prompt` | `redraw`／`layer-decompose` |
#   | `remove-background` | `image_data_uri` | `erase`／`redraw`／`outpaint` |
#   | `layer-decompose` | `aspect_ratio` | `enhance-image`／`erase`／`outpaint`／`redraw` |
F1_VALIDATION_SHOTS: tuple[tuple[str, dict[str, str], str], ...] = (
    (
        "/api/edit/concatenate-videos",
        {},
        "video_paths must contain at least 2 elements",
    ),
    ("/api/edit/embed-audio", {}, "video_path should not be empty"),
    ("/api/edit/extract-audio", {}, "video_path should not be empty"),
    ("/api/edit/asr", {}, "audio_path should not be empty"),
    (
        "/api/edit/asr-mediakit",
        {"audio_path": "media/tone.mp3", "language": "ja"},
        "language must be one of the following values: auto, zh, en",
    ),
    (
        "/api/edit/asr-whisper",
        {"audio_path": "media/tone.mp3", "language": "ja"},
        "property language should not exist",
    ),
    # ★ 2026-10-03 图片编辑八条（键的选法与理由见上面那张对照表）
    ("/api/edit/lip-sync", {"image_paths": 1}, "property image_paths should not exist"),
    ("/api/edit/enhance-image", {"audio_path": 1}, "property audio_path should not exist"),
    ("/api/edit/erase", {"video_path": 1}, "property video_path should not exist"),
    ("/api/edit/redraw", {"image_path": 1}, "property image_path should not exist"),
    ("/api/edit/outpaint", {"model": 1}, "property model should not exist"),
    # prompt 已是 move-object 的合法字段；用真正不在 DTO 里的键（新契约见
    # `test_media_edit_image_routes.py` 的 `test_move_object_条数与prompt不对_400`）。
    ("/api/edit/move-object", {"aspect_ratio": 1}, "property aspect_ratio should not exist"),
    (
        "/api/edit/remove-background",
        {"image_data_uri": 1},
        "property image_data_uri should not exist",
    ),
    (
        "/api/edit/layer-decompose",
        {"aspect_ratio": 1},
        "property aspect_ratio should not exist",
    ),
)
F1_INVALID_REQUEST_CODE = "INVALID_REQUEST"


def test_create_app_registers_media_edit_routes(tmp_path: Path) -> None:
    """F1 `server.routers.media_edit`（14）→ 那十四条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这些路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形（实测 schema 里都是 `post`）。

    外加十四枪：本族比只读路由表的族多打真请求（一条路径一枪）——每条路径挑「体校验
    失败」那一格，理由与实测读数逐条写在上面那个常量块里（不进服务层、不落盘、不跑
    ffmpeg、不出网）。这些枪是「接线前是 404、接线后是我们的 400」这句话的自动夹具：
    框架 404 的体里没有 `code`，所以三条断言（状态码 / 体 / 不含 `detail`）一起，那一行
    被注释掉时一条路径都过不去。

    次序与 请求体解析器限额那两格的证据，逐条写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(media_edit_router)` 注释掉 → 本用例红，失败消息是差集打印出
    缺的元组（`_assert_family_registered` 的第 ② 层）。同一窗口里另打了一枪
    （`TestClient` 进程内，不发真网络请求）：三条旧路径回的都是 `404 {"detail":"Not Found"}`
    ——框架那条、体里没有 `code`；接上之后同一枪三条都回业务 400。恢复后重跑全绿；
    恢复前后的 `app.py` sha256 相同。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        F1_MEDIA_EDIT_OPERATIONS,
        F1_MEDIA_EDIT_ROUTES_MODULE,
        F1_MEDIA_EDIT_ROUTE_COUNT,
    )

    for path, body, message in F1_VALIDATION_SHOTS:
        response = client.post(path, json=body)

        assert response.status_code == 400, response.text
        assert response.json() == {
            "code": F1_INVALID_REQUEST_CODE,
            "message": message,
        }
        assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── A2 · 参数草稿口（1 个路由对象 / 1 条操作）────────────────────────────────
#
# `server.routers.workflow_draft_params`——1 个路由对象 / 1 条操作，路径是模块级常量
# `DRAFT_PARAMETERS_PATH` + `@router.post(DRAFT_PARAMETERS_PATH)`：
#
# | # | 方法 + 路径 | 装饰器 | 处理函数 |
# |---|---|---|---|
# | 1 | `POST /api/comfyui/workflows/draft-parameters` | `workflow_draft_params.py` 的 `@router.post(DRAFT_PARAMETERS_PATH)` | `draft_parameters_route` |
#
# 路径里一个 `{}` 都没有（固定字面量）。钉的是落进 `app.routes` 的那一串，所以以常量/
# 装饰器为准。成功状态码是 200（`SUCCESS_STATUS_CODE`，`workflow_draft_params.py`），
# 但它不进本用例的判据：判据钉的是 `(方法, 路径, 模块)` 三元组与条数；状态码与体形状
# 那一格归 `tests/server/test_workflow_draft_params_routes.py` 那一族。
#
# ## 与 `tests/server/test_workflow_draft_params_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `include_router(workflow_draft_params_router)`——
# 与 A1 那个文件同形；不是「`create_app` 之后再补一行」的形状，所以本族没有重复注册
# 可登记。它测的是路由体——全程不碰 `create_app`，`app.py` 里那一行有没有它都照绿
# ⇒ 它测不到「那一行在不在」这一格。本用例测的正是那一格——两者互补。
#
# ## 为什么本族敢发请求
#
# A1 那族的理由是真读工作流库（`WorkflowLibrary()` 去列本机那个目录）。本族挑得出不吃
# 那个理由的一格：处理函数第 1 步只读体（`_read_body_object`，不落盘）、第 2 步两个键
# 各自 trim、第 3 步就是「恰一个」闸——它排在 `WorkflowLibrary()` 与说明书 store 之前。
# ⇒ 打「两个都没给」这一枪：不读盘、不出网、不碰 `app.state`，而它回 400 带业务码——
# 正是本文件开头那张「两身份」表要的那件东西。实测（`TestClient` 进程内）：`{}` 与
# `{"workflow_id": "a", "source_node_id": "b"}` 两格同码同文（0 个与 2 个同一格）。
#
# ## ★ 次序：方法参与判据 ⇒ 次序不承重——与模块自己那句提醒口径不同，照实写
#
# 本件最要紧的一格（同前缀族）：本路径尾段是个普通字面量（`draft-parameters`），而 A1 的
# 详情路由 `/api/comfyui/workflows/{workflow_id}` 里 `{workflow_id}` 是默认转换器 `[^/]+`
# ——它按路径吃得下本路径。实测摊平（真 `create_app()`，只建 app、不发请求）：
#
# | 请求 | 只按 `path_regex` 数 | 按 `(路径, 方法)` 数（Starlette 的真实判据） |
# |---|---|---|
# | `POST /api/comfyui/workflows/draft-parameters` | 2 条：A1 详情条（GET）+ 本族这条（POST） | 恰好 1 条：本族这条 |
# | `GET /api/comfyui/workflows/draft-parameters` | 同上 2 条 | 恰好 1 条：A1 详情条（本族 POST-only，不吃 GET） |
#
# 为什么排在前面的那条 GET 吃不掉这条 POST（`starlette` 的路由实现）：`Route.matches`
# 在「路径命中、方法不命中」时回的是 `Match.PARTIAL`，只有方法也在 `self.methods` 里才回
# `Match.FULL`；而 `Router.app` 的循环只对 FULL 当场交棒，PARTIAL 只是记下来、继续往后
# 扫，全表扫完仍没有 FULL 才回落到它（405 那条）。⇒ 排在前面的参数化 GET 不会把这条
# POST 吃掉。两种次序都实测（scratch `FastAPI()` + 两个真 router，一前一后各装一次，
# 只 import + 打两枪、不发真网络请求）：POST → 两条次序同回我们那句 400；GET → 两条
# 次序同回 A1 详情条那条 404 `{"code":"WORKFLOW_NOT_FOUND",…}` ⇒ 完全相同。加上真 app
# 上那一枪（POST 回我们的 400，而它前面正坐着 A1 详情条那条 GET）⇒ `app.py` 里那一行
# 放哪儿都行，本用例不断言次序；本件落地位置照 include 块的追加约定排最后。
# ⚠️ 与路由模块自己那句提醒对口径：该模块写着「Starlette 按加入次序匹配，所以先挂本
# router」。本版本上「次序承重」那半句量下来不成立（路径命中、方法分流）；接线照办的
# 仍是追加约定（排最后），上面两条读数证明这个位子一样对。前向保险：将来若有人给
# `/api/comfyui/workflows/{workflow_id}` 再挂一条 POST（或任何吃这一段的方法），那一刻
# 次序才真会承重（先注册的 FULL 先交棒）——那时本用例不会红（它只钉
# `(方法, 路径, 模块)` 与条数），要另立哨兵。
#
# ## 反向也量了
#
# 本族这条的 `path_regex`（固定字面量、锚定）拿去匹配全表其余路径的样路径 ⇒ 命中 0 条
# （本族不会吃掉任何别人的请求）。A1 那三条读数不变：`/api/comfyui/workflows`、
# `/api/comfyui/workflows/wf-a`、`/api/comfyui/workflows/wf-a/export` 各恰好 1 条命中。
#
# ## ★ 没接线时的签名是 405、不是 404（顶部那张「两身份」表在本路径上按字面不成立）
#
# 实测（接线前的基线，同一窗口，`TestClient` 进程内）：`POST 本路径` → 405 +
# `allow: GET` + 框架体 `{"detail":"Method Not Allowed"}`（A1 那条 GET 详情路由按路径
# 命中、按方法 PARTIAL ⇒ 唯一出口就是 405）；`GET 本路径` → 404 业务体
# `{"code":"WORKFLOW_NOT_FOUND",…}`（被当成一条 `workflow_id` 去查库——接线前后同读数，
# 本族 POST-only、不吃 GET）。⇒ 本用例三条断言里「状态码 400」那一条才是抓没接线的
# （405 ≠ 400）；另两条照旧管用（405 体里也没有 `code`）。这是继存储 · 对账触发之后
# 第二条「没接线不是 404」的路，成因不同（那条是被通配盖住，这条是被方法分流掉）；
# 顶部「例外不止一条」的补记写在本文件前半。
#
# ## ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`）：命中，
# 且这条 POST 上头闸承重
#
# 本路径确实落在 `("/api/comfyui/workflows", "json", _COMFYUI_WORKFLOWS_JSON_LIMIT_BYTES)`
# （16MB）的段边界前缀下——`_mount_path_matches` 实测 True（A1 那三条也在这条挂载下；
# 自检：`workflowsX` 判 False，不是裸 `startswith`），
# `_effective_parser_limit(本路径, "application/json")` → 16777216。★ 与 A4 / B2 那两格
# 只差一半：那两格是 GET、一个字节 body 都不读（「命中但不承重」）；本族这条是 POST、
# 真读 JSON 体（`workflow_draft_params.py` 的 `request.json()`）⇒ 那条上限对它承重。
# 两半各打一枪（`TestClient` 进程内）：
#
# | 送法 | 回话 |
# |---|---|
# | 20MB + 声明 `content-length: 20971528` | 413 `{"code":"PAYLOAD_TOO_LARGE"}`（中间件的头闸） |
# | 同样的 20MB 改分块（无 `content-length`） | 中间件放行、路由把整个 20MB 读完才回我们那句 400 |
#
# ⚠️ 第二行是照实登记的差异（判定与处置归复核，本件只接线、红线禁碰 router）：本模块
# 全文没有 `_read_body_within_limit` 这类读闸（grep 零命中）⇒ 分块这一格上本路由没有
# 上限；头闸（`content-length`）在中间件侧仍生效。不是路由冲突：挂载表是中间件侧的
# 上限表，两件事别混。
A2_WORKFLOW_DRAFT_PARAMS_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/comfyui/workflows/draft-parameters"),
)
A2_WORKFLOW_DRAFT_PARAMS_ROUTE_COUNT = 1
A2_WORKFLOW_DRAFT_PARAMS_ROUTES_MODULE = "server.routers.workflow_draft_params"

# 那一枪要钉的体。消息来自本族路由模块的两个常量：
# `EXACTLY_ONE_CODE` 与 `EXACTLY_ONE_MESSAGE`（`workflow_draft_params.py`）。
A2_EXACTLY_ONE_BODY = {
    "code": "INVALID_WORKFLOW_SELECTOR",
    "message": "Provide exactly one of workflow_id or source_node_id",
}


def test_create_app_registers_workflow_draft_params_route(tmp_path: Path) -> None:
    """A2 `server.routers.workflow_draft_params`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`（不躲 schema），
    所以 `openapi()["paths"]` 里与路由表同形。

    外加一枪：本族比只读路由表的族多打一个真请求——挑「两个键都没给」那一格，理由与
    实测读数逐条写在上面那个常量块里（不读盘、不出网、不碰 `app.state`）。这一枪是
    「接线前是 405、接线后是我们的 400」这句话的自动夹具。

    次序（本件最要紧的一格：同前缀族里那条参数化路由会不会吃掉这个固定段）与
    请求体解析器限额那两半的证据，逐条写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(workflow_draft_params_router)` 注释掉 → 本用例红，失败消息是
    差集打印出缺的那一条（`_assert_family_registered` 的第 ② 层）。同一窗口里另打了一枪
    （`TestClient` 进程内，不发真网络请求）：那条路回的是 405 + `allow: GET` +
    `{"detail":"Method Not Allowed"}`（不是 404——成因见上面「没接线时的签名」那一节）。
    恢复后重跑全绿；恢复前后的 `app.py` sha256 相同。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        A2_WORKFLOW_DRAFT_PARAMS_OPERATIONS,
        A2_WORKFLOW_DRAFT_PARAMS_ROUTES_MODULE,
        A2_WORKFLOW_DRAFT_PARAMS_ROUTE_COUNT,
    )

    response = client.post("/api/comfyui/workflows/draft-parameters", json={})

    assert response.status_code == 400, response.text
    assert response.json() == A2_EXACTLY_ONE_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── A3 · 直跑口（1 个路由对象 / 1 条操作）──────────────────────────────────
#
# `server.routers.workflow_run`——1 个路由对象 / 1 条操作，路径是模块级常量
# `WORKFLOW_RUN_PATH` + `@router.post(WORKFLOW_RUN_PATH)`：
#
# | # | 方法 + 路径 | 装饰器 | 处理函数 |
# |---|---|---|---|
# | 1 | `POST /api/comfyui/workflows/{workflow_id}/run` | `workflow_run.py` 的 `@router.post(WORKFLOW_RUN_PATH)` | `run_workflow_route` |
#
# ★ 路径里有一个 `{workflow_id}`（与 A2 那条不同）——钉的是落进 `app.routes` 的那一串，
# 所以以常量/装饰器为准（含花括号）。成功状态码是 200（`SUCCESS_STATUS_CODE`，
# `workflow_run.py`），但它不进本用例的判据：判据钉的是 `(方法, 路径, 模块)` 三元组与
# 条数；状态码与体形状那一格归 `tests/server/test_workflow_run_routes.py` 那一族。
#
# ## 与 `tests/server/test_workflow_run_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `include_router(workflow_run_router)`——`app.py` 里
# 那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格；本用例测的正是那一格
# （两者互补）。
#
# ## 为什么本族敢发请求
#
# 本族挑得出「绕开工作流库」的一枪：处理函数第 1 步只查挂点（`_engine`）、第 2 步只读体
# （`_read_body_object`）、第 3 步才去列库（`list_workflows()`）——把工作流目录指到一个
# 空目录（`COMFYUI_WORKFLOW_DIR`，A1 那一族用过的同一个环境旋钮），第 3 步就必然回
# 「库里没有这一条」⇒ 我们的业务 404（框架 404 给不出 `code`）。全程：不读真工作流盘、
# 不发活、不碰云端（那一发根本到不了 `submit`）。实测（`TestClient` 进程内）：空目录 +
# `POST /api/comfyui/workflows/nope/run` ⇒ 404 + `{"code":"WORKFLOW_NOT_FOUND",
# "message":"工作流不存在"}`。
#
# ## ★ 次序：两种数法都得 1 ⇒ 次序不承重（与 A2 那族的处境不同）
#
# A2 那条的尾段是个普通字面量（`draft-parameters`），会被 A1 的 `{workflow_id}` 按路径
# 吃下，靠「方法参与判据」才得 1；本族这条尾段是固定字面量 `/run`——A1 的详情条是两段
# （不匹配）、A1 的导出条尾段是 `export`（不匹配）⇒ 按路径就恰好 1 条。实测（真
# `create_app()`，摊平）：
#
# | 请求 | 只按 `path_regex` 数 | 按 `(路径, 方法)` 数 |
# |---|---|---|
# | `POST /api/comfyui/workflows/wf-a/run` | 1 条（本族） | 1 条（本族） |
# | `GET /api/comfyui/workflows/wf-a/run` | 1 条（本族，POST-only） | 0 条 ⇒ 405 + `allow: POST` |
# | `GET /api/comfyui/workflows/wf-a`（A1 详情） | 1 条 | 1 条 |
# | `GET /api/comfyui/workflows/wf-a/export`（A1 导出） | 1 条 | 1 条 |
# | `POST /api/comfyui/workflows/draft-parameters`（A2） | 2 条 | 1 条 |
#
# 两种次序都实测（scratch `FastAPI()` + 真 router，一前一后各挂一次，只 import + 打
# 三枪）：三枪（本族 / A2 草稿 / A1 详情）两条次序完全相同——本族那枪在 scratch 上回的是
# 503 `ENGINE_NOT_WIRED`（scratch app 里没有 `app.state.canvas_group_executor`；那仍是
# 我们自己的业务体，框架给不出 `code`）⇒ `app.py` 里那一行放哪儿都行，本用例不断言
# 次序。反向也量了：本族那条的 `path_regex` 拿去匹配全表其余路径的样路径 ⇒ 命中 0 条。
#
# ## 没接线时的签名就是「两身份」表的 (a) 行（这一族不合流）
#
# 实测（接线前的基线，`TestClient` 进程内）：`POST 本路径` ⇒ 404 +
# `{"detail":"Not Found"}`、`allow` 头空；`GET` 同值。⇒ 与 A2 那条（405 + `allow: GET`）
# 不同：这条路径是四段（`/api/comfyui/workflows/<id>/run`），没有任何已挂的兄弟路由按
# 路径吃得住它，所以 starlette 直接 404——顶部那张两身份表在本路径上按字面成立
# （A2 那条两处例外都不涉及本族）。
A3_WORKFLOW_RUN_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/comfyui/workflows/{workflow_id}/run"),
)
A3_WORKFLOW_RUN_ROUTE_COUNT = 1
A3_WORKFLOW_RUN_ROUTES_MODULE = "server.routers.workflow_run"

# 那一枪要钉的体。消息来自本族路由模块（`WORKFLOW_NOT_FOUND_CODE` / `_MESSAGE` 经
# `comfyui_workflows._not_found()` 出网，`workflow_run.py` 的 import 那一行）。
A3_WORKFLOW_NOT_FOUND_BODY = {
    "code": "WORKFLOW_NOT_FOUND",
    "message": "工作流不存在",
}


def test_create_app_registers_workflow_run_route(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A3 `server.routers.workflow_run`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与终包五族同一判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`，
    所以 `openapi()["paths"]` 里与路由表同形。

    外加一枪（与 A2 那族同一手法）：把工作流目录指到空 tmp 目录（`COMFYUI_WORKFLOW_DIR`），
    打一条不存在的 id ⇒ 我们的业务 404——这一枪是「接线前是框架 404、接线后是我们的
    404」这句话的自动夹具（框架体给不出 `code`）。理由与实测读数逐条写在上面那个常量
    块里。

    次序（本族尾段是固定字面量 `/run`，与 A2 那条「被参数化路由按路径吃下」的处境不同）
    与两种次序的读数，也写在那个常量块里。

    ## 牙齿台账

    把 `app.include_router(workflow_run_router)` 注释掉 → 本用例红，失败消息是差集打印出
    缺的那一条（`_assert_family_registered` 的第 ② 层）；同一窗口里那一枪回的是框架 404
    （未接线签名，见上面那一节）。恢复后重跑全绿；恢复前后的 `app.py` sha256 相同。
    """
    workflows = tmp_path / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("COMFYUI_WORKFLOW_DIR", str(workflows))
    monkeypatch.setenv("COMFYUI_OUTPUT_DIR", str(tmp_path / "out"))

    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        A3_WORKFLOW_RUN_OPERATIONS,
        A3_WORKFLOW_RUN_ROUTES_MODULE,
        A3_WORKFLOW_RUN_ROUTE_COUNT,
    )

    response = client.post("/api/comfyui/workflows/nope/run", json={})

    assert response.status_code == 404, response.text
    assert response.json() == A3_WORKFLOW_NOT_FOUND_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── F 族 · LUT 预设库四条（1 个路由对象 / 4 条操作）──────────────────────────
#
# `server.routers.luts`（库四件 + 路由级用例在先，接线与哨兵同一笔）——1 个 router 对象 /
# 4 条操作，路径都是模块级常量：
#
# | # | 方法 + 路径 | 路径常量 |
# |---|---|---|
# | 1 | `GET /api/luts` | `LUTS_LIST_ROUTE` |
# | 2 | `POST /api/luts/import` | `LUTS_IMPORT_ROUTE` |
# | 3 | `GET /api/luts/content` | `LUTS_CONTENT_ROUTE` |
# | 4 | `DELETE /api/luts/{name}` | `LUTS_DELETE_ROUTE` |
#
# ★ 第 4 条路径里有 `{name}`——以模块常量/装饰器为准（含花括号）。各条成功状态码不进
# 本用例的判据：判据钉 `(方法, 路径, 模块)` 三元组与条数；逐格状态码与体形状归
# `tests/server/test_luts_routes.py`。与那边的分工同 A3 那格写的：裸 `FastAPI()` 自挂
# 路由的夹具测不到「app.py 那一行在不在」，本格测的正是那一格。
#
# ## 次序与碰撞（实测，真 `create_app()` 摊平）
#
# 本族自己的 `{name}`（DELETE）按路径吃得下本族自己的两条字面量尾巴（`import` /
# `content`）——这是本族与 A3 那格的关键差别：
#
# | 请求 | 只按 `path_regex` 数 | 按 `(路径, 方法)` 数 |
# |---|---|---|
# | `GET /api/luts` | 1 条 | 1 条 |
# | `POST /api/luts/import` | 2 条（本族 POST + 本族 DELETE 的 `{name}`） | 1 条（方法参与判据） |
# | `GET /api/luts/content` | 2 条（同上） | 1 条 |
# | `DELETE /api/luts/x.cube` | 1 条 | 1 条 |
#
# 方法全不相同 ⇒ 打请求时 starlette 不会错接（path 匹配、method 不合的记 405 候选继续
# 走），次序不承重。反向也量了：本族 `{name}` 那条的 `path_regex` 拿去匹配全表其余路径
# 的样路径 ⇒ 命中 0 条；正着量「别人吃我」：四条样请求的第一命中全是
# `server.routers.luts` ⇒ 没有任何既有路由按路径吃下本族。
#
# ## 为什么本族敢发请求（且一发都不碰盘）
#
# 挑的一枪是 `GET /api/luts/content`（不带 `name`）——处理函数第一句就拒
# （`luts.py` 的 `!name` ⇒ 400），到不了任何文件系统；回的是我们的业务 400（框架体给
# 不出 `code`）。未接线签名（接线前基线实测）：四枪全 404 + `{"detail":"Not Found"}`、
# `allow` 空——`/api/luts` 系路径没有任何已挂兄弟路由按路径吃得住，与 A3 那格的 (a) 行
# 同款。
LUT_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/luts"),
    ("POST", "/api/luts/import"),
    ("GET", "/api/luts/content"),
    ("DELETE", "/api/luts/{name}"),
)
LUT_ROUTE_COUNT = 4
LUT_ROUTES_MODULE = "server.routers.luts"

# 那一枪要钉的体。消息来自本族路由模块（`LUT_NAME_REQUIRED_CODE` /
# `NAME_REQUIRED_MESSAGE`，`luts.py` 常量；缺 `name` 是路由模块自己的一格）。
LUT_NAME_REQUIRED_BODY = {
    "code": "LUT_NAME_REQUIRED",
    "message": "缺少 name 查询参数",
}


def test_create_app_registers_luts_routes(tmp_path: Path) -> None:
    """F 族 `server.routers.luts`（4）→ 那四条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与前面各族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：四条路径既没有 `:path`
    转换器（`{name}` 是普通参数，不触发 `path_format` 抹后缀）也没有
    `include_in_schema=False`，`openapi()["paths"]` 与路由表同形。

    外加一枪（与 A3 那族同一手法）：`GET /api/luts/content` 不带 `name` ⇒ 我们的业务
    400——「接线前是框架 404、接线后是我们的 400」这句话的自动夹具（框架体给不出
    `code`）。这一枪第一句就拒，零盘 IO。读数与碰撞分析写在上面那个常量块里。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        LUT_OPERATIONS,
        LUT_ROUTES_MODULE,
        LUT_ROUTE_COUNT,
    )

    response = client.get("/api/luts/content")

    assert response.status_code == 400, response.text
    assert response.json() == LUT_NAME_REQUIRED_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── E-30 · 人声分离 + 音色三条（4 个路由对象 / 4 条操作）────────────────────
#
# 家族：`server.routers.voice_isolation`（4 条写口；成功 201）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(voice_isolation_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `POST /api/speech/voice_isolation` | `voice_isolation.py` 的 `VOICE_ISOLATION_ROUTE` + `voice_isolation_route` 的装饰器 |
# | 2 | `GET /api/speech/voices` | 同模块的 `VOICES_ROUTE` + `speech_voices_route` 的装饰器 |
# | 3 | `POST /api/speech/voice_clone` | 同模块的 `VOICE_CLONE_ROUTE` + `voice_clone_route` 的装饰器 |
# | 4 | `POST /api/speech/voice_design` | 同模块的 `VOICE_DESIGN_ROUTE` + `voice_design_route` 的装饰器 |
#
# 四条路径里一个 `{}` 都没有（固定字面量；自带 `api/` 前缀、不另加 prefix）。钉的是
# 落进 `app.routes` 的那一串，所以以常量/装饰器为准。⚠️ 四条路由都显式声明
# `status_code=status.HTTP_201_CREATED`，但它不进本用例的判据：判据钉的是
# `(方法, 路径, 模块)` 三元组与条数；状态码与体形状那一格归各自的点名件
# （`tests/server/test_voice_isolation_routes.py` 与 `tests/server/test_speech_routes.py`）。
# ⚠️ 本族 4 个路由对象 / 4 条操作（同一个 router 对象里四条；四条都没有 HEAD 同形那一格）。
#
# ## 与路由体测试的分工（别把两边当成重复）
#
# `tests/server/test_voice_isolation_routes.py` 的夹具是 `create_app(...)` + 自己再
# `include_router(voice_isolation.router)` 补一行，测的是路由体 + 服务链 + 登记三件
# （画布节点与边 / vault 行 / 依赖边）——正因为它自己补了那一行，`app.py` 里那一行有
# 没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例测的正是那一格——两者互补。
# ⚠️ 登记（本件没动它）：那一行是活的自装行，接线落地之后它变成重复注册（同一路径两个
# 对象、Starlette 取第一个命中 ⇒ 行为不变）。判别与处置归复核，不归本件。
#
# ## 为什么本族敢发请求
#
# 挑的一枪是「体校验失败」那一格：处理函数第 1 步读体、第 2 步未知键闸、第 3 步
# `_extract_voice_isolation_request` 是纯函数校验——三步都排在
# `request.app.state.canvas_service` 与 `isolate_voice`（ffmpeg、落盘、登记）之前
# ⇒ 这一枪不进服务层、不落盘、不跑 ffmpeg、不碰 `app.state`，而它回的 400 带业务码
# （框架 404 给不出 `code`）——正是本文件开头那张「两身份」表要的那件东西。实测
# （`TestClient` 进程内）：`{}` → `400 {"code":"INVALID_REQUEST","message":"audio_path
# should not be empty"}`（消息来自该模块的 `SHOULD_NOT_BE_EMPTY_TEMPLATE`；`audio_path`
# 是 DTO 首字段）。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`（HEAD + GET）、`/api/thumbnail/{requested_path:path}`
#    （HEAD + GET）——前缀都不是 `/api/speech`，一条都盖不到本族。
# 2. 实测（真 `create_app()` 摊平路由表，只建 app、不发请求）：接线前本路径 0 命中；
#    接线后本路径恰好 1 条（本模块、POST、201）。反向（本族这条的正则去匹配全表其余
#    路径）命中 0 条（本族不会吃掉任何别人的请求）。
# 3. ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，共 16 行）：
#    本路径一条都不命中（段边界实测：表里没有 `/api/speech` 前缀的行）⇒
#    `_effective_parser_limit(本路径, "application/json")` → 102400（全局默认）。
#    ★ 与本族路由模块自己写死的 `JSON_BODY_LIMIT_BYTES = 102_400` 同值但不同源（路由
#    那边是读闸、挂载表这边是头闸，两条各带各的口径）——不是「表里给它配了一行」。
#    照实登记，不当作冲突。
#
# ★ 新增三条的判据同旧条：四条的四层判据把 4 个 `(方法, 路径, 模块)` 逐元组钉住，
# 状态码/体形状归上面那个点名件。本族那一枪不动：仍只打 `voice_isolation + {}`；
# 新三条不加枪。
E30_VOICE_ISOLATION_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/speech/voice_isolation"),
    # ★ 音色三条落同一个 router 模块，`app.py` 零改动。
    ("GET", "/api/speech/voices"),
    ("POST", "/api/speech/voice_clone"),
    ("POST", "/api/speech/voice_design"),
)
E30_VOICE_ISOLATION_ROUTE_COUNT = 4
E30_VOICE_ISOLATION_ROUTES_MODULE = "server.routers.voice_isolation"

# 那一枪要钉的体。消息来自本族路由模块：码是 `INVALID_REQUEST_CODE`，
# 消息是 `SHOULD_NOT_BE_EMPTY_TEMPLATE` 经 `_check_not_empty` 拼出的那句。
E30_VOICE_ISOLATION_INVALID_REQUEST_BODY = {
    "code": "INVALID_REQUEST",
    "message": "audio_path should not be empty",
}


def test_create_app_registers_voice_isolation_route(tmp_path: Path) -> None:
    """E-30 `server.routers.voice_isolation`（4）→ 那四条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与前面各族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这些路径既没有 `:path`
    转换器（不触发 `path_format` 抹后缀）也没有 `include_in_schema=False`
    （不躲 schema），所以 `openapi()["paths"]` 里与路由表同形（实测 schema 里是 `post`）。

    外加一枪：本族比只读路由表的族多打一个真请求——挑「体校验失败」那一格，理由与实测
    读数逐条写在上面那个常量块里（不进服务层、不落盘、不跑 ffmpeg、不碰 `app.state`）。
    这一枪是「接线前是框架 404、接线后是我们的 400」这句话的自动夹具：框架 404 的体里
    没有 `code`，所以三条断言（状态码 / 体 / 不含 `detail`）一起，那一行被注释掉时
    一条都过不去。

    次序与 请求体解析器限额那一格的证据，逐条写在上面那个常量块里。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        E30_VOICE_ISOLATION_OPERATIONS,
        E30_VOICE_ISOLATION_ROUTES_MODULE,
        E30_VOICE_ISOLATION_ROUTE_COUNT,
    )

    response = client.post("/api/speech/voice_isolation", json={})

    assert response.status_code == 400, response.text
    assert response.json() == E30_VOICE_ISOLATION_INVALID_REQUEST_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── E-01 · 水印开关（1 个路由对象 / 1 条操作）────────────────────────────────
#
# 家族：`server.routers.watermark_config`（1 条写口；成功 200）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(watermark_config_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `POST /api/watermark/config` | `watermark_config.py` 的 `WATERMARK_CONFIG_ROUTE`（常量）+ `watermark_config_route`（装饰器 `@router.post(WATERMARK_CONFIG_ROUTE)`） |
#
# 路径里一个 `{}` 都没有（固定字面量；自带 `api/` 前缀、不另加 prefix）。⚠️ 成功状态码
# 是 200（该路由的 docstring 写明；FastAPI 对 POST 的缺省也是 200），但它不进本用例的
# 判据：状态码与体形状那一格归 `tests/server/test_watermark_config_routes.py` 那一族
# （含「路径写死」「undefined ⇒ true」那一族 JS 真值格）。
#
# ## 与 `tests/server/test_watermark_config_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `include_router(watermark_config.router)`（夹具
# docstring 自己写着本件不碰 `app.py`、接线由本文件守）——与 A1 / A2 两个文件同形；
# 全程不碰 `create_app`，`app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」
# 这一格（也因此没有重复注册可登记）。本用例测的正是那一格——两者互补。
#
# ## 为什么本族敢发请求（★ 照实登记一处系统盘副作用）
#
# 本族这一枪 `{}` → 处理函数第 1 步就是懒建服务（`_watermark_service(request)`）。
# `WatermarkApply.__init__` 会解析素材；随包 `vendor/watermark/` 不存在时
# 解析落空，服务只打一条 warn、image/video/audio 全部按 OFF 走——**不建任何目录、
# 不落任何文件**（`canvas/watermark_apply.py` 的 best-effort 语义）。除此之外这一枪：
# 不碰工作区、不落产品盘、不出网、不跑 ffmpeg。回的 200 是我们自己的体（框架 404
# 给不出）。实测（`TestClient` 进程内）：`{}` → `200 {"ok":true,"enabled":true}`
# （`enabled === undefined ⇒ true` 那一格，判据在 `watermark_config_route` 的成功支）。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 全表吃斜杠的通配三条路径 / 五个路由对象，前缀都不是 `/api/watermark`，一条都盖
#    不到。
# 2. 实测（真 `create_app()` 摊平 `_iter_registered_routes`，只建 app、不发请求）：
#    接线前本路径 0 命中；接线后本路径恰好 1 条（本模块、POST、状态码 200）。反向
#    （本族这条的正则去匹配全表其余路径）命中 0 条。⚠️ 同一窗口另量了一枪
#    `GET /api/watermark/config` → 405 + `allow: POST`（本族 POST-only、不吃 GET）。
# 3. ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，共 16 行）：
#    本路径一条都不命中 ⇒ `_effective_parser_limit(本路径, "application/json")` → 102400
#    （全局默认）。★ 与本族路由模块自己写死的 `JSON_BODY_LIMIT_BYTES`（值 102_400）
#    同值但不同源（读闸 vs 头闸）——照实登记，不当作冲突。
E01_WATERMARK_CONFIG_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/watermark/config"),
)
E01_WATERMARK_CONFIG_ROUTE_COUNT = 1
E01_WATERMARK_CONFIG_ROUTES_MODULE = "server.routers.watermark_config"

# 那一枪要钉的体。消息来自本族路由模块的成功支（`watermark_config_route` 的
# `return {"ok": True, "enabled": enabled}`）——`{}` 体走 `enabled === undefined ⇒ true`。
E01_WATERMARK_CONFIG_ENABLED_BODY = {"ok": True, "enabled": True}


def test_create_app_registers_watermark_config_route(tmp_path: Path) -> None:
    """E-01 `server.routers.watermark_config`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与前几族同一个判据，期望值是本族自己的表。
    第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有 `:path`
    转换器也没有 `include_in_schema=False`，`openapi()["paths"]` 与路由表同形
    （实测 schema 里是 `post`）。

    外加一枪：`POST` 空对象体 ⇒ 我们的 200——「接线前是框架 404、接线后是我们的 200」
    这句话的自动夹具（框架体给不出 `ok`/`enabled` 两键）。这一枪会懒建水印服务
    （素材缺省时只 warn、全部按 OFF），照实登记在上面那个常量块里。

    次序与 请求体解析器限额那一格的证据，逐条写在上面那个常量块里。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        E01_WATERMARK_CONFIG_OPERATIONS,
        E01_WATERMARK_CONFIG_ROUTES_MODULE,
        E01_WATERMARK_CONFIG_ROUTE_COUNT,
    )

    response = client.post("/api/watermark/config", json={})

    assert response.status_code == 200, response.text
    assert response.json() == E01_WATERMARK_CONFIG_ENABLED_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── D-5 · 资产中心 reset（1 个路由对象 / 1 条操作）──────────────────────────
#
# 家族：`server.routers.asset_center_internal`（1 条写口；成功 201）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(asset_center_internal_router)`。
#
# ## 期望的 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `POST /api/asset-center/internal/reset` | `asset_center_internal.py` 的 `ASSET_CENTER_RESET_ROUTE` + `@router.post(ASSET_CENTER_RESET_ROUTE, status_code=status.HTTP_201_CREATED)` |
#
# 路径里一个 `{}` 都没有（固定字面量；自带 `api/` 前缀、不另加 prefix）。⚠️ 那条
# `internal/` 是命名约定不是鉴权门（该模块 docstring 写明：无 body、无 header 门、
# 无角色校验）——所以本用例的判据里不含任何鉴权断言；成功 201 与两支语义归
# `tests/server/test_asset_center_internal_routes.py` 那一族。
#
# ## 与 `tests/server/test_asset_center_internal_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + 两条 `include_router`（`asset_center_router` +
# `asset_center_internal.router`；同一夹具还 `monkeypatch` 了
# `STARDUST_ASSET_CENTER_DIR_ENV` 指到 tmp）——全程不碰 `create_app` ⇒ `app.py` 里那一行
# 有没有它都照绿，它测不到「那一行在不在」这一格（也因此没有重复注册可登记）。它测的
# 是路由体（换根 / 清根两支、WIPE 开关那句 403 文案）。本用例测的正是那一格。
#
# ## 为什么本族不发请求（★ 与 E-30 / E-01 那两格性质相反）
#
# 本路由每条支路都动真格，一枪就能漂到本进程的别处去：
#
# 1. 默认支（不带查询键）走 `set_active_root(None)`（`asset_center_internal.py` 的
#    `reset_route` 换根支）＝删掉那个 env、回落默认根——进程级 env 变更，会漂进同一
#    pytest 进程里其它用例（A5/B2 那两格躲进程级单例是同一类理由，本格更重：它改的是
#    env 本身）。
# 2. `?wipe=disk` 支是真清根（`reset_route` 清根支的 `wipe_all`；本仓另有一道
#    `STARDUST_RESET_ALLOW_WIPE=1` 的开关，见那一族夹具顶上的文案）——破坏性动作，本文件不
#    替它撑腰。
# 3. 两支都要先懒建 `AssetCenterBundleOps`（`reset_route` 的 `_bundle_service(request)`）
#    ——M6 / M7 那两族登记的同一个脏面（`~/StardustCanvas/.asset-center`，本文件开头写过
#    「污染过两次」）。
#
# ⇒ 本用例只读路由表（`_created_app`，一个请求都不发），判据只到「那一行在不在」。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 同前缀近邻：`asset_center` 那 26 条都在 `/api/asset-center/` 下，但第三段全是
#    `entities` / `attachments` / `suggestions` / `search` / `import` …——没有一条第三段
#    是 `internal`，也没有 `/api/asset-center/{x:path}` 这类通配 ⇒ 一条都盖不到本族。
# 2. 全表吃斜杠的通配三条路径 / 五个路由对象，前缀都不是 `/api/asset-center`。
# 3. 实测（真 `create_app()` 摊平 `_iter_registered_routes`，只建 app、不发请求）：
#    接线前本路径 0 命中；接线后本路径恰好 1 条（本模块、POST、201）。反向（本族这条
#    的正则去匹配全表其余路径）命中 0 条。
# 4. ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，共 16 行）：
#    本路径一条都不命中 ⇒ 落全局默认 102400。⚠️ 但这不承重：本路由的入参全在查询串上
#    （`wipe` / `dir` 两个 `Query`），处理函数一个字节 body 都不读 ⇒ 上限配多少都不改
#    这条路的回话。照实登记，不当作冲突。
D5_ASSET_CENTER_INTERNAL_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/asset-center/internal/reset"),
)
D5_ASSET_CENTER_INTERNAL_ROUTE_COUNT = 1
D5_ASSET_CENTER_INTERNAL_ROUTES_MODULE = "server.routers.asset_center_internal"


def test_create_app_registers_asset_center_internal_route(tmp_path: Path) -> None:
    """D-5 `server.routers.asset_center_internal`（1）→ 那一条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与 M6 / M7 那两条同一个判据，期望值是本族
    自己的表。第二证人这一格本族不需要另给 `openapi_operations`：这条路径既没有
    `:path` 转换器也没有 `include_in_schema=False`。

    一个请求都不发：本路由两支都动真格（默认支改进程 env、`wipe=disk` 支真清根），
    理由与三条证据逐条写在上面那个常量块里——与 M6/M7 那两族同一条纪律。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        D5_ASSET_CENTER_INTERNAL_OPERATIONS,
        D5_ASSET_CENTER_INTERNAL_ROUTES_MODULE,
        D5_ASSET_CENTER_INTERNAL_ROUTE_COUNT,
    )


# ── 技能包九条（1 个路由对象 / 9 条操作）────────────────────────────────────
#
# 家族：`server.routers.skills`（9 条操作：6 条固定段 + 3 条 `{name}` 段；成功码全 200）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的 `app.include_router(skills_router)`。
#
# ## 九条 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/skills` | `skills.py` 的 `SKILLS_LIST_ROUTE` + `@router.get(...)` |
# | 2 | `GET /api/skills/runtime` | `SKILLS_RUNTIME_ROUTE` + `@router.get(...)` |
# | 3 | `POST /api/skills/{name}/toggle` | `SKILLS_TOGGLE_ROUTE` + `@router.post(...)` |
# | 4 | `POST /api/skills/permissions` | `SKILLS_PERMISSIONS_ROUTE` + `@router.post(...)` |
# | 5 | `GET /api/skills/{name}/files` | `SKILLS_FILES_ROUTE` + `@router.get(...)` |
# | 6 | `GET /api/skills/{name}/file-content` | `SKILLS_FILE_CONTENT_ROUTE` + `@router.get(...)` |
# | 7 | `POST /api/skills/reload` | `SKILLS_RELOAD_ROUTE` + `@router.post(...)` |
# | 8 | `POST /api/skills/upload-check` | `SKILLS_UPLOAD_CHECK_ROUTE` + `@router.post(...)` |
# | 9 | `GET /api/skills/paths` | `SKILLS_PATHS_ROUTE`（桌面壳取 skills.paths 的只读接口，目录真相在 Python） |
#
# 三条 `{name}` 以模块常量/装饰器为准（含花括号）；成功状态码全是 200（装饰器未声明
# 其它成功码）——但它不进本用例的判据：判据钉 `(方法, 路径, 模块)` 三元组与条数；
# 状态码与体形状归 `tests/server/test_skills_routes.py`。
#
# ## 与 `tests/server/test_skills_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `include_router(skills.router)`（夹具 docstring 自写
# 「本件不碰 `app.py`（接线后置）」），测的是路由体（状态码 / 体形状 / 键序 / 畸形体
# 400 / 越界 / 降级两支）——正因为它自己补了那一行，`app.py` 里那一行有没有它都照绿
# ⇒ 它测不到「那一行在不在」这一格（它自己的 `test_八条路由全在` 与
# `test_固定段不被通配吃掉` 也都在那个裸 app 上）。本用例测的正是那一格。
# ⚠️ 登记（本件没动它）：那一行是活的自装行；但它与媒体四条 / A5 那几格不同：它是裸
# `FastAPI()`、不是 `create_app()` + 补一行 ⇒ 接线落地后没有重复注册可登记（与 D-5 那格
# 同形）。判别与处置归复核，不归本件。
#
# ## 为什么本族敢发请求——挑的一枪第一段就拒
#
# 挑的一枪是 `POST /api/skills/upload-check` + 空对象体 `{}`：处理函数第一步读体、第二步
# `name = payload.get("name")`，第三步 `is_truthy(name)` 与 `is_valid_skill_name` 双不过
# ⇒ 我们的业务 400（码 `SKILL_INVALID_NAME`）——三步都排在任何服务调用之前 ⇒ 这一枪
# 不进服务层、不落盘、不碰 `app.state`、不出网（本条明确降级：云上传半边判死，`skills.py`
# 模块 docstring 的「两处裁定」一节写明）。而它回的 400 带业务码（框架 404 给不出
# `code`）——正是本文件开头那张「两身份」表要的那件东西。未接线签名（接线前基线实测，
# `TestClient` 进程内，九条样路径逐条）：全 404 + `{"detail":"Not Found"}`、`allow` 空
# ——`/api/skills` 系路径没有任何已挂兄弟路由按路径吃得住。接线后同一枪：400 +
# `{"code":"SKILL_INVALID_NAME","message":"技能名称无效"}`。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 本族自己的三条 `{name}` 通配都是三段（`(?P<name>[^/]+)` 默认转换器、不吃斜杠），
#    五条固定路径都是两段（`/api/skills`、`/runtime`、`/permissions`、`/reload`、
#    `/upload-check`）⇒ 本族内部两两不撞（`skills.py` 模块 docstring 的「没有次序承重」
#    一节就是这张表）。
# 2. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`、`/api/thumbnail/{requested_path:path}`——前缀都不是
#    `/api/skills`，一条都盖不到本族。
# 3. 实测（真 `create_app()` 摊平路由表 `_iter_registered_routes`，只建 app、不发请求）：
#    接线前八条样路径各 0 命中；接线后各恰好 1 条（全是本模块，方法也对上）。反向
#    （本族八条正则去匹配全表其余路径）各命中 0 条。⇒ 两个方向都恰好 1 对 1，`app.py`
#    里那一行放哪儿都行，本用例不断言次序。
# 4. 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`）：八条路径
#    一条都不命中任何挂载前缀的段边界 ⇒ 落全局默认 102400；四条 POST 的处理函数自己
#    再收一次体（`_read_body_object`）——两层同值，不承重。照实登记，不当作冲突。
SKILLS_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/skills"),
    ("GET", "/api/skills/runtime"),
    ("POST", "/api/skills/{name}/toggle"),
    ("POST", "/api/skills/permissions"),
    ("GET", "/api/skills/{name}/files"),
    ("GET", "/api/skills/{name}/file-content"),
    ("POST", "/api/skills/reload"),
    ("POST", "/api/skills/upload-check"),
    # P-357（2026-10-29）：桌面壳取 skills.paths 的只读接口（目录真相在 Python）。
    ("GET", "/api/skills/paths"),
)
SKILLS_ROUTE_COUNT = 9
SKILLS_ROUTES_MODULE = "server.routers.skills"

# 那一枪要钉的体。消息来自本族路由模块（`SKILL_INVALID_NAME_CODE` /
# `INVALID_NAME_MESSAGE`；缺 `name` 那一格是路由模块自己的一格）。
SKILLS_INVALID_NAME_BODY = {
    "code": "SKILL_INVALID_NAME",
    "message": "技能名称无效",
}


def test_create_app_registers_skills_routes(tmp_path: Path) -> None:
    """技能包 `server.routers.skills`（9）→ 那九条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与 M6 / M7 及前面各族同一个判据，期望值是本族
    自己的表。第二证人这一格本族不需要另给 `openapi_operations`：九条路径既没有
    `:path` 转换器（`{name}` 是普通参数，不触发 `path_format` 抹后缀）也没有
    `include_in_schema=False`，实测 `openapi()["paths"]` 九条逐条同形。

    外加一枪：`POST /api/skills/upload-check` + `{}` ⇒ 我们的业务 400
    （`SKILL_INVALID_NAME`）——「接线前是框架 404、接线后是我们的 400」这句话的自动夹具
    （框架体给不出 `code`）。这一枪第一段就拒，零盘 IO、不碰 `app.state`、不出网。
    读数与碰撞分析写在上面那个常量块里。

    ## 牙齿台账

    把 `app.include_router(skills_router)` 注释掉 → 只红本用例（同组其余用例照绿，
    没有一条被连累），失败消息是差集打印出缺的元组（`_assert_family_registered` 的
    第 ② 层）。恢复后重跑整组全绿；恢复前后的 `app.py` sha256 相同。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        SKILLS_OPERATIONS,
        SKILLS_ROUTES_MODULE,
        SKILLS_ROUTE_COUNT,
    )

    response = client.post("/api/skills/upload-check", json={})

    assert response.status_code == 400, response.text
    assert response.json() == SKILLS_INVALID_NAME_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── O-1 项目归档五条（1 个路由对象 / 5 条操作）──────────────────────────────
#
# 家族：`server.routers.project_archive`（5 条操作，五条全是 POST；成功码全 201）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的
# `app.include_router(project_archive_router)`。
#
# ## 五条 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `POST /api/projects/archive/prepare-export` | `project_archive.py` 的 `PREPARE_EXPORT_PATH` + `@router.post(...)` |
# | 2 | `POST /api/projects/archive/export` | `EXPORT_PATH` + `@router.post(...)` |
# | 3 | `POST /api/projects/archive/asset-hashes` | `ASSET_HASHES_PATH` + `@router.post(...)` |
# | 4 | `POST /api/projects/archive/import` | `IMPORT_PATH` + `@router.post(...)` |
# | 5 | `POST /api/projects/archive/rewrite-vault-paths` | `REWRITE_VAULT_PATHS_PATH` + `@router.post(...)` |
#
# 五条路径没有一条带参数段（一个 `{}` 都没有）、都是固定字面量；路由前缀
# `api/projects/archive` 已并进各常量。钉的是落进 `app.routes` 的那一串，所以以常量/
# 装饰器为准。⚠️ 本族 5 个路由对象 / 5 条操作（五条都是 POST、没有 HEAD 同形那一格，
# 与媒体四条不同）。成功码 201（本仓五条路由都显式写 `status_code=201`）——但它不进
# 本用例的判据：判据钉的是 `(方法, 路径, 模块)` 三元组与条数；状态码族与体形状归
# `tests/server/test_project_archive_routes.py` 那一族。
#
# ## 与 `tests/server/test_project_archive_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `app.include_router(project_archive_router)`（该文件
# 自写它不碰 `app.py`），测的是路由体（五条的状态码族 / 出网体
# 逐键 / DTO 逐格消息 / 三条真库往返）——正因为它自己补了那一行，`app.py` 里那一行有
# 没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例测的正是那一格——两者互补。
# ⚠️ 登记（本件没动它）：那一行是活的自装行；但它与媒体四条 / A5 那几格不同：它是裸
# `FastAPI()`、不是 `create_app()` 再加一行 ⇒ 接线落地后没有重复注册可登记（与 D-5 /
# 技能包那两格同形）。判别与处置归复核。
#
# ## 为什么本族敢发请求——挑的一枪第一段就拒
#
# 挑的一枪是 `POST /api/projects/archive/prepare-export` + 空对象体 `{}`：处理函数第一段
# 是读体与 strict 解析，第三段就是 DTO 闸——`PrepareExportRequestDto` 只有必填 `dir` 一个
# 字段（`_DIR_FIELD`），没有 `@IsOptional` ⇒ 缺键 `undefined` 在 `isNotEmpty` 判负；
# 执行序（源装饰器序的倒序）下第一条消息就是 `dir should not be empty` ⇒ 我们的业务 400
# （码 `INVALID_REQUEST`，`_bad_request`）。三步都排在任何服务调用之前 ⇒ 这一枪不进
# 服务层、不落盘、不碰 `app.state`、不出网。而它回的 400 带业务码（框架 404 给不出
# `code`）——正是本文件开头那张「两身份」表要的那件东西。未接线签名（接线前基线实测，
# `TestClient` 进程内，五条样路径逐条）：全 404 + `{"detail":"Not Found"}`、allow 空
# ——`/api/projects/…` 系路径没有任何已挂兄弟路由按路径吃得住。接线后同一枪：400 +
# `{"code":"INVALID_REQUEST","message":"dir should not be empty"}`。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 本族五条全是固定字面量（一个 `{}` 都没有；实测摊平后逐条正则是锚定的
#    `^/api/projects/archive/…$`）⇒ 族内两两不撞（`export` 与 `prepare-export` 只差
#    前缀，锚定正则不吃短的）。
# 2. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`、`/api/thumbnail/{requested_path:path}`——前缀都不是
#    `/api/projects`，一条都盖不到本族。
# 3. 实测（真 `create_app()` 摊平路由表 `_iter_registered_routes`，只建 app、不发请求）：
#    接线前五条样路径各 0 命中；接线后各恰好 1 条（全是 `server.routers.project_archive`，
#    方法也都是 POST）。反向（本族五条正则去匹配全表其余路径）各命中 0 条。⇒ 两个方向
#    都恰好 1 对 1，`app.py` 里那一行放哪儿都行，本用例不断言次序。
# 4. 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，现量 16 行）：
#    四条路径一条都不命中任何挂载前缀的段边界 ⇒ 落全局默认 102400；
#    `/api/projects/archive/import` 确实命中它自己那一行
#    `("/api/projects/archive/import", "json", 256MB)`（那一行接线前就在
#    `_body_parser_mounts`，不是本笔加的）——本族 import 的读闸口径
#    （`ARCHIVE_IMPORT_JSON_LIMIT_BYTES`）与它是同一个真相，两层同值，不承重。
#    照实登记，不当作冲突。
PROJECT_ARCHIVE_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/projects/archive/prepare-export"),
    ("POST", "/api/projects/archive/export"),
    ("POST", "/api/projects/archive/asset-hashes"),
    ("POST", "/api/projects/archive/import"),
    ("POST", "/api/projects/archive/rewrite-vault-paths"),
)
PROJECT_ARCHIVE_ROUTE_COUNT = 5
PROJECT_ARCHIVE_ROUTES_MODULE = "server.routers.project_archive"

# 那一枪要钉的体。消息来自本族路由模块（第一条 DTO 消息：`_SHOULD_NOT_BE_EMPTY`
# 模板填 `dir` 得到；码 `INVALID_REQUEST` 本族借自 `assets.py`，出口是 `_bad_request`）。
PROJECT_ARCHIVE_DIR_REQUIRED_BODY = {
    "code": "INVALID_REQUEST",
    "message": "dir should not be empty",
}


def test_create_app_registers_project_archive_routes(tmp_path: Path) -> None:
    """项目归档 `server.routers.project_archive`（5）→ 那五条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与 M6 / M7 及前面各族同一个判据，期望值是本族
    自己的表。第二证人这一格本族不需要另给 `openapi_operations`：五条路径既没有
    `:path` 转换器（一个 `{}` 都没有）也没有 `include_in_schema=False`，实测
    `openapi()["paths"]` 五条逐条同形（都是 `post`）。

    外加一枪：`POST /api/projects/archive/prepare-export` + `{}` ⇒ 我们的业务 400
    （`INVALID_REQUEST` / `dir should not be empty`）——「接线前是框架 404、接线后是
    我们的 400」这句话的自动夹具（框架体给不出 `code`）。这一枪在 DTO 闸就拒，零盘 IO、
    不碰 `app.state`、不出网。读数与碰撞分析写在上面那个常量块里。

    ## 牙齿（注释掉 `app.py` 那一行 ⇒ 本用例恰红）

    把 `app.include_router(project_archive_router)` 注释掉 → 跑本文件 → 恰红本用例
    （失败消息不是框架那条 `{"detail":"Not Found"}`，而是差集打印出缺的五条，红在
    `router_wiring_support.py` 的第 ② 层）→ 恢复照 `git cat-file -p HEAD:<path> > <path>`
    + `git checkout-index -f -- <path>` 收尾（autocrlf 假 ` M` 坑；`git status` 净是
    「恢复到位」的证书）。本格牙齿排在提交之后跑（那正是上面那条恢复手段的前提——HEAD
    里已是接线版）；红/绿读数记在接线回话里，本格不预写读数（没跑过的数不写）。
    """
    client, _ = _real_app_client(tmp_path)
    _assert_family_registered(
        client.app,
        PROJECT_ARCHIVE_OPERATIONS,
        PROJECT_ARCHIVE_ROUTES_MODULE,
        PROJECT_ARCHIVE_ROUTE_COUNT,
    )

    response = client.post("/api/projects/archive/prepare-export", json={})

    assert response.status_code == 400, response.text
    assert response.json() == PROJECT_ARCHIVE_DIR_REQUIRED_BODY
    assert response.json() == PROJECT_ARCHIVE_DIR_REQUIRED_BODY
    assert FRAMEWORK_NOT_FOUND_DETAIL not in response.text


# ── J5 · 记忆五条（1 个路由对象 / 5 条操作）────────────────────────────────
#
# 家族：`server.routers.memory`（5 条操作：3 GET + 1 POST + 1 DELETE）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的 `app.include_router(memory_router)`。
#
# ## 五条 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `GET /api/memory` | `src/server/routers/memory.py` 的 `MEMORY_LIST_ROUTE` + `@router.get(...)` |
# | 2 | `GET /api/memory/search` | `MEMORY_SEARCH_ROUTE` + `@router.get(...)` |
# | 3 | `GET /api/memory/{scope}/{name}` | `MEMORY_READ_ROUTE` + `@router.get(...)` |
# | 4 | `POST /api/memory` | `MEMORY_WRITE_ROUTE` + `@router.post(...)` |
# | 5 | `DELETE /api/memory/{scope}/{name}` | `MEMORY_DELETE_ROUTE` + `@router.delete(...)` |
#
# 五条路径里第 3／5 两条带参数段（`{scope}` / `{name}`，都是无转换器的 `str` 路径参数）
# ——实测 `openapi()["paths"]` 里那两串同形（转换器后缀不会被抹）；路由前缀
# `api/memory` 已并进各常量。钉的是落进 `app.routes` 的那一串，所以以常量/装饰器为准。
# ⚠️ 本族 5 个路由对象 / 5 条操作（没有 HEAD 同形那一格，与媒体四条不同）。
#
# ## 与 `tests/server/test_memory_routes.py` 的分工（别把两边当成重复）
#
# 那个文件的夹具是裸 `FastAPI()` + `app.include_router(memory_router)`（该文件自写
# 「`app.py` 那一行归接线，本文件只测路由行为」），测的是路由体（五条的状态码族 /
# 出网体逐键 / DTO 逐格消息 / 真盘往返与 `memory_changed` 事件）——正因为它自己补了
# 那一行，`app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例
# 测的正是那一格——两者互补。
# ⚠️ 登记（本件没动它）：那一行是活的自装行；但它与媒体四条 / A5 那几格不同：它是裸
# `FastAPI()`、不是 `create_app()` 再加一行 ⇒ 接线落地后没有重复注册可登记（与 O-1 /
# D-5 / 技能包那几格同形）。判别与处置归复核。
#
# ## 为什么不发请求（本文件「只读路由表」那一路）
#
# 本族读写的是真目录、不是夹具里的假目录：用户域缺省落在 `hubRoot()/memory`
# （env `STARDUST_MEMORY_DIR` 不设就是它，见 `src/server/routers/memory.py` 的
# `_user_memory_dir`），而 `_created_app()` 这一侧没有那层 monkeypatch ⇒ 这里一发请求
# 就是真盘。本用例只建 app、只读路由表（`_created_app` + `_assert_family_registered`），
# 一个请求都不发。路由体那一半由 `tests/server/test_memory_routes.py` 负责——它的夹具
# 把 `STARDUST_MEMORY_DIR` 先指进 tmp。
#
# ## ★ 次序：无冲突（结论同 `memory.py` 模块 docstring，并补本文件一条现量）
#
# 1. 族内：参数路径（`/api/memory/{scope}/{name}`）与固定路径（`/api/memory`、
#    `/api/memory/search`）段数就不同（`memory.py` 模块 docstring 的说明）⇒ 短的那条
#    锚定、不吃长的（`/api/memory/search` 那一段是字面量，不是参数）。
# 2. 全表吃斜杠的通配是 `/files/{requested_path:path}`、`/api/assets/{folder:path}`、
#    `/api/thumbnail/{requested_path:path}` 三条——前缀都不是 `/api/memory`（零条能
#    匹配）。⇒ `app.py` 里那一行放哪儿都行，本用例不断言次序。
# 3. 实测（真 `create_app()` 摊平路由表 `_iter_registered_routes`，只建 app、不发请求）：
#    接线前四条不同样路径各 0 命中；接线后四条样路径逐条只命中本族：`/api/memory`
#    GET + POST、`/api/memory/search` GET、`/api/memory/{scope}/{name}` GET + DELETE。
#    ⚠️ 反向（本族正则去匹配别人家的路径）本文件未量——照「没跑过的数不写」的规矩只记
#    跑过的。
MEMORY_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("GET", "/api/memory"),
    ("GET", "/api/memory/search"),
    ("GET", "/api/memory/{scope}/{name}"),
    ("POST", "/api/memory"),
    ("DELETE", "/api/memory/{scope}/{name}"),
)
MEMORY_ROUTE_COUNT = 5
MEMORY_ROUTES_MODULE = "server.routers.memory"


def test_create_app_registers_memory_routes(tmp_path: Path) -> None:
    """记忆 `server.routers.memory`（5）→ 那五条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与 M6 / M7 及前面各族同一个判据，期望值是本族
    自己的表。第二证人这一格本族不需要另给 `openapi_operations`：五条路径里那两条
    参数段都是无转换器的 `{scope}` / `{name}`（不触发 `path_format` 抹后缀）、也没有
    `include_in_schema=False`，实测 `openapi()["paths"]` 三串同形
    （`/api/memory` → `get`+`post`；`/api/memory/search` → `get`；
    `/api/memory/{scope}/{name}` → `get`+`delete`）。

    为什么只读路由表、不发请求（本族缺省落用户真目录），写在上面那个常量块的
    「不发请求」一节。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        MEMORY_OPERATIONS,
        MEMORY_ROUTES_MODULE,
        MEMORY_ROUTE_COUNT,
    )


# ── 生成族 · 主 router 十三条（1 个路由对象 / 13 条操作）────────────────────
#
# 家族：`server.routers.generation`（13 条操作：12 POST + 1 GET；全单方法）。
#
# 守的是 `src/server/app.py` 的 `create_app` 里的 `app.include_router(generation_router)`。
#
# ★ 本格守的 include 行早已上线，但本文件此前没有该族的哨兵格——
# 该族此前没有任何接线哨兵格（本文件里只有 `generation_queue`／
# `generation_task_query`／`generation_metrics` 三个别的族）。本文件按「新家族补格」
# 的体例补这一格（判据一字未动）。
#
# ## 十三条 `(方法, 路径)`（取自 router 模块的常量与装饰器）
#
# | # | `(方法, 路径)` | 出处 |
# |---|---|---|
# | 1 | `POST /api/canvas/generation/reconcile` | `src/server/routers/generation.py` 的 `reconcile_generation_route` 的装饰器（内联字面量） |
# | 2 | `POST /api/canvas/placeholder/cleanup` | `cleanup_placeholder_route` 的装饰器（内联字面量，多行） |
# | 3 | `POST /api/canvas/placeholder` | `add_placeholder_route` 的装饰器（内联字面量，多行） |
# | 4 | `POST /api/canvas/placeholder/fail` | `fail_placeholder_route` 的装饰器（内联字面量，多行） |
# | 5 | `POST /api/canvas/execute-group` | `execute_group_route` 的装饰器（内联字面量，多行） |
# | 6 | `POST /api/canvas/generation-task` | `create_generation_task_route` 的装饰器（内联字面量，多行） |
# | 7 | `GET /api/canvas/workflows` | `list_workflows_route` 的装饰器（内联字面量） |
# | 8 | `POST /api/generate/image` | `GENERATE_IMAGE_PATH` + `generate_image_route` 的装饰器 |
# | 9 | `POST /api/generate/video` | `GENERATE_VIDEO_PATH` + `generate_video_route` 的装饰器 |
# | 10 | `POST /api/generate/image/submit` | `GENERATE_IMAGE_SUBMIT_PATH` + `generate_image_submit_route` 的装饰器 |
# | 11 | `POST /api/generate/video/submit` | `GENERATE_VIDEO_SUBMIT_PATH` + `generate_video_submit_route` 的装饰器 |
# | 12 | `POST /api/generate/speech` | `GENERATE_SPEECH_PATH` + `generate_speech_route` 的装饰器 |
# | 13 | `POST /api/generate/speech/submit` | `GENERATE_SPEECH_SUBMIT_PATH` + `generate_speech_submit_route` 的装饰器 |
#
# 十三条路径里一个参数段都没有（没有 `{}`）。钉的是落进 `app.routes` 的那一串，所以以
# 常量/装饰器为准。⚠️ 成功状态码三档（201 × 9——reconcile／placeholder 与
# generation-task／四条 `generate/*`（含 speech 两条）；204 × 2——cleanup／fail；
# 200 × 2——execute-group／workflows）不进本用例的判据：判据钉 `(方法, 路径, 模块)`
# 三元组与条数；状态码与体形状归各族自己的点名件（见下）。
# ⚠️ 本族 13 个路由对象 / 13 条操作（全单方法、没有 HEAD 同形那一格，与媒体四条不同）。
#
# ## 与各点名件的分工（别把两边当成重复）
#
# 本族的 13 条在点名件里分散在几处，多数以 `create_app(...)` + 自己再补一行
# `app.include_router(generation_router)` 的形状测路由体——正因为它自己补了那一行，
# `app.py` 里那一行有没有它都照绿 ⇒ 它测不到「那一行在不在」这一格。本用例测的正是
# 那一格——两者互补。
# ⚠️ 例外登记：`tests/server/test_dto_gate_wiring_four.py` 的 `client` 夹具不补那一行
# （明写「四条路由的注册是 `app.py` 那一行 `app.include_router(generation_router)` 的
# 活」），它守的是 4 条（placeholder×3 + execute-group）；本格守 13 条——两者互补、
# 不重复。
#
# ## 为什么不发请求（本文件「只读路由表」那一路）——两条理由，逐格给证据
#
# 1. 12 条处理器要从 `app.state` 取进程级单例：`_service(request)`
#    （`app.state.canvas_service`——它同时是内存缓存／写入序号记忆／单写者锁的载体）、
#    `_group_executor(request)`（`app.state.canvas_group_executor`——重入闸靠这份跨请求
#    记忆）、`_submit_engine(request)`（`canvas_group_executor.generate_engine` + 账本）。
#    发一枪就真建卡／真起任务／真跑 ffmpeg／真打云端或本地 TTS ⇒ 本用例的成败会被绑到
#    宿主机与云端上。
# 2. 第 13 条（`GET /api/canvas/workflows`）不碰 `app.state`，但它真读宿主机的工作流
#    目录（每次新建一个 `WorkflowLibrary`，读 `COMFYUI_WORKFLOW_DIR`）⇒ 发一枪同样把
#    成败绑到「盘上那堆工作流」的内容（与 A1 那格同一条理由）。
# ⇒ 整族选「只读路由表」：问的是「那条 include 在不在」，读路由表比发请求更近，且一个
# 字节都不落盘、不碰 `app.state`、不出网。
# ⚠️ 代价照实说：本用例证明了「十三条都在表里」，没有证明「请求真回 201/204/200」。
# 后一半归各族点名件。
#
# ## ★ 次序：无冲突——逐条给证据
#
# 1. 全表吃斜杠的通配是三条路径 / 五个路由对象：`/api/assets/{folder:path}`、
#    `/files/{requested_path:path}`（HEAD + GET）、`/api/thumbnail/{requested_path:path}`
#    （HEAD + GET）——前缀都不是 `/api/canvas` 或 `/api/generate`，一条都盖不到本族。
# 2. 实测（真 `create_app()` 摊平路由表 `_iter_registered_routes`，只建 app、不发请求）：
#    十三条样路径各恰好 1 条命中（按 `(路径, 方法)` 数与按路径数都是 1——本族没有同路径
#    异方法兄弟），属主全部是 `server.routers.generation`。反向（本族十三条的正则去匹配
#    全表其余不含参数段的样路径）各命中 0 条（本族不会吃掉任何别人的请求）。
# 3. ★ 请求体解析器限额挂载表（`src/server/app.py` 的 `_body_parser_mounts`，现读共 16
#    行——`/api/canvas` 那行 `limit=None` ＝与 `MAX_REQUEST_BODY_BYTES` 同源、
#    `/api/generate` 那行 16MB 写死）：本族 13 条全部「命中」——7 条 `/api/canvas/*`
#    落 `/api/canvas` 行、6 条 `/api/generate/*` 落 `/api/generate` 行 ⇒
#    `_effective_parser_limit(本路径, "application/json")` 一律 16777216（两行同值不同源）。
#    照实登记：本族是「命中且承重」那一格（12 条 POST 真读体；`GET /api/canvas/workflows`
#    不读体）——与 A5／B1／F1 的「不命中 ⇒ 102400」、A4／B2 的「命中但不承重」都不同。
GENERATION_OPERATIONS: tuple[tuple[str, str], ...] = (
    ("POST", "/api/canvas/generation/reconcile"),
    ("POST", "/api/canvas/placeholder/cleanup"),
    ("POST", "/api/canvas/placeholder"),
    ("POST", "/api/canvas/placeholder/fail"),
    ("POST", "/api/canvas/execute-group"),
    ("POST", "/api/canvas/generation-task"),
    ("GET", "/api/canvas/workflows"),
    ("POST", "/api/generate/image"),
    ("POST", "/api/generate/video"),
    ("POST", "/api/generate/image/submit"),
    ("POST", "/api/generate/video/submit"),
    ("POST", "/api/generate/speech"),
    ("POST", "/api/generate/speech/submit"),
)
GENERATION_ROUTE_COUNT = 13
GENERATION_ROUTES_MODULE = "server.routers.generation"


def test_create_app_registers_generation_routes(tmp_path: Path) -> None:
    """生成族 `server.routers.generation`（13）→ 那十三条挂在 `create_app()` 上。

    判据是 `_assert_family_registered` 那四层（① 表自检 ② `(方法, 路径, 模块)` 差集
    ③ 条数 ④ `openapi()` 第二证人）——与 M6 / M7 及前面各族同一个判据，期望值是本族
    自己的表。第二证人这一格本族不需要另给 `openapi_operations`：十三条路径里一个 `{}`
    都没有（不触发 `path_format` 抹后缀）、也没有 `include_in_schema=False`（不躲
    schema）——实测 `openapi()["paths"]` 十三条逐条同形（全单方法：12 条 `post`、
    1 条 `get`）。

    为什么只读路由表、不发请求（12 条处理器要进程级单例、第 13 条真读宿主机工作流
    目录），逐格证据写在上面那个常量块的两条理由里；次序与 请求体解析器两格也写在
    那里面。

    ★ 牙齿：本文件未做变异实测（`app.py` 在本文件红线之外、只读）——照实登记，不把
    「没跑过的数」写成读数。本格的第一颗牙是四层判据本身（同一判据在 A1 / A5 / A4 /
    J5 各族的牙齿台账里逐族实测过：把 `app.py` 那一行注释掉 ⇒ ② 差集打印缺的元组、
    红在 `router_wiring_support.py` 的第 ② 层）；本文件跑了整组。
    """
    app = _created_app(tmp_path)
    _assert_family_registered(
        app,
        GENERATION_OPERATIONS,
        GENERATION_ROUTES_MODULE,
        GENERATION_ROUTE_COUNT,
    )

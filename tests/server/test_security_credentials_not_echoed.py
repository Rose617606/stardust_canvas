r"""安全①：**凭据不回显**（发布前检查清单③；用户点名「一大堆没做」）。

## 测什么

1. 请求头里带假凭据（`Authorization: Bearer <假 token>`、`X-Api-Key`、`Cookie: token=`）
   去打一条**必然失败**的技能接口，断言：
   - 响应体里没有假 token 原值；
   - `caplog` 里没有；
   - 落盘日志（`logging_setup` 的真实出口）里没有。
2. 技能接口的错误**回显外部输入**那一格：`GET /api/skills/s/file-content?path=<假 token>`
   的 404 句子会把 `path` **原值**抄进 `message`——断言响应体里没有原值。
3. 全局兜底异常（`app.py` 的 `@app.exception_handler(Exception)`）：异常消息里带
   `api_key=<假 token>` 时，断言响应体、`caplog`、落盘日志都没有原值。

## 不测什么

- **不测**真实云凭据（本机没有，见检查清单）；这里的 token 是**已知假串**。
- **不测**鉴权/越权语义（那是另一格）；本文件只问「原值会不会被抄出去」。
- **不测** `RedactionFilter` 的词表覆盖面——那份在
  `tests/server/test_security_redaction_filter.py`。

## 现在红还是绿

| 用例 | 现在 | 哪个改动会让它变 |
|---|---|---|
| `test_请求头凭据_不进失败响应也不进日志` | **绿** | 任何中间件/路由开始回显或**原值**记录请求头 → 红 |
| `test_技能接口_路径里的敏感串不回显` | **红（xfail strict）** | 技能接口错误体出口先过 `logging_setup.redact()`（或不再回显外部输入）→ XPASS，摘标记 |
| `test_全局兜底500_异常消息里的凭据不回显` | **红（xfail strict）** | `server/http_errors.py::error_response` 对 `str(error)` 脱敏**且** `exc_info` 的 traceback 也脱敏 → XPASS，摘标记 |

★ 缺口不是「猜的」：本文件第二、三条在写下的当天**真跑红**（响应体里能直接读到假
token；落盘日志的 `RuntimeError: ... api_key=sk-PROBE...` 那一行也能读到）。第三条第
二半（traceback）与 `RedactionFilter` 的「`exc_info` 不动」是同一个根因，另一半面在
`test_security_redaction_filter.py::test_异常栈里的敏感串也脱敏`。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from canvas import skills_service
from server import logging_setup
from server.app import create_app
from server.routers import skills

# 已知假凭据：`sk-` 形状（同时会被 `RedactionFilter` 的 `sk-` 规则认出来）。
PROBE_SECRET = "sk-PROBE0123456789abcdef"
# 另一种形状（不以 sk- 开头），用来证明「不是只认得一种前缀」。
PROBE_TOKEN = "bearer-probe-1234567890"

# 技能包目录的五个环境变量（照 `tests/server/test_skills_routes.py` 的夹具口径清干净）。
SKILL_ENV_NAMES = (
    "NODE_ENV",
    "STARDUST_SKILLS_DIR",
    "EXTRA_SKILLS_DIRS",
    "STARDUST_SKILL_PERMISSIONS_FILE",
    "OPENCODE_CONFIG_DIR",
)


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Iterator[None]:
    """`configure_logging` 是全局动作（root handler ＋ 监听线程）：逐条收干净。

    Why：本仓其余用例的 `caplog` 依赖 root 上原有的 handler；多留一条本模块的链
    会让后面所有用例的日志改道（还会多写一份盘）。与
    `tests/server/test_logging_setup.py` 的同名夹具同一条理由。
    """
    root = logging.getLogger()
    handlers_before = list(root.handlers)
    level_before = root.level
    yield
    logging_setup.shutdown_logging()
    for handler in list(root.handlers):
        if handler not in handlers_before:
            root.removeHandler(handler)
    root.setLevel(level_before)


@pytest.fixture
def skills_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """最小技能 app（自挂技能 router）＋ 一个真实存在的技能目录。

    ★ 目录是真的：`file-content` 先校验名字格式，再查盘；技能不存在时走的是
    `SkillNotFoundError`（句子只带技能名），测不到「路径回显」那一格。
    """
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in SKILL_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    extra_dir = tmp_path / "extra-skills"
    monkeypatch.setenv("EXTRA_SKILLS_DIRS", str(extra_dir))
    skills_service.reset_service_for_tests()

    skill_dir = extra_dir / "s"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_bytes(b"---\nname: s\n---\n\n# s\n")

    app = FastAPI()
    app.include_router(skills.router)
    with TestClient(app) as client:
        yield client
    skills_service.reset_service_for_tests()


def _read_log_text(log_dir: Path) -> str:
    log_file = log_dir / logging_setup.LOG_FILE_NAME
    return log_file.read_text(encoding="utf-8") if log_file.exists() else ""


# ══════════════════════════════════════════════════════════════════
# 一、请求头里的凭据：失败响应 / caplog / 落盘日志三处都不许有原值
# ══════════════════════════════════════════════════════════════════


def test_请求头凭据_不进失败响应也不进日志(
    skills_client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """把三种常见凭据形状放进请求头，打一条**必然 400**的技能路由。

    判据三处：响应体、`caplog`、`logging_setup` 的落盘日志——任何一处出现原值即红。

    **牙齿**：将来谁加一条“记录请求头”的中间件，或把 `Authorization` 拼进错误句，
    这条当场红（`RedactionFilter` 只护日志那一路，护不住响应体）。
    """
    log_dir = tmp_path / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(log_dir))
    logging_setup.configure_logging()

    with caplog.at_level(logging.DEBUG):
        response = skills_client.get(
            # `-bad` 不是合法技能名（首字符必须是字母/数字）⇒ 400，且句子不含输入。
            "/api/skills/-bad/files",
            headers={
                "Authorization": f"Bearer {PROBE_SECRET}",
                "X-Api-Key": PROBE_TOKEN,
                "Cookie": f"token={PROBE_TOKEN}",
            },
        )

    logging_setup.shutdown_logging()
    assert response.status_code == 400, response.text

    for source_name, text in (
        ("响应体", response.text),
        ("caplog", caplog.text),
        ("落盘日志", _read_log_text(log_dir)),
    ):
        assert PROBE_SECRET not in text, f"{source_name}里出现了 Authorization 原值：{text}"
        assert PROBE_TOKEN not in text, f"{source_name}里出现了 X-Api-Key/Cookie 原值：{text}"


# ══════════════════════════════════════════════════════════════════
# 二、技能接口回显外部输入（现在红：缺口钉住）
# ══════════════════════════════════════════════════════════════════


@pytest.mark.xfail(
    strict=True,
    reason=(
        "技能接口 404 把 path 原样回显：message = '文件 \"<path>\" 不存在'。"
        "修法＝错误体出口（_not_found/_internal_error）先过 logging_setup.redact()，"
        "或干脆不回显外部输入；改完这条会 XPASS，摘掉标记。"
    ),
)
def test_技能接口_路径里的敏感串不回显(skills_client: TestClient) -> None:
    """`GET /api/skills/s/file-content?path=<假 token>` 的失败体不许带原值。

    这是「外部输入**原值**进错误体」的**活实例**：路径不存在 ⇒ 404，句子把 path 抄回来。
    同一族的越界那一格（目标存在 ⇒ 400）回的是固定句 `Path traversal is not allowed`，
    已经不带输入；漏的是 404/500 这两条。
    """
    response = skills_client.get(
        "/api/skills/s/file-content",
        params={"path": f"{PROBE_SECRET}.txt"},
    )

    assert response.status_code == 404, response.text
    assert PROBE_SECRET not in response.text, (
        f"失败响应体把敏感串原样回显了：{response.text}"
    )


# ══════════════════════════════════════════════════════════════════
# 三、全局兜底异常：响应体 / caplog / 落盘日志（现在红：两个缺口一起钉）
# ══════════════════════════════════════════════════════════════════


async def _explode_with_secret(_request: Request) -> Any:
    """测试用抛错路由：异常消息里带一个**像凭据的串**。

    Why 用合成路由：本测试测的是**边界出口**（全局 handler ＋ 日志），不是某一条生产
    路由的内部逻辑；与 `tests/server/test_app_global_error_fallback.py` 同一条合法性
    理由（测试路由只是把异常送进管子的探针）。
    """
    raise RuntimeError(f"upstream rejected api_key={PROBE_SECRET}")


@pytest.mark.xfail(
    strict=True,
    reason=(
        "两个缺口叠在一起：① error_response 兜底体直接用 str(error) ⇒ 响应体回显；"
        "② logger.error(..., exc_info=True) 的 traceback 不过 RedactionFilter ⇒ 落盘日志回显。"
        "两处都改完这条才会 XPASS；只改一处仍是红（xfail 继续记缺口）。"
    ),
)
def test_全局兜底500_异常消息里的凭据不回显(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """未捕获异常里带 `api_key=<假 token>`：三处出口都不许出现原值。

    `TestClient` 必须 `raise_server_exceptions=False`（默认 True 会把异常直接抛给测试
    进程，走不到全局 handler）——同 `test_app_global_error_fallback.py`。
    """
    log_dir = tmp_path / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(log_dir))
    monkeypatch.setenv("STARDUST_DATA_DIR", str(tmp_path / "hub"))
    monkeypatch.setenv("STARDUST_ASSET_CENTER_DIR", str(tmp_path / "asset-center"))
    logging_setup.configure_logging()

    app = create_app(tmp_path / "canvas.json")
    app.add_api_route("/api/test-secret-leak-probe", _explode_with_secret, methods=["GET"])
    client = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level(logging.DEBUG):
        response = client.get("/api/test-secret-leak-probe")

    logging_setup.shutdown_logging()
    assert response.status_code == 500, response.text

    for source_name, text in (
        ("响应体", response.text),
        ("caplog", caplog.text),
        ("落盘日志", _read_log_text(log_dir)),
    ):
        assert PROBE_SECRET not in text, f"{source_name}里出现了异常消息里的凭据原值：{text}"

    # 错误体形状仍是本仓契约（不是拿“去掉 message”换绿）。
    body = response.json()
    assert body.get("code") == "INTERNAL_ERROR", body
    assert isinstance(body.get("message"), str) and body["message"], body
    # 落盘日志里仍要有这条失败的“骨架”（不许用“干脆不记”换绿）。
    log_text = _read_log_text(log_dir)
    assert "unhandled GET /api/test-secret-leak-probe failed" in log_text, log_text
    # 异常栈也仍要在（脱敏不等于丢栈）。
    assert "Traceback" in log_text, log_text
    # 防御性：json 可序列化（上面 response.json() 已覆盖，这里只留一句形状说明）。
    json.dumps(body, ensure_ascii=False)

r"""安全②：**日志脱敏 `RedactionFilter` 的覆盖面**（发布前检查清单·安全②）。

## 测什么

1. **词表正面**（现在绿）：把检查项点名的三类形状喂进 logger——
   `Authorization: Bearer xxx`、`api_key=xxx`、`sk-xxx`——加上 `secret:` 与 URL
   查询串里的 `access_token=`，断言**落盘日志**与**纯函数 `redact()`**里都没有原值，
   且键名/邻居保留不变（脱敏只动“值”那一半）。
2. **`RedactionFilter` 的 `args` 合并**（现在绿）：密钥只出现在参数里
   （`logger.warning("api_key=%s", secret)`）时也要被扫到——只扫 `record.msg` 的实现
   会在这里红。
3. **异常栈**（现在红，xfail strict）：`logger.exception(...)` 的 traceback 里带
   `api_key=<假 token>`；断言落盘日志里没有原值。`RedactionFilter` 只扫
   `record.getMessage()`，`exc_info` 的栈文本不过滤——这是**已知缺口**。
4. **未覆盖的常见键名**（现在红，xfail strict）：`refresh_token=` 与 `password=`。
   词表是 `api[_-]?key|token|secret`（`\b` 边界），`refresh_token` 里的 `token`
   前面是下划线、不构成词边界；`password` 根本不在词表里。

## 不测什么

- **不测**响应体回显（那份在 `test_security_credentials_not_echoed.py`）；
- **不测** `exc_text` 由 Formatter 缓存的边角（一次记录过两个 handler 时
  `exc_text` 只算一次），本文件只问“最终落盘那一份有没有原值”；
- **不测**非 Windows/非 utf-8 环境。

## 现在红还是绿

| 用例 | 现在 | 哪个改动会让它变 |
|---|---|---|
| `test_词表正面_三类形状都脱敏` | **绿** | 删掉 `_REDACTION_RULES` 任一条 → 红 |
| `test_密钥只在参数里_合并后仍被扫到` | **绿** | `RedactionFilter` 改成只扫 `record.msg` → 红 |
| `test_异常栈里的敏感串也脱敏` | **红（xfail strict）** | `RedactionFilter`/`Formatter` 对 `exc_info` 文本也脱敏 → XPASS，摘标记 |
| `test_refresh_token与password_也脱敏` | **红（xfail strict）** | 词表扩到 `refresh[_-]?token|password` 等常见键名 → XPASS，摘标记 |

★ **边界值写死在本文件里**（不从实现 import）：`sk-` / `Bearer` / `api_key` / `***`
都是字面量——从实现 import 的话，改常量会跟着一起改，等于没有闸。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Iterator

import pytest

from server import logging_setup

# 等监听线程落盘的上限与间隔（同 `test_logging_setup.py` 的口径）。
WRITE_WAIT_TIMEOUT_SECONDS = 2.0
WRITE_POLL_INTERVAL_SECONDS = 0.02


@pytest.fixture(autouse=True)
def _restore_root_logging() -> Iterator[None]:
    """`configure_logging` 动的是 root 与监听线程：逐条收干净（同既有日志用例）。"""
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
def log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """落点指进 tmp（`STARDUST_LOG_DIR` 同时是“显式点名落点”那一格）。"""
    target = tmp_path / "logs"
    monkeypatch.setenv(logging_setup.LOG_DIR_ENV, str(target))
    return target


def _read_log(log_dir: Path) -> str:
    log_file = log_dir / logging_setup.LOG_FILE_NAME
    return log_file.read_text(encoding="utf-8") if log_file.exists() else ""


def _wait_for_log_text(log_dir: Path, needle: str) -> str:
    """等监听线程把那一行写下去（轮询到上限；真慢＝真红，不把用例吊死）。"""
    deadline = time.monotonic() + WRITE_WAIT_TIMEOUT_SECONDS
    text = ""
    while time.monotonic() < deadline:
        if (log_dir / logging_setup.LOG_FILE_NAME).exists():
            text = _read_log(log_dir)
            if needle in text:
                return text
        time.sleep(WRITE_POLL_INTERVAL_SECONDS)
    return text


# ══════════════════════════════════════════════════════════════════
# 一、词表正面：检查项点名的三类形状（现在绿）
# ══════════════════════════════════════════════════════════════════


def test_词表正面_三类形状都脱敏(log_dir: Path) -> None:
    """`Authorization: Bearer xxx` / `api_key=xxx` / `sk-xxx` ＋ `secret:`／URL 查询串。

    判据两条：**原值一个都不在**；**键名与邻居保留不变**（脱敏不是整行删掉）。
    """
    logging_setup.configure_logging()
    logger = logging.getLogger("tests.security.redaction")

    logger.warning("Authorization: Bearer %s", "bearer-token-VALUE-123")
    logger.warning("api_key=%s", "api-key-VALUE-456")
    logger.warning("llm key=%s", "sk-abcdefgh12345678")
    logger.warning("secret: %s", "hunter2secret")
    logger.warning("GET /v1/x?access_token=%s&page=2", "access-token-VALUE-789")

    logging_setup.shutdown_logging()
    text = _read_log(log_dir)

    for leaked in (
        "bearer-token-VALUE-123",
        "api-key-VALUE-456",
        "sk-abcdefgh12345678",
        "hunter2secret",
        "access-token-VALUE-789",
    ):
        assert leaked not in text, f"{leaked} 原值落进日志了：{text}"

    assert "Bearer ***" in text, text
    assert "api_key=***" in text, text
    assert "sk-***" in text, text
    assert "secret: ***" in text, text
    assert "?access_token=***&page=2" in text, "只换值，别牵连邻居"


def test_密钥只在参数里_合并后仍被扫到(log_dir: Path) -> None:
    """密钥一半在模板、一半在参数里：只扫 `record.msg` 会漏掉参数那一半。

    **牙齿**：`RedactionFilter.filter` 里去掉 `record.getMessage()` 的合并
    （改成只扫 `record.msg`）→ 这条红。
    """
    logging_setup.configure_logging()
    logging.getLogger("tests.security.redaction.args").warning(
        "upstream rejected token=%s", "param-only-SECRET-321"
    )

    logging_setup.shutdown_logging()
    text = _read_log(log_dir)

    assert "param-only-SECRET-321" not in text, text
    assert "token=***" in text, text


# ══════════════════════════════════════════════════════════════════
# 二、纯函数同一套判据（当前通过）
# ══════════════════════════════════════════════════════════════════


def test_纯函数redact_三类形状与幂等() -> None:
    """`redact()` 是两条链共用的纯函数：形状、幂等都要对。"""
    assert logging_setup.redact("Authorization: Bearer abc123") == "Authorization: Bearer ***"
    assert logging_setup.redact("api_key=abc123") == "api_key=***"
    assert logging_setup.redact("sk-abcdefgh12345678") == "sk-***"
    once = logging_setup.redact("api_key=sk-abcdefgh12345678")
    assert logging_setup.redact(once) == once, "脱敏是幂等的（一条记录会过两个 handler）"


# ══════════════════════════════════════════════════════════════════
# 三、异常栈（现在红：缺口钉住）
# ══════════════════════════════════════════════════════════════════


@pytest.mark.xfail(
    strict=True,
    reason=(
        "RedactionFilter 只扫 record.getMessage()；logger.exception(...) 的 traceback "
        "由 Formatter 从 exc_info 生成，不经过滤 ⇒ 落盘日志的 'RuntimeError: …' 那行带原值。"
        "修法＝在 Formatter/记录上对 exc_text 也过 redact()（栈要留，值换掉）。"
    ),
)
def test_异常栈里的敏感串也脱敏(log_dir: Path) -> None:
    """异常消息里带 `api_key=<假 token>`：落盘日志（含 traceback）里不许有原值。"""
    probe = "sk-STACKPROBE0123456789"
    logging_setup.configure_logging()
    try:
        raise RuntimeError(f"upstream rejected api_key={probe}")
    except RuntimeError:
        logging.getLogger("tests.security.redaction.stack").exception("生成失败")

    logging_setup.shutdown_logging()
    text = _wait_for_log_text(log_dir, "生成失败")

    assert "Traceback" in text, f"异常栈本身仍要落盘（脱敏不等于丢栈）：{text}"
    assert probe not in text, f"traceback 里出现了凭据原值：{text}"


# ══════════════════════════════════════════════════════════════════
# 四、词表未覆盖的常见键名（现在红：缺口钉住）
# ══════════════════════════════════════════════════════════════════


@pytest.mark.xfail(
    strict=True,
    reason=(
        "词表 `\\b(api[_-]?key|token|secret)\\b` 不认 refresh_token（下划线前不构成词边界），"
        "也没有 password；`_SECRET_QUERY` 只在 `?`/`&` 之后生效。"
        "修法＝把常见 OAuth/账号字段并入词表；改完 XPASS，摘标记。"
    ),
)
def test_refresh_token与password_也脱敏(log_dir: Path) -> None:
    """`refresh_token=` 与 `password=` 是同等敏感的外部凭据形状，当前词表未覆盖，原值会落盘。"""
    logging_setup.configure_logging()
    logger = logging.getLogger("tests.security.redaction.extra")
    logger.warning("refresh_token=%s", "refresh-VALUE-111")
    logger.warning("password=%s", "password-VALUE-222")

    logging_setup.shutdown_logging()
    text = _read_log(log_dir)

    assert "refresh-VALUE-111" not in text, f"refresh_token 原值落进日志了：{text}"
    assert "password-VALUE-222" not in text, f"password 原值落进日志了：{text}"

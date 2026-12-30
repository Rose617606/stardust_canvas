r"""`assets` 路径改写的**写那一半**——`rewrite-vault-paths` 路由的开库点。

## 为什么这一件住在这里（而不是 `canvas/vault_archive.py`）

仓级结构闸（`tests/canvas/test_vault_store_handle_gate.py`，即「`sqlite3.connect`
只许出现在 `vault_store/` 与 `asset_center/`」那条）钉着：本文件住在**被豁免的包**
里 ⇒ 闸保持绿；服务层 `canvas/vault_archive.py` 只 import 调用。

同包有同样的形态：`recovery.py` 的 `_open_verification_connection`——那也是"另一个
库文件、短命连接、用完即关"（备份验证那一格）。本文件与它的差别只有一处：
它只读/归一，本文件要写两条 UPDATE。

## 与「不另开连接」那条约定的关系（落地调整）

早先的约定是"不另开连接 + 库路径由调用方给"。落地时调整为：**两条都保留、但把
开库点收进被豁免包**。本 docstring 只记结论：**导入流程要改的是暂存库（`<sourceDir>/.stardust/index.sqlite`，
非绑定库），而 `candidate_path` 没有"按 path 批量"的现成写口**——两条合起来，
只有"自己另开一条短命连接"能保住路由契约。
"""

from __future__ import annotations

import logging
import os
import sqlite3
from typing import Any, Final, Mapping, Sequence

from canvas import db_metrics

# JS 的 `undefined`：`const { from, to } = entry` 里"键不存在"的对应物（见 `_rename_pair`）。
_JS_UNDEFINED: Final = object()

# 两条 UPDATE 的列名与占位符即对外契约：改一处等于改路由语义。
_UPDATE_PATH_SQL: Final = "UPDATE assets SET path = ? WHERE path = ?"
_UPDATE_CANDIDATE_SQL: Final = "UPDATE assets SET candidate_path = ? WHERE candidate_path = ?"

# ★ A-7（审查后补）：短命连接的**显式**配置。
# 只补 `busy_timeout` 一条，值 5000 —— Python `sqlite3.connect` 默认 `timeout=5.0`
# 本就等效 5000ms，**值不改，只把"隐式"换"显式"**（仓规第 2 条：隐式＝没人知道）。
# 不补 WAL / foreign_keys：本连接动的是**导入流程的暂存库**（不是绑定工作区那条
# 索引），改它的 journal 模式会越过终审"防御性补 pragma 即可"的定案范围。
# 同类形态见同包 `recovery.py` 的 `_open_verification_connection`（同为短命连接）。
PRAGMA_STATEMENTS: Final = ("PRAGMA busy_timeout = 5000",)


def _open_connection(db_path: str) -> sqlite3.Connection:
    """短命连接的**唯一开库点**（A-7 收口在一处）：开连接 → 逐条设 `PRAGMA_STATEMENTS`。

    改坏了怎么红：绕过本函数自开连接 / 删掉 pragma 循环 → `tests/canvas/test_path_rewrite.py`
    前两条红。
    """
    connection = sqlite3.connect(db_path, isolation_level=None)
    for statement in PRAGMA_STATEMENTS:
        connection.execute(statement)
    return connection


def _rename_pair(entry: Any) -> tuple[Any, Any]:
    """JS `const { from, to } = entry` 的平移。

    - 对象 → 取两键（缺键按 `undefined` 处理）；
    - `null`/`undefined` → JS **当场抛**（解构 null），且它抛在**逐条 try 之外**
      ⇒ 整条路由 500；本文件同样处理（抛 `TypeError`；V8 的文案无法在 Python 侧重现，差异已记录）；
    - 其余原始值（数字/字符串/数组）→ JS 解构得到两个 `undefined` ⇒ 软跳。
    """
    if entry is None:
        raise TypeError("cannot destructure a null rename entry")
    if isinstance(entry, Mapping):
        return entry.get("from", _JS_UNDEFINED), entry.get("to", _JS_UNDEFINED)
    return _JS_UNDEFINED, _JS_UNDEFINED


def rewrite_asset_paths(
    db_path: str, renames: Sequence[Any], log: logging.Logger
) -> dict[str, int]:
    """两条 UPDATE 逐条跑：`path` 计命中数、`candidate_path` 同步跑但**不计数**；
    单条炸了 `warn` 后继续下一条（best-effort）。

    **前置条件**（由服务层 `canvas.vault_archive.rewrite_vault_paths` 把关）：`db_path`
    已是绝对路径、basename 是 `index.sqlite`、文件在盘上、`renames` 非空。

    ★ 为什么走"自己另开一条连接"：这一件改的是
    **暂存库**（导入流程里的那个 `index.sqlite`，不是绑定工作区那条索引），借用不到
    `VaultStore` 的连接；撤法见模块 docstring。连接**短命**：逐请求开、`finally` 关
    （开法收在 `_open_connection`：A-7 显式 pragma 唯一开库点）。
    """
    if not os.path.exists(db_path):
        # 防御性第二道（调用方已查过一次）：`sqlite3.connect` 会把**缺库当场建出来**
        # （`service.py` 启动闸那条教训）——绝不许在这里静默造出一个空库。
        return {"rewritten": 0}

    # `isolation_level=None` = **逐条自动提交**，对齐原驱动的默认自治模式：
    # 驱动没有显式事务，单条异常只软跳那一条、之前改过的已经生效；用 Python 默认的
    # 隐式事务 + close() 会把整批回滚（分叉）。
    connection = _open_connection(db_path)
    try:
        rewritten = 0
        for entry in renames:
            source, target = _rename_pair(entry)
            if (
                not isinstance(source, str)
                or not isinstance(target, str)
                or not source
                or not target
            ):
                continue  # 非字符串/空串软跳
            try:
                rewritten += connection.execute(
                    _UPDATE_PATH_SQL, (target, source)
                ).rowcount  # 原驱动的 `.changes` 语义——**只计 path 命中数**
                connection.execute(_UPDATE_CANDIDATE_SQL, (target, source))
            except sqlite3.Error as error:
                soft_total, busy_total = db_metrics.record_soft_failure(error)
                log.warning(
                    f'vault path rewrite skipped "{source}" -> "{target}": {error}'
                    f" (soft_failures={soft_total}, busy={busy_total})"
                )
        return {"rewritten": rewritten}
    finally:
        connection.close()


__all__ = ["rewrite_asset_paths"]

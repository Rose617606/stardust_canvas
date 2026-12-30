"""M1-b × M9 接线：`file_ops` 的写操作把**逆操作**压进 `operation_stack`。

## 栈的形状

四个压栈点各自的形状就是撤销契约（键名与方向）：

| 写操作 | 压栈形状 |
|---|---|
| `rename_op` | `{type:"rename", from:<改后>, to:<改前>}` |
| `move_op` | `{type:"move", from:<改后>, to:<改前>}`；多条包 `{type:"batch",ops:[…]}` |
| `delete_op` | `{type:"delete", uuid, originalPath}`；多条包 batch |
| `duplicate_op` | `{type:"duplicate", created:<副本绝对路径>}`（逐条压，不包 batch） |

**不压栈的三条**（`mkdir_op` / `copy_op` / `write_content_op`）——
本文件也钉住"契约之外不多压"。

## 这一层钉什么

1. **HTTP 走通**：删/改名/移动/复制之后按 `POST /api/operations/undo`，
   逆操作**真落盘**（文件回来、名字回来、副本消失）；
2. **栈的形状**：push 的键名与方向（`from` 是**改后**、`to` 是**改前**）；
3. **删除走缓冲支**：`trash_buffer` 与 `operation_stack` 都在 ⇒ 文件进
   `.stardust/trash`、**不清资产行**，不是旧的"清行 + 永久删"支；
4. **撤销消费一次后栈空** ⇒ 409 `{code:"UNDO_STACK_EMPTY"}`（2026-10-17 契约）。

⚠️ 测试面：本文件 + 直接相关件（不扩到全量）。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from canvas import undo
from canvas.undo import DELETE_UNDO_TTL_MS, OPERATIONS_UNDO_PATH
from server.app import create_app

DELETE_URL = "/api/files/delete"
RENAME_URL = "/api/files/rename"
MOVE_URL = "/api/files/move"
COPY_URL = "/api/files/copy"
DUPLICATE_URL = "/api/files/duplicate"
MKDIR_URL = "/api/files/mkdir"
CONTENT_URL = "/api/files/content"


@pytest.fixture(autouse=True)
def _reset_undo_singletons():
    """栈/队列/缓冲都是进程级单例——每个用例前后清干净（同 `tests/undo_test.py`）。"""
    undo.reset_for_tests()
    yield
    undo.reset_for_tests()


@pytest.fixture
def client(tmp_path: Path):
    app = create_app(tmp_path / "canvas.json")
    with TestClient(app) as test_client:
        yield test_client


def _workspace(client: TestClient) -> Path:
    return client.app.state.canvas_service.workspace_dir  # type: ignore[attr-defined]


def _seed(client: TestClient, name: str, content: bytes = b"x") -> Path:
    abs_path = _workspace(client) / name
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    abs_path.write_bytes(content)
    return abs_path


def _workspace_key(client: TestClient) -> str:
    """撤销栈的查表键＝服务给路由的那个工作区根（`routers/undo.py` 传 `workspace_dir`）。"""
    return str(_workspace(client))


# ════════════════════════════════════════════════════════════════════
# 1. 删除 → 撤销 → 文件回来（缓冲支）
# ════════════════════════════════════════════════════════════════════


def test_删文件后撤销_文件回来(client: TestClient) -> None:
    """缓冲支（`delete_op`）：`trash_buffer.buffer_delete` 把文件移进缓冲并返回 uuid，
    再把 `{type:"delete", uuid, originalPath}` 压栈；撤销时 `trash_buffer.restore`
    按 uuid 把文件放回原位。

    删除凭证与压栈是一体的：拿到 uuid 的那一刻，uuid 与原路径就必须一起进栈，
    否则文件在缓冲里却没有撤销入口。
    """
    original = _seed(client, "a.md", b"hello")

    response = client.post(DELETE_URL, json={"paths": ["a.md"]})
    assert response.status_code == 201, response.text
    assert response.json() == {"ok": True}
    assert not original.exists(), "缓冲支：原位置要空出来（文件在 .stardust/trash 里）"

    top = undo.operation_stack.peek(_workspace_key(client))
    assert top is not None, "删完栈里必须有一项——否则撤销恒 409"
    assert set(top) == {"type", "uuid", "originalPath"}
    assert top["type"] == "delete"
    assert Path(top["originalPath"]) == original
    entries = _workspace(client) / ".stardust" / "trash" / top["uuid"]
    assert (entries / "a.md").read_bytes() == b"hello", "文件必须真的在缓冲里"

    undo_response = client.post(OPERATIONS_UNDO_PATH)
    assert undo_response.status_code == 201, undo_response.text
    assert undo_response.json() == {"ok": True, "restored": [str(original)]}
    assert original.read_bytes() == b"hello", "撤销 = 字节一模一样地回来"
    assert undo.operation_stack.size(_workspace_key(client)) == 0


def test_删除窗口未到期前文件还在_ns缓冲里(client: TestClient) -> None:
    """`DELETE_UNDO_TTL_MS`（10 秒）窗口内**不许永久删**。

    这一条钉的是"缓冲支真的接了"：若退回永久删除支，文件在
    `.stardust/trash` 里找不到、`restore` 也回不来。
    """
    _seed(client, "keep.md", b"still-here")
    assert client.post(DELETE_URL, json={"paths": ["keep.md"]}).status_code == 201

    top = undo.operation_stack.peek(_workspace_key(client))
    assert top is not None
    entry_dir = _workspace(client) / ".stardust" / "trash" / top["uuid"]
    assert (entry_dir / "keep.md").read_bytes() == b"still-here"
    assert DELETE_UNDO_TTL_MS == 10_000
    # 定时器已排上（10 秒后才 promote）——测试里立刻撤掉，别让它跨用例放炮。
    undo.trash_buffer.pending.pop(top["uuid"]).handle.cancel()


# ════════════════════════════════════════════════════════════════════
# 2. 改名 / 移动 / 复制 → 撤销
# ════════════════════════════════════════════════════════════════════


def test_改名后撤销_名字回来(client: TestClient) -> None:
    """改名成功后压 `{type:"rename", from:<改后>, to:<改前>}`（`rename_op`）。

    ★ `from` 是**改完之后**的路径、`to` 是**改之前**的（撤销 = `execute_atomic`
    再把 `from → to` 改回去）。
    """
    old = _seed(client, "old.md", b"payload")
    new = _workspace(client) / "new.md"

    response = client.post(RENAME_URL, json={"path": "old.md", "new_name": "new.md"})
    assert response.status_code == 201, response.text
    assert new.read_bytes() == b"payload" and not old.exists()

    top = undo.operation_stack.peek(_workspace_key(client))
    assert top == {"type": "rename", "from": str(new), "to": str(old)}

    undo_response = client.post(OPERATIONS_UNDO_PATH)
    assert undo_response.status_code == 201, undo_response.text
    assert undo_response.json() == {"ok": True, "restored": [str(old)]}
    assert old.read_bytes() == b"payload"
    assert not new.exists()


def test_移动后撤销_搬回原位(client: TestClient) -> None:
    """`move_op`：单条压原子 op，多条包 batch。

    每个已完成项映射出一条逆操作 `{type:"move", from:<移后>, to:<移前>}`——
    `from` 是**搬后**、`to` 是**搬前**。
    """
    source = _seed(client, "a.md", b"move-me")
    destination_dir = _workspace(client) / "dest"
    destination_dir.mkdir()
    moved = destination_dir / "a.md"

    response = client.post(MOVE_URL, json={"paths": ["a.md"], "target": "dest"})
    assert response.status_code == 201, response.text
    assert moved.read_bytes() == b"move-me" and not source.exists()

    top = undo.operation_stack.peek(_workspace_key(client))
    assert top == {"type": "move", "from": str(moved), "to": str(source)}

    undo_response = client.post(OPERATIONS_UNDO_PATH)
    assert undo_response.status_code == 201, undo_response.text
    assert undo_response.json() == {"ok": True, "restored": [str(source)]}
    assert source.read_bytes() == b"move-me"
    assert not moved.exists()


def test_多文件移动压成batch_撤销全部搬回(client: TestClient) -> None:
    """多条时把原子 ops 包成 `{type:"batch", ops:[…]}`。"""
    first = _seed(client, "a.md", b"A")
    second = _seed(client, "b.md", b"B")
    destination_dir = _workspace(client) / "dest"
    destination_dir.mkdir()

    response = client.post(
        MOVE_URL, json={"paths": ["a.md", "b.md"], "target": "dest"}
    )
    assert response.status_code == 201, response.text

    top = undo.operation_stack.peek(_workspace_key(client))
    assert top is not None and top["type"] == "batch"
    assert top["ops"] == [
        {"type": "move", "from": str(destination_dir / "a.md"), "to": str(first)},
        {"type": "move", "from": str(destination_dir / "b.md"), "to": str(second)},
    ]

    undo_response = client.post(OPERATIONS_UNDO_PATH)
    assert undo_response.status_code == 201, undo_response.text
    assert undo_response.json()["ok"] is True
    assert first.read_bytes() == b"A" and second.read_bytes() == b"B"


def test_复制后撤销_副本消失(client: TestClient) -> None:
    """`duplicate_op`：逐条压 `{type:"duplicate", created}`，**不包 batch**。
    撤销 = 先摘资产行（失败只告警）、再删副本，源文件一个字节不动。
    """
    source = _seed(client, "a.md", b"src")

    response = client.post(DUPLICATE_URL, json={"paths": ["a.md"]})
    assert response.status_code == 201, response.text
    duplicated = response.json()["duplicated"]
    assert len(duplicated) == 1
    created = _workspace(client) / duplicated[0]["dst"]
    assert created.read_bytes() == b"src"

    top = undo.operation_stack.peek(_workspace_key(client))
    assert top == {"type": "duplicate", "created": str(created)}

    undo_response = client.post(OPERATIONS_UNDO_PATH)
    assert undo_response.status_code == 201, undo_response.text
    assert undo_response.json() == {"ok": True, "restored": [str(created)]}
    assert not created.exists(), "副本要没"
    assert source.read_bytes() == b"src", "源文件一个字节不许动"


def test_多文件复制逐条压栈_撤销按逆序删干净(client: TestClient) -> None:
    """复制在**循环体内**逐条 push——两条复制品就是两个独立栈项
    （后进先出，先撤后复制的那条）。
    """
    _seed(client, "a.md", b"A")
    _seed(client, "b.md", b"B")

    response = client.post(DUPLICATE_URL, json={"paths": ["a.md", "b.md"]})
    assert response.status_code == 201, response.text
    assert undo.operation_stack.size(_workspace_key(client)) == 2

    first_undo = client.post(OPERATIONS_UNDO_PATH)
    second_undo = client.post(OPERATIONS_UNDO_PATH)
    assert first_undo.json()["ok"] is True and second_undo.json()["ok"] is True
    assert not (_workspace(client) / "a_copy.md").exists()
    assert not (_workspace(client) / "b_copy.md").exists()


# ════════════════════════════════════════════════════════════════════
# 3. 不压栈的三条：我们也不许多压
# ════════════════════════════════════════════════════════════════════


def test_复制目录与写内容都不压栈(client: TestClient) -> None:
    """`mkdir_op` / `copy_op` / `write_content_op` 三处都不压栈。

    判据：三步各自走完，栈深仍是 0——多压一条，用户 Ctrl+Z 就会撞上一个
    `execute_atomic` 不认识的原子类型（→ 收成 `failed` 的撤销失败项）。
    """
    _seed(client, "a.md", b"A")
    destination_dir = _workspace(client) / "dest"
    destination_dir.mkdir()

    assert client.post(COPY_URL, json={"paths": ["a.md"], "target": "dest"}).status_code == 201
    assert undo.operation_stack.size(_workspace_key(client)) == 0, "copy 不压栈"

    assert client.post(MKDIR_URL, json={"path": "newdir"}).status_code == 201
    assert undo.operation_stack.size(_workspace_key(client)) == 0, "mkdir 不压栈"

    assert (
        client.put(CONTENT_URL, json={"path": "note.md", "content": "x"}).status_code
        == 200
    )
    assert undo.operation_stack.size(_workspace_key(client)) == 0, "writeContent 不压栈"


# ════════════════════════════════════════════════════════════════════
# 4. 撤销消费后栈空 → 409
# ════════════════════════════════════════════════════════════════════


def test_撤销一次后栈空再撤_409(client: TestClient) -> None:
    """`Undo.undo`：栈空 → HTTP 层（2026-10-17 契约）翻成
    **409 + `{code,message}`**。"""
    _seed(client, "a.md")
    assert client.post(DELETE_URL, json={"paths": ["a.md"]}).status_code == 201
    assert client.post(OPERATIONS_UNDO_PATH).status_code == 201

    second = client.post(OPERATIONS_UNDO_PATH)
    assert second.status_code == 409, second.text
    assert second.json() == {
        "code": "UNDO_STACK_EMPTY",
        "message": "Undo stack is empty",
    }

"""agent 项目 ZIP 归档导出与导入：确认写、真实回执与输入校验。"""

from __future__ import annotations

from typing import Any

import pytest


class _FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None, str | None]] = []

    async def export_project_archive(self, dest_path: str | None = None) -> dict[str, Any]:
        self.calls.append(("export", dest_path, None))
        return {"filePath": dest_path or "D:/backups/project.zip", "size": 1024}

    async def import_project_archive(
        self, zip_path: str, dest_dir: str | None = None
    ) -> dict[str, Any]:
        self.calls.append(("import", zip_path, dest_dir))
        return {"targetDir": dest_dir or "D:/projects/imported"}


async def test项目归档导出支持自定义目的地() -> None:
    from mcp_server.tools.project_archive import project_archive

    client = _FakeClient()
    result = await project_archive(  # type: ignore[arg-type]
        client, {"action": "export", "destPath": "D:/backups/project.zip"}
    )

    assert result.is_error is not True
    assert result.structured_content["receipt"]["filePath"] == "D:/backups/project.zip"
    assert client.calls == [("export", "D:/backups/project.zip", None)]


async def test项目归档导出缺省由服务端命名() -> None:
    from mcp_server.tools.project_archive import project_archive

    client = _FakeClient()
    result = await project_archive(client, {"action": "export"})  # type: ignore[arg-type]

    assert result.is_error is not True
    assert client.calls == [("export", None, None)]


async def test项目归档导入不自动切换项目() -> None:
    from mcp_server.tools.project_archive import project_archive

    client = _FakeClient()
    result = await project_archive(  # type: ignore[arg-type]
        client,
        {"action": "import", "zipPath": "D:/backups/project.zip", "destDir": "D:/projects/imported"},
    )

    assert result.is_error is not True
    assert result.structured_content["receipt"]["targetDir"] == "D:/projects/imported"
    assert "switch" not in result.structured_content
    assert client.calls == [("import", "D:/backups/project.zip", "D:/projects/imported")]


@pytest.mark.parametrize(
    "arguments",
    [
        {"action": "import"},
        {"action": "import", "zipPath": "  "},
        {"action": "export", "destPath": "  "},
        {"action": "delete"},
    ],
)
async def test项目归档非法输入本地拒绝(arguments: dict[str, Any]) -> None:
    from mcp_server.tools.project_archive import project_archive

    client = _FakeClient()
    result = await project_archive(client, arguments)  # type: ignore[arg-type]

    assert result.is_error is True
    assert client.calls == []


__all__: list[str] = []

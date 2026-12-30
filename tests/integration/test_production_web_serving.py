"""★ T-12 集成用例：生产构建态的后端同源伺服（方案 C 的效果裁判）。

## 判据（部署接驳三件，全走真 HTTP）

1. **静态伺服**：`STARDUST_WEB_DIST_DIR` 指到构建产物 → `GET /` 回 index.html
   （真 HTML、含 SPA 挂载点）；
2. **静态资源**：index.html 里引用的 `/assets/*.js` 真能取到（200 + JS MIME）；
3. **同源 API**：`GET /canvas-api/api/canvas` 经前缀剥离命中真 API（200 +
   画布 JSON）——这就是前端 base（`GATEWAY_PROXY_PATH`）在生产态的走法。

## 构建新鲜度

dist 由本文件自建（module 级 fixture）：`dist/index.html` 比 `web/src` 及
配置文件旧时重跑 `npm run build`——防「拿旧构建产物测新代码」的假绿。
（首次运行 ~10-60s；构建产物 gitignore，不入库。）
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
DIST_DIR = WEB_DIR / "dist"


def _newest_source_mtime() -> float:
    candidates = [
        WEB_DIR / "index.html",
        WEB_DIR / "vite.config.ts",
        WEB_DIR / "package.json",
        WEB_DIR / "tsconfig.json",
    ]
    candidates.extend(p for p in (WEB_DIR / "src").rglob("*") if p.is_file())
    return max(p.stat().st_mtime for p in candidates if p.exists())


@pytest.fixture(scope="module")
def built_dist() -> Path:
    index = DIST_DIR / "index.html"
    if not index.exists() or index.stat().st_mtime < _newest_source_mtime():
        completed = subprocess.run(
            "npm run build",
            cwd=str(WEB_DIR),
            capture_output=True,
            text=True,
            timeout=600,
            shell=True,  # Windows 下 npm 是 .cmd，需要 cmd.exe 承载
        )
        assert completed.returncode == 0, (
            f"npm run build 失败（returncode={completed.returncode}）：\n"
            f"{completed.stdout[-2000:]}\n{completed.stderr[-2000:]}"
        )
    assert (DIST_DIR / "index.html").exists(), "构建后 dist/index.html 仍不存在"
    return DIST_DIR


def test_生产构建态_同源伺服全链(
    server_factory, built_dist: Path, tmp_path: Path
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    server = server_factory(workspace, extra_env={"STARDUST_WEB_DIST_DIR": str(built_dist)})

    with server.client() as client:
        # ① 根路径 = 前端入口
        root = client.get("/")
        assert root.status_code == 200, f"{root.status_code}: {root.text[:200]}"
        assert "text/html" in root.headers.get("content-type", ""), root.headers
        assert 'id="root"' in root.text, "index.html 的 SPA 挂载点不在"
        assert "Stardust" in root.text, "页面标题不对"

        # ② 静态资源真字节可达（从 index.html 里抓真实引用，不猜文件名）
        asset_match = re.search(r'src="(/assets/[^"]+\.js)"', root.text)
        assert asset_match is not None, f"index.html 里没有 /assets/*.js 引用：{root.text[:400]}"
        asset = client.get(asset_match.group(1))
        assert asset.status_code == 200, f"静态资源取不到：{asset_match.group(1)}"
        assert "javascript" in asset.headers.get("content-type", ""), asset.headers

        # ③ 同源 API：/canvas-api 前缀剥离后命中真路由
        api = client.get("/canvas-api/api/canvas")
        assert api.status_code == 200, f"{api.status_code}: {api.text[:200]}"
        body = api.json()
        assert isinstance(body, dict) and "nodes" in body, body

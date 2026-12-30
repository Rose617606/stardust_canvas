# Stardust Canvas

<p align="center">
  <a href="README.md">English</a> | <strong>简体中文</strong>
</p>

Stardust Canvas 是一个本地优先的 AI 图像／视频创作画布：画布节点、素材库、ComfyUI 工作流、生成队列、媒体编辑与 MCP 工具面在同一套工作区里协作。后端是 Python（FastAPI），前端是 React + Vite，桌面外壳基于 Electron。

> 当前版本 `v0.4.0`（开发演进中），接口与数据布局仍可能调整。本文仅描述仓库中已实现的能力与模块。

## 核心能力

- **空间画布**：基于 `@xyflow/react` v12，支持节点增删改、分组、连线、Markdown 文本（CodeMirror 6）／表格节点、撤销与回收站。
- **本地 + 云端混合生成**：内置 16 套 ComfyUI 本地工作流（生图、多图编辑、重绘/擦除/扩图、抠图、文生/图生视频、口型同步、超分）与可选云端多模态网关，支持参数 schema 校验、任务账本与异常恢复。
- **本地优先素材与存储**：工作区 `.stardust/` 统一管理 SQLite 索引、缩略图、LUT、zstd 文本版本、媒体元信息与跨工作区引用物化。
- **工程与交付**：工作流库与清单自检、项目归档（导出／导入）、诊断包、幂等任务提交与 Electron 桌面加密凭据保险箱。
- **AI Agent 自动化**：`src/mcp_server/` 提供 **36 个**结构化 MCP 工具（`stdio`），覆盖画布读写、工作流预检、生成调度与资产谱系。

## 目录结构

```text
src/
  canvas/            画布、资产、SQLite 存储、归档、媒体处理
  server/            FastAPI 应用、53 组路由、SSE 流、启动与诊断
  engines/           ComfyUI／生成／队列引擎与任务账本
  mcp_server/        MCP 服务器与 36 个结构化工具
web/                 React 19 + TypeScript + Vite 前端、Vitest 与 Playwright E2E
desktop/             Electron 桌面外壳、后端进程管理与系统加密凭据保险箱
comfyui-workflows/   16 套本地 ComfyUI 工作流 JSON 与 manifest 声明
bundled-skills/      内置技能包（comfyui-local / subtitle-timing / video-ffmpeg）
tests/               Python 测试（单元／契约／接缝／集成）
packaging/           本地打包与发布辅助脚本
scripts/             自动化合规门禁扫描脚本
```

## 快速开发

要求 Python 3.12+、Node.js 20+（前端依赖见 `web/package.json`）。

```bash
python -m venv .venv
# Windows: .venv\Scripts\python -m pip install -e ".[dev,mcp]"
# POSIX:   .venv/bin/python -m pip install -e ".[dev,mcp]"
```

启动后端（工作区目录由调用方显式传入）：

```bash
# Windows
set PYTHONPATH=src
.venv\Scripts\python -c "from pathlib import Path; from server.entry import main; main(Path(r'<工作区>/canvas.json'))"

# POSIX
PYTHONPATH=src .venv/bin/python -c "from pathlib import Path; from server.entry import main; main(Path('<工作区>/canvas.json'))"
```

启动前端开发服务器：

```bash
cd web
npm ci
npm run dev
```

## 测试与门禁

```bash
# Python 测试（Windows 示例；POSIX 换 .venv/bin/python）
set PYTHONPATH=src
.venv\Scripts\python -m pytest tests -q

# 前端类型检查、构建与单测
cd web
npm run build
npm test

# 桌面端单测
cd desktop
npm test

# 合规门禁扫描
python scripts/compliance_scan.py . --summary
```

Playwright E2E 位于 `web/e2e/`，需真实浏览器与服务栈；部分用例依赖本地 ComfyUI 或云端凭据，按环境变量开关控制。

## 工作区

工作区使用 `.stardust/` 保存索引、缓存、文本版本、物化引用等内部数据，无需外部数据库即可独立迁移与归档。

## 许可证

本项目以 Apache License 2.0（SPDX：`Apache-2.0`）发布，全文见根目录 [LICENSE](LICENSE)；版权声明见 [NOTICE](NOTICE)，第三方组件许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 第三方服务声明

Stardust Canvas 与 MiniMax 非隶属、无合作关系，非 MiniMax 官方产品，亦未获其背书。若使用 MiniMax 公开云 API（`https://api.minimax.cn/v1/*`），该服务由独立第三方提供，使用须遵守其自身服务条款与隐私政策。

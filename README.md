# Stardust Canvas

<p align="center">
  <strong>Local-first, node-based AI image, video &amp; audio production canvas with ComfyUI orchestration, cloud multimodal routing, Electron desktop shell, and a 36-tool MCP Server.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache--2.0-blue.svg" alt="License: Apache-2.0" /></a>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black" alt="React 19" />
  <img src="https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white" alt="TypeScript 5" />
  <img src="https://img.shields.io/badge/Electron-Desktop-47848F?logo=electron&logoColor=white" alt="Electron" />
  <img src="https://img.shields.io/badge/MCP-36%20Tools-6B4FBB" alt="MCP 36 Tools" />
</p>

<p align="center">
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

---

## Overview

**Stardust Canvas** is a full-stack, local-first AI creative workbench designed for end-to-end image, video, and audio production. Instead of scattering prompts, generated clips, ComfyUI graphs, and asset files across browser tabs and folders, it unifies them into a single spatial node canvas backed by deterministic local storage (`.stardust/`), durable job ledgers, and an agent-accessible **Model Context Protocol (MCP)** interface.

> **Version:** `v0.4.0` (active development). Everything documented below reflects implemented modules and tests present in this repository.

---

## Architecture

```mermaid
flowchart TB
    subgraph Desktop["Desktop / Web Client"]
        UI["React 19 + TypeScript + Vite 7<br/>@xyflow/react v12 Canvas · Radix UI · CodeMirror 6"]
        Shell["Electron Desktop Shell<br/>Process Lifecycle · OS SafeStorage Vault · Velopack"]
        Shell --- UI
    end

    subgraph Backend["Local FastAPI Backend (Python 3.12+ · 53 Routers)"]
        API["REST & SSE Gateway<br/>Idempotent Submissions · Diagnostics · Archives"]
        Canvas["Canvas & Asset Engine<br/>SQLite Migrations · Watchdog Sync · Versioned Text (zstd)"]
        Queue["Generation Queue & Ledger<br/>Crash Recovery · Retry · Placeholder Lifecycle"]
        API --> Canvas
        API --> Queue
    end

    subgraph Execution["Local & Cloud Execution"]
        Comfy["Local ComfyUI Engine<br/>16 Manifest-Driven Workflows (Image · Video · Upscale)"]
        Media["FFmpeg & Pillow / HEIF<br/>Thumbnails · LUTs · Masking · Local Media Ops"]
        Cloud["Cloud Multimodal Providers<br/>Optional Image / Video / TTS / ASR Gateways"]
        Queue --> Comfy
        Queue --> Media
        Queue --> Cloud
    end

    subgraph Agents["AI Agent Automation"]
        MCP["MCP Server (stdio · mcp >= 2.3.0)<br/>36 Structured Tools for Canvas, Assets & Generation"]
    end

    UI <-->|HTTP / SSE| API
    MCP <-->|Workspace & API| Canvas
    MCP <-->|Preflight & Run| Queue
```

---

## Key Capabilities

### 1. Spatial Node Canvas & Rich Editing
- Interactive graph workspace powered by **`@xyflow/react` v12** supporting media cards, text/Markdown notes (**CodeMirror 6**), structured tables, node grouping, edge connections, undo/redo history, and soft-delete trash recovery.
- Optimistic placeholder lifecycle for async generation jobs, visual lineage tracking, and non-destructive project archiving (export/import `.zip` bundles).

### 2. Hybrid Local ComfyUI + Cloud Multimodal Generation
- **16 manifest-driven ComfyUI workflows** (`comfyui-workflows/`) with schema-validated parameters, preflight model checks, and shared model directory management:
  - **Image Generation & Editing:** Text-to-Image (`flux3_klein_t2i`), Multi-image Edit (`qwen_image_edit`), Layered Decomposition (`qwen_image_layered`), Redraw, Erase, Outpaint/Inpaint (`flux3_klein_*`, `iopaint_erase`, `sdxl_inpaint_outpaint`), and Background Removal (`birefnet_remove_bg`).
  - **Video & Audio:** Text-to-Video (`h3_t2v`), Reference-to-Video (`h3_r2v`), Lip-Sync (`h3_lipsync`), plus local/cloud TTS & ASR routing.
  - **Enhancement:** Super-Resolution & Video Upscaling (`realesrgan_enhance`, `flashvsr_upscale`).
- Durable task ledger with idempotent request keys, queue recovery across restarts, and structured error diagnostics.

### 3. Local-First Asset & Workspace Engine
- Self-contained `.stardust/` workspace directory storing SQLite-migrated indexes, thumbnails, LUTs, zstd-compressed text revisions, and materialized cross-workspace references.
- Real-time filesystem observation (`watchdog`) plus local HEIC/SVG/FFmpeg media inspection and editing.

### 4. Agent-Ready MCP Server (36 Tools)
- Standalone `stdio` **Model Context Protocol** server (`src/mcp_server/`, built on `mcp>=2.3.0`) exposing **36 schema-validated tools** for AI agents:
  - Canvas graph inspection, node/group creation & mutation, and execution snapshots
  - Workflow preflight validation, model pack/directory discovery, and media generation triggers
  - Asset import, edit history, lineage tracing, and bundled agent skills (`bundled-skills/`: `comfyui-local`, `subtitle-timing`, `video-ffmpeg`)

### 5. Desktop Shell & Security Engineering
- **Electron** wrapper (`desktop/`) managing the local Python backend port/lifecycle, single-instance locking, and OS-native encrypted credential storage (`safeStorage` via Windows DPAPI / macOS Keychain / Linux libsecret — never falling back to plaintext disk storage).

---

## Tech Stack & Codebase Scale

| Layer | Technologies | Verified Scope in Repo |
|---|---|---|
| **Backend API & Engines** | Python 3.12+, FastAPI, Uvicorn, Pydantic v2, httpx, SQLite, Watchdog, Pillow / pillow-heif, zstd | **299** Python modules · **53** FastAPI routers |
| **Frontend Workspace** | React 19, TypeScript 5, Vite 7, `@xyflow/react` v12, Tailwind CSS v4, Radix UI, CodeMirror 6, Lucide | **332** TypeScript/TSX modules |
| **Desktop Shell** | Electron, Node.js, Velopack, OS `safeStorage` | Main/preload IPC, credential vault, lifecycle tests |
| **Agent / MCP Surface** | `mcp>=2.3.0` (`stdio` transport), YAML skill packs | **36** MCP tools · **3** bundled skill packs |
| **Local AI Workflows** | ComfyUI JSON graphs + declarative `.manifest.json` specs | **16** curated image/video/upscale workflows |
| **Quality & Testing** | pytest, pytest-asyncio, Vitest, Testing Library, Playwright, axe-core, `node --test` | **500** Python test files · **434** frontend test/spec files |

---

## Repository Structure

```text
stardust-canvas/
├── src/
│   ├── canvas/              # Canvas state, SQLite store, asset center, archives, media ops
│   ├── server/              # FastAPI app, 53 routers, SSE streams, diagnostics, startup
│   ├── engines/             # ComfyUI client, hybrid generation queue, task ledger & recovery
│   └── mcp_server/          # MCP stdio server, schemas, descriptions & 36 agent tools
├── web/                     # React 19 + TypeScript + Vite frontend & Playwright E2E suite
├── desktop/                 # Electron shell, backend supervisor & encrypted credential vault
├── comfyui-workflows/       # 16 local ComfyUI workflow graphs + manifest definitions
├── bundled-skills/          # Reusable agent skill packs (ComfyUI, FFmpeg, subtitles)
├── opencode/                # Local coding/creative agent bridge configuration
├── packaging/               # Local desktop & backend build/verification scripts
├── scripts/                 # Automated repository compliance gate (CI-enforced)
└── tests/                   # Python unit, contract, seam & integration test suites
```

---

## Quick Start

### Prerequisites
- **Python 3.12+**
- **Node.js 20+** and **npm**
- *(Optional)* Local **ComfyUI** server for local GPU workflows, or cloud API credentials configured in the app / `.env`

### 1. Backend Setup

```bash
python -m venv .venv

# Windows
.venv\Scripts\python -m pip install -e ".[dev,mcp]"

# macOS / Linux
.venv/bin/python -m pip install -e ".[dev,mcp]"
```

Launch the local FastAPI backend pointing to any workspace directory:

```bash
# Windows (cmd)
set PYTHONPATH=src
.venv\Scripts\python -c "from pathlib import Path; from server.entry import main; main(Path(r'<workspace-dir>/canvas.json'))"

# macOS / Linux
PYTHONPATH=src .venv/bin/python -c "from pathlib import Path; from server.entry import main; main(Path('<workspace-dir>/canvas.json'))"
```

### 2. Frontend Development Server

```bash
cd web
npm ci
npm run dev
```

### 3. Electron Desktop Shell (Optional)

```bash
cd desktop
npm ci
npm run start:dev
```

---

## Running Tests & Quality Gates

```bash
# Backend test suite (Python)
# Windows: set PYTHONPATH=src && .venv\Scripts\python -m pytest tests -q
PYTHONPATH=src .venv/bin/python -m pytest tests -q

# Frontend type-check, production build & unit tests
cd web
npm run build
npm test

# Electron main-process unit tests
cd desktop
npm test

# Repository compliance gate (also enforced in GitHub Actions)
python scripts/compliance_scan.py . --summary
```

Playwright E2E tests live under `web/e2e/` and are configured via `web/playwright.config.ts` (note: workflows requiring a live GPU/ComfyUI instance or third-party cloud keys are gated behind environment flags).

---

## Workspace Storage

Each workspace stores its internal metadata, SQLite indexes, thumbnail caches, zstd text versions, and materialized references under `.stardust/`. No external database server is required—copying or archiving the workspace folder keeps the project self-contained.

---

## License

Licensed under the **Apache License 2.0** (`Apache-2.0`). See [LICENSE](LICENSE), [NOTICE](NOTICE), and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full details.

## Third-Party Services Disclaimer

Stardust Canvas is an independent open-source project and is not affiliated with, sponsored by, or endorsed by MiniMax or ComfyUI. If you choose to enable optional third-party cloud APIs (such as MiniMax public cloud endpoints at `https://api.minimax.cn/v1/*`), those services are provided by their respective operators and governed by their own terms of service and privacy policies.

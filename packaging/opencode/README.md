# packaging/opencode —— 随箱脑（opencode）二进制源目录

本目录是 `build_desktop.ps1` 的第 ⑧ 步源目录：组装时把
`opencode.exe`、`rg.exe`、`NOTICE.txt` 拷到 `<resources>\opencode\`，
桌面壳从那里 spawn `opencode.exe serve`（见 `desktop/backend.js` 的
`resolveOpenCodeBinaryCandidates` / `OpenCodeProcess`）。

产品 agent 配置 `assistant.json` **不在本目录**（它随源码走，入库在
`opencode\assistant.json`），组装时同样拷到
`<resources>\opencode\assistant.json`，由 `desktop/main.js` 以
`OPENCODE_CONFIG` 指向它（P-226：default_agent / system prompt / 工具边界）。

## 二进制不入 git

`opencode.exe`（约 170 MB）与 `rg.exe` 体积大、可重建，**不入库**：
`packaging/.gitignore` 的 `opencode/*.exe` 已忽略它们。本目录里入库的只有
`README.md` 与 `NOTICE.txt`。

## 二进制来源与版本

| 文件 | 来源 | 大小（字节） | SHA256 |
|---|---|---|---|
| `opencode.exe` | https://github.com/anomalyco/opencode/releases/tag/v1.18.18 | 178,724,232 | `447b37e87ed9312295e5f979e502409810723a909c7b92e30957d91fec880710` |
| `rg.exe` | https://github.com/BurntSushi/ripgrep/releases/tag/15.1.0 | 4,276,672 | `dbed366a88d862c6c7462ea98c116e299b3bde1a81b2d73e53309d61a85f07a7` |

版本（运行二进制读出）：

- `opencode.exe --version` → `1.18.18`
- `rg.exe --version` → `ripgrep 15.1.0 (rev af60c2de9d)`，`features:+pcre2`

许可证：opencode 为 MIT（Copyright (c) 2025 opencode）；ripgrep 为
MIT / Unlicense 双许可（Copyright (c) 2015 Andrew Gallant）。两份全文都在
`NOTICE.txt`。`NOTICE.txt` 会随包拷进 `<resources>\opencode\`。

## 换版本时怎么更新

1. 从上述官方发行物（opencode 与 ripgrep 的 GitHub Releases）下载目标版本的 `opencode.exe` 与配套 `rg.exe`，拷入本目录；
2. 运行 `opencode.exe --version`、`rg.exe --version` 更新上表；
3. 用 `sha256sum opencode.exe rg.exe` 更新上表校验值；
4. 若 upstream LICENSE 有变化，同步更新 `NOTICE.txt`；
5. 跑一次 `packaging\build_desktop.ps1`（第 ⑧ 步会做字节数一致性检查）与
   `packaging\verify_desktop_layout.ps1`（断言 exe / rg / NOTICE 都在）。

## 打包侧落点

- 源（二进制）：`packaging\opencode\`
- 源（产品 agent 配置）：`opencode\assistant.json`
- 目标：`<resources>\opencode\`（`desktop/backend.js` 的 `PACKAGED_OPENCODE_DIR_NAME` 同值）
- 布局断言：`verify_desktop_layout.ps1` 检查 `opencode.exe`（≥1 MB，与运行时
  `OPENCODE_MIN_BINARY_BYTES` 同阈值）、`rg.exe`、`NOTICE.txt`，以及
  `assistant.json`（JSON 可解析 + 关键键：default_agent=media-agent、
  build/plan/explore/general 禁用、`tools["*"]=false`）。

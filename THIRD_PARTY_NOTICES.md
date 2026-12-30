# 第三方组件许可声明

Stardust Canvas 以 Apache License 2.0 发布，全文见根目录 `LICENSE`；版权声明见根目录 `NOTICE`。本文件列出本仓依赖、随包或调用的第三方组件及其许可信息。

## 组件清单

| 组件 | 许可证 | 版权／来源备注 |
|---|---|---|
| React | MIT | 19.3.0；版权 Meta Platforms, Inc. and affiliates |
| @xyflow/react | MIT | 12.11.6 |
| Radix UI | MIT | `radix-ui` 1.7.0、`@radix-ui/react-slot` 1.4.0 |
| shadcn/ui | MIT | 组件以源码形式复制进本仓使用（非运行时包）；其配套依赖 class-variance-authority 为 Apache-2.0，tailwind-merge 为 MIT |
| CodeMirror | MIT | `@codemirror/view` 6.43.12、`@codemirror/state` 6.7.5 |
| Lucide | ISC | `lucide-react` 1.52.0；版权 Lucide Contributors |
| Tailwind CSS | MIT | 4.3.3 |
| FastAPI | MIT | 0.157.0 |
| Pydantic | MIT | 2.14.1 |
| Watchdog | Apache-2.0 | 6.0.0；Apache-2.0 全文见根目录 `LICENSE` |
| Pillow | MIT-CMU（Pillow 文档亦称 HPND） | 13.0.0；本地元数据 License-Expression: MIT-CMU；HPND 指 Historical Permission Notice and Disclaimer |
| ComfyUI | GPL-3.0 | 据官方仓库声明；本仓源码树不含其代码，打包时由构建脚本把构建方提供的 ComfyUI 目录入包，随包分发须满足 GPL-3.0（含相应源码的获取方式）。项目：https://github.com/comfyanonymous/ComfyUI |
| FFmpeg | LGPL-2.1-or-later 或 GPL（由构建变体决定） | 据官方声明；Windows 二进制不入库，由 `packaging/fetch_ffmpeg.ps1` 获取并校验。LGPL 变体按 LGPL-2.1-or-later、GPL 变体按 GPL-2.0-or-later 分发；说明：https://ffmpeg.org/legal.html 。随包采用哪个变体必须与本行及该脚本头注一致 |
| opencode | MIT（内含 Bun 运行时，MIT） | 1.18.18；Copyright (c) 2025 opencode；随包说明与许可全文见 `packaging/opencode/NOTICE.txt` |
| ripgrep | MIT 或 Unlicense（双许可，任选其一） | 15.1.0（rev af60c2de9d）；Copyright (c) 2015 Andrew Gallant |
| yt-dlp | Unlicense | 据官方仓库声明；本仓不内嵌其代码，运行时以外部工具方式调用。项目：https://github.com/yt-dlp/yt-dlp |

版本与许可字段的本地核验方式：前端侧读 `web/node_modules/<包>/package.json` 的 `license` 字段；Python 侧读 `.venv312/Lib/site-packages/<包>-*.dist-info/METADATA` 的许可相关字段（License-Expression 等）。未做本地核验的行已按「据官方仓库声明」标注，且不写死版本号。

## 许可证家族的一次性说明

### MIT / ISC / BSD 型许可

上表标记为 MIT、ISC 或 MIT-CMU（HPND）的组件，均允许在保留版权声明与许可声明的前提下使用、复制、修改、合并、发布、再分发、再许可及销售其副本，并按「按现状（AS IS）」提供、不附带任何明示或默示担保。各组件具体版权行见其发行物与其许可证文件；分发本仓及其衍生物时须随附相应声明。

### Apache License 2.0

本仓与 Watchdog 均以 Apache License 2.0 发布，全文见根目录 `LICENSE`。

### GPL / LGPL 组件（ComfyUI、FFmpeg）

- ComfyUI：GPL-3.0，许可证全文 https://www.gnu.org/licenses/gpl-3.0.txt 。
- FFmpeg 项目默认以 LGPL-2.1-or-later 许可；包含 GPL 组件的构建（如启用 `--enable-gpl`）整体按 GPL-2.0-or-later 分发。对应全文：
  - LGPL-2.1：https://www.gnu.org/licenses/old-licenses/lgpl-2.1.txt
  - GPL-2.0：https://www.gnu.org/licenses/old-licenses/gpl-2.0.txt
- 上述组件均以独立进程方式运行；本仓按其各自许可要求提供获取方式（见上表来源列与该组件项目主页）。

### The Unlicense

yt-dlp 以 The Unlicense 发布（ripgrep 亦为 MIT 或 Unlicense 双许可之一）。The Unlicense 将作品贡献至公有领域，全文见 https://unlicense.org/ 。

## 随包二进制（ffmpeg / opencode / rg）的获取与许可

- opencode（含 Bun）与 ripgrep：获取地址、版本、校验值与许可全文见 `packaging/opencode/README.md` 与 `packaging/opencode/NOTICE.txt`。
- FFmpeg：Windows 二进制不随本仓源码分发，由 `packaging/fetch_ffmpeg.ps1` 从指定构建方下载并按 SHA256 校验；构建变体与许可说明见该脚本头注。

---

若某组件的许可证在其新版本中发生变化，以该组件发行物附带的许可证为准，并同步更新本文件。

import { fileURLToPath } from "node:url";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// 画布网关（仓库根的 Python 服务）的地址。默认 127.0.0.1:8001 ——
// 与画布内核启动说明的示例启动命令一致。
// Why 走 dev 代理而不是直连：Python 网关没有 CORS 配置（边界：后端零改动），
// 同源代理让浏览器侧完全绕开跨域。
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const gatewayUrl = env.CANVAS_GATEWAY_URL ?? "http://127.0.0.1:8001";
  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        "@": fileURLToPath(new URL("./src", import.meta.url)),
      },
    },
    server: {
      proxy: {
        // ★★ 链 1b「甲」（2026-10-17 **实测补的一格**）：`/ws` 也要代理。
        // 只给 `/canvas-api` 开 `ws: true` **不够**——页面算出来的 socket 地址是
        // **同源根路径** `/ws`（`web/src/canvas/canvasSocket.ts` 的 `resolveCanvasSocketUrl`：
        // 相对基址 ⇒ 页面自己的 host ＋ `/ws`，那一格是为**生产**定的——生产由网关自己
        // 伺服 dist（`entry.install_web_serving`），`/ws` 就在网关根上；且那条前缀剥离
        // 中间件是 `@app.middleware("http")`，**只作用于 http 作用域**，websocket 升级
        // **不经过它** ⇒ 生产只能打 `/ws`，不能打 `/canvas-api/ws`）。
        // ⇒ dev 侧必须把**裸 `/ws`** 也转给网关，否则页面连的是 vite 自己的根路径、
        //   升级请求落空。**2026-10-17 实测**（未加本条时）：页面 `ws://localhost:8863/ws`
        //   readyState **3（CLOSED）**、随即按 2s 退避重试（0＝CONNECTING）——静默失效。
        // `^/ws` 是**正则**形态（vite 的代理键以 `^` 开头即当正则），免得 `/wsfoo` 之类
        // 未来路由被这段前缀吃掉。
        "^/ws": {
          target: gatewayUrl,
          changeOrigin: true,
          ws: true,
        },
        "/canvas-api": {
          target: gatewayUrl,
          changeOrigin: true,
          // ★ 链 1b「甲」（2026-10-17，e1 放行）：**必须开 `ws: true`**，否则这条代理只转 HTTP、
          // 不转升级请求 ⇒ 页面的 `/ws`（画布「服务端变了」那条广播）在 dev 下**静默连不上**
          // （页面照用、只是永远收不到帧，2s 退避重试）——在 dev 验收时会误判成"功能坏了"。
          // 生产那条路不经过这里（网关自己伺服 dist：`entry.install_web_serving`，同源）。
          // 判据＝dev 下网关日志出现 `WebSocket /ws [accepted]` 与 `[ws] Client connected`。
          ws: true,
          rewrite: (path) => path.replace(/^\/canvas-api/, ""),
        },
      },
    },
    // ★ D-2（2026-10-08 前端审查）：mediaUrl.ts 的注释一直承诺 preview 也
    // 有代理——这里兑现（vite preview 用同一份转发规则，测生产构建的接驳）。
    // 生产同源方案（后端伺服 dist + /canvas-api 前缀剥离）落地后，本代理只在
    // dev/preview 工具链里活。
    preview: {
      proxy: {
        // ★ 与 `server` **同形**（两处都要有；独立复核对照 2026-10-17 逮到过"只给 server 加了"
        // 那一版）：preview 也走同一份转发规则，两处不同形的话"dev 行、preview 不行"
        // 会变成一个新的坑——`vite preview` 冒烟时 `/ws` 升级会**静默落空**。
        "^/ws": {
          target: gatewayUrl,
          changeOrigin: true,
          ws: true,
        },
        "/canvas-api": {
          target: gatewayUrl,
          changeOrigin: true,
          ws: true,
          rewrite: (path) => path.replace(/^\/canvas-api/, ""),
        },
      },
    },
  };
});

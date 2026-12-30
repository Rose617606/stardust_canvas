# 假 ComfyUI（e2e 外部边界替身）

零依赖的最小 HTTP 服务，只覆盖生成链用到的 ComfyUI 端点。成功档回 `.mp4` 产物；
提交体含失败标记（缺省 `2C_P284_FAIL`）时回 `status_str=error`。

启动（从 `web/` 目录执行，即本目录上两级）：

```bash
node e2e/support/fake-comfy/server.mjs
```

环境变量：

| 变量 | 缺省 | 用途 |
|---|---|---|
| `FAKE_COMFY_PORT` | `8870` | 监听端口 |
| `FAKE_COMFY_FAIL_MARKER` | `2C_P284_FAIL` | 提交体含此串 ⇒ 该任务回失败 |

网关侧把 `COMFYUI_BASE_URL=http://127.0.0.1:<port>` 指过来即可（P-284 的
`canvas-p284-p277-p283.spec.ts` 头注指向本目录；该件自带画布/货单种子，不负责起本服务）。

边界：替身只证明前端/网关的接线与卡面，不证明真出片质量；`/object_info` 回空对象，
生成链不消费它。

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
// Geist 字族（对表 apimart）：@fontsource 按字重引 css——纯 @font-face 声明，
// 无层叠副作用；字体栈本体在 theme.css 的 --font-ui / --font-mono。
import "@fontsource/geist-sans/400.css";
import "@fontsource/geist-sans/500.css";
import "@fontsource/geist-sans/600.css";
import "@fontsource/geist-mono/400.css";
import "@fontsource/geist-mono/500.css";
import "@fontsource/geist-mono/600.css";
import "@xyflow/react/dist/style.css";
import "./styles.css";
import "./theme.css";

const rootElement = document.getElementById("root");
if (!rootElement) {
  // 入口元素缺失是部署问题，响亮失败而不是让 React 空跑。
  throw new Error("index.html 缺少 #root 挂载点");
}
createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

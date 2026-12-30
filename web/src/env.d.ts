/** Vite `?raw` 导入的环境声明（UX-03 哨兵测试用：把源码当字符串读，不碰 node:fs）。
 *
 * `vite/client` 没进 tsconfig 的 `types`（`types` 只列了 vitest/globals 与
 * @testing-library/jest-dom），所以这里补一条最小声明：只覆盖 `*?raw` 这一种
 * 模块，避免为一条哨兵测试把 vite/client 整套类型引进来。
 */
declare module "*?raw" {
  const content: string;
  export default content;
}

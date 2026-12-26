import react from "@vitejs/plugin-react";
import { resolve } from "node:path";
import { defineConfig } from "vite";

import tailwindcss from "@tailwindcss/vite";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      "/api": "http://localhost:8000",
    },
  },
  // resolve.alias 是 Vite 的路径别名配置项
  resolve: {
    // __dirname 代表当前配置文件所在目录（web/），
    // 拼接 "src" 得到 web/src 的绝对路径
    alias: {
      "@": resolve(__dirname, "src"),
    },
  },
});

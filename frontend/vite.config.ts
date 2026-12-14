import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// 개발용: /api 를 로컬 FastAPI(API.md: 127.0.0.1:8000)로 전달한다.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: false } },
  },
  test: { environment: "node", include: ["src/**/*.test.ts"] },
});

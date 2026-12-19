import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const root = resolve(import.meta.dirname, "app");

export default defineConfig({
  root,
  plugins: [react()],
  server: { port: 5173, strictPort: true },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        overlay: resolve(root, "windows/overlay/index.html"),
        main: resolve(root, "windows/main/index.html"),
        region: resolve(root, "windows/region/index.html"),
      },
    },
  },
  test: {
    environment: "jsdom",
    root: import.meta.dirname,
    include: ["app/**/*.test.{ts,tsx}"],
  },
});

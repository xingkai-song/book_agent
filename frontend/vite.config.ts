import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const DEV_BACKEND = "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  base: "/",
  build: {
    outDir: "../reader/web/static",
    emptyOutDir: true,
    assetsDir: "",
    cssCodeSplit: false,
    modulePreload: false,
    rolldownOptions: {
      output: {
        format: "es",
        entryFileNames: "app.js",
        chunkFileNames: "[name].js",
        assetFileNames: (assetInfo) => {
          const names = assetInfo.names ?? [];
          if (names.some((name) => name.endsWith(".css"))) {
            return "style.css";
          }
          return "[name][extname]";
        },
        codeSplitting: false,
      },
    },
  },
  server: {
    proxy: {
      "/api": {
        target: DEV_BACKEND,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", (proxyReq) => {
            if (proxyReq.getHeader("origin")) {
              proxyReq.setHeader("origin", DEV_BACKEND);
            }
          });
        },
      },
    },
  },
});

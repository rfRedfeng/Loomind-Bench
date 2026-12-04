import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Build output goes straight into the Python package so `install.sh` keeps
// working without a Node step on the user's machine.
export default defineConfig({
  plugins: [react()],
  base: "/",
  build: {
    outDir: "../loomind_bench/webdist",
    emptyOutDir: true,
    assetsDir: "assets",
  },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:8130",
      "/healthz": "http://127.0.0.1:8130",
    },
  },
});

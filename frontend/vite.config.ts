import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Bound to 0.0.0.0 so the dev server is reachable from outside the container.
// `usePolling` because host-mounted volumes on Windows/macOS don't deliver
// filesystem events into the Linux container reliably.
export default defineConfig({
  plugins: [react()],
  server: {
    host: true,
    port: 5173,
    watch: { usePolling: true },
    proxy: {
      "/api": {
        target: process.env.VITE_PROXY_TARGET ?? "http://nginx:80",
        changeOrigin: true,
      },
      "/ws": {
        target: process.env.VITE_PROXY_TARGET ?? "http://nginx:80",
        ws: true,
        changeOrigin: true,
      },
    },
  },
});

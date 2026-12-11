import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    // All API traffic goes to the Laravel gateway (which forwards scientific calls to the Python engine).
    proxy: { "/api": { target: process.env.CELLGUARD_API ?? "http://127.0.0.1:8080", changeOrigin: false } },
  },
  build: { chunkSizeWarningLimit: 6000 },
});

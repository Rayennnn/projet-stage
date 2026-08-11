import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // Le frontend appelle /api : le proxy évite de gérer CORS en développement
    // et garde la même URL d'API si les deux sont servis derrière un seul hôte.
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8123",
        changeOrigin: true,
      },
    },
  },
});

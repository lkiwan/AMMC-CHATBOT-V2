// La configuration de Vite, l'outil qui construit le site.
// En développement : le site tourne sur le port 5173 et toute
// demande /api est relayée au serveur local (port 8000) — le
// navigateur ne voit qu'une seule adresse, pas de souci de CORS.

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true
      }
    }
  }
});
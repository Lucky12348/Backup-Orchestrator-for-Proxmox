import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

import { demoApi } from "./api.ts";

// `npm run demo`: the interface with fictitious data, without the API. On this PC only.
export default defineConfig({
  plugins: [
    react(),
    { name: "pbo-demo", configureServer: (server) => void server.middlewares.use((request, response, next) => void demoApi(request, response, next)) },
  ],
  server: { host: "localhost", port: 5174, strictPort: true },
});

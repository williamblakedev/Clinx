import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const at = (path: string) => fileURLToPath(new URL(path, import.meta.url));

// The review screens are the app's own components. Only the network and the login are replaced.
export default defineConfig({
  base: "/clinx/",
  plugins: [react()],
  resolve: {
    alias: [
      { find: "@/lib/api", replacement: at("./src/api.ts") },
      { find: "@/lib/auth", replacement: at("./src/auth.ts") },
      { find: "@/", replacement: at("../frontend/") },
    ],
    dedupe: ["react", "react-dom", "@tanstack/react-query", "react-hook-form"],
  },
  server: { fs: { allow: [at("..")] } },
});

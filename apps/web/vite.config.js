import { defineConfig } from "vite";
export default defineConfig({
  publicDir: false,
  build: {
    outDir: "static/dist",
    emptyOutDir: true,
    rolldownOptions: { input: "src/main.tsx", output: { entryFileNames: "app.js" } },
  },
});

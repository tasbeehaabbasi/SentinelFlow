import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_FRAMES_DIR = path.resolve(__dirname, "../SFframes");

function createFramesMiddleware() {
  return (
    req: { url?: string },
    res: { setHeader: (name: string, value: string) => void },
    next: () => void,
  ) => {
    const rawPath = (req.url || "").split("?")[0];
    const filename = path.basename(rawPath);
    if (!/^ezgif-frame-\d{3}\.jpg$/.test(filename)) {
      next();
      return;
    }
    const filePath = path.join(REPO_FRAMES_DIR, filename);
    if (!fs.existsSync(filePath)) {
      next();
      return;
    }
    res.setHeader("Content-Type", "image/jpeg");
    res.setHeader("Cache-Control", "public, max-age=31536000, immutable");
    fs.createReadStream(filePath).pipe(res as unknown as NodeJS.WritableStream);
  };
}

function serveSphereFramesPlugin(): Plugin {
  const middleware = createFramesMiddleware();
  return {
    name: "sentinelflow-sphere-frames",
    configureServer(server) {
      server.middlewares.use("/frames", middleware);
    },
    configurePreviewServer(server) {
      server.middlewares.use("/frames", middleware);
    },
    writeBundle(options) {
      if (!fs.existsSync(REPO_FRAMES_DIR)) return;
      const outDir = options.dir
        ? path.join(options.dir, "frames")
        : path.resolve(__dirname, "dist/frames");
      fs.mkdirSync(outDir, { recursive: true });
      for (const entry of fs.readdirSync(REPO_FRAMES_DIR)) {
        if (/^ezgif-frame-\d{3}\.jpg$/.test(entry)) {
          fs.copyFileSync(
            path.join(REPO_FRAMES_DIR, entry),
            path.join(outDir, entry),
          );
        }
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), serveSphereFramesPlugin()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    fs: {
      allow: [path.resolve(__dirname, "..")],
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test-setup.ts",
  },
});

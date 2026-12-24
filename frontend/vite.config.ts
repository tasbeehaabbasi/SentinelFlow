import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, type Plugin } from "vite";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_FRAMES_DIR = path.resolve(__dirname, "../SFframes");
const REPO_CONSTELLATION_FRAMES_DIR = path.resolve(
  __dirname,
  "../SFPG2CONTELLATION-jpg-frames",
);
const SCENARIO_FRAME_DIRS: Record<string, string> = {
  normal: path.resolve(
    __dirname,
    "../Animate_particle_flow_for_networ_34dea605-jpg-frames",
  ),
  ramp_up: path.resolve(
    __dirname,
    "../Glowing_light_particles_convergi_7e65fb22-jpg-frames",
  ),
  burst: path.resolve(
    __dirname,
    "../Animate_radial_particle_burst_28df0dc8-jpg-frames",
  ),
  sustained_load: path.resolve(
    __dirname,
    "../Animate_image_into_particle_sequ_9ecb1277-jpg-frames",
  ),
  degraded_service: path.resolve(
    __dirname,
    "../Neon_particles_flowing_in_streams_22798fc9-jpg-frames",
  ),
  recovery: path.resolve(
    __dirname,
    "../29bc7add-83bd-48e5-b0ed-c9f1ee8521f0-jpg-frames",
  ),
};

function createFramesMiddleware(framesDir: string) {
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
    const filePath = path.join(framesDir, filename);
    if (!fs.existsSync(filePath)) {
      next();
      return;
    }
    res.setHeader("Content-Type", "image/jpeg");
    res.setHeader("Cache-Control", "public, max-age=31536000, immutable");
    fs.createReadStream(filePath).pipe(res as unknown as NodeJS.WritableStream);
  };
}

function createFrameSequencePlugin(
  name: string,
  routePrefix: string,
  framesDir: string,
  distSubdir: string,
): Plugin {
  const middleware = createFramesMiddleware(framesDir);
  return {
    name,
    configureServer(server) {
      server.middlewares.use(routePrefix, middleware);
    },
    configurePreviewServer(server) {
      server.middlewares.use(routePrefix, middleware);
    },
    writeBundle(options) {
      if (!fs.existsSync(framesDir)) return;
      const outDir = options.dir
        ? path.join(options.dir, distSubdir)
        : path.resolve(__dirname, "dist", distSubdir);
      fs.mkdirSync(outDir, { recursive: true });
      for (const entry of fs.readdirSync(framesDir)) {
        if (/^ezgif-frame-\d{3}\.jpg$/.test(entry)) {
          fs.copyFileSync(path.join(framesDir, entry), path.join(outDir, entry));
        }
      }
    },
  };
}

export default defineConfig({
  plugins: [
    react(),
    tailwindcss(),
    createFrameSequencePlugin(
      "sentinelflow-sphere-frames",
      "/frames",
      REPO_FRAMES_DIR,
      "frames",
    ),
    createFrameSequencePlugin(
      "sentinelflow-constellation-frames",
      "/constellation-frames",
      REPO_CONSTELLATION_FRAMES_DIR,
      "constellation-frames",
    ),
    ...Object.entries(SCENARIO_FRAME_DIRS).map(([key, dir]) =>
      createFrameSequencePlugin(
        `sentinelflow-scenario-frames-${key}`,
        `/scenario-frames/${key}`,
        dir,
        `scenario-frames/${key}`,
      ),
    ),
  ],
  server: {
    host: "127.0.0.1",
    port: 5173,
    fs: {
      allow: [path.resolve(__dirname, "..")],
    },
    proxy: {
      "/api/v1": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test-setup.ts",
  },
});

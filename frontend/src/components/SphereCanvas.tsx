import { useEffect, useRef, useState } from "react";
import { type MotionValue, useMotionValueEvent } from "framer-motion";
import {
  FRAME_HEIGHT,
  FRAME_WIDTH,
  SequenceFrameCache,
  progressToFrameIndex,
} from "../services/frameSequence";

interface SphereCanvasProps {
  progress: MotionValue<number>;
  reducedMotion: boolean;
}

export function SphereCanvas({ progress, reducedMotion }: SphereCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const cacheRef = useRef<SequenceFrameCache | null>(null);
  const rafRef = useRef<number | null>(null);
  const currentFrameRef = useRef<number>(0);
  const lastDrawnImageRef = useRef<HTMLImageElement | null>(null);
  const viewportRef = useRef<{ width: number; height: number; dpr: number }>({
    width: 0,
    height: 0,
    dpr: 1,
  });

  const [initialReady, setInitialReady] = useState(false);

  const drawFrame = (force = false) => {
    const canvas = canvasRef.current;
    const cache = cacheRef.current;
    if (!canvas || !cache) return;

    const { width, height, dpr } = viewportRef.current;
    if (width <= 0 || height <= 0) return;

    const targetIndex = reducedMotion ? 0 : currentFrameRef.current;
    const resolved = cache.getBestFrame(targetIndex);
    if (!resolved) return;

    if (!force && resolved.image === lastDrawnImageRef.current) {
      return;
    }

    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = "#071318";
    ctx.fillRect(0, 0, width, height);

    // Object-contain scaling keeping the sphere centered and undistorted.
    const scale = Math.min(width / FRAME_WIDTH, height / FRAME_HEIGHT);
    const drawW = FRAME_WIDTH * scale;
    const drawH = FRAME_HEIGHT * scale;
    const drawX = (width - drawW) * 0.5;
    const drawY = (height - drawH) * 0.5;

    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(resolved.image, drawX, drawY, drawW, drawH);
    lastDrawnImageRef.current = resolved.image;
  };

  const scheduleDraw = (force = false) => {
    if (rafRef.current !== null && !force) return;
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
    }
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null;
      drawFrame(force);
    });
  };

  useEffect(() => {
    const initialIndex = reducedMotion ? 0 : progressToFrameIndex(progress.get());
    currentFrameRef.current = initialIndex;

    const cache = new SequenceFrameCache();
    cacheRef.current = cache;

    const unsubscribe = cache.subscribe((snapshot, loadedIndex) => {
      if (snapshot.initialReady) {
        setInitialReady(true);
      }
      if (
        loadedIndex !== undefined &&
        (loadedIndex === 0 ||
          Math.abs(loadedIndex - currentFrameRef.current) <= 4 ||
          lastDrawnImageRef.current === null)
      ) {
        scheduleDraw(true);
      }
    });

    cache.startPreload();
    if (initialIndex > 0) {
      cache.prioritizeAround(initialIndex);
    }

    return () => {
      unsubscribe();
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      cache.dispose();
      cacheRef.current = null;
    };
  }, []);

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    if (!container || !canvas) return;

    const updateSize = () => {
      const rect = container.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const width = Math.max(1, Math.floor(rect.width));
      const height = Math.max(1, Math.floor(rect.height));

      viewportRef.current = { width, height, dpr };
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      scheduleDraw(true);
    };

    updateSize();

    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver(updateSize);
      observer.observe(container);
      return () => observer.disconnect();
    }

    window.addEventListener("resize", updateSize);
    return () => window.removeEventListener("resize", updateSize);
  }, []);

  useMotionValueEvent(progress, "change", (latest) => {
    if (reducedMotion) return;
    const nextIndex = progressToFrameIndex(latest);
    if (nextIndex === currentFrameRef.current) return;
    currentFrameRef.current = nextIndex;
    cacheRef.current?.prioritizeAround(nextIndex);
    scheduleDraw(false);
  });

  useEffect(() => {
    scheduleDraw(true);
  }, [reducedMotion]);

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden bg-[#071318] select-none"
      aria-label="SentinelFlow interactive sphere sequence"
    >
      <canvas
        ref={canvasRef}
        className={`block h-full w-full transition-opacity duration-500 ${
          initialReady ? "opacity-100" : "opacity-0"
        }`}
      />

      {/* Seamless edge vignette matching #071318 so frame edges never show */}
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-0"
        style={{
          background:
            "radial-gradient(ellipse 72% 68% at 50% 50%, transparent 54%, rgba(7, 19, 24, 0.52) 82%, #071318 100%)",
        }}
      />

      {/* Subtle initial placeholder halo until Frame 001 decodes */}
      {!initialReady && (
        <div
          aria-live="polite"
          className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center bg-[#071318]"
        >
          <div className="h-44 w-44 rounded-full border border-white/10 bg-[#0050FF]/5 blur-sm" />
          <p className="mt-6 text-xs font-medium tracking-[0.22em] text-white/50 uppercase">
            Initializing Core
          </p>
        </div>
      )}
    </div>
  );
}

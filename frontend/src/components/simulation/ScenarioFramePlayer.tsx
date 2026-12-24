import { useEffect, useRef } from "react";

interface ScenarioFramePlayerProps {
  basePath: string;
  frameCount: number;
  fps?: number;
  label: string;
}

const SEAM_BLEND_FRAMES = 8;

function frameUrl(basePath: string, indexOneBased: number): string {
  const padded = String(indexOneBased).padStart(3, "0");
  return `${basePath}/ezgif-frame-${padded}.jpg`;
}

/**
 * Lightweight, zero-rerender HTML5 Canvas sequence player for Scenario Cards.
 * Uses full-bleed cover scaling (no letterboxing/black gaps), seamless
 * forward cross-fade looping, and independent continuous playback.
 */
export function ScenarioFramePlayer({
  basePath,
  frameCount,
  fps = 24,
  label,
}: ScenarioFramePlayerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || frameCount <= 0) return;

    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d", { alpha: false });
    } catch {
      ctx = null;
    }
    if (!ctx) return;

    let disposed = false;
    let rafId = 0;
    const frames: Array<HTMLImageElement | null> = new Array(frameCount).fill(null);
    const loadedFlags = new Uint8Array(frameCount);

    const drawImageCover = (img: HTMLImageElement, alpha = 1) => {
      if (!ctx || !canvas) return;
      const cw = canvas.width;
      const ch = canvas.height;
      if (cw === 0 || ch === 0 || img.naturalWidth === 0 || img.naturalHeight === 0) {
        return;
      }
      // Cover scaling with a slight 2% bleed to eliminate edge letterboxing
      const scale = Math.max(cw / img.naturalWidth, ch / img.naturalHeight) * 1.02;
      const dw = img.naturalWidth * scale;
      const dh = img.naturalHeight * scale;
      const dx = (cw - dw) * 0.5;
      const dy = (ch - dh) * 0.5;

      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.drawImage(img, dx, dy, dw, dh);
      ctx.restore();
    };

    const syncCanvasSize = () => {
      if (!canvas) return;
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const nextW = Math.max(1, Math.round(rect.width * dpr));
      const nextH = Math.max(1, Math.round(rect.height * dpr));
      if (canvas.width !== nextW || canvas.height !== nextH) {
        canvas.width = nextW;
        canvas.height = nextH;
      }
    };

    syncCanvasSize();
    const resizeObserver =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => {
            syncCanvasSize();
          })
        : null;
    resizeObserver?.observe(canvas);

    let hasDrawnFirst = false;
    for (let i = 0; i < frameCount; i += 1) {
      const img = new Image();
      img.decoding = "async";
      const idx = i;
      img.onload = () => {
        if (disposed) return;
        loadedFlags[idx] = 1;
        if (!hasDrawnFirst) {
          hasDrawnFirst = true;
          drawImageCover(img, 1);
        }
      };
      img.src = frameUrl(basePath, idx + 1);
      frames[idx] = img;
    }

    const seam = Math.min(SEAM_BLEND_FRAMES, Math.floor(frameCount / 4));
    const effectiveLoopLen = Math.max(1, frameCount - seam);
    const frameDurationMs = 1000 / Math.max(1, fps);
    const startTime = performance.now();
    let lastDrawnIdx = -1;

    const tick = (now: number) => {
      if (disposed) return;
      const elapsed = now - startTime;
      const targetIdx = Math.floor(elapsed / frameDurationMs) % effectiveLoopLen;

      if (targetIdx !== lastDrawnIdx) {
        const primary = frames[targetIdx];
        if (primary && loadedFlags[targetIdx] === 1) {
          drawImageCover(primary, 1);

          // Cross-fade into the tail seam so loop wrap has zero visible jump
          if (seam > 0 && targetIdx < seam) {
            const tailIdx = effectiveLoopLen + targetIdx;
            const tailImg = frames[tailIdx];
            if (tailImg && loadedFlags[tailIdx] === 1) {
              const tailAlpha = 1 - (targetIdx + 1) / (seam + 1);
              drawImageCover(tailImg, tailAlpha);
            }
          }
          lastDrawnIdx = targetIdx;
        }
      }

      rafId = window.requestAnimationFrame(tick);
    };

    rafId = window.requestAnimationFrame(tick);

    return () => {
      disposed = true;
      if (rafId) window.cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      for (let i = 0; i < frames.length; i += 1) {
        const img = frames[i];
        if (img) {
          img.onload = null;
          img.onerror = null;
          frames[i] = null;
        }
      }
    };
  }, [basePath, frameCount, fps]);

  return (
    <canvas
      ref={canvasRef}
      role="img"
      aria-label={`${label} animation`}
      className="pointer-events-none block h-full w-full"
    />
  );
}

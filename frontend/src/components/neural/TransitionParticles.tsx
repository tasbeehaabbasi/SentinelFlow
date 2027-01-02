import { useEffect, useRef } from "react";

interface TransitionParticlesProps {
  mode: "assemble" | "dissolve";
  onComplete: () => void;
}

interface Particle {
  sx: number;
  sy: number;
  tx: number;
  ty: number;
  r: number;
}

export function TransitionParticles({ mode, onComplete }: TransitionParticlesProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;

  useEffect(() => {
    const prefersReduced =
      typeof window !== "undefined" &&
      window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    if (prefersReduced || typeof document === "undefined" || document.hidden) {
      onCompleteRef.current();
      return;
    }

    const canvas = canvasRef.current;
    if (!canvas) {
      onCompleteRef.current();
      return;
    }

    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d");
    } catch {
      ctx = null;
    }
    if (!ctx) {
      onCompleteRef.current();
      return;
    }

    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const W = window.innerWidth;
    const H = window.innerHeight;
    canvas.width = Math.max(1, Math.floor(W * dpr));
    canvas.height = Math.max(1, Math.floor(H * dpr));

    const cx = W * 0.5;
    const cy = H * 0.45;
    const count = 68;
    const particles: Particle[] = [];

    for (let i = 0; i < count; i++) {
      const angle = (i / count) * Math.PI * 2 + (i % 5) * 0.17;
      const spread = 60 + ((i * 53) % Math.max(140, Math.min(W, H) * 0.42));
      const cardX = W * 0.14 + ((i * 197) % Math.max(120, W * 0.72));
      const cardY = H * 0.18 + ((i * 131) % Math.max(120, H * 0.64));
      const originX = cx + Math.cos(angle) * (spread * 0.35);
      const originY = cy + Math.sin(angle) * (spread * 0.35);

      particles.push({
        sx: mode === "assemble" ? originX : cardX,
        sy: mode === "assemble" ? originY : cardY,
        tx: mode === "assemble" ? cardX : cx + Math.cos(angle) * spread,
        ty: mode === "assemble" ? cardY : cy + Math.sin(angle) * spread,
        r: 1.1 + (i % 3) * 0.55,
      });
    }

    const durationMs = mode === "assemble" ? 500 : 420;
    const start = performance.now();
    let rafId = 0;
    let finished = false;

    const finish = () => {
      if (finished) return;
      finished = true;
      cancelAnimationFrame(rafId);
      onCompleteRef.current();
    };

    const onVisibilityChange = () => {
      if (document.hidden) finish();
    };
    document.addEventListener("visibilitychange", onVisibilityChange);

    const frame = (now: number) => {
      if (document.hidden) {
        finish();
        return;
      }
      const raw = Math.min(1, (now - start) / durationMs);
      const ease = 1 - Math.pow(1 - raw, 3);
      const alpha = mode === "assemble" ? (1 - raw) * 0.85 : (1 - raw) * 0.78;

      ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx!.clearRect(0, 0, W, H);
      ctx!.fillStyle = `rgba(220, 237, 255, ${alpha.toFixed(3)})`;
      ctx!.shadowColor = "rgba(140, 192, 255, 0.45)";
      ctx!.shadowBlur = 6;

      for (let i = 0; i < particles.length; i++) {
        const p = particles[i];
        const x = p.sx + (p.tx - p.sx) * ease;
        const y = p.sy + (p.ty - p.sy) * ease;
        ctx!.beginPath();
        ctx!.arc(x, y, p.r, 0, Math.PI * 2);
        ctx!.fill();
      }

      if (raw < 1) {
        rafId = requestAnimationFrame(frame);
      } else {
        ctx!.clearRect(0, 0, W, H);
        finish();
      }
    };

    rafId = requestAnimationFrame(frame);

    return () => {
      finished = true;
      cancelAnimationFrame(rafId);
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [mode]);

  return (
    <canvas
      ref={canvasRef}
      aria-hidden="true"
      data-testid="transition-particles"
      className="pointer-events-none fixed inset-0 z-50 h-full w-full"
    />
  );
}

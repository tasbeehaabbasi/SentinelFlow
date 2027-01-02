import { useEffect, useRef, useState } from "react";
import { createSpaceFlight, FLIGHT_FADE_MS, FLIGHT_MS } from "./spaceFlight";
import { useReducedMotion } from "framer-motion";

export type NeuralRoute =
  | "/"
  | "/about"
  | "/services"
  | "/experiments"
  | "/predictions"
  | "/controller"
  | "/analytics";

export interface ClusterDef {
  id: "gateway" | "services" | "experiments" | "predictions" | "controller" | "analytics";
  route: NeuralRoute | null;
  label: string;
  x: number;
  y: number;
  z: number;
  r: number;
  n: number;
  i: number;
}

export const NEURAL_CLUSTERS: readonly ClusterDef[] = [
  { id: "gateway", route: null, label: "", x: 0, y: 0, z: 0, r: 2.1, n: 900, i: 0 },
  { id: "services", route: "/services", label: "01 · Services", x: -2, y: 3, z: -0.5, r: 1.6, n: 600, i: 1 },
  { id: "experiments", route: "/experiments", label: "02 · Experiments", x: 7, y: 2.3, z: -1, r: 1.55, n: 560, i: 2 },
  { id: "predictions", route: "/predictions", label: "03 · Predictions", x: 5, y: -3, z: 1, r: 1.4, n: 500, i: 3 },
  { id: "controller", route: "/controller", label: "04 · Controller", x: -1.8, y: -2.8, z: 1.8, r: 1.4, n: 500, i: 4 },
  { id: "analytics", route: "/analytics", label: "05 · Analytics", x: -7, y: 0.1, z: 0, r: 1.8, n: 640, i: 5 },
] as const;

interface NeuralNetworkCanvasProps {
  activeRoute: NeuralRoute;
  /** True when initial load was directly on an inner route (skips fly-in animation). */
  skipInitialFlyIn: boolean;
  onSelectRoute: (route: NeuralRoute) => void;
  onFlyInComplete: () => void;
  onZoomOutComplete?: () => void;
  onIntroComplete?: () => void;
  /** True once the inner page overlay is visibly covering the network. */
  overlayVisible: boolean;
}

const TAU = Math.PI * 2;

function createSeededRng(seedInit: number) {
  let s = seedInit;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
}

interface PlexusMesh {
  P: Array<[number, number, number, number]>;
  E: Array<[number, number]>;
  F: Array<[number, number, number]>;
}

function buildPlexusMesh(n: number, spread: number, rand: () => number): PlexusMesh {
  const P: Array<[number, number, number, number]> = [];
  const per = Math.floor(n / 35);
  for (let gx = 0; gx < 7; gx += 1) {
    for (let gy = 0; gy < 5; gy += 1) {
      const c: [number, number, number] = [
        (gx + rand() - 3.5) * 0.37,
        (gy + rand() - 2.5) * 0.34,
        (rand() - 0.5) * 1.3,
      ];
      const first = P.length;
      for (let i = 0; i < per; i += 1) {
        const o = i % 6 ? P[first + Math.floor(rand() * (P.length - first))] : c;
        P.push([
          o[0] + (rand() - 0.5) * spread,
          o[1] + (rand() - 0.5) * spread,
          o[2] + (rand() - 0.5) * spread,
          rand(),
        ]);
      }
    }
  }
  const E: Array<[number, number]> = [];
  const F: Array<[number, number, number]> = [];
  P.forEach((p, i) => {
    const neighbors = P.map((o, j): [number, number] => [
      (o[0] - p[0]) ** 2 + (o[1] - p[1]) ** 2 + (o[2] - p[2]) ** 2,
      j,
    ])
      .filter((v) => v[0] < 0.09 && v[1] !== i)
      .sort((a, b) => a[0] - b[0])
      .slice(0, 4);
    neighbors.forEach(([, j]) => E.push([i, j]));
    if (neighbors.length > 1 && rand() < 0.09) {
      F.push([i, neighbors[0][1], neighbors[1][1]]);
    }
  });
  return { P, E, F };
}

function drawPlexusWeb(
  ctx: CanvasRenderingContext2D,
  m: PlexusMesh,
  W: number,
  H: number,
  ry: number,
  rx: number,
  al: number,
) {
  const ca = Math.cos(ry);
  const sa = Math.sin(ry);
  const cb = Math.cos(rx);
  const sb = Math.sin(rx);
  const S = Math.max(W, H * 1.6) * 0.62;

  const Q: Array<[number, number, number, number]> = m.P.map(([X, Y, Z, r]) => {
    const x1 = X * ca + Z * sa;
    const z1 = Z * ca - X * sa;
    const y1 = Y * cb - z1 * sb;
    const z2 = Y * sb + z1 * cb;
    const k = 1.7 / (2.1 - z2);
    return [W / 2 + x1 * S * k, H / 2 + y1 * S * k, k, r];
  });

  ctx.fillStyle = `rgba(190,195,205,${al * 0.12})`;
  ctx.beginPath();
  for (const [i, j, k] of m.F) {
    ctx.moveTo(Q[i][0], Q[i][1]);
    ctx.lineTo(Q[j][0], Q[j][1]);
    ctx.lineTo(Q[k][0], Q[k][1]);
    ctx.closePath();
  }
  ctx.fill();

  const B: Array<Array<[[number, number, number, number], [number, number, number, number]]>> = [
    [],
    [],
    [],
    [],
  ];
  for (const [i, j] of m.E) {
    const bucket = Math.max(0, Math.min(3, Math.floor((Q[i][2] - 0.6) * 4)));
    B[bucket].push([Q[i], Q[j]]);
  }
  B.forEach((edges, d) => {
    ctx.lineWidth = 0.4 + d * 0.2;
    ctx.strokeStyle = `rgba(195,200,210,${al * (0.25 + d * 0.25)})`;
    ctx.beginPath();
    for (const [p, q] of edges) {
      ctx.moveTo(p[0], p[1]);
      ctx.lineTo(q[0], q[1]);
    }
    ctx.stroke();
  });

  for (const [px, py, k, r] of Q) {
    ctx.fillStyle = `rgba(255,255,255,${Math.min(1, al * k * (0.5 + r * 1.6))})`;
    const z = k * k * (0.5 + r * r * 1.5);
    if (r > 0.975) {
      ctx.beginPath();
      ctx.moveTo(px, py - z * 2.5);
      ctx.lineTo(px + z * 3.5, py + z);
      ctx.lineTo(px - z * 2, py + z * 2);
      ctx.fill();
    } else {
      ctx.fillRect(px - z / 2, py - z / 2, z, z);
    }
  }
}

function makeBgLayers(
  W: number,
  H: number,
  farMesh: PlexusMesh,
  rand: () => number,
): HTMLCanvasElement[] {
  const specs: Array<[number, number, number]> = [
    [10, 1.6, 0.4],
    [3, 1.05, 0.34],
  ];
  return specs.map(([blur, sc, al]) => {
    const l = document.createElement("canvas");
    l.width = Math.max(1, Math.floor(W * 1.2));
    l.height = Math.max(1, Math.floor(H * 1.2));
    const o = document.createElement("canvas");
    o.width = l.width;
    o.height = l.height;
    const lc = l.getContext("2d");
    const oc = o.getContext("2d");
    if (!lc || !oc) return o;

    lc.save();
    lc.translate(l.width / 2, l.height / 2);
    lc.scale(sc, sc);
    lc.translate(-l.width / 2, -l.height / 2);
    drawPlexusWeb(lc, farMesh, l.width, l.height, blur, 0.2, al);
    lc.restore();

    for (let i = 0; i < 60; i += 1) {
      const a = rand() * TAU;
      const d = (0.12 + rand() * 0.5) * l.width;
      const n = d + 40 + rand() * 220;
      lc.strokeStyle = `rgba(200,205,215,${0.05 + rand() * 0.1})`;
      lc.lineWidth = 2 + rand() * 9;
      lc.beginPath();
      lc.moveTo(l.width / 2 + Math.cos(a) * d, l.height / 2 + Math.sin(a) * d);
      lc.lineTo(l.width / 2 + Math.cos(a) * n, l.height / 2 + Math.sin(a) * n);
      lc.stroke();
    }

    oc.filter = `blur(${blur}px)`;
    oc.drawImage(l, 0, 0);
    return o;
  });
}

function createDotSprite(): HTMLCanvasElement | null {
  if (typeof document === "undefined") return null;
  const dot = document.createElement("canvas");
  dot.width = 64;
  dot.height = 64;
  let d: CanvasRenderingContext2D | null = null;
  try {
    d = dot.getContext("2d");
  } catch {
    d = null;
  }
  if (!d) return null;
  const f = d.createRadialGradient(32, 32, 0, 32, 32, 32);
  f.addColorStop(0, "#fff");
  f.addColorStop(0.15, "#e3f1ffcc");
  f.addColorStop(0.45, "#8cc0ff24");
  f.addColorStop(1, "#0000");
  d.fillStyle = f;
  d.fillRect(0, 0, 64, 64);
  return dot;
}

type ProjPt = [number, number, number] | null;

interface RuntimeCluster extends ClusterDef {
  P: Array<[number, number, number, number]>;
  E: Array<Array<[number, number]>>;
  Hr: Array<[number, [number, number, number], [number, number, number]]>;
  Q: ProjPt[];
  s: ProjPt;
  h: number;
}

export function NeuralNetworkCanvas({
  activeRoute,
  skipInitialFlyIn,
  onSelectRoute,
  onFlyInComplete,
  onZoomOutComplete,
  onIntroComplete,
  overlayVisible,
}: NeuralNetworkCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const heroRef = useRef<HTMLDivElement | null>(null);
  const btnRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const prefersReducedMotion = Boolean(useReducedMotion());

  const [cursorStyle, setCursorStyle] = useState<"grab" | "pointer">("grab");

  const activeRouteRef = useRef<NeuralRoute>(activeRoute);
  activeRouteRef.current = activeRoute;

  const overlayVisibleRef = useRef<boolean>(overlayVisible);
  overlayVisibleRef.current = overlayVisible;

  const onSelectRouteRef = useRef(onSelectRoute);
  onSelectRouteRef.current = onSelectRoute;

  const onFlyInCompleteRef = useRef(onFlyInComplete);
  onFlyInCompleteRef.current = onFlyInComplete;

  const onZoomOutCompleteRef = useRef(onZoomOutComplete);
  onZoomOutCompleteRef.current = onZoomOutComplete;

  const onIntroCompleteRef = useRef(onIntroComplete);
  onIntroCompleteRef.current = onIntroComplete;

  const hovRef = useRef<number>(0);
  const skipRef = useRef<boolean>(prefersReducedMotion || skipInitialFlyIn);
  const loopControlRef = useRef<{ ensureRunning: () => void }>({
    ensureRunning: () => {},
  });

  useEffect(() => {
    const canvas = canvasRef.current;
    const hero = heroRef.current;
    if (!canvas || !hero) return;

    let ctx: CanvasRenderingContext2D | null = null;
    try {
      ctx = canvas.getContext("2d");
    } catch {
      ctx = null;
    }
    if (!ctx) {
      onIntroCompleteRef.current?.();
      return;
    }

    const rand = createSeededRng(1337);
    const dot = createDotSprite();
    if (!dot) {
      onIntroCompleteRef.current?.();
      return;
    }

    const K: RuntimeCluster[] = NEURAL_CLUSTERS.map((def) => {
      const P: Array<[number, number, number, number]> = [];
      const E: Array<Array<[number, number]>> = [[], [], [], []];
      for (let j = 0; j < def.n; j += 1) {
        const u = rand() * 2 - 1;
        const a = rand() * TAU;
        const q = Math.sqrt(1 - u * u);
        const m = def.r * (rand() < 0.65 ? 0.75 + rand() * 0.35 : rand() * rand());
        P.push([
          def.x + q * Math.cos(a) * m * 1.15,
          def.y + u * m * 0.85,
          def.z + q * Math.sin(a) * m,
          rand(),
        ]);
      }
      P.forEach((p, j) => {
        P.map((o, k): [number, number] => [
          Math.hypot(o[0] - p[0], o[1] - p[1], o[2] - p[2]),
          k,
        ])
          .sort((a, b) => a[0] - b[0])
          .slice(1, 5)
          .forEach(([, k]) => E[(j + k) % 4].push([j, k]));
      });
      const Hr: Array<[number, [number, number, number], [number, number, number]]> =
        Array.from({ length: Math.floor(def.n * 0.3) }, () => {
          const j = Math.floor(rand() * def.n);
          const p = P[j];
          const l = 0.25 + rand() * rand() * 1.1;
          const d = Math.hypot(p[0] - def.x, p[1] - def.y, p[2] - def.z) || 1;
          const center = [def.x, def.y, def.z];
          const m: [number, number, number] = [
            p[0] + ((p[0] - center[0]) / d) * l * 0.55 + (rand() - 0.5) * 0.35,
            p[1] + ((p[1] - center[1]) / d) * l * 0.55 + (rand() - 0.5) * 0.35,
            p[2] + ((p[2] - center[2]) / d) * l * 0.55 + (rand() - 0.5) * 0.35,
          ];
          const o: [number, number, number] = [
            m[0] + ((p[0] - center[0]) / d) * l * 0.45 + (rand() - 0.5) * 0.45,
            m[1] + ((p[1] - center[1]) / d) * l * 0.45 + (rand() - 0.5) * 0.45,
            m[2] + ((p[2] - center[2]) / d) * l * 0.45 + (rand() - 0.5) * 0.45,
          ];
          return [j, m, o];
        });
      return { ...def, P, E, Hr, Q: [], s: null, h: 0 };
    });

    const T: Array<[RuntimeCluster, number, RuntimeCluster, number, number]> = [];
    for (let i = 0; i < 900; i += 1) {
      const a = K[i % 6];
      const b = K[i % 3 ? 0 : ((i % 6) + 1 + Math.floor(rand() * 4)) % 6];
      if (a !== b) {
        T.push([
          a,
          Math.floor(rand() * a.P.length),
          b,
          Math.floor(rand() * b.P.length),
          rand(),
        ]);
      }
    }

    const M = buildPlexusMesh(1750, 0.17, rand);
    const M_EXTRA = buildPlexusMesh(490, 0.17, rand);
    const FAR = buildPlexusMesh(900, 0.2, rand);

    const INTRO_MS = FLIGHT_MS;
    // Keep the random sequence, and so the network shape, identical to before.
    for (let i = 0; i < 640; i++) rand();

    let bgc: HTMLCanvasElement[] | null = null;
    let resizeTimer: number | null = null;
    let drag: [number, number] | null = null;
    let moved = 0;
    let yaw = 0;
    let pit = 0;
    let ty2 = 0;
    let tp = 0;
    const initialOpen = activeRouteRef.current !== "/";
    const playSpaceIntro = !initialOpen && !skipRef.current && !prefersReducedMotion;
    let flight = playSpaceIntro ? createSpaceFlight() : null;
    let introSkipped = !flight;
    let introDoneAt: number | null = flight ? null : performance.now();
    const endFlight = () => {
      flight?.dispose();
      flight = null;
    };
    let skipClickUntil = 0;
    let zoom = initialOpen && skipInitialFlyIn ? 1 : 0;
    let wasZoomedIn = zoom > 0.02;
    let curCluster: RuntimeCluster | null = initialOpen
      ? K.find((k) => k.route === activeRouteRef.current) ?? null
      : null;
    let flyInNotified = initialOpen && skipInitialFlyIn;
    let introNotified = initialOpen || skipRef.current || prefersReducedMotion;
    if (introNotified) {
      onIntroCompleteRef.current?.();
    }
    let lastInnerDrawMs = 0;
    const t0 = performance.now();

    const syncCanvasSize = () => {
      const d = Math.min(window.devicePixelRatio || 1, 1.5);
      const W = Math.max(1, window.innerWidth);
      const H = Math.max(1, window.innerHeight);
      const targetW = Math.floor(W * d);
      const targetH = Math.floor(H * d);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      return { W, H, d };
    };

    const scheduleBgRebuild = (W: number, H: number, immediate = false) => {
      if (resizeTimer !== null) {
        window.clearTimeout(resizeTimer);
        resizeTimer = null;
      }
      if (immediate) {
        bgc = makeBgLayers(W, H, FAR, rand);
        return;
      }
      resizeTimer = window.setTimeout(() => {
        bgc = makeBgLayers(W, H, FAR, rand);
        resizeTimer = null;
      }, 180);
    };

    const { W: initW, H: initH } = syncCanvasSize();
    // Defer initial heavy blur-layer rasterization by one frame so startup never blocks
    const initBgTimer = window.setTimeout(() => {
      scheduleBgRebuild(initW, initH, true);
    }, 0);

    const onResize = () => {
      const { W, H } = syncCanvasSize();
      scheduleBgRebuild(W, H, false);
      loopControlRef.current.ensureRunning();
    };
    window.addEventListener("resize", onResize);

    const isIntroActive = (now: number) =>
      !introSkipped && now - t0 < INTRO_MS;

    const skipSpaceIntro = (now: number) => {
      if (!introSkipped && now - t0 < INTRO_MS) {
        introSkipped = true;
        introDoneAt = now;
        endFlight();
        skipClickUntil = now + 180;
        return true;
      }
      return false;
    };

    const onKeyDown = () => {
      skipSpaceIntro(performance.now());
    };

    const onPointerDown = (e: PointerEvent) => {
      if (skipSpaceIntro(performance.now())) {
        drag = null;
        return;
      }
      skipRef.current = true;
      drag = [e.clientX, e.clientY];
      moved = 0;
    };
    const onPointerUp = () => {
      drag = null;
    };
    const onPointerMove = (e: PointerEvent) => {
      if (drag !== null) {
        const dx = e.clientX - drag[0];
        const dy = e.clientY - drag[1];
        moved += Math.abs(dx) + Math.abs(dy);
        ty2 += dx * 0.003;
        tp = Math.max(-0.8, Math.min(0.8, tp + dy * 0.0025));
        drag = [e.clientX, e.clientY];
      } else if (e.target === hero && !isIntroActive(performance.now())) {
        const hit = K.find(
          (k) =>
            k.i > 0 &&
            k.s !== null &&
            Math.hypot(k.s[0] - e.clientX, k.s[1] - e.clientY) < k.s[2] * k.r,
        );
        hovRef.current = hit ? hit.i : 0;
        setCursorStyle(hit ? "pointer" : "grab");
      }
    };
    const onHeroClick = () => {
      const now = performance.now();
      if (isIntroActive(now) || now < skipClickUntil) {
        return;
      }
      const idx = hovRef.current;
      if (idx > 0 && moved < 5 && K[idx].route) {
        skipRef.current = true;
        onSelectRouteRef.current(K[idx].route!);
      }
    };

    window.addEventListener("keydown", onKeyDown);
    hero.addEventListener("pointerdown", onPointerDown);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointermove", onPointerMove);
    hero.addEventListener("click", onHeroClick);

    let rafId = 0;

    const frame = (ms: number) => {
      rafId = 0;
      if (document.hidden) return;

      const isOpen = activeRouteRef.current !== "/";
      if (isOpen) {
        const target = K.find((k) => k.route === activeRouteRef.current) ?? null;
        if (target && target !== curCluster) {
          curCluster = target;
          flyInNotified = false;
        }
      } else {
        flyInNotified = false;
      }

      // Throttle to ~28 fps once settled inside an inner page so foreground scrolling stays smooth
      if (isOpen && overlayVisibleRef.current && zoom >= 0.99) {
        if (ms - lastInnerDrawMs < 35) {
          if (!prefersReducedMotion) {
            rafId = requestAnimationFrame(frame);
          }
          return;
        }
        lastInnerDrawMs = ms;
      }

      const t = prefersReducedMotion ? 0 : ms / 1000;
      const elapsed = ms - t0;
      const { W, H, d } = syncCanvasSize();

      if (flight) {
        flight.render(elapsed);
        if (elapsed >= FLIGHT_MS + FLIGHT_FADE_MS) endFlight();
      }

      if (!introSkipped && elapsed < INTRO_MS) {
        btnRefs.current.forEach((btn) => {
          if (btn) btn.style.opacity = "0";
        });
        rafId = requestAnimationFrame(frame);
        return;
      }

      if (introDoneAt === null) {
        introDoneAt = ms;
      }

      const el = (ms - introDoneAt) / 1000;
      const boot = skipRef.current ? 1 : Math.min(1, el / 3.2);
      const grow = 1 - Math.pow(1 - boot, 3);
      if (!introNotified && boot >= 1) {
        introNotified = true;
        onIntroCompleteRef.current?.();
      }

      ctx!.setTransform(d, 0, 0, d, 0, 0);
      ctx!.globalCompositeOperation = "source-over";
      ctx!.fillStyle = "#000";
      ctx!.fillRect(0, 0, W, H);

      if (bgc) {
        bgc.forEach((l, i) => {
          ctx!.drawImage(
            l,
            -W * 0.1 - Math.sin(yaw) * W * 0.02 * (i + 1) + Math.sin(t * 0.05 + i * 2) * W * 0.02,
            -H * 0.1 - pit * H * 0.02 * (i + 1) + Math.cos(t * 0.04 + i) * H * 0.02,
            W * 1.2,
            H * 1.2,
          );
        });
      }

      ctx!.globalCompositeOperation = "source-over";
      drawPlexusWeb(
        ctx!,
        M,
        W,
        H,
        Math.sin(t * 0.04) * 0.3 + yaw * 0.25,
        pit * 0.25 + Math.sin(t * 0.03) * 0.08,
        0.34,
      );

      const extraBlend = 1 - (zoom < 0.5 ? 4 * zoom ** 3 : 1 - Math.pow(-2 * zoom + 2, 3) / 2);
      if (extraBlend > 0.01) {
        drawPlexusWeb(
          ctx!,
          M_EXTRA,
          W,
          H,
          Math.sin(t * 0.04) * 0.3 + yaw * 0.25,
          pit * 0.25 + Math.sin(t * 0.03) * 0.08,
          0.26 * extraBlend,
        );
      }

      const vig = ctx!.createRadialGradient(W / 2, H / 2, 0, W / 2, H / 2, Math.max(W, H) * 0.55);
      vig.addColorStop(0, "#0007");
      vig.addColorStop(1, "#0000");
      ctx!.fillStyle = vig;
      ctx!.fillRect(0, 0, W, H);

      ctx!.globalCompositeOperation = "lighter";

      yaw += (ty2 - yaw) * 0.045;
      pit += (tp - pit) * 0.045;

      zoom = prefersReducedMotion
        ? Number(isOpen)
        : Math.max(0, Math.min(1, zoom + (isOpen ? 0.014 : -0.016)));

      if (zoom > 0.02) {
        wasZoomedIn = true;
      } else if (!isOpen && wasZoomedIn) {
        wasZoomedIn = false;
        onZoomOutCompleteRef.current?.();
      }

      const e = zoom < 0.5 ? 4 * zoom ** 3 : 1 - Math.pow(-2 * zoom + 2, 3) / 2;

      if (isOpen && zoom > 0.75 && !flyInNotified) {
        flyInNotified = true;
        onFlyInCompleteRef.current();
      }

      // Keep the selected cluster slightly framed around/between cards (never fully hidden or overpowering text)
      const tx = curCluster ? (curCluster.x + 0.55) * e : 0;
      const ty = curCluster ? (curCluster.y - 0.25) * e : 0;
      const tz = curCluster ? curCluster.z * e : 0;
      const dist = 20 - 15.2 * e;
      const a = (yaw + Math.sin(t * 0.1) * 0.14) * (1 - e * 0.72) + Math.sin(t * 0.08) * 0.06 * e;
      const ca = Math.cos(a);
      const sa = Math.sin(a);
      const b = pit * (1 - e * 0.72) + Math.cos(t * 0.07) * 0.03 * e;
      const cb = Math.cos(b);
      const sb = Math.sin(b);
      const homeScale = W >= 1024 ? 1 - 0.30 * (1 - e) : 1;
      const S = Math.min(W / 19, H / 11.5) * homeScale;
      const F = S * 20;

      const homeRightShift = W >= 1024 ? W * 0.20 * (1 - e) : 0;
      const pr = (x: number, y: number, z: number): ProjPt => {
        const dx = x - tx;
        const dy = y - ty;
        const dz = z - tz;
        const z1 = dz * ca - dx * sa;
        const q = dist - (dy * sb + z1 * cb);
        if (q < 0.6) return null;
        const s = F / q;
        return [W / 2 + homeRightShift + (dx * ca + dz * sa) * s, H * 0.5 - (dy * cb - z1 * sb) * s, s];
      };

      const scrollY = window.scrollY || 0;
      const fade = isOpen
        ? Math.max(0.18, 1 - e * 0.8)
        : (1 - Math.min(1, scrollY / Math.max(1, H)) * 0.85) * (1 - e * 0.65);

      const drawLine = (p: ProjPt, q: ProjPt) => {
        if (p && q) {
          ctx!.moveTo(p[0], p[1]);
          ctx!.lineTo(q[0], q[1]);
        }
      };

      ctx!.lineWidth = 0.6;
      for (const k of K) {
        k.h += ((hovRef.current === k.i && k.i > 0 ? 1 : 0) - k.h) * 0.1;
        const scaleK = 1 + k.h * 0.07;
        k.Q = k.P.map(([x, y, z, r]) => {
          const sc = (1 - grow) * (2 + r * 4);
          return pr(
            k.x + (x - k.x) * scaleK * (1 + sc) + Math.sin(t * 0.8 + r * 30) * 0.035,
            k.y + (y - k.y) * scaleK * (1 + sc) + Math.cos(t * 0.7 + r * 50) * 0.035,
            k.z + (z - k.z) * scaleK,
          );
        });
        k.s = pr(k.x, k.y, k.z);

        k.E.forEach((edgeList, j) => {
          ctx!.beginPath();
          for (const [ia, ib] of edgeList) {
            drawLine(k.Q[ia], k.Q[ib]);
          }
          ctx!.strokeStyle = `rgba(${210 + j * 13},${230 + j * 7},255,${
            (0.11 + j * 0.035 + k.h * 0.12) * fade * grow
          })`;
          ctx!.stroke();
        });

        ctx!.beginPath();
        for (const [j, m, o] of k.Hr) {
          const q = pr(m[0], m[1], m[2]);
          drawLine(k.Q[j], q);
          drawLine(q, pr(o[0], o[1], o[2]));
        }
        ctx!.strokeStyle = `rgba(220,237,255,${0.13 * fade * grow * grow})`;
        ctx!.stroke();

        k.Q.forEach((p, j) => {
          if (!p) return;
          const r = k.P[j][3];
          const sz = Math.min(40, p[2] * (r > 0.96 ? 0.4 : 0.09)) * (1 + 0.4 * Math.sin(t * 2 + r * 60));
          ctx!.globalAlpha = fade * (0.35 + r * 0.55);
          ctx!.drawImage(dot, p[0] - sz / 2, p[1] - sz / 2, sz, sz);
        });

        if (k.s) {
          const z = Math.min(W, k.s[2] * k.r * 1.5);
          ctx!.globalAlpha = (0.3 + k.h * 0.3 + 0.08 * Math.sin(t * 1.4 + k.i)) * fade * grow;
          ctx!.drawImage(dot, k.s[0] - z / 2, k.s[1] - z / 2, z, z);
        }
        ctx!.globalAlpha = 1;
      }

      ctx!.beginPath();
      for (const [a, ia, b, ib] of T) {
        drawLine(a.Q[ia], b.Q[ib]);
      }
      ctx!.strokeStyle = `rgba(220,237,255,${0.1 * fade * grow})`;
      ctx!.stroke();

      for (let i = 0; i < T.length; i += 3) {
        const [a, ia, b, ib, r] = T[i];
        const p = a.Q[ia];
        const q = b.Q[ib];
        const u = (t * (0.12 + r * 0.2) + r) % 1;
        if (p && q) {
          ctx!.globalAlpha = fade * grow;
          ctx!.drawImage(dot, p[0] + (q[0] - p[0]) * u - 4, p[1] + (q[1] - p[1]) * u - 4, 8, 8);
        }
      }
      ctx!.globalAlpha = 1;

      btnRefs.current.forEach((btn, idx) => {
        if (!btn) return;
        const k = K[idx];
        if (k.s) {
          const rad = k.s[2] * k.r;
          let lx = k.s[0];
          let ly = k.s[1] - scrollY;
          if (k.id === "services") {
            ly -= rad * 1.2;
          } else if (k.id === "experiments") {
            lx += rad * 0.55;
            ly -= rad * 1.08;
          } else if (k.id === "predictions") {
            lx += rad * 1.18;
            ly += rad * 0.14;
          } else if (k.id === "controller") {
            lx += rad * 0.72;
            ly += rad * 1.18;
          } else if (k.id === "analytics") {
            lx -= rad * 1.28;
            ly += rad * 0.12;
          }
          btn.style.left = `${lx}px`;
          btn.style.top = `${ly}px`;
        }
        const labelAlpha = boot < 1 ? 0 : Math.max(0, 1 - scrollY / (H * 0.4));
        btn.style.opacity = String(labelAlpha);
        btn.style.pointerEvents = scrollY > H * 0.3 || isOpen ? "none" : "auto";
      });

      if (!prefersReducedMotion) {
        rafId = requestAnimationFrame(frame);
      }
    };

    const ensureRunning = () => {
      if (document.hidden) return;
      if (rafId === 0) {
        rafId = requestAnimationFrame(frame);
      }
    };
    loopControlRef.current.ensureRunning = ensureRunning;

    const onVisibilityChange = () => {
      if (!document.hidden) {
        ensureRunning();
      }
    };
    document.addEventListener("visibilitychange", onVisibilityChange);

    ensureRunning();

    return () => {
      if (rafId) cancelAnimationFrame(rafId);
      window.clearTimeout(initBgTimer);
      if (resizeTimer !== null) window.clearTimeout(resizeTimer);
      window.removeEventListener("resize", onResize);
      endFlight();
      document.removeEventListener("visibilitychange", onVisibilityChange);
      window.removeEventListener("keydown", onKeyDown);
      hero.removeEventListener("pointerdown", onPointerDown);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointermove", onPointerMove);
      hero.removeEventListener("click", onHeroClick);
    };
  }, [prefersReducedMotion]);

  // Resume animation loop when route or overlay state changes (e.g. flying back out to "/")
  useEffect(() => {
    loopControlRef.current.ensureRunning();
  }, [activeRoute, overlayVisible]);

  const isInnerOpen = activeRoute !== "/";

  return (
    <>
      <canvas
        ref={canvasRef}
        aria-hidden="true"
        className="pointer-events-none fixed inset-0 z-0 block h-full w-full"
      />
      <div
        ref={heroRef}
        aria-label="SentinelFlow interactive neural network"
        className={`fixed inset-0 z-10 h-screen w-full ${isInnerOpen ? "invisible pointer-events-none" : ""}`}
        style={{ touchAction: "pan-y", cursor: cursorStyle }}
      />
      <div
        aria-hidden={isInnerOpen}
        className={isInnerOpen ? "invisible pointer-events-none" : undefined}
      >
        {NEURAL_CLUSTERS.map((cluster, idx) => {
          if (cluster.i === 0 || !cluster.route) return null;
          return (
            <button
              key={cluster.id}
              ref={(el) => {
                btnRefs.current[idx] = el;
              }}
              type="button"
              tabIndex={isInnerOpen ? -1 : 0}
              onClick={() => {
                skipRef.current = true;
                onSelectRoute(cluster.route!);
              }}
              onMouseEnter={() => {
                hovRef.current = cluster.i;
              }}
              onFocus={() => {
                hovRef.current = cluster.i;
              }}
              onMouseLeave={() => {
                hovRef.current = 0;
              }}
              onBlur={() => {
                hovRef.current = 0;
              }}
              className={`fixed z-20 -translate-x-1/2 border-0 bg-transparent p-2 font-['IBM_Plex_Mono',monospace] text-xs font-medium tracking-[0.18em] whitespace-nowrap text-white uppercase transition-[text-shadow] hover:text-white hover:[text-shadow:0_0_12px_#fff] focus-visible:outline focus-visible:outline-1 focus-visible:outline-white focus-visible:[text-shadow:0_0_12px_#fff] ${
                isInnerOpen ? "hidden" : "cursor-pointer"
              }`}
            >
              {cluster.label}
            </button>
          );
        })}
      </div>
    </>
  );
}

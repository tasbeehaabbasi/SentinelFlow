import { useEffect, useRef, useState } from "react";
import { AnimatePresence, useReducedMotion } from "framer-motion";
import {
  applyDragRotation,
  createInitialRotation,
  renderConstellationScene,
  type Mat3,
  type ProjectedNodeInfo,
} from "../../services/constellation3d";
import {
  CONSTELLATION_SERVICES,
  DEFAULT_UNAVAILABLE_SERVICE_DATA,
  type ConstellationServiceConfig,
  type ConstellationServiceData,
  type ConstellationServiceId,
} from "../../types/constellation";
import { ServicePreviewCard } from "./ServicePreviewCard";

const DRAG_THRESHOLD_PX = 6;
const CLOSE_GRACE_MS = 150;
const PREVIEW_WIDTH_PX = 232;
const PREVIEW_HEIGHT_PX = 186;

export interface ServiceConstellationProps {
  serviceData?: Partial<Record<ConstellationServiceId, ConstellationServiceData>>;
  onSelectService?: (destinationId: ConstellationServiceId) => void;
}

interface PreviewAnchor {
  left: number;
  top: number;
}

function computeClampedPreviewAnchor(
  node: ProjectedNodeInfo,
  stageW: number,
  stageH: number,
): PreviewAnchor {
  const gap = Math.max(14, node.radiusPx * 1.15);
  const preferRight = node.center.x < stageW * 0.5;
  let left = preferRight
    ? node.center.x + gap
    : node.center.x - gap - PREVIEW_WIDTH_PX;
  let top = node.center.y - PREVIEW_HEIGHT_PX * 0.5;

  // Keep preview fully inside stage bounds with subtle padding.
  const pad = 12;
  left = Math.max(pad, Math.min(Math.max(pad, stageW - PREVIEW_WIDTH_PX - pad), left));
  top = Math.max(pad, Math.min(Math.max(pad, stageH - PREVIEW_HEIGHT_PX - pad), top));
  return { left, top };
}

function findHitNode(
  nodes: ProjectedNodeInfo[],
  x: number,
  y: number,
): ProjectedNodeInfo | null {
  let best: ProjectedNodeInfo | null = null;
  for (const info of nodes) {
    if (info.occludedByHub) continue;
    const hitRadius = Math.max(26, info.radiusPx * 1.28);
    if (Math.hypot(x - info.center.x, y - info.center.y) <= hitRadius) {
      if (!best || info.center.z > best.center.z) {
        best = info;
      }
    }
  }
  return best;
}

export function ServiceConstellation({
  serviceData,
  onSelectService,
}: ServiceConstellationProps) {
  const stageRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rafRef = useRef<number | null>(null);
  const rotationRef = useRef<Mat3>(createInitialRotation());
  const projectedRef = useRef<ProjectedNodeInfo[]>([]);
  const hoveredIdRef = useRef<ConstellationServiceId | null>(null);
  const pointerOverPreviewRef = useRef(false);
  const closeTimerRef = useRef<number | null>(null);
  const dragStateRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    lastX: number;
    lastY: number;
    moved: boolean;
    hitNodeId: ConstellationServiceId | null;
  } | null>(null);
  const viewportRef = useRef<{ width: number; height: number; dpr: number }>({
    width: 0,
    height: 0,
    dpr: 1,
  });

  const prefersReducedMotion = Boolean(useReducedMotion());
  const [hoveredId, setHoveredId] = useState<ConstellationServiceId | null>(null);
  const [dragging, setDragging] = useState(false);
  const [selectedNotice, setSelectedNotice] = useState<string | null>(null);
  const [previewAnchor, setPreviewAnchor] = useState<PreviewAnchor | null>(null);

  hoveredIdRef.current = hoveredId;

  const cancelCloseTimer = () => {
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
  };

  const scheduleClose = () => {
    cancelCloseTimer();
    closeTimerRef.current = window.setTimeout(() => {
      if (!pointerOverPreviewRef.current) {
        setHoveredId(null);
        setPreviewAnchor(null);
      }
      closeTimerRef.current = null;
    }, CLOSE_GRACE_MS);
  };

  const syncPreviewAnchor = (id: ConstellationServiceId | null) => {
    if (!id) {
      setPreviewAnchor(null);
      return;
    }
    const info = projectedRef.current.find((n) => n.service.id === id);
    if (!info || info.occludedByHub) {
      setPreviewAnchor(null);
      return;
    }
    const { width, height } = viewportRef.current;
    if (width <= 0 || height <= 0) return;
    setPreviewAnchor(computeClampedPreviewAnchor(info, width, height));
  };

  const activateService = (service: ConstellationServiceConfig) => {
    onSelectService?.(service.destinationId);
    setSelectedNotice(`Viewing ${service.displayName} observability dashboard.`);
  };

  const renderOnce = (timeSeconds: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const { width, height, dpr } = viewportRef.current;
    if (width <= 0 || height <= 0) return;
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return;

    const nodes = renderConstellationScene({
      ctx,
      width,
      height,
      dpr,
      rotation: rotationRef.current,
      timeSeconds,
      hoveredId: hoveredIdRef.current,
      reducedMotion: prefersReducedMotion,
    });
    projectedRef.current = nodes;
  };

  useEffect(() => {
    return () => {
      cancelCloseTimer();
    };
  }, []);

  useEffect(() => {
    const stage = stageRef.current;
    const canvas = canvasRef.current;
    if (!stage || !canvas) return;

    const updateSize = () => {
      const rect = stage.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const width = Math.max(1, Math.floor(rect.width));
      const height = Math.max(1, Math.floor(rect.height));
      viewportRef.current = { width, height, dpr };
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      renderOnce(performance.now() * 0.001);
      syncPreviewAnchor(hoveredIdRef.current);
    };

    updateSize();

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(updateSize);
      observer.observe(stage);
    } else {
      window.addEventListener("resize", updateSize);
    }

    const animate = (timestamp: number) => {
      renderOnce(timestamp * 0.001);
      rafRef.current = requestAnimationFrame(animate);
    };

    if (!prefersReducedMotion) {
      rafRef.current = requestAnimationFrame(animate);
    }

    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      if (observer) observer.disconnect();
      else window.removeEventListener("resize", updateSize);
    };
  }, [prefersReducedMotion]);

  useEffect(() => {
    if (prefersReducedMotion) {
      renderOnce(0);
    }
    syncPreviewAnchor(hoveredId);
  }, [hoveredId, prefersReducedMotion]);

  const getLocalCoords = (clientX: number, clientY: number) => {
    const rect = canvasRef.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    return { x: clientX - rect.left, y: clientY - rect.top };
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0 && e.pointerType === "mouse") return;
    const { x, y } = getLocalCoords(e.clientX, e.clientY);
    const hit = findHitNode(projectedRef.current, x, y);

    dragStateRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      lastX: e.clientX,
      lastY: e.clientY,
      moved: false,
      hitNodeId: hit ? hit.service.id : null,
    };
    e.currentTarget.setPointerCapture?.(e.pointerId);
    setDragging(true);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = dragStateRef.current;
    if (drag && drag.pointerId === e.pointerId) {
      const dx = e.clientX - drag.lastX;
      const dy = e.clientY - drag.lastY;
      drag.lastX = e.clientX;
      drag.lastY = e.clientY;

      if (
        !drag.moved &&
        Math.hypot(e.clientX - drag.startX, e.clientY - drag.startY) >= DRAG_THRESHOLD_PX
      ) {
        drag.moved = true;
      }

      if (drag.moved) {
        rotationRef.current = applyDragRotation(rotationRef.current, dx, dy);
        renderOnce(performance.now() * 0.001);
        if (hoveredIdRef.current) {
          syncPreviewAnchor(hoveredIdRef.current);
        }
      }
      return;
    }

    if (e.pointerType !== "mouse") return;
    const { x, y } = getLocalCoords(e.clientX, e.clientY);
    const hit = findHitNode(projectedRef.current, x, y);
    if (hit) {
      cancelCloseTimer();
      setHoveredId(hit.service.id);
      syncPreviewAnchor(hit.service.id);
    } else if (hoveredIdRef.current && !pointerOverPreviewRef.current) {
      scheduleClose();
    }
  };

  const handlePointerUpOrCancel = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const drag = dragStateRef.current;
    dragStateRef.current = null;
    setDragging(false);
    try {
      e.currentTarget.releasePointerCapture?.(e.pointerId);
    } catch {
      // Ignore if pointer capture was already released.
    }

    if (!drag || drag.pointerId !== e.pointerId) return;

    // Click vs drag: only activate if movement stayed below threshold.
    if (!drag.moved && drag.hitNodeId && e.type === "pointerup") {
      const service = CONSTELLATION_SERVICES.find((s) => s.id === drag.hitNodeId);
      if (service) {
        setHoveredId(service.id);
        syncPreviewAnchor(service.id);
        activateService(service);
      }
    }
  };

  const activeService =
    hoveredId !== null
      ? CONSTELLATION_SERVICES.find((s) => s.id === hoveredId) ?? null
      : null;

  const getData = (id: ConstellationServiceId): ConstellationServiceData =>
    serviceData?.[id] ?? DEFAULT_UNAVAILABLE_SERVICE_DATA;

  return (
    <div className="w-full">
      <div
        ref={stageRef}
        aria-label="SentinelFlow interactive 3D five-service constellation"
        className="relative mx-auto aspect-[848/480] w-full max-w-[1080px] overflow-visible rounded-2xl bg-[#01090C] select-none"
      >
        <div className="relative h-full w-full overflow-hidden rounded-2xl border border-white/10">
          <canvas
            ref={canvasRef}
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUpOrCancel}
            onPointerCancel={handlePointerUpOrCancel}
            onPointerLeave={() => {
              if (!dragStateRef.current && !pointerOverPreviewRef.current) {
                scheduleClose();
              }
            }}
            className={`block h-full w-full touch-none ${
              dragging ? "cursor-grabbing" : hoveredId ? "cursor-pointer" : "cursor-grab"
            }`}
          />
        </div>

        {/* Desktop & tablet floating preview anchored to live 3D projected coordinates */}
        <div className="hidden md:block">
          <AnimatePresence>
            {activeService && previewAnchor && (
              <div
                style={{
                  left: `${previewAnchor.left}px`,
                  top: `${previewAnchor.top}px`,
                }}
                className="pointer-events-auto absolute z-30"
              >
                <ServicePreviewCard
                  service={activeService}
                  data={getData(activeService.id)}
                  onActivate={activateService}
                  onMouseEnter={() => {
                    pointerOverPreviewRef.current = true;
                    cancelCloseTimer();
                  }}
                  onMouseLeave={() => {
                    pointerOverPreviewRef.current = false;
                    scheduleClose();
                  }}
                />
              </div>
            )}
          </AnimatePresence>
        </div>
      </div>

      {/* Mobile preview panel rendered cleanly below the stage */}
      <div className="mt-5 flex justify-center md:hidden">
        <AnimatePresence mode="wait">
          {activeService && (
            <ServicePreviewCard
              key={activeService.id}
              service={activeService}
              data={getData(activeService.id)}
              onActivate={activateService}
              className="w-full max-w-sm"
            />
          )}
        </AnimatePresence>
      </div>

      {/* Accessible keyboard & touch controls for the five peripheral service nodes */}
      <div
        role="group"
        aria-label="Service nodes"
        className="mt-6 flex flex-wrap items-center justify-center gap-2.5"
      >
        {CONSTELLATION_SERVICES.map((service) => {
          const isActive = hoveredId === service.id;
          return (
            <button
              key={service.id}
              type="button"
              aria-label={`${service.name} service node`}
              aria-expanded={isActive}
              data-service-id={service.destinationId}
              onMouseEnter={() => {
                cancelCloseTimer();
                setHoveredId(service.id);
                syncPreviewAnchor(service.id);
              }}
              onMouseLeave={scheduleClose}
              onFocus={() => {
                cancelCloseTimer();
                setHoveredId(service.id);
                syncPreviewAnchor(service.id);
              }}
              onBlur={scheduleClose}
              onClick={() => activateService(service)}
              className={`inline-flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-xs font-medium tracking-[0.02em] transition-colors focus:outline-none focus-visible:ring-1 focus-visible:ring-[#00D6FF] ${
                isActive
                  ? "border-[#00D6FF]/70 bg-[#0050FF]/20 text-white"
                  : "border-white/10 bg-white/[0.02] text-white/65 hover:border-[#00D6FF]/45 hover:text-white"
              }`}
            >
              <span className="text-[10px] text-[#00D6FF]">{service.index}</span>
              <span>{service.name}</span>
            </button>
          );
        })}
      </div>

      {/* Interaction guidance & graceful destination notice */}
      <div className="mt-4 min-h-[24px] text-center" aria-live="polite">
        {selectedNotice ? (
          <p className="text-xs tracking-[0.04em] text-[#00D6FF]/85">
            {selectedNotice}
          </p>
        ) : (
          <p className="text-xs tracking-[0.08em] text-white/40 uppercase">
            Drag to rotate in 3D · Hover or click any peripheral node
          </p>
        )}
      </div>
    </div>
  );
}

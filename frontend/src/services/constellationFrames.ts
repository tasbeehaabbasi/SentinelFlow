/**
 * Progressive loader and cache for the 100-frame SentinelFlow Page 2
 * constellation animation (`/constellation-frames/ezgif-frame-001.jpg`..`100.jpg`).
 */
import { CONSTELLATION_TOTAL_FRAMES } from "../types/constellation";

const MAX_CONCURRENT_LOADS = 6;

export function constellationFrameUrl(index: number): string {
  const clamped = Math.max(
    0,
    Math.min(CONSTELLATION_TOTAL_FRAMES - 1, Math.trunc(index)),
  );
  const frameNumber = String(clamped + 1).padStart(3, "0");
  return `/constellation-frames/ezgif-frame-${frameNumber}.jpg`;
}

type FrameListener = (loadedIndex: number, initialReady: boolean) => void;

export class ConstellationFrameCache {
  private readonly cache = new Map<number, HTMLImageElement>();
  private readonly inFlight = new Set<number>();
  private readonly failed = new Set<number>();
  private readonly queue: number[] = [];
  private readonly listeners = new Set<FrameListener>();
  private activeLoads = 0;
  private disposed = false;
  private started = false;

  subscribe(listener: FrameListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  startPreload(): void {
    if (this.started || this.disposed) return;
    this.started = true;

    for (let i = 0; i < CONSTELLATION_TOTAL_FRAMES; i += 1) {
      this.queue.push(i);
    }
    this.pumpQueue();
  }

  getBestFrame(index: number): HTMLImageElement | null {
    const clamped = Math.max(
      0,
      Math.min(CONSTELLATION_TOTAL_FRAMES - 1, Math.trunc(index)),
    );
    const exact = this.cache.get(clamped);
    if (exact) return exact;

    for (let offset = 1; offset < CONSTELLATION_TOTAL_FRAMES; offset += 1) {
      const prev = this.cache.get(clamped - offset);
      if (prev) return prev;
      const next = this.cache.get(clamped + offset);
      if (next) return next;
    }
    return null;
  }

  getLoadedCount(): number {
    return this.cache.size;
  }

  dispose(): void {
    this.disposed = true;
    this.queue.length = 0;
    this.listeners.clear();
    this.cache.clear();
    this.inFlight.clear();
  }

  private pumpQueue(): void {
    if (this.disposed) return;
    while (this.activeLoads < MAX_CONCURRENT_LOADS && this.queue.length > 0) {
      const next = this.queue.shift();
      if (next === undefined) break;
      if (this.cache.has(next) || this.inFlight.has(next) || this.failed.has(next)) {
        continue;
      }
      this.loadFrame(next);
    }
  }

  private loadFrame(index: number): void {
    this.activeLoads += 1;
    this.inFlight.add(index);

    const img = new Image();
    img.decoding = "async";

    const finalize = () => {
      this.inFlight.delete(index);
      this.activeLoads = Math.max(0, this.activeLoads - 1);
      this.pumpQueue();
    };

    img.onload = async () => {
      if (this.disposed) {
        finalize();
        return;
      }
      if (typeof img.decode === "function") {
        try {
          await img.decode();
        } catch {
          // Fallback for browsers/jsdom that reject decode() after onload.
        }
      }
      if (this.disposed) {
        finalize();
        return;
      }
      this.cache.set(index, img);
      const initialReady = this.cache.has(0);
      for (const listener of this.listeners) {
        listener(index, initialReady);
      }
      finalize();
    };

    img.onerror = () => {
      this.failed.add(index);
      finalize();
    };

    img.src = constellationFrameUrl(index);
  }
}

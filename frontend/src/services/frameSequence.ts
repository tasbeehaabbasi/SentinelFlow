/**
 * Frame sequence mapping and memory-bounded progressive loader for the
 * 200-frame SentinelFlow sphere animation (`ezgif-frame-001.jpg` .. `200.jpg`).
 */

export const TOTAL_FRAMES = 200;
export const FRAME_WIDTH = 848;
export const FRAME_HEIGHT = 480;
export const FRAME_ASPECT_RATIO = FRAME_WIDTH / FRAME_HEIGHT;

const ANCHOR_STRIDE = 8;
const MAX_CONCURRENT_LOADS = 6;
const DEFAULT_MAX_CACHED_FRAMES = 140;

export function frameUrl(index: number): string {
  const clamped = Math.max(0, Math.min(TOTAL_FRAMES - 1, Math.trunc(index)));
  const frameNumber = String(clamped + 1).padStart(3, "0");
  return `/frames/ezgif-frame-${frameNumber}.jpg`;
}

export function progressToFrameIndex(progress: number): number {
  if (!Number.isFinite(progress)) return 0;
  const clamped = Math.max(0, Math.min(1, progress));
  return Math.round(clamped * (TOTAL_FRAMES - 1));
}

export interface SequenceLoadSnapshot {
  initialReady: boolean;
  loadedCount: number;
  totalCount: number;
  ratio: number;
}

type FrameListener = (snapshot: SequenceLoadSnapshot, loadedIndex?: number) => void;

export class SequenceFrameCache {
  private readonly cache = new Map<number, HTMLImageElement>();
  private readonly inFlight = new Map<number, Promise<HTMLImageElement | null>>();
  private readonly failed = new Set<number>();
  private readonly anchorIndices = new Set<number>();
  private readonly listeners = new Set<FrameListener>();
  private readonly maxCachedFrames: number;
  private readonly queue: number[] = [];
  private activeLoads = 0;
  private targetIndex = 0;
  private disposed = false;
  private started = false;

  constructor(maxCachedFrames = DEFAULT_MAX_CACHED_FRAMES) {
    this.maxCachedFrames = Math.max(32, maxCachedFrames);
    for (let i = 0; i < TOTAL_FRAMES; i += ANCHOR_STRIDE) {
      this.anchorIndices.add(i);
    }
    this.anchorIndices.add(TOTAL_FRAMES - 1);
  }

  subscribe(listener: FrameListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  getSnapshot(): SequenceLoadSnapshot {
    const loadedCount = this.cache.size;
    return {
      initialReady: this.cache.has(0),
      loadedCount,
      totalCount: TOTAL_FRAMES,
      ratio: Math.min(1, loadedCount / TOTAL_FRAMES),
    };
  }

  startPreload(): void {
    if (this.started || this.disposed) return;
    this.started = true;

    // 1. Immediately prioritize frame 0 (initial assembled sphere).
    this.enqueue(0, true);

    // 2. Anchor keyframes across the whole sequence so rapid scrubbing never blanks.
    for (const idx of this.anchorIndices) {
      if (idx !== 0) this.enqueue(idx, false);
    }

    // 3. Initial opening sequence frames (1..24) for immediate scroll start.
    for (let i = 1; i <= 24; i += 1) {
      this.enqueue(i, false);
    }

    // 4. Remaining frames in sequence order.
    for (let i = 25; i < TOTAL_FRAMES; i += 1) {
      this.enqueue(i, false);
    }

    this.pumpQueue();
  }

  prioritizeAround(index: number): void {
    if (this.disposed) return;
    this.targetIndex = Math.max(0, Math.min(TOTAL_FRAMES - 1, Math.trunc(index)));

    // Bring immediate neighborhood [-8 .. +16] to the front of the queue.
    const urgent: number[] = [];
    for (let offset = 0; offset <= 16; offset += 1) {
      const forward = this.targetIndex + offset;
      if (forward < TOTAL_FRAMES) urgent.push(forward);
      if (offset > 0 && offset <= 8) {
        const backward = this.targetIndex - offset;
        if (backward >= 0) urgent.push(backward);
      }
    }

    for (let i = urgent.length - 1; i >= 0; i -= 1) {
      const frame = urgent[i];
      if (!this.cache.has(frame) && !this.inFlight.has(frame) && !this.failed.has(frame)) {
        const existingPos = this.queue.indexOf(frame);
        if (existingPos !== -1) {
          this.queue.splice(existingPos, 1);
        }
        this.queue.unshift(frame);
      }
    }

    this.pumpQueue();
  }

  getBestFrame(index: number): { image: HTMLImageElement; exact: boolean } | null {
    const clamped = Math.max(0, Math.min(TOTAL_FRAMES - 1, Math.trunc(index)));
    const exact = this.cache.get(clamped);
    if (exact) {
      return { image: exact, exact: true };
    }

    // Fallback to nearest loaded frame so the canvas never blanks or flickers.
    let bestImg: HTMLImageElement | null = null;
    let bestDist = Infinity;
    for (const [loadedIdx, img] of this.cache.entries()) {
      const dist = Math.abs(loadedIdx - clamped);
      if (dist < bestDist) {
        bestDist = dist;
        bestImg = img;
      }
    }
    return bestImg ? { image: bestImg, exact: false } : null;
  }

  dispose(): void {
    this.disposed = true;
    this.queue.length = 0;
    this.listeners.clear();
    this.cache.clear();
    this.inFlight.clear();
  }

  private enqueue(index: number, front: boolean): void {
    if (this.cache.has(index) || this.inFlight.has(index) || this.failed.has(index)) {
      return;
    }
    if (this.queue.includes(index)) return;
    if (front) {
      this.queue.unshift(index);
    } else {
      this.queue.push(index);
    }
  }

  private pumpQueue(): void {
    if (this.disposed) return;
    while (this.activeLoads < MAX_CONCURRENT_LOADS && this.queue.length > 0) {
      const nextIndex = this.queue.shift();
      if (nextIndex === undefined) break;
      if (this.cache.has(nextIndex) || this.inFlight.has(nextIndex)) continue;
      this.loadFrame(nextIndex);
    }
  }

  private loadFrame(index: number): void {
    this.activeLoads += 1;
    const promise = new Promise<HTMLImageElement | null>((resolve) => {
      const img = new Image();
      img.decoding = "async";
      img.onload = async () => {
        if (this.disposed) {
          resolve(null);
          return;
        }
        if (typeof img.decode === "function") {
          try {
            await img.decode();
          } catch {
            // Safari/jsdom fallback when decode() rejects after onload.
          }
        }
        if (this.disposed) {
          resolve(null);
          return;
        }
        this.cache.set(index, img);
        this.evictIfNeeded();
        this.notify(index);
        resolve(img);
      };
      img.onerror = () => {
        this.failed.add(index);
        this.notify(undefined);
        resolve(null);
      };
      img.src = frameUrl(index);
    }).finally(() => {
      this.inFlight.delete(index);
      this.activeLoads = Math.max(0, this.activeLoads - 1);
      this.pumpQueue();
    });

    this.inFlight.set(index, promise);
  }

  private evictIfNeeded(): void {
    if (this.cache.size <= this.maxCachedFrames) return;
    // Evict non-anchor frames farthest from the current targetIndex.
    const candidates: Array<[number, number]> = [];
    for (const idx of this.cache.keys()) {
      if (this.anchorIndices.has(idx) || idx === this.targetIndex) continue;
      candidates.push([idx, Math.abs(idx - this.targetIndex)]);
    }
    candidates.sort((a, b) => b[1] - a[1]);
    for (const [idx] of candidates) {
      if (this.cache.size <= this.maxCachedFrames) break;
      this.cache.delete(idx);
    }
  }

  private notify(loadedIndex: number | undefined): void {
    const snap = this.getSnapshot();
    for (const listener of this.listeners) {
      listener(snap, loadedIndex);
    }
  }
}

import { afterEach, describe, expect, it, vi } from "vitest";
import {
  FRAME_HEIGHT,
  FRAME_WIDTH,
  SequenceFrameCache,
  TOTAL_FRAMES,
  frameUrl,
  progressToFrameIndex,
} from "../services/frameSequence";

describe("frameSequence mapping & cache", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("maps 0..1 progress across all 200 sequential frames without skipping bounds", () => {
    expect(TOTAL_FRAMES).toBe(200);
    expect(FRAME_WIDTH).toBe(848);
    expect(FRAME_HEIGHT).toBe(480);

    expect(progressToFrameIndex(-0.5)).toBe(0);
    expect(progressToFrameIndex(0)).toBe(0);
    expect(progressToFrameIndex(0.5)).toBe(100);
    expect(progressToFrameIndex(1)).toBe(199);
    expect(progressToFrameIndex(1.5)).toBe(199);
    expect(progressToFrameIndex(Number.NaN)).toBe(0);

    expect(frameUrl(0)).toBe("/frames/ezgif-frame-001.jpg");
    expect(frameUrl(99)).toBe("/frames/ezgif-frame-100.jpg");
    expect(frameUrl(199)).toBe("/frames/ezgif-frame-200.jpg");
  });

  it("loads frame 0 first, falls back to nearest loaded frame, and bounds cache memory", async () => {
    const requestedUrls: string[] = [];

    class MockImage {
      decoding = "async";
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      private _src = "";

      get src() {
        return this._src;
      }

      set src(val: string) {
        this._src = val;
        requestedUrls.push(val);
        queueMicrotask(() => {
          this.onload?.();
        });
      }

      decode() {
        return Promise.resolve();
      }
    }

    vi.stubGlobal("Image", MockImage);

    const cache = new SequenceFrameCache(48);
    cache.startPreload();

    // Wait for async preload queue to settle across microtasks.
    for (let i = 0; i < 60; i += 1) {
      await Promise.resolve();
    }

    expect(requestedUrls[0]).toBe("/frames/ezgif-frame-001.jpg");
    const snap = cache.getSnapshot();
    expect(snap.initialReady).toBe(true);
    expect(snap.loadedCount).toBeLessThanOrEqual(48);

    // Fallback returns nearest frame without returning null.
    const best = cache.getBestFrame(100);
    expect(best).not.toBeNull();

    cache.dispose();
  });
});

import { postUiEvents } from "../api";
import type { UiEventPayload } from "../types";

export type UiEventInput = Omit<UiEventPayload, "client_seq" | "client_ts_ms">;

const FLUSH_INTERVAL_MS = 5000;
const BATCH_FLUSH_THRESHOLD = 25;
const MAX_QUEUE_PER_CHILD = 200;

class TelemetryQueue {
  private queuesByChild = new Map<string, UiEventPayload[]>();
  private seq = 0;
  private timerId: number | null = null;
  private lifecycleAttached = false;
  private flushing = new Set<string>();

  private ensureStarted(): void {
    if (typeof window === "undefined") return;
    if (this.timerId === null) {
      this.timerId = window.setInterval(() => {
        void this.flushAll(false);
      }, FLUSH_INTERVAL_MS);
    }
    if (!this.lifecycleAttached) {
      this.lifecycleAttached = true;
      document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "hidden") {
          void this.flushAll(true);
        }
      });
      window.addEventListener("pagehide", () => {
        void this.flushAll(true);
      });
    }
  }

  track(childId: string | null | undefined, event: UiEventInput): void {
    if (!childId || !event.session_id || !event.event_type) return;
    this.ensureStarted();

    const fullEvent: UiEventPayload = {
      ...event,
      client_seq: ++this.seq,
      client_ts_ms: Date.now(),
    };

    const existing = this.queuesByChild.get(childId) ?? [];
    if (existing.length >= MAX_QUEUE_PER_CHILD) {
      existing.shift();
    }
    existing.push(fullEvent);
    this.queuesByChild.set(childId, existing);

    if (existing.length >= BATCH_FLUSH_THRESHOLD) {
      void this.flush(childId, false);
    }
  }

  async flushAll(useBeacon = false): Promise<void> {
    const childIds = Array.from(this.queuesByChild.keys());
    await Promise.all(childIds.map((cid) => this.flush(cid, useBeacon)));
  }

  async flush(childId: string, useBeacon = false): Promise<void> {
    const queue = this.queuesByChild.get(childId);
    if (!queue || queue.length === 0) return;

    if (useBeacon && typeof navigator !== "undefined" && navigator.sendBeacon) {
      const batch = queue.splice(0, queue.length);
      try {
        const url = `/api/profiles/${encodeURIComponent(childId)}/events`;
        const blob = new Blob([JSON.stringify({ events: batch })], {
          type: "application/json",
        });
        const queued = navigator.sendBeacon(url, blob);
        if (queued) return;
        // Fall through to fetch keepalive if sendBeacon refused
        queue.unshift(...batch);
      } catch {
        queue.unshift(...batch);
      }
    }

    if (this.flushing.has(childId)) return;
    this.flushing.add(childId);
    const batch = queue.splice(0, 50);
    try {
      await postUiEvents(childId, batch);
    } catch {
      // Non-blocking: requeue up to MAX_QUEUE_PER_CHILD so transient offline isn't fatal
      const current = this.queuesByChild.get(childId) ?? [];
      const merged = [...batch, ...current].slice(-MAX_QUEUE_PER_CHILD);
      this.queuesByChild.set(childId, merged);
    } finally {
      this.flushing.delete(childId);
    }
  }
}

export const telemetry = new TelemetryQueue();

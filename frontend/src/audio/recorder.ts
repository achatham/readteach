import { uploadAudioClip, uploadSessionSnapshot } from "../api";
import { captureElementAsWebpBlob } from "../utils/screenCapture";

export type MicPermissionState = "unknown" | "granted" | "denied" | "unsupported";

type MicListener = (state: MicPermissionState) => void;
type RecordingListener = (active: boolean) => void;

const MIC_STORAGE_KEY = "readquest_mic_granted";
const MIC_PROMPTED_KEY = "readquest_mic_prompted";
const ROLLOVER_SOFT_MS = 180_000;
const ROLLOVER_HARD_MS = 240_000;
const MAX_SESSION_MS = 30 * 60 * 1000;
const IDLE_TIMEOUT_MS = 15 * 60 * 1000;

const OUTBOX_DB_NAME = "readquest_clip_outbox";
const OUTBOX_STORE_NAME = "clips";
const OUTBOX_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

function pickMimeType(): string {
  if (typeof MediaRecorder === "undefined") return "";
  const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4"];
  for (const mime of candidates) {
    try {
      if (MediaRecorder.isTypeSupported(mime)) return mime;
    } catch {
      // continue
    }
  }
  return "";
}

function formatOffset(elapsedMs: number): string {
  const totalSec = Math.max(0, Math.floor(elapsedMs / 1000));
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${m}:${s < 10 ? "0" : ""}${s}`;
}

export interface RecordedClip {
  blob: Blob;
  durationMs: number;
}

export interface SessionRecordingMeta {
  childId: string;
  sessionId: string;
  nodeId: string;
  contextType: "reading_session" | "showtime_session" | "srs_session";
  mode?: "together" | "solo" | "srs";
  initialLabel?: string;
}

interface OutboxClipRecord {
  client_clip_key: string;
  child_id: string;
  session_id: string;
  node_id: string;
  context_type: string;
  expected_text: string;
  duration_ms: number;
  chunk_index: number;
  is_final: boolean;
  segment_start_ms: number;
  segment_end_ms: number;
  mode: string;
  filename: string;
  blob: Blob;
  attempts: number;
  created_at: number;
}

function openOutboxDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  return new Promise((resolve) => {
    try {
      const req = indexedDB.open(OUTBOX_DB_NAME, 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains(OUTBOX_STORE_NAME)) {
          db.createObjectStore(OUTBOX_STORE_NAME, { keyPath: "client_clip_key" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch {
      resolve(null);
    }
  });
}

async function putOutboxRecord(record: OutboxClipRecord): Promise<void> {
  const db = await openOutboxDb();
  if (!db) return;
  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(OUTBOX_STORE_NAME, "readwrite");
      tx.objectStore(OUTBOX_STORE_NAME).put(record);
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
      tx.onerror = () => {
        db.close();
        resolve();
      };
    } catch {
      db.close();
      resolve();
    }
  });
}

async function deleteOutboxRecord(clientClipKey: string): Promise<void> {
  const db = await openOutboxDb();
  if (!db) return;
  await new Promise<void>((resolve) => {
    try {
      const tx = db.transaction(OUTBOX_STORE_NAME, "readwrite");
      tx.objectStore(OUTBOX_STORE_NAME).delete(clientClipKey);
      tx.oncomplete = () => {
        db.close();
        resolve();
      };
      tx.onerror = () => {
        db.close();
        resolve();
      };
    } catch {
      db.close();
      resolve();
    }
  });
}

async function listOutboxRecords(): Promise<OutboxClipRecord[]> {
  const db = await openOutboxDb();
  if (!db) return [];
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(OUTBOX_STORE_NAME, "readonly");
      const req = tx.objectStore(OUTBOX_STORE_NAME).getAll();
      req.onsuccess = () => {
        db.close();
        resolve((req.result as OutboxClipRecord[]) ?? []);
      };
      req.onerror = () => {
        db.close();
        resolve([]);
      };
    } catch {
      db.close();
      resolve([]);
    }
  });
}

function buildClipFormData(record: OutboxClipRecord): FormData {
  const formData = new FormData();
  formData.append("file", record.blob, record.filename);
  formData.append("session_id", record.session_id);
  formData.append("node_id", record.node_id);
  formData.append("context_type", record.context_type);
  formData.append("expected_text", record.expected_text);
  formData.append("duration_ms", String(record.duration_ms));
  formData.append("chunk_index", String(record.chunk_index));
  formData.append("is_final", record.is_final ? "1" : "0");
  formData.append("segment_start_ms", String(record.segment_start_ms));
  formData.append("segment_end_ms", String(record.segment_end_ms));
  formData.append("mode", record.mode);
  formData.append("client_clip_key", record.client_clip_key);
  return formData;
}

class BackgroundRecorder {
  private permission: MicPermissionState = "unknown";
  private listeners = new Set<MicListener>();
  private recListeners = new Set<RecordingListener>();
  private initPromise: Promise<MicPermissionState> | null = null;

  private activeRecorder: MediaRecorder | null = null;
  private activeStream: MediaStream | null = null;
  private activeMeta: SessionRecordingMeta | null = null;
  private activeChunks: Blob[] = [];
  private sessionStartedAt = 0;
  private chunkStartedAt = 0;
  private chunkIndex = 0;
  private activeEvents: string[] = [];
  private lastEventLabel = "";

  private hardRolloverTimer: number | null = null;
  private maxSessionTimer: number | null = null;
  private idleTimer: number | null = null;
  private outboxRetryTimer: number | null = null;
  private onlineListenerAttached = false;

  private sessionSeq = 0;
  private rolloverPromise: Promise<string | null> | null = null;
  private stopPromise: Promise<string | null> | null = null;
  private inFlightUploads = new Set<Promise<string | null>>();
  private capturedSnapshotKeys = new Set<string>();

  private setPermission(next: MicPermissionState): void {
    this.permission = next;
    for (const listener of this.listeners) {
      listener(next);
    }
  }

  private notifyRecording(active: boolean): void {
    for (const listener of this.recListeners) {
      listener(active);
    }
  }

  isRecording(): boolean {
    return this.activeRecorder !== null && this.activeRecorder.state !== "inactive";
  }

  subscribeRecording(listener: RecordingListener): () => void {
    this.recListeners.add(listener);
    listener(this.isRecording());
    return () => {
      this.recListeners.delete(listener);
    };
  }

  private attachOnlineRetryListener(): void {
    if (typeof window === "undefined" || this.onlineListenerAttached) return;
    this.onlineListenerAttached = true;
    window.addEventListener("online", () => {
      void this.flushOutbox();
    });
  }

  async init(): Promise<MicPermissionState> {
    this.attachOnlineRetryListener();
    void this.flushOutbox();

    if (this.initPromise) return this.initPromise;

    this.initPromise = (async () => {
      if (
        typeof navigator === "undefined" ||
        !navigator.mediaDevices?.getUserMedia ||
        typeof MediaRecorder === "undefined"
      ) {
        this.setPermission("unsupported");
        return this.permission;
      }

      try {
        if (navigator.permissions?.query) {
          const status = await navigator.permissions.query({
            name: "microphone" as PermissionName,
          });
          const mapState = (s: PermissionState): MicPermissionState =>
            s === "granted" ? "granted" : s === "denied" ? "denied" : "unknown";
          this.setPermission(mapState(status.state));
          status.addEventListener("change", () => {
            this.setPermission(mapState(status.state));
          });
          return this.permission;
        }
      } catch {
        // Safari / browsers without permissions.query({ name: "microphone" })
      }

      if (window.localStorage?.getItem(MIC_STORAGE_KEY) === "1") {
        this.setPermission("granted");
      }
      return this.permission;
    })();

    return this.initPromise;
  }

  getState(): MicPermissionState {
    return this.permission;
  }

  subscribe(listener: MicListener): () => void {
    this.listeners.add(listener);
    listener(this.permission);
    void this.init();
    return () => {
      this.listeners.delete(listener);
    };
  }

  markPermissionGranted(): void {
    try {
      window.localStorage?.setItem(MIC_STORAGE_KEY, "1");
      window.localStorage?.setItem(MIC_PROMPTED_KEY, "1");
    } catch {
      // ignore storage errors
    }
    this.setPermission("granted");
  }

  async requestPermission(): Promise<MicPermissionState> {
    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      this.setPermission("unsupported");
      return "unsupported";
    }
    try {
      window.localStorage?.setItem(MIC_PROMPTED_KEY, "1");
    } catch {
      // ignore storage errors
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((t) => t.stop());
      try {
        window.localStorage?.setItem(MIC_STORAGE_KEY, "1");
      } catch {
        // ignore
      }
      this.setPermission("granted");
      return "granted";
    } catch {
      this.setPermission("denied");
      return "denied";
    }
  }

  async ensurePermissionOnce(): Promise<MicPermissionState> {
    const state = await this.init();
    if (state !== "unknown") return state;
    try {
      if (window.localStorage?.getItem(MIC_PROMPTED_KEY) === "1") {
        return state;
      }
    } catch {
      // ignore
    }
    return this.requestPermission();
  }

  private clearChunkTimers(): void {
    if (this.hardRolloverTimer !== null) {
      window.clearTimeout(this.hardRolloverTimer);
      this.hardRolloverTimer = null;
    }
  }

  private clearSessionTimers(): void {
    this.clearChunkTimers();
    if (this.maxSessionTimer !== null) {
      window.clearTimeout(this.maxSessionTimer);
      this.maxSessionTimer = null;
    }
    if (this.idleTimer !== null) {
      window.clearTimeout(this.idleTimer);
      this.idleTimer = null;
    }
  }

  private resetIdleTimer(): void {
    if (this.idleTimer !== null) {
      window.clearTimeout(this.idleTimer);
    }
    if (!this.activeMeta) return;
    this.idleTimer = window.setTimeout(() => {
      void this.finishSessionRecording();
    }, IDLE_TIMEOUT_MS);
  }

  private startChunkOnStream(stream: MediaStream, mySeq: number): void {
    if (mySeq !== this.sessionSeq || !this.activeMeta) return;

    const mimeType = pickMimeType();
    const rec = mimeType
      ? new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32000 })
      : new MediaRecorder(stream, { audioBitsPerSecond: 32000 });

    const chunks: Blob[] = [];
    rec.addEventListener("dataavailable", (evt: BlobEvent) => {
      if (evt.data && evt.data.size > 0) {
        chunks.push(evt.data);
      }
    });

    this.activeRecorder = rec;
    this.activeChunks = chunks;
    this.chunkStartedAt = performance.now();
    this.activeEvents = [];
    if (this.lastEventLabel) {
      this.activeEvents.push(`[0:00] ${this.lastEventLabel}`);
    }

    this.clearChunkTimers();
    this.hardRolloverTimer = window.setTimeout(() => {
      void this.rolloverCurrentChunk(mySeq);
    }, ROLLOVER_HARD_MS);

    rec.start(2000);
    this.notifyRecording(true);
  }

  private stopRecorderForBlob(rec: MediaRecorder, chunks: Blob[]): Promise<Blob | null> {
    return new Promise<Blob | null>((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        const mime = rec.mimeType || "audio/webm";
        const built = new Blob(chunks, { type: mime });
        resolve(built.size >= 200 ? built : null);
      };
      if (rec.state === "inactive") {
        done();
        return;
      }
      rec.addEventListener("stop", done, { once: true });
      try {
        rec.stop();
      } catch {
        done();
      }
      window.setTimeout(done, 1200);
    });
  }

  private async uploadOrQueueClip(record: OutboxClipRecord): Promise<string | null> {
    await putOutboxRecord(record);
    try {
      const res = await uploadAudioClip(record.child_id, buildClipFormData(record));
      await deleteOutboxRecord(record.client_clip_key);
      return res.clip_id ?? null;
    } catch (err) {
      console.warn("[recorder] audio clip upload failed, queued in outbox:", err);
      this.scheduleOutboxRetry();
      return null;
    }
  }

  private scheduleOutboxRetry(): void {
    if (typeof window === "undefined" || this.outboxRetryTimer !== null) return;
    this.outboxRetryTimer = window.setTimeout(() => {
      this.outboxRetryTimer = null;
      void this.flushOutbox();
    }, 15_000);
  }

  async flushOutbox(): Promise<void> {
    const records = await listOutboxRecords();
    if (records.length === 0) return;

    const now = Date.now();
    let anyFailed = false;
    for (const rec of records) {
      if (now - rec.created_at > OUTBOX_MAX_AGE_MS || rec.attempts >= 12) {
        await deleteOutboxRecord(rec.client_clip_key);
        continue;
      }
      try {
        await uploadAudioClip(rec.child_id, buildClipFormData(rec));
        await deleteOutboxRecord(rec.client_clip_key);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "";
        console.warn("[recorder] outbox retry failed:", rec.client_clip_key, msg);
        // Drop permanent 4xx errors except 401/403/408/422/429
        if (
          msg.startsWith("HTTP 4") &&
          !msg.startsWith("HTTP 401") &&
          !msg.startsWith("HTTP 403") &&
          !msg.startsWith("HTTP 408") &&
          !msg.startsWith("HTTP 422") &&
          !msg.startsWith("HTTP 429")
        ) {
          await deleteOutboxRecord(rec.client_clip_key);
        } else {
          anyFailed = true;
          await putOutboxRecord({ ...rec, attempts: rec.attempts + 1 });
        }
      }
    }
    if (anyFailed) {
      this.scheduleOutboxRetry();
    }
  }

  private async rolloverCurrentChunk(expectedSeq: number): Promise<string | null> {
    if (this.rolloverPromise) return this.rolloverPromise;
    if (expectedSeq !== this.sessionSeq || !this.activeRecorder || !this.activeStream || !this.activeMeta) {
      return null;
    }

    const work = (async (): Promise<string | null> => {
      if (expectedSeq !== this.sessionSeq || !this.activeRecorder || !this.activeStream || !this.activeMeta) {
        return null;
      }

      const rec = this.activeRecorder;
      const chunks = this.activeChunks;
      const meta = this.activeMeta;
      const stream = this.activeStream;
      const chunkIdx = this.chunkIndex;
      const chunkStart = this.chunkStartedAt;
      const sessionStart = this.sessionStartedAt;
      const timelineText = this.activeEvents.join("\n").slice(0, 3800);

      this.clearChunkTimers();
      this.activeRecorder = null;
      this.activeChunks = [];

      const now = performance.now();
      const segmentStartMs = Math.max(0, Math.round(chunkStart - sessionStart));
      const segmentEndMs = Math.max(segmentStartMs, Math.round(now - sessionStart));
      const durationMs = Math.max(0, Math.round(now - chunkStart));

      const blob = await this.stopRecorderForBlob(rec, chunks);

      // Immediately spin up next chunk on the continuous MediaStream if session is still active
      if (expectedSeq === this.sessionSeq && this.activeMeta) {
        this.chunkIndex = chunkIdx + 1;
        this.startChunkOnStream(stream, expectedSeq);
      }

      if (!blob || durationMs < 400) return null;

      const ext = blob.type.includes("mp4") ? "m4a" : "webm";
      const record: OutboxClipRecord = {
        client_clip_key: `${meta.sessionId}:${chunkIdx}`,
        child_id: meta.childId,
        session_id: meta.sessionId,
        node_id: meta.nodeId,
        context_type: meta.contextType,
        expected_text: timelineText || `${meta.contextType} (${meta.nodeId})`,
        duration_ms: durationMs,
        chunk_index: chunkIdx,
        is_final: false,
        segment_start_ms: segmentStartMs,
        segment_end_ms: segmentEndMs,
        mode: meta.mode ?? "together",
        filename: `session_c${chunkIdx}.${ext}`,
        blob,
        attempts: 0,
        created_at: Date.now(),
      };

      const uploadTask = this.uploadOrQueueClip(record);
      this.inFlightUploads.add(uploadTask);
      try {
        return await uploadTask;
      } finally {
        this.inFlightUploads.delete(uploadTask);
      }
    })();

    this.rolloverPromise = work.finally(() => {
      this.rolloverPromise = null;
    });
    return this.rolloverPromise;
  }

  async startSessionRecording(meta: SessionRecordingMeta): Promise<void> {
    if (this.activeRecorder || this.stopPromise) {
      await this.finishSessionRecording();
    }

    this.attachOnlineRetryListener();
    void this.flushOutbox();

    const mySeq = ++this.sessionSeq;
    const perm = await this.ensurePermissionOnce();
    if (perm !== "granted" || mySeq !== this.sessionSeq) return;

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      if (mySeq !== this.sessionSeq) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }

      this.activeStream = stream;
      this.activeMeta = meta;
      this.sessionStartedAt = performance.now();
      this.chunkIndex = 0;
      this.lastEventLabel = meta.initialLabel?.trim() || "";
      this.activeEvents = [];

      if (this.maxSessionTimer !== null) {
        window.clearTimeout(this.maxSessionTimer);
      }
      this.maxSessionTimer = window.setTimeout(() => {
        void this.finishSessionRecording();
      }, MAX_SESSION_MS);

      this.resetIdleTimer();
      this.startChunkOnStream(stream, mySeq);
    } catch {
      this.cleanupHardware();
    }
  }

  markEvent(label: string): void {
    if (!this.activeRecorder || !this.activeMeta || !label.trim()) return;
    this.resetIdleTimer();

    const clean = label.trim();
    if (clean !== this.lastEventLabel) {
      this.lastEventLabel = clean;
      const stamp = formatOffset(performance.now() - this.chunkStartedAt);
      this.activeEvents.push(`[${stamp}] ${clean}`);
    }

    const chunkElapsed = performance.now() - this.chunkStartedAt;
    if (chunkElapsed >= ROLLOVER_SOFT_MS && !this.rolloverPromise) {
      void this.rolloverCurrentChunk(this.sessionSeq);
    }
  }

  captureScreenSnapshot(
    element: HTMLElement | null,
    opts: {
      childId: string;
      sessionId: string;
      nodeId: string;
      contextType: "reading_session" | "showtime_session" | "srs_session";
      label: string;
      snapshotKey: string;
    }
  ): void {
    if (!element || !opts.childId || !opts.sessionId || !opts.snapshotKey) return;
    if (this.capturedSnapshotKeys.has(opts.snapshotKey)) return;
    this.capturedSnapshotKeys.add(opts.snapshotKey);
    if (this.capturedSnapshotKeys.size > 200) {
      const oldest = this.capturedSnapshotKeys.values().next().value;
      if (oldest) this.capturedSnapshotKeys.delete(oldest);
    }

    const sameSession = this.activeMeta?.sessionId === opts.sessionId;
    const offsetMs =
      sameSession && this.chunkStartedAt > 0
        ? Math.max(0, Math.round(performance.now() - this.chunkStartedAt))
        : 0;
    const chunkIdx = sameSession ? this.chunkIndex : 0;

    const task: Promise<string | null> = (async () => {
      try {
        const captured = await captureElementAsWebpBlob(element);
        if (!captured) return null;
        const formData = new FormData();
        formData.append("file", captured.blob, captured.filename);
        formData.append("session_id", opts.sessionId);
        formData.append("node_id", opts.nodeId);
        formData.append("context_type", opts.contextType);
        formData.append("label", opts.label.slice(0, 480));
        formData.append("offset_ms", String(offsetMs));
        formData.append("chunk_index", String(chunkIdx));
        formData.append("client_snapshot_key", opts.snapshotKey.slice(0, 120));
        const res = await uploadSessionSnapshot(opts.childId, formData);
        return res.snapshot_id ?? null;
      } catch (err) {
        console.warn("[recorder] screen snapshot upload failed:", err);
        return null;
      }
    })();

    this.inFlightUploads.add(task);
    void task.finally(() => {
      this.inFlightUploads.delete(task);
    });
  }

  private cleanupHardware(): void {
    this.clearSessionTimers();
    if (this.activeStream) {
      this.activeStream.getTracks().forEach((t) => t.stop());
      this.activeStream = null;
    }
    this.activeRecorder = null;
    this.activeMeta = null;
    this.activeChunks = [];
    this.notifyRecording(false);
  }

  async finishSessionRecording(): Promise<string | null> {
    if (this.stopPromise) return this.stopPromise;

    const work = (async (): Promise<string | null> => {
      if (this.rolloverPromise) {
        await this.rolloverPromise.catch(() => null);
      }

      this.sessionSeq += 1;

      const rec = this.activeRecorder;
      const stream = this.activeStream;
      const meta = this.activeMeta;
      const chunks = this.activeChunks;
      const chunkIdx = this.chunkIndex;
      const chunkStart = this.chunkStartedAt;
      const sessionStart = this.sessionStartedAt;
      const timelineText = this.activeEvents.join("\n").slice(0, 3800);

      this.clearSessionTimers();
      this.activeRecorder = null;
      this.activeStream = null;
      this.activeMeta = null;
      this.activeChunks = [];
      this.activeEvents = [];
      this.lastEventLabel = "";
      this.notifyRecording(false);

      if (!rec || !meta) {
        if (stream) stream.getTracks().forEach((t) => t.stop());
        return null;
      }

      const blob = await this.stopRecorderForBlob(rec, chunks);
      if (stream) stream.getTracks().forEach((t) => t.stop());

      const now = performance.now();
      const segmentStartMs = Math.max(0, Math.round(chunkStart - sessionStart));
      const segmentEndMs = Math.max(segmentStartMs, Math.round(now - sessionStart));
      const durationMs = Math.max(0, Math.round(now - chunkStart));
      if (!blob || durationMs < 400) return null;

      const ext = blob.type.includes("mp4") ? "m4a" : "webm";
      const record: OutboxClipRecord = {
        client_clip_key: `${meta.sessionId}:${chunkIdx}`,
        child_id: meta.childId,
        session_id: meta.sessionId,
        node_id: meta.nodeId,
        context_type: meta.contextType,
        expected_text: timelineText || `${meta.contextType} (${meta.nodeId})`,
        duration_ms: durationMs,
        chunk_index: chunkIdx,
        is_final: true,
        segment_start_ms: segmentStartMs,
        segment_end_ms: segmentEndMs,
        mode: meta.mode ?? "together",
        filename: `session_c${chunkIdx}.${ext}`,
        blob,
        attempts: 0,
        created_at: Date.now(),
      };

      const uploadTask = this.uploadOrQueueClip(record);
      this.inFlightUploads.add(uploadTask);
      try {
        return await uploadTask;
      } finally {
        this.inFlightUploads.delete(uploadTask);
      }
    })();

    this.stopPromise = work.finally(() => {
      this.stopPromise = null;
    });

    // Wait up to 4s so the clip lands in SQLite before Judge runs, without ever freezing Present Unwrap
    return Promise.race([
      this.stopPromise,
      new Promise<null>((resolve) => window.setTimeout(() => resolve(null), 4000)),
    ]);
  }

  async waitForPendingUpload(): Promise<void> {
    if (this.rolloverPromise) {
      await this.rolloverPromise.catch(() => undefined);
    }
    if (this.stopPromise) {
      await this.stopPromise.catch(() => undefined);
    }
    if (this.inFlightUploads.size > 0) {
      await Promise.allSettled(Array.from(this.inFlightUploads));
    }
  }

  // Legacy wrappers preserved for zero breaking imports
  async openSession(): Promise<void> {
    await this.init();
  }

  closeSession(): void {
    void this.finishSessionRecording();
  }

  async startRecording(): Promise<void> {
    // Session recording runs continuously across LessonRunner / ShowtimeReader
  }

  abort(): void {
    // No-op during continuous session recording
  }

  async stopRecording(): Promise<RecordedClip | null> {
    return null;
  }

  async uploadClip(): Promise<string | null> {
    return null;
  }
}

export const recorder = new BackgroundRecorder();

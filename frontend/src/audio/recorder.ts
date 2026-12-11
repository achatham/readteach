import { uploadAudioClip } from "../api";

export type MicPermissionState = "unknown" | "granted" | "denied" | "unsupported";

type MicListener = (state: MicPermissionState) => void;
type RecordingListener = (active: boolean) => void;

const MIC_STORAGE_KEY = "readquest_mic_granted";
const MIC_PROMPTED_KEY = "readquest_mic_prompted";
const MAX_RECORDING_MS = 5 * 60 * 1000; // 5 minutes max per continuous reading session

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
  initialLabel?: string;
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
  private activeStartedAt = 0;
  private activeEvents: string[] = [];
  private lastEventLabel = "";
  private autoStopTimer: number | null = null;
  private sessionSeq = 0;
  private stopPromise: Promise<string | null> | null = null;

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

  async init(): Promise<MicPermissionState> {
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

  async startSessionRecording(meta: SessionRecordingMeta): Promise<void> {
    // Finish any prior session cleanly before starting a new one
    if (this.activeRecorder || this.stopPromise) {
      await this.finishSessionRecording();
    }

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
      this.activeStream = stream;
      this.activeMeta = meta;
      this.activeChunks = chunks;
      this.activeStartedAt = performance.now();
      this.activeEvents = [];
      this.lastEventLabel = "";
      if (meta.initialLabel) {
        this.markEvent(meta.initialLabel);
      }

      if (this.autoStopTimer !== null) {
        window.clearTimeout(this.autoStopTimer);
      }
      this.autoStopTimer = window.setTimeout(() => {
        void this.finishSessionRecording();
      }, MAX_RECORDING_MS);

      rec.start(2000);
      this.notifyRecording(true);
    } catch {
      this.cleanupHardware();
    }
  }

  markEvent(label: string): void {
    if (!this.activeRecorder || !label.trim()) return;
    const clean = label.trim();
    if (clean === this.lastEventLabel) return;
    this.lastEventLabel = clean;
    const stamp = formatOffset(performance.now() - this.activeStartedAt);
    this.activeEvents.push(`[${stamp}] ${clean}`);
  }

  private cleanupHardware(): void {
    if (this.autoStopTimer !== null) {
      window.clearTimeout(this.autoStopTimer);
      this.autoStopTimer = null;
    }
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
    this.sessionSeq += 1;

    const rec = this.activeRecorder;
    const stream = this.activeStream;
    const meta = this.activeMeta;
    const chunks = this.activeChunks;
    const startedAt = this.activeStartedAt;
    const timelineText = this.activeEvents.join("\n").slice(0, 3800);

    if (this.autoStopTimer !== null) {
      window.clearTimeout(this.autoStopTimer);
      this.autoStopTimer = null;
    }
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

    const work = (async (): Promise<string | null> => {
      const blob = await new Promise<Blob | null>((resolve) => {
        let settled = false;
        const done = () => {
          if (settled) return;
          settled = true;
          if (stream) stream.getTracks().forEach((t) => t.stop());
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

      const durationMs = Math.min(
        MAX_RECORDING_MS,
        Math.max(0, Math.round(performance.now() - startedAt))
      );
      if (!blob || durationMs < 400) return null;

      try {
        const ext = blob.type.includes("mp4") ? "m4a" : "webm";
        const formData = new FormData();
        formData.append("file", blob, `session.${ext}`);
        formData.append("session_id", meta.sessionId);
        formData.append("node_id", meta.nodeId);
        formData.append("context_type", meta.contextType);
        formData.append(
          "expected_text",
          timelineText || `${meta.contextType} (${meta.nodeId})`
        );
        formData.append("duration_ms", String(durationMs));

        const res = await uploadAudioClip(meta.childId, formData);
        return res.clip_id ?? null;
      } catch {
        return null;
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
    if (this.stopPromise) {
      await this.stopPromise.catch(() => undefined);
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

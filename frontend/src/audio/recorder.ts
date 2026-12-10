import { uploadAudioClip } from "../api";

export type MicPermissionState = "unknown" | "granted" | "denied" | "unsupported";

type MicListener = (state: MicPermissionState) => void;

const MIC_STORAGE_KEY = "readquest_mic_granted";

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

export interface RecordedClip {
  blob: Blob;
  durationMs: number;
}

class BackgroundRecorder {
  private permission: MicPermissionState = "unknown";
  private listeners = new Set<MicListener>();
  private sessionStream: MediaStream | null = null;
  private sessionOpen = false;
  private sessionGeneration = 0;
  private recordingGeneration = 0;
  private activeRecorder: MediaRecorder | null = null;
  private activeStopResolver: ((cb: (clip: RecordedClip | null) => void) => void) | null = null;
  private initPromise: Promise<MicPermissionState> | null = null;

  private setPermission(next: MicPermissionState): void {
    this.permission = next;
    for (const listener of this.listeners) {
      listener(next);
    }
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
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      stream.getTracks().forEach((t) => t.stop());
      window.localStorage?.setItem(MIC_STORAGE_KEY, "1");
      this.setPermission("granted");
      return "granted";
    } catch {
      this.setPermission("denied");
      return "denied";
    }
  }

  /**
   * Opens a single shared MediaStream for the duration of a lesson or Showtime session
   * so Android Chrome doesn't renegotiate audio hardware 15 times per lesson.
   */
  async openSession(): Promise<void> {
    this.sessionOpen = true;
    const mySessionGen = ++this.sessionGeneration;
    await this.init();
    if (
      this.permission !== "granted" ||
      !this.sessionOpen ||
      this.sessionGeneration !== mySessionGen
    ) {
      return;
    }
    if (this.sessionStream && this.sessionStream.active) {
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
      if (!this.sessionOpen || this.sessionGeneration !== mySessionGen) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      this.sessionStream = stream;
    } catch {
      // Silent no-op if unavailable
    }
  }

  /**
   * Releases the shared session MediaStream when leaving a lesson or Showtime session.
   */
  closeSession(): void {
    this.sessionOpen = false;
    this.sessionGeneration += 1;
    this.abort();
    if (this.sessionStream) {
      this.sessionStream.getTracks().forEach((t) => t.stop());
      this.sessionStream = null;
    }
  }

  async startRecording(): Promise<void> {
    const myRecGen = ++this.recordingGeneration;
    const mySessionGen = this.sessionGeneration;
    await this.init();
    if (this.permission !== "granted") return;
    if (this.recordingGeneration !== myRecGen || this.sessionGeneration !== mySessionGen) {
      return;
    }

    this.abortRecordingOnly();

    try {
      let stream = this.sessionStream;
      if (!stream || !stream.active) {
        const fresh = await navigator.mediaDevices.getUserMedia({
          audio: {
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: true,
          },
        });
        if (
          this.recordingGeneration !== myRecGen ||
          this.sessionGeneration !== mySessionGen
        ) {
          fresh.getTracks().forEach((t) => t.stop());
          return;
        }
        if (this.sessionOpen) {
          this.sessionStream = fresh;
        }
        stream = fresh;
      }

      if (
        this.recordingGeneration !== myRecGen ||
        this.sessionGeneration !== mySessionGen
      ) {
        if (!this.sessionOpen) {
          stream.getTracks().forEach((t) => t.stop());
        }
        return;
      }

      const mimeType = pickMimeType();
      const rec = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);

      const localChunks: Blob[] = [];
      const startedAt = performance.now();

      rec.addEventListener("dataavailable", (evt: BlobEvent) => {
        if (evt.data && evt.data.size > 0) {
          localChunks.push(evt.data);
        }
      });

      this.activeRecorder = rec;
      this.activeStopResolver = (callbackResolve) => {
        const finish = () => {
          const durationMs = Math.max(0, Math.round(performance.now() - startedAt));
          const mime = rec.mimeType || "audio/webm";
          const blob = new Blob(localChunks, { type: mime });
          if (!this.sessionOpen && this.sessionStream !== stream) {
            stream.getTracks().forEach((t) => t.stop());
          }
          if (blob.size < 128 || durationMs < 120) {
            callbackResolve(null);
          } else {
            callbackResolve({ blob, durationMs });
          }
        };

        if (rec.state === "inactive") {
          finish();
          return;
        }
        rec.addEventListener("stop", finish, { once: true });
        try {
          rec.stop();
        } catch {
          finish();
        }
      };

      rec.start(250);
    } catch {
      this.abortRecordingOnly();
    }
  }

  private abortRecordingOnly(): void {
    const rec = this.activeRecorder;
    this.activeRecorder = null;
    this.activeStopResolver = null;
    try {
      if (rec && rec.state !== "inactive") {
        rec.stop();
      }
    } catch {
      // ignore
    }
  }

  abort(): void {
    this.recordingGeneration += 1;
    this.abortRecordingOnly();
  }

  async stopRecording(): Promise<RecordedClip | null> {
    const rec = this.activeRecorder;
    const stopper = this.activeStopResolver;
    this.activeRecorder = null;
    this.activeStopResolver = null;
    if (!rec || !stopper) return null;

    return new Promise<RecordedClip | null>((resolve) => {
      let done = false;
      const settle = (clip: RecordedClip | null) => {
        if (done) return;
        done = true;
        resolve(clip);
      };
      stopper(settle);
      window.setTimeout(() => settle(null), 400);
    });
  }

  async uploadClip(
    clip: RecordedClip | null,
    params: {
      childId: string;
      sessionId: string;
      nodeId: string;
      contextType: "qa_trial" | "showtime_page";
      expectedText: string;
    }
  ): Promise<string | null> {
    if (!clip) return null;
    try {
      const ext = clip.blob.type.includes("mp4") ? "m4a" : "webm";
      const formData = new FormData();
      formData.append("file", clip.blob, `clip.${ext}`);
      formData.append("session_id", params.sessionId);
      formData.append("node_id", params.nodeId);
      formData.append("context_type", params.contextType);
      formData.append("expected_text", params.expectedText);
      formData.append("duration_ms", String(clip.durationMs));

      const res = await uploadAudioClip(params.childId, formData);
      return res.clip_id ?? null;
    } catch {
      return null;
    }
  }
}

export const recorder = new BackgroundRecorder();

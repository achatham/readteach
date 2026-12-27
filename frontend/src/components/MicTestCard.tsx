import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Mic, MicOff, Square, AlertTriangle, Loader2, Upload } from "lucide-react";
import { uploadAudioClip } from "../api";
import { recorder, type MicPermissionState } from "../audio/recorder";

const TEST_DURATION_MS = 3000;

function pickTestMimeType(): string {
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

interface TestResult {
  localBlobUrl: string;
  playbackUrl: string | null;
  clipId: string | null;
  sizeBytes: number;
  durationMs: number;
  mimeType: string;
  peakLevel: number; // 0..1
  uploadState: "uploading" | "uploaded" | "failed";
  uploadError: string | null;
}

interface MicTestCardProps {
  childId: string;
  onUploaded?: () => void;
}

export const MicTestCard: React.FC<MicTestCardProps> = ({ childId, onUploaded }) => {
  const [micState, setMicState] = useState<MicPermissionState>(() => recorder.getState());
  const [testing, setTesting] = useState(false);
  const [liveLevel, setLiveLevel] = useState(0);
  const [elapsedMs, setElapsedMs] = useState(0);
  const [result, setResult] = useState<TestResult | null>(null);
  const [errorText, setErrorText] = useState<string | null>(null);

  const streamRef = useRef<MediaStream | null>(null);
  const recRef = useRef<MediaRecorder | null>(null);
  const audioCtxRef = useRef<AudioContext | null>(null);
  const rafRef = useRef<number | null>(null);
  const timerRef = useRef<number | null>(null);
  const peakRef = useRef<number>(0);
  const startedAtRef = useRef<number>(0);

  useEffect(() => {
    return recorder.subscribe(setMicState);
  }, []);

  const cleanupHardware = () => {
    if (rafRef.current !== null) {
      window.cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    if (audioCtxRef.current) {
      void audioCtxRef.current.close().catch(() => undefined);
      audioCtxRef.current = null;
    }
    recRef.current = null;
  };

  useEffect(() => {
    return () => {
      cleanupHardware();
    };
  }, []);

  useEffect(() => {
    const url = result?.localBlobUrl;
    return () => {
      if (url) URL.revokeObjectURL(url);
    };
  }, [result?.localBlobUrl]);

  const stopTest = () => {
    const rec = recRef.current;
    if (rec && rec.state !== "inactive") {
      try {
        rec.stop();
      } catch {
        cleanupHardware();
        setTesting(false);
      }
    } else {
      cleanupHardware();
      setTesting(false);
    }
  };

  const uploadTestBlob = async (blob: Blob, durationMs: number, mimeType: string) => {
    const ext = mimeType.includes("mp4") ? "m4a" : "webm";
    const stamp = Date.now();
    const sessionId = `mic_test_${stamp}`;
    const formData = new FormData();
    formData.append("file", blob, `mic_test.${ext}`);
    formData.append("session_id", sessionId);
    formData.append("node_id", "mic_test");
    formData.append("context_type", "qa_trial");
    formData.append("expected_text", "Parent Lab microphone upload test");
    formData.append("duration_ms", String(durationMs));
    formData.append("chunk_index", "0");
    formData.append("is_final", "1");
    formData.append("segment_start_ms", "0");
    formData.append("segment_end_ms", String(durationMs));
    formData.append("mode", "together");
    formData.append("client_clip_key", sessionId);

    try {
      const res = await uploadAudioClip(childId, formData);
      setResult((prev) =>
        prev
          ? {
              ...prev,
              uploadState: "uploaded",
              clipId: res.clip_id ?? null,
              playbackUrl: res.playback_url ?? null,
              uploadError: null,
            }
          : prev
      );
      onUploaded?.();
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setResult((prev) =>
        prev
          ? {
              ...prev,
              uploadState: "failed",
              uploadError: msg,
            }
          : prev
      );
    }
  };

  const startTest = async () => {
    if (testing) return;
    setErrorText(null);
    setResult(null);
    setLiveLevel(0);
    setElapsedMs(0);
    peakRef.current = 0;

    if (
      typeof navigator === "undefined" ||
      !navigator.mediaDevices?.getUserMedia ||
      typeof MediaRecorder === "undefined"
    ) {
      setErrorText("Browser does not support microphone recording (getUserMedia / MediaRecorder).");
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
      streamRef.current = stream;

      // Sync granted status with the shared background recorder so lessons record automatically
      recorder.markPermissionGranted();

      startedAtRef.current = performance.now();

      // Optional live RMS meter via Web Audio
      try {
        const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
        if (AudioCtx) {
          const ctx = new AudioCtx();
          audioCtxRef.current = ctx;
          if (ctx.state === "suspended") {
            void ctx.resume().catch(() => undefined);
          }
          const source = ctx.createMediaStreamSource(stream);
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 512;
          source.connect(analyser);
          const buf = new Uint8Array(analyser.fftSize);
          const tick = () => {
            analyser.getByteTimeDomainData(buf);
            let sumSq = 0;
            for (let i = 0; i < buf.length; i += 1) {
              const v = (buf[i] - 128) / 128;
              sumSq += v * v;
            }
            const rms = Math.sqrt(sumSq / buf.length);
            const scaled = Math.min(1, rms * 4.5);
            if (scaled > peakRef.current) peakRef.current = scaled;
            setLiveLevel(scaled);
            setElapsedMs(Math.min(TEST_DURATION_MS, Math.round(performance.now() - startedAtRef.current)));
            rafRef.current = window.requestAnimationFrame(tick);
          };
          rafRef.current = window.requestAnimationFrame(tick);
        }
      } catch {
        // Meter unavailable; still record normally
      }

      const mimeType = pickTestMimeType();
      const rec = mimeType
        ? new MediaRecorder(stream, { mimeType, audioBitsPerSecond: 32000 })
        : new MediaRecorder(stream, { audioBitsPerSecond: 32000 });
      recRef.current = rec;
      const chunks: Blob[] = [];
      rec.addEventListener("dataavailable", (evt: BlobEvent) => {
        if (evt.data && evt.data.size > 0) chunks.push(evt.data);
      });
      rec.addEventListener(
        "stop",
        () => {
          const durationMs = Math.max(0, Math.round(performance.now() - startedAtRef.current));
          const finalMime = rec.mimeType || mimeType || "audio/webm";
          const blob = new Blob(chunks, { type: finalMime });
          cleanupHardware();
          setTesting(false);
          setLiveLevel(0);
          if (blob.size < 200) {
            setErrorText("Recording produced empty audio (0 bytes). Check mic mute or browser permissions.");
            return;
          }
          setResult({
            localBlobUrl: URL.createObjectURL(blob),
            playbackUrl: null,
            clipId: null,
            sizeBytes: blob.size,
            durationMs,
            mimeType: finalMime,
            peakLevel: peakRef.current,
            uploadState: "uploading",
            uploadError: null,
          });
          void uploadTestBlob(blob, durationMs, finalMime);
        },
        { once: true }
      );

      setTesting(true);
      rec.start(250);
      timerRef.current = window.setTimeout(stopTest, TEST_DURATION_MS);
    } catch (err) {
      cleanupHardware();
      setTesting(false);
      const name = err instanceof Error ? err.name : "Error";
      const msg = err instanceof Error ? err.message : String(err);
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        setMicState("denied");
      }
      setErrorText(`${name}: ${msg}`);
    }
  };

  const badgeStyle =
    micState === "granted"
      ? "bg-emerald-100 text-emerald-800 border-emerald-200"
      : micState === "denied"
        ? "bg-rose-100 text-rose-800 border-rose-200"
        : "bg-amber-100 text-amber-900 border-amber-200";

  const badgeLabel =
    micState === "granted"
      ? "Permission Granted"
      : micState === "denied"
        ? "Permission Blocked"
        : micState === "unsupported"
          ? "Unsupported"
          : "Not Granted Yet";

  const heardSignal = result ? result.peakLevel >= 0.08 : false;
  const audioSrc = result ? result.playbackUrl || result.localBlobUrl : null;

  return (
    <section
      data-testid="mic-test-card"
      className="rounded-2xl border border-stone-200 bg-white px-5 py-4 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="inline-flex items-center gap-1.5 text-sm font-bold text-stone-800">
            {micState === "granted" ? (
              <Mic className="h-4 w-4 text-emerald-600" />
            ) : (
              <MicOff className="h-4 w-4 text-amber-600" />
            )}
            <span>Microphone &amp; Upload Check</span>
          </span>
          <span className={`rounded-full border px-2.5 py-0.5 text-xs font-bold ${badgeStyle}`}>
            {badgeLabel}
          </span>
          <span className="text-xs text-stone-500">
            3s record + upload round-trip test
          </span>
        </div>

        <div className="flex items-center gap-2">
          {!testing ? (
            <button
              type="button"
              disabled={result?.uploadState === "uploading"}
              onClick={() => void startTest()}
              className="tactile-btn inline-flex items-center gap-1.5 rounded-xl bg-stone-900 px-3.5 py-2 text-xs font-bold text-white shadow-sm hover:bg-stone-800 disabled:opacity-60"
            >
              <Mic className="h-3.5 w-3.5" />
              <span>Test Mic &amp; Upload (3s)</span>
            </button>
          ) : (
            <button
              type="button"
              onClick={stopTest}
              className="tactile-btn inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-3.5 py-2 text-xs font-bold text-white shadow-sm hover:bg-rose-700"
            >
              <Square className="h-3.5 w-3.5 fill-white" />
              <span>Stop ({((TEST_DURATION_MS - elapsedMs) / 1000).toFixed(1)}s)</span>
            </button>
          )}
        </div>
      </div>

      {testing && (
        <div className="mt-3 flex items-center gap-3">
          <span className="text-xs font-bold text-rose-600 animate-pulse">
            Listening… say a word!
          </span>
          <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-stone-100">
            <div
              style={{ width: `${Math.max(4, Math.round(liveLevel * 100))}%` }}
              className="h-full rounded-full bg-gradient-to-r from-emerald-400 via-amber-400 to-rose-500 transition-[width] duration-75"
            />
          </div>
        </div>
      )}

      {errorText && (
        <div className="mt-3 flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-800">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
          <span>{errorText}</span>
        </div>
      )}

      {result && (
        <div className="mt-3 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-stone-200 bg-stone-50 px-3.5 py-2.5">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
              {heardSignal ? (
                <span className="inline-flex items-center gap-1 font-bold text-emerald-700">
                  <CheckCircle2 className="h-4 w-4" />
                  Signal detected
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 font-bold text-amber-700">
                  <AlertTriangle className="h-4 w-4" />
                  Very quiet — check mic / mute
                </span>
              )}

              {result.uploadState === "uploading" && (
                <span className="inline-flex items-center gap-1 font-bold text-sky-700">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Uploading to server…
                </span>
              )}

              {result.uploadState === "uploaded" && (
                <span className="inline-flex items-center gap-1 font-bold text-emerald-700">
                  <Upload className="h-3.5 w-3.5" />
                  Uploaded to Cloud Storage
                  {result.clipId ? ` (${result.clipId.slice(0, 8)})` : ""}
                </span>
              )}

              {result.uploadState === "failed" && (
                <span className="inline-flex items-center gap-1 font-bold text-rose-700">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  Upload failed
                </span>
              )}

              <span className="text-stone-500">
                {(result.durationMs / 1000).toFixed(1)}s · {(result.sizeBytes / 1024).toFixed(1)} KB · {result.mimeType}
              </span>
            </div>
            {audioSrc && <audio controls src={audioSrc} className="h-8 max-w-full" />}
          </div>

          {result.uploadState === "failed" && result.uploadError && (
            <div className="flex items-start gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-semibold text-rose-800">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
              <span>Upload error: {result.uploadError} (playing local copy above)</span>
            </div>
          )}
        </div>
      )}
    </section>
  );
};

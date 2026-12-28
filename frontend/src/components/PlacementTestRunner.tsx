import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Award,
  Check,
  Loader2,
  Mic,
  RefreshCw,
  Sparkles,
  Square,
  TrendingDown,
  TrendingUp,
  Volume2,
} from "lucide-react";
import {
  completePlacement,
  getPlacement,
  startPlacement,
  submitPlacementTurn,
} from "../api";
import type {
  PlacementSession,
  PlacementTurn,
  Profile,
} from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";

interface PlacementTestRunnerProps {
  childId: string;
  profile: Profile;
  onExitMap: () => void;
  onPlacementApplied: (updatedProfile: Profile, startNodeId: string) => void;
}

const STARTING_HINTS = [
  {
    id: "beginner",
    title: "Just starting out",
    desc: "Letters & simple 3-letter words (cat, dog, van)",
  },
  {
    id: "some_reading",
    title: "Reads some short words",
    desc: "CVC words & ready for sh / ch / th",
  },
  {
    id: "reading_sentences",
    title: "Reads short sentences",
    desc: "Start near Magic-e (cake, lake, bike)",
  },
];

const SKILL_LABELS: Record<string, string> = {
  cvc_bd: "CVC & b/d Polish",
  sh: "Digraph sh",
  a_e: "Magic-e (a_e)",
  ch: "Digraph ch",
  th: "Digraph th",
  i_e: "Magic-e (i_e)",
  o_e: "Magic-e (o_e & u_e)",
  ck_floss: "ck & Double Endings",
  wh_ng: "wh & -ng",
};

function pickRecorderMimeType(): string {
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

export const PlacementTestRunner: React.FC<PlacementTestRunnerProps> = ({
  childId,
  profile,
  onExitMap,
  onPlacementApplied,
}) => {
  const [loading, setLoading] = useState(true);
  const [session, setSession] = useState<PlacementSession | null>(null);
  const [lastTurn, setLastTurn] = useState<PlacementTurn | null>(null);
  const [readyToFinish, setReadyToFinish] = useState(false);
  const [startingHint, setStartingHint] = useState("some_reading");
  const [busy, setBusy] = useState(false);
  const [busyMessage, setBusyMessage] = useState("");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Audio recording state
  const [recording, setRecording] = useState(false);
  const [recordingMs, setRecordingMs] = useState(0);
  const [recordedBlob, setRecordedBlob] = useState<Blob | null>(null);
  const [recordedUrl, setRecordedUrl] = useState<string | null>(null);
  const [parentRating, setParentRating] = useState<"" | "got_it" | "helped" | "tricky">("");
  const [parentNote, setParentNote] = useState("");

  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const recStartRef = useRef<number>(0);
  const timerRef = useRef<number | null>(null);

  const cleanupRecordingUrl = useCallback((url: string | null) => {
    if (url) {
      try {
        URL.revokeObjectURL(url);
      } catch {
        // ignore
      }
    }
  }, []);

  const stopStream = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearInterval(timerRef.current);
      timerRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
  }, []);

  useEffect(() => {
    return () => {
      stopStream();
      cleanupRecordingUrl(recordedUrl);
    };
  }, [stopStream, cleanupRecordingUrl, recordedUrl]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setErrorMsg(null);
    getPlacement(childId)
      .then((overview) => {
        if (cancelled) return;
        if (overview.active_session) {
          setSession(overview.active_session);
          const turns = overview.active_session.turns ?? [];
          if (turns.length > 0) {
            setLastTurn(turns[turns.length - 1]);
          }
          if (
            overview.active_session.completed_turns >= overview.active_session.target_turns
          ) {
            setReadyToFinish(true);
          }
        } else {
          setSession(null);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setErrorMsg(err instanceof Error ? err.message : "Could not load placement test");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [childId]);

  const handleStart = async (restart = false) => {
    setBusy(true);
    setBusyMessage("Creating your first sentence...");
    setErrorMsg(null);
    try {
      const next = await startPlacement(childId, {
        starting_hint: startingHint,
        target_turns: 6,
        restart,
      });
      setSession(next);
      setLastTurn(null);
      setReadyToFinish(false);
      setRecordedBlob(null);
      cleanupRecordingUrl(recordedUrl);
      setRecordedUrl(null);
      setRecordingMs(0);
      setParentRating("");
      setParentNote("");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not start placement test");
    } finally {
      setBusy(false);
      setBusyMessage("");
    }
  };

  const handleStartRecording = async () => {
    setErrorMsg(null);
    if (!navigator.mediaDevices?.getUserMedia) {
      setErrorMsg("Microphone recording is not available in this browser. You can use the parent rating buttons below.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;
      const mimeType = pickRecorderMimeType();
      const rec = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      chunksRef.current = [];
      rec.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          chunksRef.current.push(ev.data);
        }
      };
      rec.onstop = () => {
        const elapsed = Math.max(0, Math.round(performance.now() - recStartRef.current));
        const blob = new Blob(chunksRef.current, { type: rec.mimeType || "audio/webm" });
        setRecordedBlob(blob);
        setRecordingMs(elapsed);
        cleanupRecordingUrl(recordedUrl);
        setRecordedUrl(URL.createObjectURL(blob));
        stopStream();
        setRecording(false);
      };
      mediaRecorderRef.current = rec;
      recStartRef.current = performance.now();
      setRecordingMs(0);
      setRecordedBlob(null);
      cleanupRecordingUrl(recordedUrl);
      setRecordedUrl(null);
      setRecording(true);
      rec.start();
      timerRef.current = window.setInterval(() => {
        setRecordingMs(Math.round(performance.now() - recStartRef.current));
      }, 150);
    } catch {
      stopStream();
      setRecording(false);
      setErrorMsg("Microphone permission was denied. You can still rate the sentence below!");
    }
  };

  const handleStopRecording = () => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== "inactive") {
      mediaRecorderRef.current.stop();
    } else {
      stopStream();
      setRecording(false);
    }
  };

  const handleSubmitTurn = async () => {
    if (!session) return;
    if (!recordedBlob && !parentRating) {
      setErrorMsg("Please record reading the sentence (or pick a quick parent hint) first.");
      return;
    }
    setBusy(true);
    setBusyMessage("Listening & crafting the next sentence...");
    setErrorMsg(null);
    try {
      const formData = new FormData();
      if (recordedBlob) {
        const ext = recordedBlob.type.includes("mp4") ? "m4a" : "webm";
        formData.append("file", recordedBlob, `placement_${session.completed_turns}.${ext}`);
      }
      formData.append("duration_ms", String(recordingMs));
      if (parentRating) formData.append("parent_rating", parentRating);
      if (parentNote.trim()) formData.append("parent_note", parentNote.trim());

      const res = await submitPlacementTurn(childId, session.session_id, formData);
      setSession(res.session);
      setLastTurn(res.turn);
      setReadyToFinish(res.ready_to_finish);
      setRecordedBlob(null);
      cleanupRecordingUrl(recordedUrl);
      setRecordedUrl(null);
      setRecordingMs(0);
      setParentRating("");
      setParentNote("");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not evaluate this turn");
    } finally {
      setBusy(false);
      setBusyMessage("");
    }
  };

  const handleComplete = async () => {
    if (!session) return;
    setBusy(true);
    setBusyMessage("Saving placement to the reading map...");
    setErrorMsg(null);
    try {
      const res = await completePlacement(childId, session.session_id, true);
      onPlacementApplied(res.profile, res.applied_start_node);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Could not apply placement");
    } finally {
      setBusy(false);
      setBusyMessage("");
    }
  };

  const accentBadge = profile.accent
    ? profile.accent.charAt(0).toUpperCase() + profile.accent.slice(1)
    : null;

  return (
    <div className="safe-area-shell flex h-full w-full flex-col overflow-y-auto bg-gradient-to-br from-sky-100 via-amber-50 to-emerald-100">
      {/* Top Bar */}
      <header className="flex shrink-0 items-center justify-between gap-3 px-5 py-3">
        <button
          type="button"
          onClick={onExitMap}
          className="tactile-btn flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-4 py-2 text-sm font-bold text-slate-700 shadow-md"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Map
        </button>

        <div className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-4 py-1.5 shadow-md">
          <Sparkles className="h-4 w-4 text-amber-500" />
          <span className="text-sm font-extrabold text-slate-800">
            {profile.name}&apos;s Placement Check
          </span>
          {accentBadge && (
            <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-bold text-emerald-800">
              {accentBadge} Accent
            </span>
          )}
        </div>

        <div className="w-28 text-right">
          {session && (
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleStart(true)}
              className="inline-flex items-center gap-1 rounded-full bg-white/80 px-3 py-1.5 text-xs font-bold text-slate-600 hover:bg-white"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Restart
            </button>
          )}
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col items-center justify-center px-4 pb-8 pt-2">
        {loading && (
          <div className="flex flex-col items-center gap-3 rounded-3xl border-4 border-white bg-white/90 p-10 shadow-xl">
            <Loader2 className="h-10 w-10 animate-spin text-sky-500" />
            <p className="text-lg font-bold text-slate-700">Loading placement check...</p>
          </div>
        )}

        {!loading && errorMsg && (
          <div className="mb-4 w-full rounded-2xl border-2 border-rose-200 bg-rose-50 px-4 py-3 text-sm font-semibold text-rose-800">
            {errorMsg}
          </div>
        )}

        {/* Setup Screen */}
        {!loading && !session && (
          <div className="w-full rounded-3xl border-4 border-white bg-white/95 p-7 text-center shadow-2xl">
            <div className="mx-auto mb-3 flex w-fit items-center gap-4">
              <CompanionAvatar
                avatarId={profile.avatar_id}
                equippedProps={profile.equipped_props}
                size="lg"
              />
            </div>
            <h1 className="text-3xl font-extrabold text-slate-800">
              Let&apos;s Find {profile.name}&apos;s Just-Right Spot!
            </h1>
            <p className="mx-auto mt-2 max-w-xl text-base text-slate-600">
              Read a few short sentences aloud. Our reading coach listens to each recording
              {accentBadge ? ` (tuned for an ${accentBadge} accent!)` : ""} and writes the
              next sentence to pinpoint the perfect starting lesson.
            </p>

            <div className="mt-6 grid gap-3 text-left sm:grid-cols-3">
              {STARTING_HINTS.map((hint) => {
                const selected = startingHint === hint.id;
                return (
                  <button
                    key={hint.id}
                    type="button"
                    onClick={() => setStartingHint(hint.id)}
                    className={`rounded-2xl border-2 p-4 transition ${
                      selected
                        ? "border-sky-500 bg-sky-50 shadow-md"
                        : "border-slate-200 bg-slate-50 hover:border-sky-300"
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="font-extrabold text-slate-800">{hint.title}</span>
                      {selected && <Check className="h-4 w-4 text-sky-600" />}
                    </div>
                    <p className="mt-1 text-xs text-slate-600">{hint.desc}</p>
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              disabled={busy}
              onClick={() => void handleStart(false)}
              className="tactile-btn mt-7 inline-flex items-center gap-2 rounded-full border-4 border-white bg-gradient-to-r from-sky-500 to-emerald-500 px-8 py-4 text-xl font-extrabold text-white shadow-xl hover:brightness-105 disabled:opacity-60"
            >
              {busy ? (
                <>
                  <Loader2 className="h-6 w-6 animate-spin" />
                  {busyMessage || "Starting..."}
                </>
              ) : (
                <>
                  Start Placement Adventure
                  <ArrowRight className="h-6 w-6" />
                </>
              )}
            </button>
          </div>
        )}

        {/* Summary / Finish Screen */}
        {!loading && session && readyToFinish && (
          <div className="w-full rounded-3xl border-4 border-white bg-white/95 p-7 shadow-2xl">
            <div className="flex flex-col items-center text-center">
              <div className="mb-3 flex h-16 w-16 items-center justify-center rounded-full bg-amber-100 text-amber-600 shadow-inner">
                <Award className="h-9 w-9" />
              </div>
              <h2 className="text-3xl font-extrabold text-slate-800">
                Awesome Reading, {profile.name}!
              </h2>
              <div className="mt-2 inline-flex items-center gap-2 rounded-full bg-emerald-100 px-4 py-1.5 text-sm font-extrabold text-emerald-800">
                {session.estimated_level_label || `Level ${session.estimated_level ?? session.current_level}`}
              </div>
              <p className="mt-3 max-w-xl text-base text-slate-700">
                {session.summary_text || lastTurn?.evaluation_summary}
              </p>
            </div>

            {Object.keys(session.skill_estimates ?? {}).length > 0 && (
              <div className="mt-6 grid gap-3 sm:grid-cols-2">
                {Object.entries(session.skill_estimates).map(([sid, est]) => {
                  const pct = Math.round((est.mastery_score ?? 0) * 100);
                  return (
                    <div key={sid} className="rounded-2xl border border-slate-200 bg-slate-50 p-3">
                      <div className="flex items-center justify-between text-sm font-bold text-slate-800">
                        <span>{SKILL_LABELS[sid] ?? sid}</span>
                        <span>
                          {pct}% · S{est.scaffold_level}
                        </span>
                      </div>
                      <div className="mt-1.5 h-2.5 w-full overflow-hidden rounded-full bg-slate-200">
                        <div
                          className="h-full rounded-full bg-gradient-to-r from-sky-500 to-emerald-500 transition-all"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      {est.note && <p className="mt-1 text-xs text-slate-600">{est.note}</p>}
                    </div>
                  );
                })}
              </div>
            )}

            {session.phonetic_notes?.length > 0 && (
              <div className="mt-4 rounded-2xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                <p className="font-extrabold">Accent & Phonology Notes:</p>
                <ul className="mt-1 list-disc pl-4">
                  {session.phonetic_notes.map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              </div>
            )}

            <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleComplete()}
                className="tactile-btn inline-flex items-center gap-2 rounded-full border-4 border-white bg-gradient-to-r from-emerald-500 to-sky-500 px-8 py-4 text-lg font-extrabold text-white shadow-xl hover:brightness-105 disabled:opacity-60"
              >
                {busy ? (
                  <>
                    <Loader2 className="h-5 w-5 animate-spin" />
                    Saving...
                  </>
                ) : (
                  <>
                    Apply Placement & Start Reading
                    <ArrowRight className="h-5 w-5" />
                  </>
                )}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setReadyToFinish(false)}
                className="rounded-full border border-slate-300 bg-white px-5 py-3 text-sm font-bold text-slate-700 hover:bg-slate-50"
              >
                Try One More Sentence
              </button>
            </div>
          </div>
        )}

        {/* Active Sentence Screen */}
        {!loading && session && !readyToFinish && (
          <div className="flex w-full flex-col gap-4">
            {/* Progress Row */}
            <div className="flex items-center justify-between px-1">
              <div className="flex items-center gap-2">
                {Array.from({ length: session.target_turns }).map((_, idx) => {
                  const done = idx < session.completed_turns;
                  const active = idx === session.completed_turns;
                  return (
                    <span
                      key={idx}
                      className={`h-3 rounded-full transition-all ${
                        done
                          ? "w-6 bg-emerald-500"
                          : active
                          ? "w-8 bg-sky-500"
                          : "w-3 bg-white/80"
                      }`}
                    />
                  );
                })}
                <span className="ml-2 text-xs font-extrabold text-slate-700">
                  Sentence {session.completed_turns + 1} of ~{session.target_turns}
                </span>
              </div>
              <span className="rounded-full bg-white/90 px-3 py-1 text-xs font-extrabold text-sky-800 shadow-sm">
                {session.current_level_label || `Level ${session.current_level}`}
              </span>
            </div>

            {/* Big Sentence Card */}
            <div className="rounded-3xl border-4 border-white bg-white/95 px-6 py-8 text-center shadow-2xl">
              <p className="text-xs font-extrabold uppercase tracking-wider text-sky-600">
                Read this sentence aloud!
              </p>
              <div
                className="mt-4 flex flex-wrap items-baseline justify-center gap-x-3 gap-y-2 leading-snug"
                data-testid="placement-sentence"
              >
                {(session.current_sentence_tokens &&
                session.current_sentence_tokens.length > 0
                  ? session.current_sentence_tokens
                  : (session.current_sentence || "")
                      .split(/\s+/)
                      .filter(Boolean)
                      .map((w) => ({
                        word: w,
                        word_token: buildFallbackPhonicsWord(w, 0),
                      }))
                ).map((tok, idx) => (
                  <PhonicsWord
                    key={`${idx}-${tok.word}`}
                    wordData={tok.word_token}
                    preset="assessment"
                    size="lg"
                    className="!text-4xl sm:!text-5xl"
                  />
                ))}
              </div>

              {/* Record Button */}
              <div className="mt-8 flex flex-col items-center gap-3">
                {!recording ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleStartRecording()}
                    data-testid="placement-record-btn"
                    className="tactile-btn inline-flex items-center gap-3 rounded-full border-4 border-white bg-gradient-to-r from-rose-500 to-orange-500 px-8 py-4 text-xl font-extrabold text-white shadow-xl hover:brightness-105 disabled:opacity-60"
                  >
                    <Mic className="h-6 w-6" />
                    {recordedBlob ? "Record Again" : "Tap to Record"}
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={handleStopRecording}
                    data-testid="placement-stop-btn"
                    className="tactile-btn inline-flex animate-pulse items-center gap-3 rounded-full border-4 border-white bg-rose-600 px-8 py-4 text-xl font-extrabold text-white shadow-xl"
                  >
                    <Square className="h-5 w-5 fill-current" />
                    Stop ({(recordingMs / 1000).toFixed(1)}s)
                  </button>
                )}

                {recordedUrl && !recording && (
                  <div className="flex items-center gap-2 rounded-full bg-slate-100 px-4 py-1.5">
                    <Volume2 className="h-4 w-4 text-slate-600" />
                    <audio controls src={recordedUrl} className="h-8" />
                  </div>
                )}
              </div>

              {/* Optional Parent Quick Hint */}
              <div className="mt-6 border-t border-slate-100 pt-5">
                <p className="text-xs font-bold uppercase tracking-wide text-slate-500">
                  Optional grown-up hint (also works without mic)
                </p>
                <div className="mt-2.5 flex flex-wrap items-center justify-center gap-2">
                  {(
                    [
                      { id: "got_it", label: "Read it smoothly", active: "bg-emerald-500 text-white border-emerald-500" },
                      { id: "helped", label: "A little help", active: "bg-amber-500 text-white border-amber-500" },
                      { id: "tricky", label: "Tricky", active: "bg-rose-500 text-white border-rose-500" },
                    ] as const
                  ).map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      disabled={busy}
                      onClick={() => setParentRating((prev) => (prev === opt.id ? "" : opt.id))}
                      data-testid={`placement-rating-${opt.id}`}
                      className={`rounded-full border-2 px-4 py-1.5 text-sm font-bold transition ${
                        parentRating === opt.id
                          ? opt.active
                          : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300"
                      }`}
                    >
                      {opt.label}
                    </button>
                  ))}
                </div>

                <input
                  type="text"
                  value={parentNote}
                  onChange={(e) => setParentNote(e.target.value)}
                  placeholder="Optional note (e.g. sounded out 'ship' slowly)"
                  className="mx-auto mt-3 block w-full max-w-md rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700 placeholder:text-slate-400 focus:border-sky-400 focus:outline-none"
                />
              </div>

              {/* Submit Turn Button */}
              <div className="mt-6 flex flex-wrap items-center justify-center gap-3">
                <button
                  type="button"
                  disabled={busy || recording || (!recordedBlob && !parentRating)}
                  onClick={() => void handleSubmitTurn()}
                  data-testid="placement-submit-btn"
                  className="tactile-btn inline-flex items-center gap-2 rounded-full border-4 border-white bg-gradient-to-r from-sky-500 to-indigo-500 px-8 py-3.5 text-lg font-extrabold text-white shadow-xl hover:brightness-105 disabled:opacity-50"
                >
                  {busy ? (
                    <>
                      <Loader2 className="h-5 w-5 animate-spin" />
                      {busyMessage || "Evaluating..."}
                    </>
                  ) : (
                    <>
                      Evaluate & Next Sentence
                      <ArrowRight className="h-5 w-5" />
                    </>
                  )}
                </button>

                {session.completed_turns >= 2 && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => setReadyToFinish(true)}
                    className="rounded-full border border-emerald-300 bg-emerald-50 px-4 py-2.5 text-sm font-bold text-emerald-800 hover:bg-emerald-100"
                  >
                    Finish & Place Now
                  </button>
                )}
              </div>
            </div>

            {/* Parent Evaluation Feedback Card from Previous Turn */}
            {lastTurn && (
              <div className="rounded-2xl border-2 border-white bg-white/85 p-4 text-left shadow-md">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-sm font-extrabold text-slate-800">
                    {lastTurn.difficulty_decision === "harder" ? (
                      <TrendingUp className="h-4 w-4 text-emerald-600" />
                    ) : lastTurn.difficulty_decision === "easier" ? (
                      <TrendingDown className="h-4 w-4 text-amber-600" />
                    ) : (
                      <Sparkles className="h-4 w-4 text-sky-600" />
                    )}
                    Last sentence ({lastTurn.accuracy !== null ? `${Math.round(lastTurn.accuracy * 100)}%` : "—"} · {lastTurn.fluency || "steady"})
                  </div>
                  <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-bold text-slate-600">
                    {lastTurn.used_fallback ? "Offline adaptive" : lastTurn.model_id}
                  </span>
                </div>
                {lastTurn.transcript && (
                  <p className="mt-1 text-xs text-slate-600">
                    <span className="font-bold">Heard:</span> &ldquo;{lastTurn.transcript}&rdquo;
                  </p>
                )}
                <p className="mt-1 text-sm text-slate-700">{lastTurn.evaluation_summary}</p>
                {lastTurn.accent_notes && (
                  <p className="mt-1.5 rounded-lg bg-emerald-50 px-2.5 py-1.5 text-xs font-medium text-emerald-800">
                    <span className="font-bold">Accent note:</span> {lastTurn.accent_notes}
                  </p>
                )}
                {session.current_rationale && (
                  <p className="mt-1.5 text-xs text-sky-800">
                    <span className="font-bold">Next sentence goal:</span> {session.current_rationale}
                  </p>
                )}
              </div>
            )}
          </div>
        )}
      </main>
    </div>
  );
};

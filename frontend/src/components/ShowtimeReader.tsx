import React, { useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Mic,
  Sparkles,
  Theater,
  Volume2,
} from "lucide-react";
import { completeLesson, recordShowtimePage } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
import type { BookDetail, BookPageToken, LessonCompleteResponse, Profile } from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SoundSlider } from "./SoundSlider";

interface ShowtimeReaderProps {
  childId: string;
  sessionId: string;
  nodeId: string;
  book: BookDetail;
  scaffoldLevel: number;
  profile: Profile;
  onExitMap: () => void;
  onCompleted: (completion: LessonCompleteResponse) => void;
}

export const ShowtimeReader: React.FC<ShowtimeReaderProps> = ({
  childId,
  sessionId,
  nodeId,
  book,
  scaffoldLevel,
  profile,
  onExitMap,
  onCompleted,
}) => {
  const [curtainOpen, setCurtainOpen] = useState(false);
  const [pageIdx, setPageIdx] = useState(0);
  const [pageGraded, setPageGraded] = useState(false);
  const [pageRevealed, setPageRevealed] = useState(false);
  const [missedWords, setMissedWords] = useState<string[]>([]);
  const [hasTappedWord, setHasTappedWord] = useState(false);
  const [showMissedPicker, setShowMissedPicker] = useState(false);
  const [submittingFinish, setSubmittingFinish] = useState(false);
  const [trackedWordIdx, setTrackedWordIdx] = useState<number | null>(null);
  const [isRecording, setIsRecording] = useState(false);

  const pendingPageSavesRef = useRef<Promise<unknown>[]>([]);
  const showtimeRecStartedRef = useRef(false);

  const page = book.pages[pageIdx];
  const isLastPage = pageIdx >= book.pages.length - 1;

  useEffect(() => {
    const unsub = recorder.subscribeRecording(setIsRecording);
    return () => {
      unsub();
      if (showtimeRecStartedRef.current) {
        showtimeRecStartedRef.current = false;
        void recorder.finishSessionRecording();
      }
    };
  }, []);

  useEffect(() => {
    if (!curtainOpen) {
      void player.playUrl("/api/media/audio/prompts/showtime_cheer.mp3");
    }
    return () => {
      player.stop();
    };
  }, [curtainOpen]);

  useEffect(() => {
    if (!curtainOpen || !page) return;
    setPageGraded(false);
    setPageRevealed(false);
    setMissedWords([]);
    setHasTappedWord(false);
    setShowMissedPicker(false);
    setTrackedWordIdx(null);

    const label = `Page ${page.page_num}: ${page.text}`;
    if (!showtimeRecStartedRef.current) {
      showtimeRecStartedRef.current = true;
      void recorder.startSessionRecording({
        childId,
        sessionId,
        nodeId,
        contextType: "showtime_session",
        initialLabel: label,
      });
    } else {
      recorder.markEvent(label);
    }
  }, [curtainOpen, pageIdx, page, childId, sessionId, nodeId]);

  const toggleMissedWord = (word: string) => {
    const clean = word.replace(/[^a-zA-Z'-]/g, "").toLowerCase();
    if (!clean) return;
    setMissedWords((prev) =>
      prev.includes(clean) ? prev.filter((w) => w !== clean) : [...prev, clean]
    );
  };

  const handleAdultGrade = (rating: "got_it" | "helped" | "tricky") => {
    if (!page || pageGraded) return;
    // Synchronous picture unlock & sound chime before any async upload/API I/O
    setPageGraded(true);
    setShowMissedPicker(false);
    soundFx.playStarShine();

    const currentPage = page;
    const currentMissed = [...missedWords];
    recorder.markEvent(
      `Graded Page ${currentPage.page_num}: ${rating}${
        currentMissed.length ? ` (missed: ${currentMissed.join(", ")})` : ""
      }`
    );

    const savePromise = (async () => {
      await recordShowtimePage(childId, book.book_id, {
        session_id: sessionId,
        page_num: currentPage.page_num,
        page_text: currentPage.text,
        adult_rating: rating,
        missed_words: currentMissed,
        audio_clip_id: null,
        human_transcript: "",
      }).catch(() => undefined);
    })();

    pendingPageSavesRef.current.push(savePromise);
  };

  const finishStory = async () => {
    player.stop();
    if (submittingFinish) return;
    setSubmittingFinish(true);
    try {
      if (showtimeRecStartedRef.current) {
        showtimeRecStartedRef.current = false;
        await recorder.finishSessionRecording();
      }
      await Promise.allSettled(pendingPageSavesRef.current);
      const completion = await completeLesson(childId, nodeId, sessionId);
      onCompleted(completion);
    } finally {
      setSubmittingFinish(false);
    }
  };

  const handleNextOrFinish = async () => {
    player.stop();
    if (!isLastPage) {
      setPageIdx((i) => i + 1);
      return;
    }
    await finishStory();
  };

  if (!curtainOpen) {
    return (
      <div className="safe-area-shell relative flex h-full w-full flex-col items-center justify-between overflow-hidden bg-gradient-to-b from-[#7f1d1d] via-[#991b1b] to-[#450a0a] p-6 text-center text-white">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-30"
          style={{
            backgroundImage:
              "repeating-linear-gradient(90deg, rgba(0,0,0,0.35) 0px, rgba(0,0,0,0.35) 28px, transparent 28px, transparent 64px)",
          }}
        />

        <div className="relative z-10 flex w-full items-center justify-between">
          <button
            type="button"
            onClick={() => {
              recorder.closeSession();
              onExitMap();
            }}
            aria-label="Back to Map"
            className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl border-2 border-white/40 bg-black/30 px-5 text-lg font-bold text-white"
          >
            <ArrowLeft className="h-6 w-6" />
            <span>Map</span>
          </button>
          <span className="rounded-full bg-amber-400 px-5 py-2 text-lg font-bold text-[#3b0764] shadow">
            {book.title}
          </span>
          <div className="w-24" />
        </div>

        <div className="relative z-10 flex flex-col items-center gap-6">
          <CompanionAvatar
            avatarId={profile.avatar_id}
            equippedProps={profile.equipped_props}
            danceStyle="muppet_wiggle"
            size="xl"
          />

          <div className="max-w-2xl rounded-[2rem] border-4 border-amber-300 bg-[#fffaf2] px-8 py-6 text-[#2a2138] shadow-2xl">
            <div className="mb-2 flex items-center justify-center gap-2 text-rose-600">
              <Theater className="h-8 w-8" />
              <span className="text-xl font-bold uppercase tracking-wide">Showtime!</span>
            </div>
            <h1 className="text-2xl sm:text-4xl font-bold leading-snug">
              Go find a grown-up to hear you read!
            </h1>
          </div>

          <button
            type="button"
            onClick={() => {
              soundFx.playSuccessChime();
              setCurtainOpen(true);
            }}
            className="tactile-btn kid-target flex h-20 items-center gap-3 rounded-full border-4 border-white bg-gradient-to-r from-amber-300 via-yellow-400 to-orange-400 px-12 text-2xl font-bold text-[#2a2138] shadow-2xl"
          >
            <Sparkles className="h-8 w-8" />
            <span>Open Curtain</span>
          </button>
        </div>

        <div className="h-4" />
      </div>
    );
  }

  if (!page) return null;

  const tokens: BookPageToken[] =
    page.tokens && page.tokens.length > 0
      ? page.tokens
      : page.text.split(/\s+/).map((w) => ({
          word: w,
          word_token: buildFallbackPhonicsWord(w, scaffoldLevel),
        }));

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col justify-between gap-2 bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-3 lg:gap-3 lg:p-6">
      <div className="flex items-center justify-between gap-3">
        <button
          type="button"
          onClick={() => {
            if (showtimeRecStartedRef.current) {
              showtimeRecStartedRef.current = false;
              void recorder.finishSessionRecording();
            }
            onExitMap();
          }}
          aria-label="Back to Map"
          className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-4 text-base font-bold text-[#2a2138] shadow"
        >
          <ArrowLeft className="h-5 w-5" />
          <span>Map</span>
        </button>

        <div className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-5 py-2 shadow">
          <span className="text-base font-bold text-[#2a2138]">{book.title}</span>
          <span className="mx-1 text-slate-300">|</span>
          <div className="flex items-center gap-1.5">
            {book.pages.map((p, idx) => (
              <span
                key={p.page_num}
                className={`h-3.5 w-3.5 rounded-full transition-all ${
                  idx === pageIdx
                    ? "scale-125 bg-pink-500 ring-2 ring-pink-200"
                    : idx < pageIdx
                      ? "bg-emerald-400"
                      : "bg-slate-200"
                }`}
              />
            ))}
          </div>
        </div>

        <div className="flex min-w-[5rem] items-center justify-end gap-2 text-sm font-bold text-slate-500">
          <button
            type="button"
            onClick={() => void finishStory()}
            disabled={submittingFinish}
            title="Parent: Declare victory and award reward now"
            className="tactile-btn kid-target flex h-11 items-center gap-1.5 rounded-2xl border-2 border-amber-200 bg-amber-50/95 px-3 text-xs font-bold text-amber-900 shadow disabled:opacity-60"
          >
            <span>{submittingFinish ? "Saving..." : "Finish & Celebrate"}</span>
          </button>
          {isRecording && (
            <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-bold text-rose-700">
              <Mic className="h-3.5 w-3.5 animate-pulse" />
              REC
            </span>
          )}
          <span>
            {pageIdx + 1} / {book.pages.length}
          </span>
          {!isLastPage && (
            <button
              type="button"
              disabled={submittingFinish}
              onClick={() => void finishStory()}
              className="tactile-btn rounded-xl border border-slate-200 bg-white/90 px-3 py-1.5 text-xs font-bold text-slate-600 shadow-sm disabled:opacity-50"
            >
              {submittingFinish ? "Saving..." : "End Story"}
            </button>
          )}
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 items-stretch gap-4 overflow-hidden md:grid-cols-12 lg:gap-5">
        <div className="flex min-h-0 flex-col justify-between overflow-hidden rounded-[2rem] border-4 border-white bg-white/95 p-4 shadow-xl md:col-span-6 lg:p-6">
          <div className="scroll-contain flex min-h-0 flex-1 flex-col justify-center overflow-y-auto py-1">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              {tokens.map((tok, idx) => (
                <PhonicsWord
                  key={`${page.page_num}-${idx}-${tok.word}`}
                  wordData={tok.word_token}
                  autoHintOnS1={true}
                  onWordTap={() => setHasTappedWord(true)}
                  size="lg"
                  className={
                    trackedWordIdx === idx
                      ? "scale-[1.06] rounded-2xl bg-amber-100/95 ring-4 ring-amber-300/90 transition-all duration-150"
                      : "transition-all duration-150"
                  }
                />
              ))}
            </div>

            <div className="mt-3 shrink-0 pb-1.5">
              <SoundSlider
                steps={tokens.length}
                mode="sentence"
                resetKey={`${book.book_id}-${page.page_num}`}
                onProgress={(idx) => setTrackedWordIdx(idx)}
                onComplete={() => setTrackedWordIdx(null)}
              />
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-t-2 border-amber-100 pt-2.5">
            {pageGraded && page.audio_url ? (
              <button
                type="button"
                onClick={() => void player.playUrl(page.audio_url)}
                className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl bg-sky-500 px-5 font-bold text-white shadow"
              >
                <Volume2 className="h-5 w-5" />
                <span>Hear Page</span>
              </button>
            ) : (
              <span className="text-sm font-bold text-slate-400">
                Tap any word for help!
              </span>
            )}

            {pageGraded && (
              <button
                type="button"
                disabled={submittingFinish}
                onClick={() => void handleNextOrFinish()}
                className={`tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl px-7 text-xl font-bold text-white shadow-lg ${
                  pageRevealed
                    ? "bg-gradient-to-r from-emerald-400 to-teal-500 ring-4 ring-emerald-200"
                    : "bg-gradient-to-r from-pink-500 to-amber-500"
                }`}
              >
                <span>
                  {submittingFinish
                    ? "Saving..."
                    : isLastPage
                      ? "Finish Book!"
                      : "Next Page"}
                </span>
                <ArrowRight className="h-6 w-6" />
              </button>
            )}
          </div>
        </div>

        <div className="flex min-h-0 flex-col gap-3 md:col-span-6">
          <ScratchRevealCanvas
            key={page.page_num}
            imageUrl={page.image_url}
            alt={`Page ${page.page_num}`}
            locked={!pageGraded}
            onRevealed={() => setPageRevealed(true)}
            className="min-h-[160px] flex-1"
          />

          <div className="rounded-2xl border-2 border-slate-200/80 bg-white/90 px-4 py-2.5 shadow-md">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs font-bold uppercase tracking-wider text-slate-500">
                Grown-Up Check
              </span>

              <div className="flex flex-wrap items-center gap-2">
                {(hasTappedWord || missedWords.length > 0) && (
                  <button
                    type="button"
                    disabled={pageGraded}
                    onClick={() => setShowMissedPicker((v) => !v)}
                    className="tactile-btn h-12 rounded-xl border border-slate-200 bg-slate-50 px-3 text-xs font-bold text-slate-600 disabled:opacity-50"
                  >
                    {missedWords.length > 0
                      ? `Missed (${missedWords.length})`
                      : "Tag words"}
                  </button>
                )}

                <button
                  type="button"
                  disabled={pageGraded}
                  onClick={() => handleAdultGrade("got_it")}
                  className={`tactile-btn flex h-12 items-center gap-1.5 rounded-xl px-5 text-sm font-bold shadow-sm ${
                    pageGraded
                      ? "bg-emerald-100 text-emerald-700"
                      : "bg-emerald-500 text-white"
                  }`}
                >
                  <CheckCircle2 className="h-4 w-4" />
                  <span>{pageGraded ? "Unlocked!" : "Done!"}</span>
                </button>
              </div>
            </div>

            {showMissedPicker && (
              <div className="mt-2.5 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2">
                {tokens.map((tok, i) => {
                  const clean = tok.word.replace(/[^a-zA-Z'-]/g, "").toLowerCase();
                  if (!clean) return null;
                  const active = missedWords.includes(clean);
                  return (
                    <button
                      key={`${clean}-${i}`}
                      type="button"
                      onClick={() => toggleMissedWord(tok.word)}
                      className={`tactile-btn rounded-lg border px-2.5 py-1 text-xs font-bold ${
                        active
                          ? "border-rose-400 bg-rose-100 text-rose-800"
                          : "border-slate-200 bg-slate-50 text-slate-700"
                      }`}
                    >
                      {tok.word}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

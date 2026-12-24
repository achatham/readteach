import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  HelpCircle,
  Mic,
  Sparkles,
  Star,
  Theater,
  Users,
  Volume2,
  XCircle,
} from "lucide-react";
import { completeLesson, recordShowtimePage } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type {
  BookDetail,
  BookPageToken,
  LessonCompleteResponse,
  Profile,
} from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SoundSlider } from "./SoundSlider";
import {
  countTrackableUnits,
  measureSentenceSliderGeometry,
  type MeasuredSliderGeometry,
} from "../utils/sliderGeometry";

interface ShowtimeReaderProps {
  childId: string;
  sessionId: string;
  nodeId: string;
  book: BookDetail;
  scaffoldLevel: number;
  profile: Profile;
  initialPageIndex?: number;
  onExitMap: () => void;
  onCompleted: (completion: LessonCompleteResponse) => void;
}

interface SentenceLineGroup {
  lineIndex: number;
  tokens: { tok: BookPageToken; globalIdx: number }[];
}

const TURN_HELPER_WORDS = new Set(["a", "is", "in", "the", "and", "on", "at", "to"]);

function cleanWordToken(raw: string): string {
  return raw.replace(/[^a-zA-Z'-]/g, "").toLowerCase();
}

export const ShowtimeReader: React.FC<ShowtimeReaderProps> = ({
  childId,
  sessionId,
  nodeId,
  book,
  scaffoldLevel,
  profile,
  initialPageIndex = 0,
  onExitMap,
  onCompleted,
}) => {
  const safeInitialIdx = Math.max(
    0,
    Math.min(Math.max(0, book.pages.length - 1), initialPageIndex)
  );
  const [curtainOpen, setCurtainOpen] = useState(false);
  const [pageIdx, setPageIdx] = useState(safeInitialIdx);
  const [pageGraded, setPageGraded] = useState(false);
  const [gradedRating, setGradedRating] = useState<"got_it" | "helped" | "tricky" | null>(
    null
  );
  const [pageRevealed, setPageRevealed] = useState(false);
  const [pictureUnlocked, setPictureUnlocked] = useState(false);
  const [missedWords, setMissedWords] = useState<string[]>([]);
  const [showMissedPicker, setShowMissedPicker] = useState(false);
  const [submittingFinish, setSubmittingFinish] = useState(false);
  const [trackedPos, setTrackedPos] = useState<{
    wordIdx: number;
    segmentIdx: number;
  } | null>(null);
  const [spotlightLineIdx, setSpotlightLineIdx] = useState(0);
  const [takeTurns, setTakeTurns] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [sliderGeos, setSliderGeos] = useState<Array<MeasuredSliderGeometry | null>>([]);
  const [completedRows, setCompletedRows] = useState<number[]>([]);

  const pendingPageSavesRef = useRef<Promise<unknown>[]>([]);
  const showtimeRecStartedRef = useRef(false);
  const gradedPagesRef = useRef<Set<number>>(new Set());
  const completedRowsRef = useRef<Set<number>>(new Set());
  const turnRoleRef = useRef<"child" | "parent_turn" | "shared">("child");
  const rowContainerRefs = useRef<Array<HTMLDivElement | null>>([]);
  const wordRefs = useRef<Array<HTMLSpanElement | null>>([]);

  const page = book.pages[pageIdx];
  const isLastPage = pageIdx >= book.pages.length - 1;

  const tokens: BookPageToken[] = useMemo(() => {
    if (!page) return [];
    return page.tokens && page.tokens.length > 0
      ? page.tokens
      : page.text.split(/\s+/).map((w) => ({
          word: w,
          word_token: buildFallbackPhonicsWord(w, scaffoldLevel),
        }));
  }, [page, scaffoldLevel]);

  const sentenceLines: SentenceLineGroup[] = useMemo(() => {
    const groups: SentenceLineGroup[] = [];
    let current: { tok: BookPageToken; globalIdx: number }[] = [];
    tokens.forEach((tok, idx) => {
      current.push({ tok, globalIdx: idx });
      if (/[.!?]["']?$/.test(tok.word) && idx < tokens.length - 1) {
        groups.push({ lineIndex: groups.length, tokens: current });
        current = [];
      }
    });
    if (current.length > 0) {
      groups.push({ lineIndex: groups.length, tokens: current });
    }

    // Split any long sentence into balanced single-line visual rows so each row
    // gets its own aligned SoundSlider directly underneath its words.
    const MAX_WORDS_PER_ROW = 6;
    const rows: SentenceLineGroup[] = [];
    for (const group of groups) {
      const n = group.tokens.length;
      if (n <= MAX_WORDS_PER_ROW) {
        rows.push({ lineIndex: rows.length, tokens: group.tokens });
      } else {
        const numRows = Math.ceil(n / MAX_WORDS_PER_ROW);
        const perRow = Math.ceil(n / numRows);
        for (let i = 0; i < n; i += perRow) {
          rows.push({
            lineIndex: rows.length,
            tokens: group.tokens.slice(i, i + perRow),
          });
        }
      }
    }
    return rows;
  }, [tokens]);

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
      void player.playUrl("/api/media/audio/prompts/together_showtime.mp3");
    }
    return () => {
      player.stop();
    };
  }, [curtainOpen]);

  useEffect(() => {
    if (!curtainOpen || !page) return;
    setPageGraded(false);
    setGradedRating(null);
    setPageRevealed(false);
    setPictureUnlocked(false);
    setMissedWords([]);
    setShowMissedPicker(false);
    setTrackedPos(null);
    setSpotlightLineIdx(0);
    setCompletedRows([]);
    completedRowsRef.current = new Set();
    turnRoleRef.current = takeTurns ? "shared" : "child";

    const label = `Page ${page.page_num}: ${page.text}`;
    if (!showtimeRecStartedRef.current) {
      showtimeRecStartedRef.current = true;
      void recorder.startSessionRecording({
        childId,
        sessionId,
        nodeId,
        contextType: "showtime_session",
        mode: "together",
        initialLabel: label,
      });
    } else {
      recorder.markEvent(label);
    }

    telemetry.track(childId, {
      session_id: sessionId,
      mode: "together",
      node_id: nodeId,
      screen: "showtime",
      event_type: "showtime_page_view",
      target_id: `${book.book_id}_p${page.page_num}`,
      payload: { page_num: page.page_num, page_idx: pageIdx },
    });
  }, [curtainOpen, pageIdx, page, childId, sessionId, nodeId, book.book_id]);

  const fallbackStepCounts = useMemo(
    () => sentenceLines.map((line) => countTrackableUnits(line.tokens.map((t) => t.tok))),
    [sentenceLines]
  );

  // Measure horizontal word & letter spans against each visual row's own SoundSlider rail
  useLayoutEffect(() => {
    wordRefs.current.length = tokens.length;
    rowContainerRefs.current.length = sentenceLines.length;
    const measure = () => {
      if (sentenceLines.length === 0) return;
      const nextGeos = sentenceLines.map((line, rowIdx) => {
        const container = rowContainerRefs.current[rowIdx];
        if (!container) return null;
        const rowWordEls = line.tokens.map(({ globalIdx }) => wordRefs.current[globalIdx] ?? null);
        return measureSentenceSliderGeometry(container, rowWordEls);
      });
      setSliderGeos(nextGeos);
    };

    measure();
    const rafId = window.requestAnimationFrame(measure);
    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready.then(measure).catch(() => undefined);
    }
    const ro =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro) {
      rowContainerRefs.current.forEach((el) => {
        if (el) ro.observe(el);
      });
    }
    window.addEventListener("resize", measure);
    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [curtainOpen, page?.page_num, page?.text, tokens.length, sentenceLines]);

  const autoTagTappedWord = (rawWord: string) => {
    if (pageGraded) return;
    const clean = cleanWordToken(rawWord);
    if (!clean) return;
    setMissedWords((prev) => (prev.includes(clean) ? prev : [...prev, clean]));
  };

  const toggleMissedWord = (word: string) => {
    const clean = cleanWordToken(word);
    if (!clean) return;
    setMissedWords((prev) =>
      prev.includes(clean) ? prev.filter((w) => w !== clean) : [...prev, clean]
    );
  };

  const handleAdultGrade = (rating: "got_it" | "helped" | "tricky") => {
    if (!page || pageGraded) return;
    setPageGraded(true);
    setGradedRating(rating);
    setShowMissedPicker(false);
    gradedPagesRef.current.add(page.page_num);
    soundFx.playStarShine();

    const currentPage = page;
    const currentMissed = [...missedWords];
    const effectiveTurnRole = takeTurns ? "shared" : turnRoleRef.current;

    recorder.markEvent(
      `Graded Page ${currentPage.page_num}: ${rating} (${effectiveTurnRole})${
        currentMissed.length ? ` (missed: ${currentMissed.join(", ")})` : ""
      }`
    );
    telemetry.track(childId, {
      session_id: sessionId,
      mode: "together",
      node_id: nodeId,
      screen: "showtime",
      event_type: "showtime_page_graded",
      target_id: `${book.book_id}_p${currentPage.page_num}`,
      payload: {
        rating,
        missed_words: currentMissed,
        turn_role: effectiveTurnRole,
      },
    });

    const savePromise = (async () => {
      await recordShowtimePage(childId, book.book_id, {
        session_id: sessionId,
        page_num: currentPage.page_num,
        page_text: currentPage.text,
        adult_rating: rating,
        missed_words: currentMissed,
        audio_clip_id: null,
        human_transcript: "",
        turn_role: effectiveTurnRole,
        skipped: false,
      }).catch(() => undefined);
    })();

    pendingPageSavesRef.current.push(savePromise);
  };

  const handleDadRead = () => {
    if (!page?.audio_url) return;
    turnRoleRef.current = takeTurns ? "shared" : "parent_turn";
    soundFx.playTileTap();
    void player.playUrl(page.audio_url);
    telemetry.track(childId, {
      session_id: sessionId,
      mode: "together",
      node_id: nodeId,
      screen: "showtime",
      event_type: "showtime_dad_read",
      target_id: `${book.book_id}_p${page.page_num}`,
    });
  };

  const finishStory = async (mode: "auto" | "effort_reward") => {
    player.stop();
    if (submittingFinish) return;
    setSubmittingFinish(true);
    try {
      if (showtimeRecStartedRef.current) {
        showtimeRecStartedRef.current = false;
        await recorder.finishSessionRecording();
      }
      await Promise.allSettled(pendingPageSavesRef.current);
      const gradedCount = gradedPagesRef.current.size;

      if (mode === "effort_reward") {
        telemetry.track(childId, {
          session_id: sessionId,
          mode: "together",
          node_id: nodeId,
          screen: "showtime",
          event_type: "effort_reward_exit",
          target_id: book.book_id,
          payload: {
            resume_index: pageIdx,
            items_completed: gradedCount,
            items_total: book.pages.length,
          },
        });
      }

      const completion = await completeLesson(childId, nodeId, {
        session_id: sessionId,
        completion_mode: mode,
        resume_index: mode === "effort_reward" ? pageIdx : 0,
        items_completed: gradedCount,
        items_total: book.pages.length,
      });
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
    await finishStory("auto");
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
              <span className="text-xl font-bold uppercase tracking-wide">
                Showtime!
              </span>
            </div>
            <h1 className="text-2xl sm:text-4xl font-bold leading-snug">
              Together Showtime! Ready to read together?
            </h1>
            {safeInitialIdx > 0 && (
              <p className="mt-2 text-sm font-bold text-amber-700">
                Resuming at Page {safeInitialIdx + 1} of {book.pages.length}
              </p>
            )}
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

  const activeLineFromSlider =
    trackedPos !== null
      ? sentenceLines.find((line) =>
          line.tokens.some((item) => item.globalIdx === trackedPos.wordIdx)
        )?.lineIndex ?? spotlightLineIdx
      : spotlightLineIdx;

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col justify-between gap-2 overflow-hidden bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-3 lg:gap-3 lg:p-5">
      <div className="flex items-center justify-between gap-2">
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
          className="tactile-btn kid-target flex h-12 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-4 text-base font-bold text-[#2a2138] shadow lg:h-14"
        >
          <ArrowLeft className="h-5 w-5" />
          <span>Map</span>
        </button>

        <div className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-4 py-1.5 shadow lg:px-5 lg:py-2">
          <span className="text-sm font-bold text-[#2a2138] sm:text-base">
            {book.title}
          </span>
          <span className="mx-1 text-slate-300">|</span>
          <div className="flex items-center gap-1.5">
            {book.pages.map((p, idx) => (
              <span
                key={p.page_num}
                className={`h-3 w-3 rounded-full transition-all lg:h-3.5 lg:w-3.5 ${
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

        <div className="flex items-center justify-end gap-2 text-xs font-bold text-slate-500 sm:text-sm">
          {isRecording && (
            <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-bold text-rose-700">
              <Mic className="h-3.5 w-3.5 animate-pulse" />
              REC
            </span>
          )}
          <span>
            {pageIdx + 1} / {book.pages.length}
          </span>
          <button
            type="button"
            data-testid="finish-celebrate-btn"
            onClick={() => void finishStory("effort_reward")}
            disabled={submittingFinish}
            title="Parent: Celebrate effort & save spot without advancing"
            className="tactile-btn flex h-11 items-center gap-1.5 rounded-xl border border-slate-300 bg-white/85 px-3 text-xs font-bold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-60"
          >
            <Star className="h-3.5 w-3.5 text-amber-500" />
            <span>{submittingFinish ? "Saving..." : "Finish & Celebrate"}</span>
          </button>
        </div>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 items-stretch gap-3 overflow-hidden md:grid-cols-12 lg:gap-5">
        <div className="flex min-h-0 flex-col justify-between overflow-hidden rounded-[2rem] border-4 border-white bg-white/95 p-3 shadow-xl md:col-span-6 lg:p-6">
          <div className="scroll-contain flex min-h-0 flex-1 flex-col justify-center overflow-y-auto py-1">
            <div className="flex w-full flex-col items-stretch gap-3">
              {sentenceLines.map((line, rowIdx) => {
                const isActiveLine =
                  sentenceLines.length === 1 ||
                  activeLineFromSlider === line.lineIndex;
                const rowGeo = sliderGeos[rowIdx] ?? null;
                const rowDone = completedRows.includes(rowIdx);
                const longLine = line.tokens.length >= 6;

                return (
                  <div
                    key={`line-${page.page_num}-${line.lineIndex}`}
                    ref={(el) => {
                      rowContainerRefs.current[rowIdx] = el;
                    }}
                    onClick={() => setSpotlightLineIdx(line.lineIndex)}
                    className={`flex w-full flex-col items-stretch gap-1 rounded-2xl px-2 py-1.5 transition-all duration-200 ${
                      sentenceLines.length > 1
                        ? isActiveLine
                          ? "bg-amber-50/80 opacity-100 ring-2 ring-amber-200/80"
                          : rowDone
                            ? "opacity-85 hover:opacity-100"
                            : "cursor-pointer opacity-55 hover:opacity-85"
                        : ""
                    }`}
                  >
                    <div
                      className={`flex flex-nowrap items-baseline justify-start ${
                        longLine ? "gap-x-1.5" : "gap-x-2"
                      } px-5 pt-1 pb-1`}
                    >
                      {line.tokens.map(({ tok, globalIdx }) => {
                        const clean = cleanWordToken(tok.word);
                        const isParentTurnWord =
                          takeTurns &&
                          (TURN_HELPER_WORDS.has(clean) ||
                            Boolean(tok.word_token?.is_sight_word));
                        const isTracked = trackedPos?.wordIdx === globalIdx;

                        return (
                          <span
                            key={`${page.page_num}-${globalIdx}-${tok.word}`}
                            ref={(el) => {
                              wordRefs.current[globalIdx] = el;
                            }}
                            className={`inline-flex shrink-0 ${
                              isParentTurnWord ? "opacity-55" : ""
                            }`}
                          >
                            <PhonicsWord
                              wordData={tok.word_token}
                              autoHintOnS1={true}
                              prominentSilentE={true}
                              alwaysShowMacron={true}
                              activeSegmentIdx={
                                isTracked ? trackedPos.segmentIdx : null
                              }
                              telemetryContext={{
                                childId,
                                sessionId,
                                mode: "together",
                                nodeId,
                                screen: "showtime",
                              }}
                              onWordTap={(w) => autoTagTappedWord(w.word)}
                              onPhonemeTap={(_, w) => autoTagTappedWord(w.word)}
                              size={longLine ? "md" : "lg"}
                              className={`${
                                longLine
                                  ? "!text-2xl sm:!text-3xl lg:!text-[32px]"
                                  : ""
                              } ${
                                isTracked
                                  ? "rounded-2xl bg-amber-50/95 ring-2 ring-amber-300/90 transition-colors duration-150"
                                  : "transition-colors duration-150"
                              }`}
                            />
                          </span>
                        );
                      })}
                    </div>

                    <div className="shrink-0">
                      <SoundSlider
                        steps={rowGeo?.stepSpans.length ?? fallbackStepCounts[rowIdx] ?? 1}
                        stepSpans={rowGeo?.stepSpans}
                        wordSpans={rowGeo?.wordSpans}
                        mode="sentence"
                        resetKey={`${book.book_id}-${page.page_num}-r${rowIdx}`}
                        onProgress={(idx) => {
                          if (idx === null || !rowGeo?.stepSpans[idx]) {
                            setTrackedPos((prev) =>
                              prev && line.tokens.some((t) => t.globalIdx === prev.wordIdx)
                                ? null
                                : prev
                            );
                            return;
                          }
                          const span = rowGeo.stepSpans[idx];
                          const tokEntry = line.tokens[span.wordIdx];
                          if (!tokEntry) return;
                          setSpotlightLineIdx(line.lineIndex);
                          setTrackedPos({
                            wordIdx: tokEntry.globalIdx,
                            segmentIdx: span.segmentIdx,
                          });
                        }}
                        onComplete={() => {
                          setTrackedPos(null);
                          if (!completedRowsRef.current.has(rowIdx)) {
                            const nextSet = new Set(completedRowsRef.current);
                            nextSet.add(rowIdx);
                            completedRowsRef.current = nextSet;
                            setCompletedRows(Array.from(nextSet));
                            if (nextSet.size >= sentenceLines.length) {
                              setPictureUnlocked(true);
                              telemetry.track(childId, {
                                session_id: sessionId,
                                mode: "together",
                                node_id: nodeId,
                                screen: "showtime",
                                event_type: "sound_slider_complete",
                                target_id: `${book.book_id}_p${page.page_num}`,
                              });
                            } else {
                              const nextIdx = sentenceLines.findIndex(
                                (_, i) => !nextSet.has(i)
                              );
                              if (nextIdx >= 0) {
                                setSpotlightLineIdx(sentenceLines[nextIdx].lineIndex);
                              }
                            }
                          }
                        }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t-2 border-amber-100 pt-2">
            <div className="flex items-center gap-2">
              {page.audio_url && (
                <button
                  type="button"
                  onClick={handleDadRead}
                  className={`tactile-btn flex h-11 items-center gap-1.5 rounded-xl px-3.5 text-xs font-bold shadow-sm sm:text-sm ${
                    pageGraded
                      ? "bg-sky-500 text-white"
                      : "border border-sky-200 bg-sky-50 text-sky-800 hover:bg-sky-100"
                  }`}
                >
                  <Volume2 className="h-4 w-4" />
                  <span>{pageGraded ? "Hear Page" : "Dad Read 🔊"}</span>
                </button>
              )}

              <button
                type="button"
                aria-pressed={takeTurns}
                onClick={() => {
                  const next = !takeTurns;
                  setTakeTurns(next);
                  turnRoleRef.current = next ? "shared" : "child";
                  telemetry.track(childId, {
                    session_id: sessionId,
                    mode: "together",
                    node_id: nodeId,
                    screen: "showtime",
                    event_type: "take_turns_toggle",
                    payload: { active: next, page_num: page.page_num },
                  });
                }}
                className={`tactile-btn flex h-11 items-center gap-1.5 rounded-xl border px-3 text-xs font-bold shadow-sm ${
                  takeTurns
                    ? "border-indigo-300 bg-indigo-100 text-indigo-900"
                    : "border-slate-200 bg-slate-50 text-slate-600"
                }`}
              >
                <Users className="h-3.5 w-3.5" />
                <span>Take Turns</span>
              </button>
            </div>

            {pageGraded ? (
              <button
                type="button"
                disabled={submittingFinish}
                onClick={() => void handleNextOrFinish()}
                className={`tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl px-6 text-lg font-bold text-white shadow-lg lg:h-16 lg:px-7 lg:text-xl ${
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
                <ArrowRight className="h-5 w-5 lg:h-6 lg:w-6" />
              </button>
            ) : (
              <span className="text-xs font-bold text-slate-400">
                Tap any word for help!
              </span>
            )}
          </div>
        </div>

        <div className="flex min-h-0 flex-col gap-2 md:col-span-6 lg:gap-3">
          <ScratchRevealCanvas
            key={page.page_num}
            imageUrl={page.image_url}
            alt={`Page ${page.page_num}`}
            locked={!pageGraded && !pictureUnlocked}
            onRevealed={() => {
              setPageRevealed(true);
              telemetry.track(childId, {
                session_id: sessionId,
                mode: "together",
                node_id: nodeId,
                screen: "showtime",
                event_type: "scratch_reveal_complete",
                target_id: `${book.book_id}_p${page.page_num}`,
              });
            }}
            className="min-h-[160px] flex-1"
          />

          <div className="shrink-0 rounded-2xl border-2 border-slate-200/80 bg-white/95 px-3 py-2 shadow-md">
            <div className="flex flex-wrap items-center justify-between gap-1.5">
              <button
                type="button"
                disabled={pageGraded}
                onClick={() => setShowMissedPicker((v) => !v)}
                className="tactile-btn flex h-10 items-center gap-1 rounded-xl border border-slate-200 bg-slate-50 px-2.5 text-xs font-bold text-slate-700 disabled:opacity-50"
              >
                <span>Tag words</span>
                {missedWords.length > 0 && (
                  <span className="rounded-full bg-rose-100 px-1.5 py-0.5 text-[10px] font-bold text-rose-700">
                    {missedWords.length}
                  </span>
                )}
              </button>

              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={pageGraded}
                  onClick={() => handleAdultGrade("got_it")}
                  className={`tactile-btn flex h-10 items-center gap-1 rounded-xl px-3 text-xs font-bold shadow-sm sm:px-3.5 sm:text-sm ${
                    gradedRating === "got_it"
                      ? "bg-emerald-600 text-white ring-2 ring-emerald-200"
                      : pageGraded
                        ? "bg-emerald-50 text-emerald-700 opacity-60"
                        : "bg-emerald-500 text-white"
                  }`}
                >
                  <CheckCircle2 className="h-4 w-4" />
                  <span>Got it</span>
                </button>

                <button
                  type="button"
                  disabled={pageGraded}
                  onClick={() => handleAdultGrade("helped")}
                  className={`tactile-btn flex h-10 items-center gap-1 rounded-xl px-3 text-xs font-bold shadow-sm sm:px-3.5 sm:text-sm ${
                    gradedRating === "helped"
                      ? "bg-amber-600 text-white ring-2 ring-amber-200"
                      : pageGraded
                        ? "bg-amber-50 text-amber-800 opacity-60"
                        : "bg-amber-500 text-white"
                  }`}
                >
                  <HelpCircle className="h-4 w-4" />
                  <span>Helped</span>
                </button>

                <button
                  type="button"
                  disabled={pageGraded}
                  onClick={() => handleAdultGrade("tricky")}
                  className={`tactile-btn flex h-10 items-center gap-1 rounded-xl px-3 text-xs font-bold shadow-sm sm:px-3.5 sm:text-sm ${
                    gradedRating === "tricky"
                      ? "bg-rose-600 text-white ring-2 ring-rose-200"
                      : pageGraded
                        ? "bg-rose-50 text-rose-700 opacity-60"
                        : "bg-rose-500 text-white"
                  }`}
                >
                  <XCircle className="h-4 w-4" />
                  <span>Tricky</span>
                </button>
              </div>
            </div>

            {showMissedPicker && (
              <div className="mt-2 flex flex-wrap gap-1.5 border-t border-slate-100 pt-2">
                {tokens.map((tok, i) => {
                  const clean = cleanWordToken(tok.word);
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

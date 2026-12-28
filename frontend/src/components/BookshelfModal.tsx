import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Lock,
  Search,
  Sparkles,
  Volume2,
  X,
} from "lucide-react";
import { getBook, getBooks } from "../api";
import { player } from "../audio/player";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type { BookDetail, BookPageToken, BookSummary } from "../types";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SoundSlider } from "./SoundSlider";
import {
  countTrackableUnits,
  measureSentenceSliderGeometry,
  type MeasuredSliderGeometry,
} from "../utils/sliderGeometry";

interface BookshelfModalProps {
  childId: string;
  initialBooks: BookSummary[];
  onClose: () => void;
}

/** Intentional Bookshelf difference vs Showtime: allow tapping any word for Read-Along & Word Hunt. */
const BOOKSHELF_WORD_CONFIG = { allowWordTap: true } as const;

const SKIP_HUNT_WORDS = new Set([
  "a",
  "an",
  "the",
  "is",
  "in",
  "on",
  "at",
  "to",
  "and",
  "of",
  "it",
  "up",
  "has",
  "pip",
  "gus",
  "pam",
  "mim",
]);

function cleanWord(raw: string): string {
  return raw.replace(/[^a-zA-Z'-]/g, "").toLowerCase();
}

function pickWordHuntTarget(tokens: BookPageToken[]): {
  word: string;
  audioUrl: string | null;
} | null {
  const candidates = tokens
    .map((t) => ({
      clean: cleanWord(t.word),
      isSight: Boolean(t.word_token?.is_sight_word),
      audioUrl: t.word_token?.audio_url ?? null,
    }))
    .filter((c) => c.clean.length >= 3 && !SKIP_HUNT_WORDS.has(c.clean));

  const preferred =
    candidates.find((c) => !c.isSight && c.audioUrl) ??
    candidates.find((c) => c.audioUrl) ??
    candidates[0];
  if (!preferred) return null;
  return { word: preferred.clean, audioUrl: preferred.audioUrl };
}

export const BookshelfModal: React.FC<BookshelfModalProps> = ({
  childId,
  initialBooks,
  onClose,
}) => {
  const [books, setBooks] = useState<BookSummary[]>(initialBooks);
  const [activeBook, setActiveBook] = useState<BookDetail | null>(null);
  const [pageIdx, setPageIdx] = useState(0);
  const [scratchMode, setScratchMode] = useState(false);
  const [loadingBook, setLoadingBook] = useState(false);
  const [trackedPos, setTrackedPos] = useState<{
    wordIdx: number;
    segmentIdx: number | null;
  } | null>(null);
  const [spotlightLineIdx, setSpotlightLineIdx] = useState(0);
  const [karaokeActive, setKaraokeActive] = useState(false);
  const [huntFound, setHuntFound] = useState(false);
  const [lockedNudge, setLockedNudge] = useState<string | null>(null);
  const [wobbleBookId, setWobbleBookId] = useState<string | null>(null);
  const [sliderGeo, setSliderGeo] = useState<MeasuredSliderGeometry | null>(null);

  const sessionIdRef = useRef<string>(`bookshelf-${Date.now()}`);
  const sliderContainerRef = useRef<HTMLDivElement | null>(null);
  const wordRefs = useRef<Array<HTMLSpanElement | null>>([]);

  useEffect(() => {
    void getBooks(childId)
      .then((list) => {
        if (list.length > 0) setBooks(list);
      })
      .catch(() => undefined);
    return () => {
      player.stop();
    };
  }, [childId]);

  const handleOpenBook = async (book: BookSummary) => {
    if (!book.unlocked) {
      soundFx.playOopsTone();
      setWobbleBookId(book.book_id);
      setLockedNudge(
        `Play Unit ${book.unit}'s Showtime story together on the trail to unlock "${book.title}"!`
      );
      window.setTimeout(() => {
        setWobbleBookId((prev) => (prev === book.book_id ? null : prev));
      }, 500);
      telemetry.track(childId, {
        session_id: sessionIdRef.current,
        mode: "bookshelf",
        screen: "bookshelf",
        event_type: "bookshelf_locked_tap",
        target_id: book.book_id,
      });
      return;
    }
    setLockedNudge(null);
    soundFx.playTileTap();
    setLoadingBook(true);
    try {
      const detail = await getBook(book.book_id, childId);
      setActiveBook(detail);
      setPageIdx(0);
      setTrackedPos(null);
      setSpotlightLineIdx(0);
      setKaraokeActive(false);
      setHuntFound(false);
      telemetry.track(childId, {
        session_id: sessionIdRef.current,
        mode: "bookshelf",
        screen: "bookshelf",
        event_type: "bookshelf_open_book",
        target_id: book.book_id,
      });
    } finally {
      setLoadingBook(false);
    }
  };

  const page = activeBook ? activeBook.pages[pageIdx] ?? null : null;

  const tokens: BookPageToken[] = useMemo(() => {
    if (!page) return [];
    return page.tokens && page.tokens.length > 0
      ? page.tokens
      : page.text.split(/\s+/).map((w) => ({
          word: w,
          word_token: buildFallbackPhonicsWord(w, 2),
        }));
  }, [page]);

  const sentenceLines = useMemo(() => {
    const groups: {
      lineIndex: number;
      tokens: { tok: BookPageToken; globalIdx: number }[];
    }[] = [];
    let cur: { tok: BookPageToken; globalIdx: number }[] = [];
    tokens.forEach((tok, idx) => {
      cur.push({ tok, globalIdx: idx });
      if (/[.!?]["']?$/.test(tok.word) && idx < tokens.length - 1) {
        groups.push({ lineIndex: groups.length, tokens: cur });
        cur = [];
      }
    });
    if (cur.length > 0) {
      groups.push({ lineIndex: groups.length, tokens: cur });
    }
    return groups;
  }, [tokens]);

  const huntTarget = useMemo(() => pickWordHuntTarget(tokens), [tokens]);

  const tokenTimeBounds = useMemo(() => {
    const weights = tokens.map((t) => {
      const len = cleanWord(t.word).length;
      const pause = /[.!?]["']?$/.test(t.word) ? 3.5 : /,$/.test(t.word) ? 1.5 : 0;
      return Math.max(2, len + 1.5 + pause);
    });
    const total = weights.reduce((acc, w) => acc + w, 0) || 1;
    let running = 0;
    return weights.map((w) => {
      const start = running / total;
      running += w;
      const end = running / total;
      return { start, end };
    });
  }, [tokens]);

  const fallbackStepCount = useMemo(() => countTrackableUnits(tokens), [tokens]);

  useEffect(() => {
    setTrackedPos(null);
    setSpotlightLineIdx(0);
    setKaraokeActive(false);
    setHuntFound(false);
  }, [activeBook?.book_id, pageIdx]);

  useLayoutEffect(() => {
    wordRefs.current.length = tokens.length;
    const measure = () => {
      const container = sliderContainerRef.current;
      if (!container || tokens.length === 0) return;
      const geo = measureSentenceSliderGeometry(container, wordRefs.current);
      setSliderGeo(geo);
    };

    measure();
    const rafId = window.requestAnimationFrame(measure);
    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready.then(measure).catch(() => undefined);
    }
    const container = sliderContainerRef.current;
    const ro =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro && container) ro.observe(container);
    window.addEventListener("resize", measure);
    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [activeBook?.book_id, pageIdx, page?.text, tokens.length]);

  const handleReadAlong = () => {
    if (!page?.audio_url || !activeBook) return;
    setKaraokeActive(true);
    telemetry.track(childId, {
      session_id: sessionIdRef.current,
      mode: "bookshelf",
      screen: "bookshelf_reader",
      event_type: "bookshelf_read_along",
      target_id: `${activeBook.book_id}_p${page.page_num}`,
    });

    void player
      .playUrl(page.audio_url, {
        onProgress: (frac) => {
          const idx = tokenTimeBounds.findIndex(
            (b) => frac >= b.start && frac <= b.end
          );
          if (idx >= 0) {
            setTrackedPos({ wordIdx: idx, segmentIdx: null });
          }
        },
      })
      .finally(() => {
        setKaraokeActive(false);
        setTrackedPos(null);
      });
  };

  if (activeBook) {
    const activeLineFromTracking =
      trackedPos !== null
        ? sentenceLines.find((line) =>
            line.tokens.some((item) => item.globalIdx === trackedPos.wordIdx)
          )?.lineIndex ?? spotlightLineIdx
        : spotlightLineIdx;

    return (
      <div
        role="dialog"
        aria-modal="true"
        aria-label={activeBook.title}
        className="safe-area-shell fixed inset-0 z-50 flex flex-col justify-between gap-2 bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-3 lg:gap-3 lg:p-6"
      >
        <div className="flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => {
              player.stop();
              setActiveBook(null);
            }}
            className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl border-2 border-white bg-white px-5 font-bold text-[#2a2138] shadow"
          >
            <ArrowLeft className="h-5 w-5" />
            <span>Bookshelf</span>
          </button>

          <h2 className="text-xl font-bold text-[#2a2138]">{activeBook.title}</h2>

          <button
            type="button"
            onClick={() => setScratchMode((v) => !v)}
            className={`tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl border-2 border-white px-4 text-sm font-bold shadow ${
              scratchMode ? "bg-pink-500 text-white" : "bg-white text-purple-700"
            }`}
          >
            <Sparkles className="h-5 w-5" />
            <span>{scratchMode ? "Scratch On" : "Magic Scratch"}</span>
          </button>
        </div>

        {page && (
          <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-hidden md:grid-cols-12 lg:gap-5">
            <div className="flex min-h-0 flex-col justify-between overflow-hidden rounded-[2rem] border-4 border-white bg-white/95 p-4 shadow-xl md:col-span-6 lg:p-6">
              {/* Optional playful Word Hunt pill */}
              {huntTarget && (
                <div className="mb-2 flex shrink-0 items-center justify-center">
                  <button
                    type="button"
                    onClick={() => {
                      if (huntTarget.audioUrl) {
                        void player.playUrl(huntTarget.audioUrl);
                      }
                    }}
                    className={`tactile-btn flex items-center gap-2 rounded-full border-2 px-4 py-1 text-sm font-bold shadow-sm transition-all ${
                      huntFound
                        ? "border-emerald-300 bg-emerald-100 text-emerald-800"
                        : "border-amber-200 bg-amber-50 text-amber-900"
                    }`}
                  >
                    {huntFound ? (
                      <>
                        <Sparkles className="h-4 w-4 text-emerald-600" />
                        <span>Found &lsquo;{huntTarget.word}&rsquo;!</span>
                      </>
                    ) : (
                      <>
                        <Search className="h-4 w-4 text-amber-600" />
                        <span>Word Hunt: Find &lsquo;{huntTarget.word}&rsquo;!</span>
                      </>
                    )}
                  </button>
                </div>
              )}

              <div className="scroll-contain flex min-h-0 flex-1 flex-col overflow-y-auto py-1">
                <div
                  ref={sliderContainerRef}
                  className="my-auto inline-flex max-w-full flex-col items-stretch gap-2"
                >
                  <div className="flex flex-col gap-2">
                    {sentenceLines.map((line) => {
                      const isSpotlight =
                        sentenceLines.length === 1 ||
                        activeLineFromTracking === line.lineIndex;
                      const longLine = line.tokens.length >= 7;

                      return (
                        <div
                          key={`bline-${page.page_num}-${line.lineIndex}`}
                          onClick={() => setSpotlightLineIdx(line.lineIndex)}
                          className={`flex flex-wrap items-baseline gap-x-2 gap-y-1.5 rounded-2xl px-7 py-1 transition-all duration-200 ${
                            sentenceLines.length > 1
                              ? isSpotlight
                                ? "bg-amber-50/80 opacity-100 ring-2 ring-amber-200/80"
                                : "cursor-pointer opacity-45 hover:opacity-80"
                              : ""
                          }`}
                        >
                          {line.tokens.map(({ tok, globalIdx }) => {
                            const isTracked = trackedPos?.wordIdx === globalIdx;
                            const isFoundHunt =
                              huntFound &&
                              huntTarget &&
                              cleanWord(tok.word) === huntTarget.word;

                            return (
                              <span
                                key={`${page.page_num}-${globalIdx}-${tok.word}`}
                                ref={(el) => {
                                  wordRefs.current[globalIdx] = el;
                                }}
                                className="inline-flex"
                              >
                                <PhonicsWord
                                  wordData={tok.word_token}
                                  preset="reading"
                                  config={BOOKSHELF_WORD_CONFIG}
                                  activeSegmentIdx={
                                    isTracked ? trackedPos.segmentIdx : null
                                  }
                                  telemetryContext={{
                                    childId,
                                    sessionId: sessionIdRef.current,
                                    mode: "bookshelf",
                                    screen: "bookshelf_reader",
                                  }}
                                  onWordTap={(w) => {
                                    if (
                                      huntTarget &&
                                      !huntFound &&
                                      cleanWord(w.word) === huntTarget.word
                                    ) {
                                      setHuntFound(true);
                                      soundFx.playSuccessChime();
                                      telemetry.track(childId, {
                                        session_id: sessionIdRef.current,
                                        mode: "bookshelf",
                                        screen: "bookshelf_reader",
                                        event_type: "bookshelf_word_hunt_found",
                                        target_id: huntTarget.word,
                                      });
                                    }
                                  }}
                                  size={longLine ? "md" : "lg"}
                                  className={`${
                                    longLine
                                      ? "!text-xl sm:!text-2xl lg:!text-[30px]"
                                      : ""
                                  } ${
                                    isTracked
                                      ? "rounded-2xl bg-amber-50/95 ring-2 ring-amber-300/90 transition-colors duration-150"
                                      : isFoundHunt
                                        ? "rounded-2xl bg-emerald-100 ring-2 ring-emerald-300 transition-colors duration-150"
                                        : "transition-colors duration-150"
                                  }`}
                                />
                              </span>
                            );
                          })}
                        </div>
                      );
                    })}
                  </div>

                  <div className="shrink-0 pb-1.5">
                    <SoundSlider
                      steps={sliderGeo?.stepSpans.length ?? fallbackStepCount}
                      stepSpans={sliderGeo?.stepSpans}
                      wordSpans={sliderGeo?.wordSpans}
                      mode="sentence"
                      resetKey={`${activeBook.book_id}-${page.page_num}`}
                      onProgress={(idx) => {
                        if (idx === null || !sliderGeo?.stepSpans[idx]) {
                          setTrackedPos(null);
                          return;
                        }
                        const span = sliderGeo.stepSpans[idx];
                        setTrackedPos({
                          wordIdx: span.wordIdx,
                          segmentIdx: span.segmentIdx,
                        });
                      }}
                      onComplete={() => setTrackedPos(null)}
                    />
                  </div>
                </div>
              </div>

              <div className="flex shrink-0 items-center justify-between gap-3 border-t-2 border-amber-100 pt-2.5">
                <button
                  type="button"
                  disabled={pageIdx === 0}
                  onClick={() => {
                    player.stop();
                    setPageIdx((i) => Math.max(0, i - 1));
                  }}
                  className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl bg-slate-100 px-6 font-bold text-[#2a2138] disabled:opacity-40"
                >
                  <ArrowLeft className="h-5 w-5" />
                  <span>Back</span>
                </button>

                {page.audio_url && (
                  <button
                    type="button"
                    onClick={handleReadAlong}
                    className={`tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl px-6 font-bold text-white shadow transition-all ${
                      karaokeActive
                        ? "bg-gradient-to-r from-sky-500 to-indigo-500 ring-4 ring-sky-200"
                        : "bg-sky-500"
                    }`}
                  >
                    <Volume2 className="h-6 w-6" />
                    <span>{karaokeActive ? "Reading..." : "Read"}</span>
                  </button>
                )}

                <button
                  type="button"
                  disabled={pageIdx >= activeBook.pages.length - 1}
                  onClick={() => {
                    player.stop();
                    setPageIdx((i) => Math.min(activeBook.pages.length - 1, i + 1));
                  }}
                  className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl bg-gradient-to-r from-amber-400 to-pink-500 px-6 font-bold text-white shadow disabled:opacity-40"
                >
                  <span>Next</span>
                  <ArrowRight className="h-5 w-5" />
                </button>
              </div>
            </div>

            <div className="flex min-h-0 flex-col md:col-span-6">
              {scratchMode ? (
                <ScratchRevealCanvas
                  key={`scratch-${page.page_num}`}
                  imageUrl={page.image_url}
                  alt={`Page ${page.page_num}`}
                  locked={false}
                  className="min-h-[160px] flex-1"
                />
              ) : (
                <div className="relative min-h-[160px] flex-1 overflow-hidden rounded-3xl border-4 border-white bg-white shadow-xl">
                  <img
                    src={page.image_url}
                    alt={`Page ${page.page_num}`}
                    className="absolute inset-0 h-full w-full object-cover"
                  />
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    );
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Bookshelf"
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
    >
      <div className="max-h-[90dvh] w-full max-w-4xl overflow-y-auto scroll-contain rounded-[2rem] border-4 border-amber-200 bg-[#fffaf2] p-6 shadow-2xl">
        <div className="mb-5 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-amber-400 text-white shadow">
              <BookOpen className="h-7 w-7" />
            </span>
            <h2 className="text-2xl font-bold text-[#2a2138]">Bookshelf</h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close bookshelf"
            className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-full bg-amber-100 text-amber-900"
          >
            <X className="h-7 w-7" />
          </button>
        </div>

        {lockedNudge && (
          <div className="mb-4 flex items-center gap-2.5 rounded-2xl border-2 border-amber-300 bg-amber-50 px-4 py-2.5 text-sm font-bold text-amber-900 shadow-sm">
            <Sparkles className="h-5 w-5 shrink-0 text-amber-500" />
            <span>{lockedNudge}</span>
          </div>
        )}

        <div className="grid grid-cols-1 gap-5 sm:grid-cols-3">
          {books.map((book) => (
            <button
              key={book.book_id}
              type="button"
              disabled={loadingBook}
              onClick={() => void handleOpenBook(book)}
              className={`tactile-btn kid-target relative flex flex-col overflow-hidden rounded-3xl border-4 p-3 text-left shadow-lg ${
                wobbleBookId === book.book_id ? "animate-wobble" : ""
              } ${
                book.unlocked
                  ? "border-amber-300 bg-white"
                  : "border-slate-200 bg-slate-100 opacity-80"
              }`}
            >
              <div className="relative aspect-[4/3] w-full overflow-hidden rounded-2xl bg-amber-50">
                <img
                  src={book.cover_url}
                  alt={book.title}
                  className={`h-full w-full object-cover ${
                    book.unlocked ? "" : "blur-[3px] grayscale"
                  }`}
                />
                {!book.unlocked && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/35 text-white">
                    <Lock className="h-10 w-10" />
                    <span className="rounded-full bg-black/45 px-2.5 py-0.5 text-xs font-bold">
                      Together Story
                    </span>
                  </div>
                )}
              </div>
              <div className="mt-3 px-1">
                <span className="text-xs font-bold uppercase tracking-wider text-amber-600">
                  Unit {book.unit}
                </span>
                <h3 className="text-lg font-bold text-[#2a2138]">{book.title}</h3>
              </div>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};

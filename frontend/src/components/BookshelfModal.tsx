import React, { useEffect, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Lock,
  Sparkles,
  Volume2,
  X,
} from "lucide-react";
import { getBook, getBooks } from "../api";
import { player } from "../audio/player";
import { soundFx } from "../audio/soundFx";
import type { BookDetail, BookPageToken, BookSummary } from "../types";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SoundSlider } from "./SoundSlider";

interface BookshelfModalProps {
  childId: string;
  initialBooks: BookSummary[];
  onClose: () => void;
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
  const [trackedWordIdx, setTrackedWordIdx] = useState<number | null>(null);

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
      return;
    }
    soundFx.playTileTap();
    setLoadingBook(true);
    try {
      const detail = await getBook(book.book_id, childId);
      setActiveBook(detail);
      setPageIdx(0);
      setTrackedWordIdx(null);
    } finally {
      setLoadingBook(false);
    }
  };

  if (activeBook) {
    const page = activeBook.pages[pageIdx];
    const tokens: BookPageToken[] =
      page?.tokens && page.tokens.length > 0
        ? page.tokens
        : (page?.text ?? "").split(/\s+/).map((w) => ({
            word: w,
            word_token: buildFallbackPhonicsWord(w, 2),
          }));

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
              scratchMode
                ? "bg-pink-500 text-white"
                : "bg-white text-purple-700"
            }`}
          >
            <Sparkles className="h-5 w-5" />
            <span>{scratchMode ? "Scratch On" : "Magic Scratch"}</span>
          </button>
        </div>

        {page && (
          <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-hidden md:grid-cols-12 lg:gap-5">
            <div className="flex min-h-0 flex-col justify-between overflow-hidden rounded-[2rem] border-4 border-white bg-white/95 p-4 shadow-xl md:col-span-6 lg:p-6">
              <div className="scroll-contain flex min-h-0 flex-1 flex-wrap content-center items-baseline gap-x-2 gap-y-1 overflow-y-auto py-1">
                {tokens.map((tok, i) => (
                  <PhonicsWord
                    key={`${page.page_num}-${i}-${tok.word}`}
                    wordData={tok.word_token}
                    size="lg"
                    className={
                      trackedWordIdx === i
                        ? "scale-[1.06] rounded-2xl bg-amber-100/95 ring-4 ring-amber-300/90 transition-all duration-150"
                        : "transition-all duration-150"
                    }
                  />
                ))}
              </div>

              <div className="shrink-0 pb-1.5">
                <SoundSlider
                  steps={tokens.length}
                  mode="sentence"
                  resetKey={`${activeBook.book_id}-${page.page_num}`}
                  onProgress={(idx) => setTrackedWordIdx(idx)}
                  onComplete={() => setTrackedWordIdx(null)}
                />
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
                    onClick={() => void player.playUrl(page.audio_url)}
                    className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl bg-sky-500 px-6 font-bold text-white shadow"
                  >
                    <Volume2 className="h-6 w-6" />
                    <span>Read</span>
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

        <div className="grid grid-cols-1 gap-5 sm:grid-cols-3">
          {books.map((book) => (
            <button
              key={book.book_id}
              type="button"
              disabled={loadingBook}
              onClick={() => void handleOpenBook(book)}
              className={`tactile-btn kid-target relative flex flex-col overflow-hidden rounded-3xl border-4 p-3 text-left shadow-lg ${
                book.unlocked
                  ? "border-amber-300 bg-white"
                  : "border-slate-200 bg-slate-100 opacity-75"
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
                  <div className="absolute inset-0 flex items-center justify-center bg-black/30 text-white">
                    <Lock className="h-10 w-10" />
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

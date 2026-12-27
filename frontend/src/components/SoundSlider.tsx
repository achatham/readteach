import React, { useCallback, useEffect, useRef, useState } from "react";
import { Sparkles, Star } from "lucide-react";
import { soundFx } from "../audio/soundFx";
import {
  SOUND_SLIDER_RAIL_INSET_PX,
  type SliderStepSpan,
  type SliderWordSpan,
} from "../utils/sliderGeometry";

export interface SoundSliderProps {
  steps: number;
  stepPositions?: number[];
  stepSpans?: SliderStepSpan[];
  wordSpans?: SliderWordSpan[];
  mode?: "word" | "sentence";
  resetKey?: string | number;
  label?: string;
  onProgress?: (activeIndex: number | null, progress: number) => void;
  onComplete?: () => void;
  className?: string;
}

const COMPLETE_THRESHOLD = 0.96;

export const SoundSlider: React.FC<SoundSliderProps> = ({
  steps,
  stepPositions,
  stepSpans,
  wordSpans,
  mode = "word",
  resetKey,
  label,
  onProgress,
  onComplete,
  className = "",
}) => {
  const safeSteps = Math.max(1, steps);
  const customPositions =
    stepPositions && stepPositions.length === safeSteps ? stepPositions : null;
  const customPositionsRef = useRef<number[] | null>(customPositions);
  customPositionsRef.current = customPositions;

  const validSpans =
    stepSpans && stepSpans.length === safeSteps ? stepSpans : null;
  const stepSpansRef = useRef<SliderStepSpan[] | null>(validSpans);
  stepSpansRef.current = validSpans;

  const resolveActiveIdx = useCallback(
    (p: number): number => {
      const spans = stepSpansRef.current;
      if (spans && spans.length === safeSteps) {
        if (p <= spans[0].start) return 0;
        const lastIdx = spans.length - 1;
        if (p >= spans[lastIdx].end) return lastIdx;
        for (let i = 0; i < spans.length; i += 1) {
          if (p >= spans[i].start && p <= spans[i].end) {
            return i;
          }
          if (i < lastIdx && p > spans[i].end && p < spans[i + 1].start) {
            const distPrev = p - spans[i].end;
            const distNext = spans[i + 1].start - p;
            return distPrev <= distNext ? i : i + 1;
          }
        }
      }

      const positions = customPositionsRef.current;
      if (positions && positions.length === safeSteps) {
        let bestIdx = 0;
        let bestDist = Infinity;
        for (let i = 0; i < positions.length; i++) {
          const dist = Math.abs(p - positions[i]);
          if (dist < bestDist) {
            bestDist = dist;
            bestIdx = i;
          }
        }
        return bestIdx;
      }
      return Math.min(safeSteps - 1, Math.floor(p * safeSteps));
    },
    [safeSteps]
  );
  const trackRef = useRef<HTMLDivElement | null>(null);
  const activePointerIdRef = useRef<number | null>(null);
  const lastStepIdxRef = useRef<number | null>(null);
  const lastAudioGroupRef = useRef<number | null>(null);
  const sawStartRef = useRef<boolean>(false);
  const completedRef = useRef<boolean>(false);

  const onProgressRef = useRef(onProgress);
  onProgressRef.current = onProgress;
  const onCompleteRef = useRef(onComplete);
  onCompleteRef.current = onComplete;

  const [progress, setProgress] = useState(0);
  const [completed, setCompleted] = useState(false);
  const [isSliding, setIsSliding] = useState(false);

  useEffect(() => {
    activePointerIdRef.current = null;
    lastStepIdxRef.current = null;
    lastAudioGroupRef.current = null;
    sawStartRef.current = false;
    completedRef.current = false;
    setProgress(0);
    setCompleted(false);
    setIsSliding(false);
    onProgressRef.current?.(null, 0);
  }, [resetKey]);

  useEffect(() => {
    if (lastStepIdxRef.current !== null && lastStepIdxRef.current >= safeSteps) {
      lastStepIdxRef.current = Math.max(0, safeSteps - 1);
    }
  }, [safeSteps]);

  const computeClamped = (clientX: number): number => {
    const track = trackRef.current;
    if (!track) return 0;
    const rect = track.getBoundingClientRect();
    const usableWidth = Math.max(1, rect.width - SOUND_SLIDER_RAIL_INSET_PX * 2);
    const raw = (clientX - (rect.left + SOUND_SLIDER_RAIL_INSET_PX)) / usableWidth;
    return Math.max(0, Math.min(1, raw));
  };

  const updateFromClientX = useCallback(
    (clientX: number) => {
      if (completedRef.current) return;
      const clamped = computeClamped(clientX);
      const activeIdx = resolveActiveIdx(clamped);

      // Require starting from left 60% or passing at least one earlier step
      if (clamped <= 0.6 || activeIdx < safeSteps - 1 || safeSteps === 1) {
        sawStartRef.current = true;
      }

      if (activeIdx !== lastStepIdxRef.current) {
        lastStepIdxRef.current = activeIdx;
        const spans = stepSpansRef.current;
        if (mode === "sentence" && spans && spans[activeIdx]) {
          const wordGroup = spans[activeIdx].wordIdx;
          if (wordGroup !== lastAudioGroupRef.current) {
            lastAudioGroupRef.current = wordGroup;
            soundFx.playScratchShimmer();
          }
        } else {
          // Subtle fairy shimmer only — NO auto-speaking TTS while sliding so child blends aloud
          soundFx.playScratchShimmer();
        }
      }

      if (clamped >= COMPLETE_THRESHOLD && sawStartRef.current) {
        completedRef.current = true;
        setProgress(1);
        setCompleted(true);
        soundFx.playSparkle();
        onProgressRef.current?.(mode === "sentence" ? null : safeSteps - 1, 1);
        onCompleteRef.current?.();
      } else {
        setProgress(clamped);
        onProgressRef.current?.(activeIdx, clamped);
      }
    },
    [mode, resolveActiveIdx, safeSteps]
  );

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (activePointerIdRef.current !== null) return;
    e.preventDefault();

    // Allow re-sliding freely on sentences (ShowtimeReader & BookshelfModal)
    if (mode === "sentence" && completedRef.current) {
      completedRef.current = false;
      sawStartRef.current = false;
      lastStepIdxRef.current = null;
      lastAudioGroupRef.current = null;
      setCompleted(false);
    }

    activePointerIdRef.current = e.pointerId;
    e.currentTarget.setPointerCapture(e.pointerId);
    setIsSliding(true);
    const clamped = computeClamped(e.clientX);
    if (clamped <= 0.6 || safeSteps === 1) {
      sawStartRef.current = true;
    }
    updateFromClientX(e.clientX);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (activePointerIdRef.current !== e.pointerId) return;
    updateFromClientX(e.clientX);
  };

  const handlePointerEnd = (e: React.PointerEvent<HTMLDivElement>) => {
    if (activePointerIdRef.current !== e.pointerId) return;
    activePointerIdRef.current = null;
    setIsSliding(false);
    if (mode === "sentence" || !completedRef.current) {
      onProgressRef.current?.(null, completedRef.current ? 1 : progress);
    }
  };

  const activeIdx =
    isSliding && !completed ? resolveActiveIdx(progress) : null;
  const activeWordIdx =
    activeIdx !== null && validSpans && validSpans[activeIdx]
      ? validSpans[activeIdx].wordIdx
      : null;
  const isPerLetterSentence =
    mode === "sentence" &&
    Boolean(validSpans) &&
    (validSpans?.length ?? 0) > (wordSpans?.length ?? 0);

  return (
    <div
      data-testid="sound-slider"
      data-mode={mode}
      data-completed={completed ? "true" : "false"}
      data-progress={Math.round(progress * 100)}
      className={`no-select flex w-full flex-col items-center gap-1.5 ${className}`}
    >
      {label && (
        <div className="flex items-center gap-1.5 text-xs sm:text-sm font-bold text-purple-700">
          <Sparkles className="h-4 w-4 text-amber-500" />
          <span>{label}</span>
        </div>
      )}

      <div
        ref={trackRef}
        role="slider"
        aria-label={mode === "word" ? "Word sound slider" : "Sentence reading tracker"}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(progress * 100)}
        onContextMenu={(e) => e.preventDefault()}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerEnd}
        onPointerCancel={handlePointerEnd}
        style={{
          touchAction: "none",
          WebkitTouchCallout: "none",
          WebkitUserSelect: "none",
        }}
        className={`relative flex w-full cursor-pointer select-none items-center px-7 ${
          mode === "sentence" ? "h-10 sm:h-11" : "h-14"
        }`}
      >
        {mode === "sentence" && wordSpans && wordSpans.length > 0 ? (
          <div className="relative h-4 w-full">
            {wordSpans.map((w) => {
              const spanWidth = Math.max(0.001, w.end - w.start);
              const fillFrac = completed
                ? 1
                : Math.max(0, Math.min(1, (progress - w.start) / spanWidth));
              const isWordActive = activeWordIdx === w.wordIdx;
              return (
                <div
                  key={`word-seg-${w.wordIdx}`}
                  data-slider-word-idx={w.wordIdx}
                  style={{
                    left: `${w.start * 100}%`,
                    width: `${Math.max(1.8, (w.end - w.start) * 100)}%`,
                  }}
                  className={`absolute top-0 h-full overflow-hidden rounded-full border-2 bg-gradient-to-r from-pink-100 via-amber-100 to-teal-100 shadow-inner transition-colors ${
                    isWordActive
                      ? "border-amber-400 ring-2 ring-amber-200/80"
                      : "border-white"
                  }`}
                >
                  <div
                    style={{ width: `${Math.round(fillFrac * 100)}%` }}
                    className={`h-full rounded-full bg-gradient-to-r from-[#ff7eb6] via-[#ffd166] to-[#4ecdc4] transition-[width] ${
                      isSliding ? "duration-0" : "duration-200"
                    }`}
                  />
                </div>
              );
            })}
          </div>
        ) : mode === "sentence" && safeSteps > 1 ? (
          <div className="flex h-4 w-full items-center gap-1.5">
            {Array.from({ length: safeSteps }, (_, idx) => {
              const passed = completed || (activeIdx !== null && idx < activeIdx);
              const current = activeIdx === idx;
              return (
                <div
                  key={`word-seg-${idx}`}
                  className={`h-full flex-1 rounded-full border-2 border-white shadow-inner transition-colors ${
                    isSliding ? "duration-0" : "duration-200"
                  } ${
                    passed
                      ? "bg-gradient-to-r from-[#ff7eb6] via-[#ffd166] to-[#4ecdc4]"
                      : current
                        ? "bg-gradient-to-r from-[#ff7eb6] to-[#ffd166]"
                        : "bg-gradient-to-r from-pink-100 via-amber-100 to-teal-100"
                  }`}
                />
              );
            })}
          </div>
        ) : (
          <div className="relative h-5 w-full overflow-hidden rounded-full border-2 border-white bg-gradient-to-r from-pink-100 via-amber-100 to-teal-100 shadow-inner">
            <div
              style={{ width: `${Math.round(progress * 100)}%` }}
              className={`h-full rounded-full bg-gradient-to-r from-[#ff7eb6] via-[#ffd166] to-[#4ecdc4] transition-[width] ${
                isSliding ? "duration-0" : "duration-200"
              }`}
            />
          </div>
        )}

        <div className="pointer-events-none absolute inset-y-0 inset-x-7">
          {Array.from({ length: safeSteps }, (_, idx) => {
            const dotPos = validSpans
              ? validSpans[idx].center
              : customPositions
                ? customPositions[idx]
                : safeSteps === 1
                  ? 0.5
                  : idx / (safeSteps - 1);
            const passed = completed || progress >= dotPos - 0.015;
            const current = activeIdx === idx;
            return (
              <span
                key={`step-dot-${idx}`}
                data-step-dot={idx}
                style={{
                  left: `${dotPos * 100}%`,
                  transform: "translate(-50%, -50%)",
                }}
                className={`absolute top-1/2 rounded-full border border-white transition-transform duration-100 ${
                  isPerLetterSentence ? "h-2 w-2" : "h-3.5 w-3.5 border-2"
                } ${
                  current
                    ? "scale-150 bg-rose-500 shadow-[0_0_10px_rgba(244,63,94,0.8)]"
                    : passed
                      ? "scale-110 bg-amber-400 shadow"
                      : "bg-white/90"
                }`}
              />
            );
          })}
        </div>

        <div className="pointer-events-none absolute inset-y-0 inset-x-7">
          <div
            style={{
              left: `${progress * 100}%`,
              transform: "translate(-50%, -50%)",
            }}
            className={`absolute top-1/2 flex items-center justify-center rounded-full border-[3px] border-white shadow-lg transition-transform duration-150 ${
              mode === "sentence"
                ? "h-9 w-9 sm:h-10 sm:w-10"
                : "h-14 w-14 border-4"
            } ${
              completed
                ? "scale-105 bg-gradient-to-br from-emerald-400 to-teal-500 text-white ring-4 ring-emerald-200"
                : isSliding
                  ? `${mode === "sentence" ? "scale-110 ring-4" : "scale-115 ring-6"} bg-gradient-to-br from-pink-500 to-amber-400 text-white ring-amber-200/80`
                  : progress === 0
                    ? "animate-pulse bg-gradient-to-br from-amber-300 to-pink-400 text-white ring-4 ring-amber-200/70"
                    : "bg-gradient-to-br from-amber-400 to-pink-500 text-white"
            }`}
          >
            <Star
              className={`${mode === "sentence" ? "h-5 w-5" : "h-7 w-7"} ${
                completed || isSliding ? "fill-white" : "fill-amber-100"
              }`}
            />
          </div>
        </div>
      </div>
    </div>
  );
};

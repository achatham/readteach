import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, Sparkles, Volume2, Wand2 } from "lucide-react";
import { recordTrial } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import {
  DIGRAPHS,
  PHONICS_VIEW_PRESETS,
  clampScaffold,
  resolveSegmentFlags,
  resolveSegmentPresentation,
  shouldShowMagicEArcForPair,
} from "../phonics/graphemeConfig";
import type {
  Profile,
  SwitchItItem,
  TileBankItem,
  TrialResponse,
  WordSegment,
} from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { DigraphCueMark, MagicEArc } from "./GraphemeVisuals";
import { SoundSlider } from "./SoundSlider";
import {
  measureElementListSliderGeometry,
  type SliderStepSpan,
} from "../utils/sliderGeometry";

interface SwitchItActivityProps {
  item: SwitchItItem;
  previousItem: SwitchItItem | null;
  playPromptAudio?: boolean;
  childId: string;
  sessionId: string;
  nodeId: string;
  profile: Profile;
  mode?: "together" | "solo";
  soloGameType?: string;
  signalKey?: string;
  listenLockMs?: number;
  onAttemptResult?: (res: { correctFirstTry: boolean; hasty: boolean }) => void;
  onComplete: (result: TrialResponse | null) => void | Promise<void>;
}

interface PlacedSlot {
  text: string;
  grapheme_id: string;
  audio_url: string | null;
  scaffold_level?: number | null;
}

interface DragState {
  pointerId: number;
  tile: TileBankItem;
  startX: number;
  startY: number;
  x: number;
  y: number;
  moved: boolean;
}

const DRAG_THRESHOLD_PX = 24;
const TAP_RELEASE_FALLBACK_PX = 40;
const SINGLE_VOWELS = new Set(["a", "e", "i", "o", "u"]);
const TILE_BUILDER_CONFIG = PHONICS_VIEW_PRESETS.tile_builder;

export const SwitchItActivity: React.FC<SwitchItActivityProps> = ({
  item,
  previousItem,
  playPromptAudio = true,
  childId,
  sessionId,
  nodeId,
  profile,
  mode = "together",
  soloGameType,
  signalKey,
  listenLockMs = 0,
  onAttemptResult,
  onComplete,
}) => {
  const isMutationStep = useMemo(() => {
    return (
      item.step_index > 0 &&
      item.changed_index !== null &&
      previousItem !== null &&
      previousItem.chain_id === item.chain_id &&
      previousItem.step_index === item.step_index - 1
    );
  }, [item, previousItem]);

  const buildInitialSlots = useCallback((): (PlacedSlot | null)[] => {
    return item.target_graphemes.map((g, idx) => {
      if (isMutationStep && idx !== item.changed_index) {
        const bankMatch = item.tile_bank.find(
          (t) => t.text === g || t.grapheme_id === g
        );
        const segMatch = item.word_token?.segments?.[idx];
        return {
          text: g,
          grapheme_id: bankMatch?.grapheme_id ?? g,
          audio_url:
            bankMatch?.audio_url ??
            `/api/media/audio/phonemes/${encodeURIComponent(g)}.mp3`,
          scaffold_level: bankMatch?.scaffold_level ?? segMatch?.scaffold_level,
        };
      }
      return null;
    });
  }, [item, isMutationStep]);

  const [slots, setSlots] = useState<(PlacedSlot | null)[]>(() =>
    buildInitialSlots()
  );
  const [selectedSlotIdx, setSelectedSlotIdx] = useState<number | null>(() =>
    isMutationStep && item.changed_index !== null ? item.changed_index : 0
  );
  const [dragging, setDragging] = useState<DragState | null>(null);
  const [hoveredSlotIdx, setHoveredSlotIdx] = useState<number | null>(null);
  const [solved, setSolved] = useState(false);
  const [slideDone, setSlideDone] = useState(false);
  const [activeSlideIdx, setActiveSlideIdx] = useState<number | null>(null);
  const [wobble, setWobble] = useState(false);
  const [hintRevealed, setHintRevealed] = useState(false);
  const [speechBubble, setSpeechBubble] = useState<string | null>(null);
  const [listenLocked, setListenLocked] = useState<boolean>(
    mode === "solo" && listenLockMs > 0
  );
  const [magicArc, setMagicArc] = useState<{ x1: number; x2: number; width: number } | null>(
    null
  );
  const [slotSliderSpans, setSlotSliderSpans] = useState<SliderStepSpan[] | undefined>(
    undefined
  );

  const solvedCardRef = useRef<HTMLDivElement | null>(null);
  const slotRowRef = useRef<HTMLDivElement | null>(null);
  const slotRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const mountedAtRef = useRef<number>(performance.now());
  const firstTapMsRef = useRef<number | null>(null);
  const attemptsRef = useRef<number>(0);
  const submittingRef = useRef<boolean>(false);
  const advanceTimerRef = useRef<number | null>(null);
  const pendingTrialsRef = useRef<Promise<TrialResponse | null>[]>([]);
  const latestResultRef = useRef<TrialResponse | null>(null);
  const hadRetryRef = useRef<boolean>(false);
  const hintUsedRef = useRef<boolean>(false);
  const hasAdvancedRef = useRef<boolean>(false);
  const hastyBlockedCountRef = useRef<number>(0);

  const magicIndices = useMemo(() => {
    const segs = item.word_token?.segments ?? [];
    const vowelIdx = segs.findIndex((s) => s.kind === "long_vowel_target");
    const silentIdx = segs.findIndex((s) => s.kind === "silent_e");
    if (vowelIdx >= 0 && silentIdx > vowelIdx) {
      return { vowelIdx, silentIdx };
    }
    return null;
  }, [item.word_token]);

  useEffect(() => {
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    setSlots(buildInitialSlots());
    setSelectedSlotIdx(
      isMutationStep && item.changed_index !== null ? item.changed_index : 0
    );
    setDragging(null);
    setHoveredSlotIdx(null);
    setSolved(false);
    setSlideDone(false);
    setActiveSlideIdx(null);
    setWobble(false);
    setHintRevealed(false);
    setSpeechBubble(null);
    setMagicArc(null);

    mountedAtRef.current = performance.now();
    firstTapMsRef.current = null;
    attemptsRef.current = 0;
    submittingRef.current = false;
    pendingTrialsRef.current = [];
    latestResultRef.current = null;
    hadRetryRef.current = false;
    hintUsedRef.current = false;
    hasAdvancedRef.current = false;
    hastyBlockedCountRef.current = 0;

    let cancelled = false;
    let safetyTimer: number | null = null;
    const shouldLock = mode === "solo" && listenLockMs > 0;
    setListenLocked(shouldLock);

    const audioPromise =
      playPromptAudio && item.prompt_audio_url
        ? player.playSequence([item.target_audio_url, item.prompt_audio_url])
        : player.playUrl(item.target_audio_url);

    if (shouldLock) {
      const minLock = Math.min(1000, Math.max(600, listenLockMs));
      const minPromise = new Promise<void>((resolve) => {
        window.setTimeout(resolve, minLock);
      });
      const safetyPromise = new Promise<void>((resolve) => {
        safetyTimer = window.setTimeout(resolve, 1200);
      });
      void Promise.race([
        safetyPromise,
        Promise.all([minPromise, audioPromise]),
      ]).then(() => {
        if (!cancelled) setListenLocked(false);
      });
    }

    return () => {
      cancelled = true;
      if (safetyTimer !== null) {
        window.clearTimeout(safetyTimer);
      }
      if (advanceTimerRef.current !== null) {
        window.clearTimeout(advanceTimerRef.current);
      }
    };
  }, [item, buildInitialSlots, isMutationStep, playPromptAudio, mode, listenLockMs]);

  // Measure Magic-e SVG arc over the solved Elkonin boxes when an a_e word is solved
  useLayoutEffect(() => {
    if (!solved || !magicIndices || !slotRowRef.current) {
      setMagicArc(null);
      return;
    }

    const measure = () => {
      const row = slotRowRef.current;
      const vEl = slotRefs.current[magicIndices.vowelIdx];
      const sEl = slotRefs.current[magicIndices.silentIdx];
      if (!row || !vEl || !sEl) return;
      const x1 = vEl.offsetLeft + vEl.offsetWidth * 0.5;
      const x2 = sEl.offsetLeft + sEl.offsetWidth * 0.5;
      setMagicArc({ x1, x2, width: Math.max(row.offsetWidth, x2 + 12) });
    };

    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(slotRowRef.current);
    return () => ro.disconnect();
  }, [solved, magicIndices]);

  useLayoutEffect(() => {
    if (!solved) {
      setSlotSliderSpans(undefined);
      return;
    }

    const measure = () => {
      const card = solvedCardRef.current;
      if (!card) return;
      const els = slotRefs.current.slice(0, item.target_graphemes.length);
      const spans = measureElementListSliderGeometry(card, els);
      setSlotSliderSpans(spans ?? undefined);
    };

    measure();
    const rafId = window.requestAnimationFrame(measure);
    const card = solvedCardRef.current;
    const ro =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro && card) ro.observe(card);
    window.addEventListener("resize", measure);
    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [solved, item.item_id, item.target_graphemes.length]);

  const finishAndAdvance = useCallback(async () => {
    if (hasAdvancedRef.current) return;
    hasAdvancedRef.current = true;
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    const settled = await Promise.allSettled(pendingTrialsRef.current);
    let finalRes: TrialResponse | null = latestResultRef.current;
    for (const outcome of settled) {
      if (outcome.status === "fulfilled" && outcome.value) {
        if (outcome.value.queue_retry) hadRetryRef.current = true;
        finalRes = outcome.value;
      }
    }
    if (hadRetryRef.current) {
      finalRes = finalRes
        ? { ...finalRes, queue_retry: true }
        : ({ queue_retry: true } as TrialResponse);
    }
    try {
      await onComplete(finalRes);
    } catch {
      hasAdvancedRef.current = false;
      submittingRef.current = false;
    }
  }, [onComplete]);

  const handleSlideComplete = useCallback(() => {
    setSlideDone(true);
    setActiveSlideIdx(null);
    soundFx.playSuccessChime();
    void player.playUrl(item.target_audio_url);
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
    }
    telemetry.track(childId, {
      session_id: sessionId,
      mode,
      node_id: nodeId,
      screen: "switch_it",
      event_type: "sound_slider_complete",
      target_id: item.target_word,
    });
    advanceTimerRef.current = window.setTimeout(() => {
      void finishAndAdvance();
    }, 1150);
  }, [finishAndAdvance, item.target_audio_url, item.target_word, childId, sessionId, mode, nodeId]);

  const playTileAudio = (tile: TileBankItem) => {
    if (tile.grapheme_id === "magic_e" || tile.audio_url === null) {
      soundFx.playSparkle();
    } else {
      soundFx.playTileTap();
      void player.playUrl(tile.audio_url);
    }
  };

  const submitFilledAttempt = useCallback(
    (placedSlots: PlacedSlot[]) => {
      submittingRef.current = true;
      attemptsRef.current += 1;

      const placedTexts = placedSlots.map((s) => s.text);
      const isCorrect =
        placedTexts.length === item.target_graphemes.length &&
        placedTexts.every((t, i) => t === item.target_graphemes[i]);
      const rtMs = Math.round(performance.now() - mountedAtRef.current);
      const firstTap = firstTapMsRef.current;
      const attemptNum = attemptsRef.current;
      const assisted = hintUsedRef.current || attemptNum > 1;

      if (isCorrect) {
        // Synchronous lock & celebration into Post-Build Blend Trace (do NOT speak target word until slide completes)
        setSpeechBubble(null);
        setSolved(true);
        soundFx.playSuccessChime();
        if (mode !== "solo") {
          recorder.markEvent(`Solved Switch-It: ${item.target_word}`);
        }
        telemetry.track(childId, {
          session_id: sessionId,
          mode,
          node_id: nodeId,
          screen: "switch_it",
          event_type: "switch_it_solve",
          target_id: item.target_word,
          duration_ms: rtMs,
          payload: { attempts: attemptNum, assisted, signal_key: signalKey },
        });
        onAttemptResult?.({
          correctFirstTry: attemptNum === 1,
          hasty: hastyBlockedCountRef.current > 0,
        });

        const trialPromise = (async () => {
          const res = await recordTrial(childId, {
            session_id: sessionId,
            node_id: nodeId,
            skill_id: item.skill_id,
            activity_type: "switch_it",
            target_word: item.target_word,
            prompt_text: item.target_word,
            scaffold_level: item.scaffold_level,
            response_json: {
              item_id: item.item_id,
              placed: placedTexts,
              attempts: attemptNum,
              assisted,
            },
            correct: true,
            rt_ms: rtMs,
            first_tap_ms: firstTap,
            distractor_chosen: null,
            audio_clip_id: null,
            mode,
            solo_game_type: soloGameType,
            signal_key: signalKey,
          }).catch(() => null);
          if (res?.queue_retry) hadRetryRef.current = true;
          latestResultRef.current = res;
          return res;
        })();

        pendingTrialsRef.current.push(trialPromise);
      } else {
        if (mode === "solo") {
          soundFx.playTileTap();
          void player.playUrl(item.target_audio_url);
        } else {
          soundFx.playOopsTone();
          recorder.markEvent(`Switch-It miss on ${item.target_word}: ${placedTexts.join("")}`);
        }
        setWobble(true);
        telemetry.track(childId, {
          session_id: sessionId,
          mode,
          node_id: nodeId,
          screen: "switch_it",
          event_type: "switch_it_miss",
          target_id: item.target_word,
          duration_ms: rtMs,
          payload: { placed: placedTexts.join(""), attempts: attemptNum, signal_key: signalKey },
        });

        const trialPromise = (async () => {
          const res = await recordTrial(childId, {
            session_id: sessionId,
            node_id: nodeId,
            skill_id: item.skill_id,
            activity_type: "switch_it",
            target_word: item.target_word,
            prompt_text: item.target_word,
            scaffold_level: item.scaffold_level,
            response_json: {
              item_id: item.item_id,
              placed: placedTexts,
              attempts: attemptNum,
              assisted: hintUsedRef.current,
            },
            correct: false,
            rt_ms: rtMs,
            first_tap_ms: firstTap,
            distractor_chosen: placedTexts.join(""),
            audio_clip_id: null,
            mode,
            solo_game_type: soloGameType,
            signal_key: signalKey,
          }).catch(() => null);
          if (res?.queue_retry) hadRetryRef.current = true;
          if (res?.hasty_tap && mode !== "solo") {
            setSpeechBubble("Whoa speedy! Let's look at every sound.");
            void player.playUrl(res.hasty_audio_url);
          }
          return res;
        })();

        pendingTrialsRef.current.push(trialPromise);

        window.setTimeout(() => {
          setWobble(false);
          const corrected = placedSlots.map((slot, idx) =>
            slot.text === item.target_graphemes[idx] ? slot : null
          );
          setSlots(corrected);
          const firstOpen = corrected.findIndex((s) => s === null);
          setSelectedSlotIdx(firstOpen === -1 ? 0 : firstOpen);
          submittingRef.current = false;
        }, 480);
      }
    },
    [childId, item, nodeId, sessionId, mode, soloGameType, signalKey, onAttemptResult]
  );

  const placeTileInSlot = useCallback(
    (tile: TileBankItem, explicitSlotIdx?: number | null) => {
      if (submittingRef.current || solved || wobble) return;

      if (firstTapMsRef.current === null) {
        firstTapMsRef.current = Math.round(performance.now() - mountedAtRef.current);
      }

      const nextSlots = [...slots];
      let targetIdx = explicitSlotIdx ?? null;

      if (targetIdx === null || targetIdx < 0 || targetIdx >= nextSlots.length) {
        if (
          selectedSlotIdx !== null &&
          selectedSlotIdx < nextSlots.length &&
          nextSlots[selectedSlotIdx] === null
        ) {
          targetIdx = selectedSlotIdx;
        } else if (
          isMutationStep &&
          item.changed_index !== null &&
          nextSlots[item.changed_index] === null
        ) {
          targetIdx = item.changed_index;
        } else {
          targetIdx = nextSlots.findIndex((s) => s === null);
        }
      }

      if (targetIdx === -1) return;

      nextSlots[targetIdx] = {
        text: tile.text,
        grapheme_id: tile.grapheme_id,
        audio_url: tile.audio_url,
        scaffold_level: tile.scaffold_level,
      };
      setSlots(nextSlots);

      const nextEmpty = nextSlots.findIndex((s) => s === null);
      setSelectedSlotIdx(nextEmpty === -1 ? null : nextEmpty);

      if (nextSlots.every((s): s is PlacedSlot => s !== null)) {
        submitFilledAttempt(nextSlots);
      }
    },
    [
      isMutationStep,
      item.changed_index,
      selectedSlotIdx,
      slots,
      solved,
      submitFilledAttempt,
      wobble,
    ]
  );

  const findSlotAtPoint = (clientX: number, clientY: number): number | null => {
    const pad = 28;
    let bestIdx: number | null = null;
    let bestDist = Infinity;
    for (let i = 0; i < item.target_graphemes.length; i += 1) {
      const el = slotRefs.current[i];
      if (!el) continue;
      const r = el.getBoundingClientRect();
      if (
        clientX >= r.left - pad &&
        clientX <= r.right + pad &&
        clientY >= r.top - pad &&
        clientY <= r.bottom + pad
      ) {
        const cx = (r.left + r.right) / 2;
        const cy = (r.top + r.bottom) / 2;
        const dist = Math.hypot(clientX - cx, clientY - cy);
        if (dist < bestDist) {
          bestDist = dist;
          bestIdx = i;
        }
      }
    }
    return bestIdx;
  };

  const handleTilePointerDown = (
    e: React.PointerEvent<HTMLButtonElement>,
    tile: TileBankItem
  ) => {
    if (listenLocked) {
      hastyBlockedCountRef.current += 1;
      telemetry.track(childId, {
        session_id: sessionId,
        mode,
        node_id: nodeId,
        screen: "switch_it",
        event_type: "hasty_tap_blocked",
        target_id: tile.text,
        payload: { target_word: item.target_word, signal_key: signalKey },
      });
      return;
    }
    if (submittingRef.current || solved || wobble || dragging !== null) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    if (firstTapMsRef.current === null) {
      firstTapMsRef.current = Math.round(performance.now() - mountedAtRef.current);
    }
    playTileAudio(tile);

    setDragging({
      pointerId: e.pointerId,
      tile,
      startX: e.clientX,
      startY: e.clientY,
      x: e.clientX,
      y: e.clientY,
      moved: false,
    });
  };

  const handleTilePointerMove = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (!dragging || e.pointerId !== dragging.pointerId) return;
    const dist = Math.hypot(
      e.clientX - dragging.startX,
      e.clientY - dragging.startY
    );
    const moved = dragging.moved || dist > DRAG_THRESHOLD_PX;
    setDragging((prev) =>
      prev && prev.pointerId === e.pointerId
        ? { ...prev, x: e.clientX, y: e.clientY, moved }
        : prev
    );
    if (moved) {
      setHoveredSlotIdx(findSlotAtPoint(e.clientX, e.clientY));
    }
  };

  const handleTilePointerUp = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (!dragging || e.pointerId !== dragging.pointerId) return;
    const current = dragging;
    const dropIdx = current.moved ? findSlotAtPoint(e.clientX, e.clientY) : null;
    const releaseDist = Math.hypot(
      e.clientX - current.startX,
      e.clientY - current.startY
    );
    setDragging(null);
    setHoveredSlotIdx(null);

    if (dropIdx !== null) {
      placeTileInSlot(current.tile, dropIdx);
    } else if (!current.moved || releaseDist < TAP_RELEASE_FALLBACK_PX) {
      placeTileInSlot(current.tile, null);
    } else {
      telemetry.track(childId, {
        session_id: sessionId,
        mode,
        node_id: nodeId,
        screen: "switch_it",
        event_type: "switch_it_stray_drop",
        target_id: current.tile.text,
        payload: { target_word: item.target_word },
      });
    }
  };

  const handleSlotTap = (idx: number) => {
    if (submittingRef.current || solved || wobble) return;
    const existing = slots[idx];
    if (existing) {
      soundFx.playTileTap();
      const updated = [...slots];
      updated[idx] = null;
      setSlots(updated);
      setSelectedSlotIdx(idx);
    } else {
      setSelectedSlotIdx(idx);
    }
  };

  const hintActive = item.scaffold_level === 1 && hintRevealed;
  const effectiveScaffold = clampScaffold(
    hintActive ? 3 : item.scaffold_level,
    3
  );

  const showSolvedMagicArc = useMemo(() => {
    if (!solved || !magicIndices) return false;
    const segs = item.word_token?.segments ?? [];
    const vSeg = segs[magicIndices.vowelIdx];
    const sSeg = segs[magicIndices.silentIdx];
    if (!vSeg || !sSeg) return false;
    return shouldShowMagicEArcForPair(
      vSeg,
      sSeg,
      effectiveScaffold,
      TILE_BUILDER_CONFIG,
      hintActive
    );
  }, [solved, magicIndices, item.word_token, effectiveScaffold, hintActive]);

  const arcLit =
    Boolean(magicIndices) &&
    (slideDone ||
      activeSlideIdx === magicIndices?.vowelIdx ||
      activeSlideIdx === magicIndices?.silentIdx);

  return (
    <div className="relative flex h-full w-full flex-col items-center justify-between gap-4 px-4 py-4 sm:px-8 sm:py-6">
      <div className="flex w-full max-w-4xl items-center justify-between gap-4">
        <div className="flex items-center gap-4">
          <CompanionAvatar
            avatarId={profile.avatar_id}
            equippedProps={profile.equipped_props}
            danceStyle={slideDone ? "rainbow_twirl" : null}
            speechText={speechBubble}
            size="sm"
          />
          <div className="rounded-2xl border-2 border-amber-200 bg-white/90 px-4 py-2 shadow-sm">
            <p className="text-base sm:text-lg font-bold text-[#2a2138]">
              {solved
                ? slideDone
                  ? "Awesome reading!"
                  : "Slide your finger to read it!"
                : isMutationStep
                  ? playPromptAudio
                    ? "Change just one sound!"
                    : "Make the next word!"
                  : "Build the word!"}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {item.scaffold_level === 1 && !hintRevealed && !solved && (
            <button
              type="button"
              onClick={() => {
                soundFx.playStarShine();
                hintUsedRef.current = true;
                setHintRevealed(true);
              }}
              aria-label="Pip sparkle hint"
              className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl border-2 border-amber-300 bg-amber-100 px-4 font-bold text-amber-800 shadow"
            >
              <Wand2 className="h-6 w-6" />
              <span className="hidden sm:inline">Hint</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => {
              soundFx.playTileTap();
              void player.playUrl(item.target_audio_url);
              telemetry.track(childId, {
                session_id: sessionId,
                mode,
                node_id: nodeId,
                screen: "switch_it",
                event_type: "hear_word_tap",
                target_id: item.target_word,
              });
            }}
            aria-label="Hear target word"
            className="tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-3xl border-4 border-white bg-gradient-to-r from-sky-400 to-indigo-500 px-6 text-lg font-bold text-white shadow-lg"
          >
            <Volume2 className="h-7 w-7" />
            <span>Hear Word</span>
          </button>
        </div>
      </div>

      {/* Center Elkonin Sound Boxes + Post-Build Sound Slider */}
      <div className="flex flex-1 flex-col items-center justify-center gap-5">
        <div
          ref={solvedCardRef}
          className={`flex flex-col items-center gap-5 ${
            solved
              ? "rounded-[2rem] border-4 border-white/95 bg-white/85 px-8 py-6 shadow-2xl backdrop-blur-sm"
              : ""
          }`}
        >
          <div
            ref={slotRowRef}
            className={`relative flex flex-wrap items-center justify-center gap-3 sm:gap-5 ${
              showSolvedMagicArc && magicArc ? "pt-8" : ""
            } ${wobble ? "animate-wobble" : ""}`}
          >
            {/* Unified Magic-e SVG arc above solved boxes, lighting up when sliding under vowel/e */}
            {showSolvedMagicArc && magicArc && (
              <MagicEArc
                x1={magicArc.x1}
                x2={magicArc.x2}
                width={magicArc.width}
                active={arcLit}
                heightClassName="h-8"
              />
            )}

            {item.target_graphemes.map((_, idx) => {
              const placed = slots[idx];
              const isChangedSlot = isMutationStep && item.changed_index === idx;
              const isSelected = selectedSlotIdx === idx;
              const isDropTarget = hoveredSlotIdx === idx;
              const isSlideLit =
                solved && (slideDone || activeSlideIdx === idx);

              const solvedSeg = solved ? item.word_token?.segments?.[idx] : undefined;
              const placedSeg: WordSegment | null = placed
                ? solvedSeg ?? {
                    text: placed.text,
                    grapheme_id: placed.grapheme_id,
                    kind:
                      placed.grapheme_id === "magic_e" ||
                      (placed.text === "e" && magicIndices?.silentIdx === idx)
                        ? "silent_e"
                        : placed.text.length > 1 ||
                            DIGRAPHS.includes(placed.text.toLowerCase())
                          ? "digraph"
                          : SINGLE_VOWELS.has(placed.text.toLowerCase())
                            ? "short_vowel"
                            : "consonant",
                    audio_url: placed.audio_url,
                    scaffold_level: placed.scaffold_level,
                  }
                : null;

              const presentation = placedSeg
                ? resolveSegmentPresentation(
                    placedSeg,
                    item.word_token ?? { is_sight_word: false },
                    effectiveScaffold,
                    TILE_BUILDER_CONFIG,
                    hintActive,
                    isSlideLit
                  )
                : null;

              const slotBoxPalette = !placed
                ? isChangedSlot
                  ? "animate-slot-pulse border-amber-400 bg-amber-50 text-slate-300"
                  : isSelected
                    ? "border-sky-400 bg-sky-50 ring-4 ring-sky-200 text-slate-300"
                    : "border-dashed border-slate-300 bg-white/75 text-slate-300"
                : presentation?.isDigraph && presentation.flags.colorCode
                  ? "border-teal-400 bg-teal-50"
                  : presentation?.isSilentE && presentation.flags.mutedSilentE
                    ? "border-slate-300 bg-slate-50"
                    : presentation?.isLongVowel && presentation.flags.colorCode
                      ? "border-rose-400 bg-rose-50"
                      : "border-purple-300 bg-white";

              return (
                <button
                  key={`slot-${idx}`}
                  ref={(el) => {
                    slotRefs.current[idx] = el;
                  }}
                  type="button"
                  data-elkonin-slot={idx}
                  data-changed-slot={isChangedSlot ? "true" : "false"}
                  data-slide-lit={isSlideLit ? "true" : "false"}
                  data-segment-scaffold={presentation?.scaffold}
                  aria-label={`Sound box ${idx + 1}${placed ? `: ${placed.text}` : " empty"}`}
                  onClick={() => handleSlotTap(idx)}
                  className={`tactile-btn game-tile relative flex h-24 min-w-[84px] items-center justify-center rounded-3xl border-4 px-5 text-4xl font-bold shadow-lg transition-all duration-150 sm:h-28 sm:min-w-[100px] sm:text-5xl ${
                    isSlideLit
                      ? "scale-110 border-amber-400 bg-gradient-to-b from-amber-50 via-pink-50 to-white ring-6 ring-amber-300/80 shadow-xl"
                      : isDropTarget
                        ? "scale-105 border-pink-500 bg-pink-50 ring-4 ring-pink-300"
                        : slotBoxPalette
                  }`}
                >
                  {placed && presentation ? (
                    <span className="relative inline-block leading-none">
                      <span
                        data-segment-kind={placedSeg?.kind}
                        className={`inline-block ${presentation.textClass}`}
                      >
                        {presentation.displayText}
                      </span>
                      <DigraphCueMark style={presentation.digraphCue} />
                    </span>
                  ) : isChangedSlot ? (
                    <Sparkles className="h-8 w-8 text-amber-400" />
                  ) : (
                    <span className="h-3 w-3 rounded-full bg-slate-200" />
                  )}
                </button>
              );
            })}
          </div>

          {solved && (
            <div className="flex w-full min-w-[280px] max-w-xl flex-col items-center gap-3">
              <SoundSlider
                steps={item.target_graphemes.length}
                stepSpans={slotSliderSpans}
                mode="word"
                resetKey={item.item_id}
                label="Slide your finger to read it!"
                onProgress={(idx) => setActiveSlideIdx(idx)}
                onComplete={handleSlideComplete}
              />

              <button
                type="button"
                onClick={() => void finishAndAdvance()}
                className={`tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl px-7 text-lg font-bold shadow-lg transition-all ${
                  slideDone
                    ? "bg-gradient-to-r from-emerald-400 to-teal-500 text-white"
                    : "border-2 border-slate-200 bg-white text-[#2a2138]"
                }`}
              >
                <span>Next</span>
                <ArrowRight className="h-5 w-5" />
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Bottom Grapheme Tile Bank */}
      <div
        className={`flex w-full max-w-4xl flex-wrap items-center justify-center gap-3 rounded-[2rem] border-4 border-white/90 bg-white/85 px-5 py-4 shadow-xl backdrop-blur-sm transition-opacity sm:gap-4 ${
          listenLocked ? "animate-pulse opacity-75 ring-4 ring-amber-300/70" : ""
        }`}
      >
        {item.tile_bank.map((tile) => {
          const isDigraph =
            tile.text.length > 1 || DIGRAPHS.includes(tile.text.toLowerCase());
          const isMagicE =
            tile.grapheme_id === "magic_e" || tile.audio_url === null;
          const tileKind: WordSegment["kind"] = isMagicE
            ? "silent_e"
            : isDigraph
              ? "digraph"
              : SINGLE_VOWELS.has(tile.text.toLowerCase())
                ? "short_vowel"
                : "consonant";
          const { flags: tileFlags } = resolveSegmentFlags(
            {
              grapheme_id: tile.grapheme_id,
              kind: tileKind,
              scaffold_level: tile.scaffold_level,
            },
            effectiveScaffold,
            TILE_BUILDER_CONFIG,
            hintActive
          );
          const showDigraphHelper = isDigraph && tileFlags.colorCode;
          const showMagicEHelper = isMagicE && tileFlags.mutedSilentE;

          return (
            <button
              key={`${tile.grapheme_id}-${tile.text}`}
              type="button"
              data-tile={tile.text}
              disabled={solved}
              onPointerDown={(e) => handleTilePointerDown(e, tile)}
              onPointerMove={handleTilePointerMove}
              onPointerUp={handleTilePointerUp}
              onPointerCancel={(e) => {
                if (dragging && e.pointerId === dragging.pointerId) {
                  setDragging(null);
                  setHoveredSlotIdx(null);
                }
              }}
              style={{ touchAction: "none" }}
              className={`tactile-btn game-tile kid-target flex h-20 min-w-[82px] cursor-grab items-center justify-center rounded-2xl border-b-[6px] px-5 text-4xl font-bold shadow-md active:cursor-grabbing disabled:opacity-50 sm:h-[86px] sm:min-w-[92px] ${
                showDigraphHelper
                  ? "border-teal-600 bg-gradient-to-b from-teal-100 to-teal-200 text-[#0f766e]"
                  : showMagicEHelper
                    ? "border-slate-400 bg-gradient-to-b from-slate-100 to-slate-200 text-slate-500"
                    : "border-amber-500 bg-gradient-to-b from-amber-100 to-yellow-200 text-[#2a2138]"
              }`}
            >
              <span className="relative inline-block leading-none">
                <span>{tile.text}</span>
                {isDigraph && <DigraphCueMark style={tileFlags.digraphCue} />}
              </span>
            </button>
          );
        })}
      </div>

      {dragging && dragging.moved && (
        <div
          style={{
            transform: `translate3d(${dragging.x - 44}px, ${dragging.y - 44}px, 0)`,
          }}
          className="pointer-events-none fixed top-0 left-0 z-50 flex h-[88px] min-w-[88px] items-center justify-center rounded-2xl border-4 border-pink-400 bg-white/95 px-5 text-4xl font-bold text-[#2a2138] shadow-2xl"
        >
          {dragging.tile.text}
        </div>
      )}
    </div>
  );
};

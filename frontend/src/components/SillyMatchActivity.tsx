import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, Eye, SkipForward, Sparkles, Users, Volume2, Wand2 } from "lucide-react";
import { recordTrial } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type {
  Profile,
  SentenceToken,
  SillyChoice,
  SillyMatchItem,
  TrialResponse,
} from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";
import { SoundSlider } from "./SoundSlider";
import {
  SOUND_SLIDER_RAIL_INSET_PX,
  countTrackableUnits,
  measureSentenceSliderGeometry,
  type MeasuredSliderGeometry,
} from "../utils/sliderGeometry";

interface SillyMatchActivityProps {
  item: SillyMatchItem;
  playPromptAudio?: boolean;
  childId: string;
  sessionId: string;
  nodeId: string;
  profile: Profile;
  onComplete: (result: TrialResponse | null) => void | Promise<void>;
  onSkip?: () => void;
}

const TURN_DIM_WORDS = new Set(["a", "is", "in", "the"]);

function cleanWordLower(raw: string): string {
  return raw.replace(/[^a-zA-Z'-]/g, "").toLowerCase();
}

export const SillyMatchActivity: React.FC<SillyMatchActivityProps> = ({
  item,
  playPromptAudio = true,
  childId,
  sessionId,
  nodeId,
  profile,
  onComplete,
  onSkip,
}) => {
  const [matchedSceneId, setMatchedSceneId] = useState<string | null>(null);
  const [wobbleSceneId, setWobbleSceneId] = useState<string | null>(null);
  const [wrongScenes, setWrongScenes] = useState<Set<string>>(new Set());
  const [picturesRevealed, setPicturesRevealed] = useState(false);
  const [hintRevealed, setHintRevealed] = useState(false);
  const [takeTurns, setTakeTurns] = useState(false);
  const [speechBubble, setSpeechBubble] = useState<string | null>(null);
  const [trackedPos, setTrackedPos] = useState<{
    wordIdx: number;
    segmentIdx: number;
  } | null>(null);
  const [sliderGeo, setSliderGeo] = useState<MeasuredSliderGeometry | null>(null);
  const cardRef = useRef<HTMLDivElement | null>(null);
  const sentenceWrapRef = useRef<HTMLDivElement | null>(null);
  const textRowRef = useRef<HTMLDivElement | null>(null);
  const wordRefs = useRef<Array<HTMLSpanElement | null>>([]);

  const mountedAtRef = useRef<number>(performance.now());
  const attemptsRef = useRef<number>(0);
  const submittingRef = useRef<boolean>(false);
  const assistedRef = useRef<boolean>(false);
  const advanceTimerRef = useRef<number | null>(null);
  const postAudioTimerRef = useRef<number | null>(null);
  const advanceSeqRef = useRef<number>(0);
  const pendingTrialsRef = useRef<Promise<TrialResponse | null>[]>([]);
  const latestResultRef = useRef<TrialResponse | null>(null);
  const hadRetryRef = useRef<boolean>(false);
  const hasAdvancedRef = useRef<boolean>(false);

  const clearAdvanceTimers = useCallback(() => {
    advanceSeqRef.current += 1;
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    if (postAudioTimerRef.current !== null) {
      window.clearTimeout(postAudioTimerRef.current);
      postAudioTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    clearAdvanceTimers();
    setMatchedSceneId(null);
    setWobbleSceneId(null);
    setWrongScenes(new Set());
    setPicturesRevealed(false);
    setHintRevealed(false);
    setSpeechBubble(null);
    setTrackedPos(null);

    // Silently preload images in memory so reveal is instant without showing <img> tags early
    for (const choice of item.choices) {
      if (choice.image_url) {
        const preload = new window.Image();
        preload.src = choice.image_url;
      }
    }

    mountedAtRef.current = performance.now();
    attemptsRef.current = 0;
    submittingRef.current = false;
    assistedRef.current = false;
    pendingTrialsRef.current = [];
    latestResultRef.current = null;
    hadRetryRef.current = false;
    hasAdvancedRef.current = false;

    if (playPromptAudio && item.prompt_audio_url) {
      void player.playUrl(item.prompt_audio_url);
    }

    return () => {
      clearAdvanceTimers();
    };
  }, [item, playPromptAudio, clearAdvanceTimers]);

  const finishAndAdvance = useCallback(async () => {
    if (hasAdvancedRef.current) return;
    hasAdvancedRef.current = true;
    clearAdvanceTimers();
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
  }, [onComplete, clearAdvanceTimers]);

  const scheduleAdvanceAfterAudio = useCallback(
    (audioPromise: Promise<void>, minDelayMs: number) => {
      clearAdvanceTimers();
      const seq = advanceSeqRef.current;
      const postAudioPadMs = 600;
      const safetyTimeoutMs = 12000;

      const waitMin = new Promise<void>((resolve) => {
        if (minDelayMs <= 0) {
          resolve();
          return;
        }
        advanceTimerRef.current = window.setTimeout(() => {
          advanceTimerRef.current = null;
          resolve();
        }, minDelayMs);
      });

      const waitAudioWithPad = audioPromise
        .catch(() => undefined)
        .then(
          () =>
            new Promise<void>((resolve) => {
              if (advanceSeqRef.current !== seq || hasAdvancedRef.current) {
                resolve();
                return;
              }
              postAudioTimerRef.current = window.setTimeout(() => {
                postAudioTimerRef.current = null;
                resolve();
              }, postAudioPadMs);
            })
        );

      const safetyTimer = window.setTimeout(() => {
        if (advanceSeqRef.current === seq && !hasAdvancedRef.current) {
          void finishAndAdvance();
        }
      }, safetyTimeoutMs);

      void Promise.all([waitMin, waitAudioWithPad]).then(() => {
        window.clearTimeout(safetyTimer);
        if (advanceSeqRef.current === seq && !hasAdvancedRef.current) {
          void finishAndAdvance();
        }
      });
    },
    [clearAdvanceTimers, finishAndAdvance]
  );

  const revealPictures = useCallback(
    (trigger: "slider" | "parent_button") => {
      setPicturesRevealed((prev) => {
        if (prev) return prev;
        soundFx.playStarShine();
        telemetry.track(childId, {
          session_id: sessionId,
          mode: "together",
          node_id: nodeId,
          screen: "silly_match",
          event_type: "silly_match_pictures_revealed",
          target_id: item.sentence_id,
          payload: { trigger },
        });
        return true;
      });
    },
    [childId, item.sentence_id, nodeId, sessionId]
  );

  const handlePickScene = (choice: SillyChoice) => {
    if (!picturesRevealed || submittingRef.current || matchedSceneId) return;
    submittingRef.current = true;

    const nowMs = Math.round(performance.now() - mountedAtRef.current);
    attemptsRef.current += 1;
    const attemptNum = attemptsRef.current;
    const assisted = assistedRef.current || attemptNum > 1;

    if (choice.is_target) {
      clearAdvanceTimers();
      setSpeechBubble(null);
      setMatchedSceneId(choice.scene_id);
      soundFx.playSuccessChime();
      const sentenceAudioPromise = item.sentence_audio_url
        ? player.playUrl(item.sentence_audio_url)
        : Promise.resolve();
      recorder.markEvent(`Silly Match solved: ${item.sentence_text}`);
      telemetry.track(childId, {
        session_id: sessionId,
        mode: "together",
        node_id: nodeId,
        screen: "silly_match",
        event_type: "silly_match_solve",
        target_id: item.sentence_id,
        duration_ms: nowMs,
        payload: { attempts: attemptNum, assisted, take_turns: takeTurns },
      });

      const trialPromise = (async () => {
        const res = await recordTrial(childId, {
          session_id: sessionId,
          node_id: nodeId,
          skill_id: item.skill_id,
          activity_type: "silly_match",
          target_word: item.sentence_id,
          prompt_text: item.sentence_text,
          scaffold_level: item.scaffold_level,
          response_json: {
            item_id: item.item_id,
            scene_id: choice.scene_id,
            attempts: attemptNum,
            assisted,
          },
          correct: true,
          rt_ms: nowMs,
          first_tap_ms: nowMs,
          distractor_chosen: null,
          audio_clip_id: null,
          mode: "together",
        }).catch(() => null);

        if (res?.queue_retry) hadRetryRef.current = true;
        latestResultRef.current = res;
        return res;
      })();

      pendingTrialsRef.current.push(trialPromise);
      scheduleAdvanceAfterAudio(sentenceAudioPromise, 2100);
    } else {
      soundFx.playOopsTone();
      setWobbleSceneId(choice.scene_id);
      setWrongScenes((prev) => new Set(prev).add(choice.scene_id));
      recorder.markEvent(`Silly Match miss (${item.sentence_text}): ${choice.scene_id}`);
      telemetry.track(childId, {
        session_id: sessionId,
        mode: "together",
        node_id: nodeId,
        screen: "silly_match",
        event_type: "silly_match_miss",
        target_id: choice.scene_id,
        duration_ms: nowMs,
        payload: { sentence_id: item.sentence_id, attempts: attemptNum },
      });

      const trialPromise = (async () => {
        const res = await recordTrial(childId, {
          session_id: sessionId,
          node_id: nodeId,
          skill_id: item.skill_id,
          activity_type: "silly_match",
          target_word: item.sentence_id,
          prompt_text: item.sentence_text,
          scaffold_level: item.scaffold_level,
          response_json: {
            item_id: item.item_id,
            scene_id: choice.scene_id,
            attempts: attemptNum,
            assisted: assistedRef.current,
          },
          correct: false,
          rt_ms: nowMs,
          first_tap_ms: nowMs,
          distractor_chosen: choice.scene_id,
          audio_clip_id: null,
          mode: "together",
        }).catch(() => null);

        if (res?.queue_retry) hadRetryRef.current = true;
        if (res?.hasty_tap) {
          setSpeechBubble("Whoa speedy! Read every word carefully!");
          void player.playUrl(res.hasty_audio_url);
        }
        return res;
      })();

      pendingTrialsRef.current.push(trialPromise);

      window.setTimeout(() => {
        setWobbleSceneId((prev) => (prev === choice.scene_id ? null : prev));
        submittingRef.current = false;
      }, 450);
    }
  };

  const handleSkipSentence = () => {
    if (!onSkip || submittingRef.current || matchedSceneId) return;
    player.stop();
    recorder.markEvent(`Silly Match skipped: ${item.sentence_text}`);
    telemetry.track(childId, {
      session_id: sessionId,
      mode: "together",
      node_id: nodeId,
      screen: "silly_match",
      event_type: "silly_match_skip",
      target_id: item.sentence_id,
    });
    onSkip();
  };

  const tokens: SentenceToken[] =
    item.sentence_tokens && item.sentence_tokens.length > 0
      ? item.sentence_tokens
      : item.sentence_text.split(/\s+/).map((w) => ({
          word: w,
          word_token: buildFallbackPhonicsWord(w, item.scaffold_level),
        }));

  const fallbackStepCount = useMemo(() => countTrackableUnits(tokens), [tokens]);

  useLayoutEffect(() => {
    wordRefs.current.length = tokens.length;

    const fitAndMeasure = () => {
      const card = cardRef.current;
      const wrap = sentenceWrapRef.current;
      if (!card || !wrap || tokens.length === 0) return;

      const firstWord = wordRefs.current[0];
      const lastWord = wordRefs.current[tokens.length - 1];
      if (!firstWord || !lastWord) return;

      const cardStyle = window.getComputedStyle(card);
      const innerWidth =
        card.clientWidth -
        parseFloat(cardStyle.paddingLeft || "0") -
        parseFloat(cardStyle.paddingRight || "0");
      const targetWordsWidth = Math.max(
        160,
        innerWidth - SOUND_SLIDER_RAIL_INSET_PX * 2 - 4
      );

      const viewportH = window.innerHeight || 800;
      const maxFontPx = Math.min(82, Math.max(44, Math.floor(viewportH * 0.105)));
      const minFontPx = 22;

      const applyFont = (px: number) => {
        wrap.style.setProperty("--silly-line-font", `${px.toFixed(1)}px`);
      };

      const readWordsWidth = () =>
        lastWord.getBoundingClientRect().right - firstWord.getBoundingClientRect().left;

      let currentFont = 48;
      applyFont(currentFont);
      let measuredWidth = readWordsWidth();

      if (measuredWidth > 0) {
        for (let pass = 0; pass < 2; pass += 1) {
          const nextFont = Math.max(
            minFontPx,
            Math.min(maxFontPx, currentFont * (targetWordsWidth / measuredWidth))
          );
          if (Math.abs(nextFont - currentFont) < 0.3) break;
          currentFont = nextFont;
          applyFont(currentFont);
          measuredWidth = readWordsWidth();
          if (measuredWidth <= 0) break;
        }

        if (measuredWidth > targetWordsWidth && currentFont > minFontPx) {
          currentFont = Math.max(
            minFontPx,
            currentFont * ((targetWordsWidth - 2) / measuredWidth)
          );
          applyFont(currentFont);
        }
      }

      const geo = measureSentenceSliderGeometry(wrap, wordRefs.current);
      setSliderGeo(geo);
    };

    fitAndMeasure();
    const rafId = window.requestAnimationFrame(fitAndMeasure);
    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready.then(fitAndMeasure).catch(() => undefined);
    }
    const card = cardRef.current;
    const ro =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(fitAndMeasure) : null;
    if (ro && card) ro.observe(card);
    window.addEventListener("resize", fitAndMeasure);
    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", fitAndMeasure);
    };
  }, [item.item_id, item.sentence_text, item.scaffold_level, hintRevealed, tokens.length]);

  return (
    <div className="relative flex h-full w-full flex-col items-center justify-between gap-2 px-3 py-2 sm:gap-3 sm:px-4 sm:py-3">
      <div
        ref={cardRef}
        data-testid="silly-sentence-card"
        className="flex w-full shrink-0 flex-col items-center rounded-[2rem] border-4 border-amber-200 bg-white/95 px-2 py-2.5 shadow-lg sm:px-3 sm:py-3"
      >
        <div
          ref={sentenceWrapRef}
          style={{ ["--silly-line-font" as string]: "48px" }}
          className="inline-flex max-w-full flex-col items-stretch gap-1"
        >
          <div
            ref={textRowRef}
            style={{
              fontSize: "var(--silly-line-font, 48px)",
              columnGap: "clamp(10px, 0.32em, 20px)",
            }}
            className="flex flex-nowrap items-baseline justify-center px-7"
          >
            {tokens.map((tok, idx) => {
              const clean = cleanWordLower(tok.word);
              const dimmedForTurn =
                takeTurns &&
                (TURN_DIM_WORDS.has(clean) || Boolean(tok.word_token?.is_sight_word));
              const isWordActive = trackedPos?.wordIdx === idx;
              return (
                <span
                  key={`${idx}-${tok.word}`}
                  ref={(el) => {
                    wordRefs.current[idx] = el;
                  }}
                  className={`inline-flex shrink-0 transition-opacity ${
                    dimmedForTurn ? "opacity-45" : ""
                  }`}
                >
                  <PhonicsWord
                    wordData={tok.word_token}
                    preset="reading"
                    hintRevealed={hintRevealed}
                    activeSegmentIdx={isWordActive ? trackedPos.segmentIdx : null}
                    telemetryContext={{
                      childId,
                      sessionId,
                      mode: "together",
                      nodeId,
                      screen: "silly_match",
                    }}
                    onPhonemeTap={() => {
                      assistedRef.current = true;
                    }}
                    size="lg"
                    className={`!text-[1em] ${
                      isWordActive
                        ? "rounded-2xl bg-amber-50/90 ring-2 ring-amber-300/90 transition-colors"
                        : "transition-colors"
                    }`}
                  />
                </span>
              );
            })}
          </div>

          <SoundSlider
            key={item.item_id}
            mode="sentence"
            steps={sliderGeo?.stepSpans.length ?? fallbackStepCount}
            stepSpans={sliderGeo?.stepSpans}
            wordSpans={sliderGeo?.wordSpans}
            resetKey={item.item_id}
            onProgress={(stepIdx) => {
              if (stepIdx === null || !sliderGeo?.stepSpans[stepIdx]) {
                setTrackedPos(null);
                return;
              }
              const span = sliderGeo.stepSpans[stepIdx];
              setTrackedPos({ wordIdx: span.wordIdx, segmentIdx: span.segmentIdx });
            }}
            onComplete={() => {
              setTrackedPos(null);
              telemetry.track(childId, {
                session_id: sessionId,
                mode: "together",
                node_id: nodeId,
                screen: "silly_match",
                event_type: "sound_slider_complete",
                target_id: item.sentence_id,
              });
              revealPictures("slider");
            }}
            className="w-full"
          />
        </div>
      </div>

      <div className="grid min-h-0 w-full max-w-5xl flex-1 grid-cols-1 items-center gap-4 sm:grid-cols-3 sm:gap-6">
        {!picturesRevealed
          ? item.choices.map((choice, idx) => (
              <div
                key={`curtain-${choice.scene_id}`}
                data-testid="silly-picture-curtain"
                aria-hidden={idx !== 1}
                className="relative flex flex-col overflow-hidden rounded-[1.75rem] border-[6px] border-white bg-gradient-to-br from-[#fef3c7] via-[#fce7f3] to-[#e0f2fe] p-2 shadow-xl"
              >
                <div className="flex aspect-[4/3] w-full flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-amber-300/80 bg-white/45 px-4 text-center">
                  <span className="flex h-12 w-12 items-center justify-center rounded-full bg-white/85 text-amber-500 shadow-sm">
                    <Sparkles className="h-6 w-6" />
                  </span>
                  {idx === 1 && (
                    <span className="text-base font-bold text-[#5b4675]">
                      Read the sentence first!
                    </span>
                  )}
                </div>
              </div>
            ))
          : item.choices.map((choice) => {
              const isMatched = matchedSceneId === choice.scene_id;
              const isWobbling = wobbleSceneId === choice.scene_id;
              const wasWrong = wrongScenes.has(choice.scene_id);

              return (
                <button
                  key={choice.scene_id}
                  type="button"
                  data-scene-id={choice.scene_id}
                  disabled={Boolean(matchedSceneId)}
                  onClick={() => handlePickScene(choice)}
                  className={`tactile-btn kid-target group relative flex flex-col overflow-hidden rounded-[1.75rem] border-[6px] bg-white p-2 shadow-xl transition-all ${
                    isWobbling ? "animate-wobble" : ""
                  } ${
                    isMatched
                      ? "scale-105 border-emerald-400 ring-8 ring-emerald-200"
                      : wasWrong
                        ? "border-slate-200 opacity-55"
                        : "border-white"
                  }`}
                >
                  <div className="aspect-[4/3] w-full overflow-hidden rounded-2xl bg-amber-50">
                    <img
                      src={choice.image_url}
                      alt={isMatched ? choice.caption : "Story scene choice"}
                      draggable={false}
                      className="h-full w-full object-cover"
                    />
                  </div>

                  {isMatched && (
                    <div className="mt-2 flex items-center justify-center gap-1.5 rounded-xl bg-emerald-500 px-3 py-1.5 text-sm font-bold text-white">
                      <Sparkles className="h-4 w-4" />
                      <span>{choice.caption}</span>
                    </div>
                  )}
                </button>
              );
            })}
      </div>

      <div className="flex min-h-16 w-full shrink-0 items-center justify-between gap-2 px-1">
        <div className="flex min-w-0 items-center gap-2">
          <CompanionAvatar
            avatarId={profile.avatar_id}
            equippedProps={profile.equipped_props}
            danceStyle={matchedSceneId ? "muppet_wiggle" : null}
            size="sm"
          />
          {speechBubble && (
            <div className="max-w-[260px] rounded-2xl border-2 border-amber-200 bg-white/95 px-3.5 py-2 text-left text-xs font-bold text-[#2a2138] shadow-md sm:text-sm">
              {speechBubble}
            </div>
          )}
        </div>

        <div className="flex items-center justify-center gap-2">
          {item.scaffold_level === 1 && !hintRevealed && (
            <button
              type="button"
              onClick={() => {
                soundFx.playStarShine();
                assistedRef.current = true;
                setHintRevealed(true);
              }}
              aria-label="Pip sparkle hint"
              className="tactile-btn kid-target flex h-14 w-14 items-center justify-center rounded-2xl border-2 border-amber-300 bg-amber-100 text-amber-800 shadow"
            >
              <Wand2 className="h-6 w-6" />
            </button>
          )}
          {matchedSceneId && item.sentence_audio_url && (
            <button
              type="button"
              onClick={() => {
                clearAdvanceTimers();
                const replayPromise = player.playUrl(item.sentence_audio_url);
                scheduleAdvanceAfterAudio(replayPromise, 0);
              }}
              aria-label="Hear full sentence"
              className="tactile-btn kid-target flex h-14 w-14 items-center justify-center rounded-2xl bg-sky-500 text-white shadow-lg"
            >
              <Volume2 className="h-6 w-6" />
            </button>
          )}
          {matchedSceneId && (
            <button
              type="button"
              onClick={() => void finishAndAdvance()}
              className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-lg"
            >
              <span>Next</span>
              <ArrowRight className="h-6 w-6" />
            </button>
          )}
        </div>

        {/* Quiet Grown-Up Controls */}
        <div className="flex shrink-0 items-center gap-1.5">
          {!picturesRevealed && !matchedSceneId && (
            <button
              type="button"
              data-testid="reveal-pictures-btn"
              aria-label="Show pictures"
              title="Parent: Reveal picture choices after reading aloud"
              onClick={() => revealPictures("parent_button")}
              className="tactile-btn flex h-9 items-center gap-1 rounded-xl border border-amber-300 bg-amber-50/90 px-2.5 text-[11px] font-bold text-amber-800 shadow-sm hover:bg-amber-100"
            >
              <Eye className="h-3.5 w-3.5" />
              <span>Show Pictures</span>
            </button>
          )}

          <button
            type="button"
            aria-pressed={takeTurns}
            onClick={() => {
              const next = !takeTurns;
              setTakeTurns(next);
              telemetry.track(childId, {
                session_id: sessionId,
                mode: "together",
                node_id: nodeId,
                screen: "silly_match",
                event_type: "take_turns_toggle",
                target_id: item.sentence_id,
                payload: { active: next },
              });
            }}
            title="Parent: Dim sight words (a, is, in, the) to take turns"
            className={`tactile-btn flex h-9 items-center gap-1 rounded-xl border px-2.5 text-[11px] font-bold shadow-sm ${
              takeTurns
                ? "border-indigo-300 bg-indigo-100 text-indigo-900"
                : "border-slate-200 bg-white/85 text-slate-600"
            }`}
          >
            <Users className="h-3.5 w-3.5" />
            <span>Take Turns</span>
          </button>

          {onSkip && !matchedSceneId && (
            <button
              type="button"
              onClick={handleSkipSentence}
              aria-label="Skip sentence"
              title="Parent: Skip this sentence"
              className="tactile-btn flex h-9 items-center gap-1 rounded-xl border border-slate-200 bg-white/85 px-2.5 text-[11px] font-bold text-slate-600 shadow-sm hover:bg-slate-50"
            >
              <SkipForward className="h-3.5 w-3.5" />
              <span>Skip</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
};

import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Sparkles, Volume2, Wand2 } from "lucide-react";
import { recordTrial } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type { Profile, TrialResponse, WordDoorChoice, WordDoorsItem } from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord } from "./PhonicsWord";

interface WordDoorsActivityProps {
  item: WordDoorsItem;
  playPromptAudio?: boolean;
  childId: string;
  sessionId: string;
  nodeId: string;
  profile: Profile;
  onComplete: (result: TrialResponse | null) => void | Promise<void>;
}

const DOOR_ENABLE_MIN_DELAY_MS = 1500;
const DOOR_ENABLE_MAX_DELAY_MS = 2200;

const DOOR_PALETTES = [
  "from-sky-100 via-white to-indigo-100 border-sky-400",
  "from-rose-100 via-white to-amber-100 border-rose-400",
  "from-emerald-100 via-white to-teal-100 border-teal-400",
];

export const WordDoorsActivity: React.FC<WordDoorsActivityProps> = ({
  item,
  playPromptAudio = true,
  childId,
  sessionId,
  nodeId,
  profile,
  onComplete,
}) => {
  const [solvedWord, setSolvedWord] = useState<string | null>(null);
  const [wobbleWord, setWobbleWord] = useState<string | null>(null);
  const [wrongWords, setWrongWords] = useState<Set<string>>(new Set());
  const [hintRevealed, setHintRevealed] = useState(false);
  const [speechBubble, setSpeechBubble] = useState<string | null>(null);
  const [doorsReady, setDoorsReady] = useState(false);

  const mountedAtRef = useRef<number>(performance.now());
  const attemptsRef = useRef<number>(0);
  const submittingRef = useRef<boolean>(false);
  const advanceTimerRef = useRef<number | null>(null);
  const pendingTrialsRef = useRef<Promise<TrialResponse | null>[]>([]);
  const latestResultRef = useRef<TrialResponse | null>(null);
  const hadRetryRef = useRef<boolean>(false);
  const hintUsedRef = useRef<boolean>(false);
  const hasAdvancedRef = useRef<boolean>(false);

  useEffect(() => {
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    setSolvedWord(null);
    setWobbleWord(null);
    setWrongWords(new Set());
    setHintRevealed(false);
    setSpeechBubble(null);
    setDoorsReady(false);

    mountedAtRef.current = performance.now();
    attemptsRef.current = 0;
    submittingRef.current = false;
    pendingTrialsRef.current = [];
    latestResultRef.current = null;
    hadRetryRef.current = false;
    hintUsedRef.current = false;
    hasAdvancedRef.current = false;

    // Play target word FIRST so fast taps never skip the target audio
    const audioDone =
      playPromptAudio && item.prompt_audio_url
        ? player.playSequence([item.target_audio_url, item.prompt_audio_url])
        : player.playUrl(item.target_audio_url);

    let cancelled = false;
    let minTimer: number | null = null;
    let safetyTimer: number | null = null;

    const minTimerDone = new Promise<void>((resolve) => {
      minTimer = window.setTimeout(resolve, DOOR_ENABLE_MIN_DELAY_MS);
    });
    const maxSafetyDone = new Promise<void>((resolve) => {
      safetyTimer = window.setTimeout(resolve, DOOR_ENABLE_MAX_DELAY_MS);
    });

    void Promise.race([
      maxSafetyDone,
      Promise.all([minTimerDone, audioDone]),
    ]).then(() => {
      if (!cancelled) {
        setDoorsReady(true);
      }
    });

    return () => {
      cancelled = true;
      if (minTimer !== null) {
        window.clearTimeout(minTimer);
      }
      if (safetyTimer !== null) {
        window.clearTimeout(safetyTimer);
      }
      if (advanceTimerRef.current !== null) {
        window.clearTimeout(advanceTimerRef.current);
      }
    };
  }, [item, playPromptAudio]);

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

  const handleChooseDoor = (choice: WordDoorChoice) => {
    if (!doorsReady || submittingRef.current || solvedWord) return;
    submittingRef.current = true;

    const nowMs = Math.round(performance.now() - mountedAtRef.current);
    attemptsRef.current += 1;
    const attemptNum = attemptsRef.current;
    const assisted = hintUsedRef.current || attemptNum > 1;

    if (choice.is_target) {
      // Synchronous celebration BEFORE any async API call
      setSpeechBubble(null);
      setSolvedWord(choice.word);
      soundFx.playSuccessChime();
      void player.playUrl(item.target_audio_url);
      recorder.markEvent(`Word Door solved: ${item.target_word}`);
      telemetry.track(childId, {
        session_id: sessionId,
        mode: "together",
        node_id: nodeId,
        screen: "word_doors",
        event_type: "word_doors_solve",
        target_id: item.target_word,
        duration_ms: nowMs,
        payload: { attempts: attemptNum, assisted },
      });

      const trialPromise = (async () => {
        const res = await recordTrial(childId, {
          session_id: sessionId,
          node_id: nodeId,
          skill_id: item.skill_id,
          activity_type: "word_doors",
          target_word: item.target_word,
          prompt_text: item.target_word,
          scaffold_level: item.scaffold_level,
          response_json: {
            item_id: item.item_id,
            chosen: choice.word,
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
      advanceTimerRef.current = window.setTimeout(() => {
        void finishAndAdvance();
      }, 1150);
    } else {
      // Synchronous neutral oops + wobble BEFORE any async API call
      soundFx.playOopsTone();
      setWobbleWord(choice.word);
      setWrongWords((prev) => new Set(prev).add(choice.word));
      recorder.markEvent(`Word Door miss (${item.target_word}): tapped ${choice.word}`);
      telemetry.track(childId, {
        session_id: sessionId,
        mode: "together",
        node_id: nodeId,
        screen: "word_doors",
        event_type: "word_doors_miss",
        target_id: choice.word,
        duration_ms: nowMs,
        payload: { target_word: item.target_word, confusion_tag: choice.confusion_tag, attempts: attemptNum },
      });

      const trialPromise = (async () => {
        const res = await recordTrial(childId, {
          session_id: sessionId,
          node_id: nodeId,
          skill_id: item.skill_id,
          activity_type: "word_doors",
          target_word: item.target_word,
          prompt_text: item.target_word,
          scaffold_level: item.scaffold_level,
          response_json: {
            item_id: item.item_id,
            chosen: choice.word,
            confusion_tag: choice.confusion_tag,
            attempts: attemptNum,
            assisted: hintUsedRef.current,
          },
          correct: false,
          rt_ms: nowMs,
          first_tap_ms: nowMs,
          distractor_chosen: choice.word,
          audio_clip_id: null,
          mode: "together",
        }).catch(() => null);

        if (res?.queue_retry) hadRetryRef.current = true;
        if (res?.hasty_tap) {
          setSpeechBubble("Whoa speedy! Let's look at every sound.");
          void player.playUrl(res.hasty_audio_url);
        }
        return res;
      })();

      pendingTrialsRef.current.push(trialPromise);

      window.setTimeout(() => {
        setWobbleWord((prev) => (prev === choice.word ? null : prev));
        submittingRef.current = false;
      }, 450);
    }
  };

  return (
    <div className="relative flex h-full w-full flex-col items-center justify-between gap-4 px-4 py-4 sm:px-8 sm:py-6">
      <div className="flex w-full max-w-4xl items-center justify-between gap-4">
        <div className="flex items-center gap-4">
          <CompanionAvatar
            avatarId={profile.avatar_id}
            equippedProps={profile.equipped_props}
            danceStyle={solvedWord ? "fairy_spin" : null}
            speechText={speechBubble}
            size="sm"
          />
          <div className="rounded-2xl border-2 border-purple-200 bg-white/90 px-4 py-2 shadow-sm">
            <p className="text-base sm:text-lg font-bold text-[#2a2138]">
              {doorsReady ? "Tap the magic door!" : "Listen closely..."}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-3">
          {item.scaffold_level === 1 && !hintRevealed && (
            <button
              type="button"
              disabled={!doorsReady}
              onClick={() => {
                soundFx.playStarShine();
                hintUsedRef.current = true;
                setHintRevealed(true);
              }}
              aria-label="Pip sparkle hint"
              className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl border-2 border-amber-300 bg-amber-100 px-4 font-bold text-amber-800 shadow transition-opacity duration-300 disabled:cursor-default disabled:opacity-50"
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
                mode: "together",
                node_id: nodeId,
                screen: "word_doors",
                event_type: "hear_word_tap",
                target_id: item.target_word,
              });
            }}
            aria-label="Hear target word"
            className={`tactile-btn kid-target flex h-18 items-center gap-3 rounded-full border-4 border-white bg-gradient-to-r from-pink-500 to-amber-400 px-7 text-xl font-bold text-white shadow-xl ${
              !doorsReady ? "motion-safe:animate-pulse ring-4 ring-amber-300" : ""
            }`}
          >
            <Volume2 className="h-8 w-8" />
            <span>Listen</span>
          </button>
        </div>
      </div>

      <div className="grid w-full max-w-4xl flex-1 grid-cols-1 items-center gap-5 py-2 sm:grid-cols-3 sm:gap-7">
        {item.choices.map((choice, idx) => {
          const isSolved = solvedWord === choice.word;
          const isWobbling = wobbleWord === choice.word;
          const wasWrong = wrongWords.has(choice.word);
          const palette = DOOR_PALETTES[idx % DOOR_PALETTES.length];

          return (
            <button
              key={choice.word}
              type="button"
              data-door-word={choice.word}
              data-doors-ready={doorsReady ? "true" : "false"}
              disabled={Boolean(solvedWord) || !doorsReady}
              onClick={() => handleChooseDoor(choice)}
              className={`tactile-btn kid-target relative flex h-56 flex-col items-center justify-center rounded-t-[4.5rem] rounded-b-3xl border-[6px] bg-gradient-to-b px-4 py-6 shadow-xl transition-all duration-300 sm:h-72 ${palette} ${
                isWobbling ? "animate-wobble" : ""
              } ${
                isSolved
                  ? "scale-105 border-emerald-400 bg-emerald-50 ring-8 ring-emerald-200"
                  : !doorsReady
                    ? "scale-[0.98] cursor-default opacity-65 saturate-75 shadow-md"
                    : wasWrong
                      ? "opacity-55"
                      : ""
              }`}
            >
              <span
                aria-hidden="true"
                className="absolute top-4 h-3 w-12 rounded-full bg-amber-300/80 shadow-inner"
              />
              <span
                aria-hidden="true"
                className="absolute right-4 top-1/2 h-5 w-5 -translate-y-1/2 rounded-full border-2 border-amber-500 bg-amber-300 shadow"
              />

              <PhonicsWord
                wordData={choice.word_token}
                hintRevealed={hintRevealed}
                autoHintOnS1={true}
                interactive={false}
                disableWordTap={true}
                size="xl"
              />

              {isSolved && (
                <div className="mt-4 flex items-center gap-1.5 rounded-full bg-emerald-500 px-4 py-1.5 text-base font-bold text-white shadow">
                  <Sparkles className="h-4 w-4" />
                  <span>Open!</span>
                </div>
              )}
            </button>
          );
        })}
      </div>

      <div className="flex h-16 items-center justify-center">
        {solvedWord && (
          <button
            type="button"
            onClick={() => void finishAndAdvance()}
            className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-lg"
          >
            <span>Next</span>
            <ArrowRight className="h-6 w-6" />
          </button>
        )}
      </div>
    </div>
  );
};

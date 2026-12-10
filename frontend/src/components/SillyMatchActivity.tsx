import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Sparkles, Volume2, Wand2 } from "lucide-react";
import { recordTrial } from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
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

interface SillyMatchActivityProps {
  item: SillyMatchItem;
  playPromptAudio?: boolean;
  childId: string;
  sessionId: string;
  nodeId: string;
  profile: Profile;
  onComplete: (result: TrialResponse | null) => void | Promise<void>;
}

export const SillyMatchActivity: React.FC<SillyMatchActivityProps> = ({
  item,
  playPromptAudio = true,
  childId,
  sessionId,
  nodeId,
  profile,
  onComplete,
}) => {
  const [matchedSceneId, setMatchedSceneId] = useState<string | null>(null);
  const [wobbleSceneId, setWobbleSceneId] = useState<string | null>(null);
  const [wrongScenes, setWrongScenes] = useState<Set<string>>(new Set());
  const [hintRevealed, setHintRevealed] = useState(false);
  const [speechBubble, setSpeechBubble] = useState<string | null>(null);
  const [trackedWordIdx, setTrackedWordIdx] = useState<number | null>(null);

  const mountedAtRef = useRef<number>(performance.now());
  const attemptsRef = useRef<number>(0);
  const submittingRef = useRef<boolean>(false);
  const assistedRef = useRef<boolean>(false);
  const advanceTimerRef = useRef<number | null>(null);
  const pendingTrialsRef = useRef<Promise<TrialResponse | null>[]>([]);
  const latestResultRef = useRef<TrialResponse | null>(null);
  const hadRetryRef = useRef<boolean>(false);
  const hasAdvancedRef = useRef<boolean>(false);

  useEffect(() => {
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    setMatchedSceneId(null);
    setWobbleSceneId(null);
    setWrongScenes(new Set());
    setHintRevealed(false);
    setSpeechBubble(null);
    setTrackedWordIdx(null);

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

  const handlePickScene = (choice: SillyChoice) => {
    if (submittingRef.current || matchedSceneId) return;
    submittingRef.current = true;

    const nowMs = Math.round(performance.now() - mountedAtRef.current);
    attemptsRef.current += 1;
    const attemptNum = attemptsRef.current;
    const assisted = assistedRef.current || attemptNum > 1;

    if (choice.is_target) {
      // Synchronous celebration BEFORE any async API call
      setSpeechBubble(null);
      setMatchedSceneId(choice.scene_id);
      soundFx.playSuccessChime();
      void player.playUrl(item.sentence_audio_url);
      recorder.markEvent(`Silly Match solved: ${item.sentence_text}`);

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
            scene_id: choice.scene_id,
            attempts: attemptNum,
            assisted,
          },
          correct: true,
          rt_ms: nowMs,
          first_tap_ms: nowMs,
          distractor_chosen: null,
          audio_clip_id: null,
        }).catch(() => null);

        if (res?.queue_retry) hadRetryRef.current = true;
        latestResultRef.current = res;
        return res;
      })();

      pendingTrialsRef.current.push(trialPromise);
      advanceTimerRef.current = window.setTimeout(() => {
        void finishAndAdvance();
      }, 2100);
    } else {
      soundFx.playOopsTone();
      setWobbleSceneId(choice.scene_id);
      setWrongScenes((prev) => new Set(prev).add(choice.scene_id));
      recorder.markEvent(`Silly Match miss (${item.sentence_text}): ${choice.scene_id}`);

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
            scene_id: choice.scene_id,
            attempts: attemptNum,
            assisted: assistedRef.current,
          },
          correct: false,
          rt_ms: nowMs,
          first_tap_ms: nowMs,
          distractor_chosen: choice.scene_id,
          audio_clip_id: null,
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

  const tokens: SentenceToken[] =
    item.sentence_tokens && item.sentence_tokens.length > 0
      ? item.sentence_tokens
      : item.sentence_text.split(/\s+/).map((w) => ({
          word: w,
          word_token: buildFallbackPhonicsWord(w, item.scaffold_level),
        }));

  return (
    <div className="relative flex h-full w-full flex-col items-center justify-between gap-3 px-4 py-3 sm:px-8 sm:py-4">
      <div className="flex w-full max-w-5xl items-center gap-4">
        <CompanionAvatar
          avatarId={profile.avatar_id}
          equippedProps={profile.equipped_props}
          danceStyle={matchedSceneId ? "muppet_wiggle" : null}
          speechText={speechBubble}
          size="sm"
        />

        <div className="flex flex-1 flex-col items-center gap-2 rounded-[2rem] border-4 border-amber-200 bg-white/95 px-6 py-3 sm:px-8 sm:py-4 shadow-lg">
          <div className="flex flex-wrap items-baseline justify-center gap-x-3 gap-y-1">
            {tokens.map((tok, idx) => (
              <PhonicsWord
                key={`${idx}-${tok.word}`}
                wordData={tok.word_token}
                hintRevealed={hintRevealed}
                autoHintOnS1={true}
                onWordTap={() => {
                  assistedRef.current = true;
                }}
                onPhonemeTap={() => {
                  assistedRef.current = true;
                }}
                size="xl"
                className={
                  trackedWordIdx === idx
                    ? "rounded-2xl bg-amber-100 ring-2 ring-amber-300 transition-colors"
                    : "transition-colors"
                }
              />
            ))}
          </div>

          <SoundSlider
            key={item.item_id}
            mode="sentence"
            steps={tokens.length}
            onProgress={(stepIdx) => setTrackedWordIdx(stepIdx)}
            onComplete={() => setTrackedWordIdx(null)}
            className="w-full max-w-2xl"
          />
        </div>

        <div className="flex items-center gap-2">
          {item.scaffold_level === 1 && !hintRevealed && (
            <button
              type="button"
              onClick={() => {
                soundFx.playStarShine();
                assistedRef.current = true;
                setHintRevealed(true);
              }}
              aria-label="Pip sparkle hint"
              className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-2xl border-2 border-amber-300 bg-amber-100 text-amber-800 shadow"
            >
              <Wand2 className="h-7 w-7" />
            </button>
          )}
          {matchedSceneId && item.sentence_audio_url && (
            <button
              type="button"
              onClick={() => void player.playUrl(item.sentence_audio_url)}
              aria-label="Hear full sentence"
              className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-2xl bg-sky-500 text-white shadow-lg"
            >
              <Volume2 className="h-7 w-7" />
            </button>
          )}
        </div>
      </div>

      <div className="grid min-h-0 w-full max-w-5xl flex-1 grid-cols-1 items-center gap-4 sm:grid-cols-3 sm:gap-6">
        {item.choices.map((choice) => {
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

      <div className="flex h-14 shrink-0 items-center justify-center">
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
    </div>
  );
};

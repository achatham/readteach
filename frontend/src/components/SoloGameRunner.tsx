import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  ArrowRight,
  Gem,
  Home,
  RotateCcw,
  Sparkles,
  Star,
  Volume2,
} from "lucide-react";
import { completeSoloSession, getSrsReward, recordTrial, startSoloSession } from "../api";
import { player } from "../audio/player";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type {
  Profile,
  SoloGameType,
  SoloSessionCompleteResponse,
  SoloSessionItem,
  SoloSessionStartResponse,
  SoloVowelSlotOption,
  SoloWordChoiceOption,
} from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord, buildFallbackPhonicsWord } from "./PhonicsWord";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SwitchItActivity } from "./SwitchItActivity";

interface SoloGameRunnerProps {
  childId: string;
  gameType: SoloGameType;
  profile: Profile;
  onExitToHub: () => void;
  onExitToMap: () => void;
  onSessionCompleted?: () => void;
}

const DOOR_PALETTES = [
  "from-sky-100 via-white to-indigo-100 border-sky-400",
  "from-rose-100 via-white to-amber-100 border-rose-400",
  "from-emerald-100 via-white to-teal-100 border-teal-400",
];

const VOWEL_CHIP_PALETTES = [
  "from-violet-100 to-purple-200 border-purple-400 text-purple-950",
  "from-pink-100 to-rose-200 border-rose-400 text-rose-950",
  "from-amber-100 to-yellow-200 border-amber-400 text-amber-950",
  "from-sky-100 to-cyan-200 border-sky-400 text-sky-950",
];

export const SoloGameRunner: React.FC<SoloGameRunnerProps> = ({
  childId,
  gameType,
  profile,
  onExitToHub,
  onExitToMap,
  onSessionCompleted,
}) => {
  const [session, setSession] = useState<SoloSessionStartResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [itemIdx, setItemIdx] = useState(0);
  const [listenLocked, setListenLocked] = useState(true);
  const [calmPause, setCalmPause] = useState(false);
  const [speakerPulse, setSpeakerPulse] = useState(false);
  const [speechBubble, setSpeechBubble] = useState<string | null>(null);

  const [solvedItem, setSolvedItem] = useState(false);
  const [pickedWord, setPickedWord] = useState<string | null>(null);
  const [slottedVowel, setSlottedVowel] = useState<string | null>(null);
  const [wrongWords, setWrongWords] = useState<Set<string>>(new Set());
  const [contrastWord, setContrastWord] = useState<string | null>(null);
  const [contrastVowel, setContrastVowel] = useState<string | null>(null);

  const [completion, setCompletion] = useState<SoloSessionCompleteResponse | null>(
    null
  );
  const [scratchRevealed, setScratchRevealed] = useState(false);
  const [finishing, setFinishing] = useState(false);

  const itemMountedAtRef = useRef<number>(performance.now());
  const unlockedAtRef = useRef<number | null>(null);
  const attemptsOnItemRef = useRef<number>(0);
  const firstTryCorrectRef = useRef<number>(0);
  const hastyCountRef = useRef<number>(0);
  const rapidMissStreakRef = useRef<number>(0);
  const advanceTimerRef = useRef<number | null>(null);
  const calmTimerRef = useRef<number | null>(null);
  const pendingTrialsRef = useRef<Promise<unknown>[]>([]);

  const loadNewBurst = useCallback(async () => {
    player.stop();
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    if (calmTimerRef.current !== null) {
      window.clearTimeout(calmTimerRef.current);
      calmTimerRef.current = null;
    }
    setLoading(true);
    setErrorMsg(null);
    setCompletion(null);
    setScratchRevealed(false);
    setFinishing(false);
    setItemIdx(0);
    setCalmPause(false);
    setSpeechBubble(null);
    firstTryCorrectRef.current = 0;
    hastyCountRef.current = 0;
    rapidMissStreakRef.current = 0;
    pendingTrialsRef.current = [];

    try {
      const started = await startSoloSession(childId, gameType);
      setSession(started);
      telemetry.track(childId, {
        session_id: started.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_session_start",
        target_id: started.focus_signal,
        payload: { item_count: started.items.length },
      });
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not load Solo Play game"
      );
    } finally {
      setLoading(false);
    }
  }, [childId, gameType]);

  useEffect(() => {
    void loadNewBurst();
    return () => {
      player.stop();
      if (advanceTimerRef.current !== null) {
        window.clearTimeout(advanceTimerRef.current);
      }
      if (calmTimerRef.current !== null) {
        window.clearTimeout(calmTimerRef.current);
      }
    };
  }, [loadNewBurst]);

  // If a solo scratch_reward arrived pending (empty buffer fallback), poll until ready
  useEffect(() => {
    const reward = completion?.scratch_reward;
    if (!reward || reward.status !== "pending") return;
    let cancelled = false;
    let attempts = 0;
    const timer = window.setInterval(() => {
      attempts += 1;
      void getSrsReward(childId, reward.reward_id)
        .then((fresh) => {
          if (cancelled) return;
          if (fresh.status !== "pending") {
            setCompletion((prev) =>
              prev ? { ...prev, scratch_reward: fresh } : prev
            );
            window.clearInterval(timer);
          } else if (attempts >= 20) {
            window.clearInterval(timer);
          }
        })
        .catch(() => {
          if (attempts >= 20) window.clearInterval(timer);
        });
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [childId, completion?.scratch_reward]);

  const currentItem: SoloSessionItem | null =
    session && !completion ? session.items[itemIdx] ?? null : null;

  // Listen-First shimmer lock for vowel_slot & word_choice (~850ms tied to playUrl + 1200ms safety)
  useEffect(() => {
    if (!session || !currentItem || completion) return;
    setSolvedItem(false);
    setPickedWord(null);
    setSlottedVowel(null);
    setWrongWords(new Set());
    setContrastWord(null);
    setContrastVowel(null);
    setCalmPause(false);
    setSpeechBubble(null);
    attemptsOnItemRef.current = 0;
    itemMountedAtRef.current = performance.now();
    unlockedAtRef.current = null;

    if (currentItem.kind === "switch_it") {
      setListenLocked(false);
      return;
    }

    let cancelled = false;
    let safetyTimer: number | null = null;
    setListenLocked(true);

    const audioUrls =
      itemIdx === 0 && session.prompt_audio_url
        ? [session.prompt_audio_url, currentItem.target_audio_url]
        : [currentItem.target_audio_url];

    const audioDone = player.playSequence(audioUrls);
    const minLockMs = Math.min(1000, Math.max(650, session.audio_lock_ms || 850));
    const minTimerDone = new Promise<void>((resolve) => {
      window.setTimeout(resolve, minLockMs);
    });
    const maxSafetyDone = new Promise<void>((resolve) => {
      safetyTimer = window.setTimeout(resolve, 1200);
    });

    void Promise.race([
      maxSafetyDone,
      Promise.all([minTimerDone, audioDone]),
    ]).then(() => {
      if (cancelled) return;
      setListenLocked(false);
      unlockedAtRef.current = performance.now();
    });

    return () => {
      cancelled = true;
      if (safetyTimer !== null) {
        window.clearTimeout(safetyTimer);
      }
      if (advanceTimerRef.current !== null) {
        window.clearTimeout(advanceTimerRef.current);
        advanceTimerRef.current = null;
      }
    };
  }, [session, currentItem, itemIdx, completion]);

  const finishBurst = useCallback(async () => {
    if (!session || finishing) return;
    setFinishing(true);
    player.stop();
    await Promise.allSettled(pendingTrialsRef.current);
    try {
      const res = await completeSoloSession(childId, session.session_id, {
        items_completed: session.items.length,
        correct_count: firstTryCorrectRef.current,
        hasty_count: hastyCountRef.current,
        abandoned: false,
      });
      soundFx.playConfettiPop();
      void player.playUrl("/api/media/audio/prompts/present_yay.mp3");
      setCompletion(res);
      onSessionCompleted?.();
      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_session_complete",
        payload: {
          correct_count: firstTryCorrectRef.current,
          hasty_count: hastyCountRef.current,
          solo_stars_earned: res.solo_stars_earned,
        },
      });
    } catch {
      soundFx.playConfettiPop();
      setCompletion({
        ok: true,
        solo_stars_earned: 1,
        total_solo_stars: (profile.solo_stars ?? 0) + 1,
        scratch_reward: null,
        dance_style: "rainbow_twirl",
        focus_updated: false,
      });
    } finally {
      setFinishing(false);
    }
  }, [session, finishing, childId, gameType, onSessionCompleted, profile.solo_stars]);

  const advanceToNextItem = useCallback(() => {
    if (!session) return;
    if (advanceTimerRef.current !== null) {
      window.clearTimeout(advanceTimerRef.current);
      advanceTimerRef.current = null;
    }
    if (itemIdx + 1 < session.items.length) {
      setItemIdx((i) => i + 1);
    } else {
      void finishBurst();
    }
  }, [session, itemIdx, finishBurst]);

  const handleExitBack = () => {
    player.stop();
    if (session && !completion) {
      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_session_abandoned",
        payload: { items_completed: itemIdx, items_total: session.items.length },
      });
      void completeSoloSession(childId, session.session_id, {
        items_completed: itemIdx,
        correct_count: firstTryCorrectRef.current,
        hasty_count: hastyCountRef.current,
        abandoned: true,
      }).catch(() => undefined);
    }
    onExitToHub();
  };

  const triggerBlockedTap = (targetId: string) => {
    hastyCountRef.current += 1;
    setSpeakerPulse(true);
    window.setTimeout(() => setSpeakerPulse(false), 500);
    if (session && currentItem) {
      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "hasty_tap_blocked",
        target_id: targetId,
        duration_ms: Math.round(performance.now() - itemMountedAtRef.current),
        payload: { signal_key: currentItem.signal_key },
      });
    }
  };

  const handlePostUnlockMiss = (
    item: SoloSessionItem,
    chosenLabel: string,
    distractorAudioUrl: string | null
  ) => {
    if (!session) return;
    const now = performance.now();
    const postUnlockMs =
      unlockedAtRef.current !== null
        ? now - unlockedAtRef.current
        : now - itemMountedAtRef.current;
    const thresholdMs = session.anti_mash_threshold_ms || 1200;

    if (postUnlockMs < thresholdMs) {
      rapidMissStreakRef.current += 1;
      hastyCountRef.current += 1;
    } else {
      rapidMissStreakRef.current = 0;
    }

    // Zero harsh buzzers: gentle tap sound + instructive audio of tapped distractor -> replay target
    soundFx.playTileTap();

    if (rapidMissStreakRef.current >= 2) {
      rapidMissStreakRef.current = 0;
      setCalmPause(true);
      setSpeechBubble("Ears ready — let's listen!");
      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "anti_mash_calm_pause",
        target_id: item.target_word,
        payload: { signal_key: item.signal_key, chosen: chosenLabel },
      });
      void player.playSequence([
        "/api/media/audio/prompts/solo_ears_ready.mp3",
        item.target_audio_url,
      ]);
      if (calmTimerRef.current !== null) {
        window.clearTimeout(calmTimerRef.current);
      }
      calmTimerRef.current = window.setTimeout(() => {
        setCalmPause(false);
        setSpeechBubble(null);
        unlockedAtRef.current = performance.now();
      }, 1500);
    } else {
      void player.playSequence([distractorAudioUrl, item.target_audio_url]);
    }
  };

  const handlePickVowelOption = (opt: SoloVowelSlotOption) => {
    if (!session || !currentItem || currentItem.kind !== "vowel_slot") return;
    if (solvedItem || calmPause) return;
    if (listenLocked) {
      triggerBlockedTap(opt.formed_word);
      return;
    }

    const rtMs = Math.round(performance.now() - itemMountedAtRef.current);
    attemptsOnItemRef.current += 1;
    const attemptNum = attemptsOnItemRef.current;

    if (opt.is_target) {
      rapidMissStreakRef.current = 0;
      if (attemptNum === 1) {
        firstTryCorrectRef.current += 1;
      }
      setSolvedItem(true);
      setSlottedVowel(opt.vowel);
      setContrastVowel(null);
      setSpeechBubble(null);
      soundFx.playSuccessChime();
      void player.playUrl(opt.formed_audio_url || currentItem.target_audio_url);

      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_item_solve",
        target_id: currentItem.target_word,
        duration_ms: rtMs,
        payload: { signal_key: currentItem.signal_key, attempts: attemptNum },
      });

      const p = recordTrial(childId, {
        session_id: session.session_id,
        node_id: `solo_${gameType}`,
        skill_id: currentItem.signal_key,
        activity_type: "word_doors",
        target_word: currentItem.target_word,
        prompt_text: currentItem.target_word,
        scaffold_level: 3,
        response_json: {
          kind: "vowel_slot",
          chosen: opt.formed_word,
          attempts: attemptNum,
        },
        correct: true,
        rt_ms: rtMs,
        first_tap_ms: rtMs,
        distractor_chosen: null,
        audio_clip_id: null,
        mode: "solo",
        solo_game_type: gameType,
        signal_key: currentItem.signal_key,
      }).catch(() => null);
      pendingTrialsRef.current.push(p);

      advanceTimerRef.current = window.setTimeout(() => {
        advanceToNextItem();
      }, 1350);
    } else {
      setWrongWords((prev) => new Set(prev).add(opt.formed_word));
      setContrastVowel(opt.vowel);
      setSlottedVowel(opt.vowel);
      window.setTimeout(() => {
        setSlottedVowel((cur) => (cur === opt.vowel && !solvedItem ? null : cur));
        setContrastVowel((cur) => (cur === opt.vowel ? null : cur));
      }, 950);

      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_item_miss",
        target_id: opt.formed_word,
        duration_ms: rtMs,
        payload: {
          target_word: currentItem.target_word,
          signal_key: currentItem.signal_key,
          attempts: attemptNum,
        },
      });

      const p = recordTrial(childId, {
        session_id: session.session_id,
        node_id: `solo_${gameType}`,
        skill_id: currentItem.signal_key,
        activity_type: "word_doors",
        target_word: currentItem.target_word,
        prompt_text: currentItem.target_word,
        scaffold_level: 3,
        response_json: {
          kind: "vowel_slot",
          chosen: opt.formed_word,
          attempts: attemptNum,
        },
        correct: false,
        rt_ms: rtMs,
        first_tap_ms: rtMs,
        distractor_chosen: opt.formed_word,
        audio_clip_id: null,
        mode: "solo",
        solo_game_type: gameType,
        signal_key: currentItem.signal_key,
      }).catch(() => null);
      pendingTrialsRef.current.push(p);

      handlePostUnlockMiss(
        currentItem,
        opt.formed_word,
        opt.formed_audio_url || opt.phoneme_audio_url
      );
    }
  };

  const handlePickWordChoice = (choice: SoloWordChoiceOption) => {
    if (!session || !currentItem || currentItem.kind !== "word_choice") return;
    if (solvedItem || calmPause) return;
    if (listenLocked) {
      triggerBlockedTap(choice.word);
      return;
    }

    const rtMs = Math.round(performance.now() - itemMountedAtRef.current);
    attemptsOnItemRef.current += 1;
    const attemptNum = attemptsOnItemRef.current;

    if (choice.is_target) {
      rapidMissStreakRef.current = 0;
      if (attemptNum === 1) {
        firstTryCorrectRef.current += 1;
      }
      setSolvedItem(true);
      setPickedWord(choice.word);
      setContrastWord(null);
      setSpeechBubble(null);
      soundFx.playSuccessChime();
      void player.playUrl(choice.audio_url || currentItem.target_audio_url);

      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_item_solve",
        target_id: currentItem.target_word,
        duration_ms: rtMs,
        payload: {
          variant: currentItem.variant,
          signal_key: currentItem.signal_key,
          attempts: attemptNum,
        },
      });

      const p = recordTrial(childId, {
        session_id: session.session_id,
        node_id: `solo_${gameType}`,
        skill_id: currentItem.signal_key,
        activity_type: "word_doors",
        target_word: currentItem.target_word,
        prompt_text: currentItem.target_word,
        scaffold_level: 3,
        response_json: {
          kind: "word_choice",
          variant: currentItem.variant,
          chosen: choice.word,
          attempts: attemptNum,
        },
        correct: true,
        rt_ms: rtMs,
        first_tap_ms: rtMs,
        distractor_chosen: null,
        audio_clip_id: null,
        mode: "solo",
        solo_game_type: gameType,
        signal_key: currentItem.signal_key,
      }).catch(() => null);
      pendingTrialsRef.current.push(p);

      advanceTimerRef.current = window.setTimeout(() => {
        advanceToNextItem();
      }, 1350);
    } else {
      setWrongWords((prev) => new Set(prev).add(choice.word));
      setContrastWord(choice.word);
      window.setTimeout(() => {
        setContrastWord((cur) => (cur === choice.word ? null : cur));
      }, 800);

      telemetry.track(childId, {
        session_id: session.session_id,
        mode: "solo",
        screen: gameType,
        event_type: "solo_item_miss",
        target_id: choice.word,
        duration_ms: rtMs,
        payload: {
          target_word: currentItem.target_word,
          variant: currentItem.variant,
          signal_key: currentItem.signal_key,
          attempts: attemptNum,
        },
      });

      const p = recordTrial(childId, {
        session_id: session.session_id,
        node_id: `solo_${gameType}`,
        skill_id: currentItem.signal_key,
        activity_type: "word_doors",
        target_word: currentItem.target_word,
        prompt_text: currentItem.target_word,
        scaffold_level: 3,
        response_json: {
          kind: "word_choice",
          variant: currentItem.variant,
          chosen: choice.word,
          attempts: attemptNum,
        },
        correct: false,
        rt_ms: rtMs,
        first_tap_ms: rtMs,
        distractor_chosen: choice.word,
        audio_clip_id: null,
        mode: "solo",
        solo_game_type: gameType,
        signal_key: currentItem.signal_key,
      }).catch(() => null);
      pendingTrialsRef.current.push(p);

      handlePostUnlockMiss(currentItem, choice.word, choice.audio_url);
    }
  };

  if (loading) {
    return (
      <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-6 text-center">
        <div className="mb-4 h-20 w-20 animate-bounce rounded-full border-4 border-white bg-gradient-to-br from-fuchsia-400 to-amber-400 shadow-xl" />
        <p className="text-2xl font-bold text-[#2a2138]">Getting your game ready...</p>
      </div>
    );
  }

  if (errorMsg || !session || session.items.length === 0) {
    return (
      <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center gap-4 bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-6 text-center">
        <div className="max-w-md rounded-[2rem] border-4 border-white bg-white p-6 shadow-xl">
          <h2 className="text-2xl font-bold text-[#2a2138]">Let&rsquo;s Try Again!</h2>
          <p className="mt-2 text-sm text-slate-600">
            {errorMsg || "No solo games ready yet."}
          </p>
          <div className="mt-5 flex justify-center gap-3">
            <button
              type="button"
              onClick={onExitToMap}
              className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl bg-slate-100 px-5 font-bold text-[#2a2138]"
            >
              <Home className="h-5 w-5" />
              <span>Play Shelf</span>
            </button>
            <button
              type="button"
              onClick={() => void loadNewBurst()}
              className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl bg-gradient-to-r from-fuchsia-500 to-amber-500 px-5 font-bold text-white shadow"
            >
              <RotateCcw className="h-5 w-5" />
              <span>Play Again</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  // Instant Scratch-Reveal Surprise Picture + Rainbow Gem + Companion Dance at Burst End
  if (completion) {
    const scratch = completion.scratch_reward;
    return (
      <div className="safe-area-shell relative flex h-full w-full flex-col items-center justify-between overflow-y-auto scroll-contain bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-4 sm:p-6">
        <div className="flex items-center gap-3 rounded-full border-4 border-white bg-white/95 px-6 py-2.5 shadow-lg">
          <Gem className="h-7 w-7 text-fuchsia-500" />
          <span className="text-xl font-bold text-[#2a2138]">
            +{completion.solo_stars_earned} Rainbow Gem! ({completion.total_solo_stars}{" "}
            Total)
          </span>
        </div>

        <div className="my-2 flex w-full max-w-4xl flex-1 flex-col items-center justify-center gap-6 md:flex-row md:gap-10">
          <CompanionAvatar
            avatarId={profile.avatar_id}
            equippedProps={profile.equipped_props}
            danceStyle={completion.dance_style || "rainbow_twirl"}
            size="xl"
            speechText={`Woohoo, ${profile.name}!`}
          />

          <div className="flex w-full max-w-md flex-col items-center gap-3 rounded-[2rem] border-4 border-amber-300 bg-white/95 p-4 text-center shadow-2xl">
            <h2 className="text-2xl font-bold text-[#2a2138]">
              Surprise Picture!
            </h2>
            {scratch?.image_url ? (
              <>
                <ScratchRevealCanvas
                  key={scratch.reward_id}
                  imageUrl={scratch.image_url}
                  alt={scratch.caption || "Solo surprise picture"}
                  locked={false}
                  onRevealed={() => setScratchRevealed(true)}
                  className="aspect-[4/3] w-full shadow-lg"
                />
                <p className="text-sm font-bold text-purple-700">
                  {scratchRevealed && scratch.caption
                    ? scratch.caption
                    : "Rub the magic rainbow to reveal your prize!"}
                </p>
              </>
            ) : (
              <div className="flex aspect-[4/3] w-full flex-col items-center justify-center gap-3 rounded-3xl bg-gradient-to-br from-fuchsia-100 via-amber-100 to-cyan-100 p-6">
                <Sparkles className="h-16 w-16 text-fuchsia-500" />
                <p className="text-lg font-bold text-[#2a2138]">
                  You earned a Rainbow Gem!
                </p>
              </div>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-center gap-4">
          <button
            type="button"
            onClick={() => void loadNewBurst()}
            className="tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-2xl border-4 border-white bg-gradient-to-r from-fuchsia-500 to-amber-500 px-8 text-xl font-bold text-white shadow-xl"
          >
            <RotateCcw className="h-6 w-6" />
            <span>Play Again</span>
          </button>

          <button
            type="button"
            onClick={onExitToMap}
            className="tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-2xl border-4 border-white bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-xl"
          >
            <Home className="h-6 w-6" />
            <span>Play Shelf</span>
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col overflow-hidden bg-gradient-to-br from-[#fff5e4] via-[#fef2f8] to-[#e0f2fe]">
      {/* Pure Kid Header — Zero Adult Controls / Zero REC */}
      <header className="flex items-center justify-between gap-4 px-4 pt-3 sm:px-6">
        <button
          type="button"
          onClick={handleExitBack}
          aria-label="Back to Solo Corner"
          className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-4 text-base font-bold text-[#2a2138] shadow"
        >
          <ArrowLeft className="h-5 w-5" />
          <span>Games</span>
        </button>

        <div className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-4 py-2 shadow">
          {session.items.map((it, idx) => (
            <span
              key={`${it.item_id}-${idx}`}
              className={`flex h-5 w-5 items-center justify-center rounded-full transition-all ${
                idx < itemIdx
                  ? "bg-emerald-400 text-white"
                  : idx === itemIdx
                    ? "scale-125 bg-fuchsia-500 ring-4 ring-fuchsia-200"
                    : "bg-slate-200"
              }`}
            >
              {idx < itemIdx && <Star className="h-3 w-3 fill-white" />}
            </span>
          ))}
        </div>

        <div className="flex items-center gap-1.5 rounded-full border-2 border-white bg-gradient-to-r from-fuchsia-500 to-amber-400 px-3.5 py-1.5 text-sm font-bold text-white shadow">
          <Gem className="h-4 w-4" />
          <span>{profile.solo_stars ?? 0}</span>
        </div>
      </header>

      <div className="min-h-0 flex-1 overflow-hidden">
        {finishing ? (
          <div className="flex h-full items-center justify-center text-2xl font-bold text-purple-700">
            Getting your surprise picture...
          </div>
        ) : currentItem?.kind === "switch_it" ? (
          <SwitchItActivity
            key={`${currentItem.item_id}-${itemIdx}`}
            item={currentItem}
            previousItem={
              itemIdx > 0 && session.items[itemIdx - 1]?.kind === "switch_it"
                ? (session.items[itemIdx - 1] as SoloSessionItem & { kind: "switch_it" })
                : null
            }
            playPromptAudio={itemIdx <= 1}
            childId={childId}
            sessionId={session.session_id}
            nodeId={`solo_${gameType}`}
            profile={profile}
            mode="solo"
            soloGameType={gameType}
            signalKey={currentItem.signal_key}
            listenLockMs={session.audio_lock_ms || 850}
            onAttemptResult={({ correctFirstTry, hasty }) => {
              if (correctFirstTry) firstTryCorrectRef.current += 1;
              if (hasty) hastyCountRef.current += 1;
            }}
            onComplete={() => advanceToNextItem()}
          />
        ) : currentItem?.kind === "vowel_slot" ? (
          <div className="flex h-full w-full flex-col items-center justify-between gap-4 px-4 py-4 sm:px-8 sm:py-6">
            <div className="flex w-full max-w-4xl items-center justify-between gap-4">
              <div className="flex items-center gap-4">
                <CompanionAvatar
                  avatarId={profile.avatar_id}
                  equippedProps={profile.equipped_props}
                  danceStyle={solvedItem ? "rainbow_twirl" : null}
                  speechText={
                    speechBubble || (listenLocked ? "Listen first..." : null)
                  }
                  size="sm"
                />
                <div className="rounded-2xl border-2 border-fuchsia-200 bg-white/95 px-4 py-2 shadow-sm">
                  <p className="text-base font-bold text-[#2a2138] sm:text-lg">
                    {calmPause
                      ? "Ears ready — listen!"
                      : listenLocked
                        ? "Listen closely..."
                        : "Pop in the missing vowel!"}
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => {
                  soundFx.playTileTap();
                  void player.playUrl(currentItem.target_audio_url);
                }}
                aria-label="Hear target word"
                className={`tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-full border-4 border-white bg-gradient-to-r from-fuchsia-500 to-amber-400 px-6 text-xl font-bold text-white shadow-xl ${
                  listenLocked || speakerPulse
                    ? "animate-pulse ring-4 ring-amber-300"
                    : ""
                }`}
              >
                <Volume2 className="h-7 w-7" />
                <span>Listen</span>
              </button>
            </div>

            {/* Word Frame with Missing Vowel Slot (prefix/suffix rendered via unified PhonicsWord tile_builder preset) */}
            <div className="flex flex-1 flex-col items-center justify-center gap-6">
              {(() => {
                const slotScaffold =
                  currentItem.word_token?.scaffold_level ??
                  currentItem.scaffold_level ??
                  3;
                const fullToken =
                  currentItem.word_token ??
                  buildFallbackPhonicsWord(currentItem.target_word, slotScaffold);
                const vowelSegIdx = fullToken.segments.findIndex(
                  (s) =>
                    s.kind === "short_vowel" || s.kind === "long_vowel_target"
                );
                const prefixSegs =
                  vowelSegIdx > 0 ? fullToken.segments.slice(0, vowelSegIdx) : [];
                const suffixSegs =
                  vowelSegIdx >= 0
                    ? fullToken.segments.slice(vowelSegIdx + 1)
                    : [];
                const prefixToken =
                  currentItem.prefix
                    ? prefixSegs.length > 0
                      ? {
                          word: currentItem.prefix,
                          scaffold_level: fullToken.scaffold_level,
                          audio_url: null,
                          segments: prefixSegs,
                        }
                      : buildFallbackPhonicsWord(currentItem.prefix, slotScaffold)
                    : null;
                const suffixToken =
                  currentItem.suffix
                    ? suffixSegs.length > 0
                      ? {
                          word: currentItem.suffix,
                          scaffold_level: fullToken.scaffold_level,
                          audio_url: null,
                          segments: suffixSegs,
                        }
                      : buildFallbackPhonicsWord(currentItem.suffix, slotScaffold)
                    : null;

                return (
                  <div className="flex items-center gap-3 rounded-[2.25rem] border-4 border-white bg-white/95 px-8 py-6 shadow-2xl sm:gap-4 sm:px-12 sm:py-8">
                    {prefixToken && (
                      <PhonicsWord
                        wordData={prefixToken}
                        preset="tile_builder"
                        size="xl"
                        className="!text-6xl sm:!text-7xl"
                      />
                    )}
                    <span
                      data-testid="vowel-slot-box"
                      className={`flex h-24 w-24 items-center justify-center rounded-3xl border-4 text-6xl font-bold transition-all sm:h-28 sm:w-28 sm:text-7xl ${
                        solvedItem
                          ? "scale-110 border-emerald-400 bg-emerald-50 text-emerald-700 ring-6 ring-emerald-200"
                          : contrastVowel
                            ? "animate-wobble border-amber-400 bg-amber-50 text-amber-800 ring-4 ring-amber-200"
                            : "animate-slot-pulse border-dashed border-fuchsia-400 bg-fuchsia-50 text-fuchsia-400"
                      }`}
                    >
                      {slottedVowel ?? "?"}
                    </span>
                    {suffixToken && (
                      <PhonicsWord
                        wordData={suffixToken}
                        preset="tile_builder"
                        size="xl"
                        className="!text-6xl sm:!text-7xl"
                      />
                    )}
                  </div>
                );
              })()}

              {/* Vowel Tile Choices */}
              <div
                className={`flex flex-wrap items-center justify-center gap-4 transition-opacity ${
                  listenLocked || calmPause ? "opacity-75" : ""
                }`}
              >
                {currentItem.options.map((opt, idx) => {
                  const palette =
                    VOWEL_CHIP_PALETTES[idx % VOWEL_CHIP_PALETTES.length];
                  const wasWrong = wrongWords.has(opt.formed_word);
                  const isContrast = contrastVowel === opt.vowel;
                  const isPickedTarget = solvedItem && opt.is_target;
                  return (
                    <button
                      key={`${opt.vowel}-${opt.formed_word}`}
                      type="button"
                      data-vowel-option={opt.vowel}
                      disabled={solvedItem}
                      onClick={() => handlePickVowelOption(opt)}
                      className={`tactile-btn kid-target relative flex h-24 min-w-[96px] flex-col items-center justify-center rounded-3xl border-4 bg-gradient-to-b px-6 text-5xl font-bold shadow-xl transition-all sm:h-28 sm:min-w-[112px] ${palette} ${
                        listenLocked ? "animate-pulse" : ""
                      } ${
                        isPickedTarget
                          ? "scale-110 border-emerald-500 ring-6 ring-emerald-200"
                          : isContrast
                            ? "animate-wobble ring-4 ring-amber-300"
                            : wasWrong
                              ? "opacity-60"
                              : ""
                      }`}
                    >
                      <span>{opt.vowel}</span>
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="flex h-16 items-center justify-center">
              {solvedItem && (
                <button
                  type="button"
                  onClick={advanceToNextItem}
                  className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-lg"
                >
                  <span>Next</span>
                  <ArrowRight className="h-6 w-6" />
                </button>
              )}
            </div>
          </div>
        ) : currentItem?.kind === "word_choice" ? (
          <div className="flex h-full w-full flex-col items-center justify-between gap-4 px-4 py-4 sm:px-8 sm:py-6">
            <div className="flex w-full max-w-4xl items-center justify-between gap-4">
              <div className="flex items-center gap-4">
                <CompanionAvatar
                  avatarId={profile.avatar_id}
                  equippedProps={profile.equipped_props}
                  danceStyle={solvedItem ? "fairy_spin" : null}
                  speechText={
                    speechBubble || (listenLocked ? "Listen first..." : null)
                  }
                  size="sm"
                />
                <div className="rounded-2xl border-2 border-amber-200 bg-white/95 px-4 py-2 shadow-sm">
                  <p className="text-base font-bold text-[#2a2138] sm:text-lg">
                    {calmPause
                      ? "Ears ready — listen!"
                      : listenLocked
                        ? "Listen closely..."
                        : currentItem.variant === "sight_treasure"
                          ? "Tap the matching treasure word!"
                          : "Tap the magic door!"}
                  </p>
                </div>
              </div>

              <button
                type="button"
                onClick={() => {
                  soundFx.playTileTap();
                  void player.playUrl(currentItem.target_audio_url);
                }}
                aria-label="Hear target word"
                className={`tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-full border-4 border-white bg-gradient-to-r from-pink-500 to-amber-400 px-7 text-xl font-bold text-white shadow-xl ${
                  listenLocked || speakerPulse
                    ? "animate-pulse ring-4 ring-amber-300"
                    : ""
                }`}
              >
                <Volume2 className="h-7 w-7" />
                <span>Listen</span>
              </button>
            </div>

            <div className="grid w-full max-w-4xl flex-1 grid-cols-1 items-center gap-5 py-2 sm:grid-cols-3 sm:gap-7">
              {currentItem.choices.map((choice, idx) => {
                const isSolvedChoice = solvedItem && pickedWord === choice.word;
                const isContrast = contrastWord === choice.word;
                const wasWrong = wrongWords.has(choice.word);
                const isTreasure = currentItem.variant === "sight_treasure";
                const palette = DOOR_PALETTES[idx % DOOR_PALETTES.length];

                return (
                  <button
                    key={`${choice.word}-${idx}`}
                    type="button"
                    data-solo-choice={choice.word}
                    disabled={solvedItem}
                    onClick={() => handlePickWordChoice(choice)}
                    className={`tactile-btn kid-target relative flex h-56 flex-col items-center justify-center border-[6px] bg-gradient-to-b px-4 py-6 shadow-xl transition-all sm:h-72 ${
                      isTreasure
                        ? "rounded-[2.25rem] border-amber-400 from-amber-50 via-yellow-50 to-orange-100"
                        : `rounded-t-[4.5rem] rounded-b-3xl ${palette}`
                    } ${listenLocked ? "animate-pulse" : ""} ${
                      isContrast ? "animate-wobble ring-4 ring-amber-300" : ""
                    } ${
                      isSolvedChoice
                        ? "scale-105 border-emerald-400 from-emerald-50 to-teal-50 ring-8 ring-emerald-200"
                        : wasWrong
                          ? "opacity-55"
                          : ""
                    }`}
                  >
                    {isTreasure ? (
                      <div className="mb-3 flex h-12 w-24 items-center justify-center rounded-full border-2 border-amber-300 bg-gradient-to-r from-amber-300 to-yellow-400 text-amber-950 shadow-inner">
                        <Gem className="h-6 w-6" />
                      </div>
                    ) : (
                      <>
                        <span
                          aria-hidden="true"
                          className="absolute top-4 h-3 w-12 rounded-full bg-amber-300/80 shadow-inner"
                        />
                        <span
                          aria-hidden="true"
                          className="absolute right-4 top-1/2 h-5 w-5 -translate-y-1/2 rounded-full border-2 border-amber-500 bg-amber-300 shadow"
                        />
                      </>
                    )}

                    <PhonicsWord
                      wordData={choice.word_token}
                      preset="word_choice"
                      size="xl"
                    />

                    {isSolvedChoice && (
                      <div className="mt-4 flex items-center gap-1.5 rounded-full bg-emerald-500 px-4 py-1.5 text-base font-bold text-white shadow">
                        <Sparkles className="h-4 w-4" />
                        <span>{isTreasure ? "Treasure!" : "Open!"}</span>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>

            <div className="flex h-16 items-center justify-center">
              {solvedItem && (
                <button
                  type="button"
                  onClick={advanceToNextItem}
                  className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-lg"
                >
                  <span>Next</span>
                  <ArrowRight className="h-6 w-6" />
                </button>
              )}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
};

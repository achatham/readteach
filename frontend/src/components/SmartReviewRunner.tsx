import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  ArrowLeft,
  Brain,
  CheckCircle2,
  Gem,
  Heart,
  HelpCircle,
  Image as ImageIcon,
  Mic,
  Play,
  RefreshCw,
  Sparkles,
  Star,
  Volume2,
  XCircle,
} from "lucide-react";
import {
  completeSrsRound,
  getSrsDeck,
  getSrsReward,
  listSrsRewards,
  refreshSrsPlan,
  startSrsReward,
  submitSrsReview,
} from "../api";
import { player } from "../audio/player";
import { recorder } from "../audio/recorder";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type {
  Profile,
  SrsCompleteResponse,
  SrsDeckCard,
  SrsDeckResponse,
  SrsRating,
  SrsRewardRecord,
} from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { PhonicsWord } from "./PhonicsWord";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SoundSlider } from "./SoundSlider";
import {
  measureElementListSliderGeometry,
  type SliderStepSpan,
} from "../utils/sliderGeometry";

interface SmartReviewRunnerProps {
  childId: string;
  profile: Profile;
  onExitMap: () => void;
  onRoundCompleted?: () => void;
}

const ROLE_META: Record<string, { label: string; badgeClass: string }> = {
  warmup: {
    label: "Warm-up",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-700",
  },
  sight_drill: {
    label: "Sight Word",
    badgeClass: "border-rose-200 bg-rose-50 text-rose-700",
  },
  minimal_pair: {
    label: "Minimal Pair",
    badgeClass: "border-purple-200 bg-purple-50 text-purple-700",
  },
  cooldown: {
    label: "Easy Win",
    badgeClass: "border-sky-200 bg-sky-50 text-sky-700",
  },
  target: {
    label: "Practice",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
  },
};

function getRoleMeta(role: string): { label: string; badgeClass: string } {
  return ROLE_META[role] ?? ROLE_META.target;
}

function getClusterBadgeClass(category: string): string {
  const key = category.toLowerCase();
  if (key.includes("sight")) return "bg-rose-100 text-rose-800 border-rose-200";
  if (key.includes("vowel") || key.includes("magic")) {
    return "bg-amber-100 text-amber-900 border-amber-200";
  }
  if (key.includes("digraph")) return "bg-teal-100 text-teal-800 border-teal-200";
  if (key.includes("reversal") || key.includes("mirror") || key.includes("b/d")) {
    return "bg-purple-100 text-purple-800 border-purple-200";
  }
  return "bg-sky-100 text-sky-800 border-sky-200";
}

function countPhonicsSteps(card: SrsDeckCard): number {
  const segs = card.word_token?.segments ?? [];
  const count = segs.filter((s) => s.kind !== "punctuation").length;
  return Math.max(1, count || card.word.length);
}

export const SmartReviewRunner: React.FC<SmartReviewRunnerProps> = ({
  childId,
  profile,
  onExitMap,
  onRoundCompleted,
}) => {
  const [deck, setDeck] = useState<SrsDeckResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [cardIdx, setCardIdx] = useState(0);
  const [usedSlider, setUsedSlider] = useState(false);
  const [usedAudioHint, setUsedAudioHint] = useState(false);
  const [advancing, setAdvancing] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [roundRatings, setRoundRatings] = useState<SrsRating[]>([]);

  const [completion, setCompletion] = useState<SrsCompleteResponse | null>(null);
  const [finishingRound, setFinishingRound] = useState(false);
  const [refreshedPlan, setRefreshedPlan] = useState<SrsDeckResponse | null>(null);
  const [assessingGemini, setAssessingGemini] = useState(false);
  const [assessError, setAssessError] = useState<string | null>(null);
  const [roundReward, setRoundReward] = useState<SrsRewardRecord | null>(null);
  const [rewardRevealed, setRewardRevealed] = useState(false);
  const [rewardGallery, setRewardGallery] = useState<SrsRewardRecord[]>([]);
  const [hearCuePulse, setHearCuePulse] = useState(false);
  const [activeSlideSegIdx, setActiveSlideSegIdx] = useState<number | null>(null);
  const [wordSliderSpans, setWordSliderSpans] = useState<SliderStepSpan[] | undefined>(
    undefined
  );

  const cardShownAtRef = useRef<number>(performance.now());
  const pendingReviewsRef = useRef<Promise<unknown>[]>([]);
  const srsRecStartedRef = useRef(false);
  const wordSliderWrapRef = useRef<HTMLDivElement | null>(null);

  const loadDeck = useCallback(
    async (preloadedDeck?: SrsDeckResponse | null) => {
      setLoading(true);
      setErrorMsg(null);
      setCompletion(null);
      setRefreshedPlan(null);
      setAssessError(null);
      setRoundReward(null);
      setRewardRevealed(false);
      setCardIdx(0);
      setUsedSlider(false);
      setUsedAudioHint(false);
      setRoundRatings([]);
      pendingReviewsRef.current = [];
      try {
        const data = preloadedDeck ?? (await getSrsDeck(childId));
        setDeck(data);
        cardShownAtRef.current = performance.now();
        // Kick off background AI reward image painting while Reader reads the round
        if (data.cards.length > 0) {
          void startSrsReward(
            childId,
            data.session_id,
            data.cards.map((c) => c.word)
          )
            .then((rec) => setRoundReward(rec))
            .catch(() => undefined);
        }
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Could not load Word Cards");
      } finally {
        setLoading(false);
      }
    },
    [childId]
  );

  useEffect(() => {
    void loadDeck();
  }, [loadDeck]);

  // Poll pending AI reward image until ready once round finishes
  useEffect(() => {
    if (!completion || !roundReward) return;
    let cancelled = false;
    if (roundReward.status === "ready") {
      void listSrsRewards(childId)
        .then((res) => {
          if (!cancelled) setRewardGallery(res.rewards ?? []);
        })
        .catch(() => undefined);
      return;
    }
    if (roundReward.status !== "pending") return;

    let attempts = 0;
    const timer = window.setInterval(() => {
      attempts += 1;
      void getSrsReward(childId, roundReward.reward_id)
        .then((fresh) => {
          if (cancelled) return;
          setRoundReward(fresh);
          if (fresh.status !== "pending" || attempts >= 20) {
            window.clearInterval(timer);
            if (fresh.status === "ready") {
              void listSrsRewards(childId)
                .then((res) => {
                  if (!cancelled) setRewardGallery(res.rewards ?? []);
                })
                .catch(() => undefined);
            }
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
  }, [childId, completion, roundReward]);

  useEffect(() => {
    const unsub = recorder.subscribeRecording(setIsRecording);
    return () => {
      unsub();
      player.stop();
      if (srsRecStartedRef.current) {
        srsRecStartedRef.current = false;
        void recorder.finishSessionRecording();
      }
    };
  }, []);

  const cards = deck?.cards ?? [];
  const currentCard = !completion && cards.length > 0 ? cards[cardIdx] ?? null : null;

  useEffect(() => {
    if (!deck || !currentCard || completion) return;
    setUsedSlider(false);
    setUsedAudioHint(false);
    setHearCuePulse(false);
    setActiveSlideSegIdx(null);
    cardShownAtRef.current = performance.now();

    const label = `Card ${cardIdx + 1}: ${currentCard.word}`;
    if (!srsRecStartedRef.current) {
      srsRecStartedRef.current = true;
      void recorder.startSessionRecording({
        childId,
        sessionId: deck.session_id || `srs-${deck.plan_id}`,
        nodeId: `srs_plan_${deck.plan_id}`,
        contextType: "srs_session",
        mode: "srs",
        initialLabel: label,
      });
    } else {
      recorder.markEvent(label);
    }

    const cueTimer = window.setTimeout(() => {
      if (currentCard.word_token?.audio_url) {
        setHearCuePulse(true);
      }
    }, 6000);
    return () => {
      window.clearTimeout(cueTimer);
    };
  }, [deck, currentCard, cardIdx, completion, childId]);

  const sliderSteps = useMemo(
    () => (currentCard ? countPhonicsSteps(currentCard) : 1),
    [currentCard]
  );

  const isSight = Boolean(
    currentCard &&
      (currentCard.card_type === "sight" || currentCard.word_token?.is_sight_word)
  );

  useLayoutEffect(() => {
    const wrap = wordSliderWrapRef.current;
    if (!currentCard || isSight || !wrap) {
      setWordSliderSpans(undefined);
      return;
    }

    const measure = () => {
      const container = wordSliderWrapRef.current;
      if (!container) return;
      const unitEls = Array.from(
        container.querySelectorAll<HTMLElement>("[data-phonics-unit]")
      );
      if (unitEls.length === 0) {
        setWordSliderSpans(undefined);
        return;
      }
      const spans = measureElementListSliderGeometry(container, unitEls);
      setWordSliderSpans(spans ?? undefined);
    };

    measure();
    const rafId = window.requestAnimationFrame(measure);
    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready.then(measure).catch(() => undefined);
    }
    const ro =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(measure) : null;
    if (ro) ro.observe(wrap);
    window.addEventListener("resize", measure);
    return () => {
      window.cancelAnimationFrame(rafId);
      ro?.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [currentCard?.card_id, cardIdx, currentCard?.word, isSight]);

  const handleExit = () => {
    player.stop();
    if (srsRecStartedRef.current) {
      srsRecStartedRef.current = false;
      void recorder.finishSessionRecording();
    }
    onExitMap();
  };

  const handleHearWord = () => {
    if (!currentCard?.word_token?.audio_url) return;
    setUsedAudioHint(true);
    setHearCuePulse(false);
    void player.playUrl(currentCard.word_token.audio_url);
    if (deck) {
      telemetry.track(childId, {
        session_id: deck.session_id || `srs-${deck.plan_id}`,
        mode: "srs",
        screen: "smart_review",
        event_type: "srs_hear_word_tap",
        target_id: currentCard.word,
      });
    }
  };

  const finishRoundWithMode = async (
    mode: "full" | "effort_reward",
    cardsDoneCount: number
  ) => {
    if (!deck || finishingRound) return;
    player.stop();
    setFinishingRound(true);
    try {
      if (srsRecStartedRef.current) {
        srsRecStartedRef.current = false;
        await recorder.finishSessionRecording();
      }
      await Promise.allSettled(pendingReviewsRef.current);
      if (mode === "effort_reward") {
        telemetry.track(childId, {
          session_id: deck.session_id || `srs-${deck.plan_id}`,
          mode: "srs",
          screen: "smart_review",
          event_type: "srs_effort_reward_exit",
          payload: { cards_completed: cardsDoneCount, cards_total: cards.length },
        });
      }
      const res = await completeSrsRound(childId, {
        plan_id: deck.plan_id,
        session_id: deck.session_id,
        completion_mode: mode,
        cards_completed: cardsDoneCount,
      });
      if (res.scratch_reward && res.scratch_reward.image_url) {
        setRoundReward(res.scratch_reward);
      }
      soundFx.playSuccessChime();
      setCompletion(res);
      onRoundCompleted?.();
    } catch {
      soundFx.playSuccessChime();
      setCompletion({
        ok: true,
        stars_earned: mode === "effort_reward" ? 0 : 1,
        total_stars: (profile.stars ?? 0) + (mode === "effort_reward" ? 0 : 1),
        solo_stars_earned: mode === "effort_reward" ? 1 : 0,
        effort_reward: mode === "effort_reward",
        next_plan_queued: true,
      });
    } finally {
      setFinishingRound(false);
      setAdvancing(false);
    }
  };

  const handleRate = async (rating: SrsRating) => {
    if (!deck || !currentCard || advancing || finishingRound) return;
    setAdvancing(true);
    setHearCuePulse(false);
    player.stop();

    if (rating === "got_it") {
      soundFx.playStarShine();
    } else {
      soundFx.playTileTap();
    }

    const rtMs = Math.max(0, Math.round(performance.now() - cardShownAtRef.current));
    recorder.markEvent(`Rated Card ${cardIdx + 1} (${currentCard.word}): ${rating}`);
    telemetry.track(childId, {
      session_id: deck.session_id || `srs-${deck.plan_id}`,
      mode: "srs",
      screen: "smart_review",
      event_type: "srs_card_rated",
      target_id: currentCard.word,
      duration_ms: rtMs,
      payload: { rating, used_slider: usedSlider, used_audio_hint: usedAudioHint },
    });

    const savePromise = submitSrsReview(childId, {
      card_id: currentCard.card_id,
      rating,
      plan_id: deck.plan_id,
      session_id: deck.session_id,
      rt_ms: rtMs,
      used_slider: usedSlider,
      used_audio_hint: usedAudioHint,
      source: "card_adult",
    }).catch(() => undefined);

    pendingReviewsRef.current.push(savePromise);
    const nextRatings = [...roundRatings, rating];
    setRoundRatings(nextRatings);

    const isLast = cardIdx >= cards.length - 1;
    if (!isLast) {
      setCardIdx((i) => i + 1);
      setAdvancing(false);
      return;
    }

    await finishRoundWithMode("full", nextRatings.length);
  };

  const handleSeeGeminiConclusion = async () => {
    if (assessingGemini) return;
    setAssessingGemini(true);
    setAssessError(null);
    try {
      const updated = await refreshSrsPlan(childId);
      setRefreshedPlan(updated);
      soundFx.playSparkle();
    } catch (err) {
      setAssessError(
        err instanceof Error ? err.message : "Could not refresh Gemini plan"
      );
    } finally {
      setAssessingGemini(false);
    }
  };

  const handlePlayNextRound = () => {
    soundFx.playTileTap();
    const preloaded = refreshedPlan;
    void loadDeck(preloaded);
  };

  if (loading) {
    return (
      <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-6 text-center">
        <div className="mb-4 h-16 w-16 animate-bounce rounded-full border-4 border-white bg-gradient-to-br from-pink-400 to-amber-400 shadow-lg" />
        <p className="text-2xl font-bold text-[#2a2138]">Shuffling Word Cards...</p>
      </div>
    );
  }

  if (errorMsg || !deck || cards.length === 0) {
    return (
      <div className="safe-area-shell flex h-full w-full flex-col items-center justify-center gap-4 bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-6 text-center">
        <div className="max-w-md rounded-[2rem] border-4 border-white bg-white/95 p-6 shadow-xl">
          <h2 className="text-2xl font-bold text-[#2a2138]">
            {errorMsg ? "Oops!" : "All Caught Up!"}
          </h2>
          <p className="mt-2 text-sm font-medium text-slate-600">
            {errorMsg || "No word cards are ready right now."}
          </p>
          <div className="mt-5 flex justify-center gap-3">
            <button
              type="button"
              onClick={handleExit}
              className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl bg-slate-100 px-5 font-bold text-[#2a2138]"
            >
              <ArrowLeft className="h-5 w-5" />
              <span>Back to Map</span>
            </button>
            <button
              type="button"
              onClick={() => void loadDeck()}
              className="tactile-btn kid-target flex h-14 items-center gap-2 rounded-2xl bg-gradient-to-r from-pink-500 to-amber-500 px-5 font-bold text-white shadow"
            >
              <RefreshCw className="h-5 w-5" />
              <span>Try Again</span>
            </button>
          </div>
        </div>
      </div>
    );
  }

  // Celebration + Gemini Assessment Screen
  if (completion) {
    const gotItCount = roundRatings.filter((r) => r === "got_it").length;
    const helpedCount = roundRatings.filter((r) => r === "helped").length;
    const trickyCount = roundRatings.filter((r) => r === "tricky").length;

    return (
      <div className="safe-area-shell flex h-full w-full flex-col overflow-y-auto scroll-contain bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-4 sm:p-6">
        <div className="mx-auto flex w-full max-w-4xl flex-col gap-4">
          {/* Top bar */}
          <div className="flex items-center justify-between">
            <button
              type="button"
              onClick={handleExit}
              aria-label="Back to Map"
              className="tactile-btn kid-target flex h-12 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-4 text-base font-bold text-[#2a2138] shadow"
            >
              <ArrowLeft className="h-5 w-5" />
              <span>Back to Map</span>
            </button>

            {completion.effort_reward ? (
              <span className="inline-flex items-center gap-1.5 rounded-full border-2 border-white bg-gradient-to-r from-fuchsia-500 to-amber-400 px-4 py-1.5 text-base font-bold text-white shadow">
                <Gem className="h-5 w-5" />
                <span>+{completion.solo_stars_earned ?? 1} Rainbow Gem!</span>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5 rounded-full border-2 border-white bg-amber-400 px-4 py-1.5 text-base font-bold text-[#2a2138] shadow">
                <Star className="h-5 w-5 fill-white text-white" />
                <span>+{completion.stars_earned} Star Earned!</span>
              </span>
            )}
          </div>

          {/* Main Celebration Card */}
          <div className="rounded-[2rem] border-4 border-white bg-white/95 p-5 shadow-xl sm:p-6">
            <div className="flex flex-col items-center gap-4 text-center md:flex-row md:text-left">
              <CompanionAvatar
                avatarId={profile.avatar_id}
                equippedProps={profile.equipped_props}
                danceStyle="rainbow_twirl"
                size="lg"
              />
              <div className="flex-1">
                <div className="inline-flex items-center gap-1.5 rounded-full bg-pink-100 px-3 py-1 text-xs font-bold uppercase tracking-wide text-pink-700">
                  <Sparkles className="h-3.5 w-3.5" />
                  <span>
                    {completion.effort_reward
                      ? "Great Effort on Word Cards!"
                      : "Word Cards Complete!"}
                  </span>
                </div>
                <h1 className="mt-1.5 text-2xl font-bold text-[#2a2138] sm:text-3xl">
                  Way to go, {profile.name}!
                </h1>
                <div className="mt-3 flex flex-wrap justify-center gap-2 md:justify-start">
                  <span className="rounded-xl bg-emerald-50 px-3 py-1 text-xs font-bold text-emerald-700">
                    Got it: {gotItCount}
                  </span>
                  <span className="rounded-xl bg-amber-50 px-3 py-1 text-xs font-bold text-amber-800">
                    Helped: {helpedCount}
                  </span>
                  <span className="rounded-xl bg-rose-50 px-3 py-1 text-xs font-bold text-rose-700">
                    Tricky: {trickyCount}
                  </span>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-center gap-2.5">
                <button
                  type="button"
                  data-testid="srs-assess-btn"
                  disabled={assessingGemini}
                  onClick={() => void handleSeeGeminiConclusion()}
                  className="tactile-btn flex h-13 items-center gap-2 rounded-2xl bg-gradient-to-r from-purple-600 to-indigo-600 px-5 text-sm font-bold text-white shadow-md disabled:opacity-60"
                >
                  {assessingGemini ? (
                    <RefreshCw className="h-4 w-4 animate-spin" />
                  ) : (
                    <Brain className="h-4 w-4" />
                  )}
                  <span>
                    {assessingGemini
                      ? "Asking Gemini..."
                      : "See What Gemini Concluded"}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={handlePlayNextRound}
                  className="tactile-btn kid-target flex h-13 items-center gap-2 rounded-2xl bg-gradient-to-r from-emerald-500 to-teal-500 px-5 text-sm font-bold text-white shadow-md"
                >
                  <Play className="h-4 w-4 fill-white" />
                  <span>Play Next Round</span>
                </button>
              </div>
            </div>

            {assessError && (
              <div className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs font-bold text-rose-700">
                {assessError}
              </div>
            )}

            {/* Repread-style Custom AI Surprise Picture with Finger-Rub Scratch Reveal */}
            {roundReward && (
              <div
                data-testid="srs-reward-card"
                className="mt-5 flex flex-col items-center gap-3 rounded-[1.75rem] border-2 border-amber-200 bg-gradient-to-br from-amber-50/80 via-pink-50/70 to-sky-50/80 p-4"
              >
                <div className="flex items-center gap-2 text-sm font-bold text-purple-800">
                  <ImageIcon className="h-4 w-4 text-pink-500" />
                  <span>
                    {roundReward.status === "ready"
                      ? rewardRevealed
                        ? roundReward.caption
                        : "Rub the magic rainbow to reveal your surprise picture!"
                      : "Painting your custom surprise picture..."}
                  </span>
                </div>

                {roundReward.status === "ready" && roundReward.image_url ? (
                  <ScratchRevealCanvas
                    key={roundReward.reward_id}
                    imageUrl={roundReward.image_url}
                    alt={roundReward.caption || "Surprise reading reward"}
                    locked={false}
                    onRevealed={() => setRewardRevealed(true)}
                    className="aspect-[4/3] w-full max-w-md shadow-xl"
                  />
                ) : (
                  <div className="flex aspect-[4/3] w-full max-w-md flex-col items-center justify-center gap-3 rounded-3xl border-4 border-white bg-gradient-to-br from-pink-100 via-amber-100 to-sky-100 shadow-inner">
                    <Sparkles className="h-10 w-10 animate-spin text-pink-500" />
                    <p className="text-sm font-bold text-purple-700">
                      Mixing rainbow paints...
                    </p>
                  </div>
                )}

                {rewardGallery.length > 1 && (
                  <div className="mt-1 flex w-full flex-col gap-1.5">
                    <span className="text-xs font-bold uppercase tracking-wide text-slate-500">
                      Your Surprise Picture Gallery ({rewardGallery.length})
                    </span>
                    <div className="flex gap-2 overflow-x-auto pb-1">
                      {rewardGallery.slice(0, 8).map((item) => (
                        <button
                          key={item.reward_id}
                          type="button"
                          onClick={() => {
                            setRoundReward(item);
                            setRewardRevealed(true);
                          }}
                          className="h-16 w-20 shrink-0 overflow-hidden rounded-xl border-2 border-white shadow transition-transform active:scale-95"
                          title={item.caption}
                        >
                          <img
                            src={item.image_url}
                            alt={item.caption}
                            className="h-full w-full object-cover"
                          />
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Fresh Gemini Assessment Panel */}
            {refreshedPlan && (
              <div
                data-testid="srs-gemini-conclusion"
                className="mt-5 flex flex-col gap-4 rounded-2xl border-2 border-purple-200 bg-purple-50/60 p-4 sm:p-5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 text-purple-900">
                    <Brain className="h-5 w-5 text-purple-600" />
                    <h2 className="text-base font-bold">Gemini’s Next-Round Plan</h2>
                  </div>
                  <span className="rounded-full bg-white px-2.5 py-0.5 text-[11px] font-bold text-purple-700">
                    {refreshedPlan.model_id}
                  </span>
                </div>

                {refreshedPlan.diagnosis_summary && (
                  <p className="text-sm leading-relaxed text-[#2a2138]">
                    {refreshedPlan.diagnosis_summary}
                  </p>
                )}

                {refreshedPlan.parent_tip && (
                  <div className="rounded-xl border border-amber-200 bg-amber-50/90 px-3.5 py-2.5 text-xs text-amber-950">
                    <span className="font-bold uppercase tracking-wide text-amber-800">
                      Grown-Up Tip:{" "}
                    </span>
                    <span>{refreshedPlan.parent_tip}</span>
                  </div>
                )}

                {refreshedPlan.pattern_clusters.length > 0 && (
                  <div>
                    <p className="mb-2 text-xs font-bold uppercase tracking-wider text-purple-800">
                      Pattern Clusters
                    </p>
                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      {refreshedPlan.pattern_clusters.map((cluster) => (
                        <div
                          key={cluster.cluster_id}
                          className="rounded-xl border border-purple-100 bg-white p-3 text-xs shadow-sm"
                        >
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span
                              className={`rounded-md border px-2 py-0.5 text-[10px] font-bold uppercase ${getClusterBadgeClass(
                                cluster.category
                              )}`}
                            >
                              {cluster.category}
                            </span>
                            <span className="font-bold text-[#2a2138]">
                              {cluster.label}
                            </span>
                          </div>
                          {cluster.evidence_words.length > 0 && (
                            <div className="mt-1.5 flex flex-wrap gap-1">
                              {cluster.evidence_words.map((w) => (
                                <span
                                  key={w}
                                  className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-[11px] font-bold text-slate-700"
                                >
                                  {w}
                                </span>
                              ))}
                            </div>
                          )}
                          {cluster.remediation_strategy && (
                            <p className="mt-1.5 text-slate-600">
                              {cluster.remediation_strategy}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {refreshedPlan.cards.length > 0 && (
                  <div>
                    <p className="mb-2 text-xs font-bold uppercase tracking-wider text-purple-800">
                      Next-Round Prioritized Cards ({refreshedPlan.cards.length})
                    </p>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                      {refreshedPlan.cards.map((c, idx) => {
                        const rMeta = getRoleMeta(c.role);
                        return (
                          <div
                            key={`${c.card_id}-${idx}`}
                            className="flex flex-col gap-1 rounded-xl border border-purple-100 bg-white px-3 py-2 text-xs"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-1.5">
                              <div className="flex items-center gap-2">
                                <span className="text-sm font-bold text-[#2a2138]">
                                  {c.word}
                                </span>
                                <span
                                  className={`rounded-full border px-2 py-0.5 text-[10px] font-bold ${rMeta.badgeClass}`}
                                >
                                  {rMeta.label}
                                </span>
                              </div>
                              <span className="font-mono text-[11px] font-bold text-slate-500">
                                S{c.target_scaffold}
                              </span>
                            </div>
                            {c.rationale && (
                              <p className="text-slate-600">{c.rationale}</p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  if (!currentCard) return null;

  const roleMeta = getRoleMeta(currentCard.role);

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col justify-between gap-2 overflow-hidden bg-gradient-to-br from-[#fff5e4] via-[#fdf2f8] to-[#e0f2fe] p-3 lg:gap-4 lg:p-6">
      {/* Top Bar */}
      <header className="flex shrink-0 items-center justify-between gap-3">
        <button
          type="button"
          onClick={handleExit}
          aria-label="Back to Map"
          className="tactile-btn kid-target flex h-13 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-4 text-base font-bold text-[#2a2138] shadow"
        >
          <ArrowLeft className="h-5 w-5" />
          <span>Map</span>
        </button>

        {/* Star Progress Dots */}
        <div
          aria-label={`Card ${cardIdx + 1} of ${cards.length}`}
          className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-4 py-2 shadow"
        >
          <div className="flex items-center gap-1.5">
            {cards.map((c, idx) => {
              const done = idx < cardIdx;
              const current = idx === cardIdx;
              return (
                <span
                  key={`${c.card_id}-${idx}`}
                  className={`inline-flex items-center justify-center transition-transform ${
                    current
                      ? "scale-125 text-amber-400"
                      : done
                        ? "text-emerald-500"
                        : "text-slate-300"
                  }`}
                >
                  <Star
                    className={`h-4 w-4 sm:h-5 sm:w-5 ${
                      done || current ? "fill-current" : ""
                    }`}
                  />
                </span>
              );
            })}
          </div>
          <span className="ml-1 text-xs font-bold text-slate-500 sm:text-sm">
            {cardIdx + 1} / {cards.length}
          </span>
        </div>

        {/* Right: REC badge + Role pill + Quiet Finish & Celebrate */}
        <div className="flex items-center justify-end gap-2">
          {isRecording && (
            <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2.5 py-1 text-xs font-bold text-rose-700 shadow-sm">
              <Mic className="h-3.5 w-3.5 animate-pulse" />
              REC
            </span>
          )}
          <span
            className={`rounded-full border px-3 py-1 text-xs font-bold shadow-sm ${roleMeta.badgeClass}`}
          >
            {roleMeta.label}
          </span>
          <button
            type="button"
            data-testid="finish-celebrate-btn"
            disabled={finishingRound || advancing}
            onClick={() => void finishRoundWithMode("effort_reward", roundRatings.length)}
            title="Parent: Wrap up and reveal surprise picture now"
            className="tactile-btn flex h-10 items-center gap-1.5 rounded-xl border border-slate-300 bg-white/85 px-3 text-xs font-bold text-slate-700 shadow-sm hover:bg-slate-50 disabled:opacity-60"
          >
            <Star className="h-3.5 w-3.5 text-amber-500" />
            <span>{finishingRound ? "Saving..." : "Finish & Celebrate"}</span>
          </button>
        </div>
      </header>

      {/* Center Giant Flashcard */}
      <main className="flex min-h-0 flex-1 items-center justify-center">
        <div
          data-testid="srs-card"
          data-card-id={currentCard.card_id}
          className="flex h-full max-h-[460px] w-full max-w-3xl flex-col items-center justify-center gap-4 rounded-[2.25rem] border-4 border-white bg-white/95 px-6 py-5 shadow-2xl sm:gap-6 sm:px-10 sm:py-8"
        >
          {isSight ? (
            <>
              <div className="flex items-center justify-center">
                <PhonicsWord
                  key={`${currentCard.card_id}-${cardIdx}`}
                  wordData={currentCard.word_token}
                  scaffoldOverride={currentCard.target_scaffold}
                  size="xl"
                  disableWordTap={true}
                  telemetryContext={{
                    childId,
                    sessionId: deck.session_id || `srs-${deck.plan_id}`,
                    mode: "srs",
                    screen: "smart_review",
                  }}
                  className="text-6xl sm:text-7xl lg:text-8xl"
                />
              </div>
              <div className="inline-flex items-center gap-1.5 rounded-full border border-rose-200 bg-rose-50 px-4 py-1.5 text-sm font-bold text-rose-600">
                <Heart className="h-4 w-4 fill-rose-500 text-rose-500" />
                <span>Sight Word</span>
              </div>
            </>
          ) : (
            <div
              ref={wordSliderWrapRef}
              className="inline-flex max-w-full min-w-[260px] flex-col items-stretch gap-4"
            >
              <div className="flex items-center justify-center px-7">
                <PhonicsWord
                  key={`${currentCard.card_id}-${cardIdx}`}
                  wordData={currentCard.word_token}
                  scaffoldOverride={currentCard.target_scaffold}
                  activeSegmentIdx={activeSlideSegIdx}
                  size="xl"
                  disableWordTap={true}
                  telemetryContext={{
                    childId,
                    sessionId: deck.session_id || `srs-${deck.plan_id}`,
                    mode: "srs",
                    screen: "smart_review",
                  }}
                  className="text-6xl sm:text-7xl lg:text-8xl"
                />
              </div>
              <div className="w-full pt-1">
                <SoundSlider
                  mode="word"
                  steps={wordSliderSpans?.length ?? sliderSteps}
                  stepSpans={wordSliderSpans}
                  resetKey={`${currentCard.card_id}-${cardIdx}`}
                  onProgress={(idx) => {
                    if (idx !== null) {
                      setUsedSlider(true);
                      setActiveSlideSegIdx(wordSliderSpans?.[idx]?.segmentIdx ?? idx);
                    } else {
                      setActiveSlideSegIdx(null);
                    }
                  }}
                  onComplete={() => {
                    setUsedSlider(true);
                    setActiveSlideSegIdx(null);
                  }}
                />
              </div>
            </div>
          )}
        </div>
      </main>

      {/* Bottom Grown-Up Rating Dock */}
      <footer className="shrink-0">
        <div className="mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-2 rounded-2xl border-2 border-slate-200/80 bg-white/95 px-4 py-2.5 shadow-md">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold uppercase tracking-wider text-slate-500">
              Grown-Up Check
            </span>
            {currentCard.word_token?.audio_url && (
              <button
                type="button"
                data-testid="srs-hear-word-btn"
                onClick={handleHearWord}
                aria-label="Hear Word"
                className={`tactile-btn flex h-11 items-center gap-1.5 rounded-xl border px-3 text-xs font-bold shadow-sm transition-all ${
                  hearCuePulse
                    ? "animate-pulse border-amber-300 bg-amber-50 text-amber-800 ring-2 ring-amber-300"
                    : "border-sky-200 bg-sky-50 text-sky-700 hover:bg-sky-100"
                }`}
              >
                <Volume2 className="h-4 w-4" />
                <span>Hear Word</span>
              </button>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              data-testid="srs-rate-got_it"
              disabled={advancing || finishingRound}
              onClick={() => void handleRate("got_it")}
              className="tactile-btn flex h-12 items-center gap-1.5 rounded-xl bg-emerald-500 px-5 text-sm font-bold text-white shadow-sm disabled:opacity-50"
            >
              <CheckCircle2 className="h-4 w-4" />
              <span>Got it!</span>
            </button>

            <button
              type="button"
              data-testid="srs-rate-helped"
              disabled={advancing || finishingRound}
              onClick={() => void handleRate("helped")}
              className="tactile-btn flex h-12 items-center gap-1.5 rounded-xl bg-amber-500 px-5 text-sm font-bold text-white shadow-sm disabled:opacity-50"
            >
              <HelpCircle className="h-4 w-4" />
              <span>Helped</span>
            </button>

            <button
              type="button"
              data-testid="srs-rate-tricky"
              disabled={advancing || finishingRound}
              onClick={() => void handleRate("tricky")}
              className="tactile-btn flex h-12 items-center gap-1.5 rounded-xl bg-rose-500 px-5 text-sm font-bold text-white shadow-sm disabled:opacity-50"
            >
              <XCircle className="h-4 w-4" />
              <span>Tricky</span>
            </button>
          </div>
        </div>
      </footer>
    </div>
  );
};

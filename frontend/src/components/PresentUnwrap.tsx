import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  BookmarkCheck,
  Castle,
  Film,
  Gem,
  Home,
  Maximize2,
  Play,
  RotateCcw,
  Sparkles,
  Star,
  Trophy,
} from "lucide-react";
import { getSrsReward } from "../api";
import { player } from "../audio/player";
import { soundFx } from "../audio/soundFx";
import type { DanceStyle, LessonCompleteResponse, Profile, RewardVideoItem } from "../types";
import { CompanionAvatar } from "./CompanionAvatar";
import { ScratchRevealCanvas } from "./ScratchRevealCanvas";
import { SoundVideoModal } from "./SoundVideoModal";

interface PresentUnwrapProps {
  completion: LessonCompleteResponse;
  profile: Profile;
  onDoneToMap: () => void;
  onOpenStickerCastle?: () => void;
}

const CONFETTI_COLORS = [
  "#ff6b9d",
  "#ffd166",
  "#4ecdc4",
  "#7c6cff",
  "#ff9e64",
  "#34d399",
];

export const PresentUnwrap: React.FC<PresentUnwrapProps> = ({
  completion,
  profile,
  onDoneToMap,
  onOpenStickerCastle,
}) => {
  const reward = completion.reward;
  const isEffortCelebration =
    reward.reward_type === "effort_celebration" || Boolean(completion.effort_reward);

  const [tapCount, setTapCount] = useState(0);
  const [wiggleKey, setWiggleKey] = useState(0);
  const [dancing, setDancing] = useState<DanceStyle | string | null>(
    isEffortCelebration ? reward.dance_style || "rainbow_twirl" : null
  );
  const [scratchRevealed, setScratchRevealed] = useState(false);
  const [polledScratch, setPolledScratch] = useState(reward.scratch_reward ?? null);
  const [needsVideoPlay, setNeedsVideoPlay] = useState(false);
  const [videoModalOpen, setVideoModalOpen] = useState(false);
  const rewardVideoRef = useRef<HTMLVideoElement | null>(null);

  const rewardVideo: RewardVideoItem | null =
    completion.reward_video?.video_url ? completion.reward_video : null;

  useEffect(() => {
    setPolledScratch(reward.scratch_reward ?? null);
  }, [reward.scratch_reward]);

  useEffect(() => {
    if (!polledScratch || polledScratch.status !== "pending") return;
    let cancelled = false;
    let attempts = 0;
    const timer = window.setInterval(() => {
      attempts += 1;
      void getSrsReward(profile.id, polledScratch.reward_id)
        .then((fresh) => {
          if (cancelled) return;
          if (fresh.status !== "pending") {
            setPolledScratch(fresh);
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
  }, [profile.id, polledScratch]);

  const confettiPieces = useMemo(
    () =>
      Array.from({ length: 34 }, (_, i) => {
        const angle = (i / 34) * Math.PI * 2;
        const dist = 90 + (i % 5) * 45;
        return {
          id: i,
          tx: Math.round(Math.cos(angle) * dist),
          ty: Math.round(Math.sin(angle) * dist - 40),
          rot: (i % 2 === 0 ? 1 : -1) * (180 + (i % 6) * 60),
          color: CONFETTI_COLORS[i % CONFETTI_COLORS.length],
        };
      }),
    []
  );

  useEffect(() => {
    void player.playUrl("/api/media/audio/prompts/present_yay.mp3");
    if (isEffortCelebration) {
      soundFx.playConfettiPop();
    }
    return () => {
      player.stop();
    };
  }, [isEffortCelebration]);

  const startRewardVideo = (restart = false) => {
    const vid = rewardVideoRef.current;
    if (!vid) return;
    player.stop();
    setNeedsVideoPlay(false);
    if (restart) {
      vid.currentTime = 0;
    }
    const p = vid.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => setNeedsVideoPlay(true));
    }
  };

  useEffect(() => {
    if (!rewardVideo || isEffortCelebration || tapCount < 3) return;
    const vid = rewardVideoRef.current;
    if (!vid) return;
    player.stop();
    vid.currentTime = 0;
    const p = vid.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => setNeedsVideoPlay(true));
    }
  }, [rewardVideo, isEffortCelebration, tapCount]);

  const renderRewardVideoCard = () => {
    if (!rewardVideo || !rewardVideo.video_url) return null;
    return (
      <div
        data-testid="lesson-reward-video-card"
        className="flex w-full max-w-md flex-col gap-2.5 rounded-[2rem] border-4 border-purple-300 bg-white/95 p-3.5 text-center shadow-2xl"
      >
        <div className="flex items-center justify-between gap-2 px-1">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-purple-500 to-pink-500 px-3 py-1 text-xs font-bold text-white shadow-sm">
            <Film className="h-3.5 w-3.5" />
            <span>New Celebration Movie!</span>
          </span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => startRewardVideo(true)}
              aria-label="Replay celebration movie"
              className="tactile-btn flex h-8 items-center gap-1 rounded-full bg-purple-100 px-2.5 text-xs font-bold text-purple-800"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span>Replay</span>
            </button>
            <button
              type="button"
              onClick={() => {
                player.stop();
                rewardVideoRef.current?.pause();
                setVideoModalOpen(true);
              }}
              aria-label="Big screen celebration movie"
              className="tactile-btn flex h-8 items-center gap-1 rounded-full bg-amber-100 px-2.5 text-xs font-bold text-amber-900"
            >
              <Maximize2 className="h-3.5 w-3.5" />
              <span>Big Screen</span>
            </button>
          </div>
        </div>

        <div className="relative aspect-video w-full overflow-hidden rounded-2xl border-2 border-purple-200 bg-black shadow-inner">
          <video
            ref={rewardVideoRef}
            src={rewardVideo.video_url}
            poster={rewardVideo.poster_url ?? undefined}
            playsInline
            controls
            preload="auto"
            onPlay={() => {
              player.stop();
              setNeedsVideoPlay(false);
            }}
            className="h-full w-full object-contain"
          />
          {needsVideoPlay && (
            <button
              type="button"
              onClick={() => startRewardVideo(false)}
              aria-label="Play celebration movie"
              className="tactile-btn absolute inset-0 flex items-center justify-center bg-black/40"
            >
              <span className="flex h-16 w-16 items-center justify-center rounded-full border-4 border-white bg-gradient-to-br from-pink-500 to-amber-400 text-white shadow-2xl">
                <Play className="ml-1 h-8 w-8 fill-white" />
              </span>
            </button>
          )}
        </div>

        <div className="px-1">
          <h3 className="text-lg font-bold text-[#2a2138]">{rewardVideo.title}</h3>
          <p className="text-xs font-semibold text-purple-700">
            Saved to your Theater Gallery!
          </p>
        </div>
      </div>
    );
  };

  const handleTapPresent = () => {
    if (tapCount >= 3) return;
    const next = tapCount + 1;
    setTapCount(next);
    setWiggleKey((k) => k + 1);

    if (next === 1) {
      soundFx.playRibbonWiggle();
    } else if (next === 2) {
      soundFx.playLidPop();
    } else if (next === 3) {
      soundFx.playConfettiPop();
      setDancing(reward.dance_style || "rainbow_twirl");
      window.setTimeout(() => {
        setDancing(null);
      }, 3000);
    }
  };

  if (isEffortCelebration) {
    const scratch = polledScratch;
    const gemsEarned = completion.solo_stars_earned ?? 1;
    const totalGems = completion.total_solo_stars;
    const message =
      completion.mastery_message || "Spot saved — advances when mastered!";

    return (
      <div className="safe-area-shell relative flex h-full w-full flex-col items-center justify-between overflow-y-auto scroll-contain bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-4 sm:p-6">
        {/* Rainbow Gem Effort Banner */}
        <div className="flex flex-wrap items-center justify-center gap-3 rounded-full border-4 border-white bg-white/95 px-6 py-2.5 shadow-lg">
          <Gem className="h-7 w-7 text-fuchsia-500" />
          <span className="text-xl font-bold text-[#2a2138]">
            +{gemsEarned} Rainbow Gem!
            {totalGems !== undefined ? ` (${totalGems} Total)` : ""}
          </span>
        </div>

        {/* Center Stage: Dancing Companion + Instant Scratch-Reveal Surprise Picture */}
        <div className="relative my-2 flex w-full max-w-4xl flex-1 flex-col items-center justify-center gap-6 md:flex-row md:gap-10">
          <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center overflow-hidden">
            {confettiPieces.map((p) => (
              <span
                key={p.id}
                style={
                  {
                    backgroundColor: p.color,
                    "--tx": `${p.tx * 1.25}px`,
                    "--ty": `${p.ty * 1.25}px`,
                    "--rot": `${p.rot}deg`,
                  } as React.CSSProperties
                }
                className="animate-confetti absolute h-3.5 w-3.5 rounded-full"
              />
            ))}
          </div>

          <div className="flex flex-col items-center gap-3">
            <CompanionAvatar
              avatarId={profile.avatar_id}
              equippedProps={profile.equipped_props}
              danceStyle={dancing}
              size="xl"
              onClick={() => {
                soundFx.playConfettiPop();
                setDancing(reward.dance_style || "rainbow_twirl");
              }}
              speechText={`Amazing effort, ${profile.name}!`}
            />

            <div className="inline-flex items-center gap-2 rounded-full border-2 border-sky-200 bg-white/95 px-4 py-1.5 text-sm font-bold text-sky-900 shadow-sm">
              <BookmarkCheck className="h-4 w-4 text-sky-500" />
              <span>{message}</span>
            </div>
          </div>

          <div className="flex w-full max-w-md flex-col items-center gap-3 rounded-[2rem] border-4 border-amber-300 bg-white/95 p-4 text-center shadow-2xl">
            <h2 className="text-xl font-bold text-[#2a2138] sm:text-2xl">
              {reward.name || "Amazing Effort!"}
            </h2>
            {scratch?.image_url ? (
              <>
                <ScratchRevealCanvas
                  key={scratch.reward_id}
                  imageUrl={scratch.image_url}
                  alt={scratch.caption || "Surprise picture"}
                  locked={false}
                  onRevealed={() => setScratchRevealed(true)}
                  className="aspect-[4/3] w-full shadow-lg"
                />
                <p className="text-sm font-bold text-purple-700">
                  {scratchRevealed && scratch.caption
                    ? scratch.caption
                    : "Rub the rainbow to reveal your surprise picture!"}
                </p>
              </>
            ) : (
              <div className="flex aspect-[4/3] w-full flex-col items-center justify-center gap-3 rounded-3xl bg-gradient-to-br from-pink-100 via-amber-100 to-cyan-100 p-6">
                <div className="flex h-28 w-28 items-center justify-center rounded-full bg-gradient-to-br from-fuchsia-400 via-amber-400 to-cyan-400 text-white shadow-xl">
                  <Gem className="h-16 w-16" />
                </div>
                <p className="text-base font-bold text-[#2a2138]">
                  Rainbow Gem earned!
                </p>
              </div>
            )}
          </div>

          {renderRewardVideoCard()}
        </div>

        <div className="flex min-h-[68px] items-center justify-center gap-4">
          <button
            type="button"
            onClick={onDoneToMap}
            className="tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-2xl border-4 border-white bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-xl"
          >
            <Home className="h-6 w-6" />
            <span>Back to Map</span>
          </button>
        </div>

        {videoModalOpen && rewardVideo?.video_url && (
          <SoundVideoModal
            videoUrl={rewardVideo.video_url}
            title={rewardVideo.title}
            doneLabel="Done"
            onDone={() => setVideoModalOpen(false)}
            onClose={() => setVideoModalOpen(false)}
          />
        )}
      </div>
    );
  }

  const isSticker = reward.reward_type === "sticker";
  const isGoldenBook =
    reward.reward_type === "trophy" ||
    reward.reward_type === "book_trophy" ||
    reward.reward_type === "golden_book";

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col items-center justify-between overflow-hidden bg-gradient-to-br from-[#ffe6f2] via-[#fff5d6] to-[#d9f7ff] p-6">
      {/* Top Stars Earned Banner */}
      <div className="flex items-center gap-3 rounded-full border-4 border-white bg-white/90 px-6 py-2.5 shadow-lg">
        <Star className="h-7 w-7 fill-amber-400 text-amber-500" />
        <span className="text-xl font-bold text-[#2a2138]">
          +{completion.stars_earned} Star! ({completion.total_stars} Total)
        </span>
      </div>

      {/* Center Stage: Companion + 3-Tap Present Box */}
      <div className="relative flex flex-1 flex-col items-center justify-center gap-6 sm:flex-row sm:gap-12">
        <CompanionAvatar
          avatarId={profile.avatar_id}
          equippedProps={profile.equipped_props}
          danceStyle={dancing}
          size="xl"
          speechText={
            tapCount === 0
              ? "Tap your present!"
              : tapCount === 1
                ? "Untied! Tap again!"
                : tapCount === 2
                  ? "Pop! One more tap!"
                  : `Yay! ${reward.name}!`
          }
        />

        {tapCount < 3 ? (
          <div className="relative flex flex-col items-center">
            {/* Confetti explosion on tap 2 */}
            {tapCount >= 2 && (
              <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center">
                {confettiPieces.map((p) => (
                  <span
                    key={p.id}
                    style={
                      {
                        backgroundColor: p.color,
                        "--tx": `${p.tx}px`,
                        "--ty": `${p.ty}px`,
                        "--rot": `${p.rot}deg`,
                      } as React.CSSProperties
                    }
                    className="animate-confetti absolute h-4 w-3 rounded-sm shadow"
                  />
                ))}
              </div>
            )}

            <button
              key={wiggleKey}
              type="button"
              data-tap-count={tapCount}
              onClick={handleTapPresent}
              aria-label={`Open present (tap ${tapCount + 1} of 3)`}
              className={`tactile-btn kid-target relative flex h-60 w-60 flex-col items-center justify-center rounded-[2.5rem] focus:outline-none sm:h-68 sm:w-68 ${
                tapCount >= 1 ? "animate-present-wiggle" : ""
              }`}
            >
              {/* Lid (pops up & tilts on Tap 2) */}
              <div
                className={`relative z-20 flex h-16 w-60 items-center justify-center rounded-2xl border-4 border-white bg-gradient-to-r from-rose-400 via-pink-500 to-fuchsia-500 shadow-xl transition-all duration-500 ${
                  tapCount >= 2
                    ? "-translate-y-14 -rotate-12 scale-105 opacity-75"
                    : "translate-y-2"
                }`}
              >
                {/* Bow */}
                <div
                  className={`flex items-center gap-1 transition-all duration-500 ${
                    tapCount >= 1 ? "-translate-y-6 scale-125 opacity-0" : ""
                  }`}
                >
                  <span className="h-9 w-9 rounded-full border-4 border-amber-200 bg-amber-400 shadow" />
                  <span className="h-7 w-7 rounded-full border-4 border-white bg-amber-300 shadow" />
                  <span className="h-9 w-9 rounded-full border-4 border-amber-200 bg-amber-400 shadow" />
                </div>
              </div>

              {/* Box Body */}
              <div className="relative z-10 flex h-44 w-52 items-center justify-center overflow-hidden rounded-b-3xl rounded-t-xl border-4 border-white bg-gradient-to-br from-pink-400 via-rose-400 to-amber-300 shadow-2xl">
                {/* Vertical ribbon unties on tap 1 */}
                <div
                  className={`h-full w-10 bg-amber-300/95 transition-all duration-500 ${
                    tapCount >= 1 ? "scale-x-0 opacity-0" : "scale-x-100"
                  }`}
                />
                {tapCount >= 2 && (
                  <Sparkles className="absolute h-16 w-16 animate-pulse text-white drop-shadow-lg" />
                )}
              </div>
            </button>

            <p className="mt-2 rounded-full bg-white/90 px-5 py-2 text-lg font-bold text-[#2a2138] shadow">
              Tap {3 - tapCount} more {3 - tapCount === 1 ? "time" : "times"}!
            </p>
          </div>
        ) : (
          /* Tap 3: Reward Burst + Celebration Video! */
          <div className="flex w-full max-w-5xl flex-col items-center justify-center gap-5 lg:flex-row">
            <div className="relative flex flex-col items-center gap-4 rounded-[2.5rem] border-4 border-amber-300 bg-white/95 px-8 py-6 text-center shadow-2xl">
              {/* Confetti burst */}
              <div className="pointer-events-none absolute inset-0 z-20 flex items-center justify-center overflow-visible">
                {confettiPieces.map((p) => (
                  <span
                    key={p.id}
                    style={
                      {
                        backgroundColor: p.color,
                        "--tx": `${p.tx * 1.25}px`,
                        "--ty": `${p.ty * 1.25}px`,
                        "--rot": `${p.rot}deg`,
                      } as React.CSSProperties
                    }
                    className="animate-confetti absolute h-3.5 w-3.5 rounded-full"
                  />
                ))}
              </div>

              {reward.image_url ? (
                <img
                  src={reward.image_url}
                  alt={reward.name}
                  className="relative z-10 h-44 w-44 object-contain drop-shadow-xl"
                />
              ) : (
                <div className="relative z-10 flex h-36 w-36 items-center justify-center rounded-full bg-gradient-to-br from-amber-300 to-yellow-500 text-white shadow-xl">
                  {isGoldenBook ? (
                    <Trophy className="h-20 w-20" />
                  ) : (
                    <Sparkles className="h-20 w-20" />
                  )}
                </div>
              )}

              <h2 className="relative z-10 text-2xl sm:text-3xl font-bold text-[#2a2138]">
                {reward.name}
              </h2>
            </div>

            {renderRewardVideoCard()}
          </div>
        )}
      </div>

      {/* Bottom Action Buttons (Shown after Tap 3) */}
      <div className="flex min-h-[68px] items-center justify-center gap-4">
        {tapCount >= 3 && (
          <>
            {isSticker && onOpenStickerCastle && (
              <button
                type="button"
                onClick={onOpenStickerCastle}
                className="tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-2xl border-4 border-white bg-gradient-to-r from-pink-500 to-rose-500 px-6 text-lg font-bold text-white shadow-xl"
              >
                <Castle className="h-6 w-6" />
                <span>Sticker Castle</span>
              </button>
            )}
            <button
              type="button"
              onClick={onDoneToMap}
              className="tactile-btn kid-target flex h-16 items-center gap-2.5 rounded-2xl border-4 border-white bg-gradient-to-r from-emerald-400 to-teal-500 px-8 text-xl font-bold text-white shadow-xl"
            >
              <Home className="h-6 w-6" />
              <span>Back to Map</span>
            </button>
          </>
        )}
      </div>

      {videoModalOpen && rewardVideo?.video_url && (
        <SoundVideoModal
          videoUrl={rewardVideo.video_url}
          title={rewardVideo.title}
          doneLabel="Done"
          onDone={() => setVideoModalOpen(false)}
          onClose={() => setVideoModalOpen(false)}
        />
      )}
    </div>
  );
};

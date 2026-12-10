import React, { useEffect, useMemo, useState } from "react";
import { Castle, Home, Sparkles, Star, Trophy } from "lucide-react";
import { player } from "../audio/player";
import { soundFx } from "../audio/soundFx";
import type { DanceStyle, LessonCompleteResponse, Profile } from "../types";
import { CompanionAvatar } from "./CompanionAvatar";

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
  const [tapCount, setTapCount] = useState(0);
  const [wiggleKey, setWiggleKey] = useState(0);
  const [dancing, setDancing] = useState<DanceStyle | string | null>(null);

  const reward = completion.reward;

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
    return () => {
      player.stop();
    };
  }, []);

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
          /* Tap 3: Reward Burst! */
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
    </div>
  );
};

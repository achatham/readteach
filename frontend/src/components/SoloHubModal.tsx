import React, { useEffect, useState } from "react";
import {
  BookOpen,
  Blocks,
  Gem,
  Sparkles,
  Volume2,
  X,
} from "lucide-react";
import { getSoloHub } from "../api";
import { player } from "../audio/player";
import { soundFx } from "../audio/soundFx";
import type { Profile, SoloGameMeta, SoloGameType, SoloHubResponse } from "../types";
import { CompanionAvatar } from "./CompanionAvatar";

// Fallback if lucide icon alias isn't present — verify lucide-react exports below
export interface SoloHubModalProps {
  childId: string;
  profile: Profile;
  initialSoloStars?: number;
  onStartGame: (gameType: SoloGameType) => void;
  onOpenBookshelf: () => void;
  onClose: () => void;
}

const DEFAULT_GAMES: SoloGameMeta[] = [
  {
    game_type: "vowel_pop",
    title: "Vowel Pop!",
    subtitle: "Pop the missing vowel sound",
    item_count: 5,
    prompt_audio_url: "/api/media/audio/prompts/solo_vowel_pop.mp3",
  },
  {
    game_type: "sight_pop",
    title: "Treasure Words",
    subtitle: "Open the matching word chest",
    item_count: 5,
    prompt_audio_url: "/api/media/audio/prompts/solo_sight_pop.mp3",
  },
  {
    game_type: "sound_builders",
    title: "Sound Builders",
    subtitle: "Build words sound by sound",
    item_count: 5,
    prompt_audio_url: "/api/media/audio/prompts/solo_builders.mp3",
  },
];

const CARD_STYLE: Record<
  SoloGameType,
  { gradient: string; border: string; badge: string }
> = {
  vowel_pop: {
    gradient: "from-violet-400 via-fuchsia-400 to-pink-500",
    border: "border-fuchsia-200",
    badge: "a · e · i · o · u",
  },
  sight_pop: {
    gradient: "from-amber-400 via-orange-400 to-rose-400",
    border: "border-amber-200",
    badge: "Sight Gold",
  },
  sound_builders: {
    gradient: "from-teal-400 via-emerald-400 to-cyan-500",
    border: "border-teal-200",
    badge: "b · d · g",
  },
};

export const SoloHubModal: React.FC<SoloHubModalProps> = ({
  childId,
  profile,
  initialSoloStars = 0,
  onStartGame,
  onOpenBookshelf,
  onClose,
}) => {
  const [hub, setHub] = useState<SoloHubResponse | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    void getSoloHub(childId)
      .then((data) => {
        if (!cancelled) setHub(data);
      })
      .catch(() => undefined)
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
      player.stop();
    };
  }, [childId]);

  const games = hub?.games && hub.games.length > 0 ? hub.games : DEFAULT_GAMES;
  const soloStars = hub?.solo_stars ?? initialSoloStars;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Reader Solo Corner"
      className="safe-area-shell fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-3 backdrop-blur-sm sm:p-5"
    >
      <div className="flex max-h-[92dvh] w-full max-w-4xl flex-col overflow-y-auto scroll-contain rounded-[2.25rem] border-4 border-amber-200 bg-gradient-to-br from-[#fffaf2] via-[#fef2f8] to-[#ecfeff] p-5 shadow-2xl sm:p-7">
        {/* Kid-Only Top Header (Zero Adult Controls / Zero REC) */}
        <div className="mb-5 flex items-center justify-between gap-3">
          <div className="flex items-center gap-3">
            <CompanionAvatar
              avatarId={profile.avatar_id}
              equippedProps={profile.equipped_props}
              size="sm"
            />
            <div>
              <h2 className="text-2xl font-bold text-[#2a2138] sm:text-3xl">
                {profile.name}&rsquo;s Solo Corner
              </h2>
              <p className="text-sm font-bold text-purple-700">
                Pick a fun game to play all by yourself!
              </p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            <div
              aria-label={`Rainbow Gems: ${soloStars}`}
              className="flex items-center gap-2 rounded-full border-2 border-white bg-gradient-to-r from-fuchsia-500 via-pink-500 to-amber-400 px-4 py-2 text-base font-bold text-white shadow-md"
            >
              <Gem className="h-5 w-5" />
              <span>{soloStars}</span>
            </div>

            <button
              type="button"
              onClick={() => {
                player.stop();
                onClose();
              }}
              aria-label="Close solo corner"
              className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-full border-2 border-white bg-white text-[#2a2138] shadow-md"
            >
              <X className="h-7 w-7" />
            </button>
          </div>
        </div>

        {/* 2x2 Big-Icon Game Picker */}
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          {games.map((game) => {
            const style = CARD_STYLE[game.game_type] ?? CARD_STYLE.vowel_pop;
            return (
              <div
                key={game.game_type}
                role="button"
                tabIndex={0}
                data-testid={`solo-game-${game.game_type}`}
                onClick={() => {
                  soundFx.playTileTap();
                  onStartGame(game.game_type);
                }}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") {
                    e.preventDefault();
                    soundFx.playTileTap();
                    onStartGame(game.game_type);
                  }
                }}
                className={`tactile-btn kid-target group relative flex cursor-pointer items-center gap-4 rounded-[2rem] border-4 ${style.border} bg-white p-4 text-left shadow-xl transition-transform`}
              >
                <div
                  className={`flex h-20 w-20 shrink-0 items-center justify-center rounded-3xl bg-gradient-to-br ${style.gradient} text-white shadow-lg sm:h-24 sm:w-24`}
                >
                  {game.game_type === "vowel_pop" ? (
                    <Sparkles className="h-11 w-11" />
                  ) : game.game_type === "sight_pop" ? (
                    <Gem className="h-11 w-11" />
                  ) : (
                    <Blocks className="h-11 w-11" />
                  )}
                </div>

                <div className="min-w-0 flex-1">
                  <span className="inline-block rounded-full bg-purple-100 px-2.5 py-0.5 text-xs font-bold text-purple-800">
                    {style.badge}
                  </span>
                  <h3 className="mt-1 text-xl font-bold text-[#2a2138] sm:text-2xl">
                    {game.title}
                  </h3>
                  <p className="text-sm font-medium text-slate-500">
                    {loading ? "Getting ready..." : game.subtitle}
                  </p>
                </div>

                {game.prompt_audio_url && (
                  <button
                    type="button"
                    aria-label={`Hear about ${game.title}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      void player.playUrl(game.prompt_audio_url);
                    }}
                    className="tactile-btn flex h-12 w-12 shrink-0 items-center justify-center rounded-full border-2 border-sky-200 bg-sky-50 text-sky-600 shadow-sm hover:bg-sky-100"
                  >
                    <Volume2 className="h-6 w-6" />
                  </button>
                )}
              </div>
            );
          })}

          {/* 4th Card: Read-Along Books */}
          <button
            type="button"
            data-testid="solo-game-bookshelf"
            onClick={() => {
              soundFx.playTileTap();
              onOpenBookshelf();
            }}
            className="tactile-btn kid-target flex items-center gap-4 rounded-[2rem] border-4 border-amber-200 bg-white p-4 text-left shadow-xl"
          >
            <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-3xl bg-gradient-to-br from-amber-400 via-yellow-400 to-orange-500 text-white shadow-lg sm:h-24 sm:w-24">
              <BookOpen className="h-11 w-11" />
            </div>
            <div className="min-w-0 flex-1">
              <span className="inline-block rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-bold text-amber-800">
                Stories
              </span>
              <h3 className="mt-1 text-xl font-bold text-[#2a2138] sm:text-2xl">
                Read-Along Books
              </h3>
              <p className="text-sm font-medium text-slate-500">
                Tap words &amp; hunt for treasures
              </p>
            </div>
          </button>
        </div>
      </div>
    </div>
  );
};

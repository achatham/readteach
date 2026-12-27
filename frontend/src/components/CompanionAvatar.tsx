import React from "react";
import type { DanceStyle } from "../types";

export interface CompanionAvatarProps {
  avatarId: string;
  equippedProps?: string[];
  danceStyle?: DanceStyle | string | null;
  size?: "sm" | "md" | "lg" | "xl";
  onClick?: () => void;
  speechText?: string | null;
  className?: string;
}

const SIZE_MAP: Record<NonNullable<CompanionAvatarProps["size"]>, string> = {
  sm: "h-16 w-16",
  md: "h-24 w-24",
  lg: "h-32 w-32",
  xl: "h-44 w-44",
};

const WINGS_PAD_MAP: Record<NonNullable<CompanionAvatarProps["size"]>, string> = {
  sm: "px-5",
  md: "px-7",
  lg: "px-9",
  xl: "px-14",
};

function getDanceClass(danceStyle?: DanceStyle | string | null): string {
  if (!danceStyle) return "animate-companion-float";
  if (danceStyle === "muppet_wiggle") return "animate-dance-muppet-wiggle";
  if (danceStyle === "fairy_spin") return "animate-dance-fairy-spin";
  return "animate-dance-rainbow-twirl";
}

export const CompanionAvatar: React.FC<CompanionAvatarProps> = ({
  avatarId,
  equippedProps = [],
  danceStyle = null,
  size = "md",
  onClick,
  speechText = null,
  className = "",
}) => {
  const hasWings = equippedProps.includes("prop_wings");
  const hasTiara = equippedProps.includes("prop_tiara");
  const hasGlasses = equippedProps.includes("prop_glasses");
  const hasBowtie = equippedProps.includes("prop_bowtie");

  const avatarSrc = `/api/media/art/companions/${encodeURIComponent(avatarId || "pam")}.webp`;

  return (
    <div
      className={`relative inline-flex flex-col items-center ${
        hasWings ? WINGS_PAD_MAP[size] : ""
      } ${className}`}
    >
      {speechText && (
        <div className="relative z-30 mb-6 max-w-[260px] rounded-2xl border-2 border-amber-200 bg-white/95 px-4 py-2 text-center text-sm font-bold text-[#2a2138] shadow-md">
          {speechText}
        </div>
      )}

      <div
        role={onClick ? "button" : undefined}
        tabIndex={onClick ? 0 : undefined}
        aria-label={onClick ? `Companion ${avatarId}` : undefined}
        onClick={onClick}
        onKeyDown={
          onClick
            ? (e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onClick();
                }
              }
            : undefined
        }
        className={`relative select-none ${SIZE_MAP[size]} ${getDanceClass(danceStyle)} ${
          onClick ? "tactile-btn cursor-pointer" : ""
        }`}
      >
        {/* Wings sit gracefully behind the companion portrait */}
        {hasWings && (
          <img
            src="/api/media/art/props/prop_wings.webp"
            alt=""
            draggable={false}
            data-testid="companion-prop-wings"
            className="pointer-events-none absolute top-[48%] left-1/2 z-0 w-[195%] max-w-none -translate-x-1/2 -translate-y-1/2 object-contain drop-shadow-[0_4px_10px_rgba(168,85,247,0.3)]"
          />
        )}

        <div className="relative z-10 h-full w-full overflow-hidden rounded-full border-4 border-white bg-gradient-to-br from-[#fff3d6] via-[#ffe6f2] to-[#dcf5ff] shadow-xl">
          <img
            src={avatarSrc}
            alt={avatarId}
            draggable={false}
            className="h-full w-full object-cover"
          />
        </div>

        {/* Tiara crowns the top of the companion */}
        {hasTiara && (
          <img
            src="/api/media/art/props/prop_tiara.webp"
            alt=""
            draggable={false}
            className="pointer-events-none absolute -top-[18%] left-1/2 z-20 w-[56%] -translate-x-1/2 object-contain drop-shadow-md"
          />
        )}

        {/* Glasses overlay across face */}
        {hasGlasses && (
          <img
            src="/api/media/art/props/prop_glasses.webp"
            alt=""
            draggable={false}
            className="pointer-events-none absolute top-[30%] left-1/2 z-20 w-[56%] -translate-x-1/2 object-contain drop-shadow"
          />
        )}

        {/* Bowtie sits at the collar */}
        {hasBowtie && (
          <img
            src="/api/media/art/props/prop_bowtie.webp"
            alt=""
            draggable={false}
            className="pointer-events-none absolute -bottom-[6%] left-1/2 z-20 w-[44%] -translate-x-1/2 object-contain drop-shadow-md"
          />
        )}
      </div>
    </div>
  );
};

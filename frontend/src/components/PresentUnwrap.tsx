import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  BookmarkCheck,
  Castle,
  Crown,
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
  "#ff5c93",
  "#ffd166",
  "#38bdf8",
  "#a855f7",
  "#fb923c",
  "#34d399",
  "#f472b6",
  "#facc15",
];

type ConfettiShape = "ribbon" | "star" | "diamond" | "dot";

interface ConfettiPiece {
  id: number;
  tx: number;
  ty: number;
  rot: number;
  color: string;
  shape: ConfettiShape;
  size: number;
  delayMs: number;
  durMs: number;
}

interface FloatingSparkle {
  id: number;
  leftPct: number;
  topPct: number;
  size: number;
  delayS: number;
  durS: number;
  color: string;
}

interface RisingMagicParticle {
  id: number;
  mx: number;
  my: number;
  mrot: number;
  delayS: number;
  durS: number;
  leftPct: number;
  color: string;
  kind: "star" | "sparkle" | "heart";
}

const AMBIENT_SPARKLES: FloatingSparkle[] = [
  { id: 0, leftPct: 8, topPct: 18, size: 16, delayS: 0.0, durS: 3.4, color: "#fbbf24" },
  { id: 1, leftPct: 16, topPct: 72, size: 12, delayS: 0.8, durS: 4.1, color: "#f472b6" },
  { id: 2, leftPct: 24, topPct: 28, size: 14, delayS: 1.5, durS: 3.7, color: "#a78bfa" },
  { id: 3, leftPct: 76, topPct: 22, size: 18, delayS: 0.4, durS: 3.2, color: "#facc15" },
  { id: 4, leftPct: 86, topPct: 68, size: 14, delayS: 1.2, durS: 4.0, color: "#38bdf8" },
  { id: 5, leftPct: 91, topPct: 34, size: 12, delayS: 2.1, durS: 3.6, color: "#fb7185" },
  { id: 6, leftPct: 48, topPct: 14, size: 15, delayS: 0.6, durS: 3.9, color: "#fde047" },
  { id: 7, leftPct: 62, topPct: 82, size: 13, delayS: 1.7, durS: 3.5, color: "#c084fc" },
  { id: 8, leftPct: 35, topPct: 84, size: 11, delayS: 1.0, durS: 4.2, color: "#34d399" },
  { id: 9, leftPct: 68, topPct: 16, size: 12, delayS: 2.4, durS: 3.8, color: "#fb923c" },
];

const RISING_MAGIC: RisingMagicParticle[] = [
  { id: 0, mx: -48, my: -128, mrot: -135, delayS: 0.0, durS: 1.8, leftPct: 34, color: "#fde047", kind: "star" },
  { id: 1, mx: 42, my: -138, mrot: 150, delayS: 0.25, durS: 1.9, leftPct: 62, color: "#f472b6", kind: "sparkle" },
  { id: 2, mx: -14, my: -152, mrot: 90, delayS: 0.45, durS: 2.0, leftPct: 48, color: "#ffffff", kind: "star" },
  { id: 3, mx: 64, my: -118, mrot: 180, delayS: 0.7, durS: 1.7, leftPct: 58, color: "#38bdf8", kind: "heart" },
  { id: 4, mx: -66, my: -115, mrot: -160, delayS: 0.9, durS: 1.85, leftPct: 40, color: "#c084fc", kind: "sparkle" },
  { id: 5, mx: 18, my: -145, mrot: -95, delayS: 1.15, durS: 1.75, leftPct: 52, color: "#fbbf24", kind: "star" },
  { id: 6, mx: -32, my: -135, mrot: 110, delayS: 1.35, durS: 2.0, leftPct: 45, color: "#fb7185", kind: "heart" },
  { id: 7, mx: 50, my: -126, mrot: -120, delayS: 1.55, durS: 1.8, leftPct: 55, color: "#fde047", kind: "sparkle" },
];

function buildConfetti(count: number, radiusScale = 1): ConfettiPiece[] {
  const shapes: ConfettiShape[] = ["ribbon", "star", "diamond", "dot"];
  return Array.from({ length: count }, (_, i) => {
    const angle = (i / count) * Math.PI * 2 + (i % 3) * 0.14;
    const dist = (95 + (i % 6) * 44) * radiusScale;
    return {
      id: i,
      tx: Math.round(Math.cos(angle) * dist),
      ty: Math.round(Math.sin(angle) * dist - 55 * radiusScale),
      rot: (i % 2 === 0 ? 1 : -1) * (200 + (i % 7) * 75),
      color: CONFETTI_COLORS[i % CONFETTI_COLORS.length],
      shape: shapes[i % shapes.length],
      size: 10 + (i % 4) * 3,
      delayMs: (i % 5) * 35,
      durMs: 1200 + (i % 5) * 140,
    };
  });
}

const ConfettiBurst: React.FC<{ pieces: ConfettiPiece[]; burstKey: number }> = ({
  pieces,
  burstKey,
}) => (
  <div
    key={burstKey}
    aria-hidden="true"
    className="pointer-events-none absolute inset-0 z-30 flex items-center justify-center overflow-visible"
  >
    {pieces.map((p) => {
      const style = {
        "--tx": `${p.tx}px`,
        "--ty": `${p.ty}px`,
        "--rot": `${p.rot}deg`,
        "--cdelay": `${p.delayMs}ms`,
        "--cdur": `${p.durMs}ms`,
      } as React.CSSProperties;

      if (p.shape === "star") {
        return (
          <svg
            key={p.id}
            style={{ ...style, width: p.size + 4, height: p.size + 4 }}
            viewBox="0 0 24 24"
            className="animate-confetti absolute drop-shadow-sm"
          >
            <path
              d="M12 2l2.6 6.4L21 9.3l-5 4.4 1.5 6.3L12 16.6 6.5 20 8 13.7 3 9.3l6.4-.9L12 2z"
              fill={p.color}
            />
          </svg>
        );
      }
      if (p.shape === "ribbon") {
        return (
          <span
            key={p.id}
            style={{
              ...style,
              backgroundColor: p.color,
              width: Math.max(6, Math.round(p.size * 0.55)),
              height: p.size + 6,
            }}
            className="animate-confetti absolute rounded-full shadow-sm"
          />
        );
      }
      if (p.shape === "diamond") {
        return (
          <span
            key={p.id}
            style={{
              ...style,
              backgroundColor: p.color,
              width: p.size,
              height: p.size,
              clipPath: "polygon(50% 0%, 100% 50%, 50% 100%, 0% 50%)",
            }}
            className="animate-confetti absolute shadow-sm"
          />
        );
      }
      return (
        <span
          key={p.id}
          style={{
            ...style,
            backgroundColor: p.color,
            width: p.size,
            height: p.size,
          }}
          className="animate-confetti absolute rounded-full shadow-sm"
        />
      );
    })}
  </div>
);

interface StorybookGiftBoxProps {
  tapCount: number;
  isGolden: boolean;
  childName: string;
}

const StorybookGiftBox: React.FC<StorybookGiftBoxProps> = ({
  tapCount,
  isGolden,
  childName,
}) => {
  const palette = isGolden
    ? {
        bodyGradStart: "#fde047",
        bodyGradMid: "#f59e0b",
        bodyGradEnd: "#b45309",
        sideShade: "#92400e",
        lidTop: "#fef08a",
        lidMid: "#fbbf24",
        lidBottom: "#d97706",
        ribbonMain: "#a855f7",
        ribbonLight: "#e9d5ff",
        ribbonDark: "#6b21a8",
        dotColor: "rgba(255,255,255,0.42)",
        glowRgba: "rgba(251, 191, 36, 0.55)",
      }
    : {
        bodyGradStart: "#fb7185",
        bodyGradMid: "#ec4899",
        bodyGradEnd: "#be185d",
        sideShade: "#9d174d",
        lidTop: "#fda4af",
        lidMid: "#f43f5e",
        lidBottom: "#be185d",
        ribbonMain: "#fbbf24",
        ribbonLight: "#fef08a",
        ribbonDark: "#d97706",
        dotColor: "rgba(255,255,255,0.34)",
        glowRgba: "rgba(244, 114, 182, 0.45)",
      };

  const ribbonUntied = tapCount >= 1;
  const lidPopped = tapCount >= 2;

  return (
    <div className="relative flex h-72 w-72 items-center justify-center sm:h-80 sm:w-80">
      {/* Warm Radiant Aura behind box (grows dramatically per tap) */}
      <div
        aria-hidden="true"
        className={`pointer-events-none absolute inset-0 rounded-full blur-2xl transition-all duration-500 ${
          lidPopped
            ? "scale-125 bg-gradient-to-tr from-amber-300/80 via-yellow-200/85 to-pink-300/75 opacity-100"
            : ribbonUntied
              ? "scale-105 bg-gradient-to-tr from-pink-300/60 via-amber-200/70 to-fuchsia-200/60 opacity-90"
              : "scale-95 bg-gradient-to-tr from-pink-200/50 via-amber-100/60 to-sky-200/45 opacity-80"
        }`}
      />

      {/* Spinning Sunburst Rays behind the gift box (visible on tap 1, radiant on tap 2) */}
      <div
        aria-hidden="true"
        className={`pointer-events-none absolute -inset-10 flex items-center justify-center transition-all duration-500 ${
          lidPopped ? "scale-110 opacity-95" : ribbonUntied ? "scale-95 opacity-55" : "scale-75 opacity-25"
        }`}
      >
        <div
          className="animate-sunburst-spin h-full w-full rounded-full"
          style={{
            background:
              "repeating-conic-gradient(from 0deg, rgba(255,251,235,0.58) 0deg 14deg, transparent 14deg 30deg)",
            maskImage: "radial-gradient(circle, black 22%, transparent 72%)",
            WebkitMaskImage: "radial-gradient(circle, black 22%, transparent 72%)",
          }}
        />
      </div>

      {/* Volumetric Golden Light Beams pouring out of open box on Tap 2 */}
      {lidPopped && (
        <svg
          aria-hidden="true"
          viewBox="0 0 280 220"
          className="pointer-events-none absolute -top-16 left-1/2 z-10 h-56 w-72 -translate-x-1/2 overflow-visible"
        >
          <defs>
            <linearGradient id="magicBeamGrad" x1="0" y1="1" x2="0" y2="0">
              <stop offset="0%" stopColor="#fef08a" stopOpacity="0.92" />
              <stop offset="45%" stopColor="#fde047" stopOpacity="0.48" />
              <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
            </linearGradient>
          </defs>
          <polygon points="88,185 192,185 268,12 12,12" fill="url(#magicBeamGrad)" />
          <polygon points="105,185 175,185 224,4 56,4" fill="url(#magicBeamGrad)" opacity="0.8" />
        </svg>
      )}

      {/* Rising Magic Stars & Hearts escaping from the open box on Tap 2 */}
      {lidPopped && (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-x-0 top-12 z-20 h-32 overflow-visible"
        >
          {RISING_MAGIC.map((m) => (
            <span
              key={m.id}
              style={
                {
                  left: `${m.leftPct}%`,
                  "--mx": `${m.mx}px`,
                  "--my": `${m.my}px`,
                  "--mrot": `${m.mrot}deg`,
                  "--mdelay": `${m.delayS}s`,
                  "--mdur": `${m.durS}s`,
                  color: m.color,
                } as React.CSSProperties
              }
              className="animate-magic-rise absolute top-6 drop-shadow-[0_0_8px_rgba(255,255,255,0.9)]"
            >
              {m.kind === "star" ? (
                <svg width="22" height="22" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M12 2l2.6 6.4L21 9.3l-5 4.4 1.5 6.3L12 16.6 6.5 20 8 13.7 3 9.3l6.4-.9L12 2z" />
                </svg>
              ) : m.kind === "heart" ? (
                <svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M12 21.35l-1.45-1.32C5.4 15.36 2 12.28 2 8.5 2 5.42 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.09C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.42 22 8.5c0 3.78-3.4 6.86-8.55 11.54L12 21.35z" />
                </svg>
              ) : (
                <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor">
                  <path d="M12 1l2.5 8.5L23 12l-8.5 2.5L12 23l-2.5-8.5L1 12l8.5-2.5L12 1z" />
                </svg>
              )}
            </span>
          ))}
        </div>
      )}

      {/* Ground Shadow */}
      <div
        aria-hidden="true"
        className={`pointer-events-none absolute bottom-3 h-7 w-48 rounded-full bg-[#6d2859]/30 blur-md ${
          tapCount === 0 ? "animate-present-shadow" : ""
        }`}
      />

      {/* Main Layered Gift Box Assembly */}
      <div
        className={`relative z-20 flex flex-col items-center ${
          tapCount === 0 ? "animate-present-idle" : ""
        }`}
      >
        {/* 1) SCULPTED SATIN BOW + CURLING TAILS (springs & flutters off on Tap 1) */}
        <div
          className={`pointer-events-none relative z-30 -mb-6 transition-all duration-500 ease-out ${
            ribbonUntied
              ? "-translate-y-20 rotate-[26deg] scale-125 opacity-0"
              : "translate-y-0 rotate-0 scale-100 opacity-100"
          }`}
        >
          <svg
            width="156"
            height="86"
            viewBox="0 0 156 86"
            className="overflow-visible drop-shadow-[0_6px_10px_rgba(120,53,15,0.28)]"
          >
            <defs>
              <linearGradient id="bowLoopGrad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor={palette.ribbonLight} />
                <stop offset="48%" stopColor={palette.ribbonMain} />
                <stop offset="100%" stopColor={palette.ribbonDark} />
              </linearGradient>
              <linearGradient id="bowKnotGrad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#ffffff" stopOpacity="0.9" />
                <stop offset="30%" stopColor={palette.ribbonLight} />
                <stop offset="100%" stopColor={palette.ribbonDark} />
              </linearGradient>
            </defs>

            {/* Left fluttering ribbon tail */}
            <path
              d="M68 56 C48 64, 34 74, 18 82 L28 69 L14 64 C32 58, 50 51, 68 48 Z"
              fill={palette.ribbonDark}
              stroke="#ffffff"
              strokeWidth="2.5"
              strokeLinejoin="round"
            />
            {/* Right fluttering ribbon tail */}
            <path
              d="M88 56 C108 64, 122 74, 138 82 L128 69 L142 64 C124 58, 106 51, 88 48 Z"
              fill={palette.ribbonDark}
              stroke="#ffffff"
              strokeWidth="2.5"
              strokeLinejoin="round"
            />
            {/* Left lush satin loop */}
            <path
              d="M72 52 C42 54, 14 42, 18 22 C22 4, 52 8, 74 40 Z"
              fill="url(#bowLoopGrad)"
              stroke="#ffffff"
              strokeWidth="3"
              strokeLinejoin="round"
            />
            {/* Left inner crease shadow */}
            <path
              d="M66 47 C47 45, 31 37, 32 27 C34 21, 49 23, 68 43 Z"
              fill={palette.ribbonDark}
              opacity="0.32"
            />
            {/* Right lush satin loop */}
            <path
              d="M84 52 C114 54, 142 42, 138 22 C134 4, 104 8, 82 40 Z"
              fill="url(#bowLoopGrad)"
              stroke="#ffffff"
              strokeWidth="3"
              strokeLinejoin="round"
            />
            {/* Right inner crease shadow */}
            <path
              d="M90 47 C109 45, 125 37, 124 27 C122 21, 107 23, 88 43 Z"
              fill={palette.ribbonDark}
              opacity="0.32"
            />
            {/* Center satin knot with pearl highlight */}
            <rect
              x="64"
              y="34"
              width="28"
              height="26"
              rx="11"
              fill="url(#bowKnotGrad)"
              stroke="#ffffff"
              strokeWidth="3"
            />
            <ellipse cx="75" cy="42" rx="7" ry="3.5" fill="#ffffff" opacity="0.65" />
          </svg>
        </div>

        {/* 2) SCULPTED 3D PRESENT LID (pops upward & tilts playfully on Tap 2) */}
        <div
          className={`relative z-20 transition-all duration-500 ease-out ${
            lidPopped ? "animate-lid-hover" : "translate-y-2 rotate-0"
          }`}
        >
          <svg
            width="236"
            height="62"
            viewBox="0 0 236 62"
            className="overflow-visible drop-shadow-[0_10px_14px_rgba(120,25,75,0.28)]"
          >
            <defs>
              <linearGradient id="lidFaceGrad" x1="0" y1="0" x2="1" y2="1">
                <stop offset="0%" stopColor={palette.lidTop} />
                <stop offset="48%" stopColor={palette.lidMid} />
                <stop offset="100%" stopColor={palette.lidBottom} />
              </linearGradient>
              <linearGradient id="lidRibbonGrad" x1="0" y1="0" x2="1" y2="0">
                <stop offset="0%" stopColor={palette.ribbonDark} />
                <stop offset="32%" stopColor={palette.ribbonLight} />
                <stop offset="68%" stopColor={palette.ribbonMain} />
                <stop offset="100%" stopColor={palette.ribbonDark} />
              </linearGradient>
            </defs>

            {/* Outer lid body with crisp storybook cream/white stroke */}
            <rect
              x="4"
              y="6"
              width="228"
              height="48"
              rx="16"
              fill="url(#lidFaceGrad)"
              stroke="#ffffff"
              strokeWidth="4.5"
            />
            {/* Top glossy highlight rim */}
            <rect
              x="14"
              y="11"
              width="208"
              height="10"
              rx="5"
              fill="#ffffff"
              opacity="0.34"
            />
            {/* Bottom bevel shade */}
            <rect
              x="8"
              y="42"
              width="220"
              height="9"
              rx="4"
              fill={palette.sideShade}
              opacity="0.28"
            />
            {/* Center ribbon band across lid (fades cleanly on tap 1) */}
            <g
              className="transition-all duration-500"
              style={{
                opacity: ribbonUntied ? 0 : 1,
                transformOrigin: "118px 30px",
                transform: ribbonUntied ? "scaleX(0.2)" : "scaleX(1)",
              }}
            >
              <rect x="98" y="8" width="40" height="44" fill="url(#lidRibbonGrad)" />
              <line x1="98" y1="8" x2="98" y2="52" stroke="#ffffff" strokeWidth="2" opacity="0.8" />
              <line x1="138" y1="8" x2="138" y2="52" stroke="#ffffff" strokeWidth="2" opacity="0.8" />
            </g>
          </svg>
        </div>

        {/* 3) SCULPTED 3D PRESENT BOX BODY WITH STARRY WRAP, SHIMMER & GIFT TAG */}
        <div className="relative z-10 -mt-1.5">
          {/* Glowing open box interior mouth on Tap 2 */}
          {lidPopped && (
            <div
              aria-hidden="true"
              className="absolute -top-3 left-1/2 z-0 h-8 w-48 -translate-x-1/2 rounded-full bg-gradient-to-r from-amber-200 via-white to-amber-200 shadow-[0_0_28px_10px_rgba(253,224,71,0.9)]"
            />
          )}

          <div className="relative overflow-hidden rounded-b-[2rem] rounded-t-xl border-[4.5px] border-white shadow-[0_18px_36px_rgba(120,25,75,0.28)]">
            <svg width="204" height="162" viewBox="0 0 204 162" className="block">
              <defs>
                <linearGradient id="boxBodyGrad" x1="0" y1="0" x2="1" y2="1">
                  <stop offset="0%" stopColor={palette.bodyGradStart} />
                  <stop offset="52%" stopColor={palette.bodyGradMid} />
                  <stop offset="100%" stopColor={palette.bodyGradEnd} />
                </linearGradient>
                <linearGradient id="bodyRibbonV" x1="0" y1="0" x2="1" y2="0">
                  <stop offset="0%" stopColor={palette.ribbonDark} />
                  <stop offset="30%" stopColor={palette.ribbonLight} />
                  <stop offset="68%" stopColor={palette.ribbonMain} />
                  <stop offset="100%" stopColor={palette.ribbonDark} />
                </linearGradient>
                <linearGradient id="bodyRibbonH" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={palette.ribbonLight} />
                  <stop offset="50%" stopColor={palette.ribbonMain} />
                  <stop offset="100%" stopColor={palette.ribbonDark} />
                </linearGradient>
                <pattern
                  id="giftWrapStars"
                  width="36"
                  height="36"
                  patternUnits="userSpaceOnUse"
                >
                  <circle cx="9" cy="10" r="3" fill={palette.dotColor} />
                  <circle cx="27" cy="28" r="2.6" fill={palette.dotColor} />
                  <path
                    d="M27 6 l1.4 3.4 3.6.5-2.6 2.3.7 3.5-3.1-1.8-3.1 1.8.7-3.5-2.6-2.3 3.6-.5z"
                    fill={palette.dotColor}
                  />
                  <path
                    d="M9 24 l1 2.4 2.5.4-1.8 1.6.5 2.4-2.2-1.2-2.2 1.2.5-2.4-1.8-1.6 2.5-.4z"
                    fill={palette.dotColor}
                    opacity="0.8"
                  />
                </pattern>
              </defs>

              {/* Base wrap */}
              <rect x="0" y="0" width="204" height="162" fill="url(#boxBodyGrad)" />
              {/* Starry polka-dot foil pattern */}
              <rect x="0" y="0" width="204" height="162" fill="url(#giftWrapStars)" />
              {/* Left sunlit highlight edge & right 3D shadow edge */}
              <rect x="0" y="0" width="16" height="162" fill="#ffffff" opacity="0.22" />
              <rect x="182" y="0" width="22" height="162" fill={palette.sideShade} opacity="0.26" />
              {/* Top shadow cast by lid (fades away when lid pops open) */}
              <rect
                x="0"
                y="0"
                width="204"
                height="14"
                fill="#4a044e"
                opacity={lidPopped ? 0.04 : 0.24}
                className="transition-opacity duration-500"
              />

              {/* Horizontal & Vertical Satin Ribbons (untie smoothly on Tap 1) */}
              <g
                className="transition-all duration-500 ease-out"
                style={{
                  opacity: ribbonUntied ? 0 : 1,
                  transformOrigin: "102px 81px",
                  transform: ribbonUntied ? "scale(1.16, 0.15)" : "scale(1, 1)",
                }}
              >
                <rect x="0" y="66" width="204" height="28" fill="url(#bodyRibbonH)" />
                <line x1="0" y1="66" x2="204" y2="66" stroke="#ffffff" strokeWidth="1.8" opacity="0.75" />
                <line x1="0" y1="94" x2="204" y2="94" stroke="#ffffff" strokeWidth="1.8" opacity="0.75" />
              </g>

              <g
                className="transition-all duration-500 ease-out"
                style={{
                  opacity: ribbonUntied ? 0 : 1,
                  transformOrigin: "102px 81px",
                  transform: ribbonUntied ? "scale(0.15, 1.12)" : "scale(1, 1)",
                }}
              >
                <rect x="84" y="0" width="36" height="162" fill="url(#bodyRibbonV)" />
                <line x1="84" y1="0" x2="84" y2="162" stroke="#ffffff" strokeWidth="1.8" opacity="0.8" />
                <line x1="120" y1="0" x2="120" y2="162" stroke="#ffffff" strokeWidth="1.8" opacity="0.8" />
              </g>
            </svg>

            {/* Glossy diagonal foil sheen sweep */}
            <div
              aria-hidden="true"
              className="animate-shimmer-sweep pointer-events-none absolute inset-y-0 left-0 w-16 bg-gradient-to-r from-transparent via-white/45 to-transparent"
            />

            {/* Charming Storybook Gift Tag ("For <child>") pinned to the ribbon; falls away on Tap 1 */}
            <div
              aria-hidden="true"
              className={`pointer-events-none absolute right-3 top-3 z-20 flex items-center gap-1 rounded-xl border-2 border-amber-300 bg-[#fffaf0] px-2.5 py-1 text-xs font-bold text-[#6d2859] shadow-md transition-all duration-500 ${
                ribbonUntied
                  ? "translate-x-10 -translate-y-8 rotate-24 opacity-0"
                  : "rotate-6 opacity-100"
              }`}
            >
              <Sparkles className="h-3.5 w-3.5 text-amber-500" />
              <span>For {childName}</span>
            </div>

            {/* Radiant Heart/Star Core Glow inside box on Tap 2 */}
            {lidPopped && (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute inset-0 flex items-center justify-center bg-gradient-to-t from-transparent via-amber-200/30 to-yellow-100/75"
              >
                <Sparkles className="h-16 w-16 animate-pulse text-white drop-shadow-[0_0_16px_rgba(255,255,255,1)]" />
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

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
  const [confettiKey, setConfettiKey] = useState(1);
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

  const miniBurstConfetti = useMemo(() => buildConfetti(18, 0.72), []);
  const popConfetti = useMemo(() => buildConfetti(32, 0.95), []);
  const grandConfetti = useMemo(() => buildConfetti(54, 1.32), []);

  useEffect(() => {
    void player.playUrl("/api/media/audio/prompts/present_yay.mp3");
    if (isEffortCelebration) {
      soundFx.playConfettiPop();
    }
    return () => {
      player.stop();
    };
  }, [isEffortCelebration]);

  const startRewardVideo = (_restart = false) => {
    player.stop();
    rewardVideoRef.current?.pause();
    setNeedsVideoPlay(false);
    setVideoModalOpen(true);
  };

  useEffect(() => {
    if (!rewardVideo || isEffortCelebration || tapCount < 3) return;
    player.stop();
    setVideoModalOpen(true);
  }, [rewardVideo, isEffortCelebration, tapCount]);

  const renderAmbientBackground = () => (
    <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
      {/* Soft radial sunlit wash */}
      <div
        className="absolute inset-0"
        style={{
          background:
            "radial-gradient(circle at 50% 44%, rgba(255,253,240,0.85) 0%, rgba(255,228,242,0.55) 45%, rgba(217,245,255,0.5) 100%)",
        }}
      />
      {/* Gentle drifting fairy sparkles */}
      {AMBIENT_SPARKLES.map((s) => (
        <svg
          key={s.id}
          viewBox="0 0 24 24"
          width={s.size}
          height={s.size}
          style={
            {
              left: `${s.leftPct}%`,
              top: `${s.topPct}%`,
              color: s.color,
              "--fdelay": `${s.delayS}s`,
              "--fdur": `${s.durS}s`,
            } as React.CSSProperties
          }
          className="animate-fairy-float absolute drop-shadow-sm"
          fill="currentColor"
        >
          <path d="M12 1l2.4 8.6L23 12l-8.6 2.4L12 23l-2.4-8.6L1 12l8.6-2.4L12 1z" />
        </svg>
      ))}
    </div>
  );

  const renderRewardVideoCard = () => {
    if (!rewardVideo || !rewardVideo.video_url) return null;
    return (
      <div
        data-testid="lesson-reward-video-card"
        className="animate-reward-pop flex w-full max-w-md flex-col gap-2.5 rounded-[2rem] border-4 border-purple-300 bg-white/95 p-3.5 text-center shadow-[0_20px_50px_rgba(126,34,206,0.2)]"
      >
        <div className="flex items-center justify-between gap-2 px-1">
          <span className="inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-gradient-to-r from-purple-500 via-fuchsia-500 to-pink-500 px-3 py-1 text-xs font-bold text-white shadow-sm">
            <Film className="h-3.5 w-3.5 shrink-0" />
            <span>Celebration Movie!</span>
          </span>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => startRewardVideo(true)}
              aria-label="Replay celebration movie"
              className="tactile-btn flex h-8 items-center gap-1 whitespace-nowrap rounded-full bg-purple-100 px-2.5 text-xs font-bold text-purple-800"
            >
              <RotateCcw className="h-3.5 w-3.5 shrink-0" />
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
              className="tactile-btn flex h-8 items-center gap-1 whitespace-nowrap rounded-full bg-amber-100 px-2.5 text-xs font-bold text-amber-900"
            >
              <Maximize2 className="h-3.5 w-3.5 shrink-0" />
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
            {rewardVideo.is_replay
              ? "A favorite from your Theater Gallery!"
              : "Saved to your Theater Gallery!"}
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
    setConfettiKey((k) => k + 1);

    if (next === 1) {
      soundFx.playRibbonWiggle();
    } else if (next === 2) {
      soundFx.playLidPop();
    } else if (next === 3) {
      soundFx.playConfettiPop();
      setDancing(reward.dance_style || "rainbow_twirl");
      window.setTimeout(() => {
        setDancing(null);
      }, 3200);
    }
  };

  const triggerEncoreDance = () => {
    soundFx.playConfettiPop();
    setConfettiKey((k) => k + 1);
    setDancing(reward.dance_style || "rainbow_twirl");
    window.setTimeout(() => {
      setDancing(null);
    }, 3000);
  };

  if (isEffortCelebration) {
    const scratch = polledScratch;
    const gemsEarned = completion.solo_stars_earned ?? 1;
    const totalGems = completion.total_solo_stars;
    const message =
      completion.mastery_message || "Spot saved — advances when mastered!";

    return (
      <div className="safe-area-shell relative flex h-full w-full flex-col items-center justify-between overflow-y-auto scroll-contain bg-gradient-to-br from-[#ffe4f2] via-[#fff5d6] to-[#d9f5ff] p-4 sm:p-6">
        {renderAmbientBackground()}

        {/* Rainbow Gem Effort Banner */}
        <div className="relative z-10 flex flex-wrap items-center justify-center gap-3 rounded-full border-4 border-white bg-white/95 px-6 py-2.5 shadow-lg">
          <Gem className="h-7 w-7 text-fuchsia-500" />
          <span className="text-xl font-bold text-[#2a2138]">
            +{gemsEarned} Rainbow Gem!
            {totalGems !== undefined ? ` (${totalGems} Total)` : ""}
          </span>
        </div>

        {/* Center Stage: Dancing Companion + Instant Scratch-Reveal Surprise Picture */}
        <div className="relative z-10 my-2 flex w-full max-w-5xl flex-1 flex-col items-center justify-center gap-6 md:flex-row md:gap-8">
          <ConfettiBurst pieces={grandConfetti} burstKey={confettiKey} />

          <div className="flex flex-col items-center gap-3">
            <CompanionAvatar
              avatarId={profile.avatar_id}
              equippedProps={profile.equipped_props}
              danceStyle={dancing}
              size="xl"
              onClick={triggerEncoreDance}
              speechText={`Amazing effort, ${profile.name}!`}
            />

            <div className="inline-flex items-center gap-2 rounded-full border-2 border-sky-200 bg-white/95 px-4 py-1.5 text-sm font-bold text-sky-900 shadow-sm">
              <BookmarkCheck className="h-4 w-4 text-sky-500" />
              <span>{message}</span>
            </div>
          </div>

          <div className="animate-reward-pop flex w-full max-w-md flex-col items-center gap-3 rounded-[2rem] border-4 border-amber-300 bg-white/95 p-4 text-center shadow-[0_20px_50px_rgba(217,119,6,0.18)]">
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

        <div className="relative z-10 flex min-h-[68px] items-center justify-center gap-4">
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
            doneLabel="Close"
            onDone={() => setVideoModalOpen(false)}
            onClose={() => setVideoModalOpen(false)}
          />
        )}
      </div>
    );
  }

  const isSticker = reward.reward_type === "sticker";
  const isProp = reward.reward_type === "prop";
  const isGoldenBook =
    reward.reward_type === "trophy" ||
    reward.reward_type === "book_trophy" ||
    reward.reward_type === "golden_book";

  const rewardCategoryLabel = isGoldenBook
    ? "Golden Book Trophy!"
    : isSticker
      ? "New Castle Sticker!"
      : isProp
        ? "New Dress-Up Prop!"
        : "Celebration Surprise!";

  const tapPromptLabel =
    tapCount === 0
      ? "Tap to Untie the Bow!"
      : tapCount === 1
        ? "Tap to Pop the Lid!"
        : "One More Tap for Magic!";

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col items-center justify-between overflow-y-auto overflow-x-hidden scroll-contain bg-gradient-to-br from-[#ffe2f1] via-[#fff3d1] to-[#d5f3ff] p-4 sm:p-6">
      {renderAmbientBackground()}

      {/* Top Stars Earned Banner */}
      <div className="relative z-10 flex items-center gap-3 rounded-full border-4 border-white bg-white/95 px-6 py-2.5 shadow-[0_10px_28px_rgba(120,53,15,0.14)]">
        <Star className="h-7 w-7 fill-amber-400 text-amber-500 drop-shadow-sm" />
        <span className="text-xl font-bold text-[#2a2138]">
          +{completion.stars_earned} Star! ({completion.total_stars} Total)
        </span>
      </div>

      {/* Center Stage: Companion + Magical 3-Tap Storybook Present */}
      <div className="relative z-10 my-2 flex w-full max-w-6xl flex-1 flex-col items-center justify-center gap-5 sm:flex-row sm:gap-10">
        <CompanionAvatar
          avatarId={profile.avatar_id}
          equippedProps={profile.equipped_props}
          danceStyle={dancing}
          size="xl"
          onClick={tapCount >= 3 ? triggerEncoreDance : undefined}
          speechText={
            tapCount === 0
              ? `Tap your present, ${profile.name}!`
              : tapCount === 1
                ? "Ribbon untied! Tap again!"
                : tapCount === 2
                  ? "Whoa, magic! One last tap!"
                  : `Yay! ${reward.name}!`
          }
        />

        {tapCount < 3 ? (
          <div className="relative flex flex-col items-center">
            {/* Tap 1 mini sparkle burst & Tap 2 full lid-pop burst */}
            {tapCount === 1 && (
              <ConfettiBurst pieces={miniBurstConfetti} burstKey={confettiKey} />
            )}
            {tapCount === 2 && (
              <ConfettiBurst pieces={popConfetti} burstKey={confettiKey} />
            )}

            <button
              key={wiggleKey}
              type="button"
              data-tap-count={tapCount}
              onClick={handleTapPresent}
              aria-label={`Open present (tap ${tapCount + 1} of 3)`}
              className={`tactile-btn kid-target relative flex cursor-pointer flex-col items-center justify-center rounded-[3rem] p-2 focus:outline-none focus-visible:ring-4 focus-visible:ring-amber-400 ${
                tapCount === 1
                  ? "animate-present-wiggle"
                  : tapCount === 2
                    ? "animate-present-pop-bounce"
                    : ""
              }`}
            >
              <StorybookGiftBox
                tapCount={tapCount}
                isGolden={isGoldenBook}
                childName={profile.name}
              />
            </button>

            {/* 3-Star Progress Meter + Friendly Action Pill */}
            <div className="mt-1 flex flex-col items-center gap-2">
              <div
                aria-hidden="true"
                className="flex items-center gap-2.5 rounded-full border-2 border-white/90 bg-white/85 px-4 py-1.5 shadow-sm backdrop-blur-sm"
              >
                {[1, 2, 3].map((step) => {
                  const lit = tapCount >= step;
                  return (
                    <span
                      key={step}
                      className={`inline-flex h-6 w-6 items-center justify-center rounded-full transition-all duration-300 ${
                        lit
                          ? "scale-110 bg-gradient-to-br from-amber-300 to-amber-500 text-white shadow"
                          : "bg-pink-100 text-pink-300"
                      }`}
                    >
                      <Star className={`h-3.5 w-3.5 ${lit ? "fill-white" : ""}`} />
                    </span>
                  );
                })}
              </div>
              <p className="rounded-full border-2 border-white bg-gradient-to-r from-pink-500 via-rose-500 to-amber-400 px-6 py-2 text-lg font-bold text-white shadow-lg">
                {tapPromptLabel}
              </p>
            </div>
          </div>
        ) : (
          /* Tap 3: Grand Storybook Reveal Pedestal + Celebration Movie! */
          <div className="relative flex w-full max-w-4xl flex-col items-center justify-center gap-5 lg:flex-row">
            {/* Expanding Golden Magic Shockwave Ring */}
            <div
              aria-hidden="true"
              className="animate-present-shockwave pointer-events-none absolute left-1/2 top-1/2 z-10 h-60 w-60 -translate-x-1/2 -translate-y-1/2 rounded-full border-[6px] border-amber-300/90"
            />

            {/* Grand Multi-Shape Confetti Shower */}
            <ConfettiBurst pieces={grandConfetti} burstKey={confettiKey} />

            {/* Illuminated Reward Pedestal Card */}
            <div className="animate-reward-pop relative flex w-full max-w-sm flex-col items-center gap-3 overflow-hidden rounded-[2.5rem] border-4 border-amber-300 bg-white/95 px-7 py-6 text-center shadow-[0_24px_60px_rgba(217,119,6,0.24)]">
              {/* Spinning sunlit halo behind artwork */}
              <div
                aria-hidden="true"
                className="pointer-events-none absolute -top-10 left-1/2 h-64 w-64 -translate-x-1/2 opacity-75"
              >
                <div
                  className="animate-sunburst-spin h-full w-full rounded-full"
                  style={{
                    background:
                      "repeating-conic-gradient(from 0deg, rgba(253,224,71,0.42) 0deg 15deg, transparent 15deg 30deg)",
                    maskImage: "radial-gradient(circle, black 25%, transparent 72%)",
                    WebkitMaskImage: "radial-gradient(circle, black 25%, transparent 72%)",
                  }}
                />
              </div>

              {/* Category ribbon pill */}
              <span className="relative z-10 inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-amber-400 via-pink-500 to-purple-500 px-4 py-1 text-xs font-bold tracking-wide text-white shadow">
                <Crown className="h-3.5 w-3.5" />
                <span>{rewardCategoryLabel}</span>
              </span>

              {/* Floating Artwork Pedestal */}
              <div className="relative z-10 my-1 flex h-44 w-44 items-center justify-center">
                <div
                  aria-hidden="true"
                  className="absolute inset-2 rounded-full bg-gradient-to-br from-amber-100 via-pink-100 to-purple-100 shadow-inner"
                />
                {reward.image_url ? (
                  <img
                    src={reward.image_url}
                    alt={reward.name}
                    className="relative z-10 h-40 w-40 object-contain drop-shadow-[0_12px_20px_rgba(120,53,15,0.22)]"
                  />
                ) : (
                  <div className="relative z-10 flex h-36 w-36 items-center justify-center rounded-full bg-gradient-to-br from-amber-300 via-yellow-400 to-orange-400 text-white shadow-xl">
                    {isGoldenBook ? (
                      <Trophy className="h-20 w-20" />
                    ) : (
                      <Sparkles className="h-20 w-20" />
                    )}
                  </div>
                )}
              </div>

              <h2 className="relative z-10 text-2xl font-bold text-[#2a2138] sm:text-3xl">
                {reward.name}
              </h2>

              {completion.mastered &&
                (completion.next_node_id === null || completion.node_id === "u4_show") && (
                  <p
                    data-testid="chapter-complete-banner"
                    className="relative z-10 rounded-2xl border-2 border-amber-200 bg-amber-50/95 px-4 py-2 text-sm font-bold text-amber-900 shadow-sm"
                  >
                    {completion.mastery_message ||
                      (completion.node_id === "u4_show"
                        ? "Chapter 1 Complete! Land 2 is unlocked!"
                        : "Chapter 2 Complete! You mastered every magical realm!")}
                  </p>
                )}

              {/* Soft shimmer highlight sweep */}
              <div
                aria-hidden="true"
                className="animate-shimmer-sweep pointer-events-none absolute inset-y-0 left-0 w-20 bg-gradient-to-r from-transparent via-amber-100/50 to-transparent"
              />
            </div>

            {renderRewardVideoCard()}
          </div>
        )}
      </div>

      {/* Bottom Action Buttons (Shown after Tap 3) */}
      <div className="relative z-10 flex min-h-[68px] items-center justify-center gap-4">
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
          doneLabel="Close"
          onDone={() => setVideoModalOpen(false)}
          onClose={() => setVideoModalOpen(false)}
        />
      )}
    </div>
  );
};

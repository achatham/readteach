import React from "react";
import type { DigraphCueStyle } from "../phonics/graphemeConfig";

export interface MagicEArcProps {
  x1: number;
  x2: number;
  width: number;
  active?: boolean;
  heightClassName?: string;
}

/**
 * Unified curved dotted Magic-e SVG arc connecting silent 'e' back to its long vowel.
 * Shared across PhonicsWord (books, sentences, doors, previews) and Switch-It Elkonin boxes.
 */
export const MagicEArc: React.FC<MagicEArcProps> = ({
  x1,
  x2,
  width,
  active = false,
  heightClassName = "h-[0.44em]",
}) => {
  const midX = (x1 + x2) / 2;
  const pathD = `M ${x2} 22 Q ${midX} 2 ${x1} 17`;
  const strokeColor = active ? "#ec4899" : "#f43f5e";

  return (
    <svg
      data-magic-arc="true"
      viewBox={`0 0 ${width} 24`}
      preserveAspectRatio="none"
      style={{ width: `${width}px` }}
      className={`pointer-events-none absolute top-0 left-0 ${heightClassName} overflow-visible`}
      aria-hidden="true"
    >
      <path
        d={pathD}
        fill="none"
        stroke={strokeColor}
        strokeWidth={active ? "3.6" : "2.6"}
        strokeLinecap="round"
        strokeDasharray="4 4"
        className="transition-all duration-150"
      />
      <circle
        cx={x1}
        cy={17}
        r={active ? "4.2" : "3"}
        fill={strokeColor}
      />
    </svg>
  );
};

export interface DigraphCueMarkProps {
  style: DigraphCueStyle;
}

/**
 * Unified digraph visual cue positioned out-of-flow underneath a digraph grapheme so
 * text baselines stay locked across words, Elkonin boxes, and vowel frames.
 */
export const DigraphCueMark: React.FC<DigraphCueMarkProps> = ({ style }) => {
  if (style === "none") return null;

  if (style === "tie_bar") {
    return (
      <svg
        data-digraph-cue="tie_bar"
        viewBox="0 0 40 8"
        preserveAspectRatio="none"
        className="pointer-events-none absolute -bottom-[0.12em] left-0.5 right-0.5 h-[0.15em] w-[calc(100%-4px)]"
        aria-hidden="true"
      >
        <path
          d="M 2 2 Q 20 8 38 2"
          fill="none"
          stroke="#0d9488"
          strokeWidth="3.5"
          strokeLinecap="round"
        />
      </svg>
    );
  }

  return (
    <span
      data-digraph-cue="underline"
      aria-hidden="true"
      className="pointer-events-none absolute -bottom-[0.08em] left-0.5 right-0.5 h-[0.08em] min-h-[3px] rounded-full bg-teal-400"
    />
  );
};

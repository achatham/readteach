import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { player } from "../audio/player";
import { telemetry } from "../telemetry/events";
import type { PhonicsWordData, WordSegment } from "../types";

export interface PhonicsTelemetryContext {
  childId: string;
  sessionId: string;
  mode: string;
  nodeId?: string;
  screen?: string;
}

export interface PhonicsWordProps {
  wordData: PhonicsWordData;
  scaffoldOverride?: number;
  hintRevealed?: boolean;
  autoHintOnS1?: boolean;
  prominentSilentE?: boolean;
  alwaysShowMacron?: boolean;
  size?: "sm" | "md" | "lg" | "xl";
  interactive?: boolean;
  disableWordTap?: boolean;
  highlightChangedIndex?: boolean;
  activeSegmentIdx?: number | null;
  onWordTap?: (word: PhonicsWordData) => void;
  onPhonemeTap?: (segment: WordSegment, word: PhonicsWordData) => void;
  telemetryContext?: PhonicsTelemetryContext;
  fontSizePx?: number;
  className?: string;
}

const DIGRAPHS = ["sh", "ch", "th", "ck", "ll", "ss", "ff", "wh", "ng"];
const MAGIC_E_MACRONS: Record<string, { gid: string; lower: string; upper: string }> = {
  a: { gid: "a_e", lower: "ā", upper: "Ā" },
  i: { gid: "i_e", lower: "ī", upper: "Ī" },
  o: { gid: "o_e", lower: "ō", upper: "Ō" },
  u: { gid: "u_e", lower: "ū", upper: "Ū" },
};
const NON_MAGIC_E_WORDS = new Set([
  "have", "are", "come", "some", "done", "gone", "love", "give", "live",
  "none", "one", "there", "where", "were", "here", "more", "sure", "blue", "true",
]);
const VOWELS = new Set(["a", "e", "i", "o", "u"]);
const SIGHT_WORDS = new Set([
  "a",
  "the",
  "to",
  "of",
  "is",
  "i",
  "he",
  "she",
  "we",
  "me",
  "be",
  "my",
  "by",
  "no",
  "go",
  "so",
  "do",
  "you",
  "for",
  "are",
  "was",
  "have",
  "has",
  "said",
]);

/**
 * Fallback client segmenter used only when a token arrives without pre-segmented data.
 */
export function buildFallbackPhonicsWord(word: string, scaffoldLevel = 3): PhonicsWordData {
  const cleanMatch = word.match(/^([^a-zA-Z]*)([a-zA-Z]+)([^a-zA-Z]*)$/);
  if (!cleanMatch) {
    return {
      word,
      scaffold_level: scaffoldLevel,
      audio_url: null,
      segments: [
        {
          text: word,
          grapheme_id: word,
          kind: "punctuation",
          audio_url: null,
        },
      ],
    };
  }

  const [, leadPunct, core, trailPunct] = cleanMatch;
  const lower = core.toLowerCase();
  const segments: WordSegment[] = [];

  if (leadPunct) {
    segments.push({
      text: leadPunct,
      grapheme_id: leadPunct,
      kind: "punctuation",
      audio_url: null,
    });
  }

  if (SIGHT_WORDS.has(lower)) {
    const wordAudioUrl = `/api/media/audio/words/${lower}.mp3`;
    segments.push({
      text: core,
      grapheme_id: lower,
      kind: "sight",
      audio_url: wordAudioUrl,
    });
    if (trailPunct) {
      segments.push({
        text: trailPunct,
        grapheme_id: trailPunct,
        kind: "punctuation",
        audio_url: null,
      });
    }
    return {
      word,
      scaffold_level: scaffoldLevel,
      audio_url: wordAudioUrl,
      is_sight_word: true,
      segments,
    };
  }

  // Detect simple CVCe magic-e pattern ending in a_e/i_e/o_e/u_e (e.g. cake, kite, rose, cube)
  const magicEMatch = !NON_MAGIC_E_WORDS.has(lower)
    ? lower.match(/^(.*)([aiou])([^aeiou])e$/)
    : null;
  if (magicEMatch && lower.length >= 4 && !lower.endsWith("ee")) {
    const vowelLower = magicEMatch[2];
    const magicInfo = MAGIC_E_MACRONS[vowelLower];
    const prefix = core.slice(0, core.length - 3);
    const vowelChar = core[core.length - 3];
    const midChar = core[core.length - 2];
    const endChar = core[core.length - 1];

    let i = 0;
    while (i < prefix.length) {
      const two = prefix.slice(i, i + 2).toLowerCase();
      if (DIGRAPHS.includes(two)) {
        segments.push({
          text: prefix.slice(i, i + 2),
          grapheme_id: two,
          kind: "digraph",
          audio_url: `/api/media/audio/phonemes/${two}.mp3`,
        });
        i += 2;
      } else {
        const ch = prefix[i];
        const low = ch.toLowerCase();
        segments.push({
          text: ch,
          grapheme_id: low,
          kind: VOWELS.has(low) ? "short_vowel" : "consonant",
          audio_url: `/api/media/audio/phonemes/${low}.mp3`,
        });
        i += 1;
      }
    }

    segments.push({
      text: vowelChar,
      grapheme_id: magicInfo.gid,
      kind: "long_vowel_target",
      macron: vowelChar === vowelChar.toUpperCase() ? magicInfo.upper : magicInfo.lower,
      link_group: 1,
      audio_url: `/api/media/audio/phonemes/${magicInfo.gid}.mp3`,
    });
    segments.push({
      text: midChar,
      grapheme_id: midChar.toLowerCase(),
      kind: "consonant",
      audio_url: `/api/media/audio/phonemes/${midChar.toLowerCase()}.mp3`,
    });
    segments.push({
      text: endChar,
      grapheme_id: magicInfo.gid,
      kind: "silent_e",
      link_group: 1,
      audio_url: null,
    });
  } else {
    let i = 0;
    while (i < core.length) {
      const two = core.slice(i, i + 2).toLowerCase();
      if (DIGRAPHS.includes(two)) {
        segments.push({
          text: core.slice(i, i + 2),
          grapheme_id: two,
          kind: "digraph",
          audio_url: `/api/media/audio/phonemes/${two}.mp3`,
        });
        i += 2;
      } else {
        const ch = core[i];
        const low = ch.toLowerCase();
        segments.push({
          text: ch,
          grapheme_id: low,
          kind: VOWELS.has(low) ? "short_vowel" : "consonant",
          audio_url: `/api/media/audio/phonemes/${low}.mp3`,
        });
        i += 1;
      }
    }
  }

  if (trailPunct) {
    segments.push({
      text: trailPunct,
      grapheme_id: trailPunct,
      kind: "punctuation",
      audio_url: null,
    });
  }

  return {
    word,
    scaffold_level: scaffoldLevel,
    audio_url: `/api/media/audio/words/${lower}.mp3`,
    segments,
  };
}

interface ArcGeometry {
  key: string;
  x1: number;
  x2: number;
  width: number;
  vowelIdx: number;
  silentIdx: number;
}

const SIZE_CLASSES: Record<NonNullable<PhonicsWordProps["size"]>, string> = {
  sm: "text-2xl sm:text-3xl",
  md: "text-3xl sm:text-4xl",
  lg: "text-3xl md:text-4xl lg:text-5xl",
  xl: "text-5xl sm:text-6xl",
};

export const PhonicsWord: React.FC<PhonicsWordProps> = ({
  wordData,
  scaffoldOverride,
  hintRevealed = false,
  autoHintOnS1 = false,
  prominentSilentE = false,
  alwaysShowMacron = false,
  size = "lg",
  interactive = true,
  disableWordTap = false,
  activeSegmentIdx = null,
  onWordTap,
  onPhonemeTap,
  telemetryContext,
  fontSizePx,
  className = "",
}) => {
  const [timedHint, setTimedHint] = useState(false);
  const [activeDotIdx, setActiveDotIdx] = useState<number | null>(null);
  const [arcs, setArcs] = useState<ArcGeometry[]>([]);

  const containerRef = useRef<HTMLSpanElement | null>(null);
  const segmentRefs = useRef<(HTMLSpanElement | null)[]>([]);

  const normalizedWord = useMemo(() => {
    if (wordData.segments && wordData.segments.length > 0) return wordData;
    return buildFallbackPhonicsWord(wordData.word, wordData.scaffold_level ?? 3);
  }, [wordData]);

  const baseScaffold = scaffoldOverride ?? normalizedWord.scaffold_level ?? 3;

  useEffect(() => {
    setTimedHint(false);
    if (baseScaffold === 1 && autoHintOnS1 && !hintRevealed) {
      const timer = window.setTimeout(() => {
        setTimedHint(true);
      }, 6000);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [baseScaffold, autoHintOnS1, hintRevealed, normalizedWord.word]);

  const showS1Hint = baseScaffold === 1 && (hintRevealed || timedHint);
  const effectiveScaffold = showS1Hint
    ? 3
    : Math.max(0, Math.min(3, baseScaffold));

  const hasMagicE = useMemo(
    () =>
      normalizedWord.segments.some((s) => s.kind === "long_vowel_target") &&
      normalizedWord.segments.some((s) => s.kind === "silent_e"),
    [normalizedWord.segments]
  );

  // Measure exact horizontal anchor coordinates for the Magic-e curved dotted SVG arc at S3
  useLayoutEffect(() => {
    if (effectiveScaffold !== 3 || !hasMagicE) {
      setArcs([]);
      return;
    }

    const computeArcs = () => {
      const container = containerRef.current;
      if (!container) return;
      const groups = new Map<number, { vowelIdx?: number; silentIdx?: number }>();
      normalizedWord.segments.forEach((seg, idx) => {
        if (seg.kind === "long_vowel_target" || seg.kind === "silent_e") {
          const gid = seg.link_group ?? 1;
          const entry = groups.get(gid) ?? {};
          if (seg.kind === "long_vowel_target") entry.vowelIdx = idx;
          if (seg.kind === "silent_e") entry.silentIdx = idx;
          groups.set(gid, entry);
        }
      });

      const computed: ArcGeometry[] = [];
      groups.forEach((pair, gid) => {
        if (pair.vowelIdx === undefined || pair.silentIdx === undefined) return;
        const vEl = segmentRefs.current[pair.vowelIdx];
        const sEl = segmentRefs.current[pair.silentIdx];
        if (!vEl || !sEl) return;

        const x1 = vEl.offsetLeft + vEl.offsetWidth * 0.5;
        const x2 = sEl.offsetLeft + sEl.offsetWidth * 0.5;
        computed.push({
          key: `arc-${gid}-${pair.vowelIdx}-${pair.silentIdx}`,
          x1,
          x2,
          width: Math.max(container.offsetWidth, x2 + 8),
          vowelIdx: pair.vowelIdx,
          silentIdx: pair.silentIdx,
        });
      });
      setArcs(computed);
    };

    computeArcs();
    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined" && containerRef.current) {
      observer = new ResizeObserver(computeArcs);
      observer.observe(containerRef.current);
    }
    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready.then(computeArcs).catch(() => undefined);
    }
    return () => {
      observer?.disconnect();
    };
  }, [effectiveScaffold, hasMagicE, normalizedWord.segments, prominentSilentE]);

  const handleWordClick = () => {
    if (!interactive || disableWordTap) return;
    if (normalizedWord.audio_url) {
      void player.playUrl(normalizedWord.audio_url);
    }
    if (telemetryContext) {
      telemetry.track(telemetryContext.childId, {
        session_id: telemetryContext.sessionId,
        mode: telemetryContext.mode,
        node_id: telemetryContext.nodeId,
        screen: telemetryContext.screen,
        event_type: "word_tap",
        target_id: normalizedWord.word,
        payload: {
          is_sight_word: Boolean(normalizedWord.is_sight_word),
          scaffold_level: effectiveScaffold,
        },
      });
    }
    onWordTap?.(normalizedWord);
  };

  const handleDotTap = (
    e: React.MouseEvent | React.PointerEvent,
    seg: WordSegment,
    idx: number
  ) => {
    e.stopPropagation();
    if (!interactive) return;
    setActiveDotIdx(idx);
    window.setTimeout(() => {
      setActiveDotIdx((prev) => (prev === idx ? null : prev));
    }, 360);
    if (seg.audio_url) {
      void player.playUrl(seg.audio_url);
    }
    if (telemetryContext) {
      telemetry.track(telemetryContext.childId, {
        session_id: telemetryContext.sessionId,
        mode: telemetryContext.mode,
        node_id: telemetryContext.nodeId,
        screen: telemetryContext.screen,
        event_type: "phoneme_tap",
        target_id: seg.grapheme_id,
        payload: {
          word: normalizedWord.word,
          kind: seg.kind,
          index: idx,
        },
      });
    }
    onPhonemeTap?.(seg, normalizedWord);
  };

  const hasSightWord =
    Boolean(normalizedWord.is_sight_word) ||
    normalizedWord.segments.some((s) => s.kind === "sight");

  return (
    <span
      data-word={normalizedWord.word}
      data-scaffold={effectiveScaffold}
      data-sight={hasSightWord ? "true" : undefined}
      style={fontSizePx ? { fontSize: `${fontSizePx}px` } : undefined}
      onClick={interactive && !disableWordTap ? handleWordClick : undefined}
      role={interactive && !disableWordTap ? "button" : undefined}
      tabIndex={interactive && !disableWordTap ? 0 : undefined}
      onKeyDown={
        interactive && !disableWordTap
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                handleWordClick();
              }
            }
          : undefined
      }
      className={`inline-flex items-baseline font-bold tracking-wide leading-none ${
        SIZE_CLASSES[size]
      } ${interactive && !disableWordTap ? "tappable cursor-pointer rounded-2xl px-1.5 transition-transform active:scale-95" : ""} ${
        showS1Hint ? "animate-hint-glow" : ""
      } ${className}`}
    >
      <span
        ref={containerRef}
        className={`relative isolate inline-flex items-baseline ${
          effectiveScaffold === 3 && hasMagicE ? "pt-[0.44em]" : "pt-[0.12em]"
        } ${
          hasSightWord
            ? "pb-[0.58em]"
            : effectiveScaffold === 3
              ? "pb-[0.52em]"
              : "pb-[0.18em]"
        }`}
      >
        {/* Proportional em-scaled Magic-e curved dotted SVG arc in reserved top 0.44em band */}
        {effectiveScaffold === 3 &&
          arcs.map((arc) => {
            const midX = (arc.x1 + arc.x2) / 2;
            const pathD = `M ${arc.x2} 22 Q ${midX} 2 ${arc.x1} 17`;
            const arcActive =
              activeSegmentIdx === arc.vowelIdx || activeSegmentIdx === arc.silentIdx;
            return (
              <svg
                key={arc.key}
                viewBox={`0 0 ${arc.width} 24`}
                preserveAspectRatio="none"
                style={{ width: `${arc.width}px` }}
                className="pointer-events-none absolute top-0 left-0 h-[0.44em] overflow-visible"
                aria-hidden="true"
              >
                <path
                  d={pathD}
                  fill="none"
                  stroke={arcActive ? "#ec4899" : "#f43f5e"}
                  strokeWidth={arcActive ? "3.6" : "2.6"}
                  strokeLinecap="round"
                  strokeDasharray="4 4"
                />
                <circle
                  cx={arc.x1}
                  cy={17}
                  r={arcActive ? "4.2" : "3"}
                  fill={arcActive ? "#ec4899" : "#f43f5e"}
                />
              </svg>
            );
          })}

        {normalizedWord.segments.map((seg, idx) => {
          const isTargetPattern =
            seg.kind === "digraph" ||
            seg.kind === "long_vowel_target" ||
            seg.kind === "silent_e";
          const isNonPhonemic =
            seg.kind === "punctuation" ||
            seg.kind === "sight" ||
            Boolean(normalizedWord.is_sight_word);
          const isTrackableUnit = seg.kind !== "punctuation";
          const isActiveSeg = isTrackableUnit && activeSegmentIdx === idx;

          let displayChar = seg.text;
          if (
            (effectiveScaffold === 3 || alwaysShowMacron) &&
            seg.kind === "long_vowel_target"
          ) {
            if (seg.macron) {
              displayChar =
                seg.text === seg.text.toUpperCase() && seg.text !== seg.text.toLowerCase()
                  ? seg.macron.toUpperCase()
                  : seg.macron;
            } else {
              const info = MAGIC_E_MACRONS[seg.text.toLowerCase()];
              if (info) {
                displayChar =
                  seg.text === seg.text.toUpperCase() && seg.text !== seg.text.toLowerCase()
                    ? info.upper
                    : info.lower;
              }
            }
          }

          let letterClasses = "text-[#2a2138]";
          if (seg.kind === "sight") {
            letterClasses = isActiveSeg
              ? "rounded-xl border-b-2 border-dashed border-amber-500 bg-amber-200/95 px-[0.24em] text-sky-900 ring-2 ring-amber-400 scale-105"
              : "rounded-xl border-b-2 border-dashed border-rose-300 bg-sky-50/95 px-[0.24em] text-sky-700 ring-1 ring-sky-200/90";
          } else if (effectiveScaffold === 3) {
            if (seg.kind === "long_vowel_target") {
              letterClasses = "text-[#e11d48]";
            } else if (seg.kind === "silent_e") {
              letterClasses = prominentSilentE
                ? "text-slate-400 opacity-90"
                : "text-slate-400 opacity-85";
            } else if (seg.kind === "digraph") {
              letterClasses = "text-[#0f766e]";
            } else if (seg.kind === "short_vowel") {
              letterClasses = "text-[#7c3aed]";
            }
          } else if (effectiveScaffold === 2) {
            // Gradual S2 fade: keep muted gray silent_e + subtle focal underline on target pattern;
            // digraph tie-bars, macrons, Magic-e arc, and phoneme dots fade out.
            if (seg.kind === "silent_e") {
              letterClasses = prominentSilentE
                ? "text-slate-400 opacity-85"
                : "text-slate-400 opacity-80";
            } else if (seg.kind === "digraph") {
              letterClasses = "text-[#0f766e] border-b-[3px] border-teal-400";
            } else if (seg.kind === "long_vowel_target") {
              letterClasses = "text-[#be185d] border-b-[3px] border-amber-400";
            } else if (isTargetPattern) {
              letterClasses = "border-b-[3px] border-amber-400";
            }
          }

          const showDot =
            effectiveScaffold === 3 &&
            !isNonPhonemic &&
            seg.kind !== "silent_e";

          const showTieBar = effectiveScaffold === 3 && seg.kind === "digraph";
          const showSightHeart = seg.kind === "sight";

          return (
            <span
              key={`${idx}-${seg.text}`}
              ref={(el) => {
                segmentRefs.current[idx] = el;
              }}
              data-phonics-unit={isTrackableUnit ? idx : undefined}
              data-unit-silent={seg.kind === "silent_e" ? "true" : undefined}
              data-active-segment={isActiveSeg ? "true" : undefined}
              className="relative inline-block"
            >
              {isActiveSeg && seg.kind !== "sight" && (
                <span
                  aria-hidden="true"
                  className={`pointer-events-none absolute -inset-x-[3px] -inset-y-[2px] -z-10 rounded-xl shadow-sm ${
                    seg.kind === "silent_e"
                      ? "bg-rose-100/95 ring-2 ring-rose-300"
                      : "bg-amber-300/90 ring-2 ring-amber-400"
                  }`}
                />
              )}
              <span
                data-segment-kind={seg.kind}
                className={`inline-block transition-transform duration-75 ${letterClasses} ${
                  isActiveSeg && seg.kind !== "sight"
                    ? seg.kind === "silent_e"
                      ? "scale-105"
                      : "scale-115"
                    : ""
                }`}
              >
                {displayChar}
              </span>

              {/* Distinct heart indicator underneath sight words so they stand out from decodable words */}
              {showSightHeart && (
                <span
                  aria-hidden="true"
                  className="pointer-events-none absolute -bottom-[0.58em] left-1/2 flex h-[0.46em] w-[0.46em] -translate-x-1/2 items-center justify-center"
                >
                  <svg
                    viewBox="0 0 16 16"
                    className="h-[0.34em] w-[0.34em] min-h-[11px] min-w-[11px] fill-rose-400 drop-shadow-[0_1px_1px_rgba(244,63,94,0.2)]"
                  >
                    <path d="M8 14.2S1.5 10.1 1.5 5.4A3.4 3.4 0 0 1 8 3.6a3.4 3.4 0 0 1 6.5 1.8c0 4.7-6.5 8.8-6.5 8.8Z" />
                  </svg>
                </span>
              )}

              {/* Digraph tie-bar at S3 (positioned out of flow so baseline stays locked) */}
              {showTieBar && (
                <svg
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
              )}

              {/* Tappable phoneme dot underneath grapheme at S3 (out of flow, clears descenders at every font size) */}
              {showDot &&
                (interactive ? (
                  <button
                    type="button"
                    disabled={!seg.audio_url}
                    aria-label={`Sound ${seg.grapheme_id}`}
                    onClick={(e) => handleDotTap(e, seg, idx)}
                    className={`tappable absolute top-[calc(100%+0.1em)] left-1/2 flex h-[0.55em] min-h-[22px] w-[0.9em] min-w-[20px] -translate-x-1/2 items-start justify-center rounded-full pt-[0.02em] focus:outline-none ${
                      seg.audio_url ? "cursor-pointer" : "pointer-events-none"
                    }`}
                  >
                    <span
                      className={`block h-[0.24em] min-h-[6px] max-h-[10px] w-[0.24em] min-w-[6px] max-w-[10px] rounded-full transition-transform duration-150 ${
                        seg.kind === "digraph"
                          ? "bg-teal-500 ring-[1.5px] ring-teal-200"
                          : seg.kind === "long_vowel_target"
                            ? "bg-rose-500 ring-[1.5px] ring-rose-200"
                            : seg.kind === "short_vowel"
                              ? "bg-violet-500 ring-[1.5px] ring-violet-200"
                              : "bg-amber-500 ring-[1.5px] ring-amber-200"
                      } ${activeDotIdx === idx || isActiveSeg ? "scale-150 brightness-110" : ""}`}
                    />
                  </button>
                ) : (
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute top-[calc(100%+0.18em)] left-1/2 flex -translate-x-1/2 items-center justify-center"
                  >
                    <span
                      className={`block h-[0.24em] min-h-[6px] max-h-[10px] w-[0.24em] min-w-[6px] max-w-[10px] rounded-full ${
                        seg.kind === "digraph"
                          ? "bg-teal-500 ring-[1.5px] ring-teal-200"
                          : seg.kind === "long_vowel_target"
                            ? "bg-rose-500 ring-[1.5px] ring-rose-200"
                            : seg.kind === "short_vowel"
                              ? "bg-violet-500 ring-[1.5px] ring-violet-200"
                              : "bg-amber-500 ring-[1.5px] ring-amber-200"
                      }`}
                    />
                  </span>
                ))}
            </span>
          );
        })}
      </span>
    </span>
  );
};

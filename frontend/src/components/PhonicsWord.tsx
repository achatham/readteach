import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { player } from "../audio/player";
import {
  DIGRAPHS,
  MAGIC_E_MACRONS,
  clampScaffold,
  getPhonemeDotClass,
  mergeRenderConfig,
  resolveSegmentPresentation,
  shouldShowMagicEArcForPair,
  type PhonicsRenderConfig,
  type PhonicsViewPreset,
  type ScaffoldLevel,
} from "../phonics/graphemeConfig";
import { telemetry } from "../telemetry/events";
import type { PhonicsWordData, WordSegment } from "../types";
import { DigraphCueMark, MagicEArc } from "./GraphemeVisuals";

export interface PhonicsTelemetryContext {
  childId: string;
  sessionId: string;
  mode: string;
  nodeId?: string;
  screen?: string;
}

export interface PhonicsWordProps {
  wordData: PhonicsWordData;
  /** Named view preset controlling intentional rendering & interaction differences. */
  preset?: PhonicsViewPreset;
  /** Explicit overrides on top of the selected preset. */
  config?: Partial<PhonicsRenderConfig>;
  scaffoldOverride?: number;
  hintRevealed?: boolean;
  size?: "sm" | "md" | "lg" | "xl";
  activeSegmentIdx?: number | null;
  onWordTap?: (word: PhonicsWordData) => void;
  onPhonemeTap?: (segment: WordSegment, word: PhonicsWordData) => void;
  telemetryContext?: PhonicsTelemetryContext;
  fontSizePx?: number;
  className?: string;
}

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

function segmentNonMagicSpan(span: string): WordSegment[] {
  const segments: WordSegment[] = [];
  let i = 0;
  while (i < span.length) {
    const two = span.slice(i, i + 2).toLowerCase();
    if (two.length === 2 && DIGRAPHS.includes(two)) {
      segments.push({
        text: span.slice(i, i + 2),
        grapheme_id: two,
        kind: "digraph",
        audio_url: `/api/media/audio/phonemes/${two}.mp3`,
      });
      i += 2;
    } else {
      const ch = span[i];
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
  return segments;
}

/**
 * Fallback client segmenter used only when a token arrives without pre-segmented data
 * (or for live previews in Parent Lab). Mirrors backend/curriculum.py segment_word.
 */
export function buildFallbackPhonicsWord(
  word: string,
  scaffoldLevel = 3
): PhonicsWordData {
  const cleanMatch = word.match(/^([^a-zA-Z]*)([a-zA-Z]+)([^a-zA-Z]*)$/);
  if (!cleanMatch) {
    return {
      word,
      scaffold_level: clampScaffold(scaffoldLevel),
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
      scaffold_level: clampScaffold(scaffoldLevel),
      audio_url: wordAudioUrl,
      is_sight_word: true,
      segments,
    };
  }

  // Detect CVCe magic-e pattern (a_e/i_e/o_e/u_e), including regular -s inflection (makes, waves, rides)
  const magicEMatch = !NON_MAGIC_E_WORDS.has(lower)
    ? lower.match(/^([a-z]*)([aiou])([^aeiou])e(s?)$/)
    : null;
  const hasPrefixVowel = magicEMatch ? /[aeiou]/.test(magicEMatch[1]) : false;
  if (magicEMatch && !hasPrefixVowel && lower.length >= 4 && !lower.endsWith("ee")) {
    const prefixLen = magicEMatch[1].length;
    const vowelLower = magicEMatch[2];
    const hasTrailingS = Boolean(magicEMatch[4]);
    const magicInfo = MAGIC_E_MACRONS[vowelLower];
    const prefix = core.slice(0, prefixLen);
    const vowelChar = core[prefixLen];
    const midChar = core[prefixLen + 1];
    const endChar = core[prefixLen + 2];

    segments.push(...segmentNonMagicSpan(prefix));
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
    if (hasTrailingS) {
      const sChar = core[prefixLen + 3];
      segments.push({
        text: sChar,
        grapheme_id: "s",
        kind: "consonant",
        audio_url: "/api/media/audio/phonemes/s.mp3",
      });
    }
  } else {
    segments.push(...segmentNonMagicSpan(core));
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
    scaffold_level: clampScaffold(scaffoldLevel),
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
  preset = "reading",
  config,
  scaffoldOverride,
  hintRevealed = false,
  size = "lg",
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

  const renderConfig = useMemo(
    () => mergeRenderConfig(preset, config),
    [preset, config]
  );

  const normalizedWord = useMemo(() => {
    if (wordData.segments && wordData.segments.length > 0) return wordData;
    return buildFallbackPhonicsWord(wordData.word, wordData.scaffold_level ?? 3);
  }, [wordData]);

  const baseWordScaffold: ScaffoldLevel =
    renderConfig.forceScaffold !== undefined
      ? renderConfig.forceScaffold
      : clampScaffold(scaffoldOverride ?? normalizedWord.scaffold_level, 3);

  const anyS1Segment = useMemo(() => {
    if (renderConfig.forceScaffold !== undefined) return false;
    if (baseWordScaffold === 1) return true;
    return normalizedWord.segments.some(
      (seg) => seg.scaffold_level === 1
    );
  }, [renderConfig.forceScaffold, baseWordScaffold, normalizedWord.segments]);

  useEffect(() => {
    setTimedHint(false);
    if (anyS1Segment && renderConfig.autoHintOnS1 && !hintRevealed) {
      const timer = window.setTimeout(() => {
        setTimedHint(true);
      }, 6000);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [anyS1Segment, renderConfig.autoHintOnS1, hintRevealed, normalizedWord.word]);

  const showS1Hint = anyS1Segment && (hintRevealed || timedHint);
  const effectiveWordScaffold: ScaffoldLevel = showS1Hint ? 3 : baseWordScaffold;

  const presentations = useMemo(
    () =>
      normalizedWord.segments.map((seg, idx) => {
        const isTrackableUnit = seg.kind !== "punctuation";
        const isActiveSeg = isTrackableUnit && activeSegmentIdx === idx;
        return resolveSegmentPresentation(
          seg,
          normalizedWord,
          effectiveWordScaffold,
          renderConfig,
          showS1Hint,
          isActiveSeg
        );
      }),
    [
      normalizedWord,
      effectiveWordScaffold,
      renderConfig,
      showS1Hint,
      activeSegmentIdx,
    ]
  );

  const activeMagicEPairs = useMemo(() => {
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
    const pairs: Array<{ gid: number; vowelIdx: number; silentIdx: number }> = [];
    groups.forEach((pair, gid) => {
      if (pair.vowelIdx === undefined || pair.silentIdx === undefined) return;
      const vowelSeg = normalizedWord.segments[pair.vowelIdx];
      const silentSeg = normalizedWord.segments[pair.silentIdx];
      if (
        shouldShowMagicEArcForPair(
          vowelSeg,
          silentSeg,
          effectiveWordScaffold,
          renderConfig,
          showS1Hint
        )
      ) {
        pairs.push({ gid, vowelIdx: pair.vowelIdx, silentIdx: pair.silentIdx });
      }
    });
    return pairs;
  }, [normalizedWord.segments, effectiveWordScaffold, renderConfig, showS1Hint]);

  const hasActiveMagicEArc = activeMagicEPairs.length > 0;
  const hasAnyPhonemeDot = presentations.some((p) => p.showPhonemeDot);
  const hasAnySightCue = presentations.some((p) => p.showSightCue);
  const hasAnyDigraphCue = presentations.some((p) => p.digraphCue !== "none");
  const isPlainNoHelperLayout =
    !hasActiveMagicEArc && !hasAnyPhonemeDot && !hasAnySightCue && !hasAnyDigraphCue;

  // Measure exact horizontal anchor coordinates for each active Magic-e curved dotted SVG arc
  useLayoutEffect(() => {
    if (!hasActiveMagicEArc) {
      setArcs([]);
      return;
    }

    const computeArcs = () => {
      const container = containerRef.current;
      if (!container) return;
      const computed: ArcGeometry[] = [];
      for (const pair of activeMagicEPairs) {
        const vEl = segmentRefs.current[pair.vowelIdx];
        const sEl = segmentRefs.current[pair.silentIdx];
        if (!vEl || !sEl) continue;

        const x1 = vEl.offsetLeft + vEl.offsetWidth * 0.5;
        const x2 = sEl.offsetLeft + sEl.offsetWidth * 0.5;
        computed.push({
          key: `arc-${pair.gid}-${pair.vowelIdx}-${pair.silentIdx}`,
          x1,
          x2,
          width: Math.max(container.offsetWidth, x2 + 8),
          vowelIdx: pair.vowelIdx,
          silentIdx: pair.silentIdx,
        });
      }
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
  }, [hasActiveMagicEArc, activeMagicEPairs, normalizedWord.segments]);

  const handleWordClick = () => {
    if (!renderConfig.allowWordTap) return;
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
          scaffold_level: effectiveWordScaffold,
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
    if (!renderConfig.interactivePhonemes) return;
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

  const wordTappable = renderConfig.allowWordTap;

  const verticalPadClasses = isPlainNoHelperLayout
    ? preset === "word_card" || preset === "assessment"
      ? ""
      : "pt-[0.12em] pb-[0.24em]"
    : `${hasActiveMagicEArc ? "pt-[0.44em]" : "pt-[0.12em]"} ${
        hasAnySightCue
          ? "pb-[0.68em]"
          : hasAnyPhonemeDot
            ? "pb-[0.62em]"
            : "pb-[0.32em]"
      }`;

  return (
    <span
      data-word={normalizedWord.word}
      data-scaffold={effectiveWordScaffold}
      data-preset={preset}
      data-sight={hasAnySightCue ? "true" : undefined}
      style={fontSizePx ? { fontSize: `${fontSizePx}px` } : undefined}
      onClick={wordTappable ? handleWordClick : undefined}
      role={wordTappable ? "button" : undefined}
      tabIndex={wordTappable ? 0 : undefined}
      onKeyDown={
        wordTappable
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                handleWordClick();
              }
            }
          : undefined
      }
      className={`inline-flex items-baseline font-bold tracking-wide leading-[1.28] ${
        SIZE_CLASSES[size]
      } ${wordTappable ? "tappable cursor-pointer rounded-2xl px-1.5 transition-transform active:scale-95" : ""} ${
        showS1Hint ? "animate-hint-glow" : ""
      } ${className}`}
    >
      <span
        ref={containerRef}
        className={`relative isolate inline-flex items-baseline ${verticalPadClasses}`}
      >
        {/* Proportional em-scaled Magic-e curved dotted SVG arc in reserved top 0.44em band */}
        {hasActiveMagicEArc &&
          arcs.map((arc) => (
            <MagicEArc
              key={arc.key}
              x1={arc.x1}
              x2={arc.x2}
              width={arc.width}
              active={
                activeSegmentIdx === arc.vowelIdx ||
                activeSegmentIdx === arc.silentIdx
              }
            />
          ))}

        {normalizedWord.segments.map((seg, idx) => {
          const presentation = presentations[idx];
          const isTrackableUnit = seg.kind !== "punctuation";
          const isActiveSeg = isTrackableUnit && activeSegmentIdx === idx;
          const dotColorClass = getPhonemeDotClass(seg.kind);

          return (
            <span
              key={`${idx}-${seg.text}`}
              ref={(el) => {
                segmentRefs.current[idx] = el;
              }}
              data-phonics-unit={isTrackableUnit ? idx : undefined}
              data-unit-silent={seg.kind === "silent_e" ? "true" : undefined}
              data-active-segment={isActiveSeg ? "true" : undefined}
              data-segment-scaffold={presentation.scaffold}
              className="relative inline-block"
            >
              {isActiveSeg && !presentation.showSightCue && (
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
                className={`inline-block transition-transform duration-75 ${presentation.textClass} ${
                  isActiveSeg && !presentation.showSightCue
                    ? seg.kind === "silent_e"
                      ? "scale-105"
                      : "scale-115"
                    : ""
                }`}
              >
                {presentation.displayText}
              </span>

              {/* Distinct heart indicator underneath sight words when sightWordCue is enabled */}
              {presentation.showSightCue && (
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

              {/* Unified digraph cue (tie-bar at S3, underline at S2, none at S1/S0 or retired) */}
              <DigraphCueMark style={presentation.digraphCue} />

              {/* Phoneme dot underneath grapheme (tappable when interactivePhonemes is enabled) */}
              {presentation.showPhonemeDot &&
                (renderConfig.interactivePhonemes ? (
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
                      className={`block h-[0.24em] min-h-[6px] max-h-[10px] w-[0.24em] min-w-[6px] max-w-[10px] rounded-full transition-transform duration-150 ${dotColorClass} ${
                        activeDotIdx === idx || isActiveSeg
                          ? "scale-150 brightness-110"
                          : ""
                      }`}
                    />
                  </button>
                ) : (
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute top-[calc(100%+0.18em)] left-1/2 flex -translate-x-1/2 items-center justify-center"
                  >
                    <span
                      className={`block h-[0.24em] min-h-[6px] max-h-[10px] w-[0.24em] min-w-[6px] max-w-[10px] rounded-full ${dotColorClass}`}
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

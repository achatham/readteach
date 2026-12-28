import type { PhonicsWordData, SegmentKind, WordSegment } from "../types";

export type ScaffoldLevel = 0 | 1 | 2 | 3;

export type DigraphCueStyle = "tie_bar" | "underline" | "none";

/**
 * Orthogonal visual reading helpers for graphemes and words.
 * Every helper difference between scaffold levels, graphemes, or views
 * must be expressed through these explicit flags.
 */
export interface PhonicsHelperFlags {
  /** Color-code target pattern graphemes (teal digraphs, rose long vowels). */
  colorCode: boolean;
  /** Color-code short vowels violet (active at S3 full guides). */
  shortVowelColor: boolean;
  /** Render long_vowel_target with its macron glyph (ā, ī, ō, ū). */
  longVowelMacron: boolean;
  /** Draw the curved dotted Magic-e arc linking silent_e back to long_vowel_target. */
  magicEArc: boolean;
  /** Render silent_e in full-size muted gray. */
  mutedSilentE: boolean;
  /** Visual cue under digraphs (sh, ch, th, ck, ll, ss, ff, wh, ng). */
  digraphCue: DigraphCueStyle;
  /** Render phoneme dots underneath sounded graphemes. */
  phonemeDots: boolean;
  /** Render sight words with sky pill, dashed underline, and pink heart. */
  sightWordCue: boolean;
}

export type PhonicsViewPreset =
  | "reading"
  | "word_choice"
  | "tile_builder"
  | "word_card"
  | "assessment"
  | "preview";

/**
 * Intentional rendering configuration for any view or caller.
 */
export interface PhonicsRenderConfig {
  /** Force every segment in this view to a specific scaffold level (e.g. 0 for word cards). */
  forceScaffold?: ScaffoldLevel;
  /** Automatically glow S3 guides after 6s hesitation when a word is at S1. */
  autoHintOnS1: boolean;
  /** Allow tapping phoneme dots to hear individual sounds. */
  interactivePhonemes: boolean;
  /** Allow tapping the whole word to hear word audio / fire onWordTap. */
  allowWordTap: boolean;
  /** View-level helper overrides applied on top of scaffold-derived defaults. */
  helperOverrides?: Partial<PhonicsHelperFlags>;
  /**
   * Per-grapheme or per-skill helper overrides (keyed by grapheme_id like "ch"/"a_e"
   * or skill_id like "ck_floss"/"wh_ng"). For example, `{ ch: { digraphCue: "none", colorCode: false } }`
   * retires the helper cue for "ch" while keeping other graphemes active.
   */
  graphemeOverrides?: Record<string, Partial<PhonicsHelperFlags>>;
  /**
   * Per-grapheme or per-skill scaffold overrides (keyed by grapheme_id or skill_id).
   */
  graphemeScaffolds?: Record<string, ScaffoldLevel>;
}

export interface SegmentPresentation {
  scaffold: ScaffoldLevel;
  flags: PhonicsHelperFlags;
  displayText: string;
  textClass: string;
  digraphCue: DigraphCueStyle;
  showPhonemeDot: boolean;
  showSightCue: boolean;
  isLongVowel: boolean;
  isSilentE: boolean;
  isDigraph: boolean;
}

export const DIGRAPHS: readonly string[] = [
  "sh",
  "ch",
  "th",
  "ck",
  "ll",
  "ss",
  "ff",
  "wh",
  "ng",
];

export const MAGIC_E_MACRONS: Record<
  string,
  { gid: string; lower: string; upper: string }
> = {
  a: { gid: "a_e", lower: "ā", upper: "Ā" },
  e: { gid: "e_e", lower: "ē", upper: "Ē" },
  i: { gid: "i_e", lower: "ī", upper: "Ī" },
  o: { gid: "o_e", lower: "ō", upper: "Ō" },
  u: { gid: "u_e", lower: "ū", upper: "Ū" },
};

export const GRAPHEME_TO_SKILL_ID: Record<string, string> = {
  sh: "sh",
  ch: "ch",
  th: "th",
  a_e: "a_e",
  i_e: "i_e",
  o_e: "o_e",
  u_e: "o_e",
  ck: "ck_floss",
  ll: "ck_floss",
  ss: "ck_floss",
  ff: "ck_floss",
  wh: "wh_ng",
  ng: "wh_ng",
};

export const SKILL_PREVIEW_WORDS: Record<string, string> = {
  cvc_bd: "big",
  sh: "ship",
  a_e: "cake",
  ch: "chip",
  th: "path",
  i_e: "kite",
  o_e: "rose",
  ck_floss: "duck",
  wh_ng: "whip",
};

export const PLAIN_LETTERS_HELPERS: Readonly<PhonicsHelperFlags> = {
  colorCode: false,
  shortVowelColor: false,
  longVowelMacron: false,
  magicEArc: false,
  mutedSilentE: false,
  digraphCue: "none",
  phonemeDots: false,
  sightWordCue: false,
};

/**
 * Canonical helper defaults for each scaffold level across ALL views.
 * - S3 (Full Guides): color-coded graphemes, macron + Magic-e arc + gray silent e,
 *   curved digraph tie-bar, and phoneme dots.
 * - S2 (Light Guides): dots & Magic-e arc fade out; keeps the single clean cue per pattern
 *   (long-vowel macron + gray silent e, digraph underline) consistently across every view.
 * - S1 (Hint Ready): plain print initially; reveals S3 guides on 6s hesitation or Hint tap.
 * - S0 (Plain Print / Retired): plain letters with all phonics pattern helpers retired.
 */
export const SCAFFOLD_HELPER_DEFAULTS: Readonly<
  Record<ScaffoldLevel, Readonly<PhonicsHelperFlags>>
> = {
  3: {
    colorCode: true,
    shortVowelColor: true,
    longVowelMacron: true,
    magicEArc: true,
    mutedSilentE: true,
    digraphCue: "tie_bar",
    phonemeDots: true,
    sightWordCue: true,
  },
  2: {
    colorCode: true,
    shortVowelColor: false,
    longVowelMacron: true,
    magicEArc: false,
    mutedSilentE: true,
    digraphCue: "underline",
    phonemeDots: false,
    sightWordCue: true,
  },
  1: {
    colorCode: false,
    shortVowelColor: false,
    longVowelMacron: false,
    magicEArc: false,
    mutedSilentE: false,
    digraphCue: "none",
    phonemeDots: false,
    sightWordCue: true,
  },
  0: {
    colorCode: false,
    shortVowelColor: false,
    longVowelMacron: false,
    magicEArc: false,
    mutedSilentE: false,
    digraphCue: "none",
    phonemeDots: false,
    sightWordCue: true,
  },
};

/**
 * Intentional, auditable view presets. Every view in the app chooses one preset
 * (plus any explicit overrides) rather than inventing ad-hoc rendering logic.
 */
export const PHONICS_VIEW_PRESETS: Readonly<
  Record<PhonicsViewPreset, Readonly<PhonicsRenderConfig>>
> = {
  /** Storybooks (Showtime, Bookshelf) and sentence reading (Silly Match). */
  reading: {
    autoHintOnS1: true,
    interactivePhonemes: true,
    allowWordTap: false,
  },
  /** Word Doors and Solo Magic Door / Treasure Words choices. */
  word_choice: {
    autoHintOnS1: true,
    interactivePhonemes: false,
    allowWordTap: false,
  },
  /** Switch-It Elkonin boxes and Vowel Pop letter frames (no under-dots or sight hearts). */
  tile_builder: {
    autoHintOnS1: false,
    interactivePhonemes: false,
    allowWordTap: false,
    helperOverrides: {
      phonemeDots: false,
      sightWordCue: false,
    },
  },
  /** Smart Review Word Cards: intentionally plain letters only, zero reading helpers. */
  word_card: {
    forceScaffold: 0,
    autoHintOnS1: false,
    interactivePhonemes: false,
    allowWordTap: false,
    helperOverrides: PLAIN_LETTERS_HELPERS,
  },
  /** Placement Check assessment sentences: intentionally plain print, zero reading helpers. */
  assessment: {
    forceScaffold: 0,
    autoHintOnS1: false,
    interactivePhonemes: false,
    allowWordTap: false,
    helperOverrides: PLAIN_LETTERS_HELPERS,
  },
  /** Parent Lab live preview of how a skill's current scaffold level renders. */
  preview: {
    autoHintOnS1: false,
    interactivePhonemes: false,
    allowWordTap: false,
  },
};

export function clampScaffold(level: number | null | undefined, fallback: ScaffoldLevel = 3): ScaffoldLevel {
  if (typeof level !== "number" || Number.isNaN(level)) return fallback;
  const rounded = Math.round(level);
  if (rounded <= 0) return 0;
  if (rounded === 1) return 1;
  if (rounded === 2) return 2;
  return 3;
}

export function skillIdForGrapheme(graphemeId: string): string | undefined {
  return GRAPHEME_TO_SKILL_ID[graphemeId.toLowerCase()];
}

export function mergeRenderConfig(
  preset: PhonicsViewPreset = "reading",
  override?: Partial<PhonicsRenderConfig>
): PhonicsRenderConfig {
  const base = PHONICS_VIEW_PRESETS[preset];
  if (!override) return { ...base };
  return {
    ...base,
    ...override,
    helperOverrides:
      base.helperOverrides || override.helperOverrides
        ? { ...base.helperOverrides, ...override.helperOverrides }
        : undefined,
    graphemeOverrides:
      base.graphemeOverrides || override.graphemeOverrides
        ? { ...base.graphemeOverrides, ...override.graphemeOverrides }
        : undefined,
    graphemeScaffolds:
      base.graphemeScaffolds || override.graphemeScaffolds
        ? { ...base.graphemeScaffolds, ...override.graphemeScaffolds }
        : undefined,
  };
}

export function getMacronGlyph(text: string, explicitMacron?: string | null): string {
  const isUpper = text === text.toUpperCase() && text !== text.toLowerCase();
  if (explicitMacron) {
    return isUpper ? explicitMacron.toUpperCase() : explicitMacron;
  }
  const info = MAGIC_E_MACRONS[text.toLowerCase()];
  if (!info) return text;
  return isUpper ? info.upper : info.lower;
}

export function resolveSegmentScaffold(
  seg: Pick<WordSegment, "grapheme_id" | "kind" | "scaffold_level">,
  wordScaffold: ScaffoldLevel,
  config: PhonicsRenderConfig,
  hintActive: boolean
): ScaffoldLevel {
  if (config.forceScaffold !== undefined) return config.forceScaffold;
  if (hintActive) return 3;

  const gid = seg.grapheme_id.toLowerCase();
  const skillId = skillIdForGrapheme(gid);
  if (config.graphemeScaffolds) {
    if (gid in config.graphemeScaffolds) {
      return clampScaffold(config.graphemeScaffolds[gid], wordScaffold);
    }
    if (skillId && skillId in config.graphemeScaffolds) {
      return clampScaffold(config.graphemeScaffolds[skillId], wordScaffold);
    }
  }
  if (seg.scaffold_level !== undefined && seg.scaffold_level !== null) {
    return clampScaffold(seg.scaffold_level, wordScaffold);
  }
  return wordScaffold;
}

export function resolveSegmentFlags(
  seg: Pick<WordSegment, "grapheme_id" | "kind" | "scaffold_level">,
  wordScaffold: ScaffoldLevel,
  config: PhonicsRenderConfig,
  hintActive: boolean
): { scaffold: ScaffoldLevel; flags: PhonicsHelperFlags } {
  const segScaffold = resolveSegmentScaffold(seg, wordScaffold, config, hintActive);
  const segBase = SCAFFOLD_HELPER_DEFAULTS[segScaffold];
  const wordBase = SCAFFOLD_HELPER_DEFAULTS[hintActive ? 3 : config.forceScaffold ?? wordScaffold];

  // Phoneme dots and sight-word badges are word-level cues, whereas pattern helpers
  // (colorCode, longVowelMacron, magicEArc, mutedSilentE, digraphCue) obey each segment's scaffold.
  let flags: PhonicsHelperFlags = {
    ...segBase,
    phonemeDots: wordBase.phonemeDots,
    sightWordCue: wordBase.sightWordCue,
  };

  if (config.helperOverrides) {
    flags = { ...flags, ...config.helperOverrides };
  }

  if (config.graphemeOverrides) {
    const gid = seg.grapheme_id.toLowerCase();
    const skillId = skillIdForGrapheme(gid);
    if (skillId && config.graphemeOverrides[skillId]) {
      flags = { ...flags, ...config.graphemeOverrides[skillId] };
    }
    if (config.graphemeOverrides[gid]) {
      flags = { ...flags, ...config.graphemeOverrides[gid] };
    }
  }

  return { scaffold: segScaffold, flags };
}

export function getSegmentTextClass(
  kind: SegmentKind,
  flags: PhonicsHelperFlags,
  isActive = false
): string {
  if (kind === "sight") {
    if (!flags.sightWordCue) return "text-[#2a2138]";
    return isActive
      ? "rounded-xl border-b-2 border-dashed border-amber-500 bg-amber-200/95 px-[0.24em] text-sky-900 ring-2 ring-amber-400 scale-105"
      : "rounded-xl border-b-2 border-dashed border-rose-300 bg-sky-50/95 px-[0.24em] text-sky-700 ring-1 ring-sky-200/90";
  }
  if (kind === "long_vowel_target") {
    return flags.colorCode ? "text-[#e11d48]" : "text-[#2a2138]";
  }
  if (kind === "silent_e") {
    return flags.mutedSilentE ? "text-slate-400 opacity-90" : "text-[#2a2138]";
  }
  if (kind === "digraph") {
    return flags.colorCode ? "text-[#0f766e]" : "text-[#2a2138]";
  }
  if (kind === "short_vowel") {
    return flags.shortVowelColor ? "text-[#7c3aed]" : "text-[#2a2138]";
  }
  return "text-[#2a2138]";
}

export function getPhonemeDotClass(kind: SegmentKind): string {
  if (kind === "digraph") return "bg-teal-500 ring-[1.5px] ring-teal-200";
  if (kind === "long_vowel_target") return "bg-rose-500 ring-[1.5px] ring-rose-200";
  if (kind === "short_vowel") return "bg-violet-500 ring-[1.5px] ring-violet-200";
  return "bg-amber-500 ring-[1.5px] ring-amber-200";
}

export function resolveSegmentPresentation(
  seg: WordSegment,
  wordData: Pick<PhonicsWordData, "is_sight_word">,
  wordScaffold: ScaffoldLevel,
  config: PhonicsRenderConfig,
  hintActive: boolean,
  isActive = false
): SegmentPresentation {
  const { scaffold, flags } = resolveSegmentFlags(seg, wordScaffold, config, hintActive);
  const isNonPhonemic =
    seg.kind === "punctuation" ||
    seg.kind === "sight" ||
    Boolean(wordData.is_sight_word);

  const displayText =
    seg.kind === "long_vowel_target" && flags.longVowelMacron
      ? getMacronGlyph(seg.text, seg.macron)
      : seg.text;

  const digraphCue: DigraphCueStyle =
    seg.kind === "digraph" ? flags.digraphCue : "none";

  const showPhonemeDot =
    flags.phonemeDots && !isNonPhonemic && seg.kind !== "silent_e";

  const showSightCue = seg.kind === "sight" && flags.sightWordCue;

  return {
    scaffold,
    flags,
    displayText,
    textClass: getSegmentTextClass(seg.kind, flags, isActive),
    digraphCue,
    showPhonemeDot,
    showSightCue,
    isLongVowel: seg.kind === "long_vowel_target",
    isSilentE: seg.kind === "silent_e",
    isDigraph: seg.kind === "digraph",
  };
}

/**
 * Check whether a Magic-e pair (long_vowel_target + silent_e) should draw its curved dotted arc.
 */
export function shouldShowMagicEArcForPair(
  vowelSeg: WordSegment,
  silentSeg: WordSegment,
  wordScaffold: ScaffoldLevel,
  config: PhonicsRenderConfig,
  hintActive: boolean
): boolean {
  const vowelResolved = resolveSegmentFlags(vowelSeg, wordScaffold, config, hintActive);
  const silentResolved = resolveSegmentFlags(silentSeg, wordScaffold, config, hintActive);
  return vowelResolved.flags.magicEArc && silentResolved.flags.magicEArc;
}

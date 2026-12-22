export const SOUND_SLIDER_RAIL_INSET_PX = 28;

export interface SliderWordSpan {
  wordIdx: number;
  start: number;
  end: number;
  center: number;
}

export interface SliderStepSpan {
  stepIdx: number;
  wordIdx: number;
  segmentIdx: number;
  start: number;
  end: number;
  center: number;
  isSilentE?: boolean;
}

export interface MeasuredSliderGeometry {
  isSingleLine: boolean;
  wordSpans: SliderWordSpan[];
  stepSpans: SliderStepSpan[];
}

function clamp01(value: number): number {
  return Math.max(0, Math.min(1, value));
}

export function countTrackableUnits(
  tokens: Array<{
    word?: string;
    word_token?: { segments?: Array<{ kind: string }> };
  }>
): number {
  let total = 0;
  for (const tok of tokens) {
    const segs = tok.word_token?.segments;
    if (segs && segs.length > 0) {
      const count = segs.filter((s) => s.kind !== "punctuation").length;
      total += Math.max(1, count);
    } else {
      const cleaned = (tok.word ?? "").replace(/[^a-zA-Z0-9]/g, "");
      total += Math.max(1, cleaned.length);
    }
  }
  return Math.max(1, total);
}

interface RawUnitMeasure {
  wordIdx: number;
  segmentIdx: number;
  isSilentE: boolean;
  rect: DOMRect;
}

/**
 * Measure exact horizontal geometry of every `[data-phonics-unit]` span inside
 * `wordEls` relative to the actual `SoundSlider` `[role="slider"]` rail.
 */
export function measureSentenceSliderGeometry(
  containerEl: HTMLElement,
  wordEls: Array<HTMLElement | null>
): MeasuredSliderGeometry | null {
  const trackEl = containerEl.querySelector<HTMLElement>('[role="slider"]');
  if (!trackEl || wordEls.length === 0) return null;

  const trackRect = trackEl.getBoundingClientRect();
  const railLeft = trackRect.left + SOUND_SLIDER_RAIL_INSET_PX;
  const railWidth = trackRect.width - SOUND_SLIDER_RAIL_INSET_PX * 2;
  if (railWidth <= 40) return null;

  const allUnits: RawUnitMeasure[] = [];
  const unitsByWord: RawUnitMeasure[][] = [];

  for (let wIdx = 0; wIdx < wordEls.length; wIdx += 1) {
    const wordEl = wordEls[wIdx];
    if (!wordEl) return null;

    const unitNodes = wordEl.querySelectorAll<HTMLElement>("[data-phonics-unit]");
    const wordUnits: RawUnitMeasure[] = [];
    if (unitNodes.length > 0) {
      unitNodes.forEach((node) => {
        const segmentIdx = Number(node.dataset.phonicsUnit ?? 0);
        const isSilentE = node.dataset.unitSilent === "true";
        const unit: RawUnitMeasure = {
          wordIdx: wIdx,
          segmentIdx: Number.isFinite(segmentIdx) ? segmentIdx : 0,
          isSilentE,
          rect: node.getBoundingClientRect(),
        };
        wordUnits.push(unit);
        allUnits.push(unit);
      });
    } else {
      const unit: RawUnitMeasure = {
        wordIdx: wIdx,
        segmentIdx: 0,
        isSilentE: false,
        rect: wordEl.getBoundingClientRect(),
      };
      wordUnits.push(unit);
      allUnits.push(unit);
    }
    unitsByWord.push(wordUnits);
  }

  if (allUnits.length === 0) return null;

  const firstTop = allUnits[0].rect.top;
  const isSingleLine = allUnits.every((u) => Math.abs(u.rect.top - firstTop) < 20);

  if (isSingleLine) {
    const normX = (x: number) => clamp01((x - railLeft) / railWidth);

    const stepSpans: SliderStepSpan[] = allUnits.map((u, stepIdx) => {
      const start = normX(u.rect.left);
      const end = Math.max(start, normX(u.rect.right));
      const center = normX((u.rect.left + u.rect.right) / 2);
      return {
        stepIdx,
        wordIdx: u.wordIdx,
        segmentIdx: u.segmentIdx,
        start,
        end,
        center,
        isSilentE: u.isSilentE,
      };
    });

    const wordSpans: SliderWordSpan[] = unitsByWord.map((wUnits, wordIdx) => {
      const wordEl = wordEls[wordIdx];
      const wordRect = wordEl?.getBoundingClientRect();
      let minLeft = wordRect ? wordRect.left : Infinity;
      let maxRight = wordRect ? wordRect.right : -Infinity;
      if (!wordRect) {
        for (const u of wUnits) {
          if (u.rect.left < minLeft) minLeft = u.rect.left;
          if (u.rect.right > maxRight) maxRight = u.rect.right;
        }
      }
      const start = normX(minLeft);
      const end = Math.max(start, normX(maxRight));
      return {
        wordIdx,
        start,
        end,
        center: (start + end) / 2,
      };
    });

    return { isSingleLine: true, wordSpans, stepSpans };
  }

  // Multi-line fallback: lay out units virtually left-to-right weighted by rendered width,
  // mapped onto [0, 0.96] so the final letter finishes right at COMPLETE_THRESHOLD (0.96).
  const VIRTUAL_MAX = 0.96;
  const INTER_WORD_GAP = 12;
  const LINE_BREAK_GAP = 18;

  const layoutEntries: Array<{
    unit: RawUnitMeasure;
    vStart: number;
    vEnd: number;
  }> = [];
  let cursor = 0;

  for (let i = 0; i < allUnits.length; i += 1) {
    const unit = allUnits[i];
    if (i > 0) {
      const prev = allUnits[i - 1];
      const lineChanged = Math.abs(unit.rect.top - prev.rect.top) >= 20;
      if (lineChanged) {
        cursor += LINE_BREAK_GAP;
      } else if (unit.wordIdx !== prev.wordIdx) {
        cursor += INTER_WORD_GAP;
      }
    }
    const weight = Math.max(12, unit.rect.width);
    layoutEntries.push({ unit, vStart: cursor, vEnd: cursor + weight });
    cursor += weight;
  }

  const totalVirtual = Math.max(1, cursor);
  const scale = VIRTUAL_MAX / totalVirtual;

  const stepSpans: SliderStepSpan[] = layoutEntries.map((entry, stepIdx) => {
    const start = entry.vStart * scale;
    const end = entry.vEnd * scale;
    return {
      stepIdx,
      wordIdx: entry.unit.wordIdx,
      segmentIdx: entry.unit.segmentIdx,
      start,
      end,
      center: (start + end) / 2,
      isSilentE: entry.unit.isSilentE,
    };
  });

  const wordSpans: SliderWordSpan[] = unitsByWord.map((_, wordIdx) => {
    const matching = stepSpans.filter((s) => s.wordIdx === wordIdx);
    const start = matching[0]?.start ?? 0;
    const end = matching[matching.length - 1]?.end ?? start;
    return {
      wordIdx,
      start,
      end,
      center: (start + end) / 2,
    };
  });

  return { isSingleLine: false, wordSpans, stepSpans };
}

/**
 * Measure a list of elements (e.g., giant word letters or Elkonin slots) directly
 * against the `SoundSlider` `[role="slider"]` rail inside `containerEl`.
 */
export function measureElementListSliderGeometry(
  containerEl: HTMLElement,
  itemEls: Array<HTMLElement | null>
): SliderStepSpan[] | null {
  const trackEl = containerEl.querySelector<HTMLElement>('[role="slider"]');
  if (!trackEl || itemEls.length === 0) return null;

  const trackRect = trackEl.getBoundingClientRect();
  const railLeft = trackRect.left + SOUND_SLIDER_RAIL_INSET_PX;
  const railWidth = trackRect.width - SOUND_SLIDER_RAIL_INSET_PX * 2;
  if (railWidth <= 40) return null;

  const normX = (x: number) => clamp01((x - railLeft) / railWidth);
  const spans: SliderStepSpan[] = [];

  for (let i = 0; i < itemEls.length; i += 1) {
    const el = itemEls[i];
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    const rawSegIdx = el.dataset.phonicsUnit;
    const segIdx = rawSegIdx !== undefined ? Number(rawSegIdx) : i;
    const start = normX(rect.left);
    const end = Math.max(start, normX(rect.right));
    spans.push({
      stepIdx: i,
      wordIdx: 0,
      segmentIdx: Number.isFinite(segIdx) ? segIdx : i,
      start,
      end,
      center: normX((rect.left + rect.right) / 2),
      isSilentE: el.dataset.unitSilent === "true",
    });
  }

  return spans;
}

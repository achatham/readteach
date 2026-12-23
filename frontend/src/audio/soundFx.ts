// Pure Web Audio API storybook sound effects.
// All routines fail silently if AudioContext is unavailable or blocked.

let sharedCtx: AudioContext | null = null;
let lastShimmerMs = 0;

function getCtx(): AudioContext | null {
  try {
    const Ctor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    if (!sharedCtx) {
      sharedCtx = new Ctor();
    }
    if (sharedCtx.state === "suspended") {
      sharedCtx.resume().catch(() => undefined);
    }
    return sharedCtx;
  } catch {
    return null;
  }
}

function playTone(
  ctx: AudioContext,
  freq: number,
  startOffset: number,
  duration: number,
  type: OscillatorType = "sine",
  peakGain = 0.14
): void {
  const now = ctx.currentTime + startOffset;
  const osc = ctx.createOscillator();
  const gain = ctx.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, now);
  gain.gain.setValueAtTime(0.0001, now);
  gain.gain.exponentialRampToValueAtTime(peakGain, now + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, now + duration);
  osc.connect(gain);
  gain.connect(ctx.destination);
  osc.start(now);
  osc.stop(now + duration + 0.02);
}

export const soundFx = {
  playTileTap(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      playTone(ctx, 587.33, 0, 0.09, "triangle", 0.12);
      playTone(ctx, 880, 0.02, 0.07, "sine", 0.06);
    } catch {
      // safe no-op
    }
  },

  playSuccessChime(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      // Cheerful marimba + sparkle C major triad arpeggio
      const notes = [523.25, 659.25, 783.99, 1046.5];
      notes.forEach((f, idx) => {
        playTone(ctx, f, idx * 0.075, 0.28, "triangle", 0.14);
        playTone(ctx, f * 2, idx * 0.075 + 0.015, 0.18, "sine", 0.045);
      });
    } catch {
      // safe no-op
    }
  },

  playOopsTone(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      // Soft neutral wooden oops (warm sine drop, never harsh buzzer)
      playTone(ctx, 349.23, 0, 0.14, "sine", 0.11);
      playTone(ctx, 277.18, 0.11, 0.2, "sine", 0.1);
    } catch {
      // safe no-op
    }
  },

  playRibbonWiggle(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      // Playful silk ribbon untie sweep + bright celesta twinkle
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "triangle";
      osc.frequency.setValueAtTime(360, now);
      osc.frequency.exponentialRampToValueAtTime(587.33, now + 0.1);
      osc.frequency.exponentialRampToValueAtTime(493.88, now + 0.18);
      osc.frequency.exponentialRampToValueAtTime(783.99, now + 0.3);
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.exponentialRampToValueAtTime(0.14, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.34);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.36);
      playTone(ctx, 1046.5, 0.14, 0.22, "sine", 0.08);
      playTone(ctx, 1318.51, 0.21, 0.26, "sine", 0.075);
    } catch {
      // safe no-op
    }
  },

  playLidPop(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      // Punchy cork-pop + magical glowing lid-lift shimmer chord
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(210, now);
      osc.frequency.exponentialRampToValueAtTime(880, now + 0.1);
      gain.gain.setValueAtTime(0.2, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + 0.15);
      // Shimmering fairy-light arpeggio escaping the open box
      const shimmer = [783.99, 987.77, 1174.66, 1567.98];
      shimmer.forEach((f, idx) => {
        playTone(ctx, f, 0.08 + idx * 0.055, 0.32, idx % 2 === 0 ? "triangle" : "sine", 0.095);
      });
    } catch {
      // safe no-op
    }
  },

  playConfettiPop(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      // Joyous storybook grand reveal fanfare + sparkling bell cascade
      const now = ctx.currentTime;
      const pop = ctx.createOscillator();
      const popGain = ctx.createGain();
      pop.type = "sine";
      pop.frequency.setValueAtTime(180, now);
      pop.frequency.exponentialRampToValueAtTime(640, now + 0.08);
      popGain.gain.setValueAtTime(0.18, now);
      popGain.gain.exponentialRampToValueAtTime(0.001, now + 0.11);
      pop.connect(popGain);
      popGain.connect(ctx.destination);
      pop.start(now);
      pop.stop(now + 0.12);

      const fanfare = [523.25, 659.25, 783.99, 1046.5, 1318.51, 1567.98, 2093.0];
      fanfare.forEach((f, idx) => {
        playTone(ctx, f, 0.03 + idx * 0.055, 0.42, idx % 2 === 0 ? "triangle" : "sine", 0.11);
      });
      // Warm tonic bell shimmer at peak
      playTone(ctx, 1046.5, 0.36, 0.55, "sine", 0.075);
      playTone(ctx, 1567.98, 0.38, 0.55, "sine", 0.065);
    } catch {
      // safe no-op
    }
  },

  playScratchShimmer(): void {
    const nowMs = Date.now();
    if (nowMs - lastShimmerMs < 95) return;
    lastShimmerMs = nowMs;
    const ctx = getCtx();
    if (!ctx) return;
    try {
      const pitches = [1174.66, 1318.51, 1567.98, 1760.0, 2093.0];
      const f = pitches[Math.floor(Math.random() * pitches.length)];
      playTone(ctx, f, 0, 0.16, "sine", 0.055);
    } catch {
      // safe no-op
    }
  },

  playStarShine(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      playTone(ctx, 880, 0, 0.16, "sine", 0.1);
      playTone(ctx, 1174.66, 0.08, 0.25, "triangle", 0.11);
    } catch {
      // safe no-op
    }
  },

  playSparkle(): void {
    const ctx = getCtx();
    if (!ctx) return;
    try {
      const notes = [1046.5, 1318.51, 1567.98, 2093.0];
      notes.forEach((f, idx) => {
        playTone(ctx, f, idx * 0.045, 0.2, "sine", 0.075);
      });
    } catch {
      // safe no-op
    }
  },
};

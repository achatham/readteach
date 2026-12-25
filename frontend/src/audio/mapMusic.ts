// Pure Web Audio API whimsical background music for the World Map.
// Synthesizes gentle, looping storybook tracks with zero external assets.

export interface MapTrack {
  id: string;
  name: string;
  bpm: number;
  stepsPerBar: number;
  // Melody notes in MIDI (null = rest)
  melody: (number | null)[];
  // Soft bass/accompaniment notes in MIDI (null = rest)
  bass: (number | null)[];
  melodyWave: OscillatorType;
  bassWave: OscillatorType;
  melodyGain: number;
  bassGain: number;
}

const TRACKS: MapTrack[] = [
  {
    id: "rainbow-meadow",
    name: "Rainbow Meadow",
    bpm: 112,
    stepsPerBar: 6, // 3/4 waltz feel (eighth notes)
    melodyWave: "triangle",
    bassWave: "sine",
    melodyGain: 0.045,
    bassGain: 0.032,
    // C major playful waltz (24 steps = 4 bars)
    melody: [
      72, null, 76, 79, null, 76, // C5 - E5 G5 - E5
      77, null, 74, 71, null, null, // F5 - D5 B4 - -
      72, null, 74, 76, 79, 84, // C5 - D5 E5 G5 C6
      81, null, 79, 76, null, null, // A5 - G5 E5 - -
    ],
    bass: [
      48, null, 60, 64, null, null, // C3 - C4 E4
      53, null, 65, 69, null, null, // F3 - F4 A4
      55, null, 67, 71, null, null, // G3 - G4 B4
      48, null, 60, 64, null, null, // C3 - C4 E4
    ],
  },
  {
    id: "starlight-music-box",
    name: "Starlight Music Box",
    bpm: 96,
    stepsPerBar: 8, // 4/4 eighth notes
    melodyWave: "sine",
    bassWave: "triangle",
    melodyGain: 0.042,
    bassGain: 0.025,
    // G major twinkling music box (32 steps = 4 bars)
    melody: [
      79, 83, 86, 91, 86, 83, 79, null,
      78, 81, 86, 90, 86, 81, 78, null,
      76, 79, 83, 88, 83, 79, 76, null,
      74, 78, 81, 86, 83, 81, 79, null,
    ],
    bass: [
      55, null, null, null, 62, null, null, null,
      54, null, null, null, 62, null, null, null,
      52, null, null, null, 59, null, null, null,
      50, null, null, null, 55, null, null, null,
    ],
  },
  {
    id: "fairy-cake-waltz",
    name: "Fairy Cake Waltz",
    bpm: 104,
    stepsPerBar: 6,
    melodyWave: "triangle",
    bassWave: "sine",
    melodyGain: 0.042,
    bassGain: 0.03,
    // F major dreamy waltz (24 steps = 4 bars)
    melody: [
      77, null, 81, 84, null, 81, // F5 - A5 C6 - A5
      82, null, 79, 76, null, null, // Bb5 - G5 E5 - -
      77, null, 79, 81, 84, 86, // F5 - G5 A5 C6 D6
      84, null, 81, 77, null, null, // C6 - A5 F5 - -
    ],
    bass: [
      53, null, 65, 69, null, null,
      58, null, 70, 74, null, null,
      55, null, 67, 72, null, null,
      53, null, 65, 69, null, null,
    ],
  },
  {
    id: "puppet-theater",
    name: "Puppet Theater",
    bpm: 120,
    stepsPerBar: 8,
    melodyWave: "triangle",
    bassWave: "triangle",
    melodyGain: 0.04,
    bassGain: 0.026,
    // D major quirky pizzicato (32 steps = 4 bars)
    melody: [
      74, null, 78, null, 81, 78, 74, null,
      76, null, 79, null, 83, 79, 76, null,
      78, null, 81, null, 86, 83, 81, null,
      79, 78, 76, 74, 78, null, 74, null,
    ],
    bass: [
      50, null, 62, null, 57, null, 62, null,
      52, null, 64, null, 59, null, 64, null,
      54, null, 66, null, 57, null, 66, null,
      55, null, 57, null, 50, null, null, null,
    ],
  },
];

const MUTE_STORAGE_KEY = "readquest_map_music_muted";

function midiToFreq(midi: number): number {
  return 440 * Math.pow(2, (midi - 69) / 12);
}

class MapMusicPlayer {
  private ctx: AudioContext | null = null;
  private masterGain: GainNode | null = null;
  private schedulerId: number | null = null;
  private isPlaying = false;
  private isBackgrounded = false;
  private muted = false;
  private trackIndex = 0;
  private stepIndex = 0;
  private loopsOnCurrentTrack = 0;
  private nextNoteTime = 0;
  private unlockListenerAttached = false;
  private lifecycleAttached = false;
  private listeners = new Set<() => void>();

  constructor() {
    try {
      this.muted = localStorage.getItem(MUTE_STORAGE_KEY) === "true";
    } catch {
      this.muted = false;
    }
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => {
      this.listeners.delete(fn);
    };
  }

  private notify(): void {
    this.listeners.forEach((fn) => fn());
  }

  isMuted(): boolean {
    return this.muted;
  }

  getTrackName(): string {
    return TRACKS[this.trackIndex]?.name ?? "Rainbow Meadow";
  }

  getTrackIndex(): number {
    return this.trackIndex;
  }

  private ensureCtx(): AudioContext | null {
    try {
      const Ctor =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (!Ctor) return null;
      if (!this.ctx) {
        this.ctx = new Ctor();
        this.masterGain = this.ctx.createGain();
        this.masterGain.gain.setValueAtTime(this.muted ? 0 : 1, this.ctx.currentTime);
        this.masterGain.connect(this.ctx.destination);
      }
      return this.ctx;
    } catch {
      return null;
    }
  }

  private startScheduler(): void {
    if (this.schedulerId !== null) return;
    this.schedulerId = window.setInterval(() => this.schedule(), 60);
  }

  private stopScheduler(): void {
    if (this.schedulerId !== null) {
      window.clearInterval(this.schedulerId);
      this.schedulerId = null;
    }
  }

  private attachUnlockListener(): void {
    if (this.unlockListenerAttached) return;
    this.unlockListenerAttached = true;
    const unlock = () => {
      if (this.isPlaying && !this.isBackgrounded && !document.hidden && !this.muted) {
        if (this.ctx && this.ctx.state === "suspended") {
          this.ctx.resume().catch(() => undefined);
        }
        if (this.ctx && this.nextNoteTime < this.ctx.currentTime) {
          this.nextNoteTime = this.ctx.currentTime + 0.05;
        }
        this.startScheduler();
      }
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
      this.unlockListenerAttached = false;
    };
    window.addEventListener("pointerdown", unlock, { passive: true });
    window.addEventListener("keydown", unlock, { passive: true });
  }

  private pauseForBackground = (): void => {
    this.isBackgrounded = true;
    this.stopScheduler();
    if (this.ctx && this.masterGain) {
      const now = this.ctx.currentTime;
      this.masterGain.gain.cancelScheduledValues(now);
      this.masterGain.gain.setValueAtTime(0, now);
    }
    if (this.ctx && this.ctx.state === "running") {
      this.ctx.suspend().catch(() => undefined);
    }
  };

  private resumeFromBackground = (): void => {
    if (document.hidden) return;
    this.isBackgrounded = false;
    if (!this.isPlaying || this.muted || !this.ctx) return;

    if (this.masterGain) {
      const now = this.ctx.currentTime;
      this.masterGain.gain.cancelScheduledValues(now);
      this.masterGain.gain.setTargetAtTime(1, now, 0.05);
    }
    if (this.ctx.state === "suspended") {
      this.ctx.resume().catch(() => undefined);
    }
    this.nextNoteTime = this.ctx.currentTime + 0.08;
    this.startScheduler();
  };

  private handleVisibilityChange = (): void => {
    if (document.hidden) {
      this.pauseForBackground();
    } else {
      this.resumeFromBackground();
    }
  };

  private handlePageHide = (): void => {
    this.pauseForBackground();
  };

  private handleFreeze = (): void => {
    this.pauseForBackground();
  };

  private handleBlur = (): void => {
    this.pauseForBackground();
  };

  private handleFocus = (): void => {
    this.resumeFromBackground();
  };

  private handlePageShow = (): void => {
    this.resumeFromBackground();
  };

  private attachLifecycleListeners(): void {
    if (this.lifecycleAttached) return;
    this.lifecycleAttached = true;
    document.addEventListener("visibilitychange", this.handleVisibilityChange);
    document.addEventListener("freeze", this.handleFreeze);
    window.addEventListener("pagehide", this.handlePageHide);
    window.addEventListener("pageshow", this.handlePageShow);
    window.addEventListener("blur", this.handleBlur);
    window.addEventListener("focus", this.handleFocus);
  }

  private detachLifecycleListeners(): void {
    if (!this.lifecycleAttached) return;
    this.lifecycleAttached = false;
    document.removeEventListener("visibilitychange", this.handleVisibilityChange);
    document.removeEventListener("freeze", this.handleFreeze);
    window.removeEventListener("pagehide", this.handlePageHide);
    window.removeEventListener("pageshow", this.handlePageShow);
    window.removeEventListener("blur", this.handleBlur);
    window.removeEventListener("focus", this.handleFocus);
  }

  start(): void {
    if (this.isPlaying) return;
    const ctx = this.ensureCtx();
    if (!ctx) return;

    this.isPlaying = true;
    this.isBackgrounded = document.hidden;
    this.attachLifecycleListeners();

    if (!document.hidden && !this.muted) {
      if (this.masterGain) {
        const now = ctx.currentTime;
        this.masterGain.gain.cancelScheduledValues(now);
        this.masterGain.gain.setValueAtTime(1, now);
      }
      if (ctx.state === "suspended") {
        ctx.resume().catch(() => undefined);
        this.attachUnlockListener();
      }
      this.nextNoteTime = ctx.currentTime + 0.08;
      this.startScheduler();
    } else {
      this.pauseForBackground();
    }
    this.notify();
  }

  stop(): void {
    this.isPlaying = false;
    this.isBackgrounded = false;
    this.detachLifecycleListeners();
    this.stopScheduler();
    if (this.ctx && this.masterGain) {
      const now = this.ctx.currentTime;
      this.masterGain.gain.cancelScheduledValues(now);
      this.masterGain.gain.setValueAtTime(0, now);
    }
    if (this.ctx && this.ctx.state === "running") {
      this.ctx.suspend().catch(() => undefined);
    }
    this.notify();
  }

  toggleMute(): boolean {
    this.muted = !this.muted;
    try {
      localStorage.setItem(MUTE_STORAGE_KEY, String(this.muted));
    } catch {
      // ignore storage errors
    }
    if (this.ctx && this.masterGain) {
      const now = this.ctx.currentTime;
      this.masterGain.gain.cancelScheduledValues(now);
      if (this.muted) {
        this.masterGain.gain.setTargetAtTime(0, now, 0.04);
      } else if (this.isPlaying && !this.isBackgrounded && !document.hidden) {
        this.masterGain.gain.setTargetAtTime(1, now, 0.04);
        if (this.ctx.state === "suspended") {
          this.ctx.resume().catch(() => undefined);
        }
        this.nextNoteTime = this.ctx.currentTime + 0.06;
        this.startScheduler();
      }
    }
    this.notify();
    return this.muted;
  }

  nextTrack(): void {
    this.trackIndex = (this.trackIndex + 1) % TRACKS.length;
    this.stepIndex = 0;
    this.loopsOnCurrentTrack = 0;
    if (this.ctx) {
      this.nextNoteTime = this.ctx.currentTime + 0.06;
    }
    this.notify();
  }

  private schedule(): void {
    if (!this.isPlaying || this.muted || this.isBackgrounded || !this.ctx || !this.masterGain) return;
    if (document.hidden || this.ctx.state !== "running") return;

    const lookahead = 0.2;
    while (this.nextNoteTime < this.ctx.currentTime + lookahead) {
      const track = TRACKS[this.trackIndex];
      const stepDuration = 60 / track.bpm / 2; // eighth-note duration

      if (!this.muted) {
        const melodyMidi = track.melody[this.stepIndex];
        if (melodyMidi !== null && melodyMidi !== undefined) {
          this.playNote(
            midiToFreq(melodyMidi),
            this.nextNoteTime,
            stepDuration * 1.4,
            track.melodyWave,
            track.melodyGain
          );
        }

        const bassMidi = track.bass[this.stepIndex];
        if (bassMidi !== null && bassMidi !== undefined) {
          this.playNote(
            midiToFreq(bassMidi),
            this.nextNoteTime,
            stepDuration * 1.8,
            track.bassWave,
            track.bassGain
          );
        }
      }

      this.nextNoteTime += stepDuration;
      this.stepIndex += 1;

      if (this.stepIndex >= track.melody.length) {
        this.stepIndex = 0;
        this.loopsOnCurrentTrack += 1;
        // Automatically cycle to the next whimsical track every 2 loops
        if (this.loopsOnCurrentTrack >= 2) {
          this.trackIndex = (this.trackIndex + 1) % TRACKS.length;
          this.loopsOnCurrentTrack = 0;
          this.notify();
        }
      }
    }
  }

  private playNote(
    freq: number,
    startTime: number,
    duration: number,
    wave: OscillatorType,
    peakGain: number
  ): void {
    if (!this.ctx || !this.masterGain) return;
    try {
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = wave;
      osc.frequency.setValueAtTime(freq, startTime);

      gain.gain.setValueAtTime(0.0001, startTime);
      gain.gain.exponentialRampToValueAtTime(peakGain, startTime + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.0001, startTime + duration);

      osc.connect(gain);
      gain.connect(this.masterGain);
      osc.start(startTime);
      osc.stop(startTime + duration + 0.02);
    } catch {
      // safe no-op
    }
  }
}

export const mapMusic = new MapMusicPlayer();

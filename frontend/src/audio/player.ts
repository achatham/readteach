// Immediately-skippable MP3 player reusing a single gesture-unlocked <audio> element
// so Android Chrome never blocks auto-played prompts after timers or async transitions.

const SILENT_WAV_DATA_URI =
  "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

class AudioPlayer {
  private audioEl: HTMLAudioElement | null = null;
  private currentResolve: (() => void) | null = null;
  private progressTimer: number | null = null;
  private generation = 0;
  private unlocked = false;
  private unlockListenerAttached = false;

  constructor() {
    this.attachGestureUnlock();
  }

  private getAudio(): HTMLAudioElement | null {
    if (typeof Audio === "undefined") return null;
    if (!this.audioEl) {
      this.audioEl = new Audio();
      this.audioEl.preload = "auto";
    }
    return this.audioEl;
  }

  private attachGestureUnlock(): void {
    if (typeof window === "undefined" || this.unlockListenerAttached) return;
    this.unlockListenerAttached = true;

    const unlock = () => {
      if (this.unlocked) return;
      const el = this.getAudio();
      if (!el) return;
      try {
        // Only unlock silently if nothing is actively playing
        if (el.paused && !el.src) {
          el.src = SILENT_WAV_DATA_URI;
          const p = el.play();
          if (p && typeof p.then === "function") {
            p.then(() => {
              this.unlocked = true;
              el.pause();
            }).catch(() => undefined);
          }
        } else {
          this.unlocked = true;
        }
      } catch {
        // Ignore in headless / restricted environments
      }
    };

    window.addEventListener("pointerdown", unlock, { once: true, passive: true });
    window.addEventListener("keydown", unlock, { once: true, passive: true });
  }

  stop(): void {
    this.generation += 1;
    if (this.progressTimer !== null) {
      window.clearInterval(this.progressTimer);
      this.progressTimer = null;
    }
    if (this.audioEl) {
      try {
        this.audioEl.onended = null;
        this.audioEl.onerror = null;
        this.audioEl.ontimeupdate = null;
        this.audioEl.pause();
        this.audioEl.currentTime = 0;
      } catch {
        // Ignore cleanup errors
      }
    }
    if (this.currentResolve) {
      const res = this.currentResolve;
      this.currentResolve = null;
      res();
    }
  }

  playUrl(
    url: string | null | undefined,
    options: { interrupt?: boolean; onProgress?: (fraction: number) => void } = {}
  ): Promise<void> {
    if (!url) return Promise.resolve();
    const interrupt = options.interrupt ?? true;
    if (interrupt) {
      this.stop();
    }
    const gen = this.generation;
    const audio = this.getAudio();
    if (!audio) return Promise.resolve();

    return new Promise<void>((resolve) => {
      let settled = false;
      const emitProgress = () => {
        if (!options.onProgress || this.generation !== gen) return;
        const dur = audio.duration;
        if (dur && Number.isFinite(dur) && dur > 0) {
          options.onProgress(Math.max(0, Math.min(1, audio.currentTime / dur)));
        }
      };

      const finish = () => {
        if (settled) return;
        settled = true;
        if (this.progressTimer !== null) {
          window.clearInterval(this.progressTimer);
          this.progressTimer = null;
        }
        if (this.generation === gen) {
          audio.onended = null;
          audio.onerror = null;
          audio.ontimeupdate = null;
        }
        if (this.currentResolve === finish) {
          this.currentResolve = null;
        }
        resolve();
      };

      this.currentResolve = finish;
      audio.onended = finish;
      audio.onerror = finish;
      if (options.onProgress) {
        audio.ontimeupdate = emitProgress;
        this.progressTimer = window.setInterval(emitProgress, 90);
      } else {
        audio.ontimeupdate = null;
      }

      try {
        audio.pause();
        audio.src = url;
        audio.currentTime = 0;
        const playPromise = audio.play();
        if (playPromise && typeof playPromise.then === "function") {
          playPromise
            .then(() => {
              this.unlocked = true;
            })
            .catch(() => {
              if (this.generation === gen) {
                finish();
              }
            });
        }
      } catch {
        finish();
      }
    });
  }

  async playSequence(urls: (string | null | undefined)[]): Promise<void> {
    this.stop();
    const gen = this.generation;
    for (const url of urls) {
      if (this.generation !== gen) return;
      if (!url) continue;
      await this.playUrl(url, { interrupt: false });
    }
  }
}

export const player = new AudioPlayer();

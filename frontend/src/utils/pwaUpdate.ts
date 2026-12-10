const CURRENT_BUILD_ID =
  typeof __READQUEST_BUILD_ID__ === "string" ? __READQUEST_BUILD_ID__ : "dev";

const POLL_INTERVAL_MS = 5 * 60 * 1000;
const MIN_CHECK_INTERVAL_MS = 30_000;
const RELOAD_COOLDOWN_MS = 15_000;
const SAME_BUILD_COOLDOWN_MS = 5 * 60 * 1000;
const SW_SETTLE_TIMEOUT_MS = 2_000;
const CONTROLLER_CHANGE_TIMEOUT_MS = 1_500;

const RELOAD_AT_KEY = "readquest_pwa_reload_at";
const RELOAD_BUILD_KEY = "readquest_pwa_reload_build";

type UpdateListener = (available: boolean) => void;

class PwaUpdateController {
  private initialized = false;
  private safeToReload = false;
  private updateAvailable = false;
  private pendingBuildId: string | null = null;
  private applying = false;
  private reloading = false;
  private lastCheckAt = 0;
  private registration: ServiceWorkerRegistration | null = null;
  private hadController =
    typeof navigator !== "undefined" && Boolean(navigator.serviceWorker?.controller);
  private beforeReloadHook: (() => Promise<void>) | null = null;
  private listeners = new Set<UpdateListener>();

  init(): void {
    if (this.initialized || typeof window === "undefined") return;
    this.initialized = true;

    const hasSw = typeof navigator !== "undefined" && "serviceWorker" in navigator;
    if (hasSw) {
      this.hadController = Boolean(navigator.serviceWorker.controller);

      navigator.serviceWorker.addEventListener("controllerchange", () => {
        if (!this.hadController) {
          this.hadController = true;
          return;
        }
        if (this.safeToReload || this.applying) {
          this.performGuardedReload();
        } else {
          this.markUpdateAvailable(this.pendingBuildId);
        }
      });

      const register = () => {
        navigator.serviceWorker
          .register("/sw.js", { updateViaCache: "none" })
          .then((reg) => {
            this.registration = reg;
            this.attachRegistrationListeners(reg);
            if (reg.waiting && navigator.serviceWorker.controller) {
              this.markUpdateAvailable(null);
            }
          })
          .catch(() => {
            // Service worker registration optional in headless/blocked/non-HTTPS dev
          })
          .finally(() => {
            void this.checkForUpdate(true);
          });
      };

      if (document.readyState === "complete") {
        register();
      } else {
        window.addEventListener("load", register, { once: true });
      }
    } else {
      window.addEventListener(
        "load",
        () => {
          void this.checkForUpdate(true);
        },
        { once: true }
      );
    }

    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "visible") {
        void this.checkForUpdate(false);
      }
    });
    window.addEventListener("focus", () => {
      void this.checkForUpdate(false);
    });
    window.addEventListener("online", () => {
      void this.checkForUpdate(true);
    });
    window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void this.checkForUpdate(false);
      }
    }, POLL_INTERVAL_MS);
  }

  private attachRegistrationListeners(reg: ServiceWorkerRegistration): void {
    reg.addEventListener("updatefound", () => {
      const installing = reg.installing;
      if (!installing) return;
      const isUpdate = Boolean(navigator.serviceWorker.controller);
      installing.addEventListener("statechange", () => {
        if (
          installing.state === "installed" &&
          (isUpdate || Boolean(navigator.serviceWorker.controller))
        ) {
          this.markUpdateAvailable(null);
        }
      });
    });
  }

  setBeforeReloadHook(fn: (() => Promise<void>) | null): void {
    this.beforeReloadHook = fn;
  }

  isUpdateAvailable(): boolean {
    return this.updateAvailable;
  }

  subscribe(listener: UpdateListener): () => void {
    this.listeners.add(listener);
    listener(this.updateAvailable);
    return () => {
      this.listeners.delete(listener);
    };
  }

  setSafeToReload(safe: boolean): void {
    const wasSafe = this.safeToReload;
    this.safeToReload = safe;
    if (safe && this.updateAvailable) {
      void this.applyUpdateNow(false);
    } else if (safe && !wasSafe) {
      void this.checkForUpdate(false);
    }
  }

  async checkForUpdate(force = false): Promise<void> {
    if (this.reloading) return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return;

    const now = Date.now();
    if (!force && now - this.lastCheckAt < MIN_CHECK_INTERVAL_MS) return;
    this.lastCheckAt = now;

    if (this.registration) {
      await this.registration.update().catch(() => undefined);
      if (this.registration.waiting && navigator.serviceWorker?.controller) {
        this.markUpdateAvailable(this.pendingBuildId);
      }
    }

    if (CURRENT_BUILD_ID !== "dev") {
      try {
        const res = await fetch(`/version.json?t=${Date.now()}`, {
          cache: "no-store",
          credentials: "same-origin",
        });
        if (!res.ok || res.redirected) return;
        const ctype = res.headers.get("content-type") || "";
        if (!ctype.toLowerCase().includes("application/json")) return;
        const data = (await res.json()) as { buildId?: unknown };
        if (
          typeof data.buildId === "string" &&
          data.buildId.length > 0 &&
          data.buildId !== CURRENT_BUILD_ID
        ) {
          this.markUpdateAvailable(data.buildId);
        }
      } catch {
        // Ignore transient offline/network errors
      }
    }
  }

  private markUpdateAvailable(buildId: string | null): void {
    if (buildId) {
      this.pendingBuildId = buildId;
    }
    if (!this.updateAvailable) {
      this.updateAvailable = true;
      for (const listener of this.listeners) {
        listener(true);
      }
    }
    if (this.safeToReload) {
      void this.applyUpdateNow(false);
    }
  }

  async applyUpdateNow(userInitiated = false): Promise<void> {
    if (this.applying || this.reloading) return;
    if (!userInitiated && !this.safeToReload) return;
    if (!userInitiated && !this.canAutoReload(this.pendingBuildId)) return;

    this.applying = true;
    try {
      if (this.beforeReloadHook) {
        await this.beforeReloadHook().catch(() => undefined);
      }

      if (!userInitiated && !this.safeToReload) {
        this.applying = false;
        return;
      }

      if (this.registration) {
        if (!this.registration.waiting && !this.registration.installing) {
          await this.registration.update().catch(() => undefined);
        }
        if (this.registration.installing) {
          await this.waitForInstalling(this.registration.installing);
        }
        if (!userInitiated && !this.safeToReload) {
          this.applying = false;
          return;
        }
        if (this.registration.waiting) {
          this.registration.waiting.postMessage({ type: "SKIP_WAITING" });
          window.setTimeout(() => {
            if (!this.reloading) {
              this.performGuardedReload();
            }
          }, CONTROLLER_CHANGE_TIMEOUT_MS);
          return;
        }
      }

      this.performGuardedReload();
    } catch {
      this.applying = false;
    }
  }

  private waitForInstalling(worker: ServiceWorker): Promise<void> {
    if (
      worker.state === "installed" ||
      worker.state === "activated" ||
      worker.state === "redundant"
    ) {
      return Promise.resolve();
    }
    return new Promise<void>((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        worker.removeEventListener("statechange", onState);
        window.clearTimeout(timer);
        resolve();
      };
      const onState = () => {
        if (
          worker.state === "installed" ||
          worker.state === "activated" ||
          worker.state === "redundant"
        ) {
          done();
        }
      };
      const timer = window.setTimeout(done, SW_SETTLE_TIMEOUT_MS);
      worker.addEventListener("statechange", onState);
    });
  }

  private canAutoReload(targetBuildId: string | null): boolean {
    try {
      const rawAt = window.sessionStorage?.getItem(RELOAD_AT_KEY);
      if (!rawAt) return true;
      const lastAt = Number(rawAt);
      if (!Number.isFinite(lastAt)) return true;

      const elapsed = Date.now() - lastAt;
      if (elapsed >= 0 && elapsed < RELOAD_COOLDOWN_MS) {
        return false;
      }
      const lastBuild = window.sessionStorage?.getItem(RELOAD_BUILD_KEY);
      if (
        targetBuildId &&
        lastBuild === targetBuildId &&
        elapsed >= 0 &&
        elapsed < SAME_BUILD_COOLDOWN_MS
      ) {
        return false;
      }
    } catch {
      // sessionStorage unavailable
    }
    return true;
  }

  private performGuardedReload(): void {
    if (this.reloading) return;
    this.reloading = true;
    try {
      window.sessionStorage?.setItem(RELOAD_AT_KEY, String(Date.now()));
      window.sessionStorage?.setItem(RELOAD_BUILD_KEY, this.pendingBuildId || "sw");
    } catch {
      // Ignore storage errors
    }
    window.location.reload();
  }
}

export const pwaUpdater = new PwaUpdateController();

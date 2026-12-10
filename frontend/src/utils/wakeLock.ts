// Screen Wake Lock helper so the tablet stays awake during lessons and Showtime reading.

export function installWakeLock(): () => void {
  let sentinel: WakeLockSentinel | null = null;
  let disposed = false;

  const acquire = async () => {
    if (disposed) return;
    if (typeof navigator === "undefined" || !("wakeLock" in navigator)) return;
    if (document.visibilityState !== "visible") return;
    try {
      sentinel = await navigator.wakeLock.request("screen");
      sentinel.addEventListener("release", () => {
        sentinel = null;
      });
    } catch {
      // Ignore permission / battery-saver rejections silently
    }
  };

  const onVisibilityChange = () => {
    if (document.visibilityState === "visible") {
      void acquire();
    }
  };

  const onFirstGesture = () => {
    void acquire();
  };

  void acquire();
  document.addEventListener("visibilitychange", onVisibilityChange);
  window.addEventListener("pointerdown", onFirstGesture, { once: true, passive: true });

  return () => {
    disposed = true;
    document.removeEventListener("visibilitychange", onVisibilityChange);
    window.removeEventListener("pointerdown", onFirstGesture);
    if (sentinel) {
      sentinel.release().catch(() => undefined);
      sentinel = null;
    }
  };
}

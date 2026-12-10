import React from "react";
import { LogIn, RefreshCw, WifiOff } from "lucide-react";
import type { AuthBounceEvent } from "../api";

interface AuthOverlayProps {
  event: AuthBounceEvent | null;
  onDismissOffline?: () => void;
}

export const AuthOverlay: React.FC<AuthOverlayProps> = ({ event, onDismissOffline }) => {
  if (!event) return null;

  const { loginUrl, offline } = event;

  const handleAction = () => {
    if (loginUrl) {
      window.location.href = loginUrl;
    } else if (offline && onDismissOffline) {
      onDismissOffline();
      window.location.reload();
    } else {
      window.location.reload();
    }
  };

  return (
    <div
      id="auth-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-overlay-title"
      className="fixed inset-0 z-[2147483647] flex items-center justify-center bg-black/55 p-6 backdrop-blur-sm"
    >
      <div className="w-full max-w-sm rounded-3xl border-4 border-[#ffe0b2] bg-[#fffdf8] p-7 text-center shadow-2xl">
        <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-amber-100 text-amber-600">
          {offline ? <WifiOff className="h-8 w-8" /> : <LogIn className="h-8 w-8" />}
        </div>
        <h2 id="auth-overlay-title" className="mb-2 text-2xl font-bold text-[#2a2138]">
          {offline ? "Couldn’t reach ReadQuest" : "Your session expired"}
        </h2>
        <p className="mb-6 text-base leading-relaxed text-[#6b5d7a]">
          {offline
            ? "Check your tablet’s Wi-Fi connection and try again."
            : "Tap Sign in to jump right back into your reading quest."}
        </p>
        <button
          type="button"
          onClick={handleAction}
          className="tactile-btn kid-target flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-[#ff7eb6] to-[#ff9e64] px-6 py-4 text-lg font-bold text-white shadow-lg"
        >
          {offline ? <RefreshCw className="h-5 w-5" /> : <LogIn className="h-5 w-5" />}
          <span>{offline ? "Try Again" : "Sign In"}</span>
        </button>
      </div>
    </div>
  );
};

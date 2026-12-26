import React from "react";
import { LogIn, LogOut, RefreshCw, ShieldAlert, WifiOff } from "lucide-react";
import type { AuthBounceEvent } from "../api";
import type { AuthState } from "../auth";

interface AuthOverlayProps {
  authState: AuthState;
  event: AuthBounceEvent | null;
  onSignIn: () => void;
  onSignOut: () => void;
  onDismissOffline?: () => void;
}

export const AuthOverlay: React.FC<AuthOverlayProps> = ({
  authState,
  event,
  onSignIn,
  onSignOut,
  onDismissOffline,
}) => {
  const mode: "unauthorized" | "signed_out" | "offline" | null =
    authState.enabled && authState.status === "unauthorized"
      ? "unauthorized"
      : event?.kind === "unauthorized"
        ? "unauthorized"
        : authState.enabled && authState.status === "signed_out"
          ? "signed_out"
          : event?.kind === "unauthenticated"
            ? "signed_out"
            : event?.kind === "offline"
              ? "offline"
              : null;

  if (!mode) return null;

  const email = authState.email || event?.email || null;
  const errorMessage = authState.error || event?.message || null;

  const handleOfflineRetry = () => {
    if (onDismissOffline) {
      onDismissOffline();
    }
    window.location.reload();
  };

  if (mode === "unauthorized") {
    return (
      <div
        id="auth-overlay"
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-overlay-title"
        className="fixed inset-0 z-[2147483647] flex items-center justify-center bg-black/55 p-6 backdrop-blur-sm"
      >
        <div className="w-full max-w-sm rounded-3xl border-4 border-[#ffe0b2] bg-[#fffdf8] p-7 text-center shadow-2xl">
          <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-rose-100 text-rose-600">
            <ShieldAlert className="h-8 w-8" />
          </div>
          <h2 id="auth-overlay-title" className="mb-2 text-2xl font-bold text-[#2a2138]">
            Account not authorized
          </h2>
          <p className="mb-6 text-base leading-relaxed text-[#6b5d7a]">
            {email ? (
              <>
                Signed in as <span className="font-bold text-[#2a2138]">{email}</span>, which
                isn’t authorized for ReadQuest.
              </>
            ) : (
              "This Google account isn’t authorized for ReadQuest."
            )}
          </p>
          {errorMessage && (
            <p className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm font-semibold text-rose-700">
              {errorMessage}
            </p>
          )}
          <div className="flex flex-col gap-3">
            {authState.enabled ? (
              <>
                <button
                  type="button"
                  disabled={authState.signingIn}
                  onClick={onSignIn}
                  className="tactile-btn kid-target flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-[#ff7eb6] to-[#ff9e64] px-6 py-4 text-lg font-bold text-white shadow-lg disabled:opacity-60"
                >
                  <LogIn className="h-5 w-5" />
                  <span>{authState.signingIn ? "Opening Google..." : "Switch Google Account"}</span>
                </button>
                <button
                  type="button"
                  disabled={authState.signingIn}
                  onClick={onSignOut}
                  className="tactile-btn flex w-full items-center justify-center gap-2 rounded-2xl border-2 border-stone-200 bg-stone-100 px-6 py-3 text-base font-bold text-stone-700 hover:bg-stone-200 disabled:opacity-60"
                >
                  <LogOut className="h-4 w-4" />
                  <span>Sign Out</span>
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => window.location.reload()}
                className="tactile-btn kid-target flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-[#ff7eb6] to-[#ff9e64] px-6 py-4 text-lg font-bold text-white shadow-lg"
              >
                <RefreshCw className="h-5 w-5" />
                <span>Reload</span>
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  if (mode === "offline") {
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
            <WifiOff className="h-8 w-8" />
          </div>
          <h2 id="auth-overlay-title" className="mb-2 text-2xl font-bold text-[#2a2138]">
            Couldn’t reach ReadQuest
          </h2>
          <p className="mb-6 text-base leading-relaxed text-[#6b5d7a]">
            Check your tablet’s Wi-Fi connection and try again.
          </p>
          <button
            type="button"
            onClick={handleOfflineRetry}
            className="tactile-btn kid-target flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-[#ff7eb6] to-[#ff9e64] px-6 py-4 text-lg font-bold text-white shadow-lg"
          >
            <RefreshCw className="h-5 w-5" />
            <span>Try Again</span>
          </button>
        </div>
      </div>
    );
  }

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
          <LogIn className="h-8 w-8" />
        </div>
        <h2 id="auth-overlay-title" className="mb-2 text-2xl font-bold text-[#2a2138]">
          {authState.enabled ? "Sign in to ReadQuest" : "Your session expired"}
        </h2>
        <p className="mb-6 text-base leading-relaxed text-[#6b5d7a]">
          {authState.enabled
            ? "Sign in with a family Google account to jump into your reading quest."
            : "Tap Sign in to jump right back into your reading quest."}
        </p>
        {errorMessage && (
          <p className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-sm font-semibold text-rose-700">
            {errorMessage}
          </p>
        )}
        <button
          type="button"
          disabled={authState.signingIn}
          onClick={authState.enabled ? onSignIn : () => window.location.reload()}
          className="tactile-btn kid-target flex w-full items-center justify-center gap-2 rounded-2xl bg-gradient-to-r from-[#ff7eb6] to-[#ff9e64] px-6 py-4 text-lg font-bold text-white shadow-lg disabled:opacity-60"
        >
          <LogIn className="h-5 w-5" />
          <span>
            {authState.signingIn
              ? "Signing in..."
              : authState.enabled
                ? "Sign in with Google"
                : "Sign In"}
          </span>
        </button>
      </div>
    </div>
  );
};

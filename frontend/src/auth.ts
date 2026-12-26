import { getApps, initializeApp, type FirebaseApp } from "firebase/app";
import {
  browserLocalPersistence,
  getAuth,
  getRedirectResult,
  GoogleAuthProvider,
  onIdTokenChanged,
  setPersistence,
  signInWithPopup,
  signInWithRedirect,
  signOut as firebaseSignOut,
  type Auth,
} from "firebase/auth";
import { firebaseConfig } from "./firebase-config";

export type AuthStatus = "loading" | "signed_out" | "unauthorized" | "signed_in";

export interface AuthState {
  status: AuthStatus;
  enabled: boolean;
  email: string | null;
  displayName: string | null;
  error: string | null;
  signingIn: boolean;
  sessionSynced: boolean;
}

export interface SessionSyncResult {
  ok: boolean;
  status: number;
  email: string | null;
  detail?: string;
}

type AuthStateListener = (state: AuthState) => void;

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "::1", "[::1]"]);
const REDIRECT_FALLBACK_CODES = new Set([
  "auth/popup-blocked",
  "auth/operation-not-supported-in-this-environment",
  "auth/cancelled-popup-request",
]);

export function isFirebaseAuthEnabled(): boolean {
  const rawMode = (import.meta.env.VITE_AUTH_MODE || "").trim().toLowerCase();
  if (rawMode === "none" || rawMode === "off" || rawMode === "disabled") {
    return false;
  }
  if (rawMode === "firebase") {
    return true;
  }
  if (typeof window !== "undefined" && LOCAL_HOSTS.has(window.location.hostname)) {
    return false;
  }
  return true;
}

let firebaseApp: FirebaseApp | null = null;
let firebaseAuth: Auth | null = null;
let googleProvider: GoogleAuthProvider | null = null;
let initialized = false;
let redirectResultPromise: Promise<void> | null = null;
let authEventSeq = 0;
let lastSyncedToken: string | null = null;
let inFlightSync: { token: string; promise: Promise<SessionSyncResult> } | null = null;

const listeners = new Set<AuthStateListener>();

let currentState: AuthState = isFirebaseAuthEnabled()
  ? {
      status: "loading",
      enabled: true,
      email: null,
      displayName: null,
      error: null,
      signingIn: false,
      sessionSynced: false,
    }
  : {
      status: "signed_in",
      enabled: false,
      email: null,
      displayName: null,
      error: null,
      signingIn: false,
      sessionSynced: true,
    };

function updateState(patch: Partial<AuthState>): void {
  const next: AuthState = { ...currentState, ...patch };
  if (
    next.status === currentState.status &&
    next.enabled === currentState.enabled &&
    next.email === currentState.email &&
    next.displayName === currentState.displayName &&
    next.error === currentState.error &&
    next.signingIn === currentState.signingIn &&
    next.sessionSynced === currentState.sessionSynced
  ) {
    return;
  }
  currentState = next;
  for (const listener of listeners) {
    listener(currentState);
  }
}

function getFirebaseAuth(): Auth | null {
  if (!isFirebaseAuthEnabled()) return null;
  if (!firebaseAuth) {
    firebaseApp = getApps()[0] ?? initializeApp(firebaseConfig);
    firebaseAuth = getAuth(firebaseApp);
    googleProvider = new GoogleAuthProvider();
    googleProvider.setCustomParameters({ prompt: "select_account" });
  }
  return firebaseAuth;
}

function formatAuthError(err: unknown): string {
  const code =
    typeof err === "object" && err !== null && "code" in err
      ? String((err as { code?: unknown }).code || "")
      : "";
  switch (code) {
    case "auth/network-request-failed":
      return "Couldn’t reach Google Sign-In. Check your Wi-Fi and try again.";
    case "auth/unauthorized-domain":
      return "This domain isn’t enabled for Firebase Sign-In yet.";
    case "auth/user-disabled":
      return "This account has been disabled.";
    default:
      if (code) return `Sign-in failed (${code}). Please try again.`;
      return err instanceof Error && err.message ? err.message : "Sign-in failed. Please try again.";
  }
}

async function postSessionCookie(token: string, fallbackEmail: string | null): Promise<SessionSyncResult> {
  try {
    const response = await fetch("/api/auth/session", {
      method: "POST",
      cache: "no-store",
      credentials: "same-origin",
      headers: {
        Authorization: `Bearer ${token}`,
      },
    });
    const body = (await response.json().catch(() => null)) as
      | { ok?: boolean; email?: string; detail?: string }
      | null;
    const email = typeof body?.email === "string" && body.email ? body.email : fallbackEmail;

    if (response.ok) {
      lastSyncedToken = token;
      return { ok: true, status: response.status, email };
    }
    if (response.status === 401) {
      lastSyncedToken = null;
    }
    return {
      ok: false,
      status: response.status,
      email,
      detail: typeof body?.detail === "string" ? body.detail : undefined,
    };
  } catch {
    return { ok: false, status: 0, email: fallbackEmail };
  }
}

function ensureInitialized(): void {
  if (initialized || !isFirebaseAuthEnabled()) return;
  initialized = true;

  const auth = getFirebaseAuth();
  if (!auth) return;

  void setPersistence(auth, browserLocalPersistence).catch(() => undefined);

  redirectResultPromise = getRedirectResult(auth)
    .then(() => undefined)
    .catch((err) => {
      const code =
        typeof err === "object" && err !== null && "code" in err
          ? String((err as { code?: unknown }).code || "")
          : "";
      if (code && code !== "auth/popup-closed-by-user") {
        updateState({ signingIn: false, error: formatAuthError(err) });
      }
    });

  onIdTokenChanged(auth, (user) => {
    const seq = ++authEventSeq;

    void (async () => {
      if (!user) {
        if (redirectResultPromise) {
          await redirectResultPromise;
          if (seq !== authEventSeq) return;
          if (auth.currentUser) return;
        }
        lastSyncedToken = null;
        inFlightSync = null;
        updateState({
          status: "signed_out",
          email: null,
          displayName: null,
          signingIn: false,
          sessionSynced: false,
        });
        return;
      }

      let sync = await syncSessionCookie(false);
      if (seq !== authEventSeq) return;

      if (sync.status === 401) {
        sync = await syncSessionCookie(true);
        if (seq !== authEventSeq) return;
      }

      if (sync.ok) {
        updateState({
          status: "signed_in",
          email: sync.email ?? user.email,
          displayName: user.displayName,
          error: null,
          signingIn: false,
          sessionSynced: true,
        });
        return;
      }

      if (sync.status === 403) {
        updateState({
          status: "unauthorized",
          email: sync.email ?? user.email,
          displayName: user.displayName,
          error: null,
          signingIn: false,
          sessionSynced: false,
        });
        return;
      }

      if (sync.status === 401) {
        updateState({
          status: "signed_out",
          email: null,
          displayName: null,
          error: "Your session expired. Please sign in again.",
          signingIn: false,
          sessionSynced: false,
        });
        return;
      }

      // Transient cold-start / network error: retry once briefly before settling
      await new Promise<void>((resolve) => {
        window.setTimeout(resolve, 1200);
      });
      if (seq !== authEventSeq) return;

      const retry = await syncSessionCookie(false);
      if (seq !== authEventSeq) return;

      if (retry.ok) {
        updateState({
          status: "signed_in",
          email: retry.email ?? user.email,
          displayName: user.displayName,
          error: null,
          signingIn: false,
          sessionSynced: true,
        });
      } else if (retry.status === 403) {
        updateState({
          status: "unauthorized",
          email: retry.email ?? user.email,
          displayName: user.displayName,
          error: null,
          signingIn: false,
          sessionSynced: false,
        });
      } else {
        // Stay signed_in when offline so cached views/offline handling work cleanly;
        // the online listener and apiFetch retry will sync __session when back online.
        updateState({
          status: "signed_in",
          email: user.email,
          displayName: user.displayName,
          error: null,
          signingIn: false,
          sessionSynced: false,
        });
      }
    })();
  });

  if (typeof window !== "undefined") {
    window.addEventListener("online", () => {
      if (auth.currentUser && !currentState.sessionSynced) {
        void syncSessionCookie(false).then((res) => {
          if (res.ok && auth.currentUser) {
            updateState({ sessionSynced: true, status: "signed_in", error: null });
          } else if (res.status === 403) {
            updateState({
              status: "unauthorized",
              email: res.email ?? auth.currentUser?.email ?? null,
              sessionSynced: false,
            });
          }
        });
      }
    });
  }
}

export function getAuthState(): AuthState {
  ensureInitialized();
  return currentState;
}

export function subscribeAuthState(listener: AuthStateListener): () => void {
  ensureInitialized();
  listeners.add(listener);
  listener(currentState);
  return () => {
    listeners.delete(listener);
  };
}

export async function getAuthToken(forceRefresh = false): Promise<string | null> {
  if (!isFirebaseAuthEnabled()) return null;
  ensureInitialized();
  const auth = getFirebaseAuth();
  if (!auth) return null;

  await auth.authStateReady();
  const user = auth.currentUser;
  if (!user) return null;

  try {
    return await user.getIdToken(forceRefresh);
  } catch {
    return null;
  }
}

export async function syncSessionCookie(forceRefresh = false): Promise<SessionSyncResult> {
  if (!isFirebaseAuthEnabled()) {
    return { ok: true, status: 200, email: null };
  }
  ensureInitialized();
  const auth = getFirebaseAuth();
  if (!auth) {
    return { ok: false, status: 401, email: null };
  }

  await auth.authStateReady();
  const user = auth.currentUser;
  if (!user) {
    return { ok: false, status: 401, email: null };
  }

  let token: string;
  try {
    token = await user.getIdToken(forceRefresh);
  } catch {
    return { ok: false, status: 401, email: user.email };
  }

  if (!forceRefresh && lastSyncedToken === token && currentState.sessionSynced) {
    return { ok: true, status: 200, email: user.email };
  }

  if (inFlightSync && inFlightSync.token === token) {
    return inFlightSync.promise;
  }

  const promise = postSessionCookie(token, user.email).finally(() => {
    if (inFlightSync?.token === token) {
      inFlightSync = null;
    }
  });
  inFlightSync = { token, promise };

  const result = await promise;
  if (result.ok) {
    updateState({ sessionSynced: true });
  }
  return result;
}

export async function signInWithGoogle(): Promise<void> {
  if (!isFirebaseAuthEnabled()) return;
  ensureInitialized();
  const auth = getFirebaseAuth();
  if (!auth || !googleProvider) return;

  updateState({ signingIn: true, error: null });

  try {
    await signInWithPopup(auth, googleProvider);
  } catch (err) {
    const code =
      typeof err === "object" && err !== null && "code" in err
        ? String((err as { code?: unknown }).code || "")
        : "";

    if (REDIRECT_FALLBACK_CODES.has(code)) {
      try {
        await signInWithRedirect(auth, googleProvider);
        return;
      } catch (redirectErr) {
        updateState({ signingIn: false, error: formatAuthError(redirectErr) });
        return;
      }
    }

    if (code === "auth/popup-closed-by-user") {
      updateState({ signingIn: false });
      return;
    }

    updateState({ signingIn: false, error: formatAuthError(err) });
  }
}

export async function signOutUser(): Promise<void> {
  lastSyncedToken = null;
  inFlightSync = null;

  await fetch("/api/auth/logout", {
    method: "POST",
    cache: "no-store",
    credentials: "same-origin",
  }).catch(() => undefined);

  if (!isFirebaseAuthEnabled()) return;
  ensureInitialized();
  const auth = getFirebaseAuth();
  if (auth) {
    await firebaseSignOut(auth).catch(() => undefined);
  }

  updateState({
    status: "signed_out",
    email: null,
    displayName: null,
    error: null,
    signingIn: false,
    sessionSynced: false,
  });
}

export function markUnauthorized(email?: string | null): void {
  if (!isFirebaseAuthEnabled()) return;
  updateState({
    status: "unauthorized",
    email: email ?? currentState.email,
    error: null,
    signingIn: false,
    sessionSynced: false,
  });
}

export function markAuthRequired(message?: string | null): void {
  if (!isFirebaseAuthEnabled()) return;
  lastSyncedToken = null;
  updateState({
    status: "signed_out",
    error: message ?? null,
    signingIn: false,
    sessionSynced: false,
  });
}

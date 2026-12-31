import {
  getAuthState,
  getAuthToken,
  isFirebaseAuthEnabled,
  markAuthRequired,
  markUnauthorized,
  syncSessionCookie,
} from "./auth";
import type {
  AudioClipUploadResponse,
  BookDetail,
  BookSummary,
  CreateProfileRequest,
  JudgmentRecord,
  LabOverviewResponse,
  LessonCompleteRequest,
  LessonCompleteResponse,
  LessonStartResponse,
  MapResponse,
  PlacementCompleteResponse,
  PlacementOverviewResponse,
  PlacementSession,
  PlacementTurnResponse,
  Profile,
  ShowtimePageRequest,
  SkillState,
  SoloGameType,
  SoloHubResponse,
  SoloSessionCompleteRequest,
  SoloSessionCompleteResponse,
  SoloSessionStartResponse,
  SrsCompleteRequest,
  SrsCompleteResponse,
  SrsDeckResponse,
  SrsLabResponse,
  SrsReviewRequest,
  SrsRewardRecord,
  SrsUpsertCardRequest,
  TrialRequest,
  TrialResponse,
  UiEventPayload,
  UpdateProfileRequest,
} from "./types";

export interface AuthBounceEvent {
  kind: "unauthenticated" | "unauthorized" | "offline";
  email?: string | null;
  message?: string | null;
  offline: boolean;
}

type AuthListener = (event: AuthBounceEvent) => void;
const authListeners = new Set<AuthListener>();
let swListenerAttached = false;

export class AuthBouncedError extends Error {
  kind: "unauthenticated" | "unauthorized";
  email: string | null;
  constructor(kind: "unauthenticated" | "unauthorized", email: string | null = null) {
    super(
      kind === "unauthorized"
        ? "Account not authorized for ReadQuest"
        : "Session expired — authentication required"
    );
    this.name = "AuthBouncedError";
    this.kind = kind;
    this.email = email;
  }
}

function emitAuthBounce(event: AuthBounceEvent): void {
  for (const listener of authListeners) {
    listener(event);
  }
}

async function handleSwAuthBounce(status: number): Promise<void> {
  if (status === 403) {
    const email = getAuthState().email;
    markUnauthorized(email);
    emitAuthBounce({ kind: "unauthorized", email, offline: false });
    return;
  }

  if (isFirebaseAuthEnabled()) {
    const synced = await syncSessionCookie(true);
    if (synced.ok) {
      return;
    }
    if (synced.status === 403) {
      markUnauthorized(synced.email);
      emitAuthBounce({ kind: "unauthorized", email: synced.email, offline: false });
      return;
    }
    markAuthRequired("Your session expired. Please sign in again.");
  }

  emitAuthBounce({ kind: "unauthenticated", offline: false });
}

export function subscribeAuthBounce(listener: AuthListener): () => void {
  authListeners.add(listener);
  if (!swListenerAttached && typeof navigator !== "undefined" && navigator.serviceWorker) {
    swListenerAttached = true;
    try {
      navigator.serviceWorker.addEventListener("message", (event: MessageEvent) => {
        const data = event.data as { type?: string; status?: number } | null;
        if (data?.type === "auth-bounce") {
          void handleSwAuthBounce(typeof data.status === "number" ? data.status : 401);
        }
      });
    } catch {
      // Service worker messaging unsupported
    }
  }
  return () => {
    authListeners.delete(listener);
  };
}

async function parseErrorEmail(response: Response): Promise<string | null> {
  try {
    const body = (await response.clone().json()) as { email?: unknown } | null;
    if (body && typeof body.email === "string" && body.email) {
      return body.email;
    }
  } catch {
    // Non-JSON error body
  }
  return getAuthState().email;
}

async function buildFetchInit(init: RequestInit, token: string | null): Promise<RequestInit> {
  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  return {
    cache: "no-store",
    credentials: "same-origin",
    ...init,
    headers,
  };
}

async function apiFetch<T>(
  input: string,
  init: RequestInit = {},
  options: { reportOffline?: boolean } = { reportOffline: true }
): Promise<T> {
  const firebaseEnabled = isFirebaseAuthEnabled();
  const initialToken = firebaseEnabled ? await getAuthToken(false) : null;

  let response: Response;
  try {
    response = await fetch(input, await buildFetchInit(init, initialToken));
  } catch (err) {
    if (options.reportOffline !== false) {
      emitAuthBounce({ kind: "offline", offline: true });
    }
    throw err;
  }

  if (response.status === 401 && firebaseEnabled) {
    const refreshedToken = await getAuthToken(true);
    if (refreshedToken) {
      const syncResult = await syncSessionCookie(false);
      if (syncResult.status === 403) {
        markUnauthorized(syncResult.email);
        emitAuthBounce({
          kind: "unauthorized",
          email: syncResult.email,
          offline: false,
        });
        throw new AuthBouncedError("unauthorized", syncResult.email);
      }

      try {
        response = await fetch(input, await buildFetchInit(init, refreshedToken));
      } catch (err) {
        if (options.reportOffline !== false) {
          emitAuthBounce({ kind: "offline", offline: true });
        }
        throw err;
      }
    }
  }

  if (response.status === 401) {
    markAuthRequired("Your session expired. Please sign in again.");
    emitAuthBounce({ kind: "unauthenticated", offline: false });
    throw new AuthBouncedError("unauthenticated");
  }

  if (response.status === 403) {
    const email = await parseErrorEmail(response);
    markUnauthorized(email);
    emitAuthBounce({ kind: "unauthorized", email, offline: false });
    throw new AuthBouncedError("unauthorized", email);
  }

  if (!response.ok) {
    const text = await response.text().catch(() => "");
    throw new Error(`HTTP ${response.status}: ${text || response.statusText}`);
  }

  return (await response.json()) as T;
}

export async function getHealth(): Promise<{ ok: boolean; version: string }> {
  return apiFetch("/api/health");
}

export async function getProfiles(): Promise<Profile[]> {
  const data = await apiFetch<{ profiles: Profile[] }>("/api/profiles");
  return data.profiles ?? [];
}

export async function updateCompanion(
  childId: string,
  avatarId: string,
  equippedProps: string[]
): Promise<Profile> {
  const data = await apiFetch<Profile | { profile: Profile }>(
    `/api/profiles/${encodeURIComponent(childId)}/companion`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ avatar_id: avatarId, equipped_props: equippedProps }),
    }
  );
  return "profile" in data ? data.profile : data;
}

export async function getMap(childId: string): Promise<MapResponse> {
  return apiFetch<MapResponse>(`/api/profiles/${encodeURIComponent(childId)}/map`);
}

export async function startLesson(
  childId: string,
  nodeId: string,
  options?: { resume?: boolean }
): Promise<LessonStartResponse> {
  return apiFetch<LessonStartResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/lessons/${encodeURIComponent(nodeId)}/start`,
    options
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(options),
        }
      : { method: "POST" }
  );
}

export async function recordTrial(
  childId: string,
  payload: TrialRequest
): Promise<TrialResponse> {
  return apiFetch<TrialResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/trials`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { reportOffline: false }
  );
}

export async function completeLesson(
  childId: string,
  nodeId: string,
  sessionIdOrPayload: string | LessonCompleteRequest,
  extra?: Omit<LessonCompleteRequest, "session_id">
): Promise<LessonCompleteResponse> {
  const payload: LessonCompleteRequest =
    typeof sessionIdOrPayload === "string"
      ? { session_id: sessionIdOrPayload, ...extra }
      : sessionIdOrPayload;
  return apiFetch<LessonCompleteResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/lessons/${encodeURIComponent(nodeId)}/complete`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export async function recordShowtimePage(
  childId: string,
  bookId: string,
  payload: ShowtimePageRequest
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(
    `/api/profiles/${encodeURIComponent(childId)}/showtime/${encodeURIComponent(bookId)}/page`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { reportOffline: false }
  );
}

export async function uploadAudioClip(
  childId: string,
  formData: FormData
): Promise<AudioClipUploadResponse> {
  return apiFetch<AudioClipUploadResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/audio/clips`,
    {
      method: "POST",
      body: formData,
    },
    { reportOffline: false }
  );
}

export async function uploadSessionSnapshot(
  childId: string,
  formData: FormData
): Promise<import("./types").SessionSnapshotUploadResponse> {
  return apiFetch<import("./types").SessionSnapshotUploadResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/audio/snapshots`,
    {
      method: "POST",
      body: formData,
    },
    { reportOffline: false }
  );
}

export async function getBooks(childId: string): Promise<BookSummary[]> {
  const data = await apiFetch<BookSummary[] | { books: BookSummary[] }>(
    `/api/profiles/${encodeURIComponent(childId)}/books`
  );
  return Array.isArray(data) ? data : (data.books ?? []);
}

export async function getBook(bookId: string, childId?: string): Promise<BookDetail> {
  const qs = childId ? `?child_id=${encodeURIComponent(childId)}` : "";
  const data = await apiFetch<BookDetail | { book: BookDetail }>(
    `/api/books/${encodeURIComponent(bookId)}${qs}`
  );
  return "book" in data ? data.book : data;
}

export async function placeSticker(
  childId: string,
  rewardId: string,
  placedX: number,
  placedY: number
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(
    `/api/profiles/${encodeURIComponent(childId)}/stickers/place`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        reward_id: rewardId,
        placed_x: placedX,
        placed_y: placedY,
      }),
    },
    { reportOffline: false }
  );
}

export interface DynamicStatusResponse {
  child_id: string;
  auto_generation_enabled: boolean;
  interests: string;
  cast_memory: string[];
  counts: {
    silly_unseen: number;
    door_unseen: number;
    chain_unseen: number;
    book_unseen: number;
    sticker_uncollected: number;
    background_count: number;
  };
  backgrounds: Array<{ id: string; label: string; url: string }>;
  updated_at?: string;
}

export async function getDynamicStatus(childId: string): Promise<DynamicStatusResponse> {
  return apiFetch<DynamicStatusResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/dynamic/status`,
    undefined,
    { reportOffline: false }
  );
}

export async function updateDynamicInterests(
  childId: string,
  interests: string
): Promise<DynamicStatusResponse> {
  return apiFetch<DynamicStatusResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/dynamic/interests`,
    {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ interests }),
    }
  );
}

export async function triggerDynamicRefill(
  childId: string
): Promise<{ ok: boolean; queued: boolean; reason?: string }> {
  return apiFetch<{ ok: boolean; queued: boolean; reason?: string }>(
    `/api/profiles/${encodeURIComponent(childId)}/dynamic/refill`,
    { method: "POST" }
  );
}

export async function getLabOverview(childId: string): Promise<LabOverviewResponse> {
  return apiFetch<LabOverviewResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/lab/overview`
  );
}

export async function runLabJudge(childId: string): Promise<JudgmentRecord> {
  const data = await apiFetch<JudgmentRecord | { judgment: JudgmentRecord }>(
    `/api/profiles/${encodeURIComponent(childId)}/lab/judge`,
    { method: "POST" }
  );
  return "judgment" in data ? data.judgment : data;
}

export async function updateLabClip(
  childId: string,
  clipId: string,
  payload: {
    human_label_text: string;
    adult_verdict: "got_it" | "helped" | "tricky" | "missed";
  }
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(
    `/api/profiles/${encodeURIComponent(childId)}/lab/clips/${encodeURIComponent(clipId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export async function updateLabSkill(
  childId: string,
  skillId: string,
  payload: {
    scaffold_level?: number;
    extra_rep_weight?: number;
    unlock_node_id?: string;
    unlock_all?: boolean;
  }
): Promise<{ ok: boolean; skill?: SkillState }> {
  return apiFetch<{ ok: boolean; skill?: SkillState }>(
    `/api/profiles/${encodeURIComponent(childId)}/lab/skills/${encodeURIComponent(skillId)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export function getExportJsonlUrl(childId: string): string {
  return `/api/profiles/${encodeURIComponent(childId)}/lab/export.jsonl`;
}

export async function getSrsDeck(childId: string): Promise<SrsDeckResponse> {
  return apiFetch<SrsDeckResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/deck`
  );
}

export async function submitSrsReview(
  childId: string,
  payload: SrsReviewRequest
): Promise<{ ok: boolean }> {
  return apiFetch<{ ok: boolean }>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/review`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { reportOffline: false }
  );
}

export async function completeSrsRound(
  childId: string,
  payload: SrsCompleteRequest
): Promise<SrsCompleteResponse> {
  return apiFetch<SrsCompleteResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/complete`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export async function refreshSrsPlan(childId: string): Promise<SrsDeckResponse> {
  return apiFetch<SrsDeckResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/plan/refresh`,
    { method: "POST" }
  );
}

export async function getSrsLab(childId: string): Promise<SrsLabResponse> {
  return apiFetch<SrsLabResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/lab`
  );
}

export async function upsertSrsCard(
  childId: string,
  payload: SrsUpsertCardRequest
): Promise<{ ok: boolean; card_id?: string }> {
  return apiFetch<{ ok: boolean; card_id?: string }>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/cards`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
}

export async function startSrsReward(
  childId: string,
  sessionId: string,
  words: string[]
): Promise<SrsRewardRecord> {
  return apiFetch<SrsRewardRecord>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/reward/start`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, words }),
    },
    { reportOffline: false }
  );
}

export async function getSrsReward(
  childId: string,
  rewardId: string
): Promise<SrsRewardRecord> {
  return apiFetch<SrsRewardRecord>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/rewards/${encodeURIComponent(rewardId)}`,
    {},
    { reportOffline: false }
  );
}

export async function listSrsRewards(
  childId: string
): Promise<{ rewards: SrsRewardRecord[] }> {
  return apiFetch<{ rewards: SrsRewardRecord[] }>(
    `/api/profiles/${encodeURIComponent(childId)}/srs/rewards`,
    {},
    { reportOffline: false }
  );
}

export async function postUiEvents(
  childId: string,
  events: UiEventPayload[]
): Promise<{ ok: boolean; inserted?: number }> {
  return apiFetch<{ ok: boolean; inserted?: number }>(
    `/api/profiles/${encodeURIComponent(childId)}/events`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ events }),
      keepalive: true,
    },
    { reportOffline: false }
  );
}

export async function getSoloHub(childId: string): Promise<SoloHubResponse> {
  return apiFetch<SoloHubResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/solo/hub`
  );
}

export async function startSoloSession(
  childId: string,
  gameType: SoloGameType
): Promise<SoloSessionStartResponse> {
  return apiFetch<SoloSessionStartResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/solo/sessions/start`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ game_type: gameType }),
    }
  );
}

export async function completeSoloSession(
  childId: string,
  sessionId: string,
  payload: SoloSessionCompleteRequest
): Promise<SoloSessionCompleteResponse> {
  return apiFetch<SoloSessionCompleteResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/solo/sessions/${encodeURIComponent(sessionId)}/complete`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
    { reportOffline: false }
  );
}

export async function createProfile(payload: CreateProfileRequest): Promise<Profile> {
  const data = await apiFetch<{ profile: Profile }>("/api/profiles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return data.profile;
}

export async function updateProfile(
  childId: string,
  payload: UpdateProfileRequest
): Promise<Profile> {
  const data = await apiFetch<{ profile: Profile }>(
    `/api/profiles/${encodeURIComponent(childId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  return data.profile;
}

export async function getPlacement(childId: string): Promise<PlacementOverviewResponse> {
  return apiFetch<PlacementOverviewResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/placement`
  );
}

export async function startPlacement(
  childId: string,
  options?: { starting_hint?: string; target_turns?: number; restart?: boolean }
): Promise<PlacementSession> {
  return apiFetch<PlacementSession>(
    `/api/profiles/${encodeURIComponent(childId)}/placement/start`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(options ?? {}),
    }
  );
}

export async function submitPlacementTurn(
  childId: string,
  sessionId: string,
  formData: FormData
): Promise<PlacementTurnResponse> {
  return apiFetch<PlacementTurnResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/placement/${encodeURIComponent(sessionId)}/turns`,
    {
      method: "POST",
      body: formData,
    }
  );
}

export async function completePlacement(
  childId: string,
  sessionId: string,
  applyToProfile = true
): Promise<PlacementCompleteResponse> {
  return apiFetch<PlacementCompleteResponse>(
    `/api/profiles/${encodeURIComponent(childId)}/placement/${encodeURIComponent(sessionId)}/complete`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ apply_to_profile: applyToProfile }),
    }
  );
}

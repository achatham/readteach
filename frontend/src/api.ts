import type {
  AudioClipUploadResponse,
  BookDetail,
  BookSummary,
  JudgmentRecord,
  LabOverviewResponse,
  LessonCompleteRequest,
  LessonCompleteResponse,
  LessonStartResponse,
  MapResponse,
  Profile,
  ReadingCheckResult,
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
} from "./types";

export interface AuthBounceEvent {
  loginUrl: string | null;
  offline: boolean;
}

type AuthListener = (event: AuthBounceEvent) => void;
const authListeners = new Set<AuthListener>();
let swListenerAttached = false;

export class AuthBouncedError extends Error {
  loginUrl: string | null;
  constructor(loginUrl: string | null) {
    super("Session expired — authentication required");
    this.name = "AuthBouncedError";
    this.loginUrl = loginUrl;
  }
}

export function withReturn(loginUrl: string): string {
  try {
    const u = new URL(loginUrl, window.location.origin);
    u.searchParams.set("rd", window.location.href);
    return u.toString();
  } catch {
    return loginUrl;
  }
}

/**
 * Synchronous, body-free check matching storyteller's auth.js:
 * 1) Cross-origin redirect (r.redirected -> r.url)
 * 2) 401/403 + X-Auth-Login header (with ?rd= set to current location)
 */
export function loginUrlFor(r: Response | null | undefined): string | null {
  if (!r) return null;
  if (r.redirected) return r.url || null;
  if (r.status !== 401 && r.status !== 403) return null;
  try {
    const header = r.headers?.get("X-Auth-Login");
    return header ? withReturn(header) : null;
  } catch {
    return null;
  }
}

function emitAuthBounce(event: AuthBounceEvent): void {
  for (const listener of authListeners) {
    listener(event);
  }
}

export function subscribeAuthBounce(listener: AuthListener): () => void {
  authListeners.add(listener);
  if (!swListenerAttached && typeof navigator !== "undefined" && navigator.serviceWorker) {
    swListenerAttached = true;
    try {
      navigator.serviceWorker.addEventListener("message", (event: MessageEvent) => {
        const data = event.data as { type?: string; loginUrl?: string | null } | null;
        if (data?.type === "auth-bounce") {
          const url = data.loginUrl ? withReturn(data.loginUrl) : null;
          emitAuthBounce({ loginUrl: url, offline: false });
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

export function bounced(r: Response): boolean {
  const login = loginUrlFor(r);
  if (login) {
    emitAuthBounce({ loginUrl: login, offline: false });
    return true;
  }
  return false;
}

async function apiFetch<T>(
  input: string,
  init: RequestInit = {},
  options: { reportOffline?: boolean } = { reportOffline: true }
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(input, {
      cache: "no-store",
      credentials: "same-origin",
      ...init,
    });
  } catch (err) {
    if (options.reportOffline !== false) {
      emitAuthBounce({ loginUrl: null, offline: true });
    }
    throw err;
  }

  if (bounced(response)) {
    throw new AuthBouncedError(loginUrlFor(response));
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

export async function transcribeLabClip(
  childId: string,
  clipId: string
): Promise<{
  ok: boolean;
  clip_id: string;
  auto_transcript: string;
  reading_check?: ReadingCheckResult | null;
  transcript_status: string;
  transcript_model: string;
}> {
  return apiFetch(
    `/api/profiles/${encodeURIComponent(childId)}/lab/clips/${encodeURIComponent(clipId)}/transcribe`,
    { method: "POST" }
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

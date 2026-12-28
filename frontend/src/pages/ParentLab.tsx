import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  ArrowLeft,
  Brain,
  Check,
  Download,
  Gem,
  Layers,
  LockOpen,
  LogOut,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  UserPlus,
  Volume2,
  X,
} from "lucide-react";
import {
  createProfile,
  getExportJsonlUrl,
  getLabOverview,
  getSrsLab,
  refreshSrsPlan,
  runLabJudge,
  updateLabClip,
  updateLabSkill,
  upsertSrsCard,
} from "../api";
import { MicTestCard } from "../components/MicTestCard";
import type {
  AudioClipRecord,
  LabOverviewResponse,
  MapNode,
  Profile,
  SkillState,
  SrsCardOverview,
  SrsLabResponse,
} from "../types";
import { PhonicsWord, buildFallbackPhonicsWord } from "../components/PhonicsWord";
import { SKILL_PREVIEW_WORDS } from "../phonics/graphemeConfig";

interface ParentLabProps {
  childId: string;
  profiles: Profile[];
  nodes: MapNode[];
  authEmail?: string | null;
  onSignOut?: () => void;
  onSelectProfile: (childId: string) => void;
  onStartPlacement?: () => void;
  onProfileCreated?: (profile: Profile, startPlacement: boolean) => void;
  onBackToMap: () => void;
  onDataMutated: () => void;
}

const SKILL_NAMES: Record<string, string> = {
  cvc_bd: "CVC + b/d Polish",
  sh: "Digraph sh",
  a_e: "Magic-e (a_e)",
  ch: "Digraph ch & sh/ch",
  th: "Digraph th",
  i_e: "Magic-e (i_e)",
  o_e: "Magic-e (o_e & u_e)",
  ck_floss: "ck & Double Endings",
  wh_ng: "Digraphs wh & -ng",
};

const SCAFFOLD_LABELS: Record<number, string> = {
  3: "S3 Full Guides",
  2: "S2 Light Guides",
  1: "S1 Hint Ready",
  0: "S0 Plain Print (Retired)",
};

const SRS_ROLE_LABELS: Record<string, { label: string; style: string }> = {
  warmup: { label: "Warm-up", style: "bg-emerald-100 text-emerald-800" },
  sight_drill: { label: "Sight Word", style: "bg-rose-100 text-rose-800" },
  minimal_pair: { label: "Minimal Pair", style: "bg-purple-100 text-purple-800" },
  cooldown: { label: "Easy Win", style: "bg-sky-100 text-sky-800" },
  target: { label: "Practice", style: "bg-amber-100 text-amber-900" },
};

function getSrsClusterStyle(category: string): string {
  const key = category.toLowerCase();
  if (key.includes("sight")) return "border-rose-200 bg-rose-50 text-rose-800";
  if (key.includes("vowel") || key.includes("magic")) {
    return "border-amber-200 bg-amber-50 text-amber-900";
  }
  if (key.includes("digraph")) return "border-teal-200 bg-teal-50 text-teal-800";
  if (key.includes("reversal") || key.includes("mirror") || key.includes("b/d")) {
    return "border-purple-200 bg-purple-50 text-purple-800";
  }
  return "border-sky-200 bg-sky-50 text-sky-800";
}

type ClipVerdict = "got_it" | "helped" | "tricky" | "missed";

const VALID_VERDICTS: ClipVerdict[] = ["got_it", "helped", "tricky", "missed"];

function normalizeVerdict(v: string | null | undefined): ClipVerdict {
  if (v && VALID_VERDICTS.includes(v as ClipVerdict)) {
    return v as ClipVerdict;
  }
  return "got_it";
}

interface ClipDraft {
  human_label_text: string;
  adult_verdict: ClipVerdict;
  saving: boolean;
  saved: boolean;
}

export const ParentLab: React.FC<ParentLabProps> = ({
  childId,
  profiles,
  nodes,
  authEmail,
  onSignOut,
  onSelectProfile,
  onStartPlacement,
  onProfileCreated,
  onBackToMap,
  onDataMutated,
}) => {
  const [overview, setOverview] = useState<LabOverviewResponse | null>(null);
  const [srsLab, setSrsLab] = useState<SrsLabResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [runningJudge, setRunningJudge] = useState(false);
  const [refreshingSrs, setRefreshingSrs] = useState(false);
  const [newCardWord, setNewCardWord] = useState("");
  const [newCardType, setNewCardType] = useState<"phonics" | "sight">("phonics");
  const [addingCard, setAddingCard] = useState(false);
  const [srsMessage, setSrsMessage] = useState<string | null>(null);
  const [unlockingAll, setUnlockingAll] = useState(false);
  const [busySkill, setBusySkill] = useState<string | null>(null);
  const [clipDrafts, setClipDrafts] = useState<Record<string, ClipDraft>>({});
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Add Child Modal state
  const [addChildOpen, setAddChildOpen] = useState(false);
  const [newChildName, setNewChildName] = useState("");
  const [newChildAge, setNewChildAge] = useState("5");
  const [newChildAccent, setNewChildAccent] = useState("australian");
  const [newChildPronouns, setNewChildPronouns] = useState("he/him");
  const [newChildAvatar, setNewChildAvatar] = useState("gus");
  const [newChildInterests, setNewChildInterests] = useState(
    "dinosaurs, diggers, sharks, cricket, kangaroos, rockets"
  );
  const [creatingChild, setCreatingChild] = useState(false);
  const [createChildError, setCreateChildError] = useState<string | null>(null);

  const handleCreateChild = async (launchPlacement: boolean) => {
    const cleanName = newChildName.trim();
    if (!cleanName) {
      setCreateChildError("Please enter the child's name.");
      return;
    }
    setCreatingChild(true);
    setCreateChildError(null);
    try {
      const parsedAge = Number.parseFloat(newChildAge);
      const created = await createProfile({
        name: cleanName,
        avatar_id: newChildAvatar,
        age_years: Number.isFinite(parsedAge) ? parsedAge : null,
        accent: newChildAccent,
        pronouns: newChildPronouns,
        interests: newChildInterests.trim(),
      });
      setAddChildOpen(false);
      setNewChildName("");
      if (onProfileCreated) {
        onProfileCreated(created, launchPlacement);
      } else {
        onSelectProfile(created.id);
        onDataMutated();
      }
    } catch (err) {
      setCreateChildError(err instanceof Error ? err.message : "Could not create profile");
    } finally {
      setCreatingChild(false);
    }
  };

  const loadOverview = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [data, srsData] = await Promise.all([
        getLabOverview(childId),
        getSrsLab(childId).catch(() => null),
      ]);
      setOverview(data);
      setSrsLab(srsData);
      const nextDrafts: Record<string, ClipDraft> = {};
      for (const clip of data.clips ?? []) {
        nextDrafts[clip.id] = {
          human_label_text: clip.human_label_text ?? "",
          adult_verdict: normalizeVerdict(clip.adult_verdict),
          saving: false,
          saved: false,
        };
      }
      setClipDrafts(nextDrafts);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load Parent Lab");
    } finally {
      setLoading(false);
    }
  }, [childId]);

  useEffect(() => {
    void loadOverview();
  }, [loadOverview]);

  const handleSetScaffold = async (skill: SkillState, level: number) => {
    setBusySkill(skill.skill_id);
    try {
      await updateLabSkill(childId, skill.skill_id, { scaffold_level: level });
      await loadOverview();
      onDataMutated();
    } finally {
      setBusySkill(null);
    }
  };

  const handleSetWeight = async (skill: SkillState, weight: number) => {
    setBusySkill(skill.skill_id);
    try {
      await updateLabSkill(childId, skill.skill_id, { extra_rep_weight: weight });
      await loadOverview();
      onDataMutated();
    } finally {
      setBusySkill(null);
    }
  };

  const handleUnlockNode = async (node: MapNode) => {
    setBusySkill(node.node_id);
    try {
      await updateLabSkill(childId, node.skill_id, { unlock_node_id: node.node_id });
      await loadOverview();
      onDataMutated();
    } finally {
      setBusySkill(null);
    }
  };

  const handleUnlockAllNodes = async () => {
    setUnlockingAll(true);
    try {
      await updateLabSkill(childId, "sh", { unlock_all: true });
      await loadOverview();
      onDataMutated();
    } finally {
      setUnlockingAll(false);
    }
  };

  const handleRunJudge = async () => {
    setRunningJudge(true);
    setErrorMsg(null);
    try {
      await runLabJudge(childId);
      await loadOverview();
      onDataMutated();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Judge run failed");
    } finally {
      setRunningJudge(false);
    }
  };

  const handleRefreshSrsPlan = async () => {
    setRefreshingSrs(true);
    setSrsMessage(null);
    try {
      await refreshSrsPlan(childId);
      const updated = await getSrsLab(childId);
      setSrsLab(updated);
      setSrsMessage("Plan refreshed with Gemini.");
      onDataMutated();
    } catch (err) {
      setSrsMessage(
        err instanceof Error ? err.message : "Could not refresh Smart Review plan"
      );
    } finally {
      setRefreshingSrs(false);
    }
  };

  const handleAddSrsCard = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = newCardWord.trim();
    if (!cleaned || addingCard) return;
    setAddingCard(true);
    setSrsMessage(null);
    try {
      await upsertSrsCard(childId, {
        word: cleaned,
        card_type: newCardType,
        active: true,
      });
      setNewCardWord("");
      const updated = await getSrsLab(childId);
      setSrsLab(updated);
      setSrsMessage(`Added “${cleaned}” (${newCardType}).`);
      onDataMutated();
    } catch (err) {
      setSrsMessage(err instanceof Error ? err.message : "Could not add word");
    } finally {
      setAddingCard(false);
    }
  };

  const handleSaveClip = async (clip: AudioClipRecord) => {
    const draft = clipDrafts[clip.id];
    if (!draft) return;
    setClipDrafts((prev) => ({
      ...prev,
      [clip.id]: { ...draft, saving: true, saved: false },
    }));
    try {
      await updateLabClip(childId, clip.id, {
        human_label_text: draft.human_label_text,
        adult_verdict: draft.adult_verdict,
      });
      setClipDrafts((prev) => ({
        ...prev,
        [clip.id]: { ...draft, saving: false, saved: true },
      }));
    } catch {
      setClipDrafts((prev) => ({
        ...prev,
        [clip.id]: { ...draft, saving: false, saved: false },
      }));
    }
  };

  const latestJudgment = overview?.judgments?.[0] ?? null;
  const srsCardsById = new Map<string, SrsCardOverview>(
    (srsLab?.cards ?? []).map((c) => [c.card_id, c])
  );

  return (
    <div className="safe-area-shell h-full w-full overflow-y-auto scroll-contain bg-[#f6f4f0] text-[#1f2937]">
      {/* Top Studio Header */}
      <header className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-3 border-b border-stone-200 bg-white/95 px-4 py-3 backdrop-blur-md sm:px-6">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onBackToMap}
            className="tactile-btn flex h-12 items-center gap-2 rounded-xl border border-stone-200 bg-stone-100 px-4 font-bold text-stone-800"
          >
            <ArrowLeft className="h-5 w-5" />
            <span>Back to Map</span>
          </button>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-xl font-bold text-stone-900">ReadQuest Parent Lab</h1>
              <span
                className="rounded-md bg-stone-100 px-2 py-0.5 font-mono text-[10px] font-semibold text-stone-500 ring-1 ring-stone-200"
                title={`Build ${typeof __READQUEST_BUILD_ID__ === "string" ? __READQUEST_BUILD_ID__ : "dev"}`}
              >
                {typeof __READQUEST_BUILT_AT__ === "string"
                  ? `Built ${new Date(__READQUEST_BUILT_AT__).toLocaleString(undefined, {
                      month: "short",
                      day: "numeric",
                      hour: "numeric",
                      minute: "2-digit",
                    })}`
                  : "dev"}
                {typeof __READQUEST_BUILD_ID__ === "string" && __READQUEST_BUILD_ID__ !== "dev"
                  ? ` · ${__READQUEST_BUILD_ID__.slice(-8)}`
                  : ""}
              </span>
            </div>
            <p className="text-xs text-stone-500">
              Adaptive Scaffolding, Multimodal Judge & Speech Clip Labeling
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* Profile Selector */}
          <div className="flex flex-wrap items-center rounded-xl border border-stone-200 bg-stone-100 p-1">
            {profiles.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => onSelectProfile(p.id)}
                className={`rounded-lg px-3.5 py-1.5 text-sm font-bold transition-colors ${
                  p.id === childId
                    ? "bg-stone-900 text-white shadow-sm"
                    : "text-stone-600"
                }`}
              >
                {p.name}
              </button>
            ))}
            <button
              type="button"
              data-testid="parent-lab-add-child"
              onClick={() => {
                setCreateChildError(null);
                setAddChildOpen(true);
              }}
              className="ml-1 inline-flex items-center gap-1 rounded-lg bg-sky-600 px-3 py-1.5 text-sm font-bold text-white shadow-sm hover:bg-sky-700"
            >
              <UserPlus className="h-4 w-4" />
              <span>Add Child</span>
            </button>
          </div>

          <a
            href={getExportJsonlUrl(childId)}
            download={`readquest-${childId}-clips.jsonl`}
            className="tactile-btn flex h-11 items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-4 text-sm font-bold text-emerald-800"
          >
            <Download className="h-4 w-4" />
            <span>Export JSONL</span>
          </a>

          {onSignOut && (
            <button
              type="button"
              data-testid="parent-lab-sign-out"
              onClick={onSignOut}
              title={authEmail ? `Signed in as ${authEmail}` : "Sign out"}
              className="tactile-btn flex h-11 items-center gap-1.5 rounded-xl border border-stone-200 bg-stone-100 px-3.5 text-sm font-bold text-stone-700 hover:bg-stone-200"
            >
              <LogOut className="h-4 w-4" />
              <span>Sign out</span>
            </button>
          )}
        </div>
      </header>

      <main className="mx-auto flex max-w-6xl flex-col gap-6 p-4 sm:p-6">
        {errorMsg && (
          <div className="rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-bold text-rose-700">
            {errorMsg}
          </div>
        )}

        <MicTestCard childId={childId} onUploaded={() => void loadOverview()} />

        {loading && !overview ? (
          <div className="rounded-2xl border border-stone-200 bg-white p-8 text-center font-bold text-stone-500">
            Loading telemetry...
          </div>
        ) : overview ? (
          <>
            {/* Placement Test & Child Profile Card */}
            <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-sky-200 bg-gradient-to-r from-sky-50 to-emerald-50 p-5 shadow-sm">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <Sparkles className="h-4 w-4 text-sky-600" />
                  <h2 className="text-base font-bold text-stone-900">
                    {overview.profile.name} — Placement & Profile
                  </h2>
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
                      overview.profile.placement_status === "completed"
                        ? "bg-emerald-100 text-emerald-800"
                        : overview.profile.placement_status === "in_progress"
                        ? "bg-amber-100 text-amber-800"
                        : "bg-sky-100 text-sky-800"
                    }`}
                  >
                    {overview.profile.placement_status === "completed"
                      ? overview.profile.placement_level || "Placed"
                      : overview.profile.placement_status === "in_progress"
                      ? "Placement in progress"
                      : "Needs placement test"}
                  </span>
                  {overview.profile.accent && (
                    <span className="rounded-full bg-white/90 px-2.5 py-0.5 text-xs font-semibold text-stone-700 ring-1 ring-stone-200">
                      {overview.profile.accent.charAt(0).toUpperCase() +
                        overview.profile.accent.slice(1)}{" "}
                      accent
                    </span>
                  )}
                  {overview.profile.age_years != null && (
                    <span className="rounded-full bg-white/90 px-2.5 py-0.5 text-xs font-semibold text-stone-700 ring-1 ring-stone-200">
                      Age {overview.profile.age_years}
                    </span>
                  )}
                </div>
                <p className="mt-1 text-sm text-stone-600">
                  {overview.profile.placement_summary ||
                    "Run an adaptive placement check where the LLM evaluates each recorded sentence and generates the next sentence to pinpoint their reading level."}
                </p>
              </div>
              {onStartPlacement && (
                <button
                  type="button"
                  data-testid="parent-lab-start-placement"
                  onClick={onStartPlacement}
                  className="tactile-btn inline-flex items-center gap-2 rounded-xl bg-sky-600 px-4 py-2.5 text-sm font-bold text-white shadow-sm hover:bg-sky-700"
                >
                  <Sparkles className="h-4 w-4" />
                  <span>
                    {overview.profile.placement_status === "completed"
                      ? "Retake Placement Test"
                      : overview.profile.placement_status === "in_progress"
                      ? "Resume Placement Test"
                      : "Start Placement Test"}
                  </span>
                </button>
              )}
            </section>

            {/* Summary Telemetry + Confusion Matrix */}
            <section className="grid grid-cols-1 gap-4 md:grid-cols-3">
              <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
                <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wider text-stone-400">
                  <Activity className="h-4 w-4 text-sky-500" />
                  <span>Recent Activity</span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-4">
                  <div>
                    <p className="text-3xl font-bold text-stone-900">
                      {overview.recent_trials_count}
                    </p>
                    <p className="text-xs font-bold text-stone-500">Trials Logged</p>
                  </div>
                  <div>
                    <p className="text-3xl font-bold text-amber-600">
                      {overview.hasty_taps_count}
                    </p>
                    <p className="text-xs font-bold text-stone-500">Hasty Taps (&lt;1.2s)</p>
                  </div>
                  <div>
                    <p className="text-2xl font-bold text-fuchsia-600">
                      {overview.solo_stars ?? overview.profile.solo_stars ?? 0}
                    </p>
                    <p className="text-xs font-bold text-stone-500">Rainbow Gems</p>
                  </div>
                  <div>
                    <p className="text-2xl font-bold text-indigo-600">
                      {overview.ui_events_count ?? 0}
                    </p>
                    <p className="text-xs font-bold text-stone-500">UI Events</p>
                  </div>
                </div>
              </div>

              <div className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm md:col-span-2">
                <p className="text-xs font-bold uppercase tracking-wider text-stone-400">
                  Confusion Matrix (Observed Error Pairs)
                </p>
                {overview.confusions.length === 0 ? (
                  <p className="mt-3 text-sm text-stone-500">
                    No recurring error pairs logged yet.
                  </p>
                ) : (
                  <div className="mt-3 flex flex-wrap gap-2">
                    {overview.confusions.map((c) => (
                      <span
                        key={c.pair}
                        className="inline-flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 px-3 py-1.5 text-sm font-bold text-rose-800"
                      >
                        <span>{c.pair}</span>
                        <span className="rounded-full bg-rose-200 px-2 py-0.5 text-xs">
                          {c.count}
                        </span>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            </section>

            {/* Learner Signals & Solo Readiness */}
            <section
              data-testid="learner-signals-section"
              className="rounded-2xl border border-fuchsia-200 bg-white p-5 shadow-sm"
            >
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-fuchsia-100 text-fuchsia-700">
                    <Gem className="h-5 w-5" />
                  </span>
                  <div>
                    <h2 className="text-lg font-bold text-stone-900">
                      Learner Signals &amp; Solo Readiness
                    </h2>
                    <p className="text-xs text-stone-500">
                      Phonetic focus signals curated from Together Neon audio &amp; Solo bursts
                    </p>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center gap-1.5 rounded-xl border border-fuchsia-200 bg-fuchsia-50 px-3 py-1.5 text-xs font-bold text-fuchsia-800">
                    <Gem className="h-3.5 w-3.5" />
                    <span>
                      Solo Gems: {overview.solo_stars ?? overview.profile.solo_stars ?? 0}
                    </span>
                  </span>
                  <span className="rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-bold text-indigo-800">
                    UI Events: {overview.ui_events_count ?? 0}
                  </span>
                </div>
              </div>

              {latestJudgment &&
                (latestJudgment.ready_to_advance !== undefined ||
                  latestJudgment.mastery_rationale) && (
                  <div
                    className={`mb-4 rounded-xl border px-4 py-3 text-xs ${
                      latestJudgment.ready_to_advance
                        ? "border-emerald-200 bg-emerald-50 text-emerald-950"
                        : "border-amber-200 bg-amber-50 text-amber-950"
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase ${
                          latestJudgment.ready_to_advance
                            ? "bg-emerald-600 text-white"
                            : "bg-amber-600 text-white"
                        }`}
                      >
                        {latestJudgment.ready_to_advance
                          ? "Ready to Advance"
                          : "Consolidating Mastery"}
                      </span>
                      {latestJudgment.mastery_rationale && (
                        <span className="font-medium leading-relaxed">
                          {latestJudgment.mastery_rationale}
                        </span>
                      )}
                    </div>
                  </div>
                )}

              {!overview.learner_signals || overview.learner_signals.length === 0 ? (
                <p className="rounded-xl bg-stone-50 p-4 text-sm text-stone-500">
                  No active learner signals tracked yet.
                </p>
              ) : (
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  {overview.learner_signals.map((sig) => {
                    const sevPct = Math.round(
                      Math.max(0, Math.min(1, sig.severity ?? 0)) * 100
                    );
                    const attempts = sig.attempts ?? 0;
                    const correct = sig.correct_count ?? 0;
                    const accPct =
                      attempts > 0 ? Math.round((correct / attempts) * 100) : null;
                    const readiness = sig.readiness_state || "needs_practice";
                    const readinessClass =
                      readiness === "ready_for_retest"
                        ? "bg-emerald-100 text-emerald-800"
                        : readiness === "needs_practice" || readiness === "needs_support"
                          ? "bg-rose-100 text-rose-800"
                          : readiness === "improving"
                            ? "bg-sky-100 text-sky-800"
                            : "bg-amber-100 text-amber-800";

                    return (
                      <div
                        key={sig.signal_key}
                        className="flex flex-col gap-2 rounded-xl border border-stone-200 bg-stone-50/70 p-3.5 text-xs"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="rounded-md bg-purple-100 px-2 py-0.5 font-mono font-bold text-purple-900">
                              {sig.signal_key}
                            </span>
                            {sig.category && (
                              <span className="text-[11px] font-semibold text-stone-500">
                                {sig.category}
                              </span>
                            )}
                          </div>
                          <span
                            className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${readinessClass}`}
                          >
                            {readiness.replace(/_/g, " ")}
                          </span>
                        </div>

                        <div>
                          <div className="mb-1 flex justify-between text-[11px] font-bold text-stone-600">
                            <span>Signal Priority</span>
                            <span>
                              {sevPct}%
                              {accPct !== null
                                ? ` · Acc ${accPct}% (${correct}/${attempts})`
                                : ""}
                              {sig.hasty_count ? ` · Hasty ${sig.hasty_count}` : ""}
                            </span>
                          </div>
                          <div className="h-2 w-full overflow-hidden rounded-full bg-stone-200">
                            <div
                              style={{ width: `${sevPct}%` }}
                              className="h-full rounded-full bg-gradient-to-r from-fuchsia-500 to-amber-400"
                            />
                          </div>
                        </div>

                        {((sig.evidence_words && sig.evidence_words.length > 0) ||
                          (sig.contrast_pairs && sig.contrast_pairs.length > 0)) && (
                          <div className="flex flex-wrap gap-1">
                            {sig.evidence_words?.map((w) => (
                              <span
                                key={`ev-${w}`}
                                className="rounded bg-white px-2 py-0.5 font-mono text-[11px] font-bold text-stone-700 border border-stone-200"
                              >
                                {w}
                              </span>
                            ))}
                            {sig.contrast_pairs?.map((cp) => (
                              <span
                                key={`cp-${cp}`}
                                className="rounded bg-amber-50 px-2 py-0.5 font-mono text-[11px] font-bold text-amber-800 border border-amber-200"
                              >
                                {cp}
                              </span>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>

            {/* Skill Cards & 1-Tap Scaffold Overrides */}
            <section>
              <h2 className="mb-3 text-lg font-bold text-stone-900">
                Skill Mastery & Scaffold Controls
              </h2>
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                {overview.skills.map((skill) => {
                  const masteryPct = Math.round((skill.mastery_score ?? 0) * 100);
                  const accPct =
                    skill.total_trials > 0
                      ? Math.round((skill.correct_trials / skill.total_trials) * 100)
                      : null;
                  const weight = skill.extra_rep_weight ?? 1.0;

                  return (
                    <div
                      key={skill.skill_id}
                      data-skill-card={skill.skill_id}
                      className="flex flex-col gap-3 rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div>
                          <span className="inline-block rounded-md bg-purple-100 px-2 py-0.5 text-xs font-bold text-purple-800">
                            {skill.skill_id}
                          </span>
                          <h3 className="mt-1 text-lg font-bold text-stone-900">
                            {SKILL_NAMES[skill.skill_id] ?? skill.skill_id}
                          </h3>
                        </div>
                        <div className="flex flex-col items-end gap-1.5">
                          <span className="rounded-full bg-amber-100 px-3 py-1 text-xs font-bold text-amber-800">
                            {SCAFFOLD_LABELS[skill.scaffold_level] ?? `S${skill.scaffold_level}`}
                          </span>
                          {SKILL_PREVIEW_WORDS[skill.skill_id] && (
                            <div
                              data-skill-preview={skill.skill_id}
                              className="flex items-center justify-center rounded-xl border border-stone-200 bg-stone-50 px-3 py-0.5"
                              title="Live preview of how this pattern renders across reading & games"
                            >
                              <PhonicsWord
                                wordData={buildFallbackPhonicsWord(
                                  SKILL_PREVIEW_WORDS[skill.skill_id],
                                  skill.scaffold_level
                                )}
                                preset="preview"
                                size="sm"
                                className="!text-xl"
                              />
                            </div>
                          )}
                        </div>
                      </div>

                      {/* Mastery Bar */}
                      <div>
                        <div className="mb-1 flex justify-between text-xs font-bold text-stone-600">
                          <span>Mastery</span>
                          <span>{masteryPct}%</span>
                        </div>
                        <div className="h-3 w-full overflow-hidden rounded-full bg-stone-100">
                          <div
                            style={{ width: `${masteryPct}%` }}
                            className="h-full rounded-full bg-gradient-to-r from-pink-500 to-amber-400 transition-all"
                          />
                        </div>
                      </div>

                      <div className="grid grid-cols-3 gap-2 rounded-xl bg-stone-50 p-2.5 text-center text-xs">
                        <div>
                          <p className="font-bold text-stone-800">
                            {accPct !== null ? `${accPct}%` : "—"}
                          </p>
                          <p className="text-stone-500">
                            Accuracy ({skill.correct_trials}/{skill.total_trials})
                          </p>
                        </div>
                        <div>
                          <p className="font-bold text-stone-800">
                            {skill.median_rt_ms !== null ? `${skill.median_rt_ms} ms` : "—"}
                          </p>
                          <p className="text-stone-500">Median RT</p>
                        </div>
                        <div>
                          <p className="font-bold text-stone-800">{skill.streak}</p>
                          <p className="text-stone-500">Streak</p>
                        </div>
                      </div>

                      {/* 1-Tap Scaffold Override */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-bold text-stone-500">
                          Override Scaffold:
                        </span>
                        <div className="flex gap-1.5">
                          {[3, 2, 1, 0].map((lvl) => (
                            <button
                              key={lvl}
                              type="button"
                              disabled={busySkill === skill.skill_id}
                              onClick={() => void handleSetScaffold(skill, lvl)}
                              className={`h-9 min-w-[44px] rounded-lg border px-2.5 text-xs font-bold ${
                                skill.scaffold_level === lvl
                                  ? "border-stone-900 bg-stone-900 text-white"
                                  : "border-stone-200 bg-stone-50 text-stone-700"
                              }`}
                            >
                              S{lvl}
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* Rep Weight Override */}
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <span className="text-xs font-bold text-stone-500">
                          Rep Weight:
                        </span>
                        <div className="flex gap-1.5">
                          {[1.0, 1.5, 2.0].map((w) => (
                            <button
                              key={w}
                              type="button"
                              disabled={busySkill === skill.skill_id}
                              onClick={() => void handleSetWeight(skill, w)}
                              className={`h-8 rounded-lg border px-2.5 text-xs font-bold ${
                                Math.abs(weight - w) < 0.05
                                  ? "border-purple-600 bg-purple-600 text-white"
                                  : "border-stone-200 bg-stone-50 text-stone-700"
                              }`}
                            >
                              {w.toFixed(1)}x
                            </button>
                          ))}
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            {/* 1-Tap Node Unlocks */}
            <section className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                <h2 className="text-lg font-bold text-stone-900">Map Node Unlocks</h2>
                <button
                  type="button"
                  disabled={unlockingAll}
                  onClick={() => void handleUnlockAllNodes()}
                  className="tactile-btn flex h-10 items-center gap-1.5 rounded-xl bg-purple-600 px-4 text-sm font-bold text-white shadow-sm disabled:opacity-50"
                >
                  <LockOpen className="h-4 w-4" />
                  <span>{unlockingAll ? "Unlocking..." : "Unlock All Nodes"}</span>
                </button>
              </div>
              <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 md:grid-cols-6">
                {nodes.map((node) => {
                  const unlocked = node.status !== "locked";
                  return (
                    <button
                      key={node.node_id}
                      type="button"
                      disabled={unlocked || busySkill === node.node_id}
                      onClick={() => void handleUnlockNode(node)}
                      className={`flex flex-col items-start rounded-xl border p-2.5 text-left text-xs ${
                        node.status === "completed"
                          ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                          : node.status === "unlocked"
                            ? "border-amber-300 bg-amber-50 text-amber-900"
                            : "border-stone-200 bg-stone-50 text-stone-700"
                      }`}
                    >
                      <span className="font-bold">{node.node_id}</span>
                      <span className="truncate w-full text-[11px] opacity-80">
                        {node.title}
                      </span>
                      <span className="mt-1 font-bold uppercase text-[10px]">
                        {node.status === "locked" ? "Tap to Unlock" : node.status}
                      </span>
                    </button>
                  );
                })}
              </div>
            </section>

            {/* Smart Review (LLM Spaced Repetition) */}
            <section
              data-testid="srs-lab-section"
              className="rounded-2xl border border-emerald-200 bg-white p-5 shadow-sm"
            >
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-emerald-100 text-emerald-700">
                    <Layers className="h-6 w-6" />
                  </span>
                  <div>
                    <h2 className="text-lg font-bold text-stone-900">
                      Smart Review (LLM Spaced Repetition)
                    </h2>
                    <p className="text-xs text-stone-500">
                      Gemini-curated word deck, pattern clusters &amp; custom flashcard bank
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  data-testid="srs-refresh-plan-btn"
                  disabled={refreshingSrs}
                  onClick={() => void handleRefreshSrsPlan()}
                  className="tactile-btn flex h-11 items-center gap-2 rounded-xl bg-gradient-to-r from-emerald-600 to-teal-600 px-4 text-sm font-bold text-white shadow disabled:opacity-60"
                >
                  <RefreshCw
                    className={`h-4 w-4 ${refreshingSrs ? "animate-spin" : ""}`}
                  />
                  <span>
                    {refreshingSrs ? "Refreshing..." : "Refresh Plan with Gemini"}
                  </span>
                </button>
              </div>

              {srsMessage && (
                <div className="mb-4 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs font-bold text-emerald-800">
                  {srsMessage}
                </div>
              )}

              {srsLab ? (
                <div className="flex flex-col gap-4">
                  {/* Stats Pills */}
                  <div className="flex flex-wrap gap-2">
                    <span className="rounded-xl border border-stone-200 bg-stone-50 px-3 py-1.5 text-xs font-bold text-stone-700">
                      Active: <span className="text-stone-950">{srsLab.stats.active_cards}</span>
                    </span>
                    <span className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-1.5 text-xs font-bold text-amber-800">
                      Due: <span className="text-amber-950">{srsLab.stats.due_count}</span>
                    </span>
                    <span className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-bold text-rose-700">
                      Leeches: <span className="text-rose-950">{srsLab.stats.leech_count}</span>
                    </span>
                    <span className="rounded-xl border border-sky-200 bg-sky-50 px-3 py-1.5 text-xs font-bold text-sky-800">
                      Total Reviews:{" "}
                      <span className="text-sky-950">{srsLab.stats.total_reviews}</span>
                    </span>
                  </div>

                  {/* Latest Diagnosis + Parent Tip */}
                  {srsLab.latest_plan ? (
                    <div className="flex flex-col gap-3 rounded-2xl border border-emerald-100 bg-emerald-50/40 p-4">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-emerald-800">
                        <span className="font-bold">
                          Plan #{srsLab.latest_plan.id} · {srsLab.latest_plan.model_id}
                        </span>
                        <span>
                          {new Date(srsLab.latest_plan.created_at).toLocaleString()}
                        </span>
                      </div>

                      {srsLab.latest_plan.diagnosis_summary && (
                        <p className="text-sm leading-relaxed text-stone-800">
                          {srsLab.latest_plan.diagnosis_summary}
                        </p>
                      )}

                      {srsLab.latest_plan.parent_tip && (
                        <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-xs text-amber-950">
                          <span className="font-bold uppercase tracking-wide text-amber-800">
                            Parent Tip:{" "}
                          </span>
                          <span>{srsLab.latest_plan.parent_tip}</span>
                        </div>
                      )}

                      {/* Pattern Clusters */}
                      {srsLab.latest_plan.pattern_clusters.length > 0 && (
                        <div>
                          <p className="mb-2 text-xs font-bold uppercase tracking-wider text-stone-500">
                            Pattern Clusters
                          </p>
                          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                            {srsLab.latest_plan.pattern_clusters.map((cluster) => (
                              <div
                                key={cluster.cluster_id}
                                className="rounded-xl border border-stone-200 bg-white p-3 text-xs"
                              >
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span
                                    className={`rounded-md border px-2 py-0.5 text-[10px] font-bold uppercase ${getSrsClusterStyle(
                                      cluster.category
                                    )}`}
                                  >
                                    {cluster.category}
                                  </span>
                                  <span className="font-bold text-stone-900">
                                    {cluster.label}
                                  </span>
                                </div>
                                {cluster.evidence_words.length > 0 && (
                                  <div className="mt-1.5 flex flex-wrap gap-1">
                                    {cluster.evidence_words.map((w) => (
                                      <span
                                        key={w}
                                        className="rounded-md bg-stone-100 px-2 py-0.5 font-mono text-[11px] font-bold text-stone-700"
                                      >
                                        {w}
                                      </span>
                                    ))}
                                  </div>
                                )}
                                {cluster.remediation_strategy && (
                                  <p className="mt-1.5 text-stone-600">
                                    {cluster.remediation_strategy}
                                  </p>
                                )}
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* Planned Deck List */}
                      {srsLab.latest_plan.deck.length > 0 && (
                        <div>
                          <p className="mb-2 text-xs font-bold uppercase tracking-wider text-stone-500">
                            Planned Deck ({srsLab.latest_plan.deck.length} cards)
                          </p>
                          <div className="flex flex-col gap-1.5">
                            {srsLab.latest_plan.deck.map((item, idx) => {
                              const cardMeta = srsCardsById.get(item.card_id);
                              const displayWord =
                                item.word || cardMeta?.word || item.card_id;
                              const roleInfo =
                                SRS_ROLE_LABELS[item.role] ?? SRS_ROLE_LABELS.target;
                              return (
                                <div
                                  key={`${item.card_id}-${idx}`}
                                  className="flex flex-col gap-1 rounded-xl border border-stone-200 bg-white px-3.5 py-2.5 text-xs sm:flex-row sm:items-center sm:justify-between"
                                >
                                  <div className="flex flex-wrap items-center gap-2">
                                    <span className="text-sm font-bold text-stone-900">
                                      {displayWord}
                                    </span>
                                    <span
                                      className={`rounded-md px-2 py-0.5 text-[10px] font-bold ${roleInfo.style}`}
                                    >
                                      {roleInfo.label}
                                    </span>
                                    <span className="rounded-md bg-stone-100 px-2 py-0.5 font-mono text-[10px] font-bold text-stone-700">
                                      S{item.target_scaffold}
                                    </span>
                                    {cardMeta?.days_ago && (
                                      <span className="text-stone-400">
                                        last: {cardMeta.days_ago}
                                      </span>
                                    )}
                                    {cardMeta?.due_str && (
                                      <span className="text-stone-500">
                                        due: {cardMeta.due_str}
                                      </span>
                                    )}
                                  </div>
                                  {item.rationale && (
                                    <p className="text-stone-600 sm:max-w-md sm:text-right">
                                      {item.rationale}
                                    </p>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        </div>
                      )}
                    </div>
                  ) : (
                    <p className="rounded-xl bg-stone-50 p-4 text-sm text-stone-500">
                      No Smart Review plan yet. Click &ldquo;Refresh Plan with Gemini&rdquo; to generate one.
                    </p>
                  )}

                  {/* Compact Add Word Form */}
                  <form
                    onSubmit={(e) => void handleAddSrsCard(e)}
                    className="flex flex-wrap items-center gap-2 rounded-xl border border-stone-200 bg-stone-50/80 p-3"
                  >
                    <span className="text-xs font-bold uppercase tracking-wider text-stone-500">
                      Add Word
                    </span>
                    <input
                      type="text"
                      value={newCardWord}
                      onChange={(e) => setNewCardWord(e.target.value)}
                      placeholder="e.g. ship, cake, said"
                      aria-label="New flashcard word"
                      className="min-w-[160px] flex-1 rounded-xl border border-stone-300 bg-white px-3 py-1.5 text-sm font-medium text-stone-900 sm:max-w-xs"
                    />
                    <div className="flex rounded-xl border border-stone-300 bg-white p-0.5">
                      {(["phonics", "sight"] as const).map((ctype) => (
                        <button
                          key={ctype}
                          type="button"
                          onClick={() => setNewCardType(ctype)}
                          className={`rounded-lg px-3 py-1 text-xs font-bold capitalize ${
                            newCardType === ctype
                              ? ctype === "sight"
                                ? "bg-rose-500 text-white"
                                : "bg-stone-900 text-white"
                              : "text-stone-600"
                          }`}
                        >
                          {ctype}
                        </button>
                      ))}
                    </div>
                    <button
                      type="submit"
                      disabled={addingCard || !newCardWord.trim()}
                      className="tactile-btn flex h-9 items-center gap-1.5 rounded-xl bg-stone-900 px-4 text-xs font-bold text-white disabled:opacity-50"
                    >
                      <Plus className="h-4 w-4" />
                      <span>{addingCard ? "Adding..." : "Add Word"}</span>
                    </button>
                  </form>
                </div>
              ) : (
                <p className="rounded-xl bg-stone-50 p-4 text-sm text-stone-500">
                  Smart Review telemetry unavailable.
                </p>
              )}
            </section>

            {/* LLM Pedagogical Judge Panel */}
            <section className="rounded-2xl border border-purple-200 bg-white p-5 shadow-sm">
              <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-purple-100 text-purple-700">
                    <Brain className="h-6 w-6" />
                  </span>
                  <div>
                    <h2 className="text-lg font-bold text-stone-900">
                      LLM Pedagogical Judge
                    </h2>
                    <p className="text-xs text-stone-500">
                      Multimodal analysis over recent trials &amp; up-to-5-min reading audio clips (gemini-4-hydrogen)
                    </p>
                  </div>
                </div>

                <button
                  type="button"
                  disabled={runningJudge}
                  onClick={() => void handleRunJudge()}
                  className="tactile-btn flex h-12 items-center gap-2 rounded-xl bg-gradient-to-r from-purple-600 to-pink-600 px-5 text-sm font-bold text-white shadow disabled:opacity-60"
                >
                  <RefreshCw className={`h-4 w-4 ${runningJudge ? "animate-spin" : ""}`} />
                  <span>{runningJudge ? "Analyzing..." : "Run Judge Now"}</span>
                </button>
              </div>

              {latestJudgment ? (
                <div className="rounded-2xl border border-purple-100 bg-purple-50/50 p-4">
                  <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-purple-700">
                    <span className="font-bold">Model: {latestJudgment.model_id}</span>
                    <span>{new Date(latestJudgment.created_at).toLocaleString()}</span>
                  </div>
                  <p className="text-sm leading-relaxed text-stone-800">
                    {latestJudgment.summary_text}
                  </p>

                  {(latestJudgment.ready_to_advance !== undefined ||
                    latestJudgment.mastery_rationale) && (
                    <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-xl border border-purple-100 bg-white px-3 py-2 text-xs">
                      {latestJudgment.ready_to_advance !== undefined && (
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                            latestJudgment.ready_to_advance
                              ? "bg-emerald-100 text-emerald-800"
                              : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {latestJudgment.ready_to_advance
                            ? "Ready to Advance"
                            : "Needs Consolidation"}
                        </span>
                      )}
                      {latestJudgment.mastery_rationale && (
                        <span className="text-stone-700">
                          {latestJudgment.mastery_rationale}
                        </span>
                      )}
                    </div>
                  )}

                  {latestJudgment.recommended_words &&
                    latestJudgment.recommended_words.length > 0 && (
                      <div className="mt-3 flex flex-wrap items-center gap-2">
                        <span className="flex items-center gap-1 text-xs font-bold text-purple-800">
                          <Sparkles className="h-3.5 w-3.5" />
                          Focus Words:
                        </span>
                        {latestJudgment.recommended_words.map((w) => (
                          <span
                            key={w}
                            className="rounded-full border border-purple-200 bg-white px-3 py-0.5 text-xs font-bold text-purple-900"
                          >
                            {w}
                          </span>
                        ))}
                      </div>
                    )}

                  {latestJudgment.skill_adjustments &&
                    Object.keys(latestJudgment.skill_adjustments).length > 0 && (
                      <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-2">
                        {Object.entries(latestJudgment.skill_adjustments).map(
                          ([sid, adj]) => (
                            <div
                              key={sid}
                              className="rounded-xl border border-purple-100 bg-white p-3 text-xs"
                            >
                              <div className="flex items-center justify-between font-bold text-stone-800">
                                <span>{sid}</span>
                                <span>
                                  S{adj.recommended_scaffold} · {adj.extra_rep_weight}x
                                </span>
                              </div>
                              {adj.note && (
                                <p className="mt-1 text-stone-600">{adj.note}</p>
                              )}
                            </div>
                          )
                        )}
                      </div>
                    )}
                </div>
              ) : (
                <p className="rounded-xl bg-stone-50 p-4 text-sm text-stone-500">
                  No judgments yet. Complete a lesson or click "Run Judge Now" to generate coaching notes.
                </p>
              )}
            </section>

            {/* Q&A & Showtime Audio Clips Inbox */}
            <section className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
              <div className="mb-4 flex items-center gap-2">
                <Volume2 className="h-5 w-5 text-pink-500" />
                <h2 className="text-lg font-bold text-stone-900">
                  Q&A & Showtime Audio Clips Inbox ({overview.clips.length})
                </h2>
              </div>

              {overview.clips.length === 0 ? (
                <p className="rounded-xl bg-stone-50 p-4 text-sm text-stone-500">
                  No audio clips recorded yet. Enable the Mic badge on the map to capture voice clips during reading and Q&A.
                </p>
              ) : (
                <div className="flex flex-col gap-3">
                  {overview.clips.map((clip) => {
                    const draft = clipDrafts[clip.id] ?? {
                      human_label_text: clip.human_label_text ?? "",
                      adult_verdict: normalizeVerdict(clip.adult_verdict),
                      saving: false,
                      saved: false,
                    };
                    const speakerName = overview.profile?.name || "they";

                    return (
                      <div
                        key={clip.id}
                        data-clip-id={clip.id}
                        className="flex flex-col gap-3 rounded-2xl border border-stone-200 bg-stone-50/70 p-4"
                      >
                        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
                        <div className="flex flex-col gap-1.5 lg:max-w-sm">
                          <div className="flex items-center gap-2 text-xs">
                            <span className="rounded-md bg-sky-100 px-2 py-0.5 font-bold text-sky-800">
                              {clip.context_type}
                            </span>
                            <span className="font-bold text-stone-600">{clip.node_id}</span>
                            <span className="text-stone-400">
                              {clip.duration_ms >= 60000
                                ? `${Math.floor(clip.duration_ms / 60000)}m ${Math.round((clip.duration_ms % 60000) / 1000)}s`
                                : `${(clip.duration_ms / 1000).toFixed(1)}s`}
                            </span>
                          </div>
                          <p className="max-h-28 overflow-y-auto whitespace-pre-line text-sm font-bold text-stone-900">
                            {clip.context_type.includes("session")
                              ? clip.expected_text
                              : `Expected: “${clip.expected_text}”`}
                          </p>
                          <audio
                            controls
                            preload="none"
                            src={clip.playback_url}
                            className="mt-1 h-10 w-full max-w-xs"
                          />
                        </div>

                        <div className="flex flex-1 flex-wrap items-center gap-2 lg:justify-end">
                          <input
                            type="text"
                            placeholder={`What ${speakerName} actually said`}
                            aria-label={`What ${speakerName} actually said`}
                            value={draft.human_label_text}
                            onChange={(e) =>
                              setClipDrafts((prev) => ({
                                ...prev,
                                [clip.id]: {
                                  ...draft,
                                  human_label_text: e.target.value,
                                  saved: false,
                                },
                              }))
                            }
                            className="min-w-[200px] flex-1 rounded-xl border border-stone-300 bg-white px-3.5 py-2 text-base text-stone-900 lg:max-w-xs"
                          />

                          <div className="flex flex-wrap rounded-xl border border-stone-300 bg-white p-1">
                            {VALID_VERDICTS.map((verdictOption) => {
                              const active = draft.adult_verdict === verdictOption;
                              const activeStyle =
                                verdictOption === "got_it"
                                  ? "bg-emerald-500 text-white"
                                  : verdictOption === "helped"
                                    ? "bg-amber-500 text-white"
                                    : verdictOption === "tricky"
                                      ? "bg-orange-500 text-white"
                                      : "bg-rose-500 text-white";
                              return (
                                <button
                                  key={verdictOption}
                                  type="button"
                                  onClick={() =>
                                    setClipDrafts((prev) => ({
                                      ...prev,
                                      [clip.id]: {
                                        ...draft,
                                        adult_verdict: verdictOption,
                                        saved: false,
                                      },
                                    }))
                                  }
                                  className={`rounded-lg px-2.5 py-1.5 text-xs font-bold ${
                                    active ? activeStyle : "text-stone-600"
                                  }`}
                                >
                                  {verdictOption}
                                </button>
                              );
                            })}
                          </div>

                          <button
                            type="button"
                            disabled={draft.saving}
                            onClick={() => void handleSaveClip(clip)}
                            className="tactile-btn flex h-11 items-center gap-1.5 rounded-xl bg-stone-900 px-4 text-sm font-bold text-white disabled:opacity-50"
                          >
                            {draft.saved ? (
                              <>
                                <Check className="h-4 w-4 text-emerald-400" />
                                <span>Saved</span>
                              </>
                            ) : (
                              <>
                                <Save className="h-4 w-4" />
                                <span>{draft.saving ? "Saving..." : "Save"}</span>
                              </>
                            )}
                          </button>
                        </div>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        ) : null}
      </main>

      {addChildOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm">
          <div className="w-full max-w-lg rounded-3xl border-4 border-white bg-white p-6 shadow-2xl">
            <div className="flex items-center justify-between">
              <h2 className="text-xl font-extrabold text-stone-900">Add a New Child</h2>
              <button
                type="button"
                onClick={() => setAddChildOpen(false)}
                className="rounded-full p-1.5 text-stone-500 hover:bg-stone-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <p className="mt-1 text-sm text-stone-500">
              Each child gets their own reading map, audio history, and accent-aware placement test.
            </p>

            {createChildError && (
              <div className="mt-3 rounded-xl bg-rose-50 px-3 py-2 text-sm font-semibold text-rose-700">
                {createChildError}
              </div>
            )}

            <div className="mt-4 space-y-3">
              <div>
                <label className="text-xs font-bold uppercase tracking-wide text-stone-500">
                  Child&apos;s Name
                </label>
                <input
                  type="text"
                  value={newChildName}
                  onChange={(e) => setNewChildName(e.target.value)}
                  placeholder="e.g. Leo"
                  data-testid="add-child-name-input"
                  className="mt-1 w-full rounded-xl border border-stone-300 px-3 py-2 text-sm font-semibold text-stone-800 focus:border-sky-500 focus:outline-none"
                />
              </div>

              <div className="grid grid-cols-3 gap-3">
                <div>
                  <label className="text-xs font-bold uppercase tracking-wide text-stone-500">
                    Age
                  </label>
                  <input
                    type="number"
                    step="0.5"
                    min="2"
                    max="12"
                    value={newChildAge}
                    onChange={(e) => setNewChildAge(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-stone-300 px-3 py-2 text-sm font-semibold text-stone-800"
                  />
                </div>
                <div>
                  <label className="text-xs font-bold uppercase tracking-wide text-stone-500">
                    Accent
                  </label>
                  <select
                    value={newChildAccent}
                    onChange={(e) => setNewChildAccent(e.target.value)}
                    data-testid="add-child-accent-select"
                    className="mt-1 w-full rounded-xl border border-stone-300 px-2.5 py-2 text-sm font-semibold text-stone-800"
                  >
                    <option value="australian">Australian</option>
                    <option value="american">American</option>
                    <option value="british">British</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs font-bold uppercase tracking-wide text-stone-500">
                    Pronouns
                  </label>
                  <select
                    value={newChildPronouns}
                    onChange={(e) => setNewChildPronouns(e.target.value)}
                    className="mt-1 w-full rounded-xl border border-stone-300 px-2.5 py-2 text-sm font-semibold text-stone-800"
                  >
                    <option value="he/him">He / him</option>
                    <option value="she/her">She / her</option>
                    <option value="they/them">They / them</option>
                  </select>
                </div>
              </div>

              <div>
                <label className="text-xs font-bold uppercase tracking-wide text-stone-500">
                  Companion Buddy
                </label>
                <div className="mt-1.5 grid grid-cols-4 gap-2">
                  {[
                    { id: "gus", label: "Gus" },
                    { id: "pip", label: "Pip" },
                    { id: "pam", label: "Pam" },
                    { id: "mim", label: "Mim" },
                  ].map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => setNewChildAvatar(c.id)}
                      className={`rounded-xl border-2 px-3 py-2 text-sm font-bold ${
                        newChildAvatar === c.id
                          ? "border-sky-500 bg-sky-50 text-sky-900"
                          : "border-stone-200 bg-stone-50 text-stone-700"
                      }`}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="text-xs font-bold uppercase tracking-wide text-stone-500">
                  Interests (used for placement sentences)
                </label>
                <input
                  type="text"
                  value={newChildInterests}
                  onChange={(e) => setNewChildInterests(e.target.value)}
                  placeholder="dinosaurs, trucks, sharks, cricket, space"
                  className="mt-1 w-full rounded-xl border border-stone-300 px-3 py-2 text-sm text-stone-800 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>

            <div className="mt-6 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                disabled={creatingChild}
                onClick={() => void handleCreateChild(false)}
                className="rounded-xl border border-stone-300 bg-white px-4 py-2.5 text-sm font-bold text-stone-700 hover:bg-stone-50"
              >
                Create Profile
              </button>
              <button
                type="button"
                disabled={creatingChild}
                onClick={() => void handleCreateChild(true)}
                data-testid="add-child-submit-placement"
                className="inline-flex items-center gap-2 rounded-xl bg-sky-600 px-4 py-2.5 text-sm font-bold text-white shadow-sm hover:bg-sky-700 disabled:opacity-60"
              >
                <Sparkles className="h-4 w-4" />
                <span>{creatingChild ? "Creating..." : "Create & Start Placement"}</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

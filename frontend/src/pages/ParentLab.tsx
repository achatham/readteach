import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  BookOpen,
  Brain,
  Check,
  CheckCircle2,
  Clock,
  Compass,
  Download,
  Gem,
  Layers,
  LayoutDashboard,
  LockOpen,
  LogOut,
  Plus,
  RefreshCw,
  Save,
  Sliders,
  Sparkles,
  Target,
  UserPlus,
  Volume2,
  X,
} from "lucide-react";
import {
  createProfile,
  getDynamicStatus,
  getExportJsonlUrl,
  getLabOverview,
  getSrsLab,
  refreshSrsPlan,
  runLabJudge,
  triggerDynamicRefill,
  updateDynamicInterests,
  updateLabClip,
  updateLabSkill,
  upsertSrsCard,
} from "../api";
import type { DynamicStatusResponse } from "../api";
import { MicTestCard } from "../components/MicTestCard";
import type {
  AudioClipRecord,
  JudgmentRecord,
  LabOverviewResponse,
  LogicalSessionSummary,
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

type ParentLabTab = "overview" | "skills" | "review" | "analysis" | "audio";

function getSkillLabel(skillId: string): string {
  return SKILL_NAMES[skillId] ?? skillId.replace(/_/g, " ");
}

function formatRelativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return "";
  const diffMin = Math.round((Date.now() - ts) / 60000);
  if (diffMin < 1) return "just now";
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.round(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  const diffDay = Math.round(diffHr / 24);
  if (diffDay < 14) return `${diffDay}d ago`;
  return new Date(ts).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

function formatShortTimestamp(iso: string | null | undefined): string {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function extractHeadline(
  text: string | null | undefined,
  maxLen = 210
): { headline: string; hasMore: boolean } {
  const clean = (text ?? "").replace(/\s+/g, " ").trim();
  if (!clean) {
    return { headline: "Analysis complete — open the full report for details.", hasMore: false };
  }
  const sentenceMatch = clean.match(/^(.+?[.!?])(?:\s+|$)/);
  if (sentenceMatch && sentenceMatch[1].length <= maxLen) {
    const first = sentenceMatch[1].trim();
    return { headline: first, hasMore: clean.length > first.length };
  }
  if (clean.length <= maxLen) {
    return { headline: clean, hasMore: false };
  }
  const slice = clean.slice(0, maxLen);
  const lastSpace = slice.lastIndexOf(" ");
  const cut = lastSpace > maxLen * 0.6 ? slice.slice(0, lastSpace) : slice;
  return { headline: `${cut.replace(/[,;:]+$/, "")}…`, hasMore: true };
}

interface ReadableAnalysisSummary {
  statusLabel: string;
  statusTone: "emerald" | "amber" | "indigo";
  headline: string;
  fullSummaryText: string;
  hasMore: boolean;
  rationale: string | null;
  strengths: Array<{ label: string; detail: string }>;
  focusAreas: Array<{ skillId: string; label: string; note: string; badge: string }>;
  recommendedWords: string[];
}

function buildAnalysisSummary(
  judgment: JudgmentRecord,
  skills: SkillState[]
): ReadableAnalysisSummary {
  const fullSummaryText = (judgment.summary_text ?? "").trim();
  const { headline, hasMore } = extractHeadline(fullSummaryText, 240);
  const statusLabel =
    judgment.ready_to_advance === true
      ? "Ready to advance"
      : judgment.ready_to_advance === false
        ? "Consolidating"
        : "Latest check-in";
  const statusTone =
    judgment.ready_to_advance === true
      ? "emerald"
      : judgment.ready_to_advance === false
        ? "amber"
        : "indigo";

  const skillById = new Map(skills.map((s) => [s.skill_id, s]));
  const adjustments = Object.entries(judgment.skill_adjustments ?? {});

  const sortedFocus = [...adjustments].sort((a, b) => {
    const weightDiff = (b[1].extra_rep_weight ?? 1) - (a[1].extra_rep_weight ?? 1);
    if (Math.abs(weightDiff) > 0.01) return weightDiff;
    return (b[1].recommended_scaffold ?? 0) - (a[1].recommended_scaffold ?? 0);
  });

  const focusCandidates = sortedFocus.filter(
    ([, adj]) =>
      (adj.extra_rep_weight ?? 1) > 1.0 || (adj.recommended_scaffold ?? 0) >= 2 || !!adj.note?.trim()
  );
  const focusAreas = (focusCandidates.length > 0 ? focusCandidates : sortedFocus)
    .slice(0, 3)
    .map(([sid, adj]) => ({
      skillId: sid,
      label: getSkillLabel(sid),
      note: adj.note?.trim() || "Recommended for extra gentle practice.",
      badge: `S${adj.recommended_scaffold} · ${(adj.extra_rep_weight ?? 1).toFixed(1)}x`,
    }));

  const focusIds = new Set(focusAreas.map((f) => f.skillId));

  // Strengths: skills with strong mastery (>= 70%) or adjustment explicitly staying light
  const strengths: Array<{ label: string; detail: string }> = [];
  for (const s of [...skills].sort((a, b) => (b.mastery_score ?? 0) - (a.mastery_score ?? 0))) {
    if (strengths.length >= 3) break;
    if (focusIds.has(s.skill_id) && (s.mastery_score ?? 0) < 0.8) continue;
    const pct = Math.round((s.mastery_score ?? 0) * 100);
    if (pct >= 70 && s.total_trials > 0) {
      strengths.push({
        label: getSkillLabel(s.skill_id),
        detail: `${pct}% mastery`,
      });
    }
  }
  if (strengths.length === 0) {
    for (const [sid, adj] of adjustments) {
      if (strengths.length >= 2 || focusIds.has(sid)) continue;
      if ((adj.extra_rep_weight ?? 1) <= 1.0 && (adj.recommended_scaffold ?? 3) <= 1) {
        const s = skillById.get(sid);
        strengths.push({
          label: getSkillLabel(sid),
          detail: s ? `${Math.round((s.mastery_score ?? 0) * 100)}% mastery` : "On track",
        });
      }
    }
  }

  const rawRationale = (judgment.mastery_rationale ?? "").trim();
  const rationale =
    rawRationale && rawRationale.toLowerCase() !== fullSummaryText.toLowerCase()
      ? rawRationale
      : null;

  return {
    statusLabel,
    statusTone,
    headline,
    fullSummaryText,
    hasMore,
    rationale,
    strengths,
    focusAreas,
    recommendedWords: (judgment.recommended_words ?? []).slice(0, 8),
  };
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
  const [activeTab, setActiveTab] = useState<ParentLabTab>("overview");
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);

  const selectTab = useCallback((tab: ParentLabTab) => {
    setActiveTab(tab);
    scrollContainerRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  }, []);

  // Dynamic Content & Rewards state
  const [dynamicStatus, setDynamicStatus] = useState<DynamicStatusResponse | null>(null);
  const [dynamicInterestsDraft, setDynamicInterestsDraft] = useState("");
  const [savingInterests, setSavingInterests] = useState(false);
  const [refillingDynamic, setRefillingDynamic] = useState(false);
  const [dynamicMessage, setDynamicMessage] = useState<string | null>(null);
  const [dynamicError, setDynamicError] = useState<string | null>(null);
  const [selectedSessionKey, setSelectedSessionKey] = useState<string | null>(null);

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
      const [data, srsData, dynData] = await Promise.all([
        getLabOverview(childId),
        getSrsLab(childId).catch(() => null),
        getDynamicStatus(childId).catch(() => null),
      ]);
      setOverview(data);
      setSrsLab(srsData);
      setDynamicStatus(dynData);
      setDynamicInterestsDraft(dynData?.interests ?? data.profile.interests ?? "");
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

  const handleSaveDynamicInterests = async (e: React.FormEvent) => {
    e.preventDefault();
    if (savingInterests) return;
    setSavingInterests(true);
    setDynamicMessage(null);
    setDynamicError(null);
    try {
      const updated = await updateDynamicInterests(childId, dynamicInterestsDraft.trim());
      setDynamicStatus(updated);
      setDynamicInterestsDraft(updated.interests ?? "");
      setDynamicMessage("Interests & themes saved.");
      onDataMutated();
    } catch (err) {
      setDynamicError(
        err instanceof Error ? err.message : "Could not save interests right now."
      );
    } finally {
      setSavingInterests(false);
    }
  };

  const handleTriggerDynamicRefill = async () => {
    if (refillingDynamic) return;
    setRefillingDynamic(true);
    setDynamicMessage(null);
    setDynamicError(null);
    try {
      const res = await triggerDynamicRefill(childId);
      const updated = await getDynamicStatus(childId).catch(() => null);
      if (updated) {
        setDynamicStatus(updated);
      }
      if (res.queued) {
        setDynamicMessage("Fresh content generation queued.");
      } else {
        setDynamicMessage(res.reason || "No fresh generation needed right now.");
      }
    } catch (err) {
      setDynamicError(
        err instanceof Error ? err.message : "Could not trigger content generation."
      );
    } finally {
      setRefillingDynamic(false);
    }
  };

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
  const recentSessions: LogicalSessionSummary[] = useMemo(() => {
    if (overview?.recent_sessions && overview.recent_sessions.length > 0) {
      return overview.recent_sessions;
    }
    if (overview?.latest_session) {
      return [overview.latest_session];
    }
    return [];
  }, [overview?.recent_sessions, overview?.latest_session]);

  const activeSession: LogicalSessionSummary | null = useMemo(() => {
    if (recentSessions.length === 0) return null;
    if (selectedSessionKey) {
      const match = recentSessions.find((s) => s.session_key === selectedSessionKey);
      if (match) return match;
    }
    return overview?.latest_session ?? recentSessions[0] ?? null;
  }, [recentSessions, selectedSessionKey, overview?.latest_session]);

  const srsCardsById = new Map<string, SrsCardOverview>(
    (srsLab?.cards ?? []).map((c) => [c.card_id, c])
  );

  const curriculumSummary = useMemo(() => {
    const totalNodes = nodes.length;
    const completedNodes = nodes.filter((n) => n.status === "completed").length;
    const unlockedNode = nodes.find((n) => n.status === "unlocked") ?? null;
    const lastCompletedNode =
      [...nodes].reverse().find((n) => n.status === "completed") ?? null;
    const currentNode = unlockedNode ?? lastCompletedNode ?? nodes[0] ?? null;
    const currentIndex = currentNode
      ? nodes.findIndex((n) => n.node_id === currentNode.node_id)
      : -1;
    const nextLockedNode =
      currentIndex >= 0
        ? nodes.slice(currentIndex + 1).find((n) => n.status === "locked") ?? null
        : null;
    const completionPct =
      totalNodes > 0 ? Math.round((completedNodes / totalNodes) * 100) : 0;
    const allCompleted = totalNodes > 0 && completedNodes === totalNodes;

    return {
      totalNodes,
      completedNodes,
      completionPct,
      currentNode,
      unlockedNode,
      nextLockedNode,
      currentUnit: currentNode?.unit ?? null,
      allCompleted,
    };
  }, [nodes]);

  const skillSummary = useMemo(() => {
    const skills = overview?.skills ?? [];
    if (skills.length === 0) {
      return {
        avgMasteryPct: 0,
        strongest: null as SkillState | null,
        focus: null as SkillState | null,
        practicedCount: 0,
      };
    }
    const avgMasteryPct = Math.round(
      (skills.reduce((sum, s) => sum + (s.mastery_score ?? 0), 0) / skills.length) * 100
    );
    const practiced = skills.filter((s) => s.total_trials > 0);
    const pool = practiced.length > 0 ? practiced : skills;
    const sortedDesc = [...pool].sort(
      (a, b) => (b.mastery_score ?? 0) - (a.mastery_score ?? 0)
    );
    const strongest = sortedDesc[0] ?? null;
    const focus = sortedDesc.length > 1 ? sortedDesc[sortedDesc.length - 1] : null;
    return { avgMasteryPct, strongest, focus, practicedCount: practiced.length };
  }, [overview?.skills]);

  const analysisSummary = useMemo(
    () =>
      latestJudgment
        ? buildAnalysisSummary(latestJudgment, overview?.skills ?? [])
        : null,
    [latestJudgment, overview?.skills]
  );

  const dueSrsCount = srsLab?.stats.due_count ?? 0;
  const clipsCount = overview?.clips.length ?? 0;
  const signalsCount = overview?.learner_signals?.length ?? 0;

  const tabs: Array<{
    id: ParentLabTab;
    label: string;
    icon: React.ComponentType<{ className?: string }>;
    badge?: string | number | null;
    badgeTone?: string;
  }> = [
    { id: "overview", label: "Overview", icon: LayoutDashboard },
    {
      id: "skills",
      label: "Skills & Map",
      icon: Sliders,
      badge: signalsCount > 0 ? signalsCount : null,
      badgeTone: "bg-indigo-100 text-indigo-800",
    },
    {
      id: "review",
      label: "Smart Review",
      icon: Layers,
      badge: dueSrsCount > 0 ? dueSrsCount : null,
      badgeTone: "bg-amber-100 text-amber-900",
    },
    {
      id: "analysis",
      label: "Analysis",
      icon: Brain,
      badge: overview?.judgments?.length ? overview.judgments.length : null,
      badgeTone: "bg-emerald-100 text-emerald-800",
    },
    {
      id: "audio",
      label: "Audio & Mic",
      icon: Volume2,
      badge: clipsCount > 0 ? clipsCount : null,
      badgeTone: "bg-stone-200 text-stone-800",
    },
  ];

  const nextStepSuggestion = useMemo(() => {
    if (!overview) return null;
    if (overview.profile.placement_status !== "completed" && onStartPlacement) {
      return {
        label:
          overview.profile.placement_status === "in_progress"
            ? "Resume placement check to calibrate difficulty"
            : "Run a quick placement check to find the right starting unit",
        actionLabel:
          overview.profile.placement_status === "in_progress"
            ? "Resume Placement"
            : "Start Placement",
        onClick: onStartPlacement,
      };
    }
    if (dueSrsCount > 0) {
      return {
        label: `${dueSrsCount} Smart Review ${dueSrsCount === 1 ? "word is" : "words are"} due for a quick warm-up`,
        actionLabel: "Open Smart Review",
        onClick: () => selectTab("review"),
      };
    }
    if (curriculumSummary.unlockedNode) {
      return {
        label: `Continue Unit ${curriculumSummary.unlockedNode.unit}: ${curriculumSummary.unlockedNode.title}`,
        actionLabel: "Back to Map",
        onClick: onBackToMap,
      };
    }
    if (curriculumSummary.allCompleted) {
      return {
        label: "All map lessons completed — great time for review or fresh reading!",
        actionLabel: "Open Smart Review",
        onClick: () => selectTab("review"),
      };
    }
    return {
      label: "Review skill scaffolds and unlock the next lesson when ready",
      actionLabel: "Open Skills & Map",
      onClick: () => selectTab("skills"),
    };
  }, [overview, onStartPlacement, dueSrsCount, curriculumSummary, onBackToMap, selectTab]);

  return (
    <div
      ref={scrollContainerRef}
      className="safe-area-shell h-full w-full overflow-y-auto scroll-contain bg-[#f6f4f0] text-[#1f2937]"
    >
      {/* Top Studio Header + Sticky Section Nav */}
      <header className="sticky top-0 z-20 border-b border-stone-200 bg-white/95 backdrop-blur-md">
        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={onBackToMap}
              className="tactile-btn flex h-11 items-center gap-2 rounded-xl border border-stone-200 bg-stone-100 px-3.5 text-sm font-bold text-stone-800 sm:h-12 sm:px-4"
            >
              <ArrowLeft className="h-4 w-4 sm:h-5 sm:w-5" />
              <span>Back to Map</span>
            </button>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="text-lg font-bold text-stone-900 sm:text-xl">
                  ReadQuest Parent Lab
                </h1>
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
              <p className="hidden text-xs text-stone-500 sm:block">
                Progress Summary, Adaptive Scaffolding, Lesson Analysis &amp; Audio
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
                  className={`rounded-lg px-3 py-1.5 text-sm font-bold transition-colors ${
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
              className="tactile-btn flex h-10 items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 text-sm font-bold text-emerald-800 sm:h-11 sm:px-4"
            >
              <Download className="h-4 w-4" />
              <span className="hidden sm:inline">Export JSONL</span>
              <span className="sm:hidden">Export</span>
            </a>

            {onSignOut && (
              <button
                type="button"
                data-testid="parent-lab-sign-out"
                onClick={onSignOut}
                title={authEmail ? `Signed in as ${authEmail}` : "Sign out"}
                className="tactile-btn flex h-10 items-center gap-1.5 rounded-xl border border-stone-200 bg-stone-100 px-3 text-sm font-bold text-stone-700 hover:bg-stone-200 sm:h-11 sm:px-3.5"
              >
                <LogOut className="h-4 w-4" />
                <span className="hidden sm:inline">Sign out</span>
              </button>
            )}
          </div>
        </div>

        {/* Sticky Section Navigation Bar */}
        <nav
          aria-label="Parent dashboard sections"
          className="border-t border-stone-200/80 bg-stone-50/90 px-4 sm:px-6"
        >
          <div
            role="tablist"
            className="mx-auto flex max-w-6xl items-center gap-1.5 overflow-x-auto py-2 no-scrollbar"
          >
            {tabs.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  data-testid={`parent-lab-tab-${tab.id}`}
                  onClick={() => selectTab(tab.id)}
                  className={`inline-flex min-h-[40px] shrink-0 items-center gap-2 whitespace-nowrap rounded-xl px-3.5 py-2 text-sm font-bold transition-all ${
                    isActive
                      ? "bg-stone-900 text-white shadow-sm"
                      : "text-stone-600 hover:bg-stone-200/70 hover:text-stone-900"
                  }`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span>{tab.label}</span>
                  {tab.badge !== null && tab.badge !== undefined && (
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[10px] font-extrabold leading-none ${
                        isActive
                          ? "bg-white/20 text-white"
                          : tab.badgeTone ?? "bg-stone-200 text-stone-700"
                      }`}
                    >
                      {tab.badge}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </nav>
      </header>

      <main className="mx-auto flex max-w-6xl flex-col gap-5 p-4 sm:p-6">
        {errorMsg && (
          <div className="rounded-2xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm font-bold text-rose-700">
            {errorMsg}
          </div>
        )}

        {activeTab === "audio" && (
          <MicTestCard childId={childId} onUploaded={() => void loadOverview()} />
        )}

        {loading && !overview ? (
          <div className="rounded-2xl border border-stone-200 bg-white p-8 text-center font-bold text-stone-500">
            Loading telemetry...
          </div>
        ) : overview ? (
          <>
            {/* ==================== OVERVIEW TAB ==================== */}
            {activeTab === "overview" && (
              <div className="flex flex-col gap-5" data-testid="parent-lab-overview-tab">
                {/* Where We're At Summary Card */}
                <section
                  data-testid="where-we-are-card"
                  className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm"
                >
                  <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                    <div className="flex items-center gap-2.5">
                      <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-amber-100 text-amber-800">
                        <Compass className="h-5 w-5" />
                      </span>
                      <div>
                        <h2 className="text-lg font-bold text-stone-900">
                          Where We&apos;re At
                        </h2>
                        <p className="text-xs text-stone-500">
                          Snapshot for {overview.profile.name} across curriculum, skills &amp; recent practice
                        </p>
                      </div>
                    </div>

                    {curriculumSummary.currentUnit !== null && (
                      <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-bold text-amber-900 ring-1 ring-amber-200">
                        <BookOpen className="h-3.5 w-3.5" />
                        <span>
                          Unit {curriculumSummary.currentUnit} · {curriculumSummary.completedNodes}/
                          {curriculumSummary.totalNodes} lessons done
                        </span>
                      </span>
                    )}
                  </div>

                  {/* 4-Column At-a-Glance Grid */}
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    {/* Curriculum Progress */}
                    <div className="flex flex-col justify-between rounded-xl border border-stone-200 bg-stone-50/70 p-4">
                      <div>
                        <p className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                          Current Spot
                        </p>
                        <p className="mt-1 truncate text-base font-extrabold text-stone-900">
                          {curriculumSummary.currentNode
                            ? curriculumSummary.currentNode.title
                            : "No lessons yet"}
                        </p>
                        <p className="mt-0.5 text-xs text-stone-600">
                          {curriculumSummary.allCompleted
                            ? "All map nodes completed!"
                            : curriculumSummary.nextLockedNode
                              ? `Next up: ${curriculumSummary.nextLockedNode.title}`
                              : curriculumSummary.unlockedNode
                                ? `Node ${curriculumSummary.unlockedNode.node_id} unlocked`
                                : "Ready to start Unit 1"}
                        </p>
                      </div>
                      <div className="mt-3">
                        <div className="mb-1 flex justify-between text-[11px] font-bold text-stone-600">
                          <span>Map Progress</span>
                          <span>{curriculumSummary.completionPct}%</span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-stone-200">
                          <div
                            style={{ width: `${curriculumSummary.completionPct}%` }}
                            className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-400 transition-all"
                          />
                        </div>
                      </div>
                    </div>

                    {/* Skill Mastery */}
                    <div className="flex flex-col justify-between rounded-xl border border-stone-200 bg-stone-50/70 p-4">
                      <div>
                        <p className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                          Overall Mastery
                        </p>
                        <p className="mt-1 text-2xl font-extrabold text-stone-900">
                          {skillSummary.avgMasteryPct}%
                        </p>
                        <div className="mt-1.5 space-y-1 text-xs">
                          {skillSummary.strongest && (
                            <p className="truncate text-emerald-800">
                              <span className="font-bold">Strong:</span>{" "}
                              {getSkillLabel(skillSummary.strongest.skill_id)} (
                              {Math.round((skillSummary.strongest.mastery_score ?? 0) * 100)}%)
                            </p>
                          )}
                          {skillSummary.focus && (
                            <p className="truncate text-amber-800">
                              <span className="font-bold">Focus:</span>{" "}
                              {getSkillLabel(skillSummary.focus.skill_id)} (
                              {Math.round((skillSummary.focus.mastery_score ?? 0) * 100)}%)
                            </p>
                          )}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => selectTab("skills")}
                        className="mt-3 inline-flex items-center gap-1 text-xs font-bold text-indigo-700 hover:text-indigo-900"
                      >
                        <span>Adjust skills &amp; map</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>

                    {/* Smart Review (SRS) */}
                    <div className="flex flex-col justify-between rounded-xl border border-stone-200 bg-stone-50/70 p-4">
                      <div>
                        <p className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                          Smart Review
                        </p>
                        <p className="mt-1 text-2xl font-extrabold text-stone-900">
                          {srsLab ? dueSrsCount : "—"}{" "}
                          <span className="text-sm font-bold text-stone-500">due</span>
                        </p>
                        <p className="mt-1.5 text-xs text-stone-600">
                          {srsLab
                            ? `${srsLab.stats.active_cards} active · ${srsLab.stats.total_reviews} reviews`
                            : "Review deck loading..."}
                        </p>
                        {srsLab && srsLab.stats.leech_count > 0 && (
                          <p className="mt-0.5 text-xs font-semibold text-rose-700">
                            {srsLab.stats.leech_count} tricky{" "}
                            {srsLab.stats.leech_count === 1 ? "word" : "words"} flagged
                          </p>
                        )}
                      </div>
                      <button
                        type="button"
                        onClick={() => selectTab("review")}
                        className="mt-3 inline-flex items-center gap-1 text-xs font-bold text-emerald-700 hover:text-emerald-900"
                      >
                        <span>Open Smart Review</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>

                    {/* Recent Activity */}
                    <div className="flex flex-col justify-between rounded-xl border border-stone-200 bg-stone-50/70 p-4">
                      <div>
                        <p className="text-[11px] font-bold uppercase tracking-wider text-stone-500">
                          Recent Activity
                        </p>
                        <div className="mt-1.5 grid grid-cols-2 gap-x-2 gap-y-1.5">
                          <div>
                            <p className="text-xl font-extrabold leading-tight text-stone-900">
                              {overview.recent_trials_count}
                            </p>
                            <p className="text-[11px] font-semibold text-stone-500">Trials</p>
                          </div>
                          <div>
                            <p className="text-xl font-extrabold leading-tight text-indigo-700">
                              {overview.solo_stars ?? overview.profile.solo_stars ?? 0}
                            </p>
                            <p className="text-[11px] font-semibold text-stone-500">Gems</p>
                          </div>
                          <div>
                            <p className="text-base font-extrabold leading-tight text-amber-700">
                              {overview.hasty_taps_count}
                            </p>
                            <p className="text-[11px] font-semibold text-stone-500">Hasty taps</p>
                          </div>
                          <div>
                            <p className="text-base font-extrabold leading-tight text-stone-800">
                              {clipsCount}
                            </p>
                            <p className="text-[11px] font-semibold text-stone-500">Audio clips</p>
                          </div>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => selectTab("audio")}
                        className="mt-3 inline-flex items-center gap-1 text-xs font-bold text-stone-700 hover:text-stone-950"
                      >
                        <span>Review audio clips</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Next Recommended Step Strip */}
                  {nextStepSuggestion && (
                    <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200 bg-amber-50/80 px-4 py-3">
                      <div className="flex min-w-0 items-center gap-2.5 text-sm text-amber-950">
                        <Target className="h-4 w-4 shrink-0 text-amber-700" />
                        <span className="font-semibold">
                          <span className="font-extrabold">Next step:</span>{" "}
                          {nextStepSuggestion.label}
                        </span>
                      </div>
                      <button
                        type="button"
                        onClick={nextStepSuggestion.onClick}
                        className="tactile-btn inline-flex shrink-0 items-center gap-1.5 rounded-xl bg-stone-900 px-3.5 py-2 text-xs font-bold text-white hover:bg-stone-800"
                      >
                        <span>{nextStepSuggestion.actionLabel}</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                </section>

                {/* How the Last Sitting Went — Unified Logical Sitting & Integrated Analysis */}
                <section
                  data-testid="latest-analysis-summary-card"
                  className="rounded-2xl border border-indigo-200 bg-white p-5 shadow-sm"
                >
                  <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
                    <div className="flex items-center gap-2.5">
                      <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-100 text-indigo-700">
                        <Brain className="h-5 w-5" />
                      </span>
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-lg font-bold text-stone-900">
                            How the Last Sitting Went
                          </h2>
                          {analysisSummary && (
                            <span
                              className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                                analysisSummary.statusTone === "emerald"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : analysisSummary.statusTone === "amber"
                                    ? "bg-amber-100 text-amber-900"
                                    : "bg-indigo-100 text-indigo-800"
                              }`}
                            >
                              {analysisSummary.statusLabel}
                            </span>
                          )}
                        </div>
                        {activeSession ? (
                          <p className="flex flex-wrap items-center gap-1.5 text-xs font-medium text-stone-600">
                            <Clock className="h-3.5 w-3.5 text-indigo-600" />
                            <span>{activeSession.window_label}</span>
                            {activeSession.duration_minutes > 0 && (
                              <span className="rounded-full bg-stone-100 px-2 py-0.5 text-[11px] font-bold text-stone-700">
                                {activeSession.duration_minutes} min
                              </span>
                            )}
                          </p>
                        ) : latestJudgment ? (
                          <p className="flex flex-wrap items-center gap-1.5 text-xs text-stone-500">
                            <Clock className="h-3.5 w-3.5" />
                            <span>
                              {formatRelativeTime(latestJudgment.created_at)}
                              {formatShortTimestamp(latestJudgment.created_at)
                                ? ` · ${formatShortTimestamp(latestJudgment.created_at)}`
                                : ""}
                            </span>
                          </p>
                        ) : (
                          <p className="text-xs text-stone-500">
                            Unified summary across lessons, Showtime reading &amp; Smart Review word cards
                          </p>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        disabled={runningJudge}
                        onClick={() => void handleRunJudge()}
                        className="tactile-btn inline-flex h-10 items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3.5 text-xs font-bold text-indigo-800 hover:bg-indigo-100 disabled:opacity-60"
                      >
                        <RefreshCw
                          className={`h-3.5 w-3.5 ${runningJudge ? "animate-spin" : ""}`}
                        />
                        <span>
                          {runningJudge
                            ? "Analyzing..."
                            : latestJudgment
                              ? "Refresh Analysis"
                              : "Run Judge Now"}
                        </span>
                      </button>
                      <button
                        type="button"
                        onClick={() => selectTab("analysis")}
                        className="tactile-btn inline-flex h-10 items-center gap-1.5 rounded-xl bg-stone-900 px-3.5 text-xs font-bold text-white hover:bg-stone-800"
                      >
                        <span>{latestJudgment ? "View Full Analysis" : "Open Analysis"}</span>
                        <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>

                  {/* Compact Recent Sittings Selector */}
                  {recentSessions.length > 1 && (
                    <div
                      className="mb-4 flex flex-wrap items-center gap-1.5"
                      role="group"
                      aria-label="Select recent sitting"
                    >
                      <span className="mr-1 text-[11px] font-bold uppercase tracking-wider text-stone-500">
                        Sittings:
                      </span>
                      {recentSessions.map((session) => {
                        const isSelected = activeSession?.session_key === session.session_key;
                        return (
                          <button
                            key={session.session_key}
                            type="button"
                            data-testid={`sitting-pill-${session.session_key}`}
                            onClick={() => setSelectedSessionKey(session.session_key)}
                            className={`rounded-full border px-3 py-1 text-xs font-bold transition-colors ${
                              isSelected
                                ? "border-indigo-700 bg-indigo-700 text-white shadow-sm"
                                : "border-stone-200 bg-stone-50 text-stone-700 hover:bg-stone-100"
                            }`}
                          >
                            {session.window_label}
                          </button>
                        );
                      })}
                    </div>
                  )}

                  {/* Logical Sitting Breakdown */}
                  {activeSession && (
                    <div
                      data-testid="logical-sitting-breakdown"
                      className="mb-4 flex flex-col gap-3 rounded-2xl border border-indigo-100 bg-indigo-50/40 p-4"
                    >
                      {/* Activity Mix Pills */}
                      <div className="flex flex-wrap items-center gap-2">
                        {[
                          { label: "Lessons", value: activeSession.lessons_count, tone: "bg-sky-100 text-sky-900" },
                          { label: "Showtime pages", value: activeSession.showtime_pages_count, tone: "bg-purple-100 text-purple-900" },
                          { label: "Word cards", value: activeSession.word_cards_count, tone: "bg-emerald-100 text-emerald-900" },
                          { label: "Solo games", value: activeSession.solo_games_count, tone: "bg-fuchsia-100 text-fuchsia-900" },
                          { label: "Audio clips", value: activeSession.audio_clips_count, tone: "bg-amber-100 text-amber-900" },
                        ].map((pill) => (
                          <span
                            key={pill.label}
                            className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-bold ${pill.tone}`}
                          >
                            <span className="font-extrabold">{pill.value}</span>
                            <span className="opacity-85">{pill.label}</span>
                          </span>
                        ))}
                      </div>

                      {/* Combined Lessons + Word Cards Accuracy */}
                      {((activeSession.lesson_total ?? 0) > 0 ||
                        (activeSession.word_cards_total ?? 0) > 0) && (
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                          <div className="rounded-xl border border-sky-200/80 bg-white p-3">
                            <div className="mb-1 flex items-center justify-between text-xs font-bold text-stone-700">
                              <span>Lessons &amp; Games</span>
                              <span className="text-sky-800">
                                {(activeSession.lesson_total ?? 0) > 0
                                  ? `${activeSession.lesson_correct ?? 0}/${activeSession.lesson_total} (${Math.round(
                                      ((activeSession.lesson_correct ?? 0) /
                                        Math.max(1, activeSession.lesson_total ?? 1)) *
                                        100
                                    )}%)`
                                  : "No lesson trials"}
                              </span>
                            </div>
                            <div className="h-2 w-full overflow-hidden rounded-full bg-sky-100">
                              <div
                                style={{
                                  width: `${
                                    (activeSession.lesson_total ?? 0) > 0
                                      ? Math.round(
                                          ((activeSession.lesson_correct ?? 0) /
                                            Math.max(1, activeSession.lesson_total ?? 1)) *
                                            100
                                        )
                                      : 0
                                  }%`,
                                }}
                                className="h-full rounded-full bg-gradient-to-r from-sky-500 to-indigo-500 transition-all"
                              />
                            </div>
                          </div>

                          <div className="rounded-xl border border-emerald-200/80 bg-white p-3">
                            <div className="mb-1 flex items-center justify-between text-xs font-bold text-stone-700">
                              <span>Smart Review Word Cards</span>
                              <span className="text-emerald-800">
                                {(activeSession.word_cards_total ?? 0) > 0
                                  ? `${activeSession.word_cards_correct ?? 0}/${activeSession.word_cards_total} (${Math.round(
                                      ((activeSession.word_cards_correct ?? 0) /
                                        Math.max(1, activeSession.word_cards_total ?? 1)) *
                                        100
                                    )}%)`
                                  : "No word cards"}
                              </span>
                            </div>
                            <div className="h-2 w-full overflow-hidden rounded-full bg-emerald-100">
                              <div
                                style={{
                                  width: `${
                                    (activeSession.word_cards_total ?? 0) > 0
                                      ? Math.round(
                                          ((activeSession.word_cards_correct ?? 0) /
                                            Math.max(1, activeSession.word_cards_total ?? 1)) *
                                            100
                                        )
                                      : 0
                                  }%`,
                                }}
                                className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-400 transition-all"
                              />
                            </div>
                            {activeSession.word_cards_tricky &&
                              activeSession.word_cards_tricky.length > 0 && (
                                <div className="mt-2 flex flex-wrap items-center gap-1">
                                  <span className="text-[11px] font-bold text-rose-700">
                                    Tricky:
                                  </span>
                                  {activeSession.word_cards_tricky.map((word) => (
                                    <span
                                      key={word}
                                      className="rounded-md bg-rose-50 px-1.5 py-0.5 text-[11px] font-bold text-rose-800 ring-1 ring-rose-200"
                                    >
                                      {word}
                                    </span>
                                  ))}
                                </div>
                              )}
                          </div>
                        </div>
                      )}

                      {/* Shared Focus Words (appeared in BOTH lessons and word cards) */}
                      {activeSession.shared_focus_words &&
                        activeSession.shared_focus_words.length > 0 && (
                          <div className="flex flex-wrap items-center gap-1.5 rounded-xl border border-amber-200 bg-amber-50/80 px-3 py-2 text-xs">
                            <Sparkles className="h-3.5 w-3.5 text-amber-700" />
                            <span className="font-bold text-amber-950">
                              Practiced in both lessons &amp; word cards:
                            </span>
                            {activeSession.shared_focus_words.map((word) => (
                              <span
                                key={word}
                                className="rounded-full bg-white px-2.5 py-0.5 font-bold text-amber-900 ring-1 ring-amber-300"
                              >
                                {word}
                              </span>
                            ))}
                          </div>
                        )}

                      {/* Skills Practiced + Timeline */}
                      {((activeSession.skills_practiced && activeSession.skills_practiced.length > 0) ||
                        (activeSession.activities_timeline &&
                          activeSession.activities_timeline.length > 0)) && (
                        <div className="flex flex-col gap-2 text-xs">
                          {activeSession.activities_timeline &&
                            activeSession.activities_timeline.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-bold text-stone-600">Sitting flow:</span>
                                {activeSession.activities_timeline.map((step, idx) => (
                                  <React.Fragment key={`${step}-${idx}`}>
                                    {idx > 0 && (
                                      <span className="text-stone-400" aria-hidden="true">
                                        →
                                      </span>
                                    )}
                                    <span className="rounded-md bg-white px-2 py-0.5 font-semibold text-stone-700 ring-1 ring-stone-200">
                                      {step}
                                    </span>
                                  </React.Fragment>
                                ))}
                              </div>
                            )}
                          {activeSession.skills_practiced &&
                            activeSession.skills_practiced.length > 0 && (
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-bold text-stone-600">Skills touched:</span>
                                {activeSession.skills_practiced.map((sid) => (
                                  <span
                                    key={sid}
                                    className="rounded-md bg-indigo-100/80 px-2 py-0.5 font-bold text-indigo-900"
                                  >
                                    {getSkillLabel(sid)}
                                  </span>
                                ))}
                              </div>
                            )}
                        </div>
                      )}
                    </div>
                  )}

                  {/* Full Integrated Analysis Narrative (no truncation) */}
                  {latestJudgment && analysisSummary ? (
                    <div className="flex flex-col gap-3">
                      <div className="rounded-xl border border-stone-200 bg-stone-50/70 p-4">
                        <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-[11px] font-bold uppercase tracking-wider text-stone-500">
                          <span>Integrated Progress Narrative</span>
                          <span className="font-normal normal-case text-stone-400">
                            {formatRelativeTime(latestJudgment.created_at)}
                            {formatShortTimestamp(latestJudgment.created_at)
                              ? ` · ${formatShortTimestamp(latestJudgment.created_at)}`
                              : ""}
                          </span>
                        </div>
                        <p className="whitespace-pre-line text-sm leading-relaxed text-stone-900">
                          {analysisSummary.fullSummaryText || analysisSummary.headline}
                        </p>
                        {analysisSummary.rationale && (
                          <p className="mt-2.5 border-t border-stone-200/80 pt-2.5 text-xs leading-relaxed text-stone-700">
                            <span className="font-bold text-stone-800">Readiness note: </span>
                            {analysisSummary.rationale}
                          </p>
                        )}
                      </div>

                      {(analysisSummary.strengths.length > 0 ||
                        analysisSummary.focusAreas.length > 0) && (
                        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                          {/* Going well */}
                          <div className="rounded-xl border border-emerald-200/80 bg-emerald-50/50 p-3.5">
                            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-emerald-800">
                              <CheckCircle2 className="h-3.5 w-3.5" />
                              <span>Strengths</span>
                            </div>
                            {analysisSummary.strengths.length > 0 ? (
                              <ul className="space-y-1 text-xs text-emerald-950">
                                {analysisSummary.strengths.map((s) => (
                                  <li
                                    key={s.label}
                                    className="flex items-center justify-between gap-2"
                                  >
                                    <span className="font-bold">{s.label}</span>
                                    <span className="text-emerald-700">{s.detail}</span>
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              <p className="text-xs text-emerald-900/80">
                                Building confidence across current practice skills.
                              </p>
                            )}
                          </div>

                          {/* Focus areas */}
                          <div className="rounded-xl border border-amber-200/80 bg-amber-50/50 p-3.5">
                            <div className="mb-1.5 flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-amber-800">
                              <Target className="h-3.5 w-3.5" />
                              <span>Focus Next</span>
                            </div>
                            {analysisSummary.focusAreas.length > 0 ? (
                              <ul className="space-y-2 text-xs text-amber-950">
                                {analysisSummary.focusAreas.map((f) => (
                                  <li key={f.skillId}>
                                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                                      <span className="font-bold">{f.label}</span>
                                      <span className="rounded-md bg-white/90 px-1.5 py-0.5 font-mono text-[10px] font-bold text-amber-900 ring-1 ring-amber-200">
                                        {f.badge}
                                      </span>
                                    </div>
                                    <p className="mt-0.5 leading-snug text-amber-900/90">
                                      {f.note}
                                    </p>
                                  </li>
                                ))}
                              </ul>
                            ) : (
                              <p className="text-xs text-amber-900/80">
                                No extra skill adjustments recommended right now.
                              </p>
                            )}
                          </div>
                        </div>
                      )}

                      {analysisSummary.recommendedWords.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                          <span className="flex items-center gap-1 text-xs font-bold text-indigo-800">
                            <Sparkles className="h-3.5 w-3.5" />
                            <span>Words to revisit:</span>
                          </span>
                          {analysisSummary.recommendedWords.map((w) => (
                            <span
                              key={w}
                              className="rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-0.5 text-xs font-bold text-indigo-900"
                            >
                              {w}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-dashed border-stone-300 bg-stone-50 p-4">
                      <p className="text-sm text-stone-600">
                        No integrated sitting analysis yet. Complete a lesson or word card check-in, or click &ldquo;Run Judge Now&rdquo; to summarize lessons, Showtime reading, and word cards together.
                      </p>
                      <button
                        type="button"
                        onClick={() => selectTab("analysis")}
                        className="text-xs font-bold text-indigo-700 hover:underline"
                      >
                        Go to Analysis tab →
                      </button>
                    </div>
                  )}
                </section>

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

                {/* Dynamic Content & Rewards Card */}
                <section
                  data-testid="dynamic-content-card"
                  className="rounded-2xl border border-teal-200 bg-white p-5 shadow-sm"
                >
                  <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
                    <div className="flex items-center gap-2.5">
                      <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-teal-100 text-teal-800">
                        <Sparkles className="h-5 w-5" />
                      </span>
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-lg font-bold text-stone-900">
                            Dynamic Content &amp; Rewards
                          </h2>
                          {dynamicStatus && (
                            <span
                              className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                                dynamicStatus.auto_generation_enabled
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-stone-200 text-stone-700"
                              }`}
                            >
                              {dynamicStatus.auto_generation_enabled
                                ? "Auto-gen On"
                                : "Auto-gen Off"}
                            </span>
                          )}
                        </div>
                        <p className="text-xs text-stone-500">
                          Fresh unseen sentences, games, mini-books, stickers &amp; backgrounds tailored to interests
                        </p>
                      </div>
                    </div>

                    <button
                      type="button"
                      data-testid="dynamic-refill-btn"
                      disabled={
                        refillingDynamic ||
                        !dynamicStatus ||
                        !dynamicStatus.auto_generation_enabled
                      }
                      onClick={() => void handleTriggerDynamicRefill()}
                      title={
                        dynamicStatus && !dynamicStatus.auto_generation_enabled
                          ? "Automatic dynamic generation is currently disabled in server config"
                          : "Queue a fresh batch of dynamic content"
                      }
                      className="tactile-btn inline-flex h-10 items-center gap-1.5 rounded-xl bg-teal-700 px-3.5 text-xs font-bold text-white shadow-sm hover:bg-teal-800 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <RefreshCw
                        className={`h-3.5 w-3.5 ${refillingDynamic ? "animate-spin" : ""}`}
                      />
                      <span>
                        {refillingDynamic ? "Queuing..." : "Generate Fresh Content"}
                      </span>
                    </button>
                  </div>

                  {dynamicError && (
                    <div className="mb-3 rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2 text-xs font-bold text-rose-700">
                      {dynamicError}
                    </div>
                  )}

                  {dynamicMessage && (
                    <div className="mb-3 rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs font-bold text-emerald-800">
                      {dynamicMessage}
                    </div>
                  )}

                  {dynamicStatus ? (
                    <div className="flex flex-col gap-3">
                      {!dynamicStatus.auto_generation_enabled && (
                        <p className="rounded-xl border border-stone-200 bg-stone-50 px-3.5 py-2 text-xs text-stone-600">
                          Automatic background generation is turned off on this server. You can still update interests &amp; themes below for future runs.
                        </p>
                      )}

                      {/* Buffer Counts */}
                      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                        {[
                          { label: "Silly Sentences", value: dynamicStatus.counts.silly_unseen },
                          { label: "Word Doors", value: dynamicStatus.counts.door_unseen },
                          { label: "Switch-It Chains", value: dynamicStatus.counts.chain_unseen },
                          { label: "Mini-Books", value: dynamicStatus.counts.book_unseen },
                          { label: "Dynamic Stickers", value: dynamicStatus.counts.sticker_uncollected },
                          { label: "Backgrounds", value: dynamicStatus.counts.background_count },
                        ].map((item) => (
                          <div
                            key={item.label}
                            className="rounded-xl border border-stone-200 bg-stone-50/70 px-3 py-2.5"
                          >
                            <p className="text-xl font-extrabold leading-tight text-stone-900">
                              {item.value}
                            </p>
                            <p className="mt-0.5 text-[11px] font-semibold text-stone-500">
                              {item.label}
                            </p>
                          </div>
                        ))}
                      </div>

                      {/* Dynamic Cast Memory */}
                      {dynamicStatus.cast_memory && dynamicStatus.cast_memory.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-xs font-bold text-stone-600">
                            Cast memory:
                          </span>
                          {dynamicStatus.cast_memory.map((name) => (
                            <span
                              key={name}
                              className="rounded-full border border-teal-200 bg-teal-50 px-2.5 py-0.5 text-xs font-semibold text-teal-900"
                            >
                              {name}
                            </span>
                          ))}
                        </div>
                      )}

                      {/* Editable Interests & Themes */}
                      <form
                        onSubmit={(e) => void handleSaveDynamicInterests(e)}
                        className="flex flex-wrap items-center gap-2 rounded-xl border border-stone-200 bg-stone-50/80 p-3"
                      >
                        <label
                          htmlFor="dynamic-interests-input"
                          className="text-xs font-bold uppercase tracking-wider text-stone-500"
                        >
                          Interests &amp; Themes
                        </label>
                        <input
                          id="dynamic-interests-input"
                          data-testid="dynamic-interests-input"
                          type="text"
                          value={dynamicInterestsDraft}
                          onChange={(e) => {
                            setDynamicInterestsDraft(e.target.value);
                            setDynamicMessage(null);
                            setDynamicError(null);
                          }}
                          placeholder="e.g. dinosaurs, space rockets, baking, ocean animals"
                          className="min-w-[200px] flex-1 rounded-xl border border-stone-300 bg-white px-3 py-1.5 text-sm font-medium text-stone-900"
                        />
                        <button
                          type="submit"
                          data-testid="dynamic-interests-save-btn"
                          disabled={savingInterests}
                          className="tactile-btn inline-flex h-9 items-center gap-1.5 rounded-xl bg-stone-900 px-4 text-xs font-bold text-white hover:bg-stone-800 disabled:opacity-50"
                        >
                          <Save className="h-3.5 w-3.5" />
                          <span>{savingInterests ? "Saving..." : "Save"}</span>
                        </button>
                      </form>
                    </div>
                  ) : (
                    <p className="rounded-xl bg-stone-50 p-4 text-sm text-stone-500">
                      Dynamic content status is unavailable right now.
                    </p>
                  )}
                </section>
              </div>
            )}

            {/* ==================== ANALYSIS TAB (Telemetry + Confusions + Full Judge) ==================== */}
            {activeTab === "analysis" && (
              <div className="flex flex-col gap-5" data-testid="parent-lab-analysis-tab">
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
              </div>
            )}

            {/* ==================== SKILLS & MAP TAB ==================== */}
            {activeTab === "skills" && (
            <div className="flex flex-col gap-5" data-testid="parent-lab-skills-tab">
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
            </div>
            )}

            {/* ==================== SMART REVIEW TAB ==================== */}
            {activeTab === "review" && (
            <div className="flex flex-col gap-5" data-testid="parent-lab-review-tab">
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
            </div>
            )}

            {/* ==================== ANALYSIS TAB (Judge Panel) ==================== */}
            {activeTab === "analysis" && (
            <div className="flex flex-col gap-5">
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
                      Unified multimodal analysis over lessons, Showtime reading, Smart Review word cards &amp; up-to-15-min reading audio clips (gemini-4-hydrogen)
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

            {overview.judgments.length > 1 && (
              <section className="rounded-2xl border border-stone-200 bg-white p-5 shadow-sm">
                <h3 className="mb-3 text-base font-bold text-stone-900">
                  Earlier Analyses ({overview.judgments.length - 1})
                </h3>
                <div className="flex flex-col gap-2.5">
                  {overview.judgments.slice(1, 6).map((j) => (
                    <div
                      key={j.id}
                      className="rounded-xl border border-stone-200 bg-stone-50/70 p-3.5 text-xs"
                    >
                      <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2 text-stone-500">
                        <span className="font-bold text-stone-700">
                          {j.model_id}
                          {j.ready_to_advance !== undefined && (
                            <span
                              className={`ml-2 rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                                j.ready_to_advance
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-amber-100 text-amber-800"
                              }`}
                            >
                              {j.ready_to_advance ? "Ready" : "Consolidating"}
                            </span>
                          )}
                        </span>
                        <span>{formatShortTimestamp(j.created_at)}</span>
                      </div>
                      <p className="whitespace-pre-line text-sm leading-relaxed text-stone-800">
                        {j.summary_text}
                      </p>
                      {j.mastery_rationale && (
                        <p className="mt-1.5 text-xs leading-relaxed text-stone-600">
                          <span className="font-bold text-stone-700">Readiness note: </span>
                          {j.mastery_rationale}
                        </p>
                      )}
                    </div>
                  ))}
                </div>
              </section>
            )}
            </div>
            )}

            {/* ==================== AUDIO & MIC TAB ==================== */}
            {activeTab === "audio" && (
            <div className="flex flex-col gap-5" data-testid="parent-lab-audio-tab">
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
            </div>
            )}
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

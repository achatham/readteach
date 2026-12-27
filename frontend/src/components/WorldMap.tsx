import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  BookOpen,
  Bookmark,
  Castle,
  Check,
  Film,
  Gem,
  Layers,
  Lock,
  LockOpen,
  Mic,
  MicOff,
  Music,
  Play,
  SkipForward,
  SlidersHorizontal,
  Sparkles,
  Star,
  Theater,
  UserCheck,
  Users,
  VolumeX,
  X,
} from "lucide-react";
import { updateCompanion } from "../api";
import { player } from "../audio/player";
import { recorder, type MicPermissionState } from "../audio/recorder";
import { mapMusic } from "../audio/mapMusic";
import { soundFx } from "../audio/soundFx";
import { telemetry } from "../telemetry/events";
import type { DanceStyle, MapNode, MapResponse, VideoItem } from "../types";
import { CompanionAvatar } from "./CompanionAvatar";

interface WorldMapProps {
  mapData: MapResponse;
  activeChildId: string;
  soloLocked?: boolean;
  onToggleSoloLock?: (locked: boolean) => void;
  onStartNode: (node: MapNode) => void;
  onOpenVideo: (video: VideoItem) => void;
  onOpenSoloHub: () => void;
  onOpenStickerCastle: () => void;
  onOpenBookshelf: () => void;
  onOpenSmartReview: () => void;
  onOpenParentLab: () => void;
  onOpenPlacement?: () => void;
  onRefreshMap: () => void;
  musicActive?: boolean;
}

// 16 stepping-stone positions (% x, % y) curving playfully across the 4 realms
const NODE_COORDS: { x: number; y: number }[] = [
  // Unit 1: Rainbow Meadow (0-25%)
  { x: 5.5, y: 66 },
  { x: 11, y: 40 },
  { x: 16.5, y: 64 },
  { x: 21.5, y: 36 },
  // Unit 2: Fairy Cake Castle (25-50%)
  { x: 30, y: 58 },
  { x: 35.5, y: 34 },
  { x: 41, y: 60 },
  { x: 46, y: 34 },
  // Unit 3: Fuzzy Puppet Theater (50-75%)
  { x: 55, y: 58 },
  { x: 60.5, y: 35 },
  { x: 66, y: 62 },
  { x: 71, y: 33 },
  // Unit 4: Cozy Thimble Garden (75-100%)
  { x: 80, y: 60 },
  { x: 85.5, y: 36 },
  { x: 91, y: 62 },
  { x: 95, y: 34 },
];

const CHAPTER_BACKDROPS: Array<
  Array<{ img: string; tint: string }>
> = [
  // Land 1 (Chapter 1 — Units 1-4)
  [
    { img: "/api/media/art/realms/realm_1.webp", tint: "from-sky-200/35 via-transparent to-emerald-950/15" },
    { img: "/api/media/art/realms/realm_2.webp", tint: "from-pink-200/35 via-transparent to-purple-950/15" },
    { img: "/api/media/art/realms/realm_3.webp", tint: "from-indigo-200/35 via-transparent to-amber-950/15" },
    { img: "/api/media/art/realms/realm_4.webp", tint: "from-teal-200/35 via-transparent to-emerald-950/15" },
  ],
  // Land 2 (Chapter 2 — Units 5-8)
  [
    { img: "/api/media/art/realms/realm_5.webp", tint: "from-sky-300/30 via-transparent to-indigo-950/15" },
    { img: "/api/media/art/realms/realm_6.webp", tint: "from-rose-200/35 via-transparent to-cyan-950/15" },
    { img: "/api/media/art/realms/realm_7.webp", tint: "from-amber-200/30 via-transparent to-emerald-950/15" },
    { img: "/api/media/art/realms/realm_8.webp", tint: "from-violet-200/35 via-transparent to-amber-950/15" },
  ],
];

const DANCE_OPTIONS: DanceStyle[] = ["rainbow_twirl", "muppet_wiggle", "fairy_spin"];

export const WorldMap: React.FC<WorldMapProps> = ({
  mapData,
  activeChildId,
  soloLocked = false,
  onToggleSoloLock,
  onStartNode,
  onOpenVideo,
  onOpenSoloHub,
  onOpenStickerCastle,
  onOpenBookshelf,
  onOpenSmartReview,
  onOpenParentLab,
  onOpenPlacement,
  onRefreshMap,
  musicActive = true,
}) => {
  const [micState, setMicState] = useState<MicPermissionState>(recorder.getState());
  const [musicMuted, setMusicMuted] = useState<boolean>(mapMusic.isMuted());
  const [trackName, setTrackName] = useState<string>(mapMusic.getTrackName());
  const [closetOpen, setClosetOpen] = useState(false);
  const [theaterOpen, setTheaterOpen] = useState(false);
  const [savingCloset, setSavingCloset] = useState(false);
  const [previewDance, setPreviewDance] = useState<DanceStyle | null>(null);
  const [lockedShakeId, setLockedShakeId] = useState<string | null>(null);
  const [companionBubble, setCompanionBubble] = useState<string | null>(null);
  const [shelfPulse, setShelfPulse] = useState(false);

  // Solo Lock 1s hold-to-unlock
  const [soloUnlockProgress, setSoloUnlockProgress] = useState(0);
  const [soloLockHint, setSoloLockHint] = useState(false);
  const soloHoldTimerRef = useRef<number | null>(null);
  const soloHoldStartRef = useRef<number>(0);
  const soloBubbleTimerRef = useRef<number | null>(null);

  // Parent hold-2s + simple arithmetic gate
  const [holdProgress, setHoldProgress] = useState(0);
  const [holdHint, setHoldHint] = useState(false);
  const [gateOpen, setGateOpen] = useState(false);
  const [gateA, setGateA] = useState(3);
  const [gateB, setGateB] = useState(4);
  const [gateAnswer, setGateAnswer] = useState("");
  const [gateError, setGateError] = useState(false);
  const holdTimerRef = useRef<number | null>(null);
  const holdHintTimerRef = useRef<number | null>(null);
  const holdStartRef = useRef<number>(0);

  useEffect(() => {
    return recorder.subscribe(setMicState);
  }, []);

  useEffect(() => {
    const unsub = mapMusic.subscribe(() => {
      setMusicMuted(mapMusic.isMuted());
      setTrackName(mapMusic.getTrackName());
    });
    if (musicActive) {
      mapMusic.start();
    } else {
      mapMusic.stop();
    }
    return () => {
      unsub();
      mapMusic.stop();
    };
  }, [musicActive]);

  useEffect(() => {
    return () => {
      if (holdTimerRef.current !== null) {
        window.clearInterval(holdTimerRef.current);
      }
      if (holdHintTimerRef.current !== null) {
        window.clearTimeout(holdHintTimerRef.current);
      }
      if (soloHoldTimerRef.current !== null) {
        window.clearInterval(soloHoldTimerRef.current);
      }
      if (soloBubbleTimerRef.current !== null) {
        window.clearTimeout(soloBubbleTimerRef.current);
      }
    };
  }, []);

  const allNodes = mapData.nodes;
  const chapterCount = Math.max(1, Math.ceil(allNodes.length / 16));
  const land2Nodes = useMemo(() => allNodes.slice(16, 32), [allNodes]);
  const land2Unlocked = useMemo(
    () => land2Nodes.some((n) => n.status !== "locked"),
    [land2Nodes]
  );
  const land1Completed = useMemo(
    () => allNodes.slice(0, 16).length === 16 && allNodes.slice(0, 16).every((n) => n.status === "completed"),
    [allNodes]
  );
  const defaultChapter = useMemo(() => {
    if (chapterCount <= 1) return 0;
    const firstUnlocked = allNodes.findIndex((n) => n.status === "unlocked");
    if (firstUnlocked >= 16) return 1;
    if (firstUnlocked >= 0) return 0;
    return land2Unlocked ? 1 : 0;
  }, [allNodes, chapterCount, land2Unlocked]);

  const [selectedChapter, setSelectedChapter] = useState<number>(defaultChapter);
  const prevLand2UnlockedRef = useRef<boolean>(land2Unlocked);
  const prevChildIdRef = useRef<string>(activeChildId);

  useEffect(() => {
    if (prevChildIdRef.current !== activeChildId) {
      prevChildIdRef.current = activeChildId;
      setSelectedChapter(defaultChapter);
    } else if (!prevLand2UnlockedRef.current && land2Unlocked) {
      setSelectedChapter(1);
    }
    prevLand2UnlockedRef.current = land2Unlocked;
  }, [activeChildId, defaultChapter, land2Unlocked]);

  const safeChapter = Math.max(0, Math.min(chapterCount - 1, selectedChapter));
  const nodes = useMemo(
    () => allNodes.slice(safeChapter * 16, (safeChapter + 1) * 16),
    [allNodes, safeChapter]
  );
  const activeBackdrops = CHAPTER_BACKDROPS[safeChapter] ?? CHAPTER_BACKDROPS[0];

  const currentActiveNodeIdx = useMemo(() => {
    const firstUnlocked = nodes.findIndex((n) => n.status === "unlocked");
    if (firstUnlocked >= 0) return firstUnlocked;
    let lastCompleted = -1;
    nodes.forEach((n, idx) => {
      if (n.status === "completed") lastCompleted = idx;
    });
    if (lastCompleted >= 0) return lastCompleted;
    return 0;
  }, [nodes]);

  const pathD = useMemo(() => {
    const pts = nodes.map((_, i) => NODE_COORDS[i] ?? { x: 8 + i * 7.5, y: 50 });
    if (pts.length === 0) return "";
    return pts
      .map((p, idx) => {
        if (idx === 0) return `M ${p.x} ${p.y}`;
        const prev = pts[idx - 1];
        const cx = (prev.x + p.x) / 2;
        return `C ${cx} ${prev.y}, ${cx} ${p.y}, ${p.x} ${p.y}`;
      })
      .join(" ");
  }, [nodes]);

  const startHoldParent = (e: React.PointerEvent<HTMLButtonElement>) => {
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // Ignore synthetic/mouse pointer capture errors
    }
    if (holdTimerRef.current !== null) window.clearInterval(holdTimerRef.current);
    setHoldHint(false);
    holdStartRef.current = performance.now();
    setHoldProgress(8);
    holdTimerRef.current = window.setInterval(() => {
      const elapsed = performance.now() - holdStartRef.current;
      const pct = Math.min(100, (elapsed / 2000) * 100);
      setHoldProgress(pct);
      if (pct >= 100) {
        if (holdTimerRef.current !== null) {
          window.clearInterval(holdTimerRef.current);
          holdTimerRef.current = null;
        }
        setHoldProgress(0);
        const a = 2 + Math.floor(Math.random() * 5);
        const b = 2 + Math.floor(Math.random() * 5);
        setGateA(a);
        setGateB(b);
        setGateAnswer("");
        setGateError(false);
        setGateOpen(true);
      }
    }, 50);
  };

  const cancelHoldParent = () => {
    const wasHolding = holdTimerRef.current !== null;
    const elapsed = performance.now() - holdStartRef.current;
    if (holdTimerRef.current !== null) {
      window.clearInterval(holdTimerRef.current);
      holdTimerRef.current = null;
    }
    setHoldProgress(0);
    if (wasHolding && elapsed < 1900) {
      setHoldHint(true);
      if (holdHintTimerRef.current !== null) {
        window.clearTimeout(holdHintTimerRef.current);
      }
      holdHintTimerRef.current = window.setTimeout(() => {
        setHoldHint(false);
        holdHintTimerRef.current = null;
      }, 2200);
    }
  };

  const submitGate = (e?: React.FormEvent) => {
    e?.preventDefault();
    if (Number(gateAnswer.trim()) === gateA + gateB) {
      setGateOpen(false);
      onOpenParentLab();
    } else {
      setGateError(true);
      setGateAnswer("");
    }
  };

  const triggerSoloLockFeedback = (targetId: string) => {
    soundFx.playTileTap();
    void player.playUrl("/api/media/audio/prompts/solo_save_together.mp3");
    setCompanionBubble("Save for Together Time! Tap Solo Play below!");
    setShelfPulse(true);
    if (soloBubbleTimerRef.current !== null) {
      window.clearTimeout(soloBubbleTimerRef.current);
    }
    soloBubbleTimerRef.current = window.setTimeout(() => {
      setCompanionBubble(null);
      setShelfPulse(false);
    }, 3400);
    telemetry.track(activeChildId, {
      session_id: "map",
      mode: "map",
      screen: "world_map",
      event_type: "solo_lock_nudge",
      target_id: targetId,
    });
  };

  const handleSoloLockPointerDown = (e: React.PointerEvent<HTMLButtonElement>) => {
    if (!soloLocked) {
      soundFx.playTileTap();
      onToggleSoloLock?.(true);
      telemetry.track(activeChildId, {
        session_id: "map",
        mode: "map",
        screen: "world_map",
        event_type: "solo_lock_enabled",
      });
      return;
    }
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // ignore synthetic event capture errors
    }
    if (soloHoldTimerRef.current !== null) window.clearInterval(soloHoldTimerRef.current);
    setSoloLockHint(false);
    soloHoldStartRef.current = performance.now();
    setSoloUnlockProgress(10);
    soloHoldTimerRef.current = window.setInterval(() => {
      const elapsed = performance.now() - soloHoldStartRef.current;
      const pct = Math.min(100, (elapsed / 1000) * 100);
      setSoloUnlockProgress(pct);
      if (pct >= 100) {
        if (soloHoldTimerRef.current !== null) {
          window.clearInterval(soloHoldTimerRef.current);
          soloHoldTimerRef.current = null;
        }
        setSoloUnlockProgress(0);
        soundFx.playStarShine();
        onToggleSoloLock?.(false);
        telemetry.track(activeChildId, {
          session_id: "map",
          mode: "map",
          screen: "world_map",
          event_type: "solo_lock_disabled",
        });
      }
    }, 50);
  };

  const cancelSoloLockHold = () => {
    if (!soloLocked) return;
    const wasHolding = soloHoldTimerRef.current !== null;
    const elapsed = performance.now() - soloHoldStartRef.current;
    if (soloHoldTimerRef.current !== null) {
      window.clearInterval(soloHoldTimerRef.current);
      soloHoldTimerRef.current = null;
    }
    setSoloUnlockProgress(0);
    if (wasHolding && elapsed < 950) {
      setSoloLockHint(true);
      window.setTimeout(() => setSoloLockHint(false), 1800);
    }
  };

  const handleNodeClick = (node: MapNode) => {
    if (soloLocked) {
      setLockedShakeId(node.node_id);
      window.setTimeout(() => setLockedShakeId(null), 500);
      triggerSoloLockFeedback(node.node_id);
      return;
    }
    if (node.status === "locked") {
      soundFx.playOopsTone();
      setLockedShakeId(node.node_id);
      window.setTimeout(() => setLockedShakeId(null), 500);
      return;
    }
    soundFx.playTileTap();
    onStartNode(node);
  };

  const handleChooseCompanion = async (avatarId: string) => {
    setSavingCloset(true);
    soundFx.playSuccessChime();
    try {
      await updateCompanion(activeChildId, avatarId, mapData.profile.equipped_props ?? []);
      setPreviewDance(DANCE_OPTIONS[Math.floor(Math.random() * DANCE_OPTIONS.length)]);
      window.setTimeout(() => setPreviewDance(null), 2600);
      onRefreshMap();
    } finally {
      setSavingCloset(false);
    }
  };

  const handleToggleProp = async (propId: string) => {
    setSavingCloset(true);
    soundFx.playStarShine();
    const current = mapData.profile.equipped_props ?? [];
    const next = current.includes(propId)
      ? current.filter((p) => p !== propId)
      : [...current, propId];
    try {
      await updateCompanion(activeChildId, mapData.profile.avatar_id, next);
      onRefreshMap();
    } finally {
      setSavingCloset(false);
    }
  };

  const companionCoords = NODE_COORDS[currentActiveNodeIdx] ?? { x: 12, y: 60 };

  const rewardVideos = mapData.reward_videos ?? [];
  const unlockedRewardVideos = rewardVideos.filter((v) => v.unlocked && v.video_url);
  const [, setSeenVideosVersion] = useState(0);

  let unseenRewardVideoCount = 0;
  try {
    const key = `readquest_seen_reward_videos_${mapData.profile.id}`;
    const seen = new Set<string>(JSON.parse(window.localStorage.getItem(key) || "[]") as string[]);
    unseenRewardVideoCount = unlockedRewardVideos.filter((v) => !seen.has(v.video_id)).length;
  } catch {
    unseenRewardVideoCount = unlockedRewardVideos.length;
  }

  const handleOpenTheater = () => {
    soundFx.playTileTap();
    try {
      const key = `readquest_seen_reward_videos_${mapData.profile.id}`;
      const existing = JSON.parse(window.localStorage.getItem(key) || "[]") as string[];
      const merged = new Set(existing);
      for (const v of unlockedRewardVideos) merged.add(v.video_id);
      window.localStorage.setItem(key, JSON.stringify(Array.from(merged)));
      setSeenVideosVersion((n) => n + 1);
    } catch {
      // ignore storage errors
    }
    setTheaterOpen(true);
  };

  let unseenStickerCount = 0;
  try {
    const key = `readquest_seen_stickers_${mapData.profile.id}`;
    const seen = new Set<string>(JSON.parse(window.localStorage.getItem(key) || "[]") as string[]);
    unseenStickerCount = mapData.stickers.filter(
      (s) => s.placed_x === null && !seen.has(s.id)
    ).length;
  } catch {
    unseenStickerCount = mapData.stickers.filter((s) => s.placed_x === null).length;
  }

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col overflow-hidden bg-gradient-to-b from-[#bae6fd] via-[#fef3c7] to-[#fde68a]">
      {/* 4 Illustrated Realm Backdrops blended side-by-side with soft feathered seams */}
      <div className="pointer-events-none absolute inset-0">
        <div className="grid h-full w-full grid-cols-4 opacity-80">
          {activeBackdrops.map((realm) => (
            <div key={realm.img} className="relative overflow-hidden">
              <img
                src={realm.img}
                alt=""
                className="h-full w-full object-cover"
              />
              <div className={`absolute inset-0 bg-gradient-to-b ${realm.tint}`} />
            </div>
          ))}
        </div>
        <div
          aria-hidden="true"
          className="absolute inset-y-0 left-[25%] w-14 -translate-x-1/2 bg-gradient-to-r from-transparent via-amber-50/70 to-transparent"
        />
        <div
          aria-hidden="true"
          className="absolute inset-y-0 left-[50%] w-14 -translate-x-1/2 bg-gradient-to-r from-transparent via-pink-50/70 to-transparent"
        />
        <div
          aria-hidden="true"
          className="absolute inset-y-0 left-[75%] w-14 -translate-x-1/2 bg-gradient-to-r from-transparent via-teal-50/70 to-transparent"
        />
      </div>

      {/* Top Rainbow Star Constellation Sky & Subtle Adult Utility Strip */}
      <header className="relative z-20 flex flex-wrap items-center justify-between gap-2 px-4 pt-3 sm:px-6">
        {/* Constellation Sky Pill */}
        <div
          aria-label={`Stars earned: ${mapData.total_stars}`}
          className="flex items-center gap-2 rounded-full border-2 border-white/80 bg-[#241645]/82 px-4 py-2 shadow-lg backdrop-blur-md"
        >
          <div className="flex items-center gap-1.5">
            {nodes.map((n, idx) => {
              const lit = n.status === "completed";
              return (
                <span
                  key={n.node_id}
                  style={{ animationDelay: `${idx * 150}ms` }}
                  className={`inline-flex items-center justify-center transition-transform ${
                    lit ? "animate-star-twinkle scale-110 text-amber-300" : "text-white/25"
                  }`}
                >
                  <Star
                    className={`h-4 w-4 sm:h-5 sm:w-5 ${
                      lit ? "fill-amber-300 drop-shadow-[0_0_6px_rgba(252,211,77,0.9)]" : ""
                    }`}
                  />
                </span>
              );
            })}
          </div>
          <span className="ml-2 rounded-full bg-amber-400 px-2.5 py-0.5 text-sm font-bold text-[#241645]">
            {mapData.total_stars}
          </span>
        </div>

        {/* Subtle Parent & Active Profile Badge */}
        <div className="flex items-center gap-2">
          {/* Calm non-interactive active profile pill (switch inside Parent Lab) */}
          <div
            aria-label={`Active profile: ${mapData.profile.name}`}
            className="flex h-11 items-center gap-1.5 rounded-full border-2 border-white/75 bg-white/85 px-4 text-sm font-bold text-[#4b3f5e] shadow-md backdrop-blur-sm"
          >
            <UserCheck className="h-4 w-4 text-pink-500" />
            <span>{mapData.profile.name}</span>
          </div>

          {/* Compact Map Music Toggle & Track Switcher */}
          <div className="flex h-12 items-center rounded-full border-2 border-white/80 bg-white/85 px-1.5 shadow-md backdrop-blur-sm">
            <button
              type="button"
              onClick={() => {
                mapMusic.toggleMute();
              }}
              aria-label={musicMuted ? "Unmute map music" : "Mute map music"}
              title={musicMuted ? "Turn on map music" : `Playing: ${trackName} (tap to mute)`}
              className={`tactile-btn flex h-9 items-center gap-1.5 rounded-full px-2.5 text-xs font-bold transition-colors ${
                musicMuted
                  ? "text-[#7a6b8e] hover:bg-purple-100/70"
                  : "bg-violet-500 text-white shadow-sm"
              }`}
            >
              {musicMuted ? <VolumeX className="h-4 w-4" /> : <Music className="h-4 w-4" />}
              <span className="hidden md:inline">{musicMuted ? "Music Off" : trackName}</span>
            </button>
            {!musicMuted && (
              <button
                type="button"
                onClick={() => {
                  soundFx.playTileTap();
                  mapMusic.nextTrack();
                }}
                aria-label="Next music track"
                title="Next whimsical track"
                className="tactile-btn ml-1 flex h-8 w-8 items-center justify-center rounded-full text-violet-600 hover:bg-violet-100"
              >
                <SkipForward className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          {/* Compact Mic Status Badge (Parent grants mic permission once on tablet) */}
          <button
            type="button"
            onClick={() => {
              void recorder.requestPermission();
            }}
            aria-label={
              micState === "granted" ? "Microphone enabled" : "Enable microphone for recordings"
            }
            title={
              micState === "granted"
                ? "Mic Ready (background recording active)"
                : "Tap once to enable tablet microphone"
            }
            className={`tactile-btn flex h-12 items-center gap-1.5 rounded-full border-2 border-white/80 px-3.5 text-xs font-bold shadow-md backdrop-blur-sm ${
              micState === "granted"
                ? "bg-emerald-500/90 text-white"
                : micState === "denied"
                  ? "bg-rose-500/85 text-white"
                  : "bg-white/85 text-[#4b3f5e]"
            }`}
          >
            {micState === "granted" ? (
              <Mic className="h-4 w-4" />
            ) : (
              <MicOff className="h-4 w-4" />
            )}
            <span className="hidden sm:inline">
              {micState === "granted" ? "Mic On" : micState === "denied" ? "Mic Blocked" : "Mic"}
            </span>
          </button>

          {/* 1-Tap Solo Lock Toggle (1-tap locks Trail & Word Cards; 1s hold unlocks) */}
          <div className="relative">
            <button
              type="button"
              data-testid="solo-lock-btn"
              aria-pressed={soloLocked}
              aria-label={
                soloLocked
                  ? "Solo Lock Active (Hold 1 second to unlock)"
                  : "Lock Trail for Solo Play"
              }
              title={
                soloLocked
                  ? "Solo Lock On — Hold 1s to unlock Trail & Word Cards"
                  : "Tap to lock Trail & Word Cards for Solo Play"
              }
              style={{
                touchAction: "none",
                WebkitTouchCallout: "none",
                WebkitUserSelect: "none",
              }}
              onContextMenu={(e) => e.preventDefault()}
              onPointerDown={handleSoloLockPointerDown}
              onPointerUp={cancelSoloLockHold}
              onPointerCancel={cancelSoloLockHold}
              className={`tactile-btn relative flex h-12 select-none items-center gap-1.5 overflow-hidden rounded-full border-2 border-white/80 px-3.5 text-xs font-bold shadow-md backdrop-blur-sm ${
                soloLocked
                  ? "bg-amber-500 text-white"
                  : "bg-white/85 text-[#4b3f5e]"
              }`}
            >
              {soloUnlockProgress > 0 && (
                <span
                  style={{ width: `${soloUnlockProgress}%` }}
                  className="pointer-events-none absolute inset-y-0 left-0 bg-emerald-400/75 transition-none"
                />
              )}
              {soloLocked ? (
                <Lock className="relative z-10 h-4 w-4" />
              ) : (
                <LockOpen className="relative z-10 h-4 w-4" />
              )}
              <span className="relative z-10 hidden sm:inline">
                {soloLocked ? "Solo Lock" : "Solo Lock"}
              </span>
            </button>
            {soloLockHint && (
              <div className="pointer-events-none absolute right-0 top-14 z-30 whitespace-nowrap rounded-full bg-[#2a2138] px-3 py-1 text-xs font-bold text-amber-200 shadow-lg">
                Hold 1 second to unlock
              </div>
            )}
          </div>

          {/* Subtle Parent View Hold-2s Button */}
          <div className="relative">
            <button
              type="button"
              aria-label="Parent Lab (Hold 2 seconds)"
              title="Hold 2 seconds for Parent Lab"
              style={{
                touchAction: "none",
                WebkitTouchCallout: "none",
                WebkitUserSelect: "none",
              }}
              onContextMenu={(e) => e.preventDefault()}
              onPointerDown={startHoldParent}
              onPointerUp={cancelHoldParent}
              onPointerCancel={cancelHoldParent}
              className="tactile-btn relative flex h-12 select-none items-center gap-1.5 overflow-hidden rounded-full border-2 border-white/80 bg-[#2a2138]/80 px-4 text-xs font-bold text-white shadow-md backdrop-blur-sm"
            >
              {holdProgress > 0 && (
                <span
                  style={{ width: `${holdProgress}%` }}
                  className="pointer-events-none absolute inset-y-0 left-0 bg-amber-400/65 transition-none"
                />
              )}
              <SlidersHorizontal className="relative z-10 h-4 w-4" />
              <span className="relative z-10 hidden sm:inline">Parent</span>
            </button>
            {holdHint && (
              <div className="pointer-events-none absolute right-0 top-14 z-30 whitespace-nowrap rounded-full bg-[#2a2138] px-3 py-1 text-xs font-bold text-amber-200 shadow-lg">
                Hold 2 seconds to open
              </div>
            )}
          </div>
        </div>
      </header>

      {/* Main Winding Stepping-Stone Trail */}
      <main className="relative z-10 min-h-0 flex-1 overflow-x-auto overflow-y-hidden scroll-contain md:overflow-hidden">
        {onOpenPlacement &&
          activeChildId !== "sandbox" &&
          mapData.profile.placement_status !== "completed" && (
            <button
              type="button"
              data-testid="world-map-placement-btn"
              onClick={onOpenPlacement}
              className="tactile-btn absolute left-1/2 top-2 z-30 flex -translate-x-1/2 items-center gap-2 rounded-full border-2 border-white bg-gradient-to-r from-sky-500 to-emerald-500 px-4 py-2 text-xs font-extrabold text-white shadow-xl hover:brightness-105 sm:text-sm"
            >
              <Sparkles className="h-4 w-4" />
              <span>
                {mapData.profile.placement_status === "in_progress"
                  ? `Resume ${mapData.profile.name}'s Placement Test`
                  : `Take ${mapData.profile.name}'s Placement Test!`}
              </span>
            </button>
          )}
        {chapterCount > 1 &&
          !(
            onOpenPlacement &&
            activeChildId !== "sandbox" &&
            mapData.profile.placement_status !== "completed"
          ) && (
            <div
              data-testid="chapter-switcher"
              className="absolute left-1/2 top-2 z-30 flex -translate-x-1/2 items-center gap-1.5 rounded-full border-2 border-white/90 bg-white/90 p-1 shadow-xl backdrop-blur-sm"
            >
              <button
                type="button"
                data-testid="land-tab-1"
                onClick={() => {
                  soundFx.playTileTap();
                  setSelectedChapter(0);
                }}
                className={`tactile-btn flex h-10 items-center gap-1.5 rounded-full px-4 text-xs font-extrabold transition-all sm:text-sm ${
                  safeChapter === 0
                    ? "bg-gradient-to-r from-emerald-400 to-teal-500 text-white shadow"
                    : "text-[#4b3f5e] hover:bg-amber-50"
                }`}
              >
                {land1Completed && <Check className="h-3.5 w-3.5 stroke-[3]" />}
                <span>Land 1</span>
              </button>
              <button
                type="button"
                data-testid="land-tab-2"
                onClick={() => {
                  if (!land2Unlocked) {
                    soundFx.playOopsTone();
                    setCompanionBubble("Finish Land 1 to unlock Land 2!");
                    if (soloBubbleTimerRef.current !== null) {
                      window.clearTimeout(soloBubbleTimerRef.current);
                    }
                    soloBubbleTimerRef.current = window.setTimeout(() => {
                      setCompanionBubble(null);
                    }, 3000);
                    return;
                  }
                  soundFx.playSuccessChime();
                  setSelectedChapter(1);
                }}
                className={`tactile-btn flex h-10 items-center gap-1.5 rounded-full px-4 text-xs font-extrabold transition-all sm:text-sm ${
                  safeChapter === 1
                    ? "bg-gradient-to-r from-fuchsia-500 via-pink-500 to-amber-400 text-white shadow"
                    : land2Unlocked
                      ? "animate-pulse bg-gradient-to-r from-amber-300 to-pink-400 text-[#2a2138] shadow"
                      : "bg-slate-100 text-slate-400"
                }`}
              >
                {!land2Unlocked ? (
                  <Lock className="h-3.5 w-3.5" />
                ) : (
                  <Sparkles className="h-3.5 w-3.5" />
                )}
                <span>Land 2</span>
              </button>
            </div>
          )}
        {allNodes.length > 0 &&
          allNodes.every((n) => n.status === "completed") && (
            <div
              data-testid="chapter-complete-pill"
              className="pointer-events-none absolute left-1/2 top-16 z-30 flex -translate-x-1/2 items-center gap-1.5 rounded-full border-2 border-amber-200 bg-gradient-to-r from-amber-400 via-yellow-300 to-amber-400 px-3.5 py-1 text-xs font-extrabold text-[#2a2138] shadow-lg"
            >
              <Star className="h-3.5 w-3.5 fill-[#2a2138] text-[#2a2138]" />
              <span>All Chapters Complete!</span>
            </div>
          )}
        {/* "Together" Duo Pill near the Trail (Trail + Word Cards) */}
        <div
          className={`absolute left-3 top-2 z-30 flex items-center gap-2 rounded-full border-2 border-white/90 bg-white/92 py-1.5 pl-3.5 pr-2 shadow-lg backdrop-blur-sm transition-opacity sm:left-5 ${
            soloLocked ? "opacity-70" : ""
          }`}
        >
          <span className="inline-flex items-center gap-1 text-xs font-bold uppercase tracking-wide text-indigo-700">
            <Users className="h-3.5 w-3.5" />
            <span>Together</span>
          </span>
          <button
            type="button"
            data-testid="word-cards-btn"
            onClick={() => {
              if (soloLocked) {
                triggerSoloLockFeedback("word_cards");
                return;
              }
              soundFx.playTileTap();
              onOpenSmartReview();
            }}
            aria-label="Word Cards"
            title="Word Cards (Together)"
            className={`tactile-btn kid-target flex h-12 items-center gap-2 rounded-full border-2 border-white px-4 text-sm font-bold text-white shadow ${
              soloLocked
                ? "bg-slate-400"
                : "bg-gradient-to-r from-emerald-400 to-green-600"
            }`}
          >
            {soloLocked ? <Lock className="h-4 w-4" /> : <Layers className="h-5 w-5" />}
            <span>Word Cards</span>
          </button>
        </div>

        <div className="relative h-full min-w-[820px] md:min-w-0">
        {/* SVG Dashed Rainbow Trail Path */}
        <svg
          viewBox="0 0 100 100"
          preserveAspectRatio="none"
          className="pointer-events-none absolute inset-0 h-full w-full"
          aria-hidden="true"
        >
          <path
            d={pathD}
            fill="none"
            stroke="rgba(255,255,255,0.65)"
            strokeWidth="2.2"
            strokeLinecap="round"
            strokeDasharray="2.5 2.5"
          />
          <path
            d={pathD}
            fill="none"
            stroke="rgba(251,191,36,0.55)"
            strokeWidth="1"
            strokeLinecap="round"
            strokeDasharray="2.5 2.5"
          />
        </svg>

        {/* Active Companion Floating Beside Current Quest */}
        <div
          style={{
            left: `${Math.min(89, Math.max(6, companionCoords.x))}%`,
            top: `${Math.max(12, companionCoords.y - 17)}%`,
          }}
          className="pointer-events-auto absolute z-20 -translate-x-1/2 -translate-y-1/2 transition-all duration-500"
        >
          <CompanionAvatar
            avatarId={mapData.profile.avatar_id}
            equippedProps={mapData.profile.equipped_props}
            speechText={companionBubble}
            size="md"
            onClick={() => {
              soundFx.playStarShine();
              setClosetOpen(true);
            }}
          />
        </div>

        {/* 12 Stepping-Stone Quest Medallions (Zero-Text for Child) */}
        {nodes.map((node, idx) => {
          const coord = NODE_COORDS[idx] ?? { x: 8 + idx * 7.5, y: 50 };
          const isCompleted = node.status === "completed";
          const isUnlocked = node.status === "unlocked";
          const isLocked = node.status === "locked";
          const isShowtime = node.node_type === "showtime";

          return (
            <button
              key={node.node_id}
              type="button"
              data-node-id={node.node_id}
              data-status={node.status}
              aria-label={`Quest ${node.node_id}: ${node.title}`}
              style={{ left: `${coord.x}%`, top: `${coord.y}%` }}
              onClick={() => handleNodeClick(node)}
              className={`tactile-btn kid-target absolute z-20 flex h-[72px] w-[72px] -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-4 shadow-xl transition-all sm:h-20 sm:w-20 ${
                lockedShakeId === node.node_id ? "animate-wobble" : ""
              } ${
                isCompleted
                  ? "border-amber-200 bg-gradient-to-br from-emerald-400 to-teal-500 text-white"
                  : isUnlocked
                    ? isShowtime
                      ? "border-white bg-gradient-to-br from-rose-500 via-pink-500 to-amber-400 text-white ring-8 ring-amber-300/75 animate-pulse"
                      : "border-white bg-gradient-to-br from-amber-400 via-orange-400 to-pink-500 text-white ring-8 ring-yellow-200/80"
                    : "border-white/50 bg-slate-200/80 text-slate-500 backdrop-blur-sm"
              }`}
            >
              {isLocked ? (
                <Lock className="h-7 w-7" />
              ) : isShowtime ? (
                <Theater className="h-9 w-9 drop-shadow" />
              ) : isCompleted ? (
                <Check className="h-9 w-9 stroke-[3]" />
              ) : (
                <Play className="ml-1 h-9 w-9 fill-white drop-shadow" />
              )}

              {/* Earned Star Pip */}
              {isCompleted && (
                <span className="absolute -top-2 -right-2 flex h-8 w-8 items-center justify-center rounded-full border-2 border-white bg-amber-400 text-white shadow">
                  <Star className="h-4 w-4 fill-white" />
                </span>
              )}

              {/* Saved Bookmark Spot Pip */}
              {!isLocked && (node.resume_index ?? 0) > 0 && (
                <span
                  aria-label="Saved spot"
                  title="Spot saved — tap to resume!"
                  className="absolute -top-2 -left-2 flex h-7 w-7 items-center justify-center rounded-full border-2 border-white bg-sky-500 text-white shadow"
                >
                  <Bookmark className="h-3.5 w-3.5 fill-white" />
                </span>
              )}

              {/* Unit-1/2/3 Intro Video Film Icon Indicator */}
              {!isLocked && node.intro_video_url && (
                <span className="absolute -bottom-2 -right-1 flex h-7 w-7 items-center justify-center rounded-full border-2 border-white bg-purple-600 text-white shadow">
                  <Film className="h-3.5 w-3.5" />
                </span>
              )}

              {/* Subtle numeral pill only (no reading words) */}
              <span className="absolute -bottom-3 rounded-full border border-white/80 bg-white/95 px-2 py-0.5 text-xs font-bold text-[#2a2138] shadow">
                {idx + 1}
              </span>
            </button>
          );
        })}
        </div>
      </main>

      {/* Bottom Reader's Play Shelf */}
      <section
        aria-label="Reader's Play Shelf"
        className="relative z-20 flex items-center justify-center px-4 pb-3 sm:pb-4"
      >
        <nav
          aria-label="Play corners"
          className={`flex flex-wrap items-center justify-center gap-3 rounded-[2rem] border-4 border-white/85 bg-white/75 px-4 py-2.5 shadow-2xl backdrop-blur-md transition-all sm:gap-4 sm:px-6 ${
            shelfPulse ? "ring-4 ring-amber-300 animate-pulse" : ""
          }`}
        >
          {/* Hero Glowing Solo Play Card + Rainbow Gems Pill */}
          <button
            type="button"
            data-testid="solo-play-btn"
            aria-label="Solo Play"
            title="Solo Play Corner"
            onClick={() => {
              soundFx.playSuccessChime();
              onOpenSoloHub();
            }}
            className={`tactile-btn kid-target relative flex h-[68px] items-center gap-3 rounded-3xl border-4 border-white bg-gradient-to-r from-fuchsia-500 via-pink-500 to-amber-400 px-5 text-white shadow-xl ring-4 ring-amber-200/80 sm:h-[74px] sm:px-6 ${
              shelfPulse ? "scale-105 ring-amber-300" : ""
            }`}
          >
            <Sparkles className="h-8 w-8 drop-shadow" />
            <div className="flex flex-col items-start leading-tight">
              <span className="text-base font-bold sm:text-lg">Solo Play</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-white/25 px-2 py-0.5 text-xs font-bold">
                <Gem className="h-3.5 w-3.5" />
                <span>{mapData.solo_stars ?? mapData.profile.solo_stars ?? 0}</span>
              </span>
            </div>
          </button>

          <button
            type="button"
            onClick={() => {
              soundFx.playTileTap();
              onOpenBookshelf();
            }}
            aria-label="Bookshelf"
            title="Bookshelf"
            className="tactile-btn kid-target relative flex h-[68px] w-[68px] items-center justify-center rounded-3xl border-4 border-white bg-gradient-to-br from-amber-400 to-orange-500 text-white shadow-xl sm:h-[74px] sm:w-[74px]"
          >
            <BookOpen className="h-8 w-8" />
          </button>

          <button
            type="button"
            onClick={handleOpenTheater}
            aria-label="Sound Theater"
            title="Sound Theater"
            className="tactile-btn kid-target relative flex h-[68px] w-[68px] items-center justify-center rounded-3xl border-4 border-white bg-gradient-to-br from-violet-500 to-purple-600 text-white shadow-xl sm:h-[74px] sm:w-[74px]"
          >
            <Film className="h-8 w-8" />
            {unseenRewardVideoCount > 0 && (
              <span
                data-testid="reward-video-badge"
                className="absolute -top-2 -right-2 flex h-7 min-w-[28px] items-center justify-center rounded-full border-2 border-white bg-amber-400 px-1.5 text-xs font-bold text-[#2a2138]"
              >
                {unseenRewardVideoCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              soundFx.playTileTap();
              onOpenStickerCastle();
            }}
            aria-label="Sticker Castle"
            title="Sticker Castle"
            className="tactile-btn kid-target relative flex h-[68px] w-[68px] items-center justify-center rounded-3xl border-4 border-white bg-gradient-to-br from-pink-500 to-rose-500 text-white shadow-xl sm:h-[74px] sm:w-[74px]"
          >
            <Castle className="h-8 w-8" />
            {unseenStickerCount > 0 && (
              <span
                data-testid="sticker-badge"
                className="absolute -top-2 -right-2 flex h-7 min-w-[28px] items-center justify-center rounded-full border-2 border-white bg-amber-400 px-1.5 text-xs font-bold text-[#2a2138]"
              >
                {unseenStickerCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              soundFx.playTileTap();
              setClosetOpen(true);
            }}
            aria-label="Companion & Props Closet"
            title="Companion & Props Closet"
            className="tactile-btn kid-target flex h-[68px] w-[68px] items-center justify-center rounded-3xl border-4 border-white bg-gradient-to-br from-teal-400 to-cyan-500 text-white shadow-xl sm:h-[74px] sm:w-[74px]"
          >
            <Sparkles className="h-8 w-8" />
          </button>
        </nav>
      </section>

      {/* Sound & Celebration Theater Picker Modal */}
      {theaterOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Sound Theater"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
        >
          <div className="max-h-[92dvh] w-full max-w-3xl overflow-y-auto scroll-contain rounded-[2rem] border-4 border-purple-200 bg-[#fffaf2] p-6 shadow-2xl">
            <div className="mb-5 flex items-center justify-between">
              <div className="flex items-center gap-3">
                <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-purple-600 text-white">
                  <Film className="h-7 w-7" />
                </span>
                <h2 className="text-2xl font-bold text-[#2a2138]">Sound Theater</h2>
              </div>
              <button
                type="button"
                onClick={() => setTheaterOpen(false)}
                aria-label="Close"
                className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-full bg-slate-100 text-slate-700"
              >
                <X className="h-7 w-7" />
              </button>
            </div>

            {rewardVideos.length > 0 && (
              <div data-testid="reward-video-gallery" className="mb-6">
                <div className="mb-3 flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Sparkles className="h-5 w-5 text-pink-500" />
                    <h3 className="text-lg font-bold text-[#2a2138]">Celebration Movies</h3>
                  </div>
                  <span className="rounded-full bg-pink-100 px-3 py-1 text-xs font-bold text-pink-800">
                    {unlockedRewardVideos.length} / {rewardVideos.length} Unlocked
                  </span>
                </div>
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                  {rewardVideos.map((rv) =>
                    rv.unlocked && rv.video_url ? (
                      <button
                        key={rv.video_id}
                        type="button"
                        data-testid="reward-video-unlocked"
                        data-video-id={rv.video_id}
                        onClick={() => {
                          setTheaterOpen(false);
                          onOpenVideo({
                            skill_id: rv.video_id,
                            title: rv.title,
                            video_url: rv.video_url!,
                            unlocked: true,
                          });
                        }}
                        className="tactile-btn kid-target group flex flex-col overflow-hidden rounded-3xl border-4 border-amber-300 bg-white text-left shadow-md"
                      >
                        <div className="relative aspect-video w-full overflow-hidden bg-slate-900">
                          {rv.poster_url && (
                            <img
                              src={rv.poster_url}
                              alt={rv.title}
                              className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-105"
                            />
                          )}
                          <span className="absolute inset-0 flex items-center justify-center bg-black/20">
                            <span className="flex h-12 w-12 items-center justify-center rounded-full border-2 border-white bg-gradient-to-br from-pink-500 to-amber-400 text-white shadow-lg">
                              <Play className="ml-0.5 h-6 w-6 fill-white" />
                            </span>
                          </span>
                        </div>
                        <div className="p-3">
                          <div className="text-base font-bold text-[#2a2138]">{rv.title}</div>
                          <div className="text-xs font-semibold text-purple-700">{rv.subtitle}</div>
                        </div>
                      </button>
                    ) : (
                      <div
                        key={rv.video_id}
                        data-testid="reward-video-locked"
                        className="flex flex-col items-center justify-center gap-2 rounded-3xl border-4 border-dashed border-purple-200 bg-purple-50/60 p-5 text-center text-purple-800/75"
                      >
                        <span className="flex h-12 w-12 items-center justify-center rounded-full bg-purple-100 text-purple-500">
                          <Lock className="h-6 w-6" />
                        </span>
                        <div className="text-sm font-bold text-[#2a2138]">{rv.title}</div>
                        <div className="text-xs font-semibold text-purple-700">{rv.subtitle}</div>
                      </div>
                    )
                  )}
                </div>
              </div>
            )}

            <div className="mb-3 flex items-center gap-2">
              <Film className="h-5 w-5 text-purple-600" />
              <h3 className="text-lg font-bold text-[#2a2138]">Sound Movies</h3>
            </div>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              {(mapData.videos.length > 0
                ? mapData.videos
                : [
                    { skill_id: "sh", title: "S + H = Sh!", video_url: "/api/media/videos/sh.mp4", unlocked: true },
                    { skill_id: "a_e", title: "Magic e!", video_url: "/api/media/videos/a_e.mp4", unlocked: true },
                    { skill_id: "ch", title: "C + H = Ch!", video_url: "/api/media/videos/ch.mp4", unlocked: true },
                  ]
              ).map((vid) => (
                <button
                  key={vid.skill_id}
                  type="button"
                  onClick={() => {
                    setTheaterOpen(false);
                    onOpenVideo(vid);
                  }}
                  className="tactile-btn kid-target flex flex-col items-center justify-center gap-3 rounded-3xl border-4 border-purple-200 bg-gradient-to-br from-purple-50 to-pink-50 p-6 shadow-md"
                >
                  <span className="flex h-16 w-16 items-center justify-center rounded-full bg-gradient-to-br from-purple-500 to-pink-500 text-white shadow">
                    <Play className="ml-1 h-8 w-8 fill-white" />
                  </span>
                  <span className="text-2xl font-bold text-[#2a2138]">
                    {vid.skill_id === "a_e" ? "ā_e" : vid.skill_id}
                  </span>
                  <span className="text-sm font-bold text-purple-700">{vid.title}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* Companion & Props Closet Modal */}
      {closetOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Companion & Props Closet"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
        >
          <div className="max-h-[92dvh] w-full max-w-4xl overflow-y-auto scroll-contain rounded-[2rem] border-4 border-pink-200 bg-[#fffaf2] p-6 shadow-2xl">
            <div className="mb-4 flex items-center justify-between">
              <h2 className="text-2xl font-bold text-[#2a2138]">Dress-Up Closet</h2>
              <button
                type="button"
                onClick={() => setClosetOpen(false)}
                aria-label="Close closet"
                className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-full bg-rose-100 text-rose-700"
              >
                <X className="h-7 w-7" />
              </button>
            </div>

            <div className="grid grid-cols-1 items-center gap-6 md:grid-cols-12">
              {/* Live Companion Preview */}
              <div className="flex flex-col items-center justify-center rounded-3xl border-4 border-amber-100 bg-gradient-to-b from-sky-50 to-pink-50 p-6 md:col-span-5">
                <CompanionAvatar
                  avatarId={mapData.profile.avatar_id}
                  equippedProps={mapData.profile.equipped_props}
                  danceStyle={previewDance}
                  size="xl"
                  onClick={() => {
                    soundFx.playConfettiPop();
                    setPreviewDance(DANCE_OPTIONS[Math.floor(Math.random() * DANCE_OPTIONS.length)]);
                    window.setTimeout(() => setPreviewDance(null), 2600);
                  }}
                />
                <p className="mt-4 text-sm font-bold text-purple-700">Tap friend to dance!</p>
              </div>

              {/* Companions & Earned Props */}
              <div className="flex flex-col gap-5 md:col-span-7">
                <div>
                  <p className="mb-2 text-sm font-bold uppercase tracking-wider text-slate-500">
                    Reading Buddies
                  </p>
                  <div className="grid grid-cols-4 gap-3">
                    {mapData.companions.map((comp) => {
                      const active = mapData.profile.avatar_id === comp.id;
                      return (
                        <button
                          key={comp.id}
                          type="button"
                          disabled={savingCloset}
                          onClick={() => void handleChooseCompanion(comp.id)}
                          className={`tactile-btn kid-target flex flex-col items-center gap-1.5 rounded-2xl border-3 p-2.5 ${
                            active
                              ? "border-pink-500 bg-pink-50 shadow-md"
                              : "border-slate-200 bg-white"
                          }`}
                        >
                          <img
                            src={comp.image_url}
                            alt={comp.name}
                            className="h-14 w-14 rounded-full object-cover"
                          />
                          <span className="text-sm font-bold text-[#2a2138]">{comp.name}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                <div>
                  <p className="mb-2 text-sm font-bold uppercase tracking-wider text-slate-500">
                    Earned Props
                  </p>
                  {mapData.props.length === 0 ? (
                    <div className="rounded-2xl border-2 border-dashed border-amber-300 bg-amber-50/70 p-4 text-center text-sm font-bold text-amber-800">
                      Open presents after quests to unlock tiaras, wings, glasses, and bowties!
                    </div>
                  ) : (
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                      {mapData.props.map((prop) => {
                        const equipped = (mapData.profile.equipped_props ?? []).includes(
                          prop.item_id
                        );
                        return (
                          <button
                            key={prop.item_id}
                            type="button"
                            disabled={savingCloset}
                            onClick={() => void handleToggleProp(prop.item_id)}
                            className={`tactile-btn kid-target flex flex-col items-center gap-1.5 rounded-2xl border-3 p-3 ${
                              equipped
                                ? "border-amber-500 bg-amber-50 shadow-md"
                                : "border-slate-200 bg-white"
                            }`}
                          >
                            <img
                              src={prop.image_url}
                              alt={prop.name}
                              className="h-12 w-12 object-contain"
                            />
                            <span className="text-xs font-bold text-[#2a2138]">{prop.name}</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Parent Arithmetic Gate Modal */}
      {gateOpen && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Parent check"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
        >
          <form
            onSubmit={submitGate}
            className="w-full max-w-sm rounded-3xl border-4 border-slate-200 bg-white p-6 text-center shadow-2xl"
          >
            <h2 className="mb-1 text-xl font-bold text-[#2a2138]">Grown-Up Check</h2>
            <p className="mb-4 text-sm text-slate-500">Solve to open the Parent Lab</p>
            <div className="mb-4 rounded-2xl bg-slate-100 py-3 text-3xl font-bold text-[#2a2138]">
              {gateA} + {gateB} = ?
            </div>
            <input
              type="text"
              inputMode="numeric"
              autoFocus
              value={gateAnswer}
              onChange={(e) => {
                setGateAnswer(e.target.value);
                setGateError(false);
              }}
              aria-label="Math answer"
              className="mb-3 w-full rounded-xl border-2 border-slate-300 px-4 py-2.5 text-center text-xl font-bold focus:border-purple-500 focus:outline-none"
            />
            {gateError && (
              <p className="mb-3 text-sm font-bold text-rose-600">Try again!</p>
            )}
            <div className="mb-4 grid grid-cols-5 gap-2">
              {[3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map((n) => (
                <button
                  key={n}
                  type="button"
                  onClick={() => setGateAnswer(String(n))}
                  className="tactile-btn h-12 rounded-xl bg-slate-100 text-lg font-bold text-[#2a2138]"
                >
                  {n}
                </button>
              ))}
            </div>
            <div className="flex gap-3">
              <button
                type="button"
                onClick={() => setGateOpen(false)}
                className="tactile-btn flex-1 rounded-xl bg-slate-200 py-3 font-bold text-slate-700"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="tactile-btn flex-1 rounded-xl bg-[#2a2138] py-3 font-bold text-white"
              >
                Enter Lab
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
};

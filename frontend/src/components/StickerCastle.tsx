import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, Castle } from "lucide-react";
import { getDynamicStatus, placeSticker } from "../api";
import { soundFx } from "../audio/soundFx";
import type { PlacedSticker } from "../types";

const CHARACTER_STICKER_IDS = new Set([
  "sticker_pam",
  "sticker_pip",
  "sticker_gus",
  "sticker_mim",
]);

const CASTLE_BACKGROUNDS: ReadonlyArray<{ id: string; label: string; url: string }> = [
  { id: "sticker_castle", label: "Castle", url: "/api/media/art/realms/sticker_castle.webp" },
  { id: "bg_starry_ballroom", label: "Ballroom", url: "/api/media/art/realms/bg_starry_ballroom.webp" },
  { id: "bg_mermaid_lagoon", label: "Lagoon", url: "/api/media/art/realms/bg_mermaid_lagoon.webp" },
  { id: "bg_fairy_garden", label: "Garden", url: "/api/media/art/realms/bg_fairy_garden.webp" },
  { id: "bg_cloud_kingdom", label: "Clouds", url: "/api/media/art/realms/bg_cloud_kingdom.webp" },
  { id: "bg_cozy_treehouse", label: "Treehouse", url: "/api/media/art/realms/bg_cozy_treehouse.webp" },
];

interface StickerCastleProps {
  childId: string;
  stickers: PlacedSticker[];
  onClose: () => void;
  onUpdated: () => void;
}

export const StickerCastle: React.FC<StickerCastleProps> = ({
  childId,
  stickers,
  onClose,
  onUpdated,
}) => {
  const [localStickers, setLocalStickers] = useState<PlacedSticker[]>(stickers);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragPos, setDragPos] = useState<{ x: number; y: number } | null>(null);
  const [dynamicBgs, setDynamicBgs] = useState<Array<{ id: string; label: string; url: string }>>([]);
  const [bgId, setBgId] = useState<string>(() => {
    try {
      const saved = window.localStorage.getItem(`readquest_castle_bg_${childId}`);
      if (saved) return saved;
    } catch {
      // ignore storage errors
    }
    return CASTLE_BACKGROUNDS[0].id;
  });

  useEffect(() => {
    let active = true;
    void getDynamicStatus(childId)
      .then((res) => {
        if (active && Array.isArray(res.backgrounds)) {
          setDynamicBgs(res.backgrounds);
        }
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [childId]);

  const allBackgrounds = [...CASTLE_BACKGROUNDS, ...dynamicBgs];
  const activeBg =
    allBackgrounds.find((b) => b.id === bgId) ?? CASTLE_BACKGROUNDS[0];

  const handleSelectBg = (nextId: string) => {
    soundFx.playTileTap();
    setBgId(nextId);
    try {
      window.localStorage.setItem(`readquest_castle_bg_${childId}`, nextId);
    } catch {
      // ignore storage errors
    }
  };

  const stageRef = useRef<HTMLDivElement | null>(null);
  const activePointerIdRef = useRef<number | null>(null);
  const dragSourceRef = useRef<"stage" | "tray" | null>(null);
  const movedRef = useRef(false);
  const startRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });

  useEffect(() => {
    setLocalStickers(stickers);
    try {
      const key = `readquest_seen_stickers_${childId}`;
      const existing = JSON.parse(window.localStorage.getItem(key) || "[]") as string[];
      const merged = new Set(existing);
      for (const st of stickers) merged.add(st.id);
      window.localStorage.setItem(key, JSON.stringify(Array.from(merged)));
    } catch {
      // ignore storage errors
    }
  }, [childId, stickers]);

  const placedStickers = localStickers.filter(
    (s) => s.placed_x !== null && s.placed_y !== null
  );
  const trayStickers = localStickers;

  const computeNormalizedPoint = (clientX: number, clientY: number) => {
    const stage = stageRef.current;
    if (!stage) return null;
    const rect = stage.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return null;
    const nx = Math.max(0.06, Math.min(0.94, (clientX - rect.left) / rect.width));
    const ny = Math.max(0.08, Math.min(0.92, (clientY - rect.top) / rect.height));
    return { x: Number(nx.toFixed(3)), y: Number(ny.toFixed(3)) };
  };

  const commitPosition = async (rewardId: string, x: number, y: number) => {
    soundFx.playStarShine();
    setLocalStickers((prev) =>
      prev.map((s) => (s.id === rewardId ? { ...s, placed_x: x, placed_y: y } : s))
    );
    try {
      await placeSticker(childId, rewardId, x, y);
      onUpdated();
    } catch {
      // keep optimistic position in view
    }
  };

  const handleStageTap = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!selectedId || draggingId) return;
    const pt = computeNormalizedPoint(e.clientX, e.clientY);
    if (!pt) return;
    const targetId = selectedId;
    setSelectedId(null);
    void commitPosition(targetId, pt.x, pt.y);
  };

  const resetPointerGesture = () => {
    activePointerIdRef.current = null;
    dragSourceRef.current = null;
    movedRef.current = false;
    setDraggingId(null);
    setDragPos(null);
  };

  const handleStageStickerPointerDown = (
    e: React.PointerEvent<HTMLButtonElement>,
    sticker: PlacedSticker
  ) => {
    e.stopPropagation();
    if (activePointerIdRef.current !== null) return;
    activePointerIdRef.current = e.pointerId;
    dragSourceRef.current = "stage";
    e.currentTarget.setPointerCapture(e.pointerId);
    movedRef.current = false;
    startRef.current = { x: e.clientX, y: e.clientY };
    setDraggingId(sticker.id);
    setDragPos({ x: e.clientX, y: e.clientY });
    soundFx.playTileTap();
  };

  const handleTrayStickerPointerDown = (
    e: React.PointerEvent<HTMLButtonElement>
  ) => {
    e.stopPropagation();
    if (activePointerIdRef.current !== null) return;
    activePointerIdRef.current = e.pointerId;
    dragSourceRef.current = "tray";
    movedRef.current = false;
    startRef.current = { x: e.clientX, y: e.clientY };
  };

  const handleStickerPointerMove = (
    e: React.PointerEvent<HTMLButtonElement>,
    sticker: PlacedSticker
  ) => {
    if (e.pointerId !== activePointerIdRef.current) return;
    const dx = e.clientX - startRef.current.x;
    const dy = e.clientY - startRef.current.y;

    if (dragSourceRef.current === "tray" && draggingId === null) {
      // Let horizontal swipes natively scroll the tray (touch-action: pan-x).
      // Promote upward drags out of the tray into sticker placement.
      if (dy < -10 && Math.abs(dy) >= Math.abs(dx)) {
        movedRef.current = true;
        try {
          e.currentTarget.setPointerCapture(e.pointerId);
        } catch {
          // ignore if capture was already released
        }
        setDraggingId(sticker.id);
        setDragPos({ x: e.clientX, y: e.clientY });
        soundFx.playTileTap();
      } else if (Math.abs(dx) > 8 && Math.abs(dx) > Math.abs(dy)) {
        movedRef.current = true;
      }
      return;
    }

    if (!draggingId) return;
    if (Math.hypot(dx, dy) > 8) {
      movedRef.current = true;
    }
    setDragPos({ x: e.clientX, y: e.clientY });
  };

  const handleStickerPointerUp = (
    e: React.PointerEvent<HTMLButtonElement>,
    sticker: PlacedSticker
  ) => {
    if (e.pointerId !== activePointerIdRef.current) return;
    const wasDragging = draggingId === sticker.id;
    const didMove = movedRef.current;
    resetPointerGesture();

    if (wasDragging && didMove) {
      const pt = computeNormalizedPoint(e.clientX, e.clientY);
      if (pt) {
        setSelectedId(null);
        void commitPosition(sticker.id, pt.x, pt.y);
      }
    } else if (!didMove) {
      soundFx.playTileTap();
      setSelectedId((prev) => (prev === sticker.id ? null : sticker.id));
    }
  };

  const activeDraggingSticker = draggingId
    ? localStickers.find((s) => s.id === draggingId) ?? null
    : null;

  return (
    <div className="safe-area-shell relative flex h-full w-full flex-col justify-between gap-3 overflow-hidden bg-gradient-to-b from-[#e0e7ff] via-[#fce7f3] to-[#fef3c7] p-3 sm:p-5">
      {/* Header */}
      <div className="flex items-center justify-between gap-3">
        <button
          type="button"
          onClick={onClose}
          aria-label="Back to Map"
          className="tactile-btn kid-target flex h-16 items-center gap-2 rounded-2xl border-2 border-white bg-white/90 px-5 text-lg font-bold text-[#2a2138] shadow-md"
        >
          <ArrowLeft className="h-6 w-6" />
          <span>Map</span>
        </button>

        <div className="flex items-center gap-2 rounded-full border-2 border-white bg-white/90 px-5 py-2 shadow-md">
          <Castle className="h-6 w-6 text-pink-500" />
          <h1 className="text-xl font-bold text-[#2a2138]">Sticker Castle</h1>
        </div>

        <div className="flex items-center gap-1.5 overflow-x-auto rounded-2xl border-2 border-white bg-white/85 px-2 py-1 shadow-md">
          {allBackgrounds.map((bg) => {
            const active = bg.id === activeBg.id;
            return (
              <button
                key={bg.id}
                type="button"
                aria-label={`Background ${bg.label}`}
                aria-pressed={active}
                onClick={() => handleSelectBg(bg.id)}
                className={`tactile-btn relative h-10 w-16 shrink-0 overflow-hidden rounded-xl border-2 transition-all sm:h-11 sm:w-20 ${
                  active
                    ? "scale-105 border-pink-500 ring-2 ring-pink-300"
                    : "border-white/80 opacity-80 hover:opacity-100"
                }`}
              >
                <img
                  src={bg.url}
                  alt={bg.label}
                  draggable={false}
                  className="h-full w-full object-cover"
                />
              </button>
            );
          })}
        </div>
      </div>

      {/* Interactive Castle Stage */}
      <div className="flex min-h-0 flex-1 items-center justify-center overflow-hidden">
        <div
          ref={stageRef}
          onPointerDown={handleStageTap}
          style={{ touchAction: "none" }}
          className={`relative aspect-video h-full max-h-full w-auto max-w-full overflow-hidden rounded-[2rem] border-[6px] border-white bg-white shadow-2xl ${
            selectedId ? "cursor-crosshair ring-4 ring-pink-300" : ""
          }`}
        >
          <img
            src={activeBg.url}
            alt={`Sticker Castle - ${activeBg.label}`}
            draggable={false}
            className="h-full w-full object-cover select-none"
          />

          {/* Placed Stickers on Castle (people sit in z-10, accessories/crowns layer cleanly on top in z-20) */}
          {placedStickers.map((sticker) => {
            const isPerson = CHARACTER_STICKER_IDS.has(sticker.item_id);
            const isSelected = selectedId === sticker.id;
            const zClass = isSelected ? "z-30" : isPerson ? "z-10" : "z-20";

            return (
              <button
                key={sticker.id}
                type="button"
                data-placed-sticker={sticker.id}
                data-sticker-item={sticker.item_id}
                aria-label={sticker.name}
                style={{
                  left: `${(sticker.placed_x ?? 0.5) * 100}%`,
                  top: `${(sticker.placed_y ?? 0.5) * 100}%`,
                  touchAction: "none",
                }}
                onPointerDown={(e) => handleStageStickerPointerDown(e, sticker)}
                onPointerMove={(e) => handleStickerPointerMove(e, sticker)}
                onPointerUp={(e) => handleStickerPointerUp(e, sticker)}
                onPointerCancel={(e) => {
                  if (e.pointerId === activePointerIdRef.current) {
                    resetPointerGesture();
                  }
                }}
                className={`tactile-btn absolute -translate-x-1/2 -translate-y-1/2 rounded-full p-1 transition-transform ${zClass} ${
                  isSelected ? "scale-115 ring-4 ring-amber-400" : ""
                }`}
              >
                <img
                  src={sticker.image_url}
                  alt={sticker.name}
                  draggable={false}
                  className={
                    isPerson
                      ? "h-24 w-24 object-contain drop-shadow-[0_6px_12px_rgba(0,0,0,0.32)] sm:h-32 sm:w-32"
                      : "h-16 w-16 object-contain drop-shadow-[0_4px_8px_rgba(0,0,0,0.3)] sm:h-22 sm:w-22"
                  }
                />
              </button>
            );
          })}
        </div>
      </div>

      {/* Bottom Sticker Tray */}
      <div
        data-testid="sticker-tray"
        className="flex min-h-[96px] w-full items-center overflow-x-auto overscroll-x-contain rounded-3xl border-4 border-white bg-white/88 px-4 py-2.5 shadow-xl"
      >
        {trayStickers.length === 0 ? (
          <p className="mx-auto text-base font-bold text-slate-500">
            Complete quests and open presents to earn magical castle stickers!
          </p>
        ) : (
          <div className="mx-auto flex w-max items-center gap-3">
            {trayStickers.map((sticker) => {
              const isSelected = selectedId === sticker.id;
              const isPlaced = sticker.placed_x !== null && sticker.placed_y !== null;
              return (
                <button
                  key={sticker.id}
                  type="button"
                  aria-label={`Sticker ${sticker.name}`}
                  style={{ touchAction: "pan-x" }}
                  onPointerDown={handleTrayStickerPointerDown}
                  onPointerMove={(e) => handleStickerPointerMove(e, sticker)}
                  onPointerUp={(e) => handleStickerPointerUp(e, sticker)}
                  onPointerCancel={(e) => {
                    if (e.pointerId === activePointerIdRef.current) {
                      resetPointerGesture();
                    }
                  }}
                  className={`tactile-btn kid-target relative flex h-[74px] w-[74px] shrink-0 items-center justify-center rounded-2xl border-3 p-1.5 shadow ${
                    isSelected
                      ? "border-pink-500 bg-pink-50 ring-4 ring-pink-200"
                      : isPlaced
                        ? "border-emerald-300 bg-emerald-50/70"
                        : "border-amber-300 bg-amber-50"
                  }`}
                >
                  <img
                    src={sticker.image_url}
                    alt={sticker.name}
                    draggable={false}
                    className="h-full w-full object-contain"
                  />
                </button>
              );
            })}
          </div>
        )}
      </div>

      {/* Floating Dragging Ghost Sticker */}
      {activeDraggingSticker && dragPos && movedRef.current && (
        <img
          src={activeDraggingSticker.image_url}
          alt=""
          style={{
            transform: `translate3d(${dragPos.x - 42}px, ${dragPos.y - 42}px, 0)`,
          }}
          className="pointer-events-none fixed top-0 left-0 z-50 h-22 w-22 object-contain drop-shadow-2xl"
        />
      )}
    </div>
  );
};

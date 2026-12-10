import React, { useCallback, useEffect, useRef, useState } from "react";
import { Lock, Sparkles, Wand2 } from "lucide-react";
import { soundFx } from "../audio/soundFx";

export interface ScratchRevealCanvasProps {
  imageUrl: string;
  alt?: string;
  locked: boolean;
  revealedInitially?: boolean;
  onRevealed?: () => void;
  className?: string;
}

const SCRATCH_RADIUS = 38;
const REVEAL_THRESHOLD_PERCENT = 65;

export const ScratchRevealCanvas: React.FC<ScratchRevealCanvasProps> = ({
  imageUrl,
  alt = "Story illustration",
  locked,
  revealedInitially = false,
  onRevealed,
  className = "",
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const activePointerIdRef = useRef<number | null>(null);
  const hasScratchedRef = useRef(false);
  const lastPointRef = useRef<{ x: number; y: number } | null>(null);
  const revealedRef = useRef(revealedInitially);
  const onRevealedRef = useRef(onRevealed);
  onRevealedRef.current = onRevealed;

  const [percent, setPercent] = useState(revealedInitially ? 100 : 0);
  const [revealed, setRevealed] = useState(revealedInitially);
  const [sparkles, setSparkles] = useState<{ id: number; x: number; y: number }[]>([]);
  const sparkleIdRef = useRef(0);

  const paintFrost = useCallback(() => {
    const canvas = canvasRef.current;
    const container = containerRef.current;
    if (!canvas || !container || revealedRef.current) return;

    const w = Math.max(320, Math.round(container.clientWidth || 640));
    const h = Math.max(200, Math.round(container.clientHeight || 400));
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
    }

    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    ctx.globalCompositeOperation = "source-over";
    const grad = ctx.createLinearGradient(0, 0, w, h);
    grad.addColorStop(0, "#ffd6eb");
    grad.addColorStop(0.28, "#ffe7b8");
    grad.addColorStop(0.55, "#c6f4ec");
    grad.addColorStop(0.82, "#d8d6ff");
    grad.addColorStop(1, "#fbcfe8");
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, w, h);

    for (let i = 0; i < 24; i += 1) {
      const cx = ((i * 137) % 100) * 0.01 * w;
      const cy = ((i * 89 + 23) % 100) * 0.01 * h;
      const rad = Math.min(w, h) * (0.12 + (i % 4) * 0.04);
      const radial = ctx.createRadialGradient(cx, cy, 4, cx, cy, rad);
      radial.addColorStop(0, "rgba(255, 255, 255, 0.55)");
      radial.addColorStop(1, "rgba(255, 255, 255, 0)");
      ctx.fillStyle = radial;
      ctx.beginPath();
      ctx.arc(cx, cy, rad, 0, Math.PI * 2);
      ctx.fill();
    }

    for (let i = 0; i < 75; i += 1) {
      const sx = ((i * 73 + 17) % 97) * 0.01 * w;
      const sy = ((i * 41 + 31) % 95) * 0.01 * h;
      const size = 2 + (i % 4);
      ctx.fillStyle =
        i % 3 === 0 ? "rgba(255, 255, 255, 0.9)" : "rgba(255, 215, 110, 0.85)";
      ctx.beginPath();
      ctx.arc(sx, sy, size, 0, Math.PI * 2);
      ctx.fill();
    }
  }, []);

  useEffect(() => {
    revealedRef.current = revealedInitially;
    hasScratchedRef.current = false;
    activePointerIdRef.current = null;
    lastPointRef.current = null;
    setRevealed(revealedInitially);
    setPercent(revealedInitially ? 100 : 0);
    if (!revealedInitially) {
      paintFrost();
    }
  }, [imageUrl, revealedInitially, paintFrost]);

  useEffect(() => {
    if (revealed) return;
    paintFrost();
    const container = containerRef.current;
    if (!container || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      if (!revealedRef.current && !hasScratchedRef.current) {
        paintFrost();
      }
    });
    ro.observe(container);
    return () => ro.disconnect();
  }, [paintFrost, revealed]);

  const computeClearedPercent = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas || canvas.width === 0 || canvas.height === 0) return 0;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    if (!ctx) return 0;

    const { width, height } = canvas;
    const data = ctx.getImageData(0, 0, width, height).data;
    const stride = 8;
    let total = 0;
    let cleared = 0;
    for (let y = 0; y < height; y += stride) {
      for (let x = 0; x < width; x += stride) {
        const alpha = data[(y * width + x) * 4 + 3];
        total += 1;
        if (alpha < 32) {
          cleared += 1;
        }
      }
    }
    return total > 0 ? (cleared / total) * 100 : 0;
  }, []);

  const triggerFullReveal = useCallback(() => {
    if (revealedRef.current) return;
    revealedRef.current = true;
    activePointerIdRef.current = null;
    setPercent(100);
    setRevealed(true);
    soundFx.playSuccessChime();
    onRevealedRef.current?.();
  }, []);

  const scratchAt = useCallback(
    (clientX: number, clientY: number) => {
      const canvas = canvasRef.current;
      if (!canvas || locked || revealedRef.current) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const rect = canvas.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;

      hasScratchedRef.current = true;
      const scaleX = canvas.width / rect.width;
      const scaleY = canvas.height / rect.height;
      const x = (clientX - rect.left) * scaleX;
      const y = (clientY - rect.top) * scaleY;

      ctx.globalCompositeOperation = "destination-out";
      const prev = lastPointRef.current;
      const radius = SCRATCH_RADIUS * Math.max(1, (scaleX + scaleY) * 0.5);

      if (prev) {
        const dx = x - prev.x;
        const dy = y - prev.y;
        const dist = Math.hypot(dx, dy);
        const steps = Math.max(1, Math.ceil(dist / 8));
        for (let i = 1; i <= steps; i += 1) {
          const ix = prev.x + (dx * i) / steps;
          const iy = prev.y + (dy * i) / steps;
          ctx.beginPath();
          ctx.arc(ix, iy, radius, 0, Math.PI * 2);
          ctx.fill();
        }
      } else {
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, Math.PI * 2);
        ctx.fill();
      }

      lastPointRef.current = { x, y };
      soundFx.playScratchShimmer();

      const id = ++sparkleIdRef.current;
      const localX = clientX - rect.left;
      const localY = clientY - rect.top;
      setSparkles((prevList) => [...prevList.slice(-8), { id, x: localX, y: localY }]);
      window.setTimeout(() => {
        setSparkles((prevList) => prevList.filter((s) => s.id !== id));
      }, 450);
    },
    [locked]
  );

  const finishStroke = useCallback(
    (pointerId: number) => {
      if (activePointerIdRef.current !== pointerId) return;
      activePointerIdRef.current = null;
      lastPointRef.current = null;
      const pct = computeClearedPercent();
      setPercent(pct);
      if (pct >= REVEAL_THRESHOLD_PERCENT) {
        triggerFullReveal();
      }
    },
    [computeClearedPercent, triggerFullReveal]
  );

  return (
    <div
      ref={containerRef}
      data-revealed={revealed ? "true" : "false"}
      data-locked={locked ? "true" : "false"}
      data-percent={Math.round(percent)}
      className={`relative h-full min-h-[160px] w-full flex-1 overflow-hidden rounded-3xl border-4 border-white bg-[#fdf2f8] shadow-xl ${className}`}
    >
      <img
        src={imageUrl}
        alt={alt}
        draggable={false}
        className="absolute inset-0 h-full w-full object-cover select-none"
      />

      {!revealed && (
        <canvas
          ref={canvasRef}
          onPointerDown={(e) => {
            if (locked || activePointerIdRef.current !== null) return;
            activePointerIdRef.current = e.pointerId;
            e.currentTarget.setPointerCapture(e.pointerId);
            lastPointRef.current = null;
            scratchAt(e.clientX, e.clientY);
          }}
          onPointerMove={(e) => {
            if (locked || activePointerIdRef.current !== e.pointerId) return;
            scratchAt(e.clientX, e.clientY);
          }}
          onPointerUp={(e) => finishStroke(e.pointerId)}
          onPointerCancel={(e) => finishStroke(e.pointerId)}
          style={{ touchAction: "none" }}
          className={`absolute inset-0 h-full w-full transition-opacity duration-500 ${
            locked ? "cursor-not-allowed" : "cursor-crosshair"
          }`}
        />
      )}

      {sparkles.map((sp) => (
        <span
          key={sp.id}
          style={{ left: sp.x - 10, top: sp.y - 10 }}
          className="pointer-events-none absolute z-20 text-amber-300 drop-shadow"
        >
          <Sparkles className="h-5 w-5 animate-ping" />
        </span>
      ))}

      {locked && !revealed && (
        <div className="pointer-events-none absolute inset-0 z-10 flex flex-col items-center justify-center bg-white/20 p-4 text-center backdrop-blur-[1px]">
          <div className="flex h-16 w-16 items-center justify-center rounded-full bg-white/90 text-rose-500 shadow-lg">
            <Lock className="h-8 w-8" />
          </div>
          <p className="mt-3 rounded-2xl bg-white/90 px-4 py-2 text-base font-bold text-[#2a2138] shadow">
            Read the page aloud to unlock the magic picture!
          </p>
        </div>
      )}

      {!locked && !revealed && (
        <>
          {percent < 8 && (
            <div className="pointer-events-none absolute inset-x-0 top-3 z-10 flex justify-center">
              <div className="flex items-center gap-2 rounded-full bg-white/92 px-4 py-1.5 text-sm font-bold text-rose-600 shadow-md">
                <Sparkles className="h-4 w-4 text-amber-500" />
                <span>Rub with your finger to reveal!</span>
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={triggerFullReveal}
            aria-label="Magic reveal picture"
            className="tactile-btn absolute right-3 bottom-3 z-20 flex h-12 items-center gap-1.5 rounded-full border-2 border-white bg-gradient-to-r from-amber-400 to-rose-400 px-3.5 text-sm font-bold text-white shadow-lg"
          >
            <Wand2 className="h-4 w-4" />
            <span>Magic Reveal</span>
          </button>
        </>
      )}
    </div>
  );
};

import React, { useEffect, useRef, useState } from "react";
import { ArrowRight, Play, RotateCcw, X } from "lucide-react";
import { player } from "../audio/player";

interface SoundVideoModalProps {
  videoUrl: string;
  title?: string;
  onDone: () => void;
  onClose?: () => void;
  doneLabel?: string;
}

export const SoundVideoModal: React.FC<SoundVideoModalProps> = ({
  videoUrl,
  title = "Sound Theater",
  onDone,
  onClose,
  doneLabel = "Let's Play!",
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [needsManualPlay, setNeedsManualPlay] = useState(false);

  useEffect(() => {
    player.stop();
    const vid = videoRef.current;
    if (!vid) return;

    vid.currentTime = 0;
    const attempt = vid.play();
    if (attempt && typeof attempt.catch === "function") {
      attempt.catch(() => {
        // Headless / autoplay-blocked fallback
        setNeedsManualPlay(true);
      });
    }
  }, [videoUrl]);

  const handleReplay = () => {
    const vid = videoRef.current;
    if (!vid) return;
    setNeedsManualPlay(false);
    vid.currentTime = 0;
    const p = vid.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => setNeedsManualPlay(true));
    }
  };

  const handleManualPlay = () => {
    const vid = videoRef.current;
    if (!vid) return;
    setNeedsManualPlay(false);
    const p = vid.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => undefined);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex flex-col items-center justify-center bg-[#1c1330]/88 p-4 sm:p-6 backdrop-blur-sm"
    >
      <div className="relative flex w-full max-w-4xl flex-col items-center gap-4 rounded-[2rem] border-4 border-[#ffd166] bg-[#2c1f4a] p-4 sm:p-6 shadow-2xl">
        <div className="flex w-full items-center justify-between px-2">
          <div className="flex items-center gap-3">
            <span className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-amber-400 text-xl font-bold text-[#2c1f4a] shadow">
              🎬
            </span>
            <h2 className="text-xl sm:text-2xl font-bold text-amber-100">{title}</h2>
          </div>
          {onClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label="Close theater"
              className="tactile-btn kid-target flex h-16 w-16 items-center justify-center rounded-full bg-white/15 text-white"
            >
              <X className="h-7 w-7" />
            </button>
          )}
        </div>

        <div className="relative aspect-video w-full overflow-hidden rounded-2xl border-4 border-amber-200/40 bg-black shadow-inner">
          <video
            ref={videoRef}
            src={videoUrl}
            playsInline
            preload="auto"
            onEnded={() => setNeedsManualPlay(false)}
            className="h-full w-full object-contain"
          />

          {needsManualPlay && (
            <button
              type="button"
              onClick={handleManualPlay}
              aria-label="Play video"
              className="tactile-btn absolute inset-0 flex items-center justify-center bg-black/45"
            >
              <span className="flex h-24 w-24 items-center justify-center rounded-full border-4 border-white bg-gradient-to-br from-pink-400 to-amber-400 text-white shadow-2xl">
                <Play className="ml-1.5 h-12 w-12 fill-white" />
              </span>
            </button>
          )}
        </div>

        <div className="flex w-full flex-wrap items-center justify-between gap-3 pt-1">
          <button
            type="button"
            onClick={handleReplay}
            className="tactile-btn kid-target flex h-16 items-center gap-3 rounded-2xl border-2 border-purple-300/40 bg-purple-700/70 px-6 text-lg font-bold text-white shadow-lg"
          >
            <RotateCcw className="h-6 w-6" />
            <span>Replay</span>
          </button>

          <button
            type="button"
            onClick={onDone}
            className="tactile-btn kid-target flex h-16 items-center gap-3 rounded-2xl bg-gradient-to-r from-[#ff7eb6] via-[#ff9e64] to-[#ffd166] px-8 text-xl font-bold text-[#2a2138] shadow-xl"
          >
            <span>{doneLabel}</span>
            <ArrowRight className="h-6 w-6" />
          </button>
        </div>
      </div>
    </div>
  );
};

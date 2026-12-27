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
  doneLabel = "Close",
}) => {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [needsManualPlay, setNeedsManualPlay] = useState(false);
  const [ended, setEnded] = useState(false);
  const [showOverlay, setShowOverlay] = useState(false);

  useEffect(() => {
    player.stop();
    setEnded(false);
    setShowOverlay(false);
    setNeedsManualPlay(false);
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
    setEnded(false);
    setShowOverlay(false);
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
    setEnded(false);
    setNeedsManualPlay(false);
    const p = vid.play();
    if (p && typeof p.catch === "function") {
      p.catch(() => undefined);
    }
  };

  const handleCloseAction = () => {
    videoRef.current?.pause();
    if (ended) {
      onDone();
    } else if (onClose) {
      onClose();
    } else {
      onDone();
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={title}
      className="fixed inset-0 z-50 flex h-full w-full items-center justify-center bg-black"
    >
      <video
        ref={videoRef}
        src={videoUrl}
        playsInline
        preload="auto"
        onClick={() => {
          if (!ended && !needsManualPlay) {
            setShowOverlay((prev) => !prev);
          }
        }}
        onPlay={() => {
          setEnded(false);
          setNeedsManualPlay(false);
        }}
        onEnded={() => {
          setNeedsManualPlay(false);
          setEnded(true);
        }}
        className="h-full w-full object-contain"
      />

      {/* Tap-to-reveal corner close while playing (hidden by default for clean full-screen viewing) */}
      {!ended && showOverlay && (
        <div className="pointer-events-none absolute inset-x-0 top-0 flex items-center justify-between bg-gradient-to-b from-black/70 to-transparent px-5 py-4">
          <h2 className="text-lg sm:text-xl font-bold text-white drop-shadow">{title}</h2>
          <button
            type="button"
            onClick={handleCloseAction}
            aria-label="Close video"
            className="pointer-events-auto tactile-btn kid-target flex h-14 w-14 items-center justify-center rounded-full border-2 border-white/40 bg-black/55 text-white shadow-lg"
          >
            <X className="h-7 w-7" />
          </button>
        </div>
      )}

      {/* Autoplay-blocked tap-to-play overlay */}
      {needsManualPlay && !ended && (
        <button
          type="button"
          onClick={handleManualPlay}
          aria-label="Play video"
          className="tactile-btn absolute inset-0 flex flex-col items-center justify-center gap-4 bg-black/45"
        >
          <span className="flex h-24 w-24 items-center justify-center rounded-full border-4 border-white bg-gradient-to-br from-pink-400 to-amber-400 text-white shadow-2xl">
            <Play className="ml-1.5 h-12 w-12 fill-white" />
          </span>
          <span className="rounded-full bg-black/60 px-5 py-2 text-lg font-bold text-white">
            {title}
          </span>
        </button>
      )}

      {/* When the video ends, show a clear Close button (+ Replay option) */}
      {ended && (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-5 bg-black/60 p-6 backdrop-blur-[2px]">
          <h2 className="text-center text-2xl sm:text-3xl font-bold text-white drop-shadow">
            {title}
          </h2>
          <div className="flex flex-wrap items-center justify-center gap-4">
            <button
              type="button"
              onClick={handleReplay}
              className="tactile-btn kid-target flex h-16 items-center gap-3 rounded-full border-2 border-white/40 bg-white/15 px-7 text-lg font-bold text-white shadow-xl backdrop-blur-sm"
            >
              <RotateCcw className="h-6 w-6" />
              <span>Replay</span>
            </button>

            <button
              type="button"
              onClick={onDone}
              aria-label="Close video"
              className="tactile-btn kid-target flex h-16 items-center gap-3 rounded-full border-4 border-white bg-gradient-to-r from-[#ff7eb6] via-[#ff9e64] to-[#ffd166] px-9 text-xl font-bold text-[#2a2138] shadow-2xl"
            >
              <span>{doneLabel}</span>
              {doneLabel.toLowerCase() === "close" ? (
                <X className="h-6 w-6" />
              ) : (
                <ArrowRight className="h-6 w-6" />
              )}
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

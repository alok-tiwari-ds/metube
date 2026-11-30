import React, { useEffect, useRef, useState } from "react";
import {
  Maximize,
  Minimize,
  Pause,
  Play,
  RectangleHorizontal,
  Volume2,
  VolumeX,
} from "lucide-react";
import { api, formatDuration, SpriteMeta } from "../api/client";

interface Props {
  mediaId: number;
  streamUrl: string;
  posterUrl: string;
  spriteWebpUrl: string;
  spriteReady: boolean;
  initialTimeSec?: number;
  theatre: boolean;
  onToggleTheatre: () => void;
  onEnded?: () => void;
  onProgress?: (positionMs: number, completed: boolean) => void;
  seekToSec?: number | null;
}

export const VideoPlayer: React.FC<Props> = ({
  mediaId,
  streamUrl,
  posterUrl,
  spriteWebpUrl,
  spriteReady,
  initialTimeSec = 0,
  theatre,
  onToggleTheatre,
  onEnded,
  onProgress,
  seekToSec,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const seekbarRef = useRef<HTMLDivElement | null>(null);

  const [playing, setPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [speed, setSpeed] = useState(1);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [spriteMeta, setSpriteMeta] = useState<SpriteMeta | null>(null);
  const [hoverInfo, setHoverInfo] = useState<{ pct: number; timeSec: number; frameIdx: number } | null>(null);

  useEffect(() => {
    setSpriteMeta(null);
    if (spriteReady) {
      api.getSpriteMeta(mediaId).then(setSpriteMeta).catch(() => {});
    }
  }, [mediaId, spriteReady]);

  useEffect(() => {
    if (seekToSec !== null && seekToSec !== undefined && videoRef.current) {
      videoRef.current.currentTime = seekToSec;
      videoRef.current.play().catch(() => {});
    }
  }, [seekToSec]);

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const onLoaded = () => {
      setDuration(v.duration || 0);
      if (initialTimeSec > 1 && initialTimeSec < (v.duration || 0) - 2) {
        v.currentTime = initialTimeSec;
      }
      v.play().catch(() => {});
    };
    const onTime = () => setCurrentTime(v.currentTime);
    const onPlay = () => setPlaying(true);
    const onPause = () => setPlaying(false);
    const onEnd = () => {
      setPlaying(false);
      onProgress?.(Math.round((v.duration || 0) * 1000), true);
      onEnded?.();
    };
    v.addEventListener("loadedmetadata", onLoaded);
    v.addEventListener("timeupdate", onTime);
    v.addEventListener("play", onPlay);
    v.addEventListener("pause", onPause);
    v.addEventListener("ended", onEnd);
    return () => {
      v.removeEventListener("loadedmetadata", onLoaded);
      v.removeEventListener("timeupdate", onTime);
      v.removeEventListener("play", onPlay);
      v.removeEventListener("pause", onPause);
      v.removeEventListener("ended", onEnd);
    };
  }, [mediaId]);

  // Periodic watch progress save every 5s
  useEffect(() => {
    const t = setInterval(() => {
      const v = videoRef.current;
      if (v && !v.paused && v.currentTime > 1) {
        const done = v.duration > 0 && v.currentTime / v.duration > 0.94;
        onProgress?.(Math.round(v.currentTime * 1000), done);
      }
    }, 5000);
    return () => clearInterval(t);
  }, [mediaId, onProgress]);

  const togglePlay = () => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) v.play().catch(() => {});
    else v.pause();
  };

  const toggleFullscreen = () => {
    const el = containerRef.current;
    if (!el) return;
    if (!document.fullscreenElement) {
      el.requestFullscreen?.().catch(() => {});
      setIsFullscreen(true);
    } else {
      document.exitFullscreen?.().catch(() => {});
      setIsFullscreen(false);
    }
  };

  // Authentic YouTube keyboard shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const v = videoRef.current;
      if (!v) return;
      const k = e.key.toLowerCase();
      if (e.key === " " || k === "k") {
        e.preventDefault();
        togglePlay();
      } else if (k === "j") {
        v.currentTime = Math.max(0, v.currentTime - 10);
      } else if (k === "l") {
        v.currentTime = Math.min(v.duration || 0, v.currentTime + 10);
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        v.currentTime = Math.max(0, v.currentTime - 5);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        v.currentTime = Math.min(v.duration || 0, v.currentTime + 5);
      } else if (k === "m") {
        v.muted = !v.muted;
        setMuted(v.muted);
      } else if (k === "f") {
        toggleFullscreen();
      } else if (k === "t") {
        onToggleTheatre();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        const nv = Math.min(1, v.volume + 0.1);
        v.volume = nv;
        setVolume(nv);
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        const nv = Math.max(0, v.volume - 0.1);
        v.volume = nv;
        setVolume(nv);
      } else if (e.key === ">" && e.shiftKey) {
        const ns = Math.min(2, +(v.playbackRate + 0.25).toFixed(2));
        v.playbackRate = ns;
        setSpeed(ns);
      } else if (e.key === "<" && e.shiftKey) {
        const ns = Math.max(0.25, +(v.playbackRate - 0.25).toFixed(2));
        v.playbackRate = ns;
        setSpeed(ns);
      } else if (/^[0-9]$/.test(e.key) && v.duration > 0) {
        v.currentTime = (Number(e.key) / 10) * v.duration;
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onToggleTheatre]);

  const handleSeekMove = (e: React.MouseEvent<HTMLDivElement>) => {
    const bar = seekbarRef.current;
    if (!bar || duration <= 0) return;
    const rect = bar.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const timeSec = pct * duration;
    const frameIdx = spriteMeta ? Math.min(spriteMeta.count - 1, Math.floor(pct * spriteMeta.count)) : 0;
    setHoverInfo({ pct, timeSec, frameIdx });
  };

  const handleSeekClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const bar = seekbarRef.current;
    const v = videoRef.current;
    if (!bar || !v || duration <= 0) return;
    const rect = bar.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    v.currentTime = pct * duration;
  };

  const progressPct = duration > 0 ? Math.min(100, (currentTime / duration) * 100) : 0;
  const spriteCol = hoverInfo && spriteMeta ? hoverInfo.frameIdx % spriteMeta.cols : 0;
  const spriteRow = hoverInfo && spriteMeta ? Math.floor(hoverInfo.frameIdx / spriteMeta.cols) : 0;

  return (
    <div
      ref={containerRef}
      className={`group relative overflow-hidden rounded-xl bg-black shadow-2xl ${
        theatre ? "max-h-[78vh] w-full" : "aspect-video w-full"
      }`}
    >
      <video
        ref={videoRef}
        src={streamUrl}
        poster={posterUrl}
        onClick={togglePlay}
        onDoubleClick={toggleFullscreen}
        playsInline
        className="h-full w-full cursor-pointer object-contain"
      />

      {/* Custom YouTube Controls Overlay */}
      <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/90 via-black/45 to-transparent px-3 pb-2.5 pt-10 opacity-100 transition-opacity group-hover:opacity-100">
        {/* Seekbar + Sprite Thumbnail Preview */}
        <div
          ref={seekbarRef}
          onMouseMove={handleSeekMove}
          onMouseLeave={() => setHoverInfo(null)}
          onClick={handleSeekClick}
          className="relative mb-2.5 flex h-3 cursor-pointer items-center"
        >
          {hoverInfo && (
            <div
              className="pointer-events-none absolute bottom-5 -translate-x-1/2 flex flex-col items-center"
              style={{ left: `${Math.max(8, Math.min(92, hoverInfo.pct * 100))}%` }}
            >
              {spriteMeta && spriteMeta.count > 0 && (
                <div
                  className="mb-1 h-[90px] w-[160px] overflow-hidden rounded-lg border border-zinc-600 bg-black shadow-xl"
                  style={{
                    backgroundImage: `url(${spriteWebpUrl})`,
                    backgroundSize: `${spriteMeta.cols * 100}% ${spriteMeta.rows * 100}%`,
                    backgroundPosition: `${spriteMeta.cols > 1 ? (spriteCol / (spriteMeta.cols - 1)) * 100 : 0}% ${
                      spriteMeta.rows > 1 ? (spriteRow / (spriteMeta.rows - 1)) * 100 : 0
                    }%`,
                    backgroundRepeat: "no-repeat",
                  }}
                />
              )}
              <span className="rounded bg-black/90 px-1.5 py-0.5 text-[11px] font-semibold text-white">
                {formatDuration(hoverInfo.timeSec * 1000)}
              </span>
            </div>
          )}

          <div className="relative h-1 w-full rounded-full bg-white/25 transition-all group-hover:h-1.5">
            <div className="h-full rounded-full bg-red-600" style={{ width: `${progressPct}%` }} />
            <div
              className="absolute top-1/2 h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-red-600 shadow"
              style={{ left: `${progressPct}%` }}
            />
          </div>
        </div>

        {/* Control Buttons */}
        <div className="flex items-center justify-between text-xs text-white">
          <div className="flex items-center gap-3">
            <button onClick={togglePlay} className="rounded p-1 hover:bg-white/15" title="Play/Pause (K)">
              {playing ? <Pause className="h-5 w-5 fill-white" /> : <Play className="h-5 w-5 fill-white" />}
            </button>

            <div className="flex items-center gap-1.5">
              <button
                onClick={() => {
                  const v = videoRef.current;
                  if (v) {
                    v.muted = !v.muted;
                    setMuted(v.muted);
                  }
                }}
                className="rounded p-1 hover:bg-white/15"
                title="Mute (M)"
              >
                {muted || volume === 0 ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
              </button>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={muted ? 0 : volume}
                onChange={(e) => {
                  const nv = Number(e.target.value);
                  if (videoRef.current) {
                    videoRef.current.volume = nv;
                    videoRef.current.muted = nv === 0;
                  }
                  setVolume(nv);
                  setMuted(nv === 0);
                }}
                className="w-16 accent-white"
              />
            </div>

            <span className="tabular-nums text-zinc-200">
              {formatDuration(currentTime * 1000)} / {formatDuration(duration * 1000)}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <select
              value={speed}
              onChange={(e) => {
                const s = Number(e.target.value);
                setSpeed(s);
                if (videoRef.current) videoRef.current.playbackRate = s;
              }}
              className="rounded bg-black/60 px-1.5 py-0.5 text-[11px] text-white focus:outline-none"
              title="Playback speed (< / >)"
            >
              {[0.5, 0.75, 1, 1.25, 1.5, 2].map((s) => (
                <option key={s} value={s}>
                  {s}x
                </option>
              ))}
            </select>

            <button onClick={onToggleTheatre} className="rounded p-1 hover:bg-white/15" title="Theatre mode (T)">
              <RectangleHorizontal className="h-4 w-4" />
            </button>
            <button onClick={toggleFullscreen} className="rounded p-1 hover:bg-white/15" title="Fullscreen (F)">
              {isFullscreen ? <Minimize className="h-4 w-4" /> : <Maximize className="h-4 w-4" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

import React, { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Clock, Image, ListPlus, MoreVertical } from "lucide-react";
import { api, formatDate, formatDuration, SpriteMeta, VideoCard as VideoCardType } from "../api/client";

interface Props {
  video: VideoCardType;
  playlistId?: number;
  compact?: boolean;
}

export const VideoCard: React.FC<Props> = ({ video, playlistId, compact = false }) => {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [hovered, setHovered] = useState(false);
  const [spriteMeta, setSpriteMeta] = useState<SpriteMeta | null>(null);
  const [frameIdx, setFrameIdx] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);

  const { data: playlistsData } = useQuery({
    queryKey: ["youtube-playlists"],
    queryFn: () => api.getPlaylists(),
    enabled: menuOpen,
  });

  useEffect(() => {
    if (!hovered) {
      setFrameIdx(0);
      return;
    }
    let cancelled = false;
    if (!spriteMeta && video.sprite_ready) {
      api
        .getSpriteMeta(video.id)
        .then((m) => {
          if (!cancelled) setSpriteMeta(m);
        })
        .catch(() => {});
    }
    const timer = setInterval(() => {
      setFrameIdx((i) => i + 1);
    }, 550);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [hovered, spriteMeta, video.id, video.sprite_ready]);

  const progressPct =
    video.duration_ms && video.position_ms > 0
      ? Math.min(100, Math.round((video.position_ms / video.duration_ms) * 100))
      : 0;

  const watchUrl = playlistId
    ? `/youtube/watch?v=${video.id}&list=${playlistId}`
    : `/youtube/watch?v=${video.id}`;

  // Compute animated sprite background position when hovering
  const showSprite = hovered && spriteMeta && spriteMeta.count > 0;
  const activeFrame = showSprite ? frameIdx % spriteMeta.count : 0;
  const col = showSprite ? activeFrame % spriteMeta.cols : 0;
  const row = showSprite ? Math.floor(activeFrame / spriteMeta.cols) : 0;

  const toggleWatchLater = async () => {
    const wl = playlistsData?.playlists.find((p) => p.system_type === "watch_later");
    if (!wl) return;
    if (video.in_watch_later) await api.removeFromPlaylist(wl.id, video.id);
    else await api.addToPlaylist(wl.id, video.id);
    setMenuOpen(false);
    qc.invalidateQueries({ queryKey: ["youtube-feed"] });
    qc.invalidateQueries({ queryKey: ["youtube-playlists"] });
  };

  return (
    <div className={`group relative ${compact ? "flex gap-2.5" : "flex flex-col"}`}>
      <Link
        to={watchUrl}
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
        className={`relative overflow-hidden rounded-xl bg-zinc-900 ${
          compact ? "h-24 w-40 shrink-0" : "aspect-video w-full"
        }`}
      >
        <img
          src={video.thumb_url}
          loading="lazy"
          alt={video.title}
          className="h-full w-full object-contain bg-black"
        />

        {showSprite && (
          <div
            className="absolute inset-0 bg-black"
            style={{
              backgroundImage: `url(${video.sprite_webp_url})`,
              backgroundSize: `${spriteMeta.cols * 100}% ${spriteMeta.rows * 100}%`,
              backgroundPosition: `${spriteMeta.cols > 1 ? (col / (spriteMeta.cols - 1)) * 100 : 0}% ${
                spriteMeta.rows > 1 ? (row / (spriteMeta.rows - 1)) * 100 : 0
              }%`,
              backgroundRepeat: "no-repeat",
            }}
          />
        )}

        <span className="absolute bottom-1.5 right-1.5 rounded bg-black/85 px-1.5 py-0.5 text-[11px] font-semibold text-white">
          {formatDuration(video.duration_ms)}
        </span>

        {progressPct > 0 && (
          <div className="absolute bottom-0 left-0 right-0 h-1 bg-zinc-700/80">
            <div className="h-full bg-red-600" style={{ width: `${progressPct}%` }} />
          </div>
        )}
      </Link>

      <div className={`flex items-start justify-between gap-2 ${compact ? "min-w-0 flex-1" : "mt-2.5 px-0.5"}`}>
        <Link to={watchUrl} className="min-w-0 flex-1">
          <h3 className={`line-clamp-2 font-medium text-zinc-100 group-hover:text-white ${compact ? "text-xs" : "text-sm"}`}>
            {video.title}
          </h3>
          <div className="mt-1 truncate text-xs text-zinc-400">
            {[video.album?.title, video.location_city, formatDate(video.taken_at)].filter(Boolean).join(" · ")}
          </div>
        </Link>

        <div className="relative">
          <button
            onClick={() => setMenuOpen((v) => !v)}
            className="rounded-full p-1 text-zinc-400 opacity-0 transition hover:bg-zinc-800 hover:text-white group-hover:opacity-100"
          >
            <MoreVertical className="h-4 w-4" />
          </button>
          {menuOpen && (
            <div className="absolute right-0 top-7 z-30 w-48 rounded-xl border border-zinc-800 bg-zinc-900 py-1.5 text-xs shadow-2xl">
              <button
                onClick={toggleWatchLater}
                className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-zinc-800"
              >
                {video.in_watch_later ? <Check className="h-3.5 w-3.5 text-emerald-400" /> : <Clock className="h-3.5 w-3.5" />}
                {video.in_watch_later ? "Remove Watch Later" : "Save to Watch Later"}
              </button>
              {playlistsData?.playlists
                .filter((p) => !p.system_type)
                .slice(0, 5)
                .map((p) => (
                  <button
                    key={p.id}
                    onClick={async () => {
                      await api.addToPlaylist(p.id, video.id);
                      setMenuOpen(false);
                    }}
                    className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-zinc-800"
                  >
                    <ListPlus className="h-3.5 w-3.5" /> Add to {p.title}
                  </button>
                ))}
              <button
                onClick={() => {
                  setMenuOpen(false);
                  navigate(`/photos?year=${video.taken_year}&media_type=video`);
                }}
                className="flex w-full items-center gap-2 border-t border-zinc-800 px-3 py-2 text-left text-zinc-300 hover:bg-zinc-800"
              >
                <Image className="h-3.5 w-3.5" /> View Year in Photos
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

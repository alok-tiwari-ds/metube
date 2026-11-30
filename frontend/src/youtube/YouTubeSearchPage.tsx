import React from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import { Sparkles } from "lucide-react";
import { api, formatDate, formatDuration, VideoCard as VideoCardType } from "../api/client";

export const YouTubeSearchPage: React.FC = () => {
  const [sp] = useSearchParams();
  const q = sp.get("q") || "";
  const mode = sp.get("mode") || "hybrid";

  const { data, isLoading } = useQuery({
    queryKey: ["youtube-search", q, mode],
    queryFn: () => api.search({ q, mode, scope: "youtube", limit: 60 }),
  });

  const videos: VideoCardType[] = data?.items || [];

  return (
    <div className="mx-auto max-w-5xl p-6">
      <div className="mb-5">
        <h1 className="text-xl font-semibold">Video Search {q ? `for “${q}”` : ""}</h1>
        <p className="mt-0.5 flex items-center gap-1.5 text-xs text-zinc-400">
          {videos.length} matching videos
          {data?.semantic_active && (
            <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-amber-300">
              <Sparkles className="h-3 w-3" /> Frame-level CLIP AI Active
            </span>
          )}
        </p>
      </div>

      {isLoading ? (
        <div className="text-sm text-zinc-400">Searching...</div>
      ) : videos.length === 0 ? (
        <p className="text-sm text-zinc-500">No matching videos found.</p>
      ) : (
        <div className="space-y-4">
          {videos.map((v) => {
            const matchedSec = v.best_frame_ms ? Math.floor(v.best_frame_ms / 1000) : 0;
            const url = matchedSec > 0 ? `/youtube/watch?v=${v.id}&t=${matchedSec}` : `/youtube/watch?v=${v.id}`;
            return (
              <Link
                key={v.id}
                to={url}
                className="flex flex-col gap-4 rounded-xl border border-zinc-800/70 bg-zinc-900/40 p-3 hover:border-zinc-700 sm:flex-row"
              >
                <div className="relative aspect-video w-full shrink-0 overflow-hidden rounded-lg bg-black sm:w-64">
                  <img src={v.thumb_url} alt={v.title} className="h-full w-full object-contain" />
                  <span className="absolute bottom-1.5 right-1.5 rounded bg-black/85 px-1.5 py-0.5 text-[11px] font-semibold">
                    {formatDuration(v.duration_ms)}
                  </span>
                </div>
                <div className="min-w-0 flex-1">
                  <h2 className="text-base font-semibold text-zinc-100">{v.title}</h2>
                  <div className="mt-1 text-xs text-zinc-400">
                    {[v.album?.title, v.location_city, formatDate(v.taken_at)].filter(Boolean).join(" · ")}
                  </div>
                  {v.description && <p className="mt-2 line-clamp-2 text-xs text-zinc-300">{v.description}</p>}
                  {matchedSec > 0 && (
                    <span className="mt-2 inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] text-amber-300">
                      <Sparkles className="h-3 w-3" /> Jump to matched scene at {formatDuration(v.best_frame_ms)}
                    </span>
                  )}
                </div>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
};

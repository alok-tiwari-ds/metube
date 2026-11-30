import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Play, Sparkles } from "lucide-react";
import { api, formatDuration, MediaItem } from "../api/client";
import { LightboxModal } from "./LightboxModal";

export const PhotosSearchPage: React.FC = () => {
  const [sp] = useSearchParams();
  const navigate = useNavigate();
  const q = sp.get("q") || "";
  const mode = sp.get("mode") || "hybrid";
  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["photos-search", q, mode],
    queryFn: () => api.search({ q, mode, scope: "photos", limit: 120 }),
  });

  const items: MediaItem[] = data?.items || [];

  return (
    <div className="p-6">
      <div className="mb-5 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Search Results {q ? `for “${q}”` : ""}</h1>
          <p className="mt-0.5 flex items-center gap-1.5 text-xs text-zinc-400">
            {items.length} matches
            {data?.semantic_active && (
              <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/15 px-2 py-0.5 text-amber-300">
                <Sparkles className="h-3 w-3" /> Offline CLIP AI Active
              </span>
            )}
          </p>
        </div>
      </div>

      {isLoading ? (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 md:grid-cols-6">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="aspect-square animate-pulse rounded-lg bg-zinc-900" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <p className="text-sm text-zinc-500">No matches found.</p>
      ) : (
        <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
          {items.map((item, idx) => (
            <button
              key={item.id}
              onClick={() => setLightboxIdx(idx)}
              className="group relative aspect-square overflow-hidden rounded-md bg-zinc-900"
            >
              <img src={item.thumb_url} loading="lazy" alt={item.orig_filename} className="h-full w-full object-cover" />
              {item.media_type === "video" && (
                <span className="absolute right-1.5 top-1.5 inline-flex items-center gap-1 rounded bg-black/70 px-1.5 py-0.5 text-[11px]">
                  <Play className="h-3 w-3 fill-white" />
                  {formatDuration(item.duration_ms)}
                </span>
              )}
            </button>
          ))}
        </div>
      )}

      {lightboxIdx !== null && (
        <LightboxModal
          items={items}
          index={lightboxIdx}
          onClose={() => setLightboxIdx(null)}
          onChangeIndex={setLightboxIdx}
          onFilterPerson={(pid) => navigate(`/photos?person_id=${pid}`)}
        />
      )}
    </div>
  );
};

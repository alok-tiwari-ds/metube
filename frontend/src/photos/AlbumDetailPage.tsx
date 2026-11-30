import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowLeft, Play } from "lucide-react";
import { api, formatDuration } from "../api/client";
import { LightboxModal } from "./LightboxModal";

export const AlbumDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["album-detail", id],
    queryFn: () => api.getAlbumDetail(Number(id)),
    enabled: Boolean(id),
  });

  if (isLoading) return <div className="p-6 text-sm text-zinc-400">Loading album...</div>;
  if (!data) return <div className="p-6 text-sm text-zinc-400">Album not found.</div>;

  return (
    <div className="p-6">
      <Link to="/photos/albums" className="mb-4 inline-flex items-center gap-1.5 text-xs text-zinc-400 hover:text-white">
        <ArrowLeft className="h-4 w-4" /> Back to Albums
      </Link>
      <div className="mb-6">
        <h1 className="text-2xl font-semibold">{data.album.title}</h1>
        {data.album.description && <p className="mt-1 text-sm text-zinc-400">{data.album.description}</p>}
        <p className="mt-1 text-xs text-zinc-500">{data.items.length} items</p>
      </div>

      <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-6">
        {data.items.map((item, idx) => (
          <button
            key={item.id}
            onClick={() => setLightboxIdx(idx)}
            className="group relative aspect-square overflow-hidden rounded-md bg-zinc-900"
          >
            <img
              src={item.thumb_url}
              loading="lazy"
              alt={item.orig_filename}
              className="h-full w-full object-cover transition group-hover:scale-105"
            />
            {item.media_type === "video" && (
              <span className="absolute right-1.5 top-1.5 inline-flex items-center gap-1 rounded bg-black/70 px-1.5 py-0.5 text-[11px] font-medium">
                <Play className="h-3 w-3 fill-white" />
                {formatDuration(item.duration_ms)}
              </span>
            )}
          </button>
        ))}
      </div>

      {lightboxIdx !== null && (
        <LightboxModal
          items={data.items}
          index={lightboxIdx}
          onClose={() => setLightboxIdx(null)}
          onChangeIndex={setLightboxIdx}
          onFilterPerson={(pid) => navigate(`/photos?person_id=${pid}`)}
        />
      )}
    </div>
  );
};

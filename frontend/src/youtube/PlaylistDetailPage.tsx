import React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, Play, Trash2 } from "lucide-react";
import { api } from "../api/client";
import { VideoCard } from "./VideoCard";

export const PlaylistDetailPage: React.FC = () => {
  const { id } = useParams<{ id: string }>();
  const qc = useQueryClient();

  const { data, isLoading, refetch } = useQuery({
    queryKey: ["playlist-detail", id],
    queryFn: () => api.getPlaylistDetail(Number(id)),
    enabled: Boolean(id),
  });

  if (isLoading) return <div className="p-6 text-sm text-zinc-400">Loading playlist...</div>;
  if (!data) return <div className="p-6 text-sm text-zinc-400">Playlist not found.</div>;

  return (
    <div className="p-6">
      <Link to="/youtube/playlists" className="mb-4 inline-flex items-center gap-1.5 text-xs text-zinc-400 hover:text-white">
        <ArrowLeft className="h-4 w-4" /> Back to Playlists
      </Link>

      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">{data.playlist.title}</h1>
          <p className="mt-1 text-xs text-zinc-400">{data.videos.length} videos</p>
        </div>
        {data.videos.length > 0 && (
          <Link
            to={`/youtube/watch?v=${data.videos[0].id}&list=${data.playlist.id}`}
            className="inline-flex items-center gap-2 rounded-full bg-zinc-100 px-5 py-2 text-xs font-semibold text-zinc-950 hover:bg-white"
          >
            <Play className="h-4 w-4 fill-zinc-950" /> Play All
          </Link>
        )}
      </div>

      {data.videos.length === 0 ? (
        <p className="text-sm text-zinc-500">This playlist is empty.</p>
      ) : (
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {data.videos.map((v) => (
            <div key={v.id} className="relative">
              <VideoCard video={v} playlistId={data.playlist.id} />
              <button
                onClick={async () => {
                  await api.removeFromPlaylist(data.playlist.id, v.id);
                  refetch();
                  qc.invalidateQueries({ queryKey: ["youtube-playlists"] });
                }}
                title="Remove from playlist"
                className="mt-1 inline-flex items-center gap-1 text-[11px] text-zinc-500 hover:text-red-400"
              >
                <Trash2 className="h-3 w-3" /> Remove
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

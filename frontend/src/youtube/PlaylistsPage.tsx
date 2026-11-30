import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ListPlus, ListVideo, Trash2 } from "lucide-react";
import { api } from "../api/client";

export const PlaylistsPage: React.FC = () => {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["youtube-playlists"], queryFn: () => api.getPlaylists() });
  const [title, setTitle] = useState("");
  const [creating, setCreating] = useState(false);

  const onCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    await api.createPlaylist(title.trim());
    setTitle("");
    setCreating(false);
    qc.invalidateQueries({ queryKey: ["youtube-playlists"] });
  };

  return (
    <div className="space-y-8 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Playlists</h1>
          <p className="text-xs text-zinc-400">Custom local playlists, Watch Later, Liked Videos, and video-containing Albums</p>
        </div>
        <button
          onClick={() => setCreating((v) => !v)}
          className="inline-flex items-center gap-2 rounded-full bg-red-600 px-4 py-2 text-xs font-semibold text-white hover:bg-red-500"
        >
          <ListPlus className="h-4 w-4" /> New Playlist
        </button>
      </div>

      {creating && (
        <form onSubmit={onCreate} className="flex max-w-md gap-2 rounded-xl border border-zinc-800 bg-zinc-900 p-3">
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Playlist name..."
            className="flex-1 rounded-lg bg-zinc-950 px-3 py-1.5 text-sm focus:outline-none"
          />
          <button type="submit" className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-semibold text-white">
            Create
          </button>
        </form>
      )}

      {isLoading ? (
        <div className="text-sm text-zinc-400">Loading playlists...</div>
      ) : (
        <>
          <section>
            <h2 className="mb-3 text-sm font-semibold text-zinc-300">Your Playlists</h2>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
              {data?.playlists.map((pl) => (
                <div key={pl.id} className="group relative rounded-xl border border-zinc-800/80 bg-zinc-900/60 p-3">
                  <Link to={`/youtube/playlists/${pl.id}`} className="block">
                    <div className="aspect-video overflow-hidden rounded-lg bg-zinc-950">
                      {pl.cover_url ? (
                        <img src={pl.cover_url} alt={pl.title} className="h-full w-full object-cover" />
                      ) : (
                        <div className="flex h-full items-center justify-center text-zinc-600">
                          <ListVideo className="h-8 w-8" />
                        </div>
                      )}
                    </div>
                    <div className="mt-2 font-medium text-zinc-100">{pl.title}</div>
                    <div className="text-xs text-zinc-400">{pl.item_count} videos</div>
                  </Link>
                  {!pl.system_type && (
                    <button
                      onClick={async () => {
                        await api.deletePlaylist(pl.id);
                        qc.invalidateQueries({ queryKey: ["youtube-playlists"] });
                      }}
                      title="Delete playlist"
                      className="absolute right-4 top-4 rounded-full bg-black/70 p-1.5 text-zinc-300 opacity-0 transition hover:text-red-400 group-hover:opacity-100"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          </section>

          {data && data.album_playlists.length > 0 && (
            <section>
              <h2 className="mb-3 text-sm font-semibold text-zinc-300">Takeout Albums with Videos</h2>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4">
                {data.album_playlists.map((ap) => (
                  <Link
                    key={ap.album_id}
                    to={`/youtube?album_id=${ap.album_id}`}
                    className="rounded-xl border border-zinc-800/80 bg-zinc-900/60 p-3 hover:border-zinc-700"
                  >
                    <div className="aspect-video overflow-hidden rounded-lg bg-zinc-950">
                      {ap.cover_url && <img src={ap.cover_url} alt={ap.title} className="h-full w-full object-cover" />}
                    </div>
                    <div className="mt-2 truncate font-medium text-zinc-100">{ap.title}</div>
                    <div className="text-xs text-zinc-400">{ap.item_count} videos</div>
                  </Link>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
};

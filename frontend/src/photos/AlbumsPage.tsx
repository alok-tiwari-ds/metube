import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { FolderPlus, Folder } from "lucide-react";
import { api } from "../api/client";

export const AlbumsPage: React.FC = () => {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["albums"], queryFn: () => api.getAlbums() });
  const [newTitle, setNewTitle] = useState("");
  const [creating, setCreating] = useState(false);

  const onCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTitle.trim()) return;
    await api.createAlbum(newTitle.trim());
    setNewTitle("");
    setCreating(false);
    qc.invalidateQueries({ queryKey: ["albums"] });
  };

  return (
    <div className="p-6">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Albums</h1>
          <p className="text-xs text-zinc-400">Reconstructed from Google Photos Takeout &amp; custom local albums</p>
        </div>
        <button
          onClick={() => setCreating((v) => !v)}
          className="inline-flex items-center gap-2 rounded-full bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500"
        >
          <FolderPlus className="h-4 w-4" />
          New Album
        </button>
      </div>

      {creating && (
        <form onSubmit={onCreate} className="mb-6 flex max-w-md gap-2 rounded-xl border border-zinc-800 bg-zinc-900 p-3">
          <input
            value={newTitle}
            onChange={(e) => setNewTitle(e.target.value)}
            placeholder="Album title..."
            className="flex-1 rounded-lg bg-zinc-950 px-3 py-1.5 text-sm focus:outline-none"
          />
          <button type="submit" className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white">
            Create
          </button>
        </form>
      )}

      {isLoading ? (
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-5">
          {Array.from({ length: 10 }).map((_, i) => (
            <div key={i} className="aspect-square animate-pulse rounded-xl bg-zinc-900" />
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-5 sm:grid-cols-3 lg:grid-cols-5">
          {data?.albums.map((alb) => (
            <Link key={alb.id} to={`/photos/albums/${alb.id}`} className="group block">
              <div className="aspect-square overflow-hidden rounded-xl border border-zinc-800/80 bg-zinc-900">
                {alb.cover_url ? (
                  <img
                    src={alb.cover_url}
                    alt={alb.title}
                    loading="lazy"
                    className="h-full w-full object-cover transition duration-300 group-hover:scale-105"
                  />
                ) : (
                  <div className="flex h-full items-center justify-center text-zinc-600">
                    <Folder className="h-10 w-10" />
                  </div>
                )}
              </div>
              <div className="mt-2 truncate text-sm font-medium text-zinc-100">{alb.title}</div>
              <div className="text-xs text-zinc-400">
                {alb.item_count.toLocaleString()} items · {alb.source === "takeout" ? "Takeout" : "Custom"}
              </div>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
};

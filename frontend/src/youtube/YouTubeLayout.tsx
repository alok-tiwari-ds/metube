import React, { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { Clock, FolderHeart, History, Home, ListVideo, Menu, ThumbsUp, Users } from "lucide-react";
import { useQuery } from "@tanstack/react-query";
import { AppHeader } from "../components/shared/AppHeader";
import { IndexerBanner } from "../components/shared/IndexerBanner";
import { api, SystemStatus } from "../api/client";

interface Props {
  status: SystemStatus;
  onRefresh: () => void;
}

export const YouTubeLayout: React.FC<Props> = ({ status, onRefresh }) => {
  const [collapsed, setCollapsed] = useState(false);

  const { data: playlistsData } = useQuery({
    queryKey: ["youtube-playlists"],
    queryFn: () => api.getPlaylists(),
  });

  const watchLaterId = playlistsData?.playlists.find((p) => p.system_type === "watch_later")?.id;
  const likedId = playlistsData?.playlists.find((p) => p.system_type === "liked")?.id;

  const linkClass = ({ isActive }: { isActive: boolean }) =>
    `flex items-center gap-4 rounded-xl px-3 py-2.5 text-sm font-medium transition ${
      isActive ? "bg-zinc-800 text-white" : "text-zinc-300 hover:bg-zinc-900"
    }`;

  return (
    <div className="flex min-h-screen flex-col bg-zinc-950 text-zinc-100">
      <AppHeader status={status} scope="youtube" />
      <IndexerBanner indexer={status.indexer} onRefresh={onRefresh} />

      <div className="flex flex-1">
        <aside
          className={`hidden shrink-0 border-r border-zinc-800/80 bg-zinc-950 p-2.5 transition-all md:block ${
            collapsed ? "w-20" : "w-56"
          }`}
        >
          <button
            onClick={() => setCollapsed((v) => !v)}
            className="mb-2 flex w-full items-center gap-3 rounded-xl px-3 py-2 text-xs text-zinc-400 hover:bg-zinc-900"
          >
            <Menu className="h-4 w-4 shrink-0" />
            {!collapsed && <span>Collapse</span>}
          </button>

          <nav className="space-y-1">
            <NavLink to="/youtube" end className={linkClass}>
              <Home className="h-4 w-4 shrink-0" />
              {!collapsed && <span>Home</span>}
            </NavLink>
            <NavLink to="/youtube/playlists" className={linkClass}>
              <ListVideo className="h-4 w-4 shrink-0" />
              {!collapsed && <span>Playlists</span>}
            </NavLink>
            <NavLink to="/youtube/history" className={linkClass}>
              <History className="h-4 w-4 shrink-0" />
              {!collapsed && <span>History</span>}
            </NavLink>
            {watchLaterId && (
              <NavLink to={`/youtube/playlists/${watchLaterId}`} className={linkClass}>
                <Clock className="h-4 w-4 shrink-0" />
                {!collapsed && <span>Watch Later</span>}
              </NavLink>
            )}
            {likedId && (
              <NavLink to={`/youtube/playlists/${likedId}`} className={linkClass}>
                <ThumbsUp className="h-4 w-4 shrink-0" />
                {!collapsed && <span>Liked Videos</span>}
              </NavLink>
            )}
          </nav>

          {!collapsed && (
            <div className="mt-5 border-t border-zinc-800/80 pt-4">
              <div className="mb-2 px-3 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                Library
              </div>
              <NavLink to="/photos/albums" className={linkClass}>
                <FolderHeart className="h-4 w-4 shrink-0" />
                <span>Photo Albums</span>
              </NavLink>
              <NavLink to="/photos/explore" className={linkClass}>
                <Users className="h-4 w-4 shrink-0" />
                <span>People &amp; Places</span>
              </NavLink>
              <div className="mt-4 px-3 text-xs text-zinc-500">
                {status.counts.youtube_videos.toLocaleString()} videos (No Shorts)
              </div>
            </div>
          )}
        </aside>

        <main className="min-w-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
};

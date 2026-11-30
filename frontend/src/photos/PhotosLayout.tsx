import React from "react";
import { NavLink, Outlet } from "react-router-dom";
import { Archive, Compass, FolderHeart, Heart, Image, Lock, Trash2 } from "lucide-react";
import { AppHeader } from "../components/shared/AppHeader";
import { IndexerBanner } from "../components/shared/IndexerBanner";
import { SystemStatus } from "../api/client";

interface Props {
  status: SystemStatus;
  onRefresh: () => void;
}

const navItems = [
  { to: "/photos", label: "Photos", icon: Image, end: true },
  { to: "/photos/explore", label: "Explore", icon: Compass },
  { to: "/photos/favorites", label: "Favorites", icon: Heart },
  { to: "/photos/albums", label: "Albums", icon: FolderHeart },
  { to: "/photos/archive", label: "Archive", icon: Archive },
  { to: "/photos/trash", label: "Trash", icon: Trash2 },
  { to: "/photos/locked", label: "Locked Folder", icon: Lock },
];

export const PhotosLayout: React.FC<Props> = ({ status, onRefresh }) => {
  return (
    <div className="flex min-h-screen flex-col bg-zinc-950 text-zinc-100">
      <AppHeader status={status} scope="photos" />
      <IndexerBanner indexer={status.indexer} onRefresh={onRefresh} />
      <div className="flex flex-1">
        <aside className="hidden w-56 shrink-0 border-r border-zinc-800/80 bg-zinc-950 p-3 md:block">
          <nav className="space-y-1">
            {navItems.map(({ to, label, icon: Icon, end }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  `flex items-center gap-3 rounded-full px-4 py-2.5 text-sm font-medium transition ${
                    isActive ? "bg-blue-600/20 text-blue-300" : "text-zinc-300 hover:bg-zinc-900"
                  }`
                }
              >
                <Icon className="h-4 w-4" />
                {label}
              </NavLink>
            ))}
          </nav>

          <div className="mt-6 rounded-xl border border-zinc-800/80 bg-zinc-900/50 p-3 text-xs text-zinc-400">
            <div className="font-medium text-zinc-200">Library</div>
            <div className="mt-1">{status.counts.photos.toLocaleString()} photos</div>
            <div>{status.counts.videos.toLocaleString()} videos</div>
            <div>{status.counts.albums.toLocaleString()} albums</div>
          </div>
        </aside>

        <main className="min-w-0 flex-1">
          <Outlet />
        </main>
      </div>
    </div>
  );
};

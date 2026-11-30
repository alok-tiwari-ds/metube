import React, { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { Image, PlaySquare, Search, Settings, Sparkles, Usb } from "lucide-react";
import { SystemStatus } from "../../api/client";

interface Props {
  status?: SystemStatus;
  scope: "photos" | "youtube" | "settings";
  initialQuery?: string;
}

export const AppHeader: React.FC<Props> = ({ status, scope, initialQuery = "" }) => {
  const [query, setQuery] = useState(initialQuery);
  const [mode, setMode] = useState<"hybrid" | "keyword" | "semantic">("hybrid");
  const navigate = useNavigate();
  const loc = useLocation();

  const onSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const target = scope === "youtube" ? "/youtube/search" : "/photos/search";
    const sp = new URLSearchParams();
    if (query.trim()) sp.set("q", query.trim());
    sp.set("mode", mode);
    navigate(`${target}?${sp.toString()}`);
  };

  const isPhotos = loc.pathname.startsWith("/photos");
  const isYt = loc.pathname.startsWith("/youtube");
  const isSettings = loc.pathname.startsWith("/settings");

  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between gap-4 border-b border-zinc-800 bg-zinc-950/95 px-4 backdrop-blur">
      <div className="flex items-center gap-3">
        <Link
          to={isYt ? "/youtube" : "/photos"}
          className="flex items-center gap-2 text-lg font-semibold tracking-tight text-white"
        >
          {isYt ? (
            <>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-red-600 text-white">
                <PlaySquare className="h-5 w-5" />
              </span>
              <span>Local YouTube</span>
            </>
          ) : (
            <>
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-blue-600 text-white">
                <Image className="h-5 w-5" />
              </span>
              <span>Local Photos</span>
            </>
          )}
        </Link>

        <span className="hidden rounded-full border border-emerald-800/70 bg-emerald-950/60 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300 sm:inline-flex items-center gap-1">
          <Usb className="h-3 w-3" />
          100% Offline
        </span>
      </div>

      <form onSubmit={onSearch} className="flex max-w-xl flex-1 items-center">
        <div className="relative flex w-full items-center rounded-full border border-zinc-700/80 bg-zinc-900 focus-within:border-blue-500">
          <Search className="ml-3.5 h-4 w-4 shrink-0 text-zinc-400" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={
              isYt
                ? "Search videos by title, album, person, or scene (e.g. waterfall)..."
                : "Search photos, places, people, or scenes (e.g. sunset beach)..."
            }
            className="w-full bg-transparent px-3 py-2 text-sm text-zinc-100 placeholder-zinc-500 focus:outline-none"
          />
          {status?.drive.models.clip && (
            <button
              type="button"
              onClick={() => setMode((m) => (m === "hybrid" ? "semantic" : m === "semantic" ? "keyword" : "hybrid"))}
              title="Search mode: Hybrid (Keywords + AI), Semantic AI, or Keyword only"
              className="mr-1.5 flex items-center gap-1 rounded-full bg-zinc-800 px-2.5 py-1 text-[11px] font-medium text-zinc-300 hover:bg-zinc-700"
            >
              <Sparkles className="h-3 w-3 text-amber-400" />
              {mode === "hybrid" ? "Hybrid" : mode === "semantic" ? "AI" : "Text"}
            </button>
          )}
          <button
            type="submit"
            className="rounded-r-full border-l border-zinc-700/80 bg-zinc-800/80 px-4 py-2 text-sm font-medium text-zinc-200 hover:bg-zinc-700"
          >
            Search
          </button>
        </div>
      </form>

      <nav className="flex items-center gap-1.5">
        <Link
          to="/photos"
          className={`flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-sm font-medium transition ${
            isPhotos ? "bg-blue-600 text-white" : "text-zinc-300 hover:bg-zinc-800"
          }`}
        >
          <Image className="h-4 w-4" />
          <span className="hidden md:inline">Photos</span>
        </Link>
        <Link
          to="/youtube"
          className={`flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-sm font-medium transition ${
            isYt ? "bg-red-600 text-white" : "text-zinc-300 hover:bg-zinc-800"
          }`}
        >
          <PlaySquare className="h-4 w-4" />
          <span className="hidden md:inline">YouTube</span>
        </Link>
        <Link
          to="/settings"
          title="Settings, Drive & Indexer"
          className={`flex items-center gap-1.5 rounded-full p-2 text-sm font-medium transition ${
            isSettings ? "bg-zinc-700 text-white" : "text-zinc-300 hover:bg-zinc-800"
          }`}
        >
          <Settings className="h-4 w-4" />
        </Link>
      </nav>
    </header>
  );
};

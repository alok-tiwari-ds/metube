import React, { useState } from "react";
import { useInfiniteQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import { VideoCard } from "./VideoCard";

export const YouTubeHomePage: React.FC = () => {
  const [filter, setFilter] = useState<string>("all");
  const [sort, setSort] = useState<string>("newest");
  const [selectedYear, setSelectedYear] = useState<number | undefined>();
  const [selectedAlbumId, setSelectedAlbumId] = useState<number | undefined>();

  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading } = useInfiniteQuery({
    queryKey: ["youtube-feed", filter, sort, selectedYear, selectedAlbumId],
    queryFn: ({ pageParam = 0 }) =>
      api.getYoutubeFeed({
        filter,
        sort,
        year: selectedYear,
        album_id: selectedAlbumId,
        offset: pageParam,
        limit: 36,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, pages) => {
      const loaded = pages.reduce((acc, p) => acc + p.videos.length, 0);
      return loaded < lastPage.total ? loaded : undefined;
    },
  });

  const videos = data?.pages.flatMap((p) => p.videos) || [];
  const chips = data?.pages[0]?.chips;
  const total = data?.pages[0]?.total ?? 0;

  const pillClass = (active: boolean) =>
    `shrink-0 rounded-lg px-3 py-1.5 text-xs font-medium transition ${
      active ? "bg-zinc-100 text-zinc-950" : "bg-zinc-800/90 text-zinc-200 hover:bg-zinc-700"
    }`;

  return (
    <div className="p-5">
      {/* Filter Chip Bar */}
      <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-1 items-center gap-2 overflow-x-auto pb-1">
          {[
            { id: "all", label: "All" },
            { id: "continue_watching", label: "Continue Watching" },
            { id: "unwatched", label: "Unwatched" },
            { id: "long", label: "Long (>5 min)" },
            { id: "favorites", label: "Favorites" },
          ].map((c) => (
            <button
              key={c.id}
              onClick={() => {
                setFilter(c.id);
                setSelectedYear(undefined);
                setSelectedAlbumId(undefined);
              }}
              className={pillClass(filter === c.id && !selectedYear && !selectedAlbumId)}
            >
              {c.label}
            </button>
          ))}

          {chips?.years.slice(0, 6).map((yr) => (
            <button
              key={yr}
              onClick={() => {
                setFilter("all");
                setSelectedAlbumId(undefined);
                setSelectedYear((cur) => (cur === yr ? undefined : yr));
              }}
              className={pillClass(selectedYear === yr)}
            >
              {yr}
            </button>
          ))}

          {chips?.albums.slice(0, 5).map((alb) => (
            <button
              key={alb.id}
              onClick={() => {
                setFilter("all");
                setSelectedYear(undefined);
                setSelectedAlbumId((cur) => (cur === alb.id ? undefined : alb.id));
              }}
              className={pillClass(selectedAlbumId === alb.id)}
            >
              {alb.title}
            </button>
          ))}
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs text-zinc-500">{total.toLocaleString()} videos</span>
          <select
            value={sort}
            onChange={(e) => setSort(e.target.value)}
            className="rounded-lg border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-200 focus:outline-none"
          >
            <option value="newest">Newest</option>
            <option value="oldest">Oldest</option>
            <option value="longest">Longest</option>
            <option value="random">Shuffle</option>
          </select>
        </div>
      </div>

      {isLoading ? (
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {Array.from({ length: 12 }).map((_, i) => (
            <div key={i} className="space-y-2">
              <div className="aspect-video animate-pulse rounded-xl bg-zinc-900" />
              <div className="h-4 w-3/4 animate-pulse rounded bg-zinc-900" />
            </div>
          ))}
        </div>
      ) : videos.length === 0 ? (
        <div className="flex h-64 flex-col items-center justify-center text-zinc-400">
          <p className="text-base font-medium">No videos match this filter</p>
          <p className="mt-1 text-xs text-zinc-500">Motion photos and clips shorter than your minimum threshold are excluded.</p>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-x-4 gap-y-7 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {videos.map((v) => (
              <VideoCard key={v.id} video={v} />
            ))}
          </div>

          {hasNextPage && (
            <div className="mt-8 flex justify-center">
              <button
                onClick={() => fetchNextPage()}
                disabled={isFetchingNextPage}
                className="rounded-full border border-zinc-700 bg-zinc-900 px-6 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
              >
                {isFetchingNextPage ? "Loading..." : "Load More Videos"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
};

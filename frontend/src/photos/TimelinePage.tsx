import React, { useMemo, useRef, useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Heart, Play, Sparkles } from "lucide-react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, formatDuration, MediaItem } from "../api/client";
import { LightboxModal } from "./LightboxModal";

interface Props {
  view?: "timeline" | "favorites" | "archive" | "trash" | "locked";
  title?: string;
}

const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const PAGE_SIZE = 120;

export const TimelinePage: React.FC<Props> = ({ view = "timeline", title }) => {
  const [searchParams, setSearchParams] = useSearchParams();
  const navigate = useNavigate();
  const yearParam = searchParams.get("year") ? Number(searchParams.get("year")) : undefined;
  const personParam = searchParams.get("person_id") ? Number(searchParams.get("person_id")) : undefined;
  const cityParam = searchParams.get("city") || undefined;
  const mediaTypeParam = searchParams.get("media_type") || undefined;

  const [lightboxIdx, setLightboxIdx] = useState<number | null>(null);
  const parentRef = useRef<HTMLDivElement | null>(null);

  const isFavorite = view === "favorites" ? true : undefined;
  const effectiveView = view === "favorites" ? "timeline" : view;

  const { data: bucketsData } = useQuery({
    queryKey: ["timeline-buckets", effectiveView, isFavorite, mediaTypeParam],
    queryFn: () => api.getTimelineBuckets({ view: effectiveView, favorite: isFavorite, media_type: mediaTypeParam }),
  });

  const { data: memoriesData } = useQuery({
    queryKey: ["memories"],
    queryFn: () => api.getMemories(),
    enabled: view === "timeline" && !yearParam && !personParam && !cityParam && !mediaTypeParam,
  });

  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading } = useInfiniteQuery({
    queryKey: ["photos-timeline", effectiveView, isFavorite, yearParam, personParam, cityParam, mediaTypeParam],
    queryFn: ({ pageParam = 0 }) =>
      api.getPhotoItems({
        offset: pageParam,
        limit: PAGE_SIZE,
        view: effectiveView,
        favorite: isFavorite,
        year: yearParam,
        person_id: personParam,
        city: cityParam,
        media_type: mediaTypeParam,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage) => {
      const next = lastPage.offset + lastPage.items.length;
      return next < lastPage.total ? next : undefined;
    },
  });

  const allItems = useMemo(() => data?.pages.flatMap((p) => p.items) || [], [data]);
  const totalCount = data?.pages[0]?.total ?? 0;

  // Group items into virtualized rows (month header rows + 5-column item rows)
  type RowEntry =
    | { kind: "header"; label: string }
    | { kind: "items"; items: { item: MediaItem; flatIdx: number }[] };

  const rows: RowEntry[] = useMemo(() => {
    const out: RowEntry[] = [];
    let curKey = "";
    let curRow: { item: MediaItem; flatIdx: number }[] = [];
    allItems.forEach((item, flatIdx) => {
      const key = `${MONTH_NAMES[(item.taken_month || 1) - 1]} ${item.taken_year}`;
      if (key !== curKey) {
        if (curRow.length > 0) {
          out.push({ kind: "items", items: curRow });
          curRow = [];
        }
        curKey = key;
        out.push({ kind: "header", label: key });
      }
      curRow.push({ item, flatIdx });
      if (curRow.length === 5) {
        out.push({ kind: "items", items: curRow });
        curRow = [];
      }
    });
    if (curRow.length > 0) out.push({ kind: "items", items: curRow });
    return out;
  }, [allItems]);

  const rowVirtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: (i) => (rows[i]?.kind === "header" ? 44 : 215),
    overscan: 6,
  });

  const yearsList = useMemo(() => {
    const set = new Set<number>();
    bucketsData?.buckets.forEach((b) => set.add(b.year));
    return Array.from(set).sort((a, b) => b - a);
  }, [bucketsData]);

  const onScroll = () => {
    const el = parentRef.current;
    if (!el || !hasNextPage || isFetchingNextPage) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 900) {
      fetchNextPage();
    }
  };

  return (
    <div className="relative flex h-[calc(100vh-4rem)] flex-col">
      {/* Header / Active filters */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800/70 px-5 py-3">
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold">{title || "Photos"}</h1>
          <span className="text-xs text-zinc-400">{totalCount.toLocaleString()} items</span>
          {(yearParam || personParam || cityParam || mediaTypeParam) && (
            <button
              onClick={() => setSearchParams({})}
              className="rounded-full bg-blue-600/20 px-3 py-1 text-xs font-medium text-blue-300 hover:bg-blue-600/30"
            >
              Clear Filter ({[yearParam, cityParam, mediaTypeParam, personParam ? `Person #${personParam}` : null].filter(Boolean).join(", ")}) ×
            </button>
          )}
        </div>
      </div>

      {/* Scrollable Timeline Container */}
      <div ref={parentRef} onScroll={onScroll} className="flex-1 overflow-y-auto px-5 py-4 pr-14">
        {/* Memories Strip */}
        {memoriesData && memoriesData.memories.length > 0 && (
          <section className="mb-6">
            <h2 className="mb-2.5 flex items-center gap-2 text-sm font-semibold text-zinc-200">
              <Sparkles className="h-4 w-4 text-amber-400" /> On This Day
            </h2>
            <div className="flex gap-3 overflow-x-auto pb-2">
              {memoriesData.memories.map((mem) => (
                <button
                  key={mem.year}
                  onClick={() => setSearchParams({ year: String(mem.year) })}
                  className="group relative h-36 w-48 shrink-0 overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900"
                >
                  <img
                    src={mem.items[0]?.thumb_url}
                    alt=""
                    className="h-full w-full object-cover transition duration-300 group-hover:scale-105"
                  />
                  <div className="absolute inset-0 bg-gradient-to-t from-black/80 via-black/15 to-transparent" />
                  <div className="absolute bottom-2.5 left-3 text-left">
                    <div className="text-sm font-semibold text-white">{mem.years_ago} years ago</div>
                    <div className="text-[11px] text-zinc-300">{mem.year} · {mem.items.length} highlights</div>
                  </div>
                </button>
              ))}
            </div>
          </section>
        )}

        {isLoading ? (
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {Array.from({ length: 15 }).map((_, i) => (
              <div key={i} className="aspect-square animate-pulse rounded-lg bg-zinc-900" />
            ))}
          </div>
        ) : allItems.length === 0 ? (
          <div className="flex h-64 flex-col items-center justify-center text-zinc-400">
            <p className="text-base font-medium">No items found here yet</p>
            <p className="mt-1 text-xs text-zinc-500">
              Run Stage 1 Scan in Settings to index your Google Photos Takeout.
            </p>
          </div>
        ) : (
          <div style={{ height: `${rowVirtualizer.getTotalSize()}px`, position: "relative" }}>
            {rowVirtualizer.getVirtualItems().map((vRow) => {
              const row = rows[vRow.index];
              return (
                <div
                  key={vRow.key}
                  style={{
                    position: "absolute",
                    top: 0,
                    left: 0,
                    width: "100%",
                    transform: `translateY(${vRow.start}px)`,
                  }}
                >
                  {row.kind === "header" ? (
                    <div className="flex h-10 items-center text-sm font-semibold text-zinc-200">{row.label}</div>
                  ) : (
                    <div className="grid grid-cols-2 gap-1.5 pb-1.5 sm:grid-cols-3 md:grid-cols-5">
                      {row.items.map(({ item, flatIdx }) => (
                        <button
                          key={item.id}
                          onClick={() => setLightboxIdx(flatIdx)}
                          className="group relative aspect-square overflow-hidden rounded-md bg-zinc-900 focus:outline-none focus:ring-2 focus:ring-blue-500"
                        >
                          <img
                            src={item.thumb_url}
                            loading="lazy"
                            alt={item.orig_filename}
                            className="h-full w-full object-cover transition duration-200 group-hover:scale-[1.03]"
                          />
                          {item.media_type === "video" && (
                            <span className="absolute right-1.5 top-1.5 inline-flex items-center gap-1 rounded bg-black/70 px-1.5 py-0.5 text-[11px] font-medium text-white">
                              <Play className="h-3 w-3 fill-white" />
                              {formatDuration(item.duration_ms)}
                            </span>
                          )}
                          {item.motion_video_id && (
                            <span className="absolute left-1.5 top-1.5 rounded bg-black/65 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                              LIVE
                            </span>
                          )}
                          {item.is_favorite && (
                            <Heart className="absolute bottom-1.5 left-1.5 h-4 w-4 fill-rose-500 text-rose-500 drop-shadow" />
                          )}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Right-Edge Year Scrubber */}
      {yearsList.length > 1 && (
        <div className="absolute right-1.5 top-16 bottom-4 z-20 hidden flex-col items-end justify-center gap-0.5 sm:flex">
          {yearsList.slice(0, 22).map((yr) => (
            <button
              key={yr}
              onClick={() => setSearchParams({ year: String(yr) })}
              className={`rounded px-1.5 py-0.5 text-[10px] font-semibold transition ${
                yearParam === yr ? "bg-blue-600 text-white" : "text-zinc-500 hover:bg-zinc-800 hover:text-zinc-200"
              }`}
            >
              {yr}
            </button>
          ))}
        </div>
      )}

      {lightboxIdx !== null && (
        <LightboxModal
          items={allItems}
          index={lightboxIdx}
          onClose={() => setLightboxIdx(null)}
          onChangeIndex={setLightboxIdx}
          onFilterPerson={(pid) => navigate(`/photos?person_id=${pid}`)}
        />
      )}
    </div>
  );
};

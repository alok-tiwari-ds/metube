import React from "react";
import { Pause, Play, Square, Loader2 } from "lucide-react";
import { api, SystemStatus } from "../../api/client";

interface Props {
  indexer: SystemStatus["indexer"];
  onRefresh: () => void;
}

export const IndexerBanner: React.FC<Props> = ({ indexer, onRefresh }) => {
  if (!indexer.running) return null;
  const pct = indexer.total > 0 ? Math.min(100, Math.round((indexer.processed / indexer.total) * 100)) : 0;

  const label =
    indexer.stage === "stage1_scan"
      ? "Stage 1/3: Scanning Takeout & Metadata"
      : indexer.stage === "stage2_thumbs"
      ? "Stage 2/3: Generating Thumbnails & Video Sprites"
      : indexer.stage === "stage3_ai"
      ? "Stage 3/3: Offline CLIP & Face AI Indexing"
      : "Indexing...";

  return (
    <div className="flex flex-wrap items-center justify-between gap-3 border-b border-blue-900/50 bg-blue-950/40 px-4 py-2 text-xs text-blue-100">
      <div className="flex min-w-0 flex-1 items-center gap-3">
        <Loader2 className={`h-4 w-4 shrink-0 text-blue-400 ${indexer.paused ? "" : "animate-spin"}`} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-2">
            <span className="font-medium">
              {label} {indexer.paused ? "(Paused)" : ""}
            </span>
            <span className="shrink-0 tabular-nums text-blue-300">
              {indexer.processed.toLocaleString()} / {indexer.total.toLocaleString()} ({pct}%) · {indexer.items_per_sec}/s
            </span>
          </div>
          <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-blue-950">
            <div className="h-full rounded-full bg-blue-500 transition-all duration-300" style={{ width: `${pct}%` }} />
          </div>
        </div>
      </div>

      <div className="flex items-center gap-1.5">
        {indexer.paused ? (
          <button
            onClick={async () => {
              await api.resumeIndex();
              onRefresh();
            }}
            className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 font-medium hover:bg-blue-500"
          >
            <Play className="h-3 w-3" /> Resume
          </button>
        ) : (
          <button
            onClick={async () => {
              await api.pauseIndex();
              onRefresh();
            }}
            className="inline-flex items-center gap-1 rounded-lg bg-zinc-800 px-2.5 py-1 font-medium hover:bg-zinc-700"
          >
            <Pause className="h-3 w-3" /> Pause
          </button>
        )}
        <button
          onClick={async () => {
            await api.stopIndex();
            onRefresh();
          }}
          className="inline-flex items-center gap-1 rounded-lg bg-zinc-800 px-2.5 py-1 font-medium text-red-300 hover:bg-zinc-700"
        >
          <Square className="h-3 w-3" /> Stop
        </button>
      </div>
    </div>
  );
};

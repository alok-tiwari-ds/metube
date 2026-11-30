import React from "react";
import { useQuery } from "@tanstack/react-query";
import { Trash2, X } from "lucide-react";
import { api } from "../api/client";
import { VideoCard } from "./VideoCard";

export const HistoryPage: React.FC = () => {
  const { data, isLoading, refetch } = useQuery({
    queryKey: ["youtube-history"],
    queryFn: () => api.getHistory(),
  });

  return (
    <div className="p-6">
      <div className="mb-6 flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">Watch History</h1>
          <p className="text-xs text-zinc-400">Stored locally in SQLite so you can resume any video</p>
        </div>
        {data && data.videos.length > 0 && (
          <button
            onClick={async () => {
              await api.clearHistory();
              refetch();
            }}
            className="inline-flex items-center gap-1.5 rounded-full border border-zinc-700 px-3.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800"
          >
            <Trash2 className="h-3.5 w-3.5" /> Clear All History
          </button>
        )}
      </div>

      {isLoading ? (
        <div className="text-sm text-zinc-400">Loading history...</div>
      ) : !data?.videos.length ? (
        <p className="text-sm text-zinc-500">No watch history yet.</p>
      ) : (
        <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {data.videos.map((v) => (
            <div key={v.id} className="relative">
              <VideoCard video={v} />
              <button
                onClick={async () => {
                  await api.deleteHistoryItem(v.id);
                  refetch();
                }}
                className="mt-1 inline-flex items-center gap-1 text-[11px] text-zinc-500 hover:text-red-400"
              >
                <X className="h-3 w-3" /> Remove from history
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

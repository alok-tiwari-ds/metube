import React, { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Cpu, HardDrive, Merge, Play, RefreshCw, Unplug, Users, EyeOff } from "lucide-react";
import { AppHeader } from "../components/shared/AppHeader";
import { IndexerBanner } from "../components/shared/IndexerBanner";
import { api, formatBytes, SystemStatus } from "../api/client";

interface Props {
  status: SystemStatus;
  onRefresh: () => void;
}

export const SettingsPage: React.FC<Props> = ({ status, onRefresh }) => {
  const qc = useQueryClient();
  const [minSec, setMinSec] = useState(status.config.min_youtube_duration_sec);
  const [hideMotion, setHideMotion] = useState(status.config.hide_motion_photos_in_youtube);
  const [aiThreads, setAiThreads] = useState(status.config.ai_threads);
  const [cacheGb, setCacheGb] = useState(status.config.transcode_cache_max_gb);
  const [saving, setSaving] = useState(false);

  // People Manager state
  const [selectedPeople, setSelectedPeople] = useState<number[]>([]);
  const [editingPersonId, setEditingPersonId] = useState<number | null>(null);
  const [personNameInput, setPersonNameInput] = useState("");

  const { data: peopleData, refetch: refetchPeople } = useQuery({
    queryKey: ["people-settings"],
    queryFn: () => api.getPeople(false),
  });

  const saveSettings = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await api.updateConfig({
        min_youtube_duration_sec: minSec,
        hide_motion_photos_in_youtube: hideMotion,
        ai_threads: aiThreads,
        transcode_cache_max_gb: cacheGb,
      });
      onRefresh();
    } finally {
      setSaving(false);
    }
  };

  const toggleSelectPerson = (id: number) => {
    setSelectedPeople((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const mergeSelected = async () => {
    if (selectedPeople.length < 2) return;
    const [targetId, ...sourceIds] = selectedPeople;
    await api.mergePeople(sourceIds, targetId);
    setSelectedPeople([]);
    refetchPeople();
    qc.invalidateQueries({ queryKey: ["people"] });
  };

  const savePersonName = async (id: number) => {
    await api.patchPerson(id, { name: personNameInput.trim() || null });
    setEditingPersonId(null);
    refetchPeople();
    qc.invalidateQueries({ queryKey: ["people"] });
  };

  return (
    <div className="flex min-h-screen flex-col bg-zinc-950 text-zinc-100">
      <AppHeader status={status} scope="settings" />
      <IndexerBanner indexer={status.indexer} onRefresh={onRefresh} />

      <main className="mx-auto w-full max-w-5xl space-y-8 p-6">
        {/* Drive & Safe Disconnect */}
        <section className="rounded-2xl border border-zinc-800 bg-zinc-900/60 p-6">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="flex items-start gap-3">
              <HardDrive className="mt-1 h-6 w-6 text-emerald-400" />
              <div>
                <h2 className="text-lg font-semibold">External USB Storage</h2>
                <p className="mt-1 text-xs text-zinc-400">
                  Takeout (Read-Only): <span className="text-zinc-200">{status.config.takeout_path}</span>
                </p>
                <p className="mt-0.5 text-xs text-zinc-400">
                  Index &amp; Thumbnails: <span className="text-zinc-200">{status.config.data_dir}</span>
                </p>
                <p className="mt-1 text-xs text-emerald-400">
                  {formatBytes(status.drive.free_bytes)} free of {formatBytes(status.drive.total_bytes)}
                </p>
              </div>
            </div>

            <button
              onClick={async () => {
                await api.safeDisconnect();
                onRefresh();
              }}
              className="inline-flex items-center gap-2 rounded-xl border border-amber-700/70 bg-amber-950/50 px-4 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-900/60"
            >
              <Unplug className="h-4 w-4" /> Safely Disconnect Drive
            </button>
          </div>
        </section>

        {/* 3-Stage Indexer & Models */}
        <section className="rounded-2xl border border-zinc-800 bg-zinc-900/60 p-6">
          <div className="mb-4 flex items-center gap-2">
            <Cpu className="h-5 w-5 text-blue-400" />
            <h2 className="text-lg font-semibold">Offline Indexer &amp; AI Models</h2>
          </div>

          <div className="mb-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-3">
              <div className="text-xs text-zinc-400">Indexed Media</div>
              <div className="mt-1 text-xl font-bold">{status.counts.total_media.toLocaleString()}</div>
            </div>
            <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-3">
              <div className="text-xs text-zinc-400">Thumbnails Ready</div>
              <div className="mt-1 text-xl font-bold">{status.counts.thumbs_ready.toLocaleString()}</div>
            </div>
            <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-3">
              <div className="text-xs text-zinc-400">CLIP AI Indexed</div>
              <div className="mt-1 text-xl font-bold">{status.counts.clip_indexed.toLocaleString()}</div>
            </div>
            <div className="rounded-xl border border-zinc-800 bg-zinc-950/70 p-3">
              <div className="text-xs text-zinc-400">Faces Indexed</div>
              <div className="mt-1 text-xl font-bold">{status.counts.faces_indexed.toLocaleString()}</div>
            </div>
          </div>

          <div className="mb-5 flex flex-wrap gap-2 text-xs">
            <span className={`rounded-full px-3 py-1 ${status.drive.models.clip ? "bg-emerald-950 text-emerald-300" : "bg-zinc-800 text-zinc-400"}`}>
              CLIP Vision/Text ONNX: {status.drive.models.clip ? "Ready" : "Missing"}
            </span>
            <span className={`rounded-full px-3 py-1 ${status.drive.models.faces ? "bg-emerald-950 text-emerald-300" : "bg-zinc-800 text-zinc-400"}`}>
              InsightFace ONNX: {status.drive.models.faces ? "Ready" : "Missing"}
            </span>
            <span className={`rounded-full px-3 py-1 ${status.drive.models.geonames ? "bg-emerald-950 text-emerald-300" : "bg-zinc-800 text-zinc-400"}`}>
              GeoNames Offline Cities: {status.drive.models.geonames ? "Ready" : "Missing"}
            </span>
          </div>

          <div className="flex flex-wrap gap-2">
            {[
              { stage: "all", label: "Run All Stages (1 → 2 → 3)" },
              { stage: "1", label: "Stage 1: Scan Takeout & Metadata" },
              { stage: "2", label: "Stage 2: Generate Thumbs & Sprites" },
              { stage: "3", label: "Stage 3: Offline CLIP & Face AI" },
            ].map((b) => (
              <button
                key={b.stage}
                disabled={status.indexer.running}
                onClick={async () => {
                  await api.startIndex(b.stage);
                  onRefresh();
                }}
                className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-40"
              >
                <Play className="h-3.5 w-3.5" /> {b.label}
              </button>
            ))}
          </div>
        </section>

        {/* Playback & Performance Config */}
        <form onSubmit={saveSettings} className="rounded-2xl border border-zinc-800 bg-zinc-900/60 p-6 space-y-4">
          <h2 className="text-lg font-semibold">Local YouTube &amp; Transcoding Preferences</h2>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs text-zinc-400">Min YouTube Video Duration (sec)</label>
              <input
                type="number"
                step="0.5"
                min="0"
                value={minSec}
                onChange={(e) => setMinSec(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-zinc-400">ONNX AI CPU Threads</label>
              <input
                type="number"
                min="1"
                max="16"
                value={aiThreads}
                onChange={(e) => setAiThreads(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs text-zinc-400">Transcode Cache Quota (GB on USB)</label>
              <input
                type="number"
                step="0.5"
                min="1"
                value={cacheGb}
                onChange={(e) => setCacheGb(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm"
              />
            </div>
          </div>

          <label className="flex items-center gap-2 text-sm text-zinc-300">
            <input
              type="checkbox"
              checked={hideMotion}
              onChange={(e) => setHideMotion(e.target.checked)}
              className="accent-blue-600"
            />
            Hide Live / Motion Photo companion clips from Local YouTube
          </label>

          <button
            type="submit"
            disabled={saving}
            className="rounded-xl bg-zinc-100 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-white"
          >
            {saving ? "Saving..." : "Save Preferences"}
          </button>
        </form>

        {/* People & Face Cluster Manager */}
        <section className="rounded-2xl border border-zinc-800 bg-zinc-900/60 p-6">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Users className="h-5 w-5 text-blue-400" />
              <h2 className="text-lg font-semibold">People &amp; Face Clusters</h2>
            </div>

            <div className="flex items-center gap-2">
              {selectedPeople.length >= 2 && (
                <button
                  onClick={mergeSelected}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500"
                >
                  <Merge className="h-3.5 w-3.5" /> Merge {selectedPeople.length} Selected
                </button>
              )}
              <button
                onClick={async () => {
                  await api.reclusterPeople();
                  refetchPeople();
                }}
                className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-700 bg-zinc-800 px-3 py-1.5 text-xs hover:bg-zinc-700"
              >
                <RefreshCw className="h-3.5 w-3.5" /> Re-cluster Unassigned
              </button>
            </div>
          </div>

          <p className="mb-4 text-xs text-zinc-400">
            Click a face avatar to select multiple clusters to merge (first selected becomes the primary person), or click a name to label them.
          </p>

          {!peopleData?.people.length ? (
            <p className="text-xs text-zinc-500">No face clusters detected yet.</p>
          ) : (
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 md:grid-cols-6">
              {peopleData.people.map((p) => {
                const selected = selectedPeople.includes(p.id);
                return (
                  <div
                    key={p.id}
                    className={`rounded-xl border p-2.5 text-center transition ${
                      selected ? "border-emerald-500 bg-emerald-950/30" : "border-zinc-800 bg-zinc-950/60"
                    }`}
                  >
                    <button
                      onClick={() => toggleSelectPerson(p.id)}
                      className="mx-auto block h-20 w-20 overflow-hidden rounded-full border border-zinc-700"
                    >
                      {p.cover_url && <img src={p.cover_url} alt={p.display_name} className="h-full w-full object-cover" />}
                    </button>

                    {editingPersonId === p.id ? (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          savePersonName(p.id);
                        }}
                        className="mt-2 space-y-1"
                      >
                        <input
                          value={personNameInput}
                          onChange={(e) => setPersonNameInput(e.target.value)}
                          placeholder="Name..."
                          autoFocus
                          className="w-full rounded bg-zinc-900 px-2 py-1 text-xs focus:outline-none"
                        />
                        <button type="submit" className="w-full rounded bg-blue-600 py-0.5 text-[11px] text-white">
                          Save
                        </button>
                      </form>
                    ) : (
                      <div className="mt-2">
                        <button
                          onClick={() => {
                            setEditingPersonId(p.id);
                            setPersonNameInput(p.name || "");
                          }}
                          className="block w-full truncate text-xs font-medium text-zinc-200 hover:text-blue-400"
                        >
                          {p.display_name}
                        </button>
                        <div className="mt-0.5 flex items-center justify-center gap-2 text-[11px] text-zinc-500">
                          <span>{p.media_count} items</span>
                          <button
                            onClick={async () => {
                              await api.patchPerson(p.id, { is_hidden: true });
                              refetchPeople();
                            }}
                            title="Hide cluster"
                            className="hover:text-red-400"
                          >
                            <EyeOff className="h-3 w-3" />
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </main>
    </div>
  );
};

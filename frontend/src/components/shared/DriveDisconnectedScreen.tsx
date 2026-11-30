import React, { useState } from "react";
import { HardDrive, RefreshCw, Search, FolderCheck } from "lucide-react";
import { api, formatBytes, SystemStatus } from "../../api/client";

interface Props {
  status: SystemStatus;
  onChanged: () => void;
}

export const DriveDisconnectedScreen: React.FC<Props> = ({ status, onChanged }) => {
  const [candidates, setCandidates] = useState<any[]>([]);
  const [takeoutPath, setTakeoutPath] = useState(status.config.takeout_path || "");
  const [dataDir, setDataDir] = useState(status.config.data_dir || "");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const scanDrives = async () => {
    setBusy(true);
    setErr(null);
    try {
      const res = await api.discoverDrives();
      setCandidates(res.candidates);
      if (res.candidates.length === 1) {
        setTakeoutPath(res.candidates[0].takeout_path);
        setDataDir(res.candidates[0].suggested_data_dir);
      }
    } catch (e: any) {
      setErr(e.message || "Scan failed");
    } finally {
      setBusy(false);
    }
  };

  const reconnect = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.reconnectDrive();
      onChanged();
    } catch (e: any) {
      setErr("Drive is still not mounted at the configured path.");
    } finally {
      setBusy(false);
    }
  };

  const savePaths = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr(null);
    try {
      await api.updateConfig({ takeout_path: takeoutPath, data_dir: dataDir });
      onChanged();
    } catch (e: any) {
      setErr(e.message || "Failed to save configuration");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-zinc-950 p-6 text-zinc-100">
      <div className="w-full max-w-2xl rounded-2xl border border-zinc-800 bg-zinc-900/90 p-8 shadow-2xl">
        <div className="mb-6 flex items-center gap-4">
          <div className="flex h-14 w-14 items-center justify-center rounded-2xl bg-amber-500/15 text-amber-400">
            <HardDrive className="h-8 w-8" />
          </div>
          <div>
            <h1 className="text-2xl font-semibold">
              {status.drive.status === "unconfigured"
                ? "Connect Your Google Photos Takeout Drive"
                : status.drive.disconnected_manually
                ? "USB Drive Safely Disconnected"
                : "External USB Drive Disconnected"}
            </h1>
            <p className="mt-1 text-sm text-zinc-400">
              All photos, videos, thumbnails, and metadata stay on your external USB drive. Plug it in to browse offline.
            </p>
          </div>
        </div>

        {status.config.takeout_path && (
          <div className="mb-6 rounded-xl border border-zinc-800 bg-zinc-950/70 p-4 text-xs text-zinc-400">
            <div>
              <span className="font-medium text-zinc-300">Takeout (Read-Only):</span> {status.config.takeout_path}
            </div>
            <div className="mt-1">
              <span className="font-medium text-zinc-300">Index &amp; Thumbnails:</span> {status.config.data_dir}
            </div>
          </div>
        )}

        <div className="mb-6 flex flex-wrap gap-3">
          {status.config.takeout_path && (
            <button
              onClick={reconnect}
              disabled={busy}
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-50"
            >
              <RefreshCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} />
              Reconnect Drive
            </button>
          )}
          <button
            onClick={scanDrives}
            disabled={busy}
            className="inline-flex items-center gap-2 rounded-xl border border-zinc-700 bg-zinc-800 px-4 py-2.5 text-sm font-medium text-zinc-200 hover:bg-zinc-700 disabled:opacity-50"
          >
            <Search className="h-4 w-4" />
            Scan Mounted USB Drives
          </button>
        </div>

        {candidates.length > 0 && (
          <div className="mb-6 space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-zinc-400">Detected Takeout Folders</div>
            {candidates.map((c) => (
              <button
                key={c.takeout_path}
                type="button"
                onClick={() => {
                  setTakeoutPath(c.takeout_path);
                  setDataDir(c.suggested_data_dir);
                }}
                className="flex w-full items-center justify-between rounded-xl border border-zinc-700/80 bg-zinc-950 p-3 text-left hover:border-blue-500"
              >
                <div>
                  <div className="flex items-center gap-2 text-sm font-medium text-zinc-100">
                    <FolderCheck className="h-4 w-4 text-emerald-400" />
                    {c.drive_name}
                    {c.has_existing_db && (
                      <span className="rounded bg-emerald-950 px-1.5 py-0.5 text-[10px] text-emerald-300">
                        Existing DB
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 text-xs text-zinc-400">{c.takeout_path}</div>
                </div>
                <span className="text-xs text-zinc-400">{formatBytes(c.free_bytes)} free</span>
              </button>
            ))}
          </div>
        )}

        <form onSubmit={savePaths} className="space-y-3 border-t border-zinc-800 pt-5">
          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-400">Extracted Google Photos Path</label>
            <input
              type="text"
              value={takeoutPath}
              onChange={(e) => setTakeoutPath(e.target.value)}
              placeholder="/run/media/<user>/<drive>/Takeout/Google Photos"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 focus:border-blue-500 focus:outline-none"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-400">MeTube Data Directory (on USB)</label>
            <input
              type="text"
              value={dataDir}
              onChange={(e) => setDataDir(e.target.value)}
              placeholder="/run/media/<user>/<drive>/.metube-data"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 focus:border-blue-500 focus:outline-none"
            />
          </div>
          {err && <p className="text-xs text-red-400">{err}</p>}
          <button
            type="submit"
            disabled={busy || !takeoutPath || !dataDir}
            className="rounded-xl bg-zinc-100 px-4 py-2 text-sm font-semibold text-zinc-950 hover:bg-white disabled:opacity-40"
          >
            Save &amp; Connect
          </button>
        </form>
      </div>
    </div>
  );
};

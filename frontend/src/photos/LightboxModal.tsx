import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  Heart,
  Info,
  Play,
  PlaySquare,
  Plus,
  Trash2,
  X,
  ZoomIn,
  ZoomOut,
  Archive,
  Sparkles,
  MapPin,
  Camera,
  Calendar,
} from "lucide-react";
import { api, formatBytes, formatDate, formatDuration, MediaItem } from "../api/client";

interface Props {
  items: MediaItem[];
  index: number;
  onClose: () => void;
  onChangeIndex: (next: number) => void;
  onFilterPerson?: (personId: number) => void;
}

export const LightboxModal: React.FC<Props> = ({ items, index, onClose, onChangeIndex, onFilterPerson }) => {
  const current = items[index];
  const navigate = useNavigate();
  const qc = useQueryClient();

  const [showInfo, setShowInfo] = useState(false);
  const [zoomed, setZoomed] = useState(false);
  const [slideshow, setSlideshow] = useState(false);
  const [playMotion, setPlayMotion] = useState(false);
  const [editDesc, setEditDesc] = useState("");
  const [editTitle, setEditTitle] = useState("");
  const [newTag, setNewTag] = useState("");
  const [selectedAlbumId, setSelectedAlbumId] = useState<string>("");

  const { data: detailData, refetch: refetchDetail } = useQuery({
    queryKey: ["photo-detail", current?.id],
    queryFn: () => api.getPhotoDetail(current.id),
    enabled: Boolean(current?.id),
  });

  const { data: albumsData } = useQuery({
    queryKey: ["albums"],
    queryFn: () => api.getAlbums(),
    enabled: showInfo,
  });

  const detail = detailData?.item || current;

  useEffect(() => {
    setZoomed(false);
    setPlayMotion(false);
    if (detail) {
      setEditDesc(detail.description || "");
      setEditTitle(detail.custom_title || "");
    }
  }, [current?.id, detail?.custom_title, detail?.description]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA") return;
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowRight" && index < items.length - 1) onChangeIndex(index + 1);
      else if (e.key === "ArrowLeft" && index > 0) onChangeIndex(index - 1);
      else if (e.key.toLowerCase() === "i") setShowInfo((v) => !v);
      else if (e.key.toLowerCase() === "f") toggleFavorite();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  useEffect(() => {
    if (!slideshow) return;
    const t = setInterval(() => {
      onChangeIndex(index < items.length - 1 ? index + 1 : 0);
    }, 3500);
    return () => clearInterval(t);
  }, [slideshow, index, items.length, onChangeIndex]);

  if (!current) return null;

  const toggleFavorite = async () => {
    await api.patchMedia(current.id, { is_favorite: !detail.is_favorite });
    refetchDetail();
    qc.invalidateQueries({ queryKey: ["photos-timeline"] });
  };

  const toggleArchive = async () => {
    await api.patchMedia(current.id, { is_archived: !detail.is_archived });
    refetchDetail();
    qc.invalidateQueries({ queryKey: ["photos-timeline"] });
  };

  const toggleTrash = async () => {
    await api.patchMedia(current.id, { in_trash: !detail.in_trash });
    qc.invalidateQueries({ queryKey: ["photos-timeline"] });
    onClose();
  };

  const saveEdits = async () => {
    await api.patchMedia(current.id, {
      custom_title: editTitle.trim() || null,
      custom_description: editDesc,
    });
    refetchDetail();
    qc.invalidateQueries({ queryKey: ["photos-timeline"] });
  };

  const addTag = async (e: React.FormEvent) => {
    e.preventDefault();
    const t = newTag.trim();
    if (!t) return;
    const nextTags = Array.from(new Set([...(detail.tags || []), t]));
    await api.patchMedia(current.id, { tags: nextTags });
    setNewTag("");
    refetchDetail();
  };

  const removeTag = async (tagToRemove: string) => {
    const nextTags = (detail.tags || []).filter((t) => t !== tagToRemove);
    await api.patchMedia(current.id, { tags: nextTags });
    refetchDetail();
  };

  const addToAlbum = async () => {
    if (!selectedAlbumId) return;
    await api.addToAlbum(Number(selectedAlbumId), [current.id]);
    setSelectedAlbumId("");
    refetchDetail();
  };

  return (
    <div className="fixed inset-0 z-50 flex bg-black/95 text-zinc-100">
      {/* Main Media Stage */}
      <div className="relative flex flex-1 flex-col">
        {/* Top Bar */}
        <div className="flex items-center justify-between px-4 py-3">
          <button
            onClick={onClose}
            className="rounded-full bg-zinc-900/70 p-2 text-zinc-200 hover:bg-zinc-800"
            title="Close (Esc)"
          >
            <X className="h-5 w-5" />
          </button>

          <div className="flex items-center gap-2">
            {detail.media_type === "video" && !detail.is_motion_companion && (
              <button
                onClick={() => {
                  onClose();
                  navigate(`/youtube/watch?v=${detail.id}`);
                }}
                className="inline-flex items-center gap-1.5 rounded-full bg-red-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-red-500"
              >
                <PlaySquare className="h-4 w-4" />
                Watch in Local YouTube
              </button>
            )}
            {detail.motion_stream_url && (
              <button
                onClick={() => setPlayMotion((v) => !v)}
                className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium ${
                  playMotion ? "bg-amber-500 text-black" : "bg-zinc-800 text-zinc-200 hover:bg-zinc-700"
                }`}
              >
                <Sparkles className="h-3.5 w-3.5" />
                {playMotion ? "Live Motion On" : "Play Live Photo"}
              </button>
            )}
            {detail.media_type === "photo" && (
              <>
                <button
                  onClick={() => setZoomed((z) => !z)}
                  className="rounded-full bg-zinc-900/70 p-2 hover:bg-zinc-800"
                  title="Zoom"
                >
                  {zoomed ? <ZoomOut className="h-5 w-5" /> : <ZoomIn className="h-5 w-5" />}
                </button>
                <button
                  onClick={() => setSlideshow((s) => !s)}
                  className={`rounded-full px-3 py-1.5 text-xs font-medium ${
                    slideshow ? "bg-blue-600 text-white" : "bg-zinc-900/70 text-zinc-200 hover:bg-zinc-800"
                  }`}
                >
                  {slideshow ? "Stop Slideshow" : "Slideshow"}
                </button>
              </>
            )}
            <button
              onClick={toggleFavorite}
              className="rounded-full bg-zinc-900/70 p-2 hover:bg-zinc-800"
              title="Favorite (F)"
            >
              <Heart className={`h-5 w-5 ${detail.is_favorite ? "fill-rose-500 text-rose-500" : ""}`} />
            </button>
            <button
              onClick={toggleArchive}
              className="rounded-full bg-zinc-900/70 p-2 hover:bg-zinc-800"
              title={detail.is_archived ? "Unarchive" : "Archive"}
            >
              <Archive className={`h-5 w-5 ${detail.is_archived ? "text-blue-400" : ""}`} />
            </button>
            <button
              onClick={toggleTrash}
              className="rounded-full bg-zinc-900/70 p-2 hover:bg-zinc-800"
              title={detail.in_trash ? "Restore from Trash" : "Move to Trash (local only)"}
            >
              <Trash2 className={`h-5 w-5 ${detail.in_trash ? "text-emerald-400" : ""}`} />
            </button>
            <button
              onClick={() => setShowInfo((s) => !s)}
              className={`rounded-full p-2 ${showInfo ? "bg-blue-600 text-white" : "bg-zinc-900/70 hover:bg-zinc-800"}`}
              title="Info (I)"
            >
              <Info className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Viewer */}
        <div className="relative flex flex-1 items-center justify-center overflow-hidden px-12 pb-6">
          {index > 0 && (
            <button
              onClick={() => onChangeIndex(index - 1)}
              className="absolute left-3 z-10 rounded-full bg-zinc-900/75 p-3 hover:bg-zinc-800"
            >
              <ChevronLeft className="h-6 w-6" />
            </button>
          )}

          {detail.media_type === "video" ? (
            <video
              key={detail.id}
              src={detail.stream_url}
              poster={detail.thumb_url}
              controls
              autoPlay
              className="max-h-full max-w-full rounded-lg bg-black shadow-2xl"
            />
          ) : playMotion && detail.motion_stream_url ? (
            <video
              key={`motion-${detail.id}`}
              src={detail.motion_stream_url}
              autoPlay
              loop
              playsInline
              muted
              className="max-h-full max-w-full rounded-lg object-contain shadow-2xl"
            />
          ) : (
            <img
              key={detail.id}
              src={detail.preview_url}
              alt={detail.orig_filename}
              onClick={() => setZoomed((z) => !z)}
              className={`max-h-full max-w-full select-none object-contain transition-transform duration-200 ${
                zoomed ? "scale-150 cursor-zoom-out" : "cursor-zoom-in"
              }`}
            />
          )}

          {index < items.length - 1 && (
            <button
              onClick={() => onChangeIndex(index + 1)}
              className="absolute right-3 z-10 rounded-full bg-zinc-900/75 p-3 hover:bg-zinc-800"
            >
              <ChevronRight className="h-6 w-6" />
            </button>
          )}
        </div>
      </div>

      {/* Info Drawer */}
      {showInfo && (
        <aside className="flex w-80 shrink-0 flex-col gap-5 overflow-y-auto border-l border-zinc-800 bg-zinc-950 p-5 text-sm">
          <div>
            <h2 className="text-base font-semibold">Info</h2>
            <p className="mt-0.5 text-xs text-zinc-500">Edits are saved locally in SQLite (USB Takeout untouched)</p>
          </div>

          <div className="space-y-2">
            <label className="text-xs font-medium text-zinc-400">Title</label>
            <input
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              placeholder={detail.orig_filename}
              className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-100 focus:border-blue-500 focus:outline-none"
            />
            <label className="block text-xs font-medium text-zinc-400">Description</label>
            <textarea
              rows={3}
              value={editDesc}
              onChange={(e) => setEditDesc(e.target.value)}
              placeholder="Add a caption or description..."
              className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs text-zinc-100 focus:border-blue-500 focus:outline-none"
            />
            <button
              onClick={saveEdits}
              className="rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-500"
            >
              Save Caption
            </button>
          </div>

          {/* People */}
          {detail.faces && detail.faces.length > 0 && (
            <div>
              <div className="mb-2 text-xs font-medium text-zinc-400">People</div>
              <div className="flex flex-wrap gap-2">
                {detail.faces.map((f) => (
                  <button
                    key={f.face_id}
                    onClick={() => {
                      if (f.person_id && onFilterPerson) {
                        onClose();
                        onFilterPerson(f.person_id);
                      }
                    }}
                    className="flex items-center gap-2 rounded-full border border-zinc-800 bg-zinc-900 py-1 pl-1 pr-3 text-xs hover:border-blue-500"
                  >
                    <img src={f.crop_url} alt="" className="h-6 w-6 rounded-full object-cover" />
                    <span>{f.person_name || (f.person_id ? `Person #${f.person_id}` : "Unknown")}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          {/* Metadata facts */}
          <div className="space-y-2.5 border-t border-zinc-800 pt-4 text-xs text-zinc-300">
            <div className="flex items-start gap-2.5">
              <Calendar className="mt-0.5 h-4 w-4 shrink-0 text-zinc-500" />
              <div>
                <div className="font-medium">{formatDate(detail.taken_at)}</div>
                <div className="text-zinc-500">{new Date(detail.taken_at * 1000).toLocaleTimeString()}</div>
              </div>
            </div>

            {(detail.location_city || detail.lat !== null) && (
              <div className="flex items-start gap-2.5">
                <MapPin className="mt-0.5 h-4 w-4 shrink-0 text-zinc-500" />
                <div>
                  <div>
                    {[detail.location_city, detail.location_region, detail.location_country].filter(Boolean).join(", ") ||
                      "GPS Coordinates"}
                  </div>
                  {detail.lat !== null && detail.lng !== null && (
                    <div className="text-zinc-500">
                      {detail.lat.toFixed(4)}, {detail.lng.toFixed(4)}
                    </div>
                  )}
                </div>
              </div>
            )}

            <div className="flex items-start gap-2.5">
              <Camera className="mt-0.5 h-4 w-4 shrink-0 text-zinc-500" />
              <div>
                <div className="break-all font-medium">{detail.orig_filename}</div>
                <div className="text-zinc-500">
                  {[
                    detail.camera_make,
                    detail.camera_model,
                    detail.width && detail.height ? `${detail.width}×${detail.height}` : null,
                    detail.duration_ms ? formatDuration(detail.duration_ms) : null,
                    detail.file_size ? formatBytes(detail.file_size) : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
                {detail.rel_path && <div className="mt-1 break-all text-[11px] text-zinc-600">{detail.rel_path}</div>}
              </div>
            </div>
          </div>

          {/* Tags */}
          <div className="border-t border-zinc-800 pt-4">
            <div className="mb-2 text-xs font-medium text-zinc-400">Tags</div>
            <div className="mb-2 flex flex-wrap gap-1.5">
              {(detail.tags || []).map((t) => (
                <span key={t} className="inline-flex items-center gap-1 rounded-full bg-zinc-800 px-2.5 py-0.5 text-xs">
                  #{t}
                  <button onClick={() => removeTag(t)} className="text-zinc-400 hover:text-white">
                    ×
                  </button>
                </span>
              ))}
            </div>
            <form onSubmit={addTag} className="flex gap-1.5">
              <input
                value={newTag}
                onChange={(e) => setNewTag(e.target.value)}
                placeholder="Add tag..."
                className="flex-1 rounded-lg border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-xs"
              />
              <button type="submit" className="rounded-lg bg-zinc-800 px-2.5 py-1 text-xs hover:bg-zinc-700">
                <Plus className="h-3.5 w-3.5" />
              </button>
            </form>
          </div>

          {/* Albums */}
          <div className="border-t border-zinc-800 pt-4">
            <div className="mb-2 text-xs font-medium text-zinc-400">Albums</div>
            <div className="mb-2 flex flex-wrap gap-1.5">
              {(detail.albums || []).map((a) => (
                <button
                  key={a.id}
                  onClick={() => {
                    onClose();
                    navigate(`/photos/albums/${a.id}`);
                  }}
                  className="rounded-lg border border-zinc-800 bg-zinc-900 px-2.5 py-1 text-xs hover:border-blue-500"
                >
                  {a.title}
                </button>
              ))}
            </div>
            {albumsData && (
              <div className="flex gap-1.5">
                <select
                  value={selectedAlbumId}
                  onChange={(e) => setSelectedAlbumId(e.target.value)}
                  className="flex-1 rounded-lg border border-zinc-800 bg-zinc-900 px-2 py-1 text-xs"
                >
                  <option value="">Add to album...</option>
                  {albumsData.albums.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.title}
                    </option>
                  ))}
                </select>
                <button
                  onClick={addToAlbum}
                  disabled={!selectedAlbumId}
                  className="rounded-lg bg-zinc-800 px-2.5 py-1 text-xs hover:bg-zinc-700 disabled:opacity-40"
                >
                  Add
                </button>
              </div>
            )}
          </div>
        </aside>
      )}
    </div>
  );
};

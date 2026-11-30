import React, { useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Clock, Edit3, Image, ListPlus, MapPin, Save, ThumbsUp } from "lucide-react";
import { api, formatBytes, formatDate } from "../api/client";
import { VideoCard } from "./VideoCard";
import { VideoPlayer } from "./VideoPlayer";

function parseChaptersInText(text: string, onSeek: (sec: number) => void): React.ReactNode {
  const re = /\b(?:(\d{1,2}):)?(\d{1,2}):(\d{2})\b/g;
  const parts: React.ReactNode[] = [];
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(text.slice(last, m.index));
    const h = m[1] ? Number(m[1]) : 0;
    const min = Number(m[2]);
    const sec = Number(m[3]);
    const totalSec = h * 3600 + min * 60 + sec;
    const label = m[0];
    parts.push(
      <button
        key={`${m.index}-${label}`}
        onClick={() => onSeek(totalSec)}
        className="font-medium text-blue-400 hover:underline"
      >
        {label}
      </button>
    );
    last = re.lastIndex;
  }
  if (last < text.length) parts.push(text.slice(last));
  return parts;
}

export const WatchPage: React.FC = () => {
  const [sp] = useSearchParams();
  const navigate = useNavigate();
  const qc = useQueryClient();

  const mediaId = Number(sp.get("v"));
  const listId = sp.get("list") ? Number(sp.get("list")) : undefined;
  const tParam = sp.get("t") ? Number(sp.get("t")) : undefined;

  const [theatre, setTheatre] = useState(false);
  const [autoplay, setAutoplay] = useState(true);
  const [editing, setEditing] = useState(false);
  const [editTitle, setEditTitle] = useState("");
  const [editDesc, setEditDesc] = useState("");
  const [editTags, setEditTags] = useState("");
  const [seekToSec, setSeekToSec] = useState<number | null>(null);
  const [plMenuOpen, setPlMenuOpen] = useState(false);

  const { data: videoData, refetch } = useQuery({
    queryKey: ["youtube-video", mediaId],
    queryFn: () => api.getYoutubeVideo(mediaId),
    enabled: Boolean(mediaId),
  });

  const { data: upNextData } = useQuery({
    queryKey: ["youtube-up-next", mediaId, listId],
    queryFn: () => api.getUpNext(mediaId, listId, videoData?.video.album?.id),
    enabled: Boolean(mediaId),
  });

  const { data: playlistsData } = useQuery({
    queryKey: ["youtube-playlists"],
    queryFn: () => api.getPlaylists(),
  });

  const video = videoData?.video;

  useEffect(() => {
    if (video) {
      setEditTitle(video.custom_title || video.title);
      setEditDesc(video.description || "");
      setEditTags((video.tags || []).join(", "));
      setSeekToSec(tParam ?? null);
    }
  }, [video?.id, tParam]);

  if (!mediaId) return <div className="p-6 text-zinc-400">No video selected.</div>;
  if (!video) return <div className="p-6 text-zinc-400">Loading video...</div>;

  const watchLaterPl = playlistsData?.playlists.find((p) => p.system_type === "watch_later");
  const likedPl = playlistsData?.playlists.find((p) => p.system_type === "liked");

  const toggleLike = async () => {
    if (!likedPl) return;
    if (video.is_liked) await api.removeFromPlaylist(likedPl.id, video.id);
    else await api.addToPlaylist(likedPl.id, video.id);
    refetch();
  };

  const toggleWatchLater = async () => {
    if (!watchLaterPl) return;
    if (video.in_watch_later) await api.removeFromPlaylist(watchLaterPl.id, video.id);
    else await api.addToPlaylist(watchLaterPl.id, video.id);
    refetch();
  };

  const saveMetadata = async () => {
    const tagsArr = editTags
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    await api.patchMedia(video.id, {
      custom_title: editTitle.trim() || null,
      custom_description: editDesc,
      tags: tagsArr,
    });
    setEditing(false);
    refetch();
    qc.invalidateQueries({ queryKey: ["youtube-feed"] });
  };

  const nextVideo = upNextData?.videos[0];
  const initialSec = tParam !== undefined ? tParam : video.completed ? 0 : (video.position_ms || 0) / 1000;

  return (
    <div className={`mx-auto max-w-[1650px] p-4 lg:p-6 ${theatre ? "space-y-6" : "grid grid-cols-1 gap-6 lg:grid-cols-3"}`}>
      {/* Primary Player + Details */}
      <div className={theatre ? "w-full" : "lg:col-span-2"}>
        <VideoPlayer
          mediaId={video.id}
          streamUrl={video.stream_url}
          posterUrl={video.thumb_url}
          spriteWebpUrl={video.sprite_webp_url}
          spriteReady={video.sprite_ready}
          initialTimeSec={initialSec}
          theatre={theatre}
          onToggleTheatre={() => setTheatre((v) => !v)}
          seekToSec={seekToSec}
          onProgress={(posMs, done) => api.saveWatchProgress(video.id, posMs, done)}
          onEnded={() => {
            if (autoplay && nextVideo) {
              navigate(`/youtube/watch?v=${nextVideo.id}${listId ? `&list=${listId}` : ""}`);
            }
          }}
        />

        {/* Title & Action Bar */}
        <div className="mt-4">
          {editing ? (
            <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900 p-4">
              <input
                value={editTitle}
                onChange={(e) => setEditTitle(e.target.value)}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-base font-semibold"
              />
              <textarea
                rows={4}
                value={editDesc}
                onChange={(e) => setEditDesc(e.target.value)}
                placeholder="Description (supports MM:SS timestamps)..."
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm"
              />
              <input
                value={editTags}
                onChange={(e) => setEditTags(e.target.value)}
                placeholder="Comma-separated tags (e.g. trek, mountains, 2023)"
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs"
              />
              <div className="flex gap-2">
                <button
                  onClick={saveMetadata}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-blue-500"
                >
                  <Save className="h-3.5 w-3.5" /> Save Changes
                </button>
                <button
                  onClick={() => setEditing(false)}
                  className="rounded-lg bg-zinc-800 px-3.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-700"
                >
                  Cancel
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h1 className="text-xl font-semibold text-white">{video.title}</h1>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-zinc-400">
                  <span>{formatDate(video.taken_at)}</span>
                  {video.location_city && (
                    <span className="inline-flex items-center gap-1">
                      · <MapPin className="h-3 w-3" /> {video.location_city}, {video.location_country}
                    </span>
                  )}
                  {video.width && video.height && (
                    <span>
                      · {video.width}×{video.height} ({video.video_codec || "video"})
                    </span>
                  )}
                  {video.file_size && <span>· {formatBytes(video.file_size)}</span>}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={toggleLike}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-2 text-xs font-medium ${
                    video.is_liked ? "bg-blue-600 text-white" : "bg-zinc-800 text-zinc-200 hover:bg-zinc-700"
                  }`}
                >
                  <ThumbsUp className="h-4 w-4" /> Like
                </button>

                <button
                  onClick={toggleWatchLater}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-2 text-xs font-medium ${
                    video.in_watch_later ? "bg-emerald-600 text-white" : "bg-zinc-800 text-zinc-200 hover:bg-zinc-700"
                  }`}
                >
                  {video.in_watch_later ? <Check className="h-4 w-4" /> : <Clock className="h-4 w-4" />}
                  Watch Later
                </button>

                <div className="relative">
                  <button
                    onClick={() => setPlMenuOpen((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-full bg-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-700"
                  >
                    <ListPlus className="h-4 w-4" /> Save
                  </button>
                  {plMenuOpen && (
                    <div className="absolute right-0 top-11 z-20 w-52 rounded-xl border border-zinc-800 bg-zinc-900 p-2 text-xs shadow-2xl">
                      {playlistsData?.playlists.map((p) => {
                        const inList = video.playlist_ids?.includes(p.id);
                        return (
                          <button
                            key={p.id}
                            onClick={async () => {
                              if (inList) await api.removeFromPlaylist(p.id, video.id);
                              else await api.addToPlaylist(p.id, video.id);
                              refetch();
                            }}
                            className="flex w-full items-center justify-between rounded-lg px-2.5 py-2 text-left hover:bg-zinc-800"
                          >
                            <span>{p.title}</span>
                            {inList && <Check className="h-3.5 w-3.5 text-emerald-400" />}
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>

                <button
                  onClick={() => setEditing(true)}
                  className="inline-flex items-center gap-1.5 rounded-full bg-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-700"
                >
                  <Edit3 className="h-4 w-4" /> Edit
                </button>

                <button
                  onClick={() => navigate(`/photos?year=${video.taken_year}&media_type=video`)}
                  className="inline-flex items-center gap-1.5 rounded-full bg-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-700"
                >
                  <Image className="h-4 w-4" /> Photos
                </button>
              </div>
            </div>
          )}

          {/* Description Box */}
          <div className="mt-4 rounded-xl bg-zinc-900/90 p-4 text-sm text-zinc-200">
            <div className="whitespace-pre-wrap leading-relaxed">
              {video.description ? (
                parseChaptersInText(video.description, (s) => setSeekToSec(s))
              ) : (
                <span className="text-zinc-500">
                  Original file: {video.orig_filename}. Click Edit to add a custom title, description, or MM:SS chapter markers.
                </span>
              )}
            </div>

            {/* People & Tags */}
            {(video.people?.length || video.tags?.length || video.albums?.length) ? (
              <div className="mt-4 flex flex-wrap gap-2 border-t border-zinc-800 pt-3 text-xs">
                {video.people?.map((p) => (
                  <button
                    key={p.id}
                    onClick={() => navigate(`/photos?person_id=${p.id}`)}
                    className="inline-flex items-center gap-1.5 rounded-full bg-zinc-800 py-0.5 pl-0.5 pr-2.5 hover:bg-zinc-700"
                  >
                    {p.cover_url && <img src={p.cover_url} alt="" className="h-5 w-5 rounded-full object-cover" />}
                    {p.name}
                  </button>
                ))}
                {video.albums?.map((a) => (
                  <button
                    key={a.id}
                    onClick={() => navigate(`/photos/albums/${a.id}`)}
                    className="rounded-full border border-zinc-700 px-2.5 py-0.5 text-zinc-300 hover:border-blue-500"
                  >
                    Album: {a.title}
                  </button>
                ))}
                {video.tags?.map((t) => (
                  <span key={t} className="rounded-full bg-blue-950/60 px-2.5 py-0.5 text-blue-300">
                    #{t}
                  </span>
                ))}
              </div>
            ) : null}
          </div>
        </div>
      </div>

      {/* Right Column: Up Next Queue */}
      <aside className={theatre ? "mx-auto max-w-4xl" : ""}>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-zinc-200">Up Next</h2>
          <label className="flex cursor-pointer items-center gap-2 text-xs text-zinc-400">
            <span>Autoplay</span>
            <input
              type="checkbox"
              checked={autoplay}
              onChange={(e) => setAutoplay(e.target.checked)}
              className="accent-red-600"
            />
          </label>
        </div>
        <div className="space-y-3">
          {upNextData?.videos.map((v) => (
            <VideoCard key={v.id} video={v} playlistId={listId} compact />
          ))}
        </div>
      </aside>
    </div>
  );
};

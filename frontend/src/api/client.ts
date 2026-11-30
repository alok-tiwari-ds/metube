/** Typed REST API client for MeTube (100% same-origin offline requests). */

export interface MediaItem {
  id: number;
  media_type: "photo" | "video";
  mime_type: string;
  orig_filename: string;
  title: string;
  custom_title: string | null;
  description: string;
  orig_description: string;
  custom_description: string | null;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  fps: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  browser_playable: boolean;
  is_motion_companion: boolean;
  motion_video_id: number | null;
  motion_stream_url?: string;
  taken_at: number;
  taken_year: number;
  taken_month: number;
  taken_day: number;
  camera_make: string | null;
  camera_model: string | null;
  lat: number | null;
  lng: number | null;
  location_city: string | null;
  location_region: string | null;
  location_country: string | null;
  is_favorite: boolean;
  is_hidden: boolean;
  is_archived: boolean;
  in_trash: boolean;
  is_locked: boolean;
  thumb_ready: boolean;
  sprite_ready: boolean;
  thumb_url: string;
  preview_url: string;
  stream_url: string;
  albums?: { id: number; title: string; source: string }[];
  tags?: string[];
  faces?: FaceHit[];
  rel_path?: string;
  file_size?: number;
  match_score?: number | null;
  best_frame_ms?: number;
}

export interface VideoCard extends MediaItem {
  album: { id: number; title: string } | null;
  position_ms: number;
  completed: boolean;
  watch_count: number;
  last_watched_at: number | null;
  in_watch_later: boolean;
  is_liked: boolean;
  sprite_webp_url: string;
  sprite_json_url: string;
  people?: { id: number; name: string; cover_url: string | null }[];
  playlist_ids?: number[];
  bitrate?: number | null;
}

export interface FaceHit {
  face_id: number;
  person_id: number | null;
  person_name: string | null;
  bbox_x: number;
  bbox_y: number;
  bbox_w: number;
  bbox_h: number;
  crop_url: string;
}

export interface PersonItem {
  id: number;
  name: string | null;
  display_name: string;
  is_hidden: boolean;
  media_count: number;
  face_count: number;
  cover_face_id: number | null;
  cover_url: string | null;
}

export interface AlbumItem {
  id: number;
  title: string;
  description: string;
  source: "takeout" | "custom";
  item_count: number;
  cover_media_id: number | null;
  cover_url: string | null;
  latest_taken_at?: number | null;
}

export interface PlaylistItem {
  id: number;
  title: string;
  description: string;
  system_type: string | null;
  item_count: number;
  cover_url: string | null;
}

export interface SpriteMeta {
  media_id: number;
  cols: number;
  rows: number;
  frame_w: number;
  frame_h: number;
  count: number;
  duration_ms: number;
  timestamps_ms: number[];
}

export interface SystemStatus {
  drive: {
    status: "connected" | "disconnected" | "unconfigured";
    connected: boolean;
    disconnected_manually: boolean;
    takeout_path: string | null;
    data_dir: string | null;
    drive_mount: string | null;
    free_bytes: number;
    total_bytes: number;
    models: { clip: boolean; faces: boolean; geonames: boolean; all_ready: boolean };
  };
  config: {
    takeout_path: string | null;
    data_dir: string | null;
    min_youtube_duration_sec: number;
    hide_motion_photos_in_youtube: boolean;
    transcode_cache_max_gb: number;
    ai_threads: number;
    face_model: string;
  };
  indexer: {
    running: boolean;
    paused: boolean;
    stage: string;
    processed: number;
    total: number;
    current_item: string;
    errors: number;
    last_error: string | null;
    items_per_sec: number;
  };
  counts: {
    total_media: number;
    photos: number;
    videos: number;
    youtube_videos: number;
    albums: number;
    people: number;
    thumbs_ready: number;
    sprites_ready: number;
    clip_indexed: number;
    faces_indexed: number;
  };
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(text || `HTTP ${res.status}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  getStatus: () => req<SystemStatus>("/api/system/status"),
  discoverDrives: () => req<{ candidates: any[] }>("/api/system/drive/discover"),
  updateConfig: (body: Record<string, unknown>) =>
    req("/api/system/config", { method: "POST", body: JSON.stringify(body) }),
  reconnectDrive: () => req("/api/system/drive/reconnect", { method: "POST" }),
  safeDisconnect: () => req("/api/system/drive/safe-disconnect", { method: "POST" }),
  startIndex: (stage: string, limit?: number) =>
    req("/api/system/index/start", { method: "POST", body: JSON.stringify({ stage, limit }) }),
  pauseIndex: () => req("/api/system/index/pause", { method: "POST" }),
  resumeIndex: () => req("/api/system/index/resume", { method: "POST" }),
  stopIndex: () => req("/api/system/index/stop", { method: "POST" }),

  // Photos
  getTimelineBuckets: (params?: { view?: string; media_type?: string; favorite?: boolean }) => {
    const sp = new URLSearchParams();
    if (params?.view) sp.set("view", params.view);
    if (params?.media_type) sp.set("media_type", params.media_type);
    if (params?.favorite) sp.set("favorite", "true");
    return req<{ total: number; buckets: { year: number; month: number; count: number; start_offset: number }[] }>(
      `/api/photos/timeline/buckets?${sp}`
    );
  },
  getPhotoItems: (params: Record<string, string | number | boolean | undefined>) => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== "") sp.set(k, String(v));
    }
    return req<{ total: number; offset: number; limit: number; items: MediaItem[] }>(`/api/photos/items?${sp}`);
  },
  getPhotoDetail: (id: number) => req<{ item: MediaItem }>(`/api/photos/items/${id}`),
  getMemories: () =>
    req<{ memories: { year: number; years_ago: number; items: MediaItem[] }[] }>("/api/photos/memories"),
  getAlbums: () => req<{ albums: AlbumItem[] }>("/api/photos/albums"),
  getAlbumDetail: (id: number) =>
    req<{ album: AlbumItem; items: MediaItem[] }>(`/api/photos/albums/${id}`),
  createAlbum: (title: string, description = "", media_ids: number[] = []) =>
    req<{ album: AlbumItem; items: MediaItem[] }>("/api/photos/albums", {
      method: "POST",
      body: JSON.stringify({ title, description, media_ids }),
    }),
  addToAlbum: (albumId: number, media_ids: number[]) =>
    req(`/api/photos/albums/${albumId}/items`, { method: "POST", body: JSON.stringify({ media_ids }) }),
  getExplorePlaces: () =>
    req<{ places: { city: string; country: string; count: number; cover_url: string }[] }>("/api/photos/explore/places"),
  getExploreYears: () =>
    req<{ years: { year: number; count: number; video_count: number; cover_url: string }[] }>(
      "/api/photos/explore/years"
    ),

  // Media edits
  patchMedia: (id: number, body: Record<string, unknown>) =>
    req<{ item: MediaItem }>(`/api/media/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  getSpriteMeta: (id: number) => req<SpriteMeta>(`/api/media/${id}/sprite.json`),

  // YouTube
  getYoutubeFeed: (params: Record<string, string | number | undefined>) => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== "") sp.set(k, String(v));
    }
    return req<{
      total: number;
      videos: VideoCard[];
      chips: { years: number[]; albums: { id: number; title: string; count: number }[] };
    }>(`/api/youtube/feed?${sp}`);
  },
  getYoutubeVideo: (id: number) => req<{ video: VideoCard }>(`/api/youtube/videos/${id}`),
  getUpNext: (id: number, playlistId?: number, albumId?: number) => {
    const sp = new URLSearchParams();
    if (playlistId) sp.set("playlist_id", String(playlistId));
    if (albumId) sp.set("album_id", String(albumId));
    return req<{ videos: VideoCard[] }>(`/api/youtube/videos/${id}/up-next?${sp}`);
  },
  saveWatchProgress: (id: number, position_ms: number, completed: boolean) =>
    req(`/api/youtube/videos/${id}/progress`, {
      method: "POST",
      body: JSON.stringify({ position_ms, completed }),
    }),
  getHistory: () => req<{ videos: VideoCard[] }>("/api/youtube/history"),
  deleteHistoryItem: (id: number) => req(`/api/youtube/history/${id}`, { method: "DELETE" }),
  clearHistory: () => req("/api/youtube/history", { method: "DELETE" }),
  getPlaylists: () =>
    req<{
      playlists: PlaylistItem[];
      album_playlists: { album_id: number; title: string; description: string; item_count: number; cover_url: string | null }[];
    }>("/api/youtube/playlists"),
  getPlaylistDetail: (id: number) =>
    req<{ playlist: PlaylistItem; videos: VideoCard[] }>(`/api/youtube/playlists/${id}`),
  createPlaylist: (title: string, description = "", media_ids: number[] = []) =>
    req<{ playlist: PlaylistItem; videos: VideoCard[] }>("/api/youtube/playlists", {
      method: "POST",
      body: JSON.stringify({ title, description, media_ids }),
    }),
  deletePlaylist: (id: number) => req(`/api/youtube/playlists/${id}`, { method: "DELETE" }),
  addToPlaylist: (playlistId: number, mediaId: number) =>
    req(`/api/youtube/playlists/${playlistId}/items`, {
      method: "POST",
      body: JSON.stringify({ media_id: mediaId }),
    }),
  removeFromPlaylist: (playlistId: number, mediaId: number) =>
    req(`/api/youtube/playlists/${playlistId}/items/${mediaId}`, { method: "DELETE" }),

  // Search & People
  search: (params: Record<string, string | number | undefined>) => {
    const sp = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) {
      if (v !== undefined && v !== "") sp.set(k, String(v));
    }
    return req<{ query: string; mode: string; semantic_active: boolean; items: any[] }>(`/api/search?${sp}`);
  },
  getPeople: (includeHidden = false) =>
    req<{ people: PersonItem[] }>(`/api/people?include_hidden=${includeHidden}`),
  getPersonDetail: (id: number) =>
    req<{ person: PersonItem; faces: { face_id: number; media_id: number; frame_ms: number; crop_url: string }[] }>(
      `/api/people/${id}`
    ),
  patchPerson: (id: number, body: { name?: string | null; is_hidden?: boolean; cover_face_id?: number }) =>
    req(`/api/people/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  mergePeople: (source_ids: number[], target_id: int_or_num) =>
    req("/api/people/merge", { method: "POST", body: JSON.stringify({ source_ids, target_id }) }),
  removeFaces: (personId: number, face_ids: number[], split_into_new_person = true) =>
    req(`/api/people/${personId}/remove-faces`, {
      method: "POST",
      body: JSON.stringify({ face_ids, split_into_new_person }),
    }),
  reclusterPeople: () => req("/api/people/recluster", { method: "POST" }),
};

type int_or_num = number;

export function formatDuration(ms: number | null | undefined): string {
  if (!ms || ms <= 0) return "0:00";
  const totalSec = Math.floor(ms / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function formatBytes(bytes: number): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let i = 0;
  while (val >= 1024 && i < units.length - 1) {
    val /= 1024;
    i++;
  }
  return `${val.toFixed(i >= 2 ? 1 : 0)} ${units[i]}`;
}

export function formatDate(unixSec: number): string {
  return new Date(unixSec * 1000).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

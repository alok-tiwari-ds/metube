import React from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api/client";
import { DriveDisconnectedScreen } from "./components/shared/DriveDisconnectedScreen";
import { PhotosLayout } from "./photos/PhotosLayout";
import { TimelinePage } from "./photos/TimelinePage";
import { AlbumsPage } from "./photos/AlbumsPage";
import { AlbumDetailPage } from "./photos/AlbumDetailPage";
import { ExplorePage } from "./photos/ExplorePage";
import { PhotosSearchPage } from "./photos/PhotosSearchPage";
import { YouTubeLayout } from "./youtube/YouTubeLayout";
import { YouTubeHomePage } from "./youtube/YouTubeHomePage";
import { WatchPage } from "./youtube/WatchPage";
import { PlaylistsPage } from "./youtube/PlaylistsPage";
import { PlaylistDetailPage } from "./youtube/PlaylistDetailPage";
import { HistoryPage } from "./youtube/HistoryPage";
import { YouTubeSearchPage } from "./youtube/YouTubeSearchPage";
import { SettingsPage } from "./settings/SettingsPage";

export function App() {
  const { data: status, refetch } = useQuery({
    queryKey: ["system-status"],
    queryFn: () => api.getStatus(),
    refetchInterval: (query) => {
      const d = query.state.data;
      if (!d) return 3000;
      if (!d.drive.connected) return 3000;
      if (d.indexer.running) return 1500;
      return 15000;
    },
  });

  if (!status) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 text-sm text-zinc-400">
        Connecting to local MeTube server...
      </div>
    );
  }

  if (!status.drive.connected) {
    return <DriveDisconnectedScreen status={status} onChanged={() => refetch()} />;
  }

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Navigate to="/photos" replace />} />

        {/* Local Google Photos */}
        <Route path="/photos" element={<PhotosLayout status={status} onRefresh={() => refetch()} />}>
          <Route index element={<TimelinePage view="timeline" title="Photos" />} />
          <Route path="favorites" element={<TimelinePage view="favorites" title="Favorites" />} />
          <Route path="archive" element={<TimelinePage view="archive" title="Archive" />} />
          <Route path="trash" element={<TimelinePage view="trash" title="Trash" />} />
          <Route path="locked" element={<TimelinePage view="locked" title="Locked Folder" />} />
          <Route path="albums" element={<AlbumsPage />} />
          <Route path="albums/:id" element={<AlbumDetailPage />} />
          <Route path="explore" element={<ExplorePage />} />
          <Route path="search" element={<PhotosSearchPage />} />
        </Route>

        {/* Local YouTube (Strictly Zero Shorts) */}
        <Route path="/youtube" element={<YouTubeLayout status={status} onRefresh={() => refetch()} />}>
          <Route index element={<YouTubeHomePage />} />
          <Route path="watch" element={<WatchPage />} />
          <Route path="playlists" element={<PlaylistsPage />} />
          <Route path="playlists/:id" element={<PlaylistDetailPage />} />
          <Route path="history" element={<HistoryPage />} />
          <Route path="search" element={<YouTubeSearchPage />} />
        </Route>

        {/* Settings & People Manager */}
        <Route path="/settings" element={<SettingsPage status={status} onRefresh={() => refetch()} />} />

        <Route path="*" element={<Navigate to="/photos" replace />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;

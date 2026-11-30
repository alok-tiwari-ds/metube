import React from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Calendar, MapPin, Users, Video, Heart } from "lucide-react";
import { api } from "../api/client";

export const ExplorePage: React.FC = () => {
  const navigate = useNavigate();
  const { data: peopleData } = useQuery({ queryKey: ["people"], queryFn: () => api.getPeople(false) });
  const { data: placesData } = useQuery({ queryKey: ["explore-places"], queryFn: () => api.getExplorePlaces() });
  const { data: yearsData } = useQuery({ queryKey: ["explore-years"], queryFn: () => api.getExploreYears() });

  return (
    <div className="space-y-10 p-6">
      {/* Quick Categories */}
      <section className="flex flex-wrap gap-3">
        <button
          onClick={() => navigate("/photos?media_type=video")}
          className="inline-flex items-center gap-2 rounded-xl border border-zinc-800 bg-zinc-900 px-4 py-2.5 text-sm hover:border-blue-500"
        >
          <Video className="h-4 w-4 text-blue-400" /> All Videos
        </button>
        <button
          onClick={() => navigate("/photos/favorites")}
          className="inline-flex items-center gap-2 rounded-xl border border-zinc-800 bg-zinc-900 px-4 py-2.5 text-sm hover:border-rose-500"
        >
          <Heart className="h-4 w-4 text-rose-400" /> Favorites
        </button>
      </section>

      {/* People */}
      <section>
        <div className="mb-3 flex items-center justify-between">
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <Users className="h-5 w-5 text-blue-400" /> People
          </h2>
          <button onClick={() => navigate("/settings")} className="text-xs text-blue-400 hover:underline">
            Manage &amp; Merge People
          </button>
        </div>
        {peopleData?.people.length ? (
          <div className="flex flex-wrap gap-4">
            {peopleData.people.map((p) => (
              <button
                key={p.id}
                onClick={() => navigate(`/photos?person_id=${p.id}`)}
                className="group flex w-24 flex-col items-center text-center"
              >
                <div className="h-20 w-20 overflow-hidden rounded-full border-2 border-zinc-800 bg-zinc-900 transition group-hover:border-blue-500">
                  {p.cover_url ? (
                    <img src={p.cover_url} alt={p.display_name} className="h-full w-full object-cover" />
                  ) : null}
                </div>
                <span className="mt-1.5 w-full truncate text-xs font-medium text-zinc-200">{p.display_name}</span>
                <span className="text-[11px] text-zinc-500">{p.media_count}</span>
              </button>
            ))}
          </div>
        ) : (
          <p className="text-xs text-zinc-500">No people indexed yet. Run Stage 3 AI indexing in Settings.</p>
        )}
      </section>

      {/* Places */}
      <section>
        <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold">
          <MapPin className="h-5 w-5 text-emerald-400" /> Places
        </h2>
        {placesData?.places.length ? (
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-6">
            {placesData.places.map((pl) => (
              <button
                key={`${pl.city}-${pl.country}`}
                onClick={() => navigate(`/photos?city=${encodeURIComponent(pl.city)}`)}
                className="group relative aspect-[4/3] overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900 text-left"
              >
                <img src={pl.cover_url} alt={pl.city} className="h-full w-full object-cover transition group-hover:scale-105" />
                <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/20 to-transparent" />
                <div className="absolute bottom-2.5 left-3 right-3">
                  <div className="truncate text-sm font-semibold text-white">{pl.city}</div>
                  <div className="truncate text-[11px] text-zinc-300">
                    {pl.country} · {pl.count}
                  </div>
                </div>
              </button>
            ))}
          </div>
        ) : (
          <p className="text-xs text-zinc-500">No reverse-geocoded locations yet (ensure GeoNames models are downloaded).</p>
        )}
      </section>

      {/* Years */}
      <section>
        <h2 className="mb-3 flex items-center gap-2 text-lg font-semibold">
          <Calendar className="h-5 w-5 text-amber-400" /> Years
        </h2>
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-6">
          {yearsData?.years.map((y) => (
            <button
              key={y.year}
              onClick={() => navigate(`/photos?year=${y.year}`)}
              className="group relative aspect-square overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900 text-left"
            >
              <img src={y.cover_url} alt={String(y.year)} className="h-full w-full object-cover transition group-hover:scale-105" />
              <div className="absolute inset-0 bg-gradient-to-t from-black/85 via-black/15 to-transparent" />
              <div className="absolute bottom-2.5 left-3">
                <div className="text-lg font-bold text-white">{y.year}</div>
                <div className="text-[11px] text-zinc-300">{y.count.toLocaleString()} items</div>
              </div>
            </button>
          ))}
        </div>
      </section>
    </div>
  );
};

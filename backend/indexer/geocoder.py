"""Offline reverse geocoder using GeoNames cities15000 + scipy cKDTree."""
from __future__ import annotations

import math
import threading
from pathlib import Path
from typing import Any

import numpy as np
from scipy.spatial import cKDTree

MAX_MATCH_DISTANCE_KM = 60.0
EARTH_RADIUS_KM = 6371.0


def _latlng_to_xyz(lat: float, lng: float) -> tuple[float, float, float]:
    la = math.radians(lat)
    lo = math.radians(lng)
    cos_la = math.cos(la)
    return (cos_la * math.cos(lo), cos_la * math.sin(lo), math.sin(la))


class OfflineGeocoder:
    """Reverse-geocodes (lat, lng) to (city, region, country) 100% offline."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._loaded_dir: Path | None = None
        self._tree: cKDTree | None = None
        self._records: list[tuple[str, str, str]] = []

    def _load(self, data_dir: Path) -> None:
        geo_dir = data_dir / "models" / "geonames"
        cities_file = geo_dir / "cities15000.txt"
        country_file = geo_dir / "countryInfo.txt"

        if not cities_file.exists():
            self._tree = None
            self._records = []
            self._loaded_dir = data_dir
            return

        countries: dict[str, str] = {}
        if country_file.exists():
            with open(country_file, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line or line.startswith("#"):
                        continue
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) >= 5:
                        countries[parts[0]] = parts[4]

        pts: list[tuple[float, float, float]] = []
        recs: list[tuple[str, str, str]] = []
        with open(cities_file, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\n").split("\t")
                if len(parts) < 11:
                    continue
                try:
                    name = parts[1]
                    lat = float(parts[4])
                    lng = float(parts[5])
                    cc = parts[8]
                    admin1 = parts[10]
                    country_name = countries.get(cc, cc)
                    pts.append(_latlng_to_xyz(lat, lng))
                    recs.append((name, admin1, country_name))
                except (ValueError, IndexError):
                    continue

        if pts:
            self._tree = cKDTree(np.array(pts, dtype=np.float64))
            self._records = recs
        else:
            self._tree = None
            self._records = []
        self._loaded_dir = data_dir

    def lookup(self, data_dir: Path | None, lat: float | None, lng: float | None) -> tuple[str | None, str | None, str | None]:
        if data_dir is None or lat is None or lng is None:
            return None, None, None
        if abs(lat) < 1e-6 and abs(lng) < 1e-6:
            return None, None, None

        with self._lock:
            if self._loaded_dir != data_dir:
                self._load(data_dir)
            tree = self._tree
            records = self._records

        if tree is None or not records:
            return None, None, None

        xyz = _latlng_to_xyz(lat, lng)
        dist_chord, idx = tree.query(xyz)
        # Convert chord distance on unit sphere to approx great-circle km
        approx_km = 2.0 * EARTH_RADIUS_KM * math.asin(min(1.0, float(dist_chord) / 2.0))
        if approx_km > MAX_MATCH_DISTANCE_KM:
            return None, None, None
        city, region, country = records[int(idx)]
        return city, region or None, country or None


_geocoder = OfflineGeocoder()


def get_geocoder() -> OfflineGeocoder:
    return _geocoder

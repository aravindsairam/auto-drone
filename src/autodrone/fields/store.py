"""Field-boundary storage: user-drawn fields (SQLite) + public data (GeoParquet).

Lookup answers "which field polygon contains this point?" from two layers,
checked in order:

  1. **User fields** -- SQLite (WAL). Drawn fields and *edited copies* of
     public fields live here. Edits never mutate the public data; the user
     copy shadows it on later lookups.
  2. **Public data** -- fiboa/FTW GeoParquet file(s) in a local directory
     (see ``scripts/fetch_fields.py``), queried point-in-polygon via a
     shapely STRtree built lazily on first lookup. No network at plan time.

When a point falls inside several candidates the smallest area wins (the most
specific parcel). Pure stdlib except the optional parquet path (pyarrow +
shapely, the ``fields`` extra).
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from autodrone.geo import global_to_local, ring_area_m2

# Public-data fields get this id prefix so they can never collide with (or be
# mistaken for) SQLite user-field ids.
PUBLIC_ID_PREFIX = "pub:"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS fields (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    source   TEXT NOT NULL,           -- 'user' | 'ftw-edited'
    polygon  TEXT NOT NULL,           -- JSON [[lat, lon], ...]
    created  REAL NOT NULL,
    modified REAL NOT NULL
);
"""


@dataclass(frozen=True)
class Field:
    id: str
    name: str
    polygon: list[list[float]]  # [[lat, lon], ...] open ring
    source: str                 # 'user' | 'ftw-edited' | 'ftw'
    area_ha: float

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "polygon": self.polygon,
                "source": self.source, "area_ha": round(self.area_ha, 3)}


def ring_area_ha(ring: list[list[float]]) -> float:
    """Area of a [[lat, lon], ...] ring in hectares (local ENU shoelace)."""
    if len(ring) < 3:
        return 0.0
    lat0 = sum(p[0] for p in ring) / len(ring)
    lon0 = sum(p[1] for p in ring) / len(ring)
    ne = [global_to_local(lat0, lon0, p[0], p[1]) for p in ring]
    return ring_area_m2(ne) / 10_000.0


def _point_in_ring(lat: float, lon: float, ring: list[list[float]]) -> bool:
    """Ray-cast point-in-polygon on a [[lat, lon], ...] ring (pure stdlib)."""
    inside = False
    n = len(ring)
    for i in range(n):
        y1, x1 = ring[i][0], ring[i][1]
        y2, x2 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y1 > lat) != (y2 > lat):
            x_cross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x_cross:
                inside = not inside
    return inside


class FieldStore:
    """One instance per app. SQLite connections are opened per call (cheap,
    thread-safe); the parquet spatial index is built once under a lock."""

    def __init__(self, db_path: str | Path, parquet_dir: str | Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.parquet_dir = Path(parquet_dir) if parquet_dir else None
        self.public_data_error: str | None = None
        self._index = None            # (STRtree, list[shapely geom], list[meta])
        self._index_lock = threading.Lock()
        with self._db() as db:
            db.executescript(_SCHEMA)

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path)
        db.execute("PRAGMA journal_mode=WAL")
        return db

    # -- user fields ---------------------------------------------------------

    def save(self, name: str, polygon: list[list[float]], source: str = "user") -> Field:
        field = Field(id=uuid.uuid4().hex[:12], name=name, polygon=polygon,
                      source=source, area_ha=ring_area_ha(polygon))
        now = time.time()
        with self._db() as db:
            db.execute("INSERT INTO fields VALUES (?,?,?,?,?,?)",
                       (field.id, name, source, json.dumps(polygon), now, now))
        return field

    def update(self, field_id: str, *, name: str | None = None,
               polygon: list[list[float]] | None = None) -> Field:
        """Update a user field in place. Updating a public (``pub:``) field
        creates a shadowing user copy instead and returns it (new id)."""
        with self._db() as db:
            row = db.execute("SELECT name, source, polygon FROM fields WHERE id=?",
                             (field_id,)).fetchone()
            if row is None:
                if not field_id.startswith(PUBLIC_ID_PREFIX):
                    raise KeyError(field_id)
                if polygon is None:
                    raise ValueError("editing a public field requires a polygon")
                return self.save(name or field_id, polygon, source="ftw-edited")
            new_name = name if name is not None else row[0]
            new_poly = polygon if polygon is not None else json.loads(row[2])
            db.execute("UPDATE fields SET name=?, polygon=?, modified=? WHERE id=?",
                       (new_name, json.dumps(new_poly), time.time(), field_id))
        return Field(id=field_id, name=new_name, polygon=new_poly,
                     source=row[1], area_ha=ring_area_ha(new_poly))

    def list(self) -> list[Field]:
        with self._db() as db:
            rows = db.execute(
                "SELECT id, name, source, polygon FROM fields ORDER BY modified DESC"
            ).fetchall()
        return [Field(id=r[0], name=r[1], source=r[2], polygon=json.loads(r[3]),
                      area_ha=ring_area_ha(json.loads(r[3]))) for r in rows]

    def get(self, field_id: str) -> Field | None:
        with self._db() as db:
            r = db.execute("SELECT id, name, source, polygon FROM fields WHERE id=?",
                           (field_id,)).fetchone()
        if r is None:
            return None
        poly = json.loads(r[3])
        return Field(id=r[0], name=r[1], source=r[2], polygon=poly,
                     area_ha=ring_area_ha(poly))

    # -- lookup ---------------------------------------------------------------

    def lookup(self, lat: float, lon: float) -> Field | None:
        """Smallest field containing the point; user fields shadow public data."""
        hits = [f for f in self.list() if _point_in_ring(lat, lon, f.polygon)]
        if hits:
            return min(hits, key=lambda f: f.area_ha)
        return self._lookup_public(lat, lon)

    # -- public parquet data ---------------------------------------------------

    def _lookup_public(self, lat: float, lon: float) -> Field | None:
        index = self._ensure_index()
        if index is None:
            return None
        from shapely.geometry import Point
        tree, geoms, metas = index
        point = Point(lon, lat)  # geometry coords are (x=lon, y=lat)
        best: tuple[float, int] | None = None
        for idx in tree.query(point, predicate="within"):
            area = metas[idx][1]
            if best is None or area < best[0]:
                best = (area, idx)
        if best is None:
            return None
        _, idx = best
        geom = geoms[idx]
        fid, area_ha = metas[idx]
        ring = [[y, x] for x, y in geom.exterior.coords[:-1]]
        return Field(id=f"{PUBLIC_ID_PREFIX}{fid}", name=str(fid), polygon=ring,
                     source="ftw", area_ha=area_ha)

    def _ensure_index(self):
        """Build the STRtree from every .parquet in parquet_dir (once)."""
        if self._index is not None:
            return self._index
        with self._index_lock:
            if self._index is not None:
                return self._index
            if self.parquet_dir is None or not self.parquet_dir.exists():
                self.public_data_error = (
                    "no field data installed -- run scripts/fetch_fields.py "
                    "(user-drawn fields still work)")
                return None
            files = sorted(self.parquet_dir.glob("*.parquet"))
            if not files:
                self.public_data_error = (
                    f"no .parquet files in {self.parquet_dir} -- run "
                    "scripts/fetch_fields.py")
                return None
            try:
                import pyarrow.parquet as pq
                from shapely import STRtree, from_wkb
            except ImportError:
                self.public_data_error = (
                    "field data lookup needs pyarrow+shapely -- "
                    "pip install -e '.[fields]'")
                return None
            geoms, metas = [], []
            try:
                for path in files:
                    table = pq.read_table(path)
                    self._check_crs(table.schema, path)
                    cols = table.column_names
                    geom_col = "geometry" if "geometry" in cols else None
                    if geom_col is None:
                        raise ValueError(f"{path.name}: no 'geometry' column")
                    ids = table.column("id").to_pylist() if "id" in cols else None
                    areas = table.column("area").to_pylist() if "area" in cols else None
                    for i, wkb in enumerate(table.column(geom_col).to_pylist()):
                        geom = from_wkb(wkb)
                        if geom is None or geom.is_empty:
                            continue
                        if geom.geom_type == "MultiPolygon":
                            geom = max(geom.geoms, key=lambda g: g.area)
                        if geom.geom_type != "Polygon":
                            continue
                        fid = ids[i] if ids else f"{path.stem}-{i}"
                        area = areas[i] if areas and areas[i] is not None else None
                        if area is None:
                            ring = [[y, x] for x, y in geom.exterior.coords[:-1]]
                            area = ring_area_ha(ring)
                        geoms.append(geom)
                        metas.append((fid, float(area)))
            except Exception as e:  # corrupt/foreign file: degrade, don't crash
                self.public_data_error = f"failed to load field data: {e}"
                return None
            self._index = (STRtree(geoms), geoms, metas)
            self.public_data_error = None
            return self._index

    @staticmethod
    def _check_crs(schema, path: Path) -> None:
        """Reject non-WGS84 GeoParquet: fetch_fields.py normalizes to EPSG:4326."""
        meta = schema.metadata or {}
        raw = meta.get(b"geo")
        if not raw:
            return  # no geo metadata: assume 4326 (fetch_fields.py output)
        try:
            geo = json.loads(raw)
            col = geo.get("columns", {}).get(geo.get("primary_column", "geometry"), {})
            crs = col.get("crs")
        except (ValueError, AttributeError):
            return
        if crs is None:
            return  # GeoParquet default is OGC:CRS84 (lon/lat) -- fine
        crs_id = crs.get("id", {}) if isinstance(crs, dict) else {}
        code = str(crs_id.get("code", ""))
        if code and code not in ("4326", "CRS84"):
            raise ValueError(
                f"{path.name} is in EPSG:{code}, not WGS84 -- re-run "
                "scripts/fetch_fields.py, which converts to EPSG:4326")

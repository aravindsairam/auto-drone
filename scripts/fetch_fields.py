#!/usr/bin/env python3
"""Download a fiboa field-boundary GeoParquet and normalize it for autodrone.

Downloads the dataset, reprojects geometries to WGS84 (EPSG:4326) if needed,
and writes a slim parquet (id, area, geometry) into the fields data directory
where FieldStore picks it up.

    ./venv/bin/python scripts/fetch_fields.py                 # de-nrw (default)
    ./venv/bin/python scripts/fetch_fields.py --dataset de-nrw
    ./venv/bin/python scripts/fetch_fields.py --url https://... --name my-region

Needs the 'fields' extra: pip install -e '.[fields]'
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from pathlib import Path

# Known fiboa datasets on Source Cooperative (verified 2026-07).
DATASETS = {
    "de-nrw": {
        "url": "https://data.source.coop/fiboa/de-nrw/LFK-AKTI_EPSG25832.parquet",
        "note": "North Rhine-Westphalia, Germany -- ~400k LPIS parcels, 176 MB",
    },
}

DEFAULT_OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "fields"


def download(url: str, dest: Path) -> None:
    print(f"downloading {url}\n        -> {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    # source.coop's CDN 403s the default Python-urllib user agent.
    req = urllib.request.Request(url, headers={"User-Agent": "autodrone-fetch/0.1"})
    with urllib.request.urlopen(req) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            done += len(chunk)
            if total:
                print(f"\r  {done >> 20} MB / {total >> 20} MB "
                      f"({done * 100 // total}%)", end="", flush=True)
    print()


def source_crs_code(schema) -> str | None:
    """EPSG code string from GeoParquet 'geo' metadata, or None for lon/lat."""
    raw = (schema.metadata or {}).get(b"geo")
    if not raw:
        return None
    geo = json.loads(raw)
    col = geo.get("columns", {}).get(geo.get("primary_column", "geometry"), {})
    crs = col.get("crs")
    if crs is None:
        return None  # GeoParquet default OGC:CRS84 == lon/lat
    code = str((crs.get("id") or {}).get("code", "")) if isinstance(crs, dict) else ""
    return code or None


def normalize(src: Path, dest: Path) -> None:
    """Reproject to EPSG:4326 and write a slim (id, area, geometry) parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    import shapely
    from shapely import from_wkb, to_wkb

    table = pq.read_table(src)
    code = source_crs_code(table.schema)
    cols = table.column_names
    geoms = [from_wkb(w) for w in table.column("geometry").to_pylist()]

    if code and code not in ("4326", "CRS84"):
        import numpy as np
        from pyproj import Transformer
        print(f"reprojecting EPSG:{code} -> EPSG:4326 ({len(geoms)} geometries)...")
        tf = Transformer.from_crs(f"EPSG:{code}", "EPSG:4326", always_xy=True)

        def to_wgs84(g):
            # shapely.transform requires the callback to return an (N, 2) array
            return shapely.transform(
                g, lambda coords: np.column_stack(tf.transform(coords[:, 0], coords[:, 1])))

        geoms = [to_wgs84(g) if g is not None else None for g in geoms]

    ids = (table.column("id").to_pylist() if "id" in cols
           else [f"{src.stem}-{i}" for i in range(len(geoms))])
    areas = table.column("area").to_pylist() if "area" in cols else [None] * len(geoms)

    out = pa.table({
        "id": pa.array([str(i) for i in ids], pa.string()),
        "area": pa.array(areas, pa.float64()),
        "geometry": pa.array([to_wkb(g) if g is not None else None for g in geoms],
                             pa.binary()),
    })
    # Minimal GeoParquet metadata declaring WGS84 so FieldStore's CRS check passes.
    geo_meta = {"version": "1.0.0", "primary_column": "geometry",
                "columns": {"geometry": {"encoding": "WKB",
                                         "geometry_types": ["Polygon", "MultiPolygon"]}}}
    out = out.replace_schema_metadata({b"geo": json.dumps(geo_meta).encode()})
    pq.write_table(out, dest, compression="zstd")
    print(f"wrote {dest} ({dest.stat().st_size // (1 << 20)} MB, {len(geoms)} fields)")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", default="de-nrw", choices=sorted(DATASETS),
                   help="known fiboa dataset (default: de-nrw)")
    p.add_argument("--url", default=None, help="direct parquet URL (overrides --dataset)")
    p.add_argument("--name", default=None, help="output name for --url downloads")
    p.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR,
                   help=f"output directory (default: {DEFAULT_OUT_DIR})")
    args = p.parse_args()

    url = args.url or DATASETS[args.dataset]["url"]
    name = args.name or (args.dataset if not args.url else Path(url).stem)
    raw = args.out_dir / f"{name}.raw.parquet"
    dest = args.out_dir / f"{name}.parquet"

    try:
        if raw.exists():
            print(f"reusing existing download {raw}")
        else:
            download(url, raw)
        normalize(raw, dest)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1  # raw kept for a resumed run
    raw.unlink(missing_ok=True)
    print(f"\ndone. start the dashboard and click a field:\n"
          f"  autodrone --web --fields-data {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

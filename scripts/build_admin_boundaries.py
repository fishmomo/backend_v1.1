"""Build the bundled county lookup from a verified WGS84 county Shapefile.

Build-time dependencies: pyshp and shapely. Source Shapefile is read only.
"""

import argparse
import gzip
import json
from collections import defaultdict
from math import floor
from pathlib import Path

import shapefile
from shapely.geometry import shape


def rounded_coords(value):
    if value and isinstance(value[0], (int, float)):
        return [round(value[0], 5), round(value[1], 5)]
    return [rounded_coords(part) for part in value]


def build(source: Path, target: Path):
    reader = shapefile.Reader(str(source), encoding='utf-8')
    rows = []
    for record in reader.iterShapeRecords():
        fields = record.record.as_dict()
        geometry = shape(record.shape.__geo_interface__)
        if not geometry.is_valid:
            raise ValueError(f'Invalid geometry: {fields}')
        geometry = geometry.simplify(0.0001, preserve_topology=True)
        if geometry.is_empty:
            continue
        polygons = [geometry] if geometry.geom_type == 'Polygon' else list(geometry.geoms)
        rings = [
            [list(polygon.exterior.coords)] + [list(hole.coords) for hole in polygon.interiors]
            for polygon in polygons
        ]
        rows.append([
            fields['区/县'] or fields['市'],
            fields['市'],
            [round(value, 4) for value in geometry.bounds],
            rounded_coords(rings),
        ])
    target.mkdir(parents=True, exist_ok=True)
    tiles = defaultdict(list)
    for row in rows:
        west, south, east, north = row[2]
        for x in range(floor(west / 5), floor(east / 5) + 1):
            for y in range(floor(south / 5), floor(north / 5) + 1):
                tiles[(x, y)].append(row)
    for (x, y), items in tiles.items():
        with gzip.open(target / f'{x}_{y}.json.gz', 'wt', encoding='utf-8', compresslevel=6) as output:
            json.dump(items, output, ensure_ascii=False, separators=(',', ':'))
    print(f'Wrote {len(rows)} county polygons in {len(tiles)} tiles to {target}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='County .shp, confirmed WGS84 longitude/latitude')
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / 'frontend/map_assets/china_counties')
    args = parser.parse_args()
    build(args.source, args.output)

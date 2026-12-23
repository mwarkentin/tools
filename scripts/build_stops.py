#!/usr/bin/env python3
"""Pick out places to stop on a drive from OpenStreetMap extracts.

Road trip weather suggests somewhere with gas, coffee and food near each
break. This keeps every gas station in the extracts, and the cafes, fast food
and restaurants a short walk from one, and writes them as one small JSON file
per degree of latitude and longitude, so the page only fetches the few it
needs. The "Places to stop" workflow runs it once a month; see Places to stop
in site/README.md.

    stops/index.json    {"date": "2026-12-20", "gas": 12573, "tiles": ["44_-77", ...]}
    stops/44_-77.json   [[kinds, name, lat, lon, opening hours], ...]

kinds adds up GAS, COFFEE and FOOD. A tile is named by its south-west corner.

The data is (c) OpenStreetMap contributors, under the ODbL.

Usage: build_stops.py OUT_DIR EXTRACT.osm.pbf...
       build_stops.py OUT_DIR DIR...      puts together what earlier runs made
"""

from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import osmium

GAS, COFFEE, FOOD = 1, 2, 4
WALK = 500  # metres from a gas station for food to count as beside it
AMENITIES = {"fuel": GAS, "cafe": COFFEE, "fast_food": FOOD, "restaurant": FOOD}
COFFEE_CUISINES = {"coffee", "coffee_shop", "donut"}
# Chains that do both, however they're tagged.
BOTH = {"tim hortons", "mcdonald's", "dunkin'", "dunkin' donuts", "starbucks", "a&w", "country style"}
CELL = 0.01  # degrees, wider than WALK north to south


def classify(tags: dict[str, str]) -> int:
    """What a place is good for, or 0 to leave it out."""
    kind = AMENITIES.get(tags.get("amenity", ""), 0)
    if not kind or tags.get("access") in {"private", "no"}:
        return 0
    if kind == GAS:
        return GAS
    if not (tags.get("name") or tags.get("brand")):
        return 0
    if COFFEE_CUISINES & set(tags.get("cuisine", "").split(";")):
        kind |= COFFEE
    if (tags.get("brand") or tags.get("name", "")).lower() in BOTH:
        kind |= COFFEE | FOOD
    return kind


def metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    across = math.cos(math.radians(a[0])) * 111_320
    return math.hypot((a[0] - b[0]) * 110_540, (a[1] - b[1]) * across)


def read(path: str) -> tuple[list[list], str]:
    """The places in an extract, and the day its data is from."""
    places, outlines = [], []
    objects = osmium.osm.NODE | osmium.osm.WAY
    processor = osmium.FileProcessor(path, objects).with_filter(osmium.filter.KeyFilter("amenity"))
    date = processor.header.get("osmosis_replication_timestamp", "")[:10]
    for item in processor:
        tags = dict(item.tags)
        kind = classify(tags)
        if not kind:
            continue
        name = tags.get("name") or tags.get("brand") or tags.get("operator") or ""
        place = [kind, name, 0.0, 0.0, tags.get("opening_hours", "")]
        if item.is_node():
            place[2:4] = item.location.lat, item.location.lon
            places.append(place)
        else:
            outlines.append((place, list({node.ref for node in item.nodes})))

    # A building's outline has only its corners' ids, so look those up in a
    # second pass. That takes far less memory than keeping every node.
    wanted = {ref for _, refs in outlines for ref in refs}
    corners = {}
    if wanted:
        for node in osmium.FileProcessor(path, osmium.osm.NODE).with_filter(osmium.filter.IdFilter(wanted)):
            corners[node.id] = (node.location.lat, node.location.lon)
    for place, refs in outlines:
        found = [corners[ref] for ref in refs if ref in corners]
        if found:
            place[2:4] = (sum(axis) / len(found) for axis in zip(*found))
            places.append(place)
    return places, date


def read_built(folder: Path) -> tuple[list[list], str]:
    """The places an earlier run kept, and the day their data is from."""
    index = json.loads((folder / "index.json").read_text("utf-8"))
    rows = [row for tile in index["tiles"] for row in json.loads((folder / f"{tile}.json").read_text("utf-8"))]
    return [[*row, ""][:5] for row in rows], index["date"]


def beside_gas(places: list[list]) -> list[list]:
    """The gas stations, and what's within a walk of one."""
    cells = defaultdict(list)
    for kind, _, lat, lon, _ in places:
        if kind & GAS:
            cells[math.floor(lat / CELL), math.floor(lon / CELL)].append((lat, lon))

    def near(lat: float, lon: float) -> bool:
        y, x = math.floor(lat / CELL), math.floor(lon / CELL)
        reach = math.ceil(WALK / (111_320 * CELL * math.cos(math.radians(lat))))
        return any(
            metres((lat, lon), gas) <= WALK
            for i in (-1, 0, 1)
            for j in range(-reach, reach + 1)
            for gas in cells.get((y + i, x + j), ())
        )

    return [place for place in places if place[0] & GAS or near(place[2], place[3])]


def write(places: list[list], date: str, out: Path) -> dict[str, int]:
    """One file per tile, and the index. Returns each tile's size in bytes."""
    tiles = defaultdict(set)  # neighbouring extracts repeat what's on their border
    for kind, name, lat, lon, hours in places:
        lat, lon = round(lat, 5), round(lon, 5)
        tiles[f"{math.floor(lat)}_{math.floor(lon)}"].add((kind, name, lat, lon, hours))
    out.mkdir(parents=True, exist_ok=True)
    sizes, gas = {}, 0
    for tile, found in sorted(tiles.items()):
        gas += sum(1 for place in found if place[0] & GAS)
        rows = [list(place) if place[4] else list(place[:4]) for place in sorted(found)]
        text = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        (out / f"{tile}.json").write_text(text, "utf-8")
        sizes[tile] = len(text.encode())
    (out / "index.json").write_text(json.dumps({"date": date, "gas": gas, "tiles": list(sizes)}), "utf-8")
    return sizes


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    out, extracts = Path(sys.argv[1]), sys.argv[2:]
    places, dates = [], []
    for path in extracts:
        found, date = read_built(Path(path)) if Path(path).is_dir() else read(path)
        places += found
        dates.append(date)
    kept = beside_gas(places)
    sizes = write(kept, min(dates), out)
    gas = json.loads((out / "index.json").read_text("utf-8"))["gas"]
    print(f"{gas:,} gas stations and about {len(kept) - gas:,} places beside them, from {min(dates) or 'an unknown date'}")
    print(f"{len(sizes):,} tiles, {sum(sizes.values()) / 1e6:.1f} MB in all, the largest {max(sizes.values()) / 1e3:,.0f} KB ({max(sizes, key=sizes.get)})")


if __name__ == "__main__":
    main()

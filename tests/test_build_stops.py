"""Builds places to stop from a small made-up OpenStreetMap extract."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from build_stops import COFFEE, FOOD, GAS, classify
from common import ROOT

EXTRACT = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6">
  <node id="1" version="1" lat="44.2600" lon="-76.5000"><tag k="amenity" v="fuel"/><tag k="brand" v="Esso"/><tag k="opening_hours" v="24/7"/></node>
  <node id="2" version="1" lat="44.2620" lon="-76.5010"><tag k="amenity" v="fast_food"/><tag k="name" v="Tim Hortons"/></node>
  <node id="3" version="1" lat="44.3000" lon="-76.5000"><tag k="amenity" v="restaurant"/><tag k="name" v="Far from gas"/></node>
  <node id="4" version="1" lat="44.2610" lon="-76.5000"><tag k="amenity" v="bench"/></node>
  <node id="5" version="1" lat="44.2610" lon="-76.5000"><tag k="amenity" v="fuel"/><tag k="access" v="private"/></node>
  <node id="10" version="1" lat="45.0010" lon="-76.0010"/>
  <node id="11" version="1" lat="45.0010" lon="-76.0030"/>
  <node id="12" version="1" lat="45.0030" lon="-76.0030"/>
  <node id="13" version="1" lat="45.0030" lon="-76.0010"/>
  <node id="14" version="1" lat="44.9990" lon="-76.0020"><tag k="amenity" v="cafe"/><tag k="name" v="Café du Coin"/></node>
  <way id="20" version="1"><nd ref="10"/><nd ref="11"/><nd ref="12"/><nd ref="13"/><nd ref="10"/><tag k="amenity" v="fuel"/><tag k="name" v="Petro-Canada"/></way>
</osm>
"""


def test_keeps_gas_and_what_is_beside_it(tmp_path):
    extract = tmp_path / "small.osm"
    extract.write_text(EXTRACT, "utf-8")
    out = tmp_path / "stops"
    # Twice, as neighbouring extracts repeat what's on their border.
    subprocess.run([sys.executable, ROOT / "scripts/build_stops.py", out, extract, extract], check=True, capture_output=True)

    index = json.loads((out / "index.json").read_text("utf-8"))
    assert (index["tiles"], index["gas"]) == (["44_-77", "45_-77"], 2)
    assert json.loads((out / "44_-77.json").read_text("utf-8")) == [
        [GAS, "Esso", 44.26, -76.5, "24/7"],
        [COFFEE, "Café du Coin", 44.999, -76.002],  # its gas is over the tile's edge
        [COFFEE | FOOD, "Tim Hortons", 44.262, -76.501],
    ]
    # A station drawn as a building is at the middle of its corners.
    assert json.loads((out / "45_-77.json").read_text("utf-8")) == [[GAS, "Petro-Canada", 45.002, -76.002]]


def test_puts_regions_together(tmp_path):
    def build(out, *sources):
        subprocess.run([sys.executable, ROOT / "scripts/build_stops.py", tmp_path / out, *sources], check=True, capture_output=True)

    north, south = tmp_path / "north.osm", tmp_path / "south.osm"
    north.write_text(EXTRACT, "utf-8")
    south.write_text(EXTRACT.replace("Esso", "Shell").replace("24/7", "Mo-Su 06:00-22:00"), "utf-8")
    build("north", north)
    build("south", south)
    build("both", tmp_path / "north", tmp_path / "south")
    rows = json.loads((tmp_path / "both/44_-77.json").read_text("utf-8"))
    assert [row[1] for row in rows] == ["Esso", "Shell", "Café du Coin", "Tim Hortons"]  # the rest are the same in both
    assert rows[1][4] == "Mo-Su 06:00-22:00"
    assert json.loads((tmp_path / "both/index.json").read_text("utf-8"))["gas"] == 3


@pytest.mark.parametrize(("tags", "kinds"), [
    ({"amenity": "fuel"}, GAS),
    ({"amenity": "fuel", "access": "private"}, 0),
    ({"amenity": "cafe", "name": "Balzac's"}, COFFEE),
    ({"amenity": "cafe", "name": "Tim Hortons", "brand": "Tim Hortons"}, COFFEE | FOOD),
    ({"amenity": "fast_food", "name": "Robin's", "cuisine": "donut;sandwich"}, COFFEE | FOOD),
    ({"amenity": "restaurant", "name": "Chez Henri"}, FOOD),
    ({"amenity": "restaurant"}, 0),  # nothing to call it
    ({"amenity": "school", "name": "Not a stop"}, 0),
])
def test_what_a_place_is_good_for(tags, kinds):
    assert classify(tags) == kinds

"""OSM `building:part` volumes: 3D massing only, never in counts or floor area.

A cathedral-like fixture: one outer building (height 30) mapped with three parts:
a 60 m tower, a 30 m nave, and a 10 m bridge whose base is raised to 6 m. A second,
plain building has no parts. Zero network.
"""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

import sce.providers  # noqa: F401  (registers providers)
from sce.aoi import AOI
from sce.clip import clip_layers
from sce.massing import drawn_parts, volumes
from sce.providers._buildings import link_parts, part_heights
from sce.registry import REGISTRY
from sce.site import _context, _part
from sce.types import LayerResult


@pytest.fixture
def aoi() -> AOI:
    return AOI.from_point(lon=2.35, lat=48.853, radius_m=500.0, name="test-site")


def _result(aoi: AOI, part_tags: list[dict] | None = None) -> LayerResult:
    cx, cy = aoi.geometry.centroid.x, aoi.geometry.centroid.y
    buildings = gpd.GeoDataFrame(
        {
            "osm_id": ["way/1", "way/2"],
            "building": ["cathedral", "house"],
            "height_m": [30.0, 8.0],
            "height_source": ["height", "height"],
        },
        geometry=[box(cx - 50, cy - 20, cx + 50, cy + 20), box(cx + 200, cy, cx + 210, cy + 10)],
        crs=aoi.crs,
    )
    tags = part_tags or [
        {"height": "60", "min_height": None},  # tower
        {"height": "30", "min_height": None},  # nave
        {"height": "10", "min_height": "6"},  # raised bridge
    ]
    parts = gpd.GeoDataFrame(
        {
            "osm_id": [f"way/{10 + i}" for i in range(len(tags))],
            "height": [t["height"] for t in tags],
            "min_height": [t["min_height"] for t in tags],
        },
        geometry=[
            box(cx - 50, cy - 20, cx - 30, cy + 20),
            box(cx - 30, cy - 20, cx + 30, cy + 20),
            box(cx + 30, cy - 5, cx + 50, cy + 5),
        ][: len(tags)],
        crs=aoi.crs,
    )
    b, p = link_parts(buildings, part_heights(parts))
    return LayerResult("buildings", "osm_buildings", gdf=b, data={"parts": p})


def test_parts_link_to_their_building_and_parse_heights(aoi):
    r = _result(aoi)
    assert r.gdf["has_parts"].tolist() == [True, False]
    p = r.data["parts"]
    assert set(p["parent_id"]) == {"way/1"}
    assert p["height_m"].tolist() == [60.0, 30.0, 10.0]
    assert p["min_height_m"].tolist() == [0.0, 0.0, 6.0]


def test_part_outside_every_building_is_dropped(aoi):
    cx, cy = aoi.geometry.centroid.x, aoi.geometry.centroid.y
    stray = gpd.GeoDataFrame(
        {"osm_id": ["way/99"], "height": ["5"]}, geometry=[box(cx + 400, cy, cx + 410, cy + 5)], crs=aoi.crs
    )
    b, p = link_parts(_result(aoi).gdf.drop(columns="has_parts"), part_heights(stray))
    assert len(p) == 0
    assert not b["has_parts"].any()


def test_building_whose_parts_have_no_height_keeps_its_own_massing(aoi):
    r = _result(aoi, [{"height": None, "min_height": None}])
    assert not r.gdf["has_parts"].any()
    solids, flats = volumes(r)
    assert sorted(v.top_m for v in solids) == [8.0, 30.0]


def test_building_keeps_its_outline_when_measured_parts_cover_little_of_it(aoi):
    # Only the tower (20 x 40 of a 100 x 40 outline, 20 %) is measured: the 30 m outline
    # models more of the building than one tower over a flat footprint would.
    r = _result(aoi, [{"height": "60", "min_height": None}, {"height": None, "min_height": None}])
    assert not r.gdf["has_parts"].any()
    assert sorted(v.top_m for v in volumes(r)[0]) == [8.0, 30.0]


def test_volumes_replace_the_shell_with_its_parts(aoi):
    solids, flats = volumes(_result(aoi))
    spans = sorted((v.bottom_m, v.top_m) for v in solids)
    assert spans == [(0.0, 8.0), (0.0, 30.0), (0.0, 60.0), (6.0, 10.0)]
    assert len(flats) == 1  # the cathedral outline, kept for the plan


def test_parts_do_not_change_building_metrics(aoi):
    with_parts = _result(aoi)
    plain = LayerResult("buildings", "osm_buildings", gdf=with_parts.gdf.drop(columns="has_parts"))
    s = REGISTRY.provider("osm_buildings")
    a, b = s.summarise(with_parts, aoi), s.summarise(plain, aoi)
    assert (a.coverage, a.findings) == (b.coverage, b.findings)
    assert len(a.gdf) == 2


def test_clip_cuts_parts_with_the_buildings(aoi):
    cx = aoi.geometry.centroid.x
    inner = AOI.from_point(*aoi.centroid_lonlat, 40.0, name="site", crs=aoi.crs)
    out = clip_layers({"buildings": _result(aoi)}, aoi, inner)["buildings"]
    parts = out.data["parts"]
    assert len(parts) == 3  # the bridge (x +30..+50) is cut at the square edge (~+40)
    assert parts.total_bounds[2] <= cx + 41
    assert len(drawn_parts(out)) == 3


def test_preview_carries_parts_and_flags_the_shell(aoi):
    r = _result(aoi)
    r.gdf["use"] = ["civic", "residential"]
    square = AOI.from_point(*aoi.centroid_lonlat, 300.0, name="site", crs=aoi.crs)
    got = _part("buildings", clip_layers({"buildings": r}, aoi, square), square, aoi, r)
    flags = [f["properties"]["has_parts"] for f in got["buildings"]["features"]]
    assert flags == [True, False]
    props = [f["properties"] for f in got["parts"]["features"]]
    assert sorted((p["min_height_m"], p["height_m"]) for p in props) == [(0, 30), (0, 60), (6, 10)]
    assert {p["use"] for p in props} == {"civic"}
    assert {p["building"] for p in props} == {"cathedral"}


def test_context_ring_draws_parts_instead_of_the_shell(aoi):
    r = _result(aoi)
    # A small square ~67 m north of the cathedral, so the cathedral is in its context ring.
    shifted = AOI.from_point(2.35, 48.853 + 0.0006, 10.0, name="site", crs=aoi.crs)  # ~67 m north
    ctx = _context(r, shifted, aoi)
    assert ctx is not None
    heights = ctx["height_m"].to_numpy()
    assert np.isnan(heights).sum() == 1  # the shell, flat
    assert sorted(zip(ctx["min_height_m"][~np.isnan(heights)], heights[~np.isnan(heights)], strict=True)) == [
        (0.0, 30.0),
        (0.0, 60.0),
        (6.0, 10.0),
    ]


def test_mesh_export_raises_parts_to_their_base(tmp_path, aoi):
    trimesh = pytest.importorskip("trimesh")
    from sce.export.mesh import write_obj

    out = write_obj(tmp_path / "s.obj", {"buildings": _result(aoi)}, aoi)
    scene = trimesh.load(out, group_material=False, split_object=True)
    geoms = scene.geometry if hasattr(scene, "geometry") else {"_": scene}
    zs = np.concatenate([g.vertices[:, 2] for g in geoms.values()])
    assert zs.max() == pytest.approx(60.0)
    assert 6.0 in np.round(zs, 3)


def test_3dm_export_raises_parts_to_their_base(tmp_path, aoi):
    rhino3dm = pytest.importorskip("rhino3dm")
    from sce.export.rhino import write_3dm

    f = rhino3dm.File3dm.Read(str(write_3dm(tmp_path / "s.3dm", {"buildings": _result(aoi)}, aoi)))
    layers = {i: f.Layers[i].Name for i in range(len(f.Layers))}
    massing = [
        o.Geometry.GetBoundingBox() for o in f.Objects if layers[o.Attributes.LayerIndex] == "BLDG-MASSING"
    ]
    spans = sorted((round(b.Min.Z, 3), round(b.Max.Z, 3)) for b in massing)
    assert spans == [(0.0, 8.0), (0.0, 30.0), (0.0, 60.0), (6.0, 10.0)]


def test_part_heights_reads_min_level_as_storeys():
    p = gpd.GeoDataFrame(
        {"building:levels": ["4"], "building:min_level": ["2"]}, geometry=[box(0, 0, 1, 1)], crs=27700
    )
    out = part_heights(p)
    assert out["height_m"].iloc[0] == 12.0
    assert out["min_height_m"].iloc[0] == 6.0
    assert out["height_source"].iloc[0] == "levels"


def test_no_parts_column_is_harmless(aoi):
    gdf = _result(aoi).gdf.drop(columns=["has_parts", "osm_id"])
    solids, flats = volumes(LayerResult("buildings", "synthetic", gdf=gdf))
    assert sorted(v.top_m for v in solids) == [8.0, 30.0] and not flats
    assert pd.isna(drawn_parts(LayerResult("buildings", "synthetic", gdf=gdf)))


def test_provider_fetches_parts_in_the_same_query_and_keeps_them_out_of_the_table(monkeypatch, tmp_path):
    import osmnx as ox

    from sce.cache import Cache
    from sce.providers import _overpass

    _overpass._memo.clear()
    site = AOI.from_point(2.35, 48.853, 300.0, name="t")
    cx, cy = site.geometry.centroid.x, site.geometry.centroid.y
    raw = gpd.GeoDataFrame(
        {
            "building": ["cathedral", None, None],
            "building:part": [None, "yes", "yes"],
            "height": ["30", "69", "33"],
            "min_height": [None, None, None],
        },
        geometry=[
            box(cx - 50, cy - 20, cx + 50, cy + 20),
            box(cx - 50, cy - 20, cx - 30, cy + 20),
            box(cx - 30, cy - 20, cx + 50, cy + 20),
        ],
        crs=site.crs,
    ).to_crs(4326)
    raw.index = pd.MultiIndex.from_tuples([("way", i) for i in range(3)], names=["element", "id"])
    queries: list[dict] = []

    def fake(polygon, tags):
        queries.append(tags)
        return raw.copy()

    monkeypatch.setattr(ox.features, "features_from_polygon", fake)
    monkeypatch.setattr("sce.providers.osm_buildings.configure_osmnx", lambda cache: None)
    try:
        b = REGISTRY.provider("osm_buildings").fetch(site, Cache(root=tmp_path, offline=False))
    finally:
        _overpass._memo.clear()
    assert len(queries) == 1 and queries[0]["building:part"] is True
    assert len(b.gdf) == 1 and bool(b.gdf["has_parts"].iloc[0])
    assert b.gdf["osm_id"].tolist() == ["way/0"]
    assert sorted(b.data["parts"]["height_m"]) == [33.0, 69.0]
    assert set(b.data["parts"]["parent_id"]) == {"way/0"}

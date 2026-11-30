"""Building footprint provider, backed by OpenStreetMap via osmnx 2.x."""

from __future__ import annotations

import pandas as pd

from ..registry import REGISTRY
from ..types import LayerResult, Provider, Source
from ._buildings import link_parts, part_heights, summarise_building_heights
from ._height import height_and_source
from ._overpass import configure_osmnx, register_feature_tags, select_features, shared_features

TAGS: dict[str, object] = {"building": True}
# 3D sub-volumes of complex buildings (towers, nave, spire). Fetched in the same
# Overpass query, kept out of the buildings table (see sce/massing.py).
PART_TAGS: dict[str, object] = {"building:part": True}
register_feature_tags("buildings", TAGS)
register_feature_tags("building_parts", PART_TAGS)


class OsmBuildingsProvider(Provider):
    """Building footprints with a best-effort height, from OSM tags.

    `building:part` volumes come back in `data["parts"]` for 3D massing only;
    a building drawn as parts is flagged `has_parts`. They are never rows of
    `gdf`, so counts, GSI and FSI see each building once.

    `coverage` is the fraction of footprints with a known height (from either
    the `height` or `building:levels` tag) — this is what gates FSI downstream,
    since an unmapped skyline should not be reported as a confident number.
    """

    name = "osm_buildings"
    layer = "buildings"
    licence = "ODbL 1.0"
    rank = 10
    commercial_ok = True

    def available(self, aoi) -> bool:
        return True

    def fetch(self, aoi, cache) -> LayerResult:
        configure_osmnx(cache)

        try:
            gdf = shared_features(aoi.geometry_wgs84, TAGS)
        except Exception as exc:
            raise RuntimeError(f"osm_buildings: Overpass query failed: {exc}") from exc

        if gdf is None or len(gdf) == 0:
            raise RuntimeError("osm_buildings: no building features returned for AOI")

        gdf = gdf[gdf.geometry.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
        if len(gdf) == 0:
            raise RuntimeError("osm_buildings: no polygonal building features for AOI")

        height_col = gdf["height"] if "height" in gdf.columns else pd.Series(None, index=gdf.index)
        levels_col = (
            gdf["building:levels"] if "building:levels" in gdf.columns else pd.Series(None, index=gdf.index)
        )
        parsed = [height_and_source(h, lv) for h, lv in zip(height_col, levels_col, strict=False)]
        gdf["height_m"] = [p[0] for p in parsed]
        gdf["height_source"] = [p[1] for p in parsed]

        gdf = _with_osm_id(gdf.reset_index())
        parts = _parts(aoi)
        gdf_proj = aoi.to_metric(gdf)
        gdf_proj, parts = link_parts(gdf_proj, parts)
        gdf_clipped = aoi.clip(gdf_proj)
        data = {"parts": aoi.clip(parts)} if parts is not None and len(parts) else None

        source = Source(
            name="OpenStreetMap contributors (via Overpass API)",
            url="https://www.openstreetmap.org/copyright",
            licence="ODbL 1.0",
            licence_url="https://opendatacommons.org/licenses/odbl/1-0/",
            note=(
                "Building footprints queried with osmnx features_from_polygon(tags={'building': True}); "
                "building:part volumes from the same query for 3D massing"
            ),
            commercial_ok=True,
        )

        return self.summarise(
            LayerResult(layer=self.layer, provider=self.name, gdf=gdf_clipped, data=data, sources=[source]),
            aoi,
        )

    def summarise(self, result: LayerResult, aoi) -> LayerResult:
        return summarise_building_heights(result)


def _with_osm_id(gdf):
    """Add `osm_id` ("way/123") from the element/id columns osmnx's index resets to."""
    if "element" in gdf.columns and "id" in gdf.columns:
        gdf["osm_id"] = gdf["element"].astype(str) + "/" + gdf["id"].astype(str)
    else:
        gdf["osm_id"] = [f"row/{i}" for i in range(len(gdf))]
    return gdf


def _parts(aoi):
    """`building:part` polygons from the shared query, in the AOI CRS with parsed heights, or None.

    Served from the memo the buildings query just filled. A part that is also
    tagged `building` is a building row already, so it is not repeated here. Any
    failure leaves the buildings without parts rather than failing the layer.
    """
    try:
        raw = shared_features(aoi.geometry_wgs84, PART_TAGS)
    except Exception:
        return None
    if raw is None or not len(raw):
        return None
    raw = select_features(raw, PART_TAGS)
    if "building" in raw.columns:
        raw = raw[raw["building"].isna()]
    raw = raw[raw.geometry.geom_type.isin(["Polygon", "MultiPolygon"])]
    if not len(raw):
        return None
    parts = part_heights(_with_osm_id(raw.reset_index()))
    keep = ["osm_id", "height_m", "height_source", "min_height_m", "building:part", raw.geometry.name]
    parts = parts[[c for c in keep if c in parts.columns]]
    return aoi.to_metric(parts)


REGISTRY.register(OsmBuildingsProvider())

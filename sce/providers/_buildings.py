"""Helpers shared by the building-footprint providers: the square summary and `building:part` linking."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..massing import HAS_PARTS_COL, PARENT_COL, known
from ..types import LayerResult
from ._height import LEVEL_HEIGHT_M, height_and_source, parse_height_tag, parse_levels_tag

# Share of a building's outline its measured parts must cover before it is drawn as them.
PARTS_MIN_COVER = 0.8

LOW_HEIGHT_FINDING = "fewer than half of buildings have a known height"


def summarise_building_heights(result: LayerResult) -> LayerResult:
    """Coverage = share of footprints with a finite `height_m` > 0; degraded below half."""
    from dataclasses import replace

    gdf = result.gdf
    n = 0 if gdf is None else len(gdf)
    if n and "height_m" in gdf.columns:
        h = gdf["height_m"].astype(float).to_numpy()
        known = int((np.isfinite(h) & (h > 0)).sum())
    else:
        known = 0
    coverage = known / n if n else 0.0
    low = coverage < 0.5
    return replace(
        result,
        coverage=coverage,
        degraded=low,
        findings=[LOW_HEIGHT_FINDING] if low else [],
    )


def part_heights(parts: Any) -> Any:
    """`parts` with `height_m`, `height_source` and `min_height_m` parsed from their OSM tags.

    `min_height` is a tag in metres; `building:min_level` counts storeys at the
    same 3 m per level as `building:levels`.
    """

    def col(name: str) -> pd.Series:
        return parts[name] if name in parts.columns else pd.Series(None, index=parts.index)

    parsed = [height_and_source(h, lv) for h, lv in zip(col("height"), col("building:levels"), strict=False)]
    out = parts.copy()
    out["height_m"] = [p[0] for p in parsed]
    out["height_source"] = [p[1] for p in parsed]
    mins = []
    for mh, ml in zip(col("min_height"), col("building:min_level"), strict=False):
        m = parse_height_tag(mh)
        if m is None:
            lv = parse_levels_tag(ml)
            m = lv * LEVEL_HEIGHT_M if lv is not None else None
        mins.append(m if m is not None and m > 0 else 0.0)
    out["min_height_m"] = np.asarray(mins, dtype=float)
    return out


def link_parts(buildings: Any, parts: Any, id_col: str = "osm_id") -> tuple[Any, Any]:
    """Give each part the id of the building it sits in, and flag buildings drawn as parts.

    A part belongs to the smallest building containing a point on its surface. Parts
    outside every building are dropped: on their own they would be massing the
    buildings table cannot account for. `has_parts` is True only when parts with a
    known height cover at least `PARTS_MIN_COVER` of the outline; otherwise the
    outline stays the massing, since a few measured parts over a partly mapped
    building would model less of it than its own height does.
    Returns (buildings with `has_parts`, parts with `parent_id`).
    """
    import geopandas as gpd

    b = buildings.copy()
    b[HAS_PARTS_COL] = False
    if parts is None or not len(parts) or not len(b):
        empty = parts.iloc[0:0].copy() if parts is not None else None
        if empty is not None:
            empty[PARENT_COL] = pd.Series(dtype=object)
        return b, empty
    pts = gpd.GeoDataFrame(
        {"_part": np.arange(len(parts))}, geometry=parts.geometry.representative_point(), crs=parts.crs
    )
    shells = gpd.GeoDataFrame(
        {"_bid": b[id_col].to_numpy(), "_area": b.geometry.area.to_numpy()}, geometry=b.geometry, crs=b.crs
    )
    hits = gpd.sjoin(pts, shells, predicate="within", how="inner")
    hits = hits.sort_values("_area").drop_duplicates("_part")
    parent = pd.Series(hits["_bid"].to_numpy(), index=hits["_part"].to_numpy())
    p = parts.copy()
    p[PARENT_COL] = [parent.get(i) for i in range(len(p))]
    p = p[p[PARENT_COL].notna()]
    measured = p[p["height_m"].map(known).notna()]
    if len(measured):
        shells = b.set_index(id_col).geometry
        covered = measured.groupby(PARENT_COL).geometry.apply(lambda g: g.union_all())
        split = set()
        for bid, cover in covered.items():
            shell = shells.get(bid)
            if shell is None or shell.is_empty or shell.area <= 0:
                continue
            shell = shell if shell.is_valid else shell.buffer(0)
            if cover.intersection(shell).area >= PARTS_MIN_COVER * shell.area:
                split.add(bid)
        b[HAS_PARTS_COL] = b[id_col].isin(split)
    return b, p

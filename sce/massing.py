"""3D massing from building footprints and OSM `building:part` volumes.

OSM maps a complex building (a cathedral, a stepped tower) as one outer
`building=*` outline plus `building:part=*` polygons inside it, each with its own
`height` and `min_height`. The outline is the right thing for plans and every
2D metric: one building, counted once. The parts are the right thing for 3D.

This module applies the Simple 3D Buildings rule once, for the map preview and
every 3D export: a building whose parts carry a known height is drawn as those
parts and its own outline is not extruded. Parts never enter the `buildings`
table; they travel beside it in `LayerResult.data["parts"]` (same CRS, clipped
with it), so building counts, GSI and FSI are untouched.

A part's top is `height_m` above the ground and its bottom `min_height_m` (0 when
it stands on the ground). A part without a known height is not drawn: no
height is ever invented.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

PARENT_COL = "parent_id"
HAS_PARTS_COL = "has_parts"


@dataclass(frozen=True)
class Volume:
    """One extruded solid: `geom` raised from `bottom_m` to `top_m` above the ground under `ground`."""

    geom: Any
    bottom_m: float
    top_m: float
    ground: Any


def known(value: Any) -> float | None:
    """A finite height above zero, else None."""
    try:
        h = float(value)
    except (TypeError, ValueError):
        return None
    return h if math.isfinite(h) and h > 0 else None


def parts_of(result: Any) -> Any:
    """The `building:part` volumes carried with a buildings layer, or None."""
    parts = (getattr(result, "data", None) or {}).get("parts")
    return parts if parts is not None and len(parts) else None


def split_ids(gdf: Any) -> set[Any]:
    """Ids of the buildings in `gdf` that are drawn as their parts."""
    if gdf is None or not len(gdf) or HAS_PARTS_COL not in gdf.columns or "osm_id" not in gdf.columns:
        return set()
    return set(gdf.loc[gdf[HAS_PARTS_COL].fillna(False).astype(bool), "osm_id"])


def drawn_parts(result: Any, parents: set[Any] | None = None) -> Any:
    """The parts drawn in 3D: known height, below-top base, parent drawn as parts. None when there are none.

    `parents` restricts them to those buildings (default: the split buildings in `result.gdf`).
    """
    parts = parts_of(result)
    if parts is None:
        return None
    parents = split_ids(getattr(result, "gdf", None)) if parents is None else parents
    if not parents:
        return None
    top = parts["height_m"].map(known)
    bottom = parts["min_height_m"].map(known).fillna(0.0)
    keep = parts[PARENT_COL].isin(parents) & top.notna() & (bottom < top.fillna(0.0))
    keep &= ~(parts.geometry.isna() | parts.geometry.is_empty)
    out = parts[keep]
    return out if len(out) else None


def volumes(result: Any) -> tuple[list[Volume], list[Any]]:
    """(solids, flat footprints) for a buildings layer, applying the parts rule.

    A building drawn as parts contributes its drawn parts as solids and its
    outline as a flat footprint (the plan still shows it). Every other building is
    a solid when its height is known and a flat footprint when it is not.
    """
    solids: list[Volume] = []
    flats: list[Any] = []
    gdf = getattr(result, "gdf", None)
    if gdf is None or not len(gdf):
        return solids, flats
    split = split_ids(gdf)
    heights = gdf["height_m"] if "height_m" in gdf.columns else pd.Series(np.nan, index=gdf.index)
    ids = gdf["osm_id"] if "osm_id" in gdf.columns else pd.Series(None, index=gdf.index)
    shells: dict[Any, Any] = {}
    for geom, h, bid in zip(gdf.geometry, heights, ids, strict=False):
        if geom is None or geom.is_empty:
            continue
        top = known(h)
        if bid in split:
            shells[bid] = geom
            flats.append(geom)
        elif top is None:
            flats.append(geom)
        else:
            solids.append(Volume(geom, 0.0, top, geom))
    parts = drawn_parts(result, split)
    if parts is not None:
        for geom, h, lo, pid in zip(
            parts.geometry, parts["height_m"], parts["min_height_m"], parts[PARENT_COL], strict=False
        ):
            solids.append(Volume(geom, known(lo) or 0.0, float(h), shells.get(pid, geom)))
    return solids, flats

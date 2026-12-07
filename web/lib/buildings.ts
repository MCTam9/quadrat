import { HEIGHT_SOURCE, type HeightSourceId } from "./vocab.generated";

export type HeightCategory = HeightSourceId;
export const HEIGHT_CATEGORIES = HEIGHT_SOURCE;

const IDS = new Set<string>(HEIGHT_SOURCE.map((h) => h.id));

/**
 * Backend `height_source` is one of the vocabulary classes: height (tag), lidar (nDSM),
 * levels (storeys x 3 m), tiles (map-tile render height, approximate) or unknown. Anything else, or a source without a usable height, is unknown.
 */
export function classifySource(source: unknown, heightM: unknown): HeightCategory {
  const s = typeof source === "string" ? source.trim().toLowerCase() : "";
  const hasHeight = typeof heightM === "number" && Number.isFinite(heightM) && heightM > 0;
  if (!hasHeight || !IDS.has(s)) return "unknown";
  return s as HeightCategory;
}

export type HeightShares = Record<HeightCategory, number>;

/** `metrics.fabric.height_source_shares` from the analysis; null unless it is a usable set of fractions. */
export function parseHeightShares(v: unknown): HeightShares | null {
  if (!v || typeof v !== "object") return null;
  const o = v as Record<string, unknown>;
  const out = { height: 0, lidar: 0, levels: 0, tiles: 0, unknown: 0 } as HeightShares;
  for (const id of Object.keys(out) as HeightCategory[]) {
    const n = id === "tiles" && o[id] === undefined ? 0 : o[id]; // older analyses predate the tiles source
    if (typeof n !== "number" || !Number.isFinite(n) || n < 0) return null;
    out[id] = n;
  }
  return out;
}

/** Fallback when the analysis predates height_source_shares: count the preview buildings. */
export function sharesFromBuildings(fc: GeoJSON.FeatureCollection | null): HeightShares | null {
  const feats = fc?.features ?? [];
  if (!feats.length) return null;
  const out = { height: 0, lidar: 0, levels: 0, tiles: 0, unknown: 0 } as HeightShares;
  for (const f of feats) out[classifySource(f.properties?.height_source, f.properties?.height_m)] += 1;
  for (const id of Object.keys(out) as HeightCategory[]) out[id] /= feats.length;
  return out;
}

/** Share of buildings with a known height (tag, LiDAR, storeys or map tiles). */
export function knownShare(s: HeightShares): number {
  return Math.max(0, Math.min(1, 1 - s.unknown));
}

const FALLBACK_LAYER: Record<string, string> = {
  building_height: "Building heights",
  buildings: "Buildings",
  streets: "Streets",
  landuse: "Land use",
  amenities: "Amenities",
  terrain: "Terrain",
  landcover: "Land cover",
};

export const LIDAR_FALLBACK_NOTE =
  "LiDAR heights did not load this time (the Environment Agency service failed), so only buildings with OSM height or storey tags have a height. Load the site again to retry.";

/** True when this load's building heights fell back because the EA LiDAR request failed. */
export function lidarFailed(layers: Record<string, { fallback?: string[] }> | undefined): boolean {
  return (layers?.building_height?.fallback ?? []).some((f) => f.startsWith("ea_lidar"));
}

/**
 * Plain-language lines for layers that came from a fallback because a better source failed on
 * this load (`layers[name].fallback` in the analysis). Such gaps are usually temporary: the
 * server does not reuse or save a site loaded this way, so loading it again retries.
 */
export function fallbackNotes(layers: Record<string, { fallback?: string[] }> | undefined): string[] {
  const out: string[] = [];
  for (const [name, layer] of Object.entries(layers ?? {})) {
    const failed = layer.fallback ?? [];
    if (!failed.length) continue;
    if (name === "building_height" && lidarFailed(layers)) {
      out.push(LIDAR_FALLBACK_NOTE);
    } else if (failed.some((f) => f.startsWith("overpass"))) {
      out.push(`${FALLBACK_LAYER[name] ?? name}: OpenStreetMap did not answer in time, so approximate map-tile data stands in. Load the site again to retry.`);
    } else {
      out.push(`${FALLBACK_LAYER[name] ?? name}: the preferred source failed this time, so a fallback stands in. Load the site again to retry.`);
    }
  }
  return out;
}

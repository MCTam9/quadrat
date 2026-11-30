import { describe, expect, it } from "vitest";
import { annotateContext, annotateParts } from "./layers";

const feature = (props: Record<string, unknown>): GeoJSON.Feature => ({
  type: "Feature",
  properties: props,
  geometry: { type: "Polygon", coordinates: [[[0, 0], [1, 0], [1, 1], [0, 0]]] },
});
const fc = (...features: GeoJSON.Feature[]): GeoJSON.FeatureCollection => ({ type: "FeatureCollection", features });

describe("building part massing props", () => {
  it("parts get a top (h), a base (b) and the buildings' colour props", () => {
    const [p] = annotateParts(fc(feature({ height_m: 10, min_height_m: 6, height_source: "height", use: "civic" }))).features;
    expect(p.properties).toMatchObject({ h: 10, b: 6, hcat: "height" });
    expect(p.properties?.btype).toBeDefined();
  });

  it("a part on the ground, or with a missing base, starts at 0", () => {
    const out = annotateParts(fc(feature({ height_m: 30, min_height_m: 0 }), feature({ height_m: 30 }))).features;
    expect(out.map((f) => f.properties?.b)).toEqual([0, 0]);
  });

  it("context massing carries a base too, and an unknown height stays flat", () => {
    const out = annotateContext(fc(feature({ height_m: 60, min_height_m: 0 }), feature({ height_m: null, min_height_m: 0 }), feature({ height_m: 10, min_height_m: 6 }))).features;
    expect(out.map((f) => [f.properties?.h, f.properties?.b])).toEqual([[60, 0], [0, 0], [10, 6]]);
  });
});

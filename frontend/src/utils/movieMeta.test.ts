import { describe, expect, it } from "vitest";

import { getMovieMeta, getSeatPrice, isVipSeat, resolveAssetUrl } from "./movieMeta";

describe("movieMeta", () => {
  it("identifies VIP seats in rows B and C columns 2-4", () => {
    expect(isVipSeat("B2")).toBe(true);
    expect(isVipSeat("C4")).toBe(true);
    expect(isVipSeat("A2")).toBe(false);
    expect(isVipSeat("B1")).toBe(false);
    expect(isVipSeat("B5")).toBe(false);
  });

  it("computes standard and VIP seat prices", () => {
    expect(getSeatPrice("A1")).toBe(90000);
    expect(getSeatPrice("B3")).toBe(110000);
  });

  it("prefixes relative /static poster paths with API base URL", () => {
    const meta = getMovieMeta({ id: 10, title: "Phim Mới", poster_url: "/static/uploads/abc.png" });
    expect(meta.posterUrl).toMatch(/\/static\/uploads\/abc\.png$/);
    expect(meta.posterUrl).toMatch(/^http/);
  });

  it("resolveAssetUrl handles relative /static paths, external URLs, and blanks", () => {
    expect(resolveAssetUrl(null)).toBeNull();
    expect(resolveAssetUrl("   ")).toBeNull();
    expect(resolveAssetUrl("https://cdn.example.com/p.jpg")).toBe("https://cdn.example.com/p.jpg");
    expect(resolveAssetUrl("/static/uploads/p.png")).toMatch(/^http.*\/static\/uploads\/p\.png$/);
  });
});

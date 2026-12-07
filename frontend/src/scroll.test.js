import { describe, expect, it } from "vitest";
import { isNearBottom } from "./scroll.js";

describe("isNearBottom", () => {
  const box = (scrollTop) => ({ scrollHeight: 1000, clientHeight: 400, scrollTop });

  it("is true at the bottom and just above it", () => {
    expect(isNearBottom(box(600))).toBe(true);
    expect(isNearBottom(box(570))).toBe(true);
  });

  it("is false once the reader has scrolled up", () => {
    expect(isNearBottom(box(500))).toBe(false);
  });

  it("is true when there is nothing to scroll", () => {
    expect(isNearBottom({ scrollHeight: 300, clientHeight: 400, scrollTop: 0 })).toBe(true);
  });
});

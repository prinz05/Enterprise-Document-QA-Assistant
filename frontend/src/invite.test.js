import { describe, expect, it } from "vitest";
import { readLinkToken } from "./invite.js";

describe("readLinkToken", () => {
  it("reads a named parameter", () => {
    expect(readLinkToken("?reset=abc_-1", "reset")).toBe("abc_-1");
    expect(readLinkToken("?reset=abc", "verify")).toBeNull();
  });

  it("returns null when absent or empty", () => {
    expect(readLinkToken("", "invite")).toBeNull();
    expect(readLinkToken("?invite=", "invite")).toBeNull();
  });
});

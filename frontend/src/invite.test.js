import { describe, expect, it } from "vitest";
import { readInvite } from "./invite.js";

// Header {"alg":"HS256"} . payload {"sub":"new@example.com","purpose":"invite"} . signature
const token = `eyJhbGciOiJIUzI1NiJ9.${btoa(JSON.stringify({ sub: "new@example.com", purpose: "invite" }))
  .replace(/=+$/, "")
  .replace(/\+/g, "-")
  .replace(/\//g, "_")}.sig`;

describe("readInvite", () => {
  it("returns the token and the invited email", () => {
    expect(readInvite(`?invite=${token}`)).toEqual({ token, email: "new@example.com" });
  });

  it("returns null without an invite", () => {
    expect(readInvite("")).toBeNull();
    expect(readInvite("?other=1")).toBeNull();
  });

  it("copes with a token it cannot read", () => {
    expect(readInvite("?invite=garbage")).toEqual({ token: "garbage", email: "" });
  });
});

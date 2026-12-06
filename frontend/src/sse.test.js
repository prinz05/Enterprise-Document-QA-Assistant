import { describe, expect, it } from "vitest";
import { createSseParser } from "./sse.js";

describe("createSseParser", () => {
  it("parses complete events", () => {
    const p = createSseParser();
    const events = p.push('event: token\ndata: {"type":"token","text":"Hi"}\n\nevent: done\ndata: {"type":"done"}\n\n');
    expect(events).toEqual([{ type: "token", text: "Hi" }, { type: "done" }]);
  });

  it("buffers an event split across chunks", () => {
    const p = createSseParser();
    expect(p.push('data: {"type":"tok')).toEqual([]);
    expect(p.push('en","text":"a"}\n')).toEqual([]);
    expect(p.push("\n")).toEqual([{ type: "token", text: "a" }]);
  });

  it("ignores blocks without data", () => {
    expect(createSseParser().push(": keep-alive\n\n")).toEqual([]);
  });
});

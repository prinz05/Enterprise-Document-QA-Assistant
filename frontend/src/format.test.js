import { describe, expect, it } from "vitest";
import { firstName, money } from "./format.js";

describe("firstName", () => {
  it.each([
    ["prince23ch@gmail.com", "Prince"],
    ["john.smith@example.com", "John"],
    ["MARY_JANE@example.com", "Mary"],
    ["dev-ops+tag@example.com", "Dev"],
    ["test1@test.com", "Test"],
    ["123abc@example.com", "123abc"],
  ])("%s -> %s", (email, expected) => {
    expect(firstName(email)).toBe(expected);
  });

  it("copes with missing values", () => {
    expect(firstName(undefined)).toBe("there");
    expect(firstName("")).toBe("there");
  });
});

describe("money", () => {
  it("shows two decimal places", () => {
    expect(money(0)).toBe("$0.00");
    expect(money(1.5)).toBe("$1.50");
    expect(money(0.0049)).toBe("$0.00");
    expect(money(12.3456)).toBe("$12.35");
    expect(money(null)).toBe("$0.00");
  });
});

import zxcvbn from "zxcvbn";
import { describe, expect, it } from "vitest";

import { contextWords, loadScorer, strengthOf } from "./password-strength";

const measure = strengthOf(zxcvbn);
const EMAIL = "sana.shahzad@example.com";

describe("password strength meter", () => {
  it("uses the same context words as the server", () => {
    expect(contextWords(EMAIL)).toEqual([
      "neuroscan",
      "neuroscanai",
      "sana.shahzad@example.com",
      "sana.shahzad",
      "sana",
      "shahzad",
    ]);
    expect(contextWords(undefined)).toEqual(["neuroscan", "neuroscanai"]);
  });

  it("counts characters up to the minimum before scoring", () => {
    expect(measure("", EMAIL)).toEqual({ score: null, acceptable: false, label: "" });
    expect(measure("abcdefghijk", EMAIL).label).toBe("1 more character needed.");
    expect(measure("abc", EMAIL).label).toBe("9 more characters needed.");
  });

  // Verdicts from the backend's own check (app.core.passwords.password_problems, same email),
  // run on 2026-12-15. If zxcvbn versions drift apart, this test shows it.
  const SERVER: [string, boolean][] = [
    ["password123456", false],
    ["correct horse battery staple", true],
    ["sanashahzad2026", true],
    ["neuroscanai2026!", false],
    ["Tr0ub4dor&3xyz", true],
    ["qwertyuiopasdf", false],
    ["glacier-violin-tundra-41", true],
    ["aaaaaaaaaaaaaaaa", false],
    ["Shahzad.Sana.1990", true],
    ["mri brain lamp river", true],
    ["ilovemydog2024", true],
    ["zebra kettle orbit plume", true],
  ];

  it.each(SERVER)("agrees with the server on %j", (password, accepted) => {
    expect(measure(password, EMAIL).acceptable).toBe(accepted);
  });

  it("loads zxcvbn on demand", async () => {
    const score = await loadScorer();
    expect(score("correct horse battery staple", []).score).toBeGreaterThanOrEqual(3);
  });
});

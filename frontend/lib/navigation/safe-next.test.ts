import { describe, expect, it } from "vitest";

import { safeNext, signInPath } from "./safe-next";

describe("safeNext", () => {
  it("keeps a page on this site, with its query and hash", () => {
    expect(safeNext("/history")).toBe("/history");
    expect(safeNext("/settings/security?tab=2fa#codes")).toBe("/settings/security?tab=2fa#codes");
  });

  it.each([
    null,
    undefined,
    "",
    "history",
    "//evil.example",
    "//evil.example/path",
    "/\\evil.example",
    "\\\\evil.example",
    "https://evil.example",
    "javascript:alert(1)",
    "/\t/evil.example",
    "/auth/logout",
    "/auth",
    "/scans/123",
    "/evaluations",
    "/health",
    "/docs",
    "/openapi.json",
    `/${"a".repeat(3000)}`,
  ])("refuses %s", (value) => {
    expect(safeNext(value)).toBe("/");
  });

  it("does not mistake a page that only starts with the same letters for an API path", () => {
    expect(safeNext("/authors")).toBe("/authors");
  });
});

describe("signInPath", () => {
  it("comes back to the page afterwards and says why", () => {
    expect(signInPath("/history?page=2", "session_ended")).toBe(
      "/sign-in?next=%2Fhistory%3Fpage%3D2&reason=session_ended",
    );
    expect(signInPath("/")).toBe("/sign-in");
    expect(signInPath("//evil.example")).toBe("/sign-in");
  });
});

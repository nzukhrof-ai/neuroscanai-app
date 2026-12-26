import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

import { applyTheme, parseTheme, THEME_COOKIE, themeAttribute } from "./theme";

describe("theme", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.documentElement.removeAttribute("data-theme");
  });

  it("accepts only light and dark from the cookie; anything else follows the system", () => {
    expect(parseTheme("light")).toBe("light");
    expect(parseTheme("dark")).toBe("dark");
    for (const other of [undefined, "", "system", "DARK", "<script>"]) {
      expect(parseTheme(other)).toBe("system");
    }
    expect(themeAttribute("system")).toBeUndefined();
  });

  it("sets the attribute and a strict, secure cookie; system removes both", () => {
    const written: string[] = [];
    vi.spyOn(document, "cookie", "set").mockImplementation((value: string) => {
      written.push(value);
    });

    applyTheme("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    expect(written.at(-1)).toBe(
      `${THEME_COOKIE}=dark; Path=/; Max-Age=31536000; Secure; SameSite=Strict`,
    );

    applyTheme("system");
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
    expect(written.at(-1)).toContain("Max-Age=0");
  });
});

describe("design tokens", () => {
  // Vitest runs from frontend/ (jsdom's import.meta.url is not a file URL).
  const css = readFileSync(join(process.cwd(), "app", "globals.css"), "utf8");

  function block(selector: string): string {
    const start = css.indexOf(`${selector} {`);
    const end = css.indexOf("}", start);
    return css
      .slice(start + selector.length + 2, end)
      .split("\n")
      .map((line) => line.trim())
      .filter((line) => line.startsWith("--") || line.startsWith("color-scheme"))
      .join("\n");
  }

  it("dark mode chosen and dark mode from the system use the same values", () => {
    const chosen = block('[data-theme="dark"]');
    expect(chosen).toContain("--page:");
    expect(block(":root:not([data-theme])")).toBe(chosen);
  });

  it("uses the accent, border and sidebar colours of DESIGN.md", () => {
    expect(block(":root")).toContain("--accent: #1d4ed8;");
    expect(block(":root")).toContain("--border: #e5e9f0;");
    expect(block(":root")).toContain("--sidebar: #0b1730;");
    expect(css).toContain("--color-viewer: #0b0d10;");
  });
});

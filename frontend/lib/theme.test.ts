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

  it("dark mode chosen and dark mode from the system use the same shapes", () => {
    const shapes = [...css.matchAll(/(:root\S*) \{\s*(--shape-card: 20px;[^}]*)\}/g)];
    expect(shapes.map(([, selector]) => selector)).toEqual([':root[data-theme="dark"]', ":root:not([data-theme])"]);
    const [chosen, system] = shapes.map(([, , values]) => values!.replace(/\s+/g, " "));
    expect(system).toBe(chosen);
    expect(chosen).toContain("--shape-button: 9999px;");
    expect(css).toMatch(/:root \{\s*--shape-card: 12px;\s*--shape-button: 8px;/);
  });

  it("a dark viewer on a light page has the same accent, chosen or from the system", () => {
    const chosen = block('[data-theme="light"] [data-theme="dark"]');
    expect(chosen).toContain("--accent: #2563eb;");
    expect(block(':root:not([data-theme]) [data-theme="dark"]')).toBe(chosen);
  });

  it("dark mode chosen and dark mode from the system use the same values", () => {
    const chosen = block('[data-theme="dark"]');
    expect(chosen).toContain("--page:");
    expect(block(":root:not([data-theme])")).toBe(chosen);
  });

  it("uses the accent, border and menu colours of DESIGN.md", () => {
    expect(block(":root")).toContain("--accent: #2456be;");
    expect(block(":root")).toContain("--border: #d3ddf0;");
    expect(block(":root")).toContain("--nav-active: #2456be;");
    expect(block('[data-theme="dark"]')).toContain("--accent: #f26b3a;");
    expect(block('[data-theme="dark"]')).toContain("--nav-active: #f3f4f5;");
    expect(css).toContain("--color-viewer: #0b0d10;");
  });
});

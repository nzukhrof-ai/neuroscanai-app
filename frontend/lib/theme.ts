// Light, dark, or follow the system (D77). The choice is kept in a small cookie so the server can
// render the right theme straight away: no inline script, so the Content-Security-Policy stays strict.
// The cookie holds only "light" or "dark"; no cookie means "follow the system".

export const THEME_COOKIE = "__Host-ns_theme";
export const THEMES = ["system", "light", "dark"] as const;
export type Theme = (typeof THEMES)[number];

export function parseTheme(value: string | undefined): Theme {
  return value === "light" || value === "dark" ? value : "system";
}

/** The value for <html data-theme>; undefined lets CSS follow the system. */
export function themeAttribute(theme: Theme): "light" | "dark" | undefined {
  return theme === "system" ? undefined : theme;
}

/** Browser only: apply a theme now and remember it for a year. */
export function applyTheme(theme: Theme): void {
  const root = document.documentElement;
  const attribute = themeAttribute(theme);
  if (attribute) {
    root.setAttribute("data-theme", attribute);
    document.cookie = `${THEME_COOKIE}=${attribute}; Path=/; Max-Age=31536000; Secure; SameSite=Strict`;
  } else {
    root.removeAttribute("data-theme");
    document.cookie = `${THEME_COOKIE}=; Path=/; Max-Age=0; Secure; SameSite=Strict`;
  }
}

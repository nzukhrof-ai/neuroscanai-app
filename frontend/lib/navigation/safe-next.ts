// After sign-in the user goes back to the page they asked for (?next=/history). The value comes
// from the address bar, so anyone can write it: it must never send the user to another site
// ("open redirect", e.g. ?next=//evil.example or ?next=https://evil.example), nor to an API path,
// which would show raw JSON instead of a page.

// Keep in step with the API paths in caddy/Caddyfile.
const API_PREFIXES = ["/auth", "/scans", "/evaluations", "/health", "/docs", "/openapi.json"];
const BASE = "https://app.invalid";

export const DEFAULT_AFTER_SIGN_IN = "/";

/** A same-site page path (with query and hash) or "/" when the value is not safe. */
export function safeNext(value: string | null | undefined): string {
  if (!value || value.length > 2048 || !value.startsWith("/")) return DEFAULT_AFTER_SIGN_IN;
  // Browsers read "/\evil", "//evil" and control characters in odd ways: refuse them outright.
  if (value.startsWith("//") || value.includes("\\") || /[\u0000-\u001f\u007f]/.test(value)) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  let url: URL;
  try {
    url = new URL(value, BASE);
  } catch {
    return DEFAULT_AFTER_SIGN_IN;
  }
  if (url.origin !== BASE) return DEFAULT_AFTER_SIGN_IN;
  const path = url.pathname;
  if (API_PREFIXES.some((prefix) => path === prefix || path.startsWith(`${prefix}/`))) {
    return DEFAULT_AFTER_SIGN_IN;
  }
  return `${path}${url.search}${url.hash}`;
}

/** The sign-in address that comes back to `path` afterwards. */
export function signInPath(path: string, reason?: "session_ended" | "idle" | "account_deleted"): string {
  if (reason === "account_deleted") return "/sign-in?reason=account_deleted"; // nothing to return to
  const params = new URLSearchParams();
  const next = safeNext(path);
  if (next !== DEFAULT_AFTER_SIGN_IN) params.set("next", next);
  if (reason) params.set("reason", reason);
  const query = params.toString();
  return query ? `/sign-in?${query}` : "/sign-in";
}

// Browser protection for every page (SECURITY.md section 7). The API sets its own (D36).
//
// Content-Security-Policy: a fresh random nonce per request. Only scripts that carry it run, and
// 'strict-dynamic' lets those load the app's own chunks. Nothing is allowed from other sites:
// fonts are served from this origin, the QR code is drawn in the page, and there are no trackers.
// HSTS is not sent here: on localhost it would cover every local port (D35). In production the API
// sends it, and it counts for the pages too, because both share one address.

export interface CspOptions {
  nonce: string;
  /** `next dev` needs 'unsafe-eval' (React's error overlays) and inline styles (hot reload). */
  development: boolean;
}

export function contentSecurityPolicy({ nonce, development }: CspOptions): string {
  const directives: Record<string, string[]> = {
    "default-src": ["'self'"],
    "script-src": [
      "'self'",
      `'nonce-${nonce}'`,
      "'strict-dynamic'",
      ...(development ? ["'unsafe-eval'"] : []),
    ],
    "style-src": ["'self'", development ? "'unsafe-inline'" : `'nonce-${nonce}'`],
    // style="" attributes cannot carry a nonce. They cannot run code; React escapes their values (D76).
    "style-src-attr": ["'unsafe-inline'"],
    "img-src": ["'self'", "blob:"],
    "font-src": ["'self'"],
    "connect-src": ["'self'"],
    "object-src": ["'none'"],
    "base-uri": ["'none'"],
    "form-action": ["'self'"],
    "frame-ancestors": ["'none'"],
    "frame-src": ["'none'"],
    "worker-src": ["'self'"],
    "manifest-src": ["'self'"],
    "upgrade-insecure-requests": [],
  };
  return Object.entries(directives)
    .map(([name, values]) => [name, ...values].join(" "))
    .join("; ");
}

/** 128 random bits, base64. A new one for every page request. */
export function makeNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

export const STATIC_SECURITY_HEADERS: { key: string; value: string }[] = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "no-referrer" },
  {
    key: "Permissions-Policy",
    value:
      "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=(), " +
      "magnetometer=(), gyroscope=(), accelerometer=(), browsing-topics=()",
  },
  { key: "Cross-Origin-Opener-Policy", value: "same-origin" },
  { key: "Cross-Origin-Resource-Policy", value: "same-origin" },
];

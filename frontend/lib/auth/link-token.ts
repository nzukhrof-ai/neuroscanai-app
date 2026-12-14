// Email links carry their token after "#" (D23): /verify-email#token=..., /reset-password#token=...
// Browsers never send the part after "#" to a server, so the token stays out of logs and Referer
// headers. The page reads it once and removes it from the address bar, so it does not stay in the
// history or get copied along with the address.

export function takeLinkToken(): string | null {
  const hash = window.location.hash.startsWith("#") ? window.location.hash.slice(1) : "";
  const token = new URLSearchParams(hash).get("token");
  if (window.location.hash) {
    window.history.replaceState(window.history.state, "", window.location.pathname + window.location.search);
  }
  // Tokens are URL-safe base64 of 256 bits; anything else is not one of ours.
  return token && /^[A-Za-z0-9_-]{20,200}$/.test(token) ? token : null;
}

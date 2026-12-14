import { NextResponse, type NextRequest } from "next/server";

import { contentSecurityPolicy, makeNonce } from "@/lib/security/headers";

// Runs before every page request: a fresh nonce and the Content-Security-Policy that names it.
// Next.js reads the nonce from the request's CSP header and puts it on its own scripts.
export function proxy(request: NextRequest) {
  const nonce = makeNonce();
  const csp = contentSecurityPolicy({
    nonce,
    development: process.env.NODE_ENV === "development",
  });

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  return response;
}

export const config = {
  matcher: [
    {
      // Static files need no policy of their own; prefetches get it with the real navigation.
      source: "/((?!_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};

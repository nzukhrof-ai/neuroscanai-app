import type { NextConfig } from "next";

import { STATIC_SECURITY_HEADERS } from "./lib/security/headers";

const nextConfig: NextConfig = {
  // Do not advertise the framework in an "X-Powered-By" header.
  poweredByHeader: false,
  // No Next.js button in the corner of the pages while developing. It is never in a production build.
  devIndicators: false,
  // No Cache Components / Partial Prerendering: the Content-Security-Policy uses a fresh nonce per
  // request (proxy.ts), so every page is rendered per request, which prerendered shells cannot be (D76).
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  // SECURITY.md section 7. The Content-Security-Policy itself is set per request in proxy.ts.
  async headers() {
    return [{ source: "/:path*", headers: STATIC_SECURITY_HEADERS }];
  },
};

export default nextConfig;

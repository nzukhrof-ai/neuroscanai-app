import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Do not advertise the framework in an "X-Powered-By" header.
  poweredByHeader: false,
  // Security headers (CSP with nonces, HSTS, ...) are added in M4, see SECURITY.md section 7.
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;

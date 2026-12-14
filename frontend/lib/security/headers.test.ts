import { NextRequest } from "next/server";
import { describe, expect, it } from "vitest";

import { proxy } from "@/proxy";

import { contentSecurityPolicy, makeNonce, STATIC_SECURITY_HEADERS } from "./headers";

function directives(csp: string): Map<string, string[]> {
  return new Map(
    csp.split("; ").map((part) => {
      const [name = "", ...values] = part.split(" ");
      return [name, values];
    }),
  );
}

describe("content security policy", () => {
  const production = directives(contentSecurityPolicy({ nonce: "abc123", development: false }));

  it("runs only scripts that carry this request's nonce", () => {
    expect(production.get("script-src")).toEqual(["'self'", "'nonce-abc123'", "'strict-dynamic'"]);
  });

  it("allows no inline code, eval or other sites in production", () => {
    const all = [...production.values()].flat();
    expect(all).not.toContain("'unsafe-eval'");
    expect(production.get("script-src")).not.toContain("'unsafe-inline'");
    expect(production.get("style-src")).toEqual(["'self'", "'nonce-abc123'"]);
    expect(all.some((value) => value.startsWith("http"))).toBe(false);
    expect(production.get("connect-src")).toEqual(["'self'"]);
  });

  it("cannot be framed and has no plugins or base tag", () => {
    expect(production.get("frame-ancestors")).toEqual(["'none'"]);
    expect(production.get("object-src")).toEqual(["'none'"]);
    expect(production.get("base-uri")).toEqual(["'none'"]);
    expect(production.get("form-action")).toEqual(["'self'"]);
  });

  it("relaxes only what the development server needs", () => {
    const development = directives(contentSecurityPolicy({ nonce: "n", development: true }));
    expect(development.get("script-src")).toContain("'unsafe-eval'");
    expect(development.get("script-src")).not.toContain("'unsafe-inline'");
    expect(development.get("style-src")).toContain("'unsafe-inline'");
    expect(development.get("frame-ancestors")).toEqual(["'none'"]);
  });
});

describe("nonce", () => {
  it("is 128 random bits and new every time", () => {
    const nonces = new Set(Array.from({ length: 50 }, makeNonce));
    expect(nonces.size).toBe(50);
    for (const nonce of nonces) {
      expect(atob(nonce)).toHaveLength(16);
    }
  });
});

describe("proxy", () => {
  it("sends a policy with a fresh nonce and passes the same nonce to the page", () => {
    const first = proxy(new NextRequest("https://localhost:8443/"));
    const second = proxy(new NextRequest("https://localhost:8443/"));
    const csp = first.headers.get("content-security-policy") ?? "";
    const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
    expect(nonce).toBeDefined();
    expect(first.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
    expect(first.headers.get("x-middleware-request-content-security-policy")).toBe(csp);
    expect(second.headers.get("content-security-policy")).not.toBe(csp);
  });
});

describe("static headers", () => {
  it("include the SECURITY.md section 7 set", () => {
    const headers = new Map(STATIC_SECURITY_HEADERS.map(({ key, value }) => [key, value]));
    expect(headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(headers.get("X-Frame-Options")).toBe("DENY");
    expect(headers.get("Referrer-Policy")).toBe("no-referrer");
    expect(headers.get("Permissions-Policy")).toContain("camera=()");
    expect(headers.has("Strict-Transport-Security")).toBe(false); // D35: production only
  });
});

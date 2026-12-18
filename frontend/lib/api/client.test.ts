import { describe, expect, it, vi } from "vitest";

import { authApi } from "./auth";
import {
  createApiClient,
  CSRF_FAILED_DETAIL,
  SIGN_IN_REQUIRED_DETAIL,
  type ClientEnvironment,
} from "./client";
import { ApiError, errorFromResponse, waitText } from "./errors";

const RIGHT_PASSWORD = ["right", "horse", "battery"].join(" ");

// ---------------------------------------------------------------- a fake API with real rules

/**
 * Behaves like the backend where it matters: refresh tokens work once, and presenting a used one
 * ends the whole session (D27). Cookies are one jar shared by every "tab", as in a browser.
 * Every call takes a few milliseconds, so parallel calls really overlap.
 */
function fakeServer() {
  const server = {
    accessValid: false, // the access token has expired
    refreshCookie: "r1",
    used: new Set<string>(),
    revoked: false,
    refreshCalls: 0,
    csrfCalls: 0,
    csrfValid: "csrf-1",
    wrongPasswords: 0,
    log:[] as { method: string; path: string; csrf: string | null }[],
  };

  const json = (status: number, body: unknown) =>
    new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });

  const fetchImpl = async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const path = String(input);
    const method = init.method ?? "GET";
    const headers = (init.headers ?? {}) as Record<string, string>;
    const csrf = headers["X-CSRF-Token"] ?? null;
    server.log.push({ method, path, csrf });
    const presented = server.refreshCookie; // the browser sends the cookie it has right now
    await new Promise((resolve) => setTimeout(resolve, 5));

    if (path === "/auth/csrf") {
      server.csrfCalls += 1;
      return json(200, { csrf_token: server.csrfValid });
    }
    if (method !== "GET" && csrf !== server.csrfValid) {
      return json(403, { detail: CSRF_FAILED_DETAIL });
    }
    if (path === "/auth/refresh") {
      server.refreshCalls += 1;
      if (server.revoked) return json(401, { detail: "Your session has ended. Sign in again." });
      if (server.used.has(presented)) {
        server.revoked = true; // reuse: the whole family ends
        return json(401, { detail: "Your session has ended. Sign in again." });
      }
      server.used.add(presented);
      server.refreshCookie = `r${server.used.size + 1}`;
      server.accessValid = true;
      return new Response(null, { status: 204 });
    }
    if (path === "/auth/me" || path === "/scans/x" || path === "/auth/2fa/setup") {
      if (!server.accessValid || server.revoked) return json(401, { detail: SIGN_IN_REQUIRED_DETAIL });
      return json(200, { id: "u1", email: "a@example.com", role: "clinician" });
    }
    if (path === "/auth/2fa/disable") {
      // Its own 401 means a wrong password; like the API, every wrong one is counted.
      if (!server.accessValid || server.revoked) return json(401, { detail: SIGN_IN_REQUIRED_DETAIL });
      const body = JSON.parse(String(init.body)) as { password?: string };
      if (body.password !== RIGHT_PASSWORD) {
        server.wrongPasswords += 1;
        return json(401, { detail: "Password is incorrect." });
      }
      return json(200, { message: "Two-factor authentication is off." });
    }
    if (path === "/auth/google/link") return json(401, { detail: "Password is incorrect." });
    if (path === "/auth/login") return json(401, { detail: "Email or password is incorrect." });
    return json(404, { detail: "Not found." });
  };

  return { server, fetch: vi.fn(fetchImpl) as unknown as typeof fetch };
}

/** navigator.locks for tests: one queue per lock name, shared by every client given it. */
function fakeLocks(): NonNullable<ClientEnvironment["locks"]> {
  const queues = new Map<string, Promise<unknown>>();
  const request = (name: string, _options: LockOptions, task: (lock: Lock | null) => unknown) => {
    const previous = queues.get(name) ?? Promise.resolve();
    const run = previous.then(() => task({ name, mode: "exclusive" } as Lock));
    queues.set(
      name,
      run.catch(() => undefined),
    );
    return run;
  };
  return { request } as unknown as NonNullable<ClientEnvironment["locks"]>;
}

function fakeStorage(): NonNullable<ClientEnvironment["storage"]> {
  const values = new Map<string, string>();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => void values.set(key, value),
  };
}

function tab(
  fetchImpl: typeof fetch,
  shared: Partial<ClientEnvironment> = {},
): ReturnType<typeof createApiClient> {
  return createApiClient({ fetch: fetchImpl, now: () => Date.now(), ...shared });
}

// ---------------------------------------------------------------- single-flight refresh

describe("refresh after the access token expired", () => {
  it("sends exactly one refresh for five parallel requests, and all of them succeed", async () => {
    const { server, fetch } = fakeServer();
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });

    const results = await Promise.all(
      Array.from({ length: 5 }, () => client.request("GET", "/auth/me")),
    );

    expect(results.map((result) => result.status)).toEqual([200, 200, 200, 200, 200]);
    expect(server.refreshCalls).toBe(1);
    expect(server.revoked).toBe(false);
  });

  it("sends exactly one refresh across two tabs that share the browser's lock", async () => {
    const { server, fetch } = fakeServer();
    const locks = fakeLocks();
    const storage = fakeStorage();
    const first = tab(fetch, { locks, storage });
    const second = tab(fetch, { locks, storage });

    const results = await Promise.all([
      first.request("GET", "/auth/me"),
      second.request("GET", "/auth/me"),
      first.request("GET", "/scans/x"),
      second.request("GET", "/scans/x"),
    ]);

    expect(results.every((result) => result.status === 200)).toBe(true);
    expect(server.refreshCalls).toBe(1);
    expect(server.revoked).toBe(false);
  });

  it("control: two tabs without the shared lock would send two refreshes and lose the session", async () => {
    // Shows the fake server really detects the race the lock prevents.
    const { server, fetch } = fakeServer();
    const first = tab(fetch, { storage: fakeStorage() });
    const second = tab(fetch, { storage: fakeStorage() });

    await Promise.allSettled([first.request("GET", "/auth/me"), second.request("GET", "/auth/me")]);

    expect(server.refreshCalls).toBe(2);
    expect(server.revoked).toBe(true);
  });

  it("still sends one refresh per tab when the browser has no navigator.locks", async () => {
    const { server, fetch } = fakeServer();
    const client = tab(fetch, { storage: fakeStorage() });

    await Promise.all(Array.from({ length: 4 }, () => client.request("GET", "/auth/me")));

    expect(server.refreshCalls).toBe(1);
  });

  it("does not refresh again when another tab already refreshed after the request was sent", async () => {
    const { server, fetch } = fakeServer();
    const locks = fakeLocks();
    const storage = fakeStorage();
    const first = tab(fetch, { locks, storage });
    const second = tab(fetch, { locks, storage });

    // The second tab's request leaves before the first tab's refresh finishes.
    const slow = second.request("GET", "/auth/me");
    await first.request("GET", "/auth/me");
    await slow;

    expect(server.refreshCalls).toBe(1);
  });

  it("refreshes again later, when the new access token has expired too", async () => {
    const { server, fetch } = fakeServer();
    let clock = 1_000;
    const client = createApiClient({
      fetch,
      locks: fakeLocks(),
      storage: fakeStorage(),
      now: () => clock,
    });

    await client.request("GET", "/auth/me");
    clock += 15 * 60 * 1000;
    server.accessValid = false;
    await client.request("GET", "/auth/me");

    expect(server.refreshCalls).toBe(2);
    expect(server.revoked).toBe(false);
  });

  it("reports an ended session once and does not loop when the refresh is refused", async () => {
    const { server, fetch } = fakeServer();
    server.revoked = true; // for example signed out everywhere from another device
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    const ended = vi.fn();
    client.onSessionEnded(ended);

    await expect(client.request("GET", "/auth/me")).rejects.toMatchObject({ status: 401 });

    expect(server.refreshCalls).toBe(1);
    expect(ended).toHaveBeenCalledTimes(1);
    expect(server.log.filter((entry) => entry.path === "/auth/me")).toHaveLength(1);
  });

  it("never refreshes for a wrong password at sign-in", async () => {
    const { server, fetch } = fakeServer();
    const ended = vi.fn();
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    client.onSessionEnded(ended);

    await expect(authApi(client).login("a@example.com", "wrong password!")).rejects.toThrow(
      "Email or password is incorrect.",
    );

    expect(server.refreshCalls).toBe(0);
    expect(ended).not.toHaveBeenCalled();
  });

  it("never refreshes for a wrong password when linking Google, and sends it once", async () => {
    const { server, fetch } = fakeServer();
    const ended = vi.fn();
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    client.onSessionEnded(ended);

    await expect(authApi(client).googleLink("wrong password!")).rejects.toThrow("Password is incorrect.");

    expect(server.log.map((entry) => entry.path)).toEqual(["/auth/csrf", "/auth/google/link"]);
    expect(ended).not.toHaveBeenCalled();
  });
});

// ---------------------------------------------------------------- 401 that is the call's answer

describe("two-factor settings: a 401 can be the answer, not an expired session (D90)", () => {
  it("a wrong password is reported once: no refresh, not sent again, still signed in", async () => {
    const { server, fetch } = fakeServer();
    server.accessValid = true;
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    const ended = vi.fn();
    client.onSessionEnded(ended);

    await expect(authApi(client).disableTwoFactor("123456", "wrong password!")).rejects.toMatchObject({
      status: 401,
      message: "Password is incorrect.",
    });

    expect(server.refreshCalls).toBe(0);
    expect(server.wrongPasswords).toBe(1); // counted once toward the lockout, not twice
    expect(ended).not.toHaveBeenCalled();
  });

  it("an expired access token is still refreshed once, then the call goes through", async () => {
    const { server, fetch } = fakeServer(); // access token expired
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });

    const result = await authApi(client).disableTwoFactor("123456", RIGHT_PASSWORD);

    expect(result.message).toBe("Two-factor authentication is off.");
    expect(server.refreshCalls).toBe(1);
  });

  it("a wrong password after the refresh is the answer, not a sign-out", async () => {
    const { server, fetch } = fakeServer(); // access token expired
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    const ended = vi.fn();
    client.onSessionEnded(ended);

    await expect(authApi(client).disableTwoFactor("123456", "wrong password!")).rejects.toMatchObject({
      status: 401,
      message: "Password is incorrect.",
    });

    expect(server.refreshCalls).toBe(1);
    expect(server.wrongPasswords).toBe(1);
    expect(ended).not.toHaveBeenCalled();
  });

  it("an ended session is still reported as ended", async () => {
    const { server, fetch } = fakeServer();
    server.revoked = true;
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    const ended = vi.fn();
    client.onSessionEnded(ended);

    await expect(authApi(client).disableTwoFactor("123456", RIGHT_PASSWORD)).rejects.toMatchObject({
      status: 401,
    });

    expect(server.wrongPasswords).toBe(0);
    expect(ended).toHaveBeenCalledTimes(1);
  });
});

// ---------------------------------------------------------------- CSRF

describe("CSRF token", () => {
  it("goes on every POST, never on a GET, and is fetched once", async () => {
    const { server, fetch } = fakeServer();
    server.accessValid = true;
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });

    await client.request("GET", "/auth/me");
    await Promise.all([
      client.request("POST", "/auth/2fa/setup", { body: {} }),
      client.request("POST", "/auth/2fa/setup", { body: {} }),
      client.request("POST", "/auth/2fa/setup", { body: {} }),
    ]);

    expect(server.csrfCalls).toBe(1);
    expect(server.log.find((entry) => entry.path === "/auth/me")?.csrf).toBeNull();
    const posts = server.log.filter((entry) => entry.method === "POST");
    expect(posts.every((entry) => entry.csrf === "csrf-1")).toBe(true);
  });

  it("is fetched again once when the API refuses it", async () => {
    const { server, fetch } = fakeServer();
    server.accessValid = true;
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    await client.request("POST", "/auth/2fa/setup", { body: {} });

    server.csrfValid = "csrf-2"; // for example SESSION_SECRET changed on the server
    const result = await client.request("POST", "/auth/2fa/setup", { body: {} });

    expect(result.status).toBe(200);
    expect(server.csrfCalls).toBe(2);
  });

  it("is sent with the refresh itself", async () => {
    const { server, fetch } = fakeServer();
    const client = tab(fetch, { locks: fakeLocks(), storage: fakeStorage() });
    await client.request("GET", "/auth/me");
    expect(server.log.find((entry) => entry.path === "/auth/refresh")?.csrf).toBe("csrf-1");
  });
});

// ---------------------------------------------------------------- files

describe("downloading a file", () => {
  const withFile = (answer: () => Response) => {
    const { server, fetch } = fakeServer();
    const fetchImpl = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const reply = await fetch(input, init);
      return String(input) === "/scans/x" && reply.ok ? answer() : reply;
    }) as typeof globalThis.fetch;
    return { server, client: tab(fetchImpl, { locks: fakeLocks(), storage: fakeStorage() }) };
  };

  it("refreshes an expired session like any other call, and returns the bytes", async () => {
    const { server, client } = withFile(() => new Response(new Uint8Array([1, 2, 3])));
    expect([...new Uint8Array(await client.download("/scans/x"))]).toEqual([1, 2, 3]);
    expect(server.refreshCalls).toBe(1);
  });

  it("refuses a file that is shorter than announced", async () => {
    const { client } = withFile(() => new Response(new Uint8Array(3), { headers: { "Content-Length": "9" } }));
    await expect(client.download("/scans/x")).rejects.toThrow("The file did not arrive complete.");
  });

  it("gives a large file as a blob, and refuses one that breaks off", async () => {
    const whole = withFile(() => new Response(new Uint8Array([1, 2, 3])));
    expect((await whole.client.downloadBlob("/scans/x")).size).toBe(3);
    expect(whole.server.refreshCalls).toBe(1);
    const broken = withFile(() => {
      const body = new ReadableStream({
        start(stream) {
          stream.enqueue(new Uint8Array(3));
          stream.error(new TypeError("connection lost"));
        },
      });
      return new Response(body); // no Content-Length, like the data export
    });
    await expect(broken.client.downloadBlob("/scans/x")).rejects.toThrow("The file did not arrive complete.");
  });

  it("passes on the API's reason", async () => {
    const { server, client } = withFile(() => new Response());
    server.accessValid = true;
    await expect(client.download("/scans/other")).rejects.toMatchObject({ status: 404, message: "Not found." });
  });
});

// ---------------------------------------------------------------- errors

describe("errors", () => {
  it("cannot reach the server: status 0 with a plain message", async () => {
    const client = tab(vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error = await client.request("GET", "/auth/me").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, message: expect.stringContaining("Cannot reach") });
  });

  it("422: the first field message, without pydantic's prefix, and per-field messages", async () => {
    const response = new Response(
      JSON.stringify({
        detail: [
          { loc: ["body", "password"], msg: "Value error, This password is too common." },
          { loc: ["body", "email"], msg: "value is not a valid email address" },
        ],
      }),
      { status: 422 },
    );
    const error = await errorFromResponse(response);
    expect(error.message).toBe("This password is too common.");
    expect(error.fieldErrors).toEqual({
      password: "This password is too common.",
      email: "value is not a valid email address",
    });
  });

  it("429: keeps the API's text and the Retry-After seconds", async () => {
    const response = new Response(JSON.stringify({ detail: "Too many failed sign-ins." }), {
      status: 429,
      headers: { "Retry-After": "900" },
    });
    const error = await errorFromResponse(response);
    expect(error.message).toBe("Too many failed sign-ins.");
    expect(error.retryAfter).toBe(900);
    expect(waitText(error.retryAfter)).toBe("Try again in 15 minutes.");
    expect(waitText(1)).toBe("Try again in 1 second.");
    expect(waitText(null)).toBe("Try again later.");
  });

  it("a page that is not JSON (proxy error) gets a general message", async () => {
    const error = await errorFromResponse(new Response("<html>Bad gateway</html>", { status: 502 }));
    expect(error.status).toBe(502);
    expect(error.message).toBe("Something went wrong. Try again in a moment.");
  });
});

describe("auth calls", () => {
  it("tell a finished sign-in from one waiting for the code (202)", async () => {
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) =>
      String(input) === "/auth/csrf"
        ? new Response(JSON.stringify({ csrf_token: "t" }), { status: 200 })
        : new Response(JSON.stringify({ code_required: true, detail: "Enter the code." }), {
            status: 202,
          }),
    ) as unknown as typeof fetch;
    const result = await authApi(tab(fetchImpl)).login("a@example.com", "a long password");
    expect(result).toEqual({ kind: "code_required" });
  });

  it("leave the password out for accounts without one, instead of sending null", async () => {
    const bodies: string[] = [];
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      if (String(input) === "/auth/csrf") {
        return new Response(JSON.stringify({ csrf_token: "t" }), { status: 200 });
      }
      bodies.push(String(init.body));
      return new Response(JSON.stringify({ otpauth_uri: "otpauth://x", secret: "S" }), {
        status: 200,
      });
    }) as unknown as typeof fetch;
    await authApi(tab(fetchImpl)).startTwoFactor();
    expect(bodies).toEqual(["{}"]);
  });
});

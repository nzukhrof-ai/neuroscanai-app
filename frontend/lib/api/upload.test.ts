import { describe, expect, it, vi } from "vitest";

import { createApiClient, CSRF_FAILED_DETAIL, SIGN_IN_REQUIRED_DETAIL } from "./client";
import { NETWORK_ERROR } from "./errors";

const FILE = new Blob(["scan bytes"]);

type Answer = { status: number; body?: unknown; headers?: Record<string, string> } | "network error" | "hang";

/** A browser and API for uploads: each XHR gets the next answer; every call is logged in order. */
function setup(answers: Answer[], { refresh = [204], me = 200, lastRefresh = 0 } = {}) {
  const log: string[] = [];
  const sent: { headers: Record<string, string>; body: unknown }[] = [];
  const refreshes = [...refresh];
  const storage = new Map([["ns-auth-last-refresh", String(lastRefresh)]]);
  let csrf = 0;

  const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    log.push(`${init?.method} ${path}`);
    if (path === "/auth/csrf") return Response.json({ csrf_token: `csrf-${++csrf}` });
    if (path === "/auth/refresh") {
      const status = refreshes.shift() ?? 401;
      return status === 204 ? new Response(null, { status }) : Response.json({ detail: "no" }, { status });
    }
    return Response.json({ detail: SIGN_IN_REQUIRED_DETAIL }, { status: me });
  });

  class FakeXhr {
    upload: { onprogress?: (event: unknown) => void; onload?: () => void } = {};
    onload?: () => void;
    onerror?: () => void;
    onabort?: () => void;
    status = 0;
    responseText = "";
    private headers: Record<string, string> = {};
    private answered: Record<string, string> = {};
    open(method: string, path: string) {
      log.push(`${method} ${path}`);
    }
    setRequestHeader(name: string, value: string) {
      this.headers[name] = value;
    }
    getResponseHeader(name: string) {
      return this.answered[name] ?? null;
    }
    abort() {
      log.push("aborted");
      this.onabort?.();
    }
    send(body: unknown) {
      sent.push({ headers: this.headers, body });
      const answer = answers.shift();
      queueMicrotask(() => {
        this.upload.onprogress?.({ loaded: 4 });
        if (answer === "hang" || !answer) return;
        if (answer === "network error") return this.onerror?.();
        this.upload.onprogress?.({ loaded: FILE.size });
        this.upload.onload?.();
        this.status = answer.status;
        this.responseText = JSON.stringify(answer.body ?? {});
        this.answered = answer.headers ?? {};
        this.onload?.();
      });
    }
  }

  const client = createApiClient({
    fetch: fetchImpl as unknown as typeof fetch,
    now: () => 10_000_000,
    storage: { getItem: (key) => storage.get(key) ?? null, setItem: (key, value) => void storage.set(key, value) },
    createXhr: () => new FakeXhr() as unknown as XMLHttpRequest,
  });
  const ended = vi.fn();
  client.onSessionEnded(ended);
  return { client, log, sent, ended };
}

const ACCEPTED = { status: 202, body: { scan_id: "s1", status: "queued" } };

describe("uploading a file", () => {
  it("refreshes the session, then sends the raw file with the CSRF header and reports progress", async () => {
    const { client, log, sent } = setup([ACCEPTED]);
    const progress: number[][] = [];
    const onSent = vi.fn();
    const answer = await client.upload("/scans", FILE, {
      onProgress: (...numbers) => progress.push(numbers),
      onSent,
    });
    expect(answer).toEqual({ status: 202, data: { scan_id: "s1", status: "queued" } });
    expect(log).toEqual(["GET /auth/csrf", "POST /auth/refresh", "POST /scans"]);
    expect(sent[0]?.headers).toEqual({ "Content-Type": "application/octet-stream", "X-CSRF-Token": "csrf-1" });
    expect(sent[0]?.body).toBe(FILE);
    expect(progress).toEqual([[4, 10], [10, 10]]);
    expect(onSent).toHaveBeenCalledOnce();
  });

  it("does not refresh again when any tab did in the last 5 minutes", async () => {
    const recent = setup([ACCEPTED], { lastRefresh: 10_000_000 - 4 * 60_000 });
    await recent.client.upload("/scans", FILE);
    expect(recent.log).not.toContain("POST /auth/refresh");
    const older = setup([ACCEPTED], { lastRefresh: 10_000_000 - 6 * 60_000 });
    await older.client.upload("/scans", FILE);
    expect(older.log).toContain("POST /auth/refresh");
  });

  it("sends nothing when the session has ended, and says so", async () => {
    const { client, sent, ended } = setup([ACCEPTED], { refresh: [401, 401], me: 401 });
    await expect(client.upload("/scans", FILE)).rejects.toMatchObject({ status: 401 });
    expect(sent).toHaveLength(0);
    expect(ended).toHaveBeenCalled();
  });

  it("does not sign out over a refresh that failed for another reason", async () => {
    const { client, sent, ended } = setup([ACCEPTED], { refresh: [503] });
    await client.upload("/scans", FILE);
    expect(sent).toHaveLength(1);
    expect(ended).not.toHaveBeenCalled();
  });

  it("gets a new CSRF token and sends once more when the first was refused", async () => {
    const { client, sent } = setup([{ status: 403, body: { detail: CSRF_FAILED_DETAIL } }, ACCEPTED]);
    await client.upload("/scans", FILE);
    expect(sent.map((call) => call.headers["X-CSRF-Token"])).toEqual(["csrf-1", "csrf-2"]);
  });

  it("passes on the API's refusal with its wait, and a lost connection", async () => {
    const limited = setup([{ status: 429, body: { detail: "Too many." }, headers: { "Retry-After": "90" } }]);
    await expect(limited.client.upload("/scans", FILE)).rejects.toMatchObject({
      status: 429,
      message: "Too many.",
      retryAfter: 90,
    });
    const lost = setup(["network error"]);
    await expect(lost.client.upload("/scans", FILE)).rejects.toMatchObject({ status: 0, message: NETWORK_ERROR });
  });

  it("stops sending when cancelled, and never starts when cancelled before", async () => {
    const { client, log } = setup(["hang"]);
    const controller = new AbortController();
    const upload = client.upload("/scans", FILE, { signal: controller.signal, onProgress: () => controller.abort() });
    await expect(upload).rejects.toMatchObject({ name: "AbortError" });
    expect(log.at(-1)).toBe("aborted");

    const early = setup([ACCEPTED]);
    await expect(early.client.upload("/scans", FILE, { signal: AbortSignal.abort() })).rejects.toMatchObject({
      name: "AbortError",
    });
    expect(early.sent).toHaveLength(0);
  });
});

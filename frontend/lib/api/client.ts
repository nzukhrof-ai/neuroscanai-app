// The one way the page talks to the API. Every call goes through `request`, which:
// - sends the session cookies (same address as the API, D75) and never reads a token itself;
// - adds the X-CSRF-Token header to every POST, PUT, PATCH and DELETE (D29), fetching the token
//   once, and fetching it again once if the API refuses it;
// - refreshes an expired session at most once at a time, across every tab (D27, D32).
//
// Why the refresh is single-flight: a refresh token works once. If two refreshes sent the same
// token, the API would see a copy being used and end the whole session (reuse detection, no
// grace window). So:
//   1. A request that gets 401 asks `ensureRefreshed(sentAt)`, where sentAt is when it was sent.
//   2. That takes a lock shared by all tabs of this site (navigator.locks); everyone else waits.
//   3. With the lock held, it checks when the last successful refresh happened (kept in
//      localStorage, shared by the tabs; only a time, never a token). If that was after sentAt,
//      the request simply failed with an access token that has since been replaced: no refresh,
//      just retry. Otherwise it sends the one refresh.
//   4. The request is retried once. A second 401 means the session really ended.
// Refreshes therefore never overlap, and each one carries the newest refresh cookie.

import { ApiError, DOWNLOAD_CUT_OFF, errorFromResponse, NETWORK_ERROR } from "./errors";
import { postFile, type PostFileOptions } from "./post-file";

export const CSRF_FAILED_DETAIL = "Missing or invalid security token. Reload the page and try again.";
/** The API's 401 when the access token is missing, expired or its session has ended. */
export const SIGN_IN_REQUIRED_DETAIL = "Sign in to continue.";
const REFRESH_LOCK = "ns-auth-refresh";
const LAST_REFRESH_KEY = "ns-auth-last-refresh";
/** An upload starts with a session refreshed at most this long ago (the access token lasts 15 min). */
const FRESH_FOR_UPLOAD_MS = 5 * 60 * 1000;

export type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface RequestOptions {
  body?: unknown;
  /**
   * Refresh the session and retry once when the reply is 401 (default true). Off for calls where
   * 401 means "wrong password or code" or "this step expired", not "access token expired".
   * "session": signed-in calls whose own answer can also be 401 (the two-factor settings: wrong
   * password or code). Refresh only when the 401 is the API's "sign in" answer; any other 401 is
   * the call's result and is never sent again (a resent password would count twice, D90).
   */
  refresh?: boolean | "session";
  /** Stops the call, for example when the user leaves the page. */
  signal?: AbortSignal;
}

export interface ApiResponse<T> {
  status: number;
  data: T;
}

/** The parts of the browser the client uses; tests pass fakes. */
export interface ClientEnvironment {
  fetch: typeof fetch;
  /** Cross-tab lock. Undefined where the browser has none: then the lock is per tab only. */
  locks?: Pick<LockManager, "request">;
  /** Shared between tabs (localStorage). Undefined or failing storage is tolerated. */
  storage?: Pick<Storage, "getItem" | "setItem">;
  now: () => number;
  /** For uploads, which need progress. Default: the browser's own. */
  createXhr?: () => XMLHttpRequest;
}

export interface ApiClient {
  request<T>(method: Method, path: string, options?: RequestOptions): Promise<ApiResponse<T>>;
  /**
   * POST a file as the raw body, with progress and cancel. The session is refreshed first: a 401
   * after sending 500 MB would mean sending it all again.
   */
  upload<T>(path: string, file: Blob, options?: PostFileOptions): Promise<ApiResponse<T>>;
  /** GET a file (a scan's image or mask), complete or not at all. */
  download(path: string, signal?: AbortSignal): Promise<ArrayBuffer>;
  /**
   * The same for a file that is only saved and can be very large: the browser may keep it on disk.
   * With a body it is a POST, whose 401 can also mean a wrong password or code (refresh: "session").
   */
  downloadBlob(path: string, body?: unknown): Promise<Blob>;
  /** Called when a signed-in call finds the session has ended (refresh refused). */
  onSessionEnded(listener: () => void): () => void;
  /** Forget the cached CSRF token (it does not change at sign-in, D29, so this is rarely needed). */
  resetCsrf(): void;
}

const UNSAFE: ReadonlySet<Method> = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export function createApiClient(env: ClientEnvironment): ApiClient {
  let csrfToken: Promise<string> | null = null;
  let lastRefreshInTab = 0;
  let localQueue: Promise<unknown> = Promise.resolve();
  const sessionEndedListeners = new Set<() => void>();

  async function send(path: string, init: RequestInit): Promise<Response> {
    try {
      return await env.fetch(path, { ...init, credentials: "same-origin", cache: "no-store" });
    } catch {
      throw new ApiError(0, NETWORK_ERROR);
    }
  }

  function getCsrf(): Promise<string> {
    csrfToken ??= (async () => {
      const response = await send("/auth/csrf", { method: "GET" });
      if (!response.ok) throw await errorFromResponse(response);
      const body = (await response.json()) as { csrf_token?: unknown };
      if (typeof body.csrf_token !== "string") throw new ApiError(response.status, NETWORK_ERROR);
      return body.csrf_token;
    })().catch((error: unknown) => {
      csrfToken = null; // try again next time
      throw error;
    });
    return csrfToken;
  }

  async function sendWithCsrf(
    method: Method,
    path: string,
    body: unknown,
    signal?: AbortSignal,
  ): Promise<Response> {
    const headers: Record<string, string> = {};
    const init: RequestInit = { method, headers, signal };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    if (!UNSAFE.has(method)) return send(path, init);

    headers["X-CSRF-Token"] = await getCsrf();
    const response = await send(path, init);
    if (response.status === 403 && (await isCsrfRefusal(response))) {
      csrfToken = null; // for example SESSION_SECRET changed: get a new token, try once more
      headers["X-CSRF-Token"] = await getCsrf();
      return send(path, init);
    }
    return response;
  }

  function readLastRefresh(): number {
    let shared = 0;
    try {
      shared = Number(env.storage?.getItem(LAST_REFRESH_KEY) ?? 0) || 0;
    } catch {
      // storage blocked: this tab's own record still works
    }
    return Math.max(shared, lastRefreshInTab);
  }

  function recordRefresh(at: number): void {
    lastRefreshInTab = at;
    try {
      env.storage?.setItem(LAST_REFRESH_KEY, String(at));
    } catch {
      // ignore
    }
  }

  function withLock<T>(task: () => Promise<T>): Promise<T> {
    if (env.locks) {
      return env.locks.request(REFRESH_LOCK, { mode: "exclusive" }, task) as Promise<T>;
    }
    const run = localQueue.then(task, task);
    localQueue = run.catch(() => undefined);
    return run;
  }

  /** True when the session was refreshed after `sentAt` (by this call or anyone else). */
  function ensureRefreshed(sentAt: number): Promise<boolean> {
    return withLock(async () => {
      if (readLastRefresh() > sentAt) return true;
      const response = await sendWithCsrf("POST", "/auth/refresh", undefined);
      if (response.status === 204) {
        recordRefresh(env.now());
        return true;
      }
      return false;
    });
  }

  /** Sends a call and refreshes an expired session once. The answer may still be an error. */
  async function exchange(method: Method, path: string, options: RequestOptions): Promise<Response> {
    const sentAt = env.now();
    let response = await sendWithCsrf(method, path, options.body, options.signal);

    const onlySession = options.refresh === "session";
    /** A 401 that means "not signed in" (for "session" calls, only the API's own text). */
    const signedOut = async (reply: Response) =>
      reply.status === 401 && (!onlySession || (await hasDetail(reply, SIGN_IN_REQUIRED_DETAIL)));

    if (options.refresh !== false && (await signedOut(response))) {
      const refreshed = await ensureRefreshed(sentAt);
      if (refreshed) response = await sendWithCsrf(method, path, options.body, options.signal);
      if (!refreshed || (await signedOut(response))) {
        for (const listener of sessionEndedListeners) listener();
      }
    }

    return response;
  }

  async function request<T>(
    method: Method,
    path: string,
    options: RequestOptions = {},
  ): Promise<ApiResponse<T>> {
    return answerOf<T>(await exchange(method, path, options));
  }

  async function fetchFile<T>(
    path: string,
    read: (response: Response) => Promise<T>,
    sizeOf: (file: T) => number,
    options: RequestOptions,
  ): Promise<T> {
    const response = await exchange(options.body === undefined ? "GET" : "POST", path, options);
    if (!response.ok) throw await errorFromResponse(response);
    let file: T;
    try {
      file = await read(response);
    } catch {
      throw new ApiError(0, DOWNLOAD_CUT_OFF);
    }
    // The API breaks the reply off when a stored file turns out to be damaged (D95). Browsers
    // report that themselves; this also covers a proxy that would hide it.
    const expected = response.headers.get("Content-Length");
    if (expected !== null && Number(expected) !== sizeOf(file)) {
      throw new ApiError(0, DOWNLOAD_CUT_OFF);
    }
    return file;
  }

  const download = (path: string, signal?: AbortSignal) =>
    fetchFile(path, (response) => response.arrayBuffer(), (bytes) => bytes.byteLength, { signal });
  const downloadBlob = (path: string, body?: unknown) =>
    fetchFile(path, (response) => response.blob(), (blob) => blob.size, {
      body,
      refresh: body === undefined ? true : "session",
    });

  async function upload<T>(
    path: string,
    file: Blob,
    options: PostFileOptions = {},
  ): Promise<ApiResponse<T>> {
    if (!(await ensureRefreshed(env.now() - FRESH_FOR_UPLOAD_MS))) {
      // Not always the end of the session (the API may have been unreachable for a moment). This
      // call finds out: it reports an ended session as usual, and throws when the API is down.
      await request("GET", "/auth/me");
    }
    const send = async () => {
      const headers = {
        "Content-Type": "application/octet-stream",
        "X-CSRF-Token": await getCsrf(),
      };
      const xhr = env.createXhr?.() ?? new XMLHttpRequest();
      return postFile(xhr, path, headers, file, options);
    };
    let response = await send();
    if (response.status === 403 && (await isCsrfRefusal(response))) {
      csrfToken = null;
      response = await send();
    }
    if (response.status === 401) {
      for (const listener of sessionEndedListeners) listener();
    }
    return answerOf<T>(response);
  }

  async function answerOf<T>(response: Response): Promise<ApiResponse<T>> {
    if (!response.ok) throw await errorFromResponse(response);
    if (response.status === 204) return { status: 204, data: undefined as T };
    try {
      return { status: response.status, data: (await response.json()) as T };
    } catch {
      return { status: response.status, data: undefined as T };
    }
  }

  return {
    request,
    upload,
    download,
    downloadBlob,
    onSessionEnded(listener) {
      sessionEndedListeners.add(listener);
      return () => sessionEndedListeners.delete(listener);
    },
    resetCsrf() {
      csrfToken = null;
    },
  };
}

/** Whether the reply's `detail` is exactly this text (the body stays readable). */
async function hasDetail(response: Response, detail: string): Promise<boolean> {
  try {
    const body = (await response.clone().json()) as { detail?: unknown };
    return body.detail === detail;
  } catch {
    return false;
  }
}

function isCsrfRefusal(response: Response): Promise<boolean> {
  return hasDetail(response, CSRF_FAILED_DETAIL);
}

function browserEnvironment(): ClientEnvironment {
  const hasWindow = typeof window !== "undefined";
  let storage: ClientEnvironment["storage"];
  try {
    storage = hasWindow ? window.localStorage : undefined;
  } catch {
    storage = undefined;
  }
  return {
    fetch: (...args) => fetch(...args),
    locks: hasWindow && "locks" in navigator ? navigator.locks : undefined,
    storage,
    now: () => Date.now(),
  };
}

let browserClient: ApiClient | null = null;

/** The client for this tab (created on first use, in the browser only). */
export function apiClient(): ApiClient {
  browserClient ??= createApiClient(browserEnvironment());
  return browserClient;
}

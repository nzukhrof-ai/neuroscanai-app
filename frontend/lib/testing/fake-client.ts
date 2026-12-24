// For component tests: an ApiClient whose answers come from handlers, recording every call.

import type { ApiClient, ApiResponse, Method, RequestOptions } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type { PostFileOptions } from "@/lib/api/post-file";

export type Handler = (body: unknown) => unknown;

/**
 * Each "METHOD /path" answers with its handler's value (status 200), or the handler's throw.
 * A handler may return `{ status, data }` for another status (for example 202). Without a
 * handler, `GET /auth/me` answers 401 (signed out) and anything else fails the test.
 */
export function fakeApi(handlers: Record<string, Handler>) {
  const calls: { call: string; body: unknown; options: RequestOptions | undefined }[] = [];
  const client: ApiClient = {
    async request<T>(method: Method, path: string, options?: RequestOptions) {
      const call = `${method} ${path}`;
      calls.push({ call, body: options?.body, options });
      const handler =
        handlers[call] ??
        (call === "GET /auth/me"
          ? () => {
              throw new ApiError(401, "Sign in first.");
            }
          : undefined);
      if (!handler) throw new Error(`unexpected call ${call}`);
      const value = handler(options?.body);
      if (value && typeof value === "object" && "status" in value && "data" in value) {
        return value as ApiResponse<T>;
      }
      return { status: 200, data: value as T };
    },
    /** Like any other call: handler "POST /path" (or "PUT /path"), whose body is the file. */
    async upload<T>(path: string, file: Blob, options?: PostFileOptions) {
      return client.request<T>(options?.method ?? "POST", path, { body: file });
    },
    /** Like any other call: handler "GET /path", whose answer is the file. */
    async download(path: string) {
      return (await client.request<ArrayBuffer>("GET", path)).data;
    },
    async downloadBlob(path: string, body?: unknown) {
      return (await client.request<Blob>(body === undefined ? "GET" : "POST", path, { body })).data;
    },
    onSessionEnded: () => () => undefined,
    resetCsrf() {},
  };
  const sent = (call: string) => calls.filter((entry) => entry.call === call);
  return { client, calls, sent };
}

/** A handler that fails like the API does. */
export function refuse(status: number, detail: string): Handler {
  return () => {
    throw new ApiError(status, detail);
  };
}

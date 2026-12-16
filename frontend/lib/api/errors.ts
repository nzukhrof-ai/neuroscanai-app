// What the page gets when an API call does not succeed. `message` can always be shown as it is:
// the API writes its `detail` texts for users (docs/api.md), and the few texts made here follow
// DESIGN.md (what happened, what to do).

export const NETWORK_ERROR = "Cannot reach the server. Check your connection and try again.";
export const UNEXPECTED_ERROR = "Something went wrong. Try again in a moment.";
export const DOWNLOAD_CUT_OFF = "The file did not arrive complete. Try again.";
export const SESSION_ENDED = "Your session has ended. Sign in again.";

export class ApiError extends Error {
  /** HTTP status; 0 when the server could not be reached. */
  readonly status: number;
  /** Per-field messages from a 422 reply, keyed by field name (for example "password"). */
  readonly fieldErrors: Readonly<Record<string, string>>;
  /** Seconds to wait, from the Retry-After header of a 429 or 503 reply. */
  readonly retryAfter: number | null;

  constructor(
    status: number,
    message: string,
    options: { fieldErrors?: Record<string, string>; retryAfter?: number | null } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fieldErrors = options.fieldErrors ?? {};
    this.retryAfter = options.retryAfter ?? null;
  }
}

interface ValidationItem {
  loc?: unknown;
  msg?: unknown;
}

/** Pydantic prefixes its messages ("Value error, ..."); users do not need that. */
function cleanMessage(msg: string): string {
  return msg.replace(/^(Value|Assertion) error, /, "");
}

/** Builds an ApiError from a failed response. Never throws. */
export async function errorFromResponse(response: Response): Promise<ApiError> {
  let detail: unknown = null;
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail;
  } catch {
    // not JSON (for example a proxy error page): fall back to a general message
  }
  const retryHeader = response.headers.get("Retry-After");
  const retryAfter = retryHeader !== null && /^\d+$/.test(retryHeader) ? Number(retryHeader) : null;

  if (typeof detail === "string" && detail.length > 0) {
    return new ApiError(response.status, detail, { retryAfter });
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const fieldErrors: Record<string, string> = {};
    for (const item of detail as ValidationItem[]) {
      const loc = Array.isArray(item.loc) ? item.loc : [];
      const field = loc.length > 0 ? String(loc[loc.length - 1]) : "";
      if (typeof item.msg === "string" && field && !(field in fieldErrors)) {
        fieldErrors[field] = cleanMessage(item.msg);
      }
    }
    const first = Object.values(fieldErrors)[0] ?? "Check the highlighted fields and try again.";
    return new ApiError(response.status, first, { fieldErrors, retryAfter });
  }
  if (response.status === 429) {
    return new ApiError(429, "Too many attempts. Wait a moment and try again.", { retryAfter });
  }
  return new ApiError(response.status, UNEXPECTED_ERROR, { retryAfter });
}

/** What to tell the user about any failed call, with the wait after a rate limit (429). */
export function problemText(error: unknown): string {
  if (!(error instanceof ApiError)) return UNEXPECTED_ERROR;
  if (error.status !== 429 || error.retryAfter === null) return error.message;
  return `${error.message} ${waitText(error.retryAfter)}`;
}

/** "Try again in 3 minutes." from a Retry-After value. */
export function waitText(seconds: number | null): string {
  if (seconds === null || seconds <= 0) return "Try again later.";
  if (seconds < 60) return `Try again in ${seconds} ${seconds === 1 ? "second" : "seconds"}.`;
  const minutes = Math.ceil(seconds / 60);
  return `Try again in ${minutes} ${minutes === 1 ? "minute" : "minutes"}.`;
}

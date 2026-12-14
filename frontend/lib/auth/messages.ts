// Texts for the sign-in pages that do not come from the API.

import { ApiError, UNEXPECTED_ERROR, waitText } from "@/lib/api/errors";

/** `/sign-in?error=<code>` after Google (docs/api.md). Unknown codes get the general text. */
const GOOGLE_ERRORS: Record<string, string> = {
  google_cancelled: "Sign in with Google was cancelled.",
  google_expired: "Sign in with Google took too long or was already used. Start again.",
  google_failed: "Google could not be reached or its answer could not be checked. Try again.",
  google_email_not_verified:
    "Google has not confirmed this email address. Confirm it with Google, or sign in with your password.",
  google_other_account: "This account is linked to a different Google account.",
  google_cannot_link: "This Google account cannot be linked to an account here.",
};

export function googleErrorText(code: string | null): string | null {
  if (!code || !code.startsWith("google_")) return null;
  return GOOGLE_ERRORS[code] ?? "Sign in with Google did not work. Try again.";
}

/** One line for a failed call; a lock or rate limit adds how long to wait. */
export function errorText(error: unknown): string {
  if (!(error instanceof ApiError)) return UNEXPECTED_ERROR;
  if (error.status === 429) return `${error.message} ${waitText(error.retryAfter)}`.trim();
  return error.message;
}

/** The API's 403 at sign-in when the email address is not confirmed yet. */
export function isUnconfirmedEmail(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403 && /confirm your email/i.test(error.message);
}

// The address just used at sign-up, so the "check your email" page can show it and fill the
// resend form. Kept in memory only (never in storage): after a reload the form is simply empty.
let pendingEmail: string | null = null;

export function rememberPendingEmail(email: string): void {
  pendingEmail = email;
}

export function pendingEmailAddress(): string | null {
  return pendingEmail;
}

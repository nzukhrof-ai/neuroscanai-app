import { afterEach, describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api/errors";

import { takeLinkToken } from "./link-token";
import { errorText, googleErrorText, isUnconfirmedEmail } from "./messages";

// Built in code so that no key-shaped string sits in the source (gitleaks); 43 URL-safe characters.
const TOKEN = "synthetic-link".padEnd(43, "x");

afterEach(() => window.history.replaceState(null, "", "/"));

describe("email link token", () => {
  it("is read from after # and removed from the address bar", () => {
    window.history.replaceState(null, "", `/verify-email?x=1#token=${TOKEN}`);
    expect(takeLinkToken()).toBe(TOKEN);
    expect(window.location.hash).toBe("");
    expect(window.location.pathname + window.location.search).toBe("/verify-email?x=1");
  });

  it("refuses a missing or malformed token", () => {
    window.history.replaceState(null, "", "/verify-email");
    expect(takeLinkToken()).toBeNull();
    window.history.replaceState(null, "", "/verify-email#token=<script>");
    expect(takeLinkToken()).toBeNull();
    expect(window.location.hash).toBe("");
  });
});

describe("messages", () => {
  it("explains each Google error code, and unknown ones generally", () => {
    expect(googleErrorText("google_cancelled")).toBe("Sign in with Google was cancelled.");
    expect(googleErrorText("google_new_thing")).toBe("Sign in with Google did not work. Try again.");
    expect(googleErrorText("something_else")).toBeNull();
    expect(googleErrorText(null)).toBeNull();
  });

  it("adds how long to wait to a lock", () => {
    const locked = new ApiError(429, "The account is locked.", { retryAfter: 900 });
    expect(errorText(locked)).toBe("The account is locked. Try again in 15 minutes.");
    expect(errorText(new Error("boom"))).toBe("Something went wrong. Try again in a moment.");
  });

  it("recognises the unconfirmed-email refusal", () => {
    const refusal = new ApiError(
      403,
      "Confirm your email address before signing in. You can ask for a new link.",
    );
    expect(isUnconfirmedEmail(refusal)).toBe(true);
    expect(isUnconfirmedEmail(new ApiError(403, "Missing or invalid security token."))).toBe(false);
  });
});

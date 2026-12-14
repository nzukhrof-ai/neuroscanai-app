"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import type { GooglePending } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/errors";

import { errorText } from "./messages";
import { useAuthApi } from "./use-auth-api";

/** Where each step after Google lives (docs/api.md, the callback's redirects). */
export const GOOGLE_STEP_PATHS: Record<GooglePending["kind"], string> = {
  link: "/sign-in/google/link",
  sign_up: "/sign-up/google",
};

export type GoogleStep =
  | { state: "loading" }
  | { state: "ready"; email: string }
  /** The step's cookie is gone or older than 10 minutes: start again with Google. */
  | { state: "expired"; message: string }
  | { state: "failed"; message: string };

/** The API's 401 for a missing or expired step (pending, link and sign-up all send it). */
export function isGoogleStepExpired(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401 && /start again/i.test(error.message);
}

/**
 * Asks the API which step this browser is in, and for which email. If it is the other step
 * (someone opened the wrong page), the browser is sent to the right one.
 */
export function useGooglePending(kind: GooglePending["kind"]): [GoogleStep, (step: GoogleStep) => void] {
  const auth = useAuthApi();
  const router = useRouter();
  const [step, setStep] = useState<GoogleStep>({ state: "loading" });

  useEffect(() => {
    let current = true;
    auth.googlePending().then(
      (pending) => {
        if (!current) return;
        if (pending.kind !== kind) router.replace(GOOGLE_STEP_PATHS[pending.kind]);
        else setStep({ state: "ready", email: pending.email });
      },
      (error: unknown) => {
        if (!current) return;
        if (error instanceof ApiError && error.status === 401) {
          setStep({ state: "expired", message: error.message });
        } else {
          setStep({ state: "failed", message: errorText(error) });
        }
      },
    );
    return () => {
      current = false;
    };
  }, [auth, kind, router]);

  return [step, setStep];
}

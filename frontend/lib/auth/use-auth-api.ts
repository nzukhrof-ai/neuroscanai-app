"use client";

import { useMemo } from "react";

import { authApi } from "@/lib/api/auth";
import { useSession } from "@/lib/session/session-provider";

/** The account calls, on the session's API client (so tests can pass a fake one). */
export function useAuthApi() {
  const { client } = useSession();
  return useMemo(() => authApi(client), [client]);
}

/** Shows a "still working" line when a call runs longer than a few seconds. */
export const SLOW_AFTER_MS = 3000;

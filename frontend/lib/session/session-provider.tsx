"use client";

// Who is signed in, for every page. The answer always comes from the API (GET /auth/me): the
// session lives in HttpOnly cookies the page cannot read, and after Google the first page load
// carries no Strict cookies at all (docs/api.md), so the check runs in the browser.
// This only decides what the page shows; the API protects the data on every call.
//
// Tabs keep each other informed over a BroadcastChannel: signing out in one tab signs out the
// others' screens, and signing in reloads them.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { authApi, type OwnerProof, type User } from "@/lib/api/auth";
import { apiClient, type ApiClient } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

export type SessionStatus = "loading" | "signed_in" | "signed_out" | "unavailable";

/** Why the user is signed out, when they did not simply sign out. */
export type SignedOutReason = "session_ended" | "idle" | "account_deleted" | null;

export interface SessionValue {
  status: SessionStatus;
  user: User | null;
  reason: SignedOutReason;
  /** The message when status is "unavailable" (server unreachable, 503). */
  problem: string | null;
  /** Call after a successful sign-in step that returned the user. */
  signedIn(user: User): void;
  /** Ask the API again (after 2FA changes, or to retry when unavailable). */
  reload(): Promise<void>;
  signOut(): Promise<void>;
  /** After 30 minutes without activity (D251): this page is signed out also when the server cannot be told. */
  signOutIdle(): Promise<void>;
  signOutEverywhere(): Promise<void>;
  /** Deletes the account for good and signs out every tab. Throws when the API refuses. */
  deleteAccount(proof: OwnerProof): Promise<void>;
  /** The API client of this session, for pages' own calls (tests pass a fake one). */
  client: ApiClient;
}

const SessionContext = createContext<SessionValue | null>(null);
export const AUTH_CHANNEL = "ns-auth";

type AuthMessage = { type: "signed-in" } | { type: "signed-out"; reason?: "idle" };

interface State {
  status: SessionStatus;
  user: User | null;
  reason: SignedOutReason;
  problem: string | null;
}

export function SessionProvider({
  children,
  client,
}: {
  children: ReactNode;
  /** Tests pass their own client. */
  client?: ApiClient;
}) {
  const api = useMemo(() => client ?? apiClient(), [client]);
  const auth = useMemo(() => authApi(api), [api]);
  const [state, setState] = useState<State>({
    status: "loading",
    user: null,
    reason: null,
    problem: null,
  });
  const channel = useRef<BroadcastChannel | null>(null);

  const broadcast = useCallback((message: AuthMessage) => {
    channel.current?.postMessage(message);
  }, []);

  /** Apply the answer of GET /auth/me. */
  const settle = useCallback(
    (answer: Promise<User>) =>
      answer.then(
        (user) => setState({ status: "signed_in", user, reason: null, problem: null }),
        (error: unknown) => {
          if (error instanceof ApiError && error.status === 401) {
            setState((previous) => ({
              status: "signed_out",
              user: null,
              reason: previous.status === "signed_in" ? "session_ended" : previous.reason,
              problem: null,
            }));
          } else {
            const problem = error instanceof ApiError ? error.message : String(error);
            setState((previous) => ({ ...previous, status: "unavailable", problem }));
          }
        },
      ),
    [],
  );

  const reload = useCallback(() => settle(auth.me()), [auth, settle]);

  useEffect(() => {
    void settle(auth.me());
  }, [auth, settle]);

  // A signed-in call found the session gone (refresh refused): show the sign-in page.
  useEffect(
    () =>
      api.onSessionEnded(() => {
        setState((previous) =>
          previous.status === "signed_in"
            ? { status: "signed_out", user: null, reason: "session_ended", problem: null }
            : previous,
        );
      }),
    [api],
  );

  useEffect(() => {
    if (typeof BroadcastChannel === "undefined") return;
    const current = new BroadcastChannel(AUTH_CHANNEL);
    channel.current = current;
    current.onmessage = (event: MessageEvent<AuthMessage>) => {
      if (event.data?.type === "signed-out") {
        setState({ status: "signed_out", user: null, reason: event.data.reason ?? null, problem: null });
      } else if (event.data?.type === "signed-in") {
        void reload();
      }
    };
    return () => {
      channel.current = null;
      current.close();
    };
  }, [reload]);

  const signedIn = useCallback(
    (user: User) => {
      setState({ status: "signed_in", user, reason: null, problem: null });
      broadcast({ type: "signed-in" });
    },
    [broadcast],
  );

  const signOut = useCallback(async () => {
    await auth.logout();
    setState({ status: "signed_out", user: null, reason: null, problem: null });
    broadcast({ type: "signed-out" });
  }, [auth, broadcast]);

  const signOutIdle = useCallback(async () => {
    // The server ends an idle session by itself two minutes later, if this does not reach it.
    await auth.logout().catch(() => undefined);
    setState({ status: "signed_out", user: null, reason: "idle", problem: null });
    broadcast({ type: "signed-out", reason: "idle" });
  }, [auth, broadcast]);

  const signOutEverywhere = useCallback(async () => {
    await auth.logoutEverywhere();
    setState({ status: "signed_out", user: null, reason: null, problem: null });
    broadcast({ type: "signed-out" });
  }, [auth, broadcast]);

  const deleteAccount = useCallback(
    async (proof: OwnerProof) => {
      await auth.deleteAccount(proof);
      setState({ status: "signed_out", user: null, reason: "account_deleted", problem: null });
      broadcast({ type: "signed-out" });
    },
    [auth, broadcast],
  );

  const value = useMemo<SessionValue>(
    () => ({ ...state, signedIn, reload, signOut, signOutIdle, signOutEverywhere, deleteAccount, client: api }),
    [state, signedIn, reload, signOut, signOutIdle, signOutEverywhere, deleteAccount, api],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const value = useContext(SessionContext);
  if (!value) throw new Error("useSession must be used inside <SessionProvider>");
  return value;
}

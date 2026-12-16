import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ApiClient, ApiResponse, Method } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";

import { RedirectWhenSignedIn, RequireSession } from "./guards";
import { AUTH_CHANNEL, SessionProvider, useSession } from "./session-provider";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));

const USER = {
  id: "u1",
  email: "clinician@example.com",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
};

/** An ApiClient whose /auth/me answer the test controls. */
function fakeClient(me: () => Promise<unknown>) {
  const ended = new Set<() => void>();
  const calls: string[] = [];
  const client: ApiClient = {
    async request<T>(method: Method, path: string) {
      calls.push(`${method} ${path}`);
      if (path === "/auth/me") return { status: 200, data: (await me()) as T } as ApiResponse<T>;
      return { status: 204, data: undefined as T };
    },
    onSessionEnded(listener) {
      ended.add(listener);
      return () => ended.delete(listener);
    },
    upload: () => Promise.reject(new Error("no uploads here")),
    download: () => Promise.reject(new Error("no downloads here")),
    downloadBlob: () => Promise.reject(new Error("no downloads here")),
    resetCsrf() {},
  };
  return { client, calls, endSession: () => ended.forEach((listener) => listener()) };
}

function Status() {
  const { status, user, reason, signOut } = useSession();
  return (
    <div>
      <p data-testid="status">{status}</p>
      <p data-testid="email">{user?.email ?? ""}</p>
      <p data-testid="reason">{reason ?? ""}</p>
      <button onClick={() => void signOut()}>Sign out</button>
    </div>
  );
}

beforeEach(() => {
  window.history.replaceState(null, "", "/history?page=2");
});

afterEach(() => {
  cleanup();
  replace.mockReset();
});

describe("session", () => {
  it("is signed in when the API knows the user", async () => {
    const { client } = fakeClient(async () => USER);
    render(
      <SessionProvider client={client}>
        <Status />
      </SessionProvider>,
    );
    expect(screen.getByTestId("status").textContent).toBe("loading");
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_in"));
    expect(screen.getByTestId("email").textContent).toBe(USER.email);
  });

  it("is signed out on 401, and unavailable when the server cannot be reached", async () => {
    const signedOut = fakeClient(async () => {
      throw new ApiError(401, "Sign in first.");
    });
    const { unmount } = render(
      <SessionProvider client={signedOut.client}>
        <Status />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_out"));
    expect(screen.getByTestId("reason").textContent).toBe("");
    unmount();

    const down = fakeClient(async () => {
      throw new ApiError(0, "Cannot reach the server.");
    });
    render(
      <SessionProvider client={down.client}>
        <Status />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("unavailable"));
  });

  it("an ended session signs the page out with a reason", async () => {
    const { client, endSession } = fakeClient(async () => USER);
    render(
      <SessionProvider client={client}>
        <Status />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_in"));
    act(() => endSession());
    expect(screen.getByTestId("status").textContent).toBe("signed_out");
    expect(screen.getByTestId("reason").textContent).toBe("session_ended");
  });

  it("signing out in another tab signs this one out too", async () => {
    const { client } = fakeClient(async () => USER);
    render(
      <SessionProvider client={client}>
        <Status />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_in"));

    const otherTab = new BroadcastChannel(AUTH_CHANNEL);
    otherTab.postMessage({ type: "signed-out" });
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_out"));
    otherTab.close();
  });

  it("signing out here calls the API, then tells the other tabs", async () => {
    const { client, calls } = fakeClient(async () => USER);
    const otherTab = new BroadcastChannel(AUTH_CHANNEL);
    const heard: unknown[] = [];
    otherTab.onmessage = (event) => heard.push(event.data);
    render(
      <SessionProvider client={client}>
        <Status />
      </SessionProvider>,
    );
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_in"));

    act(() => screen.getByRole("button", { name: "Sign out" }).click());
    await waitFor(() => expect(screen.getByTestId("status").textContent).toBe("signed_out"));
    expect(calls).toContain("POST /auth/logout");
    await waitFor(() => expect(heard).toContainEqual({ type: "signed-out" }));
    otherTab.close();
  });
});

describe("guards", () => {
  it("send a signed-out visitor to sign-in, coming back to this page afterwards", async () => {
    const { client } = fakeClient(async () => {
      throw new ApiError(401, "Sign in first.");
    });
    render(
      <SessionProvider client={client}>
        <RequireSession>
          <p>Private page</p>
        </RequireSession>
      </SessionProvider>,
    );
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/sign-in?next=%2Fhistory%3Fpage%3D2"));
    expect(screen.queryByText("Private page")).toBeNull();
  });

  it("after an ended session, say so on the sign-in page", async () => {
    const { client, endSession } = fakeClient(async () => USER);
    render(
      <SessionProvider client={client}>
        <RequireSession>
          <p>Private page</p>
        </RequireSession>
      </SessionProvider>,
    );
    await screen.findByText("Private page");
    act(() => endSession());
    await waitFor(() =>
      expect(replace).toHaveBeenCalledWith(
        "/sign-in?next=%2Fhistory%3Fpage%3D2&reason=session_ended",
      ),
    );
  });

  it("show a retry when the server is not answering", async () => {
    const { client } = fakeClient(async () => {
      throw new ApiError(503, "The service is busy. Try again shortly.");
    });
    render(
      <SessionProvider client={client}>
        <RequireSession>
          <p>Private page</p>
        </RequireSession>
      </SessionProvider>,
    );
    expect((await screen.findByRole("alert")).textContent).toContain("The service is busy.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeDefined();
  });

  it("send someone already signed in from sign-in on to a safe next page", async () => {
    window.history.replaceState(null, "", "/sign-in?next=//evil.example");
    const { client } = fakeClient(async () => USER);
    render(
      <SessionProvider client={client}>
        <RedirectWhenSignedIn>
          <p>Sign-in form</p>
        </RedirectWhenSignedIn>
      </SessionProvider>,
    );
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/"));
  });
});

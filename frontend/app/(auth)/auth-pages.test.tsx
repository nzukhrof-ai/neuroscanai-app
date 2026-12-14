import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { User } from "@/lib/api/auth";
import type { ApiClient, ApiResponse, Method, RequestOptions } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import { RedirectWhenSignedIn } from "@/lib/session/guards";
import { SessionProvider } from "@/lib/session/session-provider";

import { CheckEmail } from "./check-email/check-email";
import { ForgotPasswordForm } from "./forgot-password/forgot-password-form";
import PrivacyPage from "./privacy/page";
import { ResetPasswordForm } from "./reset-password/reset-password-form";
import { CodeForm } from "./sign-in/code/code-form";
import { codeStepPath, SignInForm } from "./sign-in/sign-in-form";
import { SignUpForm } from "./sign-up/sign-up-form";
import { VerifyEmail } from "./verify-email/verify-email";

const router = { replace: vi.fn(), push: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/" }));

const USER: User = {
  id: "u1",
  email: "clinician@example.com",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
};
// Synthetic values, built so that no key-shaped string sits in the source (gitleaks), as in the
// backend's tests. The link value has the shape of a real one: 43 URL-safe characters.
const TOKEN = "synthetic-link".padEnd(43, "x");
const STRONG_PHRASE = ["glacier", "violin", "tundra", "41"].join("-");
const OTHER_PHRASE = ["zebra", "kettle", "orbit", "plume"].join(" ");

type Handler = (body: unknown) => unknown;

/** A fake API: each "METHOD /path" answers with a handler's value (status 200) or its throw. */
function fakeApi(handlers: Record<string, Handler>) {
  const calls: { call: string; body: unknown }[] = [];
  const client: ApiClient = {
    async request<T>(method: Method, path: string, options?: RequestOptions) {
      const call = `${method} ${path}`;
      calls.push({ call, body: options?.body });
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
    onSessionEnded: () => () => undefined,
    resetCsrf() {},
  };
  const sent = (call: string) => calls.filter((entry) => entry.call === call);
  return { client, calls, sent };
}

function renderWith(client: ApiClient, page: ReactNode) {
  return render(<SessionProvider client={client}>{page}</SessionProvider>);
}

function type(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function submit(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

beforeEach(() => {
  window.history.replaceState(null, "", "/");
});

afterEach(() => {
  cleanup();
  router.replace.mockReset();
  router.push.mockReset();
});

describe("sign in", () => {
  function renderSignIn(handlers: Record<string, Handler>, props: Partial<Parameters<typeof SignInForm>[0]> = {}) {
    const api = fakeApi(handlers);
    renderWith(
      api.client,
      <RedirectWhenSignedIn>
        <SignInForm next={null} sessionEnded={false} googleError={null} {...props} />
      </RedirectWhenSignedIn>,
    );
    return api;
  }

  it("asks for both fields before calling the API", () => {
    const { sent } = renderSignIn({});
    submit("Sign in");
    expect(screen.getByText("Enter your email address.")).toBeDefined();
    expect(screen.getByText("Enter your password.")).toBeDefined();
    expect(sent("POST /auth/login")).toHaveLength(0);
  });

  it("signs in and goes on to the page asked for", async () => {
    window.history.replaceState(null, "", "/sign-in?next=%2Fhistory");
    const { sent } = renderSignIn({ "POST /auth/login": () => USER });
    type("Email", " clinician@example.com ");
    type("Password", "correct horse battery staple");
    submit("Sign in");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/history"));
    expect(sent("POST /auth/login")[0]!.body).toEqual({
      email: "clinician@example.com",
      password: "correct horse battery staple",
    });
  });

  it("goes to the code step when the account has two-factor on", async () => {
    renderSignIn(
      { "POST /auth/login": () => ({ status: 202, data: { code_required: true } }) },
      { next: "/history" },
    );
    type("Email", "clinician@example.com");
    type("Password", "correct horse battery staple");
    submit("Sign in");
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/sign-in/code?next=%2Fhistory"));
    expect(codeStepPath("//evil.example")).toBe("/sign-in/code");
  });

  it("shows the API's message, with a new-link offer for an unconfirmed address", async () => {
    renderSignIn({
      "POST /auth/login": () => {
        throw new ApiError(403, "Confirm your email address before signing in. You can ask for a new link.");
      },
    });
    type("Email", "clinician@example.com");
    type("Password", "correct horse battery staple");
    submit("Sign in");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Confirm your email address");
    expect(within(alert).getByRole("link", { name: "Get a new link" }).getAttribute("href")).toBe("/check-email");
  });

  it("says how long a lock lasts", async () => {
    renderSignIn({
      "POST /auth/login": () => {
        throw new ApiError(429, "Too many failed sign-ins. The account is locked.", { retryAfter: 1800 });
      },
    });
    type("Email", "clinician@example.com");
    type("Password", "wrong password here");
    submit("Sign in");
    expect((await screen.findByRole("alert")).textContent).toContain("Try again in 30 minutes.");
  });

  it("explains an ended session and a failed Google sign-in", () => {
    renderSignIn({}, { sessionEnded: true, googleError: "google_cancelled" });
    expect(screen.getByText("Your session has ended. Sign in again.")).toBeDefined();
    expect(screen.getByText("Sign in with Google was cancelled.")).toBeDefined();
    expect(screen.getByRole("link", { name: "Sign in with Google" }).getAttribute("href")).toBe(
      "/auth/google/start",
    );
  });
});

describe("code step", () => {
  it("signs in with the code", async () => {
    window.history.replaceState(null, "", "/sign-in/code?next=%2Fsettings");
    const api = fakeApi({ "POST /auth/login/2fa": () => USER });
    renderWith(
      api.client,
      <RedirectWhenSignedIn>
        <CodeForm />
      </RedirectWhenSignedIn>,
    );
    type("Code", " 123456 ");
    submit("Verify");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/settings"));
    expect(api.sent("POST /auth/login/2fa")[0]!.body).toEqual({ code: "123456" });
  });

  it("sends the user back to the password step when the challenge has ended", async () => {
    const api = fakeApi({
      "POST /auth/login/2fa": () => {
        throw new ApiError(401, "The sign-in has expired. Sign in again with your email and password.");
      },
    });
    renderWith(api.client, <CodeForm />);
    type("Code", "123456");
    submit("Verify");
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByRole("link", { name: "Sign in again" }).getAttribute("href")).toBe("/sign-in");
    expect(screen.getByRole("button", { name: "Verify" }).hasAttribute("disabled")).toBe(true);
  });

  it("keeps the step open after a wrong code", async () => {
    const api = fakeApi({
      "POST /auth/login/2fa": () => {
        throw new ApiError(401, "The code is incorrect. Check the time on your phone and try again.");
      },
    });
    renderWith(api.client, <CodeForm />);
    type("Code", "000000");
    submit("Verify");
    expect((await screen.findByRole("alert")).textContent).toContain("The code is incorrect.");
    expect(screen.getByRole("button", { name: "Verify" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("sign up", () => {
  it("needs consent and a long enough password before calling the API", async () => {
    const api = fakeApi({});
    renderWith(api.client, <SignUpForm />);
    type("Email", "new@example.com");
    type("Password", "short");
    submit("Create account");
    expect(screen.getByText("Use at least 12 characters.")).toBeDefined();
    expect(screen.getByText("Agree to the privacy notice to create an account.")).toBeDefined();
    expect(api.sent("POST /auth/register")).toHaveLength(0);
  });

  it("registers with the chosen role and consent, then shows the check-email page", async () => {
    const api = fakeApi({
      "POST /auth/register": () => ({ message: "Check your email." }),
    });
    renderWith(api.client, <SignUpForm />);
    type("Email", "new@example.com");
    type("Password", STRONG_PHRASE);
    fireEvent.click(screen.getByRole("radio", { name: /Researcher/ }));
    fireEvent.click(screen.getByRole("checkbox"));
    expect(screen.getByRole("link", { name: "privacy notice" }).getAttribute("href")).toBe("/privacy");
    submit("Create account");
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/check-email"));
    expect(api.sent("POST /auth/register")[0]!.body).toEqual({
      email: "new@example.com",
      password: STRONG_PHRASE,
      role: "researcher",
      consent: true,
    });

    cleanup();
    renderWith(fakeApi({}).client, <CheckEmail />);
    expect(screen.getByText("new@example.com")).toBeDefined();
    expect((screen.getByLabelText("Email") as HTMLInputElement).value).toBe("new@example.com");
  });

  it("shows the server's verdict under the field it is about", async () => {
    const api = fakeApi({
      "POST /auth/register": () => {
        throw new ApiError(422, "too common", { fieldErrors: { password: "This password is too common." } });
      },
    });
    renderWith(api.client, <SignUpForm />);
    type("Email", "new@example.com");
    type("Password", OTHER_PHRASE);
    fireEvent.click(screen.getByRole("checkbox"));
    submit("Create account");
    expect(await screen.findByText("This password is too common.")).toBeDefined();
    expect(screen.getByLabelText("Password").getAttribute("aria-invalid")).toBe("true");
  });

  it("shows the strength meter's verdict as the user types", async () => {
    renderWith(fakeApi({}).client, <SignUpForm />);
    type("Email", "new@example.com");
    type("Password", "password123456");
    expect(await screen.findByText("Too easy to guess. Try a longer phrase.")).toBeDefined();
    type("Password", STRONG_PHRASE);
    expect(await screen.findByText(/^(Good|Strong) password\.$/)).toBeDefined();
  });
});

describe("check email", () => {
  it("sends a new link and shows the API's answer", async () => {
    const api = fakeApi({
      "POST /auth/resend-verification": () => ({ message: "Check your email. If the address can be used, we sent a link to it." }),
    });
    renderWith(api.client, <CheckEmail />);
    type("Email", "someone@example.com");
    submit("Send a new link");
    expect(await screen.findByText(/we sent a link to it/)).toBeDefined();
    expect(api.sent("POST /auth/resend-verification")[0]!.body).toEqual({ email: "someone@example.com" });
  });
});

describe("verify email", () => {
  it("sends the token from the link once and confirms", async () => {
    window.history.replaceState(null, "", `/verify-email#token=${TOKEN}`);
    const api = fakeApi({ "POST /auth/verify-email": () => ({ message: "ok" }) });
    renderWith(api.client, <VerifyEmail />);
    expect(await screen.findByRole("heading", { name: "Email confirmed" })).toBeDefined();
    expect(api.sent("POST /auth/verify-email")).toEqual([
      { call: "POST /auth/verify-email", body: { token: TOKEN } },
    ]);
    expect(window.location.hash).toBe("");
  });

  it("explains a refused or missing link", async () => {
    window.history.replaceState(null, "", `/verify-email#token=${TOKEN}`);
    const refused = fakeApi({
      "POST /auth/verify-email": () => {
        throw new ApiError(400, "This link is invalid or has expired. Ask for a new one.");
      },
    });
    renderWith(refused.client, <VerifyEmail />);
    expect((await screen.findByRole("alert")).textContent).toContain("invalid or has expired");
    cleanup();

    window.history.replaceState(null, "", "/verify-email");
    const none = fakeApi({});
    renderWith(none.client, <VerifyEmail />);
    expect((await screen.findByRole("alert")).textContent).toContain("This link is incomplete.");
    expect(none.sent("POST /auth/verify-email")).toHaveLength(0);
  });
});

describe("forgot and reset password", () => {
  it("asks for a reset link and shows the same answer for every address", async () => {
    const api = fakeApi({
      "POST /auth/password-reset/request": () => ({ message: "If an account exists, we sent an email." }),
    });
    renderWith(api.client, <ForgotPasswordForm />);
    type("Email", "anyone@example.com");
    submit("Send reset link");
    expect(await screen.findByText("If an account exists, we sent an email.")).toBeDefined();
  });

  it("changes the password with the token from the link", async () => {
    window.history.replaceState(null, "", `/reset-password#token=${TOKEN}`);
    const api = fakeApi({
      "POST /auth/password-reset/confirm": () => ({
        message: "Password changed. Sign in with your new password.",
      }),
    });
    renderWith(api.client, <ResetPasswordForm />);
    await waitFor(() => expect(screen.getByLabelText("New password").hasAttribute("disabled")).toBe(false));
    expect(window.location.hash).toBe("");
    type("New password", STRONG_PHRASE);
    submit("Change password");
    expect(await screen.findByRole("heading", { name: "Password changed" })).toBeDefined();
    expect(api.sent("POST /auth/password-reset/confirm")[0]!.body).toEqual({
      token: TOKEN,
      password: STRONG_PHRASE,
    });
    // The session is asked again: the reset ended every session.
    expect(api.sent("GET /auth/me").length).toBeGreaterThanOrEqual(2);
  });

  it("keeps the link for another try after a refused password", async () => {
    window.history.replaceState(null, "", `/reset-password#token=${TOKEN}`);
    let attempt = 0;
    const api = fakeApi({
      "POST /auth/password-reset/confirm": () => {
        attempt += 1;
        if (attempt === 1) {
          throw new ApiError(422, "x", { fieldErrors: { password: "This password is too easy to guess." } });
        }
        return { message: "Password changed. Sign in with your new password." };
      },
    });
    renderWith(api.client, <ResetPasswordForm />);
    await waitFor(() => expect(screen.getByLabelText("New password").hasAttribute("disabled")).toBe(false));
    type("New password", OTHER_PHRASE);
    submit("Change password");
    expect(await screen.findByText("This password is too easy to guess.")).toBeDefined();
    await act(async () => submit("Change password"));
    expect(await screen.findByRole("heading", { name: "Password changed" })).toBeDefined();
  });

  it("offers a new link when the link is refused", async () => {
    window.history.replaceState(null, "", "/reset-password");
    renderWith(fakeApi({}).client, <ResetPasswordForm />);
    expect((await screen.findByRole("alert")).textContent).toContain("This link is incomplete.");
    expect(screen.getByRole("link", { name: "Ask for a new link" }).getAttribute("href")).toBe("/forgot-password");
  });
});

describe("privacy notice", () => {
  it("covers what is kept, the security log, where data goes and cookies", () => {
    render(<PrivacyPage />);
    for (const heading of ["What we keep about you", "Scans and results", "Security log", "Where your data goes", "Cookies"]) {
      expect(screen.getByRole("heading", { name: heading })).toBeDefined();
    }
    expect(screen.getByText(/no analytics, trackers or advertising/i)).toBeDefined();
  });
});

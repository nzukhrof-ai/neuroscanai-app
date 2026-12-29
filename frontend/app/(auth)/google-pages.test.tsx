import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { User } from "@/lib/api/auth";
import { RedirectWhenSignedIn } from "@/lib/session/guards";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { GoogleLinkForm } from "./sign-in/google/link/link-form";
import { GoogleFinishSignUpForm } from "./sign-up/google/finish-sign-up-form";

const router = { replace: vi.fn(), push: vi.fn() };
vi.mock("next/navigation", () => ({ useRouter: () => router, usePathname: () => "/" }));

const EMAIL = "clinician@example.com";
const PASSWORD = ["glacier", "violin", "tundra", "41"].join("-");
const START_AGAIN = "This step has expired. Start again with Sign in with Google.";
const USER: User = { id: "u1", email: EMAIL, full_name: null, role: "clinician", two_factor_enabled: false, has_password: true, photo_changed_at: null, suggest_two_factor: false };

function renderPage(handlers: Record<string, Handler>, page: ReactNode) {
  const api = fakeApi(handlers);
  render(
    <SessionProvider client={api.client}>
      <RedirectWhenSignedIn>{page}</RedirectWhenSignedIn>
    </SessionProvider>,
  );
  return api;
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

afterEach(() => {
  cleanup();
  router.replace.mockReset();
  router.push.mockReset();
});

describe("link Google to an existing account", () => {
  const pending = () => ({ kind: "link", email: EMAIL });

  it("shows which account, asks for its password once, then signs in", async () => {
    const api = renderPage(
      { "GET /auth/google/pending": pending, "POST /auth/google/link": () => USER },
      <GoogleLinkForm />,
    );
    expect(await screen.findByRole("heading", { name: "Link your Google account" })).toBeDefined();
    expect(screen.getByText(EMAIL)).toBeDefined();
    expect((screen.getByLabelText("Email") as HTMLInputElement).readOnly).toBe(true);

    click("Link and sign in");
    expect(screen.getByText("Enter the password of your account.")).toBeDefined();
    expect(api.sent("POST /auth/google/link")).toHaveLength(0);

    fireEvent.change(screen.getByLabelText("Password"), { target: { value: PASSWORD } });
    click("Link and sign in");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(api.sent("POST /auth/google/link")[0]).toMatchObject({
      body: { password: PASSWORD },
      options: { refresh: false },
    });
  });

  it("goes to the code step when the account has two-factor on", async () => {
    renderPage(
      {
        "GET /auth/google/pending": pending,
        "POST /auth/google/link": () => ({ status: 202, data: { code_required: true } }),
      },
      <GoogleLinkForm />,
    );
    await screen.findByLabelText("Password");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: PASSWORD } });
    click("Link and sign in");
    await waitFor(() => expect(router.push).toHaveBeenCalledWith("/sign-in/code"));
  });

  it("a wrong password is shown and the form stays", async () => {
    renderPage(
      { "GET /auth/google/pending": pending, "POST /auth/google/link": refuse(401, "Password is incorrect.") },
      <GoogleLinkForm />,
    );
    await screen.findByLabelText("Password");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "not it at all" } });
    click("Link and sign in");
    expect(await screen.findByText("Password is incorrect.")).toBeDefined();
    expect(screen.getByLabelText("Password")).toBeDefined();
    expect(screen.getByRole("link", { name: "Reset it" }).getAttribute("href")).toBe("/forgot-password");
  });

  it("an expired step offers to start again with Google", async () => {
    renderPage({ "GET /auth/google/pending": refuse(401, START_AGAIN) }, <GoogleLinkForm />);
    expect(await screen.findByText(START_AGAIN)).toBeDefined();
    expect(screen.getByRole("link", { name: "Sign in with Google" }).getAttribute("href")).toBe(
      "/auth/google/start",
    );
    expect(screen.queryByLabelText("Password")).toBeNull();
  });

  it("the step expiring while typing closes the form", async () => {
    renderPage(
      { "GET /auth/google/pending": pending, "POST /auth/google/link": refuse(401, START_AGAIN) },
      <GoogleLinkForm />,
    );
    await screen.findByLabelText("Password");
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: PASSWORD } });
    click("Link and sign in");
    expect(await screen.findByText(START_AGAIN)).toBeDefined();
    expect(screen.queryByLabelText("Password")).toBeNull();
  });

  it("the other step is sent to its own page", async () => {
    renderPage({ "GET /auth/google/pending": () => ({ kind: "sign_up", email: EMAIL }) }, <GoogleLinkForm />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/sign-up/google"));
  });
});

describe("finish sign-up after Google", () => {
  const pending = () => ({ kind: "sign_up", email: EMAIL });

  it("needs consent, sends the role, then signs in", async () => {
    const api = renderPage(
      {
        "GET /auth/google/pending": pending,
        "POST /auth/google/sign-up": () => ({ ...USER, role: "researcher", has_password: false }),
      },
      <GoogleFinishSignUpForm />,
    );
    expect(await screen.findByRole("heading", { name: "Finish creating your account" })).toBeDefined();
    expect(screen.getByText(EMAIL)).toBeDefined();

    click("Create account");
    expect(screen.getByText("Agree to the privacy notice to create an account.")).toBeDefined();
    expect(api.sent("POST /auth/google/sign-up")).toHaveLength(0);

    fireEvent.click(screen.getByRole("radio", { name: /Researcher/ }));
    fireEvent.click(screen.getByRole("checkbox"));
    click("Create account");
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/"));
    expect(api.sent("POST /auth/google/sign-up")[0]!.body).toEqual({ role: "researcher", consent: true });
  });

  it("the address taken in the meantime: says so and points to sign-in", async () => {
    renderPage(
      {
        "GET /auth/google/pending": pending,
        "POST /auth/google/sign-up": refuse(
          409,
          "An account with this email address was just created. Sign in instead.",
        ),
      },
      <GoogleFinishSignUpForm />,
    );
    await screen.findByRole("checkbox");
    fireEvent.click(screen.getByRole("checkbox"));
    click("Create account");
    expect(await screen.findByText(/was just created/)).toBeDefined();
    expect(screen.getByRole("link", { name: "Sign in" }).getAttribute("href")).toBe("/sign-in");
    expect((screen.getByRole("button", { name: "Create account" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("an expired step offers to start again", async () => {
    renderPage({ "GET /auth/google/pending": refuse(401, START_AGAIN) }, <GoogleFinishSignUpForm />);
    expect(await screen.findByText(START_AGAIN)).toBeDefined();
    expect(screen.getByRole("link", { name: "Sign in with Google" })).toBeDefined();
  });

  it("the link step is sent to its own page", async () => {
    renderPage({ "GET /auth/google/pending": () => ({ kind: "link", email: EMAIL }) }, <GoogleFinishSignUpForm />);
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/sign-in/google/link"));
  });
});

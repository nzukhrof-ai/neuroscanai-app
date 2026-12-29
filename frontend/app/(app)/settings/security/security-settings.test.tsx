import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { User } from "@/lib/api/auth";
import { SessionProvider } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import { recoveryCodesText } from "./recovery-codes";
import { SecuritySettings } from "./security-settings";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/settings/security",
}));

// Synthetic values only (gitleaks): a secret of the real shape and recovery codes of the real form.
const SECRET = "SYNTHETIC".padEnd(32, "A");
const OTPAUTH = `otpauth://totp/NeuroScanAI:clinician%40example.com?secret=${SECRET}&issuer=NeuroScanAI`;
const CODES = Array.from({ length: 10 }, (_, i) => `AAAA-BBBB-CCCC-${String(i).padStart(4, "0")}`);
const SAVE = "Save these recovery codes somewhere safe. Each works once if you lose your phone. They are shown only now.";
const PASSWORD = ["glacier", "violin", "tundra", "41"].join("-");

let user: User;

function base(overrides: Partial<User> = {}): User {
  return {
    id: "u1",
    email: "clinician@example.com",
    full_name: null,
    role: "clinician",
    two_factor_enabled: false,
    has_password: true,
    photo_changed_at: null, suggest_two_factor: false,
    ...overrides,
  };
}

async function renderPage(handlers: Record<string, Handler> = {}) {
  const api = fakeApi({ "GET /auth/me": () => user, "GET /auth/2fa/devices": () => ({ count: 0 }), ...handlers });
  render(
    <SessionProvider client={api.client}>
      <SecuritySettings />
    </SessionProvider>,
  );
  await screen.findByRole("heading", { level: 2, name: "Two-factor authentication" });
  return api;
}

function type(label: string | RegExp, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole("button", { name }));
}

beforeEach(() => {
  user = base();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("changing the password (D243)", () => {
  const RESET = "POST /auth/password-reset/request";

  it("sends the reset email to the account's own address, once", async () => {
    const api = await renderPage({ [RESET]: () => ({ message: "If an account exists, we sent an email." }) });
    click("Change password");
    expect(await screen.findByText(/Check clinician@example\.com for the link\. It works once/)).toBeDefined();
    expect(api.sent(RESET).map(({ body }) => body)).toEqual([{ email: "clinician@example.com" }]);
    expect(screen.queryByRole("button", { name: "Change password" })).toBeNull();
  });

  it("says when it was not sent, and can be tried again; without a password it sets one", async () => {
    user = base({ has_password: false });
    await renderPage({ [RESET]: refuse(429, "Too many requests.") });
    click("Set a password");
    expect((await screen.findByRole("alert")).textContent).toContain("The email was not sent.");
    expect(screen.getByRole("button", { name: "Set a password" })).toBeDefined();
  });
});

describe("turning on the authenticator app", () => {
  it("password, QR code and key, a code, then the recovery codes once", async () => {
    const api = await renderPage({
      "POST /auth/2fa/setup": () => ({ otpauth_uri: OTPAUTH, secret: SECRET }),
      "POST /auth/2fa/confirm": () => {
        user = base({ two_factor_enabled: true });
        return { recovery_codes: CODES, detail: SAVE };
      },
    });
    expect(screen.getByText("Off")).toBeDefined();

    click("Turn on");
    click("Continue");
    expect(screen.getByText("Enter your password.")).toBeDefined();
    expect(api.sent("POST /auth/2fa/setup")).toHaveLength(0);

    type("Current password", PASSWORD);
    click("Continue");
    const qr = await screen.findByRole("img", { name: "QR code for your authenticator app" });
    expect(qr.tagName.toLowerCase()).toBe("svg");
    expect(api.sent("POST /auth/2fa/setup")[0]).toMatchObject({
      body: { password: PASSWORD },
      options: { refresh: "session" },
    });
    // The key for typing in by hand, in groups of four.
    expect(screen.getByLabelText("Setup key").textContent).toBe("SYNT HETI CAAA AAAA AAAA AAAA AAAA AAAA");

    type("6-digit code", "12345");
    click("Turn on");
    expect(screen.getByText("Enter the 6-digit code from the app.")).toBeDefined();
    type("6-digit code", "123 456");
    click("Turn on");

    const list = await screen.findByRole("list", { name: "Recovery codes" });
    expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual(CODES);
    expect(api.sent("POST /auth/2fa/confirm")[0]!.body).toEqual({ code: "123456" });
    expect(screen.getByText(SAVE)).toBeDefined();
    expect(screen.getByText("Two-factor authentication is on. Your other sessions were signed out.")).toBeDefined();

    // Done only after "I have saved these codes".
    const done = screen.getByRole("button", { name: "Done" }) as HTMLButtonElement;
    expect(done.disabled).toBe(true);
    fireEvent.click(screen.getByRole("checkbox", { name: "I have saved these codes somewhere safe" }));
    expect(done.disabled).toBe(false);
    fireEvent.click(done);

    expect(screen.queryByRole("list", { name: "Recovery codes" })).toBeNull();
    await waitFor(() => expect(screen.getByText("On")).toBeDefined());
    expect(screen.getByRole("button", { name: "New recovery codes" })).toBeDefined();
  });

  it("a wrong password is shown and the form stays", async () => {
    await renderPage({ "POST /auth/2fa/setup": refuse(401, "Password is incorrect.") });
    click("Turn on");
    type("Current password", "not the password");
    click("Continue");
    expect(await screen.findByText("Password is incorrect.")).toBeDefined();
    expect(screen.getByLabelText("Current password")).toBeDefined();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("a wrong code is shown and the QR code stays", async () => {
    await renderPage({
      "POST /auth/2fa/setup": () => ({ otpauth_uri: OTPAUTH, secret: SECRET }),
      "POST /auth/2fa/confirm": refuse(401, "The code is incorrect. Check the time on your phone and try again."),
    });
    click("Turn on");
    type("Current password", PASSWORD);
    click("Continue");
    await screen.findByRole("img");
    type("6-digit code", "000000");
    click("Turn on");
    expect(await screen.findByText(/The code is incorrect/)).toBeDefined();
    expect(screen.getByRole("img")).toBeDefined();
  });

  it("accounts without a password: no password field; an old sign-in offers to sign in again", async () => {
    user = base({ has_password: false });
    const api = await renderPage({
      "POST /auth/2fa/setup": refuse(403, "For your security, sign in again before changing two-factor settings."),
      "POST /auth/logout": () => undefined,
    });
    click("Turn on");
    expect(screen.queryByLabelText("Current password")).toBeNull();
    click("Continue");
    expect(await screen.findByText(/For your security, sign in again/)).toBeDefined();
    expect(api.sent("POST /auth/2fa/setup")[0]!.body).toEqual({ password: undefined });

    click("Sign in again");
    await waitFor(() => expect(api.sent("POST /auth/logout")).toHaveLength(1));
  });

  it("cancel goes back without calling the API", async () => {
    const api = await renderPage();
    click("Turn on");
    click("Cancel");
    expect(screen.getByRole("button", { name: "Turn on" })).toBeDefined();
    expect(api.calls.filter((entry) => entry.call.startsWith("POST"))).toHaveLength(0);
  });
});

describe("when the app is on", () => {
  beforeEach(() => {
    user = base({ two_factor_enabled: true });
  });

  it("turning off needs the password and a code", async () => {
    const api = await renderPage({
      "POST /auth/2fa/disable": () => {
        user = base({ two_factor_enabled: false });
        return { message: "Two-factor authentication is off." };
      },
    });
    click("Turn off");
    const dialog = screen.getByRole("dialog", { name: "Turn off two-factor authentication?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    expect(within(dialog).getByText("Enter your password.")).toBeDefined();
    expect(within(dialog).getByText("Enter a code from the app, or a recovery code.")).toBeDefined();

    type("Current password", PASSWORD);
    type("Code", " aaaa-bbbb-cccc-0001 ");
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));

    expect(
      await screen.findByText("Two-factor authentication is off. Your other sessions were signed out."),
    ).toBeDefined();
    expect(api.sent("POST /auth/2fa/disable")[0]).toMatchObject({
      body: { password: PASSWORD, code: "aaaa-bbbb-cccc-0001" },
      options: { refresh: "session" },
    });
    await waitFor(() => expect(screen.getByRole("button", { name: "Turn on" })).toBeDefined());
  });

  it("a wrong code keeps the dialog open with the API's message", async () => {
    await renderPage({
      "POST /auth/2fa/disable": refuse(401, "The code is incorrect. Check the time on your phone and try again."),
    });
    click("Turn off");
    type("Current password", PASSWORD);
    type("Code", "000000");
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Turn off" }));
    expect(await within(dialog).findByText(/The code is incorrect/)).toBeDefined();
  });

  it("new recovery codes are shown once, like at setup", async () => {
    const api = await renderPage({
      "POST /auth/2fa/recovery-codes": () => ({ recovery_codes: CODES, detail: SAVE }),
    });
    click("New recovery codes");
    type("Current password", PASSWORD);
    type("Code", "123456");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Make new codes" }));
    const list = await screen.findByRole("list", { name: "Recovery codes" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(10);
    expect(api.sent("POST /auth/2fa/recovery-codes")[0]!.body).toEqual({ password: PASSWORD, code: "123456" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("admins cannot turn it off", async () => {
    user = base({ role: "admin", two_factor_enabled: true });
    await renderPage();
    expect(screen.queryByRole("button", { name: "Turn off" })).toBeNull();
    expect(screen.getByText("Admin accounts must keep two-factor authentication on.")).toBeDefined();
  });
});

describe("recovery codes: copy and download", () => {
  async function showCodes() {
    user = base({ two_factor_enabled: true });
    await renderPage({ "POST /auth/2fa/recovery-codes": () => ({ recovery_codes: CODES, detail: SAVE }) });
    click("New recovery codes");
    type("Current password", PASSWORD);
    type("Code", "123456");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Make new codes" }));
    await screen.findByRole("list", { name: "Recovery codes" });
  }

  it("copies one code per line", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    await showCodes();
    click("Copy codes");
    expect(await screen.findByText("Copied.")).toBeDefined();
    expect(writeText).toHaveBeenCalledWith(CODES.join("\n"));
  });

  it("downloads a text file with the account and the codes", async () => {
    let blob: Blob | null = null;
    URL.createObjectURL = vi.fn((value: Blob) => {
      blob = value;
      return "blob:codes";
    });
    URL.revokeObjectURL = vi.fn();
    const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    await showCodes();
    click("Download as text file");
    expect(clicked).toHaveBeenCalledTimes(1);
    const text = await (blob as unknown as Blob).text();
    expect(text).toContain("Account: clinician@example.com");
    for (const code of CODES) expect(text).toContain(code);
  });

  it("the file says what the codes are for", () => {
    const text = recoveryCodesText(CODES.slice(0, 2), "a@example.com", new Date("2026-12-15T10:00:00Z"));
    expect(text).toBe(
      [
        "NeuroScanAI recovery codes",
        "Account: a@example.com",
        "Created: 2026-12-15",
        "",
        "Each code works once, in place of the code from your authenticator app.",
        "Making new codes stops these from working.",
        "",
        CODES[0],
        CODES[1],
        "",
      ].join("\n"),
    );
  });
});

describe("sessions", () => {
  it("sign out of all devices asks first", async () => {
    const api = await renderPage({ "POST /auth/logout-all": () => undefined });
    click("Sign out of all devices");
    const dialog = screen.getByRole("dialog", { name: "Sign out of all devices?" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Sign out everywhere" }));
    await waitFor(() => expect(api.sent("POST /auth/logout-all")).toHaveLength(1));
  });
});

describe("remembered devices (D252)", () => {
  const LIST = "GET /auth/2fa/devices";
  const FORGET = "DELETE /auth/2fa/devices";

  it("shows how many there are and forgets them all", async () => {
    user = base({ two_factor_enabled: true });
    const api = await renderPage({ [LIST]: () => ({ count: 2 }), [FORGET]: () => undefined });
    expect(await screen.findByText(/^2 devices sign in without a code/)).toBeDefined();
    click("Forget all devices");
    expect(await screen.findByText(/All devices are forgotten/)).toBeDefined();
    expect(api.sent(FORGET)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Forget all devices" })).toBeNull();
  });

  it("says when it failed, and can be tried again", async () => {
    user = base({ two_factor_enabled: true });
    await renderPage({ [LIST]: () => ({ count: 1 }), [FORGET]: refuse(500, "Something went wrong.") });
    expect(await screen.findByText(/^1 device signs in without a code/)).toBeDefined();
    click("Forget all devices");
    expect(await screen.findByText(/The devices were not forgotten/)).toBeDefined();
    expect(screen.getByRole("button", { name: "Forget all devices" })).toBeDefined();
  });

  it("is not there for admins, nor without two-factor", async () => {
    const api = await renderPage();
    expect(api.sent(LIST)).toHaveLength(0);
    cleanup();
    user = base({ role: "admin", two_factor_enabled: true });
    const admin = await renderPage();
    expect(admin.sent(LIST)).toHaveLength(0);
  });
});

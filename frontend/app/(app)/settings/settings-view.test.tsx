import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppShell } from "@/components/app-shell/app-shell";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";
import { ThemeChoiceProvider } from "@/lib/theme-choice";

import type { SettingsCard } from "./cards";
import { SettingsView } from "./settings-view";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  usePathname: () => "/settings",
}));

const USER = { id: "u1", email: "clinician@example.com", full_name: null, role: "clinician", two_factor_enabled: false, has_password: true, photo_changed_at: null, suggest_two_factor: false };

function WhenSignedIn({ card }: { card?: SettingsCard }) {
  const { user } = useSession();
  return user ? (
    <ThemeChoiceProvider initial="light">
      <AppShell>
        <SettingsView card={card} />
      </AppShell>
    </ThemeChoiceProvider>
  ) : null;
}

async function open(card?: SettingsCard, handlers: Record<string, Handler> = {}, user = USER) {
  const api = fakeApi({ "GET /auth/me": () => user, ...handlers });
  render(
    <SessionProvider client={api.client}>
      <WhenSignedIn card={card} />
    </SessionProvider>,
  );
  await screen.findByRole("heading", { level: 1, name: "Settings" });
  return api;
}

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/");
  document.documentElement.removeAttribute("data-theme");
  document.cookie = "__Host-ns_theme=; Max-Age=0; Path=/";
});

describe("the settings page", () => {
  it("has every section on one page, your name first", async () => {
    await open();
    expect(screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent)).toEqual([
      "Your profile", "Two-factor authentication", "Password", "Sessions", "Theme", "Download your data", "Delete your account",
    ]);
    expect(document.activeElement).toBe(document.body);
  });

  it.each([
    ["profile", "Your profile"],
    ["security", "Two-factor authentication"],
    ["data", "Download your data"],
  ] as const)("an older address puts the focus on its card: %s", async (card, name) => {
    await open(card);
    expect(document.activeElement).toBe(screen.getByRole("region", { name }));
  });

  it("an address can name a card itself, but nothing else on the page", async () => {
    window.history.replaceState(null, "", "/settings/data#delete-account");
    await open("data");
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "Delete your account" }));
    cleanup();
    window.history.replaceState(null, "", "/settings/data#main");
    await open("data");
    expect(document.activeElement).toBe(screen.getByRole("region", { name: "Download your data" }));
  });

  it("the theme here and in the account menu are one choice", async () => {
    await open();
    const pressed = () => ["System", "Light", "Dark"].filter((name) => screen.getByRole("button", { name, hidden: true }).getAttribute("aria-pressed") === "true");
    expect(pressed()).toEqual(["Light"]);
    fireEvent.click(screen.getByRole("button", { name: "Dark" }));
    expect(pressed()).toEqual(["Dark"]);
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");

    fireEvent.pointerDown(screen.getByRole("button", { name: "Account menu" }), { button: 0, ctrlKey: false });
    expect((await screen.findByRole("menuitemradio", { name: "Dark" })).getAttribute("aria-checked")).toBe("true");
    fireEvent.click(screen.getByRole("menuitemradio", { name: "System" }));
    await waitFor(() => expect(pressed()).toEqual(["System"]));
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  });

  it("'Sign in again' leaves the address of the card that asked for it", async () => {
    const old = refuse(403, "For your security, sign in again before you do this.");
    const again = async (button: string, tick: boolean, action: string) => {
      window.history.replaceState(null, "", "/settings");
      const api = await open(undefined, { "POST /auth/me/export": old, "POST /auth/me/delete": old, "POST /auth/logout": () => undefined }, { ...USER, has_password: false });
      fireEvent.click(screen.getByRole("button", { name: button }));
      if (tick) fireEvent.click(screen.getByRole("checkbox"));
      fireEvent.click(screen.getByRole("button", { name: action }));
      fireEvent.click(await screen.findByRole("button", { name: "Sign in again" }));
      await waitFor(() => expect(api.sent("POST /auth/logout")).toHaveLength(1));
      const address = window.location.pathname + window.location.hash;
      cleanup();
      return address;
    };
    expect(await again("Download my data", false, "Download")).toBe("/settings/data");
    expect(await again("Delete my account", true, "Delete my account")).toBe("/settings/data#delete-account");
  });
});

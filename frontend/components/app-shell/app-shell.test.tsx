import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AdminPage from "@/app/(app)/admin/page";
import { Dashboard, greeting } from "@/app/(app)/dashboard";
import { madeUpHistory } from "@/e2e/support/fake-api";
import type { User } from "@/lib/api/auth";
import type { ApiClient, ApiResponse, Method } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type { ScanListItem } from "@/lib/api/scans";
import { SessionProvider } from "@/lib/session/session-provider";
import { ThemeChoiceProvider } from "@/lib/theme-choice";

import { AppShell, DISCLAIMER } from "./app-shell";

let pathname = "/";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const CLINICIAN: User = {
  id: "u1",
  email: "clinician@example.com",
  full_name: null,
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
  photo_changed_at: null, suggest_two_factor: false,
};
const ADMIN: User = { ...CLINICIAN, email: "admin@example.com", role: "admin", two_factor_enabled: true };

let history: ScanListItem[] = [];

function fakeClient(user: User, fail: Partial<Record<string, ApiError>> = {}) {
  const calls: string[] = [];
  const client: ApiClient = {
    async request<T>(method: Method, path: string) {
      const call = `${method} ${path}`;
      calls.push(call);
      const failure = fail[call];
      if (failure) throw failure;
      if (path === "/auth/me") return { status: 200, data: user as T } as ApiResponse<T>;
      if (path === "/scans/dashboard") {
        const patient = { name: null, patient_id: null, unreadable: false };
        return { status: 200, data: { recent: history.map((scan) => ({ scan, patient })), latest_3d: null } as T };
      }
      if (path.startsWith("/scans/summary?since=")) {
        return { status: 200, data: { analysed_since: 7, active: 1, uncertain: 2, to_review: 3, approved: 4 } as T };
      }
      return { status: 204, data: undefined as T };
    },
    onSessionEnded: () => () => undefined,
    upload: () => Promise.reject(new Error("no uploads here")),
    download: () => Promise.reject(new Error("no downloads here")),
    downloadBlob: () => Promise.reject(new Error("no downloads here")),
    resetCsrf() {},
  };
  return { client, calls };
}

async function renderShell(
  user: User,
  children = <p>Page body</p>,
  fail = {},
) {
  const fake = fakeClient(user, fail);
  render(
    <SessionProvider client={fake.client}>
      <ThemeChoiceProvider initial="system">
        <AppShell>{children}</AppShell>
      </ThemeChoiceProvider>
    </SessionProvider>,
  );
  await screen.findByRole("button", { name: "Account menu" });
  return fake;
}

/** Radix menus open on pointerdown with the primary button. */
function openAccountMenu() {
  const trigger = screen.getByRole("button", { name: "Account menu" });
  fireEvent.pointerDown(trigger, { button: 0, ctrlKey: false, pointerType: "mouse" });
  return screen.findByRole("menu");
}

beforeEach(() => {
  history = [];
  pathname = "/";
  document.documentElement.removeAttribute("data-theme");
  document.cookie = "__Host-ns_theme=; Max-Age=0; Path=/";
});

afterEach(cleanup);

describe("app frame", () => {
  it("shows the menu items without Admin for a clinician, the page and the disclaimer", async () => {
    await renderShell(CLINICIAN);
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    const links = within(nav).getAllByRole("link").map((link) => link.textContent);
    expect(links).toEqual(["Dashboard", "New analysis", "History", "Report trail", "Settings"]);
    expect(screen.getByText("Page body")).toBeDefined();
    expect(screen.getByText(DISCLAIMER)).toBeDefined();
  });

  it("shows Admin to an admin", async () => {
    await renderShell(ADMIN);
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(nav).getByRole("link", { name: "Admin" }).getAttribute("href")).toBe("/admin");
  });

  it("marks the current page in the menu; only a nested page has a breadcrumb", async () => {
    pathname = "/history";
    await renderShell(CLINICIAN);
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(nav).getByRole("link", { name: "History" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).getByRole("link", { name: "Dashboard" }).getAttribute("aria-current")).toBeNull();

    // A page of the menu has its title under the top bar, so a breadcrumb would only repeat it (D228).
    expect(screen.queryByRole("navigation", { name: "Breadcrumb" })).toBeNull();
    cleanup();
    pathname = "/analyses/00000000-0000-4000-8000-0000000000aa/report";
    await renderShell(CLINICIAN);
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getAllByRole("link").map((link) => link.textContent)).toEqual(["History", "Analysis result"]);
    expect(within(crumbs).getByText("Report").getAttribute("aria-current")).toBe("page");
  });

  it("opens the menu as a panel from the menu button; a link or a wide window closes it", async () => {
    await renderShell(ADMIN);
    const button = screen.getByRole("button", { name: "Open navigation" });
    const open = async () => {
      fireEvent.click(button);
      return screen.findByRole("dialog", { name: "Navigation" });
    };
    const links = within(await open()).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([
      "Dashboard", "New analysis", "History", "Settings", "Admin", "Research",
    ]);
    expect(links[0]!.getAttribute("aria-current")).toBe("page");
    fireEvent.click(links[2]!);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await open();
    const width = window.innerWidth;
    window.innerWidth = 1024;
    fireEvent(window, new Event("resize"));
    window.innerWidth = width;
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("shows the email and the role on the account button", async () => {
    await renderShell(CLINICIAN);
    const button = screen.getByRole("button", { name: "Account menu" });
    expect(within(button).getByText("clinician@example.com")).toBeDefined();
    expect(within(button).getByText("Clinician")).toBeDefined();
  });

  it("shows the full name instead when there is one; the open menu always has the email (D231)", async () => {
    await renderShell({ ...CLINICIAN, full_name: "Dr. Example" });
    const button = screen.getByRole("button", { name: "Account menu" });
    expect(within(button).getByText("Dr. Example")).toBeDefined();
    expect(within(button).getByText("DE")).toBeDefined();
    expect(within(button).queryByText("clinician@example.com")).toBeNull();
    const menu = await openAccountMenu();
    expect(within(menu).getByText("Dr. Example")).toBeDefined();
    expect(within(menu).getByText("clinician@example.com")).toBeDefined();
  });

  it("has a skip link to the page content", async () => {
    await renderShell(CLINICIAN);
    expect(screen.getByRole("link", { name: "Skip to content" }).getAttribute("href")).toBe("#main");
    expect(document.getElementById("main")?.tagName).toBe("MAIN");
  });
});

describe("account menu", () => {
  it("shows who is signed in and switches the theme", async () => {
    await renderShell(CLINICIAN);
    const menu = await openAccountMenu();
    expect(within(menu).getByText("Clinician")).toBeDefined();
    expect(within(menu).getByRole("menuitemradio", { name: "System" }).getAttribute("aria-checked")).toBe(
      "true",
    );

    fireEvent.click(within(menu).getByRole("menuitemradio", { name: "Dark" }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
  });

  it("signs out through the API", async () => {
    const { calls } = await renderShell(CLINICIAN);
    const menu = await openAccountMenu();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
    await waitFor(() => expect(calls).toContain("POST /auth/logout"));
  });

  it("asks before signing out of all devices", async () => {
    const { calls } = await renderShell(CLINICIAN);
    const menu = await openAccountMenu();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out of all devices" }));

    const dialog = await screen.findByRole("dialog", { name: "Sign out of all devices?" });
    expect(calls).not.toContain("POST /auth/logout-all");
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Sign out everywhere" }));
    });
    await waitFor(() => expect(calls).toContain("POST /auth/logout-all"));
  });

  it("says so when signing out fails", async () => {
    await renderShell(CLINICIAN, undefined, {
      "POST /auth/logout": new ApiError(0, "Cannot reach the server."),
    });
    const menu = await openAccountMenu();
    fireEvent.click(within(menu).getByRole("menuitem", { name: "Sign out" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Cannot reach the server.");
  });
});

describe("pages", () => {
  it("greets by the time of day, without a name (D228)", () => {
    expect([5, 11, 12, 17, 18, 4].map(greeting)).toEqual([
      "Good morning", "Good morning", "Good afternoon", "Good afternoon", "Good evening", "Good evening",
    ]);
  });

  it("dashboard shows the account and the empty analyses list with one action", async () => {
    await renderShell(CLINICIAN, <Dashboard />);
    expect(screen.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$/ })).toBeDefined();
    const recent = screen.getByRole("region", { name: "Recent analyses" });
    expect(await within(recent).findByText("No analyses yet.")).toBeDefined();
    expect(within(recent).getByRole("link", { name: "New analysis" }).getAttribute("href")).toBe(
      "/analyses/new",
    );
    const account = screen.getByRole("region", { name: "Account" });
    expect(within(account).getByText("Clinician")).toBeDefined();
    expect(within(account).getByRole("link", { name: "Turn on" }).getAttribute("href")).toBe("/settings/security");
  });

  it("dashboard shows the newest analyses and the counts, which lead to the filtered history", async () => {
    history = madeUpHistory(3);
    const { calls } = await renderShell(CLINICIAN, <Dashboard />);
    const table = await screen.findByRole("table", { name: "Recent analyses" });
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(table).queryByRole("button")).toBeNull(); // deleting belongs to the history
    // One way out of each row, to its result; the report links are in the history (D228).
    for (const [index, row] of within(table).getAllByRole("row").slice(1).entries()) {
      const links = within(row).getAllByRole("link");
      expect(links.map((link) => link.getAttribute("href"))).toEqual([`/analyses/${history[index]!.id}`]);
      expect(links[0]!.textContent).toMatch(/^Open/);
    }
    expect(screen.getByRole("link", { name: "View all in History" }).getAttribute("href")).toBe("/history");
    // Each request for these rows that shows a patient is audited, so there is only one (D231).
    expect(calls.filter((call) => call === "GET /scans/dashboard")).toHaveLength(1);
    expect(screen.getAllByRole("link", { name: "New analysis" }).length).toBeGreaterThanOrEqual(2); // menu and page
    const uncertain = await screen.findByRole("link", { name: "Uncertain results 2" });
    expect(uncertain.getAttribute("href")).toBe("/history?uncertain=true");
    expect(screen.getByRole("link", { name: "Analyses this month 7" })).toBeDefined();

    const since = new URL(calls.find((call) => call.includes("/scans/summary"))!.slice(4), "https://x.invalid");
    const start = new Date(since.searchParams.get("since")!);
    expect([start.getDate(), start.getHours(), start.getMinutes()]).toEqual([1, 0, 0]); // local time
  });

  it("links to the Research page at the end of the menu, for researchers and admins only (D219, D228)", async () => {
    const link = () => screen.queryByRole("link", { name: "Research" });
    await renderShell(CLINICIAN, <Dashboard />);
    expect(screen.getByRole("region", { name: "Account" })).toBeDefined();
    expect(link()).toBeNull();
    for (const user of [{ ...CLINICIAN, role: "researcher" as const }, ADMIN]) {
      cleanup();
      await renderShell(user, <Dashboard />);
      expect(link()?.getAttribute("href")).toBe("/research");
      const items = within(screen.getByRole("navigation", { name: "Main" })).getAllByRole("link");
      expect(items.at(-1)).toBe(link());
    }
  });

  it("dashboard says two-factor is on, without a link, when it is", async () => {
    await renderShell(ADMIN, <Dashboard />);
    const account = screen.getByRole("region", { name: "Account" });
    expect(within(account).getByText("On")).toBeDefined();
    expect(within(account).queryByRole("link", { name: "Turn on" })).toBeNull();
  });

  it("admin page tells other roles it is for administrators", async () => {
    pathname = "/admin";
    await renderShell(CLINICIAN, <AdminPage />);
    expect(screen.getByText("This page is for administrators.")).toBeDefined();
    cleanup();
    await renderShell(ADMIN, <AdminPage />);
    expect(screen.queryByText("This page is for administrators.")).toBeNull();
  });
});

import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AdminPage from "@/app/(app)/admin/page";
import { Dashboard } from "@/app/(app)/dashboard";
import { madeUpHistory } from "@/e2e/support/fake-api";
import type { User } from "@/lib/api/auth";
import type { ApiClient, ApiResponse, Method } from "@/lib/api/client";
import { ApiError } from "@/lib/api/errors";
import type { AnalyzersInfo, ScanListItem } from "@/lib/api/scans";
import { SessionProvider } from "@/lib/session/session-provider";

import { AppShell, DISCLAIMER } from "./app-shell";

let pathname = "/";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const CLINICIAN: User = {
  id: "u1",
  email: "clinician@example.com",
  role: "clinician",
  two_factor_enabled: false,
  has_password: true,
};
const ADMIN: User = { ...CLINICIAN, email: "admin@example.com", role: "admin", two_factor_enabled: true };

let history: ScanListItem[] = [];

const MOCK = { name: "mock-1", mock: true };
const REAL_2D = { name: "gate2-cls4-v1", mock: false };
// As the API answers today: real models for 2D images, the mock for 3D volumes.
const ANALYZERS: AnalyzersInfo = { image_2d: REAL_2D, volume_3d: MOCK };

function fakeClient(user: User, fail: Partial<Record<string, ApiError>> = {}, analyzer: AnalyzersInfo = ANALYZERS) {
  const calls: string[] = [];
  const client: ApiClient = {
    async request<T>(method: Method, path: string) {
      const call = `${method} ${path}`;
      calls.push(call);
      const failure = fail[call];
      if (failure) throw failure;
      if (path === "/auth/me") return { status: 200, data: user as T } as ApiResponse<T>;
      if (path === "/scans/analyzer") return { status: 200, data: analyzer as T } as ApiResponse<T>;
      if (path === "/scans?limit=5") {
        return { status: 200, data: { scans: history, total: history.length, next: null } as T };
      }
      if (path.startsWith("/scans/summary?since=")) {
        return { status: 200, data: { analysed_since: 7, active: 1, uncertain: 2 } as T };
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
  analyzer: AnalyzersInfo = ANALYZERS,
) {
  const fake = fakeClient(user, fail, analyzer);
  render(
    <SessionProvider client={fake.client}>
      <AppShell initialTheme="system">{children}</AppShell>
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
  it("shows the sidebar items without Admin for a clinician, the page and the disclaimer", async () => {
    await renderShell(CLINICIAN);
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    const links = within(nav).getAllByRole("link").map((link) => link.textContent);
    expect(links).toEqual(["Dashboard", "New analysis", "History", "Benchmarks", "Settings"]);
    expect(screen.getByText("Page body")).toBeDefined();
    expect(screen.getByText(DISCLAIMER)).toBeDefined();
  });

  it("shows Admin to an admin", async () => {
    await renderShell(ADMIN);
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(nav).getByRole("link", { name: "Admin" }).getAttribute("href")).toBe("/admin");
  });

  it("marks the current page in the sidebar and the breadcrumb", async () => {
    pathname = "/history";
    await renderShell(CLINICIAN);
    const nav = screen.getAllByRole("navigation", { name: "Main" })[0]!;
    expect(within(nav).getByRole("link", { name: "History" }).getAttribute("aria-current")).toBe("page");
    expect(within(nav).getByRole("link", { name: "Dashboard" }).getAttribute("aria-current")).toBeNull();

    // A sidebar page shows only its own name (owner's review).
    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).queryAllByRole("link")).toHaveLength(0);
    expect(within(crumbs).getByText("History").getAttribute("aria-current")).toBe("page");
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
  it("dashboard shows the account and the empty analyses list with one action", async () => {
    await renderShell(CLINICIAN, <Dashboard />);
    expect(screen.getByRole("heading", { level: 1, name: "Dashboard" })).toBeDefined();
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
    const uncertain = await screen.findByRole("link", { name: "Uncertain results 2" });
    expect(uncertain.getAttribute("href")).toBe("/history?uncertain=true");
    expect(screen.getByRole("link", { name: "Analyses this month 7" })).toBeDefined();

    const since = new URL(calls.find((call) => call.includes("/scans/summary"))!.slice(4), "https://x.invalid");
    const start = new Date(since.searchParams.get("since")!);
    expect([start.getDate(), start.getHours(), start.getMinutes()]).toEqual([1, 0, 0]); // local time
  });

  it("dashboard shows the test-model notice only while the API reports a mock analyzer", async () => {
    await renderShell(CLINICIAN, <Dashboard />);
    const notice = (await screen.findByText(/test model \(mock-1\)/)).textContent;
    expect(notice).toBe(
      "3D scans currently use a test model (mock-1). Its results have no medical meaning. 2D images use the trained models.",
    );
    cleanup();

    await renderShell(CLINICIAN, <Dashboard />, {}, { image_2d: MOCK, volume_3d: MOCK });
    expect((await screen.findByText(/test model \(mock-1\)/)).textContent).toBe(
      "Analyses currently use a test model (mock-1). Its results have no medical meaning.",
    );
    cleanup();

    const { calls } = await renderShell(CLINICIAN, <Dashboard />, {}, { image_2d: REAL_2D, volume_3d: REAL_2D });
    await waitFor(() => expect(calls).toContain("GET /scans/analyzer"));
    expect(screen.queryByText(/test model/)).toBeNull();
    cleanup();

    // If the API cannot be asked, no notice rather than a guess.
    await renderShell(CLINICIAN, <Dashboard />, {
      "GET /scans/analyzer": new ApiError(0, "Cannot reach the server."),
    });
    expect(screen.queryByText(/test model/)).toBeNull();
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

import { readFileSync } from "node:fs";
import path from "node:path";

import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { detailsText, eventName, GROUP_NAMES } from "@/lib/admin/texts";
import type { AdminUser, AuditEntry } from "@/lib/api/admin";
import { SessionProvider, useSession } from "@/lib/session/session-provider";
import { fakeApi, refuse, type Handler } from "@/lib/testing/fake-client";

import AdminPage from "./page";
import { AuditLog } from "./audit/audit-log";

const replace = vi.fn();
let query = "";
vi.mock("next/navigation", () => ({
  usePathname: () => "/admin",
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(query),
}));

const ADMIN = {
  id: "00000000-0000-4000-8000-000000000001",
  email: "admin@example.com",
  role: "admin",
  two_factor_enabled: true,
  has_password: true,
};
const account = (n: number, change: Partial<AdminUser> = {}): AdminUser => ({
  id: `00000000-0000-4000-8000-0000000000${10 + n}`,
  email: `user${n}@example.com`,
  role: "clinician",
  email_confirmed: true,
  two_factor_enabled: false,
  created_at: "2026-12-01T09:00:00Z",
  ...change,
});
const entry = (id: number, change: Partial<AuditEntry> = {}): AuditEntry => ({
  id,
  time: "2026-12-16T09:00:00Z",
  event: "auth.login_succeeded",
  actor: { id: ADMIN.id, email: ADMIN.email },
  user: null,
  details: { ip: "10.0.0.7" },
  ...change,
});
const USERS = "GET /auth/admin/users?limit=25";
const AUDIT = "GET /auth/admin/audit?limit=50";
const VERIFY = "POST /auth/admin/audit/verify";

function WhenSignedIn({ children }: { children: React.ReactNode }) {
  return useSession().user ? children : null;
}

function open(page: React.ReactNode, handlers: Record<string, Handler>, me: object = ADMIN) {
  const { client, sent, calls } = fakeApi({ "GET /auth/me": () => me, ...handlers });
  render(
    <SessionProvider client={client}>
      <WhenSignedIn>{page}</WhenSignedIn>
    </SessionProvider>,
  );
  return { sent, calls };
}

const row = async (text: string) => within((await screen.findByText(text)).closest("tr")!);

function confirm(action: string) {
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.change(dialog.getByLabelText("Current password"), { target: { value: "admin password" } });
  fireEvent.change(dialog.getByLabelText("Code"), { target: { value: "123456" } });
  fireEvent.click(dialog.getByRole("button", { name: action }));
  return dialog;
}

afterEach(() => {
  cleanup();
  replace.mockReset();
  query = "";
});

describe("accounts", () => {
  it("asks the API for nothing when the user is not an admin", async () => {
    const { calls } = open(<AdminPage />, {}, { ...ADMIN, role: "clinician" });
    expect(await screen.findByText("This page is for administrators.")).toBeDefined();
    expect(calls.filter(({ call }) => call.includes("/auth/admin"))).toEqual([]);
  });

  it("sends an admin without two-factor to Settings, and asks the API for nothing (D250)", async () => {
    const { calls } = open(<AdminPage />, {}, { ...ADMIN, two_factor_enabled: false });
    expect(await screen.findByText("Turn on two-factor authentication to use the admin pages.")).toBeDefined();
    expect(screen.getByRole("link", { name: "Open Settings" }).getAttribute("href")).toBe("/settings/security");
    expect(calls.filter(({ call }) => call.includes("/auth/admin"))).toEqual([]);
  });

  it("offers no change for admins, and no reset without two-factor", async () => {
    open(<AdminPage />, {
      [USERS]: () => ({
        users: [account(1, { two_factor_enabled: true }), account(2), account(3, { role: "admin", two_factor_enabled: true })],
        total: 3,
        next: null,
      }),
    });
    const names = (cells: ReturnType<typeof within>) => cells.queryAllByRole("button").map((button: HTMLElement) => button.textContent);
    expect(names(await row("user1@example.com"))).toEqual(["Reset two-factor", "Change role"]);
    expect(names(await row("user2@example.com"))).toEqual(["Change role"]);
    expect(names(await row("user3@example.com"))).toEqual([]);
    expect(screen.getByRole("status").textContent).toBe("Showing 3 of 3");
  });

  it("changes a role after password and code, and shows it in the row", async () => {
    const user = account(1);
    const path = `POST /auth/admin/users/${user.id}/role`;
    const { sent } = open(<AdminPage />, {
      [USERS]: () => ({ users: [user], total: 1, next: null }),
      [path]: () => ({ ...user, role: "researcher" }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Change the role of user1@example.com" }));
    confirm("Change role");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect((await row("user1@example.com")).getByText("Researcher")).toBeDefined();
    expect(sent(path)[0]!.body).toEqual({ password: "admin password", code: "123456", role: "researcher" });
    expect(sent(path)[0]!.options?.refresh).toBe("session"); // a wrong password is never sent twice
  });

  it("a refusal stays in the dialog", async () => {
    const user = account(1, { two_factor_enabled: true });
    open(<AdminPage />, {
      [USERS]: () => ({ users: [user], total: 1, next: null }),
      [`POST /auth/admin/users/${user.id}/reset-2fa`]: refuse(401, "Password is incorrect."),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Reset two-factor for user1@example.com" }));
    expect(await confirm("Reset two-factor").findByText("Password is incorrect.")).toBeDefined();
  });

  it("searches by email and loads more", async () => {
    open(<AdminPage />, {
      [USERS]: () => ({ users: [account(1)], total: 2, next: "c1" }),
      [`${USERS}&after=c1`]: () => ({ users: [account(2)], total: 2, next: null }),
      [`${USERS}&email=nobody%2B1`]: () => ({ users: [], total: 0, next: null }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Show more" }));
    expect(await screen.findByText("user2@example.com")).toBeDefined();
    expect(screen.getByText("user1@example.com")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: " nobody+1 " } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("No account matches this address.")).toBeDefined();
  });
});

describe("audit log", () => {
  it("says in words who did what to whom", async () => {
    open(<AuditLog />, {
      [AUDIT]: () => ({
        entries: [
          entry(5, {
            event: "admin.role_changed",
            user: { id: "u", email: "bob@example.com" },
            details: { from: "clinician", to: "researcher", via: "admin_page", ip: "10.0.0.7" },
          }),
          entry(4, { event: "admin.2fa_reset", actor: null, user: null, details: { via: "command_line" } }),
          entry(3, { event: "account.deleted", actor: { id: "3f9c21a0-0000", email: null }, details: { scans: 2 } }),
          entry(2, { event: "auth.login_failed", actor: null, details: { reason: "unknown_email", ip: "10.0.0.9" } }),
          entry(1, { event: "some.future_event", details: {} }),
        ],
        next: null,
      }),
    });
    const cells = async (text: string) =>
      (await row(text)).getAllByRole("cell").slice(3).map((cell) => cell.textContent);
    expect(await cells("Role changed")).toEqual(["admin@example.com", "bob@example.com, clinician to researcher", "10.0.0.7"]);
    expect(await cells("Two-factor reset")).toEqual(["Command line", "", ""]);
    expect(await cells("Account deleted")).toEqual(["Deleted account 3f9c21a0", "scans: 2", ""]);
    expect(await cells("Sign-in failed")).toEqual(["Unknown address", "reason: unknown email", "10.0.0.9"]);
    expect(await cells("some.future_event")).toEqual(["admin@example.com", "", ""]);
  });

  it("has a name and a group for every event the backend can record", () => {
    const source = readFileSync(path.resolve(process.cwd(), "../backend/app/services/audit.py"), "utf-8");
    const events = [...source.matchAll(/^ {4}[A-Z_0-9]+ = "([a-z0-9_]+\.[a-z0-9_]+)"/gm)].map((match) => match[1]!);
    expect(events.length).toBeGreaterThan(40);
    expect(events.filter((event) => eventName({ event, details: {} }) === event)).toEqual([]);
    expect(events.filter((event) => !Object.hasOwn(GROUP_NAMES, event.split(".")[0]!))).toEqual([]);
  });

  it("writes the events of the reports, the patient details and the 3D view as plain lines", () => {
    const scan = "3f9c21a0-0000-4000-8000-000000000001";
    const line = (event: string, details: AuditEntry["details"]) => {
      const shown = entry(1, { event, details: { scan_id: scan, ...details } });
      return `${eventName(shown)} | ${detailsText(shown)}`;
    };
    expect(line("scan.file_viewed", { file: "mesh" })).toBe("3D model viewed | scan: 3f9c21a0");
    expect(line("scan.file_viewed", { file: "image_t2" })).toBe("Scan file opened | scan: 3f9c21a0, file: T2 image");
    expect(line("scan.model_3d_built", { bytes: 612345 })).toBe("3D model built | scan: 3f9c21a0, size: 613 kB");
    expect(line("scan.model_3d_failed", { reason: "no_surface", via: "command_line" })).toBe(
      "3D model could not be built | scan: 3f9c21a0, reason: no surface could be made from the outline",
    );
    expect(line("report.edited", { edits: 2, warnings: 1 })).toBe("Report edited | scan: 3f9c21a0, edits: 2, warnings: 1");
    expect(line("report.approval_removed", { because: "patient_details" })).toBe(
      "Report approval removed | scan: 3f9c21a0, reason: the patient details were changed",
    );
    expect(line("patient.details_changed", { fields: "age, sex" })).toBe(
      "Patient details changed | scan: 3f9c21a0, fields: age, sex",
    );
    expect(line("scan.finished", { device: "cuda", models_sha256: "ab12", times: "outline 41.2 s, facts 0.3 s" })).toBe(
      "Analysis finished | scan: 3f9c21a0, device: GPU, models checksum: ab12, time per step: outline 41.2 s, facts 0.3 s",
    );
  });

  it("takes its filters from the address, and leaves out what is not valid", async () => {
    query = `group=scan&user=${account(1).id}`;
    open(<AuditLog />, { [`${AUDIT}&group=scan&user=${account(1).id}`]: () => ({ entries: [], next: null }) });
    expect(await screen.findByText("No entries match these filters.")).toBeDefined();
    fireEvent.change(screen.getByLabelText("Events"), { target: { value: "admin" } });
    expect(replace).toHaveBeenCalledWith(`/admin/audit?group=admin&user=${account(1).id}`, {
      scroll: false,
    });
    cleanup();
    query = "group=constructor&user=../../auth/me";
    open(<AuditLog />, { [AUDIT]: () => ({ entries: [entry(1)], next: null }) });
    expect(await screen.findByText("Signed in")).toBeDefined();
  });

  it("an intact chain, then a broken one", async () => {
    let ok = true;
    const { sent } = open(<AuditLog />, {
      [AUDIT]: () => ({ entries: [entry(1)], next: null }),
      [VERIFY]: () => ({
        ok,
        entries_checked: ok ? 120 : 56,
        first_broken_id: ok ? null : 57,
        checked_at: "2026-12-16T09:00:00Z",
      }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Verify log" }));
    expect(await screen.findByText(/The chain is intact. 120 entries checked/)).toBeDefined();
    await waitFor(() => expect(sent(AUDIT)).toHaveLength(2)); // shows the entry about the check
    ok = false;
    fireEvent.click(screen.getByRole("button", { name: "Verify log" }));
    expect(await screen.findByText("The chain is broken at entry 57")).toBeDefined();
    expect(screen.queryByText(/The chain is intact/)).toBeNull();
  });

  it("says when the list or the check fails", async () => {
    open(<AuditLog />, { [AUDIT]: refuse(503, "Unavailable."), [VERIFY]: refuse(503, "Unavailable.") });
    expect(await screen.findByText("The list could not be loaded. Unavailable.")).toBeDefined();
    fireEvent.click(screen.getByRole("button", { name: "Verify log" }));
    expect(await screen.findByText("The log was not checked. Unavailable.")).toBeDefined();
  });
});
